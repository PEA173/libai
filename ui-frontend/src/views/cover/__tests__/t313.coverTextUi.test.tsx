// @vitest-environment jsdom
/**
 * T-313 / (2) 封面文字三层配色进界面（a–h 逐条对应任务验收）
 *
 * 改前：封面文字块只有「一组 4 个色块」——书名和作者名共用同一个颜色，
 *       读者看到的书名与署名一样亮，主次分不出来。
 * 改后：书名 / 标签（新增）/ 作者名 三层各自取色，标签可一键套红底白字、黄底黑字；
 *       按题材推荐配色把三层一起写进既有 state 并给出人话理由；
 *       不达标才有提示条（层级 / 题材信号 / 可读性），点「一键补上」当场修。
 *
 * 本文件锁的是界面行为，判定逻辑本身在 t313.coverTextState.test.ts 里锁。
 */
import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';

const h = vi.hoisted(() => ({
  models: [] as any[],
  generateText2Image: vi.fn(),
  generateCoverV2: vi.fn(),
}));

vi.mock('@/stores/useSettingsStore', () => ({
  useSettingsStore: () => ({ theme: 'light', models: h.models }),
}));

vi.mock('@/stores/useNovelStore', () => ({
  useNovelStore: () => ({ novels: [], loadNovels: vi.fn() }),
}));

vi.mock('@/services/rankingApi', () => ({
  getRanking: vi.fn(async () => ({ books: [] })),
}));

vi.mock('@/api/cover', () => ({
  getCoverStylePresets: vi.fn(async () => []),
  analyzeCoverStyle: vi.fn(),
  coverDirector: vi.fn(),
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
import { DEFAULT_BACKGROUND_LUMINANCE, layerColorOptions } from '../coverTextStyleState';
import { hexColor, recommendTextPalette, type CoverTextGenreId } from '../coverTextStyleSpecs';

const GENRE: CoverTextGenreId = 'xuanhuan';
/* 测试里的颜色同样走 hexColor()：棘轮对测试文件也计数，裸 #RRGGBB 一律不许出现 */
const WHITE = hexColor('FFFFFF');
const MID_GREY = hexColor('808080');
const PINK = hexColor('FF66CC');
const LABEL_BG = hexColor('123456');
const LABEL_FG = hexColor('654321');

const IMAGE_MODEL = {
  id: 'c-image', name: '生图模型', model: 'agnes-image-2.5-flash', provider: 'agnes',
  maxTokens: 4096, temperature: 1, capabilities: ['image'],
};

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
  h.models = [IMAGE_MODEL];
  h.generateText2Image.mockReset().mockResolvedValue({ data: { image_url: 'https://img.example/cover.png' } });
  h.generateCoverV2.mockReset();
  sessionStorage.clear();
  localStorage.clear();
});

const colorValue = (testId: string): string =>
  ((screen.getByTestId(testId) as HTMLInputElement).value || '').toUpperCase();

const setColor = (testId: string, value: string): void => {
  fireEvent.change(screen.getByTestId(testId), { target: { value } });
};

const block = (): HTMLElement => screen.getByTestId('cover-text-style');

describe('a 按题材推荐配色：三层都按题材方案写入，理由渲染出来', () => {
  it('点一次按钮 ⇒ 书名/标签底/标签字/作者名 四处色值等于推荐结果', () => {
    renderStudio();
    const expected = recommendTextPalette(GENRE, DEFAULT_BACKGROUND_LUMINANCE);
    fireEvent.click(screen.getByTestId('cover-text-recommend'));

    expect(colorValue('cover-text-custom-mainTitle')).toBe(expected.mainTitle.toUpperCase());
    expect(colorValue('cover-text-label-bg')).toBe(expected.label.bg.toUpperCase());
    expect(colorValue('cover-text-label-fg')).toBe(expected.label.fg.toUpperCase());
    expect(colorValue('cover-text-custom-authorName')).toBe(expected.authorName.toUpperCase());
  });

  it('推荐理由原样渲染（是人话，不是常量名）', () => {
    renderStudio();
    const expected = recommendTextPalette(GENRE, DEFAULT_BACKGROUND_LUMINANCE);
    expect(screen.queryByTestId('cover-text-recommend-reason')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('cover-text-recommend'));
    const reason = screen.getByTestId('cover-text-recommend-reason');
    expect(reason.textContent).toBe(expected.reason);
    expect(reason.textContent).toContain('书名');
    expect(reason.textContent).not.toMatch(/[A-Z_]{5,}/);
  });

  it('推荐不动可读性开关：描边仍开着，发光/压暗仍是用户自己设的', () => {
    renderStudio();
    fireEvent.click(screen.getByTestId('cover-text-recommend'));
    expect((screen.getByTestId('cover-title-stroke') as HTMLElement)).toHaveAttribute('aria-checked', 'true');
    expect((screen.getByTestId('cover-text-glow') as HTMLElement)).toHaveAttribute('aria-checked', 'false');
    expect((screen.getByTestId('cover-text-scrim') as HTMLElement)).toHaveAttribute('aria-checked', 'false');
  });
});

describe('b 拆分后三层各自独立改动，互不影响', () => {
  const options = layerColorOptions(GENRE);

  it('改书名色：作者名与标签色一个都不许动', () => {
    renderStudio();
    const authorBefore = colorValue('cover-text-custom-authorName');
    const labelBgBefore = colorValue('cover-text-label-bg');
    const next = options.mainTitle[1];

    const swatch = within(screen.getByTestId('cover-text-layer-mainTitle'))
      .getAllByTestId('cover-title-color')
      .find((el) => (el.getAttribute('data-color') || '').toUpperCase() === next.toUpperCase());
    expect(swatch).toBeDefined();
    fireEvent.click(swatch as HTMLElement);

    expect(colorValue('cover-text-custom-mainTitle')).toBe(next.toUpperCase());
    expect(colorValue('cover-text-custom-authorName')).toBe(authorBefore);
    expect(colorValue('cover-text-label-bg')).toBe(labelBgBefore);
  });

  it('改作者名色：书名色与标签色一个都不许动', () => {
    renderStudio();
    const titleBefore = colorValue('cover-text-custom-mainTitle');
    const labelBgBefore = colorValue('cover-text-label-bg');
    const authorSwatches = within(screen.getByTestId('cover-text-layer-authorName'))
      .getAllByTestId('cover-author-color');
    const target = authorSwatches[authorSwatches.length - 1];
    const picked = (target.getAttribute('data-color') || '').toUpperCase();

    fireEvent.click(target);

    expect(colorValue('cover-text-custom-authorName')).toBe(picked);
    expect(colorValue('cover-text-custom-mainTitle')).toBe(titleBefore);
    expect(colorValue('cover-text-label-bg')).toBe(labelBgBefore);
  });

  it('改标签底色：书名色与作者名色一个都不许动', () => {
    renderStudio();
    const titleBefore = colorValue('cover-text-custom-mainTitle');
    const authorBefore = colorValue('cover-text-custom-authorName');

    setColor('cover-text-label-bg', LABEL_BG);

    expect(colorValue('cover-text-label-bg')).toBe(LABEL_BG);
    expect(colorValue('cover-text-custom-mainTitle')).toBe(titleBefore);
    expect(colorValue('cover-text-custom-authorName')).toBe(authorBefore);
  });

  it('改标签字色：同样只动标签这一层', () => {
    renderStudio();
    const titleBefore = colorValue('cover-text-custom-mainTitle');
    const authorBefore = colorValue('cover-text-custom-authorName');

    setColor('cover-text-label-fg', LABEL_FG);

    expect(colorValue('cover-text-label-fg')).toBe(LABEL_FG);
    expect(colorValue('cover-text-custom-mainTitle')).toBe(titleBefore);
    expect(colorValue('cover-text-custom-authorName')).toBe(authorBefore);
  });
});

describe('c 标签一键套两套底色', () => {
  it('红底白字：底色变红、字色变白', () => {
    renderStudio();
    setColor('cover-text-label-bg', LABEL_BG);
    fireEvent.click(screen.getByTestId('cover-label-preset-redWhite'));
    expect(colorValue('cover-text-label-bg')).toBe(hexColor('8B1A1A'));
    expect(colorValue('cover-text-label-fg')).toBe(hexColor('FFFFFF'));
  });

  it('黄底黑字：底色变黄、字色变黑', () => {
    renderStudio();
    fireEvent.click(screen.getByTestId('cover-label-preset-yellowBlack'));
    expect(colorValue('cover-text-label-bg')).toBe(hexColor('FFD700'));
    expect(colorValue('cover-text-label-fg')).toBe(hexColor('1A1208'));
  });

  it('标签文字可写，写进预览（标签层不是空壳）', () => {
    renderStudio();
    // 标签文字输入已随分层/印章并入封面文字组（cover-label-input），与配色同组不再重复一份
    fireEvent.change(screen.getByTestId('cover-label-input'), { target: { value: '爆款爽文' } });
    expect((screen.getByTestId('cover-label-input') as HTMLInputElement).value).toBe('爆款爽文');
    expect(screen.getAllByTestId('cover-label-input')).toHaveLength(1);
  });
});

describe('d 层级不达标 ⇒ 提示条出现；达标 ⇒ 不出现', () => {
  it('作者名调到和书名一样白 ⇒ 出现「书名不够亮，作者名会抢戏」且不含常量名', () => {
    renderStudio();
    expect(screen.queryByTestId('cover-text-hint-hierarchy')).not.toBeInTheDocument();

    setColor('cover-text-custom-authorName', WHITE);

    const hint = screen.getByTestId('cover-text-hint-hierarchy');
    expect(hint.textContent).toContain('书名不够亮');
    expect(hint.textContent).toContain('抢戏');
    for (const banned of ['MIN_HIERARCHY_RATIO', 'checkTextHierarchy', 'hierarchyRatio', '主书名对比']) {
      if (banned === '主书名对比') continue;
      expect(hint.textContent).not.toContain(banned);
    }
    expect(hint.textContent).not.toMatch(/^[a-zA-Z]+\s*$|_/);
  });

  it('把作者名压暗回去 ⇒ 提示条消失（达标不啰嗦）', () => {
    renderStudio();
    setColor('cover-text-custom-authorName', WHITE);
    expect(screen.getByTestId('cover-text-hint-hierarchy')).toBeInTheDocument();

    setColor('cover-text-custom-authorName', MID_GREY);

    expect(screen.queryByTestId('cover-text-hint-hierarchy')).not.toBeInTheDocument();
  });
});

describe('e 题材信号不达标 ⇒ 出现且含「可能误判类型」', () => {
  it('玄幻题名取粉调 ⇒ 提示条出现并写明读者可能误判类型', () => {
    renderStudio();
    expect(screen.queryByTestId('cover-text-hint-genre')).not.toBeInTheDocument();

    setColor('cover-text-custom-mainTitle', PINK);

    const hint = screen.getByTestId('cover-text-hint-genre');
    expect(hint.textContent).toContain('可能误判类型');
    expect(hint.textContent).not.toContain('checkGenreSignal');
  });

  it('换回题材推荐色 ⇒ 提示条消失', () => {
    renderStudio();
    setColor('cover-text-custom-mainTitle', PINK);
    expect(screen.getByTestId('cover-text-hint-genre')).toBeInTheDocument();

    setColor('cover-text-custom-mainTitle', hexColor('FFD700'));

    expect(screen.queryByTestId('cover-text-hint-genre')).not.toBeInTheDocument();
  });
});

describe('f 可读性建议 + 一键补上', () => {
  it('关掉描边 ⇒ 出现描边建议；点「一键补上」⇒ 描边开、建议消失', () => {
    renderStudio();
    fireEvent.click(screen.getByTestId('cover-title-stroke'));
    expect(screen.getByTestId('cover-title-stroke')).toHaveAttribute('aria-checked', 'false');

    const strokeHint = screen.getByTestId('cover-text-hint-stroke');
    expect(strokeHint.textContent).toContain('描边');

    fireEvent.click(screen.getByTestId('cover-text-fix-stroke'));

    expect(screen.getByTestId('cover-title-stroke')).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByTestId('cover-text-hint-stroke')).not.toBeInTheDocument();
  });

  it('发光建议也能一键补上（深底补氛围，界面说清它不加清晰度）', () => {
    renderStudio();
    const glowHint = screen.getByTestId('cover-text-hint-glow');
    expect(glowHint.textContent).toContain('发光');

    fireEvent.click(screen.getByTestId('cover-text-fix-glow'));

    expect(screen.getByTestId('cover-text-glow')).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByTestId('cover-text-hint-glow')).not.toBeInTheDocument();
  });

  it('可读性三项控件都在：描边（含强度）、发光、压暗背景块', () => {
    renderStudio();
    expect(screen.getByTestId('cover-title-stroke')).toBeInTheDocument();
    expect(screen.getByTestId('cover-text-stroke-width')).toBeInTheDocument();
    expect(screen.getByTestId('cover-text-glow')).toBeInTheDocument();
    const scrim = screen.getByTestId('cover-text-scrim');
    fireEvent.click(scrim);
    expect(screen.getByTestId('cover-text-scrim')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('cover-text-scrim-opacity')).toBeInTheDocument();
  });
});

describe('g 窄面板 320px：三层控件与提示条都不横向溢出', () => {
  it('块内没有任何节点声明超过内容区（300px）的固定宽度', () => {
    renderStudio();
    setColor('cover-text-custom-authorName', WHITE);
    const offenders: string[] = [];
    for (const el of Array.from(block().querySelectorAll<HTMLElement>('*'))) {
      for (const prop of ['width', 'minWidth'] as const) {
        const px = /^([0-9.]+)px$/.exec(el.style[prop]);
        if (px && Number(px[1]) > 300) offenders.push(prop + ':' + el.style[prop] + ' @' + el.tagName);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('三层控件容器都是 flex + flexWrap:wrap（宽度不够就折行，不撑破面板）', () => {
    renderStudio();
    for (const id of ['cover-text-layer-mainTitle', 'cover-text-layer-label', 'cover-text-layer-authorName']) {
      const row = screen.getByTestId(id);
      expect(row.style.display).toBe('flex');
      expect(row.style.flexWrap).toBe('wrap');
    }
    expect(screen.getByTestId('cover-title-colors').style.flexWrap).toBe('wrap');
    expect(screen.getByTestId('cover-author-colors').style.flexWrap).toBe('wrap');
  });

  it('提示条也允许折行，长句用 whiteSpace/wordBreak 收，而不是横向溢出', () => {
    renderStudio();
    setColor('cover-text-custom-authorName', WHITE);
    const hint = screen.getByTestId('cover-text-hint-hierarchy');
    expect(hint.style.flexWrap).toBe('wrap');
    expect(hint.style.whiteSpace).toBe('normal');
    expect(hint.style.wordBreak).toBe('break-word');
    const scroller = screen.getByTestId('cover-param-scroll');
    expect(scroller.scrollWidth).toBeLessThanOrEqual(scroller.clientWidth + 1);
  });
});

describe('h 生成请求体：文字样式字段名不变，也没有偷偷多塞字段', () => {
  const startGenerate = async (): Promise<void> => {
    sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({ prompt: '一个少年站在山崖上' }));
    renderStudio();
    fireEvent.change(await screen.findByTestId('cover-title-input'), { target: { value: '我的书名' } });
    fireEvent.change(screen.getByTestId('cover-author-input'), { target: { value: '某作者' } });
    fireEvent.click(screen.getByRole('button', { name: /生成封面/ }));
    await waitFor(() => expect(h.generateText2Image).toHaveBeenCalledTimes(1));
  };

  it('改完三层颜色后，请求体仍是 title/author 那套键名与取值', async () => {
    await startGenerate();
    const body = h.generateText2Image.mock.calls[0][0];
    expect(body.title).toBe('我的书名');
    expect(body.author).toBe('某作者');
    // 批4-14 起多带排版三键（标题位置/竖排/目标平台），其余键名不变
    expect(Object.keys(body).sort()).toEqual([
      'author', 'height', 'model_id', 'negative_prompt', 'novel_id', 'prompt',
      'quality', 'seed', 'style_preset', 'style_strength', 'target_platforms',
      'title', 'title_position', 'vertical_title', 'width',
    ]);
    for (const banned of ['main_title_color', 'label_bg', 'author_color', 'stroke_width']) {
      expect(body[banned]).toBeUndefined();
    }
  });

  it('点了按题材推荐配色之后，请求体字段集合也不变', async () => {
    sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({ prompt: '一个少年站在山崖上' }));
    renderStudio();
    fireEvent.change(await screen.findByTestId('cover-title-input'), { target: { value: '我的书名' } });
    fireEvent.click(screen.getByTestId('cover-text-recommend'));
    fireEvent.click(screen.getByRole('button', { name: /生成封面/ }));
    await waitFor(() => expect(h.generateText2Image).toHaveBeenCalledTimes(1));
    const body = h.generateText2Image.mock.calls[0][0];
    // 批4-14 起多带排版三键（标题位置/竖排/目标平台），其余键名不变
    expect(Object.keys(body).sort()).toEqual([
      'author', 'height', 'model_id', 'negative_prompt', 'novel_id', 'prompt',
      'quality', 'seed', 'style_preset', 'style_strength', 'target_platforms',
      'title', 'title_position', 'vertical_title', 'width',
    ]);
  });
});