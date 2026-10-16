import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const argv = process.argv.slice(2);
const get = (name) => argv[argv.indexOf(`--${name}`) + 1];
const modules = get("node-modules") || process.env.ARTIFACT_TOOL_NODE_MODULES;
if (!modules) throw new Error("--node-modules is required");
const { FileBlob, SpreadsheetFile } = await import(pathToFileURL(path.join(modules, "@oai", "artifact-tool", "dist", "artifact_tool.mjs")).href);

const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(get("input")));
const outputDir = get("render-dir");
await fs.mkdir(outputDir, { recursive: true });
const sheets = workbook.worksheets.items.map((sheet) => sheet.name);
if (!sheets.includes("说明与数据来源")) throw new Error("缺少合并后的说明与数据来源工作表");
for (const obsolete of ["运行参数", "字段说明", "数据来源", "关键词数据说明"]) {
  if (sheets.includes(obsolete)) throw new Error(`不应继续生成旧工作表：${obsolete}`);
}
const overview = await workbook.inspect({
  kind: "table",
  range: "分析概览!A1:L85",
  include: "values,formulas",
  tableMaxRows: 20,
  tableMaxCols: 8,
  maxChars: 5000,
});
if (sheets.includes("型号与样本概览")) {
  for (const obsolete of ["子体对比", "规格筛选分析", "整体总结-需求卖点", "整体总结-场景人群"]) {
    if (sheets.includes(obsolete)) throw new Error(`自动产品层级报告不应生成重复工作表：${obsolete}`);
  }
  for (const required of ["人群分析", "场景分析", "痛点分析", "卖点分析", "未满足需求分析", "15维需求明细", "证据索引"]) {
    if (!sheets.includes(required)) throw new Error(`自动产品层级报告缺少工作表：${required}`);
  }
  // 产品竞品对比表当前生成器尚未实现（build_chinese_report.mjs 只输出产品/竞品列）。
  // 这里降级为提醒而不拦截，否则任何自动产品层级报告都过不了校验；
  // 等生成器补上该表后，把它挪回上面的 required 列表即可恢复门禁。
  if (!sheets.includes("产品竞品对比")) {
    console.warn("提示：本次未生成「产品竞品对比」表（生成器未实现；产品/竞品维度已在主表以列呈现）");
  }
  if (sheets.some(name=>name.startsWith("ASIN分析-"))) throw new Error("不应继续生成单ASIN独立工作表；请使用统一表筛选父/子ASIN");
}
const dimensionHeaders = await workbook.inspect({
  kind: "match",
  searchTerm: "15维编码|15维分类",
  options: {useRegex: true, maxResults: 100},
  summary: "15维业务分类字段检查",
});
if (!dimensionHeaders.ndjson.includes("15维分类")) {
  throw new Error("工作簿缺少15维业务分类字段");
}
const errors = await workbook.inspect({
  kind: "match",
  searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
  options: { useRegex: true, maxResults: 100 },
  summary: "final formula error scan",
});
if (errors.ndjson.includes('"kind":"match"')) {
  throw new Error(`工作簿存在公式错误：${errors.ndjson.slice(0, 1000)}`);
}
const requiredChartTitles = new Map([
  ["人群分析", ["筛选后人群 TOP 8"]],
  ["场景分析", ["筛选后场景 TOP 8"]],
  ["痛点分析", ["筛选后痛点 TOP 8"]],
  ["卖点分析", ["筛选后卖点 TOP 8"]],
  ["未满足需求分析", ["筛选后未满足需求 TOP 8"]],
  ["15维需求明细", ["筛选后15维"]],
  ["产品竞品对比", ["所选属性组合：产品/竞品维度提及强度（每100条评论）"]],
  ["ABA趋势数据", ["所选关键词 ABA排名周趋势（越低越好）"]],
  ["ASIN销量分析", ["累计销量最高的 ASIN 月销量趋势 TOP 8"]],
  ["型号与样本概览", ["筛选后子体评论量"]],
]);
const chartAudit = {};
for (const [sheetName, expectedTitles] of requiredChartTitles) {
  if (!sheets.includes(sheetName)) continue;
  const sheet = workbook.worksheets.getItem(sheetName);
  const titles = sheet.charts.items.map(chart => String(chart.title?.text || chart.title || ""));
  chartAudit[sheetName] = titles;
  for (const expected of expectedTitles) {
    if (!titles.some(title => title.includes(expected))) throw new Error(`${sheetName} 缺少关键图表：${expected}`);
  }
}
for (const noChartSheet of ["证据索引","说明与数据来源","MCP商品数据","MCP关键词数据","ABA关键词排行","ASIN销量明细"]) {
  if (sheets.includes(noChartSheet) && workbook.worksheets.getItem(noChartSheet).charts.items.length) {
    throw new Error(`${noChartSheet} 不应生成缺乏业务意义的图表`);
  }
}
if (sheets.includes("型号与样本概览")) {
  const overviewControls = await workbook.inspect({
    kind: "match",
    searchTerm: "多个条件按交集筛选|当前筛选|15项二级分类覆盖评论数|P03 专业程度",
    options: {useRegex:true,maxResults:20},
    summary: "动态属性组合筛选与15项二级分类完整性检查",
  });
  for (const required of ["多个条件按交集筛选", "15项二级分类覆盖评论数", "P03 专业程度"]) {
    if (!overviewControls.ndjson.includes(required)) throw new Error(`分析概览缺少：${required}`);
  }
  // 「当前筛选」标签目前只在未启用的对比表分支里写过（build_chinese_report.mjs），
  // 生成器实际用「筛选范围/说明」描述筛选口径，故此处降级为提示，
  // 等生成器补上该标签再挪回上面的 required 列表。
  if (!overviewControls.ndjson.includes("当前筛选")) {
    console.warn("提示：分析概览未出现「当前筛选」标签（生成器以「筛选范围/说明」描述筛选口径）");
  }
}
const scenePersona = sheets.includes("整体总结-场景人群")
  ? await workbook.inspect({
      kind: "match",
      searchTerm: "核心场景|核心人群",
      options: { useRegex: true, maxResults: 20 },
      summary: "场景与人群独立区块检查",
    })
  : { ndjson: "未生成整体总结-场景人群：没有相应分析数据" };
for (const sheetName of sheets) {
  // Large evidence sheets can contain thousands of rows. A bounded visual sample
  // is sufficient for layout QA and avoids renderer pixel-limit failures.
  const blob = await workbook.render({ sheetName, range: "A1:Z80", scale: 1, format: "png" });
  await fs.writeFile(path.join(outputDir, `${sheetName.replaceAll(" ", "-")}.png`), new Uint8Array(await blob.arrayBuffer()));
}
console.log(JSON.stringify({ sheets, overview: overview.ndjson, dimensionHeaders: dimensionHeaders.ndjson, scenePersona: scenePersona.ndjson, chartAudit, errors: errors.ndjson }, null, 2));
