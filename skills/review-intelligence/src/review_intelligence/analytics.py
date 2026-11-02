from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .dimensions import NON_PRODUCT_FACTORS, dimension_name
from .files import read_json, read_jsonl, write_json


TYPE_ZH = {
    "persona": "人群",
    "scenario": "场景",
    "pain_point": "痛点",
    "selling_point": "卖点",
    "unmet_need": "未满足需求",
}


def _completed_batch_outputs(run_dir: Path) -> list[Path]:
    """Return only model outputs accepted by the run checkpoint.

    Dynamic recovery can split a failed/oversized batch and leave its original
    output beside the replacement parts.  The checkpoint is therefore the
    source of truth; directory globbing would count both generations.
    """
    batch_dir = (run_dir / "batches").resolve()
    if not batch_dir.is_dir():
        return []

    checkpoint_path = run_dir / "checkpoint.json"
    if checkpoint_path.is_file():
        checkpoint = read_json(checkpoint_path)
        batch_states = checkpoint.get("batches", {})
        selected: list[Path] = []
        seen: set[Path] = set()
        for state in batch_states.values() if isinstance(batch_states, dict) else []:
            if not isinstance(state, dict) or state.get("status") != "completed":
                continue
            output_file = str(state.get("output_file") or "").strip()
            if not output_file:
                continue
            output_path = Path(output_file)
            if not output_path.is_absolute():
                output_path = run_dir / output_path
            output_path = output_path.resolve()
            if output_path.parent != batch_dir:
                raise ValueError(f"checkpoint batch output is outside run batch directory: {output_path}")
            if not output_path.is_file():
                raise ValueError(f"completed checkpoint batch output is missing: {output_path}")
            if output_path not in seen:
                seen.add(output_path)
                selected.append(output_path)
        if selected:
            return sorted(selected)

    # Backward compatibility for older runs whose checkpoint stored only
    # string states and did not record output_file paths.
    return sorted(batch_dir.glob("*.json"))


def _short_evidence_id(row: dict[str, Any]) -> str:
    return str(row.get("display_evidence_id") or "").strip()


def _review_translations(run_dir: Path) -> dict[tuple[str, str], str]:
    """Collect review-level translations from completed model batch outputs."""
    translations: dict[tuple[str, str], str] = {}
    for batch_path in _completed_batch_outputs(run_dir):
        output = read_json(batch_path)
        for row in output.get("reviews", []):
            translation = str(row.get("review_translation_zh") or "").strip()
            if translation:
                translations[(str(row.get("asin") or ""), str(row.get("content_hash") or ""))] = translation
    return translations


def normalize_keyword_data(data: dict | None) -> tuple[list[dict], dict]:
    if not data:
        return [], {}
    if isinstance(data.get("关键词"), list):
        return data["关键词"], data.get("数据周期", {})
    rows: list[dict] = []
    for group_name, asin_key in (("产品关键词", "产品ASIN"), ("竞品关键词", "竞品ASIN")):
        group = data.get(group_name, {})
        asin = data.get(asin_key, "")
        for item in ((group.get("data") or {}).get("list") or []):
            traffic = ((item.get("trafficSummary") or {}).get("traffic") or {})
            acquisition = ((item.get("trafficSummary") or {}).get("trafficAcquisitionRate") or {})
            ranks = item.get("ranks") or []
            organic = next((r for r in ranks if r.get("position") == "or"), {})
            sponsored = next((r for r in ranks if r.get("position") == "sp"), {})
            rows.append({
                "ASIN": asin, "核心搜索词": item.get("searchTerm", ""),
                "周搜索量": traffic.get("total"), "自然流量": traffic.get("organic"),
                "广告流量": traffic.get("advertising"), "流量获取率": acquisition.get("total"),
                "自然排名": organic.get("totalRank"), "广告排名": sponsored.get("totalRank"),
                "ABA排名": item.get("abaRank"), "竞争难度": item.get("difficulty"),
                "建议竞价": item.get("suggestedBid"), "点击转化率": item.get("conversionRate"),
                "数据来源": data.get("数据来源", "西柚 MCP"),
            })
    period = data.get("数据周期", {})
    if isinstance(period, str):
        period = {"说明": period, "查询时间": data.get("查询时间", "")}
    return rows, period


def normalize_product_data(data: Any) -> list[dict]:
    if not data:
        return []
    if isinstance(data, list):
        return data
    root = data.get("商品", data) if isinstance(data, dict) else {}
    entities = ((root.get("data") or {}).get("entities") or []) if isinstance(root, dict) else []
    if not entities and isinstance(root, list):
        return root
    return [{
        "ASIN": item.get("asin") or item.get("ASIN") or "",
        "标题": item.get("title") or item.get("productTitle") or "",
        "价格": item.get("price") or item.get("currentPrice"),
        "货币": item.get("currency") or item.get("currencyCode") or "",
        "评分": item.get("stars") or item.get("rating") or item.get("starRating"),
        "评论数": item.get("ratings") or item.get("reviewCount") or item.get("ratingCount"),
        "亚马逊链接": item.get("amazonUrl") or item.get("url") or item.get("productUrl") or "",
        "图片链接": item.get("bigPicUrl") or item.get("imageUrl") or "",
        "数据来源": data.get("数据来源", "西柚 MCP") if isinstance(data, dict) else "西柚 MCP",
    } for item in entities]


def _label_key(value: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", value.lower()).strip()


def _text_values(value: Any) -> list[str]:
    """Normalize optional model fields without leaking list reprs into Excel."""
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value or "").strip()
    if not text:
        return []
    if text.startswith("[") and text.endswith("]"):
        try:
            import ast
            parsed = ast.literal_eval(text)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except (SyntaxError, ValueError):
            pass
    return [text]


_VISUAL_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into", "is", "it",
    "my", "of", "on", "or", "our", "the", "their", "them", "these", "this", "to", "up", "use", "used",
    "using", "with", "hold", "holding", "keep", "keeping", "secure", "securing", "stabilize", "stabilizing",
    "anchor", "anchoring", "attach", "attaching", "fix", "fixing", "support", "supporting", "prevent",
    "preventing", "place", "placing", "install", "installing", "outdoor", "ground", "product", "item",
    "that", "will", "would", "can", "could", "very", "little", "anything", "want", "new", "put", "part",
    "some", "more", "also", "they", "them", "him", "her", "get", "got", "stay", "stayed", "needed", "help",
    "perfect", "around", "two", "large", "small", "down", "over", "out", "but", "have", "has", "had",
}


def _derive_visual_keywords(item: dict[str, Any]) -> str:
    """Derive traceable scene-object keywords when the model omits them."""
    supplied = str(item.get("visual_keywords") or "").strip()
    if supplied or item.get("type") != "scenario":
        return supplied
    corpus = " ".join(str(item.get(field) or "") for field in ("raw_label", "canonical_en", "evidence_quote"))
    keywords: list[str] = []
    seen: set[str] = set()
    for token in re.findall(r"[a-z][a-z0-9'-]{1,30}", corpus.casefold()):
        normalized = re.sub(r"'s$", "", token).strip("-'")
        if len(normalized) < 3 or normalized in _VISUAL_STOPWORDS or normalized in seen:
            continue
        seen.add(normalized)
        keywords.append(normalized)
        if len(keywords) == 8:
            break
    return ", ".join(keywords)


def _top_visual_keywords(rows: list[dict[str, Any]], limit: int = 12) -> str:
    counts: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    order = 0
    for row in rows:
        values: set[str] = set()
        for value in _text_values(row.get("visual_keywords")):
            for token in re.split(r"[,，、;；|/]+", value):
                keyword = token.strip().casefold()
                if not keyword or keyword in _VISUAL_STOPWORDS:
                    continue
                values.add(keyword)
                if keyword not in first_seen:
                    first_seen[keyword] = order
                    order += 1
        counts.update(values)
    ranked = sorted(counts, key=lambda value: (-counts[value], first_seen[value], value))
    return "、".join(ranked[:limit])


def normalize_label(raw_label: str, model_en: str = "", model_zh: str = "") -> dict[str, str]:
    key = _label_key(raw_label)
    if model_en.strip() and model_zh.strip():
        detail = {
            "canonical_en": _label_key(model_en) or model_en.strip(),
            "canonical_zh": model_zh.strip(),
            "normalization_status": "review_model_fine_label",
        }
    else:
        detail = {
            "canonical_en": key or "unlabeled",
            "canonical_zh": raw_label.strip(),
            "normalization_status": "auto_generated_unregistered",
        }
    return {**detail, "fine_label_en": detail["canonical_en"], "fine_label_zh": detail["canonical_zh"]}


def collect_evidence(run_dirs: list[str | Path], taxonomy_path: str | Path, label_map_path: str | Path | None = None) -> tuple[list[dict], dict[str, int]]:
    del taxonomy_path  # compatibility only; static taxonomy has been retired
    label_payload = read_json(Path(label_map_path)) if label_map_path else {}
    if label_payload and (
        label_payload.get("status") != "validated"
        or label_payload.get("degraded")
        or int(label_payload.get("degraded_label_count", 0)) > 0
    ):
        raise ValueError("母标签归并未通过质量校验，禁止生成正式业务报表")
    label_mappings = label_payload.get("mappings", {})
    evidence: list[dict] = []
    review_totals: dict[str, int] = defaultdict(int)
    for value in run_dirs:
        run_dir = Path(value)
        reviews = read_jsonl(run_dir / "raw-reviews.jsonl")
        review_index = {(row["asin"], row["content_hash"]): row for row in reviews}
        analyzed_keys: set[tuple[str, str]] = set()
        for batch_path in _completed_batch_outputs(run_dir):
            output = read_json(batch_path)
            for analyzed in output.get("reviews", []):
                key = (analyzed.get("asin"), analyzed.get("content_hash"))
                analyzed_keys.add(key)
                source = review_index.get(key)
                if source is None:
                    raise ValueError(f"analysis references missing review: {key}")
                translation = str(analyzed.get("review_translation_zh") or "").strip()
                if translation and not source.get("review_translation_zh"):
                    source["review_translation_zh"] = translation
                for item in analyzed.get("items", []):
                    normalized = normalize_label(str(item["raw_label"]), str(item.get("canonical_en") or ""), str(item.get("canonical_zh") or ""))
                    mapping_key = "|".join([str(item.get("type") or ""), normalized["fine_label_en"], normalized["fine_label_zh"]])
                    mapped = label_mappings.get(mapping_key)
                    if isinstance(mapped, dict) and mapped.get("parent_en") and mapped.get("parent_zh"):
                        normalized.update({
                            "canonical_en": mapped["parent_en"],
                            "canonical_zh": mapped["parent_zh"],
                            "normalization_status": (
                                "global_consolidation_failed"
                                if mapped.get("fallback")
                                else "model_global_consolidation"
                            ),
                        })
                    evidence.append({
                        "asin": key[0], "content_hash": key[1],
                        "source_review_id": source.get("source_review_id"),
                        "review_date": source.get("review_date"),
                        "rating": source.get("rating"),
                        "source": source.get("source"),
                        "source_file": source.get("source_file"),
                        "source_row": source.get("source_row"),
                        "stable_evidence_id": source.get("source_review_id") or f"{key[0]}:{key[1]}",
                        "display_evidence_id": _short_evidence_id({**source, "asin": key[0], "content_hash": key[1]}),
                        "original_occurrence_count": int(source.get("original_occurrence_count", 1)),
                        "original_review": source["review_content"],
                        "review_translation_zh": source.get("review_translation_zh", ""),
                        "evidence_quote": item["evidence_quote"],
                        "type": item["type"], "type_zh": TYPE_ZH[item["type"]],
                        "dimension_code": item.get("dimension_code") or "",
                        "dimension_name": dimension_name(str(item.get("dimension_code") or "")),
                        "non_product_factor": item.get("non_product_factor") or "",
                        "raw_label": item["raw_label"], **normalized,
                        "visual_keywords": _derive_visual_keywords(item),
                        "audience": item.get("audience") or "",
                        "profile_evidence": item.get("profile_evidence") or "",
                        "purchase_reason": bool(item.get("purchase_reason")),
                        "purchase_reason_zh": (
                            str(item.get("purchase_reason_zh") or "").strip()
                            if item.get("purchase_reason") else ""
                        ),
                        "validation_status": "同源证据已验证",
                    })
        for asin, _content_hash in analyzed_keys:
            review_totals[str(asin)] += 1
    return evidence, dict(review_totals)


def aggregate_insights(evidence: list[dict], review_totals: dict[str, int]) -> list[dict]:
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for row in evidence:
        groups[(row["asin"], row["type"], row["canonical_en"])].append(row)
    persona_by_review: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in evidence:
        if row["type"] == "persona":
            persona_by_review[(row["asin"], row["content_hash"])].append(row)
    results = []
    for (asin, item_type, canonical), rows in sorted(groups.items()):
        unique_reviews = len({row["content_hash"] for row in rows})
        original_mentions = sum(
            max(int(item.get("original_occurrence_count", 1)) for item in rows if item["content_hash"] == review_hash)
            for review_hash in {item["content_hash"] for item in rows}
        )
        total = review_totals.get(asin, 0)
        dimension_counts = Counter(str(row.get("dimension_code") or "") for row in rows if row.get("dimension_code"))
        dimension_code = dimension_counts.most_common(1)[0][0] if dimension_counts else ""
        non_product_counts = Counter(str(row.get("non_product_factor") or "") for row in rows if row.get("non_product_factor"))
        non_product_factor = non_product_counts.most_common(1)[0][0] if non_product_counts else ""
        mention_rate = unique_reviews / total if total else 0.0
        # 场景/人群天然稀疏，使用较宽松的证据量门槛；经营结论同时要求数量与占比。
        if item_type in {"scenario", "persona"}:
            confidence = "高" if unique_reviews >= 5 else "中（待确认）" if unique_reviews >= 3 else "低（风险提示）"
        else:
            confidence = (
                "高" if unique_reviews >= 10 and mention_rate >= 0.02
                else "中（待确认）" if unique_reviews >= 3 and mention_rate >= 0.01
                else "低（风险提示）"
            )
        related_personas: list[dict] = []
        if item_type == "scenario":
            for row in rows:
                related_personas.extend(persona_by_review.get((asin, row["content_hash"]), []))
        audience_values = [value for row in rows for value in _text_values(row.get("audience"))]
        profile_values = [value for row in rows for value in _text_values(row.get("profile_evidence"))]
        audience_values.extend(
            value for row in related_personas
            for value in _text_values(row.get("audience") or row.get("canonical_zh"))
        )
        profile_values.extend(
            value for row in related_personas for value in _text_values(row.get("profile_evidence"))
        )
        results.append({
            "asin": asin, "type": item_type, "type_zh": TYPE_ZH[item_type],
            "canonical_en": canonical, "canonical_zh": rows[0]["canonical_zh"],
            "dimension_code": dimension_code,
            "dimension_name": dimension_name(dimension_code) if dimension_code != "NON_PRODUCT" else NON_PRODUCT_FACTORS.get(non_product_factor, "非产品因素"),
            "non_product_factor": non_product_factor,
            "mention_count": unique_reviews,
            "original_mention_count": original_mentions,
            "mention_rate": round(mention_rate, 6),
            "review_total": total, "confidence": confidence,
            "normalization_status": rows[0]["normalization_status"],
            "fine_labels": [
                {"fine_label_zh": fine_zh, "fine_label_en": fine_en, "mention_count": len({item["content_hash"] for item in rows if item.get("fine_label_zh") == fine_zh and item.get("fine_label_en") == fine_en})}
                for fine_zh, fine_en in sorted({(item.get("fine_label_zh", ""), item.get("fine_label_en", "")) for item in rows if item.get("fine_label_zh") or item.get("fine_label_en")})
            ],
            "evidence_samples": [row["evidence_quote"] for row in rows[:3]],
            "evidence_review_keys": list(dict.fromkeys(
                row.get("display_evidence_id") or row.get("stable_evidence_id")
                for row in rows
                if row.get("display_evidence_id") or row.get("stable_evidence_id")
            )),
            "visual_keywords": _top_visual_keywords(rows),
            "audience": "、".join(dict.fromkeys(audience_values))[:240],
            "profile_evidence": "；".join(dict.fromkeys(profile_values))[:400],
        })
    return results


def compare_asins(aggregates: list[dict], product_asin: str, competitor_asins: list[str], review_totals: dict[str, int], product_member_asins: list[str] | None = None) -> list[dict]:
    """Compare two disjoint review pools, including members with zero mentions."""
    index = {(row["asin"], row["type"], row["canonical_en"]): row for row in aggregates}
    labels = sorted({(row["type"], row["canonical_en"]) for row in aggregates})
    product_members = list(dict.fromkeys(product_member_asins or [product_asin]))
    competitor_members = [asin for asin in dict.fromkeys(competitor_asins) if asin not in product_members]
    product_reviews = sum(int(review_totals.get(asin, 0)) for asin in product_members)
    competitor_reviews = sum(int(review_totals.get(asin, 0)) for asin in competitor_members)
    if not product_reviews or not competitor_reviews:
        return []
    output = []
    for item_type, label in labels:
        product_rows = [index.get((asin, item_type, label), {}) for asin in product_members]
        product_mentions = sum(int(row.get("mention_count", 0)) for row in product_rows)
        product_rate = product_mentions / product_reviews
        product = next((row for row in product_rows if row), {})
        competitor_mentions = sum(int(index.get((asin, item_type, label), {}).get("mention_count", 0)) for asin in competitor_members)
        competitor_rate = competitor_mentions / competitor_reviews
        difference = round(product_rate - competitor_rate, 6)
        # Conservative ranking: the displayed difference stays raw, while the score
        # discounts sampling uncertainty and never promotes unsupported outliers.
        smoothed_product = (product_mentions + 0.5) / (product_reviews + 1)
        smoothed_competitor = (competitor_mentions + 0.5) / (competitor_reviews + 1)
        uncertainty = 1.96 * (
            smoothed_product * (1 - smoothed_product) / product_reviews
            + smoothed_competitor * (1 - smoothed_competitor) / competitor_reviews
        ) ** 0.5
        comparison_score = round(max(0.0, abs(difference) - uncertainty), 6)
        comparison_eligible = (
            product_reviews >= 30 and competitor_reviews >= 30
            and product_mentions + competitor_mentions >= 5 and comparison_score > 0
        )
        if difference == 0:
            direction = "持平"
        elif item_type in {"pain_point", "unmet_need"}:
            direction = "产品风险更高" if difference > 0 else "竞品风险更高"
        else:
            direction = "产品更突出" if difference > 0 else "竞品更突出"
        output.append({
            "type": item_type, "type_zh": TYPE_ZH[item_type], "canonical_en": label,
            "canonical_zh": product.get("canonical_zh") or next((row["canonical_zh"] for row in aggregates if row["type"] == item_type and row["canonical_en"] == label), label),
            "product_rate": round(product_rate, 6),
            "competitor_average_rate": round(competitor_rate, 6),
            "difference": difference,
            "direction": direction,
            "product_mentions": product_mentions, "product_review_total": product_reviews,
            "competitor_mentions": competitor_mentions, "competitor_review_total": competitor_reviews,
            "competitor_rate_method": "pooled_review_rate",
            "comparison_score": comparison_score, "comparison_eligible": comparison_eligible,
            "dimension_code": product.get("dimension_code") or next((row.get("dimension_code") for row in aggregates if row["type"] == item_type and row["canonical_en"] == label and row.get("dimension_code")), ""),
            "dimension_name": product.get("dimension_name") or next((row.get("dimension_name") for row in aggregates if row["type"] == item_type and row["canonical_en"] == label and row.get("dimension_name")), ""),
        })
    return output


def summarize_dimensions(evidence: list[dict]) -> list[dict]:
    grouped: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for row in evidence:
        code = str(row.get("dimension_code") or "")
        if not code or code == "NON_PRODUCT":
            continue
        grouped[(code, str(row.get("dimension_name") or dimension_name(code)))].add(
            (str(row.get("asin") or ""), str(row.get("content_hash") or ""))
        )
    return [
        {"dimension_code": code, "dimension_name": name, "unique_review_count": len(review_keys)}
        for (code, name), review_keys in sorted(grouped.items())
    ]


def build_report_payload(*, run_dirs: list[str | Path], taxonomy_path: str | Path, product_asin: str, competitor_asins: list[str], product_member_asins: list[str] | None = None, keyword_data: dict | None = None, product_data: list[dict] | None = None, sales_data: dict | None = None, label_map_path: str | Path | None = None) -> dict:
    evidence, totals = collect_evidence(run_dirs, taxonomy_path, label_map_path)
    raw_reviews = []
    run_parameters = []
    manifests = []
    processing_status = {}
    for value in run_dirs:
        run_dir = Path(value)
        translations = _review_translations(run_dir)
        for row in read_jsonl(run_dir / "raw-reviews.jsonl"):
            key = (str(row.get("asin") or ""), str(row.get("content_hash") or ""))
            if translations.get(key) and not row.get("review_translation_zh"):
                row["review_translation_zh"] = translations[key]
            raw_reviews.append(row)
        status_path = run_dir / "review-status.json"
        if status_path.exists():
            processing_status.update(read_json(status_path))
        manifest_path = run_dir / "manifest.json"
        if manifest_path.exists():
            manifest = read_json(manifest_path)
            manifests.append(manifest)
            run_parameters.append({
                "运行ID": manifest.get("run_id"), "分析模式": manifest.get("analysis_mode"),
                "时间范围": manifest.get("time_filter"), "批次Token上限": manifest.get("max_batch_tokens"),
                "每批评论上限": manifest.get("max_reviews_per_batch"),
                "重复评论数": manifest.get("duplicate_reviews", 0), "重复组数": manifest.get("duplicate_groups", 0),
            })
    evidence_ids: dict[tuple[str, str], str] = {}
    asin_counters: dict[str, int] = defaultdict(int)
    for row in raw_reviews:
        key = (str(row.get("asin") or ""), str(row.get("content_hash") or ""))
        if key not in evidence_ids:
            asin_counters[key[0]] += 1
            evidence_ids[key] = f"{key[0]}-R{asin_counters[key[0]]:04d}"
        row["display_evidence_id"] = evidence_ids[key]
    for row in evidence:
        key = (str(row.get("asin") or ""), str(row.get("content_hash") or ""))
        row["display_evidence_id"] = evidence_ids.get(key, "")
    aggregates = aggregate_insights(evidence, totals)

    generated_at = next((str(item.get("created_at", ""))[:10] for item in manifests if item.get("created_at")), "")
    file_reviews = [row for row in raw_reviews if (row.get("source") or "file") == "file"]
    mcp_reviews = [row for row in raw_reviews if (row.get("source") or "file") != "file"]
    sources = []
    if file_reviews:
        source_files = sorted({Path(str(row.get("source_file", ""))).name for row in file_reviews if row.get("source_file")})
        sources.append(["上传文件", "、".join(source_files), generated_at, f"{len(file_reviews)}条去重后评论", "成功", "原始评论已保存至独立工作簿"])
    if mcp_reviews:
        providers = sorted({str(row.get("source")) for row in mcp_reviews if row.get("source")})
        sources.append(["卖家精灵 MCP", "review", generated_at, f"{len(mcp_reviews)}条去重后评论", "成功", f"来源标识：{'、'.join(providers)}；原始响应由后端文件缓存"])
    model_identity = next((item.get("analysis_identity", {}) for item in manifests if item.get("analysis_identity")), {})
    model_name = model_identity.get("model_id") or "未记录"
    sources.append(["模型", model_name, generated_at, f"{len(evidence)}条证据", "成功", "证据通过同源校验；低置信度结果需人工复核"])
    keyword_rows, keyword_period = normalize_keyword_data(keyword_data)
    product_data = normalize_product_data(product_data)
    if keyword_rows:
        sources.append(["西柚 MCP", "关键词数据", generated_at, f"{len(keyword_rows)}个关键词", "成功", "ABA指标保留数据周期"])
    else:
        sources.append(["西柚 MCP", "未调用", generated_at, "0个关键词", "未调用", "本次任务未提供关键词数据，不生成ABA结论"])
    if product_data:
        sources.append(["商品数据", "MCP商品详情", generated_at, f"{len(product_data)}个商品", "成功", "仅展示实际返回字段"])
    else:
        sources.append(["商品数据", "未调用", generated_at, "0个商品", "未调用", "本次任务未提供商品详情数据"])
    sales_data = sales_data if isinstance(sales_data, dict) else {}
    asin_sales = sales_data.get("ASIN销量趋势", []) if isinstance(sales_data.get("ASIN销量趋势", []), list) else []
    category_sales = sales_data.get("类目市场趋势", []) if isinstance(sales_data.get("类目市场趋势", []), list) else []
    if asin_sales:
        sources.append(["卖家精灵 MCP", "asin_sales_trend", generated_at, f"{len(asin_sales)}条月度记录", "成功", "销量为MCP返回值，不由评论量或BSR推算"])
    else:
        sources.append(["卖家精灵 MCP", "asin_sales_trend", generated_at, "0条月度记录", "未返回", "不生成销量结论"])
    if category_sales:
        sources.append(["西柚 MCP", "get_category_market_size_trends", generated_at, f"{len(category_sales)}条类目月度记录", "成功", "仅在类目标识完整时调用"])

    funnel = {
        "source_rows": sum(int(item.get("review_funnel", {}).get("source_rows", item.get("total_source_rows", 0))) for item in manifests),
        "valid_reviews": sum(int(item.get("review_funnel", {}).get("valid_reviews", item.get("valid_reviews", 0))) for item in manifests),
        "in_time_window": sum(int(item.get("review_funnel", {}).get("in_time_window", item.get("time_filtered_reviews", 0))) for item in manifests),
        "deduplicated_reviews": sum(int(item.get("review_funnel", {}).get("deduplicated_reviews", item.get("deduplicated_reviews", 0))) for item in manifests),
        "selected_reviews": sum(int(item.get("review_funnel", {}).get("selected_reviews", item.get("selected_reviews", 0))) for item in manifests),
        "analyzed_reviews": sum(int(item.get("analyzed_reviews", 0)) for item in manifests),
    }
    # 市场细分导入任务：把目标条件与纳入/排除/待确认三分类数量带进报表口径说明。
    segment_conditions = next(
        (item.get("segment_variant_conditions") for item in manifests if item.get("segment_variant_conditions")),
        None,
    )
    if segment_conditions:
        funnel["segment_included"] = int(segment_conditions.get("included_reviews") or 0)
        funnel["segment_excluded"] = int(segment_conditions.get("excluded_reviews") or 0)

    public_evidence = []
    for row in evidence:
        public_row = dict(row)
        public_row.pop("content_hash", None)
        public_row.pop("stable_evidence_id", None)
        public_evidence.append(public_row)
    public_reviews = []
    for row in raw_reviews:
        public_row = dict(row)
        public_row.pop("content_hash", None)
        public_row.pop("stable_evidence_id", None)
        public_row.pop("analysis_key", None)
        public_reviews.append(public_row)
    public_processing_status = {
        key: {field: value for field, value in row.items() if field not in {"content_hash", "stable_evidence_id"}}
        for key, row in processing_status.items()
    }

    payload = {
        "报告状态": "分析完成",
        "产品ASIN": product_asin,
        "产品成员ASIN": product_member_asins or [product_asin],
        "竞品ASIN": competitor_asins,
        "评论总数": sum(totals.values()),
        "场景数": len({row["canonical_en"] for row in aggregates if row["type"] == "scenario"}),
        "aggregates": aggregates,
        "dimension_summary": summarize_dimensions(evidence),
        "comparison": compare_asins(aggregates, product_asin, competitor_asins, totals, product_member_asins),
        "evidence": public_evidence,
        "关键词": keyword_rows,
        "关键词缺失说明": keyword_data.get("缺失说明", []) if isinstance(keyword_data, dict) else [],
        "数据周期": keyword_period,
        "商品": product_data or [],
        "销量数据": {"ASIN销量趋势": asin_sales, "类目市场趋势": category_sales, "缺失说明": sales_data.get("缺失说明", [])},
        "原始评论": public_reviews,
        "运行参数": run_parameters,
        "来源": sources,
        "评论漏斗": funnel,
        "细分目标条件": segment_conditions,
        "处理状态索引": public_processing_status,
        "字段说明": [
            ["唯一提及数", "支持该归一标签的去重后评论数量；同一条评论多次提到同一母标签，只算1次。"],
            ["原始加权提及数", "去重前重复评论的加权数量，用于避免去重导致高频问题被低估。"],
            ["归一标签", "由细标签全局归并形成的母标签，是统计、排行和产品对比使用的统一口径。"],
            ["归一状态", "说明该标签是否已完成全局模型归并，或因归并失败而保留细标签。"],
            ["16维分类", "五维之下的固定二级分类；用于筛选和汇总，不替代动态母标签。"],
            ["置信度", "场景/人群：高≥5条、中=3-4条、低=1-2条。痛点/卖点/未满足需求：高≥10条且提及率≥2%，中=3-9条且提及率≥1%，其余为低。表示证据充分度，不表示好坏。"],
            ["证据编号", "可在《评论原始数据.xlsx》中检索原评论的短编号；系统内部仍保留完整内容哈希用于去重、断点、缓存和校验。"],
        ],
    }
    return payload


def write_report_payload(output: str | Path, **kwargs: Any) -> dict:
    payload = build_report_payload(**kwargs)
    write_json(Path(output), payload)
    return payload
