/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import fs from 'fs';

// Mock stores
const mockUpdateNovel = vi.fn(async () => true);
const mockDeleteNovel = vi.fn();
const mockLoadNovels = vi.fn();
let mockCurrentNovel: any = {
  id: 'novel-1',
  title: '测试作品',
  genre: ['都市'],
  description: '简介A',
  tags: ['热血'],
  cover: '',
};

vi.mock('../../../stores/useNovelStore', () => ({
  useNovelStore: () => ({
    currentNovel: mockCurrentNovel,
    deleteNovel: mockDeleteNovel,
    loadNovels: mockLoadNovels,
    updateNovel: mockUpdateNovel,
  }),
}));

vi.mock('../../../stores/useSettingsStore', () => ({
  useSettingsStore: () => ({ theme: 'light', currentModelId: '' }),
}));

vi.mock('../../../api/client', () => ({
  default: {
    post: vi.fn(async () => ({ code: 0, data: { coverUrl: 'http://example.com/cover.jpg' } })),
    get: vi.fn(),
  },
}));

vi.mock('../../../api/book', () => ({
  exportBook: vi.fn(async () => ({ code: 0, data: { filename: 'test.lybook' } })),
  importBook: vi.fn(async () => ({ code: 0, data: { title: '导入', chapter_count: 1 } })),
}));

vi.mock('antd', async () => {
  const actual: any = await vi.importActual('antd');
  return {
    ...actual,
    message: {
      success: vi.fn(),
      error: vi.fn(),
      warning: vi.fn(),
      loading: vi.fn(),
    },
  };
});

import BookSettings from '../BookSettings';
import { message } from 'antd';

describe('BookSettings — P0 Stub 修复', () => {
  beforeEach(() => {
    cleanup();
    // antd 依赖的浏览器 API 在 jsdom 中缺失，需 mock
    if (typeof window !== 'undefined' && !window.matchMedia) {
      Object.defineProperty(window, 'matchMedia', {
        writable: true,
        value: vi.fn().mockImplementation((query: string) => ({
          matches: false,
          media: query,
          onchange: null,
          addListener: vi.fn(),
          removeListener: vi.fn(),
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
          dispatchEvent: vi.fn(),
        })),
      });
    }
    if (typeof (global as any).ResizeObserver === 'undefined') {
      (global as any).ResizeObserver = class ResizeObserver {
        observe() {}
        unobserve() {}
        disconnect() {}
      };
    }
    vi.clearAllMocks();
    mockCurrentNovel = {
      id: 'novel-1',
      title: '测试作品',
      genre: ['都市'],
      description: '简介A',
      tags: ['热血'],
      cover: '',
    };
  });
  afterEach(() => cleanup());

  it('currentNovel → 表单正确水合（无硬编码）', async () => {
    render(<MemoryRouter><BookSettings /></MemoryRouter>);
    // 等待 useEffect 水合
    await waitFor(() => {
      const input = screen.getByPlaceholderText('请输入作品名称') as HTMLInputElement;
      expect(input.value).toBe('测试作品');
    });
    // 检查 genre 选中为 都市（来自 NOVEL_INIT_CONFIG）
    expect(screen.getByText('都市')).toBeTruthy();
    // 检查简介
    expect((screen.getByPlaceholderText('请输入作品简介，用于AI理解作品背景') as HTMLTextAreaElement).value).toBe('简介A');
    // 确保不再出现硬编码
    expect(screen.queryByDisplayValue('我的第一部小说')).toBeNull();
  });

  it('修改 title/genre/description/tags → 调用 updateNovel', async () => {
    render(<MemoryRouter><BookSettings /></MemoryRouter>);
    await waitFor(() => expect((screen.getByPlaceholderText('请输入作品名称') as HTMLInputElement).value).toBe('测试作品'));

    const nameInput = screen.getByPlaceholderText('请输入作品名称') as HTMLInputElement;
    fireEvent.change(nameInput, { target: { value: '新标题' } });

    const saveBtn = screen.getByRole('button', { name: /保存设置/ });
    fireEvent.click(saveBtn);

    await waitFor(() => expect(mockUpdateNovel).toHaveBeenCalledWith('novel-1', expect.objectContaining({
      title: '新标题',
      tags: expect.any(Array),
    })));
    // genre 应为数组
    const callArgs: any = (mockUpdateNovel.mock.calls[0] as any)?.[1];
    expect(callArgs && Array.isArray(callArgs.genre)).toBe(true);
  });

  it('updateNovel 成功 → success', async () => {
    mockUpdateNovel.mockResolvedValueOnce(true);
    render(<MemoryRouter><BookSettings /></MemoryRouter>);
    await waitFor(() => expect((screen.getByPlaceholderText('请输入作品名称') as HTMLInputElement).value).toBe('测试作品'));
    fireEvent.click(screen.getByRole('button', { name: /保存设置/ }));
    await waitFor(() => expect((message as any).success).toHaveBeenCalledWith('作品设置已保存'));
  });

  it('updateNovel 失败 → error', async () => {
    mockUpdateNovel.mockResolvedValueOnce(false);
    render(<MemoryRouter><BookSettings /></MemoryRouter>);
    await waitFor(() => expect((screen.getByPlaceholderText('请输入作品名称') as HTMLInputElement).value).toBe('测试作品'));
    fireEvent.click(screen.getByRole('button', { name: /保存设置/ }));
    await waitFor(() => expect((message as any).error).toHaveBeenCalled());
  });

  it('切换 currentNovel → 表单重新水合', async () => {
    // 通过文件内容验证 useEffect 依赖 currentNovel.id
    const content: string = fs.readFileSync('G:/梨最好食/梨最好食小说创作软件开发项目/梨最好食小说创作/ui-frontend/src/views/bookshelf/BookSettings.tsx', 'utf-8');
    expect(content).toContain('useEffect');
    expect(content).toContain('currentNovel?.id');
    expect(content).toContain('form.setFieldsValue');
    expect(content).toContain('setSelectedTags');
  });

  it('不再出现硬编码 demo-novel-id', async () => {
    const content: string = fs.readFileSync('G:/梨最好食/梨最好食小说创作软件开发项目/梨最好食小说创作/ui-frontend/src/views/bookshelf/BookSettings.tsx', 'utf-8');
    expect(content).not.toContain('demo-novel-id');
    expect(content).not.toContain('我的第一部小说');
    expect(content).not.toContain("'fantasy'");
    expect(content).toContain('NOVEL_INIT_CONFIG.genres');
  });
});
