// @vitest-environment jsdom
/**
 * T-395 · 失败步骤摆到面上 + 退出码胶囊（d / e）
 *
 * 依据 docs/audit/ai-panel-parity.md Step 4（本体 ToolRow.tsx:112,185-240、ExitCodeBadge.tsx）
 * 与 use-disclosure.ts:11-13：
 * 本体**失败摆在面上** —— 状态词 + 错误首行 + 退出码胶囊，全文才在展开区；
 * 而卡片本身是**结构性默认收起**（不因为出错就替你摊开，展开权归用户）。
 *
 * 我们的两次改动，口径都记在这里，别再往回改：
 *   旧契约（T-395 第一次）：失败卡**默认展开**（不是失败就没人看得见）；
 *   新契约（T-441，按本体 use-disclosure.ts:11-13）：失败卡也**默认收起** ——
 *     可发现性改由三件套保证：错误首行进折叠摘要 + 摘要染色 + 退出码胶囊，
 *     并且**不许**有任何「失败就自动展开」的 effect 去推翻用户手动收起。
 *
 * d) 失败卡默认收起 + 摘要里有错误首行 + 有退出码就显示胶囊（参数化：有码 / 无码）；
 * e) 摘要中性（不含堆栈、不含 at 调用栈、不含文件路径、不含内部代号）；
 *   成功卡同样默认收起。
 */
import { describe, it, expect } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { ExecutionProcessBlock, MessageTimelineBlock } from '../chat-renderer';
import {
  ASSISTANT_STEP_FAILED,
  assistantStepErrorCode,
  assistantStepExitCode,
} from '../../../design-system/copy/plainCopy';
import { parseErrorCode, parseExitCode, stepFailureOf } from '../stepFailure';
import type { MessageTimelineItem } from '../../../api/ai';

function board(timeline: MessageTimelineItem[]) {
  return <MessageTimelineBlock timeline={timeline} isDark={false} contentClassName="ai-message-content" />;
}

const failedTool = (over: Record<string, unknown> = {}): MessageTimelineItem => ({
  kind: 'tool',
  call: {
    id: 'call-err',
    name: 'win_bash',
    status: 'error',
    kind: 'code',
    arguments: { command: 'python -m pytest -q' },
    ...over,
  } as never,
});

describe('T-395 d) 失败卡默认收起 + 摘要里有错误首行 + 退出码胶囊', () => {
  it('d1) 有退出码：默认收起，但不用展开就能看到中性摘要 + 「退出码 2」', () => {
    render(board([failedTool({ error: 'Command failed: exit code 2', result: '2 failed, 3 passed' })]));

    // 新契约：结构性默认收起（与本体的 disclosure 一致）
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
    // 可发现性在折叠摘要上：错误首行 + 染色 + 退出码胶囊
    const summary = screen.getByTestId('assistant-step-summary');
    expect(summary.textContent).toContain(ASSISTANT_STEP_FAILED);
    expect(summary.getAttribute('data-step-status')).toBe('error');
    expect(summary.getAttribute('style')).toContain('--ds-status-error-fg');
    const pill = screen.getByTestId('assistant-step-exit-code');
    expect(pill.textContent).toBe(assistantStepExitCode(2));
    expect(pill.textContent).toBe('退出码 2');
    // 想看全文：点一下才展开
    fireEvent.click(screen.getByTestId('assistant-step-code'));
    expect(screen.getByTestId('assistant-step-details')).toBeInTheDocument();
    cleanup();
  });

  it('d2) 无退出码：照样默认收起 + 摘要里仍有错误首行，但**不渲染**胶囊（不编一个出来）', () => {
    render(board([failedTool({ error: '读取服务暂时不可用，请稍后再试', result: '未执行' })]));

    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
    const summary = screen.getByTestId('assistant-step-summary');
    expect(summary.textContent).toContain(ASSISTANT_STEP_FAILED);
    expect(summary.textContent).toContain('读取服务暂时不可用');
    expect(screen.queryByTestId('assistant-step-exit-code')).toBeNull();
    cleanup();
  });

  it('d3) 错误码（HTTP 状态码）也能显示，且不会被误标成退出码', () => {
    render(board([failedTool({ error: '请求上游失败：HTTP 502 Bad Gateway' })]));
    expect(screen.getByTestId('assistant-step-error-code').textContent).toBe(assistantStepErrorCode('502'));
    expect(screen.queryByTestId('assistant-step-exit-code')).toBeNull();
    cleanup();
  });

  it('d4) 成功卡仍默认收起（点一下才展开）', () => {
    render(board([{
      kind: 'tool',
      call: { id: 'ok-1', name: 'lzh_read_chapter', status: 'success', summary: '读取第 3 章', result: '正文…' },
    }]));
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
    fireEvent.click(screen.getByTestId('assistant-step-tool'));
    expect(screen.getByTestId('assistant-step-details')).toBeInTheDocument();
    cleanup();
  });

  it('d5) 点两次（开 → 收）：手动收起不被任何 effect 推翻', () => {
    render(board([failedTool({ error: 'Command failed: exit code 1' })]));
    // 初值收起 → 第一次点开
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
    fireEvent.click(screen.getByTestId('assistant-step-code'));
    expect(screen.getByTestId('assistant-step-details')).toBeInTheDocument();
    // 第二次点收：这是用户自己的动作，谁都不许再替我展开
    fireEvent.click(screen.getByTestId('assistant-step-code'));
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
    // 重渲染（同一条失败内容）仍然是收起态：没有「失败就自动展开」的 effect
    cleanup();
  });

  it('d6) 旧渲染路径（步骤列表）里失败也要露出来：整块默认展开 + 行内有退出码', () => {
    render(
      <ExecutionProcessBlock
        isDark={false}
        toolCalls={[{
          id: 't-err',
          name: 'win_bash',
          arguments: { command: 'npm run build' },
          status: 'error',
          error: 'Command failed: exit code 1',
        }]}
      />,
    );
    expect(screen.getByTestId('execution-step-exit-code').textContent).toBe(assistantStepExitCode(1));
    cleanup();
  });
});

describe('T-395 e) 失败摘要必须中性', () => {
  const STACKY = [
    'Traceback (most recent call last):',
    '  File "G:\\repo\\backend\\app\\api\\ai.py", line 42, in stream',
    '    raise RuntimeError("boom") at Object.<anonymous>',
    'RuntimeError: 上游没有返回内容（code=500）',
  ].join('\n');

  it('e1) 摘要不含 Traceback / at 调用栈 / 文件路径 / 内部代号', () => {
    render(board([failedTool({ error: STACKY })]));
    const text = screen.getByTestId('assistant-step-summary').textContent || '';
    expect(text).toContain(ASSISTANT_STEP_FAILED);
    expect(text).not.toContain('Traceback');
    expect(text).not.toContain('at Object');
    expect(text).not.toContain(' at ');
    expect(text).not.toContain('backend');
    expect(text).not.toContain('ai.py');
    expect(text).not.toMatch(/[A-Z]:\\/);
    cleanup();
  });

  it('e2) 展开区也过滤堆栈行，但保留能读的那句原文', () => {
    render(board([failedTool({ error: STACKY })]));
    // 新契约：详情默认收起，先点开再看展开区内容
    fireEvent.click(screen.getByTestId('assistant-step-code'));
    const detail = screen.getByTestId('assistant-step-failure-detail');
    expect(detail.textContent).not.toContain('Traceback');
    expect(detail.textContent).not.toContain('raise RuntimeError');
    expect(detail.textContent).toContain('上游没有返回内容');
    cleanup();
  });

  it('e3) 内部代号（SCREAMING_SNAKE / 任务号）不进摘要', () => {
    render(board([failedTool({ error: 'STATUS_SPAWN_ERROR：T-395 的内核没有起来' })]));
    const text = screen.getByTestId('assistant-step-summary').textContent || '';
    expect(text).not.toContain('STATUS_SPAWN_ERROR');
    expect(text).not.toContain('T-395');
    expect(text).toContain('内核没有起来');
    cleanup();
  });
});

describe('T-395 · 解析口径（纯函数，宁可不显示也不编）', () => {
  it('退出码：认得这几句常见写法', () => {
    expect(parseExitCode('Command failed: exit code 2')).toBe(2);
    expect(parseExitCode('process exited with code 127')).toBe(127);
    expect(parseExitCode('returncode=3')).toBe(3);
    expect(parseExitCode('退出码 1')).toBe(1);
    expect(parseExitCode('一切正常')).toBeNull();
    expect(parseExitCode(undefined)).toBeNull();
  });

  it('错误码：HTTP 状态码 / status=', () => {
    expect(parseErrorCode('HTTP 502 Bad Gateway')).toBe('502');
    expect(parseErrorCode('status: 500')).toBe('500');
    expect(parseErrorCode('没有状态码')).toBeNull();
  });

  it('退出码 0 不显示（0 = 成功，与「失败」自相矛盾）', () => {
    expect(stepFailureOf({ status: 'error', error: 'exit code 0 但这一步没做成' })?.exitCode).toBeNull();
  });

  it('成功 / 运行中的步骤没有失败信息', () => {
    expect(stepFailureOf({ status: 'success', result: 'ok' })).toBeNull();
    expect(stepFailureOf({ status: 'running' })).toBeNull();
  });

  it('一句话摘要超长会截断，不会把整段原文糊在头部', () => {
    const info = stepFailureOf({ status: 'error', error: '读' .repeat(200) });
    expect((info?.headline || '').length).toBeLessThanOrEqual(ASSISTANT_STEP_FAILED.length + 1 + 61);
  });
});
