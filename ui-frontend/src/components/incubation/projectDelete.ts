/* ========================================
 * projectDelete — 「删除孵化项目」这一个动作的身份与代价口径（两个入口共用）
 *
 * 侧栏行的 ✕ 与卡片/工作区的 ⋮ 菜单删的是同一个对象，之前各写一份文案：
 * 菜单那份会报「3 个已填阶段、13 张来源卡」，侧栏那份只剩「确定删除「新建孵化项目」吗？」
 * ——而列表里能同时躺着六个「新建孵化项目」。这句话既不能核对身份也不能交代代价。
 * 现在两边都从这里取同一份 spec。
 * ======================================== */
import type { IncubationProject } from '@/types/incubation';
import { stripAutoSuffix } from '@/utils/uniqueName';
import { STAGE_ORDER, stageLabel } from '@/constants/incubationStages';
import { useIncubationStore } from '@/stores/useIncubationStore';
import type { DestructiveSpec } from '@/design-system/confirmDestructive';

/** 来源卡类型 → 用户能认出的短名（与卡片上的来源标签口径一致） */
const CARD_TYPE_LABELS: Record<string, string> = {
  inspiration: '灵感',
  ai_ideation: 'AI 构思',
  ranking: '扫榜',
  book_analysis: '拆书',
  fusion: '融合',
};

/**
 * 名称口径：书名优先，没书名才用项目名。
 * （实测取反时弹窗标题显示成默认的「新建孵化项目」，用户认不出自己在删什么。）
 *
 * 项目名要剥掉系统序号：库里留着「新建孵化项目 4」是为了去重，
 * 摆到标题/面包屑/列表上只会让用户以为"我什么时候建了 4 个"。
 * 显示口径只有这一把尺，改这里就等于全站改（T-212）。
 */
export function projectDisplayName(p: IncubationProject): string {
  // 两段都要 trim：只有空格的项目名（重命名框里清空又被存回去过）不该一路显示成空白
  return (p.blueprint?.title || '').trim() || stripAutoSuffix(p.project_name || '').trim() || '未命名';
}

/** 项目上真正会被清掉的东西，逐项数清（漏一项就是漏报） */
export interface LossTally {
  filledStages: number;
  cards: number;
  /** 来源卡按类型展开，如「灵感 5 · 拆书 8」 */
  cardDetail: string;
  /** AI 对话按**会话**数；旧项目没有 sessions 时按 chat_history 折算一段（镜像不重复计） */
  sessions: number;
  aiVersions: number;
  userVersions: number;
}

export function tallyDeleteLoss(project: IncubationProject): LossTally {
  const contents = Object.values(project.stage_contents ?? {}) as Array<{
    draft?: string;
    fields?: Record<string, string>;
  }>;
  const filledStages = contents.filter(
    (c) =>
      String(c?.draft ?? '').trim().length > 0 ||
      Object.values(c?.fields ?? {}).some((v) => String(v ?? '').trim().length > 0),
  ).length;

  /**
   * ai_content 是**混合形状**：卡池挂在顶层 `ai_content.source_cards`（appendSourceCards 的
   * 唯一写入位），会话挂在按阶段的 `ai_content[stage].chat_sessions`。
   * 只按阶段翻会一张卡都数不到，只翻顶层会漏掉会话——两处都数，且各自跳过对方的键。
   */
  const aiContent = (project.ai_content ?? {}) as Record<string, unknown>;
  const byType = new Map<string, number>();
  let cards = 0;
  const countCards = (list: unknown) => {
    if (!Array.isArray(list)) return;
    for (const c of list as Array<{ type?: string }>) {
      const label = CARD_TYPE_LABELS[String(c?.type ?? '')] ?? '其它';
      byType.set(label, (byType.get(label) ?? 0) + 1);
      cards += 1;
    }
  };
  countCards(aiContent.source_cards);

  let sessions = 0;
  for (const [key, value] of Object.entries(aiContent)) {
    if (key === 'source_cards' || Array.isArray(value)) continue;
    const stage = value as { chat_sessions?: unknown; chat_history?: unknown } | undefined;
    countCards((stage as { source_cards?: unknown } | undefined)?.source_cards);
    if (Array.isArray(stage?.chat_sessions)) sessions += stage.chat_sessions.length;
    // 旧项目没有 sessions：chat_history 有内容就折算一段（它是镜像，不许再按消息数重复计）
    else if (Array.isArray(stage?.chat_history) && stage.chat_history.length > 0) sessions += 1;
  }
  const countRecords = (bag: unknown) =>
    Object.values((bag ?? {}) as Record<string, unknown[]>)
      .reduce((n, list) => n + (Array.isArray(list) ? list.length : 0), 0);

  return {
    filledStages,
    cards,
    cardDetail: [...byType.entries()].map(([label, n]) => `${label} ${n}`).join(' · '),
    sessions,
    aiVersions: countRecords(project.ai_versions),
    userVersions: countRecords(project.user_versions),
  };
}

/**
 * 删除确认里的影响面描述。两个坑都踩过：
 *  - 原来写死「N 张来源卡（含拆书成果）」，只有灵感卡的项目也被告知会清掉拆书成果——虚报；
 *  - 只数 stage_contents，于是一条「0 个已填阶段」的项目其实还挂着 21 条 AI 生成版本——漏报。
 * 现在五类各数各的，全空就直说是空的。
 */
export function describeDeleteImpact(project: IncubationProject): string {
  const t = tallyDeleteLoss(project);
  if (t.filledStages === 0 && t.cards === 0 && t.sessions === 0 && t.aiVersions === 0 && t.userVersions === 0) {
    return '这条除了项目容器本身没有内容（0 个已填阶段、0 张来源卡、0 段 AI 对话、0 条版本记录）。';
  }
  const parts = [`${t.filledStages} 个已填阶段`];
  if (t.cards > 0) parts.push(`${t.cards} 张来源卡（${t.cardDetail}）`);
  if (t.sessions > 0) parts.push(`${t.sessions} 段 AI 对话`);
  if (t.aiVersions > 0) parts.push(`${t.aiVersions} 条 AI 生成版本`);
  if (t.userVersions > 0) parts.push(`${t.userVersions} 条确认版本`);
  return `将清掉：${parts.join('、')}。`;
}

/** 日期只到"哪一天"，确认框里不需要时分秒 */
function dayOf(iso: string | undefined): string | null {
  if (!iso) return null;
  const t = Date.parse(String(iso));
  if (Number.isNaN(t)) return null;
  const d = new Date(t);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/**
 * 同名项目数（含自己）。**从 store 现算而不是让调用方传**：侧栏那份列表是按状态筛过的，
 * 拿它当"同名几个"会少报，而少报恰好发生在最危险的时候（六个未开始的「新建孵化项目」）。
 */
export function sameNameCountOf(p: IncubationProject): number {
  const name = projectDisplayName(p);
  const all = useIncubationStore.getState().projects;
  if (!Array.isArray(all)) return 1;
  return all.filter((x) => projectDisplayName(x) === name).length;
}

/** 距今多少天（用来把"最后保存"翻成"多久没动过"） */
function daysAgo(iso: string | undefined): number | null {
  if (!iso) return null;
  const t = Date.parse(String(iso));
  if (Number.isNaN(t)) return null;
  return Math.max(0, Math.floor((Date.now() - t) / 86_400_000));
}

/**
 * 删除确认的完整 spec。侧栏 ✕ 与卡片/工作区 ⋮ 两个入口都走这里，
 * 所以两边看到的身份与代价是同一份。
 *
 * @param opts.active 这条正是当前打开的那一个——删完脚下就换项目，得先说清
 */
export function projectDeleteSpec(
  p: IncubationProject,
  onConfirm: () => void,
  opts: { active?: boolean } = {},
): DestructiveSpec {
  const bookTitle = (p.blueprint?.title || '').trim();
  const name = projectDisplayName(p);
  const sameNameCount = sameNameCountOf(p);
  const stageIdx = STAGE_ORDER.indexOf(p.current_stage);
  const identity: string[] = [];
  if (sameNameCount > 1) {
    identity.push(`有 ${sameNameCount} 个项目的名字都叫「${name}」——名字已经分不开它们，请按下面几行核对`);
  }
  // 同一个显示口径：这里也剥序号，否则删除框又把「新建孵化项目 4」端回用户脸上
  const rawName = stripAutoSuffix(p.project_name || '');
  if (rawName && name !== rawName) identity.push(`侧栏显示名：${rawName}`);
  identity.push(
    stageIdx >= 0
      ? `当前阶段：${stageLabel(p.current_stage)}（第 ${stageIdx + 1}/${STAGE_ORDER.length} 步）`
      : `当前阶段：${stageLabel(p.current_stage)}`,
  );
  const day = dayOf(p.updated_at) ?? dayOf(p.created_at);
  const idle = daysAgo(p.updated_at) ?? daysAgo(p.created_at);
  identity.push(
    `编号 …${String(p.project_id).slice(-6)}`
    + (day ? ` · 最后保存 ${day}${idle !== null && idle > 7 ? `（${idle} 天前）` : ''}` : ''),
  );
  if (p.archived) identity.push('已归档');

  const notes: string[] = [];
  if (p.linked_novel_id) notes.push('已关联的正式作品不会被删除，只是失去孵化来源。');
  if (opts.active) notes.push('这条正是你现在打开着的——删完会切到剩下的项目。');

  return {
    // 书名号只配真书名：没起书名时写《新建孵化项目》是在暗示用户"这是一本有名字的书"，
    // 而这条恰恰是书名那一步还没走到的空容器
    title: bookTitle ? `删除孵化项目《${bookTitle}》？` : `删除孵化项目「${name}」？`,
    identity,
    consequence: [describeDeleteImpact(p)],
    warning: '本地库与后端记录一并删除，不可恢复。',
    note: notes.length > 0 ? notes.join('') : undefined,
    okText: '确认删除',
    onConfirm,
  };
}
