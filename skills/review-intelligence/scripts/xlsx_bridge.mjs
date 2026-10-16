import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const args = Object.fromEntries(process.argv.slice(2).map((item, index, all) =>
  item.startsWith("--") ? [item.slice(2), all[index + 1]] : ["", ""]));
const modules = args["node-modules"] || process.env.ARTIFACT_TOOL_NODE_MODULES;
if (!modules) throw new Error("--node-modules or ARTIFACT_TOOL_NODE_MODULES is required");
const { FileBlob, SpreadsheetFile, Workbook } = await import(pathToFileURL(path.join(modules, "@oai", "artifact-tool", "dist", "artifact_tool.mjs")).href);

const action = args.action;
if (action === "extract") {
  const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(args.input));
  const sheet = workbook.worksheets.getItemAt(0);
  const used = sheet.getUsedRange(true);
  const values = used ? used.values : [];
  const headers = (values[0] || []).map((v) => String(v ?? "").trim());
  const rows = (values.slice(1) || []).filter((row) => row.some((v) => v !== null && String(v ?? "").trim() !== ""))
    .map((row) => Object.fromEntries(headers.map((h, i) => [h, row[i] ?? null]).filter(([h]) => h)));
  await fs.writeFile(args.output, JSON.stringify(rows), "utf8");
} else if (action === "write") {
  const payload = JSON.parse(await fs.readFile(args.input, "utf8"));
  const workbook = Workbook.create();
  const raw = workbook.worksheets.add("Raw Reviews");
  const rawHeaders = ["asin","source","source_review_id","marketplace","variant_label","rating","review_title","review_content","review_date","verified_purchase","helpful_votes","media_type","low_information","source_file","source_row","selected_for_analysis","selection_reason"];
  raw.getRangeByIndexes(0, 0, 1, rawHeaders.length).values = [rawHeaders];
  if (payload.raw.length) raw.getRangeByIndexes(1, 0, payload.raw.length, rawHeaders.length).values = payload.raw.map((r) => rawHeaders.map((h) => r[h] ?? null));
  raw.freezePanes.freezeRows(1); raw.showGridLines = false;
  raw.getRangeByIndexes(0,0,1,rawHeaders.length).format = {fill:"#0F766E",font:{bold:true,color:"#FFFFFF"},wrapText:true};
  const rawEnd = Math.max(2,payload.raw.length+1);
  raw.getRange(`A1:Q${rawEnd}`).format.autofitColumns();
  const rawWidths = [14,10,18,13,18,8,24,55,14,18,14,12,24,16,22,12,20];
  rawWidths.forEach((width,index)=>raw.getRangeByIndexes(0,index,rawEnd,1).format.columnWidth=width);
  raw.getRange(`A1:Q${rawEnd}`).format.wrapText = true;
  if (!payload.cacheOnly) {
    const overview = workbook.worksheets.add("Overview");
    overview.showGridLines = false;
    overview.getRange("A1:D1").merge(); overview.getRange("A1").values = [["Review Intelligence Planning Run"]];
    overview.getRange("A1:D1").format = {fill:"#0F766E",font:{bold:true,color:"#FFFFFF",size:16},rowHeight:28};
    overview.getRange("A3:B15").values = [
      ["Status", payload.manifest.status], ["Analysis mode", payload.manifest.analysis_mode],
      ["Source rows", payload.manifest.total_source_rows], ["Deduplicated reviews", payload.manifest.deduplicated_reviews],
      ["Selected reviews", payload.manifest.selected_reviews], ["Planned coverage", payload.manifest.planned_coverage],
      ["Cached/reused", payload.manifest.cached_reused_reviews],
      ["Duplicates", payload.manifest.duplicate_reviews], ["Invalid rows", payload.manifest.invalid_rows],
      ["Planned batches", payload.manifest.batch_count], ["LLM calls", payload.manifest.llm_calls],
      ["Analyzed reviews", payload.manifest.analyzed_reviews], ["Coverage", payload.manifest.coverage]
    ];
    overview.getRange("A3:A15").format = {fill:"#D1FAE5",font:{bold:true}};
    overview.getRange("B8").format.numberFormat = "0.0%"; overview.getRange("B15").format.numberFormat = "0.0%";
    overview.getRange("A17:D19").merge(true); overview.getRange("A17").values = [["This workbook is a preparation and batch-planning artifact. Planned coverage is selection coverage; no semantic LLM analysis has run, so actual coverage remains zero."]];
    overview.getRange("A17:D19").format = {fill:"#FEF3C7",font:{color:"#92400E",bold:true},wrapText:true};
    overview.getRange("A1:D19").format.autofitColumns(); overview.getRange("A1:A19").format.columnWidth = 24; overview.getRange("B1:B19").format.columnWidth = 24;
    const plan = workbook.worksheets.add("Batch Plan");
    const planHeaders = ["batch_id","asin","review_count","estimated_input_tokens","status"];
    plan.getRangeByIndexes(0,0,1,planHeaders.length).values=[planHeaders];
    if(payload.batches.length) plan.getRangeByIndexes(1,0,payload.batches.length,planHeaders.length).values=payload.batches.map((b)=>planHeaders.map((h)=>b[h]??null));
    plan.freezePanes.freezeRows(1); plan.showGridLines=false; plan.getRange("A1:E1").format={fill:"#0F766E",font:{bold:true,color:"#FFFFFF"}};
    const planEnd=Math.max(2,payload.batches.length+1); plan.getRange(`A1:E${planEnd}`).format.autofitColumns();
    [16,14,14,24,12].forEach((width,index)=>plan.getRangeByIndexes(0,index,planEnd,1).format.columnWidth=width);
    plan.getRange(`A1:E${planEnd}`).format.wrapText=true;
    const evidence = workbook.worksheets.add("Evidence Contract");
    evidence.showGridLines=false; evidence.getRange("A1:G1").values=[["asin","证据编号","original_review","evidence_quote","raw_label","canonical_label","validation_status"]];
    evidence.getRange("A1:G1").format={fill:"#0F766E",font:{bold:true,color:"#FFFFFF"},wrapText:true};
    evidence.getRange("A2:G2").values=[["Reserved for model stage",null,null,null,null,null,"not_run"]];
    evidence.getRange("A1:G2").format.autofitColumns();
    [16,24,55,24,22,22,20].forEach((width,index)=>evidence.getRangeByIndexes(0,index,2,1).format.columnWidth=width);
    evidence.getRange("A1:G2").format.wrapText=true;
  }
  await fs.mkdir(path.dirname(args.output), {recursive:true});
  const output = await SpreadsheetFile.exportXlsx(workbook); await output.save(args.output);
  if (args.preview) {
    const preview = await workbook.render({sheetName: payload.cacheOnly ? "Raw Reviews" : "Overview", autoCrop:"all", scale:1, format:"png"});
    await fs.writeFile(args.preview, new Uint8Array(await preview.arrayBuffer()));
  }
} else {
  throw new Error(`unsupported action: ${action}`);
}
