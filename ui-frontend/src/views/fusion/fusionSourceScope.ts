/** 百书熔炉：技能筛选与章节读取范围的纯逻辑（便于回归测试）。 */

import type { BackendSkill } from '@/api/skill';

export const FUSION_DEFAULT_CHAPTERS = 5;
export const FUSION_MAX_CHAPTERS = 100;
/** 单轮直喂阈值（5 万字）：≤5 万字全文直喂；>5 万字自动走「方案 2 分批提炼 + 方案 4 原文落库按需翻书」，防止单轮超长上下文触发首字 75s 超时，同时支持无总字数上限。 */
export const FUSION_TEXT_BUDGET = 50_000;

const FUSION_SKILL_CATEGORIES = new Set(['拆书与熔书', '角色与方法论', '剧情与改编']);
const FUSION_SKILL_ID_RE = /^(?:melt_|deconstruct|decon_|originality|fusion_|plot_|character_|world_|method_|chapter_summary|continuation|rhythm_pacing|adapt$|dialogue_generator)/i;

/** 熔炉只挂与“拆书→融合→剧情/人物/世界观”直接相关的技能。 */
export function isFusionCreationSkill(s: BackendSkill): boolean {
  if (s.archived || s.active === false || s.tier === 'system') return false;
  // 自定义/学习技能是作者自己的工作流，不替用户隐藏。
  if (s.origin === 'mine' || s.origin === 'learned' || s.type === 'curator' || s.type === 'gepa') {
    return true;
  }
  if (s.category) return FUSION_SKILL_CATEGORIES.has(s.category);
  return FUSION_SKILL_ID_RE.test(String(s.id || ''));
}

export function normalizeChapterRange(start: number, end: number, total?: number | null) {
  const safeStart = Number.isFinite(start) ? Math.max(1, Math.floor(start)) : 1;
  let safeEnd = Number.isFinite(end) ? Math.floor(end) : safeStart + FUSION_DEFAULT_CHAPTERS - 1;
  if (total && total > 0) safeEnd = Math.min(safeEnd, total);
  safeEnd = Math.max(safeStart, safeEnd);
  return {
    start: safeStart,
    end: safeEnd,
    count: safeEnd - safeStart + 1,
    invalid: safeEnd < safeStart || safeEnd - safeStart + 1 > FUSION_MAX_CHAPTERS,
  };
}

export interface FusionChapterPayload {
  bookId: string;
  title: string;
  start: number;
  end: number;
  text: string;
  missing: number[];
  truncated: number[];
}

export function buildFusionChapterAttachments(
  chapters: FusionChapterPayload[],
  budget = FUSION_TEXT_BUDGET,
): { blocks: Array<{ name: string; content: string }>; chars: number; overBudget: boolean } {
  const blocks: Array<{ name: string; content: string }> = [];
  let chars = 0;
  let overBudget = false;
  for (const item of chapters) {
    const header = `《${item.title}》第 ${item.start}-${item.end} 章（实际读取 ${item.text.length} 字）`;
    if (item.missing.length > 0) {
      overBudget = true;
    }
    if (chars + item.text.length > budget) {
      overBudget = true;
      continue;
    }
    chars += item.text.length;
    const notes = [
      item.missing.length ? `未获取章节：${item.missing.join(',')}` : '',
      item.truncated.length ? `受限/残章：${item.truncated.join(',')}，不得当作完整章节` : '',
    ].filter(Boolean).join('\n');
    blocks.push({
      name: `${item.title}-第${item.start}-${item.end}章.txt`,
      content: `${header}${notes ? `\n${notes}` : ''}\n\n${item.text}`,
    });
  }
  return { blocks, chars, overBudget };
}

/** 章节 ID 保持平台前缀；只有纯番茄 ID 才允许剥 fanqie_。 */
export function fusionNovelId(rawId: string, platform?: string): string {
  const id = String(rawId || '').trim();
  const p = String(platform || '').toLowerCase();
  if ((!p || p === 'fanqie') && id.startsWith('fanqie_')) return id.slice('fanqie_'.length);
  return id;
}
