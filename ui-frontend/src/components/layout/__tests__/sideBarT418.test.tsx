// @vitest-environment jsdom
/**
 * T-418 · 侧栏三修（用户拍板：方案 B 的两行头部 + 最小宽 200 + 恢复折叠入口 + 挤压/层级保护）
 *
 * 为什么要这些断言：
 * a. **头部两行**：单行时标题 + 分段 + 折叠钮的固有宽度是 175.4px，实测侧栏 177 时余量
 *    0.6px；antd Segmented 是 position:relative，窄一点就从左边压住静态的折叠钮
 *    （163 时可见 8.6/22，中心点命中 ant-segmented-item-label）。所以：分段必须独占第二行。
 * b. **折叠钮 28×28 且压在最上层**：命中区不小于 28×28（用户要求），并带 position+z-index
 *    令牌，防日后有人再往头部塞定位元素把它盖回去。
 * c. **作品/孵化折叠入口**：这是 T-408（b23b667）删掉的老机制（headerCollapsed +
 *    「收起 ▴ / ▾ 展开作品 / 孵化」+ compact），T-418 按新头部形状恢复；状态落既有的
 *    collapsedSections['workspace-switch']，刷新后记得。
 * d. **viewOverride 清除**：同一次删除里连带丢掉的 useEffect（老 SideBar.tsx:106-108）。
 *    没有它，切过孵化之后再点回「作品」，侧栏会拿孵化列表冒充作品。
 * e. **历史超窄宽度**：localStorage 里的 177 必须被 merge 的 clamp 纠正成 200。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import SideBar from '../SideBar';
import { SIDEBAR_DEFAULT, SIDEBAR_MIN, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

/* 作品/章节目录要读后端：本单关心的是头部结构、折叠入口与视图分派，不关心列表内容。
   刻意**不**桩 NovelExplorerView —— compact（收起时隐藏作品名与列表）正是要验的行为。 */
vi.mock('../sidebarViews/NovelListView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));
vi.mock('../sidebarViews/EntriesView', () => ({ default: () => <div data-testid="entries-view">入口列表</div> }));

const SWITCH_KEY = 'workspace-switch';

function resetStore() {
  useLayoutStore.setState({
    sideBarCollapsed: false,
    sideBarWidth: SIDEBAR_DEFAULT,
    collapsedSections: {},
  });
}

function renderSideBar(route = '/') {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <App><SideBar /></App>
    </MemoryRouter>,
  );
}

/** 元素是否被某个祖先的 inline display:none 藏起来（作品/孵化两个视图双挂载，不能只看在不在 DOM） */
function hiddenByAncestor(el: Element | null): boolean {
  let node: Element | null = el;
  while (node) {
    if ((node as HTMLElement).style?.display === 'none') return true;
    node = node.parentElement;
  }
  return false;
}

/** 取 CSS 里某条规则的声明体（纯字符串扫描：选择器里的 . [ 之类不做正则转义） */
function cssRuleBody(selector: string): string {
  // 统一换行：仓库 CSS 是 CRLF，选择器跨行时 indexOf('\n') 会落空
  const css = readFileSync(
    path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../design-system/components.css'),
    'utf8',
  ).replace(/\r\n/g, '\n');
  const at = css.indexOf(selector + ' {');
  if (at < 0) return '';
  const start = css.indexOf('{', at) + 1;
  return css.slice(start, css.indexOf('}', start));
}

describe('T-418 侧栏头部两行', () => {
  beforeEach(resetStore);

  it('作品/孵化视图：第一行标题 + 折叠钮，第二行才是分段控件', () => {
    renderSideBar('/');
    const header = document.querySelector('.ds-side-bar-header')!;
    const firstRow = header.querySelector('.ds-side-bar-head-row')!;
    const switchRow = header.querySelector('.ds-side-bar-head-switch')!;

    expect(firstRow).not.toBeNull();
    expect(switchRow).not.toBeNull();
    // 标题与折叠钮都在第一行；分段只在第二行（第一行里不许有 radio）
    expect(firstRow.querySelector('.ds-side-bar-title')?.textContent).toBe('工作区');
    expect(firstRow.contains(screen.getByLabelText('切换主侧栏'))).toBe(true);
    // antd 的 radio 是 input[type=radio]（隐式 role），按可访问性语义查更稳
    expect(within(firstRow as HTMLElement).queryAllByRole('radio')).toHaveLength(0);
    expect(within(switchRow as HTMLElement).getAllByRole('radio')).toHaveLength(2);
  });

  it('不可互换的视图没有第二行（设置/扫榜这类只留一行标题）', () => {
    renderSideBar('/market');
    expect(document.querySelector('.ds-side-bar-head-switch')).toBeNull();
    expect(document.querySelector('.ds-side-bar-head-row')).not.toBeNull();
  });

  it('CSS 契约：折叠钮 28×28 + 层级令牌，头部纵向两行且子项可裁', () => {
    // 折叠钮与切换钮共用一条规则：28×28 命中区 + position/z-index（防未来被定位元素压住）
    const btn = cssRuleBody('.ds-side-bar-collapse,\n.ds-side-bar-switch-toggle');
    expect(btn).toContain('width: 28px');
    expect(btn).toContain('height: 28px');
    expect(btn).toContain('position: relative');
    expect(btn).toContain('z-index: var(--ds-z-base)');
    // 头部是纵向两行，第一行主体不再把溢出的子项画到行外（那是压盖折叠钮的真因）
    expect(cssRuleBody('.ds-side-bar-header')).toContain('flex-direction: column');
    const headMain = cssRuleBody('.ds-side-bar-head-main');
    expect(headMain).toContain('overflow: hidden');
    expect(headMain).toContain('min-width: 0');
    // 第二行的分段自己也不许溢出
    expect(cssRuleBody('.ds-side-bar-head-switch .ant-segmented')).toContain('max-width: 100%');
  });
});

describe('T-418 作品/孵化切换行可收起（恢复 T-408 之前的老入口）', () => {
  beforeEach(resetStore);

  it('收起：第二行消失、作品列表与作品名收走、章节段保留；再点展开恢复', () => {
    renderSideBar('/');
    expect(screen.getByTestId('novel-list')).toBeInTheDocument();

    const collapse = screen.getByLabelText('收起作品/孵化切换');
    expect(collapse).toHaveAttribute('aria-expanded', 'true');
    // 命中区落在第一行（与折叠钮同一行），不是藏在正文里
    expect(collapse.closest('.ds-side-bar-head-row')).not.toBeNull();

    fireEvent.click(collapse);
    expect(useLayoutStore.getState().collapsedSections[SWITCH_KEY]).toBe(true);
    expect(document.querySelector('.ds-side-bar-head-switch')).toBeNull();
    // 老行为：compact 收起「作品名 + 作品列表」
    expect(screen.queryByTestId('novel-list')).toBeNull();
    // 章节目录必须继续在（它是 portal 宿主，收起不等于卸载）
    expect(screen.getByText(/章节部分/)).toBeInTheDocument();

    const expand = screen.getByLabelText('展开作品/孵化切换');
    expect(expand).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(expand);
    expect(useLayoutStore.getState().collapsedSections[SWITCH_KEY]).toBe(false);
    expect(screen.getByTestId('novel-list')).toBeInTheDocument();
    expect(document.querySelector('.ds-side-bar-head-switch')).not.toBeNull();
  });

  it('刷新后仍记得：持久化里已经是收起态时首帧就是收起态', () => {
    useLayoutStore.setState({ collapsedSections: { [SWITCH_KEY]: true } });
    renderSideBar('/');
    expect(document.querySelector('.ds-side-bar-head-switch')).toBeNull();
    expect(screen.queryByTestId('novel-list')).toBeNull();
    expect(screen.getByLabelText('展开作品/孵化切换')).toHaveAttribute('aria-expanded', 'false');
  });

  it('不可互换的视图没有这颗钮（扫榜/设置不该出现作品/孵化开关）', () => {
    renderSideBar('/market');
    expect(screen.queryByLabelText('收起作品/孵化切换')).toBeNull();
    expect(screen.queryByLabelText('展开作品/孵化切换')).toBeNull();
  });
});

describe('T-418 活动项变化即清除 作品/孵化 override', () => {
  beforeEach(resetStore);

  it('切到孵化 → 去素材 → 再点回作品：侧栏回到作品列表，不拿孵化列表冒充', () => {
    renderSideBar('/');
    // 1) 侧栏内切到孵化（导航到 /incubate，override = projects）
    fireEvent.click(screen.getByRole('radio', { name: '孵化' }));
    expect(hiddenByAncestor(screen.queryByTestId('project-list'))).toBe(false);

    // 2) 换活动项（素材与灵感）：override 必须在这一步被清掉
    fireEvent.click(screen.getByLabelText('素材与灵感'));

    // 3) 点回作品
    fireEvent.click(screen.getByLabelText('作品'));
    expect(hiddenByAncestor(screen.queryByTestId('novel-list'))).toBe(false);
    expect(hiddenByAncestor(screen.queryByTestId('project-list'))).toBe(true);
  });
});

describe('T-418 侧栏最小宽 200 与持久化 clamp', () => {
  beforeEach(() => {
    localStorage.clear();
    resetStore();
  });

  it('SIDEBAR_MIN 是 200', () => {
    expect(SIDEBAR_MIN).toBe(200);
    // setter 同口径：拖到 50 也会被夹回下限
    useLayoutStore.getState().setSideBarWidth(50);
    expect(useLayoutStore.getState().sideBarWidth).toBe(200);
  });

  it('localStorage 里 177 这类历史值，rehydrate 后是 200', async () => {
    localStorage.setItem(
      'lizuihaoshi-layout-v1',
      JSON.stringify({
        state: { sideBarWidth: 177, sideBarCollapsed: false, collapsedSections: {}, explorerNovelsHeight: null },
        version: 0,
      }),
    );
    await (useLayoutStore as unknown as { persist: { rehydrate: () => Promise<void> | void } })
      .persist.rehydrate();
    expect(useLayoutStore.getState().sideBarWidth).toBe(200);
  });
});
