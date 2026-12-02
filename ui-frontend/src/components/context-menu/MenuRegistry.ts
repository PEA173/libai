/**
 * 全局右键菜单注册表。
 *
 * 注册表只声明“此类目标提供哪些动作”；真实动作统一由 GlobalContextMenu 的
 * MENU_ACTION_MAP 分发，避免菜单项里的占位闭包与另一套 switch 分叉。
 */
import type { MenuItem, ContextMenuTarget } from './types';

export interface ContextMenuActions {
  onCopy: (text: string) => void;
  onCut: (text: string) => void;
  onPaste: () => void;
  onDeleteSelection: () => void;
  onDeAI: (text: string) => void;
  onPolish: (text: string) => void;
  onContinue: (text: string) => void;
  onTranslate: (text: string) => void;
  onAskAI: (text: string) => void;
  onAskAIPrompt: (prompt: string) => void;
  onCreateCharacter: (text: string) => void;
  onCreateForeshadow: (text: string) => void;
  onSaveImage: (url: string) => void;
  onAnalyzeImage: (url: string) => void;
  onSetCover: (url: string) => void;
  onOpenLink: (url: string) => void;
  onCopyLink: (url: string) => void;
  onOpenItem: (id: string, type: 'chapter' | 'novel') => void;
  onEditItem: (id: string, type: 'chapter' | 'novel') => void;
  onRenameItem: (id: string, type: 'chapter' | 'novel') => void;
  onDeleteItem: (id: string, type: 'chapter' | 'novel') => void;
  onDuplicateItem: (id: string, type: 'chapter' | 'novel') => void;
  onRefresh: () => void;
  onBackToTop: () => void;
  onPageSettings: () => void;
  onActivateControl: (element: HTMLElement) => void;
  onCopyControlLabel: (label: string) => void;
}

export type MenuRegistry = Record<ContextMenuTarget, MenuItem[]>;

/** 菜单项 ID → 唯一动作分发入口。每个注册菜单项必须有对应映射。 */
export const MENU_ACTION_MAP = {
  copy: 'onCopy',
  cut: 'onCut',
  paste: 'onPaste',
  'delete-selection': 'onDeleteSelection',
  'de-ai': 'onDeAI',
  polish: 'onPolish',
  continue: 'onContinue',
  translate: 'onTranslate',
  'ask-ai': 'onAskAI',
  'create-character': 'onCreateCharacter',
  'create-foreshadow': 'onCreateForeshadow',
  'save-image': 'onSaveImage',
  'analyze-image': 'onAnalyzeImage',
  'set-cover': 'onSetCover',
  'open-link': 'onOpenLink',
  'copy-link': 'onCopyLink',
  open: 'onOpenItem',
  edit: 'onEditItem',
  rename: 'onRenameItem',
  delete: 'onDeleteItem',
  duplicate: 'onDuplicateItem',
  refresh: 'onRefresh',
  'back-to-top': 'onBackToTop',
  'copy-page-link': 'onCopyLink',
  'page-settings': 'onPageSettings',
  'activate-control': 'onActivateControl',
  'copy-control-label': 'onCopyControlLabel',
  'ask-about-control': 'onAskAIPrompt',
  'copy-content': 'onCopy',
  'ask-ai-content': 'onAskAIPrompt',
  'summarize-content': 'onAskAIPrompt',
  'translate-content': 'onTranslate',
} as const satisfies Record<string, keyof ContextMenuActions>;

/** 菜单注册表是纯描述数据，不保存闭包；动作全部经 MENU_ACTION_MAP 走同一执行链。 */
export function createDefaultMenuRegistry(): MenuRegistry {
  return {
    'text-selection': [
      { id: 'cut', label: '剪切', shortcut: 'Ctrl+X', editorOnly: true },
      { id: 'copy', label: '复制', shortcut: 'Ctrl+C' },
      { id: 'paste', label: '粘贴', shortcut: 'Ctrl+V', editorOnly: true },
      { id: 'delete-selection', label: '删除', shortcut: 'Del', editorOnly: true },
      { id: 'de-ai', label: '去除AI味', editorOnly: true },
      { id: 'polish', label: '润色', editorOnly: true },
      { id: 'continue', label: '续写', editorOnly: true },
      { id: 'translate', label: '翻译' },
      { id: 'ask-ai', label: '问 AI' },
      { id: 'create-character', label: '创建角色（草案）', editorOnly: true },
      { id: 'create-foreshadow', label: '创建伏笔（草案）', editorOnly: true },
    ],
    image: [
      { id: 'save-image', label: '保存图片' },
      { id: 'analyze-image', label: 'AI 分析' },
      { id: 'set-cover', label: '带入封面工作室' },
    ],
    link: [
      { id: 'open-link', label: '打开链接' },
      { id: 'copy-link', label: '复制链接' },
    ],
    // 输入控件由它自己的原生/组件专属菜单处理，不能再暴露空操作的 Paste/Cut/SelectAll。
    input: [],
    'chapter-card': [
      { id: 'open', label: '打开章节' },
      { id: 'rename', label: '重命名章节' },
      { id: 'duplicate', label: '复制章节副本' },
      { id: 'copy-content', label: '复制章节名' },
      { id: 'delete', label: '删除章节', danger: true },
    ],
    'novel-card': [
      { id: 'open', label: '打开作品' },
      { id: 'edit', label: '作品设置' },
      { id: 'rename', label: '重命名作品' },
      { id: 'duplicate', label: '复制整部作品' },
      { id: 'copy-content', label: '复制书名' },
      { id: 'delete', label: '删除作品', danger: true },
    ],
    'interactive-control': [
      { id: 'copy-control-label', label: '复制控件名称' },
      { id: 'ask-about-control', label: '向 AI 询问此功能' },
    ],
    'content-block': [
      { id: 'copy-content', label: '复制此内容' },
      { id: 'ask-ai-content', label: '向 AI 询问此内容' },
      { id: 'summarize-content', label: '让 AI 总结此内容' },
      { id: 'translate-content', label: '翻译此内容' },
    ],
    'empty-area': [
      { id: 'refresh', label: '刷新页面' },
      { id: 'back-to-top', label: '返回顶部' },
      { id: 'copy-page-link', label: '复制当前页面链接' },
      { id: 'page-settings', label: '打开系统设置' },
    ],
  };
}
