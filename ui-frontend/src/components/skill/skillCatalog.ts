/**
 * 技能面板的"说人话"层（T-226）
 *
 * 用户原话：「你看看乱不乱？你站在新手小白用户角度了吗？」
 *
 * 职责只有三件，全部是纯函数（好测、不依赖 React）：
 *   1. 把后端返回的技术技能（skills/l1_system、cover_prompt_json …）翻成人话卡片：
 *      人话名 → 一句话作用 → 什么时候用，技术名只留次行小字；
 *   2. 按用途分组（扫榜 / 封面 / 拆书 / 孵化 / 其它），组本身也有一句人话；
 *   3. 决定"默认显示哪 2-3 条"与"搜索命中什么"。
 *
 * 文案全部在 design-system/copy/plainCopy.ts（本文件不写任何给人看的句子）。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import type { BackendSkill } from '@/api/skill';
import {
  SKILL_GROUP_COPY,
  SKILL_GROUP_ORDER,
  SKILL_PLAIN_CARDS,
  SKILL_PLAIN_FALLBACK_PURPOSE,
  SKILL_PLAIN_FALLBACK_TRIGGER,
  type SkillPlainGroupKey,
} from '@/design-system/copy/plainCopy';

/** 一个可点选的阶段（同一件事的第几步） */
export interface SkillStage {
  skillId: string;
  plainName: string;
  purpose: string;
  techName: string;
}

/** 列表里的一行：可能是 1 个技术文件，也可能是同一件事的几个阶段 */
export interface SkillCard {
  key: string;
  group: SkillPlainGroupKey;
  groupTitle: string;
  plainName: string;
  purpose: string;
  trigger: string;
  /** 原名（次行小字）；多阶段卡片为空，阶段行各自带原名 */
  techName: string;
  skillIds: string[];
  stages: SkillStage[];
  note?: string;
  /** 搜索用：所有可搜文本拼在一起 */
  haystack: string;
}

const TERM_RULES: Array<[RegExp, string]> = [
  [/L1/g, '第一层'],
  [/L2/g, '第二层'],
  [/JSON\s*正\s*\/\s*负向/g, '正面 / 负面'],
  [/JSON/g, '结构化'],
  [/提示词设计师/g, '画面词助手'],
  [/提示词/g, '规则'],
  [/skill/gi, '技能'],
];

/** 界面主行不许出现的内部术语（技术名放次行小字才允许出现） */
export const INTERNAL_TERM_RE = /L1|L2|JSON 正|提示词设计师/;

/** 技术词 → 人话：L1→第一层、JSON 正/负向→正面/负面 … */
export function normalizeTechTerms(text: string): string {
  let out = String(text ?? '');
  for (const [re, replaced] of TERM_RULES) out = out.replace(re, replaced);
  return out.replace(/\s+/g, ' ').trim();
}

/** 按 id 前缀认组：没写进文案表的技能也要落到正确的组里 */
export function resolveGroupKey(id: string): SkillPlainGroupKey {
  const s = String(id || '').toLowerCase();
  if (/^(cover|default_negative|default_cover)/.test(s)) return 'cover';
  if (/^(l1_|l2_|deconstruct|outline_system|opening_system|merge_report_system|drama_structure)/.test(s)) return 'deconstruct';
  if (/^incubate/.test(s)) return 'incubate';
  if (/^(ranking|trend|default_ranking|default_market|market)/.test(s)) return 'ranking';
  return 'other';
}

/** 从后端描述里挖一句人话作用：只收"陈述功能"的句子，人设台词与标题一律不要 */
function purposeFromSkill(skill: BackendSkill): string | null {
  const raw = String(skill.description || '').trim().split(/\r?\n/)[0]?.trim() ?? '';
  if (!raw || raw.startsWith('#') || raw.startsWith('你')) return null;
  if (raw.length < 6) return null;
  const plain = normalizeTechTerms(raw);
  if (INTERNAL_TERM_RE.test(plain)) return null;
  return plain.length > 42 ? `${plain.slice(0, 41)}…` : plain;
}

function techNameOf(skill: BackendSkill): string {
  return skill.display_name || skill.name || skill.id;
}

/** 后端技能 → 人话卡片（顺序：文案表顺序 → 未登记的按原顺序兜底） */
export function buildSkillCards(skills: BackendSkill[]): SkillCard[] {
  const list = Array.isArray(skills) ? skills.filter((s) => s && s.id) : [];
  const byId = new Map(list.map((s) => [s.id, s]));
  const used = new Set<string>();
  const cards: SkillCard[] = [];

  for (const copy of SKILL_PLAIN_CARDS) {
    const presentIds = copy.skillIds.filter((id) => byId.has(id));
    if (presentIds.length === 0) continue;
    presentIds.forEach((id) => used.add(id));
    const stages: SkillStage[] = (copy.stages || [])
      .filter((st) => presentIds.includes(st.skillId))
      .map((st) => ({
        skillId: st.skillId,
        plainName: st.plainName,
        purpose: st.purpose,
        techName: techNameOf(byId.get(st.skillId) as BackendSkill),
      }));
    cards.push({
      key: copy.key,
      group: copy.group,
      groupTitle: SKILL_GROUP_COPY[copy.group].title,
      plainName: copy.plainName,
      purpose: copy.purpose,
      trigger: copy.trigger,
      techName: presentIds.map((id) => techNameOf(byId.get(id) as BackendSkill)).join(' · '),
      skillIds: presentIds,
      stages,
      note: copy.note,
      haystack: '',
    });
  }

  for (const skill of list) {
    if (used.has(skill.id)) continue;
    const group = resolveGroupKey(skill.id);
    const plainName = normalizeTechTerms(techNameOf(skill));
    const purpose = purposeFromSkill(skill) || SKILL_PLAIN_FALLBACK_PURPOSE;
    cards.push({
      key: `auto-${skill.id}`,
      group,
      groupTitle: SKILL_GROUP_COPY[group].title,
      plainName,
      purpose,
      trigger: SKILL_PLAIN_FALLBACK_TRIGGER,
      techName: techNameOf(skill),
      skillIds: [skill.id],
      stages: [],
      haystack: '',
    });
  }

  return cards.map((card) => ({
    ...card,
    haystack: [
      card.plainName,
      card.purpose,
      card.trigger,
      card.groupTitle,
      card.techName,
      SKILL_GROUP_COPY[card.group].intro,
      ...card.stages.map((st) => st.plainName + ' ' + st.purpose + ' ' + st.techName),
      card.skillIds.join(' '),
    ]
      .join(' ')
      .toLowerCase(),
  }));
}

/** 搜索：名字 / 作用 / 分组 / 阶段都能命中（空词 = 不过滤） */
export function matchCards(cards: SkillCard[], query: string): SkillCard[] {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return cards;
  return cards.filter((card) => card.haystack.includes(q) || searchMatch(
    [card.plainName, card.purpose, card.trigger, card.groupTitle, card.techName,
     ...card.stages.map((st) => st.plainName)], q));
}

/** 找 activeId 落在哪一张卡上（右栏标题要用人话名） */
export function findCardBySkillId(cards: SkillCard[], skillId: string): SkillCard | null {
  if (!skillId) return null;
  return cards.find((card) => card.skillIds.includes(skillId)) || null;
}

export interface VisibleGroup {
  key: SkillPlainGroupKey;
  title: string;
  intro: string;
  cards: SkillCard[];
}

export interface VisibleCards {
  groups: VisibleGroup[];
  shown: number;
  total: number;
  hidden: number;
  /** search = 搜索结果；page = 默认只看本页；all = 查看全部 */
  mode: 'search' | 'page' | 'all';
}

export interface SelectVisibleOptions {
  /** 本页相关的技能 id（入口带过来的）；没有就按全部处理 */
  pageIds?: string[];
  expanded?: boolean;
  query?: string;
  /** 默认只摊开几条，避免又一屏 */
  limit?: number;
  /** 此刻选中的技能：它所在的那一张卡排在最前，默认视图才看得见自己的选择 */
  focusId?: string;
}

/** 默认视图的顺序：先选中的那张 → 再同一组 → 再其余的（保持文案表顺序） */
function orderForFocus(cards: SkillCard[], focusId?: string): SkillCard[] {
  if (!focusId) return cards;
  const focus = cards.find((card) => card.skillIds.includes(focusId));
  if (!focus) return cards;
  const sameGroup = cards.filter((card) => card !== focus && card.group === focus.group);
  const rest = cards.filter((card) => card !== focus && card.group !== focus.group);
  return [focus, ...sameGroup, ...rest];
}

function groupOf(cards: SkillCard[]): VisibleGroup[] {
  return SKILL_GROUP_ORDER.map((key) => ({
    key,
    title: SKILL_GROUP_COPY[key].title,
    intro: SKILL_GROUP_COPY[key].intro,
    cards: cards.filter((card) => card.group === key),
  })).filter((g) => g.cards.length > 0);
}

/** 默认只看本页相关（≤ limit 条），其余收进「查看全部」；搜索时全表搜 */
export function selectVisibleCards(cards: SkillCard[], opts: SelectVisibleOptions = {}): VisibleCards {
  const limit = Math.max(1, opts.limit ?? 3);
  const query = String(opts.query || '').trim();
  const pageIds = Array.isArray(opts.pageIds) ? opts.pageIds.filter(Boolean) : [];

  if (query) {
    const hit = matchCards(cards, query);
    return { groups: groupOf(hit), shown: hit.length, total: cards.length, hidden: 0, mode: 'search' };
  }

  let visible: SkillCard[];
  let mode: VisibleCards['mode'];
  if (opts.expanded) {
    visible = cards;
    mode = 'all';
  } else if (pageIds.length > 0) {
    const relevant = cards.filter((card) => card.skillIds.some((id) => pageIds.includes(id)));
    visible = orderForFocus(relevant.length > 0 ? relevant : cards, opts.focusId).slice(0, limit);
    mode = 'page';
  } else {
    visible = orderForFocus(cards, opts.focusId).slice(0, limit);
    mode = 'page';
  }

  return {
    groups: groupOf(visible),
    shown: visible.length,
    total: cards.length,
    hidden: Math.max(0, cards.length - visible.length),
    mode,
  };
}
