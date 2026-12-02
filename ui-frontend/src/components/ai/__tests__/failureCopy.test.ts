/**
 * T-459：这一轮失败时，界面必须说"为什么"和"下一步"，不许只剩一句
 * 「请求失败，未产生回复」。
 */
import { describe, expect, it } from 'vitest';
import {
  FAILURE_HEADLINE_PREFIX,
  buildFailureText,
  hasFailureHeadline,
  nextStepFor,
  pickFailureReason,
} from '../failureCopy';

describe('T-459 失败文案', () => {
  it('后端给的原因原样保留，并补一句下一步', () => {
    const text = buildFailureText('这一步没能执行：工具调用没有通过检查', 'tool_denied');
    expect(text.startsWith(FAILURE_HEADLINE_PREFIX + '：')).toBe(true);
    expect(text).toContain('工具调用没有通过检查');
    expect(text).toContain('下一步：');
    expect(text).toContain('工作区');
  });

  it('后端没给原因也不许沉默：给一句可读的兜底 + 下一步', () => {
    const text = buildFailureText('', 'unknown');
    expect(text).toContain(FAILURE_HEADLINE_PREFIX);
    expect(text).toContain('没有拿到模型的回答');
    expect(text).toMatch(/下一步：/);
  });

  it('旧文案"请求失败，未产生回复"不再出现', () => {
    expect(buildFailureText('模型服务这一轮没跑完', 'resident_error'))
      .not.toContain('请求失败，未产生回复');
  });

  it('多行原因只取第一行（避免整段建议重复两次）', () => {
    expect(pickFailureReason('连不上模型服务\n\n建议：检查网络')).toBe('连不上模型服务');
  });

  it('nextStepFor 认后端 reason_kind 与本地 errorKind 两套键', () => {
    expect(nextStepFor('tool_denied')).toContain('工作区');
    expect(nextStepFor('timeout')).toContain('再发一次');
    expect(nextStepFor('无法归类的键')).toBe(nextStepFor('unknown'));
  });

  it('hasFailureHeadline 只认本模块生成的正文', () => {
    expect(hasFailureHeadline(buildFailureText('x', 'unknown'))).toBe(true);
    expect(hasFailureHeadline('请求失败，未产生回复')).toBe(false);
    expect(hasFailureHeadline('')).toBe(false);
  });
});
