/**
 * 小说正文智能一键排版引擎
 * 针对网文创作常见标点、段首缩进进行规范化，
 * 同时智能保护数字（3.14）、千分位（1,000）、时间（12:30）、网址（https://...）不被误伤。
 *
 * 2026-12-21 全查修复：
 * - 半角标点只在中文语境（相邻汉字/中文标点）才转全角，英文句子、代码
 *   里的逗号分号不再被误伤；
 * - 网址不再贪婪吞掉后面紧跟的中文，邮箱、版本号一并保护；
 * - 中文语境的直引号/半角括号转中文引号/全角括号，标点前后的多余
 *   空格清掉；？？！！这类强调标点保留个数与顺序，不再压成一个；
 * - paragraphs 返回未转义原文（转义只进 html），调用方比对不再误判。
 */

export interface FormatNovelResult {
  paragraphs: string[];
  html: string;
}

const CJK_RE = /[\u3400-\u9fff\uf900-\ufaff]/;
const CN_PUNCT_RE = /[，。；：？！、""''（）《》【】…—]/;

const HALF_TO_FULL: Record<string, string> = {
  ',': '，',
  ';': '；',
  ':': '：',
  '?': '？',
  '!': '！',
};

function normalizePunctuation(text: string): string {
  let out = text;
  // 省略号：中文语境的两个以上英文句点转 ……，英文语境保留
  out = out.replace(/\.{2,}/g, (match, offset: number, whole: string) => {
    const prev = whole[offset - 1] || '';
    const next = whole[offset + match.length] || '';
    return CJK_RE.test(prev) || CJK_RE.test(next) || CN_PUNCT_RE.test(prev) || CN_PUNCT_RE.test(next)
      ? '……'
      : match;
  });
  // ?!？？！！等连续标点整串判语境，避免后一个因前邻是半角而漏转；保留个数与顺序
  out = out.replace(/[?!]{2,}/g, (match, offset: number, whole: string) => {
    const prev = whole[offset - 1] || '';
    const next = whole[offset + match.length] || '';
    const cn = CJK_RE.test(prev) || CJK_RE.test(next) || CN_PUNCT_RE.test(prev) || CN_PUNCT_RE.test(next);
    return cn ? match.split('').map((c) => HALF_TO_FULL[c]).join('') : match;
  });
  // 半角标点：只在中文语境转全角（英文/代码/数字列表不误伤）
  out = out.replace(/[,;:?!]/g, (match, offset: number, whole: string) => {
    const prev = whole[offset - 1] || '';
    const next = whole[offset + 1] || '';
    const cnContext =
      CJK_RE.test(prev) || CJK_RE.test(next) || CN_PUNCT_RE.test(prev) || CN_PUNCT_RE.test(next);
    return cnContext ? HALF_TO_FULL[match] : match;
  });
  // 中文语境直引号/半角括号转中文样式（纯英文引用不动）
  out = out.replace(/"([^"\n]*[\u3400-\u9fff][^"\n]*)"/g, '“$1”');
  out = out.replace(/\(([^()\n]*[\u3400-\u9fff][^()\n]*)\)/g, '（$1）');
  // 标点前多余空格、中文标点后接汉字前的多余空格
  out = out.replace(/[ \t\u3000]+([，。；：？！、）】》”’])/g, '$1');
  out = out.replace(/([，。；：？！、（【《“‘])[ \t\u3000]+(?=[\u3400-\u9fff“‘（【《])/g, '$1');
  return out;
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

    // 1. 保护机制：提取并用占位符替换需要保护的文本。
    // 占位符基串先避开原文已有内容，防撞车误还原。
    let tokenBase = '\uE000__TOK_';
    while (trimmed.includes(tokenBase)) tokenBase = `\uE000${tokenBase}`;
    const tokens: string[] = [];
    const saveToken = (val: string): string => {
      const placeholder = `${tokenBase}${tokens.length}__\uE001`;
      tokens.push(val);
      return placeholder;
    };

    // 1.1 保护 URL：不吞紧跟的中文与中文标点，尾部英文标点留在外面
    trimmed = trimmed.replace(
      /https?:\/\/[^\s\u3400-\u9fff，。；：？！、""''（）【】《》]+/g,
      (match) => {
        const trailing = match.match(/[.,;:!?)\]]+$/)?.[0] || '';
        const core = trailing ? match.slice(0, -trailing.length) : match;
        return saveToken(core) + trailing;
      },
    );

    // 1.2 保护邮箱
    trimmed = trimmed.replace(/[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g, (match) => saveToken(match));

    // 1.3 保护时间格式（例如 12:30, 08:45:00）
    trimmed = trimmed.replace(/\b\d{1,2}:\d{2}(?::\d{2})?\b/g, (match) => saveToken(match));

    // 1.4 保护数字千分位（例如 1,000,000）
    trimmed = trimmed.replace(/\b\d{1,3}(?:,\d{3})+\b/g, (match) => saveToken(match));

    // 1.5 保护小数与版本号（例如 3.14, 0.05, 1.0.71）
    trimmed = trimmed.replace(/\b\d+(?:\.\d+)+\b/g, (match) => saveToken(match));

    // 2. 中文语境标点规范化
    trimmed = normalizePunctuation(trimmed);

    // 3. 还原保护的原始数据
    for (let i = 0; i < tokens.length; i++) {
      trimmed = trimmed.split(`${tokenBase}${i}__\uE001`).join(tokens[i]);
    }

    formattedParagraphs.push(trimmed);
  }

  // 4. HTML 安全转义只进 html：防止尖括号被 ProseMirror 误认作标签吞字；
  // paragraphs 保持原文，供调用方逐段比对与计数。
  const escapeHtml = (s: string) =>
    s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const html = formattedParagraphs.map((p) => `<p>${escapeHtml(p)}</p>`).join('');
  return {
    paragraphs: formattedParagraphs,
    html,
  };
}

/** 保格式档（B4）：只规划删除区间——顶层空段、段首/段尾空白。
 *  不重建文档、不碰 marks（加粗/斜体/对齐/列表/高亮全保留），
 *  调用方按区间从后往前在同一 ProseMirror 事务里删除，可一键撤销。 */
export interface KeepFormatRange { from: number; to: number }

export interface KeepFormatPlan {
  ranges: KeepFormatRange[];
  /** 含图片/提及等特殊节点、段首尾空白没敢动的段数（调用方须明示，不静默） */
  skippedAtomParagraphs: number;
}

interface PmNodeLike {
  isTextblock?: boolean;
  textContent: string;
  nodeSize: number;
  childCount?: number;
  content?: { size: number };
  descendants: (fn: (node: PmNodeLike, pos: number, parent: PmNodeLike | null) => boolean | void) => void;
}

export function planKeepFormatCleanupDetailed(doc: PmNodeLike): KeepFormatPlan {
  const ranges: KeepFormatRange[] = [];
  let skippedAtomParagraphs = 0;
  const topLevelCount = doc.childCount ?? 0;
  let deletedTopLevel = 0;
  doc.descendants((node, pos, parent) => {
    if (!node.isTextblock) return true;
    const text = node.textContent || '';
    if (!text.trim()) {
      // 只删顶层空段（列表项里的空段删掉会拆列表结构）；全空时至少留一段
      if (parent === doc && topLevelCount - deletedTopLevel > 1) {
        deletedTopLevel += 1;
        ranges.push({ from: pos, to: pos + node.nodeSize });
      }
      return false;
    }
    const leading = text.match(/^[\s\u3000\t]+/)?.[0].length ?? 0;
    const trailing = text.match(/[\s\u3000\t]+$/)?.[0].length ?? 0;
    // 含 hardBreak/提及等 inline atom 时 textContent 长度与 PM 位置不对齐，
    // 跳过该段防误删，但计数上报，调用方明示而不是假报已整理干净。
    if (node.content && node.content.size !== text.length) {
      if (leading > 0 || trailing > 0) skippedAtomParagraphs += 1;
      return false;
    }
    if (leading > 0) ranges.push({ from: pos + 1, to: pos + 1 + leading });
    if (trailing > 0 && leading + trailing < text.length) {
      ranges.push({ from: pos + 1 + text.length - trailing, to: pos + 1 + text.length });
    }
    return false;
  });
  return { ranges: ranges.sort((a, b) => b.from - a.from), skippedAtomParagraphs };
}

export function planKeepFormatCleanup(doc: PmNodeLike): KeepFormatRange[] {
  return planKeepFormatCleanupDetailed(doc).ranges;
}
