/**
 * incubationToNovel - 孵化成果 → 正式作品 适配器（V22.20 创建小说闭环）
 *
 * 把 IncubationProject 的蓝图与各阶段字段映射为后端 /api/novel/from-incubation
 * 请求体：基础信息（书名/简介/分类/标签）+ 作品定位 + 世界观/金手指/人设/大纲字段
 * + 创作来源资料。后端在一个事务内写入 novels / world_settings / characters /
 * outlines / chapters / materials 各表（不复制数据库，复用现有领域表）。
 */
import type { IncubationProject } from '@/types/incubation';
import { stripAutoSuffix, uniqueName } from '@/utils/uniqueName';

export interface FromIncubationPayload {
  title: string;
  description: string;
  author?: string;
  cover_url?: string;
  genre: string;
  tags: string[];
  source_incubation_id: string;
  /** 幂等键：按孵化项目 id 稳定派生，防连点/重试把同一项目转成多本书（批次 S / P0-3） */
  idempotency_key?: string;
  one_liner: string;
  selling_point: string;
  story_core: string;
  target_reader: string;
  diagnosis_summary: string;
  world_fields: Record<string, string>;
  gold_finger_fields: Record<string, string>;
  characters_fields: Record<string, string>;
  outline_fields: Record<string, string>;
  source_texts: string[];
  /** 短篇成稿分节（导语+各节），后端逐节落章；长篇为空数组 */
  draft_chapters: Array<{ title: string; content: string }>;
}

const MAX_TAGS = 8;

/**
 * @param takenTitles 库里已有的作品名。只有**系统代生成**的那一段会加序号
 *   （蓝图书名 / 项目名都是用户自己起的，撞名了也原样交给后端，不偷偷改）。
 */
/**
 * 取某框架阶段的字段：优先逐格 fields；为空则把 AI 产出切成字段，兜底塞进 text 一格。
 *
 * 为什么要回退：AI 生成的产物只有点了「采纳写入」才会进 fields，而全自动流水线不加采纳。
 * 不丢数据比"格式完美"重要 —— 切不出来的整段放 text，至少不会在转正式作品时蒸发。
 */
const STAGE_TO_BLUEPRINT_KEY: Partial<Record<'world' | 'gold_finger' | 'characters' | 'outline', keyof IncubationProject['blueprint']>> = {
  world: 'world_direction',
  characters: 'character_direction',
  outline: 'plot_direction',
};

function resolveStageFields(
  project: IncubationProject,
  stage: 'world' | 'gold_finger' | 'characters' | 'outline',
): Record<string, string> {
  const fields = (project.stage_contents as Record<string, any>)?.[stage]?.fields;
  if (fields && typeof fields === 'object' && Object.values(fields).some((v) => String(v ?? '').trim())) {
    return { ...(fields as Record<string, string>) };
  }
  const draft = String((project.stage_contents as Record<string, any>)?.[stage]?.draft ?? '').trim();
  const bpKey = STAGE_TO_BLUEPRINT_KEY[stage];
  const bpVal = bpKey ? String(project.blueprint?.[bpKey] ?? '').trim() : '';
  const ai = (project.ai_content as Record<string, any>)?.[stage] ?? {};
  const raw = draft || bpVal || String(ai.accepted ?? ai.generated ?? '').trim();
  if (!raw) return {};
  // 按「【节名】」或「节名：」粗切成多格；切不出来就整段进 text。
  const out: Record<string, string> = {};
  const re = /(?:^|\n)\s*(?:【([^】]{1,24})】|([^：\n]{1,24})：)\s*([\s\S]*?)(?=\n\s*(?:【[^】]{1,24}】|[^：\n]{1,24}：)|$)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(raw)) !== null) {
    const key = (m[1] ?? m[2] ?? '').trim();
    const val = (m[3] ?? '').trim();
    if (key && val) out[key] = val;
  }
  if (Object.keys(out).length === 0) return { text: raw };
  return out;
}

export function incubationToNovelPayload(
  project: IncubationProject,
  takenTitles: Iterable<string> = [],
): FromIncubationPayload {
  const bp = project.blueprint;
  const stage = project.stage_contents;
  // 分类：蓝图 genre（「男频-东方仙侠」）优先，回退到频道·分类拼接
  const genre =
    bp.genre.trim() ||
    [bp.channel === 'male' ? '男频' : bp.channel === 'female' ? '女频' : '', bp.category]
      .filter(Boolean)
      .join('-');
  // 标签：核心流派 + 关键标签（若未采纳进蓝图，回退 category 阶段的 fields）
  const catFields = (stage.category as any)?.fields ?? {};
  const splitTokens = (raw?: string) =>
    (raw ?? '')
      .split(/[、，,/\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
  const rawTags = [
    ...(bp.core_genres ?? []),
    ...(bp.key_tags ?? []),
    ...splitTokens(catFields.core_genres),
    ...splitTokens(catFields.key_tags),
  ];
  const tags = [...new Set(rawTags)].slice(0, MAX_TAGS);

  // 书名与简介：优先蓝图，回退 stage_contents 草稿与 AI 已确认/已生成内容（全自动流水线未点采纳时不丢书名与简介）
  const titleAi = (project.ai_content as Record<string, any>)?.title ?? {};
  const introAi = (project.ai_content as Record<string, any>)?.intro ?? {};
  const resolvedTitle =
    bp.title.trim() ||
    (stage.title?.draft ?? '').trim() ||
    String(titleAi.accepted ?? titleAi.generated ?? '').split('\n')[0].replace(/[《》]/g, '').trim() ||
    stripAutoSuffix(project.project_name).trim() ||
    uniqueName('未命名作品', takenTitles);
  const resolvedIntro =
    bp.intro.trim() ||
    (stage.intro?.draft ?? '').trim() ||
    String(introAi.accepted ?? introAi.generated ?? '').trim();

  // 作者笔名与封面图片（CoverPanel 存在 stage_contents.title.fields.cover_author / cover_image_url）
  const titleFields = (stage.title as any)?.fields ?? {};
  const resolvedAuthor = (bp.author ?? '').trim() || String(titleFields.cover_author ?? '').trim();
  const resolvedCoverUrl = String(titleFields.cover_image_url ?? '').trim();

  // 创作来源：source 阶段从不写 stage_contents.source.draft（通用草稿框明确排除了 source），
  // 所以旧代码这里的 sourceTexts 恒为空数组。改为按优先级回退：
  // draft → fields.text → AI 采纳/生成的产物。宁可多带，也不要让用户攒的来源材料凭空消失。
  const sourceFields = (stage.source as any)?.fields ?? {};
  const sourceAi = (project.ai_content as Record<string, any>)?.source ?? {};
  const sourceTexts: string[] = [
    stage.source?.draft ?? '',
    typeof sourceFields?.text === 'string' ? sourceFields.text : '',
    String(sourceAi.accepted ?? ''),
    String(sourceAi.generated ?? ''),
  ]
    .map((s) => String(s ?? '').trim())
    .filter(Boolean);

  // 商业诊断核心结论（TitlePanel/IntroPanel 采纳后的 rating/advice，随作品定位沉淀）
  let diagnosisSummary = '';
  const titleDiag = stage.title?.fields?.diagnosis;
  const introDiag = stage.intro?.fields?.diagnosis;
  const parse = (raw?: string): string => {
    if (!raw) return '';
    try {
      const d = JSON.parse(raw);
      return [d.rating ? `评级${d.rating}` : '', d.advice ? d.advice : ''].filter(Boolean).join('；');
    } catch {
      return '';
    }
  };
  diagnosisSummary = [parse(titleDiag), parse(introDiag)].filter(Boolean).join('。') || '';

  return {
    // 书名 → 阶段草稿 → AI 产出 → 项目名 → 「未命名作品」
    title: resolvedTitle,
    description: resolvedIntro,
    ...(resolvedAuthor ? { author: resolvedAuthor } : {}),
    ...(resolvedCoverUrl ? { cover_url: resolvedCoverUrl } : {}),
    genre,
    tags,
    source_incubation_id: project.project_id,
    idempotency_key: `incubate:${project.project_id}`,
    one_liner: bp.one_liner.trim(),
    selling_point: bp.selling_point.trim(),
    story_core: bp.story_core.trim(),
    target_reader: bp.target_reader.trim(),
    diagnosis_summary: diagnosisSummary,
    // 四个框架阶段：优先用逐格 fields；**fields 为空则回退到 AI 产出**（accepted → generated）。
    // 背景（T-061 断点②）：全自动流水线连跑时不点「采纳写入」，产物只存在 ai_content[stage]，
    // 旧代码只读 fields ⇒ 一键全自动孵化跑完再转正式作品，人设/大纲是空的。
    world_fields: resolveStageFields(project, 'world'),
    gold_finger_fields: resolveStageFields(project, 'gold_finger'),
    characters_fields: resolveStageFields(project, 'characters'),
    outline_fields: resolveStageFields(project, 'outline'),
    source_texts: sourceTexts,
    draft_chapters: shortDraftChapters(project),
  };
}

/** 短篇成稿 → 编辑器章节：导语一章 + 每节一章（标题保留纯数字分节口径） */
export function shortDraftChapters(
  project: IncubationProject,
): Array<{ title: string; content: string }> {
  const draft = project.ai_content?.short_draft;
  const sections = [...(draft?.sections ?? [])]
    .filter((sec) => String(sec?.content ?? '').trim())
    .sort((a, b) => a.index - b.index);
  if (sections.length === 0) return [];
  const lead = String(project.blueprint?.lead || project.blueprint?.intro || draft?.lead || '').trim();
  const out: Array<{ title: string; content: string }> = [];
  if (lead) out.push({ title: '导语', content: lead });
  for (const sec of sections) out.push({ title: String(sec.index), content: String(sec.content).trim() });
  return out;
}
