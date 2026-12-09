/**
 * insightSource - 「这个孵化项目是不是从多榜 AI 解读创建的」的唯一判据 + 报告读取口。
 *
 * 判据只认两处结构化证据（手动新建的项目命中不了）：
 *   1. ai_content.source_cards 里存在 ai_ideation 且 metadata.source_type === 'multi_board_insight'；
 *   2. ai_content.sources_text 以「【榜单 AI 解读报告」开头（兼容早期只写了文本的项目）。
 */
import type { IncubationProject } from '@/types/incubation';

export interface InsightSourceInfo {
  /** 是否来自多榜 AI 解读 */
  sourced: boolean;
  /** 报告正文（全文；调用方自行截断） */
  report: string;
  /** 报告对应样本本数（0 = 早期项目没记） */
  totalBooks: number;
  /** 参与榜单名（可能为空） */
  boards: string[];
}

export function readInsightSource(
  project: Pick<IncubationProject, 'ai_content'>,
): InsightSourceInfo {
  const ai = project.ai_content as Record<string, any> | undefined;
  const cards: any[] = Array.isArray(ai?.source_cards) ? ai!.source_cards : [];
  const card = cards.find(
    (c) => c?.type === 'ai_ideation' && c?.metadata?.source_type === 'multi_board_insight',
  );
  const report = String(ai?.sources_text ?? '').trim();
  return {
    sourced: Boolean(card) || report.startsWith('【榜单 AI 解读报告'),
    report,
    totalBooks: Number(card?.metadata?.total_books) || 0,
    boards: Array.isArray(card?.metadata?.boards) ? (card!.metadata.boards as string[]) : [],
  };
}
