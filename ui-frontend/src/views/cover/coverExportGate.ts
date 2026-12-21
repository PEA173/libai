/**
 * coverExportGate —— 导出体积闸门（T-278）
 *
 * 用户的稳妥线：「禁二维码/水印/真人露脸，72dpi 足够，稳妥 ≤2MB」。
 * T-270 的 estimateFileSize 只算「够不够、该降到哪个质量档」，本文件把它接成
 * **可执行的判定**：保持原样 / 用哪个质量档重编码。
 *
 * 三条纪律：
 *  1. 不阻断。超平台上限也只是「换个质量档再压一次」，不弹窗拦人；
 *  2. 超 2MB 稳妥线但没超上限 ⇒ 只提醒，照常导出；
 *  3. 没选目标平台 ⇒ 没有可依据的上限，不做判定（不编一个假上限出来）。
 */
import {
  estimateFileSize,
  getPlatform,
  SOFT_SAFE_BYTES,
  type CoverPlatformId,
} from './coverPlatformSpecs';

/**
 * 一次导出要满足的最紧上限 = 目标平台里最严的那个（晋江 500KB / 17K 40KB）。
 * 没选平台返回 null：没有依据就不判定。
 */
/** 最紧上限 + 是否严格小于（17K/纵横/飞卢恰好等于上限也算超） */
export function strictestLimit(
  targets: readonly CoverPlatformId[],
): { bytes: number; strict: boolean } | null {
  if (!Array.isArray(targets) || targets.length === 0) return null;
  let best: { bytes: number; strict: boolean } | null = null;
  for (const id of targets) {
    const spec = getPlatform(id);
    if (best === null || spec.maxBytes < best.bytes) {
      best = { bytes: spec.maxBytes, strict: Boolean(spec.maxBytesStrict) };
    } else if (spec.maxBytes === best.bytes && spec.maxBytesStrict) {
      best = { bytes: best.bytes, strict: true };
    }
  }
  return best;
}

export function strictestLimitBytes(targets: readonly CoverPlatformId[]): number | null {
  if (!Array.isArray(targets) || targets.length === 0) return null;
  let limit: number | null = null;
  for (const id of targets) {
    const max = getPlatform(id).maxBytes;
    if (limit === null || max < limit) limit = max;
  }
  return limit;
}

/** dataURL 里实际有多少字节（base64 长度反推；不 decode，纯算术） */
export function dataUrlBytes(dataUrl: string): number {
  const raw = String(dataUrl || '');
  const comma = raw.indexOf(',');
  const payload = comma >= 0 ? raw.slice(comma + 1) : raw;
  if (payload.length === 0) return 0;
  const padding = payload.endsWith('==') ? 2 : payload.endsWith('=') ? 1 : 0;
  return Math.max(0, Math.floor((payload.length * 3) / 4) - padding);
}

export interface EncodingPlan {
  /** keep = 原样导出；reencode = 按 quality 重新编码一次 */
  readonly action: 'keep' | 'reencode';
  /** 重编码用的质量档（1–100）；keep 时为 null */
  readonly quality: number | null;
  /** 给用户的一句话（超稳妥线提醒 / 超限说明），没有就不啰嗦 */
  readonly notice?: string;
  /** 超过 2MB 稳妥线（含未超上限的情况） */
  readonly overSoftLimit: boolean;
}

/**
 * 判定这次导出的字节数该怎么处理。
 * limit 为 null（没选平台）时不做任何判定，直接原样导出。
 */
export function planExportEncoding(bytes: number, limit: number | null): EncodingPlan {
  if (limit === null) {
    return { action: 'keep', quality: null, overSoftLimit: bytes > SOFT_SAFE_BYTES };
  }
  const verdict = estimateFileSize(bytes, limit);
  if (verdict.ok) {
    return {
      action: 'keep',
      quality: null,
      overSoftLimit: verdict.overSoftLimit,
      ...(verdict.hint ? { notice: verdict.hint } : {}),
    };
  }
  return {
    action: 'reencode',
    quality: verdict.suggestedQuality,
    overSoftLimit: verdict.overSoftLimit,
    ...(verdict.hint ? { notice: verdict.hint } : {}),
  };
}
