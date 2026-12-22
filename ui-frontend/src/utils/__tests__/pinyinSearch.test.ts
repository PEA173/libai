import { describe, expect, it } from 'vitest';
import { searchHit, searchMatch, searchScore } from '../pinyinSearch';

describe('pinyinSearch 拼音搜索', () => {
  it('全拼/首字母/中文/英文大写都命中插件管理', () => {
    for (const q of ['chajian', 'cj', '插件', 'chajianguanli', 'cjgl', 'cha', 'jian', 'cha jian']) {
      expect(searchMatch('插件管理', q), q).toBe(true);
    }
    expect(searchMatch(['插件管理', '安装、启用和配置插件'], 'plugin')).toBe(false); // 英文靠原样字段
    expect(searchMatch(['Plugins 插件管理'], 'PLUGIN')).toBe(true);
  });

  it('封面/书名拼音搜', () => {
    expect(searchMatch('封面创作', 'fengmian')).toBe(true);
    expect(searchMatch('封面创作', 'fm')).toBe(true);
    expect(searchMatch('诡语者联盟', 'guiyuzhe')).toBe(true);
    expect(searchMatch('诡语者联盟', 'gyzl')).toBe(true);
    expect(searchMatch('系统设置', 'xitong')).toBe(true);
    expect(searchMatch('技能管理', 'jineng')).toBe(true);
  });

  it('多音字任一读音', () => {
    expect(searchMatch('音乐', 'yinyue')).toBe(true);
    expect(searchMatch('重庆', 'chongqing')).toBe(true);
    expect(searchMatch('银行', 'yinhang')).toBe(true);
    expect(searchMatch('长大', 'zhangda')).toBe(true);
    expect(searchMatch('长生', 'changsheng')).toBe(true);
  });

  it('不误命中', () => {
    expect(searchMatch('插件管理', 'fengmian')).toBe(false);
    expect(searchMatch('插件管理', 'xyz')).toBe(false);
    expect(searchMatch('封面', '插件')).toBe(false);
    expect(searchMatch('', 'cj')).toBe(false);
    expect(searchMatch('插件管理', '')).toBe(true);
  });

  it('高亮区间落在原文', () => {
    const hit = searchHit('插件管理', 'chajian');
    expect(hit?.kind).toBe('pinyin');
    expect(hit?.ranges).toEqual([{ start: 0, end: 2 }]);
    const ini = searchHit('插件管理', 'cj');
    expect(ini?.kind).toBe('initials');
    expect(ini?.ranges).toEqual([{ start: 0, end: 2 }]);
  });

  it('相关性排序：原样 > 全拼 > 首字母', () => {
    const exact = searchScore(['插件管理'], '插件');
    const full = searchScore(['插件管理'], 'chajian');
    const ini = searchScore(['插件管理'], 'cj');
    expect(exact).toBeGreaterThan(full);
    expect(full).toBeGreaterThan(ini);
    expect(searchScore(['封面'], 'chajian')).toBe(-1);
  });

  it('长文本不跑拼音（防卡），原样子串仍可', () => {
    const long = '插件'.repeat(150);
    expect(searchMatch(long, 'chajian')).toBe(false);
    expect(searchMatch(long, '插件')).toBe(true);
  });
});
