/**
 * 批2C：孵化进度真值——已填（自动判断）与你已确认分开计数，
 * 百分比只代表已填占比，不冒充已就绪/已完成。
 */
import { describe, it, expect } from 'vitest';
import { projectStageFlowSummary } from '@/utils/stageFlow';
import type { IncubationProject } from '@/types/incubation';

function makeProject(over: Record<string, unknown> = {}): IncubationProject {
  return {
    project_id: 'ip_2c',
    project_name: '测试',
    status: 'in_progress',
    current_step: 'workspace',
    current_stage: 'source',
    source_selection_status: 'confirmed',
    selected_sources: [],
    source_processing_status: {},
    stage_progress: {},
    stage_contents: {},
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    blueprint: { title: '', intro: '', genre: '', channel: '', category: '' },
    linked_novel_id: null,
    archived: false,
    created_at: '2026-10-01T00:00:00.000Z',
    updated_at: '2026-10-01T00:00:00.000Z',
    last_saved_at: null,
    ...over,
  } as unknown as IncubationProject;
}

describe('批2C 进度摘要分开已填与已确认', () => {
  it('有内容未确认只算已填，不算已确认', () => {
    const s = projectStageFlowSummary(
      makeProject({
        stage_progress: { source: 'completed' },
        stage_contents: { world: { fields: { cognition: '黑暗神话宇宙' } } },
        blueprint: { title: '黑暗西游', intro: '', genre: '', channel: 'male', category: '东方玄幻' },
      }),
    );
    expect(s.confirmed).toBe(1);
    expect(s.completed).toBeGreaterThanOrEqual(2);
    expect(s.completed).toBeGreaterThan(s.confirmed);
    expect(s.percent).toBe(Math.round((s.completed / s.total) * 100));
  });

  it('空项目已填与已确认都是 0', () => {
    const s = projectStageFlowSummary(makeProject());
    expect(s.confirmed).toBe(0);
    expect(s.completed).toBe(0);
    expect(s.percent).toBe(0);
  });
});
