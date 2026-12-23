/**
 * deconExport —— 拆书详情导出：文档模型（blocks）+ TXT / Markdown / HTML 三格式渲染
 *
 * 与扫榜拆书结果弹窗「所见即所导」：数据源就是结果弹窗同一份 cov / genes，
 * 字段口径（axios camelCase 与后端 snake_case 双格式）与 buildDeconDetail 保持一致；
 * 知识资产一节复用 deconAssets 的 extractDeconAssets / styleReadout，不另起一套口径。
 *
 * 刻意不同处（文档不是弹窗，不受版面挤压）：
 * - 人设卡不截前 8 个、逐段章纲不截每段 30 章、可复用手法带出悬停才看得到的说明；
 * - 台账按「结论行 + 明细行」压平成纯文本，不做限高滚动。
 *
 * 排版放前端而不是后端：导出内容 = 抽屉里看到的内容，改显示字段时不用改两处。
 * 后端（POST /api/v1/inspiration/deconstruct/export）只负责文件名净化 + 落盘。
 */
import {
  extractDeconAssets,
  isResolved,
  ch as chNum,
  styleReadout,
  groupRelations,
  classifyRelation,
  REL_CATEGORY_META,
  mentionCount,
  mentionUnit,
  type DeconAssets,
} from './deconAssets';
import { dsStatic } from '@/design-system/tokens';

export type DeconExportFormat = 'txt' | 'md' | 'html';

/** 导出文档的最小块模型：够表达拆书详情的层级，又能在三种格式间机械翻译 */
export type DeconDocBlock =
  | { type: 'h1'; text: string }
  | { type: 'h2'; text: string }
  | { type: 'h3'; text: string }
  | { type: 'h4'; text: string }
  /** 眉批/提示行（导出时间、降级说明） */
  | { type: 'meta'; text: string }
  | { type: 'p'; text: string }
  | { type: 'kv'; k: string; v: string }
  | { type: 'li'; text: string; indent?: number }
  | { type: 'tags'; items: string[]; prefix?: string }
  | { type: 'hr' };

export interface DeconExportInput {
  title: string;
  /** 详情抽屉里的摘要行（字数/入库章数/缺章/爽点间隔/知识资产…），复用组件已算好的那份 */
  summaryParts?: string[];
  cov?: Record<string, unknown> | null;
  genes?: Record<string, unknown> | null;
  logs?: string[];
  includeLogs?: boolean;
}

/** 连续的 kv/li/tags 归成一段：txt/md 里它们是一张紧凑清单，不逐行插空行 */
const isListItem = (b: DeconDocBlock): b is Extract<DeconDocBlock, { type: 'kv' | 'li' | 'tags' }> =>
  b.type === 'kv' || b.type === 'li' || b.type === 'tags';

const pick = (o: Record<string, unknown> | null | undefined, camel: string, snake: string): unknown =>
  o ? (o[camel] ?? o[snake]) : undefined;
const s = (v: unknown): string => (v === null || v === undefined ? '' : String(v).trim());

function nowText(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// ============================================================
// 文档构建
// ============================================================

export function buildDeconExportBlocks(input: DeconExportInput): DeconDocBlock[] {
  const blocks: DeconDocBlock[] = [];
  const cov = (input.cov || {}) as Record<string, unknown>;
  const genes = input.genes || null;
  const report = (cov.report || {}) as Record<string, unknown>;
  const opening = (cov.opening || {}) as Record<string, unknown>;
  const pacing = (cov.pacing || {}) as Record<string, unknown>;
  const outlines: Record<string, unknown>[] = Array.isArray(cov.outlineSegments)
    ? (cov.outlineSegments as Record<string, unknown>[])
    : Array.isArray(cov.outline_segments)
      ? (cov.outline_segments as Record<string, unknown>[])
      : [];
  const openingChapters: Record<string, unknown>[] = Array.isArray(opening.chapters)
    ? (opening.chapters as Record<string, unknown>[])
    : [];
  const techniques: Record<string, unknown>[] = Array.isArray(report.reusableTechniques)
    ? (report.reusableTechniques as Record<string, unknown>[])
    : Array.isArray(report.reusable_techniques)
      ? (report.reusable_techniques as Record<string, unknown>[])
      : Array.isArray(genes?.tropeTags)
        ? (genes.tropeTags as Record<string, unknown>[])
        : Array.isArray(genes?.trope_tags)
          ? (genes.trope_tags as Record<string, unknown>[])
          : [];
  const gf = (report.goldenFinger || report.golden_finger || null) as Record<string, unknown> | null;
  const cpf = (report.coolPointFormula || report.cool_point_formula || null) as Record<string, unknown> | null;
  const charsList: Record<string, unknown>[] = Array.isArray(report.characters)
    ? (report.characters as Record<string, unknown>[])
    : [];
  const hasV3 = !!(report.genre_track || report.genreTrack || outlines.length);
  const avgCool = pick(pacing, 'avgCoolInterval', 'avg_cool_interval');
  const assets = extractDeconAssets(cov);

  // ── 抬头 ──
  blocks.push({ type: 'h1', text: `《${input.title || '未命名'}》拆书详情` });
  const overview = (input.summaryParts || []).filter(Boolean);
  blocks.push({
    type: 'meta',
    text: [`导出时间：${nowText()}`, overview.length ? `概览：${overview.join(' · ')}` : '']
      .filter(Boolean)
      .join('｜'),
  });
  if (!hasV3 && !assets) {
    blocks.push({
      type: 'meta',
      text: '本条为旧版拆书结果（仅有文学四维基因），点「重新拆书」可按行业拆书方法论重拆出章纲与商业拆解。',
    });
  }

  // ── ① 全书商业拆解 ──
  if (hasV3) {
    blocks.push({ type: 'h2', text: '① 全书商业拆解' });
    (
      [
        ['题材赛道', report.genre_track || report.genreTrack],
        ['一句话主线', report.one_line_story || report.oneLineStory],
        ['情绪价值', report.emotion_value || report.emotionValue],
      ] as [string, any][]
    ).forEach(([k, v]) => {
      if (s(v)) blocks.push({ type: 'kv', k, v: s(v) });
    });

    if (gf) {
      blocks.push({ type: 'h3', text: `金手指逻辑卡${gf.name ? ` · ${s(gf.name)}` : ''}` });
      (
        [
          ['登场时机', gf.debut],
          ['运作方式', gf.mechanism],
          ['限制代价', gf.cost_limit || gf.costLimit],
          ['升级路径', gf.upgrade_path || gf.upgradePath],
          ['如何服务剧情', gf.serves_plot || gf.servesPlot],
        ] as [string, unknown][]
      ).forEach(([k, v]) => {
        if (s(v)) blocks.push({ type: 'kv', k, v: s(v) });
      });
    }

    if (charsList.length) {
      blocks.push({ type: 'h3', text: '人设卡（表面 vs 实际）' });
      charsList.forEach((c: Record<string, unknown>) => {
        const line = [
          `${c.role || '角色'}·${c.name || '?'}`,
          s(c.surface) && `表面：${s(c.surface)}`,
          s(c.actual) && `实际：${s(c.actual)}`,
          s(c.function) && `功能：${s(c.function)}`,
        ]
          .filter(Boolean)
          .join('｜');
        blocks.push({ type: 'li', text: line });
      });
    }

    if (cpf) {
      blocks.push({ type: 'h3', text: '爽点公式' });
      const types: string[] = Array.isArray(cpf.types) ? (cpf.types as unknown[]).map(String).filter(Boolean) : [];
      if (types.length) blocks.push({ type: 'tags', items: types, prefix: '爽点类型' });
      (
        [
          ['触发公式', pick(cpf, 'triggerPattern', 'trigger_pattern')],
          ['间隔规律', cpf.interval],
        ] as [string, unknown][]
      ).forEach(([k, v]) => {
        if (s(v)) blocks.push({ type: 'kv', k, v: s(v) });
      });
      if (avgCool) {
        const found = pick(pacing, 'chaptersFound', 'chapters_found') || 0;
        const coolChs: unknown[] = (pick(pacing, 'coolPointChapters', 'cool_point_chapters') as unknown[]) || [];
        blocks.push({
          type: 'kv',
          k: '机械统计',
          v: `本章库 ${found} 章中 ${coolChs.length} 章有爽点，平均间隔 ${avgCool} 章（间隔基于 AI 自报的爽点标注计算，供参考，不宜当硬指标）`,
        });
      }
      const topEmotions: [string, number][] = (pick(pacing, 'topEmotions', 'top_emotions') as [string, number][]) || [];
      if (Array.isArray(topEmotions) && topEmotions.length) {
        blocks.push({
          type: 'kv',
          k: '高频情绪',
          v: topEmotions.map(([e, n]) => `${e}×${n}`).join('、'),
        });
      }
    }

    if (s(report.pacing_summary || report.pacingSummary)) {
      blocks.push({ type: 'kv', k: '节奏规律', v: s(report.pacing_summary || report.pacingSummary) });
    }

    const as = (report.authorStyle || report.author_style || null) as Record<string, unknown> | null;
    if (as) {
      const sig = Array.isArray(as.signature) ? (as.signature as unknown[]).join('、') : as.signature;
      const hp = as.humor_pattern || as.humorPattern;
      const wa = as.weird_appetite || as.weirdAppetite;
      const ba = as.borrow_advice || as.borrowAdvice;
      if (s(sig) || s(hp) || s(wa) || s(ba)) {
        blocks.push({ type: 'h3', text: '作者风格卡' });
        (
          [
            ['签名风格', sig],
            ['幽默规律', hp],
            ['猎奇倾向', wa],
            ['借鉴建议', ba],
          ] as [string, unknown][]
        ).forEach(([k, v]) => {
          if (s(v)) blocks.push({ type: 'kv', k, v: s(v) });
        });
      }
    }

    if (techniques.length) {
      blocks.push({ type: 'h3', text: `可复用手法（${techniques.length} 条）` });
      techniques.forEach((t: Record<string, unknown>) => {
        const dim = (t.dimension as string) || '其他';
        const desc = s(t.description);
        blocks.push({
          type: 'li',
          text: `${dim} · ${s(t.label) || '未命名手法'}${desc ? `：${desc}` : ''}`,
        });
      });
    }
  }

  // ── ② 开篇精拆（黄金前五章） ──
  if (openingChapters.length) {
    blocks.push({ type: 'h2', text: '② 开篇精拆（黄金前五章）' });
    if (s(opening.opening_summary || opening.openingSummary)) {
      blocks.push({ type: 'kv', k: '开篇设计', v: s(opening.opening_summary || opening.openingSummary) });
    }
    openingChapters.forEach((c: Record<string, unknown>) => {
      const no = pick(c, 'chapterNo', 'chapter_no');
      const ht = pick(c, 'hookType', 'hook_type');
      blocks.push({
        type: 'h3',
        text: `第${no ?? '?'}章 ${c.title || ''}${ht && ht !== '无' ? `（${ht}钩子）` : ''}`.trim(),
      });
      (
        [
          ['核心任务', pick(c, 'coreGoal', 'core_goal')],
          ['开篇钩子', pick(c, 'openingHook', 'opening_hook')],
          ['核心冲突', c.conflict],
          ['爽点/情绪点', pick(c, 'coolPoint', 'cool_point')],
          ['章末卡点', pick(c, 'endingHook', 'ending_hook')],
          ['可复用技巧', c.reusable],
        ] as [string, unknown][]
      ).forEach(([k, v]) => {
        if (s(v)) blocks.push({ type: 'kv', k, v: s(v) });
      });
    });
  }

  // ── ③ 逐段章纲（导出不截段内章数：文档没有版面限制） ──
  if (outlines.length) {
    blocks.push({
      type: 'h2',
      text: '③ 逐段章纲（情节 → 情绪 → 读者反应 → 章末钩子）',
    });
    outlines.forEach((sg: Record<string, unknown>, i: number) => {
      const chs: Record<string, unknown>[] = Array.isArray(sg.chapters) ? (sg.chapters as Record<string, unknown>[]) : [];
      blocks.push({
        type: 'h3',
        text:
          `第 ${sg.index ?? i + 1}/${outlines.length} 段` +
          `${sg.chapter ? ` · ${sg.chapter}` : ''}` +
          `${chs.length ? ` · ${chs.length} 章` : ''}`,
      });
      const segSum = s(sg.segment_summary || sg.segmentSummary);
      if (segSum) blocks.push({ type: 'kv', k: '本段剧情', v: segSum });
      chs.forEach((c: Record<string, unknown>) => {
        const no = pick(c, 'chapterNo', 'chapter_no');
        const hookType = pick(c, 'hookType', 'hook_type');
        const flags = [
          pick(c, 'coolPoint', 'cool_point') ? '爽点' : '',
          hookType && hookType !== '无' ? hookType : '',
        ]
          .filter(Boolean)
          .join(' · ');
        blocks.push({
          type: 'h4',
          text: `${no ? `第${no}章` : ''} ${c.title || ''}${flags ? `［${flags}］` : ''}`.trim(),
        });
        if (s(c.summary)) blocks.push({ type: 'p', text: s(c.summary) });
        if (s(pick(c, 'goal', 'goal'))) {
          blocks.push({ type: 'kv', k: '叙事任务', v: s(pick(c, 'goal', 'goal')) });
        }
        const emotions: Record<string, unknown>[] = (pick(c, 'emotionPoints', 'emotion_points') as Record<string, unknown>[]) || [];
        emotions.forEach((ep: Record<string, unknown>) => {
          const react = s(pick(ep, 'readerReaction', 'reader_reaction'));
          const tech = s(ep.technique);
          blocks.push({
            type: 'li',
            indent: 1,
            text: `${s(ep.plot)}〔${s(ep.emotion)}〕${react}${tech ? `｜手法：${tech}` : ''}`,
          });
        });
        if (s(c.hook)) blocks.push({ type: 'kv', k: '钩子', v: s(c.hook) });
        const coolDesc = s(pick(c, 'coolDesc', 'cool_desc'));
        if (coolDesc) blocks.push({ type: 'kv', k: '爽点链', v: coolDesc });
        const mech = s(pick(c, 'hookMechanism', 'hook_mechanism'));
        if (mech) blocks.push({ type: 'kv', k: '为什么钩得住', v: mech });
        const chTechs: Record<string, unknown>[] = (pick(c, 'techniques', 'techniques') as Record<string, unknown>[]) || [];
        chTechs.forEach((t: Record<string, unknown>) => {
          const reuse = s(pick(t, 'reuse', 'reuse'));
          blocks.push({
            type: 'li',
            indent: 1,
            text: `手法 ${s(t.name) || '未命名'}：${s(pick(t, 'how', 'how'))}${reuse ? `（可复用：${reuse}）` : ''}`,
          });
        });
      });
    });
  }

  // ── ④ 知识资产 ──
  if (assets) blocks.push(...assetBlocks(assets));

  if (outlines.length === 0 && cov.cached_full) {
    blocks.push({ type: 'meta', text: '本书为整体缓存载入（此前已拆过）。' });
  }

  // ── 附：拆书过程日志（可选） ──
  const logs = Array.isArray(input.logs) ? input.logs : [];
  if (input.includeLogs && logs.length) {
    blocks.push({ type: 'hr' });
    blocks.push({ type: 'h2', text: '附：拆书过程日志' });
    logs.forEach((t) => blocks.push({ type: 'li', text: t }));
  }

  return blocks;
}

/** 知识资产 → 文档块（事件卡 / 轨迹 / 伏笔 / 世界观 / 势力 / 实体 / 关系 / 恶趣味 / 文风样本） */
function assetBlocks(a: DeconAssets): DeconDocBlock[] {
  const b: DeconDocBlock[] = [];
  b.push({ type: 'h2', text: '④ 知识资产' });

  // 剧情事件卡
  if (a.eventCards.length) {
    const stages = [...new Set(a.eventCards.map((c) => c.stage).filter(Boolean))] as string[];
    b.push({ type: 'h3', text: `剧情事件卡（${a.eventCards.length} 个 · 事件级桥段，可直接借鉴）` });
    b.push({ type: 'p', text: `剧情骨架：${stages.join(' → ') || '未标注阶段'}` });
    a.eventCards.forEach((ev, i) => {
      b.push({
        type: 'li',
        text: [ev.stage || `事件${i + 1}`, ev.scale, ev.title].filter(Boolean).join(' ｜ '),
      });
      if (ev.storyline) b.push({ type: 'li', indent: 1, text: `主线：${ev.storyline}` });
      if (ev.highlights?.length) {
        b.push({ type: 'li', indent: 1, text: `爽点：${ev.highlights.join('、')}` });
      }
      if (ev.hooks?.length) b.push({ type: 'li', indent: 1, text: `钩子：${ev.hooks.join('、')}` });
      if (ev.tags?.length) b.push({ type: 'li', indent: 1, text: `标签：${ev.tags.join('、')}` });
    });
  }

  // 角色出场轨迹（图形导不出来，压成统计行）
  const timelineEntries = Object.entries(a.characterTimelines);
  if (timelineEntries.length) {
    const allCh = timelineEntries.flatMap(([, ps]) => ps.map((p) => p.chapter)).filter((n) => chNum(n) > 0);
    const min = allCh.length ? Math.min(...allCh) : 0;
    const max = allCh.length ? Math.max(...allCh) : 0;
    b.push({ type: 'h3', text: `角色出场轨迹（${timelineEntries.length} 人）` });
    b.push({
      type: 'p',
      text: `出场章区间：第 ${min}-${max} 章（情绪强度 0-100，峰值即该角色最抓人的时刻）`,
    });
    [...timelineEntries]
      .sort((x, y) => y[1].length - x[1].length)
      .forEach(([name, pts]) => {
        const peaks = pts.filter((p) => (p.climax_level ?? p.climaxLevel) === '大高潮').length;
        const vals = pts.map((p) => chNum(p.emotion_intensity ?? p.emotionIntensity)).filter((v) => v > 0);
        const sorted = [...pts].sort((x, y) => x.chapter - y.chapter);
        b.push({
          type: 'li',
          text:
            `${name}：出场 ${pts.length} 章（第${sorted[0]?.chapter ?? '?'}-${sorted[sorted.length - 1]?.chapter ?? '?'}章）` +
            `${peaks ? ` · 大高潮 ${peaks} 次` : ''}` +
            `${vals.length ? ` · 情绪峰值 ${Math.max(...vals)}` : ''}`,
        });
      });
  }

  // 伏笔台账
  if (a.foreshadows.length) {
    const rows = a.foreshadows.map((f) => ({
      f,
      setup: chNum(f.setup_chapter ?? f.setupChapter),
      payoff: chNum(f.payoff_chapter ?? f.payoffChapter),
    }));
    const done = rows.filter((r) => isResolved(r.f.status)).length;
    // 与抽屉同款：轴上限取台账真实最大章号，去掉旧版 Math.max(20, …) 硬下限
    const chapterNums = rows.flatMap((r) => [r.setup, r.payoff]).filter((n) => n > 0);
    const axisMax = chapterNums.length ? Math.max(...chapterNums) : 0;
    b.push({ type: 'h3', text: `伏笔台账（${a.foreshadows.length} 条）` });
    b.push({
      type: 'p',
      text:
        `已回收 ${done} · 未收口 ${rows.length - done}` +
        `${rows.length ? `（回收率 ${Math.round((done / rows.length) * 100)}%）` : ''}` +
        (chapterNums.length ? ` · 最长跨至第 ${axisMax} 章` : ''),
    });
    [...rows]
      .sort((x, y) => Number(isResolved(x.f.status)) - Number(isResolved(y.f.status)) || x.setup - y.setup)
      .forEach(({ f, setup, payoff }) => {
        const resolved = isResolved(f.status);
        b.push({
          type: 'li',
          text:
            `${f.status || '埋设'}｜${f.title}` +
            `${setup ? ` 第${setup}章埋` : ''}` +
            `${payoff ? ` → 第${payoff}章收` : resolved ? '' : ' → 未回收'}`,
        });
        if (s(f.setup)) b.push({ type: 'li', indent: 1, text: `埋设：${s(f.setup)}` });
        if (resolved && s(f.payoff)) b.push({ type: 'li', indent: 1, text: `回收：${s(f.payoff)}` });
      });
  }

  // 世界观体系
  if (a.worldRules.length) {
    const core = a.worldRules.filter((r) => r.is_core_law).length;
    b.push({ type: 'h3', text: `世界观体系（${a.worldRules.length} 条 · 按首次揭示章排序）` });
    b.push({
      type: 'p',
      text: `核心法则 ${core} 条，其余为体系细则 —— 金手指能不能复用，看的是规则有没有代价和边界`,
    });
    a.worldRules.forEach((r) => {
      b.push({
        type: 'li',
        text: `${r.is_core_law ? '核心法则' : '规则'}｜${r.rule_name}` +
          `${chNum(r.first_chapter) ? `（第${r.first_chapter}章首现）` : ''}`,
      });
      const lastDesc = (r.descriptions ?? []).slice(-1)[0];
      if (lastDesc?.description) b.push({ type: 'li', indent: 1, text: lastDesc.description });
      if (r.conflict_seed) b.push({ type: 'li', indent: 1, text: `⚔ 矛盾种子：${r.conflict_seed}` });
      if (r.bound_to_protagonist) b.push({ type: 'li', indent: 1, text: `🔗 绑定主角：${r.bound_to_protagonist}` });
      if (r.lifestyle) b.push({ type: 'li', indent: 1, text: `🍚 烟火气：${r.lifestyle}` });
      if ((r.descriptions?.length ?? 0) > 1) {
        b.push({ type: 'li', indent: 1, text: `（全书共 ${r.descriptions!.length} 次揭示/深化，上列为最新一次）` });
      }
    });
  }

  // 势力格局
  if (a.factions.length) {
    const hostile = a.factions.filter((f) => (f.stances ?? []).some((x) => String(x.stance).includes('敌对'))).length;
    b.push({ type: 'h3', text: `势力格局（${a.factions.length} 方 · 按提及次数排序）` });
    b.push({ type: 'p', text: `与主角出现过敌对立场的 ${hostile} 方 —— 对立面的厚度决定冲突上限` });
    a.factions
      .slice()
      .sort((x, y) => mentionCount(y) - mentionCount(x))
      .forEach((f) => {
        b.push({
          type: 'li',
          text: `${f.name}${f.nature ? `（${f.nature}）` : ''}${mentionCount(f) ? ` · 提及 ${mentionCount(f)} ${mentionUnit(f)}` : ''}`,
        });
      if (f.power_level) b.push({ type: 'li', indent: 1, text: `实力：${f.power_level}` });
      if (f.stances?.length) {
        b.push({
          type: 'li',
          indent: 1,
          text: `立场轨迹：${f.stances.map((x) => `${chNum(x.chapter_no) ? `第${x.chapter_no}章 ` : ''}${x.stance}`).join(' → ')}`,
        });
      }
      if (f.conflicts?.length) {
        b.push({ type: 'li', indent: 1, text: `核心冲突：${f.conflicts.map((x) => x.conflict).join('；')}` });
      }
    });
  }

  // 实体图谱
  if (a.entities.length) {
    const byKind = new Map<string, typeof a.entities>();
    a.entities.forEach((e) => {
      const k = e.kind || '其他';
      if (!byKind.has(k)) byKind.set(k, []);
      byKind.get(k)!.push(e);
    });
    const groups = [...byKind.entries()].sort((x, y) => y[1].length - x[1].length);
    const top = [...a.entities].sort((x, y) => mentionCount(y) - mentionCount(x))[0];
    b.push({ type: 'h3', text: `实体图谱（${a.entities.length} 个 · 按类型分组）` });
    b.push({
      type: 'p',
      text: [
        top
          ? `${mentionUnit(top) === '次' ? '着墨最多' : '命中段最多'}：${top.name}（${mentionCount(top)} ${mentionUnit(top)}）`
          : '',
        groups.map(([k, v]) => `${k} ${v.length}`).join(' / '),
      ]
        .filter(Boolean)
        .join(' · '),
    });
    groups.forEach(([kind, list]) => {
      b.push({ type: 'h4', text: `${kind}（${list.length} 个）` });
      [...list]
        .sort((x, y) => mentionCount(y) - mentionCount(x))
        .forEach((e) => {
          const meta = [
            mentionCount(e) > 1 ? `×${mentionCount(e)}${mentionUnit(e)}` : '',
            chNum(e.first_segment ?? e.firstSegment) ? `段${e.first_segment ?? e.firstSegment}` : '',
          ]
            .filter(Boolean)
            .join(' · ');
          b.push({
            type: 'li',
            text: `${e.name}${meta ? `（${meta}）` : ''}${e.note ? `：${e.note}` : ''}`,
          });
        });
    });
  }

  // 关系网（发起方 → 目标卡片两级聚合，与详情抽屉同一份 groupRelations）
  if (a.relations.length) {
    const hubs = groupRelations(a.relations);
    const targetCount = new Set(a.relations.map((r) => r.to || '未命名')).size;
    b.push({ type: 'h3', text: `关系网（${a.relations.length} 条 · 发起方 ${hubs.length} 个）` });
    b.push({
      type: 'p',
      text: `关联角色/组织 ${targetCount} 个 · 话语权最重：${hubs
        .slice(0, 3)
        .map((h) => `${h.from}（${h.total} 条）`)
        .join('、')}`,
    });
    hubs.forEach((hub) => {
      b.push({
        type: 'li',
        text: `${hub.from} 人际矩阵 · ${hub.total} 条 → ${hub.cards.length + hub.minor.length} 人`,
      });
      // 主线卡片：目标 + 多标签（语义大类） + 演进描述
      hub.cards.forEach((c) => {
        const cats = [...new Set(c.types.map((t) => classifyRelation(t)))]
          .map((k) => REL_CATEGORY_META[k].label)
          .join('/');
        b.push({ type: 'li', indent: 1, text: `${c.to}｜${c.types.join('、')}（${cats}）` });
        (c.descs.length ? c.descs : [`共 ${c.types.length} 类关系，未附展开描述`]).forEach((d) =>
          b.push({ type: 'li', indent: 2, text: d }),
        );
      });
      // 单次工具人：文件没有交互，不折叠（折叠=藏信息），只打「单次交互」标记
      hub.minor.forEach((c) => {
        b.push({
          type: 'li',
          indent: 1,
          text: `${c.to}（单次交互）｜${c.types.join('、')}${c.descs[0] ? `｜${c.descs[0]}` : ''}`,
        });
      });
    });
  }

  // 作者恶趣味台账
  if (a.weirdPlots.length) {
    const byType = new Map<string, number>();
    a.weirdPlots.forEach((p) => {
      const t = p.type || '其他';
      byType.set(t, (byType.get(t) ?? 0) + 1);
    });
    const types = [...byType.entries()].sort((x, y) => x[1] - y[1]);
    b.push({ type: 'h3', text: `作者恶趣味台账（${a.weirdPlots.length} 条 · 风格签名证据）` });
    b.push({ type: 'p', text: `偏好：${types.map(([t, n]) => `${t}×${n}`).join(' / ')}` });
    [...a.weirdPlots]
      .sort((x, y) => chNum(x.chapter_no) - chNum(y.chapter_no))
      .forEach((p) => {
        b.push({
          type: 'li',
          text: `${chNum(p.chapter_no) ? `第${p.chapter_no}章` : '章号未标'}｜${p.type || '其他'}｜${p.plot}`,
        });
      });
  }

  // 文风量化 + 原文样本
  if (a.textSamples.length || a.styleStats) {
    b.push({
      type: 'h3',
      text: `文风与原文样本${a.styleStats?.chars ? `（量化基于 ${(a.styleStats.chars / 10000).toFixed(1)} 万字正文）` : ''}`,
    });
    if (a.styleStats) {
      const st = a.styleStats;
      const pct = (v?: number) => (typeof v === 'number' ? `${Math.round(v * 1000) / 10}%` : '—');
      b.push({
        type: 'p',
        text:
          `句均 ${st.avg_sentence_len ?? '—'} 字（中位 ${st.median_sentence_len ?? '—'}／最长 ${st.sentence_len_p90 ?? '—'}）` +
          ` · 对白 ${pct(st.dialogue_char_ratio)} · 段均 ${st.avg_paragraph_len ?? '—'} 字` +
          ` · 感叹 ${pct(st.exclamation_ratio)} · 疑问 ${pct(st.question_ratio)}`,
      });
      styleReadout(st).forEach((t) => b.push({ type: 'li', text: `判读：${t}` }));
    }
    a.textSamples.forEach((sm) => {
      b.push({
        type: 'li',
        text: `${sm.scene}｜${chNum(sm.chapter_no) ? `第${sm.chapter_no}章` : '出处未标'}` +
          `${typeof sm.score === 'number' ? ` · 命中 ${sm.score}` : ''}`,
      });
      if (s(sm.text)) b.push({ type: 'li', indent: 1, text: s(sm.text) });
    });
  }

  return b;
}

// ============================================================
// 三格式渲染
// ============================================================

export function renderDeconDoc(blocks: DeconDocBlock[], format: DeconExportFormat): string {
  if (format === 'txt') return renderTxt(blocks);
  if (format === 'html') return renderHtml(blocks);
  return renderMd(blocks);
}

/** 连续 kv/li/tags 归成一个段落组（组内换行、组间空行），三种格式共用 */
function groupBlocks(blocks: DeconDocBlock[]): Array<{ group: boolean; items: DeconDocBlock[] }> {
  const out: Array<{ group: boolean; items: DeconDocBlock[] }> = [];
  for (const b of blocks) {
    if (isListItem(b)) {
      const last = out[out.length - 1];
      if (last?.group) last.items.push(b);
      else out.push({ group: true, items: [b] });
    } else {
      out.push({ group: false, items: [b] });
    }
  }
  return out;
}

function txtLine(b: DeconDocBlock): string {
  switch (b.type) {
    case 'h1':
      return `${b.text}\n${'='.repeat(46)}`;
    case 'h2':
      return `${b.text}\n${'-'.repeat(46)}`;
    case 'h3':
      return `【${b.text}】`;
    case 'h4':
      return `  【${b.text}】`;
    case 'meta':
    case 'p':
      return b.text;
    case 'kv':
      return `${b.k}：${b.v}`;
    case 'li':
      return `${'  '.repeat(b.indent || 0)}· ${b.text}`;
    case 'tags':
      return `${b.prefix ? `${b.prefix}：` : ''}${b.items.join('、')}`;
    case 'hr':
      return '-'.repeat(46);
    default:
      return '';
  }
}

function renderTxt(blocks: DeconDocBlock[]): string {
  const parts = groupBlocks(blocks).map(({ items }) => items.map(txtLine).join('\n'));
  return `${parts.join('\n\n')}\n`;
}

function mdLine(b: DeconDocBlock): string {
  switch (b.type) {
    case 'h1':
      return `# ${b.text}`;
    case 'h2':
      return `## ${b.text}`;
    case 'h3':
      return `### ${b.text}`;
    case 'h4':
      return `#### ${b.text}`;
    case 'meta':
      return `> ${b.text}`;
    case 'p':
      return b.text;
    case 'kv':
      return `- **${b.k}**：${b.v}`;
    case 'li':
      return `${'  '.repeat(b.indent || 0)}- ${b.text}`;
    case 'tags':
      return `${b.prefix ? `**${b.prefix}**：` : ''}${b.items.join('、')}`;
    case 'hr':
      return '---';
    default:
      return '';
  }
}

function renderMd(blocks: DeconDocBlock[]): string {
  const parts = groupBlocks(blocks).map(({ items }) => items.map(mdLine).join('\n'));
  return `${parts.join('\n\n')}\n`;
}

/** HTML 转义：拆书文本里常见 < >（如「<5 章」）与引号，不转义会破坏结构 */
function esc(v: string): string {
  return String(v)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function renderHtml(blocks: DeconDocBlock[]): string {
  const title = blocks.find((b) => b.type === 'h1');
  const body: string[] = [];
  let ulOpen = false;
  const closeUl = () => {
    if (ulOpen) {
      body.push('</ul>');
      ulOpen = false;
    }
  };
  for (const b of blocks) {
    if (b.type === 'li') {
      if (!ulOpen) {
        body.push('<ul>');
        ulOpen = true;
      }
      body.push(`<li${b.indent ? ` style="padding-left:${b.indent * 1.4}em"` : ''}>${esc(b.text)}</li>`);
      continue;
    }
    closeUl();
    switch (b.type) {
      case 'h1':
        body.push(`<h1>${esc(b.text)}</h1>`);
        break;
      case 'h2':
        body.push(`<h2>${esc(b.text)}</h2>`);
        break;
      case 'h3':
        body.push(`<h3>${esc(b.text)}</h3>`);
        break;
      case 'h4':
        body.push(`<h4>${esc(b.text)}</h4>`);
        break;
      case 'meta':
        body.push(`<p class="meta">${esc(b.text)}</p>`);
        break;
      case 'p':
        body.push(`<p>${esc(b.text)}</p>`);
        break;
      case 'kv':
        body.push(`<p class="kv"><strong>${esc(b.k)}</strong>：${esc(b.v)}</p>`);
        break;
      case 'tags':
        body.push(
          `<p class="tags">${b.prefix ? `<span class="label">${esc(b.prefix)}：</span>` : ''}` +
            b.items.map((t) => `<span class="tag">${esc(t)}</span>`).join('') +
            '</p>',
        );
        break;
      case 'hr':
        body.push('<hr>');
        break;
      default:
        break;
    }
  }
  closeUl();

  const head = title && title.type === 'h1' ? title.text : '拆书详情';
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(head)}</title>
<style>
  body { margin: 0; padding: 24px 16px; background: ${dsStatic['neutral-50']}; color: ${dsStatic['neutral-900']};
         font-family: "Microsoft YaHei", "PingFang SC", -apple-system, "Segoe UI", sans-serif;
         line-height: 1.75; }
  main { max-width: 920px; margin: 0 auto; background: ${dsStatic['neutral-0']}; border: 1px solid ${dsStatic['neutral-200']};
         border-radius: 10px; padding: 28px 34px; }
  h1 { font-size: 24px; margin: 0 0 8px; }
  h2 { font-size: 19px; margin: 26px 0 10px; padding-bottom: 6px; border-bottom: 2px solid ${dsStatic['neutral-200']}; }
  h3 { font-size: 16px; margin: 18px 0 6px; color: ${dsStatic['neutral-900']}; }
  h4 { font-size: 14.5px; margin: 14px 0 4px; color: ${dsStatic['neutral-600']}; }
  p  { margin: 6px 0; }
  .meta { color: ${dsStatic['neutral-400']}; font-size: 13px; }
  .kv { margin: 3px 0; }
  ul { margin: 6px 0; padding-left: 22px; }
  li { margin: 3px 0; }
  hr { border: none; border-top: 1px dashed ${dsStatic['neutral-200']}; margin: 22px 0; }
  .tags { margin: 6px 0; }
  .label { color: ${dsStatic['neutral-400']}; font-size: 13px; margin-right: 6px; }
  .tag { display: inline-block; background: ${dsStatic['brand-50']}; color: ${dsStatic['brand-600']}; border: 1px solid ${dsStatic['brand-100']};
         border-radius: 4px; padding: 0 6px; margin: 0 6px 4px 0; font-size: 12.5px; }
</style>
</head>
<body>
<main>
${body.join('\n')}
</main>
</body>
</html>
`;
}

// ============================================================
// 拆书包（合同 4.23 文件组织）：索引+范围清单 / 总报告 / 黄金三章 /
// 剧情节奏 / 人物设定 / 文风分离，章纲约 150 章一卷，番外单列。
// 单一入口仍是原导出弹窗；数据源与单文件导出同一份 blocks，不另起口径。
// ============================================================

export interface DeconBundleFile { filename: string; content: string }
export const DECON_VOLUME_CHAPTERS = 150;

type Section = { title: string; blocks: DeconDocBlock[] };

function splitSections(blocks: DeconDocBlock[]): Section[] {
  const out: Section[] = [{ title: '', blocks: [] }];
  for (const b of blocks) {
    if (b.type === 'h2') out.push({ title: b.text, blocks: [b] });
    else out[out.length - 1].blocks.push(b);
  }
  return out;
}

/** 取 h3 子节（标题含任一关键词）连同其下内容，直到下一个 h2/h3 */
function pickSubsections(blocks: DeconDocBlock[], keywords: string[]): DeconDocBlock[] {
  const out: DeconDocBlock[] = [];
  let taking = false;
  for (const b of blocks) {
    if (b.type === 'h2') { taking = false; continue; }
    if (b.type === 'h3') taking = keywords.some((k) => b.text.includes(k));
    if (taking) out.push(b);
  }
  return out;
}

const chapterNoOf = (text: string): number => {
  const m = text.match(/第\s*(\d+)\s*章/);
  return m ? Number(m[1]) : 0;
};
const isExtra = (text: string) => /番外|外传|后记|尾声篇/.test(text);

export function buildDeconExportBundle(
  input: DeconExportInput,
  format: DeconExportFormat,
): DeconBundleFile[] {
  const blocks = buildDeconExportBlocks(input);
  const sections = splitSections(blocks);
  const head = sections[0].blocks;
  const byMark = (mark: string) => sections.find((x) => x.title.includes(mark))?.blocks || [];
  const report = byMark('全书商业拆解');
  const opening = byMark('开篇精拆');
  const outlines = byMark('逐段章纲');
  const assets = byMark('知识资产');
  const appendix = sections.filter((x) => x.title.includes('附')).flatMap((x) => x.blocks);
  const ext = format;
  const files: { name: string; blocks: DeconDocBlock[]; scope: string }[] = [];
  const push = (name: string, blks: DeconDocBlock[], scope: string) => {
    if (blks.some((b) => b.type !== 'h1' && b.type !== 'meta')) files.push({ name, blocks: blks, scope });
  };

  // 01 总报告：商业拆解整节
  push(`01_总报告.${ext}`, [...head, ...report], '题材赛道/一句话主线/金手指/爽点公式/可复用手法等全书结论');
  // 02 黄金三章：开篇精拆只取前三章（第 4-5 章在总报告口径外，索引明示）
  const golden: DeconDocBlock[] = [];
  let takeGolden = true;
  for (const b of opening) {
    if (b.type === 'h3') takeGolden = chapterNoOf(b.text) >= 1 && chapterNoOf(b.text) <= 3;
    if (b.type === 'h2' || takeGolden) golden.push(b);
  }
  push(`02_黄金三章.${ext}`,
    [{ type: 'h1', text: `《${input.title || '未命名'}》黄金三章` },
     { type: 'meta', text: '开篇精拆前三章；第 4-5 章精拆未单独成文件，见逐章章纲对应章。' },
     ...golden.filter((b) => b.type !== 'h2')],
    '开篇前三章逐章钩子/冲突/爽点/章末卡点');
  // 03 剧情节奏：爽点公式+节奏规律（总报告内）+ 剧情事件卡/伏笔台账（知识资产内）
  const rhythmKv = report.filter(
    (b) => (b.type === 'kv' && /节奏|机械统计|高频情绪/.test(b.k)));
  push(`03_剧情节奏.${ext}`,
    [{ type: 'h1', text: `《${input.title || '未命名'}》剧情节奏` },
     ...pickSubsections(report, ['爽点公式']), ...rhythmKv,
     ...pickSubsections(assets, ['剧情事件卡', '伏笔台账'])],
    '爽点公式/间隔统计/节奏规律/剧情事件卡/伏笔台账');
  // 04 人物设定：人设卡 + 轨迹/关系网/实体/势力
  push(`04_人物设定.${ext}`,
    [{ type: 'h1', text: `《${input.title || '未命名'}》人物设定` },
     ...pickSubsections(report, ['人设卡']),
     ...pickSubsections(assets, ['角色出场轨迹', '关系网', '实体图谱', '势力格局', '世界观体系'])],
    '人设卡/出场轨迹/关系网/实体/势力/世界观');
  // 05 文风：作者风格卡 + 文风量化与样本
  push(`05_文风.${ext}`,
    [{ type: 'h1', text: `《${input.title || '未命名'}》文风` },
     ...pickSubsections(report, ['作者风格卡']),
     ...pickSubsections(assets, ['文风与原文样本', '恶趣味'])],
    '作者风格卡/文风量化/原文样本（样本为拆书摘录，非源书全文）');

  // 章纲分卷：按章号约 150 章一卷，番外单列；无章号的归入其所在卷末尾
  type Chap = { no: number; extra: boolean; blocks: DeconDocBlock[] };
  const chaps: Chap[] = [];
  let cur: Chap | null = null;
  for (const b of outlines) {
    if (b.type === 'h4') {
      cur = { no: chapterNoOf(b.text), extra: isExtra(b.text), blocks: [b] };
      chaps.push(cur);
    } else if (cur && b.type !== 'h2' && b.type !== 'h3') cur.blocks.push(b);
  }
  const main = chaps.filter((c) => !c.extra);
  const extras = chaps.filter((c) => c.extra);
  const maxNo = main.reduce((m, c) => Math.max(m, c.no), 0);
  const volCount = Math.max(1, Math.ceil((maxNo || main.length) / DECON_VOLUME_CHAPTERS));
  for (let v = 0; v < volCount; v++) {
    const lo = v * DECON_VOLUME_CHAPTERS + 1;
    const hi = (v + 1) * DECON_VOLUME_CHAPTERS;
    const inVol = main.filter((c) => (c.no ? c.no >= lo && c.no <= hi : v === volCount - 1));
    if (!inVol.length) continue;
    push(`章纲_第${String(v + 1).padStart(2, '0')}卷_第${lo}-${hi}章.${ext}`,
      [{ type: 'h1', text: `《${input.title || '未命名'}》逐章章纲 第 ${lo}-${hi} 章` },
       { type: 'meta', text: `本卷 ${inVol.length} 章章纲（约 ${DECON_VOLUME_CHAPTERS} 章一卷）。` },
       ...inVol.flatMap((c) => c.blocks)],
      `第 ${lo}-${hi} 章逐章章纲（本卷实际 ${inVol.length} 章）`);
  }
  if (extras.length) {
    push(`章纲_番外.${ext}`,
      [{ type: 'h1', text: `《${input.title || '未命名'}》番外章纲` },
       { type: 'meta', text: `番外/外传共 ${extras.length} 章，单列不混入正文章纲卷。` },
       ...extras.flatMap((c) => c.blocks)],
      `番外/外传 ${extras.length} 章章纲`);
  }
  if (appendix.length) push(`附_拆书过程日志.${ext}`, appendix, '拆书过程日志（可选附带）');

  // 00 索引 + 范围清单：含什么/不含什么明示，缺项不凑数
  const cov = (input.cov || {}) as Record<string, unknown>;
  const degraded: string[] = Array.isArray(cov.degraded) ? (cov.degraded as unknown[]).map(String) : [];
  const indexBlocks: DeconDocBlock[] = [
    { type: 'h1', text: `《${input.title || '未命名'}》拆书包索引` },
    { type: 'meta', text: `导出时间：${nowText()}｜共 ${files.length + 1} 个文件` },
    { type: 'h2', text: '文件清单' },
    { type: 'li', text: `00_索引与范围清单.${ext}：本文件` },
    ...files.map((f) => ({ type: 'li' as const, text: `${f.name}：${f.scope}` })),
    { type: 'h2', text: '范围清单' },
    { type: 'kv', k: '包含', v: '拆书结论与章纲：总报告、黄金三章、剧情节奏、人物设定、文风、逐章章纲（约150章一卷）、番外章纲（如有）' },
    { type: 'kv', k: '不包含', v: '源书全文、拆书缓存与中间数据、未拆章节的正文；文风样本仅为拆书摘录片段' },
    { type: 'kv', k: '章纲覆盖', v: `正文 ${main.length} 章${maxNo ? `（最大章号 ${maxNo}）` : ''}，番外 ${extras.length} 章` },
    ...(degraded.length
      ? [{ type: 'kv' as const, k: '降级/缺项', v: degraded.join('；') }]
      : [{ type: 'kv' as const, k: '降级/缺项', v: '无记录' }]),
  ];
  return [
    { filename: `00_索引与范围清单.${ext}`, content: renderDeconDoc(indexBlocks, format) },
    ...files.map((f) => ({ filename: f.name, content: renderDeconDoc(f.blocks, format) })),
  ];
}
