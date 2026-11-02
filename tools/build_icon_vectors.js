"use strict";

const fs = require("fs");
const path = require("path");
const lucide = require(process.env.WUY28_LUCIDE_MODULE || "lucide");

const root = path.resolve(__dirname, "..", "resources", "icons");
const groups = {
  navigation: {
    home: ["Home", "首页"],
    history_data: ["History", "历史数据"],
    strategy_lab: ["FlaskConical", "策略实验室"],
    experiment_history: ["ClipboardClock", "实验历史"],
    auto_scan: ["ScanSearch", "自动扫描"],
    settings: ["Settings", "设置"],
    data_health: ["HeartPulse", "数据健康状态"],
    runtime_status: ["Activity", "运行状态"],
  },
  status: {
    success: ["CircleCheck", "成功"],
    running: ["LoaderCircle", "运行中"],
    warning: ["TriangleAlert", "警告"],
    error: ["CircleX", "错误"],
  },
  actions: {
    search: ["Search", "搜索"],
    refresh: ["RefreshCw", "刷新"],
    import: ["FileInput", "导入"],
    export: ["FileOutput", "导出"],
    download: ["Download", "下载"],
    filter: ["ListFilter", "筛选"],
    database: ["Database", "数据库"],
    chart: ["ChartNoAxesCombined", "图表"],
    time: ["Clock3", "时间"],
  },
};

function escapeXml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function renderNode([tag, attributes]) {
  const attrs = Object.entries(attributes)
    .map(([key, value]) => `${key}="${escapeXml(value)}"`)
    .join(" ");
  return `    <${tag} ${attrs}/>`;
}

for (const [group, icons] of Object.entries(groups)) {
  const directory = path.join(root, group);
  fs.mkdirSync(directory, { recursive: true });
  for (const [filename, [iconName, title]] of Object.entries(icons)) {
    const nodes = lucide[iconName];
    if (!Array.isArray(nodes)) {
      throw new Error(`Lucide icon is unavailable: ${iconName}`);
    }
    const svg = [
      '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32" style="color:#1F5EFF">',
      `  <title>${escapeXml(title)}</title>`,
      '  <rect x="1" y="1" width="30" height="30" rx="8" fill="#F5F8FF" stroke="#DCE7FF"/>',
      '  <g transform="translate(4 4)" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">',
      ...nodes.map(renderNode),
      "  </g>",
      "</svg>",
      "",
    ].join("\n");
    fs.writeFileSync(path.join(directory, `${filename}.svg`), svg, "utf8");
  }
}

console.log(`generated ${Object.values(groups).reduce((sum, group) => sum + Object.keys(group).length, 0)} SVG icons`);
