// @vitest-environment jsdom
/**
 * 「删除孵化项目」的身份与代价口径（侧栏 ✕ 与卡片/工作区 ⋮ 两个入口共用这一份）。
 *
 * 钉的是截图上那个缺陷：列表里六个项目都叫「新建孵化项目」，而旧确认框只把这个名字
 * 回填进一句「确定删除「新建孵化项目」吗？」——那句话没有指称，删错了才知道。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import type { IncubationProject } from '@/types/incubation';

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
}));

import { useIncubationStore } from '@/stores/useIncubationStore';
import { projectDeleteSpec, projectDisplayName, sameNameCountOf } from '../projectDelete';

function project(over: Partial<IncubationProject> = {}): IncubationProject {
  return {
    project_id: 'ip_aaa111',
    project_name: '新建孵化项目',
    blueprint: { title: '', intro: '' },
    stage_contents: {},
    ai_content: {},
    current_stage: 'outline',
    status: 'in_progress',
    archived: false,
    linked_novel_id: null,
    created_at: '2026-10-01T02:00:00.000Z',
    updated_at: '2026-10-02T03:00:00.000Z',
    ...over,
  } as unknown as IncubationProject;
}

function seed(...list: IncubationProject[]) {
  useIncubationStore.setState({ projects: list } as any);
}

beforeEach(() => seed());

describe('projectDisplayName', () => {
  it('书名优先 → 没书名用项目名 → 都没有说「未命名」，不显示空白', () => {
    expect(projectDisplayName(project({ blueprint: { title: '青玉坠的身世之谜' } as any })))
      .toBe('青玉坠的身世之谜');
    expect(projectDisplayName(project({ blueprint: { title: '   ' } as any }))).toBe('新建孵化项目');
    expect(projectDisplayName(project({ project_name: '', blueprint: { title: '' } as any }))).toBe('未命名');
  });
});

describe('sameNameCountOf', () => {
  it('按显示名数（书名/项目名混着也算同名），含自己', () => {
    seed(
      project({ project_id: 'ip_1' }),
      project({ project_id: 'ip_2' }),
      project({ project_id: 'ip_3', blueprint: { title: '新建孵化项目' } as any }),
      project({ project_id: 'ip_4', project_name: '另一个' }),
    );
    expect(sameNameCountOf(project({ project_id: 'ip_1' }))).toBe(3);
    expect(sameNameCountOf(project({ project_id: 'ip_4', project_name: '另一个' }))).toBe(1);
  });
});

describe('projectDeleteSpec', () => {
  it('同名多于一个时第一行就点名，并给出数量', () => {
    seed(project({ project_id: 'ip_aaa111' }), project({ project_id: 'ip_bbb222' }));
    const spec = projectDeleteSpec(project({ project_id: 'ip_aaa111' }), () => {});
    expect(spec.identity[0]).toContain('有 2 个项目的名字都叫「新建孵化项目」');
  });

  it('只有一个时不许虚报"同名"（虚报一次，用户下次就不信这个框了）', () => {
    seed(project({ project_id: 'ip_aaa111' }));
    const spec = projectDeleteSpec(project({ project_id: 'ip_aaa111' }), () => {});
    expect(spec.identity.join('\n')).not.toContain('同名');
  });

  it('阶段行给"第几步/共几步"，编号给尾号 + 最后保存日期', () => {
    const spec = projectDeleteSpec(project(), () => {});
    const text = spec.identity.join('\n');
    expect(text).toContain('主线大纲');
    expect(text).toContain('第 7/8 步');
    expect(text).toContain('编号 …aaa111');
    expect(text).toContain('最后保存 2026-10-02');
  });

  it('未知阶段 key 不许崩、也不许把英文 key 摆到脸上', () => {
    const spec = projectDeleteSpec(project({ current_stage: 'quantum' as any }), () => {});
    const text = spec.identity.join('\n');
    expect(text).toContain('当前阶段：quantum');
    expect(text).not.toContain('/8 步');
  });

  it('书名与项目名不同时，把侧栏那一行显示的名字也写进身份（否则按侧栏找不到这条）', () => {
    const p = project({ project_name: '新建孵化项目', blueprint: { title: '青玉坠的身世之谜' } as any });
    seed(p);
    const spec = projectDeleteSpec(p, () => {});
    expect(spec.title).toContain('《青玉坠的身世之谜》');
    expect(spec.identity.join('\n')).toContain('侧栏显示名：新建孵化项目');
  });

  it('代价只报真实计数：没有来源卡时不许报出任何非零张数', () => {
    const spec = projectDeleteSpec(project(), () => {});
    expect(spec.consequence.join('')).toContain('0 个已填阶段');
    // 断的是"虚报"而不是"提到这三个字"——全空那句会明确写 0 张来源卡
    expect(spec.consequence.join('')).not.toMatch(/[1-9]\d* 张来源卡/);
  });

  it('全空时直说是空的，别用「将清掉：0 个」让人自己推断', () => {
    expect(projectDeleteSpec(project(), () => {}).consequence[0])
      .toContain('除了项目容器本身没有内容');
  });

  it('不漏报：卡池在 ai_content 顶层、会话按阶段、版本记录另算，三类都要出现在代价里', () => {
    const rich = project({
      stage_contents: { outline: { draft: '第三章' } },
      ai_content: {
        source_cards: [{ type: 'inspiration' }, { type: 'book_analysis' }],
        outline: { chat_sessions: [{ id: 's1' }, { id: 's2' }] },
      },
      ai_versions: { outline: [{ id: 'v1' }, { id: 'v2' }, { id: 'v3' }] },
      user_versions: { title: [{ id: 'u1' }] },
    } as never);
    const text = projectDeleteSpec(rich, () => {}).consequence.join('');
    expect(text).toContain('1 个已填阶段');
    expect(text).toContain('2 张来源卡（灵感 1 · 拆书 1）');
    expect(text).toContain('2 段 AI 对话');
    expect(text).toContain('3 条 AI 生成版本');
    expect(text).toContain('1 条确认版本');
  });

  it('旧项目没有 chat_sessions 时，按 chat_history 折算一段（镜像不许按消息数重复计）', () => {
    const legacy = project({
      ai_content: { outline: { chat_history: [{ role: 'user' }, { role: 'assistant' }] } },
    } as never);
    expect(projectDeleteSpec(legacy, () => {}).consequence.join('')).toContain('1 段 AI 对话');
  });

  it('书名号只配真书名；没起书名时用「」', () => {
    expect(projectDeleteSpec(project(), () => {}).title).toBe('删除孵化项目「新建孵化项目」？');
    const named = project({ blueprint: { title: '青玉坠的身世之谜' } as any });
    expect(projectDeleteSpec(named, () => {}).title).toBe('删除孵化项目《青玉坠的身世之谜》？');
  });

  it('超过一周没动的，把日期翻成"多少天前"；最近动过的不加噪声', () => {
    const stale = project({ updated_at: '2026-08-17T03:00:00.000Z' });
    expect(projectDeleteSpec(stale, () => {}).identity.join('')).toMatch(/最后保存 2026-08-17（\d+ 天前）/);
    // 用「此刻」而不是夹具里那个固定日期：固定日期会随真实时间流逝变成「过去很久」，
    // 让这条断言随日历变红（夹具的 2026-10-02 已被第 89 行的断言钉死，不能改）。
    const fresh = project({ updated_at: new Date().toISOString() });
    expect(projectDeleteSpec(fresh, () => {}).identity.join('')).not.toContain('天前');
  });

  it('删的正是当前打开的那条时要点名（默认不说，侧栏才知道谁是当前的）', () => {
    seed(project());
    expect(projectDeleteSpec(project(), () => {}).note).toBeUndefined();
    expect(projectDeleteSpec(project(), () => {}, { active: true }).note)
      .toContain('这条正是你现在打开着的');
  });

  it('已关联正式作品 → 说明作品不会被删；未关联 → 不多这句话', () => {
    const linked = project({ linked_novel_id: 'nv_77' });
    expect(projectDeleteSpec(linked, () => {}).note).toContain('已关联的正式作品不会被删除');
    expect(projectDeleteSpec(project(), () => {}).note).toBeUndefined();
  });

  it('onConfirm 就是调用方给的那只手（确认前删不掉由列表保证）', () => {
    const remove = vi.fn();
    const spec = projectDeleteSpec(project(), remove);
    expect(remove).not.toHaveBeenCalled();
    spec.onConfirm();
    expect(remove).toHaveBeenCalledTimes(1);
  });
});
