/* ========================================
 * rankByName — 三个入口（命令面板 / 斜杠菜单 / 全局助手 / 菜单）共用的唯一排序器
 *
 * 出处：本体 ui-primitives/src/rank-by-name.ts:70-93（决策记录
 * .agents/notes/archived/feature/2026-08-04-web-slash-command-fuzzy-discovery.md）。
 * 本文件是那份打分的忠实移植 + 两处我们自己的扩展：
 *   1. 候选可带 path / aliases 这类次级键（本体只有 name + label）；
 *   2. 额外返回命中区间，供统一高亮组件用（本体不返回区间）。
 *
 * 打分模型（照抄本体，顺序不可调）：
 *   前缀命中 > 有序子序列对齐分 > 源序（目录/常量序）
 *
 * 为什么不是「子串包含」：T-474 之前三个入口各自 includes / startsWith，
 * 于是同一份候选在三个地方排出三种顺序；而且「AI 写作工作台」搜「写作」时
 * 斜杠菜单用 startsWith 直接搜不到。
 * ======================================== */

import { searchHit } from './pinyinSearch';

/** 高亮区间：`start` 含、`end` 不含（与 String.prototype.slice 一致） */
export interface TextRange {
  readonly start: number;
  readonly end: number;
}

/** 参与排序的最小候选形状。只有 name 是必需的。 */
export interface RankCandidate {
  readonly name: string;
  /** 第二检索键（本体的 label：本地化标题）。 */
  readonly label?: string;
  /** 次级键：路径。只在 name/label 完全没命中时兜底。 */
  readonly path?: string;
  /** 次级键：别名 / 说明文案。只在 name/label 完全没命中时兜底。 */
  readonly aliases?: readonly string[];
}

/** 命中落在哪个键上——调用方据此决定高亮哪一段文本。 */
export type MatchField = 'name' | 'label' | 'path' | 'alias';

/** 三档命中等级，对应「前缀 > 子序列 > 兜底」。 */
export type MatchTier = 'prefix' | 'subsequence' | 'fallback';

export interface RankedMatch<T> {
  readonly item: T;
  /** 源序下标：同分时按它稳定排序，这就是「目录/常量序兜底」。 */
  readonly index: number;
  readonly tier: MatchTier;
  readonly score: number;
  readonly field: MatchField;
  /** 命中区间，下标属于 `field` 对应的那个原始字符串。 */
  readonly ranges: readonly TextRange[];
}

const TIER_RANK: Record<MatchTier, number> = { prefix: 2, subsequence: 1, fallback: 0 };

/** 本体 boundaryBonus：词首与分隔符边界加权（- 与 _，与本体一致，不外扩）。 */
function boundaryBonus(name: string, index: number): number {
  return index === 0 || name.charAt(index - 1) === '-' || name.charAt(index - 1) === '_' ? 8 : 0;
}

/**
 * 有序子序列的最强对齐分，O(name × query)。逐字照搬本体。
 * 边界与相邻命中加权，跳过与前置字符扣分。query 不是子序列时返回 undefined。
 */
function alignmentScore(name: string, query: string): number | undefined {
  if (query.length > name.length) return undefined;
  const noMatch = Number.NEGATIVE_INFINITY;
  let previous = Array<number>(name.length).fill(noMatch);
  for (let index = 0; index < name.length; index++) {
    if (name.charAt(index) === query.charAt(0)) previous[index] = 1 + boundaryBonus(name, index) - index;
  }
  for (let queryIndex = 1; queryIndex < query.length; queryIndex++) {
    const current = Array<number>(name.length).fill(noMatch);
    let left = noMatch;
    let leftLeft = noMatch;
    let bestGapped = noMatch;
    for (const [index, prior] of previous.entries()) {
      if (leftLeft !== noMatch) bestGapped = Math.max(bestGapped, leftLeft + index - 2);
      if (name.charAt(index) === query.charAt(queryIndex)) {
        const bonus = 1 + boundaryBonus(name, index);
        let score = noMatch;
        if (left !== noMatch) score = left + bonus + 4;
        if (bestGapped !== noMatch) score = Math.max(score, bestGapped + bonus + 1 - index);
        current[index] = score;
      }
      leftLeft = left;
      left = prior;
    }
    previous = current;
  }
  let best = noMatch;
  for (const score of previous) best = Math.max(best, score);
  return best === noMatch ? undefined : best;
}

/**
 * 高亮用的贪心区间：从前往后取第一个可用的命中位置。
 * 打分用上面的 DP（最优对齐），高亮用这里的贪心（位置一定落在原串上）——
 * 两者对「连续 / 分散」的判断一致，只是 DP 可能选到另一个同样合法的对齐。
 */
export function subsequenceRanges(text: string, query: string): TextRange[] | undefined {
  if (query === '') return [{ start: 0, end: 0 }];
  const ranges: TextRange[] = [];
  let cursor = 0;
  for (const ch of query) {
    const at = text.indexOf(ch, cursor);
    if (at < 0) return undefined;
    ranges.push({ start: at, end: at + 1 });
    cursor = at + 1;
  }
  return mergeRanges(ranges);
}

/** 相邻区间合并成一段（高亮渲染少几个节点，断言也更好读）。 */
export function mergeRanges(ranges: readonly TextRange[]): TextRange[] {
  const sorted = [...ranges].sort((a, b) => a.start - b.start);
  const out: TextRange[] = [];
  for (const range of sorted) {
    const last = out[out.length - 1];
    if (last && range.start <= last.end) {
      out[out.length - 1] = { start: last.start, end: Math.max(last.end, range.end) };
    } else {
      out.push({ start: range.start, end: range.end });
    }
  }
  return out;
}

interface KeyHit {
  readonly field: MatchField;
  readonly tier: MatchTier;
  readonly score: number;
  readonly text: string;
  /** 拼音命中时自带原文区间（子序列高亮对拼音不成立） */
  readonly ranges?: readonly TextRange[];
}

/** 主键（name / label）：前缀或有序子序列；次级键（path / aliases）：只兜底。 */
function keysOf(item: RankCandidate): { primary: Array<[MatchField, string]>; secondary: Array<[MatchField, string]> } {
  const primary: Array<[MatchField, string]> = [['name', item.name]];
  if (item.label !== undefined) primary.push(['label', item.label]);
  const secondary: Array<[MatchField, string]> = [];
  if (item.path !== undefined) secondary.push(['path', item.path]);
  for (const alias of item.aliases ?? []) secondary.push(['alias', alias]);
  return { primary, secondary };
}

function hitFor(text: string, query: string, field: MatchField, tier: MatchTier): KeyHit | undefined {
  const lower = text.toLowerCase();
  const score = alignmentScore(lower, query);
  if (score !== undefined) {
    const prefix = tier === 'fallback' ? false : lower.startsWith(query);
    return { field, tier: prefix ? 'prefix' : tier, score, text };
  }
  // 拼音兜底（2026-12-22 用户要求）：全拼/首字母命中中文标题，
  // 档位与子序列同级、分数略低，保证原样命中永远排前面。
  const py = searchHit(text, query);
  if (py && py.kind !== 'exact') {
    return { field, tier, score: py.score - 100, text, ranges: py.ranges };
  }
  return undefined;
}

function better(left: KeyHit | undefined, right: KeyHit): boolean {
  if (!left) return true;
  if (TIER_RANK[right.tier] !== TIER_RANK[left.tier]) return TIER_RANK[right.tier] > TIER_RANK[left.tier];
  return right.score > left.score;
}

/**
 * 按菜单查询串排候选。
 *
 * @param items   源序候选（宿主目录在前、客户端贡献在后，或常量序）
 * @param rawQuery 触发符之后输入的文字；空串 ⇒ 原样返回（分区策展序 / 常量序不动）
 * @returns 命中项：前缀档在前，其次子序列档，其次只命中次级键的兜底档；
 *          同档内按对齐分降序，同分按源序。未命中项被丢弃。
 */
export function rankByName<T extends RankCandidate>(items: readonly T[], rawQuery: string): RankedMatch<T>[] {
  const query = rawQuery.trim().toLowerCase();
  if (query === '') {
    return items.map((item, index) => ({
      item,
      index,
      tier: 'fallback' as const,
      score: 0,
      field: 'name' as const,
      ranges: [] as TextRange[],
    }));
  }
  const ranked: Array<RankedMatch<T>> = [];
  items.forEach((item, index) => {
    const { primary, secondary } = keysOf(item);
    let best: KeyHit | undefined;
    for (const [field, text] of primary) {
      const hit = hitFor(text, query, field, 'subsequence');
      if (hit && better(best, hit)) best = hit;
    }
    if (!best) {
      for (const [field, text] of secondary) {
        const hit = hitFor(text, query, field, 'fallback');
        if (hit && better(best, hit)) best = hit;
      }
    }
    if (!best) return;
    const lower = best.text.toLowerCase();
    const ranges: TextRange[] = best.ranges
      ? [...best.ranges]
      : best.tier === 'prefix'
        ? [{ start: 0, end: query.length }]
        : subsequenceRanges(lower, query) ?? [];
    ranked.push({ item, index, tier: best.tier, score: best.score, field: best.field, ranges });
  });
  ranked.sort(
    (left, right) =>
      TIER_RANK[right.tier] - TIER_RANK[left.tier] ||
      right.score - left.score ||
      left.index - right.index,
  );
  return ranked;
}
