// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App as AntdApp } from 'antd';
import { PluginWorkbench } from '../PluginWorkbench';

const mockGet = vi.fn();
const mockPost = vi.fn();
const mockPut = vi.fn();
const mockDel = vi.fn();
const mockAiPost = vi.fn();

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
    aiClient: {
      post: (...args: any[]) => mockAiPost(...args),
    },
  };
});

vi.mock('@/stores/useNovelStore', () => {
  const state = {
    novels: [{ id: '1', title: '测试小说', description: '简介' }],
    currentNovel: { id: '1', title: '测试小说', description: '简介' },
    chapters: [{ id: 'c1', title: '第1章' }],
    currentChapter: { id: 'c1', title: '第1章', content: '正文' },
  };
  return {
    useNovelStore: (selector?: any) => (typeof selector === 'function' ? selector(state) : state),
  };
});

describe('PluginWorkbench 真实解包契约回归', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('能正确解析已解包的 {code, data} 列表并渲染微插件数量', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url === '/plugins/workbench/list') {
        return Promise.resolve({
          code: 0,
          data: [
            {
              id: 'fanqie-feed-sim',
              name: '番茄风向标推荐模拟器',
              description: '测试',
              category: '发布预演',
              version: '1.0.0',
              permissions: ['fs.read'],
              builtin: true,
              updatedAt: '2026-12-05',
              passed: true,
            },
          ],
        });
      }
      return Promise.resolve({
        code: 0,
        data: {
          id: 'fanqie-feed-sim',
          name: '番茄风向标推荐模拟器',
          description: '测试',
          category: '发布预演',
          version: '1.0.0',
          permissions: ['fs.read'],
          builtin: true,
          updatedAt: '2026-12-05',
          html: '<!DOCTYPE html><html><body><div>ok</div></body></html>',
          history: [],
          checks: { passed: true, checks: [] },
        },
      });
    });

    render(
      <AntdApp>
        <PluginWorkbench />
      </AntdApp>,
    );

    await waitFor(() => {
      // 默认官方模板页签：模板卡 + 一键安装，不再有三页签/微插件库
      expect(screen.getByText('官方模板')).toBeTruthy();
      expect(screen.getAllByText('番茄风向标推荐模拟器').length).toBeGreaterThan(0);
      expect(screen.getByText('一键安装')).toBeTruthy();
      expect(screen.getByText('试用预览')).toBeTruthy();
    });
  });

it('官方模板卡片有「恢复默认」入口，确认后调后端 restore 端点', async () => {
    const template = {
      id: 'fanqie-feed-sim',
      name: '番茄风向标推荐模拟器',
      description: '测试',
      category: '发布预演',
      version: '1.0.0',
      permissions: ['fs.read'],
      builtin: true,
      updatedAt: '2026-12-05',
      passed: true,
    };
    mockGet.mockImplementation((url: string) => {
      if (url === '/plugins/workbench/list') return Promise.resolve({ code: 0, data: [template] });
      if (url === '/plugins/workbench/installed') return Promise.resolve({ code: 0, data: [] });
      return Promise.resolve({ code: 0, data: { ...template, html: '<html><body>ok</body></html>', history: [], checks: { passed: true, checks: [] } } });
    });
    mockPost.mockImplementation((url: string) => {
      if (url === '/plugins/workbench/fanqie-feed-sim/restore') {
        return Promise.resolve({ code: 0, data: { ...template, html: '<html><body>restored</body></html>', history: [], checks: { passed: true, checks: [] } } });
      }
      return Promise.resolve({ code: 0, data: {} });
    });

    render(
      <AntdApp>
        <PluginWorkbench />
      </AntdApp>,
    );

    const restoreBtn = await screen.findByRole('button', { name: '恢复默认' });
    fireEvent.click(restoreBtn);
    // Popconfirm 弹层出现后确认按钮与卡片按钮同名，取弹层里那个（最后一个）
    await screen.findByText(/会覆盖这个官方模板当前的源码/);
    const all = screen.getAllByRole('button', { name: '恢复默认' });
    fireEvent.click(all[all.length - 1]);
    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith('/plugins/workbench/fanqie-feed-sim/restore');
    });
  });

  it('官方卡片明示 builtin_conflict：手改保留 + 复制留底/恢复默认引导', async () => {
    const template = {
      id: 'pomodoro',
      name: '番茄钟',
      description: '专注计时',
      category: '写作工具',
      version: '2.0.0',
      permissions: ['storage', 'ui.toast'],
      slots: ['nav_page', 'command'],
      builtin: true,
      builtin_conflict: '官方模板已有新版出厂 v2.0.0，但你的版本改过，已保留你的源码未覆盖。',
      builtin_update_available: true,
    };
    mockGet.mockImplementation((url: string) => {
      if (url === '/plugins/workbench/list') return Promise.resolve({ code: 0, data: [template] });
      if (url === '/plugins/workbench/installed') return Promise.resolve({ code: 0, data: [] });
      return Promise.resolve({ code: 0, data: { ...template, html: '<html><body>ok</body></html>', history: [], checks: { passed: true, checks: [] } } });
    });
    render(
      <AntdApp>
        <PluginWorkbench />
      </AntdApp>,
    );
    const banner = await screen.findByTestId('builtin-conflict-pomodoro');
    expect(banner.textContent).toContain('你改过这个官方模板');
    expect(banner.textContent).toContain('已保留你的源码未覆盖');
    expect(banner.textContent).toContain('复制去改');
    expect(banner.textContent).toContain('恢复默认');
    expect(screen.getByRole('button', { name: '恢复默认' })).toBeTruthy();
  });

  it('未选择微插件时直接输入需求发送会自动新建并触发 AI 生成', async () => {
    let items: any[] = [];
    mockGet.mockImplementation((url: string) => {
      if (url === '/plugins/workbench/list') {
        return Promise.resolve({ code: 0, data: items });
      }
      return Promise.resolve({
        code: 0,
        data: {
          id: 'auto-3d',
          name: '写一个人物3维宇宙关系图',
          description: '写一个人物3维宇宙关系图',
          category: '自定义工具',
          version: '1.0.0',
          permissions: [],
          builtin: false,
          updatedAt: '2026-12-05',
          html: '<!DOCTYPE html><html><body><div>init</div></body></html>',
          history: [],
          checks: { passed: true, checks: [] },
        },
      });
    });

    mockPost.mockImplementation((url: string) => {
      if (url === '/plugins/workbench/create') {
        const created = {
          id: 'auto-3d',
          name: '写一个人物3维宇宙关系图',
          description: '写一个人物3维宇宙关系图',
          category: '自定义工具',
          version: '1.0.0',
          permissions: [],
          builtin: false,
          updatedAt: '2026-12-05',
          passed: true,
        };
        items = [created];
        return Promise.resolve({ code: 0, data: created });
      }
      return Promise.resolve({ code: 0, data: {} });
    });

    mockAiPost.mockResolvedValue({
      code: 0,
      data: {
        plugin: {
          id: 'auto-3d',
          name: '写一个人物3维宇宙关系图',
          description: '写一个人物3维宇宙关系图',
          category: '自定义工具',
          version: '1.0.1',
          permissions: [],
          builtin: false,
          updatedAt: '2026-12-05',
          html: '<!DOCTYPE html><html><body><div>generated</div></body></html>',
          history: [],
          checks: { passed: true, checks: [] },
        },
        checks: { passed: true, checks: [] },
      },
    });

    render(
      <AntdApp>
        <PluginWorkbench />
      </AntdApp>,
    );

    fireEvent.click(await screen.findByText('一句话制作 / 我的插件'));
    await waitFor(() => {
      expect(screen.getByText('我的插件 (0)')).toBeTruthy();
    });

    const input = screen.getByLabelText('一句话描述你想要的插件');
    fireEvent.change(input, { target: { value: '写一个人物3维宇宙关系图' } });
    fireEvent.click(screen.getByText('生成并预览'));

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith(
        '/plugins/workbench/create',
        expect.objectContaining({ name: '写一个人物3维宇宙关系图', slots: ['editor_panel'] }),
      );
      expect(mockAiPost).toHaveBeenCalledWith(
        '/plugins/workbench/auto-3d/generate',
        expect.objectContaining({ prompt: '写一个人物3维宇宙关系图' }),
        expect.anything(),
      );
    });
  });
});
