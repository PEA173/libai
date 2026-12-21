// @vitest-environment jsdom
/* ========================================
 * T-473 · 审计 D1-4：快捷键注册表的唯一性与纯函数契约
 *
 * 这组用例守两件事：
 * 1. 注册表是**唯一真源**——keydown 监听在外壳范围内只允许出现在它的实现里
 *    （迁移前 MainLayout.tsx:117/186/226 各挂一个，靠源码扫描才拦得住回潮）；
 * 2. 组合键的解析/合法性/冲突/输入态守卫是纯函数，逐条钉住语义。
 * ======================================== */
import { describe, it, expect, afterEach } from 'vitest';
import { render } from '@testing-library/react';
import React from 'react';
import {
  useKeyboardShortcuts,
  useRegisterShortcutHandler,
  __resetShortcutListenerForTest,
  type ShortcutHandlerMap,
} from '../useKeyboardShortcuts';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import {
  SHORTCUT_REGISTRY,
  comboFromEvent,
  comboMatchesEvent,
  effectiveCombo,
  findComboConflict,
  formatCombo,
  isAllowedInInput,
  isBareKeyCombo,
  isCustomized,
  isEditableTarget,
  isMacPlatform,
  isShortcutActive,
  normalizeCombo,
  parseCombo,
  validateCombo,
} from '../useKeyboardShortcuts';

// 用例跑在 jsdom 环境，import.meta.url 不是 file: scheme，所以按 cwd(=ui-frontend) 定位源码
const SRC = join(process.cwd(), 'src');
const REGISTRY_FILE = 'hooks/useKeyboardShortcuts.ts';

/** 目录里所有 .ts/.tsx（跳过用例目录：用例本身要 fire keydown 来验行为） */
function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      if (name === '__tests__' || name === 'node_modules') continue;
      walk(full, out);
      continue;
    }
    if (/\.(ts|tsx)$/.test(name)) out.push(full);
  }
  return out;
}

function keyEvent(init: Partial<KeyboardEvent> & { key: string }): KeyboardEvent {
  return new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });
}

const originalUA = navigator.userAgent;
afterEach(() => {
  Object.defineProperty(window.navigator, 'userAgent', { value: originalUA, configurable: true });
});

describe('T-473 ① 注册表是唯一真源', () => {
  it("源码扫描：外壳与 hooks 范围内只有注册表实现里出现 addEventListener('keydown')", () => {
    const scoped = [
      join(SRC, 'layouts/MainLayout.tsx'),
      ...walk(join(SRC, 'hooks')),
      ...walk(join(SRC, 'views/settings')),
      // P1-9 迁移的四个组件/hook：keydown 监听收编进注册表后不得回潮
      join(SRC, 'components/GlobalAIAssistant.tsx'),
      join(SRC, 'views/editor/hooks/useChapterSave.ts'),
      join(SRC, 'components/ai/AIWriteApprovalCard.tsx'),
    ];
    const hits: string[] = [];
    for (const file of scoped) {
      const text = readFileSync(file, 'utf8');
      const lines = text.split('\n');
      lines.forEach((line, i) => {
        const code = line.trim();
        // 注释里提到这个 API 不算（本文件的说明、迁移对照表都在注释里）
        if (code.startsWith('//') || code.startsWith('*') || code.startsWith('/*')) return;
        if (/addEventListener\(\s*['"]keydown['"]/.test(line)) {
          const rel = file.slice(SRC.length + 1).replace(/\\/g, '/');
          hits.push(rel + ':' + (i + 1) + ' ' + code);
        }
      });
    }
    // 迁移前是三处（MainLayout 117/186/226）；迁移后必须只剩注册表这一处
    expect(hits, hits.join('\n')).toEqual([expect.stringContaining(REGISTRY_FILE)]);
  });

  it('MainLayout 不再自己写 keydown 判断，改成注册表 id -> 动作', () => {
    const layout = readFileSync(join(SRC, 'layouts/MainLayout.tsx'), 'utf8');
    expect(layout).not.toMatch(/addEventListener\(\s*['"]keydown['"]/);
    expect(layout).toMatch(/useKeyboardShortcuts\(/);
    for (const id of ['palette.open', 'settings.open', 'shortcuts.help', 'workbench.console.toggle', 'layout.sidebar.toggle']) {
      expect(layout).toContain("'" + id + "'");
    }
  });

  it('注册表数据自检：id 唯一、字段齐全、默认组合合法且互不冲突', () => {
    const ids = SHORTCUT_REGISTRY.map((d) => d.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const def of SHORTCUT_REGISTRY) {
      expect(def.group.length).toBeGreaterThan(0);
      expect(def.description.length).toBeGreaterThan(0);
      expect(validateCombo(def.defaultCombo).ok, def.id).toBe(true);
    }
    // P1-9：冲突只在同 scope 内判定 —— 跨 scope 允许同默认键
    // （panel=全局助手查找 与 editor=创作面板查找 都是 Mod+F，作用域互斥）。
    const byScope = new Map<string, Set<string>>();
    for (const def of SHORTCUT_REGISTRY) {
      const scope = def.scope ?? 'global';
      const set = byScope.get(scope) ?? new Set<string>();
      const combo = normalizeCombo(def.defaultCombo);
      expect(set.has(combo), `${def.id} 与同 scope(${scope}) 内条目撞键`).toBe(false);
      set.add(combo);
      byScope.set(scope, set);
    }
  });

  it('审计要求的三条旧监听与新增两条都在注册表里', () => {
    expect(SHORTCUT_REGISTRY.find((d) => d.id === 'palette.open')?.defaultCombo).toBe('Mod+Shift+P');
    expect(SHORTCUT_REGISTRY.find((d) => d.id === 'workbench.console.toggle')?.defaultCombo).toBe('Mod+Backquote');
    expect(SHORTCUT_REGISTRY.find((d) => d.id === 'layout.sidebar.toggle')?.defaultCombo).toBe('Mod+B');
    expect(SHORTCUT_REGISTRY.find((d) => d.id === 'settings.open')?.defaultCombo).toBe('Mod+,');
  });

  it('P1-9：修复清单点名的 Ctrl+K / Ctrl+F / Ctrl+S / Enter/Esc 审批都在注册表里', () => {
    const comboOf = (id: string) => SHORTCUT_REGISTRY.find((d) => d.id === id)?.defaultCombo;
    expect(comboOf('assistant.toggle')).toBe('Mod+K');
    expect(comboOf('assistant.find')).toBe('Mod+F');
    expect(comboOf('editor.find')).toBe('Mod+F');
    // chat.find 已删：统一面板消息搜索只有 assistant.find 一条，不留死条目
    expect(comboOf('chat.find')).toBeUndefined();
    expect(comboOf('chapter.save')).toBe('Mod+S');
    expect(comboOf('approval.allow')).toBe('Enter');
    expect(comboOf('approval.deny')).toBe('Escape');
    // 作用域：审批模态 > 面板 > 全局；查找在 panel/manuscript 各一条（跨 scope 同键共存）
    const scopeOf = (id: string) => SHORTCUT_REGISTRY.find((d) => d.id === id)?.scope;
    expect(scopeOf('approval.deny')).toBe('approval');
    expect(scopeOf('assistant.find')).toBe('panel');
    expect(scopeOf('editor.find')).toBe('manuscript');
    // 派发顺序：审批在助手前面（Esc 优先给模态的拒绝，修掉双触发）
    const order = SHORTCUT_REGISTRY.map((d) => d.id);
    expect(order.indexOf('approval.deny')).toBeLessThan(order.indexOf('assistant.esc'));
    expect(order.indexOf('assistant.find')).toBeLessThan(order.indexOf('editor.find'));
  });
});

describe('T-473 ② 组合键解析 / 规范化 / 展示', () => {
  it('修饰键顺序与大小写不敏感，Ctrl/Meta 与 Mod 等价', () => {
    expect(normalizeCombo('shift+mod+p')).toBe('Mod+Shift+P');
    expect(normalizeCombo('Ctrl+K')).toBe('Mod+K');
    expect(normalizeCombo('Meta+K')).toBe('Mod+K');
    expect(parseCombo('Mod+,').key).toBe(',');
  });

  it('展示：非 mac 用名字，mac 用符号', () => {
    expect(formatCombo('Mod+K', false)).toBe('Ctrl+K');
    expect(formatCombo('Mod+K', true)).toBe('⌘+K');
    expect(formatCombo('Mod+Backquote', false)).toBe('Ctrl+`');
  });

  it('事件 -> 组合串：ctrl 与 meta 都归一成 Mod（一份存档两端都能用）', () => {
    expect(comboFromEvent(keyEvent({ key: 'k', ctrlKey: true }))).toBe('Mod+K');
    expect(comboFromEvent(keyEvent({ key: 'k', metaKey: true }))).toBe('Mod+K');
    expect(comboFromEvent(keyEvent({ key: ',', metaKey: true }))).toBe('Mod+,');
    expect(comboFromEvent(keyEvent({ key: ' ', ctrlKey: true }))).toBe('Mod+Space');
  });

  it('孤立的修饰键不算一手键位（真浏览器会先发一条 key=Control）', () => {
    // 实测：Playwright 按 Ctrl+K 时先到 key='Control' 的 keydown，
    // 不排掉就会被录成「Ctrl+Control」，用户按 Ctrl+K 反而什么都不触发。
    expect(comboFromEvent(keyEvent({ key: 'Control', ctrlKey: true }))).toBeNull();
    expect(comboFromEvent(keyEvent({ key: 'Shift', shiftKey: true }))).toBeNull();
    expect(comboFromEvent(keyEvent({ key: 'Meta', metaKey: true }))).toBeNull();
    expect(comboFromEvent(keyEvent({ key: 'Alt', altKey: true }))).toBeNull();
    // 紧随其后的真键位照常成立
    expect(comboFromEvent(keyEvent({ key: 'k', ctrlKey: true }))).toBe('Mod+K');
  });

  it('单键判定：裸字母/功能键算单键，Mod/Alt 组合不算', () => {
    expect(isBareKeyCombo('F1')).toBe(true);
    expect(isBareKeyCombo('Shift+K')).toBe(true);
    expect(isBareKeyCombo('Mod+K')).toBe(false);
    expect(isBareKeyCombo('Alt+K')).toBe(false);
  });
});

describe('T-473 ③ 改键合法性 / 冲突 / 平台', () => {
  it('裸字母不让存（打字就触发），功能键与组合键放行', () => {
    expect(validateCombo('K')).toEqual({ ok: false, reason: 'needs-modifier' });
    expect(validateCombo('F1').ok).toBe(true);
    expect(validateCombo('Mod+K').ok).toBe(true);
    expect(validateCombo('').ok).toBe(false);
  });

  it('把两条改成同一组合 = 撞车（拒绝保存的依据）', () => {
    const conflict = findComboConflict('settings.open', 'Mod+Shift+P', {});
    expect(conflict?.id).toBe('palette.open');
    // 自己改自己不算冲突
    expect(findComboConflict('palette.open', 'Mod+Shift+P', {})).toBeUndefined();
    // 别人已经被改走了，这条组合就空出来了
    expect(findComboConflict('settings.open', 'Mod+Shift+P', { 'palette.open': 'Mod+K' })).toBeUndefined();
    // 反向：改到一条已被改走的组合上要撞
    expect(findComboConflict('settings.open', 'Mod+K', { 'palette.open': 'Mod+K' })?.id).toBe('palette.open');
  });

  it('有效组合与来源：覆盖表生效时才算自定义', () => {
    expect(effectiveCombo('palette.open', {})).toBe('Mod+Shift+P');
    expect(effectiveCombo('palette.open', { 'palette.open': 'Mod+K' })).toBe('Mod+K');
    expect(isCustomized('palette.open', { 'palette.open': 'Mod+K' })).toBe(true);
    // 改成与默认一模一样的值不算自定义（来源仍显示「默认」）
    expect(isCustomized('palette.open', { 'palette.open': 'ctrl+shift+p' })).toBe(false);
  });

  it('平台：Mac UA 下 Mod 走 ⌘，非 Mac 走 Ctrl', () => {
    Object.defineProperty(window.navigator, 'userAgent', {
      value: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
      configurable: true,
    });
    expect(isMacPlatform()).toBe(true);
    expect(comboMatchesEvent(keyEvent({ key: ',', metaKey: true }), 'Mod+,', true)).toBe(true);
    expect(comboMatchesEvent(keyEvent({ key: ',', ctrlKey: true }), 'Mod+,', true)).toBe(false);
  });
});

describe('T-473 ④ 输入态守卫与作用域', () => {
  it('输入框/多行文本/富文本都算「正在打字」', () => {
    const input = document.createElement('input');
    const textarea = document.createElement('textarea');
    const rich = document.createElement('div');
    rich.setAttribute('contenteditable', 'true');
    const plain = document.createElement('div');
    expect(isEditableTarget(input)).toBe(true);
    expect(isEditableTarget(textarea)).toBe(true);
    expect(isEditableTarget(rich)).toBe(true);
    expect(isEditableTarget(plain)).toBe(false);
    expect(isEditableTarget(null)).toBe(false);
  });

  it('输入态例外三态：单键默认让位，组合键默认可用，显式声明优先', () => {
    // 默认规则：单键不触发、组合键触发
    expect(isAllowedInInput({}, 'F1')).toBe(false);
    expect(isAllowedInInput({}, 'Mod+B')).toBe(true);
    // 显式例外：Esc / Mod+Enter 这一类的 allowInInput: true
    expect(isAllowedInInput({ allowInInput: true }, 'Escape')).toBe(true);
    // 显式守卫：迁移前就带输入态判断的那条
    expect(isAllowedInInput({ allowInInput: false }, 'Mod+B')).toBe(false);
  });

  it('作用域 when：为假时不生效（能力本身，与具体条目无关）', () => {
    const scoped = { when: (ctx: { pathname: string }) => ctx.pathname.startsWith('/chapters/') };
    expect(isShortcutActive(scoped, { pathname: '/chapters/1', isMac: false })).toBe(true);
    expect(isShortcutActive(scoped, { pathname: '/', isMac: false })).toBe(false);
    expect(isShortcutActive({}, { pathname: '/', isMac: false })).toBe(true);
  });
});


// ---------------------------------------------------------------- P1-9 ⑤ 派发行为
/* 动态注册（组件级动作）+ fall-through（返回 false 让位）+ 审批模态优先。
   这组用例钉住的是 P1-9 迁移的机制本身，迁移等价性由各组件行为守护。 */
describe('P1-9 ⑤ 派发：fall-through、动态注册与审批优先', () => {
  afterEach(() => {
    __resetShortcutListenerForTest();
  });

  /** 测试挂载点：静态 map + 两个动态槽位（hooks 不能进循环，用固定槽） */
  function Harness(props: {
    map?: ShortcutHandlerMap;
    d1?: [string, ((e: KeyboardEvent) => unknown) | null];
    d2?: [string, ((e: KeyboardEvent) => unknown) | null];
  }) {
    useKeyboardShortcuts(props.map ?? {}, '/');
    useRegisterShortcutHandler(props.d1?.[0] ?? '', props.d1?.[1] ?? null);
    useRegisterShortcutHandler(props.d2?.[0] ?? '', props.d2?.[1] ?? null);
    return null;
  }

  const modF = () => new KeyboardEvent('keydown', {
    key: 'f', ctrlKey: true, bubbles: true, cancelable: true,
  });
  const esc = () => new KeyboardEvent('keydown', {
    key: 'Escape', bubbles: true, cancelable: true,
  });

  it('动态注册的动作能接住按键；消费才 preventDefault', () => {
    let calls = 0;
    render(React.createElement(Harness, { d1: ['editor.find', () => { calls += 1; }] }));
    const ev = modF();
    window.dispatchEvent(ev);
    expect(calls).toBe(1);
    expect(ev.defaultPrevented).toBe(true);
  });

  it('handler 返回 false = 让位：前一条不拦，落到下一条同键位条目', () => {
    let first = 0;
    let second = 0;
    render(React.createElement(Harness, {
      d1: ['assistant.find', () => { first += 1; return false; }],
      d2: ['editor.find', () => { second += 1; }],
    }));
    const ev = modF();
    window.dispatchEvent(ev);
    expect(first).toBe(1);
    expect(second).toBe(1);
    expect(ev.defaultPrevented).toBe(true);
  });

  it('所有同键位条目都让位 = 不消费（defaultPrevented 保持 false）', () => {
    render(React.createElement(Harness, {
      d1: ['assistant.find', () => false],
      d2: ['editor.find', () => false],
    }));
    const ev = modF();
    window.dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(false);
  });

  it('审批激活时 Escape 先到审批并截停，不再漏给全局助手的 Esc（双触发修复）', () => {
    let deny = 0;
    let assistantEsc = 0;
    render(React.createElement(Harness, {
      d1: ['approval.deny', () => { deny += 1; return true; }],
      d2: ['assistant.esc', () => { assistantEsc += 1; return true; }],
    }));
    window.dispatchEvent(esc());
    expect(deny).toBe(1);
    expect(assistantEsc).toBe(0);
  });

  it('审批没有工单（null 注销）时 Escape 落到全局助手的 Esc', () => {
    let deny = 0;
    let assistantEsc = 0;
    render(React.createElement(Harness, {
      d1: ['approval.deny', null],
      d2: ['assistant.esc', () => { assistantEsc += 1; return true; }],
    }));
    window.dispatchEvent(esc());
    expect(deny).toBe(0);
    expect(assistantEsc).toBe(1);
  });

  it('组件卸载后动态动作注销，键位回到无动作', () => {
    let calls = 0;
    const { unmount } = render(React.createElement(Harness, { d1: ['editor.find', () => { calls += 1; }] }));
    window.dispatchEvent(modF());
    expect(calls).toBe(1);
    unmount();
    const ev = modF();
    window.dispatchEvent(ev);
    expect(calls).toBe(1);
    expect(ev.defaultPrevented).toBe(false);
  });
});
