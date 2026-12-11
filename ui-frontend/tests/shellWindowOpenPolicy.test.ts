/**
 * 桌面壳主进程策略的钉子（T-328）
 *
 * main.mjs 一 import electron 就只能在 Electron 运行时里跑，普通 vitest 加载不了。
 * 所以「新窗口该去哪 / webview 允许带什么偏好」这两条判断被抽到零依赖的
 * desktop/windowOpenPolicy.mjs，这里直接单测它；再对 main.mjs / preload.mjs
 * 做一次装配检查（关键钩子还在不在），防止有人把接线删了而策略测试依然全绿。
 */
import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  OPEN_IN_NEW_TAB_CHANNEL,
  WEBVIEW_PARTITION,
  buildContextMenuTemplate,
  decideWindowOpen,
  isHttpUrl,
  sanitizeWebviewPreferences,
} from '../../desktop/windowOpenPolicy.mjs';

const read = (rel: string) => readFileSync(fileURLToPath(new URL(`../../desktop/${rel}`, import.meta.url)), 'utf8');

describe('window.open / target=_blank 落点', () => {
  it('http(s) 一律「不开原生窗口 + 交回渲染层」（应用内新标签）', () => {
    for (const disposition of ['foreground-tab', 'background-tab', 'new-window', 'default']) {
      expect(decideWindowOpen('https://example.com/a', disposition)).toEqual({
        action: 'deny',
        url: 'https://example.com/a',
        reason: 'in-app-tab',
        disposition,
      });
    }
    expect(decideWindowOpen('  http://127.0.0.1:5200/  ').url).toBe('http://127.0.0.1:5200/');
  });

  it('空地址与非 http(s) 协议被拦下，不会变成系统窗口', () => {
    expect(decideWindowOpen('')).toMatchObject({ action: 'deny', url: '', reason: 'empty' });
    expect(decideWindowOpen('mailto:a@b.c')).toMatchObject({
      action: 'deny',
      url: '',
      reason: 'blocked-scheme',
    });
    expect(decideWindowOpen('javascript:alert(1)')).toMatchObject({ reason: 'blocked-scheme' });
    expect(decideWindowOpen('file:///C:/x')).toMatchObject({ reason: 'blocked-scheme' });
  });

  it('isHttpUrl 只认 http/https', () => {
    expect(isHttpUrl('https://a.b')).toBe(true);
    expect(isHttpUrl('about:blank')).toBe(false);
    expect(isHttpUrl(undefined as unknown as string)).toBe(false);
  });
});

describe('will-attach-webview 的安全收窄', () => {
  it('preload 被删掉，危险开关被钉成 false，contextIsolation 强制开', () => {
    const { webPreferences, allowed } = sanitizeWebviewPreferences(
      { preload: '/evil.js', nodeIntegration: true, contextIsolation: false },
      { src: 'https://example.com/' },
    );
    expect(allowed).toBe(true);
    expect('preload' in webPreferences).toBe(false);
    expect(webPreferences.nodeIntegration).toBe(false);
    expect(webPreferences.nodeIntegrationInSubFrames).toBe(false);
    expect(webPreferences.contextIsolation).toBe(true);
    expect(webPreferences.sandbox).toBe(true);
    expect(webPreferences.partition).toBe(WEBVIEW_PARTITION);
    // PDF 需要插件位：Chromium 的 PDF 阅读器是插件（本机实测仍无内嵌阅读器，见 docs）
    expect(webPreferences.plugins).toBe(true);
    // 标签全量保活之后，隐藏标签一律降频（页面不卸载，只是计时器/rAF 变慢）
    expect(webPreferences.backgroundThrottling).toBe(true);
    expect(
      sanitizeWebviewPreferences({ backgroundThrottling: false }, {}).webPreferences.backgroundThrottling,
    ).toBe(true);
  });

  it('分区固定成 persist 那个（登录态要能跨标签保留）', () => {
    expect(sanitizeWebviewPreferences({ partition: 'persist:lizui-browser' }, {}).webPreferences.partition).toBe(
      WEBVIEW_PARTITION,
    );
    expect(sanitizeWebviewPreferences({ partition: 'temp-1' }, {}).webPreferences.partition).toBe(
      WEBVIEW_PARTITION,
    );
  });

  it('src 只允许 http(s) / about:blank', () => {
    expect(sanitizeWebviewPreferences({}, { src: 'https://a.b' }).allowed).toBe(true);
    expect(sanitizeWebviewPreferences({}, { src: 'about:blank' }).allowed).toBe(true);
    expect(sanitizeWebviewPreferences({}, { src: '' }).allowed).toBe(true);
    expect(sanitizeWebviewPreferences({}, { src: 'file:///C:/Windows' })).toMatchObject({
      allowed: false,
      reason: 'blocked-src',
    });
    expect(sanitizeWebviewPreferences({}, { src: 'javascript:void 0' }).allowed).toBe(false);
  });
});

describe('右键菜单模板（Electron 没有浏览器默认右键菜单，得自己造）', () => {
  it('基础项永远是 后退/前进/重新加载 + 分隔线', () => {
    const template = buildContextMenuTemplate({}, { canGoBack: true, canGoForward: false });
    const labels = template.filter((i) => i.label).map((i) => i.label);
    expect(labels.slice(0, 3)).toEqual(['后退', '前进', '重新加载']);
    expect(template.some((i) => i.type === 'separator')).toBe(true);
    expect(labels).toContain('全选');
    // 前进不可用时要如实禁用（不能点了没反应还显示可用）
    expect(template.find((i) => i.id === 'forward')?.enabled).toBe(false);
  });

  it('选中文字 → 有「复制」；链接 → 有「在新标签页中打开链接」；输入框 → 有剪切/粘贴', () => {
    const withSelection = buildContextMenuTemplate({ selectionText: '你好' }, {});
    expect(withSelection.some((i) => i.id === 'copy' && i.role === 'copy')).toBe(true);

    const withLink = buildContextMenuTemplate({ linkURL: 'https://a.b/c' }, {});
    expect(withLink.some((i) => i.id === 'open-link-in-new-tab')).toBe(true);
    expect(withLink.some((i) => i.id === 'copy-link-address')).toBe(true);

    const editable = buildContextMenuTemplate(
      { isEditable: true, editFlags: { canCut: true, canPaste: false } },
      {},
    );
    expect(editable.find((i) => i.id === 'cut')?.enabled).toBe(true);
    expect(editable.find((i) => i.id === 'paste')?.enabled).toBe(false);
  });
});

describe('装配检查（main.mjs / preload.mjs / package.json）', () => {
  it('主进程接了四个钩子：新窗口策略、下载、证书错误、webview 校验', () => {
    const main = read('main.mjs');
    expect(main).toContain('setWindowOpenHandler');
    expect(main).toContain('web-contents-created');
    expect(main).toContain("'will-download'");
    expect(main).toContain("'certificate-error'");
    expect(main).toContain("'will-attach-webview'");
    // 证书错误「只告警不拦」= callback(true)
    expect(main).toMatch(/certificate-error[\s\S]{0,400}callback\(true\)/);
  });

  it('窗口偏好：webviewTag 开、contextIsolation 开、nodeIntegration 关', () => {
    const main = read('main.mjs');
    expect(main).toMatch(/webviewTag:\s*true/);
    expect(main).toMatch(/contextIsolation:\s*true/);
    expect(main).toMatch(/nodeIntegration:\s*false/);
  });

  it('preload 只暴露 __LIZUI_SHELL__，不把 ipcRenderer 递给页面', () => {
    const preload = read('preload.mjs');
    expect(preload).toContain('contextBridge.exposeInMainWorld');
    expect(preload).toContain('__LIZUI_SHELL__');
    expect(preload).toContain('onOpenInNewTab');
    // 通道名必须与主进程策略里的常量一致（各写一份字符串迟早漂移）
    expect(preload).toContain(OPEN_IN_NEW_TAB_CHANNEL);
    // 页面拿不到 ipcRenderer：没有任何 expose 出去的 ipc 对象
    expect(preload).not.toMatch(/exposeInMainWorld\([^)]*ipcRenderer/);
    expect(preload).not.toMatch(/exposeInMainWorld\(\s*['"]ipc/);
  });

  it('desktop/package.json 依赖保持最小集（打包必需 + 自动更新），且有 dev / build 脚本', () => {
    const pkg = JSON.parse(read('package.json')) as {
      scripts: Record<string, string>;
      devDependencies: Record<string, string>;
      dependencies?: Record<string, string>;
    };
    // 允许清单，不是「随便加」：Electron 运行时要的东西越少越好。
    //   @electron/fuses —— 打包后关掉 RunAsNode / 打开 ASAR 完整性（scripts/afterPackFuses.mjs）
    //   electron-updater —— 应用内检查更新
    expect(Object.keys(pkg.devDependencies).sort()).toEqual(['@electron/fuses', 'electron', 'electron-builder']);
    expect(Object.keys(pkg.dependencies ?? {}).sort()).toEqual(['electron-updater']);
    expect(pkg.scripts.dev).toBeTruthy();
    expect(pkg.scripts.build).toBeTruthy();
  });
});
