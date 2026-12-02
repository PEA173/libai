// @vitest-environment jsdom
/**
 * T-371：「获取可用模型」按服务商适配 + 失败说清原因（用户截图那一层）。
 *
 * 断言四件事：
 *   a. 后端回的 data.reason（auth/unsupported/network/empty/other）各对应一句中性人话；
 *   b. 界面**不出现**上游原文 / URL / 状态码 / 堆栈（细节只进 console.warn）；
 *   c. 成功时提示「这次取到 N 个模型」，且合并进目录时**保留已有条目的自定义名称**；
 *   d. 失败时不弹选择框（不假装成功）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { message } from 'antd';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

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
import {
  MODEL_FETCH_REASON_COPY,
  modelFetchFailureCopy,
} from '@/views/ai-tools/modelFetchCopy';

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

const REMOTE = [
  { id: 'nvidia/nemotron-3.5-lightning-30b-a3b', name: 'nvidia/nemotron-3.5-lightning-30b-a3b' },
  { id: 'meta/llama-3.1-8b-instruct', name: 'meta/llama-3.1-8b-instruct' },
];

/** 已有配置：名称是用户自己起的（合并时不许被拉回来的 id 覆盖） */
const EXISTING_CFG = {
  id: 'cfg-existing',
  provider: 'nvidia',
  model: 'nvidia/nemotron-3-super-120b-a12b',
  name: '我的主力模型',
  baseUrl: 'https://integrate.api.nvidia.com/v1',
};

const renderModal = async () => {
  const view = render(<ModelManagerModal open onClose={() => {}} initialProvider="nvidia" />);
  await act(async () => {
    await new Promise<void>(resolve => setTimeout(resolve, 0));
  });
  return view;
};
const openAdvanced = () => fireEvent.click(screen.getByTestId('mm-advanced-toggle'));
const fetchRemote = async () => {
  openAdvanced();
  fireEvent.click(await screen.findByTestId('mm-fetch'));
};
const dirInputs = () => {
  const dir = screen.getByTestId('mm-model-dir');
  return Array.from(dir.querySelectorAll('input')).map(i => (i as HTMLInputElement).value);
};
const dirCount = () => {
  const label = screen.getByText(/^模型目录（\d+）$/).textContent || '';
  return Number(label.replace(/[^0-9]/g, ''));
};

beforeEach(() => {
  getMock.mockReset();
  postMock.mockReset();
  catalogMock.mockReset();
  catalogMock.mockImplementation(async () => catalogSnapshot());
  useSettingsStore.setState({
    models: [EXISTING_CFG],
    addModel: vi.fn(async () => {}),
    updateModel: vi.fn(async () => {}),
  } as never);
  getMock.mockImplementation(async () => ({ code: 0, env_name: 'NVIDIA_API_KEY', present: true }));
});

/** antd message 的自动关闭定时器会跨到 teardown 之后（React 在已拆的环境里调度）→ 每个用例后清干净 */
afterEach(() => {
  message.destroy();
});

const respondWith = (payload: any) => {
  postMock.mockImplementation(async (url: string) => {
    if (url === '/ai/models/fetch-remote') return payload;
    return { code: 0 };
  });
};

// ─────────────────────────────────────── 纯映射：reason → 一句人话
describe('T-371 映射表：五类 reason 各一句，认不出的兜底', () => {
  it('auth / unsupported / network / empty / other 与文案一一对应', () => {
    expect(modelFetchFailureCopy('auth')).toBe('这个密钥不能用，请检查是否填对');
    expect(modelFetchFailureCopy('unsupported')).toBe('这个服务商不能自动获取模型，请手动填写模型名');
    expect(modelFetchFailureCopy('network')).toBe('连接不上这个服务商，请检查网络后重试');
    expect(modelFetchFailureCopy('empty')).toBe('没有取到模型，请手动填写');
    expect(modelFetchFailureCopy('other')).toBe('获取失败，请稍后再试');
    expect(Object.keys(MODEL_FETCH_REASON_COPY).sort()).toEqual(['auth', 'empty', 'network', 'other', 'unsupported']);
  });

  it('脏值/缺省 → 兜底「获取失败，请稍后再试」，绝不把输入原样回显', () => {
    expect(modelFetchFailureCopy(undefined)).toBe('获取失败，请稍后再试');
    expect(modelFetchFailureCopy('HTTP 500 internal trace')).toBe('获取失败，请稍后再试');
    expect(modelFetchFailureCopy(null)).toBe('获取失败，请稍后再试');
  });
});

// ─────────────────────────────────────── d. 四类失败在界面上说清原因
describe('T-371 d/e. 失败原因说清楚，且不泄漏上游信息', () => {
  const cases: { reason: string; copy: string; label: string }[] = [
    { reason: 'auth', copy: '这个密钥不能用，请检查是否填对', label: '密钥无效/无权限' },
    { reason: 'unsupported', copy: '这个服务商不能自动获取模型，请手动填写模型名', label: '不支持自动获取' },
    { reason: 'network', copy: '连接不上这个服务商，请检查网络后重试', label: '网络/超时' },
    { reason: 'empty', copy: '没有取到模型，请手动填写', label: '取到 0 个' },
  ];

  cases.forEach(({ reason, copy, label }) => {
    it(`${label} → 「${copy}」，且不弹选择框`, async () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
      respondWith({ code: 1, message: 'raw upstream says no', data: { reason } });
      await renderModal();
      await fetchRemote();

      await waitFor(() => expect(document.body.textContent).toContain(copy));
      expect(screen.queryByText('选择要添加的模型')).toBeNull();
      expect(warn).toHaveBeenCalled();
      warn.mockRestore();
    });
  });

  it('界面不出现上游 URL / 原始报错 / 堆栈；细节只进 console.warn', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    respondWith({
      code: 1,
      message: 'API 返回错误: HTTP 401 - https://api.example.invalid/v1/models Traceback (most recent call last)',
      data: { reason: 'auth' },
    });
    await renderModal();
    await fetchRemote();

    await waitFor(() => expect(document.body.textContent).toContain('这个密钥不能用，请检查是否填对'));
    const text = document.body.textContent || '';
    expect(text).not.toContain('api.example.invalid');
    expect(text).not.toContain('HTTP 401');
    expect(text).not.toContain('Traceback');
    expect(text).not.toContain('请稍后再试');
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it('后端没给 reason（未知原因）→ 兜底「获取失败，请稍后再试」', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    respondWith({ code: 1, message: 'HTTP 500 - internal trace' });
    await renderModal();
    await fetchRemote();

    await waitFor(() => expect(document.body.textContent).toContain('获取失败，请稍后再试'));
    expect(document.body.textContent).not.toContain('HTTP 500');
    warn.mockRestore();
  });
});

// ─────────────────────────────────────── ③⑤ 成功：说清取到几个 + 合并保留自定义名
describe('T-371 f. 成功：提示这次取到 N 个，合并时保留已有自定义名称', () => {
  it('拉取成功后提示条数、弹选择框；勾选合并时已有行原样保留', async () => {
    respondWith({ code: 0, data: { models: REMOTE, count: REMOTE.length, adapter: 'openai' } });
    await renderModal();
    openAdvanced();
    const beforeCount = dirCount();
    const beforeRows = dirInputs();
    const firstRowBefore = { id: beforeRows[0], name: beforeRows[1] };

    fireEvent.click(await screen.findByTestId('mm-fetch'));

    await screen.findByText('选择要添加的模型');
    await waitFor(() => expect(document.body.textContent).toContain(`这次取到 ${REMOTE.length} 个模型`));
    // 拉回来只弹选择框，目录一条都不许被自动加进去
    expect(dirCount()).toBe(beforeCount);

    // 勾一个新增，合并进目录
    const rows = screen.getAllByTestId('mm-picker-row');
    const target = rows[0];
    fireEvent.click(within(target).getByRole('checkbox'));
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(dirCount()).toBe(beforeCount + 1));
    const afterRows = dirInputs();
    // 已有条目的 id 与自定义名称都还在原位，没被覆盖
    expect(afterRows[0]).toBe(firstRowBefore.id);
    expect(afterRows[1]).toBe(firstRowBefore.name);
    expect(afterRows.filter(v => v === '我的主力模型').length).toBeGreaterThan(0);
    // 新条目确实追加了
    expect(afterRows).toContain(REMOTE[0].id);
  });
});
