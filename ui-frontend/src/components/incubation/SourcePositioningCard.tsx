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
import React from 'react';
import { Card, Radio, Select, Space, Typography, Alert, Tag } from 'antd';
import { AimOutlined, LockOutlined } from '@ant-design/icons';
import {
  CREATION_CHANNELS,
  SHORT_WORD_TIERS,
  shortWordTierLabel,
  categoriesOfChannel,
  channelName,
  type ChannelKey,
} from '@/constants/creationLexicon';
import type { ProjectBlueprint, StoryLength, ShortWordTier } from '@/types/incubation';

const { Text } = Typography;

export interface SourcePositioningPatch {
  story_length?: StoryLength;
  word_count_tier?: ShortWordTier;
  channel: ChannelKey | '';
  category: string;
}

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

/** 频道 + 分类是否已完整设定 */
export function isPositioningComplete(bp?: Partial<ProjectBlueprint> | null): boolean {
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
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 220, flex: 1 }}>
          <Text style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
            {storyLength === 'short' ? '短篇题材' : '分类'}（单选
            {channel ? ` · ${channelName(channel)} ${categories.length} 类` : ''}）
          </Text>
          <Select
            size="small"
            style={{ width: '100%' }}
            placeholder={channel ? (storyLength === 'short' ? '选择短篇题材' : '选择分类') : '请先选择频道'}
            value={category || undefined}
            disabled={readOnly || !channel}
            showSearch
            optionFilterProp="label"
            onChange={(v) =>
              onChange({
                story_length: storyLength,
                word_count_tier: storyLength === 'short' ? wordTier : undefined,
                channel,
                category: v,
              })
            }
            options={categories.map((c) => ({ label: c, value: c }))}
          />
        </div>
      </Space>

      {showValidation && !complete && (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 12, borderRadius: 8 }}
          description={
            <span style={{ fontSize: 12 }}>
              {!channel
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
