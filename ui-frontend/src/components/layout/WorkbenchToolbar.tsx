/* ========================================
 * 工作区动作插槽 + 命令中心 + 面包屑
 *
 * VS Code 的规则不是"动作放哪个栏"，而是**动作贴着它作用的对象**。
 * 按本机实测的可访问性树对账（打开文件后抓的，不是记忆里的样子）：
 *   窗口级（主题 / 灵感箱 / 下载 / AI 助手）→ 壳标题栏右侧固有按钮
 *   工作区级（当前打开的是哪个对象）→ 标题栏中央的命令中心
 *   视图级（针对侧栏这个视图本身，如折叠、刷新）→ SideBar 标题右侧
 *   分组级（在其他位置打开 / ···）→ 编辑区**第一行**（标签行）右端
 *   集合/文档级（导入作品、批量管理、新建）→ 本文件的 ToolbarActions，
 *     宿主是编辑区**第二行**（面包屑行）右端，页面没注册动作时不占位
 *
 * 编辑区默认两行：标签行是"我在哪份文档"，面包屑行是"这份文档在哪、
 * 对它做什么"。P0-1 补完（2026-12-18）：无对象上下文的普通页面（书架/扫榜/
 * 封面/设置等）动作行并入标签行右侧，顶部只剩一行导航；作品页（工具导航+
 * 文档动作）、认领页头页（孵化工作区/内置浏览器地址栏）、移动端（无标签行）
 * 仍保留第二行——那几处的第二行装的是宽内容，硬并只会把入口挤没。
 *
 * 动作仍由页面自己渲染（portal 进宿主）：handler 与弹窗状态都归页面所有，
 * 把 handler 搬进壳等于把 47 个页面的状态全抽出来。
 * ======================================== */
import { startTransition, useEffect, useMemo, useRef, useState, useSyncExternalStore, type DragEvent as ReactDragEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useLocation, useNavigate } from 'react-router-dom';
import { useActivate, useUnactivate } from 'react-activation';
import { prefetchRoute } from '@/router/routePrefetch';
import { Icon } from '@/design-system/icons';
import {
  CLOSE_COMMAND_PALETTE_EVENT,
  CommandPaletteDropdown,
  OPEN_COMMAND_PALETTE_EVENT,
  useCommandSearchState,
} from './CommandPalette';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { Tooltip } from '@/design-system/overlays';
import { deriveWorkspaceContext, type WorkspaceContext } from '@/workspace/context';
import { activityItemForPath, LEGACY_SHARED_PAGE_TAB_KEYS, pageTabForPath, tabIconFor } from '@/workspace/activityRegistry';
import { reconcileTabPaths } from '@/router/routePaths';
import { lookupPageTitle } from '@/layouts/pageTitle';
import { useNovelStore } from '@/stores/useNovelStore';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { projectDisplayName } from '@/components/incubation/projectDelete';
import type { IncubationProject } from '@/types/incubation';
import { useEditorTabsStore, type EditorTab } from '@/stores/useEditorTabsStore';
import { TOOL_LABELS, type ToolKey } from '@/reader/toolLabels';
import { readerIdFor } from '@/reader/api/bridge';
import { NewTabButton } from '@/components/browser/NewTabButton';

/**
 * 壳宿主的发布/订阅槽：壳用 ref 把元素发出去，页面用 useSyncExternalStore 订阅。
 *
 * 为什么不是 React context（T-411 实测的根因）：页面自己可能在 <KeepAlive> 里
 * （Bookshelf.tsx:1504 / IncubationWorkspace.tsx:252），react-activation 把缓存子树
 * 渲染到 <AliveScope> 自己的 display:none 容器里（App.tsx:108），DOM 节点随后被搬回
 * 页面位置，但 **fiber 祖先链留在了 AliveScope 那一层** —— 壳的 Provider 不在链上，
 * useContext 只能拿到默认值 null，动作于是全员退回 .ds-toolbar-fallback。
 * 订阅是模块级的，与 fiber 拓扑无关，宿主真没有时才退回原地渲染。
 */
function createHostSlot() {
  let element: HTMLElement | null = null;
  const listeners = new Set<() => void>();
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  };
  const getSnapshot = () => element;
  const publish = (next: HTMLElement | null) => {
    if (element === next) return;
    element = next;
    for (const listener of listeners) listener();
  };
  return { publish, subscribe, getSnapshot };
}

const actionsHostSlot = createHostSlot();
const crumbHostSlot = createHostSlot();

/** 壳：<div className="ds-toolbar-host" ref={publishActionsHost} /> */
export const publishActionsHost = actionsHostSlot.publish;
/** 壳：<div style={{display:'contents'}} ref={publishPageCrumbHost} /> */
export const publishPageCrumbHost = crumbHostSlot.publish;

/**
 * 面包屑文字的认领状态：只有「当前这条地址」的页面能认领。
 * 不按布尔量记，是因为被 KeepAlive 缓存的页面卸载不了（freeze 只摘掉 DOM），
 * 布尔量会一直挂着，把别的页面的面包屑永久藏起来。
 */
let crumbClaimPath: string | null = null;
const crumbClaimListeners = new Set<() => void>();
const crumbClaimSnapshot = () => crumbClaimPath;
const subscribeCrumbClaim = (listener: () => void) => {
  crumbClaimListeners.add(listener);
  return () => {
    crumbClaimListeners.delete(listener);
  };
};
function setCrumbClaimPath(next: string | null) {
  if (crumbClaimPath === next) return;
  crumbClaimPath = next;
  for (const listener of crumbClaimListeners) listener();
}
/** 页面侧认领（PageCrumbBar 自己调） */
export function claimPageCrumb(pathname: string) {
  setCrumbClaimPath(pathname);
}
/** 页面侧释放：只清自己那条，别把后来者的认领一起抹掉 */
export function releasePageCrumb(pathname: string) {
  if (crumbClaimPath !== pathname) return;
  setCrumbClaimPath(null);
}
/** 壳用：这条地址的页面有没有认领面包屑文字那一段 */
export function usePageCrumbClaimed(pathname: string): boolean {
  return useSyncExternalStore(subscribeCrumbClaim, crumbClaimSnapshot, () => null) === pathname;
}

const KIND_LABEL: Record<string, string> = {
  novel: '作品',
  project: '孵化项目',
  session: '融合会话',
};

/**
 * 孵化项目的显示名走 `projectDisplayName` 这一把尺（书名优先）。
 * 各说各话是实测抓到的：同一个项目侧栏写《末日供应商：我卖方案给全小区》，
 * 标题栏/面包屑/命令中心/标签行写「新建孵化项目」——那是没改过的项目名，用户认不出是谁。
 */
function p2name(p: IncubationProject | undefined | null): string | null {
  return p ? projectDisplayName(p) : null;
}

/**
 * 当前对象的人话名字。内部 id（1785351239165）对用户没有信息量——VS Code 标题栏
 * 显示文件名而不是 inode。查不到名字时只说类别，不把一串数字摆到脸上。
 */
export function useObjectName(ctx: WorkspaceContext): string | null {
  const novelTitle = useNovelStore((s) =>
    ctx.kind === 'novel' ? s.novels.find((n) => n.id === ctx.id)?.title ?? null : null,
  );
  const projectName = useIncubationStore((s) =>
    ctx.kind === 'project'
      ? (p2name(s.projects.find((p) => p.project_id === ctx.id)) ?? null)
      : null,
  );
  if (ctx.kind === 'none' || !ctx.id) return null;
  if (ctx.kind === 'novel') return novelTitle;
  if (ctx.kind === 'project') return projectName;
  return null;
}

export function useObjectLabel(ctx: WorkspaceContext): string | null {
  const novelTitle = useNovelStore((s) =>
    ctx.kind === 'novel' ? s.novels.find((n) => n.id === ctx.id)?.title ?? null : null,
  );
  const projectName = useIncubationStore((s) =>
    ctx.kind === 'project'
      ? (p2name(s.projects.find((p) => p.project_id === ctx.id)) ?? null)
      : null,
  );
  if (ctx.kind === 'none' || !ctx.id) return null;
  const name = ctx.kind === 'novel' ? novelTitle : ctx.kind === 'project' ? projectName : null;
  return name ? `${KIND_LABEL[ctx.kind]} · ${name}` : KIND_LABEL[ctx.kind] ?? null;
}

/** 没打开对象时命令中心显示的是工作区，不是某个页面名（VS Code 同语义） */
const WORKSPACE_NAME = '梨白 · 笔最好使';

/**
 * 标题栏中央的命令中心**占位**。
 *
 * 实测：打开文件后这一格显示的是**当前文件的路径**，工作区名只在没开文件时出现。
 * 照这个语义接 useObjectLabel + 页面名，两者各占一个 span，读屏与截断都按段处理。
 *
 * 刻意不做成 input、不绑点击：命令面板后端还没有，做成能点但没反应的搜索框就是死 UI——
 * 用户点一次发现没反应，比这里少一个控件更糟。接 Ctrl+Shift+P 时再换成真组件。
 * role="status" 只负责把「现在打开的是哪个对象」播报出去，不宣称可操作。
 */
export function CommandCenter() {
  const location = useLocation();
  const ctx = deriveWorkspaceContext(location.pathname);
  const objectLabel = useObjectLabel(ctx);
  /* 未登记地址不许拿品牌名冒充页面名（2026-12-19 面包屑红圈同根）：
     查不到名字就只写对象名，品牌名只在没开对象时作工作区名出现。 */
  const pageTitle = lookupPageTitle(location.pathname);
  const full = objectLabel
    ? (pageTitle ? `${pageTitle} › ${objectLabel}` : objectLabel)
    : WORKSPACE_NAME;

  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLDivElement | null>(null);
  const dropdownRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const close = () => {
    setOpen(false);
    inputRef.current?.blur();
  };

  const state = useCommandSearchState(open, close);

  // 监听 Ctrl+Shift+P 或外部呼出事件，原地聚焦顶栏搜索框并展开下拉
  useEffect(() => {
    const onOpenRequest = () => {
      setOpen(true);
      setTimeout(() => inputRef.current?.focus(), 0);
    };
    const onCloseRequest = () => setOpen(false);
    window.addEventListener(OPEN_COMMAND_PALETTE_EVENT, onOpenRequest);
    window.addEventListener(CLOSE_COMMAND_PALETTE_EVENT, onCloseRequest);
    return () => {
      window.removeEventListener(OPEN_COMMAND_PALETTE_EVENT, onOpenRequest);
      window.removeEventListener(CLOSE_COMMAND_PALETTE_EVENT, onCloseRequest);
    };
  }, []);

  /* C-23：命令面板与 AI 悬浮面板互斥——打开其一收起另一个，
     不再两个浮层叠在一起互相遮住头部。 */
  const aiPanelOpen = useGlobalAIAssistantStore((s) => s.isOpen);
  const setAiPanelOpen = useGlobalAIAssistantStore((s) => s.setOpen);
  useEffect(() => {
    if (open && aiPanelOpen) setAiPanelOpen(false);
  }, [open, aiPanelOpen, setAiPanelOpen]);

  // 点击搜索框与下拉列表之外的区域自动收起（无全屏灰黑遮罩）
  useEffect(() => {
    if (!open) return undefined;
    const onOutsideMouseDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (anchorRef.current?.contains(target)) return;
      if (dropdownRef.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener('mousedown', onOutsideMouseDown);
    return () => document.removeEventListener('mousedown', onOutsideMouseDown);
  }, [open]);

  const handleOpenAndFocus = () => {
    if (!open) setOpen(true);
    setTimeout(() => inputRef.current?.focus(), 0);
  };

  return (
    <>
      <div
        ref={anchorRef}
        className={`ds-command-center${open ? ' ds-command-center-open' : ' ds-command-center-compact'}`}
        data-testid="topbar-command-search"
        data-open={open ? 'true' : 'false'}
        role={open ? 'combobox' : 'button'}
        aria-expanded={open}
        aria-label="跳转到页面"
        tabIndex={open ? -1 : 0}
        onClick={handleOpenAndFocus}
        onKeyDown={(e) => {
          if (!open && (e.key === 'Enter' || e.key === ' ')) {
            e.preventDefault();
            handleOpenAndFocus();
          }
        }}
        style={
          open
            ? {
                borderColor: 'var(--ds-accent)',
                background: 'var(--ds-surface-elevated)',
                cursor: 'text',
              }
            : undefined
        }
        title={`${full} — 点击搜索作品、章节、设定、功能或输入 > 指令 (Ctrl+Shift+P)`}
      >
        <div className="ds-cc-content" style={{ flex: 1 }}>
          <Icon name="search" size={13} tone={open ? 'accent' : 'secondary'} />
          {open ? (
            <input
              ref={inputRef}
              type="text"
              value={state.query}
              onChange={(e) => state.setQuery(e.target.value)}
              onKeyDown={state.onKeyDown}
              placeholder="全站搜索：作品/章节/设定（支持拼音），> 指令"
              aria-label="搜索页面或功能"
              style={{
                flex: 1,
                minWidth: 0,
                border: 'none',
                outline: 'none',
                background: 'transparent',
                color: 'var(--ds-text-primary)',
                fontSize: 12.5,
                lineHeight: '20px',
                padding: 0,
              }}
            />
          ) : null}
          {/* C-28：收起态带「搜索」二字——只有图标+快捷键新用户不知道能搜什么；
              页面名/对象名不在入口里重复，完整上下文保留在 title 悬浮提示里。 */}
          {!open && <span className="ds-cc-label">搜索</span>}
        </div>
        {open ? (
          state.query ? (
            <button
              type="button"
              aria-label="清空搜索"
              onMouseDown={(e) => {
                e.preventDefault();
                state.setQuery('');
                inputRef.current?.focus();
              }}
              style={{
                border: 'none',
                background: 'transparent',
                color: 'var(--ds-text-tertiary)',
                cursor: 'pointer',
                padding: '0 2px',
                fontSize: 12,
                lineHeight: 1,
                flexShrink: 0,
              }}
            >
              ×
            </button>
          ) : (
            <kbd className="ds-cc-shortcut">Esc</kbd>
          )
        ) : (
          <kbd className="ds-cc-shortcut">Ctrl+Shift+P</kbd>
        )}
      </div>

      <CommandPaletteDropdown
        open={open}
        anchorRef={anchorRef}
        dropdownRef={dropdownRef}
        state={state}
        onFocusInput={() => inputRef.current?.focus()}
      />
    </>
  );
}

/**
 * 面包屑到底该写几层（纯函数，便于钉住）。
 *
 * 打开某个对象时**只留一层**：对象名本身已经带着类别（「孵化项目 · 书名」），
 * 前面再挂「孵化工作区 › 孵化项目」就是同一个词在屏幕上说两遍——
 * 实测截图「孵化工作区 > 孵化项目 · 新建孵化项目 4」里有三处重复信息，
 * 用户既不知道自己在哪一层，还被那个序号问"我什么时候建了 4 个"。
 * 对象名里的系统序号由 projectDisplayName 统一剥掉，这里不再重复处理。
 */
export function breadcrumbLayers(input: {
  viewTitle: string | null;
  /** 未登记地址为 null：那一层直接不画，永不拿品牌名顶替页面名 */
  pageTitle: string | null;
  objectLabel: string | null;
}): string[] {
  const { viewTitle, pageTitle, objectLabel } = input;
  if (objectLabel) return [objectLabel];
  if (!pageTitle) return viewTitle ? [viewTitle] : [];
  if (viewTitle && viewTitle !== pageTitle) return [viewTitle, pageTitle];
  return [pageTitle];
}

/** 编辑区第二行左侧：视图 › 页面 · 当前对象（打开对象时收敛成一层） */
export function PageBreadcrumb({ onlyMulti = false }: { onlyMulti?: boolean } = {}) {
  const location = useLocation();
  const ctx = deriveWorkspaceContext(location.pathname);
  // 视图段只在地址真属于某个活动项时才画。无主地址（/404、/500、拼错的 URL）
  // 以前会回落成「作品」，于是壳替一个没人认领的页面编了一个归属；
  // 这里也不能拿 sideBarTitle 的「工作区」兜底，那会把它当成视图名画进面包屑。
  const activityItem = activityItemForPath(location.pathname);
  const viewTitle = activityItem?.title ?? null;
  /* 只用 lookup：未登记地址不画页名层，永不回落品牌名（2026-12-19 红圈：
     /ranking/insight 未登记时顶栏写「AI 扫榜/排行榜 › 梨白 · 笔最好使」） */
  const pageTitle = lookupPageTitle(location.pathname);
  const objectLabel = useObjectLabel(ctx);
  const layers = breadcrumbLayers({ viewTitle, pageTitle, objectLabel });
  // P0-1：壳里只在多级页面以小字并入标签行右侧；单级（含打开对象时的一层）
  // 标题已在标签上，不再重复显示。直接单独渲染时保持原行为。
  // 活动组首页（如 /、/market、/settings）也是单级：组名+页名只是同一页的两种叫法。
  // 组名已包含页名（如「AI 扫榜/排行榜」›「排行榜」）同样是同名重复，不显示。
  const sameName = Boolean(
    viewTitle && pageTitle && (viewTitle.includes(pageTitle) || pageTitle.includes(viewTitle)),
  );
  /* C-07：当前页已有同名标签时，面包屑再写一遍就是同页标题第三遍，直接不画。
     标签写「页名 · 对象」（阅读 · 书名）也算已写页名，同样不重复。 */
  const tabTitles = useEditorTabsStore((s) => s.tabs);
  const tabSameName = Boolean(pageTitle) && tabTitles.some(
    (t) => t.path.split('?')[0] === location.pathname
      && (t.title === pageTitle || t.title.startsWith(`${pageTitle} ·`)),
  );
  if (layers.length === 0) return null;
  if (onlyMulti && (layers.length <= 1 || sameName || tabSameName || location.pathname === activityItem?.defaultPath)) return null;

  return (
    <span className="ds-breadcrumb" data-crumbs={layers.join('>')}>
      {objectLabel ? (
        <span className="ds-breadcrumb-obj">{objectLabel}</span>
      ) : (
        <>
          {layers.length > 1 && (
            <>
              <span className="ds-breadcrumb-item">{layers[0]}</span>
              <Icon name="chevron-right" size={12} />
            </>
          )}
          <span className="ds-breadcrumb-current">{layers[layers.length - 1]}</span>
        </>
      )}
    </span>
  );
}

/**
 * 创作工具导航 —— 面包屑行左组，紧跟面包屑（原活动栏「创作工具」图标已撤）。
 *
 * 触发条件：**只有作品上下文**（/chapters/:id、/books/:id、工具页）。
 * 孵化项目页不渲染（2026-09-30 用户改口径）：那一行现在放的是孵化工作区自己的页头
 * （返回书架 / 书名 / 阶段动作），再排 8 个工具按钮既挤不掉也讲不通——
 * 创作工具按正式作品生成，项目没落定成书前只能整排禁用，禁用的一排按钮不是导航。
 * - 作品页：按钮指向当前作品；
 * - 书架 / 孵化项目 / 融合会话：不渲染。
 * 样式跟随本行面包屑的次级文字风格（ds-tool-nav-*，见 components.css）；
 * 名字复用 toolLabels 唯一来源（叶子模块，不把 ToolsLayout 的页面组件拖进主包）。
 *
 * 2026-12-19 收敛：顶栏只留「阅读分析」；
 * 「大纲设定总览」与编辑器左栏作品资料树 / 右栏大纲管理同源重复，顶栏入口删
 * （独立页路由 /tools/outline 保留，旧链接与分析页跳转仍可达，页内标题一层）。
 * 2026-12-20 菜单合并线A：章节编辑器页（/chapters/:id）写作时不常驻阅读分析，
 * 入口留在作品页（/books/:id）与工具页本身，路由不变、不藏死功能。
 */
const TOOL_KEYS: ToolKey[] = ['analysis'];

export function ToolNavLinks() {
  const location = useLocation();
  const navigate = useNavigate();
  const ctx = deriveWorkspaceContext(location.pathname);

  const readerId = useMemo(
    () => (ctx.kind === 'novel' && ctx.id ? readerIdFor(ctx.id) : null),
    [ctx.kind, ctx.id],
  );

  if (ctx.kind !== 'novel') return null;
  // 章节编辑器页不常驻（工具子页 /chapters/:id/tools/* 照常显示当前项）
  if (/^\/chapters\/[^/]+$/.test(location.pathname)) return null;
  const activeTool = /\/tools\/([^/]+)/.exec(location.pathname)?.[1] ?? null;

  const buttons = TOOL_KEYS.map((key) => {
    const item = (
      <button
        key={key}
        type="button"
        className={`ds-tool-nav-item${activeTool === key ? ' ds-tool-nav-item-active' : ''}`}
        aria-current={activeTool === key && readerId ? 'page' : undefined}
        disabled={!readerId}
        onClick={() => readerId && navigate(`/chapters/${readerId}/tools/${key}`)}
      >
        {TOOL_LABELS[key]}
      </button>
    );
    return readerId ? (
      item
    ) : (
      // 浏览器不给 disabled 控件发 mouseenter，tooltip 必须挂在外层 span 上
      // （与 ActivityBar 受限项同一套处理），否则「先落定成书」的解释弹不出来。
      <Tooltip key={key} title="创作工具按正式作品生成，先「落定成书」再使用" placement="bottom">
        <span className="ds-tool-nav-tipwrap">{item}</span>
      </Tooltip>
    );
  });

  return (
    <nav className="ds-tool-nav" aria-label="创作工具">
      {buttons}
    </nav>
  );
}

/**
 * 编辑区第一行（标签行）——多标签（VS Code tabs 语义）。
 *
 * 打开对象页（作品 / 孵化项目 / 融合会话）时自动追加标签；同一对象只开一个，
 * 在其子页间跳转只更新记录的路径（切回直达最后位置）。点击切换、× 或中键关闭；
 * 关闭当前标签时跳到邻居（右邻优先，否则左邻，空则回书架）。
 * 功能页（素材与灵感 / AI 扫榜/排行榜 / AI 能力 / 模型与设置）同理各占一个标签，
 * 同组子页（如 /settings 与 /ai/models）共享一个标签只更新路径。
 * 标签持久化 localStorage；对象被删后由对账 effect 自动收走幽灵标签并把焦点交给
 * 邻居（全关完回书架），名称快照只是收走前那一瞬的兜底显示。
 *
 * 无标签且当前没开对象时整行不存在——页面名已在下面那条面包屑里说过一次，
 * 再当标签显示就是同一个词在屏幕上出现两遍。
 */
/**
 * 「标签条放不下」的判定。留 1px 容差：Windows 缩放不是 100% 时
 * scrollWidth 常比 clientWidth 多出零点几像素，不留容差会常年显示那个按钮。
 * clientWidth 为 0 = 还没布局（隐藏/未挂载），此时**不许**判溢出，否则
 * 折叠面板里一渲染就冒出个用不了的按钮。
 *
 * 这里只判"要不要给 ▼ 出口"。宽度分配完全交给 CSS（等分 + 上下限），
 * 不再有"挤不过就把标题藏掉"的第二种模式——上一版那个判定量的是条自己的
 * clientWidth，而条没有 flex-grow，那个值就是内容宽，于是自锁成整行没字。
 */
export function tabRowOverflows(scrollWidth: number, clientWidth: number): boolean {
  return clientWidth > 0 && scrollWidth - clientWidth > 1;
}

/**
 * 把标签滚进视野需要平移多少（0 = 已经在里面，不许动）。
 * gap 只加在**落点**上（滚完留 4px 边，别把标签贴死在条口），不参与"要不要滚"的判定——
 * 否则第一个标签 left=0 会被判成越界，每次切标签都把手弄痒。
 *
 * 抽成纯函数的理由和上面一样：jsdom 里 getBoundingClientRect 全是 0，
 * 组件内联的话这条永远测不到，也就永远守不住。
 */
export function tabScrollDelta(
  strip: { left: number; right: number },
  tab: { left: number; right: number },
  gap = 4,
): number {
  if (tab.left < strip.left) return tab.left - strip.left - gap;
  if (tab.right > strip.right) return tab.right - strip.right + gap;
  return 0;
}

/**
 * 标签拖拽的落点模型（2026-12-19 用户：「拖动标签页时其他标签页没有视觉反馈」）。
 *
 * 落点用 gap 表达：gap ∈ [0, tabs.length]，表示插到 tabs[gap] 之前
 * （gap === tabs.length 是末尾、+ 号之前）。鼠标在目标标签左半区 → 插它前面，
 * 右半区 → 插它后面。拖动中只画反馈（源标签半透明、插入竖线、相邻标签
 * transform 让位），不重排 DOM、不改 store；松手（drop）才提交顺序并持久化，
 * Esc / 拖出标签条 / dragEnd 一律恢复原位。
 */
export function tabDropGap(rect: { left: number; width: number }, clientX: number, index: number): number {
  return clientX < rect.left + rect.width / 2 ? index : index + 1;
}

/**
 * 按布局坐标（offsetLeft/offsetWidth）算 gap。严禁用 getBoundingClientRect：
 * 让位 transform 会污染 rect，鼠标不动 gap 也会来回跳、标签重叠错位
 * （2026-12-22 用户截图）。offset 不受 transform 影响，落点稳定。
 * contentX = clientX - 容器 rect.left + 容器 scrollLeft。
 */
export function tabGapFromOffsets(
  nodes: Array<{ offsetLeft: number; offsetWidth: number }>,
  contentX: number,
): number {
  for (let i = 0; i < nodes.length; i += 1) {
    const n = nodes[i];
    if (contentX < n.offsetLeft + n.offsetWidth / 2) return i;
    if (contentX <= n.offsetLeft + n.offsetWidth) return i + 1;
  }
  return nodes.length;
}

/** 拖到标签条左右边缘时的自动横滚量（px/次 dragover），中间区 0 */
export function tabDragEdgeScroll(containerLeft: number, containerRight: number, clientX: number): number {
  const EDGE = 48;
  if (clientX < containerLeft + EDGE) return -Math.max(4, Math.round((containerLeft + EDGE - clientX) / 3));
  if (clientX > containerRight - EDGE) return Math.max(4, Math.round((clientX - (containerRight - EDGE)) / 3));
  return 0;
}

/** gap → 松手后源标签的最终下标（gap 在源之后时，源抽走会让后面的下标整体减一） */
export function tabDropFinalIndex(fromIndex: number, gap: number): number {
  return gap > fromIndex ? gap - 1 : gap;
}

/**
 * 拖动中每个非源标签的让位位移（px）：源与 gap 之间的标签朝源的方向挪一个
 * 源标签宽（含 6px 间距），在插入处腾出空位；其余不动。源本身不位移，
 * 只半透明——DOM 顺序全程不变，所以不会抖、不会触发重排。
 */
export function tabDragShift(index: number, fromIndex: number, gap: number | null, sourceWidth: number): number {
  if (gap === null || gap === fromIndex || gap === fromIndex + 1 || index === fromIndex) return 0;
  const step = sourceWidth + 6;
  if (gap > fromIndex + 1 && index > fromIndex && index < gap) return -step;
  if (gap < fromIndex && index >= gap && index < fromIndex) return step;
  return 0;
}

interface TabDragState {
  key: string;
  fromIndex: number;
  /** 源标签宽（dragStart 时量），让位位移的步长 */
  sourceWidth: number;
  /** 当前插入位；null = 还没进入可判定的区域（刚起拖 / 已拖出） */
  gap: number | null;
  /** gap 是否可放：主页区与固定区内不可放 */
  valid: boolean;
  /** 插入竖线在标签条内容坐标系里的 left（px） */
  lineLeft: number | null;
}

export function EditorTabRow({ rightExtra }: { rightExtra?: ReactNode } = {}) {
  const location = useLocation();
  const navigate = useNavigate();
  const ctx = deriveWorkspaceContext(location.pathname);
  const tabs = useEditorTabsStore((s) => s.tabs);
  const openTab = useEditorTabsStore((s) => s.openTab);
  const closeTab = useEditorTabsStore((s) => s.closeTab);
  const closeTabs = useEditorTabsStore((s) => s.closeTabs);
  const closeOthers = useEditorTabsStore((s) => s.closeOthers);
  const closeToRight = useEditorTabsStore((s) => s.closeToRight);
  const moveTab = useEditorTabsStore((s) => s.moveTab);
  const togglePin = useEditorTabsStore((s) => s.togglePin);
  const toggleMute = useEditorTabsStore((s) => s.toggleMute);
  const currentName = useObjectName(ctx);
  const crumbClaimed = usePageCrumbClaimed(location.pathname);
  const tabRowRight = (
    <div className="ds-editor-tabrow-right">
      {crumbClaimed ? null : <PageBreadcrumb onlyMulti />}
      {/* P0-1 补完：普通页面动作簇（宿主/技能入口；扫榜搜索与技能已移页内）由壳并入本行，
          顺序在命令入口之前；认领页/作品页/移动端 rightExtra 为空，第二行照旧。 */}
      {rightExtra}
      <CommandCenter />
    </div>
  );

  // 当前 URL 有对象 → 自动开/聚焦标签（effect：opening 由渲染期副作用退化为提交期）
  // 返回目标也一并记到标签上：location.state 只活一次导航，切标签回来就没了，
  // 不记的话「返回 AI 解读」会退回默认的「返回书架」（2026-12-08 用户实测）。
  const prevPathRef = useRef(location.pathname);
  useEffect(() => {
    if (ctx.kind === 'none' || !ctx.id || !currentName) return;
    const samePath = prevPathRef.current === location.pathname;
    prevPathRef.current = location.pathname;
    const navState = (location.state || {}) as { returnTo?: string; returnLabel?: string };
    openTab({
      key: `${ctx.kind}:${ctx.id}`,
      kind: ctx.kind,
      id: ctx.id,
      path: location.pathname,
      title: currentName,
      // 同页重渲染（改名等）不重写来源；真正跳进来时带 state 就记下，
      // 不带 state 说明是从别的页面新进入，清掉过期来源。
      ...(samePath
        ? {}
        : { returnTo: navState.returnTo || '', returnLabel: navState.returnLabel || '' }),
    });
  }, [ctx.kind, ctx.id, currentName, location.pathname, location.state, openTab]);

  // 功能页（素材与灵感 / AI 扫榜/排行榜 / AI 能力 / 模型与设置）不是对象，但同样
  // 要有自己的标签：点活动栏打开 = 单独开一个标签页，原来开着的对象标签保留，
  // 点回去就是原来的位置（2026-09-30 用户拍板，VS Code 设置页同语义）。
  const pageTab = ctx.kind === 'none' ? pageTabForPath(location.pathname) : null;
  /* C-02/C-07：功能页标签写当前页自己的名字（灵感暂存箱/梗库/模型配置），
     不再写组名（素材与灵感/模型与设置）——标签、左栏子项、页内标题同名。 */
  const pageTabTitle = pageTab
    ? (lookupPageTitle(location.pathname) ?? pageTab.title)
    : null;
  useEffect(() => {
    if (!pageTab || !pageTabTitle) return;
    openTab({
      key: pageTab.key,
      kind: 'page',
      id: pageTab.id,
      path: location.pathname,
      title: pageTabTitle,
    });
  }, [pageTab?.key, pageTabTitle, location.pathname, openTab]);

  /** 标签实时名：数据层还在 → 用实时名（重命名后跟着变）；已删除 → 名称快照兜底。
   *  selector 只返回 store 里的稳定数组引用（快照缓存要求），Map 在 useMemo 里建。 */
  const novels = useNovelStore((s) => s.novels);
  const projects = useIncubationStore((s) => s.projects);
  const novelNames = useMemo(() => {
    const m = new Map<string, string>();
    for (const n of novels) m.set(String(n.id), n.title);
    return m;
  }, [novels]);
  const projectNames = useMemo(() => {
    const m = new Map<string, string>();
    for (const p of projects) m.set(p.project_id, projectDisplayName(p));
    return m;
  }, [projects]);
  const tabTitle = (t: EditorTab) =>
    (t.kind === 'novel'
      ? novelNames.get(t.id)
      : t.kind === 'project'
        ? projectNames.get(t.id)
        : undefined) ?? t.title;

  /**
   * 数据层有没有报过"我加载完了"。没加载完就断言"这个对象不存在"是误判——
   * 刷新后头几秒 novels/projects 都还是空数组，那一刻所有标签都会被扣上"已删除"。
   */
  const novelsLoaded = useNovelStore((s) => s.isInitialized);
  const projectsLoaded = useIncubationStore((s) => s.isLoaded);
  /**
   * 幽灵标签：对象已经不在数据层里了，标签只是 localStorage 的名称快照。
   * 对账 effect（下方）会把它自动收走；「（已删除）」标注是收走前那一瞬的
   * 显示兜底，防止用户瞥见一个既不属于库、也不说明去留的裸标题。
   */
  const tabGone = (t: EditorTab) =>
    (t.kind === 'novel' && novelsLoaded && !novelNames.has(t.id))
    || (t.kind === 'project' && projectsLoaded && !projectNames.has(t.id));
  const tabLabel = (t: EditorTab) => `${tabTitle(t)}${tabGone(t) ? '（已删除）' : ''}`;

  /**
   * 激活键：对象页按对象；功能页按所属组（同组子页间跳转不换标签，只更新路径）；
   * 其余按**路径反查标签**。
   *
   * 最后这条兜底是 2026-10-04 用户实测「关闭标签页后仍停留在这个页面」的根因：
   * 内置浏览器 `/browser/:tabId` 既不是对象（CONTEXT_PATTERNS 没有它 → kind 'none'），
   * 也不在 PAGE_TAB_ITEM_IDS 里（pageTabForPath 返回 null），于是 activeKey 恒为 null，
   * `handleClose` 里 `t.key === activeKey` 永假 → 只删标签不换路由，
   * 主区留下一个标签行已经不承认的孤儿页面。顺带它还一直拿不到激活态高亮、
   * 右键「关闭右侧标签页」也算不出自己排第几。
   *
   * 只在 kind==='none' 且不是功能页时才兜底：对象页永远由上面那支负责，
   * 避免某天一个对象标签存着过期 path 就把别的地址认成自己。
   */
  const fullPath = `${location.pathname}${location.search || ''}`;
  /* C-2/C-4：主页固定标签只在书架主页高亮；孵化列表（/?tab=incubation）
     由左栏「孵化项目」指示，不再主页/左栏双高亮。 */
  const homeActive = location.pathname === '/' && new URLSearchParams(location.search).get('tab') !== 'incubation';
  const activeKey =
    ctx.kind === 'none'
      ? (pageTab
          ? pageTab.key
          : (tabs.find((t) => t.path === fullPath || t.path.split('?')[0] === location.pathname)?.key ?? null))
      : !ctx.id
        ? null
        : `${ctx.kind}:${ctx.id}`;

  /**
   * 对账收走幽灵标签（2026-10-22 用户要求）：打开的项目/作品被删后，它的标签自动关闭，
   * 焦点自动切到邻居标签（右邻优先，Chrome/VS Code 同语义），全关完回书架主页——
   * 不再让用户停在「孵化项目不存在」的死页上自己找退路。
   *
   * 锚点优先取用户正看着的那条幽灵标签（activeKey 命中时）：它决定关完跳哪；
   * 看的是活对象时锚在幽灵上但不导航——后台标签被收走不该把当前页带跑。
   * 守卫沿用 tabGone 的按 kind 加载位：novels/projects 谁加载完谁说了算，
   * 刷新头几秒数组还是空的时候一条都不许杀。
   */
  useEffect(() => {
    const ghosts = tabs.filter(
      (t) =>
        (t.kind === 'novel' && novelsLoaded && !novelNames.has(t.id)) ||
        (t.kind === 'project' && projectsLoaded && !projectNames.has(t.id)),
    );
    if (!ghosts.length) return;
    const anchor = ghosts.find((t) => t.key === activeKey) ?? ghosts[0];
    const neighbor = closeTabs(ghosts.map((t) => t.key), anchor.key);
    if (anchor.key === activeKey) navigate(neighbor ? neighbor.path : '/');
  }, [tabs, novelsLoaded, projectsLoaded, novelNames, projectNames, activeKey, closeTabs, navigate]);

  /**
   * 标签路径校验（恢复时做一次）：localStorage 里的旧路径可能已经被路由表搬家
   * （例：模型配置从 /ai-tools/model-config 改到 /ai/models）。逐条对账——
   * 能映射就改写成现地址，映射不到就把这条标签丢掉，
   * 绝不把用户带回一张「页面不存在」上。
   */
  const pathsChecked = useRef(false);
  useEffect(() => {
    if (pathsChecked.current) return;
    pathsChecked.current = true;
    /* C-4：旧口径同组共享功能页标签（page:market 等）清掉，
       功能页已改按页开标签（page:/market），两套并存会重复。 */
    const legacy = tabs.filter((tab) => LEGACY_SHARED_PAGE_TAB_KEYS.includes(tab.key));
    if (legacy.length) closeTabs(legacy.map((tab) => tab.key));
    const { keep, drop } = reconcileTabPaths(tabs.filter((tab) => !LEGACY_SHARED_PAGE_TAB_KEYS.includes(tab.key)));
    if (drop.length) {
      for (const key of drop) {
        console.warn('[EditorTabs] 丢弃指向已失效地址的标签，避免恢复后落进 404', key);
      }
      closeTabs(drop);
    }
    const before = new Map(tabs.map((t) => [t.key, t.path]));
    for (const tab of keep) {
      if (before.get(tab.key) !== tab.path) openTab(tab);
    }
  }, [tabs, closeTabs, openTab]);

  const handleClose = (t: EditorTab) => {
    const neighbor = closeTab(t.key);
    if (t.key === activeKey) navigate(neighbor ? neighbor.path : '/');
  };

  /**
   * 标签右键菜单（Chrome/Edge 同语义：关闭 / 关闭其他 / 关闭右侧 / 全部关闭）。
   * 存的是"哪个标签 + 屏幕坐标"而不是 DOM 位置：菜单挂在行外，
   * 挂进条里会被 overflow-x:auto 裁掉。
   */
  const [tabMenu, setTabMenu] = useState<{ key: string; x: number; y: number } | null>(null);
  /**
   * 拖拽重排状态（2026-12-19 改）：必须进 state 触发渲染——旧版只存 ref，
   * 拖动中其他标签零反馈，用户不知道会落在哪。ref 镜像给 drop/dragEnd
   * 这类可能拿到旧闭包的 handler 用；cancelled 记 Esc 取消（原生拖拽
   * Esc 会直接 dragEnd，这里再兜一层，drop 时绝不提交）。
   */
  const [tabDrag, setTabDrag] = useState<TabDragState | null>(null);
  const tabDragRef = useRef<TabDragState | null>(null);
  const dragCancelledRef = useRef(false);
  const updateTabDrag = (next: TabDragState | null) => {
    tabDragRef.current = next;
    setTabDrag(next);
  };
  const pinnedCount = tabs.filter((t) => t.pinned).length;

  /* 拖动中按 Esc 取消：清掉插入线与让位，顺序不动 */
  useEffect(() => {
    if (!tabDrag) return undefined;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      dragCancelledRef.current = true;
      const cur = tabDragRef.current;
      if (cur) updateTabDrag({ ...cur, gap: null, valid: false, lineLeft: null });
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [tabDrag !== null]); // eslint-disable-line react-hooks/exhaustive-deps

  /**
   * 标签条容器级 dragover：按鼠标 x 算 gap（左/右半区）、可放性与竖线位置。
   * 挂容器而不是单个标签，标签间 6px 间隙、末尾与 + 号前、主页/固定区
   * 才都有判定；可放才 preventDefault（浏览器据此显示 move 光标并允许 drop），
   * 不可放设 dropEffect='none' 显示禁止光标，竖线转红。
   */
  const handleTabsDragOver = (e: ReactDragEvent<HTMLDivElement>) => {
    const drag = tabDragRef.current;
    if (!drag || dragCancelledRef.current) return;
    const container = e.currentTarget;
    const cRect = container.getBoundingClientRect();
    /* 拖到边缘自动横滚：溢出时不松手也能把标签拖到看不见的那头 */
    const edgeDx = cRect.width > 0 && container.scrollWidth > container.clientWidth
      ? tabDragEdgeScroll(cRect.left, cRect.right, e.clientX) : 0;
    if (edgeDx !== 0) container.scrollLeft += edgeDx;
    const homeNode = container.querySelector<HTMLElement>('.ds-editor-tab-home');
    const nodes = Array.from(
      container.querySelectorAll<HTMLElement>('.ds-editor-tab[data-tab-key]:not(.ds-editor-tab-home)'),
    );
    let gap: number;
    let valid: boolean;
    const homeRect = homeNode?.getBoundingClientRect();
    const sourcePinned = Boolean(tabs[drag.fromIndex]?.pinned);
    if (homeRect && e.clientX >= homeRect.left && e.clientX <= homeRect.right) {
      gap = 0;
      valid = false;
    } else {
      /* 布局坐标算 gap，transform 让位不污染测量 */
      const contentX = e.clientX - cRect.left + container.scrollLeft;
      gap = tabGapFromOffsets(nodes, contentX);
      /* 固定源只能在固定区内重排，未固定源不能进固定区 */
      valid = sourcePinned ? gap <= pinnedCount : gap >= pinnedCount;
    }
    let lineLeft: number | null = null;
    if (nodes.length > 0) {
      lineLeft = gap < nodes.length
        ? nodes[gap].offsetLeft - 3
        : nodes[nodes.length - 1].offsetLeft + nodes[nodes.length - 1].offsetWidth + 3;
    }
    if (valid) {
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';
    } else {
      e.dataTransfer.dropEffect = 'none';
    }
    if (drag.gap !== gap || drag.valid !== valid || drag.lineLeft !== lineLeft) {
      updateTabDrag({ ...drag, gap, valid, lineLeft });
    }
  };

  const handleTabsDragLeave = (e: ReactDragEvent<HTMLDivElement>) => {
    const drag = tabDragRef.current;
    if (!drag) return;
    /* relatedTarget 还在条内只是跨子元素，不算拖出；真拖出才清反馈恢复原位 */
    if (e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget)) return;
    if (drag.gap !== null) updateTabDrag({ ...drag, gap: null, valid: false, lineLeft: null });
  };

  /** 松手才提交：gap 换算成最终下标，moveTab 落位并持久化；取消/不可放不提交 */
  const handleTabsDrop = (e: ReactDragEvent<HTMLDivElement>) => {
    e.preventDefault();
    const drag = tabDragRef.current;
    const cancelled = dragCancelledRef.current;
    dragCancelledRef.current = false;
    updateTabDrag(null);
    if (!drag || cancelled || !drag.valid || drag.gap === null) return;
    const finalIndex = tabDropFinalIndex(drag.fromIndex, drag.gap);
    if (finalIndex === drag.fromIndex) return;
    const target = tabs[finalIndex];
    if (target) moveTab(drag.key, target.key);
  };

  const menuTab = tabMenu ? tabs.find((t) => t.key === tabMenu.key) ?? null : null;
  const menuIdx = menuTab ? tabs.findIndex((t) => t.key === menuTab.key) : -1;

  const runMenuAction = (fn: () => void) => {
    setTabMenu(null);
    fn();
  };

  /**
   * 切到某个标签：把该标签记录里的来源页一并带进路由状态。
   * 不带的话，切回来时 location.state 已丢失，孵化工作区的返回按钮
   * 会从「返回 AI 解读」退回默认的「返回书架」。
   */
  const goTab = (t: EditorTab) => {
    const state = t.returnTo ? { returnTo: t.returnTo, returnLabel: t.returnLabel } : undefined;
    if (state) navigate(t.path, { state });
    else navigate(t.path);
  };

  const closeOthersOf = (t: EditorTab) =>
    runMenuAction(() => {
      closeOthers(t.key);
      if (t.key !== activeKey) goTab(t);
    });

  const closeRightOf = (t: EditorTab) =>
    runMenuAction(() => {
      const idx = tabs.findIndex((x) => x.key === t.key);
      const activeIdx = tabs.findIndex((x) => x.key === activeKey);
      closeToRight(t.key);
      // 当前页在被砍的那一段里 → 落回锚点标签，否则用户会看见地址栏和标签不一致
      if (activeIdx > idx) goTab(t);
    });

  const closeAllTabs = () =>
    runMenuAction(() => {
      // 与「关闭其他」「关闭右侧」语义保持一致：保留已固定标签页
      const unpinnedKeys = tabs.filter((t) => !t.pinned).map((t) => t.key);
      if (unpinnedKeys.length === 0) return;
      const next = closeTabs(unpinnedKeys, activeKey ?? undefined);
      if (next?.path) {
        goTab(next);
      } else {
        const pinnedFirst = tabs.find((t) => t.pinned);
        if (pinnedFirst) goTab(pinnedFirst);
        else navigate('/');
      }
    });

  const recentlyClosedCount = useEditorTabsStore((s) => s.recentlyClosed.length);
  const reopenLastClosedTab = useEditorTabsStore((s) => s.reopenLastClosedTab);
  const handleReopenLastClosed = () =>
    runMenuAction(() => {
      const restored = reopenLastClosedTab();
      if (restored?.path) goTab(restored);
    });

  /**
   * 溢出时不再"把每个标签挤成半截字"，而是给一个「列出所有标签页」的入口
   * （Chrome 的 ▼ / VS Code 的 « »）。判定抽成纯函数：jsdom 没有布局，
   * 直接测组件永远测不到这一条。
   */
  const tabsRef = useRef<HTMLDivElement | null>(null);
  const [overflowing, setOverflowing] = useState(false);
  const [listOpen, setListOpen] = useState(false);

  useEffect(() => {
    const el = tabsRef.current;
    if (!el) {
      setOverflowing(false);
      return;
    }
    const measure = () => setOverflowing(tabRowOverflows(el.scrollWidth, el.clientWidth));
    measure();
    const RO = (globalThis as { ResizeObserver?: typeof ResizeObserver }).ResizeObserver;
    const ro = RO ? new RO(measure) : null;
    ro?.observe(el);
    window.addEventListener('resize', measure);
    return () => {
      ro?.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, [tabs.length]);

  // 换标签时把它滚进视野（Chrome/Edge 同语义：从侧栏或标签列表打开一个当前看不见的
  // 标签，标签条自己滚过去，而不是让用户先去摸横向滚动条）。
  // 自己算位移而不用 scrollIntoView：后者会顺带滚动任何可滚祖先，在这条只有 35px 高的
  // 行里等于给整个工作台加一次不可控的纵向跳动。
  useEffect(() => {
    const el = tabsRef.current;
    if (!el || !activeKey) return;
    const node = el.querySelector<HTMLElement>(`.ds-editor-tab[data-tab-key="${CSS.escape(activeKey)}"]`);
    if (!node) return;
    const dx = tabScrollDelta(el.getBoundingClientRect(), node.getBoundingClientRect());
    if (dx !== 0) el.scrollTo({ left: el.scrollLeft + dx, behavior: 'instant' });
  }, [activeKey, tabs.length]);

  // 浮层开着时的两条出路（原生菜单语义）：点别处收起、Escape 收起。
  // 之前只有 ▼ 面板且只认"点别处"，实测按 Escape 它纹丝不动，测试脚本只能再点一次按钮。
  useEffect(() => {
    if (!listOpen && !tabMenu) return;
    const onDown = (e: MouseEvent) => {
      const el = e.target as HTMLElement | null;
      if (listOpen && !el?.closest?.('.ds-editor-tab-overflow')) setListOpen(false);
      if (tabMenu && !el?.closest?.('.ds-editor-tab-menu')) setTabMenu(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      setListOpen(false);
      setTabMenu(null);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [listOpen, tabMenu]);

  /* 标签行「+」点击 = 新建内置浏览器标签（2026-12-19 用户纠正恢复）；
     新建作品保留书架入口与「+」右键菜单项。 */
  const createProject = useIncubationStore((s) => s.createProject);
  const [creatingWork, setCreatingWork] = useState(false);
  const handleNewWork = async () => {
    if (creatingWork) return;
    setCreatingWork(true);
    try {
      const project = await createProject();
      navigate(`/incubate/${project.project_id}/workspace`);
    } catch (err) {
      console.error('新建作品失败:', err);
    } finally {
      setCreatingWork(false);
    }
  };
  const handleNewBrowserTab = () => {
    const id = `browser-${Date.now()}`;
    openTab({
      key: id,
      kind: 'browser',
      id,
      path: `/browser/${id}`,
      title: '新标签页',
    });
    navigate(`/browser/${id}`);
  };

  /* 没标签也保留这一行：Chrome 的标签条在没有标签时仍留着「+」，
     否则「新建标签页」唯一的入口在空态下消失，用户只能靠别的路径绕回来。
     行内除 + 外不占位（标签为空时横条是空的，不是「工作区」占位标签）。 */
  if (tabs.length === 0 && !currentName) {
    return (
      <div className="ds-editor-tabrow">
        <div className="ds-editor-tabs">
        {/* 批3 顶栏标签行：主页固定标签（不可关闭），其后是作品/页面标签 */}
          <span
          data-tab-key="home"
          className={`ds-editor-tab ds-editor-tab-home${homeActive ? ' ds-editor-tab-active' : ''}`}
          title="主页"
          onClick={() => { if (!homeActive) startTransition(() => navigate('/')); }}
          >
            <span className="ds-editor-tab-icon" aria-hidden="true">
            <img src="/logo.png" alt="" style={{ width: 16, height: 16, borderRadius: 4, display: 'block' }} />
          </span>
            <span className="ds-editor-tab-label">主页</span>
        </span>
          <NewTabButton onNewWork={() => void handleNewWork()} onNewBrowserTab={handleNewBrowserTab} creating={creatingWork} />
        </div>
        {tabRowRight}
      </div>
    );
  }

  return (
    <div className="ds-editor-tabrow">
      <div
        className={`ds-editor-tabs${tabDrag && !tabDrag.valid && tabDrag.gap !== null ? ' ds-editor-tabs-drag-invalid' : ''}`}
        ref={tabsRef}
        onWheel={(e) => {
          const el = e.currentTarget;
          if (el.scrollWidth > el.clientWidth && Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
            el.scrollLeft += e.deltaY;
          }
        }}
        onDragOver={handleTabsDragOver}
        onDragLeave={handleTabsDragLeave}
        onDrop={handleTabsDrop}
      >
        {/* 拖动插入竖线：只画反馈不重排 DOM；不可放区（主页/固定）转红 */}
        {tabDrag && tabDrag.gap !== null && tabDrag.lineLeft !== null && (
          <span
            className={`ds-editor-tab-insert-line${tabDrag.valid ? '' : ' ds-editor-tab-insert-line-invalid'}`}
            data-testid="tab-insert-line"
            data-gap={tabDrag.gap}
            data-valid={tabDrag.valid ? 'true' : 'false'}
            style={{ left: tabDrag.lineLeft }}
            aria-hidden="true"
          />
        )}
        {/* 批3 顶栏标签行：主页固定标签（不可关闭），其后是作品/页面标签 */}
        <span
          data-tab-key="home"
          className={`ds-editor-tab ds-editor-tab-home${homeActive ? ' ds-editor-tab-active' : ''}`}
          title="主页"
          onClick={() => { if (!homeActive) startTransition(() => navigate('/')); }}
        >
          <span className="ds-editor-tab-icon" aria-hidden="true">
            <img src="/logo.png" alt="" style={{ width: 16, height: 16, borderRadius: 4, display: 'block' }} />
          </span>
          <span className="ds-editor-tab-label">主页</span>
        </span>
        {tabs.map((t, tabIndex) => {
          const active = t.key === activeKey;
          const gone = tabGone(t);
          const label = tabLabel(t);
          const isDragSource = tabDrag?.key === t.key;
          /* 让位只用 transform（CSS 过渡平滑），DOM 顺序拖动中全程不变 */
          const shift = tabDrag && tabDrag.valid
            ? tabDragShift(tabIndex, tabDrag.fromIndex, tabDrag.gap, tabDrag.sourceWidth)
            : 0;
          return (
            <span
              key={t.key}
              data-tab-key={t.key}
              className={`ds-editor-tab${active ? ' ds-editor-tab-active' : ''}${gone ? ' ds-editor-tab-ghost' : ''}${t.pinned ? ' ds-editor-tab-pinned' : ''}${isDragSource ? ' ds-editor-tab-dragging' : ''}`}
              style={shift !== 0 ? { transform: `translateX(${shift}px)` } : undefined}
              title={t.pinned ? `${label} (已固定)` : label}
              draggable
              onMouseEnter={() => { if (!active) prefetchRoute(t.path); }}
              onClick={() => { if (!active) startTransition(() => goTab(t)); }}
              onMouseDown={(e) => { if (e.button === 1) e.preventDefault(); }}
              onAuxClick={(e) => { if (e.button === 1 && !t.pinned) handleClose(t); }}
              onContextMenu={(e) => {
                e.preventDefault();
                setTabMenu({ key: t.key, x: e.clientX, y: e.clientY });
              }}
              onDragStart={(e) => {
                dragCancelledRef.current = false;
                updateTabDrag({
                  key: t.key,
                  fromIndex: tabIndex,
                  sourceWidth: e.currentTarget.offsetWidth,
                  gap: null,
                  valid: false,
                  lineLeft: null,
                });
                e.dataTransfer.effectAllowed = 'move';
                e.dataTransfer.setData('text/plain', t.key);
              }}
              /* dragEnd 是所有出口的收尾：正常 drop 后、Esc 取消、拖到条外松手都走这里清反馈 */
              onDragEnd={() => {
                dragCancelledRef.current = false;
                updateTabDrag(null);
              }}
            >
              <span className="ds-editor-tab-icon" aria-hidden="true">
                <Icon name={tabIconFor(t.kind, t.id)} size={12} />
              </span>
              {t.pinned && <span className="ds-editor-tab-pin-badge" title="已固定标签页">📌</span>}
              {!t.pinned && <span className="ds-editor-tab-label">{label}</span>}
              {t.kind === 'browser' && t.muted && (
                <button
                  type="button"
                  className="ds-editor-tab-mute-btn"
                  title="已静音（点击取消静音）"
                  onClick={(e) => {
                    e.stopPropagation();
                    toggleMute(t.key);
                  }}
                >
                  🔇
                </button>
              )}
              {!t.pinned && (
                <button
                  type="button"
                  className="ds-editor-tab-close"
                  draggable={false}
                  aria-label={`关闭标签 ${label}`}
                  title="关闭标签"
                  onClick={(e) => { e.stopPropagation(); handleClose(t); }}
                >
                  <Icon name="close" size={11} />
                </button>
              )}
            </span>
          );
        })}
        {/* 新建标签页按钮（Chrome 同位置：标签条右端的 +） */}
        <NewTabButton onNewWork={() => void handleNewWork()} onNewBrowserTab={handleNewBrowserTab} creating={creatingWork} />
      </div>
      {overflowing && (
        <div className="ds-editor-tab-overflow">
          <button
            type="button"
            className="ds-editor-tab-overflow-btn"
            aria-label="列出所有标签页"
            aria-expanded={listOpen}
            title="列出所有标签页"
            onClick={() => setListOpen((v) => !v)}
          >
            <Icon name="chevron-down" size={12} />
          </button>
          {listOpen && (
            <div className="ds-editor-tab-list" role="menu" aria-label="标签页列表">
              {tabs.map((t) => {
                const active = t.key === activeKey;
                const label = tabLabel(t);
                return (
                  <div
                    key={t.key}
                    className={`ds-editor-tab-list-row${active ? ' ds-editor-tab-list-row-active' : ''}`}
                  >
                    <button
                      type="button"
                      role="menuitem"
                      className="ds-editor-tab-list-item"
                      onMouseEnter={() => { if (!active) prefetchRoute(t.path); }}
                      onClick={() => {
                        setListOpen(false);
                        if (!active) startTransition(() => goTab(t));
                      }}
                    >
                      <Icon name={tabIconFor(t.kind, t.id)} size={12} />
                      <span className="ds-editor-tab-list-title">{label}</span>
                    </button>
                    <button
                      type="button"
                      className="ds-editor-tab-close"
                      aria-label={`关闭标签 ${label}`}
                      title="关闭标签"
                      onClick={(e) => { e.stopPropagation(); handleClose(t); }}
                    >
                      <Icon name="close" size={11} />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
      {tabRowRight}
      {tabMenu && menuTab && (
        <div
          className="ds-editor-tab-menu"
          role="menu"
          aria-label="标签页操作"
          style={{
            // 挂在最右一个标签上时菜单会顶出窗口，先按视口夹一道
            left: Math.max(4, Math.min(tabMenu.x, window.innerWidth - 208)),
            top: Math.max(4, Math.min(tabMenu.y + 4, window.innerHeight - 280)),
          }}
        >
          <button
            type="button"
            role="menuitem"
            className="ds-editor-tab-menu-item"
            onClick={() => runMenuAction(() => togglePin(menuTab.key))}
          >
            {menuTab.pinned ? '取消固定标签页' : '固定标签页'}
          </button>
          {menuTab.kind === 'browser' && (
            <button
              type="button"
              role="menuitem"
              className="ds-editor-tab-menu-item"
              onClick={() => runMenuAction(() => toggleMute(menuTab.key))}
            >
              {menuTab.muted ? '取消静音标签页' : '使标签页静音'}
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            className="ds-editor-tab-menu-item"
            onClick={() => runMenuAction(() => handleClose(menuTab))}
          >
            关闭标签
          </button>
          <button
            type="button"
            role="menuitem"
            className="ds-editor-tab-menu-item"
            disabled={tabs.length < 2}
            onClick={() => closeOthersOf(menuTab)}
          >
            关闭其他标签页
          </button>
          <button
            type="button"
            role="menuitem"
            className="ds-editor-tab-menu-item"
            disabled={menuIdx === tabs.length - 1}
            onClick={() => closeRightOf(menuTab)}
          >
            关闭右侧标签页
          </button>
          <button
            type="button"
            role="menuitem"
            className="ds-editor-tab-menu-item"
            disabled={recentlyClosedCount === 0}
            onClick={handleReopenLastClosed}
          >
            重新打开关闭的标签页
          </button>
          <button
            type="button"
            role="menuitem"
            className="ds-editor-tab-menu-item"
            onClick={closeAllTabs}
          >
            关闭全部未固定标签页
          </button>
        </div>
      )}
    </div>
  );
}

/** 页面用：订阅壳发布的面包屑行动作宿主（正常路径）；宿主缺失时退回原地渲染 */
function useActionsHostElement(): HTMLElement | null {
  return useSyncExternalStore(actionsHostSlot.subscribe, actionsHostSlot.getSnapshot, () => null);
}

/**
 * 页面是否正在 KeepAlive 缓存里（不是当前这一屏）。
 * 缓存页的元素还挂着，portal 的目标在壳里、不在被冻结的子树里，
 * 不解绑的话「书架主页的四个动作」会跟着用户留到设置页。缓存期间退回原地渲染，
 * 相当于什么也没多出来——被冻结的页面本来就不在文档里。
 */
function useKeepAliveCached(): boolean {
  const [cached, setCached] = useState(false);
  useActivate(() => setCached(false));
  useUnactivate(() => setCached(true));
  return cached;
}

/** 页面用：订阅壳发布的编辑区第二行左端宿主 */
function usePageCrumbHostElement(): HTMLElement | null {
  return useSyncExternalStore(crumbHostSlot.subscribe, crumbHostSlot.getSnapshot, () => null);
}

/**
 * 页面把集合/文档级动作放这里。
 * 找不到宿主时退回原地渲染：主功能按钮静默消失比位置不对严重得多。
 * 「找不到」= 壳没发布宿主（脱离壳的独立渲染 / 组件级测试），
 * **不是**"页面在 KeepAlive 里"——后者曾经也算找不到，见文件顶部的槽注释。
 */
export function ToolbarActions({ children }: { children: ReactNode }) {
  const host = useActionsHostElement();
  const cached = useKeepAliveCached();
  if (!host || cached) return <span className="ds-toolbar-fallback">{children}</span>;
  return createPortal(children, host);
}

/**
 * 让某个页面把自己那条页头搬进壳的编辑区第二行，替换掉面包屑文字那一段。
 *
 * 为什么要有这个：孵化工作区原来自己占一整行（返回书架 / 书名 / 阶段动作 / ⋯），
 * 而它上面那条面包屑写的「孵化项目 › 孵化工作区 · 孵化项目·某某」把同一个对象
 * 又说了第三遍（标签行已经说过书名）。加壳的规矩是编辑区第二行只有一条，
 * 所以把这页的页头桥上去、面包屑文字让位——**只有认领的页面变，其余页面原样**。
 *
 * ToolNavLinks 不让位：那是用户核对通过的要保留的导航，不是面包屑文字。
 * 找不到宿主时退回原地渲染，与 ToolbarActions / ExplorerHost 同一口径。
 */
export function PageCrumbBar({ children }: { children: ReactNode }) {
  const host = usePageCrumbHostElement();
  const cached = useKeepAliveCached();
  const { pathname } = useLocation();

  useEffect(() => {
    claimPageCrumb(pathname);
    return () => releasePageCrumb(pathname);
  }, [pathname]);

  // 被 KeepAlive 缓存时解绑：不解绑的话，孵化工作区的页头会留在别的页面那条面包屑行里
  if (!host || cached) return <div className="ds-page-crumb-fallback">{children}</div>;
  return createPortal(children, host);
}
