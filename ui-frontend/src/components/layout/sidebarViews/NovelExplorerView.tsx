/* ========================================
 * NovelExplorerView — 侧栏「资源管理器」视图
 *
 * 章节树不是本视图的数据：树的状态与 handler 全部留在 ChapterEditor（那里有
 * tiptap 实例和 localChapterId 这个保存落点），本视图只提供宿主洞，由
 * ExplorerSlot 把树 portal 进来。理由见 ExplorerHost.tsx。
 *
 * 段折叠 = 宿主洞隐藏（keepMounted），不再退回原地渲染浮层（2026-09-30 修复
 * 目录盖正文）。作品列表与章节段之间有水平拖拽条：拖动调整两段高度分配，
 * 偏好存 useLayoutStore.explorerNovelsHeight（px，null = 默认弹性）。
 *
 * 第三段「下载书库」本轮不做，不是偷懒：它的数据源 getLibraryNovels() →
 * /downloader/library/novels 给的是平台书号（tasks.bookId），没有 reader 身份，
 * readerIdFor(bookId) 必然 404；要连通得连带改 Bookshelf 的 ?tab= 同步，另开一轮。
 * ======================================== */
import { useCallback, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import type { PointerEvent } from 'react';
import { deriveWorkspaceContext } from '@/workspace/context';
import { isSectionCollapsed, useLayoutStore } from '@/stores/useLayoutStore';
import { useNovelStore } from '@/stores/useNovelStore';
import { useObjectLabel } from '../WorkbenchToolbar';
import { ExplorerHostOutlet } from '../ExplorerHost';
import SideSection from './SideSection';
import NovelListView from './NovelListView';

/** 段的持久化键：改名会让用户已有的折叠状态失效 */
const CHAPTERS_SECTION = 'novel-chapters';

/** 作品列表段的高度 clamp：太矮看不见行，太高章节段失去意义 */
const NOVELS_MIN_H = 160;
const NOVELS_MAX_RESERVE = 150; // 章节段（段头+目录+新建按钮）的最低保留高度

export default function NovelExplorerView({ activeId, compact = false }: { activeId: string | null; compact?: boolean }) {
  const location = useLocation();
  const ctx = deriveWorkspaceContext(location.pathname);
  // 人话名（作品 · 书名）：内部 id 对用户没有信息量，不把 1785351239165 摆到脸上
  const objectLabel = useObjectLabel(ctx);
  const hasNovel = ctx.kind === 'novel' && activeId !== null;
  // 段头只要裸书名：前缀「作品」在上面那行已经说过一次，再拼成
  // 「章节部分: 作品 · 书名」就是废话叠字
  const novelName = useNovelStore((s) =>
    ctx.kind === 'novel' ? s.novels.find((n) => n.id === ctx.id)?.title ?? null : null,
  );
  const chaptersCollapsed = useLayoutStore((s) => isSectionCollapsed(s.collapsedSections, CHAPTERS_SECTION));
  const toggleSection = useLayoutStore((s) => s.toggleSection);
  const novelsHeight = useLayoutStore((s) => s.explorerNovelsHeight);
  const setNovelsHeight = useLayoutStore((s) => s.setExplorerNovelsHeight);

  /* ---- 两段高度拖拽：拖动期间直接写 DOM（绕过 React 渲染链——章节树虚拟列表
     随 store 重渲染是卡顿根源），松手才把最终高度提交 store 持久化 ---- */
  const rootRef = useRef<HTMLDivElement | null>(null);
  const novelsSectionRef = useRef<HTMLElement | null>(null);
  const dragRef = useRef<{ startY: number; startH: number; maxH: number } | null>(null);
  const [dragging, setDragging] = useState(false);

  const onResizerDown = useCallback(
    (e: PointerEvent<HTMLButtonElement>) => {
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* 合成事件无活跃指针：忽略，拖拽链路仍走 document 级监听 */
      }
      const rootH = rootRef.current?.getBoundingClientRect().height ?? 600;
      const cur = novelsSectionRef.current?.getBoundingClientRect().height ?? 220;
      dragRef.current = {
        startY: e.clientY,
        startH: cur,
        maxH: Math.max(NOVELS_MIN_H + 40, rootH - NOVELS_MAX_RESERVE),
      };
      setDragging(true);
      // 统一拖拽态：全站动画抑制（DOM 直写已零渲染，class 仅为一致性）
      document.documentElement.classList.add('ds-resizing');
      document.body.style.userSelect = 'none';
      document.body.style.cursor = 'row-resize';
    },
    [],
  );

  const onResizerMove = useCallback(
    (e: PointerEvent<HTMLButtonElement>) => {
      if (!dragging || !dragRef.current) return;
      const { startY, startH, maxH } = dragRef.current;
      const next = Math.min(maxH, Math.max(NOVELS_MIN_H, Math.round(startH + (e.clientY - startY))));
      if (novelsSectionRef.current) {
        novelsSectionRef.current.style.height = `${next}px`;
        novelsSectionRef.current.style.flex = '0 0 auto';
        novelsSectionRef.current.style.maxHeight = 'none';
      }
    },
    [dragging],
  );

  const onResizerEnd = useCallback(
    (e: PointerEvent<HTMLButtonElement>) => {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
      setDragging(false);
      document.documentElement.classList.remove('ds-resizing');
      document.body.style.userSelect = '';
      document.body.style.cursor = '';
      // 提交最终高度：store 与 DOM 此时一致，只触发一次渲染
      const finalH = novelsSectionRef.current
        ? Math.round(novelsSectionRef.current.getBoundingClientRect().height)
        : null;
      setNovelsHeight(finalH);
    },
    [setNovelsHeight],
  );

  return (
    <div className="ds-explorer" ref={rootRef}>
      {!compact && (
        <>
      <section
        ref={novelsSectionRef}
        className="ds-explorer-section ds-explorer-novels"
        style={novelsHeight != null ? { flex: '0 0 auto', height: novelsHeight, maxHeight: 'none' } : undefined}
      >
        {!compact && (
          <div className="ds-explorer-current" title={objectLabel ?? undefined}>
            {objectLabel ?? '未选择作品'}
          </div>
        )}
        {/* 列表即切换器：点行 = navigate('/chapters/<id>')，当前作品由 URL 派生，不另存 store */}
        <NovelListView activeId={activeId} compact={compact} />
      </section>

      {/* 两段之间的水平拖拽条：上下拖动调整作品列表 / 章节目录的高度分配 */}
      <button
        type="button"
        className={`ds-explorer-resizer${dragging ? ' ds-explorer-resizer-active' : ''}`}
        role="separator"
        aria-label="调整作品列表与章节目录的高度"
        aria-orientation="horizontal"
        title="上下拖动调整高度"
        onPointerDown={onResizerDown}
        onPointerMove={onResizerMove}
        onPointerUp={onResizerEnd}
        onPointerCancel={onResizerEnd}
      />

      {/* 段级动作留空是对的：新建/重命名/删除章节在树里已有，且它们的 handler
          绑在 ChapterEditor 上，这里再摆一颗按钮就是第二套入口。
          keepMounted：段折叠时宿主洞只隐藏不卸载——卸载会让章节树退回编辑器内
          原地渲染浮层盖住正文（2026-09-30 用户实测）。 */}
        </>
      )}

      <SideSection
        title="章节"
        objectName={novelName}
        collapsed={chaptersCollapsed}
        onToggle={() => toggleSection(CHAPTERS_SECTION)}
        keepMounted
      >
        {hasNovel ? (
          <ExplorerHostOutlet />
        ) : (
          <p className="ds-explorer-hint">打开一部作品后，这里会出现章节树</p>
        )}
      </SideSection>
    </div>
  );
}
