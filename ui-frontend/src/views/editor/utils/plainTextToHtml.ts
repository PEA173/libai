/**
 * 纯文本 → TipTap HTML（与 ChapterEditor 原内联实现等价，供增强链路共享）。
 * 保留段落结构；\\u3000 全角缩进由 CSS text-indent 统一控制。
 */
export function plainTextToHtml(text: string): string {
  if (!text) return '';
  // 如果已经是 HTML（包含 <p> 或 <br> 标签），直接返回
  if (/<p[\s>]|<br[\s/>]/.test(text)) return text;
  const cleaned = text.replace(/\u3000/g, '');
  const escaped = cleaned
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  const paragraphs = escaped.split(/\r?\n/).filter((p) => p.trim().length > 0);
  if (paragraphs.length === 0) return '<p></p>';
  return paragraphs.map((p) => `<p>${p}</p>`).join('');
}