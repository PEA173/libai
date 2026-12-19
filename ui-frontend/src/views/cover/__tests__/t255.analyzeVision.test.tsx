// @vitest-environment jsdom
/**
 * T-255 · 封面页「使用并分析风格」的两条形态
 *
 * 现场事实：本机 model_config.json 里 7 个模型没有一个声明能看图，
 * 而界面原来的「分析模型」下拉列的是聊天模型 ⇒ 图片发给不看图的模型 ⇒ 上游 400。
 *
 * 本文件锁四件事（渲染/行为断言）：
 *  c1. 有 vision 模型时：下拉只列 vision 模型，默认取第一个；
 *  c2. 选了非 vision 模型：在选择那一刻就被拦（拦的就是组件用的同一个闸门函数）；
 *  d . 没有 vision 模型时：「使用并分析风格」按钮禁用 + 一行逐字原因；
 *  e . 降级路径可点：产出色彩统计风格，且结果里标注「未经模型看图」。
 */
import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';

const h = vi.hoisted(() => ({
  models: [] as any[],
  analyzeCoverStyle: vi.fn(),
}));

vi.mock('@/stores/useSettingsStore', () => ({
  useSettingsStore: () => ({ theme: 'light', models: h.models }),
}));

vi.mock('@/stores/useNovelStore', () => ({
  useNovelStore: () => ({ novels: [], loadNovels: vi.fn() }),
}));

vi.mock('@/services/rankingApi', () => ({
  getRanking: vi.fn(async () => ({
    books: [
      { id: 'b1', name: '长夜行', author: '某作者', coverUrl: 'https://img.example/cover1.jpg' },
    ],
  })),
}));

vi.mock('@/api/cover', () => ({
  getCoverStylePresets: vi.fn(async () => []),
  analyzeCoverStyle: h.analyzeCoverStyle,
  coverDirector: vi.fn(),
  generateText2Image: vi.fn(),
  generateImage2Image: vi.fn(),
  generateCoverV2: vi.fn(),
  generateCoverPrompt: vi.fn(),
  trainCoverStylePreset: vi.fn(),
  listCoverRecords: vi.fn(async () => []),
  saveCoverRecord: vi.fn(async () => ({})),
  deleteCoverRecord: vi.fn(async () => true),
  clearCoverRecords: vi.fn(async () => true),
}));

vi.mock('@/utils/idb', () => ({
  STORES: { NOVELS: 'novels' },
  put: vi.fn(async () => undefined),
}));

import CoverStudio from '../CoverStudio';
import {
  COVER_ANALYZE_COLOR_STATS_BUTTON,
  COVER_ANALYZE_COLOR_STATS_NOTICE,
  COVER_ANALYZE_NO_VISION_REASON,
  COVER_ANALYZE_VISION_ONLY_HINT,
} from '../../../design-system/copy/plainCopy';
import { guardAnalysisModelPick } from '../analyzeModel';

const chatOnly = {
  id: 'c-chat', name: '聊天模型甲', model: 'chat-a', provider: 'agnes',
  maxTokens: 8192, temperature: 1, capabilities: ['chat'],
};
const chatOnly2 = {
  id: 'c-chat-2', name: '聊天模型乙', model: 'chat-b', provider: 'nvidia',
  maxTokens: 8192, temperature: 1, capabilities: ['chat'],
};
const visionModel = {
  id: 'c-vision', name: '看图模型', model: 'vision-a', provider: 'agnes',
  maxTokens: 8192, temperature: 1, capabilities: ['chat', 'vision'],
};
const visionModel2 = {
  id: 'c-vision-2', name: '看图模型乙', model: 'vision-b', provider: 'nvidia',
  maxTokens: 8192, temperature: 1, capabilities: ['vision'],
};

const renderStudio = () =>
  render(
    <MemoryRouter>
      <CoverStudio />
    </MemoryRouter>,
  );

/* antd 的弹窗/下拉在 jsdom 下要 ResizeObserver + matchMedia */
beforeAll(() => {
  (globalThis as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  if (!window.matchMedia) {
    (window as any).matchMedia = () => ({
      matches: false, media: '', addListener() {}, removeListener() {},
      addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
    });
  }
});

beforeEach(() => {
  h.models = [];
  h.analyzeCoverStyle.mockReset();
  localStorage.clear();
});

describe('c1 有能看图的模型：下拉只列 vision 模型', () => {
  it('只列 vision 模型，默认取第一个', async () => {
    h.models = [chatOnly, visionModel, chatOnly2, visionModel2];
    renderStudio();

    const select = await screen.findByTestId('cover-analysis-model-select');
    fireEvent.mouseDown(within(select).getByRole('combobox'));

    const dropdown = await waitFor(() => {
      const el = document.querySelector('.ant-select-dropdown') as HTMLElement | null;
      expect(el).toBeTruthy();
      return el as HTMLElement;
    });
    const optionTexts = Array.from(
      dropdown.querySelectorAll('.ant-select-item-option-content'),
    ).map((el) => (el.textContent || '').trim());

    // 下拉里只有 vision 模型，顺序即声明顺序
    expect(optionTexts).toEqual(['看图模型', '看图模型乙']);
    expect(optionTexts).not.toContain('聊天模型甲');
    expect(optionTexts).not.toContain('聊天模型乙');
    // 默认值 = 第一个 vision 模型
    expect(select.textContent).toContain('看图模型');
    expect(screen.queryByTestId('cover-no-vision-model')).not.toBeInTheDocument();
  });
});

describe('c2 选了看不了图的模型：选择时就拦', () => {
  it('闸门对非 vision 返回中性提示，对 vision 放行', () => {
    const models = [chatOnly, visionModel] as any;

    const blocked = guardAnalysisModelPick(models, chatOnly.id);
    expect(blocked.ok).toBe(false);
    expect(!blocked.ok && blocked.reason).toBe(COVER_ANALYZE_VISION_ONLY_HINT);
    expect(COVER_ANALYZE_VISION_ONLY_HINT).toBe('这个模型看不了图片，请换一个');

    const passed = guardAnalysisModelPick(models, visionModel.id);
    expect(passed.ok).toBe(true);

    // 不存在/未声明的模型同样拦
    expect(guardAnalysisModelPick(models, 'ghost-model').ok).toBe(false);
  });

  it('初始选中值若是看不了图的模型，会被改回能看图的模型', async () => {
    h.models = [chatOnly, visionModel];
    renderStudio();
    // 只有一个能看图的模型时不再给下拉，直接报已配置的是哪台（不列聊天模型冒充）
    const name = await screen.findByTestId('cover-analysis-model-name');
    await waitFor(() => expect(name.textContent).toContain('看图模型'));
    expect(name.textContent).not.toContain('聊天模型甲');
    expect(screen.queryByTestId('cover-analysis-model-select')).not.toBeInTheDocument();
  });
});

describe('d 没有能看图的模型：按钮禁用 + 一行原因', () => {
  it('选封面弹窗里「使用并分析风格」禁用并给出逐字原因', async () => {
    h.models = [chatOnly, chatOnly2];
    renderStudio();

    // 1) 分析模型区：没有能看图的模型就不占位、不下拉（原因在真正点分析的地方给，见下）
    expect(COVER_ANALYZE_NO_VISION_REASON).toBe('当前没有能看图的模型，暂时无法分析参考图');
    expect(screen.queryByTestId('cover-analysis-model-select')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-analysis-model-name')).not.toBeInTheDocument();

    // 2) 切到「用参考图」（T-274 之前的「风格+构图」卡片已并入这一档），打开排行榜选封面弹窗
    fireEvent.click(screen.getByText('用参考图'));
    const openers = await screen.findAllByRole('button', { name: /排行榜/ });
    fireEvent.click(openers[0]);

    const book = await screen.findByText('长夜行');
    fireEvent.click(book);

    // 3) 弹窗里：按钮禁用 + 同一句原因 + 可点的色彩估算
    const analyzeBtn = await screen.findByRole('button', { name: /使用并分析风格/ });
    expect(analyzeBtn).toBeDisabled();
    expect((await screen.findByTestId('cover-picker-no-vision')).textContent)
      .toBe(COVER_ANALYZE_NO_VISION_REASON);

    const colorBtn = screen.getByRole('button', { name: COVER_ANALYZE_COLOR_STATS_BUTTON });
    expect(colorBtn).toBeEnabled();
  });
});

describe('e 降级路径：色彩统计可点，且结果自报家门', () => {
  it('点「按色彩估算风格」→ source=color_stats 且界面标注「未经模型看图」', async () => {
    h.models = [chatOnly];
    h.analyzeCoverStyle.mockResolvedValue({
      code: 0,
      message: COVER_ANALYZE_COLOR_STATS_NOTICE,
      data: {
        style: { color_palette: ['palette-sample-1'], mood: 'balanced, cinematic', lighting: 'natural contrast lighting', art_direction: 'photographic' },
        composition: { focal_subject: 'central subject', shot_type: 'full' },
        raw_analysis: 'fallback:color_stats',
        source: 'color_stats',
        actual_model: '',
      },
    });
    renderStudio();

    fireEvent.click(screen.getByText('用参考图'));
    const openers = await screen.findAllByRole('button', { name: /排行榜/ });
    fireEvent.click(openers[0]);
    fireEvent.click(await screen.findByText('长夜行'));

    fireEvent.click(screen.getByRole('button', { name: COVER_ANALYZE_COLOR_STATS_BUTTON }));

    await waitFor(() => {
      expect(h.analyzeCoverStyle).toHaveBeenCalledTimes(1);
    });
    // 降级请求必须显式带 mode=color_stats，且不绑定视觉模型
    const payload = h.analyzeCoverStyle.mock.calls[0][0];
    expect(payload.mode).toBe('color_stats');
    expect(payload.model_id).toBeUndefined();

    const notice = await screen.findByTestId('cover-color-stats-notice');
    expect(notice.textContent).toBe(COVER_ANALYZE_COLOR_STATS_NOTICE);
    expect(notice.textContent).toContain('未经模型看图');
    // 结果确实落在界面上（不是空壳）
    expect(await screen.findByText(/balanced, cinematic/)).toBeInTheDocument();
  });
});
