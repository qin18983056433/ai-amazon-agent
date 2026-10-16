import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const argv = process.argv.slice(2);
const get = (name) => argv[argv.indexOf(`--${name}`) + 1];
const modules = get("node-modules");
if (!modules) throw new Error("--node-modules is required");
const { SpreadsheetFile, Workbook } = await import(pathToFileURL(path.join(modules, "@oai", "artifact-tool", "dist", "artifact_tool.mjs")).href);
const data = JSON.parse(await fs.readFile(get("input"), "utf8"));
const reviews = data.原始评论 || [];
const variantAssignments = data.评论子体归属 || [];
const workbook = Workbook.create();
let tableIndex = 0;

const writeSheet = (name, rows) => {
  const sheet = workbook.worksheets.add(name);
  const asinCounters = new Map();
  const evidenceId = x => {
    if (x.display_evidence_id) return x.display_evidence_id;
    const asin = String(x.asin || "未知ASIN");
    const next = (asinCounters.get(asin) || 0) + 1;
    asinCounters.set(asin, next);
    return `${asin}-R${String(next).padStart(4, "0")}`;
  };
  const headers = ["ASIN","评论ID","证据编号","评论日期","星级","标题","原始评论","评论中文翻译","变体/型号","图片链接","图片数量","视频链接","视频数量","数据来源","来源文件","来源行","原始出现次数","是否进入分析","处理状态","未进入原因"];
  sheet.getRangeByIndexes(0,0,1,headers.length).values = [headers];
  if (rows.length) {
    sheet.getRangeByIndexes(1,0,rows.length,headers.length).values = rows.map(x => [
      x.asin,x.source_review_id || "",evidenceId(x),x.review_date,x.rating,x.review_title,x.review_content,x.review_translation_zh || "",x.variant_label,
      x.image_urls || "",x.image_count || 0,x.video_urls || "",x.video_count || 0,
      x.source,x.source_file,x.source_row,x.original_occurrence_count || 1,
      x.selected_for_analysis ? "是" : "否",x.processing_status || "",x.selection_reason || ""
    ]);
  }
  const end = Math.max(2, rows.length + 1);
  sheet.showGridLines = false;
  sheet.freezePanes.freezeRows(1);
  sheet.freezePanes.freezeColumns(2);
  sheet.getRangeByIndexes(0,0,1,headers.length).format = {fill:"#1F4E78",font:{bold:true,color:"#FFFFFF"},wrapText:true,rowHeight:30};
  const used = sheet.getRangeByIndexes(0,0,end,headers.length);
  used.format.wrapText = true;
  used.format.borders = {preset:"inside",style:"thin",color:"#D9E2F3"};
  [18,24,24,16,10,30,64,64,24,50,12,50,12,18,28,12,16,16,24,34].forEach((width,index)=>sheet.getRangeByIndexes(0,index,end,1).format.columnWidth=width);
  if (rows.length) sheet.getRange(`E2:E${rows.length+1}`).format.numberFormat = "0.0";
  const table = sheet.tables.add(`A1:T${end}`, true, `RawReviewData${++tableIndex}`);
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
  return sheet;
};

const mcpRows = reviews.filter(x => (x.source || "file") !== "file");
const fileRows = reviews.filter(x => (x.source || "file") === "file");
if (mcpRows.length) writeSheet("MCP原始评论", mcpRows);
if (fileRows.length || !mcpRows.length) writeSheet("导入原始评论", fileRows);

if (variantAssignments.length) {
  const sheet = workbook.worksheets.add("评论子体归属");
  const headers = ["归属记录编号","父体ASIN","原始行号","评论ID","原始型号","归属子ASIN","归属状态","归属原因","匹配分","动态属性词","动态度量值","原始属性键值"];
  const rows = variantAssignments.map((x,index)=>[
    `V${String(index+1).padStart(5,"0")}`,x.父体ASIN,x.原始行号,x.评论ID||"",x.原始型号||"",x.归属子ASIN||"",
    x.归属状态,x.归属原因,x.匹配分,(x.评论动态属性?.terms||[]).join("、"),(x.评论动态属性?.measurements||[]).join("、"),(x.评论动态属性?.attribute_pairs||[]).join("、"),
  ]);
  sheet.getRangeByIndexes(0,0,1,headers.length).values=[headers];
  sheet.getRangeByIndexes(1,0,rows.length,headers.length).values=rows;
  const end=rows.length+1;
  sheet.showGridLines=false; sheet.freezePanes.freezeRows(1); sheet.freezePanes.freezeColumns(2);
  sheet.getRangeByIndexes(0,0,1,headers.length).format={fill:"#1F4E78",font:{bold:true,color:"#FFFFFF"},wrapText:true,rowHeight:30};
  sheet.getRangeByIndexes(0,0,end,headers.length).format.wrapText=true;
  sheet.getRangeByIndexes(0,0,end,headers.length).format.borders={preset:"inside",style:"thin",color:"#D9E2F3"};
  [18,18,12,24,34,18,16,44,12,34,30,42].forEach((width,index)=>sheet.getRangeByIndexes(0,index,end,1).format.columnWidth=width);
  const table=sheet.tables.add(`A1:L${end}`,true,`RawReviewData${++tableIndex}`);
  table.style="TableStyleMedium2"; table.showFilterButton=true;
}

const sourceSheet = workbook.worksheets.add("数据说明");
sourceSheet.showGridLines = false;
sourceSheet.getRange("A1:D1").merge();
sourceSheet.getRange("A1").values = [["评论原始数据与追溯说明"]];
sourceSheet.getRange("A1:D1").format = {fill:"#1F4E78",font:{bold:true,color:"#FFFFFF",size:16},rowHeight:30};
sourceSheet.getRange("A3:B8").values = [
  ["原始评论总数",reviews.length],["MCP评论数",mcpRows.length],["导入评论数",fileRows.length],
  ["去重策略","语义层按内容哈希去重；原始出现次数保留用于统计加权"],
  ["证据追溯","运营侧优先使用证据编号检索；系统内部仍保留完整内容哈希用于去重、断点、缓存和同源校验"],
  ["变体信息",variantAssignments.length ? "评论按变体规格唯一归属；无法识别、冲突和低相关记录详见“评论子体归属”" : "保留来源中的变体/型号；父子体分析以运行参数为准"]
];
sourceSheet.getRange("A3:A8").format = {fill:"#D9EAF7",font:{bold:true}};
sourceSheet.getRange("A1:A8").format.columnWidth = 24;
sourceSheet.getRange("B1:B8").format.columnWidth = 72;
sourceSheet.getRange("A3:B8").format.wrapText = true;

await fs.mkdir(path.dirname(get("output")), {recursive:true});
const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(get("output"));
const firstSheet = workbook.worksheets.getItemAt(0);
const preview = await workbook.render({sheetName:firstSheet.name,range:"A1:T40",scale:1,format:"png"});
if (get("preview")) await fs.writeFile(get("preview"),new Uint8Array(await preview.arrayBuffer()));
const inspectEnabled = String(process.env.REVIEW_INTELLIGENCE_WORKBOOK_INSPECT || "").trim() === "1";
const inspectNote = {ndjson:"（已关闭工作簿自检导出，节省磁盘；需要时设 REVIEW_INTELLIGENCE_WORKBOOK_INSPECT=1）"};
const check = inspectEnabled ? await workbook.inspect({kind:"workbook,sheet,table",maxChars:5000,tableMaxRows:5,tableMaxCols:8}) : inspectNote;
const errors = inspectEnabled ? await workbook.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",options:{useRegex:true,maxResults:100},summary:"公式错误扫描"}) : inspectNote;
console.log(JSON.stringify({check:check.ndjson,errors:errors.ndjson,sheets:workbook.worksheets.items.map(x=>x.name)},null,2));
