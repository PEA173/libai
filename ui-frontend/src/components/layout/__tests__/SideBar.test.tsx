// @vitest-environment jsdom
/**
 * 侧栏画什么由 URL 派生出的活动项决定；折叠时渲染 56px rail（图标常驻可点回，T-378），
 * 折叠钮在侧栏头部右端。这两条是「壳」的基本契约，一旦侧栏开始自己记一个 activeId，
 * 它就会和活动栏打架。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import SideBar from '../SideBar';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('../sidebarViews/NovelListView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));
vi.mock('../sidebarViews/EntriesView', () => ({ default: () => <div data-testid="entries-view">入口列表</div> }));

function renderShell(path = '/', collapsed = false) {
  useLayoutStore.setState({
    sideBarCollapsed: collapsed,
    sideBarWidth: SIDEBAR_DEFAULT,
    collapsedSections: {},
  });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App><SideBar /></App>
    </MemoryRouter>,
  );
}

describe('SideBar', () => {
  beforeEach(() => {
    useLayoutStore.setState({
      sideBarCollapsed: false,
      sideBarWidth: SIDEBAR_DEFAULT,
      collapsedSections: {},
    });
  });

  it('书架路径下渲染作品列表', () => {
    renderShell('/');
    expect(screen.getByTestId('novel-list')).toBeInTheDocument();
  });

  it('孵化项目路径下渲染项目列表', () => {
    // T-207 逐页判定里孵化组是 show：它的面板正文是孵化项目树，
    // 且书架头部的「孵化」分段会导航到 /incubate——设成 hide 会让那个分段点了没反应。
    renderShell('/incubate/ip_1/workspace');
    expect(screen.getByTestId('project-list')).toBeInTheDocument();
  });

  it('工具路径下侧栏回落到作品列表（tools 活动项已撤，工具是作品的从属页）', () => {
    renderShell('/chapters/bridge-42/tools/graph');
    expect(screen.getByTestId('novel-list')).toBeInTheDocument();
  });

  it('市场路径照样出左栏，正文换成这一组的 nav（T-378：workspacePanel 缺省 show）', () => {
    // 原先扫榜声明 hide，点进去侧栏整条 return null——用户只能按后退键（审计 S-01）。
    renderShell('/market');
    expect(screen.getByTestId('entries-view')).toBeInTheDocument();
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
  });

  it('带 query 的章节地址仍归作品视图（query 不参与视图分派）', () => {
    // 「质检」移除前，?view=quality 会把侧栏切成质检视图；现在 query 不该改变归属
    renderShell('/chapters/42?view=quality');
    expect(screen.getByTestId('novel-list')).toBeInTheDocument();
  });

  it('头部把当前视图说出来：作品/孵化这两个可互换视图用分段选择器，选中项即当前视图', () => {
    // 2026-10-01 侧栏加了「作品 ↔ 孵化项目」切换，头部不再是一段纯文字。
    // 刻意不查 antd 的内部类名：radio 的选中态是可访问性语义，比 class 稳。
    renderShell('/');
    expect(screen.getByRole('radio', { name: '作品' })).toBeChecked();
    expect(screen.getByRole('radio', { name: '孵化' })).not.toBeChecked();
  });

  it('不可互换的视图头部只有容器标题；折叠钮在头部右端，且全壳只有一个', () => {
    // T-378：折叠钮搬进侧栏头部右端（本体 logoRow 右端同位置，SidebarRoot.tsx:309）。
    // 顶栏那颗已撤，所以「切换主侧栏」在整壳里仍然只有一处，只是换了地方。
    const market = renderShell('/market');
    expect(document.querySelector('.ds-side-bar-header')?.textContent).toContain('AI 扫榜');
    expect(screen.getAllByLabelText('切换主侧栏')).toHaveLength(1);
    expect(screen.getByLabelText('切换主侧栏').closest('.ds-side-bar-header')).not.toBeNull();
    market.unmount();
    renderShell('/');
    // 头部的分段按钮是「作品/孵化」切换，不是折叠开关
    expect(document.querySelector('.ds-side-bar-header')?.textContent).toContain('作品');
    expect(screen.getAllByLabelText('切换主侧栏')).toHaveLength(1);
    expect(screen.queryByLabelText('收起侧边栏')).not.toBeInTheDocument();
  });

  it('无主地址不冒充作品视图：头部给「工作区」，正文一个列表都不渲染', () => {
    // 侧栏以前按 'novels' 兜底，于是 /404 挂着作品列表、写着「作品」，
    // 用户会以为自己在作品视图里，而点列表行又会把他带去别的地方。
    // 这里也不许「留住上一个视图」：本组件一旦开始记 activeId 就是第二份真相。
    renderShell('/404');
    expect(document.querySelector('.ds-side-bar-header')?.textContent).toBe('工作区');
    expect(screen.queryByTestId('novel-list')).not.toBeInTheDocument();
    expect(screen.queryByTestId('project-list')).not.toBeInTheDocument();
    expect(screen.queryByTestId('entries-view')).not.toBeInTheDocument();
    // 侧栏本身还在：逃生路线靠活动栏，不该把容器一起撤掉
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
    // 正文不是黑洞：空白会被读成「侧栏坏了」，这里要说清是这条地址没有归属
    expect(screen.getByText(/不属于任何视图/)).toBeInTheDocument();
  });

  it('历史对话页有归属：不出现无主提示，且 T-368 起左栏在（它是设置族的页面）', () => {
    // T-206 修前：这条地址没有活动项，壳把它当无主页面，正文写
    // 「这个地址不属于任何视图，从活动栏选一个入口」。
    // T-368：设置族的左栏列了这一页，点进去左栏必须还在（用户报的就是「进去就没了」）。
    renderShell('/history');
    expect(screen.queryByText(/不属于任何视图/)).not.toBeInTheDocument();
    expect(document.querySelector('.ds-side-bar')).not.toBeNull();
  });

  it('/ai/models、/settings/local-engine 同样不出现无主提示，且左栏在（T-368）', () => {
    for (const path of ['/ai/models', '/settings/local-engine']) {
      const { unmount } = renderShell(path);
      expect(screen.queryByText(/不属于任何视图/), path).not.toBeInTheDocument();
      expect(document.querySelector('.ds-side-bar'), path).not.toBeNull();
      unmount();
    }
  });

  it('折叠不卸载侧栏：DOM 里仍是 56px 的图标 rail（T-378）', () => {
    // 本体 columns.ts:19 = 56px rail；折叠后左侧必须还有「点回来」的入口（审计 S-03）。
    renderShell('/', true);
    const rail = document.querySelector('aside.ds-side-rail') as HTMLElement;
    expect(rail).not.toBeNull();
    expect(parseFloat(rail.style.width)).toBe(56);
    // 正文（作品列表）确实收起了，但列本身还在
    expect(screen.queryByTestId('novel-list')).not.toBeInTheDocument();
    expect(screen.getByLabelText('侧边栏（已折叠）')).toBeInTheDocument();
    expect(screen.queryByLabelText('侧边栏')).not.toBeInTheDocument();
  });

  it('章节是一等「段」：点段头只折叠这一段，不折叠整条侧栏', () => {
    renderShell('/');
    const head = screen.getByRole('button', { name: '章节部分' });
    expect(head).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(head);
    expect(useLayoutStore.getState().collapsedSections['novel-chapters']).toBe(true);
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
    expect(head).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
  });

  it('展开态渲染 resizer，且带 separator 语义', () => {
    renderShell('/');
    expect(screen.getByRole('separator', { name: '调整侧边栏宽度' })).toBeInTheDocument();
  });

  it('在书架页点击顶部「孵化」分段项同步切换到孵化视图', () => {
    renderShell('/');
    const incubationRadio = screen.getByRole('radio', { name: '孵化' });
    fireEvent.click(incubationRadio);
    expect(screen.getByTestId('project-list')).toBeInTheDocument();
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
  });
});
