import { useCallback, useEffect, useState } from 'react';
import client from '../../api/client';
import { normalizePermissionTier } from '../../design-system/copy/plainCopy';

/**
 * 工作区目录的**唯一数据源**。
 *
 * 同一份工作区设置要出现在两个地方（设置页「通用」与「智能体安全与权限」），
 * 两边必须同源：这里做成模块级缓存 + 订阅，任何一处保存后另一处立刻跟着变；
 * 组件层（WorkspaceRootSection）只负责显示，不再各自持有一份 state。
 *
 * 落库走 POST /settings/agent-policy 的「读-改-写」：
 * 该端点未携带的字段会被 Pydantic 默认值覆盖（mutation_gate_mode 默认 always_ask），
 * 因此必须把整份策略回传，不能只发 workspace_root 一个字段。
 */
export type WorkspaceTier = 'global' | 'incubation' | 'creative';

export interface WorkspaceRootSnapshot {
  root: string;
  novelId: string;
  defaultRoot: string;
  loading: boolean;
  saving: boolean;
  /** true = 后端读不到（界面说「暂时读不到」，不把失败画成「未设置」） */
  unavailable: boolean;
}

interface WorkspaceEntry {
  snapshot: WorkspaceRootSnapshot;
  /** 后端返回的整份策略：保存时按读-改-写回传 */
  raw: Record<string, unknown> | null;
  listeners: Set<() => void>;
  inflight: Promise<void> | null;
}

const EMPTY_SNAPSHOT: WorkspaceRootSnapshot = {
  root: '',
  novelId: '',
  defaultRoot: '',
  loading: true,
  saving: false,
  unavailable: false,
};

const entries = new Map<WorkspaceTier, WorkspaceEntry>();

function entryFor(tier: WorkspaceTier): WorkspaceEntry {
  const hit = entries.get(tier);
  if (hit) return hit;
  const created: WorkspaceEntry = {
    snapshot: { ...EMPTY_SNAPSHOT },
    raw: null,
    listeners: new Set(),
    inflight: null,
  };
  entries.set(tier, created);
  return created;
}

function emit(entry: WorkspaceEntry) {
  entry.listeners.forEach((listener) => listener());
}

function applySnapshot(entry: WorkspaceEntry, patch: Partial<WorkspaceRootSnapshot>) {
  entry.snapshot = { ...entry.snapshot, ...patch };
  emit(entry);
}

function unwrap(res: any): Record<string, any> {
  const body = res?.data?.data ?? res?.data ?? res;
  return body && typeof body === 'object' ? body : {};
}

/** 整份策略的写回请求体：字段名与后端 AgentSecurityPolicyRequest 逐字对应 */
function buildPostBody(raw: Record<string, any> | null, patch: Record<string, unknown>, tier: WorkspaceTier) {
  const source = raw ?? {};
  const capabilities =
    source.capabilities && typeof source.capabilities === 'object' ? source.capabilities : {};
  const body: Record<string, unknown> = {
    mutation_gate_mode: String(source.mutation_gate_mode ?? source.mutationGateMode ?? 'always_ask'),
    plan_approval_enforced: Boolean(source.plan_approval_enforced ?? source.planApprovalEnforced ?? true),
    audit_logging_enabled: Boolean(source.audit_logging_enabled ?? source.auditLoggingEnabled ?? true),
    allow_terminal: Boolean(source.allow_terminal ?? source.allowTerminal ?? false),
    autonomous_whitelist: Array.isArray(source.autonomous_whitelist) ? source.autonomous_whitelist : [],
    capabilities,
    tier,
  };
  // access_mode 缺失时不带（后端 None = 沿用既有档位），带了就折成四档真源里的值
  const accessMode = source.access_mode ?? source.accessMode;
  if (accessMode) body.access_mode = normalizePermissionTier(String(accessMode));
  return { ...body, ...patch };
}

async function fetchPolicy(tier: WorkspaceTier): Promise<void> {
  const entry = entryFor(tier);
  if (entry.inflight) return entry.inflight;
  entry.inflight = (async () => {
    try {
      const res: any = await client.get('/settings/agent-policy', { params: { tier } });
      const data = unwrap(res);
      entry.raw = data;
      applySnapshot(entry, {
        root: String(data.workspace_root ?? data.workspaceRoot ?? ''),
        novelId: String(data.workspace_novel_id ?? data.workspaceNovelId ?? ''),
        defaultRoot: String(data.workspace_root_default ?? data.workspaceRootDefault ?? ''),
        loading: false,
        unavailable: false,
      });
    } catch {
      entry.raw = null;
      applySnapshot(entry, { loading: false, unavailable: true });
    } finally {
      entry.inflight = null;
    }
  })();
  return entry.inflight;
}

async function saveWorkspace(
  tier: WorkspaceTier,
  patch: Record<string, unknown>,
): Promise<void> {
  const entry = entryFor(tier);
  // 读不到整份策略就不许盲写：缺字段的 POST 会把别的开关打回默认值
  if (!entry.raw) await fetchPolicy(tier);
  if (!entry.raw) throw new Error('policy_unavailable');
  applySnapshot(entry, { saving: true });
  try {
    await client.post('/settings/agent-policy', buildPostBody(entry.raw, patch, tier), {
      headers: { 'X-Silent-Error': '1' },
    });
    entry.raw = { ...entry.raw, ...patch } as Record<string, unknown>;
    applySnapshot(entry, {
      saving: false,
      unavailable: false,
      ...('workspace_root' in patch ? { root: String(patch.workspace_root ?? '') } : {}),
      ...('workspace_novel_id' in patch ? { novelId: String(patch.workspace_novel_id ?? '') } : {}),
    });
  } catch (err) {
    applySnapshot(entry, { saving: false });
    throw err;
  }
}

export function useWorkspaceRoot(tier: WorkspaceTier = 'global') {
  const [snapshot, setSnapshot] = useState<WorkspaceRootSnapshot>(() => entryFor(tier).snapshot);

  useEffect(() => {
    const entry = entryFor(tier);
    setSnapshot(entry.snapshot);
    const listener = () => setSnapshot(entry.snapshot);
    entry.listeners.add(listener);
    void fetchPolicy(tier);
    return () => {
      entry.listeners.delete(listener);
    };
  }, [tier]);

  const saveRoot = useCallback(
    (value: string) => saveWorkspace(tier, { workspace_root: value.trim() }),
    [tier],
  );
  const saveNovelId = useCallback(
    (value: string) => saveWorkspace(tier, { workspace_novel_id: value.trim() }),
    [tier],
  );

  return { ...snapshot, saveRoot, saveNovelId };
}
