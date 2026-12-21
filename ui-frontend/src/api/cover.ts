/**
 * 封面创作 API 客户端
 * V2: AI Director + StyleAnalysis + generate-v2（text2img only）
 * V1: 保留 generateText2Image / generateImage2Image 向后兼容
 */

import client, { aiClient } from './client';

/**
 * 生成图片比例（宽:高）
 *
 * 2:3 = 番茄首选 1400×2100，5:7 = 晋江 200×280（T-278 补）。这两个值只作为
 * 「记录 + 界面标签」使用：真正决定出图几何的是同一请求里的 width/height
 * （后端 _normalize_cover_size 按宽高归一），所以加档不会改变生图语义。
 */
export type CoverRatio = '1:1' | '3:4' | '2:3' | '5:7' | '4:3' | '9:16' | '16:9';

/** 生成图片质量 */
export type CoverQuality = 'standard' | 'high';

/** 创作模式（对齐批准设计） */
export type CreationMode = 'full_creation' | 'style_reference' | 'comp_reference' | 'style_and_comp';

/** 概念方案类型 */
export type ConceptType = 'character' | 'scene' | 'conflict' | 'concept';

// ==================== V2 数据模型 ====================

/** 视觉风格数据（从参考图提取） */
export interface StyleData {
  color_palette: string[];
  mood: string;
  lighting: string;
  texture: string;
  composition: string;
  visual_density: string;
  style_keywords: string[];
  art_direction: string;
  raw_analysis: string;
}

/** 画面构成数据 */
export interface CompositionData {
  focal_subject: string;
  /** 后端构图分析实际还会给这两项（可为空串），界面按「给什么显示什么」处理 */
  character_desc?: string;
  scene_desc?: string;
  subject_area: string;
  shot_type: string;
  foreground_elements: string[];
  background_desc: string;
  negative_space: string;
  visual_hierarchy: string;
  camera_angle: string;
  depth_of_field: string;
  atmosphere: string;
}

/** 封面视觉概念（每个字段独立驱动 Prompt Builder） */
export interface CoverConcept {
  concept_id: string;
  concept_type: ConceptType;
  title: string;
  visual_story: string;
  subject: string;
  character: string;
  environment: string;
  action: string;
  composition: string;
  camera: string;
  focal_point: string;
  color_palette: string[];
  lighting: string;
  mood: string;
  negative_constraints: string;
  key_elements: string[];
  rationale: string;
}

/** 孵化蓝图信息（孵化中心「书名与简介」阶段的封面概念生成入参） */
export interface IncubationCoverInfo {
  title: string;
  category?: string;
  genres?: string[];
  tags?: string[];
  intro?: string;
  channel?: string;
}

/** AI Director 请求 */
export interface DirectorRequest {
  /** 作品 ID（与 incubation 二选一） */
  novel_id?: string;
  gender?: 'male' | 'female' | 'neutral';
  num_concepts?: number;
  model_id?: string;  // 用于风格分析和Director的模型
  /** 孵化蓝图信息：传入时后端免查 novels 表 */
  incubation?: IncubationCoverInfo;
}

/** AI Director 响应 */
export interface DirectorResponse {
  novel_title: string;
  genre: string;
  synopsis: string;
  concepts: CoverConcept[];
}

/** 风格分析请求 */
export interface StyleAnalysisRequest {
  reference_image: string;
  analyze_style?: boolean;
  analyze_composition?: boolean;
  model_id?: string;  // 用于风格分析的模型（必须是能看图的 vision 模型）
  /** T-255：vision=让模型看图；color_stats=只按像素色彩统计估算（用户显式点，不冒充分析） */
  mode?: 'vision' | 'color_stats';
}

/** 分析来源：vision=模型看过图；color_stats=只做了色彩统计 */
export type StyleAnalysisSource = 'vision' | 'color_stats';

/** 风格分析响应 */
export interface StyleAnalysisResponse {
  style: StyleData;
  composition: CompositionData;
  raw_analysis: string;
  /** 实际分析来源（后端如实回填） */
  source?: StyleAnalysisSource;
  /** 实际参与分析的模型（不换模型，如实回填） */
  actual_model?: string;
}

/** V2 生成请求 */
export interface GenerateV2Request {
  concept: CoverConcept;
  style?: StyleData;
  composition?: CompositionData;
  creation_mode?: CreationMode;
  width?: number;
  height?: number;
  quality?: CoverQuality;
  model_id?: string;
  novel_id?: string;
  negative_prompt?: string;
  style_preset?: string;
  style_strength?: number;
  reference_weight?: number;
  reference_image?: string;
  style_reference_image?: string;
  title?: string;
  author?: string;
  label?: string;
  seed?: number;
  /** 标题位置/竖排/目标平台：prompt 负空间与画幅按排版组装（批4-14） */
  title_position?: 'top' | 'center' | 'bottom';
  vertical_title?: boolean;
  target_platforms?: string[];
}

export interface CoverPlatformPresetSpec {
  id: string;
  name: string;
  short_name?: string;
  tagline?: string;
  canvas?: {
    width: number;
    height: number;
    aspect_ratio: string;
    thumb_width?: number;
    thumb_height?: number;
    thumb_label?: string;
  };
  allow_ai?: boolean;
  require_font_registry?: boolean;
  /** 7 平台导出规格（与前端注册表 coverPlatformSpecs 逐值一致）；盐言 exportable=false */
  export_spec?: {
    id: string;
    name?: string;
    exportable: boolean;
    width: number | null;
    height: number | null;
    aspect_ratio: string | null;
    max_bytes: number | null;
    max_bytes_strict?: boolean;
  };
  rules?: string[];
  safe_zone?: {
    top_pct?: number;
    bottom_pct?: number;
    left_pct?: number;
    right_pct?: number;
    title_area_desc?: string;
  };
}

export interface CoverStylePreset {
  id: string;
  label: string;
  description: string;
  palette: string[];
  visual?: string;
  usage?: string;
  /** 六大平台分组字段 */
  platform_id?: string;
  platform_name?: string;
  platform_short_name?: string;
  platform_spec?: CoverPlatformPresetSpec;
  genres?: string[];
  asset_mode?: 'ai_bg_plus_typo' | 'pure_vector_typo' | 'editorial_minimal' | string;
  prompt?: string;
  prompt_zh?: string;
  manual_design_spec?: string;
  background?: {
    style_type: string;
    primary_color: string;
    secondary_color: string;
    accent_color: string;
  };
  /** 风格样图（T-231 卡片缩略图）；后端若补字段，前端直接吃这两个之一 */
  thumbnail?: string;
  example_image?: string;
  composition?: string;
  typography?: {
    title_position?: 'top' | 'center' | 'bottom';
    layout?: string;
    font_id?: string;
    font_name?: string;
    font_brand?: string;
    jinjiang_reg_name?: string;
    sub_font_id?: string;
    sub_font_name?: string;
    title_color?: string;
    highlight_color?: string;
    stroke_color?: string;
    stroke_width?: number;
    stroke?: boolean;
    glow_color?: string;
    glow_blur?: number;
    title_scale?: number;
    decoration?: string;
    sample_title?: string;
    sample_subtitle?: string;
    sample_author?: string;
    font_family?: string;
    alignment?: string;
  };
  trained?: boolean;
  source_count?: number;
}

/** 标题安全区轻量亮度/杂乱度检测结果 */
export interface CoverTitleZoneCheck {
  title_zone_luma: number;
  title_zone_std: number;
  legibility: 'good' | 'bright' | 'busy';
  suggest_scrim: boolean;
  hint: string;
}

/** V2 生成响应 */
export interface GenerateV2Response {
  image_url: string;
  concept_id: string;
  concept_type: string;
  prompt_used: string;
  /** 中文对照（T-280：后端确定性拼出，不调 LLM）；旧后端没有这个字段时是空串 */
  prompt_used_zh?: string;
  negative_prompt_used: string;
  engine: string;
  created_at: number;
  seed?: number;
  style_preset?: string;
  title_zone_check?: CoverTitleZoneCheck | null;
  record_id?: string | null;
}

// ==================== V2 API 端点 ====================

/** AI Cover Director：根据作品信息生成 4 个视觉概念 */
export async function coverDirector(req: DirectorRequest): Promise<{
  code: number;
  message: string;
  data: DirectorResponse;
}> {
  const res = await aiClient.post<any>('/cover/director', req);
  // client 拦截器可能已剥一层；兼容 {code,data:{concepts}} / {concepts} / 裸数组
  const body = res?.data ?? res;
  const payload = body?.data ?? body;
  const concepts = Array.isArray(payload) ? payload : (payload?.concepts ?? []);
  return {
    code: body?.code ?? 0,
    message: body?.message ?? '',
    data: {
      novel_title: payload?.novel_title ?? '',
      genre: payload?.genre ?? '',
      synopsis: payload?.synopsis ?? '',
      concepts,
    },
  };
}

/** 参考图视觉风格+构图分析 */
export async function analyzeCoverStyle(
  req: StyleAnalysisRequest,
  options?: { signal?: AbortSignal },
): Promise<{
  code: number;
  message: string;
  data: StyleAnalysisResponse;
}> {
  // T-265 → T-282：本地视觉模型（qwen2.5-vl-3b-instruct）只有 1.3–4 token/秒，
  // 一次分析（12+ 字段）轻松 50–120s。后端这条链路已单独放宽到 300s，
  // 前端必须 ≥ 后端，否则请求还在跑、界面先判死（看上去像「无响应」）。
  const res = await client.post<any>('/cover/analyze-style', req, { timeout: 300_000, signal: options?.signal });
  // 响应拦截器已把 axios 响应解包成 {code,message,data}；老写法又解了一层
  // （res.data.data），于是恒为 undefined ⇒ 界面永远拿到空兜底、用户「看不到分析内容」。
  // 现在兼容「已解包/未解包」两种形态，payload 只从 body.data 取一次。
  const body = res?.data?.data !== undefined ? res.data : res;
  const payload = (body?.data ?? {}) as Partial<StyleAnalysisResponse>;
  return {
    code: body?.code ?? 0,
    message: body?.message ?? '',
    data: {
      style: payload.style ?? ({} as StyleData),
      composition: payload.composition ?? ({} as CompositionData),
      raw_analysis: payload.raw_analysis ?? '',
      source: payload.source,
      actual_model: payload.actual_model,
    },
  };
}

/** V2 封面生成（text2img only，绝不接收 reference image） */
export async function generateCoverV2(
  req: GenerateV2Request,
  options?: { signal?: AbortSignal },
): Promise<{
  code: number;
  message: string;
  data: GenerateV2Response;
}> {
  const res = await aiClient.post<any>('/cover/generate-v2', req, { timeout: 300000, signal: options?.signal });
  // 同上（T-265）：拦截器已解包，不许再取一层 .data
  const body = res?.data?.data !== undefined ? res.data : res;
  const payload = (body?.data ?? {}) as Partial<GenerateV2Response>;
  return {
    code: body?.code ?? 0,
    message: body?.message ?? '',
    data: {
      image_url: payload.image_url ?? '',
      concept_id: payload.concept_id ?? '',
      concept_type: payload.concept_type ?? '',
      prompt_used: payload.prompt_used ?? '',
      prompt_used_zh: payload.prompt_used_zh ?? '',
      negative_prompt_used: payload.negative_prompt_used ?? '',
      engine: payload.engine ?? 'text2img',
      created_at: payload.created_at ?? 0,
      seed: payload.seed,
      style_preset: payload.style_preset,
      title_zone_check: payload.title_zone_check ?? null,
      record_id: payload.record_id ?? null,
    },
  };
}

/** 封面风格预设（独立于参考图） */
export async function getCoverStylePresets(): Promise<CoverStylePreset[]> {
  const res = await client.get<any>('/cover/style-presets');
  const payload = res?.data ?? res;
  // axios 拦截器可能已把 {code,data} 解包成数组；两种形状都兼容。
  const list = Array.isArray(payload) ? payload : payload?.data;
  return Array.isArray(list) ? list : [];
}

// ==================== V1 兼容端点 ====================

export interface Text2ImageRequest {
  /** 留空/不传 ⇒ 后端按风格预设 + 作品信息自动生成（T-267） */
  prompt?: string;
  negative_prompt?: string;
  quality: CoverQuality;
  width: number;
  height: number;
  model_id?: string;
  novel_id?: string;
  style_preset?: string;
  style_strength?: number;
  reference_weight?: number;
  reference_image?: string;
  style_reference_image?: string;
  title?: string;
  author?: string;
  label?: string;
  seed?: number;
  title_position?: 'top' | 'center' | 'bottom';
  vertical_title?: boolean;
  target_platforms?: string[];
}

export interface Image2ImageRequest {
  prompt: string;
  negative_prompt?: string;
  reference_image?: string;
  reference_images?: string[];
  quality: CoverQuality;
  width: number;
  height: number;
  model_id?: string;
  novel_id?: string;
  denoising_strength?: number;
  resize_mode?: number;
}

export interface CoverGenerateResponse {
  code: number;
  message: string;
  data: {
    image_url: string;
    seed?: number;
    prompt?: string;
    created_at?: string;
    /** 实际发到上游的提示词（留空自动生成时也有值）；缺这个字段就不显示「本次实际提示词」 */
    prompt_used?: string;
    /** 中文对照（T-280）；手写场景后端只回「（你手写的描述，未做翻译）」 */
    prompt_used_zh?: string;
    negative_prompt_used?: string;
    title_zone_check?: CoverTitleZoneCheck | null;
  };
}

export async function generateText2Image(
  req: Text2ImageRequest,
  options?: { signal?: AbortSignal },
): Promise<CoverGenerateResponse> {
  const res = await aiClient.post<any, CoverGenerateResponse>('/cover/generate', { engine: 'text2img', ...req }, { timeout: 300000, signal: options?.signal });
  return res;
}

export async function generateImage2Image(req: Image2ImageRequest): Promise<CoverGenerateResponse> {
  const res = await aiClient.post<any, CoverGenerateResponse>('/cover/generate', { engine: 'img2img', ...req }, { timeout: 300000 });
  return res;
}

export async function generateCoverPrompt(novelId: string): Promise<{
  code: number; message: string;
  data: { prompt: string; novel_title: string; novel_id: string; };
}> {
  const res = await aiClient.post<any>('/cover/generate-prompt', { novel_id: novelId });
  // 同上（T-265）：拦截器已解包，不许再取一层 .data——否则提示词恒为空串
  const body = res?.data?.data !== undefined ? res.data : res;
  const payload = (body?.data ?? {}) as Partial<{ prompt: string; novel_title: string; novel_id: string }>;
  return {
    code: body?.code ?? 0, message: body?.message ?? '',
    data: {
      prompt: payload.prompt ?? '',
      novel_title: payload.novel_title ?? '',
      novel_id: payload.novel_id ?? novelId,
    },
  };
}

// ==================== 封面创作记录 CRUD ====================

export interface CoverRecord {
  id: string;
  novel_id: string;
  engine: 'text2img' | 'img2img';
  image_url: string;
  prompt: string;
  negative_prompt: string;
  model_id: string;
  model_name: string;
  quality: string;
  width: number;
  height: number;
  ratio: string;
  created_at: number;
  concept_id?: string;
  concept_type?: string;
  concept_title?: string;
  creation_mode?: string;
  seed?: number | null;
  style_preset?: string;
  title_text?: string;
  author_text?: string;
  label_text?: string;
  /** 批4-17：恢复所需的排版状态（旧记录无此字段时前端按来源推断） */
  subtitle_text?: string;
  seal_text?: string;
  text_baked?: number | boolean;
  title_position?: string;
  vertical_layout?: number | boolean;
  title_color?: string;
  label_bg_color?: string;
  label_fg_color?: string;
  author_color?: string;
  target_platforms?: string;
  font_id?: string;
  layout_override?: string;
  texture_preset?: string;
}

function assertCoverOk(res: any, what: string): void {
  // 后端业务失败是 HTTP 200 + code:1，拦截器不抛；不查就假成功
  if (res && typeof res === 'object' && 'code' in res && res.code !== 0) {
    throw new Error(res.message || `${what}失败`);
  }
}

export async function listCoverRecords(novelId?: string): Promise<CoverRecord[]> {
  const params = novelId ? `?novel_id=${encodeURIComponent(novelId)}` : '';
  const res = await client.get<any>(`/cover/records${params}`);
  assertCoverOk(res, '读取封面记录');
  return res?.data ?? [];
}

export async function saveCoverRecord(record: {
  novel_id?: string; engine?: string; image_url: string; prompt?: string;
  negative_prompt?: string; model_id?: string; model_name?: string;
  quality?: string; width?: number; height?: number; ratio?: string;
  concept_id?: string; concept_type?: string; concept_title?: string; creation_mode?: string;
  seed?: number | null; style_preset?: string;
  title_text?: string; author_text?: string; label_text?: string;
  subtitle_text?: string; seal_text?: string; text_baked?: boolean;
  title_position?: string; vertical_layout?: boolean;
  title_color?: string; label_bg_color?: string; label_fg_color?: string; author_color?: string;
  target_platforms?: string; font_id?: string; layout_override?: string; texture_preset?: string;
}): Promise<{ id: string } | null> {
  const res = await client.post<any>('/cover/records', record);
  assertCoverOk(res, '保存封面记录');
  if (!res?.data?.id) throw new Error('保存封面记录失败：后端没回记录编号');
  return res.data;
}

export async function deleteCoverRecord(recordId: string): Promise<boolean> {
  const res: any = await client.delete(`/cover/records/${recordId}`);
  assertCoverOk(res, '删除封面记录');
  return true;
}

export async function clearCoverRecords(novelId?: string, all = false): Promise<boolean> {
  // 批4-17：不带 novel_id 时后端拒绝清空全库，除非显式 all=true（已二次确认）
  const params = novelId
    ? `?novel_id=${encodeURIComponent(novelId)}`
    : all ? '?all=true' : '';
  const res: any = await client.delete(`/cover/records${params}`);
  assertCoverOk(res, '清空封面记录');
  return true;
}


/** 用榜单封面训练自定义风格预设（风格+构图+文字排版） */
export async function trainCoverStylePreset(params: {
  name: string;
  reference_images: string[];
  model_id?: string;
}): Promise<CoverStylePreset> {
  const res: any = await aiClient.post('/cover/style-presets/train', params);
  assertCoverOk(res, '训练风格预设');
  const preset = (res?.data ?? res) as CoverStylePreset;
  if (!preset?.id) throw new Error('训练风格预设失败：后端没回预设');
  return preset;
}
