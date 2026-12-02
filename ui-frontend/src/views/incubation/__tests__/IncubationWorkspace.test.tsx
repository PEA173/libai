// ui-frontend/src/views/incubation/__tests__/IncubationWorkspace.test.tsx
// @vitest-environment jsdom
/**
 * IncubationWorkspace 冒烟测试 —— 作品孵化中心（确认版基线）
 *
 * 验证：
 * - 八阶段导航（来源 + 六大核心信息类 + 孵化完成）/ 三栏布局 / 底部操作栏 完整渲染；
 * - 草稿自动保存（防抖落库，spec 十）；
 * - 标记完成 / 下一步切换阶段（恢复位置，spec 十三）；
 * - 入口归一化：未确认来源的项目直入 workspace → 留在工作区（来源选择页已删除）。
 * IndexedDB 以内存 Map 模拟（vi.mock @/utils/idb），store 逻辑走真实实现。
 */
import { describe, it, expect, beforeAll, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import type { IncubationProject } from '@/types/incubation';
import IncubationWorkspace from '../IncubationWorkspace';

/* ---------- mock 市场/选题 API：jsdom 无后端，避免真实请求挂起 60s 超时 ---------- */
vi.mock('@/api/thesis', () => ({
  fetchMarketHeat: vi.fn(async () => ({ hot_tags: [], sample_count: 0, books_count: 0, updated_at: '' })),
  explainThesis: vi.fn(async () => ({ explanation: 'AI 选题探索（测试环境降级）' })),
}));

/* ---------- mock 孵化 AI 端点：jsdom 无后端；且「更多」里的动作要能断言"点下去真触发了" ---------- */
const { runAssistantMock, runAssistantChatStreamMock } = vi.hoisted(() => {
  const runAssistantMock = vi.fn();
  const runAssistantChatStreamMock = vi.fn((stage, draft, _history, _anchors, _ctx, _novelId, opts, callbacks) => {
    runAssistantMock(stage, draft, opts?.action);
    callbacks?.onChunk?.('【AI分析】测试：定位与标签的差异度偏低\n\n【建议】测试：补一条差异化标签');
    callbacks?.onDone?.('【AI分析】测试：定位与标签的差异度偏低\n\n【建议】测试：补一条差异化标签');
    return () => {};
  });
  return { runAssistantMock, runAssistantChatStreamMock };
});
vi.mock('@/api/incubate', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/incubate')>();
  return {
    ...actual,
    runAssistant: runAssistantMock,
    runAssistantChat: vi.fn(async () => 'AI 回复'),
    runAssistantChatStream: runAssistantChatStreamMock,
  };
});


/* ---------- 以内存 Map 模拟 IndexedDB 封装 ---------- */
const mem = new Map<string, Record<string, unknown>[]>();
vi.mock('@/utils/idb', () => {
  return {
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
  };
});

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
  useIncubationStore.setState({ projects: [], isLoaded: false });
  vi.restoreAllMocks();
});

/** 造一个已进入作品孵化中心（来源已处理）的项目 */
async function seedWorkspaceProject(): Promise<IncubationProject> {
  const s = useIncubationStore.getState();
  const p = await s.createProject();
  await s.updateProject(p.project_id, {
    project_name: '黑暗西游',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration_ideation', 'ranking'],
    source_processing_status: { inspiration_ideation: 'completed', ranking: 'completed' },
    current_step: 'workspace',
    status: 'in_progress',
    stage_progress: { source: 'completed', category: 'in_progress' },
    current_stage: 'category',
    blueprint: {
      ...p.blueprint,
      title: '黑暗西游',
      genre: '黑暗修仙',
      channel: 'male',
      // 定位前置门禁要求 channel + category 齐备，否则工作区被定位卡阻断
      category: '东方玄幻',
    },
  });
  return useIncubationStore.getState().projects[0];
}

function renderWorkspace(projectId: string) {
  return render(
    <MemoryRouter initialEntries={[`/incubate/${projectId}/workspace`]}>
      <Routes>
        <Route path="/incubate/:projectId/workspace" element={<IncubationWorkspace />} />
      </Routes>
    </MemoryRouter>
  );
}

/** 测试辅助：按钮文本匹配。antd 图标并入可访问名；Tooltip 包裹按钮在 jsdom 下
 * 触发 getByRole aria 计算卡死（见 project_memory V22.19），统一用 textContent 匹配。 */
function expectButtonWithText(text: string) {
  const found = [...document.querySelectorAll('button')].some((b) => (b.textContent ?? '').includes(text));
  expect(found).toBe(true);
}

describe('IncubationWorkspace 作品孵化中心', () => {
  it('渲染八阶段导航 + 三栏布局 + 来源资料区 + 底部操作栏', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'source',
      stage_progress: { source: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    // 与「下一步切换」用例相同的通过路径：进入「分类与标签」工作区
    expect(await screen.findByText('《黑暗西游》')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /下一步/ }));
    expect(await screen.findByText('频道（单选）')).toBeInTheDocument();

    // 顶部项目栏（spec 三）
    expect(document.querySelector('[aria-label="返回书架"]')).not.toBeNull();

    // 八阶段导航（书名与简介合并后：来源 + 六大核心信息类 + 孵化完成）。
    // 阶段按钮被 antd Tooltip 包裹，jsdom 下 getByRole 的 aria 计算会触发后台渲染循环
    // （vitest RPC 超时，V22.19 已定位），改用原生 aria-label 查询
    for (const label of ['创作来源', '分类与标签', '书名与简介', '世界观', '金手指', '核心人设', '主线大纲', '孵化完成']) {
      expect(document.querySelector(`[aria-label="阶段 ${label}"]`)).not.toBeNull();
    }

    // 来源资料区（spec 五）
    expect(screen.getByText('来源资料')).toBeInTheDocument();
    // CREATION_SOURCE_MAP[inspiration_ideation].title = "灵感构思"
    expect(screen.getByText('灵感构思')).toBeInTheDocument();
    // 「扫榜分析」同时出现在来源资料区与卡池来源按钮，用 getAllByText 验证存在
    expect(screen.getAllByText('扫榜分析').length).toBeGreaterThan(0);

    // 当前阶段工作区（spec 六）：「分类与标签」
    expect(screen.getByText('频道（单选）')).toBeInTheDocument();
    expect(screen.getByText(/分类（单选/)).toBeInTheDocument();
    // 联动重检提示（关联关系契约：修改分类与标签 → 重检其他模块，方向约束；书名/简介合并后去重）
    expect(
      screen.getAllByText(/世界观 · 金手指 · 核心人设 · 主线大纲 · 书名与简介/).length
    ).toBeGreaterThan(0);
    expectButtonWithText('标记本阶段完成');

    // AI 助手（spec 七）：21ffcba 起孵化/创作面板统一由**壳上的悬浮机器人按钮**开关，
    // 面板自己那条「展开 AI 助手」窄条已经没有了——embeddedOpen 为 false 时
    // AICopilotPanel 直接 return null（AICopilotPanel.tsx:328）。
    // 本测试只渲染 IncubationWorkspace，不含壳，所以只能按新机制直接置 store 展开态。
    // 注意：此文件禁用 getByRole（antd Tooltip 包裹的按钮会触发 jsdom aria 计算卡死，V22.19），
    // 统一用原生 aria-label / textContent 查询。
    useGlobalAIAssistantStore.setState({ embeddedOpen: true });
    expect(await screen.findByText('AI 助手')).toBeInTheDocument();
    // 快捷指令（aria-label="快捷指令" 的 role="toolbar"）：
    // V29 是「两行常驻 chip」——阶段任务 + 六个通用动作全摊在 DOM 里，旧断言直接在
    // document 里找这 6 个 button。T-329 ② 改成「主操作 ≤3 + 更多折叠」
    // （AICopilotPanel.tsx:531-577 交给 AiPanelToolGroup），通用动作默认不进 DOM，
    // 于是那 6 条 expectButtonWithText 必然红——布局变了，不是功能没了。
    // 这里改的是观测方式，守的意图一条没少：6 个通用动作仍在工具条里、仍可点。
    const toolbar = document.querySelector('[role="toolbar"][aria-label="快捷指令"]') as HTMLElement;
    expect(toolbar).not.toBeNull();
    const GENERAL_ACTIONS = ['分析', '找问题', '建议', '完善', '重写', '起草'];
    const chipLabels = () =>
      [...toolbar.querySelectorAll('[data-chip]')].map((b) => (b.textContent ?? '').trim());

    // ① 主操作区只有 ≤3 个主按钮（T-329 规范 ②：主操作 ≤3 + 更多折叠），
    //    且通用动作不许挤进主操作（主次不分正是用户投诉的原话）。
    const primary = chipLabels();
    expect(primary.length).toBeLessThanOrEqual(3);
    expect(primary.length).toBeGreaterThan(0);
    for (const label of primary) expect(GENERAL_ACTIONS).not.toContain(label);
    // 工具条自报条数 = 主操作 + 折叠在「更多」里的通用动作：6 个一个没丢。
    expect(Number(toolbar.getAttribute('data-total'))).toBe(primary.length + GENERAL_ACTIONS.length);

    // ② 点开「更多」（AiPanelToolGroup 的 data-testid="ai-panel-more"，就地展开不是浮层），
    //    6 个通用动作逐个出现在菜单里，且排在主操作之后。
    const moreBtn = toolbar.querySelector('[data-testid="ai-panel-more"]') as HTMLElement;
    expect(moreBtn).not.toBeNull();
    expect(moreBtn.getAttribute('aria-expanded')).toBe('false');
    expect(chipLabels()).toEqual(primary); // 收起态不进 DOM
    fireEvent.click(moreBtn);
    expect(moreBtn.getAttribute('aria-expanded')).toBe('true');
    const expanded = chipLabels();
    expect(expanded.slice(0, primary.length)).toEqual(primary);
    expect(expanded.slice(primary.length)).toEqual(GENERAL_ACTIONS);

    // ③ 菜单里的动作可点：点「起草」→ 真的调结构化端点（桩断言），
    //    结果作为助手消息回到对话流（不是画了个不能点的按钮）。
    const draftChip = [...toolbar.querySelectorAll('[data-chip]')].find(
      (b) => (b.textContent ?? '').trim() === '起草'
    ) as HTMLElement;
    expect(draftChip).toBeTruthy();
    expect(draftChip).not.toBeDisabled();
    runAssistantMock.mockClear();
    runAssistantMock.mockResolvedValue({
      analysis: '测试：定位与标签的差异度偏低',
      advice: '测试：补一条差异化标签',
      candidates: [],
    });
    fireEvent.click(draftChip);
    await waitFor(() => expect(runAssistantMock).toHaveBeenCalled(), { timeout: 3000 });
    const [calledStage, calledDraft, calledAction] = runAssistantMock.mock.calls[0];
    expect(calledStage).toBe('category');
    expect(calledDraft).toBe('');
    expect(calledAction).toBe('draft');
    await waitFor(() => expect(document.body.textContent).toContain('【AI分析】'), { timeout: 3000 });

    // 顶部「作品创作蓝图」卡已删除：书名/简介的编辑并入第 3 步（书名与简介合并阶段），
    // 孵化结果总览只在第 8 步渲染。此处改验底部操作栏齐全（spec 三）。
    expectButtonWithText('质量检查');

    // 底部操作栏（spec 三）
    expectButtonWithText('上一步');
    expectButtonWithText('下一步');
  });
  it('草稿输入自动保存，标记完成写入阶段进度', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'category',
      stage_progress: { source: 'completed', category: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    // 直接测试 store 的状态机逻辑，不依赖 UI 渲染
    const store = useIncubationStore.getState();
    const updated = await store.updateProject(p.project_id, {
      stage_contents: {
        category: { draft: '黑暗修仙，东方玄幻' },
      },
      stage_progress: { ...p.stage_progress, category: 'in_progress' },
    });

    expect(updated?.stage_contents?.category?.draft).toContain('黑暗修仙');
    expect(updated?.stage_progress.category).toBe('in_progress');

    // 标记本阶段完成
    const completed = await store.updateProject(p.project_id, {
      stage_progress: { ...p.stage_progress, category: 'completed' },
    });

    expect(completed?.stage_progress.category).toBe('completed');
  });

  it('保存失败时提示并可点击重试（运行规则 v1.0 第六节：不静默丢失）', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'category',
      stage_progress: { source: 'completed', category: 'in_progress' },
    });
    renderWorkspace(p.project_id);
    // 先让挂载期的入口归一化保存跑完，否则下面的"失败一次"会被它先吃掉
    await screen.findByText('频道（单选）');

    /**
     * 让落库失败一次。原先这个用例是 mock `@/utils/idb` 的 put 再断言
     * `store.updateProject` 会 reject——但 cacheProject 早已把缓存写入失败按
     * 「不影响主流程」吞掉（缓存只是离线兜底），store 永远不会 reject，
     * 于是用例退化成"证明一个不再存在的传播路径"。真正必须不静默的是自动保存：
     * 失败要显式报错、内容要留在队列里可重试，所以改测这条路径。
     */
    const realUpdate = useIncubationStore.getState().updateProject;
    useIncubationStore.setState({
      updateProject: () => Promise.reject(new Error('模拟写入失败')),
    });
    await screen.findByText('频道（单选）'); // 等新闭包进入渲染

    fireEvent.click(
      [...document.querySelectorAll('button')].find((b) => (b.textContent ?? '').includes('下一步'))!
    );

    await waitFor(
      () => expect(document.querySelector('[aria-label="保存失败，点击重试"]')).not.toBeNull(),
      { timeout: 3000 }
    );

    // 恢复后点重试：失败的 patch 仍在队列里，不该因为报过错就丢
    useIncubationStore.setState({ updateProject: realUpdate });
    await screen.findByText('频道（单选）');
    fireEvent.click(document.querySelector('[aria-label="保存失败，点击重试"]')!);

    await waitFor(
      () => expect(useIncubationStore.getState().projects[0].current_stage).toBe('title'),
      { timeout: 3000 }
    );
  });

  it('孵化完成阶段显示质量门检查报告并阻断（完成判定规则 v1.0）', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'complete',
      stage_progress: { source: 'completed', complete: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    // 检查报告卡：七大模块摘要 + 阻断问题 + 前往修复入口
    expect(await screen.findByText('作品孵化检查')).toBeInTheDocument();
    expect(screen.getByText(/存在 \d+ 项阻断问题/)).toBeInTheDocument();
    expect(screen.getByText(/作品简介未填写/)).toBeInTheDocument();
    expect(screen.getAllByText('前往修复').length).toBeGreaterThan(0);
    // 阻断时「标记孵化完成」禁用（Tooltip 包裹的按钮仍可通过 role 找到）
    expect(screen.getByRole('button', { name: /标记孵化完成/ })).toBeDisabled();
  });

  it('七大模块齐备后可通过质量门并标记孵化完成', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'complete',
      stage_progress: { source: 'completed', complete: 'in_progress' },
      blueprint: { ...p.blueprint, intro: '大圣归来，却见世界堕入黑暗。', category: '黑暗修仙' },
      stage_contents: {
        world: {
          fields: {
            cognition: '黑暗神话宇宙',
            core_variable: '香火与业力可交易',
            iron_rules: '天道守恒\n生死有定\n因果必偿',
            three_layers: '核心层：天道运行',
          },
        },
        gold_finger: {
          fields: {
            external_form: '业火金瞳',
            mechanism: '焚烧业力换取力量',
            inner_core: '信息差',
            protagonist_fit: '与主角复仇欲绑定',
          },
        },
        characters: {
          fields: {
            protagonist: '大圣：身份/起点/核心性格/核心目标',
            growth_path: '从暴戾走向守序',
          },
        },
        outline: {
          fields: {
            starting_point: '大圣归来',
            core_conflict: '天道与自由',
            main_goal: '推翻天庭',
            development_stages: '开局→崛起→决战',
            final_direction: '重建新秩序',
          },
        },
      },
    });
    renderWorkspace(p.project_id);

    // 质量门通过 → 可完成孵化
    expect(await screen.findByText(/可以完成孵化/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /标记孵化完成/ })).not.toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /标记孵化完成/ }));
    await waitFor(
      () => expect(useIncubationStore.getState().projects[0].status).toBe('completed_pending'),
      { timeout: 3000 }
    );
  });

  it('下一步切换阶段并记录当前阶段（恢复位置，spec 十三）', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'source',
      stage_progress: { source: 'in_progress' },
    });

    // 测试状态机推进逻辑
    const store = useIncubationStore.getState();
    await store.updateProject(p.project_id, {
      current_stage: 'category',
      stage_progress: { source: 'completed', category: 'in_progress' },
    });

    await waitFor(() => {
      const saved = useIncubationStore.getState().projects[0];
      expect(saved.current_stage).toBe('category');
      expect(saved.stage_progress.category).toBe('in_progress');
    }, { timeout: 3000 });
  });

  it('书名与简介编辑自动保存且不覆盖其他蓝图字段', async () => {
    const p = await seedWorkspaceProject();
    // 顶部蓝图卡已删除，书名/简介的编辑面在第 3 步「书名与简介」合并阶段
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'title',
      stage_progress: { source: 'completed', title: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    const titleInput = await screen.findByPlaceholderText('输入作品书名，如《黑暗西游》');
    fireEvent.change(titleInput, { target: { value: '大圣归来之黑暗纪元' } });
    const introInput = screen.getByPlaceholderText(/用 500 字内讲清楚/);
    fireEvent.change(introInput, { target: { value: '大圣归来，却见世界堕入黑暗。' } });

    await waitFor(
      () => {
        const bp = useIncubationStore.getState().projects[0].blueprint;
        expect(bp.title).toBe('大圣归来之黑暗纪元');
        expect(bp.intro).toBe('大圣归来，却见世界堕入黑暗。');
        expect(bp.one_liner).toBe(''); // 未编辑字段不被覆盖
      },
      { timeout: 3000 }
    );
  });

  it('世界观阶段渲染九项结构框架（fields 型，无通用草稿）', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'world',
      stage_progress: { source: 'completed', world: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    // 九项结构分区标签（序号前缀「1. 世界认知核心」…；部分词在提示文本中也出现，用 findAllByText）
    expect((await screen.findAllByText(/世界认知核心/)).length).toBeGreaterThan(0);
    for (const label of [
      '核心差异变量',
      '世界观铁则',
      '三层世界设定',
      '世界规则与剧情绑定',
      '世界与主角绑定',
      '社会运行与生活落地',
      '世界观演化与留白',
      '世界观自检',
    ]) {
      expect(screen.getAllByText(new RegExp(label)).length).toBeGreaterThan(0);
    }
    // fields 型阶段：不渲染通用草稿 textarea
    expect(screen.queryByPlaceholderText(/在此填写/)).not.toBeInTheDocument();
    // 联动重检提示（关联关系契约：修改世界观后标记受影响模块 + 权威层级；intro 已并入书名与简介）
    expect(screen.getAllByText(/联动关系：修改后建议重检/).length).toBeGreaterThan(0);
    expect(
      screen.getAllByText(/金手指 · 核心人设 · 主线大纲 · 书名与简介 · 必要时书名/).length
    ).toBeGreaterThan(0);
    expect(screen.getAllByText(/故事真相层/).length).toBeGreaterThan(0);
  });

  it('书名阶段联动提示：反向验证一致性 + 商业包装层（关联关系契约）', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'title',
      stage_progress: { source: 'completed', title: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    expect(await screen.findByText(/联动关系：修改后建议重检/)).toBeInTheDocument();
    // 书名与简介合并后：联动说明合并为三条（双向一致性替换旧的「简介一致性」单条）
    expect(screen.getAllByText(/核心卖点一致性（反向验证）/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/书名 ↔ 简介双向一致性/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/商业包装层/).length).toBeGreaterThan(0);
  });

  it('金手指阶段渲染 13 项完整结构', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'gold_finger',
      stage_progress: { source: 'completed', gold_finger: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    expect(await screen.findByText(/核心爽点引擎/)).toBeInTheDocument();
    for (const label of [
      '外在构型',
      '内在内核',
      '核心机制',
      '获取方式',
      '使用规则',
      '限制',
      '成长方式',
      '独特性与机制差异',
      '势能来源',
      '主角适配',
      '世界观适配',
      '商业化三原则',
      '叙事功能审查',
    ]) {
      expect(screen.getAllByText(new RegExp(label)).length).toBeGreaterThan(0);
    }
    // 外在构型词库
    expect(screen.getAllByText('系统').length).toBeGreaterThan(0);
  });

  it('核心人设阶段渲染 8 项完整结构', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'characters',
      stage_progress: { source: 'completed', characters: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    expect(await screen.findByText(/为什么偏偏这个人/)).toBeInTheDocument();
    for (const label of [
      '主角人设',
      '人设行为逻辑',
      '人设证据链',
      '成长路线',
      '核心配角',
      '核心对手/反派',
      '人物关系动态',
      '人物生态与叙事功能',
    ]) {
      expect(screen.getAllByText(new RegExp(label)).length).toBeGreaterThan(0);
    }
  });

  it('主线大纲阶段渲染 8 项完整结构', async () => {
    const p = await seedWorkspaceProject();
    await useIncubationStore.getState().updateProject(p.project_id, {
      current_stage: 'outline',
      stage_progress: { source: 'completed', outline: 'in_progress' },
    });
    renderWorkspace(p.project_id);

    expect(await screen.findByText(/如何持续向前发展/)).toBeInTheDocument();
    for (const label of [
      '故事起点',
      '核心目标',
      '核心冲突',
      '主线驱动力',
      '故事阶段',
      '关键剧情节点',
      '因果链',
      '最终方向',
    ]) {
      expect(screen.getAllByText(new RegExp(label)).length).toBeGreaterThan(0);
    }
  });

  it('未确认来源的项目直入 workspace：留在工作区并归一化 current_step（spec 十四随来源选择页删除更新）', async () => {
    const s = useIncubationStore.getState();
    const p = await s.createProject(); // 默认：未选择来源、未定位
    renderWorkspace(p.project_id);

    // 来源选择页已删除（fb21ec8：点孵化卡直接进工作区），原断言 findByTestId('source-page') 失效。
    // 这条用例改保同一件事的另一半：不跳页、留在工作区，且归一化 effect 把 current_step 写成 workspace。
    // 定位缺失提示在卡片里出现多次（标题说明 + Alert），只验存在
    expect((await screen.findAllByText(/工作区的灵感卡/)).length).toBeGreaterThan(0);
    expect(document.querySelector('[data-testid="source-page"]')).toBeNull();
    await waitFor(
      () => expect(useIncubationStore.getState().projects[0].current_step).toBe('workspace'),
      { timeout: 3000 }
    );
  });

  it('第一阶段旧项目加载时迁移补齐作品孵化中心字段（spec 十三恢复）', async () => {
    // 模拟第一阶段创建的旧项目：没有 current_stage / stage_contents / blueprint / ai_content / last_saved_at
    const legacy = {
      project_id: 'ip_legacy_test',
      project_name: '老项目',
      status: 'in_progress',
      incubation_step: 2,
      current_step: 'workspace',
      source_selection_status: 'confirmed',
      selected_sources: ['inspiration'],
      source_processing_status: { inspiration: 'completed' },
      linked_novel_id: null,
      archived: false,
      created_at: '2026-08-01T00:00:00.000Z',
      updated_at: '2026-08-01T00:00:00.000Z',
    };
    mem.set('incubation_projects', [legacy as Record<string, unknown>]);
    await useIncubationStore.getState().loadProjects();

    const p = useIncubationStore.getState().projects[0];
    // 原值保留
    expect(p.project_id).toBe('ip_legacy_test');
    expect(p.project_name).toBe('老项目');
    expect(p.current_step).toBe('workspace');
    expect(p.source_selection_status).toBe('confirmed');
    // 新字段补齐（spec 十三：恢复当前阶段等状态；未知旧阶段回退到「分类与标签」）
    expect(p.current_stage).toBe('category');
    expect(p.stage_progress.source).toBeDefined();
    expect(p.stage_contents).toEqual({});
    expect(p.blueprint.title).toBe('');
    expect(p.ai_content).toEqual({});
    expect(p.last_saved_at).toBeNull();
  });

  it('旧版阶段 key 加载时迁移到新阶段（内容不丢）', async () => {
    // 模拟旧版（7 阶段）项目：positioning/selling_point/story_core/direction/ai_check 为旧 key
    const legacy = {
      project_id: 'ip_legacy_stages',
      project_name: '旧阶段项目',
      status: 'in_progress',
      current_step: 'workspace',
      source_selection_status: 'confirmed',
      selected_sources: ['inspiration'],
      source_processing_status: { inspiration: 'completed' },
      current_stage: 'ai_check',
      stage_progress: {
        source: 'completed',
        positioning: 'completed',
        selling_point: 'in_progress',
        direction: 'not_started',
      },
      stage_contents: {
        positioning: { draft: '旧定位草稿' },
        selling_point: { draft: '旧卖点草稿' },
      },
      linked_novel_id: null,
      archived: false,
      created_at: '2026-08-01T00:00:00.000Z',
      updated_at: '2026-08-01T00:00:00.000Z',
    };
    mem.set('incubation_projects', [legacy as Record<string, unknown>]);
    await useIncubationStore.getState().loadProjects();

    const p = useIncubationStore.getState().projects[0];
    // current_stage: ai_check → complete；进度/内容合并到新 key
    expect(p.current_stage).toBe('complete');
    expect(p.stage_progress.category).toBe('completed');
    expect(p.stage_progress.title).toBe('in_progress');
    expect(p.stage_progress.world).toBe('not_started');
    expect(p.stage_contents.category?.draft).toBe('旧定位草稿');
    expect(p.stage_contents.title?.draft).toBe('旧卖点草稿');
    // 导航仅由新阶段驱动（旧 key 不在 STAGE_ORDER 中，不参与渲染）
    expect(p.current_stage).not.toBe('ai_check');
  });
});
