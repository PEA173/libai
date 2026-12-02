// ui-frontend/src/utils/__tests__/incubationCheck.test.ts
import { describe, it, expect } from 'vitest';
import { checkIncubationCompleteness } from '@/utils/incubationCheck';
import { createEmptyBlueprint, type IncubationProject } from '@/types/incubation';

function baseProject(): IncubationProject {
  return {
    project_id: 'ip_test',
    project_name: '黑暗西游',
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration'],
    source_processing_status: {},
    stage_progress: {},
    current_stage: 'complete',
    stage_contents: {
      world: {
        fields: {
          cognition: '黑暗神话宇宙',
          core_variable: '香火与业力可交易',
          iron_rules: '天道守恒\n生死有定\n因果必偿',
          three_layers: '核心层：天道运行',
        },
      },
      gold_finger: {
        fields: {
          external_form: '业火金瞳',
          mechanism: '焚烧业力换取力量',
          inner_core: '信息差',
          protagonist_fit: '与主角复仇欲绑定',
        },
      },
      characters: {
        fields: {
          protagonist: '大圣：身份/起点/核心性格/核心目标',
          growth_path: '从暴戾走向守序',
        },
      },
      outline: {
        fields: {
          starting_point: '大圣归来',
          core_conflict: '天道与自由',
          main_goal: '推翻天庭',
          development_stages: '开局→崛起→决战',
          final_direction: '重建新秩序',
        },
      },
    },
    blueprint: {
      ...createEmptyBlueprint(),
      channel: 'male',
      category: '黑暗修仙',
      title: '黑暗西游',
      intro: '大圣归来，却见世界堕入黑暗。',
    },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    last_saved_at: null,
    linked_novel_id: null,
    archived: false,
    created_at: '',
    updated_at: '',
  };
}

describe('checkIncubationCompleteness 孵化完成质量门（完成判定规则 v1.0）', () => {
  it('七大模块齐备 → 通过且无阻断', () => {
    const report = checkIncubationCompleteness(baseProject());
    expect(report.passed).toBe(true);
    expect(report.blocking).toHaveLength(0);
    expect(report.summary.every((m) => m.ok)).toBe(true);
  });

  it('核心流派/关键标签为空不阻断（合法留白）', () => {
    const p = baseProject();
    p.blueprint.core_genres = [];
    p.blueprint.key_tags = [];
    expect(checkIncubationCompleteness(p).passed).toBe(true);
  });

  it('未选频道 → 阻断并定位到分类与标签', () => {
    const p = baseProject();
    p.blueprint.channel = '';
    const report = checkIncubationCompleteness(p);
    expect(report.passed).toBe(false);
    expect(report.blocking.some((b) => b.stage === 'category')).toBe(true);
  });

  it('书名缺失 → 阻断', () => {
    const p = baseProject();
    p.blueprint.title = '';
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'title')).toBe(true);
  });

  it('简介缺失 → 阻断（合并模块定位到书名与简介阶段）', () => {
    const p = baseProject();
    p.blueprint.intro = '';
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'title')).toBe(true);
    expect(report.blocking.every((b) => b.module !== '作品简介')).toBe(true);
  });

  it('世界观铁则以「暂无」绕过 → 阻断', () => {
    const p = baseProject();
    p.stage_contents.world!.fields!.iron_rules = '暂无';
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'world')).toBe(true);
  });

  it('铁则不足 3 条 → 建议不阻断', () => {
    const p = baseProject();
    p.stage_contents.world!.fields!.iron_rules = '天道守恒';
    const report = checkIncubationCompleteness(p);
    expect(report.passed).toBe(true);
    expect(report.suggestions.some((s) => /铁则仅 1 条/.test(s.message))).toBe(true);
  });

  it('金手指全空 → 阻断（无传统金手指也须说明优势来源）', () => {
    const p = baseProject();
    delete p.stage_contents.gold_finger!.fields!.external_form;
    delete p.stage_contents.gold_finger!.fields!.mechanism;
    delete p.stage_contents.gold_finger!.fields!.inner_core;
    delete p.stage_contents.gold_finger!.fields!.protagonist_fit;
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'gold_finger')).toBe(true);
  });

  it('核心人设缺成长路线 → 阻断', () => {
    const p = baseProject();
    delete p.stage_contents.characters!.fields!.growth_path;
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'characters')).toBe(true);
  });

  it('大纲缺结局方向 → 阻断', () => {
    const p = baseProject();
    delete p.stage_contents.outline!.fields!.final_direction;
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'outline')).toBe(true);
  });
});
