// @vitest-environment jsdom
/**
 * T-181 历史对话页：列表 / 搜索 / 继续对话（回填进新会话）/ 删除 / 清空 / 空态。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntApp } from 'antd';

const listMock = vi.fn();
const openMock = vi.fn();
const createMock = vi.fn();
const continueMock = vi.fn();
const appendMock = vi.fn();
const renameMock = vi.fn();
const deleteMock = vi.fn();
const clearMock = vi.fn();
const modesMock = vi.fn();
const chatMock = vi.fn();

vi.mock('../../../api/assistantHub', () => ({
  assistantHubApi: {
    listSessions: (...a: any[]) => listMock(...a),
    openSession: (...a: any[]) => openMock(...a),
    createSession: (...a: any[]) => createMock(...a),
    continueSession: (...a: any[]) => continueMock(...a),
    appendMessage: (...a: any[]) => appendMock(...a),
    renameSession: (...a: any[]) => renameMock(...a),
    deleteSession: (...a: any[]) => deleteMock(...a),
    clearSessions: (...a: any[]) => clearMock(...a),
    listModes: (...a: any[]) => modesMock(...a),
  },
}));

vi.mock('../../../api/ai', () => ({
  aiChatWithUsage: (...a: any[]) => chatMock(...a),
}));

import HistoryConsole from '../HistoryConsole';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}

class ResizeObserverStub {
  observe() { /* noop */ }
  unobserve() { /* noop */ }
  disconnect() { /* noop */ }
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver =
  (globalThis as unknown as { ResizeObserver?: unknown }).ResizeObserver || ResizeObserverStub;

const STORAGE = {
  dbPath: 'G:/lzh/backend/data/app.db',
  dataDir: 'G:/lzh/backend/data',
  sessionsTable: 'assistant_chat_sessions',
  kernelRoot: 'G:/lzh/data/dsh-home/sessions',
  kernelRootExists: true,
};

function session(over: Record<string, any> = {}) {
  return {
    id: 'as_1',
    title: '第一章改写',
    model: 'v4-flash',
    mode: 'standard',
    messageCount: 2,
    createdAt: '2026-10-27T10:00:00+08:00',
    updatedAt: '2026-10-27T10:30:00+08:00',
    source: 'local',
    readOnly: false,
    ...over,
  };
}

const THREE = [
  session({ id: 'as_1', title: '第一章改写', model: 'v4-flash', messageCount: 2 }),
  session({ id: 'as_2', title: '结局讨论', model: 'v4-pro', messageCount: 5 }),
  session({ id: 'as_3', title: '人物小传', model: 'v4-flash', messageCount: 1 }),
];

function paged(sessions: any[], counts?: any) {
  return {
    sessions,
    counts: counts || { local: sessions.length, kernel: 0, total: sessions.length },
    storage: STORAGE,
  };
}

function renderPage() {
  return render(
    <AntApp>
      <HistoryConsole />
    </AntApp>,
  );
}

beforeEach(() => {
  [listMock, openMock, createMock, continueMock, appendMock, renameMock, deleteMock, clearMock, chatMock]
    .forEach((m) => m.mockReset());
  listMock.mockResolvedValue(paged(THREE));
  modesMock.mockReset();
  modesMock.mockResolvedValue({ modes: [], current: 'standard', storage: STORAGE });
  chatMock.mockResolvedValue({ content: '那就从第二段开始改', usage: null, sources: [] });
});

describe('a. 列表显示与字段齐全', () => {
  it('渲染 N 条会话，标题/时间/消息数/模型都在', async () => {
    renderPage();
    expect(await screen.findByText('第一章改写')).toBeInTheDocument();
    expect(screen.getAllByTestId('history-row')).toHaveLength(3);
    const first = screen.getAllByTestId('history-row')[0];
    expect(within(first).getByText('第一章改写')).toBeInTheDocument();
    expect(within(first).getByTestId('history-count')).toHaveTextContent('2 条消息');
    expect(within(first).getByTestId('history-model')).toHaveTextContent('v4-flash');
    expect(within(first).getByTestId('history-time')).not.toHaveTextContent('—');
    expect(listMock).toHaveBeenCalledTimes(1);
  });
});

describe('b. 搜索按标题/内容过滤', () => {
  it('搜索词交给后端，命中数与返回结果一致', async () => {
    renderPage();
    await screen.findByText('第一章改写');
    listMock.mockResolvedValue(paged([THREE[0]]));
    fireEvent.change(screen.getByPlaceholderText('搜索标题或对话内容'), { target: { value: '第一章' } });
    fireEvent.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(listMock).toHaveBeenCalledWith({ query: '第一章' }));
    await waitFor(() => expect(screen.getAllByTestId('history-row')).toHaveLength(1));
    expect(screen.getByText('第一章改写')).toBeInTheDocument();
    expect(screen.queryByText('结局讨论')).not.toBeInTheDocument();
  });

  it('清空搜索词后重新拉全量', async () => {
    renderPage();
    await screen.findByText('第一章改写');
    listMock.mockResolvedValue(paged([]));
    const box = screen.getByPlaceholderText('搜索标题或对话内容');
    fireEvent.change(box, { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: /search/i }));
    await waitFor(() => expect(listMock).toHaveBeenLastCalledWith({ query: 'x' }));
    // 清空输入 ⇒ 回到全量
    listMock.mockResolvedValue(paged(THREE));
    fireEvent.change(box, { target: { value: '' } });
    await waitFor(() => expect(listMock).toHaveBeenLastCalledWith({ query: '' }));
  });
});

describe('c. 继续对话：消息顺序回填 + 新消息写进新会话', () => {
  it('点开某条 ⇒ 消息按顺序回填；发消息 ⇒ 先新建会话再写入，旧会话不被续写', async () => {
    renderPage();
    await screen.findByText('第一章改写');
    openMock.mockResolvedValue({
      session: session({
        messages: [
          { seq: 1, role: 'user', content: '把开头写得更有画面感', createdAt: '2026-10-27T10:01:00+08:00' },
          { seq: 2, role: 'assistant', content: '先给三个方向', createdAt: '2026-10-27T10:02:00+08:00' },
        ],
      }),
      storage: STORAGE,
    });
    fireEvent.click(screen.getAllByRole('button', { name: '继续对话' })[0]);
    await waitFor(() => expect(screen.getAllByTestId('history-msg')).toHaveLength(2));
    const texts = screen.getAllByTestId('history-msg').map((n) => n.textContent || '');
    expect(texts[0]).toContain('把开头写得更有画面感');
    expect(texts[1]).toContain('先给三个方向');

    const forked = session({
      id: 'as_new',
      title: '第一章改写（续）',
      messages: [
        { seq: 1, role: 'user', content: '把开头写得更有画面感', createdAt: '' },
        { seq: 2, role: 'assistant', content: '先给三个方向', createdAt: '' },
      ],
    });
    continueMock.mockResolvedValue(forked);
    appendMock.mockImplementation(async (id: string, role: string, content: string) => ({
      ...session({ id }),
      messages: [
        { seq: 1, role: 'user', content: '把开头写得更有画面感', createdAt: '' },
        { seq: 2, role: 'assistant', content: '先给三个方向', createdAt: '' },
        { seq: 3, role, content, createdAt: '' },
      ],
    }));

    fireEvent.change(screen.getByTestId('history-draft'), { target: { value: '从第二段开始改' } });
    fireEvent.click(screen.getByTestId('history-send'));

    // 续聊请求里必须带着当前模式（切换模式后新开对话就按新模式走）
    await waitFor(() => expect(continueMock).toHaveBeenCalledWith('as_1', 'standard'));
    await waitFor(() => expect(appendMock).toHaveBeenCalledWith('as_new', 'user', '从第二段开始改'));
    // 关键断言：新消息写在**新会话**里，没有一条落在旧会话上
    expect(appendMock.mock.calls.map((c) => c[0])).not.toContain('as_1');
    expect(appendMock.mock.calls[0][0]).toBe('as_new');
  });
});

describe('d. 删除与清空只影响选中项', () => {
  it('删除一条 ⇒ 后端只收到这一条 id，列表少 1 条', async () => {
    renderPage();
    await screen.findByText('第一章改写');
    deleteMock.mockResolvedValue('as_2');
    listMock.mockResolvedValue(paged([THREE[0], THREE[2]]));
    const rows = screen.getAllByTestId('history-row');
    fireEvent.click(within(rows[1]).getByRole('button', { name: '删除' }));
    const confirm = await screen.findByText('删除这条对话？');
    const pop = confirm.closest('.ant-popover') as HTMLElement;
    fireEvent.click(pop.querySelector('.ant-popconfirm-buttons .ant-btn-primary') as HTMLElement);
    await waitFor(() => expect(deleteMock).toHaveBeenCalledWith('as_2'));
    expect(deleteMock).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getAllByTestId('history-row')).toHaveLength(2));
  });

  it('清空 ⇒ 只发一次清空请求，然后列表变空', async () => {
    renderPage();
    await screen.findByText('第一章改写');
    clearMock.mockResolvedValue({ removed: 3, canonicalRemoved: 0, kernelRemaining: 0 });
    listMock.mockResolvedValue(paged([]));
    fireEvent.click(screen.getByTestId('history-clear'));
    const confirm = await screen.findByText('清空全部对话？');
    const pop = confirm.closest('.ant-popover') as HTMLElement;
    fireEvent.click(pop.querySelector('.ant-popconfirm-buttons .ant-btn-primary') as HTMLElement);
    await waitFor(() => expect(clearMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByTestId('history-empty')).toBeInTheDocument());
  });
});

describe('e. 空态与失败态', () => {
  it('没有会话时显示「还没有对话」，不渲染任何假行', async () => {
    listMock.mockResolvedValue(paged([]));
    renderPage();
    await waitFor(() => expect(screen.getByTestId('history-empty')).toBeInTheDocument());
    expect(screen.getByText('还没有对话')).toBeInTheDocument();
    expect(screen.queryAllByTestId('history-row')).toHaveLength(0);
  });

  it('读不出来时给中性提示与重试，不编造数据', async () => {
    listMock.mockRejectedValue(new Error('boom'));
    renderPage();
    await waitFor(() => expect(screen.getByText('历史对话暂时读不出来，请稍后再试')).toBeInTheDocument());
    expect(screen.queryAllByTestId('history-row')).toHaveLength(0);
  });
});

describe('j. 数据落点：读写都走软件目录内的会话库', () => {
  it('页面通过会话库接口取数据，不碰浏览器本地存储', async () => {
    const localSet = vi.spyOn(window.localStorage.__proto__, 'setItem');
    renderPage();
    await screen.findByText('第一章改写');
    expect(listMock).toHaveBeenCalledTimes(1);
    expect(localSet).not.toHaveBeenCalled();
    localSet.mockRestore();
  });
});
