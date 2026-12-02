/**
 * 一键排版 - P0-004
 * 复用后端 content_cleaner 的“压缩多余空行”与 OpenWrite 一键排版机制,
 * 最小实现: 仅做排版, 不做广告过滤/质量评分
 */

export interface FormatResult {
  formatted: string;
  changes: number;
}

export function formatOneClick(text: string): FormatResult {
  if (!text) return { formatted: '', changes: 0 };
  const original = text;
  // 归一化换行
  let out = text.replace(/\r\n/g, '\n');
  // 去除行尾空白
  out = out.split('\n').map(l => l.replace(/[ \t]+$/g, '').trimEnd()).join('\n');
  // 去除首尾空白行
  out = out.trim();
  // 压缩多余空行 3+ -> 2 (保留段落间隔)
  out = out.replace(/\n{3,}/g, '\n\n');
  // 全角空格归一 (OpenWrite风格: 段首缩进由CSS控制, 文本中去除\u3000)
  out = out.replace(/\u3000/g, '');
  // 中文标点前后多余空格清理 (简单)
  out = out.replace(/ +([，。！？；：）】》])/g, '$1');
  out = out.replace(/([（【《“‘]) +/g, '$1');
  let changes = 0;
  if (out !== original) {
    // 粗略统计变更行数
    const origLines = original.split('\n');
    const newLines = out.split('\n');
    changes = Math.abs(origLines.length - newLines.length) + (original.length !== out.length ? 1 : 0);
  }
  return { formatted: out, changes };
}
