// @vitest-environment jsdom
/**
 * T-261：章节「发布」入口 + 「已发布」徽标 + 版本记录。
 *
 * 打桩在 API 边界（'@/api/client'），因此断言的是**真实 URL 与真实字段映射**，
 * 不是组件内部自说自话：
 *   GET  /novel/{n}/chapters/{c}                 发布状态（published_at / published_version）
 *   GET  /novel/{n}/chapters/{c}/versions        版本列表（倒序、不含正文）
 *   GET  /novel/{n}/chapters/{c}/versions/{v}    单版正文
 *   POST /novel/{n}/chapters/{c}/publish         发布（可带 version）
 *
 * 锁七件事（要求 a–e）：
 *  a. 已发布渲染徽标（含版本号）；未发布不渲染任何发布状态元素；
 *  b. 点「发布」⇒ 调 POST publish，成功后徽标出现；
 *  c. 徽标悬停可见发布时间（title）；
 *  d. 版本列表 N 行且字段对应；点某版预览调 versions/{v}（断言 URL）；
 *  e. 三种文案互不相同：发布失败 / 列表读不到 / 确实为空。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import client from '@/api/client';
import ChapterPublishControls from '@/views/editor/components/ChapterPublishControls';
import {
  PUBLISH_FAILED,
  VERSIONS_EMPTY,
  VERSIONS_UNREADABLE,
  publishedBadge,
} from '@/design-system/copy/plainCopy';

/* antd 的 Popover 要 ResizeObserver：jsdom 没有，给桩（与其他 antd 弹层用例同款） */
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

vi.mock('@/api/client', () => {
  const unwrapData = (resp: any) => resp?.data?.data ?? resp?.data;
  return {
    default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
    unwrapData,
  };
});

const api = client as unknown as { get: any; post: any };

const NOVEL = 'n1';
const CHAPTER = 'c1';
const BASE = '/novel/' + NOVEL + '/chapters/' + CHAPTER;

const VERSIONS = [
  { version: 3, created_at: '2026-11-02T09:05:11.123456', word_count: 1800, source: 'manual_save', published: true },
  { version: 2, created_at: '2026-11-01T21:40:02.500000', word_count: 1750, source: 'revision', published: false },
  { version: 1, created_at: '2026-10-30T08:12:00.000000', word_count: 1600, source: 'manual_save', published: false },
];

type Routes = {
  /** GET 章节发布的返回；null 表示这一路请求失败 */
  publishState?: { published_at: string; published_version: number } | 'reject';
  versions?: any[] | 'reject';
  versionDetail?: any;
  publishResult?: any;
  publishReject?: boolean;
};

function stub(routes: Routes) {
  api.get.mockImplementation(async (url: string) => {
    if (/\/versions\/\d+$/.test(url)) {
      return { code: 0, message: 'success', data: routes.versionDetail ?? {} };
    }
    if (/\/versions$/.test(url)) {
      if (routes.versions === 'reject') throw new Error('network down');
      return { code: 0, message: 'success', data: routes.versions ?? [] };
    }
    if (routes.publishState === 'reject') throw new Error('network down');
    return {
      code: 0,
      message: 'success',
      data: {
        id: CHAPTER,
        content: '<p>正文</p>',
        word_count: 1800,
        published_at: routes.publishState?.published_at ?? '',
        published_version: routes.publishState?.published_version ?? 0,
      },
    };
  });
  api.post.mockImplementation(async () => {
    if (routes.publishReject) throw new Error('server said no');
    return {
      code: 0,
      message: 'success',
      data: routes.publishResult ?? { version: 3, published_version: 3, published_at: '2026-11-02T10:00:00' },
    };
  });
}

function mount() {
  return render(<ChapterPublishControls novelId={NOVEL} chapterId={CHAPTER} />);
}

async function openPanel() {
  fireEvent.click(screen.getByRole('button', { name: '版本记录' }));
  return screen.findByTestId('chapter-version-panel');
}

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('T-261 · 发布徽标（a / c）', () => {
  it('a-1 已发布章节渲染徽标且带版本号', async () => {
    stub({ publishState: { published_at: '2026-11-02T09:05:11.123456', published_version: 3 }, versions: VERSIONS });
    mount();
    const badge = await screen.findByTestId('chapter-publish-badge');
    expect(badge.textContent).toBe(publishedBadge(3));
    expect(badge.textContent).toBe('已定稿 v3');
  });

  it('a-2 未发布章节不渲染任何发布状态元素', async () => {
    stub({ publishState: { published_at: '', published_version: 0 }, versions: VERSIONS });
    const { container } = mount();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    // 徽标不渲染，也不出现「未发布」这种灰态
    expect(screen.queryByTestId('chapter-publish-badge')).toBeNull();
    expect(container.textContent).not.toMatch(/已发布/);
    expect(container.textContent).not.toMatch(/未发布/);
    // 发布入口本身是动作，不是状态：它必须还在（否则用户永远没法发布）
    expect(screen.getByRole('button', { name: '标记定稿' })).toBeInTheDocument();
  });

  it('c 徽标悬停可见发布时间（title）', async () => {
    stub({ publishState: { published_at: '2026-11-02T09:05:11.123456', published_version: 3 }, versions: VERSIONS });
    mount();
    const badge = await screen.findByTestId('chapter-publish-badge');
    const title = badge.getAttribute('title') || '';
    expect(title).toContain('标记定稿时间');
    expect(title).toContain('2026-11-02 09:05');
  });

  it('发布状态读不到时不给徽标（不谎称未发布）', async () => {
    stub({ publishState: 'reject', versions: VERSIONS });
    const { container } = mount();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    expect(screen.queryByTestId('chapter-publish-badge')).toBeNull();
    expect(container.textContent).not.toMatch(/已发布/);
    expect(screen.getByRole('button', { name: '标记定稿' })).toBeInTheDocument();
  });
});

describe('T-261 · 发布动作（b）', () => {
  it('b 点「发布」⇒ 调 POST publish，成功后徽标出现', async () => {
    stub({
      publishState: { published_at: '', published_version: 0 },
      versions: [],
      publishResult: { version: 3, published_version: 3, published_at: '2026-11-02T10:00:00' },
    });
    mount();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    expect(screen.queryByTestId('chapter-publish-badge')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '标记定稿' }));

    const badge = await screen.findByTestId('chapter-publish-badge');
    expect(badge.textContent).toBe('已定稿 v3');
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledWith(BASE + '/publish', {});
  });

  it('b-2 预览某版后点「发布这一版」⇒ POST 带 version', async () => {
    stub({
      publishState: { published_at: '', published_version: 0 },
      versions: VERSIONS,
      versionDetail: { ...VERSIONS[1], content: '<p>第二版正文</p>', published_at: '', revision_id: 'r2' },
      publishResult: { version: 2, published_version: 2, published_at: '2026-11-02T11:00:00' },
    });
    mount();
    await openPanel();
    fireEvent.click(await screen.findByTestId('chapter-version-row-2'));
    await screen.findByTestId('chapter-version-preview');
    fireEvent.click(screen.getByRole('button', { name: '把这一版标记为定稿' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith(BASE + '/publish', { version: 2 }));
    const badge = await screen.findByTestId('chapter-publish-badge');
    expect(badge.textContent).toBe('已定稿 v2');
  });
});

describe('T-261 · 版本记录面板（d）', () => {
  it('d 列表渲染 N 行且字段对应；点某版预览调 versions/{v}', async () => {
    stub({
      publishState: { published_at: '2026-11-02T09:05:11.123456', published_version: 3 },
      versions: VERSIONS,
      versionDetail: {
        version: 2,
        created_at: '2026-11-01T21:40:02.500000',
        word_count: 1750,
        source: 'revision',
        published: false,
        published_at: '',
        revision_id: 'r2',
        content: '<p>他推开门。</p><p>屋里没人。</p>',
      },
    });
    mount();
    const panel = await openPanel();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE + '/versions'));

    const rows = await screen.findAllByTestId(/^chapter-version-row-/);
    expect(rows.length).toBe(3);
    const first = rows[0].textContent || '';
    expect(first).toContain('v3');
    expect(first).toContain('2026-11-02 09:05');
    expect(first).toContain('1800 字');
    expect(first).toContain('手动保存');
    expect(first).toContain('已定稿');
    const second = rows[1].textContent || '';
    expect(second).toContain('v2');
    expect(second).toContain('1750 字');
    expect(second).toContain('AI 改写后保存');
    expect(panel.textContent).not.toContain('已定稿 v');

    fireEvent.click(rows[1]);
    const preview = await screen.findByTestId('chapter-version-preview');
    expect(preview.textContent).toContain('他推开门。');
    expect(api.get).toHaveBeenCalledWith(BASE + '/versions/2');
    // 正文接口拿到的正文要真渲染出来（不是列表里那条摘要）
    expect(preview.textContent).toContain('屋里没人。');
  });
});

describe('T-261 · 三种状态文案互不相同（e）', () => {
  it('e-1 发布失败 ⇒ 发布没成功，请稍后再试', async () => {
    stub({ publishState: { published_at: '', published_version: 0 }, versions: [], publishReject: true });
    mount();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    fireEvent.click(screen.getByRole('button', { name: '标记定稿' }));
    const error = await screen.findByTestId('chapter-publish-error');
    expect(error.textContent).toBe(PUBLISH_FAILED);
    expect(screen.queryByTestId('chapter-publish-badge')).toBeNull();
  });

  it('e-2 版本列表读不到 ⇒ 暂时读不到版本记录（不说成没有版本）', async () => {
    stub({ publishState: { published_at: '', published_version: 0 }, versions: 'reject' });
    mount();
    await openPanel();
    const unreadable = await screen.findByTestId('chapter-version-unreadable');
    expect(unreadable.textContent).toBe(VERSIONS_UNREADABLE);
    expect(screen.queryByTestId('chapter-version-empty')).toBeNull();
    expect(unreadable.textContent).not.toBe(VERSIONS_EMPTY);
  });

  it('e-3 确实没有版本 ⇒ 还没有版本记录', async () => {
    stub({ publishState: { published_at: '', published_version: 0 }, versions: [] });
    mount();
    await openPanel();
    const empty = await screen.findByTestId('chapter-version-empty');
    expect(empty.textContent).toBe(VERSIONS_EMPTY);
    expect(screen.queryByTestId('chapter-version-unreadable')).toBeNull();
  });

  it('e-4 三句话必须互不相同（同一种话不能一稿两用）', () => {
    const all = [PUBLISH_FAILED, VERSIONS_UNREADABLE, VERSIONS_EMPTY];
    expect(new Set(all).size).toBe(3);
    expect(VERSIONS_UNREADABLE).not.toContain('还没有');
    expect(VERSIONS_EMPTY).not.toContain('读不到');
  });
});
