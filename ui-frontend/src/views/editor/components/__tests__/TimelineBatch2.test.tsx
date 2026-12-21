/** @vitest-environment jsdom */
/**
 * 时间线批2：章节轴排序/刻度、单位切换、密集折叠、故事留白、
 * 金色菱形关键转折、分支新建、点轴添加、伏笔埋收、缩放回原点。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import {
  TimelineLinearView,
  sortTimelineEvents,
  storyYearOf,
  type TimelineLinearEvent,
} from '../TimelineLinearView';

function ev(partial: Partial<TimelineLinearEvent> & { id: number; title: string }): TimelineLinearEvent {
  return {
    era: '主线',
    timeLabel: '',
    description: '',
    linkedEntities: [],
    sortOrder: partial.id * 10,
    ...partial,
  };
}

const EVENTS: TimelineLinearEvent[] = [
  ev({ id: 3, title: '第十章决战', timeLabel: '天元历五年', linkedEntities: ['章节:第10章', '角色:陈然', '地点:青云城'], sortOrder: 10 }),
  ev({ id: 1, title: '第一章入城', timeLabel: '天元历元年', linkedEntities: ['章节:第1章', '角色:陈然'], sortOrder: 9990 }),
  ev({ id: 2, title: '第二章补记', timeLabel: '天元历二年', linkedEntities: ['章节:第2章'], sortOrder: 8880 }),
  // 第5章密集 5 条 → 折叠 +3
  ev({ id: 5, title: '夜探一', linkedEntities: ['章节:第5章'], sortOrder: 5010 }),
  ev({ id: 6, title: '夜探二', linkedEntities: ['章节:第5章'], sortOrder: 5020, isTurningPoint: true }),
  ev({ id: 7, title: '夜探三', linkedEntities: ['章节:第5章'], sortOrder: 5030 }),
  ev({ id: 8, title: '夜探四', linkedEntities: ['章节:第5章'], sortOrder: 5040 }),
  ev({ id: 9, title: '夜探五', linkedEntities: ['章节:第5章'], sortOrder: 5050 }),
  ev({ id: 10, title: '暗线布局', era: '暗线', linkedEntities: ['章节:第6章'], sortOrder: 6010, side: 'down' }),
];

describe('时间线批2 章节轴', () => {
  it('章节序优先：sortOrder 混排也不乱，补旧章落正确位置', () => {
    const sorted = sortTimelineEvents(EVENTS);
    expect(sorted.map((e) => e.title).slice(0, 3)).toEqual(['第一章入城', '第二章补记', '夜探一']);
    expect(sorted[sorted.length - 1].title).toBe('第十章决战');
  });

  it('卡片显示第几章/人物/地点，轴上有章节刻度，关键转折金色菱形', () => {
    render(<TimelineLinearView events={EVENTS} chapterCount={10} />);
    const card = screen.getByTestId('timeline-node-3');
    expect(card.textContent).toContain('第10章');
    expect(card.textContent).toContain('陈然');
    expect(card.textContent).toContain('@青云城');
    expect(screen.getAllByTestId('timeline-tick').length).toBeGreaterThanOrEqual(10);
    expect(screen.getByText('第1章')).toBeDefined();
    const dot = screen.getByTestId('timeline-axis-dot-6');
    expect(dot.getAttribute('data-turning-diamond')).toBe('true');
    expect(screen.getByTestId('timeline-node-6').textContent).toContain('关键转折');
    // 上下：手动 side=down 生效
    expect(screen.getByTestId('timeline-node-10').dataset.side).toBe('down');
  });

  it('密集折叠 +3 可展开，故事留白标出', () => {
    render(<TimelineLinearView events={EVENTS} chapterCount={10} />);
    expect(screen.queryByTestId('timeline-node-9')).toBeNull();
    const fold = screen.getByTestId('timeline-fold-主线|5');
    expect(fold.textContent).toContain('+3');
    fireEvent.click(fold);
    expect(screen.getByTestId('timeline-node-9')).toBeDefined();
    // 第6章后到第10章：7-9 章留白
    expect(screen.getByTestId('timeline-gaps').textContent).toContain('第7–9章无事件');
  });

  it('单位四档切换刻度跟着变，数据不丢', () => {
    render(<TimelineLinearView events={EVENTS} chapterCount={10} />);
    fireEvent.click(screen.getByTestId('timeline-unit-year'));
    expect(screen.getByText('第1年')).toBeDefined();
    expect(screen.getByTestId('timeline-node-3')).toBeDefined();
    fireEvent.click(screen.getByTestId('timeline-unit-era'));
    expect(screen.getAllByText('天元历').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByTestId('timeline-unit-node'));
    expect(screen.getByText('节点1')).toBeDefined();
    fireEvent.click(screen.getByTestId('timeline-unit-chapter'));
    expect(screen.getByText('第10章')).toBeDefined();
  });

  it('年份解析：天元历三年/元年/故事年份字段优先', () => {
    expect(storyYearOf(ev({ id: 1, title: 'x', timeLabel: '天元历三年冬' }))).toBe(3);
    expect(storyYearOf(ev({ id: 2, title: 'x', timeLabel: '天元历元年' }))).toBe(1);
    expect(storyYearOf(ev({ id: 3, title: 'x', timeLabel: '天元历三年', storyYear: 7 }))).toBe(7);
    expect(storyYearOf(ev({ id: 4, title: 'x', timeLabel: '第3章' }))).toBeNull();
  });

  it('分支列表可新建，点轴添加带落点，缩放回原点', () => {
    const onCreateBranch = vi.fn();
    const onAddAt = vi.fn();
    render(
      <TimelineLinearView
        events={EVENTS}
        chapterCount={10}
        branches={['主线', '暗线']}
        onCreateBranch={onCreateBranch}
        onAddAt={onAddAt}
      />,
    );
    expect(screen.getByTestId('timeline-branch-暗线')).toBeDefined();
    fireEvent.change(screen.getByTestId('timeline-new-branch-input'), { target: { value: '回忆线' } });
    fireEvent.click(screen.getByTestId('timeline-new-branch'));
    expect(onCreateBranch).toHaveBeenCalledWith('回忆线');

    const canvas = screen.getByTestId('timeline-axis-canvas');
    fireEvent.click(canvas, { clientX: 400, clientY: 120 });
    expect(onAddAt).toHaveBeenCalled();
    const spot = onAddAt.mock.calls[0][0];
    expect(spot.chapterNo).toBeGreaterThanOrEqual(1);
    expect(spot.branch).toBe('主线');

    fireEvent.click(screen.getByTestId('timeline-zoom-in'));
    expect(screen.getByText('140%')).toBeDefined();
    fireEvent.click(screen.getByTestId('timeline-reset-view'));
    expect(screen.getByText('100%')).toBeDefined();
  });

  it('伏笔埋收：未收标出，点伏笔跳章', () => {
    const onJump = vi.fn();
    render(
      <TimelineLinearView
        events={EVENTS}
        chapterCount={10}
        foreshadows={[
          { id: 'fs-1', title: '铜镜来历', plantChapter: 2, resolveChapter: 9, resolved: true },
          { id: 'fs-2', title: '黑袍人身份', plantChapter: 3, resolveChapter: null, resolved: false },
        ]}
        onJumpToChapter={onJump}
      />,
    );
    const list = screen.getByTestId('timeline-foreshadows');
    expect(list.textContent).toContain('铜镜来历');
    expect(list.textContent).toContain('收于第9章');
    expect(list.textContent).toContain('未收');
    fireEvent.click(screen.getByTestId('timeline-foreshadow-chip-fs-2'));
    expect(onJump).toHaveBeenCalledWith(3);
  });
});
