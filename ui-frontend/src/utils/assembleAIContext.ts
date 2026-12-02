/**
 * assembleAIContext — 组装 AI Chat 上下文
 *
 * 将 Canonical Store 数据转换为 AI Chat system prompt 注入内容。
 * 格式紧凑，控制 token 消耗。
 */

import type { CanonicalContext } from '../api/canonical';

export type { CanonicalContext };

/**
 * 从 Canonical Context 组装 AI 上下文字符串
 *
 * @param context - Canonical Store 数据
 * @param chapterNum - 当前章节号（用于过滤时间线）
 * @param maxChars - 最大字符数（默认 2000）
 * @returns 可注入 system prompt 的上下文字符串
 */
export function assembleAIContext(
  context: CanonicalContext | null,
  chapterNum?: number,
  maxChars: number = 2000
): string {
  if (!context) return '';

  const parts: string[] = [];

  // 0. 世界观与战力硬性公理（最高优先级，严防战力崩坏与脱节）
  const AXIOM_KEYWORDS = ['境界', '战力', '修为', '等级', '法则', '规则', '铁律', '禁忌', '天道'];
  const isAxiom = (s: { category?: string | null; name?: string; rules?: string | null }) => {
    const combined = `${s.category || ''} ${s.name || ''} ${s.rules || ''}`;
    return AXIOM_KEYWORDS.some(k => combined.includes(k));
  };

  const axiomSettings = (context.world_settings || []).filter(isAxiom);
  const generalSettings = (context.world_settings || []).filter(s => !isAxiom(s));

  if (axiomSettings.length > 0) {
    const axiomLines = axiomSettings.slice(0, 8).map(s => {
      const ruleText = s.rules ? ` [法则: ${s.rules.slice(0, 100)}]` : '';
      const desc = s.description ? ` (${s.description.slice(0, 80)})` : '';
      return `  - ★ [${s.category || '核心公理'}] ${s.name}${ruleText}${desc}`;
    });
    parts.push(`【本书绝对战力与世界观公理（严禁违背，等级不可颠倒）】\n${axiomLines.join('\n')}`);
  }

  // 1. 人物（关键）
  if (context.characters.length > 0) {
    const charLines = context.characters.slice(0, 20).map(c => {
      const aliases = c.analyzed_aliases?.length > 0
        ? ` (别名: ${c.analyzed_aliases.join(', ')})`
        : c.alias ? ` (别名: ${c.alias})` : '';
      const desc = c.description ? ` — ${c.description.slice(0, 50)}` : '';
      return `  - ${c.name}${aliases}${desc}`;
    });
    parts.push(`【人物】\n${charLines.join('\n')}`);
  }

  // 2. 关系（关键）
  if (context.relationships.length > 0) {
    const relLines = context.relationships.slice(0, 30).map(r => {
      const src = r.source_name || `#${r.source_character_id}`;
      const tgt = r.target_name || `#${r.target_character_id}`;
      return `  - ${src} → ${r.relation_type} → ${tgt}`;
    });
    parts.push(`【人物关系】\n${relLines.join('\n')}`);
  }

  // 3. 一般世界设定
  if (generalSettings.length > 0) {
    const settingLines = generalSettings.slice(0, 8).map(s => {
      const ruleText = s.rules ? ` [规则: ${s.rules.slice(0, 60)}]` : '';
      const desc = s.description ? ` — ${s.description.slice(0, 60)}` : '';
      return `  - [${s.category || '设定'}] ${s.name}${ruleText}${desc}`;
    });
    parts.push(`【世界设定】\n${settingLines.join('\n')}`);
  }

  // 4. 世界实体（势力、地点等）
  if (context.world_entities.length > 0) {
    const entityLines = context.world_entities.slice(0, 15).map(e => {
      const desc = e.summary ? ` — ${e.summary.slice(0, 60)}` : '';
      return `  - [${e.entity_type}] ${e.name}${desc}`;
    });
    parts.push(`【世界实体】\n${entityLines.join('\n')}`);
  }

  // 5. 时间线（过滤到当前章节）
  let timeline = context.timeline;
  if (chapterNum !== undefined) {
    timeline = timeline.filter(t => {
      if (!t.chapter) return true;
      const ch = parseInt(t.chapter, 10);
      return !isNaN(ch) && ch <= chapterNum;
    });
  }
  if (timeline.length > 0) {
    const timeLines = timeline.slice(-20).map(t => {  // 最近 20 条
      const ch = t.chapter ? `[第${t.chapter}章]` : '';
      return `  - ${ch} ${t.title}`;
    });
    parts.push(`【时间线】\n${timeLines.join('\n')}`);
  }

  // 6. 冲突
  if (context.conflicts.length > 0) {
    const conflictLines = context.conflicts.slice(0, 10).map(c => {
      return `  - [${c.severity}] ${c.description}`;
    });
    parts.push(`【设定冲突】\n${conflictLines.join('\n')}`);
  }

  // 组装并截断
  const result = parts.join('\n\n');
  if (result.length > maxChars) {
    return result.slice(0, maxChars) + '\n...(已截断)';
  }
  return result;
}

/**
 * 为 AI Chat 组装完整的 system prompt
 *
 * @param basePrompt - 基础 system prompt（含章节信息）
 * @param context - Canonical Store 数据
 * @param chapterNum - 当前章节号
 * @returns 完整的 system prompt
 */
export function buildAISystemPrompt(
  basePrompt: string,
  context: CanonicalContext | null,
  chapterNum?: number
): string {
  const canonicalContext = assembleAIContext(context, chapterNum, 2000);
  if (!canonicalContext) return basePrompt;

  return `${basePrompt}

以下是当前小说的创作上下文（人物、关系、世界设定、时间线等），请在回复中参考：

${canonicalContext}

请基于以上上下文进行创作，确保人物性格一致、关系准确、严格遵守战力境界与世界公理，严禁颠倒等级或擅自发明违反战力公理的能力。`;
}
