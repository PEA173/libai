/**
 * incubationAdopt - 用户确认 AI 结果（Phase 1/2 共用）
 *
 * 规则：AI 不覆盖用户内容（spec 七 / 全自动孵化规则）。AI 结果只在用户显式
 * 「采纳」时写入：fields 型阶段合并进 stage_contents[stage].fields；
 * title/intro 写入 blueprint + 阶段草稿；同时记录 ai_content.accepted 与
 * user_versions 快照（用户内容永久可追溯）。
 */
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { countTitleChars, truncateTitle } from '@/utils/textCount';

const MAX_TITLE_LONG = 15;
const MAX_TITLE_SHORT = 25;
const MAX_INTRO_LONG = 500;
const MAX_INTRO_SHORT = 300;

function genVersionId(): string {
  return `uv_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

export interface AdoptInput {
  project: IncubationProject;
  stage: IncubationStageKey;
  /** 被采纳的 AI 文本（已格式化） */
  content: string;
  /** fields 型阶段的可选字段映射（world/gold_finger/characters/outline/category） */
  fields?: Record<string, string>;
  /** 来源标记：adopt_ai（AI 助手）/ adopt_draw（抽卡方案） */
  source: 'adopt_ai' | 'adopt_draw';
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

export interface AdoptResult {
  /** 实际写入的字段（蓝图键或 stage fields 键）；空 = 没写进任何字段 */
  written: string[];
}

/** 刷新后旧数据只有格式化文本（key：value 逐行）时，从文本还原 fields */
export function parseFieldsFromText(content: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of (content || '').split('\n')) {
    const m = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*[：:]\s*(.+)$/);
    if (m && m[2].trim()) out[m[1]] = m[2].trim();
  }
  return out;
}

export function adoptAiResult({ project, stage, content, fields, source, autoSave }: AdoptInput): AdoptResult {
  const now = new Date().toISOString();
  // 最小 patch：只带本阶段，避免一键全部采纳时后一个 patch 用旧快照
  // 整包 stage_contents/ai_content 覆盖前一个阶段刚写的内容
  const patch: Partial<IncubationProject> = {
    ai_content: {
      [stage]: {
        ...project.ai_content[stage],
        accepted: content,
      },
    } as IncubationProject['ai_content'],
    user_versions: {
      [stage]: [
        ...(project.user_versions?.[stage] ?? []),
        { id: genVersionId(), source, content, created_at: now },
      ],
    } as IncubationProject['user_versions'],
  };
  const written: string[] = [];
  // fields 缺失（刷新后回退文本）时从文本解析，不再合并空对象报成功
  const effectiveFields =
    fields && Object.keys(fields).length > 0 ? fields : parseFieldsFromText(content);

  const isShort = project.blueprint?.story_length === 'short';
  if (stage === 'title') {
    const next = truncateTitle(content.replace(/[《》]/g, ''), isShort ? MAX_TITLE_SHORT : MAX_TITLE_LONG);
    patch.blueprint = { title: next } as IncubationProject['blueprint'];
    patch.stage_contents = {
      title: { ...project.stage_contents.title, draft: next },
    } as IncubationProject['stage_contents'];
    if (next) written.push('title');
  } else if (stage === 'intro') {
    const next = content.slice(0, isShort ? MAX_INTRO_SHORT : MAX_INTRO_LONG);
    patch.blueprint = (isShort
      ? { lead: next, intro: next }
      : { intro: next }) as IncubationProject['blueprint'];
    patch.stage_contents = {
      intro: { ...project.stage_contents.intro, draft: next },
    } as IncubationProject['stage_contents'];
    if (next.trim()) written.push('intro');
  } else if (stage === 'category') {
    const existing = project.stage_contents.category?.fields ?? {};
    const mergedFields = { ...existing, ...effectiveFields };
    const splitTokens = (raw?: string) =>
      (raw ?? '')
        .split(/[、，,/\s]+/)
        .map((s) => s.trim())
        .filter(Boolean);
    const parsedGenres = splitTokens(mergedFields.core_genres || mergedFields.genres);
    const parsedTags = splitTokens(mergedFields.key_tags || mergedFields.tags);
    const adoptChannel =
      mergedFields.channel === '男频' || mergedFields.channel === 'male'
        ? 'male'
        : mergedFields.channel === '女频' || mergedFields.channel === 'female'
          ? 'female'
          : '';
    const adoptCategory = (mergedFields.category || '').trim();
    patch.blueprint = {
      ...(parsedGenres.length > 0 ? { core_genres: parsedGenres.slice(0, 6) } : {}),
      ...(parsedTags.length > 0 ? { key_tags: parsedTags.slice(0, 8) } : {}),
      ...(!isShort && adoptChannel && !project.blueprint.channel ? { channel: adoptChannel as 'male' | 'female' } : {}),
      ...(adoptCategory && !project.blueprint.category
        ? {
            category: adoptCategory,
            genre: isShort
              ? `短篇-${adoptCategory}`
              : project.blueprint.genre || adoptCategory,
          }
        : {}),
    } as IncubationProject['blueprint'];
    patch.stage_contents = {
      category: {
        ...project.stage_contents.category,
        fields: mergedFields,
      },
    } as IncubationProject['stage_contents'];
    written.push(...Object.keys(effectiveFields).filter((k) => effectiveFields[k]?.trim()));
  } else {
    const existing = project.stage_contents[stage]?.fields ?? {};
    const merged = { ...existing, ...effectiveFields };
    patch.stage_contents = {
      [stage]: {
        ...project.stage_contents[stage],
        fields: merged,
        // 解析不出结构化字段时把全文落 draft 留痕，不假装写进了字段
        ...(Object.keys(effectiveFields).length === 0 && content.trim()
          ? { draft: content }
          : {}),
      },
    } as IncubationProject['stage_contents'];
    written.push(...Object.keys(effectiveFields).filter((k) => effectiveFields[k]?.trim()));
  }

  autoSave.schedule(patch, { flush: true });
  return { written };
}

/** 版本数量展示辅助（AI 版本历史） */
export function versionCount(project: IncubationProject, stage: IncubationStageKey): number {
  return project.ai_versions?.[stage]?.length ?? 0;
}

export { countTitleChars };
