import { describe, expect, it } from 'vitest';
import { getNovelChannel, STATUS_TAG_CONFIG } from '../bookshelfHelpers';

describe('getNovelChannel 书架严查1', () => {
  it('没写明频道不编造男频', () => {
    expect(getNovelChannel({ genre: [], tags: [] })).toBe('未分类');
    expect(getNovelChannel({ genre: ['都市'], tags: [] })).toBe('未分类');
  });
  it('写明频道照常归类', () => {
    expect(getNovelChannel({ genre: ['男频-传统玄幻'] })).toBe('男频');
    expect(getNovelChannel({ genre: [], tags: ['短篇'] })).toBe('短篇');
  });
  it('历史 ongoing 状态显示连载中不是草稿', () => {
    expect(STATUS_TAG_CONFIG['ongoing'].text).toBe('连载中');
  });
});
