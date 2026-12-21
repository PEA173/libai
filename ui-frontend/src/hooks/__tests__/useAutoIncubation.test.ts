// @vitest-environment jsdom
/**
 * AI 全自动孵化流水线（Phase 1）——状态机单元测试
 *
 * 已确认顺序（v2，2026-09-17 用户确认）验证点：
 * - 顺序：分类与标签 → 书名 → 简介 → 世界观 → 金手指 → 核心人设 → 主线大纲；
 * - 每步自动保存：ai_versions 版本历史 + ai_content.generated（不覆盖用户 fields/draft）；
 * - 暂停 / 继续 / 单步重新生成；失败步骤可重跑；已有结果的步骤启动时跳过。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { useAutoIncubation, AUTO_STEP_ORDER } from '@/hooks/useAutoIncubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { generateStage } from '@/api/incubate';
import { createEmptyBlueprint, type IncubationProject } from '@/types/incubation';

/* ---------- IndexedDB 内存 mock（useCardPoolStore 的生成记录留痕依赖 put） ---------- */
const mem = new Map<string, Record<string, unknown>[]>();
vi.mock('@/utils/idb', () => ({
  STORES: {
    CARD_POOL: 'card_pool',
    GENERATION_RECORDS: 'generation_records',
    QUALITY_RECORDS: 'quality_records',
    FEEDBACK_RECORDS: 'feedback_records',
    INCUBATION_PROJECTS: 'incubation_projects',
    NOVELS: 'novels',
    CHAPTERS: 'chapters',
    SETTINGS: 'settings',
  },
  getAll: async (s: string) => [...(mem.get(s) ?? [])],
  put: async (s: string, d: Record<string, unknown>) => {
    const arr = mem.get(s) ?? [];
    arr.push(d);
    mem.set(s, arr);
    return d;
  },
  putBatch: async (_s: string, d: Record<string, unknown>[]) => d,
  remove: async () => {},
  get: async () => undefined,
  add: async (_s: string, d: Record<string, unknown>) => d,
  getByIndex: async () => [],
  clear: async () => {},
  openDB: async () => ({}) as IDBDatabase,
  isIndexedDBAvailable: () => true,
  getModifiedChapters: async () => [],
  markOfflineModified: async () => {},
  deleteDB: async () => {},
  closeDB: () => {},
}));

vi.mock('@/api/incubate', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/incubate')>();
  return { ...actual, generateStage: vi.fn() };
});

function baseProject(): IncubationProject {
  return {
    project_id: 'ip_pipeline',
    project_name: '黑暗西游',
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration'],
    source_processing_status: { inspiration: 'completed' },
    stage_progress: { source: 'completed' },
    current_stage: 'category',
    stage_contents: { source: { draft: '黑暗修仙，暗黑风' } },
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

beforeEach(() => {
  mem.clear();
  vi.mocked(generateStage).mockReset();
  vi.mocked(generateStage).mockImplementation(async (stage) => ({
    stage,
    text: `${stage} 生成内容`,
    fields: { core_genres: '末世', key_tags: '智斗', category: '科幻末世', cognition: 'x'.repeat(30) },
    quality: { passed: true, issues: [], degraded: false },
  }));
});

describe('useAutoIncubation 流水线状态机', () => {
  it('步骤顺序 = 分类→书名→简介→世界观→金手指→人设→大纲（v2）', () => {
    expect(AUTO_STEP_ORDER).toEqual(['category', 'title', 'intro', 'world', 'gold_finger', 'characters', 'outline']);
  });

  it('start → 一次跑完 7 步 → done；每步质检后自动写入阶段（无手动采纳）', async () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    const { result } = renderHook(() => useAutoIncubation({ project, autoSave }));

    result.current.start();
    await waitFor(() => expect(result.current.state.status).toBe('done'), { timeout: 3000 });

    // 7 步顺序调用
    const calls = vi.mocked(generateStage).mock.calls.map(([stage]) => stage);
    expect(calls).toEqual(['category', 'title', 'intro', 'world', 'gold_finger', 'characters', 'outline']);

    // 每步自动保存：schedule 调用携带 ai_versions（generated 与用户内容分离）
    const scheduleCalls = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls.map((c) => c[0]);
    // 每步两次落盘：AI 版本 + 自动写入阶段
    expect(scheduleCalls.length).toBe(14);
    for (const [i, stage] of AUTO_STEP_ORDER.entries()) {
      const patch = scheduleCalls[i * 2];
      expect(patch.ai_versions[stage]).toHaveLength(1);
      expect(patch.ai_content[stage].generated).toBe(`${stage} 生成内容`);
      expect(result.current.state.stepInfo[stage]?.outcome).toBe('done');
    }
    // 结果缓存供「采纳」使用
    expect(result.current.state.results.category?.text).toBe('category 生成内容');
    expect(result.current.state.currentIndex).toBe(-1);
  });

  it('start 跳过已有正式内容的步骤（不重复生成）', async () => {
    const project = baseProject();
    project.ai_content = { category: { accepted: '已有定位' } } as never;
    const autoSave = autoSaveMock();
    const { result } = renderHook(() => useAutoIncubation({ project, autoSave }));

    result.current.start();
    await waitFor(() => expect(result.current.state.status).toBe('done'), { timeout: 3000 });

    const stages = vi.mocked(generateStage).mock.calls.map(([stage]) => stage);
    expect(stages).toEqual(['title', 'intro', 'world', 'gold_finger', 'characters', 'outline']);
  });

  it('步骤失败（AI 服务不可用）→ paused + 错误提示，可单步重试', async () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    vi.mocked(generateStage).mockImplementation(async (stage) =>
      stage === 'gold_finger' ? null : { stage, text: 'ok', fields: { cognition: 'x'.repeat(30) }, quality: { passed: true, issues: [], degraded: false } }
    );
    const { result } = renderHook(() => useAutoIncubation({ project, autoSave }));

    result.current.start();
    await waitFor(() => expect(result.current.state.status).toBe('paused'), { timeout: 3000 });
    expect(result.current.state.error).toContain('gold_finger');
    expect(result.current.state.currentIndex).toBe(4);

    // 恢复服务后单步重新生成 → 该步成功（结果更新、错误清除、回到暂停态可继续）
    vi.mocked(generateStage).mockImplementation(async (stage) => ({ stage, text: 'ok', fields: { mechanism: 'x'.repeat(30) }, quality: { passed: true, issues: [], degraded: false } }));
    result.current.regenerate('gold_finger');
    await waitFor(() => expect(result.current.state.results.gold_finger?.text).toBe('ok'), { timeout: 3000 });
    expect(result.current.state.status).toBe('paused');
    expect(result.current.state.error).toBeNull();
    // 版本历史追加了新版本
    const scheduleCalls = (autoSave.schedule as ReturnType<typeof vi.fn>).mock.calls.map((c) => c[0]);
    expect(scheduleCalls.some((c) => c.ai_versions?.gold_finger?.length === 1)).toBe(true);
  });

  it('暂停：丢弃当前步骤结果，继续时从断点重跑', async () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    let release: (v: never | null) => void = () => {};
    vi.mocked(generateStage).mockImplementation(
      () =>
        new Promise((resolve) => {
          release = resolve;
        })
    );
    const { result } = renderHook(() => useAutoIncubation({ project, autoSave }));

    result.current.start();
    await waitFor(() => expect(result.current.state.status).toBe('running'), { timeout: 3000 });

    result.current.pause();
    await waitFor(() => expect(result.current.state.status).toBe('paused'), { timeout: 3000 });
    release(null);
    await new Promise((r) => setTimeout(r, 20));
    // 暂停后丢弃的结果未写入版本历史
    expect(autoSave.schedule).not.toHaveBeenCalled();
    // 断点重跑：从暂停的步骤（category）开始
    vi.mocked(generateStage).mockImplementation(async (stage) => ({ stage, text: 'ok', fields: { cognition: 'x'.repeat(30) }, quality: { passed: true, issues: [], degraded: false } }));
    result.current.resume();
    await waitFor(() => expect(result.current.state.status).toBe('done'), { timeout: 3000 });
    const stages = vi.mocked(generateStage).mock.calls.map(([stage]) => stage);
    expect(stages[0]).toBe('category');
  });

  it('质检不合格自动重生成，耗尽明示降级仍写入', async () => {
    const project = baseProject();
    const autoSave = autoSaveMock();
    let n = 0;
    vi.mocked(generateStage).mockImplementation(async (stage) => {
      if (stage === 'world') {
        n += 1;
        return { stage, text: '薄', fields: {} as Record<string, string>, quality: { passed: false, issues: ['必填格缺失'], degraded: true } };
      }
      return { stage, text: 'ok', fields: { cognition: 'x'.repeat(30) }, quality: { passed: true, issues: [], degraded: false } };
    });
    const { result } = renderHook(() => useAutoIncubation({ project, autoSave }));
    result.current.start();
    await waitFor(() => expect(result.current.state.status).toBe('done'), { timeout: 3000 });
    expect(n).toBe(3);
    expect(result.current.state.stepInfo.world?.outcome).toBe('degraded');
    expect(result.current.state.stepInfo.world?.issues.join()).toContain('必填格');
  });
});
