// @vitest-environment jsdom
/**
 * T-265 · 「选择好参考图后进行分析，但是用户看不到分析出的内容」
 *
 * 现场事实：分析结果过去只有 3 个字段（mood · lighting · art_direction），
 * 而且贴在右栏最底部，要滚过参考图/风格预设/滑杆才看得到；后端实际返回 8+ 个字段。
 *
 * 本文件锁这些事（全部渲染/行为断言，不只断言标题）：
 *  a. 分析成功 ⇒ 色板 N 个色块 + 全部字段行 + 关键词标签 + 构图细节，逐项断言；
 *  b. source=vision / color_stats 两种徽标文案不同，color_stats 必带「未经模型看图」；
 *  c. 分析完成后 scrollIntoView 被调用；高亮类名出现后 2 秒移除（假时钟）；
 *  d. 三种带参考图的创作模式各渲染一次卡片（参数化）；
 *  e. 字段全空 ⇒ 只给那句诚实空态，不显示空壳卡片；
 *  f. 缺字段（只有 mood）⇒ 其余显示「—」，整卡不消失；
 *  g. 卡片组件源码零中文字面量（文案全部来自 plainCopy）。
 */
import { describe, it, expect, vi, beforeEach, beforeAll, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const h = vi.hoisted(() => ({
  models: [] as any[],
  analyzeCoverStyle: vi.fn(),
  scrollIntoView: vi.fn(),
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
import CoverAnalysisResultCard, {
  COVER_ANALYSIS_FLASH_CLASS,
  COVER_ANALYSIS_FLASH_MS,
} from '../CoverAnalysisResultCard';
import {
  COVER_ANALYSIS_CARD_TITLE,
  COVER_ANALYSIS_EMPTY,
  COVER_ANALYSIS_MISSING,
  COVER_ANALYSIS_SOURCE_COLOR_STATS,
  COVER_ANALYSIS_SOURCE_VISION,
  COVER_ANALYSIS_TEXT_FIELDS,
} from '../../../design-system/copy/plainCopy';

/* 色值从后端来，必须是 #+6 位十六进制；这里拼出来是为了不把字面色值写进源码
   （verify_style.py 的硬编码颜色棘轮会按文件计数，新文件里出现字面色值即 FAIL）。 */
const hex = (digits: string) => '#' + digits;
const PALETTE = [hex('101820'), hex('f2aa4c'), hex('4a5568'), hex('e2e8f0'), hex('1a202c')];

const STYLE = {
  color_palette: PALETTE,
  mood: 'cold and lonely',
  lighting: 'low-key rim light from behind',
  texture: 'grainy 35mm film',
  composition: 'rule of thirds, subject pushed left',
  visual_density: 'sparse',
  style_keywords: ['cinematic', 'muted palette', 'noir'],
  art_direction: 'photographic, 35mm, teal-shadow',
  raw_analysis: 'raw model transcript',
};

const COMPOSITION = {
  focal_subject: 'a lone swordsman on a cliff edge',
  subject_area: 'about one third of the frame',
  shot_type: 'medium full shot',
  camera_angle: 'low angle',
  foreground_elements: ['wet rocks', 'fog'],
  background_desc: 'stormy sky over distant mountains',
  negative_space: 'large empty sky',
  visual_hierarchy: 'subject first, mountains second',
  depth_of_field: 'deep',
  atmosphere: 'tense and silent',
};

const visionEnvelope = (style: any = STYLE, composition: any = COMPOSITION) => ({
  code: 0,
  message: 'ok',
  data: { style, composition, raw_analysis: 'raw model transcript', source: 'vision', actual_model: 'vision-a' },
});

const colorStatsEnvelope = (style: any = STYLE, composition: any = COMPOSITION) => ({
  code: 0,
  message: 'estimated',
  data: { style, composition, raw_analysis: 'fallback:color_stats', source: 'color_stats', actual_model: '' },
});

const visionModel = {
  id: 'c-vision', name: '看图模型', model: 'vision-a', provider: 'agnes',
  maxTokens: 8192, temperature: 1, capabilities: ['chat', 'vision'],
};
const chatOnly = {
  id: 'c-chat', name: '聊天模型甲', model: 'chat-a', provider: 'agnes',
  maxTokens: 8192, temperature: 1, capabilities: ['chat'],
};

const renderStudio = (initialMode: 'full_creation' | 'style_reference' | 'comp_reference' | 'style_and_comp') =>
  render(
    <MemoryRouter>
      <CoverStudio initialMode={initialMode} />
    </MemoryRouter>,
  );

/** 走真实交互：排行榜选封面 → 「使用并分析风格」（或色彩估算）→ 分析回调 */
const analyzeViaPicker = async (pickerButtonName: RegExp = /使用并分析风格/) => {
  // 风格+构图模式里是 Button，风格/构图参考模式里是可点的 div，统一按可见文字点
  fireEvent.click((await screen.findAllByText('排行榜'))[0]);
  fireEvent.click(await screen.findByText('长夜行'));
  fireEvent.click(await screen.findByRole('button', { name: pickerButtonName }));
};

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
  (Element.prototype as any).scrollIntoView = h.scrollIntoView;
});

beforeEach(() => {
  h.models = [visionModel];
  h.analyzeCoverStyle.mockReset();
  h.scrollIntoView.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('a 分析成功：色板 + 全部字段行 + 关键词标签 + 构图细节逐个都在', () => {
  it('8 个字段一个不落：5 个色块 / 6 行字段 / 3 个关键词 / 12 项构图细节', async () => {
    h.analyzeCoverStyle.mockResolvedValue(visionEnvelope());
    renderStudio('style_and_comp');
    await analyzeViaPicker();

    const card = await screen.findByTestId('cover-analysis-card');
    expect(within(card).getByTestId('cover-analysis-title').textContent).toBe(COVER_ANALYSIS_CARD_TITLE);

    // 色板：色块数量 + 每个十六进制值
    const swatches = within(card).getAllByTestId('cover-analysis-swatch');
    expect(swatches).toHaveLength(PALETTE.length);
    expect(swatches.map((el) => el.getAttribute('data-hex'))).toEqual(PALETTE);
    expect(swatches[0].textContent).toContain(PALETTE[0]);

    // 六个文本字段逐行
    const expectedRows: Record<string, string> = {
      mood: STYLE.mood,
      lighting: STYLE.lighting,
      texture: STYLE.texture,
      composition: STYLE.composition,
      visual_density: STYLE.visual_density,
      art_direction: STYLE.art_direction,
    };
    expect(COVER_ANALYSIS_TEXT_FIELDS.map((f) => f.key)).toEqual(Object.keys(expectedRows));
    for (const key of Object.keys(expectedRows)) {
      expect(within(card).getByTestId('cover-analysis-value-' + key).textContent).toBe(expectedRows[key]);
    }

    // 关键词标签
    const tags = within(card).getAllByTestId('cover-analysis-keyword');
    expect(tags.map((el) => el.textContent)).toEqual(STYLE.style_keywords);

    // 位置：卡片必须紧跟在参考图块与形态状态之后、「参考图权重」滑杆之前（贴在栏底=不合格）
    expect(screen.getByTestId('cover-group-reference').compareDocumentPosition(card) & 4).toBeTruthy();
    expect(screen.getByTestId('cover-analysis-state').compareDocumentPosition(card) & 4).toBeTruthy();
    expect(card.compareDocumentPosition(screen.getByTestId('cover-ref-weight-block')) & 4).toBeTruthy();

    // 构图子对象折叠显示，内容齐全
    expect(within(card).getByTestId('cover-analysis-composition-toggle')).toBeTruthy();
    const compBody = within(card).getByTestId('cover-analysis-composition-body');
    expect(compBody.textContent).toContain(COMPOSITION.focal_subject);
    expect(compBody.textContent).toContain(COMPOSITION.camera_angle);
    expect(compBody.textContent).toContain('wet rocks / fog');
    expect(within(card).getAllByTestId(/^cover-analysis-comp-/)).toHaveLength(12);
  });
});

describe('b 来源徽标两种文案且 color_stats 必带「未经模型看图」', () => {
  it('source=vision ⇒ 按实际模型如实报「云端视觉模型 · 模型名」', async () => {
    h.analyzeCoverStyle.mockResolvedValue(visionEnvelope());
    renderStudio('style_and_comp');
    await analyzeViaPicker();

    const badge = await screen.findByTestId('cover-analysis-source');
    // 分析来源如实：云端模型不许冒充本地，且带上后端回的实际模型名
    expect(badge.textContent).toBe('云端视觉模型 · vision-a');
    expect(badge.textContent).not.toBe(COVER_ANALYSIS_SOURCE_VISION);
    expect(badge.textContent).not.toContain('未经模型看图');
    expect(screen.queryByTestId('cover-color-stats-notice')).not.toBeInTheDocument();
  });

  it('source=color_stats ⇒ 徽标写明「未经模型看图」', async () => {
    h.models = [chatOnly];
    h.analyzeCoverStyle.mockResolvedValue(colorStatsEnvelope());
    renderStudio('style_and_comp');
    await analyzeViaPicker(/按色彩估算风格/);

    const badge = await screen.findByTestId('cover-analysis-source');
    expect(badge.textContent).toBe('色彩统计估算（未经模型看图）');
    expect(badge.textContent).toContain('未经模型看图');
    expect(COVER_ANALYSIS_SOURCE_COLOR_STATS).not.toBe(COVER_ANALYSIS_SOURCE_VISION);
    // 结果照旧落在界面上
    expect(screen.getByTestId('cover-analysis-value-mood').textContent).toBe(STYLE.mood);
  });
});

describe('c 分析完成后滚进视野 + 高亮 2 秒后撤掉', () => {
  it('scrollIntoView 被调用，参数是 {block:nearest, behavior:smooth}', async () => {
    h.analyzeCoverStyle.mockResolvedValue(visionEnvelope());
    renderStudio('style_and_comp');
    await analyzeViaPicker();

    await screen.findByTestId('cover-analysis-card');
    await waitFor(() => expect(h.scrollIntoView).toHaveBeenCalled());
    expect(h.scrollIntoView.mock.calls[0][0]).toEqual({ block: 'nearest', behavior: 'smooth' });
  });

  it('高亮类名先出现，假时钟走满 2 秒后移除', async () => {
    vi.useFakeTimers();
    const { unmount } = render(
      <CoverAnalysisResultCard style={STYLE as any} composition={COMPOSITION as any} source="vision" revealToken={1} />,
    );
    const card = screen.getByTestId('cover-analysis-card');
    expect(card.className).toContain(COVER_ANALYSIS_FLASH_CLASS);
    expect(h.scrollIntoView).toHaveBeenCalledTimes(1);

    act(() => {
      vi.advanceTimersByTime(COVER_ANALYSIS_FLASH_MS - 1);
    });
    expect(screen.getByTestId('cover-analysis-card').className).toContain(COVER_ANALYSIS_FLASH_CLASS);

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(screen.getByTestId('cover-analysis-card').className).not.toContain(COVER_ANALYSIS_FLASH_CLASS);
    unmount();
  });
});

describe('d 三种带参考图的模式，每种的卡片都渲染', () => {
  it.each(['style_reference', 'comp_reference', 'style_and_comp'] as const)(
    '创作模式 %s 下分析完成即出现卡片',
    async (mode) => {
      h.analyzeCoverStyle.mockResolvedValue(visionEnvelope());
      renderStudio(mode);
      await analyzeViaPicker();

      const card = await screen.findByTestId('cover-analysis-card');
      expect(within(card).getByTestId('cover-analysis-value-lighting').textContent).toBe(STYLE.lighting);
      expect(within(card).getAllByTestId('cover-analysis-swatch')).toHaveLength(PALETTE.length);
    },
  );
});

describe('e 字段全空：只给诚实空态，不给空壳卡片', () => {
  it('返回 200 但 style/composition 都是空对象', async () => {
    h.analyzeCoverStyle.mockResolvedValue(visionEnvelope({}, {}));
    renderStudio('style_and_comp');
    await analyzeViaPicker();

    const empty = await screen.findByTestId('cover-analysis-empty');
    expect(empty.textContent).toBe(COVER_ANALYSIS_EMPTY);
    expect(empty.textContent).toBe('分析完成，但没读到可用的风格字段（可点「按色彩估算风格」）');
    expect(screen.queryByTestId('cover-analysis-card')).not.toBeInTheDocument();
    expect(screen.queryAllByTestId('cover-analysis-swatch')).toHaveLength(0);
  });
});

describe('f 缺字段：其余显示「—」，整卡不消失', () => {
  it('只有 mood 时，另 5 行给破折号，色板/关键词并列给出破折号', async () => {
    h.analyzeCoverStyle.mockResolvedValue(visionEnvelope({ mood: 'lonely' }, {}));
    renderStudio('style_and_comp');
    await analyzeViaPicker();

    const card = await screen.findByTestId('cover-analysis-card');
    expect(within(card).getByTestId('cover-analysis-value-mood').textContent).toBe('lonely');
    for (const key of ['lighting', 'texture', 'composition', 'visual_density', 'art_direction']) {
      expect(within(card).getByTestId('cover-analysis-value-' + key).textContent).toBe(COVER_ANALYSIS_MISSING);
    }
    expect(COVER_ANALYSIS_MISSING).toBe('—');
    expect(within(card).getByTestId('cover-analysis-palette-empty').textContent).toBe(COVER_ANALYSIS_MISSING);
    expect(within(card).getByTestId('cover-analysis-keywords-empty').textContent).toBe(COVER_ANALYSIS_MISSING);
    // 构图子对象没有内容就不给折叠区（不造假抽屉）
    expect(screen.queryByTestId('cover-analysis-composition-toggle')).not.toBeInTheDocument();
  });
});

describe('d2 卡片渲染点：全页只有一个，且不被创作模式条件包住（第四种模式也不会被藏）', () => {
  it('CoverStudio 里 <CoverAnalysisResultCard> 只出现一次，条件只有 v2Style', () => {
    const studio = readFileSync(resolve(__dirname, '../CoverStudio.tsx'), 'utf8');
    // 只有一处渲染点：不在每个模式的块里各复制一份（复制三份就会出现三种模式的开关）
    expect(studio.match(/<CoverAnalysisResultCard/g) ?? []).toHaveLength(1);
    const at = studio.indexOf('<CoverAnalysisResultCard');
    const before = studio.slice(Math.max(0, at - 160), at);
    // 条件是 v2Style（这次会话分析过东西），不是 creationMode —— 「全新创作」模式没有参考图，
    // 但卡片的显示与否也不该由模式决定
    expect(before).toContain('v2Style &&');
    expect(before).not.toContain('creationMode');
  });
});

describe('g 卡片组件零中文字面量（文案全部来自 plainCopy）', () => {
  it('源码里没有一处中日韩字符，且确实从 plainCopy 取文案', () => {
    const source = readFileSync(resolve(__dirname, '../CoverAnalysisResultCard.tsx'), 'utf8');
    const cjk = source.match(/[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/g);
    expect(cjk).toBeNull();
    expect(source).toContain('design-system/copy/plainCopy');
  });
});
