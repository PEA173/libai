// @vitest-environment jsdom
/**
 * T-408 · 侧栏四条（docs/audit/sidebar-parity.md P1-1 / P1-2 / P2-1 / P2-2）
 *
 * a. **只有一套图标列**：源码里不再有 ds-activity-bar（竖条已删），DOM 里只有
 *    一个面板导航；折叠态它就是 rail——两套图标列不可能同时出现。
 * b. **折叠态 56px rail 图标数 == 活动项数**（沿用 T-378 的断言）。
 * c. **侧栏头唯一**：所有视图共用 SideBarHeader（源码 + 参数化 3 例：
 *    子入口 / 设置分组 / 素材功能）。
 * e. **恒空 tree 档不渲染**：整块已删（分支 + 宿主 + provider），任何页面都没有 role=tree。
 * f. **遍历 navigationRegistry 每个条目** ⇒ 侧栏仍在、头部有字、正文有子节点（T-378 根治断言）。
 *
 * 断言只落在「用户能看见的东西」+ 源码级「共用一份而不是各写一份」上。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import SideBar from '../SideBar';
import { ExplorerHostProvider } from '../ExplorerHost';
import { ACTIVITY_ITEMS } from '@/workspace/activityRegistry';
import { navigationItems } from '@/navigation/navigationRegistry';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const navigate = vi.fn();
vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return { ...actual, useNavigate: () => navigate };
});

/* 作品树 / 项目树要读后端：本单只关心「列在不在、正文有没有东西」 */
vi.mock('../sidebarViews/NovelExplorerView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));

let inspirationState: { items: Array<{ source_type?: string }>; total: number } = { items: [], total: 0 };
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: typeof inspirationState) => unknown) => sel(inspirationState),
}));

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

/** 只看代码行：注释里写「原先那条竖条已删」是说明，不是引用 */
function codeOnly(rel: string): string {
  return readSource(rel)
    .split('\n')
    .filter((line) => !/^\s*(\*|\/\/|\/\*)/.test(line))
    .join('\n');
}

function resetLayout() {
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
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
  navigate.mockClear();
  resetLayout();
});

/* ============================================================
 * a. 只有一套图标列
 * ============================================================ */
describe('T-408 a. 全仓只有一套图标列（活动栏已并入侧栏）', () => {
  it('源码里没有任何 ds-activity-bar 类使用（竖条组件与其样式一起删除）', () => {
    const hits = walk('.')
      .filter((rel) => /\.(ts|tsx|css)$/.test(rel))
      // 用例文件自己会提到这个名字（它就是被断言的对象），不算「还在用」
      .filter((rel) => !rel.includes('__tests__'))
      .filter((rel) => codeOnly(rel).includes('ds-activity-bar'));
    expect(hits).toEqual([]);
  });

  it('ActivityBar 组件文件已不存在（不是留着不用）', () => {
    expect(existsSync(path.join(SRC, 'components/layout/ActivityBar.tsx'))).toBe(false);
  });

  it('展开态：DOM 里只有一个面板导航，面板行数与活动项数一致（glyph + 完整名）', () => {
    renderAt('/market');
    const navs = Array.from(document.querySelectorAll<HTMLElement>('nav[aria-label="活动项"]'));
    expect(navs).toHaveLength(1);
    const rows = Array.from(navs[0].querySelectorAll<HTMLElement>('button'));
    expect(rows.map((row) => row.getAttribute('aria-label'))).toEqual(ACTIVITY_ITEMS.map((item) => item.title));
    // 完整名而不是 2 字微标：每行都有一段可见文字
    for (const row of rows) {
      expect(row.textContent?.trim().length ?? 0).toBeGreaterThan(0);
    }
  });

  it('面板行在侧栏列内（不是另一根竖条）：它的祖先就是 aside.ds-side-bar', () => {
    renderAt('/market');
    const nav = document.querySelector<HTMLElement>('nav[aria-label="活动项"]');
    expect(nav?.closest('aside.ds-side-bar')).not.toBeNull();
  });

  it('当前项仍是 aria-current="page"，无主地址一个都不亮（语义与 T-378 一致）', () => {
    const market = renderAt('/market');
    // 只看面板导航：正文里那些「子入口」行也有自己的 aria-current（那是页面级高亮）
    const panelActive = () => Array.from(
      document.querySelectorAll<HTMLElement>('nav[aria-label="活动项"] button[aria-current="page"]'),
    );
    expect(panelActive()).toHaveLength(1);
    expect(panelActive()[0].getAttribute('data-activity-id')).toBe('market');
    market.unmount();
    renderAt('/404');
    expect(panelActive()).toHaveLength(0);
  });
});

/* ============================================================
 * b. 折叠态 56px rail
 * ============================================================ */
describe('T-408 b. 折叠态仍是 56px rail，图标数 == 活动项数', () => {
  it('rail 宽 56，图标数 == ACTIVITY_ITEMS.length，且只有这一套图标', () => {
    useLayoutStore.setState({ sideBarCollapsed: true });
    renderAt('/');
    const rail = document.querySelector<HTMLElement>('aside.ds-side-rail');
    expect(rail).not.toBeNull();
    expect(parseFloat(rail!.style.width)).toBe(56);
    const icons = Array.from(rail!.querySelectorAll<HTMLElement>('nav[aria-label="活动项"] button'));
    expect(icons).toHaveLength(ACTIVITY_ITEMS.length);
    // 折叠态只有 rail 这一套：面板列表不在了
    expect(document.querySelectorAll('nav[aria-label="活动项"]')).toHaveLength(1);
    expect(document.querySelector('.ds-side-panel-list')).toBeNull();
  });

  it('rail 上点图标 ⇒ 只切选中面板，保持折叠（T-469 · 本体 SidebarRoot.tsx:76-80 只 selectPanel）', () => {
    useLayoutStore.setState({ sideBarCollapsed: true });
    renderAt('/');
    const rail = document.querySelector<HTMLElement>('aside.ds-side-rail')!;
    fireEvent.click(rail.querySelector<HTMLElement>('button[aria-label="AI 扫榜/排行榜"]')!);
    // 折叠态没被点开：图标列原地不动
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    expect(document.querySelector('aside.ds-side-rail')).not.toBeNull();
    expect(navigate).toHaveBeenCalledWith('/market');
  });
});

/* ============================================================
 * c. 侧栏头唯一
 * ============================================================ */
describe('T-408 c. 三处视图共用同一个侧栏头组件', () => {
  it('源码：SideBar 只渲染一次 SideBarHeader，视图文件不许自己画头', () => {
    const sideBar = readSource('components/layout/SideBar.tsx');
    expect(sideBar.split('<SideBarHeader').length - 1).toBe(1);
    for (const view of [
      'components/layout/sidebarViews/EntriesView.tsx',
      'components/layout/sidebarViews/SettingsNavView.tsx',
      'components/layout/sidebarViews/MaterialsNavView.tsx',
    ]) {
      const src = readSource(view);
      expect(src, view).not.toContain('ds-side-bar-header');
      expect(src, view).not.toContain('SideBarHeader');
    }
  });

  it('源码：头部的折叠钮只有一处实现（SideBarHeader）', () => {
    const hits = walk('components/layout')
      .filter((rel) => /\.tsx$/.test(rel) && !rel.includes('__tests__'))
      .filter((rel) => codeOnly(rel).includes('ds-side-bar-collapse'));
    expect(hits).toEqual([path.join('components', 'layout', 'SideBarHeader.tsx')]);
  });

  const CASES: Array<[string, string]> = [
    // [地址, 这一处视图的名字（正文类型：entries / settings-nav / materials-nav）]
    ['/cover', '子入口'],
    ['/settings', '设置分组'],
    ['/inspirations', '素材功能'],
  ];

  it.each(CASES)('%s（%s）：渲染的是同一个头部组件，标题有字、折叠钮在右端', (pathname, kind) => {
    renderAt(pathname);
    const header = document.querySelector<HTMLElement>('[data-side-header="true"]');
    expect(header, kind).not.toBeNull();
    expect(header!.querySelector('[data-side-header-title="true"]')?.textContent?.trim().length ?? 0)
      .toBeGreaterThan(0);
    const toggle = header!.querySelector<HTMLElement>('button[aria-label="切换主侧栏"]');
    expect(toggle).not.toBeNull();
    // 整壳只有这一颗折叠钮（顶栏那颗在 T-378 已撤）
    expect(screen.getAllByLabelText('切换主侧栏')).toHaveLength(1);
  });
});

/* ============================================================
 * 面板行点击语义（P1-2 验收：点已选面板不再折叠）
 * ============================================================ */
describe('T-408 P1-2 面板行点击语义', () => {
  it('点未选中的面板行 ⇒ 导航到它的入口页', () => {
    renderAt('/');
    fireEvent.click(screen.getByLabelText('AI 扫榜/排行榜'));
    expect(navigate).toHaveBeenCalledWith('/market');
  });

  it('点当前已选中的面板行 ⇒ 不导航、也不折叠侧栏（折叠只走头部折叠钮）', () => {
    renderAt('/market');
    fireEvent.click(screen.getByLabelText('AI 扫榜/排行榜'));
    expect(navigate).not.toHaveBeenCalled();
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
  });
});

/* ============================================================
 * e. 恒空 tree 档已删
 * ============================================================ */
describe('T-408 e. 恒空的 tree 档整块删除（能用的才展示）', () => {
  it('源码：SideBar 里没有 tree 分支、没有树宿主导入', () => {
    const sideBar = codeOnly('components/layout/SideBar.tsx');
    expect(sideBar).not.toContain("case 'tree'");
    expect(sideBar).not.toContain('WorkspaceTreeHost');
    expect(sideBar).not.toContain('useWorkspaceTree');
    expect(sideBar).not.toContain('useTreeExpansion');
  });

  it('源码：树宿主 / 空 provider / 展开记忆一并删除，注册表不再有 tree 键', () => {
    expect(existsSync(path.join(SRC, 'components/layout/WorkspaceTreeHost.tsx'))).toBe(false);
    expect(existsSync(path.join(SRC, 'hooks/useWorkspaceTree.ts'))).toBe(false);
    expect(codeOnly('workspace/activityRegistry.tsx')).not.toContain("| 'tree'");
  });

  it('DOM：任何页面的侧栏正文里都没有一棵树（也没有「建第一个」那种空态引导）', () => {
    for (const item of ACTIVITY_ITEMS) {
      const pathname = item.defaultPath ?? item.pathPrefixes[0];
      const { unmount } = renderAt(pathname);
      expect(document.querySelector('[role="tree"]'), pathname).toBeNull();
      expect(screen.queryByText(/新建第一个|暂无节点/), pathname).toBeNull();
      unmount();
    }
  });
});

/* ============================================================
 * f. 遍历 registry：侧栏还在、头部有字、正文有子节点
 * ============================================================ */
const PAGE_PATHS = navigationItems
  .map((item) => item.path)
  .filter((p): p is string => typeof p === 'string' && p.length > 0);

describe('T-408 f. 遍历 navigationRegistry 每个条目：列还在、头有字、正文有子节点', () => {
  it('registry 里的页面条目不是空清单（否则下面就是空跑）', () => {
    expect(PAGE_PATHS.length).toBeGreaterThan(10);
  });

  it.each(PAGE_PATHS)('%s：侧栏存在 + 头部有字 + 正文非空', (pathname) => {
    const { unmount } = renderAt(pathname);
    const aside = document.querySelector<HTMLElement>('aside.ds-side-bar');
    expect(aside, `${pathname} 的侧栏不见了`).not.toBeNull();
    expect(aside!.querySelector('[data-side-header-title="true"]')?.textContent?.trim().length ?? 0)
      .toBeGreaterThan(0);
    expect(aside!.querySelector('.ds-side-bar-body')?.children.length ?? 0).toBeGreaterThan(0);
    // 面板行常驻：无论哪一页，左侧都还有完整的 7 个入口
    expect(aside!.querySelectorAll('.ds-side-panel-item')).toHaveLength(ACTIVITY_ITEMS.length);
    unmount();
  });
});
