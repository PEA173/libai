// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { App as AntdApp } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import '@testing-library/jest-dom/vitest';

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
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
}

const getOllamaStatus = vi.fn();
const getVramStatus = vi.fn();
vi.mock('@/api/health', () => ({
  healthApi: {
    getOllamaStatus: (...a: unknown[]) => getOllamaStatus(...a),
    getVramStatus: (...a: unknown[]) => getVramStatus(...a),
    startOllamaService: vi.fn(),
    testOllamaModel: vi.fn(),
    unloadOllamaModel: vi.fn(),
  },
}));

import { OllamaStatusDetail, formatVramLine, localModelViewState } from '../OllamaStatusPopover';
import { useSettingsStore } from '@/stores/useSettingsStore';

const vram = {
  gpu_name: 'NVIDIA GeForce GTX 1060', total_vram_gb: 6.0, used_vram_gb: 0.1,
  free_vram_gb: 5.9, effective_free_vram_gb: 4.4, level: 'high', color: '', text: '显存充裕 (模型可用上限 4.4GB)',
};

beforeEach(() => {
  getOllamaStatus.mockReset();
  getVramStatus.mockReset().mockResolvedValue({ data: vram });
  useSettingsStore.setState({
    currentModelId: 'cloud-1',
    models: [{ id: 'cloud-1', name: '云端模型', provider: 'agnes', model: 'agnes', maxTokens: 4096, temperature: 0.7, capabilities: ['chat'] }] as never,
  });
});

const renderDetail = (props = {}) => render(
  <MemoryRouter>
    <AntdApp>
      <OllamaStatusDetail onBack={vi.fn()} onClose={vi.fn()} {...props} />
    </AntdApp>
  </MemoryRouter>,
);

describe('本地模型同层视图：真状态 + 显存一行', () => {
  it('0 模型：未安装 + 一句 + 去下载，显存一行无百分比重复，无大卡', async () => {
    getOllamaStatus.mockResolvedValue({ data: { is_running: true, is_embedded: true, models: [], running_models: [], model_count: 0 } });
    renderDetail();
    expect(await screen.findByText('未安装本地模型')).toBeInTheDocument();
    expect(screen.getByText(/还没有安装本地模型，云端模型不受影响/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /去下载本地模型/ })).toBeInTheDocument();
    expect(screen.getByText('GTX 1060 · 显存 6.0GB，空闲 5.9GB · 可跑约 4.4GB 内模型')).toBeInTheDocument();
    const body = document.body.textContent || '';
    expect(body).not.toMatch(/已就绪|本地模型（运行中）|已安装模型 \(0\)|当前无常驻模型|2%/);
    expect(body).not.toContain('显存已用');
  });

  it('有模型未加载：已安装未加载 + 列表 + 无驻留一句', async () => {
    getOllamaStatus.mockResolvedValue({ data: { is_running: true, models: ['qwen3-8b', 'llama-3b'], running_models: [], model_count: 2 } });
    renderDetail();
    expect(await screen.findByText(/已安装未加载（2 个模型/)).toBeInTheDocument();
    expect(screen.getByText('qwen3-8b')).toBeInTheDocument();
    expect(screen.getByText(/当前无模型载入显存/)).toBeInTheDocument();
    expect(screen.getByText('当前模型')).toBeInTheDocument();
  });

  it('真驻留：运行中 + 释放显存入口；返回走同层回调', async () => {
    getOllamaStatus.mockResolvedValue({ data: { is_running: true, models: ['qwen3-8b'], running_models: ['qwen3-8b'], model_count: 1 } });
    getVramStatus.mockResolvedValue({ data: { ...vram, model_name: 'qwen3-8b', model_vram_gb: 4.9, free_vram_gb: 1.0, effective_free_vram_gb: 0.8 } });
    const onBack = vi.fn();
    renderDetail({ onBack });
    expect(await screen.findByText('本地模型运行中：qwen3-8b')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /释放显存/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /返回状态详情/ }));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it('纯函数五态与显存行', () => {
    expect(localModelViewState({ isOnline: true, installedCount: 0, residentModel: null }).state).toBe('no_model');
    expect(localModelViewState({ isOnline: false, installedCount: 2, residentModel: null }).state).toBe('engine_not_running');
    expect(localModelViewState({ isOnline: true, installedCount: 1, residentModel: null, starting: true }).state).toBe('loading');
    expect(formatVramLine(null)).toMatch(/CPU/);
    expect(formatVramLine(vram as never)).toBe('GTX 1060 · 显存 6.0GB，空闲 5.9GB · 可跑约 4.4GB 内模型');
  });
});
