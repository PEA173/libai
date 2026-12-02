/* ========================================
 * settingsPortable — 设置的导出 / 导入 / 撤销（T-476 · 审计 D1-8）
 *
 * 问题：所有偏好只活在 localStorage（键 settings-storage-v9.3），换机 / 重装全丢，
 * 也没有任何落盘的迁移手段。本文件提供**纯函数**那一半：挑选、脱敏、校验、比对、
 * 备份读写；UI 那一半在 views/settings/SettingsTransferSection.tsx。
 *
 * 三条设计底线（都是从「不许骗用户」推出来的）：
 * 1. **白名单挑选**，不是黑名单过滤。models / prompts 这些从一开头就不进导出对象，
 *    所以「带密钥的假设置也导不出密钥」不依赖正则是否漏了一个字段名——
 *    正则只是第二道保险（sanitizeForExport / scanSensitiveLeaks）。
 * 2. **校验先于写入**。parsePortableDoc 是纯函数，坏文件只会返回原因，
 *    调用方在用户点「确认导入」之前一个 setState 都不会做（无用例不敢这么写）。
 * 3. **导入前先备份**。备份就是一份格式相同的 PortableDoc，撤销 = 把它重新应用一遍，
 *    所以撤销不需要第二套代码路径（也就不会出现「撤销回不干净」的经典 bug）。
 * ======================================== */
import { effectiveCombo, findShortcut } from '../hooks/useKeyboardShortcuts';

/* ────────────────────────── 1. 常量与类型 ────────────────────────── */

/** 导出文件的 schema 版本：字段结构一变就得 +1，并同步加入 SUPPORTED_VERSIONS */
export const SETTINGS_PORTABLE_VERSION = 1;
/** 本版本能读的 schema 版本（只读新版，绝不猜测老版语义） */
export const SETTINGS_PORTABLE_SUPPORTED_VERSIONS: readonly number[] = [1];
/** 导入前的自动备份键（与 settings-storage-v9.3 分开，互不覆盖） */
export const SETTINGS_BACKUP_KEY = 'settings-import-backup-v1';
/**
 * 联网模式（自判 / 常开 / 关闭）的存储键。
 * 真源是 components/ai/ComposerWebSearchToggle.tsx 的 WEB_SEARCH_STORAGE_KEY——那边是
 * React+antd 组件模块，纯函数不该为了读一个键把 UI 栈拉进 utils，故此处带一条
 * 「两边必须同值」的用例（__tests__/settingsPortable.test.tsx）钉住漂移。
 */
export const WEB_SEARCH_MODE_KEY = 'ai_panel_web_search';
/** 导出文件名前缀 */
export const PORTABLE_FILE_PREFIX = 'lzh-settings';

export const PORTABLE_THEME_MODES = ['light', 'dark', 'system'] as const;
export type PortableThemeMode = (typeof PORTABLE_THEME_MODES)[number];
export const PORTABLE_WEB_SEARCH_MODES = ['auto', 'on', 'off'] as const;
export type PortableWebSearchMode = (typeof PORTABLE_WEB_SEARCH_MODES)[number];
export const PORTABLE_LANGUAGES = ['zh-CN', 'en-US'] as const;
export type PortableLanguage = (typeof PORTABLE_LANGUAGES)[number];

/** 会被导出的偏好项（缺省 = 文件里没写这一项 = 应用时保持现值） */
export interface PortableSettings {
  themeMode?: PortableThemeMode;
  /** theme 是 themeMode 的渲染结果，随文件走只为人工核对，导入时由 themeMode 重新解析 */
  theme?: 'light' | 'dark';
  language?: PortableLanguage;
  sidebarCollapsed?: boolean;
  editorFontFamily?: string;
  autoSave?: boolean;
  autoSaveInterval?: number;
  autoAnalyzeUpTo?: number;
  autoAnalyzeCloud?: boolean;
  featureModelMapping?: Record<string, string>;
  webSearchMode?: PortableWebSearchMode;
}

export interface PortableDoc {
  version: number;
  exportedAt: string;
  app: { version: string };
  settings: PortableSettings;
  /** 缺省 = 文件没带快捷键，导入时**不动**用户现有改键（不是清空） */
  shortcuts?: { overrides?: Record<string, string> };
}

/** 参与比对的设置字段（theme 是派生值，单独列出以免「改主题报两条」） */
const DIFF_KEYS = [
  'themeMode',
  'language',
  'sidebarCollapsed',
  'editorFontFamily',
  'autoSave',
  'autoSaveInterval',
  'autoAnalyzeUpTo',
  'autoAnalyzeCloud',
  'featureModelMapping',
  'webSearchMode',
] as const;
type DiffKey = (typeof DIFF_KEYS)[number];

const FIELD_LABELS: Record<DiffKey, string> = {
  themeMode: '界面主题',
  language: '界面语言',
  sidebarCollapsed: '主侧栏折叠',
  editorFontFamily: '编辑器字体',
  autoSave: '自动保存',
  autoSaveInterval: '自动保存间隔（毫秒）',
  autoAnalyzeUpTo: '自动分析阈值（章节）',
  autoAnalyzeCloud: '云端模型自动分析',
  featureModelMapping: '功能域模型绑定',
  webSearchMode: '联网模式',
};

const THEME_LABELS: Record<string, string> = { light: '浅色', dark: '深色', system: '跟随系统' };
const WEB_SEARCH_LABELS: Record<string, string> = { auto: '自判', on: '常开', off: '关闭' };

/* ────────────────────────── 2. 脱敏 ────────────────────────── */

/** 敏感键名：命中即整个不导出（第二道保险，白名单本就不该带进来） */
const SENSITIVE_KEY_PATTERN =
  /(api[-_]?keys?|secret|token|cookie|passw|credential|authorization|bearer|session|masked[-_]?key)/i;

export function isSensitiveKeyName(name: string): boolean {
  return typeof name === 'string' && SENSITIVE_KEY_PATTERN.test(name);
}

/**
 * 绝对路径里的用户名段脱敏：
 *   C:\Users\alice\Documents\a.txt  →  <用户目录>\Documents\a.txt
 *   /Users/alice/Documents/a.txt    →  <用户目录>/Documents/a.txt
 *   /home/alice/...                 →  <用户目录>/...
 * 只吃掉「主目录 + 用户名」这一段，后面的相对路径保留——那是排障真正需要的信息。
 */
const USER_HOME_SEGMENT = /(?:[A-Za-z]:\\{1,2}Users\\|\/Users\/|\/home\/|\/root\/)[^\\/\s"']+/g;
/** 同一个形状的非全局副本：scanSensitiveLeaks 要反复 test()，全局正则的 lastIndex 会串味 */
const USER_HOME_TEST = /(?:[A-Za-z]:\\{1,2}Users\\|\/Users\/|\/home\/|\/root\/)[^\\/\s"']+/;
export const USER_HOME_PLACEHOLDER = '<用户目录>';

export function redactUserPaths(text: string): string {
  if (!text || typeof text !== 'string') return text;
  return text.replace(USER_HOME_SEGMENT, USER_HOME_PLACEHOLDER);
}

/** 深度脱敏：丢敏感键、抹用户主目录。导出与备份都过它，路径只有这一处写法。 */
export function sanitizeForExport<T>(value: T): T {
  if (typeof value === 'string') return redactUserPaths(value) as unknown as T;
  if (Array.isArray(value)) return value.map((v) => sanitizeForExport(v)) as unknown as T;
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      if (isSensitiveKeyName(key)) continue;
      out[key] = sanitizeForExport(item);
    }
    return out as T;
  }
  return value;
}

/**
 * 自检：扫一遍即将落盘的对象里有没有敏感键名、有没有残留的用户主目录。
 * 返回命中路径清单（空数组 = 干净）。导出前跑一次，用例也用它做断言（grep 断言有牙）。
 */
export function scanSensitiveLeaks(value: unknown, basePath = ''): string[] {
  const hits: string[] = [];
  if (typeof value === 'string') {
    if (USER_HOME_TEST.test(value)) hits.push(basePath || '(root)');
    return hits;
  }
  if (Array.isArray(value)) {
    value.forEach((item, i) => hits.push(...scanSensitiveLeaks(item, basePath + '[' + i + ']')));
    return hits;
  }
  if (value && typeof value === 'object') {
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      const here = basePath ? basePath + '.' + key : key;
      if (isSensitiveKeyName(key)) {
        hits.push(here);
        continue;
      }
      hits.push(...scanSensitiveLeaks(item, here));
    }
  }
  return hits;
}

/* ────────────────────────── 3. 挑选（白名单） ────────────────────────── */

/**
 * 从 store 状态里挑出可迁移的偏好。参数用宽松类型是有意的：
 * 它要能吃 store 的完整 state，也不该因为 store 多了一个字段就编译不过。
 */
export interface PortableStateInput {
  themeMode?: unknown;
  theme?: unknown;
  language?: unknown;
  sidebarCollapsed?: unknown;
  editorFontFamily?: unknown;
  autoSave?: unknown;
  autoSaveInterval?: unknown;
  autoAnalyzeUpTo?: unknown;
  autoAnalyzeCloud?: unknown;
  featureModelMapping?: unknown;
  shortcutOverrides?: unknown;
}

function asThemeMode(value: unknown, fallback: PortableThemeMode): PortableThemeMode {
  return typeof value === 'string' && (PORTABLE_THEME_MODES as readonly string[]).includes(value)
    ? (value as PortableThemeMode)
    : fallback;
}

function asWebSearchMode(value: unknown, fallback: PortableWebSearchMode): PortableWebSearchMode {
  return typeof value === 'string' && (PORTABLE_WEB_SEARCH_MODES as readonly string[]).includes(value)
    ? (value as PortableWebSearchMode)
    : fallback;
}

function asLanguage(value: unknown, fallback: PortableLanguage): PortableLanguage {
  return typeof value === 'string' && (PORTABLE_LANGUAGES as readonly string[]).includes(value)
    ? (value as PortableLanguage)
    : fallback;
}

function asBoolean(value: unknown, fallback: boolean): boolean {
  return typeof value === 'boolean' ? value : fallback;
}

function asNumber(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function asString(value: unknown, fallback: string): string {
  return typeof value === 'string' ? value : fallback;
}

/** 只收 string→string 的表，其余丢干净（脏数据不该被搬进新机器） */
export function asStringMap(value: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  if (!value || typeof value !== 'object' || Array.isArray(value)) return out;
  for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
    if (typeof item === 'string' && item.trim()) out[key] = item;
  }
  return out;
}

/** 当前状态 → 一份完整的偏好投影（撤销备份也走这里，所以字段必须是全的） */
export function projectPortableSettings(
  input: PortableStateInput,
  webSearchMode: PortableWebSearchMode,
): PortableSettings {
  const state = input ?? {};
  const themeMode = asThemeMode(state.themeMode, asThemeMode(state.theme, 'system'));
  // 显式选择时 theme 就是 themeMode；system 时留渲染结果（纯函数不猜系统偏好）
  const theme: 'light' | 'dark' = themeMode === 'system'
    ? (state.theme === 'dark' ? 'dark' : 'light')
    : themeMode;
  return sanitizeForExport({
    themeMode,
    theme,
    language: asLanguage(state.language, 'zh-CN'),
    sidebarCollapsed: asBoolean(state.sidebarCollapsed, false),
    editorFontFamily: asString(state.editorFontFamily, ''),
    autoSave: asBoolean(state.autoSave, true),
    autoSaveInterval: asNumber(state.autoSaveInterval, 5000),
    autoAnalyzeUpTo: asNumber(state.autoAnalyzeUpTo, 50),
    autoAnalyzeCloud: asBoolean(state.autoAnalyzeCloud, true),
    featureModelMapping: asStringMap(state.featureModelMapping),
    webSearchMode: asWebSearchMode(webSearchMode, 'auto'),
  });
}

/* ────────────────────────── 4. 导出 ────────────────────────── */

export function buildPortableDoc(
  state: PortableStateInput,
  webSearchMode: PortableWebSearchMode,
  appVersion: string,
  exportedAt: string = new Date().toISOString(),
): PortableDoc {
  const doc: PortableDoc = {
    version: SETTINGS_PORTABLE_VERSION,
    exportedAt,
    app: { version: appVersion || '' },
    settings: projectPortableSettings(state, webSearchMode),
    shortcuts: { overrides: asStringMap(state?.shortcutOverrides) },
  };
  return sanitizeForExport(doc);
}

/** 落盘文本：两空格缩进，用户打开也能看懂（导出物的可读性也是「不撒谎」的一部分） */
export function exportPortableJson(doc: PortableDoc): string {
  return JSON.stringify(doc, null, 2);
}

/** 文件名带本地时间，导出多份时不会互相覆盖 */
export function portableFileName(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  const stamp =
    now.getFullYear() +
    pad(now.getMonth() + 1) +
    pad(now.getDate()) +
    '-' +
    pad(now.getHours()) +
    pad(now.getMinutes());
  return PORTABLE_FILE_PREFIX + '-' + stamp + '.json';
}

/**
 * 触发浏览器下载。jsdom 里没有 URL.createObjectURL，退回 data: URL，
 * 这样用例点「导出」不会因为环境缺 API 而炸掉（功能本身仍是真的在跑）。
 */
export function downloadJsonFile(fileName: string, text: string): boolean {
  if (typeof document === 'undefined') return false;
  let href = '';
  let revoke: (() => void) | null = null;
  try {
    if (typeof Blob !== 'undefined' && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
      const url = URL.createObjectURL(new Blob([text], { type: 'application/json;charset=utf-8' }));
      href = url;
      revoke = () => URL.revokeObjectURL(url);
    } else {
      href = 'data:application/json;charset=utf-8,' + encodeURIComponent(text);
    }
    const anchor = document.createElement('a');
    anchor.href = href;
    anchor.download = fileName;
    anchor.style.display = 'none';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    return true;
  } catch (e) {
    console.warn('[settingsPortable] 导出文件失败:', e);
    return false;
  } finally {
    if (revoke) revoke();
  }
}

/* ────────────────────────── 5. 校验（纯函数，绝不写状态） ────────────────────────── */

export type PortableParseReason =
  | 'bad-json'
  | 'not-object'
  | 'missing-version'
  | 'unsupported-version'
  | 'bad-settings'
  | 'bad-shape';

export type PortableParseResult =
  | { ok: true; doc: PortableDoc }
  | { ok: false; reason: PortableParseReason };

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

type FieldCheck = { ok: true; value: unknown } | { ok: false };

const okValue = (value: unknown): FieldCheck => ({ ok: true, value });

/**
 * 逐字段严格校验：**写错类型就整份拒绝**，不做「这一项按默认值处理」。
 * 理由：导入是覆盖用户现有设置的动作，静默改一个用户没写的字段，
 * 比直接告诉他「这个文件不合法」糟糕得多（设置可能一夜之间全变默认值）。
 */
function checkSettings(raw: unknown): PortableSettings | null {
  if (!isPlainObject(raw)) return null;
  const out: PortableSettings = {};
  const pick = (key: keyof PortableSettings, check: (v: unknown) => FieldCheck) => {
    if (!(key in raw)) return true;
    const verdict = check(raw[key]);
    if (!verdict.ok) return false;
    (out as Record<string, unknown>)[key] = verdict.value;
    return true;
  };
  const inList = (list: readonly string[]) => (v: unknown): FieldCheck =>
    typeof v === 'string' && list.includes(v) ? okValue(v) : { ok: false };
  const checks: Array<[keyof PortableSettings, (v: unknown) => FieldCheck]> = [
    ['themeMode', inList(PORTABLE_THEME_MODES)],
    ['theme', inList(['light', 'dark'])],
    ['language', inList(PORTABLE_LANGUAGES)],
    ['sidebarCollapsed', (v) => (typeof v === 'boolean' ? okValue(v) : { ok: false })],
    ['editorFontFamily', (v) => (typeof v === 'string' ? okValue(v) : { ok: false })],
    ['autoSave', (v) => (typeof v === 'boolean' ? okValue(v) : { ok: false })],
    ['autoSaveInterval', (v) => (typeof v === 'number' && Number.isFinite(v) ? okValue(v) : { ok: false })],
    ['autoAnalyzeUpTo', (v) => (typeof v === 'number' && Number.isFinite(v) ? okValue(v) : { ok: false })],
    ['autoAnalyzeCloud', (v) => (typeof v === 'boolean' ? okValue(v) : { ok: false })],
    [
      'featureModelMapping',
      (v) => (isPlainObject(v) ? okValue(asStringMap(v)) : { ok: false }),
    ],
    ['webSearchMode', inList(PORTABLE_WEB_SEARCH_MODES)],
  ];
  for (const [key, check] of checks) {
    if (!pick(key, check)) return null;
  }
  return sanitizeForExport(out);
}

function checkOverrides(raw: unknown): Record<string, string> | null {
  if (!isPlainObject(raw)) return null;
  for (const value of Object.values(raw)) {
    if (typeof value !== 'string') return null;
  }
  return asStringMap(raw);
}

/** 把一份「看起来像导出文件」的原始对象规范化成 PortableDoc；不合格返回 null */
function normalizeDoc(raw: unknown): PortableDoc | null {
  if (!isPlainObject(raw)) return null;
  const version = raw.version;
  if (typeof version !== 'number' || !Number.isFinite(version)) return null;
  if (!SETTINGS_PORTABLE_SUPPORTED_VERSIONS.includes(version)) return null;
  const settings = checkSettings(raw.settings === undefined ? {} : raw.settings);
  if (!settings) return null;
  let shortcuts: PortableDoc['shortcuts'];
  if (raw.shortcuts !== undefined) {
    if (!isPlainObject(raw.shortcuts)) return null;
    if (raw.shortcuts.overrides === undefined) {
      shortcuts = {};
    } else {
      const overrides = checkOverrides(raw.shortcuts.overrides);
      if (!overrides) return null;
      shortcuts = { overrides };
    }
  }
  const app = isPlainObject(raw.app) ? raw.app : {};
  return {
    version,
    exportedAt: typeof raw.exportedAt === 'string' ? raw.exportedAt : '',
    app: { version: typeof app.version === 'string' ? app.version : '' },
    settings,
    shortcuts,
  };
}

/** 文件文本 → 校验结果。**纯函数**：调用方在拿到 ok 之前不许动任何状态。 */
export function parsePortableDoc(text: string): PortableParseResult {
  if (typeof text !== 'string' || !text.trim()) return { ok: false, reason: 'bad-json' };
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    // 坏 JSON 是用户最常见的失败（选错文件 / 只存了一半），必须给中性提示而不是抛栈
    return { ok: false, reason: 'bad-json' };
  }
  if (!isPlainObject(raw)) return { ok: false, reason: 'not-object' };
  if (!('version' in raw)) return { ok: false, reason: 'missing-version' };
  if (typeof raw.version !== 'number' || !Number.isFinite(raw.version)) {
    return { ok: false, reason: 'missing-version' };
  }
  if (!SETTINGS_PORTABLE_SUPPORTED_VERSIONS.includes(raw.version)) {
    return { ok: false, reason: 'unsupported-version' };
  }
  if (raw.settings !== undefined && !isPlainObject(raw.settings)) {
    return { ok: false, reason: 'bad-settings' };
  }
  const doc = normalizeDoc(raw);
  if (!doc) return { ok: false, reason: 'bad-shape' };
  return { ok: true, doc };
}

/* ────────────────────────── 6. 预览差异 ────────────────────────── */

export interface PortableChange {
  /** 设置字段名，或 'shortcuts:' + 快捷键 id，便于用例断言 */
  key: string;
  /** 人话标签 */
  label: string;
  from: string;
  to: string;
}

/** 值的展示形态：布尔说人话、枚举翻中文、空串说「默认」、表说「N 项」 */
export function formatPortableValue(key: string, value: unknown): string {
  if (value === undefined) return '（未设置）';
  if (key === 'themeMode') return THEME_LABELS[String(value)] ?? String(value);
  if (key === 'webSearchMode') return WEB_SEARCH_LABELS[String(value)] ?? String(value);
  if (typeof value === 'boolean') return value ? '开' : '关';
  if (typeof value === 'string') return value === '' ? '默认' : value;
  if (typeof value === 'number') return String(value);
  if (value && typeof value === 'object') {
    if (isSensitiveKeyName(key)) return '（不显示）';
    const n = Object.keys(value as Record<string, unknown>).length;
    return n === 0 ? '未绑定' : n + ' 项';
  }
  return String(value);
}

function sameValue(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

/**
 * 「将变更 N 项」的数据源。规则：
 * - 只有文件里写了的字段才参与（缺省 = 保持现值，不算变更）；
 * - 快捷键按**生效组合**比（effectiveCombo），所以「显式改成和默认一样」不算变更；
 * - 值相同时不产生条目——预览里出现「A 从 x 变 x」只会让人不敢点确认。
 */
export function diffPortable(
  prev: { settings: PortableSettings; overrides: Record<string, string> },
  doc: PortableDoc,
): PortableChange[] {
  const changes: PortableChange[] = [];
  for (const key of DIFF_KEYS) {
    const next = doc.settings[key];
    if (next === undefined) continue;
    const before = prev.settings[key];
    if (sameValue(before, next)) continue;
    changes.push({
      key,
      label: FIELD_LABELS[key],
      from: formatPortableValue(key, before),
      to: formatPortableValue(key, next),
    });
  }
  const nextOverrides = doc.shortcuts?.overrides;
  if (!nextOverrides) return changes;
  const ids = new Set<string>([
    ...Object.keys(prev.overrides ?? {}),
    ...Object.keys(nextOverrides),
  ]);
  for (const id of [...ids].sort()) {
    const beforeCombo = effectiveCombo(id, prev.overrides);
    const afterCombo = effectiveCombo(id, nextOverrides);
    if (!afterCombo) continue;
    if (beforeCombo === afterCombo) continue;
    const name = findShortcut(id)?.description ?? id;
    changes.push({
      key: 'shortcuts:' + id,
      label: '快捷键 · ' + name,
      from: beforeCombo || '默认',
      to: afterCombo,
    });
  }
  return changes;
}

/* ────────────────────────── 7. 联网模式（localStorage 小件） ────────────────────────── */

function safeStorage(storage?: Storage | null): Storage | null {
  if (storage !== undefined) return storage;
  try {
    return typeof window === 'undefined' ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function readWebSearchMode(storage?: Storage | null): PortableWebSearchMode {
  const store = safeStorage(storage);
  try {
    const raw = store?.getItem(WEB_SEARCH_MODE_KEY);
    return asWebSearchMode(raw, 'auto');
  } catch {
    return 'auto';
  }
}

export function writeWebSearchMode(mode: PortableWebSearchMode, storage?: Storage | null): void {
  const store = safeStorage(storage);
  try {
    store?.setItem(WEB_SEARCH_MODE_KEY, asWebSearchMode(mode, 'auto'));
  } catch (e) {
    // 存储不可用（隐私模式 / 配额满）：只影响这一次写入，不打断导入流程
    console.warn('[settingsPortable] 联网模式写入失败:', e);
  }
}

/* ────────────────────────── 8. 导入前备份 / 撤销 ────────────────────────── */

export interface PortableBackup {
  savedAt: string;
  doc: PortableDoc;
}

export function writeSettingsBackup(
  doc: PortableDoc,
  storage?: Storage | null,
  savedAt: string = new Date().toISOString(),
): PortableBackup | null {
  const store = safeStorage(storage);
  const backup: PortableBackup = { savedAt, doc };
  try {
    store?.setItem(SETTINGS_BACKUP_KEY, JSON.stringify(backup));
    return backup;
  } catch (e) {
    console.warn('[settingsPortable] 备份当前设置失败:', e);
    return null;
  }
}

export function readSettingsBackup(storage?: Storage | null): PortableBackup | null {
  const store = safeStorage(storage);
  try {
    const raw = store?.getItem(SETTINGS_BACKUP_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!isPlainObject(parsed)) return null;
    const doc = normalizeDoc(parsed.doc);
    if (!doc) return null;
    return { savedAt: typeof parsed.savedAt === 'string' ? parsed.savedAt : '', doc };
  } catch {
    // 备份被手改坏：当作没有备份（不清除，交给用户自己决定）
    return null;
  }
}

export function clearSettingsBackup(storage?: Storage | null): void {
  const store = safeStorage(storage);
  try {
    store?.removeItem(SETTINGS_BACKUP_KEY);
  } catch (e) {
    console.warn('[settingsPortable] 清除备份失败:', e);
  }
}
