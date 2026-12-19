/**
 * incubationGate - 孵化门禁硬阻断 + 字段级合并（2026-12-19 用户拍板全套）
 *
 * 门禁口径（全线唯一）：
 * - 机械检查 blocking > 0，或 AI 质检结论 failed（且结论对应的内容指纹未变）
 *   → 禁止「标记孵化完成」、禁止「创建正式作品」、禁止生成完整短篇成稿。
 * - AI 质检未执行 / 不可用 / 内容已改导致旧结论失效（stale）不阻断，
 *   但界面必须明示状态，不许把 stale 旧结论当现行结论。
 *
 * 数据口径：
 * - 项目带 `_field_ts`（叶子路径 → 最后修改 ISO 时间）与 `_sync_rev`（服务端修订号）。
 * - 并发合并按叶子字段逐个比时间戳，不同阶段/不同格子的并发编辑互不覆盖；
 *   同一叶子两边都改过时取时间戳新的一边（单用户工具，不做 OT）。
 * - 数组整体视为一个叶子（selected_sources / core_genres 等）。
 */
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import {
  checkIncubationCompleteness,
  type CompletenessIssue,
  type IncubationCheckReport,
} from '@/utils/incubationCheck';

export type AiGateState = 'idle' | 'pending' | 'passed' | 'failed' | 'unavailable' | 'stale';

export interface QualityGateRecord {
  state: 'passed' | 'failed' | 'unavailable';
  /** 结论对应的内容指纹；内容一改指纹就变，旧结论自动失效 */
  fingerprint: string;
  checked_at: string;
  summary?: string;
  checks?: Array<{ name: string; passed: boolean; detail?: string }>;
}

/** 内容指纹：蓝图关键字段 + 各阶段 fields/draft。只用于失效判定，不作安全用途。 */
export function incubationContentFingerprint(project: IncubationProject): string {
  const bp = project.blueprint ?? ({} as IncubationProject['blueprint']);
  const parts: string[] = [
    bp.story_length ?? '', bp.channel ?? '', bp.category ?? '',
    (bp.core_genres ?? []).join(','), (bp.key_tags ?? []).join(','),
    bp.title ?? '', bp.intro ?? '', bp.lead ?? '',
  ];
  const stages = Object.keys(project.stage_contents ?? {}).sort();
  for (const stage of stages) {
    const sc = project.stage_contents[stage as IncubationStageKey];
    if (!sc) continue;
    if (sc.draft) parts.push(`${stage}.draft=${sc.draft}`);
    const fields = sc.fields ?? {};
    for (const k of Object.keys(fields).sort()) {
      if (k.startsWith('cover_')) continue; // 封面不进质检，换封面不该让结论失效
      if (fields[k]) parts.push(`${stage}.${k}=${fields[k]}`);
    }
  }
  const text = parts.join('\n');
  let h1 = 0x811c9dc5;
  let h2 = 0x01000193;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    h1 = Math.imul(h1 ^ c, 0x01000193) >>> 0;
    h2 = Math.imul(h2 + c, 0x85ebca6b) >>> 0;
  }
  return `${text.length.toString(36)}-${h1.toString(36)}-${h2.toString(36)}`;
}

/** 当前生效的 AI 质检状态：无记录 idle；指纹对不上 stale（旧结论不生效也不冒充） */
export function aiGateStateOf(project: IncubationProject): AiGateState {
  const rec = (project.ai_content as Record<string, unknown> | undefined)?.quality_gate as
    | QualityGateRecord
    | undefined;
  if (!rec || typeof rec !== 'object' || !rec.state) return 'idle';
  if (rec.fingerprint !== incubationContentFingerprint(project)) return 'stale';
  return rec.state;
}

export interface GateDecision {
  allowed: boolean;
  report: IncubationCheckReport;
  aiState: AiGateState;
  /** 阻断原因（逐项，界面原样列出并给直达入口） */
  reasons: CompletenessIssue[];
}

export function gateDecision(
  project: IncubationProject,
  aiStateOverride?: AiGateState,
): GateDecision {
  const report = checkIncubationCompleteness(project);
  const aiState = aiStateOverride ?? aiGateStateOf(project);
  const reasons = [...report.blocking];
  if (aiState === 'failed') {
    reasons.push({
      stage: 'complete',
      module: 'AI 质量检查',
      message: 'AI 质量检查存在未通过项',
      hint: '按 AI 检查的修订建议修改对应模块后重新检查；改过内容旧结论会自动失效。',
    });
  }
  return { allowed: reasons.length === 0, report, aiState, reasons };
}

/** 某 UI 阶段自身的阻断项（标记本阶段完成前用；source 含分类/书名/简介三类） */
export function stageBlockingIssues(
  project: IncubationProject,
  stage: IncubationStageKey,
): CompletenessIssue[] {
  const report = checkIncubationCompleteness(project);
  if (stage === 'source' || stage === 'category' || stage === 'title' || stage === 'intro') {
    return report.blocking.filter((b) => ['category', 'title', 'intro'].includes(b.stage));
  }
  return report.blocking.filter((b) => b.stage === stage);
}

/** 问题直达的 UI 阶段（category/title/intro 都在第 1 步） */
export function uiStageForIssue(issue: CompletenessIssue): IncubationStageKey {
  return ['category', 'title', 'intro'].includes(issue.stage) ? 'source' : issue.stage;
}

// ── 字段级合并 ──────────────────────────────────────────────────────────────

const SKIP_KEYS = new Set(['_field_ts', '_sync_rev', 'updated_at', 'last_saved_at']);

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return Boolean(v) && typeof v === 'object' && !Array.isArray(v);
}

/** 叶子路径展开：普通对象递归，数组/标量为叶子。路径用 \x1f 分隔防键名含点。 */
export function flattenLeaves(
  obj: unknown,
  prefix = '',
  out = new Map<string, unknown>(),
): Map<string, unknown> {
  if (isPlainObject(obj)) {
    const keys = Object.keys(obj);
    if (keys.length === 0 && prefix) out.set(prefix, obj);
    for (const k of keys) {
      if (!prefix && SKIP_KEYS.has(k)) continue;
      flattenLeaves(obj[k], prefix ? `${prefix}\x1f${k}` : k, out);
    }
    return out;
  }
  if (prefix) out.set(prefix, obj);
  return out;
}

function setLeaf(root: Record<string, unknown>, path: string, value: unknown): void {
  const parts = path.split('\x1f');
  let cur: Record<string, unknown> = root;
  for (let i = 0; i < parts.length - 1; i++) {
    const k = parts[i];
    if (!isPlainObject(cur[k])) cur[k] = {};
    cur = cur[k] as Record<string, unknown>;
  }
  cur[parts[parts.length - 1]] = value;
}

function leafEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  try {
    return JSON.stringify(a) === JSON.stringify(b);
  } catch {
    return false;
  }
}

/**
 * 字段级合并两份项目副本。
 * 每片叶子：只有一边有 → 取有的一边；两边相同 → 任取；不同 → 比 _field_ts，
 * 新者胜；时间戳缺失/相同 → 取 updated_at 新的一边（旧数据兜底）。
 */
export function mergeIncubationProjects(
  local: IncubationProject,
  remote: IncubationProject,
): IncubationProject {
  const localLeaves = flattenLeaves(local);
  const remoteLeaves = flattenLeaves(remote);
  const localTs = (local._field_ts ?? {}) as Record<string, string>;
  const remoteTs = (remote._field_ts ?? {}) as Record<string, string>;
  // 无字段时间戳且 updated_at 打平时以远端为准（镜像方向；本地真编辑会打 _field_ts）
  const localNewerOverall = String(local.updated_at ?? '') > String(remote.updated_at ?? '');

  const merged: Record<string, unknown> = {};
  const mergedTs: Record<string, string> = {};
  const paths = new Set([...localLeaves.keys(), ...remoteLeaves.keys()]);
  for (const path of paths) {
    const inLocal = localLeaves.has(path);
    const inRemote = remoteLeaves.has(path);
    const lv = localLeaves.get(path);
    const rv = remoteLeaves.get(path);
    let winner: unknown;
    let winnerTs = '';
    if (inLocal && !inRemote) {
      winner = lv; winnerTs = localTs[path] ?? '';
    } else if (inRemote && !inLocal) {
      winner = rv; winnerTs = remoteTs[path] ?? '';
    } else if (leafEqual(lv, rv)) {
      winner = lv;
      winnerTs = (localTs[path] ?? '') >= (remoteTs[path] ?? '') ? (localTs[path] ?? '') : (remoteTs[path] ?? '');
    } else {
      const lt = localTs[path] ?? '';
      const rt = remoteTs[path] ?? '';
      if (lt && rt && lt !== rt) {
        winner = lt > rt ? lv : rv;
        winnerTs = lt > rt ? lt : rt;
      } else if (lt && !rt) {
        winner = lv; winnerTs = lt;
      } else if (rt && !lt) {
        winner = rv; winnerTs = rt;
      } else {
        winner = localNewerOverall ? lv : rv;
      }
    }
    setLeaf(merged, path, winner);
    if (winnerTs) mergedTs[path] = winnerTs;
  }
  const out = merged as unknown as IncubationProject;
  out.project_id = local.project_id || remote.project_id;
  out._field_ts = mergedTs;
  out._sync_rev = Math.max(Number(local._sync_rev ?? 0), Number(remote._sync_rev ?? 0));
  out.updated_at = localNewerOverall ? local.updated_at : remote.updated_at;
  out.last_saved_at =
    String(local.last_saved_at ?? '') >= String(remote.last_saved_at ?? '')
      ? local.last_saved_at
      : remote.last_saved_at;
  return out;
}

/** 两份项目内容是否等价（忽略时间戳/修订号），用于决定要不要回推合并结果 */
export function incubationContentEqual(a: IncubationProject, b: IncubationProject): boolean {
  const la = flattenLeaves(a);
  const lb = flattenLeaves(b);
  if (la.size !== lb.size) return false;
  for (const [k, v] of la) {
    if (!lb.has(k) || !leafEqual(v, lb.get(k))) return false;
  }
  return true;
}

/** diff 出变化的叶子路径（store 给 _field_ts 打戳用） */
export function changedLeafPaths(
  before: IncubationProject,
  after: IncubationProject,
): string[] {
  const a = flattenLeaves(before);
  const b = flattenLeaves(after);
  const changed: string[] = [];
  for (const path of new Set([...a.keys(), ...b.keys()])) {
    if (!a.has(path) || !b.has(path) || !leafEqual(a.get(path), b.get(path))) {
      changed.push(path);
    }
  }
  return changed;
}

/** 路径是否属于「内容」（改了要回退完成状态）：蓝图/阶段内容/短篇成稿 */
export function isContentLeafPath(path: string): boolean {
  const head = path.split('\x1f')[0];
  if (head === 'blueprint' || head === 'stage_contents') return true;
  return path === 'ai_content\x1fshort_draft';
}
