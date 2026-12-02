/**
 * deconDimensions —— 拆书情报的「维度」单一事实来源（V26.9）
 *
 * 一份维度定义，两处消费：
 *  - 来源提炼面板：勾选投喂哪些维度（含预算裁剪）
 *  - 下游 6 个阶段（分类/书名/简介/世界观/金手指/人设/大纲）：按 STAGE_DIM_ROUTING
 *    各取所需地注入素材卡 coverage —— 过去这些阶段拿到的是 genes JSON 的四维基因，
 *    花几十秒拆出来的报告/世界观/事件卡压根没进生成上下文。
 *
 * 依据（Anthropic 上下文工程 + arXiv 2307.03172 Lost in the Middle）：
 * ① 要「最小高信号 token 集」，不是塞得越多越好；
 * ② 超长上下文中间段最容易被读丢 → 总纲置顶、明细居中、约束复述压尾；
 * ③ 截断不许静默 → 被砍维度必须明列。
 */
import { clipWithEllipsis } from './textClip';

// ═════════════ V26.9：来源提炼的「维度路由表」 ═════════════
// 背景：cardToText 过去硬编码 7 类字段拼成一段 blob，卡里另外的人设/世界观/
// 情绪价值/作者风格/伏笔/势力/实体/轨迹全部没进提炼。用户诉求是「拆书分析分得
// 更细、世界观/金手指/人设可以单独选」。
// 依据（Anthropic 上下文工程 + arXiv 2307.03172 Lost in the Middle）：
// ① 要的是「最小高信号 token 集」，不是勾选越多越好 → 每维度独立分节 + 预算闸门；
// ② 超长上下文的中间段最容易被读丢 → 组装时总纲置顶、约束复述压尾，中间只放明细；
// ③ 截断不许静默 → 被砍维度明列在投喂说明里。
export type RefineDim =
  | 'track' | 'persona' | 'golden_finger' | 'cool' | 'techniques' | 'worldview'
  | 'emotion' | 'events' | 'market' | 'style' | 'foreshadow' | 'entities' | 'timeline'
  | 'opening' | 'factions' | 'sample_text';

export interface DimCtx {
  ranking?: Record<string, any> | null;
  decon?: Record<string, any> | null;
  cov?: Record<string, any> | null;
  report?: Record<string, any> | null;
  /** 本阶段。原文样本要按阶段换场景：写人设看对白，写大纲看打斗与章末。 */
  stage?: RoutedStage;
}

export interface DimDef {
  key: RefineDim;
  label: string;
  /** 信息密度排序值：越大越该进上下文，超预算时按此值升序砍 */
  rank: number;
  hint: string;
  extract: (ctx: DimCtx) => string;
}

/** 驼峰/蛇形双兼容（素材卡可能来自后端 coverage，也可能来自前端拦截器转换后的副本） */
export function pickv(obj: any, ...keys: string[]): any {
  for (const k of keys) {
    const v = obj?.[k];
    if (v !== undefined && v !== null && v !== '') return v;
  }
  return undefined;
}

export const listish = (v: any): any[] => (Array.isArray(v) ? v : []);

// 原文样本的阶段偏好：不同阶段要模仿的东西不同。
// 已知缺口：调研里「章末钩子」是独立一类，但样本是从整段 full_text 上取的、
// 没有章节边界，所以取不出真正的"章末"。要补得回库按章切（仍然 0 token）。
const STAGE_SAMPLE_SCENES: Partial<Record<RoutedStage, string[]>> = {
  characters: ['对白', '心理'],
  outline: ['打斗', '对白'],
  intro: ['对白', '开篇'],
  world: ['环境', '开篇'],
  gold_finger: ['打斗', '心理'],
  title: ['对白', '开篇'],
  category: ['开篇', '对白'],
};
const DEFAULT_SAMPLE_SCENES = ['开篇', '对白'];

export const REFINE_DIM_DEFS: DimDef[] = [
  {
    key: 'persona', label: '人设', rank: 96,
    hint: '主角/反派/CP 的表面人设 × 实际内里 × 叙事功能——读者代入的落点，新书直接照搬结构',
    extract: ({ report }) => listish(pickv(report, 'characters'))
      .slice(0, 8)
      .map((c: any) => `${c.role || '角色'}·${c.name || ''}：表面「${c.surface || '—'}」／内里「${c.actual || '—'}」／功能${c.function || '—'}`)
      .join('\n'),
  },
  {
    key: 'golden_finger', label: '金手指', rank: 95,
    hint: '外挂的机制 + 代价 + 升级路径。只写机制不写代价的金手指不可复用',
    extract: ({ report }) => {
      const gf = pickv(report, 'golden_finger', 'goldenFinger');
      if (!gf?.name || gf.name === '无') return '';
      return [
        `金手指：${gf.name}`,
        gf.debut ? `登场：${gf.debut}` : '',
        gf.mechanism ? `机制：${gf.mechanism}` : '',
        pickv(gf, 'cost_limit', 'costLimit') ? `代价/限制：${pickv(gf, 'cost_limit', 'costLimit')}` : '',
        pickv(gf, 'upgrade_path', 'upgradePath') ? `升级路径：${pickv(gf, 'upgrade_path', 'upgradePath')}` : '',
        pickv(gf, 'serves_plot', 'servesPlot') ? `如何造爽点：${pickv(gf, 'serves_plot', 'servesPlot')}` : '',
      ].filter(Boolean).join('\n');
    },
  },
  {
    key: 'track', label: '赛道与主线', rank: 92,
    hint: '题材赛道 + 差异化打法 + 一句话主线，决定这本书在跟谁抢读者',
    extract: ({ report }) => {
      const track = pickv(report, 'genre_track', 'genreTrack');
      const story = pickv(report, 'one_line_story', 'oneLineStory');
      return [track ? `题材赛道：${track}` : '', story ? `一句话主线：${story}` : ''].filter(Boolean).join('\n');
    },
  },
  {
    key: 'cool', label: '爽点节奏', rank: 88,
    hint: '压抑→释放的公式与间隔；节奏是留存的第一变量',
    extract: ({ report, cov }) => {
      const cpf = pickv(report, 'cool_point_formula', 'coolPointFormula');
      const pacing = cov?.pacing || {};
      const coolChapters = listish(pacing.cool_point_chapters ?? pacing.coolPointChapters);
      return [
        cpf?.trigger_pattern || cpf?.triggerPattern
          ? `爽点公式：${cpf.trigger_pattern || cpf.triggerPattern}${cpf.types?.length ? `（${cpf.types.join('、')}）` : ''}` : '',
        cpf?.interval ? `间隔：${cpf.interval}` : '',
        coolChapters.length ? `爽点章：${coolChapters.slice(0, 12).join('、')}（约每 ${pacing.avg_cool_interval ?? pacing.avgCoolInterval ?? '?'} 章一次）` : '',
        pickv(report, 'pacing_summary', 'pacingSummary') ? `节奏总结：${pickv(report, 'pacing_summary', 'pacingSummary')}` : '',
      ].filter(Boolean).join('\n');
    },
  },
  {
    key: 'techniques', label: '可复用手法', rank: 86,
    hint: '拆书报告直接给出的手法清单（做法 + 原文证据）',
    extract: ({ report }) => listish(pickv(report, 'reusable_techniques', 'reusableTechniques'))
      .slice(0, 12)
      .map((t: any) => (typeof t === 'string' ? t : `${t?.label ?? ''}${t?.dimension ? `〔${t.dimension}〕` : ''}${t?.description ? `：${t.description}` : ''}`))
      .filter(Boolean)
      .join('\n'),
  },
  {
    key: 'worldview', label: '世界观', rank: 84,
    hint: '核心差异变量 + 底层铁则 + 力量的代价 + 设定投喂节奏（此前完全没进提炼）',
    extract: ({ report, cov }) => {
      const w = pickv(report, 'worldview_framework', 'worldviewFramework') || {};
      const rules = listish(pickv(cov, 'worldBuilding', 'world_building'));
      const out = [
        w.core_variable ? `核心差异变量：${w.core_variable}` : '',
        w.variable_chain ? `变量连锁：${w.variable_chain}` : '',
        listish(w.core_laws).slice(0, 5).map((l: any) => `铁则：${l?.law ?? l}${l?.evidence ? `（${l.evidence}）` : ''}`).join('\n'),
        w.protagonist_binding ? `与主角绑定：${w.protagonist_binding}` : '',
        w.power_system?.cost_and_limit ? `力量代价：${w.power_system.cost_and_limit}` : '',
        w.power_system?.tiers
          ? `境界阶梯：${listish(w.power_system.tiers).slice(0, 10).map((t: any) => t?.tier ?? t).join(' → ')}` : '',
        w.feeding_pace ? `设定投喂节奏：${w.feeding_pace}` : '',
        w.protagonist_structure?.type
          ? `主角结构：${w.protagonist_structure.type}${w.protagonist_structure.risk_note && w.protagonist_structure.risk_note !== '无' ? `（风险：${w.protagonist_structure.risk_note}）` : ''}` : '',
        rules.length
          ? `世界规则台账（${rules.length} 条）：` + rules.slice(0, 8).map((r: any) =>
            `${r.rule_name}${r.is_core_law ? '★' : ''}${r.conflict_seed ? `（矛盾：${r.conflict_seed}）` : ''}`).join('、')
          : '',
      ].filter(Boolean);
      return out.join('\n');
    },
  },
  {
    key: 'emotion', label: '情绪价值', rank: 82,
    hint: '这本书戳中读者什么隐秘心理——换皮时最先要保住的东西',
    extract: ({ report }) => {
      const v = pickv(report, 'emotion_value', 'emotionValue');
      return v ? `核心情绪价值：${v}` : '';
    },
  },
  {
    key: 'events', label: '剧情事件', rank: 76,
    hint: '事件级桥段卡，可整块搬走的剧情单元',
    extract: ({ cov }) => {
      const cards = listish(pickv(cov, 'eventCards', 'event_cards'));
      if (!cards.length) return '';
      return '剧情事件：' + cards.slice(0, 8).map((ev: any) =>
        `${ev.stage || '事件'}「${ev.title}」（${ev.scale || ''}）${ev.storyline ? `：${clipWithEllipsis(ev.storyline, 120)}` : ''}`).join('；');
    },
  },
  {
    key: 'market', label: '市场情报', rank: 70,
    hint: '分类/标签/热度/简介——已被真实读者验证过的部分',
    extract: ({ ranking }) => {
      if (!ranking) return '';
      const bits = [
        ranking.book_author ? `作者：${ranking.book_author}` : '',
        ranking.category ? `分类：${ranking.category}` : '',
        ranking.words ? `${ranking.words} 字` : '',
        ranking.heat ? `热度 ${ranking.heat}` : '',
        listish(ranking.tags).length ? `标签：${ranking.tags.join('、')}` : '',
      ].filter(Boolean);
      return `《${ranking.book_title ?? '未命名'}》${bits.length ? `（${bits.join('；')}）` : ''}\n简介：${ranking.description || '无'}`;
    },
  },
  {
    key: 'style', label: '作者风格', rank: 66,
    hint: '签名式笔法 + 幽默/猎奇规律 + 借鉴建议（仿写语气时才需要）',
    extract: ({ report, cov }) => {
      const s = pickv(report, 'author_style', 'authorStyle') || {};
      const weird = listish(pickv(cov, 'weirdPlots', 'weird_plots'));
      const st = pickv(cov, 'styleStats', 'style_stats') || {};
      const pct = (v: unknown) => `${Math.round(Number(v || 0) * 100)}%`;
      return [
        // 量化行放最前：仿语气真正能执行的是这些数，散文描述排在它后面才有意义
        st.chars ? `文风量化：句均 ${st.avg_sentence_len} 字（中位 ${st.median_sentence_len}／最长 ${st.sentence_len_p90}）· 对白占比 ${pct(st.dialogue_char_ratio)} · 段均 ${st.avg_paragraph_len} 字 · 感叹 ${pct(st.exclamation_ratio)} · 疑问 ${pct(st.question_ratio)}` : '',
        s.signature ? `签名风格：${Array.isArray(s.signature) ? s.signature.join('、') : s.signature}` : '',
        s.humor_pattern ? `幽默规律：${s.humor_pattern}` : '',
        s.weird_appetite ? `猎奇倾向：${s.weird_appetite}` : '',
        s.borrow_advice ? `借鉴建议：${s.borrow_advice}` : '',
        weird.length
          ? `恶趣味桥段（${weird.length} 条）：` + weird.slice(0, 6).map((p: any) =>
            `第${p.chapter_no ?? '?'}章〔${p.type || '其他'}〕${String(p.plot || '').slice(0, 50)}`).join('；')
          : '',
      ].filter(Boolean).join('\n');
    },
  },
  {
    key: 'foreshadow', label: '伏笔', rank: 60,
    hint: '埋-收台账与回收率：长线结构的骨架，未收口的最该学怎么收',
    extract: ({ cov }) => {
      const fs = listish(cov?.foreshadows);
      if (!fs.length) return '';
      const open = fs.filter((f: any) => f.status !== '已回收' && f.status !== '回收');
      return [
        `伏笔 ${fs.length} 条，未收口 ${open.length} 条`,
        open.slice(0, 10).map((f: any) => `· ${f.title}（第${f.setup_chapter ?? f.setupChapter ?? '?'}章埋，${f.status || '埋设'}）`).join('\n'),
      ].filter(Boolean).join('\n');
    },
  },
  {
    key: 'entities', label: '实体与关系', rank: 52,
    hint: '高频实体与关系三元组——设定盘的规模感（细节多，默认不投喂）',
    extract: ({ cov }) => {
      const ents = listish(cov?.entities).slice(0, 15).map((e: any) => `${e.kind || '实体'}·${e.name}${e.mentions > 1 ? `×${e.mentions}` : ''}`);
      const rels = listish(cov?.relations).slice(0, 12).map((r: any) => `${r.from}—${r.type || '关联'}→${r.to}`);
      return [ents.length ? `实体：${ents.join('、')}` : '', rels.length ? `关系：${rels.join('；')}` : ''].join('\n');
    },
  },
  {
    key: 'timeline', label: '角色轨迹', rank: 50,
    hint: '谁在第几章起势/高潮——戏份节奏（要写群像戏时再开）',
    extract: ({ cov }) => {
      const t = cov?.characterTimelines ?? cov?.character_timelines;
      if (!t || typeof t !== 'object') return '';
      return Object.entries(t as Record<string, any[]>)
        .sort((a, b) => b[1].length - a[1].length)
        .slice(0, 6)
        .map(([name, pts]) => {
          const peaks = pts.filter((p: any) => (p.climax_level ?? p.climaxLevel) === '大高潮').map((p: any) => p.chapter);
          return `· ${name}：${pts.length} 章${peaks.length ? `，大高潮第 ${peaks.slice(0, 5).join('、')} 章` : ''}`;
        })
        .join('\n');
    },
  },
  {
    key: 'opening', label: '开篇精拆', rank: 78,
    hint: '黄金前五章逐章（核心任务/开篇钩子/章末卡点）——学开篇写法时勾选',
    extract: ({ cov }) => {
      const op = pickv(cov, 'opening') || {};
      const sum = String(op.opening_summary || op.openingSummary || '').trim();
      const chs = listish(op.chapters).slice(0, 5);
      const lines = chs.map((c: any) => {
        const no = pickv(c, 'chapter_no', 'chapterNo') ?? '?';
        const bits = [
          pickv(c, 'core_goal', 'coreGoal') ? `任务：${pickv(c, 'core_goal', 'coreGoal')}` : '',
          pickv(c, 'opening_hook', 'openingHook') ? `开篇钩子：${pickv(c, 'opening_hook', 'openingHook')}` : '',
          pickv(c, 'ending_hook', 'endingHook') ? `章末卡点：${pickv(c, 'ending_hook', 'endingHook')}` : '',
        ].filter(Boolean);
        return `第${no}章 ${c.title || ''}：${bits.join('；') || '（无明细）'}`;
      });
      return [sum ? `开篇设计：${sum}` : '', ...lines].filter(Boolean).join('\n');
    },
  },
  {
    key: 'factions', label: '势力格局', rank: 48,
    hint: '主要势力的性质/与主角立场/核心冲突——写势力戏与冲突设计时勾选',
    extract: ({ cov }) => {
      const facs = listish(pickv(cov, 'factionsAnalysis', 'factions_analysis'));
      return facs
        .slice(0, 10)
        .map((f: any) => {
          const stances = listish(f.stances)
            .slice(-2)
            .map((s: any) => (typeof s === 'string' ? s : s.stance || ''))
            .filter(Boolean)
            .join('→');
          const conflict = listish(f.conflicts)[0] ?? f.key_conflict;
          const bits = [
            f.nature ? `性质：${f.nature}` : '',
            stances ? `与主角立场：${stances}` : '',
            conflict ? `核心冲突：${String(conflict).slice(0, 50)}` : '',
          ].filter(Boolean);
          return `· ${f.name || '?'}：${bits.join('；') || '（无明细）'}`;
        })
        .join('\n');
    },
  },
  {
    key: 'sample_text', label: '原文样本', rank: 83,
    hint: '从原书正文机械截取的片段（开篇/对白/打斗/环境/心理/搞笑）。文体和节奏只能靠照着原文写传过去，描述性的「作者风格卡」传不了句式；本阶段只带最相关的 2 段，因为每维度只有 300 字额度',
    extract: ({ cov, stage }) => {
      const all = listish(pickv(cov, 'textSamples', 'text_samples'));
      if (!all.length) return '';
      // 按阶段换场景：写人设要看对白和心理，写大纲要看打斗节奏，世界观要看环境。
      // 只带 2 段是硬约束——额度 300 字/维度/本，3 段必被 capSection 整行砍掉。
      const prefer = (stage && STAGE_SAMPLE_SCENES[stage]) || DEFAULT_SAMPLE_SCENES;
      const ordered = [
        ...prefer.map((sc) => all.filter((s: any) => pickv(s, 'scene') === sc)).flat(),
        ...all.filter((s: any) => !prefer.includes(pickv(s, 'scene'))),
      ];
      const seen = new Set<string>();
      const picked: string[] = [];
      for (const s of ordered) {
        const body = String(pickv(s, 'text') || '').replace(/\s+/g, ' ').trim();
        if (!body || seen.has(body)) continue;
        seen.add(body);
        picked.push(`${pickv(s, 'scene') || '原文'}：${body}`);
        if (picked.length >= 2) break;
      }
      return picked.join('\n');
    },
  },
];

/** 默认勾选：写作决策真用得上的那几项。风格/实体/轨迹/伏笔/开篇/势力属「按需」维度 */
export const DEFAULT_REFINE_DIMS: RefineDim[] = [
  'track', 'persona', 'golden_finger', 'cool', 'techniques', 'worldview', 'emotion', 'events', 'market',
  'sample_text',
];

/** 投喂预算（字数）：0 = 不限（全文交后端 map-reduce） */
export const REFINE_BUDGETS = [
  { value: 4000, label: '精简 · 约 4 千字' },
  { value: 12000, label: '标准 · 约 1.2 万字' },
  { value: 30000, label: '充分 · 约 3 万字' },
  { value: 0, label: '不限（后端分块全读）' },
];

export interface DimSection { key: RefineDim; label: string; rank: number; text: string }

/** 一本书（扫榜卡 + 拆书卡合并）在各维度上的情报切片 */
export function buildBookDimSections(
  rankingCard: Record<string, any> | null | undefined,
  deconCard: Record<string, any> | null | undefined,
  dims: RefineDim[],
  stage?: RoutedStage,
): DimSection[] {
  const cov = (deconCard as Record<string, any>)?.coverage || {};
  const report = cov?.report || {};
  const ctx: DimCtx = { ranking: rankingCard, decon: deconCard, cov, report, stage };
  const wanted = new Set(dims);
  return REFINE_DIM_DEFS
    .filter((d) => wanted.has(d.key))
    .map((d) => ({ key: d.key, label: d.label, rank: d.rank, text: d.extract(ctx).trim() }))
    .filter((s) => s.text.length > 0);
}

/** 总纲行（置顶用）：一本书一行，让模型先拿到全局再读明细 */
export function buildBookHeadline(
  title: string,
  rankingCard: Record<string, any> | null | undefined,
  deconCard: Record<string, any> | null | undefined,
): string {
  const report = deconCard?.coverage?.report || {};
  const gf = pickv(report, 'golden_finger', 'goldenFinger');
  const bits = [
    pickv(report, 'genre_track', 'genreTrack') ? `赛道：${pickv(report, 'genre_track', 'genreTrack')}` : '',
    pickv(report, 'one_line_story', 'oneLineStory') ? `主线：${String(pickv(report, 'one_line_story', 'oneLineStory')).slice(0, 70)}` : '',
    gf?.name && gf.name !== '无' ? `金手指：${gf.name}` : '',
    // 只有扫榜卡（没拆过书）的书也要有索引信息
    rankingCard?.category ? `分类：${rankingCard.category}` : '',
    rankingCard?.heat ? `热度：${rankingCard.heat}` : '',
  ].filter(Boolean);
  return bits.length ? `《${title}》${bits.join(' ｜ ')}` : `《${title}》`;
}

// ═════════════ 阶段 × 维度路由表 ═════════════
// 每个阶段只吃它做决策真用得上的维度（rank 值只用于同阶段内的排序与砍除顺序）。
// 用户可在「来源提炼 → 各阶段注入维度」里覆写，覆写存在项目的
// ai_content.source_dim_routing 上（跟着项目同步，不是 localStorage，换浏览器不丢）。
export type RoutedStage = 'category' | 'title' | 'intro' | 'world' | 'gold_finger' | 'characters' | 'outline';

export const STAGE_LABELS: Record<RoutedStage, string> = {
  category: '分类与标签',
  title: '书名',
  intro: '作品简介',
  world: '世界观',
  gold_finger: '金手指',
  characters: '核心人设',
  outline: '主线大纲',
};

export const ROUTED_STAGES: RoutedStage[] = [
  'category', 'title', 'intro', 'world', 'gold_finger', 'characters', 'outline',
];

export const STAGE_DIM_ROUTING: Record<RoutedStage, RefineDim[]> = {
  // 分类/标签：只要赛道、市场验证过的标签与情绪卖点
  category: ['track', 'market', 'emotion'],
  // 书名/简介：赛道 + 一句话主线 + 情绪价值 + 金手指名（钩子的原材料）
  title: ['track', 'emotion', 'golden_finger', 'market'],
  intro: ['track', 'emotion', 'golden_finger', 'persona', 'market'],
  // 世界观：规则体系是本体，实体/事件提供舞台与冲突来源
  world: ['worldview', 'entities', 'events', 'track'],
  gold_finger: ['golden_finger', 'worldview', 'cool', 'persona'],
  // 人设与大纲是"要落笔"的阶段：原文样本在这里才有用（学角色是怎么被写出来的、
  // 场景节奏怎么排）。分类/书名/世界观是决策项，塞原文只会挤掉额度。
  characters: ['persona', 'timeline', 'foreshadow', 'entities', 'worldview', 'sample_text'],
  // 大纲：事件卡 + 爽点节奏 + 伏笔收口 + 轨迹 + 原文样本
  outline: ['events', 'cool', 'foreshadow', 'timeline', 'persona', 'track', 'sample_text'],
};

/** 某阶段实际生效的维度：项目覆写 > 路由表默认 */
export function dimsForStage(
  stage: RoutedStage,
  overrides?: Partial<Record<RoutedStage, RefineDim[]>> | null,
): RefineDim[] {
  const ov = overrides?.[stage];
  if (Array.isArray(ov) && ov.every((d) => REFINE_DIM_DEFS.some((x) => x.key === d))) {
    return ov;
  }
  return STAGE_DIM_ROUTING[stage] ?? DEFAULT_REFINE_DIMS;
}

/**
 * 阶段注入额度（**每本**多少字）。总量 = 固定项 + 本额度 × 书数——
 * 定死总量的做法实测会把 9 本里的 6 本挤掉（预算 3800 时只剩 3/9 本），
 * 而「带哪几本对标书」是用户的决定，不该被预算替掉。
 * 只保留一个绝对上限兜底（防止 30 本 × 13 维失控）。
 */
export const STAGE_INJECT_PER_BOOK: Record<RoutedStage, number> = {
  category: 900,
  title: 1100,
  intro: 1300,
  world: 1600,
  gold_finger: 1500,
  characters: 1500,
  outline: 1700,
};

/**
 * 单维度注入上限（字）——设计里「大体量维度默认摘要注入」这条此前没落地：
 * 一本《我不是戏神》的世界观节选就有 2000+ 字，9 本书直接顶爆额度，
 * 结果预算把 6 本书整本挤掉。改成每维度截断后，9 本都能带上。
 */
export const STAGE_SECTION_CAP = 300;

/**
 * 注入额度档位：乘在 STAGE_INJECT_PER_BOOK 上。
 * 为什么要有这个口：9 本对标书 × 每本 640 字 ≈ 6k，而 3 本时同一套常量就偏松；
 * 额度该跟「这次到底带了几本书、想给模型多少依据」走，而不是写死在代码里。
 */
export const INJECT_SCALES = [
  { key: 'compact', label: '紧凑 ×0.6', multiplier: 0.6, hint: '只留最要紧的几条，模型自由发挥最多、最省 token' },
  { key: 'standard', label: '标准 ×1', multiplier: 1, hint: '按维度用途配的默认额度（推荐）' },
  { key: 'generous', label: '宽松 ×1.8', multiplier: 1.8, hint: '每本多带近一倍情报，生成更贴素材，token 相应增加' },
] as const;

export type InjectScaleKey = (typeof INJECT_SCALES)[number]['key'];

export function injectMultiplier(scale?: string | null): number {
  return INJECT_SCALES.find((s) => s.key === scale)?.multiplier ?? 1;
}

/**
 * 拆书产出里「只给人看、不进任何阶段上下文」的三类。
 * 为什么单列：引擎会花 token 把它们抽出来（开篇/势力/章纲明细都在 coverage 里），
 * 但 RefineDim 没有对应维度，所以它们到不了下游。不写出来的话，用户会以为
 * 「拆了就等于喂了」。要接进下游就在此处加维度，别让它悄悄变长。
 */
export const DISPLAY_ONLY_OUTPUTS = ['逐章章纲明细'] as const;

/** 单阶段注入的绝对上限（字）：书再多也不给无限上下文 */
export const STAGE_INJECT_CEILING = 24000;


/** 逐本维度覆写：书名 → 维度集（存在项目 ai_content.source_card_dims，随项目同步） */
export type BookDimOverrides = Record<string, RefineDim[]>;

/**
 * 一本书实际生效的维度：本书覆写 > 传入的默认集。
 * 默认集在「来源提炼」里是全局勾选，在下游阶段里是该阶段的路由表条目——
 * 所以「只给某本书换维度」不需要动整批。
 */
export function resolveBookDims(
  bookTitle: string,
  fallback: RefineDim[],
  bookDims?: BookDimOverrides | null,
): RefineDim[] {
  const ov = bookTitle ? bookDims?.[bookTitle] : undefined;
  if (Array.isArray(ov) && ov.every((k) => REFINE_DIM_DEFS.some((d) => d.key === k))) return ov;
  return fallback;
}

/** 一本书的素材卡（扫榜卡 + 拆书卡）在某阶段该注入的情报切片 */
export function bookSectionsForStage(
  stage: RoutedStage,
  rankingCard: Record<string, any> | null | undefined,
  deconCard: Record<string, any> | null | undefined,
  overrides?: Partial<Record<RoutedStage, RefineDim[]>> | null,
  bookDims?: BookDimOverrides | null,
): DimSection[] {
  const fallback = dimsForStage(stage, overrides);
  const title = String(deconCard?.book_title ?? rankingCard?.book_title ?? '');
  const dims = resolveBookDims(title, fallback, bookDims);
  // 只有扫榜卡（未拆书）的本：除 market 以外的维度全部读拆书报告，一律取不到内容。
  // 不补上 market，这本书在本阶段就是零情报——实测纯扫榜项目 5 本对标书只带进
  // 5 行书名，用户看到「对标书 5 本」以为喂进去了。market 的 rank 最低，
  // 超额度时它先被砍，不会挤掉别的维度。用户给某本书单独设过维度时不追加（尊重覆写）。
  const onlyRanking = Boolean(rankingCard) && !deconCard;
  const ownOverride = title ? bookDims?.[title] : undefined;
  const hasOwnOverride = Array.isArray(ownOverride) && ownOverride.length > 0;
  const effective = onlyRanking && !hasOwnOverride
    ? Array.from(new Set<RefineDim>([...dims, 'market']))
    : dims;
  return buildBookDimSections(rankingCard, deconCard, effective, stage).sort((a, b) => b.rank - a.rank);
}
