/** 批3C 死控件死代码：上下文关联字数接通对话链 + 死面板/死页已删。 */
import { describe, it, expect } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { buildSmartChapterContext } from '../chapterEditorHelpers';

const SRC = resolve(__dirname, '../../..');
const fakeEditor = (text: string) => ({
  getText: () => text,
  state: { selection: { from: Math.floor(text.length / 2) } },
});

describe('批3C 上下文关联字数真消费', () => {
  it('小档位时三段拼接不超档位量级，大档位带更多', () => {
    const text = '字'.repeat(20000);
    const small = buildSmartChapterContext(fakeEditor(text), 1000);
    const large = buildSmartChapterContext(fakeEditor(text), 30000);
    expect(large.length).toBeGreaterThan(small.length);
    // 1000 档：段长缩放后正文摘录约 ≤1000（另有说明行）
    expect(small.length).toBeLessThan(1400);
  });
  it('全文短于档位时原样带全文', () => {
    expect(buildSmartChapterContext(fakeEditor('短章'), 3000)).toBe('短章');
  });
});

describe('批3C 死文件已删', () => {
  const dead = [
    'views/editor/ChapterSummaryPanel.tsx',
    'views/editor/InspirationRecallPanel.tsx',
    'views/editor/PlotBranchDrawer.tsx',
    'views/editor/ScenePanel.tsx',
    'views/editor/MemePanel.tsx',
    'views/bookshelf/swap.js',
    'components/ranking/RankingInsightDrawer.tsx',
    'views/settings/RankingSourceDiagnosticSection.tsx',
    'reader/components/AnalysisGatePanel.tsx',
    'reader/pages/ConflictsPage.tsx',
    'reader/pages/EncyclopediaPage.tsx',
    'reader/pages/FactionsPage.tsx',
    'reader/pages/GraphPage.tsx',
    'reader/pages/MapPage.tsx',
    'reader/pages/TimelinePage.tsx',
    'reader/pages/StorylineView.tsx',
  ];
  it.each(dead)('%s 不存在', (rel) => {
    expect(existsSync(resolve(SRC, rel))).toBe(false);
  });
  it('扫榜/雷达不再挂永不开的试读与详情弹窗', () => {
    for (const rel of ['views/ranking/Ranking.tsx', 'views/market/MarketRadar.tsx']) {
      const code = readFileSync(resolve(SRC, rel), 'utf-8');
      expect(code).not.toContain('DownloadedNovelDrawer');
      expect(code).not.toContain('FanqieNovelDetailModal');
      expect(code).not.toContain('previewLoading');
    }
  });
});
