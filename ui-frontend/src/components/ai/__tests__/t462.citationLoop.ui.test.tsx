// @vitest-environment jsdom
/**
 * T-462 · 隔离实例那一轮的界面那一行（done.citations 是 2026-11-05 实测产物，原样抄下来）
 *
 * 实测命令：隔离后端 8113 + %TEMP% 数据目录，POST /api/ai/chat/stream，会话 t462-sess-a。
 * 回答原文（一真一假，假的那条裸写在正文里）：
 *   实现位置在 `ui-frontend/src/App.tsx`，以及 backend/app/不存在的模块.ts。
 * 修前 done.citations = {total:1, verified:1, missing:[]}（假路径整条没抽出来 ⇒ 界面无提示）
 * 修后 done.citations = 下面这份（missing 里就是那条假的）。
 *
 * 断言的是：**同一份真机 JSON** 渲染出来必须有「引用没找到」这一行，并且带稳定钩子
 * （闭环栈 e2e 用 [data-testid*="citation"] 定位它）。
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { CitationHint } from '../CitationHint';
import type { CitationReport } from '../../GlobalAIAssistant.types';

afterEach(cleanup);

/** T-462 修后的真机 done.citations（原样，未改一个字符） */
export const T462_DONE_CITATIONS: CitationReport = {
  total: 2,
  verified: 1,
  missing: ['backend/app/不存在的模块.ts'],
  unreachable: [],
};

/** 修前那一帧（假路径没被抽出来）——同一份正文，界面就什么都不显示 */
export const T462_BEFORE_CITATIONS: CitationReport = {
  total: 1,
  verified: 1,
  missing: [],
  unreachable: [],
};

describe('T-462 真机那一帧的界面', () => {
  it('裸写的假路径进 missing ⇒ 出现「引用没找到」并带 data-testid', () => {
    const { container, getByTestId } = render(<CitationHint report={T462_DONE_CITATIONS} />);
    expect(container.textContent).toContain('引用没找到');
    expect(container.textContent).toContain('backend/app/不存在的模块.ts');
    expect(getByTestId('citation-hint')).toBeInTheDocument();
  });

  it('修前那一帧（missing 为空）⇒ 这一行不渲染（说明提示本身没坏）', () => {
    const { container } = render(<CitationHint report={T462_BEFORE_CITATIONS} />);
    expect(container.innerHTML).toBe('');
  });
});
