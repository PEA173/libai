// @vitest-environment jsdom
/**
 * T-209 · 折叠件与换行芯片行的契约。
 *
 * 三条要点：
 * - 默认折叠：状态初值就是「收起」，不是先展开再收（首帧确定，不跳动）；
 * - 刷新后保持：折叠态写 localStorage，重新挂载（= 刷新）读回来；
 * - 芯片行不横向滚动：容器只能 wrap，不许 overflow-x auto/scroll。
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { CollapsibleBlock, CollapsibleText, OverflowChips } from '../PanelSections';

beforeEach(() => {
  localStorage.clear();
  cleanup();
});

describe('f 「已读取…」这行默认折叠成一行小字', () => {
  it('默认是收起的，只露一行；点一下看全文，再点收起', () => {
    render(
      <CollapsibleText
        storageKey="t.contextHint"
        testId="hint"
        text="已读取「大纲」与全项目内容 · 会直接指出问题"
      />,
    );
    const row = screen.getByTestId('hint');
    expect(row).toHaveAttribute('data-collapsed', 'true');
    expect(screen.getByTestId('hint-content')).toHaveStyle({ whiteSpace: 'nowrap' });
    fireEvent.click(row);
    expect(row).toHaveAttribute('data-collapsed', 'false');
    expect(screen.getByTestId('hint-content')).toHaveStyle({ whiteSpace: 'normal' });
    fireEvent.click(row);
    expect(row).toHaveAttribute('data-collapsed', 'true');
  });

  it('折起来以后状态被记住（刷新还是折的）', () => {
    const { unmount } = render(
      <CollapsibleText storageKey="t.contextHint" testId="hint" text="一段说明" />,
    );
    fireEvent.click(screen.getByTestId('hint')); // 展开
    expect(localStorage.getItem('t.contextHint')).toBe('false');
    unmount();
    render(<CollapsibleText storageKey="t.contextHint" testId="hint" text="一段说明" />);
    expect(screen.getByTestId('hint')).toHaveAttribute('data-collapsed', 'false');
  });
});

describe('d 蓝图卡默认折叠成一行摘要，展开状态刷新后保持', () => {
  it('默认折叠：只露「孵化蓝图 57%」，卡片本体不渲染', () => {
    render(
      <CollapsibleBlock storageKey="t.blueprint" testId="bp" summary="孵化蓝图 57%">
        <div data-testid="bp-body">完整蓝图卡</div>
      </CollapsibleBlock>,
    );
    expect(screen.getByTestId('bp')).toHaveAttribute('data-collapsed', 'true');
    expect(screen.getByTestId('bp-summary')).toHaveTextContent('孵化蓝图 57%');
    expect(screen.queryByTestId('bp-body')).toBeNull();
  });

  it('点摘要就展开（不用另找箭头），再点收起', () => {
    render(
      <CollapsibleBlock storageKey="t.blueprint" testId="bp" summary="孵化蓝图 57%">
        <div data-testid="bp-body">完整蓝图卡</div>
      </CollapsibleBlock>,
    );
    fireEvent.click(screen.getByTestId('bp-summary'));
    expect(screen.getByTestId('bp')).toHaveAttribute('data-collapsed', 'false');
    expect(screen.getByTestId('bp-body')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('bp-summary'));
    expect(screen.queryByTestId('bp-body')).toBeNull();
  });

  it('展开后刷新仍然是展开的（状态落在 storage 里）', () => {
    const { unmount } = render(
      <CollapsibleBlock storageKey="t.blueprint" testId="bp" summary="孵化蓝图 57%">
        <div data-testid="bp-body">完整蓝图卡</div>
      </CollapsibleBlock>,
    );
    fireEvent.click(screen.getByTestId('bp-summary'));
    expect(localStorage.getItem('t.blueprint')).toBe('false');
    unmount();
    render(
      <CollapsibleBlock storageKey="t.blueprint" testId="bp" summary="孵化蓝图 57%">
        <div data-testid="bp-body">完整蓝图卡</div>
      </CollapsibleBlock>,
    );
    expect(screen.getByTestId('bp')).toHaveAttribute('data-collapsed', 'false');
    expect(screen.getByTestId('bp-body')).toBeInTheDocument();
  });
});

describe('e 动作芯片行只能换行，不许横向滚动', () => {
  const items = Array.from({ length: 9 }, (_, i) => ({
    key: 'c' + i,
    node: <button type="button">芯片 {i}</button>,
  }));

  it('容器是 wrap 布局，overflow-x 不是 auto / scroll', () => {
    render(<OverflowChips items={items} ariaLabel="快捷指令" testId="chips" />);
    const box = screen.getByTestId('chips');
    expect(box.style.flexWrap).toBe('wrap');
    expect(['auto', 'scroll']).not.toContain(box.style.overflowX);
    expect(box.style.overflowX).toBe('');
    // 也不许用已废弃的 white-space: nowrap 把芯片顶成一行
    expect(box.style.whiteSpace).toBe('');
  });

  it('量不出高度时（jsdom）一颗都不许吞：全部渲染，且不显示「更多」', () => {
    render(<OverflowChips items={items} ariaLabel="快捷指令" testId="chips" />);
    expect(screen.getAllByText(/^芯片 \d$/).length).toBe(9);
    expect(screen.getByTestId('chips-more').closest('span')).toHaveStyle({ visibility: 'hidden' });
  });

  it('芯片行不再自带横向滚动条样式（源码里没有 overflowX auto/scroll）', async () => {
    const fs = await import('node:fs');
    const path = await import('node:path');
    const src = fs.readFileSync(path.resolve(__dirname, '../PanelSections.tsx'), 'utf8');
    expect(src).not.toMatch(/overflowX:\s*'(auto|scroll)'/);
    expect(src).toContain('flexWrap');
  });
});
