/**
 * coverCanvasOptions —— 封面「比例 / 分辨率」预设与出图尺寸的唯一真源（T-278）
 *
 * T-270 只交了纯函数，界面这边的两个硬障碍一直没修：
 *  1. RATIO_OPTIONS 没有 2:3，而番茄首选就是 1400×2100（2:3）——用户按平台选完了，
 *     画布比例却没有对应档位；
 *  2. RESOLUTION_PRESETS 的 3:4 上限只到 1536×2048，够不到 1400×2100 这个口径。
 *
 * 现在把两张表搬到本文件（组件只 import，不再各自维护一份），并补上 2:3 / 5:7：
 *  - 2:3 = 番茄首选 1400×2100，排第一；
 *  - 5:7 = 晋江 200×280，排第一；
 *  - 3:4 保持原样（起点 / 纵横 / 飞卢）。3:4 不需要 1400×2100 那种「高 2100」的档，
 *    因为 2:3 才是番茄的口径，硬塞进 3:4 会得到一个比例不对的尺寸。
 *
 * 这些都是**纯数据 + 纯函数**：没有 IO，不改入参，测试可在 node 环境直接跑。
 */
import type { CoverRatio } from '../../api/cover';
import { getPlatform, pickCanvasSize, type CoverPlatformId } from './coverPlatformSpecs';

export interface RatioOption {
  readonly label: string;
  readonly value: CoverRatio;
}

export interface ResolutionPreset {
  readonly label: string;
  readonly width: number;
  readonly height: number;
}

/**
 * 可选比例。默认仍是 3:4（主流平台的主构图），但 2:3（番茄）与 5:7（晋江）必须在内，
 * 否则「按平台选画布」这件事在界面上无档可选。
 */
export const RATIO_OPTIONS: readonly RatioOption[] = [
  { label: '1:1', value: '1:1' },
  { label: '3:4', value: '3:4' },
  { label: '2:3', value: '2:3' },
  { label: '5:7', value: '5:7' },
  { label: '4:3', value: '4:3' },
  { label: '9:16', value: '9:16' },
  { label: '16:9', value: '16:9' },
];

/**
 * 各比例的出图尺寸。第一项是该比例的默认值（切换比例时自动落到第一项）。
 * 数字上限说明：本地/云端生图模型对超长边敏感，2:3 的 1400×2100 已经是
 * 「够番茄、又不至于让模型悄悄降级」的上限，再大就只是白烧显存。
 */
export const RESOLUTION_PRESETS: Readonly<Record<CoverRatio, readonly ResolutionPreset[]>> = {
  '1:1': [
    { label: '512 × 512', width: 512, height: 512 },
    { label: '768 × 768', width: 768, height: 768 },
    { label: '1024 × 1024', width: 1024, height: 1024 },
  ],
  '3:4': [
    { label: '768 × 1024', width: 768, height: 1024 },
    { label: '1080 × 1440', width: 1080, height: 1440 },
    { label: '1024 × 1365', width: 1024, height: 1365 },
    { label: '1536 × 2048', width: 1536, height: 2048 },
  ],
  '2:3': [
    { label: '1400 × 2100', width: 1400, height: 2100 },
    { label: '1000 × 1500', width: 1000, height: 1500 },
    { label: '800 × 1200', width: 800, height: 1200 },
    { label: '600 × 900', width: 600, height: 900 },
  ],
  '5:7': [
    { label: '700 × 980', width: 700, height: 980 },
    { label: '1000 × 1400', width: 1000, height: 1400 },
    { label: '500 × 700', width: 500, height: 700 },
  ],
  '4:3': [
    { label: '1024 × 768', width: 1024, height: 768 },
    { label: '1365 × 1024', width: 1365, height: 1024 },
    { label: '2048 × 1536', width: 2048, height: 1536 },
  ],
  '9:16': [
    { label: '720 × 1280', width: 720, height: 1280 },
    { label: '1080 × 1920', width: 1080, height: 1920 },
  ],
  '16:9': [
    { label: '1280 × 720', width: 1280, height: 720 },
    { label: '1920 × 1080', width: 1920, height: 1080 },
  ],
};

/** 「1400 × 2100」这种成对写法（界面里带空格，读起来不挤） */
export function formatSize(width: number, height: number): string {
  return `${Math.round(width)} × ${Math.round(height)}`;
}

/** '2:3' → 2/3；非法写法返回 NaN（由调用方兜底） */
export function ratioValue(label: string): number {
  const [w, h] = String(label).split(':').map((part) => Number(part));
  if (!Number.isFinite(w) || !Number.isFinite(h) || h === 0) return NaN;
  return w / h;
}

/**
 * 由画布像素反推最接近的比例档。
 *
 * 为什么按最近匹配而不是精确相等：画布来自平台首选尺寸，17K 的 188×270 是
 * 0.696 这种非整数比例，七档里没有精确值。ratio 这一项在请求里**不参与几何计算**
 * （真正决定出图的是 width/height），只作为记录与界面标签，最近匹配即可。
 */
export function ratioFromSize(width: number, height: number): CoverRatio {
  if (!(width > 0) || !(height > 0)) return '3:4';
  const target = width / height;
  let best = RATIO_OPTIONS[1];
  let bestDiff = Infinity;
  for (const option of RATIO_OPTIONS) {
    const diff = Math.abs(target - ratioValue(option.label));
    if (Number.isFinite(diff) && diff < bestDiff - 1e-12) {
      bestDiff = diff;
      best = option;
    }
  }
  return best.value;
}

export interface GenerationSize {
  readonly width: number;
  readonly height: number;
  /** true = 尺寸来自目标平台画布（比例/分辨率已跟随，用户没得选） */
  readonly fromCanvas: boolean;
}

/**
 * 这次出图实际要多大。
 *
 * 选了目标平台 ⇒ 一律用 pickCanvasSize 的画布（这就是用户工作流的第一步：
 * 以最高需求尺寸为画布），**不读** 手动的比例/分辨率状态，避免两个真源打架；
 * 没选平台 ⇒ 按手动比例 + 分辨率下拉取值，取不到就落该比例第一档。
 */
export function resolveGenerationSize(
  targets: readonly CoverPlatformId[],
  ratio: CoverRatio,
  resolutionLabel: string,
): GenerationSize {
  if (targets.length > 0) {
    const canvas = pickCanvasSize(targets);
    return { width: canvas.width, height: canvas.height, fromCanvas: true };
  }
  const presets = RESOLUTION_PRESETS[ratio] || RESOLUTION_PRESETS['3:4'];
  const hit = presets.find((preset) => preset.label === resolutionLabel) || presets[0];
  return { width: hit.width, height: hit.height, fromCanvas: false };
}

/** 平台 chip 的展示顺序与名字（顺序即界面顺序：起点 → 番茄 → 七猫 → 晋江 → 17K → 纵横 → 飞卢） */
export const PLATFORM_CHIP_ORDER: readonly CoverPlatformId[] = [
  'qidian',
  'fanqie',
  'qimao',
  'jinjiang',
  '17k',
  'zongheng',
  'feilu',
];

/** 平台名（界面 chip 与导出行共用） */
export function platformName(id: CoverPlatformId): string {
  return getPlatform(id).name;
}
