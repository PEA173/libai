import { describe, expect, it } from 'vitest';
import {
  emptyNeedsSync,
  entitiesEmptyText,
  macroEmptyText,
  migrationEmptyText,
} from '../CrossPlatformIPModal';

const meta = {
  totalBooks: 3004, platformCount: 7, platforms: [],
  snapshotDays: 9, dateRange: '2026-12-08 ~ 2026-12-19',
};

describe('cross-platform empty text follows backend diagnostics', () => {
  it('below_threshold does not tell user to sync', () => {
    const text = migrationEmptyText({
      reason: 'below_threshold', sourcePlatform: 'qidian',
      targetPlatform: 'fanqie', sourceBookCount: 320,
      targetBookCount: 1500, evaluatedTermCount: 86,
      nearestCandidates: [{
        trope: '词条', sourceCount: 9, sourceShare: 2.8,
        targetCount: 30, targetShare: 2.0, shareRatio: 1.4,
      }],
    }, meta);
    expect(text).toContain('不是没同步');
    expect(text).toContain('词条');
    expect(text).not.toContain('请先同步至少 2 个平台');
  });

  it('no_books tells user to sync', () => {
    expect(migrationEmptyText({ reason: 'no_books' }, null))
      .toContain('同步至少 2 个平台');
  });

  it('source_not_active names the platform and count', () => {
    const text = migrationEmptyText({
      reason: 'source_not_active', sourcePlatform: 'qidian',
      sourceBookCount: 3,
    }, meta);
    expect(text).toContain('起点中文网');
    expect(text).toContain('3 本');
  });

  it('entities search reasons are distinct', () => {
    expect(entitiesEmptyText(
      { reason: 'search_no_match', totalBooks: 3004, search: 'xyz' }, meta,
    )).toContain('没有「xyz」');
    expect(entitiesEmptyText(
      { reason: 'search_no_cross_platform', search: '诡秘', searchMatchedBooks: 2 },
      meta,
    )).toContain('只在单个平台');
  });

  it('emptyNeedsSync gates the sync button on the copy', () => {
    expect(emptyNeedsSync(migrationEmptyText(null, null))).toBe(true);
    expect(emptyNeedsSync(migrationEmptyText({ reason: 'no_books' }, null))).toBe(true);
    expect(emptyNeedsSync(entitiesEmptyText(
      { reason: 'search_no_match', totalBooks: 3004, search: 'xyz' }, meta,
    ))).toBe(false);
    expect(emptyNeedsSync(migrationEmptyText({
      reason: 'below_threshold', sourcePlatform: 'qidian',
      targetPlatform: 'fanqie', sourceBookCount: 320,
      targetBookCount: 1500, evaluatedTermCount: 86,
      nearestCandidates: [],
    }, meta))).toBe(false);
  });

  it('macro with data does not tell user to sync', () => {
    const text = macroEmptyText(
      { reason: 'no_genre_data', totalBooks: 3004, platformCount: 7, snapshotDays: 9 },
      meta,
    );
    expect(text).toContain('3004');
    expect(text).not.toContain('请先同步排行榜数据');
  });
});
