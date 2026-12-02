// @vitest-environment jsdom
/**
 * T-400（C-12）· 真机那一轮的 UI 那一行（数据是 2026-11-03 实测产物，原样抄下来）
 *
 * 实测命令：POST http://127.0.0.1:8123/api/ai/chat/stream（当时的当前代码，
 * 新起一个端口跑，不动正在用的 8000），会话 t400-real-4。回答原文：
 *   \`'src/main.js'\` / \`'src/core.js'\` / \`'src/database.js'\` /
 *   \`'src/components/ai-assistant.vue'\` / \`'https://docs.limizh.com/zh'\`
 * 这条回答 tool_calls=0，5 条引用一条都不存在 ⇒ done.citations 如下。
 *
 * 这里断言的是：**同一份真机 JSON** 渲染出来的那一行是什么样子。
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { CitationHint } from '../CitationHint';
import type { CitationReport } from '../../GlobalAIAssistant.types';

afterEach(cleanup);

/** 真机 done.citations（原样，未改一个字符） */
export const REAL_DONE_CITATIONS: CitationReport = {
  total: 5,
  verified: 0,
  missing: ['src/main.js', 'src/core.js', 'src/database.js', 'src/components/ai-assistant.vue'],
  unreachable: ['https://docs.limizh.com/zh'],
};

describe('T-400 真机那一轮的界面文案', () => {
  it('5 条全没找到 ⇒ 列 3 条 + 「还有 2 条」', () => {
    const { container } = render(<CitationHint report={REAL_DONE_CITATIONS} />);
    expect(container.textContent).toBe(
      '这条回答里有 5 处引用没找到：`src/main.js`、`src/core.js`、`src/database.js`，还有 2 条',
    );
  });

  it('真机回答里没有引用（另一轮 0 条）⇒ 界面不出现这一行', () => {
    const { container } = render(
      <CitationHint report={{ total: 0, verified: 0, missing: [], unreachable: [] }} />,
    );
    expect(container.innerHTML).toBe('');
  });
});
