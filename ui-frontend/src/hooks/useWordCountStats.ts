/**
 * useWordCountStats Hook
 * 记事本标准字符统计算法
 *
 * 标准定义：
 * - 文本字数 = 总字符数 - 空格数 - 换行符数
 * - 即：汉字 + 字母 + 数字 + 标点符号 = 正文字数
 * - 空格和换行符不算作正文字数
 */
import { useState, useEffect, useRef, useMemo } from 'react';
import type { Editor } from '@tiptap/react';

export interface NotepadStats {
  total: number;
  textCount: number;
  nonText: number;
  punctuation: number;
  spaces: number;
  newlines: number;
}

export interface WordCountResult {
  chapterStats: NotepadStats;
  totalWordCount: number;
  currentChapterText: string;
}

/**
 * 记事本标准字符统计算法
 * 将 \r\n 归一化为 \n，计算纯文本长度（排除空格和换行符）
 */
export const calculateNotepadStats = (text: string): NotepadStats => {
  if (!text) return { total: 0, textCount: 0, nonText: 0, punctuation: 0, spaces: 0, newlines: 0 };

  // 将回车换行 \r\n 归一化为 \n (记事本标准，算 1 个字符)
  const normalized = text.replace(/\r\n/g, '\n');
  const total = normalized.length;

  // 空白字符与换行符（包含中文全角缩进空格 \u3000 与不换行空格 \u00A0）
  const spaceCount = (normalized.match(/[ \t\u3000\u00A0]/g) || []).length;
  const newlineCount = (normalized.match(/\n/g) || []).length;

  // 非文本字符 = 空格 + 换行符
  const nonText = spaceCount + newlineCount;

  // 标点符号数 (包含全角和半角标点，排除全角与半角空格)
  const punctuationRegex = /[\u3000-\u303F\uFF00-\uFFEF\p{P}\p{S}]/gu;
  const punctuationMatches = normalized.match(punctuationRegex) || [];
  const punctuation = punctuationMatches.filter(char => !/[ \t\n\r\u3000\u00A0]/.test(char)).length;

  // 文本字数 = 总字符数 - 非文本字符数（空格 + 换行符）
  const textCount = total - nonText;

  return { total, textCount, nonText, punctuation, spaces: spaceCount, newlines: newlineCount };
};

/**
 * useWordCountStats Hook
 *
 * @param editor - TipTap 编辑器实例
 * @param selectedChapter - 当前选中的章节 ID
 * @param chapters - 所有章节列表
 * @returns 字数统计结果
 */
export function useWordCountStats(
  editor: Editor | null,
  selectedChapter: string,
  chapters: Array<{ id: string | number; wordCount?: number }>
): WordCountResult {
  // 获取当前章节纯文本内容（响应章节切换和编辑器变化）
  const [currentChapterText, setCurrentChapterText] = useState('');
  const lastContentRef = useRef('');

  useEffect(() => {
    if (!editor) return;

    let debounceTimer: ReturnType<typeof setTimeout> | null = null;

    const updateText = () => {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(() => {
        const text = editor.getText() || '';
        if (text !== lastContentRef.current) {
          lastContentRef.current = text;
          setCurrentChapterText(text);
        }
      }, 500);
    };

    // 立即执行首次更新（解决冷启动显示 0 的问题）
    const text = editor.getText() || '';
    if (text !== lastContentRef.current) {
      lastContentRef.current = text;
      setCurrentChapterText(text);
    }

    /* P1-4：selectionUpdate 只在文档真的变过时才排 getText（内容异步载入
       后选区事件是字数刷新的兜底触发，但光标移动不该全量取文） */
    let lastDoc: unknown = editor.state.doc;
    const updateIfDocChanged = () => {
      if (editor.state.doc === lastDoc) return;
      lastDoc = editor.state.doc;
      updateText();
    };
    editor.on('update', updateIfDocChanged);
    editor.on('selectionUpdate', updateIfDocChanged);

    return () => {
      if (debounceTimer) clearTimeout(debounceTimer);
      editor.off('update', updateIfDocChanged);
      editor.off('selectionUpdate', updateIfDocChanged);
    };
  }, [editor, selectedChapter]);

  // 章节切换时，延迟更新字数（等待内容加载）
  useEffect(() => {
    if (!editor || !selectedChapter) return;

    const timer = setTimeout(() => {
      const text = editor.getText() || '';
      if (text !== lastContentRef.current) {
        lastContentRef.current = text;
        setCurrentChapterText(text);
      }
    }, 300);

    return () => clearTimeout(timer);
  }, [selectedChapter]);

  // 计算当前章节字符统计
  const chapterStats = useMemo(
    () => calculateNotepadStats(currentChapterText),
    [currentChapterText]
  );

  // 计算总字数（其他章节使用数据库 wordCount，当前章节使用实时统计）
  const totalWordCount = useMemo(() => {
    const otherChaptersTotal = chapters
      .filter(ch => String(ch.id) !== String(selectedChapter))
      .reduce((sum, ch) => sum + (ch.wordCount || 0), 0);
    return otherChaptersTotal + chapterStats.textCount;
  }, [chapters, selectedChapter, chapterStats.textCount]);

  return { chapterStats, totalWordCount, currentChapterText };
}

export default useWordCountStats;
