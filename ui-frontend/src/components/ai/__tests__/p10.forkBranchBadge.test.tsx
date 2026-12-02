// @vitest-environment jsdom
/**
 * P0-10：会话分支在列表里可见（不是只存在数据里）。
 *
 * 钉住两条：
 * 1. 带 parentId 的会话显示「分支」标记，tooltip 说清分支自谁、从第几轮；
 * 2. 普通会话不显示分支标记（避免给所有会话都挂一个假的"分支"）。
 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import type { ChatSession, Message } from '../../GlobalAIAssistant.types';
import { GlobalChatSessionList } from '../GlobalChatSessionList';

const msg = (id: string, role: 'user' | 'assistant', content: string): Message => ({
  id,
  role,
  content,
  timestamp: new Date().toISOString(),
  status: 'done',
});

const parent: ChatSession = {
  id: 'parent-1',
  title: '原会话',
  messages: [msg('u1', 'user', '第一问'), msg('a1', 'assistant', '第一答')],
  createdAt: new Date().toISOString(),
  updatedAt: new Date().toISOString(),
};

const branch: ChatSession = {
  id: 'branch-1',
  title: '原会话 · 分支',
  messages: [msg('u1', 'user', '第一问'), msg('a1', 'assistant', '第一答')],
  createdAt: new Date().toISOString(),
  updatedAt: new Date().toISOString(),
  parentId: parent.id,
  parentTitle: parent.title,
  forkTurn: 2,
};

function renderList(sessions: ChatSession[]) {
  return render(
    <GlobalChatSessionList
      draft={null}
      sessions={sessions}
      currentSessionId={branch.id}
      hasMessages={true}
      isDark={false}
      onSelect={() => {}}
      onDelete={() => {}}
    />,
  );
}

describe('P0-10 会话分支在列表里可见', () => {
  it('分支会话显示「分支」标记与父会话提示', () => {
    renderList([branch, parent]);
    const badge = screen.getByTestId('chat-session-fork-badge');
    expect(badge).toHaveTextContent('分支');
    expect(badge.getAttribute('title')).toContain('原会话');
    expect(badge.getAttribute('title')).toContain('第 2 轮');
  });

  it('普通会话不显示分支标记', () => {
    renderList([parent]);
    expect(screen.queryByTestId('chat-session-fork-badge')).toBeNull();
  });
});
