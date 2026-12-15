/**
 * SourcePositioningCard - 孵化定位卡（创作来源阶段前置条件）
 *
 * 产品约定：进入孵化工作区前必须先确定「频道（男频/女频）+ 分类」，
 * 工作区内的一切（AI 锚点、抽卡、卡池、AI 选题探索、扫榜默认分类、
 * 质量检查）都以此为基准，避免无定位的空想生成。
 *
 * 定位写入 blueprint.channel / blueprint.category，并同步 genre 组合串
 * （如「男频-东方仙侠」）供书架等处展示。
 * 该卡是唯一入口：「分类与标签」阶段的频道/分类选择器为只读。
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Card, Radio, Select, Space, Typography, Alert, Tag, InputNumber, Button, Tooltip, message } from 'antd';
import { AimOutlined, FireOutlined, LockOutlined } from '@ant-design/icons';
import {
  CREATION_CHANNELS,
  SHORT_WORD_TIERS,
  shortWordTierLabel,
  categoriesOfChannel,
  channelName,
  type ChannelKey,
} from '@/constants/creationLexicon';
import type { ProjectBlueprint, StoryLength, ShortWordTier } from '@/types/incubation';
import {
  aggregateTopicChips,
  boardSpecs,
  grabBenchmark,
  type TopicChip,
} from '@/views/incubation/benchmarkBoards';

const { Text } = Typography;

export interface SourcePositioningPatch {
  story_length?: StoryLength;
  word_count_tier?: ShortWordTier;
  short_target_words?: number;
  short_section_count?: number;
  channel: ChannelKey | '';
  category: string;
}

const SHORT_WORD_PRESETS: Array<{ value: number; label: string }> = [
  { value: 6000, label: '6,000 字' },
  { value: 8000, label: '8,000 字' },
  { value: 10000, label: '10,000 字' },
  { value: 12000, label: '12,000 字' },
  { value: 15000, label: '15,000 字' },
  { value: 18000, label: '18,000 字' },
  { value: 20000, label: '20,000 字' },
  { value: 21000, label: '21,000 字' },
  { value: 30000, label: '30,000 字' },
];

export interface SourcePositioningCardProps {
  isDark: boolean;
  /** 当前蓝图中的定位（受控） */
  blueprint: ProjectBlueprint;
  onChange: (patch: SourcePositioningPatch) => void;
  /** 只读模式（用于「分类与标签」阶段展示已锁定的定位） */
  readOnly?: boolean;
  /** 是否显示未完成的校验提示 */
  showValidation?: boolean;
}

/** 频道 + 分类是否已完整设定（短篇不分男女频，只需选定短篇题材即可） */
export function isPositioningComplete(bp?: Partial<ProjectBlueprint> | null): boolean {
  if (bp?.story_length === 'short') return Boolean(bp?.category);
  return Boolean(bp?.channel && bp?.category);
}

export const SourcePositioningCard: React.FC<SourcePositioningCardProps> = ({
  isDark: _isDark,
  blueprint,
  onChange,
  readOnly = false,
  showValidation = false,
}) => {
  const storyLength: StoryLength = blueprint?.story_length === 'short' ? 'short' : 'long';
  const wordTier: ShortWordTier = blueprint?.word_count_tier || '1w_3w';
  const channel = (blueprint?.channel || '') as ChannelKey | '';
  const category = blueprint?.category || '';
  const categories = categoriesOfChannel(channel, storyLength);
  const complete = isPositioningComplete(blueprint);

  // 实时抓取热门题材（长篇走长篇多平台榜，短篇走番茄短故事+知乎盐言）
  const [hotTopics, setHotTopics] = useState<TopicChip[]>([]);
  const [hotLoading, setHotLoading] = useState(false);

  useEffect(() => {
    setHotTopics([]);
  }, [storyLength, channel]);

  const handleGrabHotTopics = useCallback(async () => {
    if (storyLength !== 'short' && !channel) {
      message.warning('请先选择频道（男频 / 女频）');
      return;
    }
    setHotLoading(true);
    try {
      const specs = boardSpecs(storyLength, channel);
      const result = await grabBenchmark(specs, {
        channel: storyLength === 'short' ? 'short' : (channel || 'male'),
        topics: [],
        topN: 10,
      });
      const chips = aggregateTopicChips(result.groups.flatMap((g) => g.books), 8);
      setHotTopics(chips);
      if (chips.length === 0) {
        message.info('暂未抓到今日热门题材，请稍后再试');
      } else {
        message.success(`已抓取 ${chips.length} 个${storyLength === 'short' ? '短篇' : '长篇'}热门题材，点击即可选用`);
      }
    } catch (err) {
      console.warn('[SourcePositioningCard] 抓取热门题材失败:', err);
      message.error('抓取热门题材失败，请稍后再试');
    } finally {
      setHotLoading(false);
    }
  }, [channel, storyLength]);

  const handlePickHotTopic = useCallback(
    (topicName: string) => {
      // 优先匹配静态分类池中的精确/近似项，未收录的跨平台新热门题材也允许直接选用
      const exact = categories.find((c) => c === topicName);
      const fuzzy = exact || categories.find((c) => c.includes(topicName) || topicName.includes(c));
      const chosen = fuzzy || topicName;
      onChange({
        story_length: storyLength,
        word_count_tier: storyLength === 'short' ? wordTier : undefined,
        short_target_words: storyLength === 'short' ? (blueprint?.short_target_words || 12000) : undefined,
        short_section_count: storyLength === 'short' ? (blueprint?.short_section_count || 8) : undefined,
        channel,
        category: chosen,
      });
    },
    [categories, onChange, storyLength, wordTier, blueprint?.short_target_words, blueprint?.short_section_count, channel],
  );

  const selectOptions = useMemo(() => {
    const base = categories.map((c) => ({ label: c, value: c }));
    if (category && !categories.includes(category)) {
      return [{ label: `${category}（热门题材）`, value: category }, ...base];
    }
    return base;
  }, [categories, category]);

  const handleLengthChange = (nextLength: StoryLength) => {
    // 切换长篇/短篇时清空分类（两套分类池不同）
    onChange({
      story_length: nextLength,
      word_count_tier: nextLength === 'short' ? wordTier : undefined,
      channel,
      category: '',
    });
  };

  const handleChannelChange = (next: ChannelKey) => {
    // 短篇题材绝大多数男女通用：新频道仍收录当前题材就保留，只有频道专属项才清空
    const keep = category && categoriesOfChannel(next, storyLength).includes(category);
    onChange({
      story_length: storyLength,
      word_count_tier: storyLength === 'short' ? wordTier : undefined,
      channel: next,
      category: keep ? category : '',
    });
  };

  return (
    <Card
      style={{
        borderRadius: 12,
        border: showValidation && !complete
          ? '1px solid var(--ds-error-border)'
          : '1px solid var(--ds-border-subtle)',
        background: 'var(--ds-surface-card)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
        <AimOutlined style={{ color: 'var(--ds-primary)', fontSize: 15 }} />
        <Text strong style={{ fontSize: 14 }}>孵化定位</Text>
        <Tag color="red" style={{ margin: 0, fontSize: 10 }}>必选</Tag>
        {complete && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            已设定：{storyLength === 'short' ? `短篇（${shortWordTierLabel(wordTier)}）· ` : '长篇 · '}
            {channelName(channel)} · {category}
          </Text>
        )}
      </div>

      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 12 }}>
        {storyLength === 'short'
          ? '短篇模式启用精简 5 步流（创作来源 → 标题与导语 → 核心人设与冲突 → 节拍与反转大纲 → 孵化完成），支持孵化完成后一键生成短篇全稿。'
          : '先确定作品篇幅、频道与分类。后续工作区的灵感卡、AI 选题、扫榜与质量检查都会以此为基准筛选素材，避免脱离市场空想。'}
      </Text>

      <Space size={16} wrap align="start" style={{ width: '100%' }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <Text style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>篇幅（单选）</Text>
          <Radio.Group
            value={storyLength}
            onChange={(e) => handleLengthChange(e.target.value as StoryLength)}
            options={[
              { label: '长篇', value: 'long' },
              { label: '短篇', value: 'short' },
            ]}
            optionType="button"
            buttonStyle="solid"
            size="small"
            disabled={readOnly}
          />
        </div>
        {storyLength === 'short' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <Text style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>字数档位（单选）</Text>
            <Radio.Group
              value={wordTier}
              onChange={(e) =>
                onChange({
                  story_length: 'short',
                  word_count_tier: e.target.value as ShortWordTier,
                  short_target_words: blueprint?.short_target_words || 12000,
                  short_section_count: blueprint?.short_section_count || 8,
                  channel,
                  category,
                })
              }
              options={SHORT_WORD_TIERS.map((t) => ({ label: t.label, value: t.id }))}
              optionType="button"
              buttonStyle="solid"
              size="small"
              disabled={readOnly}
            />
          </div>
        )}
        {storyLength === 'short' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }} data-testid="short-story-spec-controls">
            <Text style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
              目标总字数（10 档）与全篇分节
            </Text>
            <Space size={6} wrap>
              <Select
                size="small"
                style={{ width: 116 }}
                disabled={readOnly}
                value={
                  SHORT_WORD_PRESETS.some((p) => p.value === (blueprint?.short_target_words || 12000))
                    ? (blueprint?.short_target_words || 12000)
                    : -1
                }
                onChange={(val) => {
                  const nextWords = val === -1 ? (blueprint?.short_target_words || 16000) : Number(val);
                  onChange({
                    story_length: 'short',
                    word_count_tier: wordTier,
                    short_target_words: nextWords,
                    short_section_count: blueprint?.short_section_count || 8,
                    channel,
                    category,
                  });
                }}
                options={[...SHORT_WORD_PRESETS, { value: -1, label: '自定义' }]}
              />
              <InputNumber
                size="small"
                min={3000}
                max={50000}
                step={1000}
                disabled={readOnly}
                value={blueprint?.short_target_words || 12000}
                onChange={(v) => {
                  if (v === null || v === undefined) return;
                  const n = Math.min(50000, Math.max(3000, Math.round(Number(v))));
                  if (!Number.isFinite(n)) return;
                  onChange({
                    story_length: 'short',
                    word_count_tier: wordTier,
                    short_target_words: n,
                    short_section_count: blueprint?.short_section_count || 8,
                    channel,
                    category,
                  });
                }}
                style={{ width: 96 }}
              />
              <Text style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>分</Text>
              <InputNumber
                size="small"
                min={3}
                max={30}
                step={1}
                disabled={readOnly}
                value={blueprint?.short_section_count || 8}
                onChange={(v) => {
                  if (v === null || v === undefined) return;
                  const n = Math.min(30, Math.max(3, Math.round(Number(v))));
                  if (!Number.isFinite(n)) return;
                  onChange({
                    story_length: 'short',
                    word_count_tier: wordTier,
                    short_target_words: blueprint?.short_target_words || 12000,
                    short_section_count: n,
                    channel,
                    category,
                  });
                }}
                style={{ width: 70 }}
              />
              <Text style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                节（每节约 {Math.round((blueprint?.short_target_words || 12000) / Math.max(1, blueprint?.short_section_count || 8)).toLocaleString()} 字 · 建议第一人称）
              </Text>
            </Space>
          </div>
        )}
        {storyLength !== 'short' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <Text style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>频道（单选）</Text>
            <Radio.Group
              value={channel}
              onChange={(e) => handleChannelChange(e.target.value as ChannelKey)}
              options={CREATION_CHANNELS.map((c) => ({ label: c.name, value: c.id }))}
              optionType="button"
              buttonStyle="solid"
              size="small"
              disabled={readOnly}
            />
          </div>
        )}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 260, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <Text style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
              {storyLength === 'short'
                ? `短篇题材（单选 · ${categories.length} 类）`
                : `分类（单选${channel ? ` · ${channelName(channel)} ${categories.length} 类` : ''}）`}
            </Text>
            {!readOnly && (
              <Tooltip title={`从今日${storyLength === 'short' ? '短故事 / 盐言' : '各大平台'}实时榜单聚合热门题材`}>
                <Button
                  size="small"
                  type="link"
                  icon={<FireOutlined />}
                  loading={hotLoading}
                  disabled={storyLength !== 'short' && !channel}
                  onClick={() => void handleGrabHotTopics()}
                  style={{ padding: 0, height: 'auto', fontSize: 12 }}
                  data-testid="grab-hot-topics-btn"
                >
                  抓取热门题材
                </Button>
              </Tooltip>
            )}
          </div>
          <Select
            size="small"
            style={{ width: '100%' }}
            placeholder={storyLength === 'short' ? '选择短篇题材' : (channel ? '选择分类' : '请先选择频道')}
            value={category || undefined}
            disabled={readOnly || (storyLength !== 'short' && !channel)}
            showSearch
            optionFilterProp="label"
            onChange={(v) =>
              onChange({
                story_length: storyLength,
                word_count_tier: storyLength === 'short' ? wordTier : undefined,
                short_target_words: storyLength === 'short' ? (blueprint?.short_target_words || 12000) : undefined,
                short_section_count: storyLength === 'short' ? (blueprint?.short_section_count || 8) : undefined,
                channel,
                category: v,
              })
            }
            options={selectOptions}
          />
          {hotTopics.length > 0 && !readOnly && (
            <div
              data-testid="hot-topics-list"
              style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginTop: 4 }}
            >
              <Text type="secondary" style={{ fontSize: 11 }}>
                今日热门：
              </Text>
              {hotTopics.map((chip) => {
                const active = category === chip.name || (category && chip.name.includes(category));
                return (
                  <Tooltip
                    key={chip.name}
                    title={`今日在榜 ${chip.count} 本 · 覆盖 ${chip.platforms} 个平台，点击直接选中`}
                  >
                    <Tag
                      color={active ? 'blue' : 'default'}
                      onClick={() => handlePickHotTopic(chip.name)}
                      style={{ cursor: 'pointer', margin: 0, fontSize: 11.5, borderRadius: 999 }}
                    >
                      {chip.name}
                    </Tag>
                  </Tooltip>
                );
              })}
            </div>
          )}
        </div>
      </Space>

      {showValidation && !complete && (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 12, borderRadius: 8 }}
          description={
            <span style={{ fontSize: 12 }}>
              {storyLength === 'short'
                ? '请选择短篇题材，才能进入孵化工作区。'
                : !channel
                  ? '请先选择频道（男频 / 女频），再选择分类，才能进入孵化工作区。'
                  : '请选择该频道下的具体分类，才能进入孵化工作区。'}
            </span>
          }
        />
      )}

      {readOnly && complete && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            marginTop: 12,
            fontSize: 12,
            color: 'var(--ds-text-secondary)',
          }}
        >
          <LockOutlined style={{ fontSize: 11 }} />
          <span>定位已在「创作来源」阶段设定，如需修改请返回该阶段调整。</span>
        </div>
      )}
    </Card>
  );
};

export default SourcePositioningCard;
