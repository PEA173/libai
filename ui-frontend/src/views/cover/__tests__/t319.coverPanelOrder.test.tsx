// @vitest-environment jsdom
/**
 * T-319 · 封面参数面板的块顺序：切换器 → 作品与模型 → 本形态专属块 → 封面文字
 *
 * 用户现场抱怨：「写描述和用参考图这两个面板中的排版顺序不一样」。
 * 拍板结论（A 的加强版）：**作品与模型永远第一块，专属块永远第二块**，两形态逐块对称：
 *   写描述：  切换器 → 作品与模型 → 提示词块 → 封面文字 → 风格预设 → 参数 → 生成
 *   用参考图：切换器 → 作品与模型 → 参考图块 → 封面文字 → 风格预设 → 参数 → 生成
 *
 * 本文件锁的是「顺序本身」，不是「某块存在」：
 *  a. 写描述形态逐对比较（切换器→作品与模型→提示词→封面文字→形态状态）；
 *  b. 用参考图形态逐对比较（切换器→作品与模型→参考图块→封面文字）；确认没被改动带偏；
 *  c. 对称性：两形态「切换器后第一个块 = 作品与模型」「第二个块 = 本形态专属块」（参数化）；
 *  d. 提示词块全页唯一（不出现两份：DOM 与源码两头都钉）；
 *  e. 来回切两次，顺序每次都成立；
 *  f. 分析状态区仍在参考图区最前、且上面只压着一个块（不用滚就看得见，T-280 不倒退）。
 *
 * 反向验证（改完后手工做过，见交付说明）：把专属块挪回切换器正下方 ⇒ a 与 c 立刻红。
 */
import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { readFileSync } from 'fs';
import { resolve } from 'path';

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

vi.mock('@/services/rankingApi', () => ({
  getRanking: vi.fn(async () => ({
    books: [{ id: 'b1', name: '长夜行', author: '某作者', coverUrl: 'https://img.example/cover1.jpg' }],
  })),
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
import { coverPromptPanelUi } from '../coverPromptUiState';

const IMAGE_MODEL = {
  id: 'c-image', name: '生图模型', model: 'agnes-image-2.5-flash', provider: 'agnes',
  maxTokens: 4096, temperature: 1, capabilities: ['image'],
};
const VISION_MODEL = {
  id: 'c-vision', name: '看图模型', model: 'vision-a', provider: 'agnes',
  maxTokens: 8192, temperature: 1, capabilities: ['chat', 'vision'],
};
const NOVELS = [{ id: 'n1', title: '《长夜行》 作者：甲作者', author: '甲作者' }];

const renderStudio = () =>
  render(
    <MemoryRouter>
      <CoverStudio />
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
  (Element.prototype as any).scrollIntoView = vi.fn();
});

beforeEach(() => {
  h.models = [IMAGE_MODEL, VISION_MODEL];
  h.novels = NOVELS.map((n) => ({ ...n }));
  h.generateText2Image.mockReset().mockResolvedValue({ data: { image_url: 'https://img.example/cover.png' } });
  h.generateCoverV2.mockReset();
  sessionStorage.clear();
  localStorage.clear();
  coverPromptPanelUi.open = true;
});

/* ── 取「块」序列：只看顶层兄弟里带块级 testid 的那些 ─────────────── */

const panel = () => screen.getByTestId('cover-param-scroll');
/* 右栏已分步折叠（5 步手风琴）：块不再是滚动区顶层子节点，
   按文档序取全部块级 testid，顺序语义不变。 */
const topLevel = () =>
  Array.from(panel().querySelectorAll('[data-testid]')) as HTMLElement[];
const isBlock = (id: string | null): boolean =>
  !!id && /^(cover-group-|cover-approach-)/.test(id);
const blockIds = () => topLevel().map((el) => el.getAttribute('data-testid')).filter(isBlock) as string[];

/** 严格夹在 a 与 b 之间的块（不含两端）；用于「相邻，中间不夹别的块」 */
const blocksBetween = (a: HTMLElement, b: HTMLElement) =>
  topLevel()
    .filter((el) => a.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)
    .filter((el) => el.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    .map((el) => el.getAttribute('data-testid'))
    .filter(isBlock);

/** 逐对比较：左必须严格在右之前，且中间不夹别的块（allowed = 属于本形态专属区、允许夹在中间的块） */
const expectPair = (leftId: string, rightId: string, allowed: string[] = []) => {
  const left = screen.getByTestId(leftId);
  const right = screen.getByTestId(rightId);
  expect(left.compareDocumentPosition(right) & Node.DOCUMENT_POSITION_FOLLOWING, leftId + ' 应在 ' + rightId + ' 之前').toBeTruthy();
  expect(right.compareDocumentPosition(left) & Node.DOCUMENT_POSITION_FOLLOWING, rightId + ' 不该在 ' + leftId + ' 之前').toBeFalsy();
  expect(blocksBetween(left, right), leftId + ' 与 ' + rightId + ' 之间不该夹别的块').toEqual(allowed);
};

// 切换到指定形态：只在切换器内部找文字，避免命中形态状态卡里的同名文案
const switchTo = (label: '写描述' | '用参考图') =>
  fireEvent.click(within(screen.getByTestId('cover-approach-switch')).getByText(label));

/** 选一张参考图（仅作参考）：状态区在有图后才出现 */
const pickCoverOnly = async () => {
  const openers = await screen.findAllByRole('button', { name: /排行榜/ });
  fireEvent.click(openers[0]);
  const card = await waitFor(() => {
    const el = document.querySelector('[title^="长夜行 · "]') as HTMLElement | null;
    if (!el) throw new Error('picker card not ready');
    return el;
  });
  fireEvent.click(card);
  fireEvent.click(await screen.findByRole('button', { name: /仅作参考/ }));
};

/* ── a 写描述形态的 DOM 顺序 ───────────────────────────────────── */

describe('a 写描述：切换器 → 作品与模型 → 提示词块 → 封面文字（逐对比较）', () => {
  it('四对相邻关系逐对成立', () => {
    renderStudio();
    expectPair('cover-approach-switch', 'cover-group-novel-model');
    expectPair('cover-group-novel-model', 'cover-group-prompt');
    expectPair('cover-group-prompt', 'cover-group-cover-text');
    expectPair('cover-group-cover-text', 'cover-approach-status');
  });

  it('提示词块不再是「封面文字之后」——旧位置已作废（反面断言，防这次改动被回退）', () => {
    renderStudio();
    const prompt = screen.getByTestId('cover-group-prompt');
    const coverText = screen.getByTestId('cover-group-cover-text');
    expect(coverText.compareDocumentPosition(prompt) & Node.DOCUMENT_POSITION_FOLLOWING).toBeFalsy();
  });
});

/* ── b 用参考图形态的 DOM 顺序（确认没被带偏） ───────────────────── */

describe('b 用参考图：切换器 → 作品与模型 → 参考图块 → 封面文字（逐对比较）', () => {
  it('四对相邻关系逐对成立', () => {
    renderStudio();
    switchTo('用参考图');
    expectPair('cover-approach-switch', 'cover-group-novel-model');
    expectPair('cover-group-novel-model', 'cover-group-reference');
    // AI 艺术总监已随分步折叠移入第 4 步「风格与参数」，参考图块与封面文字之间不夹块。
    expectPair('cover-group-reference', 'cover-group-cover-text');
    expectPair('cover-group-cover-text', 'cover-approach-status');
  });

  it('参考图块也不再是「面板第一屏」——它现在排在作品与模型之后', () => {
    renderStudio();
    switchTo('用参考图');
    const ref = screen.getByTestId('cover-group-reference');
    expect(screen.getByTestId('cover-approach-switch').compareDocumentPosition(ref) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByTestId('cover-group-novel-model').compareDocumentPosition(ref) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

/* ── c 对称性：两形态前两块完全同构 ─────────────────────────────── */

describe('c 对称性：切换器后第一块 = 作品与模型，第二块 = 本形态专属块', () => {
  it.each([
    ['写描述', 'cover-group-prompt'],
    ['用参考图', 'cover-group-reference'],
  ])('%s 形态：第 1 块 / 第 2 块 都对得上', (label, dedicated) => {
    renderStudio();
    switchTo(label as '写描述' | '用参考图');
    const seq = blockIds();
    expect(seq[0]).toBe('cover-approach-switch');
    expect(seq[1]).toBe('cover-group-novel-model');
    expect(seq[2]).toBe(dedicated);
    // 专属块之后就是封面文字：两形态的「头三段」逐块同构（写描述形态专属块只有一块，
    // 参考图形态的专属区里还挂着状态/结果/概念入口，所以这里只钉「封面文字在专属块之后」）
    const coverText = screen.getByTestId('cover-group-cover-text');
    const dedicatedEl = screen.getByTestId(dedicated);
    expect(dedicatedEl.compareDocumentPosition(coverText) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('两形态的「作品与模型 → 专属块」中间块数相同（都是 0）', () => {
    renderStudio();
    const promptGap = blocksBetween(
      screen.getByTestId('cover-group-novel-model'),
      screen.getByTestId('cover-group-prompt'),
    );
    expect(promptGap).toEqual([]);
    switchTo('用参考图');
    const refGap = blocksBetween(
      screen.getByTestId('cover-group-novel-model'),
      screen.getByTestId('cover-group-reference'),
    );
    expect(refGap).toEqual([]);
  });
});

/* ── d 唯一性：提示词块不许留两份 ───────────────────────────────── */

describe('d 提示词块全页唯一', () => {
  it('写描述 1 份、用参考图 0 份，来回切也不许变多', () => {
    renderStudio();
    expect(screen.getAllByTestId('cover-group-prompt')).toHaveLength(1);
    expect(screen.getAllByTestId('cover-prompt-input')).toHaveLength(1);
    switchTo('用参考图');
    expect(screen.queryAllByTestId('cover-group-prompt')).toHaveLength(0);
    switchTo('写描述');
    expect(screen.getAllByTestId('cover-group-prompt')).toHaveLength(1);
  });

  it('源码级：CoverStudio 里 <CoverPromptBlock> 只渲染一次，且没有内联复制一份', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/views/cover/CoverStudio.tsx'), 'utf8');
    expect(src.split('<CoverPromptBlock').length - 1).toBe(1);
    expect(src.split('data-testid="cover-group-prompt"').length - 1).toBe(0);
    expect(src.split('<CoverReferenceBlock').length - 1).toBe(1);
  });
});

/* ── e 切形态后顺序仍成立 ───────────────────────────────────────── */

describe('e 来回切两次，顺序每次都成立', () => {
  it('写描述 → 用参考图 → 写描述 → 用参考图 → 写描述：每次头三段都对', () => {
    renderStudio();
    const check = (dedicated: string) => {
      const seq = blockIds();
      expect(seq[0]).toBe('cover-approach-switch');
      expect(seq[1]).toBe('cover-group-novel-model');
      expect(seq[2]).toBe(dedicated);
    };
    check('cover-group-prompt');
    for (let i = 0; i < 2; i++) {
      switchTo('用参考图');
      check('cover-group-reference');
      switchTo('写描述');
      check('cover-group-prompt');
    }
  });
});

/* ── f 分析状态区仍不用滚就看得见 ───────────────────────────────── */

describe('f 分析状态区：仍在参考图区最前，且上面只压着一个块', () => {
  it('结构断言（T-280 不倒退）：状态区在参考图块与两个槽位之前', async () => {
    renderStudio();
    switchTo('用参考图');
    await pickCoverOnly();
    const state = screen.getByTestId('cover-analysis-state');
    expect(state.compareDocumentPosition(screen.getByTestId('cover-group-reference')) & 4).toBeTruthy();
    expect(state.compareDocumentPosition(screen.getByTestId('cover-ref-slot-0')) & 4).toBeTruthy();
    expect(state.compareDocumentPosition(screen.getByTestId('cover-ref-slot-1')) & 4).toBeTruthy();
    expect(state.compareDocumentPosition(screen.getByTestId('cover-ref-weight-block')) & 4).toBeTruthy();
  });

  /**
   * jsdom 没有排版引擎，量不出像素；这里钉的是「几何前提」：
   * 状态区上面压着的块只能是「切换器 + 作品与模型」这两个，多一个就说明第一屏被挤下去了。
   * 真实像素（top/bottom vs 视口高度）由浏览器实测，数字见交付说明。
   */
  it('几何前提：状态区上方只有切换器 + 作品与模型两块（不多压一块）', async () => {
    renderStudio();
    switchTo('用参考图');
    await pickCoverOnly();
    const state = screen.getByTestId('cover-analysis-state');
    const above = topLevel()
      .filter((el) => el.compareDocumentPosition(state) & Node.DOCUMENT_POSITION_FOLLOWING)
      .map((el) => el.getAttribute('data-testid'))
      .filter(isBlock);
    expect(above).toEqual(['cover-approach-switch', 'cover-group-novel-model']);
  });
});
