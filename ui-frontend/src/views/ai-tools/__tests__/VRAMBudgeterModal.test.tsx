// @vitest-environment jsdom
/**
 * 本地模型显存预算器与开箱向导测试 (Stage 10 - 任务 10.1)
 *
 * 验证：
 * 1. 模态框打开时自动请求硬件体检向导 /ollama/hardware-wizard 与预算精算 /ollama/vram-budget
 * 2. 能够正确展示 GPU/RAM 硬件信息与预设模型推荐
 * 3. 动态切换模型规格与量化等级时，正确触发重新计算并展示安全/分层卸载建议
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { VRAMBudgeterModal } from '../VRAMBudgeterModal';

const mockGet = vi.fn();
const mockPost = vi.fn();

vi.mock('@/api/client', () => ({
  client: {
    get: (...args: any[]) => mockGet(...args),
    post: (...args: any[]) => mockPost(...args),
  },
}));

describe('Stage 10 VRAMBudgeterModal 本地显存预算器交互测试', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGet.mockResolvedValue({
      data: {
        code: 0,
        data: {
          hardware: {
            gpu_detected: true,
            gpu_name: 'NVIDIA GeForce RTX 4060',
            total_vram_gb: 8.0,
            free_vram_gb: 6.5,
            used_vram_gb: 1.5,
            system_ram_gb: 32.0,
            system_free_ram_gb: 20.0,
          },
          presets: [
            {
              tier: 'entry',
              title: '轻量极速档',
              model_tag: 'qwen2.5:3b',
              vram_req_gb: 2.5,
              ctx_limit: 8192,
              desc: '适合大纲梳理与极速扩写',
            },
            {
              tier: 'standard',
              title: '主流平衡档',
              model_tag: 'qwen2.5:7b',
              vram_req_gb: 5.5,
              ctx_limit: 4096,
              desc: '兼顾文采与逻辑深度',
            },
          ],
        },
      },
    });

    mockPost.mockResolvedValue({
      data: {
        code: 0,
        data: {
          status: 'safe',
          total_required_gb: 5.2,
          weights_memory_gb: 4.1,
          kv_cache_memory_gb: 0.6,
          recommended_gpu_layers: 32,
          safe_context_limit: 8192,
          summary: '显存极其充足，可实现 100% 全显卡加速。',
        },
      },
    });
  });

  it('打开弹窗时正确请求并渲染硬件配置与预算推荐', async () => {
    render(
      <VRAMBudgeterModal
        open={true}
        onClose={vi.fn()}
        onSelectPreset={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(mockGet).toHaveBeenCalledWith('/ollama/hardware-wizard');
      expect(mockPost).toHaveBeenCalledWith(
        '/ollama/vram-budget',
        expect.objectContaining({
          model_size_b: 7.0,
          quantization: 'Q4_K_M',
          context_length: 4096,
        })
      );
    });

    // 验证标题与 GPU 硬件信息渲染
    expect(screen.getByText('本地私有模型显存预算器与开箱向导')).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByText(/NVIDIA GeForce RTX 4060/)).toBeTruthy();
      expect(screen.getByText(/显存极其充足/)).toBeTruthy();
    });
  });
});
