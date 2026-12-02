// @vitest-environment jsdom
/**
 * T-217 创作面板统一落库的闸门。
 *
 *   a. 创作面板发一条 ⇒ 走同一套线程 API，且带 scope=editor + project_id + chapter_id
 *   b. 关掉页面再打开（重新挂载）⇒ 首屏即渲染出库里恢复的历史消息
 *
 * 反向验证：把这块改回"只存内存"（去掉 chatThread 接线 / 不调 resume），a 与 b 都会红。
 */
import { describe, it, expect, vi, beforeAll, afterEach, beforeEach } from 'vitest';
import { useState } from 'react';
import { render, screen, cleanup, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

const resumeMock = vi.fn();
const ensureThreadMock = vi.fn();
const appendMessageMock = vi.fn();

vi.mock('../../../api/chatThreads', () => {
  const chatRangeKey = (t: any) =>
    [t?.scope ?? '', t?.projectId ?? '', t?.chapterId ?? '', t?.stage ?? '']
      .map((v: any) => (v == null ? '' : String(v).trim()))
      .join('|');
  return {
    chatRangeKey,
    default: {
      resume: (...args: any[]) => resumeMock(...args),
      ensureThread: (...args: any[]) => ensureThreadMock(...args),
      appendMessage: (...args: any[]) => appendMessageMock(...args),
      listMessages: vi.fn(async () => []),
      renameThread: vi.fn(async () => undefined),
      autoTitle: vi.fn(async () => false),
      deleteThread: vi.fn(async () => true),
      search: vi.fn(async () => []),
      listThreads: vi.fn(async () => []),
    },
  };
});

vi.mock('../../../api/client', () => ({
  default: {
    get: vi.fn(async () => ({ data: {} })),
    post: vi.fn(async () => ({ data: {} })),
    delete: vi.fn(async () => ({ data: {} })),
  },
  zhErr: (e: unknown) => String(e),
  unwrapData: (r: any) => r?.data?.data ?? r?.data,
}));

import AIChatPanel from '../AIChatPanel';
import type { AIMessage } from '../editorTypes';

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  global.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  (window as any).matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
});

beforeEach(() => {
  resumeMock.mockReset();
  ensureThreadMock.mockReset();
  appendMessageMock.mockReset();
  resumeMock.mockResolvedValue({ thread: null, messages: [] });
  ensureThreadMock.mockResolvedValue({ id: 77, title: '新对话', scope: 'editor' });
  appendMessageMock.mockResolvedValue({ id: 1, created: true });
});

afterEach(() => cleanup());

const theme = {
  bg: 'var(--ds-bg)', cardBg: 'var(--ds-surface)', border: 'var(--ds-border)',
  textPrimary: 'var(--ds-text-primary)', textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)', accent: 'var(--ds-accent)', accentHover: 'var(--ds-accent-hover)',
};

const EDITOR_SCOPE = { scope: 'editor' as const, projectId: 'novel_1', chapterId: 'chapter_7' };

function Harness({
  chatThread,
  initial,
}: {
  chatThread?: typeof EDITOR_SCOPE | null;
  initial?: AIMessage[];
}) {
  const [msgs, setMsgs] = useState<AIMessage[]>(initial ?? []);
  return (
    <AIChatPanel
      theme={theme as any}
      isDark={false}
      selectedModel="m1"
      setSelectedModel={() => {}}
      models={[{ id: 'm1', name: '测试模型', model: 'test-model', provider: 'local' }]}
      handleModelChange={() => {}}
      connectionStatus="success"
      connectionMessage="已连接"
      modelConfigOpen={false}
      setModelConfigOpen={() => {}}
      aiMessages={msgs}
      setAiMessages={setMsgs as any}
      aiInput=""
      setAiInput={() => {}}
      aiLoading={false}
      handleSendMessage={async () => {}}
      handleClearChatHistory={async () => {}}
      navigate={() => {}}
      referenceNovelIds={[]}
      setReferenceNovelIds={() => {}}
      webSearchMode="off"
      setWebSearchMode={() => {}}
      authorRulesMode="on"
      setAuthorRulesMode={() => {}}
      chatThread={(chatThread ?? null) as any}
    />
  );
}

describe('T-217 b) 创作面板重新打开即恢复历史对话', () => {
  it('恢复库里的历史消息并在首屏渲染出来', async () => {
    resumeMock.mockResolvedValue({
      thread: { id: 9, title: '上次的雪夜', scope: 'editor' },
      messages: [
        { id: 11, threadId: 9, role: 'user', content: '上次问的雪夜追杀怎么起头', createdAt: '2026-10-29T10:00:00' },
        { id: 12, threadId: 9, role: 'assistant', content: '上次答的从第三章开始收网', createdAt: '2026-10-29T10:01:00' },
      ],
    });

    render(<Harness chatThread={EDITOR_SCOPE} />);

    // 首屏（首次挂载）就应看到库里的历史，不依赖用户再发一条
    expect(await screen.findByText(/上次问的雪夜追杀怎么起头/)).toBeInTheDocument();
    expect(await screen.findByText(/上次答的从第三章开始收网/)).toBeInTheDocument();
  });

  it('恢复时按 scope + project_id + chapter_id 取线程', async () => {
    render(<Harness chatThread={EDITOR_SCOPE} />);
    await waitFor(() => expect(resumeMock).toHaveBeenCalled());
    const [target] = resumeMock.mock.calls[0];
    expect(target.scope).toBe('editor');
    expect(target.projectId).toBe('novel_1');
    expect(target.chapterId).toBe('chapter_7');
  });

  it('恢复到的历史消息不会被再写一遍（不产生重复行）', async () => {
    resumeMock.mockResolvedValue({
      thread: { id: 9, title: '上次的雪夜', scope: 'editor' },
      messages: [
        { id: 11, threadId: 9, role: 'user', content: '历史里的提问', createdAt: '2026-10-29T10:00:00' },
      ],
    });
    render(<Harness chatThread={EDITOR_SCOPE} />);
    await screen.findByText(/历史里的提问/);
    await new Promise((r) => setTimeout(r, 30));
    expect(appendMessageMock).not.toHaveBeenCalled();
  });
});

describe('T-217 a) 创作面板新消息落库带 scope + 项目 + 章节', () => {
  it('面板里的用户消息写进 editor 线程并带正确范围', async () => {
    render(
      <Harness
        chatThread={EDITOR_SCOPE}
        initial={[
          { id: 'msg_u1', role: 'user', content: '这一段的节奏能不能再压一压', timestamp: '2026-10-30T01:00:00' } as AIMessage,
        ]}
      />,
    );

    await waitFor(() => expect(appendMessageMock).toHaveBeenCalled());
    const [createArg] = ensureThreadMock.mock.calls[0];
    expect(createArg.scope).toBe('editor');
    expect(createArg.projectId).toBe('novel_1');
    expect(createArg.chapterId).toBe('chapter_7');

    const [threadId, body] = appendMessageMock.mock.calls[0];
    expect(threadId).toBe(77);
    expect(body.role).toBe('user');
    expect(body.content).toContain('节奏能不能再压一压');
    // msg_key 与后端范围键同口径，跨端幂等靠它
    expect(body.msgKey).toBe('editor|novel_1|chapter_7|::msg_u1');
  });

  it('同一条消息重复渲染只落一行（msg_key 幂等）', async () => {
    const { rerender } = render(
      <Harness
        chatThread={EDITOR_SCOPE}
        initial={[{ id: 'msg_u2', role: 'user', content: '只该写一次', timestamp: '2026-10-30T01:00:00' } as AIMessage]}
      />,
    );
    await waitFor(() => expect(appendMessageMock).toHaveBeenCalledTimes(1));
    rerender(
      <Harness
        chatThread={EDITOR_SCOPE}
        initial={[{ id: 'msg_u2', role: 'user', content: '只该写一次', timestamp: '2026-10-30T01:00:00' } as AIMessage]}
      />,
    );
    await new Promise((r) => setTimeout(r, 30));
    expect(appendMessageMock).toHaveBeenCalledTimes(1);
  });

  it('落库失败不影响对话渲染（降级为本次不持久化）', async () => {
    appendMessageMock.mockRejectedValue(new Error('db locked'));
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    render(
      <Harness
        chatThread={EDITOR_SCOPE}
        initial={[{ id: 'msg_u3', role: 'user', content: '落库失败也要看得见', timestamp: '2026-10-30T01:00:00' } as AIMessage]}
      />,
    );
    expect(await screen.findByText(/落库失败也要看得见/)).toBeInTheDocument();
    warn.mockRestore();
  });

  it('没给对话范围时不碰库（不凭空建线程）', async () => {
    render(
      <Harness
        chatThread={null}
        initial={[{ id: 'msg_u4', role: 'user', content: '没有范围的消息', timestamp: '2026-10-30T01:00:00' } as AIMessage]}
      />,
    );
    await new Promise((r) => setTimeout(r, 30));
    expect(resumeMock).not.toHaveBeenCalled();
    expect(ensureThreadMock).not.toHaveBeenCalled();
    expect(appendMessageMock).not.toHaveBeenCalled();
  });
});
