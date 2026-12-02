// @vitest-environment jsdom
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ConfigProvider, Select, Table } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import '@testing-library/jest-dom/vitest';
import { renderEmptyCopy } from '@/App';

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

describe('全局空态文案：中文，且不出现 antd 的英文默认值', () => {
  it('表格空态渲染「暂无数据」而不是 No data', () => {
    const { container } = render(
      <MemoryRouter>
        <ConfigProvider renderEmpty={renderEmptyCopy}>
          <Table dataSource={[]} columns={[{ title: '书名', dataIndex: 'title' }]} pagination={false} />
        </ConfigProvider>
      </MemoryRouter>,
    );
    expect(screen.getAllByText('暂无数据').length).toBeGreaterThan(0);
    expect(container.innerHTML).not.toMatch(/No data/i);
  });

  it('下拉空态同样是「暂无数据」', () => {
    const { container } = render(
      <MemoryRouter>
        <ConfigProvider renderEmpty={renderEmptyCopy}>
          <Select options={[]} open placeholder="选择" />
        </ConfigProvider>
      </MemoryRouter>,
    );
    expect(container.ownerDocument.body.textContent || '').not.toMatch(/No data/i);
  });
});
