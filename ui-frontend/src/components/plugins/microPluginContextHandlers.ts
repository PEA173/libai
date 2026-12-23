/**
 * 微插件只读上下文 handlers 的共享实现（nav_page / command / incubation_widget /
 * 编辑器抽屉 / 工作台预览五处宿主共用同一口径，禁止各处再复制一份 trim/stats）：
 * - 人物：charactersApi.list(novelId) 真数据（后端字段 name/alias/description/
 *   personality/background，没有 content），上限 200 条、单字段截 4000 字；
 *   另拉 GET /api/relationships（character_relationships 真源）附带关系边：
 *   顶层 relations/relationships 为去重边表，每个人物 relations 为双向展开
 *   （模板卡片两端都显示；模板汇总用顶层 relationCount，不按每人求和双计）。
 *   关系接口失败时人物照常返回、relations=[] 并明示降级，绝不编造关系。
 * - 大纲：outlinesApi.list(novelId) 真数据，接口失败降级为简介+章节目录并明示；
 * - 伏笔：foreshadowingsApi.list(novelId) 真书伏笔库只读通道（getForeshadows），
 *   供 foreshadow-tracker 用；插件本地新增仍存隔离存储，不回写真书库。
 *   桥接已接通：权限 context.foreshadows.read（只读伏笔），插件调用
 *   window.libai.context.foreshadows.read()，MicroPluginHost RPC 同名转发到
 *   handlers.getForeshadows；离线导出垫片明示不可用。
 * - 字数：章节列表 wordCount 求和，当前章用实时文本去空白计数替换存量；
 *   店内章节列表未载入该作品时改走 novelApi.listChapters 拉真实列表。
 *   todayWords：后端没有每日字数增量统计，只能按章节时间算——今日新建章节的
 *   字数求和（当前章用实时字数）。今日改过的旧章节没有增量记录，未计入并在
 *   todayWordsNote 明示；章节全无时间字段时 todayWords=null 明示算不出，不造假。
 * - 书名：novelTitle 一律给裸书名（剥掉外层《》），展示处用 formatBookTitle 包一层，
 *   避免书名本身带《》时拼出《《…》》。
 * 未绑定作品时一律抛错明示，绝不造假数据。
 */
import client from '@/api/client';
import { charactersApi, foreshadowingsApi, outlinesApi } from '@/api/creative';
import { novelApi } from '@/api/novel';
import type { MicroPluginContextHandlers } from './MicroPluginHost';

export const MAX_CONTEXT_ITEMS = 200;
export const MAX_CONTEXT_ITEM_CHARS = 4000;

/** 共享 handlers：伏笔只读通道为必填（宿主接口里可选，未提供时宿主明示拒绝） */
export type NovelContextHandlers = MicroPluginContextHandlers & {
  getForeshadows: () => Promise<unknown>;
};

export interface NovelContextBinding {
  novelId?: string | null;
  novelTitle?: string;
  novelSummary?: string;
  /** 店内章节列表（可能含其他作品，内部按 novelId 过滤） */
  chapters?: Array<Record<string, any>> | null;
  /** 当前打开章节（仅当属于绑定作品时才用其实时文本） */
  currentChapter?: { id?: string; novelId?: string; title?: string; content?: string } | null;
  /** 当前章实时文本现取（编辑器抽屉用，优先于 currentChapter.content 快照） */
  getCurrentChapterText?: () => string;
  /** 未绑定作品时的明示错误文案（各宿主按自身入口措辞） */
  unboundMessage: string;
}

/** 剥掉书名外层书名号（可多层），给插件/拼接处裸书名 */
export function stripBookTitleMarks(title: unknown): string {
  let t = String(title ?? '').trim();
  while (t.length >= 2 && t.startsWith('《') && t.endsWith('》')) {
    t = t.slice(1, -1).trim();
  }
  return t;
}

/** 展示用书名：只包一层《》，空书名返回空串 */
export function formatBookTitle(title: unknown): string {
  const bare = stripBookTitleMarks(title);
  return bare ? `《${bare}》` : '';
}

/** creative 接口返回 {code,data} 或已解包数组，统一取数组；非数组如实报错不造假 */
export function extractCreativeList(resp: unknown, what: string): Record<string, unknown>[] {
  const raw = (resp as any)?.data ?? resp;
  if (!Array.isArray(raw)) throw new Error(`${what}接口返回异常（非列表），已拒绝向插件提供数据`);
  return raw as Record<string, unknown>[];
}

function clip(v: unknown): string {
  return String(v ?? '').slice(0, MAX_CONTEXT_ITEM_CHARS);
}

/**
 * 人物/大纲条目统一映射。后端人物字段是 name/alias/description/personality/
 * background（无 content），大纲是 title/content；两边字段都保留不剥空，
 * content/description 互为兜底别名供模板直接渲染。
 */
export function trimCreativeItems(list: Record<string, unknown>[]) {
  return list.slice(0, MAX_CONTEXT_ITEMS).map((it) => {
    const title = String(it.title ?? it.name ?? '');
    const description = clip(it.description || it.content || '');
    const content = clip(it.content || it.description || '');
    const alias = clip(it.alias ?? '');
    return {
      id: it.id,
      title,
      name: title,
      content,
      description,
      alias,
      personality: clip(it.personality ?? ''),
      background: clip(it.background ?? ''),
      // 身份/势力/定位：后端有就透传，没有时 alias 兜底（人物库常把「主角」记在 alias）
      identity: clip(it.identity || alias),
      role: clip(it.role || it.identity || alias),
      faction: clip(it.faction ?? ''),
      importance: it.importance,
      status: it.status,
      order: it.order,
    };
  });
}

export interface CharacterRelationEdge {
  id: unknown;
  sourceId: unknown;
  targetId: unknown;
  source: string;
  target: string;
  relation: string;
  label: string;
  type: string;
  description: string;
  affinityScore: number;
}

/**
 * 把 character_relationships 边行（source_character_id/target_character_id/
 * relation_type/description）按人物 id 映射成名字边，并双向挂到每个人物上。
 * 端点不在人物列表里的边如实计数跳过，不编造人物。
 */
export function attachCharacterRelations(
  characters: ReturnType<typeof trimCreativeItems>,
  relationRows: Record<string, unknown>[],
): { characters: Array<Record<string, any>>; relations: CharacterRelationEdge[]; skippedRelations: number } {
  const byId = new Map<string, Record<string, any>>();
  const out = characters.map((c) => {
    const item: Record<string, any> = { ...c, relations: [] as Array<Record<string, any>> };
    if (c.id != null) byId.set(String(c.id), item);
    return item;
  });
  const relations: CharacterRelationEdge[] = [];
  let skippedRelations = 0;
  for (const row of relationRows.slice(0, MAX_CONTEXT_ITEMS * 5)) {
    const srcId = (row as any).source_character_id ?? (row as any).sourceCharacterId ?? (row as any).source_id;
    const tgtId = (row as any).target_character_id ?? (row as any).targetCharacterId ?? (row as any).target_id;
    const src = srcId != null ? byId.get(String(srcId)) : undefined;
    const tgt = tgtId != null ? byId.get(String(tgtId)) : undefined;
    if (!src || !tgt || src === tgt) {
      skippedRelations += 1;
      continue;
    }
    const label = String((row as any).relation_type ?? (row as any).relationType ?? (row as any).relation ?? '关联');
    const description = clip((row as any).description ?? '');
    const affinityScore = Number((row as any).affinity_score ?? (row as any).affinityScore ?? 0) || 0;
    relations.push({
      id: (row as any).id,
      sourceId: src.id,
      targetId: tgt.id,
      source: String(src.name || ''),
      target: String(tgt.name || ''),
      relation: label,
      label,
      type: label,
      description,
      affinityScore,
    });
    src.relations.push({
      relationId: (row as any).id,
      target: String(tgt.name || ''),
      targetId: tgt.id,
      relation: label,
      label,
      type: label,
      description,
      affinityScore,
      direction: 'out',
    });
    tgt.relations.push({
      relationId: (row as any).id,
      target: String(src.name || ''),
      targetId: src.id,
      relation: label,
      label,
      type: label,
      description,
      affinityScore,
      direction: 'in',
    });
  }
  return { characters: out, relations, skippedRelations };
}

/** 人物真数据 + 关系边（关系接口失败降级明示，人物照常给） */
export async function fetchCharactersWithRelations(novelId: string) {
  const list = extractCreativeList(await charactersApi.list(novelId), '人物');
  const trimmed = trimCreativeItems(list);
  let relationRows: Record<string, unknown>[] = [];
  let relationsError = '';
  try {
    const resp: any = await client.get('/relationships', { params: { novel_id: novelId } });
    relationRows = extractCreativeList(resp, '人物关系');
  } catch (err: any) {
    relationsError = err?.response?.data?.detail || err?.message || '未知错误';
  }
  const { characters, relations, skippedRelations } = attachCharacterRelations(trimmed, relationRows);
  return {
    characters,
    count: list.length,
    truncated: list.length > MAX_CONTEXT_ITEMS,
    relations,
    relationships: relations,
    relationCount: relations.length,
    ...(skippedRelations > 0
      ? { skippedRelations, relationsNote: `${skippedRelations} 条关系的端点不在人物列表中，已跳过未显示` }
      : {}),
    ...(relationsError
      ? {
          relationsDegraded: true,
          relationsNote: `人物关系接口读取失败（${relationsError}），本次只给人物本身，关系为空不是作品没有关系`,
        }
      : {}),
    source: relationsError ? 'charactersApi.list' : 'charactersApi.list + GET /relationships',
  };
}

/** 真书伏笔条目映射：后端 camelCase（plantChapter/resolveChapter/status）+ 模板别名 */
export function trimForeshadowItems(list: Record<string, unknown>[]) {
  return list.slice(0, MAX_CONTEXT_ITEMS).map((it: any) => {
    const status = String(it.status ?? '');
    const done = ['resolved', 'done', 'closed', '已回收', '回收'].includes(status.toLowerCase());
    const planted = String(it.plantChapter ?? it.plant_chapter ?? it.plantedChapter ?? it.planted_chapter ?? '');
    const resolveChapter = String(it.resolveChapter ?? it.resolve_chapter ?? it.plannedChapter ?? '');
    const description = clip(it.description || it.content || '');
    return {
      id: it.id,
      title: String(it.title ?? it.name ?? ''),
      description,
      content: description,
      category: String(it.category ?? ''),
      status,
      done,
      resolved: done,
      planted,
      plantChapter: planted,
      resolveChapter,
      planned: resolveChapter,
      priority: it.priority,
      createdAt: it.createdAt ?? it.created_at,
      updatedAt: it.updatedAt ?? it.updated_at,
    };
  });
}

/** 真书伏笔库只读（foreshadow-tracker 通道；不回写，插件本地条目与真书库分开） */
export async function fetchForeshadows(novelId: string) {
  const list = extractCreativeList(await foreshadowingsApi.list(novelId), '伏笔');
  const foreshadows = trimForeshadowItems(list);
  return {
    foreshadows,
    items: foreshadows,
    count: list.length,
    truncated: list.length > MAX_CONTEXT_ITEMS,
    readOnly: true,
    note: '以下为作品伏笔库的只读数据；插件里本地新增的伏笔只存插件隔离存储，不会写回作品伏笔库',
    source: 'foreshadowingsApi.list',
  };
}

function chapterWordCountOf(c: Record<string, any>): number {
  return Number(c.wordCount ?? c.word_count ?? 0) || 0;
}

/** 章节时间字段解析：带时区按时区换算，裸时间按本地时间理解；解析不了返回 null */
export function parseChapterTime(raw: unknown): Date | null {
  if (raw == null || raw === '') return null;
  if (typeof raw === 'number') {
    const d = new Date(raw);
    return Number.isNaN(d.getTime()) ? null : d;
  }
  const s = String(raw).trim();
  if (!s) return null;
  const normalized = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(s) ? s.replace(' ', 'T') : s;
  const d = new Date(normalized);
  return Number.isNaN(d.getTime()) ? null : d;
}

function isSameLocalDay(d: Date, now: Date): boolean {
  return d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
}

export interface TodayWordsResult {
  /** 今日新建章节字数；章节全无时间字段算不出时为 null（明示，不造假） */
  todayWords: number | null;
  todayWordsBasis: string;
  todayWordsNote?: string;
  todayCreatedChapters: number;
  /** 今日改过但非今日新建的旧章节数（无增量记录，未计入 todayWords） */
  todayEditedChapters: number;
}

/**
 * 今日字数：后端无每日增量统计，按章节 created_at/updated_at 计算。
 * effectiveWordCount 给当前章传实时字数替换存量。
 */
export function computeTodayWords(
  chapters: Array<Record<string, any>>,
  effectiveWordCount: (c: Record<string, any>) => number = chapterWordCountOf,
  now: Date = new Date(),
): TodayWordsResult {
  if (chapters.length === 0) {
    return {
      todayWords: 0,
      todayWordsBasis: 'no-chapters',
      todayWordsNote: '该作品暂无章节，今日字数为 0',
      todayCreatedChapters: 0,
      todayEditedChapters: 0,
    };
  }
  let sawAnyTime = false;
  let todayWords = 0;
  let todayCreatedChapters = 0;
  let todayEditedChapters = 0;
  for (const c of chapters) {
    const created = parseChapterTime(c.createdAt ?? c.created_at);
    const updated = parseChapterTime(c.updatedAt ?? c.updated_at);
    if (created || updated) sawAnyTime = true;
    if (created && isSameLocalDay(created, now)) {
      todayCreatedChapters += 1;
      todayWords += effectiveWordCount(c);
    } else if (updated && isSameLocalDay(updated, now)) {
      todayEditedChapters += 1;
    }
  }
  if (!sawAnyTime) {
    return {
      todayWords: null,
      todayWordsBasis: 'unknown-no-timestamps',
      todayWordsNote: '章节列表没有创建时间字段，算不出今日字数，已明示为空，请用手动字数',
      todayCreatedChapters: 0,
      todayEditedChapters: 0,
    };
  }
  return {
    todayWords,
    todayWordsBasis: 'chapters-created-today',
    ...(todayEditedChapters > 0
      ? {
          todayWordsNote: `今日字数按今日新建的 ${todayCreatedChapters} 章计算；今日改过的 ${todayEditedChapters} 章旧章节没有增量记录，未计入`,
        }
      : {}),
    todayCreatedChapters,
    todayEditedChapters,
  };
}

/** 店内列表没有该作品章节时，拉后端真实章节列表（仅元数据，含 word_count/时间） */
async function fetchChapterList(novelId: string): Promise<Record<string, any>[]> {
  const resp: any = await novelApi.listChapters(novelId);
  const raw = resp?.data?.chapters ?? resp?.chapters ?? resp?.data ?? resp;
  if (!Array.isArray(raw)) throw new Error('章节列表接口返回异常（非列表），已拒绝向插件提供数据');
  return raw as Record<string, any>[];
}

/**
 * 绑定作品的章数 + 首章摘录（fanqie-feed-sim 等 nav_page 模板读
 * __LIBAI_CONTEXT__.chaptersCount / firstChapterExcerpt）。
 * 章节列表接口只有元数据，首章正文再单独拉一章；拉不到如实给空摘录，
 * 章数仍以列表为准，不拿当前章冒充首章。
 */
export async function fetchFirstChapterContext(novelId: string): Promise<{
  chaptersCount: number;
  firstChapterId: string;
  firstChapterTitle: string;
  firstChapterExcerpt: string;
}> {
  const list = await fetchChapterList(novelId);
  const sorted = [...list].sort(
    (a, b) => Number(a.chapter_number ?? a.order ?? 0) - Number(b.chapter_number ?? b.order ?? 0),
  );
  const first = sorted[0];
  if (!first) {
    return { chaptersCount: 0, firstChapterId: '', firstChapterTitle: '', firstChapterExcerpt: '' };
  }
  let excerpt = '';
  try {
    const resp: any = await novelApi.getChapter(novelId, String(first.id));
    const data = resp?.data ?? resp;
    excerpt = String(data?.content || '')
      .replace(/<[^>]+>/g, '\n')
      .replace(/\n{2,}/g, '\n')
      .trim()
      .slice(0, 1500);
  } catch {
    excerpt = '';
  }
  return {
    chaptersCount: list.length,
    firstChapterId: String(first.id ?? ''),
    firstChapterTitle: String(first.title || ''),
    firstChapterExcerpt: excerpt,
  };
}

export function buildNovelContextHandlers(binding: NovelContextBinding): NovelContextHandlers {
  const novelId = binding.novelId ? String(binding.novelId) : '';
  const novelTitle = stripBookTitleMarks(binding.novelTitle || '');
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
    getCharacters: async () => fetchCharactersWithRelations(requireNovel()),
    getForeshadows: async () => fetchForeshadows(requireNovel()),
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
      const liveRaw = binding.getCurrentChapterText
        ? binding.getCurrentChapterText()
        : String(currentChapter?.content || '');
      const liveText = liveRaw.replace(/<[^>]+>/g, '');
      const chapterWordCount = liveText.replace(/\s/g, '').length;
      let list: Record<string, any>[] = storeChapters;
      let source = 'chapter list wordCount + current chapter text';
      let degraded = false;
      let chapterListFailed = false;
      let note: string | undefined;
      if (list.length === 0) {
        try {
          const fetched = await loadChapters();
          list = fetched.list;
          source = `${fetched.source} + current chapter text`;
        } catch (err: any) {
          degraded = true;
          chapterListFailed = true;
          note = `章节列表读取失败（${err?.message || '未知错误'}），全书字数仅含当前章实时字数`;
        }
      }
      const effective = (c: Record<string, any>) =>
        currentChapter?.id && String(c.id) === String(currentChapter.id)
          ? chapterWordCount
          : chapterWordCountOf(c);
      // 全书字数：各章存量字数求和，当前章用实时字数替换存量值
      let totalWordCount = 0;
      let sawCurrent = false;
      for (const c of list) {
        if (currentChapter?.id && String(c.id) === String(currentChapter.id)) sawCurrent = true;
        totalWordCount += effective(c);
      }
      if (!sawCurrent && currentChapter?.id) totalWordCount += chapterWordCount;
      if (list.length === 0 && !degraded) {
        degraded = true;
        note = '该作品暂无章节，全书字数为 0';
      }
      const today = chapterListFailed
        ? {
            todayWords: null,
            todayWordsBasis: 'unknown-chapter-list-failed',
            todayWordsNote: '章节列表读取失败，算不出今日字数，已明示为空，请用手动字数',
            todayCreatedChapters: 0,
            todayEditedChapters: 0,
          }
        : computeTodayWords(list, effective);
      return {
        novelId,
        novelTitle,
        chapterId: currentChapter?.id || '',
        chapterTitle: currentChapter?.title || '',
        chapterWordCount,
        totalWordCount,
        // totalWords 为同一真实值的别名，供官方模板（码字目标）直接读取
        totalWords: totalWordCount,
        todayWords: today.todayWords,
        todayWordsBasis: today.todayWordsBasis,
        ...(today.todayWordsNote ? { todayWordsNote: today.todayWordsNote } : {}),
        todayCreatedChapters: today.todayCreatedChapters,
        todayEditedChapters: today.todayEditedChapters,
        chapterCount: list.length,
        degraded,
        ...(note ? { note } : {}),
        source,
      };
    },
  };
}
