// @vitest-environment jsdom
/**
 * T-464 d / e：取消勾选「已添加」的模型之后，**保存时才算数**。
 *
 * 口径（用户要求）：
 *   · 取消勾选 ≠ 立刻删：只是把这一行标记成待移除，回到弹窗里等你点保存；
 *   · 点保存 ⇒ 先给一次明确确认（「将从 Google Gemini 移除 1 个模型，确定吗？」）；
 *   · 确认框点取消 ⇒ 一个请求都不发、弹窗不关、什么都不改；
 *   · 点移除 ⇒ 复用既有保存链路（模型行删掉 + 整表 PUT /api/ai/model-config），
 *     请求体里该模型行必须真的不在了（断言 payload），保存后重新拉一次配置。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act, cleanup, within } from '@testing-library/react';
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

vi.mock('@/api/providers', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, fetchProviderCatalog: async () => GOOGLE_CATALOG };
});

import { ModelManagerModal } from '../ModelManagerModal';
import { useSettingsStore } from '@/stores/useSettingsStore';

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

/** 目录里就一家（Google Gemini）：确认文案要念出这个名字，不是 'google' */
const GOOGLE_CATALOG = {
  region: 'auto',
  resolvedRegion: 'intl',
  categories: ['国外'],
  total: 1,
  cachePresent: false,
  providers: [{
    id: 'google',
    name: 'Google Gemini',
    category: '国外',
    baseUrls: { api: 'https://generativelanguage.googleapis.com/v1beta' },
    baseUrl: 'https://generativelanguage.googleapis.com/v1beta',
    requiresKey: false,
    keyEnv: 'GOOGLE_API_KEY',
    docsUrl: '',
    aliases: ['gemini'],
  }],
};

const BASE = 'https://generativelanguage.googleapis.com/v1beta';
/** 已连接的两个模型：待移除的就是 'gemini-2.5-pro'（用户截图里那个） */
const SAVED = [
  { id: 'cfg-1', provider: 'google', model: 'gemini-2.5-flash', name: 'gemini-2.5-flash', baseUrl: BASE },
  { id: 'cfg-2', provider: 'google', model: 'gemini-2.5-pro', name: 'gemini-2.5-pro', baseUrl: BASE },
];
const REMOTE = {
  models: [
    { id: 'gemini-2.5-flash', name: 'gemini-2.5-flash' },
    { id: 'gemini-2.5-pro', name: 'gemini-2.5-pro' },
    { id: 'gemini-3-flash-preview', name: 'gemini-3-flash-preview' },
  ],
};
const CONFIRM_TEXT = '将从 Google Gemini 移除 1 个模型，确定吗？';

const fetchMock = vi.fn();
const fetchModelsSpy = vi.fn(async () => {});

const putCalls = () => fetchMock.mock.calls.filter(
  c => String(c[0]).includes('/ai/model-config') && (c[1] as any)?.method === 'PUT',
);

const jsonResponse = (status: number, payload: unknown) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => payload,
});

const renderModal = async (onClose = vi.fn()) => {
  render(
    // 生产环境永远在 <App> 里（App.tsx:105 <AntdApp>）：确认框与回执才渲染在视口内
    <App>
      <ModelManagerModal open onClose={onClose} initialProvider="google" />
    </App>,
  );
  await act(async () => { await new Promise<void>(resolve => setTimeout(resolve, 0)); });
  fireEvent.click(screen.getByTestId('mm-advanced-toggle'));
  return { onClose };
};

const pickerRow = (id: string) => {
  const row = screen.getAllByTestId('mm-picker-row').find(r => r.getAttribute('data-model-id') === id);
  if (!row) throw new Error('候选里没有这一行: ' + id);
  return row;
};

/** 拉一次候选 + 取消勾选 gemini-2.5-pro + 确认（= 标记待移除，回到主弹窗） */
const markRemoved = async () => {
  fireEvent.click(screen.getByTestId('mm-fetch'));
  await screen.findByText('选择要添加的模型');
  await waitFor(() => expect(screen.getAllByTestId('mm-picker-row').length).toBe(3));

  fireEvent.click(within(pickerRow('gemini-2.5-pro')).getByRole('checkbox'));
  expect(pickerRow('gemini-2.5-pro').getAttribute('data-removed')).toBe('true');
  expect(screen.getByTestId('mm-picker-add').textContent).toBe('保存更改（移除 1）');

  fireEvent.click(screen.getByTestId('mm-picker-add'));
};

/**
 * 确认框标题：antd v6 把同一句标题渲染成两个节点（可见标题 + 无障碍标签），
 * 所以这里按「找到第一个」取，不用 findByText（它会因为多个匹配报错）。
 */
const confirmTitle = async () => {
  const els = await screen.findAllByText(CONFIRM_TEXT);
  return els[0];
};

/** 确认框里的按钮：从标题往上找到那一个 modal，避免和主弹窗的「取消」混淆 */
const confirmBox = async () => {
  const title = await confirmTitle();
  const root = (title.closest('.ant-modal-content')
    || title.closest('.ant-modal')
    || document.body) as HTMLElement;
  return within(root);
};

beforeEach(() => {
  getMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).includes('env-key-status')) return { code: 0, env_name: 'GOOGLE_API_KEY', present: true };
    return { code: 0, data: [] };
  });
  postMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url) === '/ai/models/fetch-remote') return { code: 0, data: REMOTE };
    return { code: 0 };
  });
  fetchMock.mockReset().mockImplementation(async () => jsonResponse(200, { code: 0 }));
  fetchModelsSpy.mockClear();
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  useSettingsStore.setState({
    models: SAVED,
    addModel: vi.fn(async () => {}),
    updateModel: vi.fn(async () => {}),
    fetchModels: fetchModelsSpy,
  } as never);
});

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe('T-464 d. 保存前先确认：文案含提供商名与数量；取消 ⇒ 一个请求都不发', () => {
  it('取消勾选已添加项 ⇒ 回主弹窗；点保存弹出「将从 Google Gemini 移除 1 个模型，确定吗？」', async () => {
    const { onClose } = await renderModal();
    await markRemoved();

    // 标记待移除只改了界面：还没写任何东西
    expect(putCalls().length).toBe(0);
    expect(screen.getAllByTestId('mm-model-row').length).toBe(1);

    fireEvent.click(screen.getByTestId('mm-save'));

    expect(await confirmTitle()).toBeInTheDocument();
    // 确认框正文把「点/不点」的后果讲清
    expect(document.body.textContent || '').toContain('点确定后才会移除；点取消不会有任何改动。');
    // 还没确认 ⇒ 一个 PUT 都不许发
    expect(putCalls().length).toBe(0);
    expect(onClose).not.toHaveBeenCalled();
  });

  it('确认框里点「取消」⇒ 不发 PUT、不关窗、什么都不改', async () => {
    const { onClose } = await renderModal();
    await markRemoved();

    fireEvent.click(screen.getByTestId('mm-save'));
    const box = await confirmBox();
    // antd 给两个汉字之间插了空格（「取 消」），按正则可变空白匹配
    fireEvent.click(box.getByRole('button', { name: /取\s*消/ }));

    // antd 关掉的确认框会留在 DOM 里（只是收起来），所以这里盯「写没写盘」而不是「文本还在不在」
    await waitFor(() => expect(screen.getByTestId('mm-save')).toBeInTheDocument());
    expect(putCalls().length).toBe(0);
    expect(onClose).not.toHaveBeenCalled();
    // 待移除还挂在界面上（用户随时可以再来一次），但一条配置都没被改
    expect(screen.getAllByTestId('mm-model-row').length).toBe(1);
  });
});

describe('T-464 e. 确认之后才提交：PUT 请求体里该模型行被真正移除', () => {
  it('点「移除」⇒ PUT /api/ai/model-config 的 models 里不再有 gemini-2.5-pro，并刷新配置 + 关窗', async () => {
    const { onClose } = await renderModal();
    await markRemoved();

    fireEvent.click(screen.getByTestId('mm-save'));
    const box = await confirmBox();
    fireEvent.click(box.getByRole('button', { name: /移\s*除/ }));

    await waitFor(() => expect(putCalls().length).toBe(1));

    const body = JSON.parse(String((putCalls()[0][1] as any).body));
    const rows = body.models as Array<Record<string, unknown>>;
    // 该模型行被真正移除（不是只在界面上消失）
    expect(rows.map(r => r.modelId)).toEqual(['gemini-2.5-flash']);
    expect(rows.map(r => r.id)).toEqual(['cfg-1']);
    expect(rows.map(r => r.modelId)).not.toContain('gemini-2.5-pro');
    // 保存成功后重新拉一次配置（界面上的值 = 磁盘上的值）
    await waitFor(() => expect(fetchModelsSpy).toHaveBeenCalled());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it('只勾选新模型、没有移除 ⇒ 不弹确认框，照旧直接保存', async () => {
    const { onClose } = await renderModal();
    fireEvent.click(screen.getByTestId('mm-fetch'));
    await screen.findByText('选择要添加的模型');
    await waitFor(() => expect(screen.getAllByTestId('mm-picker-row').length).toBe(3));

    fireEvent.click(within(pickerRow('gemini-3-flash-preview')).getByRole('checkbox'));
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    fireEvent.click(screen.getByTestId('mm-save'));

    // 没有移除 ⇒ 一句话都不问，直接走既有保存链路（新增项由 addModel 落库）
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(screen.queryAllByText(/移除 \d+ 个模型，确定吗/).length).toBe(0);
    expect(putCalls().length).toBe(0);
  });
});
