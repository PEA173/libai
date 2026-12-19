/**
 * 作品孵化项目 Store
 *
 * 承载「书架 → 新建孵化项目 → 选择创作来源 → 作品孵化中心」的完整数据模型。
 *
 * 持久化架构（V26 方案 A：后端 SQLite 为唯一数据源，跨浏览器/跨页面同步）：
 * - 所有写操作：先写 IndexedDB 缓存（离线兜底 + 快速落盘），再推送后端 /incubate/sync/*；
 *   推送失败进入脏队列，由 4 秒轮询自动重推（后端恢复后自动补齐，不丢数据）。
 * - 所有页面每 4 秒轮询全局版本号，变化即全量拉取——任何浏览器/页面改动都实时同步。
 * - 首次接通后端且后端为空时，一次性把本地 IndexedDB 的既有项目迁移上后端（localStorage
 *   标志防重复迁移，避免「后端被清空 → 旧缓存复活」的回灌事故）。
 * - 后端不可达时自动降级为原 IndexedDB 本地模式（loadError 语义保留）。
 *
 * 冲突策略：字段级合并（_field_ts 逐叶子比时间 + _sync_rev CAS，见 utils/incubationGate）。
 * 不同阶段/不同格子的并发编辑互不覆盖；同一叶子取时间戳新的一边。
 *
 * V28 新增：AI 上下文感知与主动建议
 * - aiSuggestions：AI 根据当前阶段和项目状态主动生成的建议
 * - suggestionActionHistory：建议操作历史，用于追踪 AI 建议的效果
 * - incubationContext：当前孵化阶段的上下文快照，让 AI 知道当前进度
 */
import { create } from 'zustand';
import { STORES, getAll, put, remove, clear, putBatch } from '@/utils/idb';
import { incubationSyncApi, isValidProjectJson } from '@/api/incubationSync';
export type { IncubationProject } from '@/types/incubation';
import {
  createEmptyBlueprint,
  MAX_STAGE_CHAT_MESSAGES,
  MAX_STAGE_CHAT_SESSIONS,
  type AICopilotContent,
  type IncubationProject,
  type IncubationStageKey,
  type StageChatMessage,
  type StageChatSession,
} from '@/types/incubation';
import { deriveChatTitle, sortSessionsByUpdated } from '@/components/ai/chatSessionModel';
import { LEGACY_STAGE_MIGRATION, STAGE_ORDER } from '@/constants/incubationStages';
import { uniqueName } from '@/utils/uniqueName';
import {
  changedLeafPaths,
  incubationContentEqual,
  isContentLeafPath,
  mergeIncubationProjects,
} from '@/utils/incubationGate';

/** 生成项目 ID：时间戳 + 随机后缀，保证唯一 */
function genProjectId(): string {
  return `ip_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

/** 当前本地时间 ISO 字符串 */
function nowISO(): string {
  return new Date().toISOString();
}

/** 日期天数加法（ISO 字符串） */
function addDaysISO(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() + days);
  return date.toISOString();
}

/**
 * 嵌套对象字段（按阶段/字段索引的映射）：落库时逐层合并，
 * 使调用方可提交「仅包含被修改字段」的局部 patch（如 {blueprint: {genre: 'x'}}），
 * 避免并行编辑时整对象覆盖丢字段。数组字段（selected_sources 等）始终整体替换。
 */
const NESTED_MERGE_KEYS = [
  'stage_contents',
  'blueprint',
  'ai_content',
  'ai_versions',
  'user_versions',
  'stage_progress',
  'source_processing_status',
] as const;

/**
 * 落库 patch。嵌套对象型字段（见 NESTED_MERGE_KEYS）允许只带被改的键，store 会与
 * 该字段的最新值逐层合并。若把它们也写成 `Partial<IncubationProject>` 里的整对象，
 * 就等于逼调用方 spread 一份渲染时快照——两个面板在同一个防抖窗口里各写一个字段时，
 * 后提交的那份会拿旧快照把先写的字段盖回去（实测：改书名→改简介，书名回退成旧值）。
 */
type NestedMergedField = (typeof NESTED_MERGE_KEYS)[number];
export type ProjectPatch = Omit<Partial<IncubationProject>, NestedMergedField> & {
  [K in NestedMergedField]?: Partial<IncubationProject[K]>;
};

/**
 * updateProject 的内部选项。
 * source_cards 只有 removeSourceCard 有「整份替换」的授权：其余写手（AI 助手 persistChat、
 * 全自动孵化 runStep、同页任何 autoSave.schedule({ai_content})）带的都是渲染时快照，
 * 浅合并会把快照里的旧 source_cards 盖回库里——实测「记下这个想法」点了 5 次，
 * toast 报成功、卡却一张没多，探针卡也是先落库再被这一步吃掉。
 */
export interface UpdateProjectOptions {
  replaceSourceCards?: boolean;
}

/** 素材卡写入结果：ok=false 时 reason 必须能直接甩给用户看（静默 no-op 会被调用方演成「已保存」） */
export interface SourceCardsWriteResult {
  ok: boolean;
  /** 实际入库的卡数 */
  added: number;
  /** 实际移除的卡数 */
  removed: number;
  /** 因已在库中而跳过的卡数 */
  deduped: number;
  reason?: string;
}

/**
 * 阶段对话消息的落库形态。类型唯一定义在 types/incubation.ts，
 * 这里只留旧名字作别名（已有测试与调用方按 StageChatMsg 引用）。
 */
export type StageChatMsg = StageChatMessage;

/** 旧单会话迁移出来的那条会话的固定 id（固定才幂等：同一份旧数据两次读出同一条） */
export const LEGACY_CHAT_SESSION_ID = 'cs_legacy';

/**
 * 读某阶段的会话列表（**纯读**，含旧数据迁移）。
 *
 * 为什么迁移不顺手写库：项目是整对象 PUT + last-write-wins，
 * 加载时回写会把刚被 7 格矩阵/其它页面写进去的内容盖掉（本轮已栽过一次）。
 * 所以旧 chat_history → 「对话 1」只发生在读取视图里，第一次真正写入时才落进 chat_sessions。
 */
export function readStageChatSessions(
  stageAI?: AICopilotContent | null,
): { sessions: StageChatSession[]; activeId: string | null } {
  const stored = Array.isArray(stageAI?.chat_sessions) ? stageAI!.chat_sessions : [];
  if (stored.length > 0) {
    const wanted = stageAI?.chat_active;
    // chat_active 指向一个不存在的会话（手改/旧副本覆盖过）时不能返回 null 让面板空白，
    // 退到最近更新的那条
    const activeId = wanted && stored.some((s) => s.id === wanted)
      ? wanted
      : sortSessionsByUpdated(stored)[0]?.id ?? null;
    return { sessions: stored, activeId };
  }
  const legacy = Array.isArray(stageAI?.chat_history) ? stageAI!.chat_history : [];
  if (legacy.length === 0) return { sessions: [], activeId: null };
  const id = LEGACY_CHAT_SESSION_ID;
  return {
    sessions: [
      {
        id,
        title: deriveChatTitle(legacy),
        messages: legacy,
        created_at: legacy[0]?.ts ?? '',
        updated_at: legacy[legacy.length - 1]?.ts ?? '',
      },
    ],
    activeId: id,
  };
}

/** 会话列表 → 写库形态：活动会话同时镜像回 chat_history（store 外还有直接读它的一方） */
export function withChatMirror(
  stageAI: AICopilotContent,
  sessions: StageChatSession[],
  activeId: string | null,
): AICopilotContent {
  const active = sessions.find((s) => s.id === activeId);
  return {
    ...stageAI,
    chat_sessions: sessions,
    chat_active: activeId,
    chat_history: active ? active.messages : [],
  };
}

/**
 * 把「活动会话换成了这批消息」表达成 ai_content[stage] 的补丁。
 *
 * 面板需要它而不是直接调 store action：快捷指令要把对话留痕和 ai_versions
 * 放进**同一次** autoSave.schedule（两次 patch 会互相盖），所以这里只算不写。
 * 没有活动会话时新建一条（旧项目第一次对话就走这条路）。
 */
export function stageChatMessagesPatch(
  stageAI: AICopilotContent | undefined,
  nextMessages: StageChatMessage[],
): AICopilotContent {
  const base = (stageAI ?? {}) as AICopilotContent;
  const { sessions, activeId } = readStageChatSessions(base);
  const now = nowISO();
  const capped = nextMessages.slice(-MAX_STAGE_CHAT_MESSAGES);
  const idx = sessions.findIndex((s) => s.id === activeId);
  const next = [...sessions];
  let nextActive = activeId;
  if (idx >= 0) {
    const s = next[idx];
    next[idx] = {
      ...s,
      messages: capped,
      // 标题在第一条用户消息到位才补，之后不再改（用户可能已重命名）
      title: s.title && s.title !== '新对话' ? s.title : deriveChatTitle(capped),
      updated_at: now,
    };
  } else {
    const fresh: StageChatSession = {
      id: genChatSessionId(),
      title: deriveChatTitle(capped),
      messages: capped,
      created_at: now,
      updated_at: now,
    };
    next.unshift(fresh);
    nextActive = fresh.id;
  }
  return withChatMirror(base, next, nextActive);
}

function genChatSessionId(): string {
  return `cs_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

/** 卡数组按 id 对账：库里已有的保持原顺序（内容取更新版），新卡追加在末尾，一张都不丢 */
function reconcileSourceCards(
  stored: Array<Record<string, unknown>>,
  incoming: Array<Record<string, unknown>>
): Array<Record<string, unknown>> {
  const incomingById = new Map(
    incoming.filter((c) => c && typeof c.id === 'string').map((c) => [c.id as string, c])
  );
  const storedIds = new Set(
    stored.filter((c) => c && typeof c.id === 'string').map((c) => c.id as string)
  );
  const kept = stored.map((c) => (c && typeof c.id === 'string' ? incomingById.get(c.id as string) ?? c : c));
  const fresh = incoming.filter((c) => !c || typeof c.id !== 'string' || !storedIds.has(c.id as string));
  return [...kept, ...fresh];
}

/** 作者名记忆 key：新建孵化项目时自动带入上次使用的作者名（可修改） */
export const AUTHOR_MEMORY_KEY = 'lizuihaoshi_author_name';

/** V28: AI 上下文感知 - 当前孵化阶段的上下文快照 */
export interface IncubationContext {
  stage: IncubationStageKey;
  stageLabel: string;
  stageProgress: 'not_started' | 'in_progress' | 'completed';
  fields: Record<string, string>;
  aiGenerated: Record<string, string>;
  userAccepted: Record<string, string>;
  lastUpdated: string;
}

/** V28: AI 主动生成的建议 */
export interface AISuggestion {
  id: string;
  title: string;
  description: string;
  type: 'idea' | 'action' | 'question' | 'warning';
  stage: IncubationStageKey;
  action?: string;
  params?: Record<string, unknown>;
  createdAt: string;
  expiresAt: string;
}

/** V28: 建议操作历史，用于追踪 AI 建议的效果 */
export interface SuggestionAction {
  suggestionId: string;
  projectId: string;
  actionTaken: string;
  success: boolean;
  notes?: string;
  completedAt: string;
}

/** V28: 版本记录，用于 AI 能力回滚 */
export interface VersionRecord {
  version: number;
  timestamp: string;
  description: string;
  changedBy: 'ai' | 'user';
  rollbackAvailable: boolean;
}

/** 首次接通后端后打上的迁移标志（localStorage）：防止「后端被清空 → 旧 IDB 缓存回灌」 */
const SYNC_MIGRATED_FLAG = 'lizuihaoshi_incubation_synced_v1';
/** 同步轮询间隔（ms）：多页面/多浏览器同步的心跳 */
/* 轮询间隔 15s（原 4s）：同步频率已降到 6 小时一次，4s 轮询纯属浪费；
   且后端偶发慢响应（同步任务/冷启动）时会占住浏览器连接，把页面切换的
   数据请求压到后面排队（2026-10-02 实测 sync/version 5.7s 阻塞编辑器打开）。
   慢响应时不叠加：pollInFlight 已保证同一时刻只有一个在飞。 */
const SYNC_POLL_INTERVAL = 15000;

export function createEmptyProject(takenNames: Iterable<string> = []): IncubationProject {
  const ts = nowISO();
  // 作者名记忆：读取上次使用的作者名（读取失败不影响建项目）
  let rememberedAuthor = '';
  try {
    rememberedAuthor = localStorage.getItem(AUTHOR_MEMORY_KEY) || '';
  } catch {
    /* ignore */
  }
  return {
    project_id: genProjectId(),
    project_name: uniqueName('新建孵化项目', takenNames),
    status: 'not_started',
    incubation_step: 1,
    current_step: 'workspace',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration_ideation'],
    source_processing_status: {},
    stage_progress: { source: 'not_started' },
    current_stage: 'source',
    stage_contents: {},
    blueprint: { ...createEmptyBlueprint(), author: rememberedAuthor },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    last_saved_at: null,
    linked_novel_id: null,
    archived: false,
    created_at: ts,
    updated_at: ts,
    _field_ts: {},
    _sync_rev: 0,
  };
}

// ==================== 云端同步基础设施（模块级，store 外共享） ====================

/** 后端当前数据版本（-1 = 尚未拉取） */
let backendVersion = -1;
/** 轮询是否已启动（幂等） */
let syncPollingStarted = false;
/** 推送中/推送失败的脏项目 id（重推直到成功） */
const dirtyIds = new Set<string>();
/**
 * 本地写过、但后端快照未必已经带上的就是这一批（PUT 已发出 / 快照版本落后于 PUT）。
 * 拉取时要把它们保住，否则"刚建好的项目下一秒消失"——
 * 实测：书架「新建作品」→ 进 workspace → 一次轮询就把新项目从 state 与
 * IndexedDB 缓存里一起抹掉，页面变成「孵化项目不存在，本地库中有 9 个项目」。
 */
const pendingPushIds = new Set<string>();
/** 推送失败的删除 id（重推直到成功） */
const deletedIds = new Set<string>();
/** 轮询重入保护 */
let pollInFlight = false;
/** 轮询定时器 */
let pollTimer: ReturnType<typeof setInterval> | null = null;
/** 通知 store 应用远端数据的回调（由 store 实例注册） */
let applyRemoteFn: ((projects: IncubationProject[], version: number) => void) | null = null;
/** 服务端合并结果应用回调（单项目替换，由 store 注册） */
let applyMergedFn: ((project: IncubationProject) => void) | null = null;

/**
 * 数据迁移与字段兜底（IndexedDB 旧数据 / 后端数据共用）：
 * 旧项目缺少作品孵化中心字段时以 createEmptyProject 默认值补齐；
 * 旧版阶段 key 按 LEGACY_STAGE_MIGRATION 合并；intro → title 仅重映射导航。
 */
function normalizeProjects(raw: IncubationProject[]): IncubationProject[] {
  return raw.map((p) => {
    const base = createEmptyProject();
    const stripped: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(p)) {
      if (v !== undefined) stripped[k] = v;
    }
    const legacyContents: Record<string, unknown> = {};
    const legacyProgress: Record<string, unknown> = {};
    const legacyAI: Record<string, unknown> = {};
    for (const [oldKey, newKey] of Object.entries(LEGACY_STAGE_MIGRATION)) {
      if (p.stage_contents?.[oldKey as IncubationStageKey]) {
        legacyContents[newKey] = p.stage_contents[oldKey as IncubationStageKey];
      }
      if (p.stage_progress?.[oldKey as IncubationStageKey]) {
        legacyProgress[newKey] = p.stage_progress[oldKey as IncubationStageKey];
      }
      if (p.ai_content?.[oldKey as IncubationStageKey]) {
        legacyAI[newKey] = p.ai_content[oldKey as IncubationStageKey];
      }
    }
    // current_stage 重映射：旧阶段 key → 新阶段 key（未知值回退到分类与标签）。
    // 「作品简介」已并入「书名与简介」阶段：仅重映射导航位置，
    // stage_contents.intro 内容原地保留（不能走 LEGACY_STAGE_MIGRATION 的内容迁移，
    // 否则 intro 内容会覆盖真正的 title 内容）。
    const stageFallback =
      p.current_stage === 'intro'
        ? 'title'
        : p.current_stage === 'category'
          ? 'source'
          : undefined;
    const currentStage =
      (LEGACY_STAGE_MIGRATION[p.current_stage] as IncubationStageKey | undefined) ??
      (stageFallback as IncubationStageKey | undefined) ??
      (STAGE_ORDER.includes(p.current_stage as IncubationStageKey) ? p.current_stage : 'source');
    const next: IncubationProject = {
      ...base,
      ...(stripped as Partial<IncubationProject>),
      current_stage: currentStage,
      stage_progress: { ...base.stage_progress, ...(p.stage_progress ?? {}), ...legacyProgress },
      stage_contents: { ...(p.stage_contents ?? {}), ...legacyContents },
      blueprint: { ...base.blueprint, ...(p.blueprint ?? {}) },
      ai_content: { ...(p.ai_content ?? {}), ...legacyAI },
      project_id: p.project_id,
    };
    return next;
  });
}

/** 项目排序：最近更新在前 */
function sortProjects(projects: IncubationProject[]): IncubationProject[] {
  return [...projects].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
}

/** 写 IndexedDB 缓存（失败静默——缓存只是加速与离线兜底） */
async function cacheProject(p: IncubationProject): Promise<void> {
  try {
    await put<IncubationProject>(STORES.INCUBATION_PROJECTS, p);
  } catch {
    /* 缓存失败不影响主流程 */
  }
}

/** 推送单个项目到后端；成功移出脏队列并记录版本，失败留在队列等轮询重推 */
async function pushProject(p: IncubationProject): Promise<boolean> {
  const dataJson = JSON.stringify(p);
  if (!isValidProjectJson(dataJson)) return false;
  // 所有写路径都经过这里 → 只在这一个地方登记"后端快照可能还没带上我"
  pendingPushIds.add(p.project_id);
  try {
    const resp = await incubationSyncApi.putProject(
      p.project_id,
      dataJson,
      typeof p._sync_rev === 'number' ? p._sync_rev : 0,
    );
    if (typeof resp?.version === 'number') backendVersion = resp.version;
    if (resp?.merged) {
      // CAS 冲突：服务端已字段级合并。把合并结果与本地最新再合一次应用，
      // 推送期间用户新改的字段不能被合并结果盖掉；合完与服务端不一致就标脏重推。
      try {
        const serverMerged = JSON.parse(resp.merged) as IncubationProject;
        if (typeof resp.rev === 'number') serverMerged._sync_rev = resp.rev;
        const latest = latestProjectGetter?.(p.project_id) ?? p;
        const finalMerged = mergeIncubationProjects(latest, serverMerged);
        finalMerged._sync_rev = typeof resp.rev === 'number' ? resp.rev : finalMerged._sync_rev;
        await cacheProject(finalMerged);
        applyMergedFn?.(finalMerged);
        if (incubationContentEqual(finalMerged, serverMerged)) {
          dirtyIds.delete(p.project_id);
        } else {
          dirtyIds.add(p.project_id);
        }
        return true;
      } catch {
        dirtyIds.add(p.project_id);
        return false;
      }
    }
    if (typeof resp?.rev === 'number') {
      const latest = latestProjectGetter?.(p.project_id);
      if (latest && latest._sync_rev !== resp.rev) {
        const stamped = { ...latest, _sync_rev: resp.rev };
        await cacheProject(stamped);
        applyMergedFn?.(stamped);
      }
    }
    dirtyIds.delete(p.project_id);
    return true;
  } catch {
    dirtyIds.add(p.project_id);
    return false;
  }
}

/** 推送删除到后端；成功移出删除队列 */
async function pushDelete(projectId: string): Promise<boolean> {
  // 删除一旦发起，这个项目就绝不能再被"本地保护"捞回来（否则别的标签页删掉的会复活）
  pendingPushIds.delete(projectId);
  try {
    const resp = await incubationSyncApi.deleteProject(projectId);
    deletedIds.delete(projectId);
    if (typeof resp?.version === 'number') backendVersion = resp.version;
    return true;
  } catch {
    deletedIds.add(projectId);
    return false;
  }
}

/** 全量拉取后端项目并应用（含脏项目保护：本地有未推送改动的不被远端覆盖） */
async function pullAndApplyRemote(): Promise<boolean> {
  const resp = await incubationSyncApi.getProjects();
  if (typeof resp?.version !== 'number' || !Array.isArray(resp.projects)) {
    return false;
  }
  backendVersion = resp.version;
  try {
    localStorage.setItem(SYNC_MIGRATED_FLAG, '1');
  } catch {
    /* ignore */
  }
  const parsed: IncubationProject[] = [];
  for (const s of resp.projects) {
    try {
      const obj = JSON.parse(s) as IncubationProject;
      if (obj && typeof obj.project_id === 'string' && obj.project_id) {
        const rev = resp.revs?.[obj.project_id];
        if (typeof rev === 'number') obj._sync_rev = rev;
        parsed.push(obj);
      }
    } catch {
      /* 跳过坏数据 */
    }
  }
  // 后端确认已经带上该项目 → 解除保护（下一次快照就会正式带着它）
  const seen = new Set(parsed.map((p) => p.project_id));
  for (const id of seen) pendingPushIds.delete(id);
  /**
   * 服务端明确删过的 id（墓碑清单）。没有这份清单，"远端没提到这条"和"这条被删了"
   * 就是同一件事——2026-10-04 那次事故：后端 74 条全成了墓碑，前端于是把每个浏览器
   * 自己的本地副本一起 `clear()` 掉了。有了它，删除才叫**精确删除**。
   */
  const gone = new Set(
    (Array.isArray(resp.deleted) ? resp.deleted : [])
      .map((d) => (typeof d === 'string' ? d : (d as { project_id?: unknown } | null)?.project_id))
      .filter((x): x is string => typeof x === 'string' && x.length > 0),
  );
  // 脏项目保护：本地有未成功推送的改动时，远端那份副本不作数（下面用本地补回来），
  // 否则"脏项目"会在一次轮询里从列表和缓存里凭空消失。
  const remote = parsed.filter((p) => !dirtyIds.has(p.project_id));
  /**
   * 本地来源必须两路一起看：内存里的 projects + IndexedDB 缓存。
   * 冷启动那一刻内存是空的（`loadProjects` 走"后端优先"，同步标志已置位就不再读缓存），
   * 只查内存等于**只保护本次会话改过的**项目；而 2026-10-04 各浏览器被抹掉的正是
   * "缓存里有、后端没提到、也没被墓碑掉"的本地副本——它们会在下面的 clear() 里一起没。
   */
  let cached: IncubationProject[] = [];
  try {
    cached = await getAll<IncubationProject>(STORES.INCUBATION_PROJECTS);
  } catch {
    /* 缓存读不到就按空处理：降级成"只保护内存"，不阻断本轮拉取 */
  }
  const localPool = new Map<string, IncubationProject>();
  for (const p of cached) localPool.set(p.project_id, p);
  // 内存覆盖缓存：同一 id 以本会话的最新副本为准
  for (const p of useIncubationStore.getState().projects) localPool.set(p.project_id, p);
  // 保留本地副本的两种情况：远端压根没有它（新建/复制/服务端丢过数据），
  // 或者它是脏的（本地有没推上去的改动，必须以本地为准）。
  const kept = [...localPool.values()].filter(
    (p) =>
      !deletedIds.has(p.project_id) &&
      !gone.has(p.project_id) &&
      (!seen.has(p.project_id) || dirtyIds.has(p.project_id)),
  );
  // 两边都有的项目做字段级合并（不再远端整包盖本地）：并发改不同阶段/格子互不丢失。
  const remoteById = new Map(remote.map((p) => [p.project_id, p]));
  const mergedBoth: IncubationProject[] = [];
  for (const rp of remote) {
    const lp = localPool.get(rp.project_id);
    if (lp && !gone.has(rp.project_id) && !deletedIds.has(rp.project_id)) {
      const m = mergeIncubationProjects(lp, rp);
      m._sync_rev = rp._sync_rev ?? m._sync_rev;
      mergedBoth.push(m);
      if (!incubationContentEqual(m, rp)) {
        dirtyIds.add(rp.project_id);
        pendingPushIds.add(rp.project_id);
        void pushProject(m);
      }
    } else {
      mergedBoth.push(rp);
    }
  }
  const keptOnly = kept.filter((p) => !remoteById.has(p.project_id));
  const merged = normalizeProjects([...mergedBoth, ...keptOnly]);
  // 服务端没有、又没被墓碑掉的 → 推回去自愈（否则这条只活在这台浏览器里）
  for (const p of kept) {
    if (seen.has(p.project_id) || gone.has(p.project_id)) continue;
    pendingPushIds.add(p.project_id);
    void pushProject(p);
  }
  // 缓存镜像：IndexedDB 缓存精确对齐后端（清空重写，删除的项目不会残留复活）
  try {
    await clear(STORES.INCUBATION_PROJECTS);
    if (merged.length > 0) {
      await putBatch<IncubationProject>(STORES.INCUBATION_PROJECTS, merged);
    }
  } catch {
    /* 缓存失败不影响主流程 */
  }
  if (applyRemoteFn) applyRemoteFn(sortProjects(merged), backendVersion);
  return true;
}

/**
 * 一次性合并迁移：把本地 IndexedDB 的既有项目全部推送上云（按 project_id 并集）。
 * 不以「后端为空」为条件——若另一浏览器已先写入数据，本机数据仍需合并上云，
 * 否则本机真实项目会被跳过。ID 含时间戳+随机后缀全局唯一，合并安全幂等；
 * 已在云端的同 ID 项目重推为相同内容，无害。
 */
async function migrateLocalToBackend(): Promise<void> {
  let migrated = false;
  try {
    migrated = localStorage.getItem(SYNC_MIGRATED_FLAG) === '1';
  } catch {
    /* ignore */
  }
  if (migrated) return;
  let local: IncubationProject[] = [];
  try {
    local = await getAll<IncubationProject>(STORES.INCUBATION_PROJECTS);
  } catch {
    return;
  }
  try {
    localStorage.setItem(SYNC_MIGRATED_FLAG, '1');
  } catch {
    /* ignore */
  }
  if (local.length === 0) return;
  const normalized = normalizeProjects(local);
  for (const p of normalized) {
    await pushProject(p);
  }
}

/** 启动同步轮询（幂等）：4 秒心跳，版本变化或存在脏数据时拉取/重推 */
function ensureSyncPolling(): void {
  if (syncPollingStarted) return;
  syncPollingStarted = true;
  pollTimer = setInterval(async () => {
    if (pollInFlight) return;
    pollInFlight = true;
    try {
      // 1) 先重推脏数据（无论版本是否变化——这是后端恢复后补齐的通道）
      if (dirtyIds.size > 0 || deletedIds.size > 0) {
        const ids = [...dirtyIds];
        for (const id of ids) {
          const p = latestProjectGetter?.(id);
          if (p) await pushProject(p);
          else dirtyIds.delete(id);
        }
        for (const id of [...deletedIds]) {
          await pushDelete(id);
        }
      }
      // 2) 版本检查：变化即全量拉取（其它页面/浏览器的改动同步进来）
      const resp = await incubationSyncApi.getVersion();
      if (typeof resp?.version === 'number') {
        if (resp.version !== backendVersion) {
          await pullAndApplyRemote();
        } else {
          backendVersion = resp.version;
        }
      }
    } catch {
      /* 后端不可达：保持本地模式，下一轮重试 */
    } finally {
      pollInFlight = false;
    }
  }, SYNC_POLL_INTERVAL);
}

/** 轮询重推时取项目最新状态（由 store 注册，避免读快照覆盖他人写入） */
let latestProjectGetter: ((projectId: string) => IncubationProject | undefined) | null = null;

/** 停止同步轮询（一般仅在测试/卸载场景使用；页面常驻期间保持轮询） */
export function stopSyncPolling(): void {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  syncPollingStarted = false;
}

interface IncubationState {
  projects: IncubationProject[];
  isLoaded: boolean;
  /** 最近一次 loadProjects 的失败原因（null=正常）；读取失败≠库里没数据 */
  loadError: string | null;
  /** 后端同步状态：null=未探测，true=已接通云端，false=降级本地模式 */
  cloudSync: boolean | null;
  /** V28: AI 上下文感知 - 当前阶段的上下文快照 */
  incubationContext: IncubationContext;
  /** V28: AI 主动生成的建议 */
  aiSuggestions: AISuggestion[];
  /** V28: 建议操作历史，用于追踪 AI 建议的效果 */
  suggestionActionHistory: SuggestionAction[];
  /** V28: 版本记录，用于 AI 能力回滚 */
  versionHistory: VersionRecord[];
  /** V28: 按阶段生成 AI 建议（本地规则版，追加进 aiSuggestions，最多保留 20 条） */
  generateAISuggestions: (projectId: string, stage: IncubationStageKey) => void;
  /** V28: 记录一条建议操作历史（追踪建议被采纳后的效果） */
  recordSuggestionAction: (action: SuggestionAction) => void;
  /** V28: 清除已过期的建议（expiresAt < now） */
  clearExpiredSuggestions: () => void;
  loadProjects: () => Promise<void>;
  /** 新建孵化项目容器并落库（spec：先创建容器，再进入选择来源） */
  createProject: () => Promise<IncubationProject>;
  /**
   * 局部更新并刷新 updated_at（作品孵化中心所有编辑的唯一落库入口）。
   * 返回 null = 项目不在当前数据源里，patch 一个字都没落；调用方必须据此报错，
   * 不许继续弹「已保存」（实测：来源卡写入走了这条分支却照样报成功）。
   */
  updateProject: (
    projectId: string,
    patch: ProjectPatch,
    options?: UpdateProjectOptions
  ) => Promise<IncubationProject | null>;
  /**
   * 向项目卡池原子追加来源素材卡（source_cards）。
   * 必须用这个而不是 updateProject 手拼 ai_content.source_cards——
   * ai_content 是浅合并，手拼 patch 基于渲染时快照，批量/并发追加会互相覆盖丢卡
   * （曾导致「加了 6 张卡完成时只剩 1 张」「扫榜书籍消失」）。
   * 返回结果而非 void：写没成、被谁覆盖了，都要能让调用方说出口，不许静默 no-op。
   */
  appendSourceCards: (
    projectId: string,
    cards: Array<Record<string, unknown>>
  ) => Promise<SourceCardsWriteResult>;
  /** 从项目素材库按 id 移除来源素材卡（同样原子读最新 state，防止浅合并覆盖丢卡） */
  removeSourceCard: (projectId: string, cardId: string) => Promise<SourceCardsWriteResult>;
  /** 重命名 */
  renameProject: (projectId: string, name: string) => Promise<void>;
  /** 复制孵化项目（生成新 ID，仅复制名称/来源选择，不携带关联作品） */
  duplicateProject: (projectId: string) => Promise<IncubationProject | null>;
  /**
   * 另存为新的孵化项目（T-220）：把**当前全部设定**（蓝图 + 各阶段内容 + 勾的进度）
   * 复制成一份新项目，用于"想从头再孵一版"。与 duplicateProject 的区别：那个只复制
   * 名称/来源（等于重新孵化），这个连设定一起带走。
   * 新项目 linked_novel_id 必须为 null——否则它会假装自己已经生成过作品。
   */
  copyProjectAsNew: (projectId: string) => Promise<IncubationProject | null>;
  /** 归档 / 取消归档 */
  archiveProject: (projectId: string, archived: boolean) => Promise<void>;
  deleteProject: (projectId: string) => Promise<void>;
  getProject: (projectId: string) => IncubationProject | undefined;
  /** 作品孵化中心：写入某阶段内容（draft 通用草稿），并自动刷新 last_saved_at */
  saveStageDraft: (projectId: string, stage: IncubationStageKey, draft: string) => Promise<void>;
  /** 作品孵化中心：标记阶段进度（未开始/进行中/已完成） */
  setStageProgress: (
    projectId: string,
    stage: IncubationStageKey,
    progress: 'not_started' | 'in_progress' | 'completed'
  ) => Promise<void>;
  /** 作品孵化中心：更新作品蓝图字段 */
  updateBlueprint: (
    projectId: string,
    patch: Partial<IncubationProject['blueprint']>
  ) => Promise<void>;
  /** 作品孵化中心：写入 AI 助手内容（generated / accepted 分离存储） */
  saveAIContent: (
    projectId: string,
    stage: IncubationStageKey,
    content: { generated?: string; accepted?: string }
  ) => Promise<void>;
  /**
   * 把消息原子追加到某阶段的**当前会话**（cap 40 条/会话）。
   * 必须用这个而不是 autoSave.schedule 手拼 ai_content——浅合并下基于渲染快照的
   * chat_history patch 会把并发写入的其他消息盖掉（同 appendSourceCards 教训）。
   * 阶段面板「AI 生成」的产物注入对话流就靠它（StageAiGenerateButton）。
   */
  appendStageChat: (
    projectId: string,
    stage: IncubationStageKey,
    msgs: StageChatMsg[]
  ) => Promise<void>;
  /**
   * 新开一条会话并置为当前；返回新会话 id。
   * 已到 MAX_STAGE_CHAT_SESSIONS 时返回 null（**不**静默淘汰最早一条），由调用方提示先删。
   */
  newStageChat: (projectId: string, stage: IncubationStageKey) => Promise<string | null>;
  /** 切换当前会话（跟着项目 payload 走，所以另一个标签页/设备打开也是这一条） */
  switchStageChat: (projectId: string, stage: IncubationStageKey, sessionId: string) => Promise<void>;
  /** 删除一条会话；删的是当前会话时自动退到最近更新的那条 */
  deleteStageChat: (projectId: string, stage: IncubationStageKey, sessionId: string) => Promise<void>;
  /** 重命名（截 24 字，空标题忽略） */
  renameStageChat: (
    projectId: string,
    stage: IncubationStageKey,
    sessionId: string,
    title: string
  ) => Promise<void>;
}

export const useIncubationStore = create<IncubationState>((set, get) => {
  // 注册远端数据应用回调与最新状态读取器（轮询基础设施使用）
  applyRemoteFn = (projects, version) => {
    set({ projects, isLoaded: true, loadError: null, cloudSync: true });
    backendVersion = Math.max(backendVersion, version);
  };
  latestProjectGetter = (projectId) => get().projects.find((p) => p.project_id === projectId);
  applyMergedFn = (project) => {
    set((s) => ({
      projects: s.projects.some((p) => p.project_id === project.project_id)
        ? s.projects.map((p) => (p.project_id === project.project_id ? project : p))
        : [project, ...s.projects],
    }));
  };

  return {
    projects: [],
    isLoaded: false,
    loadError: null,
    cloudSync: null,
    incubationContext: {
      stage: 'category',
      stageLabel: '分类与标签',
      stageProgress: 'not_started',
      fields: {},
      aiGenerated: {},
      userAccepted: {},
      lastUpdated: nowISO(),
    },
    aiSuggestions: [],
    suggestionActionHistory: [],
    versionHistory: [],

    loadProjects: async () => {
      ensureSyncPolling();
      // ① 后端优先：接通云端即以后端为唯一数据源（跨浏览器同步的根基）
      //    迁移必须在「IDB 缓存被镜像覆盖」之前执行——先读本地旧数据推送上云，
      //    再全量拉取合并结果。
      try {
        await migrateLocalToBackend();
        const ok = await pullAndApplyRemote();
        if (ok) return;
      } catch {
        /* 后端不可达 → 走本地降级 */
      }
      // ② 降级：后端不可达，读本地 IndexedDB（离线模式，恢复后轮询会自动对齐云端）
      try {
        const raw = await getAll<IncubationProject>(STORES.INCUBATION_PROJECTS);
        const projects = sortProjects(normalizeProjects(raw));
        // 迁移后的数据回写（与原数据一致时 put 是无害幂等）
        await Promise.all(
          projects.map((p) => put<IncubationProject>(STORES.INCUBATION_PROJECTS, p).catch(() => undefined))
        );
        set({ projects, isLoaded: true, loadError: null, cloudSync: false });
      } catch (err) {
        console.error('孵化项目加载失败:', err);
        // 区分「读取失败」与「库里真没有」：读取失败时置 loadError，
        // 页面据此显示重试入口，而不是误报「孵化项目不存在」
        set({
          projects: [],
          isLoaded: true,
          loadError: err instanceof Error ? `本地数据库读取失败：${err.message}` : '本地数据库读取失败',
          cloudSync: false,
        });
      }
    },

    createProject: async () => {
      const project = createEmptyProject(get().projects.map((p) => p.project_name));
      await cacheProject(project);
      void pushProject(project);
      set((s) => ({ projects: [project, ...s.projects] }));
      return project;
    },

    updateProject: async (projectId, patch, options) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return null;
      const merged: ProjectPatch = { ...current, ...patch };
      for (const key of NESTED_MERGE_KEYS) {
        const a = current[key] as Record<string, unknown> | undefined;
        const b = patch[key] as Record<string, unknown> | undefined;
        if (a && b && typeof a === 'object' && typeof b === 'object') {
          (merged as Record<string, unknown>)[key] = { ...a, ...b };
        }
      }
      // source_cards 防回退：这次 patch 若带着「渲染时快照里的旧素材卡数组」，
      // 浅合并会让库内后追加的卡凭空消失（用户侧表现为「点了记下这个想法但卡没多」）。
      // 只认 removeSourceCard 的整份替换授权，其它写手一律按 id 与库内最新值对账。
      const mergedAI = merged.ai_content as Record<string, unknown> | undefined;
      const storedCards = (current.ai_content as Record<string, unknown> | undefined)?.source_cards;
      const incomingCards = mergedAI?.source_cards;
      if (!options?.replaceSourceCards && Array.isArray(incomingCards) && Array.isArray(storedCards)) {
        const mergedIsArray = incomingCards as Array<Record<string, unknown>>;
        const dropped = storedCards.filter(
          (c) => c && typeof c.id === 'string' && !mergedIsArray.some((n) => n?.id === (c as Record<string, unknown>).id)
        );
        if (dropped.length > 0) {
          console.warn(
            `[孵化保存] 拦截一次基于过期快照的 ai_content 回写：${dropped.length} 张素材卡本会被覆盖丢失，已按库内最新值保留`
          );
          (merged as Record<string, unknown>).ai_content = {
            ...mergedAI,
            source_cards: reconcileSourceCards(storedCards, mergedIsArray),
          };
        }
      }
      const next: IncubationProject = {
        ...(merged as IncubationProject),
        project_id: current.project_id, // 防止 patch 篡改主键
        updated_at: nowISO(),
      };
      // 字段级合并打戳：只给真正变化的叶子打时间（patch 带整包快照时不误伤他人字段）
      const changed = changedLeafPaths(current, next);
      if (changed.length > 0) {
        const stamp = nowISO();
        const tsMap = { ...(current._field_ts ?? {}) };
        for (const path of changed) tsMap[path] = stamp;
        next._field_ts = tsMap;
      }
      // 改内容 → 完成状态回退：已标记完成后再改蓝图/阶段内容/成稿，
      // 「已完成」就不再成立（除非这次 patch 本身在显式改 status）。
      const contentChanged = changed.some(isContentLeafPath);
      if (contentChanged && patch.status === undefined) {
        if (next.status === 'completed_pending') {
          next.status = 'in_progress';
          next.current_step = 'workspace';
          next.stage_progress = { ...next.stage_progress, complete: 'in_progress' };
        } else if (next.status === 'completed_linked') {
          // 已关联正式作品不解绑，但完成标记回退，提示需重新核对/同步
          next.stage_progress = { ...next.stage_progress, complete: 'in_progress' };
        } else if (next.status === 'not_started') {
          next.status = 'in_progress';
        }
        // 被改的已完成阶段回退为进行中（complete 阶段本身除外，上面已处理）
        const touchedStages = new Set(
          changed
            .filter((path) => path.startsWith('stage_contents\x1f'))
            .map((path) => path.split('\x1f')[1]),
        );
        if (changed.some((path) => path.startsWith('blueprint\x1f'))) touchedStages.add('source');
        let progress = next.stage_progress;
        for (const st of touchedStages) {
          const key = (st === 'category' || st === 'title' || st === 'intro' ? 'source' : st) as IncubationStageKey;
          if (key !== 'complete' && progress?.[key] === 'completed') {
            progress = { ...progress, [key]: 'in_progress' };
          }
        }
        next.stage_progress = progress;
      }
      await cacheProject(next);
      void pushProject(next);
      set((s) => ({ projects: s.projects.map((p) => (p.project_id === projectId ? next : p)) }));
      return next;
    },

    appendSourceCards: async (projectId, cards) => {
      if (!cards || cards.length === 0) {
        return { ok: false, added: 0, removed: 0, deduped: 0, reason: '没有要追加的素材' };
      }
      // 关键：从 store 读最新状态构建 patch，而非组件渲染时快照
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) {
        return {
          ok: false,
          added: 0,
          removed: 0,
          deduped: 0,
          reason: `项目 ${projectId} 不在当前数据源中（页面已切换或本地库尚未加载完），素材未保存`,
        };
      }
      const existing = ((current.ai_content as any)?.source_cards ?? []) as any[];
      const existingIds = new Set(existing.map((c) => c?.id).filter(Boolean));
      const toAdd = cards.filter((c) => !c.id || !existingIds.has(c.id as string));
      if (toAdd.length === 0) {
        // 卡已在库里不是失败，但也不能报「新增成功」：调用方按 added=0 说「已在库中」
        return { ok: true, added: 0, removed: 0, deduped: cards.length };
      }
      const updated = await get().updateProject(projectId, {
        ai_content: {
          ...(current.ai_content as any),
          source_cards: [...existing, ...toAdd],
        } as any,
      });
      if (!updated) {
        return {
          ok: false,
          added: 0,
          removed: 0,
          deduped: 0,
          reason: `项目 ${projectId} 不在当前数据源中，素材未保存`,
        };
      }
      // 落库后回读核对：被同页另一次保存覆盖掉，就等于没保存——不能让 toast 继续报成功
      const committed = (((updated.ai_content as any)?.source_cards ?? []) as any[]).map((c) => c?.id);
      const lost = toAdd.filter((c) => c.id && !committed.includes(c.id as string));
      if (lost.length > 0) {
        return {
          ok: false,
          added: 0,
          removed: 0,
          deduped: 0,
          reason: `${lost.length} 张素材卡写入后被并发保存覆盖，请重试`,
        };
      }
      return { ok: true, added: toAdd.length, removed: 0, deduped: cards.length - toAdd.length };
    },

    removeSourceCard: async (projectId, cardId) => {
      // 关键：从 store 读最新状态构建 patch，而非组件渲染时快照（同 appendSourceCards）
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) {
        return {
          ok: false,
          added: 0,
          removed: 0,
          deduped: 0,
          reason: `项目 ${projectId} 不在当前数据源中，素材未移除`,
        };
      }
      const existing = ((current.ai_content as any)?.source_cards ?? []) as any[];
      const next = existing.filter((c) => c?.id !== cardId);
      if (next.length === existing.length) {
        return { ok: true, added: 0, removed: 0, deduped: 0 };
      }
      const updated = await get().updateProject(
        projectId,
        {
          ai_content: {
            ...(current.ai_content as any),
            source_cards: next,
          } as any,
        },
        { replaceSourceCards: true }
      );
      const stillThere = (((updated?.ai_content as any)?.source_cards ?? []) as any[]).some(
        (c) => c?.id === cardId
      );
      if (!updated || stillThere) {
        return {
          ok: false,
          added: 0,
          removed: 0,
          deduped: 0,
          reason: updated ? '移除被并发保存覆盖，请重试' : `项目 ${projectId} 不在当前数据源中，素材未移除`,
        };
      }
      return { ok: true, added: 0, removed: 1, deduped: 0 };
    },

    renameProject: async (projectId, name) => {
      const trimmed = name.trim();
      // 只有"用户没填"时系统才代生成名字，那种情况必须唯一；
      // 用户主动改成的重名不动他（那是选择，不是我们的默认值撞车）
      const taken = get().projects.filter((p) => p.project_id !== projectId).map((p) => p.project_name);
      await get().updateProject(projectId, {
        project_name: trimmed || uniqueName('未命名孵化项目', taken),
      });
    },

    duplicateProject: async (projectId) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return null;
      const ts = nowISO();
      const copy: IncubationProject = {
        ...createEmptyProject(),
        // 同一个项目复制两次会得到两份「X 副本」——复制出来的默认名同样要分叉，
        // 否则侧栏里两行长得一模一样，删除确认只能靠编号认
        project_name: uniqueName(
          `${current.project_name} 副本`,
          get().projects.map((p) => p.project_name),
        ),
        // 复制来源选择结果，但不复制处理进度与关联作品（重新孵化）
        status: current.source_selection_status === 'confirmed' ? 'in_progress' : 'not_started',
        source_selection_status: current.source_selection_status,
        selected_sources: [...current.selected_sources],
        current_step: current.source_selection_status === 'confirmed' ? 'source_processing' : 'source_selection',
        created_at: ts,
        updated_at: ts,
      };
      await cacheProject(copy);
      void pushProject(copy);
      set((s) => ({ projects: [copy, ...s.projects] }));
      return copy;
    },

    copyProjectAsNew: async (projectId) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return null;
      const ts = nowISO();
      // 深拷贝：新项目里改任何东西都不许回灌原项目（原作品/原设定必须不受影响）
      const snapshot = JSON.parse(JSON.stringify(current)) as IncubationProject;
      const copy: IncubationProject = {
        ...snapshot,
        project_id: genProjectId(),
        project_name: uniqueName(
          `${current.project_name} 副本`,
          get().projects.map((p) => p.project_name),
        ),
        status: current.source_selection_status === 'confirmed' ? 'in_progress' : 'not_started',
        // 新项目还没生成过作品：留着旧 id 会让它显示"已生成"并跳到别人的作品
        linked_novel_id: null,
        archived: false,
        last_saved_at: null,
        created_at: ts,
        updated_at: ts,
      };
      await cacheProject(copy);
      void pushProject(copy);
      set((s) => ({ projects: [copy, ...s.projects] }));
      return copy;
    },

    archiveProject: async (projectId, archived) => {
      await get().updateProject(projectId, { archived });
    },

    deleteProject: async (projectId) => {
      try {
        await remove(STORES.INCUBATION_PROJECTS, projectId);
      } catch {
        /* 缓存删除失败不阻断 */
      }
      void pushDelete(projectId);
      set((s) => ({ projects: s.projects.filter((p) => p.project_id !== projectId) }));
    },

    getProject: (projectId) => get().projects.find((p) => p.project_id === projectId),

    saveStageDraft: async (projectId, stage, draft) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;
      await get().updateProject(projectId, {
        stage_contents: {
          ...current.stage_contents,
          [stage]: { ...current.stage_contents[stage], draft },
        },
        last_saved_at: nowISO(),
      });
    },

    setStageProgress: async (projectId, stage, progress) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;
      await get().updateProject(projectId, {
        stage_progress: { ...current.stage_progress, [stage]: progress },
        current_stage: stage,
        last_saved_at: nowISO(),
      });
    },

    updateBlueprint: async (projectId, patch) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;
      await get().updateProject(projectId, {
        blueprint: { ...current.blueprint, ...patch },
        last_saved_at: nowISO(),
      });
    },

    saveAIContent: async (projectId, stage, content) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;
      await get().updateProject(projectId, {
        ai_content: {
          ...current.ai_content,
          [stage]: { ...current.ai_content[stage], ...content },
        },
        last_saved_at: nowISO(),
      });
    },

    appendStageChat: async (projectId, stage, msgs) => {
      if (msgs.length === 0) return;
      // 从 store 读最新状态构建 patch，而非组件渲染时快照（同 appendSourceCards：
      // ai_content 一层浅合并，快照里的旧 chat_history 会把并发写入的其他消息盖掉）
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;
      const stageAI = ((current.ai_content as Record<string, any>)?.[stage] ?? {}) as AICopilotContent;
      const { sessions, activeId } = readStageChatSessions(stageAI);
      const now = nowISO();
      const idx = sessions.findIndex((s) => s.id === activeId);
      const next = [...sessions];
      let nextActive = activeId;
      if (idx >= 0) {
        const s = next[idx];
        const messages = [...s.messages, ...msgs].slice(-MAX_STAGE_CHAT_MESSAGES);
        // 标题等第一条用户消息到位才补（迁移来的、或刚新建的空会话都还是「新对话」）
        const title = s.title && s.title !== '新对话' ? s.title : deriveChatTitle(messages);
        next[idx] = { ...s, messages, title, updated_at: now };
      } else {
        const messages = msgs.slice(-MAX_STAGE_CHAT_MESSAGES);
        const fresh: StageChatSession = {
          id: genChatSessionId(),
          title: deriveChatTitle(messages),
          messages,
          created_at: now,
          updated_at: now,
        };
        next.unshift(fresh);
        nextActive = fresh.id;
      }
      await get().updateProject(projectId, {
        ai_content: {
          ...(current.ai_content as Record<string, any>),
          [stage]: withChatMirror(stageAI, next, nextActive),
        } as any,
      });
    },

    newStageChat: async (projectId, stage) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return null;
      const stageAI = ((current.ai_content as Record<string, any>)?.[stage] ?? {}) as AICopilotContent;
      const { sessions } = readStageChatSessions(stageAI);
      // 到上限就返回 null 让调用方给黄牌：静默淘汰最早一条 = 悄悄丢用户的对话
      if (sessions.length >= MAX_STAGE_CHAT_SESSIONS) return null;
      const now = nowISO();
      const fresh: StageChatSession = {
        id: genChatSessionId(),
        title: '新对话',
        messages: [],
        created_at: now,
        updated_at: now,
      };
      await get().updateProject(projectId, {
        ai_content: {
          ...(current.ai_content as Record<string, any>),
          [stage]: withChatMirror(stageAI, [fresh, ...sessions], fresh.id),
        } as any,
      });
      return fresh.id;
    },

    switchStageChat: async (projectId, stage, sessionId) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;
      const stageAI = ((current.ai_content as Record<string, any>)?.[stage] ?? {}) as AICopilotContent;
      const { sessions } = readStageChatSessions(stageAI);
      if (!sessions.some((s) => s.id === sessionId)) return;
      await get().updateProject(projectId, {
        ai_content: {
          ...(current.ai_content as Record<string, any>),
          [stage]: withChatMirror(stageAI, sessions, sessionId),
        } as any,
      });
    },

    deleteStageChat: async (projectId, stage, sessionId) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;
      const stageAI = ((current.ai_content as Record<string, any>)?.[stage] ?? {}) as AICopilotContent;
      const { sessions, activeId } = readStageChatSessions(stageAI);
      const remaining = sessions.filter((s) => s.id !== sessionId);
      // 删的是当前会话时退到最近更新的那条；全删完就是空态（chat_history 镜像同步清空）
      const nextActive = activeId === sessionId ? (sortSessionsByUpdated(remaining)[0]?.id ?? null) : activeId;
      await get().updateProject(projectId, {
        ai_content: {
          ...(current.ai_content as Record<string, any>),
          [stage]: withChatMirror(stageAI, remaining, nextActive),
        } as any,
      });
    },

    renameStageChat: async (projectId, stage, sessionId, title) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;
      const stageAI = ((current.ai_content as Record<string, any>)?.[stage] ?? {}) as AICopilotContent;
      const { sessions, activeId } = readStageChatSessions(stageAI);
      const idx = sessions.findIndex((s) => s.id === sessionId);
      if (idx < 0) return;
      const clean = title.trim().slice(0, 24);
      if (!clean) return;
      const next = [...sessions];
      next[idx] = { ...next[idx], title: clean, updated_at: nowISO() };
      await get().updateProject(projectId, {
        ai_content: {
          ...(current.ai_content as Record<string, any>),
          [stage]: withChatMirror(stageAI, next, activeId),
        } as any,
      });
    },
    // V28: AI 建议相关方法
    generateAISuggestions: (projectId: string, stage: IncubationStageKey) => {
      const current = get().projects.find((p) => p.project_id === projectId);
      if (!current) return;

      let suggestions: AISuggestion[] = [];
      
      switch (stage) {
        case 'category':
          suggestions = [
            {
              id: `s_${Date.now()}`,
              title: '优化分类建议',
              description: '根据题材受众建议调整频道或分类',
              type: 'idea',
              stage: 'category',
              createdAt: nowISO(),
              expiresAt: addDaysISO(7),
            },
            {
              id: `s_${Date.now() + 1}`,
              title: '关键标签优化',
              description: '根据书名和简介推荐更精准的关键标签',
              type: 'idea',
              stage: 'category',
              createdAt: nowISO(),
              expiresAt: addDaysISO(7),
            },
          ];
          break;
        case 'title':
          suggestions = [
            {
              id: `s_${Date.now()}`,
              title: '书名润色建议',
              description: '根据核心卖点生成 3-5 条不同切入角度的书名',
              type: 'idea',
              stage: 'title',
              createdAt: nowISO(),
              expiresAt: addDaysISO(7),
            },
          ];
          break;
        case 'intro':
          suggestions = [
            {
              id: `s_${Date.now()}`,
              title: '简介润色建议',
              description: '检查简介是否符合八股配额，是否漏掉核心冲突',
              type: 'question',
              stage: 'intro',
              createdAt: nowISO(),
              expiresAt: addDaysISO(7),
            },
          ];
          break;
        case 'world':
          suggestions = [
            {
              id: `s_${Date.now()}`,
              title: '世界观完整性检查',
              description: '验证世界观是否缺失铁则、核心变量或社会设定',
              type: 'warning',
              stage: 'world',
              createdAt: nowISO(),
              expiresAt: addDaysISO(7),
            },
          ];
          break;
        case 'gold_finger':
          suggestions = [
            {
              id: `s_${Date.now()}`,
              title: '金手指合理性评估',
              description: '检查金手指是否与主角目标、世界观、人设一致',
              type: 'question',
              stage: 'gold_finger',
              createdAt: nowISO(),
              expiresAt: addDaysISO(7),
            },
          ];
          break;
        case 'characters':
          suggestions = [
            {
              id: `s_${Date.now()}`,
              title: '人设一致性检查',
              description: '验证主角人设是否与成长弧、核心性格保持一致',
              type: 'question',
              stage: 'characters',
              createdAt: nowISO(),
              expiresAt: addDaysISO(7),
            },
          ];
          break;
        case 'outline':
          suggestions = [
            {
              id: `s_${Date.now()}`,
              title: '大纲逻辑自洽检查',
              description: '检查大纲各章节因果链是否合理，是否有悬念遗漏',
              type: 'warning',
              stage: 'outline',
              createdAt: nowISO(),
              expiresAt: addDaysISO(7),
            },
          ];
          break;
        default:
          suggestions = [];
      }
      
      // 保存建议到 store
      const newSuggestions = [...get().aiSuggestions, ...suggestions];
      set({ aiSuggestions: newSuggestions.slice(-20) });
    },

    /** V28: 记录建议操作结果 */
    recordSuggestionAction: (action: SuggestionAction) => {
      set((state) => ({
        suggestionActionHistory: [...state.suggestionActionHistory, action],
      }));
    },

    /** V28: 清除过期的建议 */
    clearExpiredSuggestions: () => {
      const now = new Date();
      const suggestions = get().aiSuggestions.filter((s) => {
        const expires = new Date(s.expiresAt);
        return expires > now;
      });
      set({ aiSuggestions: suggestions });
    },
  };
});
