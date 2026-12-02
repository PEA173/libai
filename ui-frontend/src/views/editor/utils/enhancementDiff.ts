/**
 * P0-4 AI 增强策略系统：Segment Diff 纯函数（可单测，无 React 依赖）。
 *
 * 规格（v2 冻结修正 #4）：词/字符级 Diff 仅用于展示；采纳单位是 Semantic
 * Segment（段落，满足「防止半截句」要求）。锁定段（🔒）强制不采纳。
 *
 * 采用模型：
 * - equal（段被修改）：默认不采纳（输出原段），用户勾选后输出修订段；
 * - added（AI 新增段）：默认不采纳（丢弃），勾选后保留；
 * - removed（AI 删段）：默认不采纳（保留原段），勾选后删除；
 * - 含锁定文本的段：任何情况下强制输出原段（P0-4-A）。
 */
import { diffArrays, diffChars } from 'diff';
import type { DiffResult, ParagraphDiffOp } from '../enhancementTypes';

/** 规范化：去空白，用于锁定判定与文本比较 */
export function normalizeText(text: string): string {
  return text.replace(/\s+/g, '');
}

/** 语义段切分：按换行切段落（过滤空段） */
export function splitParagraphs(text: string): string[] {
  return String(text || '')
    .split(/\r?\n+/)
    .map((p) => p.trim())
    .filter((p) => p.length > 0);
}

/** 句切分：按 。！？…； 切分（引号内不切），返回含结尾标点的句子 */
export function splitSentences(text: string): string[] {
  const sentences: string[] = [];
  let buf = '';
  let quote = false;
  for (const ch of String(text || '')) {
    buf += ch;
    if (ch === '"' || ch === '\u201c' || ch === '\u2018' || ch === '\u300c') quote = !quote;
    if (!quote && '。！？…；!?;'.includes(ch)) {
      sentences.push(buf.trim());
      buf = '';
    }
  }
  if (buf.trim()) sentences.push(buf.trim());
  return sentences;
}

/** 段落是否包含任一（去空白后的）锁定文本 */
function paragraphContainsLocked(paragraph: string, lockedTexts: string[]): boolean {
  const normalized = normalizeText(paragraph);
  if (!normalized) return false;
  return lockedTexts.some((t) => {
    const nt = normalizeText(t);
    return nt.length > 0 && normalized.includes(nt);
  });
}

/**
 * 计算段落级 Diff（含段内字符级展示差异与 🔒 标记）。
 *
 * diffArrays 将「修改段」输出为 removed+added 相邻块；这里把 1:1 的相邻
 * removed→added 对合并为「修改段」（equal），多余 removed = AI 删除段，
 * 多余 added = AI 新增段——保证采纳单位是完整语义段。
 * @param lockedTexts 作者锁定文本列表（来自策略 locked_spans）
 */
export function computeDiff(original: string, revised: string, lockedTexts: string[] = []): DiffResult {
  const origParas = splitParagraphs(original);
  const revParas = splitParagraphs(revised);
  const locked = lockedTexts.filter((t) => normalizeText(t).length > 0);

  const rawOps = diffArrays(origParas, revParas);
  const ops: ParagraphDiffOp[] = [];
  let revIndex = 0;

  const pushAdded = (text: string) => {
    ops.push({ type: 'added', revIndex: revIndex++, revText: text, locked: paragraphContainsLocked(text, locked) });
  };
  const pushRemoved = (text: string) => {
    ops.push({ type: 'removed', revIndex, origText: text });
  };
  const pushModify = (origText: string, revText: string) => {
    const lockedFlag = paragraphContainsLocked(revText, locked) || paragraphContainsLocked(origText, locked);
    ops.push({
      type: 'equal',
      revIndex: revIndex++,
      origText,
      revText,
      locked: lockedFlag,
      charOps: origText === revText ? undefined : diffChars(origText, revText),
    });
  };

  // 缓冲待配对的 removed 块（与后续 added 块做 1:1 合并）
  let pendingRemoved: string[] = [];
  for (const op of rawOps) {
    const chunk = Array.isArray(op.value) ? op.value : [String(op.value)];

    if (op.removed) {
      pendingRemoved.push(...chunk);
      continue;
    }
    if (op.added) {
      if (pendingRemoved.length > 0) {
        // removed+added 1:1 配对 → 修改段（多余 removed 归为删除段）
        const pairCount = Math.min(pendingRemoved.length, chunk.length);
        for (let i = 0; i < pairCount; i += 1) {
          pushModify(pendingRemoved.shift()!, chunk[i]);
        }
        for (let i = pairCount; i < chunk.length; i += 1) pushAdded(chunk[i]);
      } else {
        for (const text of chunk) pushAdded(text);
      }
      continue;
    }
    // 完全相同的段（equal）：先冲刷未配对的 removed
    for (const text of pendingRemoved) pushRemoved(text);
    pendingRemoved = [];
    for (const text of chunk) pushModify(text, text);
  }
  for (const text of pendingRemoved) pushRemoved(text);

  return {
    ops,
    unchanged: !ops.some((o) => o.type !== 'equal' || (o.charOps && o.charOps.length > 0)),
  };
}

/**
 * 按采纳决策合成最终文本。
 * @param ops computeDiff 结果
 * @param adopted revIndex → 是否采纳（默认 false：只采明确勾选的段）
 * @returns 合成后的正文（纯文本，段落以 \n 连接）
 */
export function rebuildText(ops: ParagraphDiffOp[], adopted: Map<number, boolean> = new Map()): string {
  const parts: string[] = [];
  for (const op of ops) {
    if (op.locked) {
      // 🔒 锁定段强制输出原段（P0-4-A 最高门）
      if (op.origText) parts.push(op.origText);
      continue;
    }
    const take = adopted.get(op.revIndex) ?? false;
    if (op.type === 'removed') {
      if (!take && op.origText) parts.push(op.origText);
      continue;
    }
    if (op.type === 'added') {
      if (take && op.revText) parts.push(op.revText);
      continue;
    }
    // equal
    parts.push(take && op.revText ? op.revText : op.origText ?? '');
  }
  return parts.join('\n');
}

/** 全部采纳（跳过锁定段）：输出修订文本 */
export function acceptAllText(ops: ParagraphDiffOp[]): string {
  const adopted = new Map<number, boolean>();
  for (const op of ops) {
    if (!op.locked && (op.type === 'added' || op.type === 'equal')) adopted.set(op.revIndex, true);
  }
  // removed 采纳 = 删除；其余解锁 adopted 为 true
  return ops
    .map((op) => {
      if (op.locked) return op.origText ?? '';
      if (op.type === 'removed') return '';
      if (op.type === 'added') return op.revText ?? '';
      return adopted.get(op.revIndex) ? op.revText ?? '' : op.origText ?? '';
    })
    .join('\n');
}

/** 默认展示的采纳决策：全部不采纳（仅看差异） */
export function defaultAdoptedMap(ops: ParagraphDiffOp[]): Map<number, boolean> {
  return new Map(ops.map((op) => [op.revIndex, false]));
}