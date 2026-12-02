/**
 * deconAssets —— 拆书知识资产的共享渲染（V26.9）
 *
 * 引擎在逐段章纲中同步抽取八类知识资产（事件卡/角色轨迹/伏笔/世界观/势力/
 * 实体/关系/作者恶趣味），机械聚合成全书台账后随 coverage 下发。本模块是
 * **唯一的展示实现**：
 * - 孵化「AI 扫榜」面板（RankingSourceLink 拆书记录）→ <DeconAssetsCards>
 * - 孵化「拆书分析」面板（BookAnalysisSourceProcessor）→ <DeconAssetsCards>
 * 两处消费同一份 cov 数据结构，改这里即全部同步。
 *
 * V26.9 显示层重做的理由（用户实测反馈「一堆 Tag，看不出信息内容」）：
 * 原版把台账当纯列表渲染——40 个彩色 Tag、24 行平铺三元组、逐条罗列的伏笔，
 * 每条都合法，但「谁最重要 / 哪些没收口 / 谁的戏份在掉」要用户自己数。
 * 现在按「先结论、后明细」重排：实体按类型成组且说明从 Tooltip 提进正文列、
 * 关系按发起方聚合（条数即话语权）、伏笔给回收率 + 埋→收跨度条且未收口置顶、
 * 角色轨迹改 storyline 小倍数折线（一角色一道，y 轴 = 当章情绪强度）。
 */
import React from 'react';
import { Button, Segmented, Tag, Typography } from 'antd';

const { Text } = Typography;

export interface DeconEntity {
  name: string;
  kind?: string;
  note?: string;
  /** 命中段数（每段 entities 各 +1）——旧口径，不能当着墨次数用 */
  mentions?: number;
  /** 确定性着墨词频（正文 str.count，0 token 真值）；旧记录缺此字段 */
  text_mentions?: number;
  textMentions?: number;
  first_segment?: number;
  firstSegment?: number;
}

export interface DeconRelation {
  from: string;
  type: string;
  to: string;
  description?: string;
}

export interface DeconForeshadow {
  title: string;
  setup?: string;
  setup_chapter?: number | null;
  setupChapter?: number | null;
  status?: string;
  payoff?: string | null;
  payoff_chapter?: number | null;
  payoffChapter?: number | null;
}

export interface DeconTimelinePoint {
  chapter: number;
  emotion_intensity?: number | null;
  emotionIntensity?: number | null;
  climax_level?: string;
  climaxLevel?: string;
}

export interface DeconEventCard {
  stage?: string;
  title: string;
  scale?: string;
  storyline?: string;
  highlights?: string[];
  hooks?: string[];
  tags?: string[];
  chunk_refs?: number[];
}

/** 作者恶趣味台账（v7 章纲 weird_plots，作者风格签名的直接证据） */
export interface DeconWeirdPlot {
  chapter_no?: number | null;
  plot: string;
  type?: string;
}

/** 势力格局（v8 章纲 factions 机械聚合） */
export interface DeconFaction {
  name: string;
  nature?: string;
  power_level?: string;
  stances?: { chapter_no?: number | null; stance: string }[];
  conflicts?: { chapter_no?: number | null; conflict: string }[];
  first_chapter?: number | null;
  /** 命中段数（旧口径） */
  mentions?: number;
  /** 确定性提及词频（正文 str.count）；旧记录缺此字段 */
  text_mentions?: number;
  textMentions?: number;
}

/** 世界观体系（v8 章纲 world_rules 机械聚合） */
export interface DeconWorldRule {
  rule_name: string;
  first_chapter?: number | null;
  is_core_law?: boolean;
  conflict_seed?: string;
  bound_to_protagonist?: string;
  lifestyle?: string;
  descriptions?: { chapter_no?: number | null; description: string }[];
}

/** 原文样本：从被拆的那段正文里机械取的真句子。
 *  仿语气只有 few-shot 原文起作用，描述性风格卡传不了句式与节奏。 */
export interface DeconTextSample {
  scene: string;
  label?: string;
  text: string;
  chapter_no?: number | null;
  /** 该场景关键词命中数——低分样本是勉强凑的，展示时要能看出来 */
  score?: number | null;
}

/** 文风量化：可统计的形式特征，比 author_style 的散文描述可执行 */
export interface DeconStyleStats {
  chars?: number;
  avg_sentence_len?: number;
  median_sentence_len?: number;
  sentence_len_p90?: number;
  dialogue_char_ratio?: number;
  avg_paragraph_len?: number;
  paragraph_count?: number;
  exclamation_ratio?: number;
  question_ratio?: number;
}

export interface DeconAssets {
  eventCards: DeconEventCard[];
  entities: DeconEntity[];
  relations: DeconRelation[];
  foreshadows: DeconForeshadow[];
  characterTimelines: Record<string, DeconTimelinePoint[]>;
  weirdPlots: DeconWeirdPlot[];
  factions: DeconFaction[];
  worldRules: DeconWorldRule[];
  textSamples: DeconTextSample[];
  styleStats: DeconStyleStats | null;
}

const ENTITY_KIND_COLORS: Record<string, string> = {
  角色: 'purple', 势力: 'orange', 地点: 'green', 器物: 'gold',
  规则: 'geekblue', 资源: 'cyan', 事件: 'default', 其他: 'default',
};
/** 引擎既产出归一后的「推进中/已回收」，也可能透传段级的「推进/回收」 */
const FORESHADOW_STATUS_COLORS: Record<string, string> = {
  埋设: 'default', 推进中: 'gold', 已回收: 'green', 推进: 'gold', 回收: 'green',
};
const WEIRD_TYPE_COLORS: Record<string, string> = {
  下三路: 'volcano', 猎奇设定: 'purple', 重口味: 'red',
  黑色幽默: 'blue', 尺度桥段: 'magenta', 其他: 'default',
};

export const isResolved = (status?: string) => status === '已回收' || status === '回收';

/** 章号一律「>0 才算有」：模型取不到章标题时填 0，直接渲染会出现「第0章」 */
export function ch(n: unknown): number {
  return typeof n === 'number' && n > 0 ? n : 0;
}

type Mentionable = { mentions?: number; text_mentions?: number; textMentions?: number };

/**
 * 着墨口径（展示与导出共用）：确定性词频 text_mentions 优先；旧记录缺字段时退回
 * 命中段数 mentions，但单位必须跟着换（次 → 段）——否则「命中 8 段」会被读成
 * 「着墨 8 次」，正是审计实锤的假数据口径。
 * 双键兼容（text_mentions / textMentions）：cov 有走拦截器与直连两条到达路径。
 */
function rawMentions(item: Mentionable): number | undefined {
  const tm = item.text_mentions ?? item.textMentions;
  return typeof tm === 'number' ? tm : undefined;
}

export function mentionCount(item: Mentionable): number {
  const tm = rawMentions(item);
  return typeof tm === 'number' ? tm : item.mentions ?? 0;
}

export function mentionUnit(item: Mentionable): '次' | '段' {
  return typeof rawMentions(item) === 'number' ? '次' : '段';
}

/** 从 cov 提取知识资产（axios 拦截器 camelCase / 后端 snake_case 双兼容）。 */
export function extractDeconAssets(cov: any): DeconAssets | null {
  if (!cov || typeof cov !== 'object') return null;
  const arr = (...keys: string[]): any[] => {
    for (const k of keys) if (Array.isArray(cov[k])) return cov[k];
    return [];
  };
  const timelinesRaw = cov.characterTimelines ?? cov.character_timelines;
  const characterTimelines =
    timelinesRaw && typeof timelinesRaw === 'object' && !Array.isArray(timelinesRaw) ? timelinesRaw : {};
  const statsRaw = cov.styleStats ?? cov.style_stats;
  const a: DeconAssets = {
    eventCards: arr('eventCards', 'event_cards'),
    entities: arr('entities'),
    relations: arr('relations'),
    foreshadows: arr('foreshadows'),
    characterTimelines,
    weirdPlots: arr('weirdPlots', 'weird_plots'),
    factions: arr('factionsAnalysis', 'factions_analysis'),
    worldRules: arr('worldBuilding', 'world_building'),
    textSamples: arr('textSamples', 'text_samples'),
    styleStats:
      statsRaw && typeof statsRaw === 'object' && !Array.isArray(statsRaw) && statsRaw.chars
        ? (statsRaw as DeconStyleStats)
        : null,
  };
  const empty =
    a.eventCards.length === 0 &&
    a.entities.length === 0 &&
    a.relations.length === 0 &&
    a.foreshadows.length === 0 &&
    a.weirdPlots.length === 0 &&
    a.factions.length === 0 &&
    a.worldRules.length === 0 &&
    a.textSamples.length === 0 &&
    !a.styleStats &&
    Object.keys(a.characterTimelines).length === 0;
  return empty ? null : a;
}

/** 摘要短语（进卡片摘要行）：「5 事件 · 9 角色轨迹 · 6 伏笔 · …」。 */
export function deconAssetSummaryText(cov: any): string {
  const a = extractDeconAssets(cov);
  if (!a) return '';
  return [
    a.eventCards.length ? `${a.eventCards.length} 事件` : '',
    Object.keys(a.characterTimelines).length
      ? `${Object.keys(a.characterTimelines).length} 角色轨迹`
      : '',
    a.foreshadows.length ? `${a.foreshadows.length} 伏笔` : '',
    a.worldRules.length ? `${a.worldRules.length} 世界观` : '',
    a.factions.length ? `${a.factions.length} 势力` : '',
    a.entities.length ? `${a.entities.length} 实体` : '',
    a.relations.length ? `${a.relations.length} 关系` : '',
    a.weirdPlots.length ? `${a.weirdPlots.length} 恶趣味` : '',
    a.textSamples.length ? `${a.textSamples.length} 原文样本` : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

const boxStyle: React.CSSProperties = {
  border: '1px solid var(--ds-border)',
  borderRadius: 8,
  padding: '6px 8px',
  marginBottom: 6,
  background: 'var(--ds-surface)',
};
const titleStyle: React.CSSProperties = {
  fontSize: 12,
  fontWeight: 600,
  color: 'var(--ds-text-primary)',
  marginBottom: 4,
};
const lineStyle: React.CSSProperties = { fontSize: 12, lineHeight: '18px' };
const subStyle: React.CSSProperties = {
  fontSize: 11.5,
  lineHeight: '17px',
  color: 'var(--ds-text-secondary)',
};
/** 台账动辄上百条：限高滚动，别让一节把整块面板顶出屏幕 */
const scrollStyle: React.CSSProperties = { maxHeight: 260, overflowY: 'auto' };

/** 每节标题下的第一行：先给这一眼的结论，不再要用户自己数 */
const StatLine: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div style={{ ...subStyle, marginBottom: 4 }}>{children}</div>
);

// ───────────────────────── 剧情事件卡 ─────────────────────────

const EventCardSection: React.FC<{ cards: DeconEventCard[] }> = ({ cards }) => {
  const stages = [...new Set(cards.map((c) => c.stage).filter(Boolean))] as string[];
  return (
    <div style={boxStyle}>
      <div style={titleStyle}>剧情事件卡（{cards.length} 个 · 事件级桥段，可直接借鉴）</div>
      <StatLine>剧情骨架：{stages.length ? stages.join(' → ') : '未标注阶段'}</StatLine>
      <div style={scrollStyle}>
        {cards.map((ev, i) => (
          <div key={i} style={{ ...lineStyle, marginTop: i > 0 ? 6 : 0 }}>
            <Tag color="geekblue" style={{ margin: '0 4px 0 0', fontSize: 11 }}>
              {ev.stage || `事件${i + 1}`}
            </Tag>
            {ev.scale ? (
              <Tag color="gold" style={{ margin: '0 4px 0 0', fontSize: 10 }}>{ev.scale}</Tag>
            ) : null}
            <Text strong style={{ fontSize: 12 }}>{ev.title}</Text>
            {ev.storyline ? <div style={subStyle}>{ev.storyline}</div> : null}
            {(ev.highlights?.length ?? 0) > 0 && (
              <div style={lineStyle}>
                <Text type="secondary" style={{ fontSize: 11 }}>爽点：</Text>
                {ev.highlights!.map((h, hi) => (
                  <Tag key={hi} color="volcano" style={{ margin: '0 4px 0 0', fontSize: 10.5 }}>{h}</Tag>
                ))}
              </div>
            )}
            {(ev.hooks?.length ?? 0) > 0 && (
              <div style={lineStyle}>
                <Text type="secondary" style={{ fontSize: 11 }}>钩子：</Text>
                {ev.hooks!.map((h, hi) => (
                  <Tag key={hi} color="magenta" style={{ margin: '0 4px 0 0', fontSize: 10.5 }}>{h}</Tag>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};

// ───────────────────────── 角色出场轨迹（storyline 小倍数） ─────────────────────────

const LANE_H = 26;

const StorylineLane: React.FC<{
  name: string;
  points: DeconTimelinePoint[];
  globalMin: number;
  globalMax: number;
}> = ({ name, points, globalMin, globalMax }) => {
  const pts = [...points].sort((a, b) => a.chapter - b.chapter);
  const span = Math.max(1, globalMax - globalMin);
  const x = (c: number) => ((c - globalMin) / span) * 100;
  const series = pts.filter((p) => ch(p.emotion_intensity ?? p.emotionIntensity) > 0);
  const line = series
    .map((p, i) => {
      const v = Math.min(100, ch(p.emotion_intensity ?? p.emotionIntensity));
      return `${i ? 'L' : 'M'}${x(p.chapter).toFixed(2)},${(LANE_H - 2 - (v / 100) * (LANE_H - 4)).toFixed(2)}`;
    })
    .join(' ');
  const peaks = pts.filter((p) => (p.climax_level ?? p.climaxLevel) === '大高潮');
  return (
    <div style={{ marginBottom: 3 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
        <Text strong style={{ fontSize: 11.5 }}>{name}</Text>
        <Text type="secondary" style={{ fontSize: 10.5 }}>
          {pts.length} 章{pts.length ? ` · 第${pts[0].chapter}-${pts[pts.length - 1].chapter}章` : ''}
          {peaks.length ? ` · 大高潮 ${peaks.length}` : ''}
        </Text>
      </div>
      {/* preserveAspectRatio=none 会拉斜线宽，故所有描边走 non-scaling-stroke */}
      <svg
        viewBox={`0 0 100 ${LANE_H}`}
        preserveAspectRatio="none"
        style={{ width: '100%', height: LANE_H, display: 'block' }}
      >
        {peaks.map((p, i) => (
          <line
            key={`pk${i}`}
            x1={x(p.chapter)}
            x2={x(p.chapter)}
            y1={0}
            y2={LANE_H}
            stroke="var(--ds-color-error)"
            strokeWidth={1}
            strokeDasharray="2 2"
            vectorEffect="non-scaling-stroke"
          />
        ))}
        {line ? (
          <polyline
            points={line}
            fill="none"
            stroke="var(--ds-color-primary)"
            strokeWidth={1.5}
            vectorEffect="non-scaling-stroke"
          />
        ) : null}
        {pts.map((p, i) => (
          <circle
            key={`pt${i}`}
            cx={x(p.chapter)}
            cy={LANE_H - 1.5}
            r={1.2}
            fill="var(--ds-color-purple, var(--ds-color-primary))"
            vectorEffect="non-scaling-stroke"
          />
        ))}
      </svg>
    </div>
  );
};

const TimelineSection: React.FC<{ timelines: Record<string, DeconTimelinePoint[]> }> = ({ timelines }) => {
  const entries = Object.entries(timelines);
  const allCh = entries.flatMap(([, ps]) => ps.map((p) => p.chapter)).filter((n) => ch(n) > 0);
  const min = allCh.length ? Math.min(...allCh) : 1;
  const max = allCh.length ? Math.max(...allCh) : 10;
  // 出场章数多的先画：主角轨迹不该被配角挤到滚动区下面
  const ordered = [...entries].sort((a, b) => b[1].length - a[1].length);
  return (
    <div style={boxStyle}>
      <div style={titleStyle}>角色出场轨迹（{entries.length} 人 · storyline）</div>
      <StatLine>
        横轴 = 第 {min}-{max} 章 · 蓝线 = 该角色当章情绪强度（0-100）· 红虚线 = 大高潮 · 紫点 = 出场章
      </StatLine>
      <div style={scrollStyle}>
        {ordered.map(([name, points]) => (
          <StorylineLane key={name} name={name} points={points} globalMin={min} globalMax={max} />
        ))}
      </div>
    </div>
  );
};

// ───────────────────────── 伏笔台账（回收率 + 埋→收跨度条） ─────────────────────────

const ForeshadowSection: React.FC<{ foreshadows: DeconForeshadow[] }> = ({ foreshadows }) => {
  const rows = foreshadows.map((f) => ({
    f,
    setup: ch(f.setup_chapter ?? f.setupChapter),
    payoff: ch(f.payoff_chapter ?? f.payoffChapter),
  }));
  const doneCount = rows.filter((r) => isResolved(r.f.status)).length;
  // 轴上限 = 台账里真实出现的最大章号。旧版 Math.max(20, …) 是硬下限：10 章的书
  // 也恒显示「最长跨至第 20 章」、空台账算出 20（审计实锤的假跨度），一律去掉；
  // 无有效章号时轴为 0，展示行隐藏、进度条用 axisDenom 兜底防除零
  const chapterNums = rows.flatMap((r) => [r.setup, r.payoff]).filter((n) => n > 0);
  const axisMax = chapterNums.length ? Math.max(...chapterNums) : 0;
  const axisDenom = axisMax || 1;
  // 未收口置顶：整张台账里唯一需要作者做决定的就是「这条还挂着」
  const ordered = [...rows].sort(
    (a, b) => Number(isResolved(a.f.status)) - Number(isResolved(b.f.status)) || a.setup - b.setup,
  );
  return (
    <div style={boxStyle}>
      <div style={titleStyle}>伏笔台账（{foreshadows.length} 条）</div>
      <StatLine>
        已回收 {doneCount} · 未收口 {rows.length - doneCount}
        {rows.length ? `（回收率 ${Math.round((doneCount / rows.length) * 100)}%）` : ''}
        {chapterNums.length ? ` · 最长跨至第 ${axisMax} 章` : ''}
      </StatLine>
      <div style={scrollStyle}>
        {ordered.map(({ f, setup, payoff }, i) => {
          const resolved = isResolved(f.status);
          const left = setup ? (setup / axisDenom) * 100 : 0;
          const right = payoff ? (payoff / axisDenom) * 100 : 100;
          return (
            <div key={i} style={{ marginBottom: 5 }}>
              <div style={lineStyle}>
                <Tag
                  color={FORESHADOW_STATUS_COLORS[f.status || '埋设'] || 'default'}
                  style={{ margin: '0 4px 0 0', fontSize: 10.5 }}
                >
                  {f.status || '埋设'}
                </Tag>
                <Text strong style={{ fontSize: 12 }}>{f.title}</Text>
                <Text type="secondary" style={{ fontSize: 11 }}>
                  {setup ? ` 第${setup}章埋` : ''}
                  {payoff ? ` → 第${payoff}章收` : resolved ? '' : ' → 未回收'}
                </Text>
              </div>
              {/* 埋→收跨度条：一眼看出这条线拉了多远、有没有断在半路 */}
              <div
                style={{
                  position: 'relative', height: 4, borderRadius: 2, marginTop: 2,
                  background: 'var(--ds-border)',
                }}
              >
                <div
                  style={{
                    position: 'absolute',
                    left: `${Math.min(left, 98)}%`,
                    width: `${Math.max(2, Math.min(right, 100) - Math.min(left, 98))}%`,
                    height: 4,
                    borderRadius: 2,
                    background: resolved ? 'var(--ds-color-success)' : 'var(--ds-color-warning)',
                    borderRight: resolved ? undefined : '2px dashed var(--ds-color-error)',
                  }}
                />
              </div>
              {f.setup ? <div style={subStyle}>{f.setup}</div> : null}
              {resolved && f.payoff ? <div style={subStyle}>↳ 回收：{f.payoff}</div> : null}
            </div>
          );
        })}
      </div>
    </div>
  );
};

// ───────────────────────── 世界观体系 ─────────────────────────

const WorldRuleSection: React.FC<{ rules: DeconWorldRule[] }> = ({ rules }) => {
  const core = rules.filter((r) => r.is_core_law).length;
  return (
    <div style={boxStyle}>
      <div style={titleStyle}>世界观体系（{rules.length} 条 · 按首次揭示章排序）</div>
      <StatLine>
        核心法则 {core} 条，其余为体系细则 —— 金手指能不能复用，看的是规则有没有代价和边界
      </StatLine>
      <div style={scrollStyle}>
        {rules.map((r, i) => (
          <div key={i} style={{ ...boxStyle, marginBottom: 5 }}>
            <div style={lineStyle}>
              {r.is_core_law ? (
                <Tag color="red" style={{ margin: '0 4px 0 0', fontSize: 10.5 }}>核心法则</Tag>
              ) : (
                <Tag style={{ margin: '0 4px 0 0', fontSize: 10.5 }}>规则</Tag>
              )}
              <Text strong style={{ fontSize: 12 }}>{r.rule_name}</Text>
              {ch(r.first_chapter) ? (
                <Text type="secondary" style={{ fontSize: 11 }}> 第{r.first_chapter}章首现</Text>
              ) : null}
            </div>
            {(r.descriptions ?? []).slice(-1).map((d, di) => (
              <div key={di} style={{ ...subStyle, marginTop: 2 }}>{d.description}</div>
            ))}
            {r.conflict_seed ? <div style={subStyle}>⚔ 矛盾种子：{r.conflict_seed}</div> : null}
            {r.bound_to_protagonist ? <div style={subStyle}>🔗 绑定主角：{r.bound_to_protagonist}</div> : null}
            {r.lifestyle ? <div style={subStyle}>🍚 烟火气：{r.lifestyle}</div> : null}
            {(r.descriptions?.length ?? 0) > 1 ? (
              <Text type="secondary" style={{ fontSize: 10.5 }}>
                （全书共 {r.descriptions!.length} 次揭示/深化，上列为最新一次）
              </Text>
            ) : null}
          </div>
        ))}
      </div>
    </div>
  );
};

// ───────────────────────── 势力格局 ─────────────────────────

const FactionSection: React.FC<{ factions: DeconFaction[] }> = ({ factions }) => {
  const hostile = factions.filter((f) =>
    (f.stances ?? []).some((s) => String(s.stance).includes('敌对')),
  ).length;
  return (
    <div style={boxStyle}>
      <div style={titleStyle}>势力格局（{factions.length} 方 · 按提及次数排序）</div>
      <StatLine>与主角出现过敌对立场的 {hostile} 方 —— 对立面的厚度决定冲突上限</StatLine>
      <div style={scrollStyle}>
        {[...factions]
          .sort((a, b) => mentionCount(b) - mentionCount(a))
          .map((f, i) => (
          <div key={i} style={{ ...lineStyle, marginBottom: 4 }}>
            <Text strong style={{ fontSize: 12 }}>{f.name}</Text>
            <Text type="secondary" style={{ fontSize: 11 }}>
              {f.nature ? ` ${f.nature}` : ''}
              {mentionCount(f) ? ` · 提及 ${mentionCount(f)} ${mentionUnit(f)}` : ''}
            </Text>
            {f.power_level ? <div style={subStyle}>实力：{f.power_level}</div> : null}
            {(f.stances ?? []).length > 0 && (
              <div style={subStyle}>
                立场轨迹：
                {f.stances!.map((s, si) => (
                  <span key={si}>
                    {si ? ' → ' : ''}
                    {ch(s.chapter_no) ? `第${s.chapter_no}章 ` : ''}
                    {s.stance}
                  </span>
                ))}
              </div>
            )}
            {(f.conflicts ?? []).length > 0 && (
              <div style={subStyle}>核心冲突：{f.conflicts!.map((c) => c.conflict).join('；')}</div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};

// ───────────────────────── 实体图谱（按类型分组表） ─────────────────────────

const EntitySection: React.FC<{ entities: DeconEntity[] }> = ({ entities }) => {
  const byKind = new Map<string, DeconEntity[]>();
  for (const e of entities) {
    const k = e.kind || '其他';
    if (!byKind.has(k)) byKind.set(k, []);
    byKind.get(k)!.push(e);
  }
  const groups = [...byKind.entries()].sort((a, b) => b[1].length - a[1].length);
  const top = [...entities].sort((a, b) => mentionCount(b) - mentionCount(a))[0];
  return (
    <div style={boxStyle}>
      <div style={titleStyle}>实体图谱（{entities.length} 个 · 按类型分组）</div>
      <StatLine>
        {top
          ? `${mentionUnit(top) === '次' ? '着墨最多' : '命中段最多'}：${top.name}（${mentionCount(top)} ${mentionUnit(top)}）· `
          : ''}
        {groups.map(([k, v]) => `${k} ${v.length}`).join(' / ')}
      </StatLine>
      <div style={scrollStyle}>
        {groups.map(([kind, list]) => (
          <div key={kind} style={{ marginBottom: 6 }}>
            <Tag color={ENTITY_KIND_COLORS[kind] || 'default'} style={{ fontSize: 11 }}>
              {kind} · {list.length}
            </Tag>
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'minmax(64px,auto) 44px 46px minmax(0,1fr)',
                gap: '1px 8px',
                alignItems: 'baseline',
                marginTop: 2,
              }}
            >
              {[...list]
                .sort((a, b) => mentionCount(b) - mentionCount(a))
                .map((e) => (
                  <React.Fragment key={`${kind}-${e.name}`}>
                    <Text strong style={{ fontSize: 12 }}>{e.name}</Text>
                    <Text type="secondary" style={{ fontSize: 11 }}>
                      {mentionCount(e) > 1 ? `×${mentionCount(e)}${mentionUnit(e)}` : ''}
                    </Text>
                    <Text type="secondary" style={{ fontSize: 11 }}>
                      {ch(e.first_segment ?? e.firstSegment) ? `段${e.first_segment ?? e.firstSegment}` : '—'}
                    </Text>
                    {/* note 原先只活在 Tooltip 里，鼠标不点就等于没有 → 提成正文列 */}
                    <Text style={{ fontSize: 11.5 }}>{e.note || '—'}</Text>
                  </React.Fragment>
                ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

// ───────────────────────── 关系网（发起方 → 目标聚合卡片 + 语义色标） ─────────────────────────
// 关系大类的语义色：敌对=红 / 盟友=绿 / 契约=靛蓝 / 谋略=琥珀 / 日常=灰
// 用户点名的调色板（Tailwind red/green/blue/amber/gray 的 100-900 档），
// 与详情抽屉固定浅色主题一致；模块内其它处同样直接写死色值。

export type RelCategory = 'danger' | 'success' | 'primary' | 'warning' | 'neutral';

export const REL_CATEGORY_META: Record<RelCategory, { label: string; bg: string; color: string; border: string }> = {
  danger: { label: '对抗', bg: 'var(--ds-color-error-bg)', color: 'var(--ds-color-error-text)', border: 'var(--ds-color-error-border)' },
  success: { label: '盟友', bg: 'var(--ds-color-success-bg)', color: 'var(--ds-color-success-text)', border: 'var(--ds-color-success-border)' },
  primary: { label: '契约', bg: 'var(--ds-color-primary-bg)', color: 'var(--ds-color-primary-text)', border: 'var(--ds-color-primary-border)' },
  warning: { label: '谋略', bg: 'var(--ds-color-warning-bg)', color: 'var(--ds-color-warning-text)', border: 'var(--ds-color-warning-border)' },
  neutral: { label: '日常', bg: 'var(--ds-surface-secondary)', color: 'var(--ds-text-secondary)', border: 'var(--ds-border)' },
};

// 关键词命中即归类；顺序即优先级：对抗 > 谋略 > 契约 > 盟友 > 日常（兜底）。
// 例：「伪装亲属」含「伪装」→ 谋略（初期假身份）；「虚构上下级」含「虚构」→ 谋略。
const REL_CATEGORY_RULES: Array<[RelCategory, string[]]> = [
  ['danger', ['敌对', '死敌', '仇恨', '追杀', '猎杀', '背叛', '冲突', '围堵', '反杀', '厮杀', '仇', '敌', '杀']],
  ['warning', ['欺骗', '伪装', '忽悠', '虚构', '利用', '利益', '试探', '博弈', '假扮', '冒充', '套取']],
  ['primary', ['上下级', '雇佣', '隶属', '阵营', '契约', '组织', '雇主', '招募', '下属', '编制', '体制']],
  ['success', ['保护', '同盟', '战友', '亲属', '家人', '兄妹', '羁绊', 'CP', 'cp', '爱慕', '追随', '依赖', '搭档', '拯救', '守卫']],
];

export function classifyRelation(type: string): RelCategory {
  const t = type || '';
  for (const [cat, words] of REL_CATEGORY_RULES) {
    if (words.some((w) => t.includes(w))) return cat;
  }
  return 'neutral';
}

export interface RelCard {
  to: string;
  types: string[]; // 类型去重、保持出现顺序
  descs: string[]; // 描述去重、保持出现顺序
  minor: boolean; // 全图对目标仅 1 条交互 → 归入「单次工具人」折叠
}

export interface RelHub {
  from: string;
  total: number; // 该发起方原始条数
  cards: RelCard[]; // 主线卡片（类型更丰富的排前）
  minor: RelCard[]; // 折叠的单次交互目标
}

/** 关系网两级聚合：发起方 → 目标人物（唯一）→ 多标签 + 演进描述。展示与导出共用。 */
export function groupRelations(relations: DeconRelation[]): RelHub[] {
  const rowsPerTarget = new Map<string, number>();
  for (const r of relations) {
    const to = r.to || '未命名';
    rowsPerTarget.set(to, (rowsPerTarget.get(to) ?? 0) + 1);
  }
  const byFrom = new Map<string, Map<string, RelCard>>();
  const totalByFrom = new Map<string, number>();
  for (const r of relations) {
    const from = r.from || '未命名';
    const to = r.to || '未命名';
    totalByFrom.set(from, (totalByFrom.get(from) ?? 0) + 1);
    let targets = byFrom.get(from);
    if (!targets) {
      targets = new Map<string, RelCard>();
      byFrom.set(from, targets);
    }
    let card = targets.get(to);
    if (!card) {
      card = { to, types: [], descs: [], minor: (rowsPerTarget.get(to) ?? 0) <= 1 };
      targets.set(to, card);
    }
    const type = (r.type || '关联').trim() || '关联';
    if (!card.types.includes(type)) card.types.push(type);
    const d = (r.description || '').trim();
    if (d && !card.descs.includes(d)) card.descs.push(d);
  }
  const hubs: RelHub[] = [];
  for (const [from, targets] of byFrom) {
    const all = [...targets.values()];
    hubs.push({
      from,
      total: totalByFrom.get(from) ?? 0,
      cards: all
        .filter((c) => !c.minor)
        .sort((a, b) => b.types.length - a.types.length || b.descs.length - a.descs.length),
      minor: all.filter((c) => c.minor).sort((a, b) => a.to.localeCompare(b.to, 'zh')),
    });
  }
  return hubs.sort((a, b) => b.total - a.total);
}

const RelTag: React.FC<{ type: string }> = ({ type }) => {
  const m = REL_CATEGORY_META[classifyRelation(type)];
  return (
    <span
      style={{
        display: 'inline-block',
        padding: '0 6px',
        borderRadius: 4,
        marginRight: 4,
        marginBottom: 2,
        background: m.bg,
        color: m.color,
        border: `1px solid ${m.border}`,
        fontSize: 10.5,
        lineHeight: '16px',
        whiteSpace: 'nowrap',
      }}
    >
      {type || '关联'}
    </span>
  );
};

const relCardStyle: React.CSSProperties = {
  border: '1px solid var(--ds-border)',
  background: 'var(--ds-surface)',
  borderRadius: 6,
  padding: '10px 12px',
  display: 'flex',
  flexDirection: 'column',
  gap: 6,
};

const relGridStyle: React.CSSProperties = {
  display: 'grid',
  gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))',
  gap: 10,
};

const relListStyle: React.CSSProperties = {
  margin: 0,
  paddingLeft: 14,
  fontSize: 12,
  lineHeight: '1.65',
  color: 'var(--ds-text-secondary)',
};

const REL_CAT_ORDER: RelCategory[] = ['danger', 'success', 'primary', 'warning', 'neutral'];

const RelationSection: React.FC<{ relations: DeconRelation[] }> = ({ relations }) => {
  const hubs = groupRelations(relations);
  const [only, setOnly] = React.useState('all');
  const [showMinor, setShowMinor] = React.useState(false);
  const targetCount = new Set(relations.map((r) => r.to || '未命名')).size;
  const catCounts = new Map<RelCategory, number>();
  for (const r of relations) {
    const c = classifyRelation(r.type);
    catCounts.set(c, (catCounts.get(c) ?? 0) + 1);
  }
  const visible = only === 'all' ? hubs : hubs.filter((h) => h.from === only);
  return (
    <div style={boxStyle}>
      <div style={titleStyle}>关系网（{relations.length} 条 · 发起方 {hubs.length} 个）</div>
      <StatLine>
        关联角色/组织 {targetCount} 个
        {REL_CAT_ORDER.filter((c) => (catCounts.get(c) ?? 0) > 0).map((c) => (
          <span
            key={c}
            style={{
              display: 'inline-block',
              marginLeft: 6,
              padding: '0 6px',
              borderRadius: 10,
              background: REL_CATEGORY_META[c].bg,
              color: REL_CATEGORY_META[c].color,
              border: `1px solid ${REL_CATEGORY_META[c].border}`,
              fontSize: 10.5,
              lineHeight: '16px',
            }}
          >
            {REL_CATEGORY_META[c].label} ×{catCounts.get(c)}
          </span>
        ))}
      </StatLine>
      {hubs.length > 1 ? (
        <div style={{ overflowX: 'auto', paddingBottom: 2, marginBottom: 8 }}>
          <Segmented
            size="small"
            value={only}
            onChange={(v) => setOnly(String(v))}
            options={[
              { label: `全部 (${hubs.length})`, value: 'all' },
              ...hubs.map((h) => ({ label: `${h.from} (${h.total})`, value: h.from })),
            ]}
          />
        </div>
      ) : null}
      {visible.map((hub) => {
        // 整组没有主线卡（全是单次交互）时不把内容藏进折叠框——直接平铺
        const majors = hub.cards.length > 0 ? hub.cards : hub.minor;
        const minors = hub.cards.length > 0 ? hub.minor : [];
        return (
          <div key={hub.from} style={{ marginBottom: 12 }}>
            <div style={{ ...lineStyle, fontWeight: 600, fontSize: 13, marginBottom: 6 }}>
              {hub.from}
              <Text type="secondary" style={{ fontSize: 11.5, fontWeight: 400 }}>
                {' '}
                人际矩阵 · {hub.total} 条 → {majors.length + minors.length} 人
              </Text>
            </div>
            <div style={relGridStyle}>
              {majors.map((c) => (
              <div key={c.to} style={relCardStyle}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6 }}>
                  <span style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>{c.to}</span>
                  <span>
                    {c.types.map((t) => (
                      <RelTag key={t} type={t} />
                    ))}
                  </span>
                </div>
                <ul style={relListStyle}>
                  {(c.descs.length ? c.descs : [`共 ${c.types.length} 类关系，类型见标签`]).map((d, i) => (
                    <li key={i}>{d}</li>
                  ))}
                </ul>
              </div>
            ))}
            {minors.length > 0 ? (
              <div style={{ ...relCardStyle, borderStyle: 'dashed', background: 'transparent' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-secondary)' }}>
                    阶段性/单次工具人（{minors.length} 人）
                  </span>
                  <Button size="small" type="text" style={{ height: 20, padding: '0 6px', fontSize: 11.5 }} onClick={() => setShowMinor((v) => !v)}>
                    {showMinor ? '收起' : '展开'}
                  </Button>
                </div>
                {showMinor ? (
                  <ul style={relListStyle}>
                    {minors.map((m) => (
                      <li key={m.to}>
                        <strong>{m.to}</strong>：{m.types.join('、')}
                        {m.descs[0] ? `｜${m.descs[0]}` : ''}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
            </div>
          </div>
        );
      })}
    </div>
  );
};

// ───────────────────────── 作者恶趣味台账 ─────────────────────────

const WeirdPlotSection: React.FC<{ plots: DeconWeirdPlot[] }> = ({ plots }) => {
  const byType = new Map<string, number>();
  for (const p of plots) {
    const t = p.type || '其他';
    byType.set(t, (byType.get(t) ?? 0) + 1);
  }
  const types = [...byType.entries()].sort((a, b) => b[1] - a[1]);
  // 小样本降级：台账只覆盖已入库章节，条数太少时「同类越密=稳定打法」的统计结论不成立
  const denseEnough = plots.length >= 5 && types.some(([, n]) => n >= 3);
  return (
    <div style={boxStyle}>
      <div style={titleStyle}>作者恶趣味台账（{plots.length} 条 · 风格签名证据）</div>
      <StatLine>
        偏好：{types.map(([t, n]) => `${t}×${n}`).join(' / ')}
        {denseEnough
          ? '—— 同类越密说明是稳定打法，不是偶发桥段'
          : '—— 样本较少（仅覆盖已拆章节），类型分布仅供参考，尚不足以断言是稳定打法'}
      </StatLine>
      <div style={scrollStyle}>
        {[...plots]
          .sort((a, b) => ch(a.chapter_no) - ch(b.chapter_no))
          .map((p, i) => (
            <div key={i} style={{ ...lineStyle, marginBottom: 2 }}>
              <Text type="secondary" style={{ fontSize: 11 }}>
                {ch(p.chapter_no) ? `第${p.chapter_no}章` : '章号未标'}
              </Text>
              <Tag color={WEIRD_TYPE_COLORS[p.type || '其他'] || 'default'} style={{ margin: '0 4px', fontSize: 10.5 }}>
                {p.type || '其他'}
              </Tag>
              <Text style={{ fontSize: 12 }}>{p.plot}</Text>
            </div>
          ))}
      </div>
    </div>
  );
};

// ───────────────────────── 文风量化 + 原文样本 ─────────────────────────

const pct = (v?: number) => (typeof v === 'number' ? `${Math.round(v * 1000) / 10}%` : '—');

/** 把量化值读成一句可执行的话。阈值是机械判读、不是模型结论，所以标注「判读」。
 *  导出（deconExport）与展示（StyleSampleSection）共用，避免两处口径漂移。 */
export function styleReadout(s: DeconStyleStats): string[] {
  const out: string[] = [];
  const avg = s.avg_sentence_len ?? 0;
  if (avg) {
    out.push(
      avg <= 15
        ? `句均 ${avg} 字：短句流，一句一个动作，仿写时别写长句`
        : avg <= 25
          ? `句均 ${avg} 字：中长句，叙述与对白并重`
          : `句均 ${avg} 字：长句流，靠成段叙述推进`,
    );
  }
  const dlg = s.dialogue_char_ratio ?? 0;
  if (dlg) {
    out.push(
      dlg >= 0.3
        ? `对白占 ${pct(s.dialogue_char_ratio)}，是以对话推的书`
        : dlg >= 0.12
          ? `对白占 ${pct(s.dialogue_char_ratio)}，叙述对白均衡`
          : `对白只占 ${pct(s.dialogue_char_ratio)}，主要靠叙述`,
    );
  }
  const bang = s.exclamation_ratio ?? 0;
  if (bang >= 0.02) out.push(`感叹号 ${pct(bang)}，情绪外放、爆点密集`);
  if (s.sentence_len_p90 && s.avg_sentence_len && s.sentence_len_p90 >= s.avg_sentence_len * 2.5) {
    out.push(`日常极短（句均 ${s.avg_sentence_len}）但会突然来一句 ${s.sentence_len_p90} 字的长句——那是爆点句`);
  }
  return out;
}

const StyleSampleSection: React.FC<{
  samples: DeconTextSample[];
  stats: DeconStyleStats | null;
  origin?: string;
  originNote?: string;
}> = ({ samples, stats, origin, originNote }) => (
  <div style={boxStyle}>
    <div style={titleStyle}>
      文风与原文样本
      {stats?.chars ? `（量化基于 ${(stats.chars / 10000).toFixed(1)} 万字正文）` : ''}
    </div>
    {stats && (
      <>
        <StatLine>
          句均 {stats.avg_sentence_len ?? '—'} 字（中位 {stats.median_sentence_len ?? '—'}／最长{' '}
          {stats.sentence_len_p90 ?? '—'}）· 对白 {pct(stats.dialogue_char_ratio)} · 段均{' '}
          {stats.avg_paragraph_len ?? '—'} 字 · 感叹 {pct(stats.exclamation_ratio)} · 疑问{' '}
          {pct(stats.question_ratio)}
        </StatLine>
        {styleReadout(stats).map((t, i) => (
          <StatLine key={i}>
            <Tag color="blue" style={{ margin: '0 4px 0 0', fontSize: 10.5 }}>
              判读
            </Tag>
            {t}
          </StatLine>
        ))}
      </>
    )}
    {origin === 'head' && (
      <StatLine>
        <Text type="warning" style={{ fontSize: 11 }}>
          样本窗口：本地正文事后补章后已变长，此处取拆书时前段窗口（{originNote || '口径与原拆书一致的前 N 字'}）
        </Text>
      </StatLine>
    )}
    <div style={scrollStyle}>
      {samples.map((s, i) => (
        <div key={i} style={{ ...lineStyle, marginBottom: 3 }}>
          <Tag color={s.scene === '开篇' ? 'red' : 'default'} style={{ margin: '0 4px', fontSize: 10.5 }}>
            {s.scene}
          </Tag>
          <Text type="secondary" style={{ fontSize: 11 }}>
            {ch(s.chapter_no) ? `第${s.chapter_no}章` : '出处未标'}
            {typeof s.score === 'number' ? ` · 命中 ${s.score}` : ''}
          </Text>
          <div style={{ ...subStyle, marginTop: 1 }}>{s.text}</div>
        </div>
      ))}
    </div>
  </div>
);

/**
 * 结构化展示（孵化两个面板共用）：按「宏观剧情骨架 → 设定骨架 → 微观台账」排序，
 * 每节首行给结论，明细放在限高滚动区里。
 */
export function DeconAssetsCards({ cov }: { cov: any }) {
  const a = extractDeconAssets(cov);
  if (!a) return null;
  return (
    <>
      {a.eventCards.length > 0 && <EventCardSection cards={a.eventCards} />}
      {Object.keys(a.characterTimelines).length > 0 && (
        <TimelineSection timelines={a.characterTimelines} />
      )}
      {a.foreshadows.length > 0 && <ForeshadowSection foreshadows={a.foreshadows} />}
      {a.worldRules.length > 0 && <WorldRuleSection rules={a.worldRules} />}
      {a.factions.length > 0 && <FactionSection factions={a.factions} />}
      {a.entities.length > 0 && <EntitySection entities={a.entities} />}
      {a.relations.length > 0 && <RelationSection relations={a.relations} />}
      {a.weirdPlots.length > 0 && <WeirdPlotSection plots={a.weirdPlots} />}
      {(a.textSamples.length > 0 || a.styleStats) && (
        <StyleSampleSection
          samples={a.textSamples}
          stats={a.styleStats}
          origin={cov?.sampleOrigin ?? cov?.sample_origin}
          originNote={cov?.sampleOriginNote ?? cov?.sample_origin_note}
        />
      )}
    </>
  );
}
