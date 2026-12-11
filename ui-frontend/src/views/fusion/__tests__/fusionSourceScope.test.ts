import { describe, expect, it } from 'vitest';
import type { BackendSkill } from '@/api/skill';
import {
  FUSION_DEFAULT_CHAPTERS,
  FUSION_MAX_CHAPTERS,
  buildFusionChapterAttachments,
  fusionNovelId,
  isFusionCreationSkill,
  normalizeChapterRange,
} from '../fusionSourceScope';

function skill(id: string, patch: Partial<BackendSkill> = {}): BackendSkill {
  return {
    id,
    name: id,
    description: '',
    when_to_use: '',
    type: 'builtin',
    source: 'builtin',
    active: true,
    tier: 'product',
    category: '拆书与熔书',
    ...patch,
  };
}

describe('百书熔炉技能过滤', () => {
  it('只保留熔书/人物世界观/剧情改编，过滤封面、市场、系统与停用技能', () => {
    expect(isFusionCreationSkill(skill('melt_fuse_cards'))).toBe(true);
    expect(isFusionCreationSkill(skill('character_advisor', { category: '角色与方法论' }))).toBe(true);
    expect(isFusionCreationSkill(skill('plot_analyst', { category: '剧情与改编' }))).toBe(true);
    expect(isFusionCreationSkill(skill('cover_prompt_designer', { category: '封面创作' }))).toBe(false);
    expect(isFusionCreationSkill(skill('ranking_analysis_prompt', { category: '扫榜与市场' }))).toBe(false);
    expect(isFusionCreationSkill(skill('agent_system', { category: '系统规则', tier: 'system' }))).toBe(false);
    expect(isFusionCreationSkill(skill('melt_disabled', { archived: true }))).toBe(false);
  });

  it('作者自定义技能不被内置分类误杀', () => {
    expect(isFusionCreationSkill(skill('my_workflow', {
      origin: 'mine', type: 'curator', category: '扩展与自定义',
    }))).toBe(true);
  });
});

describe('章节范围与身份', () => {
  it('默认前 5 章，范围不能超过 50 章', () => {
    expect(normalizeChapterRange(1, FUSION_DEFAULT_CHAPTERS, 200)).toMatchObject({ start: 1, end: 5, count: 5, invalid: false });
    expect(normalizeChapterRange(1, FUSION_MAX_CHAPTERS + 1, 200).invalid).toBe(true);
    expect(normalizeChapterRange(80, 120, 100)).toMatchObject({ start: 80, end: 100, count: 21 });
  });

  it('只剥 fanqie_，起点/晋江/盐言前缀必须保留', () => {
    expect(fusionNovelId('fanqie_123', 'fanqie')).toBe('123');
    expect(fusionNovelId('qidian_123', 'qidian')).toBe('qidian_123');
    expect(fusionNovelId('jjwxc_456', 'jjwxc')).toBe('jjwxc_456');
    expect(fusionNovelId('yanyan_1_2', 'zhihu_yanyan')).toBe('yanyan_1_2');
  });

  it('缺章/超预算会标记 overBudget，不静默声称完整', () => {
    const ok = buildFusionChapterAttachments([{
      bookId: '1', title: '书 A', start: 1, end: 2, text: '正文'.repeat(100), missing: [], truncated: [],
    }]);
    expect(ok.overBudget).toBe(false);
    expect(ok.blocks[0].content).toContain('第 1-2 章');

    const missing = buildFusionChapterAttachments([{
      bookId: '2', title: '书 B', start: 1, end: 3, text: '少量正文', missing: [3], truncated: [],
    }]);
    expect(missing.overBudget).toBe(true);

    const tooLarge = buildFusionChapterAttachments([{
      bookId: '3', title: '书 C', start: 1, end: 50, text: '字'.repeat(1000), missing: [], truncated: [],
    }], 100);
    expect(tooLarge.overBudget).toBe(true);
    expect(tooLarge.blocks).toHaveLength(0);
  });
});
