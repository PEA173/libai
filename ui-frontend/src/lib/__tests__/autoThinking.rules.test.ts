// @vitest-environment jsdom
/**
 * T-355 b) 规则表逐条命中 + c) 每条消息只判一次、结论不抖动。
 *
 * 规则表是「自动」的界限本身：判据 → 结论，五条（含兜底）一条一条钉死在这里，
 * 界面上显示的就是同一张表（AUTO_THINKING_RULES）。
 */
import { describe, it, expect, beforeEach } from 'vitest';
import {
  AUTO_LONG_MIN_CHARS,
  AUTO_SHORT_MAX_CHARS,
  AUTO_THINKING_RULES,
  autoVerdictLabel,
  autoVerdictWhy,
  countChars,
  getAutoVerdictHistory,
  getLastAutoVerdict,
  judgeAutoThinking,
  judgeForSend,
  resetAutoThinking,
} from '../autoThinking';

beforeEach(() => {
  resetAutoThinking();
});

describe('规则表本身（界面直接渲染这张表）', () => {
  it('a. 五条判据，顺序即优先级，结论只有想/不想', () => {
    expect(AUTO_THINKING_RULES.map((rule) => rule.id)).toEqual([
      'retry',
      'multi-step',
      'analytical',
      'short-simple',
      'no-signal',
    ]);
    expect(AUTO_THINKING_RULES.map((rule) => rule.verdict)).toEqual([
      'think',
      'think',
      'think',
      'fast',
      'fast',
    ]);
    for (const rule of AUTO_THINKING_RULES) {
      expect(rule.criterion.length).toBeGreaterThan(0);
      expect(rule.criterion).not.toMatch(/档位|tier|low|high|max/);
    }
    expect(AUTO_SHORT_MAX_CHARS).toBe(20);
    expect(AUTO_LONG_MIN_CHARS).toBe(80);
  });
});

describe('b) 五条判据各一例（含兜底）', () => {
  it('R1 上一轮被说不对 → 想', () => {
    const verdict = judgeAutoThinking({ text: '你继续', retriedLastTurn: true, now: 1 });
    expect(verdict.ruleId).toBe('retry');
    expect(verdict.think).toBe(true);
    expect(verdict.rule).toBe(AUTO_THINKING_RULES[0].criterion);
  });

  it('R1 这条消息本身就是重来口令 → 想（不依赖上一轮状态）', () => {
    for (const text of ['重来一遍', '不对，重写', '换个思路', '再试一次']) {
      const verdict = judgeAutoThinking({ text, now: 1 });
      expect(verdict.ruleId).toBe('retry');
      expect(verdict.think).toBe(true);
    }
  });

  it('R2 会话里用过工具（多步任务）→ 想', () => {
    const verdict = judgeAutoThinking({ text: '继续', hasToolHistory: true, now: 1 });
    expect(verdict.ruleId).toBe('multi-step');
    expect(verdict.think).toBe(true);
  });

  it('R3 消息含分析类词 → 想（哪怕很短）', () => {
    const verdict = judgeAutoThinking({ text: '帮我分析一下这段', now: 1 });
    expect(verdict.ruleId).toBe('analytical');
    expect(verdict.think).toBe(true);
    expect(verdict.keyword).toBe('分析');
    expect(verdict.why).toContain('分析');
  });

  it('R3 消息达到 80 字 → 想（哪怕没有分析类词）', () => {
    const long = '今天天气不错我们一起出去走走吧'.repeat(7); // 112 字
    expect(countChars(long)).toBeGreaterThanOrEqual(AUTO_LONG_MIN_CHARS);
    const verdict = judgeAutoThinking({ text: long, now: 1 });
    expect(verdict.ruleId).toBe('analytical');
    expect(verdict.think).toBe(true);
    expect(verdict.why).toContain('80');
  });

  it('R4 消息很短且不含分析类词 → 不想（快）', () => {
    const verdict = judgeAutoThinking({ text: '在吗', now: 1 });
    expect(verdict.ruleId).toBe('short-simple');
    expect(verdict.think).toBe(false);
    expect(verdict.chars).toBe(2);
  });

  it('R5 判不出来（21~79 字、无分析类词、无信号）→ 不想，且说明里写着这是兜底', () => {
    const text = '这段话不长也不短就是普通的聊天内容而已啦我们今天聊点别的'; // 30 字
    expect(countChars(text)).toBeGreaterThan(AUTO_SHORT_MAX_CHARS);
    expect(countChars(text)).toBeLessThan(AUTO_LONG_MIN_CHARS);
    const verdict = judgeAutoThinking({ text, now: 1 });
    expect(verdict.ruleId).toBe('no-signal');
    expect(verdict.think).toBe(false);
    expect(verdict.why).toContain('按快的那一类发');
  });

  it('优先级：上下文信号压过消息长短（先看会话，再看消息）', () => {
    // 极短的"嗯"，但上一轮被说不对 ⇒ 仍然想
    expect(judgeAutoThinking({ text: '嗯', retriedLastTurn: true, now: 1 }).ruleId).toBe('retry');
    // 极短的"嗯"，但会话是多步任务 ⇒ 仍然想
    expect(judgeAutoThinking({ text: '嗯', hasToolHistory: true, now: 1 }).ruleId).toBe('multi-step');
    // 没有信号时才是短消息规则
    expect(judgeAutoThinking({ text: '嗯', now: 1 }).ruleId).toBe('short-simple');
  });

  it('字数按去掉空白后的字符算（emoji 算一个）', () => {
    expect(countChars('你好 啊')).toBe(3);
    expect(countChars('👍👍')).toBe(2);
  });
});

describe('c) 判定随消息记录，且同一条消息不抖动', () => {
  it('同一段文本判两次：结论完全相同（同一条记录，不重算）', () => {
    const first = judgeForSend({ text: '帮我看看这段对话', now: 1000 });
    const second = judgeForSend({ text: '帮我看看这段对话', now: 2000 });
    expect(second).toBe(first);
    expect(second.think).toBe(first.think);
    expect(second.ruleId).toBe(first.ruleId);
    expect(second.at).toBe(1000); // 第一次的时间戳，没有被覆盖
  });

  it('每次发送都进历史（事后可核对）；最近一条就是界面显示的"本次"', () => {
    judgeForSend({ text: '在吗', now: 1 });
    judgeForSend({ text: '为什么结局要这样处理', now: 2 });
    const history = getAutoVerdictHistory();
    expect(history).toHaveLength(2);
    expect(history[0].think).toBe(false);
    expect(history[1].think).toBe(true);
    expect(getLastAutoVerdict()).toBe(history[1]);
  });

  it('同一文本换一组信号 = 另一条记录（信号变了结论可以变，但记录各自唯一）', () => {
    const plain = judgeForSend({ text: '在吗', now: 1 });
    const withTool = judgeForSend({ text: '在吗', hasToolHistory: true, now: 2 });
    expect(plain.verdict).toBe('fast');
    expect(withTool.verdict).toBe('think');
    expect(getAutoVerdictHistory()).toHaveLength(2);
  });

  it('复位后从零开始（新会话）', () => {
    judgeForSend({ text: '在吗', now: 1 });
    resetAutoThinking();
    expect(getLastAutoVerdict()).toBeNull();
    expect(getAutoVerdictHistory()).toHaveLength(0);
  });
});

describe('界面文案：本次结论 + 依据', () => {
  it('深度思考 / 快速作答 两句话在结果上有清晰界限', () => {
    const think = judgeAutoThinking({ text: '为什么', now: 1 });
    const fast = judgeAutoThinking({ text: '在吗', now: 1 });
    expect(autoVerdictLabel(think)).toBe('自动（深度思考）');
    expect(autoVerdictLabel(fast)).toBe('自动（快速作答）');
    expect(autoVerdictLabel(null)).toBe('自动');
    expect(autoVerdictWhy(think)).toContain('判定依据：');
    expect(autoVerdictWhy(null)).toContain('自动调配');
  });
});
