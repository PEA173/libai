import React from 'react';
import { Button, Input, Select, Tag, Typography, Badge, Space, Tooltip, message } from 'antd';
import { memosApi } from '../../api/creative';
import {
  PushpinOutlined,
  PlusOutlined,
  QuestionCircleOutlined,
  ExpandOutlined,
  CompressOutlined,
  DeleteOutlined,
  EyeOutlined,
  AppstoreOutlined,
  BarsOutlined,
  ImportOutlined,
} from '@ant-design/icons';
import type { ThemeColors, MemoItem } from './editorTypes';
import { Icon } from '../../design-system/icons';

const { Text } = Typography;

export type MemoViewMode = 'standard' | 'compact' | 'translucent';

/** 备忘录标签 → 图标名 */
const MEMO_ICON: Record<string, 'lightbulb' | 'circle-dot' | 'highlighter' | 'wrench'> = {
  灵感: 'lightbulb',
  待办: 'circle-dot',
  笔记: 'highlighter',
  修正: 'wrench',
};

interface EditorMemoPanelProps {
  theme: ThemeColors;
  memos: MemoItem[];
  setMemos: React.Dispatch<React.SetStateAction<MemoItem[]>>;
  memoInput: string;
  setMemoInput: (v: string) => void;
  memoTag: MemoItem['tag'];
  setMemoTag: (v: MemoItem['tag']) => void;
  memoFilter: string;
  setMemoFilter: (v: string) => void;
  selectedChapter: string;
  /** 备忘落库归属作品；无作品时不许假装记下 */
  novelId?: string;
  onInsertToEditor?: (text: string) => void;
  /** 素材箱页签内嵌：常展开、无折叠头（底部常驻面板已下线） */
  embedded?: boolean;
}

export default function EditorMemoPanel({
  theme,
  memos,
  setMemos,
  memoInput,
  setMemoInput,
  memoTag,
  setMemoTag,
  memoFilter,
  setMemoFilter,
  selectedChapter,
  novelId,
  onInsertToEditor,
  embedded = false,
}: EditorMemoPanelProps) {
  const [memoPanelOpen, setMemoPanelOpen] = React.useState(embedded);
  const [viewMode, setViewMode] = React.useState<MemoViewMode>(() => {
    try {
      const saved = localStorage.getItem('lzh_memo_panel_mode');
      if (saved === 'compact' || saved === 'translucent' || saved === 'standard') {
        return saved;
      }
    } catch {
      // ignore
    }
    return 'standard';
  });

  const handleChangeViewMode = (mode: MemoViewMode, e: React.MouseEvent) => {
    e.stopPropagation();
    setViewMode(mode);
    try {
      localStorage.setItem('lzh_memo_panel_mode', mode);
    } catch {
      // ignore
    }
  };

  // 章节备忘录落库（/creative/memos）：后端成功才动界面，失败明示且保留输入，
  // 此前只存内存 useState，刷新即丢还装作记下了。
  const handleAddMemo = async () => {
    const text = memoInput.trim();
    if (!text) return;
    if (!novelId) {
      message.warning('请先打开一部作品，备忘录才能落库保存');
      return;
    }
    try {
      const res: any = await memosApi.create({
        novel_id: novelId,
        title: text,
        content: text,
        category: memoTag,
        is_pinned: 0,
        chapter_key: selectedChapter,
      } as any);
      const row = res?.data ?? res;
      if (!row?.id) throw new Error('后端未返回备忘记录');
      const newMemo: MemoItem = {
        id: String(row.id),
        content: text,
        chapterKey: selectedChapter,
        tag: memoTag,
        createdAt: new Date().toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }),
        pinned: false,
      };
      setMemos((prev) => [newMemo, ...prev]);
      setMemoInput('');
    } catch {
      message.error('备忘录保存失败，未落库，请重试');
    }
  };

  const handleDeleteMemo = async (id: string) => {
    try {
      await memosApi.remove(id);
      setMemos((prev) => prev.filter((m) => m.id !== id));
    } catch {
      message.error('备忘录删除失败，记录还在，请重试');
    }
  };

  const handleTogglePin = async (id: string) => {
    const target = memos.find((m) => m.id === id);
    if (!target) return;
    try {
      await memosApi.update(id, { is_pinned: target.pinned ? 0 : 1 } as any);
      setMemos((prev) =>
        prev.map((m) => (m.id === id ? { ...m, pinned: !m.pinned } : m))
      );
    } catch {
      message.error('备忘录置顶状态保存失败，请重试');
    }
  };

  // 支持按 Esc 键快速收起备忘录面板
  React.useEffect(() => {
    if (!memoPanelOpen || embedded) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMemoPanelOpen(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [memoPanelOpen, embedded]);

  return (
    <div
      style={{
        borderTop: memoPanelOpen ? `1px solid ${theme.border}` : 'none',
        flexShrink: 0,
      }}
    >
      {!embedded && (
      <div
        style={{
          height: 36,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0 16px',
          background: theme.toolbarBg,
          cursor: 'pointer',
          userSelect: 'none',
        }}
        onClick={() => setMemoPanelOpen(!memoPanelOpen)}
      >
        <Space size={8} align="center">
          <PushpinOutlined style={{ color: 'var(--ds-warning)', fontSize: 13 }} />
          <Text style={{ color: theme.textSecondary, fontSize: 12, fontWeight: 500 }}>
            章节备忘录
          </Text>
          <Badge count={memos.filter(m => m.chapterKey === selectedChapter).length} size="small" style={{ background: 'var(--ds-warning)' }} aria-label="当前章节备忘录数量" />
          <Tooltip title="记录当前章节的创作灵感、待办事项和修正笔记，支持标签分类和置顶">
            <QuestionCircleOutlined style={{ color: theme.textTertiary, fontSize: 11 }} />
          </Tooltip>
        </Space>
        <Space size={6} align="center">
          {memoPanelOpen && (
            <Space size={2} onClick={e => e.stopPropagation()}>
              <Tooltip title="紧凑迷你视图（针对小屏/高缩放防遮挡，高度仅110px）">
                <Button
                  type="text"
                  size="small"
                  icon={<AppstoreOutlined style={{ fontSize: 12, color: viewMode === 'compact' ? 'var(--ds-primary)' : theme.textTertiary }} />}
                  onClick={(e) => handleChangeViewMode('compact', e)}
                  aria-label="紧凑视图"
                  style={{ width: 22, height: 22, minWidth: 22, padding: 0 }}
                />
              </Tooltip>
              <Tooltip title="半透明轻透视图（不遮挡正文视线）">
                <Button
                  type="text"
                  size="small"
                  icon={<EyeOutlined style={{ fontSize: 12, color: viewMode === 'translucent' ? 'var(--ds-primary)' : theme.textTertiary }} />}
                  onClick={(e) => handleChangeViewMode('translucent', e)}
                  aria-label="半透明视图"
                  style={{ width: 22, height: 22, minWidth: 22, padding: 0 }}
                />
              </Tooltip>
              <Tooltip title="标准展开视图">
                <Button
                  type="text"
                  size="small"
                  icon={<BarsOutlined style={{ fontSize: 12, color: viewMode === 'standard' ? 'var(--ds-primary)' : theme.textTertiary }} />}
                  onClick={(e) => handleChangeViewMode('standard', e)}
                  aria-label="标准视图"
                  style={{ width: 22, height: 22, minWidth: 22, padding: 0 }}
                />
              </Tooltip>
            </Space>
          )}
          {!memoPanelOpen && memos.filter(m => m.pinned && m.chapterKey === selectedChapter).length > 0 && (
            <Text style={{ color: 'var(--ds-warning)', fontSize: 11 }}>
              {memos.filter(m => m.pinned && m.chapterKey === selectedChapter).length} 条置顶
            </Text>
          )}
          {memoPanelOpen ? <CompressOutlined style={{ color: theme.textTertiary, fontSize: 11 }} /> : <ExpandOutlined style={{ color: theme.textTertiary, fontSize: 11 }} />}
        </Space>
      </div>
      )}

      {(embedded || memoPanelOpen) && (
        <div
          style={{
            padding: viewMode === 'compact' ? '6px 16px' : '10px 16px',
            background: theme.bg,
            maxHeight: embedded ? 'none' : viewMode === 'compact' ? 110 : 200,
            overflow: 'auto',
            opacity: viewMode === 'translucent' ? 0.9 : 1,
            backdropFilter: viewMode === 'translucent' ? 'blur(8px)' : 'none',
            transition: 'max-height 0.2s ease, opacity 0.2s ease',
          }}
          onClick={e => e.stopPropagation()}
        >
          {/* 输入区 */}
          <div style={{ display: 'flex', gap: 8, marginBottom: 10, alignItems: 'center' }}>
            <Input
              size="small"
              placeholder="添加备忘录..."
              value={memoInput}
              onChange={e => setMemoInput(e.target.value)}
              onPressEnter={handleAddMemo}
              style={{
                flex: 1,
                background: theme.cardBg,
                borderColor: theme.border,
                color: theme.textPrimary,
                borderRadius: 6,
                fontSize: 12,
              }}
            />
            <Select
              value={memoTag}
              onChange={setMemoTag}
              size="small"
              style={{ width: 92 }}
              popupMatchSelectWidth={false}
              options={[
                { value: '灵感', label: <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><Icon name="lightbulb" size={12} tone="success" />灵感</span> },
                { value: '待办', label: <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><Icon name="circle-dot" size={12} tone="accent" />待办</span> },
                { value: '笔记', label: <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><Icon name="highlighter" size={12} tone="secondary" />笔记</span> },
                { value: '修正', label: <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><Icon name="wrench" size={12} tone="warning" />修正</span> },
              ]}
            />
            <Button
              type="primary"
              size="small"
              icon={<PlusOutlined />}
              onClick={handleAddMemo}
              disabled={!memoInput.trim()}
              style={{
                background: memoInput.trim() ? theme.accent : theme.border,
                border: 'none',
                borderRadius: 6,
                fontSize: 12,
              }}
            >
              添加
            </Button>
          </div>

          {/* 筛选（紧凑模式下隐藏或单行精简） */}
          {viewMode !== 'compact' && (
            <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
              {['all', '灵感', '待办', '笔记', '修正'].map(f => (
                <Tag
                  key={f}
                  color={memoFilter === f ? 'var(--ds-warning)' : 'transparent'}
                  style={{
                    color: memoFilter === f ? 'var(--ds-text-primary)' : theme.textTertiary,
                    borderColor: memoFilter === f ? 'var(--ds-warning)' : theme.border,
                    cursor: 'pointer',
                    fontSize: 11,
                    borderRadius: 10,
                    padding: '0 8px',
                    margin: 0,
                  }}
                  onClick={() => setMemoFilter(f)}
                >
                  {f === 'all' ? '全部' : f}
                </Tag>
              ))}
            </div>
          )}

          {/* 备忘录列表（紧凑模式下采用横向滚动的卡片排列，最大化节省垂直视野） */}
          <div
            style={{
              display: 'flex',
              flexDirection: viewMode === 'compact' ? 'row' : 'column',
              gap: 6,
              overflowX: viewMode === 'compact' ? 'auto' : 'visible',
              paddingBottom: viewMode === 'compact' ? 4 : 0,
            }}
          >
            {memos
              .filter(m => m.chapterKey === selectedChapter)
              .filter(m => memoFilter === 'all' || m.tag === memoFilter)
              .sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0))
              .map(memo => (
                <div
                  key={memo.id}
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: 8,
                    padding: viewMode === 'compact' ? '4px 8px' : '8px 10px',
                    borderRadius: 6,
                    background: memo.pinned ? 'var(--ds-surface-secondary)' : theme.cardBg,
                    border: `1px solid ${memo.pinned ? 'var(--ds-warning)' : theme.border}`,
                    transition: 'all 0.2s',
                    minWidth: viewMode === 'compact' ? 180 : 'auto',
                    maxWidth: viewMode === 'compact' ? 240 : 'none',
                    flexShrink: 0,
                  }}
                >
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: viewMode === 'compact' ? 2 : 4 }}>
                      <Tag
                        color="transparent"
                        style={{
                          color: memo.tag === '灵感' ? 'var(--ds-success)' : memo.tag === '待办' ? 'var(--ds-primary)' : memo.tag === '修正' ? 'var(--ds-error)' : 'var(--ds-warning)',
                          borderColor: 'var(--ds-border)',
                          fontSize: 10,
                          borderRadius: 8,
                          padding: '0 6px',
                          margin: 0,
                          lineHeight: '18px',
                        }}
                      >
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                        <Icon name={MEMO_ICON[memo.tag] || 'highlighter'} size={11} />
                        {memo.tag}
                      </span>
                      </Tag>
                      <Text style={{ color: theme.textTertiary, fontSize: 10 }}>{memo.createdAt}</Text>
                    </div>
                    <Text
                      style={{
                        color: theme.textSecondary,
                        fontSize: 12,
                        lineHeight: 1.4,
                        display: 'block',
                        whiteSpace: viewMode === 'compact' ? 'nowrap' : 'normal',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                      title={memo.content}
                    >
                      {memo.content}
                    </Text>
                  </div>
                  <div style={{ display: 'flex', gap: 2, flexShrink: 0 }}>
                    {onInsertToEditor && (
                      <Tooltip title="插入到当前章节正文">
                        <Button
                          type="text"
                          size="small"
                          icon={<ImportOutlined style={{ fontSize: 11, color: theme.textTertiary }} />}
                          onClick={() => onInsertToEditor(memo.content)}
                          style={{ width: 24, height: 24, minWidth: 24 }}
                          aria-label="插入正文"
                        />
                      </Tooltip>
                    )}
                    <Tooltip title={memo.pinned ? '取消置顶' : '置顶'}>
                      <Button
                        type="text"
                        size="small"
                        icon={<PushpinOutlined style={{ fontSize: 11, color: memo.pinned ? 'var(--ds-warning)' : theme.textTertiary }} />}
                        onClick={() => handleTogglePin(memo.id)}
                        style={{ width: 24, height: 24, minWidth: 24 }}
                        aria-label={memo.pinned ? '取消置顶' : '置顶'}
                      />
                    </Tooltip>
                    <Tooltip title="删除">
                      <Button
                        type="text"
                        size="small"
                        icon={<DeleteOutlined style={{ fontSize: 11, color: theme.textTertiary }} />}
                        onClick={() => handleDeleteMemo(memo.id)}
                        style={{ width: 24, height: 24, minWidth: 24 }}
                        aria-label="删除备忘录"
                      />
                    </Tooltip>
                  </div>
                </div>
              ))}
            {memos.filter(m => m.chapterKey === selectedChapter).filter(m => memoFilter === 'all' || m.tag === memoFilter).length === 0 && (
              <div style={{ textAlign: 'center', padding: '16px 0' }}>
                <Text style={{ color: theme.textTertiary, fontSize: 12 }}>暂无备忘录</Text>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
