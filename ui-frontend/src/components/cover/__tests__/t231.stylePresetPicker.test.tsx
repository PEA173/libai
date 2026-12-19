// @vitest-environment jsdom
/**
 * T-231 / T-236 —— 风格预设：图片 + 文字选择器（默认态 = 横向紧凑条）
 *
 * 用户反馈链：
 *  · T-231「风格预设我想优化为文字加图片，这样更直观」→ 卡片网格；
 *  · T-236「不要这么全部排列出来，太占地方了」→ 默认态收紧成**横向紧凑条**，
 *    「查看全部」才展开完整网格，网格里选中后自动收起。
 *
 * 这份测试钉的是真组件（components/cover/StylePresetPicker.tsx），不是测试里的仿制品。
 * 夹具用的是后端 T-233 之后的真实预设形状（visual / usage 都在，description 已与题材解耦），
 * id 也与后端一致——测试跑的就是生产数据，不是自造样张。
 *
 * 边界：jsdom 没有排版引擎（scrollWidth/clientWidth 恒为 0，也没有栅格与布局计算），
 * 所以高度/列数只能断言**结构保证 + 内联样式预算**；真实像素在 Chrome 里量，
 * 记录在 docs/T-236-风格预设紧凑条.md（380px / 1280px 两档实测截图）。
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom/vitest';
import React from 'react';

import {
  StylePresetPicker,
  STYLE_PRESET_SEARCH_THRESHOLD,
  STYLE_PRESET_STRIP_CARD_HEIGHT,
  STYLE_PRESET_STRIP_CARD_WIDTH,
  STYLE_PRESET_STRIP_LIMIT,
  STYLE_PRESET_STRIP_MAX_HEIGHT,
  STYLE_PRESET_STRIP_NAME_HEIGHT,
  STYLE_PRESET_STRIP_THUMB_SIZE,
  stylePresetCaption,
  stylePresetThumbnail,
  stylePresetVisual,
} from '../StylePresetPicker';
import type { CoverStylePreset } from '../../../api/cover';
import type { StylePresetLike } from '../StylePresetPicker';

// antd 的 Tooltip 依赖 ResizeObserver；jsdom 没有，打个空桩（与仓库其它用例同一手法）
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = ROStub;

/** 与 GET /cover/style-presets（T-233 提交 98b0087 之后）的真实形状一致 */
const BUILTIN: StylePresetLike[] = [
  {
    id: 'cinematic_realism',
    label: '电影写实',
    visual: '低饱和青灰、硬光比、35mm 颗粒',
    description: '真实材质与皮肤质感，单侧强光源拉出硬光比，主体之外全部浅景深虚化；整体低饱和偏青灰，暗部保留层次。',
    usage: '主体由你填（人物/场景）；预设只控光影、色温与景深质感。',
    palette: ['darkslategray', 'goldenrod', 'antiquewhite'],
  },
  {
    id: 'chinese_ink_gongbi',
    label: '国风工笔',
    visual: '工笔细线、石青石绿、宣纸纤维',
    description: '工笔细线勾勒叠加水墨层染，宣纸纤维与纸筋纹理可见；雾气分层、轮廓不全画满，边缘留白透气。',
    usage: '主体由你填（人物/场景）；预设只控笔触、色层与空气感。',
    palette: ['midnightblue', 'goldenrod', 'cadetblue'],
  },
  {
    id: 'dark_impasto',
    label: '暗黑厚涂',
    visual: '厚涂堆叠、双色低饱和、伦勃朗侧逆光',
    description: '刀笔厚涂，颜料堆叠痕迹明显；深青与暗红双色低饱和，暗部大面积铺陈，细节往暗处沉。',
    usage: '主体由你填（人物/场景）；预设只控笔触、双色调与暗部结构。',
    palette: ['black', 'maroon', 'darkseagreen'],
  },
  {
    id: 'anime_cel',
    label: '日系赛璐璐',
    visual: '赛璐璐平涂、锐利描线、高光爆点',
    description: '干净平涂色块配锐利描线，边缘不脏；瞳孔与金属处加高光爆点，阴影用纯色块而不是灰调。',
    usage: '主体由你填（人物/场景）；预设只控线条、上色方式与高光位置。',
    palette: ['mistyrose', 'skyblue', 'orange'],
  },
  {
    id: 'cyberpunk_neon',
    label: '赛博霓虹',
    visual: '湿面镜面反射、青紫撞色、体积雾',
    description: '湿滑表面带镜面高光与霓虹倒影，青光与洋红对冲；体积雾弥散，横向镜头光斑拉丝。',
    usage: '主体由你填（人物/场景）；预设只控光色、反射与雾感。',
    palette: ['navy', 'cyan', 'deeppink'],
  },
  {
    id: 'ink_wash_minimal',
    label: '水墨留白',
    visual: '单墨五色、宣纸留白、一点朱砂',
    description: '单色墨阶从浓黑化到淡灰，湿笔自然洇开；大面积空白构成呼吸感，全画只用一点朱砂提亮。',
    usage: '主体由你填（人物/场景）；预设只控墨阶、留白比例与用笔。',
    palette: ['floralwhite', 'dimgray', 'firebrick'],
  },
  {
    id: 'vintage_retro',
    label: '复古海报',
    visual: '丝网印刷、半调网点、褪色暖调',
    description: '丝网印刷与半调网点质地，纸面泛黄、套色略微错位；粗颗粒，强图形轮廓与硬边裁切。',
    usage: '主体由你填（人物/场景）；预设只控套色、网点与印刷颗粒。',
    palette: ['wheat', 'darkslategray', 'brown'],
  },
  {
    id: 'minimal_premium',
    label: '极简高级',
    visual: '双色克制、大面积留白、柔箱光',
    description: '单一视觉焦点，四周大面积呼吸留空；柔箱侧照出极浅投影，边界干净，不用任何装饰元素。',
    usage: '主体由你填（人物/场景）；预设只控用色数量、光线与留白比例。',
    palette: ['seashell', 'dimgray', 'peru'],
  },
];

const MANY: StylePresetLike[] = [
  ...BUILTIN,
  { id: 'watercolor_romantic', label: '水彩唯美', visual: '湿画法晕染、边缘渗色、柔光暖调', description: '湿上加湿的颜料自然晕开，边缘渗色不勾硬线。', usage: '预设只控水色浓度与柔光。', palette: ['lavenderblush', 'purple', 'lightblue'] },
  { id: 'epic_oil_painting', label: '史诗油画', visual: '古典油彩、金色侧光、空气透视纵深', description: '博物馆级古典油彩，颜料肌理厚实；金色侧光穿过悬浮尘埃。', usage: '预设只控光源方向与空间纵深。', palette: ['maroon', 'saddlebrown', 'goldenrod'] },
  { id: 'horror_atmospheric', label: '阴冷暗调', visual: '单一冷光源、脏污颗粒、阴影压迫', description: '单一冷光从画面一侧切入，拉出扭曲长影；整体去色。', usage: '预设只控光位与压迫感。', palette: ['black', 'darkseagreen', 'darkred'] },
  { id: 'manhwa_webtoon', label: '韩漫描线', visual: '极细描线、冷金属反光、微粒子光晕', description: '极细锐利线条配平涂上色，边缘带金属冷光。', usage: '预设只控线条锐度与冷光。', palette: ['black', 'rebeccapurple', 'ghostwhite'] },
  { id: 'p_custom_trained', label: '自训练风格', visual: '低饱和暖灰、微光晕、柔焦过渡', description: '自训练样本平均出来的暖灰底调。', usage: '预设只控色温与过渡。', palette: ['aliceblue', 'slategray', 'lightsteelblue'] },
];

/** 旧数据形态：只有 description、且带着题材措辞（T-233 之前的样子） */
const LEGACY_TOPIC_PRESET: CoverStylePreset = {
  id: 'legacy_topic',
  label: '旧题材预设',
  description: '真实材质、电影级布光，适合都市/悬疑/历史',
  palette: ['black', 'dimgray'],
};

const renderPicker = (props?: Partial<React.ComponentProps<typeof StylePresetPicker>>) => {
  const onChange = vi.fn();
  const utils = render(
    <StylePresetPicker presets={BUILTIN} value="cinematic_realism" onChange={onChange} {...props} />,
  );
  return { ...utils, onChange };
};

/** 点末格「查看全部」→ 展开完整网格（T-236 起默认态是紧凑条） */
const openGrid = () => fireEvent.click(screen.getByTestId('style-preset-show-all'));

/** 紧凑条块的实际高度预算：卡片高 + 条上间距 + 底部留白（jsdom 无排版引擎，按内联样式算） */
const stripBlockHeight = (strip: HTMLElement, card: HTMLElement) =>
  Number.parseFloat(card.style.height) +
  (Number.parseFloat(strip.style.marginTop) || 0) +
  (Number.parseFloat(strip.style.paddingBottom) || 0);

describe('T-231 风格预设卡片选择器', () => {
  it('a. 渲染成卡片网格，不是原生 select；卡片数 = 预设数', () => {
    const { container } = renderPicker();
    openGrid();
    expect(container.querySelector('select')).toBeNull();
    expect(container.querySelector('.ant-select')).toBeNull();
    const grid = screen.getByTestId('style-preset-grid');
    expect(grid).toBeInTheDocument();
    const cards = within(grid).getAllByRole('option');
    expect(cards).toHaveLength(BUILTIN.length);
    expect(grid.getAttribute('data-count')).toBe(String(BUILTIN.length));
  });

  it('b. 每张卡都有：缩略图节点 + 名称 + 一句话说明（逐项非空）', () => {
    // 不选任何一项：名称那一格只有 label（选中时前面会多一个 aria-hidden 的 ✓）
    render(<StylePresetPicker presets={BUILTIN} value="__unset__" onChange={() => {}} />);
    openGrid();
    for (const preset of BUILTIN) {
      const card = screen.getByTestId(`style-preset-card-${preset.id}`);
      const thumb = card.querySelector('[data-style-thumb]');
      expect(thumb, `${preset.id} 缺缩略图节点`).not.toBeNull();

      const name = screen.getByTestId(`style-preset-name-${preset.id}`);
      expect(name.textContent?.trim()).toBe(preset.label);

      // T-236：卡片上那一行只讲画面质感（visual），不含题材措辞
      const caption = screen.getByTestId(`style-preset-caption-${preset.id}`);
      const captionText = caption.textContent?.trim() || '';
      expect(captionText.length).toBeGreaterThan(0);
      expect(captionText).toBe(preset.visual);
      expect(captionText).not.toContain('适合');
    }
  });

  it('b2. 后端没给 visual 时卡片也不留白：用名称兜底成一句话，且绝不把 description 顶上来', () => {
    expect(stylePresetCaption({ id: 'x', label: '自定义风格', description: '', palette: ['black', 'dimgray'] }))
      .toBe('自定义风格：用这套风格出图');
    expect(stylePresetVisual(LEGACY_TOPIC_PRESET)).toBe('');
    expect(stylePresetCaption(LEGACY_TOPIC_PRESET)).toBe('旧题材预设：用这套风格出图');
  });

  it('c. 有 thumbnail 字段就用真图；没有字段就用明确标记的占位（不空白）', () => {
    const withImage: StylePresetLike[] = [
      { ...BUILTIN[0], thumbnail: '/style-presets/cinematic_realism.png' },
      BUILTIN[1],
    ];
    renderPicker({ presets: withImage, value: 'cinematic_realism' });
    openGrid();

    const realThumb = screen
      .getByTestId('style-preset-card-cinematic_realism')
      .querySelector('[data-style-thumb="image"]') as HTMLImageElement | null;
    expect(realThumb).not.toBeNull();
    expect(realThumb!.getAttribute('src')).toBe('/style-presets/cinematic_realism.png');
    expect(realThumb!.getAttribute('alt')).toBe('电影写实');

    const placeholder = screen
      .getByTestId('style-preset-card-chinese_ink_gongbi')
      .querySelector('[data-style-thumb="placeholder"]');
    expect(placeholder).not.toBeNull();
    // 占位不是空白：有首字 + 有配色
    expect(placeholder!.textContent?.trim()).toBe('国');
    expect((placeholder as HTMLElement).style.background).toContain('linear-gradient');
  });

  it('c2. example_image 也认（后端字段名两种写法都吃）', () => {
    expect(stylePresetThumbnail({ id: 'a', label: 'A', description: '', palette: ['black', 'dimgray'], example_image: '/x.png' })).toBe('/x.png');
    expect(stylePresetThumbnail(BUILTIN[0])).toBe('');
  });

  it('d. 图片加载失败 ⇒ 回退到占位，不出现碎图', () => {
    const preset: StylePresetLike = { ...BUILTIN[0], thumbnail: '/style-presets/broken.png' };
    renderPicker({ presets: [preset], value: 'cinematic_realism' });
    openGrid();
    const img = screen.getByTestId('style-preset-card-cinematic_realism').querySelector('img');
    expect(img).not.toBeNull();

    fireEvent.error(img!);

    const card = screen.getByTestId('style-preset-card-cinematic_realism');
    expect(card.querySelector('[data-style-thumb="placeholder"]')).not.toBeNull();
    expect(card.querySelector('img')).toBeNull();
    expect(card.querySelector('[data-style-thumb="image"]')).toBeNull();
  });

  it('e. 选中态：当前卡片有选中标记，触发器显示「缩略图 + 名称」', () => {
    renderPicker({ value: 'dark_impasto' });
    openGrid();
    const selectedCard = screen.getByTestId('style-preset-card-dark_impasto');
    expect(selectedCard.getAttribute('data-selected')).toBe('true');
    expect(selectedCard.getAttribute('aria-selected')).toBe('true');
    expect(selectedCard.style.border).toContain('var(--ds-accent)');
    expect(selectedCard.style.boxShadow).toContain('var(--ds-accent)');

    const others = screen.getByTestId('style-preset-card-cinematic_realism');
    expect(others.getAttribute('data-selected')).toBe('false');

    const trigger = screen.getByTestId('style-preset-trigger');
    expect(trigger.getAttribute('data-selected-style')).toBe('dark_impasto');
    expect(screen.getByTestId('style-preset-trigger-label').textContent).toBe('暗黑厚涂');
    expect(within(trigger).getByTestId('style-preset-trigger-thumb').querySelector('[data-style-thumb]')).not.toBeNull();
  });

  it('f. 点卡片 ⇒ 回调收到该预设 id（沿用页面同一个 stylePreset 状态）', async () => {
    const user = userEvent.setup();
    const { onChange } = renderPicker();
    openGrid();
    await user.click(screen.getByTestId('style-preset-card-cyberpunk_neon'));
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledWith('cyberpunk_neon');
  });

  it('f2. 受控用法：选中后触发器立刻跟着变（不是自己内部偷偷改）', () => {
    const Controlled = () => {
      const [value, setValue] = React.useState('cinematic_realism');
      return <StylePresetPicker presets={BUILTIN} value={value} onChange={setValue} />;
    };
    render(<Controlled />);
    openGrid();
    fireEvent.click(screen.getByTestId('style-preset-card-ink_wash_minimal'));
    expect(screen.getByTestId('style-preset-trigger-label').textContent).toBe('水墨留白');
    // 选完自动收起：选中标记落在紧凑条那张卡上
    expect(screen.getByTestId('style-preset-strip-card-ink_wash_minimal').getAttribute('data-selected')).toBe('true');
    expect(screen.getByTestId('style-preset-strip-card-cinematic_realism').getAttribute('data-selected')).toBe('false');
  });

  it('g. 预设 > 12 个才出搜索框；输入关键字只显示匹配项', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<StylePresetPicker presets={BUILTIN} value="cinematic_realism" onChange={() => {}} />);
    expect(BUILTIN.length).toBeLessThanOrEqual(STYLE_PRESET_SEARCH_THRESHOLD);
    openGrid();
    expect(screen.queryByTestId('style-preset-search')).toBeNull();
    fireEvent.click(screen.getByTestId('style-preset-trigger'));

    rerender(<StylePresetPicker presets={MANY} value="cinematic_realism" onChange={() => {}} />);
    expect(MANY.length).toBeGreaterThan(STYLE_PRESET_SEARCH_THRESHOLD);
    // 收起态永远没有搜索框（用户要的是紧凑，不是搜索）
    expect(screen.queryByTestId('style-preset-search')).toBeNull();
    expect(screen.getByTestId('style-preset-strip')).toBeInTheDocument();
    openGrid();
    const search = screen.getByTestId('style-preset-search');
    expect(search).toBeInTheDocument();

    await user.type(search, '霓虹');
    expect(screen.getAllByRole('option')).toHaveLength(1);
    expect(screen.getByTestId('style-preset-card-cyberpunk_neon')).toBeInTheDocument();

    await user.clear(search);
    await user.type(search, 'zzz-不存在');
    expect(screen.queryAllByRole('option')).toHaveLength(0);
    expect(screen.getByTestId('style-preset-no-match')).toBeInTheDocument();
  });

  it('h. 窄容器（300px）：栅格 auto-fit 自适应 1–3 列，无横向滚动', () => {
    render(
      <div data-testid="narrow-panel" style={{ width: 300, overflow: 'hidden' }}>
        <StylePresetPicker presets={BUILTIN} value="cinematic_realism" onChange={() => {}} />
      </div>,
    );
    openGrid();
    const picker = screen.getByTestId('style-preset-picker');
    const grid = screen.getByTestId('style-preset-grid');

    // 结构保证 1：列数由容器算，不写死
    expect(grid.style.gridTemplateColumns).toContain('auto-fit');
    expect(grid.style.gridTemplateColumns).toContain('minmax(116px, 1fr)');
    // 结构保证 2：没有任何一层把自己的最小宽度顶出去
    expect(Number.parseFloat(picker.style.minWidth)).toBe(0);
    expect(picker.style.maxWidth).toBe('100%');
    expect(grid.style.width).toBe('100%');
    expect(Number.parseFloat(grid.style.minWidth)).toBe(0);
    // 框约束（jsdom 无排版引擎，这里恒为 0<=0；真实像素见报告里的 Chrome 实测）
    const panel = screen.getByTestId('narrow-panel');
    expect(panel.scrollWidth).toBeLessThanOrEqual(panel.clientWidth);
    expect(grid.scrollWidth).toBeLessThanOrEqual(grid.clientWidth);
  });

  it('i. 键盘：Tab 聚焦触发器、←/→ 移动、Enter 选中；alt = 风格名', async () => {
    const user = userEvent.setup();
    const { onChange } = renderPicker();
    const trigger = screen.getByTestId('style-preset-trigger');

    await user.tab();
    expect(document.activeElement).toBe(trigger);

    await user.keyboard('{ArrowDown}');
    expect(trigger.getAttribute('aria-expanded')).toBe('true');
    const cards = screen.getAllByRole('option');
    expect(cards.length).toBe(BUILTIN.length);
    expect(document.activeElement).toBe(cards[0]);

    await user.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(cards[1]);

    await user.keyboard('{ArrowLeft}');
    expect(document.activeElement).toBe(cards[0]);

    await user.keyboard('{ArrowRight}');
    await user.keyboard('{Enter}');
    expect(onChange).toHaveBeenCalledWith(BUILTIN[1].id);
    // 选完焦点回触发器，键盘流不断（并且自动收起回紧凑条）
    expect(document.activeElement).toBe(trigger);
    expect(screen.queryByTestId('style-preset-grid')).toBeNull();

    // 无障碍：占位挂 aria-label
    openGrid();
    const thumb = screen.getByTestId('style-preset-card-chinese_ink_gongbi').querySelector('[data-style-thumb]') as HTMLElement;
    expect(thumb.getAttribute('aria-label')).toBe('国风工笔（风格色卡占位）');

    const withImg = render(
      <StylePresetPicker
        presets={[{ ...BUILTIN[0], thumbnail: '/style-presets/a.png' }]}
        value="cinematic_realism"
        onChange={() => {}}
      />,
    );
    // T-236 约定：缩略图 alt = label（卡片那张与触发器那张都是）
    const card = within(withImg.container).getByTestId('style-preset-strip-card-cinematic_realism');
    const img = within(card).getByRole('img', { name: '电影写实' });
    expect(img.getAttribute('alt')).toBe('电影写实');
    expect(
      within(withImg.container).getByTestId('style-preset-trigger-thumb').querySelector('img')?.getAttribute('alt'),
    ).toBe('电影写实');
    expect(img.getAttribute('loading')).toBe('lazy');
  });

  it('i2. 图片懒加载：每张真图都带 loading="lazy"', () => {
    render(
      <StylePresetPicker
        presets={BUILTIN.map((p) => ({ ...p, thumbnail: `/style-presets/${p.id}.png` }))}
        value="cinematic_realism"
        onChange={() => {}}
      />,
    );
    openGrid();
    const imgs = Array.from(document.querySelectorAll('img'));
    expect(imgs.length).toBeGreaterThanOrEqual(BUILTIN.length);
    for (const img of imgs) expect(img.getAttribute('loading')).toBe('lazy');
  });

  it('空预设：不崩、不留白，明确说没加载出来', () => {
    renderPicker({ presets: [], value: 'cinematic_realism' });
    expect(screen.getByTestId('style-preset-empty').textContent).toContain('加载中');
    expect(screen.queryByTestId('style-preset-grid')).toBeNull();
    expect(screen.queryByTestId('style-preset-strip')).toBeNull();
  });
});

describe('T-236 默认态 = 横向紧凑条', () => {
  it('b. 默认态不渲染网格，紧凑条块高度 ≤130px，单卡 86×112（图 86 + 名 14）', () => {
    renderPicker();
    expect(screen.queryByTestId('style-preset-grid')).toBeNull();

    const strip = screen.getByTestId('style-preset-strip');
    expect(Number.parseFloat(strip.style.maxHeight)).toBeLessThanOrEqual(STYLE_PRESET_STRIP_MAX_HEIGHT);
    expect(STYLE_PRESET_STRIP_MAX_HEIGHT).toBe(130);

    const card = screen.getByTestId('style-preset-strip-card-cinematic_realism');
    expect(Number.parseFloat(card.style.width)).toBe(STYLE_PRESET_STRIP_CARD_WIDTH);
    expect(Number.parseFloat(card.style.height)).toBe(STYLE_PRESET_STRIP_CARD_HEIGHT);
    expect(STYLE_PRESET_STRIP_CARD_WIDTH).toBe(86);
    expect(STYLE_PRESET_STRIP_CARD_HEIGHT).toBe(112);

    // 卡内预算：86 图 + 14 名 ≤ 112 卡高
    const thumbFrame = card.querySelector('[data-testid^="style-preset-thumb-strip-"]') as HTMLElement;
    expect(Number.parseFloat(thumbFrame.style.height)).toBe(STYLE_PRESET_STRIP_THUMB_SIZE);
    expect(STYLE_PRESET_STRIP_THUMB_SIZE).toBe(86);
    const name = screen.getByTestId('style-preset-strip-name-cinematic_realism');
    // 名字行高走 lineHeight（+ 上下 padding 6），不再写死 height
    expect(Number.parseFloat(name.style.lineHeight)).toBe(STYLE_PRESET_STRIP_NAME_HEIGHT);
    expect(STYLE_PRESET_STRIP_NAME_HEIGHT).toBe(14);
    expect(STYLE_PRESET_STRIP_THUMB_SIZE + STYLE_PRESET_STRIP_NAME_HEIGHT + 6).toBeLessThanOrEqual(STYLE_PRESET_STRIP_CARD_HEIGHT);

    // 整块预算：112 + 6 + 2 = 120 ≤ 130
    expect(stripBlockHeight(strip, card)).toBeLessThanOrEqual(STYLE_PRESET_STRIP_MAX_HEIGHT);
  });

  it('c. 单行不换行 + 横向可滚；卡片数 = min(8,N)+1（末格是「查看全部」）', () => {
    const { rerender } = renderPicker();
    let strip = screen.getByTestId('style-preset-strip');
    expect(strip.style.flexWrap).toBe('nowrap');
    expect(strip.style.overflowX).toBe('auto');
    expect(strip.style.overflowY).toBe('hidden');

    const expectedCount = Math.min(STYLE_PRESET_STRIP_LIMIT, BUILTIN.length);
    expect(expectedCount).toBe(8);
    expect(within(strip).getAllByRole('option')).toHaveLength(expectedCount);
    expect(within(strip).getByTestId('style-preset-show-all')).toBeInTheDocument();
    expect(strip.getAttribute('data-count')).toBe(String(expectedCount + 1));
    // 上限 8：8 个预设全进条（横向可滚），不再截断
    expect(screen.getByTestId('style-preset-strip-card-vintage_retro')).toBeInTheDocument();
    expect(screen.getByTestId('style-preset-strip-card-minimal_premium')).toBeInTheDocument();

    // N < 8 时条里就是全部 N 张 + 末格
    const three = BUILTIN.slice(0, 3);
    rerender(<StylePresetPicker presets={three} value="cinematic_realism" onChange={() => {}} />);
    strip = screen.getByTestId('style-preset-strip');
    expect(within(strip).getAllByRole('option')).toHaveLength(3);
    expect(strip.getAttribute('data-count')).toBe(String(Math.min(STYLE_PRESET_STRIP_LIMIT, three.length) + 1));
    const card = screen.getByTestId('style-preset-strip-card-cinematic_realism');
    expect(stripBlockHeight(strip, card)).toBeLessThanOrEqual(STYLE_PRESET_STRIP_MAX_HEIGHT);
  });

  it('d. 展开后卡片数 = 全部；选中后自动收起且高度回到 ≤130px', () => {
    const { onChange } = renderPicker();
    openGrid();
    const grid = screen.getByTestId('style-preset-grid');
    expect(within(grid).getAllByRole('option')).toHaveLength(BUILTIN.length);
    expect(grid.getAttribute('data-count')).toBe(String(BUILTIN.length));
    expect(screen.queryByTestId('style-preset-strip')).toBeNull();

    fireEvent.click(screen.getByTestId('style-preset-card-cyberpunk_neon'));
    expect(onChange).toHaveBeenCalledWith('cyberpunk_neon');

    // 自动收起回紧凑条，高度预算回到 ≤130px
    expect(screen.queryByTestId('style-preset-grid')).toBeNull();
    const strip = screen.getByTestId('style-preset-strip');
    const card = screen.getByTestId('style-preset-strip-card-cinematic_realism');
    expect(stripBlockHeight(strip, card)).toBeLessThanOrEqual(STYLE_PRESET_STRIP_MAX_HEIGHT);
    expect(screen.getByTestId('style-preset-trigger').getAttribute('aria-expanded')).toBe('false');
  });

  it('e. aria-label = label + visual，且不含「适合」字样', () => {
    renderPicker();
    const strip = screen.getByTestId('style-preset-strip');
    for (const preset of BUILTIN.slice(0, STYLE_PRESET_STRIP_LIMIT)) {
      const card = within(strip).getByTestId(`style-preset-strip-card-${preset.id}`);
      const aria = card.getAttribute('aria-label') || '';
      expect(aria).toContain(preset.label);
      expect(aria).toContain(preset.visual as string);
      expect(aria).not.toContain('适合');
    }
    // 展开态同一套规则（后两张只在网格里）
    openGrid();
    for (const preset of BUILTIN) {
      const aria = screen.getByTestId(`style-preset-card-${preset.id}`).getAttribute('aria-label') || '';
      expect(aria).toContain(preset.label);
      expect(aria).toContain(preset.visual as string);
      expect(aria).not.toContain('适合');
    }
  });

  it('e2. 旧数据（只有带题材的 description、没有 visual）：题材词不漏进 aria-label', () => {
    render(<StylePresetPicker presets={[LEGACY_TOPIC_PRESET]} value="legacy_topic" onChange={() => {}} />);
    const card = screen.getByTestId('style-preset-strip-card-legacy_topic');
    const aria = card.getAttribute('aria-label') || '';
    expect(aria).toBe('旧题材预设');
    expect(aria).not.toContain('适合');
    expect(card.textContent).not.toContain('适合');
    // 展开态卡片正文也一样：不回显 description
    openGrid();
    expect(screen.getByTestId('style-preset-caption-legacy_topic').textContent).toBe('旧题材预设：用这套风格出图');
  });

  it('f. 紧凑条内不渲染 description，描述只在悬停提示里', async () => {
    const user = userEvent.setup();
    renderPicker();
    const strip = screen.getByTestId('style-preset-strip');
    const stripText = strip.textContent || '';
    for (const preset of BUILTIN.slice(0, STYLE_PRESET_STRIP_LIMIT)) {
      expect(stripText).not.toContain(preset.description);
      expect(stripText).not.toContain(preset.usage as string);
    }

    await user.hover(screen.getByTestId('style-preset-strip-card-cinematic_realism'));
    const tip = await screen.findByTestId('style-preset-tooltip-cinematic_realism');
    expect(tip.textContent).toContain(BUILTIN[0].description);
    expect(tip.textContent).toContain(BUILTIN[0].usage as string);
  });

  it('g. 紧凑条缩略图三分支：有 thumbnail / 无 thumbnail 占位 / onError 回退', () => {
    const withThumb: StylePresetLike[] = [
      { ...BUILTIN[0], thumbnail: '/style-presets/cinematic_realism.png' },
      BUILTIN[1],
    ];
    const { unmount } = render(<StylePresetPicker presets={withThumb} value="cinematic_realism" onChange={() => {}} />);

    // ① 有 thumbnail ⇒ 真图，alt = label，lazy
    const img = screen
      .getByTestId('style-preset-strip-card-cinematic_realism')
      .querySelector('[data-style-thumb="image"]') as HTMLImageElement | null;
    expect(img).not.toBeNull();
    expect(img!.getAttribute('src')).toBe('/style-presets/cinematic_realism.png');
    expect(img!.getAttribute('alt')).toBe('电影写实');
    expect(img!.getAttribute('loading')).toBe('lazy');

    // ② 没有 thumbnail ⇒ 明确标记的占位（不是空白、不是碎图）
    const placeholder = screen
      .getByTestId('style-preset-strip-card-chinese_ink_gongbi')
      .querySelector('[data-style-thumb="placeholder"]');
    expect(placeholder).not.toBeNull();
    expect(placeholder!.textContent?.trim()).toBe('国');

    // ③ onError ⇒ 同一条里回退占位
    fireEvent.error(img!);
    const card = screen.getByTestId('style-preset-strip-card-cinematic_realism');
    expect(card.querySelector('[data-style-thumb="placeholder"]')).not.toBeNull();
    expect(card.querySelector('img')).toBeNull();
    unmount();
  });
});
