import { Extension } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';

export interface TabooWordItem {
  id: string;
  word: string;
  severity?: 'high' | 'medium' | 'low';
  reason?: string;
  replacement?: string;
}

export interface TabooWordHighlighterOptions {
  words: TabooWordItem[];
  onReplace?: (from: number, to: number, replacement: string) => void;
  onRemoveWord?: (wordId: string) => void;
}

interface TabooWordState {
  words: TabooWordItem[];
  decorations: DecorationSet;
}

export const tabooWordPluginKey = new PluginKey<TabooWordState>('tabooWordHighlighter');

function getTabooClassName(severity?: string): string {
  if (severity === 'high') {
    return 'taboo-highlight taboo-severity-high';
  }
  return 'taboo-highlight taboo-severity-medium';
}

export function buildTabooDecorations(doc: any, words: TabooWordItem[]): DecorationSet {
  const decorations: Decoration[] = [];
  const validWords = words.filter((w) => w.word && w.word.trim().length >= 1);
  if (validWords.length === 0) {
    return DecorationSet.create(doc, []);
  }

  /* P1-4：合并交替正则单遍扫描（同 EntityHighlighter），长词在前优先匹配，
     不再「节点 × 词」逐个跑正则、也不产生重叠 decoration。 */
  const byWord = new Map<string, TabooWordItem>();
  for (const item of [...validWords].sort((a, b) => b.word.length - a.word.length)) {
    if (!byWord.has(item.word)) byWord.set(item.word, item);
  }
  const pattern = [...byWord.keys()]
    .map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
    .join('|');
  const regex = new RegExp(pattern, 'g');

  doc.descendants((node: any, pos: number) => {
    if (!node.isText) return;
    const text = node.text as string;
    regex.lastIndex = 0;
    let match: RegExpExecArray | null;
    while ((match = regex.exec(text)) !== null) {
      const item = byWord.get(match[0]);
      if (!item) continue;
      const from = pos + match.index;
      const to = from + match[0].length;
      decorations.push(
        Decoration.inline(from, to, {
          class: getTabooClassName(item.severity),
          'data-taboo-id': item.id,
          'data-taboo-word': item.word,
          'data-taboo-from': String(from),
          'data-taboo-to': String(to),
        } as any)
      );
    }
  });

  return DecorationSet.create(doc, decorations);
}

/** P1-4：文档变化后防抖重建高亮的等待时间 */
export const TABOO_HIGHLIGHT_DEBOUNCE_MS = 200;

// ================= 悬停提示卡单例 DOM =================
let tabooCardEl: HTMLDivElement | null = null;
let tabooShowTimer: number | null = null;

function ensureTabooCard(): HTMLDivElement {
  if (tabooCardEl) return tabooCardEl;
  const el = document.createElement('div');
  el.className = 'taboo-hover-card';
  el.style.display = 'none';
  document.body.appendChild(el);
  tabooCardEl = el;
  return el;
}

function hideTabooCard(): void {
  if (tabooShowTimer) {
    window.clearTimeout(tabooShowTimer);
    tabooShowTimer = null;
  }
  if (tabooCardEl) {
    tabooCardEl.style.display = 'none';
  }
}

function showTabooCard(
  target: HTMLElement,
  item: TabooWordItem,
  from: number,
  to: number,
  onReplace?: (from: number, to: number, replacement: string) => void,
  onRemoveWord?: (id: string) => void
): void {
  if (tabooShowTimer) window.clearTimeout(tabooShowTimer);

  tabooShowTimer = window.setTimeout(() => {
    const card = ensureTabooCard();
    const isHigh = item.severity === 'high';
    const tagBg = isHigh ? 'var(--ds-error)' : 'var(--ds-warning)';
    const tagText = isHigh ? '违禁避讳' : '慎用词汇';

    // 动态文本（词/原因/替换词）先用空占位，随后 textContent 填充——
    // 它们可能来自用户导入的避讳词表，直接进 innerHTML 会造成 HTML 注入（safe-anything P2）。
    card.innerHTML = `
      <div class="taboo-card-header">
        <span class="taboo-card-badge" style="background:${tagBg}">${tagText}</span>
        <span class="taboo-card-word"></span>
      </div>
      ${item.reason ? '<div class="taboo-card-reason"></div>' : ''}
      <div class="taboo-card-actions">
        ${item.replacement ? '<button class="taboo-card-btn taboo-card-replace-btn"></button>' : ''}
        <button class="taboo-card-btn taboo-card-remove-btn">移出避讳</button>
      </div>
    `;
    const wordEl = card.querySelector('.taboo-card-word') as HTMLElement | null;
    if (wordEl) wordEl.textContent = item.word;
    const reasonEl = card.querySelector('.taboo-card-reason') as HTMLElement | null;
    if (reasonEl) reasonEl.textContent = `原因：${item.reason}`;
    const replaceLabelEl = item.replacement
      ? (card.querySelector('.taboo-card-replace-btn') as HTMLElement | null)
      : null;
    if (replaceLabelEl) replaceLabelEl.textContent = `一键替换为「${item.replacement}」`;

    // 绑定交互按钮
    const replaceBtn = card.querySelector('.taboo-card-replace-btn') as HTMLButtonElement | null;
    if (replaceBtn && item.replacement && onReplace) {
      replaceBtn.onclick = (e) => {
        e.stopPropagation();
        onReplace(from, to, item.replacement!);
        hideTabooCard();
      };
    }

    const removeBtn = card.querySelector('.taboo-card-remove-btn') as HTMLButtonElement | null;
    if (removeBtn && onRemoveWord) {
      removeBtn.onclick = (e) => {
        e.stopPropagation();
        onRemoveWord(item.id);
        hideTabooCard();
      };
    }

    const rect = target.getBoundingClientRect();
    card.style.display = 'block';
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
  }, 200);
}

// ================= CSS 样式注入 =================
let tabooStylesInjected = false;

function injectTabooStyles(): void {
  if (tabooStylesInjected) return;
  tabooStylesInjected = true;

  const styleEl = document.createElement('style');
  styleEl.setAttribute('data-taboo-highlighter-styles', 'true');
  styleEl.textContent = `
    .taboo-highlight.taboo-severity-high {
      border-bottom: 2px wavy var(--ds-error);
      background: var(--ds-error-bg, transparent);
      cursor: pointer;
      border-radius: 2px;
      padding: 0 1px;
    }
    .taboo-highlight.taboo-severity-medium {
      border-bottom: 2px dashed var(--ds-warning);
      background: var(--ds-warning-bg, transparent);
      cursor: pointer;
      border-radius: 2px;
      padding: 0 1px;
    }
    .taboo-hover-card {
      position: fixed;
      z-index: var(--ds-z-panel, 1003);
      max-width: 320px;
      background: var(--ds-card-bg);
      color: var(--ds-text-primary);
      border: 1px solid var(--ds-border);
      border-radius: 8px;
      box-shadow: var(--ds-shadow-popover, none);
      padding: 8px 12px;
      font-size: 12px;
      line-height: 1.5;
      animation: tabooCardFadeIn 0.15s ease-out;
    }
    @keyframes tabooCardFadeIn {
      from { opacity: 0; transform: translateY(-4px); }
      to { opacity: 1; transform: translateY(0); }
    }
    .taboo-card-header {
      display: flex;
      align-items: center;
      gap: 6px;
      margin-bottom: 4px;
    }
    .taboo-card-badge {
      font-size: 10px;
      color: var(--ds-text-inverse);
      padding: 1px 5px;
      border-radius: 3px;
      font-weight: 500;
    }
    .taboo-card-word {
      font-weight: 600;
      font-size: 13px;
    }
    .taboo-card-reason {
      color: var(--ds-text-secondary);
      margin-bottom: 6px;
    }
    .taboo-card-actions {
      display: flex;
      gap: 6px;
      align-items: center;
    }
    .taboo-card-btn {
      background: var(--ds-hover-bg, transparent);
      border: 1px solid var(--ds-border);
      color: var(--ds-text-primary, inherit);
      border-radius: 4px;
      padding: 2px 8px;
      font-size: 11px;
      cursor: pointer;
      transition: background 0.1s;
    }
    .taboo-card-btn:hover {
      background: var(--ds-hover-bg, transparent);
      color: var(--ds-accent, currentColor);
    }
  `;
  document.head.appendChild(styleEl);
}

declare module '@tiptap/core' {
  interface Commands<ReturnType> {
    tabooWordHighlighter: {
      setTabooWords: (words: TabooWordItem[]) => ReturnType;
      addTabooWords: (words: TabooWordItem[]) => ReturnType;
    };
  }
}

export const TabooWordHighlighter = Extension.create<TabooWordHighlighterOptions>({
  name: 'tabooWordHighlighter',

  addOptions() {
    return {
      words: [],
      onReplace: undefined,
      onRemoveWord: undefined,
    };
  },

  onBeforeCreate() {
    injectTabooStyles();
  },

  onDestroy() {
    hideTabooCard();
  },

  addProseMirrorPlugins() {
    const { words: initialWords, onReplace, onRemoveWord } = this.options;
    // P1-4 防抖重建（同 EntityHighlighter）：打字只映射，停手 200ms 扫一次
    let rebuildTimer: ReturnType<typeof setTimeout> | null = null;

    return [
      new Plugin<TabooWordState>({
        key: tabooWordPluginKey,
        state: {
          init(_, { doc }) {
            return {
              words: initialWords,
              decorations: buildTabooDecorations(doc, initialWords),
            };
          },
          apply(tr, prev, _oldState, newState) {
            const meta = tr.getMeta(tabooWordPluginKey);
            if (meta?.setTabooWords) {
              const next: TabooWordItem[] = meta.setTabooWords;
              return { words: next, decorations: buildTabooDecorations(newState.doc, next) };
            }
            if (meta?.rebuild) {
              return { words: prev.words, decorations: buildTabooDecorations(newState.doc, prev.words) };
            }
            if (meta?.addTabooWords) {
              const existing = new Set(prev.words.map((w) => w.word));
              const appended = (meta.addTabooWords as TabooWordItem[]).filter(
                (w) => !existing.has(w.word)
              );
              const next = [...prev.words, ...appended];
              return { words: next, decorations: buildTabooDecorations(newState.doc, next) };
            }

            // 文档变化：只映射位置；全量重建由 view() 防抖调度
            return {
              words: prev.words,
              decorations: prev.decorations.map(tr.mapping, tr.doc),
            };
          },
        },
        view() {
          return {
            update(view, prevState) {
              if (view.state.doc === prevState.doc) return;
              if (rebuildTimer) clearTimeout(rebuildTimer);
              rebuildTimer = setTimeout(() => {
                rebuildTimer = null;
                view.dispatch(view.state.tr.setMeta(tabooWordPluginKey, { rebuild: true }));
              }, TABOO_HIGHLIGHT_DEBOUNCE_MS);
            },
            destroy() {
              if (rebuildTimer) clearTimeout(rebuildTimer);
              rebuildTimer = null;
            },
          };
        },
        props: {
          decorations(state) {
            return this.getState(state)?.decorations;
          },
          handleDOMEvents: {
            mouseover(view, event) {
              const target = (event.target as HTMLElement).closest('.taboo-highlight') as HTMLElement | null;
              if (!target) return false;

              const word = target.getAttribute('data-taboo-word');
              const from = Number(target.getAttribute('data-taboo-from') || '0');
              const to = Number(target.getAttribute('data-taboo-to') || '0');
              const pluginState = tabooWordPluginKey.getState(view.state);
              const item = pluginState?.words.find((w) => w.word === word);

              if (item) {
                showTabooCard(target, item, from, to, onReplace, onRemoveWord);
              }
              return false;
            },
            mouseout(_view, event) {
              const target = (event.target as HTMLElement).closest('.taboo-highlight');
              const related = (event as MouseEvent).relatedTarget as HTMLElement | null;
              if (target && !related?.closest('.taboo-hover-card')) {
                hideTabooCard();
              }
              return false;
            },
            mousedown() {
              hideTabooCard();
              return false;
            },
          },
        },
      }),
    ];
  },

  addCommands() {
    return {
      setTabooWords:
        (newWords: TabooWordItem[]) =>
        ({ tr, dispatch }) => {
          if (dispatch) {
            dispatch(tr.setMeta(tabooWordPluginKey, { setTabooWords: newWords }));
          }
          return true;
        },
      addTabooWords:
        (newWords: TabooWordItem[]) =>
        ({ tr, dispatch }) => {
          if (dispatch) {
            dispatch(tr.setMeta(tabooWordPluginKey, { addTabooWords: newWords }));
          }
          return true;
        },
    };
  },
});
