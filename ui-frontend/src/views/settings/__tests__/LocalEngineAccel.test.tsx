// @vitest-environment jsdom
/**
 * T-188 本地推理引擎「说真话」验收（前端侧）。
 *
 * 覆盖验收点：
 * - 界面必须同屏说清三件事：用什么在跑 / GPU 层数 / 为什么这么选；
 * - 「只探测过」与「运行时实测确认过」必须能分辨（verifiedBy probe vs runtime）；
 * - 严禁出现任何加速倍数说法（反造假棘轮，源码与 DOM 两头都拦）；
 * - 后端缺字段时不猜：不把未知后端说成 CPU、不把未验证说成已验证。
 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { EngineTelemetry, accelSummary, accelText } from '../EngineTelemetry';
import { IDLE_BENCHMARK } from '../localEngineTelemetry';
import { mapLocalEngineSnapshot } from '../../../api/localEngine';
import type { EngineInfo } from '../../../api/localEngine';

const FORBIDDEN_CLAIM = /speedup|加速\s*\d+(?:\.\d+)?\s*倍|\d+(?:\.\d+)?\s*x\s*faster/i;

const makeEngine = (over: Partial<EngineInfo> = {}): EngineInfo => ({
  name: 'ollama',
  label: 'Ollama',
  running: true,
  port: 11434,
  host: '127.0.0.1',
  baseUrl: 'http://127.0.0.1:11434',
  pid: 4321,
  processName: 'ollama.exe',
  uptimeSeconds: 120,
  binaryPresent: true,
  binaryPath: 'C:/bin/ollama.exe',
  binarySource: 'embedded',
  model: 'qwen2.5:7b',
  loadedModels: ['qwen2.5:7b'],
  installedModels: ['qwen2.5:7b'],
  portOpen: true,
  error: null,
  engineState: 'ready',
  listenerIsEngine: true,
  probeAttempts: 1,
  runtimeState: 'READY',
  gpuLayers: null,
  flashAttn: 'off',
  lastBenchmark: null,
  accel: null,
  ...over,
});

const renderTelemetry = (engine: EngineInfo) =>
  render(
    <EngineTelemetry
      engine={engine}
      bench={IDLE_BENCHMARK}
      lastText={null}
      onRun={vi.fn()}
      onCancel={vi.fn()}
    />,
  );

describe('accel 三层信息必须同屏（f）', () => {
  it('显示用什么在跑 / 层数 / 理由 / 验证级别', () => {
    const engine = makeEngine({
      accel: {
        kind: 'cuda',
        gpuLayers: 12,
        reason: '用 CUDA 跑：检测到 NVIDIA GeForce GTX 1060（6.0GB 显存 / 驱动 582.53 / SM6.1）',
        verifiedBy: 'probe',
      },
    });
    renderTelemetry(engine);

    expect(screen.getByTestId('accel-kind-ollama').textContent).toContain('CUDA');
    expect(screen.getByTestId('accel-layers-ollama').textContent).toContain('12');
    expect(screen.getByTestId('accel-reason-ollama').textContent).toContain('用 CUDA 跑');
    expect(screen.getByTestId('accel-reason-ollama').textContent).toContain('GTX 1060');
    expect(screen.getByTestId('accel-verified-ollama').textContent).toContain('未验证');
  });

  it('CPU 也照实说，并且-1 的层数不当成 0', () => {
    const engine = makeEngine({
      accel: {
        kind: 'cpu',
        gpuLayers: -1,
        reason: '只能用 CPU：引擎目录缺 ggml-cuda.dll',
        verifiedBy: 'runtime',
      },
    });
    renderTelemetry(engine);

    expect(screen.getByTestId('accel-kind-ollama').textContent).toContain('CPU');
    expect(screen.getByTestId('accel-layers-ollama').textContent).toContain('由引擎自行分派');
    expect(screen.getByTestId('accel-verified-ollama').textContent).toContain('已验证');
  });

  it('DOM 里不出现任何加速倍数说法（f）', () => {
    const engine = makeEngine({
      accel: {
        kind: 'vulkan',
        gpuLayers: 33,
        reason: '用 Vulkan 跑：引擎目录有 ggml-vulkan.dll',
        verifiedBy: 'runtime',
      },
    });
    const { container } = renderTelemetry(engine);
    expect(container.textContent ?? '').not.toMatch(FORBIDDEN_CLAIM);
  });
});

describe('accel 文案口径', () => {
  it('后端没给 accel 时如实说未知，不猜成 CPU', () => {
    const text = accelText(null);
    expect(text.kindLabel).toContain('未知');
    expect(text.kindLabel).not.toContain('CPU');
    expect(text.verifiedOk).toBe(false);
  });

  it('verifiedBy=runtime 才算已验证', () => {
    const probe = accelText({ kind: 'cuda', gpuLayers: 8, reason: 'x', verifiedBy: 'probe' });
    const runtime = accelText({ kind: 'cuda', gpuLayers: 8, reason: 'x', verifiedBy: 'runtime' });
    expect(probe.verifiedOk).toBe(false);
    expect(probe.verifiedText).toContain('只做了探测');
    expect(runtime.verifiedOk).toBe(true);
    expect(runtime.verifiedText).toContain('真跑过一次推理');
  });

  it('accelSummary 与遥测块同源（卡片标题行不另写一套文案）', () => {
    const summary = accelSummary({ kind: 'cuda', gpuLayers: 12, reason: 'x', verifiedBy: 'probe' });
    expect(summary).toContain('当前用它跑');
    expect(summary).toContain('CUDA');
    expect(summary).toContain('12');
  });
});

describe('后端快照映射（accel 逐字段兜底）', () => {
  const snapshot = (accel: any) =>
    mapLocalEngineSnapshot({ engines: [{ name: 'ollama', accel }] }).engines[0];

  it('snake_case → camelCase，四个字段都搬到', () => {
    const engine = snapshot({
      kind: 'cuda',
      gpu_layers: 12,
      reason: '用 CUDA 跑',
      verified_by: 'runtime',
    });
    expect(engine.accel).toEqual({
      kind: 'cuda',
      gpuLayers: 12,
      reason: '用 CUDA 跑',
      verifiedBy: 'runtime',
    });
  });

  it('kind 不认识 → null（不把未知后端当成 CPU）', () => {
    expect(snapshot({ kind: 'rocm', gpu_layers: 1, reason: 'x', verified_by: 'probe' }).accel).toBeNull();
  });

  it('verified_by 不认识 → 一律 probe（不许把没验证当已验证）', () => {
    expect(snapshot({ kind: 'cpu', gpu_layers: 0, reason: 'x', verified_by: 'benchmark' })?.accel?.verifiedBy).toBe(
      'probe',
    );
  });

  it('gpu_layers 不是整数 → null（读不到就别显示）', () => {
    expect(snapshot({ kind: 'cpu', gpu_layers: 'n/a', reason: 'x', verified_by: 'probe' }).accel).toBeNull();
  });

  it('缺 accel 字段 → null（旧后端不炸）', () => {
    expect(snapshot(undefined).accel).toBeNull();
  });
});

describe('反造假棘轮：源码扫描（e 的前端半边）', () => {
  const files = ['../LocalEngine.tsx', '../EngineTelemetry.tsx'];

  for (const rel of files) {
    it(`${rel} 不出现加速倍数说法`, () => {
      const source = readFileSync(new URL(rel, import.meta.url), 'utf-8');
      expect(source).not.toMatch(FORBIDDEN_CLAIM);
    });
  }

  it('棘轮正则抓得住明显违规写法（不是空转）', () => {
    for (const sample of ['加速 3 倍', '3x faster', 'SPEEDUP 2x']) {
      expect(sample).toMatch(FORBIDDEN_CLAIM);
    }
  });
});
