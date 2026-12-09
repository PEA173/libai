// @vitest-environment jsdom
/**
 * T-383 —— 长内容必须能发出去：粘贴不再被自动转成附件。
 *
 * 用户原话：「解决一下长内容无法发送」。
 * 截图现场：输入框**是空的**，上方挂着一条附件「请按下面 1-8 项依次… 0.6KB」——
 * 用户想发的那段提示词被 500 字阈值拦下、改写成附件，于是根本发不出去。
 *
 * 断言（每条都真跑，不靠源码"看着像"）：
 *   a. 粘贴 800 字 ⇒ 粘贴事件**不被拦**（defaultPrevented=false），文本进输入框，**没有**附件条；
 *   b. 粘贴 5000 字 ⇒ 同上；高度上限归输入卡的 autoSize(maxRows)，面板不再有「144px 死线」；
 *   c. 发 3000 字 ⇒ 请求体里那一轮 user content **完整**包含这 3000 字（前端没截断）；
 *   d. 手动加附件 + 输入文本 ⇒ 两者都在，发送时都进同一份请求体；
 *   e. 源码断言：PASTE_THRESHOLD / 粘贴转附件逻辑 0 命中；
 *   f. 超长（> 50000 字）只在发送时给一句中性提示，**不拦**（onSend 照样被调用）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor, createEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App, message } from 'antd';
import { MemoryRouter } from 'react-router-dom';

/** 发出的对话请求（每个元素是一次 aiChatStream 的 messages 内容数组） */
const h = vi.hoisted(() => ({ sends: [] as string[][], rawMessages: [] as any[][] }));

vi.mock('@/api/client', async (importOriginal) => {
  const actual: any = await importOriginal();
  const reply = { data: {} };
  const inst: any = {
    get: vi.fn(async () => reply),
    post: vi.fn(async () => reply),
    put: vi.fn(async () => reply),
    delete: vi.fn(async () => reply),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  };
  return { ...actual, default: inst, aiClient: inst, clientV1: inst };
});

// 只替换真正打网络的那一个流式入口：记录本次发出的 messages，然后立刻收尾
vi.mock('@/api/ai', async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    aiChatStream: vi.fn((messages: Array<{ role: string; content: string | unknown[] }>, _options: unknown, cb: any) => {
      h.rawMessages.push(messages as any[]);
      h.sends.push(messages.map((m) => typeof m?.content === 'string' ? m.content : JSON.stringify(m?.content ?? '')));
      cb.onChunk?.('收到。');
      cb.onDone?.(null, { toolDecision: { mode: 'PROJECT_SEARCH' } });
      return new AbortController();
    }),
  };
});

import GlobalAIAssistant from '@/components/GlobalAIAssistant';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  ComposerBar,
  LONG_INPUT_HINT_THRESHOLD,
} from '@/components/ai/ComposerBar';
import { COMPOSER_HINT_LONG_TEXT } from '@/design-system/copy/plainCopy';

if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const SRC = resolve(__dirname, '../../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
/** 去掉注释再断言：注释里写「以前会转附件」不算违规 */
const stripComments = (code: string) =>
  code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const GLOBAL_SRC = readSrc('components/GlobalAIAssistant.tsx');
const COMPOSER_SRC = readSrc('components/ai/ComposerBar.tsx');
const AI_API_SRC = readSrc('api/ai.ts');

const MODEL = {
  id: 'm-t383',
  name: '测试模型',
  provider: 'nvidia',
  model: 'test-model',
  maxTokens: 4096,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
};

/** 800 字 / 5000 字 / 3000 字 三份原文：都带唯一尾巴，截断一定看得出来 */
/* 尾巴标记不用 '#'：'#' 在面板里会唤起上下文选择器，按 Enter 就成了"选上下文"而不是"发送" */
const text800 = () => '一'.repeat(793) + 'TAIL800';
const text5000 = () => '二'.repeat(4992) + 'TAIL5000';
/** 正好 3000 字（2993 + 7 字符尾巴） */
const text3000 = () => '三'.repeat(2993) + 'T383END';

const inputEl = () => document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement | null;
/** 附件条（截图里那一条）：没有附件时整块不渲染 */
const attachGrid = () => document.querySelector('.ai-attachments-grid');

/**
 * 模拟一次真实粘贴：派发 paste 事件，若浏览器默认行为没被拦（返回值 true），
 * 就替浏览器把文本落进输入框 —— jsdom 不做原生插入，这一步等价于浏览器的默认动作。
 */
const pasteInto = (el: HTMLTextAreaElement, text: string) => {
  const ev = createEvent.paste(el);
  Object.defineProperty(ev, 'clipboardData', { value: { getData: () => text } });
  const notPrevented = fireEvent(el, ev);
  if (notPrevented) fireEvent.change(el, { target: { value: text } });
  return notPrevented;
};

const mountPanel = () => {
  useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
  useGlobalAIAssistantStore.getState().setOpen(true);
  return render(
    <App>
      <MemoryRouter>
        <GlobalAIAssistant />
      </MemoryRouter>
    </App>,
  );
};

beforeEach(() => {
  cleanup();
  localStorage.clear();
  document.body.innerHTML = '';
  h.sends = [];
  h.rawMessages = [];
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: MODEL.id,
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
});

afterEach(async () => {
  cleanup();
  localStorage.clear();
  document.body.innerHTML = '';
  await new Promise((r) => setTimeout(r, 0));
});

/* ==================== a. 粘贴 800 字：文本进框、没有附件 ==================== */

describe('a 粘贴 800 字：事件不被拦，文本进输入框，没有附件条', () => {
  it('paste 事件 defaultPrevented=false；输入框 800 字；附件区不存在', async () => {
    mountPanel();
    const input = inputEl()!;
    expect(input).not.toBeNull();

    const notPrevented = pasteInto(input, text800());
    expect(notPrevented).toBe(true); // 被 preventDefault ⇒ false（旧行为就是在这里把粘贴吞掉的）

    expect(inputEl()!.value.length).toBe(800);
    expect(inputEl()!.value.endsWith('TAIL800')).toBe(true);
    expect(attachGrid()).toBeNull(); // 截图里那条附件，不该再出现
  });
});

/* ==================== b. 粘贴 5000 字：同上 + 高度上限 ==================== */

describe('b 粘贴 5000 字：仍然是文本，高度上限交给输入卡', () => {
  it('输入框 5000 字、无附件；高度不再由面板写死 144px，autoSize(maxRows) 负责滚动', async () => {
    mountPanel();
    const input = inputEl()!;
    expect(pasteInto(input, text5000())).toBe(true);

    expect(inputEl()!.value.length).toBe(5000);
    expect(attachGrid()).toBeNull();

    // 面板侧：旧的「Math.min(scrollHeight, 144)」死线已经删掉（它会和 autoSize 抢 height）
    const g = stripComments(GLOBAL_SRC);
    expect(g).not.toContain('const PASTE_THRESHOLD');
    expect(g).not.toMatch(/Math\.min\(textarea\.scrollHeight/);
    // 输入卡侧：多行滚动由 autoSize 的 minRows/maxRows 管。
    // T-402：行数上限收成共享件里的一份（AI_COMPOSER_MAX_ROWS = 6），三处不再各传一份 ——
    // 原先「全局面板写死 maxRows={6}、另两处取默认 4」正是 T-402 要消掉的分叉。
    expect(stripComments(COMPOSER_SRC)).toContain('autoSize={{ minRows, maxRows }}');
    expect(stripComments(COMPOSER_SRC)).toMatch(/AI_COMPOSER_MAX_ROWS = \d+/);
    expect(stripComments(COMPOSER_SRC)).toContain('maxRows = AI_COMPOSER_MAX_ROWS');
    expect(g).not.toMatch(/maxRows=\{/);
  });
});

/* ==================== c. 发 3000 字：请求体没被截断 ==================== */

describe('c 发送 3000 字：请求体里那一轮 content 完整', () => {
  it('面板发出去的最后一条 user content 包含全部 3000 字（尾巴标记还在）', async () => {
    mountPanel();
    const text = text3000();
    expect(text.length).toBe(3000);

    fireEvent.change(inputEl()!, { target: { value: text } });
    // 等受控输入真的落到 DOM，再按 Enter（否则面板拿到的还是空串）
    await waitFor(() => expect(inputEl()!.value.length).toBe(3000));
    fireEvent.keyDown(inputEl()!, { key: 'Enter' });

    await waitFor(() => expect(h.sends.length).toBeGreaterThan(0));
    const messages = h.sends[h.sends.length - 1];
    const lastUser = messages[messages.length - 1];
    expect(lastUser).toContain(text);
    expect(lastUser.endsWith('T383END')).toBe(true);
    expect(lastUser.length).toBeGreaterThanOrEqual(3000);
  });

  it('线缆层没有截断点：ai.ts 把 messages 原样放进 payload，body 就是它的 JSON', () => {
    expect(AI_API_SRC).toMatch(/const payload: Record<string, any> = \{\s*messages,/);
    expect(AI_API_SRC).toContain('body: JSON.stringify(payload),');
    expect(AI_API_SRC).not.toMatch(/messages\s*=\s*messages\.slice/);
  });

  it('线缆体（api/ai.ts 真跑 + fetch 桩）：JSON body 里那条 content 长度 == 3000', async () => {
    const body = { messages: [{ role: 'user', content: text3000() }] };
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      statusText: 'OK',
      body: { getReader: () => ({ read: async () => ({ done: true, value: undefined }) }) },
    }));
    vi.stubGlobal('fetch', fetchMock);

    const real: any = await vi.importActual('@/api/ai');
    real.aiChatStream(body.messages, {}, {
      onChunk: () => {},
      onDone: () => {},
      onError: () => {},
    });

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const init = (fetchMock.mock.calls[0] as any[])[1];
    const wire = JSON.parse(init.body);
    // 线上发出去的就是这一条 user content（思考档位提示可能另有一条 system，故按 role 取）
    const sent = wire.messages.filter((m: any) => m.role === 'user').pop();
    expect(sent.content.length).toBe(3000);
    expect(sent.content.endsWith('T383END')).toBe(true);
    vi.unstubAllGlobals();
  });
});

/* ==================== d. 手动附件 + 文本：两者都在 ==================== */

describe('d 手动加附件 + 输入文本：两者共存，发送时都带上', () => {
  it('选文件后附件条出现；再输入正文，按下 Enter 后请求体里两者都在', async () => {
    mountPanel();

    // 手动加附件：走隐藏的 file input（回形针按钮点开的就是它）
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    expect(fileInput).not.toBeNull();
    const file = new File(['附件正文：这是一份资料。'], 'note.txt', { type: 'text/plain' });
    fireEvent.change(fileInput, { target: { files: [file] } });

    await waitFor(() => expect(attachGrid()).not.toBeNull());
    expect(attachGrid()!.textContent).toContain('note.txt');

    // 有附件时文本照样能写、能发
    fireEvent.change(inputEl()!, { target: { value: '按附件里的资料整理提纲' } });
    expect(inputEl()!.value).toBe('按附件里的资料整理提纲');

    fireEvent.keyDown(inputEl()!, { key: 'Enter' });
    await waitFor(() => expect(h.sends.length).toBeGreaterThan(0));

    const lastUser = h.sends[h.sends.length - 1].slice(-1)[0];
    expect(lastUser).toContain('附件正文：这是一份资料。');
    expect(lastUser).toContain('按附件里的资料整理提纲');
  });
});

/* ==================== d2. 图片：data URL 只随本轮请求发送，不写入会话历史 ==================== */

describe('d2 聊天图片：走多模态请求体，历史只保留文件名占位', () => {
  it('选择图片后请求含 image_url；用户气泡/本地历史不含 base64', async () => {
    mountPanel();

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const pngBytes = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]);
    const image = new File([pngBytes], 'shot.png', { type: 'image/png' });
    fireEvent.change(fileInput, { target: { files: [image] } });

    await waitFor(() => expect(attachGrid()).not.toBeNull());
    expect(attachGrid()!.textContent).toContain('shot.png');

    fireEvent.change(inputEl()!, { target: { value: '请说明图里的内容' } });
    await waitFor(() => expect(inputEl()!.value).toBe('请说明图里的内容'));
    fireEvent.keyDown(inputEl()!, { key: 'Enter' });

    await waitFor(() => expect(h.rawMessages.length).toBeGreaterThan(0));
    const sent = h.rawMessages[h.rawMessages.length - 1];
    const lastUser = [...sent].reverse().find((m) => m.role === 'user');
    expect(Array.isArray(lastUser.content)).toBe(true);
    const textBlock = lastUser.content.find((b: any) => b.type === 'text');
    const imageBlock = lastUser.content.find((b: any) => b.type === 'image_url');
    expect(textBlock.text).toContain('请说明图里的内容');
    expect(imageBlock.image_url.url).toMatch(/^data:image\/png;base64,/);

    await waitFor(() => {
      const persisted = Object.keys(localStorage)
        .map((key) => localStorage.getItem(key) || '')
        .join('\n');
      expect(persisted).toContain('[图片：shot.png]');
      expect(persisted).not.toContain('data:image/png;base64,');
    });
  });
});

/* ==================== e. 源码断言：粘贴转附件死透了 ==================== */

describe('e 源码：PASTE_THRESHOLD 与「粘贴转附件」零命中', () => {
  it('GlobalAIAssistant：没有阈值、没有粘贴拦截、没有粘贴转附件', () => {
    const g = stripComments(GLOBAL_SRC);
    expect(g).not.toContain('PASTE_THRESHOLD');
    expect(g).not.toContain('onPaste');
    expect(g).not.toContain('pastedText.length >');
    expect(g).not.toMatch(/content:\s*pastedText/); // 粘贴内容不再被面板读走写成附件
  });

  it('ComposerBar：输入卡里没有粘贴拦截口（三处都走浏览器原生粘贴）', () => {
    const c = stripComments(COMPOSER_SRC);
    expect(c).not.toContain('onPaste');
    expect(c).not.toContain('PASTE_THRESHOLD');
  });

  it('全仓 src 里 PASTE_THRESHOLD 0 命中', () => {
    const files = [
      'components/GlobalAIAssistant.tsx',
      'components/ai/ComposerBar.tsx',
      'components/ai/AiPanelAnatomy.tsx',
      'components/incubation/AICopilotPanel.tsx',
      'views/editor/AIChatPanel.tsx',
    ];
    for (const rel of files) {
      expect(readSrc(rel)).not.toContain('PASTE_THRESHOLD');
    }
  });
});

/* ==================== f. 超长只在发送时提示，不拦 ==================== */

describe('f 超长内容：只在发送时给中性提示，不拦、不截断', () => {
  it('50001 字按 Enter：onSend 拿到完整文本，另有一条中性提示', () => {
    const info = vi.spyOn(message, 'info');
    const onSend = vi.fn();
    const huge = 'x'.repeat(LONG_INPUT_HINT_THRESHOLD + 1);
    const { getByTestId } = render(
      <App>
        <ComposerBar
          value={huge}
          onChange={() => {}}
          onSend={onSend}
          onEnqueue={() => {}}
          placeholder="问点什么"
          isDark={false}
        />
      </App>,
    );

    fireEvent.keyDown(getByTestId('ai-composer-input'), { key: 'Enter' });

    expect(onSend).toHaveBeenCalledTimes(1);
    expect(onSend.mock.calls[0][0].length).toBe(LONG_INPUT_HINT_THRESHOLD + 1); // 一个字都没丢
    expect(info).toHaveBeenCalledWith(COMPOSER_HINT_LONG_TEXT);
    info.mockRestore();
  });

  it('没到提示线（50000 字整）不打扰用户', () => {
    const info = vi.spyOn(message, 'info');
    const onSend = vi.fn();
    const ok = 'y'.repeat(LONG_INPUT_HINT_THRESHOLD);
    const { getByTestId } = render(
      <App>
        <ComposerBar
          value={ok}
          onChange={() => {}}
          onSend={onSend}
          onEnqueue={() => {}}
          placeholder="问点什么"
          isDark={false}
        />
      </App>,
    );
    fireEvent.keyDown(getByTestId('ai-composer-input'), { key: 'Enter' });
    expect(onSend.mock.calls[0][0].length).toBe(LONG_INPUT_HINT_THRESHOLD);
    expect(info).not.toHaveBeenCalled();
    info.mockRestore();
  });
});
