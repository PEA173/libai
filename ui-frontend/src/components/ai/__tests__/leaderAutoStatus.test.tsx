// @vitest-environment jsdom
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { ComposerLeaderModeToggle } from '../ComposerLeaderModeToggle';
import { judgeLeaderForSend, resetLeaderMode } from '@/lib/autoLeaderMode';

describe('指挥模式状态提示（自适应，无开关）', () => {
  beforeEach(() => resetLeaderMode());

  it('没判定/简单任务：不占位', () => {
    const { container } = render(<ComposerLeaderModeToggle />);
    expect(container.firstChild).toBeNull();
    judgeLeaderForSend('你好');
    const { container: c2 } = render(<ComposerLeaderModeToggle />);
    expect(c2.firstChild).toBeNull();
  });

  it('复杂任务自动进入：显示指挥·自动，不是按钮', () => {
    judgeLeaderForSend('全软件排查一遍边边角落，没仔细的地方都修完');
    render(<ComposerLeaderModeToggle />);
    const el = screen.getByTestId('ai-composer-leader-mode');
    expect(el.textContent).toContain('指挥·自动');
    expect(el.tagName).not.toBe('BUTTON');
    expect(el.getAttribute('data-auto')).toBe('1');
  });
});
