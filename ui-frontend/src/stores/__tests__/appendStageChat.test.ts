// @vitest-environment jsdom
/**
 * appendStageChat 必须原子读最新 state 追加（同 appendSourceCards 的防覆盖纪律）：
 * - 从 store 最新 ai_content 拼 chat_history，而不是调用方快照；
 * - cap 40：超限裁掉最旧的；
 * - 项目不存在时静默 no-op（与其它 action 一致）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { IncubationProject } from '@/types/incubation';

function minimalProject(): IncubationProject {
  return {
    project_id: 'ip_chat',
    project_name: '测试项目',
    blueprint: {},
    stage_contents: {} as any,
    ai_content: {} as any,
    ai_versions: {} as any,
    user_versions: {} as any,
    stage_progress: {} as any,
    source_processing_status: {} as any,
    selected_sources: [],
    created_at: '2026-09-30T00:00:00.000Z',
    updated_at: '2026-09-30T00:00:00.000Z',
  } as unknown as IncubationProject;
}

vi.mock('@/utils/idb', () => ({
  STORES: { INCUBATION_PROJECTS: 'incubation_projects' },
  getAll: vi.fn(async () => []),
  put: vi.fn(async () => {}),
  remove: vi.fn(async () => {}),
  clear: vi.fn(async () => {}),
  putBatch: vi.fn(async () => {}),
}));

vi.mock('@/api/incubationSync', () => ({
  incubationSyncApi: {
    getVersion: vi.fn(async () => ({ version: 1 })),
    getProjects: vi.fn(async () => ({ version: 1, projects: [] })),
    putProject: vi.fn(async () => ({ version: 2, ok: true })),
    deleteProject: vi.fn(async () => ({ version: 2, ok: true })),
  },
  isValidProjectJson: (s: string) => {
    try {
      const o = JSON.parse(s);
      return !!(o && typeof o === 'object' && typeof o.project_id === 'string' && o.project_id);
    } catch {
      return false;
    }
  },
}));

import { put } from '@/utils/idb';
import { useIncubationStore, type StageChatMsg } from '@/stores/useIncubationStore';

function seedProject(overrides: Partial<IncubationProject> = {}): IncubationProject {
  const p = { ...minimalProject(), ...overrides };
  useIncubationStore.setState((s: any) => ({ projects: [p, ...s.projects.filter((x: any) => x.project_id !== p.project_id)] }));
  return p;
}

beforeEach(() => {
  vi.clearAllMocks();
  useIncubationStore.setState({ projects: [] } as any);
});

describe('appendStageChat', () => {
  it('在最新 ai_content 基础上追加消息并落库', async () => {
    seedProject({
      ai_content: {
        title: { chat_history: [{ role: 'user', content: '旧消息', kind: 'chat' }] },
      } as any,
    });
    await useIncubationStore.getState().appendStageChat('ip_chat', 'title', [
      { role: 'user', content: '【阶段生成】书名', kind: 'stage_gen' },
      { role: 'assistant', content: '本轮候选：…', kind: 'stage_gen' },
    ]);
    const saved = (put as any).mock.calls.find((c: any[]) => c[0] === 'incubation_projects')[1] as IncubationProject;
    const history = (saved.ai_content as any).title.chat_history;
    expect(history).toHaveLength(3);
    expect(history[0].content).toBe('旧消息');
    expect(history[1].kind).toBe('stage_gen');
    expect(history[2].kind).toBe('stage_gen');
  });

  it('cap 40：超过上限裁掉最旧消息', async () => {
    const old: StageChatMsg[] = Array.from({ length: 40 }, (_, i) => ({
      role: 'user', content: `m${i}`, kind: 'chat',
    }));
    seedProject({ ai_content: { title: { chat_history: old } } as any });
    await useIncubationStore.getState().appendStageChat('ip_chat', 'title', [
      { role: 'assistant', content: '新消息', kind: 'stage_gen' },
    ]);
    const saved = (put as any).mock.calls.find((c: any[]) => c[0] === 'incubation_projects')[1] as IncubationProject;
    const history = (saved.ai_content as any).title.chat_history;
    expect(history).toHaveLength(40);
    expect(history[0].content).toBe('m1');
    expect(history[39].content).toBe('新消息');
  });

  it('项目不在库中时 no-op（不落库）', async () => {
    useIncubationStore.setState({ projects: [] } as any);
    await useIncubationStore.getState().appendStageChat('ip_missing', 'title', [
      { role: 'user', content: 'x' },
    ]);
    expect(put).not.toHaveBeenCalled();
  });
});
