// @vitest-environment jsdom
/** 本地体检条只展示（菜单合并线B）：头行摘要常驻、展开详情看指标卡；状态栏无徽章。 */
import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import EditorHealthStrip, { EDITOR_HEALTH_STRIP_ID } from '../EditorHealthStrip';
import EditorStatusBar from '../EditorStatusBar';

const theme = {
  border: '#ddd', toolbarBg: '#fff', textPrimary: '#111',
  textSecondary: '#555', textTertiary: '#999', accent: '#06c',
};
const stats = { total: 10, textCount: 8, nonText: 2, punctuation: 3, spaces: 1, newlines: 1 };
// >80 有效字，含套话「深吸一口气」与红线词
const longText =
  '他深吸一口气，推开那扇锈了半边的铁门。院子里静得能听见自己的心跳，' +
  '“有人吗？”他喊了一声，没人答应。墙角堆着旧木箱，箱盖上落满灰，' +
  '只有最上面那只被人动过，灰面留着一道新鲜的指痕。他蹲下身，屏住呼吸，' +
  '指尖刚碰到锁扣，屋里忽然传来椅子挪动的声音，紧接着是压低的说话声，' +
  '有人提到了洗钱渠道四个字。他立刻收回手，退到门边的阴影里。';

describe('EditorHealthStrip 体检条（只展示）', () => {
  beforeEach(() => localStorage.clear());

  it('头行常驻展示分数/套话/红线摘要，详情默认收起', () => {
    render(
      <EditorHealthStrip chapterText={longText} totalWordCount={5000} theme={theme} />,
    );
    const strip = screen.getByTestId('editor-health-strip');
    expect(strip.getAttribute('data-expanded')).toBe('false');
    expect(screen.getByText(/套话 1 处/)).toBeTruthy();
    expect(screen.getByText(/红线 1 处/)).toBeTruthy();
    expect(screen.queryByText('句长突发性')).toBeNull();
    // 无跨链/钉住/关闭钮（GuardPanel 只挂审稿菜单）
    expect(screen.queryByTestId('editor-health-open-guard')).toBeNull();
    expect(screen.queryByTestId('editor-health-open-micro')).toBeNull();
    expect(screen.queryByTestId('editor-health-pin')).toBeNull();
    expect(screen.queryByTestId('editor-health-close')).toBeNull();
  });

  it('展开详情显四维/套话/红线/签约进度，region+aria-label 齐全', () => {
    render(
      <EditorHealthStrip chapterText={longText} totalWordCount={5000} theme={theme} />,
    );
    fireEvent.click(screen.getByTestId('editor-health-toggle'));
    const strip = screen.getByTestId('editor-health-strip');
    expect(strip.id).toBe(EDITOR_HEALTH_STRIP_ID);
    expect(strip.getAttribute('role')).toBe('region');
    expect(strip.getAttribute('aria-label')).toBe('本地实时体检');
    expect(screen.getByText('本地体检（0 消耗 · 启发式）')).toBeTruthy();
    expect(screen.getByText('句长突发性')).toBeTruthy();
    expect(screen.getByText('对话占比')).toBeTruthy();
    expect(screen.getByText('段落呼吸感')).toBeTruthy();
    expect(screen.getByText(/深吸一口气×1/)).toBeTruthy();
    expect(screen.getByText(/洗钱渠道\(1\)/)).toBeTruthy();
    expect(screen.getByText(/签约里程碑/)).toBeTruthy();
    // 上榜维度四卡常驻：钩子/爽点/章末/黄金三章，无数据明示未评分
    expect(screen.getByTestId('editor-ranking-grid')).toBeTruthy();
    expect(screen.getByTestId('editor-ranking-opening_hook')).toBeTruthy();
    expect(screen.getByTestId('editor-ranking-payoff')).toBeTruthy();
    expect(screen.getByTestId('editor-ranking-ending_hook')).toBeTruthy();
    expect(screen.getByTestId('editor-ranking-golden_three').textContent).toContain('未评分');
    expect(screen.getByTestId('editor-ranking-score-chip')).toBeTruthy();
  });

  it('<80 字展开后显待充实提示，不编分数', () => {
    render(
      <EditorHealthStrip chapterText="他推开门。" totalWordCount={5} theme={theme} />,
    );
    fireEvent.click(screen.getByTestId('editor-health-toggle'));
    expect(screen.getByText(/写满 80 字后自动评估/)).toBeTruthy();
    expect(screen.queryByText('句长突发性')).toBeNull();
  });

  it('展开态持久化（沿用原钉住键）', () => {
    render(
      <EditorHealthStrip chapterText={longText} totalWordCount={5000} theme={theme} />,
    );
    const toggle = screen.getByTestId('editor-health-toggle');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(localStorage.getItem('lzh_editor_health_pinned')).toBe('true');
  });

  it('窄宽「更多」折叠开关切换 data-more-open / aria-expanded', () => {
    render(
      <EditorHealthStrip chapterText={longText} totalWordCount={5000} theme={theme} />,
    );
    fireEvent.click(screen.getByTestId('editor-health-toggle'));
    const more = screen.getByTestId('editor-health-more');
    expect(more.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(more);
    expect(more.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByTestId('editor-health-strip').getAttribute('data-more-open')).toBe('true');
  });
});

describe('EditorStatusBar 无体检徽章', () => {
  it('状态栏只剩字数/保存，体检只在体检条展示', () => {
    render(
      <EditorStatusBar chapterStats={stats} totalWordCount={5000} theme={theme} />,
    );
    expect(screen.queryByTestId('local-prose-metrics-badge')).toBeNull();
    expect(screen.queryByText(/文风体检/)).toBeNull();
    expect(screen.getByText(/本章字数/)).toBeTruthy();
  });
});
