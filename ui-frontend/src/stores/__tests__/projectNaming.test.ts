// @vitest-environment jsdom
/**
 * 系统代生成的项目名必须唯一（2026-10-04：侧栏里六个「新建孵化项目」并排，
 * 用户在任何确认框里都只能靠编号猜自己点的是哪一条）。
 *
 * 同时钉住边界：**用户手输的重名不许被偷偷改名**——只有系统默认值该分叉。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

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
  // 少 mock 这一个导出就会在 pushProject 里抛"mock 缺导出"——测试计数全绿但 exit=1
  isValidProjectJson: (s: string) => {
    try {
      const o = JSON.parse(s);
      return !!(o && typeof o === 'object' && typeof o.project_id === 'string' && o.project_id);
    } catch {
      return false;
    }
  },
}));

import { createEmptyProject, useIncubationStore } from '@/stores/useIncubationStore';

const names = () => useIncubationStore.getState().projects.map((p) => p.project_name);

beforeEach(() => {
  useIncubationStore.setState({ projects: [] } as any);
});

describe('createEmptyProject / createProject', () => {
  it('工厂拿到已用名才分叉；不传就是裸默认名（旧行为不静默变）', () => {
    expect(createEmptyProject().project_name).toBe('新建孵化项目');
    expect(createEmptyProject(['新建孵化项目']).project_name).toBe('新建孵化项目 2');
  });

  it('连开三个项目，侧栏里是三行不同的名字', async () => {
    const s = useIncubationStore.getState();
    await s.createProject();
    await useIncubationStore.getState().createProject();
    await useIncubationStore.getState().createProject();
    expect(names()).toEqual(['新建孵化项目 3', '新建孵化项目 2', '新建孵化项目']);
    expect(new Set(names()).size).toBe(3);
  });
});

describe('duplicateProject', () => {
  it('同一个项目复制两次不会得到两份「X 副本」', async () => {
    const first = await useIncubationStore.getState().createProject();
    await useIncubationStore.getState().duplicateProject(first.project_id);
    await useIncubationStore.getState().duplicateProject(first.project_id);
    expect(names()).toEqual(['新建孵化项目 副本 2', '新建孵化项目 副本', '新建孵化项目']);
  });

  it('项目不在库里时仍返回 null（不许为了改名把这条语义改掉）', async () => {
    expect(await useIncubationStore.getState().duplicateProject('ghost')).toBeNull();
  });
});

describe('renameProject 的边界', () => {
  it('用户清空名字 → 系统代生成且唯一', async () => {
    const a = await useIncubationStore.getState().createProject();
    const b = await useIncubationStore.getState().createProject();
    await useIncubationStore.getState().renameProject(a.project_id, '   ');
    expect(useIncubationStore.getState().projects.find((p) => p.project_id === a.project_id)?.project_name)
      .toBe('未命名孵化项目');
    await useIncubationStore.getState().renameProject(b.project_id, '');
    expect(useIncubationStore.getState().projects.find((p) => p.project_id === b.project_id)?.project_name)
      .toBe('未命名孵化项目 2');
  });

  it('用户主动改成已有名字 → 原样保留，不许偷偷加序号', async () => {
    const a = await useIncubationStore.getState().createProject();
    const b = await useIncubationStore.getState().createProject();
    await useIncubationStore.getState().renameProject(b.project_id, '  同名也行  ');
    expect(names()).toContain('同名也行');
    await useIncubationStore.getState().renameProject(a.project_id, '同名也行');
    expect(names().filter((n) => n === '同名也行')).toHaveLength(2);
  });
});
