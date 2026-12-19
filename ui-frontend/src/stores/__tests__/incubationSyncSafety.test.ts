// @vitest-environment jsdom
/**
 * 同步层"不许顺手抹掉本地副本"守卫（2026-10-04 事故复盘的前端半边）。
 *
 * 旧逻辑：远端快照里没有这条 → 本地也不留 → 并且 `clear()` 整个 IndexedDB。
 * 于是后端被清空一次（那次是 74 条全成墓碑），每个浏览器都在下一次轮询里
 * 把自己唯一的副本一起抹了。现在只有**服务端明确墓碑**或**本地自己删过**才删。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import type { IncubationProject } from '@/types/incubation';

const idb = vi.hoisted(() => ({
  store: new Map<string, unknown>(),
  clearCalls: 0,
}));

vi.mock('@/utils/idb', () => ({
  STORES: { INCUBATION_PROJECTS: 'incubation_projects' },
  getAll: vi.fn(async () => Array.from(idb.store.values())),
  put: vi.fn(async (_s: string, v: unknown) => {
    const p = v as IncubationProject;
    idb.store.set(p.project_id, p);
  }),
  putBatch: vi.fn(async (_s: string, list: unknown[]) => {
    for (const v of list as IncubationProject[]) idb.store.set(v.project_id, v);
  }),
  remove: vi.fn(async (_s: string, k: string) => { idb.store.delete(k); }),
  // clear 必须真清：上一版只累加次数不清 Map，于是"精确删除"这条断言
  // 其实从没机会失败过（假 IDB 把删掉的项目留在原地），现在按真 IndexedDB 的语义来
  clear: vi.fn(async () => { idb.clearCalls += 1; idb.store.clear(); }),
}));

const api = vi.hoisted(() => ({
  getVersion: vi.fn(async () => ({ version: 1 })),
  getProjects: vi.fn(async () => ({
    version: 1,
    projects: [] as string[],
    deleted: [] as Array<{ project_id: string; deleted_at?: string }>,
  })),
  putProject: vi.fn(async () => ({ version: 2, ok: true })),
  deleteProject: vi.fn(async () => ({ version: 3, ok: true })),
}));
vi.mock('@/api/incubationSync', () => ({
  incubationSyncApi: api,
  isValidProjectJson: (s: string) => {
    try {
      const o = JSON.parse(s);
      return !!(o && typeof o === 'object' && typeof o.project_id === 'string' && o.project_id);
    } catch {
      return false;
    }
  },
}));

import { useIncubationStore } from '@/stores/useIncubationStore';

function proj(id: string, over: Partial<IncubationProject> = {}): IncubationProject {
  return {
    project_id: id,
    project_name: `项目 ${id}`,
    blueprint: { title: '', intro: '' },
    stage_contents: { outline: { draft: '有正文' } },
    ai_content: {},
    current_stage: 'outline',
    status: 'in_progress',
    archived: false,
    created_at: '2026-09-28T00:00:00.000Z',
    updated_at: '2026-09-28T00:00:00.000Z',
    ...over,
  } as unknown as IncubationProject;
}

const ids = () => useIncubationStore.getState().projects.map((p) => p.project_id);

beforeEach(() => {
  idb.store.clear();
  idb.clearCalls = 0;
  api.getProjects.mockResolvedValue({ version: 1, projects: [], deleted: [] });
  api.putProject.mockClear();
  useIncubationStore.setState({ projects: [], isLoaded: false, loadError: null } as any);
  localStorage.clear();
});

describe('远端快照与本地副本冲突时', () => {
  it('远端空快照 + 没有墓碑 → 本地一条都不许丢，还要推回服务端自愈', async () => {
    const local = proj('ip_local_only');
    useIncubationStore.setState({ projects: [local] } as any);
    idb.store.set('ip_local_only', local);

    await useIncubationStore.getState().loadProjects();

    expect(ids()).toContain('ip_local_only');
    expect(idb.store.has('ip_local_only'), '本地 IndexedDB 副本被抹掉了（就是那次事故）').toBe(true);
    expect(api.putProject).toHaveBeenCalledWith(
      'ip_local_only',
      expect.stringContaining('ip_local_only'),
      expect.anything(),
    );
  });

  it('服务端明确墓碑掉的 → 才允许精确删除', async () => {
    useIncubationStore.setState({ projects: [proj('ip_gone'), proj('ip_alive')] } as any);
    api.getProjects.mockResolvedValue({
      version: 9,
      projects: [JSON.stringify(proj('ip_alive'))],
      deleted: [{ project_id: 'ip_gone', deleted_at: '2026-10-04T00:00:00Z' }],
    });

    await useIncubationStore.getState().loadProjects();

    expect(ids()).toEqual(['ip_alive']);
    expect(idb.store.has('ip_gone')).toBe(false);
    expect(idb.store.has('ip_alive')).toBe(true);
  });

  it('远端有正文、本地没动过 → 以远端为准（正常镜像方向不变）', async () => {
    const remote = proj('ip_sync', { project_name: '远端改名了' });
    useIncubationStore.setState({ projects: [proj('ip_sync', { project_name: '本地旧名' })] } as any);
    api.getProjects.mockResolvedValue({ version: 4, projects: [JSON.stringify(remote)], deleted: [] });

    await useIncubationStore.getState().loadProjects();

    expect(useIncubationStore.getState().projects[0].project_name).toBe('远端改名了');
  });

  it('冷启动（内存空、同步标志已置位）：只有 IndexedDB 里有的本地副本一样不许丢', async () => {
    /**
     * 上一轮的守卫漏在这：`dirtyIds/pendingPushIds` 是内存态，冷启动那一刻全是空的，
     * `loadProjects` 又走"后端优先"（迁移标志已置位 → 连缓存都不读），
     * 于是"缓存里有、后端没提到、也没被墓碑掉"的本地独有副本照样被 clear() 抹掉——
     * 这正是 2026-10-04 各浏览器丢数据的机制本身（活体复现于 2026-10-04：重载后 17 行不变、
     * 探针既没出现在侧栏也没留在缓存里）。
     */
    localStorage.setItem('lizuihaoshi_incubation_synced_v1', '1'); // = store 里的 SYNC_MIGRATED_FLAG
    idb.store.set('ip_cache_only', proj('ip_cache_only'));

    await useIncubationStore.getState().loadProjects();

    expect(ids(), '缓存里的本地独有项目没被收回列表').toContain('ip_cache_only');
    expect(idb.store.has('ip_cache_only'), '镜像重写把它抹掉了（事故重演）').toBe(true);
    expect(api.putProject).toHaveBeenCalledWith(
      'ip_cache_only',
      expect.stringContaining('ip_cache_only'),
    expect.anything(),
    );
  });

  it('老后端不返回 deleted 字段 → 也不能把本地抹掉（缺清单按"没人被删"处理）', async () => {
    useIncubationStore.setState({ projects: [proj('ip_legacy')] } as any);
    api.getProjects.mockResolvedValue({ version: 2, projects: [] } as never);

    await useIncubationStore.getState().loadProjects();

    expect(ids()).toEqual(['ip_legacy']);
  });

  it('缓存里那条如果被服务端墓碑掉了 → 照样精确删除（补缓存这一路不等于"什么都保"）', async () => {
    localStorage.setItem('lizuihaoshi_incubation_synced_v1', '1');
    idb.store.set('ip_cache_deleted', proj('ip_cache_deleted'));
    api.getProjects.mockResolvedValue({
      version: 12,
      projects: [],
      deleted: [{ project_id: 'ip_cache_deleted', deleted_at: '2026-10-04T01:00:00Z' }],
    });

    await useIncubationStore.getState().loadProjects();

    expect(ids()).toEqual([]);
    expect(idb.store.has('ip_cache_deleted'), '被明确删过的项目必须真的消失').toBe(false);
    expect(api.putProject, '被删过的项目不许被推回去复活').not.toHaveBeenCalled();
  });
});
