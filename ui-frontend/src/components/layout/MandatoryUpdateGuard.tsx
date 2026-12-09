/**
 * MandatoryUpdateGuard.tsx — 顶栏无感自动更新按钮（下载进度圆点 + 「更新」胶囊 + 悬浮更新日志卡片）
 *
 * 仅在正式打包桌面端（isPackaged === true）激活：
 * 1. 启动后自动检查更新并在后台静默下载（不弹窗打断写作，避免丢失未保存内容）；
 * 2. 下载中：在顶栏 GitHub 图标左侧显示绿色旋转进度圆点，鼠标悬停显示「正在下载更新... X.XMB / Y.YMB」；
 * 3. 下载完成：变为绿色「更新」胶囊按钮：
 *    - 鼠标悬停：弹出可滚动的更新日志卡片（版本号、发布日期、更新内容、重启安装提示）；
 *    - 点击「更新」：立即重启并安装；
 *    - 不点击：退出/重启软件时自动安装（autoInstallOnAppQuit = true）。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { App as AntdApp, Popover, Tooltip } from 'antd';
import { CloudDownloadOutlined, LoadingOutlined, ReloadOutlined, SyncOutlined } from '@ant-design/icons';
import { APP_VERSION_FALLBACK, UPDATE_PROXY_BASE } from '@/config/appMeta';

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
  onUpdaterStatus?: (handler: (payload: UpdaterStatusPayload) => void) => () => void;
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
  const hasUpdateRef = useRef(false);
  const stageRef = useRef<UpdaterStatusPayload['stage']>('idle');
  const lastAutoCheckAtRef = useRef(0);
  const metaFetchedRef = useRef(false);
  const manualCheckRef = useRef(false);
  /** 已下载待安装状态快照：复核「有没有更新的版本」时用它把界面恢复回「更新」按钮 */
  const downloadedStageRef = useRef<UpdaterStatusPayload | null>(null);

  const fetchReleaseMeta = useCallback(async () => {
    if (metaFetchedRef.current) return;
    metaFetchedRef.current = true;
    try {
      const resp = await fetch(`${UPDATE_PROXY_BASE}/latest-meta`, { cache: 'no-store' });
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

  const triggerCheck = useCallback(async (manual = false) => {
    const shell = getUpdaterShell();
    if (!shell?.updaterCheck) return;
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
    manualCheckRef.current = manual;
    if (manual) {
      stageRef.current = 'checking';
      setStatus({ stage: 'checking' });
    }
    try {
      const res = await shell.updaterCheck();
      if (res && !res.ok) {
        manualCheckRef.current = false;
        const errMsg = res.error || '检查更新失败，请稍后重试';
        const nextStage: UpdaterStatusPayload['stage'] = hasUpdateRef.current ? 'error' : 'idle';
        stageRef.current = nextStage;
        setStatus(hasUpdateRef.current ? { stage: 'error', message: errMsg } : { stage: 'idle' });
        if (manual) {
          message.warning(errMsg);
        }
      }
    } catch (err) {
      console.warn('[AutoUpdate] 检查更新调用异常:', err);
      manualCheckRef.current = false;
      const nextStage: UpdaterStatusPayload['stage'] = hasUpdateRef.current ? 'error' : 'idle';
      stageRef.current = nextStage;
      setStatus(hasUpdateRef.current ? { stage: 'error', message: '检查更新失败，请稍后重试' } : { stage: 'idle' });
      if (manual) {
        message.warning('检查更新失败，请稍后重试');
      }
    }
  }, [message]);

  useEffect(() => {
    const shell = getUpdaterShell();
    if (!shell || shell.kind !== 'electron') return;

    let cancelled = false;
    let pollTimer: number | null = null;
    let bootTimer: number | null = null;
    let listenersAttached = false;

    const handleResumeCheck = () => {
      if (cancelled || document.hidden) return;
      if (Date.now() - lastAutoCheckAtRef.current < 60 * 1000) return;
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
        // 待装包还在，只是复核后没有更新的版本：恢复「下载完成」态。
        // 不恢复的话界面会被降级成「重试更新」，已下载的更新被藏起来。
        if (hasUpdateRef.current && prevStage === 'downloaded' && downloadedStageRef.current) {
          stageRef.current = 'downloaded';
          setStatus(downloadedStageRef.current);
        }
        if (manualCheckRef.current) {
          manualCheckRef.current = false;
          message.success(`当前已是最新版本 v${payload.version || currentVersionRef.current}`);
        }
      } else if (payload.stage === 'error') {
        if (payload.persistent) {
          hasUpdateRef.current = true;
          setHasUpdate(true);
          message.error(payload.message || '上次自动更新未能完成，请点击重试重新安装', 6);
        } else if (manualCheckRef.current) {
          manualCheckRef.current = false;
          message.warning('检查更新失败，请稍后重试');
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
        bootTimer = window.setTimeout(() => {
          void triggerCheck(false);
        }, 2000);
        // 每 2 分钟静默轮询 + 窗口切回前台（60s 冷却）自动检测，发现新版由 electron-updater 立即后台下载
        pollTimer = window.setInterval(() => {
          if (!document.hidden) {
            void triggerCheck(false);
          }
        }, 2 * 60 * 1000);
        window.addEventListener('focus', handleResumeCheck);
        document.addEventListener('visibilitychange', handleResumeCheck);
        listenersAttached = true;
      }
    }).catch((err) => {
      console.warn('[AutoUpdate] 读取应用信息失败:', err);
    });

    return () => {
      cancelled = true;
      unsub?.();
      if (bootTimer !== null) window.clearTimeout(bootTimer);
      if (pollTimer !== null) window.clearInterval(pollTimer);
      if (listenersAttached) {
        window.removeEventListener('focus', handleResumeCheck);
        document.removeEventListener('visibilitychange', handleResumeCheck);
      }
    };
  }, [triggerCheck, fetchReleaseMeta, message]);

  if (!isPackaged) {
    return null;
  }

  // 0. 暂无新版本（常驻「检查更新」图标按钮，样式与右侧 GitHub/主题按钮对齐，点击可手动检查）
  if (!hasUpdate) {
    const isChecking = status.stage === 'checking';
    const idleTip = isChecking ? '正在检查更新...' : `检查更新（当前 v${currentVersion}）`;
    return (
      <Tooltip title={idleTip} placement="bottomRight" mouseEnterDelay={0.35}>
        <button
          type="button"
          className="ds-topbar-icon-btn"
          disabled={isChecking}
          onClick={() => void triggerCheck(true)}
          aria-label={idleTip}
        >
          {isChecking ? (
            <SyncOutlined spin style={{ fontSize: 15 }} />
          ) : (
            <CloudDownloadOutlined style={{ fontSize: 16 }} />
          )}
        </button>
      </Tooltip>
    );
  }

  const isDownloaded = status.stage === 'downloaded';
  const isError = status.stage === 'error';

  // 1. 下载完成：绿色「更新」胶囊，鼠标悬停展示更新日志，点击立即重启安装（不点则退出时自动安装）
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
          点击「更新」立即静默重启安装，或退出软件时自动安装（下次打开即为新版）
        </div>
      </div>
    );

    return (
      <Popover
        content={popoverContent}
        trigger="hover"
        placement="bottomRight"
        mouseEnterDelay={0.12}
        mouseLeaveDelay={0.2}
      >
        <button
          type="button"
          disabled={installing}
          onClick={() => {
            if (installing) return;
            setInstalling(true);
            void Promise.resolve(getUpdaterShell()?.updaterInstall?.())
              .then((res) => {
                if (res && !res.ok) {
                  setInstalling(false);
                  message.warning(res.error || '启动安装失败，请稍后重试');
                }
              })
              .catch((err) => {
                console.warn('[AutoUpdate] 启动安装异常:', err);
                setInstalling(false);
                message.warning('启动安装失败，请稍后重试');
              });
          }}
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
          {installing ? '正在重启...' : '更新'}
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
    const rawMsg = String(status.message || '').trim();
    const lowerMsg = rawMsg.toLowerCase();
    let friendlyError = '更新下载失败，请检查网络后点击重试';
    if (lowerMsg.includes('err_connection_closed') || lowerMsg.includes('err_connection_reset') || lowerMsg.includes('econnreset') || lowerMsg.includes('socket hang up')) {
      friendlyError = '更新下载中途网络断开，请检查网络或代理后点击重试';
    } else if (lowerMsg.includes('timed_out') || lowerMsg.includes('etimedout') || lowerMsg.includes('timeout')) {
      friendlyError = '连接更新服务器超时，请稍后点击重试';
    } else if (lowerMsg.includes('err_internet_disconnected') || lowerMsg.includes('err_name_not_resolved') || lowerMsg.includes('enotfound')) {
      friendlyError = '当前网络不可用，请检查网络连接后点击重试';
    } else if (lowerMsg.includes('err_proxy_') || lowerMsg.includes('err_tunnel_')) {
      friendlyError = '网络代理连接失败，请检查代理设置后点击重试';
    } else if (rawMsg && /[\u4e00-\u9fff]/.test(rawMsg) && !/net::err_/i.test(rawMsg)) {
      friendlyError = rawMsg;
    }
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

  // 3. 正在后台自动下载：绿色旋转进度圆点，鼠标悬停显示「正在下载更新... X.XMB / Y.YMB」
  const progressTip =
    status.total && status.total > 0
      ? `正在下载更新... ${formatMB(status.transferred)} / ${formatMB(status.total)}`
      : latestVersion
        ? `正在下载更新 v${latestVersion}...`
        : '正在下载更新...';

  return (
    <Tooltip title={progressTip} placement="bottomRight">
      <button
        type="button"
        aria-label={progressTip}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: 22,
          height: 22,
          padding: 0,
          borderRadius: '50%',
          border: 'none',
          background: 'var(--ds-success)',
          color: 'var(--ds-text-inverse)',
          fontSize: 12,
          cursor: 'default',
          flexShrink: 0,
        }}
      >
        <LoadingOutlined spin />
      </button>
    </Tooltip>
  );
};

export default MandatoryUpdateGuard;
