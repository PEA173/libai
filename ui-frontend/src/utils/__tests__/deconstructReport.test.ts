import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { coverageReportMarkdown } from '../deconstructReport';

describe('coverageReportMarkdown（批1B 拆书结果不丢弃）', () => {
  it('渲染报告/开篇/节奏并明示降级与缓存', () => {
    const md = coverageReportMarkdown({
      report: { genre_track: '都市重生', selling_points: ['爽点一', '爽点二'] },
      opening: { hook: '开篇钩子' },
      pacing: { avg_chapter_chars: 2500 },
      degraded: ['opening_failed'],
      cached_full: true,
    });
    expect(md).toContain('商业拆解报告');
    expect(md).toContain('都市重生');
    expect(md).toContain('爽点一');
    expect(md).toContain('开篇精拆');
    expect(md).toContain('节奏统计');
    expect(md).toContain('降级');
    expect(md).toContain('历史结果');
  });

  it('无报告成果返回空串不编占位', () => {
    expect(coverageReportMarkdown(null)).toBe('');
    expect(coverageReportMarkdown({})).toBe('');
    expect(coverageReportMarkdown({ report: {} })).toBe('');
  });
});

describe('批1B 源码防回潮', () => {
  const read = (rel: string) => readFileSync(new URL(rel, import.meta.url), 'utf-8');

  it('Ranking 不再编 7 天轨迹/动量 85/写死在读/写死 fanqie 拆书', () => {
    const src = read('../../views/ranking/Ranking.tsx');
    expect(src).not.toContain('momentumScore || 85');
    expect(src).not.toContain('(book.rank || 1) + 8');
    expect(src).not.toContain('}在读');
    expect(src).not.toContain("platform: 'fanqie',");
    expect(src).toContain('暂无历史排位轨迹');
    expect(src).toContain('存拆书报告到灵感箱');
  });

  it('MarketRadar 搜索弹窗有入口、抽样参数不错位、批量评级 await', () => {
    const src = read('../../views/market/MarketRadar.tsx');
    expect(src).toContain('setSearchDrawerOpen(true)');
    expect(src).toContain('undefined, undefined, undefined, depth.sampleWindows');
    expect(src).toContain('await searchAuthor(author, selectedPlatform)');
    expect(src).not.toContain('message.success(`已开始批量评级');
  });

  it('UnifiedSearchBar 批量评级真调端点查段位', () => {
    const src = read('../../components/UnifiedSearchBar.tsx');
    expect(src).toContain("clientV1.get('/ranking/search-author'");
    expect(src).not.toContain('/api/ranking/search?query=');
  });

  it('题材雷达无假趋势线、全网热点明示未联网', () => {
    const src = read('../../components/ranking/TopicHotspotRadarPanel.tsx');
    expect(src).not.toContain('[40, 45, 50, 55, 60]');
    expect(src).toContain('暂无历史趋势');
    expect(src).toContain('未联网核实');
  });

  it('前端刷新定时器不覆盖后端自动同步开关', () => {
    const src = read('../../stores/useRankingStore.ts');
    const start = src.slice(src.indexOf('startAutoSync:'), src.indexOf('fetchSyncConfig:'));
    expect(start).not.toContain('isAutoSync: true');
    expect(start).not.toContain('isAutoSync: false');
  });
});
