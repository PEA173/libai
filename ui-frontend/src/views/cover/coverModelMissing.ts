import type { SDEngineStatus } from '../../api/sdEngine';

/**
 * 封面无生图模型时「缺什么」判定（质量环 P0-4：能力缺失明示，不静默消失）。
 * 只根据 sd-engine 真实状态说话：查不到状态就说查不到，不猜。
 */
export interface CoverModelMissing {
  /** 缺失项人话清单，如「本地生图引擎程序」「生图模型文件（推荐 X，约 Y）」 */
  missing: string[];
  /** 一键补齐动作：下载引擎 / 下载推荐模型 / 启动引擎 / 无（只能去设置） */
  action: 'download-binary' | 'download-model' | 'start-engine' | 'none';
  actionLabel: string;
  recommendedModelId: string;
  recommendedModelName: string;
}

export function describeCoverModelMissing(
  sd: SDEngineStatus | null,
  cloudImageModelCount: number,
): CoverModelMissing {
  const missing: string[] = [];
  if (cloudImageModelCount === 0) {
    missing.push('云端生图模型（未配置带 image 能力的模型）');
  }
  if (!sd) {
    missing.push('本地生图引擎状态（查询失败，无法确认缺引擎还是缺模型）');
    return { missing, action: 'none', actionLabel: '去本地引擎设置查看', recommendedModelId: '', recommendedModelName: '' };
  }
  const rec = (sd.recommendedModels || []).find((m) => m.id === sd.recommendedModelId)
    || (sd.recommendedModels || [])[0];
  const recName = rec?.name || sd.recommendedModelId || '';
  const recId = rec?.id || sd.recommendedModelId || '';
  const hasModelFile = (sd.scannedModels || []).length > 0
    || Boolean(rec && (rec.is_complete ?? rec.isComplete));
  if (!sd.available) {
    missing.push('本地生图引擎程序（sd-server 未安装）');
  }
  if (!hasModelFile) {
    const size = rec?.size ? `，约 ${String(rec.size).replace(/^约\s*/, '')}` : '';
    const files = (rec?.missing_files ?? rec?.missingFiles ?? []).filter(Boolean);
    missing.push(
      `本地生图模型文件${recName ? `（推荐 ${recName}${size}）` : ''}`
      + (files.length ? `，缺：${files.join('、')}` : ''),
    );
  }
  if (sd.available && hasModelFile && !sd.running) {
    missing.push('本地生图引擎未启动（引擎与模型都在，启动即可用）');
  }
  if (sd.lastError) {
    missing.push(`本地引擎上次错误：${sd.lastError}`);
  }
  if (!sd.available) {
    return { missing, action: 'download-binary', actionLabel: '一键补齐本地生图引擎', recommendedModelId: recId, recommendedModelName: recName };
  }
  if (!hasModelFile && recId) {
    return { missing, action: 'download-model', actionLabel: `一键下载推荐模型${recName ? `（${recName}）` : ''}`, recommendedModelId: recId, recommendedModelName: recName };
  }
  if (!sd.running && hasModelFile) {
    return { missing, action: 'start-engine', actionLabel: '一键启动本地生图', recommendedModelId: recId, recommendedModelName: recName };
  }
  return { missing, action: 'none', actionLabel: '去设置配置生图模型', recommendedModelId: recId, recommendedModelName: recName };
}
