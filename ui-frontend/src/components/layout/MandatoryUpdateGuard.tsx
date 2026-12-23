/**
 * MandatoryUpdateGuard.tsx — 顶栏无感自动更新按钮（下载进度圆点 + 「更新」胶囊 + 悬浮更新日志卡片）
 *
 * 仅在正式打包桌面端（isPackaged === true）激活：
 * 1. 启动后自动检查更新并在后台静默下载（不弹窗打断写作，避免丢失未保存内容）；
 * 2. 下载中：在顶栏 GitHub 图标左侧显示绿色旋转进度圆点，鼠标悬停显示「正在下载更新... X.XMB / Y.YMB」；
 * 3. 下载完成：变为绿色「立即重启更新」胶囊按钮：
 *    - 点击：弹出更新日志卡片（版本号、发布日期、更新内容），内含
 *      「立即重启安装」（quitAndInstall，装完自动重开新版）与「稍后」；
 *    - 稍后：托盘真正退出时静默安装、不会自动重开（autoInstallOnAppQuit，
 *      关窗口进托盘不算退出、不会安装），文案明示不假提示。
 *
 * 热更新小补丁并入同一入口（不新开按钮/页面）：
 * 4. 整包优先：有整包新版（available/downloading/downloaded）时不查不应用补丁；
 *    整包检查结果 up-to-date 后才自动查一次补丁（每会话自动一次，自动应用，
 *    签名校验在后端）；用户手动点检查更新时，整包查完无新版也顺带查补丁。
 * 5. 补丁已应用：同一位置变「补丁已应用 · 立即重启」胶囊，点击弹出版本号与
 *    更新说明，内含「立即重启」（真重启桌面壳+后端）与「稍后」；
 *    旧桌面壳无 appRestart 通道时明示手动重启，不假装能一键重启；
 *    查到未应用：变可点击的「应用补丁」胶囊；
 *    手动查失败：message.warning 明示中文原因 + 「重试补丁」胶囊，不静默、不假成功；
 *    自动查失败（如网络慢超时）：不弹警告、不常驻重试胶囊吓人，下一轮整包
 *    轮询（约 15 分钟）自动再查；补丁已是最新/暂无补丁：不打扰
 *    （手动检查时与整包合并提示「已是最新」）。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { App as AntdApp, Popover, Tooltip } from 'antd';
import { CloudDownloadOutlined, LoadingOutlined, ReloadOutlined, SyncOutlined } from '@ant-design/icons';
import { APP_VERSION_FALLBACK, UPDATE_PROXY_BASE } from '@/config/appMeta';
import { beginExpectedBackendRestart, endExpectedBackendRestart } from '../../api/client';

interface UpdaterStatusPayload {
  stage: 'idle' | 'checking' | 'available' | 'up-to-date' | 'downloading' | 'downloaded' | 'error';
  version?: string;
  releaseNotes?: string;
  releaseDate?: string;
  percent?: number;
  transferred?: number;
  total?: number;
  message?: string;
  persistent?: boolean;
}

interface UpdaterShellBridge {
  kind?: string;
  getAppInfo?: () => Promise<{ name?: string; version?: string; isPackaged?: boolean }>;
  updaterCheck?: () => Promise<{ ok: boolean; reason?: string; version?: string; error?: string }>;
  updaterDownload?: () => Promise<{ ok: boolean; error?: string }>;
  updaterInstall?: () => Promise<{ ok: boolean; error?: string }>;
  /** 真重启整个软件（新桌面壳才有；旧壳 undefined，前端明示手动重启） */
  appRestart?: () => Promise<{ ok: boolean; error?: string }>;
  onUpdaterStatus?: (handler: (payload: UpdaterStatusPayload) => void) => () => void;
}

/** 热更新小补丁状态（后端 /api/settings/update/hot-check、hot-status 契约） */
type HotPatchStage = 'up-to-date' | 'available' | 'applied' | 'incompatible' | 'error';

interface HotPatchState {
  stage: HotPatchStage;
  version?: string;
  baseVersion?: string;
  releaseNotes?: string;
  message?: string;
  needsRestart?: boolean;
  currentVersion?: string;
  effectiveVersion?: string;
  retryable?: boolean;
}

interface HotPatchResponseData {
  stage?: string;
  version?: string;
  base_version?: string;
  release_notes?: string;
  message?: string;
  needs_restart?: boolean;
  current_version?: string;
  effective_version?: string;
  applied_patch_version?: string;
  /** 网络类失败：稍后自动再试即可，与真失败区分 */
  retryable?: boolean;
}

interface HotPatchResponse {
  success?: boolean;
  message?: string;
  data?: HotPatchResponseData;
}

const HOT_PATCH_STAGES: readonly string[] = ['up-to-date', 'available', 'applied', 'incompatible', 'error'];
const HOT_AUTO_CHECK_COOLDOWN_MS = 30 * 60 * 1000;
const UPDATE_LAST_CHECK_STORAGE_KEY = 'lizui:update-last-check';
const HOTPATCH_UPDATED_EVENT = 'lizui:hotpatch-updated';
const UPDATE_CHECK_META_EVENT = 'lizui:update-check-meta';

interface UpdateLastCheckRecord {
  at: number;
  ok: boolean;
  phase: 'whole' | 'patch';
  message: string;
  failCount: number;
  effectiveVersion?: string;
}

function persistLastCheckRecord(record: UpdateLastCheckRecord): void {
  try {
    window.sessionStorage.setItem(UPDATE_LAST_CHECK_STORAGE_KEY, JSON.stringify(record));
    window.dispatchEvent(new CustomEvent(UPDATE_CHECK_META_EVENT, { detail: record }));
  } catch (err) {
    console.warn('[AutoUpdate] 写入最近检查状态失败:', err);
  }
}

function formatClockHHMM(ts: number): string {
  return new Date(ts).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
}

/** 把后端 data 归一成前端状态；stage 不认识时返回 null（hot-status 的待重启态兜底认 applied） */
function normalizeHotPatch(data: HotPatchResponseData | undefined, fallbackMessage?: string): HotPatchState | null {
  if (!data) return null;
  let stage = data.stage || '';
  if (!HOT_PATCH_STAGES.includes(stage)) {
    if (data.needs_restart && (data.applied_patch_version || data.version)) {
      stage = 'applied';
    } else {
      return null;
    }
  }
  return {
    stage: stage as HotPatchStage,
    version: data.version || data.applied_patch_version || undefined,
    baseVersion: data.base_version || undefined,
    releaseNotes: data.release_notes || undefined,
    message: data.message || fallbackMessage || undefined,
    needsRestart: data.needs_restart,
    currentVersion: data.current_version || undefined,
    effectiveVersion: data.effective_version || undefined,
    retryable: data.retryable,
  };
}

/** 补丁版本号展示：纯数字开头补 v 前缀，其余（如日期型版本号）原样显示 */
function formatPatchVersion(version?: string): string {
  if (!version) return '';
  return /^\d/.test(version) ? `v${version}` : version;
}

/**
 * 更新类错误文案兜底中文化：整包/补丁任何一层漏出英文原文
 * （timed out、net::ERR_* 等）都不许原样甩给用户。
 */
function friendlyUpdateError(raw: string | undefined, fallback: string): string {
  const msg = String(raw || '').trim();
  if (!msg) return fallback;
  const lower = msg.toLowerCase();
  if (lower.includes('timed_out') || lower.includes('etimedout') || lower.includes('timeout') || lower.includes('timed out')) {
    return '连接更新服务器超时：网络慢，稍后会自动再试';
  }
  if (lower.includes('err_connection_closed') || lower.includes('err_connection_reset') || lower.includes('econnreset') || lower.includes('socket hang up')) {
    return '更新下载中途网络断开，请检查网络或代理后点击重试';
  }
  if (lower.includes('err_internet_disconnected') || lower.includes('err_name_not_resolved') || lower.includes('enotfound') || lower.includes('err_network_changed')) {
    return '当前网络不可用，请检查网络连接后点击重试';
  }
  if (lower.includes('err_proxy_') || lower.includes('err_tunnel_')) {
    return '网络代理连接失败，请检查代理设置后点击重试';
  }
  if (lower.includes('enospc') || lower.includes('no space')) {
    return '磁盘空间不足，请清理空间后点击重试';
  }
  if (lower.includes('eacces') || lower.includes('eperm') || lower.includes('ebusy')) {
    return '更新文件写入受限，请关闭杀毒拦截或稍后重试';
  }
  if (/[一-鿿]/.test(msg) && !/net::err_/i.test(msg)) {
    return msg;
  }
  return fallback;
}

function getUpdaterShell(): UpdaterShellBridge | undefined {
  if (typeof window === 'undefined') return undefined;
  return (window as unknown as { __LIZUI_SHELL__?: UpdaterShellBridge }).__LIZUI_SHELL__;
}

function formatMB(bytes?: number): string {
  if (!bytes || bytes <= 0) return '0.0MB';
  return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
}

function formatZhDate(raw?: string): string {
  if (!raw) return '';
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return '';
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`;
}

/** 轻量渲染 Release Markdown（标题、无序列表、行内加粗/代码），零额外依赖 */
function renderInline(text: string): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((seg, idx) => {
    if (seg.startsWith('**') && seg.endsWith('**') && seg.length > 4) {
      return <strong key={idx} style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>{seg.slice(2, -2)}</strong>;
    }
    if (seg.startsWith('`') && seg.endsWith('`') && seg.length > 2) {
      return (
        <code
          key={idx}
          style={{
            padding: '0 4px',
            borderRadius: 4,
            background: 'var(--ds-canvas)',
            fontSize: '0.92em',
          }}
        >
          {seg.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={idx}>{seg}</React.Fragment>;
  });
}

function ReleaseNotesView({ notes }: { notes: string }) {
  const lines = notes
    .split(/\r?\n/)
    .map((l) => l.trimEnd())
    .filter((l) => l.trim().length > 0);

  if (lines.length === 0) {
    return (
      <div style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', lineHeight: 1.65 }}>
        包含体验优化与稳定性修复，建议及时更新。
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {lines.map((line, i) => {
        const trimmed = line.trim();
        if (trimmed.startsWith('## ') || trimmed.startsWith('### ')) {
          const title = trimmed.replace(/^#{2,3}\s+/, '');
          return (
            <div
              key={i}
              style={{
                fontSize: 13,
                fontWeight: 600,
                color: 'var(--ds-text-primary)',
                marginTop: i === 0 ? 0 : 6,
              }}
            >
              {title}
            </div>
          );
        }
        if (/^[-*•]\s+/.test(trimmed)) {
          const isNested = /^\s{2,}[-*•]\s+/.test(line);
          const content = trimmed.replace(/^[-*•]\s+/, '');
          return (
            <div
              key={i}
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 6,
                paddingLeft: isNested ? 14 : 2,
                fontSize: 12.5,
                lineHeight: 1.6,
                color: 'var(--ds-text-secondary)',
              }}
            >
              <span style={{ color: 'var(--ds-text-tertiary)', lineHeight: 1.6 }}>•</span>
              <span style={{ flex: 1, minWidth: 0 }}>{renderInline(content)}</span>
            </div>
          );
        }
        return (
          <div key={i} style={{ fontSize: 12.5, lineHeight: 1.6, color: 'var(--ds-text-secondary)' }}>
            {renderInline(trimmed)}
          </div>
        );
      })}
    </div>
  );
}

export const MandatoryUpdateGuard: React.FC = () => {
  const { message } = AntdApp.useApp();
  const [isPackaged, setIsPackaged] = useState(false);
  const [currentVersion, setCurrentVersion] = useState(APP_VERSION_FALLBACK);
  const currentVersionRef = useRef(APP_VERSION_FALLBACK);
  const [status, setStatus] = useState<UpdaterStatusPayload>({ stage: 'idle' });
  const [latestVersion, setLatestVersion] = useState('');
  const [releaseNotes, setReleaseNotes] = useState('');
  const [releaseDate, setReleaseDate] = useState('');
  const [hasUpdate, setHasUpdate] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [hotPopoverOpen, setHotPopoverOpen] = useState(false);
  const [updatePopoverOpen, setUpdatePopoverOpen] = useState(false);
  const hasUpdateRef = useRef(false);
  const stageRef = useRef<UpdaterStatusPayload['stage']>('idle');
  const lastAutoCheckAtRef = useRef(0);
  const metaFetchedRef = useRef(false);
  const manualCheckRef = useRef(false);
  /** 已下载待安装状态快照：复核「有没有更新的版本」时用它把界面恢复回「更新」按钮 */
  const downloadedStageRef = useRef<UpdaterStatusPayload | null>(null);
  /** 热更新小补丁状态（与整包共用顶栏同一入口，整包优先展示） */
  const [hotPatch, setHotPatch] = useState<HotPatchState | null>(null);
  const [hotChecking, setHotChecking] = useState(false);
  const [downloadingRequested, setDownloadingRequested] = useState(false);
  const [lastCheckedAt, setLastCheckedAt] = useState<number | null>(null);
  const checkingRef = useRef(false);
  const hotPatchRef = useRef<HotPatchState | null>(null);
  const hotCheckingRef = useRef(false);
  /** 补丁自动检查冷却时间戳（30 分钟冷却，替代旧会话单次布尔锁，长驻用户也能收到新补丁） */
  const lastHotAutoCheckAtRef = useRef(0);
  const autoFailCountRef = useRef(0);
  const [lastAutoError, setLastAutoError] = useState<{ at: number; phase: 'whole' | 'patch'; message: string; failCount: number } | null>(null);
  const restartFallbackTimerRef = useRef<number | null>(null);
  const installFallbackTimerRef = useRef<number | null>(null);

  const recordCheckOutcome = useCallback(
    (ok: boolean, phase: 'whole' | 'patch', msg: string, effectiveVersion?: string) => {
      const now = Date.now();
      if (ok) {
        autoFailCountRef.current = 0;
        setLastAutoError(null);
        persistLastCheckRecord({ at: now, ok: true, phase, message: msg, failCount: 0, effectiveVersion });
      } else {
        autoFailCountRef.current += 1;
        const failCount = autoFailCountRef.current;
        setLastAutoError({ at: now, phase, message: msg, failCount });
        persistLastCheckRecord({ at: now, ok: false, phase, message: msg, failCount, effectiveVersion });
      }
    },
    [],
  );

  const fetchReleaseMeta = useCallback(async () => {
    if (metaFetchedRef.current) return;
    metaFetchedRef.current = true;
    try {
      // 只读更新日志，15 秒拿不到就放弃（失败静默，不影响更新本身）
      const resp = await fetch(`${UPDATE_PROXY_BASE}/latest-meta`, {
        cache: 'no-store',
        signal: AbortSignal.timeout(15_000),
      });
      if (!resp.ok) return;
      const data = await resp.json() as { version?: string; releaseNotes?: string; notes?: string; publishedAt?: string };
      const notesText = data.releaseNotes || data.notes || '';
      if (data.version) setLatestVersion((prev) => prev || data.version || '');
      if (notesText) setReleaseNotes((prev) => prev || notesText);
      if (data.publishedAt) setReleaseDate((prev) => prev || data.publishedAt || '');
    } catch (err) {
      console.warn('[AutoUpdate] 读取更新日志失败:', err);
    }
  }, []);

  const applyHotPatchState = useCallback((next: HotPatchState | null) => {
    hotPatchRef.current = next;
    setHotPatch(next);
  }, []);

  /**
   * 查热更新小补丁并自动应用（apply: true，签名校验在后端，用户只需重启生效）。
   * 只在整包确认无新版后调用：有整包新版时直接跳过（整包优先，不查不应用）。
   * 自动调用每会话只跑一次；手动调用（手动检查更新顺带 / 点「应用补丁」）每次都跑。
   */
  const checkHotPatch = useCallback(async (manual: boolean, wholeVersion?: string) => {
    if (hasUpdateRef.current) return;
    const curStage = stageRef.current;
    if (curStage === 'available' || curStage === 'downloading' || curStage === 'downloaded') return;
    if (hotCheckingRef.current) return;
    if (!manual && Date.now() - lastHotAutoCheckAtRef.current < HOT_AUTO_CHECK_COOLDOWN_MS) return;
    lastHotAutoCheckAtRef.current = Date.now();
    hotCheckingRef.current = true;
    setHotChecking(true);
    // 失败呈现分档：自动查遇网络类失败不弹窗打扰写作，但记录时间/原因/连续次数供悬停与设置页明示，
    // 并清零冷却时间戳等下一轮 15 分钟轮询重试；手动查或验签/应用真失败则弹窗明示 + 重试入口。
    const handleHotError = (rawMsg: string | undefined, data?: HotPatchResponseData) => {
      const errMsg = friendlyUpdateError(rawMsg, '补丁检查失败，请稍后重试');
      recordCheckOutcome(false, 'patch', errMsg, data?.effective_version || hotPatchRef.current?.effectiveVersion);
      if (!manual && data?.retryable === true) {
        lastHotAutoCheckAtRef.current = 0;
        console.warn('[AutoUpdate] 补丁自动检查失败，稍后自动再试:', errMsg);
        return;
      }
      applyHotPatchState({
        stage: 'error',
        message: errMsg,
        version: data?.version || data?.applied_patch_version || undefined,
        currentVersion: data?.current_version || undefined,
        effectiveVersion: data?.effective_version || undefined,
        retryable: data?.retryable,
      });
      message.warning(errMsg);
    };
    try {
      const resp = await fetch('/api/settings/update/hot-check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ apply: true }),
        // 后端最坏：查 meta 60s×2 次 + 下载 120s，前端兜底 5 分钟防本地服务卡死
        signal: AbortSignal.timeout(300_000),
      });
      const payload = (await resp.json().catch(() => null)) as HotPatchResponse | null;
      const data = payload?.data;
      const normalized = normalizeHotPatch(data, payload?.message);
      if (!resp.ok || payload?.success === false || !normalized) {
        handleHotError(data?.message || payload?.message, data);
        return;
      }
      if (normalized.stage === 'error') {
        handleHotError(normalized.message, data);
        return;
      }
      const prev = hotPatchRef.current;
      applyHotPatchState(normalized);
      recordCheckOutcome(
        true,
        'patch',
        normalized.message || (normalized.stage === 'applied' ? '补丁已应用，待重启生效' : '已是最新'),
        normalized.effectiveVersion || normalized.version,
      );
      const versionLabel = normalized.version ? ` ${formatPatchVersion(normalized.version)}` : '';
      if (normalized.stage === 'applied') {
        // 同一补丁重复查到已应用时不重复弹（胶囊常驻明示）；新应用或手动查才提示
        const isNewlyApplied = !(prev?.stage === 'applied' && prev.version === normalized.version);
        if (manual || isNewlyApplied) {
          message.success(`补丁${versionLabel}已应用，重启软件后生效`);
        }
      } else if (normalized.stage === 'available') {
        // 已带 apply:true 仍返回 available = 查到但未应用，顶栏变可点击「应用补丁」胶囊
        if (manual) {
          message.info(normalized.message || `发现补丁${versionLabel}，点击顶栏「应用补丁」即可应用`);
        }
      } else if (normalized.stage === 'incompatible') {
        // 与当前整包版本不兼容的补丁用户无从处理（整包更新时会一并带上）：
        // 自动查只在图标悬停提示里明示不弹警告，手动查才明示原因
        if (manual) {
          message.warning(normalized.message || '补丁与当前版本不兼容，已跳过');
        }
      } else if (normalized.stage === 'up-to-date' && manual) {
        // 与整包手动检查合并成一条「已是最新」，不各弹一条
        const verLabel = normalized.effectiveVersion
          ? formatPatchVersion(normalized.effectiveVersion)
          : `v${wholeVersion || normalized.currentVersion || currentVersionRef.current}`;
        message.success(`当前已是最新版本 ${verLabel}`);
      }
    } catch (err) {
      console.warn('[AutoUpdate] 补丁检查异常:', err);
      const isTimeout = err instanceof Error && err.name === 'TimeoutError';
      handleHotError(
        isTimeout
          ? '查补丁超时：网络慢，稍后会自动再试'
          : '补丁检查失败：无法连接本地服务，稍后会自动再试',
        { retryable: true },
      );
    } finally {
      hotCheckingRef.current = false;
      setHotChecking(false);
    }
  }, [message, applyHotPatchState]);

  /**
   * 启动时读一次补丁状态：只承接「已应用待重启」（立刻明示胶囊）和生效版本号。
   * available 不在此承接——整包检查未出结果前不能抢先应用，等整包 up-to-date 后
   * 由 checkHotPatch 自动应用；error 多为上次残留，也等本轮检查结果说话。
   * 读取失败不弹提示（随后的 hot-check 会明示），只记日志。
   */
  const fetchHotStatus = useCallback(async (force = false) => {
    try {
      // 本地读状态、不联网，10 秒兜底防本地服务卡死拖住启动
      const resp = await fetch('/api/settings/update/hot-status', {
        cache: 'no-store',
        signal: AbortSignal.timeout(10_000),
      });
      if (!resp.ok) return;
      const payload = (await resp.json().catch(() => null)) as HotPatchResponse | null;
      if (!payload || payload.success === false) return;
      const normalized = normalizeHotPatch(payload.data, payload.message);
      if (!normalized || (!force && hotPatchRef.current)) return;
      if (normalized.stage === 'applied' && normalized.needsRestart !== false) {
        applyHotPatchState(normalized);
      } else if (normalized.effectiveVersion) {
        applyHotPatchState({
          stage: 'up-to-date',
          currentVersion: normalized.currentVersion,
          effectiveVersion: normalized.effectiveVersion,
        });
      }
    } catch (err) {
      console.warn('[AutoUpdate] 读取补丁状态失败:', err);
    }
  }, [applyHotPatchState]);

  /**
   * 热补丁「立即重启」：优先桌面壳真重启整个软件（relaunch）。
   * 旧桌面壳没有 appRestart 通道时走可热更的后端自重启：补丁生效实际只需
   * 后端重启（overlay 加载）+ 前端刷新。后端退出后桌面壳看门狗同端口拉起，
   * 前端轮询 health：先确认断开、再确认恢复，然后自动刷新页面。
   * 任一步失败明示手动重启，绝不假装已重启。
   */
  const handleRestartApp = useCallback(() => {
    if (restarting) return;
    const shell = getUpdaterShell();
    if (!shell?.appRestart) {
      // 先开预期重启窗：后端按计划退出到看门狗拉起之间 health 必然探不通，
      // 全局心跳/请求报错不许把这次瞬断弹成「无法连接到后端服务」
      beginExpectedBackendRestart(90_000);
      setRestarting(true);
      void (async () => {
        try {
          const resp = await fetch('/api/settings/update/restart-backend', { method: 'POST' });
          const data = await resp.json().catch(() => null);
          if (!resp.ok || !data?.success) {
            throw new Error(data?.message || '后端重启请求失败');
          }
          message.info('正在重启，恢复后自动刷新…');
          const deadline = Date.now() + 90_000;
          let sawDown = false;
          while (Date.now() < deadline) {
            await new Promise((r) => window.setTimeout(r, 1000));
            try {
              const h = await fetch('/api/health', { cache: 'no-store' });
              if (h.ok && sawDown) {
                window.location.reload();
                return;
              }
              if (!h.ok) sawDown = true;
            } catch {
              sawDown = true;
            }
          }
          endExpectedBackendRestart();
          setRestarting(false);
          message.warning('后端重启超时，请手动重启：托盘图标右键「退出梨白」后再打开');
        } catch (err) {
          console.warn('[AutoUpdate] 后端自重启失败:', err);
          endExpectedBackendRestart();
          setRestarting(false);
          message.warning('一键重启失败，请手动重启：托盘图标右键「退出梨白」后再打开');
        }
      })();
      return;
    }
    beginExpectedBackendRestart(25_000);
    setRestarting(true);
    const clearRestartFallback = () => {
      if (restartFallbackTimerRef.current !== null) {
        window.clearTimeout(restartFallbackTimerRef.current);
        restartFallbackTimerRef.current = null;
      }
    };
    clearRestartFallback();
    void Promise.resolve(shell.appRestart())
      .then((res) => {
        if (res && !res.ok) {
          clearRestartFallback();
          endExpectedBackendRestart();
          setRestarting(false);
          message.warning(friendlyUpdateError(res.error, '重启失败，请手动重启软件'));
        }
      })
      .catch((err) => {
        console.warn('[AutoUpdate] 立即重启异常:', err);
        clearRestartFallback();
        endExpectedBackendRestart();
        setRestarting(false);
        message.warning('重启失败，请手动重启软件');
      });
    // 真重启几秒内进程就退了；20 秒还活着说明没重启成，别卡在「正在重启」
    restartFallbackTimerRef.current = window.setTimeout(() => {
      restartFallbackTimerRef.current = null;
      endExpectedBackendRestart();
      setRestarting(false);
      message.warning('软件未重启，请手动重启：托盘图标右键「退出梨白」后再打开');
    }, 20_000);
  }, [message, restarting]);

  /** 整包「立即重启安装」：quitAndInstall 静默安装并自动重开新版 */
  const handleInstallUpdate = useCallback(() => {
    if (installing) return;
    beginExpectedBackendRestart(25_000);
    setInstalling(true);
    const clearInstallFallback = () => {
      if (installFallbackTimerRef.current !== null) {
        window.clearTimeout(installFallbackTimerRef.current);
        installFallbackTimerRef.current = null;
      }
    };
    clearInstallFallback();
    void Promise.resolve(getUpdaterShell()?.updaterInstall?.())
      .then((res) => {
        if (res && !res.ok) {
          clearInstallFallback();
          endExpectedBackendRestart();
          setInstalling(false);
          message.warning(friendlyUpdateError(res.error, '启动安装失败，请稍后重试'));
        }
      })
      .catch((err) => {
        console.warn('[AutoUpdate] 启动安装异常:', err);
        clearInstallFallback();
        endExpectedBackendRestart();
        setInstalling(false);
        message.warning('启动安装失败，请稍后重试');
      });
    installFallbackTimerRef.current = window.setTimeout(() => {
      installFallbackTimerRef.current = null;
      endExpectedBackendRestart();
      setInstalling(false);
      message.warning('重启安装未启动，软件未重启，请重试');
    }, 20_000);
  }, [installing, message]);

  /** 顶栏发现整包新版后一键下载（此前顶栏只转圈假装下载，须去设置页点下载） */
  const handleDownloadUpdate = useCallback(() => {
    if (downloadingRequested) return;
    setDownloadingRequested(true);
    void Promise.resolve(getUpdaterShell()?.updaterDownload?.())
      .then((res) => {
        if (res && !res.ok) {
          setDownloadingRequested(false);
          message.warning(friendlyUpdateError(res.error, '下载更新失败，请稍后重试'));
        }
      })
      .catch((err) => {
        console.warn('[AutoUpdate] 启动下载异常:', err);
        setDownloadingRequested(false);
        message.warning('下载更新失败，请稍后重试');
      });
  }, [downloadingRequested, message]);

  const triggerCheck = useCallback(async (manual = false) => {
    const shell = getUpdaterShell();
    if (!shell?.updaterCheck) return;
    if (checkingRef.current) {
      // 已有检查在跑不重复请求；手动点击只升级为手动，照样给结果反馈
      if (manual) manualCheckRef.current = true;
      return;
    }
    if (!manual) {
      const curStage = stageRef.current;
      // 2026-12-09：已下载但还没重启时也要继续检查——期间可能又发了新版本，
      // 只装旧待装包会表现为「一次只前进一个版本」。下载中/检查中仍不重复触发。
      const canRefreshDownloaded = curStage === 'downloaded';
      if ((hasUpdateRef.current && !canRefreshDownloaded) || curStage === 'checking' || curStage === 'downloading') {
        return;
      }
      lastAutoCheckAtRef.current = Date.now();
    }
    checkingRef.current = true;
    manualCheckRef.current = manual;
    if (manual) {
      stageRef.current = 'checking';
      setStatus({ stage: 'checking' });
    }
    try {
      const res = await shell.updaterCheck();
      if (res && !res.ok) {
        const wasManual = manualCheckRef.current || manual;
        manualCheckRef.current = false;
        const errMsg = friendlyUpdateError(res.error, '检查更新失败，请稍后重试');
        recordCheckOutcome(false, 'whole', errMsg, hotPatchRef.current?.effectiveVersion);
        const nextStage: UpdaterStatusPayload['stage'] = hasUpdateRef.current ? 'error' : 'idle';
        stageRef.current = nextStage;
        setStatus(hasUpdateRef.current ? { stage: 'error', message: errMsg } : { stage: 'idle' });
        // P1-2 修复：整包检查失败（未发现整包新版）时降级继续查补丁，不被整包通道连带堵死
        if (!hasUpdateRef.current) {
          void checkHotPatch(wasManual);
        } else if (wasManual) {
          message.warning(errMsg);
        }
      }
    } catch (err) {
      console.warn('[AutoUpdate] 检查更新调用异常:', err);
      const wasManual = manualCheckRef.current || manual;
      manualCheckRef.current = false;
      recordCheckOutcome(false, 'whole', '检查更新失败，请稍后重试', hotPatchRef.current?.effectiveVersion);
      const nextStage: UpdaterStatusPayload['stage'] = hasUpdateRef.current ? 'error' : 'idle';
      stageRef.current = nextStage;
      setStatus(hasUpdateRef.current ? { stage: 'error', message: '检查更新失败，请稍后重试' } : { stage: 'idle' });
      if (!hasUpdateRef.current) {
        void checkHotPatch(wasManual);
      } else if (wasManual) {
        message.warning('检查更新失败，请稍后重试');
      }
    } finally {
      checkingRef.current = false;
      setLastCheckedAt(Date.now());
    }
  }, [message, checkHotPatch, recordCheckOutcome]);

  useEffect(() => {
    const shell = getUpdaterShell();
    if (!shell || shell.kind !== 'electron') return;

    let cancelled = false;
    let pollTimer: number | null = null;
    let bootTimer: number | null = null;
    let listenersAttached = false;

    const handleResumeCheck = () => {
      if (cancelled || document.hidden) return;
      if (Date.now() - lastAutoCheckAtRef.current < 5 * 60 * 1000) return;
      void triggerCheck(false);
    };

    const unsub = shell.onUpdaterStatus?.((payload) => {
      if (cancelled) return;
      const prevStage = stageRef.current;
      stageRef.current = payload.stage;
      setStatus(payload);
      if (payload.version) setLatestVersion(payload.version);
      if (payload.releaseNotes) setReleaseNotes(payload.releaseNotes);
      if (payload.releaseDate) setReleaseDate(payload.releaseDate);
      if (payload.stage === 'downloaded') {
        downloadedStageRef.current = payload;
      } else if (payload.stage === 'available' || payload.stage === 'downloading') {
        // 开始下载新包：旧的待装包快照作废
        downloadedStageRef.current = null;
      }
      if (
        payload.stage === 'available' ||
        payload.stage === 'downloading' ||
        payload.stage === 'downloaded'
      ) {
        manualCheckRef.current = false;
        hasUpdateRef.current = true;
        setHasUpdate(true);
        void fetchReleaseMeta();
      } else if (payload.stage === 'up-to-date') {
        const wasManual = manualCheckRef.current;
        manualCheckRef.current = false;
        // 待装包还在，只是复核后没有更新的版本：恢复「下载完成」态。
        // 不恢复的话界面会被降级成「重试更新」，已下载的更新被藏起来。
        if (hasUpdateRef.current && prevStage === 'downloaded' && downloadedStageRef.current) {
          stageRef.current = 'downloaded';
          setStatus(downloadedStageRef.current);
          if (wasManual) {
            message.success(`当前已是最新版本 v${payload.version || currentVersionRef.current}`);
          }
        } else if (!hasUpdateRef.current) {
          // 整包无新版才顺带查补丁：自动每会话一次，手动每次都查；
          // 手动的「已是最新」提示等补丁结果合并成一条（checkHotPatch 内弹）
          void checkHotPatch(wasManual, payload.version);
        } else if (wasManual) {
          message.success(`当前已是最新版本 v${payload.version || currentVersionRef.current}`);
        }
      } else if (payload.stage === 'error') {
        if (payload.persistent) {
          hasUpdateRef.current = true;
          setHasUpdate(true);
          message.error(
            friendlyUpdateError(payload.message, '上次自动更新未能完成，请点击重试重新安装'),
            6,
          );
        } else {
          const wasManual = manualCheckRef.current;
          manualCheckRef.current = false;
          const errMsg = friendlyUpdateError(payload.message, '检查更新失败，请稍后重试');
          recordCheckOutcome(false, 'whole', errMsg, hotPatchRef.current?.effectiveVersion);
          if (!hasUpdateRef.current) {
            void checkHotPatch(wasManual);
          } else if (wasManual) {
            message.warning(errMsg);
          }
        }
      }
    });

    shell.getAppInfo?.().then((info) => {
      if (cancelled || !info) return;
      if (info.version) {
        currentVersionRef.current = info.version;
        setCurrentVersion(info.version);
      }
      if (info.isPackaged) {
        setIsPackaged(true);
        // 先读补丁状态：上次已应用待重启的补丁立刻在顶栏明示，不等整包检查
        void fetchHotStatus();
        // 打开软件立刻查（不再等 2 秒），尽快知道有没有更新
        void triggerCheck(false);
        // 每 15 分钟静默轮询（此前 2 分钟一次、每轮并发探 5 节点，请求过密）+ 切回前台 5 分钟冷却
        pollTimer = window.setInterval(() => {
          if (!document.hidden) {
            void triggerCheck(false);
          }
        }, 15 * 60 * 1000);
        window.addEventListener('focus', handleResumeCheck);
        document.addEventListener('visibilitychange', handleResumeCheck);
        listenersAttached = true;
      }
    }).catch((err) => {
      console.warn('[AutoUpdate] 读取应用信息失败:', err);
    });

    const handleExternalHotPatchUpdate = () => {
      if (!cancelled) {
        void fetchHotStatus(true);
      }
    };
    window.addEventListener(HOTPATCH_UPDATED_EVENT, handleExternalHotPatchUpdate);

    return () => {
      cancelled = true;
      unsub?.();
      window.removeEventListener(HOTPATCH_UPDATED_EVENT, handleExternalHotPatchUpdate);
      if (bootTimer !== null) window.clearTimeout(bootTimer);
      if (pollTimer !== null) window.clearInterval(pollTimer);
      if (restartFallbackTimerRef.current !== null) {
        window.clearTimeout(restartFallbackTimerRef.current);
        restartFallbackTimerRef.current = null;
      }
      if (installFallbackTimerRef.current !== null) {
        window.clearTimeout(installFallbackTimerRef.current);
        installFallbackTimerRef.current = null;
      }
      if (listenersAttached) {
        window.removeEventListener('focus', handleResumeCheck);
        document.removeEventListener('visibilitychange', handleResumeCheck);
      }
    };
  }, [triggerCheck, fetchReleaseMeta, fetchHotStatus, checkHotPatch, recordCheckOutcome, message]);

  if (!isPackaged) {
    return null;
  }

  // 0. 暂无整包新版本：同一入口按补丁状态明示（已应用待重启 / 可应用 / 失败重试），
  //    无补丁动态时是常驻「检查更新」图标按钮（样式与右侧 GitHub/主题按钮对齐，
  //    点击手动检查整包，查完无新版顺带查补丁）
  if (!hasUpdate) {
    const isChecking = status.stage === 'checking' || hotChecking;
    const hotVersionLabel = hotPatch?.version ? formatPatchVersion(hotPatch.version) : '';

    const hotPopover = (title: string, footer: string, actions?: React.ReactNode) => (
      <div style={{ width: 316, maxWidth: '80vw' }}>
        <div
          style={{
            paddingBottom: 10,
            marginBottom: 10,
            borderBottom: '1px solid var(--ds-border)',
          }}
        >
          <div style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>{title}</div>
          {hotPatch?.baseVersion && (
            <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
              适用于 v{hotPatch.baseVersion}
            </div>
          )}
        </div>
        <div style={{ maxHeight: 260, overflowY: 'auto', paddingRight: 4 }}>
          <ReleaseNotesView notes={hotPatch?.releaseNotes || ''} />
        </div>
        <div
          style={{
            marginTop: 10,
            paddingTop: 8,
            borderTop: '1px solid var(--ds-border)',
            fontSize: 11.5,
            color: 'var(--ds-text-tertiary)',
          }}
        >
          {footer}
        </div>
        {actions}
      </div>
    );

    const hotCapsuleStyle: React.CSSProperties = {
      display: 'inline-flex',
      alignItems: 'center',
      justifyContent: 'center',
      gap: 4,
      height: 22,
      padding: '0 10px',
      borderRadius: 999,
      fontSize: 11.5,
      fontWeight: 600,
      lineHeight: 1,
      whiteSpace: 'nowrap',
      flexShrink: 0,
      transition: 'opacity 150ms ease, transform 120ms ease',
    };

    // 0a. 补丁已应用、重启生效：点击弹出说明，「立即重启」真重启整个软件，「稍后」继续写作，
    //     并保留「重新检查更新」入口，避免待重启胶囊占用顶栏后无法手动检查新版本/新补丁。
    if (hotPatch?.stage === 'applied' && hotPatch.needsRestart !== false) {
      const restartFooter = lastAutoError
        ? `重启软件后生效。上次自动检查失败（${formatClockHHMM(lastAutoError.at)}）：${lastAutoError.message}`
        : '重启软件后生效。点「立即重启」马上重开软件；选「稍后」可继续写作，方便时再重启';
      const restartActions = (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 12 }}>
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              disabled={restarting}
              onClick={handleRestartApp}
              style={{
                flex: 1,
                height: 30,
                borderRadius: 8,
                border: 'none',
                background: 'var(--ds-success)',
                color: 'var(--ds-text-inverse)',
                fontSize: 13,
                fontWeight: 600,
                cursor: restarting ? 'wait' : 'pointer',
                opacity: restarting ? 0.8 : 1,
              }}
            >
              {restarting ? '正在重启...' : '立即重启'}
            </button>
            <button
              type="button"
              disabled={restarting}
              onClick={() => setHotPopoverOpen(false)}
              style={{
                flex: 1,
                height: 30,
                borderRadius: 8,
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-surface)',
                color: 'var(--ds-text-secondary)',
                fontSize: 13,
                cursor: restarting ? 'wait' : 'pointer',
              }}
            >
              稍后
            </button>
          </div>
          <button
            type="button"
            disabled={restarting || isChecking}
            onClick={() => {
              setHotPopoverOpen(false);
              void triggerCheck(true);
            }}
            style={{
              width: '100%',
              height: 28,
              borderRadius: 8,
              border: '1px solid var(--ds-border)',
              background: 'transparent',
              color: 'var(--ds-text-secondary)',
              fontSize: 12,
              cursor: restarting || isChecking ? 'wait' : 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 4,
            }}
          >
            {isChecking ? <SyncOutlined spin style={{ fontSize: 11 }} /> : <ReloadOutlined style={{ fontSize: 11 }} />}
            <span>{isChecking ? '正在检查更新...' : '重新检查更新'}</span>
          </button>
        </div>
      );
      return (
        <Popover
          content={hotPopover(
            hotVersionLabel ? `补丁 ${hotVersionLabel} 已应用` : '补丁已应用',
            restartFooter,
            restartActions,
          )}
          trigger="click"
          open={hotPopoverOpen}
          onOpenChange={setHotPopoverOpen}
          placement="bottomRight"
        >
          <button
            type="button"
            style={{
              ...hotCapsuleStyle,
              border: '1px solid var(--ds-success-border)',
              background: 'var(--ds-success-bg)',
              color: 'var(--ds-success)',
              cursor: 'pointer',
            }}
          >
            {restarting ? '正在重启...' : '补丁已应用 · 立即重启'}
          </button>
        </Popover>
      );
    }

    // 0b. 查到补丁但未应用：可点击应用（应用后同样重启生效）
    if (hotPatch?.stage === 'available') {
      return (
        <Popover
          content={hotPopover(
            hotVersionLabel ? `发现补丁 ${hotVersionLabel}` : '发现可用补丁',
            hotPatch.message || '点击「应用补丁」立即应用，应用后重启软件生效',
          )}
          trigger="hover"
          placement="bottomRight"
          mouseEnterDelay={0.12}
          mouseLeaveDelay={0.2}
        >
          <button
            type="button"
            disabled={hotChecking}
            onClick={() => void checkHotPatch(true)}
            style={{
              ...hotCapsuleStyle,
              border: 'none',
              background: 'var(--ds-success)',
              color: 'var(--ds-text-inverse)',
              fontSize: 12,
              cursor: hotChecking ? 'wait' : 'pointer',
              opacity: hotChecking ? 0.8 : 1,
            }}
          >
            {hotChecking ? '应用中...' : '应用补丁'}
          </button>
        </Popover>
      );
    }

    // 0c. 补丁检查/应用失败：原因已 message.warning 明示，这里常驻重试入口（整包先行再补丁）
    if (hotPatch?.stage === 'error') {
      const errorTip = hotPatch.message || '补丁检查失败，点击重试';
      return (
        <Tooltip title={errorTip} placement="bottomRight">
          <button
            type="button"
            disabled={isChecking}
            onClick={() => void triggerCheck(true)}
            aria-label={errorTip}
            style={{
              ...hotCapsuleStyle,
              padding: '0 8px',
              border: '1px solid var(--ds-warning-border)',
              background: 'var(--ds-warning-bg)',
              color: 'var(--ds-text-secondary)',
              fontWeight: 500,
              cursor: isChecking ? 'wait' : 'pointer',
            }}
          >
            {isChecking ? (
              <SyncOutlined spin style={{ fontSize: 11 }} />
            ) : (
              <ReloadOutlined style={{ fontSize: 11 }} />
            )}
            <span>重试补丁</span>
          </button>
        </Tooltip>
      );
    }

    // 0d. 无补丁动态：常驻检查更新图标；悬停提示带上补丁生效版本 / 不兼容说明 / 最近自动检查失败原因
    const patchNote =
      hotPatch?.stage === 'incompatible'
        ? `；${hotPatch.message || '补丁与当前版本不兼容，已跳过'}`
        : hotPatch?.effectiveVersion && hotPatch.effectiveVersion !== currentVersion
          ? `，补丁 ${formatPatchVersion(hotPatch.effectiveVersion)}`
          : '';
    const autoErrorNote = lastAutoError
      ? `；上次自动检查失败（${formatClockHHMM(lastAutoError.at)}）：${lastAutoError.message}，点击重试`
      : '';
    const showAutoFailDot = !isChecking && Boolean(lastAutoError && lastAutoError.failCount >= 2);
    const idleTip = isChecking
      ? hotChecking && status.stage !== 'checking'
        ? '正在检查补丁...'
        : '正在检查更新...'
      : `检查更新（当前 v${currentVersion}${patchNote}${lastCheckedAt ? `，上次检查 ${formatClockHHMM(lastCheckedAt)}` : ''}${autoErrorNote}）`;
    return (
      <Tooltip title={idleTip} placement="bottomRight" mouseEnterDelay={0.35}>
        <button
          type="button"
          className="ds-topbar-icon-btn"
          disabled={isChecking}
          onClick={() => void triggerCheck(true)}
          aria-label={idleTip}
          style={{ position: 'relative' }}
        >
          {isChecking ? (
            <SyncOutlined spin style={{ fontSize: 15 }} />
          ) : (
            <CloudDownloadOutlined style={{ fontSize: 16 }} />
          )}
          {showAutoFailDot && (
            <span
              aria-hidden="true"
              style={{
                position: 'absolute',
                top: 4,
                right: 4,
                width: 6,
                height: 6,
                borderRadius: '50%',
                background: 'var(--ds-warning)',
              }}
            />
          )}
        </button>
      </Tooltip>
    );
  }

  const isDownloaded = status.stage === 'downloaded';
  const isError = status.stage === 'error';

  // 1. 下载完成：绿色「立即重启更新」胶囊，点击弹出更新日志，
  //    「立即重启安装」装完自动重开；「稍后」托盘退出时静默安装不重开（明示）
  if (isDownloaded) {
    const dateLabel = formatZhDate(releaseDate);
    const popoverContent = (
      <div style={{ width: 316, maxWidth: '80vw' }}>
        <div
          style={{
            paddingBottom: 10,
            marginBottom: 10,
            borderBottom: '1px solid var(--ds-border)',
          }}
        >
          <div style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            {latestVersion ? `v${latestVersion} 更新日志` : '新版本更新日志'}
          </div>
          {dateLabel && (
            <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
              {dateLabel}
            </div>
          )}
        </div>
        <div
          style={{
            maxHeight: 260,
            overflowY: 'auto',
            paddingRight: 4,
          }}
        >
          <ReleaseNotesView notes={releaseNotes} />
        </div>
        <div
          style={{
            marginTop: 10,
            paddingTop: 8,
            borderTop: '1px solid var(--ds-border)',
            fontSize: 11.5,
            color: 'var(--ds-text-tertiary)',
          }}
        >
          点「立即重启安装」马上装并自动重开新版；选「稍后」则在托盘真正退出时静默安装、不会自动重开（关窗口进托盘不会安装）
        </div>
        <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
          <button
            type="button"
            disabled={installing}
            onClick={handleInstallUpdate}
            style={{
              flex: 1,
              height: 30,
              borderRadius: 8,
              border: 'none',
              background: 'var(--ds-success)',
              color: 'var(--ds-text-inverse)',
              fontSize: 13,
              fontWeight: 600,
              cursor: installing ? 'wait' : 'pointer',
              opacity: installing ? 0.8 : 1,
            }}
          >
            {installing ? '正在重启...' : '立即重启安装'}
          </button>
          <button
            type="button"
            disabled={installing}
            onClick={() => setUpdatePopoverOpen(false)}
            style={{
              flex: 1,
              height: 30,
              borderRadius: 8,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)',
              color: 'var(--ds-text-secondary)',
              fontSize: 13,
              cursor: installing ? 'wait' : 'pointer',
            }}
          >
            稍后
          </button>
        </div>
      </div>
    );

    return (
      <Popover
        content={popoverContent}
        trigger="click"
        open={updatePopoverOpen}
        onOpenChange={setUpdatePopoverOpen}
        placement="bottomRight"
      >
        <button
          type="button"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            height: 22,
            padding: '0 10px',
            borderRadius: 999,
            border: 'none',
            background: 'var(--ds-success)',
            color: 'var(--ds-text-inverse)',
            fontSize: 12,
            fontWeight: 600,
            lineHeight: 1,
            cursor: installing ? 'wait' : 'pointer',
            whiteSpace: 'nowrap',
            opacity: installing ? 0.8 : 1,
            transition: 'opacity 150ms ease, transform 120ms ease',
          }}
        >
          {installing ? '正在重启...' : '立即重启更新'}
        </button>
      </Popover>
    );
  }

  // 2. 下载失败或重试检查未进入下载：允许用户手动点一次重试（绝不向用户裸露 net::ERR_* 等底层英文码）
  if (isError || (status.stage !== 'downloading' && status.stage !== 'available')) {
    if (status.stage === 'checking') {
      return (
        <Tooltip title="正在重新检查更新..." placement="bottomRight" mouseEnterDelay={0.35}>
          <button type="button" className="ds-topbar-icon-btn" disabled aria-label="正在重新检查更新...">
            <SyncOutlined spin style={{ fontSize: 15 }} />
          </button>
        </Tooltip>
      );
    }
    const friendlyError = friendlyUpdateError(
      status.message,
      '更新下载失败，请检查网络后点击重试',
    );
    return (
      <Tooltip title={friendlyError} placement="bottomRight">
        <button
          type="button"
          onClick={() => void triggerCheck(true)}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
            height: 22,
            padding: '0 8px',
            borderRadius: 999,
            border: '1px solid var(--ds-border)',
            background: 'var(--ds-surface)',
            color: 'var(--ds-text-secondary)',
            fontSize: 11.5,
            fontWeight: 500,
            cursor: 'pointer',
            whiteSpace: 'nowrap',
          }}
        >
          <ReloadOutlined style={{ fontSize: 11 }} />
          <span>重试更新</span>
        </button>
      </Tooltip>
    );
  }

  // 3a. 发现整包新版但尚未下载：顶栏直接一键下载（此前只转圈假装下载中，
  //     实际 autoDownload 关闭、不去设置页点下载永远下不完）
  if (status.stage === 'available') {
    const tip = latestVersion ? `发现新版本 v${latestVersion}，点击立即下载` : '发现新版本，点击立即下载';
    return (
      <Tooltip title={tip} placement="bottomRight">
        <button
          type="button"
          disabled={downloadingRequested}
          onClick={handleDownloadUpdate}
          aria-label={tip}
          style={{
            display: 'inline-flex', alignItems: 'center', gap: 4, height: 22,
            padding: '0 10px', borderRadius: 999, border: 'none',
            background: 'var(--ds-success)', color: 'var(--ds-text-inverse)',
            fontSize: 12, fontWeight: 600, lineHeight: 1, whiteSpace: 'nowrap',
            cursor: downloadingRequested ? 'wait' : 'pointer',
            opacity: downloadingRequested ? 0.8 : 1,
          }}
        >
          {downloadingRequested ? <LoadingOutlined spin /> : <CloudDownloadOutlined />}
          <span>{downloadingRequested ? '正在启动下载...' : `新版本${latestVersion ? ` v${latestVersion}` : ''} · 立即下载`}</span>
        </button>
      </Tooltip>
    );
  }

  // 3b. 正在下载：胶囊直接显示百分比（此前只有悬停才看得到 MB 数）
  const percent = Math.min(100, Math.max(0, Math.round(status.percent ?? 0)));
  const progressTip =
    status.total && status.total > 0
      ? `正在下载更新 ${percent}%（${formatMB(status.transferred)} / ${formatMB(status.total)}）`
      : latestVersion
        ? `正在下载更新 v${latestVersion}...`
        : '正在下载更新...';

  return (
    <Tooltip title={progressTip} placement="bottomRight">
      <button
        type="button"
        aria-label={progressTip}
        style={{
          display: 'inline-flex', alignItems: 'center', gap: 4, height: 22,
          padding: '0 10px', borderRadius: 999, border: 'none',
          background: 'var(--ds-success)', color: 'var(--ds-text-inverse)',
          fontSize: 12, fontWeight: 600, lineHeight: 1, whiteSpace: 'nowrap',
          cursor: 'default', flexShrink: 0,
        }}
      >
        <LoadingOutlined spin />
        <span>下载更新 {percent}%</span>
      </button>
    </Tooltip>
  );
};

export default MandatoryUpdateGuard;
