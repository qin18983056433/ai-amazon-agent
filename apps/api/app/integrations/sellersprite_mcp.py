from __future__ import annotations

import json
import random
import threading
import time
from datetime import datetime, timezone
import uuid
from typing import Any

import requests

REVIEW_PAGE_SIZE = 10


def normalize_review_date(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc).date().isoformat()
    if isinstance(value, str):
        token = value.strip()
        # MCP sometimes returns the timestamp as a string ("1740499200000").
        if token.isdigit() and len(token) in (10, 13):
            seconds = int(token) / 1000 if len(token) == 13 else int(token)
            return datetime.fromtimestamp(seconds, tz=timezone.utc).date().isoformat()
        return token
    return str(value or "")


def normalize_variant(value: Any) -> str:
    if isinstance(value, list):
        return " | ".join(str(item) for item in value)
    if isinstance(value, dict):
        return " | ".join(f"{key}:{item}" for key, item in value.items())
    return str(value or "")


class SellerSpriteMCP:
    """Minimal Streamable HTTP MCP client. The endpoint may contain a secret and must never be logged."""

    def __init__(self, url: str, timeout: int = 120, max_attempts: int = 3, requests_per_minute: int | None = None) -> None:
        if not url.startswith("https://"):
            raise ValueError("SellerSprite MCP必须使用HTTPS地址")
        self.url = url
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.minimum_interval = 60.0 / requests_per_minute if requests_per_minute and requests_per_minute > 0 else 0.0
        self.last_request_at = 0.0
        self.request_count = 0
        self._rate_lock = threading.Lock()
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json, text/event-stream", "Content-Type": "application/json"})
        self._request_id = 0
        self._initialize()

    def _decode(self, response: requests.Response) -> dict[str, Any]:
        response.raise_for_status()
        session_id = response.headers.get("Mcp-Session-Id")
        if session_id:
            with self._rate_lock:
                self.session.headers["Mcp-Session-Id"] = session_id
        if "text/event-stream" in response.headers.get("content-type", ""):
            events: list[dict[str, Any]] = []
            data_lines: list[str] = []

            def decode_values(value: str) -> list[dict[str, Any]]:
                candidates = [value, value.replace("\n", "")]
                last_error: json.JSONDecodeError | None = None
                for candidate in candidates:
                    try:
                        decoded = json.loads(candidate)
                        return [decoded] if isinstance(decoded, dict) else []
                    except json.JSONDecodeError as exc:
                        last_error = exc
                # Some gateways omit the blank separator between SSE events,
                # leaving several complete JSON-RPC objects concatenated.
                decoder = json.JSONDecoder()
                decoded_values: list[dict[str, Any]] = []
                candidate = value.replace("\n", "")
                position = 0
                while position < len(candidate):
                    while position < len(candidate) and candidate[position].isspace():
                        position += 1
                    if position >= len(candidate):
                        break
                    try:
                        decoded, position = decoder.raw_decode(candidate, position)
                    except json.JSONDecodeError:
                        raise RuntimeError("SellerSprite MCP返回的SSE事件不是完整JSON") from last_error
                    if isinstance(decoded, dict):
                        decoded_values.append(decoded)
                if not decoded_values:
                    raise RuntimeError("SellerSprite MCP返回的SSE事件不是完整JSON") from last_error
                return decoded_values

            def flush_event() -> None:
                if not data_lines:
                    return
                value = "\n".join(data_lines).strip()
                data_lines.clear()
                if not value or value == "[DONE]":
                    return
                events.extend(decode_values(value))

            for line in response.text.splitlines():
                if not line.strip():
                    flush_event()
                elif line.startswith("data:"):
                    fragment = line[5:].lstrip()
                    # A new JSON object without an SSE blank line is a new
                    # event unless the previous JSON fragment is incomplete.
                    if data_lines and fragment.startswith("{"):
                        combined = "".join(data_lines)
                        try:
                            json.loads(combined)
                        except json.JSONDecodeError:
                            pass
                        else:
                            flush_event()
                    data_lines.append(fragment)
            flush_event()
            if not events:
                raise RuntimeError("SellerSprite MCP返回空事件")
            return next((event for event in reversed(events) if "result" in event or "error" in event), events[-1])
        try:
            decoded = response.json()
        except (ValueError, requests.exceptions.JSONDecodeError):
            message = "MCP返回空响应" if not response.text.strip() else "MCP返回的响应不是有效JSON"
            raise RuntimeError(message) from None
        if not isinstance(decoded, dict):
            raise RuntimeError("MCP返回的JSON顶层不是对象")
        return decoded

    def _post(self, method: str, params: dict[str, Any] | None = None, *, notification: bool = False) -> dict[str, Any]:
        with self._rate_lock:
            self._request_id += 1
            request_id = self._request_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if not notification:
            payload["id"] = request_id
        response = None
        decoded_value: dict[str, Any] | None = None
        transient_error = ""
        for attempt in range(1, self.max_attempts + 1):
            with self._rate_lock:
                remaining = self.minimum_interval - (time.monotonic() - self.last_request_at)
                if remaining > 0:
                    time.sleep(remaining)
                self.request_count += 1
                # 请求发出前打点：并发下防止多个线程在首个请求完成前突发
                self.last_request_at = time.monotonic()
            try:
                response = self.session.post(self.url, json=payload, timeout=self.timeout)
            except requests.RequestException as exc:
                transient_error = f"MCP网络请求失败：{type(exc).__name__}"
                if attempt >= self.max_attempts:
                    raise RuntimeError(f"{transient_error}（已尝试{attempt}次）") from None
                time.sleep(min(2 ** (attempt - 1), 30) + random.uniform(0.1, 0.5))
                continue
            finally:
                pass
            if response.status_code == 429:
                if attempt >= self.max_attempts:
                    break
                retry_after = response.headers.get("Retry-After", "")
                try:
                    delay = min(float(retry_after), 60.0) if retry_after else min(2 ** (attempt - 1), 30)
                except ValueError:
                    delay = min(2 ** (attempt - 1), 30)
                time.sleep(delay + random.uniform(0.1, 0.5))
                continue
            if response.status_code >= 500:
                transient_error = f"MCP服务暂时不可用（HTTP {response.status_code}）"
                if attempt >= self.max_attempts:
                    break
                time.sleep(min(2 ** (attempt - 1), 30) + random.uniform(0.1, 0.5))
                continue
            if response.status_code >= 400:
                break
            if notification:
                return {}
            try:
                decoded_value = self._decode(response)
            except RuntimeError as exc:
                transient_error = str(exc)
                if attempt >= self.max_attempts:
                    break
                time.sleep(min(2 ** (attempt - 1), 30) + random.uniform(0.1, 0.5))
                continue
            break
        assert response is not None
        if response.status_code == 429:
            raise RuntimeError(
                f"MCP请求受限（HTTP 429，已等待并尝试{self.max_attempts}次）；请稍后从断点续跑"
            )
        if response.status_code >= 400:
            raise RuntimeError(f"MCP HTTP请求失败（状态码 {response.status_code}）")
        if decoded_value is None:
            raise RuntimeError(f"{transient_error or 'MCP返回空响应或无效JSON'}（已尝试{self.max_attempts}次，可从断点续跑）")
        value = decoded_value
        if value.get("error"):
            raise RuntimeError(f"SellerSprite MCP调用失败: {value['error'].get('message', '未知错误')}")
        return value.get("result", value)

    def _initialize(self) -> None:
        self._post("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "leping-review-intelligence", "version": "1.0.0"}})
        self._post("notifications/initialized", notification=True)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        result = self._post("tools/call", {"name": name, "arguments": arguments})
        if "structuredContent" in result:
            return result["structuredContent"]
        for item in result.get("content", []):
            if item.get("type") == "text":
                try:
                    return json.loads(item.get("text", ""))
                except json.JSONDecodeError:
                    continue
        return result


def extract_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list) and all(isinstance(item, dict) for item in payload):
        return payload
    if isinstance(payload, dict):
        for key in ("reviews", "items", "list", "data", "rows", "result"):
            value = payload.get(key)
            rows = extract_rows(value)
            if rows:
                return rows
    return []


def extract_total(payload: Any) -> int | None:
    if isinstance(payload, dict):
        for key in ("total", "totalCount", "total_count", "count"):
            value = payload.get(key)
            if isinstance(value, int) and value >= 0:
                return value
        for key in ("data", "result", "page"):
            total = extract_total(payload.get(key))
            if total is not None:
                return total
    return None


def _number(value: Any) -> float | int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        parsed = float(str(value).replace(",", "").replace("$", "").strip())
        return int(parsed) if parsed.is_integer() else parsed
    except ValueError:
        return None


def normalize_sales_trend(payload: Any, asin: str, source: str) -> list[dict[str, Any]]:
    """Normalize only dated MCP observations; never infer sales from BSR/reviews."""
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    month_keys = ("month", "date", "period", "statMonth", "yearMonth", "dataMonth")
    sales_keys = ("childUnitSales", "parentUnitSales", "sales", "salesVolume", "monthlySales", "units", "orders", "orderCount", "volume")
    revenue_keys = ("childSalesRevenue", "parentSalesRevenue", "revenue", "salesAmount", "monthlyRevenue", "salesRevenue", "amount", "turnover")

    def pick(item: dict[str, Any], keys: tuple[str, ...]) -> Any:
        lowered = {str(key).lower(): value for key, value in item.items()}
        return next((lowered[key.lower()] for key in keys if key.lower() in lowered and lowered[key.lower()] not in (None, "")), None)

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            period = pick(value, month_keys)
            sales = _number(pick(value, sales_keys))
            revenue = _number(pick(value, revenue_keys))
            if period not in (None, "") and (sales is not None or revenue is not None):
                month = str(period)[:10]
                key = (asin.upper(), month, source)
                if key not in seen:
                    seen.add(key)
                    rows.append({
                        "ASIN": asin.upper(), "月份": month, "销量": sales, "销售额": revenue,
                        "销量口径": "子体" if _number(pick(value, ("childUnitSales",))) is not None else "父体" if _number(pick(value, ("parentUnitSales",))) is not None else "接口返回",
                        "父体销量": _number(pick(value, ("parentUnitSales",))), "子体销量": _number(pick(value, ("childUnitSales",))),
                        "父体销售额": _number(pick(value, ("parentSalesRevenue",))), "子体销售额": _number(pick(value, ("childSalesRevenue",))),
                        "价格": _number(pick(value, ("price", "averagePrice", "avgPrice", "buyBoxPrice"))),
                        "BSR排名": _number(pick(value, ("bsr", "bsrRank", "salesRank", "rank"))),
                        "数据来源": source,
                    })
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(payload)
    return sorted(rows, key=lambda row: (row["ASIN"], row["月份"]))
