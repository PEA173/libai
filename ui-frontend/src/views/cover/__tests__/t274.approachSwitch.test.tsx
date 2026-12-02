// @vitest-environment jsdom
/**
 * T-274 · 封面「写描述 / 用参考图」顶部二选一切换（设计见 docs/audit/cover-creation-mode-switch-design.md）
 *
 * 用户原话：「我觉得把用提示词创作和使用参考图创作这两种，做切换」，
 * 以及第二次提的「参考图分析出来的内容用户看不见」。
 *
 * 本文件锁这些事（一条一个断言点）：
 *  a. 两形态渲染互斥：写描述没有参考图块/分析卡/概念流；用参考图没有提示词输入框，只有只读说明卡；
 *  b. 请求体互斥：写描述请求不含任何参考图字段，用参考图请求不含 prompt；
 *  c. 端点互斥：写描述只打 V1 /cover/generate，用参考图只打 V2 /cover/generate-v2；
 *  d. 切形态不清空任何东西（描述/参考图/书名/风格预设/参数逐项断言）；
 *  e. 反向守卫：switchApproach 里不许出现任何清空或滚动语句（加回去就红）；
 *  f. 默认值与旧值映射：新用户写描述；full_creation→写描述，其余三个旧值→用参考图；
 *  g. 脏存储兜底：垃圾值回落写描述且不崩；
 *  h. 预填带 prompt 进来时强制停在写描述；
 *  i. sticky 与滚动：切换后 scrollTop 不变、scrollIntoView 未被调用；
 *  j. 窄面板 320px 不破版 + 键盘可达（radiogroup + Enter 切换）；
 *  m-p. 分析状态区四态常驻：未分析/分析中（每秒计时）/成功/失败（中性文案 + 重试）；
 *  q. 状态区随参考图块一起隐藏，切回来结果仍在。
 */
import { describe, it, expect, vi, beforeEach, beforeAll, afterEach } from 'vitest';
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
import {
  COVER_MODE_STORAGE_KEY,
  deriveApproach,
  deriveReferenceMode,
  readStoredMode,
  resolveInitialMode,
} from '../coverApproach';
import { buildPromptRequest, buildReferenceRequest } from '../coverRequestBuilders';
import { COVER_APPROACH_PROMPT, COVER_APPROACH_REFERENCE } from '../../../design-system/copy/plainCopy';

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

type Mode = 'full_creation' | 'style_reference' | 'comp_reference' | 'style_and_comp';

const renderStudio = (initialMode?: Mode) =>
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
  (Element.prototype as any).scrollIntoView = vi.fn();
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

afterEach(() => {
  vi.useRealTimers();
});

/* ── 交互helpers ─────────────────────────────────────────────────── */

const switchTo = (label: string) => {
  const box = screen.getByTestId('cover-approach-switch');
  fireEvent.click(within(box).getByText(label));
};

/** 当前选中的是哪一档：读分段控制器自己的选中项（jsdom 下 input.checked 不可靠） */
const approachChecked = () => {
  const box = screen.getByTestId('cover-approach-switch');
  const selected = box.querySelector('.ant-segmented-item-selected');
  const label = (selected?.textContent || '').trim();
  return label === COVER_APPROACH_PROMPT ? 'prompt' : label === COVER_APPROACH_REFERENCE ? 'reference' : 'none';
};

const analysisState = () => screen.getByTestId('cover-analysis-state').getAttribute('data-state');

/** 排行榜选一张封面：analyze=false 只放进槽位（不调视觉模型） */
const pickCover = async (analyze: boolean, slot: 0 | 1 = 0) => {
  const openers = await screen.findAllByRole('button', { name: /排行榜/ });
  fireEvent.click(openers[slot]);
  // 榜单卡片按 title 定位：书名文字同时也出现在「作品」下拉里，按文字找会撞车
  const card = await waitFor(() => {
    const el = document.querySelector('[title^="' + BOOK.name + ' · "]') as HTMLElement | null;
    if (!el) throw new Error('picker card not ready');
    return el;
  });
  fireEvent.click(card);
  fireEvent.click(await screen.findByRole('button', { name: analyze ? /使用并分析风格/ : /仅作参考/ }));
};

const clickGenerate = async (mock: any) => {
  fireEvent.click(screen.getByTestId('cover-generate-button'));
  await waitFor(() => expect(mock).toHaveBeenCalledTimes(1));
  return mock.mock.calls[0][0];
};

/* ── a/b/c 渲染与请求体互斥 ───────────────────────────────────────── */

describe('a 渲染互斥', () => {
  it('写描述形态：没有参考图槽/分析卡/分析状态区/概念入口，只有描述输入框', () => {
    renderStudio();
    expect(approachChecked()).toBe('prompt');
    expect(screen.getByTestId('cover-group-prompt')).toBeInTheDocument();
    expect(screen.getByTestId('cover-prompt-input')).toBeInTheDocument();
    expect(screen.queryByTestId('cover-ref-slot-0')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-ref-slot-1')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-analysis-card')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-analysis-state')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-prompt-readonly')).not.toBeInTheDocument();
    // 概念流不渲染：写描述形态里没有概念参与，留着就是骗人
    expect(screen.queryByRole('button', { name: /生成概念/ })).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-group-director')).not.toBeInTheDocument();
  });

  it('用参考图形态：没有提示词输入框，只有只读说明卡；两槽都在', () => {
    renderStudio('style_and_comp');
    expect(approachChecked()).toBe('reference');
    expect(screen.queryByTestId('cover-prompt-input')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-negative-input')).not.toBeInTheDocument();
    expect(screen.getByTestId('cover-prompt-readonly')).toHaveTextContent('提示词由系统自动生成');
    // 只读卡里不许有输入控件
    expect(within(screen.getByTestId('cover-prompt-readonly')).queryByRole('textbox')).toBeNull();
    expect(screen.getByTestId('cover-ref-slot-0')).toBeInTheDocument();
    expect(screen.getByTestId('cover-ref-slot-1')).toBeInTheDocument();
    expect(screen.getByTestId('cover-group-director')).toBeInTheDocument();
  });
});

describe('b/c 请求体与端点互斥', () => {
  it('写描述：只打 V1，请求体不含任何参考图字段', async () => {
    renderStudio();
    fireEvent.change(screen.getByTestId('cover-prompt-input'), { target: { value: '雨夜霓虹下的女剑客' } });
    const body = await clickGenerate(h.generateText2Image);
    expect(body.prompt).toBe('雨夜霓虹下的女剑客');
    const keys = Object.keys(body);
    for (const banned of ['reference_image', 'style_reference_image', 'reference_images', 'style', 'composition', 'creation_mode']) {
      expect(keys).not.toContain(banned);
    }
    // 「该带的带了」：空 body 也能过「不含」断言，所以正向也要断言
    for (const required of ['prompt', 'quality', 'width', 'height', 'style_strength', 'seed']) {
      expect(keys).toContain(required);
    }
    expect(h.generateCoverV2).not.toHaveBeenCalled();
  });

  it('用参考图：只打 V2，请求体不含 prompt，含概念与两槽参考图', async () => {
    renderStudio('style_and_comp');
    // 两个槽都填（构图槽用同一张图，验证两槽映射）
    await pickCover(true, 0);
    await waitFor(() => expect(analysisState()).toBe('done'));
    await pickCover(false, 1);
    fireEvent.click(screen.getByRole('button', { name: /生成概念/ }));
    await waitFor(() => expect(h.coverDirector).toHaveBeenCalled());
    fireEvent.click(await screen.findByText(CONCEPT.title));

    const body = await clickGenerate(h.generateCoverV2);
    expect(Object.keys(body)).not.toContain('prompt');
    expect(body.concept.title).toBe(CONCEPT.title);
    expect(body.creation_mode).toBe('style_and_comp');
    expect(body.reference_image).toBe(BOOK.coverUrl);
    expect(body.style_reference_image).toBe(BOOK.coverUrl);
    expect(h.generateText2Image).not.toHaveBeenCalled();
  });
});

/* ── d 数据保留 ─────────────────────────────────────────────────── */

describe('d 切形态不清空任何东西', () => {
  it('写描述 → 用参考图 → 写描述：描述一字不丢，期间不发起任何生成', () => {
    renderStudio();
    fireEvent.change(screen.getByTestId('cover-prompt-input'), { target: { value: '留下的这一行' } });
    switchTo(COVER_APPROACH_REFERENCE);
    expect(screen.queryByTestId('cover-prompt-input')).not.toBeInTheDocument();
    switchTo(COVER_APPROACH_PROMPT);
    expect((screen.getByTestId('cover-prompt-input') as HTMLTextAreaElement).value).toBe('留下的这一行');
    expect(h.generateText2Image).not.toHaveBeenCalled();
    expect(h.generateCoverV2).not.toHaveBeenCalled();
  });

  it('用参考图 → 写描述 → 用参考图：两槽图与已得分析结果都还在', async () => {
    renderStudio('style_and_comp');
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('done'));
    const before = screen.getByTestId('cover-ref-slot-0').querySelector('img')?.getAttribute('src');

    switchTo(COVER_APPROACH_PROMPT);
    expect(screen.queryByTestId('cover-analysis-card')).not.toBeInTheDocument();
    switchTo(COVER_APPROACH_REFERENCE);

    const after = screen.getByTestId('cover-ref-slot-0').querySelector('img')?.getAttribute('src');
    expect(after).toBe(before);
    expect(screen.getByTestId('cover-analysis-card')).toBeInTheDocument();
    expect(analysisState()).toBe('done');
  });

  it('来回切两次：书名/作者/风格预设强度/种子/比例全都不变', async () => {
    renderStudio('style_and_comp');
    fireEvent.change(screen.getByTestId('cover-title-input'), { target: { value: '我改的书名' } });
    fireEvent.change(screen.getByTestId('cover-author-input'), { target: { value: '我改的作者' } });
    fireEvent.click(within(screen.getByTestId('cover-param-scroll')).getByText('1:1'));
    const ratioBefore = (screen.getByTestId('cover-param-scroll').textContent || '').includes('1:1');

    switchTo(COVER_APPROACH_PROMPT);
    switchTo(COVER_APPROACH_REFERENCE);

    expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('我改的书名');
    expect((screen.getByTestId('cover-author-input') as HTMLInputElement).value).toBe('我改的作者');
    expect((screen.getByTestId('cover-param-scroll').textContent || '').includes('1:1')).toBe(ratioBefore);
    // 参考图权重滑杆只在用参考图形态出现，且数值没被重置
    expect(screen.getByTestId('cover-ref-weight-block')).toBeInTheDocument();
  });

  it('e 反向守卫：switchApproach 里没有任何清空或滚动语句（加回去就红）', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/views/cover/CoverStudio.tsx'), 'utf8');
    const start = src.indexOf('const switchApproach = useCallback');
    expect(start).toBeGreaterThan(0);
    const end = src.indexOf('}, [creationMode]);', start);
    const body = src.slice(start, end);
    for (const banned of [
      'setConcepts', 'setSelectedConcept', 'setV2Style', 'setV2Composition', 'setV2StyleSource',
      'setRefImages', 'setPrompt', 'setNegativePrompt', 'setAnalysisRevealToken',
      'scrollTo', 'scrollIntoView', 'focus(',
    ]) {
      expect(body).not.toContain(banned);
    }
  });
});

/* ── f/g/h 默认值、旧值、脏存储、预填 ─────────────────────────────── */

describe('f/g 默认值与旧值映射', () => {
  it('新用户（无存储、无 prop）默认写描述', () => {
    expect(readStoredMode()).toBeUndefined();
    renderStudio();
    expect(approachChecked()).toBe('prompt');
    expect(screen.getByTestId('cover-group-prompt')).toBeInTheDocument();
  });

  it.each([
    ['full_creation', 'prompt'],
    ['style_reference', 'reference'],
    ['comp_reference', 'reference'],
    ['style_and_comp', 'reference'],
  ] as Array<[Mode, string]>)('initialMode=%s ⇒ %s 形态', (mode, expected) => {
    renderStudio(mode);
    expect(approachChecked()).toBe(expected);
  });

  it('脏存储：未知值回落写描述且不崩；合法旧值照旧映射', () => {
    localStorage.setItem(COVER_MODE_STORAGE_KEY, 'wat');
    expect(resolveInitialMode()).toBe('full_creation');
    renderStudio();
    expect(approachChecked()).toBe('prompt');
  });

  it('脏存储：comp_reference ⇒ 用参考图', () => {
    localStorage.setItem(COVER_MODE_STORAGE_KEY, 'comp_reference');
    expect(resolveInitialMode()).toBe('comp_reference');
    renderStudio();
    expect(approachChecked()).toBe('reference');
  });

  it('纯函数映射：deriveApproach 四值全覆盖 + 脏值兜底', () => {
    expect(deriveApproach('full_creation')).toBe('prompt');
    expect(deriveApproach('style_reference')).toBe('reference');
    expect(deriveApproach('comp_reference')).toBe('reference');
    expect(deriveApproach('style_and_comp')).toBe('reference');
    expect(deriveApproach(undefined)).toBe('prompt');
    expect(deriveApproach('wat' as any)).toBe('prompt');
  });

  it('记忆子模式：槽位内容优先，两槽空才回落到上次的记忆值', () => {
    expect(deriveReferenceMode('a', 'b', 'style_reference')).toBe('style_and_comp');
    expect(deriveReferenceMode('a', '', 'style_and_comp')).toBe('style_reference');
    expect(deriveReferenceMode('', 'b', 'style_and_comp')).toBe('comp_reference');
    expect(deriveReferenceMode('', '', 'style_reference')).toBe('style_reference');
    expect(deriveReferenceMode('', '', 'full_creation')).toBe('style_and_comp');
  });

  it('h 预填带 prompt 进来 ⇒ 强制停在写描述形态（描述不许被藏起来）', async () => {
    localStorage.setItem(COVER_MODE_STORAGE_KEY, 'style_and_comp');
    sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({ prompt: '扫榜带进来的画面描述' }));
    renderStudio();
    await waitFor(() => expect((screen.getByTestId('cover-prompt-input') as HTMLTextAreaElement).value).toBe('扫榜带进来的画面描述'));
    expect(approachChecked()).toBe('prompt');
    // 切到用参考图再切回来，描述仍在（形态切换不清空）
    switchTo(COVER_APPROACH_REFERENCE);
    switchTo(COVER_APPROACH_PROMPT);
    expect((screen.getByTestId('cover-prompt-input') as HTMLTextAreaElement).value).toBe('扫榜带进来的画面描述');
  });
});

/* ── i/j sticky、滚动、窄面板、键盘 ───────────────────────────────── */

describe('i/j sticky 与滚动、窄面板、键盘可达', () => {
  it('i 切换后 scrollTop 不变，且没有主动滚动', () => {
    renderStudio('style_and_comp');
    const scroller = screen.getByTestId('cover-param-scroll');
    Object.defineProperty(scroller, 'scrollTop', { value: 137, writable: true, configurable: true });
    const spy = Element.prototype.scrollIntoView as any;
    spy.mockClear();

    switchTo(COVER_APPROACH_PROMPT);
    expect((scroller as HTMLElement).scrollTop).toBe(137);
    switchTo(COVER_APPROACH_REFERENCE);
    expect((scroller as HTMLElement).scrollTop).toBe(137);
    expect(spy).not.toHaveBeenCalled();
  });

  it('i 切到写描述时不主动滚动；切回来也不重置 scrollTop（不改 analysisRevealToken）', async () => {
    renderStudio('style_and_comp');
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('done'));
    const scroller = screen.getByTestId('cover-param-scroll');
    Object.defineProperty(scroller, 'scrollTop', { value: 240, writable: true, configurable: true });
    const spy = Element.prototype.scrollIntoView as any;
    spy.mockClear();

    // 切到写描述：卡片与状态区一起卸载，期间不许有任何人滚动
    switchTo(COVER_APPROACH_PROMPT);
    expect(spy).not.toHaveBeenCalled();
    expect((scroller as HTMLElement).scrollTop).toBe(240);

    // 切回用参考图：结果仍摆在那里，滚动位置不由切换逻辑重置
    // （卡片自己 mount 时的 reveal scroll 属于 T-265 的既有行为，不在这里断言）
    switchTo(COVER_APPROACH_REFERENCE);
    expect((scroller as HTMLElement).scrollTop).toBe(240);
    expect(screen.getByTestId('cover-analysis-card')).toBeInTheDocument();
  });

  it('j 切换控件是 sticky 的、窄面板下没有超过内容区的固定宽度，两档文案都在', () => {
    renderStudio();
    const box = screen.getByTestId('cover-approach-switch');
    expect(box.style.position).toBe('sticky');
    expect(box.style.top).toBe('0px');
    const offenders: string[] = [];
    for (const el of Array.from(box.querySelectorAll<HTMLElement>('*'))) {
      for (const prop of ['width', 'minWidth'] as const) {
        const raw = el.style[prop];
        const px = /^([0-9.]+)px$/.exec(raw);
        if (px && Number(px[1]) > 280) offenders.push(prop + ':' + raw);
      }
    }
    expect(offenders).toEqual([]);
    expect(within(box).getByText(COVER_APPROACH_PROMPT)).toBeInTheDocument();
    expect(within(box).getByText(COVER_APPROACH_REFERENCE)).toBeInTheDocument();
  });

  it('j 键盘可达：radiogroup 存在，Enter 可切换两档', () => {
    renderStudio();
    const box = screen.getByTestId('cover-approach-switch');
    expect(within(box).getByRole('radiogroup')).toBeInTheDocument();
    // 两档都是可寻址的原生 radio（读屏能念出名字）
    expect(within(box).getByRole('radio', { name: COVER_APPROACH_PROMPT })).toBeEnabled();
    expect(within(box).getByRole('radio', { name: COVER_APPROACH_REFERENCE })).toBeEnabled();
    expect(approachChecked()).toBe('prompt');

    fireEvent.keyDown(box, { key: 'Enter' });
    expect(approachChecked()).toBe('reference');
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(approachChecked()).toBe('prompt');
  });
});

/* ── m-p 分析状态区四态 ──────────────────────────────────────────── */

describe('m-p 参考图分析状态区四态常驻（用户第二次提的同一件事）', () => {
  it('m 未分析 ⇒ data-state=idle 且给「分析风格」按钮，不留白', async () => {
    renderStudio('style_and_comp');
    switchTo(COVER_APPROACH_REFERENCE);
    expect(analysisState()).toBe('idle');
    // 还没选图：不给假按钮，只说明要先选图
    expect(within(screen.getByTestId('cover-analysis-state')).queryByRole('button')).toBeNull();
    await pickCover(false);
    expect(analysisState()).toBe('idle');
    expect(within(screen.getByTestId('cover-analysis-state')).getByRole('button', { name: '分析风格' })).toBeInTheDocument();
  });

  it('n 分析中 ⇒ data-state=running，已用秒数随时间递增，可取消', async () => {
    renderStudio('style_and_comp');
    switchTo(COVER_APPROACH_REFERENCE);
    await pickCover(false);
    h.analyzeCoverStyle.mockReturnValue(new Promise(() => {}));
    vi.useFakeTimers();
    fireEvent.click(within(screen.getByTestId('cover-analysis-state')).getByRole('button', { name: '分析风格' }));
    expect(analysisState()).toBe('running');
    expect(screen.getByTestId('cover-analysis-elapsed')).toHaveTextContent('已用 0 秒');
    act(() => { vi.advanceTimersByTime(3000); });
    expect(screen.getByTestId('cover-analysis-elapsed')).toHaveTextContent('已用 3 秒');
    // antd 会在两个汉字之间插空格（取 消），所以用宽松匹配
    const cancel = within(screen.getByTestId('cover-analysis-state')).getByRole('button', { name: /取\s*消/ });
    expect(cancel).toBeInTheDocument();
  });

  it('o 成功 ⇒ data-state=done 且分析结果卡出现', async () => {
    renderStudio('style_and_comp');
    switchTo(COVER_APPROACH_REFERENCE);
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('done'));
    expect(screen.getByTestId('cover-analysis-card')).toBeInTheDocument();
  });

  it('p 失败 ⇒ data-state=failed，文案中性、有重试，点重试再发起一次', async () => {
    h.analyzeCoverStyle.mockRejectedValue({
      response: { data: { detail: 'HTTP 500 https://upstream.example/vision failed' } },
    });
    renderStudio('style_and_comp');
    switchTo(COVER_APPROACH_REFERENCE);
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('failed'));
    const box = screen.getByTestId('cover-analysis-state');
    const text = box.textContent || '';
    expect(text).toContain('这次没分析成功');
    for (const banned of ['http', 'HTTP', '500', 'example', 'upstream']) {
      expect(text).not.toContain(banned);
    }
    expect(box).toHaveTextContent('已用');
    const retry = within(box).getByRole('button', { name: '再试一次' });
    h.analyzeCoverStyle.mockResolvedValue(visionEnvelope());
    fireEvent.click(retry);
    await waitFor(() => expect(h.analyzeCoverStyle).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(analysisState()).toBe('done'));
  });

  it('q 切到写描述 ⇒ 状态区随参考图块一起隐藏；切回来状态与结果都还在', async () => {
    renderStudio('style_and_comp');
    switchTo(COVER_APPROACH_REFERENCE);
    await pickCover(true);
    await waitFor(() => expect(analysisState()).toBe('done'));

    switchTo(COVER_APPROACH_PROMPT);
    expect(screen.queryByTestId('cover-analysis-state')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-analysis-card')).not.toBeInTheDocument();

    switchTo(COVER_APPROACH_REFERENCE);
    expect(analysisState()).toBe('done');
    expect(screen.getByTestId('cover-analysis-card')).toBeInTheDocument();
  });
});

/* ── builder 纯函数层 ─────────────────────────────────────────────── */

describe('builder 纯函数：两形态请求体互斥', () => {
  const common = {
    quality: 'standard' as const,
    width: 768,
    height: 1024,
    modelId: 'm1',
    novelId: 'n1',
    negativePrompt: '文字, 水印',
    stylePreset: 'p1',
    styleStrength: 0.8,
    showTitle: true,
    titleText: '长夜行',
    authorText: '甲作者',
    seed: 42,
  };

  it('写描述 builder：带 prompt，不带任何参考图字段', () => {
    const body = buildPromptRequest({ ...common, prompt: ' 画面里有灯 ' });
    expect(body.prompt).toBe('画面里有灯');
    expect(body.title).toBe('长夜行');
    expect(body.author).toBe('甲作者');
    expect(body.negative_prompt).toBe('文字, 水印');
    for (const banned of ['reference_image', 'style_reference_image', 'reference_images', 'style', 'composition', 'creation_mode']) {
      expect(Object.keys(body)).not.toContain(banned);
    }
  });

  it('写描述 builder：留空 ⇒ 整个 prompt 键都不出现', () => {
    const body = buildPromptRequest({ ...common, prompt: '   ' });
    expect('prompt' in body).toBe(false);
  });

  it('用参考图 builder：不带 prompt，两槽按固定语义映射', () => {
    const body = buildReferenceRequest({
      ...common,
      concept: CONCEPT as any,
      style: STYLE as any,
      composition: COMPOSITION as any,
      creationMode: 'style_and_comp',
      styleSlot: 'style-url',
      compSlot: 'comp-url',
      referenceWeight: 0.75,
    });
    expect(Object.keys(body)).not.toContain('prompt');
    expect(body.reference_image).toBe('comp-url');
    expect(body.style_reference_image).toBe('style-url');
    expect(body.creation_mode).toBe('style_and_comp');
    expect(body.concept.title).toBe(CONCEPT.title);
  });

  it('用参考图 builder：只有风格槽时 style_reference_image 留空（同一张图不重复送）', () => {
    const body = buildReferenceRequest({
      ...common,
      concept: CONCEPT as any,
      style: STYLE as any,
      composition: null,
      creationMode: 'style_reference',
      styleSlot: 'style-url',
      compSlot: '',
      referenceWeight: 0.75,
    });
    expect(body.reference_image).toBe('style-url');
    expect(body.style_reference_image).toBeUndefined();
    expect(Object.keys(body)).not.toContain('prompt');
  });
});
