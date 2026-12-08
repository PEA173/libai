// @vitest-environment jsdom
/**
 * 从「多榜 AI 解读」创建的项目：第一步（分类与标签）必须与手动新建不同。
 *
 * 现场（2026-12-08 用户反馈）：点「以此新建孵化项目」进入工作区后，解读报告
 * 完全没有被用起来，流派/标签仍要用户从零手填。
 *
 * 这里钉两件事：
 *   a. 命中解读来源 ⇒ 出现「本项目由多榜 AI 解读创建」的说明条；
 *   b. 流派/标签为空时自动按报告生成并写入蓝图（不用手填、不用点按钮）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';

const { generateStageStrictMock } = vi.hoisted(() => ({
  generateStageStrictMock: vi.fn(async () => ({
    fields: { genres: ['追妻火葬场'], tags: ['第一人称'] },
  })),
}));

vi.mock('@/api/incubate', () => ({
  generateStageStrict: (...args: unknown[]) => generateStageStrictMock(...(args as [])),
}));
vi.mock('@/api/thesis', () => ({
  fetchMarketHeat: vi.fn(async () => ({ hot_tags: [], sample_count: 0, books_count: 0, updated_at: '' })),
}));

import ClassificationPanel from '../ClassificationPanel';

const schedule = vi.fn();

function insightProject() {
  return {
    project_id: 'ip_insight_1',
    project_name: '选题 · 测试',
    blueprint: {
      story_length: 'short',
      word_count_tier: '1w_3w',
      channel: 'female',
      category: '现实情感',
      genre: '短篇-现实情感',
      core_genres: [],
      key_tags: [],
      thesis_source: '多榜 AI 解读 · 测试',
      title: '',
      intro: '',
    },
    ai_content: {
      sources_text: '【榜单 AI 解读报告：测试（样本 232 本）】\n\n覆盖榜：盐言盐气榜 A/B/C…',
      source_cards: [
        {
          type: 'ai_ideation',
          id: 'mbi_card_1',
          title: '榜单解读 · 测试',
          content: '报告节选',
          metadata: { source_type: 'multi_board_insight', total_books: 232, boards: ['A', 'B', 'C'] },
          added_at: new Date().toISOString(),
        },
      ],
    },
    stage_contents: {},
  } as any;
}

beforeEach(() => {
  schedule.mockReset();
  generateStageStrictMock.mockClear();
});

describe('解读来源项目的分类与标签第一步', () => {
  it('出现解读来源说明条，并按报告自动填入流派与标签', async () => {
    render(
      <App>
        <ClassificationPanel project={insightProject()} isDark={false} autoSave={{ schedule } as any} />
      </App>,
    );

    expect(await screen.findByText(/由「多榜 AI 解读」创建/)).toBeInTheDocument();
    await waitFor(() => expect(generateStageStrictMock).toHaveBeenCalledTimes(1));

    // 提示里带上报告的样本规模
    expect(screen.getByText(/232 本样本/)).toBeInTheDocument();

    await waitFor(() =>
      expect(schedule).toHaveBeenCalledWith(
        expect.objectContaining({
          blueprint: expect.objectContaining({
            core_genres: ['追妻火葬场'],
            key_tags: ['第一人称'],
          }),
        }),
      ),
    );
  });

  it('手动新建（无解读来源）不出现说明条，也不自动生成', async () => {
    const manual = insightProject();
    manual.blueprint.thesis_source = '';
    manual.ai_content = { sources_text: '', source_cards: [] };

    render(
      <App>
        <ClassificationPanel project={manual} isDark={false} autoSave={{ schedule } as any} />
      </App>,
    );

    await waitFor(() => expect(screen.getByText('分类与标签')).toBeInTheDocument());
    expect(screen.queryByText(/由「多榜 AI 解读」创建/)).toBeNull();
    expect(generateStageStrictMock).not.toHaveBeenCalled();
  });
});
