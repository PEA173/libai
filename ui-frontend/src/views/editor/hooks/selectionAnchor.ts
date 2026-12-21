/**
 * selectionAnchor — 选区改写采纳的定位锚（正文安全 P0）
 *
 * 旧采纳逻辑的危险：采纳时优先拿「当前选区」替换，选区没了就全文搜
 * 第一处相同文字替换。锁定甲段后又选了乙段、等待期间选区挪走、原段
 * 被手改、相同句出现两次——都会把改写结果覆盖到另一段正文上。
 *
 * 新口径：发起改写时记下锚 = 位置 + 原文 + 前后文指纹 + 章节。
 * 采纳时先核原位置原文与指纹都没变；位置被前文编辑推移时，只接受
 * 「原文+指纹」在全文恰好命中一处；其余情况（原段已改/已删/多处
 * 相同分不清/已切章）一律拦截明示，绝不猜一处覆盖。
 */

export interface AnchorDoc {
  content: { size: number };
  textBetween: (from: number, to: number, separator?: string) => string;
  descendants: (cb: (node: any, pos: number) => boolean | void) => void;
}

export interface SelectionAnchor {
  from: number;
  to: number;
  /** 选中的原文（已 trim，与浮层展示口径一致） */
  text: string;
  /** 锚点前 16 字指纹（区分相同句的哪一处） */
  prefix: string;
  /** 锚点后 16 字指纹 */
  suffix: string;
  /** 发起改写时的章节 id（切章后采纳必须拦截） */
  chapterKey: string;
}

const CONTEXT_LEN = 16;

function contextOf(doc: AnchorDoc, from: number, to: number): { prefix: string; suffix: string } {
  const size = doc.content.size;
  const prefix = doc.textBetween(Math.max(0, from - 64), from, '\n').slice(-CONTEXT_LEN);
  const suffix = doc.textBetween(to, Math.min(size, to + 64), '\n').slice(0, CONTEXT_LEN);
  return { prefix, suffix };
}

function makeAnchor(doc: AnchorDoc, from: number, to: number, text: string, chapterKey: string): SelectionAnchor {
  return { from, to, text, ...contextOf(doc, from, to), chapterKey };
}

/** 全文找原文的全部出现处（单文本节点内；跨段/跨标记选区靠原位置核对，推移后拦截不猜） */
export function findTextOccurrences(doc: AnchorDoc, text: string): { from: number; to: number }[] {
  const hits: { from: number; to: number }[] = [];
  if (!text) return hits;
  doc.descendants((node, pos) => {
    if (node.isText && node.text) {
      let idx = node.text.indexOf(text);
      while (idx >= 0) {
        hits.push({ from: pos + idx, to: pos + idx + text.length });
        idx = node.text.indexOf(text, idx + 1);
      }
    }
    return true;
  });
  return hits;
}

/**
 * 发起改写时捕获锚。
 * range 是发起时的选区（普通选区或锁定段的选区）；range 处的原文与
 * selectedText 对得上才用它——锁定文本与当前选区不是同一段时，
 * 绝不能把当前选区的位置记到锁定文本头上。
 * range 对不上时退到全文唯一命中；多处相同/找不到返回 null，调用方
 * 应明示作者重新选中，不要带着猜的位置去生成再采纳。
 */
export function captureSelectionAnchor(
  doc: AnchorDoc,
  range: { from: number; to: number } | null,
  selectedText: string,
  chapterKey: string,
): SelectionAnchor | null {
  const text = (selectedText || '').trim();
  if (!text) return null;
  const size = doc.content.size;
  if (
    range && range.from < range.to && range.from >= 0 && range.to <= size &&
    doc.textBetween(range.from, range.to, ' ').trim() === text
  ) {
    return makeAnchor(doc, range.from, range.to, text, chapterKey);
  }
  const hits = findTextOccurrences(doc, text);
  if (hits.length === 1) return makeAnchor(doc, hits[0].from, hits[0].to, text, chapterKey);
  return null;
}

export type AnchorResolve =
  | { ok: true; from: number; to: number }
  | { ok: false; reason: 'chapter-changed' | 'changed' | 'ambiguous' };

/** 采纳前定位：核得准才给位置，核不准拦截（调用方明示，不许错段覆盖） */
export function resolveSelectionAnchor(
  doc: AnchorDoc,
  anchor: SelectionAnchor,
  currentChapterKey: string,
): AnchorResolve {
  if (anchor.chapterKey && currentChapterKey && anchor.chapterKey !== currentChapterKey) {
    return { ok: false, reason: 'chapter-changed' };
  }
  const size = doc.content.size;
  const contextMatches = (from: number, to: number) => {
    const ctx = contextOf(doc, from, to);
    return ctx.prefix === anchor.prefix && ctx.suffix === anchor.suffix;
  };
  // 原位置原文+指纹都没变：就是这一段（别处有相同句也不受影响）
  if (
    anchor.from < anchor.to && anchor.from >= 0 && anchor.to <= size &&
    doc.textBetween(anchor.from, anchor.to, ' ').trim() === anchor.text &&
    contextMatches(anchor.from, anchor.to)
  ) {
    return { ok: true, from: anchor.from, to: anchor.to };
  }
  // 位置被前文编辑推移：原文+指纹恰好命中一处才认
  const candidates = findTextOccurrences(doc, anchor.text)
    .filter((h) => contextMatches(h.from, h.to));
  if (candidates.length === 1) return { ok: true, from: candidates[0].from, to: candidates[0].to };
  if (candidates.length > 1) return { ok: false, reason: 'ambiguous' };
  return { ok: false, reason: 'changed' };
}

export const ANCHOR_BLOCK_MESSAGES: Record<'chapter-changed' | 'changed' | 'ambiguous', string> = {
  'chapter-changed': '已切换章节，这份改写结果对应的原选段不在本章，未写入正文。结果卡保留，可复制后回原章节处理。',
  changed: '原选段或它前后的正文在等待期间已被改动，为防覆盖错段，未写入正文。结果卡保留，可复制内容，或重新选中再改写。',
  ambiguous: '正文里有多处与原选段完全相同（含前后文），分不清是哪一处，未写入正文。结果卡保留，可复制内容，或重新选中再改写。',
};
