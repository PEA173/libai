// @vitest-environment jsdom
/**
 * 右栏大纲去套娃（2026-12-19）：
 * - 右栏唯一住所：不再重复「大纲管理」标题与「工作台」徽标，
 *   一组视图切换（卡片总览/文档预览/关系图）+ 一组内容页签保留；
 * - 空态文案与真按钮对齐（AI 生成大纲在空态，同步推演全页只剩面板头一个）；
 * - 续写分卷/完结收官收进溢出菜单仍可达；
 * - 悬浮/独立页已下线（菜单合并线B）。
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
  it('右栏住所：无重复标题/徽标，视图切换与内容页签各一组，空态有真按钮', async () => {
    render(
      <App>
        <OutlineManagementPanel novelId="42" theme={theme} isDark={false} />
      </App>,
    );
    expect(screen.queryByText('大纲管理')).toBeNull();
    expect(screen.queryByText('工作台')).toBeNull();
    expect(screen.getByText('卡片总览')).toBeInTheDocument();
    expect(screen.getByText('文档预览')).toBeInTheDocument();
    expect(screen.getByText('人物图谱')).toBeInTheDocument();
    expect(screen.getByText(/大纲剧情/)).toBeInTheDocument();
    expect(screen.getByText(/世界观百科/)).toBeInTheDocument();
    // 空态：文案不再说「点击右上角」，且有同名真按钮
    expect(await screen.findByText(/暂无大纲，可点「AI 生成大纲」/)).toBeInTheDocument();
    expect(screen.queryByText(/点击右上角/)).toBeNull();
    // AI 生成大纲自左栏挪入空态；同步推演只剩面板头一个
    expect(screen.getByRole('button', { name: /AI 生成大纲/ })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /同步推演/ })).toHaveLength(1);
    expect(screen.getByTestId('outline-sync-btn')).toBeInTheDocument();
  });

  it('溢出菜单保留续写分卷/完结收官入口', async () => {
    render(
      <App>
        <OutlineManagementPanel novelId="42" theme={theme} isDark={false} />
      </App>,
    );
    fireEvent.click(screen.getByRole('button', { name: '大纲更多动作' }));
    expect(await screen.findByTestId('outline-continue-volumes-btn')).toBeInTheDocument();
    expect(screen.getByTestId('outline-plan-finale-btn')).toBeInTheDocument();
  });

  it('空数据不占大面：真空无搜索框、紧凑空态；九方面全空只留一行可展开', async () => {
    render(
      <App>
        <OutlineManagementPanel novelId="42" theme={theme} isDark={false} />
      </App>,
    );
    // 大纲真空：紧凑空态在、无搜索框（没东西可搜不摆）
    expect(await screen.findByTestId('outline-empty-compact')).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/搜索章节大纲/)).toBeNull();
    // 世界观全空：九方面网格默认收起，只留摘要行 + 展开按钮
    fireEvent.click(screen.getByText(/世界观百科/));
    const toggle = await screen.findByTestId('world-aspect-toggle');
    expect(screen.getByText(/已覆盖 0\/9/)).toBeInTheDocument();
    expect(screen.queryByTestId(/^world-aspect-create-/)).toBeNull();
    fireEvent.click(toggle);
    expect(await screen.findAllByTestId(/^world-aspect-create-/)).toHaveLength(9);
  });
});
