/**
 * textCount - 孵化中心字数统计工具（方案七/九：硬限制）
 *
 * - 书名：每个字符 = 1 字（中文/英文字母/数字/标点），书名号《》不计入；
 * - 简介：每个字符 = 1 字，最大 500。
 */

/** 书名有效字数（书名号《》不计入） */
export function countTitleChars(text: string): number {
  return text.replace(/[《》]/g, '').length;
}

/** 按书名规则截断：去掉超出的字符（保留书名号，超过 15 字禁止继续输入） */
export function truncateTitle(text: string, max = 15): string {
  let out = '';
  for (const ch of text) {
    if (ch === '《' || ch === '》' || countTitleChars(out + ch) <= max) {
      out += ch;
    }
  }
  return out;
}

/** 通用字数（简介等） */
export function countChars(text: string): number {
  return text.length;
}
