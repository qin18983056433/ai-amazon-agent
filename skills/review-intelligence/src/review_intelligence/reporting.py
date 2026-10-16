from __future__ import annotations

from pathlib import Path
from typing import Any


TYPE_TITLES = {
    "pain_point": "核心痛点",
    "selling_point": "核心卖点",
    "unmet_need": "未满足需求",
    "scenario": "使用场景",
    "persona": "人群线索",
}


def _format_analysis_scope(payload: dict[str, Any]) -> str:
    """把本次分析涉及的全部 ASIN 汇总成一行"分析范围"，不再区分产品与竞品。"""
    asins = [str(payload.get("产品ASIN") or "").strip()]
    asins += [str(value).strip() for value in (payload.get("竞品ASIN") or []) if str(value).strip()]
    groups: dict[str, list[str]] = {}
    child_to_parent: dict[str, str] = {}
    for row in payload.get("子体分类概览") or []:
        if not isinstance(row, dict):
            continue
        parent = str(row.get("父体ASIN") or row.get("父ASIN") or "").strip()
        child = str(row.get("子ASIN") or row.get("ASIN") or "").strip()
        if not parent:
            continue
        groups.setdefault(parent, [])
        if child and child != "未归属":
            child_to_parent[child] = parent
            if child not in groups[parent]:
                groups[parent].append(child)

    parents: list[str] = []
    for asin in asins:
        if not asin:
            continue
        parent = child_to_parent.get(asin, asin)
        if parent not in parents:
            parents.append(parent)
    if not parents:
        parents = list(groups)

    def display(parent: str) -> str:
        children = [child for child in groups.get(parent, []) if child != parent]
        return f"{parent}（{'、'.join(children)}）" if children else parent

    if not parents:
        return "分析范围：未提供"
    total_children = sum(len([c for c in groups.get(p, []) if c != p]) for p in parents)
    listing = "；".join(display(parent) for parent in parents)
    return f"分析范围：共 {len(parents)} 个父体 ASIN、{total_children} 个子体。{listing}"


def _merge_rows_by_label(rows: list[dict[str, Any]], kind: str, analyzed: int) -> list[dict[str, Any]]:
    """同一母标签跨 ASIN 合并成一条：提及数相加、细标签与证据合并、占比按全部评论重算。"""
    merged: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("canonical_zh") or row.get("canonical_en") or "").strip()
        if not name:
            continue
        record = merged.setdefault(name, {"name": name, "mentions": 0, "fine_labels": [], "evidence": []})
        record["mentions"] += int(row.get("mention_count") or 0)
        known = {str(x.get("fine_label_zh") or x.get("fine_label_en") or "") for x in record["fine_labels"] if isinstance(x, dict)}
        for fine in row.get("fine_labels") or []:
            if not isinstance(fine, dict):
                continue
            label = str(fine.get("fine_label_zh") or fine.get("fine_label_en") or "")
            if label and label not in known:
                known.add(label)
                record["fine_labels"].append(fine)
        record["evidence"].extend(str(x) for x in (row.get("evidence_review_keys") or []) if x)
    for record in merged.values():
        record["evidence"] = list(dict.fromkeys(record["evidence"]))
        rate = (record["mentions"] / analyzed) if analyzed else 0.0
        record["rate"] = rate
        if kind in {"scenario", "persona"}:
            record["confidence"] = "高" if record["mentions"] >= 5 else "中" if record["mentions"] >= 3 else "低"
        else:
            record["confidence"] = "高" if record["mentions"] >= 10 and rate >= 0.02 else "中" if record["mentions"] >= 3 and rate >= 0.01 else "低"
    return sorted(merged.values(), key=lambda item: -int(item["mentions"]))


def build_markdown(payload: dict[str, Any]) -> str:
    scope_line = _format_analysis_scope(payload)
    funnel = payload.get("评论漏斗") or {}
    model_state = payload.get("模型执行状态") or {}
    aggregates = payload.get("aggregates") or []
    field_notes = payload.get("字段说明") or [
        ["唯一提及数", "支持该归一标签的去重后评论数量；同一条评论多次提到同一母标签，只算1次。"],
        ["原始加权提及数", "去重前重复评论的加权数量，用于避免去重导致高频问题被低估。"],
        ["归一标签", "由细标签全局归并形成的母标签，是统计、排行和产品对比使用的统一口径。"],
        ["归一状态", "说明该标签是否已完成全局模型归并，或因归并失败而保留细标签。"],
        ["置信度", "场景/人群：高≥5条、中=3-4条、低=1-2条。痛点/卖点/未满足需求：高≥10条且提及率≥2%，中=3-9条且提及率≥1%，其余为低。表示证据充分度，不表示好坏。"],
        ["证据编号", "可在《评论原始数据.xlsx》中检索原评论的短编号；系统内部仍保留完整内容哈希用于去重、断点、缓存和校验。"],
    ]
    raw_total = int(payload.get("原始评论总数") or funnel.get("source_rows") or len(payload.get("原始评论") or []))
    analyzed = int(model_state.get("completed_reviews") or funnel.get("analyzed_reviews") or payload.get("评论总数") or 0)
    skipped = int(model_state.get("failed_reviews") or 0) + int(model_state.get("skipped_reviews") or 0)
    lines = [
        "# 亚马逊评论分析业务报告", "",
        "> 阅读顺序：先看执行摘要和五维结论，最后使用证据编号回到原评论核验。", "",
        "## 一、执行摘要", "",
        scope_line,
        f"评论范围：原始 {raw_total} 条，去重后 {int(funnel.get('deduplicated_reviews') or analyzed)} 条，实际分析 {analyzed} 条。",
        f"执行结果：{'部分成功。所有比例只以成功分析评论为分母。' if skipped else '选中范围内评论已完成分析。'}",
        f"失败或跳过：{skipped} 条。",
        f"外部数据：关键词 {len(payload.get('关键词') or [])} 条，商品详情 {len(payload.get('商品') or [])} 个。",
        "分析方法：逐条评论提取细标签，再进行全局母标签归并；结论保留证据编号。", "",
        "## 二、评论处理漏斗", "",
        f"1. 原始输入：{int(funnel.get('source_rows') or raw_total)} 条",
        f"2. 有效评论：{int(funnel.get('valid_reviews') or 0)} 条",
        f"3. 时间范围内：{int(funnel.get('in_time_window') or 0)} 条",
        f"4. 去重后：{int(funnel.get('deduplicated_reviews') or 0)} 条",
        f"5. 实际分析：{analyzed} 条", "",
    ]
    section = 3
    # 不区分产品/竞品：同一母标签跨全部 ASIN 合并成一条，占比按全部已分析评论重算
    for kind, title in TYPE_TITLES.items():
        rows = _merge_rows_by_label([x for x in aggregates if x.get("type") == kind], kind, analyzed)[:10]
        lines += [f"## {section}、{title}", ""]
        section += 1
        if not rows:
            lines += ["本次评论中没有形成可靠结论。", ""]
            continue
        for rank, row in enumerate(rows, start=1):
            fine = "、".join(str(x.get("fine_label_zh") or "") for x in (row.get("fine_labels") or [])[:6] if x.get("fine_label_zh"))
            evidence = "、".join(str(x) for x in (row.get("evidence") or [])[:5])
            lines += [
                f"{rank}. {row.get('name')}",
                f"   数据：唯一提及 {int(row.get('mentions') or 0)} 条；提及率 {float(row.get('rate') or 0):.1%}；置信度 {row.get('confidence') or '未标注'}。",
                f"   主要表达：{fine or '未提供'}。",
                f"   证据编号：{evidence or '未提供'}。", "",
            ]
    lines += ["", f"## {section}、搜索与商品数据", ""]
    products = payload.get("商品") or []
    if products:
        lines.append("### 商品资料")
        lines.append("")
        for product in products[:20]:
            price = f"{product.get('价格', '')} {product.get('货币', '')}".strip()
            lines.append(f"- {product.get('ASIN', '')}：{str(product.get('标题', ''))[:80]}；价格 {price or '未取得'}；评分 {product.get('评分') or '未取得'}；页面评论数 {product.get('评论数') or '未取得'}。")
    keywords = sorted(payload.get("关键词") or [], key=lambda x: x.get("周搜索量") or 0, reverse=True)[:15]
    if keywords:
        lines += ["", "### 核心关键词", ""]
        for rank, row in enumerate(keywords, start=1):
            lines.append(f"{rank}. {row.get('核心搜索词', '')}：周搜索量 {row.get('周搜索量') or 0}；ABA排名 {row.get('ABA排名') or '未取得'}；自然排名 {row.get('自然排名') or '未取得'}；广告排名 {row.get('广告排名') or '未取得'}。")
    section += 1
    sales = payload.get("销量数据") or {}
    asin_sales = sales.get("ASIN销量趋势") or []
    category_sales = sales.get("类目市场趋势") or []
    lines += ["", f"## {section}、销量与市场趋势", ""]
    if asin_sales:
        by_asin: dict[str, list[dict[str, Any]]] = {}
        for row in asin_sales:
            by_asin.setdefault(str(row.get("ASIN") or ""), []).append(row)
        for asin, rows in sorted(by_asin.items()):
            valid = [row for row in rows if isinstance(row.get("销量"), (int, float))]
            if valid:
                latest = sorted(valid, key=lambda row: str(row.get("月份") or ""))[-1]
                lines.append(f"- {asin}：取得 {len(valid)} 个月；最新月份 {latest.get('月份')}；最新销量 {latest.get('销量')}。")
    else:
        lines.append("- 卖家精灵未返回可用的带月份销量数据，本报告不生成销量结论。")
    lines.append(f"- 类目趋势：{'已取得 ' + str(len(category_sales)) + ' 条月度记录' if category_sales else '未取得；不使用 ASIN 销量代替类目规模'}。")
    section += 1
    alex_qa = payload.get("Alex问答") or []
    alex_insights = payload.get("Alex需求洞察") or []
    if alex_qa:
        lines += ["", f"## {section}、Rufus/Alex购买前问答与评论交叉验证", ""]
        section += 1
        lines.append(f"- 已处理真实 Rufus/Alex 问答 {len(alex_qa)} 条；完整明细见工作簿“Rufus与Alex问答证据”。")
        if alex_insights:
            lines.append("")
            for rank, item in enumerate(sorted(alex_insights, key=lambda row: float(row.get("importance_score") or 0), reverse=True)[:15], start=1):
                lines += [
                    f"{rank}. [{item.get('demand_type', '')} / {item.get('priority', '')}] {item.get('demand_label', '')}",
                    f"   问答 {int(item.get('question_count') or 0)} 条；评论支持 {int(item.get('review_mention_count') or 0)} 条；状态 {item.get('validation_status') or '未验证'}。",
                    f"   差评总结：{item.get('negative_review_summary') or '无匹配差评证据'}。",
                    f"   好评总结：{item.get('positive_review_summary') or '无匹配好评证据'}。",
                    f"   改进建议：{item.get('improvement') or '待确认'}。", "",
                ]
        else:
            lines.append("- 问答已保存，但尚未生成痛点、爽点、痒点分类；不使用未分析问答生成经营结论。")
    lines += [
        "", f"## {section}、运营建议", "",
        "- 优先处理高频痛点母标签，并回到工作簿的“证据索引”核对原文，再决定产品或页面修改。",
        "- 将高频卖点与真实商品参数交叉验证后，用于主图、五点描述和 A+ 内容；评论证据不能替代产品参数证明。",
        "- 场景与人群只使用评论明确表达；空白表示评论没有证据，不进行常识推断。",
        "- 关键词数据用于搜索机会判断，评论数据用于用户需求判断，两类数据不互相替代。",
        "- 销量数据只采用 MCP 原始返回；排名、评论量和搜索量不能替代真实销量。", "",
        f"## {section + 1}、字段与文件说明", "",
    ]
    for name, note in field_notes:
        lines.append(f"- {name}：{note}")
    lines += [
        "",
        "- 高：至少 3 条不同评论支持；中（待确认）：2 条；低（风险提示）：1 条，禁止直接作为自动决策依据。",
        "- 业务工作簿包含完整统计、图表、单 ASIN 分析和证据索引。",
        "- 原始评论工作簿保存评论、去重及是否进入分析的状态。",
        "- 结构化 JSON 是自动化系统使用的完整机器可读结果。", "",
    ]
    return "\n".join(lines)


def write_markdown(path: str | Path, payload: dict[str, Any]) -> None:
    Path(path).write_text(build_markdown(payload), encoding="utf-8")
