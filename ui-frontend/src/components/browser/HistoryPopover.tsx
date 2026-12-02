/**
 * HistoryPopover.tsx — 对标 Chrome / Edge 的历史记录弹窗 (Ctrl+H)
 *
 * 展示最近访问过的网页，支持关键词筛选、一键跳转、单项删除与清空历史。
 */

import { useEffect, useState } from 'react';
import { Button, Input, Modal, Popover, Tooltip, message } from 'antd';
import {
  HistoryOutlined,
  SearchOutlined,
  CloseOutlined,
  DeleteOutlined,
  GlobalOutlined,
} from '@ant-design/icons';
import {
  BROWSER_HISTORY_CHANGED_EVENT,
  clearHistory,
  readHistory,
  removeHistoryItem,
  type BrowserHistoryItem,
} from './browserEvents';

export interface HistoryPopoverProps {
  onOpenUrl: (url: string) => void;
  children: React.ReactElement;
}

function formatTime(ts: number): string {
  const diff = Date.now() - ts;
  if (diff < 60000) return '刚刚';
  if (diff < 3600000) return `${Math.floor(diff / 60000)} 分钟前`;
  const d = new Date(ts);
  const now = new Date();
  const isToday =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  const timeStr = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  if (isToday) return timeStr;
  return `${d.getMonth() + 1}/${d.getDate()} ${timeStr}`;
}

export default function HistoryPopover({ onOpenUrl, children }: HistoryPopoverProps) {
  const [open, setOpen] = useState(false);
  const [historyList, setHistoryList] = useState<BrowserHistoryItem[]>(() => readHistory());
  const [search, setSearch] = useState('');

  useEffect(() => {
    const refresh = () => setHistoryList(readHistory());
    window.addEventListener(BROWSER_HISTORY_CHANGED_EVENT, refresh);
    window.addEventListener('storage', refresh);
    return () => {
      window.removeEventListener(BROWSER_HISTORY_CHANGED_EVENT, refresh);
      window.removeEventListener('storage', refresh);
    };
  }, []);

  const filtered = historyList.filter((item) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return item.title.toLowerCase().includes(q) || item.url.toLowerCase().includes(q);
  });

  const handleClearAll = () => {
    Modal.confirm({
      title: '清空所有浏览历史？',
      content: '此操作将清除本地保存的所有内置浏览器历史记录，无法恢复。',
      okText: '清空',
      okType: 'danger',
      cancelText: '取消',
      onOk: () => {
        clearHistory();
        message.success('已清空浏览历史');
      },
    });
  };

  const content = (
    <div style={{ width: 340, display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 13 }}>
          <HistoryOutlined style={{ color: 'var(--ds-primary)' }} />
          <span>浏览历史</span>
          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', fontWeight: 'normal' }}>
            ({historyList.length})
          </span>
        </div>
        {historyList.length > 0 && (
          <Button
            type="text"
            danger
            size="small"
            icon={<DeleteOutlined style={{ fontSize: 11 }} />}
            onClick={handleClearAll}
            style={{ fontSize: 11, padding: '0 4px' }}
          >
            清空
          </Button>
        )}
      </div>

      <Input
        size="small"
        placeholder="搜索浏览历史..."
        prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 12 }} />}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        allowClear
      />

      <div style={{ maxHeight: 320, overflowY: 'auto', display: 'flex', flexDirection: 'column' }}>
        {filtered.length === 0 ? (
          <div style={{ padding: '24px 8px', textAlign: 'center', fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
            {search ? '没有找到匹配的历史记录' : '暂无浏览历史'}
          </div>
        ) : (
          filtered.map((item) => (
            <div
              key={item.id}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                padding: '6px 8px',
                borderRadius: 6,
                cursor: 'pointer',
                borderBottom: '1px solid var(--ds-border)',
                transition: 'background 0.15s',
              }}
              onMouseEnter={(e) => {
                e.currentTarget.style.background = 'var(--ds-bg-hover, var(--ds-alpha-black-3))';
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.background = 'transparent';
              }}
              onClick={() => {
                setOpen(false);
                onOpenUrl(item.url);
              }}
            >
              <GlobalOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 13, flex: 'none' }} />
              <div style={{ flex: 1, minWidth: 0 }}>
                <div
                  style={{
                    fontSize: 12,
                    fontWeight: 500,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    color: 'var(--ds-text-primary, inherit)',
                  }}
                  title={item.title || item.url}
                >
                  {item.title || item.url.replace(/^https?:\/\//, '')}
                </div>
                <div
                  style={{
                    fontSize: 11,
                    color: 'var(--ds-text-tertiary)',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                  }}
                >
                  <span
                    style={{
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                      maxWidth: 180,
                    }}
                  >
                    {item.url.replace(/^https?:\/\//, '')}
                  </span>
                  <span style={{ fontSize: 10, flex: 'none' }}>{formatTime(item.visitedAt)}</span>
                </div>
              </div>
              <Tooltip title="从历史中删除">
                <Button
                  type="text"
                  size="small"
                  icon={<CloseOutlined style={{ fontSize: 11 }} />}
                  onClick={(e) => {
                    e.stopPropagation();
                    removeHistoryItem(item.id);
                  }}
                  style={{ width: 22, height: 22, padding: 0, flex: 'none' }}
                />
              </Tooltip>
            </div>
          ))
        )}
      </div>
    </div>
  );

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      content={content}
      trigger="click"
      placement="bottomRight"
    >
      {children}
    </Popover>
  );
}
