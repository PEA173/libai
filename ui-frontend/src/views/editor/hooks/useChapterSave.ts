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
import { useRef, useEffect, useCallback } from 'react';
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
  saveStatus: 'saved' | 'saving' | 'unsaved';
  setSaveStatus: (status: 'saved' | 'saving' | 'unsaved') => void;
  contentVersion?: number;
}

/* ========== Hook 返回值接口 ========== */
export interface UseChapterSaveReturn {
  cleanChapterTitle: (title: string) => string;
  handleSave: () => Promise<void>;
  saveStatusRef: React.MutableRefObject<'saved' | 'saving' | 'unsaved'>;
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
}: UseChapterSaveParams): UseChapterSaveReturn {
  /* ---- 章节标题智能去重 ---- */
  const cleanChapterTitle = useCallback((title: string) => {
    if (!title) return '';
    return title.replace(/^第\s*\d+\s*[章话卷]\s*/i, '').replace(/^chapter\s*\d+\s*/i, '').trim();
  }, []);

  /* ---- 保存章节 ---- */
  const handleSave = async () => {
    if (saveStatusRef.current === 'saving') {
      return;
    }
    if (!editor || !localChapterId) {
      message.warning('请先选择一个章节');
      return;
    }
    const nid = localNovelId || novelId || currentNovelId || '';
    if (!nid) {
      message.error('保存失败：未关联作品');
      saveStatusRef.current = 'unsaved';
      setSaveStatus('unsaved');
      return;
    }
    try {
      saveStatusRef.current = 'saving';
      setSaveStatus('saving');
      const content = editor.getHTML();
      await client.put(`/novel/${nid}/chapters/${localChapterId}`, {
        content,
        title: chapterTitle,
      });
      setCachedChapterContent(String(nid), String(localChapterId), content);
      saveStatusRef.current = 'saved';
      setSaveStatus('saved');
      message.success('保存成功');

      // 实时静默增量同步至 reader 分析库（基于 SHA256 比对，纯 SQLite 操作，0 Token 开销）
      if (nid) {
        import('../../../reader/api/bridge').then(({ importFromNovel }) => {
          importFromNovel(nid, 'creative').catch((err) => console.warn('后台章节增量同步异常:', err));
        });
      }

      // 更新缓存与 store 中的章节 content / wordCount / updatedAt / title（防止切章再切回被过期缓存覆盖丢稿）
      if (localChapterId) {
        setCachedChapterContent(String(nid), String(localChapterId), content);
        const store = useNovelStore.getState();
        const chapters = store.chapters;
        const idx = chapters.findIndex((c: any) => String(c.id) === String(localChapterId));
        if (idx >= 0) {
          const now = new Date().toISOString();
          const cleanTitle = chapterTitle.replace(/^第\s*\d+\s*[章话卷]\s*/i, '').replace(/^chapter\s*\d+\s*/i, '').trim() || chapterTitle;
          const plainLen = editor.getText().replace(/\s/g, '').length;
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
        chapter_id: localChapterId,
        chapter_title: chapterTitle || `第${localChapterId}章`,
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
      message.error('保存失败：请检查网络或数据库连接');
      saveStatusRef.current = 'unsaved';
      setSaveStatus('unsaved');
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
  const saveStatusRef = useRef(saveStatus);
  saveStatusRef.current = saveStatus;
  const currentContentVersionRef = useRef(contentVersion);
  currentContentVersionRef.current = contentVersion;

  useAutoSave(async () => {
    // 仅在有未保存修改时才触发自动保存
    if (saveStatusRef.current === 'unsaved' && editor && localChapterId) {
      const versionAtSaveStart = currentContentVersionRef.current;
      await handleSave();
      // 如果保存期间用户没有再次打字，状态为 saved；若用户又敲了新字，保持 unsaved 并在下一轮防抖落盘
      if (currentContentVersionRef.current > versionAtSaveStart) {
        saveStatusRef.current = 'unsaved';
        setSaveStatus('unsaved');
      }
    }
  }, [saveStatus, contentVersion], () => {
    if (!editor || !localChapterId) return null;
    const nid = localNovelId || novelId || currentNovelId || '';
    if (!nid) return null;
    return {
      id: localChapterId,
      content: editor.getHTML(),
      title: chapterTitle,
      novelId: nid,
      updatedAt: new Date().toISOString(),
    };
  });

  /* ---- 浏览器刷新/关闭前提醒保存 ---- */
  useEffect(() => {
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      if (saveStatusRef.current === 'unsaved') {
        e.preventDefault();
        e.returnValue = ''; // 触发浏览器原生提示
      }
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, []);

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
          await importFromNovel(nid, 'creative');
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

  return { cleanChapterTitle, handleSave, saveStatusRef };
}
