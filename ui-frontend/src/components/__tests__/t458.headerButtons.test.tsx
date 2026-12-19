// @vitest-environment jsdom
/**
 * T-458 ②：顶部那一排按钮——每一颗都必须点得出东西（对应验收 d / j / k）。
 *
 * 用户原话：「面板上面的功能按钮也不可用」。
 * 这里不靠"看起来接了 handler"：逐个真点，断言**可观察结果**（弹层/视图切换/剪贴板内容/
 * 请求体/下载回执），并且额外钉一条源码红线——不许出现空 handler。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

const h = vi.hoisted(() => ({
  sends: [] as string[][],
  archive: null as any,
  archiveIndex: [] as any[],
  downloads: [] as string[],
}));

vi.mock('@/api/client', async (importOriginal) => {
  const actual: any = await importOriginal();
  const inst: any = {
    get: vi.fn(async (url: string) => {
      if (String(url).includes('/chat/archive/list')) {
        return { data: h.archiveIndex ?? [] };
      }
      if (String(url).includes('/chat/archive/')) return { data: h.archive ?? {} };
      return { data: {} };
    }),
    post: vi.fn(async () => ({ data: {} })),
    put: vi.fn(async () => ({ data: {} })),
    delete: vi.fn(async () => ({ data: {} })),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { ...actual, default: inst, aiClient: inst, clientV1: inst };
});

vi.mock('@/api/ai', async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    aiChatStream: vi.fn((messages: Array<{ role: string; content: string }>, _o: unknown, cb: any) => {
      h.sends.push(messages.map((m) => String(m?.content ?? '')));
      cb.onChunk?.('收到。');
      cb.onDone?.(null, { toolDecision: { mode: 'PROJECT_SEARCH' } });
      return new AbortController();
    }),
  };
});

import GlobalAIAssistant from '../GlobalAIAssistant';
import { SESSIONS_KEY, CURRENT_SESSION_KEY } from '../GlobalAIAssistant.types';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { useSettingsStore } from '@/stores/useSettingsStore';

const MODEL = {
  id: 'm-t458', name: '测试模型', provider: 'nvidia', model: 'test-model',
  maxTokens: 4096, temperature: 0.7, capabilities: ['chat'], apiKey: 'sk-test',
};
import {
  COPY_MSG_DONE,
  COPY_MSG_FAILED,
  SESSION_STATS_TITLE,
  SESSION_STATS_EMPTY,
} from '@/design-system/copy/plainCopy';

const SRC = resolve(__dirname, '../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf8');
const BT = String.fromCharCode(96);
const FENCE = BT + BT + BT;
const AT = '2026-11-02T09:15:00.000Z';

const RICH = [
  '第一段：含 ' + BT + 'inline_code()' + BT + ' 的说明。',
  '',
  FENCE + 'python',
  'def main():',
  '    return 0',
  FENCE,
  '',
  '- 列表项 A',
  '- 列表项 B',
  '',
  '第三段：末尾。',
].join('\n');

const seed = (usage?: Record<string, number>) => {
  localStorage.setItem(SESSIONS_KEY, JSON.stringify([{
    id: 's1', title: 'T458', messages: [
      { id: 'u1', role: 'user', content: '帮我写一个 MCP 脚本', timestamp: AT, status: 'done' },
      { id: 'a1', role: 'assistant', content: RICH, timestamp: AT, status: 'done', ...(usage ? { usage } : {}) },
    ], createdAt: AT, updatedAt: AT,
  }]));
  localStorage.setItem(CURRENT_SESSION_KEY, 's1');
};

const mount = () => {
  useGlobalAIAssistantStore.getState().setOpen(true);
  render(<App><MemoryRouter><GlobalAIAssistant /></MemoryRouter></App>);
};


const openMoreMenu = async () => {
  fireEvent.click(document.querySelector('[data-testid="global-header-more"]') as HTMLElement);
  await waitFor(() => expect(document.querySelector('[data-testid="memory-capsule-trigger"]')).toBeTruthy());
};

const header = () => document.querySelector('[data-testid="assistant-shell-header"]') as HTMLElement;
const tool = (id: string) => header()?.querySelector('button[data-tool="' + id + '"]') as HTMLButtonElement | null;
const toastText = () => [...document.querySelectorAll('.ant-message-notice')].map((n) => n.textContent || '').join(' | ');

let writeText: any;
let execCommandStub: any;
let originalClipboard: any;
let originalExec: any;

beforeEach(() => {
  cleanup();
  localStorage.clear();
  h.sends.length = 0;
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: MODEL.id,
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
  h.archive = null;
  h.archiveIndex = [];
  h.downloads.length = 0;
  originalClipboard = (navigator as any).clipboard;
  originalExec = (document as any).execCommand;
  writeText = vi.fn(async () => undefined);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  execCommandStub = vi.fn(() => true);
  (document as any).execCommand = execCommandStub;
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:t458') });
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() });
  HTMLAnchorElement.prototype.click = function clickStub(this: HTMLAnchorElement) {
    h.downloads.push(this.download || '(no-name)');
  };
});

afterEach(() => {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: originalClipboard });
  (document as any).execCommand = originalExec;
  cleanup();
});

/* ------------------------------------------------------------------ a */
describe('a 消息级复制：完整原文进剪贴板（含代码块围栏）', () => {
  it('点「复制」→ 剪贴板收到的就是 msg.content 原串，逐字相等', async () => {
    seed();
    mount();
    const copyBtn = [...document.querySelectorAll('.ai-message-actions button[title="复制"]')].pop() as HTMLButtonElement;
    expect(copyBtn).toBeTruthy();
    fireEvent.click(copyBtn);
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    const sent = writeText.mock.calls[0][0] as string;
    expect(sent).toBe(RICH);
    expect(sent).toContain(FENCE + 'python');
    expect(sent.length).toBe(RICH.length);
    await waitFor(() => expect(toastText()).toContain(COPY_MSG_DONE));
  });

  it('clipboard API 抛错 ⇒ 回退拿到完整原文，回执仍然是「已复制」', async () => {
    seed();
    mount();
    writeText.mockRejectedValue(new Error('denied'));
    let seen = '';
    (document as any).execCommand = vi.fn(() => {
      // 回退用的是一个离屏、readonly 的 textarea：取最后一个（输入框那个不作数）
      const areas = [...document.querySelectorAll('textarea')];
      const ta = areas[areas.length - 1] as HTMLTextAreaElement | undefined;
      seen = ta?.value ?? '';
      return true;
    });
    const copyBtn = [...document.querySelectorAll('.ai-message-actions button[title="复制"]')].pop() as HTMLButtonElement;
    fireEvent.click(copyBtn);
    await waitFor(() => expect(seen).toBe(RICH));
    await waitFor(() => expect(toastText()).toContain(COPY_MSG_DONE));
  });

  it('两条路都失败 ⇒ 说「复制失败，请手动选择文本」，不再报假成功', async () => {
    seed();
    mount();
    writeText.mockRejectedValue(new Error('denied'));
    (document as any).execCommand = vi.fn(() => false);
    const copyBtn = [...document.querySelectorAll('.ai-message-actions button[title="复制"]')].pop() as HTMLButtonElement;
    fireEvent.click(copyBtn);
    await waitFor(() => expect(toastText()).toContain(COPY_MSG_FAILED));
  });
});

/* ------------------------------------------------------------------ b */
describe('b 顶部「复制全部」：整段会话逐条拼接', () => {
  it('点剪贴板按钮 → 剪贴板里两条消息都在，正文原样', async () => {
    seed();
    mount();
    const btn = tool('copyAll');
    expect(btn).toBeTruthy();
    fireEvent.click(btn!);
    await waitFor(() => expect(writeText).toHaveBeenCalled());
    const sent = writeText.mock.calls[0][0] as string;
    expect(sent).toContain('【我】');
    expect(sent).toContain('【AI】');
    expect(sent).toContain('帮我写一个 MCP 脚本');
    expect(sent).toContain(RICH);
  });
});

/* ------------------------------------------------------------------ c */
describe('c 顶部「统计」：弹层出数字；没数据就只说一句', () => {
  it('没有用量数据 ⇒ 弹层只说「还没有采到用量」，不显示 tokens 行', async () => {
    seed();
    mount();
    fireEvent.click(tool('stats')!);
    await waitFor(() => expect(document.querySelector('[data-testid="session-usage-stats-card"]')).toBeTruthy());
    const card = document.querySelector('[data-testid="session-usage-stats-card"]') as HTMLElement;
    expect(card.textContent).toContain(SESSION_STATS_TITLE);
    expect(card.textContent).toContain(SESSION_STATS_EMPTY);
    expect(card.textContent).not.toContain('合计 tokens');
    expect(card.textContent).toContain('轮次');
  });

  it('有真实 usage ⇒ 显示输入/输出/合计 tokens', async () => {
    seed({ promptTokens: 120, completionTokens: 30, cachedTokens: 0, totalTokens: 150, ttftMs: 900 });
    mount();
    fireEvent.click(tool('stats')!);
    await waitFor(() => expect(document.querySelector('[data-testid="session-usage-stats-card"]')).toBeTruthy());
    const card = document.querySelector('[data-testid="session-usage-stats-card"]') as HTMLElement;
    expect(card.textContent).toContain('合计 tokens');
    expect(card.textContent).toContain('150');
    expect(card.textContent).toContain('900 ms');
    expect(card.textContent).not.toContain(SESSION_STATS_EMPTY);
  });
});

/* ------------------------------------------------------------------ d */
describe('d 顶部「导出」：真的下载 + 有回执', () => {
  it('点导出 ⇒ 触发一次下载并提示已导出（以前成功是零反馈）', async () => {
    seed();
    mount();
    await openMoreMenu();
    fireEvent.click(document.querySelector('[data-testid="conversation-export-trigger"]') as HTMLElement);
    await waitFor(() => expect(h.downloads.length).toBe(1));
    await waitFor(() => expect(toastText()).toContain('已导出'));
  });
});

/* ------------------------------------------------------------------ e */
describe('e 顶部「刷新」：重新读取会话，不清空对话', () => {
  it('点刷新 ⇒ 用存档里的最新消息替换状态（新消息出现在 DOM）并给回执', async () => {
    seed();
    mount();
    h.archiveIndex = [{ session_id: 's1', title: 'T458', model: 'x', message_count: 3, updated_at: AT }];
    h.archive = {
      session_id: 's1', title: 'T458', model: 'x', message_count: 3,
      updated_at: AT, created_at: AT,
      messages: [
        { id: 'u1', role: 'user', content: '帮我写一个 MCP 脚本', timestamp: AT, status: 'done' },
        { id: 'a1', role: 'assistant', content: RICH, timestamp: AT, status: 'done' },
        { id: 'a2', role: 'assistant', content: '这是磁盘上更新的一条', timestamp: AT, status: 'done' },
      ],
    };
    fireEvent.click(tool('refresh')!);
    await waitFor(() => expect((document.body.textContent || '')).toContain('这是磁盘上更新的一条'));
    await waitFor(() => expect(toastText()).toContain('已重新读取'));
  });
});

/* ------------------------------------------------------------------ f */
describe('f 顶部「搜索」：搜索栏真的打开（能输入）', () => {
  it('点搜索 ⇒ 出现会话内搜索输入框', async () => {
    seed();
    mount();
    await openMoreMenu();
    fireEvent.click(document.querySelector('[data-testid="message-search-trigger"]') as HTMLElement);
    await waitFor(() => {
      const inputs = [...document.querySelectorAll('input')].map((i) => i.getAttribute('placeholder') || '');
      expect(inputs.some((p) => p.includes('搜索'))).toBe(true);
    });
  });
});

/* ------------------------------------------------------------------ g */
describe('g 记忆胶囊 / 计划模式 / 成果画布：点开都有东西', () => {
  it('记忆胶囊 ⇒ 弹层出现', async () => {
    seed();
    mount();
    await openMoreMenu();
    fireEvent.click(document.querySelector('[data-testid="memory-capsule-trigger"]') as HTMLElement);
    await waitFor(() => expect(document.querySelector('[data-testid="memory-capsule-panel"]')).toBeTruthy());
  });

  it('计划模式 ⇒ 切到计划视图（对话列表让位），再点能切回', async () => {
    seed();
    mount();
    expect(document.querySelectorAll('.ai-message-actions').length).toBeGreaterThan(0);
    fireEvent.click(tool('plan')!);
    await waitFor(() => expect(document.querySelectorAll('.ai-message-actions').length).toBe(0));
    expect(document.body.textContent || '').toContain('暂无执行计划');
    fireEvent.click(tool('plan')!);
    await waitFor(() => expect(document.querySelectorAll('.ai-message-actions').length).toBeGreaterThan(0));
  });

  it('成果画布 ⇒ 抽屉打开（内容来自真实产物；没有产物时给空态，不造假）', async () => {
    seed();
    mount();
    fireEvent.click(tool('artifacts')!);
    await waitFor(() => expect(document.querySelector('.ant-drawer-open')).toBeTruthy());
  });
});

/* ------------------------------------------------------------------ h */
describe('h 新对话 / 关闭：真的新建、真的收起', () => {
  it('新对话 ⇒ 二次确认弹窗', async () => {
    seed();
    mount();
    fireEvent.click(tool('newChat')!);
    await waitFor(() => expect(document.querySelector('.ant-modal-wrap')).toBeTruthy());
  });

  it('关闭 ⇒ 面板收起', async () => {
    seed();
    mount();
    fireEvent.click(document.querySelector('[data-testid="assistant-shell-close"]') as HTMLElement);
    await waitFor(() => expect(useGlobalAIAssistantStore.getState().isOpen).toBe(false));
  });
});

/* ------------------------------------------------------------------ i */
describe('i 计划模式不是纯 UI 开关：意图要进请求体', () => {
  it('开着计划模式发一句话 ⇒ 请求体里带「先出计划再动手」；关着就不带', async () => {
    seed();
    mount();

    const send = async (text: string) => {
      const input = document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement;
      fireEvent.change(input, { target: { value: text } });
      fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' });
    };

    fireEvent.click(tool('plan')!);   // 打开计划模式
    await waitFor(() => expect(tool('plan')!.getAttribute('aria-pressed')).toBe('true'));
    await send('帮我整理这一章');
    await waitFor(() => expect(h.sends.length).toBe(1));
    const withPlan = h.sends[0].join('\n');
    expect(withPlan).toContain('先出计划再动手');

    fireEvent.click(tool('plan')!);   // 关掉
    await waitFor(() => expect(tool('plan')!.getAttribute('aria-pressed')).toBe('false'));
    await send('再帮我列个人物');
    await waitFor(() => expect(h.sends.length).toBe(2));
    expect(h.sends[1].join('\n')).not.toContain('先出计划再动手');
  });
});

/* ------------------------------------------------------------------ j */
describe('j 源码红线：头部按钮没有空 handler', () => {
  it('三个文件里不存在 onClick={() => {}} / onClick={() => undefined} 这类假接线', () => {
    for (const rel of [
      'components/ai/AssistantHeaderTools.tsx',
      'components/GlobalAIAssistant.tsx',
    ]) {
      const src = read(rel);
      expect(src, rel + ' 出现空 handler').not.toMatch(/onClick=\{\(\)\s*=>\s*\{\s*\}\}/);
      expect(src, rel + ' 出现空 handler').not.toMatch(/onClick=\{\(\)\s*=>\s*undefined\}/);
      expect(src, rel + ' 出现空 handler').not.toMatch(/onClick=\{noop\}/);
    }
  });

  it('目录里每一颗工具都在面板侧有 handler（不漏接）', () => {
    const src = read('components/GlobalAIAssistant.tsx');
    for (const id of ['plan', 'artifacts', 'copyAll', 'stats', 'refresh', 'newChat']) {
      expect(src).toContain(id + ':');
    }
  });
});
