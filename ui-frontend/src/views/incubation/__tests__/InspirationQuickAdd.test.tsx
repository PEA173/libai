// @vitest-environment jsdom
/**
 * 「记下这个想法」= 保存假成功回归测试（实测 2026-09-26，localhost:5200 真实页面）
 *
 * 现场：textarea 清空 + 弹「灵感已存入素材库」，但来源卡计数与后端
 * ai_content.source_cards 一动不动（00:44–00:52 连点 5 次全一样）；
 * 手动调 store.appendSourceCards 塞的 probe 卡先是在 UI/后端出现，随后又消失。
 *
 * 锁三件事：
 * 1. 点一次按钮 → store 与推送出去的项目体里 source_cards 必须真的 +1；
 * 2. 同页另一次「整份 ai_content 回写」（AI 助手 persistChat / 全自动孵化 runStep 的真实形状，
 *    它们带的是渲染时快照）不得把刚追加的卡带回旧数组；
 * 3. store 里找不到该项目时（写入前置条件不成立）必须报错，不得演成「已存入素材库」。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import type { IncubationProject } from '@/types/incubation';
import InspirationIdeationWorkbench from '../InspirationIdeationWorkbench';

/* ---------- 内存假后端：让「有没有真的落库」可断言（真页面走 /incubate/sync/*） ---------- */
const fakeBackend = new Map<string, string>();
let fakeVersion = 0;

vi.mock('@/api/incubationSync', () => ({
  isValidProjectJson: (json: string) => {
    try {
      const obj = JSON.parse(json);
      return !!(obj && typeof obj === 'object' && typeof obj.project_id === 'string' && obj.project_id);
    } catch {
      return false;
    }
  },
  incubationSyncApi: {
    getVersion: async () => ({ version: fakeVersion }),
    getProjects: async () => ({ version: fakeVersion, projects: [...fakeBackend.values()] }),
    putProject: async (projectId: string, dataJson: string) => {
      fakeBackend.set(projectId, dataJson);
      fakeVersion += 1;
      return { version: fakeVersion, ok: true };
    },
    deleteProject: async (projectId: string) => {
      fakeBackend.delete(projectId);
      fakeVersion += 1;
      return { version: fakeVersion, ok: true };
    },
  },
}));

/* ---------- IndexedDB 封装以内存 Map 模拟（store 逻辑走真实实现） ---------- */
const mem = new Map<string, Record<string, unknown>[]>();
vi.mock('@/utils/idb', () => ({
  STORES: {
    NOVELS: 'novels',
    CHAPTERS: 'chapters',
    SETTINGS: 'settings',
    INCUBATION_PROJECTS: 'incubation_projects',
    CARD_POOL: 'card_pool',
    GENERATION_RECORDS: 'generation_records',
    QUALITY_RECORDS: 'quality_records',
    FEEDBACK_RECORDS: 'feedback_records',
  },
  getAll: async (storeName: string) => [...(mem.get(storeName) ?? [])],
  put: async (storeName: string, item: Record<string, unknown>) => {
    const arr = mem.get(storeName) ?? [];
    const idx = arr.findIndex((x) => (x as { project_id: string }).project_id === item.project_id);
    if (idx >= 0) arr[idx] = item;
    else arr.push(item);
    mem.set(storeName, arr);
    return item;
  },
  remove: async (storeName: string, id: string) => {
    mem.set(storeName, (mem.get(storeName) ?? []).filter((x) => (x as { project_id: string }).project_id !== id));
  },
  get: async () => undefined,
  add: async (_s: string, d: Record<string, unknown>) => d,
  getByIndex: async () => [],
  clear: async () => {},
  putBatch: async (_s: string, d: Record<string, unknown>[]) => d,
  openDB: async () => ({}) as IDBDatabase,
  isIndexedDBAvailable: () => true,
  getModifiedChapters: async () => [],
  markOfflineModified: async () => {},
  deleteDB: async () => {},
  closeDB: () => {},
}));

/* ---------- 灵感箱 / 助手 API：jsdom 无后端，避免真实请求挂 60s ---------- */
vi.mock('@/api/incubate', () => ({
  inspirationApi: {
    list: vi.fn(async () => ({ items: [] })),
    search: vi.fn(async () => ({ items: [] })),
    create: vi.fn(async () => ({})),
  },
  streamPoolSource: vi.fn(async () => {}),
  runAssistant: vi.fn(async () => ({ candidates: [] })),
  autoSelectMaterials: vi.fn(async () => ({ items: [] })),
  describeAssistantFailure: vi.fn(() => 'AI 未返回方案'),
}));

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

/* ---------- 测试夹具 ---------- */
function noteBox(): HTMLTextAreaElement {
  const box = document.querySelector('[data-testid="inspiration-note"]') as HTMLTextAreaElement | null;
  if (!box) throw new Error('未找到「写下我的想法」输入框');
  return box;
}

/** 默认页签已是「出选题」，这里仍显式点一下确保输入框已渲染 */
async function openIdeationTab() {
  const tab = [...document.querySelectorAll('.ant-segmented-item-label')]
    .find((el) => (el.textContent ?? '').includes('出选题'));
  if (!tab) throw new Error('未找到「出选题」页签');
  fireEvent.click(tab);
  await waitFor(() => {
    if (!document.querySelector('[data-testid="inspiration-note"]')) throw new Error('输入框还没渲染');
  });
}

/**
 * 只看这一次操作之后新出现的 toast：antd 静态 message 的节点带淡出动画、跨用例残留，
 * 用「点击前已存在的节点」做差集，才不会把上一条用例的成功提示读成这一条的结果。
 */
function toastNodesAfter(before: Element[]): string {
  return [...document.querySelectorAll('.ant-message-notice')]
    .filter((n) => !before.includes(n))
    .map((n) => n.textContent ?? '')
    .join(' | ');
}

function clickButtonByText(text: string) {
  const btn = [...document.querySelectorAll('button')].find((b) => (b.textContent ?? '').includes(text));
  if (!btn) throw new Error(`未找到按钮「${text}」`);
  fireEvent.click(btn);
}

function cardsOf(project: IncubationProject | undefined): Array<Record<string, unknown>> {
  const cards = (project?.ai_content as unknown as { source_cards?: Array<Record<string, unknown>> } | undefined)
    ?.source_cards;
  return Array.isArray(cards) ? cards : [];
}

/**
 * 同页其它面板的「正常一次保存」：与全局面板 persistChat、
 * useAutoIncubation.runStep 完全同形状——整份 ai_content 取自渲染时快照再补一个键。
 * 快照早于本次追加时，它就是把素材卡带回旧数组的那一手。
 */
function StaleAiContentWriter({
  project,
  autoSave,
}: {
  project: IncubationProject;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}) {
  return (
    <button
      onClick={() =>
        autoSave.schedule(
          {
            ai_content: {
              ...(project.ai_content as object),
              source: { generated: 'AI 助手刚跑完的分析结论' },
            } as never,
          },
          { flush: true }
        )
      }
    >
      同页其它面板保存一次
    </button>
  );
}

function Harness({ project, projectId }: { project: IncubationProject; projectId: string }) {
  const autoSave = useAutoSaveIncubation(projectId);
  return (
    <MemoryRouter initialEntries={[`/incubate/${projectId}/workspace`]}>
      <Routes>
        <Route
          path="/incubate/:projectId/workspace"
          element={
            <>
              <InspirationIdeationWorkbench
                sourceKey="inspiration_ideation"
                onComplete={() => {}}
                project={project}
              />
              <StaleAiContentWriter project={project} autoSave={autoSave} />
            </>
          }
        />
      </Routes>
    </MemoryRouter>
  );
}

async function seedProject(name = '黑暗西游'): Promise<IncubationProject> {
  const s = useIncubationStore.getState();
  const p = await s.createProject();
  await s.updateProject(p.project_id, {
    project_name: name,
    selected_sources: ['inspiration_ideation'],
    source_selection_status: 'confirmed',
    current_stage: 'source',
  });
  return useIncubationStore.getState().getProject(p.project_id)!;
}

async function writeNote(text: string): Promise<Element[]> {
  const noticesBefore = [...document.querySelectorAll('.ant-message-notice')];
  fireEvent.change(noteBox(), { target: { value: text } });
  clickButtonByText('记下这个想法');
  // 记下已合并为下拉（只存本项目 / 同时存全局），点菜单里的「只存本项目」
  await waitFor(() => {
    const item = [...document.querySelectorAll('.ant-dropdown-menu-item')]
      .find((el) => (el.textContent ?? '').includes('只存本项目'));
    if (!item) throw new Error('下拉菜单还没出现');
    fireEvent.click(item);
  });
  return noticesBefore;
}

beforeEach(() => {
  mem.clear();
  fakeBackend.clear();
  fakeVersion = 0;
  localStorage.clear();
  useIncubationStore.setState({ projects: [], isLoaded: false, loadError: null });
});

// DOM 卸载、Ant Design 静态通知清理和 React scheduler flush 统一交给
// src/test/setup-cleanup.ts 执行，避免每个测试重复 teardown 并留下新的定时器。

describe('灵感构思 ①「写下我的想法」→ 记下这个想法', () => {
  it('点一次按钮：store 与推送给后端的 project 里 source_cards 都 +1', async () => {
    const seeded = await seedProject();
    render(
      <MemoryRouter initialEntries={[`/incubate/${seeded.project_id}/workspace`]}>
        <Routes>
          <Route
            path="/incubate/:projectId/workspace"
            element={
              <InspirationIdeationWorkbench
                sourceKey="inspiration_ideation"
                onComplete={() => {}}
                project={useIncubationStore.getState().getProject(seeded.project_id)!}
              />
            }
          />
        </Routes>
      </MemoryRouter>
    );

    const before = cardsOf(useIncubationStore.getState().getProject(seeded.project_id)).length;
    expect(before).toBe(0);
    await openIdeationTab();
    const notices = await writeNote('主角唯一免疫灵气毒性，靠给人试毒赚钱升级');

    await waitFor(
      () =>
        expect(cardsOf(useIncubationStore.getState().getProject(seeded.project_id))).toHaveLength(before + 1),
      { timeout: 4000 }
    );
    await waitFor(
      () => {
        const pushed = fakeBackend.get(seeded.project_id);
        expect(pushed).toBeTruthy();
        expect(cardsOf(JSON.parse(pushed!) as IncubationProject)).toHaveLength(before + 1);
      },
      { timeout: 4000 }
    );
    // 真落库了才允许说这句话（同一条 toast 从「假成功的招牌」变成「可核对的承诺」）
    await waitFor(() => expect(toastNodesAfter(notices)).toContain('灵感已存入素材库'));
    expect(noteBox().value).toBe('');
  });

  it('追加后同页另一次整份 ai_content 保存，不得把新卡带回旧快照（实测「已落库的卡后来消失」）', async () => {
    const seeded = await seedProject();
    // 与现场一致：库里已有 1 张灵感卡（00:26 那条），此后的整份 ai_content 回写都会带上它
    await useIncubationStore.getState().appendSourceCards(seeded.project_id, [
      {
        type: 'inspiration',
        id: 'insp_existing_0001',
        title: '已有的一条灵感',
        content: '库里已有的灵感卡',
        added_at: new Date().toISOString(),
      },
    ]);

    // 快照早于本次追加：真实页面上是 AI 助手 persistChat / 全自动孵化 runStep 那种
    // 「await 之前抓的 project」，它带的 source_cards 就是追加前的那一份
    const staleSnapshot = useIncubationStore.getState().getProject(seeded.project_id)!;
    expect(cardsOf(staleSnapshot)).toHaveLength(1);
    render(<Harness project={staleSnapshot} projectId={seeded.project_id} />);
    await openIdeationTab();

    await writeNote('试毒赚钱升级');
    await waitFor(
      () => expect(cardsOf(useIncubationStore.getState().getProject(seeded.project_id))).toHaveLength(2),
      { timeout: 4000 }
    );

    clickButtonByText('同页其它面板保存一次');

    await waitFor(
      () =>
        expect(
          (useIncubationStore.getState().getProject(seeded.project_id)!.ai_content as unknown as {
            source?: { generated?: string };
          }).source?.generated
        ).toBe('AI 助手刚跑完的分析结论'),
      { timeout: 4000 }
    );
    // 关键断言：别人的保存只该带来它自己那个键，不能顺手把素材库退回旧快照
    expect(cardsOf(useIncubationStore.getState().getProject(seeded.project_id))).toHaveLength(2);
    const pushed = fakeBackend.get(seeded.project_id);
    expect(pushed).toBeTruthy();
    expect(cardsOf(JSON.parse(pushed!) as IncubationProject)).toHaveLength(2);
  });

  it('store 里找不到这个项目时：必须报错并保留输入，不得弹「灵感已存入素材库」', async () => {
    const seeded = await seedProject();
    const orphan = { ...seeded, project_id: 'ip_orphan_not_in_store' } as IncubationProject;
    render(
      <MemoryRouter initialEntries={[`/incubate/${orphan.project_id}/workspace`]}>
        <Routes>
          <Route
            path="/incubate/:projectId/workspace"
            element={<InspirationIdeationWorkbench sourceKey="inspiration_ideation" onComplete={() => {}} project={orphan} />}
          />
        </Routes>
      </MemoryRouter>
    );

    await openIdeationTab();
    const notices = await writeNote('这条想法不该在存不上的时候被悄悄丢掉');

    await waitFor(() => expect(toastNodesAfter(notices)).toMatch(/记录失败|未存入|未保存/), { timeout: 4000 });
    // 这一次点击自己没说谎：没写进去，就不许出现「已存入」
    expect(toastNodesAfter(notices)).not.toContain('灵感已存入素材库');
    expect(noteBox().value).toContain('这条想法不该在存不上的时候被悄悄丢掉');
  });
});
