/** @vitest-environment jsdom */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MicroAestheticDrawer } from '../MicroAestheticDrawer';

const mockAuditResult = {
  aesthetic_score: 65,
  level: 'warning',
  dialogue_analysis: {
    warnings: [],
    active_character_count: 0,
    dialogue_total: 0,
    pair_comparisons: [],
  },
  syntax_analysis: {
    isomorphic_clusters: [
      {
        start_para: 1,
        end_para: 3,
        clause_pattern: 3,
        paragraphs: [
          { para: 1, preview: '天地悠悠，风起云涌，剑鸣长空。' },
          { para: 2, preview: '岁月漫漫，雷落荒原，声动九霄。' },
        ],
      },
    ],
    isomorphism_rate: 60,
  },
  leading_echo_analysis: {
    leading_echo_clusters: [
      {
        repeat_count: 3,
        prefix: '然而',
        paras: [5, 6, 7],
        details: [
          { para: 5, preview: '然而韩立神色未变，拔剑出鞘。' },
          { para: 6, preview: '然而墨大夫冷笑一声，步步紧逼。' },
        ],
      },
    ],
    abnormal_freq_openers: { 然而: 3 },
  },
  warnings: ['连续 3 段以「然而...」起笔'],
  actionable_suggestions: ['删除段首多余的连接词'],
};

vi.mock('@/api/client', () => ({
  client: {
    post: vi.fn().mockImplementation(() =>
      Promise.resolve({
        data: {
          code: 0,
          data: mockAuditResult,
        },
      })
    ),
  },
}));

describe('G-06 微观文字美学审读一键采纳修补闭环 (MicroAestheticDrawer)', () => {
  it('点击定位按钮应触发 onJumpToExcerpt', async () => {
    const handleJump = vi.fn();
    render(
      <MicroAestheticDrawer
        open={true}
        onClose={() => {}}
        chapterContent="测试正文内容"
        onJumpToExcerpt={handleJump}
      />
    );

    await waitFor(() => {
      expect(screen.queryByText(/然而韩立神色未变/)).not.toBeNull();
    });

    const locateButtons = screen.getAllByRole('button', { name: /定位/i });
    expect(locateButtons.length).toBeGreaterThan(0);

    fireEvent.click(locateButtons[0]);
    expect(handleJump).toHaveBeenCalled();
  });

  it('点击一键去套话按钮应触发 onApplyPatch 并消除段首套话', async () => {
    const handlePatch = vi.fn();
    render(
      <MicroAestheticDrawer
        open={true}
        onClose={() => {}}
        chapterContent="测试正文内容"
        onApplyPatch={handlePatch}
      />
    );

    await waitFor(() => {
      expect(screen.queryByText(/然而韩立神色未变/)).not.toBeNull();
    });

    const patchButton = screen.getAllByRole('button', { name: /一键去套话/i })[0];
    expect(patchButton).toBeDefined();

    fireEvent.click(patchButton);
    expect(handlePatch).toHaveBeenCalledWith(
      '然而韩立神色未变，拔剑出鞘。',
      '韩立神色未变，拔剑出鞘。'
    );
  });

  it('【官方硬检测】列出高风险问题并支持一键修正可自动处理项', async () => {
    const handleReplace = vi.fn();
    const riskyText = [
      '★ 他愤怒地说：“走吧。',
      '特朗普在电视上宣称这药包治百病，',
      '- 力量 +1',
      '- 敏捷 +2',
    ].join('\n');

    render(
      <MicroAestheticDrawer
        open={true}
        onClose={() => {}}
        chapterContent={riskyText}
        onReplaceContent={handleReplace}
      />
    );

    await waitFor(() => {
      expect(screen.getAllByText(/官方硬检测/).length).toBeGreaterThan(0);
    });
    expect(screen.getAllByText(/特殊装饰符号/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/真实海外王室\/政要名/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/阻断导出/).length).toBeGreaterThan(0);

    const fixAllButton = screen.getByRole('button', { name: /一键修正可自动处理项/ });
    fireEvent.click(fixAllButton);
    expect(handleReplace).toHaveBeenCalledTimes(1);

    const nextText = handleReplace.mock.calls[0][0] as string;
    expect(nextText).not.toContain('★');
    expect(nextText).toContain('走吧。”');
    expect(nextText).toContain('特朗普在电视上宣称这药包治百病，');
  });

  it('【G-30 闭环】点击免检按钮应将词语加入白名单并携带 whitelist_patterns 触发审读', async () => {
    const { client } = await import('@/api/client');
    render(
      <MicroAestheticDrawer
        open={true}
        onClose={() => {}}
        chapterContent="然而韩立神色未变，拔剑出鞘。"
        novelId="test_novel_whitelist"
      />
    );

    await waitFor(() => {
      expect(screen.getAllByText(/连续 3 段以「然而...」起笔/).length).toBeGreaterThan(0);
    });

    // 找到免检「然而」按钮并点击
    const exemptBtn = screen.getAllByRole('button', { name: /免检「然而」/i })[0];
    expect(exemptBtn).toBeDefined();

    fireEvent.click(exemptBtn);

    // 验证 client.post 被再次调用且携带了 whitelist_patterns
    await waitFor(() => {
      expect(client.post).toHaveBeenCalledWith(
        '/guard/aesthetic/inspect',
        expect.objectContaining({
          whitelist_patterns: expect.arrayContaining(['然而']),
        })
      );
    });
  });
});
