// @vitest-environment jsdom
/** 本地实时体检 in-flow 展开条：替代 Popover 遮挡，徽章点击开合、钉住、跨链、aria。 */
import { describe, expect, it, vi } from 'vitest';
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

describe('EditorHealthStrip 展开条', () => {
  it('closed 不渲染（正文不被顶、更不被盖）', () => {
    render(
      <EditorHealthStrip open={false} pinned={false} chapterText={longText}
        totalWordCount={5000} theme={theme} onClose={vi.fn()} onTogglePin={vi.fn()} />,
    );
    expect(screen.queryByTestId('editor-health-strip')).toBeNull();
  });

  it('open 显四维/套话/红线/签约进度，region+aria-label 齐全', () => {
    render(
      <EditorHealthStrip open pinned={false} chapterText={longText}
        totalWordCount={5000} theme={theme} onClose={vi.fn()} onTogglePin={vi.fn()} />,
    );
    const strip = screen.getByTestId('editor-health-strip');
    expect(strip.id).toBe(EDITOR_HEALTH_STRIP_ID);
    expect(strip.getAttribute('role')).toBe('region');
    expect(strip.getAttribute('aria-label')).toBe('本地实时体检');
    expect(screen.getByText('本地实时体检（0 消耗）')).toBeTruthy();
    expect(screen.getByText('句长突发性')).toBeTruthy();
    expect(screen.getByText('对话占比')).toBeTruthy();
    expect(screen.getByText('段落呼吸感')).toBeTruthy();
    expect(screen.getByText(/深吸一口气×1/)).toBeTruthy();
    expect(screen.getByText(/洗钱渠道\(1\)/)).toBeTruthy();
    expect(screen.getByText(/签约里程碑/)).toBeTruthy();
  });

  it('<80 字显待充实提示，不编分数', () => {
    render(
      <EditorHealthStrip open pinned={false} chapterText="他推开门。"
        totalWordCount={5} theme={theme} onClose={vi.fn()} onTogglePin={vi.fn()} />,
    );
    expect(screen.getByText(/写满 80 字后自动评估/)).toBeTruthy();
    expect(screen.queryByText('句长突发性')).toBeNull();
  });

  it('钉住/关闭/跨链按钮回调与 aria-pressed', () => {
    const onClose = vi.fn();
    const onTogglePin = vi.fn();
    const onMicro = vi.fn();
    const onGuard = vi.fn();
    render(
      <EditorHealthStrip open pinned chapterText={longText} totalWordCount={5000}
        theme={theme} onClose={onClose} onTogglePin={onTogglePin}
        onOpenMicroAesthetic={onMicro} onOpenGuardPanel={onGuard} />,
    );
    const pin = screen.getByTestId('editor-health-pin');
    expect(pin.getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(pin);
    expect(onTogglePin).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId('editor-health-open-micro'));
    expect(onMicro).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId('editor-health-open-guard'));
    expect(onGuard).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId('editor-health-close'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('窄宽「更多」折叠开关切换 data-more-open / aria-expanded', () => {
    render(
      <EditorHealthStrip open pinned={false} chapterText={longText}
        totalWordCount={5000} theme={theme} onClose={vi.fn()} onTogglePin={vi.fn()} />,
    );
    const more = screen.getByTestId('editor-health-more');
    expect(more.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(more);
    expect(more.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByTestId('editor-health-strip').getAttribute('data-more-open')).toBe('true');
  });
});

describe('EditorStatusBar 体检徽章', () => {
  it('徽章是真 button：aria-expanded/controls，点击开合，无 Popover 大浮层', () => {
    const onToggleHealth = vi.fn();
    render(
      <EditorStatusBar chapterStats={stats} totalWordCount={5000} chapterText={longText}
        healthOpen={false} healthPinned={false} onToggleHealth={onToggleHealth} theme={theme} />,
    );
    const badge = screen.getByTestId('local-prose-metrics-badge');
    expect(badge.tagName).toBe('BUTTON');
    expect(badge.getAttribute('aria-expanded')).toBe('false');
    expect(badge.getAttribute('aria-controls')).toBe(EDITOR_HEALTH_STRIP_ID);
    expect(badge.getAttribute('data-status-id')).toBe('status.editor.health');
    // 明细不在底栏 DOM 里（在 in-flow 展开条），hover 不会弹大浮层盖正文
    expect(screen.queryByText('本地实时体检（0 消耗）')).toBeNull();
    fireEvent.click(badge);
    expect(onToggleHealth).toHaveBeenCalledTimes(1);
  });

  it('展开+钉住态 aria-expanded=true', () => {
    render(
      <EditorStatusBar chapterStats={stats} totalWordCount={5000} chapterText={longText}
        healthOpen healthPinned onToggleHealth={vi.fn()} theme={theme} />,
    );
    expect(screen.getByTestId('local-prose-metrics-badge').getAttribute('aria-expanded')).toBe('true');
  });
});
