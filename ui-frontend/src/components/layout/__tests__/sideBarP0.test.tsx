// @vitest-environment jsdom
/**
 * T-378 · 侧栏 P0 三条（docs/audit/sidebar-parity.md §方案 P0）
 *
 * P0-1 统一选中态：三处 nav（子入口 / 设置 / 素材）共用 SideNavRow，
 *      选中项 aria-current="page"；竖条上的 2 字微标（shortTitle）已删。
 * P0-2 折叠改 56px rail：折叠**不卸载**，图标数 == 活动项数，点图标可展开。
 * P0-3 侧栏常驻化：workspacePanel 缺省按 show，遍历 registry 每个条目都不消失。
 *
 * 这三条的断言都落在「用户能看见的东西」上：宽度、图标数、aria-current、
 * 侧栏在不在——不查实现内部的状态名。源码断言单独一组（P0-1 的「三处同源」
 * 只能在源码层面区分「共用一份」和「各写一份长得像的」）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import SideBar from '../SideBar';
import { ExplorerHostProvider } from '../ExplorerHost';
import { ACTIVITY_ITEMS } from '@/workspace/activityRegistry';
import { navigationItems } from '@/navigation/navigationRegistry';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

/* 作品树与项目树要读后端；本单只关心「左栏在不在、正文是不是这一组的 nav」 */
vi.mock('../sidebarViews/NovelExplorerView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));

let inspirationState: { items: Array<{ source_type?: string }>; total: number } = { items: [], total: 0 };
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: typeof inspirationState) => unknown) => sel(inspirationState),
}));

function resetLayout() {
  useLayoutStore.setState({
    sideBarCollapsed: false,
    sideBarWidth: SIDEBAR_DEFAULT,
    collapsedSections: {},
  });
}

function renderAt(pathname: string) {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <App>
        <ExplorerHostProvider>
          <SideBar />
        </ExplorerHostProvider>
      </App>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  inspirationState = { items: [], total: 0 };
  resetLayout();
});

/* ============================================================
 * P0-1 · 三处 nav 用同一个渲染器
 * ============================================================ */
const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..');

function readSource(rel: string): string {
  return readFileSync(path.join(SRC, rel), 'utf8');
}

function walk(rel: string, out: string[] = []): string[] {
  for (const entry of readdirSync(path.join(SRC, rel))) {
    const relPath = path.join(rel, entry);
    if (statSync(path.join(SRC, relPath)).isDirectory()) walk(relPath, out);
    else out.push(relPath);
  }
  return out;
}

describe('T-378 P0-1 源码：三处 nav 共用 SideNavRow，微标已删', () => {
  const VIEWS = [
    'components/layout/sidebarViews/EntriesView.tsx',
    'components/layout/sidebarViews/SettingsNavView.tsx',
    'components/layout/sidebarViews/MaterialsNavView.tsx',
  ];

  it.each(VIEWS)('%s 用 SideNavRow 渲染行（不是自己手写 button）', (rel) => {
    const src = readSource(rel);
    expect(src).toContain('SideNavRow');
    // 自己手写 <button className="ds-side-row"> 就是第二份实现，正是本单要收掉的东西
    expect(src).not.toMatch(/<button[^>]*className="ds-side-row/);
  });

  it('SideNavRow 是唯一的行渲染器：选中态用 aria-current="page"', () => {
    const src = readSource('components/layout/sidebarViews/SideNavRow.tsx');
    expect(src).toContain("aria-current={active ? 'page' : undefined}");
    expect(src).toContain('ds-side-nav-row');
  });

  it('整个 src 里搜不到 shortTitle（2 字微标已随竖条一起删除）', () => {
    // 只认代码行：注释里提「删掉了 shortTitle」是说明，不是引用
    const codeLines = (rel: string) =>
      readSource(rel).split('\n').map((line) => line.replace(/^\s*(\*|\/\/|\/\*).*$/, ''));
    const hits = walk('.')
      .filter((rel) => /\.(ts|tsx)$/.test(rel) && !rel.includes('__tests__'))
      .filter((rel) => codeLines(rel).some((line) => line.includes('shortTitle')));
    expect(hits).toEqual([]);
    // 注册表本身也不许再声明这个字段
    expect(ACTIVITY_ITEMS.every((item) => !('shortTitle' in item))).toBe(true);
  });
});

describe('T-378 P0-1 DOM：三处 nav 的当前项都是 aria-current="page"', () => {
  const CASES: Array<[string, string, string]> = [
    // [地址, nav 的无障碍名, 当前项的 data-nav-id]
    ['/market', '子入口', 'market'],
    // T-408：设置左栏压成 5 个分组，页面行落在分组自己的 nav 里
    ['/settings?tab=general', '设置导航', 'settings'],
    ['/inspirations?source=ranking', '素材功能', 'inspiration'],
  ];

  it('子入口列表的每一行都带 ds-side-nav-row（共用渲染器的 DOM 证据）', () => {
    renderAt('/market');
    const rows = Array.from(document.querySelectorAll<HTMLElement>('.ds-side-row'));
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every((row) => row.classList.contains('ds-side-nav-row'))).toBe(true);
  });

  it.each(CASES)('%s：%s 里当前项高亮', (pathname, navLabel, navId) => {
    renderAt(pathname);
    const nav = screen.getByRole('navigation', { name: navLabel });
    /* 只看带 data-nav-id 的行：子项（设置分区 / 灵感来源分类）没有这个属性，
       后代查询因此不会把两份清单加在一起（panelNavSections.test.tsx 踩过同一个坑）。
       T-408 起设置页的页面行住在分组 nav 里，必须按后代查，不能只看直接子节点。 */
    const active = Array.from(nav.querySelectorAll<HTMLElement>('button[aria-current="page"]'))
      .filter((row) => row.hasAttribute('data-nav-id'));
    expect(active.map((row) => row.getAttribute('data-nav-id'))).toEqual([navId]);
  });
});

/* ============================================================
 * P0-2 · 折叠 = 56px rail（不卸载）
 * ============================================================ */
describe('T-378 P0-2 折叠态是 56px 图标 rail', () => {
  it('折叠后 DOM 里侧栏仍是 56px 宽，rail 图标数 == 活动项数（每个都用完整名）', () => {
    useLayoutStore.setState({ sideBarCollapsed: true });
    renderAt('/');

    const rail = document.querySelector<HTMLElement>('aside.ds-side-rail');
    expect(rail).not.toBeNull();
    expect(parseFloat(rail!.style.width)).toBe(56);

    const icons = Array.from(rail!.querySelectorAll<HTMLElement>('nav[aria-label="活动项"] button'));
    expect(icons).toHaveLength(ACTIVITY_ITEMS.length);
    // aria-label 用完整名，不是 2 字微标
    expect(icons.map((btn) => btn.getAttribute('aria-label'))).toEqual(ACTIVITY_ITEMS.map((item) => item.title));
    // 当前页那一项在 rail 上也亮着
    expect(icons.filter((btn) => btn.getAttribute('aria-current') === 'page')).toHaveLength(1);
  });

  it('点 rail 上的图标 ⇒ 不展开，只把选中面板换成那一项（T-469）', () => {
    useLayoutStore.setState({ sideBarCollapsed: true });
    renderAt('/');
    const rail = document.querySelector<HTMLElement>('aside.ds-side-rail')!;
    const marketIcon = rail.querySelector<HTMLElement>('button[aria-label="AI 扫榜/排行榜"]')!;
    fireEvent.click(marketIcon);
    // 折叠态保持：rail 还在，完整侧栏没有凭空长出来
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    expect(document.querySelector('aside.ds-side-rail')).not.toBeNull();
    expect(screen.queryByLabelText('侧边栏')).not.toBeInTheDocument();
  });

  it('rail 顶部那颗是展开入口（折叠态也留一个可点的折叠钮）', () => {
    useLayoutStore.setState({ sideBarCollapsed: true });
    renderAt('/');
    const toggle = screen.getByLabelText('切换主侧栏');
    expect(toggle.closest('.ds-side-rail')).not.toBeNull();
    fireEvent.click(toggle);
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    // 展开态那颗在侧栏头部右端：同一个开关，换了个位置而不是变成两个
    expect(screen.getByLabelText('切换主侧栏').closest('.ds-side-bar-header')).not.toBeNull();
  });

  it('章节树 portal 宿主在折叠态仍然挂着（卸载会让目录盖正文）', () => {
    useLayoutStore.setState({ sideBarCollapsed: true });
    renderAt('/');
    expect(document.querySelector('aside.ds-side-rail [data-testid="explorer-host"]')).not.toBeNull();
  });
});

/* ============================================================
 * P0-2 · <1024 自动折叠
 * ============================================================ */
type Viewport = { resize: (width: number) => void; restore: () => void };

function stubViewport(width: number): Viewport {
  const listeners = new Set<() => void>();
  let current = width;
  const original = window.matchMedia;
  window.matchMedia = ((query: string) => {
    const limit = Number(/max-width:\s*(\d+)px/.exec(query)?.[1] ?? Number.POSITIVE_INFINITY);
    const mql = {
      // matches 必须是**读时求值**：桩对象在 render 时被 hook 抓住，
      // 写成快照属性的话 resize 之后它永远停在初始值，用例就成了假绿。
      get matches() { return current <= limit; },
      media: query,
      onchange: null,
      addEventListener: (_: string, cb: () => void) => { listeners.add(cb); },
      removeEventListener: (_: string, cb: () => void) => { listeners.delete(cb); },
      addListener: (cb: () => void) => { listeners.add(cb); },
      removeListener: (cb: () => void) => { listeners.delete(cb); },
      dispatchEvent: () => false,
    };
    return mql as unknown as MediaQueryList;
  }) as typeof window.matchMedia;
  return {
    resize(next: number) { current = next; listeners.forEach((cb) => cb()); },
    restore() {
      if (original) window.matchMedia = original;
      else Reflect.deleteProperty(window, 'matchMedia');
    },
  };
}

describe('T-378 P0-2 窄屏自动折叠（<1024，本体 columns.ts:23）', () => {
  let vp: Viewport | null = null;

  afterEach(() => {
    vp?.restore();
    vp = null;
    resetLayout();
  });

  it('视口 1000px ⇒ 直接以折叠态渲染（rail 56px）', () => {
    vp = stubViewport(1000);
    renderAt('/');
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    expect(parseFloat(document.querySelector<HTMLElement>('aside.ds-side-rail')!.style.width)).toBe(56);
  });

  it('视口 1280px ⇒ 不自动折叠', () => {
    vp = stubViewport(1280);
    renderAt('/');
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
  });

  it('从宽拖到窄 ⇒ 收起；再拖回宽 ⇒ 不替用户展开（展开始终是用户的选择）', () => {
    vp = stubViewport(1280);
    renderAt('/');
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    vp.resize(900);
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    vp.resize(1440);
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
  });
});

/* ============================================================
 * P0-3 · 侧栏常驻化（根治「点进去就消失」）
 * ============================================================ */
const PAGE_PATHS = navigationItems
  .map((item) => item.path)
  .filter((p): p is string => typeof p === 'string' && p.length > 0);

describe('T-378 P0-3 遍历 registry 每个条目：左栏都在，且不是空的', () => {
  it('registry 里的页面条目不是空清单（否则下面的参数化就是空跑）', () => {
    expect(PAGE_PATHS.length).toBeGreaterThan(10);
  });

  it.each(PAGE_PATHS)('%s：侧栏存在、有头、有正文', (pathname) => {
    const { unmount } = renderAt(pathname);
    const aside = document.querySelector<HTMLElement>('aside.ds-side-bar');
    expect(aside, `${pathname} 的左栏不见了`).not.toBeNull();
    // 非空 = 有头部文字 + 正文里有可点的行/列表（不是一列 260px 的空白）
    expect(aside!.querySelector('.ds-side-bar-header')?.textContent?.trim().length ?? 0).toBeGreaterThan(0);
    expect(aside!.querySelector('.ds-side-bar-body')?.children.length ?? 0).toBeGreaterThan(0);
    unmount();
  });

  it('没有任何活动项声明 workspacePanel: hide（「仍隐藏」的清单为空）', () => {
    // 唯一不出壳侧栏的地址是 /browser/*：它有自己的一套面板（常用网站/书签/历史），
    // 见 SideBar 的 isBrowser 分支与 BrowserSideView，不走 workspacePanel 这根轴。
    expect(ACTIVITY_ITEMS.filter((item) => item.workspacePanel === 'hide')).toEqual([]);
  });

  it.each([
    ['/cover', 'cover', '封面创作'],
    ['/market', 'market', 'AI 扫榜/排行榜'],
    ['/creative/drama', 'drama-workshop', '漫剧工坊'],
  ])('%s：左栏正文换成该组 nav，当前项高亮（原先这三页整条消失）', (pathname, navId, title) => {
    renderAt(pathname);
    const aside = screen.getByLabelText('侧边栏');
    expect(aside.querySelector('.ds-side-bar-header')?.textContent).toContain(title);
    const row = document.querySelector<HTMLElement>(`[data-nav-id="${navId}"]`);
    expect(row).not.toBeNull();
    expect(row).toHaveAttribute('aria-current', 'page');
  });
});
