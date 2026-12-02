// @vitest-environment jsdom
/**
 * T-280 · 参考图分析状态区上移 + 「本次实际提示词」中英对照
 *
 * 用户原话：「生成图片后下面显示的提示词增加中文版，也就是英文和对应翻译的中文，
 * 另外我说的分析参考图的内容显示怎么还没做？」
 *
 * 现场事实：CoverAnalysisStateBlock 早就渲染了，但它排在两个参考图槽位**之后** ——
 * 用户不往下滚就看不到，观感与「没做」完全一样。本文件锁这几件事：
 *  a. 状态块 DOM 顺序在参考图块/槽位**之前**（并把「挪回去」写成源码级反向守卫）；
 *  b. 四态文案：idle 有明确动作 + 按钮、running 每秒递增、done 出结果卡、failed 中性 + 重试；
 *  c. 分析完成后的滚动目标是结果卡，不是状态块（把结果卡顶出视野就是不合格）；
 *  f. 手写场景：英文行=原文、中文行=「（你手写的描述，未做翻译）」，不编假翻译；
 *  g. 两行各有一个复制按钮，点谁复制谁。
 */
import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const h = vi.hoisted(() => ({
  models: [] as any[],
  novels: [] as any[],
  generateText2Image: vi.fn(),
  generateCoverV2: vi.fn(),
  coverDirector: vi.fn(),
  analyzeCoverStyle: vi.fn(),
}));

vi.mock('@/stores/useSettingsStore', () => ({
  useSettingsStore: () => ({ theme: 'light', models: h.models }),
}));

vi.mock('@/stores/useNovelStore', () => ({
  useNovelStore: () => ({ novels: h.novels, loadNovels: vi.fn() }),
}));

const BOOK = { id: 'b1', name: '长夜行', author: '某作者', coverUrl: 'https://img.example/cover1.jpg' };

vi.mock('@/services/rankingApi', () => ({
  getRanking: vi.fn(async () => ({ books: [BOOK] })),
}));

vi.mock('@/api/cover', () => ({
  getCoverStylePresets: vi.fn(async () => []),
  analyzeCoverStyle: h.analyzeCoverStyle,
  coverDirector: h.coverDirector,
  generateText2Image: h.generateText2Image,
  generateImage2Image: vi.fn(),
  generateCoverV2: h.generateCoverV2,
  generateCoverPrompt: vi.fn(),
  trainCoverStylePreset: vi.fn(),
  listCoverRecords: vi.fn(async () => []),
  saveCoverRecord: vi.fn(async () => ({ id: 'rec-1' })),
  deleteCoverRecord: vi.fn(async () => true),
  clearCoverRecords: vi.fn(async () => true),
}));

vi.mock('@/utils/idb', () => ({
  STORES: { NOVELS: 'novels' },
  put: vi.fn(async () => undefined),
}));

import CoverStudio from '../CoverStudio';

const IMAGE_MODEL = {
  id: 'c-image', name: '生图模型', model: 'agnes-image-2.5-flash', provider: 'agnes',
  maxTokens: 4096, temperature: 1, capabilities: ['image'],
};
const VISION_MODEL = {
  id: 'c-vision', name: '看图模型', model: 'vision-a', provider: 'agnes',
  maxTokens: 8192, temperature: 1, capabilities: ['chat', 'vision'],
};
const NOVELS = [{ id: 'n1', title: '长夜行', author: '甲作者' }];

const CONCEPT = {
  concept_id: 'concept-1',
  concept_type: 'character',
  title: '概念甲',
  visual_story: 'a young swordsman on a cliff',
  mood: 'solemn',
  color_palette: ['deep blue'],
  rationale: 'reason',
};

const STYLE = { color_palette: ['deep blue'], mood: 'solemn', lighting: 'moonlight', art_direction: 'cinematic' };
const COMPOSITION = { focal_subject: 'swordsman', shot_type: 'wide' };

const visionEnvelope = () => ({
  code: 0,
  message: 'ok',
  data: { style: STYLE, composition: COMPOSITION, raw_analysis: 'stub', source: 'vision', actual_model: 'vision-a' },
});

const EN_PROMPT = 'rain neon, a lone swordswoman under the sign, cinematic';
const ZH_HANDWRITTEN = '（你手写的描述，未做翻译）';
const ZH_GENERATED = '仙侠封面 · 男性主角 · 背景：misty mountain landscape（原文） · 配色：深蓝＋古金 · 顶光 · 画面内无文字';

const renderStudio = (initialMode?: 'full_creation' | 'style_and_comp') =>
  render(
    <MemoryRouter>
      <CoverStudio initialMode={initialMode} />
    </MemoryRouter>,
  );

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
  h.models = [IMAGE_MODEL, VISION_MODEL];
  h.novels = NOVELS.map((n) => ({ ...n }));
  h.generateText2Image.mockReset().mockResolvedValue({ data: { image_url: 'https://img.example/cover.png' } });
  h.generateCoverV2.mockReset().mockResolvedValue({ data: { image_url: 'https://img.example/v2.png', prompt_used: 'p' } });
  h.coverDirector.mockReset().mockResolvedValue({
    code: 0, message: '', data: { novel_title: '', genre: '', synopsis: '', concepts: [CONCEPT] },
  });
  h.analyzeCoverStyle.mockReset().mockResolvedValue(visionEnvelope());
  sessionStorage.clear();
  localStorage.clear();
  (Element.prototype as any).scrollIntoView = vi.fn();
});

/** 记录「谁被滚进了视野」：this 就是被滚动的元素 */
const installScrollSpy = () => {
  const scrolled: Element[] = [];
  (Element.prototype as any).scrollIntoView = function scrollIntoViewSpy(this: Element) {
    scrolled.push(this);
  };
  return scrolled;
};

const analysisState = () => screen.getByTestId('cover-analysis-state').getAttribute('data-state');

const pickCover = async (analyze: boolean, slot: 0 | 1 = 0) => {
  const openers = await screen.findAllByRole('button', { name: /排行榜/ });
  fireEvent.click(openers[slot]);
  const card = await waitFor(() => {
    const el = document.querySelector('[title^="' + BOOK.name + ' · "]') as HTMLElement | null;
    if (!el) throw new Error('picker card not ready');
    return el;
  });
  fireEvent.click(card);
  fireEvent.click(await screen.findByRole('button', { name: analyze ? /使用并分析风格/ : /仅作参考/ }));
};

/* ── a 状态块在参考图槽位之前 ─────────────────────────────────── */

describe('a 状态块位置：参考图区第一块，不用滚就看得见', () => {
  it('DOM 顺序：状态块在参考图块与两个槽位之前', () => {
    renderStudio('style_and_comp');
    const state = screen.getByTestId('cover-analysis-state');
    const group = screen.getByTestId('cover-group-reference');
    const slot0 = screen.getByTestId('cover-ref-slot-0');
    const slot1 = screen.getByTestId('cover-ref-slot-1');
    // DOCUMENT_POSITION_FOLLOWING = 4：右边那个节点排在我后面
    expect(state.compareDocumentPosition(group) & 4).toBeTruthy();
    expect(state.compareDocumentPosition(slot0) & 4).toBeTruthy();
    expect(state.compareDocumentPosition(slot1) & 4).toBeTruthy();
    // 它也确实还在参考图区之前，而不是被塞到别的分组里
    expect(state.compareDocumentPosition(screen.getByTestId('cover-ref-weight-block')) & 4).toBeTruthy();
  });

  it('反向守卫：源码里状态块必须写在参考图块之前（挪回槽位下方这条就红）', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/views/cover/CoverStudio.tsx'), 'utf8');
    const stateAt = src.indexOf('<CoverAnalysisStateBlock');
    const refAt = src.indexOf('<CoverReferenceBlock');
    expect(stateAt).toBeGreaterThan(0);
    expect(refAt).toBeGreaterThan(0);
    expect(stateAt).toBeLessThan(refAt);
  });

  it('结果卡仍跟在参考图块之后（T-265 的位置约定不倒退）', async () => {
    renderStudio('style_and_comp');
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('done'));
    const card = screen.getByTestId('cover-analysis-card');
    expect(screen.getByTestId('cover-group-reference').compareDocumentPosition(card) & 4).toBeTruthy();
  });
});

/* ── b 四态文案 ───────────────────────────────────────────────── */

describe('b 四态：每态都有话说，不留白', () => {
  it('idle 且没图：把下一步动作说全，但不给假按钮', () => {
    renderStudio('style_and_comp');
    expect(analysisState()).toBe('idle');
    const box = screen.getByTestId('cover-analysis-state');
    expect(box.textContent).toContain('选一张封面或自己上传');
    expect(box.textContent).toContain('分析风格');
    expect(within(box).queryByRole('button')).toBeNull();
  });

  it('idle 且有图：给出「分析风格」按钮 + 明确的动作句', async () => {
    renderStudio('style_and_comp');
    await pickCover(false);
    expect(analysisState()).toBe('idle');
    const box = screen.getByTestId('cover-analysis-state');
    expect(box.textContent).toContain('点「分析风格」');
    expect(within(box).getByRole('button', { name: '分析风格' })).toBeInTheDocument();
  });

  it('running：已用秒数每秒递增', async () => {
    renderStudio('style_and_comp');
    await pickCover(false);
    h.analyzeCoverStyle.mockReturnValue(new Promise(() => {}));
    vi.useFakeTimers();
    fireEvent.click(within(screen.getByTestId('cover-analysis-state')).getByRole('button', { name: '分析风格' }));
    expect(analysisState()).toBe('running');
    expect(screen.getByTestId('cover-analysis-elapsed')).toHaveTextContent('已用 0 秒');
    act(() => { vi.advanceTimersByTime(3000); });
    expect(screen.getByTestId('cover-analysis-elapsed')).toHaveTextContent('已用 3 秒');
    vi.useRealTimers();
  });

  it('done：结果卡渲染出来', async () => {
    renderStudio('style_and_comp');
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('done'));
    expect(screen.getByTestId('cover-analysis-card')).toBeInTheDocument();
  });

  it('failed：一句中性人话 + 重试按钮，不回显上游原文', async () => {
    h.analyzeCoverStyle.mockRejectedValue({
      response: { data: { detail: 'HTTP 500 https://upstream.example/vision failed' } },
    });
    renderStudio('style_and_comp');
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('failed'));
    const box = screen.getByTestId('cover-analysis-state');
    const text = box.textContent || '';
    expect(text).toContain('这次没分析成功');
    for (const banned of ['http', 'HTTP', '500', 'example', 'upstream']) {
      expect(text).not.toContain(banned);
    }
    expect(within(box).getByRole('button', { name: '再试一次' })).toBeInTheDocument();
  });
});

/* ── c 滚动目标是结果卡 ───────────────────────────────────────── */

describe('c 分析完成后的滚动目标', () => {
  it('滚的是结果卡，不是状态块（不许把结果卡顶出视野）', async () => {
    renderStudio('style_and_comp');
    const scrolled = installScrollSpy();
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('done'));
    const card = screen.getByTestId('cover-analysis-card');
    const stateBox = screen.getByTestId('cover-analysis-state');
    /* 滚动发生在结果卡的 useEffect 里：'done' 落进 DOM 与被动副作用刷新之间隔着一个
       调度任务，全量并行跑（机器满载）时这一段会被拉长，直接断言偶尔落空。
       与 t265 里同一条断言的写法对齐：等它，而不是假设它已经发生。 */
    await waitFor(() => expect(scrolled).toContain(card));
    expect(scrolled).not.toContain(stateBox);
  });
});

/* ── f 手写提示词：中英两行都不许编 ───────────────────────────── */

describe('f 手写提示词 ⇒ 英文=原文、中文=如实标注', () => {
  it('两行对照都在，标题写「英 / 中」', async () => {
    h.generateText2Image.mockResolvedValue({
      data: { image_url: 'https://img.example/cover.png', prompt_used: EN_PROMPT, prompt_used_zh: ZH_HANDWRITTEN },
    });
    renderStudio();
    fireEvent.change(screen.getByTestId('cover-prompt-input'), { target: { value: EN_PROMPT } });
    fireEvent.click(screen.getByTestId('cover-generate-button'));
    const block = await screen.findByTestId('cover-prompt-used');
    const title = block.textContent || '';
    expect(title).toContain('本次实际提示词');
    expect(title).toContain('（英 / 中）');
    // 中文行常显，英文行折叠
    expect(screen.getByTestId('cover-prompt-used-zh')).toHaveTextContent(ZH_HANDWRITTEN);
    expect(screen.queryByTestId('cover-prompt-used-text')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('cover-prompt-used-toggle'));
    expect(screen.getByTestId('cover-prompt-used-text')).toHaveTextContent(EN_PROMPT);
  });

  it('用参考图形态：中文行展示后端给的确定性中文对照', async () => {
    h.generateCoverV2.mockResolvedValue({
      data: { image_url: 'https://img.example/v2.png', prompt_used: 'masterpiece, xianxia cover', prompt_used_zh: ZH_GENERATED },
    });
    renderStudio('style_and_comp');
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('done'));
    fireEvent.click(screen.getByRole('button', { name: /生成概念/ }));
    await waitFor(() => expect(h.coverDirector).toHaveBeenCalled());
    fireEvent.click(await screen.findByText(CONCEPT.title));
    fireEvent.click(screen.getByTestId('cover-generate-button'));
    await waitFor(() => expect(h.generateCoverV2).toHaveBeenCalledTimes(1));
    expect(await screen.findByTestId('cover-prompt-used-zh')).toHaveTextContent(ZH_GENERATED);
  });
});

/* ── g 复制按钮 ───────────────────────────────────────────────── */

describe('g 复制按钮：点英文复制英文，点中文复制中文', () => {
  it('两个按钮各自复制自己那一行', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    h.generateText2Image.mockResolvedValue({
      data: { image_url: 'https://img.example/cover.png', prompt_used: EN_PROMPT, prompt_used_zh: ZH_HANDWRITTEN },
    });
    renderStudio();
    fireEvent.change(screen.getByTestId('cover-prompt-input'), { target: { value: EN_PROMPT } });
    fireEvent.click(screen.getByTestId('cover-generate-button'));
    await screen.findByTestId('cover-prompt-used');

    fireEvent.click(screen.getByTestId('cover-prompt-used-copy-en'));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(EN_PROMPT));

    fireEvent.click(screen.getByTestId('cover-prompt-used-copy-zh'));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith(ZH_HANDWRITTEN));
  });
});
