/**
 * ClassificationPanel - 分类与标签（作品孵化中心选题入口）
 *
 * 六项核心信息类之①：频道单选（男频/女频）→ 分类单选（男频 19 / 女频 18）→
 * 核心流派多选（100+ 词库）→ 关键标签多选（80+ 词库，推荐 3-5 个）。
 *
 * 所有变更实时写入作品蓝图（channel/category/core_genres/key_tags/genre），
 * genre 自动生成「频道-分类」组合串，兼容书架等下游模块展示。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { App, Radio, Select, Tag, Tooltip, Alert, Button, Modal, Spin, Input, Space, Segmented } from 'antd';
import { TagsOutlined, LockOutlined, RobotOutlined, ReloadOutlined, CheckOutlined, ThunderboltOutlined } from '@ant-design/icons';
import type { IncubationProject, ProjectBlueprint } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { generateStageStrict } from '@/api/incubate';
import { buildIncubateContext } from '@/utils/incubationContext';
import {
  generateCombinations,
  type ThesisCombination,
  type ThesisMode,
} from '@/utils/thesisEngine';
import { fetchMarketHeat } from '@/api/thesis';
import {
  CREATION_CHANNELS,
  channelName,
  categoriesOfChannel,
  genresOfChannel,
  tagsOfChannel,
  type ChannelKey,
} from '@/constants/creationLexicon';
import { readInsightSource } from '@/utils/insightSource';
import InsightReportDrawer from './InsightReportDrawer';

interface ClassificationPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

const inputStyle = {
  width: '100%',
  borderRadius: 8,
  background: 'var(--ds-surface)',
  borderColor: 'var(--ds-border)',
};

function parseTagList(raw: unknown): string[] {
  if (Array.isArray(raw)) {
    return raw.map((x) => String(x || '').trim()).filter(Boolean);
  }
  if (typeof raw !== 'string') return [];
  return Array.from(
    new Set(
      raw
        .split(/[、，,;/|\n]+/)
        .map((s) => s.replace(/^[-•·\d.\s]+/, '').trim())
        .filter((s) => s.length > 0 && s.length <= 20),
    ),
  );
}

/**
 * 词库名与报告正文的确定性匹配分值（0 token、毫秒级）。
 *
 * 全名命中权重最高；再退一步认「去掉常见后缀后的核心词」（如
 * 「女性互助觉醒」→「女性互助」、「第一人称虐恋」→「第一人称」），
 * 让报告里的自然表述也能对上词库条目，而不是非得逐字一致。
 */
export function scoreLexiconName(text: string, name: string): number {
  if (!text || !name) return 0;
  let score = 0;
  if (text.includes(name)) score += name.length * 2;
  const suffixes = ['觉醒', '反杀', '破局', '甜宠', '反转', '爽文', '虐恋', '共情', '叙事', '主角', '文', '流'];
  const cores = new Set<string>();
  for (const suf of suffixes) {
    if (name.endsWith(suf) && name.length - suf.length >= 3) {
      cores.add(name.slice(0, -suf.length));
    }
  }
  for (const seg of name.split(/[·/、（）()]/)) {
    if (seg.length >= 3) cores.add(seg);
  }
  for (const core of cores) {
    if (text.includes(core)) score += core.length;
  }
  return score;
}

/**
 * 报告正文 → 当前频道/篇幅词库内的流派与标签（确定性、即时）。
 * 只返回真实存在于词库里的名字，避免像模型那样产出「词库里没有的选项」。
 */
export function matchReportToLexicon(
  text: string,
  channel: ChannelKey | '',
  storyLength: 'long' | 'short',
  limits: { genres?: number; tags?: number } = {},
): { genres: string[]; tags: string[] } {
  const genreLimit = limits.genres ?? 3;
  const tagLimit = limits.tags ?? 5;
  const pick = (
    pool: Array<{ name: string; weight: number }>,
    limit: number,
  ): string[] =>
    pool
      .map((item) => ({ name: item.name, score: scoreLexiconName(text, item.name), weight: item.weight }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score || b.weight - a.weight)
      .slice(0, limit)
      .map((x) => x.name);
  return {
    genres: pick(genresOfChannel(channel, storyLength), genreLimit),
    tags: pick(tagsOfChannel(channel, storyLength), tagLimit),
  };
}

export const ClassificationPanel: React.FC<ClassificationPanelProps> = ({
  project,
  isDark: _isDark,
  autoSave,
}) => {
  const { message } = App.useApp();
  const bp = project.blueprint;
  const channel = bp.channel as ChannelKey | '';

  // ── 来源识别：从「多榜 AI 解读」创建的项目，第一步不是空白表单 ──
  // 判据集中在 utils/insightSource（手动新建的项目命中不了），因此两边第一步天然不同。
  const insight = readInsightSource(project);
  const insightSourced = insight.sourced;
  const insightReport = insight.report;
  const insightBooks = insight.totalBooks;
  const insightBoards = insight.boards;

  const [recOpen, setRecOpen] = useState(false);
  const [recTab, setRecTab] = useState<'ai' | 'explore'>('ai');
  const [recLoading, setRecLoading] = useState(false);
  const [recHint, setRecHint] = useState('');
  const [recGenres, setRecGenres] = useState<string[]>([]);
  const [recTags, setRecTags] = useState<string[]>([]);
  const [pickedGenres, setPickedGenres] = useState<string[]>([]);
  const [pickedTags, setPickedTags] = useState<string[]>([]);
  const [exploreMode, setExploreMode] = useState<ThesisMode>('associated');
  const [exploreCombos, setExploreCombos] = useState<ThesisCombination[]>([]);
  const [selectedComboId, setSelectedComboId] = useState<string>('');
  const [marketHeat, setMarketHeat] = useState<Record<string, number>>({});
  const [marketSampleCount, setMarketSampleCount] = useState(0);
  const marketLoadedRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const reqSeqRef = useRef(0);
  // 解读来源项目：首次进入自动按报告填充流派/标签（每个项目只自动跑一次）
  const [insightFilling, setInsightFilling] = useState(false);
  const [insightFilled, setInsightFilled] = useState(false);
  const [insightReportOpen, setInsightReportOpen] = useState(false);
  const insightFillRef = useRef('');

  const ensureMarketHeat = useCallback(async () => {
    if (marketLoadedRef.current) return;
    marketLoadedRef.current = true;
    try {
      const data = await fetchMarketHeat();
      if (data && Array.isArray(data.hot_tags)) {
        const heatMap: Record<string, number> = {};
        data.hot_tags.forEach((t) => {
          if (t && typeof t.name === 'string') heatMap[t.name] = t.heat;
        });
        setMarketHeat(heatMap);
        setMarketSampleCount(Number(data.sample_count) || 0);
      }
    } catch (err) {
      console.warn('市场特征关联库加载失败（降级静态权重）:', err);
    }
  }, []);

  const rollExploreCombos = useCallback(
    (nextMode?: ThesisMode) => {
      const targetMode = nextMode ?? exploreMode;
      const combos = generateCombinations(
        {
          mode: targetMode,
          channel,
          category: bp.category,
          lockedGenres: bp.core_genres,
          lockedTags: bp.key_tags,
          genreCount: 3,
          tagCount: 4,
          marketHeat,
          sampleCount: marketSampleCount,
        },
        3,
      );
      setExploreCombos(combos);
      if (combos.length > 0) {
        setSelectedComboId(combos[0].id);
        setPickedGenres(combos[0].genres);
        setPickedTags(combos[0].tags);
      } else {
        setSelectedComboId('');
        setPickedGenres([]);
        setPickedTags([]);
      }
    },
    [exploreMode, channel, bp.category, bp.core_genres, bp.key_tags, marketHeat, marketSampleCount],
  );

  const cancelPendingRecommend = () => {
    abortRef.current?.abort();
    abortRef.current = null;
  };

  useEffect(() => () => cancelPendingRecommend(), []);

  /** 保存分类与标签（story_length/word_count_tier/channel/category/core_genres/key_tags/genre 联动落库） */
  const storyLength = bp.story_length === 'short' ? 'short' : 'long';
  const wordTier = bp.word_count_tier || '1w_3w';
  const savePatch = (patch: Partial<ProjectBlueprint>) => {
    const next: Partial<ProjectBlueprint> = { ...patch };
    const len = next.story_length ?? storyLength;
    const ch = (next.channel ?? channel) as ChannelKey | '';
    const cat = next.category !== undefined ? next.category : bp.category;
    next.genre = ch && cat ? (len === 'short' ? cat : `${channelName(ch)}-${cat}`) : '';
    autoSave.schedule({ blueprint: next as ProjectBlueprint });
  };

  /**
   * 从「多榜 AI 解读」报告直接生成并写入核心流派 / 关键标签。
   * 与普通推荐的区别：上下文里带的是**报告正文**（截 8000 字），
   * 而不是通用来源摘要——第一步的结论真正来自用户刚看的那份解读。
   */
  const fillFromInsightReport = async (silent = false) => {
    if (!insightSourced || !insightReport) return;
    setInsightFilling(true);
    try {
      const ctx = buildIncubateContext(project, 'category');
      const payload = {
        ...ctx,
        sources_text: [
          `【多榜 AI 解读报告（本项目创作来源）】\n${insightReport.slice(0, 8000)}`,
          '请只基于这份解读报告里的真实结论，为这个项目挑选最贴合的「核心流派」与「关键标签」；'
            + '不要编造报告里没有的题材，也不要写客套话。',
        ].join('\n\n'),
      };
      const res = await generateStageStrict('category', payload);
      const fields = (res?.fields ?? {}) as Record<string, unknown>;
      const genres = parseTagList(
        fields.genres ?? fields.core_genres ?? fields.coreGenres ?? fields['核心流派'],
      );
      const tags = parseTagList(
        fields.tags ?? fields.key_tags ?? fields.keyTags ?? fields['关键标签'],
      );
      if (genres.length === 0 && tags.length === 0) {
        if (!silent) message.warning('这次没解析出流派/标签，可换个模型或点「AI 推荐流派与标签」再试');
        return;
      }
      savePatch({ core_genres: genres, key_tags: tags });
      setInsightFilled(true);
      if (!silent) message.success('已按解读报告重新填入流派与标签');
    } catch (err) {
      if (!silent) {
        console.error('按解读报告填充失败:', err);
        message.error('按解读报告填充暂时不可用，请稍后再试');
      }
    } finally {
      setInsightFilling(false);
    }
  };

  // 解读来源项目首次进入：流派/标签为空 ⇒ 用报告正文做**确定性匹配**秒填
  // （不调模型、不等待；「按报告重填」才是显式的 AI 深挖）
  useEffect(() => {
    if (!insightSourced || !insightReport) return;
    if (insightFillRef.current === project.project_id) return;
    if ((bp.core_genres?.length ?? 0) > 0 || (bp.key_tags?.length ?? 0) > 0) return;
    insightFillRef.current = project.project_id;
    const matched = matchReportToLexicon(insightReport, channel, storyLength);
    if (matched.genres.length === 0 && matched.tags.length === 0) return;
    savePatch({ core_genres: matched.genres, key_tags: matched.tags });
    setInsightFilled(true);
    // 只在项目切换或首次进入时触发；savePatch 随渲染更新不影响本次语义
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [insightSourced, project.project_id, insightReport.length, bp.core_genres?.length, bp.key_tags?.length]);

  const handleChannelChange = (value: ChannelKey) => {
    // 通用题材两边都有：换频道时留着；只有频道专属题材失效才清空
    const keep = bp.category && categoriesOfChannel(value, storyLength).includes(bp.category);
    savePatch({ channel: value, category: keep ? bp.category : '' });
  };

  const closeRecModal = () => {
    cancelPendingRecommend();
    reqSeqRef.current += 1;
    setRecLoading(false);
    setRecOpen(false);
  };

  const fetchRecommendations = async (extraHint?: string, avoidPrevious = false) => {
    cancelPendingRecommend();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = ++reqSeqRef.current;

    setRecTab('ai');
    setRecOpen(true);
    setRecLoading(true);
    try {
      const ctx = buildIncubateContext(project, 'category');
      const hintText = (extraHint ?? recHint).trim();
      const extraNotes: string[] = [];
      if (hintText) {
        extraNotes.push(`作者偏好补充：${hintText}`);
      }
      if (avoidPrevious && (recGenres.length > 0 || recTags.length > 0)) {
        extraNotes.push(
          `请换一批不同角度的组合，尽量避开上一批已推荐项（流派：${recGenres.join('、') || '无'}；标签：${recTags.join('、') || '无'}）`,
        );
      }
      const payload = extraNotes.length > 0
        ? {
            ...ctx,
            sources_text: [ctx.sources_text, ...extraNotes].filter(Boolean).join('\n\n'),
          }
        : ctx;

      const res = await generateStageStrict('category', payload, undefined, controller.signal);
      if (seq !== reqSeqRef.current) return;

      const fields = (res?.fields ?? {}) as Record<string, unknown>;
      const genres = parseTagList(
        fields.genres ?? fields.core_genres ?? fields.coreGenres ?? fields['核心流派'],
      );
      const tags = parseTagList(
        fields.tags ?? fields.key_tags ?? fields.keyTags ?? fields['关键标签'],
      );

      if (genres.length === 0 && tags.length === 0) {
        message.warning('暂时未能解析出推荐标签，请点击「换一批推荐」重试');
      }
      setRecGenres(genres);
      setRecTags(tags);
      setPickedGenres(genres);
      setPickedTags(tags);
    } catch (err) {
      if (controller.signal.aborted || seq !== reqSeqRef.current) return;
      console.error('AI 推荐流派与标签失败:', err);
      message.error('推荐暂时不可用，请稍后再试');
    } finally {
      if (seq === reqSeqRef.current) {
        setRecLoading(false);
      }
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
    }
  };

  const applyRecommendations = (mode: 'replace' | 'append') => {
    if (pickedGenres.length === 0 && pickedTags.length === 0) {
      message.warning('请至少勾选 1 个流派或标签');
      return;
    }
    const nextGenres =
      mode === 'append'
        ? Array.from(new Set([...(bp.core_genres ?? []), ...pickedGenres]))
        : pickedGenres;
    const nextTags =
      mode === 'append'
        ? Array.from(new Set([...(bp.key_tags ?? []), ...pickedTags]))
        : pickedTags;
    savePatch({
      core_genres: nextGenres,
      key_tags: nextTags,
    });
    message.success(mode === 'append' ? '已追加选中流派与标签' : '已写入推荐流派与标签');
    setRecOpen(false);
  };

  const selectedGenreOptions = genresOfChannel(channel, storyLength).map((g) => ({
    label: g.name,
    value: g.name,
  }));
  const selectedTagOptions = tagsOfChannel(channel, storyLength).map((t) => ({
    label: t.name,
    value: t.name,
  }));

  return (
    <section
      style={{
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        padding: '14px 16px 16px',
      }}
      aria-label="分类与标签（选题入口）"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12, flexWrap: 'wrap' }}>
        <TagsOutlined style={{ color: 'var(--ds-primary)' }} />
        <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
          分类与标签
        </span>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          选题入口
        </span>
        {bp.thesis_source && (
          <Tooltip title={`本方案来源：${bp.thesis_source}`}>
            <Tag icon={<LockOutlined />} color="purple" style={{ margin: 0 }}>
              {bp.thesis_source}
            </Tag>
          </Tooltip>
        )}
        <span style={{ marginLeft: 'auto', flexShrink: 0 }}>
          <Button
            size="small"
            icon={<RobotOutlined />}
            loading={recLoading}
            onClick={() => void fetchRecommendations()}
          >
            AI 推荐流派与标签
          </Button>
        </span>
      </div>

      {/* 解读来源项目：第一步与手动新建不同 —— 流派/标签由报告自动填入 */}
      {insightSourced && (
        <Alert
          type="success"
          showIcon
          icon={<ThunderboltOutlined />}
          style={{ borderRadius: 8, padding: '6px 12px', fontSize: 12, marginBottom: 10 }}
          description={
            insightFilling
              ? '正在用 AI 按「多榜 AI 解读」报告重新提炼核心流派与关键标签…'
              : `本项目由「多榜 AI 解读」创建${
                  insightBooks > 0
                    ? `（${insightBooks} 本样本${insightBoards.length ? ` · ${insightBoards.length} 个榜` : ''}）`
                    : ''
                }：流派与标签${
                  insightFilled || bp.core_genres.length > 0 || bp.key_tags.length > 0
                    ? '已按报告结论秒填（规则匹配）'
                    : '会按报告结论秒填（规则匹配）'
                }，可直接修改；需要更深提炼可点「按报告重填」。`
          }
          action={
            <Space size={6} wrap>
              <Button size="small" onClick={() => setInsightReportOpen(true)}>
                查看完整报告
              </Button>
              <Button size="small" loading={insightFilling} onClick={() => void fillFromInsightReport()}>
                按报告重填
              </Button>
            </Space>
          }
        />
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {/* 篇幅 + 字数档位 + 频道 + 分类：直接可编辑，自动同步顶栏定位与百书熔炉 */}
        <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-start' }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>篇幅（单选）</span>
            <Radio.Group
              value={storyLength}
              onChange={(e) => {
                const nextLen = e.target.value as 'long' | 'short';
                savePatch({
                  story_length: nextLen,
                  word_count_tier: nextLen === 'short' ? wordTier : undefined,
                  category: '',
                  core_genres: [],
                  key_tags: [],
                });
              }}
              options={[
                { label: '长篇', value: 'long' },
                { label: '短篇', value: 'short' },
              ]}
              optionType="button"
              buttonStyle="solid"
              size="small"
            />
          </div>
          {storyLength === 'short' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>字数档位</span>
              <Radio.Group
                value={wordTier}
                onChange={(e) => savePatch({ story_length: 'short', word_count_tier: e.target.value })}
                options={[
                  { label: '1万字内', value: 'under_1w' },
                  { label: '1~3万字', value: '1w_3w' },
                  { label: '3~8万字', value: '3w_8w' },
                ]}
                optionType="button"
                buttonStyle="solid"
                size="small"
              />
            </div>
          )}
          {storyLength !== 'short' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>频道（单选）</span>
              <Radio.Group
                value={channel}
                onChange={(e) => handleChannelChange(e.target.value as ChannelKey)}
                options={CREATION_CHANNELS.map((c) => ({ label: c.name, value: c.id }))}
                optionType="button"
                buttonStyle="solid"
                size="small"
              />
            </div>
          )}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 220, flex: 1 }}>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
              {storyLength === 'short'
                ? `短篇题材（单选 · ${categoriesOfChannel(channel, 'short').length} 类）`
                : `分类（单选${channel ? ` · ${channelName(channel)} ${categoriesOfChannel(channel, 'long').length} 类` : ''}）`}
            </span>
            <Select
              size="small"
              style={inputStyle}
              placeholder={storyLength === 'short' ? '选择短篇题材' : (channel ? '选择分类（影响流派/标签候选池）' : '请先选择频道')}
              value={bp.category || undefined}
              disabled={storyLength !== 'short' && !channel}
              showSearch
              optionFilterProp="label"
              onChange={(v) => savePatch({ category: v || '' })}
              options={categoriesOfChannel(channel, storyLength).map((c) => ({ label: c, value: c }))}
              allowClear
            />
          </div>
        </div>

        {/* 核心流派（多选） */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
            核心流派（多选 · {selectedGenreOptions.length} 可选{storyLength !== 'short' && channel ? ` · 已按${channelName(channel)}过滤` : ''}）
          </span>
          <Select
            mode="multiple"
            size="small"
            style={inputStyle}
            placeholder={
              storyLength === 'short'
                ? '选择短篇流派，如：弹幕剧透文、追妻火葬场、极品亲戚反杀'
                : '选择创作套路流派，如：系统流、苟道流'
            }
            value={bp.core_genres}
            onChange={(v: string[]) => savePatch({ core_genres: v })}
            options={selectedGenreOptions}
            showSearch
            optionFilterProp="label"
            maxTagCount={6}
          />
        </div>

        {/* 关键标签（多选） */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
            关键标签（多选 · 推荐 3-5 个 · {selectedTagOptions.length} 可选）
          </span>
          <Select
            mode="multiple"
            size="small"
            style={inputStyle}
            placeholder={
              storyLength === 'short'
                ? '选择短篇标签，如：第一人称、没苦硬吃、极限反转、发疯文学'
                : '选择题材/设定元素标签，如：金手指、扮猪吃虎'
            }
            value={bp.key_tags}
            onChange={(v: string[]) => savePatch({ key_tags: v })}
            options={selectedTagOptions}
            showSearch
            optionFilterProp="label"
            maxTagCount={8}
          />
        </div>

        {/* 当前方案摘要 */}
        {(bp.category || bp.core_genres.length > 0 || bp.key_tags.length > 0) && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>当前方案：</span>
            {bp.genre && <Tag color="geekblue">{bp.genre}</Tag>}
            {bp.core_genres.map((g) => (
              <Tag key={`g_${g}`} color="blue">
                {g}
              </Tag>
            ))}
            {bp.key_tags.map((t) => (
              <Tag key={`t_${t}`} color="cyan">
                {t}
              </Tag>
            ))}
          </div>
        )}

        {storyLength !== 'short' && !bp.channel && (
          <Alert
            type="info"
            showIcon
            description="先选择频道与分类，AI 推荐与百书熔炉会据此匹配更贴合赛道的组合方案。"
            style={{ borderRadius: 8, padding: '6px 12px', fontSize: 12 }}
          />
        )}
      </div>

      {/* 统一推荐弹窗：AI 智能推荐 + 榜单随机碰撞（0 token 秒出） */}
      <Modal
        title={
          <Space size={8}>
            <RobotOutlined style={{ color: 'var(--ds-primary)' }} />
            <span>AI 推荐流派与标签</span>
            {bp.genre && <Tag color="geekblue" style={{ margin: 0, fontWeight: 400 }}>{bp.genre}</Tag>}
          </Space>
        }
        open={recOpen}
        onCancel={closeRecModal}
        width={560}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {recTab === 'ai' ? (
              <Button
                icon={<ReloadOutlined />}
                loading={recLoading}
                onClick={() => void fetchRecommendations(undefined, true)}
              >
                换一批推荐
              </Button>
            ) : (
              <Button
                icon={<ThunderboltOutlined />}
                onClick={() => rollExploreCombos()}
              >
                换一批组合
              </Button>
            )}
            <Space size={8}>
              <Button onClick={closeRecModal}>取消</Button>
              {(bp.core_genres.length > 0 || bp.key_tags.length > 0) && (
                <Button
                  disabled={(recTab === 'ai' && recLoading) || (pickedGenres.length === 0 && pickedTags.length === 0)}
                  onClick={() => applyRecommendations('append')}
                >
                  追加写入
                </Button>
              )}
              <Button
                type="primary"
                icon={<CheckOutlined />}
                disabled={(recTab === 'ai' && recLoading) || (pickedGenres.length === 0 && pickedTags.length === 0)}
                onClick={() => applyRecommendations('replace')}
              >
                采纳写入
              </Button>
            </Space>
          </div>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <Segmented
            block
            size="small"
            value={recTab}
            onChange={(val) => {
              const next = val as 'ai' | 'explore';
              setRecTab(next);
              if (next === 'explore') {
                if (storyLength !== 'short') {
                  void ensureMarketHeat();
                }
                if (exploreCombos.length === 0) {
                  rollExploreCombos();
                } else {
                  const chosen = exploreCombos.find((c) => c.id === selectedComboId) ?? exploreCombos[0];
                  if (chosen) {
                    setSelectedComboId(chosen.id);
                    setPickedGenres(chosen.genres);
                    setPickedTags(chosen.tags);
                  }
                }
              } else {
                setPickedGenres(recGenres);
                setPickedTags(recTags);
              }
            }}
            options={[
              { label: 'AI 智能推荐', value: 'ai' },
              { label: '榜单随机碰撞（免等待）', value: 'explore' },
            ]}
          />

          {recTab === 'explore' ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                <Radio.Group
                  size="small"
                  optionType="button"
                  buttonStyle="solid"
                  value={exploreMode}
                  onChange={(e) => {
                    const m = e.target.value as ThesisMode;
                    setExploreMode(m);
                    rollExploreCombos(m);
                  }}
                  options={[
                    { label: '关联随机', value: 'associated' },
                    { label: '完全随机', value: 'pure_random' },
                    { label: '定向随机', value: 'directed' },
                  ]}
                />
                {storyLength !== 'short' && marketSampleCount > 0 && (
                  <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                    关联图谱 · 榜单样本 {marketSampleCount} 本
                  </span>
                )}
              </div>

              {exploreCombos.length > 0 ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {exploreCombos.map((combo, idx) => {
                    const active = combo.id === selectedComboId;
                    return (
                      <div
                        key={combo.id}
                        role="button"
                        tabIndex={0}
                        onClick={() => {
                          setSelectedComboId(combo.id);
                          setPickedGenres(combo.genres);
                          setPickedTags(combo.tags);
                        }}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            setSelectedComboId(combo.id);
                            setPickedGenres(combo.genres);
                            setPickedTags(combo.tags);
                          }
                        }}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 8,
                          border: active ? '1.5px solid var(--ds-primary)' : '1px solid var(--ds-border)',
                          background: active ? 'var(--ds-surface-hover)' : 'var(--ds-surface)',
                          cursor: 'pointer',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 6,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                          <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                            组合 {idx + 1}
                          </span>
                          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                            市场契合 {combo.metrics.marketAffinity}% · 新颖度 {combo.metrics.novelty}%
                          </span>
                        </div>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                          {combo.genres.map((g) => (
                            <Tag key={`eg_${g}`} color="blue" style={{ margin: 0 }}>{g}</Tag>
                          ))}
                          {combo.tags.map((t) => (
                            <Tag key={`et_${t}`} color="cyan" style={{ margin: 0 }}>{t}</Tag>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div style={{ padding: '20px 0', textAlign: 'center', fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                  请先选择频道与分类，再点击「换一批组合」探索流派与标签搭配
                </div>
              )}
            </div>
          ) : (
            <>
              <div style={{ display: 'flex', gap: 8 }}>
                <Input
                  size="small"
                  value={recHint}
                  onChange={(e) => setRecHint(e.target.value)}
                  onPressEnter={() => void fetchRecommendations()}
                  placeholder="补充偏好（可选，如：偏暗黑、轻松日常、无女主、快节奏）…"
                />
                <Button size="small" loading={recLoading} onClick={() => void fetchRecommendations()}>
                  按偏好推荐
                </Button>
              </div>

              {recLoading ? (
                <div style={{ padding: '28px 0', textAlign: 'center' }}>
                  <Spin />
                  <div style={{ marginTop: 10, fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                    正在结合赛道定位挑选高匹配流派与标签…
                  </div>
                </div>
              ) : (
                <>
                  <div>
                    <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
                      推荐核心流派（点击可勾选/取消，已选 {pickedGenres.length} 个）
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                      {recGenres.length > 0 ? (
                        recGenres.map((g) => {
                          const checked = pickedGenres.includes(g);
                          return (
                            <Tag.CheckableTag
                              key={g}
                              checked={checked}
                              onChange={(next) =>
                                setPickedGenres((prev) =>
                                  next ? Array.from(new Set([...prev, g])) : prev.filter((x) => x !== g),
                                )
                              }
                              style={{
                                border: '1px solid var(--ds-border)',
                                borderRadius: 6,
                                padding: '3px 10px',
                                fontSize: 12.5,
                              }}
                            >
                              {g}
                            </Tag.CheckableTag>
                          );
                        })
                      ) : (
                        <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>暂无推荐流派</span>
                      )}
                    </div>
                  </div>

                  <div>
                    <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
                      推荐关键标签（点击可勾选/取消，已选 {pickedTags.length} 个）
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                      {recTags.length > 0 ? (
                        recTags.map((t) => {
                          const checked = pickedTags.includes(t);
                          return (
                            <Tag.CheckableTag
                              key={t}
                              checked={checked}
                              onChange={(next) =>
                                setPickedTags((prev) =>
                                  next ? Array.from(new Set([...prev, t])) : prev.filter((x) => x !== t),
                                )
                              }
                              style={{
                                border: '1px solid var(--ds-border)',
                                borderRadius: 6,
                                padding: '3px 10px',
                                fontSize: 12.5,
                              }}
                            >
                              {t}
                            </Tag.CheckableTag>
                          );
                        })
                      ) : (
                        <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>暂无推荐标签</span>
                      )}
                    </div>
                  </div>
                </>
              )}
            </>
          )}
        </div>
      </Modal>

      {/* 报告随时可看：不离开孵化工作区，也不用切回「AI 解读」标签页 */}
      {insightSourced && (
        <InsightReportDrawer
          open={insightReportOpen}
          onClose={() => setInsightReportOpen(false)}
          report={insightReport}
          title={project.project_name || '多榜 AI 解读报告'}
          totalBooks={insightBooks}
          boards={insightBoards}
        />
      )}
    </section>
  );
};

export default ClassificationPanel;
