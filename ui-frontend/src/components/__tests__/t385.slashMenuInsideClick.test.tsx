// @vitest-environment jsdom
/**
 * T-385 · 在输入框里按下鼠标，不许把 / # @ 快捷菜单关掉
 *
 * 背景（T-375）：全局面板那张手写输入卡换成了共享件 ComposerBar，面板里
 * `.ai-input` 这个节点随之消失；而「点外面关掉菜单」的判定仍在按 `.ai-input`
 * 找输入框 —— 于是输入框里的每一次 mousedown 都被当成「点了外面」，菜单当场关掉，
 * 想先点回输入框再挑菜单永远挑不到。本文件把这条链钉住，两个方向都验：
 *   1. 在输入框里按下鼠标 ⇒ 菜单仍然开着；（修的就是这个）
 *   2. 在别处按下鼠标  ⇒ 菜单照旧关掉（别把「点外面关掉」一起修坏）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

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

import GlobalAIAssistant from '../GlobalAIAssistant';
import { SESSIONS_KEY, CURRENT_SESSION_KEY } from '../GlobalAIAssistant.types';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { useSettingsStore } from '@/stores/useSettingsStore';

const AT = '2026-11-07T09:00:00.000Z';

const MODEL = {
  id: 'm-t385',
  name: '测试模型',
  provider: 'nvidia',
  model: 'test-model',
  maxTokens: 4096,
  temperature: 0.7,
  capabilities: ['chat'],
  apiKey: 'sk-test',
};

const seedSession = () => {
  localStorage.setItem(SESSIONS_KEY, JSON.stringify([{
    id: 's1',
    title: '起个名字',
    messages: [
      { id: 'u1', role: 'user', content: '起个名字', timestamp: AT, status: 'done' },
      { id: 'a1', role: 'assistant', content: '叫《雨停之前》。', timestamp: AT, status: 'done' },
    ],
    createdAt: AT,
    updatedAt: AT,
  }]));
  localStorage.setItem(CURRENT_SESSION_KEY, 's1');
};

const mountPanel = () => {
  useGlobalAIAssistantStore.getState().setOpen(true);
  return render(<App><MemoryRouter><GlobalAIAssistant /></MemoryRouter></App>);
};

/** 共享输入卡里那个真正的 textarea（T-375 之后面板自己的 .ai-input 已经没有了） */
const composerInput = () =>
  document.querySelector('[data-testid="global-input"]') as HTMLTextAreaElement | null;
/** / 菜单（portal 到 body） */
const slashMenu = () => document.querySelector('.ai-slash-menu-portal');

beforeEach(() => {
  cleanup();
  localStorage.clear();
  useSettingsStore.setState({
    models: [MODEL] as never,
    currentModelId: MODEL.id,
    modelConnectionStatus: {},
    modelConnectionErrors: {},
    modelLatency: {},
    manuallyDisconnected: {},
  });
});

afterEach(() => cleanup());

describe('T-385 点进输入框不关菜单', () => {
  it('输入「/」弹出菜单；在输入框里按一下鼠标，菜单还在', async () => {
    seedSession();
    mountPanel();
    const input = composerInput();
    expect(input, '共享输入卡的 textarea 不在（selector 过期？）').toBeTruthy();

    fireEvent.change(input!, { target: { value: '/' } });
    await waitFor(() => expect(slashMenu()).toBeTruthy());

    // 用户点回输入框（例如想把光标放到某处再挑一条指令）
    fireEvent.mouseDown(input!);
    expect(slashMenu(), '在输入框里按鼠标就把菜单关掉了').toBeTruthy();
  });

  it('在面板外面按一下鼠标，菜单照旧关掉（「点外面关掉」没被修坏）', async () => {
    seedSession();
    mountPanel();
    const input = composerInput()!;
    fireEvent.change(input, { target: { value: '/' } });
    await waitFor(() => expect(slashMenu()).toBeTruthy());

    fireEvent.mouseDown(document.body);
    await waitFor(() => expect(slashMenu()).toBeNull());
  });
});
