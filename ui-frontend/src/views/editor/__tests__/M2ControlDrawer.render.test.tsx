// @vitest-environment jsdom
/**
 * M2ControlDrawer 剧情沙盘抽屉渲染与回归验证（现三页签：多线剧情推演/角色碰撞涌现/逻辑一致性体检）。
 * 重点回归 m2 处置批C 三处假成功：
 * 1. 「送入 AI 续写/转写正文/让 AI 修复」必须真写进统一助手 pendingPrompt 并打开助手（旧版调不存在的方法+无人监听的事件，提示词丢失却弹成功）；
 * 2. 拖拽调宽必须真传 width 给容器（旧版宽度状态没传，拖了没反应）；
 * 3. 张力/健康分缺失显示「未评分」（旧版默认 85 冒充分数）。
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import M2ControlDrawer from '../M2ControlDrawer';
import { storySandboxApi, characterGraph3DApi } from '@/api/creative';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';

const CHAPTER_TEXT = '林澈推开祠堂的门，雨声一下子涌进来。他看见供桌上的族谱被人翻到了最后一页，墨迹未干。'.repeat(2);

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  global.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  Object.defineProperty(window, 'innerWidth', { value: 1600, configurable: true });
});

beforeEach(() => {
  (window as any).matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
  localStorage.removeItem('lizui_sandbox_drawer_width_v1');
  useGlobalAIAssistantStore.setState({ pendingPrompt: '', isOpen: false });
  vi.spyOn(characterGraph3DApi, 'getGraph').mockResolvedValue({ data: { nodes: [] } } as any);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderDrawer(activeTab = 'deduce') {
  const onClose = vi.fn();
  const utils = render(
    <AntdApp>
      <M2ControlDrawer
        open
        onClose={onClose}
        novelId={123}
        currentChapterNo={3}
        activeTab={activeTab}
        getChapterText={() => CHAPTER_TEXT}
      />
    </AntdApp>,
  );
  return { ...utils, onClose };
}

describe('M2ControlDrawer 剧情沙盘抽屉', () => {
  it('三页签渲染；旧页签键 versions 落到推演页', async () => {
    renderDrawer('versions');
    expect(await screen.findByText(/剧情沙盘 · 第 3 章/, undefined, { timeout: 20000 })).toBeInTheDocument();
    expect(screen.getByText('多线剧情推演')).toBeInTheDocument();
    expect(screen.getByText('角色碰撞涌现')).toBeInTheDocument();
    expect(screen.getByText('逻辑一致性体检')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /推演 3 条剧情走向/ })).toBeInTheDocument();
  });

  it('推演分支缺张力分显示未评分；送入 AI 续写真写 pendingPrompt 并打开助手、关抽屉', async () => {
    vi.spyOn(storySandboxApi, 'deduce').mockResolvedValue({
      branches: [
        {
          id: 'b1', title: '雨夜反杀', tone: '高燃反杀', summary: '主角借雨势反杀',
          beats: ['埋伏', '反杀'], key_dialogue: '你来晚了',
          // 故意不给 hook_score：必须显示未评分，不得默认 85
        },
        {
          id: 'b2', title: '智斗周旋', tone: '悬疑智斗', summary: '主角周旋套话',
          beats: ['试探'], hook_score: 92,
        },
      ],
    } as any);
    const { onClose } = renderDrawer('deduce');
    fireEvent.click(screen.getByRole('button', { name: /推演 3 条剧情走向/ }));

    expect(await screen.findByText('雨夜反杀', undefined, { timeout: 20000 })).toBeInTheDocument();
    expect(screen.getByText('张力 未评分')).toBeInTheDocument();
    expect(screen.getByText('张力 92')).toBeInTheDocument();
    expect(screen.queryByText('张力 85')).not.toBeInTheDocument();

    fireEvent.click(screen.getAllByRole('button', { name: /送入 AI 续写/ })[0]);
    const store = useGlobalAIAssistantStore.getState();
    expect(store.pendingPrompt).toContain('雨夜反杀');
    expect(store.pendingPrompt).toContain('紧接第 3 章末尾直接续写');
    expect(store.isOpen).toBe(true);
    expect(onClose).toHaveBeenCalled();
  });

  it('角色碰撞转写正文真送达 pendingPrompt', async () => {
    vi.spyOn(storySandboxApi, 'emerge').mockResolvedValue({
      scene_summary: '祠堂对峙',
      turns: [{ round: 1, actor: '主角', action: '推门', dialogue: '谁动了族谱' }],
      emerged_twist: '族长现身',
      relation_shifts: [],
      new_hooks: [],
      draft_outline: '对峙—揭底—反转',
    } as any);
    const { onClose } = renderDrawer('emerge');
    fireEvent.click(screen.getByRole('button', { name: /开始角色碰撞推演/ }));
    expect(await screen.findByText(/族长现身/, undefined, { timeout: 20000 })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /送入 AI 转写正文/ }));
    const store = useGlobalAIAssistantStore.getState();
    expect(store.pendingPrompt).toContain('角色碰撞涌现');
    expect(store.pendingPrompt).toContain('族长现身');
    expect(store.isOpen).toBe(true);
    expect(onClose).toHaveBeenCalled();
  });

  it('体检健康分缺失显示未评分（不冒充 85）；让 AI 修复真送达', async () => {
    vi.spyOn(storySandboxApi, 'consistency').mockResolvedValue({
      score: null,
      summary: '发现一处穿帮',
      issues: [
        {
          severity: 'high', category: '时间线', quote: '墨迹未干',
          problem: '族谱墨迹未干与前文时间矛盾', suggestion: '改成墨迹已干',
        },
      ],
    } as any);
    const { onClose } = renderDrawer('consistency');
    fireEvent.click(screen.getByRole('button', { name: /开始本章体检/ }));

    expect(await screen.findByText(/逻辑健康分：未评分/, undefined, { timeout: 20000 })).toBeInTheDocument();
    expect(screen.queryByText(/85 分/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /让 AI 修复/ }));
    const store = useGlobalAIAssistantStore.getState();
    expect(store.pendingPrompt).toContain('请修复第 3 章的以下逻辑问题');
    expect(store.pendingPrompt).toContain('族谱墨迹未干与前文时间矛盾');
    expect(store.isOpen).toBe(true);
    expect(onClose).toHaveBeenCalled();
  });

  it('拖拽左边缘真调宽（宽度状态变化并持久化），双击复位 900', async () => {
    // 注：width 经 EditorBottomDock 以 panelWidth() 的 min(设计宽, 100vw-32px) 落到 antd Modal，
    // jsdom 的 CSSOM 读不回 min() 宽度（见 panelBounds.render.test 同注），故此处断言宽度状态的
    // 持久化值；弹窗实际像素宽变化由 Playwright 真浏览器拖拽量测。
    renderDrawer('deduce');
    await screen.findByText(/剧情沙盘 · 第 3 章/, undefined, { timeout: 20000 });
    expect(localStorage.getItem('lizui_sandbox_drawer_width_v1')).toBe('900');

    const handle = screen.getByLabelText('拖拽调整剧情沙盘宽度');
    fireEvent.mouseDown(handle, { clientX: 500 });
    // 居中弹窗左边缘左移 50px => 宽度 +100
    fireEvent.mouseMove(window, { clientX: 450 });
    fireEvent.mouseUp(window);
    expect(localStorage.getItem('lizui_sandbox_drawer_width_v1')).toBe('1000');

    fireEvent.doubleClick(handle);
    expect(localStorage.getItem('lizui_sandbox_drawer_width_v1')).toBe('900');
  });
});
