// @vitest-environment jsdom
/**
 * T-349 —— 删掉手动「生成 AI 摘要」按钮，改为自动生成「对话摘要标题」显示在列表里
 *
 * 用户原话：「把这个 ai 摘要按钮删掉，但是这个功能改为自动为当前对话生成对话摘要标题，
 *            这样在对话列表中可以直接看到」
 *
 * 本文件钉的是「判定与写入」这一半（纯函数 + 调度 hook）：
 *  b. 第一轮回答成功结束后自动生成一次（桩 LLM 返回固定标题 ⇒ 会话字段被写入）；
 *  c. 之后每新增 4 条消息再刷新一次（连加 4 条 ⇒ 生成被调用第 2 次）；
 *  d. 手动重命名过的会话不再被自动覆盖（再发消息 ⇒ 标题不变）；
 *  e. 「重新生成标题」能覆盖手动标题（force），并回到自动模式；
 *  f. 生成失败/超时 ⇒ 什么都不写（列表回落首条消息截断），且不抛错、不弹窗；
 *  另加：摘要字段跟会话一起落 localStorage（saveSessions/loadSessions 往返）；
 *        ≤20 字是在代码里截断的，不指望模型守规矩。
 *
 * 渲染那一半（列表主行/副行、超长省略、title 属性、菜单）在 t349.chatListTitle.test.tsx；
 * 「工具条上没有按钮」的 DOM 断言在 t349.noManualSummaryButton.test.tsx。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import {
  useAutoSummaryTitle,
} from '../useAutoSummaryTitle';
import {
  SUMMARY_REFRESH_EVERY,
  SUMMARY_TITLE_MAX_CHARS,
  countableMessages,
  normalizeSummaryTitle,
  sessionDisplayTitle,
  shouldGenerateSummaryTitle,
  withManualTitle,
  withSummaryTitle,
} from '../sessionTitle';
import { saveSessions, loadSessions, SESSIONS_KEY } from '../../GlobalAIAssistant.types';
import type { ChatSession, Message } from '../../GlobalAIAssistant.types';

const AT = '2026-11-01T05:42:00.000Z';

const user = (content: string): Message => ({ id: 'u-' + content.slice(0, 6), role: 'user', content, timestamp: AT, status: 'done' });
const ai = (content: string): Message => ({ id: 'a-' + content.slice(0, 6), role: 'assistant', content, timestamp: AT, status: 'done' });

const FIXED_TITLE = '查 Qwen2.5-VL-3B 模型资料';

beforeEach(() => {
  cleanup();
  localStorage.clear();
});

describe('b 第一轮回答成功后自动生成一次', () => {
  it('桩 LLM 返回固定标题 ⇒ 会话字段被写入（summaryTitle/时间/素材条数）', async () => {
    const generate = vi.fn(async (_messages: Array<{ role: string; content: string }>) => (
      { success: true, title: FIXED_TITLE }
    ));
    const onGenerated = vi.fn();
    const messages = [user('帮我找一下 Qwen2.5-VL-3B 这个模型的资料'), ai('好的，这就去查。')];

    renderHook(() => useAutoSummaryTitle({
      sessionId: 's1',
      messages,
      session: { summaryTitle: '', summaryMessageCount: 0, titleManual: false },
      streaming: false,
      generate,
      onGenerated,
    }));

    await waitFor(() => expect(generate).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(onGenerated).toHaveBeenCalledTimes(1));

    // 素材是「用户/助手 的正文」，不带工具消息、不带空内容
    expect(generate.mock.calls[0][0]).toEqual([
      { role: 'user', content: '帮我找一下 Qwen2.5-VL-3B 这个模型的资料' },
      { role: 'assistant', content: '好的，这就去查。' },
    ]);

    const patch = onGenerated.mock.calls[0][0];
    expect(patch.sessionId).toBe('s1');
    expect(patch.title).toBe(FIXED_TITLE);
    expect(patch.messageCount).toBe(2);
    expect(typeof patch.at).toBe('string');

    // 写进会话记录后，列表看到的就应该是它
    const session: ChatSession = {
      id: 's1', title: '', messages, createdAt: AT, updatedAt: AT,
      summaryTitle: patch.title, summaryUpdatedAt: patch.at, summaryMessageCount: patch.messageCount,
    };
    expect(sessionDisplayTitle(session)).toBe(FIXED_TITLE);
  });

  it('还没有成功的助手回答 ⇒ 不生成（不能拿半截对话起名）', async () => {
    const generate = vi.fn(async () => ({ success: true, title: FIXED_TITLE }));
    const onGenerated = vi.fn();
    renderHook(() => useAutoSummaryTitle({
      sessionId: 's1',
      messages: [user('帮我找一下资料')],
      session: {},
      streaming: false,
      generate,
      onGenerated,
    }));
    await new Promise((r) => setTimeout(r, 30));
    expect(generate).not.toHaveBeenCalled();
  });

  it('流式进行中不生成（拿到完整回答再起名）', async () => {
    const generate = vi.fn(async () => ({ success: true, title: FIXED_TITLE }));
    renderHook(() => useAutoSummaryTitle({
      sessionId: 's1',
      messages: [user('帮我找一下资料'), ai('好的')],
      session: {},
      streaming: true,
      generate,
      onGenerated: vi.fn(),
    }));
    await new Promise((r) => setTimeout(r, 30));
    expect(generate).not.toHaveBeenCalled();
  });
});

describe('c 之后每新增 4 条消息刷新一次', () => {
  it('已有标题 + 新增 ' + SUMMARY_REFRESH_EVERY + ' 条 ⇒ 生成被调用第 2 次', async () => {
    const generate = vi.fn(async () => ({ success: true, title: FIXED_TITLE }));
    const onGenerated = vi.fn();
    const first = [user('帮我找一下 Qwen2.5-VL-3B 模型资料'), ai('好的，这就去查。')];

    const { rerender } = renderHook(
      (props: any) => useAutoSummaryTitle(props),
      {
        initialProps: {
          sessionId: 's1',
          messages: first,
          // 第一次生成已经落库：2 条素材、标题已在
          session: { summaryTitle: FIXED_TITLE, summaryMessageCount: 2, titleManual: false },
          streaming: false,
          generate,
          onGenerated,
        },
      },
    );
    // 只新增 2 条：还没到 4 条，不该再生成
    rerender({
      sessionId: 's1',
      messages: [...first, user('再看看价格'), ai('价格在这。')],
      session: { summaryTitle: FIXED_TITLE, summaryMessageCount: 2, titleManual: false },
      streaming: false, generate, onGenerated,
    });
    await new Promise((r) => setTimeout(r, 30));
    expect(generate).not.toHaveBeenCalled();

    // 再凑满 4 条（累计 6 条素材，距上次 2 条 = 新增 4 条）
    rerender({
      sessionId: 's1',
      messages: [...first, user('再看看价格'), ai('价格在这。'), user('那显存呢'), ai('需要 18G 左右。')],
      session: { summaryTitle: FIXED_TITLE, summaryMessageCount: 2, titleManual: false },
      streaming: false, generate, onGenerated,
    });
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(onGenerated).toHaveBeenCalledTimes(1));
    expect(onGenerated.mock.calls[0][0].messageCount).toBe(6);
  });

  it('shouldGenerateSummaryTitle：差 1 条不刷新，满 4 条才刷新', () => {
    const base = { summaryTitle: FIXED_TITLE, titleManual: false };
    const msgs = (n: number) => Array.from({ length: n }, (_, i) => (i % 2 === 0 ? user('u' + i) : ai('a' + i)));
    expect(shouldGenerateSummaryTitle({ ...base, summaryMessageCount: 2, messages: msgs(5) })).toBe(false);
    expect(shouldGenerateSummaryTitle({ ...base, summaryMessageCount: 2, messages: msgs(6) })).toBe(true);
  });
});

describe('d 手动重命名后不再被自动覆盖', () => {
  it('titleManual=true ⇒ 再发消息也不生成', async () => {
    const generate = vi.fn(async () => ({ success: true, title: '自动标题' }));
    const onGenerated = vi.fn();
    const manual = withManualTitle({ id: 's1', title: '我自己起的名字', summaryTitle: '旧的自动标题' } as any, '我自己起的名字');
    renderHook(() => useAutoSummaryTitle({
      sessionId: 's1',
      messages: [user('改第 3 章开头'), ai('改好了'), user('再短一点'), ai('好了'), user('谢谢'), ai('不客气')],
      session: manual,
      streaming: false,
      generate,
      onGenerated,
    }));
    await new Promise((r) => setTimeout(r, 30));
    expect(generate).not.toHaveBeenCalled();
    expect(onGenerated).not.toHaveBeenCalled();
    // 列表显示手动标题（手动 > 自动 > 首条消息截断）
    expect(sessionDisplayTitle(manual as any)).toBe('我自己起的名字');
    // 即使有代码硬塞标题，非 force 也会被 withSummaryTitle 拒绝
    expect(withSummaryTitle(manual as any, '自动标题', AT, 6)).toBeNull();
  });
});

describe('e 「重新生成标题」覆盖手动标题（force）+ 二次确认', () => {
  it('force=true 才覆盖，并回到自动模式（否则下次刷新被自己锁死）', () => {
    const manual = { id: 's1', title: '我自己起的名字', titleManual: true, summaryTitle: '旧标题' } as any;
    const forced = withSummaryTitle(manual, '封面文字配色调整', AT, 4, true);
    expect(forced).not.toBeNull();
    expect(forced!.summaryTitle).toBe('封面文字配色调整');
    expect(forced!.titleManual).toBe(false);
    expect(forced!.summaryUpdatedAt).toBe(AT);
    expect(forced!.summaryMessageCount).toBe(4);
  });

  it('面板：「重新生成标题」对改过名的会话先二次确认，确认后带 force 覆盖', async () => {
    const { readFileSync } = await import('node:fs');
    const { resolve } = await import('node:path');
    const src = readFileSync(resolve(__dirname, '../../GlobalAIAssistant.tsx'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    // 手动标题被覆盖前必须问一句（悄悄改名 = 替用户作主）
    const fn = src.slice(src.indexOf('const regenerateSessionTitle'), src.indexOf('/* 自动触发'));
    expect(fn).toContain('session.titleManual');
    expect(fn).toContain('Modal.confirm');
    expect(fn).toContain('generateSessionSummaryTitle(sessionId, true)');
  });
});

describe('f 生成失败/超时 ⇒ 回落首条消息截断，不报错不弹窗不占位', () => {
  it('生成抛错 ⇒ 不写入、不抛出（列表照旧显示首条消息截断）', async () => {
    const generate = vi.fn(async () => { throw new Error('timeout'); });
    const onGenerated = vi.fn();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    renderHook(() => useAutoSummaryTitle({
      sessionId: 's1',
      messages: [user('Qwen2.5-VL-3B帮我找一下这个模型的资料'), ai('好的')],
      session: {},
      streaming: false,
      generate,
      onGenerated,
    }));
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 30));
    expect(onGenerated).not.toHaveBeenCalled();
    expect(warn).toHaveBeenCalled();
    // 兜底就是 T-349 之前的现状：首条消息截断（15 字 + …，规则在 chatSessionModel）
    expect(sessionDisplayTitle({ id: 's1', title: '', messages: [user('Qwen2.5-VL-3B帮我找一下这个模型的资料')], createdAt: AT, updatedAt: AT } as any))
      .toBe('Qwen2.5-VL-3B帮我…');
    warn.mockRestore();
  });

  it('后端回 success=false（超时也是这条路径）⇒ 不写入', async () => {
    const generate = vi.fn(async () => ({ success: false, title: '' }));
    const onGenerated = vi.fn();
    renderHook(() => useAutoSummaryTitle({
      sessionId: 's1',
      messages: [user('帮我找资料'), ai('好的')],
      session: {},
      streaming: false,
      generate,
      onGenerated,
    }));
    await waitFor(() => expect(generate).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 30));
    expect(onGenerated).not.toHaveBeenCalled();
  });

  it('模型输出垃圾（只有引号/换行/标点）⇒ 不写入空标题', () => {
    expect(normalizeSummaryTitle('“”\n\n')).toBe('');
    expect(normalizeSummaryTitle('标题：“改第 3 章开头”')).toBe('改第 3 章开头');
  });
});

describe('≤20 字：在代码里截断，不指望模型守规矩', () => {
  it('超长输出被截到 20 个码点（emoji/中文不切半个）', () => {
    const long = '把第三章开头的雨夜独白改成白天集市里的追逐戏然后还要保留伏笔';
    const out = normalizeSummaryTitle(long);
    expect(Array.from(out).length).toBe(SUMMARY_TITLE_MAX_CHARS);
    expect(out).toBe(Array.from(long).slice(0, SUMMARY_TITLE_MAX_CHARS).join(''));
    const emoji = normalizeSummaryTitle('🎨'.repeat(30));
    expect(Array.from(emoji).length).toBe(20);
    expect(emoji).not.toContain('\uFFFD');
  });

  it('只取第一行、剥掉「标题：」前缀与句末标点', () => {
    expect(normalizeSummaryTitle('对话标题：封面文字配色调整。\n解释：……')).toBe('封面文字配色调整');
    // 引号与句末标点会互相挡着，只剥一轮会留下半个引号
    expect(normalizeSummaryTitle('标题：“改第 3 章开头”。')).toBe('改第 3 章开头');
  });

  it('countableMessages 不算失败回复（失败回复既不进素材也不算进度）', () => {
    const msgs = [user('a'), ai('b'), { id: 'x', role: 'assistant' as const, content: 'Failed to fetch', status: 'error' as const, timestamp: AT }];
    expect(countableMessages(msgs)).toBe(2);
  });
});

describe('存储：摘要字段跟会话一起落 localStorage（与既有会话存储同一份）', () => {
  it('saveSessions → loadSessions 往返后四个字段都在', () => {
    const session: ChatSession = {
      id: 's1',
      title: '我自己起的名字',
      messages: [user('帮我找资料'), ai('好的')],
      createdAt: AT,
      updatedAt: AT,
      summaryTitle: FIXED_TITLE,
      summaryUpdatedAt: AT,
      summaryMessageCount: 2,
      titleManual: true,
    };
    saveSessions([session]);
    expect(localStorage.getItem(SESSIONS_KEY)).toContain('summaryTitle');
    const back = loadSessions()[0];
    expect(back.summaryTitle).toBe(FIXED_TITLE);
    expect(back.summaryUpdatedAt).toBe(AT);
    expect(back.summaryMessageCount).toBe(2);
    expect(back.titleManual).toBe(true);
  });
});
