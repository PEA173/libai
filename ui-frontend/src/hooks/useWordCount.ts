import { useMemo } from 'react';

export function useWordCount(text: string) {
  return useMemo(() => {
    if (!text) return { chars: 0, charsNoSpace: 0, words: 0, lines: 0, paragraphs: 0 };
    
    // 中文字符数（含标点）
    const chars = text.length;
    
    // 不含空格的字符数
    const charsNoSpace = text.replace(/\s/g, '').length;
    
    // 词数（中文按字符，英文按空格分词）
    const chineseChars = (text.match(/[\u4e00-\u9fa5]/g) || []).length;
    const englishWords = (text.match(/[a-zA-Z]+/g) || []).length;
    const words = chineseChars + englishWords;
    
    // 行数
    const lines = text.split('\n').filter(line => line.trim()).length;
    
    // 段落数（连续空行分隔）
    const paragraphs = text.split(/\n\s*\n/).filter(p => p.trim()).length;
    
    return { chars, charsNoSpace, words, lines, paragraphs };
  }, [text]);
}

export function formatWordCount(count: { chars: number; words: number }): string {
  if (count.chars >= 10000) {
    return `${(count.chars / 10000).toFixed(1)}万字`;
  }
  return `${count.chars}字`;
}
