/**
 * 关于与更新 + 图文问题反馈（直发 915376513@qq.com，按 QQ 邮箱单封大小限制）。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { App as AntdApp, Button, Card, Checkbox, Input, Progress, Space, Tag, Tooltip, Typography } from 'antd';
import { Icon } from '@/design-system/icons';
import {
  APP_FULL_NAME,
  APP_TAGLINE,
  APP_VERSION_FALLBACK,
  FEEDBACK_EMAIL,
  FEEDBACK_ENDPOINT,
  FEEDBACK_MAX_TOTAL_BYTES,
  GITHUB_RELEASES_URL,
  UPDATE_PROXY_BASE,
  openExternalUrl,
} from '@/config/appMeta';
import { beginExpectedBackendRestart, endExpectedBackendRestart } from '../../api/client';

const { Text, Title } = Typography;

interface AttachedFile {
  id: string;
  name: string;
  mimeType: string;
  isImage: boolean;
  dataUrl: string;
  bytes: number;
}

interface UpdaterState {
  stage: 'idle' | 'checking' | 'available' | 'up-to-date' | 'downloading' | 'downloaded' | 'error';
  version?: string;
  releaseNotes?: string;
  percent?: number;
  transferred?: number;
  total?: number;
  message?: string;
  patchNote?: string;
}

interface ShellBridge {
  kind?: string;
  getAppInfo?: () => Promise<{ name?: string; version?: string; isPackaged?: boolean; platform?: string }>;
  updaterCheck?: () => Promise<{ ok: boolean; reason?: string; version?: string; error?: string }>;
  updaterDownload?: () => Promise<{ ok: boolean; error?: string }>;
  updaterInstall?: () => Promise<{ ok: boolean; error?: string }>;
  appRestart?: () => Promise<{ ok: boolean; error?: string }>;
  onUpdaterStatus?: (handler: (payload: UpdaterState) => void) => () => void;
}

interface HotStatusSnapshot {
  effectiveVersion?: string;
  appliedPatchVersion?: string | null;
  needsRestart?: boolean;
  releaseNotes?: string;
}

interface UpdateLastCheckRecord {
  at: number;
  ok: boolean;
  phase: 'whole' | 'patch';
  message: string;
  failCount: number;
  effectiveVersion?: string;
}

const UPDATE_LAST_CHECK_STORAGE_KEY = 'lizui:update-last-check';
const HOTPATCH_UPDATED_EVENT = 'lizui:hotpatch-updated';
const UPDATE_CHECK_META_EVENT = 'lizui:update-check-meta';

function readLastCheckRecord(): UpdateLastCheckRecord | null {
  try {
    const raw = window.sessionStorage.getItem(UPDATE_LAST_CHECK_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as UpdateLastCheckRecord;
    return parsed && typeof parsed.at === 'number' ? parsed : null;
  } catch (err) {
    console.warn('读取最近更新检查状态失败:', err);
    return null;
  }
}

function getShellBridge(): ShellBridge | undefined {
  return (window as unknown as { __LIZUI_SHELL__?: ShellBridge }).__LIZUI_SHELL__;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function compareSemver(a: string, b: string): number {
  const splitParts = (v: string) => {
    const cleaned = v.replace(/^v/i, '').split('+')[0];
    const [core, pre = ''] = cleaned.split('-', 2);
    return {
      nums: core.split('.').map((n) => parseInt(n, 10) || 0),
      pre,
    };
  };
  const va = splitParts(a);
  const vb = splitParts(b);
  for (let i = 0; i < Math.max(va.nums.length, vb.nums.length, 3); i++) {
    const diff = (va.nums[i] || 0) - (vb.nums[i] || 0);
    if (diff !== 0) return diff;
  }
  if (!va.pre && vb.pre) return 1;
  if (va.pre && !vb.pre) return -1;
  return va.pre.localeCompare(vb.pre);
}

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('读取图片失败'));
    reader.readAsDataURL(file);
  });
}

export const AboutAndUpdateSection: React.FC = () => {
  const { message } = AntdApp.useApp();
  const [appVersion, setAppVersion] = useState(APP_VERSION_FALLBACK);
  const [isPackaged, setIsPackaged] = useState(false);
  const [updater, setUpdater] = useState<UpdaterState>({ stage: 'idle' });
  const [downloadingRequested, setDownloadingRequested] = useState(false);
  const [installingUpdate, setInstallingUpdate] = useState(false);
  const [restartingPatch, setRestartingPatch] = useState(false);
  const [hotStatus, setHotStatus] = useState<HotStatusSnapshot | null>(null);
  const [lastCheckRecord, setLastCheckRecord] = useState<UpdateLastCheckRecord | null>(() => readLastCheckRecord());

  // 反馈表单状态
  const [feedbackText, setFeedbackText] = useState('');
  const [includeEnv, setIncludeEnv] = useState(true);
  const [attachments, setAttachments] = useState<AttachedFile[]>([]);
  const [sending, setSending] = useState(false);
  const [sendFailed, setSendFailed] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    const loadHotStatus = async () => {
      try {
        const resp = await fetch('/api/settings/update/hot-status', {
          cache: 'no-store',
          signal: AbortSignal.timeout(10_000),
        });
        if (!resp.ok || cancelled) return;
        const payload = (await resp.json().catch(() => null)) as {
          success?: boolean;
          data?: {
            effective_version?: string;
            applied_patch_version?: string | null;
            needs_restart?: boolean;
            release_notes?: string;
          };
        } | null;
        if (!payload?.success || !payload.data || cancelled) return;
        setHotStatus({
          effectiveVersion: payload.data.effective_version,
          appliedPatchVersion: payload.data.applied_patch_version,
          needsRestart: Boolean(payload.data.needs_restart),
          releaseNotes: payload.data.release_notes || '',
        });
      } catch (err) {
        console.warn('读取热补丁状态失败:', err);
      }
    };
    void loadHotStatus();

    const handleMetaEvent = (ev: Event) => {
      const detail = (ev as CustomEvent<UpdateLastCheckRecord>).detail;
      if (detail && typeof detail.at === 'number') {
        setLastCheckRecord(detail);
      } else {
        setLastCheckRecord(readLastCheckRecord());
      }
    };
    window.addEventListener(UPDATE_CHECK_META_EVENT, handleMetaEvent);

    const shell = getShellBridge();
    if (!shell) {
      return () => {
        cancelled = true;
        window.removeEventListener(UPDATE_CHECK_META_EVENT, handleMetaEvent);
      };
    }
    shell.getAppInfo?.().then((info) => {
      if (cancelled) return;
      if (info?.version) setAppVersion(info.version);
      if (typeof info?.isPackaged === 'boolean') setIsPackaged(info.isPackaged);
    }).catch((err) => {
      console.warn('读取桌面应用信息失败:', err);
    });
    const unsub = shell.onUpdaterStatus?.((payload) => {
      if (cancelled) return;
      setUpdater(payload);
      if (payload.stage !== 'available') {
        setDownloadingRequested(false);
      }
    });
    return () => {
      cancelled = true;
      window.removeEventListener(UPDATE_CHECK_META_EVENT, handleMetaEvent);
      unsub?.();
    };
  }, []);

  const totalPayloadBytes = useMemo(() => {
    const textBytes = new Blob([feedbackText]).size;
    const fileBytes = attachments.reduce((sum, f) => sum + f.bytes, 0);
    return textBytes + fileBytes;
  }, [feedbackText, attachments]);

  const overLimit = totalPayloadBytes > FEEDBACK_MAX_TOTAL_BYTES;

  const handleRestartForPatch = async () => {
    if (restartingPatch) return;
    const shell = getShellBridge();
    setRestartingPatch(true);
    if (shell?.appRestart) {
      beginExpectedBackendRestart(25_000);
      try {
        const res = await shell.appRestart();
        if (res && !res.ok) {
          endExpectedBackendRestart();
          setRestartingPatch(false);
          message.warning(res.error || '重启失败，请手动重启软件');
        }
      } catch (err) {
        console.warn('设置页触发重启异常:', err);
        endExpectedBackendRestart();
        setRestartingPatch(false);
        message.warning('重启失败，请手动重启软件');
      }
      return;
    }
    beginExpectedBackendRestart(90_000);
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
        } catch (pollErr) {
          console.warn('等待后端重启恢复:', pollErr);
          sawDown = true;
        }
      }
      endExpectedBackendRestart();
      setRestartingPatch(false);
      message.warning('后端重启超时，请手动重启：托盘图标右键「退出梨白」后再打开');
    } catch (err) {
      console.warn('后端自重启失败:', err);
      endExpectedBackendRestart();
      setRestartingPatch(false);
      message.warning('一键重启失败，请手动重启：托盘图标右键「退出梨白」后再打开');
    }
  };

  const handleCheckUpdate = async () => {
    const shell = getShellBridge();
    if (shell?.updaterCheck && isPackaged) {
      setUpdater({ stage: 'checking' });
      let wholeErrMsg = '';
      let wholeHasNewer = false;
      try {
        const res = await shell.updaterCheck();
        if (!res?.ok) {
          wholeErrMsg = res?.error || '整包更新检查暂不可用';
        } else if (res.version && compareSemver(res.version, appVersion) > 0) {
          wholeHasNewer = true;
        }
      } catch (err) {
        console.warn('检查整包更新异常:', err);
        wholeErrMsg = '整包更新检查暂不可用';
      }
      if (wholeHasNewer) {
        return;
      }
      // P0-3 / P1-2 修复：整包查完无新版，或整包检查失败时，均继续查热补丁，不被整包通道堵死。
      try {
        const resp = await fetch('/api/settings/update/hot-check', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ apply: true }),
          signal: AbortSignal.timeout(300_000),
        });
        const payload = (await resp.json().catch(() => null)) as {
          data?: {
            stage?: string;
            version?: string;
            effective_version?: string;
            needs_restart?: boolean;
            release_notes?: string;
            message?: string;
          };
        } | null;
        const d = payload?.data;
        if (d?.stage === 'applied') {
          const eff = d.version || d.effective_version || appVersion;
          setHotStatus({
            effectiveVersion: eff,
            appliedPatchVersion: eff,
            needsRestart: d.needs_restart !== false,
            releaseNotes: d.release_notes || '',
          });
          window.dispatchEvent(new CustomEvent(HOTPATCH_UPDATED_EVENT));
          const rec: UpdateLastCheckRecord = {
            at: Date.now(),
            ok: true,
            phase: 'patch',
            message: `补丁 v${eff} 已应用，重启生效`,
            failCount: 0,
            effectiveVersion: eff,
          };
          try {
            window.sessionStorage.setItem(UPDATE_LAST_CHECK_STORAGE_KEY, JSON.stringify(rec));
            window.dispatchEvent(new CustomEvent(UPDATE_CHECK_META_EVENT, { detail: rec }));
          } catch (storageErr) {
            console.warn('记录补丁应用状态失败:', storageErr);
          }
          setUpdater({
            stage: 'up-to-date',
            version: eff,
            patchNote: `补丁 v${eff} 已应用，点击下方「立即重启生效」或顶栏胶囊重启即可生效`,
          });
        } else if (d?.stage === 'up-to-date') {
          const eff = d.effective_version || hotStatus?.effectiveVersion || appVersion;
          setHotStatus((prev) => ({ ...(prev || {}), effectiveVersion: eff }));
          setUpdater({
            stage: 'up-to-date',
            version: eff,
            patchNote: wholeErrMsg ? `（注：${wholeErrMsg}，补丁通道已核对）` : '',
          });
        } else if (d?.stage === 'error') {
          setUpdater({ stage: 'error', message: d.message || wholeErrMsg || '补丁检查失败，请稍后再试' });
        } else if (wholeErrMsg) {
          setUpdater({ stage: 'error', message: wholeErrMsg });
        }
      } catch (err) {
        console.warn('设置页检查热补丁异常:', err);
        setUpdater({ stage: 'error', message: wholeErrMsg || '补丁检查失败，请稍后再试' });
      }
      return;
    }

    // 非打包运行环境：走更新代理接口检查最新版本（同时兼容私有与公开仓库）
    setUpdater({ stage: 'checking' });
    try {
      const resp = await fetch(`${UPDATE_PROXY_BASE}/latest-meta`, { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = (await resp.json()) as { version?: string; releaseNotes?: string };
      const latest = String(data.version || '').replace(/^v/i, '') || appVersion;
      if (compareSemver(latest, appVersion) > 0) {
        setUpdater({ stage: 'available', version: latest, releaseNotes: data.releaseNotes || '' });
      } else {
        setUpdater({ stage: 'up-to-date', version: appVersion });
      }
    } catch (err) {
      console.warn('检查更新失败:', err);
      setUpdater({ stage: 'error', message: '暂时无法连接更新源，请稍后再试' });
    }
  };

  const handleAddFiles = async (fileList: FileList | File[]) => {
    const files = Array.from(fileList);
    if (files.length === 0) return;

    const nextItems: AttachedFile[] = [];
    let runningBytes = totalPayloadBytes;

    for (const file of files) {
      try {
        const dataUrl = await readFileAsDataUrl(file);
        const estimatedBytes = Math.ceil((dataUrl.length * 3) / 4);
        if (runningBytes + estimatedBytes > FEEDBACK_MAX_TOTAL_BYTES) {
          message.warning(`已接近单次反馈附件大小上限（${formatBytes(FEEDBACK_MAX_TOTAL_BYTES)}），部分附件未添加`);
          break;
        }
        runningBytes += estimatedBytes;
        const mimeType = file.type || 'application/octet-stream';
        nextItems.push({
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          name: file.name || `attachment-${Date.now()}`,
          mimeType,
          isImage: mimeType.startsWith('image/'),
          dataUrl,
          bytes: estimatedBytes,
        });
      } catch (err) {
        console.warn('读取反馈附件失败:', err);
      }
    }

    if (nextItems.length > 0) {
      setAttachments((prev) => [...prev, ...nextItems]);
    }
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    const pastedFiles: File[] = [];
    for (let i = 0; i < items.length; i++) {
      if (items[i].kind === 'file') {
        const f = items[i].getAsFile();
        if (f) pastedFiles.push(f);
      }
    }
    if (pastedFiles.length > 0) {
      void handleAddFiles(pastedFiles);
    }
  };

  const handleRemoveAttachment = (id: string) => {
    setAttachments((prev) => prev.filter((item) => item.id !== id));
  };

  const buildPlainFeedbackText = () => {
    const body = feedbackText.trim() || '（仅附文件，无文字描述）';
    if (!includeEnv) return body;
    return `${body}\n\n--- 环境信息 ---\n应用：${APP_FULL_NAME}\n版本：v${appVersion}\n系统：${navigator.platform}`;
  };

  const handleOpenMailFallback = async () => {
    const subject = encodeURIComponent(`[${APP_FULL_NAME} v${appVersion}] 用户问题反馈`);
    const body = encodeURIComponent(buildPlainFeedbackText());
    const opened = await openExternalUrl(`mailto:${FEEDBACK_EMAIL}?subject=${subject}&body=${body}`);
    if (!opened) {
      message.error(`没能唤起邮件客户端，请手动发送到 ${FEEDBACK_EMAIL}`);
      return;
    }
    message.info(
      `已唤起本地邮件客户端${attachments.length > 0 ? '，请在邮件中拖入已选附件' : ''}`,
    );
  };

  const handleCopyFeedback = async () => {
    try {
      await navigator.clipboard.writeText(buildPlainFeedbackText());
      message.success('已复制反馈内容');
    } catch {
      message.warning('复制失败，请手动选中复制');
    }
  };

  const handleCopyEmail = async () => {
    try {
      await navigator.clipboard.writeText(FEEDBACK_EMAIL);
      message.success(`已复制邮箱地址：${FEEDBACK_EMAIL}`);
    } catch {
      message.warning(`请手动复制邮箱：${FEEDBACK_EMAIL}`);
    }
  };

  const handleSendFeedback = async () => {
    if (!feedbackText.trim() && attachments.length === 0) {
      message.warning('请先填写反馈内容或添加图片/附件');
      return;
    }
    if (overLimit) {
      message.warning('当前内容与附件总大小超出上限，请删减部分附件后再试');
      return;
    }

    const envMeta = includeEnv
      ? {
          appName: APP_FULL_NAME,
          version: appVersion,
          platform: navigator.platform,
          userAgent: navigator.userAgent,
          time: new Date().toISOString(),
        }
      : undefined;

    if (!FEEDBACK_ENDPOINT) {
      handleOpenMailFallback();
      return;
    }

    setSending(true);
    setSendFailed(false);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 12000);
    try {
      const serialized = attachments.map((item) => ({
        name: item.name,
        mimeType: item.mimeType,
        dataUrl: item.dataUrl,
      }));
      const resp = await fetch(FEEDBACK_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          to: FEEDBACK_EMAIL,
          content: feedbackText.trim(),
          env: envMeta,
          attachments: serialized,
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      message.success('反馈已发送，感谢你的宝贵意见！');
      setFeedbackText('');
      setAttachments([]);
      setSendFailed(false);
    } catch (err) {
      console.error('发送反馈失败:', err);
      setSendFailed(true);
      message.warning('直连发送暂不可用，可使用下方邮箱或复制方式提交');
    } finally {
      window.clearTimeout(timeoutId);
      setSending(false);
    }
  };

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {/* 品牌与 GitHub 入口 */}
      <Card
        size="small"
        style={{ background: 'var(--ds-surface)', borderColor: 'var(--ds-border)' }}
        styles={{ body: { padding: 18 } }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 14 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
            <img
              src="/logo.png"
              alt={APP_FULL_NAME}
              style={{ width: 52, height: 52, borderRadius: 12, display: 'block', flexShrink: 0 }}
            />
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Title level={5} style={{ margin: 0, color: 'var(--ds-text-primary)' }}>
                  {APP_FULL_NAME}
                </Title>
                <Tooltip
                  title={
                    hotStatus?.appliedPatchVersion && hotStatus.appliedPatchVersion !== appVersion
                      ? `整包 v${appVersion} · 热补丁 v${hotStatus.appliedPatchVersion}`
                      : `当前版本 v${appVersion}`
                  }
                >
                  <Tag color="blue">v{hotStatus?.effectiveVersion || appVersion}</Tag>
                </Tooltip>
              </div>
              <Text type="secondary" style={{ fontSize: 12.5 }}>
                {APP_TAGLINE}
              </Text>
              {lastCheckRecord && (
                <div style={{ fontSize: 11.5, color: lastCheckRecord.ok ? 'var(--ds-text-tertiary)' : 'var(--ds-warning)', marginTop: 2 }}>
                  最近检查（{new Date(lastCheckRecord.at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}）：
                  {lastCheckRecord.ok
                    ? lastCheckRecord.message || '已是最新'
                    : `${lastCheckRecord.message}${lastCheckRecord.failCount >= 2 ? `（已连续失败 ${lastCheckRecord.failCount} 次）` : ''}`}
                </div>
              )}
            </div>
          </div>

          <Space wrap>
            <Button
              type="primary"
              loading={updater.stage === 'checking'}
              onClick={handleCheckUpdate}
            >
              检查更新
            </Button>
          </Space>
        </div>

        {/* 热补丁待重启明示区：无需再去顶栏找胶囊，设置页即可直接一键重启 */}
        {hotStatus?.needsRestart && (
          <div
            style={{
              marginTop: 12,
              padding: '10px 12px',
              borderRadius: 8,
              background: 'var(--ds-success-bg)',
              border: '1px solid var(--ds-success-border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              flexWrap: 'wrap',
            }}
          >
            <div>
              <Text strong style={{ color: 'var(--ds-success)' }}>
                补丁 v{hotStatus.appliedPatchVersion || hotStatus.effectiveVersion} 已应用，重启软件后生效
              </Text>
              {hotStatus.releaseNotes && (
                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 2 }}>
                  {hotStatus.releaseNotes}
                </div>
              )}
            </div>
            <Button
              type="primary"
              size="small"
              loading={restartingPatch}
              disabled={restartingPatch}
              onClick={handleRestartForPatch}
            >
              {restartingPatch ? '正在重启...' : '立即重启生效'}
            </Button>
          </div>
        )}

        {/* 更新状态区 */}
        {updater.stage !== 'idle' && (
          <div
            style={{
              marginTop: 14,
              padding: '10px 12px',
              borderRadius: 8,
              background: 'var(--ds-canvas)',
              border: '1px solid var(--ds-border)',
            }}
          >
            {updater.stage === 'checking' && <Text type="secondary">正在检查新版本...</Text>}
            {updater.stage === 'up-to-date' && (
              <Text style={{ color: 'var(--ds-text-primary)' }}>
                当前已是最新版本（v{updater.version || appVersion}）。{updater.patchNote || ''}
              </Text>
            )}
            {updater.stage === 'available' && (
              <Space direction="vertical" size={8} style={{ width: '100%' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <Text strong>发现新版本 v{updater.version}（尚未下载，点「立即下载」才开始）</Text>
                  {isPackaged ? (
                    <Button
                      type="primary"
                      size="small"
                      loading={downloadingRequested}
                      disabled={downloadingRequested}
                      onClick={() => {
                        setDownloadingRequested(true);
                        void Promise.resolve(getShellBridge()?.updaterDownload?.())
                          .then((res) => {
                            if (!res || !res.ok) setDownloadingRequested(false);
                          })
                          .catch((err) => {
                            console.warn('启动更新下载异常:', err);
                            setDownloadingRequested(false);
                            setUpdater({ stage: 'error', message: '下载更新失败，请稍后再试' });
                          });
                      }}
                    >
                      {downloadingRequested ? '正在启动下载...' : '立即下载'}
                    </Button>
                  ) : (
                    <Button type="primary" size="small" onClick={() => { void openExternalUrl(GITHUB_RELEASES_URL); }}>
                      前往下载
                    </Button>
                  )}
                </div>
                {updater.releaseNotes && (
                  <Text type="secondary" style={{ fontSize: 12, whiteSpace: 'pre-wrap' }}>
                    {updater.releaseNotes}
                  </Text>
                )}
              </Space>
            )}
            {updater.stage === 'downloading' && (
              <div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  正在后台下载更新包... {updater.percent ?? 0}%
                  {updater.total && updater.total > 0
                    ? `（${formatBytes(updater.transferred ?? 0)} / ${formatBytes(updater.total)}）`
                    : ''}
                </Text>
                <Progress percent={updater.percent ?? 0} size="small" style={{ marginTop: 4 }} />
              </div>
            )}
            {updater.stage === 'downloaded' && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div>
                  <Text strong>新版本 v{updater.version} 已下载完成，重启即可生效。</Text>
                  <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
                    点击右侧立即静默更新并重启，或退出软件时自动安装
                  </div>
                </div>
                <Button
                  type="primary"
                  size="small"
                  loading={installingUpdate}
                  disabled={installingUpdate}
                  onClick={() => {
                    if (installingUpdate) return;
                    setInstallingUpdate(true);
                    void Promise.resolve(getShellBridge()?.updaterInstall?.())
                      .then((res) => {
                        if (res && !res.ok) {
                          setInstallingUpdate(false);
                          setUpdater({ stage: 'error', message: res.error || '启动安装失败，请稍后再试' });
                        }
                      })
                      .catch((err) => {
                        console.warn('启动安装异常:', err);
                        setInstallingUpdate(false);
                        setUpdater({ stage: 'error', message: '启动安装失败，请稍后再试' });
                      });
                  }}
                >
                  {installingUpdate ? '正在重启...' : '立即重启并更新'}
                </Button>
              </div>
            )}
            {updater.stage === 'error' && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <Text type="danger">{updater.message || '检查更新失败，请稍后再试'}</Text>
                <Button size="small" onClick={() => void handleCheckUpdate()}>
                  重试
                </Button>
              </div>
            )}
          </div>
        )}
      </Card>

      {/* 问题反馈 */}
      <Card
        size="small"
        style={{ background: 'var(--ds-surface)', borderColor: 'var(--ds-border)' }}
        styles={{ body: { padding: 18 } }}
        title={
          <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <Icon name="messages" size={14} />
            问题反馈与建议
          </span>
        }
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div style={{ position: 'relative' }}>
            <Input.TextArea
              rows={5}
              value={feedbackText}
              onChange={(e) => setFeedbackText(e.target.value)}
              onPaste={handlePaste}
              placeholder="请描述你遇到的问题或功能建议（支持直接 Ctrl+V 粘贴截图）"
              style={{ paddingBottom: 26 }}
            />
            <span
              style={{
                position: 'absolute',
                right: 18,
                bottom: 6,
                fontSize: 11.5,
                color: 'var(--ds-text-tertiary)',
                pointerEvents: 'none',
                userSelect: 'none',
                lineHeight: 1,
              }}
            >
              {feedbackText.length > 0 ? `${feedbackText.length} 字` : ''}
            </span>
          </div>

          {/* 图片附件拖拽/粘贴/选择区 */}
          <div
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              if (e.dataTransfer.files?.length) {
                void handleAddFiles(e.dataTransfer.files);
              }
            }}
            style={{
              padding: 12,
              borderRadius: 8,
              border: '1px dashed var(--ds-border)',
              background: 'var(--ds-canvas)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
              <Space>
                <Button size="small" onClick={() => fileInputRef.current?.click()}>
                  添加图片 / 附件
                </Button>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  支持任意文件（日志 / 压缩包 / 文档 / 图片）拖拽、多选或 Ctrl+V 粘贴
                </Text>
              </Space>
              {attachments.length > 0 ? (
                <Text type={overLimit ? 'danger' : 'secondary'} style={{ fontSize: 11.5 }}>
                  已选 {attachments.length} 个 · {formatBytes(totalPayloadBytes)} / {formatBytes(FEEDBACK_MAX_TOTAL_BYTES)}
                </Text>
              ) : null}
            </div>

            <input
              ref={fileInputRef}
              type="file"
              multiple
              style={{ display: 'none' }}
              onChange={(e) => {
                if (e.target.files?.length) {
                  void handleAddFiles(e.target.files);
                }
                e.target.value = '';
              }}
            />

            {attachments.length > 0 && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 10 }}>
                {attachments.map((item) =>
                  item.isImage ? (
                    <div
                      key={item.id}
                      style={{
                        position: 'relative',
                        width: 78,
                        height: 78,
                        borderRadius: 6,
                        overflow: 'hidden',
                        border: '1px solid var(--ds-border)',
                        background: 'var(--ds-surface)',
                      }}
                    >
                      <img
                        src={item.dataUrl}
                        alt={item.name}
                        style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                      />
                      <button
                        type="button"
                        aria-label={`移除附件 ${item.name}`}
                        onClick={() => handleRemoveAttachment(item.id)}
                        style={{
                          position: 'absolute',
                          top: 2,
                          right: 2,
                          width: 18,
                          height: 18,
                          borderRadius: 999,
                          border: 'none',
                          background: 'var(--ds-surface-elevated)',
                          color: 'var(--ds-text-primary)',
                          fontSize: 11,
                          lineHeight: '18px',
                          cursor: 'pointer',
                          padding: 0,
                        }}
                      >
                        ×
                      </button>
                    </div>
                  ) : (
                    <div
                      key={item.id}
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 6,
                        maxWidth: 240,
                        padding: '6px 10px',
                        borderRadius: 6,
                        border: '1px solid var(--ds-border)',
                        background: 'var(--ds-surface)',
                        fontSize: 12,
                        color: 'var(--ds-text-primary)',
                      }}
                    >
                      <Icon name="package" size={14} style={{ flexShrink: 0, color: 'var(--ds-text-secondary)' }} />
                      <span
                        title={item.name}
                        style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1 }}
                      >
                        {item.name}
                      </span>
                      <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>
                        {formatBytes(item.bytes)}
                      </span>
                      <button
                        type="button"
                        aria-label={`移除附件 ${item.name}`}
                        onClick={() => handleRemoveAttachment(item.id)}
                        style={{
                          border: 'none',
                          background: 'transparent',
                          color: 'var(--ds-text-tertiary)',
                          cursor: 'pointer',
                          padding: '0 2px',
                          fontSize: 13,
                          lineHeight: 1,
                        }}
                      >
                        ×
                      </button>
                    </div>
                  ),
                )}
              </div>
            )}
          </div>

          {sendFailed && (
            <div
              style={{
                padding: '10px 12px',
                borderRadius: 8,
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-surface-subtle)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: 8,
              }}
            >
              <Text style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                直连发送暂不可用，可改用邮箱提交至 <Text strong>{FEEDBACK_EMAIL}</Text>
                {attachments.length > 0 ? '（邮件中请顺手拖入附件）' : ''}
              </Text>
              <Space size={6} wrap>
                <Button size="small" type="primary" ghost onClick={handleOpenMailFallback}>
                  打开邮箱发送
                </Button>
                <Button size="small" onClick={() => void handleCopyFeedback()}>
                  复制内容
                </Button>
                <Button size="small" onClick={() => void handleCopyEmail()}>
                  复制邮箱
                </Button>
              </Space>
            </div>
          )}

          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
            <Tooltip title="仅包含软件版本号与操作系统类型，不含任何作品内容或密钥">
              <Checkbox checked={includeEnv} onChange={(e) => setIncludeEnv(e.target.checked)}>
                <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                  附带版本与系统信息
                </span>
              </Checkbox>
            </Tooltip>

            {/* 发送方式只留一处（B43）：点「发送反馈」直连发送，失败时上方才出现邮箱兜底 */}
            <Button type="primary" loading={sending} disabled={overLimit} onClick={handleSendFeedback}>
              发送反馈
            </Button>
          </div>
        </Space>
      </Card>
    </Space>
  );
};

export default AboutAndUpdateSection;
