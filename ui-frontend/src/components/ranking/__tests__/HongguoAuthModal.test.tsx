/**
 * 红果官方登录弹窗：钉住四件事
 *  a) 状态区如实显示已连接 / 保存时间 / 最近校验 / 需重新登录，缺字段不编时间；
 *  b) 非桌面壳走官方登录窗口（login/start → 轮询 login/status → 成功自动关窗回调），
 *     不再只警告「请在桌面客户端完成」；等待中可取消、关弹窗也取消；
 *  c) 桌面壳保留内置浏览器路径（打开创作者中心 + 自动检测保存）；
 *  d) 退出登录先明示后果、二次确认后才调 DELETE。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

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
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), delete: vi.fn() }));
const nav = vi.hoisted(() => ({ navigate: vi.fn(), openTab: vi.fn(), registerPending: vi.fn() }));

vi.mock('@/api/client', () => ({
  default: { get: api.get, post: api.post, delete: api.delete },
}));
vi.mock('react-router-dom', () => ({ useNavigate: () => nav.navigate }));
vi.mock('@/components/browser/shellNewTab', () => ({
  registerPendingBrowserTabUrl: nav.registerPending,
}));
vi.mock('@/stores/useEditorTabsStore', () => ({
  useEditorTabsStore: { getState: () => ({ openTab: nav.openTab }) },
}));

import HongguoAuthModal, {
  formatHongguoAuthTime,
  normalizeHongguoAuthStatus,
  normalizeOfficialLoginStatus,
} from '../HongguoAuthModal';

const SHELL_KEY = '__LIZUI_SHELL__';

function installShell(getSiteCookie: unknown) {
  (window as any)[SHELL_KEY] = { kind: 'electron', version: 'test', getSiteCookie };
}

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  api.delete.mockReset();
  nav.navigate.mockReset();
  nav.openTab.mockReset();
  nav.registerPending.mockReset();
  delete (window as any)[SHELL_KEY];
});

afterEach(() => {
  cleanup();
  delete (window as any)[SHELL_KEY];
});

describe('normalize 辅助函数', () => {
  it('status snake 字段归一，缺字段不编造', () => {
    expect(normalizeHongguoAuthStatus({
      success: true, logged_in: true,
      saved_at: '2026-12-19T10:30:00', last_verified_at: '2026-12-19T11:00:00',
      needs_relogin: false,
    })).toEqual({
      loggedIn: true, savedAt: '2026-12-19T10:30:00',
      lastVerifiedAt: '2026-12-19T11:00:00', needsRelogin: false,
    });
    expect(normalizeHongguoAuthStatus({ logged_in: false })).toEqual({
      loggedIn: false, savedAt: '', lastVerifiedAt: '', needsRelogin: false,
    });
    expect(formatHongguoAuthTime('2026-12-19T10:30:00')).toBe('2026-12-19 10:30');
    expect(formatHongguoAuthTime('')).toBe('');
  });

  it('官方登录状态：waiting / success / failed / cancelled 都认', () => {
    expect(normalizeOfficialLoginStatus({ status: 'waiting' }).state).toBe('waiting');
    expect(normalizeOfficialLoginStatus({ status: 'running' }).state).toBe('waiting');
    expect(normalizeOfficialLoginStatus({ logged_in: true }).state).toBe('success');
    expect(normalizeOfficialLoginStatus({ status: 'success' }).auth.loggedIn).toBe(true);
    expect(normalizeOfficialLoginStatus({ success: false, message: '打不开' }).state).toBe('failed');
    expect(normalizeOfficialLoginStatus({ status: 'cancelled' }).state).toBe('cancelled');
    // 已失效的旧登录态不能误判成官方登录成功
    expect(normalizeOfficialLoginStatus({ logged_in: true, needs_relogin: true }).state).not.toBe('success');
  });
});

describe('非桌面壳：官方登录窗口', () => {
  it('未连接状态区 + 打开官方登录窗口 → 轮询成功自动关窗回调', async () => {
    api.get.mockImplementation(async (url: string) => {
      if (url.endsWith('/login/status')) {
        return { success: true, status: 'logged_in', logged_in: true, saved_at: '2026-12-19T12:00:00' };
      }
      return { success: true, logged_in: false, saved_at: null, last_verified_at: null, needs_relogin: false };
    });
    api.post.mockResolvedValue({ success: true, status: 'waiting' });
    const onClose = vi.fn();
    const onStatusChange = vi.fn();
    render(<HongguoAuthModal open onClose={onClose} onStatusChange={onStatusChange} />);

    expect(await screen.findByText('未连接')).toBeInTheDocument();
    expect(screen.getByText(/保存时间：暂无记录/)).toBeInTheDocument();
    expect(screen.getByText(/最近校验：尚未校验/)).toBeInTheDocument();
    // 不再只有警告：有可点的官方登录入口，且不出现旧的「请在桌面客户端完成」
    expect(screen.queryByText(/请在桌面客户端/)).not.toBeInTheDocument();
    expect(screen.queryByText(/配置Cookie|配Cookie/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /打开官方登录窗口/ }));

    await waitFor(() => expect(onStatusChange).toHaveBeenCalledWith(true));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledWith(
      '/ranking/hongguo-auth/login/start', {}, expect.anything(),
    );
    expect(api.get).toHaveBeenCalledWith(
      '/ranking/hongguo-auth/login/status', expect.anything(),
    );
  });

  it('等待中可取消登录；关弹窗也会取消未完成的官方登录', async () => {
    api.get.mockImplementation(async (url: string) => {
      if (url.endsWith('/login/status')) return { success: true, status: 'waiting', logged_in: false };
      return { success: true, logged_in: false };
    });
    api.post.mockResolvedValue({ success: true, status: 'waiting' });
    const onClose = vi.fn();
    render(<HongguoAuthModal open onClose={onClose} />);

    fireEvent.click(await screen.findByRole('button', { name: /打开官方登录窗口/ }));
    expect(await screen.findByRole('button', { name: /等待官方窗口登录/ })).toBeDisabled();
    expect(screen.getByText(/官方登录窗口已打开/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '取消登录' }));
    expect(await screen.findByText(/已取消官方登录/)).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith(
      '/ranking/hongguo-auth/login/cancel', {}, expect.anything(),
    );
    expect(onClose).not.toHaveBeenCalled();
  });

  it('官方登录窗口打开失败：明说原因，可重试', async () => {
    api.get.mockResolvedValue({ success: true, logged_in: false });
    api.post.mockResolvedValue({ success: false, status: 'failed', message: '官方登录窗口打开失败：缺少浏览器组件' });
    render(<HongguoAuthModal open onClose={vi.fn()} />);

    fireEvent.click(await screen.findByRole('button', { name: /打开官方登录窗口/ }));
    expect(await screen.findByText(/缺少浏览器组件/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /打开官方登录窗口/ })).not.toBeDisabled();
  });
});

describe('状态区与退出登录', () => {
  it('已连接显示保存/校验时间；退出先明示后果，确认后调 DELETE', async () => {
    api.get.mockResolvedValue({
      success: true, logged_in: true,
      saved_at: '2026-12-19T10:30:00', last_verified_at: '2026-12-19T11:45:00',
      needs_relogin: false,
    });
    api.delete.mockResolvedValue({ success: true, logged_in: false });
    const onStatusChange = vi.fn();
    render(<HongguoAuthModal open onClose={vi.fn()} onStatusChange={onStatusChange} />);

    expect(await screen.findByText('已连接')).toBeInTheDocument();
    expect(screen.getByText(/保存时间：2026-12-19 10:30/)).toBeInTheDocument();
    expect(screen.getByText(/最近校验：2026-12-19 11:45/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /退出登录/ }));
    // 明示后果后才出现确认按钮，此时还没调 DELETE
    expect(await screen.findByText(/红果榜单同步会暂停/)).toBeInTheDocument();
    expect(screen.getByText(/已同步入库的榜单数据不会被删除/)).toBeInTheDocument();
    expect(api.delete).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '确认退出' }));
    await waitFor(() => expect(onStatusChange).toHaveBeenCalledWith(false));
    expect(api.delete).toHaveBeenCalledWith('/ranking/hongguo-auth/cookie');
    expect(await screen.findByText('未连接')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /退出登录/ })).not.toBeInTheDocument();
  });

  it('needs_relogin：显示需重新登录 + 失效说明，入口变重新打开官方登录窗口', async () => {
    api.get.mockResolvedValue({
      success: true, logged_in: true,
      saved_at: '2026-12-18T09:00:00', last_verified_at: '2026-12-18T09:05:00',
      needs_relogin: true,
    });
    render(<HongguoAuthModal open onClose={vi.fn()} />);

    expect(await screen.findByText('需重新登录')).toBeInTheDocument();
    expect(screen.getByText(/已保存的登录状态已失效/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /重新打开官方登录窗口/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /退出登录/ })).toBeInTheDocument();
  });
});

describe('桌面壳：内置浏览器路径保留', () => {
  it('打开创作者中心切标签，登录后立即检测保存并关窗回调', async () => {
    let loggedInBrowser = false;
    const getSiteCookie = vi.fn(async () => (
      loggedInBrowser ? { ok: true, cookie: 'session=abc' } : { ok: false, cookie: '' }
    ));
    installShell(getSiteCookie);
    api.get.mockResolvedValue({ success: true, logged_in: false });
    api.post.mockResolvedValue({ success: true, logged_in: true, message: '红果短剧创作者账号已连接' });
    const onClose = vi.fn();
    const onStatusChange = vi.fn();
    render(<HongguoAuthModal open onClose={onClose} onStatusChange={onStatusChange} />);

    const openBtn = await screen.findByRole('button', { name: /打开创作者中心登录/ });
    expect(screen.queryByRole('button', { name: /打开官方登录窗口/ })).not.toBeInTheDocument();

    fireEvent.click(openBtn);
    expect(nav.registerPending).toHaveBeenCalledWith(
      'browser-hongguo-auth', expect.stringContaining('shortdramas.com'),
    );
    expect(nav.openTab).toHaveBeenCalledWith(expect.objectContaining({ kind: 'browser' }));
    expect(nav.navigate).toHaveBeenCalledWith('/browser/browser-hongguo-auth');

    loggedInBrowser = true;
    fireEvent.click(screen.getByRole('button', { name: /我已登录，立即检测/ }));
    await waitFor(() => expect(onStatusChange).toHaveBeenCalledWith(true));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledWith(
      '/ranking/hongguo-auth/cookie', { cookie: 'session=abc' }, expect.anything(),
    );
    // 桌面壳不走官方窗口端点
    expect(api.post).not.toHaveBeenCalledWith(
      '/ranking/hongguo-auth/login/start', expect.anything(), expect.anything(),
    );
  });
});
