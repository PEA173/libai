/**
 * pageTranslator.ts — 内置浏览器网页原地替换 / 双语对照翻译脚本生成器
 *
 * 在桌面端 <webview> 中通过 executeJavaScript 直接在目标网页 DOM 内部：
 * 1. collect：按可视区优先顺序采集外文文本节点（不破坏按钮、图标、链接与事件监听）
 * 2. apply：支持「原地替换 (replace)」与「双语对照 (bilingual)」两种渲染模式
 * 3. restore：一键无损恢复网页原始文本并移除双语对照节点
 */

export type PageTranslateMode = 'replace' | 'bilingual';

export interface TranslatableDomItem {
  id: number;
  text: string;
}

export interface TranslatedDomItem extends TranslatableDomItem {
  translated: string;
}

/** 生成采集当前网页待翻译文本节点的脚本（优先采集当前可视区及附近节点） */
export function buildCollectTranslatableNodesScript(maxNodes = 60): string {
  return `(() => {
    const SKIP = new Set(['SCRIPT','STYLE','NOSCRIPT','CODE','PRE','KBD','SAMP','VAR','SVG','MATH','TEXTAREA','INPUT','SELECT','OPTION']);
    const w = window.__lizuiTxNodes || (window.__lizuiTxNodes = []);
    const out = [];
    const root = document.body || document.documentElement;
    if (!root) return [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const parent = node.parentElement;
      if (!parent || SKIP.has(parent.tagName)) continue;
      if (parent.closest('code,pre,script,style,svg,[translate="no"],.notranslate,[data-lizui-bilingual]')) continue;
      let id = w.findIndex((entry) => entry && entry.node === node);
      const raw = id >= 0 ? w[id].original : (node.nodeValue || '');
      const text = raw.replace(/\\s+/g, ' ').trim();
      if (text.length < 2 || text.length > 900) continue;
      if (!/[A-Za-z\\u00C0-\\u024F\\u0400-\\u04FF\\u3040-\\u30FF\\uAC00-\\uD7AF]{2,}/.test(text)) continue;
      const rect = parent.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) continue;
      if (id < 0) {
        id = w.length;
        w.push({ node, original: raw, text });
      }
      const inView = rect.bottom >= -80 && rect.top <= (window.innerHeight || 900) * 2.2;
      out.push({ id, text: w[id].text, inView, top: rect.top });
    }
    out.sort((a, b) => (a.inView === b.inView ? a.top - b.top : a.inView ? -1 : 1));
    return out.slice(0, ${Math.max(1, Math.min(120, maxNodes))}).map(({ id, text }) => ({ id, text }));
  })()`;
}

/** 生成将译文应用到网页 DOM 的脚本（支持 replace 原地替换 / bilingual 双语对照） */
export function buildApplyTranslationsScript(
  items: TranslatedDomItem[],
  mode: PageTranslateMode,
): string {
  const serializedItems = JSON.stringify(items);
  const serializedMode = JSON.stringify(mode);
  return `(() => {
    const items = ${serializedItems};
    const mode = ${serializedMode};
    const w = window.__lizuiTxNodes || [];
    document.querySelectorAll('[data-lizui-bilingual="1"]').forEach((el) => el.remove());
    for (const entry of w) {
      if (entry && entry.node && typeof entry.original === 'string') {
        entry.node.nodeValue = entry.original;
      }
    }
    let count = 0;
    const BLOCK_TAGS = new Set(['P','H1','H2','H3','H4','H5','H6','LI','BLOCKQUOTE','DD','DT','FIGCAPTION','TD','TH']);
    for (const item of items) {
      const entry = w[item.id];
      if (!entry || !entry.node || !item.translated || item.translated === entry.text) continue;
      if (mode === 'bilingual') {
        const parent = entry.node.parentElement;
        const tag = parent ? parent.tagName : '';
        if (parent && BLOCK_TAGS.has(tag)) {
          const badge = document.createElement('span');
          badge.setAttribute('data-lizui-bilingual', '1');
          badge.textContent = item.translated;
          badge.style.cssText = 'display:block;margin-top:3px;font-size:0.92em;opacity:0.86;font-weight:normal;line-height:1.45;';
          parent.appendChild(badge);
        } else {
          entry.node.nodeValue = entry.text + ' · ' + item.translated;
        }
      } else {
        const trimmedOrig = entry.original.trim();
        entry.node.nodeValue = trimmedOrig ? entry.original.replace(trimmedOrig, item.translated) : item.translated;
      }
      count++;
    }
    return count;
  })()`;
}

/** 生成还原网页原文的脚本 */
export function buildRestoreTranslationsScript(): string {
  return `(() => {
    const w = window.__lizuiTxNodes || [];
    document.querySelectorAll('[data-lizui-bilingual="1"]').forEach((el) => el.remove());
    let count = 0;
    for (const entry of w) {
      if (entry && entry.node && typeof entry.original === 'string') {
        entry.node.nodeValue = entry.original;
        count++;
      }
    }
    return count;
  })()`;
}
