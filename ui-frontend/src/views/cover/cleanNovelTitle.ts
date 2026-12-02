/**
 * cleanNovelTitle —— 书名输入框「自动带出」时的清洗（T-266 追加）
 *
 * 现场：作品名在书架里常带一截署名尾巴，自动带出后书名框里是整串
 * 「《不懂别乱说，我这不是杂灵根》 作者：木…」，而封面上只能印书名。
 *
 * 只做三件事，绝不扩大：
 *  1. 删书名号符号本身（《》〈〉「」『』【】），里面的字一个不动；
 *  2. 从署名尾巴处截断（作者：/作者:/空格+著/文/斜杠/「 - 」这类分隔符之后）；
 *  3. 收掉首尾空白与全角空格，连续空格压成一个。
 *
 * 明确不清洗的东西：顿号、问号、感叹号、非书名号的括号与括号内正文——
 * 「《谁把我的修仙游戏玩出键扣了？》」洗完必须一字不差。
 *
 * 清洗成空（例如作品名只有一对书名号）时回退成原始作品名，绝不返回空串
 * 让书名框变成空白。
 */

/** 书名号家族：成对出现时删两个；只剩单边残留时也照样删掉 */
const TITLE_MARKS = /[《》〈〉「」『』【】]/g;

/**
 * 署名尾巴的起点。命中即从该处往右全部丢弃，取所有命中里最靠左的一个。
 *
 * 「著」要求前置空白（`书名 著` 这种署名排法），否则「著名」「显著」这类
 * 书名用字会被误截——那属于「过度清洗」。
 * 分隔符要求「分隔符 + 空白」（`- Y`），不要求两侧都有空格：
 * 《X》- Y 去掉书名号后是 `X- Y`，右侧那半空格就是唯一证据；
 * 而 `冰与火-第一部` 没空格，照原样留下。
 */
const AUTHOR_TAIL_PATTERNS: RegExp[] = [
  /作者\s*[:：]/,
  /\s著/,
  /文\s*\/\s*/,
  /\//,
  /\s[-–—_|]\s/,
  /[-–—_|]\s/,
];

/** 截断后可能留下「（」「- 」「_」这类空壳，收掉；不碰书名正文里的顿号/问号/括号 */
const DANGLING_TAIL = /[\s\u3000（(【\[「『\-–—_|·/]+$/;

export function cleanNovelTitle(raw: string): string {
  const original = typeof raw === 'string' ? raw : '';
  const stripped = original.replace(TITLE_MARKS, '');

  let cut = stripped.length;
  for (const pattern of AUTHOR_TAIL_PATTERNS) {
    const hit = pattern.exec(stripped);
    if (hit && hit.index < cut) cut = hit.index;
  }

  const cleaned = stripped
    .slice(0, cut)
    .replace(DANGLING_TAIL, '')
    .replace(/[\s\u3000]+/g, ' ')
    .trim();

  return cleaned || original;
}
