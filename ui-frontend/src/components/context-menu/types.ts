/**
 * 全局右键菜单类型定义
 */

/** 右键目标类型 */
export type ContextMenuTarget =
  | 'text-selection'
  | 'image'
  | 'link'
  | 'input'
  | 'chapter-card'
  | 'novel-card'
  | 'interactive-control'
  | 'content-block'
  | 'empty-area';

/** 菜单项 */
export interface MenuItem {
  id: string;
  /** 全中文文案（右键菜单一律中文） */
  label: string;
  icon?: string;
  shortcut?: string;
  danger?: boolean;
  disabled?: boolean;
  /** 仅在编辑器（正文页）上下文里出现 */
  editorOnly?: boolean;
}

/** 右键菜单状态 */
export interface ContextMenuState {
  visible: boolean;
  x: number;
  y: number;
  target: ContextMenuTarget | null;
  /** 选中文本内容（target=text-selection 时有效） */
  selectedText?: string;
  /** 图片 URL（target=image 时有效） */
  imageUrl?: string;
  /** 链接 URL（target=link 时有效） */
  linkUrl?: string;
  /** 章节/作品 ID（target=chapter-card/novel-card 时有效） */
  itemId?: string;
  /** 章节/作品类型 */
  itemType?: 'chapter' | 'novel';
  /** 当前右键命中的真实交互控件，执行时复用其既有 click 处理链。 */
  controlElement?: HTMLElement;
  controlLabel?: string;
  controlDisabled?: boolean;
  /** 被右键内容块的可见文本快照，避免菜单点击后目标 DOM 被卸载而丢失内容。 */
  contextText?: string;
}