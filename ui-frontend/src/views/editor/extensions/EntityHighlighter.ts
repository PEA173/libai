import { Extension } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

// ============================================================
// 类型定义
// ============================================================

export interface HighlightEntity {
  id: string;
  name: string;
  type: 'character' | 'foreshadow' | 'world' | 'causality';
  description?: string;
  role?: string;
  category?: string;
  personality?: string;
  background?: string;
  rules?: string;
  status?: string;
  importance?: string;
}

export interface EntityHighlighterOptions {
  entities: HighlightEntity[];
  onEntityClick?: (entity: HighlightEntity) => void;
}

interface EntityHighlighterState {
  entities: HighlightEntity[];
  decorations: DecorationSet;
}

// ============================================================
// PluginKey（导出供 EntityMention 等扩展读取实体列表）
// ============================================================

export const entityHighlighterPluginKey = new PluginKey<EntityHighlighterState>('entityHighlighter');

// ============================================================
// 实体类型元信息（标签 / 颜色，悬停卡与徽标共用）
// ============================================================

export const ENTITY_TYPE_META: Record<HighlightEntity['type'], { label: string; color: string }> = {
  character: { label: '角色', color: 'var(--ds-accent)' },
  foreshadow: { label: '伏笔', color: 'var(--ds-error-500)' },
  world: { label: '世界观', color: 'var(--ds-success)' },
  causality: { label: '因果', color: 'var(--ds-info-500)' },
};

// ============================================================
// 样式映射：按实体类型返回对应的 CSS 类名
// ============================================================

function getEntityClassName(type: HighlightEntity['type']): string {
  switch (type) {
    case 'character':
      return 'entity-highlight entity-character';
    case 'foreshadow':
      return 'entity-highlight entity-foreshadow';
    case 'world':
      return 'entity-highlight entity-world';
    case 'causality':
      return 'entity-highlight entity-causality';
    default:
      return 'entity-highlight';
  }
}

// ============================================================
// 构建装饰集合：扫描文档文本，为匹配的实体名创建 inline decoration
// ============================================================

function buildDecorations(
  doc: any,
  entities: HighlightEntity[],
): DecorationSet {
  const decorations: Decoration[] = [];

  // 过滤掉名称过短的实体（少于 2 个字符）
  const validEntities = entities.filter((e) => e.name.length >= 2);

  if (validEntities.length === 0) {
    return DecorationSet.create(doc, []);
  }

  // 按名称长度降序排列，确保长名称优先匹配（避免短名称截断长名称），并预编译正则避免在每个文本节点重复 new RegExp
  const compiled = [...validEntities]
    .sort((a, b) => b.name.length - a.name.length)
    .map((entity) => ({
      entity,
      className: getEntityClassName(entity.type),
      regex: new RegExp(entity.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'g'),
    }));

  doc.descendants((node: any, _pos: number) => {
    if (!node.isText) return;

    const text = node.text as string;

    for (const { entity, className, regex } of compiled) {
      regex.lastIndex = 0;
      let match: RegExpExecArray | null;
      while ((match = regex.exec(text)) !== null) {
        const from = _pos + match.index;
        const to = from + match[0].length;

        decorations.push(
          Decoration.inline(from, to, {
            class: className,
            'data-entity-id': entity.id,
            'data-entity-type': entity.type,
          } as any),
        );
      }
    }
  });

  return DecorationSet.create(doc, decorations);
}

// ============================================================
// 悬停预览卡片（单例 DOM，pointer-events: none 避免抢焦点）
// ============================================================

let hoverCardEl: HTMLDivElement | null = null;
let hoverShowTimer: number | null = null;

function ensureHoverCard(): HTMLDivElement {
  if (hoverCardEl) return hoverCardEl;
  const el = document.createElement('div');
  el.className = 'entity-hover-card';
  el.style.display = 'none';
  document.body.appendChild(el);
  hoverCardEl = el;
  return el;
}

function countOccurrencesInDoc(doc: any, keyword: string): number {
  if (!doc || !keyword || keyword.length < 2) return 0;
  let total = 0;
  doc.descendants((node: any) => {
    if (!node.isText || typeof node.text !== 'string') return;
    const text = node.text as string;
    let pos = 0;
    while (true) {
      const idx = text.indexOf(keyword, pos);
      if (idx === -1) break;
      total += 1;
      pos = idx + keyword.length;
    }
  });
  return total;
}

function showHoverCard(target: HTMLElement, entity: HighlightEntity, chapterCount = 0): void {
  if (hoverShowTimer) window.clearTimeout(hoverShowTimer);
  // 延迟 220ms 显示，避免鼠标快速划过时闪烁
  hoverShowTimer = window.setTimeout(() => {
    const card = ensureHoverCard();
    const meta = ENTITY_TYPE_META[entity.type] || ENTITY_TYPE_META.character;
    const subLabel = entity.role || entity.category || entity.status;
    const desc = (entity.description || entity.rules || entity.personality || '').trim();
    const footerText = chapterCount > 0
      ? `本章出场 ${chapterCount} 次 · 点击查看全书出场记录与编辑`
      : '点击查看全书出场记录与编辑';
    card.innerHTML = `
      <div class="entity-hover-card-header">
        <span class="entity-hover-card-badge" style="background:${meta.color}">${meta.label}</span>
        ${subLabel ? `<span class="entity-hover-card-subtag"></span>` : ''}
        <span class="entity-hover-card-name"></span>
      </div>
      ${desc ? '<div class="entity-hover-card-desc"></div>' : ''}
      <div class="entity-hover-card-footer"></div>
    `;
    // 用 textContent 填充，避免实体名/描述中的 HTML 注入
    (card.querySelector('.entity-hover-card-name') as HTMLElement).textContent = entity.name;
    const subTagEl = card.querySelector('.entity-hover-card-subtag') as HTMLElement | null;
    if (subTagEl && subLabel) subTagEl.textContent = subLabel;
    const descEl = card.querySelector('.entity-hover-card-desc') as HTMLElement | null;
    if (descEl) descEl.textContent = desc.length > 140 ? `${desc.slice(0, 140)}…` : desc;
    (card.querySelector('.entity-hover-card-footer') as HTMLElement).textContent = footerText;

    const rect = target.getBoundingClientRect();
    card.style.display = 'block';
    // 先渲染再测量，做视口边界修正
    const cardRect = card.getBoundingClientRect();
    let left = rect.left;
    if (left + cardRect.width > window.innerWidth - 12) {
      left = window.innerWidth - cardRect.width - 12;
    }
    let top = rect.bottom + 6;
    if (top + cardRect.height > window.innerHeight - 12) {
      top = rect.top - cardRect.height - 6;
    }
    card.style.left = `${Math.max(12, left)}px`;
    card.style.top = `${Math.max(12, top)}px`;
  }, 220);
}

function hideHoverCard(): void {
  if (hoverShowTimer) {
    window.clearTimeout(hoverShowTimer);
    hoverShowTimer = null;
  }
  if (hoverCardEl) hoverCardEl.style.display = 'none';
}

// ============================================================
// 注入全局 CSS 样式（仅注入一次）
// ============================================================

let stylesInjected = false;

function injectStyles(): void {
  if (stylesInjected) return;
  stylesInjected = true;

  const styleEl = document.createElement('style');
  styleEl.setAttribute('data-entity-highlighter-styles', 'true');
  styleEl.textContent = `
    /* ---- Entity Highlighter: Character ---- */
    .entity-highlight.entity-character {
      border-bottom: 2px dashed var(--ds-accent);
      background: var(--ds-accent-bg);
      cursor: pointer;
      border-radius: 2px;
      padding: 0 1px;
      transition: background 0.15s ease;
    }
    .entity-highlight.entity-character:hover {
      background: var(--ds-primary-bg);
    }

    /* ---- Entity Highlighter: Foreshadow ---- */
    .entity-highlight.entity-foreshadow {
      border-bottom: 2px dashed var(--ds-error-500);
      background: var(--ds-error-bg);
      cursor: pointer;
      border-radius: 2px;
      padding: 0 1px;
      transition: background 0.15s ease;
    }
    .entity-highlight.entity-foreshadow:hover {
      background: var(--ds-error-bg);
    }

    /* ---- Entity Highlighter: World Rule ---- */
    .entity-highlight.entity-world {
      border-bottom: 2px dashed var(--ds-success);
      background: var(--ds-success-bg);
      cursor: pointer;
      border-radius: 2px;
      padding: 0 1px;
      transition: background 0.15s ease;
    }
    .entity-highlight.entity-world:hover {
      background: var(--ds-success-bg);
    }

    /* ---- Entity Highlighter: Causality ---- */
    .entity-highlight.entity-causality {
      border-bottom: 2px dashed var(--ds-info-500);
      background: var(--ds-info-bg);
      cursor: pointer;
      border-radius: 2px;
      padding: 0 1px;
      transition: background 0.15s ease;
    }
    .entity-highlight.entity-causality:hover {
      background: var(--ds-info-bg);
    }

    /* ---- Entity Hover Card ---- */
    .entity-hover-card {
      position: fixed;
      z-index: var(--ds-z-panel);
      max-width: 340px;
      min-width: 200px;
      background: var(--ds-surface-elevated);
      color: var(--ds-text-primary);
      border: 1px solid var(--ds-border);
      border-radius: var(--ds-radius-panel);
      box-shadow: var(--ds-edge-highlight), var(--ds-shadow-floating);
      backdrop-filter: blur(var(--ds-blur-md));
      -webkit-backdrop-filter: blur(var(--ds-blur-md));
      padding: 10px 12px;
      pointer-events: none;
      font-size: 13px;
      line-height: 1.6;
      animation: entityHoverFadeIn 0.14s ease-out;
    }
    @keyframes entityHoverFadeIn {
      from { opacity: 0; transform: translateY(-4px); }
      to { opacity: 1; transform: translateY(0); }
    }
    .entity-hover-card-header {
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .entity-hover-card-badge {
      display: inline-block;
      color: var(--ds-text-inverse);
      font-size: 11px;
      line-height: 1;
      padding: 3px 6px;
      border-radius: 4px;
      flex-shrink: 0;
    }
    .entity-hover-card-subtag {
      display: inline-block;
      font-size: 11px;
      line-height: 1;
      padding: 2px 6px;
      border-radius: 4px;
      background: var(--ds-surface-hover);
      color: var(--ds-text-secondary);
      flex-shrink: 0;
    }
    .entity-hover-card-name {
      font-weight: 600;
      font-size: 13px;
      color: var(--ds-text-primary);
    }
    .entity-hover-card-desc {
      margin-top: 6px;
      font-size: 12px;
      color: var(--ds-text-secondary);
      word-break: break-all;
    }
    .entity-hover-card-footer {
      margin-top: 8px;
      padding-top: 6px;
      border-top: 1px solid var(--ds-separator);
      font-size: 11px;
      color: var(--ds-text-tertiary);
    }
  `;
  document.head.appendChild(styleEl);
}

// ============================================================
// TipTap 命令类型声明
// ============================================================

declare module '@tiptap/core' {
  interface Commands<ReturnType> {
    entityHighlighter: {
      /** 全量替换实体列表并重建高亮 */
      setEntities: (entities: HighlightEntity[]) => ReturnType;
      /** 追加实体（如从选区新建设定后立即高亮） */
      addEntities: (entities: HighlightEntity[]) => ReturnType;
    };
  }
}

// ============================================================
// TipTap Extension
// ============================================================

export const EntityHighlighter = Extension.create<EntityHighlighterOptions>({
  name: 'entityHighlighter',

  addOptions() {
    return {
      entities: [],
      onEntityClick: undefined,
    };
  },

  onBeforeCreate() {
    injectStyles();
  },

  onDestroy() {
    hideHoverCard();
  },

  addProseMirrorPlugins() {
    const { entities: initialEntities, onEntityClick } = this.options;

    // 节流：文档频繁变化时避免每次全量重建 decorations（每实例独立）
    const THROTTLE_MS = 1000;
    let lastBuildTime = 0;

    return [
      new Plugin<EntityHighlighterState>({
        key: entityHighlighterPluginKey,
        state: {
          init(_, { doc }) {
            lastBuildTime = Date.now();
            return {
              entities: initialEntities,
              decorations: buildDecorations(doc, initialEntities),
            };
          },

          apply(tr, prev, _oldState, newState) {
            const meta = tr.getMeta(entityHighlighterPluginKey);

            // 通过 meta 更新实体列表（setEntities / addEntities 命令）
            if (meta?.setEntities) {
              const next: HighlightEntity[] = meta.setEntities;
              lastBuildTime = Date.now();
              return { entities: next, decorations: buildDecorations(newState.doc, next) };
            }
            if (meta?.addEntities) {
              const existing = new Set(prev.entities.map((e) => `${e.type}:${e.id}`));
              const appended = (meta.addEntities as HighlightEntity[]).filter(
                (e) => !existing.has(`${e.type}:${e.id}`),
              );
              const next = [...prev.entities, ...appended];
              lastBuildTime = Date.now();
              return { entities: next, decorations: buildDecorations(newState.doc, next) };
            }

            if (!tr.docChanged) {
              return { entities: prev.entities, decorations: prev.decorations.map(tr.mapping, tr.doc) };
            }

            // 文档变化：节流窗口内只做位置映射，窗口外全量重建
            const now = Date.now();
            if (now - lastBuildTime < THROTTLE_MS) {
              return { entities: prev.entities, decorations: prev.decorations.map(tr.mapping, tr.doc) };
            }
            lastBuildTime = now;
            return { entities: prev.entities, decorations: buildDecorations(newState.doc, prev.entities) };
          },
        },

        props: {
          // 将装饰集合附加到文档视图
          decorations(state) {
            return this.getState(state)?.decorations;
          },

          // 处理点击事件（从插件状态读取实体，避免闭包数据过期）
          handleClick(view, _pos, event) {
            hideHoverCard();
            const target = event.target as HTMLElement;

            // 向上查找最近的实体高亮元素
            const highlighted = target.closest('[data-entity-id]') as HTMLElement | null;

            if (highlighted && onEntityClick) {
              const entityId = highlighted.getAttribute('data-entity-id');
              const entityType = highlighted.getAttribute('data-entity-type') as HighlightEntity['type'];

              const pluginState = entityHighlighterPluginKey.getState(view.state);
              const entity = pluginState?.entities.find(
                (e) => e.id === entityId && e.type === entityType,
              );

              if (entity) {
                onEntityClick(entity);
                return true; // 表示事件已被处理
              }
            }

            return false;
          },

          // 悬停预览卡片（高亮片段与 @提及节点共用 data-entity-id 属性）
          handleDOMEvents: {
            mouseover(view, event) {
              const target = (event.target as HTMLElement).closest('[data-entity-id]') as HTMLElement | null;
              if (!target) return false;

              const entityId = target.getAttribute('data-entity-id');
              const entityType = target.getAttribute('data-entity-type') as HighlightEntity['type'];
              const pluginState = entityHighlighterPluginKey.getState(view.state);
              const entity = pluginState?.entities.find(
                (e) => e.id === entityId && e.type === entityType,
              );

              if (entity) {
                const count = countOccurrencesInDoc(view.state.doc, entity.name);
                showHoverCard(target, entity, count);
              } else if (entityId) {
                // 实体列表中找不到（如 @提及了已删除的设定），仅展示名称
                const fallbackName = target.getAttribute('data-entity-label') || target.textContent || entityId;
                const count = countOccurrencesInDoc(view.state.doc, fallbackName);
                showHoverCard(target, {
                  id: entityId,
                  name: fallbackName,
                  type: entityType || 'character',
                }, count);
              }
              return false;
            },
            mouseout(_view, event) {
              const target = (event.target as HTMLElement).closest('[data-entity-id]');
              if (target) hideHoverCard();
              return false;
            },
            mousedown() {
              hideHoverCard();
              return false;
            },
          },
        },
      }),
    ];
  },

  // 外部通过 editor 命令更新实体列表（走 meta，由插件 apply 统一重建装饰）
  addCommands() {
    return {
      setEntities:
        (newEntities: HighlightEntity[]) =>
        ({ tr, dispatch }) => {
          if (dispatch) {
            dispatch(tr.setMeta(entityHighlighterPluginKey, { setEntities: newEntities }));
          }
          return true;
        },
      addEntities:
        (newEntities: HighlightEntity[]) =>
        ({ tr, dispatch }) => {
          if (dispatch) {
            dispatch(tr.setMeta(entityHighlighterPluginKey, { addEntities: newEntities }));
          }
          return true;
        },
    };
  },
});
