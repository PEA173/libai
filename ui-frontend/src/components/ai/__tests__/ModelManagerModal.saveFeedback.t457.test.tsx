// @vitest-environment jsdom
/**
 * T-457 a/b/c：保存必须「要么存上、要么说清」。
 *
 * 现场（真机 + isolated 8109 取证）：
 *   · 点「保存」时若没有任何 dirty 标记 ⇒ 一个写请求都不发、关窗、且回执是 antd v6 的静态
 *     message —— 实测渲染在视口上方（y≈-55px），DOM 有、用户看不见 ⇒「点了没反应」；
 *   · 被 D3 缩水防线拦下时后端回 500「服务器内部错误」，前端只把状态码贴出来。
 *
 * 本文件钉三件事：
 *   a. 点保存立刻进「正在保存…」→ 成功回执 + 数据刷新 + 关窗（3 断言）；
 *   b. 400/500 ⇒ 弹窗不关、中性文案（不含 URL / 状态码 / 堆栈 / 上游原文）；
 *   c. 409 config_shrink_refused ⇒ 说清「会被阻止」的原因（参数化 1 例）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';

const getMock = vi.fn();
const postMock = vi.fn();

vi.mock('@/api/client', () => ({
  default: {
    get: (...args: any[]) => getMock(...args),
    post: (...args: any[]) => postMock(...args),
  },
}));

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

/** 已连接的一个 Gemini 模型：保存时它是「已有行」，改名字就产生 rowPatch */
const SAVED = {
  id: 'cfg-1',
  provider: 'google',
  model: 'gemini-2.5-flash',
  name: 'gemini-2.5-flash',
  baseUrl: 'https://generativelanguage.googleapis.com/v1beta',
};

const fetchMock = vi.fn();
const fetchModelsSpy = vi.fn(async () => {});

const renderModal = async (onClose = vi.fn()) => {
  const view = render(
    // 生产环境永远在 <App> 里（App.tsx:105 <AntdApp>）：回执走上下文 message，才渲染在视口内
    <App>
      <ModelManagerModal open onClose={onClose} initialProvider="google" />
    </App>,
  );
  await act(async () => { await new Promise<void>(resolve => setTimeout(resolve, 0)); });
  // 展开自定义设置：模型目录与密钥池都在里面
  fireEvent.click(screen.getByTestId('mm-advanced-toggle'));
  return { view, onClose };
};

/** 改一个已保存模型行的显示名 ⇒ rowIsDirty ⇒ 会发 PUT */
const makeDirty = () => {
  const nameInputs = screen.getAllByTestId('mm-row-name') as HTMLInputElement[];
  fireEvent.change(nameInputs[0], { target: { value: 'gemini-2.5-flash（改名）' } });
};

const bodyText = () => document.body.textContent || '';

const putCalls = () => fetchMock.mock.calls.filter(
  c => String(c[0]).includes('/ai/model-config') && (c[1] as any)?.method === 'PUT',
);

const jsonResponse = (status: number, payload: unknown) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => payload,
});

beforeEach(() => {
  getMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).includes('env-key-status')) return { code: 0, env_name: 'GOOGLE_API_KEY', present: true };
    return { code: 0, data: [] };
  });
  postMock.mockReset().mockImplementation(async () => ({ code: 0 }));
  catalogMock.mockReset();
  catalogMock.mockImplementation(async () => catalogSnapshot());
  fetchMock.mockReset();
  fetchModelsSpy.mockClear();
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  useSettingsStore.setState({
    models: [SAVED],
    addModel: vi.fn(async () => {}),
    updateModel: vi.fn(async () => {}),
    fetchModels: fetchModelsSpy,
  } as never);
});

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('T-457 a. 保存成功：正在保存… → 中性回执 → 数据刷新 → 关窗', () => {
  it('点保存立刻显示「正在保存…」；成功后回执「已保存」、重新拉配置、关窗', async () => {
    let release: (v: unknown) => void = () => {};
    fetchMock.mockImplementation(() => new Promise(resolve => { release = resolve; }));

    const { onClose } = await renderModal();
    makeDirty();
    fireEvent.click(screen.getByTestId('mm-save'));

    // 1) 点下去立刻有「正在保存…」——不许点了没反应
    await waitFor(() => expect(screen.getByTestId('mm-save').textContent).toContain('正在保存…'));

    // 2) 放行：成功回执 + 刷新 + 关窗
    await act(async () => { release(jsonResponse(200, { code: 0 })); });
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(bodyText()).toContain('已保存');
    expect(fetchModelsSpy).toHaveBeenCalled();
    // 请求确实打到了保存接口（不是"什么都没发却说自己存上了"）
    expect(putCalls().length).toBe(1);
  });
});

describe('T-457 b. 保存失败：弹窗不关 + 中性文案（不回显 URL / 状态码 / 堆栈 / 上游原文）', () => {
  it.each([400, 500])('HTTP %i ⇒ 留在弹窗，只说「保存没成功，请再试一次」', async (status) => {
    fetchMock.mockImplementation(async () => jsonResponse(status, {
      detail: 'upstream said: https://generativelanguage.googleapis.com/v1beta boom\n  at handler (ai.py:1)',
    }));

    const { onClose } = await renderModal();
    makeDirty();
    fireEvent.click(screen.getByTestId('mm-save'));

    await waitFor(() => expect(bodyText()).toContain('保存没成功，请再试一次'));
    // 弹窗不关：用户还得能改
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByTestId('mm-save')).toBeInTheDocument();

    const text = bodyText();
    expect(text).not.toContain('http');
    expect(text).not.toContain(String(status));
    expect(text).not.toContain('generativelanguage');
    expect(text).not.toContain('ai.py');
  });
});

describe('T-457 c. 被 D3 缩水防线拦下：说清「会被阻止」的原因', () => {
  it('409 + config_shrink_refused ⇒ 把数量摊开讲，给出下一步；弹窗不关', async () => {
    fetchMock.mockImplementation(async () => jsonResponse(409, {
      detail: {
        code: 'config_shrink_refused',
        oldModels: 9,
        newModels: 1,
      },
    }));

    const { onClose } = await renderModal();
    makeDirty();
    fireEvent.click(screen.getByTestId('mm-save'));

    await waitFor(() => expect(bodyText()).toContain('这次保存会把模型数量从 9 降到 1，已阻止'));
    expect(bodyText()).toContain('一次删一条');
    expect(onClose).not.toHaveBeenCalled();
    // 仍然不回显状态码这种内部口径
    expect(bodyText()).not.toContain('409');
  });
});

describe('T-457 附加. 一次都没改就点保存：说实话，不假装「已保存」', () => {
  it('没有改动 ⇒ 一句「没有需要保存的改动」，不发写请求也不关窗', async () => {
    const { onClose } = await renderModal();
    fireEvent.click(screen.getByTestId('mm-save'));

    await waitFor(() => expect(bodyText()).toContain('没有需要保存的改动'));
    expect(putCalls().length).toBe(0);
    expect(onClose).not.toHaveBeenCalled();
    expect(bodyText()).not.toContain('已保存');
  });
});
