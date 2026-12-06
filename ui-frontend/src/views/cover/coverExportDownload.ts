/**
 * coverExportDownload —— 下载封面时真正跑一遍体积闸门（T-278）
 *
 * 为什么单独一层：体积只能在**拿到实际文件之后**才知道（生成接口只回图片地址，
 * 不回字节数），所以闸门落在下载这一步。为了能对着桩断言「确实走了重编码路径」，
 * 画布/图片/保存这三个动作全部通过 CoverExportIo 注入，DOM 只是默认实现。
 *
 * 流程：画布 → PNG → dataURL 反推字节 → planExportEncoding
 *      → 超限就按建议质量档转 JPEG 重编码（最多 3 档，每档降 12）
 *      → 仍然超限也只提示，不拦人（用户要的就是能下载下来）
 */
import { estimateFileSize, planExports, type CoverPlatformId } from './coverPlatformSpecs';
import { dataUrlBytes, planExportEncoding, strictestLimitBytes } from './coverExportGate';

export interface CoverExportCanvas {
  ctx: CanvasRenderingContext2D;
  toDataUrl: (mime: 'image/png' | 'image/jpeg', quality?: number) => string;
}

export interface CoverExportIo {
  load: (src: string) => Promise<{ width: number; height: number; element: CanvasImageSource }>;
  createCanvas: (width: number, height: number) => CoverExportCanvas;
  save: (dataUrl: string, fileName: string) => void;
}

export interface CoverExportRequest {
  imageUrl: string;
  /** 文件名主干（不含扩展名），扩展名按实际编码补 */
  fileBaseName: string;
  targets: readonly CoverPlatformId[];
  /** 在画布上叠加书名/作者；尺寸按画布像素算好再进来 */
  paint?: (ctx: CanvasRenderingContext2D, width: number, height: number) => void;
}

export interface CoverExportOutcome {
  readonly bytes: number;
  readonly mime: 'image/png' | 'image/jpeg';
  /** 实际使用的质量档；没重编码为 null */
  readonly quality: number | null;
  readonly fileName: string;
  /** 给用户的一句话（稳妥线提醒 / 已压到某档） */
  readonly notice?: string;
  /** 压到最后一档仍然超过平台上限（只提示，不阻止下载） */
  readonly stillOver: boolean;
}

/** 重编码最多试几档：82 → 70 → 58 还压不下去就不是质量能救的了 */
const MAX_REENCODE_ATTEMPTS = 3;
const QUALITY_STEP = 12;
const MIN_QUALITY = 20;

/**
 * 执行一次导出下载。返回实际用了什么编码、多大、有没有发生压缩。
 * 失败（图片读不出来 / 画布拿不到）直接抛，由界面用中性文案兜。
 */
export async function runCoverExport(
  request: CoverExportRequest,
  io: CoverExportIo,
): Promise<CoverExportOutcome> {
  const limit = strictestLimitBytes(request.targets);
  const image = await io.load(request.imageUrl);
  const { ctx, toDataUrl } = io.createCanvas(image.width, image.height);
  ctx.drawImage(image.element, 0, 0);
  request.paint?.(ctx, image.width, image.height);

  let dataUrl = toDataUrl('image/png');
  let mime: 'image/png' | 'image/jpeg' = 'image/png';
  let quality: number | null = null;
  let bytes = dataUrlBytes(dataUrl);

  const plan = planExportEncoding(bytes, limit);
  let notice = plan.notice;
  let stillOver = false;

  if (plan.action === 'reencode') {
    let attempt = plan.quality == null ? 82 : plan.quality;
    dataUrl = toDataUrl('image/jpeg', attempt);
    mime = 'image/jpeg';
    quality = attempt;
    bytes = dataUrlBytes(dataUrl);

    for (let round = 0; round < MAX_REENCODE_ATTEMPTS - 1; round += 1) {
      if (limit === null) break;
      const verdict = estimateFileSize(bytes, limit);
      if (verdict.ok) break;
      attempt = Math.max(MIN_QUALITY, attempt - QUALITY_STEP);
      dataUrl = toDataUrl('image/jpeg', attempt);
      quality = attempt;
      bytes = dataUrlBytes(dataUrl);
    }

    if (limit !== null) {
      const finalVerdict = estimateFileSize(bytes, limit);
      notice = finalVerdict.hint;
      stillOver = !finalVerdict.ok;
    }
  }

  const fileName = request.fileBaseName + (mime === 'image/jpeg' ? '.jpg' : '.png');
  io.save(dataUrl, fileName);
  return { bytes, mime, quality, fileName, notice, stillOver };
}

export interface MultiPlatformExportItem {
  readonly platform: CoverPlatformId;
  readonly width: number;
  readonly height: number;
  readonly bytes: number;
  readonly maxBytes: number;
  readonly fileName: string;
  readonly stillOver: boolean;
}

const PLATFORM_JPEG_LADDER = [0.9, 0.82, 0.74, 0.65, 0.56, 0.46, 0.36, 0.26] as const;

/**
 * P2-4：按每个平台的尺寸、比例中心裁切与体积上限（5MB / 500KB / 100KB / 40KB）逐一导出。
 */
export async function runMultiPlatformCoverExport(
  request: {
    imageUrl: string;
    fileBaseName: string;
    platforms: readonly CoverPlatformId[];
    paint?: (ctx: CanvasRenderingContext2D, width: number, height: number) => void;
  },
  io: CoverExportIo,
): Promise<MultiPlatformExportItem[]> {
  if (request.platforms.length === 0) return [];
  const image = await io.load(request.imageUrl);
  const plans = planExports({ width: image.width, height: image.height }, request.platforms);
  const results: MultiPlatformExportItem[] = [];

  for (const plan of plans) {
    try {
      const sx = Math.max(0, (image.width - plan.cropWidth) / 2);
      const sy = Math.max(0, (image.height - plan.cropHeight) / 2);
      const { ctx, toDataUrl } = io.createCanvas(plan.width, plan.height);
      ctx.drawImage(
        image.element,
        sx,
        sy,
        plan.cropWidth,
        plan.cropHeight,
        0,
        0,
        plan.width,
        plan.height,
      );
      request.paint?.(ctx, plan.width, plan.height);

      let dataUrl = toDataUrl('image/png');
      let ext = '.png';
      let bytes = dataUrlBytes(dataUrl);
      if (bytes > plan.maxBytes) {
        ext = '.jpg';
        for (const q of PLATFORM_JPEG_LADDER) {
          dataUrl = toDataUrl('image/jpeg', q);
          bytes = dataUrlBytes(dataUrl);
          if (bytes <= plan.maxBytes) break;
        }
      }

      const fileName = `${request.fileBaseName}-${plan.platform}-${plan.width}x${plan.height}${ext}`;
      io.save(dataUrl, fileName);
      results.push({
        platform: plan.platform,
        width: plan.width,
        height: plan.height,
        bytes,
        maxBytes: plan.maxBytes,
        fileName,
        stillOver: bytes > plan.maxBytes,
      });
    } catch (err) {
      console.warn(`[coverExport] 平台 ${plan.platform} 导出失败，已跳过继续其余平台:`, err);
    }
  }

  return results;
}

/** 浏览器里的默认实现（jsdom 下由测试注入桩，不走这里） */
export const browserCoverExportIo: CoverExportIo = {
  load(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.crossOrigin = 'anonymous';
      img.onload = () => resolve({ width: img.naturalWidth, height: img.naturalHeight, element: img });
      img.onerror = () => reject(new Error('读取封面图片失败'));
      img.src = src;
    });
  },
  createCanvas(width, height) {
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('当前环境无法绘制封面');
    return { ctx, toDataUrl: (mime, quality) => canvas.toDataURL(mime, quality) };
  },
  save(dataUrl, fileName) {
    const link = document.createElement('a');
    link.download = fileName;
    link.href = dataUrl;
    link.click();
  },
};
