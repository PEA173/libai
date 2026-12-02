// @vitest-environment jsdom
/**
 * T-026b 本地引擎面板遥测：三块 UI 的文案与门控。
 *
 * 覆盖验收点：
 * - flash_attn 三态文案（on / off / unsupported，unsupported 不美化且说明"在本机不生效"）
 * - gpu_layers 的三种展示（estimated=true 按显存估算 / estimated=false 配置指定 / null 由 Ollama 自行分派）
 * - benchmark 未运行时按钮 disabled，并给出"测速不会启动引擎"的原因
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { EngineTelemetry } from '../EngineTelemetry';
import {
  IDLE_BENCHMARK,
  benchmarkDisabledReason,
  benchmarkFailureText,
  flashAttnText,
  formatBenchmarkSuccess,
  formatLastBenchmark,
  gpuLayersText,
  type BenchmarkUiState,
} from '../localEngineTelemetry';
import type { EngineInfo } from '../../../api/localEngine';

const makeEngine = (over: Partial<EngineInfo> = {}): EngineInfo => ({
  name: 'llama_server',
  label: 'llama-server',
  running: true,
  port: 8080,
  host: '127.0.0.1',
  baseUrl: 'http://127.0.0.1:8080',
  pid: 4242,
  processName: 'llama-server.exe',
  uptimeSeconds: 90,
  binaryPresent: true,
  binaryPath: 'C:/bin/llama-server.exe',
  binarySource: 'embedded',
  model: 'qwen2.5-7b-instruct-q4_k_m.gguf',
  loadedModels: ['qwen2.5-7b'],
  installedModels: [],
  portOpen: true,
  error: null,
  engineState: 'ready',
  listenerIsEngine: true,
  probeAttempts: 1,
  runtimeState: 'READY',
  gpuLayers: { offloaded: 22, total: 33, estimated: true },
  flashAttn: 'on',
  lastBenchmark: null,
  accel: null,
  ...over,
});

describe('flash_attn 三态文案', () => {
  it('on → 已开启', () => {
    expect(flashAttnText('on').label).toBe('已开启');
  });

  it('off → 未开启', () => {
    expect(flashAttnText('off').label).toBe('未开启');
  });

  it('unsupported → 不支持（显卡架构低于 SM7.0），并如实说明在本机不生效', () => {
    const t = flashAttnText('unsupported');
    expect(t.label).toBe('不支持（显卡架构低于 SM7.0）');
    expect(t.note).toContain('这一项在你机器上不生效');
    // 不美化：不能出现"已开启/加速中"这类正向措辞
    expect(t.label).not.toContain('已开启');
  });

  it('后端缺字段（unknown）时不猜，说明是未知', () => {
    expect(flashAttnText('unknown').label).toContain('未知');
  });
});

describe('gpu_layers 三种展示', () => {
  it('estimated=true → 已卸载 N/M 层 + 按显存估算', () => {
    const t = gpuLayersText({ offloaded: 22, total: 33, estimated: true });
    expect(t.main).toBe('已卸载 22/33 层');
    expect(t.note).toBe('按显存估算');
  });

  it('estimated=false → 已卸载 N/M 层 + 配置指定', () => {
    const t = gpuLayersText({ offloaded: 8, total: 33, estimated: false });
    expect(t.main).toBe('已卸载 8/33 层');
    expect(t.note).toBe('配置指定');
  });

  it('null（ollama）→ 由 Ollama 自行分派，不是空白也不是 0', () => {
    const t = gpuLayersText(null);
    expect(t.main).toBe('由 Ollama 自行分派');
    expect(t.main).not.toContain('0');
    expect(t.main).not.toBe('');
  });
});

describe('实测 tok/s 的门控与文案', () => {
  it('引擎未运行 → 按钮 disabled，原因是"测速不会启动引擎"', () => {
    const engine = makeEngine({ running: false, engineState: 'not_listening', gpuLayers: null, flashAttn: 'off' });
    expect(benchmarkDisabledReason(engine)).toBe('引擎未运行，测速不会启动引擎');

    const onRun = vi.fn();
    render(
      <EngineTelemetry
        engine={engine}
        bench={IDLE_BENCHMARK}
        lastText={null}
        onRun={onRun}
        onCancel={() => {}}
      />,
    );

    const btn = screen.getByTestId('benchmark-button-llama_server') as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(screen.getByTestId('benchmark-disabled-llama_server').textContent).toBe('引擎未运行，测速不会启动引擎');
    btn.click();
    expect(onRun).not.toHaveBeenCalled();
  });

  it('引擎运行中 → 按钮可点，点击触发测速', () => {
    const engine = makeEngine();
    expect(benchmarkDisabledReason(engine)).toBeNull();

    const onRun = vi.fn();
    render(
      <EngineTelemetry engine={engine} bench={IDLE_BENCHMARK} lastText={null} onRun={onRun} onCancel={() => {}} />,
    );
    const btn = screen.getByTestId('benchmark-button-llama_server') as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    btn.click();
    expect(onRun).toHaveBeenCalledTimes(1);
  });

  it('测速中 → 显示已等待秒数与后端 60s 超时提示，按钮变成取消', () => {
    const bench: BenchmarkUiState = { ...IDLE_BENCHMARK, phase: 'running', elapsedSeconds: 7 };
    render(
      <EngineTelemetry engine={makeEngine()} bench={bench} lastText={null} onRun={() => {}} onCancel={() => {}} />,
    );
    expect(screen.getByTestId('benchmark-button-llama_server').textContent).toBe('取消测速');
    const waiting = screen.getByTestId('benchmark-waiting-llama_server').textContent ?? '';
    expect(waiting).toContain('已等待 7 秒');
    expect(waiting).toContain('60 秒');
  });

  it('成功后显示「实测 13.25 tok/s（24 tokens / 1.81s）」，并带上 at/model', () => {
    const text = formatBenchmarkSuccess({
      engine: 'llama_server',
      model: 'qwen2.5-7b',
      tokens: 24,
      seconds: 1.81,
      tokensPerSecond: 13.25,
      tokensEstimated: false,
    });
    expect(text).toBe('实测 13.25 tok/s（24 tokens / 1.81s）');

    const last = formatLastBenchmark({ tokensPerSecond: 13.25, at: '2026-02-01T10:20:30', model: 'qwen2.5-7b' });
    expect(last).toContain('上次实测 13.25 tok/s');
    expect(last).toContain('模型 qwen2.5-7b');
    expect(last).toContain('2026-02-01 10:20:30');
  });

  it('进页面即显示上次结果（lastText 来自 last_benchmark）', () => {
    render(
      <EngineTelemetry
        engine={makeEngine()}
        bench={IDLE_BENCHMARK}
        lastText={formatLastBenchmark({ tokensPerSecond: 9.5, at: '2026-02-01T09:00:00', model: 'qwen2.5-7b' })}
        onRun={() => {}}
        onCancel={() => {}}
      />,
    );
    const last = screen.getByTestId('benchmark-last-llama_server').textContent ?? '';
    expect(last).toContain('上次实测 9.50 tok/s');
    expect(last).toContain('2026-02-01 09:00:00');
  });
});

describe('失败按类型说人话（超时 / 未运行分开说）', () => {
  it('未运行', () => {
    const t = benchmarkFailureText({ ok: false, kind: 'not_running', message: 'llama-server 未在运行；测速不会启动引擎，请先启动后重试' });
    expect(t).toContain('测速不会替你把引擎启动起来');
  });

  it('超时', () => {
    const t = benchmarkFailureText({ ok: false, kind: 'timeout', message: '测速超时（60s）已取消：引擎可能仍在加载模型' });
    expect(t).toContain('测速超时');
    expect(t).toContain('加载模型');
    expect(t).not.toContain('未运行');
  });

  it('两种失败的文案不能混同', () => {
    const notRunning = benchmarkFailureText({ ok: false, kind: 'not_running', message: 'x' });
    const timeout = benchmarkFailureText({ ok: false, kind: 'timeout', message: 'x' });
    expect(notRunning).not.toBe(timeout);
  });
});
