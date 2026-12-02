// @vitest-environment jsdom
/**
 * C-13（T-406）：`done.unverified_claims` 贯通到前端字段 —— 后端给的就是唯一真源。
 *
 * 背景：T-390 起后端 `done` 已经带 `unverified_claims` / `tool_calls` / `memory_written`，
 * 但 `api/ai.ts` 的 onDone 白名单没透传，组件只好按**同一份规则**再判一次（两份逻辑必分叉）。
 * 本轮补上白名单，组件改成「优先读后端字段，后端没给才回落本地判定」。
 *
 * 三例（验收 a）：
 *   ① 后端给 unverified_claims=true  ⇒ 提示出现；
 *   ② 后端给 unverified_claims=false ⇒ 不出现（哪怕本地规则会判成「可疑」）；
 *   ③ 后端字段缺省                   ⇒ 回落本地判定（旧后端兼容路径，注释里写明）。
 * 另一条：白名单真的带上了这三个字段（源码断言，否则「贯通」是空话）。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { afterEach } from 'vitest';

import { resolveUnverifiedClaims, isUnverifiedClaim } from '../unverifiedClaimBadge';
import { UnverifiedAnswerHint } from '../UnverifiedAnswerHint';

afterEach(() => cleanup());

/** 一条会被本地规则判成「未验证」的正文：零工具调用 + 写了链接 */
const CLAIMY = '已检索完成，来源：https://example.com/a 标题如上。';
/** 一条本地规则也不会判可疑的正文 */
const PLAIN = '这个设定可以再收一收，先把动机讲清楚。';

describe('C-13 a) 后端字段优先，缺省才回落本地判定', () => {
  it('后端给 true ⇒ 提示出现（前端不再重算）', () => {
    // 正文本身「干净」也照样显示：后端说这轮有问题，就以后端为准
    expect(resolveUnverifiedClaims({
      backendFlag: true,
      content: PLAIN,
      hasToolActivity: true,
    })).toBe(true);

    render(<UnverifiedAnswerHint show={resolveUnverifiedClaims({
      backendFlag: true,
      content: PLAIN,
      hasToolActivity: true,
    })} />);
    expect(screen.getByText(/未经过工具验证/)).toBeInTheDocument();
  });

  it('后端给 false ⇒ 不出现（哪怕本地规则会判成可疑）', () => {
    // 本地规则对这条正文的结论是 true（见下面的断言）—— 后端给了 false 就必须压住它
    expect(isUnverifiedClaim(CLAIMY, false)).toBe(true);
    const show = resolveUnverifiedClaims({
      backendFlag: false,
      content: CLAIMY,
      hasToolActivity: false,
    });
    expect(show).toBe(false);

    render(<UnverifiedAnswerHint show={show} />);
    expect(screen.queryByText(/未经过工具验证/)).toBeNull();
  });

  it('后端字段缺省 ⇒ 回落本地判定（兼容旧后端）', () => {
    // 缺省 + 零工具调用 + 写了链接 ⇒ 本地规则判可疑
    expect(resolveUnverifiedClaims({
      backendFlag: undefined,
      content: CLAIMY,
      hasToolActivity: false,
    })).toBe(true);
    // 缺省 + 后端给了 tool_calls>0 ⇒ 用后端计数当真源，不标
    expect(resolveUnverifiedClaims({
      backendFlag: null,
      backendToolCalls: 3,
      content: CLAIMY,
      hasToolActivity: false,
    })).toBe(false);
    // 缺省 + 正经答复 ⇒ 也不标
    expect(resolveUnverifiedClaims({
      content: PLAIN,
      hasToolActivity: false,
    })).toBe(false);

    render(<UnverifiedAnswerHint show={resolveUnverifiedClaims({
      backendFlag: undefined,
      content: CLAIMY,
      hasToolActivity: false,
    })} />);
    expect(screen.getByText(/未经过工具验证/)).toBeInTheDocument();
  });
});

describe('C-13 b) 白名单真的把后端字段带出来了', () => {
  const aiTs = readFileSync(resolve(process.cwd(), 'src/api/ai.ts'), 'utf8');

  it('onDone 白名单（ChatStreamFinalData）声明了三个证据字段', () => {
    const start = aiTs.indexOf('export interface ChatStreamFinalData');
    expect(start).toBeGreaterThan(0);
    const body = aiTs.slice(start, aiTs.indexOf('}', start));
    expect(body).toContain('unverifiedClaims?: boolean');
    expect(body).toContain('toolCalls?: number');
    expect(body).toContain('memoryWritten?: boolean');
    // T-400 那条也一起接（若已在就没有第二份）
    expect(body).toContain('citations?: CitationReportWire');
  });

  it('done 事件分支真的读了这三个蛇形字段', () => {
    expect(aiTs).toContain('data.unverified_claims');
    expect(aiTs).toContain('data.tool_calls');
    expect(aiTs).toContain('data.memory_written');
  });
});
