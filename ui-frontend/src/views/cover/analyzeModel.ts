/**
 * T-255：参考图分析的模型闸门（唯一判定口）
 *
 * 背景（实测）：backend/config/model_config.json 里没有任何模型声明能看图，
 * 而封面页「分析模型」下拉列的是聊天模型 —— 把图片发给不看图的模型，上游必然 400，
 * 用户看到的是「AI 服务暂时不可用」加一串上游原文。
 *
 * 结论：能不能看图只看 capabilities 里的 'vision' 标记，不看名字、不猜、不试。
 * 这里集中判定，组件与测试共用同一份逻辑（UI 里的拦截就是它）。
 */
import type { ModelConfig } from '../../stores/useSettingsStore';
import { COVER_ANALYZE_VISION_ONLY_HINT } from '../../design-system/copy/plainCopy';

export type AnalysisPickResult = { ok: true } | { ok: false; reason: string };

/** 只看声明了 vision 的模型（顺序即后端声明顺序，首个做默认值）。 */
export function pickVisionModels(models: ModelConfig[] | undefined): ModelConfig[] {
  if (!Array.isArray(models)) return [];
  return models.filter((m) => Array.isArray(m?.capabilities) && m.capabilities.includes('vision'));
}

/** 本机到底有没有能看图的模型。 */
export function hasVisionModel(models: ModelConfig[] | undefined): boolean {
  return pickVisionModels(models).length > 0;
}

/** 用户在选择「分析模型」那一刻的闸门：非 vision 直接拦，不给点按钮失败的机会。 */
export function guardAnalysisModelPick(
  models: ModelConfig[] | undefined,
  nextId: string | undefined,
): AnalysisPickResult {
  const picked = pickVisionModels(models).find((m) => m.id === nextId);
  if (!picked) return { ok: false, reason: COVER_ANALYZE_VISION_ONLY_HINT };
  return { ok: true };
}
