export interface BookSegment {
  title: string;
  text: string;
}

const CHAPTER_RE = /^\s*(第[0-9零一二三四五六七八九十百千万两]+[章节回卷部篇][^\n]{0,40}|序章|楔子|引子|尾声|后记|番外[^\n]{0,30})\s*$/;

/**
 * 按章节边界把整本书切成段落。
 *
 * 关键约束：
 * - 不在固定字数（如 50 万）处硬切；一章不会被腰斩。
 * - 优先把连续章节打包到约 targetChars 的段；如果单章本身超过 targetChars，
 *   才退化为按空行/段落边界切（仍尽量不切在句子中间）。
 * - 没有任何章节标题时，按段落边界切。
 */
export function splitBookText(text: string, targetChars = 30000): BookSegment[] {
  const normalized = text.replace(/\r\n?/g, '\n').replace(/^\uFEFF/, '');
  const lines = normalized.split('\n');
  const chapters: Array<{ title: string; lines: string[] }> = [];
  let current: { title: string; lines: string[] } = { title: '正文', lines: [] };

  for (const line of lines) {
    if (CHAPTER_RE.test(line) && current.lines.some((x) => x.trim())) {
      chapters.push(current);
      current = { title: line.trim(), lines: [] };
    } else {
      current.lines.push(line);
    }
  }
  if (current.lines.some((x) => x.trim())) chapters.push(current);

  if (chapters.length <= 1) {
    return splitByParagraphs(normalized, targetChars, '正文');
  }

  const segments: BookSegment[] = [];
  let bucket: string[] = [];
  let bucketChars = 0;
  let bucketStart = '';

  const flush = () => {
    if (bucket.length === 0) return;
    const body = bucket.join('\n').trim();
    if (body) segments.push({ title: bucketStart || `第 ${segments.length + 1} 段`, text: body });
    bucket = [];
    bucketChars = 0;
    bucketStart = '';
  };

  for (const chapter of chapters) {
    const chapterText = `${chapter.title}\n${chapter.lines.join('\n')}`.trim();
    if (!chapterText) continue;
    if (chapterText.length > targetChars * 1.6) {
      // 单章异常长：先冲掉已有段，再在章节内部按段落边界切，避免一个请求过大。
      flush();
      const parts = splitByParagraphs(chapterText, targetChars, chapter.title);
      segments.push(...parts);
      continue;
    }
    if (bucket.length > 0 && bucketChars + chapterText.length > targetChars) {
      flush();
    }
    if (bucket.length === 0) bucketStart = chapter.title;
    bucket.push(chapterText);
    bucketChars += chapterText.length;
  }
  flush();
  return segments.length ? segments : [{ title: '正文', text: normalized.trim() }];
}

function splitByParagraphs(text: string, targetChars: number, title: string): BookSegment[] {
  const paragraphs = text.split(/\n{2,}/).flatMap((p) => (p.length > targetChars ? p.split(/(?<=[。！？!?])\s*/) : [p]));
  const segments: BookSegment[] = [];
  let bucket: string[] = [];
  let chars = 0;
  const flush = () => {
    const body = bucket.join('\n\n').trim();
    if (body) segments.push({ title: `${title} · 第 ${segments.length + 1} 段`, text: body });
    bucket = [];
    chars = 0;
  };
  for (const p of paragraphs) {
    if (!p.trim()) continue;
    if (chars + p.length > targetChars) flush();
    bucket.push(p);
    chars += p.length;
  }
  flush();
  return segments.length ? segments : [{ title, text: text.trim() }];
}
