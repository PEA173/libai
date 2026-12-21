// @vitest-environment jsdom
/**
 * 浏览器扩展前端钉子（mock 桥）：
 *  1. 网页版无桥：入口照常显示，明说「扩展只在桌面版可用」，安装按钮禁用不消失
 *  2. 精选安装真走 previewStore → 权限弹窗逐条人话 → confirmInstall；取消走 cancelPreview
 *  3. 装失败明示 error、弹窗不关、不假成功；preview 失败同样明示
 *  4. 已装列表：启停/删除/权限查看/设置页入口都真调桥；onChanged 刷新
 *  5. 工具栏：只排已启用+hasPopup，点图标 openPopup，管理入口跳设置扩展区
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { BrowserExtensionsSection } from '@/views/settings/BrowserExtensionsSection';
import { ExtensionToolbarButtons } from '../ExtensionToolbarButtons';
import { bridgeErrorText, type ExtensionRecord, type ExtensionsBridge } from '../extensionBridge';

function record(partial: Partial<ExtensionRecord> = {}): ExtensionRecord {
  return {
    id: 'aapbdbdomjkkjkaonfhkkikfgjllcleb',
    name: 'Google 翻译',
    version: '2.0.0',
    description: '划词翻译',
    source: 'chrome',
    enabled: true,
    iconDataUrl: null,
    permissions: [
      { raw: '<all_urls>', text: '能读取和修改你在所有网站上的数据' },
      { raw: 'storage', text: '能在本机存它自己的设置' },
    ],
    hasPopup: true,
    hasOptions: true,
    compatibility: { level: 'ok', reasons: [] },
    ...partial,
  };
}

function mockBridge(overrides: Partial<ExtensionsBridge> = {}) {
  const changed: { cb: (() => void) | null } = { cb: null };
  const bridge: ExtensionsBridge = {
    list: vi.fn(async () => ({ ok: true as const, extensions: [] as ExtensionRecord[] })),
    previewStore: vi.fn(async () => ({ ok: true as const, token: 'tok-1', preview: record() })),
    previewLink: vi.fn(async () => ({ ok: true as const, token: 'tok-2', preview: record({ source: 'edge' as const }) })),
    previewLocal: vi.fn(async () => ({
      ok: true as const,
      token: 'tok-3',
      preview: record({ source: 'local' as const, compatibility: { level: 'partial' as const, reasons: ['右键菜单在梨白里没有'] } }),
    })),
    confirmInstall: vi.fn(async () => ({ ok: true as const })),
    cancelPreview: vi.fn(async () => ({ ok: true as const })),
    setEnabled: vi.fn(async () => ({ ok: true as const })),
    remove: vi.fn(async () => ({ ok: true as const })),
    openOptions: vi.fn(async () => ({ ok: true as const })),
    openPopup: vi.fn(async () => ({ ok: true as const })),
    onChanged: vi.fn((cb: () => void) => {
      changed.cb = cb;
      return () => {
        changed.cb = null;
      };
    }),
    ...overrides,
  };
  (window as unknown as Record<string, unknown>).lizuiDesktop = { extensions: bridge };
  return { bridge, changed };
}

function renderSection() {
  return render(
    <App>
      <BrowserExtensionsSection />
    </App>,
  );
}

beforeEach(() => {
  window.matchMedia =
    window.matchMedia ??
    ((query: string) =>
      ({
        matches: false,
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
        addListener: () => undefined,
        removeListener: () => undefined,
        dispatchEvent: () => false,
        onchange: null,
      }) as MediaQueryList);
});

afterEach(() => {
  delete (window as unknown as Record<string, unknown>).lizuiDesktop;
  vi.restoreAllMocks();
});

describe('网页版（无桥）', () => {
  it('设置区明说只在桌面版可用，精选与安装入口不消失但禁用', async () => {
    renderSection();
    expect(await screen.findByTestId('extensions-desktop-only')).toHaveTextContent('扩展只在桌面版可用');
    expect(screen.getByText('精选扩展')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '安装「沉浸式翻译」' })).toBeDisabled();
    expect(screen.getByTestId('extension-link-input')).toBeDisabled();
  });

  it('工具栏拼图按钮照常显示，点开明说只在桌面版可用', async () => {
    render(
      <MemoryRouter>
        <ExtensionToolbarButtons />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('browser-btn-extensions'));
    expect(await screen.findByTestId('extensions-desktop-only-popover')).toHaveTextContent('扩展只在桌面版可用');
  });
});

describe('精选安装流程', () => {
  it('previewStore → 权限逐条人话 → 确认才 confirmInstall', async () => {
    const { bridge } = mockBridge();
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「沉浸式翻译」' }));
    expect(bridge.previewStore).toHaveBeenCalledWith({
      store: 'chrome',
      id: 'bpoadfkcbjbfhfodiogcnhhhpibjhbnh',
    });
    const perms = await screen.findByTestId('extension-permissions');
    expect(within(perms).getByText(/能读取和修改你在所有网站上的数据/)).toBeInTheDocument();
    expect(within(perms).getByText(/能在本机存它自己的设置/)).toBeInTheDocument();
    expect(bridge.confirmInstall).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '确认安装' }));
    await waitFor(() => expect(bridge.confirmInstall).toHaveBeenCalledWith('tok-1'));
    expect(await screen.findByText(/已安装「Google 翻译」/)).toBeInTheDocument();
  });

  it('取消走 cancelPreview，不安装', async () => {
    const { bridge } = mockBridge();
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「沉浸式翻译」' }));
    await screen.findByTestId('extension-permissions');
    fireEvent.click(screen.getByRole('button', { name: '取 消' }));
    await waitFor(() => expect(bridge.cancelPreview).toHaveBeenCalledWith('tok-1'));
    expect(bridge.confirmInstall).not.toHaveBeenCalled();
  });

  it('本地安装明示来源不明 + 兼容性打折原因', async () => {
    mockBridge();
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: /本地安装/ }));
    expect(await screen.findByTestId('extension-permissions')).toBeInTheDocument();
    expect(await screen.findByText(/这是本地文件安装/)).toBeInTheDocument();
    expect(screen.getByText(/部分功能可能不能用/)).toBeInTheDocument();
    expect(screen.getByText(/右键菜单在梨白里没有/)).toBeInTheDocument();
  });

  it('preview 失败明示 error，不弹确认窗', async () => {
    mockBridge({
      previewStore: vi.fn(async () => ({ ok: false as const, error: '商店连不上，请检查网络' })),
    });
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「沉浸式翻译」' }));
    expect(await screen.findByText(/装不了：商店连不上/)).toBeInTheDocument();
    expect(screen.queryByTestId('extension-permissions')).toBeNull();
  });

  it('confirm 失败留在弹窗明示，不假成功', async () => {
    mockBridge({
      confirmInstall: vi.fn(async () => ({ ok: false as const, error: '包校验没通过' })),
    });
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「沉浸式翻译」' }));
    await screen.findByTestId('extension-permissions');
    fireEvent.click(screen.getByRole('button', { name: '确认安装' }));
    expect(await screen.findByText(/安装失败：包校验没通过/)).toBeInTheDocument();
    expect(screen.getByTestId('extension-permissions')).toBeInTheDocument();
  });

  it('粘贴链接走 previewLink；空链接先提醒不调桥', async () => {
    const { bridge } = mockBridge();
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: /从链接安装/ }));
    expect(bridge.previewLink).not.toHaveBeenCalled();
    fireEvent.change(screen.getByTestId('extension-link-input'), {
      target: { value: 'https://microsoftedge.microsoft.com/addons/detail/x/abc' },
    });
    fireEvent.click(screen.getByRole('button', { name: /从链接安装/ }));
    await waitFor(() =>
      expect(bridge.previewLink).toHaveBeenCalledWith(
        'https://microsoftedge.microsoft.com/addons/detail/x/abc',
      ),
    );
    expect(await screen.findByTestId('extension-permissions')).toBeInTheDocument();
  });
});

describe('已装列表', () => {
  it('启停/权限/设置/删除都真调桥，onChanged 刷新列表', async () => {
    const installed = record();
    const listMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, extensions: [installed] })
      .mockResolvedValue({ ok: true, extensions: [] });
    const { bridge, changed } = mockBridge({ list: listMock });
    renderSection();
    expect(await screen.findByTestId(`installed-extension-${installed.id}`)).toBeInTheDocument();
    expect(screen.getAllByText('Chrome 商店').length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('switch', { name: /停用「Google 翻译」/ }));
    await waitFor(() => expect(bridge.setEnabled).toHaveBeenCalledWith(installed.id, false));

    fireEvent.click(screen.getByRole('button', { name: /查看「Google 翻译」的权限/ }));
    expect(await screen.findByText(/能读取和修改你在所有网站上的数据/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '知道了' }));

    fireEvent.click(screen.getByRole('button', { name: /打开「Google 翻译」的设置页/ }));
    await waitFor(() => expect(bridge.openOptions).toHaveBeenCalledWith(installed.id));

    // onChanged 触发重新 list（第二次返回空，行消失）
    changed.cb?.();
    await waitFor(() => expect(screen.queryByTestId(`installed-extension-${installed.id}`)).toBeNull());
  });

  it('删除要二次确认，确认后调 remove', async () => {
    const installed = record();
    const { bridge } = mockBridge({
      list: vi.fn(async () => ({ ok: true as const, extensions: [installed] })),
    });
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: /删除「Google 翻译」/ }));
    expect(bridge.remove).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole('button', { name: '删 除' }));
    await waitFor(() => expect(bridge.remove).toHaveBeenCalledWith(installed.id));
  });

  it('list 失败明示 + 可重试，不显示假空列表', async () => {
    mockBridge({
      list: vi.fn(async () => ({ ok: false as const, error: '清单文件损坏' })),
    });
    renderSection();
    expect(await screen.findByText(/读不到已装扩展：清单文件损坏/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /重\s*试/ })).toBeInTheDocument();
  });
});

describe('工具栏', () => {
  function LocationProbe() {
    const location = useLocation();
    return <div data-testid="loc">{location.pathname + location.search}</div>;
  }

  it('只排已启用+hasPopup，点图标 openPopup，管理入口跳设置扩展区', async () => {
    const { bridge } = mockBridge({
      list: vi.fn(async () => ({
        ok: true as const,
        extensions: [
          record({ id: 'aaa', name: '翻译助手' }),
          record({ id: 'bbb', name: '已停用的', enabled: false }),
          record({ id: 'ccc', name: '无弹窗的', hasPopup: false }),
        ],
      })),
    });
    render(
      <MemoryRouter initialEntries={['/browser']}>
        <ExtensionToolbarButtons />
        <LocationProbe />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByTestId('browser-extension-icon-aaa'));
    await waitFor(() => expect(bridge.openPopup).toHaveBeenCalledWith('aaa'));
    expect(screen.queryByTestId('browser-extension-icon-bbb')).toBeNull();
    expect(screen.queryByTestId('browser-extension-icon-ccc')).toBeNull();
    fireEvent.click(screen.getByTestId('browser-btn-extensions'));
    await waitFor(() =>
      expect(screen.getByTestId('loc')).toHaveTextContent('/settings?tab=extensions'),
    );
  });

  it('openPopup 失败明示 error', async () => {
    mockBridge({
      list: vi.fn(async () => ({ ok: true as const, extensions: [record({ id: 'aaa', name: '翻译助手' })] })),
      openPopup: vi.fn(async () => ({ ok: false as const, error: '弹窗页面加载失败' })),
    });
    render(
      <MemoryRouter>
        <App>
          <ExtensionToolbarButtons />
        </App>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByTestId('browser-extension-icon-aaa'));
    expect(await screen.findByText(/打不开「翻译助手」：弹窗页面加载失败/)).toBeInTheDocument();
  });
});

describe('bridgeErrorText 旧桌面壳报错翻译', () => {
  it('No handler registered 翻成人话提示重启梨白，不甩英文', () => {
    const raw = new Error(
      "Error invoking remote method 'lizui:extensions-list': Error: No handler registered for 'lizui:extensions-list'",
    );
    const text = bridgeErrorText(raw, '读不到已装扩展列表');
    expect(text).toContain('完全退出再重新打开');
    expect(text).not.toContain('No handler');
  });

  it('普通错误原样保留', () => {
    expect(bridgeErrorText({ ok: false, error: '弹窗页面加载失败' })).toBe('弹窗页面加载失败');
  });
});

describe('精选说明与 Global Speed', () => {
  it('9 个精选的能不能用说明都在界面上：uBlock 效果有限、Obsidian 部分能用、Global Speed 右键/快捷键/权限明示', async () => {
    mockBridge();
    renderSection();
    const ublock = await screen.findByTestId('curated-extension-uBlock Origin Lite');
    expect(ublock).toHaveTextContent('效果有限');
    expect(ublock).toHaveTextContent('规则引擎后续再补');
    const obsidian = screen.getByTestId('curated-extension-Obsidian Web Clipper');
    expect(obsidian).toHaveTextContent('部分能用');
    expect(obsidian).toHaveTextContent('没装 Obsidian 的人装了也没用');
    const speed = screen.getByTestId('curated-extension-Global Speed 视频速度控制');
    expect(speed).toHaveTextContent('右键菜单和键盘快捷键在梨白里不生效');
    expect(speed).toHaveTextContent('tabCapture');
    expect(speed).toHaveTextContent('userScripts');
    expect(speed).toHaveTextContent('Edge 商店');
  });

  it('Global Speed 点安装走 Edge 编号 previewStore', async () => {
    const { bridge } = mockBridge();
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「Global Speed 视频速度控制」' }));
    await waitFor(() =>
      expect(bridge.previewStore).toHaveBeenCalledWith({
        store: 'edge',
        id: 'mjhlabbcmjflkpjknnicihkfnmbdfced',
      }),
    );
  });

  it('确认弹窗装前说清右键/通知/密码管理器/去广告，tabCapture 与 userScripts 翻成人话', async () => {
    mockBridge({
      previewStore: vi.fn(async () => ({
        ok: true as const,
        token: 'tok-gs',
        preview: record({
          name: 'Global Speed',
          permissions: [
            { raw: 'tabCapture', text: '权限：tabCapture（暂无中文说明）' },
            { raw: 'userScripts', text: '权限：userScripts（暂无中文说明）' },
          ],
        }),
      })),
    });
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「Global Speed 视频速度控制」' }));
    expect(await screen.findByText(/捕获当前标签页的音视频流/)).toBeInTheDocument();
    expect(screen.getByText(/往网页里注入并运行脚本/)).toBeInTheDocument();
    expect(screen.getAllByText(/右键菜单、系统通知、键盘快捷键在梨白里不生效/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText(/密码管理器这类靠系统级能力的扩展大概率跑不全/).length).toBeGreaterThanOrEqual(2);
  });
});

describe('安装流程简化与失败重试', () => {
  it('粘贴商店链接一步到位：自动 previewLink，不用再点按钮', async () => {
    const { bridge } = mockBridge();
    renderSection();
    const input = await screen.findByTestId('extension-link-input');
    fireEvent.paste(input, {
      clipboardData: {
        getData: () =>
          'https://microsoftedge.microsoft.com/addons/detail/global-speed/mjhlabbcmjflkpjknnicihkfnmbdfced',
      },
    });
    await waitFor(() =>
      expect(bridge.previewLink).toHaveBeenCalledWith(
        'https://microsoftedge.microsoft.com/addons/detail/global-speed/mjhlabbcmjflkpjknnicihkfnmbdfced',
      ),
    );
    expect(await screen.findByTestId('extension-permissions')).toBeInTheDocument();
  });

  it('粘贴的不是商店链接不自动动手', async () => {
    const { bridge } = mockBridge();
    renderSection();
    const input = await screen.findByTestId('extension-link-input');
    fireEvent.paste(input, { clipboardData: { getData: () => 'https://example.com/hello' } });
    expect(bridge.previewLink).not.toHaveBeenCalled();
  });

  it('preview 失败常驻提示 + 重试按钮，点重试重新下载成功', async () => {
    const previewStore = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, error: '商店连不上，请检查网络' })
      .mockResolvedValue({ ok: true, token: 'tok-1', preview: record() });
    mockBridge({ previewStore });
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「沉浸式翻译」' }));
    const failure = await screen.findByTestId('extension-preview-failure');
    expect(failure).toHaveTextContent('装不了：商店连不上');
    fireEvent.click(within(failure).getByRole('button', { name: /重\s*试/ }));
    expect(await screen.findByTestId('extension-permissions')).toBeInTheDocument();
    expect(previewStore).toHaveBeenCalledTimes(2);
  });

  it('confirm 失败后重试重新下载预览，不拿作废的旧 token 硬重试', async () => {
    const { bridge } = mockBridge({
      confirmInstall: vi.fn(async () => ({ ok: false as const, error: '包校验没通过' })),
    });
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「沉浸式翻译」' }));
    await screen.findByTestId('extension-permissions');
    fireEvent.click(screen.getByRole('button', { name: '确认安装' }));
    fireEvent.click(await screen.findByRole('button', { name: '重新下载并重试' }));
    await waitFor(() => expect(bridge.cancelPreview).toHaveBeenCalledWith('tok-1'));
    await waitFor(() => expect(bridge.previewStore).toHaveBeenCalledTimes(2));
    expect(await screen.findByTestId('extension-permissions')).toBeInTheDocument();
  });

  it('unsupported 弹窗明说装不了、确认按钮禁用，不给「仍要安装」的假路', async () => {
    mockBridge({
      previewStore: vi.fn(async () => ({
        ok: true as const,
        token: 'tok-u',
        preview: record({
          compatibility: { level: 'unsupported' as const, reasons: ['需要和本地软件通信，梨白不支持'] },
        }),
      })),
    });
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: '安装「沉浸式翻译」' }));
    expect(await screen.findByText(/在梨白里大概率跑不了/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '在梨白里装不了' })).toBeDisabled();
  });
});

describe('加载失败与工具栏刷新', () => {
  it('已装但加载失败明示原因，工具栏不摆假图标', async () => {
    const broken = record({ id: 'broken1', name: '坏掉的扩展', loadError: 'manifest 解析失败' });
    mockBridge({ list: vi.fn(async () => ({ ok: true as const, extensions: [broken] })) });
    renderSection();
    expect(await screen.findByText('加载失败，没跑起来')).toBeInTheDocument();
    expect(screen.getByText(/加载失败：manifest 解析失败/)).toBeInTheDocument();

    render(
      <MemoryRouter>
        <ExtensionToolbarButtons />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByTestId('browser-btn-extensions')).toBeInTheDocument());
    expect(screen.queryByTestId('browser-extension-icon-broken1')).toBeNull();
  });

  it('工具栏列表读取失败挂在拼图按钮提示上，不静默', async () => {
    mockBridge({ list: vi.fn(async () => ({ ok: false as const, error: '清单文件损坏' })) });
    render(
      <MemoryRouter>
        <ExtensionToolbarButtons />
      </MemoryRouter>,
    );
    await waitFor(() =>
      expect(screen.getByTestId('browser-btn-extensions')).toHaveAttribute(
        'aria-label',
        expect.stringContaining('扩展列表读取失败：清单文件损坏'),
      ),
    );
  });

  it('工具栏图标超过 8 个时 +N 走路由跳设置扩展区', async () => {
    const many = Array.from({ length: 9 }, (_, i) => record({ id: `ext${i}`, name: `扩展${i}` }));
    mockBridge({ list: vi.fn(async () => ({ ok: true as const, extensions: many })) });
    function LocationProbe() {
      const location = useLocation();
      return <div data-testid="loc2">{location.pathname + location.search}</div>;
    }
    render(
      <MemoryRouter initialEntries={['/browser']}>
        <ExtensionToolbarButtons />
        <LocationProbe />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByTestId('browser-extension-overflow'));
    await waitFor(() =>
      expect(screen.getByTestId('loc2')).toHaveTextContent('/settings?tab=extensions'),
    );
  });
});
