// @vitest-environment jsdom
/**
 * T-455：「自定义模型 API」页补上「获取可用模型」（用户截图：只能凭记忆手敲模型 ID）。
 *
 * 口径与 DSH 本体一致（packages/client/ui-settings-models/src/client/ModelListEditor.tsx）：
 * 本体对目录外服务同样提供获取能力，前置条件是「先填接口地址」——地址没填按钮禁用。
 *
 * 钉住六件事：
 *   a. 没填地址 ⇒ 按钮禁用 + 悬停说明「先填接口地址」；填了地址 ⇒ 可点；
 *   b. 点获取走 /ai/models/fetch-remote，请求体带当前填的 baseUrl 与密钥，且**不带任何目录标记**；
 *   c. 拉回 3 个 ⇒ 弹既有选择框，勾 2 个确认 ⇒ 模型 ID 变成「原有输入, a, b」（逗号分隔、去重）；
 *   d. 失败四类（auth / unsupported / network / empty）⇒ 四句中性人话，且不含 ECONNREFUSED / URL / 堆栈；
 *   e. 复用既有选择框：全仓只有一份实现，本弹窗只 import 那个转出口。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { message } from 'antd';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';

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

/** 目录外的中转站地址与密钥：自定义 tab 就靠这两个去拉列表 */
const ADDRESS = 'https://gateway.example.com/v1';
const KEY = 'sk-custom-t455';
/** 三家候选：勾 a、b，c 不进模型 ID */
const REMOTE = [
  { id: 'a', name: 'a' },
  { id: 'b', name: 'b' },
  { id: 'c', name: 'c' },
];

const renderModal = async () => {
  const view = render(<ModelManagerModal open onClose={() => {}} />);
  await act(async () => {
    await new Promise<void>(resolve => setTimeout(resolve, 0));
  });
  return view;
};

/** 切到「自定义模型 API」标签页 */
const openCustomTab = async () => {
  fireEvent.click(await screen.findByText('自定义模型 API'));
};

const fetchBtn = () => screen.getByTestId('mm-custom-fetch');
const fillAddress = (value: string = ADDRESS) =>
  fireEvent.change(screen.getByTestId('mm-custom-baseurl'), { target: { value } });
const fillKey = (value: string = KEY) =>
  fireEvent.change(screen.getByTestId('mm-custom-apikey'), { target: { value } });
const fillModelIds = (value: string) =>
  fireEvent.change(screen.getByTestId('mm-custom-models'), { target: { value } });
const modelIdsValue = () =>
  (screen.getByTestId('mm-custom-models') as HTMLInputElement).value;

const rows = () => screen.getAllByTestId('mm-picker-row');
const rowFor = (id: string) => {
  const row = rows().find(r => r.getAttribute('data-model-id') === id);
  if (!row) throw new Error('没有这一行: ' + id);
  return row;
};
const clickRow = (id: string) => fireEvent.click(within(rowFor(id)).getByRole('checkbox'));

/** 一次成功拉取：3 条候选 */
const respondOk = () => {
  postMock.mockImplementation(async (url: string) => {
    if (url === '/ai/models/fetch-remote') return { code: 0, data: { models: REMOTE } };
    return { code: 0 };
  });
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
  getMock.mockImplementation(async () => ({ code: 0, env_name: '', present: false }));
  respondOk();
});

afterEach(() => {
  message.destroy();
});

// ─────────────────────────────────────── a. 没地址 = 禁用 + 悬停说明
describe('T-455 a. 未填接口地址时按钮禁用，并说明「先填接口地址」', () => {
  it('地址空 ⇒ disabled，悬停出「先填接口地址」；填上地址 ⇒ 可点、说明消失', async () => {
    await renderModal();
    await openCustomTab();

    expect(modelIdsValue()).toBe('');
    expect(fetchBtn()).toBeDisabled();
    expect(fetchBtn()).toHaveTextContent('获取可用模型');

    fireEvent.mouseEnter(screen.getByTestId('mm-custom-fetch-wrap'));
    expect(await screen.findByText('先填接口地址')).toBeInTheDocument();

    fillAddress();
    expect(fetchBtn()).not.toBeDisabled();
  });

  it('地址只有空格也算没填（不拿空白去请求）', async () => {
    await renderModal();
    await openCustomTab();
    fillAddress('   ');
    expect(fetchBtn()).toBeDisabled();
  });
});

// ─────────────────────────────────────── b. 请求体带 baseUrl + 密钥，且不读目录
describe('T-455 b. 按当前地址 + 密钥拉取，只走网络（请求里没有任何目录标记）', () => {
  it('POST /ai/models/fetch-remote：body 恰好是 provider/baseUrl/apiKey', async () => {
    await renderModal();
    await openCustomTab();
    fillAddress();
    fillKey();

    fireEvent.click(fetchBtn());

    await waitFor(() => expect(
      postMock.mock.calls.filter(c => c[0] === '/ai/models/fetch-remote').length,
    ).toBe(1));

    const call = postMock.mock.calls.find(c => c[0] === '/ai/models/fetch-remote')!;
    const body = call[1] as Record<string, unknown>;
    expect(body).toEqual({ provider: 'custom', baseUrl: ADDRESS, apiKey: KEY });
    // 自定义地址不属于内置目录：请求体里不许出现 catalog 这类「去读目录」的开关
    expect(Object.keys(body).filter(k => /catalog/i.test(k))).toEqual([]);
    expect(String(call[0])).not.toContain('catalog');
  });

  it('整轮没有任何目录请求（含目录状态端点）', async () => {
    await renderModal();
    await openCustomTab();
    fillAddress();
    fillKey();
    fireEvent.click(fetchBtn());
    await screen.findByText('选择要添加的模型');

    const urls = [...getMock.mock.calls, ...postMock.mock.calls].map(c => String(c[0]));
    expect(urls.filter(u => /catalog/i.test(u))).toEqual([]);
  });
});

// ─────────────────────────────────────── c. 勾选后写进「模型 ID 输入框」
describe('T-455 c. 勾 2 个确认 ⇒ 模型 ID 变成「原有输入, a, b」', () => {
  it('3 个候选弹既有选择框，勾 a/b 后追加（保留原有输入、去重、逗号分隔）', async () => {
    await renderModal();
    await openCustomTab();
    fillAddress();
    fillModelIds('vendor-keep');
    fireEvent.click(fetchBtn());

    await screen.findByText('选择要添加的模型');
    // T-457：候选 3 条 + 「模型 ID 里已有、这次没返回」的 vendor-keep 补一行 = 4 行
    expect(rows().length).toBe(4);
    expect(rows().some(r => r.getAttribute('data-added') === 'true')).toBe(true);
    // 成功回执：取到 N 个模型
    await waitFor(() => expect(document.body.textContent).toContain('取到 3 个模型'));

    clickRow('a');
    clickRow('b');
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(modelIdsValue()).toBe('vendor-keep, a, b'));
    // 没勾的不许进来；模型 ID 只落这一处（不新建模型目录行）
    expect(modelIdsValue()).not.toContain('c');
    expect(screen.queryByTestId('mm-model-dir')).toBeNull();
  });

  it('原有输入里已经有 a ⇒ 再勾 a/b 不重复写 a', async () => {
    await renderModal();
    await openCustomTab();
    fillAddress();
    fillModelIds('a');
    fireEvent.click(fetchBtn());

    await screen.findByText('选择要添加的模型');
    // T-457：已在输入框里的 a 不再被藏起来 —— 留在候选里、勾着且取消不了（行数 2 候选 + 1 已添加）
    expect(rows().length).toBe(3);
    const addedRow = rows().find(r => r.getAttribute('data-added') === 'true');
    expect(addedRow?.getAttribute('data-model-id')).toBe('a');
    expect(screen.queryByText('b')).not.toBeNull();

    clickRow('b');
    fireEvent.click(screen.getByTestId('mm-picker-add'));

    await waitFor(() => expect(modelIdsValue()).toBe('a, b'));
  });
});

// ─────────────────────────────────────── d. 四类失败：中性人话，不泄漏上游
describe('T-455 d. 失败四类各说一句中性话，且不含 ECONNREFUSED / URL / 堆栈', () => {
  const cases: { reason: string; copy: string; label: string }[] = [
    { reason: 'auth', copy: '这个密钥不能用，请检查是否填对', label: '密钥无效' },
    { reason: 'unsupported', copy: '这个服务商不能自动获取模型，请手动填写模型名', label: '不支持自动获取' },
    { reason: 'network', copy: '连接不上这个服务商，请检查网络后重试', label: '连不上' },
    { reason: 'empty', copy: '没有取到模型，请手动填写', label: '这家没有返回模型列表' },
  ];

  cases.forEach(({ reason, copy, label }) => {
    it(label + ' → 「' + copy + '」，不弹选择框，也不回显上游原文', async () => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
      postMock.mockImplementation(async (url: string) => {
        if (url === '/ai/models/fetch-remote') {
          return {
            code: 1,
            message: 'connect ECONNREFUSED https://gateway.example.com/v1/models at Object.<anonymous> (fetch.js:12:3)',
            data: { reason },
          };
        }
        return { code: 0 };
      });

      await renderModal();
      await openCustomTab();
      fillAddress();
      fillKey();
      fireEvent.click(fetchBtn());

      await waitFor(() => expect(document.body.textContent).toContain(copy));
      expect(screen.queryByText('选择要添加的模型')).toBeNull();

      const text = document.body.textContent || '';
      expect(text).not.toContain('ECONNREFUSED');
      expect(text).not.toContain('gateway.example.com');
      expect(text).not.toContain('https://');
      expect(text).not.toContain('at Object');
      expect(text).not.toContain('fetch.js');
      warn.mockRestore();
    });
  });

  it('code 0 + 空数组（真没有模型）也说同一句，不假装成功', async () => {
    postMock.mockImplementation(async (url: string) => {
      if (url === '/ai/models/fetch-remote') return { code: 0, data: { models: [] } };
      return { code: 0 };
    });
    await renderModal();
    await openCustomTab();
    fillAddress();
    fireEvent.click(fetchBtn());

    await waitFor(() => expect(document.body.textContent).toContain('没有取到模型，请手动填写'));
    expect(screen.queryByText('选择要添加的模型')).toBeNull();
  });
});

// ─────────────────────────────────────── e. 复用断言：全仓只有一份选择框实现
describe('T-455 e. 复用既有选择框（不许新增第二个 picker）', () => {
  // jsdom 环境里 import.meta.url 不是 file: 协议（zIndexDiscipline 那类用例跑在 node 环境才用得上），
  // 这里按 vitest 的工作目录（ui-frontend）定位源码根
  const SRC = join(process.cwd(), 'src');

  function walk(dir: string, acc: string[] = []): string[] {
    for (const name of readdirSync(dir)) {
      if (name === 'node_modules' || name === '__tests__' || name.startsWith('.')) continue;
      const p = join(dir, name);
      const st = statSync(p);
      if (st.isDirectory()) walk(p, acc);
      else if (/\.tsx?$/.test(name)) acc.push(p);
    }
    return acc;
  }

  const FILES = walk(SRC);

  it('PICKER_TITLE / 「添加所选」只在 views/ai-tools/ModelPickerModal.tsx 里定义一次', () => {
    const owners = FILES.filter(p => {
      const text = readFileSync(p, 'utf8');
      return /export const PICKER_TITLE\s*=/.test(text) || /export const PICKER_ADD_SELECTED\s*=/.test(text);
    }).map(p => p.replace(/\\/g, '/').split('/src/')[1]);
    expect(owners).toEqual(['views/ai-tools/ModelPickerModal.tsx']);
  });

  it('本弹窗只 import 那个转出口，自己不长第二份实现', () => {
    const file = FILES.find(p => p.replace(/\\/g, '/').endsWith('components/ai/ModelManagerModal.tsx'));
    expect(file).toBeTruthy();
    const text = readFileSync(String(file), 'utf8');
    expect(text).toContain("from './ModelPickerModal'");
    expect(text).not.toContain('PICKER_TITLE');
    expect(text).not.toMatch(/export const PICKER_/);
  });
});
