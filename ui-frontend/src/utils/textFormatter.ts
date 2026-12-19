/**
 * 小说正文智能一键排版引擎
 * 针对网文创作常见标点、段首缩进进行规范化，
 * 同时智能保护数字（3.14）、千分位（1,000）、时间（12:30）、网址（https://...）不被误伤。
 */

export interface FormatNovelResult {
  paragraphs: string[];
  html: string;
}

export function smartFormatNovelContent(rawText: string): FormatNovelResult {
  if (!rawText || !rawText.trim()) {
    return { paragraphs: [], html: '' };
  }

  const lines = rawText.split(/\r?\n/);
  const formattedParagraphs: string[] = [];

  for (const line of lines) {
    let trimmed = line.trim();
    if (!trimmed) continue;

    // 剔除段首原有的各种半角或全角空格与制表符
    trimmed = trimmed.replace(/^[\s\u3000\t]+/, '');
    if (!trimmed) continue;

    // 1. 保护机制：提取并用不可见占位符替换需要保护的文本
    const tokens: string[] = [];
    const saveToken = (val: string): string => {
      const placeholder = `\uE000__TOK_${tokens.length}__\uE001`;
      tokens.push(val);
      return placeholder;
    };

    // 1.1 保护 URL
    trimmed = trimmed.replace(/https?:\/\/[^\s]+/g, (match) => saveToken(match));

    // 1.2 保护时间格式（例如 12:30, 08:45:00）
    trimmed = trimmed.replace(/\b\d{1,2}:\d{2}(?::\d{2})?\b/g, (match) => saveToken(match));

    // 1.3 保护数字千分位（例如 1,000,000）
    trimmed = trimmed.replace(/\b\d{1,3}(?:,\d{3})+\b/g, (match) => saveToken(match));

    // 1.4 保护浮点数与小数（例如 3.14, 0.05, 99.9%）
    trimmed = trimmed.replace(/\b\d+\.\d+\b/g, (match) => saveToken(match));

    // 2. 中文语境标点规范化
    trimmed = trimmed
      .replace(/,/g, '，')
      .replace(/;/g, '；')
      .replace(/:/g, '：')
      .replace(/\?/g, '？')
      .replace(/!/g, '！')
      .replace(/\.{3,}/g, '……')
      .replace(/？{2,}/g, '？')
      .replace(/！{2,}/g, '！')
      .replace(/？！|！？/g, '！？');

    // 3. 还原保护的原始数据
    for (let i = 0; i < tokens.length; i++) {
      const placeholder = `\uE000__TOK_${i}__\uE001`;
      trimmed = trimmed.replace(placeholder, tokens[i]);
    }

    // 4. HTML 安全转义：防止尖括号（如书名号、不等号）被 ProseMirror 误认作未知标签而吞噬丢字
    const escaped = trimmed
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');

    formattedParagraphs.push(escaped);
  }

  const html = formattedParagraphs.map((p) => `<p>${p}</p>`).join('');
  return {
    paragraphs: formattedParagraphs,
    html,
  };
}

/** 保格式档（B4）：只规划删除区间——顶层空段、段首/段尾空白。
 *  不重建文档、不碰 marks（加粗/斜体/对齐/列表/高亮全保留），
 *  调用方按区间从后往前在同一 ProseMirror 事务里删除，可一键撤销。 */
export interface KeepFormatRange { from: number; to: number }

interface PmNodeLike {
  isTextblock?: boolean;
  textContent: string;
  nodeSize: number;
  childCount?: number;
  content?: { size: number };
  descendants: (fn: (node: PmNodeLike, pos: number, parent: PmNodeLike | null) => boolean | void) => void;
}

export function planKeepFormatCleanup(doc: PmNodeLike): KeepFormatRange[] {
  const ranges: KeepFormatRange[] = [];
  const topLevelCount = doc.childCount ?? 0;
  let keptTopLevel = 0;
  let deletedTopLevel = 0;
  doc.descendants((node, pos, parent) => {
    if (!node.isTextblock) return true;
    const text = node.textContent || '';
    if (!text.trim()) {
      // 只删顶层空段（列表项里的空段删掉会拆列表结构）；全空时至少留一段
      if (parent === doc && topLevelCount - deletedTopLevel > 1) {
        deletedTopLevel += 1;
        ranges.push({ from: pos, to: pos + node.nodeSize });
      } else {
        keptTopLevel += 1;
      }
      return false;
    }
    keptTopLevel += 1;
    // 含 hardBreak 等 inline atom 时 textContent 长度与 PM 位置不对齐，跳过该段防误删
    if (node.content && node.content.size !== text.length) return false;
    const leading = text.match(/^[\s\u3000\t]+/)?.[0].length ?? 0;
    const trailing = text.match(/[\s\u3000\t]+$/)?.[0].length ?? 0;
    if (leading > 0) ranges.push({ from: pos + 1, to: pos + 1 + leading });
    if (trailing > 0 && leading + trailing < text.length) {
      ranges.push({ from: pos + 1 + text.length - trailing, to: pos + 1 + text.length });
    }
    return false;
  });
  void keptTopLevel;
  return ranges.sort((a, b) => b.from - a.from);
}
