/**
 * 展示文本截断（唯一实现，与后端 deconstruct_engine._clip_text 同规则）：
 * 在 limit 内回退到最后一个句末标点/换行，切在句边界并追加「…」；
 * 找不到句边界才硬切，截断必带「…」（审计实锤：storyline 摘要 slice(0,120)
 * 无省略号，半截句既不可感知也读不断句）。
 */

const CLIP_BREAK = /[。！？…；\n]/g;

export function clipWithEllipsis(text: unknown, limit: number): string {
  const s = String(text ?? '');
  if (s.length <= limit) return s;
  const head = s.slice(0, limit);
  let cut = 0;
  for (const m of head.matchAll(CLIP_BREAK)) {
    cut = m.index + m[0].length;
  }
  const base = cut > 0 ? head.slice(0, cut).replace(/\n+$/, '') : head;
  return `${base}…`;
}
