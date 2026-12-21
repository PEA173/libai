/**
 * chapterEditorHelpers.ts — 章节编辑器辅助工具集
 */

/* ---------- 面板状态持久化（P1-003） ----------
   记住作者的 AI 成文工作台宽度，下次进入编辑器原样恢复。
   localStorage 在隐私模式 / 禁用 Cookie 下可能抛异常，读写一律静默降级。
   左侧目录的折叠键 p1_panel_leftCollapsed 已废弃：目录改由壳侧栏承载，
   折叠真相只剩 useLayoutStore.sideBarCollapsed 一个。 */
export const P1_PANEL_AI_WIDTH_KEY = 'p1_panel_aiWidth';
/* 左栏（章节目录/作品资料）宽度：与右栏一样拖拽调宽、记住用户拖的宽度 */
export const P1_PANEL_LEFT_WIDTH_KEY = 'p1_panel_leftWidth';

export function readP1Number(key: string, fallback: number): number {
  try {
    const raw = window.localStorage.getItem(key);
    if (raw === null) return fallback;
    const n = Number(raw);
    return Number.isFinite(n) ? n : fallback;
  } catch (e) {
    console.warn('[ChapterEditor] read localStorage key failed:', e);
    return fallback;
  }
}

export function writeP1(key: string, value: boolean | number): void {
  try {
    window.localStorage.setItem(key, String(value));
  } catch (e) {
    console.warn('[ChapterEditor] write localStorage key failed:', e);
  }
}

/**
 * 智能构建章节正文上下文（解除 2000 字硬截断）
 * - ≤ maxChars 时传递全文
 * - > maxChars 时采用开篇（1500字）+ 光标写作焦点（前后各600字）+ 最新进展（末尾700字）的三段加权拼接
 */
export function buildSmartChapterContext(editor: any, maxChars = 4000): string {
  const fullText = editor?.getText() || '';
  const totalLen = fullText.length;
  if (totalLen <= maxChars) {
    return fullText;
  }

  let cursorPos = 0;
  try {
    cursorPos = editor?.state?.selection?.from ?? 0;
  } catch (e) {
    console.warn('[ChapterEditor] get cursor position failed:', e);
    cursorPos = 0;
  }

  // 批3C：段长随 maxChars 缩放——此前对话链固定 4000、用户在上下文关联里
  // 设的字数只对直写链生效；小档位时三段之和不得超过 maxChars。
  const scale = Math.min(1, maxChars / 3400);
  const headLen = Math.max(200, Math.floor(1500 * scale));
  const tailLen = Math.max(100, Math.floor(700 * scale));
  const focusRadius = Math.max(100, Math.floor(600 * scale));

  const headPart = fullText.slice(0, headLen);
  const tailPart = fullText.slice(Math.max(0, totalLen - tailLen));

  const focusStart = Math.max(0, cursorPos - focusRadius);
  const focusEnd = Math.min(totalLen, cursorPos + focusRadius);

  if (focusEnd <= headLen || focusStart >= totalLen - tailLen) {
    const omitted = totalLen - headLen - tailLen;
    return `【章节正文共 ${totalLen} 字，已智能保留开篇与最新进展】：\n` +
      `--- 开篇背景（前 ${headLen} 字）---\n${headPart}\n\n` +
      `... [此处省略中间 ${omitted > 0 ? omitted : 0} 字剧情] ...\n\n` +
      `--- 章节最新进展（末尾 ${tailLen} 字）---\n${tailPart}`;
  }

  const focusPart = fullText.slice(focusStart, focusEnd);
  return `【章节正文共 ${totalLen} 字，已按写作焦点智能选取关键上下文】：\n` +
    `--- 开篇背景（前 ${headLen} 字）---\n${headPart}\n\n` +
    `... [此处省略剧情] ...\n\n` +
    `--- 当前写作焦点（光标前后局部）---\n${focusPart}\n\n` +
    `... [此处省略剧情] ...\n\n` +
    `--- 章节最新进展（末尾 ${tailLen} 字）---\n${tailPart}`;
}
