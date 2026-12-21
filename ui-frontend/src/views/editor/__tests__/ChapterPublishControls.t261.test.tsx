// @vitest-environment jsdom
/**
 * T-261：章节定稿入口 + 「已定稿」徽标。
 * 2026-12-20 菜单合并线A：版本记录 Popover 下线（版本只留章节快照），
 * 定稿先保存（onBeforePublish 成功才 publish，失败中止）。
 * 打桩在 API 边界，断言真实 URL：GET 章节定稿状态 / POST publish。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import client from '@/api/client';
import ChapterPublishControls from '@/views/editor/components/ChapterPublishControls';
import { PUBLISH_FAILED, publishedBadge } from '@/design-system/copy/plainCopy';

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

type Routes = {
  /** GET 章节发布的返回；null 表示这一路请求失败 */
  publishState?: { published_at: string; published_version: number } | 'reject';
  publishResult?: any;
  publishReject?: boolean;
};

function stub(routes: Routes) {
  api.get.mockImplementation(async () => {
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
    stub({ publishState: { published_at: '2026-11-02T09:05:11.123456', published_version: 3 } });
    mount();
    const badge = await screen.findByTestId('chapter-publish-badge');
    expect(badge.textContent).toBe(publishedBadge(3));
    expect(badge.textContent).toBe('已定稿 v3');
  });

  it('a-2 未发布章节不渲染任何发布状态元素', async () => {
    stub({ publishState: { published_at: '', published_version: 0 } });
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
    stub({ publishState: { published_at: '2026-11-02T09:05:11.123456', published_version: 3 } });
    mount();
    const badge = await screen.findByTestId('chapter-publish-badge');
    const title = badge.getAttribute('title') || '';
    expect(title).toContain('标记定稿时间');
    expect(title).toContain('2026-11-02 09:05');
  });

  it('发布状态读不到时不给徽标（不谎称未发布）', async () => {
    stub({ publishState: 'reject' });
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

});

describe('菜单合并线A · 版本记录下线 + 定稿先保存', () => {
  it('无版本记录按钮（版本只留章节快照入口）', async () => {
    stub({ publishState: { published_at: '', published_version: 0 } });
    mount();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    expect(screen.queryByRole('button', { name: '版本记录' })).toBeNull();
    expect(screen.queryByTestId('chapter-version-panel')).toBeNull();
  });

  it('定稿先保存：onBeforePublish 先于 publish 调用', async () => {
    stub({ publishState: { published_at: '', published_version: 0 } });
    const order: string[] = [];
    api.post.mockImplementation(async () => {
      order.push('publish');
      return { code: 0, message: 'success', data: { version: 3, published_version: 3, published_at: '2026-11-02T10:00:00' } };
    });
    render(
      <ChapterPublishControls
        novelId={NOVEL}
        chapterId={CHAPTER}
        chapterContent="<p>正文</p>"
        onBeforePublish={async () => { order.push('save'); }}
      />,
    );
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    fireEvent.click(screen.getByRole('button', { name: '标记定稿' }));
    await screen.findByTestId('chapter-publish-badge');
    expect(order).toEqual(['save', 'publish']);
  });

  it('保存失败中止定稿：不发 publish，明示未定稿', async () => {
    stub({ publishState: { published_at: '', published_version: 0 } });
    render(
      <ChapterPublishControls
        novelId={NOVEL}
        chapterId={CHAPTER}
        chapterContent="<p>正文</p>"
        onBeforePublish={async () => { throw new Error('save failed'); }}
      />,
    );
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    fireEvent.click(screen.getByRole('button', { name: '标记定稿' }));
    const err = await screen.findByTestId('chapter-publish-error');
    expect(err.textContent).toContain('未定稿');
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.queryByTestId('chapter-publish-badge')).toBeNull();
  });

  it('e-1 定稿失败 ⇒ 中性失败文案', async () => {
    stub({ publishState: { published_at: '', published_version: 0 }, publishReject: true });
    mount();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    fireEvent.click(screen.getByRole('button', { name: '标记定稿' }));
    const error = await screen.findByTestId('chapter-publish-error');
    expect(error.textContent).toBe(PUBLISH_FAILED);
    expect(screen.queryByTestId('chapter-publish-badge')).toBeNull();
  });
});

describe('P0-1 · 空章定稿前端拦截', () => {
  it('当前正文为空点「标记定稿」不发 publish 请求并明示', async () => {
    stub({ publishState: { published_at: '', published_version: 0 } });
    render(<ChapterPublishControls novelId={NOVEL} chapterId={CHAPTER} chapterContent="<p></p>" />);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    fireEvent.click(screen.getByRole('button', { name: '标记定稿' }));
    const err = await screen.findByTestId('chapter-publish-error');
    expect(err.textContent).toContain('正文是空的');
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.queryByTestId('chapter-publish-badge')).toBeNull();
  });

  it('正文非空照常定稿（守卫不误伤）', async () => {
    stub({
      publishState: { published_at: '', published_version: 0 },
      publishResult: { version: 1, published_version: 1, published_at: '2026-11-02T10:00:00' },
    });
    render(<ChapterPublishControls novelId={NOVEL} chapterId={CHAPTER} chapterContent="<p>雾桥夜话正文</p>" />);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(BASE));
    fireEvent.click(screen.getByRole('button', { name: '标记定稿' }));
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(await screen.findByTestId('chapter-publish-badge')).toBeInTheDocument();
  });
});
