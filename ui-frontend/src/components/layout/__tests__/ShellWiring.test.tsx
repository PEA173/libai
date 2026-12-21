// @vitest-environment jsdom
/**
 * 外壳接线的几条基本契约。
 * 浮层导航被撤掉后没有第二套入口兜底，所以「壳里真的有活动栏和侧栏」
 * 以及「children 没被吞掉」必须钉住——后者是加壳最容易出的事故：
 * 新层把页面挤没，测试若不显式渲染一个哨兵节点就发现不了。
 * 布局开关的落点也在这里钉：VS Code 实测它长在标题栏右侧工具区。
 *
 * 编辑区两行的落点（面包屑/页面动作宿主各在哪一行）与状态栏的左右分组同样在这里钉：
 * 这三处都是按本机实测的可访问性树摆的，凭印象重构时最容易放回去。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import type { ReactNode } from 'react';
import MainLayout from '@/layouts/MainLayout';
import { AliveScope, KeepAlive } from 'react-activation';
import { ToolbarActions, publishActionsHost } from '@/components/layout/WorkbenchToolbar';
import { useNovelStore } from '@/stores/useNovelStore';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const settingsState = {
  theme: 'dark', toggleTheme: vi.fn(), currentModelId: 'm1', models: [], currentModel: null,
  isReady: false, setCurrentModel: vi.fn(), modelConnectionStatus: {}, modelConnectionErrors: {},
  modelLatency: {}, setModelConnectionStatus: vi.fn(), fetchModels: vi.fn().mockResolvedValue(undefined),
};
vi.mock('@/stores/useSettingsStore', () => ({
  useSettingsStore: (sel?: unknown) => (typeof sel === 'function' ? sel(settingsState) : settingsState),
}));
// 后端状态灯要在四个取值上各有一句人话，所以这里让它可被用例改写
// （引用发生在渲染时的内层箭头里，不受 vi.mock 提升影响）
const connState = { cloudStatus: null as string | null };
vi.mock('@/stores/useConnectionStore', () => ({
  useConnectionStore: (sel?: unknown) => {
    const s = {
      isOnline: true, startHeartbeat: vi.fn(), stopHeartbeat: vi.fn(), retryConnection: vi.fn(),
      localStatus: null, localVram: null, cloudStatus: connState.cloudStatus,
    };
    return typeof sel === 'function' ? sel(s) : s;
  },
}));
vi.mock('@/stores/useInspirationBoxStore', () => ({
  useInspirationBoxStore: (sel: (s: { total: number; fetchList: () => void }) => unknown) => sel({ total: 0, fetchList: vi.fn() }),
}));
vi.mock('@/stores/useGlobalAIAssistantStore', () => ({
  // MainLayout:117 是不带选择器整体解构的，选择器形式也要容忍
  useGlobalAIAssistantStore: (sel?: unknown) => {
    const s = { isOpen: false, sidebarCollapsed: false, panelWidth: 520, toggleOpen: vi.fn() };
    return typeof sel === 'function' ? sel(s) : s;
  },
}));
vi.mock('@/hooks/useAgentSync', () => ({ useAgentSync: () => {} }));
vi.mock('@/components/GlobalAIAssistant', () => ({ default: () => null }));
vi.mock('@/components/DraftPreviewPanel', () => ({ DraftPreviewPanel: () => null }));
vi.mock('@/components/TokenUsagePanel', () => ({ default: () => null }));
vi.mock('@/components/ModelStatusIndicator', () => ({ default: () => null, diagnoseError: () => null }));
vi.mock('@/components/GlobalDownloadBar', () => ({ default: () => null }));
vi.mock('@/components/downloader/DownloadManagerHeader', () => ({ default: () => null }));
// 技能使用地图桩：让 SkillEntryGlobal 在登记页真的渲染入口，
// 扫榜顶栏清理的「无本页技能」断言才不是靠 fetch 失败假绿
vi.mock('@/api/skill', () => ({
  skillApi: {
    usage: vi.fn(async () => ({
      code: 0,
      data: {
        usage: [
          { key: 'market', page: '市场雷达', path: '/market', skills: [{ id: 's1', display_name: '风向标' }] },
          { key: 'ranking', page: 'AI 排行榜', path: '/ranking', skills: [{ id: 's2', display_name: '扫榜趋势分析' }] },
          { key: 'cover', page: '封面工作室', path: '/cover', skills: [{ id: 's3', display_name: '封面提示词' }] },
        ],
      },
    })),
    getActive: vi.fn(async () => ({ code: 0, data: { active_skill_ids: [], is_configured: false } })),
  },
}));

function renderShell(path = '/', child: ReactNode = <div>页面哨兵</div>) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App>
        <MainLayout>{child}</MainLayout>
      </App>
    </MemoryRouter>,
  );
}

describe('工作区外壳接线', () => {
  it('渲染面板行（T-408：活动栏并入侧栏，图标列在列内）', () => {
    renderShell('/');
    const panels = screen.getByRole('navigation', { name: '活动项' });
    expect(panels).toBeInTheDocument();
    // 它与侧栏是同一列：不再有独立的 48px 竖条
    expect(panels.closest('aside.ds-side-bar')).not.toBeNull();
  });

  it('渲染侧边栏', () => {
    renderShell('/');
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
  });

  it('折叠钮在单层顶栏左端，全壳只有一颗', () => {
    useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT });
    renderShell('/');
    const toggle = screen.getByLabelText('切换主侧栏');
    expect(toggle.closest('header.ds-single-topbar')).not.toBeNull();
    expect(toggle.closest('aside')).toBeNull();
    expect(screen.getAllByLabelText('切换主侧栏')).toHaveLength(1);
  });

  it('页面内容没被新壳吞掉', () => {
    renderShell('/');
    expect(screen.getByText('页面哨兵')).toBeInTheDocument();
  });

  it('面板导航是壳里唯一的具名导航区（浮层导航已撤除，不该有第二套）', () => {
    renderShell('/');
    const labels = screen.getAllByRole('navigation').map((n) => n.getAttribute('aria-label'));
    expect(labels).toEqual(['活动项']);
  });

  it('P0-1：命令入口缩为标签行右侧图标+快捷键，单级面包屑不重复标题', () => {
    renderShell('/chapters/42');
    expect(screen.queryByText(/42/)).not.toBeInTheDocument();
    const cc = document.querySelector('.ds-command-center');
    expect(cc).not.toBeNull();
    // 入口在单层顶栏标签行右侧，收起态只留搜索图标（字与快捷键 CSS 隐藏）
    expect(cc?.closest('.ds-editor-tabrow')).not.toBeNull();
    expect(cc?.closest('header.ds-single-topbar')).not.toBeNull();
    expect(cc?.textContent).toContain('Ctrl+Shift+P');
    expect(cc?.textContent).not.toContain('作品');
    // 当前对象上下文保留在悬浮提示里
    expect(cc?.getAttribute('title')).toContain('作品');
    expect(cc?.querySelector('input')).toBeNull();
    // 打开对象时面包屑只有一层，标题已在标签上，不再重复显示
    expect(document.querySelector('.ds-breadcrumb')).toBeNull();
  });

  it('P0-1：点击命令入口展开原搜索输入框', () => {
    renderShell('/');
    const cc = document.querySelector('.ds-command-center') as HTMLElement;
    fireEvent.click(cc);
    expect(cc.querySelector('input')).not.toBeNull();
  });

  it.each(['/market', '/ranking'])(
    '扫榜顶栏清理（2026-12-19）：%s 顶栏无搜榜单框/无本页技能，全局命令搜索仍在',
    async (path) => {
      renderShell(path);
      // 等 SkillEntryGlobal 的 usage 拉取落地（若壳回潮挂载，入口此时已出现）
      await act(async () => { await Promise.resolve(); });
      await act(async () => { await Promise.resolve(); });
      const topbar = document.querySelector('header.ds-single-topbar');
      expect(topbar).not.toBeNull();
      // 页面功能移回页内工具栏，壳不许再往顶栏塞
      expect(topbar!.querySelector('input[placeholder*="搜榜单"]')).toBeNull();
      expect(topbar!.querySelector('[data-skill-entry]')).toBeNull();
      expect(topbar!.textContent).not.toContain('本页技能');
      // 全局搜索只留一个入口：命令面板放大镜
      expect(topbar!.querySelector('[data-testid="topbar-command-search"]')).not.toBeNull();
    },
  );

  it('菜单合并线A：章节编辑器页顶栏不常驻本页技能与阅读分析', async () => {
    renderShell('/chapters/42');
    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    expect(document.querySelector('[data-skill-entry]')).toBeNull();
    expect(screen.queryByRole('button', { name: '阅读分析' })).toBeNull();
  });

  it('扫榜顶栏清理阳性对照：非扫榜登记页（/cover）顶栏本页技能照旧', async () => {
    renderShell('/cover');
    await act(async () => { await Promise.resolve(); });
    await act(async () => { await Promise.resolve(); });
    const topbar = document.querySelector('header.ds-single-topbar');
    expect(topbar!.querySelector('[data-skill-entry]')).not.toBeNull();
  });
});

/**
 * 编辑区两行的落点。上一轮把面包屑留在标题栏、把页面动作宿主塞进标签行右端，
 * 都不对：实测标签行右端属于编辑器分组级动作（在其他位置打开 / ···），
 * 面包屑和页面动作都在编辑区第二行。
 */
describe('编辑区两行结构', () => {
  // 作品标题是本 describe 里播种进 store 的夹具，必须还原：
  // zustand 的 store 是整个文件共享的模块级单例，不洗会让后面的用例看见假书名。
  // 标签同理：打开文档的用例会往 editor-tabs 写标签并持久化，不洗会让
  // 「没打开文档时标签行不存在」的用例看到上一个用例留下的标签。
  afterEach(() => {
    useNovelStore.setState({ novels: [] });
    // 孵化项目列表也要复位：标签名靠 projects 判"是否已删除"，
    // 不复位就等于这条用例靠别的文件留下的数据才绿（单跑立刻红）。
    useIncubationStore.setState({ projects: [], isLoaded: false });
    localStorage.removeItem('editor-tabs-v1');
    useEditorTabsStore.getState().resetTabs();
  });

  it('打开文档时标签行在单层顶栏、面包屑行在编辑区，各自独立', () => {
    useNovelStore.setState({ novels: [{ id: '42', title: '测试书名' }] as never });
    renderShell('/chapters/42');
    expect(document.querySelector('header.ds-single-topbar .ds-editor-tabrow')).not.toBeNull();
    expect(document.querySelector('.ds-editor-part .ds-editor-tabrow')).toBeNull();
    expect(document.querySelector('.ds-editor-part .ds-editor-breadcrumb')).not.toBeNull();
    expect(document.querySelector('.ds-editor-header')).toBeNull();
  });

  it('没打开文档时不拿页面名冒充标签，但「浏览器」入口仍可达', () => {
    // 书架页没有「当前文档」。曾经这里退回显示页面名，于是「书架主页」
    // 在标签行、面包屑行和内容区 tab 条上出现三遍。
    // 2026-10-04：标签行改为常驻（Chrome 语义），但**行里只有 + 号**——
    // 否则这个入口在空态下消失，用户只能靠别的路径绕回来。
    renderShell('/');
    expect(document.querySelectorAll('.ds-editor-tab')).toHaveLength(1); // 只有主页固定标签
    expect(document.querySelector('.ds-editor-tab-home')?.textContent).toContain('主页');
    const newTab = document.querySelector('.ds-editor-tab-new');
    expect(newTab).not.toBeNull();
    /* C-5（2026-12-18 定版）：「+」= 新建作品（主业），浏览器新标签降为菜单项 */
    expect(newTab?.getAttribute('aria-label')).toBe('新建作品');
    // P0-1 补完：普通页面动作行并入标签行，第二行不存在；单级页面名不重复
    expect(document.querySelector('.ds-editor-breadcrumb')).toBeNull();
    expect(document.querySelector('.ds-editor-tabrow .ds-toolbar-host')).not.toBeNull();
    expect(document.querySelector('.ds-breadcrumb')).toBeNull();
  });

  it('P0-1：多级面包屑以小字并入标签行右侧，单级不显示', () => {
    const { unmount } = renderShell('/settings/local-engine');
    /* C-07：标签已写页名「本地推理引擎」，面包屑同名去重不再画第二遍 */
    expect(document.querySelector('.ds-breadcrumb')).toBeNull();
    unmount();
    renderShell('/');
    expect(document.querySelector('.ds-breadcrumb')).toBeNull();
  });

  it('标签留在第一行，页面动作宿主在第二行', () => {
    // EditorTabs 拿不到对象名时整行不渲染（它不肯把「作品 1785351239165」这种内部 id
    // 摆到脸上），所以要先把书名喂进 store，才测得到标签真的落在第一行。
    useNovelStore.setState({ novels: [{ id: '42', title: '测试书名' }] as never });
    renderShell('/chapters/42');
    expect(document.querySelectorAll('.ds-editor-tabrow .ds-editor-tab')[1]?.textContent).toContain('测试书名');
    const host = document.querySelector('.ds-toolbar-host');
    expect(host).not.toBeNull();
    expect(host?.closest('.ds-editor-breadcrumb')).not.toBeNull();
    // 标签行右端本轮不放任何东西：分组级动作还没接，但页面动作绝不能占回那一格
    expect(document.querySelector('.ds-editor-tabrow .ds-toolbar-host')).toBeNull();
  });

  it('页面动作 portal 进面包屑行的宿主：宿主换位置后 portal 链路没断', () => {
    // Bookshelf.toolbar.test.tsx 自带宿主，测的是页面侧；这条测的是「壳给的宿主」
    // 能不能被 portal 命中——宿主是 ref + state 交给 provider 的，挪一行就可能静默失效。
    render(
      <MemoryRouter initialEntries={['/']}>
        <App>
          <MainLayout>
            <ToolbarActions>
              <button type="button">哨兵动作</button>
            </ToolbarActions>
          </MainLayout>
        </App>
      </MemoryRouter>,
    );
    const btn = screen.getByRole('button', { name: '哨兵动作' });
    // 退回原地渲染（ds-toolbar-fallback）也算断链，所以两头都钉
    expect(btn.closest('.ds-toolbar-fallback')).toBeNull();
    const host = document.querySelector('.ds-toolbar-host');
    expect(host).not.toBeNull();
    expect(host).toContainElement(btn);
    // P0-1 补完：书架是普通页面，动作宿主在标签行右侧（不再有第二行）
    expect(btn.closest('.ds-editor-tabrow')).not.toBeNull();
  });
});

/**
 * 状态栏：实测每项都有稳定 id，且明确分左右两组
 * （左 = 工作区级连接/模型/显存/下载/版本，右 = 编辑器级 Token 用量与当前上下文）。
 */
describe('状态栏分组', () => {
  it('左右两组各有 data-status-group，且每一项都有稳定 id', () => {
    renderShell('/chapters/42');
    const footer = document.querySelector('footer');
    expect(footer).not.toBeNull();
    const groups = Array.from(footer!.querySelectorAll('[data-status-group]'));
    expect(groups.map((g) => g.getAttribute('data-status-group'))).toEqual(['left', 'right']);
    // 组必须真在状态栏里，跑到别处就成了另一套语义
    groups.forEach((g) => expect(g.closest('footer')).not.toBeNull());

    const ids = Array.from(footer!.querySelectorAll('[data-status-id]'))
      .map((n) => n.getAttribute('data-status-id'));
    // 常驻状态点+当前模型名+今日用量+展开入口（用量 2026-12-20 整件在底栏）
    expect(ids).toContain('status.summary');
    expect(ids).toContain('status.model.current');
    expect(ids).toContain('status.expand');
    expect(ids).not.toContain('status.connection.local');
    expect(ids).not.toContain('status.connection.backend');
    expect(ids).toContain('status.token.usage');
    // 点击展开后其余信息可见（本地/后端/测速/控制台；用量已在底栏不重复藏）
    fireEvent.click(screen.getByRole('button', { name: '状态详情' }));
    const detailIds = Array.from(document.querySelectorAll('[data-status-id]'))
      .map((n) => n.getAttribute('data-status-id'));
    expect(detailIds).toContain('status.connection.local');
    expect(detailIds).toContain('status.connection.backend');
    expect(detailIds).toContain('status.model.speed');
    expect(detailIds).toContain('status.token.usage');
    // 用量只在底栏一份，状态详情里不许再藏一份
    expect(detailIds.filter((id) => id === 'status.token.usage')).toHaveLength(1);
    expect(document.querySelector('[data-status-detail="true"]')?.textContent).toContain('控制台');
    ids.forEach((id) => expect(id).toMatch(/^status\.[a-z][\w.]*$/));
    // 「当前上下文」标签已删除（2026-09-30 用户要求）：当前对象在标签行/页头可见，
    // 状态栏不再重复——断言它彻底不存在，防止哪个组件又把它塞回来
    expect(footer!.querySelector('[data-status-id="status.context"]')).toBeNull();
    // 「v0.1.0」版本号已删除（2026-10-22 用户要求）：版本不属于工作区状态，
    // 同样钉死不许回潮（MainLayout 与 components.css 的 760px 降级阶梯同步失活）
    expect(footer!.querySelector('[data-status-id="status.version"]')).toBeNull();
  });

  it('后端状态四个取值各有其词：响应超时不许冒充连接异常', () => {
    // 现场缺陷：后端 5s 内没回答（多半是正在忙）却被写成 disconnected，
    // 状态栏喊「连接异常」，用户照着提示去重启一个没坏的服务。
    // 这里钉"取值与文案一一对应"，任何一项掉回兜底三元都会被拦下。
    // 边角批3：底栏常驻标签用短文案防窄宽截断，全称只在状态详情里
    const cases: Array<[string, string, string]> = [
      ['connected', '后端服务: 运行中', '后端服务: 运行中'],
      ['testing', '后端服务: 检测中...', '后端检测中'],
      ['unresponsive', '后端服务: 响应超时', '后端响应超时'],
      ['disconnected', '后端服务: 连接异常', '后端连接异常'],
    ];
    for (const [status, text, shortText] of cases) {
      connState.cloudStatus = status;
      const { unmount } = renderShell('/');
      // P0-5：异常态不展开也可见（常驻语义小标签），正常态不占位
      const summary = document.querySelector('[data-status-id="status.summary"]');
      if (status === 'connected') expect(summary?.textContent).not.toContain(text);
      else expect(summary?.textContent).toContain(shortText);
      fireEvent.click(screen.getByRole('button', { name: '状态详情' }));
      const cell = document.querySelector('[data-status-id="status.connection.backend"]');
      expect(cell?.textContent).toContain(text);
      // 其余三句一句都不许同时出现
      for (const [, other] of cases) {
        if (other !== text) expect(cell?.textContent).not.toContain(other);
      }
      unmount();
    }
    connState.cloudStatus = null;
  });
});

/**
 * 功能页标签（2026-09-30）：素材与灵感 / AI 扫榜/排行榜 / AI 能力 / 模型与设置
 * 点活动栏打开时要单独占一个标签（VS Code 设置页同语义），不能主区被换掉
 * 却没有任何标签能点回去。对象标签（孵化工作区等）必须与功能标签并存。
 */
describe('功能页标签', () => {
  afterEach(() => {
    useNovelStore.setState({ novels: [] });
    // 孵化项目列表也要复位：标签名靠 projects 判"是否已删除"，
    // 不复位就等于这条用例靠别的文件留下的数据才绿（单跑立刻红）。
    useIncubationStore.setState({ projects: [], isLoaded: false });
    localStorage.removeItem('editor-tabs-v1');
    useEditorTabsStore.getState().resetTabs();
  });

  it('功能页路由 = 该功能单独占一个激活标签', () => {
    renderShell('/market');
    const tabs = document.querySelectorAll('.ds-editor-tab');
    expect(tabs).toHaveLength(2); // 主页固定标签 + 功能标签
    /* C-02：功能页标签写当前页名，不再写组名 */
    expect(tabs[1].textContent).toContain('AI 扫榜');
    expect(tabs[1].className).toContain('ds-editor-tab-active');
  });

  it('对象标签与功能标签并存：进功能页不顶掉开着的孵化工作区', () => {
    // 自己种项目：不种的话 tabGone 会因 isLoaded=false 或列表为空而给标签加「（已删除）」，
    // 之前这条只在全量顺序下靠别的文件留下的 store 才通过。
    // 之前这条只在全量顺序下靠别的文件留下的 store 才通过。
    useIncubationStore.setState({
      isLoaded: true,
      projects: [{ project_id: 'p1', project_name: '孵化甲' } as never],
    });
    useEditorTabsStore
      .getState()
      .openTab({ key: 'project:p1', kind: 'project', id: 'p1', path: '/incubate/p1/workspace', title: '孵化甲' });
    renderShell('/settings');
    const tabs = [...document.querySelectorAll('.ds-editor-tab')];
    expect(tabs.map((t) => t.textContent)).toEqual(['主页', '孵化甲', '系统设置']);
    expect(tabs[1].className).not.toContain('ds-editor-tab-active');
    expect(tabs[2].className).toContain('ds-editor-tab-active');
  });

  it('同一个项目在标签行与标题栏只许有一个名字：有书名就不再用没改过的项目名', () => {
    // 2026-10-04 抢救回来的项目实测到两张脸：侧栏行写《末日供应商：我卖方案给全小区》，
    // 标题栏命令中心与标签行却写「新建孵化项目」（那是从没改过的默认项目名）。
    const BOOK = '末日供应商：我卖方案给全小区';
    useIncubationStore.setState({
      isLoaded: true,
      projects: [
        { project_id: 'p9', project_name: '新建孵化项目', blueprint: { title: BOOK } } as never,
      ],
    });
    useEditorTabsStore
      .getState()
      .openTab({ key: 'project:p9', kind: 'project', id: 'p9', path: '/incubate/p9/workspace', title: 'p9' });
    renderShell('/incubate/p9/workspace');
    const tab = document.querySelector<HTMLElement>('[data-tab-key="project:p9"] .ds-editor-tab-label');
    expect(tab?.textContent).toBe(BOOK);
    expect(document.querySelector('.ds-command-center')?.getAttribute('title')).toContain(`孵化项目 · ${BOOK}`);
  });

  it('书架页不开功能标签（没打开任何东西时标签行仍不存在）', () => {
    renderShell('/');
    expect(document.querySelectorAll('.ds-editor-tab')).toHaveLength(1); // 只有主页固定标签
    expect(document.querySelector('.ds-editor-tab-home')?.textContent).toContain('主页');
  });
});

/**
 * 无主地址（不属于任何活动项的 URL）：壳的三处消费方必须一起不表态。
 * matchActivityId 以前回落 'novels'，同一个谎会在三处各画一遍——
 * 活动栏点亮作品、侧栏换成作品列表、面包屑多出一段「作品 ›」。
 * 只测其中一处会漏：三处各自 import 的是同一个函数，但渲染分支是三份代码。
 */
describe('无主地址不冒充作品视图', () => {
  it('/404 与 /500：单级面包屑不显示，活动栏 0 个激活项', () => {
    for (const [path] of [['/404'], ['/500']] as const) {
      const { unmount } = renderShell(path);
      expect(document.querySelector('.ds-breadcrumb'), `${path} 单级不该有面包屑`).toBeNull();
      expect(document.querySelectorAll('[aria-current="true"]')).toHaveLength(0);
      expect(document.querySelector('.ds-side-bar-header')).toBeNull(); // 单层顶栏：左栏无品牌重复行
      unmount();
    }
  });

  it('拼错的地址同样不借别人的名字：页面名查不到时只给品牌名，不给视图段', () => {
    // /pipeline 那类旧书签现在都落在这里
    renderShell('/pipeline/runs');
    expect(document.querySelector('.ds-breadcrumb')).toBeNull();
    expect(document.querySelectorAll('[aria-current="true"]')).toHaveLength(0);
  });

  it('对照：组名包含页名时面包屑去重（AI 扫榜/排行榜 › 排行榜是同名重复）', () => {
    renderShell('/ranking');
    expect(document.querySelector('.ds-breadcrumb')).toBeNull();
    // 2026-12-18 用户定版：侧栏只在主页显示，扫榜页无侧栏、内容全宽。
    expect(document.querySelector('.ds-side-bar')).toBeNull();
  });
});

/**
 * T-411 闸门：页面动作宿主的**正常路径**。
 * 现场缺陷（T-410 实测）：面包屑行里的 .ds-toolbar-host 存在但 children=0，
 * 「新建作品」等动作全员渲染在 .ds-toolbar-fallback 里。
 * 根因不是位置挪错了，而是页面在 <KeepAlive> 里（Bookshelf.tsx:1504 /
 * IncubationWorkspace.tsx:252）：react-activation 把缓存子树渲染到 <AliveScope>
 * 自己的位置（App.tsx:108），fiber 祖先链断在壳外面，context 只剩默认值 null。
 * 所以这里按「页面在 KeepAlive 里」这个真实条件钉，而不是只钉一个空壳。
 */
describe('页面动作宿主（T-411：KeepAlive 里的页面也得进宿主）', () => {
  afterEach(() => {
    publishActionsHost(null);
  });

  it('正常进入：动作 portal 进面包屑行宿主，页面上不出现 fallback', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <App>
          <AliveScope>
            <MainLayout>
              <KeepAlive id="t411-keepalive">
                <ToolbarActions>
                  <button type="button">缓存页动作</button>
                </ToolbarActions>
              </KeepAlive>
            </MainLayout>
          </AliveScope>
        </App>
      </MemoryRouter>,
    );
    const btn = screen.getByRole('button', { name: '缓存页动作' });
    // 两头都钉：不许退回 fallback，也不许宿主是空的
    expect(btn.closest('.ds-toolbar-fallback')).toBeNull();
    expect(document.querySelector('.ds-toolbar-fallback')).toBeNull();
    const host = document.querySelector('.ds-editor-tabrow .ds-toolbar-host');
    expect(host).not.toBeNull();
    expect(host!.children.length).toBeGreaterThan(0);
    expect(host).toContainElement(btn);
  });

  it('壳不在场（真没有宿主）时兜底仍在：动作原地渲染，不静默消失', () => {
    render(
      <ToolbarActions>
        <button type="button">无壳动作</button>
      </ToolbarActions>,
    );
    const btn = screen.getByRole('button', { name: '无壳动作' });
    expect(btn.closest('.ds-toolbar-fallback')).not.toBeNull();
  });

  it('页面被缓存后解绑：别的页面不会继续顶着上一页的动作', () => {
    // 与 App.tsx:108 同形：AliveScope 在壳外面，KeepAlive 在页面里
    const shell = (child: ReactNode) => (
      <MemoryRouter initialEntries={['/']}>
        <App>
          <AliveScope>
            <MainLayout>{child}</MainLayout>
          </AliveScope>
        </App>
      </MemoryRouter>
    );
    const host = () => document.querySelector('.ds-editor-tabrow .ds-toolbar-host');
    const { rerender } = render(
      shell(
        <KeepAlive id="t411-swap">
          <ToolbarActions>
            <button type="button">缓存页动作</button>
          </ToolbarActions>
        </KeepAlive>,
      ),
    );
    expect(host()!.children.length).toBeGreaterThan(0);
    rerender(shell(<div>其他页</div>));
    expect(host()!.children.length).toBe(0);
  });
});
