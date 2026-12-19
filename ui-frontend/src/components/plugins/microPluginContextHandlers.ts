/**
 * 微插件只读上下文 handlers 的共享实现（nav_page / command / incubation_widget
 * 三槽位宿主共用），口径与编辑器抽屉 EditorPluginDrawer 一致：
 * - 人物：charactersApi.list(novelId) 真数据，上限 200 条、单条 content 截 4000 字；
 * - 大纲：outlinesApi.list(novelId) 真数据，接口失败降级为简介+章节目录并明示；
 * - 字数：章节列表 wordCount 求和，当前章用实时文本去空白计数替换存量；
 *   店内章节列表未载入该作品时改走 novelApi.listChapters 拉真实列表。
 * 未绑定作品时一律抛错明示，绝不造假数据。
 */
import { charactersApi, outlinesApi } from '@/api/creative';
import { novelApi } from '@/api/novel';
import type { MicroPluginContextHandlers } from './MicroPluginHost';

export const MAX_CONTEXT_ITEMS = 200;
export const MAX_CONTEXT_ITEM_CHARS = 4000;

export interface NovelContextBinding {
  novelId?: string | null;
  novelTitle?: string;
  novelSummary?: string;
  /** 店内章节列表（可能含其他作品，内部按 novelId 过滤） */
  chapters?: Array<Record<string, any>> | null;
  /** 当前打开章节（仅当属于绑定作品时才用其实时文本） */
  currentChapter?: { id?: string; novelId?: string; title?: string; content?: string } | null;
  /** 未绑定作品时的明示错误文案（各宿主按自身入口措辞） */
  unboundMessage: string;
}

/** creative 接口返回 {code,data} 或已解包数组，统一取数组；非数组如实报错不造假 */
export function extractCreativeList(resp: unknown, what: string): Record<string, unknown>[] {
  const raw = (resp as any)?.data ?? resp;
  if (!Array.isArray(raw)) throw new Error(`${what}接口返回异常（非列表），已拒绝向插件提供数据`);
  return raw as Record<string, unknown>[];
}

export function trimCreativeItems(list: Record<string, unknown>[]) {
  return list.slice(0, MAX_CONTEXT_ITEMS).map((it) => {
    const title = String(it.title ?? it.name ?? '');
    const content = String(it.content ?? '').slice(0, MAX_CONTEXT_ITEM_CHARS);
    return {
      id: it.id,
      title,
      // name/description 为同一真实值的别名，供官方模板（人物关系）直接渲染
      name: title,
      content,
      description: content,
      order: it.order,
    };
  });
}

function chapterWordCountOf(c: Record<string, any>): number {
  return Number(c.wordCount ?? c.word_count ?? 0) || 0;
}

/** 店内列表没有该作品章节时，拉后端真实章节列表（仅元数据，含 word_count） */
async function fetchChapterList(novelId: string): Promise<Record<string, any>[]> {
  const resp: any = await novelApi.listChapters(novelId);
  const raw = resp?.data?.chapters ?? resp?.chapters ?? resp?.data ?? resp;
  if (!Array.isArray(raw)) throw new Error('章节列表接口返回异常（非列表），已拒绝向插件提供数据');
  return raw as Record<string, any>[];
}

export function buildNovelContextHandlers(binding: NovelContextBinding): MicroPluginContextHandlers {
  const novelId = binding.novelId ? String(binding.novelId) : '';
  const novelTitle = binding.novelTitle || '';
  const novelSummary = binding.novelSummary || '';
  const storeChapters = (binding.chapters || []).filter(
    (c: any) => String(c.novelId ?? c.novel_id ?? '') === novelId,
  );
  const currentChapter =
    binding.currentChapter &&
    (!binding.currentChapter.novelId || String(binding.currentChapter.novelId) === novelId)
      ? binding.currentChapter
      : null;

  const requireNovel = () => {
    if (!novelId) throw new Error(binding.unboundMessage);
    return novelId;
  };

  /** 章节列表：优先店内已载入的，店内为空则拉后端；拉取失败抛错由调用方决定降级 */
  const loadChapters = async (): Promise<{ list: Record<string, any>[]; source: string }> => {
    if (storeChapters.length > 0) return { list: storeChapters, source: 'chapter list wordCount' };
    const list = await fetchChapterList(novelId);
    return { list, source: 'novelApi.listChapters word_count' };
  };

  return {
    getBook: () => (novelId ? { novelId, novelTitle, novelSummary } : null),
    getCharacters: async () => {
      const id = requireNovel();
      const list = extractCreativeList(await charactersApi.list(id), '人物');
      return {
        characters: trimCreativeItems(list),
        count: list.length,
        truncated: list.length > MAX_CONTEXT_ITEMS,
        source: 'charactersApi.list',
      };
    },
    getOutline: async () => {
      const id = requireNovel();
      try {
        const list = extractCreativeList(await outlinesApi.list(id), '大纲');
        return {
          outlines: trimCreativeItems(list),
          count: list.length,
          truncated: list.length > MAX_CONTEXT_ITEMS,
          source: 'outlinesApi.list',
        };
      } catch (err: any) {
        // 大纲接口不可用时如实降级：只给作品简介+章节目录，并明示不是大纲正文
        let chapters: Record<string, any>[] = storeChapters;
        try {
          chapters = (await loadChapters()).list;
        } catch {
          // 章节目录也拉不到时保持店内已有（可能为空），note 里如实说明
        }
        return {
          outlines: [],
          count: 0,
          degraded: true,
          note: `大纲接口读取失败（${err?.message || '未知错误'}），以下仅为作品简介与章节目录，不是大纲内容`,
          novelSummary,
          chapters: chapters.map((c: any) => ({
            id: c.id,
            title: c.title,
            order: c.order ?? c.chapter_number,
          })),
          source: 'fallback:novelSummary+chapterList',
        };
      }
    },
    getStats: async () => {
      requireNovel();
      const liveText = String(currentChapter?.content || '').replace(/<[^>]+>/g, '');
      const chapterWordCount = liveText.replace(/\s/g, '').length;
      let list: Record<string, any>[] = storeChapters;
      let source = 'chapter list wordCount + current chapter text';
      let degraded = false;
      let note: string | undefined;
      if (list.length === 0) {
        try {
          const fetched = await loadChapters();
          list = fetched.list;
          source = `${fetched.source} + current chapter text`;
        } catch (err: any) {
          degraded = true;
          note = `章节列表读取失败（${err?.message || '未知错误'}），全书字数仅含当前章实时字数`;
        }
      }
      // 全书字数：各章存量字数求和，当前章用实时字数替换存量值
      let totalWordCount = 0;
      let sawCurrent = false;
      for (const c of list) {
        if (currentChapter?.id && String(c.id) === String(currentChapter.id)) {
          totalWordCount += chapterWordCount;
          sawCurrent = true;
        } else {
          totalWordCount += chapterWordCountOf(c);
        }
      }
      if (!sawCurrent && currentChapter?.id) totalWordCount += chapterWordCount;
      if (list.length === 0 && !degraded) {
        degraded = true;
        note = '该作品暂无章节，全书字数为 0';
      }
      return {
        novelId,
        novelTitle,
        chapterId: currentChapter?.id || '',
        chapterTitle: currentChapter?.title || '',
        chapterWordCount,
        totalWordCount,
        // totalWords 为同一真实值的别名，供官方模板（码字目标）直接读取
        totalWords: totalWordCount,
        chapterCount: list.length,
        degraded,
        ...(note ? { note } : {}),
        source,
      };
    },
  };
}
