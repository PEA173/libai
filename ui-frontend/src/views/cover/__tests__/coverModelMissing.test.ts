import { describe, expect, it } from 'vitest';
import { describeCoverModelMissing } from '../coverModelMissing';
import type { SDEngineStatus } from '../../../api/sdEngine';

function sd(over: Partial<SDEngineStatus>): SDEngineStatus {
  return {
    available: false, binaryPath: '', cudaReady: false, vulkanReady: false,
    backend: 'CPU', running: false, pid: null, port: 18081, baseUrl: '',
    activeModel: '', activeModelName: '', uptimeS: 0, lowVramRecommended: true,
    gpuName: '', vramMb: 0, vramTier: '6GB', recommendedBinaryVariant: 'cpu',
    recommendedModelId: 'flux2_klein_4b_q4', recommendedResolution: '768x1024',
    binaryVariants: [], download: {} as SDEngineStatus['download'], lastError: '',
    modelsDir: '', scannedModels: [], vaes: [], textEncoders: [],
    recommendedModels: [{
      id: 'flux2_klein_4b_q4', name: 'FLUX.2 Klein 4B', badge: '', license: '',
      size: '约 4GB', description: '', files: [], missing_files: ['flux.gguf'],
    }],
    ...over,
  } as SDEngineStatus;
}

describe('封面无生图模型：明示缺什么 + 一键补齐动作', () => {
  it('引擎+模型都缺：列全缺失，先补引擎', () => {
    const r = describeCoverModelMissing(sd({}), 0);
    expect(r.missing.join(' ')).toContain('云端生图模型');
    expect(r.missing.join(' ')).toContain('本地生图引擎程序');
    expect(r.missing.join(' ')).toContain('FLUX.2 Klein 4B');
    expect(r.missing.join(' ')).toContain('flux.gguf');
    expect(r.action).toBe('download-binary');
  });

  it('有引擎缺模型：一键下载推荐模型', () => {
    const r = describeCoverModelMissing(sd({ available: true }), 0);
    expect(r.action).toBe('download-model');
    expect(r.recommendedModelId).toBe('flux2_klein_4b_q4');
  });

  it('引擎模型都在未启动：一键启动', () => {
    const r = describeCoverModelMissing(sd({
      available: true,
      scannedModels: [{ name: 'm.gguf', path: '/m.gguf' }],
    }), 0);
    expect(r.missing.join(' ')).toContain('未启动');
    expect(r.action).toBe('start-engine');
  });

  it('状态查不到：明说查不到，不猜', () => {
    const r = describeCoverModelMissing(null, 0);
    expect(r.missing.join(' ')).toContain('查询失败');
    expect(r.action).toBe('none');
  });
});
