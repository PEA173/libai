// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import {
  genresOfChannel,
  tagsOfChannel,
  SHORT_CORE_GENRES,
  SHORT_KEY_TAGS,
} from '@/constants/creationLexicon';
import { stageMetaForProject } from '@/constants/incubationStages';
import { checkIncubationCompleteness } from '@/utils/incubationCheck';
import { adoptAiResult } from '@/utils/incubationAdopt';
import { createEmptyBlueprint, type IncubationProject } from '@/types/incubation';

function makeShortProject(overrides?: Partial<IncubationProject>): IncubationProject {
  return {
    project_id: 'short_test_1',
    project_name: '短篇测试',
    status: 'in_progress',
    incubation_step: 5,
    current_step: 'workspace',
    source_selection_status: 'confirmed',
    selected_sources: [],
    source_processing_status: {},
    current_stage: 'complete',
    ai_versions: {},
    user_versions: {},
    last_saved_at: null,
    linked_novel_id: null,
    archived: false,
    created_at: '2026-12-08T00:00:00Z',
    updated_at: '2026-12-08T00:00:00Z',
    stage_progress: {
      source: 'completed',
      category: 'completed',
      title: 'completed',
      intro: 'completed',
      world: 'not_started',
      gold_finger: 'not_started',
      characters: 'completed',
      outline: 'completed',
      complete: 'in_progress',
    },
    stage_contents: {
      characters: {
        fields: {
          protagonist: '第一人称清醒女主，冷静取证绝不内耗',
          antagonist: '绿茶邻居妹妹与偏心父母',
          growth_path: '重生记忆 + 物业监控与录音底牌',
        },
      },
      outline: {
        fields: {
          starting_point: '婚礼现场爆发冲突',
          core_conflict: '渣男与绿茶联手算计',
          main_goal: '第5节当众反杀',
          development_stages: '1-12节纯数字节拍',
          final_direction: '净身出户彻底清算',
        },
      },
    },
    blueprint: {
      ...createEmptyBlueprint(),
      story_length: 'short',
      word_count_tier: '1w_3w',
      channel: 'female',
      category: '现言虐恋',
      core_genres: ['弹幕剧透文'],
      key_tags: ['第一人称', '极限反转'],
      title: '火灾时，邻居妹妹要坐电梯逃命我没拦她', // 18 字（>15 且 <=25）
      lead: '凌晨三点，整栋楼响起刺耳的火警铃，浓烟顺着门缝往里钻。邻居妹妹提着名牌包冲向电梯，她妈在一旁帮腔说年轻人坐电梯快。上辈子我拼死拦住她们，结果被她们反咬一口说我耽误救火，还泼了我一壶滚烫的开水。再睁眼回到浓烟弥漫的楼道，看着她按下电梯按钮，我往后退了一步，微笑着帮她按住了开门键。',
    },
    ai_content: {},
    ...overrides,
  };
}

describe('短篇孵化 5 步闭环重构回归保护', () => {
  it('短篇核心流派与关键标签与长篇彻底隔离（不含系统流/苟道流/金手指）', () => {
    const shortGenres = genresOfChannel('female', 'short').map((g) => g.name);
    const shortTags = tagsOfChannel('female', 'short').map((t) => t.name);
    expect(SHORT_CORE_GENRES.length).toBe(36);
    expect(SHORT_KEY_TAGS.length).toBeGreaterThanOrEqual(60);
    expect(shortGenres).toContain('弹幕剧透文');
    expect(shortGenres).not.toContain('苟道流');
    expect(shortGenres).not.toContain('系统流');
    expect(shortTags).toContain('第一人称');
    expect(shortTags).toContain('发疯文学');
    expect(shortTags).not.toContain('扮猪吃虎');
  });

  it('stageMetaForProject 在短篇模式下返回短篇标题与提示（消除同屏自相矛盾）', () => {
    const proj = makeShortProject();
    expect(stageMetaForProject('title', proj).label).toBe('标题与导语');
    expect(stageMetaForProject('title', proj).hint).toContain('25 字');
    expect(stageMetaForProject('complete', proj).label).toBe('完整短篇成稿');
  });

  it('短篇质检门允许 25 字标题与 100~300 字导语，拦截不足 100 字导语，且不谎报缺少世界观/金手指', () => {
    const proj = makeShortProject();
    const res = checkIncubationCompleteness(proj);
    expect(res.passed).toBe(true);
    expect(res.blocking).toHaveLength(0);
    const moduleNames = res.summary.map((s) => s.module);
    expect(moduleNames).not.toContain('世界观');
    expect(moduleNames).not.toContain('金手指');
    expect(moduleNames).toContain('标题与导语');

    // 不足 100 字导语应被拦截
    const shortLeadProj = makeShortProject({
      blueprint: { ...proj.blueprint, lead: '太短的导语只有十几个字。' },
    });
    const resShort = checkIncubationCompleteness(shortLeadProj);
    expect(resShort.passed).toBe(false);
    expect(resShort.blocking.some((b) => b.message.includes('偏短'))).toBe(true);
  });

  it('adoptAiResult 在短篇模式下保留 25 字标题并同步写入 lead 与 intro（上限 300 字）', () => {
    const proj = makeShortProject();
    const patches: Partial<IncubationProject>[] = [];
    const fakeAutoSave = {
      schedule: (patch: Partial<IncubationProject>) => {
        patches.push(patch);
      },
    } as any;

    const title22 = '婚礼当天未婚夫给伴娘戴钻戒我反手晒出婚前协议';
    adoptAiResult({ project: proj, stage: 'title', content: title22, source: 'adopt_ai', autoSave: fakeAutoSave });
    expect(patches[0].blueprint?.title).toBe(title22);

    const longText = '我'.repeat(350);
    adoptAiResult({ project: proj, stage: 'intro', content: longText, source: 'adopt_ai', autoSave: fakeAutoSave });
    expect(patches[1].blueprint?.lead?.length).toBe(300);
    expect(patches[1].blueprint?.intro?.length).toBe(300);
  });
});
