// 孵化门禁硬阻断 + 字段级合并（2026-12-19 全套）
import { describe, it, expect } from 'vitest';
import { createEmptyBlueprint, type IncubationProject } from '@/types/incubation';
import { checkIncubationCompleteness } from '@/utils/incubationCheck';
import {
  aiGateStateOf,
  gateDecision,
  incubationContentFingerprint,
  mergeIncubationProjects,
  stageBlockingIssues,
} from '@/utils/incubationGate';
import { checkStagePrereqs } from '@/utils/incubationContext';
import { generateCombinations } from '@/utils/thesisEngine';
import { SHORT_CORE_GENRES, SHORT_KEY_TAGS } from '@/constants/creationLexicon';

function shortProject(lead: string): IncubationProject {
  return {
    project_id: 'ip_short',
    project_name: '短篇测试',
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration_ideation'],
    source_processing_status: {},
    stage_progress: {},
    current_stage: 'complete',
    stage_contents: {
      characters: { fields: { protagonist: '我', antagonist: '婆婆', growth_path: '录音' } },
      outline: {
        fields: {
          starting_point: '承接', core_conflict: '矛盾', main_goal: '反转',
          development_stages: '1-8', final_direction: '闭环',
        },
      },
    },
    blueprint: {
      ...createEmptyBlueprint(),
      story_length: 'short',
      category: '现言虐恋',
      genre: '短篇-现言虐恋',
      title: '我死后前夫疯了',
      lead,
      intro: lead,
    },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    last_saved_at: null,
    linked_novel_id: null,
    archived: false,
    created_at: '2026-12-19T00:00:00Z',
    updated_at: '2026-12-19T00:00:00Z',
  };
}

const GOOD_LEAD =
  '我把离婚协议拍在桌上时，婆婆逼我净身出户。' +
  '我没哭，只把录音笔推过去：这三年你们夺走的每一分钱，我都留了证据。' +
  '他伸手来抢，我退后一步报警，门外站着等了很久的律师。' +
  '那一刻我才明白，忍了三年换不来一句公道，证据才能让我夺回属于我的一切。';

describe('短篇导语门禁（分支互斥漏检修复）', () => {
  it('偏短 + 黑名单 + 无第一人称三项全报，不互斥', () => {
    const report = checkIncubationCompleteness(shortProject('系统签到金手指爽文'));
    const msgs = report.blocking.map((b) => b.message).join('；');
    expect(msgs).toContain('偏短');
    expect(msgs).toContain('系统');
    expect(msgs).toContain('签到');
    expect(msgs).toContain('金手指');
    expect(msgs).toContain('第一人称');
    expect(report.passed).toBe(false);
  });

  it('合格导语通过；无冲突信号只建议不阻断且明说无法机械判定', () => {
    expect(checkIncubationCompleteness(shortProject(GOOD_LEAD)).passed).toBe(true);
    const calm =
      '我走在清晨的街道上，我看着路边的花慢慢开。' +
      '我喝了一杯温水，我想起小时候的院子与老槐树。' +
      '我慢慢走回家，我把窗帘拉开让阳光进来，日子平静而缓慢地流淌着。';
    const report = checkIncubationCompleteness(shortProject(calm));
    expect(report.blocking.some((b) => b.message.includes('冲突'))).toBe(false);
    expect(report.suggestions.some((b) => b.message.includes('无法机械判定'))).toBe(true);
  });
});

describe('门禁硬阻断判定', () => {
  it('blocking 时不允许；AI failed 时不允许；stale 不阻断', () => {
    const bad = shortProject('太短');
    expect(gateDecision(bad).allowed).toBe(false);

    const good = shortProject(GOOD_LEAD);
    expect(gateDecision(good).allowed).toBe(true);
    expect(gateDecision(good, 'failed').allowed).toBe(false);
    expect(gateDecision(good, 'failed').reasons.some((r) => r.module === 'AI 质量检查')).toBe(true);

    const withAi = shortProject(GOOD_LEAD);
    withAi.ai_content = {
      quality_gate: {
        state: 'failed',
        fingerprint: incubationContentFingerprint(withAi),
        checked_at: '2026-12-19T01:00:00Z',
      },
    };
    expect(aiGateStateOf(withAi)).toBe('failed');
    expect(gateDecision(withAi).allowed).toBe(false);
    // 改内容 → 指纹变 → 旧结论失效，不再阻断也不冒充
    withAi.blueprint.title = '我改了标题之后';
    expect(aiGateStateOf(withAi)).toBe('stale');
    expect(gateDecision(withAi).allowed).toBe(true);
  });

  it('stageBlockingIssues 按 UI 阶段归组', () => {
    const bad = shortProject('太短');
    expect(stageBlockingIssues(bad, 'source').length).toBeGreaterThan(0);
    expect(stageBlockingIssues(bad, 'characters').length).toBe(0);
  });
});

describe('字段级并发合并', () => {
  it('两边改不同阶段/格子互不覆盖；同格取时间戳新者', () => {
    const a = shortProject(GOOD_LEAD);
    const b = shortProject(GOOD_LEAD);
    a.stage_contents.characters = { fields: { protagonist: 'A改的主角', antagonist: '婆婆', growth_path: '录音' } };
    b.stage_contents.outline = { fields: { starting_point: 'B改的承接', core_conflict: '矛盾', main_goal: '反转', development_stages: '1-8', final_direction: '闭环' } };
    a.blueprint.title = 'A的标题';
    b.blueprint.title = 'B的标题';
    a._field_ts = {
      'stage_contents\x1fcharacters\x1ffields\x1fprotagonist': '2026-12-19T02:00:00Z',
      'blueprint\x1ftitle': '2026-12-19T02:00:00Z',
    };
    b._field_ts = {
      'stage_contents\x1foutline\x1ffields\x1fstarting_point': '2026-12-19T03:00:00Z',
      'blueprint\x1ftitle': '2026-12-19T01:00:00Z',
    };
    const merged = mergeIncubationProjects(a, b);
    expect(merged.stage_contents.characters?.fields?.protagonist).toBe('A改的主角');
    expect(merged.stage_contents.outline?.fields?.starting_point).toBe('B改的承接');
    expect(merged.blueprint.title).toBe('A的标题');
  });
});

describe('短篇 AI 前置不误拦', () => {
  it('标题不要求频道；人设不要求金手指', () => {
    const p = shortProject(GOOD_LEAD);
    p.blueprint.channel = '';
    expect(checkStagePrereqs(p, 'title')).toEqual([]);
    expect(checkStagePrereqs(p, 'characters')).toEqual([]);
  });
});

describe('随机碰撞抽短篇词库', () => {
  it('短篇组合只含短篇池词', () => {
    const combos = generateCombinations(
      {
        mode: 'pure_random', storyLength: 'short', channel: '', category: '现言虐恋',
        lockedGenres: [], lockedTags: [], genreCount: 3, tagCount: 4,
        random: () => 0.42,
      },
      3,
    );
    const genreNames = new Set(SHORT_CORE_GENRES.map((g) => g.name));
    const tagNames = new Set(SHORT_KEY_TAGS.map((t) => t.name));
    for (const c of combos) {
      for (const g of c.genres) expect(genreNames.has(g)).toBe(true);
      for (const t of c.tags) expect(tagNames.has(t)).toBe(true);
    }
  });
});
