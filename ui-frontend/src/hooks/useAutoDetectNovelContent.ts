/**
 * useAutoDetectNovelContent.ts
 * 通用自动检测 Hook：当用户选中一本小说时，自动从后端拉取全部章节内容。
 * 所有核心工具页面共享此 Hook，实现"打开即有内容"的零操作体验。
 */

import { useState, useEffect } from 'react';
import { useNovelStore } from '@/stores/useNovelStore';
import { novelApi } from '@/api/novel';

export interface AutoDetectResult {
  /** 是否正在自动加载 */
  loading: boolean;
  /** 自动加载的小说全文（已填入输入框） */
  fullText: string;
  /** 加载信息（标题、字数、章节数） */
  info: {
    title: string;
    chars: number;
    chapters: number;
    truncated: boolean;
  } | null;
  /** 当前小说标题（用于 UI 展示） */
  novelTitle: string;
  /** 当前小说 ID */
  novelId: string;
  /** 手动重新加载 */
  reload: () => Promise<void>;
}

/**
 * 自动检测当前小说全部内容的 Hook
 *
 * 行为：
 * - 当 currentNovel.id 变化时，自动从后端拉取全部章节正文
 * - 如果输入框已有内容（existingText 非空），则不覆盖
 * - 返回 fullText 供组件使用
 *
 * @param existingText 当前输入框已有的文本（用于判断是否需要覆盖）
 */
export function useAutoDetectNovelContent(existingText: string = ''): AutoDetectResult {
  const currentNovel = useNovelStore((s) => s.currentNovel);

  const [loading, setLoading] = useState(false);
  const [fullText, setFullText] = useState('');
  const [info, setInfo] = useState<AutoDetectResult['info']>(null);

  const novelId = currentNovel?.id || '';
  const novelTitle = currentNovel?.title || '';

  const loadContent = async () => {
    if (!novelId) return;
    setLoading(true);
    try {
      const resp: any = await novelApi.getFullContent(novelId);
      const data = resp?.data || resp;
      if (data?.full_text) {
        setFullText(data.full_text);
        setInfo({
          title: data.novel_title || novelTitle,
          chars: data.total_chars || 0,
          chapters: data.chapter_count || 0,
          truncated: data.truncated || false,
        });
      }
    } catch (e) {
      console.warn('[useAutoDetectNovelContent] 自动加载失败:', e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    // 没有当前小说，或输入框已有内容时不自动加载
    if (!novelId || existingText) return;
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const resp: any = await novelApi.getFullContent(novelId);
        const data = resp?.data || resp;
        if (!cancelled && data?.full_text) {
          setFullText(data.full_text);
          setInfo({
            title: data.novel_title || novelTitle,
            chars: data.total_chars || 0,
            chapters: data.chapter_count || 0,
            truncated: data.truncated || false,
          });
        }
      } catch (e) {
        console.warn('[useAutoDetectNovelContent] 自动加载失败:', e);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [novelId]); // 仅在 novelId 变化时触发

  return {
    loading,
    fullText,
    info,
    novelTitle,
    novelId,
    reload: loadContent,
  };
}
