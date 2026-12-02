// @vitest-environment jsdom
/**
 * T-400（C-12）：回答里引用逐条回查 ⇒ 下方那一行「引用没找到」。
 *
 * 真机背景：一次「检索 DeepSeek Harness 是什么」的回答给了 5 条来源路径，
 * 4 条真、1 条假（backend\\ags\\agents.md 不存在）。T-390 的 unverifiedClaims
 * 只查「这轮有没有调工具」，而有工具调用 ≠ 引用都对 —— 这一行补的是后半句。
 *
 * 这里钉三件事：文案（含 3 条截断 + 「还有 N 条」）、只在有缺失时渲染、措辞中性。
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { CitationHint } from '../CitationHint';
import { citationGap, citationGapText, CITATION_LIST_LIMIT } from '../citationGap';
import { CITATION_MISSING_HINT_TITLE } from '@/design-system/copy/plainCopy';
import type { CitationReport } from '../../GlobalAIAssistant.types';

afterEach(cleanup);

const report = (over: Partial<CitationReport> = {}): CitationReport => ({
  total: 5,
  verified: 4,
  missing: [],
  unreachable: [],
  ...over,
});

describe('T-400 引用回查那一行', () => {
  it('一条缺失 ⇒ 文案逐字是任务书那一句', () => {
    const gap = citationGap(report({ missing: ['backend\\ags\\agents.md'] }));
    expect(gap).not.toBeNull();
    expect(citationGapText(gap!)).toBe(
      '这条回答里有 1 处引用没找到：`backend\\ags\\agents.md`',
    );
  });

  it('缺失与不可达合并计数（两个来源都是「没找到」）', () => {
    const gap = citationGap(
      report({ missing: ['backend/ags/agents.md'], unreachable: ['https://example.com/x'] }),
    );
    expect(gap).toEqual({
      count: 2,
      listed: ['backend/ags/agents.md', 'https://example.com/x'],
      more: 0,
    });
  });

  it('最多列 3 条，其余写成「还有 N 条」', () => {
    const bad = ['a/1.md', 'b/2.md', 'c/3.md', 'd/4.md', 'e/5.md'];
    const gap = citationGap(report({ missing: bad }))!;
    expect(CITATION_LIST_LIMIT).toBe(3);
    expect(gap.listed).toEqual(['a/1.md', 'b/2.md', 'c/3.md']);
    expect(gap.more).toBe(2);
    expect(citationGapText(gap)).toBe(
      '这条回答里有 5 处引用没找到：`a/1.md`、`b/2.md`、`c/3.md`，还有 2 条',
    );
  });

  it('一条都没查不到 ⇒ 不渲染（这一行的出现本身就是"有引用没过"）', () => {
    const clean = report({ verified: 5 });
    expect(citationGap(clean)).toBeNull();
    const { container } = render(<CitationHint report={clean} />);
    expect(container.innerHTML).toBe('');
  });

  it('没有结论（老消息 / 后端没给）⇒ 不渲染', () => {
    expect(citationGap(null)).toBeNull();
    expect(citationGap(undefined)).toBeNull();
    const { container } = render(<CitationHint report={undefined} />);
    expect(container.innerHTML).toBe('');
  });

  it('有缺失 ⇒ 真渲染出那一行，带中性 title', () => {
    const { container } = render(<CitationHint report={report({ missing: ['backend/ags/agents.md'] })} />);
    expect(container.textContent).toBe(
      '这条回答里有 1 处引用没找到：`backend/ags/agents.md`',
    );
    expect(container.querySelector('[title]')?.getAttribute('title')).toBe(CITATION_MISSING_HINT_TITLE);
  });

  it('文案纪律：中性，不出现 幻觉 / 撒谎 / 错误，也不出现内部编号', () => {
    const gap = citationGap(report({ missing: ['backend/ags/agents.md'] }))!;
    const text = citationGapText(gap) + CITATION_MISSING_HINT_TITLE;
    for (const banned of ['幻觉', '撒谎', '错误', 'tool_call', 'DSH', 'T-400', '内核']) {
      expect(text.includes(banned)).toBe(false);
    }
  });

  it('结构防御：缺字段 / 非字符串项不会炸（老消息里可能是脏数据）', () => {
    const dirty = { total: 2 } as unknown as CitationReport;
    expect(citationGap(dirty)).toBeNull();
    const mixed = { total: 2, verified: 1, missing: ['x/y.md', '', 123 as unknown as string], unreachable: [] } as CitationReport;
    expect(citationGap(mixed)).toEqual({ count: 1, listed: ['x/y.md'], more: 0 });
  });
});
