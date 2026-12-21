// @vitest-environment jsdom
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import FloatingAssistantBall, {
  BALL_SIZE,
  avoidEditorPaperPos,
  clampBallPos,
  defaultBallPos,
  edgeSnapFor,
} from '../FloatingAssistantBall';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { DS_Z } from '@/design-system/tokens/layers';

describe('FloatingAssistantBall 几何', () => {
  it('默认位在右下角且不贴边', () => {
    const pos = defaultBallPos(1600, 1000);
    expect(pos.x).toBeGreaterThan(1600 - BALL_SIZE - 40);
    expect(pos.y).toBe(1000 - BALL_SIZE - 42); // 边角批1：沉到状态栏上方角落，避让正文右缘
    expect(edgeSnapFor(pos, 1600)).toBeNull();
  });

  it('clamp 不让球出视口', () => {
    expect(clampBallPos({ x: -500, y: 9999 }, 1280, 800)).toEqual({
      x: 4,
      y: 800 - BALL_SIZE - 4,
    });
  });

  it('正文纸面避让：压纸面挪到纸面外空带，未压不动，两侧无空带贴边', () => {
    const paper = { left: 400, right: 1160, top: 80, bottom: 1000 };
    // 球停在纸面中央右下（截图态）→ 挪到纸面右侧空带，y 不变
    expect(avoidEditorPaperPos({ x: 1000, y: 800 }, paper, 1600, 1000))
      .toEqual({ pos: { x: 1170, y: 800 }, edge: null });
    // 右侧空带不够 → 左侧空带
    expect(avoidEditorPaperPos({ x: 1400, y: 800 }, { ...paper, right: 1560 }, 1600, 1000))
      .toEqual({ pos: { x: 400 - BALL_SIZE - 10, y: 800 }, edge: null });
    // 纸面铺满宽度 → 贴右边缘半球
    expect(avoidEditorPaperPos({ x: 700, y: 800 }, { left: 30, right: 1570, top: 80, bottom: 1000 }, 1600, 1000)?.edge)
      .toBe('right');
    // 未压纸面（纸面外/纸面上方）→ null 不动
    expect(avoidEditorPaperPos({ x: 1200, y: 800 }, paper, 1600, 1000)).toBeNull();
    expect(avoidEditorPaperPos({ x: 700, y: 10 }, paper, 1600, 1000)).toBeNull();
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

  it('松手落位压住 transition 两帧防弹跳，贴边延迟提交（2026-12-20）', () => {
    const onOpen = vi.fn();
    useGlobalAIAssistantStore.setState({ ballPos: { x: 300, y: 300 }, ballEdge: null });
    render(<FloatingAssistantBall onOpen={onOpen} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    fireEvent.pointerDown(ball, { button: 0, clientX: 326, clientY: 326, pointerId: 1 });
    fireEvent.pointerMove(ball, { clientX: 426, clientY: 376, pointerId: 1 });
    act(() => { vi.advanceTimersByTime(32); });
    fireEvent.pointerUp(ball, { button: 0, clientX: 426, clientY: 376, pointerId: 1 });
    // 松手瞬间 transition 必须仍为 none，否则浏览器从拖拽原点起算动画弹跳
    expect(ball.style.transition).toBe('none');
    act(() => { vi.advanceTimersByTime(64); });
    expect(ball.style.transition).toContain('left 0.22s');
    // 拖到左边缘：先落位、edge 延迟两帧提交（从落点滑入半球）
    fireEvent.pointerDown(ball, { button: 0, clientX: 426, clientY: 376, pointerId: 1 });
    fireEvent.pointerMove(ball, { clientX: 26, clientY: 376, pointerId: 1 });
    act(() => { vi.advanceTimersByTime(32); });
    fireEvent.pointerUp(ball, { button: 0, clientX: 26, clientY: 376, pointerId: 1 });
    expect(useGlobalAIAssistantStore.getState().ballEdge).toBeNull();
    act(() => { vi.advanceTimersByTime(64); });
    expect(useGlobalAIAssistantStore.getState().ballEdge).toBe('left');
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

  it('常态悬停不弹注释 tooltip，aria-label 保留（2026-12-20 用户要求）', () => {
    render(<FloatingAssistantBall onOpen={vi.fn()} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    expect(ball).toHaveAttribute('aria-label', '打开 Aris · 梨白助手（可拖动，双击回位）');
    fireEvent.mouseOver(ball);
    act(() => { vi.advanceTimersByTime(500); });
    expect(screen.queryByText(/Ctrl\+K 打开/)).toBeNull();
    expect(screen.queryByRole('tooltip')).toBeNull();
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
  it('层级：球低于遮罩/抽屉/弹窗/面板档（2026-12-20 熔炼弹窗压球）', () => {
    render(<FloatingAssistantBall onOpen={vi.fn()} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    expect(ball.style.zIndex).toBe(String(DS_Z.assistantBall));
    expect(DS_Z.assistantBall).toBeLessThan(DS_Z.fab);
    expect(DS_Z.assistantBall).toBeLessThan(DS_Z.drawer);
    expect(DS_Z.assistantBall).toBeLessThan(DS_Z.modal);
    expect(DS_Z.assistantBall).toBeLessThan(DS_Z.antdPopupBase);
    expect(DS_Z.assistantBall).toBeGreaterThan(DS_Z.topbar);
  });

  it('弹窗/抽屉打开时球让位隐藏不可点，关闭后恢复', async () => {
    render(<FloatingAssistantBall onOpen={vi.fn()} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    expect(ball.style.visibility).toBe('visible');

    const wrap = document.createElement('div');
    wrap.className = 'ant-modal-wrap';
    document.body.appendChild(wrap);
    await act(async () => { vi.advanceTimersByTime(32); });
    expect(ball).toHaveAttribute('data-covered', 'true');
    expect(ball.style.visibility).toBe('hidden');
    expect(ball.style.pointerEvents).toBe('none');
    expect(ball.tabIndex).toBe(-1);

    wrap.remove();
    await act(async () => { vi.advanceTimersByTime(32); });
    expect(ball.style.visibility).toBe('visible');
    expect(ball.style.pointerEvents).toBe('auto');

    const drawer = document.createElement('div');
    drawer.className = 'ant-drawer';
    document.body.appendChild(drawer);
    await act(async () => { vi.advanceTimersByTime(32); });
    expect(ball.style.visibility).toBe('hidden');
    drawer.remove();
    await act(async () => { vi.advanceTimersByTime(32); });
    expect(ball.style.visibility).toBe('visible');
  });

  it('同角落临时浮层（熔炼运行条/审批通知）在场时球同样让位', async () => {
    render(<FloatingAssistantBall onOpen={vi.fn()} />);
    const ball = screen.getByTestId('assistant-floating-ball');
    const pill = document.createElement('div');
    pill.setAttribute('data-testid', 'fusion-run-fab');
    document.body.appendChild(pill);
    await act(async () => { vi.advanceTimersByTime(32); });
    expect(ball.style.visibility).toBe('hidden');
    pill.remove();
    await act(async () => { vi.advanceTimersByTime(32); });
    expect(ball.style.visibility).toBe('visible');
  });

  it('纸面在场且记忆位压正文时自动避让到纸面外（2026-12-20 截图）', async () => {
    vi.useRealTimers();
    Object.defineProperty(window, 'innerWidth', { value: 1600, configurable: true });
    Object.defineProperty(window, 'innerHeight', { value: 1000, configurable: true });
    const paper = document.createElement('div');
    paper.setAttribute('data-testid', 'editor-paper');
    paper.getBoundingClientRect = () => ({
      left: 400, right: 1160, top: 80, bottom: 1000,
      width: 760, height: 920, x: 400, y: 80, toJSON: () => ({}),
    }) as DOMRect;
    document.body.appendChild(paper);
    try {
      useGlobalAIAssistantStore.setState({ ballPos: { x: 1000, y: 800 }, ballEdge: null });
      render(<FloatingAssistantBall onOpen={vi.fn()} />);
      await act(async () => { await new Promise((r) => setTimeout(r, 80)); });
      const pos = useGlobalAIAssistantStore.getState().ballPos;
      expect(pos).not.toBeNull();
      expect(pos!.x).toBeGreaterThanOrEqual(1160); // 已挪出纸面右缘
    } finally {
      paper.remove();
    }
  });
});
