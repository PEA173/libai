// @vitest-environment jsdom
/**
 * T-278 · 平台尺寸接进封面创作界面（T-270 只做了纯函数）
 *
 * 用户给的规格与工作流：起点/番茄/七猫 600×800（3:4）首选、晋江 200×280（≤500KB）、
 * 17K 188×270（<40KB）、纵横 210×280、飞卢 120×160；**以最高需求尺寸为画布 → 按目标裁边
 * → 缩小**；为缩略图设计（书名够大）；避坑（禁二维码/水印/真人露脸，72dpi 足够，稳妥 ≤2MB）。
 *
 * 本文件锁这些事（一条一个断言点，编号对齐任务书）：
 *  a. 多选平台 ⇒ 画布取首选面积最大者（600×800）、理由原样可见、出图请求就用这个尺寸，且手动比例/分辨率整块消失；
 *  b. 纯数据：RATIO_OPTIONS 含 2:3；RESOLUTION_PRESETS 有 ≥1400×2100 的 2:3 档；
 *  c. 导出面板逐平台一行（3 个平台 ⇒ 3 行），每行有尺寸 + 裁切说明（含像素数）；
 *  d. 画布选小 ⇒ upscaled 显式警告（组件级，因为界面画布恒取最大尺寸）；
 *  e. 体积闸门：超限 ⇒ 给质量档并真的重编码（IO 桩断言）；超 2MB 未超限 ⇒ 只提醒不阻断；
 *  f. 可读性：小字号 + 长书名 ⇒ 提示 + 建议字号；达标 ⇒ 不出现；
 *  g. 避坑说明渲染（二维码 / 水印 / 真人 / 72dpi）；
 *  h. 文案纪律：不出现 preset / platformId / upscaled 这类内部词；
 *  反. 把画布改回「手动固定 3:4」⇒ a 必须红（见任务交付说明里的反向验证记录）。
 */
import { describe, it, expect, vi, beforeEach, beforeAll, afterEach } from 'vitest';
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

vi.mock('@/services/rankingApi', () => ({
  getRanking: vi.fn(async () => ({ books: [] })),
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
import CoverExportPlanBlock from '../blocks/CoverExportPlanBlock';
import { RATIO_OPTIONS, RESOLUTION_PRESETS } from '../coverCanvasOptions';
import { planExports, pickCanvasSize, DPI_HINT, FORBIDDEN_ELEMENTS } from '../coverPlatformSpecs';
import { planExportEncoding, dataUrlBytes, strictestLimitBytes } from '../coverExportGate';
import { runCoverExport } from '../coverExportDownload';
import type { CoverExportIo } from '../coverExportDownload';
import {
  COVER_CANVAS_FOLLOW,
  COVER_CANVAS_REASON_LABEL,
  COVER_EXPORT_UPSCALED,
  COVER_PLATFORM_EMPTY_HINT,
  COVER_PLATFORM_GROUP_TITLE,
  COVER_READABILITY_TOO_SMALL,
  COVER_TITLE_FONT_LABEL,
} from '../../../design-system/copy/plainCopy';

const IMAGE_MODEL = {
  id: 'c-image', name: '生图模型', model: 'agnes-image-2.5-flash', provider: 'agnes',
  maxTokens: 4096, temperature: 1, capabilities: ['image'],
};
const NOVELS = [{ id: 'n1', title: '长夜行', author: '甲作者' }];
// 令牌值全部走 var(--ds-*)：样式棘轮按文件计硬编码颜色，测试文件也不例外
const THEME = {
  bg: 'var(--ds-canvas)', panelBg: 'var(--ds-surface)', panelBorder: 'var(--ds-border)',
  textPrimary: 'var(--ds-text-primary)', textSecondary: 'var(--ds-text-secondary)',
  accent: 'var(--ds-accent)', groupBg: 'var(--ds-surface)', softBg: 'var(--ds-surface)',
};

const renderStudio = (initialMode?: 'full_creation' | 'style_reference' | 'comp_reference' | 'style_and_comp') =>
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
  h.models = [IMAGE_MODEL];
  h.novels = NOVELS.map((n) => ({ ...n }));
  h.generateText2Image.mockReset().mockResolvedValue({ data: { image_url: 'https://img.example/cover.png' } });
  sessionStorage.clear();
  localStorage.clear();
  (Element.prototype as any).scrollIntoView = vi.fn();
});

afterEach(() => {
  vi.useRealTimers();
});

/* ── helpers ─────────────────────────────────────────────────────── */

const selectPlatforms = (ids: string[]) => {
  for (const id of ids) fireEvent.click(screen.getByTestId('cover-platform-chip-' + id));
};

const toggleChip = (id: string) => {
  fireEvent.click(screen.getByTestId('cover-platform-chip-' + id));
};

/** 字号输入框：antd 的 InputNumber 把 data-testid 落在里面的 input 上，两种都兼容 */
const fontInputElement = (): HTMLInputElement => {
  const host = screen.getByTestId('cover-title-font-input');
  const input = host.tagName === 'INPUT' ? host : host.querySelector('input');
  if (!input) throw new Error('找不到字号输入框');
  return input as HTMLInputElement;
};

const clickGenerate = async () => {
  fireEvent.click(screen.getByTestId('cover-generate-button'));
  await waitFor(() => expect(h.generateText2Image).toHaveBeenCalledTimes(1));
  return h.generateText2Image.mock.calls[0][0];
};

/** 造一个「这么多字节」的 dataURL（base64 长度反推，不真编码） */
const makeDataUrl = (bytes: number, mime: string) =>
  'data:' + mime + ';base64,' + 'A'.repeat(Math.ceil((bytes * 4) / 3));

/* ══ a 多选平台 ⇒ 画布尺寸正确 + 理由可见 ══════════════════════════ */

describe('a 多选平台定画布', () => {
  it('a1 勾起点+番茄+晋江 ⇒ 画布 600×800（3:4），理由文本原样可见', () => {
    renderStudio();
    selectPlatforms(['qidian', 'fanqie', 'jinjiang']);

    const reason = screen.getByTestId('cover-canvas-reason-text');
    const expected = pickCanvasSize(['qidian', 'fanqie', 'jinjiang']).reason;
    // 原样显示：不改写、不截断
    expect(reason.textContent).toBe(expected);
    expect(reason.textContent).toContain('600×800');
    expect(reason.textContent).toContain('起点中文网');
    expect(screen.getByTestId('cover-canvas-reason')).toHaveTextContent(COVER_CANVAS_REASON_LABEL);

    const follow = screen.getByTestId('cover-canvas-follow').textContent || '';
    expect(follow).toBe(COVER_CANVAS_FOLLOW('600 × 800', '3:4'));
  });

  it('a2 勾上平台后，手动的比例/分辨率不再出现（没有和平台矛盾的选项）', () => {
    renderStudio();
    // 没选平台时手动项在
    expect(screen.getByText('图片比例')).toBeInTheDocument();
    expect(screen.getByText('分辨率')).toBeInTheDocument();
    expect(screen.getByTestId('cover-platform-empty')).toHaveTextContent(COVER_PLATFORM_EMPTY_HINT);

    selectPlatforms(['fanqie']);
    expect(screen.queryByText('图片比例')).not.toBeInTheDocument();
    expect(screen.queryByText('分辨率')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cover-platform-empty')).not.toBeInTheDocument();
  });

  it('a3 出图请求直接使用画布尺寸（600×800），不是手动档', async () => {
    renderStudio();
    selectPlatforms(['qidian', 'fanqie']);
    const body = await clickGenerate();
    expect(body.width).toBe(600);
    expect(body.height).toBe(800);
  });

  it('a4 取消勾选回到手动模式，chip 状态可读', () => {
    renderStudio();
    selectPlatforms(['fanqie']);
    expect(screen.getByTestId('cover-platform-chip-fanqie')).toHaveAttribute('aria-checked', 'true');
    toggleChip('fanqie');
    expect(screen.getByTestId('cover-platform-chip-fanqie')).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByText('图片比例')).toBeInTheDocument();
  });
});

/* ══ b 纯数据：2:3 档 + ≥1400×2100 ═══════════════════════════════ */

describe('b 比例/分辨率档位补足', () => {
  it('b1 RATIO_OPTIONS 含 2:3（番茄首选）', () => {
    expect(RATIO_OPTIONS.map((r) => r.value)).toContain('2:3');
  });

  it('b2 RESOLUTION_PRESETS 存在 ≥1400×2100 的 2:3 档，且排第一', () => {
    const presets = RESOLUTION_PRESETS['2:3'];
    expect(presets.length).toBeGreaterThan(0);
    const big = presets.filter((p) => p.width >= 1400 && p.height >= 2100);
    expect(big.length).toBeGreaterThan(0);
    expect(presets[0]).toMatchObject({ width: 1400, height: 2100 });
    // 档位自身必须真的是 2:3，别拿一个 3:4 的尺寸冒充
    for (const preset of presets) {
      expect(Math.abs(preset.width / preset.height - 2 / 3)).toBeLessThan(0.005);
    }
  });

  it('b3 每个比例的档位与该比例一致（5:7 也补上了）', () => {
    expect(RATIO_OPTIONS.map((r) => r.value)).toContain('5:7');
    for (const option of RATIO_OPTIONS) {
      const [w, hh] = option.label.split(':').map(Number);
      const want = w / hh;
      for (const preset of RESOLUTION_PRESETS[option.value]) {
        expect(Math.abs(preset.width / preset.height - want)).toBeLessThan(0.01);
      }
    }
  });
});

/* ══ c 导出面板逐平台一行 ═════════════════════════════════════════ */

describe('c 导出面板', () => {
  it('c1 选 3 个平台 ⇒ 3 行，每行含尺寸与裁切说明（带像素数）', () => {
    renderStudio();
    selectPlatforms(['qidian', 'fanqie', 'jinjiang']);

    const group = screen.getByTestId('cover-group-export');
    const rows = ['qidian', 'fanqie', 'jinjiang'].map((id) => screen.getByTestId('cover-export-row-' + id));
    expect(rows).toHaveLength(3);
    expect(group).toContainElement(rows[0]);

    expect(screen.getByTestId('cover-export-size-fanqie')).toHaveTextContent('600 × 800');
    expect(screen.getByTestId('cover-export-size-qidian')).toHaveTextContent('600 × 800');
    expect(screen.getByTestId('cover-export-size-jinjiang')).toHaveTextContent('200 × 280');

    // 裁切说明：晋江（5:7）从 3:4 画布过来必须裁左右，并写清多少 px
    const cropJinjiang = screen.getByTestId('cover-export-crop-jinjiang').textContent || '';
    expect(cropJinjiang).toContain('画布偏宽');
    expect(cropJinjiang).toMatch(/\d+px/);
    // 起点/番茄与画布同为 3:4：无需裁切
    expect(screen.getByTestId('cover-export-crop-qidian').textContent).toContain('无需裁切');
    expect(screen.getByTestId('cover-export-crop-fanqie').textContent).toContain('无需裁切');

    // 缩放：起点与画布同尺寸原样导出，晋江往下缩（没有放大）
    expect(screen.getByTestId('cover-export-scale-qidian').textContent).toContain('原尺寸');
    expect(screen.getByTestId('cover-export-scale-jinjiang').textContent).toContain('缩小到');
    expect(screen.queryByTestId('cover-export-upscaled-qidian')).not.toBeInTheDocument();
  });

  it('c2 一行一个平台：再勾一个就多一行，无平台时整块不渲染', () => {
    renderStudio();
    expect(screen.queryByTestId('cover-group-export')).not.toBeInTheDocument();
    selectPlatforms(['feilu']);
    expect(screen.getByTestId('cover-export-row-feilu')).toBeInTheDocument();
    selectPlatforms(['17k']);
    expect(screen.getAllByTestId(/^cover-export-row-/)).toHaveLength(2);
  });
});

/* ══ d upscaled 显式警告 ═════════════════════════════════════════ */

describe('d 画布选小了必须明说', () => {
  it('d1 画布 500×700 导番茄 600×800 ⇒ 出现放大警告（组件级）', () => {
    const plans = planExports({ width: 500, height: 700 }, ['fanqie', 'feilu']);
    expect(plans.find((p) => p.platform === 'fanqie')?.upscaled).toBe(true);

    render(<CoverExportPlanBlock plans={plans} theme={THEME} />);
    const warn = screen.getByTestId('cover-export-upscaled-fanqie');
    expect(warn).toHaveTextContent(COVER_EXPORT_UPSCALED);
    expect(screen.getByTestId('cover-export-scale-fanqie').textContent).toContain('要放大到');
    // 与画布同尺寸的飞卢不需要放大，不许一起报警
    expect(screen.queryByTestId('cover-export-upscaled-feilu')).not.toBeInTheDocument();
  });

  it('d2 界面画布恒取目标里最大的那张 ⇒ 正常路径不会触发放大', () => {
    const targets = ['jiniang' as any, 'qidian', 'fanqie'].filter((x) => x !== ('jiniang' as any));
    const canvas = pickCanvasSize(targets as any);
    const plans = planExports(canvas, targets as any);
    expect(plans.every((plan) => plan.upscaled === false)).toBe(true);
  });
});

/* ══ e 体积闸门 ══════════════════════════════════════════════════ */

describe('e 体积闸门', () => {
  it('e1 超上限 ⇒ 给出建议质量档（纯判定）', () => {
    const limit = strictestLimitBytes(['jinjiang']); // 500KB
    expect(limit).toBe(500 * 1024);
    const plan = planExportEncoding(3 * 1024 * 1024, limit);
    expect(plan.action).toBe('reencode');
    expect(plan.quality).toBe(60); // 6 倍超限 ⇒ 最低档
    expect(plan.notice).toContain('超过上限');
    expect(plan.overSoftLimit).toBe(true);
  });

  it('e2 下载走重编码路径（IO 桩断言）：PNG 超限 ⇒ 转 JPEG 并按建议档压回上限内', async () => {
    const saved: Array<{ dataUrl: string; fileName: string }> = [];
    const calls: Array<{ mime: string; quality?: number }> = [];
    const io: CoverExportIo = {
      load: async () => ({ width: 1400, height: 2100, element: {} as any }),
      createCanvas: () => ({
        ctx: { drawImage: vi.fn() } as any,
        toDataUrl: (mime, quality) => {
          calls.push({ mime, quality });
          if (mime === 'image/jpeg') {
            const bytes = quality === 0.6 ? 380 * 1024 : 900 * 1024;
            return makeDataUrl(bytes, 'image/jpeg');
          }
          return makeDataUrl(3 * 1024 * 1024, 'image/png');
        },
      }),
      save: (dataUrl, fileName) => saved.push({ dataUrl, fileName }),
    };

    const outcome = await runCoverExport(
      { imageUrl: 'https://img.example/cover.png', fileBaseName: 'cover', targets: ['jinjiang'] },
      io,
    );

    // 1) 先量 PNG，2) 再按建议档重编码成 JPEG，3) 存的是 JPEG
    expect(calls[0]).toEqual({ mime: 'image/png', quality: undefined });
    // canvas.toDataURL 的 quality 是 0~1，不是 0~100
    expect(calls[1]).toEqual({ mime: 'image/jpeg', quality: 0.6 });
    expect(outcome.mime).toBe('image/jpeg');
    expect(outcome.quality).toBe(60);
    expect(outcome.stillOver).toBe(false);
    expect(outcome.fileName).toBe('cover.jpg');
    expect(saved).toHaveLength(1);
    expect(saved[0].fileName).toBe('cover.jpg');
    expect(saved[0].dataUrl.startsWith('data:image/jpeg')).toBe(true);
    expect(outcome.bytes).toBeLessThan(500 * 1024);
  });

  it('e3 超 2MB 稳妥线但没超平台上限 ⇒ 只提醒、照常原图导出（不阻断）', async () => {
    const limit = strictestLimitBytes(['fanqie']); // 5MB
    const plan = planExportEncoding(3 * 1024 * 1024, limit);
    expect(plan.action).toBe('keep');
    expect(plan.quality).toBeNull();
    expect(plan.overSoftLimit).toBe(true);
    expect(plan.notice).toContain('稳妥线');

    const saved: Array<{ dataUrl: string; fileName: string }> = [];
    const io: CoverExportIo = {
      load: async () => ({ width: 1400, height: 2100, element: {} as any }),
      createCanvas: () => ({
        ctx: { drawImage: vi.fn() } as any,
        toDataUrl: () => makeDataUrl(3 * 1024 * 1024, 'image/png'),
      }),
      save: (dataUrl, fileName) => saved.push({ dataUrl, fileName }),
    };
    const outcome = await runCoverExport(
      { imageUrl: 'x', fileBaseName: 'cover', targets: ['fanqie'] },
      io,
    );
    expect(outcome.mime).toBe('image/png');
    expect(outcome.quality).toBeNull();
    expect(outcome.notice).toContain('稳妥线');
    expect(saved[0].fileName).toBe('cover.png');
  });

  it('e4 没选平台 ⇒ 不做体积判定（不编一个假上限）', () => {
    expect(strictestLimitBytes([])).toBeNull();
    const plan = planExportEncoding(9 * 1024 * 1024, null);
    expect(plan.action).toBe('keep');
    expect(plan.quality).toBeNull();
  });

  it('e5 界面里的下载接的就是这条闸门（源码守卫，别退回到直接 toDataURL 下载）', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/views/cover/CoverStudio.tsx'), 'utf8');
    expect(src).toContain('runCoverExport(');
    expect(src).toContain('browserCoverExportIo');
    // 下载不许绕过体积闸门自己拼 a.download（canvas.toDataURL 只许给缩略图/参考槽用）
    expect(src).not.toContain('.download =');
    expect(src).not.toContain('resizeImageToDataUrl(currentImage');
  });

  it('e6 dataURL 字节反推是纯算术（不 decode）', () => {
    expect(dataUrlBytes('data:image/png;base64,')).toBe(0);
    expect(dataUrlBytes(makeDataUrl(3000, 'image/png'))).toBeGreaterThan(2990);
    expect(dataUrlBytes(makeDataUrl(3000, 'image/png'))).toBeLessThan(3010);
  });
});

/* ══ f 缩略图可读性 ══════════════════════════════════════════════ */

describe('f 缩略图可读性提示', () => {
  it('f1 小字号 + 长书名 ⇒ 提示出现并给出建议字号', () => {
    renderStudio();
    selectPlatforms(['fanqie']); // 画布 600 宽，阈值换算下来 = 42px
    fireEvent.change(screen.getByTestId('cover-title-input'), { target: { value: '长夜行归途无人的旷野' } });

    const fontInput = fontInputElement();
    fireEvent.change(fontInput, { target: { value: '40' } });
    fireEvent.blur(fontInput);

    const hint = screen.getByTestId('cover-title-thumb-hint');
    expect(hint.textContent).toContain('缩略图上会看不清');
    expect(hint.textContent).toContain('建议字号 ≥ 42 px');
    expect(hint.textContent).toBe(COVER_READABILITY_TOO_SMALL(42));
  });

  it('f2 字号达标（跟画布自动 42px）⇒ 不出现提示', () => {
    renderStudio();
    selectPlatforms(['fanqie']);
    fireEvent.change(screen.getByTestId('cover-title-input'), { target: { value: '长夜行' } });
    expect(screen.queryByTestId('cover-title-thumb-hint')).not.toBeInTheDocument();
  });

  it('f3 提示随字号变化实时消失（40 → 120）', () => {
    renderStudio();
    selectPlatforms(['fanqie']);
    fireEvent.change(screen.getByTestId('cover-title-input'), { target: { value: '长夜行归途无人的旷野' } });
    const fontInput = fontInputElement();

    fireEvent.change(fontInput, { target: { value: '30' } });
    fireEvent.blur(fontInput);
    expect(screen.getByTestId('cover-title-thumb-hint')).toBeInTheDocument();

    fireEvent.change(fontInput, { target: { value: '120' } });
    fireEvent.blur(fontInput);
    expect(screen.queryByTestId('cover-title-thumb-hint')).not.toBeInTheDocument();
  });

  it('f4 书名输入框下也标了字号控件（提示和字号是同一个数）', () => {
    renderStudio();
    expect(screen.getByText(COVER_TITLE_FONT_LABEL)).toBeInTheDocument();
  });
});

/* ══ g 避坑说明 ══════════════════════════════════════════════════ */

describe('g 避坑说明', () => {
  it('g1 导出面板底部有二维码 / 水印 / 真人露脸与 72dpi', () => {
    renderStudio();
    selectPlatforms(['qidian']);
    const box = screen.getByTestId('cover-export-forbidden');
    expect(box).toHaveTextContent(FORBIDDEN_ELEMENTS[0].label); // 二维码
    expect(box.textContent).toContain('二维码');
    expect(box.textContent).toContain('水印');
    expect(box.textContent).toContain('真人');
    expect(box.textContent).toContain('72dpi');
    expect(screen.getByTestId('cover-export-dpi').textContent).toContain(DPI_HINT.slice(0, 12));
  });
});

/* ══ i 与 T-269/T-274 形态切换共存 ════════════════════════════════ */

describe('i 两种创作形态下都在', () => {
  it('i1 用参考图形态也有目标平台/导出面板，切到写描述后勾选状态不丢', () => {
    renderStudio('style_and_comp');
    expect(screen.getByTestId('cover-group-platforms')).toBeInTheDocument();

    selectPlatforms(['fanqie']);
    expect(screen.getByTestId('cover-export-row-fanqie')).toBeInTheDocument();

    fireEvent.click(within(screen.getByTestId('cover-approach-switch')).getByText('写描述'));

    // 切形态不清任何东西：平台勾选与导出面板都还在
    expect(screen.getByTestId('cover-group-platforms')).toBeInTheDocument();
    expect(screen.getByTestId('cover-export-row-fanqie')).toBeInTheDocument();
    expect(screen.getByTestId('cover-platform-chip-fanqie')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('cover-canvas-reason-text').textContent).toContain('600×800');
  });
});

/* ══ h 文案纪律 ══════════════════════════════════════════════════ */

describe('h 说人话', () => {
  const BANNED = ['preset', 'platformId', 'upscaled', 'coverPlatformSpecs', 'ratio'];

  it('h1 界面渲染出来的这块文字里没有内部词', () => {
    renderStudio();
    selectPlatforms(['qidian', 'fanqie', 'jinjiang']);
    const text = [
      screen.getByTestId('cover-group-platforms').textContent,
      screen.getByTestId('cover-group-export').textContent,
    ].join(' ');
    for (const word of BANNED) {
      expect(text.toLowerCase()).not.toContain(word.toLowerCase());
    }
    expect(text).toContain(COVER_PLATFORM_GROUP_TITLE);
  });

  it('h2 新增文案常量里也没有内部词', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/design-system/copy/plainCopy.ts'), 'utf8');
    const start = src.indexOf('/* ── 25. 目标平台与导出');
    expect(start).toBeGreaterThan(0);
    // 只扫真正给用户看的字面量：注释、常量名（如 COVER_EXPORT_UPSCALED）是给后来者的，不算文案
    const section = src.slice(start);
    const literals = Array.from(section.matchAll(/'([^']*)'/g)).map((m) => m[1]).join(' ');
    expect(literals.length).toBeGreaterThan(50);
    for (const word of BANNED) {
      expect(literals.toLowerCase()).not.toContain(word.toLowerCase());
    }
  });
});
