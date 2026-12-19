/**
 * downloadCenter.ts — 下载中心纯逻辑（平台分流 / 对账合并 / 清除过滤 / 分组）
 *
 * 2026-12-19 下载管理整套整改。抽成纯函数是为了能单测三条硬规则：
 * 1. 清除历史只清已结束，进行中永不被清；
 * 2. 详情按平台分流，存量无 platform 明说未知、不猜番茄；
 * 3. 历史以后端任务表为准对账，后端已无/已中断的本地进行中标已中断可重试。
 */

export type DownloadKind = 'novel' | 'model' | 'cover' | 'export' | 'plugin' | 'update' | 'browser' | 'engine' | 'other';

export const KIND_LABELS: Record<DownloadKind, string> = {
  novel: '小说下载',
  model: '模型下载',
  cover: '封面导出',
  export: '导出文件',
  plugin: '插件安装',
  update: '软件更新',
  browser: '浏览器下载',
  engine: '可选引擎',
  other: '其他',
};

export const PLATFORM_LABELS: Record<string, string> = {
  fanqie: '番茄',
  qidian: '起点',
  jjwxc: '晋江',
  qimao: '七猫',
  faloo: '飞卢',
  yanyan: '盐言',
};

const PLATFORM_PREFIX_RE = /^(fanqie|qidian|jjwxc|qimao|faloo|yanyan)_(.+)$/;

export interface ParsedBookId {
  /** 后端进度键：只剥 fanqie_，外部平台保留前缀（与后端 progress_key_for 同口径） */
  progressKey: string;
  /** 从前缀解析出的平台；裸 id 为 ''（未知，不猜） */
  platform: string;
  rawId: string;
}

export function parseBookId(bookId: string): ParsedBookId {
  const s = String(bookId ?? '').trim();
  const m = s.match(PLATFORM_PREFIX_RE);
  if (m) {
    return {
      progressKey: m[1] === 'fanqie' ? m[2] : s,
      platform: m[1],
      rawId: m[2],
    };
  }
  return { progressKey: s, platform: '', rawId: s };
}

export function normalizePlatform(raw?: string | null): string {
  const p = String(raw ?? '').trim().toLowerCase();
  const alias: Record<string, string> = {
    feilu: 'faloo',
    jinjiang: 'jjwxc',
    zhihu: 'yanyan',
    zhihu_yanyan: 'yanyan',
  };
  const v = alias[p] ?? p;
  return v in PLATFORM_LABELS ? v : '';
}

export function platformLabel(platform?: string | null): string {
  const p = normalizePlatform(platform);
  return p ? PLATFORM_LABELS[p] : '平台未知';
}

/** 详情分流：番茄走番茄详情，外部平台带前缀走通用详情（后端 detail-extended 按前缀分流），
 *  平台未知明说未知、按本地书库通用详情打开，绝不冒充番茄。 */
export interface DetailRoute {
  /** 传给详情弹窗的 bookId（外部平台保留前缀，后端据此走对应平台） */
  detailBookId: string;
  platform: string;
  platformText: string;
  /** true=平台未知，界面须明说 */
  unknownPlatform: boolean;
}

export function detailRouteFor(bookId: string, platform?: string | null): DetailRoute {
  const parsed = parseBookId(bookId);
  const p = normalizePlatform(platform) || parsed.platform;
  const detailBookId = p && p !== 'fanqie' && !bookId.startsWith(`${p}_`)
    ? `${p}_${parsed.rawId}`
    : parsed.progressKey;
  return {
    detailBookId,
    platform: p,
    platformText: platformLabel(p),
    unknownPlatform: !p,
  };
}

export const ACTIVE_NOVEL_STATUSES = new Set(['pending', 'downloading', 'analyzing']);
export const FINISHED_STATUSES = new Set([
  'completed',
  'completed_with_errors',
  'partial',
  'failed',
  'cancelled',
  'interrupted',
  'success',
]);

export function isFinishedStatus(status: string): boolean {
  return FINISHED_STATUSES.has(status);
}

/** 可清除集：partial / completed_with_errors 还能补全缺失章节，清历史不能删补全入口（与后端 CLEARABLE_STATUSES 同口径） */
export const CLEARABLE_STATUSES = new Set(['completed', 'failed', 'cancelled', 'interrupted', 'success']);

export function isClearableStatus(status: string): boolean {
  return CLEARABLE_STATUSES.has(status);
}

/** 清除历史：保留进行中与可补全的 partial。返回保留下来的任务（清除不伤活跃的单测锚点）。 */
export function keepActiveOnly<T extends { status: string }>(tasks: T[]): T[] {
  return tasks.filter((t) => !isClearableStatus(t.status));
}

export function countFinished<T extends { status: string }>(tasks: T[]): number {
  return tasks.filter((t) => isClearableStatus(t.status)).length;
}

/** 后端任务表一行（GET /downloader/tasks） */
export interface BackendTaskRow {
  task_key: string;
  kind: string;
  ref_id: string;
  title: string;
  platform: string;
  status: string;
  percent: number;
  current: number;
  total: number;
  message: string;
  dest_path: string;
  file_size: number;
  started_at: number;
  updated_at: number;
  finished_at: number;
}

export interface NovelTaskLike {
  bookId: string;
  bookName: string;
  platform?: string;
  status: string;
  percent: number;
  currentChapter: number;
  totalChapters: number;
  message: string;
  startedAt: number;
  elapsedSeconds: number;
  destPath?: string;
  sawAnalyzing?: boolean;
  sawLive?: boolean;
  maxChapters?: number;
}

/**
 * 历史对账（以后端为准）：
 * - 后端有的小说任务：状态/进度/平台/落点以它为准，本地标题/maxChapters 等补充；
 * - 本地有、后端没有的进行中：后端已无此任务 → 标 interrupted 可重试，不假装进行中
 *   （刚注册 25s 宽限内的除外，登记请求可能还在途）；
 * - 本地有、后端没有的已结束：保留（可能是后端表上线前的存量历史），平台未知明说。
 */
export function reconcileNovelTasks<T extends NovelTaskLike>(
  local: T[],
  backendRows: BackendTaskRow[],
  now: number,
  graceMs = 25000,
): T[] {
  const novelRows = backendRows.filter((r) => r.kind === 'novel');
  const byRef = new Map(novelRows.map((r) => [r.ref_id, r]));
  const seen = new Set<string>();
  const out: T[] = [];

  for (const t of local) {
    const row = byRef.get(t.bookId);
    if (row) {
      seen.add(row.ref_id);
      const backendActive = ACTIVE_NOVEL_STATUSES.has(row.status)
        || row.status === 'starting' || row.status === 'cancelling';
      out.push({
        ...t,
        bookName: row.title || t.bookName,
        platform: normalizePlatform(row.platform) || t.platform || '',
        status: row.status === 'starting' || row.status === 'cancelling' ? 'downloading' : row.status,
        percent: backendActive || isFinishedStatus(row.status) ? row.percent : t.percent,
        currentChapter: row.current || t.currentChapter,
        totalChapters: row.total || t.totalChapters,
        message: row.message || t.message,
        destPath: row.dest_path || t.destPath,
        startedAt: row.started_at ? row.started_at * 1000 : t.startedAt,
      });
    } else if (ACTIVE_NOVEL_STATUSES.has(t.status) && now - t.startedAt > graceMs) {
      out.push({
        ...t,
        status: 'interrupted',
        message: '任务已中断（后端已无此任务，可能已重启），可重试',
      });
    } else {
      out.push(t);
    }
  }

  // 后端有、本地没有（另一客户端发起/清过缓存）：补进来，历史跨端一致
  for (const row of novelRows) {
    if (seen.has(row.ref_id)) continue;
    out.push({
      bookId: row.ref_id,
      bookName: row.title || row.ref_id,
      platform: normalizePlatform(row.platform),
      status: row.status === 'starting' || row.status === 'cancelling' ? 'downloading' : row.status,
      percent: row.percent || 0,
      currentChapter: row.current || 0,
      totalChapters: row.total || 0,
      message: row.message || '',
      startedAt: row.started_at ? row.started_at * 1000 : now,
      elapsedSeconds: 0,
      destPath: row.dest_path || '',
    } as T);
  }

  out.sort((a, b) => b.startedAt - a.startedAt);
  return out.slice(0, 60);
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v >= 100 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}
