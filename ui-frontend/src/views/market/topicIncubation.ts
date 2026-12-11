import type { TopicGapCard } from '@/components/ranking/TopicHotspotRadarPanel';

/** 题材雷达 → 孵化项目：写进 AI 输入框的完整需求（不依赖一次性的 location.state）。 */
export function buildTopicSeedPrompt(card: TopicGapCard): string {
  const samples = Array.isArray(card.samples) && card.samples.length > 0
    ? `\n可参考的上榜作品：${card.samples.slice(0, 5).join('、')}`
    : '';
  return [
    `我从题材潜力雷达选中了「${card.topic}」（${card.stage}，潜力差额 ${card.gapScore}）。`,
    card.opportunity ? `切入建议：${card.opportunity}` : '',
    samples,
    '请基于这些真实榜单信息，先和我确认差异化卖点、主角设定与核心冲突，再逐步完善书名、简介和第一章开篇方案。不要虚构榜单数据。',
  ].filter(Boolean).join('\n');
}

export function buildTopicProjectPatch(card: TopicGapCard) {
  const title = `潜力题材·${card.topic}`.slice(0, 40);
  const intro = card.opportunity || `围绕「${card.topic}」构思差异化新书。`;
  return {
    project_name: title,
    blueprint: {
      title,
      intro,
      one_liner: intro,
      key_tags: [card.topic],
    },
  };
}

export function buildTopicSourceCard(card: TopicGapCard) {
  return {
    id: `topic_gap_${Date.now()}`,
    title: `潜力题材：${card.topic}`,
    summary: card.opportunity || '',
    tags: [card.topic, card.stage],
    type: 'inspiration',
    gap_score: card.gapScore,
    samples: Array.isArray(card.samples) ? card.samples.slice(0, 10) : [],
  };
}
