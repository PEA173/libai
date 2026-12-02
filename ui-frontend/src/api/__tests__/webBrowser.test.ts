// @vitest-environment jsdom
/**
 * 地址栏「网址 / 搜索」二选一（2026-10-05）。
 *
 * 回归：地址栏占位符写着「输入网址或搜索内容」，但旧实现只调 navigate，
 * 输中文一律报「不是有效的网址」——承诺了搜索却没有任何搜索能力。
 * 现在判定规则抽成纯函数 `addressTargetFor` 钉在这里：
 * 是网址就开、不是就必应搜、探测失败则不擅自改变用户意图。
 */
import { describe, it, expect } from 'vitest';
import { addressTargetFor, bingSearchUrl, BING_SEARCH_ENDPOINT } from '@/api/webBrowser';

describe('地址栏目标判定', () => {
  it('probe 判定是网址 → 用后端归一化后的 url（补 https://）', () => {
    expect(addressTargetFor({ is_url: true, url: 'https://example.com' }, 'example.com'))
      .toBe('https://example.com');
  });

  it('probe 判定是网址但没带回归一化 url → 退回用户原文', () => {
    expect(addressTargetFor({ is_url: true }, 'example.com')).toBe('example.com');
  });

  it('probe 判定不是网址（中文/搜索词）→ 走必应搜索', () => {
    expect(addressTargetFor({ is_url: false, url: null }, '天气'))
      .toBe(`${BING_SEARCH_ENDPOINT}?q=${encodeURIComponent('天气')}`);
  });

  it('probe 整个失败（null/undefined）→ 按原文当网址交给后端，不静默改成搜索', () => {
    // 探测不可用时把用户输入的网址变成一次搜索，比报错更糟：用户会以为网址被篡改
    expect(addressTargetFor(null, 'example.com')).toBe('example.com');
    expect(addressTargetFor(undefined, '天气')).toBe('天气');
  });

  it('is_url 是脏值（字符串/数字）一律不当网址，避免拼出 https://天气', () => {
    expect(addressTargetFor({ is_url: 'yes' } as never, '天气')).toBe(bingSearchUrl('天气'));
    expect(addressTargetFor({ is_url: 1 } as never, '天气')).toBe(bingSearchUrl('天气'));
  });

  it('搜索词做 URL 编码，含空格与 & = 时不破坏查询串', () => {
    expect(bingSearchUrl('a b&c=d'))
      .toBe(`${BING_SEARCH_ENDPOINT}?q=${encodeURIComponent('a b&c=d')}`);
    expect(bingSearchUrl('  天气  ')).toBe(`${BING_SEARCH_ENDPOINT}?q=%E5%A4%A9%E6%B0%94`);
  });
});
