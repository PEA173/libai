/**
 * T-048（六条 e2e 缺口）公共夹具。
 *
 * 口径与 t030-smoke-net.spec.ts 一致：**打真实后端**（5200 的 Vite 代理 → 8000），
 * 不 mock 业务端点、不造夹具库；需要写库的用例自己负责「先记原值 → 跑 → 还原」。
 */
import { test, type APIRequestContext } from '@playwright/test';

export function apiUrl(path: string): string {
  const base = test.info().project.use.baseURL;
  if (!base) throw new Error('playwright.config.ts 没有配 use.baseURL，无法定位后端代理地址');
  // 只有进程内请求要落 IPv4：Node 会把 localhost 先解析成 ::1（同 t030 的口径）
  return new URL(path, base.replace('//localhost', '//127.0.0.1')).toString();
}

/** 后端正文是 HTML（<p>…</p>），断言与改写管线都吃纯文本 */
export function htmlToText(html: string): string {
  return String(html ?? '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|h[1-6]|li|tr)>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&')
    .replace(/[ \t]+/g, ' ')
    .trim();
}

export function textToHtml(text: string): string {
  const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const paragraphs = String(text).split(/\n/).map((line) => line.trim());
  const html = paragraphs.filter(Boolean).map((line) => `<p>${esc(line)}</p>`).join('');
  return html || '<p></p>';
}

export type ChapterFixture = {
  novelId: string;
  novelTitle: string;
  chapterId: string;
  chapterTitle: string;
  /** 后端原样 HTML（还原时逐字节写回） */
  contentHtml: string;
  /** 纯文本（改写管线 / plan 的输入） */
  contentText: string;
  wordCount: number;
};

/**
 * 取一本「有真实正文的章节」做断言素材。
 * 取不到就抛错（**不 skip**）：本机库里 4 本书都有正文，取不到只能是环境坏了。
 */
export async function pickChapterWithContent(
  request: APIRequestContext,
  minWords = 200,
): Promise<ChapterFixture> {
  const listRes = await request.get(apiUrl('/api/novel/list'));
  if (!listRes.ok()) throw new Error('GET /api/novel/list 返回 HTTP ' + listRes.status());
  const listBody: any = await listRes.json();
  const novels: any[] = Array.isArray(listBody?.data?.novels) ? listBody.data.novels : [];
  if (novels.length === 0) throw new Error('本机 /api/novel/list 里一本书都没有——不造库，无法断言');

  const ranked = [...novels]
    .filter((n) => Number(n?.chapter_count || 0) > 0)
    .sort((a, b) => Number(b?.word_count || 0) - Number(a?.word_count || 0));

  const tried: string[] = [];
  for (const novel of ranked.slice(0, 5)) {
    const chRes = await request.get(apiUrl(`/api/novel/${novel.id}/chapters`));
    if (!chRes.ok()) { tried.push(`${novel.id}: HTTP ${chRes.status()}`); continue; }
    const chBody: any = await chRes.json();
    const chapters: any[] = Array.isArray(chBody?.data?.chapters) ? chBody.data.chapters : [];
    const withWords = chapters
      .filter((c) => Number(c?.word_count || 0) >= minWords)
      .sort((a, b) => Number(b?.word_count || 0) - Number(a?.word_count || 0));
    for (const chapter of withWords.slice(0, 3)) {
      const dRes = await request.get(apiUrl(`/api/novel/${novel.id}/chapters/${chapter.id}`));
      if (!dRes.ok()) { tried.push(`${chapter.id}: HTTP ${dRes.status()}`); continue; }
      const dBody: any = await dRes.json();
      const detail = dBody?.data ?? {};
      const html = String(detail?.content ?? '');
      const text = htmlToText(html);
      if (text.length < minWords) { tried.push(`${chapter.id}: 正文只有 ${text.length} 字`); continue; }
      return {
        novelId: String(novel.id),
        novelTitle: String(novel.title ?? ''),
        chapterId: String(chapter.id),
        chapterTitle: String(chapter.title ?? ''),
        contentHtml: html,
        contentText: text,
        wordCount: Number(detail?.word_count ?? chapter.word_count ?? 0),
      };
    }
  }
  throw new Error('没有可用于断言的「有正文的章节」：' + tried.join(' | '));
}

/** 还原章节正文（PUT 只发 content，不碰标题/序号） */
export async function restoreChapter(request: APIRequestContext, f: ChapterFixture): Promise<void> {
  const res = await request.put(apiUrl(`/api/novel/${f.novelId}/chapters/${f.chapterId}`), {
    data: { content: f.contentHtml },
  });
  if (!res.ok()) throw new Error(`还原章节正文失败：HTTP ${res.status()}`);
}

/** 断言消息里带「期望 vs 实际」——失败时不用再翻日志 */
export function diff(label: string, expected: unknown, actual: unknown): string {
  return `${label}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`;
}
