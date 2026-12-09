// @vitest-environment jsdom
/**
 * T-342：真流式 + 步骤卡片（思考 / 工具调用 / 代码 / 结果）守卫测试
 *
 * 历史注记：早先本文件**故意不依赖 jsdom**（当时本机 jsdom 起不来），全部走
 * react-dom/server 静态渲染。但 T-359 加进正文的「渐进呈现」是 effect 驱动的：
 * SSR 只渲染第一帧（已揭示 0 字），于是"增量渲染"这条只能改成真 DOM 渲染 + 等帧。
 * 其余用例仍是静态渲染断言结构与文案（SSR 看不到 effect，正好用来锁"首帧"与
 * "默认折叠"这类初始态）。这里锁的是：
 * 1. 增量渲染：三段增量到达时界面上从 1/3 长到 3/3（中间态真实存在）；
 * 2. 思考卡：标题「思考过程」、默认折叠（正文不在 HTML 里）；
 * 3. 工具卡：工具名 + 参数摘要 + ✓（T-442 起不再显示耗时）；代码卡（kind=code）单独一类；
 *    失败一步给中性文案 + ✗（错误原文不进卡片头）；
 * 4. 形态：时间线与 Trae 一致，按到达序把思考 / 工具 / 正文穿插；折叠只藏过程。
 */
import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { render, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { appendTimelineEvent, type MessageTimelineItem, type TimelineEvent } from '../../../api/ai';
import { MessageTimelineBlock } from '../chat-renderer';
import {
  ASSISTANT_STEPS,
  ASSISTANT_STEPS_HIDE,
  ASSISTANT_STEP_FAILED,
  ASSISTANT_STEP_THINKING,
} from '../../../design-system/copy/plainCopy';

function feeder() {
  let tl: MessageTimelineItem[] = [];
  let lastKind: 'text' | 'thinking' | 'tool' | null = null;
  const kindOf = (t: string): 'text' | 'thinking' | 'tool' | null =>
    (t === 'content') ? 'text' : (t === 'thinking') ? 'thinking'
      : (t.startsWith('tool_')) ? 'tool' : lastKind;
  return (evt: TimelineEvent): MessageTimelineItem[] => {
    tl = appendTimelineEvent(tl, evt, lastKind);
    lastKind = kindOf(evt.type);
    return tl;
  };
}

const html = (timeline: MessageTimelineItem[], isStreaming = false) =>
  renderToStaticMarkup(
    <MessageTimelineBlock timeline={timeline} isDark={false} isStreaming={isStreaming} contentClassName="ai-message-content" />,
  );

describe('T-342 流式增量渲染（step 粒度）', () => {
  const block = (timeline: MessageTimelineItem[], isStreaming: boolean) => (
    <MessageTimelineBlock timeline={timeline} isDark={false} isStreaming={isStreaming} contentClassName="ai-message-content" />
  );

  it('三段增量到达 ⇒ 界面从 1/3 长到 3/3，中间态存在', async () => {
    const feed = feeder();

    // T-359 渐进呈现是 effect 驱动的：首帧只挂光标（shown=0），全量在 data-full-length 里。
    // 所以这条用例必须真挂载 + 等帧，静态渲染永远只能看到首帧。
    const one = feed({ type: 'content', content: '第一段：' });
    const { container, rerender } = render(block(one, true));
    const seg = container.querySelector('[data-testid="assistant-streaming-text"]');
    expect(seg).not.toBeNull();
    expect(seg?.getAttribute('data-full-length')).toBe('4');
    expect(container.textContent).not.toContain('第三段');
    await waitFor(() => expect(container.textContent).toContain('第一段'));

    const two = feed({ type: 'content', content: '第二段：' });
    rerender(block(two, true));
    expect(container.textContent).toContain('第一段');
    expect(container.textContent).not.toContain('第三段');
    await waitFor(() => expect(container.textContent).toContain('第二段'));

    const three = feed({ type: 'content', content: '第三段。' });
    rerender(block(three, false));
    // T-391：流结束不再「同一次渲染硬跳全量」。内核一个 turn 只发一条 content，
    // done 紧随其后 —— 硬跳就等于「整段打印」（用户抱怨的那个形态）。改成按语速走完，
    // 这一段的总长已经在 data-full-length 里，预算内必然到齐，不留半帧。
    await waitFor(() => expect(container.textContent).toContain('第三段'), { timeout: 5000 });
    // 三段合并在同一正文段里（不拆成三块）
    expect(container.querySelectorAll('.ai-message-content').length).toBe(1);
  });

  it('流式末段带光标，结束后没有', () => {
    expect(html([{ kind: 'text', text: '输出中' }], true)).toContain('ai-cursor');
    expect(html([{ kind: 'text', text: '输出中' }], false)).not.toContain('ai-cursor');
  });
});

describe('T-342 思考步骤卡片', () => {
  it('标题「思考过程」、默认折叠（正文不在 HTML 里）', () => {
    const markup = html([{ kind: 'thinking', text: '先看结构，再决定改哪里。' }]);
    expect(markup).toContain(`data-testid="assistant-step-thinking"`);
    expect(markup).toContain(ASSISTANT_STEP_THINKING);
    expect(markup).toContain('aria-expanded="false"');
    // 默认折叠：思考正文容器不渲染
    expect(markup).not.toContain('data-testid="thinking-body"');
  });

  it('步骤容器 + 每张卡片都带 assistant-step', () => {
    const markup = html([
      { kind: 'thinking', text: '想一下' },
      { kind: 'tool', call: { id: 't1', name: 'lzh_browser_open', status: 'success', summary: 'http://127.0.0.1:5200' } },
    ]);
    expect(markup).toContain(`data-testid="assistant-steps"`);
    expect((markup.match(/data-testid="assistant-step"/g) || []).length).toBe(2);
  });
});

describe('T-342 工具调用 / 代码执行卡片', () => {
  it('工具卡：工具名 + 参数摘要 + ✓（不再显示耗时，T-442 ⑤）；参数默认不展开', () => {
    const markup = html([{
      kind: 'tool',
      call: {
        id: 'call-1',
        name: 'lzh_browser_open',
        status: 'success',
        arguments: { url: 'http://127.0.0.1:5200' },
        result: 'title: 梨最好食 - 小说创作软件',
        duration_ms: 1200,
        kind: 'tool',
        summary: 'http://127.0.0.1:5200',
      },
    }]);
    expect(markup).toContain(`data-testid="assistant-step-tool"`);
    // Trae 风格：头部显示「打开网页」这类人话操作名；原始工具名仅作隐藏数据锚点。
    expect(markup).toContain('ai-step-tool-label');
    expect(markup).toContain('>打开网页</span>');
    expect(markup).toContain('ai-step-tool-raw-name');
    expect(markup).toContain('lzh_browser_open');
    expect(markup).toContain('http://127.0.0.1:5200');
    expect(markup).toContain('✓');
    // T-442 ⑤：耗时不再上工具行（本体的工具行只有名字/状态/摘要；耗时移到会话账本里）
    expect(markup).not.toContain('1.2s');
    expect(markup).not.toContain('1.2 秒');
    // 参数/结果默认折叠
    expect(markup).not.toContain('data-testid="assistant-step-details"');
  });

  it('代码执行（kind=code）渲染成「代码」卡，不是工具卡', () => {
    const markup = html([{
      kind: 'tool',
      call: {
        id: 'call-2',
        name: 'win_bash',
        status: 'success',
        arguments: { command: 'python -m pytest -q' },
        result: '18 passed',
        kind: 'code',
        summary: 'python -m pytest -q',
      },
    }]);
    expect(markup).toContain(`data-testid="assistant-step-code"`);
    expect(markup).toContain('data-step-kind="code"');
    expect(markup).toContain('win_bash');
    expect(markup).not.toContain(`data-testid="assistant-step-tool"`);
  });

  it('失败一步：✗ + 中性文案，错误原文不进卡片头', () => {
    const markup = html([{
      kind: 'tool',
      call: {
        id: 'call-3',
        name: 'lzh_browser_open',
        status: 'error',
        arguments: { url: 'http://127.0.0.1:5200' },
        error: 'Traceback (most recent call last): KeyError boom',
        result: '未执行：读取服务暂时不可用，请稍后再试',
        kind: 'tool',
      },
    }]);
    expect(markup).toContain(ASSISTANT_STEP_FAILED);
    expect(markup).toContain('✕');
    expect(markup).not.toContain('Traceback');
    expect(markup).not.toContain('KeyError');
  });
});

describe('T-342 形态：时间线按到达序穿插 + 整体可折叠入口', () => {
  it('文本、思考、文本按真实顺序穿插，不再把步骤全堆在正文前', () => {
    const markup = html([
      { kind: 'text', text: '先说话。' },
      { kind: 'thinking', text: '然后想。' },
      { kind: 'text', text: '最后答。' },
    ]);
    const firstText = markup.indexOf('先说话');
    const thinking = markup.indexOf('assistant-step-thinking');
    const lastText = markup.indexOf('最后答');
    expect(firstText).toBeGreaterThan(-1);
    expect(thinking).toBeGreaterThan(firstText);
    expect(lastText).toBeGreaterThan(thinking);
    // 折叠入口仍在外层，可在不丢正文的前提下收起过程
    expect(markup.indexOf('assistant-steps')).toBeLessThan(firstText);
  });

  it('步骤头有步骤数与收起入口（默认展开）', () => {
    const markup = html([
      { kind: 'thinking', text: '想一下' },
      { kind: 'tool', call: { id: 't1', name: 'lzh_read_chapter', status: 'success' } },
      { kind: 'text', text: '最终回答在这里。' },
    ]);
    expect(markup).toContain(`data-testid="assistant-steps-toggle"`);
    expect(markup).toContain(ASSISTANT_STEPS);
    expect(markup).toContain(ASSISTANT_STEPS_HIDE);
    expect(markup).toContain('aria-expanded="true"');
  });
});
