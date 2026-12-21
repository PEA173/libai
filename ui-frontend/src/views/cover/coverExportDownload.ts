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
import { estimateFileSize, getPlatform, planExports, withinMaxBytes, type CoverPlatformId } from './coverPlatformSpecs';
import { dataUrlBytes, planExportEncoding, strictestLimit } from './coverExportGate';

export interface CoverExportCanvas {
  ctx: CanvasRenderingContext2D;
  toDataUrl: (mime: 'image/png' | 'image/jpeg', quality?: number) => string;
}

export interface CoverExportIo {
  load: (src: string) => Promise<{ width: number; height: number; element: CanvasImageSource }>;
  createCanvas: (width: number, height: number) => CoverExportCanvas;
  save: (dataUrl: string, fileName: string) => void;
  /** 保存二进制文件（zip 打包用）；不提供时多平台导出回退逐个 save */
  saveBytes?: (bytes: Uint8Array, fileName: string, mime: string) => void;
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
  const limitSpec = strictestLimit(request.targets);
  const limit = limitSpec?.bytes ?? null;
  const image = await io.load(request.imageUrl);
  const { ctx, toDataUrl } = io.createCanvas(image.width, image.height);
  ctx.drawImage(image.element, 0, 0);
  request.paint?.(ctx, image.width, image.height);

  let dataUrl = toDataUrl('image/png');
  let mime: 'image/png' | 'image/jpeg' = 'image/png';
  let quality: number | null = null;
  let bytes = dataUrlBytes(dataUrl);

  let plan = planExportEncoding(bytes, limit);
  // 严格小于的平台（17K/纵横/飞卢）：恰好等于上限也算超，必须重编码
  if (plan.action === 'keep' && limitSpec?.strict && limit !== null && bytes >= limit) {
    plan = { ...plan, action: 'reencode', quality: 82 };
  }
  let notice = plan.notice;
  let stillOver = false;

  if (plan.action === 'reencode') {
    let attempt = plan.quality == null ? 82 : plan.quality;
    // canvas.toDataURL 的 quality 是 0~1；传 82 会被当成最高质量，压缩等于没压
    dataUrl = toDataUrl('image/jpeg', attempt / 100);
    mime = 'image/jpeg';
    quality = attempt;
    bytes = dataUrlBytes(dataUrl);

    for (let round = 0; round < MAX_REENCODE_ATTEMPTS - 1; round += 1) {
      if (limit === null) break;
      const verdict = estimateFileSize(bytes, limit);
      if (verdict.ok) break;
      attempt = Math.max(MIN_QUALITY, attempt - QUALITY_STEP);
      dataUrl = toDataUrl('image/jpeg', attempt / 100);
      quality = attempt;
      bytes = dataUrlBytes(dataUrl);
    }

    if (limit !== null) {
      const finalVerdict = estimateFileSize(bytes, limit);
      notice = finalVerdict.hint;
      stillOver = !finalVerdict.ok || Boolean(limitSpec?.strict && bytes >= limit);
      if (stillOver && !notice) notice = '压到最后一档仍未低于平台体积上限（严格小于），建议精简画面细节后重试';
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

export interface MultiPlatformExportFailure {
  readonly platform: CoverPlatformId;
  readonly message: string;
}

export interface MultiPlatformExportResult {
  readonly items: MultiPlatformExportItem[];
  /** 失败的平台如实回报，不再吞掉（批4-16） */
  readonly failures: MultiPlatformExportFailure[];
  /** 打包下载的文件名；逐个下载时为 null */
  readonly zipFileName: string | null;
}

interface CollectedEntry {
  item: MultiPlatformExportItem;
  dataUrl: string;
}

async function collectMultiPlatformEntries(
  request: {
    imageUrl: string;
    fileBaseName: string;
    platforms: readonly CoverPlatformId[];
    paint?: (ctx: CanvasRenderingContext2D, width: number, height: number) => void;
  },
  io: CoverExportIo,
): Promise<{ entries: CollectedEntry[]; failures: MultiPlatformExportFailure[] }> {
  const entries: CollectedEntry[] = [];
  const failures: MultiPlatformExportFailure[] = [];
  if (request.platforms.length === 0) return { entries, failures };
  const image = await io.load(request.imageUrl);
  const plans = planExports({ width: image.width, height: image.height }, request.platforms);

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

      const spec = getPlatform(plan.platform);
      let dataUrl = toDataUrl('image/png');
      let ext = '.png';
      let bytes = dataUrlBytes(dataUrl);
      if (!withinMaxBytes(spec, bytes)) {
        ext = '.jpg';
        for (const q of PLATFORM_JPEG_LADDER) {
          dataUrl = toDataUrl('image/jpeg', q);
          bytes = dataUrlBytes(dataUrl);
          if (withinMaxBytes(spec, bytes)) break;
        }
      }

      const fileName = `${request.fileBaseName}-${plan.platform}-${plan.width}x${plan.height}${ext}`;
      entries.push({
        dataUrl,
        item: {
          platform: plan.platform,
          width: plan.width,
          height: plan.height,
          bytes,
          maxBytes: plan.maxBytes,
          fileName,
          stillOver: !withinMaxBytes(spec, bytes),
        },
      });
    } catch (err) {
      console.warn(`[coverExport] 平台 ${plan.platform} 导出失败，已跳过继续其余平台:`, err);
      failures.push({
        platform: plan.platform,
        message: err instanceof Error ? err.message : '导出失败',
      });
    }
  }
  return { entries, failures };
}

/**
 * P2-4：按每个平台的尺寸、比例中心裁切与体积上限逐一导出（逐个下载）。
 * 体积口径：17K <40KB、纵横/飞卢 <100KB（严格小于），其余 ≤上限，数值不变。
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
  const { entries } = await collectMultiPlatformEntries(request, io);
  for (const entry of entries) io.save(entry.dataUrl, entry.item.fileName);
  return entries.map((e) => e.item);
}

/**
 * 批4-16：多平台打包成一个 zip 下载（避免浏览器拦截多次下载），
 * 部分失败如实回报成功/失败数。io 无 saveBytes 时回退逐个下载。
 */
export async function runMultiPlatformCoverExportZip(
  request: {
    imageUrl: string;
    fileBaseName: string;
    platforms: readonly CoverPlatformId[];
    paint?: (ctx: CanvasRenderingContext2D, width: number, height: number) => void;
  },
  io: CoverExportIo,
): Promise<MultiPlatformExportResult> {
  const { entries, failures } = await collectMultiPlatformEntries(request, io);
  const items = entries.map((e) => e.item);
  if (entries.length === 0) return { items, failures, zipFileName: null };
  if (entries.length === 1 || !io.saveBytes) {
    for (const entry of entries) io.save(entry.dataUrl, entry.item.fileName);
    return { items, failures, zipFileName: null };
  }
  const zip = buildStoredZip(
    entries.map((e) => ({ name: e.item.fileName, bytes: dataUrlToBytes(e.dataUrl) })),
  );
  const zipFileName = `${request.fileBaseName}-platforms.zip`;
  io.saveBytes(zip, zipFileName, 'application/zip');
  return { items, failures, zipFileName };
}

export function dataUrlToBytes(dataUrl: string): Uint8Array {
  const comma = dataUrl.indexOf(',');
  const payload = comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl;
  const binary = atob(payload);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

export function crc32(bytes: Uint8Array): number {
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i += 1) {
    crc = CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

/** 无压缩（store）ZIP：封面图本身已压缩，再压收益小，store 足够且实现可测 */
export function buildStoredZip(entries: Array<{ name: string; bytes: Uint8Array }>): Uint8Array {
  const encoder = new TextEncoder();
  const chunks: Uint8Array[] = [];
  const central: Uint8Array[] = [];
  let offset = 0;
  for (const entry of entries) {
    const nameBytes = encoder.encode(entry.name);
    const crc = crc32(entry.bytes);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(6, 0x0800, true); // UTF-8 文件名
    local.setUint16(8, 0, true); // store
    local.setUint32(14, crc, true);
    local.setUint32(18, entry.bytes.length, true);
    local.setUint32(22, entry.bytes.length, true);
    local.setUint16(26, nameBytes.length, true);
    chunks.push(new Uint8Array(local.buffer), nameBytes, entry.bytes);

    const cen = new DataView(new ArrayBuffer(46));
    cen.setUint32(0, 0x02014b50, true);
    cen.setUint16(4, 20, true);
    cen.setUint16(6, 20, true);
    cen.setUint16(8, 0x0800, true);
    cen.setUint16(10, 0, true);
    cen.setUint32(16, crc, true);
    cen.setUint32(20, entry.bytes.length, true);
    cen.setUint32(24, entry.bytes.length, true);
    cen.setUint16(28, nameBytes.length, true);
    cen.setUint32(42, offset, true);
    central.push(new Uint8Array(cen.buffer), nameBytes);
    offset += 30 + nameBytes.length + entry.bytes.length;
  }
  const centralSize = central.reduce((sum, c) => sum + c.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, entries.length, true);
  end.setUint16(10, entries.length, true);
  end.setUint32(12, centralSize, true);
  end.setUint32(16, offset, true);
  const all = [...chunks, ...central, new Uint8Array(end.buffer)];
  const out = new Uint8Array(all.reduce((sum, c) => sum + c.length, 0));
  let pos = 0;
  for (const chunk of all) {
    out.set(chunk, pos);
    pos += chunk.length;
  }
  return out;
}

/** 封面导出登记进下载中心（落点由浏览器默认下载目录决定，后端不知道确切路径，如实标注） */
function recordCoverExport(fileName: string, fileSize: number) {
  void import('@/api/downloader')
    .then(({ recordDownloadTask }) =>
      recordDownloadTask({
        kind: 'cover',
        ref_id: `${fileName}@${Date.now()}`,
        title: fileName,
        status: 'completed',
        percent: 100,
        message: '封面已导出到浏览器默认下载目录',
        file_size: fileSize,
      }),
    )
    .catch(() => {});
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
    recordCoverExport(fileName, dataUrlBytes(dataUrl));
  },
  saveBytes(bytes, fileName, mime) {
    const blob = new Blob([bytes.buffer as ArrayBuffer], { type: mime });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.download = fileName;
    link.href = url;
    link.click();
    recordCoverExport(fileName, bytes.length);
    window.setTimeout(() => URL.revokeObjectURL(url), 4000);
  },
};
