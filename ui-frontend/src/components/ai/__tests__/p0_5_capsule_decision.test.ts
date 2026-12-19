/**
 * P0-5 胶囊关联性回归：2026-12-17 截图同类回复——模型给二选一，
 * 胶囊必须对应两个选项本身，不得出现人物组预置文案。
 */
import { describe, it, expect } from 'vitest';
import { deriveFollowUpSuggestions } from '../assistant/followUpSuggestions';

describe('P0-5 胶囊待决策优先', () => {
  it('二选一枚举：胶囊=选项本身，抑制人物组启发式', () => {
    const reply = [
      '设定已经差不多了，主角人设和金手指都立住了，人物关系也有冲突。',
      '下一步二选一：①把设定表写入孵化项目 ②先出前三章细纲',
      '你选哪个我接着做。',
    ].join('\n');
    const picks = deriveFollowUpSuggestions(reply);
    expect(picks).toHaveLength(2);
    expect(picks[0].prompt).toContain('设定表写入孵化项目');
    expect(picks[1].prompt).toContain('前三章细纲');
    expect(picks.every((p) => p.source === 'decision')).toBe(true);
    expect(picks.map((p) => p.label)).not.toContain('设计首次高光场面');
  });

  it('编号式二选一同样解析', () => {
    const reply = '接下来二选一：\n1. 先写第一章正文\n2. 先补世界观设定\n选一个我就开始，两个都能接上刚才的大纲和人设。';
    const picks = deriveFollowUpSuggestions(reply);
    expect(picks).toHaveLength(2);
    expect(picks[0].prompt).toContain('第一章正文');
    expect(picks[1].prompt).toContain('世界观设定');
  });

  it('无待决策时启发式兜底标 source=heuristic', () => {
    const reply = '主角人设已经定型：反派配角的人物关系、金手指与世界观势力都对齐了，后面写起来不会崩。'.repeat(2);
    const picks = deriveFollowUpSuggestions(reply);
    expect(picks.length).toBeGreaterThan(0);
    expect(picks[0].source).toBe('heuristic');
  });
});
