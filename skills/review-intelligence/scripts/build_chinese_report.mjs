import fs from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";

const argv = process.argv.slice(2);
const get = (name) => argv[argv.indexOf(`--${name}`) + 1];
const modules = get("node-modules");
if (!modules) throw new Error("--node-modules is required");
const require = createRequire(path.join(modules, "package.json"));
const { SpreadsheetFile, Workbook } = require("@oai/artifact-tool");
const data = JSON.parse(await fs.readFile(get("input"), "utf8"));
const confidenceForInsight = (type, count, rate) => {
  const mentions = Number(count || 0), share = Number(rate || 0);
  if (["scenario", "persona"].includes(String(type || ""))) {
    return mentions >= 5 ? "高" : mentions >= 3 ? "中（待确认）" : "低（风险提示）";
  }
  return mentions >= 10 && share >= 0.02 ? "高" : mentions >= 3 && share >= 0.01 ? "中（待确认）" : "低（风险提示）";
};
const aggregates = (data.aggregates || []).map(item => ({...item, confidence: confidenceForInsight(item.type, item.mention_count, item.mention_rate)}));
const evidenceId = row => String(row?.display_evidence_id || row?.stable_evidence_id || "");
const evidenceCanonical = row => String(row?.canonical_en || row?.canonical_zh || "");
const evidenceRows = [...(data.evidence || [])].sort((a,b)=>(
  String(a.type || a.type_zh || "").localeCompare(String(b.type || b.type_zh || "")) ||
  evidenceCanonical(a).localeCompare(evidenceCanonical(b)) ||
  String(a.asin || "").localeCompare(String(b.asin || "")) ||
  evidenceId(a).localeCompare(evidenceId(b))
));
const comparisonRows = data.comparison || [];
const variantCatalog = data.子体分类概览 || [];
const normalizeFacetValue = value => {
  let text=String(value||"").trim().replace(/\s+/g," ");
  text=text
    .replace(/(\d+(?:\s*\/\s*\d+)?(?:\.\d+)?)\s*(?:inches?|in\.?|英寸|寸)\b/gi,(_,n)=>`${n.replace(/\s+/g,"")}英寸`)
    .replace(/(\d+(?:\.\d+)?)\s*(?:centimeters?|cm|厘米)\b/gi,"$1厘米")
    .replace(/(\d+(?:\.\d+)?)\s*(?:millimeters?|mm|毫米)\b/gi,"$1毫米")
    .replace(/(\d+)\s*(?:count|packs?|pcs?|pieces?|ct|件)\b/gi,"$1件");
  return text;
};
const canonicalFacet = (rawField,rawValue) => {
  const field=String(rawField||"").trim(), value=normalizeFacetValue(rawValue);
  if(["x","by","×"].includes(String(value).trim().toLowerCase())) return {字段:"",值:""};
  const lowered=field.toLowerCase();
  const numberedSize=field.match(/^尺寸(?:\([^)]*\))?(\d+)$/i);
  if(numberedSize) return {字段:/(?:ml|毫升|\d\s*l|升)\b/i.test(String(rawValue))?"容量":`尺寸${numberedSize[1]}`,值:value};
  const aliases=[
    [/colour|color|颜色/,"颜色"],[/shape|形状/,"形状"],[/style|款式/,"款式"],[/pattern|图案/,"图案"],
    [/length|长度/,"长度"],[/width|宽度/,"宽度"],[/height|高度/,"高度"],[/diameter|直径/,"直径"],
    [/material|材质/,"材质"],[/capacity|volume|容量/,"容量"],[/model|型号/,"型号"],
    [/compatib|适配/,"适配对象"],[/pack|count|quantity|数量/,"包装数量"],[/flavou?r|口味/,"口味"],[/scent|香型/,"香型"],
  ];
  let name=aliases.find(([pattern])=>pattern.test(lowered))?.[1] || (/size|dimension|尺寸|规格/.test(lowered)?"尺寸":field.replace(/[·._ -]*(?:选项|option)\d*$/i,"")||"其他属性");
  const normalized=String(value).toLowerCase();
  if(["颜色","尺寸","款式"].includes(name) && ((/^[a-z]$/i.test(String(value)) && !/^[sml]$/i.test(String(value))) || /shape|形/.test(normalized))) {
    const shape=String(value).replace(/shape|形/ig,"").trim();
    return {字段:"形状",值:shape.length===1?`${shape.toUpperCase()}型`:shape};
  }
  return {字段:name,值:value};
};
const normalizeVariantAttributes = attributes => {
  const result=[], seen=new Set(), fieldCounts=new Map();
  for(const item of attributes||[]) {
    if(!item?.字段 || !item?.值) continue;
    const normalized=canonicalFacet(item.字段,item.值);
    if(!normalized.字段 || !normalized.值) continue;
    const dedupe=`${normalized.字段}\u0000${normalized.值}`;
    if(seen.has(dedupe)) continue;
    seen.add(dedupe);
    const previous=result.find(row=>row.字段===normalized.字段 && row.值!==normalized.值);
    if(previous) {
      const count=(fieldCounts.get(normalized.字段)||1)+1; fieldCounts.set(normalized.字段,count);
      normalized.字段=`${normalized.字段}${count}`;
    } else fieldCounts.set(normalized.字段,1);
    result.push({...item,...normalized});
  }
  return result;
};
const variantOverview = variantCatalog.filter(x=>x.子ASIN && x.子ASIN!=="未归属").map(row=>({...row,动态筛选属性:normalizeVariantAttributes(row.动态筛选属性)}));
const dimensionSummary = data.dimension_summary || [];
const alexQa = Array.isArray(data.Alex问答) ? data.Alex问答 : [];
const alexInsights = Array.isArray(data.Alex需求洞察) ? data.Alex需求洞察 : [];
const workbook = Workbook.create();
let tableIndex = 0;
const reservedSheets = new Map();
const displayStatus = value => ({review_model_fine_label:"评论模型细标签",model_global_consolidation:"全局模型归并",global_consolidation_failed:"归并失败，保留细标签",auto_generated_unregistered:"模型标签缺失"}[value] || value || "模型标签缺失");
const displayLabel = value => value?.canonical_zh || value?.canonical_en || "未命名标签";
const parentLabelKey = row => `${row?.type || ""}|${String(row?.canonical_en || "").trim().toLowerCase() || `zh:${String(row?.canonical_zh || "").trim().toLowerCase()}`}`;
const preferredChineseLabel = votes => [...votes].sort((a,b)=>b[1]-a[1] || String(a[0]).localeCompare(String(b[0]),"zh-CN"))[0]?.[0] || "";
const fineSummary = value => {
  const labels = value?.fine_labels || [];
  const shown = labels.slice().sort((a,b)=>(b.mention_count||0)-(a.mention_count||0)).slice(0,8).map(x=>`${x.fine_label_zh}（${x.mention_count}）`);
  return `${shown.join("、")}${labels.length > 8 ? `，等${labels.length}项` : ""}`;
};
const evidenceKeys = value => [...new Set((value?.evidence_review_keys || []).filter(Boolean).map(String))];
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
  sheet.getRangeByIndexes(0, 0, 1, headers.length).format = { fill: "#1F4E78", font: { bold: true, color: "#FFFFFF" }, wrapText: true, rowHeight: 30 };
  styleSheet(sheet, range, widths, end);
  const table = sheet.tables.add(`A1:${excelColumn(headers.length - 1)}${end}`, true, `ReviewData${++tableIndex}`);
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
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
      sheet.getRange(`${topLabelLetter}${row}`).formulas = [[`=IFERROR(INDEX(SORTBY(${uniqueVisibleLabels},${totals},-1),${rank}),"")`]];
      sheet.getRange(`${topValueLetter}${row}`).formulas = [[`=IF(${topLabelLetter}${row}="","",SUMIFS(${values},${labels},${topLabelLetter}${row},${visible},1))`]];
    } else {
      sheet.getRange(`${topLabelLetter}${row}`).formulas = [[`=IFERROR(INDEX(SORTBY(FILTER(${labels},${visible}=1),FILTER(${sortValues},${visible}=1),-1),${rank}),"")`]];
      sheet.getRange(`${topValueLetter}${row}`).formulas = [[`=IFERROR(INDEX(SORTBY(FILTER(${values},${visible}=1),FILTER(${sortValues},${visible}=1),-1),${rank}),"")`]];
    }
  }
  sheet.getRange(`${visibleLetter}${helperStartRow}:${topValueLetter}${helperStartRow+8}`).format.wrapText = true;
  sheet.getRange(`${topLabelLetter}${helperStartRow}:${topValueLetter}${helperStartRow}`).format = {fill:"#D9EAF7",font:{bold:true},wrapText:true};
  sheet.getRange(`${topLabelLetter}${helperStartRow}:${topLabelLetter}${helperStartRow+8}`).format.columnWidth = 30;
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
      item.可选值.add(String(attribute.值)); item.父体.add(String(variant.父体ASIN||"")); item.覆盖子体数 += 1;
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
  .filter(x=>x.用于筛选 && Array.isArray(x.可选值) && x.可选值.length>1)
  .map(item=>({...item,可选值:[...new Set(item.可选值.map(normalizeFacetValue))].sort(naturalFacetSort)}))
  .sort((a,b)=>Number(b.覆盖率||0)-Number(a.覆盖率||0) || Number(b.覆盖父体数||0)-Number(a.覆盖父体数||0) || Number(b.可选值?.length||0)-Number(a.可选值?.length||0) || String(a.字段).localeCompare(String(b.字段)))
  .slice(0,5);
const selectorCells = new Map(attributeDefinitions.map((item,index)=>[String(item.字段),`$E$${3+index}`]));
const selectorEligibilityFormula = (attrStartColumn, row) => {
  if (!attributeDefinitions.length) return '=IF(TRUE,"命中","未命中")';
  return `=IF(AND(${attributeDefinitions.map((item,index)=>`OR('分析概览'!${selectorCells.get(String(item.字段))}="全部",$${excelColumn(attrStartColumn+index)}${row}='分析概览'!${selectorCells.get(String(item.字段))})`).join(",")}),"命中","未命中")`;
};
const fiveDimensionNames = {pain_point:"痛点",selling_point:"卖点",unmet_need:"未满足需求",scenario:"场景",persona:"人群"};
const fixedSecondaryDimensions = [
  ["P01","购买角色"],["P02","实际使用者"],["P03","专业程度"],
  ["S01","使用对象"],["S02","使用地点"],["S03","使用任务"],
  ["N01","质量失效"],["N02","安装或操作困难"],["N03","规格或适配不符"],
  ["V01","性能效果"],["V02","易用性"],["V03","性价比"],
  ["U01","功能改进"],["U02","规格扩展"],["U03","配件或套装完善"],
];
const variantComparisonEntries = aggregates
  .filter(x=>variantByAsin.has(String(x.asin)) && fiveDimensionNames[x.type])
  .map(x=>{
    const variant = variantByAsin.get(String(x.asin));
    const attrs = variantAttributeMap.get(String(variant?.子ASIN || "")) || new Map();
    const role = String(variant?.父体ASIN || "") === String(data.产品ASIN || "") ? "产品" : "竞品";
    return {item:x,row:[
      role, variant?.父体ASIN || "", variant?.子ASIN || x.asin,
      ...attributeDefinitions.map(item=>attrs.get(String(item.字段))||""),
      fiveDimensionNames[x.type], x.dimension_code || "", x.dimension_name || "", displayLabel(x), x.mention_count || 0, x.mention_rate ?? null,
      x.confidence || "", variant?.商品标题 || "",
    ]};
  })
  .sort((a,b)=>String(a.row[0]).localeCompare(String(b.row[0])) || String(a.row[2]).localeCompare(String(b.row[2])) || String(a.row[3+attributeDefinitions.length]).localeCompare(String(b.row[3+attributeDefinitions.length])) || Number(b.row[7+attributeDefinitions.length])-Number(a.row[7+attributeDefinitions.length]));
const variantComparisonRows = variantComparisonEntries.map(entry=>entry.row);
const variantComparisonItems = variantComparisonEntries.map(entry=>entry.item);
const variantEvidenceCount = variantComparisonItems.some(item=>evidenceKeys(item).length) ? 1 : 0;
const variantTypeColumn = 3 + attributeDefinitions.length;
const variantLabelColumn = variantTypeColumn + 3;
const variantMentionColumn = variantTypeColumn + 4;
const variantRateColumn = variantTypeColumn + 5;
const variantTitleColumn = variantTypeColumn + 7;
const variantEligibilityColumn = variantTitleColumn + 1 + variantEvidenceCount;
const variantEligibilityLetter = excelColumn(variantEligibilityColumn);
const variantParentKeyColumn = variantEligibilityColumn + 1;
const variantParentKeyLetter = excelColumn(variantParentKeyColumn);
if (variantComparisonRows.length) reservedSheets.set("产品竞品对比", workbook.worksheets.add("产品竞品对比"));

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
    sheet.getRange(`${candidateValue}${row}`).formulas = [[`=SUMIFS('产品竞品对比'!$${excelColumn(variantMentionColumn)}$2:$${excelColumn(variantMentionColumn)}$${compareEnd},'产品竞品对比'!$${variantParentKeyLetter}$2:$${variantParentKeyLetter}$${compareEnd},${candidateKey}${row},'产品竞品对比'!$${variantEligibilityLetter}$2:$${variantEligibilityLetter}$${compareEnd},"命中")`]];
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
    return [String(row.父体ASIN||"")===String(data.产品ASIN||"")?"产品":"竞品",row.父体ASIN || "", row.子ASIN || "", Number(reviewTotalByAsin.get(String(row.子ASIN || "")) || 0), ...attributeDefinitions.map(item=>attrs.get(String(item.字段))||"")];
  }).filter(row=>row[0]);
  // Reserve two blank gutter columns after the label-detail table. The chart
  // and child summary stay near the first row regardless of label row count.
  const paneStart=variantEligibilityColumn+3;
  const sectionRow=1;
  const controlLabel=excelColumn(paneStart), controlValue=excelColumn(paneStart+1);
  const summaryLabel=excelColumn(paneStart+3),summaryReviews=excelColumn(paneStart+4),summaryMentions=excelColumn(paneStart+5),summaryRate=excelColumn(paneStart+6);
  sheet.getRange(`${controlLabel}${sectionRow}:${summaryRate}${sectionRow}`).merge();
  sheet.getRange(`${controlLabel}${sectionRow}`).values=[["当前属性组合下的产品与竞品对比"]];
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
  sheet.getRange(`${summaryLabel}${sectionRow+1}:${summaryRate}${sectionRow+parents.length+1}`).values = [["产品/竞品父体","分析评论数","维度提及数","每百条评论提及数"], ...parents.map(parent=>[`${roleByParent.get(parent)||""}｜${parent}`,null,null,null])];
  const sampleStartRow=26;
  const sampleAttrStart=paneStart+4;
  const sampleDimensionStart=sampleAttrStart+attributeDefinitions.length;
  const sampleEligibleColumn=sampleDimensionStart+Object.values(fiveDimensionNames).length;
  if (sampleRows.length) {
    sheet.getRangeByIndexes(sampleStartRow-2,paneStart,1,1).values=[["命中子ASIN五维汇总（提及数）"]];
    sheet.getRangeByIndexes(sampleStartRow-1,paneStart,sampleRows.length+1,10+attributeDefinitions.length).values = [
      ["角色","父体ASIN","子ASIN","分析评论数",...attributeDefinitions.map(x=>x.字段),...Object.values(fiveDimensionNames),"当前筛选"],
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
  chart.setPosition(`${excelColumn(paneStart+8)}2`,`${excelColumn(paneStart+15)}20`); chart.title="所选属性组合：产品/竞品维度提及强度（每100条评论）"; chart.hasLegend=false;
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
const painRows = combineOverall(aggregates.filter(x=>x.type==="pain_point"), analyzedCount).sort((a,b)=>(b.mention_count||0)-(a.mention_count||0));
const dashboardScenes = combineOverall(sceneRows, analyzedCount).sort((a,b)=>(b.mention_count||0)-(a.mention_count||0));
const dashboardDiffs = comparisonRows.filter(x=>x.comparison_eligible===true).sort((a,b)=>(b.comparison_score||0)-(a.comparison_score||0));
if (variantComparisonRows.length) {
  const controlRows = attributeDefinitions.length
    ? attributeDefinitions.map(item=>[item.字段,"全部"])
    : [["属性组合筛选","全部"],["筛选状态","MCP未返回可跨父体比较的结构化属性"]];
  controlRows.push(["筛选范围","顶层五维与中层竞品对比"],["说明","多个条件按交集筛选；属性来自本次MCP响应"]);
  overview.getRangeByIndexes(2,3,controlRows.length,2).values = controlRows;
  overview.getRangeByIndexes(2,3,controlRows.length,1).format = {fill:"#D9EAF7",font:{bold:true}};
  overview.getRangeByIndexes(2,3,controlRows.length,1).format.columnWidth = 24; overview.getRangeByIndexes(2,4,controlRows.length,1).format.columnWidth = 42;
  attributeDefinitions.forEach((item,index)=>{
    const helperColumn=60+index;
    const values=["全部",...item.可选值];
    overview.getRangeByIndexes(0,helperColumn,values.length+1,1).values=[[`${item.字段}选项`],...values.map(value=>[value])];
    overview.getRange(`E${3+index}`).dataValidation={rule:{type:"list",formula1:`='分析概览'!$${excelColumn(helperColumn)}$2:$${excelColumn(helperColumn)}$${values.length+1}`}};
  });
  addGlobalModelChart(overview,{typeName:"痛点",title:"筛选组合：高频痛点 TOP 5",helperColumn:26,chartStart:"A17",chartEnd:"F31"});
  addGlobalModelChart(overview,{typeName:"卖点",title:"筛选组合：核心卖点 TOP 5",helperColumn:32,chartStart:"G17",chartEnd:"L31"});
  addGlobalModelChart(overview,{typeName:"未满足需求",title:"筛选组合：未满足需求 TOP 5",helperColumn:38,chartStart:"A33",chartEnd:"F47"});
  addGlobalModelChart(overview,{typeName:"场景",title:"筛选组合：核心场景 TOP 5",helperColumn:44,chartStart:"G33",chartEnd:"L47"});
  addGlobalModelChart(overview,{typeName:"人群",title:"筛选组合：核心人群 TOP 5",helperColumn:50,chartStart:"A49",chartEnd:"F63"});
} else {
  addBarChart(overview, painRows, {title:"高频痛点 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:26,chartStart:"A17",chartEnd:"F32"});
  addBarChart(overview, dashboardScenes, {title:"核心场景 TOP 8",label:displayLabel,value:x=>x.mention_count,helperColumn:29,chartStart:"G17",chartEnd:"L32"});
  addBarChart(overview, dashboardDiffs, {title:"产品/竞品可信差异 TOP 8",label:x=>`${x.type_zh||""}｜${displayLabel(x)}`,value:x=>x.difference,helperColumn:32,chartStart:"A34",chartEnd:"L50",percent:true});
}
if (dimensionSummary.length) {
  const dimensionByCode = new Map(dimensionSummary.map(row=>[row.dimension_code,row]));
  const completeDimensionSummary = fixedSecondaryDimensions.map(([dimension_code,dimension_name])=>({
    dimension_code, dimension_name,
    unique_review_count:Number(dimensionByCode.get(dimension_code)?.unique_review_count || 0),
  }));
  addBarChart(overview, completeDimensionSummary, {
    title:"15项二级分类覆盖评论数", label:x=>`${x.dimension_code} ${x.dimension_name}`,
    value:x=>x.unique_review_count, helperColumn:56, limit:15,
    chartStart:variantComparisonRows.length?"A65":"A52", chartEnd:variantComparisonRows.length?"L85":"L72",
  });
}
if (sceneRows.length && !variantOverview.length) {
  const sceneSheet = writeTable("场景与人群", ["ASIN","场景英文","场景中文","视觉关键词","人群","人群画像（评论场景依据）","提及频次","提及率","核心搜索词","ABA排名","置信度","证据数量"], sceneRows.map(x=>{ const keyword=keywordForInsight(x); return [x.asin,x.canonical_en,x.canonical_zh,x.visual_keywords||"",x.audience||"",x.profile_evidence||"",x.mention_count,x.mention_rate,keyword?.核心搜索词||"",keyword?.ABA排名??null,x.confidence,x.mention_count]; }), [18,34,26,28,28,52,14,14,24,14,18,14]);
  sceneSheet.getRange(`H2:H${sceneRows.length+1}`).format.numberFormat = "0.0%";
  addFilterAwareBarChart(sceneSheet, {rowCount:sceneRows.length,title:"筛选后使用场景 TOP 8",labelColumn:2,valueColumn:6,helperColumn:12,chartStart:"Q2",chartEnd:"X18"});
}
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
  const {sheet:statsSheet,evidenceCount} = writeEvidenceTable("标签统计", ["ASIN","标签类型","15维编码","15维分类","母标签英文","母标签中文","主要细标签表达（提及数）","提及频次","提及率","评论总数","置信度","归一状态"], aggregates.map(x=>[x.asin,x.type_zh,x.dimension_code||"",x.dimension_name||"",x.canonical_en,x.canonical_zh,fineSummary(x),x.mention_count,x.mention_rate,x.review_total,x.confidence,displayStatus(x.normalization_status)]), [18,16,14,22,28,24,42,14,14,14,18,18], aggregates);
  statsSheet.getRange(`I2:I${aggregates.length+1}`).format.numberFormat = "0.0%";
  const helperColumn = 12 + evidenceCount;
  addFilterAwareBarChart(statsSheet, {rowCount:aggregates.length,title:"筛选后高频标签 TOP 8（母标签聚合）",labelColumn:5,valueColumn:7,helperColumn,chartStart:`${excelColumn(helperColumn+4)}2`,chartEnd:`${excelColumn(helperColumn+11)}18`,aggregateDuplicateLabels:true});
}
if (variantComparisonRows.length) {
  const {sheet:compareSheet} = writeEvidenceTable(
    "产品竞品对比",
    ["角色","父体ASIN","子ASIN",...attributeDefinitions.map(x=>x.字段),"五维类型","15维编码","15维分类","归一标签","唯一提及数","提及率","置信度","商品标题"],
    variantComparisonRows,
    [12,18,18,...attributeDefinitions.map(()=>16),16,14,22,28,16,14,18,54], variantComparisonItems,
  );
  compareSheet.getRange(`${excelColumn(variantRateColumn)}2:${excelColumn(variantRateColumn)}${variantComparisonRows.length+1}`).format.numberFormat = "0.0%";
  compareSheet.getRange(`${excelColumn(variantTitleColumn)}2:${excelColumn(variantTitleColumn)}${variantComparisonRows.length+1}`).format.wrapText = false;
  compareSheet.getRange(`${excelColumn(variantLabelColumn)}2:${excelColumn(variantLabelColumn)}${variantComparisonRows.length+1}`).format.wrapText = true;
  compareSheet.getRange(`A2:${excelColumn(variantEligibilityColumn)}${variantComparisonRows.length+1}`).format.rowHeight = 34;
  compareSheet.getRange(`${variantEligibilityLetter}1`).values = [["当前筛选"]];
  compareSheet.getRange(`${variantEligibilityLetter}1`).format = {fill:"#D9EAF7",font:{bold:true},wrapText:true};
  compareSheet.getRange(`${variantEligibilityLetter}1`).format.columnWidth = 12;
  compareSheet.getRange(`${variantParentKeyLetter}2:${variantParentKeyLetter}${variantComparisonRows.length+1}`).values = variantComparisonItems.map(item=>[parentLabelKey(item)]);
  compareSheet.getRange(`${variantParentKeyLetter}1:${variantParentKeyLetter}${variantComparisonRows.length+1}`).format.font = {color:"#FFFFFF"};
  compareSheet.getRange(`${variantParentKeyLetter}1`).format.columnWidth = 2;
  addVariantComparisonChart(compareSheet, variantComparisonRows.length);
} else if (comparisonRows.length) {
  const compareSheet = writeTable("产品竞品对比", ["标签类型","15维编码","15维分类","归一标签英文","归一标签中文","产品提及率","竞品评论池提及率","差异","方向","产品提及评论数","产品分析评论数","竞品提及评论数","竞品分析评论数","可信差异排序分","排行状态"], comparisonRows.map(x=>[x.type_zh,x.dimension_code||"",x.dimension_name||"",x.canonical_en,x.canonical_zh,x.product_rate,x.competitor_average_rate,x.difference,x.direction,x.product_mentions||0,x.product_review_total||0,x.competitor_mentions||0,x.competitor_review_total||0,x.comparison_score||0,x.comparison_eligible?"可排行":"仅供参考"]), [16,14,22,30,24,18,20,16,18,18,18,18,18,18,16]);
  compareSheet.getRange(`F2:H${comparisonRows.length+1}`).format.numberFormat = "0.0%";
  compareSheet.getRange(`N2:N${comparisonRows.length+1}`).format.numberFormat = "0.0%";
  addFilterAwareBarChart(compareSheet, {rowCount:comparisonRows.length,title:"筛选后可信差异 TOP 8",labelColumn:4,valueColumn:7,sortColumn:13,eligibilityColumn:14,helperColumn:16,chartStart:"U2",chartEnd:"AB18",percent:true});
}
for (const asin of [...new Set(aggregates.map(x=>x.asin))].sort()) {
  const rows = aggregates.filter(x=>x.asin===asin);
  const {sheet,evidenceCount} = writeEvidenceTable(`ASIN分析-${asin}`, ["标签类型","15维编码","15维分类","标签英文","标签中文","唯一提及数","原始加权提及数","提及率","评论总数","置信度"], rows.map(x=>[x.type_zh,x.dimension_code||"",x.dimension_name||"",x.canonical_en,x.canonical_zh,x.mention_count,x.original_mention_count||x.mention_count,x.mention_rate,x.review_total,x.confidence]), [16,14,22,28,24,16,18,14,14,18], rows);
  if (rows.length) sheet.getRange(`H2:H${rows.length+1}`).format.numberFormat = "0.0%";
  const helperColumn = 10 + evidenceCount;
  addFilterAwareBarChart(sheet, {rowCount:rows.length,title:`${asin} 筛选后高频标签 TOP 8`,labelColumn:4,valueColumn:5,helperColumn,chartStart:`${excelColumn(helperColumn+4)}2`,chartEnd:`${excelColumn(helperColumn+11)}18`});
}
const kano = type => ({pain_point:"基本型（M）",selling_point:"期望型（P）",unmet_need:"兴奋型（A）",scenario:"场景需求",persona:"人群线索"}[type]||"待判断");
if (variantOverview.length && aggregates.length) {
  const overallFiveRows = combineOverall(aggregates.filter(x=>fiveDimensionNames[x.type]), analyzedCount)
    .sort((a,b)=>String(a.type_zh||"").localeCompare(String(b.type_zh||"")) || Number(b.mention_count||0)-Number(a.mention_count||0));
  const {sheet} = writeEvidenceTable(
    "整体五维明细",
    ["五维类型","15维编码","15维分类","母标签英文","母标签中文","主要细标签表达（提及数）","唯一提及数","原始加权提及数","提及率","涉及ASIN","视觉关键词","人群/画像依据","置信度"],
    overallFiveRows.map(x=>[x.type_zh,x.dimension_code||"",x.dimension_name||"",x.canonical_en,x.canonical_zh,fineSummary(x),x.mention_count,x.original_mention_count||x.mention_count,x.mention_rate,x.asin,x.visual_keywords||"",x.profile_evidence||x.audience||"",x.confidence]),
    [16,14,22,30,26,44,16,18,14,26,30,52,18], overallFiveRows,
  );
  sheet.getRange(`I2:I${overallFiveRows.length+1}`).format.numberFormat="0.0%";
}
const needRows = combineOverall(aggregates.filter(x=>["pain_point","selling_point","unmet_need"].includes(x.type)), analyzedCount).sort((a,b)=>(b.mention_count||0)-(a.mention_count||0));
if (needRows.length && !variantOverview.length) {
  const {sheet:needsSheet,evidenceCount} = writeEvidenceTable("整体总结-需求卖点", ["需求类别","KANO建议","标签英文","标签中文","唯一提及数","原始加权提及数","提及率","涉及ASIN","置信度","业务说明"], needRows.map(x=>[x.type_zh,kano(x.type),x.canonical_en,x.canonical_zh,x.mention_count,x.original_mention_count||x.mention_count,x.mention_rate,x.asin,x.confidence,"统计层生成；FABE的产品属性与效果证据需结合真实产品参数验证"]), [16,18,28,24,16,18,14,18,18,58], needRows);
  needsSheet.getRange(`G2:G${needRows.length+1}`).format.numberFormat = "0.0%";
  const helperColumn = 10 + evidenceCount;
  addFilterAwareBarChart(needsSheet, {rowCount:needRows.length,title:"筛选后需求与卖点 TOP 8",labelColumn:3,valueColumn:4,helperColumn,chartStart:`${excelColumn(helperColumn+4)}2`,chartEnd:`${excelColumn(helperColumn+11)}18`});
}
const sceneSummary = combineOverall(aggregates.filter(x=>x.type==="scenario"), analyzedCount).sort((a,b)=>(b.mention_count||0)-(a.mention_count||0));
const personaSummary = combineOverall(aggregates.filter(x=>x.type==="persona"), analyzedCount).sort((a,b)=>(b.mention_count||0)-(a.mention_count||0));
if ((sceneSummary.length || personaSummary.length) && !variantOverview.length) {
  const sheet = workbook.worksheets.add("整体总结-场景人群");
  sheet.showGridLines = false;
  const addSection = (title, titleRow, headers, rows, widths, items) => {
    const keysByRow = items.map(evidenceKeys);
    const evidenceCount = keysByRow.some(keys=>keys.length) ? 1 : 0;
    const finalHeaders = [...headers, ...(evidenceCount ? ["证据导航"] : [])];
    const finalRows = rows.map((row,index)=>[...row, ...(evidenceCount ? [keysByRow[index].length ? `查看全部 ${keysByRow[index].length} 条证据` : ""] : [])]);
    const finalWidths = [...widths, ...(evidenceCount ? [24] : [])];
    const headerRow = titleRow + 1;
    const dataStartRow = headerRow + 1;
    sheet.getRange(`A${titleRow}:${excelColumn(finalHeaders.length-1)}${titleRow}`).merge();
    sheet.getRange(`A${titleRow}`).values = [[title]];
    sheet.getRange(`A${titleRow}:${excelColumn(finalHeaders.length-1)}${titleRow}`).format = {fill:"#D9EAF7",font:{bold:true,color:"#1F4E78",size:13},rowHeight:26};
    sheet.getRangeByIndexes(headerRow-1,0,1,finalHeaders.length).values = [finalHeaders];
    if (finalRows.length) sheet.getRangeByIndexes(dataStartRow-1,0,finalRows.length,finalHeaders.length).values = finalRows;
    const endRow = Math.max(dataStartRow, dataStartRow + finalRows.length - 1);
    const range = sheet.getRange(`A${headerRow}:${excelColumn(finalHeaders.length-1)}${endRow}`);
    sheet.getRange(`A${headerRow}:${excelColumn(finalHeaders.length-1)}${headerRow}`).format = {fill:"#1F4E78",font:{bold:true,color:"#FFFFFF"},wrapText:true,rowHeight:30};
    styleSheet(sheet, range, finalWidths, endRow-headerRow+1);
    const table = sheet.tables.add(`A${headerRow}:${excelColumn(finalHeaders.length-1)}${endRow}`, true, `ReviewData${++tableIndex}`);
    table.style = "TableStyleMedium2";
    table.showFilterButton = true;
    keysByRow.forEach((keys,rowIndex)=>{
      if (keys.length) {
        const source={sheetName:"整体总结-场景人群",row:dataStartRow+rowIndex,column:headers.length+1};
        const groupId=registerEvidenceGroup(items[rowIndex],keys,source);
        const cell=sheet.getRangeByIndexes(dataStartRow-1+rowIndex,headers.length,1,1);
        cell.values=[[`查看 ${keys.length} 条证据`]];
        cell.format={fill:"#EAF3F8",font:{bold:true,color:"#0563C1"},horizontalAlignment:"center",verticalAlignment:"center",wrapText:false};
        evidenceNavigationCells.push({groupId,...source});
      }
    });
    return {headerRow,dataStartRow,endRow,evidenceCount,totalColumns:finalHeaders.length};
  };

  let nextRow = 1;
  if (sceneSummary.length) {
    const headers = ["场景英文","场景中文","视觉关键词","人群受众","人群画像（评论场景依据）","唯一提及数","原始加权提及数","核心搜索词","ABA排名","涉及ASIN","置信度"];
    const rows = sceneSummary.map(x=>{ const keyword=keywordForInsight(x); return [x.canonical_en,x.canonical_zh,x.visual_keywords||"",x.audience||"",x.profile_evidence||"",x.mention_count,x.original_mention_count||x.mention_count,keyword?.核心搜索词||"",keyword?.ABA排名??null,x.asin,x.confidence]; });
    const section = addSection("核心场景", nextRow, headers, rows, [32,26,28,28,52,16,18,24,14,18,18], sceneSummary);
    addFilterAwareBarChart(sheet, {rowCount:rows.length,title:"筛选后核心场景 TOP 8",labelColumn:1,valueColumn:5,helperColumn:section.totalColumns,chartStart:`${excelColumn(section.totalColumns+4)}${section.headerRow}`,chartEnd:`${excelColumn(section.totalColumns+11)}${section.headerRow+16}`,dataStartRow:section.dataStartRow,helperStartRow:section.headerRow});
    nextRow = section.endRow + 3;
  }
  if (personaSummary.length) {
    const headers = ["人群英文","人群中文","画像依据","唯一提及数","原始加权提及数","提及率","涉及ASIN","置信度"];
    const rows = personaSummary.map(x=>[x.canonical_en,x.canonical_zh,x.profile_evidence||x.audience||"",x.mention_count,x.original_mention_count||x.mention_count,x.mention_rate,x.asin,x.confidence]);
    const section = addSection("核心人群", nextRow, headers, rows, [30,26,56,16,18,14,24,18], personaSummary);
    sheet.getRange(`F${section.dataStartRow}:F${section.endRow}`).format.numberFormat = "0.0%";
    addFilterAwareBarChart(sheet, {rowCount:rows.length,title:"筛选后核心人群 TOP 8",labelColumn:1,valueColumn:3,helperColumn:section.totalColumns,chartStart:`${excelColumn(section.totalColumns+4)}${section.headerRow}`,chartEnd:`${excelColumn(section.totalColumns+11)}${section.headerRow+16}`,dataStartRow:section.dataStartRow,helperStartRow:section.headerRow});
  }
}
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
      String(x.父体ASIN||"")===String(data.产品ASIN||"")?"产品":"竞品",
      x.父体ASIN,x.子ASIN,x.归属评论数||0,...attributeDefinitions.map(item=>(variantAttributeMap.get(String(x.子ASIN||""))||new Map()).get(String(item.字段))||""),
      x.共同型号状态||"",x.共同父体数量||1,x.型号匹配置信度||"",counts.exact,counts.partial,
      Number(variantCatalog.find(row=>String(row.父体ASIN||"")===String(x.父体ASIN||"") && row.子ASIN==="未归属")?.状态统计?.unidentified||0),
      Number(variantCatalog.find(row=>String(row.父体ASIN||"")===String(x.父体ASIN||"") && row.子ASIN==="未归属")?.状态统计?.ambiguous||0),
      Number(variantCatalog.find(row=>String(row.父体ASIN||"")===String(x.父体ASIN||"") && row.子ASIN==="未归属")?.状态统计?.low_relevance||0),
      Number(variantCatalog.find(row=>String(row.父体ASIN||"")===String(x.父体ASIN||"") && row.子ASIN==="未归属")?.状态统计?.duplicate||0),
      x.商品标题||"",
    ];
  });
  const overviewHeaders = ["角色","父体ASIN","子ASIN","实际分析评论数",...attributeDefinitions.map(item=>item.字段),"跨竞品匹配状态","覆盖父体数","匹配置信度","精确归属数","唯一部分匹配数","未识别数（父体）","歧义数（父体）","低相关数（父体）","重复数（父体）","商品标题"];
  const sheet = writeTable(
    "型号与样本概览",
    overviewHeaders,
    overviewRows,
    [12,18,18,18,...attributeDefinitions.map(()=>16),18,14,18,16,20,18,16,18,16,58],
  );
  const titleColumn=overviewHeaders.length-1, helperColumn=overviewHeaders.length+1;
  sheet.getRange(`${excelColumn(titleColumn)}2:${excelColumn(titleColumn)}${overviewRows.length+1}`).format.wrapText=false;
  addFilterAwareBarChart(sheet, {rowCount:overviewRows.length,title:"筛选后子体评论量",labelColumn:2,valueColumn:3,helperColumn,chartStart:`${excelColumn(helperColumn+4)}2`,chartEnd:`${excelColumn(helperColumn+11)}18`});
}

if (evidenceGroups.size) {
  const indexRows=[];
  const groupHeaderRows=new Map();
  const pickEvidence=(item,id)=>{
    const matches=evidenceRowsById.get(id)||[];
    const type=String(item?.type||item?.type_zh||"");
    const asins=new Set(String(item?.asin||"").split(/[、,\s]+/).filter(Boolean));
    return matches.find(row=>(!type||String(row.type||row.type_zh||"")===type)&&(!asins.size||asins.has(String(row.asin||""))))
      || matches.find(row=>!type||String(row.type||row.type_zh||"")===type)
      || matches[0]
      || {display_evidence_id:id,validation_status:"证据详情缺失"};
  };
  for (const group of evidenceGroups.values()) {
    const item=group.item||{};
    const label=item.canonical_zh||item.canonical_en||"未命名标签";
    const scope=item.asin||"整体";
    const typeName=item.type_zh||fiveDimensionNames[item.type]||item.type||"未分类";
    const groupTitle=`${scope}｜${typeName}｜${label}`;
    groupHeaderRows.set(group.id,indexRows.length+2);
    indexRows.push([groupTitle,group.keys.length,"","","","",label,item.dimension_name||"",group.sources.length?"返回来源表":""]);
    for (const id of group.keys) {
      const row=pickEvidence(item,id);
      indexRows.push(["","",row.asin||"",evidenceId(row)||id,row.evidence_quote||"证据详情缺失",row.raw_label||row.fine_label_zh||"",label,row.dimension_name||item.dimension_name||"",""]);
    }
  }
  const evidenceSheet=writeTable("证据索引",["证据组（最终母标签口径）","本组证据数","ASIN","证据编号","证据摘录","原始细标签","最终母标签","15维分类","返回分析"],indexRows,[62,16,18,24,64,30,28,24,24]);
  for (const group of evidenceGroups.values()) {
    const headerRow=groupHeaderRows.get(group.id);
    evidenceSheet.getRange(`A${headerRow}:I${headerRow}`).format={fill:"#FFF2CC",font:{bold:true,color:"#7F6000"},wrapText:true,rowHeight:30};
    const firstSource=group.sources[0];
    if (firstSource) {
      const sourceSheet=String(firstSource.sheetName).replaceAll("'","''");
      const sourceCell=`$${excelColumn(firstSource.column-1)}$${firstSource.row}`;
      const returnCell=evidenceSheet.getRange(`I${headerRow}`);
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

// Rufus/Alex has a dedicated two-sheet workbook; never duplicate it in the main review report.
if (false && alexQa.length) {
  const rows = alexQa.map((item,index)=>[
    item.qa_id || `QA${String(index+1).padStart(4,"0")}`,
    item.parent_asin || "", item.asin || "", item.leaf_asin || "", item.asin_path || "",
    item.model || "", item.dynamic_attributes || "", item.scope_status || "归属不明",
    item.question || "", item.answer || "", item.source || "",
    item.fetched_at || "", item.evidence_status || "未验证",
    item.related_review_labels || "", item.negative_review_summary || "", item.positive_review_summary || "", item.review_evidence_ids || "",
  ]);
  writeTable("Rufus与Alex问答证据",
    ["问答编号","父ASIN","来源ASIN","最末级可售ASIN","ASIN层级路径","动态型号","动态属性","适用范围","消费者问题","回答内容","问答平台/来源","获取时间","交叉验证状态","关联评论标签","差评评论总结","好评评论总结","评论证据编号"],
    rows,[16,16,16,18,30,24,34,18,52,64,20,22,20,36,42,42,42]);
}

if (false && alexInsights.length) {
  const importanceOrder = {"痛点":3,"爽点":2,"痒点":1};
  const evidenceCount = value => Number(value||0) > 0 ? Number(value) : "";
  const normalizedInsight = item => {
    const demandType = item.demand_type || "";
    const negative = Number(item.negative_review_count||0);
    const positive = Number(item.positive_review_count||0);
    const reviewMentions = Number(item.review_mention_count||0);
    const questions = Number(item.question_count||0);
    let validation = item.validation_status || "无法验证";
    if (demandType === "痛点" && negative === 0) validation = positive > 0 ? "冲突" : "问答需求";
    if (demandType === "爽点" && positive === 0) validation = negative > 0 ? "冲突" : "问答需求";
    const alignedEvidence = demandType === "痛点" ? negative : demandType === "爽点" ? positive : reviewMentions;
    const base = demandType === "痛点" ? 300 : demandType === "爽点" ? 200 : 100;
    return {
      ...item,
      validation_status: validation,
      importance_score: base + Math.min(40, questions * 5) + Math.min(40, alignedEvidence),
    };
  };
  const rows = alexInsights.map(normalizedInsight).sort((a,b)=>
    Number(b.importance_score||0)-Number(a.importance_score||0) ||
    Number(importanceOrder[b.demand_type]||0)-Number(importanceOrder[a.demand_type]||0)
  ).map(item=>[
    item.demand_type || "", item.priority || "", item.demand_label || "",
    Number(item.question_count||0), evidenceCount(item.negative_review_count), evidenceCount(item.positive_review_count),
    evidenceCount(item.review_mention_count), item.parent_asins || "", item.asins || "", item.models || "",
    item.validation_status || "无法验证", item.confidence || "", item.representative_question || "",
    item.representative_answer || "", item.negative_review_summary || "", item.positive_review_summary || "", item.review_evidence_ids || "", item.improvement || "",
    Number(item.importance_score||0),
  ]);
  const sheet = writeTable("需求三点与改进建议",
    ["需求分类","优先级","需求母标签","问答数量","差评支持数","好评支持数","评论唯一提及数","父ASIN","子ASIN","动态型号","交叉验证状态","置信度","代表问题","代表回答","差评评论总结","好评评论总结","评论证据编号","改进建议","重要性分"],
    rows,[14,14,28,14,14,14,16,22,22,24,20,14,48,54,42,42,42,54,14]);
  addFilterAwareBarChart(sheet,{rowCount:rows.length,title:"筛选后需求优先级 TOP 8（问答与同向评论证据）",labelColumn:2,valueColumn:18,helperColumn:20,chartStart:"Z2",chartEnd:"AG18"});
}
const fieldNotes = data.字段说明 || [
  ["唯一提及数", "支持该归一标签的去重后评论数量；同一条评论多次提到同一母标签，只算1次。"],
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
    "场景与人群":["业务洞察","逐ASIN场景、人群和证据概览"],
    "MCP关键词数据":["市场数据","关键词流量、排名和来源明细"],
    "ABA关键词排行":["市场数据","按ABA排名查看关键词机会"],
    "ABA趋势数据":["市场数据","关键词逐周ABA趋势"],
    "MCP商品数据":["数据来源","商品标题、价格、评分和评论数"],
    "ASIN销量明细":["市场数据","各ASIN逐月销量和销售额"],
    "ASIN销量分析":["中层对比","产品与竞品销量横向对比"],
    "标签统计":["分析明细","每个ASIN的母标签、细标签和频次"],
    "产品竞品对比":["中层对比","产品与竞品在统一标签口径下的差异"],
    "证据索引":["底层证据","从结论追溯到原始评论"],
    "整体总结-需求卖点":["顶层总览","兼容旧任务的需求、痛点和卖点汇总"],
    "整体总结-场景人群":["顶层总览","兼容旧任务的场景和人群汇总"],
    "整体五维明细":["顶层明细","自动产品层级任务的五维完整统计依据"],
    "型号与样本概览":["子体审计","各父体下子体规格、共同型号、归属量和识别质量"],
    "Rufus与Alex问答证据":["购买前证据","完整保存真实Rufus/Alex问答及其好评、差评交叉验证关系"],
    "需求三点与改进建议":["顶层需求","按痛点、爽点、痒点汇总问答与购买后评论证据，并给出改进建议"],
  };
  const purposeRows = workbook.worksheets.items
    .filter(item=>item.name!=="说明与数据来源")
    .map(item=>{
      const dynamic = item.name.startsWith("ASIN分析-") ? ["底层单品","单个产品的完整标签、频次和证据"] : null;
      const [level,purpose] = dynamic || sheetPurpose[item.name] || ["明细","对应主题的数据明细"];
      return [item.name,level,purpose];
    });
  let row=1;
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
      const probe=[...matches,...rejects].map(item=>({asin:item.asin,shape:item.shape,selected,eligible:workbook.worksheets.getItem("产品竞品对比").getRange(`${eligibleColumn}${item.row}`).values[0][0]}));
      console.log(JSON.stringify({facetQaProbe:probe}));
      selector.values=[[original]];
      workbook.recalculate();
    }
  }
}
await fs.mkdir(path.dirname(get("output")), { recursive: true });
const file = await SpreadsheetFile.exportXlsx(workbook); await file.save(get("output"));
await fs.mkdir(get("render-dir"), { recursive: true });
const png = await workbook.render({ sheetName: "分析概览", range: "A1:L85", scale: 0.85, format: "png" });
await fs.writeFile(path.join(get("render-dir"), "分析概览.png"), new Uint8Array(await png.arrayBuffer()));
if (aggregates.length) {
  const statsPng = await workbook.render({ sheetName: "标签统计", range: "A1:V20", scale: 0.8, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "标签统计.png"), new Uint8Array(await statsPng.arrayBuffer()));
}
if (comparisonRows.length) {
  const comparePng = await workbook.render({ sheetName: "产品竞品对比", range: "A1:X23", scale: 0.75, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "产品竞品对比.png"), new Uint8Array(await comparePng.arrayBuffer()));
}
if (argv.includes("--qa-render") && variantComparisonRows.length) {
  const start=excelColumn(variantEligibilityColumn+3),end=excelColumn(variantEligibilityColumn+18);
  const qaPng=await workbook.render({sheetName:"产品竞品对比",range:`${start}1:${end}45`,scale:1,format:"png"});
  await fs.writeFile(path.join(get("render-dir"),"产品竞品对比-筛选汇总.png"),new Uint8Array(await qaPng.arrayBuffer()));
}
if (abaTrendRows.length) {
  const abaTrendPng = await workbook.render({ sheetName: "ABA趋势数据", range: "A1:R23", scale: 0.8, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "ABA趋势数据.png"), new Uint8Array(await abaTrendPng.arrayBuffer()));
}
if (salesAsins.length) {
  const salesPng = await workbook.render({ sheetName: "ASIN销量分析", autoCrop: "all", scale: 0.85, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "ASIN销量分析.png"), new Uint8Array(await salesPng.arrayBuffer()));
}
if (categorySales.length) {
  const marketSalesPng = await workbook.render({ sheetName: "市场销量趋势", autoCrop: "all", scale: 0.85, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "市场销量趋势.png"), new Uint8Array(await marketSalesPng.arrayBuffer()));
}
if (variantOverview.length) {
  const variantPng = await workbook.render({ sheetName: "型号与样本概览", range: "A1:Y20", scale: 0.8, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "型号与样本概览.png"), new Uint8Array(await variantPng.arrayBuffer()));
}
if (sceneSummary.length && !variantOverview.length) {
  const overallScenePng = await workbook.render({ sheetName: "整体总结-场景人群", autoCrop: "all", scale: 0.75, format: "png" });
  await fs.writeFile(path.join(get("render-dir"), "整体总结-场景人群.png"), new Uint8Array(await overallScenePng.arrayBuffer()));
}
const check = await workbook.inspect({ kind: "table", range: "分析概览!A1:L15", include: "values,formulas", tableMaxRows: 16, tableMaxCols: 12, maxChars: 5000 });
const salesCheck = salesAsins.length
  ? await workbook.inspect({ kind: "table", range: `ASIN销量分析!A1:${excelColumn(matrixHeaders.length-1)}${matrixRows+1}`, include: "values,formulas", tableMaxRows: 8, tableMaxCols: 30, maxChars: 6000 })
  : {ndjson:"未生成ASIN销量分析：没有可用销量数据"};
const errors = await workbook.inspect({ kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A", options: { useRegex: true, maxResults: 100 }, summary: "公式错误扫描" });
console.log(JSON.stringify({check:check.ndjson,salesCheck:salesCheck.ndjson,errors:errors.ndjson,sheets:workbook.worksheets.items.map(x=>x.name)},null,2));
