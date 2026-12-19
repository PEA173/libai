/* ========================================
 * inspirationSources — 灵感暂存箱的来源/去向口径（唯一真源）
 *
 * 2026-11-06（T-368）：来源 8 项以前只长在 InspirationBox 的「来源」下拉里，
 * 左栏（panelKind: 'materials-nav'）要把它们列成导航，于是抽到这里：
 * 下拉、左栏、以及 test 断言共用同一份 —— 三处各写一份就会出现
 * 「左栏点得到、下拉里没有」的两套分类。
 *
 * 2026-12-19 整批：补齐真实生产方来源（ai_generated/world_setting/
 * character_lore/style_quote 此前无筛选、卡片显英文原码）；用途改为多值
 * 去向记录（一条可既进孵化又进融合），USAGE_META 同步收口到这里。
 *
 * value 是后端 source_type 的原始取值，'' 表示不过滤（全部来源）。
 * 存量旧值 imported_work/analysis_result 由后端筛选别名兼容
 * （reading 含带证据的 imported_work，ai_reader 含 analysis_result）。
 * ======================================== */

export interface InspirationSourceOption {
  value: string;
  label: string;
}

/** 来源筛选选项（业务场景入口） */
export const SOURCE_FILTERS: InspirationSourceOption[] = [
  { value: '', label: '全部来源' },
  { value: 'manual', label: '我的灵感' },
  { value: 'reading', label: '阅读收藏' },
  { value: 'ai_reader', label: 'AI-Reader 分析' },
  { value: 'ranking', label: 'AI扫榜对标' },
  { value: 'book_analysis', label: '拆书分析' },
  { value: 'fusion_result', label: '融合结果' },
  { value: 'ai_generated', label: 'AI 生成' },
  { value: 'world_setting', label: '世界观设定' },
  { value: 'character_lore', label: '人物设定' },
  { value: 'style_quote', label: '风格金句' },
  { value: 'imported_work', label: '来自作品' },
];

/** 全部来源中文名（含存量旧值，卡片/详情展示用，不再显英文原码） */
export const SOURCE_LABELS: Record<string, string> = {
  manual: '我的灵感',
  reading: '阅读收藏',
  ai_reader: 'AI-Reader 分析',
  ranking: 'AI扫榜对标',
  book_analysis: '拆书分析',
  fusion_result: '融合结果',
  ai_generated: 'AI 生成',
  world_setting: '世界观设定',
  character_lore: '人物设定',
  style_quote: '风格金句',
  imported_work: '来自作品',
  analysis_result: '分析结果',
  mixed: '混合来源',
};

export function sourceLabel(sourceType: string | undefined): string {
  return SOURCE_LABELS[sourceType ?? ''] || sourceType || '未知来源';
}

/** 左栏与下拉共用的 URL 参数名：只要这一处，改动不会漏掉另一边 */
export const SOURCE_PARAM = 'source';

/** 去向（多值）：加入孵化/进融合/魔改/加入大纲都算已使用 */
export const USAGE_META: Record<string, { label: string; color: string }> = {
  incubate: { label: '已进孵化', color: 'blue' },
  fusion: { label: '进入融合', color: 'purple' },
  outline: { label: '已转大纲', color: 'cyan' },
  transform: { label: '已改成我的版本', color: 'gold' },
};

/** 用途筛选选项（创作资产去向） */
export const USAGE_FILTERS: Array<{ value: string; label: string }> = [
  { value: '', label: '全部用途' },
  { value: 'pending', label: '待处理' },
  { value: 'incubate', label: '已进孵化' },
  { value: 'fusion', label: '进入融合' },
  { value: 'outline', label: '已转大纲' },
  { value: 'transform', label: '已改成我的版本' },
];

/** 一条灵感的去向列表：多值 usages 优先，存量单值 usage 回落 */
export function usagesOf(item: { usages?: string[]; usage?: string }): string[] {
  const list = Array.isArray(item.usages) ? item.usages.filter((u) => u in USAGE_META) : [];
  if (item.usage && item.usage in USAGE_META && !list.includes(item.usage)) {
    list.push(item.usage);
  }
  return list;
}

/** 状态中文名（批2C 统一人话：可用/先放一放/已用上/不再推荐，页签与动作同名） */
export const STATUS_META: Record<string, { label: string; color: string }> = {
  active: { label: '可用', color: 'green' },
  dormant: { label: '先放一放', color: 'orange' },
  converted: { label: '已用上', color: 'blue' },
  suppressed: { label: '不再推荐', color: 'default' },
};

/**
 * 相似机制簇分配：一条只进一个簇（此前可同时出现在多个簇、重复卡片）。
 * 按簇大小从大到小贪心认领未分配条目；簇内不足 2 条的机制不成簇。
 */
export function assignClusters<T extends { id: string; ai_interpretation?: { mechanisms?: unknown } | null }>(
  items: T[],
): { groups: Array<{ key: string; label: string; items: T[] }>; singles: T[] } {
  const byMechanism = new Map<string, T[]>();
  for (const item of items) {
    const mechs = Array.isArray(item.ai_interpretation?.mechanisms)
      ? (item.ai_interpretation!.mechanisms as unknown[]).filter(
          (m): m is string => typeof m === 'string' && m.length >= 2,
        )
      : [];
    for (const m of mechs) {
      const list = byMechanism.get(m) ?? [];
      list.push(item);
      byMechanism.set(m, list);
    }
  }
  const candidates = [...byMechanism.entries()]
    .filter(([, list]) => list.length >= 2)
    .sort((a, b) => b[1].length - a[1].length);
  const assigned = new Set<string>();
  const groups: Array<{ key: string; label: string; items: T[] }> = [];
  for (const [label, list] of candidates) {
    const members = list.filter((it) => !assigned.has(it.id));
    if (members.length < 2) continue;
    members.forEach((it) => assigned.add(it.id));
    groups.push({ key: `mech:${label}`, label, items: members });
  }
  return { groups, singles: items.filter((it) => !assigned.has(it.id)) };
}

/** 魔改结果结构化解析：{mechanism, plans:[{title,content}]}，非 JSON 时回落纯文本 */
export function parseTransformContent(raw: string | undefined): {
  mechanism: string;
  plans: Array<{ title: string; content: string }>;
  plain: string;
} {
  const text = (raw || '').trim();
  if (!text) return { mechanism: '', plans: [], plain: '' };
  try {
    const obj = JSON.parse(text);
    if (obj && typeof obj === 'object' && Array.isArray(obj.plans)) {
      return {
        mechanism: String(obj.mechanism || ''),
        plans: obj.plans.map((p: { title?: unknown; content?: unknown }) => ({
          title: String(p?.title || ''),
          content: String(p?.content || ''),
        })),
        plain: '',
      };
    }
  } catch {
    /* 纯文本魔改结果 */
  }
  return { mechanism: '', plans: [], plain: text };
}

/** 魔改结果拼成可读文本（孵化种子/大纲用，不再把原始 JSON 种进去） */
export function transformToText(raw: string | undefined): string {
  const { mechanism, plans, plain } = parseTransformContent(raw);
  if (plain) return plain;
  const lines: string[] = [];
  if (mechanism) lines.push(`核心机制：${mechanism}`);
  plans.forEach((p, i) => lines.push(`方案${i + 1}《${p.title}》：${p.content}`));
  return lines.join('\n\n');
}
