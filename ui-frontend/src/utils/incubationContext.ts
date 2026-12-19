/**
 * incubationContext - 孵化上下文构建工具
 *
 * 供「各阶段 AI 生成按钮」与「AI 助手对话诊断」共用：
 * - buildIncubateContext：把项目当前状态打包成 /generate-stage 的上下文
 *   （蓝图 + 各阶段内容 + AI 生成/已确认内容 + 来源资料文本），
 *   保证阶段 AI 生成「必须基于前面流程的内容」而不是凭空捏造；
 * - buildStageDiagnosisText：压缩为文本摘要，注入 AI 助手，
 *   让助手识别当前孵化进度、做跨阶段诊断（发现前后矛盾要点名）。
 */
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import type { IncubateContextPayload } from '@/api/incubate';
import { stageLabel } from '@/constants/incubationStages';
import {
  STAGE_INJECT_CEILING,
  STAGE_SECTION_CAP,
  STAGE_INJECT_PER_BOOK,
  injectMultiplier,
  bookSectionsForStage,
  type BookDimOverrides,
  type RefineDim,
  type RoutedStage,
} from '@/lib/deconDimensions';

/** 单阶段内容 → 可读文本（draft 原文优先，fields 逐项拼接，AI 已确认内容兜底） */
function stageTextOf(project: IncubationProject, stage: IncubationStageKey, maxLen: number): string {
  const c = (project.stage_contents as Record<string, any>)?.[stage] ?? {};
  const draft = typeof c.draft === 'string' ? c.draft.trim() : '';
  if (draft) return draft.slice(0, maxLen);
  if (c.fields && typeof c.fields === 'object') {
    const t = Object.entries(c.fields as Record<string, unknown>)
      .filter(([, v]) => typeof v === 'string' && String(v).trim())
      .map(([k, v]) => `${k}：${String(v).trim()}`)
      .join('\n');
    if (t) return t.slice(0, maxLen);
  }
  const ai = (project.ai_content as Record<string, any>)?.[stage] ?? {};
  const accepted = typeof ai.accepted === 'string' ? ai.accepted.trim() : '';
  if (accepted) return accepted.slice(0, maxLen);
  return '';
}

/** 来源资料文本（ai_content.sources_text / ai_content.source.sources_text 兼容读取） */
function sourcesTextOf(project: IncubationSnapshot): string {
  const ai = project.ai_content as Record<string, any> | undefined;
  return String(ai?.sources_text ?? ai?.source?.sources_text ?? '').trim();
}

/**
 * 来源阶段产物 → 交接文本（流水线：上一道工序的产物转给下一道工序）。
 *
 * V26.9 起**按阶段路由维度**：过去这里把 genes 的四维基因 + 半截 JSON 无条件注入
 * 所有阶段，而后端 `_ctx_text` 又把整段砍到 600 字——花几十秒拆出来的
 * 报告/世界观/事件卡/伏笔根本没进到生成上下文里。
 * 现在按 STAGE_DIM_ROUTING 取该阶段用得上的维度，额度 = 每本 STAGE_INJECT_PER_BOOK × 书数
 * （绝对上限 STAGE_INJECT_CEILING），超限先砍维度再整本丢弃，砍了谁写在末尾。
 *
 * 组成：来源提炼结论 → 各书拆书情报（按阶段路由）→ 扫榜市场情报 →
 *       灵感/脑洞/上传（作者自己的话，永不参与砍除）→ 来源资料原文。
 */
/** 按行截断到 STAGE_SECTION_CAP 字（不切半句话）：一本 2000 字的世界观节选会把额度吃光 */
function capSection(text: string): string {
  if (text.length <= STAGE_SECTION_CAP) return text;
  let out = '';
  for (const line of text.split('\n')) {
    if (out.length + line.length > STAGE_SECTION_CAP) break;
    out += (out ? '\n' : '') + line;
  }
  return (out || text.slice(0, STAGE_SECTION_CAP)) + '…';
}

/** 上下文构建只用到项目这三个字段（全自动孵化传的就是这个子集快照） */
export type IncubationSnapshot = Pick<IncubationProject, 'ai_content' | 'stage_contents' | 'blueprint'>;

/** 注入清单：composeSourcesText 顺手算出「这次到底带了什么进去」，供 UI 预览 */
export interface InjectionStats {
  droppedBooks: number;
  droppedDims: number;
  /** 被额度砍掉的维度中文名 */
  droppedDimNames?: string[];
  /** 被额度整本丢弃的对标书 */
  droppedBookNames?: string[];
  /** 实际进入上下文的书与其维度 */
  keptBooks?: {
    title: string;
    dims: string[];
    legacy?: boolean;
    legacyNote?: string;
    /** 只有扫榜卡（未拆书）：进上下文的仅是榜单书名 + 简介，没有机制分析 */
    rankingOnly?: boolean;
  }[];
  /** keptBooks 里真正带机制分析情报的本数（不含仅标题参考、不含只有一行书名的） */
  intelBooks?: number;
  /** 未拆书、只有榜单书名/简介进上下文的本（UI 要单列出来，不能混进「对标 N 本」说满话） */
  titleOnlyNames?: string[];
  /** 本阶段每本对标书的额度（含档位乘数） */
  perBook?: number;
  /** 不参与砍除的固定项字数（提炼结论 + 灵感/上传 + 来源原文） */
  pinnedChars?: number;
}

export function composeSourcesText(
  project: IncubationSnapshot,
  stage?: RoutedStage,
  routingOverrides?: Partial<Record<RoutedStage, RefineDim[]>> | null,
  stats?: InjectionStats,
): string {
  const parts: string[] = [];
  // 1. 来源提炼结论（AI 分析产物，最高信息密度）
  const src = (project.ai_content as Record<string, any>)?.source;
  const extracted = typeof src?.generated === 'string' ? src.generated.trim() : '';
  if (extracted) parts.push(`【来源提炼结论】\n${extracted.slice(0, 1500)}`);

  const cards: any[] = (project.ai_content as any)?.source_cards ?? [];
  const stageKey: RoutedStage = stage ?? 'outline';
  const bookDims = (project.ai_content as Record<string, any> | undefined)?.source_card_dims as
    | BookDimOverrides
    | undefined;

  // 2. 按书名把「扫榜卡 + 拆书卡」并成一本一份，再按本阶段路由 + 本书覆写取维度。
  //    市场情报是**可路由维度**，不再无条件注入——它先前被算进固定项，预算管不住总量。
  //    V27: 同一本书的多段范围拆书卡（第 1-100 章 / 第 101-200 章…）各自路由后
  //    拼接进同一本书的分节——分批排队拆的成果在投喂侧自动聚合
  const byBook = new Map<string, { ranking?: any; decons: any[] }>();
  for (const c of cards) {
    if (c?.type !== 'ranking' && c?.type !== 'book_analysis') continue;
    const key = String(c.book_title ?? c.book_id ?? '未命名');
    const slot = byBook.get(key) ?? { decons: [] };
    if (c.type === 'ranking' && !slot.ranking) slot.ranking = c;
    if (c.type === 'book_analysis') slot.decons.push(c);
    byBook.set(key, slot);
  }
  const intel: Array<{
    title: string;
    sections: ReturnType<typeof bookSectionsForStage>;
    legacy?: string;
    rankingOnly?: boolean;
  }> = [];
  for (const [title, slot] of byBook) {
    // 每段范围卡独立路由取维度，拼在一起（去重：同维度同文本不重复）
    //
    // 原来写成 slot.decons.flatMap(...)，**没拆过书的本就一次都不执行**，直接掉进
    // 下面的 legacy 分支——实测纯扫榜项目（本次 5 本全是）每本只注入
    // 「【拆书结果·旧版】《书名》」一行零信息，榜单里那上千字的简介/分类/标签
    // 一个字都没进模型。而 market 维度只依赖 ranking，本就可以独立产出。
    const allSections = slot.decons.length
      ? slot.decons.flatMap((dc) =>
          bookSectionsForStage(stageKey, slot.ranking, dc, routingOverrides, bookDims),
        )
      : bookSectionsForStage(stageKey, slot.ranking, null, routingOverrides, bookDims);
    const seen = new Set<string>();
    const sections = allSections.filter((s) => {
      const k = `${s.key}:${s.text}`;
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    });
    if (sections.length) {
      intel.push({ title, sections, rankingOnly: !slot.decons.length });
      continue;
    }
    // 无 coverage 的历史拆书卡：只留一行套路标签，不再倾倒 genes JSON
    const tags = Array.isArray((slot.decons[0]?.genes as any)?.trope_tags)
      ? ((slot.decons[0].genes as any).trope_tags as any[])
      : [];
    const tagTxt = tags
      .slice(0, 10)
      .map((x: any) => `${x?.label ?? ''}(${x?.dimension ?? ''})`)
      .filter((s: string) => s && s !== '()')
      .join('、');
    // 「旧版」专指拆过但结论没入库；只有扫榜卡的书没拆过书，别写成同一句话骗人。
    // 未拆书统一叫「仅标题参考」——与分节标题、后端 SOURCE_USAGE_RULES 同一个词。
    const tag = slot.decons.length ? '拆书结果·旧版' : '仅标题参考（未拆书）';
    intel.push({
      title,
      sections: [],
      rankingOnly: !slot.decons.length,
      legacy: `【${tag}】《${title}》${tagTxt ? ` 套路标签：${tagTxt}` : ''}`,
    });
  }

  // 3. 固定项 = 作者自己写的东西 + 来源资料原文。不参与砍除，但计入预算。
  const pinned: string[] = [];
  for (const c of cards) {
    if (c?.type === 'inspiration' || c?.type === 'ai_ideation') {
      pinned.push(`【灵感/脑洞卡】${c.title ?? ''}：${String(c.content || '').slice(0, 200)}`);
    } else if (c?.type === 'user_upload') {
      pinned.push(`【作者上传素材】${c.title ?? ''}：${String(c.content || '').slice(0, 300)}`);
    }
  }
  const st = sourcesTextOf(project);
  if (st) pinned.push(`【来源资料原文（节选）】\n${st.slice(0, 800)}`);
  // 作者自己写的灵感/脑洞/上传素材优先级最高，紧随来源提炼结论置顶，
  // 防止对标书拆书情报过长时在后端兜底总闸处被截掉
  parts.push(...pinned);

  // V28: 多本共性/孤例判别（承 cefa35a 合规口径的 0 token 机械版，只投喂侧）——
  // ≥2 本书才可比对：某维度仅 1 本书提供 → 标「孤例」（照搬有撞梗风险，只学设计思路），
  // 且裁剪优先级降权（预算紧张先砍孤例、保住共性基线）；≥2 本共有 → 类型基线，放心借鉴。
  // 单本书不标注（无比对对象，无法判定共性还是独家）。
  const multiBook = intel.length >= 2;
  const dimBookCount = new Map<string, Set<string>>();
  let hasUniqueDim = false;
  if (multiBook) {
    for (const b of intel) {
      for (const s of b.sections) {
        const set = dimBookCount.get(s.key) ?? new Set<string>();
        set.add(b.title);
        dimBookCount.set(s.key, set);
      }
    }
    for (const b of intel) {
      for (const s of b.sections) {
        if ((dimBookCount.get(s.key)?.size ?? 0) <= 1) {
          s.label = `${s.label}·孤例`;
          s.rank = Math.max(1, s.rank - 8); // 裁剪优先级：共性维度保住，孤例先砍
          hasUniqueDim = true;
        }
      }
    }
  }

  // 预算闸门：额度随书数伸缩——「带哪几本对标书」是用户的决定，不该被固定预算挤掉
  // parts 此时已包含来源提炼结论 + pinned
  const pinnedLen = parts.reduce((n, s) => n + s.length, 0);
  const perBook = Math.round(
    (STAGE_INJECT_PER_BOOK[stageKey] ?? 500)
      * injectMultiplier((project.ai_content as Record<string, any> | undefined)?.source_inject_scale),
  );
  const budget = Math.min(pinnedLen + perBook * Math.max(1, intel.length), pinnedLen + STAGE_INJECT_CEILING);
  const dropped = new Set<string>();
  const droppedBooks: string[] = [];
  const kept: typeof intel = intel.map((b) => ({ ...b, sections: [...b.sections] }));
  const sizeOf = () =>
    kept.reduce((n, b) => n + b.sections.reduce((m, x) => m + capSection(x.text).length + x.label.length + 8, 0), 0);
  while (sizeOf() + pinnedLen > budget) {
    let lowest: { key: RefineDim; label: string; rank: number } | null = null;
    for (const b of kept) {
      for (const s of b.sections) if (!lowest || s.rank < lowest.rank) lowest = s;
    }
    // 维度砍无可砍（该阶段只路由高密度维度时）→ 改为整本丢弃：
    // 半截的世界观没用，少带一本对标书是真减少。至少保 3 本，避免归零。
    if (!lowest || lowest.rank >= 84) {
      if (kept.length <= 3) break;
      const dropAt = kept.reduce(
        (worst, b, i) => (b.sections.reduce((m, s) => m + s.rank, 0) < kept[worst].sections.reduce((m, s) => m + s.rank, 0) ? i : worst),
        0,
      );
      const [droppedBook] = kept.splice(dropAt, 1);
      droppedBooks.push(droppedBook.title);
      continue;
    }
    const kill = lowest.key;
    dropped.add(lowest.label);
    for (const b of kept) b.sections = b.sections.filter((s) => s.key !== kill);
  }
  // 孤例判别不在此重复实现：见上方 V28 段（37a2f07），它已把「·孤例」写进
  // section.label 并对裁剪优先级降权。预览里 keptBooks[].dims 直接带上该后缀。
  for (const b of kept) {
    if (b.legacy) {
      parts.push(b.legacy);
      continue;
    }
    if (!b.sections.length) continue;
    parts.push(
      `【${b.rankingOnly ? '仅标题参考' : '拆书情报'}·${b.title}】\n`
        + b.sections.map((x) => `〔${x.label}〕${capSection(x.text)}`).join('\n'),
    );
  }
  if (stats) {
    stats.droppedBooks = droppedBooks.length;
    stats.droppedDims = dropped.size;
    stats.droppedDimNames = [...dropped];
    stats.droppedBookNames = droppedBooks;
    stats.keptBooks = kept.map((b) => ({
      title: b.title,
      dims: b.sections.map((s) => s.label),
      legacy: Boolean(b.legacy),
      rankingOnly: Boolean(b.rankingOnly),
      legacyNote: b.legacy
        ? (b.legacy.includes('未拆书')
          ? '未拆书：本阶段连榜单摘要都取不出，仅带一行书名'
          : '旧版拆书卡（结论未入库），仅带一行套路标签')
        : b.rankingOnly
          ? '未拆书：只带榜单书名与简介，无机制分析，不得当作设定依据'
          : undefined,
    }));
    stats.titleOnlyNames = kept.filter((b) => b.rankingOnly).map((b) => b.title);
    stats.intelBooks = kept.filter(
      (b) => !b.legacy && !b.rankingOnly && b.sections.length > 0,
    ).length;
    stats.perBook = perBook;
    stats.pinnedChars = pinnedLen;
  }
  if (dropped.size || droppedBooks.length) {
    parts.push(
      `（注：受本阶段注入额度（${perBook} 字/本）限制` +
      (dropped.size ? `，未纳入维度 ${[...dropped].join('、')}` : '') +
      (droppedBooks.length ? `，未纳入对标书 ${droppedBooks.join('、')}` : '') +
      '）',
    );
  }
  if (hasUniqueDim) {
    parts.push(
      '（注：标「孤例」的情报仅 1 本书提供——共性套路可放心借鉴，孤例只学设计思路，照搬有撞梗风险）',
    );
  }
  if (kept.some((b) => b.rankingOnly)) {
    // 「盲写」写到脸上：这些本没拆过书，模型拿到的只有榜单书名与简介。
    // 实测《末日供应商》就是拿 5 行榜单简介当设定依据，把「小区×方案×供应商」
    // 三个词复述成世界观——不点破，注入越多越像抄袭素材库。
    parts.push(
      '（注：标「仅标题参考」的书未拆过书，这里只有榜单书名与简介、没有机制分析——'
      + '不得把它们的名词/人物/专有设定当作本书设定依据复述，只可参考其卖点与题材热词）',
    );
  }
  return parts.join('\n\n');
}

/**
 * 本阶段「实际会带什么进模型」的清单——给 UI 预览用。
 *
 * 必须与 buildIncubateContext 取同一套输入（含项目级路由覆写与额度档位），
 * 否则会出现「预览说带了、生成时没带」——那比没有预览更糟。
 */
export function describeStageInjection(
  project: IncubationSnapshot,
  stage: RoutedStage,
): InjectionStats & { chars: number; bookCount: number } {
  const stats: InjectionStats = { droppedBooks: 0, droppedDims: 0 };
  const text = composeSourcesText(
    project,
    stage,
    (project.ai_content as Record<string, any> | undefined)?.source_dim_routing,
    stats,
  );
  // bookCount 取 keptBooks，不再对注入文本正则数「【拆书情报·」：
  // 那个标记只在本书有维度切片时才有，纯扫榜卡走 legacy 一行 → 数出 0 本，
  // 于是弹窗同时显示「对标书 0 本」又列出 5 本书，用户无从判断到底带没带。
  const kept = stats.keptBooks ?? [];
  return { ...stats, chars: text.length, bookCount: kept.length };
}

/** 打包 generate-stage 上下文（蓝图 + 阶段内容 + AI 内容 + 按阶段路由的来源情报） */
export function buildIncubateContext(
  project: IncubationSnapshot,
  stage?: RoutedStage,
): IncubateContextPayload {
  return {
    blueprint: project.blueprint as unknown as Record<string, unknown>,
    stage_contents: project.stage_contents as unknown as Record<string, unknown>,
    ai_content: project.ai_content as unknown as Record<string, unknown>,
    // 来源产物按本阶段路由表注入 sources_text：后端 _ctx_text 会带进这次生成
    sources_text: composeSourcesText(
      project,
      stage,
      (project.ai_content as Record<string, any> | undefined)?.source_dim_routing,
    ),
  };
}

/** 蓝图摘要行（诊断文本第一段） */
function blueprintBits(project: IncubationProject): string[] {
  const bp = (project.blueprint ?? {}) as Record<string, any>;
  return [
    bp.channel ? `频道：${bp.channel}` : '',
    bp.category ? `分类：${bp.category}` : '',
    Array.isArray(bp.core_genres) && bp.core_genres.length ? `流派：${bp.core_genres.join('、')}` : '',
    Array.isArray(bp.key_tags) && bp.key_tags.length ? `标签：${bp.key_tags.join('、')}` : '',
    bp.title ? `书名：${bp.title}` : '',
    bp.intro ? `简介：${String(bp.intro).slice(0, 160)}` : '',
  ].filter(Boolean);
}

/**
 * 阶段诊断文本：蓝图 + 各已填阶段摘要 + 当前阶段完整内容 + 来源资料（节选）。
 * currentStage 的内容单独完整携带（用户对话时不会重复贴它）。
 */
export function buildStageDiagnosisText(project: IncubationProject, currentStage: IncubationStageKey): string {
  const lines: string[] = [];
  const bpBits = blueprintBits(project);
  if (bpBits.length) lines.push(`【作品蓝图】\n${bpBits.join('；')}`);

  const stageOrder: IncubationStageKey[] = [
    'category', 'title', 'intro', 'world', 'gold_finger', 'characters', 'outline',
  ];
  const parts: string[] = [];
  for (const s of stageOrder) {
    if (s === currentStage) continue;
    const t = stageTextOf(project, s, 500);
    if (t) parts.push(`【${stageLabel(s)}】\n${t}`);
  }
  if (parts.length) lines.push(`【各阶段已确定内容（诊断时交叉对照，矛盾要点名）】\n${parts.join('\n\n')}`);

  const cur = stageTextOf(project, currentStage, 2200);
  if (cur) {
    lines.push(`【当前阶段「${stageLabel(currentStage)}」内容】\n${cur}`);
  }

  const st = composeSourcesText(project);
  if (st) lines.push(`【来源阶段产物（节选）】\n${st.slice(0, 1500)}`);

  return lines.join('\n\n');
}

/**
 * 阶段前置依赖（与后端 PREREQ_STAGES 一致，v2 流水线顺序，2026-09-17 用户确认）：
 * category → title → intro → world → gold_finger → characters → outline。
 * 前置阶段没内容时不允许 AI 生成——避免模型拿空上下文产出垃圾。
 * 注：书名与简介是合并 UI 阶段，数据层分 title/intro 两个 key，依赖链上相邻。
 */
export const STAGE_PREREQS: Partial<Record<IncubationStageKey, IncubationStageKey[]>> = {
  title: ['category'],
  intro: ['title'],
  world: ['title', 'intro'],
  gold_finger: ['world'],
  characters: ['gold_finger'],
  outline: ['characters'],
};

/** 某阶段是否已有内容（AI 生成/已确认 / draft / fields / 蓝图字段任一非空） */
export function stageHasContent(project: IncubationProject, stage: IncubationStageKey): boolean {
  // AI 生成内容（含未采纳的 generated）也算「有内容」：全自动流水线连续执行时
  // 不做采纳，若只认蓝图/fields，第 2 步起就会被前置门禁拦死。generated 本身
  // 会经上下文传给后续步骤（_ctx_text / buildStageDiagnosisText），作前置是合理的。
  const ai = (project.ai_content as Record<string, any>)?.[stage] ?? {};
  if (typeof ai.accepted === 'string' && ai.accepted.trim()) return true;
  if (typeof ai.generated === 'string' && ai.generated.trim()) return true;
  if (stage === 'category') {
    const bp = (project.blueprint ?? {}) as Record<string, any>;
    // 短篇不分男女频：只要求题材（此前要求频道，短篇标题生成被误拦）
    if (bp.story_length === 'short') return Boolean(String(bp.category ?? '').trim());
    return Boolean(String(bp.channel ?? '').trim() && String(bp.category ?? '').trim());
  }
  const c = (project.stage_contents as Record<string, any>)?.[stage] ?? {};
  if (typeof c.draft === 'string' && c.draft.trim()) return true;
  if (c.fields && typeof c.fields === 'object') {
    if (Object.values(c.fields as Record<string, unknown>).some((v) => typeof v === 'string' && String(v).trim())) {
      return true;
    }
  }
  const bp = (project.blueprint ?? {}) as Record<string, any>;
  if (stage === 'title') return Boolean(String(bp.title ?? '').trim());
  if (stage === 'intro') return Boolean(String(bp.lead ?? bp.intro ?? '').trim());
  return false;
}

/** 检查阶段生成的前置：返回未满足的前置阶段中文名（空数组 = 可生成） */
export function checkStagePrereqs(project: IncubationProject, stage: IncubationStageKey): string[] {
  const missing: string[] = [];
  const isShort = project.blueprint?.story_length === 'short';
  for (const pre of STAGE_PREREQS[stage] ?? []) {
    // 短篇没有世界观/金手指：人设前置金手指是误拦（后端早已豁免，前端没同步）
    if (isShort && (pre === 'world' || pre === 'gold_finger')) continue;
    if (!stageHasContent(project, pre)) missing.push(stageLabel(pre));
  }
  // 书名与简介合并成一个 UI 阶段后，title/intro 两个数据键映射到同一个中文名，
  // 不去重就会念成「前置阶段未完成：书名与简介、书名与简介还没有内容」。
  return [...new Set(missing)];
}
