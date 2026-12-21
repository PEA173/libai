import { describe, expect, it } from 'vitest';
import {
  countNetWords,
  summarizeShortDraft,
  validateShortSection,
} from '../shortDraftQuality';

const THINKING = (
  '用户要求我撰写第1节（共8节），目标净字数约1500字。\n\n'
  + '让我仔细分析要求：\n\n**节拍目标**：承接导语\n'
  + '- 玄关对峙（约400-500字）\n- 段落7：收束钩子 = 17字\n\n'
  + '**排版要求**：\n- 单段不超过3行\n\n让我开始写，注意：\n- 第一人称\n'
).repeat(6);

function bodyOf(words: number): string {
  const sentence = '我把录音笔放在桌上，他盯着那点红光，半天没说话，我把协议推回去。';
  const reps = Math.max(1, Math.round(words / countNetWords(sentence)));
  return Array.from({ length: reps }, () => sentence).join('\n\n');
}

describe('shortDraftQuality', () => {
  it('思考稿节判 blocking，不计有效节数', () => {
    const check = validateShortSection(1, THINKING, 1500);
    expect(check.blocking).toBe(true);
    const summary = summarizeShortDraft(
      [
        { index: 1, content: THINKING },
        { index: 2, content: bodyOf(1500) },
      ],
      8,
      12000,
      115,
    );
    expect(summary.validCount).toBe(1);
    expect(summary.blockingSections.map((c) => c.index)).toEqual([1]);
    expect(summary.isComplete).toBe(false);
  });

  it('干净正文通过，简短前导语被剥离', () => {
    const check = validateShortSection(1, `好的，以下是本节正文。\n\n${bodyOf(1500)}`, 1500);
    expect(check.blocking).toBe(false);
    expect(check.cleaned.startsWith('好的')).toBe(false);
  });

  it('全篇字数偏差过大不算完成（12000 目标出约 16800）', () => {
    const sections = Array.from({ length: 8 }, (_, i) => ({
      index: i + 1,
      content: bodyOf(2100),
    }));
    const summary = summarizeShortDraft(sections, 8, 12000, 0);
    expect(summary.validCount).toBe(8);
    expect(summary.deviationIssue).toContain('偏差过大');
    expect(summary.isComplete).toBe(false);
  });

  it('线C泄漏变体整节拦截：JSON污染/元叙述/算术行/英文推理/显式思考标记', () => {
    const body = bodyOf(900);
    const leaks = [
      '```json\n{"section":1,"content":"' + body + '"}\n```',
      '{"content": "' + body + '", "issues": []}',
      '<think>先规划节拍再写。' + body,
      'Let me think about this section. The user wants first person.\n\n' + body,
      body + '\n\n这一节要让读者先委屈，下一节再反转，钩子留在这里。',
      body + '\n\n为了制造付费卡点，我安排他在这里抢手机。',
      body + '\n\n3\n+36=119\n+2',
      body + '\n\n让我数一下字数，大约九百字。',
      body + '\n\n不写排比与升华总结，对话带潜台词。',
      '【思考】先承接导语。\n\n' + body,
      body + '\n\n（这里埋伏笔，后面回收）',
    ];
    for (const text of leaks) {
      expect(validateShortSection(1, text, 900).blocking).toBe(true);
    }
    expect(validateShortSection(1, body, 900).blocking).toBe(false);
  });

  it('半句截断与字数不足判降级', () => {
    const check = validateShortSection(1, `${bodyOf(600).slice(0, -1)}他咽下喉`, 1500);
    const codes = check.issues.map((i) => i.code);
    expect(codes).toContain('truncated');
    expect(codes).toContain('word_count_low');
  });
});
