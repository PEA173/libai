// @vitest-environment jsdom
/**
 * T-424 / (3)(4) 题材按频道选：切 tab 只看该频道、选中写回同一字段、请求体不多字段
 *
 * 改前：题材是一个平铺下拉，6 项无频道概念。
 * 改后：两枚 tab（男频 / 女频）+ 该频道的平台分类块；选中同时写回
 *       category（平台分类名）+ genre（由映射派生的配色样式，仍不进请求体）。
 */
import { describe, it, expect, vi, beforeEach, beforeAll } from 'vitest';
import { render, screen, fireEvent, within, waitFor } from '@testing-library/react';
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
import { CoverTextStyleBlock } from '../blocks/CoverTextStyleBlock';
import type { CoverBlockTheme } from '../blocks/blockTheme';
import { DEFAULT_COVER_TEXT_STYLE, type CoverTextStyleState } from '../coverTextStyleState';
import { categoriesOfChannel } from '../coverCategoryPalette';

/* 主题一律走 design token 变量，测试里也不出现裸色值（棘轮对测试文件同样计数） */
const THEME: CoverBlockTheme = {
  bg: 'var(--ds-bg)',
  panelBg: 'var(--ds-panel-bg)',
  panelBorder: 'var(--ds-panel-border)',
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  accent: 'var(--ds-accent)',
  groupBg: 'var(--ds-group-bg)',
  softBg: 'var(--ds-soft-bg)',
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
  (Element.prototype as any).scrollIntoView = vi.fn();
});

beforeEach(() => {
  h.models = [{ id: 'c-image', name: '生图模型', model: 'agnes-image-2.5-flash', provider: 'agnes',
    maxTokens: 4096, temperature: 1, capabilities: ['image'] }];
  h.generateText2Image.mockReset().mockResolvedValue({ data: { image_url: 'https://img.example/cover.png' } });
  h.generateCoverV2.mockReset();
  sessionStorage.clear();
  localStorage.clear();
});

const renderBlock = (value: Partial<CoverTextStyleState> = {}) => {
  const onChange = vi.fn();
  const props = {
    theme: THEME,
    value: { ...DEFAULT_COVER_TEXT_STYLE, ...value },
    labelText: '',
    reason: '',
    onChange,
    onLabelTextChange: vi.fn(),
    onRecommend: vi.fn(),
  };
  const utils = render(<CoverTextStyleBlock {...props} />);
  const rerenderWith = (next: Partial<CoverTextStyleState>) =>
    utils.rerender(<CoverTextStyleBlock {...props} value={{ ...DEFAULT_COVER_TEXT_STYLE, ...value, ...next }} />);
  return { onChange, rerenderWith, ...utils };
};

const chip = (category: string): HTMLElement | null => screen.queryByTestId('cover-genre-chip-' + category);
const tab = (channel: 'male' | 'female'): HTMLElement => screen.getByTestId('cover-genre-channel-' + channel);

describe('a 切频道 ⇒ 只显示该频道的题材', () => {
  it('打开面板时 tab 由已选题材反推：东方仙侠 ⇒ 男频', () => {
    renderBlock({ category: '东方仙侠' });
    expect(tab('male')).toHaveAttribute('aria-selected', 'true');
    expect(tab('female')).toHaveAttribute('aria-selected', 'false');
    expect(chip('东方仙侠')).not.toBeNull();
  });

  it('切到女频：女频分类在，男频独占分类一个都不在', () => {
    renderBlock({ category: '东方仙侠' });
    fireEvent.click(tab('female'));
    expect(tab('female')).toHaveAttribute('aria-selected', 'true');
    expect(chip('豪门总裁')).not.toBeNull();
    for (const maleOnly of ['东方仙侠', '西方奇幻', '都市高武', '战神赘婿', '动漫衍生']) {
      expect(chip(maleOnly)).toBeNull();
    }
  });

  it('切回男频：女频独占分类消失', () => {
    renderBlock({ category: '豪门总裁' });
    fireEvent.click(tab('male'));
    expect(chip('东方仙侠')).not.toBeNull();
    for (const femaleOnly of ['豪门总裁', '职场婚恋', '青春甜宠', '宫斗宅斗', '女频衍生']) {
      expect(chip(femaleOnly)).toBeNull();
    }
  });

  it('题材块里渲染的分类数 == 该频道分类数（男 19 / 女 18，一个不漏）', () => {
    renderBlock({ category: '东方仙侠' });
    const maleChips = within(screen.getByTestId('cover-genre-chips')).getAllByRole('button');
    expect(maleChips).toHaveLength(categoriesOfChannel('male').length);
    fireEvent.click(tab('female'));
    const femaleChips = within(screen.getByTestId('cover-genre-chips')).getAllByRole('button');
    expect(femaleChips).toHaveLength(categoriesOfChannel('female').length);
  });
});

describe('b 选中写回同一字段：category + 派生 genre', () => {
  it('点「都市高武」⇒ 写回 category=都市高武 且 genre 派生为 dushi', () => {
    const { onChange } = renderBlock({ category: '东方仙侠' });
    fireEvent.click(chip('都市高武')!);
    expect(onChange).toHaveBeenCalledWith({ category: '都市高武', genre: 'dushi' });
  });

  it('点女频「豪门总裁」⇒ genre 派生为 yanqing', () => {
    const { onChange } = renderBlock({ category: '东方仙侠' });
    fireEvent.click(tab('female'));
    fireEvent.click(chip('豪门总裁')!);
    expect(onChange).toHaveBeenCalledWith({ category: '豪门总裁', genre: 'yanqing' });
  });

  it('回灌同一字段后仍选中（不新增存储，刷新靠上游 state 即可复原）', () => {
    const { rerenderWith } = renderBlock({ category: '东方仙侠' });
    rerenderWith({ category: '豪门总裁' });
    fireEvent.click(tab('female'));
    expect(chip('豪门总裁')).toHaveAttribute('aria-pressed', 'true');
    expect(chip('宫斗宅斗')).toHaveAttribute('aria-pressed', 'false');
  });
});

describe('c 切频道不动已选题材', () => {
  it('已选男频题材时切到女频：不改写选中，只提示它属于哪个频道', () => {
    const { onChange } = renderBlock({ category: '东方仙侠' });
    fireEvent.click(tab('female'));
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByTestId('cover-genre-other-channel').textContent).toContain('男频');
  });

  it('两频道通用的题材：切频道不提示、选中状态原样保留', () => {
    renderBlock({ category: '悬疑脑洞' });
    expect(chip('悬疑脑洞')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(tab('female'));
    expect(chip('悬疑脑洞')).not.toBeNull();
    expect(chip('悬疑脑洞')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByTestId('cover-genre-other-channel')).toBeNull();
  });
});

describe('d 生成请求体：一个字段都没多', () => {
  it('选完女频题材再生成，请求体仍是那 15 个键（批4 排版三键在内），没有 category/genre', async () => {
    sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({ prompt: '一个少年站在山崖上' }));
    render(
      <MemoryRouter>
        <CoverStudio />
      </MemoryRouter>,
    );
    fireEvent.change(await screen.findByTestId('cover-title-input'), { target: { value: '我的书名' } });
    fireEvent.click(screen.getByTestId('cover-genre-channel-female'));
    fireEvent.click(screen.getByTestId('cover-genre-chip-豪门总裁'));
    expect(screen.getByTestId('cover-genre-chip-豪门总裁')).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByRole('button', { name: /生成封面/ }));
    await waitFor(() => expect(h.generateText2Image).toHaveBeenCalledTimes(1));
    const body = h.generateText2Image.mock.calls[0][0];
    expect(Object.keys(body).sort()).toEqual([
      'author', 'height', 'model_id', 'negative_prompt', 'novel_id', 'prompt',
      'quality', 'seed', 'style_preset', 'style_strength', 'target_platforms',
      'title', 'title_position', 'vertical_title', 'width',
    ]);
    expect(body.category).toBeUndefined();
    expect(body.genre).toBeUndefined();
  });
});
