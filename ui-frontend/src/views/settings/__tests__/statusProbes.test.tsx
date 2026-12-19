// @vitest-environment jsdom
/**
 * 功能漏修复批2：状态探针只读展示——格式化真值、失败明示、不透传本机路径。
 */
import { render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const getMock = vi.fn();
vi.mock('@/api/client', () => ({
  default: { get: (...args: unknown[]) => getMock(...args) },
}));

import {
  formatAgentReach,
  formatAntiBan,
  formatCatalogStatus,
  formatFontHealth,
  formatGpuRuntime,
  formatSkillsHealth,
  STATUS_PROBES,
} from '../statusProbes';
import { StatusProbesCard } from '../StatusProbesCard';

describe('statusProbes 格式化', () => {
  it('六项探针齐全，字体映射为手动触发（慢探针不拖健康页）', () => {
    expect(STATUS_PROBES.map((p) => p.id)).toEqual([
      'anti-ban', 'font-health', 'catalog', 'gpu-runtime', 'agent-reach', 'skills-health',
    ]);
    expect(STATUS_PROBES.find((p) => p.id === 'font-health')?.auto).toBe(false);
  });

  it('反封：熔断明示平台与等待，无熔断才报正常', () => {
    const broken = formatAntiBan({
      success: true, activeBreakersCount: 1,
      circuitBreakers: { fanqie: { remainingSeconds: 600, reason: 'x' } },
      protectionMode: '本地动态抖动 + 主动防刷熔断保护', checkedAt: '2026-12-19 23:00:00',
    });
    expect(broken.tone).toBe('warning');
    expect(broken.headline).toContain('1 个平台');
    expect(broken.detail).toContain('fanqie');
    expect(formatAntiBan({ success: true, activeBreakersCount: 0, circuitBreakers: {} }).tone).toBe('ok');
    expect(formatAntiBan(null).tone).toBe('error');
  });

  it('字体映射：无样本是未查清，不冒充正常；未映射报注意', () => {
    expect(formatFontHealth({ isHealthy: true, sampleEmpty: true, mappingHealth: null }).tone).toBe('unknown');
    const bad = formatFontHealth({ isHealthy: false, sampleEmpty: false, mappingHealth: 0.8, unmappedPua: 12, fontChanged: true });
    expect(bad.tone).toBe('warning');
    expect(bad.headline).toContain('80%');
    expect(formatFontHealth({ isHealthy: true, sampleEmpty: false, mappingHealth: 1, unmappedPua: 0 }).tone).toBe('ok');
  });

  it('模型目录：code 非 0 是失败，过期报注意', () => {
    expect(formatCatalogStatus({ code: 1, data: null }).tone).toBe('error');
    expect(formatCatalogStatus({ code: 0, data: { stale: true, verified: false, provider_count: 3, model_count: 9 } }).tone).toBe('warning');
    const ok = formatCatalogStatus({ code: 0, data: { stale: false, verified: true, provider_count: 3, model_count: 9 } });
    expect(ok.tone).toBe('ok');
    expect(ok.detail).toContain('9 个模型');
  });

  it('GPU 加速库：不透传本机路径，失败/就绪分开', () => {
    const ready = formatGpuRuntime({ code: 0, data: { state: 'cuda_ready', installed_tiers: ['vulkan', 'cuda'], runtime_dir: 'D:/secret/path' } });
    expect(ready.tone).toBe('ok');
    expect(`${ready.headline}${ready.detail}`).not.toContain('D:/secret');
    expect(formatGpuRuntime({ code: 0, data: { state: 'error', message: '下载失败', installed_tiers: [] } }).tone).toBe('error');
    expect(formatGpuRuntime({ code: 0, data: { state: 'idle', installed_tiers: [] } }).tone).toBe('unknown');
  });

  it('联网渠道：空渠道是未查清，不可用点名，不透传 vendor 路径', () => {
    expect(formatAgentReach({ success: true, channels: [], vendor_dir: 'D:/vendor' }).tone).toBe('unknown');
    const mixed = formatAgentReach({
      success: true,
      channels: [
        { name: 'web', status: 'ok' },
        { name: 'x', status: 'error' },
      ],
    });
    expect(mixed.tone).toBe('warning');
    expect(mixed.detail).toContain('x');
  });

  it('技能库体检：问题与触发词重叠报注意', () => {
    const warn = formatSkillsHealth({ total: 10, author: ['a'], internal: ['b'], issues: [{ skill: 'a' }], trigger_overlaps: [{ trigger: 't' }] });
    expect(warn.tone).toBe('warning');
    expect(warn.detail).toContain('触发词');
    expect(formatSkillsHealth({ total: 2, author: [], internal: [], issues: [], trigger_overlaps: [] }).tone).toBe('ok');
    expect(formatSkillsHealth({}).tone).toBe('error');
  });
});

describe('StatusProbesCard', () => {
  beforeEach(() => {
    getMock.mockReset();
  });

  it('自动探针失败逐项明示没查到，字体映射等手动，Obsidian 弃用标注常驻', async () => {
    getMock.mockRejectedValue(new Error('down'));
    render(
      <App>
        <StatusProbesCard />
      </App>,
    );
    await waitFor(() => expect(screen.getAllByText('没查到').length).toBe(5));
    expect(screen.getByText(/尚未检查/)).toBeTruthy();
    expect(screen.getByText(/Obsidian 旧接口已弃用/)).toBeTruthy();
    // 字体映射不自动请求
    expect(getMock.mock.calls.some((c) => String(c[0]).includes('font-health'))).toBe(false);
  });

  it('自动探针成功展示真值', async () => {
    getMock.mockImplementation((path: string) => {
      if (path.includes('anti-ban')) return Promise.resolve({ success: true, activeBreakersCount: 0, circuitBreakers: {}, protectionMode: '本地防刷' });
      if (path.includes('catalog')) return Promise.resolve({ code: 0, data: { stale: false, verified: true, provider_count: 2, model_count: 5 } });
      if (path.includes('gpu-runtime')) return Promise.resolve({ code: 0, data: { state: 'vulkan_ready', installed_tiers: ['vulkan'] } });
      if (path.includes('agent-reach')) return Promise.resolve({ success: true, channels: [{ name: 'web', status: 'ok' }] });
      if (path.includes('skills/health')) return Promise.resolve({ total: 3, author: ['a'], internal: [], issues: [], trigger_overlaps: [] });
      return Promise.reject(new Error('unexpected'));
    });
    render(
      <App>
        <StatusProbesCard />
      </App>,
    );
    await waitFor(() => expect(screen.getByText('无平台熔断')).toBeTruthy());
    expect(screen.getByText('模型目录与当前版本对齐')).toBeTruthy();
    expect(screen.getByText(/Vulkan 加速库已就绪/)).toBeTruthy();
  });
});
