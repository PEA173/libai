import { describe, it, expect } from 'vitest';
import { buildNovelCitationChips, citationTarget, type CitationChip } from '../sourceCitations';
import type { ChatSource } from '../../../api/ai';

describe('sourceCitations', () => {
  describe('buildNovelCitationChips', () => {
    it('strips bridge- prefix and outer book brackets', () => {
      const source: ChatSource = {
        type: 'novel',
        novel_id: 'bridge-123',
        novel_title: '《诡秘之主》',
        chapters: [
          {
            chapter: 1,
            chapter_id: 'chap-1',
            title: '绯红',
          },
        ],
      };

      const chips = buildNovelCitationChips(source);
      expect(chips).toHaveLength(1);
      expect(chips[0].novelId).toBe('123');
      expect(chips[0].label).toBe('《诡秘之主》第1章 绯红');
      expect(chips[0].title).toBe('打开《诡秘之主》第1章：绯红');
    });

    it('cleans redundant chapter prefixes in title like "第5章 吊坠初现"', () => {
      const source: ChatSource = {
        type: 'novel',
        novel_id: 10,
        novel_title: '凡人修仙传',
        chapters: [
          {
            chapter: 5,
            chapter_id: 'c-5',
            title: '第5章 吊坠初现',
          },
          {
            chapter: 6,
            chapter_id: 'c-6',
            title: '第六章：惊变',
          },
        ],
      };

      const chips = buildNovelCitationChips(source);
      expect(chips).toHaveLength(2);
      // 应去重，不输出 "第5章 第5章 吊坠初现"
      expect(chips[0].label).toBe('《凡人修仙传》第5章 吊坠初现');
      expect(chips[1].label).toBe('《凡人修仙传》第6章 惊变');
    });

    it('handles placeholder chapter titles like "第5章" without repetition', () => {
      const source: ChatSource = {
        type: 'novel',
        novel_id: '42',
        novel_title: '斗破苍穹',
        chapters: [
          {
            chapter: 5,
            chapter_id: 'c-5',
            title: '第5章',
          },
        ],
      };

      const chips = buildNovelCitationChips(source);
      expect(chips).toHaveLength(1);
      expect(chips[0].label).toBe('《斗破苍穹》第5章');
    });

    it('falls back to single novel chip when chapters array is empty', () => {
      const source: ChatSource = {
        type: 'novel',
        novel_id: 'bridge-99',
        novel_title: '吞噬星空',
      };

      const chips = buildNovelCitationChips(source);
      expect(chips).toHaveLength(1);
      expect(chips[0].novelId).toBe('99');
      expect(chips[0].label).toBe('《吞噬星空》');
      expect(chips[0].title).toBe('打开《吞噬星空》');
    });
  });

  describe('citationTarget', () => {
    it('returns null when novelId is missing to prevent guessing current book', () => {
      const chip: CitationChip = {
        key: 'orphan-chip',
        label: '未知来源',
        title: '未知',
      };
      expect(citationTarget(chip)).toBeNull();
    });

    it('builds editor target with ?chapter= when chapterId is present', () => {
      const chip: CitationChip = {
        key: 'c1',
        label: '《星辰变》第1章',
        title: '打开',
        novelId: 'bridge-100',
        chapterId: 'chap-500',
      };
      expect(citationTarget(chip)).toBe('/chapters/100?chapter=chap-500');
    });

    it('builds novel base route when chapterId is not present', () => {
      const chip: CitationChip = {
        key: 'c2',
        label: '《星辰变》',
        title: '打开',
        novelId: '100',
      };
      expect(citationTarget(chip)).toBe('/chapters/100');
    });
  });
});
