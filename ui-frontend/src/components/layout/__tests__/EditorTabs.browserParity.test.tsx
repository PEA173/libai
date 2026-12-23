// @vitest-environment jsdom
/**
 * 标签行对标浏览器的几条行为（2026-10-03 用户：「标签页做的不好，你得对标浏览器」）。
 *
 * 截图上的症状是 9 个标签被压成「梗…」「测试小说_…」——原来 `.ds-editor-tab` 只有
 * `max-width: 260px` 而**没有最小宽度**，flex 想压多细就压多细；而且放不下时没有任何
 * 替代出口，于是"到任何一个标签"这条路直接断了。
 *
 * 这里钉的是"逻辑层能钉的"七条：
 *  1. 溢出判定本身（含亚像素容差与"未布局不许判溢出"）；
 *  2. 标签图标必须来自活动栏那一份注册表（防第二张表）；
 *  3. 溢出时给「列出所有标签页」入口，且列表里是**完整标题**——两个同名标签靠这个分辨；
 *  4. 任何宽度都不许再挂上"藏掉标题"的 --tight 类；
 *  5. 宽度分配的契约写在 CSS 里（等分 + 上下限 + 条吃满行），不许回到 JS 量宽度；
 *  6. 滚进视野的位移算法（tabScrollDelta）与"看得见就不许动"的接线；
 *  7. 右键菜单四件套 / 拖拽重排 / Escape 关浮层。
 * 像素级与浏览器门槛级的东西这里测不到（jsdom 不排版，fireEvent 也绕过 draggable），
 * 由 e2e/tab-row-parity.spec.ts 守。
 */
import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { EditorTabRow, PageBreadcrumb, breadcrumbLayers, tabDropFinalIndex, tabDropGap, tabDragShift, tabGapFromOffsets, tabDragEdgeScroll, tabRowOverflows, tabScrollDelta } from '@/components/layout/WorkbenchToolbar';
import { useNovelStore } from '@/stores/useNovelStore';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { tabIconFor, ACTIVITY_ITEMS } from '@/workspace/activityRegistry';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

function seedTabs() {
  const s = useEditorTabsStore.getState();
  s.resetTabs();
  s.openTab({ key: 'novel:17780967523', kind: 'novel', id: '17780967523', path: '/chapters/17780967523', title: '测试小说_17780967523' });
  s.openTab({ key: 'novel:17780967999', kind: 'novel', id: '17780967999', path: '/chapters/17780967999', title: '测试小说_17780967999' });
  s.openTab({ key: 'page:/market', kind: 'page', id: 'market', path: '/market', title: 'AI 扫榜/排行榜' });
}

function renderRow() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <EditorTabRow />
    </MemoryRouter>,
  );
}

/** jsdom 没有布局：把两个宽度做成 getter，组件里的测量就会看到溢出 */
function forceLayout(scrollWidth: number, clientWidth: number) {
  Object.defineProperty(HTMLElement.prototype, 'scrollWidth', { configurable: true, get: () => scrollWidth });
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => clientWidth });
}

/**
 * 拖拽几何 mock：主页 [0,60]，其后每个标签宽 100、间距 6。
 * jsdom 的 rect/offset 全是 0，不给坐标就测不到左右半区与插入线位置。
 */
const tabLeft = (i: number) => 66 + i * 106;
function mockTabGeometry(): HTMLElement[] {
  const home = document.querySelector<HTMLElement>('.ds-editor-tab-home');
  if (home) {
    home.getBoundingClientRect = () => ({
      left: 0, right: 60, width: 60, top: 0, bottom: 34, height: 34, x: 0, y: 0,
      toJSON: () => ({}),
    }) as DOMRect;
  }
  const els = Array.from(document.querySelectorAll<HTMLElement>('.ds-editor-tab:not(.ds-editor-tab-home)'));
  els.forEach((el, i) => {
    el.getBoundingClientRect = () => ({
      left: tabLeft(i), right: tabLeft(i) + 100, width: 100, top: 0, bottom: 34, height: 34,
      x: tabLeft(i), y: 0, toJSON: () => ({}),
    }) as DOMRect;
    Object.defineProperty(el, 'offsetWidth', { configurable: true, get: () => 100 });
    Object.defineProperty(el, 'offsetLeft', { configurable: true, get: () => tabLeft(i) });
  });
  return els;
}

/** jsdom 的 DragEvent 不带 clientX（真浏览器 DragEvent extends MouseEvent 有）：
    手工构造 MouseEvent 型 dragover 并挂 dataTransfer，半区判定才测得到 */
function dragOverAt(el: HTMLElement, clientX: number, dt: object) {
  const ev = new MouseEvent('dragover', { bubbles: true, cancelable: true, clientX });
  Object.defineProperty(ev, 'dataTransfer', { value: dt });
  fireEvent(el, ev);
}

beforeEach(() => { seedTabs(); });

afterEach(() => {
  useEditorTabsStore.getState().resetTabs();
  localStorage.removeItem('editor-tabs-v1');
  // 数据层加载标记会被"幽灵标签"那几条用例改到，逐条复位，别污染同文件其他用例
  useNovelStore.setState({ isInitialized: false, novels: [] } as never);
  useIncubationStore.setState({ isLoaded: false, projects: [] } as never);
  delete (HTMLElement.prototype as unknown as { scrollWidth?: unknown }).scrollWidth;
  delete (HTMLElement.prototype as unknown as { clientWidth?: unknown }).clientWidth;
});

describe('标签行对标浏览器', () => {
  it('溢出判定：等宽不算、亚像素容差内不算、未布局不算、真放不下才算', () => {
    expect(tabRowOverflows(600, 600)).toBe(false);
    expect(tabRowOverflows(600.6, 600)).toBe(false); // Windows 缩放常多出零点几
    expect(tabRowOverflows(4000, 0)).toBe(false);    // 还没布局，不许冒出用不了的按钮
    expect(tabRowOverflows(4000, 600)).toBe(true);
  });

  it('功能页标签的图标 = 活动栏同一注册表（不许有第二张图标表）', () => {
    const item = ACTIVITY_ITEMS.find((a) => a.id === 'market');
    expect(item).toBeDefined();
    expect(tabIconFor('page', 'market')).toBe(item!.icon);
    // 对象标签也要有图标：挤到只剩图标时靠它认类别
    expect(tabIconFor('novel', '17780967523')).not.toBe(item!.icon);
    expect(tabIconFor('project', 'ip_x')).toBe(tabIconFor('session', 's_x'));
  });

  it('溢出时给「列出所有标签页」入口，列表里是完整标题（同名标签靠它分辨）', () => {
    forceLayout(4000, 600);
    renderRow();

    const btn = screen.getByRole('button', { name: '列出所有标签页' });
    expect(screen.getByText('测试小说_17780967523')).toBeInTheDocument();

    fireEvent.click(btn);
    // jsdom 不跑 CSS，"该被藏起来的标签文字"仍留在 DOM 里 → 断言必须限定在列表内，
    // 否则测的是"页面上出现过这串字"，不是"列表给了完整标题"
    const menu = screen.getByRole('menu', { name: '标签页列表' });
    expect(within(menu).getByText('测试小说_17780967523')).toBeInTheDocument();
    expect(within(menu).getByText('测试小说_17780967999')).toBeInTheDocument();
    expect(within(menu).getByText('AI 扫榜/排行榜')).toBeInTheDocument();
  });

  it('不再有"藏掉标题"这种模式：任何宽度下都不许出现 --tight', () => {
    // 极窄（平均 22px/标签）也只该出 ▼ 出口 + 横向滚动，不该把整行变成没字的小方块。
    // 上一版的 tabsNeedIconOnly() 量的是条自己的 clientWidth，而条没有 flex-grow，
    // 那个数就是内容宽 → 藏字→变窄→更该藏字，1100 宽 9 个标签实测全成 46px 方块。
    forceLayout(4000, 200);
    renderRow();
    expect(document.querySelector('.ds-editor-tabs')?.className).not.toContain('tight');
    expect(screen.getByRole('button', { name: '列出所有标签页' })).toBeInTheDocument();
    // 标题节点始终在（是否被 ellipsis 裁掉由 CSS 决定，jsdom 不排版）
    expect(screen.getAllByText('AI 扫榜/排行榜').length).toBeGreaterThan(0);
  });

  it('宽度分配的契约写在 CSS 里（等分 + 上下限 + 条吃满行），不许再回到 JS 量宽度', () => {
    const css = readFileSync(
      resolve(__dirname, '../../../design-system/components.css'), 'utf-8',
    );
    const tabs = css.match(/\.ds-editor-tabs \{[^}]*\}/)?.[0] ?? '';
    const tab = css.match(/\.ds-editor-tab \{[^}]*\}/)?.[0] ?? '';
    expect(tabs).toContain('flex: 1 1 auto');   // 条吃满行宽，不再留 300px 死区
    expect(tabs).toContain('overflow-x: auto'); // 放不下就滚，不藏字
    expect(tab).toContain('flex: 1 1 0');       // Chrome 式等分
    expect(tab).toContain('min-width: 68px');
    expect(tab).toContain('max-width: 200px');  // C-06：标签上限 260→200，关闭 × 不再离标题老远
    // 活动标签不再独占宽度（它是把邻居挤成「梗…」的一半原因）
    const active = css.match(/\.ds-editor-tab-active \{[^}]*\}/)?.[0] ?? '';
    expect(active).not.toContain('flex-shrink: 0');
    expect(css).not.toContain('ds-editor-tabs--tight');
  });

  it('滚多少的判定：视野内不动、越界才动、落点留边、左切负移', () => {
    const strip = { left: 0, right: 542 };
    expect(tabScrollDelta(strip, { left: 100, right: 168 })).toBe(0);
    expect(tabScrollDelta(strip, { left: 0, right: 68 })).toBe(0);   // 贴死左口也不算越界
    expect(tabScrollDelta(strip, { left: 478, right: 546 })).toBe(8); // 只被切掉 4px 也要露全
    expect(tabScrollDelta(strip, { left: 544, right: 612 })).toBe(74);
    expect(tabScrollDelta(strip, { left: -60, right: 8 })).toBe(-64);
  });

  it('活动标签在视野外 → 标签条自己滚过去；在视野内 → 一动不动', () => {
    const origRect = HTMLElement.prototype.getBoundingClientRect;
    const origScroll = Element.prototype.scrollTo;
    const calls: ScrollToOptions[] = [];
    const activeLeft = { value: 544 };
    /** 条 = [0,542]；被点的那个标签摆到 activeLeft.value，另一个摆在使用者眼前 */
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      let left = 0;
      let right = 542;
      if (this.classList.contains('ds-editor-tab')) {
        left = this.dataset.tabKey === 'novel:17780967999' ? activeLeft.value : 68;
        right = left + 68;
      }
      return { left, right, width: right - left, x: left, y: 0, height: 35, top: 0, bottom: 35 } as DOMRect;
    };
    Element.prototype.scrollTo = ((opts?: ScrollToOptions | number) => {
      if (opts && typeof opts === 'object') calls.push(opts);
    }) as unknown as typeof Element.prototype.scrollTo;

    try {
      render(
        <MemoryRouter initialEntries={['/chapters/17780967999']}>
          <EditorTabRow />
        </MemoryRouter>,
      );
      expect(calls.length, '活动标签被切掉一半却没滚').toBe(1);
      expect(calls[0].left).toBe(74);
      expect(calls[0].behavior, '平滑滚动会让"滚到位"变成赛跑').toBe('instant');

      calls.length = 0;
      activeLeft.value = 120; // 已经在视野里
      fireEvent.click(screen.getAllByTitle('AI 扫榜/排行榜')[0]);
      expect(calls, '明明看得见还去滚一下').toHaveLength(0);
    } finally {
      HTMLElement.prototype.getBoundingClientRect = origRect;
      Element.prototype.scrollTo = origScroll;
    }
  });

  it('右键标签给四项菜单；最后一个标签的「关闭右侧」是灰的（Chrome 同语义）', () => {
    const { unmount } = renderRow();
    const tabEls = () => Array.from(document.querySelectorAll<HTMLElement>('.ds-editor-tab'));
    fireEvent.contextMenu(tabEls()[1]); // [0] 是主页固定标签

    const menu = screen.getByRole('menu', { name: '标签页操作' });
    expect(within(menu).getByRole('menuitem', { name: '关闭标签' })).toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: '关闭其他标签页' })).toBeEnabled();
    expect(within(menu).getByRole('menuitem', { name: '关闭右侧标签页' })).toBeEnabled();
    unmount();

    renderRow();
    fireEvent.contextMenu(Array.from(document.querySelectorAll<HTMLElement>('.ds-editor-tab')).pop()!);
    expect(
      within(screen.getByRole('menu', { name: '标签页操作' })).getByRole('menuitem', { name: '关闭右侧标签页' }),
      '它右边已经没有标签了，还能点就是骗人',
    ).toBeDisabled();
  });

  it('「关闭其他标签页」真的只留被右键的那个；「全部关闭」清空并回到书架', () => {
    renderRow();
    fireEvent.contextMenu(document.querySelectorAll<HTMLElement>('.ds-editor-tab')[2]); // [0] 主页固定标签
    fireEvent.click(screen.getByRole('menuitem', { name: '关闭其他标签页' }));
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual(['novel:17780967999']);
    expect(document.querySelector('.ds-editor-tab-menu'), '点完菜单还挂着').toBeNull();

    fireEvent.contextMenu(document.querySelectorAll<HTMLElement>('.ds-editor-tab')[1]);
    fireEvent.click(screen.getByRole('menuitem', { name: '关闭全部未固定标签页' }));
    expect(useEditorTabsStore.getState().tabs).toHaveLength(0);
  });

  it('拖拽重排：把第 1 个拖到第 3 个右半区，拖动中有反馈、松手才变序并写回 localStorage', () => {
    // 注意：fireEvent 是直接调 handler 的，**绕过了 draggable 属性这道浏览器门槛**——
    // 少了 draggable 这里照样绿。真浏览器那一层由 e2e/tab-row-parity.spec.ts 第 6 步守
    // （实测去掉 draggable 后 e2e 报"拖拽后顺序没变"）。
    renderRow();
    const titles = () => Array.from(document.querySelectorAll<HTMLElement>('.ds-editor-tab:not(.ds-editor-tab-home) .ds-editor-tab-label')).map((e) => e.textContent);
    expect(titles()).toEqual(['测试小说_17780967523', '测试小说_17780967999', 'AI 扫榜/排行榜']);

    const els = mockTabGeometry();
    const dt = { setData: () => {}, getData: () => '', effectAllowed: '', dropEffect: '' };
    fireEvent.dragStart(els[0], { dataTransfer: dt });
    /* 拖动中反馈（2026-12-19 用户：其他标签页没有视觉反馈）：
       源标签半透明、插入竖线在末尾 gap=3、中间两个标签 transform 让位，
       且顺序在松手前纹丝不动 */
    dragOverAt(els[2], tabLeft(2) + 75, dt);
    expect(els[0].className).toContain('ds-editor-tab-dragging');
    const line = screen.getByTestId('tab-insert-line');
    expect(line.dataset.gap).toBe('3');
    expect(line.dataset.valid).toBe('true');
    expect(els[1].style.transform).toBe('translateX(-106px)');
    expect(els[2].style.transform).toBe('translateX(-106px)');
    expect(titles()).toEqual(['测试小说_17780967523', '测试小说_17780967999', 'AI 扫榜/排行榜']);

    fireEvent.drop(els[2], { dataTransfer: dt });
    expect(screen.queryByTestId('tab-insert-line')).toBeNull();
    expect(titles()).toEqual(['测试小说_17780967999', 'AI 扫榜/排行榜', '测试小说_17780967523']);
    expect(JSON.parse(localStorage.getItem('editor-tabs-v1')!).map((t: any) => t.title)).toEqual([
      '测试小说_17780967999', 'AI 扫榜/排行榜', '测试小说_17780967523',
    ]);
  });

  it('拖拽落点模型：左右半区、gap 换算、让位方向', () => {
    expect(tabDropGap({ left: 100, width: 100 }, 149, 2)).toBe(2);
    expect(tabDropGap({ left: 100, width: 100 }, 150, 2)).toBe(3);
    expect(tabDropFinalIndex(0, 3)).toBe(2);
    expect(tabDropFinalIndex(2, 0)).toBe(0);
    expect(tabDropFinalIndex(1, 1)).toBe(1);
    expect(tabDropFinalIndex(1, 2)).toBe(1);
    /* 向右拖：中间标签左移一个源宽+间距；向左拖：中间标签右移；源与无关标签不动 */
    expect(tabDragShift(1, 0, 3, 100)).toBe(-106);
    expect(tabDragShift(0, 2, 0, 100)).toBe(106);
    expect(tabDragShift(0, 0, 3, 100)).toBe(0);
    expect(tabDragShift(2, 0, 2, 100)).toBe(0);
    expect(tabDragShift(1, 0, null, 100)).toBe(0);
    /* 布局坐标落点（transform 让位不污染）：左半区插前、右半区插后、过末尾=末尾 */
    const nodes=[{offsetLeft:66,offsetWidth:100},{offsetLeft:172,offsetWidth:100}];
    expect(tabGapFromOffsets(nodes,90)).toBe(0);
    expect(tabGapFromOffsets(nodes,140)).toBe(1);
    expect(tabGapFromOffsets(nodes,200)).toBe(1);
    expect(tabGapFromOffsets(nodes,260)).toBe(2);
    expect(tabGapFromOffsets(nodes,999)).toBe(2);
    /* 边缘自动横滚：中间不动、贴边滚 */
    expect(tabDragEdgeScroll(0,800,400)).toBe(0);
    expect(tabDragEdgeScroll(0,800,10)).toBeLessThan(0);
    expect(tabDragEdgeScroll(0,800,790)).toBeGreaterThan(0);
  });

  it('拖到目标左半区 = 插它前面，相邻标签向右让位', () => {
    renderRow();
    const els = mockTabGeometry();
    const dt = { setData: () => {}, getData: () => '', effectAllowed: '', dropEffect: '' };
    fireEvent.dragStart(els[2], { dataTransfer: dt });
    dragOverAt(els[0], tabLeft(0) + 25, dt);
    expect(screen.getByTestId('tab-insert-line').dataset.gap).toBe('0');
    expect(els[0].style.transform).toBe('translateX(106px)');
    expect(els[1].style.transform).toBe('translateX(106px)');
    fireEvent.drop(els[0], { dataTransfer: dt });
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual([
      'page:/market', 'novel:17780967523', 'novel:17780967999',
    ]);
  });

  it('末尾与 + 号前可放：拖过最后一个标签右侧落到末尾', () => {
    renderRow();
    const els = mockTabGeometry();
    const dt = { setData: () => {}, getData: () => '', effectAllowed: '', dropEffect: '' };
    fireEvent.dragStart(els[0], { dataTransfer: dt });
    const container = document.querySelector<HTMLElement>('.ds-editor-tabs')!;
    dragOverAt(container, tabLeft(2) + 400, dt);
    expect(screen.getByTestId('tab-insert-line').dataset.gap).toBe('3');
    fireEvent.drop(container, { dataTransfer: dt });
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual([
      'novel:17780967999', 'page:/market', 'novel:17780967523',
    ]);
  });

  it('主页区不可放：竖线转红（valid=false），松手顺序不变', () => {
    renderRow();
    const els = mockTabGeometry();
    const dt = { setData: () => {}, getData: () => '', effectAllowed: '', dropEffect: '' };
    fireEvent.dragStart(els[1], { dataTransfer: dt });
    const home = document.querySelector<HTMLElement>('.ds-editor-tab-home')!;
    dragOverAt(home, 30, dt);
    const line = screen.getByTestId('tab-insert-line');
    expect(line.dataset.valid).toBe('false');
    expect(line.className).toContain('ds-editor-tab-insert-line-invalid');
    expect(dt.dropEffect).toBe('none');
    fireEvent.drop(home, { dataTransfer: dt });
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual([
      'novel:17780967523', 'novel:17780967999', 'page:/market',
    ]);
  });

  it('固定区内不可放、紧贴固定区右侧边界可放', () => {
    useEditorTabsStore.getState().togglePin('novel:17780967523');
    renderRow();
    const els = mockTabGeometry();
    const dt = { setData: () => {}, getData: () => '', effectAllowed: '', dropEffect: '' };
    /* els[0] 已固定（不可拖），拖 els[2] 到固定标签左半区 */
    fireEvent.dragStart(els[2], { dataTransfer: dt });
    dragOverAt(els[0], tabLeft(0) + 25, dt);
    expect(screen.getByTestId('tab-insert-line').dataset.valid).toBe('false');
    /* 右半区 = gap 1 = 固定区右侧边界，可放 */
    dragOverAt(els[0], tabLeft(0) + 75, dt);
    const line = screen.getByTestId('tab-insert-line');
    expect(line.dataset.gap).toBe('1');
    expect(line.dataset.valid).toBe('true');
    fireEvent.drop(els[0], { dataTransfer: dt });
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual([
      'novel:17780967523', 'page:/market', 'novel:17780967999',
    ]);
  });

  it('Esc 取消与拖出标签条：反馈清掉、恢复原位、松手不提交', () => {
    renderRow();
    const els = mockTabGeometry();
    const dt = { setData: () => {}, getData: () => '', effectAllowed: '', dropEffect: '' };
    const before = useEditorTabsStore.getState().tabs.map((t) => t.key);

    fireEvent.dragStart(els[0], { dataTransfer: dt });
    dragOverAt(els[2], tabLeft(2) + 75, dt);
    expect(screen.getByTestId('tab-insert-line')).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByTestId('tab-insert-line')).toBeNull();
    expect(els[1].style.transform).toBe('');
    fireEvent.drop(els[2], { dataTransfer: dt });
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual(before);

    fireEvent.dragStart(els[0], { dataTransfer: dt });
    dragOverAt(els[2], tabLeft(2) + 75, dt);
    expect(screen.getByTestId('tab-insert-line')).toBeInTheDocument();
    const container = document.querySelector<HTMLElement>('.ds-editor-tabs')!;
    fireEvent.dragLeave(container, { dataTransfer: dt, relatedTarget: document.body });
    expect(screen.queryByTestId('tab-insert-line')).toBeNull();
    expect(els[1].style.transform).toBe('');
    fireEvent.dragEnd(els[0], { dataTransfer: dt });
    expect(useEditorTabsStore.getState().tabs.map((t) => t.key)).toEqual(before);
  });

  it('面包屑永不显示品牌名：未登记地址只剩视图层或不画', () => {
    expect(breadcrumbLayers({ viewTitle: 'AI 扫榜/排行榜', pageTitle: null, objectLabel: null }))
      .toEqual(['AI 扫榜/排行榜']);
    expect(breadcrumbLayers({ viewTitle: null, pageTitle: null, objectLabel: null })).toEqual([]);
    expect(breadcrumbLayers({ viewTitle: 'AI 扫榜/排行榜', pageTitle: 'AI 解读', objectLabel: null }))
      .toEqual(['AI 扫榜/排行榜', 'AI 解读']);
  });

  it('AI 解读页：标签已写页名，顶栏面包屑不重复、更不冒品牌名', () => {
    const s = useEditorTabsStore.getState();
    s.resetTabs();
    s.openTab({ key: 'page:/ranking/insight', kind: 'page', id: '/ranking/insight', path: '/ranking/insight', title: 'AI 解读' });
    render(
      <MemoryRouter initialEntries={['/ranking/insight']}>
        <EditorTabRow />
        <PageBreadcrumb onlyMulti />
      </MemoryRouter>,
    );
    expect(document.querySelector('.ds-breadcrumb')).toBeNull();
    expect(document.body.textContent).not.toContain('梨白 · 笔最好使');
    expect(screen.getByText('AI 解读')).toBeInTheDocument();
  });

  it('Escape 关掉任何开着的标签浮层（菜单和 ▼ 列表都是）', () => {
    forceLayout(4000, 600);
    renderRow();
    fireEvent.click(screen.getByRole('button', { name: '列出所有标签页' }));
    expect(screen.getByRole('menu', { name: '标签页列表' })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('menu', { name: '标签页列表' })).toBeNull();

    fireEvent.contextMenu(document.querySelectorAll<HTMLElement>('.ds-editor-tab')[1]);
    expect(screen.getByRole('menu', { name: '标签页操作' })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('menu', { name: '标签页操作' })).toBeNull();
  });

  const tabTexts = () =>
    Array.from(document.querySelectorAll<HTMLElement>('.ds-editor-tab:not(.ds-editor-tab-home) .ds-editor-tab-label')).map((e) => e.textContent);

  it('幽灵标签：对象已从数据层消失时，标签被对账自动收走（2026-10-22 起不再挂灰字等手关）', () => {
    useNovelStore.setState({ isInitialized: true, novels: [{ id: '17780967523', title: '还在的书' }] } as never);
    renderRow();
    const texts = tabTexts();
    expect(texts[0], '这条作品在库里，还在').toBe('还在的书');
    expect(
      texts,
      '已删对象的标签被对账收走：只剩活标签和功能页（旧版是挂「（已删除）」灰字，用户点了落死页）',
    ).toEqual(['还在的书', 'AI 扫榜/排行榜']);
    expect(document.querySelectorAll('.ds-editor-tab-ghost')).toHaveLength(0);
  });

  it('数据层还没加载完 → 一条都不许标成已删除（刷新头几秒数组本来就是空的）', () => {
    useNovelStore.setState({ isInitialized: false, novels: [] } as never);
    useIncubationStore.setState({ isLoaded: false, projects: [] } as never);
    renderRow();
    expect(document.querySelectorAll('.ds-editor-tab-ghost')).toHaveLength(0);
    expect(tabTexts().join('|')).not.toContain('已删除');
  });

  it('功能页标签永远不是幽灵（它不指向对象）', () => {
    useNovelStore.setState({ isInitialized: true, novels: [] } as never);
    renderRow();
    const market = Array.from(document.querySelectorAll<HTMLElement>('.ds-editor-tab'))
      .find((e) => e.dataset.tabKey === 'page:/market')!;
    expect(market.className).not.toContain('ds-editor-tab-ghost');
    expect(market.querySelector('.ds-editor-tab-label')!.textContent).toBe('AI 扫榜/排行榜');
  });
});

/**
 * 内置浏览器标签的激活与关闭（2026-10-04 用户：「关闭标签页后仍停留在这个页面」）。
 *
 * `/browser/:tabId` 是**故意无主**的地址——`deriveWorkspaceContext` 的 CONTEXT_PATTERNS
 * 没有它（kind 'none'），`pageTabForPath` 的 PAGE_TAB_ITEM_IDS 也没有它（返回 null）。
 * 于是 activeKey 一度恒为 null，`handleClose` 的 `t.key === activeKey` 永假：
 * 标签被删了、路由不动，主区就留下一个标签行已经不承认的孤儿页面。
 *
 * 反例控制在第一条：把 activeKey 的路径兜底去掉，这四条立刻全红。
 */
function BrowserLocationProbe() {
  return <div data-testid="now-path">{useLocation().pathname}</div>;
}

describe('内置浏览器标签关闭后不许留在原页面', () => {
  const seedBrowser = (withNeighbor: boolean) => {
    const s = useEditorTabsStore.getState();
    s.resetTabs();
    s.openTab({ key: 'browser-1', kind: 'browser', id: 'browser-1', path: '/browser/browser-1', title: '新标签页' });
    if (withNeighbor) {
      s.openTab({ key: 'novel:17780967523', kind: 'novel', id: '17780967523', path: '/chapters/17780967523', title: '测试小说_17780967523' });
    }
  };

  const renderBrowser = () =>
    render(
      <MemoryRouter initialEntries={['/browser/browser-1']}>
        <BrowserLocationProbe />
        <EditorTabRow />
      </MemoryRouter>,
    );

  const keys = () => useEditorTabsStore.getState().tabs.map((t) => t.key);
  const nowPath = () => screen.getByTestId('now-path').textContent;

  it('它必须是激活标签（拿不到激活态，关闭时就认不出「这是当前页」）', () => {
    seedBrowser(true);
    renderBrowser();
    const el = document.querySelector<HTMLElement>('.ds-editor-tab[data-tab-key="browser-1"]');
    expect(el, '标签都没渲染出来').not.toBeNull();
    expect(el!.className).toContain('ds-editor-tab-active');
    expect(el!.className).not.toContain('ds-editor-tab-ghost');
  });

  it('关闭当前浏览器标签 → 路由跳到右邻标签，不停在 /browser', () => {
    seedBrowser(true);
    renderBrowser();
    fireEvent.click(screen.getByRole('button', { name: '关闭标签 新标签页' }));
    expect(keys()).toEqual(['novel:17780967523']);
    expect(nowPath(), '标签删了路由没走 = 孤儿页面').toBe('/chapters/17780967523');
  });

  it('它是最后一个标签 → 关掉就回书架，不留孤儿页面', () => {
    seedBrowser(false);
    renderBrowser();
    fireEvent.click(screen.getByRole('button', { name: '关闭标签 新标签页' }));
    expect(keys()).toHaveLength(0);
    expect(nowPath()).toBe('/');
  });

  it('关掉的是别的标签 → 当前页不许被带跑（别修一个坏一个）', () => {
    seedBrowser(true);
    renderBrowser();
    fireEvent.click(screen.getByRole('button', { name: '关闭标签 测试小说_17780967523' }));
    expect(keys()).toEqual(['browser-1']);
    expect(nowPath()).toBe('/browser/browser-1');
  });
});

/**
 * 对象被删 → 幽灵标签自动收走（2026-10-22 用户要求）。
 *
 * 之前的语义是「挂（已删除）灰字等用户手关，点进去落死页再给个返回书架按钮」；
 * 用户明确要的是浏览器/VS Code 同款：标签自动关闭、焦点自动切到下一个标签、
 * 全关完回书架。死页截图（孵化项目不存在）就是这一步缺位的现场。
 */
describe('对象被删自动收走标签', () => {
  const keys = () => useEditorTabsStore.getState().tabs.map((t) => t.key);
  const nowPath = () => screen.getByTestId('now-path').textContent;

  /** seed 两类对象：ip_gone（将被删的孵化项目）+ 17780967523（还活着的作品） */
  const seedGone = () => {
    const s = useEditorTabsStore.getState();
    s.resetTabs();
    s.openTab({ key: 'project:ip_gone', kind: 'project', id: 'ip_gone', path: '/incubate/ip_gone/workspace', title: '被删的项目' });
    s.openTab({ key: 'novel:17780967523', kind: 'novel', id: '17780967523', path: '/chapters/17780967523', title: '测试小说_17780967523' });
  };

  const renderAt = (path: string) =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <BrowserLocationProbe />
        <EditorTabRow />
      </MemoryRouter>,
    );

  it('正看着被删项目的页面 → 标签自动关，路由切到右邻标签', () => {
    seedGone();
    useIncubationStore.setState({ isLoaded: true, projects: [] } as never);
    useNovelStore.setState({ isInitialized: true, novels: [{ id: '17780967523', title: '还在的书' }] } as never);
    renderAt('/incubate/ip_gone/workspace');
    expect(keys(), '幽灵标签必须被自动收走，不能挂灰字等用户手关').toEqual(['novel:17780967523']);
    expect(nowPath(), '用户正看着死页，焦点必须自动切到邻居').toBe('/chapters/17780967523');
  });

  it('被删的是最后一个标签 → 回书架主页，不停在死页', () => {
    const s = useEditorTabsStore.getState();
    s.resetTabs();
    s.openTab({ key: 'project:ip_gone', kind: 'project', id: 'ip_gone', path: '/incubate/ip_gone/workspace', title: '被删的项目' });
    useIncubationStore.setState({ isLoaded: true, projects: [] } as never);
    useNovelStore.setState({ isInitialized: true, novels: [] } as never);
    renderAt('/incubate/ip_gone/workspace');
    expect(keys()).toHaveLength(0);
    expect(nowPath()).toBe('/');
  });

  it('幽灵在后台、正看着别的对象 → 标签收走但路由不许动', () => {
    seedGone();
    useIncubationStore.setState({ isLoaded: true, projects: [] } as never);
    useNovelStore.setState({ isInitialized: true, novels: [{ id: '17780967523', title: '还在的书' }] } as never);
    renderAt('/chapters/17780967523');
    expect(keys()).toEqual(['novel:17780967523']);
    expect(nowPath(), '看的是活对象，后台收标签不该把人带跑').toBe('/chapters/17780967523');
  });

  it('数据层还没加载完 → 一条都不许收（刷新头几秒数组本来就是空的）', () => {
    seedGone();
    useIncubationStore.setState({ isLoaded: false, projects: [] } as never);
    useNovelStore.setState({ isInitialized: false, novels: [] } as never);
    renderAt('/incubate/ip_gone/workspace');
    expect(keys()).toEqual(['project:ip_gone', 'novel:17780967523']);
  });

  it('功能页标签不是对象，永远不被对账收走', () => {
    const s = useEditorTabsStore.getState();
    s.resetTabs();
    s.openTab({ key: 'project:ip_gone', kind: 'project', id: 'ip_gone', path: '/incubate/ip_gone/workspace', title: '被删的项目' });
    s.openTab({ key: 'page:/market', kind: 'page', id: 'market', path: '/market', title: 'AI 扫榜/排行榜' });
    useIncubationStore.setState({ isLoaded: true, projects: [] } as never);
    useNovelStore.setState({ isInitialized: true, novels: [] } as never);
    renderAt('/');
    expect(keys()).toEqual(['page:/market']);
  });
});
