// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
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

/** Nvidia NIM 的 id 形状（vendor/model），6 条固定 mock —— 测试不碰真接口 */
const REMOTE_IDS = [
  'nvidia/nemotron-3.5-lightning-30b-a3b',
  'nvidia/nemotron-3-super-120b-a12b',
  'meta/llama-3.1-8b-instruct',
  'mistralai/mistral-7b-instruct-v0.3',
  'google/gemma-3-12b-it',
  'deepseek-ai/deepseek-v4.1-flash',
];
const REMOTE = REMOTE_IDS.map(id => ({ id, name: id }));

/** 已有配置：目录里已有一个 nvidia 模型（用于「已添加」口径） */
const EXISTING_CFG = {
  id: 'cfg-existing',
  provider: 'nvidia',
  model: 'nvidia/nemotron-3-super-120b-a12b',
  name: 'Nemotron 3 Super',
  baseUrl: 'https://integrate.api.nvidia.com/v1',
};

/** 供应商目录来自后端（T-195 之后前端无本地表）：等这一次异步请求真正落地再操作组件，
 *  否则目录晚一步返回会把折叠态与提供商重设掉，按钮就"点了没反应"。 */
const renderModal = async () => {
  const view = render(<ModelManagerModal open onClose={() => {}} initialProvider="nvidia" />);
  await act(async () => {
    await new Promise<void>(resolve => setTimeout(resolve, 0));
  });
  return view;
};

const openAdvanced = () => fireEvent.click(screen.getByTestId('mm-advanced-toggle'));
const fetchRemote = async () => {
  fireEvent.click(await screen.findByTestId('mm-fetch'));
};
const openPicker = async () => {
  openAdvanced();
  await fetchRemote();
  await screen.findByText('选择要添加的模型');
};

const rows = () => screen.getAllByTestId('mm-picker-row');
const rowFor = (id: string) => {
  const row = rows().find(r => r.getAttribute('data-model-id') === id);
  if (!row) throw new Error(`没有这一行: ${id}`);
  return row;
};
const clickRow = (id: string) => fireEvent.click(within(rowFor(id)).getByRole('checkbox'));
const setSearch = (value: string) =>
  fireEvent.change(screen.getByPlaceholderText('搜索模型'), { target: { value } });
/**
 * 勾了几行「可新增」的：读行的勾选状态。T-422 删掉了「已勾选 N 项」这类计数文案。
 * T-457 起已连接项也留在列表里且是勾选态（不可取消），所以统计要排除 data-added 行，
 * 否则「勾了几个要新加的」会被已添加的那几条灌水。
 */
const checkedRows = () => rows()
  .filter(r => r.getAttribute('data-added') !== 'true')
  .filter(r => (within(r).getByRole('checkbox') as HTMLInputElement).checked).length;
/** 模型目录里 id 输入框的值（勾选框里的 id 是文本，不是 input value，不会串味） */
const dirIds = () => {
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
  postMock.mockImplementation(async (url: string) => {
    if (url === '/ai/models/fetch-remote') return { code: 0, data: { models: REMOTE } };
    return { code: 0 };
  });
});

describe('T-124 a. 点「获取可用模型」弹出「选择要添加的模型」，条数 = 拉取条数 − 已在目录', () => {
  it('对话框要素齐全，列表条数 = mock 返回条数减去已在目录那一条，且不自动改进模型目录', async () => {
    await renderModal();
    openAdvanced();
    const before = dirCount();
    await fetchRemote();
    await screen.findByText('选择要添加的模型');

    expect(screen.getByText('选择要添加的模型')).toBeInTheDocument();
    expect(screen.getByText('以下是模型提供商的可用模型，勾选要添加的模型。')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('搜索模型')).toBeInTheDocument();
    expect(screen.getByTestId('mm-picker-selectall')).toBeInTheDocument();
    expect(screen.getByTestId('mm-picker-cancel')).toBeInTheDocument();
    expect(screen.getByTestId('mm-picker-add')).toBeInTheDocument();

    // T-457：已连接的那条也留在列表里（勾着 + 已添加），所以行数 = 拉取条数
    expect(rows().length).toBe(REMOTE.length);
    expect(rowFor(EXISTING_CFG.model).getAttribute('data-added')).toBe('true');
    // 拉回来只弹选择框：模型目录一条都不许被自动加进去
    expect(dirCount()).toBe(before);
    expect(postMock).toHaveBeenCalledWith(
      '/ai/models/fetch-remote',
      expect.objectContaining({ provider: 'nvidia' }),
    );
  });
});

describe('T-124 b. 只添加勾选的项', () => {
  it('勾 2 个 → 点「添加所选」后模型目录只新增这 2 个', async () => {
    await renderModal();
    await openPicker();
    const before = dirCount();

    const pick = ['meta/llama-3.1-8b-instruct', 'google/gemma-3-12b-it'];
    pick.forEach(clickRow);
    expect(checkedRows()).toBe(2);

    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(dirCount()).toBe(before + 2));
    const ids = dirIds();
    expect(ids).toEqual(expect.arrayContaining(pick));
    // 没勾的一个都不许进来
    const notPicked = REMOTE_IDS.filter(id => !pick.includes(id) && id !== EXISTING_CFG.model);
    notPicked.forEach(id => expect(ids).not.toContain(id));
  });
});

describe('T-124 c. 全选只作用于「当前过滤后可见项」', () => {
  it('不搜索时全选 → 新增 = 全部可选（候选 6 - 已在目录 1）', async () => {
    await renderModal();
    await openPicker();
    const before = dirCount();

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    expect(checkedRows()).toBe(5);
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(dirCount()).toBe(before + 5));
    const ids = dirIds();
    REMOTE_IDS.filter(id => id !== EXISTING_CFG.model).forEach(id => expect(ids).toContain(id));
  });

  it('搜索过滤后再全选 → 只添加过滤结果（禁止把全选当成全量盲选）', async () => {
    await renderModal();
    await openPicker();
    const before = dirCount();

    setSearch('nemotron');
    // 命中 2 行：lightning（可新增）+ super（已连接，勾着且取消不了）
    expect(rows().length).toBe(2);
    expect(rowFor(EXISTING_CFG.model).getAttribute('data-added')).toBe('true');

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    expect(checkedRows()).toBe(1);
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(dirCount()).toBe(before + 1));
    const ids = dirIds();
    expect(ids).toContain('nvidia/nemotron-3.5-lightning-30b-a3b');
    // 过滤外的模型一条都不许进来
    ['meta/llama-3.1-8b-instruct', 'mistralai/mistral-7b-instruct-v0.3', 'google/gemma-3-12b-it', 'deepseek-ai/deepseek-v4.1-flash']
      .forEach(id => expect(ids).not.toContain(id));
  });
});

describe('T-457 d（改口径）. 已在目录里的模型：留在候选里，已勾选 + 标「已添加」', () => {
  /**
   * T-464 改契约：旧契约「已添加项 disabled、点不动」→ 新契约「可点、可取消勾选（待移除）」。
   * 本块两处 toBeDisabled() 断言随之改成 not.toBeDisabled()，用例本身保留。
   */
  it('已连接的那条出现在列表里，勾着、标「已添加」（T-464：可取消勾选）；未连接的照旧可勾', async () => {
    await renderModal();
    await openPicker();

    const ids = rows().map(r => r.getAttribute('data-model-id'));
    expect(ids).toContain(EXISTING_CFG.model);

    const added = rowFor(EXISTING_CFG.model);
    expect(added.getAttribute('data-added')).toBe('true');
    const box = within(added).getByRole('checkbox') as HTMLInputElement;
    expect(box.checked).toBe(true);
    // 旧契约（T-457）：toBeDisabled()；新契约（T-464）：可点
    expect(box).not.toBeDisabled();
    expect(within(added).getByTestId('mm-picker-added').textContent).toBe('已添加');

    // 未添加的行照旧在、可勾、默认没勾
    const other = rowFor('meta/llama-3.1-8b-instruct');
    expect(other.getAttribute('data-added')).toBe('false');
    const otherBox = within(other).getByRole('checkbox') as HTMLInputElement;
    expect(otherBox).not.toBeDisabled();
    expect(otherBox.checked).toBe(false);
  });

  it('全选只作用于未添加项：点「全选」后已添加的那条仍勾着、也没有被算成新勾选', async () => {
    await renderModal();
    await openPicker();

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    const added = rowFor(EXISTING_CFG.model);
    expect((within(added).getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
    // T-464：不再 disabled，但全选不许把它勾掉
    expect(within(added).getByRole('checkbox')).not.toBeDisabled();
    // 新勾选 = 除已添加外的全部
    expect(checkedRows()).toBe(REMOTE.length - 1);
    // 取消全选也只动未添加项
    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    expect((within(added).getByRole('checkbox') as HTMLInputElement).checked).toBe(true);
    expect(checkedRows()).toBe(0);
  });
});

describe('T-124 e. 空勾选时「添加所选」禁用', () => {
  it('刚打开禁用；勾一项启用；取消全选后回到禁用', async () => {
    await renderModal();
    await openPicker();

    expect(screen.getByTestId('mm-picker-add')).toBeDisabled();
    // 计数文案已删：勾了几项只能靠勾选状态看，界面不再报数
    expect(document.body.textContent || '').not.toContain('已勾选');

    clickRow('meta/llama-3.1-8b-instruct');
    expect(screen.getByTestId('mm-picker-add')).not.toBeDisabled();

    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    expect(screen.getByTestId('mm-picker-selectall').textContent).toBe('取消全选');
    fireEvent.click(screen.getByTestId('mm-picker-selectall'));
    expect(screen.getByTestId('mm-picker-add')).toBeDisabled();
  });
});

describe('T-124 f. 目录外 model id 仍可直接手填保存（既有能力不回归）', () => {
  it('绕开对话框，手填一个目录外 id，保存时按该 id 写入配置', async () => {
    const addModel = vi.fn(async () => {});
    useSettingsStore.setState({ models: [EXISTING_CFG], addModel, updateModel: vi.fn(async () => {}) } as never);

    await renderModal();
    fireEvent.click(screen.getByTestId('mm-advanced-toggle'));

    fireEvent.click(await screen.findByTestId('mm-add-model'));
    const dir = screen.getByTestId('mm-model-dir');
    const blank = Array.from(dir.querySelectorAll('input')).slice(-2)[0] as HTMLInputElement;
    fireEvent.change(blank, { target: { value: 'my-outside-model' } });

    fireEvent.click(screen.getByTestId('mm-save'));

    await waitFor(() => expect(addModel).toHaveBeenCalled());
    const added = (addModel.mock.calls as unknown as any[][]).map(c => c[0].model);
    expect(added).toContain('my-outside-model');
  });
});

describe('T-124 边界：空列表与失败提示', () => {
  it('拉取结果为空 → 提示「没有取到模型，请手动填写」（T-371 归到失败类），不弹空对话框', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (url === '/ai/models/fetch-remote') return { code: 0, data: { models: [] } };
      return { code: 0 };
    });
    await renderModal();
    openAdvanced();
    await fetchRemote();

    await waitFor(() => {
      expect(document.body.textContent).toContain('没有取到模型，请手动填写');
    });
    expect(screen.queryByText('选择要添加的模型')).toBeNull();
    expect(screen.queryAllByTestId('mm-picker-row').length).toBe(0);
  });

  it('拉取失败 → 中性提示，不回显端点名/内部错误码，细节进 console.warn', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    postMock.mockImplementation(async (url: string) => {
      if (url === '/ai/models/fetch-remote') {
        return { code: 1, message: 'API 返回错误: HTTP 500 - internal trace' };
      }
      return { code: 0 };
    });
    await renderModal();
    openAdvanced();
    await fetchRemote();

    await waitFor(() => {
      expect(document.body.textContent).toContain('获取失败，请稍后再试');
    });
    expect(document.body.textContent).not.toContain('HTTP 500');
    expect(document.body.textContent).not.toContain('internal trace');
    expect(screen.queryByText('选择要添加的模型')).toBeNull();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});
