/**
 * AI 错误归因的单一来源 + 四条"不许再把失败说成回复"的守卫。
 *
 * 起因（2026-10-02 用户截图）：全局 AI 助手气泡里直接显示英文 `Failed to fetch`，
 * 旁边还挂着「约 5 tokens（估算）」和耗时，顶栏那颗绿灯仍然写着「已连接」。
 * 量出来的成因：
 * - 重试路径把 `error.message` 原样交给 finalizeMessage，而它一律写 status:'done'
 *   ⇒ 一次没打通的请求被存成"已完成的 AI 回复"；
 * - 元数据渲染门只看 content 长度，不看 status ⇒ 错误文本被计 token；
 * - 历史回放只过滤 system/空串 ⇒ 错误文本作为 assistant 轮次发给后续每次请求；
 * - 内联 AI / 润色失败时**伪造**一段"[xx结果]…模拟回复"，而「采纳」会写进正文。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { classifyAIError, getAIErrorMessage, isTransportFailure } from '../aiErrorHandler';

const read = (...rel: string[]) => readFileSync(join(__dirname, '..', '..', ...rel), 'utf8');

describe('classifyAIError：归因必须指对地方', () => {
  it('原生 fetch 的传输失败 → 后端未启动，且标记为"没产生回复"', () => {
    const err = new TypeError('Failed to fetch');
    const c = classifyAIError(err);
    expect(c.kind).toBe('backendDown');
    expect(c.transportFailure).toBe(true);
    expect(c.short).toContain('后端');
    // 关键：不许出现"请检查模型配置"这种把人带偏的归因
    expect(c.short).not.toContain('模型配置');
    expect(isTransportFailure(err)).toBe(true);
  });

  it('429 限流 → 说限流，不说模型配置、不说密钥', () => {
    const c = classifyAIError(new Error('Request failed with status code 429'));
    expect(c.kind).toBe('rateLimited');
    expect(c.short).toContain('429');
    expect(c.short).not.toContain('模型配置');
  });

  it('RATE_LIMIT + daily usage limit → 当日额度用尽（billing），不是普通限流', () => {
    const c = classifyAIError(new Error('dsh: RATE_LIMIT: 429 group_daily_usage_limit'));
    expect(c.kind).toBe('billing');
    expect(c.short).toContain('额度');
    expect(c.short).not.toContain('429');
  });

  it('中文「AI 服务暂时不可用」→ 归到服务商暂时不可用', () => {
    const c = classifyAIError(new Error('AI 服务暂时不可用，请稍后再试'));
    expect(c.kind).toBe('unavailable');
    expect(c.transportFailure).toBe(true);
    expect(c.short).toContain('暂时不可用');
  });

  it('axios 超时 → 归到超时', () => {
    const c = classifyAIError(new Error('timeout of 300000ms exceeded'));
    expect(c.kind).toBe('timeout');
    expect(c.short).toContain('超时');
  });

  it('连接层说离线时，vite 代理吐回来的 500 必须归到"本地后端未启动"', () => {
    // 后端不在时浏览器看到的是 HTTP 500 + 空 body（vite 代理），
    // 按文本分类会被说成"服务商服务器异常"，把人带去查远端而不是查本机 8001。
    const proxyErr = new Error('Request failed with status code 500');
    expect(classifyAIError(proxyErr).kind).toBe('serverError');
    const c = classifyAIError(proxyErr, { backendUnreachable: true });
    expect(c.kind).toBe('backendDown');
    expect(c.transportFailure).toBe(true);
    expect(c.short).toContain('本地后端');
    expect(c.short).not.toContain('服务商');
  });

  it('getAIErrorMessage 与 classifyAIError 同源（不许有第二份文案表）', () => {
    const err = new TypeError('Failed to fetch');
    expect(getAIErrorMessage(err)).toBe(classifyAIError(err).short);
  });
});

describe('守卫：失败不许被伪装成回复', () => {
  const panel = read('components', 'GlobalAIAssistant.tsx');
  const inline = read('views', 'editor', 'hooks', 'useInlineAI.ts');
  const editor = read('views', 'editor', 'ChapterEditor.tsx');

  it('面板不再把异常原文当回答内容 finalize', () => {
    expect(panel).not.toMatch(/finalizeMessage\([^)]*errMsg/);
    expect(panel).not.toMatch(/content: `⚠️ \$\{errMsg\}`/);
    expect(panel).toContain('finalizeAsError');
  });

  it('失败状态与模型正文分开保存（错误文案不计入正文/token/历史）', () => {
    // 新契约：status:'error'，原因放 failureReason/failureDetail；
    // 失败前已生成的正文放 content/partialContent，不再用失败文案覆盖。
    expect(panel).toMatch(/status: 'error' as const/);
    expect(panel).toMatch(/failureReason: failureInfo\.reason/);
    expect(panel).toMatch(/partialContent: partialContent \|\| undefined/);
    expect(panel).toContain('preservePartialAssistantText');
    expect(panel).not.toMatch(/content: buildFailureText/);
    expect(panel).not.toMatch(/['"`]请求失败，未产生回复['"`]/);
  });

  it('发给模型的历史必须剔掉 error 轮次', () => {
    expect(panel).toMatch(/m\.status !== 'error'/);
  });

  it('内联 AI / 润色不再伪造内容，也不再写死"模拟回复"', () => {
    expect(inline).not.toContain('模拟回复');
    expect(inline).not.toMatch(/content: `\[[^`]*结果\]/);
    expect(inline).toContain('classifyAIError');
  });

  it('创作 AI 面板不再对所有错误写死"检查模型配置"', () => {
    expect(editor).not.toContain("'AI请求失败，请检查模型配置后重试。'");
  });
});
