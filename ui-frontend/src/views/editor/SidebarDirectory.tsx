/**
 * SidebarDirectory.tsx
 * 编辑器侧边栏 - 章节目录面板（高性能重构版）
 *
 * 核心特性：
 * 1. 抽屉式遮罩拉出设计（transform + overflow-hidden）
 * 2. 禁止弹性收缩（flexShrink: 0）防止挤压变形
 * 3. 安全类型比较（String() 转换）确保高亮正确
 * 4. ResizeObserver 监听高度变化自动滚屏
 * 5. 标题智能清洗（去除重复的"第xxx章"前缀）
 */
import React, { memo, useRef, useCallback, useEffect, useState, useMemo } from 'react';
import { Button, Tree, Popconfirm, Tooltip, Input } from 'antd';
import { PlusOutlined, DeleteOutlined, EditOutlined, SearchOutlined } from '@ant-design/icons';

export interface SidebarDirectoryProps {
  treeData: any[];
  chapterList: Array<{ key: string; title: string; wordCount?: number; status?: string }>;
  selectedChapter: string;
  onSelectChapter: (keys: React.Key[]) => void;
  onAddChapter: () => void;
  onDeleteChapter: (chapterId: string) => void;
  onRenameChapter: (chapterId: string, newTitle: string) => void;
  /** 拖拽章节重新排序 */
  onReorderChapters?: (dragKey: string, targetKey: string, dropPosition: number) => void;
  /** 在指定章节之后新建章节（中间插入） */
  onAddChapterAfter: (chapterId: string) => void;
  /** 最近删除的章节标题（存在时展示撤回入口） */
  lastDeletedTitle?: string;
  onRestoreDeleted?: () => void;
  theme: {
    border: string;
    activeBg: string;
    accent: string;
    textSecondary: string;
    textTertiary: string;
    hoverBg: string;
    textPrimary: string;
    cardBg?: string;
    bg?: string;
  };
}

const SidebarDirectory = memo(function SidebarDirectory({
  treeData,
  selectedChapter,
  onSelectChapter,
  onAddChapter,
  onDeleteChapter,
  onRenameChapter,
  onReorderChapters,
  onAddChapterAfter,
  lastDeletedTitle,
  onRestoreDeleted,
  theme,
}: SidebarDirectoryProps) {
  /* ---- 折叠状态：纯 ref，零 React 重渲染 ---- */
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const treeRef = useRef<any>(null);
  const [containerHeight, setContainerHeight] = useState<number>(500);

  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const updateHeight = () => {
      const h = el.clientHeight;
      if (h > 0) setContainerHeight(h);
    };
    updateHeight();
    const ro = new ResizeObserver(() => updateHeight());
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  /* ---- 内联改名状态：正在编辑的节点 key 与输入值 ---- */
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [editValue, setEditValue] = useState('');

  /* ---- 目录章节关键字快速搜索过滤 ---- */
  const [filterKeyword, setFilterKeyword] = useState('');
  const filteredTreeData = useMemo(() => {
    if (!filterKeyword.trim()) return treeData;
    const kw = filterKeyword.trim().toLowerCase();
    return treeData.filter((node) =>
      String(node.title || '').toLowerCase().includes(kw) ||
      String(node.rawTitle || '').toLowerCase().includes(kw)
    );
  }, [treeData, filterKeyword]);

  const commitRename = useCallback((key: string) => {
    if (editingKey !== null) {
      const val = editValue.trim();
      if (val) onRenameChapter(key, val);
    }
    setEditingKey(null);
    setEditValue('');
  }, [editValue, onRenameChapter, editingKey]);

  /** 滚动到当前选中章节（防抖版本）：优先使用 antd 虚拟滚动内置 scrollTo API，DOM 兜底 */
  const scrollToSelected = useCallback(() => {
    if (!selectedChapter) return () => {};
    const timer = setTimeout(() => {
      // 1. 优先调用 antd Tree 虚拟滚动实例的 scrollTo({ key })，即使 DOM 不在当前视口也能准确计算高度并滚入
      if (treeRef.current && typeof treeRef.current.scrollTo === 'function') {
        try {
          treeRef.current.scrollTo({ key: selectedChapter, align: 'auto' });
          return;
        } catch {
          // 降级到 DOM
        }
      }
      // 2. DOM 兜底
      const treeNodes = scrollContainerRef.current?.querySelectorAll('.ant-tree-treenode-selected');
      if (treeNodes && treeNodes.length > 0) {
        treeNodes[0].scrollIntoView({ behavior: 'auto', block: 'nearest' });
      }
    }, 50);
    return () => clearTimeout(timer);
  }, [selectedChapter]);

  /* ---- 自定义节点标题：章节名 + 悬停删除按钮 ---- */
  const titleRender = useCallback((node: any) => {
    const key = String(node.key);
    const isSelected = key === String(selectedChapter);
    const isEditing = key === editingKey;

    // 编辑态：内联输入框
    if (isEditing) {
      return (
        <span
          key={`row-${key}`}
          className="vram-tree-title"
          data-chapter-id={key}
          data-context-title={String(node.title)}
          style={{ display: 'flex', alignItems: 'center', gap: 4, width: '100%', paddingRight: 4 }}
        >
          <Input
            size="small"
            autoFocus
            value={editValue}
            onChange={(e) => setEditValue(e.target.value)}
            onBlur={() => commitRename(key)}
            onPressEnter={() => commitRename(key)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') { setEditingKey(null); setEditValue(''); }
            }}
            onClick={(e) => e.stopPropagation()}
            onMouseDown={(e) => e.stopPropagation()}
            style={{ flex: 1, minWidth: 0, fontSize: 13, padding: '2px 6px' }}
          />
        </span>
      );
    }

    const wordCount = typeof node.wordCount === 'number' ? node.wordCount : 0;
    const wordCountBadge = (
      <Tooltip title={`本章实际字数：${wordCount.toLocaleString()} 字`}>
        <span
          style={{
            fontSize: 11,
            color: wordCount > 0 ? theme.textTertiary : 'var(--ds-text-disabled)',
            marginLeft: 4,
            marginRight: 2,
            flexShrink: 0,
            userSelect: 'none',
          }}
        >
          {wordCount >= 10000
            ? `${(wordCount / 10000).toFixed(1)}万`
            : wordCount >= 1000
            ? `${(wordCount / 1000).toFixed(1)}k`
            : wordCount > 0
            ? `${wordCount}`
            : '0'}
        </span>
      </Tooltip>
    );

    const titleNode = (
      <span
        key={`title-${key}`}
        title={String(node.title)}
        style={{
          flex: 1,
          minWidth: 0,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
          color: theme.textPrimary,
          fontSize: 13,
        }}
      >
        {String(node.title)}
      </span>
    );
    return (
      <span
        key={`row-${key}`}
        className="vram-tree-title"
        data-chapter-id={key}
          data-context-title={String(node.title)}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 4,
          width: '100%',
          paddingRight: 4,
        }}
      >
        {titleNode}
        {wordCountBadge}
        <Tooltip title="在此后新建章节">
          <span
            role="button"
            tabIndex={-1}
            onClick={(e) => { e.stopPropagation(); onAddChapterAfter(key); }}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: isSelected ? theme.accent : theme.textTertiary,
              fontSize: 11,
              height: 18,
              minWidth: 18,
              flexShrink: 0,
              cursor: 'pointer',
              borderRadius: 3,
            }}
            className={`vram-tree-action-btn ${isSelected ? 'is-selected' : ''}`}
          >
            <PlusOutlined />
          </span>
        </Tooltip>
        <Tooltip title="修改章节名">
          <span
            role="button"
            tabIndex={-1}
            onClick={(e) => {
              e.stopPropagation();
              const initialTitle = String(node.rawTitle || node.title).replace(/^第\s*\d+\s*[章话卷]\s*/i, '');
              setEditValue(initialTitle);
              setEditingKey(key);
            }}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: isSelected ? theme.accent : theme.textTertiary,
              fontSize: 12,
              height: 18,
              minWidth: 18,
              flexShrink: 0,
              cursor: 'pointer',
              borderRadius: 3,
            }}
            className={`vram-tree-action-btn ${isSelected ? 'is-selected' : ''}`}
          >
            <EditOutlined />
          </span>
        </Tooltip>
        <Popconfirm
          title={`确认删除「${String(node.title)}」？`}
          description="删除后可立即在下方“撤销”恢复"
          okText="删除" cancelText="取消"
          okButtonProps={{ danger: true, size: 'small' }}
          cancelButtonProps={{ size: 'small' }}
          onConfirm={() => onDeleteChapter(key)}
        >
          <Tooltip title="删除章节">
            <span
              role="button"
              tabIndex={-1}
              onClick={(e) => e.stopPropagation()}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: isSelected ? theme.accent : theme.textTertiary,
                fontSize: 12,
                height: 18,
                minWidth: 18,
                flexShrink: 0,
                cursor: 'pointer',
                borderRadius: 3,
                marginLeft: 2,
              }}
              className={`vram-tree-action-btn ${isSelected ? 'is-selected' : ''}`}
            >
              <DeleteOutlined />
            </span>
          </Tooltip>
        </Popconfirm>
      </span>
    );
  }, [onDeleteChapter, onRenameChapter, onAddChapterAfter, selectedChapter, editingKey, editValue, commitRename,
      theme.textPrimary, theme.accent, theme.textTertiary]);
  useEffect(() => {
    return scrollToSelected();
  }, [selectedChapter, scrollToSelected]);

  /* ---- 监听容器高度变化，重新滚屏（拖拽分割线时） ---- */
  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container) return;

    let debounceTimer: ReturnType<typeof setTimeout> | null = null;

    const handleResize = () => {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(() => {
        const treeNodes = container.querySelectorAll('.ant-tree-treenode-selected');
        if (treeNodes && treeNodes.length > 0) {
          treeNodes[0].scrollIntoView({ behavior: 'auto', block: 'nearest' });
        }
      }, 100);
    };

    const resizeObserver = new ResizeObserver(handleResize);
    resizeObserver.observe(container);

    return () => {
      resizeObserver.disconnect();
      if (debounceTimer) clearTimeout(debounceTimer);
    };
  }, []);

  return (
    <div
      className="flex flex-col h-full min-h-0 overflow-hidden"
      style={{ flex: 1 }}
    >
      {/* 章节行悬停时展开编辑/删除/插入按钮（默认不占宽度，避免窄侧栏裁切章节名与字数）；选中行改用浅色高亮，保持文字与图标清晰可读 */}
      <style>{`
        .vram-tree-action-btn {
          opacity: 0;
          width: 0;
          min-width: 0 !important;
          overflow: hidden;
          margin-left: 0 !important;
          pointer-events: none;
          transition: opacity 0.12s ease;
        }
        .ant-tree-treenode:hover .vram-tree-action-btn,
        .ant-tree-node-content-wrapper:hover .vram-tree-action-btn,
        .vram-tree-title:hover .vram-tree-action-btn {
          opacity: 1;
          width: 18px;
          min-width: 18px !important;
          pointer-events: auto;
        }

        /* 目录整体左移：层级选择器权重覆盖 antd 默认样式，无需强制提权 */
        .vram-dir-tree.ant-tree .ant-tree-treenode { width: 100%; }
        .vram-dir-tree.ant-tree .ant-tree-treenode .ant-tree-indent { display: none; }
        .vram-dir-tree.ant-tree .ant-tree-treenode .ant-tree-switcher { display: none; }
        .vram-dir-tree.ant-tree .ant-tree-treenode .ant-tree-node-content-wrapper {
          display: flex;
          align-items: center;
          flex: 1 1 auto;
          min-width: 0;
          width: 100%;
          overflow: hidden;
          border-radius: 6px;
        }
        .vram-dir-tree.ant-tree .ant-tree-node-content-wrapper:hover {
          background: var(--ds-surface-hover) !important;
        }
        .vram-dir-tree.ant-tree .ant-tree-node-content-wrapper.ant-tree-node-selected {
          background: var(--ds-interactive-bg-soft) !important;
          color: var(--ds-text-primary) !important;
          font-weight: 600;
        }
        .vram-dir-tree.ant-tree .ant-tree-node-content-wrapper .vram-tree-title { flex: 1 1 auto; min-width: 0; }
        /* 长章名省略号：antd 的 .ant-tree-title 默认不参与 flex 收缩，标题 span 的 ellipsis 落不了地 */
        .vram-dir-tree.ant-tree .ant-tree-title { flex: 1 1 auto; min-width: 0; display: flex; }
      `}</style>

      {/* 目录章节关键字快速搜索过滤 */}
      {treeData.length > 5 && (
        <div className="flex-none px-3 pt-2 pb-2">
          <Input
            placeholder="搜索章节 (Esc清空)..."
            allowClear
            size="small"
            prefix={<SearchOutlined style={{ color: theme.textTertiary, fontSize: 12 }} />}
            value={filterKeyword}
            onChange={(e) => setFilterKeyword(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                setFilterKeyword('');
              }
            }}
            style={{
              fontSize: 12,
              borderRadius: 6,
              background: 'transparent',
              borderColor: theme.border,
            }}
          />
        </div>
      )}

      {/* 章节列表区域 */}
      <div
        ref={scrollContainerRef}
        className="flex-1 min-h-0 overflow-y-auto px-2 pb-4"
      >
        <Tree
          ref={treeRef}
          className="vram-dir-tree"
          treeData={filteredTreeData}
          selectedKeys={[selectedChapter]}
          draggable={!editingKey && !filterKeyword ? { icon: false, nodeDraggable: () => true } : false}
          onDrop={(info: any) => {
            const dragKey = String(info.dragNode.key);
            const dropKey = String(info.node.key);
            onReorderChapters?.(dragKey, dropKey, info.dropPosition);
          }}
          onSelect={(keys) => {
            // 点击已选节点时忽略 deselect，防止高亮丢失
            if (keys.length > 0) {
              onSelectChapter(keys);
            }
          }}
          blockNode
          style={{ background: 'transparent' }}
          virtual={true}
          height={containerHeight}
          itemHeight={34}
          titleRender={titleRender}
        />
      </div>

      {/* 目录底部新建章（此前目录区无新建入口，只能靠章末翻页区/行内 +） */}
      <div className="flex-none px-3 pb-3 pt-1">
        <Button
          block
          size="small"
          icon={<PlusOutlined />}
          onClick={onAddChapter}
          data-testid="sidebar-add-chapter"
          style={{ fontSize: 12 }}
        >
          新建章节
        </Button>
      </div>

      {/* 删除撤回条 */}
      {lastDeletedTitle && onRestoreDeleted && (
        <div className="flex-none px-3 pb-2" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{ color: theme.textSecondary, fontSize: 12, flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            已删除：{lastDeletedTitle}
          </span>
          <Button size="small" type="link" style={{ fontSize: 12, padding: 0 }} onClick={onRestoreDeleted}>
            撤销
          </Button>
        </div>
      )}

    </div>
  );
});

export default SidebarDirectory;
