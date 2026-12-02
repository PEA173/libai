// @vitest-environment jsdom
/**
 * #44：「盲写」必须常显在生成按钮旁边，不能只藏在点开才看得见的注入清单里
 *
 * 用户拍板的口径是「不拦，但把盲写写到脸上」。注入清单里的分类计数只有点开 Popover
 * 或弹窗才看得见，而新手在阶段页上看到的就是那颗「注入 N 字 · M 本」标签——
 * 它过去把 5 本未拆书也计成「5 本」，等于在按钮上骗人。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { App } from 'antd';
import StageAiGenerateButton from '@/components/incubation/StageAiGenerateButton';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

// 清单首行的三类计数分散在同一 div 的多个 <span> 里，按整行文本断言
const manifestLine = async (re: RegExp) => {
  const node = await screen.findByText(re);
  const row = node.closest('div') ?? node;
  return row.textContent ?? '';
};
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const autoSave = () =>  ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as
    ReturnType<typeof useAutoSaveIncubation>;

const rankingCards = (n: number) =>
  Array.from({ length: n }, (_x, i) => ({
    type: 'ranking',
    book_title: `榜单书${i + 1}`,
    category: '科幻末世',
    tags: ['末世'],
    description: '榜单简介一句。',
  }));

const projectWith = (cards: any[]): IncubationProject =>
  ({
    project_id: 'ip_blind',
    current_stage: 'world',
    blueprint: { channel: 'male', category: '科幻末世', title: '测试书名', intro: '测试简介' },
    stage_contents: {},
    ai_content: { source_cards: cards },
  }) as unknown as IncubationProject;

const renderButton = (project: IncubationProject) =>
  render(
    <App>
      <StageAiGenerateButton project={project} autoSave={autoSave()} stage="world" />
    </App>,
  );

describe('生成按钮旁的常显标注', () => {
  it('对标书全部未拆书时，标签直说「盲写」并给出本数', () => {
    renderButton(projectWith(rankingCards(5)));
    const tag = screen.getByText(/盲写/);
    expect(tag.textContent).toContain('5');
  });

  it('有拆书情报时不再标盲写，并按「有情报本数/总本数」计', () => {
    renderButton(projectWith([
      ...rankingCards(2),
      {
        type: 'book_analysis',
        book_title: '榜单书1',
        coverage: { report: { genre_track: '末世基建流', one_line_story: '一句话主线' } },
      },
    ]));
    expect(screen.queryByText(/盲写/)).toBeNull();
    expect(screen.getByText(/1\/2 本有拆书情报/)).toBeTruthy();
  });

  it('一本对标书都没有时同样标盲写（0 本不是"全都有情报"）', () => {
    renderButton(projectWith([]));
    expect(screen.getByText(/盲写/)).toBeTruthy();
  });

  // 下面两条锁的是注入清单的文案分类。它们是在改完文案之后补的（特征化测试），
  // 不是 test-first——作用是防止以后又把未拆书的本重新计回「有情报」里说满话。
  it('点开注入标签：未拆书的本不计进「有拆书机制分析」', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    renderButton(projectWith(rankingCards(5)));
    await userEvent.click(screen.getByText(/盲写/));
    const row = await manifestLine(/有拆书机制分析/);
    expect(row).toContain('仅标题参考 5 本');
    expect(row).not.toContain('带实质情报');
  });

  it('混合来源时分两类分开报数（1 本有机制分析 + 1 本仅标题参考）', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    renderButton(projectWith([
      ...rankingCards(2),
      {
        type: 'book_analysis',
        book_title: '榜单书1',
        coverage: { report: { genre_track: '末世基建流', one_line_story: '一句话主线' } },
      },
    ]));
    await userEvent.click(screen.getByText(/本有拆书情报/));
    const row = await manifestLine(/有拆书机制分析/);
    expect(row).toContain('有拆书机制分析 1 本');
    expect(row).toContain('仅标题参考 1 本');
  });
});
