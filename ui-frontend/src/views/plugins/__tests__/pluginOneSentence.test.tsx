// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { App as AntdApp } from 'antd';
import { PluginWorkbench } from '../PluginWorkbench';
import {
  MicroPluginHost,
  buildMicroPluginSrcDoc,
  sanitizeNovelContext,
  buildOfflineMicroPluginHtml,
  microPluginPermissionLabel,
} from '@/components/plugins/MicroPluginHost';
import { EditorPluginDrawer } from '@/views/editor/components/EditorPluginDrawer';

const mockGet = vi.fn();
const mockPost = vi.fn();
const mockPut = vi.fn();
const mockDel = vi.fn();
const mockAiPost = vi.fn();
const mockCharactersList = vi.fn();
const mockOutlinesList = vi.fn();

vi.mock('@/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/api/client')>('@/api/client');
  return {
    ...actual,
    default: {
      get: (...args: any[]) => mockGet(...args),
      post: (...args: any[]) => mockPost(...args),
      put: (...args: any[]) => mockPut(...args),
      delete: (...args: any[]) => mockDel(...args),
    },
    aiClient: { post: (...args: any[]) => mockAiPost(...args) },
  };
});

vi.mock('@/api/creative', () => ({
  charactersApi: { list: (...args: any[]) => mockCharactersList(...args) },
  outlinesApi: { list: (...args: any[]) => mockOutlinesList(...args) },
  foreshadowingsApi: { list: vi.fn() },
}));

vi.mock('@/stores/useNovelStore', () => {
  const state = {
    novels: [{ id: '1', title: '测试小说', description: '简介' }],
    currentNovel: { id: '1', title: '测试小说', description: '简介' },
    chapters: [
      { id: 'c1', novelId: '1', title: '第1章', wordCount: 100, order: 1 },
      { id: 'c2', novelId: '1', title: '第2章', wordCount: 200, order: 2 },
    ],
    currentChapter: { id: 'c1', title: '第1章', content: '正文' },
  };
  return {
    useNovelStore: (selector?: any) => (typeof selector === 'function' ? selector(state) : state),
  };
});

vi.mock('react-router-dom', () => ({ useNavigate: () => vi.fn() }));

const templateItem = {
  id: 'word-goal',
  name: '码字目标',
  description: '今日字数进度',
  category: '官方模板',
  version: '1.0.0',
  permissions: ['context.stats.read', 'storage'],
  slots: ['editor_panel'],
  builtin: true,
};

function detailOf(id: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    name,
    description: '',
    category: '自定义工具',
    version: '1.0.0',
    permissions: ['context.characters.read'],
    slots: ['editor_panel'],
    builtin: false,
    html: '<html><body><div>ok</div></body></html>',
    files: ['index.html'],
    history: [],
    checks: { passed: true, checks: [] },
    ...extra,
  };
}

describe('权限人话与桥接注入', () => {
  it('新只读权限与写回权限都有人话，未知权限如实标注', () => {
    expect(microPluginPermissionLabel('context.characters.read')).toBe('只读人物');
    expect(microPluginPermissionLabel('context.outline.read')).toBe('只读大纲');
    expect(microPluginPermissionLabel('context.stats.read')).toBe('只读字数统计');
    expect(microPluginPermissionLabel('context.foreshadows.read')).toBe('只读伏笔');
    expect(microPluginPermissionLabel('context.chapter.write')).toContain('须你逐次确认');
    expect(microPluginPermissionLabel('made.up')).toContain('未知权限');
  });

  it('srcDoc 与离线 stub 都带 characters/outline/stats/foreshadows 四个 read', () => {
    const doc = buildMicroPluginSrcDoc('<html><head></head><body></body></html>', {}, 'n1', null);
    expect(doc).toContain("rpc('context.characters.read'");
    expect(doc).toContain("rpc('context.outline.read'");
    expect(doc).toContain("rpc('context.stats.read'");
    expect(doc).toContain("rpc('context.foreshadows.read'");
    // 上下文注入按权限过滤：无 book.read 不注入，无 chapter.read 剥正文摘录
    const ctx = { novelTitle: '书', firstChapterExcerpt: '正文摘录' };
    expect(sanitizeNovelContext(ctx, [])).toBeNull();
    expect(sanitizeNovelContext(ctx, ['context.book.read'])).toEqual({ novelTitle: '书' });
    expect(sanitizeNovelContext(ctx, ['context.book.read', 'context.chapter.read'])).toEqual(ctx);
    const offline = buildOfflineMicroPluginHtml('<html><head></head><body></body></html>', {}, 'p1');
    expect(offline).toContain("offline('context.characters.read')");
    expect(offline).toContain("offline('context.outline.read')");
    expect(offline).toContain("offline('context.stats.read')");
    expect(offline).toContain("offline('context.foreshadows.read')");
  });
});

describe('MicroPluginHost 新 context RPC', () => {
  function dispatchRpc(container: HTMLElement, method: string, args: Record<string, unknown> = {}) {
    const iframe = container.querySelector('iframe') as HTMLIFrameElement;
    const reply = vi.fn();
    Object.defineProperty(iframe, 'contentWindow', {
      value: { postMessage: reply },
      configurable: true,
    });
    const ev = new MessageEvent('message', {
      data: { __libaiPluginRpc: true, nonce: 'test-nonce', reqId: 'r1', method, args },
    });
    Object.defineProperty(ev, 'source', { value: iframe.contentWindow });
    act(() => {
      window.dispatchEvent(ev);
    });
    return reply;
  }

  it('有权限且宿主提供 handler 时返回真实数据', async () => {
    const { container } = render(
      <AntdApp>
        <MicroPluginHost
          pluginId="p1"
          title="t"
          html="<html><body></body></html>"
          permissions={['context.stats.read']}
          nonce="test-nonce"
          contextHandlers={{ getStats: () => ({ totalWordCount: 300 }) }}
        />
      </AntdApp>,
    );
    const reply = dispatchRpc(container, 'context.stats.read');
    await waitFor(() => expect(reply).toHaveBeenCalled());
    expect(reply.mock.calls[0][0].result).toEqual({ totalWordCount: 300 });
    expect(reply.mock.calls[0][0].error).toBeUndefined();
  });

  it('未声明权限时拒绝；声明了但宿主未提供 handler 时明示错误不造假', async () => {
    const { container } = render(
      <AntdApp>
        <MicroPluginHost
          pluginId="p2"
          title="t"
          html="<html><body></body></html>"
          permissions={['context.outline.read']}
          nonce="test-nonce"
          contextHandlers={{}}
        />
      </AntdApp>,
    );
    let reply = dispatchRpc(container, 'context.characters.read');
    await waitFor(() => expect(reply).toHaveBeenCalled());
    expect(reply.mock.calls[0][0].error).toContain('未在 manifest.json 声明');

    reply = dispatchRpc(container, 'context.outline.read');
    await waitFor(() => expect(reply).toHaveBeenCalled());
    expect(reply.mock.calls[0][0].error).toContain('未提供大纲上下文');
    expect(reply.mock.calls[0][0].result).toBeNull();
  });

  it('foreshadows.read 有权限转发 handlers.getForeshadows；无 handler 明示伏笔', async () => {
    const { container } = render(
      <AntdApp>
        <MicroPluginHost
          pluginId="p3"
          title="t"
          html="<html><body></body></html>"
          permissions={['context.foreshadows.read']}
          nonce="test-nonce"
          contextHandlers={{
            getForeshadows: () => ({ foreshadows: [{ title: '旧伤疤' }], count: 1 }),
          }}
        />
      </AntdApp>,
    );
    const reply = dispatchRpc(container, 'context.foreshadows.read');
    await waitFor(() => expect(reply).toHaveBeenCalled());
    expect(reply.mock.calls[0][0].result).toEqual({
      foreshadows: [{ title: '旧伤疤' }],
      count: 1,
    });
    expect(reply.mock.calls[0][0].error).toBeUndefined();
  });

  it('ai.chat 请求带 mode 与 session_key（预览态未安装也可调）', async () => {
    mockAiPost.mockReset().mockResolvedValue({ code: 0, data: { text: 'ok' } });
    const { container } = render(
      <AntdApp>
        <MicroPluginHost
          pluginId="p4"
          title="t"
          html="<html><body></body></html>"
          permissions={['ai.chat']}
          nonce="test-nonce"
          mode="preview"
        />
      </AntdApp>,
    );
    const reply = dispatchRpc(container, 'ai.chat', { prompt: 'hi' });
    await waitFor(() => expect(reply).toHaveBeenCalled());
    expect(reply.mock.calls[0][0].result).toEqual({ text: 'ok' });
    expect(mockAiPost).toHaveBeenCalledWith(
      '/plugins/workbench/p4/bridge/ai',
      expect.objectContaining({ prompt: 'hi', mode: 'preview', session_key: expect.any(String) }),
      expect.anything(),
    );
  });
});

describe('PluginWorkbench 两页签（官方模板 + 一句话制作/我的插件）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function mockWorkbenchApi() {
    let items: any[] = [templateItem, { ...detailOf('mine', '我的插件'), html: undefined }];
    mockGet.mockImplementation((url: string) => {
      if (url === '/plugins/workbench/list') return Promise.resolve({ code: 0, data: items });
      if (url === '/plugins/workbench/installed') {
        return Promise.resolve({
          code: 0,
          data: [{ slug: 'word-goal', name: '码字目标', version: '1.0.0', slots: ['editor_panel'] }],
        });
      }
      const id = decodeURIComponent(url.split('/').pop() || '');
      const found = items.find((x) => x.id === id);
      return Promise.resolve({ code: 0, data: detailOf(id, found?.name || id, { builtin: !!found?.builtin, permissions: found?.permissions }) });
    });
    mockPost.mockImplementation((url: string, body?: any) => {
      if (url === '/plugins/workbench/create') {
        const created = { ...detailOf('one-1', body.name), html: undefined };
        items = [...items, created];
        return Promise.resolve({ code: 0, data: created });
      }
      if (url.endsWith('/duplicate')) {
        const created = { ...detailOf('word-goal-copy', '码字目标 副本'), html: undefined };
        items = [...items, created];
        return Promise.resolve({ code: 0, data: created });
      }
      return Promise.resolve({ code: 0, data: {} });
    });
    mockAiPost.mockResolvedValue({
      code: 0,
      data: { plugin: detailOf('one-1', '伏笔追踪器'), checks: { passed: true, checks: [] } },
    });
  }

  it('默认官方模板页签：无已装横幅/插件管理页签，已装标徽章，权限默认折叠', async () => {
    mockWorkbenchApi();
    render(
      <AntdApp>
        <PluginWorkbench />
      </AntdApp>,
    );
    await waitFor(() => expect(screen.getByText('已安装')).toBeTruthy());
    expect(screen.getByText('官方模板')).toBeTruthy();
    expect(screen.getByText('一句话制作 / 我的插件')).toBeTruthy();
    expect(screen.queryByText('插件管理')).toBeNull();
    expect(screen.queryByText(/已安装到梨白/)).toBeNull();
    expect(screen.queryByText(/暂无第三方市场/)).toBeNull();
    // 已装状态只查一次（无 slot 参数），不再四槽位各查一次
    const installedCalls = mockGet.mock.calls.filter((c: any[]) => c[0] === '/plugins/workbench/installed');
    expect(installedCalls.length).toBe(1);
    expect(installedCalls[0][1]).toBeUndefined();
    // 权限默认折叠不铺标签，点详情才展开
    expect(screen.queryByText('只读字数统计')).toBeNull();
    fireEvent.click(screen.getByText('权限（2）详情'));
    await waitFor(() => expect(screen.getByText('只读字数统计')).toBeTruthy());
    // 未下发的官方模板如实提示（8 个清单补齐后其余 7 个缺失）
    expect(screen.getByText(/尚未出现在插件列表里/)).toBeTruthy();
  });

  it('模板卡一键安装直达最佳位置，复制去改切到我的插件且不混官方', async () => {
    mockWorkbenchApi();
    render(
      <AntdApp>
        <PluginWorkbench />
      </AntdApp>,
    );
    await waitFor(() => expect(screen.getByText('重新安装')).toBeTruthy());
    fireEvent.click(screen.getByText('重新安装'));
    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith('/plugins/workbench/word-goal/install', {
        slots: ['editor_panel', 'nav_page'],
      }),
    );
    fireEvent.click(screen.getByText('复制去改'));
    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith('/plugins/workbench/word-goal/duplicate'),
    );
    // 切到一句话制作/我的插件：只列自建+复制（2 个），不混官方模板
    await waitFor(() => expect(screen.getByText('我的插件 (2)')).toBeTruthy());
    expect(screen.getByText('码字目标 副本')).toBeTruthy();
  });

  it('一句话制作不选位置自适应生成，生成后同页对话迭代+预览', async () => {
    mockWorkbenchApi();
    render(
      <AntdApp>
        <PluginWorkbench />
      </AntdApp>,
    );
    await waitFor(() => expect(screen.getByText('已安装')).toBeTruthy());
    fireEvent.click(screen.getByText('一句话制作 / 我的插件'));
    const input = await screen.findByLabelText('一句话描述你想要的插件');
    fireEvent.change(input, { target: { value: '做一个伏笔追踪器，能读大纲' } });
    fireEvent.click(screen.getByText('生成并预览'));
    await waitFor(() =>
      expect(mockPost).toHaveBeenCalledWith(
        '/plugins/workbench/create',
        // 含「伏笔/大纲」自适应编辑器扩展，生成前不逼选位置
        expect.objectContaining({ slots: ['editor_panel'] }),
      ),
    );
    await waitFor(() =>
      expect(mockAiPost).toHaveBeenCalledWith(
        '/plugins/workbench/one-1/generate',
        expect.objectContaining({ prompt: '做一个伏笔追踪器，能读大纲' }),
        expect.anything(),
      ),
    );
    // 同页：实时预览 + 对话迭代输入 + 我的插件列表都在
    await waitFor(() => expect(screen.getByText('实时预览')).toBeTruthy());
    expect(screen.getByLabelText('继续迭代这个插件')).toBeTruthy();
    expect(screen.getByText(/我的插件 \(2\)/)).toBeTruthy();
    // 权限折叠：点详情才见只读人物
    expect(screen.queryByText('只读人物')).toBeNull();
    fireEvent.click(screen.getByText('权限（1）详情'));
    await waitFor(() => expect(screen.getByText('只读人物')).toBeTruthy());
  });
});

describe('EditorPluginDrawer 专注隐藏与权限人话', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGet.mockImplementation((url: string) => {
      if (url === '/plugins/workbench/installed') {
        return Promise.resolve({ code: 0, data: [{ slug: 'word-goal', name: '码字目标' }] });
      }
      return Promise.resolve({
        code: 0,
        data: {
          slug: 'word-goal',
          name: '码字目标',
          version: '1.0.0',
          permissions: ['context.stats.read', 'context.characters.read', 'context.chapter.write'],
          html: '<html><body>ok</body></html>',
          file_contents: {},
        },
      });
    });
    mockCharactersList.mockResolvedValue({ code: 0, data: [{ id: 1, title: '林动', content: '主角' }] });
    mockOutlinesList.mockResolvedValue({ code: 0, data: [{ id: 1, title: '卷一', content: '开篇' }] });
  });

  it('展示权限人话，专注隐藏后可一键恢复，Alt+P 可切换', async () => {
    render(
      <AntdApp>
        <EditorPluginDrawer
          open
          onClose={vi.fn()}
          editor={null}
          novelId="1"
          novelTitle="测试小说"
          chapterId="c1"
          chapterTitle="第1章"
          plainTextToHtml={(t) => t}
        />
      </AntdApp>,
    );
    await waitFor(() => expect(screen.getByText('只读字数统计')).toBeTruthy());
    expect(screen.getByText('只读人物')).toBeTruthy();
    expect(screen.getByText(/写回正文（须你逐次确认）/)).toBeTruthy();

    fireEvent.click(screen.getByText('专注隐藏'));
    await waitFor(() => expect(screen.getByText('恢复插件')).toBeTruthy());
    fireEvent.click(screen.getByText('恢复插件'));
    await waitFor(() => expect(screen.queryByText('恢复插件')).toBeNull());

    fireEvent.keyDown(window, { key: 'p', altKey: true });
    await waitFor(() => expect(screen.getByText('恢复插件')).toBeTruthy());
  });
});
