// @vitest-environment jsdom
/**
 * T-425 · 封面分析失败：说法要能指向下一步，界面不许出现上游原文
 *
 * 现场（真机取证，2026 现行版本）：
 *   · 本机视觉引擎（llama-server，127.0.0.1:8090）没起；
 *   · POST /api/cover/analyze-style ⇒ HTTP 503，body.detail =
 *     「AI 服务暂时不可用，请稍后重试或使用本地模型。 (Last error: All connection attempts failed)」；
 *   · 界面同时弹两条横幅：橙条照抄上面那句（半截英文「connection attempts failed)」），
 *     红条说「分析服务暂时繁忙，请稍后再试」——两条都不告诉用户下一步做什么。
 *
 * 本文件锁五件事：
 *  a. 四类失败各一条：界面显示对应中性说法 + 可执行下一步（参数化 4 例）；
 *  b. 界面不含上游原文（connection attempts failed / ECONNREFUSED / 端点 URL）；
 *  c. 「再试一次」真的重发（第二次请求断言）；
 *  d. 认不出的失败只给 unknown 人话，不猜原因、不回显后端原文；
 *  e. 失败说法与后端常量逐字一致（读 backend/app/api/cover.py 对齐，防漂移）。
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
import {
  COVER_ANALYZE_FAILURE_COPY,
  type CoverAnalyzeFailureKind,
} from '@/design-system/copy/plainCopy';
import { classifyAnalyzeFailure, analyzeFailureCopyOf } from '../coverAnalyzeFailure';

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

const renderStudio = () =>
  render(
    <MemoryRouter>
      <CoverStudio initialMode="style_and_comp" />
    </MemoryRouter>,
  );

const analysisState = () => screen.getByTestId('cover-analysis-state').getAttribute('data-state');

const pickCoverAndAnalyze = async () => {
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

/** 真机 503 的原始 detail（截图里那条） */
const REAL_UPSTREAM_LEAK =
  'AI 服务暂时不可用，请稍后重试或使用本地模型。 (Last error: All connection attempts failed)';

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
  h.models = [VISION_MODEL];
  h.novels = NOVELS.map((n) => ({ ...n }));
  h.generateText2Image.mockReset().mockResolvedValue({ data: { image_url: 'https://img.example/cover.png' } });
  h.generateCoverV2.mockReset().mockResolvedValue({ data: { image_url: 'https://img.example/v2.png', prompt_used: 'p' } });
  h.coverDirector.mockReset().mockResolvedValue({
    code: 0, message: '', data: { novel_title: '', genre: '', synopsis: '', concepts: [] },
  });
  h.analyzeCoverStyle.mockReset().mockResolvedValue(visionEnvelope());
  sessionStorage.clear();
  localStorage.clear();
  (Element.prototype as any).scrollIntoView = vi.fn();
});

/* ── a. 四类失败各一条：中性说法 + 可执行下一步 ─────────────────── */

const FOUR_KINDS: { kind: CoverAnalyzeFailureKind; backendDetail: string }[] = [
  { kind: 'local_model_down', backendDetail: '本机视觉模型没在运行' },
  { kind: 'upstream_unreachable', backendDetail: '连不上分析用的模型服务' },
  { kind: 'upstream_rejected', backendDetail: '模型服务拒绝了这次分析' },
  { kind: 'timeout', backendDetail: '这次分析超时了' },
];

describe('a 四类失败各自给「说法 + 下一步」', () => {
  it.each(FOUR_KINDS)('$kind：界面显示 $backendDetail 与对应下一步', async ({ kind, backendDetail }) => {
    h.analyzeCoverStyle.mockRejectedValue({
      response: { status: 502, data: { success: false, detail: backendDetail } },
    });
    renderStudio();
    await pickCoverAndAnalyze();
    await waitFor(() => expect(analysisState()).toBe('failed'));

    const box = screen.getByTestId('cover-analysis-state');
    expect(box.textContent).toContain(backendDetail);
    expect(box.textContent).toContain(COVER_ANALYZE_FAILURE_COPY[kind].action);
    // 每一类都必须给出「下一步」这一句，而不是只有「忙/失败」
    expect(COVER_ANALYZE_FAILURE_COPY[kind].action.length).toBeGreaterThan(0);
  });

  it('四类的说法与下一步互不相同（不能都塌成一句「繁忙」）', () => {
    const kinds: CoverAnalyzeFailureKind[] = ['local_model_down', 'upstream_unreachable', 'upstream_rejected', 'timeout'];
    const messages = kinds.map((k) => COVER_ANALYZE_FAILURE_COPY[k].message);
    const actions = kinds.map((k) => COVER_ANALYZE_FAILURE_COPY[k].action);
    expect(new Set(messages).size).toBe(4);
    expect(new Set(actions).size).toBe(4);
  });
});

/* ── b. 界面不含上游原文 ──────────────────────────────────────── */

describe('b 界面不含上游原文', () => {
  it('真机那句 (Last error: All connection attempts failed) 不许出现在界面上', async () => {
    h.analyzeCoverStyle.mockRejectedValue({
      response: { status: 503, data: { success: false, detail: REAL_UPSTREAM_LEAK } },
    });
    renderStudio();
    await pickCoverAndAnalyze();
    await waitFor(() => expect(analysisState()).toBe('failed'));

    const text = screen.getByTestId('cover-analysis-state').textContent || '';
    for (const banned of [
      'connection attempts failed',
      'Last error',
      'ECONNREFUSED',
      'http',
      'HTTP',
      '8090',
      '127.0.0.1',
      'chat/completions',
    ]) {
      expect(text).not.toContain(banned);
    }
    // 认不出原因就说人话：不猜、不编
    expect(text).toContain(COVER_ANALYZE_FAILURE_COPY.unknown.message);
    expect(text).toContain(COVER_ANALYZE_FAILURE_COPY.unknown.action);
  });

  it('分类器永远不把原文当类别：乱字符串一律 unknown', () => {
    const err = { response: { data: { detail: REAL_UPSTREAM_LEAK } } };
    expect(classifyAnalyzeFailure(err)).toBe('unknown');
    expect(classifyAnalyzeFailure(undefined)).toBe('unknown');
    expect(classifyAnalyzeFailure({ response: { data: {} } })).toBe('unknown');
    // 不含任何上游原文片段
    expect(analyzeFailureCopyOf(classifyAnalyzeFailure(err)).message).not.toContain('connection');
  });
});

/* ── c. 「再试一次」真的重发 ──────────────────────────────────── */

describe('c 「再试一次」真的重发一次请求', () => {
  it('失败后点「再试一次」⇒ analyzeCoverStyle 被第二次调用，并如实更新状态', async () => {
    h.analyzeCoverStyle.mockRejectedValueOnce({
      response: { status: 502, data: { detail: '本机视觉模型没在运行' } },
    });
    renderStudio();
    await pickCoverAndAnalyze();
    await waitFor(() => expect(analysisState()).toBe('failed'));
    expect(h.analyzeCoverStyle).toHaveBeenCalledTimes(1);

    h.analyzeCoverStyle.mockResolvedValueOnce(visionEnvelope());
    fireEvent.click(within(screen.getByTestId('cover-analysis-state')).getByRole('button', { name: '再试一次' }));

    await waitFor(() => expect(h.analyzeCoverStyle).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(analysisState()).toBe('done'));
    expect(screen.getByTestId('cover-analysis-card')).toBeInTheDocument();
  });
});

/* ── e. 与后端常量逐字对齐（防两边说法漂移）────────────────────── */

describe('e 前后端同一句话', () => {
  it('后端 cover.py 的四类说法与 plainCopy 逐字相同', () => {
    const src = readFileSync(
      resolve(process.cwd(), '../backend/app/api/cover.py'),
      'utf8',
    );
    const backendMessages = [
      '本机视觉模型没在运行',
      '本机视觉模型还在加载',
      '连不上分析用的模型服务',
      '模型服务拒绝了这次分析',
      '这次分析超时了',
      '模型回了看不清的内容',
    ];
    for (const msg of backendMessages) {
      expect(src).toContain(msg);
    }
    const frontendMessages = (Object.keys(COVER_ANALYZE_FAILURE_COPY) as CoverAnalyzeFailureKind[])
      .map((k) => COVER_ANALYZE_FAILURE_COPY[k].message);
    for (const msg of backendMessages) {
      if (msg === '这次没分析成功，可以再试一次') continue;
      expect(frontendMessages).toContain(msg);
    }
  });
});
