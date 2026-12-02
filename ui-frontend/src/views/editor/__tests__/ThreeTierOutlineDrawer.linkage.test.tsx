/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { ThreeTierOutlineDrawer } from '../ThreeTierOutlineDrawer';

beforeAll(() => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query) => ({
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
});

const mockOutlineData = {
  novelId: '1',
  bookTitle: '修仙测试大纲',
  coreConflict: '天道无情',
  narrativeArc: '逆境飞升',
  masterCausalStatement: '凡人逆天改命主线句',
  totalTargetWords: 6000,
  totalActualWords: 3200,
  completionRate: 53.3,
  volumes: [
    {
      volumeIndex: 1,
      volumeTitle: '第 1 卷 · 潜龙出渊',
      volumeTheme: '觉醒',
      volumeGoal: '建立立足点',
      chunks: [
        {
          chunkId: 'chunk_1',
          chunkIndex: 1,
          chunkName: '绝境求生',
          stageDesire: '保命',
          realmAnchor: '凡人',
          chunkCausalStory: '从绝望中获得传承',
          closureCliffhanger: '危机暗伏',
          chapters: [
            {
              chapterIndex: 1,
              chapterTitle: '第 1 章 · 绝路逢生',
              initialState: '身陷绝境',
              incident: '触碰秘辛',
              confrontation: '背水一战',
              result: '获得机缘',
              hook: '神秘符印',
              causalStatement: '因绝境搏命而获得金手指逆转生机',
              targetWords: 3000,
              povCharacter: '主角',
              actualChapterId: 'ch_101',
              actualWords: 3200,
              isCompleted: true,
            },
          ],
        },
        {
          chunkId: 'chunk_2',
          chunkIndex: 2,
          chunkName: '初入宗门',
          stageDesire: '立足',
          realmAnchor: '练气',
          chunkCausalStory: '展现资质获得宗门庇护',
          closureCliffhanger: '内门暗潮',
          chapters: [],
        },
      ],
    },
  ],
  updatedAt: '2026-11-12 22:00:00',
};

vi.mock('@/api/client', () => ({
  client: {
    get: vi.fn().mockImplementation((url: string) => {
      if (url.includes('/three-tier-outline/verify')) {
        return Promise.resolve({
          data: {
            code: 0,
            data: {
              is_healthy: true,
              integrity_score: 95,
              advice: '大纲因果逻辑完整',
              total_chunks: 1,
              valid_causal_chapters: 1,
              total_chapters: 1,
            },
          },
        });
      }
      return Promise.resolve({
        data: {
          code: 0,
          data: mockOutlineData,
        },
      });
    }),
    post: vi.fn(),
  },
}));

describe('G-05 三层大纲节拍与正文章节双向联动闭环 (ThreeTierOutlineDrawer)', () => {
  it('应当渲染实际字数与达成率，并支持点击定位正文跳转', async () => {
    const handleJump = vi.fn();
    render(
      <ThreeTierOutlineDrawer
        open={true}
        onClose={() => {}}
        novelId="1"
        onJumpToChapter={handleJump}
      />
    );

    // 等待数据加载
    await waitFor(() => {
      expect(screen.queryByText('第 1 章 · 绝路逢生')).not.toBeNull();
    });

    // 验证正文字数状态标签
    expect(screen.getByText('已完成: 3200字')).toBeDefined();

    // 验证定位按钮
    const jumpButton = await screen.findByRole('button', { name: /定位正文/i });
    expect(jumpButton).toBeDefined();

    // 触发点击
    fireEvent.click(jumpButton);
    expect(handleJump).toHaveBeenCalledWith(1, '第 1 章 · 绝路逢生');
  });

  it('应当支持切换至情节拖拽看板模式并支持跨剧情块拖拽重组因果', async () => {
    render(
      <ThreeTierOutlineDrawer
        open={true}
        onClose={() => {}}
        novelId="1"
      />
    );

    await waitFor(() => {
      expect(screen.queryByText('情节拖拽看板')).not.toBeNull();
    });

    // 切换到情节拖拽看板
    const kanbanTab = screen.getByText('情节拖拽看板');
    fireEvent.click(kanbanTab);

    // 验证泳道存在
    await waitFor(() => {
      expect(screen.getByText('绝境求生')).toBeDefined();
      expect(screen.getByText('初入宗门')).toBeDefined();
    });

    // 验证卡片在第一块中
    const chapterCard = screen.getByText('第 1 章 · 绝路逢生');
    expect(chapterCard).toBeDefined();

    // 模拟拖拽事件
    const mockDataTransfer = {
      data: {} as Record<string, string>,
      setData(k: string, v: string) {
        this.data[k] = v;
      },
      getData(k: string) {
        return this.data[k];
      },
      effectAllowed: '',
    };

    fireEvent.dragStart(chapterCard, { dataTransfer: mockDataTransfer });

    // 释放至第二剧情块泳道
    const targetChunk = screen.getByText('初入宗门').closest('div');
    expect(targetChunk).not.toBeNull();
    if (targetChunk) {
      fireEvent.drop(targetChunk, { dataTransfer: mockDataTransfer });
    }
  });

  it('应当支持切换至故事时序轴模式并呈现章节起承转合因果时序', async () => {
    render(
      <ThreeTierOutlineDrawer
        open={true}
        onClose={() => {}}
        novelId="1"
      />
    );

    await waitFor(() => {
      expect(screen.queryByText('故事时序轴')).not.toBeNull();
    });

    // 切换到故事时序轴
    const timelineTab = screen.getByText('故事时序轴');
    fireEvent.click(timelineTab);

    // 验证时序轴内容呈现
    await waitFor(() => {
      expect(screen.getByText('⚡ 因果结果：因绝境搏命而获得金手指逆转生机')).toBeDefined();
      expect(screen.getByText('🎣 章末留钩：神秘符印')).toBeDefined();
    });
  });
});
