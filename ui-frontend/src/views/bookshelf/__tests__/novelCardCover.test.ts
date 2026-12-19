import { describe, expect, it } from 'vitest';
import { pickCoverPalette } from '../NovelCard';

describe('pickCoverPalette 无封面默认封面配色', () => {
  it('同书恒定', () => {
    expect(pickCoverPalette('33333', '东方仙侠')).toBe(pickCoverPalette('33333', '东方仙侠'));
  });

  it('题材定色系：仙侠只落在仙侠色组', () => {
    for (const title of ['剑来', '凡人修仙传', '诛仙', '一念永恒', '仙逆']) {
      expect([2, 1, 7, 6]).toContain(pickCoverPalette(title, '东方仙侠'));
    }
  });

  it('多书分散不重样撞色', () => {
    const titles = ['长安的荔枝', '大奉打更人', '诡秘之主', '庆余年', '雪中悍刀行', '剑来', '将夜', '择天记', '斗破苍穹', '完美世界', '遮天', '圣墟'];
    const picked = new Set(titles.map((t) => pickCoverPalette(t, '')));
    expect(picked.size).toBeGreaterThanOrEqual(6);
  });

  it('返回值在 1-12', () => {
    for (const title of ['', 'a', '无题', '很长很长很长的小说名字测试']) {
      const v = pickCoverPalette(title, '未知题材');
      expect(v).toBeGreaterThanOrEqual(1);
      expect(v).toBeLessThanOrEqual(12);
    }
  });
});
