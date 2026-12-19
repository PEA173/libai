/**
 * 全局右键菜单组件
 *
 * 挂在 App 根节点，监听 document 的 contextmenu，按右键目标类型显示对应菜单。
 *
 * 两条纪律：
 * 1. **已有右键菜单的区域一律不接管**（标签行、编辑器内联浮层、AI 消息气泡）：
 *    它们各自有自己的右键菜单，抢过来会出现两个菜单叠在一起。
 * 2. **editorOnly 项在非编辑器页面不出现**（润色/续写/创建角色/创建伏笔）。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useLocation } from 'react-router-dom';
import { DS_Z } from '../../design-system/tokens/layers';
import { detectContextMenuTarget } from './ContextDetector';
import { createDefaultMenuRegistry, MENU_ACTION_MAP, type ContextMenuActions } from './MenuRegistry';
import { MenuRenderer } from './MenuRenderer';
import type { ContextMenuState, MenuItem } from './types';

/** 已有右键菜单的选择器：命中就不接管（原样放行给它们自己的处理） */
const OWN_CONTEXT_MENU_SELECTORS = [
  '.ds-editor-tab', // 标签行（关闭/关闭其他/关闭右侧/全部关闭）
  '.selection-popup', // 编辑器划词浮层
  '[data-testid="inline-ai-popup"]', // 编辑器内联 AI 操作浮层
  '.ctx-menu-container', // 当前全局右键菜单容器（不能再用旧的 .ctx-menu 类名）
  '.ctx-menu', // 旧版右键菜单兼容
].join(', ');

/** 编辑器路由（正文页 + 它的工具页）：editorOnly 项只在这里出现 */
const EDITOR_PATH_RE = /^\/chapters\/[^/]+(\/tools\/[^/]+)?/;

export interface GlobalContextMenuProps {
  /** 动作表（App.tsx 用 useContextMenuActions 传入，已全部实现） */
  actions?: ContextMenuActions;
  disabled?: boolean;
}

export const GlobalContextMenu: React.FC<GlobalContextMenuProps> = ({ actions: _actions, disabled }) => {
  const location = useLocation();
  const [state, setState] = useState<ContextMenuState>({ visible: false, x: 0, y: 0, target: null });
  const menuRef = useRef<HTMLDivElement>(null);

  /** 动作表随 props 变化重建（默认注册表本身是纯数据，重建成本可忽略） */
  const registry = useMemo(() => createDefaultMenuRegistry(), []);

  const isEditor = EDITOR_PATH_RE.test(location.pathname);

  const hide = useCallback(() => setState((s) => ({ ...s, visible: false })), []);

  useEffect(() => {
    if (disabled) return;

    const onContextMenu = (e: MouseEvent) => {
      // 局部专属菜单已经接管本次事件时，全局菜单绝不能再叠一层。
      if (e.defaultPrevented) {
        hide();
        return;
      }

      const eventTarget = e.target instanceof Element ? e.target as HTMLElement : null;
      if (eventTarget?.closest(OWN_CONTEXT_MENU_SELECTORS)) {
        // 批2B：这些区域有自己的右键菜单（或浏览器原生菜单），只收起全局
        // 菜单、不拦截事件。原实现 preventDefault 后什么都不显示，
        // 右键像失灵。
        hide();
        return;
      }

      const detected = detectContextMenuTarget(e);
      // 输入框继续使用浏览器/组件自己的编辑菜单；同时清掉此前遗留的全局菜单。
      if (detected.target === 'input') {
        hide();
        return;
      }

      // 批2B：该目标类型没有菜单项（如普通按钮/开关 interactive-control
      // 注册表为空）就不拦截，放行浏览器原生右键菜单；原实现先
      // preventDefault 再因 items 为空渲染 null，右键被吞、无菜单。
      const menuItems = (registry[detected.target] ?? []).filter(
        (item) => !item.editorOnly || isEditor,
      );
      if (menuItems.length === 0) {
        hide();
        return;
      }
      e.preventDefault();
      // 通知编辑器内联划词浮层等互斥浮层收起，避免同时叠在屏幕上
      window.dispatchEvent(new CustomEvent('ctx-menu:opened'));
      setState({
        visible: true,
        x: e.clientX,
        y: e.clientY,
        target: detected.target,
        selectedText: detected.selectedText,
        imageUrl: detected.imageUrl,
        linkUrl: detected.linkUrl,
        itemId: detected.itemId,
        itemType: detected.itemType,
        controlElement: detected.controlElement,
        controlLabel: detected.controlLabel,
        controlDisabled: detected.controlDisabled,
        contextText: detected.contextText,
      });
    };

    const onClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) hide();
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        hide();
        return;
      }
      if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && menuRef.current) {
        const buttons = Array.from(
          menuRef.current.querySelectorAll<HTMLButtonElement>('.ctx-menu-item:not(:disabled)'),
        );
        if (buttons.length === 0) return;
        e.preventDefault();
        const activeIdx = buttons.indexOf(document.activeElement as HTMLButtonElement);
        const nextIdx =
          e.key === 'ArrowDown'
            ? (activeIdx + 1) % buttons.length
            : (activeIdx <= 0 ? buttons.length - 1 : activeIdx - 1);
        buttons[nextIdx]?.focus();
      }
    };
    // 滚动/缩放时关掉：菜单是 fixed 定位，不跟着动会留在错误的位置
    const onScrollOrResize = () => hide();

    document.addEventListener('contextmenu', onContextMenu);
    document.addEventListener('click', onClick);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('scroll', onScrollOrResize, true);
    window.addEventListener('resize', onScrollOrResize);
    return () => {
      document.removeEventListener('contextmenu', onContextMenu);
      document.removeEventListener('click', onClick);
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scroll', onScrollOrResize, true);
      window.removeEventListener('resize', onScrollOrResize);
    };
  }, [disabled, hide, registry, isEditor]);

  const rawItems = state.target ? registry[state.target] : [];
  /* editorOnly 过滤：非编辑器页面不显示正文专属动作，避免出现无对象可操作的按钮。 */
  const items = rawItems
    .filter((item) => !item.editorOnly || isEditor)
    .map((item) => {
      if (item.id === 'activate-control') {
        return {
          ...item,
          label: state.controlLabel ? '执行：' + state.controlLabel : item.label,
          disabled: state.controlDisabled || !state.controlElement?.isConnected,
        };
      }
      if (item.id === 'ask-about-control' && state.controlLabel) {
        return { ...item, label: '向 AI 询问「' + state.controlLabel + '」' };
      }
      if (item.id === 'copy-control-label' && state.controlLabel) {
        return { ...item, label: '复制控件名「' + state.controlLabel.slice(0, 16) + '」' };
      }
      if (item.id === 'copy-content' && state.contextText) {
        return { ...item, label: '复制「' + state.contextText.replace(/\s+/g, ' ').slice(0, 14) + (state.contextText.length > 14 ? '…' : '') + '」' };
      }
      return item;
    });

  // 贴边翻转：按过滤后的实际菜单项数计算高度，避免菜单被估算高度挤出视口。
  const style = useMemo(() => {
    if (!state.visible) return {};
    const MENU_W = 250;
    const MENU_H = 36 * items.length + 12;
    const flipX = state.x + MENU_W > window.innerWidth - 8;
    const flipY = state.y + MENU_H > window.innerHeight - 8;
    return {
      left: flipX ? Math.max(8, state.x - MENU_W) : state.x,
      top: flipY ? Math.max(8, state.y - MENU_H) : state.y,
    };
  }, [state.visible, state.x, state.y, items.length]);

  if (!state.visible || !state.target || items.length === 0) return null;

  const handleItemClick = (item: MenuItem) => {
    hide();
    runMenuAction(item.id, state);
  };

  return createPortal(
    <div ref={menuRef} className="ctx-menu-container" style={{ ...style, zIndex: DS_Z.topmost }} role="menu">
      <MenuRenderer items={items} onItemClick={handleItemClick} />
    </div>,
    document.body
  );
};

/**
 * 菜单项 ID → 唯一动作分发入口。
 * 目标数据在菜单打开时快照下来，点击时仍调用真实动作/原控件，不另建执行链。
 */
function runMenuAction(id: string, s: ContextMenuState) {
  const actionName = MENU_ACTION_MAP[id as keyof typeof MENU_ACTION_MAP];
  if (!actionName) return;

  const actions = activeActions;
  if (!actions) return;

  const selectedText = s.selectedText ?? '';
  const contextText = s.contextText ?? '';
  const imageUrl = s.imageUrl ?? '';
  const linkUrl = s.linkUrl ?? '';
  const itemId = s.itemId ?? '';
  const itemType = s.itemType ?? 'chapter';

  if (id === 'activate-control') {
    if (!s.controlElement || !s.controlElement.isConnected || s.controlDisabled) return;
    actions.onActivateControl(s.controlElement);
    return;
  }
  if (id === 'copy-control-label') {
    actions.onCopyControlLabel(s.controlLabel ?? '');
    return;
  }
  if (id === 'copy-page-link') {
    actions.onCopyLink(window.location.href);
    return;
  }
  if (id === 'ask-about-control') {
    actions.onAskAIPrompt('请结合梨最好食小说创作软件的现有功能，解释以下控件的用途、会影响哪些页面/数据，以及操作前需要注意什么。控件：' + (s.controlLabel ?? '未知控件'));
    return;
  }
  if (id === 'copy-content') {
    actions.onCopy(contextText);
    return;
  }
  if (id === 'ask-ai-content') {
    actions.onAskAIPrompt('请解释、分析下面这段来自当前页面的内容，并给出与当前页面功能相关的可执行建议。不要擅自修改任何数据。' + String.fromCharCode(10, 10) + contextText);
    return;
  }
  if (id === 'summarize-content') {
    actions.onAskAIPrompt('请简明总结下面这段来自当前页面的内容，提取核心信息、状态与待办事项。不要擅自修改任何数据。' + String.fromCharCode(10, 10) + contextText);
    return;
  }
  if (id === 'translate-content') {
    actions.onTranslate(contextText);
    return;
  }

  switch (actionName) {
    case 'onOpenItem':
      actions.onOpenItem(itemId, itemType);
      break;
    case 'onEditItem':
      actions.onEditItem(itemId, itemType);
      break;
    case 'onRenameItem':
      actions.onRenameItem(itemId, itemType);
      break;
    case 'onDeleteItem':
      actions.onDeleteItem(itemId, itemType);
      break;
    case 'onDuplicateItem':
      actions.onDuplicateItem(itemId, itemType);
      break;
    default:
      (actions[actionName] as ((v: string) => void) | undefined)?.(
        actionName === 'onSaveImage' || actionName === 'onAnalyzeImage' || actionName === 'onSetCover'
          ? imageUrl
          : actionName === 'onOpenLink' || actionName === 'onCopyLink'
            ? linkUrl
            : selectedText,
      );
      break;
  }
}

/** 当前生效的动作表（模块级单例，由组件挂载时写入）。
 *  类型用 ContextMenuActions（不是 Partial）：actions.ts 的 useContextMenuActions
 *  已经把 23 项全部实现，缺项应该编译期报错而不是运行期 undefined 调用。 */
let activeActions: ContextMenuActions | null = null;

export function __setContextMenuActions(a: ContextMenuActions | null) {
  activeActions = a;
}