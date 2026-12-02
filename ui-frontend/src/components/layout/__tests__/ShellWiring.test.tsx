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
import { render, screen } from '@testing-library/react';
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

  it('折叠钮在侧栏自己身上（头部右端），标题栏不再放第二个', () => {
    // T-378：折叠钮搬回侧栏头部右端——本体就长在 logoRow 右端（SidebarRoot.tsx:309），
    // 而我们原先在标题栏右侧工具区，同一个开关要找两处（审计 S-13）。
    useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT });
    renderShell('/');
    const toggle = screen.getByLabelText('切换主侧栏');
    expect(toggle.closest('aside')).not.toBeNull();
    expect(toggle.closest('header')).toBeNull();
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

  it('作品路径下标题栏命令中心、面包屑与状态栏都标出当前对象，且不把内部 id 摆到脸上', () => {
    renderShell('/chapters/42');
    expect(screen.getAllByText(/^作品( · .+)?$/).length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText(/42/)).not.toBeInTheDocument();
    // 命令中心是「当前对象」在标题栏的落点（占位文本，不是输入框）
    const cc = document.querySelector('.ds-command-center');
    expect(cc).not.toBeNull();
    expect(cc?.textContent).toContain('作品');
    expect(cc?.querySelector('input')).toBeNull();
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

  it('打开文档时编辑区有标签行和面包屑行两行，各自独立', () => {
    useNovelStore.setState({ novels: [{ id: '42', title: '测试书名' }] as never });
    renderShell('/chapters/42');
    expect(document.querySelector('.ds-editor-part .ds-editor-tabrow')).not.toBeNull();
    expect(document.querySelector('.ds-editor-part .ds-editor-breadcrumb')).not.toBeNull();
    // 旧的单行结构不该残留：两行必须是 .ds-editor-part 的直接子节点
    expect(document.querySelector('.ds-editor-header')).toBeNull();
    expect(document.querySelector('.ds-editor-tabrow')?.parentElement)
      .toBe(document.querySelector('.ds-editor-breadcrumb')?.parentElement);
  });

  it('没打开文档时不拿页面名冒充标签，但「浏览器」入口仍可达', () => {
    // 书架页没有「当前文档」。曾经这里退回显示页面名，于是「书架主页」
    // 在标签行、面包屑行和内容区 tab 条上出现三遍。
    // 2026-10-04：标签行改为常驻（Chrome 语义），但**行里只有 + 号**——
    // 否则这个入口在空态下消失，用户只能靠别的路径绕回来。
    renderShell('/');
    expect(document.querySelector('.ds-editor-tab')).toBeNull();
    const newTab = document.querySelector('.ds-editor-tab-new');
    expect(newTab).not.toBeNull();
    // 它开的是内置浏览器标签（kind:'browser'），不是文档标签页。
    // 文案曾经写「新建标签页」，会让人以为点开是新建文档 —— 别改回去。
    expect(newTab?.getAttribute('aria-label')).toBe('浏览器');
    // 面包屑行仍然要在，它是唯一的页面名出口
    expect(document.querySelector('.ds-editor-breadcrumb')).not.toBeNull();
  });

  it('面包屑在编辑区第二行里，不在标题栏', () => {
    renderShell('/chapters/42');
    const crumb = document.querySelector('.ds-breadcrumb');
    expect(crumb).not.toBeNull();
    expect(crumb?.closest('.ds-editor-breadcrumb')).not.toBeNull();
    expect(crumb?.closest('header')).toBeNull();
  });

  it('标签留在第一行，页面动作宿主在第二行', () => {
    // EditorTabs 拿不到对象名时整行不渲染（它不肯把「作品 1785351239165」这种内部 id
    // 摆到脸上），所以要先把书名喂进 store，才测得到标签真的落在第一行。
    useNovelStore.setState({ novels: [{ id: '42', title: '测试书名' }] as never });
    renderShell('/chapters/42');
    expect(document.querySelector('.ds-editor-tabrow .ds-editor-tab')?.textContent).toBe('测试书名');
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
    expect(btn.closest('.ds-editor-breadcrumb')).not.toBeNull();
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
    expect(ids.length).toBeGreaterThanOrEqual(5);
    // 命名沿用 VS Code 的 status.* 风格，但取值是我们自己的域
    expect(ids).toContain('status.connection.local');
    expect(ids).toContain('status.connection.backend');
    expect(ids).toContain('status.model.current');
    expect(ids).toContain('status.model.speed');
    expect(ids).toContain('status.token.usage');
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
    const cases: Array<[string, string]> = [
      ['connected', '后端服务: 运行中'],
      ['testing', '后端服务: 检测中...'],
      ['unresponsive', '后端服务: 响应超时'],
      ['disconnected', '后端服务: 连接异常'],
    ];
    for (const [status, text] of cases) {
      connState.cloudStatus = status;
      const { unmount } = renderShell('/');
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
    expect(tabs).toHaveLength(1);
    expect(tabs[0].textContent).toContain('AI 扫榜/排行榜');
    expect(tabs[0].className).toContain('ds-editor-tab-active');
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
    expect(tabs.map((t) => t.textContent)).toEqual(['孵化甲', '模型与设置']);
    expect(tabs[0].className).not.toContain('ds-editor-tab-active');
    expect(tabs[1].className).toContain('ds-editor-tab-active');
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
    expect(document.querySelector('.ds-command-center')?.textContent).toContain(`孵化项目 · ${BOOK}`);
  });

  it('书架页不开功能标签（没打开任何东西时标签行仍不存在）', () => {
    renderShell('/');
    expect(document.querySelector('.ds-editor-tab')).toBeNull();
  });
});

/**
 * 无主地址（不属于任何活动项的 URL）：壳的三处消费方必须一起不表态。
 * matchActivityId 以前回落 'novels'，同一个谎会在三处各画一遍——
 * 活动栏点亮作品、侧栏换成作品列表、面包屑多出一段「作品 ›」。
 * 只测其中一处会漏：三处各自 import 的是同一个函数，但渲染分支是三份代码。
 */
describe('无主地址不冒充作品视图', () => {
  it('/404 与 /500：面包屑只留页面名，活动栏 0 个激活项', () => {
    for (const [path, name] of [['/404', '页面不存在'], ['/500', '服务异常']] as const) {
      const { unmount } = renderShell(path);
      expect(document.querySelector('.ds-breadcrumb-item'), `${path} 不该有视图段`).toBeNull();
      expect(document.querySelector('.ds-breadcrumb-current')?.textContent).toBe(name);
      expect(document.querySelectorAll('[aria-current="true"]')).toHaveLength(0);
      expect(document.querySelector('.ds-side-bar-header')?.textContent).toBe('工作区');
      unmount();
    }
  });

  it('拼错的地址同样不借别人的名字：页面名查不到时只给品牌名，不给视图段', () => {
    // /pipeline 那类旧书签现在都落在这里
    renderShell('/pipeline/runs');
    expect(document.querySelector('.ds-breadcrumb-item')).toBeNull();
    expect(document.querySelector('.ds-breadcrumb-current')?.textContent).toBe('梨最好食');
    expect(document.querySelectorAll('[aria-current="true"]')).toHaveLength(0);
  });

  it('对照：有主人的功能页仍然带视图段（别把正确的面包屑一起关掉）', () => {
    renderShell('/market');
    expect(document.querySelector('.ds-breadcrumb-item')?.textContent).toBe('AI 扫榜/排行榜');
    // T-378 起扫榜也常驻左栏（workspacePanel 缺省按 show 处理）：头部标题写它自己的名字，
    // 正文换成这一组的 nav。原先这里断言「确实没留空面板」，那正是被修掉的报障。
    expect(document.querySelector('.ds-side-bar')).not.toBeNull();
    expect(document.querySelector('.ds-side-bar-header')?.textContent).toContain('AI 扫榜');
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
    const host = document.querySelector('.ds-editor-breadcrumb .ds-toolbar-host');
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
    const host = () => document.querySelector('.ds-editor-breadcrumb .ds-toolbar-host');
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
