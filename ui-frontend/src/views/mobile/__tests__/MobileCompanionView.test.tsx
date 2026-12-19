/**
 * @vitest-environment jsdom
 *
 * T-216 / S-11 修复：移动端同屏伴侣三模视图（灵感速记 / 码字与审阅 / 实时同屏）
 * 顶栏支持呼出侧滑目录抽屉（含「切换至完整工作台」），三模通过横向滑动 Segmented 无缝切换。
 * 同时断言旧版双模式文案（「专属移动同屏端 / 完整 Web 工作区」）已彻底不在页面上，杜绝倒车。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import MobileCompanionView from '../MobileCompanionView';
import { MemoryRouter } from 'react-router-dom';
import { useMobileSyncStore } from '@/stores/useMobileSyncStore';

// JSDOM mock for matchMedia and ResizeObserver
(window as any).matchMedia = (query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener: vi.fn(),
  removeListener: vi.fn(),
  addEventListener: vi.fn(),
  removeEventListener: vi.fn(),
  dispatchEvent: vi.fn(),
});

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

// Mock WebSocket
class MockWS {
  readyState = 1;
  send = vi.fn();
  close = vi.fn();
  onopen: any = null;
  onmessage: any = null;
  onerror: any = null;
  onclose: any = null;
  constructor() {
    setTimeout(() => {
      if (this.onopen) this.onopen({});
    }, 10);
  }
}
(globalThis as any).WebSocket = MockWS;

const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

const renderView = () =>
  render(
    <MemoryRouter>
      <MobileCompanionView />
    </MemoryRouter>
  );

describe('MobileCompanionView (手机同屏伴侣与三大同屏功能)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
  });

  afterEach(() => {
    useMobileSyncStore.getState().disconnect();
  });

  it('渲染顶部导航、三大核心模式切换与目录抽屉，且旧的双模式文案已经不在页面上', () => {
    renderView();

    // 目录呼出按钮与默认章节标题
    expect(screen.getByRole('button', { name: '打开章节与大纲目录' })).toBeInTheDocument();
    expect(screen.getAllByText('未命名章节').length).toBeGreaterThan(0);

    // 三大核心模式切换项
    expect(screen.getByText('灵感速记')).toBeInTheDocument();
    expect(screen.queryByText('审批与指令')).toBeNull();
    expect(screen.getByText('码字与审阅')).toBeInTheDocument();
    expect(screen.getByText('实时同屏')).toBeInTheDocument();

    // 侧滑抽屉呼出后可见「切换至完整工作台」
    fireEvent.click(screen.getByRole('button', { name: '打开章节与大纲目录' }));
    expect(screen.getByText('切换至完整工作台')).toBeInTheDocument();

    // 反向断言：老文案不许回来（回来即说明界面回退到上一版说法）
    expect(screen.queryByText(/专属移动同屏端/)).toBeNull();
    expect(screen.queryByText(/完整 Web 工作区/)).toBeNull();
  });

  it('点击「切换至完整工作台」时记录模式并触发路由跳转', () => {
    renderView();

    // 打开抽屉
    fireEvent.click(screen.getByRole('button', { name: '打开章节与大纲目录' }));
    // 点击切换至完整工作台
    fireEvent.click(screen.getByText('切换至完整工作台'));

    expect(sessionStorage.getItem('lizuihaoshi_mobile_mode')).toBe('active');
    expect(mockNavigate).toHaveBeenCalledWith('/?from=mobile');
  });

  it('支持在码字与审阅、灵感速记、实时同屏之间无缝切换子页面', () => {
    renderView();

    // 默认落在码字与审阅
    expect(screen.getByText('审阅排版')).toBeInTheDocument();
    expect(screen.getByText('快速编辑')).toBeInTheDocument();
    expect(screen.getByText('电脑端当前未打开章节或正文为空')).toBeInTheDocument();

    // 切换到灵感速记（无假审批卡/假 AI 指令）
    fireEvent.click(screen.getByText('灵感速记'));
    expect(screen.getAllByText(/发送即同步到电脑备忘/).length).toBeGreaterThan(0);
    expect(screen.queryByText('生成本章大纲')).toBeNull();
    expect(screen.queryByText('允许执行')).toBeNull();

    // 切换到实时同屏
    fireEvent.click(screen.getByText('实时同屏'));
    expect(screen.getByText('暂未收到电脑端屏幕画面')).toBeInTheDocument();
    expect(screen.getByText(/请确认电脑端「设置 → 远程访问」中的【实时屏幕推流】已开启/)).toBeInTheDocument();

    // 回到码字与审阅
    fireEvent.click(screen.getByText('码字与审阅'));
    expect(screen.getByText('审阅排版')).toBeInTheDocument();
  });
});
