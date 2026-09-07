#!/usr/bin/env python3
"""SellerSprite 关键词市场全量分页采集器（market-product-selection-research collect_raw）— Fix2.2。

在 Fix2.1 基础上的收口语义:
  A. request_audit 审计: 每一次真实 MCP 请求（initial/probe/page/retry/refresh）与每一次
     缓存命中都记入 manifest.request_audit（page/purpose/attempt/started_at/completed_at/
     result/error_type/cache_hit）。requested_pages 由真实发出过请求的页码生成，缓存命中与
     未提交页不计为已请求。
  B. manifest 逐步原子持久化: 请求开始(in_flight)/结束/页面成功缓存/失败/重试/缓存命中/
     缓存损坏清除/future 取消/最终 complete|partial 事件后立即原子保存 manifest；进程中途
     退出后 manifest 能准确反映成功/失败/取消/未请求页。
  C. 异常缓存续传修复: valid_cached 在基准建立后检查 code/page/items(list 1..100)/
     pages==基准/total==基准；指纹与其它缓存页重复的页被删除并补拉；101 条合法 JSON、
     code 被改、total 被改的缓存都会被清除并只补拉对应页。
  D. page 1 刷新语义: 刷新后 pages/total 与基准相同 -> 继续重判冲突页；刷新证明市场快照
     已变化 -> 本批返回 partial 并记录 snapshot_changed，绝不混新旧快照；下一次运行检测到
     snapshot_changed 时清理本参数命名空间并重新完整采集。
  E. future 分类: 取消成功且未实际开始的 future 记 cancelled_pages/unrequested，不进
     failed_pages；只有已开始且失败的请求才进 failed_pages。

其余契约（缓存按 param_hash 命名空间、固定参数强制、有界调度、原子写、全局校验）沿用
Fix2.1，见 references/pagination-cache.md。

用法:
  python3 collect_market_workbook.py --task-dir DIR --keyword "rebar stakes" \
      --marketplace US --month 202608
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
import time
import uuid
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED, CancelledError
from pathlib import Path
from typing import Any, Callable

TOOL_NAME = "competitor_lookup"
DEFAULT_RETURN_FIELDS = (
    "asin,sku,brand,title,imageUrl,parent,nodeLabelPath,subcategories,"
    "bsr,bsrCv,bsrCr,units,unitsGr,revenue,amzUnit,amzSales,variations,"
    "price,primePrice,ratings,ratingsCv,ratingsRate,rating,profit,fba,"
    "availableDate,fulfillment,lqs,sellers,sellerName,sellerNation,"
    "weight,dimension,pkgWeight,pkgDimensions"
)
MAX_RETRY = 3
RETRY_SLEEP = 2.0
MAX_INFLIGHT = 2
FIXED_MATCH_TYPE = 3
FIXED_SIZE = 100
FIXED_VARIATION = "Y"


def load_mcp_config() -> tuple[str, dict[str, str]]:
    import yaml
    cfg = yaml.safe_load((Path.home() / ".hermes/config.yaml").read_text(encoding="utf-8"))
    server = cfg["mcp_servers"]["sellersprite-mcp"]
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    headers.update(server.get("headers") or {})
    return server["url"], headers


def post_json(url: str, payload: dict, headers: dict[str, str], timeout: int = 120):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def call_tool(url: str, base_headers: dict[str, str], tool_name: str, arguments: dict) -> dict:
    """每次调用使用独立 headers 副本与独立 MCP Session，绝不修改调用方 headers。"""
    session_headers = dict(base_headers)
    status, rh, body = post_json(url, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "market-product-selection-research-fix22", "version": "2.2"}},
    }, session_headers)
    if status >= 300:
        return {"error": f"initialize HTTP {status}: {body[:300]}"}
    sid = rh.get("Mcp-Session-Id") or rh.get("mcp-session-id")
    if sid:
        session_headers["Mcp-Session-Id"] = sid
    post_json(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session_headers)
    status, rh, body = post_json(url, {
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }, session_headers)
    if status >= 300:
        return {"error": f"tools/call HTTP {status}: {body[:500]}"}
    try:
        return json.loads(body)
    except Exception:
        return {"error": f"non-json tools/call body: {body[:300]}"}


def param_hash(params: dict) -> str:
    """与 build_raw_market_workbook.py 保持同一公式（tool/keyword/marketplace/month/
    matchType/variation/size/returnFields/sort）。"""
    return hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()


def page_fingerprint(items: list) -> str:
    """整页内容指纹：条数 + 全部有序 upper ASIN 列表。"""
    asins = [str(i.get("asin") or "").upper() for i in items]
    return hashlib.sha256((f"{len(asins)}|" + ",".join(asins)).encode()).hexdigest()


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def json_dump_atomic(path: Path, obj: Any) -> None:
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2))


class Collector:
    def __init__(self, args, client: Callable | None = None, mcp_config: tuple | None = None):
        self.args = args
        self.task = Path(args.task_dir).resolve()
        self.client = client or call_tool
        self.url, self.base_headers = mcp_config or load_mcp_config()
        self.params = {
            "tool": TOOL_NAME,
            "keyword": args.keyword,
            "marketplace": args.marketplace,
            "month": args.month,
            "matchType": args.match_type,
            "variation": args.variation,
            "size": args.size,
            "returnFields": args.return_fields,
            "sort": args.sort or None,
        }
        self.hash = param_hash(self.params)
        self.ns = (self.task / "cache" / "sellersprite" / TOOL_NAME / self.hash)
        self.manifest_path = self.ns / "manifest.json"
        self.base_pages: int | None = None
        self.base_total: Any = None
        self.page1_refreshed = False
        self._lock = threading.Lock()
        self._m: dict | None = None
        self._attempt_counter: dict[int, int] = {}

    # ---------- manifest ----------
    def load_manifest(self) -> dict:
        m = {
            "param_hash": self.hash,
            "params": dict(self.params),          # returnFields 真实值（Fix2.2）
            "keyword": self.args.keyword, "marketplace": self.args.marketplace,
            "month": self.args.month, "match_type": self.args.match_type,
            "size": self.args.size, "variation": self.args.variation,
            "status": "running", "failure_reason": None,
            "snapshot_changed": False, "base_snapshot": None,
            "pages_total": None, "rows_total": None,
            "requested_pages": [], "successful_pages": [], "failed_pages": [],
            "cancelled_pages": [], "unrequested_pages": [], "request_audit": [],
            "unique_asins": None, "duplicate_asins": None,
            "timestamps": [], "retry_lineage": [],
        }
        if self.manifest_path.exists():
            try:
                old = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if old.get("param_hash") == self.hash:
                    # 旧版 manifest 无真实 returnFields 时补默认
                    if old.get("params", {}).get("returnFields") in (None, "see return_fields marker"):
                        old.setdefault("params", {})["returnFields"] = self.params["returnFields"]
                    for k, v in m.items():
                        old.setdefault(k, v)
                    m = old
            except Exception:
                pass
        return m

    def persist(self, mutate=None):
        """在锁内修改并原子保存 manifest。mutate(m) 可选。"""
        with self._lock:
            if mutate:
                mutate(self._m)
            json_dump_atomic(self.manifest_path, self._m)

    def audit(self, entry: dict):
        """追加一条审计并原子保存。entry: {page,purpose,attempt,started_at,completed_at,
        result,error_type,cache_hit}"""
        def _a(m):
            m.setdefault("request_audit", []).append(entry)
            # requested_pages 仅由真实请求页生成（cache_hit=false）
            if not entry.get("cache_hit"):
                m["requested_pages"] = sorted(set(m.get("requested_pages", [])) | {entry["page"]})
            m["timestamps"].append(entry.get("completed_at") or time.time())
        self.persist(_a)

    # ---------- 缓存 ----------
    def page_path(self, page: int) -> Path:
        return self.ns / f"page-{page:04d}.json"

    def read_cached(self, page: int) -> dict | None:
        p = self.page_path(page)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def validate_cached_page(self, page: int) -> tuple[bool, str]:
        """缓存有效性（Fix2.2 增强）。基准建立后检查 code/page/items/pages/total。"""
        body = self.read_cached(page)
        if body is None:
            return False, "missing-or-corrupt"
        data = body.get("data") or {}
        if body.get("code") != "OK":
            return False, "code-not-ok"
        if int(data.get("page") or -1) != page:
            return False, "page-mismatch"
        items = data.get("items")
        if not isinstance(items, list) or not (1 <= len(items) <= self.args.size):
            return False, f"items-invalid({type(items).__name__},{len(items) if isinstance(items, list) else '?'})"
        if self.base_pages is not None and int(data.get("pages") or 0) != self.base_pages:
            return False, "pages-vs-baseline"
        if self.base_pages is not None and str(data.get("total")) != str(self.base_total):
            return False, "total-vs-baseline"
        return True, ""

    def valid_cached(self, page: int) -> bool:
        return self.validate_cached_page(page)[0]

    def cache_page(self, page: int, body: dict):
        atomic_write(self.page_path(page), json.dumps(body, ensure_ascii=False))

    # ---------- 请求与审计 ----------
    def _next_attempt(self, page: int) -> int:
        self._attempt_counter[page] = self._attempt_counter.get(page, 0) + 1
        return self._attempt_counter[page]

    def request_once(self, page: int) -> dict | None:
        """单次 HTTP 请求（不重试）；返回 SellerSprite body 或 None（传输/解析失败）。"""
        arguments = dict(self.params)
        arguments.pop("tool", None)
        arguments["page"] = page
        resp = self.client(self.url, self.base_headers, TOOL_NAME, arguments)
        if resp.get("error"):
            return None
        try:
            return json.loads(resp["result"]["content"][0]["text"])
        except Exception:
            return None

    def fetch_once(self, page: int, purpose: str = "page") -> tuple[dict | None, str | None]:
        """单次真实请求 + 校验，带审计（in_flight 落盘 + final 落盘）。返回 (body, err)。"""
        attempt = self._next_attempt(page)
        started = time.time()
        self.audit({"page": page, "purpose": purpose, "attempt": attempt,
                    "started_at": started, "completed_at": None,
                    "result": "in_flight", "error_type": None, "cache_hit": False})
        body = self.request_once(page)
        completed = time.time()
        if body is None:
            self.audit({"page": page, "purpose": purpose, "attempt": attempt,
                        "started_at": started, "completed_at": completed,
                        "result": "failed", "error_type": "transport-parse",
                        "cache_hit": False})
            return None, "transport/parse-failed"
        err = self.validate_page(page, body)
        if err:
            self.audit({"page": page, "purpose": purpose, "attempt": attempt,
                        "started_at": started, "completed_at": completed,
                        "result": "failed", "error_type": err.split(":")[0],
                        "cache_hit": False})
            return None, err
        self.audit({"page": page, "purpose": purpose, "attempt": attempt,
                    "started_at": started, "completed_at": completed,
                    "result": "success", "error_type": None, "cache_hit": False})
        return body, None

    def fetch_with_retry(self, page: int, purpose: str = "page",
                         allow_page1_refresh: bool = False) -> tuple[dict | None, str | None, str]:
        """串行重试；返回 (body, err, outcome)。outcome: ok/partial/snapshot_changed。
        pages/total 冲突时按 allow_page1_refresh 刷新一次 page 1（快照语义见 refresh_page1）。"""
        last_err = None
        for _ in range(MAX_RETRY):
            body, err = self.fetch_once(page, purpose)
            if err is None:
                return body, None, "ok"
            last_err = err
            if allow_page1_refresh and not self.page1_refreshed and (
                    err.startswith("pages-conflict") or err.startswith("total-conflict")):
                outcome = self.refresh_page1()
                if outcome == "same":
                    self.page1_refreshed = True
                    continue
                if outcome == "changed":
                    return None, err, "snapshot_changed"
            time.sleep(RETRY_SLEEP)
        return None, last_err, "partial"

    def refresh_page1(self) -> str:
        """串行刷新一次 page 1。返回 'same'=基准未变(继续重判) / 'changed'=快照已变 /
        'failed'。changed 时**不更新** base 与 manifest 基准，避免新旧快照混批。
        page1 自身允许返回不同 pages/total（这正是要检测的快照变化），因此不套用
        validate_page 的基准一致性校验。"""
        attempt = self._next_attempt(1)
        started = time.time()
        self.audit({"page": 1, "purpose": "refresh", "attempt": attempt,
                    "started_at": started, "completed_at": None,
                    "result": "in_flight", "error_type": None, "cache_hit": False})
        body = self.request_once(1)
        completed = time.time()
        if body is None:
            self.audit({"page": 1, "purpose": "refresh", "attempt": attempt,
                        "started_at": started, "completed_at": completed,
                        "result": "failed", "error_type": "transport-parse", "cache_hit": False})
            return "failed"
        data = body.get("data") or {}
        if body.get("code") != "OK" or int(data.get("page") or -1) != 1:
            self.audit({"page": 1, "purpose": "refresh", "attempt": attempt,
                        "started_at": started, "completed_at": completed,
                        "result": "failed", "error_type": "refresh-page1-invalid",
                        "cache_hit": False})
            return "failed"
        items = data.get("items")
        if not isinstance(items, list) or not (1 <= len(items) <= self.args.size):
            self.audit({"page": 1, "purpose": "refresh", "attempt": attempt,
                        "started_at": started, "completed_at": completed,
                        "result": "failed", "error_type": "refresh-page1-items-invalid",
                        "cache_hit": False})
            return "failed"
        self.audit({"page": 1, "purpose": "refresh", "attempt": attempt,
                    "started_at": started, "completed_at": completed,
                    "result": "success", "error_type": None, "cache_hit": False})
        new_pages = int(data.get("pages") or 0)
        new_total = data.get("total")
        if new_pages == self.base_pages and str(new_total) == str(self.base_total):
            self.cache_page(1, body)
            print(f"[refresh] page 1 refreshed: snapshot unchanged (total={new_total} pages={new_pages})")
            return "same"
        # 快照变化：不写入缓存、不更新基准
        self.persist(lambda m: m.update({"snapshot_changed": True,
                                         "base_snapshot": {"pages": self.base_pages, "total": self.base_total}}))
        print(f"[refresh] SNAPSHOT CHANGED: base(total={self.base_total},pages={self.base_pages}) "
              f"vs new(total={new_total},pages={new_pages})")
        return "changed"

    def validate_page(self, requested_page: int, body: dict) -> str | None:
        if body.get("code") != "OK":
            return f"code-not-ok: {str(body.get('code'))[:40]}"
        data = body.get("data") or {}
        if int(data.get("page") or -1) != requested_page:
            return f"server-page-mismatch: requested {requested_page}, got {data.get('page')}"
        items = data.get("items") or []
        if len(items) > self.args.size:
            return f"oversize-page: {len(items)} items > requested size {self.args.size}"
        if not items:
            return f"empty-page: page {requested_page} returned 0 items"
        if self.base_pages is None:
            return None
        if int(data.get("pages") or 0) != self.base_pages:
            return f"pages-conflict: page {requested_page} pages={data.get('pages')} != base {self.base_pages}"
        if str(data.get("total")) != str(self.base_total):
            return f"total-conflict: page {requested_page} total={data.get('total')} != base {self.base_total}"
        return None

    # ---------- 全局校验（complete 前） ----------
    def global_validate(self, m: dict) -> list[str]:
        errs: list[str] = []
        provider_pages = m.get("pages_total")
        if not provider_pages or int(provider_pages) < 1:
            errs.append("pages_total invalid")
            return errs
        provider_pages = int(provider_pages)
        present = set(m.get("successful_pages") or [])
        if present != set(range(1, provider_pages + 1)):
            errs.append(f"pages not contiguous 1..{provider_pages}: {sorted(present)}")
        if m.get("failed_pages") or m.get("cancelled_pages"):
            errs.append("failed/cancelled pages present before complete")
        for path in self.ns.glob("page-*.json"):
            if path.name == "manifest.json":
                continue
            try:
                pg = int(path.stem.rsplit("-", 1)[1])
            except (ValueError, IndexError):
                errs.append(f"bad filename {path.name}")
                continue
            if pg > provider_pages:
                errs.append(f"page beyond provider range: {pg}")
        seen_fp: dict[str, int] = {}
        for page in range(1, provider_pages + 1):
            ok, reason = self.validate_cached_page(page)
            if not ok:
                errs.append(f"page {page} cache invalid: {reason}")
                continue
            data = ((self.read_cached(page)) or {}).get("data") or {}
            fp = page_fingerprint(data.get("items") or [])
            if fp in seen_fp:
                errs.append(f"duplicate fingerprint: page {page} == page {seen_fp[fp]}")
            seen_fp[fp] = page
        return errs

    # ---------- 主流程 ----------
    def run(self) -> int:
        self._m = self.load_manifest()
        m = self._m
        m["timestamps"].append(time.time())

        # 0. 上一批 snapshot_changed：清理本参数命名空间的页状态后重新完整采集。
        #    Fix2.3: request_audit/retry_lineage/timestamps 作为历史审计**保留**，
        #    不静默丢失；仅重置当前快照的页/基准/请求状态。
        if m.get("snapshot_changed"):
            for path in self.ns.glob("page-*.json"):
                path.unlink(missing_ok=True)
            for k in ("successful_pages", "failed_pages", "cancelled_pages",
                      "unrequested_pages", "requested_pages"):
                m[k] = []
            m["pages_total"] = None
            m["rows_total"] = None
            m["unique_asins"] = None
            m["duplicate_asins"] = None
            m["snapshot_changed"] = False
            m["base_snapshot"] = None
            m["status"] = "running"
            m["timestamps"].append(time.time())
            print("[reset] previous run ended snapshot_changed; page state cleared, "
                  "request_audit history kept, fresh snapshot collection starts")

        # 1. page 1 建立基准
        if not self.valid_cached(1):
            self.page_path(1).unlink(missing_ok=True)
            body, err, outcome = self.fetch_with_retry(1, purpose="initial")
            if err:
                self.finish(m, "partial", f"page-1-failed: {err}")
                return 2
            self.cache_page(1, body)
            m["successful_pages"] = sorted(set(m["successful_pages"]) | {1})
        else:
            self.audit({"page": 1, "purpose": "cache_hit", "attempt": 0,
                        "started_at": None, "completed_at": time.time(),
                        "result": "success", "error_type": None, "cache_hit": True})
        d1 = (self.read_cached(1) or {}).get("data") or {}
        self.base_pages = int(d1.get("pages") or 0)
        self.base_total = d1.get("total")
        m["pages_total"] = self.base_pages
        m["rows_total"] = self.base_total
        print(f"[probe] total={m['rows_total']} pages={m['pages_total']} "
              f"resp_page={d1.get('page')} items={len(d1.get('items') or [])} hash={self.hash[:12]}…")
        if self.base_pages < 1:
            self.finish(m, "partial", "provider-reported-pages-invalid")
            return 2
        self.persist()

        # 2. 异常缓存清理（Fix2.2：code/page/items/pages/total/指纹）
        for page in list(m["successful_pages"]):
            ok, reason = self.validate_cached_page(page)
            if not ok:
                self.page_path(page).unlink(missing_ok=True)
                m["successful_pages"].remove(page)
                self.persist(lambda mm: None)  # 持久化上面修改
                self.audit({"page": page, "purpose": "cache_invalid_cleared", "attempt": 0,
                            "started_at": None, "completed_at": time.time(),
                            "result": "failed", "error_type": reason, "cache_hit": True})
                print(f"[cleanup] page {page} cache invalid ({reason}), cleared")
        # 指纹重复缓存页：保留最小页码，删除并补拉其余
        fp_map: dict[str, int] = {}
        for page in sorted(m["successful_pages"]):
            data = ((self.read_cached(page)) or {}).get("data") or {}
            fp = page_fingerprint(data.get("items") or [])
            if fp in fp_map:
                self.page_path(page).unlink(missing_ok=True)
                m["successful_pages"].remove(page)
                self.audit({"page": page, "purpose": "cache_invalid_cleared", "attempt": 0,
                            "started_at": None, "completed_at": time.time(),
                            "result": "failed", "error_type": "duplicate-fingerprint-cache",
                            "cache_hit": True})
                print(f"[cleanup] page {page} duplicate-fingerprint with page {fp_map[fp]}, cleared")
            else:
                fp_map[fp] = page

        # 3. 深度边界探测
        boundary_probe = min(21, self.base_pages)
        if boundary_probe > 1 and boundary_probe not in m["successful_pages"]:
            body, err, outcome = self.fetch_with_retry(boundary_probe, purpose="probe",
                                                       allow_page1_refresh=True)
            if err:
                if outcome == "snapshot_changed":
                    self.finish(m, "partial", "snapshot-changed-during-probe: market snapshot changed; "
                                               "next run will clear this namespace and re-collect")
                elif err.startswith("pages-conflict") or err.startswith("total-conflict"):
                    self.finish(m, "partial",
                                f"pagination-semantics-conflict: probe page {boundary_probe} {err}")
                else:
                    self.finish(m, "partial",
                                f"provider-pagination-depth-limit: page {boundary_probe} unreachable ({err}); "
                                f"provider_pages={self.base_pages}, size={self.args.size} => 数据源实际最多可访问约 "
                                f"{(boundary_probe - 1) * self.args.size} 条，不得声明全量")
                return 2
            self.cache_page(boundary_probe, body)
            m["successful_pages"] = sorted(set(m["successful_pages"]) | {boundary_probe})
            print(f"[probe] page {boundary_probe} reachable, full range 1..{self.base_pages} ok")

        # 4. 计入有效缓存命中页（不产生真实请求）
        for page in range(1, self.base_pages + 1):
            if page not in m["successful_pages"] and self.valid_cached(page):
                m["successful_pages"] = sorted(set(m["successful_pages"]) | {page})
                self.audit({"page": page, "purpose": "cache_hit", "attempt": 0,
                            "started_at": None, "completed_at": time.time(),
                            "result": "success", "error_type": None, "cache_hit": True})
        missing = sorted(set(range(1, self.base_pages + 1)) - set(m["successful_pages"]))
        for p in [p for p in missing if p in m["failed_pages"]]:
            m["failed_pages"].remove(p)
        print(f"[plan] range 1..{self.base_pages}, cached ok {len(m['successful_pages'])}, "
              f"to fetch {len(missing)} pages")
        self.persist()

        # 5. 有界调度（Fix2.1）+ future 分类（Fix2.2: 取消未执行 -> cancelled_pages）
        fatal = False
        fatal_reason = None
        try:
            with ThreadPoolExecutor(max_workers=MAX_INFLIGHT) as ex:
                todo = list(missing)
                inflight: dict[Any, int] = {}

                def submit_window():
                    while len(inflight) < MAX_INFLIGHT and todo:
                        pg = todo.pop(0)
                        inflight[ex.submit(self.attempt_once, pg)] = pg

                submit_window()
                while inflight and not fatal:
                    done, _ = wait(list(inflight), return_when=FIRST_COMPLETED)
                    for fut in list(done):
                        pg = inflight.pop(fut)
                        try:
                            ok, err = fut.result()
                        except CancelledError:
                            # 取消成功且未实际开始 -> cancelled，不进 failed_pages
                            if pg not in m["successful_pages"]:
                                m["cancelled_pages"] = sorted(set(m["cancelled_pages"]) | {pg})
                                self.audit({"page": pg, "purpose": "cancelled", "attempt": 0,
                                            "started_at": None, "completed_at": time.time(),
                                            "result": "cancelled", "error_type": "cancelled-before-start",
                                            "cache_hit": False})
                            continue
                        if ok:
                            m["successful_pages"] = sorted(set(m["successful_pages"]) | {pg})
                            print(f"[ok]   page {pg:4d}")
                            continue
                        # 失败 -> 串行重试窗口（暂停提交新页）
                        retry_ok = False
                        last_err = err
                        for _r in range(MAX_RETRY - 1):
                            time.sleep(RETRY_SLEEP)
                            if not self.page1_refreshed and (last_err.startswith("pages-conflict")
                                                             or last_err.startswith("total-conflict")):
                                outcome = self.refresh_page1()
                                if outcome == "same":
                                    self.page1_refreshed = True
                                elif outcome == "changed":
                                    fatal = True
                                    fatal_reason = "snapshot-changed-during-page-fetch: market snapshot changed; " \
                                                   "next run will clear this namespace and re-collect"
                                    break
                            if fatal:
                                break
                            body2, err2 = self.fetch_once(pg, "retry")
                            last_err = err2
                            if err2 is None:
                                data = body2.get("data") or {}
                                fp = page_fingerprint(data.get("items") or [])
                                if any(self.fp_matches_cached(fp, other) for other in m["successful_pages"]):
                                    last_err = "duplicate-fingerprint with an existing page"
                                    continue
                                self.cache_page(pg, body2)
                                m["successful_pages"] = sorted(set(m["successful_pages"]) | {pg})
                                print(f"[ok]   page {pg:4d} (retry)")
                                retry_ok = True
                                break
                        if retry_ok:
                            continue
                        if fatal:
                            break
                        # 已开始且失败 -> failed_pages
                        m["failed_pages"] = sorted(set(m["failed_pages"]) | {pg})
                        fatal = True
                        fatal_reason = f"page-{pg}-unrecoverable: {last_err}"
                        print(f"[fail] page {pg:4d}: {last_err} (exhausted)")
                        # 取消尚未开始任务；等在途结束并分类记录
                        for f in list(inflight):
                            f.cancel()
                        while inflight:
                            dd, _ = wait(list(inflight), return_when=FIRST_COMPLETED)
                            for f in list(dd):
                                pg2 = inflight.pop(f)
                                try:
                                    ok2, err2 = f.result()
                                except CancelledError:
                                    if pg2 not in m["successful_pages"]:
                                        m["cancelled_pages"] = sorted(set(m["cancelled_pages"]) | {pg2})
                                        self.audit({"page": pg2, "purpose": "cancelled", "attempt": 0,
                                                    "started_at": None, "completed_at": time.time(),
                                                    "result": "cancelled", "error_type": "cancelled-before-start",
                                                    "cache_hit": False})
                                    continue
                                if ok2:
                                    m["successful_pages"] = sorted(set(m["successful_pages"]) | {pg2})
                                    print(f"[ok]   page {pg2:4d} (inflight, recorded)")
                                else:
                                    m["failed_pages"] = sorted(set(m["failed_pages"]) | {pg2})
                                    print(f"[fail] page {pg2:4d} (inflight, recorded): {err2}")
                        break
                    if fatal:
                        break
                    submit_window()
        except Exception as e:
            fatal = True
            fatal_reason = f"scheduler-exception: {e}"

        m["unrequested_pages"] = sorted(set(range(1, self.base_pages + 1))
                                        - set(m["successful_pages"]) - set(m["failed_pages"])
                                        - set(m["cancelled_pages"]))

        # 6. 汇总去重统计
        merged: dict[str, dict] = {}
        dup = 0
        for page in sorted(m["successful_pages"]):
            data = (self.read_cached(page) or {}).get("data") or {}
            for item in data.get("items") or []:
                asin = str(item.get("asin") or "").strip().upper()
                if not asin or asin in merged:
                    dup += 1
                    continue
                merged[asin] = item
        m["unique_asins"] = len(merged)
        m["duplicate_asins"] = dup
        m["timestamps"].append(time.time())
        self.persist()

        if fatal:
            self.finish(m, "partial", fatal_reason)
            return 3

        # 7. complete 前：续传成功后 cancelled 页已全部补齐 -> 清除残留 cancelled 记录
        #    （Fix2.3: cancelled_pages 只反映"最终仍未执行"的取消；成功补齐后不得残留，
        #    否则 global_validate 会因 cancelled 非空误判 partial）
        resolved = set(m["cancelled_pages"]) & set(m["successful_pages"])
        if resolved:
            m["cancelled_pages"] = sorted(set(m["cancelled_pages"]) - resolved)
            self.persist(lambda mm: None)
        if not m["failed_pages"] and m["successful_pages"] == list(range(1, int(m["pages_total"]) + 1)):
            m["cancelled_pages"] = []
            m["unrequested_pages"] = []
            self.persist(lambda mm: None)

        # 8. complete 前最终全局校验
        gerrs = self.global_validate(m)
        if gerrs:
            self.finish(m, "partial", "global-validation-failed: " + "; ".join(gerrs[:5]))
            return 3
        if len(m["successful_pages"]) >= self.base_pages and not m["failed_pages"]:
            self.finish(m, "complete", None)
            print(f"[done] COMPLETE: pages 1..{self.base_pages}, unique ASIN {len(merged)}, dup {dup}")
            return 0
        self.finish(m, "partial", f"incomplete: {len(m['successful_pages'])}/{self.base_pages} pages")
        return 3

    def fp_matches_cached(self, fp: str, other: int) -> bool:
        data = ((self.read_cached(other)) or {}).get("data") or {}
        return page_fingerprint(data.get("items") or []) == fp

    def attempt_once(self, page: int) -> tuple[bool, str]:
        """单次尝试（线程池）；成功则原子写缓存。"""
        body, err = self.fetch_once(page, "page")
        if err:
            return False, err
        data = body.get("data") or {}
        fp = page_fingerprint(data.get("items") or [])
        for path in self.ns.glob("page-*.json"):
            if path.name == "manifest.json":
                continue
            try:
                other = int(path.stem.rsplit("-", 1)[1])
            except (ValueError, IndexError):
                continue
            if other == page:
                continue
            if self.fp_matches_cached(fp, other):
                return False, f"duplicate-fingerprint with page {other}"
        self.cache_page(page, body)
        self.persist(lambda mm: None)  # 页面成功缓存后立即持久化
        return True, ""

    def finish(self, m: dict, status: str, reason: str | None):
        m["status"] = status
        m["failure_reason"] = reason
        m["timestamps"].append(time.time())
        self.persist()
        print(f"[status] {status}" + (f" reason={reason}" if reason else ""))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="SellerSprite keyword-market full pagination collector (Fix2.2)")
    p.add_argument("--task-dir", required=True)
    p.add_argument("--keyword", required=True)
    p.add_argument("--marketplace", required=True)
    p.add_argument("--month", required=True)
    p.add_argument("--match-type", type=int, default=FIXED_MATCH_TYPE)
    p.add_argument("--size", type=int, default=FIXED_SIZE)
    p.add_argument("--variation", default=FIXED_VARIATION)
    p.add_argument("--return-fields", default=DEFAULT_RETURN_FIELDS)
    p.add_argument("--sort", default=None)
    p.add_argument("--max-workers", type=int, default=MAX_INFLIGHT)
    args = p.parse_args()
    problems = []
    if args.match_type != FIXED_MATCH_TYPE:
        problems.append(f"matchType must be {FIXED_MATCH_TYPE} (exact); got {args.match_type} — "
                        "matchType=2 is a fuzzy OR broad pool and is forbidden")
    if args.size != FIXED_SIZE:
        problems.append(f"size must be {FIXED_SIZE}; got {args.size}")
    if args.variation != FIXED_VARIATION:
        problems.append(f"variation must be {FIXED_VARIATION} (exclude child variations); got {args.variation}")
    # Fix2.3: returnFields 强制等于正式完整字段；sort 强制为 None（参与 param_hash，禁止漂移）
    if args.return_fields != DEFAULT_RETURN_FIELDS:
        problems.append("returnFields must equal the fixed full 38-column DEFAULT_RETURN_FIELDS")
    if args.sort not in (None, ""):
        problems.append(f"sort must be None; got {args.sort!r}")
    if problems:
        p.error("; ".join(problems))
    return args


if __name__ == "__main__":
    args = parse_args()
    raise SystemExit(Collector(args).run())
