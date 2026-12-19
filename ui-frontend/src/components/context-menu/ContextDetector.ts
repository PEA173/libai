/**
 * 右键目标类型检测器
 *
 * 根据右键事件的目标元素，自动识别当前右键的对象类型。
 */

import type { ContextMenuTarget } from './types';

export interface DetectedContext {
  target: ContextMenuTarget;
  selectedText?: string;
  imageUrl?: string;
  linkUrl?: string;
  itemId?: string;
  itemType?: 'chapter' | 'novel';
  controlLabel?: string;
  controlDisabled?: boolean;
  controlElement?: HTMLElement;
  contextText?: string;
}

/** 检测右键目标的类型。优先级按“已有专属交互 → 语义控件 → 内容块 → 页面空白”排列。 */
export function detectContextMenuTarget(e: MouseEvent): DetectedContext {
  const target = e.target instanceof Element ? e.target as HTMLElement : null;
  if (!target) return { target: 'empty-area' };

  // 原生表单输入控件保留自身菜单；contenteditable 要等文本选区/图片/链接判断之后再处理。
  if (isInsideInput(target)) return { target: 'input' };

  // 只有选区与本次右键目标相交时才显示文本菜单，避免旧选区污染其他控件。
  const selection = window.getSelection();
  const selectedText = selection?.toString().trim() || '';
  if (selectedText && selectionIntersectsTarget(selection, target)) {
    return { target: 'text-selection', selectedText };
  }

  // 图片与链接有明确语义，优先使用其专属菜单。
  const img = target.closest('img');
  if (img) return { target: 'image', imageUrl: img.currentSrc || img.src };

  const link = target.closest<HTMLAnchorElement>('a[href]');
  if (link) return { target: 'link', linkUrl: link.href || link.getAttribute('href') || '' };

  // 无选区的 contenteditable 仍保留它自己的输入/编辑菜单。
  if (isInsideContentEditable(target)) return { target: 'input' };

  // 作品与章节是领域实体，不能被包装它们的按钮/行样式误判成普通控件。
  const chapterCard = target.closest('[data-chapter-id]');
  if (chapterCard && isEntityContainerContext(target, chapterCard)) {
    return {
      target: 'chapter-card',
      itemId: chapterCard.getAttribute('data-chapter-id') || '',
      itemType: 'chapter',
      // 复制项文案是「复制章节名」：只取标题，不带字数徽标等整行文字
      contextText: (chapterCard.getAttribute('data-context-title') || '').trim()
        || ((chapterCard as HTMLElement).innerText || chapterCard.textContent || '').trim().slice(0, 300),
    };
  }

  const novelCard =
    target.closest('[data-novel-id]') ??
    target.closest('.ds-explorer-novels .ds-side-row-wrap[data-id]');
  if (novelCard && isEntityContainerContext(target, novelCard)) {
    return {
      target: 'novel-card',
      itemId: novelCard.getAttribute('data-novel-id') || novelCard.getAttribute('data-id') || '',
      itemType: 'novel',
      // 复制项文案是「复制书名」：只取书名（aria-label），不带题材/状态/按钮整卡文字
      contextText: (novelCard.getAttribute('data-context-title') || novelCard.getAttribute('aria-label') || '').trim()
        || ((novelCard as HTMLElement).innerText || novelCard.textContent || '').trim().slice(0, 300),
    };
  }

  // 所有普通按钮/标签/菜单项都不能再落入“刷新页面”的空白菜单。
  const control = findInteractiveControl(target);
  if (control) {
    return {
      target: 'interactive-control',
      controlElement: control,
      controlLabel: getControlLabel(control),
      controlDisabled: control.matches(':disabled, [aria-disabled="true"]'),
    };
  }

  // 内容卡片、列表行、表格行和文本块提供通用的复制/问 AI/总结操作。
  const contentBlock = findContentBlock(target);
  const rawContentText = contentBlock
    ? (typeof contentBlock.innerText === 'string' ? contentBlock.innerText : contentBlock.textContent || '')
    : '';
  const contextText = rawContentText.trim().replace(/\r\n/g, '\n');
  if (contentBlock && contextText) {
    return {
      target: 'content-block',
      contextText: contextText.slice(0, 20000),
    };
  }

  return { target: 'empty-area' };
}

function isEntityContainerContext(target: HTMLElement, entity: Element): boolean {
  // 只有命中卡片内部的显式独立交互控件（如更多按钮、开关、链接）时才覆盖实体菜单；
  // 卡片内部带 cursor:pointer 的封面/标题/标签装饰区仍归属卡片本身的领域菜单。
  const explicitControl = target.closest<HTMLElement>(
    'button, [role="button"], a[href], input, textarea, select, [role="switch"], [role="checkbox"], [role="menuitem"], [data-action]',
  );
  return !explicitControl || explicitControl === entity || !entity.contains(explicitControl);
}

function findInteractiveControl(target: HTMLElement): HTMLElement | null {
  return target.closest<HTMLElement>(
    [
      'button',
      '[role="button"]',
      '[role="tab"]',
      '[role="menuitem"]',
      '[role="checkbox"]',
      '[role="switch"]',
      '[role="radio"]',
      '[role="option"]',
      '[role="treeitem"]',
      '[role="combobox"]',
      '[role="gridcell"]',
      '[aria-haspopup]',
      '[data-action]',
      '[data-command]',
      '[class~="clickable"]',
      '[class*="-clickable"]',
      '[class*="clickable-"]',
      '[style*="cursor: pointer"]',
      '[style*="cursor:pointer"]',
      '[tabindex]:not([tabindex="-1"])',
      'summary',
      'input[type="button"]',
      'input[type="submit"]',
    ].join(', '),
  );
}

function getControlLabel(control: HTMLElement): string {
  const explicitLabel =
    control.getAttribute('aria-label') ||
    control.getAttribute('title') ||
    control.getAttribute('data-label') ||
    (control instanceof HTMLInputElement ? control.value : '');
  const visibleLabel = (control.innerText || control.textContent || '').replace(/\s+/g, ' ').trim();
  return (explicitLabel || visibleLabel || '此控件').slice(0, 100);
}

function findContentBlock(target: HTMLElement): HTMLElement | null {
  // Prefer an explicit opt-in, then common semantic content containers used across feature pages.
  return target.closest<HTMLElement>(
    '[data-context-menu-text], [role="listitem"], [role="row"], article, blockquote, pre, code, li, tr, td, p, h1, h2, h3, h4, h5, [class~="ant-card"], [class*="-card"], [class*="_card"], [class*="-row"], [class*="_row"]',
  );
}

/** 判断选区是否与实际右键目标相交，避免旧选区污染其他控件的菜单。 */
function selectionIntersectsTarget(selection: Selection | null, target: HTMLElement): boolean {
  if (!selection || selection.rangeCount === 0) return false;
  try {
    return selection.getRangeAt(0).intersectsNode(target);
  } catch {
    return false;
  }
}

/** 检查元素是否在原生表单输入控件内。 */
function isInsideInput(el: HTMLElement): boolean {
  return !!el.closest('input, textarea, select');
}

/** 判断是否位于富文本编辑区；无选区时保留浏览器自己的编辑菜单。 */
function isInsideContentEditable(el: HTMLElement): boolean {
  return !!el.closest('[contenteditable="true"]');
}
