/* ========================================
 * useKeyboardShortcuts — 快捷键的**唯一真源**（T-473 · 审计 D1-4）
 *
 * 本体有注册表（可持久化、进原生菜单、有改键 UI 与清单页），我们原先只有三处
 * 散落在 MainLayout.tsx:117/186/226 的 window.addEventListener('keydown')，
 * 既不可改键也没有清单页。这里把「有哪些快捷键 / 默认按什么 / 能不能改」收成一份数据，
 * 并把监听收成**全仓唯一一处**（hooks 与外壳范围内）：
 *
 *   数据（SHORTCUT_REGISTRY）+ 组合键解析/格式化/冲突判定 + 单例监听器 dispatch
 *
 * 纪律：
 * - 任何新快捷键只在这里加一行定义，禁止再往组件里写 keydown 判断
 *   （断言见 hooks/__tests__/shortcuts.registry.test.ts 的源码扫描用例）；
 * - 组合键里一律写 Mod：Mac 上是 ⌘、其他平台是 Ctrl。Ctrl/Meta 会被规范化成
 *   Mod，这样同一份注册表在两端都成立（本体也是这么做的）；
 * - 单键（不带 Mod/Alt）在输入框/富文本里一律不触发；组合键默认可用，
 *   个别项要还原旧行为的输入态守卫就显式写 allowInInput: false。
 * ======================================== */
import { useEffect, useRef } from 'react';
import { useSettingsStore } from '../stores/useSettingsStore';

/* ────────────────────────── 1. 类型 ────────────────────────── */

export interface ShortcutContext {
  /** 当前地址（when 判定的输入） */
  pathname: string;
  /** 当前平台是否 mac（组合键 Mod 的解析依据） */
  isMac: boolean;
}

export interface ShortcutDefinition {
  /** 稳定 id：改键覆盖表的键、清单页的锚点都用它，不要改名 */
  id: string;
  /** 清单页的分组标题 */
  group: string;
  /**
   * 作用域（P1-9）：global 全局 / panel 面板（全局助手抽屉）/ editor 编辑器 /
   * approval 审批（模态）/ manuscript 正文（P1-3：正文查找与创作面板对话查找
   * 同为 Mod+F 但作用域不同，靠派发顺序分层）。冲突检测只在同 scope 内生效 ——
   * 跨 scope 允许同默认键，同键互斥由派发顺序 + handler 返回 false 让位保证。
   */
  scope?: 'global' | 'panel' | 'editor' | 'approval' | 'manuscript';
  /** 默认组合，加号连接，修饰键写 Mod/Alt/Shift，键位写字面量（K、F1、Enter、Backquote） */
  defaultCombo: string;
  /** 人话说明（清单页显示的就是它） */
  description: string;
  /**
   * 作用域/条件：返回 false 时该快捷键在当前位置不生效；不写 = 全局。
   * 能力本身由 shortcuts.registry 用例覆盖（含 when 为假的分支）。
   */
  when?: (ctx: ShortcutContext) => boolean;
  /**
   * 输入态例外（三态）：
   * - true  : 输入框/富文本里也触发（Esc、Mod+Enter 这类显式例外）
   * - false : 输入态一律不触发（迁移前就带守卫的那条）
   * - 不写  : 组合键可用、单键不触发（默认规则）
   */
  allowInInput?: boolean;
}

/** 覆盖表：id -> 用户改过的组合键（跟着 useSettingsStore 落 localStorage） */
export type ShortcutOverrides = Record<string, string>;

export interface ShortcutHandlerMap {
  [id: string]: ShortcutHandler;
}

/** 单条动作：返回 false = 让位（fall through 到下一条同键位条目）；
 *  返回其它任何值（含 undefined）= 消费。用 unknown 承接各种 handler 的自然返回
 *  （void / boolean / Promise 上层已用花括号挡掉），让位语义只认 `=== false`。 */
export type ShortcutHandler = (event: KeyboardEvent) => unknown;

/* ────────────────────────── 2. 注册表（唯一真源） ────────────────────────── */

export const SHORTCUT_REGISTRY: ShortcutDefinition[] = [
  // ── 审批（P1-9 迁移）：模态优先 —— 数组顺序就是派发顺序，审批卡激活时
  //    Esc/Enter 先到审批，不再漏给全局助手的 Esc（修掉「deny 同时关抽屉」的双触发）
  {
    id: 'approval.allow',
    group: 'AI 写作审批',
    scope: 'approval',
    defaultCombo: 'Enter',
    description: '批准最上面的审批卡（焦点在卡上时）',
    // 裸键走默认规则（输入态不触发）≈ 旧监听「卡内输入框让位」的守卫；
    // 「焦点必须在卡内」「按钮让位」留在 handler 里（返回 false 让位）。
  },
  {
    id: 'approval.deny',
    group: 'AI 写作审批',
    scope: 'approval',
    defaultCombo: 'Escape',
    description: '拒绝最上面的审批卡',
    // Esc 在 composer（输入态）里也要能拒绝 → 显式 true；「卡内输入框让位」在 handler 里。
  },
  {
    id: 'palette.open',
    group: '导航',
    defaultCombo: 'Mod+Shift+P',
    description: '打开命令面板',
    // 迁移等价：MainLayout.tsx:117 的旧监听没有输入态守卫
    allowInInput: true,
  },
  {
    id: 'settings.open',
    group: '导航',
    defaultCombo: 'Mod+,',
    description: '打开设置',
    // 与本体同口径：在任何位置（含输入框）都能开设置
    allowInInput: true,
  },
  {
    id: 'shortcuts.help',
    group: '导航',
    defaultCombo: 'F1',
    description: '查看快捷键清单',
    // 单键：输入框里打字时不能被它打断（走默认规则，不写 allowInInput）
  },
  {
    id: 'workbench.console.toggle',
    group: '视图',
    defaultCombo: 'Mod+Backquote',
    description: '展开/收起控制台',
    // 迁移等价：MainLayout.tsx:186 的旧监听没有输入态守卫
    allowInInput: true,
  },
  {
    id: 'layout.sidebar.toggle',
    group: '视图',
    defaultCombo: 'Mod+B',
    description: '显示/隐藏主侧栏',
    // 迁移等价：MainLayout.tsx:226 的旧监听在输入框里主动让位（那里的 Mod+B 是加粗）
    allowInInput: false,
  },
  // ── P1-9 迁移批次：修复清单点名的 Ctrl+K / Ctrl+F / Ctrl+S / Enter/Esc 审批 ──
  {
    id: 'assistant.toggle',
    group: 'AI 助手',
    scope: 'global',
    defaultCombo: 'Mod+K',
    description: '打开/关闭全局 AI 助手',
    // 迁移等价：GlobalAIAssistant 旧监听无输入态守卫
    allowInInput: true,
  },
  {
    id: 'assistant.find',
    group: 'AI 助手',
    scope: 'panel',
    defaultCombo: 'Mod+F',
    description: '消息搜索（全局助手开着时）',
    // 迁移等价：抽屉里输入框打字时按 Ctrl+F 也开搜索 → 显式 true；
    // 「抽屉没开就让位」由 handler 返回 false 表达（fall through 到 editor 的查找）。
    allowInInput: true,
  },
  // ── 编辑器（P1-3 收编）：此前编辑器自有三处 window keydown（Ctrl+F / F11 / Esc）
  //    与注册表互不知情，Ctrl+F 可能与助手搜索双开、Esc 四层靠条件勉强分工。
  //    派发顺序即分层：assistant.find（面板开着时先到）→ editor.find/replace
  //    → editor.esc（查找栏/选区浮层/专注逐层关，没层可关返回 false 让位）
  //    → assistant.esc（关面板）。
  {
    id: 'editor.find',
    group: '写作',
    scope: 'manuscript',
    defaultCombo: 'Mod+F',
    description: '正文查找（编辑器内；AI 助手开着时先开助手消息搜索）',
    allowInInput: true,
  },
  {
    id: 'editor.replace',
    group: '写作',
    scope: 'manuscript',
    defaultCombo: 'Mod+H',
    description: '正文查找并替换（直达替换行）',
    allowInInput: true,
  },
  {
    id: 'editor.zen',
    group: '写作',
    scope: 'manuscript',
    defaultCombo: 'F11',
    description: '专注模式开关（编辑器内）',
    allowInInput: true,
  },
  {
    id: 'editor.esc',
    group: '写作',
    scope: 'manuscript',
    defaultCombo: 'Escape',
    description: '逐层关闭：选区浮层 → 查找栏 → 退出专注（无可关时让位）',
    allowInInput: true,
  },
  {
    id: 'assistant.esc',
    group: 'AI 助手',
    scope: 'panel',
    defaultCombo: 'Escape',
    description: '关闭搜索栏或全局助手面板',
    // 迁移等价：搜索栏/斜杠菜单开着时让位（各自有自己的 Esc 处理）——handler 内判断。
    // 与 approval.deny 跨 scope 同键：审批激活时审批先到（数组顺序）。
    allowInInput: true,
  },
  // chat.find（创作面板对话搜索）已删：统一 AI 面板的消息搜索就是
  // assistant.find 一条，chat.find 注册了没人接、按了没反应还挂在清单页。
  {
    id: 'shell.status.esc',
    group: '视图',
    scope: 'global',
    defaultCombo: 'Escape',
    description: '关闭顶部状态详情（开着时）',
    // 状态详情没开就让位（handler 返回 false），不吃掉编辑器/助手的 Esc。
    allowInInput: true,
  },
  {
    id: 'chapter.save',
    group: '写作',
    scope: 'editor',
    defaultCombo: 'Mod+S',
    description: '保存当前章节',
    // 迁移等价：编辑器里打字时 Ctrl+S 也要保存 → 显式 true。
    allowInInput: true,
  },
];

export const SHORTCUT_IDS = SHORTCUT_REGISTRY.map((d) => d.id);

export function findShortcut(id: string): ShortcutDefinition | undefined {
  return SHORTCUT_REGISTRY.find((d) => d.id === id);
}

/* ────────────────────────── 3. 组合键解析/格式化 ────────────────────────── */

const MOD_ALIASES: Record<string, 'Mod' | 'Alt' | 'Shift'> = {
  mod: 'Mod',
  ctrl: 'Mod',
  control: 'Mod',
  cmd: 'Mod',
  command: 'Mod',
  meta: 'Mod',
  alt: 'Alt',
  option: 'Alt',
  shift: 'Shift',
};

const MOD_ORDER: Array<'Mod' | 'Alt' | 'Shift'> = ['Mod', 'Alt', 'Shift'];

/** 展示用的键位名（存储里存事件 key 的规范化 token） */
const KEY_DISPLAY: Record<string, string> = {
  Backquote: '`',
  Space: 'Space',
  Escape: 'Esc',
  ArrowUp: '↑',
  ArrowDown: '↓',
  ArrowLeft: '←',
  ArrowRight: '→',
};

/**
 * 只按下修饰键本身（还没有配键位）的 keydown 名字。
 * 实测（Playwright 真浏览器）：按 Ctrl+K 会先到一条 key='Control' 的事件，
 * 若不排掉，录制会把「Ctrl+Control」当成一手组合存下来，用户按 Ctrl+K 就什么都触发不了。
 */
const MODIFIER_KEY_NAMES = new Set(['Control', 'Shift', 'Alt', 'AltGraph', 'Meta', 'OS', 'CapsLock', 'Fn']);

/**
 * 事件 -> 规范化 token。
 * 单字符取 e.key 并大写（k -> K，标点原样），其余按名字走（Enter/Tab/F1/...）。
 * 孤立修饰键返回 null：它不是一个完整键位，既不能录制也不能匹配。
 */
export function keyTokenFromEvent(event: KeyboardEvent): string | null {
  const key = event.key;
  if (!key || key === 'Dead' || key === 'Unidentified') return null;
  if (MODIFIER_KEY_NAMES.has(key)) return null;
  if (key === ' ') return 'Space';
  if (key === '`') return 'Backquote';
  if (key.length === 1) return key.toUpperCase();
  return key;
}

export interface ParsedCombo {
  mods: Set<'Mod' | 'Alt' | 'Shift'>;
  key: string;
}

/** 'Mod+Shift+P' -> { mods:{Mod,Shift}, key:'P' }；修饰键顺序/大小写不敏感 */
export function parseCombo(combo: string): ParsedCombo {
  const mods = new Set<'Mod' | 'Alt' | 'Shift'>();
  const raw = (combo ?? '').split('+');
  let key = raw.pop() ?? '';
  // 'Mod++'（键位本身是加号）切出来最后一段是空串，键位要回填成加号
  if (key === '') key = '+';
  for (const part of raw) {
    const mapped = MOD_ALIASES[part.trim().toLowerCase()];
    if (mapped) mods.add(mapped);
  }
  const normalizedKey = key === ' ' ? 'Space' : key.length === 1 ? key.toUpperCase() : key;
  return { mods, key: normalizedKey };
}

/** 规范化字符串：修饰键按 Mod/Alt/Shift 定序 —— 冲突判定按它比 */
export function normalizeCombo(combo: string): string {
  const { mods, key } = parseCombo(combo);
  if (!key) return '';
  return [...MOD_ORDER.filter((m) => mods.has(m)), key].join('+');
}

/** 展示用：Mac 上修饰键用符号，其他平台用名字 */
export function formatCombo(combo: string, isMac: boolean): string {
  const { mods, key } = parseCombo(combo);
  if (!key) return '';
  const parts: string[] = [];
  if (mods.has('Mod')) parts.push(isMac ? '⌘' : 'Ctrl');
  if (mods.has('Alt')) parts.push(isMac ? '⌥' : 'Alt');
  if (mods.has('Shift')) parts.push(isMac ? '⇧' : 'Shift');
  parts.push(KEY_DISPLAY[key] ?? key);
  return parts.join('+');
}

/** 事件 -> 规范化组合串（录制用）：ctrl/meta 统一成 Mod，跨平台存同一份 */
export function comboFromEvent(event: KeyboardEvent): string | null {
  const key = keyTokenFromEvent(event);
  if (!key) return null;
  const parts: string[] = [];
  if (event.ctrlKey || event.metaKey) parts.push('Mod');
  if (event.altKey) parts.push('Alt');
  if (event.shiftKey) parts.push('Shift');
  parts.push(key);
  return normalizeCombo(parts.join('+'));
}

/** 不带 Mod/Alt 的组合 = 单键（Shift+字母仍算打字，所以 Shift 不算修饰） */
export function isBareKeyCombo(combo: string): boolean {
  const { mods } = parseCombo(combo);
  return !mods.has('Mod') && !mods.has('Alt');
}

export type ComboProblem = 'empty' | 'needs-modifier';

/**
 * 改键合法性：必须有 Mod/Alt，或者是功能键。
 * 放行裸字母等于「打字就触发」，所以拦住；F1..F24 不参与文字输入，可以裸用。
 */
export function validateCombo(combo: string): { ok: true } | { ok: false; reason: ComboProblem } {
  const { mods, key } = parseCombo(combo);
  if (!key) return { ok: false, reason: 'empty' };
  if (mods.has('Mod') || mods.has('Alt')) return { ok: true };
  if (/^F([1-9]|1\d|2[0-4])$/.test(key)) return { ok: true };
  // P1-9：Enter/Escape 不产生文字输入（审批的允许/拒绝就是它们），放行裸用；
  // 输入态行为由 allowInInput 逐条声明（Enter 默认输入态不触发，Escape 由条目决定）。
  if (key === 'Enter' || key === 'Escape') return { ok: true };
  return { ok: false, reason: 'needs-modifier' };
}

/* ────────────────────────── 4. 有效组合与冲突 ────────────────────────── */

/** 某条快捷键当前生效的组合：用户改过就是改的那条，否则默认 */
export function effectiveCombo(id: string, overrides: ShortcutOverrides | undefined | null): string {
  const def = findShortcut(id);
  if (!def) return '';
  const custom = overrides && typeof overrides === 'object' ? overrides[id] : undefined;
  return normalizeCombo(typeof custom === 'string' && custom ? custom : def.defaultCombo);
}

export function isCustomized(id: string, overrides: ShortcutOverrides | undefined | null): boolean {
  if (!overrides || typeof overrides !== 'object') return false;
  const custom = overrides[id];
  if (typeof custom !== 'string' || !custom) return false;
  return normalizeCombo(custom) !== normalizeCombo(findShortcut(id)?.defaultCombo ?? '');
}

/** 把 combo 给 id 用会不会撞上别人（撞了就拒绝保存）。冲突只在**同 scope**内判定：
 *  跨 scope 允许同默认键（panel 的全局助手查找与 editor 的创作面板查找都是 Mod+F），
 *  同键互斥由派发顺序 + handler 返回 false 让位保证。 */
export function findComboConflict(
  id: string,
  combo: string,
  overrides: ShortcutOverrides | undefined | null,
): ShortcutDefinition | undefined {
  const target = normalizeCombo(combo);
  if (!target) return undefined;
  const self = findShortcut(id);
  const selfScope = self?.scope ?? 'global';
  return SHORTCUT_REGISTRY.find(
    (d) => d.id !== id && (d.scope ?? 'global') === selfScope && effectiveCombo(d.id, overrides) === target,
  );
}

/** 跨 scope 同键（允许保存，但必须明示）：返回会被同一组合触发的其他条目，
 *  派发按注册表顺序、handler 返回 false 让位，所以排在前面的先到。 */
export function findCrossScopeCombos(
  id: string,
  combo: string,
  overrides: ShortcutOverrides,
): ShortcutDefinition[] {
  const target = normalizeCombo(combo);
  const self = findShortcut(id);
  const selfScope = self?.scope ?? 'global';
  return SHORTCUT_REGISTRY.filter(
    (d) => d.id !== id && (d.scope ?? 'global') !== selfScope && effectiveCombo(d.id, overrides) === target,
  );
}

/** 平台判定：读不到就按非 mac 处理（vitest 的 jsdom 里同样成立） */
export function isMacPlatform(): boolean {
  if (typeof navigator === 'undefined') return false;
  const ua = navigator.userAgent ?? '';
  const platform = (navigator as Navigator & { platform?: string }).platform ?? '';
  return /Mac|iPhone|iPad|iPod/i.test(ua) || /^Mac/i.test(platform);
}

/**
 * 事件是否命中组合。Mod = mac 上的 ⌘ / 其他平台的 Ctrl；
 * 另一侧的 ctrl/meta 若也按下则不算命中（Ctrl+Cmd+K 不该被 Mod+K 抢）。
 */
export function comboMatchesEvent(event: KeyboardEvent, combo: string, isMac: boolean): boolean {
  const { mods, key } = parseCombo(combo);
  if (!key) return false;
  const pressedMod = isMac ? event.metaKey : event.ctrlKey;
  if (mods.has('Mod') !== !!pressedMod) return false;
  if (isMac ? event.ctrlKey : event.metaKey) return false;
  if (mods.has('Alt') !== !!event.altKey) return false;
  if (mods.has('Shift') !== !!event.shiftKey) return false;
  return keyTokenFromEvent(event) === key;
}

/** 焦点是否在「正在打字」的地方（输入框 / 多行文本 / 富文本） */
export function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT') return true;
  if (target.isContentEditable) return true;
  // tiptap 正文节点是嵌套层，事件 target 常落在没有 isContentEditable 的子元素上
  return !!target.closest('[contenteditable="true"], [contenteditable="plaintext-only"]');
}

/**
 * 作用域判定：没写 when = 全局生效；写了就看它在当前位置认不认账。
 * 抽成函数是为了让「when 为假则不派发」这条分支能被用例直接钉住。
 */
export function isShortcutActive(
  def: Pick<ShortcutDefinition, 'when'>,
  ctx: ShortcutContext,
): boolean {
  return !def.when || def.when(ctx) === true;
}

/** 输入态下能不能触发：三态语义见 ShortcutDefinition.allowInInput */
export function isAllowedInInput(
  def: Pick<ShortcutDefinition, 'allowInInput'>,
  combo: string,
): boolean {
  if (def.allowInInput === true) return true;
  if (def.allowInInput === false) return false;
  return !isBareKeyCombo(combo);
}

/* ────────────────────────── 5. 单例监听器（全仓唯一一处 keydown） ────────────────────────── */

/** 当前挂载方注册的动作；由 useKeyboardShortcuts 在渲染期同步（挂载方只有 MainLayout） */
const dispatchState: {
  handlers: ShortcutHandlerMap;
  overrides: ShortcutOverrides;
  pathname: string;
} = { handlers: {}, overrides: {}, pathname: '/' };

/** 组件级动态动作（P1-9 迁移）：面板/审批卡等组件挂载时注册、卸载时注销。
 *  派发时静态 handlers 优先，动态表兜底 —— 这样注册表里的条目无论动作在外壳还是
 *  组件里，键位定义、改键、冲突检测都只有这一份。 */
const dynamicHandlers = new Map<string, ShortcutHandler>();

let listenerInstalled = false;
/** 「任何按键」订阅者：心流流量计（它不该自己再挂一个 keydown） */
const anyKeyObservers = new Set<(event: KeyboardEvent) => void>();

function handleKeyDown(event: KeyboardEvent): void {
  for (const observe of anyKeyObservers) observe(event);
  if (event.defaultPrevented) return;

  const isMac = isMacPlatform();
  const editable = isEditableTarget(event.target);
  const ctx: ShortcutContext = { pathname: dispatchState.pathname, isMac };
  for (const def of SHORTCUT_REGISTRY) {
    const combo = effectiveCombo(def.id, dispatchState.overrides);
    if (!comboMatchesEvent(event, combo, isMac)) continue;
    if (!isShortcutActive(def, ctx)) continue;
    if (editable && !isAllowedInInput(def, combo)) continue;
    const handler = dispatchState.handlers[def.id] ?? dynamicHandlers.get(def.id);
    if (!handler) continue;
    // P1-9 派发契约：handler 返回 false = 「这条让位」（面板没开/焦点不对等），
    // 不消费、不拦截，继续试注册表下一条 —— 同默认键跨 scope 的互斥靠它实现；
    // 返回 anything else（含 undefined）= 消费。旧五条从不返回 false，行为不变。
    if ((handler(event) as unknown) === false) continue;
    event.preventDefault();
    return;
  }
}

function ensureListener(): void {
  if (listenerInstalled || typeof window === 'undefined') return;
  listenerInstalled = true;
  window.addEventListener('keydown', handleKeyDown);
}

/** 订阅「任何按键」（心流活动计时用，不是快捷键） */
export function subscribeAnyKey(observer: (event: KeyboardEvent) => void): () => void {
  ensureListener();
  anyKeyObservers.add(observer);
  return () => { anyKeyObservers.delete(observer); };
}

/** 仅供用例：拆掉单例监听并清空订阅者（生产代码不调用） */
export function __resetShortcutListenerForTest(): void {
  if (typeof window !== 'undefined' && listenerInstalled) {
    window.removeEventListener('keydown', handleKeyDown);
  }
  listenerInstalled = false;
  anyKeyObservers.clear();
  dynamicHandlers.clear();
  dispatchState.handlers = {};
  dispatchState.overrides = {};
  dispatchState.pathname = '/';
}

/**
 * 组件级快捷键动作注册（P1-9）：把某个注册表 id 的动作交给组件自己提供。
 *
 * - `handler` 为函数：按键命中该条目时调用；返回 false = 本位置让位
 *   （面板没开/焦点不对），派发器会继续试下一条同键位条目；
 * - `handler` 为 null/false：本条目暂无动作，同样让位（比如审批卡没有待批工单时，
 *   Escape 应该继续落到「关全局助手」而不是被审批白吃掉）；
 * - 组件卸载自动注销。注册不引发重渲染，handler 变化走 ref。
 */
export function useRegisterShortcutHandler(
  id: string,
  handler: ((event?: any) => any) | null | false,
): void {
  const handlerRef = useRef(handler);
  handlerRef.current = handler;
  useEffect(() => {
    if (!id) return undefined;
    const fn: ShortcutHandler = (event) => {
      const h = handlerRef.current;
      if (typeof h !== 'function') return false;
      return h(event);
    };
    dynamicHandlers.set(id, fn);
    // 自足挂监听：组件不经过 MainLayout（测试、独立挂载）时动态条目也要有人派发；
    // ensureListener 幂等，已装则无操作。
    ensureListener();
    return () => {
      if (dynamicHandlers.get(id) === fn) dynamicHandlers.delete(id);
    };
  }, [id]);
}

/**
 * 挂上快捷键：handlers 的键就是注册表 id。没给 handler 的条目在清单页照常展示，
 * 按了不动作（例如某条动作只存在于页面内，外壳没接线）。
 */
export function useKeyboardShortcuts(handlers: ShortcutHandlerMap, pathname = '/'): void {
  const overrides = useSettingsStore((s) => s.shortcutOverrides) as ShortcutOverrides | undefined;
  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;
  // 渲染期同步到单例：监听器不在 React 树里，拿不到最新的 props/store
  dispatchState.handlers = handlersRef.current;
  dispatchState.overrides = overrides && typeof overrides === 'object' ? overrides : {};
  dispatchState.pathname = pathname;
  ensureListener();
}

/** 清单页/用例用：算出一份「当前生效组合」快照 */
export function resolveShortcutTable(
  overrides: ShortcutOverrides | undefined | null,
): Array<ShortcutDefinition & { combo: string; customized: boolean }> {
  return SHORTCUT_REGISTRY.map((def) => ({
    ...def,
    combo: effectiveCombo(def.id, overrides),
    customized: isCustomized(def.id, overrides),
  }));
}
