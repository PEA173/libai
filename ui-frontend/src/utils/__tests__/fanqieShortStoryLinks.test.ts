import { describe, expect, it, vi, beforeEach } from 'vitest';

const openTab = vi.fn();
const navigate = vi.fn();

vi.mock('@/stores/useEditorTabsStore', () => ({
  useEditorTabsStore: { getState: () => ({ openTab }) },
}));
vi.mock('@/components/browser/shellNewTab', () => ({
  registerPendingBrowserTabUrl: vi.fn(),
}));

import { openBookReadTab, buildYanyanSourceUrl, shouldOpenInSystemBrowser } from '../openBookReadTab';
import { bookCoverSrc, normalizeBookCoverUrl } from '../cover';

describe('番茄短故事阅读与封面链接', () => {
  beforeEach(() => {
    openTab.mockClear();
    navigate.mockClear();
  });

  it('短故事不再跳网页详情，而是进入应用内 /read/:bookId', () => {
    const ok = openBookReadTab(navigate, {
      bookId: '7454817194136830526',
      title: '揭发了我妈的秘密后',
      preferWebPage: true,
    });
    expect(ok).toBe(true);
    expect(openTab).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'page',
      path: expect.stringContaining('/read/7454817194136830526'),
    }));
    expect(navigate).toHaveBeenCalledWith(expect.stringContaining('/read/7454817194136830526'));
  });

  it('bytecdn 403 封面在前端也归一化为 byteimg，再走图片代理', () => {
    const raw = 'https://p6-tt.bytecdn.cn/novel-pic/abc~tplv-shrink:640:0.image';
    const normalized = normalizeBookCoverUrl(raw);
    expect(normalized).toBe('https://p6-novel.byteimg.com/novel-pic/abc~tplv-noop.image');
    expect(bookCoverSrc(raw)).toContain('/api/ranking/proxy-image?url=');
    expect(decodeURIComponent(bookCoverSrc(raw))).toContain('p6-novel.byteimg.com');
  });
});

describe('盐言阅读入口与官方 URL', () => {
  beforeEach(() => {
    openTab.mockClear();
    navigate.mockClear();
  });

  it('盐言不再无条件跳内置浏览器，而是进入应用内阅读页', () => {
    const ok = openBookReadTab(navigate, {
      bookId: 'yanyan_2111861378248189639_2110431673162675652',
      title: '我的极品空姐',
    });
    expect(ok).toBe(true);
    expect(openTab).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'page',
      path: expect.stringContaining('/read/yanyan_2111861378248189639_2110431673162675652'),
    }));
    expect(navigate).toHaveBeenCalledWith(expect.stringContaining('/read/yanyan_'));
    expect(openTab).not.toHaveBeenCalledWith(expect.objectContaining({ kind: 'browser' }));
  });

  it('col/section/ms 三种 ID 精确映射到官方页面', () => {
    expect(buildYanyanSourceUrl('yanyan_123_456')).toBe(
      'https://www.zhihu.com/market/paid_column/123/section/456',
    );
    expect(buildYanyanSourceUrl('zhihu_yanyan_col_123')).toBe(
      'https://www.zhihu.com/market/paid_column/123',
    );
    expect(buildYanyanSourceUrl('yanyan_ms_789')).toBe(
      'https://www.zhihu.com/market/manuscript?business_id=789&is_mid_long=true&sku_type=paid_column',
    );
  });
});


describe('知乎/盐言外链一律交给系统默认浏览器', () => {
  it('知乎全部子域走系统浏览器（含 story.zhihu.com 与盐选专栏）', () => {
    expect(shouldOpenInSystemBrowser('https://www.zhihu.com/market/paid_column/1/section/2')).toBe(true);
    expect(shouldOpenInSystemBrowser('https://story.zhihu.com/')).toBe(true);
    expect(shouldOpenInSystemBrowser('https://zhihu.com/question/1')).toBe(true);
    expect(shouldOpenInSystemBrowser('https://ZHIHU.COM/x')).toBe(true);
  });

  it('其它平台仍走应用内阅读/浏览器，不被误判', () => {
    expect(shouldOpenInSystemBrowser('https://fanqienovel.com/page/1')).toBe(false);
    expect(shouldOpenInSystemBrowser('https://www.qidian.com/book/1')).toBe(false);
  });

  it('按主机名判定，不被仿冒域与查询参数骗过', () => {
    expect(shouldOpenInSystemBrowser('https://zhihu.com.evil.cn/market')).toBe(false);
    expect(shouldOpenInSystemBrowser('https://evil.cn/?u=https://www.zhihu.com/')).toBe(false);
    expect(shouldOpenInSystemBrowser('not a url')).toBe(false);
    expect(shouldOpenInSystemBrowser('')).toBe(false);
  });
});
