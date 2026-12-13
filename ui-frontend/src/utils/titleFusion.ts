/**
 * 书名「爆款熔炉融合」的前端口径（与后端 app/services/title_fusion.py 同一套规则）。
 *
 * 为什么前端也要算一遍：用户在点「AI 生成书名」之前就得知道**会熔哪几本**、每本带什么料。
 * 只把决定权交给后端，界面只能写一句「将融合同类爆款」——那等于让用户闭眼下单。
 *
 * 两头必须一致，否则「界面写熔 A+B、后端实际只熔了 B」这种偏差没人会发现：
 * 排序规则（A 必须是有金手指机制的那本 → 人设反差 → 开篇钩子 → 没料垫底）、
 * 归并规则（同书多张拆书卡只算一本）、最少本数（2 本）三处对齐。
 */

export const FUSION_MIN_BOOKS = 2;
export const FUSION_MAX_BOOKS = 3;

export interface FusionPickBook {
  title: string;
  /** 拆书结论里真取到料（机制/反差/钩子）；false = 只有书名与简介 */
  hasIntel: boolean;
  /** 取到的料的中文名，用于界面如实展示 */
  materials: string[];
}

const ROLE_GOLD = '金手指机制';
const ROLE_PERSONA = '人设反差';
const ROLE_HOOK = '开篇钩子';

const pick = (obj: Record<string, any>, ...keys: string[]) => {
  for (const key of keys) {
    const value = obj?.[key];
    if (value !== undefined && value !== null && value !== '' && !(Array.isArray(value) && value.length === 0)) {
      return value;
    }
  }
  return undefined;
};

const text = (value: unknown) => String(value ?? '').trim();

const reportOf = (card: Record<string, any>) => {
  const report = card?.coverage?.report;
  return report && typeof report === 'object' ? (report as Record<string, any>) : {};
};

const goldOf = (card: Record<string, any>) => {
  const gf = pick(reportOf(card), 'golden_finger', 'goldenFinger');
  if (typeof gf === 'string') return gf && gf !== '无' ? gf : '';
  if (!gf || typeof gf !== 'object') return '';
  const name = text(gf.name);
  return name && name !== '无' ? name : '';
};

const personaOf = (card: Record<string, any>) => {
  const chars = pick(reportOf(card), 'characters');
  if (!Array.isArray(chars)) return '';
  for (const row of chars) {
    if (!row || typeof row !== 'object') continue;
    const surface = text(row.surface);
    const actual = text(row.actual);
    if (surface && actual && surface !== actual) return `${text(row.role) || '主角'}：${surface}／${actual}`;
  }
  return '';
};

const hookOf = (card: Record<string, any>) => {
  const opening = card?.coverage?.opening;
  if (opening && typeof opening === 'object') {
    const summary = text(pick(opening, 'opening_summary', 'openingSummary'));
    if (summary) return summary;
    const chapters = pick(opening, 'chapters');
    if (Array.isArray(chapters)) {
      for (const ch of chapters) {
        if (!ch || typeof ch !== 'object') continue;
        const hook = text(pick(ch, 'opening_hook', 'openingHook'));
        if (hook) return hook;
      }
    }
  }
  return text(pick(reportOf(card), 'opening_hook', 'openingHook'));
};

/**
 * 从素材卡挑出会参与熔炉的书（顺序即 A/B/C）。
 * @param explicit 用户在别处点名的书；只认素材库里真实存在的
 */
export function pickFusionBooks(
  aiContent: Record<string, any> | undefined,
  explicit?: string[],
  limit = FUSION_MAX_BOOKS
): FusionPickBook[] {
  const cards: any[] = (aiContent?.source_cards as any[]) ?? [];
  const byBook = new Map<string, { ranking?: any; decons: any[] }>();
  for (const card of cards) {
    const kind = text(card?.type);
    if (kind !== 'ranking' && kind !== 'book_analysis') continue;
    const title = text(card?.book_title ?? card?.title);
    if (!title) continue;
    const slot = byBook.get(title) ?? { decons: [] };
    if (kind === 'ranking' && !slot.ranking) slot.ranking = card;
    if (kind === 'book_analysis') slot.decons.push(card);
    byBook.set(title, slot);
  }

  const rows: FusionPickBook[] = [];
  for (const [title, slot] of byBook) {
    const materials: string[] = [];
    const has = (fn: (card: any) => string) => slot.decons.some((c) => Boolean(fn(c)));
    if (has(goldOf)) materials.push(ROLE_GOLD);
    if (has(personaOf)) materials.push(ROLE_PERSONA);
    if (has(hookOf)) materials.push(ROLE_HOOK);
    rows.push({ title, hasIntel: materials.length > 0, materials });
  }

  const roleRank: Record<string, number> = { [ROLE_GOLD]: 0, [ROLE_PERSONA]: 1, [ROLE_HOOK]: 2 };
  const rankOf = (b: FusionPickBook) => {
    const ranks = b.materials.map((m) => roleRank[m] ?? 9);
    return ranks.length ? Math.min(...ranks) : 9;
  };
  rows.sort((a, b) => rankOf(a) - rankOf(b) || b.materials.length - a.materials.length || a.title.localeCompare(b.title));

  const wanted = (explicit ?? []).map((t) => t.trim()).filter(Boolean);
  if (wanted.length > 0) {
    const index = new Map(rows.map((r) => [r.title, r]));
    const picked: FusionPickBook[] = [];
    for (const t of wanted) {
      const hit = index.get(t);
      if (hit && !picked.includes(hit)) picked.push(hit);
    }
    for (const row of rows) {
      if (picked.length >= Math.min(limit, rows.length)) break;
      if (!picked.includes(row)) picked.push(row);
    }
    return picked.slice(0, Math.max(1, limit));
  }

  return rows.slice(0, Math.max(1, limit));
}

/** 够不够开熔炉。不够时界面要说明原因，不能只把开关置灰了事。 */
export function fusionReadiness(books: FusionPickBook[]): { ok: boolean; reason: string } {
  if (books.length >= FUSION_MIN_BOOKS) return { ok: true, reason: '' };
  return {
    ok: false,
    reason:
      books.length === 0
        ? '素材库里还没有对标书：先在「AI 扫榜」选书入库，熔炉才有料可熔。'
        : `素材库里只有 ${books.length} 本对标书，熔炉至少要 ${FUSION_MIN_BOOKS} 本（A 的机制 + B 的反差）。`,
  };
}
