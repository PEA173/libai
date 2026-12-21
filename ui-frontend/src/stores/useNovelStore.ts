/**
 * 小说状态管理 Store
 * 使用统一的类型定义
 */
import { create } from 'zustand';
import { STORES, getAll, getByIndex, put, putBatch, remove } from '@/utils/idb';
import { novelApi } from '@/api/novel';
import { guardApi, arcApi, voiceApi, outlineApi, revisionApi } from '@/api/proseforgeApi';
import type { GuardCheckResult, ArcCheckResult, VoicePack, OutlineVersion, RevisionResult } from '@/api/proseforgeApi';
import { message } from 'antd';
import type { Novel, Chapter } from '@/types/models';
import { fsWatch, type FsChangeMessage } from '@/api/fsWatch';
import client from '@/api/client';

// Re-export types for backward compatibility
export type { Novel, Chapter };

// V10 增量：无损预览沙盒 Diff 类型
export interface DraftPreviewDiff {
  before: string;
  after: string;
  reason: string;
  basis: string;
  benefits: string;
  risks: string;
}

// V17: TrustDialog 行级 Diff 类型（匹配后端 DiffResult）
export interface DiffHunk {
  type: 'equal' | 'insert' | 'delete' | 'replace';
  old_start: number;
  old_end: number;
  new_start: number;
  new_end: number;
  old_text: string;
  new_text: string;
}

export interface TrustDialogDiff {
  before: string;
  after: string;
  intent: string;
  hunks: DiffHunk[];
  stats: { additions: number; deletions: number; changes: number };
  target_type: string;
  target_id: number | null;
}

// V22.7: 物品轨迹档案（对接后端 item_trajectories 表，供本地任务引擎物理冲突核对）
export interface ItemTrajectory {
  id: number;
  itemName: string;
  description: string;
  currentHolder: string;
  currentLocation: string;
  status: string;
}

/** T-475：自动刷新的本地持久化键（默认开；关掉就退回手动刷新） */
const AUTO_REFRESH_KEY = 'lizui-auto-refresh-v1';
/** 两次 fs 触发的目录刷新之间至少隔这么久，避免事件风暴把接口打爆 */
const FS_RELOAD_MIN_INTERVAL_MS = 1500;

function _loadAutoRefresh(): boolean {
  try {
    const raw = localStorage.getItem(AUTO_REFRESH_KEY);
    return raw === null ? true : raw === '1';
  } catch {
    return true;
  }
}

/** 模块级：订阅句柄与合并计时器（不进 state，避免无谓重渲染） */
let _fsAutoRefreshUnsub: (() => void) | null = null;
let _fsReloadTimer: ReturnType<typeof setTimeout> | null = null;
let _fsLastReloadAt = 0;

interface NovelState {
  novels: Novel[];
  currentNovel: Novel | null;
  chapters: Chapter[];
  currentChapter: Chapter | null;
  isLoading: boolean;
  isInitialized: boolean;

  // ProseForge state
  guardResults: GuardCheckResult | null;
  guardLoading: boolean;
  arcResult: ArcCheckResult | null;
  arcLoading: boolean;
  voicePacks: VoicePack[];
  activeVoicePack: VoicePack | null;
  voiceLoading: boolean;
  outlineVersions: OutlineVersion[];
  currentOutline: OutlineVersion | null;
  outlineLoading: boolean;
  revisionResult: RevisionResult | null;
  revisionLoading: boolean;

  // Actions
  setNovels: (novels: Novel[]) => void;
  addNovel: (novel: Omit<Novel, 'id' | 'createdAt' | 'updatedAt'>) => Promise<Novel | null>;
  updateNovel: (id: string, data: Partial<Novel>) => Promise<boolean>;
  deleteNovel: (id: string) => Promise<boolean>;
  batchDeleteNovels: (ids: string[]) => Promise<boolean>;
  setCurrentNovel: (novel: Novel | null) => void;

  setChapters: (chapters: Chapter[]) => void;
  addChapter: (chapter: Omit<Chapter, 'id' | 'createdAt' | 'updatedAt'>) => Promise<Chapter | null>;
  updateChapter: (id: string, data: Partial<Chapter>) => Promise<boolean>;
  deleteChapter: (id: string) => Promise<boolean>;
  setCurrentChapter: (chapter: Chapter | null) => void;

  setLoading: (loading: boolean) => void;

  // 数据加载（优先从后端API，失败则回退到IndexedDB）
  loadNovels: () => Promise<void>;
  /** 返回 false = 接口失败且无本地缓存兜底（调用方须明示失败，不得报假空态）；其余 true */
  loadChapters: (novelId: string) => Promise<boolean>;
  // 强制刷新章节列表（用于点击章节失败时自动恢复）
  forceRefreshChapters: (novelId: string) => Promise<Chapter[]>;
  // 直接设置章节（用于从详情页跳转时避免重复请求）
  setChaptersDirect: (novelId: string, chapters: Chapter[]) => void;

  /* ---- T-475：目录/文件变更自动刷新（域C D1-6）----
     契约：收到推送只刷「受影响的那一部分」——当前作品的章节列表（一次
     /novel/{id}/chapters），不整树重拉；正在编辑的章节被外部改动时只置
     externalChange 提示位，**绝不**改写编辑器内容。 */
  autoRefresh: boolean;
  fsChangeAt: number | null;
  fsChangeBatches: number;
  fsReloadAt: number | null;
  externalChange: { chapterId: string; at: number } | null;
  setAutoRefresh: (on: boolean) => void;
  /** 订阅变更推送（幂等）；返回退订函数 */
  startAutoRefresh: () => () => void;
  applyFsChange: (message: FsChangeMessage) => void;
  /** 比对服务端正文与编辑器当前正文；不一致 ⇒ 置提示位并返回 true */
  detectExternalChange: (chapterId: string, currentText: string) => Promise<boolean>;
  ackExternalChange: () => void;
  // 同步本地数据到后端（用于迁移）
  syncToBackend: () => Promise<void>;

  // ProseForge actions
  runGuardCheck: (text: string, chapterNo: number, mode?: string) => Promise<void>;
  runArcCheck: (novelId: number | string, checkTypes?: string[]) => Promise<void>;
  loadVoicePacks: () => Promise<void>;
  applyVoicePack: (packId: string) => Promise<void>;
  loadOutlines: (novelId: number | string) => Promise<void>;
  loadCurrentOutline: (novelId: number | string) => Promise<void>;
  addOutline: (novelId: number | string, content: string, title?: string, genre?: string) => Promise<void>;
  switchOutline: (novelId: number | string, outlineId: string) => Promise<void>;
  runRevision: (text: string, findings?: any[]) => Promise<void>;
  runFullRevision: (text: string, agentOutput?: Record<string, any>) => Promise<void>;
  syncOfflineChanges: () => Promise<number>;

  // V10 增量：无损预览沙盒
  tempDraftContent: string | null;
  isDraftPreviewing: boolean;
  previewDiff: DraftPreviewDiff | null;

  // V10 Actions
  setTempDraft: (content: string | null, diff?: DraftPreviewDiff) => void;
  applyDraft: () => void;
  discardDraft: () => void;

  // V17: TrustDialog 审批流状态
  trustDialogId: string | null;
  trustDialogDiff: TrustDialogDiff | null;
  isTrustDialogOpen: boolean;
  openTrustDialog: (dialogId: string, diff: TrustDialogDiff) => void;
  closeTrustDialog: () => void;

  // V22.7: 物品轨迹（道具与时空轨迹面板）
  itemTrajectories: ItemTrajectory[];
  itemTrajectoriesLoading: boolean;
  fetchItemTrajectories: (novelId: string) => Promise<void>;
  createItemTrajectory: (novelId: string, data: Partial<Omit<ItemTrajectory, 'id'>> & { itemName: string }) => Promise<boolean>;
  updateItemTrajectory: (id: number, data: Partial<Omit<ItemTrajectory, 'id'>>) => Promise<boolean>;
  deleteItemTrajectory: (id: number) => Promise<boolean>;
}

// 后端数据格式转换（snake_case -> camelCase）
const backendToNovel = (data: any): Novel => ({
  id: String(data.id),
  title: data.title,
  author: data.author || '',
  genre: data.genre ? data.genre.split(',').filter(Boolean) : [],
  tags: data.tags || [],
  status: data.status || 'draft',
  wordCount: data.word_count || 0,
  chapterCount: data.chapter_count || 0,
  createdAt: data.created_at,
  updatedAt: data.updated_at,
  description: data.description,
  cover: data.cover_url || data.coverUrl || data.cover || undefined,
  // 书架严查1：卡片/封面工作室读 coverUrl，只存 cover 会让真封面在书架永不显示
  coverUrl: data.cover_url || data.coverUrl || data.cover || undefined,
});

// 前端数据格式转换（camelCase -> snake_case）
const novelToBackend = (novel: Partial<Novel>): any => ({
  title: novel.title,
  author: novel.author,
  genre: Array.isArray(novel.genre) ? novel.genre.join(',') : novel.genre,
  tags: novel.tags,
  status: novel.status,
  description: novel.description,
});

// 后端章节格式转换
const backendToChapter = (data: any): Chapter => ({
  id: String(data.id),
  novelId: String(data.novel_id),
  volumeId: data.volume_id || 'vol-1',
  title: data.title,
  content: data.content || '',
  wordCount: data.word_count || 0,
  status: data.status || 'draft',
  order: data.chapter_number || 0,
  createdAt: data.created_at,
  updatedAt: data.updated_at,
  summary: data.summary || '',
});

// 前端章节格式转换
const chapterToBackend = (chapter: Partial<Chapter>) => ({
  title: chapter.title,
  content: chapter.content,
  chapter_number: chapter.order,
  status: chapter.status,
  volume_id: chapter.volumeId || 'vol-1',
});

// 方案C：currentNovel 持久化到 sessionStorage，确保返回书架/刷新后仍保持活跃上下文
const CURRENT_NOVEL_SESSION_KEY = 'currentNovel_session';
function _loadPersistedNovel(): Novel | null {
  try {
    const raw = sessionStorage.getItem(CURRENT_NOVEL_SESSION_KEY);
    return raw ? JSON.parse(raw) as Novel : null;
  } catch {
    return null;
  }
}

// 切书秒开内存缓存：按 novelId 隔离存储已加载章节与章节正文，避免切书反复全表扫描 IndexedDB / 等待网络
const chaptersByNovelCache = new Map<string, Chapter[]>();
const chapterContentCache = new Map<string, string>();
const inFlightChapterLoads = new Map<string, Promise<boolean>>();
const MAX_CONTENT_CACHE_ENTRIES = 60;

function contentCacheKey(novelId: string, chapterId: string): string {
  return `${String(novelId)}:${String(chapterId)}`;
}

export function getCachedChapterContent(novelId: string, chapterId: string): string | undefined {
  if (!novelId || !chapterId) return undefined;
  return chapterContentCache.get(contentCacheKey(novelId, chapterId));
}

export function setCachedChapterContent(novelId: string, chapterId: string, content: string): void {
  if (!novelId || !chapterId) return;
  const key = contentCacheKey(novelId, chapterId);
  if (chapterContentCache.size >= MAX_CONTENT_CACHE_ENTRIES && !chapterContentCache.has(key)) {
    const oldestKey = chapterContentCache.keys().next().value;
    if (oldestKey) chapterContentCache.delete(oldestKey);
  }
  chapterContentCache.set(key, content);
  // 同步更新内存中对应章节对象，保证后续渲染与缓存一致
  const cachedList = chaptersByNovelCache.get(String(novelId));
  if (cachedList) {
    chaptersByNovelCache.set(
      String(novelId),
      cachedList.map((c) => (String(c.id) === String(chapterId) ? { ...c, content } : c)),
    );
  }
}

export const useNovelStore = create<NovelState>()((set, get) => ({
  novels: [],
  currentNovel: _loadPersistedNovel(),
  chapters: [],
  currentChapter: null,
  isLoading: false,
  isInitialized: false,

  // T-475：自动刷新（默认开）
  autoRefresh: _loadAutoRefresh(),
  fsChangeAt: null,
  fsChangeBatches: 0,
  fsReloadAt: null,
  externalChange: null,

  guardResults: null,
  guardLoading: false,
  arcResult: null,
  arcLoading: false,
  voicePacks: [],
  activeVoicePack: null,
  voiceLoading: false,
  outlineVersions: [],
  currentOutline: null,
  outlineLoading: false,
  revisionResult: null,
  revisionLoading: false,

  setNovels: (novels) => set({ novels }),

  addNovel: async (novelData) => {
    set({ isLoading: true });
    try {
      // 先创建本地小说对象
      const now = new Date().toISOString();
      const localNovel: Novel = {
        id: String(Date.now()),
        title: novelData.title || '',
        author: novelData.author || '',
        genre: novelData.genre || [],
        tags: novelData.tags || [],
        status: novelData.status || 'draft',
        wordCount: novelData.wordCount || 0,
        chapterCount: novelData.chapterCount || 0,
        createdAt: now,
        updatedAt: now,
        description: novelData.description,
        cover: novelData.cover,
      };
      
      // 先保存到本地状态，确保用户能立即看到
      set((state) => ({ novels: [localNovel, ...state.novels] }));
      await put(STORES.NOVELS, localNovel);
      
      let finalNovel: Novel | null = localNovel;
      
      // 然后尝试同步到后端 (P1-002 极简模式透传)
      try {
        const backendPayload: any = novelToBackend(novelData);
        if ((novelData as any)._mode) backendPayload._mode = (novelData as any)._mode;
        const response = await novelApi.create(backendPayload);
        if (response.code === 0 && response.data) {
          const serverNovel = backendToNovel(response.data);
          finalNovel = serverNovel;
          // 更新为服务器返回的ID和其他字段
          set((state) => ({
            novels: state.novels.map((n) => (n.id === localNovel.id ? serverNovel : n)),
          }));
          await put(STORES.NOVELS, serverNovel);
          await remove(STORES.NOVELS, localNovel.id);
        } else {
          // 后端返回非成功状态码，清理本地临时记录避免残留
          console.warn('Backend returned non-zero code:', response);
          set((state) => ({
            novels: state.novels.filter((n) => n.id !== localNovel.id),
          }));
          await remove(STORES.NOVELS, localNovel.id);
          finalNovel = null;
        }
      } catch (apiError) {
        console.warn('Backend API failed, novel saved locally only:', apiError);
        message.warning('服务器连接失败，作品已保存到本地，稍后请手动同步');
      }
      
      // 自动创建第一章（仅当后端同步成功时）
      if (finalNovel) {
        try {
          const firstChapter = await get().addChapter({
            novelId: finalNovel.id,
            volumeId: 'vol-1',
            title: '第一章',
            content: '',
            wordCount: 0,
            status: 'draft',
            order: 1,
          });
          if (firstChapter) {
            message.success('作品创建成功，已自动创建第一章');
          }
        } catch (chapterError) {
          console.warn('自动创建第一章失败:', chapterError);
        }
      }
      
      return finalNovel;
    } catch (error) {
      console.error('Failed to create novel:', error);
      message.error('创建作品失败');
      return null;
    } finally {
      set({ isLoading: false });
    }
  },

  updateNovel: async (id, data) => {
    try {
      const response = await novelApi.update(id, novelToBackend(data));
      if (response.code === 0) {
        set((state) => ({
          novels: state.novels.map((n) => (n.id === id ? { ...n, ...data } : n)),
        }));
        // 更新IndexedDB缓存
        const novel = get().novels.find((n) => n.id === id);
        if (novel) {
          await put(STORES.NOVELS, { ...novel, ...data });
        }
        return true;
      }
      throw new Error(response.message);
    } catch (error) {
      console.error('Failed to update novel:', error);
      message.error('更新作品失败');
      return false;
    }
  },

  deleteNovel: async (id) => {
    // === 乐观更新：立即从 UI 移除，API 在后台执行 ===
    const prevNovels = get().novels;
    const prevChapters = get().chapters;
    const prevCurrentNovel = get().currentNovel;

    // 立即更新 UI 状态（0ms 响应）
    chaptersByNovelCache.delete(String(id));
    for (const k of Array.from(chapterContentCache.keys())) {
      if (k.startsWith(`${String(id)}:`)) chapterContentCache.delete(k);
    }
    set((state) => ({
      novels: state.novels.filter((n) => n.id !== id),
      chapters: state.chapters.filter((c) => c.novelId !== id),
      currentNovel: state.currentNovel?.id === id ? null : state.currentNovel,
    }));

    try {
      const response = await novelApi.delete(id);
      if (response.code === 0) {
        // 后台清理 IndexedDB 缓存（不阻塞 UI）
        const chaptersToDelete = prevChapters.filter((c) => c.novelId === id);
        Promise.all([
          remove(STORES.NOVELS, id),
          ...chaptersToDelete.map((c) => remove(STORES.CHAPTERS, c.id)),
        ]).catch((e) => console.warn('IndexedDB 清理失败:', e));
        return true;
      }
      throw new Error(response.message);
    } catch (error) {
      // 回滚状态
      set({ novels: prevNovels, chapters: prevChapters, currentNovel: prevCurrentNovel });
      console.error('Failed to delete novel:', error);
      message.error('删除作品失败');
      return false;
    }
  },

  batchDeleteNovels: async (ids) => {
    // === 乐观更新：立即从 UI 移除 ===
    const prevNovels = get().novels;
    const prevCurrentNovel = get().currentNovel;
    const idSet = new Set(ids);

    // 立即更新 UI 状态
    set((state) => ({
      novels: state.novels.filter((n) => !idSet.has(n.id)),
      currentNovel: state.currentNovel && idSet.has(state.currentNovel.id) ? null : state.currentNovel,
    }));

    try {
      const response = await novelApi.batchDelete(ids);
      if (response.code === 0) {
        const deletedIds = response.data?.deleted_ids || ids;
        // 后台清理 IndexedDB
        Promise.all(deletedIds.map((id: string) => remove(STORES.NOVELS, id)))
          .catch((e) => console.warn('IndexedDB 批量清理失败:', e));
        return true;
      }
      throw new Error(response.message);
    } catch (error) {
      // 回滚状态
      set({ novels: prevNovels, currentNovel: prevCurrentNovel });
      console.error('Failed to batch delete novels:', error);
      message.error('批量删除失败');
      return false;
    }
  },

  setCurrentNovel: (novel) => {
    const prevNovel = get().currentNovel;
    const isDifferent = prevNovel?.id !== novel?.id;

    if (isDifferent) {
      // 切换到不同作品时：先彻底隔离前一作品的章节/大纲/审读缓存；
      // 若新作品已在内存中缓存过自己的章节，直接 0ms 瞬时挂上，绝不串书
      const nextCachedChapters = novel ? (chaptersByNovelCache.get(String(novel.id)) ?? []) : [];
      set({
        currentNovel: novel,
        chapters: nextCachedChapters,
        currentChapter: null,
        guardResults: null,
        arcResult: null,
        outlineVersions: [],
        currentOutline: null,
        revisionResult: null,
        itemTrajectories: [],
        tempDraftContent: null,
        isDraftPreviewing: false,
        previewDiff: null,
        trustDialogId: null,
        trustDialogDiff: null,
        isTrustDialogOpen: false,
        externalChange: null,
      });

      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('novel:switched', { detail: { novelId: novel?.id } }));
      }
    } else {
      set({ currentNovel: novel });
    }

    // 同步持久化到 sessionStorage
    try {
      if (novel) {
        sessionStorage.setItem(CURRENT_NOVEL_SESSION_KEY, JSON.stringify(novel));
      } else {
        sessionStorage.removeItem(CURRENT_NOVEL_SESSION_KEY);
      }
    } catch {
      // sessionStorage 不可用时静默降级
    }
  },

  setChapters: (chapters) => set({ chapters }),

  addChapter: async (chapterData) => {
    try {
      const response = await novelApi.createChapter(chapterData.novelId, chapterToBackend(chapterData));
      if (response.code === 0) {
        const newChapter = backendToChapter(response.data);
        set((state) => {
          const nextChapters = [...state.chapters, newChapter];
          chaptersByNovelCache.set(
            String(chapterData.novelId),
            nextChapters.filter((c) => String(c.novelId) === String(chapterData.novelId)),
          );
          return { chapters: nextChapters };
        });
        if (newChapter.content) {
          setCachedChapterContent(newChapter.novelId, newChapter.id, newChapter.content);
        }
        // 更新小说章节数
        const novel = get().novels.find((n) => n.id === chapterData.novelId);
        if (novel) {
          const newCount = (novel.chapterCount || 0) + 1;
          await get().updateNovel(chapterData.novelId, { chapterCount: newCount });
        }
        await put(STORES.CHAPTERS, newChapter);
        return newChapter; // 返回新创建的章节
      }
      throw new Error(response.message);
    } catch (error) {
      console.error('Failed to create chapter:', error);
      message.error('创建章节失败');
      return null;
    }
  },

  updateChapter: async (id, data) => {
    const chapter = get().chapters.find((c) => c.id === id);
    if (!chapter) return false;

    const previousChapters = get().chapters;
    const merged = { ...chapter, ...data };
    if (data.content !== undefined) {
      setCachedChapterContent(chapter.novelId, id, data.content);
    }
    set((state) => {
      const nextChapters = state.chapters.map((c) => (c.id === id ? merged : c));
      chaptersByNovelCache.set(
        String(chapter.novelId),
        nextChapters.filter((c) => String(c.novelId) === String(chapter.novelId)),
      );
      return { chapters: nextChapters };
    });
    put(STORES.CHAPTERS, merged).catch((e) => console.warn('[NovelStore] IDB 写单章失败:', e));

    try {
      const response = await novelApi.updateChapter(chapter.novelId, id, chapterToBackend(data));
      if (response.code === 0) {
        return true;
      }
      throw new Error(response.message);
    } catch (error) {
      set({ chapters: previousChapters });
      await put(STORES.CHAPTERS, chapter);
      message.error('章节更新失败，已恢复原状态');
      return false;
    }
  },

  deleteChapter: async (id) => {
    try {
      const chapter = get().chapters.find((c) => c.id === id);
      if (!chapter) return false;
      
      const response = await novelApi.deleteChapter(chapter.novelId, id);
      if (response.code === 0) {
        chapterContentCache.delete(contentCacheKey(chapter.novelId, id));
        set((state) => {
          const nextChapters = state.chapters.filter((c) => c.id !== id);
          chaptersByNovelCache.set(
            String(chapter.novelId),
            nextChapters.filter((c) => String(c.novelId) === String(chapter.novelId)),
          );
          return { chapters: nextChapters };
        });
        // 更新小说章节数
        const novel = get().novels.find((n) => n.id === chapter.novelId);
        if (novel && novel.chapterCount > 0) {
          await get().updateNovel(chapter.novelId, { chapterCount: novel.chapterCount - 1 });
        }
        await remove(STORES.CHAPTERS, id);
        return true;
      }
      throw new Error(response.message);
    } catch (error) {
      console.error('Failed to delete chapter:', error);
      message.error('删除章节失败');
      return false;
    }
  },

  setCurrentChapter: (chapter) => set({ currentChapter: chapter }),

  setLoading: (isLoading) => set({ isLoading }),

  loadNovels: async () => {
    // 1. 极致秒开：优先从 IndexedDB 瞬间拉取本地已有缓存（<5ms），首屏立即可见不白等
    try {
      const cached = await getAll<Novel>(STORES.NOVELS);
      if (cached && cached.length > 0) {
        const sortedCached = cached.sort((a, b) => new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime());
        const existingCur = get().currentNovel;
        const validCur = existingCur && sortedCached.find((n: Novel) => n.id === existingCur.id) ? existingCur : sortedCached[0];
        set({ novels: sortedCached, currentNovel: validCur, isInitialized: true, isLoading: false });
      } else {
        set({ isLoading: true });
      }
    } catch (cacheErr) {
      console.warn('[NovelStore] IndexedDB 预取异常:', cacheErr);
      set({ isLoading: true });
    }

    // 2. 后台同步：静默向后端对齐最新作品列表，不阻塞界面交互
    try {
      let response: any = null;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          response = await novelApi.list(undefined, {
            timeout: 3000,
            headers: { 'X-Silent-Error': '1' },
          });
          break;
        } catch (error) {
          const status = (error as any)?.response?.status;
          const retriable = !status || status === 502 || status === 503 || status === 504;
          if (!retriable || attempt === 2) throw error;
          await new Promise((resolve) => setTimeout(resolve, 300 * (attempt + 1)));
        }
      }
      const novelsRaw = response?.data?.novels || response?.novels || response?.items || response?.data?.items || [];
      const novels = novelsRaw.map((n: any) => backendToNovel(n));

      const existingCurrent = get().currentNovel;
      const validCurrent = existingCurrent && novels.find((n: Novel) => n.id === existingCurrent.id) ? existingCurrent : (novels[0] || null);
      set({ novels: novels, currentNovel: validCurrent, isInitialized: true });

      // 同步更新 IndexedDB 缓存（书架严查1：后端已删/进回收站的书要从缓存清掉，
      // 原只 put 不删，刷新先闪幽灵书、后端连不上时幽灵书常驻）
      if (novels.length > 0) {
        const liveIds = new Set(novels.map((n: Novel) => n.id));
        try {
          const cachedNovels = await getAll<Novel>(STORES.NOVELS);
          await Promise.all(cachedNovels.filter((n) => !liveIds.has(n.id)).map((n) => remove(STORES.NOVELS, n.id)));
        } catch (cleanError) {
          console.warn('清理 IndexedDB 过期作品失败:', cleanError);
        }
        await Promise.all(novels.map((novel: Novel) => put(STORES.NOVELS, novel)));
      } else {
        try {
          const cachedNovels = await getAll<Novel>(STORES.NOVELS);
          await Promise.all(cachedNovels.map((n) => remove(STORES.NOVELS, n.id)));
        } catch (cleanError) {
          console.warn('清理 IndexedDB 缓存失败:', cleanError);
        }
      }
    } catch (error) {
      console.warn('[NovelStore] 后端同步暂未连接，保留本地离线数据:', error);
      // 若此前未从 IndexedDB 取出数据，尝试再次保底回退
      if (get().novels.length === 0) {
        try {
          const novels = await getAll<Novel>(STORES.NOVELS);
          set({
            novels: novels.sort((a, b) => new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime()),
            isInitialized: true,
          });
        } catch (idbError) {
          console.error('Failed to load from IndexedDB:', idbError);
          set({ isInitialized: true });
        }
      }
    } finally {
      set({ isLoading: false });
    }
  },

  loadChapters: async (novelId) => {
    const nid = String(novelId);
    if (!nid) return false;

    // 去重：同一本书正在加载时复用在途 Promise，避免顶栏切书 + 路由切换双发请求
    const existingFlight = inFlightChapterLoads.get(nid);
    if (existingFlight) return existingFlight;

    const run = (async (): Promise<boolean> => {
      // 1. 内存缓存 0ms 秒开；未命中再按 novelId 索引查 IndexedDB（禁止全表扫描 getAll）
      let localCached = chaptersByNovelCache.get(nid) || [];
      if (localCached.length === 0) {
        try {
          localCached = await getByIndex<Chapter>(STORES.CHAPTERS, 'novelId', nid);
          if (localCached.length > 0) {
            chaptersByNovelCache.set(nid, localCached);
          }
        } catch (idbErr) {
          console.warn('[NovelStore] 按索引预取章节缓存异常:', idbErr);
        }
      }

      if (localCached.length > 0) {
        // 同步已缓存正文进内存表
        for (const ch of localCached) {
          if (ch.content) setCachedChapterContent(nid, ch.id, ch.content);
        }
        const curId = get().currentNovel?.id;
        if (!curId || String(curId) === nid) {
          set((state) => ({
            chapters: [...state.chapters.filter((c) => String(c.novelId) !== nid), ...localCached],
          }));
        }
      }

      // 2. 后台对齐后端最新章节列表（不阻塞首屏，且保留已有正文缓存避免被空字符串覆写）
      try {
        const response: any = await novelApi.listChapters(nid);
        let chapterList: any[] = [];
        if (Array.isArray(response)) {
          chapterList = response;
        } else if (response && typeof response === 'object') {
          chapterList = response.data?.chapters || response.chapters || (Array.isArray(response.data) ? response.data : []);
        }
        const localById = new Map<string, Chapter>();
        for (const c of localCached) localById.set(String(c.id), c);

        const chapters = chapterList.map((raw) => {
          const mapped = backendToChapter(raw);
          const cachedText = getCachedChapterContent(nid, mapped.id) || localById.get(mapped.id)?.content || '';
          return mapped.content ? mapped : (cachedText ? { ...mapped, content: cachedText } : mapped);
        });

        chaptersByNovelCache.set(nid, chapters);

        // 防止切书竞态：仅当用户仍停留在当前书（或尚未选书）时写入 state.chapters
        const curId = get().currentNovel?.id;
        if (!curId || String(curId) === nid) {
          set((state) => ({
            chapters: [...state.chapters.filter((c) => String(c.novelId) !== nid), ...chapters],
          }));
        }

        // 单事务后台批量写回 IndexedDB，不阻塞切书返回
        if (chapters.length > 0) {
          putBatch(STORES.CHAPTERS, chapters).catch((e) => console.warn('[NovelStore] 批量写章节缓存失败:', e));
        }
        return true;
      } catch (error) {
        console.error('Failed to load chapters from API:', error);
        if (localCached.length === 0) return false;
        if (localCached.length > 0) {
          const curId = get().currentNovel?.id;
          if (!curId || String(curId) === nid) {
            set((state) => ({
              chapters: [...state.chapters.filter((c) => String(c.novelId) !== nid), ...localCached],
            }));
          }
        }
        return true;
      }
    })();

    inFlightChapterLoads.set(nid, run);
    try {
      return await run;
    } finally {
      inFlightChapterLoads.delete(nid);
    }
  },

  // 强制刷新章节列表（用于点击章节失败时自动恢复）
  forceRefreshChapters: async (novelId: string) => {
    const nid = String(novelId);
    try {
      chaptersByNovelCache.delete(nid);
      // 仅按索引清理该小说的章节缓存（避免全表扫描）
      const chaptersToRemove = await getByIndex<Chapter>(STORES.CHAPTERS, 'novelId', nid);
      if (chaptersToRemove.length > 0) {
        await Promise.all(chaptersToRemove.map((c) => remove(STORES.CHAPTERS, c.id)));
      }

      const response: any = await novelApi.listChapters(nid);
      let chapterList: any[] = [];
      if (Array.isArray(response)) {
        chapterList = response;
      } else if (response && typeof response === 'object') {
        chapterList = response.data?.chapters || response.chapters || (Array.isArray(response.data) ? response.data : []);
      }
      const chapters = chapterList.map(backendToChapter);
      chaptersByNovelCache.set(nid, chapters);

      set((state) => ({
        chapters: [...state.chapters.filter((c) => String(c.novelId) !== nid), ...chapters],
      }));

      if (chapters.length > 0) {
        putBatch(STORES.CHAPTERS, chapters).catch((e) => console.warn('[NovelStore] 强制刷新写缓存失败:', e));
      }

      return chapters;
    } catch (error) {
      console.error('Failed to force refresh chapters:', error);
      throw error;
    }
  },

  setChaptersDirect: (novelId, chapters) => {
    const nid = String(novelId);
    chaptersByNovelCache.set(nid, chapters);
    set((state) => ({
      chapters: [...state.chapters.filter((c) => String(c.novelId) !== nid), ...chapters],
    }));
    // 单事务异步批量写入缓存，不阻塞 UI
    if (chapters.length > 0) {
      putBatch(STORES.CHAPTERS, chapters).catch((e) => console.warn('[NovelStore] 直接写章节缓存失败:', e));
    }
  },

  /* ================= T-475：目录/文件变更自动刷新 ================= */

  setAutoRefresh: (on) => {
    try {
      localStorage.setItem(AUTO_REFRESH_KEY, on ? '1' : '0');
    } catch (err) {
      console.warn('[NovelStore] 自动刷新偏好未落盘:', err);
    }
    set({ autoRefresh: on });
  },

  startAutoRefresh: () => {
    fsWatch.start();
    if (_fsAutoRefreshUnsub) return _fsAutoRefreshUnsub;
    const unsubscribe = fsWatch.subscribe((message) => {
      useNovelStore.getState().applyFsChange(message);
    });
    _fsAutoRefreshUnsub = () => {
      unsubscribe();
      _fsAutoRefreshUnsub = null;
    };
    return _fsAutoRefreshUnsub;
  },

  applyFsChange: (message) => {
    // 开关关掉 ⇒ 一条都不理（验收 d：不再自动更新，只能手动刷）
    if (!get().autoRefresh) return;
    const total = message?.batch?.total ?? 0;
    if (total <= 0) return;
    set((state) => ({
      fsChangeAt: message.ts,
      fsChangeBatches: state.fsChangeBatches + 1,
    }));
    const novelId = get().currentNovel?.id || get().chapters[0]?.novelId || '';
    if (!novelId) return;
    // 只刷当前这一个作品的章节列表（一次 /novel/{id}/chapters），不整树重拉；
    // 节流窗口内到达的推送只记时间戳，不叠加请求 —— 200 文件风暴也只落一次。
    if (_fsReloadTimer) return;
    const wait = Math.max(0, FS_RELOAD_MIN_INTERVAL_MS - (Date.now() - _fsLastReloadAt));
    _fsReloadTimer = setTimeout(() => {
      _fsReloadTimer = null;
      _fsLastReloadAt = Date.now();
      set({ fsReloadAt: _fsLastReloadAt });
      void useNovelStore.getState().loadChapters(novelId);
    }, wait);
  },

  detectExternalChange: async (chapterId, currentText) => {
    if (!chapterId) return false;
    const chapter = get().chapters.find((c) => String(c.id) === String(chapterId));
    const novelId = chapter?.novelId || get().currentNovel?.id;
    if (!novelId) return false;
    try {
      const res: any = await client.get(`/novel/${novelId}/chapters/${chapterId}`);
      const data = res?.data || res;
      if (data?.content === undefined) return false;
      if (String(data.content ?? '') === String(currentText ?? '')) return false;
      // 只置提示位：绝不动编辑器内容（不许静默覆盖用户正在写的东西）
      set({ externalChange: { chapterId: String(chapterId), at: Date.now() } });
      return true;
    } catch (err) {
      console.warn('[NovelStore] 外部改动比对失败:', err);
      return false;
    }
  },

  ackExternalChange: () => set({ externalChange: null }),

  // 将本地IndexedDB数据同步到后端（用于数据迁移）
  syncToBackend: async () => {
    set({ isLoading: true });
    try {
      const localNovels = await getAll<Novel>(STORES.NOVELS);
      const localChapters = await getAll<Chapter>(STORES.CHAPTERS);
      
      let successCount = 0;
      for (const novel of localNovels) {
        try {
          const response = await novelApi.create(novelToBackend(novel));
          if (response.code === 0) {
            const newNovelId = response.data.id;
            successCount++;

            // 同步该小说的章节
            const novelChapters = localChapters.filter((c) => c.novelId === novel.id);
            for (const chapter of novelChapters) {
              try {
                await novelApi.createChapter(String(newNovelId), {
                  ...chapterToBackend(chapter),
                  content: chapter.content,
                });
              } catch (e) {
                console.error('Failed to sync chapter:', e);
              }
            }
          }
        } catch (e) {
          console.error('Failed to sync novel:', e);
        }
      }
      
      message.success(`成功同步 ${successCount}/${localNovels.length} 本作品到服务器`);
      // 重新加载
      await get().loadNovels();
    } catch (error) {
      console.error('Sync failed:', error);
      message.error('同步失败');
    } finally {
      set({ isLoading: false });
    }
  },

  runGuardCheck: async (text, chapterNo, mode = 'standard') => {
    set({ guardLoading: true });
    try {
      const res = await guardApi.check(text, chapterNo, mode);
      set({ guardResults: res.data, guardLoading: false });
    } catch {
      set({ guardLoading: false });
    }
  },

  runArcCheck: async (novelId, checkTypes) => {
    set({ arcLoading: true });
    try {
      const res = await arcApi.check(novelId, undefined, undefined, checkTypes);
      set({ arcResult: res.data, arcLoading: false });
    } catch {
      set({ arcLoading: false });
    }
  },

  loadVoicePacks: async () => {
    set({ voiceLoading: true });
    try {
      const res = await voiceApi.list();
      set({ voicePacks: res.data.packs || [], voiceLoading: false });
    } catch {
      set({ voiceLoading: false });
    }
  },

  applyVoicePack: async (packId) => {
    try {
      const res = await voiceApi.get(packId);
      set({ activeVoicePack: res.data });
    } catch { /* ignore */ }
  },

  loadOutlines: async (novelId) => {
    set({ outlineLoading: true });
    try {
      const res = await outlineApi.list(novelId);
      set({ outlineVersions: res.data || [], outlineLoading: false });
    } catch {
      set({ outlineLoading: false });
    }
  },

  loadCurrentOutline: async (novelId) => {
    try {
      const res = await outlineApi.current(novelId);
      set({ currentOutline: res.data });
    } catch { /* ignore */ }
  },

  addOutline: async (novelId, content, title, genre) => {
    try {
      await outlineApi.add(novelId, content, title, genre);
      get().loadOutlines(novelId);
    } catch { /* ignore */ }
  },

  switchOutline: async (novelId, outlineId) => {
    try {
      await outlineApi.switch(novelId, outlineId);
      get().loadCurrentOutline(novelId);
    } catch (err) {
      console.error('[useNovelStore] switchOutline 失败:', err);
    }
  },

  runRevision: async (text, findings) => {
    set({ revisionLoading: true });
    try {
      const res = await revisionApi.plan(text, findings || []);
      const actions = res.data.actions;
      if (actions.length > 0) {
        const execRes = await revisionApi.execute(text, actions);
        set({ revisionResult: execRes.data, revisionLoading: false });
      } else {
        set({ revisionResult: null, revisionLoading: false });
      }
    } catch (err) {
      console.error('[useNovelStore] runRevision 失败:', err);
      set({ revisionLoading: false });
    }
  },

  runFullRevision: async (text, agentOutput) => {
    set({ revisionLoading: true });
    try {
      const res = await revisionApi.fullRun(text, agentOutput);
      set({ revisionResult: res.data, revisionLoading: false });
    } catch (err) {
      console.error('[useNovelStore] runFullRevision 失败:', err);
      set({ revisionLoading: false });
    }
  },

  syncOfflineChanges: async () => {
    const { getModifiedChapters, markOfflineModified } = await import('@/utils/idb');
    const modifiedChapters = await getModifiedChapters();
    if (modifiedChapters.length === 0) return 0;
    let syncedCount = 0;
    for (const ch of modifiedChapters) {
      try {
        await outlineApi.add(Number(ch.novelId), ch.content, `[离线草稿] ${ch.title}`);
        await markOfflineModified(ch.id, false);
        syncedCount++;
      } catch (err) {
        console.error(`Failed to sync chapter ${ch.id}:`, err);
      }
    }
    if (syncedCount > 0) {
      message.info(`${syncedCount} 个离线编辑已保存为草稿`);
    }
    return syncedCount;
  },

  // ===== V10 增量：无损预览沙盒 =====
  tempDraftContent: null,
  isDraftPreviewing: false,
  previewDiff: null,

  // ===== V17: TrustDialog 审批流初始状态 =====
  trustDialogId: null,
  trustDialogDiff: null,
  isTrustDialogOpen: false,

  setTempDraft: (content, diff) => set({
    tempDraftContent: content,
    isDraftPreviewing: true,
    previewDiff: diff ?? null,
  }),

  applyDraft: () => {
    const { tempDraftContent, currentChapter } = get();
    if (!tempDraftContent || !currentChapter) return;
    get().updateChapter(currentChapter.id, { content: tempDraftContent })
      .then((success) => {
        if (success) {
          set({ tempDraftContent: null, isDraftPreviewing: false, previewDiff: null });
        }
      })
      .catch((error) => {
        console.error('[useNovelStore] applyDraft 失败:', error);
      });
  },

  discardDraft: () => set({ tempDraftContent: null, isDraftPreviewing: false, previewDiff: null }),

  // ===== V17: TrustDialog 审批流动作 =====
  openTrustDialog: (dialogId: string, diff: TrustDialogDiff) => {
    set({
      trustDialogId: dialogId,
      trustDialogDiff: diff,
      isTrustDialogOpen: true,
    });
  },

  closeTrustDialog: () => {
    set({
      trustDialogId: null,
      trustDialogDiff: null,
      isTrustDialogOpen: false,
    });
  },

  // ===== V22.7: 物品轨迹（道具与时空轨迹面板） =====
  itemTrajectories: [],
  itemTrajectoriesLoading: false,

  fetchItemTrajectories: async (novelId: string) => {
    set({ itemTrajectoriesLoading: true });
    try {
      const { creativeApi } = await import('@/api/creative');
      const res: any = await creativeApi.listItemTrajectories(novelId);
      const list: any[] = Array.isArray(res?.data?.trajectories)
        ? res.data.trajectories
        : Array.isArray(res?.trajectories)
          ? res.trajectories
          : [];
      set({
        itemTrajectories: list.map((t: any) => ({
          id: Number(t?.id ?? 0),
          itemName: String(t?.itemName ?? t?.item_name ?? ''),
          description: String(t?.description ?? ''),
          currentHolder: String(t?.currentHolder ?? t?.current_holder ?? ''),
          currentLocation: String(t?.currentLocation ?? t?.current_location ?? ''),
          status: String(t?.status ?? 'active'),
        })),
      });
    } catch (error) {
      console.error('[useNovelStore] 加载物品轨迹失败:', error);
    } finally {
      set({ itemTrajectoriesLoading: false });
    }
  },

  createItemTrajectory: async (novelId, data) => {
    try {
      const { creativeApi } = await import('@/api/creative');
      await creativeApi.createItemTrajectory({
        novel_id: Number(novelId),
        item_name: data.itemName,
        description: data.description ?? '',
        current_holder: data.currentHolder ?? '',
        current_location: data.currentLocation ?? '',
        status: data.status ?? 'active',
      });
      await get().fetchItemTrajectories(novelId);
      return true;
    } catch (error) {
      console.error('[useNovelStore] 创建物品轨迹失败:', error);
      message.error('创建物品轨迹失败');
      return false;
    }
  },

  updateItemTrajectory: async (id, data) => {
    try {
      const { creativeApi } = await import('@/api/creative');
      const payload: Record<string, string> = {};
      if (data.itemName !== undefined) payload.item_name = data.itemName;
      if (data.description !== undefined) payload.description = data.description;
      if (data.currentHolder !== undefined) payload.current_holder = data.currentHolder;
      if (data.currentLocation !== undefined) payload.current_location = data.currentLocation;
      if (data.status !== undefined) payload.status = data.status;
      await creativeApi.updateItemTrajectory(id, payload);
      set((state) => ({
        itemTrajectories: state.itemTrajectories.map((item) =>
          item.id === id ? { ...item, ...data } : item
        ),
      }));
      return true;
    } catch (error) {
      console.error('[useNovelStore] 更新物品轨迹失败:', error);
      message.error('更新物品轨迹失败');
      return false;
    }
  },

  deleteItemTrajectory: async (id) => {
    try {
      const { creativeApi } = await import('@/api/creative');
      await creativeApi.deleteItemTrajectory(id);
      set((state) => ({
        itemTrajectories: state.itemTrajectories.filter((item) => item.id !== id),
      }));
      return true;
    } catch (error) {
      console.error('[useNovelStore] 删除物品轨迹失败:', error);
      message.error('删除物品轨迹失败');
      return false;
    }
  },
}));
