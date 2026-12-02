import type { CitationReport } from '../GlobalAIAssistant.types';
import { citationMissingHint, citationMoreHint } from '@/design-system/copy/plainCopy';

/**
 * C-12（T-400）：回答下方那一行「引用没找到」的**纯函数**（可单测，不碰 DOM）。
 *
 * 数据只来自后端 done.citations（后端逐条回查得出的结论）；前端不自己判断
 * 路径存不存在、不自己猜 URL 通不通 —— 那是后端干的活，重算一遍只会造出第二份真相。
 * 这里只做三件事：合并两个「查不到」清单、截断到 3 条、拼一句中性文案。
 */
export const CITATION_LIST_LIMIT = 3;
/** 引用在文案里用反引号括起来（等宽、易一眼看出是路径） */
const TICK = '`';

export interface CitationGap {
  /** 查不到的引用总数（缺失 + 不可达，去空后） */
  count: number;
  /** 界面上实际列出来的（最多 3 条） */
  listed: string[];
  /** 还有多少条没列出来 */
  more: number;
}

/** 后端结论 ⇒ 渲染模型；一条都没查不到 ⇒ null（那一行根本不渲染）。 */
export function citationGap(report?: CitationReport | null): CitationGap | null {
  if (!report) return null;
  const pick = (list?: string[]) =>
    Array.isArray(list) ? list.filter((v) => typeof v === 'string' && v.trim() !== '') : [];
  const bad = [...pick(report.missing), ...pick(report.unreachable)];
  if (bad.length === 0) return null;
  const listed = bad.slice(0, CITATION_LIST_LIMIT);
  return { count: bad.length, listed, more: Math.max(0, bad.length - listed.length) };
}

/**
 * 文案：「这条回答里有 1 处引用没找到：`backend\ags\agents.md`」
 * 多出来的写成「…，还有 2 条」。中性陈述，不评价模型。
 */
export function citationGapText(gap: CitationGap): string {
  const items = gap.listed.map((v) => TICK + v + TICK).join('、');
  const tail = gap.more > 0 ? '，' + citationMoreHint(gap.more) : '';
  return citationMissingHint(gap.count) + items + tail;
}
