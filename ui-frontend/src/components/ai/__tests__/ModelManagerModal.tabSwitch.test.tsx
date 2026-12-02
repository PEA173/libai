// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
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

const TAB_CATALOG = '第三方模型提供商';
const TAB_CUSTOM = '自定义模型 API';

const renderModal = (props: Partial<React.ComponentProps<typeof ModelManagerModal>> = {}) =>
  render(<ModelManagerModal open onClose={() => {}} initialProvider="openai" {...props} />);

/** 供应商目录来自后端（T-195 之后前端无本地表）：下拉要有内容得先等目录落地 */
const settleCatalog = async () => {
  await act(async () => {
    await new Promise<void>(resolve => setTimeout(resolve, 0));
  });
};

/** tab 高亮必须落在 label 对应的那一项上（高亮 = 用户看到的"当前 tab"） */
const expectHighlighted = (label: string) => {
  const item = screen.getByText(label).closest('.ant-segmented-item');
  expect(item).not.toBeNull();
  expect(item!.className).toContain('ant-segmented-item-selected');
};
const expectNotHighlighted = (label: string) => {
  const item = screen.getByText(label).closest('.ant-segmented-item');
  expect(item).not.toBeNull();
  expect(item!.className).not.toContain('ant-segmented-item-selected');
};

/** 第三方目录表单：提供商下拉 + API 密钥（无自定义模型 ID） */
const expectCatalogForm = () => {
  expect(screen.getByTestId('mm-provider')).toBeInTheDocument();
  expect(screen.getByTestId('mm-apikey')).toBeInTheDocument();
  expect(screen.queryByTestId('mm-custom-models')).toBeNull();
  expect(screen.queryByTestId('mm-custom-baseurl')).toBeNull();
  expect(screen.queryByText('模型 ID（多个用逗号分隔）')).toBeNull();
};

/** 自定义 API 表单：地址 + 模型 ID + 密钥（无提供商下拉） */
const expectCustomForm = () => {
  expect(screen.getByTestId('mm-custom-baseurl')).toBeInTheDocument();
  expect(screen.getByTestId('mm-custom-models')).toBeInTheDocument();
  expect(screen.getByTestId('mm-custom-apikey')).toBeInTheDocument();
  expect(screen.queryByTestId('mm-provider')).toBeNull();
  expect(screen.queryByText('提供商')).toBeNull();
};

beforeEach(() => {
  getMock.mockReset();
  postMock.mockReset();
  catalogMock.mockReset();
  catalogMock.mockImplementation(async () => catalogSnapshot());
  useSettingsStore.setState({
    models: [],
    addModel: vi.fn(async () => {}),
    updateModel: vi.fn(async () => {}),
  } as never);
  getMock.mockImplementation(async () => ({ code: 0, env_name: 'OPENAI_API_KEY', present: false }));
});

describe('T-122 tab 与表单内容必须同步切换（回归：点 tab 只改高亮不改内容）', () => {
  it('点「自定义模型 API」：出现地址 / 模型 ID 字段，提供商下拉消失', () => {
    renderModal();
    // 初始态也必须是"高亮 = 内容"：高亮第三方 + 第三方表单
    expectHighlighted(TAB_CATALOG);
    expectNotHighlighted(TAB_CUSTOM);
    expectCatalogForm();

    fireEvent.click(screen.getByText(TAB_CUSTOM));

    expectHighlighted(TAB_CUSTOM);
    expectNotHighlighted(TAB_CATALOG);
    expectCustomForm();
  });

  it('点回「第三方模型提供商」：提供商下拉回来，模型 ID 字段消失', () => {
    renderModal();

    fireEvent.click(screen.getByText(TAB_CUSTOM));
    fireEvent.click(screen.getByText(TAB_CATALOG));

    expectHighlighted(TAB_CATALOG);
    expectNotHighlighted(TAB_CUSTOM);
    expectCatalogForm();
    expect(screen.queryByText('模型 ID（多个用逗号分隔）')).toBeNull();
  });

  it('来回切 3 次，每一次的「高亮 tab」与「渲染的表单」都一致', () => {
    renderModal();

    for (let round = 0; round < 3; round += 1) {
      fireEvent.click(screen.getByText(TAB_CUSTOM));
      expectHighlighted(TAB_CUSTOM);
      expectNotHighlighted(TAB_CATALOG);
      expectCustomForm();

      fireEvent.click(screen.getByText(TAB_CATALOG));
      expectHighlighted(TAB_CATALOG);
      expectNotHighlighted(TAB_CUSTOM);
      expectCatalogForm();
    }
  });

  it('切 tab 不残留上一个 tab 的输入（密钥 / 地址 / 模型 ID）', () => {
    renderModal();

    // 第三方 tab：填一段密钥 + 展开自定义设置填一个地址
    fireEvent.change(screen.getByTestId('mm-apikey'), { target: { value: 'sk-catalog-secret' } });
    fireEvent.click(screen.getByTestId('mm-advanced-toggle'));
    fireEvent.change(screen.getByTestId('mm-baseurl'), { target: { value: 'https://catalog.example.com/v1' } });

    // → 自定义 tab：内容与输入都必须是干净的
    fireEvent.click(screen.getByText(TAB_CUSTOM));
    expectCustomForm();
    expect((screen.getByTestId('mm-custom-apikey') as HTMLInputElement).value).toBe('');
    expect((screen.getByTestId('mm-custom-baseurl') as HTMLInputElement).value).toBe('');
    expect((screen.getByTestId('mm-custom-models') as HTMLInputElement).value).toBe('');
    // 上一个 tab 的密钥框已不存在（不会被带进自定义 tab 存成 custom 的密钥）
    expect(screen.queryByTestId('mm-apikey')).toBeNull();

    // 在自定义 tab 填满三个字段，再切回第三方 → 都不能带过去
    fireEvent.change(screen.getByTestId('mm-custom-apikey'), { target: { value: 'sk-custom-leak' } });
    fireEvent.change(screen.getByTestId('mm-custom-name'), { target: { value: '我的中转站' } });
    fireEvent.change(screen.getByTestId('mm-custom-baseurl'), { target: { value: 'https://leak.example.com/v1' } });
    fireEvent.change(screen.getByTestId('mm-custom-models'), { target: { value: 'gpt-4o-mini' } });

    fireEvent.click(screen.getByText(TAB_CATALOG));
    expectCatalogForm();
    expect((screen.getByTestId('mm-apikey') as HTMLInputElement).value).toBe('');
    // 折叠态：自定义设置重新收起，地址框不残留
    expect(screen.queryByTestId('mm-baseurl')).toBeNull();
    // 提供商仍是之前选中的 openai（属于目录自己的选择，不属于"被带过去的输入"）
    expect(screen.getByTestId('mm-provider')).toBeInTheDocument();

    // 再回自定义 tab：上一轮的输入已清空
    fireEvent.click(screen.getByText(TAB_CUSTOM));
    expect((screen.getByTestId('mm-custom-name') as HTMLInputElement).value).toBe('');
    expect((screen.getByTestId('mm-custom-baseurl') as HTMLInputElement).value).toBe('');
    expect((screen.getByTestId('mm-custom-models') as HTMLInputElement).value).toBe('');
    expect((screen.getByTestId('mm-custom-apikey') as HTMLInputElement).value).toBe('');
  });
});
describe('T-122 同类排查：切换提供商后不能沿用上一个提供商的密钥', () => {
  it('选好 openai 并填密钥 → 改选 DeepSeek，密钥框清空（地址/目录换成新提供商预设）', async () => {
    renderModal();
    // 下拉内容来自后端目录：先等目录落地再操作（断言一条不动）
    await settleCatalog();
    fireEvent.change(screen.getByTestId('mm-apikey'), { target: { value: 'sk-openai-secret' } });

    const combobox = screen.getByRole('combobox');
    fireEvent.mouseDown(combobox);
    fireEvent.click(combobox);
    const option = await screen.findByTitle('DeepSeek');
    fireEvent.click(option);

    expect((screen.getByTestId('mm-apikey') as HTMLInputElement).value).toBe('');
    // 目录 tab 仍然是目录 tab（切提供商不该把 tab 也换掉）
    expectHighlighted(TAB_CATALOG);
    expectCatalogForm();
  });
});
