// @vitest-environment jsdom
/**
 * 语音输入按钮的位置与落字口径（用户 2026-12-11 截图）：
 *
 *   1. 按钮**嵌在输入框内部右下角**，不进底行工具条（底行只有附件 · 联网 · 模型 · 发送）；
 *   2. 识别文本**边说边写进同一个输入框**（partial 也要进），不是停录后再拼接；
 *   3. 起录前已有的草稿作为前缀保留，最终结果替换掉部分结果，不重复不丢失；
 *   4. 后端没有语音能力时按钮**常驻灰显**（2026-12-19 口径），点按明示缺什么+一键补齐，绝不消失。
 *
 * 这里把 useStreamingASR 换成可控替身：真链路（麦克风 + WS + sherpa）另由
 * backend/tests/api/test_asr_stream.py 覆盖，本文件只钉 UI 契约。
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}

/** 被 mock 的 hook 交出来的回调（测试据此模拟「说到一半」） */
let asrOpts: {
  onPartial?: (t: string) => void;
  onFinal?: (t: string) => void;
  onError?: (m: string) => void;
} = {};
let asrAvailable = true;
let asrPhase: 'idle' | 'starting' | 'recording' | 'stopping' = 'idle';
let asrLevel = 0;
let asrText = '';

vi.mock('@/hooks/useStreamingASR', () => ({
  ASR_SAMPLE_RATE: 16000,
  useStreamingASR: (opts: typeof asrOpts) => {
    asrOpts = opts;
    return {
      available: asrAvailable,
      probed: true,
      detail: asrAvailable
        ? { reason: 'ok', missing: [], canRepair: false, decoderInt8Fallback: false }
        : { reason: 'model_missing', missing: ['decoder-epoch-99-avg-1.onnx'], canRepair: true, decoderInt8Fallback: false },
      refresh: vi.fn(),
      phase: asrPhase,
      text: asrText,
      level: asrLevel,
      error: null,
      start: vi.fn(),
      stop: vi.fn(),
      toggle: vi.fn(),
      isRecording: asrPhase === 'recording' || asrPhase === 'starting' || asrPhase === 'stopping',
    };
  },
}));

import ComposerBar, { joinDictation, AI_COMPOSER_INPUT_SHELL_TESTID } from '../ComposerBar';
import { AI_COMPOSER_METRICS } from '../AiPanelAnatomy';

const SRC = resolve(__dirname, '../../..');
const COMPOSER_SRC = readFileSync(resolve(SRC, 'components/ai/ComposerBar.tsx'), 'utf-8');
const stripComments = (code: string) =>
  code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

beforeEach(() => {
  asrOpts = {};
  asrAvailable = true;
  asrPhase = 'idle';
  asrLevel = 0;
  asrText = '';
});
afterEach(() => cleanup());

const q = (sel: string) => document.querySelector(sel) as HTMLElement | null;

/** 受控夹具：把 onChange 的真实结果落成 state，模拟三个面板的接线 */
function Harness({ initial = '' }: { initial?: string }) {
  const [value, setValue] = React.useState(initial);
  (globalThis as any).__composerValue = value;
  return (
    <ComposerBar
      value={value}
      onChange={setValue}
      onSend={() => {}}
      onEnqueue={() => {}}
      placeholder="直接说出你的需求"
      isDark={false}
      enableVoice
      testId="voice-composer"
      inputTestId="voice-input"
    />
  );
}

const currentValue = () => (globalThis as any).__composerValue as string;

describe('按钮位置：在输入框内部，不在底行工具条', () => {
  it('DOM：按钮落在输入框外壳里，且不属于底行左右两组', () => {
    render(<Harness />);
    const shell = q(`[data-testid="${AI_COMPOSER_INPUT_SHELL_TESTID}"]`)!;
    const btn = q('[data-testid="voice-input-button"]')!;
    expect(shell).not.toBeNull();
    expect(btn).not.toBeNull();
    expect(shell.contains(btn)).toBe(true);
    expect(btn.closest('[data-composer-left]')).toBeNull();
    expect(btn.closest('[data-composer-right]')).toBeNull();
    expect(btn.closest('[data-composer-row]')).toBeNull();
  });

  it('样式：外壳相对定位，按钮绝对贴右下角（在框里，不挤行）', () => {
    render(<Harness />);
    const shell = q(`[data-testid="${AI_COMPOSER_INPUT_SHELL_TESTID}"]`) as HTMLElement;
    const slot = q('[data-composer-voice-slot]') as HTMLElement;
    expect(shell.style.position).toBe('relative');
    expect(slot.style.position).toBe('absolute');
    // 内缩走 metrics 唯一真源；4px 时 hover 圆底贴边框像压在框上（2026-12-19 截图）
    expect(slot.style.right).toBe(`${AI_COMPOSER_METRICS.voiceInset}px`);
    expect(slot.style.bottom).toBe(`${AI_COMPOSER_METRICS.voiceInset}px`);
    expect(AI_COMPOSER_METRICS.voiceInset).toBeGreaterThanOrEqual(6);
  });

  it('胶囊模式：外壳是唯一的框，内层 textarea 带 --capsule 修饰类去边框（防双框压按钮）', () => {
    render(
      <ComposerBar
        value=""
        onChange={() => {}}
        onSend={() => {}}
        onEnqueue={() => {}}
        placeholder="直接说出你的需求"
        isDark={false}
        enableVoice
        capsuleSlot={<span>@当前作品</span>}
        testId="voice-composer-capsule"
        inputTestId="voice-input-capsule"
      />,
    );
    const shell = q(`[data-testid="${AI_COMPOSER_INPUT_SHELL_TESTID}"]`) as HTMLElement;
    const input = q('[data-testid="voice-input-capsule"]') as HTMLElement;
    expect(shell.className).toContain('ds-composer-shell--capsule');
    expect(input.className).toContain('ds-composer-textarea--capsule');
    // CSS 必须真把内层边框压掉、聚焦画外壳，否则类名只是摆设
    const css = readFileSync(resolve(SRC, 'design-system/components.css'), 'utf-8');
    expect(css).toContain('.ds-composer-textarea--capsule');
    expect(css).toContain('.ds-composer-shell--capsule:has(.ds-composer-textarea:focus)');
    // tooltip 右对齐：按钮贴右下角，居中提示会溢出面板右缘
    const voiceSrc = readFileSync(resolve(SRC, 'components/ai/VoiceInputButton.tsx'), 'utf-8');
    expect(voiceSrc).not.toContain('placement="top"');
    expect(voiceSrc).toContain('placement="topRight"');
  });

  it('输入框右侧让出按钮的宽度；没有语音能力时按钮常驻灰显（不消失）', () => {
    render(<Harness />);
    const input = q('[data-testid="voice-input"]') as HTMLElement;
    const withButton = parseInt(input.style.paddingRight, 10);
    expect(withButton).toBeGreaterThan(12);
    expect(withButton).toBeGreaterThanOrEqual(AI_COMPOSER_METRICS.controlSize);

    cleanup();
    asrAvailable = false;
    render(<Harness />);
    // 能力缺失：按钮常驻（灰显+警示点），输入框仍留位，点按弹层明示缺什么+一键补齐
    const btn = q('[data-testid="voice-input-button"]')!;
    expect(btn).not.toBeNull();
    expect(btn.getAttribute('data-voice-available')).toBe('0');
    expect(q('[data-voice-unavailable-dot]')).not.toBeNull();
    expect(parseInt((q('[data-testid="voice-input"]') as HTMLElement).style.paddingRight, 10))
      .toBeGreaterThanOrEqual(AI_COMPOSER_METRICS.controlSize);
    fireEvent.click(btn);
    expect(document.body.textContent).toContain('语音输入未就绪');
    expect(document.body.textContent).toContain('decoder-epoch-99-avg-1.onnx');
    expect(q('[data-testid="voice-repair-button"]')).not.toBeNull();
  });

  it('源码：底行不再挂语音按钮（不许再塞回 afterAttach 那一排）', () => {
    const code = stripComments(COMPOSER_SRC);
    expect(code).toContain('data-composer-voice-slot');
    // 语音按钮只出现在输入框外壳那一段（在底行 JSX 之前）
    const voiceAt = code.indexOf('<VoiceInputButton');
    const rowAt = code.indexOf('<AiPanelComposerRow');
    expect(voiceAt).toBeGreaterThan(0);
    expect(voiceAt).toBeLessThan(rowAt);
  });
});

describe('落字：识别文本直接写进输入框', () => {
  it('边说边写：partial 立刻进输入框（空草稿 → 就是识别结果）', () => {
    render(<Harness />);
    fireEvent.click(q('[data-testid="voice-input-button"]')!);
    act(() => asrOpts.onPartial?.('今天写第二章'));
    expect(currentValue()).toBe('今天写第二章');
    act(() => asrOpts.onPartial?.('今天写第二章，主角回到老宅'));
    expect(currentValue()).toBe('今天写第二章，主角回到老宅');
  });

  it('已有草稿：识别结果接在草稿后面，不停录也能看到', () => {
    render(<Harness initial="旧稿" />);
    fireEvent.click(q('[data-testid="voice-input-button"]')!);
    act(() => asrOpts.onPartial?.('继续写'));
    expect(currentValue()).toBe('旧稿 继续写');
  });

  it('最终结果替换部分结果，不出现「部分 + 最终」两份文本', () => {
    render(<Harness />);
    fireEvent.click(q('[data-testid="voice-input-button"]')!);
    act(() => asrOpts.onPartial?.('今天写第'));
    act(() => asrOpts.onFinal?.('今天写第二章。'));
    expect(currentValue()).toBe('今天写第二章。');
  });

  it('草稿被外部清空（发送后）时，旧前缀不会把文字变回来', () => {
    render(<Harness initial="旧稿" />);
    fireEvent.click(q('[data-testid="voice-input-button"]')!);
    act(() => asrOpts.onPartial?.('第一句'));
    expect(currentValue()).toBe('旧稿 第一句');
    // 模拟面板发送后清空草稿（只发 change 事件：手改 .value 会让 React 的
    // value tracker 认为没变化，从而吞掉这次 onChange）
    act(() => {
      fireEvent.change(q('[data-testid="voice-input"]')!, { target: { value: '' } });
    });
    expect(currentValue()).toBe('');
    act(() => asrOpts.onPartial?.('第二句'));
    expect(currentValue()).toBe('第二句');
  });
});

describe('拼接口径 joinDictation（纯函数）', () => {
  it('空草稿 / 空识别', () => {
    expect(joinDictation('', '你好')).toBe('你好');
    expect(joinDictation('草稿', '')).toBe('草稿');
    expect(joinDictation('', '')).toBe('');
  });
  it('前缀以空白或标点结尾时直接接上', () => {
    expect(joinDictation('旧稿 ', '继续')).toBe('旧稿 继续');
    expect(joinDictation('第一句。', '第二句')).toBe('第一句。第二句');
    expect(joinDictation('hello,', 'world')).toBe('hello,world');
  });
  it('否则补一个空格，避免两段话粘成一串', () => {
    expect(joinDictation('旧稿', '继续')).toBe('旧稿 继续');
    expect(joinDictation('hello', 'world')).toBe('hello world');
  });
});


describe('说话反馈：音量柱 + 状态胶囊', () => {
  it('打开中显示「正在打开麦克风」胶囊，不等后端才有反馈', () => {
    asrPhase = 'starting';
    render(<Harness />);
    expect(q('[data-testid="voice-status-pill"]')?.textContent).toContain('正在打开麦克风');
  });

  it('录音中音量柱随电平、胶囊显示聆听与中间识别文字', () => {
    asrPhase = 'recording';
    asrLevel = 0.8;
    asrText = '今天写第二章';
    render(<Harness />);
    const btn = q('[data-testid="voice-input-button"]')!;
    expect(btn.getAttribute('data-voice-level')).toBe('0.80');
    expect(q('[data-voice-level-bars]')).not.toBeNull();
    expect(q('[data-testid="voice-status-pill"]')?.textContent).toContain('正在聆听：今天写第二章');
  });

  it('录音中无声无字时明示请说话，不装聋作哑', () => {
    asrPhase = 'recording';
    asrLevel = 0;
    asrText = '';
    render(<Harness />);
    expect(q('[data-testid="voice-status-pill"]')?.textContent).toContain('正在聆听，请说话');
  });
});
