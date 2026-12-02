/**
 * searchEngines.ts — 内置浏览器的「搜索引擎」配置（T-448）
 *
 * 历史问题（用户原话「上面的搜索引擎不能删除或新增」+「内置浏览器无法搜索」）：
 *   引擎原来是一个写死的联合类型 + 一段写死的 prefix 数组，代码里还有
 *   `if (engine === 'bing')` 这种按引擎分支的写法 —— 加一个引擎就必然不生效。
 *
 * 现在只有一条规则：每个引擎就是一条 **URL 模板**（必须含 %s），
 * 搜索就是把关键词编码后塞进 %s。没有分支、没有 prefix 拼接，
 * 用户新增的引擎和内置引擎走完全同一条路。
 *
 * 这里全是纯函数 + localStorage 读写，不 import React，便于单独钉测试。
 */

export interface SearchEngine {
  id: string;
  label: string;
  /** 搜索地址模板，必须含 %s 占位符，例如 https://www.bing.com/search?q=%s */
  urlTemplate: string;
}

/** 关键词占位符：模板里只有它会被替换 */
export const SEARCH_TOKEN = '%s';

/** 引擎列表的本地存储键（键不存在 = 从未改过，用出厂默认） */
export const LS_SEARCH_ENGINES = 'web-browser-search-engines';
/** 当前默认引擎 id 的本地存储键 */
export const LS_SEARCH_ENGINE_DEFAULT = 'web-browser-search-engine-default';
/** 引擎配置变了 → 起始页与地址栏都重读一次 */
export const BROWSER_SEARCH_ENGINES_CHANGED_EVENT = 'browser-search-engines-changed';

/**
 * 兜底引擎：引擎被删光时仍然能搜。
 * 与出厂默认的第一个同一条模板 —— 兜底不是新开一套规则，只是「还剩哪条」。
 */
export const FALLBACK_SEARCH_ENGINE: SearchEngine = {
  id: 'bing',
  label: '必应',
  urlTemplate: 'https://www.bing.com/search?q=%s',
};

/** 出厂默认五个（可删可改，这里只在「没改过」和「恢复默认」时被读到） */
export const DEFAULT_SEARCH_ENGINES: SearchEngine[] = [
  { id: 'bing', label: '必应', urlTemplate: 'https://www.bing.com/search?q=%s' },
  { id: 'baidu', label: '百度', urlTemplate: 'https://www.baidu.com/s?wd=%s' },
  { id: 'google', label: '谷歌', urlTemplate: 'https://www.google.com/search?q=%s' },
  { id: 'github', label: 'GitHub', urlTemplate: 'https://github.com/search?q=%s' },
  { id: 'zhihu', label: '知乎', urlTemplate: 'https://www.zhihu.com/search?q=%s' },
];

/**
 * 可一键添加的预设。模板都是**实测能出结果页**的真地址：
 *   https://fanqienovel.com/search/%s  （2026-11 实测 200，标题回显查询词）
 * 核实不到就不要往这里放 —— 编一个地址出来，用户点一下就是白屏。
 */
export const SEARCH_ENGINE_PRESETS: { label: string; hint: string; engine: SearchEngine }[] = [
  {
    label: '番茄小说',
    hint: '在番茄小说里搜书名',
    engine: { id: 'fanqie', label: '番茄小说', urlTemplate: 'https://fanqienovel.com/search/%s' },
  },
];

const DEFAULT_LIST = () => DEFAULT_SEARCH_ENGINES.map((e) => ({ ...e }));

/** 模板是否可用：http(s) 绝对地址 + 必含 %s（少了 %s 就只是打开一个固定页面，不是搜索） */
export function templateError(template: string): string | null {
  const raw = template.trim();
  if (!raw) return '请填搜索地址模板';
  if (!raw.includes(SEARCH_TOKEN)) return '地址模板里必须带 %s，它就是关键词的位置';
  if (!/^https?:\/\//i.test(raw.replace(SEARCH_TOKEN, 'x'))) return '地址要以 http:// 或 https:// 开头';
  try {
    // 用占位词替换后必须能解析成绝对网址，否则模板只是「看起来像地址」
    const probe = new URL(raw.split(SEARCH_TOKEN).join('lizui'));
    if (probe.protocol !== 'http:' && probe.protocol !== 'https:') return '地址要以 http:// 或 https:// 开头';
  } catch {
    return '这个地址模板打不开，请检查格式';
  }
  return null;
}

/** 关键词 → 搜索网址。编码在这里做一次，空格 / & / ? / # 都不会破坏查询串 */
export function buildSearchUrl(template: string, query: string): string {
  const encoded = encodeURIComponent(query.trim());
  const raw = template.trim();
  if (!raw.includes(SEARCH_TOKEN)) return raw;
  return raw.split(SEARCH_TOKEN).join(encoded);
}

const HAS_SCHEME = /^[a-z][a-z0-9+.-]*:\/\//i;
const INTERNAL_TARGET = /^(about|data|blob|devtools):/i;
const LOCAL_HOST = /^(localhost|127\.|\[::1\])/i;
/** 主机名形态：localhost / IPv4 / IPv6 / 至少带一个点的域名，可带端口 */
const HOST_LIKE =
  /^(localhost|\d{1,3}(\.\d{1,3}){3}|\[[0-9a-f:]+\]|[a-z0-9-]+(\.[a-z0-9-]+)+)(:\d+)?$/i;

/**
 * 「这串输入像网址吗」的唯一判据（与引擎无关，也不看当前选了哪个引擎）。
 * 像网址 → 直接打开；否则 → 交给搜索。
 *
 * 刻意保守：中文书号、带空格的整句、只有一个冒号的写法一律当搜索词，
 * 宁可多搜一次，也不要把「死亡游戏:开局欺诈师」拼成不存在的域名打出去。
 */
export function isUrlLikeInput(input: string): boolean {
  const text = input.trim();
  if (!text) return false;
  if (INTERNAL_TARGET.test(text)) return true;
  if (HAS_SCHEME.test(text)) return true;
  // 空白意味着这是句子而不是网址；网址里的空格本轮不猜
  if (/\s/.test(text)) return false;
  const head = text.split(/[/?#]/)[0];
  return HOST_LIKE.test(head);
}

/** 给没有协议的输入补协议；本机地址用 http，其余 https */
function withScheme(text: string): string {
  if (HAS_SCHEME.test(text) || INTERNAL_TARGET.test(text)) return text;
  const head = text.split(/[/?#]/)[0];
  return `${LOCAL_HOST.test(head) ? 'http' : 'https'}://${text}`;
}

export interface NavigationResolution {
  kind: 'none' | 'url' | 'search';
  target: string;
  /** 搜索时用的引擎（kind === 'search' 才有值），给界面显示「用哪个引擎搜」 */
  engine: SearchEngine | null;
}

/**
 * 地址栏 / 起始页搜索框的统一解析：网址直接开，其余用**当前默认引擎**搜。
 * 起始页、地址栏、桌面壳三处都调它 —— 三处各写一份就是「搜不出结果」的老病根。
 */
export function resolveNavigationInput(
  input: string,
  engines: SearchEngine[],
  defaultEngineId: string,
): NavigationResolution {
  const text = input.trim();
  if (!text) return { kind: 'none', target: '', engine: null };
  if (isUrlLikeInput(text)) return { kind: 'url', target: withScheme(text), engine: null };
  const engine = resolveActiveEngine(engines, defaultEngineId);
  return { kind: 'search', target: buildSearchUrl(engine.urlTemplate, text), engine };
}

function sanitizeEngines(input: unknown): SearchEngine[] {
  if (!Array.isArray(input)) return DEFAULT_LIST();
  const seen = new Set<string>();
  const out: SearchEngine[] = [];
  for (const item of input) {
    if (!item || typeof item !== 'object') continue;
    const row = item as Record<string, unknown>;
    const label = typeof row.label === 'string' ? row.label.trim().slice(0, 24) : '';
    const urlTemplate = typeof row.urlTemplate === 'string' ? row.urlTemplate.trim() : '';
    if (!label || templateError(urlTemplate)) continue;
    const id = typeof row.id === 'string' && row.id ? row.id : `e-${out.length + 1}`;
    if (seen.has(id)) continue;
    seen.add(id);
    out.push({ id, label, urlTemplate });
    if (out.length >= 12) break;
  }
  return out;
}

/** 读引擎列表：没改过 → 出厂默认；改过（包括删光成 []）→ 用户那份 */
export function readSearchEngines(): SearchEngine[] {
  try {
    const raw = localStorage.getItem(LS_SEARCH_ENGINES);
    if (raw === null) return DEFAULT_LIST();
    return sanitizeEngines(JSON.parse(raw));
  } catch (e) {
    console.error('[WebBrowser] 读取搜索引擎失败:', e);
    return DEFAULT_LIST();
  }
}

/** 写引擎列表；返回是否成功（隐私模式/配额满会失败，调用方据此提示） */
export function writeSearchEngines(list: SearchEngine[]): boolean {
  try {
    localStorage.setItem(LS_SEARCH_ENGINES, JSON.stringify(list));
    dispatchSearchEnginesChanged();
    return true;
  } catch (e) {
    console.error('[WebBrowser] 写入搜索引擎失败:', e);
    return false;
  }
}

export function readDefaultEngineId(): string {
  try {
    return localStorage.getItem(LS_SEARCH_ENGINE_DEFAULT) || '';
  } catch (e) {
    console.error('[WebBrowser] 读取默认搜索引擎失败:', e);
    return '';
  }
}

export function writeDefaultEngineId(id: string): boolean {
  try {
    localStorage.setItem(LS_SEARCH_ENGINE_DEFAULT, id);
    dispatchSearchEnginesChanged();
    return true;
  } catch (e) {
    console.error('[WebBrowser] 写入默认搜索引擎失败:', e);
    return false;
  }
}

/**
 * 当前真正生效的引擎：默认 id 在列表里就用它，不在（被删了）就用剩下的第一个，
 * 一个都不剩就用必应兜底 —— 界面永远有得搜，不会出现「没有引擎」的死状态。
 */
export function resolveActiveEngine(engines: SearchEngine[], defaultEngineId: string): SearchEngine {
  if (!Array.isArray(engines) || engines.length === 0) return { ...FALLBACK_SEARCH_ENGINE };
  return engines.find((e) => e.id === defaultEngineId) ?? engines[0] ?? { ...FALLBACK_SEARCH_ENGINE };
}

/** 删掉默认引擎后要落哪个新的默认：剩第一个，全删光就空（界面走兜底） */
export function nextDefaultEngineId(engines: SearchEngine[], removedId: string, currentId: string): string {
  if (currentId && currentId !== removedId && engines.some((e) => e.id === currentId)) return currentId;
  return engines[0]?.id ?? '';
}

/** 给新引擎生成一个不会重名的 id */
export function createEngineId(label: string, existing: SearchEngine[]): string {
  const base =
    label
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'engine';
  const used = new Set(existing.map((e) => e.id));
  if (!used.has(base)) return base;
  let n = 2;
  while (used.has(`${base}-${n}`)) n += 1;
  return `${base}-${n}`;
}

export function dispatchSearchEnginesChanged(): void {
  window.dispatchEvent(new CustomEvent(BROWSER_SEARCH_ENGINES_CHANGED_EVENT));
}
