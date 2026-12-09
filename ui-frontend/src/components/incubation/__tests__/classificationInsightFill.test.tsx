// @vitest-environment jsdom
/**
 * 从「多榜 AI 解读」创建的项目：第一步（分类与标签）必须与手动新建不同。
 *
 * 现场（2026-12-08 用户反馈）：点「以此新建孵化项目」进入工作区后，解读报告
 * 完全没有被用起来，流派/标签仍要用户从零手填。
 * 2026-12-09 追加：自动填充不能慢（原实现要等一次 LLM），改为报告正文与词库的
 * **确定性匹配**，进入页面即填好；「按报告重填」才是显式 AI 深挖。
 *
 * 这里钉三件事：
 *   a. 命中解读来源 ⇒ 出现「本项目由多榜 AI 解读创建」的说明条；
 *   b. 流派/标签为空时即时按报告匹配词库并写入蓝图（不调模型、不等待）；
 *   c. 手动新建项目：不出现说明条、不写任何东西。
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

import ClassificationPanel, { matchReportToLexicon } from '../ClassificationPanel';

const schedule = vi.fn();

const REPORT =
  '【榜单 AI 解读报告：测试（样本 232 本）】\n\n'
  + '## 核心结论\n题材以女性互助与追妻火葬场为主，强调第一人称与极限反转。';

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
      sources_text: REPORT,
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
  it('纯函数：报告正文能匹配到词库内的流派与标签', () => {
    const matched = matchReportToLexicon(REPORT, 'female', 'short');
    expect(matched.genres).toContain('追妻火葬场');
    expect(matched.tags).toContain('第一人称');
    expect(matched.tags).toContain('极限反转');
    // 只返回词库里真实存在的项
    expect(matched.genres.every((g) => typeof g === 'string' && g.length > 1)).toBe(true);
  });

  it('出现解读来源说明条，并即时按报告填入（不调用模型）', async () => {
    render(
      <App>
        <ClassificationPanel project={insightProject()} isDark={false} autoSave={{ schedule } as any} />
      </App>,
    );

    expect(await screen.findByText(/由「多榜 AI 解读」创建/)).toBeInTheDocument();
    // 提示里带上报告的样本规模
    expect(screen.getByText(/232 本样本/)).toBeInTheDocument();

    await waitFor(() =>
      expect(schedule).toHaveBeenCalledWith(
        expect.objectContaining({
          blueprint: expect.objectContaining({
            core_genres: expect.arrayContaining(['追妻火葬场']),
            key_tags: expect.arrayContaining(['第一人称']),
          }),
        }),
      ),
    );
    // 秒填走的是规则匹配：不发起 LLM 生成
    expect(generateStageStrictMock).not.toHaveBeenCalled();
  });

  it('手动新建（无解读来源）不出现说明条，也不自动写入', async () => {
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
    expect(schedule).not.toHaveBeenCalled();
    expect(generateStageStrictMock).not.toHaveBeenCalled();
  });
});
