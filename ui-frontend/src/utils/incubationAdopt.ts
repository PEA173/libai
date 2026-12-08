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

export function adoptAiResult({ project, stage, content, fields, source, autoSave }: AdoptInput): void {
  const now = new Date().toISOString();
  const patch: Partial<IncubationProject> = {
    ai_content: {
      ...project.ai_content,
      [stage]: {
        ...project.ai_content[stage],
        accepted: content,
      },
    },
    user_versions: {
      ...project.user_versions,
      [stage]: [
        ...(project.user_versions?.[stage] ?? []),
        { id: genVersionId(), source, content, created_at: now },
      ],
    },
  };

  const isShort = project.blueprint?.story_length === 'short';
  if (stage === 'title') {
    const next = truncateTitle(content.replace(/[《》]/g, ''), isShort ? MAX_TITLE_SHORT : MAX_TITLE_LONG);
    patch.blueprint = { ...project.blueprint, title: next };
    patch.stage_contents = {
      ...project.stage_contents,
      title: { ...project.stage_contents.title, draft: next },
    };
  } else if (stage === 'intro') {
    const next = content.slice(0, isShort ? MAX_INTRO_SHORT : MAX_INTRO_LONG);
    patch.blueprint = isShort
      ? { ...project.blueprint, lead: next, intro: next }
      : { ...project.blueprint, intro: next };
    patch.stage_contents = {
      ...project.stage_contents,
      intro: { ...project.stage_contents.intro, draft: next },
    };
  } else if (stage === 'category') {
    const existing = project.stage_contents.category?.fields ?? {};
    const mergedFields = { ...existing, ...(fields ?? {}) };
    const splitTokens = (raw?: string) =>
      (raw ?? '')
        .split(/[、，,/\s]+/)
        .map((s) => s.trim())
        .filter(Boolean);
    const parsedGenres = splitTokens(mergedFields.core_genres);
    const parsedTags = splitTokens(mergedFields.key_tags);
    patch.blueprint = {
      ...project.blueprint,
      ...(parsedGenres.length > 0 ? { core_genres: parsedGenres.slice(0, 2) } : {}),
      ...(parsedTags.length > 0 ? { key_tags: parsedTags.slice(0, 3) } : {}),
    };
    patch.stage_contents = {
      ...project.stage_contents,
      category: {
        ...project.stage_contents.category,
        fields: mergedFields,
      },
    };
  } else {
    const existing = project.stage_contents[stage]?.fields ?? {};
    patch.stage_contents = {
      ...project.stage_contents,
      [stage]: {
        ...project.stage_contents[stage],
        fields: { ...existing, ...(fields ?? {}) },
      },
    };
  }

  autoSave.schedule(patch, { flush: true });
}

/** 版本数量展示辅助（AI 版本历史） */
export function versionCount(project: IncubationProject, stage: IncubationStageKey): number {
  return project.ai_versions?.[stage]?.length ?? 0;
}

export { countTitleChars };
