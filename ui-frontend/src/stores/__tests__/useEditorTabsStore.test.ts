// @vitest-environment jsdom
/**
 * useEditorTabsStore：多标签状态机
 * - openTab 同 key 去重（更新 path/title，不重复追加）；
 * - closeTab 返回邻居（右邻优先，否则左邻）；
 * - CAP 20：超限裁最旧；
 * - localStorage 持久化与恢复（坏数据/越界类型全部丢弃）。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

// 每个测试文件独立的 jsdom localStorage；先清掉可能的手动残留
localStorage.clear();

const { useEditorTabsStore, TABS_CAP } = await import('@/stores/useEditorTabsStore');

const tab = (key: string, path = `/x/${key}`, title = `标签${key}`) =>
  ({ key, kind: 'project' as const, id: key, path, title });

beforeEach(() => {
  localStorage.clear();
  useEditorTabsStore.getState().resetTabs();
});

describe('openTab', () => {
  it('同一 key 只开一个：重复打开更新 path/title 而非追加', () => {
    const s = useEditorTabsStore.getState();
    s.openTab(tab('ip_1', '/incubate/ip_1/source', '旧名'));
    s.openTab(tab('ip_1', '/incubate/ip_1/workspace', '新名'));
    const tabs = useEditorTabsStore.getState().tabs;
    expect(tabs).toHaveLength(1);
    expect(tabs[0].path).toBe('/incubate/ip_1/workspace');
    expect(tabs[0].title).toBe('新名');
  });

  it('不同 key 依次追加，保持打开顺序', () => {
    const s = useEditorTabsStore.getState();
    s.openTab(tab('ip_1'));
    s.openTab(tab('ip_2'));
    s.openTab({ ...tab('n_1'), kind: 'novel' });
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual(['ip_1', 'ip_2', 'n_1']);
  });

  it(`超过 CAP ${TABS_CAP} 裁掉最旧的`, () => {
    const s = useEditorTabsStore.getState();
    for (let i = 0; i < TABS_CAP + 3; i++) s.openTab(tab(`k${i}`));
    const tabs = useEditorTabsStore.getState().tabs;
    expect(tabs).toHaveLength(TABS_CAP);
    expect(tabs[0].key).toBe('k3');
    expect(tabs[TABS_CAP - 1].key).toBe(`k${TABS_CAP + 2}`);
  });

  it('无变化时 openTab 不产生新数组（订阅不抖动）', () => {
    const s = useEditorTabsStore.getState();
    s.openTab(tab('ip_1'));
    const before = useEditorTabsStore.getState().tabs;
    s.openTab(tab('ip_1'));
    expect(useEditorTabsStore.getState().tabs).toBe(before);
  });
});

describe('closeTab', () => {
  it('关闭中间标签：邻居取右邻优先', () => {
    const s = useEditorTabsStore.getState();
    s.openTab(tab('a'));
    s.openTab(tab('b'));
    s.openTab(tab('c'));
    expect(s.closeTab('b')?.key).toBe('c');
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual(['a', 'c']);
  });

  it('关闭末尾标签：邻居回退到左邻', () => {
    const s = useEditorTabsStore.getState();
    s.openTab(tab('a'));
    s.openTab(tab('b'));
    expect(s.closeTab('b')?.key).toBe('a');
  });

  it('关闭最后一个：返回 null（渲染层导航回书架）', () => {
    const s = useEditorTabsStore.getState();
    s.openTab(tab('a'));
    expect(s.closeTab('a')).toBeNull();
    expect(useEditorTabsStore.getState().tabs).toHaveLength(0);
  });

  it('关闭不存在的 key：no-op 返回 null', () => {
    const s = useEditorTabsStore.getState();
    expect(s.closeTab('ghost')).toBeNull();
  });
});

describe('closeTabs 批量关闭（对象被删对账的底座）', () => {
  const seed = (...keys: string[]) => {
    const s = useEditorTabsStore.getState();
    keys.forEach((k) => s.openTab(tab(k)));
  };
  const keys = () => useEditorTabsStore.getState().tabs.map((t) => t.key);

  it('一次关掉中间一段：邻居按锚点位次取右邻（跳过被关的）', () => {
    seed('a', 'b', 'c', 'd');
    expect(useEditorTabsStore.getState().closeTabs(['b', 'c'], 'c')?.key).toBe('d');
    expect(keys()).toEqual(['a', 'd']);
  });

  it('锚点右侧一条不剩 → 退到左侧存活的邻居', () => {
    seed('a', 'b', 'c');
    expect(useEditorTabsStore.getState().closeTabs(['b', 'c'], 'b')?.key).toBe('a');
    expect(keys()).toEqual(['a']);
  });

  it('全关完：返回 null（渲染层导航回书架）', () => {
    seed('a', 'b');
    expect(useEditorTabsStore.getState().closeTabs(['a', 'b'], 'a')).toBeNull();
    expect(keys()).toHaveLength(0);
  });

  it('锚点必须是存活位次的参照：右侧活标签在锚点之后才算右邻', () => {
    seed('a', 'b', 'c', 'd');
    // 一次删两条（书架批删）：锚在最左那条 b 上，右邻是活的 d 而不是被关的 c
    expect(useEditorTabsStore.getState().closeTabs(['b', 'c'], 'b')?.key).toBe('d');
    expect(keys()).toEqual(['a', 'd']);
  });

  it('要关的 key 一个都不在：no-op 返回 null，不许清空标签', () => {
    seed('a', 'b');
    expect(useEditorTabsStore.getState().closeTabs(['ghost1', 'ghost2'])).toBeNull();
    expect(keys()).toEqual(['a', 'b']);
  });

  it('closeTab 等价于 closeTabs([key], key)：邻居语义与旧版完全一致', () => {
    seed('a', 'b', 'c');
    expect(useEditorTabsStore.getState().closeTab('b')?.key).toBe('c');
    expect(keys()).toEqual(['a', 'c']);
  });
});

describe('批量关闭与重排（标签右键菜单 + 拖拽的底座）', () => {
  const seed = (...keys: string[]) => {
    const s = useEditorTabsStore.getState();
    keys.forEach((k) => s.openTab(tab(k)));
  };
  const keys = () => useEditorTabsStore.getState().tabs.map((t) => t.key);

  it('closeOthers 只留被点的那个，且写回 localStorage', () => {
    seed('a', 'b', 'c');
    useEditorTabsStore.getState().closeOthers('b');
    expect(keys()).toEqual(['b']);
    expect(JSON.parse(localStorage.getItem('editor-tabs-v1')!).map((t: any) => t.key)).toEqual(['b']);
  });

  it('closeToRight 保留锚点及其左侧；锚点是最右一个时不动（菜单会灰掉它）', () => {
    seed('a', 'b', 'c', 'd');
    useEditorTabsStore.getState().closeToRight('b');
    expect(keys()).toEqual(['a', 'b']);
    const before = useEditorTabsStore.getState().tabs;
    useEditorTabsStore.getState().closeToRight('b');
    expect(useEditorTabsStore.getState().tabs).toBe(before);
  });

  it('moveTab 把源插到目标位次；不存在的 key / 原位都是 no-op', () => {
    seed('a', 'b', 'c', 'd');
    useEditorTabsStore.getState().moveTab('a', 'c');
    expect(keys()).toEqual(['b', 'c', 'a', 'd']);
    const before = useEditorTabsStore.getState().tabs;
    useEditorTabsStore.getState().moveTab('a', 'a');
    useEditorTabsStore.getState().moveTab('ghost', 'b');
    useEditorTabsStore.getState().moveTab('b', 'ghost');
    expect(useEditorTabsStore.getState().tabs).toBe(before);
  });

  it('closeOthers/closeToRight 对不存在的 key 不清空标签（手滑不许丢全部）', () => {
    seed('a', 'b');
    useEditorTabsStore.getState().closeOthers('ghost');
    expect(keys()).toEqual(['a', 'b']);
    useEditorTabsStore.getState().closeToRight('ghost');
    expect(keys()).toEqual(['a', 'b']);
  });
});

describe('持久化', () => {
  it('openTab 写入 localStorage，重载 store 恢复', async () => {
    useEditorTabsStore.getState().openTab(tab('ip_9', '/incubate/ip_9/workspace', '持久化书'));
    expect(JSON.parse(localStorage.getItem('editor-tabs-v1')!)).toHaveLength(1);
    vi.resetModules();
    const { useEditorTabsStore: fresh } = await import('@/stores/useEditorTabsStore');
    expect(fresh.getState().tabs[0].title).toBe('持久化书');
  });

  it('坏数据（非数组/缺字段/坏 kind）全部丢弃不崩溃', async () => {
    localStorage.setItem('editor-tabs-v1', JSON.stringify([{ bad: true }, null, { key: 'ok', kind: 'nope', id: 'x', path: '/', title: 't' }]));
    vi.resetModules();
    const { useEditorTabsStore: fresh } = await import('@/stores/useEditorTabsStore');
    expect(fresh.getState().tabs).toHaveLength(0);
  });

  it('内置浏览器标签也持久化：刷新后标签不丢（Chrome 同语义）', async () => {
    // 回归：loadPersisted 的白名单曾漏掉 'browser'，按 F5 后除当前 URL 那一个外，
    // 其余浏览器标签全部消失。标签条是「我在哪份文档」，浏览器标签也是文档。
    useEditorTabsStore.getState().openTab({
      key: 'browser-1', kind: 'browser', id: 'browser-1',
      path: '/browser/browser-1', title: '新标签页',
    });
    vi.resetModules();
    const { useEditorTabsStore: fresh } = await import('@/stores/useEditorTabsStore');
    expect(fresh.getState().tabs).toHaveLength(1);
    expect(fresh.getState().tabs[0].kind).toBe('browser');
    expect(fresh.getState().tabs[0].path).toBe('/browser/browser-1');
  });

  it('togglePin 固定与取消固定标签：固定后置于左侧，且受到批量关闭保护', () => {
    const s = useEditorTabsStore.getState();
    s.openTab(tab('a'));
    s.openTab(tab('b'));
    s.openTab(tab('c'));
    // 固定 c
    s.togglePin('c');
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual(['c', 'a', 'b']);
    expect(useEditorTabsStore.getState().tabs[0].pinned).toBe(true);

    // closeOthers('b') 应当保护已固定的 'c'
    s.closeOthers('b');
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual(['c', 'b']);

    // 取消固定 c
    s.togglePin('c');
    expect(useEditorTabsStore.getState().tabs[0].pinned).toBe(false);
  });

  it('toggleMute 切换静音状态', () => {
    const s = useEditorTabsStore.getState();
    s.openTab(tab('b_1', '/browser/b_1', '网页'));
    expect(useEditorTabsStore.getState().tabs[0].muted).toBe(false);
    s.toggleMute('b_1');
    expect(useEditorTabsStore.getState().tabs[0].muted).toBe(true);
    s.toggleMute('b_1');
    expect(useEditorTabsStore.getState().tabs[0].muted).toBe(false);
  });
});
