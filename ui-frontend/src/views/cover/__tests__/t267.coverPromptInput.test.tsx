// @vitest-environment jsdom
/**
 * T-267 · 封面创作「提示词」输入框
 *
 * 现场事实（改前）：prompt state 与 cover-prompt-prefill 预填都在，
 * 但 \`views/cover\` 里一个 TextArea 都没有 ⇒ 用户没有任何地方能写/改/粘贴提示词，
 * 「用提示词创作封面」这条链路对用户等于不通。
 *
 * 本文件锁这些事：
 *  a. 输入框真的存在且可编辑（改一次就能看到 state 反映到界面上），字符数实时正确；
 *  b. 整块可折叠、折叠状态在本次会话内保持（组件重新挂载仍记得），刷新回默认展开；
 *  c. 从扫榜带入时给出可见标记 + 「清空」只清提示词（风格/尺寸/书名一概不动）；
 *  d. 留空 ⇒ 请求体里没有 prompt 键；写了 ⇒ 必须**真的走 V1 /cover/generate** 且值一致；
 *  e. 负向提示词同一套规则（空不带键 / 非空带上），与既有 negative_prompt 逻辑一致；
 *  f. 生成成功后才渲染「本次实际提示词」（后端回 prompt_used 才有；没有就不留空壳）。
 *
 * 分流规则（本单明确要求）：手写提示词非空 ⇒ 一律走 V1；为空 ⇒ 保持现行为
 * （有概念走 V2、没概念走 V1）。原因：V2 的 schema 里没有 prompt 字段，
 * 塞进去会被 pydantic 静默丢弃 —— 「说按你的描述画、其实没用」是绝对不许出现的。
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

const CONCEPT = {
  concept_id: 'concept-1',
  concept_type: 'character',
  title: '概念甲',
  visual_story: 'a young swordsman on a cliff',
  subject: 'swordsman',
  character: 'black robe',
  environment: 'cliff',
  action: 'standing',
  composition: 'centered',
  camera: 'wide shot',
  focal_point: 'sword',
  color_palette: ['deep blue'],
  lighting: 'moonlight',
  mood: 'solemn',
  negative_constraints: 'no text',
  key_elements: ['sword'],
  rationale: 'reason',
};

const renderStudio = (props: { novelId?: string; initialMode?: 'full_creation' | 'style_and_comp' } = {}) =>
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
  h.coverDirector.mockReset().mockResolvedValue({
    code: 0, message: '', data: { novel_title: '', genre: '', synopsis: '', concepts: [CONCEPT] },
  });
  h.analyzeCoverStyle.mockReset().mockResolvedValue({
    code: 0,
    message: '',
    data: {
      style: { color_palette: ['deep blue'], mood: 'solemn', lighting: 'moonlight', art_direction: 'cinematic' },
      composition: { focal_subject: 'swordsman', shot_type: 'wide' },
      raw_analysis: 'stub',
      source: 'vision',
      actual_model: 'vision-a',
    },
  });
  sessionStorage.clear();
  localStorage.clear();
  coverPromptPanelUi.open = true;
});

const promptInput = () => screen.getByTestId('cover-prompt-input') as HTMLTextAreaElement;

/**
 * 用参考图形态的完整前置：选一张参考图 → 分析出风格/构图 → 生成概念 → 选中。
 * T-274 之后 V2 只在「用参考图」形态出现，且要求图 + 分析结果 + 概念三件齐。
 */
const setupReferenceWithConcept = async (opts: { negative?: string } = {}) => {
  renderStudio();
  if (opts.negative) {
    fireEvent.click(screen.getByTestId('cover-negative-toggle'));
    fireEvent.change(screen.getByTestId('cover-negative-input'), { target: { value: opts.negative } });
  }
  // 从默认的「写描述」切到「用参考图」：切的这个动作本身不该清掉任何东西
  fireEvent.click(screen.getByText('用参考图'));
  const openers = await screen.findAllByRole('button', { name: /排行榜/ });
  fireEvent.click(openers[0]);
  // 榜单卡片按 title 定位：书名文字同时出现在第 3 步摘要里，按文字找会点错
  const card = await waitFor(() => {
    const el = document.querySelector('[title^="长夜行 · "]') as HTMLElement | null;
    if (!el) throw new Error('picker card not ready');
    return el;
  });
  fireEvent.click(card);
  fireEvent.click(await screen.findByRole('button', { name: /使用并分析风格/ }));
  await waitFor(() => expect(h.analyzeCoverStyle).toHaveBeenCalled());
  await waitFor(() => expect(screen.getByTestId('cover-analysis-state')).toHaveAttribute('data-state', 'done'));
  // 不再强制先生成概念：参考图形态生成时自动组装基础概念（AI Director 只是可选规划）
};

const clickGenerate = async (viMock: any) => {
  fireEvent.click(screen.getByTestId('cover-generate-button'));
  await waitFor(() => expect(viMock).toHaveBeenCalledTimes(1));
  return viMock.mock.calls[0][0];
};

describe('a 输入框存在且可编辑，字符数实时正确', () => {
  it('「提示词」块里有 1 个可编辑的多行正向输入框', () => {
    renderStudio();
    const block = screen.getByTestId('cover-group-prompt');
    const area = within(block).getByTestId('cover-prompt-input');
    expect(area.tagName).toBe('TEXTAREA');
    expect(area).not.toBeDisabled();
    expect(screen.getAllByTestId('cover-prompt-input')).toHaveLength(1);
  });

  it('输入后 state 立刻反映到界面（受控输入），字符数跟着变', () => {
    renderStudio();
    expect(screen.getByTestId('cover-prompt-count')).toHaveTextContent('0 / 800');
    fireEvent.change(promptInput(), { target: { value: '海边灯塔，少年回望' } });
    expect(promptInput().value).toBe('海边灯塔，少年回望');
    expect(screen.getByTestId('cover-prompt-count')).toHaveTextContent('9 / 800');
  });

  it('块内有一行留空说明（留空不是没设置，是交给后端生成）', () => {
    renderStudio();
    const block = screen.getByTestId('cover-group-prompt');
    expect(within(block).getByText('留空则按你选的风格与作品信息自动生成')).toBeInTheDocument();
  });

  it('负向提示词默认收起，展开后同样可编辑且有自己的字数', () => {
    renderStudio();
    expect(screen.queryByTestId('cover-negative-input')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('cover-negative-toggle'));
    const neg = screen.getByTestId('cover-negative-input') as HTMLTextAreaElement;
    fireEvent.change(neg, { target: { value: '文字, 水印' } });
    expect(neg.value).toBe('文字, 水印');
    expect(screen.getByTestId('cover-negative-count')).toHaveTextContent('6 / 800');
  });
});

describe('b 折叠/展开：默认展开，折叠在本次会话内保持', () => {
  it('默认展开（不需要先点一下才看得见输入框）', () => {
    renderStudio();
    expect(promptInput()).toBeInTheDocument();
  });

  it('点折叠 ⇒ 输入框消失；再点 ⇒ 回来，且内容不丢', () => {
    renderStudio();
    fireEvent.change(promptInput(), { target: { value: '留下这行字' } });
    fireEvent.click(screen.getByTestId('cover-prompt-toggle'));
    expect(screen.queryByTestId('cover-prompt-input')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-negative-toggle')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('cover-prompt-toggle'));
    expect(promptInput().value).toBe('留下这行字');
  });

  it('折叠状态在本次会话内保持（组件重新挂载仍记得）', () => {
    const first = renderStudio();
    fireEvent.click(screen.getByTestId('cover-prompt-toggle'));
    expect(screen.queryByTestId('cover-prompt-input')).not.toBeInTheDocument();
    first.unmount();
    renderStudio();
    expect(screen.queryByTestId('cover-prompt-input')).not.toBeInTheDocument();
  });

  it('折叠状态不落盘（刷新页面就回默认展开，不跟用户进下一次打开）', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/views/cover/coverPromptUiState.ts'), 'utf8');
    expect(src).not.toContain('sessionStorage');
    expect(src).not.toContain('localStorage');
    expect(src).toContain('open: true');
  });
});

describe('c 从扫榜带入：可见标记 + 清空只清提示词', () => {
  const seedPrefill = () => {
    sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({
      prompt: '一个少年站在山崖上，月光，电影感',
      negative_prompt: '文字, 水印',
      title: '《长夜行》 作者：甲作者',
    }));
  };

  it('预填内容进输入框，并显示「已从扫榜带入」', async () => {
    seedPrefill();
    renderStudio({ novelId: 'n1' });
    await waitFor(() => expect(promptInput().value).toBe('一个少年站在山崖上，月光，电影感'));
    expect(screen.getByTestId('cover-prompt-prefill-badge')).toHaveTextContent('已从扫榜带入');
    expect((screen.getByTestId('cover-negative-input') as HTMLTextAreaElement).value).toBe('文字, 水印');
  });

  it('点「清空」⇒ 提示词空、标记消失，书名/风格/尺寸一概不动', async () => {
    seedPrefill();
    renderStudio({ novelId: 'n1' });
    await waitFor(() => expect(promptInput().value).not.toBe(''));

    // 用户先自己改两处「别的参数」：书名 + 比例
    fireEvent.change(screen.getByTestId('cover-title-input'), { target: { value: '我改的书名' } });
    fireEvent.click(within(screen.getByTestId('cover-param-scroll')).getByText('1:1'));

    fireEvent.click(screen.getByTestId('cover-prompt-prefill-clear'));

    expect(promptInput().value).toBe('');
    expect((screen.getByTestId('cover-negative-input') as HTMLTextAreaElement).value).toBe('');
    expect(screen.queryByTestId('cover-prompt-prefill-badge')).not.toBeInTheDocument();
    // 其它参数没被「清空」连坐
    expect((screen.getByTestId('cover-title-input') as HTMLInputElement).value).toBe('我改的书名');

    // 行为级复核：清空后这次生成仍用着刚改过的书名与尺寸
    const body = await clickGenerate(h.generateText2Image);
    expect(body.title).toBe('我改的书名');
    expect(body.width).toBe(512);
    expect(body.height).toBe(512);
  });
});

describe('d 留空 vs 手写：请求体与分流（桩断言请求体）', () => {
  it('留空 ⇒ 请求体里没有 prompt 键（不是空串，是根本没这个键）', async () => {
    renderStudio();
    expect(screen.getByTestId('cover-generate-button')).toHaveAttribute('data-generate-route', 'v1');
    const body = await clickGenerate(h.generateText2Image);
    expect(Object.keys(body)).not.toContain('prompt');
    expect('prompt' in body).toBe(false);
  });

  it('手写 ⇒ 真的走 V1 /cover/generate，且请求体 prompt 与输入一致', async () => {
    renderStudio();
    fireEvent.change(promptInput(), { target: { value: '雨夜霓虹下的女剑客' } });
    const body = await clickGenerate(h.generateText2Image);
    expect(body.prompt).toBe('雨夜霓虹下的女剑客');
    expect(h.generateCoverV2).not.toHaveBeenCalled();
  });

  it('写描述形态里根本没有概念入口（概念不参与就不可能被悄悄忽略）', async () => {
    renderStudio();
    // 连「生成概念」的入口都不渲染：留着就是骗人（T-274 互斥渲染）
    expect(screen.queryByRole('button', { name: /生成概念/ })).not.toBeInTheDocument();
    fireEvent.change(promptInput(), { target: { value: '我想自己定画面' } });
    expect(screen.getByTestId('cover-generate-button')).toHaveAttribute('data-generate-route', 'v1');
    const body = await clickGenerate(h.generateText2Image);
    expect(body.prompt).toBe('我想自己定画面');
    expect(h.generateCoverV2).not.toHaveBeenCalled();
  });

  it('用参考图形态：选图 + 分析 + 概念 ⇒ 走 V2，且请求体里不含 prompt（V2 不认这个字段）', async () => {
    await setupReferenceWithConcept();
    expect(screen.getByTestId('cover-generate-button')).toHaveAttribute('data-generate-route', 'v2');
    const body = await clickGenerate(h.generateCoverV2);
    expect(Object.keys(body)).not.toContain('prompt');
    expect(h.generateText2Image).not.toHaveBeenCalled();
  });

  it('V2 端点的 schema 里确实没有 prompt 字段（后端源码级复核，防回退）', () => {
    const src = readFileSync(resolve(process.cwd(), '../backend/app/api/cover.py'), 'utf8');
    const v2 = src.slice(src.indexOf('class GenerateV2Request'), src.indexOf('class GenerateV2Response'));
    expect(v2).not.toMatch(/^\s+prompt:/m);
    const v1 = src.slice(src.indexOf('class CoverGenerateRequest'), src.indexOf('class CoverPromptRequest'));
    expect(v1).toMatch(/^\s+prompt: Optional\[str\]/m);
  });
});

describe('e 负向提示词：与既有 negative_prompt 逻辑一致', () => {
  it('留空 ⇒ 请求体不带 negative_prompt（serialize 后无该键）', async () => {
    renderStudio();
    const body = await clickGenerate(h.generateText2Image);
    expect(body.negative_prompt).toBeUndefined();
    expect(Object.keys(JSON.parse(JSON.stringify(body)))).not.toContain('negative_prompt');
  });

  it('填了 ⇒ 带上且值一致（V1 与 V2 两条路都一样）', async () => {
    renderStudio();
    fireEvent.click(screen.getByTestId('cover-negative-toggle'));
    fireEvent.change(screen.getByTestId('cover-negative-input'), { target: { value: '文字, 水印, 变形' } });
    const v1Body = await clickGenerate(h.generateText2Image);
    expect(v1Body.negative_prompt).toBe('文字, 水印, 变形');
  });

  it('V2 路径：负向留空 ⇒ 请求体里没有 negative_prompt 键', async () => {
    await setupReferenceWithConcept();
    const body = await clickGenerate(h.generateCoverV2);
    expect(Object.keys(JSON.parse(JSON.stringify(body)))).not.toContain('negative_prompt');
  });

  it('V2 路径：负向填了 ⇒ 带上且值一致（负向两形态共用同一份输入值）', async () => {
    // 负向框只在「写描述」形态可见；切到用参考图后值仍在、照旧发出去
    await setupReferenceWithConcept({ negative: 'no text' });
    expect(screen.queryByTestId('cover-negative-input')).not.toBeInTheDocument();
    const body = await clickGenerate(h.generateCoverV2);
    expect(body.negative_prompt).toBe('no text');
  });
});

describe('f 生成后显示「本次实际提示词」（唯一凭据）', () => {
  it('后端回 prompt_used ⇒ 结果区出现可折叠的一块，展开后内容一致', async () => {
    h.generateText2Image.mockResolvedValue({
      data: { image_url: 'https://img.example/cover.png', prompt_used: 'auto: 长夜行, 月下剑客, cinematic' },
    });
    renderStudio();
    await clickGenerate(h.generateText2Image);
    const block = await screen.findByTestId('cover-prompt-used');
    expect(within(block).getByText('本次实际提示词')).toBeInTheDocument();
    expect(screen.queryByTestId('cover-prompt-used-text')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('cover-prompt-used-toggle'));
    expect(screen.getByTestId('cover-prompt-used-text')).toHaveTextContent('auto: 长夜行, 月下剑客, cinematic');
  });

  it('手写提示词的那次生成，回显里能看见自己写的字（真的被用了）', async () => {
    h.generateText2Image.mockResolvedValue({
      data: { image_url: 'https://img.example/cover.png', prompt_used: '雨夜霓虹, art style: cinematic' },
    });
    renderStudio();
    fireEvent.change(promptInput(), { target: { value: '雨夜霓虹' } });
    await clickGenerate(h.generateText2Image);
    fireEvent.click(await screen.findByTestId('cover-prompt-used-toggle'));
    expect(screen.getByTestId('cover-prompt-used-text')).toHaveTextContent('雨夜霓虹');
  });

  it('后端没回 prompt_used ⇒ 不渲染空壳', async () => {
    h.generateText2Image.mockResolvedValue({ data: { image_url: 'https://img.example/cover.png' } });
    renderStudio();
    await clickGenerate(h.generateText2Image);
    await waitFor(() => expect(screen.getByAltText('封面预览')).toBeInTheDocument());
    expect(screen.queryByTestId('cover-prompt-used')).not.toBeInTheDocument();
  });
});

describe('g 版面与文案纪律', () => {
  /**
   * T-319 顺序改造（原断言「提示词块在封面文字之后」已作废，不是删掉）：
   * 新顺序 = 切换器 → 作品与模型 → 提示词块 → 封面文字 → 形态状态。
   * 强度不降：仍然钉「整体次序 + 唯一性 + 相邻关系」，只是期望值换到新位置。
   */
  it('提示词块紧跟「作品与模型」：切换器 → 作品与模型 → 提示词块 → 封面文字 → 形态状态', () => {
    renderStudio();
    const ids = [
      'cover-approach-switch',
      'cover-group-novel-model',
      'cover-group-prompt',
      'cover-group-cover-text',
      'cover-approach-status',
    ];
    const panel = screen.getByTestId('cover-param-scroll');
    const ordered = ids
      .map((id) => within(panel).getByTestId(id))
      .sort((x, y) => (x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    expect(ordered.map((el) => el.getAttribute('data-testid'))).toEqual(ids);
  });

  it('相邻 + 唯一（强度不降）：分步折叠后提示词块独占第 2 步，前后步分别是作品与模型、封面文字，且全页只有一份', () => {
    renderStudio();
    const prompt = screen.getByTestId('cover-group-prompt');
    const step2 = screen.getByTestId('cover-step-2');
    expect(step2.contains(prompt)).toBe(true);
    expect(screen.getByTestId('cover-step-1').contains(screen.getByTestId('cover-group-novel-model'))).toBe(true);
    expect(screen.getByTestId('cover-step-3').contains(screen.getByTestId('cover-group-cover-text'))).toBe(true);
    // 步序相邻：1 → 2 → 3，中间不夹别的步
    const steps = ['cover-step-1', 'cover-step-2', 'cover-step-3'].map((id) => screen.getByTestId(id));
    expect(steps[0].compareDocumentPosition(steps[1]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(steps[1].compareDocumentPosition(steps[2]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByTestId('cover-group-prompt')).toHaveLength(1);
  });

  it('窄面板 320px：提示词块里没有超过内容区的固定宽度', () => {
    renderStudio();
    fireEvent.click(screen.getByTestId('cover-negative-toggle'));
    const block = screen.getByTestId('cover-group-prompt');
    const offenders: string[] = [];
    for (const el of Array.from(block.querySelectorAll<HTMLElement>('*'))) {
      for (const prop of ['width', 'minWidth'] as const) {
        const raw = el.style[prop];
        const px = /^([0-9.]+)px$/.exec(raw);
        if (px && Number(px[1]) > 300) offenders.push(prop + ':' + raw + ' @' + el.tagName);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('新增这块的界面文案全部来自 plainCopy（块内零中文字面量）', () => {
    // T-274：提示词块整体搬进 blocks/CoverPromptBlock.tsx，源码级检查跟着换文件
    const src = readFileSync(resolve(process.cwd(), 'src/views/cover/blocks/CoverPromptBlock.tsx'), 'utf8');
    const start = src.indexOf('<div data-testid="cover-group-prompt"');
    const end = src.length;
    expect(start).toBeGreaterThan(0);
    expect(end).toBeGreaterThan(start);
    // 注释允许写中文（那是给维护者看的），界面文案必须在 plainCopy 里
    const block = src.slice(start, end).replace(/\{\/\*[\s\S]*?\*\/\}/g, '');
    const cjk = block.match(/[\u4e00-\u9fa5]/g) ?? [];
    expect(cjk).toEqual([]);
  });
});
