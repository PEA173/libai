// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { AssistantShell } from '../AssistantShell';

/**
 * AssistantShell 是三处 AI 面板（全局 / 孵化 / 创作）共用的壳。
 * 这里只验壳自己的契约：tab 条的有无与切换、宽度、两列布局、两个内容出口（children / composer）。
 * 不验业务——壳里本来就没有业务。
 */
const baseProps = {
  title: 'AI 助手',
  width: 540,
  onClose: () => {},
  testId: 'shell',
};

describe('AssistantShell 共享壳', () => {
  it('没有 tabs 时不渲染 tab 条', () => {
    render(
      <AssistantShell {...baseProps}>
        <div>消息区</div>
      </AssistantShell>,
    );
    expect(screen.queryByTestId('assistant-shell-tabs')).toBeNull();
    expect(screen.queryByRole('tablist')).toBeNull();
  });

  it('有 tabs 时渲染 tab 条，点击回调带 key', () => {
    const onTabChange = vi.fn();
    render(
      <AssistantShell
        {...baseProps}
        tabs={[
          { key: 'chat', label: '对话' },
          { key: 'trace', label: '轨迹' },
        ]}
        activeTab="chat"
        onTabChange={onTabChange}
      />,
    );
    const tablist = screen.getByTestId('assistant-shell-tabs');
    expect(tablist).toBeInTheDocument();
    expect(screen.getAllByRole('tab')).toHaveLength(2);
    expect(screen.getByTestId('assistant-shell-tab-chat')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('assistant-shell-tab-trace')).toHaveAttribute('aria-selected', 'false');
    fireEvent.click(screen.getByTestId('assistant-shell-tab-trace'));
    expect(onTabChange).toHaveBeenCalledWith('trace');
  });

  it('tabsPlacement=inline 时 tab 条在头部行内（不新增独立一行）', () => {
    render(
      <AssistantShell
        {...baseProps}
        tabsPlacement="inline"
        tabs={[{ key: 'chat', label: '对话' }]}
        activeTab="chat"
      />,
    );
    const header = screen.getByTestId('assistant-shell-header');
    expect(header).toContainElement(screen.getByTestId('assistant-shell-tabs'));
  });

  it('宽度 prop 生效', () => {
    render(<AssistantShell {...baseProps} width={800} />);
    const root = screen.getByTestId('shell');
    expect(root.style.width).toBe('800px');
    expect(root.style.minWidth).toBe('800px');
  });

  it('sidebar 存在时是两列布局（列表列 + 主列）', () => {
    render(
      <AssistantShell {...baseProps} sidebar={<div>对话列表</div>} sidebarWidth={227}>
        <div>消息区</div>
      </AssistantShell>,
    );
    const root = screen.getByTestId('shell');
    expect(root.style.display).toBe('flex');
    expect(root.style.flexDirection).toBe('row');
    const sidebar = screen.getByTestId('assistant-shell-sidebar');
    const main = screen.getByTestId('assistant-shell-main');
    expect(sidebar.style.width).toBe('227px');
    expect(root.children).toHaveLength(2);
    expect(root.children[0]).toBe(sidebar);
    expect(root.children[1]).toBe(main);
    expect(main.contains(screen.getByText('消息区'))).toBe(true);
  });

  it('没有 sidebar 时是单列：主列直接占满', () => {
    render(
      <AssistantShell {...baseProps}>
        <div>消息区</div>
      </AssistantShell>,
    );
    const root = screen.getByTestId('shell');
    expect(screen.queryByTestId('assistant-shell-sidebar')).toBeNull();
    expect(root.children).toHaveLength(1);
  });

  it('children 与 composer 都渲染，且 composer 在内容区之后', () => {
    render(
      <AssistantShell {...baseProps} composer={<span>输入区</span>}>
        <div>消息区</div>
      </AssistantShell>,
    );
    const body = screen.getByTestId('assistant-shell-body');
    const composer = screen.getByTestId('assistant-shell-composer');
    expect(body.contains(screen.getByText('消息区'))).toBe(true);
    expect(composer.contains(screen.getByText('输入区'))).toBe(true);
    // 内容区在前、输入区在后（DOM 顺序 = 视觉顺序）
    expect(body.compareDocumentPosition(composer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('收起按钮走 onClose，默认挂在头部', () => {
    const onClose = vi.fn();
    render(<AssistantShell {...baseProps} onClose={onClose} closeTitle="收起面板" />);
    const btn = screen.getByLabelText('收起面板');
    expect(screen.getByTestId('assistant-shell-header')).toContainElement(btn);
    fireEvent.click(btn);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('给了 onFrameResizeStart 才渲染全框把手（四边+四角八向，旧左缘胶囊退役）', () => {
    const { rerender } = render(<AssistantShell {...baseProps} />);
    expect(screen.queryByTestId('assistant-shell-resizer')).toBeNull();
    expect(screen.queryByTestId('assistant-shell-frame-e')).toBeNull();
    const onFrameResizeStart = vi.fn();
    const onFrameResizeReset = vi.fn();
    rerender(
      <AssistantShell
        {...baseProps}
        onFrameResizeStart={onFrameResizeStart}
        onFrameResizeReset={onFrameResizeReset}
      />,
    );
    for (const dir of ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']) {
      expect(screen.getByTestId(`assistant-shell-frame-${dir}`), dir).toBeInTheDocument();
    }
    expect(screen.queryByTestId('assistant-shell-resizer')).toBeNull();
    fireEvent.pointerDown(screen.getByTestId('assistant-shell-frame-se'), { button: 0 });
    expect(onFrameResizeStart).toHaveBeenCalledWith('se', expect.anything());
    fireEvent.doubleClick(screen.getByTestId('assistant-shell-frame-w'));
    expect(onFrameResizeReset).toHaveBeenCalledTimes(1);
  });

  it('frameResizeDirs 子集只渲染给的方向（列表展开时左三向让给列表把手）', () => {
    render(
      <AssistantShell
        {...baseProps}
        onFrameResizeStart={vi.fn()}
        frameResizeDirs={['n', 's', 'e', 'ne', 'se']}
      />,
    );
    for (const dir of ['n', 's', 'e', 'ne', 'se']) {
      expect(screen.getByTestId(`assistant-shell-frame-${dir}`), dir).toBeInTheDocument();
    }
    for (const dir of ['w', 'nw', 'sw']) {
      expect(screen.queryByTestId(`assistant-shell-frame-${dir}`), dir).toBeNull();
    }
  });

  /**
   * T-414 ①：左缘分隔线不许用 border 画。
   *
   * width/minWidth 是**外框**宽度（computeEffectivePanelWidth 按 AI_CHAT_MIN_WIDTH 算外框），
   * border-box 下 border 会从外框里吃掉 1px —— 实测 1000 视口 壳 320 / 聊天列 319。
   * jsdom 没有布局，量不出那 1px，所以这里钉死**画法**：
   * 只要有人把 boxShadow 改回 borderLeft，这条立刻红，而不用等 e2e 量出来。
   */
  it('左缘分隔线走 inset 阴影（不占布局宽度），颜色走 --ds-border 令牌', () => {
    render(<AssistantShell {...baseProps} />);
    const root = screen.getByTestId('shell');
    expect(root.style.borderLeft, '左缘不许用 border 占宽（会把 320 吃成 319）').toBe('');
    expect(root.style.borderLeftWidth).toBe('');
    expect(root.style.boxShadow).toBe('inset 1px 0 0 var(--ds-border)');
    // border-box + 无边框 = 内容宽度等于 width，聊天列才拿得到全额
    expect(root.style.boxSizing).toBe('border-box');
  });

  it('第二阶段插槽（extraHeaderTools / footerMeta）在有值时渲染', () => {
    render(
      <AssistantShell
        {...baseProps}
        extraHeaderTools={<button type="button">记忆胶囊</button>}
        footerMeta={<span>上下文 12k</span>}
      />,
    );
    expect(screen.getByTestId('assistant-shell-header')).toContainElement(
      screen.getByRole('button', { name: '记忆胶囊' }),
    );
    expect(screen.getByTestId('assistant-shell-footer-meta')).toHaveTextContent('上下文 12k');
  });

  it('窄面板或侧栏展开挤压主列时，头部自动拆成两行（标题/Tab/关闭与工具行分离，不重叠不裁切）', () => {
    const { rerender } = render(
      <AssistantShell
        {...baseProps}
        width={420}
        tabsPlacement="inline"
        tabs={[
          { key: 'chat', label: '对话' },
          { key: 'trace', label: '轨迹' },
        ]}
        activeTab="chat"
        extraHeaderTools={<button type="button">搜索</button>}
        headerActions={<button type="button">新对话</button>}
      />,
    );
    const header = screen.getByTestId('assistant-shell-header');
    expect(header).toHaveAttribute('data-header-stacked', '1');
    const row1 = screen.getByTestId('assistant-shell-header-row');
    const row2 = screen.getByTestId('assistant-shell-header-tools-row');
    expect(row1).toContainElement(screen.getByTestId('assistant-shell-tabs'));
    expect(row1).toContainElement(screen.getByTestId('assistant-shell-close'));
    expect(row2).toContainElement(screen.getByRole('button', { name: '搜索' }));
    expect(row2).toContainElement(screen.getByRole('button', { name: '新对话' }));
    expect(row2.style.flexWrap).toBe('wrap');
    expect(screen.getByTestId('assistant-shell-close').style.flexShrink).toBe('0');

    // 主列够宽（800px 无侧栏）回到单行紧凑模式
    rerender(
      <AssistantShell
        {...baseProps}
        width={800}
        tabsPlacement="inline"
        tabs={[
          { key: 'chat', label: '对话' },
          { key: 'trace', label: '轨迹' },
        ]}
        activeTab="chat"
        extraHeaderTools={<button type="button">搜索</button>}
        headerActions={<button type="button">新对话</button>}
      />,
    );
    expect(screen.getByTestId('assistant-shell-header')).not.toHaveAttribute('data-header-stacked');

    // 总宽 800 但左侧栏占 260（主列仅 540 < 580）同样拆成两行
    rerender(
      <AssistantShell
        {...baseProps}
        width={800}
        sidebar={<div>列表</div>}
        sidebarWidth={260}
        tabsPlacement="inline"
        tabs={[
          { key: 'chat', label: '对话' },
          { key: 'trace', label: '轨迹' },
        ]}
        activeTab="chat"
        extraHeaderTools={<button type="button">搜索</button>}
        headerActions={<button type="button">新对话</button>}
      />,
    );
    expect(screen.getByTestId('assistant-shell-header')).toHaveAttribute('data-header-stacked', '1');
  });
});
