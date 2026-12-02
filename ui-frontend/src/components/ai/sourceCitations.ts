/**
 * AI 回答引用来源的展示归一化（全局助手 / 编辑器助手共用）。
 *
 * 背景（引用来源错误）：后端历史上给前端的 novel 来源有两种形状：
 *   1) 知识库检索：{type:'novel', novel_id:'bridge-123', novel_title, chapters:[{chapter}]}
 *      —— novel_id 是 reader 镜像 id，前端拿去跳转会 404；
 *   2) 作品长记忆：{type:'novel', title:'第5章'} —— 没有 novel_id/书名，
 *      前端只能把它挂在「当前作品」下，于是参考作品的章节被误标成当前作品。
 * 后端现已统一为「创作库 novel_id + chapters[chapter, chapter_id, title, snippet]」，
 * 本模块负责把它展开为「一部作品 N 个章节」的来源徽标，并给出正确跳转目标。
 */
import type { ChatSource } from '../../api/ai';

export interface CitationChip {
  key: string;
  /** 展示文案，如 《别叫我恶魔》第10章 吊坠初现 */
  label: string;
  /** 悬停提示 */
  title: string;
  novelId?: number | string;
  chapterId?: number | string;
  /** 引用正文切片（P1-2: 动态回查定位与高亮） */
  snippet?: string;
}

const CHAPTER_PLACEHOLDER = /^第\s*[\d一二三四五六七八九十百千]+\s*章$/;

/** 一个作品来源 → 若干章节级来源徽标（无 chapters 时退化为整书徽标）。 */
export function buildNovelCitationChips(
  source: ChatSource,
  maxChapters = 8,
): CitationChip[] {
  const rawNovelId = source.novel_id;
  const novelId = rawNovelId != null ? String(rawNovelId).replace(/^bridge-/, '') : undefined;
  const bookTitle = (source.novel_title || '').trim().replace(/^《+|》+$/g, '') || '当前作品';
  const chapters = Array.isArray(source.chapters) ? source.chapters.filter(Boolean) : [];

  if (chapters.length === 0) {
    return [{
      key: `novel-${String(novelId ?? bookTitle)}`,
      label: `《${bookTitle}》`,
      title: novelId != null ? `打开《${bookTitle}》` : `引用来源：《${bookTitle}》`,
      novelId,
    }];
  }

  return chapters.slice(0, maxChapters).map((ch) => {
    const num = ch.chapter;
    const rawTitle = (ch.title || '').trim();
    // 清洗 rawTitle 中的重复章节前缀（如 rawTitle 为 "第5章 吊坠初现" 或 "第五章 吊坠初现" 或 "第5章"）
    let cleanTitle = rawTitle;
    if (cleanTitle) {
      cleanTitle = cleanTitle.replace(/^第\s*[\d一二三四五六七八九十百千]+\s*章[\s:：]*/, '').trim();
    }
    const suffix = cleanTitle && !CHAPTER_PLACEHOLDER.test(cleanTitle) ? ` ${cleanTitle}` : '';
    const chapterLabel = num != null ? `第${num}章` : (rawTitle || '正文章节');
    return {
      key: `novel-${String(novelId ?? bookTitle)}-${num ?? ch.chapter_id ?? rawTitle}`,
      label: `《${bookTitle}》${chapterLabel}${suffix}`,
      title: `打开《${bookTitle}》${chapterLabel}${suffix ? `：${cleanTitle}` : ''}`,
      novelId,
      chapterId: ch.chapter_id,
      snippet: ch.snippet,
    };
  });
}

/**
 * 引用徽标的跳转目标。
 * 编辑器路由是 /chapters/:novelId，章节用 ?chapter=<创作库章节 id> 指定。
 * 携带 &snippet= 供编辑器挂载后平滑滚动并闪烁高亮原文对应段落。
 */
export function citationTarget(chip: CitationChip): string | null {
  const novelId = chip.novelId;
  if (novelId == null || novelId === '') return null;
  const cleanNovelId = String(novelId).replace(/^bridge-/, '');
  const base = `/chapters/${cleanNovelId}`;
  if (chip.chapterId == null || chip.chapterId === '') return base;
  const url = `${base}?chapter=${chip.chapterId}`;
  if (chip.snippet) {
    const cleanSnippet = chip.snippet.trim().slice(0, 40);
    if (cleanSnippet) {
      return `${url}&snippet=${encodeURIComponent(cleanSnippet)}`;
    }
  }
  return url;
}
