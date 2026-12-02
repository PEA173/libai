// @vitest-environment jsdom
/**
 * T-391 · 助手正文：渲染通路 + 到达粒度
 *
 * 现场结论（真机 DOM + 真实 SSE 抓包，见 docs/T-391-助手正文渲染与到达粒度.md）：
 * 1. 渲染通路是好的 —— 同一条消息的 DOM 是 <h2>/<table>/<pre><code>，不是字面量；
 * 2. 真正的毛病在「到达粒度」：dsh 内核一个 turn 只发**一条** content（整段），
 *    done 紧随其后；T-359 的「流结束立即给全量」把这段一次性铺上来，于是用户看到
 *    「先一直思考，然后整段打印出来」。
 *
 * 本文件锁住的四件事：
 * b. 富文本渲染真的产出 <h2>/<table>/<code>/<ul>/<a>，且不留字面 markdown；
 * c. 未闭合的 ``` 代码块不崩，闭合后变成真代码块；
 * d. 分 3 段到达时可见文本长度递增（≥3 个采样点），最终与原文一致；
 * e. 长表格/长代码块在气泡内可横向滚动（结构 + CSS 声明），不撑破面板。
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { renderMessageContent, MessageTimelineBlock } from '../chat-renderer';
import type { MessageTimelineItem } from '../../../api/ai';

const FULL = [
  '## 一、格式测试',
  '',
  '这是**加粗**、*斜体*，以及行内代码 `inline_code`。',
  '',
  '- 项目 A',
  '- 项目 B',
  '',
  '1. 有序一',
  '2. 有序二',
  '',
  '> 这是一段引用。',
  '',
  '| 项目 | 值 |',
  '| --- | --- |',
  '| 项目1 | 值1 |',
  '',
  '```python',
  'def hello():',
  '    return "你好"',
  '```',
  '',
  '[示例链接](https://example.com)',
].join('\n');

function paint(content: string): HTMLElement {
  const { container } = render(<div>{renderMessageContent(content)}</div>);
  return container;
}

function board(timeline: MessageTimelineItem[], isStreaming: boolean) {
  return (
    <MessageTimelineBlock
      timeline={timeline}
      isDark={false}
      isStreaming={isStreaming}
      contentClassName="ai-message-content"
    />
  );
}

afterEach(() => {
  cleanup();
});

describe('T-391 · b 富文本真的渲染（不是把 markdown 原样上屏）', () => {
  it('b1) 标题/表格/代码块/列表/引用/链接都成标签', () => {
    const c = paint(FULL);
    const root = c.querySelector('.ai-md-root');
    expect(root).toBeTruthy();
    expect(root!.querySelector('h2')!.textContent).toBe('一、格式测试');
    expect(root!.querySelector('.ai-md-table-wrap > table')!.tagName).toBe('TABLE');
    expect(root!.querySelectorAll('.ai-md-table th').length).toBe(2);
    expect(root!.querySelectorAll('.ai-md-table tbody tr').length).toBe(1);
    expect(root!.querySelector('.ai-md-codeblock')).toBeTruthy();
    expect(root!.querySelector('.ai-md-codeblock-lang')!.textContent).toBe('python');
    expect(root!.querySelector('.ai-md-codeblock-pre code')).toBeTruthy();
    expect(root!.querySelectorAll('ul > li').length).toBe(2);
    expect(root!.querySelectorAll('ol > li').length).toBe(2);
    expect(root!.querySelector('blockquote.ai-md-blockquote')).toBeTruthy();
    expect(root!.querySelectorAll('.ai-md-code').length).toBe(1);
    expect(root!.querySelector('a.ai-md-link')!.getAttribute('href')).toBe('https://example.com');
    expect(root!.querySelector('strong')).toBeTruthy();
    expect(root!.querySelector('em')).toBeTruthy();
  });

  it('b2) 字面 markdown 语法一个字都不剩（这就是用户抱怨的那个形态）', () => {
    const text = paint(FULL).textContent || '';
    expect(text).not.toContain('## 一、格式测试');
    expect(text).not.toContain('| 项目 | 值 |');
    expect(text).not.toContain('| --- |');
    expect(text).not.toContain('```');
    expect(text).not.toContain('](https://example.com)');
    expect(text).toContain('一、格式测试');
    expect(text).toContain('项目1');
  });

  it('b3) 代码块不再嵌套 <pre>，react-markdown 的 node 属性也不漏进 DOM', () => {
    const c = paint(FULL);
    expect(c.querySelector('pre pre')).toBeNull();
    expect(c.innerHTML).not.toContain('node=');
    // 代码框本体只剩一层：.ai-md-codeblock 里的 pre 自己带横向滚动
    expect(c.querySelectorAll('pre').length).toBe(1);
  });
});

describe('T-391 · c 流式容错：未闭合代码块', () => {
  const OPEN = FULL.slice(0, FULL.indexOf('```python') + 26); // 停在 def 之前/之中
  it('c1) 未闭合 ``` 不崩，标题照渲染，半段代码按文本块显示', () => {
    expect(() => paint(OPEN)).not.toThrow();
    const c = paint(OPEN);
    expect(c.querySelector('h2')!.textContent).toBe('一、格式测试');
    expect(c.textContent || '').toContain('def hello');
    // 未闭合时 remark 按「到文末为止的代码块」处理：内容可读，不出现裸 ``` 行
    expect(c.textContent || '').not.toContain('```');
  });

  it('c2) 补上闭合围栏后变成真代码块（带语言）', () => {
    const closed = FULL.slice(0, FULL.indexOf('```', FULL.indexOf('```python') + 3) + 3);
    const c = paint(closed);
    expect(c.querySelector('.ai-md-codeblock-lang')!.textContent).toBe('python');
    expect(c.querySelector('.ai-md-codeblock-pre code')!.textContent || '').toContain('def hello');
  });
});

describe('P0-5 · d 到达分段：正文到达即显示', () => {
  it('d1) 分 3 段推入，长度随每段到达立即增长，最终与原文逐字一致', () => {
    const a = '## 一、格式测试\n\n第一段正文开始，';
    const b = '第二段接着来，';
    const c = '第三段收尾。';
    const { container, rerender } = render(board([{ kind: 'text', text: a }], true));
    const len = (): number => Number(
      container.querySelector('[data-testid="assistant-streaming-text"]')!.getAttribute('data-shown-length'),
    );

    const samples: number[] = [len()];
    expect(samples[0]).toBe(a.length);

    rerender(board([{ kind: 'text', text: a + b }], true));
    samples.push(len());
    rerender(board([{ kind: 'text', text: a + b + c }], true));
    samples.push(len());

    expect(samples[1]).toBe(a.length + b.length);
    expect(samples[2]).toBe(a.length + b.length + c.length);

    // 第三段到达时，段落总长已经是全文（不再有“只画前缀”的中间态）
    expect(Number(
      container.querySelector('[data-testid="assistant-streaming-text"]')!.getAttribute('data-full-length'),
    )).toBe(a.length + b.length + c.length);

    const body = container.querySelector('.ai-message-content') as HTMLElement;
    const text = (body.textContent || '').replace('▊', '');
    expect(text).toContain(a.split('\n')[0].replace('## ', ''));   // 标题已被解析，不是字面量
    expect(text).not.toContain('##');
    expect(text).toContain('第三段收尾。');
    expect(body.querySelector('h2')!.textContent).toBe('一、格式测试');
  });
});

describe('T-391 · e 长表格/长代码块不撑破气泡', () => {
  const longTable = [
    '| 章节 | 视角人物 | 关键事件与因果 | 备注与伏笔回收情况 |',
    '| --- | --- | --- | --- |',
    ...Array.from({ length: 8 }, (_, i) =>
      `| 第${i + 1}章 | 沈砚 | 他在雨里等了三个时辰，等来一封没有落款的信 | 井沿的木头湿透了，一按就往下陷 |`),
  ].join('\n');
  const longCode = ['```python', 'def very_long_function_name_that_will_not_fit_in_the_bubble():', '    return "一二三四五六七八九十一二三四五六七八九十一二三四五六七八九十"', '```'].join('\n');

  it('e1) 表格包在横向滚动容器里，代码块自带滚动容器', () => {
    const wrap = paint(longTable).querySelector('.ai-md-table-wrap');
    expect(wrap).toBeTruthy();
    expect(wrap!.querySelector('table.ai-md-table')).toBeTruthy();
    const block = paint(longCode).querySelector('.ai-md-codeblock');
    expect(block).toBeTruthy();
    expect(block!.querySelector('.ai-md-codeblock-pre')).toBeTruthy();
  });

  it('e3) 列表标记没被全局 reset 吃掉（真要看得见项目符号与序号）', () => {
    const css = readFileSync(resolve(__dirname, '../../GlobalAIAssistant.css.ts'), 'utf8');
    expect(css).toMatch(/\.ai-md-root ul\s*\{[^}]*list-style:\s*disc/);
    expect(css).toMatch(/\.ai-md-root ol\s*\{[^}]*list-style:\s*decimal/);
    expect(css).toMatch(/\.ai-md-root li\s*\{[^}]*display:\s*list-item/);
  });

  it('e2) 两处滚动容器都有 overflow-x: auto（CSS 唯一真源）', () => {
    const css = readFileSync(resolve(__dirname, '../../GlobalAIAssistant.css.ts'), 'utf8');
    expect(css).toMatch(/\.ai-md-table-wrap\s*\{[^}]*overflow-x:\s*auto/);
    expect(css).toMatch(/\.ai-md-codeblock-pre\s*\{[^}]*overflow-x:\s*auto/);
    // 代码框外层不再依赖未定义的 <pre>：宽度由 .ai-md-codeblock 收口
    expect(css).toMatch(/\.ai-md-codeblock\s*\{[^}]*overflow:\s*hidden/);
  });
});

describe('T-391 · f 正文一律走 renderMessageContent', () => {
  it('f1) 全局面板不把 msg.content 直接塞进 DOM', () => {
    const src = readFileSync(resolve(__dirname, '../../GlobalAIAssistant.tsx'), 'utf8');
    expect(src).toContain('renderMessageContent(msg.content)');
    expect(src).not.toMatch(/>\s*\{msg\.content\}\s*</);
  });
});
