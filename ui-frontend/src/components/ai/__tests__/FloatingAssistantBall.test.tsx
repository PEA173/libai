// @vitest-environment jsdom
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import FloatingAssistantBall, {
  BALL_SIZE,
  clampBallPos,
  defaultBallPos,
  edgeSnapFor,
} from '../FloatingAssistantBall';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';

describe('FloatingAssistantBall 几何', () => {
  it('默认位在右下角且不贴边', () => {
    const pos = defaultBallPos(1600, 1000);
    expect(pos.x).toBeGreaterThan(1600 - BALL_SIZE - 40);
    expect(pos.y).toBe(1000 - BALL_SIZE - 96); // C-6 默认位抬高避状态栏/页脚动作条
    expect(edgeSnapFor(pos, 1600)).toBeNull();
  });

  it('clamp 不让球出视口', () => {
    expect(clampBallPos({ x: -500, y: 9999 }, 1280, 800)).toEqual({
      x: 4,
      y: 800 - BALL_SIZE - 4,
    });
  });

  it('拖到左右边缘判定贴边隐藏', () => {
    expect(edgeSnapFor({ x: 0, y: 400 }, 1600)).toBe('left');
    expect(edgeSnapFor({ x: 1600 - BALL_SIZE, y: 400 }, 1600)).toBe('right');
    expect(edgeSnapFor({ x: 700, y: 400 }, 1600)).toBeNull();
  });
});

describe('FloatingAssistantBall 交互', () => {
  beforeEach(() => {
    useGlobalAIAssistantStore.setState({ ballPos: null, ballEdge: null, floatMode: 'panel' });
    vi.useFakeTimers();
  });

  it('单击延迟打开，双击取消打开并回默认位', () => {
    const onOpen = vi.fn();
    useGlobalAIAssistantStore.setState({ ballPos: { x: 300, y: 300 } });
    render(<FloatingAssistantBall onOpen={onOpen} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    fireEvent.pointerDown(ball, { button: 0, clientX: 326, clientY: 326, pointerId: 1 });
    fireEvent.pointerUp(ball, { button: 0, clientX: 326, clientY: 326, pointerId: 1 });
    fireEvent.doubleClick(ball);
    act(() => { vi.advanceTimersByTime(400); });
    expect(onOpen).not.toHaveBeenCalled();
    expect(useGlobalAIAssistantStore.getState().ballPos).toBeNull();
  });

  it('单击（无双击）打开面板', () => {
    const onOpen = vi.fn();
    render(<FloatingAssistantBall onOpen={onOpen} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    fireEvent.pointerDown(ball, { button: 0, clientX: 1500, clientY: 900, pointerId: 1 });
    fireEvent.pointerUp(ball, { button: 0, clientX: 1500, clientY: 900, pointerId: 1 });
    act(() => { vi.advanceTimersByTime(400); });
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it('拖拽中只写 transform 不提交 store，松手才落位（性能修复）', () => {
    const onOpen = vi.fn();
    useGlobalAIAssistantStore.setState({ ballPos: { x: 300, y: 300 }, ballEdge: null });
    render(<FloatingAssistantBall onOpen={onOpen} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    fireEvent.pointerDown(ball, { button: 0, clientX: 326, clientY: 326, pointerId: 1 });
    fireEvent.pointerMove(ball, { clientX: 426, clientY: 376, pointerId: 1 });
    act(() => { vi.advanceTimersByTime(32); });
    expect(ball.style.transform).toContain('translate3d(100px, 50px');
    expect(useGlobalAIAssistantStore.getState().ballPos).toEqual({ x: 300, y: 300 });
    fireEvent.pointerUp(ball, { button: 0, clientX: 426, clientY: 376, pointerId: 1 });
    expect(useGlobalAIAssistantStore.getState().ballPos).toEqual({ x: 400, y: 350 });
    expect(ball.style.transform).toBe('');
    expect(onOpen).not.toHaveBeenCalled();
  });

  it('贴边半球单击只恢复不打开', () => {
    const onOpen = vi.fn();
    useGlobalAIAssistantStore.setState({ ballPos: { x: 0, y: 400 }, ballEdge: 'left' });
    render(<FloatingAssistantBall onOpen={onOpen} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    expect(ball).toHaveAttribute('data-edge', 'left');
    fireEvent.pointerDown(ball, { button: 0, clientX: 10, clientY: 426, pointerId: 1 });
    fireEvent.pointerUp(ball, { button: 0, clientX: 10, clientY: 426, pointerId: 1 });
    act(() => { vi.advanceTimersByTime(400); });
    expect(onOpen).not.toHaveBeenCalled();
    expect(useGlobalAIAssistantStore.getState().ballEdge).toBeNull();
  });

  it('批2B 键盘 Enter（click detail=0）打开，鼠标 click 不重复触发', () => {
    const onOpen = vi.fn();
    render(<FloatingAssistantBall onOpen={onOpen} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    fireEvent.click(ball, { detail: 1 });
    expect(onOpen).not.toHaveBeenCalled();
    fireEvent.click(ball, { detail: 0 });
    expect(onOpen).toHaveBeenCalledTimes(1);
  });
});
