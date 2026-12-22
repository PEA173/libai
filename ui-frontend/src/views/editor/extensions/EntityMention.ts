/**
 * EntityMention — @提及扩展
 * 正文输入 `@` 弹出实体搜索菜单，选择后插入持久化 mention 节点。
 * 节点携带 data-entity-id / data-entity-type，与 EntityHighlighter 的
 * 悬停预览卡、点击回调共用同一套 DOM 属性协议。
 * 实体数据源：entityHighlighterPluginKey 的插件状态（唯一数据源，不重复请求）。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import { Node, mergeAttributes } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import type { EditorView } from '@tiptap/pm/view';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  entityHighlighterPluginKey,
  ENTITY_TYPE_META,
  type HighlightEntity,
} from './EntityHighlighter';

// ============================================================
// Suggestion 插件状态
// ============================================================

interface MentionSuggestState {
  active: boolean;
  from: number; // '@' 起始位置
  to: number;   // 光标位置
  query: string;
}

const INACTIVE: MentionSuggestState = { active: false, from: 0, to: 0, query: '' };

const mentionSuggestPluginKey = new PluginKey<MentionSuggestState>('entityMentionSuggest');

const MAX_ITEMS = 8;

// ============================================================
// 下拉菜单（单例 DOM，与 EntityHighlighter 的 hover-card 风格一致）
// ============================================================

let menuEl: HTMLDivElement | null = null;
let menuItems: HighlightEntity[] = [];
let menuSelectedIdx = 0;
let menuOnPick: ((entity: HighlightEntity) => void) | null = null;

function ensureMenu(): HTMLDivElement {
  if (menuEl) return menuEl;
  const el = document.createElement('div');
  el.className = 'entity-mention-menu';
  el.style.display = 'none';
  // mousedown 阻止编辑器失焦
  el.addEventListener('mousedown', (e) => e.preventDefault());
  document.body.appendChild(el);
  menuEl = el;
  return el;
}

function renderMenu(view: EditorView, state: MentionSuggestState, entities: HighlightEntity[]): void {
  const el = ensureMenu();
  const q = state.query.trim().toLowerCase();
  menuItems = entities
    .filter((e) => e.name && (q === '' || searchMatch(e.name, q)))
    .slice(0, MAX_ITEMS);

  if (menuItems.length === 0) {
    el.innerHTML = '<div class="entity-mention-menu-empty">未找到匹配的设定</div>';
  } else {
    if (menuSelectedIdx >= menuItems.length) menuSelectedIdx = 0;
    el.innerHTML = '';
    menuItems.forEach((entity, idx) => {
      const meta = ENTITY_TYPE_META[entity.type] || ENTITY_TYPE_META.character;
      const item = document.createElement('div');
      item.className = `entity-mention-menu-item${idx === menuSelectedIdx ? ' selected' : ''}`;
      const badge = document.createElement('span');
      badge.className = 'entity-mention-menu-badge';
      badge.style.background = meta.color;
      badge.textContent = meta.label;
      const name = document.createElement('span');
      name.className = 'entity-mention-menu-name';
      name.textContent = entity.name;
      item.appendChild(badge);
      item.appendChild(name);
      item.addEventListener('mouseenter', () => {
        menuSelectedIdx = idx;
        el.querySelectorAll('.entity-mention-menu-item').forEach((n, i) => {
          n.classList.toggle('selected', i === idx);
        });
      });
      item.addEventListener('click', () => {
        if (menuOnPick) menuOnPick(entity);
      });
      el.appendChild(item);
    });
  }

  // 定位到 '@' 下方，带视口边界修正
  const coords = view.coordsAtPos(state.from);
  el.style.display = 'block';
  const rect = el.getBoundingClientRect();
  let left = coords.left;
  if (left + rect.width > window.innerWidth - 12) left = window.innerWidth - rect.width - 12;
  let top = coords.bottom + 4;
  if (top + rect.height > window.innerHeight - 12) top = coords.top - rect.height - 4;
  el.style.left = `${Math.max(12, left)}px`;
  el.style.top = `${Math.max(12, top)}px`;
}

function hideMenu(): void {
  if (menuEl) menuEl.style.display = 'none';
  menuItems = [];
  menuSelectedIdx = 0;
  menuOnPick = null;
}

// ============================================================
// 从光标前文本解析 "@query"
// ============================================================

function resolveSuggestState(state: any): MentionSuggestState {
  const { selection } = state;
  if (!selection.empty) return INACTIVE;

  const $from = selection.$from;
  if (!$from.parent.isTextblock) return INACTIVE;

  const textBefore = $from.parent.textBetween(0, $from.parentOffset, undefined, '\ufffc');
  // '@' 需位于行首/空白/常见开括号之后，query 不含空白与 '@'，最长 20 字符
  const match = /(?:^|[\s（(【「"'؛，。！？;,.!?])@([^\s@]{0,20})$/.exec(textBefore);
  if (!match) return INACTIVE;

  const query = match[1];
  const from = selection.from - query.length - 1;
  return { active: true, from, to: selection.from, query };
}

// ============================================================
// 菜单样式（仅注入一次）
// ============================================================

let stylesInjected = false;

function injectStyles(): void {
  if (stylesInjected) return;
  stylesInjected = true;

  const styleEl = document.createElement('style');
  styleEl.setAttribute('data-entity-mention-styles', 'true');
  styleEl.textContent = `
    /* ---- 提及节点 ---- */
    .entity-mention {
      text-decoration: underline dotted 1.5px;
      text-underline-offset: 3px;
      border-radius: 3px;
      padding: 0 2px;
      cursor: pointer;
      font-weight: 500;
    }
    .entity-mention.entity-mention-character { color: var(--ds-accent); text-decoration-color: var(--ds-accent); }
    .entity-mention.entity-mention-foreshadow { color: var(--ds-error); text-decoration-color: var(--ds-error); }
    .entity-mention.entity-mention-world { color: var(--ds-success); text-decoration-color: var(--ds-success); }

    /* ---- 提及下拉菜单 ---- */
    .entity-mention-menu {
      position: fixed;
      z-index: ${DS_Z.panel};
      min-width: 200px;
      max-width: 300px;
      background: var(--card-bg, var(--ds-surface-card));
      color: var(--text-primary, var(--ds-text-primary));
      border: 1px solid var(--ds-border);
      border-radius: 10px;
      box-shadow: var(--ds-shadow-dropdown);
      padding: 4px;
      font-size: 13px;
      overflow: hidden;
    }
    .entity-mention-menu-item {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 6px 8px;
      border-radius: 6px;
      cursor: pointer;
    }
    .entity-mention-menu-item.selected {
      background: var(--ds-hover-bg);
    }
    .entity-mention-menu-badge {
      display: inline-block;
      color: var(--ds-text-inverse);
      font-size: 11px;
      line-height: 1;
      padding: 3px 6px;
      border-radius: 4px;
      flex-shrink: 0;
    }
    .entity-mention-menu-name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .entity-mention-menu-empty {
      padding: 8px 10px;
      opacity: 0.55;
      font-size: 12px;
    }
  `;
  document.head.appendChild(styleEl);
}

// ============================================================
// TipTap Node
// ============================================================

export const EntityMention = Node.create({
  name: 'entityMention',

  inline: true,
  group: 'inline',
  atom: true,
  selectable: true,

  addAttributes() {
    return {
      id: {
        default: '',
        parseHTML: (el: HTMLElement) => el.getAttribute('data-entity-id') || '',
      },
      type: {
        default: 'character',
        parseHTML: (el: HTMLElement) => el.getAttribute('data-entity-type') || 'character',
      },
      label: {
        default: '',
        parseHTML: (el: HTMLElement) => el.getAttribute('data-entity-label') || el.textContent || '',
      },
    };
  },

  parseHTML() {
    return [{ tag: 'span[data-entity-mention]' }];
  },

  renderHTML({ node }) {
    return [
      'span',
      mergeAttributes({
        'data-entity-mention': 'true',
        'data-entity-id': node.attrs.id,
        'data-entity-type': node.attrs.type,
        'data-entity-label': node.attrs.label,
        class: `entity-mention entity-mention-${node.attrs.type}`,
      }),
      node.attrs.label,
    ];
  },

  renderText({ node }) {
    return node.attrs.label;
  },

  onBeforeCreate() {
    injectStyles();
  },

  onDestroy() {
    hideMenu();
  },

  addProseMirrorPlugins() {
    const nodeType = this.type;

    const pickEntity = (view: EditorView, suggest: MentionSuggestState, entity: HighlightEntity) => {
      const node = nodeType.create({ id: entity.id, type: entity.type, label: entity.name });
      const tr = view.state.tr.replaceWith(suggest.from, suggest.to, node);
      // 提及后补一个空格，光标落在空格后继续输入
      tr.insertText(' ');
      view.dispatch(tr);
      view.focus();
      hideMenu();
    };

    return [
      new Plugin<MentionSuggestState>({
        key: mentionSuggestPluginKey,
        state: {
          init: () => INACTIVE,
          apply(_tr, _prev, _oldState, newState) {
            return resolveSuggestState(newState);
          },
        },

        view() {
          return {
            update(view) {
              const suggest = mentionSuggestPluginKey.getState(view.state) || INACTIVE;
              if (!suggest.active) {
                hideMenu();
                return;
              }
              const entities = entityHighlighterPluginKey.getState(view.state)?.entities || [];
              menuOnPick = (entity) => pickEntity(view, suggest, entity);
              renderMenu(view, suggest, entities);
            },
            destroy() {
              hideMenu();
            },
          };
        },

        props: {
          handleKeyDown(view, event) {
            const suggest = mentionSuggestPluginKey.getState(view.state) || INACTIVE;
            if (!suggest.active || menuItems.length === 0) {
              if (suggest.active && event.key === 'Escape') {
                hideMenu();
                return true;
              }
              return false;
            }

            if (event.key === 'ArrowDown') {
              menuSelectedIdx = (menuSelectedIdx + 1) % menuItems.length;
              const entities = entityHighlighterPluginKey.getState(view.state)?.entities || [];
              renderMenu(view, suggest, entities);
              return true;
            }
            if (event.key === 'ArrowUp') {
              menuSelectedIdx = (menuSelectedIdx - 1 + menuItems.length) % menuItems.length;
              const entities = entityHighlighterPluginKey.getState(view.state)?.entities || [];
              renderMenu(view, suggest, entities);
              return true;
            }
            if (event.key === 'Enter' || event.key === 'Tab') {
              const entity = menuItems[menuSelectedIdx];
              if (entity) {
                pickEntity(view, suggest, entity);
                return true;
              }
              return false;
            }
            if (event.key === 'Escape') {
              hideMenu();
              return true;
            }
            return false;
          },
        },
      }),
    ];
  },
});
