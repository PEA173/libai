/**
 * useChapterSave — 章节保存逻辑 Hook
 * 从 ChapterEditor.tsx 提取（原行 1003-1111）
 *
 * 职责：
 *  1. cleanChapterTitle 标题去重
 *  2. handleSave 保存章节
 *  3. Ctrl+S 快捷键保存
 *  4. useAutoSave 自动保存
 *  5. beforeunload 刷新前提醒
 */
import { useRef, useEffect, useCallback, useState } from 'react';
import { Editor } from '@tiptap/react';
import { message } from 'antd';
import client from '../../../api/client';
import { discoveryApi } from '../../../api/discovery';
import { useNovelStore, setCachedChapterContent } from '../../../stores/useNovelStore';
import { useAutoSave } from '../../../hooks/useAutoSave';
import { useSettingsStore } from '../../../stores/useSettingsStore';
// P1-9：Ctrl+S 迁入快捷键注册表（chapter.save）
import { useRegisterShortcutHandler } from '../../../hooks/useKeyboardShortcuts';

/* ========== Hook 参数接口 ========== */
export interface UseChapterSaveParams {
  editor: Editor | null;
  localChapterId: string | null;
  localNovelId: string;
  novelId: string | undefined;
  currentNovelId: string | undefined;
  chapterTitle: string;
  saveStatus: EditorSaveStatus;
  setSaveStatus: (status: EditorSaveStatus) => void;
  contentVersion?: number;
  /** 实时内容版本（防抖 state 之外）：飞行中打字立刻可见，防旧回包标 saved */
  getContentVersion?: () => number;
  /** 正文已成功加载进编辑器的章节 id。未加载完（编辑器还是空的）时
   *  绝不保存/快照/beacon——否则离开 flush 会把空编辑器覆写进服务端（实测串稿）。 */
  loadedChapterId?: string | null;
}

/** 保存状态单一真源：error=上次保存失败（草稿在本地、退避重试中），与 unsaved 分开显。 */
export type EditorSaveStatus = 'saved' | 'saving' | 'unsaved' | 'error';

/* ========== Hook 返回值接口 ========== */
export interface UseChapterSaveReturn {
  cleanChapterTitle: (title: string) => string;
  handleSave: () => Promise<void>;
  saveStatusRef: React.MutableRefObject<EditorSaveStatus>;
  /** 上次成功保存到服务端的时间（ISO），状态栏显示用 */
  lastSavedAt: string | null;
  /** 立即保存（切章/离开前 flush 用） */
  flushSave: () => Promise<void>;
}

/* ========== Hook ========== */
export function useChapterSave({
  editor,
  localChapterId,
  localNovelId,
  novelId,
  currentNovelId,
  chapterTitle,
  saveStatus,
  setSaveStatus,
  contentVersion = 0,
  getContentVersion,
  loadedChapterId,
}: UseChapterSaveParams): UseChapterSaveReturn {
  /* ---- 章节标题智能去重 ---- */
  const cleanChapterTitle = useCallback((title: string) => {
    if (!title) return '';
    return title.replace(/^第\s*[\d一二三四五六七八九十百千零两]+\s*[章话卷]\s*/i, '').replace(/^chapter\s*\d+\s*/i, '').trim();
  }, []);

  const saveStatusRef = useRef(saveStatus);
  saveStatusRef.current = saveStatus;
  const currentContentVersionRef = useRef(contentVersion);
  currentContentVersionRef.current = contentVersion;
  const liveVersion = () => getContentVersion?.() ?? currentContentVersionRef.current;
  const localChapterIdRef = useRef(localChapterId);
  localChapterIdRef.current = localChapterId;
  const editorRef = useRef(editor);
  editorRef.current = editor;
  const chapterTitleRef = useRef(chapterTitle);
  chapterTitleRef.current = chapterTitle;
  const loadedChapterIdRef = useRef(loadedChapterId);
  loadedChapterIdRef.current = loadedChapterId;
  const [lastSavedAt, setLastSavedAt] = useState<string | null>(null);
  const inFlightRef = useRef<Promise<void> | null>(null);
  const queuedSaveRef = useRef(false);
  // 最新未保存快照：pagehide/卸载时编辑器可能已销毁，靠它 sendBeacon/keepalive 兜底
  const pendingSnapshotRef = useRef<{ nid: string; chapterId: string; content: string; title: string } | null>(null);

  /* ---- 保存章节 ----
     飞行中再请求保存不丢弃：排队在当前请求结束后用最新内容再存一次。
     保存开始即捕获 (nid, chapterId, content, title) 快照：飞行中切章，
     回包只更新被捕获的那一章、且不把新章状态标成 saved（新字不被旧回包覆盖）。 */
  const handleSave = async (): Promise<void> => {
    if (inFlightRef.current) {
      queuedSaveRef.current = true;
      return inFlightRef.current;
    }
    const run = doSave();
    inFlightRef.current = run;
    try {
      await run;
    } finally {
      inFlightRef.current = null;
      if (queuedSaveRef.current) {
        queuedSaveRef.current = false;
        if (saveStatusRef.current === 'unsaved' || saveStatusRef.current === 'error') {
          await handleSave();
        }
      }
    }
  };

  const contentReady = () =>
    loadedChapterId === undefined || (loadedChapterId !== null && String(loadedChapterId) === String(localChapterId));
  const doSave = async () => {
    // P0-1：有未保存改动却存不了时必须抛错——切章/跳转守卫靠 catch 停在原地，
    // 静默 return 会被当成「已保存」放行切换，未存正文随编辑器清空丢失。
    const hasUnsaved = saveStatusRef.current === 'unsaved' || saveStatusRef.current === 'error';
    if (!contentReady()) {
      if (hasUnsaved) throw new Error('正文尚未加载完成，暂不能保存');
      return; // 正文未加载完：空编辑器不许落盘
    }
    if (!editor || !localChapterId) {
      if (hasUnsaved) throw new Error('编辑器未就绪，未保存改动无法落盘');
      message.warning('请先选择一个章节');
      return;
    }
    const nid = localNovelId || novelId || currentNovelId || '';
    const chapterIdAtStart = String(localChapterId);
    const titleAtStart = chapterTitle;
    if (!nid) {
      message.error('保存失败：未关联作品');
      saveStatusRef.current = 'error';
      setSaveStatus('error');
      throw new Error('保存失败：未关联作品');
    }
    try {
      saveStatusRef.current = 'saving';
      setSaveStatus('saving');
      const content = editor.getHTML();
      const versionAtStart = liveVersion();
      await client.put(`/novel/${nid}/chapters/${chapterIdAtStart}`, {
        content,
        title: titleAtStart,
      });
      setCachedChapterContent(String(nid), chapterIdAtStart, content);
      setLastSavedAt(new Date().toISOString());
      // 飞行中切了章或又打了字：当前编辑面仍是未保存，不许被旧回包标 saved
      const stillSameChapter = String(localChapterIdRef.current || '') === chapterIdAtStart;
      if (stillSameChapter && liveVersion() === versionAtStart) {
        saveStatusRef.current = 'saved';
        setSaveStatus('saved');
        pendingSnapshotRef.current = null;
      } else if (stillSameChapter) {
        saveStatusRef.current = 'unsaved';
        setSaveStatus('unsaved');
      }
      /* 即时保存（B60）：不再每次弹 toast，工具栏/状态栏「已保存」即提示 */

      // 实时静默增量同步至 reader 分析库（基于 SHA256 比对，纯 SQLite 操作，0 Token 开销）
      if (nid) {
        import('../../../reader/api/bridge').then(({ importFromNovel }) => {
          importFromNovel(nid) /* 批2B 自动同步不带用途，不覆盖参考作品标记 */.catch((err) => console.warn('后台章节增量同步异常:', err));
        });
      }

      // 更新缓存与 store 中的章节 content / wordCount / updatedAt / title（防止切章再切回被过期缓存覆盖丢稿）
      // 只更新保存开始时捕获的那一章，飞行中切章不串写新章
      if (chapterIdAtStart) {
        setCachedChapterContent(String(nid), chapterIdAtStart, content);
        const store = useNovelStore.getState();
        const chapters = store.chapters;
        const idx = chapters.findIndex((c: any) => String(c.id) === chapterIdAtStart);
        if (idx >= 0) {
          const now = new Date().toISOString();
          const cleanTitle = titleAtStart.replace(/^第\s*\d+\s*[章话卷]\s*/i, '').replace(/^chapter\s*\d+\s*/i, '').trim() || titleAtStart;
          const plainLen = content.replace(/<[^>]*>/g, '').replace(/\s/g, '').length;
          const updated = [...chapters];
          updated[idx] = {
            ...updated[idx],
            content,
            wordCount: plainLen,
            updatedAt: now,
            title: cleanTitle,
          };
          useNovelStore.setState({ chapters: updated });
        }
      }

      // 静默触发增量发现（不阻塞保存流程）
      discoveryApi.incrementalDiscovery({
        novel_id: nid,
        chapter_id: chapterIdAtStart,
        chapter_title: titleAtStart || `第${chapterIdAtStart}章`,
        html_content: content,
      }).then((res: any) => {
        // 响应拦截器已提取 response.data，res 直接就是 { code, message, data }
        const result = res?.data;
        if (result?.total_items > 0) {
          // 发现了新数据，可以在这里触发红点通知
        }
      }).catch(() => {
        // 静默失败，不影响用户
      });

      // V23: 创作作品增量分析（防抖 15s，creative 才触发）
      if (nid) scheduleIncrementalAnalysis(nid);

    } catch (err) {
      console.error('保存失败:', err);
      message.error('保存失败：草稿已存本地，正在自动重试');
      // 失败态与待保存分开：状态栏显红「保存失败·重试中」，useAutoSave 退避重试
      if (String(localChapterIdRef.current || '') === chapterIdAtStart) {
        saveStatusRef.current = 'error';
        setSaveStatus('error');
      }
      throw err; // Re-throw so useAutoSave knows it failed
    }
  };

  /* ---- Ctrl+S 快捷键保存（P1-9：迁入快捷键注册表 chapter.save） ---- */
  // 旧实现自带 window keydown 监听；现在键位定义/改键/冲突检测都在注册表一份，
  // 本 hook 只在挂载期间提供动作（编辑器在 = 动作在，与旧行为等价）。
  useRegisterShortcutHandler('chapter.save', () => {
    handleSave();
  });

  /* ---- 自动保存：编辑器内容变化后按设置间隔自动保存 ---- */

  useAutoSave(async () => {
    // 仅在有未保存修改时才触发自动保存
    if ((saveStatusRef.current === 'unsaved' || saveStatusRef.current === 'error') && editor && localChapterId) {
      const versionAtSaveStart = liveVersion();
      await handleSave();
      // 如果保存期间用户没有再次打字，状态为 saved；若用户又敲了新字，保持 unsaved 并在下一轮防抖落盘
      const statusAfterSave = saveStatusRef.current as EditorSaveStatus;
      if (liveVersion() > versionAtSaveStart && statusAfterSave === 'saved') {
        saveStatusRef.current = 'unsaved';
        setSaveStatus('unsaved');
      }
    }
  }, [saveStatus, contentVersion], () => {
    if (!editor || !localChapterId || !contentReady()) return null;
    const nid = localNovelId || novelId || currentNovelId || '';
    if (!nid) return null;
    return {
      id: localChapterId,
      content: editor.getHTML(),
      title: chapterTitle,
      novelId: nid,
      updatedAt: new Date().toISOString(),
    };
  }, {
    maxWaitMs: 30_000,
    onError: () => {
      if (saveStatusRef.current !== 'saved') {
        saveStatusRef.current = 'error';
        setSaveStatus('error');
      }
    },
  });

  /* ---- 未保存快照 + 离开兜底（刷新/关页/SPA 卸载） ----
     快照随每次内容版本变化刷新；离开时优先 fetch keepalive PUT（现网端点），
     正文过大（keepalive 约 64KB 上限）改 sendBeacon POST save-beacon 端点。 */
  useEffect(() => {
    if ((saveStatus === 'unsaved' || saveStatus === 'error') && editor && localChapterId && contentReady()) {
      const nid = localNovelId || novelId || currentNovelId || '';
      if (nid) {
        try {
          pendingSnapshotRef.current = {
            nid: String(nid),
            chapterId: String(localChapterId),
            content: editor.getHTML(),
            title: chapterTitle,
          };
        } catch { /* 编辑器销毁中，保留上一份快照 */ }
      }
    }
  }, [saveStatus, contentVersion, editor, localChapterId, localNovelId, novelId, currentNovelId, chapterTitle, loadedChapterId]);

  const beaconFlush = useCallback(() => {
    let snap = pendingSnapshotRef.current;
    if (!snap) return;
    if (loadedChapterIdRef.current !== undefined && String(loadedChapterIdRef.current || '') !== snap.chapterId) return;
    // 快照按防抖版本刷新可能滞后 300ms：离开瞬间编辑器还在就取最新正文
    if (editorRef.current && String(localChapterIdRef.current || '') === snap.chapterId) {
      try {
        snap = { ...snap, content: editorRef.current.getHTML(), title: chapterTitleRef.current };
      } catch { /* 用快照 */ }
    }
    if (saveStatusRef.current !== 'unsaved' && saveStatusRef.current !== 'error' && saveStatusRef.current !== 'saving') return;
    const body = JSON.stringify({ content: snap.content, title: snap.title });
    const putUrl = `/api/novel/${encodeURIComponent(snap.nid)}/chapters/${encodeURIComponent(snap.chapterId)}`;
    try {
      if (body.length <= 60_000) {
        // 与 api/client 同口径带鉴权头：远程/LAN 访问时裸 fetch 会被 401 挡下，
        // 离开兜底就只剩 IDB 草稿（sendBeacon 无法设头，靠后端 HttpOnly cookie）。
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        try {
          const token = localStorage.getItem('token');
          if (token) headers.Authorization = `Bearer ${token}`;
          const pin = sessionStorage.getItem('lizuihaoshi_mobile_token');
          if (pin) headers['X-Libai-Pin'] = pin;
        } catch { /* 存储不可用时裸发，本机回环不要求鉴权 */ }
        void fetch(putUrl, {
          method: 'PUT',
          headers,
          body,
          keepalive: true,
        }).catch(() => { /* 页面已走，IDB 草稿兜底恢复 */ });
      } else if (typeof navigator !== 'undefined' && navigator.sendBeacon) {
        navigator.sendBeacon(
          `${putUrl}/save-beacon`,
          new Blob([body], { type: 'application/json' }),
        );
      }
    } catch { /* IDB 草稿兜底 */ }
  }, []);

  useEffect(() => {
    const onPageHide = () => beaconFlush();
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      if (saveStatusRef.current === 'unsaved' || saveStatusRef.current === 'error') {
        beaconFlush();
        e.preventDefault();
        e.returnValue = ''; // 触发浏览器原生提示
      }
    };
    window.addEventListener('pagehide', onPageHide);
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      window.removeEventListener('beforeunload', handleBeforeUnload);
      // SPA 导航离开（卸载）：useAutoSave 卸载 flush 之外再加一层 beacon 兜底
      beaconFlush();
    };
  }, [beaconFlush]);

  /* ---- V23 创作作品增量分析（防抖 15s） ----
   * 保存章节后：若该书已桥接为「创作作品」（purpose=creative），
   * 防抖 15s 后同步最新章节并仅分析该章（增量，不重跑全书）。
   * 参考作品（purpose=reference）永不自动分析，零 LLM 成本。
   * 关闭云端自动分析策略时，云端模型环境下跳过（避免静默消耗云端用量）。
   */
  const incrementalTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const scheduleIncrementalAnalysis = useCallback(
    (nid: string) => {
      if (incrementalTimerRef.current) clearTimeout(incrementalTimerRef.current);
      incrementalTimerRef.current = setTimeout(async () => {
        try {
          const { getImportStatus, importFromNovel, readerIdFor } = await import('../../../reader/api/bridge');
          const status = await getImportStatus(nid);
          if (!status?.imported) return; // 未桥接 → 跳过
          if (status.purpose === 'reference') return; // 参考作品永不自动分析
          const autoAnalyzeCloud = useSettingsStore.getState().autoAnalyzeCloud;
          if (!autoAnalyzeCloud) {
            try {
              const resp = await fetch('/api/reader/health');
              const health = await resp.json();
              if (health?.llm_provider === 'openai') return; // 云端模型 → 遵守策略跳过
            } catch {
              return; // 健康检查失败保守跳过
            }
          }
          // 幂等同步最新章节内容（hash 增量）
          await importFromNovel(nid) /* 批2B 自动同步不带用途，不覆盖参考作品标记 */;
          // 定位章节号，仅分析该章（兼容 camelCase / snake_case 字段）
          const store = useNovelStore.getState();
          const ch = store.chapters.find((c: any) => String(c.id) === String(localChapterId));
          const chapterNumber = Number((ch as any)?.chapterNumber ?? (ch as any)?.chapter_number ?? 0);
          if (chapterNumber < 1) return;
          await fetch(`/api/reader/novels/${readerIdFor(nid)}/analyze`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ chapter_start: chapterNumber, chapter_end: chapterNumber }),
          });
          // 增量分析完成：广播 analysisBus，6 个工具页自动刷新
          const { emitAnalysisDone } = await import('../../../reader/lib/analysisBus');
          emitAnalysisDone({ readerNovelId: readerIdFor(nid), chaptersAnalyzed: 1 });
        } catch (e) {
          console.warn('增量分析跳过（不影响保存）:', e);
        }
      }, 15000);
    },
    [localChapterId],
  );

  // 卸载时清理防抖定时器
  useEffect(() => () => {
    if (incrementalTimerRef.current) clearTimeout(incrementalTimerRef.current);
  }, []);

  return { cleanChapterTitle, handleSave, saveStatusRef, lastSavedAt, flushSave: handleSave };
}
