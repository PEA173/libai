/* ========================================
 * pinyinSearch — 全软件统一的拼音搜索匹配（一处实现，各搜索面复用）
 *
 * 用户 2026-12-22：所有搜索输入拼音也能搜中文。
 * 支持：中文原样、英文字母原样、全拼（chajian）、首字母（cj）、
 *       全拼片段（jian / cha）、多音字任一读音（yinyue 找音乐、chongqing 找重庆）、
 *       混合输入（cha件）。
 * 数据：pinyinData.ts 生成表（常用字 6770 + 多音字备选），运行时零依赖、同步匹配。
 * 性能：按文本缓存读音序列（上限 2000 条），长文本（正文级）只做原样子串，
 *       不跑拼音 DP，避免大书搜索卡顿。
 * ======================================== */
import { PINYIN_ALT, PINYIN_CHARS, PINYIN_PRIMARY } from './pinyinData';

export interface PinyinRange {
  readonly start: number;
  readonly end: number;
}

const PRIMARY = PINYIN_PRIMARY.split(' ');
const CHAR_INDEX = new Map<string, number>();
for (let i = 0; i < PINYIN_CHARS.length; i++) CHAR_INDEX.set(PINYIN_CHARS[i], i);
const ALT = new Map<string, string[]>();
for (const entry of PINYIN_ALT.split(';')) {
  if (!entry) continue;
  const [ch, readings] = entry.split(':');
  ALT.set(ch, readings.split(','));
}

/** 单字全部读音（主读音在前）；非汉字/表外字返回空数组 */
export function readingsOf(ch: string): string[] {
  const alt = ALT.get(ch);
  if (alt) return alt;
  const idx = CHAR_INDEX.get(ch);
  if (idx === undefined) return [];
  const primary = PRIMARY[idx];
  return primary ? [primary] : [];
}

interface Token {
  /** 原文下标 */
  at: number;
  /** 该位置可匹配的读音（汉字）或原样小写字符（字母数字） */
  options: string[];
  /** 是否汉字 token（决定首字母匹配资格） */
  hanzi: boolean;
}

const tokenCache = new Map<string, Token[]>();
const TOKEN_CACHE_MAX = 2000;
/** 超过此长度的文本不做拼音匹配（正文级搜索只认原样子串，防卡） */
export const PINYIN_MAX_TEXT = 200;

function tokensOf(text: string): Token[] {
  const cached = tokenCache.get(text);
  if (cached) return cached;
  const tokens: Token[] = [];
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    const readings = readingsOf(ch);
    if (readings.length) {
      tokens.push({ at: i, options: readings, hanzi: true });
    } else if (/[a-zA-Z0-9]/.test(ch)) {
      tokens.push({ at: i, options: [ch.toLowerCase()], hanzi: false });
    }
    // 标点/空格不进 token：拼音连写时自动跳过（《插件》搜 chajian 能中）
  }
  if (tokenCache.size >= TOKEN_CACHE_MAX) tokenCache.clear();
  tokenCache.set(text, tokens);
  return tokens;
}

/** 查询归一：小写、去空格与分隔符（用户打 cha jian / cha'jian 都认） */
export function normalizeSearchQuery(raw: string): string {
  return raw.trim().toLowerCase().replace(/[\s'’\-_]+/g, '');
}

function isLatinQuery(query: string): boolean {
  return /^[a-z0-9]+$/.test(query);
}

/**
 * 全拼 DP：query 能否按顺序消费 text 的读音序列（可从任意字开始，
 * 末尾允许只打半个音节，如 cha / chaj）。返回命中原文区间。
 */
function fullPinyinRanges(tokens: Token[], query: string): PinyinRange[] | undefined {
  for (let start = 0; start < tokens.length; start++) {
    // DP 状态：token 下标 -> 已消费 query 长度集合
    let states = new Map<number, number>([[start, 0]]);
    let endToken = -1;
    while (states.size) {
      const next = new Map<number, number>();
      for (const [ti, qi] of states) {
        if (qi >= query.length) { endToken = ti - 1; break; }
        if (ti >= tokens.length) continue;
        for (const reading of tokens[ti].options) {
          const rest = query.slice(qi);
          if (rest.startsWith(reading)) {
            const nq = qi + reading.length;
            if (nq >= query.length) { endToken = ti; }
            else if ((next.get(ti + 1) ?? -1) < nq) next.set(ti + 1, nq);
          } else if (reading.startsWith(rest) && rest.length >= 1) {
            // 末尾半个音节
            endToken = ti;
          }
        }
      }
      if (endToken >= 0) break;
      states = next;
    }
    if (endToken >= start) {
      return [{ start: tokens[start].at, end: tokens[endToken].at + 1 }];
    }
  }
  return undefined;
}

/**
 * 首字母匹配：query 每字对应一个汉字的读音首字母（多音字任一），
 * 连续命中优先；短标题（≤14 token）允许跳字子序列（cg 找插件管理）。
 */
function initialsRanges(tokens: Token[], query: string): PinyinRange[] | undefined {
  const hanziTokens = tokens.filter((t) => t.hanzi);
  if (!hanziTokens.length || query.length > hanziTokens.length) return undefined;
  const initialOptions = hanziTokens.map((t) => new Set(t.options.map((r) => r[0])));
  // 连续
  for (let s = 0; s + query.length <= hanziTokens.length; s++) {
    let ok = true;
    for (let k = 0; k < query.length; k++) {
      if (!initialOptions[s + k].has(query[k])) { ok = false; break; }
    }
    if (ok) return [{ start: hanziTokens[s].at, end: hanziTokens[s + query.length - 1].at + 1 }];
  }
  // 跳字子序列（仅短标题，防长标题乱命中）
  if (query.length >= 2 && hanziTokens.length <= 14) {
    const ranges: PinyinRange[] = [];
    let qi = 0;
    for (let i = 0; i < hanziTokens.length && qi < query.length; i++) {
      if (initialOptions[i].has(query[qi])) {
        ranges.push({ start: hanziTokens[i].at, end: hanziTokens[i].at + 1 });
        qi++;
      }
    }
    if (qi >= query.length) return ranges;
  }
  return undefined;
}

export interface SearchHit {
  /** 命中区间（原文下标），供高亮 */
  ranges: PinyinRange[];
  /** 命中方式：原样子串 / 全拼 / 首字母 */
  kind: 'exact' | 'pinyin' | 'initials';
  /** 相关性分（大者优先）：原样前缀 > 原样 > 全拼前缀 > 全拼 > 首字母 */
  score: number;
}

/** 单字段匹配：命中返回区间与分数，未命中 undefined。空查询视为命中（不过滤）。 */
export function searchHit(text: string, rawQuery: string): SearchHit | undefined {
  const query = normalizeSearchQuery(rawQuery);
  if (!query) return { ranges: [], kind: 'exact', score: 0 };
  if (!text) return undefined;
  const lower = text.toLowerCase();
  // 原样短语（含空格）先按原文找，归一化只服务拼音匹配
  const rawLower = rawQuery.trim().toLowerCase();
  const rawAt = rawLower !== query ? lower.indexOf(rawLower) : -1;
  const at = rawAt >= 0 ? rawAt : lower.indexOf(query);
  const exactLen = rawAt >= 0 ? rawLower.length : query.length;
  if (at >= 0) {
    return {
      ranges: [{ start: at, end: at + exactLen }],
      kind: 'exact',
      score: at === 0 ? 100 : 90 - Math.min(at, 20),
    };
  }
  if (!isLatinQuery(query) || text.length > PINYIN_MAX_TEXT) return undefined;
  const tokens = tokensOf(text);
  if (!tokens.some((t) => t.hanzi)) return undefined;
  const full = fullPinyinRanges(tokens, query);
  if (full) {
    return { ranges: full, kind: 'pinyin', score: full[0].start === 0 ? 80 : 70 - Math.min(full[0].start, 20) };
  }
  const initials = initialsRanges(tokens, query);
  if (initials) {
    return { ranges: initials, kind: 'initials', score: initials[0].start === 0 ? 60 : 50 - Math.min(initials[0].start, 20) };
  }
  return undefined;
}

/** 布尔版：任一字段命中即 true（各列表过滤直接换这个） */
export function searchMatch(fields: string | readonly (string | null | undefined)[], rawQuery: string): boolean {
  const query = normalizeSearchQuery(rawQuery);
  if (!query) return true;
  const list = typeof fields === 'string' ? [fields] : fields;
  return list.some((f) => !!f && searchHit(f, query) !== undefined);
}

/** antd Select filterOption 统一版：label 拼音/原样都能搜（替换 optionFilterProp="label"） */
export function pinyinFilterOption(input: string, option?: { label?: unknown; value?: unknown }): boolean {
  return searchMatch([String(option?.label ?? ''), String(option?.value ?? '')], input);
}

/** 多字段最佳分（排序用）：未命中 -1 */
export function searchScore(fields: readonly (string | null | undefined)[], rawQuery: string): number {
  let best = -1;
  for (const f of fields) {
    if (!f) continue;
    const hit = searchHit(f, rawQuery);
    if (hit) best = Math.max(best, hit.score);
  }
  return best;
}
