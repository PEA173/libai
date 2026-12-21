// @vitest-environment jsdom
/**
 * 点「开始熔炼」必须立即进 AI 对话：弹窗收起 + 派发 preparing 进度事件，
 * 读章节的长 await 不得阻塞面板打开（用户截图：弹窗停在「正在读取章节」、
 * 对话没打开）。章节读取故意永不返回，断言事件在它完成前就已派发。
 */
import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import type { ReactNode } from 'react';
import { FUSION_PREPARING_EVENT, type FusionPreparingDetail } from '../fusionLaunch';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('react-router-dom', () => ({
  useNavigate: () => vi.fn(),
  MemoryRouter: ({ children }: { children: ReactNode }) => children,
}));

vi.mock('@/services/rankingApi', () => ({
  getRanking: vi.fn().mockResolvedValue({ books: [], total: 0 }),
  getPlatforms: vi.fn().mockResolvedValue([]),
}));

vi.mock('@/api/fanqieSiteSearch', () => ({
  searchFanqieBooks: vi.fn(),
}));

vi.mock('@/api/downloader', () => ({
  getNovelChapters: vi.fn().mockResolvedValue({ chapters: [], total: 100 }),
  // 章节正文永不返回：模拟长读取
  getChapterContent: vi.fn(() => new Promise(() => {})),
}));

vi.mock('@/api/skill', () => ({
  skillApi: {
    list: vi.fn().mockResolvedValue({ data: { skills: [] } }),
    builtinDetail: vi.fn().mockResolvedValue({ data: { content: '' } }),
  },
}));

vi.mock('@/stores/useNovelStore', () => {
  const state = { novels: [], loadNovels: vi.fn() };
  const useNovelStore = (sel: any) => sel(state);
  return { useNovelStore };
});

vi.mock('@/stores/useFusionStore', () => {
  const state = { createSession: vi.fn() };
  const useFusionStore = (sel: any) => sel(state);
  return { useFusionStore };
});

describe('FusionBookPicker 开始熔炼即时进对话', () => {
  afterEach(() => cleanup());

  it('章节还没读完，preparing 事件已派发且弹窗已收起', async () => {
    const events: FusionPreparingDetail[] = [];
    const onPreparing = (e: Event) => events.push((e as CustomEvent<FusionPreparingDetail>).detail);
    window.addEventListener(FUSION_PREPARING_EVENT, onPreparing);
    try {
      // 草稿在模块加载时读入，必须先注入再动态 import
      const book = (id: string, title: string) => ({
        id, title, author: '作者', category: '都市', description: '简介',
        source: 'ranking', platform: 'fanqie',
      });
      localStorage.setItem('libai_fusion_picker_draft_v1', JSON.stringify({
        selected: ['b1', 'b2'],
        data: { b1: book('b1', '源书甲'), b2: book('b2', '源书乙') },
        chapterScopes: { b1: { start: 1, end: 10 }, b2: { start: 1, end: 10 } },
        introOnly: {},
        customPrompt: '',
      }));
      const { default: FusionBookPicker } = await import('../FusionBookPicker');
      render(<FusionBookPicker open onClose={() => {}} />);
      fireEvent.click(await screen.findByRole('button', { name: /下一步/ }));
      fireEvent.click(await screen.findByRole('button', { name: /开始熔炼/ }));
      await waitFor(() => expect(events.length).toBeGreaterThan(0));
      expect(events[0].phase).toBe('preparing');
      expect(events[0].books).toEqual(['源书甲', '源书乙']);
      // 弹窗已收起（jsdom 无动画结束事件，查 leave 动画类），进度改在 AI 面板显示
      await waitFor(
        () => expect(document.querySelector('.ant-modal.ant-zoom-leave')).not.toBeNull(),
        { timeout: 10000 },
      );
    } finally {
      window.removeEventListener(FUSION_PREPARING_EVENT, onPreparing);
    }
  }, 120000);
});
