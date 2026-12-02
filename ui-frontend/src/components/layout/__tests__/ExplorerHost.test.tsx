// @vitest-environment jsdom
/**
 * ExplorerHost 桥的两条契约——给后续把别的编辑器面板往侧栏搬的人当地雷探测器：
 *  1. 宿主存在时内容真的落进侧栏的洞里（不是落在页面里）；
 *  2. 宿主不存在时内容退回原地渲染，绝不因为 portal 目标丢失而被静默吞掉。
 * 第 2 条是这套机制唯一的安全阀，被改成 return null 的话主功能会无声消失。
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import {
  ExplorerHostProvider,
  ExplorerHostOutlet,
  ExplorerSlot,
} from '../ExplorerHost';

describe('ExplorerHost portal 桥', () => {
  it('宿主已挂载时，Slot 内容落进宿主节点内部', () => {
    render(
      <ExplorerHostProvider>
        <ExplorerHostOutlet />
        <ExplorerSlot>
          <span data-testid="portaled">章节树</span>
        </ExplorerSlot>
      </ExplorerHostProvider>,
    );
    expect(screen.getByTestId('portaled')).toBeInTheDocument();
    expect(screen.getByTestId('explorer-host')).toContainElement(screen.getByTestId('portaled'));
  });

  it('宿主不存在时退回原地渲染，内容不被吞掉', () => {
    render(
      <ExplorerHostProvider>
        <ExplorerSlot>
          <span data-testid="portaled">章节树</span>
        </ExplorerSlot>
      </ExplorerHostProvider>,
    );
    expect(screen.queryByTestId('explorer-host')).not.toBeInTheDocument();
    expect(screen.getByTestId('portaled')).toBeInTheDocument();
    expect(screen.getByTestId('portaled').parentElement?.className).toContain('ds-explorer-fallback');
  });
});
