/**
 * 融合工作台 V2 统一状态管理（Fusion Workspace Store）
 *
 * 这是融合领域唯一入口 store（旧 useInspirationCartStore / useGeneBlockStore
 * 不再作为创作主流程，仅保留历史迁移兼容）。
 *
 * 核心原则：
 * 1. AI 永远只生成建议（draft）；作者「采用/确认」后才成为正式 Blueprint（adopted）。
 * 2. 所有中间结果自动保存（debounce 防抖），刷新后恢复，离开再回来「继续上次融合」。
 * 3. 融合输入是 assets[]，不是整本书。
 * 4. AI 失败不丢数据：session/资产/作者编辑内容保留，可手工完成。
 */
import { create } from 'zustand';
import { message } from 'antd';
import {
  type FusionAsset,
  type FusionAssetPayload,
  type FusionSession,
  type FusionBlueprint,
  type FusionVersion,
  type FusionRecipe,
  type FusionDecision,
  type FusionProposal,
  createFusionSession as apiCreateSession,
  listFusionSessions as apiListSessions,
  getFusionSession as apiGetSession,
  updateFusionSession as apiUpdateSession,
  deleteFusionSession as apiDeleteSession,
  addFusionAsset as apiAddAsset,
  updateFusionAsset as apiUpdateAsset,
  deleteFusionAsset as apiDeleteAsset,
  generateFusionBlueprint as apiGenerate,
  streamFusionGenerate,
  type FusionStreamEvent,
  listFusionBlueprints as apiListBlueprints,
  updateFusionBlueprint as apiUpdateBlueprint,
  adoptFusionBlueprint as apiAdopt,
  createFusionVersion as apiCreateVersion,
  listFusionVersions as apiListVersions,
  restoreFusionVersion as apiRestoreVersion,
  proposeFusionDecisions as apiPropose,
  appendFusionDecision as apiDecide,
  runOriginalityCheck as apiOriginalityCheck,
  incubateFusionBlueprint as apiIncubate,
  materializeFusionBlueprint as apiMaterialize,
  getFusionChatStage as apiGetChatStage,
  type FusionChatStage,
} from '@/api/fusion';

/** 保存状态（顶部栏展示：● 已保存 / ● 正在保存 / ● 保存失败，点击重试） */
export type SaveStatus = 'saved' | 'saving' | 'error';

/** 一次生成的运行状态（idle = 没有在跑） */
export type FusionRunStatus = 'idle' | 'running' | 'done' | 'error';
/** 单个步骤状态：running = 这一刻真在做 / done / error */
export type FusionRunStepState = 'running' | 'done' | 'error';

/**
 * 一个真实步骤。
 *
 * 只由后端 stage 事件产生（key/label/detail/at 全部来自事件），前端不自造阶段名。
 * detail 里是可核对的事实（assets/chars/elapsed_ms/modules…）。
 */
export interface FusionRunStep {
  key: string;
  label: string;
  detail: Record<string, unknown>;
  /** 后端事件时间戳（相对流开始的毫秒） */
  at: number;
  state: FusionRunStepState;
}

export interface FusionRun {
  runId: string;
  sessionId: string;
  status: FusionRunStatus;
  steps: FusionRunStep[];
  /** 真实墙钟起点：组件卸载后重新挂载据此把计时接上 */
  startedAt: number;
  elapsedMs: number;
  error: string;
}

const IDLE_RUN: FusionRun = {
  runId: '',
  sessionId: '',
  status: 'idle',
  steps: [],
  startedAt: 0,
  elapsedMs: 0,
  error: '',
};

interface FusionState {
  // 会话列表（入口页「继续上次融合」）
  sessions: FusionSession[];
  sessionsLoaded: boolean;
  // 当前会话
  session: FusionSession | null;
  // 当前方案（当前版本）
  blueprint: FusionBlueprint | null;
  /** AI 聊天熔炼阶段（页签联动：聊天走完方向/候选/扩写，页签同步显示，不再零状态） */
  chatStage: FusionChatStage | null;
  loadChatStage: () => Promise<void>;
  blueprints: FusionBlueprint[];
  versions: FusionVersion[];
  // 状态
  loading: boolean;
  generating: boolean;
  /** 讨论阶段：AI 刚给出的融合主张（逐条等作者拍板） */
  proposals: FusionProposal[];
  proposing: boolean;
  originalityChecking: boolean;
  adopting: boolean;
  saveStatus: SaveStatus;
  saveErrorMsg: string;
  // 自动保存防抖句柄
  _saveTimer: ReturnType<typeof setTimeout> | null;
  // 待提交的方案字段补丁（作者编辑后 debounce 统一落库）
  _pendingBpPatch: Partial<FusionBlueprint> | null;

  // ===== 会话 =====
  loadSessions: () => Promise<void>;
  createSession: (
    name?: string,
    initialAssets?: FusionAssetPayload[],
    extra?: { skill_id?: string; skill_title?: string },
  ) => Promise<FusionSession | null>;
  openSession: (sessionId: string) => Promise<FusionSession | null>;
  closeSession: () => void;
  renameSession: (name: string) => Promise<void>;
  /** 工作台内切换/清空挂载的创作 Skill（持久化到会话） */
  setSessionSkill: (skillId: string, skillTitle?: string) => Promise<boolean>;
  deleteSession: (sessionId: string) => Promise<boolean>;

  // ===== 资产 =====
  addAsset: (payload: FusionAssetPayload) => Promise<{ asset: FusionAsset | null; duplicate: boolean }>;
  updateAsset: (assetId: string, patch: Partial<Omit<FusionAssetPayload, 'source_type'>>) => Promise<void>;
  removeAsset: (assetId: string) => Promise<void>;
  toggleAssetSelected: (assetId: string, selected: boolean) => Promise<void>;

  // ===== 讨论 / 拍板 =====
  propose: (need?: string, operator?: string) => Promise<FusionProposal[]>;
  decide: (decision: Omit<FusionDecision, 'by' | 'at'>) => Promise<FusionDecision[]>;

  // ===== 生成 / 方案 =====
  generate: (recipe: FusionRecipe) => Promise<FusionBlueprint | null>;
  /** 流式生成（真实步骤面板的数据源；请求由模块作用域持有，不随组件卸载中断） */
  generateStream: (recipe: FusionRecipe) => Promise<FusionBlueprint | null>;
  /** 显式中止本次生成（关闭应用/点「中止」= 真的断流，不是假装停止） */
  abortRun: () => void;
  /** 收起为悬浮状态条 / 展开回面板 */
  setRunMinimized: (minimized: boolean) => void;
  resetRun: () => void;
  updateBlueprintFields: (patch: Partial<FusionBlueprint>) => Promise<void>;
  adopt: (blueprintId?: string) => Promise<FusionBlueprint | null>;

  // ===== 版本 =====
  loadVersions: () => Promise<void>;
  saveVersion: () => Promise<FusionVersion | null>;
  restoreVersion: (versionId: string) => Promise<FusionBlueprint | null>;

  // ===== 原创检查 =====
  runOriginality: (blueprintId?: string) => Promise<Record<string, unknown> | null>;

  // ===== 孵化写回 =====
  incubate: (projectId: string, projectName?: string) => Promise<FusionBlueprint | null>;
  materialize: (title?: string) => Promise<{ novel_id: string; title: string; idempotent: boolean } | null>;

  // ===== 生成运行态（真实进度） =====
  run: FusionRun;
  runMinimized: boolean;

  // ===== 自动保存 =====
  scheduleSave: () => void;
  flushSave: () => Promise<void>;
}

/* ===== 流式生成的模块作用域持有者 =====
 *
 * 这两行是整个「后台继续跑」的地基：AbortController 存在模块里，不在任何组件里。
 * 组件卸载（最小化到悬浮条、切到别的 Tab、关掉内嵌抽屉）不会 abort 请求；
 * 只有 abortRun()（用户点「中止」）才 abort；关闭应用 = 浏览器断 socket，服务端据此跳过落库。
 */
let runAbortController: AbortController | null = null;
let runTicker: ReturnType<typeof setInterval> | null = null;

function stopRunTicker(): void {
  if (runTicker) {
    clearInterval(runTicker);
    runTicker = null;
  }
}

/** 计时只做「当前墙钟 − startedAt」，不造阶段、不写死百分比 */
function startRunTicker(): void {
  stopRunTicker();
  runTicker = setInterval(() => {
    const { run } = useFusionStore.getState();
    if (run.status !== 'running') {
      stopRunTicker();
      return;
    }
    useFusionStore.setState({ run: { ...run, elapsedMs: Date.now() - run.startedAt } });
  }, 200);
  (runTicker as unknown as { unref?: () => void }).unref?.();
}

/** 把一条后端 stage 事件并进当前 run（同 key 覆盖：running → done/error） */
function applyStreamEvent(runId: string, evt: FusionStreamEvent): void {
  if (evt.type !== 'stage') return;
  const state = useFusionStore.getState();
  if (state.run.runId !== runId || state.run.status !== 'running') return;
  const step: FusionRunStep = {
    key: evt.key,
    label: evt.label || evt.key,
    detail: evt.detail ?? {},
    at: Number(evt.at) || 0,
    state: evt.state === 'error' ? 'error' : evt.state === 'done' ? 'done' : 'running',
  };
  const idx = state.run.steps.findIndex((s) => s.key === step.key);
  const steps = idx >= 0
    ? state.run.steps.map((s, i) => (i === idx ? step : s))
    : [...state.run.steps, step];
  useFusionStore.setState({ run: { ...state.run, steps } });
}

/** 会话里的资产 → 接口载荷（含作者改造版本） */
function toAssetPayload(assets: FusionAsset[]): FusionAssetPayload[] {
  return assets.map((a) => ({
    source_inspiration_id: a.source_inspiration_id,
    source_type: a.source_type,
    source_work_id: a.source_work_id,
    source_work_title: a.source_work_title,
    asset_type: a.asset_type,
    title: a.title,
    content: a.content,
    source_excerpt: a.source_excerpt,
    source_ref: a.source_ref,
    benchmark_field: a.benchmark_field,
    selected: true,
    modified_content: a.modified_content,
  }));
}

const AUTOSAVE_DEBOUNCE_MS = 1500;

export const useFusionStore = create<FusionState>((set, get) => ({
  sessions: [],
  sessionsLoaded: false,
  session: null,
  blueprint: null,
  chatStage: null,
  blueprints: [],
  versions: [],
  loading: false,
  generating: false,
  proposals: [],
  proposing: false,
  originalityChecking: false,
  adopting: false,
  saveStatus: 'saved',
  saveErrorMsg: '',
  _saveTimer: null,
  _pendingBpPatch: null,
  run: { ...IDLE_RUN },
  runMinimized: false,

  // ===== 会话 =====

  loadSessions: async () => {
    try {
      const sessions = await apiListSessions();
      set({ sessions, sessionsLoaded: true });
    } catch (err) {
      console.error('[融合工作台] 会话列表加载失败:', err);
      set({ sessionsLoaded: true });
    }
  },

  createSession: async (name, initialAssets, extra) => {
    set({ loading: true });
    try {
      const session = await apiCreateSession({
        name: name || '新建方案',
        initial_assets: initialAssets ?? [],
        ...(extra?.skill_id ? { skill_id: extra.skill_id, skill_title: extra.skill_title || '' } : {}),
      });
      set({ session, sessionsLoaded: false });
      await get().loadSessions();
      return session;
    } catch (err) {
      console.error('[融合工作台] 创建会话失败:', err);
      message.error('创建方案失败');
      return null;
    } finally {
      set({ loading: false });
    }
  },

  openSession: async (sessionId) => {
    set({ loading: true });
    try {
      const session = await apiGetSession(sessionId);
      const blueprints = await apiListBlueprints(sessionId);
      const versions = await apiListVersions(sessionId);
      const currentBpId = session?.current_blueprint_id;
      const blueprint = blueprints.find((b) => b.id === currentBpId) || blueprints[blueprints.length - 1] || null;
      set({
        session,
        blueprints,
        versions,
        blueprint,
        proposals: [],
        chatStage: null,
        saveStatus: 'saved',
      });
      void get().loadChatStage();
      // 切到另一个会话：上一次「已经结束」的生成记录不属于当前视图。
      // 还在跑的保留——它确实在跑，收起成状态条才是实话。
      const prevRun = get().run;
      if (prevRun.status === 'done' || prevRun.status === 'error') get().resetRun();
      return session;
    } catch (err) {
      console.error('[融合工作台] 打开会话失败:', err);
      message.error('打开方案失败');
      return null;
    } finally {
      set({ loading: false });
    }
  },

  closeSession: () => {
    if (get()._saveTimer) {
      clearTimeout(get()._saveTimer!);
    }
    set({ session: null, blueprint: null, chatStage: null, blueprints: [], versions: [], proposals: [], saveStatus: 'saved' });
  },

  loadChatStage: async () => {
    const sid = get().session?.id;
    if (!sid) return;
    const stage = await apiGetChatStage(sid);
    // 会话已切换时丢弃旧回包，不串话
    if (stage && get().session?.id === sid) set({ chatStage: stage });
  },

  deleteSession: async (sessionId) => {
    try {
      const ok = await apiDeleteSession(sessionId);
      if (ok) {
        set((state) => ({
          sessions: state.sessions.filter((s) => s.id !== sessionId),
          ...(state.session?.id === sessionId
            ? { session: null, blueprint: null, chatStage: null, blueprints: [], versions: [], proposals: [] }
            : {}),
        }));
        message.success('已删除方案记录');
      }
      return ok;
    } catch (e) {
      console.warn('[useFusionStore] deleteSession failed:', e);
      message.error('删除失败，请稍后重试');
      return false;
    }
  },

  renameSession: async (name) => {
    const { session } = get();
    if (!session) return;
    try {
      const updated = await apiUpdateSession(session.id, { name });
      set({ session: updated });
    } catch (err) {
      console.error('[融合工作台] 重命名失败:', err);
    }
  },

  setSessionSkill: async (skillId, skillTitle) => {
    const { session } = get();
    if (!session) return false;
    const nextId = String(skillId || '').trim();
    const nextTitle = nextId ? String(skillTitle || nextId).trim() : '';
    try {
      const updated = await apiUpdateSession(session.id, {
        skill_id: nextId,
        skill_title: nextTitle,
      });
      set((state) => {
        if (!state.session || state.session.id !== session.id) return {};
        return {
          session: {
            ...state.session,
            skill_id: updated?.skill_id ?? nextId,
            skill_title: updated?.skill_title ?? nextTitle,
          },
        };
      });
      return true;
    } catch (err) {
      console.error('[融合工作台] 保存挂载 Skill 失败:', err);
      return false;
    }
  },

  // ===== 资产 =====

  addAsset: async (payload) => {
    const { session } = get();
    if (!session) {
      message.warning('请先新建一个方案');
      return { asset: null, duplicate: false };
    }
    // 本地幂等预检：同一 session 已有「同来源灵感 + 同对标字段 + 同资产类型」→ 不重复添加
    if (payload.source_inspiration_id) {
      const exists = session.assets.find(
        (a) =>
          a.source_inspiration_id === payload.source_inspiration_id &&
          (a.benchmark_field || '') === (payload.benchmark_field || '') &&
          a.asset_type === payload.asset_type
      );
      if (exists) return { asset: exists, duplicate: true };
    }
    try {
      const { asset, duplicate } = await apiAddAsset(session.id, payload);
      if (!asset) {
        message.error('添加资产失败');
        return { asset: null, duplicate: false };
      }
      set({
        session: {
          ...session,
          assets: [...session.assets, asset],
          saved_at: asset.created_at,
        },
      });
      get().scheduleSave();
      return { asset, duplicate };
    } catch (err) {
      console.error('[融合工作台] 添加资产失败:', err);
      message.error('添加资产失败');
      return { asset: null, duplicate: false };
    }
  },

  updateAsset: async (assetId, patch) => {
    const { session } = get();
    if (!session) return;
    // 乐观更新
    const prevAssets = session.assets;
    set({
      session: {
        ...session,
        assets: prevAssets.map((a) => (a.id === assetId ? { ...a, ...patch } as FusionAsset : a)),
      },
    });
    try {
      await apiUpdateAsset(session.id, assetId, patch);
      get().scheduleSave();
    } catch (err) {
      console.error('[融合工作台] 更新资产失败，回滚:', err);
      set({ session: { ...session, assets: prevAssets } });
      message.error('更新资产失败');
    }
  },

  removeAsset: async (assetId) => {
    const { session } = get();
    if (!session) return;
    const prevAssets = session.assets;
    set({ session: { ...session, assets: prevAssets.filter((a) => a.id !== assetId) } });
    try {
      await apiDeleteAsset(session.id, assetId);
      get().scheduleSave();
    } catch (err) {
      console.error('[融合工作台] 删除资产失败，回滚:', err);
      set({ session: { ...session, assets: prevAssets } });
      message.error('删除资产失败');
    }
  },

  toggleAssetSelected: async (assetId, selected) => {
    await get().updateAsset(assetId, { selected });
  },

  // ===== 讨论 / 拍板 =====

  propose: async (need, operator) => {
    const { session } = get();
    if (!session) {
      message.warning('请先新建一个方案');
      return [];
    }
    const selectedAssets = session.assets.filter((a) => a.selected);
    if (selectedAssets.length === 0) {
      message.warning('请先勾选要用的参考书或素材卡');
      return [];
    }
    set({ proposing: true });
    try {
      const assetsPayload: FusionAssetPayload[] = selectedAssets.map((a) => ({
        source_inspiration_id: a.source_inspiration_id,
        source_type: a.source_type,
        source_work_id: a.source_work_id,
        source_work_title: a.source_work_title,
        asset_type: a.asset_type,
        title: a.title,
        content: a.content,
        source_excerpt: a.source_excerpt,
        source_ref: a.source_ref,
        benchmark_field: a.benchmark_field,
        selected: true,
        modified_content: a.modified_content,
      }));
      const res = await apiPropose(session.id, {
        assets: assetsPayload,
        need: need ?? '',
        operator: operator ?? '',
      });
      set({ proposals: res.proposals });
      if (!res.ai_available) {
        message.warning('AI 暂不可用，没能给出融合主张，请稍后重试');
        return [];
      }
      if (res.proposals.length === 0) {
        message.warning('AI 没有给出可用主张，请补充你的诉求后重试');
      }
      return res.proposals;
    } catch (err) {
      console.error('[融合工作台] 融合主张获取失败:', err);
      message.error('获取融合主张失败，请稍后再试');
      return [];
    } finally {
      set({ proposing: false });
    }
  },

  decide: async (decision) => {
    const { session } = get();
    if (!session) return [];
    try {
      const decisions = await apiDecide(session.id, decision);
      set({ session: { ...session, decisions } });
      return decisions;
    } catch (err) {
      console.error('[融合工作台] 拍板记录失败:', err);
      message.error('保存拍板记录失败，请稍后再试');
      return get().session?.decisions ?? [];
    }
  },

  // ===== 生成 / 方案 =====

  generate: async (recipe) => {
    const { session } = get();
    if (!session) {
      message.warning('请先新建一个方案');
      return null;
    }
    const selectedAssets = session.assets.filter((a) => a.selected);
    if (selectedAssets.length === 0) {
      message.warning('请至少选择一项创作资产');
      return null;
    }
    set({ generating: true });
    try {
      // 同步最新选中资产（含作者改造版本）
      const assetsPayload: FusionAssetPayload[] = selectedAssets.map((a) => ({
        source_inspiration_id: a.source_inspiration_id,
        source_type: a.source_type,
        source_work_id: a.source_work_id,
        source_work_title: a.source_work_title,
        asset_type: a.asset_type,
        title: a.title,
        content: a.content,
        source_excerpt: a.source_excerpt,
        source_ref: a.source_ref,
        benchmark_field: a.benchmark_field,
        selected: true,
        modified_content: a.modified_content,
      }));
      // 拍板决策随生成下发：后端把它当硬约束（含被否决项），不再有任何书级占比
      const recipeWithDecisions: FusionRecipe = {
        ...recipe,
        decisions: recipe.decisions ?? session.decisions ?? [],
      };
      const res = await apiGenerate(session.id, { assets: assetsPayload, recipe: recipeWithDecisions });
      const bp = res.blueprint;
      if (!bp) {
        message.error('生成失败');
        return null;
      }
      set({
        blueprint: bp,
        blueprints: [...get().blueprints, bp],
      });
      // 更新会话 current_blueprint_id
      try {
        const updated = await apiUpdateSession(session.id, { current_blueprint_id: bp.id });
        set({ session: updated });
      } catch { /* 会话指针更新失败不影响方案展示 */ }
      if (!res.ai_available) {
        message.warning('AI 暂不可用：已保留你的资产与内容，可稍后重新生成或手动编辑方案');
      } else {
        message.success('方案已生成（AI 草稿，可继续改）');
      }
      return bp;
    } catch (err) {
      console.error('[融合工作台] 生成失败:', err);
      message.error('生成失败，请稍后重试');
      return null;
    } finally {
      set({ generating: false });
    }
  },

  /**
   * 流式生成：真实进度的唯一来源。
   *
   * 为什么请求放在 store（模块作用域）而不是组件里：组件的 effect/cleanup 一卸载就会
   * abort fetch，那样「最小化到后台继续跑」就是假的。这里 AbortController 由模块变量持有，
   * 组件卸载（最小化 / 切页 / 内嵌抽屉关闭）根本不碰它——只有 abortRun() 才 abort。
   */
  generateStream: async (recipe) => {
    const { session } = get();
    if (!session) {
      message.warning('请先新建一个方案');
      return null;
    }
    if (get().run.status === 'running') {
      message.warning('正在生成中，请等这一步结束');
      return null;
    }
    const selectedAssets = session.assets.filter((a) => a.selected);
    if (selectedAssets.length === 0) {
      message.warning('请至少选择一项创作资产');
      return null;
    }
    const assetsPayload = toAssetPayload(selectedAssets);
    const recipeWithDecisions: FusionRecipe = {
      ...recipe,
      decisions: recipe.decisions ?? session.decisions ?? [],
    };
    const runId = `frun_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
    const controller = new AbortController();
    runAbortController = controller;
    const startedAt = Date.now();
    set({
      generating: true,
      runMinimized: false,
      run: {
        runId,
        sessionId: session.id,
        status: 'running',
        steps: [],
        startedAt,
        elapsedMs: 0,
        error: '',
      },
    });
    startRunTicker();
    try {
      const res = await streamFusionGenerate(
        session.id,
        { assets: assetsPayload, recipe: recipeWithDecisions },
        { signal: controller.signal, onEvent: (evt) => applyStreamEvent(runId, evt) },
      );
      const bp = res.blueprint;
      const elapsedMs = Date.now() - startedAt;
      if (!bp) {
        const msg = 'AI 未返回可用方案，请稍后再试';
        set({ run: { ...get().run, status: 'error', elapsedMs, error: msg } });
        message.error(msg);
        return null;
      }
      set({
        blueprint: bp,
        blueprints: [...get().blueprints, bp],
        run: { ...get().run, status: 'done', elapsedMs, error: '' },
      });
      try {
        const updated = await apiUpdateSession(session.id, { current_blueprint_id: bp.id });
        set({ session: updated });
      } catch (err) {
        console.warn('[融合工作台] 会话指针更新失败，不影响方案展示:', err);
      }
      if (!res.ai_available) {
        message.warning('AI 暂不可用：已保留你的资产与内容，可稍后重新生成或手动编辑方案');
      } else {
        message.success('方案已生成（AI 草稿，可继续改）');
      }
      return bp;
    } catch (err) {
      // AbortError 在浏览器里是 DOMException（不是 Error 实例），这里以 signal 为准最稳
      const errName = (err as { name?: string } | null)?.name;
      const aborted = controller.signal.aborted || errName === 'AbortError';
      const msg = aborted
        ? '已中止生成'
        : err instanceof Error && err.message
          ? err.message
          : '生成失败，请稍后再试';
      set({
        run: { ...get().run, status: 'error', elapsedMs: Date.now() - startedAt, error: msg },
      });
      if (!aborted) {
        console.error('[融合工作台] 流式生成失败:', err);
        message.error('生成失败，请稍后再试');
      }
      return null;
    } finally {
      stopRunTicker();
      if (runAbortController === controller) runAbortController = null;
      set({ generating: false });
    }
  },

  abortRun: () => {
    const { run } = get();
    if (run.status !== 'running') return;
    runAbortController?.abort();
    stopRunTicker();
    set({
      generating: false,
      run: { ...run, status: 'error', elapsedMs: Date.now() - run.startedAt, error: '已中止生成' },
    });
  },

  setRunMinimized: (minimized) => set({ runMinimized: minimized }),

  resetRun: () => {
    stopRunTicker();
    set({ run: { ...IDLE_RUN }, runMinimized: false });
  },

  updateBlueprintFields: async (patch) => {
    const { blueprint, _pendingBpPatch } = get();
    if (!blueprint) return;
    set({ blueprint: { ...blueprint, ...patch } });
    // 累积待提交补丁（debounce 后由 flushSave 统一落库）
    set({ _pendingBpPatch: { ...(_pendingBpPatch ?? {}), ...patch } });
    get().scheduleSave();
  },

  adopt: async (blueprintId) => {
    const { session, blueprint } = get();
    if (!session) return null;
    // 逐模块采用门禁（与后端 409 同口径）：有内容未逐项采用的模块
    // 不许被整体固化冒充已确认
    if (blueprint) {
      const confirmed = new Set(
        ((blueprint.traceability?.confirmed_modules as string[] | undefined) ?? []),
      );
      const moduleKeys = ['positioning','target_reader','selling_points','story_core','worldview','characters','main_conflict','plot_framework','opening_hook','pleasure_mechanism','rhythm','commercial_strategy','writing_rules'] as const;
      const missing = moduleKeys.filter(
        (k) => String(blueprint[k] || '').trim() && !confirmed.has(k),
      );
      if (missing.length > 0) {
        message.warning(`还有 ${missing.length} 个模块未逐项采用，请逐项采用/修改/丢弃后再确认固化`);
        return null;
      }
    }
    set({ adopting: true });
    try {
      const res = await apiAdopt(session.id, blueprintId || get().blueprint?.id);
      set({ blueprint: res.blueprint, saveStatus: 'saved' });
      await get().loadVersions();
      message.success(`方案已确认，版本 ${res.version?.version || ''} 已固化`);
      return res.blueprint;
    } catch (err: any) {
      console.error('[融合工作台] 确认采用失败:', err);
      message.error(err?.response?.data?.detail || '确认采用失败');
      return null;
    } finally {
      set({ adopting: false });
    }
  },

  // ===== 版本 =====

  loadVersions: async () => {
    const { session } = get();
    if (!session) return;
    try {
      const versions = await apiListVersions(session.id);
      set({ versions });
    } catch (err) {
      console.error('[融合工作台] 版本加载失败:', err);
    }
  },

  saveVersion: async () => {
    const { session, blueprint } = get();
    if (!session || !blueprint) {
      message.warning('请先生成融合方案');
      return null;
    }
    try {
      const version = await apiCreateVersion(session.id);
      await get().loadVersions();
      message.success(`版本 ${version.version} 已保存`);
      return version;
    } catch (err) {
      console.error('[融合工作台] 版本保存失败:', err);
      message.error('版本保存失败');
      return null;
    }
  },

  restoreVersion: async (versionId) => {
    const { session } = get();
    if (!session) return null;
    try {
      const bp = await apiRestoreVersion(session.id, versionId);
      // 恢复会补充版本资产回素材池 + 切换当前方案 → 重新拉取会话刷新素材池
      const fresh = await apiGetSession(session.id);
      set({ session: fresh, blueprint: bp, blueprints: [...get().blueprints, bp] });
      message.success('已恢复到新草稿方案（含版本资产，原版本未覆盖）');
      return bp;
    } catch (err) {
      console.error('[融合工作台] 版本恢复失败:', err);
      message.error('版本恢复失败');
      return null;
    }
  },

  // ===== 原创检查 =====

  runOriginality: async (blueprintId) => {
    const { blueprint } = get();
    const bpId = blueprintId || blueprint?.id;
    if (!bpId) {
      message.warning('请先生成融合方案');
      return null;
    }
    set({ originalityChecking: true });
    try {
      const report = await apiOriginalityCheck(bpId);
      set({ blueprint: { ...get().blueprint!, originality_report: report } });
      return report;
    } catch (err) {
      console.error('[融合工作台] 原创检查失败:', err);
      message.error('原创检查失败');
      return null;
    } finally {
      set({ originalityChecking: false });
    }
  },

  // ===== 孵化写回 =====

  incubate: async (projectId, projectName) => {
    const { blueprint } = get();
    if (!blueprint) {
      message.warning('请先生成融合方案');
      return null;
    }
    try {
      const res = await apiIncubate(blueprint.id, { project_id: projectId, project_name: projectName });
      set({ blueprint: res.blueprint });
      return res.blueprint;
    } catch (err) {
      console.error('[融合工作台] 进入孵化失败:', err);
      message.error('进入孵化失败');
      return null;
    }
  },

  materialize: async (title) => {
    const { blueprint } = get();
    if (!blueprint) {
      message.warning('请先生成融合方案');
      return null;
    }
    try {
      const res = await apiMaterialize(blueprint.id, title);
      if (!res.novel_id) {
        message.error('落书失败：后端未返回作品 id');
        return null;
      }
      message.success(res.idempotent ? '这本书已经落地过，直接打开' : '已落地为正式作品');
      return res;
    } catch (err: any) {
      console.error('[融合工作台] 落地成书失败:', err);
      message.error(err?.message ? `落地失败：${err.message}` : '落地失败');
      return null;
    }
  },

  // ===== 自动保存 =====

  scheduleSave: () => {
    const { _saveTimer } = get();
    if (_saveTimer) {
      clearTimeout(_saveTimer);
    }
    set({ saveStatus: 'saving' });
    const timer = setTimeout(() => {
      void get().flushSave();
    }, AUTOSAVE_DEBOUNCE_MS);
    set({ _saveTimer: timer });
  },

  flushSave: async () => {
    const { session, blueprint, _saveTimer, _pendingBpPatch } = get();
    if (_saveTimer) {
      clearTimeout(_saveTimer);
      set({ _saveTimer: null });
    }
    if (!session) {
      set({ saveStatus: 'saved' });
      return;
    }
    try {
      // 1. 提交方案字段补丁（作者编辑内容 = 当前真值）
      if (_pendingBpPatch && blueprint) {
        const updated = await apiUpdateBlueprint(blueprint.id, _pendingBpPatch);
        if (updated) {
          set({ blueprint: updated, _pendingBpPatch: null });
        }
      }
      // 2. 保存会话状态（含当前方案指针，保证「刷新后恢复」）
      const draft = blueprint
        ? JSON.stringify({ blueprint_id: blueprint.id, version: blueprint.version, saved_at: new Date().toISOString() })
        : '';
      await apiUpdateSession(session.id, { current_draft: draft });
      set({ saveStatus: 'saved' });
    } catch (err) {
      console.error('[融合工作台] 自动保存失败:', err);
      set({ saveStatus: 'error', saveErrorMsg: '保存失败，点击重试' });
    }
  },
}));
