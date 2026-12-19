// @vitest-environment jsdom
/**
 * 右栏大纲去套娃（2026-12-19）：
 * - 停靠 hideTitle：不再重复「大纲管理」标题与「工作台」徽标，
 *   一组视图切换（卡片总览/文档预览/3D 关系图）+ 一组内容页签保留；
 * - 空态文案与真按钮对齐（「同步推演」按钮真实存在，不指右上角）；
 * - 续写分卷/完结收官收进溢出菜单仍可达；
 * - 悬浮/独立页无外层页签时保留一层标题、无徽标。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import OutlineManagementPanel from '../OutlineManagementPanel';
import { getThemedColors } from '../editorTypes';

vi.mock('@/api/creative', () => ({
  outlinesApi: { list: vi.fn().mockResolvedValue({ code: 0, data: [] }) },
  worldApi: { list: vi.fn().mockResolvedValue({ code: 0, data: [] }) },
  charactersApi: { list: vi.fn().mockResolvedValue({ code: 0, data: [] }) },
  timelineApi: { list: vi.fn().mockResolvedValue({ code: 0, data: [] }) },
  plotApi: { refine: vi.fn() },
  characterGraph3DApi: {
    getGraph: vi.fn().mockResolvedValue({ data: { nodes: [], links: [] } }),
    syncAnalysisToOutline: vi.fn().mockResolvedValue({ data: { message: 'ok' } }),
  },
}));
vi.mock('@/api/client', () => ({
  default: { get: vi.fn().mockResolvedValue({ data: { code: 0, data: [] } }) },
}));

const theme = getThemedColors(false);

describe('OutlineManagementPanel 去套娃', () => {
  it('停靠 hideTitle：无重复标题/徽标，视图切换与内容页签各一组，空态有真按钮', async () => {
    render(
      <App>
        <OutlineManagementPanel novelId="42" theme={theme} isDark={false} docked hideTitle />
      </App>,
    );
    expect(screen.queryByText('大纲管理')).toBeNull();
    expect(screen.queryByText('工作台')).toBeNull();
    expect(screen.getByText('卡片总览')).toBeInTheDocument();
    expect(screen.getByText('文档预览')).toBeInTheDocument();
    expect(screen.getByText('3D 关系图')).toBeInTheDocument();
    expect(screen.getByText(/大纲剧情/)).toBeInTheDocument();
    expect(screen.getByText(/世界观百科/)).toBeInTheDocument();
    // 空态：文案不再说「点击右上角」，且有同名真按钮
    expect(await screen.findByText(/暂无大纲，可同步推演自动沉淀/)).toBeInTheDocument();
    expect(screen.queryByText(/点击右上角/)).toBeNull();
    expect(screen.getAllByRole('button', { name: /同步推演/ }).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByTestId('outline-sync-btn')).toBeInTheDocument();
  });

  it('溢出菜单保留续写分卷/完结收官入口', async () => {
    render(
      <App>
        <OutlineManagementPanel novelId="42" theme={theme} isDark={false} docked hideTitle />
      </App>,
    );
    fireEvent.click(screen.getByRole('button', { name: '大纲更多动作' }));
    expect(await screen.findByTestId('outline-continue-volumes-btn')).toBeInTheDocument();
    expect(screen.getByTestId('outline-plan-finale-btn')).toBeInTheDocument();
  });

  it('独立页保留一层标题且无徽标', () => {
    render(
      <App>
        <OutlineManagementPanel novelId="42" theme={theme} isDark={false} isStandalonePage />
      </App>,
    );
    expect(screen.getByText('大纲设定总览')).toBeInTheDocument();
    expect(screen.queryByText('全部设定')).toBeNull();
  });
});
