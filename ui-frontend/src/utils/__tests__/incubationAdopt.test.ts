// ui-frontend/src/utils/__tests__/incubationAdopt.test.ts
/**
 * 用户确认 AI 结果（Phase 1/2 共用）——纯函数单元测试
 *
 * 核心规则：AI 不覆盖用户内容。AI 结果只在显式「采纳」时写入：
 * title/intro → blueprint + 阶段草稿；fields 型 → stage_contents[stage].fields 合并；
 * 同时记录 ai_content.accepted + user_versions 快照（用户内容永久可追溯）。
 */
import { describe, it, expect, vi } from 'vitest';
import { adoptAiResult, versionCount } from '@/utils/incubationAdopt';
import { createEmptyBlueprint, type IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

function baseProject(): IncubationProject {
  return {
    project_id: 'ip_adopt',
    project_name: '黑暗西游',
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration'],
    source_processing_status: {},
    stage_progress: {},
    current_stage: 'title',
    stage_contents: {},
    blueprint: { ...createEmptyBlueprint(), channel: 'male' },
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

function autoSaveMock(): ReturnType<typeof useAutoSaveIncubation> {
  return { schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() } as unknown as ReturnType<typeof useAutoSaveIncubation>;
}

describe('adoptAiResult 采纳 AI 结果', () => {
  it('title 采纳：写入 blueprint.title（去书名号 + 15 字截断）+ 草稿 + accepted + 用户版本快照', () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    adoptAiResult({
      project,
      stage: 'title',
      content: '《大圣归来之黑暗纪元》',
      source: 'adopt_ai',
      autoSave,
    });

    expect(autoSave.schedule).toHaveBeenCalledTimes(1);
    const [patch, opts] = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(opts).toEqual({ flush: true });
    expect(patch.blueprint.title).toBe('大圣归来之黑暗纪元');
    expect(patch.stage_contents.title.draft).toBe('大圣归来之黑暗纪元');
    expect(patch.ai_content.title.accepted).toBe('《大圣归来之黑暗纪元》');
    const versions = patch.user_versions.title;
    expect(versions.length).toBe(1);
    expect(versions[0].source).toBe('adopt_ai');
    expect(versions[0].content).toBe('《大圣归来之黑暗纪元》');
    expect(versions[0].id).toMatch(/^uv_/);
  });

  it('title 采纳超过 15 字自动截断（书名 15 字硬限制）', () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    adoptAiResult({
      project,
      stage: 'title',
      content: '这是一个超过十五个字的超长书名测试用例',
      source: 'adopt_ai',
      autoSave,
    });
    const patch = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(patch.blueprint.title.length).toBeLessThanOrEqual(15);
  });

  it('intro 采纳：写入 blueprint.intro + 草稿，超过 500 字截断', () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    const longIntro = '大'.repeat(600);
    adoptAiResult({
      project,
      stage: 'intro',
      content: longIntro,
      source: 'adopt_ai',
      autoSave,
    });
    const patch = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(patch.blueprint.intro.length).toBe(500);
    expect(patch.stage_contents.intro.draft.length).toBe(500);
    expect(patch.ai_content.intro.accepted).toBe(longIntro);
  });

  it('fields 型阶段（world）：合并进 stage_contents.world.fields，不覆盖已有字段', () => {
    const project = baseProject();
    project.stage_contents = {
      world: { fields: { cognition: '已有认知' } },
    };
    const autoSave = autoSaveMock();
    adoptAiResult({
      project,
      stage: 'world',
      content: '认知：新认知\n铁则：天道守恒',
      fields: { cognition: '新认知', iron_rules: '天道守恒' },
      source: 'adopt_draw',
      autoSave,
    });
    const patch = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls[0][0];
    // 合并：已有字段被 AI 结果覆盖（显式采纳），新增字段加入
    expect(patch.stage_contents.world.fields.cognition).toBe('新认知');
    expect(patch.stage_contents.world.fields.iron_rules).toBe('天道守恒');
    expect(patch.ai_content.world.accepted).toBe('认知：新认知\n铁则：天道守恒');
    expect(patch.user_versions.world[0].source).toBe('adopt_draw');
  });

  it('多次采纳追加版本快照，不覆盖历史（可追溯）', () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    adoptAiResult({ project, stage: 'intro', content: '第一版简介', source: 'adopt_ai', autoSave });
    const patch1 = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls[0][0];
    // 模拟已落库：项目带上第一版快照后再次采纳
    const project2: IncubationProject = {
      ...project,
      ai_content: patch1.ai_content,
      user_versions: patch1.user_versions,
      blueprint: { ...project.blueprint, intro: '第一版简介' },
    };
    adoptAiResult({ project: project2, stage: 'intro', content: '第二版简介', source: 'adopt_ai', autoSave });
    const patch2 = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls[1][0];
    expect(patch2.user_versions.intro.length).toBe(2);
    expect(patch2.user_versions.intro[0].content).toBe('第一版简介');
    expect(patch2.user_versions.intro[1].content).toBe('第二版简介');
  });
});

describe('versionCount AI 版本历史', () => {
  it('无版本返回 0；有版本返回数量', () => {
    const project = baseProject();
    expect(versionCount(project, 'title')).toBe(0);
    project.ai_versions = { title: [{ id: 'av_1', action: 'auto_incubate', content: 'x', created_at: '' }] };
    expect(versionCount(project, 'title')).toBe(1);
  });
});

describe('批1C 全自动采纳刷新后不假成功', () => {
  it('fields 缺失时从格式化文本解析并真写入，written 非空', () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    const { written } = adoptAiResult({
      project, stage: 'world',
      content: 'cognition：天道守恒\niron_rules：违者天罚',
      source: 'adopt_ai', autoSave,
    });
    expect(written).toEqual(['cognition', 'iron_rules']);
    const patch = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(patch.stage_contents.world.fields.cognition).toBe('天道守恒');
    // 最小 patch：一键采纳不整包覆盖其他阶段
    expect(Object.keys(patch.stage_contents)).toEqual(['world']);
    expect(Object.keys(patch.ai_content)).toEqual(['world']);
  });

  it('解析不出字段时 written 为空且原文落 draft，不冒充已写入', () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    const { written } = adoptAiResult({
      project, stage: 'characters',
      content: '主角是个退婚少年，性格倔强。',
      source: 'adopt_ai', autoSave,
    });
    expect(written).toEqual([]);
    const patch = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls[0][0];
    expect(patch.stage_contents.characters.draft).toContain('退婚少年');
  });
});
