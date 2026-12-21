/**
 * curatedExtensions.ts — 精选扩展清单（内置，写作相关）
 * 编号已于 2026-12-21 逐个从官方商店详情页核实（见 .work-browser-extensions/curated.json）。
 * 点「安装」走 previewStore → 权限确认弹窗 → confirmInstall。
 * note 写清能不能用，不夸大；全部真机未验。
 */
import type { ExtensionStore } from './extensionBridge';

export interface CuratedExtension {
  name: string;
  description: string;
  store: ExtensionStore;
  id: string;
  idTodo?: boolean;
  note: string;
  category: string;
}

export const CURATED_EXTENSIONS: CuratedExtension[] = [
  {
    name: "沉浸式翻译",
    description: "双语对照翻译整个网页、PDF 和视频字幕，原文译文并排看，查外文资料、看海外网文和设定参考时不用复制来回粘贴。",
    store: "chrome",
    id: "bpoadfkcbjbfhfodiogcnhhhpibjhbnh",
    note: "大概率能用：翻译靠往页面里插入译文，梨白支持；它的侧边栏和右键菜单入口在梨白里没有，靠工具栏图标点开用。还没在梨白里真机试过。",
    category: "翻译",
  },
  {
    name: "沙拉查词-聚合词典划词翻译",
    description: "划选单词或句子就弹出多本词典的释义和翻译，读英文资料、给小说取英文名查词义时顺手。",
    store: "edge",
    id: "idghocbbahafpfhjnfhpbfbmpegphmmp",
    note: "大概率能用：划词后自动弹出词典面板；键盘快捷键在梨白里不生效，靠划词弹出或工具栏图标。这是 Edge 商店版，由第三方上传，版本可能比 Chrome 版旧一点。还没在梨白里真机试过。",
    category: "翻译",
  },
  {
    name: "简悦 SimpRead",
    description: "把网页变成干净的杂志式阅读模式，还能标注、稍后读、导出 Markdown，扫榜看长文、拆书看资料时不被广告和侧栏干扰。",
    store: "chrome",
    id: "ijllcpnolfcooahcekpamkbidhejabll",
    note: "大概率能用：阅读模式靠改页面排版，梨白支持；右键菜单入口没有，靠工具栏图标或在页面里连按 A 触发。部分高级导出/同步是付费功能。还没在梨白里真机试过。",
    category: "阅读模式",
  },
  {
    name: "MarkSnip - 网页转 Markdown 剪藏",
    description: "一键把网页文章剪藏成干净的 Markdown 文件下载，收集写作素材、拆书笔记时直接存成本地文本，不用注册账号。",
    store: "chrome",
    id: "kcbaglhfgbkjdnpeokaamjjkddempipm",
    note: "大概率能用，但要真机验：剪藏靠读页面内容，梨白支持；它保存文件要走下载通道，能不能顺利落盘还没验过；右键菜单入口没有，靠工具栏图标。剪藏内容不上传服务器（据商店说明）。",
    category: "网页剪藏",
  },
  {
    name: "Obsidian Web Clipper",
    description: "Obsidian 官方剪藏，把网页和高亮段落存成 Markdown 笔记进自己的知识库，用 Obsidian 管素材和设定的人适用。",
    store: "chrome",
    id: "cnjifjpddelmedmihgijeibhnjfabmlf",
    note: "部分能用：剪藏本身没问题，但存笔记要唤起你电脑上的 Obsidian 软件，它的侧边栏在梨白里也没有位置，这两样能不能通还没验过。没装 Obsidian 的人装了也没用。",
    category: "网页剪藏",
  },
  {
    name: "SingleFile",
    description: "把整个网页连图片样式存成一个 HTML 文件，榜单页、资料页怕链接失效时整页存档离线看。",
    store: "chrome",
    id: "mpiodijhokgodhhofbcjdecpffjipkle",
    note: "大概率能用，但要真机验：抓页面内容梨白支持，存文件要走下载通道、能不能顺利落盘还没验过；右键菜单里的「存选中内容」等入口没有，靠工具栏图标存整页。它还有个可选的「连本地程序」权限，核心存档不靠它。",
    category: "网页剪藏",
  },
  {
    name: "Dark Reader",
    description: "给所有网站套上暗色主题，夜里查资料、看小说网站时不刺眼，可按站点开关。",
    store: "chrome",
    id: "eimadpbcbfnmbkopoojfekhnkhdbieeh",
    note: "大概率能用：靠改页面颜色变暗，梨白支持；它改字体设置的那部分未必生效，不影响变暗。个别网站排版会被改乱，可按站点关掉。还没在梨白里真机试过。",
    category: "阅读模式",
  },
  {
    name: "uBlock Origin Lite",
    description: "去广告和跟踪，扫榜、看小说站时少些弹窗广告；效果有限，装前要知道它在梨白里拦不全。",
    store: "chrome",
    id: "ddkjiahejlhfcafbddmgiahcphecmpfh",
    note: "效果有限：它拦广告靠浏览器按预置规则拦请求，这个能力梨白不支持，装上大概率拦不住广告请求，只剩隐藏页面上广告位的那部分。去广告的规则引擎后续再补，别指望现在装了就没广告。",
    category: "去广告",
  },
  {
    name: "Global Speed 视频速度控制",
    description: "给网页里的视频、音频调播放倍速，慢放看细节、快放刷课程和素材视频都行，点工具栏图标就能调。",
    store: "edge",
    id: "mjhlabbcmjflkpjknnicihkfnmbdfced",
    note: "大概率能用：改倍速靠往页面里注入脚本，梨白支持，点工具栏图标弹窗调速；它的右键菜单和键盘快捷键在梨白里不生效。它会要 tabCapture（捕获标签页音视频流）和 userScripts（往网页注入脚本）两个权限，装之前弹窗里会逐条说清，不放心就别装。还没在梨白里真机试过。",
    category: "视频倍速",
  },
];
