/**
 * 下载中心 - 顶部栏集成
 * 聚合：小说 / 模型 / 封面 / 导出 / 插件安装 / 软件更新 / 内置浏览器下载
 * （后端任务表为准，跨客户端同历史；三条新通道在各自落点登记）。
 * 清除历史只清已结束（弹确认），进行中保留且不停轮询。
 */

import { searchMatch } from '@/utils/pinyinSearch';
import { useState, useMemo, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Badge, Tooltip, Button, Popover, Typography, Progress, Dropdown, Input,
  Modal, message, Segmented, Tag,
} from 'antd';
import {
  DownloadOutlined,
  CloseOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  LoadingOutlined,
  DeleteOutlined,
  FolderOpenOutlined,
  SearchOutlined,
  MoreOutlined,
  ClearOutlined,
  SettingOutlined,
  FileSearchOutlined,
  ExclamationCircleOutlined,
  ClockCircleOutlined,
  RedoOutlined,
  InboxOutlined,
  InfoCircleOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  CopyOutlined,
} from '@ant-design/icons';
import { useNovelDownloadStore, type DownloadTask } from '@/stores/useNovelDownloadStore';
import { useDownloadStore as useModelDownloadStore, type DownloadState } from '@/stores/useDownloadStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  openNovelsDir, listDownloadTasks, clearFinishedDownloadTasks,
  deleteDownloadTaskRecord, openDownloadTaskPath,
  type DownloadCenterSummary,
} from '@/api/downloader';
import {
  KIND_LABELS, platformLabel, detailRouteFor, formatBytes, isFinishedStatus, isClearableStatus,
  type BackendTaskRow, type DownloadKind,
} from '@/stores/downloadCenter';
import ChapterQualityPanel from './ChapterQualityPanel';
import { OfflineBooksDashboardModal } from './OfflineBooksDashboardModal';
import { FanqieNovelDetailModal } from './FanqieNovelDetailModal';

const { Text } = Typography;

function formatElapsed(seconds: number): string {
  if (!seconds || seconds < 0) return '0:00';
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

function formatETA(percent: number, elapsedSeconds: number): string {
  if (percent <= 0 || percent >= 100 || elapsedSeconds <= 0) return '';
  const remaining = (elapsedSeconds / percent) * (100 - percent);
  if (remaining > 600) return '>10分钟';
  return `预计剩余 ${formatElapsed(remaining)}`;
}

const itemBox: React.CSSProperties = {
  padding: '8px 10px',
  borderRadius: 6,
  background: 'var(--ds-bg-subtle)',
  marginBottom: 6,
};

function DestLine({ destPath, taskKey }: { destPath?: string; taskKey: string }) {
  if (!destPath) return null;
  const open = (mode: 'file' | 'folder') => {
    openDownloadTaskPath(taskKey, mode).catch((e: any) => {
      message.warning(e?.response?.data?.detail || '打开落点失败，文件可能已被移动');
    });
  };
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginTop: 2 }}>
      <Text
        type="secondary"
        style={{ fontSize: 10, flex: 1 }}
        ellipsis={{ tooltip: destPath }}
      >
        {destPath}
      </Text>
      <Button type="link" size="small" style={{ padding: '0 2px', fontSize: 10, height: 16 }}
        onClick={() => open('file')}>
        打开文件
      </Button>
      <Button type="link" size="small" style={{ padding: '0 2px', fontSize: 10, height: 16 }}
        onClick={() => open('folder')}>
        打开文件夹
      </Button>
    </div>
  );
}

function NovelTaskItem({ task, onOpenQualityReport, onOpenDetail }: {
  task: DownloadTask;
  onOpenQualityReport: (bookId: string, bookName: string) => void;
  onOpenDetail: (task: DownloadTask) => void;
}) {
  const { cancelTask, removeTask, retryMissing } = useNovelDownloadStore();
  const isActive =
    task.status === 'pending' || task.status === 'downloading' || task.status === 'analyzing';
  const isActuallyCompleted =
    task.status === 'completed' &&
    (!task.totalChapters || task.currentChapter >= task.totalChapters);
  const isPartial =
    task.status === 'partial' ||
    task.status === 'completed_with_errors' ||
    (task.status === 'completed' && task.totalChapters > 0 && task.currentChapter < task.totalChapters);
  const isFailed = task.status === 'failed' || task.status === 'cancelled' || task.status === 'interrupted';
  const isFinished = isActuallyCompleted;
  const etaText = formatETA(task.percent, task.elapsedSeconds);

  const statusIcon = isActive
    ? <LoadingOutlined style={{ color: 'var(--ds-primary)', fontSize: 12 }} />
    : isFinished
      ? <CheckCircleOutlined style={{ color: 'var(--ds-success-500)', fontSize: 12 }} />
      : isPartial
        ? <ExclamationCircleOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 12 }} />
        : <CloseCircleOutlined style={{ color: 'var(--ds-error-500)', fontSize: 12 }} />;

  return (
    <div style={itemBox}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
        {statusIcon}
        <Text
          strong
          onClick={() => onOpenDetail(task)}
          style={{ fontSize: 12, flex: 1, cursor: 'pointer', color: 'var(--ds-text-primary)' }}
          ellipsis={{ tooltip: `${task.bookName} (点击查看详情)` }}
        >
          {task.bookName}
        </Text>
        <Tag style={{ margin: 0, fontSize: 10, lineHeight: '16px', padding: '0 4px' }}>
          {platformLabel(task.platform)}
        </Tag>
        <Tooltip title="查看详情与阅读">
          <Button type="text" size="small"
            icon={<InfoCircleOutlined style={{ fontSize: 11, color: 'var(--ds-accent)' }} />}
            onClick={() => onOpenDetail(task)}
            style={{ padding: 0, minWidth: 18, height: 18 }} />
        </Tooltip>
        {isActive && (
          <Tooltip title="取消下载（小说下载不支持暂停，只有取消；已下载章节保留，可补全）">
            <Button type="text" size="small" icon={<CloseOutlined style={{ fontSize: 10 }} />}
              onClick={() => cancelTask(task.bookId)}
              style={{ padding: 0, minWidth: 18, height: 18 }} />
          </Tooltip>
        )}
        {!isActive && (
          <Tooltip title="移除记录">
            <Button type="text" size="small" icon={<DeleteOutlined style={{ fontSize: 10 }} />}
              onClick={() => removeTask(task.bookId)}
              style={{ padding: 0, minWidth: 18, height: 18 }} />
          </Tooltip>
        )}
      </div>

      {isActive && (
        <>
          {task.status === 'analyzing' ? (
            <Progress percent={task.percent} size="small" status="active"
              format={() => '正在拆解分析正文'}
              strokeColor={{ from: 'var(--ds-accent)', to: 'var(--ds-primary)' }} />
          ) : (
            <Progress percent={task.percent} size="small" status="active"
              format={(p) => {
                const current = task.currentChapter;
                const total = Math.max(task.totalChapters || 0, current);
                return total > 0 ? `${current}/${total} 章 ${p}%` : `已下载 ${current} 章${p ? ` ${p}%` : ''}`;
              }}
              strokeColor={{ from: 'var(--ds-primary)', to: 'var(--ds-success-500)' }} />
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginTop: 2 }}>
            <ClockCircleOutlined style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }} />
            <Text type="secondary" style={{ fontSize: 10 }}>
              已用 {formatElapsed(task.elapsedSeconds)}{etaText ? ` · ${etaText}` : ''}
              {' · 不支持暂停，可取消后补全'}
            </Text>
          </div>
        </>
      )}
      {isFinished && (
        <Text type="secondary" style={{ fontSize: 11 }}>
          {task.sawAnalyzing
            ? (task.message || '拆解完成')
            : `下载完成 · 共 ${task.totalChapters || task.currentChapter} 章`}
          {task.elapsedSeconds > 0 ? ` · 耗时 ${formatElapsed(task.elapsedSeconds)}` : ''}
          <Button type="link" size="small" icon={<FileSearchOutlined style={{ fontSize: 11 }} />}
            onClick={(e) => { e.stopPropagation(); onOpenQualityReport(task.bookId, task.bookName); }}
            style={{ padding: '0 4px', marginLeft: 6, fontSize: 11, height: 18 }}>
            质量报告
          </Button>
        </Text>
      )}
      {isPartial && (
        <div>
          <Progress percent={task.percent} size="small" status="active"
            strokeColor="var(--ds-warning-500)"
            format={(p) => {
              const current = task.currentChapter;
              const total = Math.max(task.totalChapters || 0, current);
              return total > 0 ? `${current}/${total} 章 ${p}%` : `已下载 ${current} 章`;
            }} />
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 2 }}>
            <Text type="warning" style={{ fontSize: 11, flex: 1 }} ellipsis={{ tooltip: task.message }}>
              {(() => {
                const current = task.currentChapter;
                const total = Math.max(task.totalChapters || 0, current);
                if (total > current) return `未完全下载 · 已下载 ${current}/${total} 章 (缺 ${total - current} 章)`;
                return task.message || '部分章节缺失';
              })()}
              {task.elapsedSeconds > 0 ? ` · 耗时 ${formatElapsed(task.elapsedSeconds)}` : ''}
            </Text>
            <div style={{ display: 'flex', gap: 4, flexShrink: 0 }}>
              <Button type="link" size="small" icon={<FileSearchOutlined style={{ fontSize: 11 }} />}
                onClick={(e) => { e.stopPropagation(); onOpenQualityReport(task.bookId, task.bookName); }}
                style={{ padding: '0 4px', fontSize: 11, height: 18 }}>
                质量报告
              </Button>
              <Button type="link" size="small" icon={<RedoOutlined style={{ fontSize: 11 }} />}
                onClick={(e) => { e.stopPropagation(); retryMissing(task.bookId); }}
                style={{ padding: '0 4px', fontSize: 11, height: 18 }}>
                补全缺失章节
              </Button>
            </div>
          </div>
        </div>
      )}
      {isFailed && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Text type="danger" style={{ fontSize: 11, flex: 1 }} ellipsis={{ tooltip: task.message }}>
            {task.message && !task.message.includes('正在') && !task.message.includes('唤起')
              ? task.message
              : '下载中断或超时，请点击右侧「补全缺失章节」重新尝试'}
          </Text>
          <Button type="link" size="small" icon={<RedoOutlined style={{ fontSize: 11 }} />}
            onClick={(e) => { e.stopPropagation(); retryMissing(task.bookId); }}
            style={{ padding: '0 4px', fontSize: 11, height: 18, flexShrink: 0 }}>
            {task.status === 'interrupted' ? '重试' : '补全缺失章节'}
          </Button>
        </div>
      )}
      <DestLine destPath={task.destPath} taskKey={`novel:${task.bookId}`} />
    </div>
  );
}

function ModelTaskItem({ name, ds }: { name: string; ds: DownloadState }) {
  const { pauseDownload, resumeDownload, cancelDownload, removeDownload, startDownload } =
    useModelDownloadStore();
  const isActive = ds.status === 'downloading' || ds.status === 'paused';
  const speedMB = ds.speed ? (ds.speed / 1024 / 1024).toFixed(1) : '0.0';
  return (
    <div style={itemBox}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
        {ds.status === 'downloading'
          ? <LoadingOutlined style={{ color: 'var(--ds-primary)', fontSize: 12 }} />
          : ds.status === 'success'
            ? <CheckCircleOutlined style={{ color: 'var(--ds-success-500)', fontSize: 12 }} />
            : ds.status === 'paused'
              ? <PauseCircleOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 12 }} />
              : <CloseCircleOutlined style={{ color: 'var(--ds-error-500)', fontSize: 12 }} />}
        <Text strong style={{ fontSize: 12, flex: 1, color: 'var(--ds-text-primary)' }}
          ellipsis={{ tooltip: name }}>
          {name}
        </Text>
        {ds.status === 'downloading' && (
          <Tooltip title="暂停">
            <Button type="text" size="small" icon={<PauseCircleOutlined style={{ fontSize: 11 }} />}
              onClick={() => pauseDownload(name)} style={{ padding: 0, minWidth: 18, height: 18 }} />
          </Tooltip>
        )}
        {ds.status === 'paused' && (
          <Tooltip title="继续">
            <Button type="text" size="small" icon={<PlayCircleOutlined style={{ fontSize: 11 }} />}
              onClick={() => resumeDownload(name, ds.download_url)} style={{ padding: 0, minWidth: 18, height: 18 }} />
          </Tooltip>
        )}
        {isActive && (
          <Tooltip title="取消下载">
            <Button type="text" size="small" icon={<CloseOutlined style={{ fontSize: 10 }} />}
              onClick={() => cancelDownload(name)} style={{ padding: 0, minWidth: 18, height: 18 }} />
          </Tooltip>
        )}
        {!isActive && (
          <Tooltip title="移除记录">
            <Button type="text" size="small" icon={<DeleteOutlined style={{ fontSize: 10 }} />}
              onClick={() => removeDownload(name)} style={{ padding: 0, minWidth: 18, height: 18 }} />
          </Tooltip>
        )}
      </div>
      {isActive && (
        <>
          <Progress percent={ds.progress} size="small"
            status={ds.status === 'downloading' ? 'active' : 'exception'}
            strokeColor={ds.status === 'downloading' ? 'var(--ds-primary)' : 'var(--ds-warning-500)'}
            format={(p) => `${p}%`} />
          <Text type="secondary" style={{ fontSize: 10 }}>
            {formatBytes(ds.bytes)} / {ds.total ? formatBytes(ds.total) : '未知大小'}
            {ds.status === 'downloading' ? ` · ${speedMB} MB/s` : ' · 已暂停'}
          </Text>
        </>
      )}
      {ds.status === 'success' && (
        <Text type="secondary" style={{ fontSize: 11 }}>
          下载完成{ds.total ? ` · ${formatBytes(ds.total)}` : ''}
        </Text>
      )}
      {(ds.status === 'failed' || ds.status === 'cancelled' || ds.status === 'interrupted') && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Text type="danger" style={{ fontSize: 11, flex: 1 }} ellipsis={{ tooltip: ds.error }}>
            {ds.status === 'cancelled' ? '已取消' : ds.error ? `下载失败：${ds.error}` : '下载失败'}
          </Text>
          {ds.download_url && (
            <Button type="link" size="small" icon={<RedoOutlined style={{ fontSize: 11 }} />}
              onClick={() => startDownload(name, ds.download_url)}
              style={{ padding: '0 4px', fontSize: 11, height: 18, flexShrink: 0 }}>
              重试
            </Button>
          )}
        </div>
      )}
      <DestLine destPath={ds.destPath} taskKey={`model:${name}`} />
    </div>
  );
}

function RecordItem({ row, onRemoved, onGoto }: { row: BackendTaskRow; onRemoved: () => void; onGoto: (kind: string) => void }) {
  const finished = isFinishedStatus(row.status);
  const statusText = row.status === 'completed' || row.status === 'success'
    ? '已完成'
    : row.status === 'failed'
      ? '失败'
      : row.status === 'cancelled'
        ? '已取消'
        : row.status === 'interrupted'
          ? '已中断'
          : row.status === 'paused'
            ? '已暂停'
            : '进行中';
  return (
    <div style={itemBox}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        {row.status === 'paused'
          ? <PauseCircleOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 12 }} />
          : finished
            ? (row.status === 'failed' || row.status === 'interrupted'
              ? <CloseCircleOutlined style={{ color: 'var(--ds-error-500)', fontSize: 12 }} />
              : row.status === 'cancelled'
                ? <CloseCircleOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 12 }} />
                : <CheckCircleOutlined style={{ color: 'var(--ds-success-500)', fontSize: 12 }} />)
            : <LoadingOutlined style={{ color: 'var(--ds-primary)', fontSize: 12 }} />}
        <Text strong style={{ fontSize: 12, flex: 1, color: 'var(--ds-text-primary)' }}
          ellipsis={{ tooltip: row.title || row.ref_id }}>
          {row.title || row.ref_id}
        </Text>
        <Tag style={{ margin: 0, fontSize: 10, lineHeight: '16px', padding: '0 4px' }}>
          {KIND_LABELS[(row.kind as DownloadKind)] ?? row.kind}
        </Tag>
        {finished && (
          <Tooltip title="移除记录">
            <Button type="text" size="small" icon={<DeleteOutlined style={{ fontSize: 10 }} />}
              onClick={() => {
                deleteDownloadTaskRecord(row.kind, row.ref_id)
                  .then(onRemoved)
                  .catch(() => message.warning('移除记录失败'));
              }}
              style={{ padding: 0, minWidth: 18, height: 18 }} />
          </Tooltip>
        )}
      </div>
      {!finished && row.status !== 'paused' && (
        <Progress percent={Math.round(row.percent || 0)} size="small" status="active" />
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
        <Text type="secondary" style={{ fontSize: 11, flex: 1 }} ellipsis={{ tooltip: row.message }}>
          {statusText}
          {row.file_size ? ` · ${formatBytes(row.file_size)}` : ''}
          {row.message ? ` · ${row.message}` : ''}
        </Text>
        {(row.status === 'failed' || row.status === 'interrupted')
          && (row.kind === 'plugin' || row.kind === 'update' || row.kind === 'engine') && (
          <Button type="link" size="small" icon={<RedoOutlined style={{ fontSize: 11 }} />}
            onClick={() => onGoto(row.kind)}
            style={{ padding: '0 4px', fontSize: 11, height: 18, flexShrink: 0 }}>
            {row.kind === 'plugin' ? '去插件页重试' : row.kind === 'engine' ? '去引擎设置重试' : '去更新页重试'}
          </Button>
        )}
      </div>
      <DestLine destPath={row.dest_path} taskKey={row.task_key} />
    </div>
  );
}

type FilterKind = 'all' | 'novel' | 'model' | 'file' | 'plugin' | 'update' | 'browser';

export default function DownloadManagerHeader() {
  const [open, setOpen] = useState(false);
  const managerOpenRequest = useNovelDownloadStore((s) => s.managerOpenRequest);
  useEffect(() => {
    if (managerOpenRequest > 0) setOpen(true);
  }, [managerOpenRequest]);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open]);
  useEffect(() => {
    useNovelDownloadStore.getState().cleanupOrphanFailed().catch(() => {});
  }, []);

  const [searchText, setSearchText] = useState('');
  const [filter, setFilter] = useState<FilterKind>('all');
  const [backendRows, setBackendRows] = useState<BackendTaskRow[]>([]);
  const [summary, setSummary] = useState<DownloadCenterSummary | null>(null);
  const [qualityPanelNovelId, setQualityPanelNovelId] = useState('');
  const [qualityPanelTitle, setQualityPanelTitle] = useState('');
  const [offlineModalOpen, setOfflineModalOpen] = useState(false);
  const [detailModalOpen, setDetailModalOpen] = useState(false);
  const [selectedDetail, setSelectedDetail] = useState<{ bookId: string; bookName: string; platform: string } | null>(null);

  const navigate = useNavigate();
  const { theme: currentTheme } = useSettingsStore();
  void currentTheme;
  const novelTasks = useNovelDownloadStore((s) => s.tasks);
  const modelDownloads = useModelDownloadStore((s) => s.downloads);

  const refreshBackend = useCallback(async () => {
    try {
      const { tasks: rows, summary: sum } = await listDownloadTasks(100);
      setBackendRows(rows);
      setSummary(sum);
    } catch {
      // 后端不可达：保留本地缓存展示，不清空
    }
  }, []);

  // 打开面板即对账：小说历史以后端为准、模型状态从后端同步、封面/导出记录拉取
  useEffect(() => {
    if (!open) return undefined;
    void refreshBackend();
    void useNovelDownloadStore.getState().reconcileFromBackend();
    void useModelDownloadStore.getState().syncFromBackend();
    const timer = setInterval(() => { void refreshBackend(); }, 4000);
    return () => clearInterval(timer);
  }, [open, refreshBackend]);

  const modelEntries = useMemo(() => Object.entries(modelDownloads), [modelDownloads]);
  // 后端记录里剔除已由小说/模型 store 展示的行，避免重复
  const recordRows = useMemo(() => {
    const novelIds = new Set(novelTasks.map((t) => t.bookId));
    const modelNames = new Set(Object.keys(modelDownloads));
    return backendRows.filter((r) => {
      if (r.kind === 'novel') return !novelIds.has(r.ref_id);
      if (r.kind === 'model') return !modelNames.has(r.ref_id);
      return true;
    });
  }, [backendRows, novelTasks, modelDownloads]);

  const activeCount =
    novelTasks.filter((t) => ['pending', 'downloading', 'analyzing'].includes(t.status)).length
    + modelEntries.filter(([, ds]) => ds.status === 'downloading' || ds.status === 'paused').length
    + recordRows.filter((r) => !isFinishedStatus(r.status)).length;

  const finishedCount =
    novelTasks.filter((t) => isClearableStatus(t.status)).length
    + modelEntries.filter(([, ds]) => isClearableStatus(ds.status)).length
    + recordRows.filter((r) => isClearableStatus(r.status)).length;

  const totalCount = novelTasks.length + modelEntries.length + recordRows.length;

  const kw = searchText.trim().toLowerCase();
  const match = (text: string) => !kw || searchMatch(text, kw);
  const visibleNovels = (filter === 'all' || filter === 'novel')
    ? novelTasks.filter((t) => match(t.bookName))
    : [];
  const visibleModels = (filter === 'all' || filter === 'model')
    ? modelEntries.filter(([name]) => match(name))
    : [];
  const kindMatchesFilter = (kind: string) =>
    filter === 'all'
    || (filter === 'file' ? (kind === 'cover' || kind === 'export' || kind === 'other') : filter === kind);
  const visibleRecords = recordRows.filter((r) =>
    kindMatchesFilter(r.kind) && match(r.title || r.ref_id));
  const visibleCount = visibleNovels.length + visibleModels.length + visibleRecords.length;

  const openQualityReport = (bookId: string, bookName: string) => {
    setQualityPanelNovelId(bookId);
    setQualityPanelTitle(bookName);
    setOpen(false);
  };

  const openDetail = (task: DownloadTask) => {
    const route = detailRouteFor(task.bookId, task.platform);
    setSelectedDetail({
      bookId: route.detailBookId,
      bookName: task.bookName,
      platform: route.platform,
    });
    setDetailModalOpen(true);
    setOpen(false);
  };

  const confirmClearFinished = () => {
    if (finishedCount === 0) {
      message.info('没有已结束的下载记录可清除');
      return;
    }
    Modal.confirm({
      title: '清除下载历史？',
      content: `将清除 ${finishedCount} 条已结束记录（完成/失败/取消/中断）。进行中与可补全缺失章节的记录不受影响。`,
      okText: '清除已结束',
      cancelText: '取消',
      onOk: async () => {
        let backendOk = true;
        await clearFinishedDownloadTasks().catch(() => { backendOk = false; });
        useNovelDownloadStore.getState().clearFinished();
        useModelDownloadStore.getState().clearFinished();
        await refreshBackend();
        if (backendOk) {
          message.success('已清除已结束的下载记录');
        } else {
          message.warning('本地记录已清除，但后端清除失败，刷新后可能还会出现');
        }
      },
    });
  };

  // 头部只留三点菜单一个入口（离线书库/文件夹不再与菜单重复摆图标）
  const menuItems = [
    {
      key: 'offline-books',
      icon: <InboxOutlined />,
      label: '离线书库',
      onClick: () => { setOpen(false); setOfflineModalOpen(true); },
    },
    {
      key: 'open-folder',
      icon: <FolderOpenOutlined />,
      label: '打开小说下载文件夹',
      onClick: () => { openNovelsDir().catch(() => message.warning('打开小说下载文件夹失败')); },
    },
    {
      key: 'clear-finished',
      icon: <ClearOutlined />,
      label: '清除已结束的下载历史',
      onClick: confirmClearFinished,
    },
    {
      key: 'settings',
      icon: <SettingOutlined />,
      label: '书源与下载设置',
      onClick: () => { setOpen(false); navigate('/settings?tab=download_export'); },
    },
  ];

  const sectionTitle = (kind: DownloadKind, count: number) => (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, margin: '8px 0 6px' }}>
      <Text type="secondary" style={{ fontSize: 11, fontWeight: 600 }}>
        {KIND_LABELS[kind]}（{count}）
      </Text>
      <div style={{ flex: 1, height: 1, background: 'var(--ds-border-subtle)' }} />
    </div>
  );

  const copyDownloadDir = () => {
    if (!summary?.download_dir) return;
    const done = () => message.success('下载目录路径已复制');
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(summary.download_dir).then(done)
        .catch(() => message.warning('复制失败，请长按路径手动复制'));
    } else {
      message.warning('当前环境不支持一键复制');
    }
  };

  const emptyState = (
    <div style={{ padding: '14px 4px 6px', textAlign: 'center' }}>
      <DownloadOutlined style={{ fontSize: 26, color: 'var(--ds-text-tertiary)' }} />
      <Text strong style={{ fontSize: 13, display: 'block', marginTop: 8 }}>暂无下载任务</Text>
      <Text type="secondary" style={{ fontSize: 11, display: 'block', marginTop: 4 }}>
        小说、模型、插件、更新与浏览器下载都会记在这里
      </Text>
      {summary?.download_dir && (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 4, marginTop: 12, textAlign: 'left',
          padding: '6px 8px', borderRadius: 6, background: 'var(--ds-bg-subtle)',
        }}>
          <FolderOpenOutlined style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', flexShrink: 0 }} />
          <Text type="secondary" style={{ fontSize: 11, flex: 1 }}
            ellipsis={{ tooltip: summary.download_dir }}>
            {summary.download_dir}
          </Text>
          <Tooltip title="复制完整路径">
            <Button type="text" size="small" aria-label="复制下载目录路径"
              icon={<CopyOutlined style={{ fontSize: 11 }} />}
              onClick={copyDownloadDir}
              style={{ padding: 0, minWidth: 20, height: 20, flexShrink: 0 }} />
          </Tooltip>
        </div>
      )}
      {summary && (
        <Text type="secondary" style={{ fontSize: 11, display: 'block', marginTop: 6 }}>
          {summary.file_count > 0
            ? `小说下载目录已占用 ${formatBytes(summary.total_bytes)} · ${summary.file_count} 个文件`
            : '小说下载目录为空'}
        </Text>
      )}
      <div style={{ display: 'flex', gap: 8, marginTop: 12, justifyContent: 'center', flexWrap: 'wrap' }}>
        <Button size="small" type="primary" icon={<FolderOpenOutlined />}
          onClick={() => { openNovelsDir().catch(() => message.warning('打开小说下载文件夹失败')); }}>
          打开小说下载文件夹
        </Button>
        <Button size="small" icon={<InboxOutlined />}
          onClick={() => { setOpen(false); setOfflineModalOpen(true); }}>
          离线书库
        </Button>
      </div>
    </div>
  );

  const panelContent = (
    <div style={{ width: 'min(400px, calc(100vw - 32px))', minWidth: 0 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 8 }}>
        <Text strong style={{ fontSize: 13, flex: 1 }}>
          下载中心{activeCount > 0 ? ` · ${activeCount} 个进行中` : ''}
        </Text>
        <Dropdown menu={{ items: menuItems }} trigger={['click']} placement="bottomRight">
          <Button type="text" size="small" aria-label="下载更多操作"
            icon={<MoreOutlined style={{ fontSize: 14 }} />}
            style={{ padding: '2px 6px' }} />
        </Dropdown>
      </div>

      {totalCount > 0 && (
        <>
          <Segmented
            size="small"
            block
            value={filter}
            onChange={(v) => setFilter(v as FilterKind)}
            options={[
              { label: '全部', value: 'all' },
              { label: '小说', value: 'novel' },
              { label: '模型', value: 'model' },
              { label: '文件', value: 'file' },
              { label: '插件', value: 'plugin' },
              { label: '更新', value: 'update' },
              { label: '浏览器', value: 'browser' },
            ]}
            style={{ marginBottom: 8 }}
          />
          <Input
            size="small"
            placeholder="搜索下载项"
            prefix={<SearchOutlined style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }} />}
            allowClear
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            style={{ marginBottom: 4, borderRadius: 6 }}
          />
        </>
      )}

      <div style={{ maxHeight: 340, overflowY: 'auto' }}>
        {totalCount === 0 ? emptyState : visibleCount === 0 ? (
          <Text type="secondary" style={{ fontSize: 12, display: 'block', padding: '12px 4px' }}>
            当前筛选下没有下载项。
          </Text>
        ) : (
          <>
            {visibleNovels.length > 0 && (
              <>
                {filter === 'all' && sectionTitle('novel', visibleNovels.length)}
                {visibleNovels.map((task) => (
                  <NovelTaskItem key={task.bookId} task={task}
                    onOpenQualityReport={openQualityReport} onOpenDetail={openDetail} />
                ))}
              </>
            )}
            {visibleModels.length > 0 && (
              <>
                {filter === 'all' && sectionTitle('model', visibleModels.length)}
                {visibleModels.map(([name, ds]) => (
                  <ModelTaskItem key={name} name={name} ds={ds} />
                ))}
              </>
            )}
            {(['engine', 'cover', 'export', 'plugin', 'update', 'browser', 'model', 'novel', 'other'] as DownloadKind[])
              .map((kind) => {
                const rows = visibleRecords.filter((r) => r.kind === kind);
                if (rows.length === 0) return null;
                return (
                  <div key={kind}>
                    {filter === 'all' && sectionTitle(kind, rows.length)}
                    {rows.map((row) => (
                      <RecordItem key={row.task_key} row={row} onRemoved={() => void refreshBackend()}
                        onGoto={(kind) => {
                          setOpen(false);
                          navigate(kind === 'plugin' ? '/plugins' : kind === 'engine' ? '/settings/local-engine' : '/settings?tab=about');
                        }} />
                    ))}
                  </div>
                );
              })}
          </>
        )}
      </div>

      {totalCount > 0 && summary?.download_dir && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginTop: 8 }}>
          <Text type="secondary" style={{ fontSize: 10, flex: 1 }}
            ellipsis={{ tooltip: summary.download_dir }}>
            小说下载目录：{summary.download_dir}
            {summary.file_count > 0 ? ` · ${formatBytes(summary.total_bytes)}` : ''}
          </Text>
          <Tooltip title="复制完整路径">
            <Button type="text" size="small" aria-label="复制下载目录路径"
              icon={<CopyOutlined style={{ fontSize: 10 }} />}
              onClick={copyDownloadDir}
              style={{ padding: 0, minWidth: 18, height: 18, flexShrink: 0 }} />
          </Tooltip>
        </div>
      )}
    </div>
  );

  return (
    <>
      <Popover
        content={panelContent}
        trigger="click"
        open={open}
        onOpenChange={setOpen}
        placement="bottomRight"
        arrow={false}
        autoAdjustOverflow={{ adjustX: 1, adjustY: 1 }}
        rootClassName="download-center-popover"
      >
        <Tooltip title="下载中心" placement="bottomRight" mouseEnterDelay={0.35} open={open ? false : undefined}>
          <Badge count={activeCount} size="small" offset={[-3, 8]} color="var(--ds-primary)">
            <button type="button" className="ds-topbar-icon-btn" aria-label="下载中心">
              {activeCount > 0
                ? <LoadingOutlined style={{ fontSize: 16 }} />
                : <DownloadOutlined style={{ fontSize: 16 }} />}
            </button>
          </Badge>
        </Tooltip>
      </Popover>

      {qualityPanelNovelId && (
        <ChapterQualityPanel
          novelId={qualityPanelNovelId}
          novelTitle={qualityPanelTitle}
          visible={qualityPanelNovelId !== ''}
          onClose={() => setQualityPanelNovelId('')}
        />
      )}

      <OfflineBooksDashboardModal
        open={offlineModalOpen}
        onClose={() => setOfflineModalOpen(false)}
      />

      {selectedDetail && (
        <FanqieNovelDetailModal
          open={detailModalOpen}
          bookId={selectedDetail.bookId}
          platform={selectedDetail.platform}
          initialTitle={selectedDetail.bookName}
          onClose={() => setDetailModalOpen(false)}
        />
      )}
    </>
  );
}
