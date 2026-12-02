// @vitest-environment jsdom
/**
 * 渲染层工具协议净化（T-208）
 *
 * 用户截图里右侧 AI 面板整屏是 `<tool_call>` 墙：净化函数早就存在，但只作用在消息收尾
 * 与流式累加那一处，**渲染入口没净化** —— 历史消息、别的面板、轨迹行各走各的渲染
 * 路径，全部照原样糊到界面上。
 *
 * 现在净化收在 chat-renderer 的 renderMessageContent（唯一富文本入口）：
 * 下面所有断言都渲染真实组件，而不是再测一遍纯函数。
 */
import { describe, it, expect } from 'vitest';
import { render } from '@testing-library/react';
import { renderMessageContent } from '@/components/ai/chat-renderer';
import { TOOL_CALLING_HINT, sanitizeForRender } from '@/components/ai/toolProtocolSanitizer';

const MARKER_LIKE = /tool_call|tool_result|tool_use|tool_response|&lt;|&#60;/i;

function renderText(content: string): string {
  const { container } = render(<div>{renderMessageContent(content)}</div>);
  const text = container.textContent || '';
  container.remove();
  return text;
}

/** 50 个标记：带属性、缺结尾 `>`、HTML 转义三种形态混排，外加孤立闭标签墙 */
function fiftyVariants(): string {
  const out: string[] = [];
  for (let i = 0; i < 50; i++) {
    const variant = i % 3;
    const attrs = ' name="chapter.read" id="' + i + '"';
    if (variant === 0) out.push('<tool_call' + attrs + '>{"path":"x"}</tool_call>');
    else if (variant === 1) out.push('<tool_call' + attrs);   // 缺结尾 '>'
    else out.push('&lt;tool_call&gt;{"i":' + i + '}&lt;/tool_call&gt;');
  }
  out.push('</tool_call>'.repeat(20));
  return out.join('\n');
}

describe('渲染入口的工具协议净化（T-208）', () => {
  it('a. 连续 50 个 <tool_call> 变体渲染后一个都不剩', () => {
    const text = renderText(fiftyVariants());
    expect(text).not.toMatch(MARKER_LIKE);
    expect(text).not.toContain('tool_call');
  });

  it('b. 正常中文正文一字不删（对比快照）', () => {
    const body = '第一节写雨，第二节写她推门进来。\n\n窗外雷声滚过屋檐，茶凉了半盏。';
    // 净化本身不得改动任何一个字（渲染后的空白折叠是 markdown 排版，不是净化）
    expect(sanitizeForRender(body).text).toBe(body);
    expect(sanitizeForRender(body).markers).toBe(0);
    const text = renderText(body);
    expect(text).toContain('第一节写雨，第二节写她推门进来。');
    expect(text).toContain('窗外雷声滚过屋檐，茶凉了半盏。');
    expect(text).toMatchSnapshot();
  });

  it('c. 流式分块（每 3 个字符一块）拼完同样 0 个标记，且与整段渲染一致', () => {
    // 小样逐帧真渲染：包括只拼到「半个标记」的中间帧（`<tool_ca`）
    const sample = '正文开始' + fiftyVariants().split('\n').slice(0, 2).join('') + '正文结束';
    let acc = '';
    for (let i = 0; i < sample.length; i += 3) {
      acc += sample.slice(i, i + 3);
      const frame = renderText(acc);
      expect(frame).not.toMatch(MARKER_LIKE);
      expect(frame).not.toContain('tool_call');
    }

    // 整墙（50 个标记）逐帧过渲染入口用的同一个净化函数，再整段真渲染对账
    const full = '先说一句。' + fiftyVariants() + '最后补一句。';
    let wall = '';
    for (let i = 0; i < full.length; i += 3) {
      wall += full.slice(i, i + 3);
      const frame = sanitizeForRender(wall);
      expect(frame.text).not.toMatch(MARKER_LIKE);
    }
    const streamed = renderText(wall);
    const whole = renderText(full);
    expect(streamed).toBe(whole);
    expect(streamed).not.toMatch(MARKER_LIKE);
    expect(streamed).toContain('先说一句');
    expect(streamed).toContain('最后补一句');
  });

  it('d. &lt;tool_call&gt; 转义形态同样清掉，前后正文保留', () => {
    const text = renderText('正文&lt;tool_call&gt;{"a":1}&lt;/tool_call&gt;尾巴');
    expect(text).not.toMatch(MARKER_LIKE);
    expect(text).toContain('正文');
    expect(text).toContain('尾巴');
  });

  it('e. 正文被标记吃光时留一句人话提示，而不是空白气泡', () => {
    const text = renderText('<tool_call>{"name":"x"}</tool_call>');
    expect(text).toContain(TOOL_CALLING_HINT);
    expect(text).not.toMatch(MARKER_LIKE);
  });

  it('正文里本来就有的「工具调用」字样不被误伤', () => {
    const text = renderText('这段提到工具调用的概念，还带 **加粗** 与 `code`。');
    expect(text).toContain('工具调用');
    expect(text).toContain('加粗');
  });
});
