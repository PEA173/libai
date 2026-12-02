/**
 * 双流派融合②③：AI 改动的前后对比（支持中文分句 diff 与 Git 风格逐字 diff）
 *
 * 1. 默认分句 diff：按标点分句后做句子级 LCS，宏观呈现哪些句子被替换；
 * 2. 逐字精细 diff（charLevel: true）：基于 diffChars 实现字符级精细高亮，
 *    解决 G-16 历史版本时光机中“改动几个字却整段整句标红标绿”的阅读疲劳问题。
 */
import { diffChars } from 'diff';

export type DiffOp = 'same' | 'del' | 'add';

export interface DiffSegment {
  op: DiffOp;
  text: string;
}

export interface DiffOptions {
  /** 是否开启字符级精细对比（Git / IDE 风格逐字增删高亮） */
  charLevel?: boolean;
}

/** 按中文标点/换行切句（保留标点本身） */
export function splitSentences(text: string): string[] {
  if (!text) return [];
  const parts = text.split(/(?<=[。！？；\n！？…])/);
  return parts.filter((s) => s.length > 0);
}

/** 句子级 LCS：返回成对的下标匹配 */
function lcsPairs(a: string[], b: string[]): Array<[number, number]> {
  const n = a.length;
  const m = b.length;
  // 文本量级：分句后通常 < 100 句，O(n*m) 完全可接受
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = 1; i <= n; i++) {
    for (let j = 1; j <= m; j++) {
      dp[i][j] = a[i - 1].trim() === b[j - 1].trim()
        ? dp[i - 1][j - 1] + 1
        : Math.max(dp[i - 1][j], dp[i][j - 1]);
    }
  }
  const pairs: Array<[number, number]> = [];
  let i = n;
  let j = m;
  while (i > 0 && j > 0) {
    if (a[i - 1].trim() === b[j - 1].trim()) {
      pairs.push([i - 1, j - 1]);
      i--;
      j--;
    } else if (dp[i - 1][j] >= dp[i][j - 1]) {
      i--;
    } else {
      j--;
    }
  }
  return pairs.reverse();
}

/**
 * 生成 before → after 的分段 diff。
 * 支持传入 { charLevel: true } 开启字符级精细比对（Git 逐字增删高亮）。
 */
export function diffSegments(before: string, after: string, options?: DiffOptions): DiffSegment[] {
  if (before === after) return before ? [{ op: 'same', text: before }] : [];
  if (!before) return [{ op: 'add', text: after }];
  if (!after) return [{ op: 'del', text: before }];

  // 逐字模式：对标专业版本控制系统，精准呈现每一个字词的增删
  if (options?.charLevel) {
    const rawDiffs = diffChars(before, after);
    const result: DiffSegment[] = [];
    for (const part of rawDiffs) {
      if (!part.value) continue;
      const op: DiffOp = part.added ? 'add' : part.removed ? 'del' : 'same';
      const last = result[result.length - 1];
      if (last && last.op === op) {
        last.text += part.value;
      } else {
        result.push({ op, text: part.value });
      }
    }
    return result;
  }

  const a = splitSentences(before);
  const b = splitSentences(after);
  // 分句失败（比如一整段没有标点）时退化成整段替换
  if (a.length <= 1 && b.length <= 1) {
    return [{ op: 'del', text: before }, { op: 'add', text: after }];
  }

  const pairs = lcsPairs(a, b);
  const out: DiffSegment[] = [];
  let ai = 0;
  let bi = 0;
  const push = (op: DiffOp, text: string) => {
    if (!text) return;
    const last = out[out.length - 1];
    if (last && last.op === op) last.text += text;
    else out.push({ op, text });
  };
  for (const [pa, pb] of pairs) {
    while (ai < pa) push('del', a[ai++]);
    while (bi < pb) push('add', b[bi++]);
    push('same', a[pa]);
    ai = pa + 1;
    bi = pb + 1;
  }
  while (ai < a.length) push('del', a[ai++]);
  while (bi < b.length) push('add', b[bi++]);
  return out;
}

/** 改动量摘要：新增/删除了多少字（给 UI 一句话用） */
export function diffStats(before: string, after: string, options?: DiffOptions): { added: number; removed: number } {
  let added = 0;
  let removed = 0;
  for (const seg of diffSegments(before, after, options)) {
    if (seg.op === 'add') added += seg.text.length;
    if (seg.op === 'del') removed += seg.text.length;
  }
  return { added, removed };
}
