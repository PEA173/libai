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

import { BackendStatusPopover } from '../BackendStatusPopover';
import { useConnectionStore } from '@/stores/useConnectionStore';

beforeEach(() => {
  getStatus.mockReset().mockResolvedValue({
    data: {
      app_db: { exists: true, size_mb: 12, tables: ['novels'] },
      crawler_db: { exists: false },
      redis: { status: 'disconnected' },
      disk: { free_gb: 100, total_gb: 500 },
    },
  });
  useConnectionStore.setState({ cloudStatus: 'connected' as never });
});

describe('后端状态气泡：不出现基础设施品牌名', () => {
  it('缓存状态只说「缓存服务 / 本地缓存」，不出现 Redis、SQLite', async () => {
    render(
      <AntdApp>
        <BackendStatusPopover>
          <button type="button">状态</button>
        </BackendStatusPopover>
      </AntdApp>,
    );
    fireEvent.click(screen.getByRole('button', { name: '状态' }));

    expect(await screen.findByText(/缓存服务/)).toBeInTheDocument();
    expect(await screen.findByText(/本地缓存/)).toBeInTheDocument();

    const body = document.body.textContent || '';
    expect(body).not.toMatch(/Redis/i);
    expect(body).not.toMatch(/SQLite/i);
    await waitFor(() => expect(getStatus).toHaveBeenCalled());
  });
});
