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
import { searchMatch } from '@/utils/pinyinSearch';
import React, { memo, useRef, useCallback, useEffect, useState, useMemo } from 'react';
import { Button, Tree, Popconfirm, Input } from 'antd';
import { PlusOutlined, DeleteOutlined, EditOutlined, SearchOutlined, RollbackOutlined } from '@ant-design/icons';
import { novelApi, type RecycleChapterItem } from '@/api/novel';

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
  /** 最近删除的章节标题（存在时展示撤回入口） */
  lastDeletedTitle?: string;
  onRestoreDeleted?: () => void;
  /** 当前作品 id：给了才展示「已删除章节」回收站区（B-01） */
  novelId?: string;
  /** 回收站恢复成功后回调（父级重载章节列表） */
  onChaptersRestored?: (restoredChapterId?: string) => void;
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
  lastDeletedTitle,
  onRestoreDeleted,
  novelId,
  onChaptersRestored,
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
      searchMatch([String(node.title || ''), String(node.rawTitle || '')], kw)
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
        <span
          title={`本章实际字数：${wordCount.toLocaleString()} 字`}
          style={{
            fontSize: 11,
            color: wordCount > 0 ? theme.textTertiary : 'var(--ds-text-disabled)',
            marginLeft: 4,
            marginRight: 2,
            flexShrink: 0,
            userSelect: 'none',
            whiteSpace: 'nowrap',
            fontVariantNumeric: 'tabular-nums',
          }}
        >
          {/* 字数精确到个位（用户 2026-12-21 要求，不用 2.3k 约数） */}
          {`${wordCount.toLocaleString()}字`}
        </span>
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
          position: 'relative',
        }}
      >
        {titleNode}
        {wordCountBadge}
          <span
            role="button"
            title="修改章节名"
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
              position: 'absolute', right: 24, top: '50%', transform: 'translateY(-50%)',
            }}
            className={`vram-tree-action-btn ${isSelected ? 'is-selected' : ''}`}
          >
            <EditOutlined />
          </span>
        <Popconfirm
          title={`确认删除「${String(node.title)}」？`}
          description="删除后可在下方「已删除章节」里恢复"
          okText="删除" cancelText="取消"
          okButtonProps={{ danger: true, size: 'small' }}
          cancelButtonProps={{ size: 'small' }}
          onConfirm={() => onDeleteChapter(key)}
        >
            <span
              role="button"
              title="删除章节"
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
                position: 'absolute', right: 2, top: '50%', transform: 'translateY(-50%)',
              }}
              className={`vram-tree-action-btn ${isSelected ? 'is-selected' : ''}`}
            >
              <DeleteOutlined />
            </span>
        </Popconfirm>
      </span>
    );
  }, [onDeleteChapter, onRenameChapter, selectedChapter, editingKey, editValue, commitRename,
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
        /* 悬停按钮覆盖式显示：只改透明度、不改宽度。
           旧版 width 0->18px，滚动时行从鼠标下经过逐行展开/收起，
           章名与字数被反复挤压重排，是目录滚动卡顿的主因之一。 */
        .vram-tree-action-btn {
          opacity: 0;
          width: 18px;
          min-width: 18px !important;
          margin-left: 0 !important;
          pointer-events: none;
          transition: opacity 0.12s ease;
          background: var(--ds-surface, #ffffff); box-shadow: 0 0 0 2px var(--ds-surface, #ffffff);
          z-index: 1;
        }
        .ant-tree-treenode:hover .vram-tree-action-btn,
        .ant-tree-node-content-wrapper:hover .vram-tree-action-btn,
        .vram-tree-title:hover .vram-tree-action-btn {
          opacity: 1;
          pointer-events: auto;
        }

        /* 目录整体左移：层级选择器权重覆盖 antd 默认样式，无需强制提权 */
        /* 行高固定 28px，与下方 Tree itemHeight=28 一致：
           旧版 itemHeight=34 而实际行高 28，虚拟列表按 34 算位置，
           滚动时落点/滚动条/滚到选中章全部错位、画面跳动。 */
        .vram-dir-tree.ant-tree .ant-tree-treenode { width: 100%; height: 28px; min-height: 28px; }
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

      {/* 目录章节关键字快速搜索过滤：统一显示，5章以内也显示，
          不让用户猜搜索框为什么不见了 */}
      {(
        <div className="flex-none px-3 pt-2 pb-2">
          <Input
            aria-label="搜索章节"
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

      {/* 章节列表区域：只让 Tree 虚拟列表自己滚（唯一滚动条）。
          外层再 overflow-y-auto 会与虚拟列表的滚动条并排出现双滚动条；
          pb 也会让 Tree 高度超出可视区。底部新建/回收站是 flex-none 固定区，
          列表滚到底能看到最后一章，不被裁。 */}
      {filterKeyword.trim() && filteredTreeData.length === 0 && (
        <div className="flex-none px-3 pb-2" style={{ fontSize: 12, color: theme.textTertiary }}>
          没有匹配「{filterKeyword.trim()}」的章节
        </div>
      )}
      <div
        ref={scrollContainerRef}
        className="flex-1 min-h-0 overflow-hidden px-2"
      >
        <Tree
          ref={treeRef}
          className="vram-dir-tree"
          treeData={filteredTreeData}
          selectedKeys={[selectedChapter]}
          draggable={!editingKey && !filterKeyword ? { icon: false, nodeDraggable: () => true } : false}
          // 章节是平级列表：只许拖到行间缝隙（前/后），不许「拖进某一章」
          // （dropPosition=0）。不禁的话拖到行身中部会被判成拖进，
          // 落点与指示线不一致、看起来错位一格。
          allowDrop={({ dropPosition }: any) => dropPosition !== 0}
          onDrop={(info: any) => {
            const dragKey = String(info.dragNode.key);
            const dropKey = String(info.node.key);
            // antd/rc-tree 的 info.dropPosition 是绝对值（目标序号 -1/0/+1），
            // 不是相对的 -1/0/1：直接传给编辑器按相对值算，落点必然错位。
            // 用 info.node.pos（形如 "0-4"）里的序号换算回相对值再传。
            const posIdx = Number(String(info.node.pos || '').split('-').pop());
            const relative = Number.isFinite(posIdx)
              ? info.dropPosition - posIdx
              : info.dropPosition;
            onReorderChapters?.(dragKey, dropKey, relative);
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
          itemHeight={28}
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

      {/* 已删除章节回收站（B-01：删章进 recycle_bin，此前无恢复入口） */}
      {novelId ? (
        <ChapterRecycleSection
          novelId={novelId}
          theme={theme}
          refreshKey={treeData.length}
          onRestored={onChaptersRestored}
        />
      ) : null}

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

/**
 * 已删除章节回收站区（B-01）。
 * 删章进后端 recycle_bin；此前前端零入口，删错章无处恢复。
 * 列表/恢复/彻底删除/清空接 novelApi 四端点；彻底删除与清空二次确认；
 * 任何失败在区内明示，不把读不到说成「回收站是空的」。
 */
function ChapterRecycleSection({
  novelId,
  theme,
  refreshKey,
  onRestored,
}: {
  novelId: string;
  theme: SidebarDirectoryProps['theme'];
  /** 章节数变化（删/增章）时重读计数 */
  refreshKey: number;
  onRestored?: (restoredChapterId?: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<RecycleChapterItem[] | null>(null);
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState('');

  const load = useCallback(async () => {
    try {
      const list = await novelApi.listRecycleChapters(novelId);
      setItems(list);
      setError('');
    } catch (e) {
      setError(e instanceof Error ? e.message : '已删除章节读取失败');
    }
  }, [novelId]);

  useEffect(() => { void load(); }, [load, refreshKey]);

  const act = useCallback(async (id: string, fn: () => Promise<void>, failText: string) => {
    setBusyId(id);
    setError('');
    try {
      await fn();
      await load();
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : failText);
    } finally {
      setBusyId('');
    }
  }, [load]);

  const count = items?.length ?? 0;
  return (
    <div className="flex-none px-3 pb-3" data-testid="chapter-recycle-section">
      <Button
        block
        size="small"
        icon={<DeleteOutlined />}
        onClick={() => setOpen((v) => !v)}
        data-testid="chapter-recycle-toggle"
        style={{ fontSize: 12 }}
      >
        已删除章节{items === null ? '' : `（${count}）`}
      </Button>
      {open && (
        <div style={{ marginTop: 6 }}>
          {error && (
            <div data-testid="chapter-recycle-error" style={{ color: 'var(--ds-danger-500, #cf1322)', fontSize: 12, marginBottom: 6 }}>
              {error}
            </div>
          )}
          {items === null && !error && (
            <div style={{ color: theme.textTertiary, fontSize: 12 }}>正在读取…</div>
          )}
          {items !== null && count === 0 && (
            <div style={{ color: theme.textTertiary, fontSize: 12 }}>没有已删除的章节</div>
          )}
          {(items ?? []).map((it) => (
            <div
              key={it.id}
              data-recycle-item={it.id}
              style={{
                display: 'flex', flexDirection: 'column', gap: 2, padding: '5px 0',
                borderBottom: `1px solid ${theme.border}`,
              }}
            >
              <div style={{ minWidth: 0 }}>
                <div style={{
                  fontSize: 12, color: theme.textPrimary, overflow: 'hidden',
                  textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                }}>
                  {it.title || '（无标题章节）'}
                </div>
                <div style={{ fontSize: 11, color: theme.textTertiary }}>
                  {it.deletedAt ? `删除于 ${it.deletedAt.replace('T', ' ').slice(0, 16)}` : ''}
                  {it.wordCount != null ? ` · ${it.wordCount} 字` : ''}
                </div>
              </div>
              <div style={{ display: 'flex', gap: 10 }}>
              <Button
                size="small" type="link" icon={<RollbackOutlined />}
                loading={busyId === it.id}
                style={{ fontSize: 12, padding: 0 }}
                onClick={() => void act(it.id, async () => {
                  await novelApi.restoreRecycleChapter(novelId, it.id);
                  onRestored?.(it.chapterId);
                }, '恢复失败，请重试')}
              >
                恢复
              </Button>
              <Popconfirm
                title={`彻底删除「${it.title || '无标题章节'}」？`}
                description="彻底删除后无法恢复"
                okText="彻底删除" cancelText="取消"
                okButtonProps={{ danger: true, size: 'small' }}
                cancelButtonProps={{ size: 'small' }}
                onConfirm={() => void act(
                  it.id,
                  () => novelApi.deleteRecycleChapter(novelId, it.id),
                  '彻底删除失败，请重试',
                )}
              >
                <Button size="small" type="link" danger style={{ fontSize: 12, padding: 0 }}>
                  彻底删除
                </Button>
              </Popconfirm>
              </div>
            </div>
          ))}
          {count > 0 && (
            <Popconfirm
              title={`清空已删除章节（${count} 章）？`}
              description="清空后全部无法恢复"
              okText="清空" cancelText="取消"
              okButtonProps={{ danger: true, size: 'small' }}
              cancelButtonProps={{ size: 'small' }}
              onConfirm={() => void act(
                '__empty__',
                async () => { await novelApi.emptyRecycleChapters(novelId); },
                '清空失败，请重试',
              )}
            >
              <Button size="small" type="link" danger block style={{ fontSize: 12 }}>
                清空已删除章节
              </Button>
            </Popconfirm>
          )}
        </div>
      )}
    </div>
  );
}

export default SidebarDirectory;
