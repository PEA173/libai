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
      expect(screen.getByText('微插件库 (1)')).toBeTruthy();
      expect(screen.getAllByText('番茄风向标推荐模拟器').length).toBeGreaterThan(0);
    });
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

    const { container } = render(
      <AntdApp>
        <PluginWorkbench />
      </AntdApp>,
    );

    await waitFor(() => {
      expect(screen.getByText('微插件库 (0)')).toBeTruthy();
    });

    const input = container.querySelector('[data-testid="micro-plugin-workbench"] textarea') as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: '写一个人物3维宇宙关系图' } });
    fireEvent.click(screen.getByText('让 AI 生成 / 迭代'));

    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith(
        '/plugins/workbench/create',
        expect.objectContaining({ name: '写一个人物3维宇宙关系图' }),
      );
      expect(mockAiPost).toHaveBeenCalledWith(
        '/plugins/workbench/auto-3d/generate',
        expect.objectContaining({ prompt: '写一个人物3维宇宙关系图' }),
        expect.anything(),
      );
    });
  });
});
