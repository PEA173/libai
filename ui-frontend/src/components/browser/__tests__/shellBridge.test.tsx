// @vitest-environment jsdom
/**
 * 壳检测的钉子（T-328）
 *
 * 「桌面壳」与「系统浏览器里打开」是两条完全不同的渲染分支，判据只有一个：
 * preload 注入的 window.__LIZUI_SHELL__。这里钉三件事：
 *  1. 没有标记 → 必须拿到 null（web 模式不能被误判成 Electron，否则 canvas 降级分支被吃掉）
 *  2. 标记形状不对（kind 不是 electron）→ 同样当 web 处理，不认来路不明的对象
 *  3. 地址栏输入的本地解析：网址给网址、搜索词给必应、本机地址用 http 而不是 https
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  SHELL_GLOBAL_KEY,
  __resetShellSubscriptionsForTest,
  isElectronShell,
  readShellBridge,
  shellAddressTarget,
  subscribeShellOpenInNewTab,
  subscribeShellOpenInNewTabFallback,
} from '../shellBridge';

function installShell(extra: Record<string, unknown> = {}) {
  (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY] = {
    kind: 'electron',
    version: '45.2.1',
    ...extra,
  };
}

afterEach(() => {
  __resetShellSubscriptionsForTest();
  delete (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY];
});

describe('壳标记（preload → 页面）', () => {
  it('web 模式：没有标记时 window.__LIZUI_SHELL__ 是 undefined，判据返回 null', () => {
    expect((window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY]).toBeUndefined();
    expect(readShellBridge()).toBeNull();
    expect(isElectronShell()).toBe(false);
  });

  it('桌面壳：kind=electron 时判据成立，版本号可读', () => {
    installShell();
    expect(isElectronShell()).toBe(true);
    expect(readShellBridge()?.version).toBe('45.2.1');
  });

  it('形状不对的标记一律当 web（kind 不是 electron / 不是对象）', () => {
    (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY] = { kind: 'tauri' };
    expect(readShellBridge()).toBeNull();
    (window as unknown as Record<string, unknown>)[SHELL_GLOBAL_KEY] = 'electron';
    expect(readShellBridge()).toBeNull();
  });

  it('新窗口订阅：web 模式是空订阅（返回可调用的取消函数），壳模式能收到 url 且能退订', () => {
    const emptyOff = subscribeShellOpenInNewTab(() => undefined);
    expect(typeof emptyOff).toBe('function');
    emptyOff();

    const handler = vi.fn();
    const holder: { handler?: (url: string) => void } = {};
    const off = vi.fn();
    installShell({
      onOpenInNewTab: (cb: (url: string) => void) => {
        holder.handler = cb;
        return off;
      },
    });

    const unsubscribe = subscribeShellOpenInNewTab(handler);
    // 用类型断言拿回调：闭包里赋值，TS 在调用点会把变量收窄成 null
    (holder.handler as unknown as (url: string) => void)('https://example.com/x');
    expect(handler).toHaveBeenCalledWith('https://example.com/x');
    unsubscribe();
    expect(off).toHaveBeenCalled();
  });

  /**
   * 2026-12-11 现场（设置页点「下载 GGUF」毫无反应）：
   * 主进程 deny 掉 target=_blank 后只发一条 IPC，而只有内置浏览器标签在订阅。
   * 用户不在浏览器页 → 没有承接方 → 链接静默死掉。这里钉住兜底：
   * 无人承接时交给系统浏览器，绝不静默。
   */
  it('没有内置浏览器承接时，新窗口请求落到兜底（系统浏览器），且兜底只吃「无人接」的那一份', () => {
    const holder: { handler?: (url: string) => void } = {};
    installShell({
      onOpenInNewTab: (cb: (url: string) => void) => {
        holder.handler = cb;
        return () => undefined;
      },
    });

    const push = (url: string) => (holder.handler as unknown as (u: string) => void)(url);
    const fallback = vi.fn();
    const offFallback = subscribeShellOpenInNewTabFallback(fallback);

    push('https://modelscope.cn/api/v1/models/x/y/repo?FilePath=a.gguf');
    expect(fallback).toHaveBeenCalledTimes(1);

    // 内置浏览器标签一挂上，链接就该回到应用内新标签，不再打扰系统浏览器
    const inApp = vi.fn();
    const offInApp = subscribeShellOpenInNewTab(inApp);
    push('https://example.com/in-app');
    expect(inApp).toHaveBeenCalledWith('https://example.com/in-app');
    expect(fallback).toHaveBeenCalledTimes(1);

    // 标签卸载后，兜底重新接管
    offInApp();
    push('https://example.com/after-unmount');
    expect(fallback).toHaveBeenCalledTimes(2);

    offFallback();
  });
});

describe('地址栏输入 → 目标网址（桌面壳没有后端 probe，只能本地判）', () => {
  it('带协议的照抄', () => {
    expect(shellAddressTarget('https://a.example/p?q=1')).toBe('https://a.example/p?q=1');
    expect(shellAddressTarget('about:blank')).toBe('about:blank');
  });

  it('像主机名的补 https', () => {
    expect(shellAddressTarget('example.com')).toBe('https://example.com');
    expect(shellAddressTarget('www.example.com/a/b')).toBe('https://www.example.com/a/b');
  });

  it('本机地址补 http（127.0.0.1 / localhost 上跑的都是 http）', () => {
    expect(shellAddressTarget('localhost:5200')).toBe('http://localhost:5200');
    expect(shellAddressTarget('127.0.0.1:8000/api')).toBe('http://127.0.0.1:8000/api');
  });

  it('搜索词走必应（不拼成不存在的域名）', () => {
    expect(shellAddressTarget('梨最好食')).toBe(
      `https://www.bing.com/search?q=${encodeURIComponent('梨最好食')}`,
    );
    expect(shellAddressTarget('   ')).toBe('');
  });
});
