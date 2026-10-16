from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.integrations.sellersprite_mcp import SellerSpriteMCP, extract_rows


class XydcMCP(SellerSpriteMCP):
    """西柚洞察 Streamable HTTP MCP 客户端；URL可能含令牌，禁止记录。"""

    def list_tools(self) -> dict[str, dict[str, Any]]:
        result = self._post("tools/list")
        return {str(item.get("name")): item for item in result.get("tools", []) if isinstance(item, dict) and item.get("name")}

    @staticmethod
    def arguments(tool: dict[str, Any], *, asin: str = "", keyword: str = "", marketplace: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        schema = tool.get("inputSchema") or {}
        properties = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        values: dict[str, Any] = {}
        context = context or {}

        def week_value(detail: dict[str, Any], weeks_ago: int) -> dict[str, str]:
            today = date.today()
            current_sunday = today - timedelta(days=(today.weekday() + 1) % 7)
            start = current_sunday - timedelta(weeks=weeks_ago)
            end = start + timedelta(days=6)
            nested = detail.get("properties") or {}
            start_key = "startDate" if "startDate" in nested else "start_date"
            end_key = "endDate" if "endDate" in nested else "end_date"
            return {start_key: start.isoformat(), end_key: end.isoformat()}

        for name, detail in properties.items():
            lowered = name.lower()
            if lowered in {"asin", "child_asin", "parent_asin"}:
                values[name] = asin.upper()
            elif lowered in {"asins", "asin_list", "asinlist"}:
                values[name] = [asin.upper()]
            elif lowered in {"marketplace", "site", "country", "market"}:
                values[name] = marketplace.upper()
            elif lowered in {"keyword", "search_term", "searchterm", "term"}:
                values[name] = keyword
            elif lowered in {"keywords", "search_terms", "searchterms"}:
                values[name] = [keyword]
            elif lowered in {"start_date", "startdate", "from_date", "fromdate"}:
                values[name] = (date.today() - timedelta(days=84)).isoformat()
            elif lowered in {"end_date", "enddate", "to_date", "todate"}:
                values[name] = date.today().isoformat()
            elif lowered in {"start_week", "startweek"}:
                values[name] = week_value(detail, 12) if detail.get("type") == "object" else week_value({"properties": {}}, 12)["start_date"]
            elif lowered in {"end_week", "endweek"}:
                values[name] = week_value(detail, 1) if detail.get("type") == "object" else week_value({"properties": {}}, 1)["end_date"]
            elif lowered in {"month", "report_month"}:
                values[name] = date.today().strftime("%Y-%m")
            elif lowered in {"start_month", "startmonth"}:
                months = int(context.get("months", 14))
                start = date.today().replace(day=1)
                year = start.year + (start.month - months - 1) // 12
                month = (start.month - months - 1) % 12 + 1
                values[name] = f"{year:04d}-{month:02d}"
            elif lowered in {"end_month", "endmonth"}:
                values[name] = date.today().strftime("%Y-%m")
            elif lowered in {"resourceid", "resource_id"} and context.get("resource_id"):
                values[name] = context["resource_id"]
            elif lowered in {"categoryid", "category_id"} and context.get("category_id"):
                values[name] = context["category_id"]
            elif lowered == "periods":
                values[name] = int(context.get("months", 14))
            elif lowered == "orders":
                values[name] = context.get("orders", [])
            elif lowered in {"page", "page_no", "pageno"}:
                values[name] = 1
            elif lowered in {"size", "page_size", "pagesize", "limit"}:
                values[name] = 100
            elif name in required and "default" in detail:
                values[name] = detail["default"]
        missing = required.difference(values)
        if missing:
            raise RuntimeError(f"西柚工具缺少可自动填写的必填参数：{', '.join(sorted(missing))}")
        return values

    def call_asin_tool(self, tools: dict[str, dict[str, Any]], name: str, asin: str, marketplace: str) -> Any:
        tool = tools.get(name)
        if not tool:
            raise RuntimeError(f"西柚 MCP 未提供工具：{name}")
        return self.call_tool(name, self.arguments(tool, asin=asin, marketplace=marketplace))

    def call_keyword_tool(self, tools: dict[str, dict[str, Any]], name: str, keyword: str, marketplace: str) -> Any:
        tool = tools.get(name)
        if not tool:
            raise RuntimeError(f"西柚 MCP 未提供工具：{name}")
        return self.call_tool(name, self.arguments(tool, keyword=keyword, marketplace=marketplace))

    def call_category_tool(self, tools: dict[str, dict[str, Any]], name: str, marketplace: str, context: dict[str, Any]) -> Any:
        tool = tools.get(name)
        if not tool:
            raise RuntimeError(f"西柚 MCP 未提供工具：{name}")
        return self.call_tool(name, self.arguments(tool, marketplace=marketplace, context=context))


def extract_child_asins(payload: Any, input_asin: str) -> list[str]:
    # 父 ASIN本身也是一个可分析的子体单元。MCP返回变体列表时通常只
    # 返回真正的 child ASIN，必须显式把输入 ASIN保留，否则父体评论和
    # 父体自身的型号会在展开后丢失。
    parent = input_asin.strip().upper()
    candidates: list[str] = [parent] if len(parent) == 10 and parent.isalnum() else []
    child_keys = {"childasin", "child_asin", "childasins", "child_asins", "children", "variations"}

    def visit(value: Any, context: str = "") -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                lowered = key.lower()
                if lowered in child_keys:
                    visit(item, "child")
                elif context == "child" and lowered == "asin":
                    visit(item, "child")
                elif isinstance(item, (dict, list)):
                    visit(item, context)
        elif isinstance(value, list):
            for item in value:
                visit(item, context)
        elif isinstance(value, str) and context == "child":
            token = value.strip().upper()
            if len(token) == 10 and token.isalnum():
                candidates.append(token)
    visit(payload)
    return list(dict.fromkeys(candidates))


def wrap_product_payload(rows: dict[str, Any]) -> dict[str, Any]:
    entities: list[dict[str, Any]] = []
    for asin, payload in rows.items():
        extracted = extract_rows(payload)
        if extracted:
            for item in extracted:
                nested = item.get("entities") if isinstance(item, dict) else None
                if isinstance(nested, list):
                    entities.extend(value for value in nested if isinstance(value, dict))
                elif isinstance(item, dict):
                    entities.append(item)
        elif isinstance(payload, dict):
            data = payload.get("data", payload)
            if isinstance(data, dict):
                nested = data.get("entities")
                if isinstance(nested, list):
                    entities.extend(value for value in nested if isinstance(value, dict))
                else:
                    entities.append({"asin": asin, **data})
    return {"商品": {"data": {"entities": entities}}, "数据来源": "西柚 MCP"}


def provider_error_message(payload: Any) -> str:
    for item in _all_dicts(payload):
        status = item.get("status")
        data = item.get("data")
        if isinstance(status, int) and status >= 400:
            if isinstance(data, dict):
                return str(data.get("message") or data.get("reason") or f"HTTP {status}")
            return f"HTTP {status}"
        if item.get("error") is True:
            return str(item.get("message") or item.get("reason") or "provider error")
    return ""


def extract_category_context(payload: Any) -> dict[str, str]:
    aliases = {
        "resource_id": {"resourceid", "resource_id"},
        "category_id": {"categoryid", "category_id", "nodeid", "node_id"},
    }
    result: dict[str, str] = {}
    for item in _all_dicts(payload):
        lowered = {str(key).lower(): value for key, value in item.items()}
        for target, keys in aliases.items():
            if target in result:
                continue
            value = next((lowered[key] for key in keys if lowered.get(key) not in (None, "")), None)
            if value is not None:
                result[target] = str(value)
    return result


def _all_dicts(value: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        found.append(value)
        for item in value.values():
            found.extend(_all_dicts(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_all_dicts(item))
    return found


def extract_keyword_terms(payload: Any, limit: int) -> list[str]:
    terms: list[str] = []
    for item in extract_rows(payload):
        term = item.get("searchTerm") or item.get("keyword") or item.get("search_term")
        if term and str(term).strip():
            terms.append(str(term).strip())
    return list(dict.fromkeys(terms))[:limit]


def normalize_aba_trends(payload: Any) -> list[dict[str, Any]]:
    """Flatten provider envelopes into auditable weekly ABA rows."""
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in _all_dicts(payload):
        start = item.get("reportFromDate") or item.get("startDate") or item.get("start_week")
        end = item.get("reportToDate") or item.get("endDate") or item.get("end_week")
        rank = item.get("searchFrequencyRank") or item.get("abaRank")
        volume = item.get("weeklySearchVolume") or item.get("searchVolume")
        if not start or not end or (rank is None and volume is None):
            continue
        key = (str(start), str(end), str(rank or ""))
        if key in seen:
            continue
        seen.add(key)
        top_asins = item.get("topAsins") if isinstance(item.get("topAsins"), list) else []
        normalized.append({
            "周开始": str(start),
            "周结束": str(end),
            "ABA排名": rank,
            "周搜索量": volume,
            "Top ASIN": ", ".join(
                str(value.get("asin") or value.get("ASIN") or "").strip()
                for value in top_asins if isinstance(value, dict) and (value.get("asin") or value.get("ASIN"))
            ),
        })
    normalized.sort(key=lambda row: (row["周开始"], row["周结束"]))
    return normalized


def wrap_keyword_payload(rows: dict[str, Any], details: dict[tuple[str, str], Any] | None = None, aba_trends: dict[tuple[str, str], Any] | None = None) -> dict[str, Any]:
    details = details or {}
    aba_trends = aba_trends or {}
    keywords: list[dict[str, Any]] = []
    for asin, payload in rows.items():
        for item in extract_rows(payload):
            term = item.get("searchTerm") or item.get("keyword") or item.get("search_term")
            if not term:
                continue
            traffic = ((item.get("trafficSummary") or {}).get("traffic") or {})
            acquisition = ((item.get("trafficSummary") or {}).get("trafficAcquisitionRate") or {})
            ranks = item.get("ranks") or []
            organic = next((rank for rank in ranks if rank.get("position") == "or"), {})
            sponsored = next((rank for rank in ranks if rank.get("position") == "sp"), {})
            detail_candidates = _all_dicts(details.get((asin, str(term)), {}))
            trend_candidates = _all_dicts(aba_trends.get((asin, str(term)), {}))
            detail = next((value for value in detail_candidates if any(key in value for key in ("searchVolume", "weeklySearchVolume", "abaRank", "searchFrequencyRank"))), {})
            trend = next((value for value in reversed(trend_candidates) if any(key in value for key in ("weeklySearchVolume", "searchVolume", "abaRank", "searchFrequencyRank"))), {})
            raw_trend = aba_trends.get((asin, str(term)), {})
            keywords.append({
                "ASIN": asin,
                "核心搜索词": term,
                "总流量": traffic.get("total") or item.get("totalTraffic") or item.get("traffic"),
                "周搜索量": detail.get("weeklySearchVolume") or detail.get("searchVolume") or trend.get("weeklySearchVolume") or trend.get("searchVolume") or item.get("weeklySearchVolume") or item.get("searchVolume"),
                "自然流量": traffic.get("organic") or item.get("organicTraffic"),
                "广告流量": traffic.get("advertising") or item.get("advertisingTraffic"),
                "流量获取率": acquisition.get("total") or item.get("trafficAcquisitionRate") or item.get("acquisitionRate"),
                "自然排名": item.get("organicRank") or organic.get("totalRank"),
                "广告排名": item.get("sponsoredRank") or sponsored.get("totalRank"),
                "ABA排名": detail.get("abaRank") or detail.get("searchFrequencyRank") or trend.get("abaRank") or trend.get("searchFrequencyRank") or item.get("abaRank"),
                "竞争难度": detail.get("difficulty") or item.get("difficulty"),
                "建议竞价": detail.get("suggestedBid") or detail.get("bid") or item.get("suggestedBid"),
                "点击转化率": detail.get("conversionRate") or detail.get("clickConversionRate") or item.get("conversionRate"),
                "ABA周趋势": [] if provider_error_message(raw_trend) else normalize_aba_trends(raw_trend),
                "数据来源": "西柚 MCP",
            })
    return {"关键词": keywords, "数据来源": "西柚 MCP"}
