/* ========================================
 * workspace/context — 当前上下文（唯一真相 = URL）
 *
 * 本软件同时存在三种「当前对象」：正式作品 / 孵化项目 / 融合会话。
 * VS Code 的「一个工作区」前提在这里必须显式化，否则活动栏与侧栏
 * 无法判断自己该跟着什么变。
 *
 * 约定：上下文不存 store，每次从 pathname 现算。
 * ======================================== */
import { creativeIdFor } from '@/reader/api/bridge';

export type WorkspaceKind = 'novel' | 'project' | 'session' | 'none';

/** readonly：NO_CONTEXT 是按引用返回的共享单例，可写字段会让一次误改污染之后所有 none 结果 */
export interface WorkspaceContext {
  readonly kind: WorkspaceKind;
  readonly id: string | null;
}

const NO_CONTEXT: WorkspaceContext = { kind: 'none', id: null };

/** 前缀 → 上下文类型；顺序无关，靠正则捕获段决定 */
const CONTEXT_PATTERNS: Array<{ re: RegExp; kind: WorkspaceKind }> = [
  // /chapters/:id、/chapters/:readerNovelId/tools/:tool
  { re: /^\/chapters\/([^/]+)/, kind: 'novel' },
  // /books/:id/detail、/books/:id/settings
  { re: /^\/books\/([^/]+)/, kind: 'novel' },
  // /incubate/:projectId/workspace —— 注意 /incubate 本身无 id，落到 none
  { re: /^\/incubate\/([^/]+)/, kind: 'project' },
  // /fusion/:sessionId
  { re: /^\/fusion\/([^/]+)/, kind: 'session' },
];

/**
 * 作品 id 在 URL 里有两种写法：章节编辑器用创作库 id（/chapters/42），
 * 核心工具用 reader 库 id（/chapters/bridge-42/tools/graph）。
 * 这里一次性归一成创作库 id，下游（高亮比对、拼链接、再转 reader id）才有唯一口径；
 * 不归一的话 /chapters/bridge-42 这类页面会把 'bridge-42' 当成作品 id 往下传，
 * 既对不上 novels 列表，又会在二次转换时变成 'bridge-bridge-42'。
 */
function canonicalNovelId(raw: string): string {
  return creativeIdFor(raw);
}

export function deriveWorkspaceContext(pathname: string): WorkspaceContext {
  for (const { re, kind } of CONTEXT_PATTERNS) {
    const m = re.exec(pathname);
    if (m) return { kind, id: kind === 'novel' ? canonicalNovelId(m[1]) : m[1] };
  }
  return NO_CONTEXT;
}

/** 该上下文是否满足活动栏项的要求（undefined 表示任何上下文都可访问） */
export function contextSatisfies(
  ctx: WorkspaceContext,
  required: WorkspaceKind | undefined,
): boolean {
  if (!required) return true;
  return ctx.kind === required && ctx.id !== null;
}
