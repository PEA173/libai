// @vitest-environment jsdom
/**
 * T-320 · 窄屏下「用参考图」的分析状态区被切 35px —— 只读描述卡后移
 *
 * 实测背景（T-319）：1024×640 下容器可视区只有 100–607，而「切换器 58 + 作品与模型 224
 * + 只读描述卡 126」已把分析状态区（603–642）挤到容器底之外 35px。
 * 拍板方案②（只做这一条，不动作品与模型）：把说明性的只读描述卡
 * `cover-prompt-readonly` 从「分析状态区之前」移到「两个参考图槽位之后」。
 *
 * 本文件锁两件事：
 *  a. 参考图区内的顺序 = 分析状态区 → 槽位 0/1 → 只读描述卡 → 结果卡（DOM + 源码两级）；
 *  b. 只读描述卡仍全页唯一、文案不变（它是说明卡，不是操作控件，没有输入框）。
 *
 * 像素级（top/bottom vs 容器可视区）实测由真实浏览器做，数字见 docs/T-320-*.md；
 * jsdom 没有排版引擎，这里只钉结构。
 *
 * 反向验证（真跑）：把只读卡移回分析状态区之前 ⇒ a 组两条立刻红。
 */
import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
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

const STYLE = { color_palette: ['deep blue'], mood: 'solemn', lighting: 'moonlight', art_direction: 'cinematic' };
const COMPOSITION = { focal_subject: 'swordsman', shot_type: 'wide' };

const visionEnvelope = () => ({
  code: 0,
  message: 'ok',
  data: { style: STYLE, composition: COMPOSITION, raw_analysis: 'stub', source: 'vision', actual_model: 'vision-a' },
});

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
  h.coverDirector.mockReset();
  h.analyzeCoverStyle.mockReset().mockResolvedValue(visionEnvelope());
  sessionStorage.clear();
  localStorage.clear();
  (Element.prototype as any).scrollIntoView = vi.fn();
});

const FOLLOWING = 4;

const analysisState = () => screen.getByTestId('cover-analysis-state').getAttribute('data-state');

/** 走排行榜挑选封面并分析 → 结果卡出现（复用 t280/t265 的取数路径） */
const pickCover = async () => {
  const openers = await screen.findAllByRole('button', { name: /排行榜/ });
  fireEvent.click(openers[0]);
  const card = await waitFor(() => {
    const el = document.querySelector('[title^="' + BOOK.name + ' · "]') as HTMLElement | null;
    if (!el) throw new Error('picker card not ready');
    return el;
  });
  fireEvent.click(card);
  fireEvent.click(await screen.findByRole('button', { name: /使用并分析风格/ }));
};

/* ── a 参考图区内的顺序：状态区 → 槽位 → 只读卡 → 结果卡 ────────── */

describe('a 参考图区内顺序：分析状态区 → 槽位 → 只读描述卡 → 结果卡', () => {
  it('DOM：状态区在两个槽位与只读卡之前，只读卡在两个槽位之后', () => {
    renderStudio('style_and_comp');
    const state = screen.getByTestId('cover-analysis-state');
    const slot0 = screen.getByTestId('cover-ref-slot-0');
    const slot1 = screen.getByTestId('cover-ref-slot-1');
    const readonly = screen.getByTestId('cover-prompt-readonly');

    // 状态区仍是最前（T-280 不倒退）
    expect(state.compareDocumentPosition(slot0) & FOLLOWING).toBeTruthy();
    expect(state.compareDocumentPosition(slot1) & FOLLOWING).toBeTruthy();
    expect(state.compareDocumentPosition(readonly) & FOLLOWING).toBeTruthy();
    // 只读卡在两个槽位之后（T-320 的新位置）
    expect(slot0.compareDocumentPosition(readonly) & FOLLOWING).toBeTruthy();
    expect(slot1.compareDocumentPosition(readonly) & FOLLOWING).toBeTruthy();
    // 它已不再压在状态区与槽位之间（反面断言，防这次改动被回退）
    expect(readonly.compareDocumentPosition(state) & FOLLOWING).toBeFalsy();
    expect(readonly.compareDocumentPosition(slot0) & FOLLOWING).toBeFalsy();
  });

  it('只读卡仍挂在参考图区里：在参考图块之后、概念入口之前', () => {
    renderStudio('style_and_comp');
    const readonly = screen.getByTestId('cover-prompt-readonly');
    expect(screen.getByTestId('cover-group-reference').compareDocumentPosition(readonly) & FOLLOWING).toBeTruthy();
    expect(readonly.compareDocumentPosition(screen.getByTestId('cover-group-director')) & FOLLOWING).toBeTruthy();
  });

  it('结果卡出现时，只读卡紧排在它之前（结果卡位置不变，T-265 不倒退）', async () => {
    renderStudio('style_and_comp');
    await pickCover();
    await waitFor(() => expect(analysisState()).toBe('done'));
    const card = screen.getByTestId('cover-analysis-card');
    const readonly = screen.getByTestId('cover-prompt-readonly');
    expect(readonly.compareDocumentPosition(card) & FOLLOWING).toBeTruthy();
    expect(card.compareDocumentPosition(readonly) & FOLLOWING).toBeFalsy();
    // 结果卡仍在两个槽位之后
    expect(screen.getByTestId('cover-ref-slot-1').compareDocumentPosition(card) & FOLLOWING).toBeTruthy();
  });

  it('反向守卫（源码级）：只读卡必须写在参考图块之后、结果卡之前', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/views/cover/CoverStudio.tsx'), 'utf8');
    const refAt = src.indexOf('<CoverReferenceBlock');
    const readonlyAt = src.indexOf('<CoverPromptReadonlyCard');
    const resultAt = src.indexOf('<CoverAnalysisResultCard');
    expect(refAt).toBeGreaterThan(0);
    expect(readonlyAt).toBeGreaterThan(0);
    expect(resultAt).toBeGreaterThan(0);
    expect(readonlyAt).toBeGreaterThan(refAt);
    expect(readonlyAt).toBeLessThan(resultAt);
    // 只有一份：挪动而不是复制
    expect(src.split('<CoverPromptReadonlyCard').length - 1).toBe(1);
    expect(src.split('<CoverReferenceBlock').length - 1).toBe(1);
  });
});

/* ── b 只读卡仍是唯一的一份说明卡，文案不变、没有输入控件 ─────────── */

describe('b 只读描述卡：全页唯一、文案不变、无输入控件', () => {
  it('用参考图形态有且只有 1 张，来回切也不许多出来', () => {
    renderStudio('style_and_comp');
    expect(screen.getAllByTestId('cover-prompt-readonly')).toHaveLength(1);
    const switchBox = screen.getByTestId('cover-approach-switch');
    fireEvent.click(within(switchBox).getByText('写描述'));
    expect(screen.queryAllByTestId('cover-prompt-readonly')).toHaveLength(0);
    fireEvent.click(within(switchBox).getByText('用参考图'));
    expect(screen.getAllByTestId('cover-prompt-readonly')).toHaveLength(1);
  });

  it('文案不变：仍是「提示词由系统自动生成」那段说明，且没有任何输入框', () => {
    renderStudio('style_and_comp');
    const card = screen.getByTestId('cover-prompt-readonly');
    expect(card).toHaveTextContent('提示词由系统自动生成');
    expect(within(card).queryByRole('textbox')).toBeNull();
    expect(within(card).queryByRole('button')).toBeNull();
  });
});
