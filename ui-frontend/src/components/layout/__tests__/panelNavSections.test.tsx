// @vitest-environment jsdom
/**
 * T-368 左栏导航（素材 / 设置）——防漏与「点进去别消失」的回归网。
 *
 * 用户连报三次，这一份把三件事钉死：
 * ① **清单不漏**：左栏「功能/页面」集合 == navigationRegistry 里落在该活动项前缀内的条目集合。
 *    测试自己写一遍前缀过滤，再和组件渲染出来的比——不是拿组件的函数算完自证；
 *    另外再压一份字面集合，防止「规则被改宽/改窄」时集合悄悄搬家。
 * ② **点进去不消失**：清单里每一条的 path 都要有面板，且该条处于选中态（aria-current）。
 *    这正是用户第三次报的障：「进入后左侧栏就没了，只能按返回键」。
 * ③ **同名只出现一次**：手机访问 / 插件在「页面」和「系统设置分区」里本来都有，
 *    规则是页面项优先（真实路由），分区那一行隐去。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from 'antd';
import SideBar from '../SideBar';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';
import { ACTIVITY_ITEMS } from '@/workspace/activityRegistry';
import { navigationItems } from '@/navigation/navigationRegistry';
import { SETTINGS_SECTIONS, SETTINGS_TAB_KEYS } from '@/views/settings/settingsNav';
import { SETTINGS_SECTION_REPRESENTED_BY } from '@/views/settings/settingsNavGroups';
import { SOURCE_FILTERS } from '@/views/inspiration/inspirationSources';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

// 侧栏正文的其它视图各拉一堆 store/api；本文件只关心导航两节，把它们换成哨兵
vi.mock('../sidebarViews/NovelExplorerView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));
vi.mock('../sidebarViews/EntriesView', () => ({ default: () => <div data-testid="entries-view">入口列表</div> }));

/* 素材左栏要读灵感箱的 items/total（计数只在整份列表都在手上时才给） */
let inspirationState: { items: Array<{ source_type?: string }>; total: number } = { items: [], total: 0 };
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: typeof inspirationState) => unknown) => sel(inspirationState),
}));

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="path">{location.pathname + location.search}</div>;
}

function renderAt(path: string) {
  useLayoutStore.setState({
    sideBarCollapsed: false,
    sideBarWidth: SIDEBAR_DEFAULT,
    collapsedSections: {},
  });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App>
        <SideBar />
        <LocationProbe />
      </App>
    </MemoryRouter>,
  );
}

/** 测试自己的前缀过滤（与组件实现无关，才能抓到组件漏项） */
function registryPagesUnder(activityId: string) {
  const item = ACTIVITY_ITEMS.find((i) => i.id === activityId);
  if (!item) throw new Error(`活动项不存在：${activityId}`);
  return navigationItems.filter((n) => {
    const path = n.path;
    if (!path) return false;
    return item.pathPrefixes.some((p) => path === p || path.startsWith(`${p}/`));
  });
}

function navByName(ariaLabel: string): HTMLElement {
  return screen.getByRole('navigation', { name: ariaLabel });
}

/**
 * 本列表**自己的**行（直接子节点里的按钮）。
 *
 * 为什么不用 within(nav).getAllByRole('button')：左栏是树，父行（灵感暂存箱 / 系统设置）
 * 的子树里挂着**另一个**导航（灵感来源分类 / 设置分区），而这个导航在 DOM 上是外层
 * 列表的后代。用后代查询数行，数到的是两份清单的和（实测 12 = 4 个功能项 + 8 条来源），
 * 「功能 == registry 派生集合」于是永远差着子项那一截——**是这条度量写错了对象，
 * 不是清单漏了项**。子项有没有混进功能列表，由下面单独的两条「自身行不带 data-source」
 * 断言钉死（改宽这条 helper 不会放过任何真漏项：漏项 / 混项都还是红的）。
 */
function ownRows(ariaLabel: string): HTMLElement[] {
  return Array.from(navByName(ariaLabel).querySelectorAll<HTMLElement>(':scope > button'));
}

function rowIds(ariaLabel: string): string[] {
  return ownRows(ariaLabel).map((b) => b.getAttribute('data-nav-id') ?? '');
}

/** 行的可见文字（去图标后的标题），用来按用户口中的名字断言 */
function rowLabels(ariaLabel: string): string[] {
  return ownRows(ariaLabel).map((b) => (b.textContent ?? '').trim());
}

/** 集合比较：顺序由活动项的 itemIds 决定（意图顺序），集合相等才是防漏的判据 */
function sorted(ids: string[]): string[] {
  return [...ids].sort();
}

/**
 * 设置左栏（T-408 · P2-1）压成了 5 个分组：一级只留 5 行，页面与分区落在
 * **分组自己的 nav** 里，收起时不渲染。所以凡是要数「设置族入口」的断言，
 * 先分组全展开再数——不展开就数，得到的是 5，那条用例会变成假绿。
 */
function expandSettingsGroups(): HTMLElement {
  const nav = navByName('设置导航');
  for (const row of Array.from(nav.querySelectorAll<HTMLElement>(':scope > button'))) {
    if (row.getAttribute('aria-expanded') === 'false') fireEvent.click(row);
  }
  return nav;
}

function settingsNavButtons(): HTMLElement[] {
  return Array.from(expandSettingsGroups().querySelectorAll<HTMLElement>('button'));
}

/** 展开后设置族里的**页面**行 id（registry 派生那批；分组行本身也是 data-nav-id，要排掉） */
function settingPageIds(): string[] {
  return Array.from(expandSettingsGroups().querySelectorAll<HTMLElement>('button[data-nav-id]'))
    .map((b) => b.getAttribute('data-nav-id') ?? '')
    .filter((id) => !id.startsWith('group-'));
}

/** 展开后设置族里的**分区**行 key（?tab= 那批） */
function settingTabKeys(): string[] {
  return Array.from(expandSettingsGroups().querySelectorAll<HTMLElement>('button[data-tab-key]'))
    .map((b) => b.getAttribute('data-tab-key') ?? '');
}

beforeEach(() => {
  // 左栏父节点的展开状态记在 localStorage：用例之间必须互不串味
  window.localStorage.clear();
  inspirationState = { items: [], total: 0 };
});

describe('T-368 ① 设置左栏「页面」：集合相等（registry 派生）', () => {
  it('渲染集合 == registry 里落在设置管辖前缀内的条目集合', () => {
    renderAt('/settings');
    const pageIds = registryPagesUnder('system').map((n) => n.id);
    expect(sorted(settingPageIds())).toEqual(sorted(pageIds));
  });

  it('再压一份字面集合：模型配置/技能管理/插件/本地推理引擎/手机访问/历史对话/系统设置 一条不许少', () => {
    renderAt('/settings');
    expect(new Set(settingPageIds())).toEqual(
      new Set(['models', 'skills', 'plugins', 'local-engine', 'mobile-sync', 'history', 'settings']),
    );
  });

  it('左栏不再显示作品列表（那是「作品」组的面板，不属于设置）', () => {
    renderAt('/settings');
    expect(screen.queryByTestId('novel-list')).toBeNull();
    expect(screen.queryByTestId('project-list')).toBeNull();
    expect(screen.queryByTestId('entries-view')).toBeNull();
  });
});

describe('T-368 ② 素材左栏「功能」：集合相等（registry 派生）', () => {
  it('渲染集合 == registry 里落在素材管辖前缀内的条目集合', () => {
    renderAt('/inspirations');
    const pageIds = registryPagesUnder('materials').map((n) => n.id);
    expect(sorted(rowIds('素材功能'))).toEqual(sorted(pageIds));
  });

  it('字面集合：灵感暂存箱 / 学习引擎 / 熔书库 / 梗库（用户点名的三项都在）', () => {
    renderAt('/inspirations');
    expect(new Set(rowIds('素材功能'))).toEqual(
      new Set(['inspiration', 'meme3', 'melt', 'learning']),
    );
  });

  it('素材左栏只放素材自己的分类：来源筛选（全部来源/我的灵感/阅读收藏…）一条都不许混进「功能」', () => {
    renderAt('/inspirations');
    // 来源行的机器可读标记：素材功能列表里一条都不该有
    expect(ownRows('素材功能').filter((b) => b.hasAttribute('data-source'))).toHaveLength(0);
    const labels = rowLabels('素材功能');
    for (const sourceLabel of ['全部来源', '我的灵感', '阅读收藏', 'AI-Reader 分析', '来自作品']) {
      expect(labels.some((l) => l.includes(sourceLabel)), sourceLabel).toBe(false);
    }
    // 用户点名的三项必须在「功能」里（按名字，比 id 更贴近用户看到的东西）
    for (const title of ['学习引擎', '梗库', '熔书库']) {
      expect(labels.some((l) => l.includes(title)), title).toBe(true);
    }
    // 素材页上没有设置那份导航（两处清单各归各页）
    expect(screen.queryByRole('navigation', { name: '设置相关页面' })).toBeNull();
  });

  it('同组其它页面（/meme3、/melt、/learning）左栏给的是同一份清单', () => {
    const first = renderAt('/inspirations');
    const baseline = rowIds('素材功能');
    first.unmount();
    for (const path of ['/meme3', '/melt', '/learning']) {
      const { unmount } = renderAt(path);
      expect(rowIds('素材功能'), path).toEqual(baseline);
      unmount();
    }
  });
});

describe('T-368 ③ 点进功能项后左栏仍在，且当前项高亮（参数化，漏一个就红）', () => {
  const cases = [
    ...registryPagesUnder('system').map((n) => ({ group: '设置', nav: '设置导航', id: n.id, path: n.path as string })),
    ...registryPagesUnder('materials').map((n) => ({ group: '素材', nav: '素材功能', id: n.id, path: n.path as string })),
  ];

  it.each(cases.map((c) => [c.group + ' ' + c.id, c.nav, c.id, c.path]))(
    '%s 页：面板存在 + 当前项 aria-current',
    (_label, navName, id, path) => {
      const { unmount } = renderAt(path);
      expect(screen.getByLabelText('侧边栏'), `${path} 该有左栏`).toBeInTheDocument();
      // 设置族要先展开分组才拿得到页面行（一级只有 5 行）
      const nav = navName === '设置导航'
        ? expandSettingsGroups()
        : screen.getByRole('navigation', { name: navName });
      const row = Array.from(nav.querySelectorAll<HTMLElement>('button'))
        .find((b) => b.getAttribute('data-nav-id') === id);
      expect(row, `${path} 的左栏里该有 ${id}`).toBeTruthy();
      expect(row).toHaveAttribute('aria-current', 'page');
      unmount();
    },
  );

  it('从功能项跳到另一项：路径变了，面板还在（不会掉回「没有侧栏」）', () => {
    renderAt('/settings');
    const nav = expandSettingsGroups();
    const modelRow = Array.from(nav.querySelectorAll<HTMLElement>('button'))
      .find((b) => b.getAttribute('data-nav-id') === 'models');
    fireEvent.click(modelRow as HTMLElement);
    expect(screen.getByTestId('path').textContent).toBe('/ai/models');
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
    expect(modelRow).toHaveAttribute('aria-current', 'page');
  });
});

describe('T-368 ④ 系统设置分区：点一条 ⇒ URL 带 ?tab= 且该条高亮', () => {
  it('分区集合 == SETTINGS_SECTIONS 减去「由页面代表」的那几条', () => {
    renderAt('/settings');
    // T-408：由页面代表的分区（通用/手机访问/插件）不再单独出行，规则写在数据里
    const expected = SETTINGS_SECTIONS
      .filter((s) => !SETTINGS_SECTION_REPRESENTED_BY[s.key])
      .map((s) => s.key);
    // 顺序由分组顺序决定（不是 SETTINGS_SECTIONS 的原序），集合相等才是防漏判据
    expect(sorted(settingTabKeys())).toEqual(sorted(expected));
    // SETTINGS_TAB_KEYS 与分区清单同源（同一条都不许凭空多/少）
    expect(SETTINGS_SECTIONS.every((s) => SETTINGS_TAB_KEYS.includes(s.key))).toBe(true);
  });

  it.each(SETTINGS_SECTIONS.map((s) => [s.label, s.key]))(
    '点「%s」⇒ /settings?tab=%s 且该条 aria-current',
    (_label, key) => {
      renderAt('/settings');
      expandSettingsGroups();
      const rows = Array.from(settingsNavButtons());
      const row = rows.find((b) => b.getAttribute('data-tab-key') === key);
      if (!row) return; // 由页面代表的分区（通用/手机访问/插件）走页面项，见下一条
      fireEvent.click(row);
      expect(screen.getByTestId('path').textContent).toBe(`/settings?tab=${key}`);
      expect(row).toHaveAttribute('aria-current', 'page');
    },
  );

  it('同名项只出现一次：手机访问 / 插件 只在「页面」里，分区里不再重复', () => {
    renderAt('/settings');
    expect(settingTabKeys()).not.toContain('mobile');
    expect(settingTabKeys()).not.toContain('plugins');
    expect(settingPageIds()).toContain('mobile-sync');
    expect(settingPageIds()).toContain('plugins');
  });

  it('深链 /settings?tab=agent_security ⇒ 对应分区高亮', () => {
    renderAt('/settings?tab=agent_security');
    expandSettingsGroups();
    const row = Array.from(settingsNavButtons()).find((b) => b.getAttribute('data-tab-key') === 'agent_security');
    expect(row).toHaveAttribute('aria-current', 'page');
  });
});

describe('T-368 ⑤ 素材「来源」只属于灵感暂存箱', () => {
  it('/inspirations：来源一节 = SOURCE_FILTERS（与主区下拉同源），点一条写进 ?source=', () => {
    renderAt('/inspirations');
    const nav = screen.getByRole('navigation', { name: '灵感来源分类' });
    const rows = within(nav).getAllByRole('button');
    expect(rows).toHaveLength(SOURCE_FILTERS.length);
    const ranking = rows.find((b) => b.textContent?.includes('AI扫榜对标')) as HTMLElement;
    fireEvent.click(ranking);
    expect(screen.getByTestId('path').textContent).toBe('/inspirations?source=ranking');
    expect(ranking).toHaveAttribute('aria-current', 'page');
  });

  it('/meme3、/melt、/learning 上没有来源一节（那是灵感暂存箱的维度，不许挂到别人头上）', () => {
    for (const path of ['/meme3', '/melt', '/learning']) {
      const { unmount } = renderAt(path);
      expect(screen.queryByRole('navigation', { name: '灵感来源分类' }), path).toBeNull();
      // 连行都不许有：整个左栏里一条 data-source 都没有（不只看那个导航标签在不在）
      expect(screen.getByLabelText('侧边栏').querySelectorAll('[data-source]'), path).toHaveLength(0);
      unmount();
    }
  });

  it('计数只在整份列表都在手上时才给：items 少于 total 时一个数字都不出', () => {
    inspirationState = { items: [{ source_type: 'ranking' }, { source_type: 'ranking' }], total: 2 };
    const first = renderAt('/inspirations');
    const nav = screen.getByRole('navigation', { name: '灵感来源分类' });
    expect(within(nav).getByText('2')).toBeInTheDocument();
    first.unmount();

    inspirationState = { items: [{ source_type: 'ranking' }], total: 500 };
    const second = renderAt('/inspirations');
    const nav2 = screen.getByRole('navigation', { name: '灵感来源分类' });
    expect(within(nav2).queryByText('1')).toBeNull();
    second.unmount();
  });
});

describe('T-368 ⑥ 回归：作品/孵化左栏没变', () => {
  it('书架与孵化仍是作品列表 / 项目列表', () => {
    const shelf = renderAt('/');
    expect(screen.getByTestId('novel-list')).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: '设置导航' })).toBeNull();
    shelf.unmount();
    const incubate = renderAt('/incubate');
    expect(screen.getByTestId('project-list')).toBeInTheDocument();
    incubate.unmount();
  });

  it('作品/孵化会永远保持这类面板：不写 panelPaths 的活动项，整组页面都出', () => {
    for (const id of ['novels', 'incubation']) {
      const item = ACTIVITY_ITEMS.find((i) => i.id === id);
      expect(item?.panelPaths, id).toBeUndefined();
      expect(item?.workspacePanel, id).toBe('show');
    }
  });
});
