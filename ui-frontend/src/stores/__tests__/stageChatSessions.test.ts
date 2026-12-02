// @vitest-environment jsdom
/**
 * 阶段 AI 的多会话层（ai_content[stage].chat_sessions）。
 *
 * 钉住四件容易回退的事：
 * 1. 旧数据只有一条线性 chat_history —— 读出来必须变成一条会话，而且**读不能写库**
 *    （整项目 PUT + last-write-wins，加载时回写会盖掉别处刚存的内容）；
 * 2. chat_history 是活动会话的镜像 —— 切换会话后它必须跟着换，
 *    否则直接读 chat_history 的老一方（阶段生成注入/旧构建副本）会看到串台的历史；
 * 3. 到上限不许静默淘汰最早一条 —— 返回 null 让调用方给黄牌；
 * 4. chat_active 指到一个不存在的会话（旧副本覆盖过）时不许让面板空白。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { IncubationProject, StageChatSession } from '@/types/incubation';
import {
  MAX_STAGE_CHAT_SESSIONS,
} from '@/types/incubation';

function minimalProject(aiContent: Record<string, unknown> = {}): IncubationProject {
  return {
    project_id: 'ip_sessions',
    project_name: '测试项目',
    blueprint: {},
    stage_contents: {} as any,
    ai_content: aiContent as any,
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
import {
  useIncubationStore,
  readStageChatSessions,
  LEGACY_CHAT_SESSION_ID,
} from '@/stores/useIncubationStore';

/** 取最近一次落库的项目对象 */
function lastSaved(): IncubationProject {
  const calls = (put as any).mock.calls.filter((c: any[]) => c[0] === 'incubation_projects');
  return calls[calls.length - 1][1] as IncubationProject;
}

function seed(aiContent: Record<string, unknown> = {}) {
  const p = minimalProject(aiContent);
  useIncubationStore.setState((s: any) => ({
    projects: [p, ...s.projects.filter((x: any) => x.project_id !== p.project_id)],
  }));
  return p;
}

beforeEach(() => {
  vi.clearAllMocks();
  useIncubationStore.setState({ projects: [] } as any);
});

describe('readStageChatSessions（纯读迁移）', () => {
  it('旧 chat_history 读成一条会话，并且不写库', () => {
    const got = readStageChatSessions({
      chat_history: [
        { role: 'user', content: '帮我想个书名', ts: '2026-09-30T01:00:00.000Z' },
        { role: 'assistant', content: '《黑暗西游》', ts: '2026-09-30T01:00:05.000Z' },
      ],
    } as any);
    expect(got.sessions).toHaveLength(1);
    expect(got.activeId).toBe(LEGACY_CHAT_SESSION_ID);
    expect(got.sessions[0].title).toBe('帮我想个书名');
    expect(put).not.toHaveBeenCalled();
  });

  it('chat_active 指向不存在的会话时退到最近更新那条，而不是 null', () => {
    const sessions: StageChatSession[] = [
      { id: 'a', title: 'A', messages: [], created_at: '', updated_at: '2026-09-01T00:00:00.000Z' },
      { id: 'b', title: 'B', messages: [], created_at: '', updated_at: '2026-09-09T00:00:00.000Z' },
    ];
    const got = readStageChatSessions({ chat_sessions: sessions, chat_active: 'missing' } as any);
    expect(got.activeId).toBe('b');
  });

  it('什么也没有时是空态（不是伪造一条会话）', () => {
    expect(readStageChatSessions(undefined)).toEqual({ sessions: [], activeId: null });
  });
});

describe('会话写入路径', () => {
  it('首条消息建立会话，chat_history 与活动会话同步', async () => {
    seed({ title: {} });
    await useIncubationStore.getState().appendStageChat('ip_sessions', 'title', [
      { role: 'user', content: '换个角度' },
    ]);
    const stage = (lastSaved().ai_content as any).title;
    expect(stage.chat_sessions).toHaveLength(1);
    expect(stage.chat_sessions[0].title).toBe('换个角度');
    expect(stage.chat_history).toEqual(stage.chat_sessions[0].messages);
  });

  it('新建会话后镜像清空，旧会话的消息一条不少', async () => {
    seed({ title: { chat_history: [{ role: 'user', content: '旧问题' }] } });
    const id = await useIncubationStore.getState().newStageChat('ip_sessions', 'title');
    expect(id).toBeTruthy();
    const stage = (lastSaved().ai_content as any).title;
    expect(stage.chat_sessions).toHaveLength(2);
    expect(stage.chat_sessions.find((s: StageChatSession) => s.title === '旧问题')).toBeTruthy();
    expect(stage.chat_active).toBe(id);
    expect(stage.chat_history).toEqual([]);
  });

  it('到上限时 newStageChat 返回 null 且完全不落库（不静默淘汰最早一条）', async () => {
    const many: StageChatSession[] = Array.from({ length: MAX_STAGE_CHAT_SESSIONS }, (_, i) => ({
      id: `s${i}`,
      title: `会话 ${i}`,
      messages: [{ role: 'user' as const, content: `q${i}` }],
      created_at: '2026-09-01T00:00:00.000Z',
      updated_at: `2026-09-${String(i + 10).padStart(2, '0')}T00:00:00.000Z`,
    }));
    seed({ title: { chat_sessions: many, chat_active: 's0' } });
    const id = await useIncubationStore.getState().newStageChat('ip_sessions', 'title');
    expect(id).toBeNull();
    expect(put).not.toHaveBeenCalled();
  });

  it('切换会话：镜像跟着换成目标会话的消息', async () => {
    const a: StageChatSession = { id: 'a', title: 'A', messages: [{ role: 'user', content: '甲' }], created_at: '', updated_at: '2026-09-02T00:00:00.000Z' };
    const b: StageChatSession = { id: 'b', title: 'B', messages: [{ role: 'user', content: '乙' }], created_at: '', updated_at: '2026-09-03T00:00:00.000Z' };
    seed({ title: { chat_sessions: [a, b], chat_active: 'a' } });
    await useIncubationStore.getState().switchStageChat('ip_sessions', 'title', 'b');
    const stage = (lastSaved().ai_content as any).title;
    expect(stage.chat_active).toBe('b');
    expect(stage.chat_history).toEqual(b.messages);
  });

  it('删除当前会话后退到最近更新的那条；全删完镜像为空', async () => {
    const a: StageChatSession = { id: 'a', title: 'A', messages: [{ role: 'user', content: '甲' }], created_at: '', updated_at: '2026-09-02T00:00:00.000Z' };
    const b: StageChatSession = { id: 'b', title: 'B', messages: [{ role: 'user', content: '乙' }], created_at: '', updated_at: '2026-09-03T00:00:00.000Z' };
    seed({ title: { chat_sessions: [a, b], chat_active: 'a' } });
    await useIncubationStore.getState().deleteStageChat('ip_sessions', 'title', 'a');
    let stage = (lastSaved().ai_content as any).title;
    expect(stage.chat_active).toBe('b');
    expect(stage.chat_history).toEqual(b.messages);

    await useIncubationStore.getState().deleteStageChat('ip_sessions', 'title', 'b');
    stage = (lastSaved().ai_content as any).title;
    expect(stage.chat_sessions).toEqual([]);
    expect(stage.chat_active).toBeNull();
    expect(stage.chat_history).toEqual([]);
  });

  it('空标题不改名（避免列表里出现一条没有名字的会话）', async () => {
    const a: StageChatSession = { id: 'a', title: 'A', messages: [], created_at: '', updated_at: '' };
    seed({ title: { chat_sessions: [a], chat_active: 'a' } });
    await useIncubationStore.getState().renameStageChat('ip_sessions', 'title', 'a', '   ');
    expect(put).not.toHaveBeenCalled();
    await useIncubationStore.getState().renameStageChat('ip_sessions', 'title', 'a', '  新名字  ');
    expect((lastSaved().ai_content as any).title.chat_sessions[0].title).toBe('新名字');
  });
});
