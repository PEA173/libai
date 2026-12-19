/**
 * 封面生成请求体 builder（T-274 / 设计 T-269 §3.2）
 *
 * 形态 → builder 一一对应，禁止「有概念就走 V2」这种隐式判断：
 *  - 写描述（approach=prompt）：只走 V1 /cover/generate，**不许**带参考图类字段；
 *  - 用参考图（approach=reference）：只走 V2 /cover/generate-v2，**不许**带 prompt
 *    （V2 的 schema 里没有这个字段，塞进去会被 pydantic 静默丢弃 ——
 *    「说按你的描述画、其实没用」是这次改造要消灭的那种欺骗）。
 *
 * 两个 builder 在 DEV 下各自带断言：写错了当场炸在测试里，而不是悄悄丢字段。
 */
import type {
  CompositionData,
  CoverConcept,
  CoverQuality,
  CreationMode,
  GenerateV2Request,
  StyleData,
  Text2ImageRequest,
} from '../../api/cover';

/** 两形态共用的参数（切换形态不许清空的就是这些） */
export interface CoverRequestCommon {
  quality: CoverQuality;
  width: number;
  height: number;
  modelId?: string;
  novelId?: string;
  negativePrompt: string;
  stylePreset: string;
  styleStrength: number;
  showTitle: boolean;
  titleText: string;
  authorText: string;
  seed: number;
  /** 批4-14：排版进 prompt 组装（负空间位置/画幅/平台），后端据此拼子句 */
  titlePosition?: 'top' | 'center' | 'bottom';
  verticalTitle?: boolean;
  targetPlatforms?: string[];
}

export interface PromptRequestInput extends CoverRequestCommon {
  /** 留空 ⇒ 整个键都不传：后端按风格 + 作品信息自动生成（T-267） */
  prompt: string;
}

export interface ReferenceRequestInput extends CoverRequestCommon {
  /** V2 必填：没有概念方案就没有这条请求（V2 的 prompt 由它拼出来） */
  concept: CoverConcept;
  style: StyleData | null;
  composition: CompositionData | null;
  /** deriveReferenceMode(styleSlot, compSlot, memory) 的结果 */
  creationMode: CreationMode;
  styleSlot: string;
  compSlot: string;
  referenceWeight: number;
  labelText?: string;
}

const BANNED_REFERENCE_KEYS = [
  'reference_image',
  'style_reference_image',
  'reference_images',
  'style',
  'composition',
] as const;

/** V1 也没有 creation_mode：它只能进 /cover/records，塞进这里同样是静默丢弃 */
const BANNED_PROMPT_FORM_KEYS: readonly string[] = [...BANNED_REFERENCE_KEYS, 'creation_mode'];

const DEV = Boolean(import.meta.env?.DEV);

function assertAbsent(body: object, banned: readonly string[], where: string): void {
  if (!DEV) return;
  const carried = banned.filter((key) => (body as Record<string, unknown>)[key] !== undefined);
  if (carried.length > 0) {
    throw new Error('[cover] ' + where + ' 请求体不许出现：' + carried.join(' / '));
  }
}

/** 写描述形态：V1 /cover/generate */
export function buildPromptRequest(input: PromptRequestInput): Text2ImageRequest {
  const prompt = input.prompt.trim();
  const body: Text2ImageRequest = {
    // 键在 ≠ 值空：留空时整个 prompt 键都不出现，后端才会按风格与作品信息生成
    ...(prompt ? { prompt } : {}),
    negative_prompt: input.negativePrompt.trim() || undefined,
    quality: input.quality,
    width: input.width,
    height: input.height,
    model_id: input.modelId,
    novel_id: input.novelId,
    style_preset: input.stylePreset || undefined,
    style_strength: input.styleStrength,
    title: input.showTitle ? input.titleText.trim() : undefined,
    author: input.showTitle ? input.authorText.trim() : undefined,
    seed: input.seed,
    title_position: input.titlePosition,
    vertical_title: input.verticalTitle,
    target_platforms: input.targetPlatforms?.length ? [...input.targetPlatforms] : undefined,
  };
  assertAbsent(body, BANNED_PROMPT_FORM_KEYS, '写描述');
  return body;
}

/**
 * 用参考图形态：V2 /cover/generate-v2
 *
 * 两槽的映射沿用改造前的语义：构图槽进 reference_image，
 * 只有风格槽时 style_reference_image 留空（避免同一张图被当成两张参考图重复送入）。
 */
export function buildReferenceRequest(input: ReferenceRequestInput): GenerateV2Request {
  const styleSlot = input.styleSlot || '';
  const compSlot = input.compSlot || '';
  const body: GenerateV2Request = {
    concept: input.concept,
    style: input.style || undefined,
    composition: input.composition || undefined,
    creation_mode: input.creationMode,
    width: input.width,
    height: input.height,
    quality: input.quality,
    model_id: input.modelId,
    novel_id: input.novelId,
    negative_prompt: input.negativePrompt.trim() || undefined,
    style_preset: input.stylePreset || undefined,
    style_strength: input.styleStrength,
    reference_weight: input.referenceWeight,
    reference_image: compSlot || styleSlot || undefined,
    style_reference_image: compSlot ? (styleSlot || undefined) : undefined,
    title: input.showTitle ? input.titleText.trim() : undefined,
    author: input.showTitle ? input.authorText.trim() : undefined,
    label: input.showTitle && input.labelText?.trim() ? input.labelText.trim() : undefined,
    seed: input.seed,
    title_position: input.titlePosition,
    vertical_title: input.verticalTitle,
    target_platforms: input.targetPlatforms?.length ? [...input.targetPlatforms] : undefined,
  };
  assertAbsent(body, ['prompt'], '用参考图');
  return body;
}
