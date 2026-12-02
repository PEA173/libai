/**
 * V28: 书名/简介撞梗检测（0 token 机械版）
 *
 * 背景（《末日供应商》事故复盘）：孵化作品《末日供应商：我卖方案给全小区》
 * 是素材书《末日生存方案供应商》（板面王仔，番茄 155 万字在榜）+《我们小区又穿越了》
 * 的表层拼贴——素材库就躺在旁边，生成与采纳全程零比对零警告。
 *
 * 方法：字符二元组（bigram）Dice 相似度 + 长片段包含加成。机械、可复算、可解释——
 * 抓文字级撞梗（书名换字/简介改写）；概念级撞梗（取功能不取表层）由 LLM 链路判别，
 * 不在本工具职责内，别指望它能抓所有情况。
 *
 * 阈值依据：实测「末日供应商我卖方案给全小区」vs「末日生存方案供应商」
 * bigram Dice = 0.40（含 4 字连续片段加成后达标）——书名阈值取 0.38 能拦住
 * 这类换字高仿，同时对正常书名（如《我们小区又穿越了》，Dice≈0.11）零误伤。
 */
export interface ClashHit {
  /** 素材卡书名 */
  bookTitle: string;
  /** 相似度 0-1（含加成） */
  sim: number;
  /** 撞的位置：书名 / 简介 */
  kind: 'title' | 'intro';
}

const PUNCT_RE = /[《》【】\s：:，,。.!！?？…·—\-「」『』"'"'（）()]/g;

const bigrams = (s: string): Set<string> => {
  const t = (s || '').replace(PUNCT_RE, '');
  const set = new Set<string>();
  for (let i = 0; i < t.length - 1; i++) set.add(t.slice(i, i + 2));
  return set;
};

const dice = (a: Set<string>, b: Set<string>): number => {
  if (!a.size || !b.size) return 0;
  let inter = 0;
  a.forEach((x) => {
    if (b.has(x)) inter += 1;
  });
  return (2 * inter) / (a.size + b.size);
};

/** clean 中是否存在 ≥minLen 的连续片段出现在 s 里（换字高仿的强信号） */
const hasLongCommonRun = (clean: string, s: string, minLen: number): boolean => {
  for (let i = 0; i + minLen <= clean.length; i++) {
    if (s.includes(clean.slice(i, i + minLen))) return true;
  }
  return false;
};

/**
 * 检测 text 与素材卡（扫榜卡/拆书卡）的书名、简介是否高度相似。
 * 返回按相似度降序的命中列表（每张卡只报一次）；空数组 = 未检出。
 */
export function checkClash(text: string, cards: any[]): ClashHit[] {
  const clean = (text || '').replace(PUNCT_RE, '');
  if (clean.length < 4) return [];
  const isTitle = clean.length <= 30;
  const mine = bigrams(clean);
  const hits: ClashHit[] = [];

  for (const c of cards || []) {
    if (c?.type !== 'ranking' && c?.type !== 'book_analysis') continue;
    const bookTitle = String(c.book_title ?? c.title ?? '').trim();
    const desc = String(c.description ?? '').trim();
    if (!bookTitle && !desc) continue;

    const candidates: Array<{ kind: 'title' | 'intro'; s: string; th: number }> = [];
    if (bookTitle) candidates.push({ kind: 'title', s: bookTitle, th: isTitle ? 0.38 : 0.5 });
    if (desc) candidates.push({ kind: 'intro', s: desc, th: isTitle ? 0.5 : 0.45 });

    for (const cand of candidates) {
      const other = bigrams(cand.s);
      let sim = dice(mine, other);
      // 包含加成：4 字以上连续片段出现在对方文本 → 强信号。
      // 必须是**加成**（与后端 incubate_prose_quality、commercial_benchmark 同一把尺），
      // 不能写成 Math.max(sim, 0.45)：那会把"命中阈值"当成"相似度"报出来——
      // 长文本里随便一个 4 字巧合（「末世+系统」这种）就会让每条素材都显示 45%，
      // 真实 Dice 只有 0.12 时也一样，用户据此否掉了本可用的高质量稿。
      if (hasLongCommonRun(clean, cand.s, 4)) sim += 0.08;
      if (sim >= cand.th) {
        hits.push({ bookTitle: bookTitle || '（无书名素材卡）', sim: Math.min(1, sim), kind: cand.kind });
        break;
      }
    }
  }
  return hits.sort((a, b) => b.sim - a.sim);
}
