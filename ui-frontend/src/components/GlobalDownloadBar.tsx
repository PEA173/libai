/**
 * GlobalDownloadBar.tsx
 * 全局模型下载状态栏 — 挂载在 MainLayout 底部状态栏中
 * 支持多模型同时下载，点击展开详情面板
 */
import React, { memo, useMemo } from 'react';
import { Tooltip, Progress, Space, Button, Popover, Tag } from 'antd';
import {
  CloudDownloadOutlined, PauseCircleOutlined, PlayCircleOutlined,
  StopOutlined, CheckCircleOutlined, CloseCircleOutlined,
} from '@ant-design/icons';
import { useDownloadStore } from '@/stores/useDownloadStore';

interface GlobalDownloadBarProps {
  isDark?: boolean;
}

const GlobalDownloadBar: React.FC<GlobalDownloadBarProps> = ({ isDark: _isDark = false }) => {
  const { downloads, pauseDownload, resumeDownload, cancelDownload } = useDownloadStore();

  const activeDownloads = useMemo(
    () => Object.entries(downloads).filter(
      ([, ds]) => ds.status === 'downloading' || ds.status === 'paused'
    ),
    [downloads]
  );
  const completedDownloads = useMemo(
    () => Object.entries(downloads).filter(
      ([, ds]) => ds.status === 'success' || ds.status === 'failed'
    ),
    [downloads]
  );

  if (activeDownloads.length === 0 && completedDownloads.length === 0) return null;

  // 单个下载的摘要进度
  const overallProgress = activeDownloads.length > 0
    ? Math.round(activeDownloads.reduce((sum, [, ds]) => sum + ds.progress, 0) / activeDownloads.length)
    : 0;

  const downloadingCount = activeDownloads.filter(([, ds]) => ds.status === 'downloading').length;
  const pausedCount = activeDownloads.filter(([, ds]) => ds.status === 'paused').length;

  // 状态栏紧凑显示
  const compactLabel = activeDownloads.length > 0
    ? `下载中 (${downloadingCount}${pausedCount > 0 ? `+${pausedCount}暂停` : ''})`
    : completedDownloads.some(([, ds]) => ds.status === 'success') ? '下载完成' : '下载失败';

  const compactColor = activeDownloads.length > 0 ? 'var(--ds-success)' : 'var(--ds-text-tertiary)';

  // Popover 展开内容
  const detailContent = (
    <div style={{ maxWidth: 420, display: 'flex', flexDirection: 'column', gap: 8 }}>
      {activeDownloads.map(([dlKey, ds]) => {
        const speedMB = ds.speed ? (ds.speed / 1024 / 1024).toFixed(1) : '0.0';
        const mb = ds.bytes ? (ds.bytes / 1024 / 1024).toFixed(0) : '0';
        const totalMB = ds.total ? (ds.total / 1024 / 1024).toFixed(0) : '?';
        const shortName = dlKey.length > 40 ? dlKey.substring(0, 38) + '...' : dlKey;
        return (
          <div key={dlKey} style={{
            padding: '6px 10px', borderRadius: 6,
            background: 'var(--ds-surface-secondary)',
            border: '1px solid var(--ds-border-subtle)',
          }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 2 }}>
              <span style={{ fontSize: 11, fontWeight: 600, color: ds.status === 'downloading' ? 'var(--ds-success)' : 'var(--ds-warning)' }}>
                {ds.status === 'downloading' ? '下载中' : '已暂停'} · {shortName}
              </span>
              <Space size={2}>
                {ds.status === 'downloading' ? (
                  <Button type="text" size="small" icon={<PauseCircleOutlined />}
                    onClick={() => pauseDownload(dlKey)} style={{ fontSize: 11, color: 'var(--ds-warning)' }} />
                ) : (
                  <Button type="text" size="small" icon={<PlayCircleOutlined />}
                    onClick={() => resumeDownload(dlKey, ds.download_url)} style={{ fontSize: 11, color: 'var(--ds-success)' }} />
                )}
                <Button type="text" size="small" icon={<StopOutlined />}
                  onClick={() => cancelDownload(dlKey)} style={{ fontSize: 11, color: 'var(--ds-error)' }} />
              </Space>
            </div>
            <Progress
              percent={ds.progress}
              size="small"
              status={ds.status === 'downloading' ? 'active' : 'exception'}
              strokeColor={ds.status === 'downloading' ? 'var(--ds-success)' : 'var(--ds-warning)'}
              style={{ marginBottom: 2 }}
            />
            <span style={{ fontSize: 10, fontFamily: 'monospace', color: 'var(--ds-text-tertiary)' }}>
              {mb}/{totalMB} MB · {speedMB} MB/s
            </span>
          </div>
        );
      })}
      {completedDownloads.map(([dlKey, ds]) => {
        const shortName = dlKey.length > 40 ? dlKey.substring(0, 38) + '...' : dlKey;
        return (
          <div key={dlKey} style={{
            padding: '4px 10px', borderRadius: 6,
            background: 'var(--ds-surface-tertiary)',
            display: 'flex', justifyContent: 'space-between', alignItems: 'center',
          }}>
            <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{shortName}</span>
            {ds.status === 'success'
              ? <Tag color="success" icon={<CheckCircleOutlined />} style={{ fontSize: 10, margin: 0 }}>完成</Tag>
              : <Tag color="error" icon={<CloseCircleOutlined />} style={{ fontSize: 10, margin: 0 }}>失败</Tag>}
          </div>
        );
      })}
    </div>
  );

  return (
    <Popover
      content={detailContent}
      trigger="click"
      placement="topLeft"
      styles={{ container: { maxWidth: 460 } }}
    >
      <Tooltip title="点击查看下载详情" placement="top">
        <span style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 4,
          padding: '1px 8px',
          borderRadius: 4,
          fontSize: 11,
          fontWeight: 500,
          fontFamily: 'monospace',
          cursor: 'pointer',
          background: 'var(--ds-success-bg)',
          border: '1px solid var(--ds-success-border)',
          color: compactColor,
          transition: 'all 0.15s',
          maxWidth: 220,
        }}>
          <CloudDownloadOutlined style={{ fontSize: 12 }} />
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {compactLabel}
          </span>
          {activeDownloads.length > 0 && (
            <span style={{ fontSize: 10, opacity: 0.8 }}>{overallProgress}%</span>
          )}
        </span>
      </Tooltip>
    </Popover>
  );
};

export default memo(GlobalDownloadBar);
