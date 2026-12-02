import { describe, expect, it } from 'vitest';

import {
  isWebBadgeActive,
  resolveWebBadgeState,
  webBadgeText,
  webBadgeTitle,
} from '../groundingBadges';

/**
 * 2026-10-21 重构：徽标状态机**改为对齐 DeepSeek Harness**。
 *
 * 旧版是我自创的三态（used / attempted-empty / attempted-no-link），
 * 文案「已使用网络搜索」「已尝试网络搜索 · 无结果」在 DSH 里并不存在。
 * DSH 的真实模型是 stepProcess.webSearch 的三阶段：
 *   准备搜索网页 → 正在搜索网页 → 已搜索网页
 * 这里钉住新的（DSH 一致的）契约。
 */
describe('联网步骤徽标：对齐 DSH 的 stepProcess 三阶段', () => {
  it('进行中 → 逐字使用 DSH 的「正在搜索网页」', () => {
    const state = resolveWebBadgeState({ webSourceCount: 0, hasWebCalls: true, isStreaming: true });
    expect(state).toBe('running');
    expect(webBadgeText(state, 0)).toBe('正在搜索网页');
  });

  it('拿到可引用链接 → 「已搜索网页」（DSH done 文案），不加限定语', () => {
    const state = resolveWebBadgeState({ webSourceCount: 3, hasWebCalls: true, isStreaming: false });
    expect(state).toBe('done');
    expect(webBadgeText(state, 3)).toBe('已搜索网页');
    expect(webBadgeTitle(state, 3)).toContain('3 条');
  });

  it('搜完但 0 条来源 → 仍是 DSH 的 done 文案，但必须带诚实限定语', () => {
    // 这是用户当初反馈的「徽标过度声称」：不能光说「已搜索网页」却不提没来源
    const state = resolveWebBadgeState({ webSourceCount: 0, hasWebCalls: true, isStreaming: false });
    expect(state).toBe('done');
    expect(webBadgeText(state, 0)).toBe('已搜索网页（0 条可引用来源）');
    expect(webBadgeTitle(state, 0)).toContain('没有拿到可引用的链接');
  });

  it('决策层判为 WEB_SEARCH 也算联网了（与 DSH 一致：按步骤类型判定）', () => {
    expect(resolveWebBadgeState({ webSourceCount: 0, hasWebCalls: false, isStreaming: false, toolDecision: 'WEB_SEARCH' }))
      .toBe('done');
    expect(resolveWebBadgeState({ webSourceCount: 2, hasWebCalls: false, isStreaming: false, toolDecision: 'WEB_SEARCH' }))
      .toBe('done');
  });

  it('没联网且没有来源 → 不渲染徽标', () => {
    const state = resolveWebBadgeState({ webSourceCount: 0, hasWebCalls: false, isStreaming: false });
    expect(state).toBe('none');
    expect(isWebBadgeActive(state)).toBe(false);
    expect(webBadgeText(state, 0)).toBe('');
    expect(webBadgeTitle(state, 0)).toBe('');
  });

  it('只要动过联网就算 active（三种阶段都渲染）', () => {
    expect(isWebBadgeActive('prepare')).toBe(true);
    expect(isWebBadgeActive('running')).toBe(true);
    expect(isWebBadgeActive('done')).toBe(true);
    expect(isWebBadgeActive('none')).toBe(false);
  });

  it('不再出现我自创的旧文案（防回退）', () => {
    const all = (['prepare', 'running', 'done'] as const).flatMap((s) => [
      webBadgeText(s, 0),
      webBadgeText(s, 5),
      webBadgeTitle(s, 0),
      webBadgeTitle(s, 5),
    ]);
    const joined = all.join(' | ');
    expect(joined).not.toContain('已使用网络搜索');
    expect(joined).not.toContain('已尝试网络搜索');
    expect(joined).not.toContain('未返回可引用链接');
    // 也不该再往里塞 emoji（DSH 用 globe 图标，由组件渲染）
    expect(joined).not.toContain('🌐');
  });
});
