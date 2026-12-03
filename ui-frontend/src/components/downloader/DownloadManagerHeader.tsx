/**
 * 下载管理器 - 顶部栏集成
 * 类似浏览器下载管理：图标 + Badge(活跃数) + Popover 面板(任务列表+进度条)
 * 面板头部：文件夹图标(打开下载目录) + 搜索框 + 三点菜单(清除历史/下载设置)
 */

import { useState, useMemo, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { Badge, Tooltip, Button, Popover, Typography, Empty, Progress, Dropdown, Input } from 'antd';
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
} from '@ant-design/icons';
import { useDownloadStore, type DownloadTask } from '@/stores/useNovelDownloadStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { openNovelsDir } from '@/api/downloader';
import ChapterQualityPanel from './ChapterQualityPanel';
import { OfflineBooksDashboardModal } from './OfflineBooksDashboardModal';
import { FanqieNovelDetailModal } from './FanqieNovelDetailModal';

const { Text } = Typography;

/** 格式化秒为 M:SS */
function formatElapsed(seconds: number): string {
  if (!seconds || seconds < 0) return '0:00';
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

/** 根据已用时间和进度估算剩余时间 */
function formatETA(percent: number, elapsedSeconds: number): string {
  if (percent <= 0 || percent >= 100 || elapsedSeconds <= 0) return '';
  const remaining = (elapsedSeconds / percent) * (100 - percent);
  if (remaining > 600) return '>10分钟';
  return `预计剩余 ${formatElapsed(remaining)}`;
}

function TaskItem({ task, isDark: _isDark, onOpenQualityReport, onOpenDetail }: {
  task: DownloadTask;
  isDark: boolean;
  onOpenQualityReport: (bookId: string, bookName: string) => void;
  onOpenDetail: (bookId: string, bookName: string) => void;
}) {
  const { cancelTask, removeTask, retryMissing } = useDownloadStore();
  // analyzing = 拆书 AI 解构阶段，同样是进行中（漏掉会让任务脱离轮询、面板卡死）
  const isActive =
    task.status === 'pending' || task.status === 'downloading' || task.status === 'analyzing';
  const isActuallyCompleted =
    task.status === 'completed' &&
    (!task.totalChapters || task.currentChapter >= task.totalChapters);
  const isPartial =
    task.status === 'partial' ||
    task.status === 'completed_with_errors' ||
    (task.status === 'completed' && task.totalChapters > 0 && task.currentChapter < task.totalChapters);
  const isFailed = task.status === 'failed' || task.status === 'cancelled';
  const isFinished = isActuallyCompleted;

  const statusIcon = isActive
    ? <LoadingOutlined style={{ color: 'var(--ds-primary)', fontSize: 12 }} />
    : isFinished
      ? <CheckCircleOutlined style={{ color: 'var(--ds-success-500)', fontSize: 12 }} />
      : isPartial
        ? <ExclamationCircleOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 12 }} />
        : <CloseCircleOutlined style={{ color: 'var(--ds-error-500)', fontSize: 12 }} />;

  const progressStatus = isActive
    ? 'active' as const
    : isFinished
      ? 'success' as const
      : isPartial
        ? 'active' as const
        : 'exception' as const;

  const etaText = formatETA(task.percent, task.elapsedSeconds);

  return (
    <div
      style={{
        padding: '8px 10px',
        borderRadius: 6,
        background: 'var(--ds-bg-subtle)',
        marginBottom: 6,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
        {statusIcon}
        <Text
          strong
          onClick={() => onOpenDetail(task.bookId, task.bookName)}
          style={{ fontSize: 12, flex: 1, cursor: 'pointer', color: 'var(--ds-text-primary)' }}
          ellipsis={{ tooltip: `${task.bookName} (点击查看小说详情)` }}
        >
          {task.bookName}
        </Text>
        <Tooltip title="查看详情与阅读">
          <Button
            type="text"
            size="small"
            icon={<InfoCircleOutlined style={{ fontSize: 11, color: 'var(--ds-accent)' }} />}
            onClick={() => onOpenDetail(task.bookId, task.bookName)}
            style={{ padding: 0, minWidth: 18, height: 18 }}
          />
        </Tooltip>
        {isActive && (
          <Tooltip title="取消下载">
            <Button
              type="text"
              size="small"
              icon={<CloseOutlined style={{ fontSize: 10 }} />}
              onClick={() => cancelTask(task.bookId)}
              style={{ padding: 0, minWidth: 18, height: 18 }}
            />
          </Tooltip>
        )}
        {!isActive && (
          <Tooltip title="移除记录">
            <Button
              type="text"
              size="small"
              icon={<DeleteOutlined style={{ fontSize: 10 }} />}
              onClick={() => removeTask(task.bookId)}
              style={{ padding: 0, minWidth: 18, height: 18 }}
            />
          </Tooltip>
        )}
      </div>

      {isActive && (
        <>
          {task.status === 'analyzing' ? (
            // V26.8: 拆书解构阶段——分块数≠章节数，显示拆解中而非错误的 0/0 章
            <Progress
              percent={task.percent}
              size="small"
              status="active"
              format={() => `拆解分析中（AI 深度解构正文）`}
              strokeColor={{ from: 'var(--ds-accent)', to: 'var(--ds-primary)' }}
            />
          ) : (
          <Progress
            percent={task.percent}
            size="small"
            status={progressStatus}
            format={(p) => {
              const current = task.currentChapter;
              const total = Math.max(task.totalChapters || 0, current);
              return total > 0
                ? `${current}/${total} 章 ${p}%`
                : `已下载 ${current} 章${p ? ` ${p}%` : ''}`;
            }}
            strokeColor={{ from: 'var(--ds-primary)', to: 'var(--ds-success-500)' }}
          />
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginTop: 2 }}>
            <ClockCircleOutlined style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }} />
            <Text type="secondary" style={{ fontSize: 10 }}>
              已用 {formatElapsed(task.elapsedSeconds)}
              {etaText ? ` · ${etaText}` : ''}
            </Text>
          </div>
        </>
      )}
      {isFinished && (
        <Text type="secondary" style={{ fontSize: 11 }}>
          {/* 走过 AI 拆解阶段时 total_chapters 装的是「段数」，不能报成「共 N 章」
              （实测把 100 章的书显示成「下载完成 · 共 8 章」）——改用后端原文案 */}
          {task.sawAnalyzing
            ? (task.message || '拆解完成')
            : `下载完成 · 共 ${task.totalChapters || task.currentChapter} 章`}
          {task.elapsedSeconds > 0 ? ` · 耗时 ${formatElapsed(task.elapsedSeconds)}` : ''}
          <Button
            type="link"
            size="small"
            icon={<FileSearchOutlined style={{ fontSize: 11 }} />}
            onClick={(e) => {
              e.stopPropagation();
              onOpenQualityReport(task.bookId, task.bookName);
            }}
            style={{ padding: '0 4px', marginLeft: 6, fontSize: 11, height: 18 }}
          >
            质量报告
          </Button>
        </Text>
      )}
      {isPartial && (
        <div>
          <Progress
            percent={task.percent}
            size="small"
            status="active"
            strokeColor="var(--ds-warning-500)"
            format={(p) => {
              const current = task.currentChapter;
              const total = Math.max(task.totalChapters || 0, current);
              return total > 0
                ? `${current}/${total} 章 ${p}%`
                : `已下载 ${current} 章`;
            }}
          />
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 2 }}>
            <Text type="warning" style={{ fontSize: 11, flex: 1 }} ellipsis={{ tooltip: task.message }}>
              {(() => {
                const current = task.currentChapter;
                const total = Math.max(task.totalChapters || 0, current);
                if (total > current) {
                  return `未完全下载 · 已下载 ${current}/${total} 章 (缺 ${total - current} 章)`;
                }
                return task.message || `部分章节缺失`;
              })()}
              {task.elapsedSeconds > 0 ? ` · 耗时 ${formatElapsed(task.elapsedSeconds)}` : ''}
            </Text>
            <div style={{ display: 'flex', gap: 4, flexShrink: 0 }}>
              <Button
                type="link"
                size="small"
                icon={<FileSearchOutlined style={{ fontSize: 11 }} />}
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenQualityReport(task.bookId, task.bookName);
                }}
                style={{ padding: '0 4px', fontSize: 11, height: 18 }}
              >
                质量报告
              </Button>
              <Button
                type="link"
                size="small"
                icon={<RedoOutlined style={{ fontSize: 11 }} />}
                onClick={(e) => {
                  e.stopPropagation();
                  retryMissing(task.bookId);
                }}
                style={{ padding: '0 4px', fontSize: 11, height: 18 }}
              >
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
          <Button
            type="link"
            size="small"
            icon={<RedoOutlined style={{ fontSize: 11 }} />}
            onClick={(e) => {
              e.stopPropagation();
              retryMissing(task.bookId);
            }}
            style={{ padding: '0 4px', fontSize: 11, height: 18, flexShrink: 0 }}
          >
            补全缺失章节
          </Button>
        </div>
      )}
    </div>
  );
}

export default function DownloadManagerHeader() {
  const [open, setOpen] = useState(false);
  // V26.8: 任何下载触发（addTask/registerTask/retryMissing）→ 自动展开下载管理（用户要求）
  const managerOpenRequest = useDownloadStore((s: { managerOpenRequest: number }) => s.managerOpenRequest);
  useEffect(() => {
    if (managerOpenRequest > 0) setOpen(true);
  }, [managerOpenRequest]);
  // V26.8: 页面加载时自动清理「后端重启导致的孤儿失败任务」（后端 404 才清，网络错误不误删）
  useEffect(() => {
    useDownloadStore.getState().cleanupOrphanFailed().catch(() => {});
  }, []);
  const [searchText, setSearchText] = useState('');
  const [qualityPanelNovelId, setQualityPanelNovelId] = useState('');
  const [qualityPanelTitle, setQualityPanelTitle] = useState('');
  const [offlineModalOpen, setOfflineModalOpen] = useState(false);
  const [detailModalOpen, setDetailModalOpen] = useState(false);
  const [selectedDetailBook, setSelectedDetailBook] = useState<{ bookId: string; bookName: string } | null>(null);

  const navigate = useNavigate();
  const { theme: currentTheme } = useSettingsStore();
  const isDark = currentTheme === 'dark';
  const { tasks, clearAll, hasActiveDownloads } = useDownloadStore();

  const activeCount = tasks.filter(
    t => t.status === 'pending' || t.status === 'downloading' || t.status === 'analyzing',
  ).length;

  const openQualityReport = (bookId: string, bookName: string) => {
    setQualityPanelNovelId(bookId);
    setQualityPanelTitle(bookName);
    setOpen(false); // 关闭下载面板，让质量报告面板显示
  };

  const openDetail = (bookId: string, bookName: string) => {
    setSelectedDetailBook({ bookId, bookName });
    setDetailModalOpen(true);
    setOpen(false);
  };

  // 搜索过滤
  const filteredTasks = useMemo(() => {
    if (!searchText.trim()) return tasks;
    const kw = searchText.trim().toLowerCase();
    return tasks.filter(t => t.bookName.toLowerCase().includes(kw));
  }, [tasks, searchText]);

  // 三点菜单
  const menuItems = [
    {
      key: 'offline-books',
      icon: <InboxOutlined />,
      label: '宿主机离线书库',
      onClick: () => {
        setOpen(false);
        setOfflineModalOpen(true);
      },
    },
    {
      key: 'open-folder',
      icon: <FolderOpenOutlined />,
      label: '打开下载文件夹',
      onClick: () => { openNovelsDir().catch(() => {}); },
    },
    {
      key: 'clear-all',
      icon: <ClearOutlined />,
      label: '清除所有下载历史记录',
      onClick: () => { clearAll(); },
    },
    {
      key: 'settings',
      icon: <SettingOutlined />,
      label: '书源与设置',
      onClick: () => { setOpen(false); navigate('/settings?tab=general'); },
    },
  ];

  const panelContent = (
    <div style={{ width: 330 }}>
      {/* 头部：标题 + 离线库 + 文件夹图标 + 三点菜单 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 8 }}>
        <Text strong style={{ fontSize: 13, flex: 1 }}>下载</Text>
        <Tooltip title="宿主机离线书库">
          <Button
            type="text"
            size="small"
            icon={<InboxOutlined style={{ fontSize: 14, color: 'var(--ds-accent)' }} />}
            onClick={() => {
              setOpen(false);
              setOfflineModalOpen(true);
            }}
            style={{ padding: '2px 6px' }}
          />
        </Tooltip>
        <Tooltip title="打开下载文件夹">
          <Button
            type="text"
            size="small"
            icon={<FolderOpenOutlined style={{ fontSize: 14 }} />}
            onClick={() => { openNovelsDir().catch(() => {}); }}
            style={{ padding: '2px 6px' }}
          />
        </Tooltip>
        <Dropdown menu={{ items: menuItems }} trigger={['click']} placement="bottomRight">
          <Button
            type="text"
            size="small"
            icon={<MoreOutlined style={{ fontSize: 14 }} />}
            style={{ padding: '2px 6px' }}
          />
        </Dropdown>
      </div>

      {/* 搜索框 */}
      <Input
        size="small"
        placeholder="搜索下载项"
        prefix={<SearchOutlined style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }} />}
        allowClear
        value={searchText}
        onChange={(e) => setSearchText(e.target.value)}
        style={{ marginBottom: 8, borderRadius: 6 }}
      />

      {/* 任务列表 */}
      <div style={{ maxHeight: 300, overflowY: 'auto' }}>
        {filteredTasks.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={<Text type="secondary" style={{ fontSize: 12 }}>暂无下载任务</Text>}
            style={{ padding: '16px 0' }}
          />
        ) : (
          filteredTasks.map(task => (
            <TaskItem
              key={task.bookId}
              task={task}
              isDark={isDark}
              onOpenQualityReport={openQualityReport}
              onOpenDetail={openDetail}
            />
          ))
        )}
      </div>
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
      >
        <Tooltip title="下载管理" placement="bottomRight" mouseEnterDelay={0.35} open={open ? false : undefined}>
          {/* 与顶栏其余图标按钮同一个 .ds-topbar-icon-btn 盒子（32px）。
              原来用 antd 的 circle+small（28px），在同排里矮 4px、图标中心高 2.8px，
              且角标锚点跟着上移会顶出 35px 的头部。offset 的 y=8 与灵感角标同值。 */}
          <Badge count={activeCount} size="small" offset={[-3, 8]} color="var(--ds-primary)">
            <button
              type="button"
              className="ds-topbar-icon-btn"
              aria-label="下载管理"
            >
              {hasActiveDownloads()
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

      {/* 宿主机离线书库大盘 */}
      <OfflineBooksDashboardModal
        open={offlineModalOpen}
        onClose={() => setOfflineModalOpen(false)}
      />

      {/* 联动 1:1 详情弹窗 */}
      {selectedDetailBook && (
        <FanqieNovelDetailModal
          open={detailModalOpen}
          bookId={selectedDetailBook.bookId}
          initialTitle={selectedDetailBook.bookName}
          onClose={() => setDetailModalOpen(false)}
        />
      )}
    </>
  );
}
