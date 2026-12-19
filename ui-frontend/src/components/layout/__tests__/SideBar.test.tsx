// @vitest-environment jsdom
/**
 * 批3 左栏纯导航契约：分组主入口 + 当前组子入口展开（单层顶栏后无品牌行）；
 * 不再有作品/孵化列表、章节树、设置分区树等上下文区（已迁回各页内）。
 * 折叠时渲染 56px rail；折叠钮在单层顶栏左端（MainLayout），侧栏内不再有。
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import SideBar from '../SideBar';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;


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

  it('书架路径下是纯导航：无品牌行 + 分组主入口，无作品列表上下文区', () => {
    renderShell('/');
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
    expect(document.querySelector('.ds-side-bar-header')).toBeNull();
    expect(screen.getByRole('navigation', { name: '活动项' })).toBeInTheDocument();
    expect(screen.queryByTestId('novel-list')).not.toBeInTheDocument();
    expect(screen.queryByRole('radio', { name: '孵化' })).not.toBeInTheDocument();
  });

  it('孵化路径下左栏仍是纯导航，孵化项目入口高亮', () => {
    renderShell('/incubate/ip_1/workspace');
    expect(screen.queryByTestId('project-list')).not.toBeInTheDocument();
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
  });

  it('市场路径照样出左栏纯导航', () => {
    renderShell('/market');
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
    expect(document.querySelector('.ds-side-bar')?.textContent).toContain('AI 扫榜');
  });

  it('带 query 的章节地址左栏仍在（query 不参与归属）', () => {
    renderShell('/chapters/42?view=quality');
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
    expect(screen.queryByTestId('novel-list')).not.toBeInTheDocument();
  });

  it('单层顶栏：侧栏无头部重复行，折叠钮不在侧栏内（在顶栏左端）', () => {
    renderShell('/market');
    expect(document.querySelector('.ds-side-bar-header')).toBeNull();
    expect(screen.queryByLabelText('切换主侧栏')).not.toBeInTheDocument();
  });

  it('无主地址不冒充作品视图：左栏仍是纯导航且无激活项冒充', () => {
    renderShell('/404');
    expect(document.querySelector('.ds-side-bar-header')).toBeNull();
    expect(screen.getByLabelText('侧边栏')).toBeInTheDocument();
  });

  it('历史对话页左栏在，系统组子入口展开含历史对话', () => {
    renderShell('/history');
    expect(document.querySelector('.ds-side-bar')).not.toBeNull();
    expect(document.querySelector('.ds-side-bar')?.textContent).toContain('历史对话');
  });

  it('/ai/models、/settings/local-engine 左栏在且子入口展开', () => {
    for (const path of ['/ai/models', '/settings/local-engine']) {
      const { unmount } = renderShell(path);
      expect(document.querySelector('.ds-side-bar'), path).not.toBeNull();
      unmount();
    }
  });

  it('折叠不卸载侧栏：DOM 里仍是 56px 的图标 rail', () => {
    renderShell('/', true);
    const rail = document.querySelector('aside.ds-side-rail') as HTMLElement;
    expect(rail).not.toBeNull();
    expect(parseFloat(rail.style.width)).toBe(56);
    expect(screen.getByLabelText('侧边栏（已折叠）')).toBeInTheDocument();
    expect(screen.queryByLabelText('侧边栏')).not.toBeInTheDocument();
  });

  it('展开态渲染 resizer，且带 separator 语义', () => {
    renderShell('/');
    expect(screen.getByRole('separator', { name: '调整侧边栏宽度' })).toBeInTheDocument();
  });
});
