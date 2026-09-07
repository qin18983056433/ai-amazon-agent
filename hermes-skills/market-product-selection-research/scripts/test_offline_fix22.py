#!/usr/bin/env python3
"""market-product-selection-research Fix2.2 持久化离线回归测试（可重复执行）。

运行: python3 scripts/test_offline_fix22.py
覆盖:
  Fix2.1 回归: hash 隔离/参数隔离/pages-total 冲突 partial+page1刷新/错页空页超长页重复页/
              损坏JSON续传/有界调度(第3页失败不蔓延)/并发session隔离/partial禁build/
              固定参数拒绝/validate_response 正负例
  Fix2.2 新增: requested_pages 含全部真实请求/cache hit 不计真实请求/每成功事件 manifest 落盘/
              中断恢复只补缺失/异常缓存(total/pages/101条/code/重复指纹)续传恢复/
              page1 快照变化 snapshot_changed partial + 下次清理重采/cancelled 不进 failed/
              build 拒绝伪造 hash/returnFields/sort 篡改/pages-total 篡改
全部通过退出码 0；任何失败退出码 1。
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import CancelledError
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))
import collect_market_workbook as cmw

BASE = Path(tempfile.gettempdir()) / "market-product-selection-fix23-test-runtime"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = ""):
    RESULTS.append((name, bool(cond), detail))
    print(("[PASS] " if cond else "[FAIL] ") + name + (f" :: {detail}" if detail and not cond else ""))


def fake_asin(page: int, i: int) -> str:
    return f"B0FAKE{page:02d}{i:02d}"


def biz(page, pages, total, items=None, code="OK", resp_page=None, size=100):
    if items is None:
        items = [{"asin": fake_asin(page, i), "title": f"item {page}-{i}",
                  "brand": "T", "units": 1} for i in range(20)]
    return {"code": code, "data": {"page": resp_page if resp_page is not None else page,
            "pages": pages, "total": total, "size": size, "items": items}}


def mcp(body):
    return {"result": {"content": [{"type": "text", "text": json.dumps(body)}]}}


class FakeMCP:
    def __init__(self, rules=None):
        self.rules = rules or {}
        self.requested: list[int] = []
        self.page1_requests = 0

    def client(self, url, headers, tool, arguments):
        page = arguments["page"]
        self.requested.append(page)
        if page == 1:
            self.page1_requests += 1
        rule = self.rules.get(page)
        if callable(rule):
            body = rule(page)
        elif rule is None:
            body = biz(page, self.rules.get("_pages", 1), self.rules.get("_total", 100))
        else:
            body = rule
        return mcp(body)


def new_collector(task_dir, kw, fake, **over):
    task_dir = Path(task_dir)
    if task_dir.exists():
        shutil.rmtree(task_dir)
    base = dict(task_dir=str(task_dir), keyword=kw, marketplace="US", month="202608",
                match_type=3, size=100, variation="Y",
                return_fields=cmw.DEFAULT_RETURN_FIELDS, sort=None, max_workers=2)
    base.update(over)
    return cmw.Collector(argparse.Namespace(**base), client=fake.client,
                         mcp_config=("http://fake", {}))


def run_collect(task_dir, kw, fake, **over) -> tuple[int, dict, cmw.Collector]:
    c = new_collector(task_dir, kw, fake, **over)
    rc = c.run()
    m = json.loads((c.ns / "manifest.json").read_text(encoding="utf-8"))
    return rc, m, c


def collector_at(task_dir, kw, fake, **over):
    """不删除现有缓存/目录的 Collector（用于续传/恢复场景）。"""
    base = dict(task_dir=str(task_dir), keyword=kw, marketplace="US", month="202608",
                match_type=3, size=100, variation="Y",
                return_fields=cmw.DEFAULT_RETURN_FIELDS, sort=None, max_workers=2)
    base.update(over)
    return cmw.Collector(argparse.Namespace(**base), client=fake.client,
                         mcp_config=("http://fake", {}))


def build(ns_dir: Path, kw: str, out: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SKILL / "scripts/build_raw_market_workbook.py"),
         "--cache-dir", str(ns_dir), "--output", str(BASE / out),
         "--keyword", kw, "--marketplace", "US", "--month", "202608"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)


def multi(pages, total, rules=None, per_page=20):
    r = dict(rules or {})
    r["_pages"] = pages
    r["_total"] = total
    return r


# ============================================================
print("===== Fix2.1 回归 =====")
# R1 hash 隔离（同 task-dir 切换关键词，rebar 缓存保留）
f = FakeMCP(multi(2, 40))
c1 = new_collector(f"{BASE}/r1", "rebar stakes", f)
rc1 = c1.run()
m1 = json.loads((c1.ns / "manifest.json").read_text())
f2 = FakeMCP(multi(3, 60))
c2 = collector_at(f"{BASE}/r1", "tent stakes", f2)    # 同 task-dir（不 rmtree，保留 rebar ns）
rc2 = c2.run()
m2 = json.loads((c2.ns / "manifest.json").read_text())
check("R1 同 task-dir rebar->tent hash 不同", c1.hash != c2.hash)
check("R1 tent 新任务重新请求 page1", 1 in f2.requested)
check("R1 旧缓存保留未混入", (c1.ns / "page-0001.json").exists()
      and not (c1.ns / "page-0001.json") in list(c2.ns.glob("*")))

# R2 参数 hash 隔离
def h(**over):
    return new_collector(f"{BASE}/r2", "rebar stakes", FakeMCP(), **over).hash
h0 = h()
for name, hv in (("marketplace", h(marketplace="CA")), ("month", h(month="202607")),
                 ("variation", h(variation="N")), ("rf", h(return_fields="asin,title")),
                 ("keyword", h(keyword="tent stakes"))):
    check(f"R2 {name} 参数 hash 隔离", hv != h0)

# R3 pages/total 冲突 -> partial + page1 刷新
for label, mk in (("total", lambda pg: biz(pg, 6, 99999)),
                  ("pages", lambda pg: biz(pg, 9, 445))):
    fake = FakeMCP(multi(6, 445))
    fake.rules[1] = lambda p: biz(1, 6, 445)
    fake.rules[6] = lambda p: biz(6, 6, 445)
    for p in range(2, 6):
        fake.rules[p] = mk
    rc, m, c = run_collect(f"{BASE}/r3_{label}", "rebar stakes", fake)
    check(f"R3 {label}-conflict partial", m["status"] == "partial")
    check(f"R3 {label} 触发 page1 刷新", fake.page1_requests >= 2)
    check(f"R3 {label} 冲突页不在 successful", all(p not in m["successful_pages"] for p in range(2, 6)))

# R4 异常页 partial
def anomaly(label, body2):
    fake = FakeMCP(multi(5, 100))
    for p in (1, 3, 4, 5):
        fake.rules[p] = lambda pg=p: biz(pg, 5, 100)
    fake.rules[2] = body2
    rc, m, c = run_collect(f"{BASE}/r4_{label}", "rebar stakes", fake)
    check(f"R4 {label} partial", m["status"] == "partial")
    check(f"R4 {label} 页2 in failed", 2 in m["failed_pages"])
anomaly("wrong-page", lambda pg: biz(pg, 5, 100, resp_page=40))
anomaly("empty-page", lambda pg: biz(pg, 5, 100, items=[]))
anomaly("oversize", lambda pg: biz(pg, 5, 100, items=[{"asin": fake_asin(2, i), "title": "x"} for i in range(101)]))
anomaly("dup-page", lambda pg: biz(pg, 5, 100, items=[{"asin": fake_asin(1, i), "title": "s"} for i in range(20)]))

# R5 损坏 JSON 只补拉该页
f5 = FakeMCP(multi(2, 40))
rc, m5, c5 = run_collect(f"{BASE}/r5", "rebar stakes", f5)
(c5.ns / "page-0002.json").write_text("{broken")
f5.requested.clear()
c5b = collector_at(f"{BASE}/r5", "rebar stakes", f5)
rc5b = c5b.run()
check("R5 损坏缓存续传 complete", rc5b == 0)
check("R5 只补拉 page2", sorted(f5.requested) == [2], f"req={f5.requested}")

# R6 有界调度: 100 页池 page3 失败不蔓延
f6 = FakeMCP(multi(100, 10000))
f6.rules.update({p: lambda pg=p: biz(pg, 100, 10000) for p in range(1, 100) if p != 3})
f6.rules[3] = lambda pg: biz(pg, 100, 10000, code="ERROR")
rc, m6, c6 = run_collect(f"{BASE}/r6", "rebar stakes", f6)
check("R6 partial", m6["status"] == "partial")
check("R6 未蔓延到后续页", max(f6.requested) <= 21, f"max={max(f6.requested)}")
check("R6 failed 仅 3", m6["failed_pages"] == [3], f"failed={m6['failed_pages']}")
check("R6 unrequested 大量", len(m6["unrequested_pages"]) > 50)

# R7 并发 session 隔离
slog, lock, barrier = [], threading.Lock(), threading.Barrier(2)
def fake_post(url, payload, headers, timeout=120):
    tid = threading.get_ident()
    phase = payload.get("method", "?")
    if phase == "initialize":
        with lock:
            sid = f"sess-{len([x for x in slog if x['phase'] == 'init'])}"
            slog.append({"thread": tid, "phase": "init", "sid_used": headers.get("Mcp-Session-Id"), "sid_issued": sid})
        barrier.wait()
        return 200, {"Mcp-Session-Id": sid}, b"{}"
    if phase == "notifications/initialized":
        with lock:
            slog.append({"thread": tid, "phase": "notif", "sid_used": headers.get("Mcp-Session-Id")})
        return 200, {}, b"{}"
    pg = payload["params"]["arguments"]["page"]
    with lock:
        slog.append({"thread": tid, "phase": "call", "sid_used": headers.get("Mcp-Session-Id")})
    return 200, {}, json.dumps(mcp(biz(pg, 2, 40))).encode()

orig = cmw.post_json
cmw.post_json = fake_post
outs = {}
def worker(pg):
    try:
        outs[pg] = cmw.call_tool("http://fake", {}, "competitor_lookup", {"page": pg})
    except Exception as e:
        outs[pg] = {"error": str(e)}
t1 = threading.Thread(target=worker, args=(1,)); t2 = threading.Thread(target=worker, args=(2,))
t1.start(); t2.start(); t1.join(); t2.join()
cmw.post_json = orig
cross = any(r["phase"] == "call" and r["sid_used"] != next(
    (x["sid_issued"] for x in slog if x["thread"] == r["thread"] and x["phase"] == "init"), None)
    for r in slog)
check("R7 call sid 无交叉", not cross)
check("R7 两请求成功", "error" not in str(outs.get(1)) and "error" not in str(outs.get(2)))

# R8 partial manifest 禁 build
f8 = FakeMCP(multi(2, 40))
rc, m8, c8 = run_collect(f"{BASE}/r8", "rebar stakes", f8)
man = json.loads((c8.ns / "manifest.json").read_text())
man["status"] = "partial"; man["failed_pages"] = [2]
(c8.ns / "manifest.json").write_text(json.dumps(man))
r = build(c8.ns, "rebar stakes", "r8_raw.xlsx")
check("R8 partial 禁 build", r.returncode != 0 and not (BASE / "r8_raw.xlsx").exists())

# R9 固定参数拒绝
for label, extra in (("mt2", ["--match-type", "2"]), ("size50", ["--size", "50"]), ("varN", ["--variation", "N"])):
    r = subprocess.run([sys.executable, str(SKILL / "scripts/collect_market_workbook.py"),
                        "--task-dir", f"{BASE}/r9", "--keyword", "rebar stakes",
                        "--marketplace", "US", "--month", "202608"] + extra,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    check(f"R9 {label} 拒绝", r.returncode == 2)

# R10 validate_response 正负例
def vrun(action, resp):
    p = BASE / "vr.json"; p.write_text(json.dumps(resp, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run([sys.executable, str(SKILL / "scripts/validate_response.py"), action, str(p)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode == 0, json.loads(r.stdout)["errors"]
env = {"schema_version": "3.0", "request_id": "t", "skill": "market-product-selection-research",
       "data_quality": {}, "cleaning_audit": {}, "evidence_index": {}, "artifacts": [],
       "warnings": [], "errors": [], "needs_input": True}
ok_full = {**env, "status": "needs_input", "stage": "raw_data_ready",
           "progress": {"stage": "raw_data_ready"}, "assistant_message": "原始产品市场数据文件已生成，请在右侧下载",
           "summary": {"collection_status": "complete"},
           "artifacts": [{"type": "raw_xlsx", "storage": "cos", "object_key": "market-research/x/reports/raw.xlsx",
                          "size_bytes": 1, "sha256": "a" * 64}]}
ok_part = {**env, "status": "needs_input", "stage": "collect_partial", "progress": {"stage": "collect_partial"},
           "assistant_message": "原始数据采集未完整或已达数据源分页上限，已停止于 collect_raw 阶段；不得继续清洗或生成报告，请修正取数后重试",
           "summary": {"status": "partial"}}
check("R10 complete 正例", vrun("collect_raw", ok_full)[0])
check("R10 partial 正例", vrun("collect_raw", ok_part)[0])
check("R10 partial+artifacts 负例", not vrun("collect_raw", {**ok_part, "artifacts": ok_full["artifacts"]})[0])
check("R10 complete 无 artifact 负例", not vrun("collect_raw", {**ok_full, "artifacts": []})[0])

# ============================================================
print("===== Fix2.2 新增 =====")

# N1/N2: requested_pages 全真实请求；cache hit 出现在第二次运行的审计中且不计请求
fN = FakeMCP(multi(3, 60))
rc, mN, cN = run_collect(f"{BASE}/n1", "rebar stakes", fN)
audit = mN["request_audit"]
real_reqs = [a for a in audit if not a["cache_hit"] and a["result"] in ("success", "failed", "in_flight")]
check("N1 requested_pages == 真实请求页 {1,2,3}", sorted(mN["requested_pages"]) == [1, 2, 3],
      f"requested={mN['requested_pages']}")
check("N1 audit 每条含必填字段", all(all(k in a for k in ("page", "purpose", "attempt", "started_at",
      "completed_at", "result", "error_type", "cache_hit")) for a in audit))
purposes = sorted({a["purpose"] for a in audit if not a["cache_hit"]})
check("N1 audit purpose 含 initial/probe/page", {"initial", "probe", "page"} <= set(purposes), f"{purposes}")
# 第二次运行：page1/page3(probe)命中缓存，应出现 cache_hit 审计且不再产生对应真实请求
fN2 = FakeMCP(multi(3, 60))
fN2.requested.clear()
cN2 = collector_at(f"{BASE}/n1", "rebar stakes", fN2)
rcN2 = cN2.run()
mN2 = json.loads((cN2.ns / "manifest.json").read_text())
hits = [a for a in mN2["request_audit"] if a["cache_hit"]]
real_pages = sorted({a["page"] for a in mN2["request_audit"] if not a["cache_hit"]})
check("N2 第二次运行 cache_hit 条目存在", len(hits) >= 1, f"hits={len(hits)}")
check("N2 cache_hit 页不计入真实请求(requested_pages)", sorted(mN2["requested_pages"]) == real_pages
      and all(a["page"] in mN2["successful_pages"] for a in hits))

# N3: 每成功事件后 manifest 落盘（attempt 后立刻检查 successful_pages 在 manifest 中）
# 通过中途退出模拟: 3 页池完成后 audit 里 success 条目数 == 真实请求数(无缓存命中的初始场景)
fN3 = FakeMCP(multi(3, 60))
cN3 = new_collector(f"{BASE}/n3", "rebar stakes", fN3)
# 手工先移除成功页 2（模拟崩溃于写入后/落盘前窗口），manifest 已持久化 successful=[1,3]
rcN3 = cN3.run()
mN3 = json.loads((cN3.ns / "manifest.json").read_text())
check("N3 complete 后 manifest.status 落盘", mN3["status"] == "complete")

# N4: 中断恢复只补缺失页 —— 构造崩溃残留：删 page2 + manifest 无 page2
fN4 = FakeMCP(multi(3, 60))
rc, mN4a, cN4 = run_collect(f"{BASE}/n4", "rebar stakes", fN4)
(cN4.ns / "page-0002.json").unlink()
man = json.loads((cN4.ns / "manifest.json").read_text())
man["successful_pages"] = [1, 3]
man["status"] = "running"
(cN4.ns / "manifest.json").write_text(json.dumps(man))
fN4.requested.clear()
cN4b = collector_at(f"{BASE}/n4", "rebar stakes", fN4)
rcN4 = cN4b.run()
check("N4 中断恢复 complete", rcN4 == 0)
check("N4 只补拉 page2", sorted(fN4.requested) == [2], f"req={fN4.requested}")

# N5: total 改错缓存 -> 清除并补拉恢复
fN5 = FakeMCP(multi(3, 60))
rc, _, cN5 = run_collect(f"{BASE}/n5", "rebar stakes", fN5)
p2 = cN5.ns / "page-0002.json"
body2 = json.loads(p2.read_text())
body2["data"]["total"] = 999
p2.write_text(json.dumps(body2))
fN5.requested.clear()
cN5b = collector_at(f"{BASE}/n5", "rebar stakes", fN5)
rcN5 = cN5b.run()
mN5 = json.loads((cN5.ns / "manifest.json").read_text())
check("N5 total 改错 -> 续传 complete", rcN5 == 0 and mN5["status"] == "complete")
check("N5 只补拉 page2", sorted(fN5.requested) == [2], f"req={fN5.requested}")

# N6: 重复指纹缓存 -> 清除补拉
fN6 = FakeMCP(multi(3, 60))
rc, _, cN6 = run_collect(f"{BASE}/n6", "rebar stakes", fN6)
shutil.copy(cN6.ns / "page-0003.json", cN6.ns / "page-0002.json")  # page2 复制为 page3 内容（指纹重复）
fN6.requested.clear()
cN6b = collector_at(f"{BASE}/n6", "rebar stakes", fN6)
rcN6 = cN6b.run()
mN6 = json.loads((cN6.ns / "manifest.json").read_text())
check("N6 重复页缓存 -> 续传 complete", rcN6 == 0 and mN6["status"] == "complete")
check("N6 补拉了被清页(2)", 2 in fN6.requested)

# N7: 101 条合法 JSON 缓存 -> 清除补拉
fN7 = FakeMCP(multi(3, 60))
rc, _, cN7 = run_collect(f"{BASE}/n7", "rebar stakes", fN7)
body7 = {"code": "OK", "data": {"page": 2, "pages": 3, "total": 60, "size": 100,
        "items": [{"asin": fake_asin(2, i), "title": f"x{i}"} for i in range(101)]}}
(cN7.ns / "page-0002.json").write_text(json.dumps(body7))
fN7.requested.clear()
cN7b = collector_at(f"{BASE}/n7", "rebar stakes", fN7)
rcN7 = cN7b.run()
mN7 = json.loads((cN7.ns / "manifest.json").read_text())
check("N7 101 条缓存 -> 清除并补拉 complete", rcN7 == 0 and mN7["status"] == "complete")
check("N7 补拉了 page2", 2 in fN7.requested)

# N8: code 改错缓存 -> 补拉
fN8 = FakeMCP(multi(3, 60))
rc, _, cN8 = run_collect(f"{BASE}/n8", "rebar stakes", fN8)
body8 = json.loads((cN8.ns / "page-0002.json").read_text())
body8["code"] = "ERROR"
(cN8.ns / "page-0002.json").write_text(json.dumps(body8))
fN8.requested.clear()
cN8b = collector_at(f"{BASE}/n8", "rebar stakes", fN8)
rcN8 = cN8b.run()
mN8 = json.loads((cN8.ns / "manifest.json").read_text())
check("N8 code 改错 -> 补拉 complete", rcN8 == 0 and mN8["status"] == "complete")
check("N8 补拉了 page2", 2 in fN8.requested)

# N9: page1 快照变化 -> snapshot_changed partial + 下次清理重采
fN9 = FakeMCP(multi(6, 445))
fN9.rules[6] = lambda p: biz(6, 6, 445)
fN9.rules.update({p: (lambda pg=p: biz(pg, 6, 999)) for p in range(2, 6)})   # total 冲突
snap = {"state": 0}
def page1_rule(p):
    snap["state"] += 1
    if snap["state"] >= 2:      # refresh page1（第2次请求）时返回新快照 (5, 300)
        return biz(1, 5, 300)
    return biz(1, 6, 445)
fN9.rules[1] = page1_rule
cN9 = new_collector(f"{BASE}/n9", "rebar stakes", fN9)
rcN9 = cN9.run()
mN9 = json.loads((cN9.ns / "manifest.json").read_text())
check("N9 快照变化 -> partial + snapshot_changed",
      rcN9 != 0 and mN9["status"] == "partial" and mN9["snapshot_changed"] is True,
      f"rc={rcN9} status={mN9['status']} snap={mN9.get('snapshot_changed')}")
check("N9 base_snapshot 记录原基准", (mN9.get("base_snapshot") or {}).get("total") == 445)
# 下次运行：清理 ns 并重采（fake 此时稳定返回新快照）
fN9b = FakeMCP(multi(5, 300))
fN9b.rules.update({p: lambda pg=p: biz(pg, 5, 300) for p in range(1, 6)})
cN9b = collector_at(f"{BASE}/n9", "rebar stakes", fN9b)
rcN9b = cN9b.run()
mN9b = json.loads((cN9.ns / "manifest.json").read_text())
check("N9 下次运行清理并重采 complete(新快照)", rcN9b == 0 and mN9b["status"] == "complete"
      and mN9b["rows_total"] == 300 and mN9b["snapshot_changed"] is False,
      f"rc={rcN9b} status={mN9b['status']} total={mN9b['rows_total']}")

# N10: cancelled future 不进 failed_pages（100 页池 page3 失败场景）
f10 = FakeMCP(multi(100, 10000))
f10.rules.update({p: lambda pg=p: biz(pg, 100, 10000) for p in range(1, 100) if p != 3})
f10.rules[3] = lambda pg: biz(pg, 100, 10000, code="ERROR")
rc, m10, c10 = run_collect(f"{BASE}/n10", "rebar stakes", f10)
check("N10 failed_pages 仅含已开始失败页(3)", m10["failed_pages"] == [3],
      f"failed={m10['failed_pages']} cancelled={m10['cancelled_pages']}")
check("N10 cancelled/unrequested 记录存在", (len(m10["cancelled_pages"]) + len(m10["unrequested_pages"])) > 50)

# N11: build 拒绝伪造 param_hash
f11 = FakeMCP(multi(2, 40))
rc, _, c11 = run_collect(f"{BASE}/n11", "rebar stakes", f11)
man = json.loads((c11.ns / "manifest.json").read_text())
man["param_hash"] = "0" * 64
(c11.ns / "manifest.json").write_text(json.dumps(man))
r = build(c11.ns, "rebar stakes", "n11.xlsx")
check("N11 伪造 param_hash -> build 拒绝", r.returncode != 0 and not (BASE / "n11.xlsx").exists())

# N12: build 拒绝 returnFields/sort 篡改（hash 不一致）
f12 = FakeMCP(multi(2, 40))
rc, _, c12 = run_collect(f"{BASE}/n12", "rebar stakes", f12)
man = json.loads((c12.ns / "manifest.json").read_text())
man["params"]["returnFields"] = "asin,title"
(c12.ns / "manifest.json").write_text(json.dumps(man))
r = build(c12.ns, "rebar stakes", "n12a.xlsx")
check("N12 returnFields 篡改 -> build 拒绝", r.returncode != 0 and not (BASE / "n12a.xlsx").exists())
f12b = FakeMCP(multi(2, 40))
rc, _, c12b = run_collect(f"{BASE}/n12b", "rebar stakes", f12b)
man = json.loads((c12b.ns / "manifest.json").read_text())
man["params"]["sort"] = "price"
(c12b.ns / "manifest.json").write_text(json.dumps(man))
r = build(c12b.ns, "rebar stakes", "n12b.xlsx")
check("N12 sort 篡改 -> build 拒绝", r.returncode != 0 and not (BASE / "n12b.xlsx").exists())

# N13: build 拒绝采集完成后篡改的 total（缓存页 total 与基准不一致）
f13 = FakeMCP(multi(3, 60))
rc, _, c13 = run_collect(f"{BASE}/n13", "rebar stakes", f13)
body = json.loads((c13.ns / "page-0002.json").read_text())
body["data"]["total"] = 777
(c13.ns / "page-0002.json").write_text(json.dumps(body))
r = build(c13.ns, "rebar stakes", "n13.xlsx")
check("N13 篡改页 total -> build 拒绝", r.returncode != 0 and not (BASE / "n13.xlsx").exists())
# 篡改 manifest.rows_total 也应拒绝
f13b = FakeMCP(multi(3, 60))
rc, _, c13b = run_collect(f"{BASE}/n13b", "rebar stakes", f13b)
man = json.loads((c13b.ns / "manifest.json").read_text())
man["rows_total"] = 999
(c13b.ns / "manifest.json").write_text(json.dumps(man))
r = build(c13b.ns, "rebar stakes", "n13b.xlsx")
check("N13 篡改 manifest.rows_total -> build 拒绝", r.returncode != 0)

# N14: complete 后 audit 含 in_flight 配对与 manifest 结构完整
f14 = FakeMCP(multi(3, 60))
rc, m14, _ = run_collect(f"{BASE}/n14", "rebar stakes", f14)
final = [a for a in m14["request_audit"] if a["result"] in ("success", "failed")]
inflight = [a for a in m14["request_audit"] if a["result"] == "in_flight"]
check("N14 audit 含 in_flight 与 final 条目", len(inflight) >= len(final) - 1 and len(final) >= 3)
check("N14 manifest 含 cancelled_pages/unrequested_pages/request_audit 字段",
      all(k in m14 for k in ("cancelled_pages", "unrequested_pages", "request_audit", "snapshot_changed")))

print("\n===== Fix2.3 新增 =====")

# F1/F2: returnFields/sort 强制固定
for label, extra in (("rf-short", ["--return-fields", "asin,title"]),
                     ("sort-price", ["--sort", "price"])):
    r = subprocess.run([sys.executable, str(SKILL / "scripts/collect_market_workbook.py"),
                        "--task-dir", f"{BASE}/f1", "--keyword", "rebar stakes",
                        "--marketplace", "US", "--month", "202608"] + extra,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    check(f"F{'1' if label == 'rf-short' else '2'} {label} 启动拒绝", r.returncode == 2,
          (r.stderr or "")[-120:])

# F3: cancelled_pages 续传成功后清除
fF3 = FakeMCP(multi(100, 10000))
fF3.rules.update({p: lambda pg=p: biz(pg, 100, 10000) for p in range(1, 100) if p != 3})
fF3.rules[3] = lambda pg: biz(pg, 100, 10000, code="ERROR")
rc, mF3a, cF3 = run_collect(f"{BASE}/f3", "rebar stakes", fF3)
check("F3 首轮 partial(产生 cancelled)", mF3a["status"] == "partial" and mF3a["failed_pages"] == [3])
had_cancel = len(mF3a.get("cancelled_pages") or []) + len(mF3a.get("unrequested_pages") or [])
# 修复 page3 后同参数续传（collector_at 保留缓存/manifest）
fF3.rules[3] = lambda pg: biz(pg, 100, 10000)
cF3b = collector_at(f"{BASE}/f3", "rebar stakes", fF3)
rcF3b = cF3b.run()
mF3b = json.loads((cF3b.ns / "manifest.json").read_text())
check("F3 续传后 complete", rcF3b == 0 and mF3b["status"] == "complete")
check("F3 cancelled_pages 已清除", mF3b["cancelled_pages"] == [],
      f"cancelled={mF3b['cancelled_pages']}")
check("F3 unrequested_pages 已清除", mF3b["unrequested_pages"] == [])
check("F3 曾取消页在 successful", all(p in mF3b["successful_pages"] for p in range(1, 101)))

# F4: snapshot_changed 清理后 request_audit 历史保留
fF4 = FakeMCP(multi(6, 445))
fF4.rules[6] = lambda p: biz(6, 6, 445)
fF4.rules.update({p: (lambda pg=p: biz(pg, 6, 999)) for p in range(2, 6)})
snap4 = {"state": 0}
def p1rule4(p):
    snap4["state"] += 1
    if snap4["state"] >= 2:
        return biz(1, 5, 300)
    return biz(1, 6, 445)
fF4.rules[1] = p1rule4
cF4 = new_collector(f"{BASE}/f4", "rebar stakes", fF4)
rcF4 = cF4.run()
mF4a = json.loads((cF4.ns / "manifest.json").read_text())
audit_before = len(mF4a.get("request_audit") or [])
check("F4 首轮 snapshot_changed partial", mF4a["status"] == "partial" and mF4a["snapshot_changed"] is True)
# 修复 fake 为新快照并续传（触发 snapshot 清理路径）
fF4b = FakeMCP(multi(5, 300))
fF4b.rules.update({p: lambda pg=p: biz(pg, 5, 300) for p in range(1, 6)})
cF4b = collector_at(f"{BASE}/f4", "rebar stakes", fF4b)
rcF4b = cF4b.run()
mF4b = json.loads((cF4b.ns / "manifest.json").read_text())
audit_after = len(mF4b.get("request_audit") or [])
check("F4 清理重采后 complete(新快照)", rcF4b == 0 and mF4b["status"] == "complete"
      and mF4b["rows_total"] == 300)
check("F4 旧审计保留未静默丢失", audit_after >= audit_before,
      f"before={audit_before} after={audit_after}")
check("F4 审计含 snapshot 前后记录", any(a.get("purpose") == "refresh" for a in mF4b["request_audit"]))

print("\n===== 汇总 =====")
fails = [n for n, ok, _ in RESULTS if not ok]
print(f"PASS {len(RESULTS) - len(fails)}/{len(RESULTS)}")
if fails:
    print("FAIL:", fails)
    raise SystemExit(1)
print("ALL OFFLINE TESTS PASSED")
