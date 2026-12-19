// ui-frontend/src/views/incubation/__tests__/IncubationWorkspace.fillBlanks.test.tsx
// @vitest-environment jsdom
/**
 * 「AI 补齐空格」按真实页面组装复现（缺陷现场 2026-09-26 ip_muh67zri_8rnftc 世界观 10 格全空）。
 *
 * 为什么另立一条，而不是信同目录那条 fillBlanks 单测：
 * 那条把 `@/api/incubate` 整个 mock 掉，于是它验的是「补齐函数被调用」，
 * 不是「补齐真的发请求、请求真的被后端接受」。真实页面点「开始补齐」后 0 字入库、
 * 后端 0 条 TokenTracker，单测却全绿——因为后端在前置门禁就把这 10 发全部 400 掉了
 * （`前置阶段未完成：作品简介 还没有内容`），而那条单测的夹具根本不走门禁。
 *
 * 本文件只拦两处网络（axios 传输层 + 孵化云端同步），其余全用真实实现：
 * antd `<App>`（真 message 上下文）、真 zustand store、真 useAutoSaveIncubation、
 * 真受控 Modal 点击路径（userEvent）、真 generateStageModule/unwrapData、真项目数据。
 *
 * 2026-09-26 契约换向：补齐不再逐格调模型（逐格两轮实测把最大跨格逐字重复从 26 字
 * 推到 125 字），改成「一次整模块生成 + 切回各格」，所以这里拦的是**一次**带
 * `targets[10]` 的请求，而不是 10 次带 `target_field` 的请求。
 */
import { describe, it, expect, beforeAll, afterEach, vi } from 'vitest';
import { render, screen, waitFor, cleanup, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { aiClient } from '@/api/client';
import { useIncubationStore } from '@/stores/useIncubationStore';
import type { IncubationProject } from '@/types/incubation';
import IncubationWorkspace from '../IncubationWorkspace';

/* ---------- IndexedDB 用内存 Map 顶替（store 逻辑走真实实现） ---------- */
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
    mem.set(storeName, (mem.get(storeName) ?? []).filter((x) => (x as { project_id: string }).project_id === id));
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

/* ---------- 孵化项目云端同步：只拦「推后端」这一步，补齐不依赖它 ---------- */
vi.mock('@/api/incubationSync', () => ({
  isValidProjectJson: () => true,
  incubationSyncApi: {
    getVersion: vi.fn(async () => ({ version: 1 })),
    getProjects: vi.fn(async () => ({ version: 1, projects: [] })),
    putProject: vi.fn(async () => ({ version: 1, ok: true })),
    deleteProject: vi.fn(async () => ({ version: 1, ok: true })),
  },
}));

/* ---------- 0-token 形状验收：只拦「查一下」这一步，判定逻辑仍走真实实现 ---------- */
const shapeVerdicts = new Map<string, { passed: boolean; missing: string[] }>();
vi.mock('@/api/incubate', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/api/incubate')>();
  return {
    ...real,
    checkStageShapes: vi.fn(async (_stage: string, fields: Record<string, string>) =>
      Object.fromEntries(
        Object.keys(fields).map((k) => {
          const v = shapeVerdicts.get(k) ?? { passed: true, missing: [] };
          return [k, { criteria: true, passed: v.passed, missing: v.missing, rounds: 1 }];
        })
      )),
  };
});

/* ---------- 市场热度/选题：jsdom 无后端，避免真实请求挂 300s ---------- */
vi.mock('@/api/thesis', () => ({
  fetchMarketHeat: vi.fn(async () => ({ hot_tags: [], sample_count: 0, books_count: 0, updated_at: '' })),
  explainThesis: vi.fn(async () => ({ explanation: '测试环境降级' })),
}));

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
});

afterEach(() => {
  cleanup();
  mem.clear();
  vi.restoreAllMocks();
  useIncubationStore.setState({ projects: [], isLoaded: false, loadError: null });
});

/**
 * 缺陷现场项目：后端 GET /api/incubate/sync/projects 里 ip_muh67zri_8rnftc 的真实快照。
 * 关键事实：blueprint.intro 是空串、没有 stage_contents.intro、没有 ai_content.intro
 * ——后端 PREREQ_STAGES["world"] = ["title","intro"]，于是世界观的每一格都会被 400 掉。
 */
const FIELD_SNAPSHOT = {
  project_id: 'ip_muh67zri_8rnftc',
  project_name: '兵王签到：从被退婚到镇压众生',
  status: 'in_progress',
  incubation_step: 4,
  current_step: 'workspace',
  source_selection_status: 'confirmed',
  selected_sources: ['inspiration_ideation'],
  source_processing_status: { inspiration_ideation: 'completed' },
  stage_progress: { source: 'completed', category: 'completed', title: 'completed', world: 'in_progress' },
  current_stage: 'world',
  // 真实库里连 world 这个键都不存在：10 格全空
  stage_contents: { title: { draft: '兵王签到：从被退婚到镇压众生' } },
  blueprint: {
    title: '兵王签到：从被退婚到镇压众生',
    intro: '',
    one_liner: '',
    genre: '男频-都市高武',
    channel: 'male',
    category: '都市高武',
    core_genres: ['极道流', '兵王流', '系统流'],
    key_tags: ['爽文', '扮猪吃虎', '签到', '系统'],
    thesis_source: '关联随机 + 排行榜数据',
    target_reader: '',
    selling_point: '',
    story_core: '',
    world_direction: '',
    character_direction: '',
    plot_direction: '',
    author: '',
  },
  ai_content: {
    source_cards: [
      {
        type: 'inspiration',
        id: 'insp_muh6akfx_bt0j',
        title: '主角很废柴，从小被人看不起，后来突然变强，把所有',
        content: '主角很废柴，从小被人看不起，后来突然变强，把所有看不起他的人全部打脸。',
        metadata: { source_type: 'manual' },
        added_at: '2026-09-25T16:26:15.933Z',
      },
    ],
    category: { generated: '{"market": "都市高武分类参考样本达2220本"}' },
  },
  ai_versions: {},
  user_versions: {},
  last_saved_at: '2026-09-25T16:30:00.000Z',
  linked_novel_id: null,
  archived: false,
  created_at: '2026-09-25T16:20:00.000Z',
  updated_at: '2026-09-25T16:30:00.000Z',
} as unknown as IncubationProject;

const WORLD_CELL_KEYS = [
  'cognition', 'core_variable', 'iron_rules', 'three_layers', 'rule_story_binding',
  'protagonist_binding', 'society_life', 'evolution_blank', 'power_ladder', 'self_check',
] as const;

/** 整模块请求挂在可控 Promise 上：真实一次生成要几分钟，测试里必须手动放行 */
interface PendingModuleCall {
  stage: string;
  keys: string[];
  labels: string[];
  hints: string[];
  /** 某个键这次回传的草稿：修订模式必须带上一版正文 */
  currentOf: (key: string) => string;
  signal?: AbortSignal;
  /** 交回整篇切分结果：漏写的键不要出现在 fields 里；maxRounds=1 表示「别再重来了」 */
  resolve: (fields: Record<string, string>, maxRounds?: number) => void;
  reject: (err: unknown) => void;
}

function stubAiPost(opts?: { rejectAll?: unknown }) {
  const calls: PendingModuleCall[] = [];
  vi.spyOn(aiClient, 'post').mockImplementation(((_url: string, body: any, cfg?: any) => {
    const targets: any[] = Array.isArray(body?.targets) ? body.targets : [];
    const keys = targets.map((t) => String(t.key ?? ''));
    let resolve!: (v: { fields: Record<string, string>; maxRounds: number }) => void;
    let reject!: (err: unknown) => void;
    const p = new Promise<{ fields: Record<string, string>; maxRounds: number }>((res, rej) => {
      resolve = res;
      reject = rej;
    });
    calls.push({
      stage: body?.stage,
      keys,
      labels: targets.map((t) => String(t.label ?? '')),
      hints: targets.map((t) => String(t.hint ?? '')),
      currentOf: (key: string) => String(targets.find((t) => t.key === key)?.current ?? ''),
      signal: cfg?.signal,
      resolve: (fields, maxRounds = 5) => resolve({ fields, maxRounds }),
      reject,
    });
    if (opts?.rejectAll !== undefined) {
      // 现场录制的后端答复：整批发出去全被前置门禁 400 掉，一次都没走到模型
      return Promise.reject(opts.rejectAll);
    }
    return p.then(({ fields, maxRounds }) => ({
      data: {
        stage: body?.stage,
        fields,
        shapes: Object.fromEntries(
          Object.keys(fields).map((k) => [k, { criteria: true, passed: true, missing: [], rounds: 1 }])
        ),
        rounds: 1,
        max_rounds: maxRounds,
        revised: keys.length > 0 && targets.some((t) => String(t.current ?? '').trim() !== ''),
        directive: '',
        unfilled: keys.filter((k) => !fields[k]).map((k) => {
          const t = targets.find((x) => x.key === k);
          return String(t?.label ?? k);
        }),
        unresolved: [],
      },
    }));
  }) as typeof aiClient.post);
  return calls;
}

/** 2026-09-26 12:32:15 /tmp/uvicorn_8001.log 里那一条 400 的原文（后端 PREREQ 门禁） */
const RECORDED_PREREQ_400 = {
  isAxiosError: true,
  config: { headers: {} },
  request: {},
  response: {
    status: 400,
    data: {
      detail:
        '前置阶段未完成：作品简介 还没有内容。请先完成前面的孵化阶段（填写或 AI 生成后采纳），再生成「世界观」。',
    },
  },
  message: 'Request failed with status code 400',
};

const READY: IncubationProject = {
  ...FIELD_SNAPSHOT,
  blueprint: {
    ...FIELD_SNAPSHOT.blueprint,
    intro: '三年婚约，一纸休书。他签到的第一件事，是让她后悔。',
  },
};

async function renderWorldStage(project: IncubationProject) {
  useIncubationStore.setState({ projects: [project], isLoaded: true, loadError: null });
  render(
    // 真应用的路由整棵挂在 antd <App> 下（src/App.tsx:80）：没有它 App.useApp()
    // 拿到的 message 不是函数，补齐收尾那句 message.warning 会变成未捕获拒绝。
    <AntdApp>
      <MemoryRouter initialEntries={[`/incubate/${project.project_id}/workspace`]}>
        <Routes>
          <Route path="/incubate/:projectId/workspace" element={<IncubationWorkspace />} />
        </Routes>
      </MemoryRouter>
    </AntdApp>,
  );
  await screen.findByText('1. 世界认知核心');
}

/** Tooltip 包裹的按钮：jsdom 下 getByRole 的 aria 计算会卡住（见 project_memory V22.19），用文本匹配 */
function buttonWith(text: string) {
  return [...document.querySelectorAll('button')].find((b) => (b.textContent ?? '').includes(text));
}

const worldFields = () =>
  (useIncubationStore.getState().projects[0].stage_contents.world?.fields ?? {}) as Record<string, string>;

/** 点「AI 补齐空格」→ 弹窗 → 「开始补齐」，返回弹窗容器 */
async function startFill(user: ReturnType<typeof userEvent.setup>) {
  await user.click(buttonWith('AI 补齐空格')!);
  const title = await screen.findByText(/补齐这 10 个空格子/);
  const wrap = title.closest('.ant-modal-wrap') as HTMLElement;
  await user.click(within(wrap).getByRole('button', { name: '开始补齐' }));
  return wrap;
}

/** 一次生成把 10 节全写出来的整篇切分结果 */
const wholeDoc = (keys: readonly string[] = WORLD_CELL_KEYS) =>
  Object.fromEntries(keys.map((k, i) => [k, `第 ${i + 1} 节 ${k}：这座城市的武道境界由被记住的程度决定。`]));

describe('AI 补齐空格（真实页面组装 · 整模块一篇生成）', () => {
  it('前置阶段没内容时：一发都不许打，并把「缺哪个前置」写在面板上（不许只弹 3 秒 toast）', async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const calls = stubAiPost({ rejectAll: RECORDED_PREREQ_400 });
    await renderWorldStage(FIELD_SNAPSHOT);

    expect(buttonWith('AI 补齐空格')?.textContent).toContain('AI 补齐空格（10）');
    await startFill(user);

    // 白打整批死请求 = 用户白等 + 满屏红字却没人说「先去把作品简介填上」。
    // 契约：前置不齐就一票不发。
    await waitFor(() => expect(screen.queryByText(/停止（第/)).toBeNull());
    expect(calls.length).toBe(0);

    // 原因要留在界面上（点名缺的是哪个前置阶段），不能只活在 3 秒就消失的 toast 里
    const named = await screen.findByText(/还没有内容/);
    expect(named.textContent).toMatch(/来源与书名|书名与简介|作品简介/);
  });

  it('前置齐备后点一次「开始补齐」：10 格合成一次整模块请求，写完 10 格一起入库', async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const calls = stubAiPost();
    await renderWorldStage(READY);

    await startFill(user);

    // 进行态必须在请求发出前就出现在界面上（现场是整批 0.4 秒跑完，用户看不到任何进行态）
    await screen.findByText(/停止（第 1 轮 · 10 格整篇生成中）/);
    await waitFor(() => expect(calls.length).toBe(1));

    const call = calls[0];
    expect(call.stage).toBe('world');
    // 顺序 = 表单顺序：整篇按这个次序写，切回去才对得上格子
    expect(call.keys).toEqual([...WORLD_CELL_KEYS]);
    expect(call.hints[0].length).toBeGreaterThan(0);

    call.resolve(wholeDoc());
    await user.click(await screen.findByText('采纳写入'));

    await waitFor(() => {
      const filled = WORLD_CELL_KEYS.filter((k) => (worldFields()[k] ?? '').trim());
      expect(filled.length).toBe(10);
    }, { timeout: 8000 });
    expect(screen.queryByText(/停止（第/)).toBeNull();
  });

  it('整篇切分漏了一节：界面上点名是哪一节，那一格保持空，其余照写', async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const calls = stubAiPost();
    await renderWorldStage(READY);

    await startFill(user);
    await waitFor(() => expect(calls.length).toBe(1));
    const missing = 'iron_rules';
    const rest = WORLD_CELL_KEYS.filter((k) => k !== missing);
    // maxRounds=1：这一条只管「漏写要不要点名」，别让下一轮的请求挂在那里
    calls[0].resolve(wholeDoc(rest), 1);
    // 漏写在预览里点名，采纳后其余照写
    expect(await screen.findByText(/仍漏 1 节/)).toBeTruthy();
    await user.click(screen.getByText('采纳写入'));

    await waitFor(() => {
      const filled = rest.filter((k) => (worldFields()[k] ?? '').trim());
      expect(filled.length).toBe(9);
    }, { timeout: 8000 });
    expect(worldFields()[missing] ?? '').toBe('');
    // 漏写必须写在脸上：预览里点名节名（上一断言），不能只报"成功 9 格"
  });

  it('整模块生成失败：错误原因留在面板上，且明确说没写入的格子仍为空', async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const calls = stubAiPost();
    await renderWorldStage(READY);

    await startFill(user);
    await waitFor(() => expect(calls.length).toBe(1));
    calls[0].reject({
      isAxiosError: true,
      config: { headers: {} },
      request: {},
      response: { status: 502, data: { detail: '所有模型均不可用，请检查 API Key 或稍后重试。' } },
      message: 'Request failed with status code 502',
    });

    const box = await screen.findByText(/整模块生成失败/);
    expect(box.textContent).toContain('API Key');
    expect(worldFields().cognition ?? '').toBe('');
  });

  it('点「停止补齐」要把在途请求真的中断：事后回来的整篇不许落进格子', async () => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const calls = stubAiPost();
    await renderWorldStage(READY);

    await startFill(user);
    await waitFor(() => expect(calls.length).toBe(1));
    // 一次几分钟的生成没有中断通道 = 用户只能干等，关掉页面连已写内容一起丢
    expect(calls[0].signal).toBeInstanceOf(AbortSignal);

    await user.click(buttonWith('停止（第 1 轮')!);
    expect(calls[0].signal?.aborted).toBe(true);

    calls[0].resolve(wholeDoc());
    await new Promise((r) => setTimeout(r, 120));
    expect(WORLD_CELL_KEYS.filter((k) => (worldFields()[k] ?? '').trim()).length).toBe(0);
  });

  it('一格都没空、但有格子没过形状时：给的是「整篇重写未过的格子」，不是"补齐空格"', async () => {
    // 库里那份逐格旧稿就是这个状态：10 格全填着，其中几格 120-125 字跨格逐字重复。
    // 只有"整篇"入口改得动这种缺陷，而它过去根本不存在——只能一格一格点。
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const filled = Object.fromEntries(WORLD_CELL_KEYS.map((k, i) => [k, `第 ${i + 1} 格的老稿，字数够长可以过形状检查的占位内容${'句'.repeat(60)}。`]));
    shapeVerdicts.set('iron_rules', { passed: false, missing: ['铁则需 3-5 条'] });
    shapeVerdicts.set('three_layers', { passed: false, missing: ['核心层/扩展层/留白层三层齐'] });
    const ready: IncubationProject = {
      ...FIELD_SNAPSHOT,
      stage_contents: {
        title: { draft: '兵王签到：从被退婚到镇压众生' },
        world: { fields: filled },
      },
      blueprint: { ...FIELD_SNAPSHOT.blueprint, intro: '三年婚约，一纸休书。他签到的第一件事，是让她后悔。' },
    };
    const calls = stubAiPost();
    await renderWorldStage(ready);

    // 形状验收是进页面后由 0-token 接口异步算回来的（FrameworkFieldsPanel 的「重进阶段」恢复），
    // 「重写未过的格子」要等它落地才出现；同步读 DOM 取到的是「还没恢复」的中间态。
    const revise = await waitFor(() => {
      const btn = buttonWith('AI 重写未过的格子');
      expect(btn).toBeDefined();
      return btn!;
    });
    expect(revise.textContent).toContain('2');
    expect(buttonWith('AI 补齐空格')).toBeUndefined();

    await user.click(revise);
    const title = await screen.findByText(/整篇重写这 2 个没过形状的格子/);
    const wrap = title.closest('.ant-modal-wrap') as HTMLElement;
    expect(wrap.textContent).toContain('世界观铁则');
    expect(wrap.textContent).toContain('三层世界设定');
    await user.click(within(wrap).getByRole('button', { name: '开始重写' }));

    await waitFor(() => expect(calls.length).toBe(1));
    expect(calls[0].keys).toEqual(['iron_rules', 'three_layers']);
    // 名单外的格子原样不动，名单内的必须带着这一版正文回传（后端据此进修订模式）
    expect(calls[0].currentOf('iron_rules')).toContain('第 3 格的老稿');
    expect(calls[0].labels[0]).toContain('世界观铁则');
    expect(calls[0].labels[1]).toContain('三层世界设定');
    calls[0].resolve({ iron_rules: '1. 规则甲，违者清零；2. 规则乙，若破例则反噬；3. 规则丙，否则扣寿命。', three_layers: '核心层：铁则；扩展层：江城之外；留白层：远古秘境。' }, 1);
    await user.click(await screen.findByText('采纳写入'));
    await waitFor(() => expect(worldFields().iron_rules).toContain('违者清零'), { timeout: 8000 });
    expect(worldFields().cognition).toContain('第 1 格的老稿');
  });
});
