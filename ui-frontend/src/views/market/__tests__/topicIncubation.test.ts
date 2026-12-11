import { describe, expect, it } from 'vitest';
import { buildTopicProjectPatch, buildTopicSeedPrompt, buildTopicSourceCard } from '../topicIncubation';
import type { TopicGapCard } from '@/components/ranking/TopicHotspotRadarPanel';

const card: TopicGapCard = {
  topic: '追妻火葬场',
  stage: '蓝海趋势',
  gapScore: 82,
  heatScore: 60,
  crowdingScore: 20,
  trend: [1, 2],
  risk: '',
  opportunity: '竞争尚不拥挤，适合切入差异化新书。',
  samples: ['坏男孩您别跑', '春日'],
};

describe('题材雷达送入孵化', () => {
  it('生成的项目与来源卡保留题材、机会、样本与分数', () => {
    const patch = buildTopicProjectPatch(card);
    expect(patch.project_name).toContain('追妻火葬场');
    expect(patch.blueprint.title).toContain('追妻火葬场');
    expect(patch.blueprint.intro).toContain('差异化');
    const source = buildTopicSourceCard(card);
    expect(source.title).toContain('追妻火葬场');
    expect(source.gap_score).toBe(82);
    expect(source.samples).toEqual(['坏男孩您别跑', '春日']);
  });

  it('AI 输入需求包含真实题材与切入建议，不丢上下文', () => {
    const prompt = buildTopicSeedPrompt(card);
    expect(prompt).toContain('追妻火葬场');
    expect(prompt).toContain('82');
    expect(prompt).toContain('竞争尚不拥挤');
    expect(prompt).toContain('坏男孩您别跑');
    expect(prompt).toContain('不要虚构榜单数据');
  });

  it('缺少可选字段时也不生成 undefined 文案', () => {
    const sparse = { ...card, opportunity: '', samples: [] };
    const prompt = buildTopicSeedPrompt(sparse);
    expect(prompt).not.toContain('undefined');
    expect(buildTopicSourceCard(sparse).samples).toEqual([]);
  });
});
