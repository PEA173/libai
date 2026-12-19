// @vitest-environment jsdom
/**
 * T-266 · 「封面文字」整块上移到「作品与模型」之后、创作模式之前
 *
 * 现场事实（改前）：右栏顺序是 作品与模型 → 创作模式 → 参考图/风格预设/滑杆 → **封面文字** → 生成封面。
 * 封面文字是「每次生成都要看一眼、可能要改」的东西，却排在最后面，用户要先滚很远。
 *
 * 本文件锁这些事：
 *  a. DOM 顺序：封面文字 在 作品与模型 之后、创作模式 之前（compareDocumentPosition）；
 *  b. 唯一性：书名输入框 1 个、位置三选一 1 组、颜色 4 个 1 组、标题文案 1 处（不许复制一份）；
 *  c. 默认展开：首次渲染就能看到书名/作者名（不是折叠），开关仍可收起；
 *  d. 行为不变：切作品自动带出书名/作者名；「清空参数」仍只清提示词/参考图，不动书名作者名；
 *  e. 请求体不变：生成请求的 title/author 键名与取值规则（showTitle 关闭即 undefined）没动；
 *  f. 窄面板 320px：无横向溢出（含 jsdom 可证的结构不变量 + scrollWidth<=clientWidth+1）。
 *
 * 说明：jsdom 无排版引擎，scrollWidth/clientWidth 恒为 0，所以 (f) 除了那条不等式，
 * 还逐条断言「没有子节点声明超过 320 的固定宽度」这个真正决定溢出的结构条件；
 * 真实像素在浏览器里量，见 docs/t266/after-narrow-320.png（同一份 DOM）。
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
}));

vi.mock('@/stores/useSettingsStore', () => ({
  useSettingsStore: () => ({ theme: 'light', models: h.models }),
}));

vi.mock('@/stores/useNovelStore', () => ({
  useNovelStore: () => ({ novels: h.novels, loadNovels: vi.fn() }),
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
import { cleanNovelTitle } from '../cleanNovelTitle';

const IMAGE_MODEL = {
  id: 'c-image', name: '生图模型', model: 'agnes-image-2.5-flash', provider: 'agnes',
  maxTokens: 4096, temperature: 1, capabilities: ['image'],
};
const VISION_MODEL = {
  id: 'c-vision', name: '看图模型', model: 'vision-a', provider: 'agnes',
  maxTokens: 8192, temperature: 1, capabilities: ['chat', 'vision'],
};

/* 书架里的作品名就是带着署名尾巴的整串（真实现场），书名框只该拿到书名 */
const RAW_N1_TITLE = '《长夜行》 作者：甲作者';
const NOVELS = [
  { id: 'n1', title: RAW_N1_TITLE, author: '甲作者' },
  { id: 'n2', title: '白日梦', author: '乙作者' },
];

const renderStudio = (props: { novelId?: string } = {}) =>
  render(
    <MemoryRouter>
      <CoverStudio {...props} />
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
});

const part = (a: HTMLElement, b: HTMLElement) => a.compareDocumentPosition(b);

describe('a DOM 顺序：形态切换 → 作品与模型 → 封面文字', () => {
  it('封面文字在作品与模型之后（DOCUMENT_POSITION_FOLLOWING）', () => {
    renderStudio();
    const novelModel = screen.getByTestId('cover-group-novel-model');
    const coverText = screen.getByTestId('cover-group-cover-text');
    expect(part(novelModel, coverText) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(part(novelModel, coverText) & Node.DOCUMENT_POSITION_PRECEDING).toBeFalsy();
  });

  it('形态切换在封面文字之前（T-274：开关移到面板最顶部、且 sticky）', () => {
    renderStudio();
    const coverText = screen.getByTestId('cover-group-cover-text');
    const approachSwitch = screen.getByTestId('cover-approach-switch');
    expect(part(approachSwitch, coverText) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(part(coverText, approachSwitch) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  });

  it('三块的相对顺序写死：形态切换 < 作品与模型 < 封面文字（整体次序断言）', () => {
    renderStudio();
    const panel = screen.getByTestId('cover-param-scroll');
    const ids = ['cover-approach-switch', 'cover-group-novel-model', 'cover-group-cover-text'];
    const ordered = ids
      .map((id) => within(panel).getByTestId(id))
      .sort((x, y) => (part(x, y) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    expect(ordered.map((el) => el.getAttribute('data-testid'))).toEqual(ids);
  });
});

describe('b 唯一性：全页只有一处封面文字控件（不许复制一份）', () => {
  it('书名输入框恰好 1 个，作者名输入框恰好 1 个', () => {
    renderStudio();
    const title = screen.getAllByTestId('cover-title-input');
    expect(title).toHaveLength(1);
    expect(title[0].tagName).toBe('INPUT');
    expect(title[0]).toHaveAttribute('placeholder', '输入书名');
    expect(screen.getAllByTestId('cover-author-input')).toHaveLength(1);
    expect(screen.getAllByPlaceholderText('输入书名')).toHaveLength(1);
  });

  it('位置三选一恰好 1 组，且组内正好 顶部/居中/底部', () => {
    renderStudio();
    const groups = screen.getAllByTestId('cover-title-position');
    expect(groups).toHaveLength(1);
    for (const label of ['顶部', '居中', '底部']) {
      expect(within(groups[0]).getAllByText(label)).toHaveLength(1);
    }
  });

  it('颜色恰好 1 组、色块 4 个、描边开关 1 个、块标题只有 1 处', () => {
    renderStudio();
    expect(screen.getAllByTestId('cover-title-colors')).toHaveLength(1);
    expect(screen.getAllByTestId('cover-title-color')).toHaveLength(4);
    expect(screen.getAllByTestId('cover-title-stroke')).toHaveLength(1);
    expect(screen.getAllByTestId('cover-title-toggle')).toHaveLength(1);
    expect(screen.getAllByText('封面文字')).toHaveLength(1);
    expect(screen.getAllByTestId('cover-group-cover-text')).toHaveLength(1);
  });
});

describe('c 整块齐全 + 默认展开（移动后不改成折叠）', () => {
  it('七件套都在同一个块里：开关/书名/作者名/位置/颜色/描边', () => {
    renderStudio();
    const block = screen.getByTestId('cover-group-cover-text');
    expect(within(block).getByTestId('cover-title-toggle')).toBeInTheDocument();
    expect(within(block).getByTestId('cover-title-input')).toBeInTheDocument();
    expect(within(block).getByTestId('cover-author-input')).toBeInTheDocument();
    expect(within(block).getByTestId('cover-title-position')).toBeInTheDocument();
    expect(within(block).getAllByTestId('cover-title-color')).toHaveLength(4);
    expect(within(block).getByTestId('cover-title-stroke')).toBeInTheDocument();
  });

  it('首次渲染默认展开：书名/作者名直接可见，不用先点开关', () => {
    renderStudio();
    expect(screen.getByTestId('cover-title-input')).toBeInTheDocument();
    expect(screen.getByTestId('cover-author-input')).toBeInTheDocument();
  });

  it('开关关掉则整组收起，重新打开复原（折叠能力没被移动改坏）', () => {
    renderStudio();
    fireEvent.click(screen.getByTestId('cover-title-toggle'));
    expect(screen.queryByTestId('cover-title-input')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('cover-title-toggle'));
    expect(screen.getByTestId('cover-title-input')).toBeInTheDocument();
  });
});

describe('d 行为不变：切作品带出书名、清空参数不动书名作者名', () => {
  it('换一部作品后书名/作者名自动更新为新作品', async () => {
    const { rerender } = renderStudio({ novelId: 'n1' });
    await waitFor(() => expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('长夜行'));
    expect((screen.getByTestId('cover-author-input') as HTMLInputElement).value).toBe('甲作者');

    rerender(
      <MemoryRouter>
        <CoverStudio novelId="n2" />
      </MemoryRouter>,
    );
    await waitFor(() => expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('白日梦'));
    expect((screen.getByTestId('cover-author-input') as HTMLInputElement).value).toBe('乙作者');
  });

  it('「清空描述」只清提示词：书名、作者名保持用户当前值', async () => {
    renderStudio({ novelId: 'n1' });
    await waitFor(() => expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('长夜行'));

    fireEvent.change(screen.getByTestId('cover-title-input'), { target: { value: '我改过的书名' } });
    fireEvent.change(screen.getByTestId('cover-author-input'), { target: { value: '我改过的作者' } });
    fireEvent.click(screen.getByRole('button', { name: /清空描述/ }));

    expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('我改过的书名');
    expect((screen.getByTestId('cover-author-input') as HTMLInputElement).value).toBe('我改过的作者');
  });

  it('清空只清当前形态的输入，且两条请求 builder 的封面文字规则没变（源码级）', () => {
    const studio = readFileSync(resolve(process.cwd(), 'src/views/cover/CoverStudio.tsx'), 'utf8');
    // T-274：清空按形态分支，写描述只清描述、用参考图只清参考图；两形态都不碰封面文字
    expect(studio).toContain("setPrompt(''); setNegativePrompt(''); setPromptFromRanking(false);");
    // V1 / V2 两条生成路径的封面文字字段名与取值规则都没变（T-274 之后在 builder 里各一份）
    const builders = readFileSync(resolve(process.cwd(), 'src/views/cover/coverRequestBuilders.ts'), 'utf8');
    expect(builders.match(/title: input\.showTitle \? input\.titleText\.trim\(\) : undefined/g) ?? []).toHaveLength(2);
    expect(builders.match(/author: input\.showTitle \? input\.authorText\.trim\(\) : undefined/g) ?? []).toHaveLength(2);
  });
});

describe('e 生成请求：封面文字字段名与取值规则未变（桩断言请求体）', () => {
  const startGenerate = async () => {
    sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({ prompt: '一个少年站在山崖上' }));
    const view = renderStudio();
    fireEvent.change(await screen.findByTestId('cover-title-input'), { target: { value: '我的书名' } });
    fireEvent.change(screen.getByTestId('cover-author-input'), { target: { value: '某作者' } });
    fireEvent.click(screen.getByRole('button', { name: /生成封面/ }));
    await waitFor(() => expect(h.generateText2Image).toHaveBeenCalledTimes(1));
    return view;
  };

  it('请求体带 title/author，键名与值没变', async () => {
    await startGenerate();
    const body = h.generateText2Image.mock.calls[0][0];
    expect(body.title).toBe('我的书名');
    expect(body.author).toBe('某作者');
    // 写描述形态只走 V1：请求体里**不再**出现任何参考图字段（T-274 请求体互斥）
    // 批4-14 起多带排版三键（标题位置/竖排/目标平台），其余键名不变
    expect(Object.keys(body).sort()).toEqual([
      'author', 'height', 'model_id', 'negative_prompt', 'novel_id', 'prompt',
      'quality', 'seed', 'style_preset', 'style_strength', 'target_platforms',
      'title', 'title_position', 'vertical_title', 'width',
    ]);
  });

  it('封面文字开关关掉 ⇒ title/author 仍是 undefined（规则未变）', async () => {
    sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({ prompt: '一个少年站在山崖上' }));
    renderStudio();
    fireEvent.change(await screen.findByTestId('cover-title-input'), { target: { value: '我的书名' } });
    fireEvent.click(screen.getByTestId('cover-title-toggle'));
    fireEvent.click(screen.getByRole('button', { name: /生成封面/ }));
    await waitFor(() => expect(h.generateText2Image).toHaveBeenCalledTimes(1));
    const body = h.generateText2Image.mock.calls[0][0];
    expect(body.title).toBeUndefined();
    expect(body.author).toBeUndefined();
  });
});

describe('f 窄面板 320px：无横向溢出、不换行错位', () => {
  /** 320px 面板 = 面板内 10px 内边距 × 2，内容区 300px */
  const CONTENT_BUDGET = 300;

  it('封面文字块内没有任何节点声明超过内容区的固定宽度（真正的溢出条件）', () => {
    renderStudio();
    const block = screen.getByTestId('cover-group-cover-text');
    const offenders: string[] = [];
    for (const el of Array.from(block.querySelectorAll<HTMLElement>('*'))) {
      for (const prop of ['width', 'minWidth'] as const) {
        const raw = el.style[prop];
        const px = /^([0-9.]+)px$/.exec(raw);
        if (px && Number(px[1]) > CONTENT_BUDGET) offenders.push(prop + ':' + raw + ' @' + el.tagName);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('滚动区 overflowX=hidden，且 scrollWidth <= clientWidth + 1', () => {
    renderStudio();
    const scroller = screen.getByTestId('cover-param-scroll');
    expect(scroller.style.overflowX).toBe('hidden');
    expect(scroller.scrollWidth).toBeLessThanOrEqual(scroller.clientWidth + 1);

    for (const id of ['cover-group-cover-text', 'cover-param-scroll']) {
      const el = screen.getByTestId(id);
      expect(el.scrollWidth).toBeLessThanOrEqual(el.clientWidth + 1);
    }
  });

  it('颜色行允许收缩：容器不设 nowrap，色块与描边可换行而不是撑破面板', () => {
    renderStudio();
    const row = screen.getByTestId('cover-title-colors').parentElement as HTMLElement;
    // 颜色行用 flex + flexWrap:wrap：320px 下第三行会折行，而不是横向溢出
    expect(row.style.display).toBe('flex');
    expect(row.style.flexWrap).toBe('wrap');
    const colors = screen.getByTestId('cover-title-colors');
    expect(colors.style.whiteSpace).not.toBe('nowrap');
  });
});

describe('h cleanNovelTitle：只清书名号与署名尾巴，正文一个字不丢', () => {
  it.each([
    ['《X》 作者：Y', 'X'],
    ['《不懂别乱说，我这不是杂灵根》 作者：木…', '不懂别乱说，我这不是杂灵根'],
    ['《X》', 'X'],
    ['X', 'X'],
    ['《X》- Y', 'X'],
    ['  X  ', 'X'],
    ['X 文/某某', 'X'],
    ['X 著', 'X'],
  ])('%s ⇒ %s', (raw, expected) => {
    expect(cleanNovelTitle(raw)).toBe(expected);
  });

  it('括号里只有署名时截断后连空括号一起收掉（正文型括号不动）', () => {
    // 定这条的理由：命中的是「作者：」这个署名标记，不是括号本身；
    // 收掉的也只是截断后剩下的空壳「（」，书名正文里的括号不受影响（见下一条）。
    expect(cleanNovelTitle('X（作者：Y）')).toBe('X');
    expect(cleanNovelTitle('《X（第二部）》')).toBe('X（第二部）');
  });

  it('顿号/问号/感叹号/非书名号括号一个字符都不许丢', () => {
    const withPunctuation = '谁把我的修仙游戏玩出键扣了？';
    expect(cleanNovelTitle('《' + withPunctuation + '》')).toBe(withPunctuation);
    expect(cleanNovelTitle('《剑、酒、与远方！》')).toBe('剑、酒、与远方！');
  });

  it('没有空格的连字符不当署名分隔符（不过度清洗）', () => {
    expect(cleanNovelTitle('《冰与火-第一部》')).toBe('冰与火-第一部');
  });

  it('清洗成空则回退原始作品名，绝不返回空串', () => {
    expect(cleanNovelTitle('《》')).toBe('《》');
    expect(cleanNovelTitle('')).toBe('');
    expect(cleanNovelTitle('   ')).toBe('   ');
  });
});

describe('i 切作品后：书名框=清洗后的书名，作品下拉=原名', () => {
  it('书名输入框拿到清洗后的书名', async () => {
    renderStudio({ novelId: 'n1' });
    await waitFor(() => expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('长夜行'));
  });

  it('作品下拉里的显示保持原名（用户明确要求上面那处不改）', async () => {
    renderStudio();
    const novelModel = screen.getByTestId('cover-group-novel-model');
    // 作品下拉显示的是原串（含书名号与署名尾巴），清洗只发生在书名框
    expect(within(novelModel).getAllByText(RAW_N1_TITLE).length).toBeGreaterThanOrEqual(1);
    expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('长夜行');
    // 下拉的选项数据源也没被清洗（源码级：label 仍是 n.title 原值）
    const src = readFileSync(resolve(process.cwd(), 'src/views/cover/CoverStudio.tsx'), 'utf8');
    expect(src).toContain("options={shelfNovels.map((n) => ({ label: n.title || '未命名作品', value: n.id }))}");
  });
});

describe('j 生成请求里的书名 = 清洗后的值', () => {
  it('自动带出的书名进请求体时已去掉书名号与署名尾巴', async () => {
    sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({ prompt: '一个少年站在山崖上' }));
    renderStudio({ novelId: 'n1' });
    await waitFor(() => expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('长夜行'));
    fireEvent.click(screen.getByRole('button', { name: /生成封面/ }));
    await waitFor(() => expect(h.generateText2Image).toHaveBeenCalledTimes(1));
    const body = h.generateText2Image.mock.calls[0][0];
    expect(body.title).toBe('长夜行');
    expect(body.title).not.toContain('作者');
    expect(body.title).not.toContain('《');
    expect(body.author).toBe('甲作者');
  });
});

