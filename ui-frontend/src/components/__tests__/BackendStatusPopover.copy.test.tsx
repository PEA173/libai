// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App as AntdApp } from 'antd';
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
  (window as any).ResizeObserver = class {
    observe() {} unobserve() {} disconnect() {}
  };
}

const getStatus = vi.fn();
vi.mock('@/api/health', () => ({
  healthApi: {
    getStatus: (...args: unknown[]) => getStatus(...args),
  },
}));

import { BackendStatusDetail, localModelTruth } from '../BackendStatusPopover';
import { useConnectionStore } from '@/stores/useConnectionStore';

const baseData = {
  app_db: { exists: true, size_mb: 3.55, tables: Array.from({ length: 186 }, (_, i) => `t${i}`) },
  crawler_db: { exists: true, size_mb: 12 },
  redis: { status: 'disconnected' },
  cache: { mode: 'in_process', state: 'in_process', label: '进程内缓存（正常）', summary: '进程内缓存可用', level: 'ok', is_problem: false, explicit_external: false },
  disk: { free_gb: 123.4, total_gb: 500 },
};

beforeEach(() => {
  getStatus.mockReset();
  useConnectionStore.setState({ cloudStatus: 'connected' as never });
});

describe('状态详情：本地模型真状态 + 黑话折叠', () => {
  it('0 模型引擎空转：报未安装本地模型，不报运行中/已就绪，黑话只在高级折叠里', async () => {
    getStatus.mockResolvedValue({
      data: {
        ...baseData,
        local_engine: {
          state: 'running', label: '本地模型引擎运行中', summary: '未安装本地模型（云端正常）',
          level: 'ok', is_problem: false, wanted: false, downloaded_count: 0,
          model_state: 'no_model', model_label: '未安装本地模型', model_tone: 'neutral',
          installed_count: 0, loaded_count: 0, loaded_models: [],
        },
      },
    });
    const onOpenLocal = vi.fn();
    render(
      <AntdApp>
        <BackendStatusDetail onOpenLocal={onOpenLocal} onOpenHealth={vi.fn()} />
      </AntdApp>,
    );
    expect(await screen.findByText('未安装本地模型')).toBeInTheDocument();
    expect(screen.getByText('123.4 GB')).toBeInTheDocument();
    // 高级折叠默认收起，黑话不在展开面
    const details = document.querySelector('[data-status-advanced="true"]') as HTMLDetailsElement;
    expect(details).not.toBeNull();
    expect(details.open).toBe(false);
    expect(details.textContent).toContain('通信架构');
    expect(details.textContent).toContain('创作核心库');
    expect(details.textContent).toContain('缓存服务');
    expect(details.textContent).toContain('进程内缓存（正常）');
    // 展开面（折叠外）不出现就绪/运行中冒充
    const localRow = document.querySelector('[data-status-id="status.connection.local"]');
    expect(localRow?.textContent).not.toMatch(/已就绪|运行中/);
    // 点本地模型行走同层切换回调，不自己弹第二层
    fireEvent.click(localRow!);
    expect(onOpenLocal).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).not.toMatch(/Redis|SQLite/i);
  });

  it('已安装未加载中性、真驻留才运行中', async () => {
    getStatus.mockResolvedValue({
      data: {
        ...baseData,
        local_engine: {
          state: 'running', label: '本地模型引擎运行中', summary: '已安装未加载（2 个模型，调用时自动载入）',
          level: 'ok', is_problem: false, wanted: true, downloaded_count: 2,
          model_state: 'installed_not_loaded', model_label: '已安装未加载（2 个模型，调用时自动载入）',
          model_tone: 'neutral', installed_count: 2, loaded_count: 0, loaded_models: [],
        },
      },
    });
    render(<AntdApp><BackendStatusDetail onOpenLocal={vi.fn()} /></AntdApp>);
    expect(await screen.findByText(/已安装未加载/)).toBeInTheDocument();
    await waitFor(() => expect(getStatus).toHaveBeenCalled());
  });

  it('旧后端无 model_label 时回退也不说谎：0 下载=未安装，有下载=已安装未加载', () => {
    const mk = (downloaded: number) => ({
      ...baseData,
      local_engine: {
        state: 'running', label: '本地模型引擎运行中', summary: '', level: 'ok',
        is_problem: false, wanted: false, downloaded_count: downloaded,
      },
    }) as never;
    expect(localModelTruth(mk(0))).toEqual({ label: '未安装本地模型', tone: 'neutral', state: 'no_model' });
    expect(localModelTruth(mk(3))?.tone).toBe('neutral');
    expect(localModelTruth(mk(3))?.label).toMatch(/已安装未加载/);
  });
});
