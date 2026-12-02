// @vitest-environment jsdom
/**
 * T-458 ①：复制必须「完整」。
 *
 * 用户原话：「复制消息无法完整复制」。
 * 这里锁三件事（对应验收 a/b/c）：
 *   a 完整性：含代码块围栏 + 表格 + 列表 + 行内代码 + 三个段落的原文，输出与原文**逐字相等**；
 *   b 回退：navigator.clipboard 抛错时走 execCommand 回退，且拿到的仍是完整文本；
 *   c 长文本：8000 字含代码块的消息，长度不缩水（≥8000，且与原文完全一致）。
 * 另加一条诚实性：两条路都失败时必须返回 false（旧实现无论成败都报成功）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  copyTextOf,
  copyConversationText,
  writeClipboardText,
  legacyCopyText,
} from '../messageClipboard';

const BT = String.fromCharCode(96);
const FENCE = BT + BT + BT;

const RICH = [
  '第一段：含 **粗体** 与 ' + BT + 'inline_code()' + BT + ' 的说明。',
  '',
  FENCE + 'python',
  '# MCP 脚本',
  'def main():',
  '    return 0',
  FENCE,
  '',
  '第二段：表格',
  '',
  '| 字段 | 说明 |',
  '| --- | --- |',
  '| name | 名称 |',
  '',
  '- 列表项 A',
  '- 列表项 B',
  '',
  '第三段：末尾段落。',
].join('\n');

/** 8000+ 字的含代码块消息 */
const LONG = [
  '开头段落：' + '甲'.repeat(3000),
  '',
  FENCE + 'python',
  Array.from({ length: 300 }, (_, i) => 'value_' + i + ' = ' + i).join('\n'),
  FENCE,
  '',
  '结尾段落：' + '乙'.repeat(3000),
].join('\n');

let originalClipboard: any;
let originalExecCommand: any;

beforeEach(() => {
  originalClipboard = (navigator as any).clipboard;
  originalExecCommand = (document as any).execCommand;
});

afterEach(() => {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: originalClipboard });
  (document as any).execCommand = originalExecCommand;
  vi.restoreAllMocks();
});

describe('a 复制完整性：逐字相等（不是"看起来像"）', () => {
  it('代码块围栏 / 表格 / 列表 / 行内代码 / 三个段落全都在，且长度相等', () => {
    const text = copyTextOf({ role: 'assistant', content: RICH });
    expect(text).toBe(RICH);
    expect(text.length).toBe(RICH.length);
    expect(text).toContain(FENCE + 'python');
    expect(text).toContain('| 字段 | 说明 |');
    expect(text).toContain('- 列表项 B');
    expect(text).toContain(BT + 'inline_code()' + BT);
    expect(text.split('\n\n').filter((p) => p.trim().length > 0).length).toBeGreaterThanOrEqual(3);
  });

  it('不 trim、不截断、不加省略号：首尾空白与尾部换行都原样保留', () => {
    const spaced = '  ' + '内容'.repeat(100) + '\n\n\n';
    const out = copyTextOf({ content: spaced });
    expect(out).toBe(spaced);
    expect(out.startsWith('  ')).toBe(true);
    expect(out.endsWith('\n\n\n')).toBe(true);
    expect(out.includes('…')).toBe(false);
    expect(out.includes('...')).toBe(false);
  });

  it('content 为空时才用 display（不拿显示文案覆盖原文）', () => {
    expect(copyTextOf({ content: '原文', display: '摘要' })).toBe('原文');
    expect(copyTextOf({ content: '', display: '摘要' })).toBe('摘要');
    expect(copyTextOf(null)).toBe('');
  });

  it('整段会话复制：共用同一个纯函数，正文一字不改（带角色标签）', () => {
    const out = copyConversationText([
      { role: 'user', content: '把脚本补全', timestamp: '2026-11-02T09:15:00.000Z' },
      { role: 'assistant', content: RICH, timestamp: '2026-11-02T09:15:00.000Z' },
    ], { withTime: false });
    expect(out).toContain('【我】');
    expect(out).toContain('【AI】');
    expect(out).toContain(RICH);          // 原文原样出现在里面
    expect(out).toContain(FENCE + 'python');
  });
});

describe('b 回退：clipboard API 抛错时仍拿到完整文本', () => {
  it('writeText 抛错 → 走 execCommand 回退，textarea 里的值就是完整原文', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn(async () => { throw new Error('denied'); }) },
    });
    let seenInFallback = '';
    (document as any).execCommand = vi.fn(() => {
      const ta = document.querySelector('textarea') as HTMLTextAreaElement | null;
      seenInFallback = ta?.value ?? '';
      return true;
    });

    const ok = await writeClipboardText(RICH);
    expect(ok).toBe(true);
    expect(document.execCommand).toHaveBeenCalledWith('copy');
    expect(seenInFallback).toBe(RICH);
    expect(seenInFallback.length).toBe(RICH.length);
    // 回退后不留垃圾节点
    expect(document.querySelector('textarea')).toBeNull();
  });

  it('clipboard API 不存在（Electron 非安全上下文）同样走回退', async () => {
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined });
    let seen = '';
    (document as any).execCommand = vi.fn(() => {
      seen = (document.querySelector('textarea') as HTMLTextAreaElement | null)?.value ?? '';
      return true;
    });
    expect(await writeClipboardText(LONG)).toBe(true);
    expect(seen).toBe(LONG);
  });

  it('两条路都失败 ⇒ 返回 false（旧实现在这里也报"已复制"）', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn(async () => { throw new Error('denied'); }) },
    });
    (document as any).execCommand = vi.fn(() => false);
    expect(await writeClipboardText('内容')).toBe(false);
    expect(legacyCopyText('内容')).toBe(false);
  });
});

describe('c 长文本：8000 字含代码块，一个字都不许少', () => {
  it('长度 == 原文长度，且 ≥ 8000', () => {
    expect(LONG.length).toBeGreaterThanOrEqual(8000);
    const out = copyTextOf({ role: 'user', content: LONG });
    expect(out.length).toBe(LONG.length);
    expect(out).toBe(LONG);
    expect(out).toContain('value_299 = 299');
  });

  it('写入剪贴板时同样不截断（API 路线）', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    expect(await writeClipboardText(LONG)).toBe(true);
    expect(writeText).toHaveBeenCalledTimes(1);
    const passed = (writeText.mock.calls[0] as unknown[])[0] as string;
    expect(passed.length).toBe(LONG.length);
    expect(passed).toBe(LONG);
  });
});
