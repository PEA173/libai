/**
 * coverPlatformSpecs —— 各平台封面尺寸 / 比例 / 体积上限的数据表 + 纯函数（T-270）
 *
 * 施工范围：**只到纯函数层，不接界面**。CoverStudio.tsx 正在被 T-265/T-267 改，
 * 所以这里不 import 任何组件、不碰任何 DOM API，全部是「给我数据、还我数据」的函数，
 * 单测可以在 node 环境直接跑（见 __tests__/t270.coverPlatformSpecs.test.ts）。
 *
 * 用户给的工作流（本模块把这四步落成函数）：
 *  1. 以目标平台里**要求最高**的尺寸当画布（目标含番茄 ⇒ 从其首选 600×800 起）→ pickCanvasSize
 *  2. 主流平台锁 **3:4 构图**（晋江 5:7 是唯一例外），保证裁切后人物与书名都在
 *     → 每个平台的 aspect，以及 planExports 里「裁哪条边、裁多少 px」
 *  3. 为缩略图设计：书名字号缩到 200×280 缩略图上还剩多少 px → checkCoverReadability
 *  4. 避坑：禁二维码 / 水印 / 真人露脸；72dpi 足够；稳妥文件 ≤2MB
 *     → FORBIDDEN_ELEMENTS / DPI_HINT / estimateFileSize 里的 SOFT_SAFE_BYTES
 *
 * 纯函数纪律：无 IO、无随机、无当前时间、不改入参、不读全局状态。
 * 唯一「异常」是显式参数非法时抛错（未知平台 id、非正尺寸）——这样做比默默给个错数更安全。
 */

/** 七个平台的 id（顺序即界面建议展示顺序：起点 → 番茄 → 七猫 → 晋江 → 17K → 纵横 → 飞卢） */
export type CoverPlatformId = 'qidian' | 'fanqie' | 'qimao' | 'jinjiang' | '17k' | 'zongheng' | 'feilu';

/** 像素尺寸。同一平台可以有多个可接受尺寸，sizes[0] 永远是这次导出要用的那个 */
export interface CoverSize {
  readonly width: number;
  readonly height: number;
}

/** 构图比例。ratio = width / height，label 是给人看的写法（3:4 / 2:3 / 5:7 …） */
export interface CoverAspect {
  readonly label: string;
  readonly ratio: number;
}

export interface CoverPlatformSpec {
  readonly id: CoverPlatformId;
  readonly name: string;
  /** 界面短名（预设筛选 / chip 共用，不再各维护一份） */
  readonly shortName: string;
  /** 风格预设分组的展示序（与导出序不同，数据只存这一处） */
  readonly presetOrder: number;
  /** 可接受尺寸，**首选在前**（导出用 sizes[0]） */
  readonly sizes: readonly CoverSize[];
  readonly aspect: CoverAspect;
  /** 单文件体积上限（字节）；数值口径零改动，见优化方案 §9 */
  readonly maxBytes: number;
  /** 上限是严格小于（<40KB / <100KB）而非 ≤：只影响文案与判定边界，不改数值 */
  readonly maxBytesStrict?: boolean;
  readonly notes: string;
}

const KB = 1024;
const MB = 1024 * 1024;

/** 3:4 是主流平台的主构图比例（起点 / 番茄 / 七猫 / 纵横落在 3:4；晋江 / 飞卢落在 5:7） */
const A34: CoverAspect = { label: '3:4', ratio: 3 / 4 };
const A57: CoverAspect = { label: '5:7', ratio: 5 / 7 };

/**
 * 平台数据表。所有数字来自用户给的规格，不作二次加工：
 *  - 尺寸数组里**首选排第一**，其余是可接受尺寸（老尺寸 / 后台旧尺寸 / 特殊功能要求）；
 *  - maxBytes 是平台的硬上限，换算是 1KB=1024B、1MB=1024KB；
 *  - notes 写清「为什么有多个尺寸」，避免后来者把旧尺寸当首选。
 */
export const COVER_PLATFORMS: readonly CoverPlatformSpec[] = [
  {
    id: 'qidian',
    name: '起点中文网',
    shortName: '起点',
    presetOrder: 2,
    sizes: [{ width: 600, height: 800 }, { width: 120, height: 150 }],
    aspect: A34,
    maxBytes: 5 * MB,
    notes: '600×800（3:4）是现行尺寸；120×150 是后台早期旧尺寸，不要再当首选。',
  },
  {
    id: 'fanqie',
    name: '番茄小说',
    shortName: '番茄',
    presetOrder: 0,
    sizes: [
      { width: 600, height: 800 },
      { width: 1400, height: 2100 },
      { width: 1920, height: 1080 },
      { width: 180, height: 240 },
    ],
    aspect: A34,
    maxBytes: 5 * MB,
    notes:
      '首选 600×800（3:4，与榜单展示与后端预设一致），≤5MB、72dpi；也接受 1400×2100(2:3)、1920×1080(16:9)、180×240。',
  },
  {
    id: 'qimao',
    name: '七猫中文网',
    shortName: '七猫',
    presetOrder: 1,
    sizes: [{ width: 600, height: 800 }],
    aspect: A34,
    maxBytes: 5 * MB,
    notes: '600×800（3:4），≤5MB；主流 3:4 构图，与起点一致。',
  },
  {
    id: 'jinjiang',
    name: '晋江文学城',
    shortName: '晋江',
    presetOrder: 4,
    sizes: [
      { width: 200, height: 280 },
      { width: 500, height: 700 },
      { width: 280, height: 200 },
    ],
    aspect: A57,
    maxBytes: 500 * KB,
    notes:
      '200×280（5:7），≤500KB —— 七个平台里体积偏紧。另有 500×700 与 280×200（横版）两种说法，横版不适合主封面。',
  },
  {
    id: '17k',
    name: '17K小说网',
    shortName: '17K',
    presetOrder: 5,
    sizes: [{ width: 188, height: 270 }],
    aspect: { label: '188:270', ratio: 188 / 270 },
    maxBytes: 40 * KB,
    maxBytesStrict: true,
    notes: '188×270，<40KB。尺寸和非整数比例都偏「窄高」，从 3:4 画布过来要裁上下。',
  },
  {
    id: 'zongheng',
    name: '纵横中文网',
    shortName: '纵横',
    presetOrder: 6,
    sizes: [{ width: 210, height: 280 }],
    aspect: A34,
    maxBytes: 100 * KB,
    maxBytesStrict: true,
    notes: '210×280（3:4），<100KB。比例与起点一致，只是小一号。',
  },
  {
    id: 'feilu',
    name: '飞卢小说',
    shortName: '飞卢',
    presetOrder: 3,
    sizes: [{ width: 500, height: 700 }, { width: 167, height: 235 }],
    aspect: A57,
    maxBytes: 100 * KB,
    maxBytesStrict: true,
    notes: '500×700（5:7，实测原图约 498×705、缩略图 167×235），<100KB；导出不自带水印，标题与重要元素需避开左上角平台 Logo 区。',
  },
];

/**
 * 平台注册表（唯一真源）：导出规格、目标平台 chip、风格预设分组三处界面
 * 全部从这里派生，不再各维护一份顺序/短名表。盐言/自定义只有风格预设、
 * 不参与 7 平台导出，标 exportable=false 明示口径，不再靠「那边有这边没有」猜。
 */
export interface CoverPresetPlatformGroup {
  readonly id: string;
  readonly name: string;
  readonly shortName: string;
  readonly exportable: boolean;
}

export const COVER_PRESET_PLATFORM_GROUPS: readonly CoverPresetPlatformGroup[] = [
  ...[...COVER_PLATFORMS]
    .sort((a, b) => a.presetOrder - b.presetOrder)
    .map((p) => ({ id: p.id as string, name: p.name, shortName: p.shortName, exportable: true })),
  { id: 'yanyan', name: '盐言故事', shortName: '盐言', exportable: false },
  { id: 'custom', name: '自定义', shortName: '自定义', exportable: false },
];

export const COVER_PRESET_PLATFORM_ORDER: readonly string[] =
  COVER_PRESET_PLATFORM_GROUPS.map((g) => g.id);

export function coverPresetPlatformShortName(id: string): string {
  return COVER_PRESET_PLATFORM_GROUPS.find((g) => g.id === id)?.shortName ?? id;
}

/** 按 id 取平台；id 不认识就抛错（宁可直接炸，也不要静默用错尺寸去导图） */
export function getPlatform(id: CoverPlatformId): CoverPlatformSpec {
  const hit = COVER_PLATFORMS.find((p) => p.id === id);
  if (!hit) throw new Error(`未知的封面平台：${String(id)}`);
  return hit;
}

/** 导出时用的首选尺寸（sizes[0]）；数据表约定首选在前，这里就是那个约定 */
export function preferredSize(id: CoverPlatformId): CoverSize {
  return getPlatform(id).sizes[0];
}

function assertPositiveSize(size: CoverSize, who: string): void {
  const ok =
    Number.isFinite(size?.width) &&
    Number.isFinite(size?.height) &&
    size.width > 0 &&
    size.height > 0;
  if (!ok) throw new Error(`${who} 需要正的像素尺寸，收到 ${size?.width}×${size?.height}`);
}

function resolveTargets(targets: readonly CoverPlatformId[], who: string): CoverPlatformSpec[] {
  if (!Array.isArray(targets) || targets.length === 0) {
    throw new Error(`${who} 至少需要 1 个目标平台`);
  }
  const seen = new Set<CoverPlatformId>();
  const out: CoverPlatformSpec[] = [];
  for (const id of targets) {
    if (seen.has(id)) continue;
    seen.add(id);
    out.push(getPlatform(id));
  }
  return out;
}

const px = (n: number) => `${Math.round(n)}px`;
/** 「1400×1960」这种成对写法，单位在句尾说一次就够，读起来更像人话 */
const pair = (w: number, h: number) => `${Math.round(w)}×${Math.round(h)}`;

/** 字节数转人话（界面 / 提示共用；T-278 起导出面板也用它） */
export function humanBytes(bytes: number): string {
  if (bytes >= MB) return `${(bytes / MB).toFixed(1)}MB`;
  if (bytes >= KB) return `${Math.round(bytes / KB)}KB`;
  return `${bytes}B`;
}

/** 体积上限文案：严格小于的平台写 <40KB / <100KB，其余写 ≤（批4-16 口径修正） */
export function maxBytesLabel(spec: CoverPlatformSpec): string {
  return `${spec.maxBytesStrict ? '<' : '≤'}${humanBytes(spec.maxBytes)}`;
}

/** 字节数是否满足某平台上限（严格小于的平台等于上限也算超） */
export function withinMaxBytes(spec: CoverPlatformSpec, bytes: number): boolean {
  return spec.maxBytesStrict ? bytes < spec.maxBytes : bytes <= spec.maxBytes;
}

/* ------------------------------------------------------------------ *
 * 1) 画布选多大 —— 取目标平台里要求最高的那个尺寸
 * ------------------------------------------------------------------ */

export interface CanvasChoice {
  readonly width: number;
  readonly height: number;
  /** 为什么是这张画布（人话，可直接贴界面） */
  readonly reason: string;
  /** 谁把画布顶上来的 */
  readonly platform: CoverPlatformId;
}

/**
 * 画布 = 目标平台首选尺寸里**像素面积最大**的那张。
 *
 * 为什么按面积而不是按比例：各平台首选尺寸里 600×800 面积最大，一张 3:4 大图
 * 往下缩到 500×700 / 200×280 / 188×270 都不会出现放大糊边。反过来先按小尺寸画，
 * 再往上放就是假的清晰度。面积相同则取更宽的那张，再相同取数据表里靠前的，保证纯函数可复现。
 */
export function pickCanvasSize(targets: readonly CoverPlatformId[]): CanvasChoice {
  const specs = resolveTargets(targets, 'pickCanvasSize');
  const ranked = specs
    .map((spec, index) => ({ spec, index, size: spec.sizes[0] }))
    .sort((a, b) => {
      const areaDiff = b.size.width * b.size.height - a.size.width * a.size.height;
      if (areaDiff !== 0) return areaDiff;
      if (b.size.width !== a.size.width) return b.size.width - a.size.width;
      return a.index - b.index;
    });

  const driver = ranked[0];
  const others = specs.filter((spec) => spec.id !== driver.spec.id);
  const size = driver.size;

  const reason =
    others.length === 0
      ? `目标平台只有${driver.spec.name}，画布直接用它的首选尺寸 ${size.width}×${size.height}（${driver.spec.aspect.label}）。`
      : `目标平台共 ${specs.length} 个，${driver.spec.name}的要求最高（${size.width}×${size.height}，${driver.spec.aspect.label}），画布按它起步；` +
        `${others.map((o) => `${o.name} ${o.sizes[0].width}×${o.sizes[0].height}`).join('、')} 都从这张画布往下裁切缩放，不会放大糊边。`;

  return { width: size.width, height: size.height, reason, platform: driver.spec.id };
}

/* ------------------------------------------------------------------ *
 * 2) 每个平台怎么导 —— 裁哪条边、缩小多少
 * ------------------------------------------------------------------ */

export interface ExportPlan {
  readonly platform: CoverPlatformId;
  readonly width: number;
  readonly height: number;
  readonly maxBytes: number;
  /** 从画布上取哪一块：比例一致就说「无需裁切」，不一致就写明裁哪条边、裁多少 px */
  readonly cropFrom: string;
  /** 取用的构图区（画布像素，裁切之后、缩小之前） */
  readonly cropWidth: number;
  readonly cropHeight: number;
  /** 缩小倍数 = 目标宽 / 构图区宽（<1 是缩小，>1 说明画布选小了） */
  readonly scaleFactor: number;
  readonly upscaled: boolean;
}

/** 比例差在 0.5% 以内就算一致（像素取整会带来微小误差，比如 1400×2100 与 2:3） */
const RATIO_TOLERANCE = 0.005;

/**
 * 从画布里取一块**目标比例的、面积最大**的构图区（cover 语义，不是 letterbox）：
 * 画布比目标宽 ⇒ 裁左右两边；画布比目标高 ⇒ 裁上下两边。
 * 返回的裁剪说明直接带像素数，界面照着这条边让用户留白就行。
 */
function describeCropFrom(
  canvas: CoverSize,
  target: CoverPlatformSpec,
  cropWidth: number,
  cropHeight: number,
): string {
  const canvasRatio = canvas.width / canvas.height;
  const targetRatio = target.aspect.ratio;
  const relDiff = Math.abs(canvasRatio - targetRatio) / targetRatio;

  if (relDiff <= RATIO_TOLERANCE) {
    return `无需裁切：画布与目标的 ${target.aspect.label} 一致，直接用满 ${canvas.width}×${canvas.height}。`;
  }
  if (canvasRatio > targetRatio) {
    const each = (canvas.width - cropWidth) / 2;
    return `画布偏宽：左右各裁 ${px(each)}（构图区 ${pair(cropWidth, cropHeight)}，命中 ${target.aspect.label}）；人物和书名别贴左右边。`;
  }
  const each = (canvas.height - cropHeight) / 2;
  return `画布偏高：上下各裁 ${px(each)}（构图区 ${pair(cropWidth, cropHeight)}，命中 ${target.aspect.label}）；书名和人物头部别贴上下边。`;
}

/**
 * 给每个目标平台出一份导出方案：尺寸 / 体积上限 / 裁切说明 / 缩放倍数。
 * 画布按 pickCanvasSize 的结果传进来，尺寸比画布大的目标会被标成 upscaled=true（画布选小了）。
 */
export function planExports(canvas: CoverSize, targets: readonly CoverPlatformId[]): ExportPlan[] {
  assertPositiveSize(canvas, 'planExports 的画布');
  const specs = resolveTargets(targets, 'planExports');
  const canvasRatio = canvas.width / canvas.height;

  return specs.map((spec) => {
    const target = spec.sizes[0];
    const targetRatio = spec.aspect.ratio;

    let cropWidth = canvas.width;
    let cropHeight = canvas.height;
    if (Math.abs(canvasRatio - targetRatio) / targetRatio > RATIO_TOLERANCE) {
      if (canvasRatio > targetRatio) cropWidth = canvas.height * targetRatio;
      else cropHeight = canvas.width / targetRatio;
    }

    const scaleFactor = target.width / cropWidth;
    const upscaled = scaleFactor > 1;

    return {
      platform: spec.id,
      width: target.width,
      height: target.height,
      maxBytes: spec.maxBytes,
      cropFrom: describeCropFrom(canvas, spec, cropWidth, cropHeight),
      cropWidth,
      cropHeight,
      scaleFactor,
      upscaled,
    };
  });
}

/* ------------------------------------------------------------------ *
 * 3) 缩略图可读性 —— 书名在 200×280 上还剩多少 px
 * ------------------------------------------------------------------ */

/** 缩略图参照尺寸：200×280 = 晋江首选，也是列表页最小的一张（按最小那张设计，其余只会更宽松） */
export const THUMB_WIDTH = 200;
export const THUMB_HEIGHT = 280;

/**
 * 阈值：书名字号在 200×280 缩略图上**至少要 14px**。
 *
 * 怎么定的：200px 宽的封面在列表里大约显示 90–200px，中文单字在 12px 以下笔画会粘连
 * （横竖笔画都压到 1px 内），14px 是「一眼能读出门道」的下限，约等于缩略图宽度的 7%；
 * 再往下（12–13px）只有非常粗的黑体才勉强可辨，不敢作为通用要求。
 * 换算成画布口径：1400 宽画布上的书名 ≈ ≥98px，600 宽画布上 ≈ ≥42px。
 */
export const TITLE_MIN_PX_ON_THUMB = 14;

/** 缩略图里书名两侧的留白（px），算折行时扣掉 */
const THUMB_SIDE_PADDING = 8;

export interface ReadabilityInput {
  /** 书名字号（画布像素） */
  readonly titleFontPx: number;
  /** 画布宽度（px）——缩略图按 200/画布宽 等比缩 */
  readonly canvasWidth: number;
  /** 书名几个字（中文按 1 个字宽 = 1 个字号估） */
  readonly titleLength: number;
}

export interface ReadabilityReport {
  readonly ok: boolean;
  /** 书名在 200×280 缩略图上的字号（px，未取整） */
  readonly thumbFontPx: number;
  /** 书名单行占宽（缩略图 px，已按缩略图宽度截断） */
  readonly thumbTitleWidthPx: number;
  /** 缩略图上书名要折成几行才排得下 */
  readonly lines: number;
  /** 画布上书名至少该用多大字号才能过线 */
  readonly minCanvasFontPx: number;
  /** 不达标 / 需要提醒时的建议；达标且不啰嗦时为 undefined */
  readonly hint?: string;
}

/**
 * 把画布字号换算到 200×280 缩略图，看书名还剩多少 px。
 * 判定规则（可量化，单测逐条锁住）：
 *  - ok 只看字号：缩略图字号 ≥ TITLE_MIN_PX_ON_THUMB 即 ok；
 *  - 折行 ≥3 行时仍然 ok，但给 hint（缩略图上只剩两三行字，纯文字封面会糊成一团）。
 */
export function checkCoverReadability(input: ReadabilityInput): ReadabilityReport {
  const canvasWidth = input?.canvasWidth;
  if (!Number.isFinite(canvasWidth) || canvasWidth <= 0) {
    throw new Error(`checkCoverReadability 需要正的画布宽度，收到 ${String(canvasWidth)}`);
  }
  const titleFontPx = Number.isFinite(input.titleFontPx) ? Math.max(0, input.titleFontPx) : 0;
  const titleLength = Number.isFinite(input.titleLength) ? Math.max(0, input.titleLength) : 0;

  const scale = THUMB_WIDTH / canvasWidth;
  const thumbFontPx = titleFontPx * scale;
  const usableWidth = THUMB_WIDTH - THUMB_SIDE_PADDING * 2;
  const rawTitleWidth = titleLength * thumbFontPx;
  const thumbTitleWidthPx = Math.min(rawTitleWidth, THUMB_WIDTH);
  const lines = thumbFontPx > 0 ? Math.max(1, Math.ceil(rawTitleWidth / usableWidth)) : 0;

  const minCanvasFontPx = (TITLE_MIN_PX_ON_THUMB * canvasWidth) / THUMB_WIDTH;
  const passes = thumbFontPx >= TITLE_MIN_PX_ON_THUMB - 1e-9;

  if (!passes) {
    return {
      ok: false,
      thumbFontPx,
      thumbTitleWidthPx,
      lines,
      minCanvasFontPx,
      hint:
        `书名太大意了：画布 ${Math.round(canvasWidth)}px 宽、字号 ${Math.round(titleFontPx)}px，` +
        `缩到 ${THUMB_WIDTH}×${THUMB_HEIGHT} 缩略图只剩 ${thumbFontPx.toFixed(1)}px（阈值 ${TITLE_MIN_PX_ON_THUMB}px）。` +
        `把书名字号提到画布 ${Math.ceil(minCanvasFontPx)}px 以上，或缩短书名。`,
    };
  }

  if (lines >= 3) {
    return {
      ok: true,
      thumbFontPx,
      thumbTitleWidthPx,
      lines,
      minCanvasFontPx,
      hint:
        `字号过关（缩略图 ${thumbFontPx.toFixed(1)}px），但书名 ${Math.round(titleLength)} 个字要折 ${lines} 行，` +
        `缩略图上会被压成一条窄带；建议缩短书名或把字再放大一号。`,
    };
  }

  return { ok: true, thumbFontPx, thumbTitleWidthPx, lines, minCanvasFontPx };
}

/* ------------------------------------------------------------------ *
 * 4) 体积估判 —— 是否超限 + 超限时降到哪个质量档
 * ------------------------------------------------------------------ */

/**
 * 稳妥体积：2MB。平台上限是硬线（番茄 5MB），但 2MB 以内上传/审核都更稳，
 * 用户要求里本来就写了「稳妥文件 ≤2MB」，所以这一条独立于平台上限一起报。
 */
export const SOFT_SAFE_BYTES = 2 * MB;

export interface FileSizeVerdict {
  readonly ok: boolean;
  readonly bytes: number;
  readonly maxBytes: number;
  /** 已经超过稳妥线（2MB）但可能还没超过平台上限 */
  readonly overSoftLimit: boolean;
  /** 超限时建议的 JPEG 质量档（1–100）；不超限为 null */
  readonly suggestedQuality: number | null;
  readonly hint?: string;
}

/** 质量档按超限倍数分三档：轻度超 1.5 倍内 → 82；中度 2.5 倍内 → 72；再重 → 60 */
function suggestQuality(bytes: number, maxBytes: number): number {
  const over = bytes / maxBytes;
  if (over <= 1.5) return 82;
  if (over <= 2.5) return 72;
  return 60;
}

/**
 * 判断一张待导出文件的体积够不够用。
 * target 传平台 id（用它的硬上限）或直接传上限字节数（服务端下发的临时上限也能用）。
 */
export function estimateFileSize(
  bytes: number,
  target: CoverPlatformId | number,
): FileSizeVerdict {
  if (!Number.isFinite(bytes) || bytes < 0) {
    throw new Error(`estimateFileSize 需要非负字节数，收到 ${String(bytes)}`);
  }
  const maxBytes = typeof target === 'number' ? target : getPlatform(target).maxBytes;
  if (!Number.isFinite(maxBytes) || maxBytes <= 0) {
    throw new Error(`estimateFileSize 需要正的体积上限，收到 ${String(maxBytes)}`);
  }

  const overSoftLimit = bytes > SOFT_SAFE_BYTES;

  if (bytes > maxBytes) {
    const quality = suggestQuality(bytes, maxBytes);
    return {
      ok: false,
      bytes,
      maxBytes,
      overSoftLimit,
      suggestedQuality: quality,
      hint:
        `${humanBytes(bytes)} 超过上限 ${humanBytes(maxBytes)}（多出 ${humanBytes(bytes - maxBytes)}）。` +
        `把导出质量降到 ${quality} 大致能压回 ${(bytes / maxBytes).toFixed(1)} 倍以内；还超就继续降到 ${quality - 12}。`,
    };
  }

  if (overSoftLimit) {
    return {
      ok: true,
      bytes,
      maxBytes,
      overSoftLimit,
      suggestedQuality: null,
      hint: `没超平台上限 ${humanBytes(maxBytes)}，但超过稳妥线 ${humanBytes(SOFT_SAFE_BYTES)}；能压到 2MB 以内上传更稳。`,
    };
  }

  return { ok: true, bytes, maxBytes, overSoftLimit, suggestedQuality: null };
}

/* ------------------------------------------------------------------ *
 * 5) 避坑清单（纯数据）
 * ------------------------------------------------------------------ */

export interface ForbiddenElement {
  readonly id: 'qrcode' | 'watermark' | 'realPersonPhoto';
  readonly label: string;
  readonly reason: string;
}

/** 封面上不要出现的东西：平台审核直接驳回 / 有法律风险的几类 */
export const FORBIDDEN_ELEMENTS: readonly ForbiddenElement[] = [
  {
    id: 'qrcode',
    label: '二维码',
    reason: '会被判成站外导流，封面直接驳回。',
  },
  {
    id: 'watermark',
    label: '水印',
    reason: '含第三方水印（包括制图工具的水印）会被判重复图或侵权。',
  },
  {
    id: 'realPersonPhoto',
    label: '真人露脸照片',
    reason: '有肖像权风险，也过不了平台的真人素材校验。',
  },
];

/** 关于 dpi 的一句话说清：屏幕上按像素看，72dpi 就够 */
export const DPI_HINT =
  '屏幕显示 72dpi 足够：封面在平台上是按像素显示的，清晰度由导出像素尺寸决定（如番茄首选 600×800），dpi 只是文件里的元数据；番茄要求 72dpi，导出时按 72dpi 写即可。';
