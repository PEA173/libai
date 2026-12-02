// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import React from 'react';

const getMock = vi.fn();
const postMock = vi.fn();

vi.mock('@/api/client', () => ({
  default: {
    get: (...args: any[]) => getMock(...args),
    post: (...args: any[]) => postMock(...args),
  },
}));

/** 供应商目录（T-195 之后前端无本地表）：只把"目录接口"换成固定快照，组件与断言一律不动 */
const catalogMock = vi.fn();
vi.mock('@/api/providers', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, fetchProviderCatalog: (...args: any[]) => catalogMock(...args) };
});

import { ModelManagerModal } from '../ModelManagerModal';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { catalogSnapshot } from '@/test/providerCatalogMock';

// antd 依赖的浏览器 API 在 jsdom 中缺失，按项目既有组件测试约定 mock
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

/** 供应商目录来自后端（T-195 之后前端无本地表）：等这一次异步请求真正落地再操作组件，
 *  否则目录晚一步返回会把 tab / 折叠态 / 提供商重设掉（本地表时代这些值是同步的，不需要等）。 */
const settleCatalog = async () => {
  await act(async () => {
    await new Promise<void>(resolve => setTimeout(resolve, 0));
  });
};

const renderModal = async (props: Partial<React.ComponentProps<typeof ModelManagerModal>> = {}) => {
  const view = render(
    <ModelManagerModal
      open
      onClose={() => {}}
      initialProvider="openai"
      {...props}
    />,
  );
  await settleCatalog();
  return view;
};

beforeEach(() => {
  getMock.mockReset();
  postMock.mockReset();
  catalogMock.mockReset();
  // 默认：目录可用（老断言都是"目录里能选中 openai"这一前提下成立的）
  catalogMock.mockImplementation(async () => catalogSnapshot());
  useSettingsStore.setState({
    models: [],
    addModel: vi.fn(async () => {}),
    updateModel: vi.fn(async () => {}),
  } as never);
  // 默认：环境变量未设置
  getMock.mockImplementation(async () => ({ code: 0, env_name: 'OPENAI_API_KEY', present: false }));
});

describe('T-112 模型管理弹窗：默认简洁（折叠态只留 tab/说明/提供商/密钥）', () => {
  it('默认收起「自定义设置」，高级字段一个都不渲染', async () => {
    await renderModal();

    expect(screen.getByText('第三方模型提供商')).toBeInTheDocument();
    expect(screen.getByText('自定义模型 API')).toBeInTheDocument();
    expect(screen.getByText('从目录中选择提供商，填入其 API 密钥即可使用。')).toBeInTheDocument();
    expect(await screen.findByTestId('mm-apikey')).toBeInTheDocument();

    // 折叠态不该出现的东西
    expect(screen.queryByTestId('mm-baseurl')).toBeNull();
    expect(screen.queryByTestId('mm-model-dir')).toBeNull();
    expect(screen.queryByTestId('mm-fetch')).toBeNull();
    expect(screen.queryByTestId('mm-add-model')).toBeNull();
    expect(screen.queryByText('获取可用模型')).toBeNull();
    expect(screen.queryByText('添加模型')).toBeNull();
    expect(screen.queryByText('恢复默认')).toBeNull();
    expect(screen.queryByText(/模型目录/)).toBeNull();
  });

  it('展开「自定义设置」后才出现地址与模型目录', async () => {
    await renderModal();
    fireEvent.click(screen.getByTestId('mm-advanced-toggle'));

    expect(await screen.findByTestId('mm-baseurl')).toBeInTheDocument();
    expect(screen.getByTestId('mm-model-dir')).toBeInTheDocument();
    expect(screen.getByText('获取可用模型')).toBeInTheDocument();
    expect(screen.getByText('添加模型')).toBeInTheDocument();
  });
});

describe('T-112 密钥框：留空使用环境认证（变量名来自后端真源）', () => {
  it('placeholder 含「留空使用环境认证（OPENAI_API_KEY）」', async () => {
    await renderModal();
    const input = await screen.findByPlaceholderText('留空使用环境认证（OPENAI_API_KEY）');
    expect(input).toBeInTheDocument();
    // 变量名来自端点探测结果，不是前端写死的
    expect(getMock).toHaveBeenCalledWith(
      '/ai/model-config/env-key-status',
      expect.objectContaining({ params: { provider: 'openai' } }),
    );
  });

  it('present=true 与 present=false 的提示文案不同，且都带真实变量名', async () => {
    getMock.mockImplementation(async () => ({ code: 0, env_name: 'OPENAI_API_KEY', present: true }));
    const on = await renderModal();
    expect(await screen.findByText('已检测到环境变量 OPENAI_API_KEY')).toBeInTheDocument();
    expect(screen.queryByText(/未检测到环境变量/)).toBeNull();
    on.unmount();

    getMock.mockImplementation(async () => ({ code: 0, env_name: 'OPENAI_API_KEY', present: false }));
    await renderModal();
    expect(await screen.findByText('未检测到环境变量，请填写 API 密钥，或设置环境变量 OPENAI_API_KEY')).toBeInTheDocument();
    expect(screen.queryByText(/已检测到环境变量/)).toBeNull();
  });

  it('变量名换成 MIMO_API_KEY 时文案随之变化（证明不是硬编码）', async () => {
    getMock.mockImplementation(async () => ({ code: 0, env_name: 'MIMO_API_KEY', present: false }));
    await renderModal({ initialProvider: undefined });
    fireEvent.click(await screen.findByText('自定义模型 API'));
    expect(await screen.findByTestId('mm-custom-apikey')).toBeInTheDocument();
    expect(await screen.findByText('未检测到环境变量，请填写 API 密钥，或设置环境变量 MIMO_API_KEY')).toBeInTheDocument();
  });
});

describe('T-112 获取可用模型 → 先进选择框，勾选后落进模型目录（T-124 收口）', () => {
  it('点「获取可用模型」只弹选择框；勾选并确认后才追加模型行', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (url === '/ai/models/fetch-remote') {
        return { code: 0, data: { models: [{ id: 'gp-4o' }, { id: 'gp-4o-mini' }] } };
      }
      return { code: 0 };
    });

    await renderModal();
    fireEvent.click(screen.getByTestId('mm-advanced-toggle'));
    const beforeLabel = screen.getByText(/^模型目录（\d+）$/).textContent || '';
    const before = Number(beforeLabel.replace(/[^0-9]/g, ''));
    fireEvent.click(await screen.findByText('获取可用模型'));

    // 拉回来只弹「选择要添加的模型」，模型目录条数不变
    expect(await screen.findByText('选择要添加的模型')).toBeInTheDocument();
    const pickerRows = screen.getAllByTestId('mm-picker-row');
    // T-457：目录里已有的行也留在候选里并标「已添加」⇒ 2 条新候选 + 4 条目录行 = 6
    expect(pickerRows.length).toBe(6);
    expect(pickerRows.filter(r => r.getAttribute('data-added') !== 'true').length).toBe(2);
    expect(screen.getByText(`模型目录（${before}）`)).toBeInTheDocument();
    expect(postMock).toHaveBeenCalledWith('/ai/models/fetch-remote', expect.objectContaining({ provider: 'openai' }));

    // 全选 + 添加所选 → 目录追加这 2 条
    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    fireEvent.click(screen.getByTestId('mm-picker-add'));
    await waitFor(() => expect(screen.getByText(`模型目录（${before + 2}）`)).toBeInTheDocument());
    expect(screen.getAllByDisplayValue('gp-4o').length).toBeGreaterThan(0);
    expect(screen.getAllByDisplayValue('gp-4o-mini').length).toBeGreaterThan(0);

    fireEvent.click(screen.getByTestId('mm-add-model'));
    await waitFor(() => expect(screen.getByText(`模型目录（${before + 3}）`)).toBeInTheDocument());
  });
});

/** 下拉里此刻渲染出来的选项文字（antd Select 把选项渲在自己的 portal 里） */
const optionTitles = () =>
  Array.from(document.querySelectorAll('.ant-select-item-option')).map(el => el.getAttribute('title') || '');

describe('T-195 供应商目录只吃后端（本地表已删，不许兜底）', () => {
  it('目录接口失败 → 中性提示，且一个本地供应商都不出现', async () => {
    catalogMock.mockImplementation(async () => {
      throw new Error('GET /api/ai/providers 500 internal trace');
    });
    await renderModal();

    const hint = await screen.findByTestId('mm-provider-error');
    expect(hint.textContent).toContain('暂时读取不到供应商列表');
    // 中性：不回显端点名/状态码/内部细节
    expect(document.body.textContent).not.toContain('/api/ai/providers');
    expect(document.body.textContent).not.toContain('internal trace');

    // 失败即空：下拉被禁用，且没有任何供应商漏出来（本地表已删，绝不悄悄回退）
    const combobox = screen.getByRole('combobox');
    expect(combobox).toBeDisabled();
    fireEvent.mouseDown(combobox);
    expect(optionTitles()).toEqual([]);
    ['OpenAI', 'DeepSeek', 'NVIDIA NIM', 'Agnes AI', 'Ollama (本地)', '自定义 OpenAI 兼容']
      .forEach(name => expect(screen.queryByTitle(name)).toBeNull());
  });

  it('目录只返回 2 家 → 下拉也只有这 2 家（不补齐本地表）', async () => {
    catalogMock.mockImplementation(async () => catalogSnapshot(['openai', 'deepseek']));
    await renderModal();

    await screen.findByTestId('mm-apikey');
    const combobox = screen.getByRole('combobox');
    fireEvent.mouseDown(combobox);
    await waitFor(() => expect(optionTitles()).toHaveLength(2));
    expect(optionTitles()).toEqual(['OpenAI', 'DeepSeek']);
    // 目录这次没返回的，一律不出现
    ['NVIDIA NIM', 'Agnes AI', 'Ollama (本地)', '自定义 OpenAI 兼容']
      .forEach(name => expect(screen.queryByTitle(name)).toBeNull());
  });
});
