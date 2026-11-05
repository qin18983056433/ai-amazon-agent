import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const argv = process.argv.slice(2);
const get = (name) => argv[argv.indexOf(`--${name}`) + 1];
const modules = get("node-modules");
if (!modules) throw new Error("--node-modules is required");
const { SpreadsheetFile, Workbook } = await import(pathToFileURL(path.join(modules, "@oai", "artifact-tool", "dist", "artifact_tool.mjs")).href);
const data = JSON.parse(await fs.readFile(get("input"), "utf8"));
const evidenceId = row => String(row?.display_evidence_id || row?.stable_evidence_id || "");
const confidenceForInsight = (type, count, rate) => {
  const mentions = Number(count || 0), share = Number(rate || 0);
  if (["scenario", "persona"].includes(String(type || ""))) {
    return mentions >= 5 ? "高" : mentions >= 3 ? "中（待确认）" : "低（风险提示）";
  }
  return mentions >= 10 && share >= 0.02 ? "高" : mentions >= 3 && share >= 0.01 ? "中（待确认）" : "低（风险提示）";
};
// 归属审计发生在评论模型分析之后；结构化结果中的 aggregates 仍可能按父体汇总。
// 这里依据证据行的 source_file/source_row 回接子体归属，把报表统计拆回真实子 ASIN。
const assignmentRows = Array.isArray(data.评论子体归属) ? data.评论子体归属 : [];
const assignmentBySourceRow = new Map(assignmentRows.map(row => [
  `${String(row?.父体ASIN || "").toUpperCase()}|${String(row?.原始行号 || "")}`,
  row,
]));
const evidenceById = new Map((data.evidence || []).map(row => [evidenceId(row), row]));
const assignedChildForEvidence = row => {
  const parent = String(row?.asin || "").toUpperCase();
  const sourceRow = String(row?.source_row || "");
  const audit = assignmentBySourceRow.get(`${parent}|${sourceRow}`);
  const child = String(audit?.归属子ASIN || "").trim();
  return child && ["未归属", "", "null"].indexOf(child) < 0 ? child : parent;
};
const childReviewTotals = new Map();
for (const row of (data.原始评论 || [])) {
  const child = assignedChildForEvidence(row);
  if (child) childReviewTotals.set(child, Number(childReviewTotals.get(child) || 0) + 1);
}
const splitAggregateByChild = item => {
  const keys = Array.isArray(item?.evidence_review_keys) ? item.evidence_review_keys : [];
  const groups = new Map();
  for (const key of keys) {
    const evidence = evidenceById.get(String(key));
    const child = assignedChildForEvidence(evidence || {asin: item?.asin});
    if (!groups.has(child)) groups.set(child, []);
    groups.get(child).push(evidence);
  }
  if (groups.size <= 1) return [{...item, confidence: confidenceForInsight(item.type, item.mention_count, item.mention_rate)}];
  return [...groups.entries()].map(([child, rows]) => {
    const fine = new Map();
    for (const row of rows) {
      const label = String(row?.fine_label_zh || "").trim();
      if (label) fine.set(label, (fine.get(label) || 0) + 1);
    }
    const total = Number(childReviewTotals.get(child) || item.review_total || 0);
    const count = rows.length;
    return {
      ...item,
      asin: child,
      mention_count: count,
      original_mention_count: count,
      mention_rate: total ? count / total : 0,
      review_total: total,
      fine_labels: [...fine.entries()].map(([fine_label_zh, mention_count]) => ({fine_label_zh, mention_count})),
      evidence_review_keys: rows.map(row => evidenceId(row)).filter(Boolean),
      evidence_samples: rows.map(row => row?.evidence_quote || row?.original_review || "").filter(Boolean).slice(0, 5),
      confidence: confidenceForInsight(item.type, count, total ? count / total : 0),
    };
  });
};
const aggregates = (data.aggregates || []).flatMap(splitAggregateByChild);
const evidenceCanonical = row => String(row?.canonical_en || row?.canonical_zh || "");
const evidenceRows = [...(data.evidence || [])].sort((a,b)=>(
  String(a.type || a.type_zh || "").localeCompare(String(b.type || b.type_zh || "")) ||
  evidenceCanonical(a).localeCompare(evidenceCanonical(b)) ||
  String(a.asin || "").localeCompare(String(b.asin || "")) ||
  evidenceId(a).localeCompare(evidenceId(b))
));
// 证据行本身有时只保存分析字段；从原始评论按证据编号补回原始变体/型号。
const rawReviewByEvidenceId = new Map((data.原始评论 || []).map(row => [String(row.display_evidence_id || row.evidence_id || ""), row]));
const variantForEvidence = row => String(row?.variant_label || row?.variant || row?.型号 || row?.变体 || rawReviewByEvidenceId.get(evidenceId(row))?.variant_label || "");
const comparisonRows = data.comparison || [];
const variantCatalog = data.子体分类概览 || [];
const marketConditionPayload = data?.细分目标条件 && typeof data.细分目标条件 === "object"
  ? data.细分目标条件
  : {};
// 后端当前写入的是 targets 映射，旧报告可能写入 enabled/covered_asins；
// 两种结构都要识别，否则市场模式会被误判为人工模式而放入全部子体。
const marketScope = Boolean(
  marketConditionPayload.enabled
  || (marketConditionPayload.targets && typeof marketConditionPayload.targets === "object")
  || (Array.isArray(marketConditionPayload.covered_asins) && marketConditionPayload.covered_asins.length)
);
const marketTargetAsins = new Set([
  ...(Array.isArray(data?.产品成员ASIN) ? data.产品成员ASIN : []),
  ...(Array.isArray(data?.竞品ASIN) ? data.竞品ASIN : []),
  ...(Array.isArray(marketConditionPayload.covered_asins) ? marketConditionPayload.covered_asins : []),
  ...(marketConditionPayload.targets && typeof marketConditionPayload.targets === "object"
    ? Object.keys(marketConditionPayload.targets)
    : []),
].map(value => String(value || "").trim().toUpperCase()).filter(Boolean));
const normalizeFacetValue = value => {
  let text=String(value||"").trim().replace(/\s+/g," ");
  text=text
    .replace(/(\d+(?:\s*\/\s*\d+)?(?:\.\d+)?)\s*(?:inch(?:es)?|in\.?|英寸|寸)(?![A-Za-z])/gi,(_,n)=>`${n.replace(/\s+/g,"")}英寸`)
    .replace(/(\d+(?:\.\d+)?)\s*(?:centimeters?|cm|厘米)(?![A-Za-z])/gi,"$1厘米")
    .replace(/(\d+(?:\.\d+)?)\s*(?:millimeters?|mm|毫米)(?![A-Za-z])/gi,"$1毫米")
    .replace(/(\d+(?:\.\d+)?)\s*(?:feet|foot|ft|英尺)(?![A-Za-z])/gi,"$1英尺")
    .replace(/(\d+)\s*(?:count|packs?|pcs?|pieces?|ct|件)(?![A-Za-z])/gi,"$1件");
  return text;
};
const canonicalFacet = (rawField,rawValue) => {
  const field=String(rawField||"").trim(), value=normalizeFacetValue(rawValue);
  if(["x","by","×"].includes(String(value).trim().toLowerCase())) return {字段:"",值:""};
  const lowered=field.toLowerCase();
  const numberedSize=field.match(/^尺寸(?:\([^)]*\))?(\d+)$/i);
  // 编号尺寸只用于兼容供应商字段；真正的长度、直径、宽度等语义
  // 仍由各自的规范字段承载，不能把多个值拼到同一单元格。
  // Numeric suffixes are legacy provider artefacts (尺寸1/尺寸2), not
  // separate business attributes. Keep one semantic 尺寸 field per ASIN.
  if(numberedSize) return {字段:/(?:ml|毫升|\d\s*l|升)\b/i.test(String(rawValue))?"容量":"尺寸",值:value};
  const aliases=[
    [/colour|color|颜色/,"颜色"],[/shape|形状/,"形状"],[/style|款式/,"款式"],[/pattern|图案/,"图案"],
    [/length|长度/,"长度"],[/width|宽度/,"宽度"],[/height|高度/,"高度"],[/diameter|直径/,"直径"],
    [/material|材质/,"材质"],[/capacity|volume|容量/,"容量"],[/model|型号/,"型号"],
    [/compatib|适配/,"适配对象"],[/pack|count|quantity|数量/,"包装数量"],[/flavou?r|口味/,"口味"],[/scent|香型/,"香型"],
  ];
  let name=aliases.find(([pattern])=>pattern.test(lowered))?.[1] || (/size|dimension|尺寸|规格/.test(lowered)?"尺寸":field.replace(/[·._ -]*(?:选项|option)\d*$/i,"")||"其他属性");
  const normalized=String(value).toLowerCase();
  if(["颜色","尺寸","款式"].includes(name)) {
    // 只有字段值本身就是纯形状代号（如 "J"、"J Shape"）时才改写为形状字段；
    // "J Shape-Black" 这类复合值属于颜色，改写会顶掉真正的形状字段。
    const stripped=String(value).replace(/shape|形/ig,"").replace(/[\s\-_/|]/g,"");
    const pureShape=(/^[a-z]{1,2}$/i.test(String(value).trim()) || /shape|形/.test(normalized)) && /^[a-z]{1,2}$/i.test(stripped);
    if(pureShape && !/^[sml]$/i.test(String(value).trim())) {
      return {字段:"形状",值:stripped.length===1?`${stripped.toUpperCase()}型`:stripped};
    }
  }
  return {字段:name,值:value};
};
const measurementFields = new Set(["尺寸","长度","宽度","高度","直径","包装数量","容量","重量"]);
const embeddedMeasurementPattern = /(\d+(?:\.\d+)?(?:\s*\/\s*\d+(?:\.\d+)?)?)\s*(inch(?:es)?|in\.?|centimeters?|cm|millimeters?|mm|feet|foot|ft|pcs?|pieces?|packs?|count|ct|件|英寸|厘米|毫米|英尺)/gi;
const measurementFieldName = unit => {
  const token=String(unit||"").toLowerCase().replace(/\.$/,"");
  if(["pc","pcs","piece","pieces","pack","packs","count","ct","件"].includes(token)) return "包装数量";
  if(["ml","l","oz","ounce","ounces","毫升","升"].includes(token)) return "容量";
  if(["lb","lbs","kg","g","磅","千克","克"].includes(token)) return "重量";
  return "尺寸";
};
const expandVariantFacet = item => {
  const normalized=canonicalFacet(item.字段,item.值);
  if(!normalized.字段 || !normalized.值 || measurementFields.has(normalized.字段)) return [normalized];
  const matches=[...normalized.值.matchAll(embeddedMeasurementPattern)];
  if(!matches.length) return [normalized];
  const expanded=[];
  for(const match of matches) {
    const value=normalizeFacetValue(`${match[1]} ${match[2]}`);
    if(value) expanded.push({...item,字段:measurementFieldName(match[2]),值:value});
  }
  let residual=normalized.值
    .replace(embeddedMeasurementPattern," ")
    .replace(/^[\s,;|/+\-&]+|[\s,;|/+\-&]+$/g," ")
    .replace(/\s+/g," ")
    .trim();
  if(residual) {
    let field=normalized.字段;
    if(field==="颜色" && (residual.split(/\s+/).length>1 || /[+&/]/.test(residual))) field="款式";
    const leftover=canonicalFacet(field,residual);
    if(leftover.字段 && leftover.值) expanded.push({...item,...leftover});
  }
  return expanded;
};
const normalizeVariantAttributes = attributes => {
  const result=[], seen=new Set();
  for(const item of attributes||[]) {
    if(!item?.字段 || !item?.值) continue;
    for(const normalized of expandVariantFacet(item)) {
      if(!normalized.字段 || !normalized.值) continue;
      const dedupe=`${normalized.字段}\u0000${normalized.值}`;
      if(seen.has(dedupe)) continue;
      seen.add(dedupe);
      const previous=result.find(row=>row.字段===normalized.字段);
      if(previous) {
        // 同一规范字段只保留一个值；调用方已按来源优先级排列属性，
        // 因此保留首个值，不拼接，也不生成“颜色2/长度2”。
        continue;
      }
      result.push({...item,...normalized});
    }
  }
  return result;
};
const marketVariantAttributes = row => {
  const source = row?.市场调研变体属性;
  if (!source || typeof source !== "object") return [];
  const ignored = new Set(["asin", "细分市场", "品牌", "窗口销售额(USD)", "is_product", "single_asin", "父ASIN", "子ASIN"]);
  return Object.entries(source)
    .filter(([field, value]) => !ignored.has(String(field)) && value !== null && value !== undefined && String(value).trim() !== "")
    .map(([字段, 值]) => ({字段, 值: String(值), 来源: "市场调研字段", 置信度: "高"}));
};
const inferVariantAttributes = row => {
  // 市场细分模式的市场 JSON 是唯一事实源；不能让模型字段、评论型号
  // 或商品标题覆盖它。市场值先转换为报表规范字段，再进入统一去重。
  const marketAttrs = marketVariantAttributes(row);
  if (marketAttrs.length) return normalizeVariantAttributes(marketAttrs);
  // Older market tasks did not copy the per-ASIN market object onto the row,
  // but retained the structured provider attributes separately.  Use that
  // compatibility field instead of the polluted model-derived display field.
  if (data?.细分目标条件?.enabled && Array.isArray(row?.原始动态筛选属性) && row.原始动态筛选属性.length) {
    return normalizeVariantAttributes(row.原始动态筛选属性);
  }
  const attrs = Array.isArray(row?.动态筛选属性) ? [...row.动态筛选属性] : [];
  const seen = new Set(attrs.map(item=>`${String(item?.字段||"")}\u0000${String(item?.值||"")}`));
  // Cross-category rule: MCP fields are authoritative. The only fallback is
  // explicitly structured product metadata already returned by the source.
  // Do not parse product-specific tokens such as hook shapes, units, or colors.
  const structured = row?.识别规格 || {};
  const candidates = [structured.attribute_pairs, structured.attributes, structured.facets]
    .flatMap(value=>Array.isArray(value) ? value : []);
  for (const candidate of candidates) {
    const field = String(candidate?.字段 || candidate?.field || candidate?.name || candidate?.key || "").trim();
    const value = String(candidate?.值 || candidate?.value || candidate?.val || "").trim();
    if (!field || !value) continue;
    const key = `${field}\u0000${value}`;
    if (seen.has(key)) continue;
    seen.add(key);
    attrs.push({字段:field,值:value,来源:"详情结构化字段",置信度:"中（待确认）"});
  }
  return normalizeVariantAttributes(attrs);
};
const variantOverviewMap = new Map();
// 模型规范化属性：只用于报表展示列，不参与归属匹配。人工 ASIN 用它替换展示值；
// 细分市场仍以市场调研字段为准，不做覆盖。
const displayProfileSource = data?.变体属性_规范 || data?.summary?.变体属性_规范 || null;
const displayAttributeMap = new Map();
if (!marketScope && displayProfileSource && Array.isArray(displayProfileSource.字段)) {
  for (const field of displayProfileSource.字段) {
    const name = String(field?.名称 || "").trim();
    if (!name) continue;
    for (const [asin, value] of Object.entries(field?.取值 || {})) {
      const key = String(asin || "").trim().toUpperCase();
      if (!key) continue;
      if (!displayAttributeMap.has(key)) displayAttributeMap.set(key, []);
      displayAttributeMap.get(key).push({ 字段: name, 值: String(value), 来源: "模型规范化", 置信度: "高" });
    }
  }
}
for (const sourceRow of variantCatalog.filter(x=>x.子ASIN && x.子ASIN!=="未归属" && (!marketScope || marketTargetAsins.has(String(x.子ASIN).toUpperCase())))) {
  const row = {...sourceRow,动态筛选属性:inferVariantAttributes(sourceRow)};
  const displayAttrs = displayAttributeMap.get(String(row.子ASIN || "").toUpperCase());
  if (displayAttrs?.length) row.动态筛选属性 = normalizeVariantAttributes(displayAttrs);
  const key = `${String(row.父体ASIN || "").toUpperCase()}|${String(row.子ASIN || "").toUpperCase()}`;
  const previous = variantOverviewMap.get(key);
  if (!previous) {
    variantOverviewMap.set(key, row);
    continue;
  }
  // 同一父子 ASIN 可能因多条评论重复出现；属性只保留一行，评论数取较大值。
  previous.归属评论数 = Math.max(Number(previous.归属评论数 || 0), Number(row.归属评论数 || 0));
  if ((!previous.动态筛选属性 || !previous.动态筛选属性.length) && row.动态筛选属性?.length) previous.动态筛选属性 = row.动态筛选属性;
}
const variantOverview = [...variantOverviewMap.values()];
const dimensionSummary = data.dimension_summary || [];
const workbook = Workbook.create();
let tableIndex = 0;
const reservedSheets = new Map();
const displayStatus = value => ({review_model_fine_label:"评论模型细标签",model_global_consolidation:"全局模型归并",global_consolidation_failed:"归并失败，保留细标签",auto_generated_unregistered:"模型标签缺失"}[value] || value || "模型标签缺失");
const displayLabel = value => value?.canonical_zh || value?.canonical_en || "未命名标签";
const parentLabelKey = row => {
  // 基础 key：ASIN + 五维类型 + 母标签名，每个 ASIN 单独统计
  const asin = String(row?.asin || "").trim().toLowerCase();
  let key = `${asin}|${row?.type || ""}|${String(row?.canonical_en || "").trim().toLowerCase() || `zh:${String(row?.canonical_zh || "").trim().toLowerCase()}`}`;
  // 把动态型号属性（形状、长度、直径、数量、颜色等）也加入分组 key
  // 这样不同型号的同一个母标签不会被合并成一行，筛选型号的时候数据不会丢
  const attrFields = ["形状", "长度", "直径", "粗细", "数量", "包装数量", "颜色", "型号", "规格"];
  for (const field of attrFields) {
    const val = String(row?.[field] || "").trim();
    if (val) key += `|${field}=${val.toLowerCase()}`;
  }
  return key;
};
const preferredChineseLabel = votes => [...votes].sort((a,b)=>b[1]-a[1] || String(a[0]).localeCompare(String(b[0]),"zh-CN"))[0]?.[0] || "";
const fineSummary = value => {
  const labels = value?.fine_labels || [];
  // 全部细标签都列出来，不要用"等X项"省略
  const shown = labels.slice().sort((a,b)=>(b.mention_count||0)-(a.mention_count||0)).map(x=>`${x.fine_label_zh}（${x.mention_count}）`);
  return shown.join("、");
};
const evidenceKeys = value => {
  // 证据导航必须与「提及评论数」同口径：聚合行的 evidence_review_keys 就是
  // 提到该母标签的独立评论，直接用；只有老数据缺这个字段时才回退到扫证据表。
  const explicit = [...new Set((value?.evidence_review_keys || []).filter(Boolean).map(String))];
  if (explicit.length) return explicit;
  const keys = new Set();
  const asins = new Set(String(value?.asin || "").split(/[、,\s]+/).filter(Boolean));
  const type = String(value?.type || value?.type_zh || "");
  const label = String(value?.canonical_en || value?.canonical_zh || "");

  // 先按当前行的 label 匹配
  for (const row of evidenceRows) {
    if (asins.size && !asins.has(String(row.asin || ""))) continue;
    if (type && String(row.type || row.type_zh || "") !== type) continue;
    if (label && String(row.canonical_en || row.canonical_zh || "") !== label) continue;
    const id = evidenceId(row); if (id) keys.add(String(id));
  }

  // 如果是母标签聚合行，遍历所有子细标签，收集所有细标签的证据
  if (Array.isArray(value?.fine_labels) && value.fine_labels.length) {
    for (const fineLabel of value.fine_labels) {
      const fineEn = String(fineLabel?.fine_label_en || "");
      const fineZh = String(fineLabel?.fine_label_zh || "");
      for (const row of evidenceRows) {
        if (asins.size && !asins.has(String(row.asin || ""))) continue;
        if (type && String(row.type || row.type_zh || "") !== type) continue;
        // 证据导航必须与细标签同口径，避免短词把其它标签的评论全部吸进来。
        const rowEn = String(row.fine_label_en || "").toLowerCase().replace(/\s+/g, "");
        const rowZh = String(row.fine_label_zh || "").replace(/\s+/g, "");
        const fineEnNorm = fineEn.toLowerCase().replace(/\s+/g, "");
        const fineZhNorm = fineZh.replace(/\s+/g, "");
        const matchEn = fineEnNorm && (rowEn === fineEnNorm || (fineEnNorm.length >= 6 && rowEn.includes(fineEnNorm)) || (rowEn.length >= 6 && fineEnNorm.includes(rowEn)));
        const matchZh = fineZhNorm && (rowZh === fineZhNorm || (fineZhNorm.length >= 6 && rowZh.includes(fineZhNorm)) || (rowZh.length >= 6 && fineZhNorm.includes(rowZh)));
        if (matchEn || matchZh) {
          const id = evidenceId(row); if (id) keys.add(String(id));
        }
      }
    }
  }

  return [...keys];
};
const keywordTokens = value => new Set((String(value || "").toLowerCase().match(/[a-z0-9]+|[\u4e00-\u9fff]{2,}/g) || []).map(token=>token.length > 4 && token.endsWith("s") ? token.slice(0,-1) : token));
const keywordForInsight = insight => {
  const asinSet = new Set(String(insight?.asin || "").split(/[、,\s]+/).filter(Boolean));
  const corpus = [insight?.canonical_en, insight?.canonical_zh, insight?.visual_keywords].join(" ");
  const tokens = keywordTokens(corpus);
  const candidates = (data.关键词 || []).filter(x=>!asinSet.size || asinSet.has(String(x.ASIN || "")));
  let best = null, bestScore = 0;
  const generic = new Set(["the","and","for","with","from","into","stake","stakes","staking","product","ground","metal","outdoor","secure","securing","anchor","anchoring","fixed","fixing","use","using"]);
  for (const row of candidates) {
    const parts = [...keywordTokens(row.核心搜索词)].filter(token=>token.length > 2 && !generic.has(token));
    const score = parts.filter(token=>tokens.has(token)).length;
    if (score > bestScore || (score === bestScore && score > 0 && Number(row.ABA排名 || Infinity) < Number(best?.ABA排名 || Infinity))) {
      best = row; bestScore = score;
    }
  }
  return bestScore > 0 ? best : null;
};
const combineOverall = (rows, overallReviewTotal=0) => {
  const groups = new Map();
  for (const row of rows) {
    const key = parentLabelKey(row);
    const item = groups.get(key) || {...row, asin:"", mention_count:0, original_mention_count:0, review_total:0, evidence_review_keys:[], evidence_samples:[], fine_labels:[], _asins:new Set(), _zhVotes:new Map()};
    item.mention_count += Number(row.mention_count || 0);
    if (row.canonical_zh) item._zhVotes.set(row.canonical_zh,(item._zhVotes.get(row.canonical_zh)||0)+Number(row.mention_count||0));
    item.original_mention_count += Number(row.original_mention_count || row.mention_count || 0);
    item.review_total += Number(row.review_total || 0);
    item._asins.add(row.asin);
    item.evidence_review_keys.push(...(row.evidence_review_keys || []));
    item.evidence_samples.push(...(row.evidence_samples || []));
    item.fine_labels.push(...(row.fine_labels || []));
    for (const field of ["visual_keywords","audience","profile_evidence"]) {
      item[field] = [...new Set([...(item[field] ? String(item[field]).split(/[、；]/) : []), ...(row[field] ? String(row[field]).split(/[、；]/) : [])].filter(Boolean))].join(field === "profile_evidence" ? "；" : "、");
    }
    groups.set(key, item);
  }
  return [...groups.values()].map(item => {
    item.canonical_zh = preferredChineseLabel(item._zhVotes) || item.canonical_zh;
    delete item._zhVotes;
    item.asin = [...item._asins].sort().join("、"); delete item._asins;
    item.mention_rate = overallReviewTotal ? item.mention_count / overallReviewTotal : item.review_total ? item.mention_count / item.review_total : 0;
    item.confidence = confidenceForInsight(item.type, item.mention_count, item.mention_rate);
    if (item.confidence === "高" && item.asin && !String(item.asin).includes("、")) item.confidence = "高（单品高频）";
    const fine = new Map();
    for (const row of item.fine_labels) {
      const key = `${row.fine_label_en}|${row.fine_label_zh}`;
      const current = fine.get(key) || {...row, mention_count:0}; current.mention_count += Number(row.mention_count || 0); fine.set(key,current);
    }
    item.fine_labels = [...fine.values()];
    item.evidence_review_keys = [...new Set(item.evidence_review_keys)];
    item.evidence_samples = [...new Set(item.evidence_samples)].slice(0,6);
    return item;
  });
};

// 分析概览专用：跨ASIN纯按五维类型+母标签聚合，不区分ASIN/型号，保证横轴标签唯一不重复
const aggregateOverviewByLabel = (rows, overallReviewTotal=0) => {
  const groups = new Map();
  for (const row of rows) {
    const labelKey = String(row.canonical_en || "").trim().toLowerCase() || `zh:${String(row.canonical_zh||"").trim().toLowerCase()}`;
    const typeKey = String(row.type||"").trim();
    const fullKey = `${typeKey}|${labelKey}`;
    const item = groups.get(fullKey) || {
      type: row.type,
      canonical_en: row.canonical_en || "",
      canonical_zh: row.canonical_zh || "",
      mention_count: 0,
      review_total: overallReviewTotal,
      _zhVotes: new Map(),
      _asins: new Set(),
    };
    item.mention_count += Number(row.mention_count || 0);
    if (row.canonical_zh) {
      item._zhVotes.set(row.canonical_zh, (item._zhVotes.get(row.canonical_zh)||0) + Number(row.mention_count||0));
    }
    if (row.asin) item._asins.add(row.asin);
    groups.set(fullKey, item);
  }
  return [...groups.values()].map(item => {
    if (item._zhVotes.size) {
      item.canonical_zh = [...item._zhVotes.entries()].sort((a,b)=>b[1]-a[1])[0][0];
    }
    delete item._zhVotes;
    item.asin_coverage = item._asins.size;
    delete item._asins;
    item.mention_rate = item.review_total ? item.mention_count / item.review_total : 0;
    return item;
  }).sort((a,b)=>b.mention_count - a.mention_count);
};

const allObjects = value => {
  const found = [];
  const walk = item => {
    if (Array.isArray(item)) item.forEach(walk);
    else if (item && typeof item === "object") { found.push(item); Object.values(item).forEach(walk); }
  };
  walk(value);
  return found;
};
const normalizeAbaRows = keyword => {
  const normalized = Array.isArray(keyword.ABA周趋势) ? keyword.ABA周趋势 : [];
  if (normalized.length) return normalized;
  return allObjects(keyword.ABA趋势).filter(x =>
    (x.reportFromDate || x.startDate || x.start_week) &&
    (x.reportToDate || x.endDate || x.end_week) &&
    (x.searchFrequencyRank != null || x.abaRank != null || x.weeklySearchVolume != null || x.searchVolume != null)
  ).map(x => ({
    周开始: x.reportFromDate || x.startDate || x.start_week,
    周结束: x.reportToDate || x.endDate || x.end_week,
    ABA排名: x.searchFrequencyRank ?? x.abaRank ?? null,
    周搜索量: x.weeklySearchVolume ?? x.searchVolume ?? null,
    "Top ASIN": Array.isArray(x.topAsins) ? x.topAsins.map(v=>v?.asin||v?.ASIN).filter(Boolean).join(", ") : "",
  }));
};
const excelColumn = index => {
  let value = index + 1, label = "";
  while (value > 0) { value--; label = String.fromCharCode(65 + value % 26) + label; value = Math.floor(value / 26); }
  return label;
};

const styleSheet = (sheet, range, widths, rowCount) => {
  sheet.showGridLines = false;
  sheet.freezePanes.freezeRows(1);
  range.format.wrapText = true;
  range.format.borders = { preset: "inside", style: "thin", color: "#D9E2F3" };
  widths.forEach((width, index) => sheet.getRangeByIndexes(0, index, rowCount, 1).format.columnWidth = width);
};
const writeTable = (name, headers, rows, widths) => {
  const sheet = reservedSheets.get(name) || workbook.worksheets.add(name);
  reservedSheets.delete(name);
  sheet.getRangeByIndexes(0, 0, 1, headers.length).values = [headers];
  if (rows.length) sheet.getRangeByIndexes(1, 0, rows.length, headers.length).values = rows;
  const end = Math.max(2, rows.length + 1);
  const range = sheet.getRangeByIndexes(0, 0, end, headers.length);
  sheet.getRangeByIndexes(0, 0, 1, headers.length).format = { fill: "#1F4E78", font: { bold: true, color: "#FFFFFF" }, wrapText: true, rowHeight: 28 };
  styleSheet(sheet, range, widths, end);
  const table = sheet.tables.add(`A1:${excelColumn(headers.length - 1)}${end}`, true, `ReviewData${++tableIndex}`);
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
  return sheet;
};
const writeSectionedTable = (name, sectionRows, headers, widths, sectionEvidence) => {
  const hasEvidence = Array.isArray(sectionEvidence) && sectionEvidence.some(rows => (rows || []).some(entry => (entry?.keys || []).length));
  const finalHeaders = hasEvidence ? [...headers, "证据导航"] : headers;
  const finalWidths = hasEvidence ? [...widths, 24] : widths;
  const sheet = reservedSheets.get(name) || workbook.worksheets.add(name);
  reservedSheets.delete(name);
  let row = 0;
  sectionRows.forEach((section, sectionIndex) => {
    sheet.getRangeByIndexes(row, 0, 1, finalHeaders.length).merge();
    sheet.getRangeByIndexes(row, 0, 1, finalHeaders.length).values = [[section.title]];
    sheet.getRangeByIndexes(row, 0, 1, finalHeaders.length).format = { fill: "#17365D", font: { bold: true, color: "#FFFFFF" }, wrapText: true, rowHeight: 24 };
    row += 1;
    sheet.getRangeByIndexes(row, 0, 1, finalHeaders.length).values = [finalHeaders];
    sheet.getRangeByIndexes(row, 0, 1, finalHeaders.length).format = { fill: "#1F4E78", font: { bold: true, color: "#FFFFFF" }, wrapText: true, rowHeight: 28 };
    row += 1;
    const evidenceRows = hasEvidence ? (sectionEvidence[sectionIndex] || []) : [];
    const dataRows = section.rows.map((dataRow, index) => hasEvidence
      ? [...dataRow, (evidenceRows[index]?.keys || []).length ? `查看 ${evidenceRows[index].keys.length} 条证据` : ""]
      : dataRow);
    if (dataRows.length) sheet.getRangeByIndexes(row, 0, dataRows.length, finalHeaders.length).values = dataRows;
    const end = Math.max(row + 1, row + dataRows.length);
    styleSheet(sheet, sheet.getRangeByIndexes(row - 1, 0, Math.max(2, dataRows.length + 1), finalHeaders.length), finalWidths, end);
    if (dataRows.length) {
      const table = sheet.tables.add(`A${row}:${excelColumn(finalHeaders.length - 1)}${row + dataRows.length}`, true, `ReviewData${++tableIndex}`);
      table.style = "TableStyleMedium2"; table.showFilterButton = true;
    }
    evidenceRows.forEach((entry, index) => {
      const keys = entry?.keys || [];
      if (!keys.length) return;
      const source = { sheetName: name, row: row + 1 + index, column: headers.length + 1 };
      const groupId = registerEvidenceGroup(entry.item || {}, keys, source);
      const cell = sheet.getRangeByIndexes(row + index, headers.length, 1, 1);
      cell.format = { fill: "#EAF3F8", font: { bold: true, color: "#0563C1" }, horizontalAlignment: "center", verticalAlignment: "center", wrapText: false };
      evidenceNavigationCells.push({ groupId, ...source });
    });
    row += dataRows.length + 2;
  });
  return sheet;
};
const evidenceRowsById = new Map();
evidenceRows.forEach((row,index)=>{
  const id=evidenceId(row);
  if (!id) return;
  const matches=evidenceRowsById.get(id)||[];
  matches.push(row);
  evidenceRowsById.set(id,matches);
});
const evidenceGroups = new Map();
const evidenceNavigationCells = [];
const evidenceGroupKey = (item,keys) => [
  String(item?.asin || ""), String(item?.type || item?.type_zh || ""),
  String(item?.dimension_code || ""), String(item?.canonical_en || item?.canonical_zh || ""),
  [...keys].sort().join("|"),
].join("::");
const registerEvidenceGroup = (item,keys,source) => {
  const id=evidenceGroupKey(item,keys);
  if (!evidenceGroups.has(id)) evidenceGroups.set(id,{id,item,keys:[...keys],sources:[]});
  evidenceGroups.get(id).sources.push(source);
  return id;
};
const writeEvidenceTable = (name, headers, rows, widths, items) => {
  const keysByRow = items.map(evidenceKeys);
  const evidenceCount = keysByRow.some(keys=>keys.length) ? 1 : 0;
  const evidenceHeaders = evidenceCount ? ["证据导航"] : [];
  const sheet = writeTable(
    name,
    [...headers, ...evidenceHeaders],
    rows.map((row,index)=>[...row, ...(evidenceCount ? [keysByRow[index].length ? `查看全部 ${keysByRow[index].length} 条证据` : ""] : [])]),
    [...widths, ...(evidenceCount ? [24] : [])],
  );
  keysByRow.forEach((keys,rowIndex)=>{
    if (!keys.length) return;
    const source={sheetName:name,row:rowIndex+2,column:headers.length+1};
    const groupId=registerEvidenceGroup(items[rowIndex],keys,source);
    const cell=sheet.getRangeByIndexes(rowIndex + 1, headers.length, 1, 1);
    cell.values = [[`查看 ${keys.length} 条证据`]];
    cell.format = {fill:"#EAF3F8",font:{bold:true,color:"#0563C1"},horizontalAlignment:"center",verticalAlignment:"center",wrapText:false};
    evidenceNavigationCells.push({groupId,...source});
  });
  return {sheet,evidenceCount};
};
const evidenceKeyList = value => [...new Set(String(value || "").split(/[,\s]+/).map(item => item.trim()).filter(Boolean))];
const fineLabelText = value => Array.isArray(value)
  ? value.map(entry => typeof entry === "object" ? String(entry?.name || entry?.fine_label_zh || entry?.fine_label_en || "") : String(entry)).filter(Boolean).join("、")
  : String(value || "");
// 消费者画像/购买动机等子表复用证据索引：表尾追加可点击的"证据导航"列。
const writeLinkedTable = (name, headers, rows, widths, itemEvidence) => {
  const entries = Array.isArray(itemEvidence) ? itemEvidence : [];
  const hasEvidence = entries.some(entry => (entry?.keys || []).length);
  const finalHeaders = hasEvidence ? [...headers, "证据导航"] : headers;
  const finalWidths = hasEvidence ? [...widths, 24] : widths;
  const sheet = writeTable(
    name,
    finalHeaders,
    rows.map((row, index) => hasEvidence
      ? [...row, (entries[index]?.keys || []).length ? `查看 ${entries[index].keys.length} 条证据` : ""]
      : row),
    finalWidths,
  );
  if (!hasEvidence) return sheet;
  entries.forEach((entry, index) => {
    const keys = entry?.keys || [];
    if (!keys.length) return;
    const source = { sheetName: name, row: index + 2, column: headers.length + 1 };
    const groupId = registerEvidenceGroup(entry.item || {}, keys, source);
    const cell = sheet.getRangeByIndexes(index + 1, headers.length, 1, 1);
    cell.format = { fill: "#EAF3F8", font: { bold: true, color: "#0563C1" }, horizontalAlignment: "center", verticalAlignment: "center", wrapText: false };
    evidenceNavigationCells.push({ groupId, ...source });
  });
  return sheet;
};
const addBarChart = (sheet, rows, {title, label, value, helperColumn, chartStart, chartEnd, percent=false, helperStartRow=1, limit=8}) => {
  const top = rows.filter(x => Number.isFinite(Number(value(x)))).slice(0, limit);
  if (!top.length) return;
  const helper = [[title, percent ? "比例" : "数量"], ...top.map(x => [label(x), Number(value(x))])];
  const range = sheet.getRangeByIndexes(helperStartRow, helperColumn, helper.length, 2);
  range.values = helper;
  range.format.wrapText = true;
  sheet.getRangeByIndexes(helperStartRow, helperColumn, 1, 2).format = {fill:"#D9EAF7",font:{bold:true},wrapText:true};
  sheet.getRangeByIndexes(helperStartRow, helperColumn, helper.length, 1).format.columnWidth = 30;
  if (percent) sheet.getRangeByIndexes(helperStartRow + 1, helperColumn + 1, top.length, 1).format.numberFormat = "0.0%";
  const chart = sheet.charts.add("bar", range);
  chart.setPosition(chartStart, chartEnd); chart.title = title; chart.hasLegend = false;
  if (percent) chart.yAxis = {numberFormatCode:"0.0%"};
};
// Excel 365 recalculates these helper formulas whenever the table filter changes.
// The chart therefore shows the top visible rows instead of a frozen export-time TOP 8.
const addFilterAwareBarChart = (sheet, {rowCount,title,labelColumn,valueColumn,helperColumn,chartStart,chartEnd,percent=false,dataStartRow=2,helperStartRow=1,aggregateDuplicateLabels=false,sortColumn=null,eligibilityColumn=null}) => {
  if (!rowCount) return;
  const end = dataStartRow + rowCount - 1;
  const labelLetter = excelColumn(labelColumn);
  const valueLetter = excelColumn(valueColumn);
  const sortLetter = sortColumn===null ? valueLetter : excelColumn(sortColumn);
  const eligibilityLetter = eligibilityColumn===null ? null : excelColumn(eligibilityColumn);
  const visibleLetter = excelColumn(helperColumn);
  const topLabelLetter = excelColumn(helperColumn + 1);
  const topValueLetter = excelColumn(helperColumn + 2);
  const sheetName = String(sheet.name).replaceAll("'", "''");
  sheet.getRange(`${visibleLetter}${helperStartRow}:${topValueLetter}${helperStartRow}`).values = [["筛选可见","筛选后TOP 8",percent?"比例":"数量"]];
  for (let row=dataStartRow; row<=end; row++) {
    const visibleFormula = `SUBTOTAL(103,OFFSET($${labelLetter}${row},0,0,1,1))`;
    sheet.getRange(`${visibleLetter}${row}`).formulas = [[`=${visibleFormula}${eligibilityLetter ? `*--($${eligibilityLetter}${row}="可排行")` : ""}`]];
  }
  for (let rank=1; rank<=8; rank++) {
    const row = helperStartRow + rank;
    const labels = `'${sheetName}'!$${labelLetter}$${dataStartRow}:$${labelLetter}$${end}`;
    const values = `'${sheetName}'!$${valueLetter}$${dataStartRow}:$${valueLetter}$${end}`;
    const sortValues = `'${sheetName}'!$${sortLetter}$${dataStartRow}:$${sortLetter}$${end}`;
    const visible = `'${sheetName}'!$${visibleLetter}$${dataStartRow}:$${visibleLetter}$${end}`;
    if (aggregateDuplicateLabels) {
      const uniqueVisibleLabels = `UNIQUE(FILTER(${labels},(${visible}=1)*(${labels}<>"")))`;
      const totals = `SUMIFS(${values},${labels},${uniqueVisibleLabels},${visible},1)`;
      // 长标签截断到20个字符，防止图表重叠
      sheet.getRange(`${topLabelLetter}${row}`).formulas = [[`=IFERROR(LEFT(INDEX(SORTBY(${uniqueVisibleLabels},${totals},-1),${rank}),20),"")`]];
      sheet.getRange(`${topValueLetter}${row}`).formulas = [[`=IF(${topLabelLetter}${row}="","",SUMIFS(${values},${labels},INDEX(SORTBY(${uniqueVisibleLabels},${totals},-1),${rank}),${visible},1))`]];
    } else {
      // 长标签截断到20个字符，防止图表重叠
      sheet.getRange(`${topLabelLetter}${row}`).formulas = [[`=IFERROR(LEFT(INDEX(SORTBY(FILTER(${labels},${visible}=1),FILTER(${sortValues},${visible}=1),-1),${rank}),20),"")`]];
      sheet.getRange(`${topValueLetter}${row}`).formulas = [[`=IFERROR(INDEX(SORTBY(FILTER(${values},${visible}=1),FILTER(${sortValues},${visible}=1),-1),${rank}),"")`]];
    }
  }
  sheet.getRange(`${visibleLetter}${helperStartRow}:${topValueLetter}${helperStartRow+8}`).format.wrapText = true;
  sheet.getRange(`${visibleLetter}${helperStartRow}:${topValueLetter}${helperStartRow+8}`).format.font = {color:"#FFFFFF"};
  sheet.getRange(`${visibleLetter}${helperStartRow}:${topValueLetter}${helperStartRow+8}`).format.columnWidth = 2;
  if (percent) sheet.getRange(`${topValueLetter}${helperStartRow+1}:${topValueLetter}${helperStartRow+8}`).format.numberFormat = "0.0%";
  const chart = sheet.charts.add("bar", sheet.getRange(`${topLabelLetter}${helperStartRow}:${topValueLetter}${helperStartRow+8}`));
  chart.setPosition(chartStart, chartEnd); chart.title = title; chart.hasLegend = false;
  if (percent) chart.yAxis = {numberFormatCode:"0.0%"};
};

const addFilterAwarePersonaChart = (sheet, {rowCount,audienceColumn,valueColumn,visibleColumn,helperColumn,chartStart,chartEnd}) => {
  if (!rowCount) return;
  const end = rowCount + 1;
  const audience = excelColumn(audienceColumn), value = excelColumn(valueColumn), visible = excelColumn(visibleColumn);
  const label = excelColumn(helperColumn), total = excelColumn(helperColumn + 1);
  const startRow = 20;
  sheet.getRange(`${label}${startRow}:${total}${startRow}`).values = [["筛选后核心人群", "提及数"]];
  for (let rank=1; rank<=8; rank++) {
    const row = startRow + rank;
    sheet.getRange(`${label}${row}`).formulas = [[`=IFERROR(INDEX(UNIQUE(FILTER($${audience}$2:$${audience}$${end},($${visible}$2:$${visible}$${end}=1)*($${audience}$2:$${audience}$${end}<>""))),${rank}),"")`]];
    sheet.getRange(`${total}${row}`).formulas = [[`=IF(${label}${row}="","",SUMIFS($${value}$2:$${value}$${end},$${audience}$2:$${audience}$${end},${label}${row},$${visible}$2:$${visible}$${end},1))`]];
  }
  sheet.getRange(`${label}${startRow}:${total}${startRow}`).format = {fill:"#D9EAF7",font:{bold:true},wrapText:true};
  sheet.getRange(`${label}${startRow}:${label}${startRow+8}`).format.columnWidth = 30;
  const chart = sheet.charts.add("bar", sheet.getRange(`${label}${startRow}:${total}${startRow+8}`));
  chart.setPosition(chartStart, chartEnd); chart.title = "筛选后整体核心人群 TOP 8"; chart.hasLegend = false;
};

const specText = spec => {
  const structured = [...(spec?.measurements || []), ...(spec?.attribute_pairs || [])].filter(Boolean);
  return (structured.length ? structured : (spec?.terms || []).slice(0,8)).join("、");
};
const variantByAsin = new Map(variantOverview.map(x=>[String(x.子ASIN), x]));
const variantDisplayName = variant => variant?.型号显示名 || specText(variant?.识别规格) || variant?.标准型号键 || variant?.子ASIN || "未识别型号";
const variantAttributeMap = new Map(variantOverview.map(variant=>[
  String(variant.子ASIN || ""),
  new Map((variant.动态筛选属性 || []).filter(x=>x?.字段 && x?.值).map(x=>[String(x.字段),String(x.值)])),
]));
const inferredAttributeDefinitions = () => {
  const fields = new Map();
  for (const variant of variantOverview) {
    for (const attribute of variant.动态筛选属性 || []) {
      if (!attribute?.字段 || !attribute?.值) continue;
      const item = fields.get(String(attribute.字段)) || {字段:String(attribute.字段),可选值:new Set(),父体:new Set(),覆盖子体数:0,来源:attribute.来源||""};
      // MCP 返回的可选值集合是字段定义的一部分。不能只统计当前
      // 子体的单个值，否则首轮只识别到一个子体时，尺寸字段会被
      // 误判为“只有一个值”并从报表列中丢掉。
      item.可选值.add(String(attribute.值));
      for (const option of (Array.isArray(attribute.可选值) ? attribute.可选值 : [])) {
        if (option !== undefined && option !== null && String(option).trim()) item.可选值.add(String(option));
      }
      item.父体.add(String(variant.父体ASIN||"")); item.覆盖子体数 += 1;
      if (attribute.来源 === "MCP变体字段") item.来源 = "MCP变体字段";
      fields.set(item.字段,item);
    }
  }
  return [...fields.values()].map(item=>({
    字段:item.字段,可选值:[...item.可选值].sort(),覆盖子体数:item.覆盖子体数,覆盖父体数:item.父体.size,
    覆盖率:item.覆盖子体数/Math.max(1,variantOverview.length),用于筛选:item.覆盖子体数>=2&&item.可选值.size>=2,来源:item.来源,
  }));
};
const naturalFacetSort = (left,right) => String(left).localeCompare(String(right),"zh-CN",{numeric:true,sensitivity:"base"});
const attributeDefinitions = inferredAttributeDefinitions()
  // 有 MCP 字段定义时，即使当前任务只有一个子体成功归属，也保留该
  // 动态字段，避免尺寸/颜色/包装等字段在首跑时静默消失。
  // 字段是否展示不能由“是否有多个可选值”决定。
  // 单一值字段（例如某个细分市场内所有 ASIN 都是同一款式）仍需保留，
  // 否则字段目录会在首轮或小样本任务中再次丢失。
  .filter(x=>Array.isArray(x.可选值) && x.可选值.length>0)
  .map(item=>({...item,可选值:[...new Set(item.可选值.map(normalizeFacetValue))].sort(naturalFacetSort)}))
  .sort((a,b)=>Number(b.覆盖率||0)-Number(a.覆盖率||0) || Number(b.覆盖父体数||0)-Number(a.覆盖父体数||0) || Number(b.可选值?.length||0)-Number(a.可选值?.length||0) || String(a.字段).localeCompare(String(b.字段)))
  // 保留所有由实际数据发现的动态属性；不能截断为前 5 个，否则颜色、包装数量等
  // 业务关键字段会从报表和筛选器中消失。字段仍完全由输入数据驱动。
const selectorCells = new Map(attributeDefinitions.map((item,index)=>[String(item.字段),`$E$${3+index}`]));
const selectorEligibilityFormula = (attrStartColumn, row) => {
  if (!attributeDefinitions.length) return '=IF(TRUE,"命中","未命中")';
  return `=IF(AND(${attributeDefinitions.map((item,index)=>`OR('分析概览'!${selectorCells.get(String(item.字段))}="全部",$${excelColumn(attrStartColumn+index)}${row}='分析概览'!${selectorCells.get(String(item.字段))})`).join(",")}),"命中","未命中")`;
};
const fiveDimensionNames = {pain_point:"痛点",selling_point:"卖点",unmet_need:"未满足需求",scenario:"场景",persona:"人群"};
const fiveDimensionSheets = {pain_point:"痛点分析",selling_point:"卖点分析",unmet_need:"未满足需求分析",scenario:"场景分析",persona:"人群分析"};
const runOptions = Array.isArray(data.运行参数) ? (data.运行参数[0] || {}) : (data.运行参数 || {});
const scopeText = String(data.分析范围类型 || data.analysis_scope || data.市场名称 || data.market_name || runOptions.分析范围类型 || runOptions.scope_type || "").toLowerCase();
const isMarketScope = /市场|market|segment|细分/.test(scopeText) || Boolean(data.细分市场 || data.市场调研报告 || data.market_segment);
const explicitRoleMode = !isMarketScope && Boolean(String(data.产品ASIN || "").trim()) && (Array.isArray(data.竞品ASIN) ? data.竞品ASIN.length > 0 : Boolean(data.竞品ASIN));
const roleForAsin = asin => {
  if (!explicitRoleMode) return "";
  const variant=variantByAsin.get(String(asin||""));
  const parent=String(variant?.父体ASIN||asin||"");
  return parent===String(data.产品ASIN||"") ? "产品" : "竞品";
};
const parentForAsin = asin => String(variantByAsin.get(String(asin||""))?.父体ASIN||asin||"");
const attributesForAsin = asin => attributeDefinitions.map(item=>(variantAttributeMap.get(String(asin||""))||new Map()).get(String(item.字段))||"");
const evidenceForFineLabel = (aggregate,fine) => evidenceRows.filter(row=>(
  String(row.asin||"")===String(aggregate.asin||"") &&
  String(row.type||row.type_zh||"")===String(aggregate.type||aggregate.type_zh||"") &&
  String(row.canonical_en||row.canonical_zh||"")===String(aggregate.canonical_en||aggregate.canonical_zh||"") &&
  String(row.fine_label_zh||"")===String(fine?.fine_label_zh||"") &&
  String(row.fine_label_en||"")===String(fine?.fine_label_en||"")
)).map(evidenceId).filter(Boolean);
const fixedSecondaryDimensions = [
  ["P01","购买角色"],["P02","实际使用者"],["P03","专业程度"],
  ["S01","使用对象"],["S02","使用地点"],["S03","使用任务"],["S04","使用时刻"],
  ["N01","质量失效"],["N02","安装或操作困难"],["N03","规格或适配不符"],
  ["V01","性能效果"],["V02","易用性"],["V03","性价比"],
  ["U01","功能改进"],["U02","规格扩展"],["U03","配件或套装完善"],
];
// 优化：同型号跨 ASIN 合并统计，按型号组合分组，不要按母标签拆成很多行
const variantGroupMap = new Map();
const attributeFields = attributeDefinitions.map(item=>String(item.字段));

for (const x of aggregates) {
  if (!variantByAsin.has(String(x.asin)) || !fiveDimensionNames[x.type]) continue;
  const variant = variantByAsin.get(String(x.asin));
  const attrs = variantAttributeMap.get(String(variant?.子ASIN || "")) || new Map();

  // 生成型号组合 key（形状+长度+直径+数量+颜色等所有属性拼起来）
  const attrValues = attributeFields.map(f=>attrs.get(f)||"");
  const groupKey = attrValues.join("|");

  if (!variantGroupMap.has(groupKey)) {
    variantGroupMap.set(groupKey, {
      asins: new Set(),
      parentAsins: new Set(),
      titles: new Set(),
      attrValues: attrValues,
      totalReviews: 0,
      typeStats: new Map(),
      topLabels: []
    });
  }
  const group = variantGroupMap.get(groupKey);
  group.asins.add(variant?.子ASIN || x.asin);
  if (variant?.父体ASIN) group.parentAsins.add(variant.父体ASIN);
  if (variant?.商品标题) group.titles.add(variant.商品标题);
  group.totalReviews = Math.max(group.totalReviews, Number(x.review_total || 0));

  // 收集五维类型的提及数
  const typeName = fiveDimensionNames[x.type];
  group.typeStats.set(typeName, (group.typeStats.get(typeName)||0) + Number(x.mention_count||0));

  // 收集 TOP 标签
  group.topLabels.push({name: displayLabel(x), count: Number(x.mention_count||0), type: typeName});
}

// 处理没有评论分析的变体，也按型号分组
const representedGroupKeys = new Set(variantGroupMap.keys());
for (const variant of variantOverview) {
  const asin = String(variant.子ASIN || "");
  if (!asin) continue;
  const attrs = variantAttributeMap.get(asin) || new Map();
  const attrValues = attributeFields.map(f=>attrs.get(f)||"");
  const groupKey = attrValues.join("|");
  if (!variantGroupMap.has(groupKey)) {
    variantGroupMap.set(groupKey, {
      asins: new Set([asin]),
      parentAsins: new Set(variant.父体ASIN ? [variant.父体ASIN] : []),
      titles: new Set(variant.商品标题 ? [variant.商品标题] : []),
      attrValues: attrValues,
      totalReviews: 0,
      typeStats: new Map(),
      topLabels: [],
      unanalysed: true
    });
  } else {
    const group = variantGroupMap.get(groupKey);
    group.asins.add(asin);
    if (variant.父体ASIN) group.parentAsins.add(variant.父体ASIN);
    if (variant.商品标题) group.titles.add(variant.商品标题);
  }
}

// 生成最终的表行：每个型号组合一行，同型号跨 ASIN 合并
const variantComparisonEntries = [...variantGroupMap.values()].map(group=>{
  const asinList = [...group.asins].sort();
  const parentList = [...group.parentAsins].sort();
  const titleList = [...group.titles].sort();

  // TOP 3 标签
  const topLabels = group.topLabels.sort((a,b)=>b.count-a.count).slice(0,3).map(x=>`${x.name}（${x.count}次）`).join("、") || "暂无评论分析";

  // 各五维的提及数
  const painCount = group.typeStats.get("痛点") || 0;
  const goodCount = group.typeStats.get("卖点") || 0;
  const unmetCount = group.typeStats.get("未满足需求") || 0;

  const row = [
    "同型号跨ASIN合并",
    parentList.join("、"),
    asinList.join("、"),
    ...group.attrValues,
    group.unanalysed ? "未分析" : "已分析",
    painCount,
    goodCount,
    unmetCount,
    topLabels,
    group.totalReviews,
    group.totalReviews ? Math.round(painCount / group.totalReviews * 100) / 100 : 0,
    group.unanalysed ? "低（风险提示）" : "中",
    titleList[0] || ""
  ];

  return {item: {
    asin: asinList.join("、"),
    type: "variant_group",
    type_zh: "型号分组",
    canonical_zh: topLabels,
    mention_count: painCount + goodCount + unmetCount,
    review_total: group.totalReviews,
    confidence: group.unanalysed ? "低（风险提示）" : "中",
    evidence_review_keys: [],
    fine_labels: []
  }, row};
}).sort((a,b)=>Number(b.row[3+attributeFields.length+3])-Number(a.row[3+attributeFields.length+3]));
// Keep zero-review/zero-aggregate variants visible.  Otherwise a valid MCP
// variant disappears from the filter as soon as it has no classified comment.
const representedVariantAsins = new Set(variantComparisonEntries.map(entry=>String(entry.row[2] || "")));
for (const variant of variantOverview) {
  const asin = String(variant.子ASIN || "");
  if (!asin || representedVariantAsins.has(asin)) continue;
  const attrs = variantAttributeMap.get(asin) || new Map();
  const item = {asin, type:"unanalysed_variant", type_zh:"未分析", canonical_zh:"暂无评论分析数据", canonical_en:"", mention_count:0, mention_rate:0, review_total:0, confidence:"低（风险提示）", evidence_review_keys:[], fine_labels:[]};
  variantComparisonEntries.push({item,row:["同型号",variant.父体ASIN || "",asin,...attributeDefinitions.map(field=>attrs.get(String(field.字段))||""),"未分析","","", "暂无评论分析数据",0,0,"低（风险提示）",variant.商品标题 || ""]});
}
// 变体目录存在时，市场分析和人工输入都提供动态属性筛选；
// 不再把筛选能力限制在产品/竞品模式。
const variantComparisonRows = variantComparisonEntries.map(entry=>entry.row);
const variantComparisonItems = variantComparisonEntries.map(entry=>entry.item);
const variantEvidenceCount = variantComparisonItems.some(item=>evidenceKeys(item).length) ? 1 : 0;
// 注意：这些变量是 0-based 的数组索引，excelColumn 函数会自动 +1 转成 Excel 列号
// 数组索引：统计口径(0) 父体ASIN(1) 子ASIN(2) ...动态属性(3~2+attr) 五维类型(3+attr)
const variantTypeColumn = 3 + attributeDefinitions.length;
const variantLabelColumn = variantTypeColumn + 3;  // 归一标签
const variantMentionColumn = variantTypeColumn + 4; // 唯一提及数
const variantRateColumn = variantTypeColumn + 5;   // 提及率
const variantTitleColumn = variantTypeColumn + 7;  // 商品标题
const variantEligibilityColumn = variantTitleColumn + 1 + variantEvidenceCount;
const variantEligibilityLetter = excelColumn(variantEligibilityColumn);
const variantParentKeyColumn = variantEligibilityColumn + 1;
const variantParentKeyLetter = excelColumn(variantParentKeyColumn);
// Market-scope reports intentionally do not manufacture a product/competitor split.
// The comparison worksheet is only created when the user explicitly supplied roles.
// 去掉冗余的同型号变体统计表，五维主表已经支持按型号/ASIN筛选，不需要重复
// if (variantComparisonRows.length) reservedSheets.set("同型号变体统计", workbook.worksheets.add("同型号变体统计"));

const addGlobalModelChart = (sheet, {typeName,title,helperColumn,chartStart,chartEnd}) => {
  const grouped = new Map();
  for (let index=0; index<variantComparisonRows.length; index++) {
    const row=variantComparisonRows[index], item=variantComparisonItems[index];
    if (row[variantTypeColumn]!==typeName) continue;
    const key=parentLabelKey(item);
    const candidate=grouped.get(key) || {key,votes:new Map(),fallback:row[variantLabelColumn]};
    const name=String(item.canonical_zh||"").trim();
    if (name) candidate.votes.set(name,(candidate.votes.get(name)||0)+Number(item.mention_count||0));
    grouped.set(key,candidate);
  }
  const candidates=[...grouped.values()].map(item=>({key:item.key,name:preferredChineseLabel(item.votes)||item.fallback}));
  if (!candidates.length) return;
  const candidateLabel = excelColumn(helperColumn), candidateKey=excelColumn(helperColumn+1), candidateValue = excelColumn(helperColumn+2);
  const topLabel = excelColumn(helperColumn+3), topValue = excelColumn(helperColumn+4);
  sheet.getRange(`${candidateLabel}1:${topValue}1`).values = [[typeName,"母标签键","筛选汇总",title,"提及数"]];
  sheet.getRange(`${candidateLabel}2:${candidateKey}${candidates.length+1}`).values = candidates.map(item=>[item.name,item.key]);
  const compareEnd = variantComparisonRows.length + 1;
  for (let index=0; index<candidates.length; index++) {
    const row=index+2;
    sheet.getRange(`${candidateValue}${row}`).formulas = [[`=SUMIFS('同型号变体统计'!$${excelColumn(variantMentionColumn)}$2:$${excelColumn(variantMentionColumn)}$${compareEnd},'同型号变体统计'!$${variantParentKeyLetter}$2:$${variantParentKeyLetter}$${compareEnd},${candidateKey}${row},'同型号变体统计'!$${variantEligibilityLetter}$2:$${variantEligibilityLetter}$${compareEnd},"命中")`]];
  }
  for (let rank=1; rank<=5; rank++) {
    const row=rank+1;
    sheet.getRange(`${topLabel}${row}`).formulas = [[`=IFERROR(INDEX(SORTBY($${candidateLabel}$2:$${candidateLabel}$${candidates.length+1},$${candidateValue}$2:$${candidateValue}$${candidates.length+1},-1),${rank}),"")`]];
    sheet.getRange(`${topValue}${row}`).formulas = [[`=IF(${topLabel}${row}="","",IFERROR(INDEX(SORTBY($${candidateValue}$2:$${candidateValue}$${candidates.length+1},$${candidateValue}$2:$${candidateValue}$${candidates.length+1},-1),${rank}),""))`]];
  }
  const chart = sheet.charts.add("bar", sheet.getRange(`${topLabel}1:${topValue}6`));
  chart.setPosition(chartStart,chartEnd); chart.title=title; chart.hasLegend=false;
};

const addVariantComparisonChart = (sheet, rowCount) => {
  if (!rowCount) return;
  const parents = [...new Set(variantComparisonRows.map(row=>row[1]).filter(Boolean))];
  const roleByParent = new Map(variantComparisonRows.map(row=>[row[1],row[0]]));
  const reviewTotalByAsin = new Map();
  for (const row of aggregates) {
    const asin = String(row.asin || "");
    if (!asin) continue;
    reviewTotalByAsin.set(asin, Math.max(Number(reviewTotalByAsin.get(asin) || 0), Number(row.review_total || 0)));
  }
  const sampleRows = variantOverview.map(row=>{
    const attrs=variantAttributeMap.get(String(row.子ASIN||""))||new Map();
    return ["同型号",row.父体ASIN || "", row.子ASIN || "", Number(reviewTotalByAsin.get(String(row.子ASIN || "")) || 0), ...attributeDefinitions.map(item=>attrs.get(String(item.字段))||"")];
  }).filter(row=>row[0]);
  // Reserve two blank gutter columns after the label-detail table. The chart
  // and child summary stay near the first row regardless of label row count.
  const paneStart=variantEligibilityColumn+3;
  const sectionRow=1;
  const controlLabel=excelColumn(paneStart), controlValue=excelColumn(paneStart+1);
  const summaryLabel=excelColumn(paneStart+3),summaryReviews=excelColumn(paneStart+4),summaryMentions=excelColumn(paneStart+5),summaryRate=excelColumn(paneStart+6);
  sheet.getRange(`${controlLabel}${sectionRow}:${summaryRate}${sectionRow}`).merge();
  sheet.getRange(`${controlLabel}${sectionRow}`).values=[["当前属性组合下的同型号 ASIN 统计"]];
  sheet.getRange(`${controlLabel}${sectionRow}:${summaryRate}${sectionRow}`).format={fill:"#1F4E78",font:{bold:true,color:"#FFFFFF",size:12},rowHeight:26};
  sheet.getRange(`${controlLabel}1:${controlLabel}45`).format.columnWidth=18;
  sheet.getRange(`${controlValue}1:${controlValue}45`).format.columnWidth=34;
  sheet.getRange(`${excelColumn(paneStart+2)}1:${excelColumn(paneStart+2)}45`).format.columnWidth=20;
  sheet.getRange(`${summaryLabel}1:${summaryLabel}45`).format.columnWidth=28;
  sheet.getRange(`${summaryReviews}1:${summaryRate}45`).format.columnWidth=18;
  sheet.getRange(`${excelColumn(paneStart+8)}1:${excelColumn(paneStart+15)}45`).format.columnWidth=14;
  sheet.getRange(`${controlLabel}${sectionRow+1}:${controlValue}${sectionRow+3}`).values = [["属性范围",attributeDefinitions.length?"按分析概览筛选":"全部属性"],["对比维度","痛点"],["指标说明","每100条评论的母标签提及数"]];
  sheet.getRange(`${controlValue}${sectionRow+2}`).dataValidation = {rule:{type:"list",values:Object.values(fiveDimensionNames)}};
  sheet.getRange(`${controlLabel}${sectionRow+1}:${controlLabel}${sectionRow+3}`).format = {fill:"#D9EAF7",font:{bold:true}};
  sheet.getRange(`${summaryLabel}${sectionRow+1}:${summaryRate}${sectionRow+parents.length+1}`).values = [["同型号父体 ASIN","分析评论数","维度提及数","每百条评论提及数"], ...parents.map(parent=>[parent,null,null,null])];
  const sampleStartRow=26;
  const sampleAttrStart=paneStart+4;
  const sampleDimensionStart=sampleAttrStart+attributeDefinitions.length;
  const sampleEligibleColumn=sampleDimensionStart+Object.values(fiveDimensionNames).length;
  if (sampleRows.length) {
    sheet.getRangeByIndexes(sampleStartRow-2,paneStart,1,1).values=[["命中子ASIN五维汇总（提及数）"]];
    sheet.getRangeByIndexes(sampleStartRow-1,paneStart,sampleRows.length+1,10+attributeDefinitions.length).values = [
      ["统计口径","父体ASIN","子ASIN","分析评论数",...attributeDefinitions.map(x=>x.字段),...Object.values(fiveDimensionNames),"当前筛选"],
      ...sampleRows.map(row=>[...row,...Object.values(fiveDimensionNames).map(()=>null),null]),
    ];
    sheet.getRangeByIndexes(sampleStartRow-1,paneStart,1,10+attributeDefinitions.length).format={fill:"#1F4E78",font:{bold:true,color:"#FFFFFF"},wrapText:true};
    for(let index=0;index<sampleRows.length;index++) {
      const sheetRow=sampleStartRow+index+1;
      sheet.getRangeByIndexes(sampleStartRow+index,sampleEligibleColumn,1,1).formulas=[[selectorEligibilityFormula(sampleAttrStart,sheetRow)]];
      for(const [dimensionIndex,typeName] of Object.values(fiveDimensionNames).entries()) {
        sheet.getRangeByIndexes(sampleStartRow+index,sampleDimensionStart+dimensionIndex,1,1).formulas=[[
          `=IF($${excelColumn(sampleEligibleColumn)}${sheetRow}="未命中","",SUMIFS($${excelColumn(variantMentionColumn)}$2:$${excelColumn(variantMentionColumn)}$${rowCount+1},$C$2:$C$${rowCount+1},$${excelColumn(paneStart+2)}${sheetRow},$${excelColumn(variantTypeColumn)}$2:$${excelColumn(variantTypeColumn)}$${rowCount+1},"${typeName}"))`,
        ]];
      }
    }
  }
  const end=rowCount+1;
  for (let index=0; index<parents.length; index++) {
    const row=sectionRow+2+index;
    const parent = parents[index].replaceAll('"','""');
    const sampleEnd = sampleStartRow + sampleRows.length;
    const eligibleLetter=excelColumn(sampleEligibleColumn);
    const rawParent=excelColumn(paneStart+1),rawReviews=excelColumn(paneStart+3);
    sheet.getRange(`${summaryReviews}${row}`).formulas = [[`=SUMIFS($${rawReviews}$${sampleStartRow+1}:$${rawReviews}$${sampleEnd},$${rawParent}$${sampleStartRow+1}:$${rawParent}$${sampleEnd},"${parent}",$${eligibleLetter}$${sampleStartRow+1}:$${eligibleLetter}$${sampleEnd},"命中")`]];
    sheet.getRange(`${summaryMentions}${row}`).formulas = [[`=SUMIFS($${excelColumn(variantMentionColumn)}$2:$${excelColumn(variantMentionColumn)}$${end},$B$2:$B$${end},"${parent}",$${excelColumn(variantTypeColumn)}$2:$${excelColumn(variantTypeColumn)}$${end},$${controlValue}$${sectionRow+2},$${variantEligibilityLetter}$2:$${variantEligibilityLetter}$${end},"命中")`]];
    sheet.getRange(`${summaryRate}${row}`).formulas = [[`=IFERROR(${summaryMentions}${row}/${summaryReviews}${row}*100,"")`]];
  }
  sheet.getRange(`${summaryReviews}${sectionRow+2}:${summaryRate}${sectionRow+parents.length+1}`).format.numberFormat = "#,##0.0";
  const chart=sheet.charts.add("bar",[sheet.getRange(`${summaryLabel}${sectionRow+1}:${summaryLabel}${sectionRow+parents.length+1}`),sheet.getRange(`${summaryRate}${sectionRow+1}:${summaryRate}${sectionRow+parents.length+1}`)]);
  chart.setPosition(`${excelColumn(paneStart+8)}2`,`${excelColumn(paneStart+15)}20`); chart.title="所选属性组合：同型号 ASIN 维度提及强度（每100条评论）"; chart.hasLegend=false;
  // Each label row owns its displayed facets. Avoid an INDEX/MATCH through a
  // second sample table: that table only supplies the distinct review denominator.
  for (let i = 0; i < rowCount; i++) {
    const r = i + 2;
    sheet.getRange(`${variantEligibilityLetter}${r}`).formulas = [[selectorEligibilityFormula(3,r)]];
  }
};

const overview = workbook.worksheets.add("分析概览");
overview.showGridLines = false;
overview.getRange("A1:F1").merge(); overview.getRange("A1").values = [["亚马逊评论洞察分析报告"]];
overview.getRange("A1:F1").format = { fill: "#1F4E78", font: { bold: true, color: "#FFFFFF", size: 16 }, rowHeight: 30 };
const funnel = data.评论漏斗 || {};
const modelState = data.模型执行状态 || {};
const analyzedCount = modelState.completed_reviews ?? funnel.analyzed_reviews ?? data.评论总数 ?? 0;
const skippedCount = (modelState.failed_reviews || 0) + (modelState.skipped_reviews || 0);
const modelSource = (data.来源 || []).find(x=>Array.isArray(x) && (x[0]==="模型" || x[0]==="本地模型")) || [];
const analysisModels = modelState.评论分析模型 && Object.keys(modelState.评论分析模型).length
  ? Object.entries(modelState.评论分析模型).map(([name,count])=>`${name}(${count}条)`).join("、")
  : (modelSource[1] || "未记录");
const consolidationModels = modelState.母标签归并模型 && Object.keys(modelState.母标签归并模型).length
  ? [...new Set(Object.values(modelState.母标签归并模型))].join("、")
  : "未记录";
overview.getRange("A3:B14").values = [
  ["报告状态", data.报告状态 || "MCP联调完成，待真实评论输入"], ["产品ASIN", data.产品ASIN || "待输入"], ["竞品数量", (data.竞品ASIN || []).length],
  ["关键词数量", (data.关键词 || []).length], ["原始评论数", funnel.source_rows || data.原始评论总数 || data.评论总数 || 0], ["有效评论数", funnel.valid_reviews || 0], ["时间范围内评论数", funnel.in_time_window || 0], ["去重后评论数", funnel.deduplicated_reviews || 0], ["实际分析评论数", analyzedCount], ["场景数", data.场景数 || 0], ["分析模型", `${analysisModels}；母标签归并：${consolidationModels}`],
  ["风险提示", skippedCount ? `部分成功：${skippedCount} 条评论因模型失败未进入语义汇总` : aggregates.length ? "低频结论仅供参考；人群画像缺少评论证据时不推断" : "场景、人群画像和提及频次不可由关键词数据推断"]
];
overview.getRange("A3:A15").format = { fill: "#D9EAF7", font: { bold: true } };
overview.getRange("A3:B15").format.wrapText = true; overview.getRange("A1:A15").format.columnWidth = 24; overview.getRange("B1:B15").format.columnWidth = 54;
overview.getRange("M2:N8").values = [["评论处理阶段","评论数"],["原始",funnel.source_rows||0],["有效",funnel.valid_reviews||0],["时间范围内",funnel.in_time_window||0],["去重后",funnel.deduplicated_reviews||0],["已分析",analyzedCount],["模型失败/跳过",skippedCount]];
if ([funnel.source_rows, funnel.valid_reviews, funnel.in_time_window, funnel.deduplicated_reviews, analyzedCount, skippedCount].some(x=>Number(x)>0)) {
  const funnelChart = overview.charts.add("bar", overview.getRange("M2:N8"));
  funnelChart.setPosition("G3", "L15"); funnelChart.title = "评论处理漏斗"; funnelChart.hasLegend = false;
}

const sceneRows = aggregates.filter(x=>x.type==="scenario");
const painRows = aggregateOverviewByLabel(aggregates.filter(x=>x.type==="pain_point"), analyzedCount);
const dashboardScenes = aggregateOverviewByLabel(sceneRows, analyzedCount);
const dashboardDiffs = comparisonRows.filter(x=>x.comparison_eligible===true).sort((a,b)=>(b.comparison_score||0)-(a.comparison_score||0));
// 可选业务子报表：只有分析引擎明确产出结构化数据时才创建，避免用
// 五维/16维标签臆造消费者画像或购买动机。
const summaryPayload = data?.summary && typeof data.summary === "object" ? data.summary : {};
const consumerProfileSource = Array.isArray(data.consumer_profile)
  ? data.consumer_profile
  : (Array.isArray(summaryPayload.consumer_profile) ? summaryPayload.consumer_profile : []);
const consumerProfileRows = consumerProfileSource.length
  ? [...consumerProfileSource].sort((a,b) => {
      const order = {"人物特征":0,"使用时刻":1,"时刻":1,"使用地点":2,"地点":2,"行为":3,"使用行为":3};
      const ad = String(a.dimension || a.画像维度 || ""), bd = String(b.dimension || b.画像维度 || "");
      return (order[ad] ?? 9) - (order[bd] ?? 9)
        || Number(b.rate || b.占比 || 0) - Number(a.rate || a.占比 || 0)
        || Number(b.count || b.提及次数 || 0) - Number(a.count || a.提及次数 || 0);
    }).map(item => [
      item.dimension || item.画像维度 || "", item.name || item.描述 || item.label || "",
      Number(item.count || item.提及次数 || 0), Number(item.rate || item.占比 || 0),
      item.dimension_15 || item.十五维标签 || item["15维标签"] || "",
      fineLabelText(item.fine_labels || item.细标签), item.asins || item.涉及ASIN || "",
      (item.evidence_ids || item.证据编号 || []).toString(),
    ]).filter(row => row[1]) : [];
if (consumerProfileRows.length) {
  const profileSections = [["人物特征", "人物特征"], ["使用时刻", "使用时刻"], ["使用地点", "使用地点"], ["行为", "行为"]].map(([key, title]) => {
    const rows = consumerProfileRows.filter(row => String(row[0] || "") === key || String(row[0] || "") === key.replace("使用", ""));
    return {
      title,
      rows: rows.map(row => [row[1], row[2], row[3], row[4], row[5], row[6]]),
      evidence: rows.map(row => ({ keys: evidenceKeyList(row[7]), item: { asin: row[6], type_zh: title, name: row[1] } })),
    };
  });
  writeSectionedTable("消费者画像", profileSections, ["描述","提及次数","维度内占比","16维标签","细标签","涉及ASIN"], [28, 12, 14, 22, 36, 22], profileSections.map(section => section.evidence));
}
const purchaseMotiveSource = Array.isArray(data.purchase_motives)
  ? data.purchase_motives
  : (Array.isArray(summaryPayload.purchase_motives) ? summaryPayload.purchase_motives : []);
const purchaseMotiveTotal = purchaseMotiveSource.reduce((sum, item) => sum + Number(item.count || item.提及次数 || 0), 0);
const purchaseMotiveRows = purchaseMotiveSource.length
  ? [...purchaseMotiveSource.reduce((map, item) => {
      const key = String(item.name || item.购买动机 || item.label || "").trim();
      if (!key) return map;
      const current = map.get(key);
      if (!current) map.set(key, {...item, name:key, count:Number(item.count || item.提及次数 || 0)});
      else current.count = Number(current.count || 0) + Number(item.count || item.提及次数 || 0);
      return map;
    }, new Map()).values()].sort((a,b) => Number(b.count || b.提及次数 || 0) - Number(a.count || a.提及次数 || 0)).map(item => [
      item.name || item.购买动机 || item.label || "", item.type || item.动机类型 || "",
      Number(item.count || item.提及次数 || 0), purchaseMotiveTotal > 0 ? Number(item.count || item.提及次数 || 0) / purchaseMotiveTotal : 0,
      item.dimension_15 || item.十五维标签 || item["15维标签"] || "", fineLabelText(item.fine_labels || item.细标签),
      item.reason || item.原因 || "", item.related_labels || item.关联标签 || "",
      item.asins || item.涉及ASIN || "", (item.evidence_ids || item.证据编号 || []).toString(),
    ]).filter(row => row[0]) : [];
if (purchaseMotiveRows.length) {
  writeLinkedTable(
    "购买动机",
    ["购买动机","提及次数","板块内占比","16维标签","关联标签","涉及ASIN"],
    // 表头是 6 列（购买动机/提及次数/板块内占比/16维标签/关联标签/涉及ASIN）；
    // row[5] 与 row[7] 内容重复（都是同一批细标签名），只保留一列，避免值超宽触发工作簿自检。
    purchaseMotiveRows.map(row => [row[0], row[2], row[3], row[4], row[5], row[8]]),
    [28, 12, 14, 22, 36, 22],
    purchaseMotiveRows.map(row => ({ keys: evidenceKeyList(row[9]), item: { asin: row[7], type_zh: row[1], name: row[0] } })),
  );
}
// 问答集（购买前调研问题）：供人工手动问答与自动问答共用同一份题目
const questionSetRows = Array.isArray(data?.问答集)
  ? data.问答集
  : (Array.isArray(data?.summary?.问答集) ? data.summary.问答集 : []);
if (questionSetRows.length) {
  writeTable(
    "问答集",
    ["序号", "问题", "类型", "主题", "来源"],
    questionSetRows.map(item => [
      item?.["序号"] ?? "", String(item?.["问题"] ?? ""), String(item?.["类型"] ?? ""),
      String(item?.["主题"] ?? ""), String(item?.["来源"] ?? ""),
    ]),
    [8, 78, 14, 14, 12],
  );
}
if (variantComparisonRows.length) {
  const controlRows = attributeDefinitions.length
    ? attributeDefinitions.map(item=>[item.字段,"全部"])
    : [["属性组合筛选","全部"],["筛选状态","MCP未返回可跨父体比较的结构化属性"]];
  controlRows.push(["筛选范围",isMarketScope ? "当前细分市场/ASIN范围" : "顶层五维"],["说明","多个条件按交集筛选；属性来自本次MCP响应"]);
  overview.getRangeByIndexes(2,3,controlRows.length,2).values = controlRows;
  overview.getRangeByIndexes(2,3,controlRows.length,1).format = {fill:"#D9EAF7",font:{bold:true}};
  overview.getRangeByIndexes(2,3,controlRows.length,1).format.columnWidth = 24; overview.getRangeByIndexes(2,4,controlRows.length,1).format.columnWidth = 42;
  attributeDefinitions.forEach((item,index)=>{
    const helperColumn=60+index;
    const values=["全部",...item.可选值];
    overview.getRangeByIndexes(0,helperColumn,values.length+1,1).values=[[`${item.字段}选项`],...values.map(value=>[value])];
    overview.getRange(`E${3+index}`).dataValidation={rule:{type:"list",formula1:`='分析概览'!$${excelColumn(helperColumn)}$2:$${excelColumn(helperColumn)}$${values.length+1}`}};
  });
  // 所有五维图表用跨ASIN纯母标签聚合，保证横轴无重复
  addBarChart(overview, painRows.slice(0,8), {title:"高频痛点 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:26,chartStart:"A17",chartEnd:"F32"});
  const sellingRows = aggregateOverviewByLabel(aggregates.filter(x=>x.type==="selling_point"), analyzedCount).slice(0,8);
  addBarChart(overview, sellingRows, {title:"核心卖点 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:32,chartStart:"G17",chartEnd:"L32"});
  const unmetRows = aggregateOverviewByLabel(aggregates.filter(x=>x.type==="unmet_need"), analyzedCount).slice(0,8);
  addBarChart(overview, unmetRows, {title:"未满足需求 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:38,chartStart:"A33",chartEnd:"F48"});
  const chartSceneRows = aggregateOverviewByLabel(aggregates.filter(x=>x.type==="scenario"), analyzedCount).slice(0,8);
  addBarChart(overview, chartSceneRows, {title:"核心场景 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:44,chartStart:"G33",chartEnd:"L48"});
  const personaRows = aggregateOverviewByLabel(aggregates.filter(x=>x.type==="persona"), analyzedCount).slice(0,8);
  addBarChart(overview, personaRows, {title:"核心人群 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:50,chartStart:"A49",chartEnd:"F64"});
} else {
  addBarChart(overview, painRows.slice(0,8), {title:"高频痛点 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:26,chartStart:"A17",chartEnd:"F32"});
  addBarChart(overview, dashboardScenes.slice(0,8), {title:"核心场景 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:29,chartStart:"G17",chartEnd:"L32"});
  if (explicitRoleMode) {
    addBarChart(overview, dashboardDiffs, {title:"当前范围标签提及 TOP 8",label:x=>`${x.type_zh||""}｜${displayLabel(x)}`,value:x=>x.mention_rate ?? x.product_rate ?? 0,helperColumn:32,chartStart:"A34",chartEnd:"L50",percent:true});
  } else {
    addBarChart(overview, dashboardDiffs, {title:"当前范围高频标签 TOP 8",label:x=>`${x.type_zh||""}｜${displayLabel(x)}`,value:x=>x.mention_rate,helperColumn:32,chartStart:"A34",chartEnd:"L50",percent:true});
  }
}
if (dimensionSummary.length) {
  const dimensionByCode = new Map(dimensionSummary.map(row=>[row.dimension_code,row]));
  const completeDimensionSummary = fixedSecondaryDimensions.map(([dimension_code,dimension_name])=>({
    dimension_code, dimension_name,
    unique_review_count:Number(dimensionByCode.get(dimension_code)?.unique_review_count || 0),
  }));
  addBarChart(overview, completeDimensionSummary, {
    title:"16项二级分类覆盖评论数", label:x=>`${x.dimension_code} ${x.dimension_name}`,
    value:x=>x.unique_review_count, helperColumn:56, limit:15,
    chartStart:variantComparisonRows.length?"A65":"A52", chartEnd:variantComparisonRows.length?"L85":"L72",
  });
}
// 暂时去掉场景与人群表，等 Rufus 问答上传后再按新格式做
// if (sceneRows.length) {
//   const sceneSheet = writeTable("场景与人群", ["ASIN","场景英文","场景中文","视觉关键词","人群","人群画像（评论场景依据）","提及频次","提及率","核心搜索词","ABA排名","置信度","证据数量"], sceneRows.map(x=>{ const keyword=keywordForInsight(x); return [x.asin,x.canonical_en,x.canonical_zh,x.visual_keywords||"",x.audience||"",x.profile_evidence||"",x.mention_count,x.mention_rate,keyword?.核心搜索词||"",keyword?.ABA排名??null,x.confidence,x.mention_count]; }), [18,34,26,28,28,52,14,14,24,14,18,14]);
//   sceneSheet.getRange(`H2:H${sceneRows.length+1}`).format.numberFormat = "0.0%";
//   addFilterAwareBarChart(sceneSheet, {rowCount:sceneRows.length,title:"筛选后使用场景 TOP 8",labelColumn:2,valueColumn:6,helperColumn:12,chartStart:"Q2",chartEnd:"X18"});
// }
const keywordRows = (data.关键词 || []).map(x => [x.ASIN,x.核心搜索词,x.周搜索量,x.自然流量,x.广告流量,x.流量获取率,x.自然排名,x.广告排名,x.ABA排名,x.数据来源||"MCP"]);
if (keywordRows.length) {
  const keywordSheet = writeTable("MCP关键词数据", ["ASIN","核心搜索词","周搜索量","自然流量","广告流量","流量获取率","自然排名","广告排名","ABA排名","数据来源"], keywordRows, [18,26,16,16,16,16,14,14,16,18]);
  keywordSheet.getRange(`B2:E${keywordRows.length+1}`).format.numberFormat = "#,##0.00";
  keywordSheet.getRange(`F2:F${keywordRows.length+1}`).format.numberFormat = "0.0%";
}
const abaRanking = (data.关键词 || []).filter(x=>Number.isFinite(Number(x.ABA排名)) && Number(x.ABA排名)>0).slice().sort((a,b)=>Number(a.ABA排名)-Number(b.ABA排名));
const abaRankingRows = abaRanking.map((x,index)=>[index+1,x.ASIN,x.核心搜索词,Number(x.ABA排名),x.周搜索量,x.总流量,x.自然流量,x.广告流量,x.流量获取率,x.自然排名,x.广告排名,x.数据来源||"西柚 MCP"]);
if (abaRankingRows.length) {
  const abaRankingSheet = writeTable("ABA关键词排行", ["表内序号","ASIN","核心搜索词","ABA排名","周搜索量","总流量","自然流量","广告流量","流量获取率","自然排名","广告排名","数据来源"], abaRankingRows, [12,18,28,14,16,14,14,14,16,14,14,18]);
  abaRankingSheet.getRange(`D2:H${abaRankingRows.length+1}`).format.numberFormat = "#,##0.00";
  abaRankingSheet.getRange(`I2:I${abaRankingRows.length+1}`).format.numberFormat = "0.0%";
}
const abaTrendRows = (data.关键词 || []).flatMap(x=>normalizeAbaRows(x).map(row=>[
  x.ASIN,x.核心搜索词,row.周开始,row.周结束,row.ABA排名,row.周搜索量,row["Top ASIN"]||"",x.数据来源||"西柚 MCP",
]));
if (abaTrendRows.length) {
  const abaTrendSheet = writeTable("ABA趋势数据", ["ASIN","核心搜索词","周开始","周结束","ABA排名","周搜索量","Top ASIN","数据来源"], abaTrendRows, [18,28,16,16,14,16,38,18]);
  abaTrendSheet.getRange(`E2:F${abaTrendRows.length+1}`).format.numberFormat = "#,##0";
  const trendPairs = [...new Set(abaTrendRows.map(row=>`${row[0]}｜${row[1]}`))];
  const defaultPair = trendPairs.slice().sort((a,b)=>abaTrendRows.filter(row=>`${row[0]}｜${row[1]}`===b).length-abaTrendRows.filter(row=>`${row[0]}｜${row[1]}`===a).length)[0];
  abaTrendSheet.getRange("J2:K4").values = [["趋势关键词",defaultPair],["指标说明","ABA排名越低越好"],["筛选方式","从下拉列表选择 ASIN 与关键词"]];
  abaTrendSheet.getRange("J2:J4").format = {fill:"#D9EAF7",font:{bold:true}};
  abaTrendSheet.getRange("J2:J4").format.columnWidth=18; abaTrendSheet.getRange("K2:K4").format.columnWidth=42;
  abaTrendSheet.getRange(`T1:T${trendPairs.length+1}`).values = [["趋势关键词选项"],...trendPairs.map(value=>[value])];
  abaTrendSheet.getRange("K2").dataValidation = {rule:{type:"list",formula1:`='ABA趋势数据'!$T$2:$T$${trendPairs.length+1}`}};
  abaTrendSheet.getRange(`W1:Z${abaTrendRows.length+1}`).values = [["趋势键","周开始","ABA排名","周搜索量"],...abaTrendRows.map(row=>[`${row[0]}｜${row[1]}`,null,null,null])];
  for (let index=0; index<abaTrendRows.length; index++) {
    const row=index+2;
    abaTrendSheet.getRange(`X${row}`).formulas = [[`=IF($K$2=W${row},C${row},"")`]];
    abaTrendSheet.getRange(`Y${row}`).formulas = [[`=IF($K$2=W${row},E${row},"")`]];
    abaTrendSheet.getRange(`Z${row}`).formulas = [[`=IF($K$2=W${row},F${row},"")`]];
  }
  if (trendPairs.some(pair=>abaTrendRows.filter(row=>`${row[0]}｜${row[1]}`===pair).length>1)) {
    const chart = abaTrendSheet.charts.add("line", {chartType:"line",title:"所选关键词 ABA排名周趋势（越低越好）",hasLegend:false});
    const series = chart.series.add("ABA排名");
    series.categoryFormula = `'ABA趋势数据'!$X$2:$X$${abaTrendRows.length+1}`;
    series.formula = `'ABA趋势数据'!$Y$2:$Y$${abaTrendRows.length+1}`;
    chart.setPosition("J6", "R22"); chart.title = "所选关键词 ABA排名周趋势（越低越好）"; chart.hasLegend = false;
  }
}
const keywordMissing = data.关键词缺失说明 || [];
const productRows = (data.商品 || []).map(x => [x.ASIN,x.标题,x.价格,x.货币,x.评分,x.评论数,x.亚马逊链接,x.数据来源||"MCP"]);
if (productRows.length) writeTable("MCP商品数据", ["ASIN","标题","价格","货币","评分","评论数","亚马逊链接","数据来源"], productRows, [18,64,14,12,12,14,42,18]);
const salesPayload = data.销量数据 || {};
const asinSales = (salesPayload.ASIN销量趋势 || []).slice().sort((a,b)=>String(a.ASIN).localeCompare(String(b.ASIN)) || String(a.月份).localeCompare(String(b.月份)));
const categorySales = (salesPayload.类目市场趋势 || []).slice().sort((a,b)=>String(a.月份).localeCompare(String(b.月份)));
if (asinSales.length) {
  const salesSheet = writeTable("ASIN销量明细", ["ASIN","月份","选用销量","销量口径","父体销量","子体销量","选用销售额","父体销售额","子体销售额","价格","BSR排名","环比","数据来源"], asinSales.map(x=>[x.ASIN,x.月份,x.销量,x.销量口径,x.父体销量,x.子体销量,x.销售额,x.父体销售额,x.子体销售额,x.价格,x.BSR排名,null,x.数据来源]), [18,16,14,14,14,14,16,16,16,14,14,14,18]);
  salesSheet.getRange(`C2:K${asinSales.length+1}`).format.numberFormat = "#,##0.00";
  for (let row=2; row<=asinSales.length+1; row++) {
    salesSheet.getRange(`L${row}`).formulas = [[row === 2 ? "" : `=IF(A${row}=A${row-1},IFERROR(C${row}/C${row-1}-1,""),"")`]];
  }
  salesSheet.getRange(`L2:L${asinSales.length+1}`).format.numberFormat = "0.0%";
}
if (categorySales.length) {
  const categorySheet = writeTable("市场销量趋势", ["月份","类目销量","类目销售额","环比","同比","数据来源"], categorySales.map(x=>[x.月份,x.销量,x.销售额,null,null,x.数据来源]), [18,18,20,14,14,18]);
  categorySheet.getRange(`B2:C${categorySales.length+1}`).format.numberFormat = "#,##0.00";
  for (let row=2; row<=categorySales.length+1; row++) {
    categorySheet.getRange(`D${row}`).formulas = [[row === 2 ? "" : `=IFERROR(B${row}/B${row-1}-1,"")`]];
    categorySheet.getRange(`E${row}`).formulas = [[row <= 13 ? "" : `=IFERROR(B${row}/B${row-12}-1,"")`]];
  }
  categorySheet.getRange(`D2:E${categorySales.length+1}`).format.numberFormat = "0.0%";
  const categoryChart = categorySheet.charts.add("line", categorySheet.getRange(`A1:B${categorySales.length+1}`));
  categoryChart.setPosition("H2", "P18"); categoryChart.title = "类目月销量趋势"; categoryChart.hasLegend = false; categoryChart.yAxis = {numberFormatCode:"#,##0"};
}
const salesAsins = [...new Set(asinSales.map(x=>x.ASIN))];
const chartSalesAsins = salesAsins.slice().sort((a,b)=>
  asinSales.filter(x=>x.ASIN===b).reduce((sum,row)=>sum+Number(row.销量||0),0)
  - asinSales.filter(x=>x.ASIN===a).reduce((sum,row)=>sum+Number(row.销量||0),0)
).slice(0,8);
const salesMonths = [...new Set(asinSales.map(x=>String(x.月份)))].sort();
const matrixRows = salesAsins.length ? salesAsins.length : 1;
const matrixHeaders = ["ASIN", ...salesMonths, "累计销量", "月均销量"];
if (salesAsins.length) {
  const matrixSheet = workbook.worksheets.add("ASIN销量分析");
  matrixSheet.getRangeByIndexes(0,0,1,matrixHeaders.length).values = [matrixHeaders];
  matrixSheet.getRangeByIndexes(0,0,1,matrixHeaders.length).format = {fill:"#1F4E78",font:{bold:true,color:"#FFFFFF"},wrapText:true,rowHeight:30};
  salesAsins.forEach((asin,rowIndex)=>{
    const excelRow = rowIndex + 2;
    matrixSheet.getRange(`A${excelRow}`).values = [[asin]];
    salesMonths.forEach((month,colIndex)=>{
      const sourceIndex = asinSales.findIndex(x=>x.ASIN===asin && String(x.月份)===month);
      const column = excelColumn(1 + colIndex);
      matrixSheet.getRange(`${column}${excelRow}`).formulas = [[sourceIndex >= 0 ? `='ASIN销量明细'!C${sourceIndex+2}` : ""]];
    });
    const firstMonthColumn = "B";
    const lastMonthColumn = excelColumn(salesMonths.length);
    const totalColumn = excelColumn(salesMonths.length + 1);
    const averageColumn = excelColumn(salesMonths.length + 2);
    matrixSheet.getRange(`${totalColumn}${excelRow}`).formulas = [[`=SUM(${firstMonthColumn}${excelRow}:${lastMonthColumn}${excelRow})`]];
    matrixSheet.getRange(`${averageColumn}${excelRow}`).formulas = [[`=IFERROR(AVERAGE(${firstMonthColumn}${excelRow}:${lastMonthColumn}${excelRow}),"")`]];
  });
  const chart = matrixSheet.charts.add("line", {chartType:"line",title:"产品与竞品月销量对比",hasLegend:true});
  chartSalesAsins.forEach(asin=>{
    const rowIndex = salesAsins.indexOf(asin);
    const series = chart.series.add(asin);
    series.categoryFormula = `'ASIN销量分析'!$B$1:$${excelColumn(salesMonths.length)}$1`;
    series.formula = `'ASIN销量分析'!$B$${rowIndex+2}:$${excelColumn(salesMonths.length)}$${rowIndex+2}`;
  });
  chart.setPosition(`A${salesAsins.length+5}`, `J${salesAsins.length+22}`); chart.title = "累计销量最高的 ASIN 月销量趋势 TOP 8"; chart.hasLegend = true; chart.yAxis = {numberFormatCode:"#,##0"};
  matrixSheet.showGridLines = false; matrixSheet.freezePanes.freezeRows(1);
  matrixSheet.getRangeByIndexes(0,0,matrixRows+1,matrixHeaders.length).format.wrapText = true;
  matrixSheet.getRange(`A1:A${matrixRows+1}`).format.columnWidth = 18;
  if (matrixHeaders.length > 1) matrixSheet.getRangeByIndexes(0,1,matrixRows+1,matrixHeaders.length-1).format.columnWidth = 14;
  const matrixTable = matrixSheet.tables.add(`A1:${excelColumn(matrixHeaders.length-1)}${matrixRows+1}`, true, `ReviewData${++tableIndex}`);
  matrixTable.style = "TableStyleMedium2";
  matrixTable.showFilterButton = true;
}
const missingSales = salesPayload.缺失说明 || [];
if (evidenceRows.length) reservedSheets.set("证据索引", workbook.worksheets.add("证据索引"));
if (aggregates.length) {
  for (const [type,sheetName] of Object.entries(fiveDimensionSheets)) {
    const items=aggregates.filter(item=>item.type===type).sort((a,b)=>Number(b.mention_count||0)-Number(a.mention_count||0));
    if (!items.length) continue;
    // 字段分组：属性区 → 主统计区 → 追溯区
    const headers=[
      ...(explicitRoleMode?["产品/竞品"]:[]),
      // 属性区
      "父ASIN","子ASIN",...attributeDefinitions.map(item=>item.字段),
      // 主统计区
      "五维类型","母标签","提及评论数","提及率","置信度",
      // 追溯区
      "细标签总数","细标签（提及数）","评论总数",
    ];
    const rows=items.map(item=>[
      ...(explicitRoleMode?[roleForAsin(item.asin)]:[]),
      // 属性区
      parentForAsin(item.asin),item.asin,...attributesForAsin(item.asin),
      // 主统计区
      item.type_zh||fiveDimensionNames[item.type]||"",displayLabel(item),
      Number(item.mention_count||0),Number(item.mention_rate||0),item.confidence||"",
      // 追溯区
      Array.isArray(item.fine_labels)?item.fine_labels.length:0,
      fineSummary(item),Number(item.review_total||0),
    ]);
    const {sheet,evidenceCount}=writeEvidenceTable(sheetName,headers,rows,[12,18,18,...attributeDefinitions.map(()=>16),16,28,44,14,16,14,14,18],items);
    sheet.getRange(`A2:${excelColumn(headers.length+evidenceCount-1)}${items.length+1}`).format.rowHeight=22;
    // 注意：这些列号是 0-based 的数组索引，excelColumn 函数会自动 +1 转成 Excel 列号
    // 数组索引：父ASIN(0) 子ASIN(1) ...动态属性(2~1+attr) 五维类型(2+attr) 母标签(3+attr)
    const baseCol = explicitRoleMode ? 2 : 1;
    const labelColumn = baseCol + attributeDefinitions.length + 2;  // 母标签 = 3+attr
    const valueColumn = baseCol + attributeDefinitions.length + 3; // 提及评论数 = 4+attr
    const rateColumn = baseCol + attributeDefinitions.length + 4;  // 提及率 = 5+attr
    sheet.getRange(`${excelColumn(rateColumn)}2:${excelColumn(rateColumn)}${items.length+1}`).format.numberFormat="0.0%";
    const helperColumn=headers.length+evidenceCount;
    addFilterAwareBarChart(sheet,{rowCount:items.length,title:`筛选后${fiveDimensionNames[type]} TOP 8`,labelColumn,valueColumn,helperColumn,chartStart:`${excelColumn(helperColumn+4)}2`,chartEnd:`${excelColumn(helperColumn+11)}18`,aggregateDuplicateLabels:true});
  }

  const dimensionItems=[];
  for (const aggregate of aggregates) {
    const fineLabels=(aggregate.fine_labels||[]).length ? aggregate.fine_labels : [{fine_label_zh:displayLabel(aggregate),fine_label_en:"",mention_count:aggregate.mention_count||0}];
    for (const fine of fineLabels) {
      const keys=evidenceForFineLabel(aggregate,fine);
      dimensionItems.push({
        ...aggregate,
        fine_label_zh:fine.fine_label_zh||fine.fine_label_en||displayLabel(aggregate),
        fine_label_en:fine.fine_label_en||"",
        fine_mention_count:Number(fine.mention_count||keys.length||0),
        evidence_review_keys:keys.length?keys:evidenceKeys(aggregate),
      });
    }
  }
  dimensionItems.sort((a,b)=>Number(b.fine_mention_count||0)-Number(a.fine_mention_count||0)||String(a.dimension_code||"").localeCompare(String(b.dimension_code||""))||String(a.fine_label_zh||"").localeCompare(String(b.fine_label_zh||""),"zh-CN"));
  if (dimensionItems.length) {
    const headers=[...(explicitRoleMode?["产品/竞品"]:[]),"父ASIN","子ASIN",...attributeDefinitions.map(item=>item.字段),"五维类型","16维分类","母标签","细分需求点","细标签英文","总提及次数","提及率","评论总数","置信度"];
    const rows=dimensionItems.map(item=>[
      ...(explicitRoleMode?[roleForAsin(item.asin)]:[]),parentForAsin(item.asin),item.asin,...attributesForAsin(item.asin),
      item.type_zh||fiveDimensionNames[item.type]||"",item.dimension_name||"",displayLabel(item),item.fine_label_zh||"",item.fine_label_en||"",
      item.fine_mention_count,Number(item.review_total||0)?item.fine_mention_count/Number(item.review_total):0,Number(item.review_total||0),item.confidence||"",
    ]);
    const {sheet,evidenceCount}=writeEvidenceTable("16维需求明细",headers,rows,[12,18,18,...attributeDefinitions.map(()=>16),16,24,28,30,30,16,14,14,18],dimensionItems);
    sheet.getRange(`A2:${excelColumn(headers.length+evidenceCount-1)}${dimensionItems.length+1}`).format.rowHeight=22;
    // 注意：这些列号是 0-based 的数组索引，excelColumn 函数会自动 +1 转成 Excel 列号
    // 数组索引：父ASIN(0) 子ASIN(1) ...动态属性(2~1+attr) 五维类型(2+attr) 16维分类(3+attr)
    // 母标签(4+attr) 细标签(5+attr) 细标签英文(6+attr) 提及评论数(7+attr) 提及率(8+attr)
    const baseCol = explicitRoleMode ? 2 : 1;
    const labelColumn = baseCol + attributeDefinitions.length + 2;  // 16维分类 = 3+attr
    const valueColumn = baseCol + attributeDefinitions.length + 6;  // 提及评论数 = 7+attr
    const rateColumn = baseCol + attributeDefinitions.length + 7;  // 提及率 = 8+attr
    sheet.getRange(`${excelColumn(rateColumn)}2:${excelColumn(rateColumn)}${dimensionItems.length+1}`).format.numberFormat="0.0%";
    const helperColumn=headers.length+evidenceCount;
    addFilterAwareBarChart(sheet,{rowCount:dimensionItems.length,title:"筛选后16维标签 TOP 8",labelColumn,valueColumn,helperColumn,chartStart:`${excelColumn(helperColumn+4)}2`,chartEnd:`${excelColumn(helperColumn+11)}18`,aggregateDuplicateLabels:true});
  }
}
// if (variantComparisonRows.length) {
  // const {sheet:compareSheet} = writeEvidenceTable(
    // "同型号变体统计",
    // ["统计口径","父体ASIN列表","子ASIN列表",...attributeDefinitions.map(x=>x.字段),"分析状态","痛点提及数","卖点提及数","未满足需求提及数","TOP3痛点/卖点","总评论数","痛点提及率","置信度","商品标题"],
    // variantComparisonRows,
    // [16,24,30,...attributeDefinitions.map(()=>16),12,14,14,16,50,14,14,18,54], variantComparisonItems,
  // );
//   compareSheet.getRange(`${excelColumn(variantRateColumn)}2:${excelColumn(variantRateColumn)}${variantComparisonRows.length+1}`).format.numberFormat = "0.0%";
//   compareSheet.getRange(`${excelColumn(variantTitleColumn)}2:${excelColumn(variantTitleColumn)}${variantComparisonRows.length+1}`).format.wrapText = false;
//   compareSheet.getRange(`${excelColumn(variantLabelColumn)}2:${excelColumn(variantLabelColumn)}${variantComparisonRows.length+1}`).format.wrapText = true;
//   compareSheet.getRange(`A2:${excelColumn(variantEligibilityColumn)}${variantComparisonRows.length+1}`).format.rowHeight = 34;
//   compareSheet.getRange(`${variantEligibilityLetter}1`).values = [["当前筛选"]];
//   compareSheet.getRange(`${variantEligibilityLetter}1`).format = {fill:"#D9EAF7",font:{bold:true},wrapText:true};
//   compareSheet.getRange(`${variantEligibilityLetter}1`).format.columnWidth = 12;
//   compareSheet.getRange(`${variantParentKeyLetter}2:${variantParentKeyLetter}${variantComparisonRows.length+1}`).values = variantComparisonItems.map(item=>[parentLabelKey(item)]);
//   compareSheet.getRange(`${variantParentKeyLetter}1:${variantParentKeyLetter}${variantComparisonRows.length+1}`).format.font = {color:"#FFFFFF"};
//   compareSheet.getRange(`${variantParentKeyLetter}1`).format.columnWidth = 2;
//   addVariantComparisonChart(compareSheet, variantComparisonRows.length);
// } else if (!explicitRoleMode && comparisonRows.length) {
//   const compareSheet = writeTable("同型号变体统计", ["标签类型","16维编码","16维分类","归一标签英文","归一标签中文","提及率","评论池提及率","备注"], comparisonRows.map(x=>[x.type_zh,x.dimension_code||"",x.dimension_name||"",x.canonical_en,x.canonical_zh,x.product_rate,x.competitor_average_rate,"仅展示统计，不生成产品/竞品差异结论"]), [16,14,22,30,24,18,18,42]);
//   compareSheet.getRange(`F2:H${comparisonRows.length+1}`).format.numberFormat = "0.0%";
//   compareSheet.getRange(`N2:N${comparisonRows.length+1}`).format.numberFormat = "0.0%";
//   addFilterAwareBarChart(compareSheet, {rowCount:comparisonRows.length,title:"筛选后可信差异 TOP 8",labelColumn:4,valueColumn:7,sortColumn:13,eligibilityColumn:14,helperColumn:16,chartStart:"U2",chartEnd:"AB18",percent:true});
// }
// const kano = type => ({pain_point:"基本型（M）",selling_point:"期望型（P）",unmet_need:"兴奋型（A）",scenario:"场景需求",persona:"人群线索"}[type]||"待判断");
// const needRows = combineOverall(aggregates.filter(x=>["pain_point","selling_point","unmet_need"].includes(x.type)), analyzedCount).sort((a,b)=>(b.mention_count||0)-(a.mention_count||0));
// if (needRows.length) {
//   const {sheet:needsSheet,evidenceCount} = writeEvidenceTable("整体总结-需求卖点", ["需求类别","KANO建议","标签英文","标签中文","唯一提及数","原始加权提及数","提及率","涉及ASIN","置信度","业务说明"], needRows.map(x=>[x.type_zh,kano(x.type),x.canonical_en,x.canonical_zh,x.mention_count,x.original_mention_count||x.mention_count,x.mention_rate,x.asin,x.confidence,"统计层生成；FABE的产品属性与效果证据需结合真实产品参数验证"]), [16,18,28,24,16,18,14,18,18,58], needRows);
//   needsSheet.getRange(`G2:G${needRows.length+1}`).format.numberFormat = "0.0%";
//   const helperColumn = 10 + evidenceCount;
//   addFilterAwareBarChart(needsSheet, {rowCount:needRows.length,title:"筛选后需求与卖点 TOP 8",labelColumn:3,valueColumn:4,helperColumn,chartStart:`${excelColumn(helperColumn+4)}2`,chartEnd:`${excelColumn(helperColumn+11)}18`});
// }
// const sceneSummary = combineOverall(aggregates.filter(x=>x.type==="scenario"), analyzedCount).sort((a,b)=>(b.mention_count||0)-(a.mention_count||0));
// const personaSummary = combineOverall(aggregates.filter(x=>x.type==="persona"), analyzedCount).sort((a,b)=>(b.mention_count||0)-(a.mention_count||0));
// if (sceneSummary.length || personaSummary.length) {
//   const sheet = workbook.worksheets.add("整体总结-场景人群");
//   sheet.showGridLines = false;
//   const addSection = (title, titleRow, headers, rows, widths, items) => {
//     const keysByRow = items.map(evidenceKeys);
//     const evidenceCount = keysByRow.some(keys=>keys.length) ? 1 : 0;
//     const finalHeaders = [...headers, ...(evidenceCount ? ["证据导航"] : [])];
//     const finalRows = rows.map((row,index)=>[...row, ...(evidenceCount ? [keysByRow[index].length ? `查看全部 ${keysByRow[index].length} 条证据` : ""] : [])]);
//     const finalWidths = [...widths, ...(evidenceCount ? [24] : [])];
//     const headerRow = titleRow + 1;
//     const dataStartRow = headerRow + 1;
//     sheet.getRange(`A${titleRow}:${excelColumn(finalHeaders.length-1)}${titleRow}`).merge();
//     sheet.getRange(`A${titleRow}`).values = [[title]];
//     sheet.getRange(`A${titleRow}:${excelColumn(finalHeaders.length-1)}${titleRow}`).format = {fill:"#D9EAF7",font:{bold:true,color:"#1F4E78",size:13},rowHeight:26};
//     sheet.getRangeByIndexes(headerRow-1,0,1,finalHeaders.length).values = [finalHeaders];
//     if (finalRows.length) sheet.getRangeByIndexes(dataStartRow-1,0,finalRows.length,finalHeaders.length).values = finalRows;
//     const endRow = Math.max(dataStartRow, dataStartRow + finalRows.length - 1);
//     const range = sheet.getRange(`A${headerRow}:${excelColumn(finalHeaders.length-1)}${endRow}`);
//     sheet.getRange(`A${headerRow}:${excelColumn(finalHeaders.length-1)}${headerRow}`).format = {fill:"#1F4E78",font:{bold:true,color:"#FFFFFF"},wrapText:true,rowHeight:30};
//     styleSheet(sheet, range, finalWidths, endRow-headerRow+1);
//     const table = sheet.tables.add(`A${headerRow}:${excelColumn(finalHeaders.length-1)}${endRow}`, true, `ReviewData${++tableIndex}`);
//     table.style = "TableStyleMedium2";
//     table.showFilterButton = true;
//     keysByRow.forEach((keys,rowIndex)=>{
//       if (keys.length) {
//         const source={sheetName:"整体总结-场景人群",row:dataStartRow+rowIndex,column:headers.length+1};
//         const groupId=registerEvidenceGroup(items[rowIndex],keys,source);
//         const cell=sheet.getRangeByIndexes(dataStartRow-1+rowIndex,headers.length,1,1);
//         cell.values=[[`查看 ${keys.length} 条证据`]];
//         cell.format={fill:"#EAF3F8",font:{bold:true,color:"#0563C1"},horizontalAlignment:"center",verticalAlignment:"center",wrapText:false};
//         evidenceNavigationCells.push({groupId,...source});
//       }
//     });
//     return {headerRow,dataStartRow,endRow,evidenceCount,totalColumns:finalHeaders.length};
//   };
//
//   let nextRow = 1;
//   if (false) {
//     const headers = ["场景英文","场景中文","视觉关键词","人群受众","人群画像（评论场景依据）","唯一提及数","原始加权提及数","核心搜索词","ABA排名","涉及ASIN","置信度"];
//     const rows = sceneSummary.map(x=>{ const keyword=keywordForInsight(x); return [x.canonical_en,x.canonical_zh,x.visual_keywords||"",x.audience||"",x.profile_evidence||"",x.mention_count,x.original_mention_count||x.mention_count,keyword?.核心搜索词||"",keyword?.ABA排名??null,x.asin,x.confidence]; });
//     const section = addSection("核心场景", nextRow, headers, rows, [32,26,28,28,52,16,18,24,14,18,18], sceneSummary);
//     addFilterAwareBarChart(sheet, {rowCount:rows.length,title:"筛选后核心场景 TOP 8",labelColumn:1,valueColumn:5,helperColumn:section.totalColumns,chartStart:`${excelColumn(section.totalColumns+4)}${section.headerRow}`,chartEnd:`${excelColumn(section.totalColumns+11)}${section.headerRow+16}`,dataStartRow:section.dataStartRow,helperStartRow:section.headerRow});
//     nextRow = section.endRow + 3;
//   }
//   if (personaSummary.length) {
//     const headers = ["人群英文","人群中文","画像依据","唯一提及数","原始加权提及数","提及率","涉及ASIN","置信度"];
//     const rows = personaSummary.map(x=>[x.canonical_en,x.canonical_zh,x.profile_evidence||x.audience||"",x.mention_count,x.original_mention_count||x.mention_count,x.mention_rate,x.asin,x.confidence]);
//     const section = addSection("核心人群", nextRow, headers, rows, [30,26,56,16,18,14,24,18], personaSummary);
//     sheet.getRange(`F${section.dataStartRow}:F${section.endRow}`).format.numberFormat = "0.0%";
//     addFilterAwareBarChart(sheet, {rowCount:rows.length,title:"筛选后核心人群 TOP 8",labelColumn:1,valueColumn:3,helperColumn:section.totalColumns,chartStart:`${excelColumn(section.totalColumns+4)}${section.headerRow}`,chartEnd:`${excelColumn(section.totalColumns+11)}${section.headerRow+16}`,dataStartRow:section.dataStartRow,helperStartRow:section.headerRow});
//   }
// }
 const variantAudit = data.评论子体归属 || [];
 if (variantOverview.length) {
   const assignmentCounts = new Map();
   for (const row of variantAudit) {
     const asin = String(row.归属子ASIN || "");
     if (!asin) continue;
     const item = assignmentCounts.get(asin) || {exact:0,partial:0};
     if (row.归属状态 === "exact") item.exact += 1;
     if (row.归属状态 === "partial") item.partial += 1;
     assignmentCounts.set(asin,item);
   }
   const overviewRows = variantOverview.map(x=>{
     const counts = assignmentCounts.get(String(x.子ASIN)) || {exact:0,partial:0};
     return [
       ...(explicitRoleMode?[String(x.父体ASIN||"")===String(data.产品ASIN||"")?"产品":"竞品"]:[]),
       x.父体ASIN,x.子ASIN,x.归属评论数||0,...attributeDefinitions.map(item=>(variantAttributeMap.get(String(x.子ASIN||""))||new Map()).get(String(item.字段))||""),
       x.共同型号状态||"",x.共同父体数量||1,x.型号匹配置信度||"",counts.exact,counts.partial,
       Number(variantCatalog.find(row=>String(row.父体ASIN||"")===String(x.父体ASIN||"") && row.子ASIN==="未归属")?.状态统计?.unidentified||0),
       Number(variantCatalog.find(row=>String(row.父体ASIN||"")===String(x.父体ASIN||"") && row.子ASIN==="未归属")?.状态统计?.ambiguous||0),
       Number(variantCatalog.find(row=>String(row.父体ASIN||"")===String(x.父体ASIN||"") && row.子ASIN==="未归属")?.状态统计?.low_relevance||0),
       Number(variantCatalog.find(row=>String(row.父体ASIN||"")===String(x.父体ASIN||"") && row.子ASIN==="未归属")?.状态统计?.duplicate||0),
       x.商品标题||"",
     ];
   });
   const overviewHeaders = [...(explicitRoleMode?["角色"]:[]),"父体ASIN","子ASIN","实际分析评论数",...attributeDefinitions.map(item=>item.字段),"跨父体匹配状态","覆盖父体数","匹配置信度","精确归属数","唯一部分匹配数","未识别数（父体）","歧义数（父体）","低相关数（父体）","重复数（父体）","商品标题"];
   const sheet = writeTable(
    "型号与样本概览",
    overviewHeaders,
    overviewRows,
    [(explicitRoleMode?12:0),18,18,18,...attributeDefinitions.map(()=>16),18,14,18,16,20,18,16,18,16,58].filter((_,index)=>explicitRoleMode || index!==0),
  );
  const titleColumn=overviewHeaders.length-1, helperColumn=overviewHeaders.length+1;
  sheet.getRange(`${excelColumn(titleColumn)}2:${excelColumn(titleColumn)}${overviewRows.length+1}`).format.wrapText=false;
  addFilterAwareBarChart(sheet, {rowCount:overviewRows.length,title:"筛选后子体评论量",labelColumn:2,valueColumn:3,helperColumn,chartStart:`${excelColumn(helperColumn+4)}2`,chartEnd:`${excelColumn(helperColumn+11)}18`});
}

if (evidenceGroups.size) {
  const indexRows=[];
  const groupHeaderRows=new Map();
  // 消费者画像维度名与证据行类型名不同（时刻/地点/行为 -> scenario，人物特征 -> persona，购买动机 -> 卖点/痛点/未满足），
  // 这里做一次映射；匹配不到同类型时**不再回退取任意行**（否则会显示成别维度的细标签）。
  const evidenceTypeAlias=(name)=>({"使用时刻":"scenario","时刻":"scenario","使用地点":"scenario","地点":"scenario",
    "行为":"scenario","使用行为":"scenario","人物特征":"persona",
    "购买动机":"selling_point,unmet_need"})[name]||"";
  const pickEvidence=(item,id)=>{
    const matches=evidenceRowsById.get(id)||[];
    const rawType=String(item?.type||item?.type_zh||"");
    const aliases=new Set([rawType, ...evidenceTypeAlias(rawType).split(",")].filter(Boolean));
    const asins=new Set(String(item?.asin||"").split(/[、,\s]+/).filter(Boolean));
    const sameType=(row)=>{const t=String(row.type||""),tz=String(row.type_zh||"");
      return !aliases.size||aliases.has(t)||aliases.has(tz);};
    return matches.find(row=>sameType(row)&&(!asins.size||asins.has(String(row.asin||""))))
      || matches.find(row=>sameType(row))
      || {display_evidence_id:id,validation_status:"证据详情缺失"};
  };
  for (const group of evidenceGroups.values()) {
    const item=group.item||{};
    const label=item.canonical_zh||item.canonical_en||item.name||"未命名标签";
    const scope=item.asin||"整体";
    const typeName=item.type_zh||fiveDimensionNames[item.type]||item.type||"未分类";
    const groupTitle=`${scope}｜${typeName}｜${label}`;
    groupHeaderRows.set(group.id,indexRows.length+2);
    indexRows.push([groupTitle,group.keys.length,"","","","","",label,item.dimension_name||"",group.sources.length?"返回来源表":""]);
    for (const id of group.keys) {
      const row=pickEvidence(item,id);
      indexRows.push(["","",row.asin||"",evidenceId(row)||id,row.evidence_quote||"证据详情缺失",row.raw_label||row.fine_label_zh||"",variantForEvidence(row),label,row.dimension_name||item.dimension_name||"",""]);
    }
  }
  const evidenceSheet=writeTable("证据索引",["证据组（最终母标签口径）","本组证据数","ASIN","证据编号","证据摘录","原始细标签","变体/型号","最终母标签","16维分类","返回分析"],indexRows,[62,16,18,24,64,30,26,28,24,24]);
  for (const group of evidenceGroups.values()) {
    const headerRow=groupHeaderRows.get(group.id);
    evidenceSheet.getRange(`A${headerRow}:J${headerRow}`).format={fill:"#FFF2CC",font:{bold:true,color:"#7F6000"},wrapText:true,rowHeight:30};
    const firstSource=group.sources[0];
    if (firstSource) {
      const sourceSheet=String(firstSource.sheetName).replaceAll("'","''");
      const sourceCell=`$${excelColumn(firstSource.column-1)}$${firstSource.row}`;
      const returnCell=evidenceSheet.getRange(`J${headerRow}`);
      returnCell.formulas=[[`=HYPERLINK("#'${sourceSheet}'!${sourceCell}","返回来源表")`]];
      returnCell.format={fill:"#E2F0D9",font:{bold:true,color:"#375623"},horizontalAlignment:"center",verticalAlignment:"center",wrapText:false};
    }
  }
  for (const navigation of evidenceNavigationCells) {
    const targetRow=groupHeaderRows.get(navigation.groupId);
    if (!targetRow) continue;
    const targetSheet=workbook.worksheets.getItem(navigation.sheetName);
    const cell=targetSheet.getRangeByIndexes(navigation.row-1,navigation.column-1,1,1);
    const count=evidenceGroups.get(navigation.groupId)?.keys.length||0;
    cell.formulas=[[`=HYPERLINK("#'证据索引'!$A$${targetRow}","查看 ${count} 条证据")`]];
  }
}

const fieldNotes = data.字段说明 || [
  ["唯一提及数", "支持该归一标签的去重后评论数量；同一条评论多次提到同一母标签，只算1次。"],
  ["细分需求点数量", "该母标签下有多少个不同的细分需求点；总提及次数是所有需求点被提到的总次数，两者口径不同。"],
  ["证据数", "当前标签、ASIN和维度下可追溯的独立证据记录数，不等于提及数；同一评论涉及多个标签时可分别计入对应标签。"],
  ["提及数与证据数", "提及数用于频率统计，证据数用于追溯导航，二者口径不同，不能直接比较是否相等。"],
  ["原始加权提及数", "去重前重复评论的加权数量，用于避免去重导致高频问题被低估。"],
  ["归一标签", "由细标签全局归并形成的母标签，是统计、排行和产品对比使用的统一口径。"],
  ["归一状态", "说明该标签是否已完成全局模型归并，或因归并失败而保留细标签。"],
  ["置信度", "场景/人群：高≥5条、中=3-4条、低=1-2条。痛点/卖点/未满足需求：高≥10条且提及率≥2%，中=3-9条且提及率≥1%，其余为低；整体仅一个ASIN达到高门槛时标注“高（单品高频）”。"],
  ["证据编号", "可在《评论原始数据.xlsx》中检索原评论的短编号；系统内部仍保留完整内容哈希用于去重、断点、缓存和校验。"],
];
const sourceRows = [...(data.来源 || [])];
keywordMissing.forEach(x=>sourceRows.push(["MCP",x.工具||"数据接口","",[x.ASIN,x.关键词].filter(Boolean).join(" / "),"缺失或降级",x.原因||""]));
missingSales.forEach(x=>sourceRows.push(["MCP","销量接口","",x.范围||"未注明范围","缺失",x.原因||""]));
{
  const sheet = workbook.worksheets.add("说明与数据来源");
  sheet.showGridLines = false;

  // 分析范围和口径说明
  const asinCount = new Set(aggregates.map(x=>String(x.asin||"")).filter(Boolean)).size;
  const variantCount = variantOverview.length;
  const scopeRows = [
    ["分析范围说明", "说明"],
    ["分析来源", "市场调研导入 / 人工输入 ASIN"],
    ["分析 ASIN 数量", `${asinCount} 个 ASIN`],
    ["变体数量", `${variantCount} 个子体 ASIN`],
    ["", ""],
    ["口径说明", "说明"],
    ["单ASIN口径", "筛选某个子ASIN，只看这个ASIN的评论数据"],
    ["同型号口径", "筛选某个属性组合（如 16件 J型 12英寸），合并同型号所有ASIN的数据"],
    ["全体口径", "不筛选，看所有ASIN的汇总数据"],
    ["", ""],
    ["指标说明", "说明"],
    ["提及数", "标签出现的频率，同一个评论提到多次算多次"],
    ["证据数", "有多少条独立评论提到这个标签，已去重"],
    ["提及率", "提及数 ÷ 评论总数，反映标签的普遍程度"],
  ];
  sheet.getRange("A1:B15").values = scopeRows;
  sheet.getRange("A1:B1").format = {fill:"#1F4E78", font:{bold:true, color:"#FFFFFF"}};
  sheet.getRange("A6:B6").format = {fill:"#1F4E78", font:{bold:true, color:"#FFFFFF"}};
  sheet.getRange("A11:B11").format = {fill:"#1F4E78", font:{bold:true, color:"#FFFFFF"}};
  sheet.getRange("A:A").columnWidth = 20;
  sheet.getRange("B:B").columnWidth = 60;
  sheet.getRange("A1:B15").format.wrapText = true;

  const addInfoSection = (title,startRow,headers,rows,widths) => {
    const headerRow=startRow+1, dataStartRow=headerRow+1;
    sheet.getRange(`A${startRow}:${excelColumn(headers.length-1)}${startRow}`).merge();
    sheet.getRange(`A${startRow}`).values=[[title]];
    sheet.getRange(`A${startRow}:${excelColumn(headers.length-1)}${startRow}`).format={fill:"#D9EAF7",font:{bold:true,color:"#1F4E78",size:13},rowHeight:26};
    sheet.getRangeByIndexes(headerRow-1,0,1,headers.length).values=[headers];
    if(rows.length) sheet.getRangeByIndexes(dataStartRow-1,0,rows.length,headers.length).values=rows;
    const endRow=Math.max(dataStartRow,dataStartRow+rows.length-1);
    const range=sheet.getRange(`A${headerRow}:${excelColumn(headers.length-1)}${endRow}`);
    sheet.getRange(`A${headerRow}:${excelColumn(headers.length-1)}${headerRow}`).format={fill:"#1F4E78",font:{bold:true,color:"#FFFFFF"},wrapText:true,rowHeight:30};
    styleSheet(sheet,range,widths,endRow-headerRow+1);
    const table=sheet.tables.add(`A${headerRow}:${excelColumn(headers.length-1)}${endRow}`,true,`ReviewData${++tableIndex}`);
    table.style="TableStyleMedium2"; table.showFilterButton=true;
    return endRow+3;
  };
  const sheetPurpose = {
    "分析概览":["顶层总览","整体结论、评论漏斗和核心图表"],
    "场景与人群":["辅助洞察","逐ASIN场景、人群和证据概览，辅助理解使用场景"],
    "MCP关键词数据":["市场数据","关键词流量、排名和来源明细"],
    "ABA关键词排行":["市场数据","按ABA排名查看关键词机会"],
    "ABA趋势数据":["市场数据","关键词逐周ABA趋势"],
    "MCP商品数据":["数据来源","商品标题、价格、评分和评论数"],
    "ASIN销量明细":["市场数据","各ASIN逐月销量和销售额"],
    "ASIN销量分析":["市场数据","按分析范围查看ASIN销量趋势"],
    "人群分析":["辅助洞察","按ASIN和动态属性查看人群标签，辅助了解用户画像"],
    "场景分析":["辅助洞察","按ASIN和动态属性查看场景标签，辅助了解使用场景"],
    "痛点分析":["核心业务表","按ASIN和动态属性查看痛点标签、频次与评论证据"],
    "卖点分析":["核心业务表","按ASIN和动态属性查看卖点标签、频次与评论证据"],
    "未满足需求分析":["核心业务表","按ASIN和动态属性查看未满足需求、频次与评论证据"],
    "16维需求明细":["核心业务表","在五维下继续查看16维、母标签、细标签和评论证据"],
    "证据索引":["底层证据","从结论追溯到原始评论"],
    "型号与样本概览":["数据质量审计","父子ASIN、动态属性来源、归属量和识别质量"],
  };
  const purposeRows = workbook.worksheets.items
    .filter(item=>item.name!=="说明与数据来源")
    .map(item=>{
      const [level,purpose] = sheetPurpose[item.name] || ["明细","对应主题的数据明细"];
      return [item.name,level,purpose];
    });
  // 前15行是我们加的口径说明，原来的内容从第16行开始
  let row=16;
  row=addInfoSection("工作表用途",row,["工作表","展示层级","主要内容"],purposeRows,[30,18,78]);
  row=addInfoSection("运行参数",row,["运行ID","分析模式","时间范围","批次Token上限","每批评论上限","重复评论数","重复组数"],(data.运行参数||[]).map(x=>[x.运行ID,x.分析模式,JSON.stringify(x.时间范围||{}),x.批次Token上限,x.每批评论上限,x.重复评论数,x.重复组数]),[28,16,54,18,18,16,14]);
  row=addInfoSection("字段说明",row,["字段","含义"],fieldNotes,[24,86]);
  addInfoSection("数据来源",row,["来源","接口/文件","获取时间","范围","状态","备注"],sourceRows,[18,30,22,28,16,52]);
}

workbook.recalculate();
if (argv.includes("--qa-render") && variantComparisonRows.length) {
  const shapeIndex=attributeDefinitions.findIndex(item=>item.字段==="形状");
  if(shapeIndex>=0) {
    const selector=overview.getRange(`E${shapeIndex+3}`);
    const original=selector.values[0][0];
    const shapeValues=attributeDefinitions[shapeIndex].可选值;
    const selected=shapeValues.find(value=>String(value).endsWith("型"));
    if(selected) {
      selector.values=[[selected]];
      workbook.recalculate();
      const testRows=variantOverview.map((row,index)=>({row:27+index,asin:row.子ASIN,shape:(variantAttributeMap.get(String(row.子ASIN))||new Map()).get("形状")||""}));
      const matches=testRows.filter(item=>item.shape===selected).slice(0,1);
      const rejects=testRows.filter(item=>item.shape && item.shape!==selected).slice(0,1);
      const eligibleColumn=excelColumn(variantEligibilityColumn+7+attributeDefinitions.length+Object.values(fiveDimensionNames).length);
      const probe=[...matches,...rejects].map(item=>({asin:item.asin,shape:item.shape,selected,eligible:workbook.worksheets.getItem("同型号变体统计").getRange(`${eligibleColumn}${item.row}`).values[0][0]}));
      console.log(JSON.stringify({facetQaProbe:probe}));
      selector.values=[[original]];
      workbook.recalculate();
    }
  }
}
await fs.mkdir(path.dirname(get("output")), { recursive: true });
const file = await SpreadsheetFile.exportXlsx(workbook); await file.save(get("output"));
await fs.mkdir(get("render-dir"), { recursive: true });
// 预览是辅助产物。极端长表或图表可能超过位图库上限，但不能让已经成功生成的 XLSX 任务失败。
try {
const png = await workbook.render({ sheetName: "分析概览", range: "A1:L85", scale: 0.85, format: "png" });
await fs.writeFile(path.join(get("render-dir"), "分析概览.png"), new Uint8Array(await png.arrayBuffer()));
if (aggregates.length) {
  for (const sheetName of Object.values(fiveDimensionSheets)) {
    if (!workbook.worksheets.items.some(sheet=>sheet.name===sheetName)) continue;
    const viewPng = await workbook.render({ sheetName, range: "A1:Z20", scale: 0.8, format: "png" });
    await fs.writeFile(path.join(get("render-dir"), `${sheetName}.png`), new Uint8Array(await viewPng.arrayBuffer()));
  }
  if (workbook.worksheets.items.some(sheet=>sheet.name==="16维需求明细")) {
    const dimensionPng = await workbook.render({ sheetName: "16维需求明细", range: "A1:Z20", scale: 0.8, format: "png" });
    await fs.writeFile(path.join(get("render-dir"), "16维需求明细.png"), new Uint8Array(await dimensionPng.arrayBuffer()));
  }
}
if (workbook.worksheets.items.some(sheet=>sheet.name==="同型号变体统计")) {
  const comparePng = await workbook.render({ sheetName: "同型号变体统计", range: "A1:X23", scale: 0.75, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "同型号变体统计.png"), new Uint8Array(await comparePng.arrayBuffer()));
}
if (argv.includes("--qa-render") && workbook.worksheets.items.some(sheet=>sheet.name==="同型号变体统计")) {
  const start=excelColumn(variantEligibilityColumn+3),end=excelColumn(variantEligibilityColumn+18);
  const qaPng=await workbook.render({sheetName:"同型号变体统计",range:`${start}1:${end}45`,scale:1,format:"png"});
  await fs.writeFile(path.join(get("render-dir"),"同型号变体统计-筛选汇总.png"),new Uint8Array(await qaPng.arrayBuffer()));
}
if (abaTrendRows.length) {
  const abaTrendPng = await workbook.render({ sheetName: "ABA趋势数据", range: "A1:R23", scale: 0.8, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "ABA趋势数据.png"), new Uint8Array(await abaTrendPng.arrayBuffer()));
}
if (salesAsins.length) {
  const salesPng = await workbook.render({ sheetName: "ASIN销量分析", range: "A1:R40", scale: 0.85, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "ASIN销量分析.png"), new Uint8Array(await salesPng.arrayBuffer()));
}
if (categorySales.length) {
  const marketSalesPng = await workbook.render({ sheetName: "市场销量趋势", range: "A1:P25", scale: 0.85, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "市场销量趋势.png"), new Uint8Array(await marketSalesPng.arrayBuffer()));
}
if (variantOverview.length) {
  const variantPng = await workbook.render({ sheetName: "型号与样本概览", range: "A1:Y20", scale: 0.8, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "型号与样本概览.png"), new Uint8Array(await variantPng.arrayBuffer()));
}
if (false) {
  // 证据量大时 autoCrop=all 会生成超长位图，影响报告任务完成；预览只截取首屏，完整数据仍保留在 XLSX。
//   const overallScenePng = await workbook.render({ sheetName: "整体总结-场景人群", range: "A1:Q40", scale: 0.75, format: "png" });
//   await fs.writeFile(path.join(get("render-dir"), "整体总结-场景人群.png"), new Uint8Array(await overallScenePng.arrayBuffer()));
}
} catch (error) {
  console.warn(JSON.stringify({previewWarning:String(error?.message || error)}));
}
const inspectEnabled = String(process.env.REVIEW_INTELLIGENCE_WORKBOOK_INSPECT || "").trim() === "1";
const inspectNote = {ndjson:"（已关闭工作簿自检导出，节省磁盘；需要时设 REVIEW_INTELLIGENCE_WORKBOOK_INSPECT=1）"};
const check = inspectEnabled ? await workbook.inspect({ kind: "table", range: "分析概览!A1:L15", include: "values,formulas", tableMaxRows: 16, tableMaxCols: 12, maxChars: 5000 }) : inspectNote;
const salesCheck = !inspectEnabled
  ? inspectNote
  : (salesAsins.length
    ? await workbook.inspect({ kind: "table", range: `ASIN销量分析!A1:${excelColumn(matrixHeaders.length-1)}${matrixRows+1}`, include: "values,formulas", tableMaxRows: 8, tableMaxCols: 30, maxChars: 6000 })
    : {ndjson:"未生成ASIN销量分析：没有可用销量数据"});
const errors = inspectEnabled ? await workbook.inspect({ kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A", options: { useRegex: true, maxResults: 100 }, summary: "公式错误扫描" }) : inspectNote;
console.log(JSON.stringify({check:check.ndjson,salesCheck:salesCheck.ndjson,errors:errors.ndjson,sheets:workbook.worksheets.items.map(x=>x.name)},null,2));
