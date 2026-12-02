// @vitest-environment jsdom
/**
 * P1-7 —— 三处 AI 面板的「规则」开关（作者规则本轮开/关 + 注入内容可回看）。
 *
 * 与联网开关（T-364）同一套纪律，断言口径：
 *   a. 请求体 author_rules 两态映射：只有「关」显式携带 false，「开」不携带
 *      （后端口径 request.get("author_rules") is not False，默认开）；
 *   b. 三面板共用一个存储键：一处切换、处处同值；冷启动读回同值；
 *   c. 控件点击在 开→关→开 之间往返，aria-pressed 如实；
 *   d. 悬停弹层显示的是**后端返回的注入文本本身**（同源 build_detail），
 *      作品未绑定时如实显示「未指定作品」，绝不另拼一份假规则；
 *   e. 全仓只允许一处「规则」存储键真源（防面板各存一份）；
 *   f. 三份面板源码都 import 并渲染共享件（漏接共享件就查不到）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { resolve, join } from 'node:path';

vi.mock('@/api/client', async (importOriginal) => {
  const actual: any = await importOriginal();
  return {
    ...actual,
    default: { get: vi.fn(async () => ({ data: {} })), post: vi.fn(async () => ({ data: {} })) },
  };
});

import client from '@/api/client';
import {
  AUTHOR_RULES_STORAGE_KEY,
  COMPOSER_RULES_TESTID,
  __resetAuthorRulesModeForTest,
  authorRulesPayload,
  readAuthorRulesMode,
  writeAuthorRulesMode,
  ComposerAuthorRulesToggle,
} from '../ComposerAuthorRulesToggle';

const SRC_ROOT = resolve(__dirname, '../../..');
const read = (rel: string) => readFileSync(resolve(SRC_ROOT, rel), 'utf-8');
const stripComments = (src: string) =>
  src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

function sourceFiles(dir = SRC_ROOT, acc: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry === '__tests__' || entry === 'dist') continue;
    const full = join(dir, entry);
    const info = statSync(full);
    if (info.isDirectory()) {
      sourceFiles(full, acc);
    } else if (/\.(ts|tsx)$/.test(entry) && !/\.test\.(ts|tsx)$/.test(entry)) {
      acc.push(full);
    }
  }
  return acc;
}

beforeEach(() => {
  __resetAuthorRulesModeForTest();
  window.localStorage.clear();
  vi.clearAllMocks();
});

afterEach(() => {
  cleanup();
});

describe('P1-7 a. 请求体两态映射', () => {
  it('关 = 显式 false；开 = 不携带（后端默认开）', () => {
    expect(authorRulesPayload('off')).toBe(false);
    expect(authorRulesPayload('on')).toBeUndefined();
  });
});

describe('P1-7 b. 三面板共用一个存储键', () => {
  it('默认开；写读同值；冷启动读回 localStorage', () => {
    expect(readAuthorRulesMode()).toBe('on');
    writeAuthorRulesMode('off');
    expect(readAuthorRulesMode()).toBe('off');
    __resetAuthorRulesModeForTest();
    expect(readAuthorRulesMode()).toBe('off');
    expect(window.localStorage.getItem(AUTHOR_RULES_STORAGE_KEY)).toBe('off');
  });
});

describe('P1-7 c. 控件点击往返与 aria', () => {
  it('开→关→开，aria-pressed 如实', () => {
    const seen: string[] = [];
    const { rerender } = render(
      <ComposerAuthorRulesToggle mode="on" onChange={(m) => seen.push(m)} />,
    );
    const btn = screen.getByTestId(COMPOSER_RULES_TESTID);
    expect(btn).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(btn);
    expect(seen).toEqual(['off']);
    rerender(<ComposerAuthorRulesToggle mode="off" onChange={(m) => seen.push(m)} />);
    expect(screen.getByTestId(COMPOSER_RULES_TESTID)).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(screen.getByTestId(COMPOSER_RULES_TESTID));
    expect(seen).toEqual(['off', 'on']);
  });
});

describe('P1-7 d. 弹层显示注入文本本身（同源，不另拼）', () => {
  it('开启 + 已绑定作品：显示后端 block 全文与来源', async () => {
    (client.get as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      data: {
        found: true,
        title: '诡语者联盟',
        block: '【本书】诡语者联盟\n【本作正文统计】句长均值 24 字',
        sources: ['本作正文统计'],
      },
    });
    render(<ComposerAuthorRulesToggle mode="on" onChange={() => {}} novelId={1} />);
    const btn = screen.getByTestId(COMPOSER_RULES_TESTID);
    fireEvent.mouseEnter(btn);
    fireEvent.mouseOver(btn);
    expect(await screen.findByText(/【本书】诡语者联盟/)).toBeInTheDocument();
    expect(client.get).toHaveBeenCalledWith('/agent/author-rules/current', { params: { novel_id: 1 } });
  });

  it('开启 + 未绑定作品：如实显示「未指定作品」', async () => {
    (client.get as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      data: { found: false, message: '未指定作品，本轮不注入规则' },
    });
    render(<ComposerAuthorRulesToggle mode="on" onChange={() => {}} />);
    fireEvent.mouseEnter(screen.getByTestId(COMPOSER_RULES_TESTID));
    expect(await screen.findByText('未指定作品，本轮不注入规则')).toBeInTheDocument();
    expect(client.get).toHaveBeenCalledWith('/agent/author-rules/current', { params: undefined });
  });

  it('关闭：不请求、显示说明文案', async () => {
    render(<ComposerAuthorRulesToggle mode="off" onChange={() => {}} novelId={1} />);
    fireEvent.mouseEnter(screen.getByTestId(COMPOSER_RULES_TESTID));
    await waitFor(() => {
      expect(screen.getByText(/本轮不注入作者规则/)).toBeInTheDocument();
    });
    expect(client.get).not.toHaveBeenCalled();
  });
});

describe('P1-7 e/f. 全仓唯一真源 + 三面板接线', () => {
  it('存储键字面量只出现在共享件一处', () => {
    const hits = sourceFiles().filter((f) => read(f.replace(/\\/g, '/').split('ui-frontend/src/')[1] ?? '').includes(AUTHOR_RULES_STORAGE_KEY));
    expect(hits.length).toBe(1);
    expect(hits[0].replace(/\\/g, '/')).toContain('ComposerAuthorRulesToggle');
  });

  it('三份面板都 import 并渲染 ComposerAuthorRulesToggle；发送方都走 authorRulesPayload', () => {
    for (const rel of [
      'components/GlobalAIAssistant.tsx',
      'components/incubation/AICopilotPanel.tsx',
      'views/editor/AIChatPanel.tsx',
    ]) {
      const src = stripComments(read(rel));
      expect(src.includes('ComposerAuthorRulesToggle'), rel).toBe(true);
    }
    // 发送发生在持有请求回调的文件：两处直发 + 创作面板的宿主（ChapterEditor）；
    // AIChatPanel 只消费 props，不持请求，所以不要求它 import payload 映射。
    for (const rel of [
      'components/GlobalAIAssistant.tsx',
      'components/incubation/AICopilotPanel.tsx',
      'views/editor/ChapterEditor.tsx',
    ]) {
      const src = stripComments(read(rel));
      expect(src.includes('authorRulesPayload'), rel).toBe(true);
    }
  });
});
