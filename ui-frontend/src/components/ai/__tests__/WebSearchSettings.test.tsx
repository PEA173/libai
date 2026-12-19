// @vitest-environment jsdom
/**
 * 设置页「联网检索」区块：只三项（开关 / 搜索引擎 / 结果条数上限），
 * 并且**不许**再出现服务地址、密钥、厂商文档外链（用户裁定 T-162）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, waitFor, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';

vi.mock('@/api/client', () => ({
  default: { get: vi.fn(), post: vi.fn() },
}));

import client from '@/api/client';
import { WebSearchSettings } from '../WebSearchSettings';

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

const mockGet = client.get as unknown as ReturnType<typeof vi.fn>;
const mockPost = client.post as unknown as ReturnType<typeof vi.fn>;

function renderBlock() {
  return render(
    <App>
      <WebSearchSettings />
    </App>,
  );
}

beforeEach(() => {
  mockGet.mockReset();
  mockPost.mockReset();
  mockGet.mockResolvedValue({ success: true, data: { enabled: true, engine: 'baidu', max_results: 8 } });
  mockPost.mockResolvedValue({ success: true, data: { enabled: true, engine: 'baidu', max_results: 8 } });
});

describe('联网检索设置：三项齐全', () => {
  it('渲染开关 / 搜索引擎 / 结果条数上限，并从后端读回已存的值', async () => {
    const { container } = renderBlock();

    await waitFor(() => expect(mockGet).toHaveBeenCalledWith('/settings/web-search'));

    // 三项都由 antd 组件真实渲染出来（DOM 断言）
    expect(container.querySelectorAll('.ant-switch')).toHaveLength(1);
    expect(container.querySelectorAll('.ant-select')).toHaveLength(1);
    expect(container.querySelectorAll('.ant-input-number input')).toHaveLength(1);
    expect(container.querySelectorAll('button.ant-btn')).toHaveLength(0); // 即时保存，无保存按钮

    // 回填：引擎=百度（选项文案是人话），条数=8，开关=开
    await waitFor(() => expect(container.textContent).toContain('百度'));
    await waitFor(() =>
      expect((container.querySelector('.ant-input-number input') as HTMLInputElement).value).toBe('8'),
    );
    expect(container.querySelector('.ant-switch')?.getAttribute('aria-checked')).toBe('true');
  });

  it('切开关即时保存：只提交三项（开关 / 引擎 / 条数）', async () => {
    const { container } = renderBlock();
    await waitFor(() => expect(mockGet).toHaveBeenCalled());

    fireEvent.click(container.querySelector('.ant-switch') as HTMLElement);

    await waitFor(() => expect(mockPost).toHaveBeenCalledTimes(1));
    const [url, body] = mockPost.mock.calls[0];
    expect(url).toBe('/settings/web-search');
    expect(Object.keys(body as object).sort()).toEqual(['enabled', 'engine', 'max_results']);
    expect((body as { enabled: boolean }).enabled).toBe(false);
    expect((body as { engine: string }).engine).toBe('baidu');
    expect((body as { max_results: number }).max_results).toBe(8);
  });
});

describe('联网检索设置：不许出现"申请搜索服务"那套东西', () => {
  it('页面里没有服务地址 / 密钥 / 外部文档链接', async () => {
    const { container } = renderBlock();
    await waitFor(() => expect(mockGet).toHaveBeenCalled());

    const text = container.textContent || '';
    for (const banned of ['服务地址', '密钥', 'API Key', 'api_key', '端点', 'DeepSeek', 'deepseek']) {
      expect(text).not.toContain(banned);
    }
    expect(container.querySelectorAll('a[href]')).toHaveLength(0);
    const inputs = Array.from(container.querySelectorAll('input'));
    for (const input of inputs) {
      expect(input.getAttribute('placeholder') || '').not.toMatch(/地址|密钥|Key/i);
    }
    // 联网检索三项之外，文本框只允许出现在折叠的「高级」里（对话连接方式）
    for (const el of Array.from(container.querySelectorAll('input[type="text"], textarea'))) {
      expect(el.closest('details') ?? el.closest('.ant-select')).not.toBeNull();
    }
  });
});
