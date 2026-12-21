/**
 * OptionalEnginesSection — 可选引擎一键安装区（设置 → 本地推理引擎）。
 *
 * 安装包瘦身后六项大组件不随包内置：Ollama / LibreOffice / 语音模型 /
 * llama 视觉模型（主模型+mmproj）/ cloudflared 隧道 / Playwright 浏览器内核。
 * 首次安装时可勾选，未勾选/下载失败都在这里一键补齐/重试。
 * 状态以后端为准：未下载明示未下载 + 缺什么 + 体积 + 用途，不假装可用；
 * 下载进度同时进下载中心；下载后热可用，无需重启梨白。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, App, Button, Card, Progress, Skeleton, Space, Tag, Typography } from 'antd';
import {
  CheckCircleOutlined,
  CloudDownloadOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import {
  fetchOptionalEngines,
  installOptionalEngine,
  isEngineBusy,
  type OptionalEngineStatus,
} from '../../api/optionalEngines';

const { Text } = Typography;

const C = {
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  surface: 'var(--ds-bg-surface)',
  borderSubtle: 'var(--ds-border-subtle)',
  success: 'var(--ds-status-success-fg)',
  warning: 'var(--ds-status-warning-fg)',
  error: 'var(--ds-status-error-fg)',
} as const;

const formatMb = (bytes: number): string =>
  bytes > 0 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB` : '0 MB';

/** approxSizeMb 的展示：>=1GB 显示 GB（视觉模型约 2.6 GB，别写 2650 MB） */
export const formatApproxSize = (mb: number): string =>
  mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb} MB`;

const availabilityText = (engine: OptionalEngineStatus): string => {
  if (engine.state === 'installed') {
    if (engine.availabilitySource === 'system') return '已复用系统已安装的版本，无需下载';
    if (engine.availabilitySource === 'bundled') return '随软件内置版本在位，无需下载';
    if (engine.available) return '已下载并可用（无需重启梨白）';
    return '已下载，运行时就绪后自动挂载（无需重启梨白）';
  }
  return '';
};

export const OptionalEnginesSection: React.FC<{ onInstalled?: () => void }> = ({ onInstalled }) => {
  const { message } = App.useApp();
  const [engines, setEngines] = useState<OptionalEngineStatus[] | null>(null);
  const [loadError, setLoadError] = useState('');
  const [installingId, setInstallingId] = useState<string>('');
  const timerRef = useRef<number | null>(null);
  const notifiedRef = useRef<Set<string>>(new Set());

  const load = useCallback(async () => {
    try {
      const list = await fetchOptionalEngines();
      setEngines(list);
      setLoadError('');
      return list;
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : '可选引擎状态读取失败');
      return null;
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const anyBusy = (engines ?? []).some(isEngineBusy);

  useEffect(() => {
    if (!anyBusy) return undefined;
    timerRef.current = window.setInterval(() => {
      void load().then((list) => {
        if (!list) return;
        list.forEach((engine) => {
          if (engine.state === 'installed' && !notifiedRef.current.has(engine.id)) {
            notifiedRef.current.add(engine.id);
            message.success(`${engine.title} 已安装，可直接使用`);
            onInstalled?.();
          }
          if (engine.state === 'failed') {
            notifiedRef.current.delete(engine.id);
          }
        });
      });
    }, 1500);
    return () => {
      if (timerRef.current) window.clearInterval(timerRef.current);
    };
  }, [anyBusy, load, message, onInstalled]);

  const handleInstall = async (engine: OptionalEngineStatus) => {
    setInstallingId(engine.id);
    notifiedRef.current.delete(engine.id);
    try {
      const status = await installOptionalEngine(engine.id);
      setEngines((prev) =>
        (prev ?? []).map((e) => (e.id === status.id ? status : e)),
      );
      if (status.state === 'installed') {
        message.success(`${engine.title} 已安装，可直接使用`);
        onInstalled?.();
      } else {
        message.info(`开始下载 ${engine.title}，进度同步显示在下载中心`);
        void load();
      }
    } catch (err) {
      message.error(err instanceof Error ? err.message : '启动下载失败，请重试');
      void load();
    } finally {
      setInstallingId('');
    }
  };

  return (
    <Card
      style={{ marginTop: 20, background: C.surface, borderColor: C.borderSubtle, borderRadius: 16, boxShadow: 'none' }}
      styles={{ body: { padding: 20 } }}
      title={<span style={{ color: C.textPrimary }}>可选引擎（按需下载，不占安装包体积）</span>}
      extra={(
        <Button type="text" size="small" icon={<ReloadOutlined />} onClick={() => void load()}>
          刷新可选引擎
        </Button>
      )}
    >
      <Text style={{ color: C.textSecondary, display: 'block', marginBottom: 14 }}>
        首次安装时勾选过的引擎会自动下载；没勾选或下载失败的，在这里一键安装/重试。
        下载失败不影响梨白其他功能，下载后无需重启即可使用。
      </Text>
      {loadError ? (
        <Alert
          type="warning" showIcon title="可选引擎状态没读到" description={loadError}
          action={<Button size="small" onClick={() => void load()}>重试</Button>}
        />
      ) : null}
      {engines === null && !loadError ? (
        <Skeleton active paragraph={{ rows: 4 }} />
      ) : null}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(420px, 100%), 1fr))', gap: 16 }}>
        {(engines ?? []).map((engine) => {
          const busy = isEngineBusy(engine);
          return (
            <div
              key={engine.id}
              style={{
                border: `1px solid ${C.borderSubtle}`,
                borderRadius: 12,
                padding: 16,
                height: '100%',
                boxSizing: 'border-box',
                display: 'flex',
                flexDirection: 'column',
              }}
            >
              <Space align="start" style={{ width: '100%', justifyContent: 'space-between' }} wrap>
                <Text strong style={{ color: C.textPrimary }}>{engine.title}</Text>
                {engine.state === 'installed' && engine.available ? (
                  <Tag color="success" icon={<CheckCircleOutlined />}>已可用</Tag>
                ) : engine.state === 'installed' ? (
                  <Tag color="warning">已下载 · 待就绪</Tag>
                ) : busy ? (
                  <Tag color="processing">下载中 {Math.round(engine.percent)}%</Tag>
                ) : engine.state === 'failed' ? (
                  <Tag color="error">下载失败</Tag>
                ) : (
                  <Tag color="warning">未下载 · 约 {formatApproxSize(engine.approxSizeMb)}</Tag>
                )}
              </Space>
              <Text style={{ color: C.textSecondary, display: 'block', marginTop: 8 }}>
                {engine.purpose}
              </Text>
              <Text style={{ color: C.textTertiary, display: 'block', marginTop: 6, fontSize: 12 }}>
                体积约 {formatApproxSize(engine.approxSizeMb)}{engine.version ? ` · 版本 ${engine.version}` : ''}
                {' · '}保存在软件数据目录，更新软件不重下
              </Text>

              {engine.missingFiles.length > 0 && !busy ? (
                <Text style={{ color: C.warning, display: 'block', marginTop: 8 }}>
                  缺：{engine.missingFiles.join('、')}
                </Text>
              ) : null}

              {busy ? (
                <div style={{ marginTop: 12 }}>
                  <Progress percent={Math.round(engine.percent)} status="active" size="small" />
                  <Text style={{ color: C.textTertiary, fontSize: 12 }}>
                    {engine.message || '正在下载…'}
                    {engine.totalBytes > 0
                      ? `（${formatMb(engine.downloadedBytes)} / ${formatMb(engine.totalBytes)}）`
                      : ''}
                  </Text>
                </div>
              ) : null}

              {engine.state === 'failed' ? (
                <Alert
                  style={{ marginTop: 12 }}
                  type="error"
                  showIcon
                  title="下载失败"
                  description={engine.error || '网络或下载源异常，已下载部分会断点续传。'}
                />
              ) : null}

              {engine.state === 'installed' ? (
                <Text style={{ color: C.success, display: 'flex', alignItems: 'center', minHeight: 32, marginTop: 'auto', paddingTop: 14 }}>
                  {availabilityText(engine)}
                  {engine.message && engine.availabilitySource === 'downloaded'
                    ? ` ${engine.message}`
                    : ''}
                </Text>
              ) : null}

              {(engine.state !== 'installed' || !engine.available) && !busy ? (
                <Space style={{ marginTop: 'auto', paddingTop: 14 }} wrap>
                  <Button
                    type="primary"
                    icon={<CloudDownloadOutlined />}
                    loading={installingId === engine.id}
                    disabled={!engine.downloadSourceConfigured}
                    onClick={() => void handleInstall(engine)}
                  >
                    {engine.state === 'failed'
                      ? `重试下载（约 ${formatApproxSize(engine.approxSizeMb)}）`
                      : `一键补齐（约 ${formatApproxSize(engine.approxSizeMb)}）`}
                  </Button>
                  {!engine.downloadSourceConfigured ? (
                    <Text style={{ color: C.warning }}>下载源未配置，暂不可下载</Text>
                  ) : null}
                </Space>
              ) : null}
            </div>
          );
        })}
      </div>
      {engines === null && !loadError ? (
        <Text style={{ color: C.textTertiary }}>正在读取可选引擎状态…</Text>
      ) : null}
    </Card>
  );
};

export default OptionalEnginesSection;
