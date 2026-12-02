/**
 * T-420：诊断面板的「说人话」层（纯函数）。
 *
 * 钉住任务书 c / d：
 *   c. 给不同 reason ⇒ 文案不同且中性；给空字段 ⇒ 那一行不产出（整行不渲染）；
 *   d. 「复制诊断信息」内容含原因与建议，且**不含密钥明文**。
 */
import { describe, it, expect } from 'vitest';
import {
  diagnosisAdvice,
  diagnosisRows,
  diagnosisStep,
  formatDiagnosisReport,
  redactSecrets,
  type DiagnosisResult,
} from '../diagnosisView';

const base: DiagnosisResult = {
  status: 'error',
  provider: 'nvidia',
  requestedModel: 'nvidia/nemotron-3-super-120b-a12b',
};

describe('c. 不同 reason 给不同中性文案', () => {
  const reasons = ['dns', 'connect', 'auth', 'model_missing', 'model_not_entitled', 'timeout', 'bad_response'];

  it('每一步的结论互不相同，且不含内部代号', () => {
    const steps = reasons.map((reason) => diagnosisStep({ ...base, reason }));
    expect(new Set(steps).size).toBe(reasons.length);
    for (const step of steps) {
      expect(step).not.toMatch(/[A-Za-z_]{4,}/); // 不出现 reason 码 / 英文错误码
      expect(step).not.toMatch(/Traceback|Exception|HTTP_|E[A-Z]{3}/);
    }
  });

  it('每一步的下一步互不相同', () => {
    const advices = reasons.map((reason) => diagnosisAdvice({ ...base, reason }));
    expect(new Set(advices).size).toBe(reasons.length);
    for (const advice of advices) {
      expect(advice.length).toBeGreaterThan(6);
    }
  });

  it('账户没开通 → 让换模型，而不是让人去改地址', () => {
    const advice = diagnosisAdvice({ ...base, reason: 'model_not_entitled' });
    expect(advice).toContain('换一个模型');
    expect(advice).not.toContain('Base URL');
  });

  it('路径不存在 → 才让人去查地址', () => {
    const advice = diagnosisAdvice({ ...base, reason: 'endpoint_missing' });
    expect(advice).toContain('/v1');
  });

  it('未知 reason 也不装懂：给中性的兜底句', () => {
    expect(diagnosisStep({ ...base, reason: 'mystery' })).toBe('没能判断出原因');
    expect(diagnosisAdvice({ ...base, reason: 'mystery' })).toBeTruthy();
  });
});

describe('c. 空字段整行不渲染', () => {
  const keys = (result: DiagnosisResult) => diagnosisRows(result).map((row) => row.key);

  it('成功时给真值行：模型名 / 状态码 / 延迟 / tokens / 请求 ID', () => {
    const rows = diagnosisRows({
      ...base,
      status: 'connected',
      actualModel: 'nvidia/nemotron-3.5-lightning-30b-a3b',
      httpStatus: 200,
      latencyMs: 823,
      requestId: 'req-1',
      usage: { promptTokens: 12, completionTokens: 3, totalTokens: 15 },
    });
    expect(rows.map((r) => r.key)).toEqual([
      'provider', 'requestedModel', 'actualModel', 'httpStatus',
      'latencyMs', 'promptTokens', 'completionTokens', 'totalTokens', 'requestId',
    ]);
    expect(rows.find((r) => r.key === 'latencyMs')?.value).toBe('823 ms');
  });

  it.each([
    ['actualModel', { actualModel: null }],
    ['requestId', { requestId: null }],
    ['latencyMs', { latencyMs: null }],
    ['httpStatus', { httpStatus: null }],
    ['promptTokens', { usage: null }],
    ['totalTokens', { usage: { promptTokens: 12, completionTokens: 3 } }],
  ])('缺 %s 就不产出那一行', (key, patch) => {
    expect(keys({ ...base, ...(patch as DiagnosisResult) })).not.toContain(key);
  });

  it('失败且什么都拿不到时只留请求侧的行，绝不留 "-"', () => {
    const rows = diagnosisRows(base);
    expect(rows.map((r) => r.key)).toEqual(['provider', 'requestedModel']);
    for (const row of rows) {
      expect(row.value).not.toBe('-');
    }
  });

  it('延迟 0 ms 算真值（不能因为 0 就不显示）', () => {
    expect(keys({ ...base, latencyMs: 0 })).toContain('latencyMs');
  });
});

describe('d. 复制诊断信息：含原因与建议，不含密钥', () => {
  const result: DiagnosisResult = {
    ...base,
    reason: 'model_not_entitled',
    reasonLabel: '这个模型当前账户用不了',
    advice: '换一个模型；要用这个就在服务商后台为当前账户开通它。',
    actualModel: null,
    httpStatus: 404,
    latencyMs: 823,
    providerMessage: "Function 'x': Not found for account 'y'",
  };

  it('包含结论、下一步与真值字段', () => {
    const text = formatDiagnosisReport(result, {
      providerLabel: 'NVIDIA NIM',
      now: new Date(2026, 10, 3, 9, 5, 7),
    });
    expect(text).toContain(diagnosisStep(result));
    expect(text).toContain('结论：');
    expect(text).toContain('这个模型当前账户用不了');
    expect(text).toContain('下一步：');
    expect(text).toContain('换一个模型');
    expect(text).toContain('2026-11-03 09:05:07');
    expect(text).toContain('NVIDIA NIM');
    expect(text).toContain('823 ms');
    expect(text).toContain('HTTP 404');
    // 没有真值的字段不出现
    expect(text).not.toContain('实际模型');
  });

  it('密钥一律被隐藏（前端再兜一层）', () => {
    const text = formatDiagnosisReport({
      ...result,
      providerMessage: 'bad key nvapi-supersecret-abcdef123456 / sk-live-abcdef123456',
    });
    expect(text).not.toContain('nvapi-supersecret-abcdef123456');
    expect(text).not.toContain('sk-live-abcdef123456');
    expect(text).toContain('***');
  });

  it('redactSecrets 覆盖常见密钥形状', () => {
    const raw = 'a sk-abcdef123456 b nvapi-zyxwvu987654 c Bearer tok_abc123456 d ?key=qwerty123456';
    const out = redactSecrets(raw);
    expect(out).not.toContain('sk-abcdef123456');
    expect(out).not.toContain('nvapi-zyxwvu987654');
    expect(out).not.toContain('qwerty123456');
  });
});
