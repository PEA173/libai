// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { ThinkingBlock } from '../ai/chat-renderer';
import { ASSISTANT_STEP_THINKING } from '@/design-system/copy/plainCopy';

describe('ThinkingBlock 思考折叠行', () => {
  it('收起时只显示「思考」标题与首句提要，不显示完成徽标', () => {
    render(
      <ThinkingBlock
        thinking={'先判断用户要的是章节节奏，不是正文。\n再给出三条建议。'}
        isDark={false}
        isStreaming={false}
      />,
    );
    expect(screen.getByText(ASSISTANT_STEP_THINKING)).toBeInTheDocument();
    expect(screen.getByText('先判断用户要的是章节节奏，不是正文。')).toBeInTheDocument();
    expect(screen.queryByText(/已完成/)).not.toBeInTheDocument();
    expect(screen.queryByText(/展开思考/)).not.toBeInTheDocument();
  });

  it('点击后展开完整思考正文，再点收起', () => {
    render(
      <ThinkingBlock
        thinking={'先判断用户要的是章节节奏，不是正文。\n再给出三条建议。'}
        isDark={false}
        isStreaming={false}
      />,
    );
    fireEvent.click(screen.getByText(ASSISTANT_STEP_THINKING));
    expect(screen.getByText(/再给出三条建议。/)).toBeInTheDocument();
    fireEvent.click(screen.getByText(ASSISTANT_STEP_THINKING));
    expect(screen.queryByText(/再给出三条建议。/)).not.toBeInTheDocument();
  });

  // 回归（2026-10-20 用户反馈「思考过程内容在执行时看不到，只有完成任务后才能查看」）：
  // 旧版只写了注释「流式中默认展开」，但初始值是 false 且无人置真。
  it('流式执行期间自动展开：思考正文实时可见', () => {
    render(
      <ThinkingBlock
        thinking={'正在比对三条线索：\n先看伏笔是否回收。'}
        isDark={false}
        isStreaming
      />,
    );
    const body = screen.getByTestId('thinking-body');
    expect(body).toBeInTheDocument();
    expect(body).toHaveTextContent('先看伏笔是否回收。');
  });

  it('流式期间标题行给出「思考中」状态与最新一句预览', () => {
    render(
      <ThinkingBlock
        thinking={'第一句推理。\n最后一句推理。'}
        isDark={false}
        isStreaming
      />,
    );
    expect(screen.getByText(/思考中/)).toBeInTheDocument();
    // 预览取最新一句（不是第一句），让「正在思考」有进展感
    expect(screen.getByTestId('thinking-preview')).toHaveTextContent('最后一句推理。');
  });

  it('用户手动收起后，流式仍在继续也不再自动展开（不抢用户控制权）', () => {
    const { rerender } = render(
      <ThinkingBlock thinking={'第一段思考。'} isDark={false} isStreaming />,
    );
    expect(screen.getByTestId('thinking-body')).toBeInTheDocument();

    fireEvent.click(screen.getByText(ASSISTANT_STEP_THINKING)); // 用户手动收起
    expect(screen.queryByTestId('thinking-body')).not.toBeInTheDocument();

    // 思考内容继续增长，也不应把用户强制展开
    rerender(<ThinkingBlock thinking={'第一段思考。\n第二段思考。'} isDark={false} isStreaming />);
    expect(screen.queryByTestId('thinking-body')).not.toBeInTheDocument();
  });

  it('正文产出后（流式结束）自动收起，版面保持清爽', () => {
    const { rerender } = render(
      <ThinkingBlock thinking={'推理过程。'} isDark={false} isStreaming />,
    );
    expect(screen.getByTestId('thinking-body')).toBeInTheDocument();

    rerender(<ThinkingBlock thinking={'推理过程。'} isDark={false} isStreaming={false} />);
    expect(screen.queryByTestId('thinking-body')).not.toBeInTheDocument();
    // 收起后仍可用首句提要指路
    expect(screen.getByText('推理过程。')).toBeInTheDocument();
  });
});
