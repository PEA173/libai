/**
 * T-459：这一轮失败时，界面必须说"为什么"和"下一步"，不许只剩一句
 * 「请求失败，未产生回复」。
 */
import { describe, expect, it } from 'vitest';
import {
  FAILURE_HEADLINE_PREFIX,
  buildFailureInfo,
  buildFailureText,
  hasFailureHeadline,
  nextStepFor,
  pickFailureReason,
  preservePartialAssistantText,
  sanitizeFailureRaw,
  specificFailureExplanation,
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

describe('失败原因具体化 / 不重复 / 保留已生成内容', () => {
  it('原因和后端 suggestion 不再重复两遍“稍后再试”', () => {
    const info = buildFailureInfo(
      'AI 服务暂时不可用，请稍后再试，稍后再试',
      'unavailable',
      { suggestion: '稍等一两分钟再发一次' },
    );
    expect(info.reason).not.toContain('稍后再试');
    expect(info.nextStep).toContain('稍等');
    expect(info.text.match(/稍后再试/g)?.length || 0).toBeLessThanOrEqual(1);
    expect(info.text.match(/这一轮失败了/g)).toHaveLength(1);
    expect(info.text.match(/下一步：/g)).toHaveLength(1);
  });

  it('429 每日额度耗尽要给出具体解释，而不是笼统“不可用”', () => {
    const info = buildFailureInfo('AI 服务暂时不可用，请稍后再试', 'upstream_server', {
      rawReason: 'dsh: RATE_LIMIT: 429 {"error":{"code":"group_daily_usage_limit"}}',
    });
    expect(info.detail).toContain('今天的调用额度已用尽');
    expect(specificFailureExplanation('daily usage limit')).toContain('额度');
  });

  it('候选模型尝试记录会总结“试了几个、各自为什么失败”', () => {
    const info = buildFailureInfo('所有可用模型都试过了', 'all_models_failed', {
      attempts: [
        { model_id: 'm1', kind: 'rate_limited', reason: '429 daily usage limit' },
        { model_id: 'm2', kind: 'invalid_key', reason: '401' },
      ],
    });
    expect(info.detail).toContain('已尝试 2 个模型');
    expect(info.detail).toContain('m1');
    expect(info.detail).toContain('m2');
  });

  it('原始错误中的密钥会被脱敏', () => {
    const raw = sanitizeFailureRaw('Authorization: Bearer sk-abcdef123456 invalid key');
    expect(raw).not.toContain('sk-abcdef123456');
    expect(raw).toContain('***');
  });

  it('失败前已生成的正文原样保留（content 与 timeline 两种来源）', () => {
    expect(preservePartialAssistantText({ content: '已经写好的半段回答' })).toBe('已经写好的半段回答');
    expect(preservePartialAssistantText({
      content: '',
      timeline: [
        { kind: 'thinking', text: '思考' },
        { kind: 'text', text: '第一段' },
        { kind: 'tool', text: '' },
        { kind: 'text', text: '第二段' },
      ],
    })).toBe('第一段\n\n第二段');
  });

  it('旧失败文案不会被当成模型正文保留', () => {
    expect(preservePartialAssistantText({
      content: buildFailureText('服务不可用', 'unavailable'),
    })).toBe('');
    expect(preservePartialAssistantText({ content: 'Failed to fetch' })).toBe('');
    expect(preservePartialAssistantText({ content: '' })).toBe('');
  });
});
