/**
 * credentialAutofill.ts — 内置浏览器密码库、自动填充与站点登录状态桥接
 *
 * - 桌面端（Electron）：通过 preload IPC 读写系统级 DPAPI 加密密码库（safeStorage）
 *   以及 webview 独立分区的真实 Cookie 登录态；
 * - 自动填充：在 <webview> 内使用原生 value setter + input/change 事件，兼容 React / Vue / 原生表单。
 */
import type { WebviewController } from './webviewPool';

export interface SavedCredential {
  id: string;
  origin: string;
  siteName: string;
  username: string;
  password: string;
  updatedAt: number;
}

export interface SiteLoginInfo {
  domain: string;
  loggedIn: boolean;
  cookieCount: number;
  authCookieCount: number;
}

export interface ActiveLoginSite {
  domain: string;
  cookieCount: number;
  authCookieCount: number;
}

export interface BrowserLoginStatus {
  ok: boolean;
  current: SiteLoginInfo;
  activeSites: ActiveLoginSite[];
}

export interface DetectedPageCredential {
  hasPasswordField: boolean;
  username: string;
  password: string;
  origin: string;
  title: string;
}

interface VaultShellApi {
  vaultList?: (filterOrigin?: string) => Promise<SavedCredential[]>;
  vaultSave?: (payload: {
    origin: string;
    siteName?: string;
    username: string;
    password: string;
  }) => Promise<{ ok: boolean; id?: string; error?: string }>;
  vaultDelete?: (id: string) => Promise<{ ok: boolean; error?: string }>;
  getBrowserLoginStatus?: (currentUrl?: string) => Promise<BrowserLoginStatus>;
  clearSiteCookies?: (domainOrUrl: string) => Promise<{ ok: boolean; removed?: number }>;
}

function getShellVault(): VaultShellApi | null {
  if (typeof window === 'undefined') return null;
  const s = (window as unknown as { __LIZUI_SHELL__?: VaultShellApi }).__LIZUI_SHELL__;
  return s && typeof s === 'object' ? s : null;
}

export function extractOrigin(rawUrl: string): string {
  try {
    const u = new URL(String(rawUrl || '').trim());
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
    return u.origin;
  } catch {
    return '';
  }
}

export async function listVaultCredentials(filterOrigin?: string): Promise<SavedCredential[]> {
  const shell = getShellVault();
  if (shell?.vaultList) {
    try {
      const rows = await shell.vaultList(filterOrigin);
      return Array.isArray(rows) ? rows : [];
    } catch (err) {
      console.warn('[BrowserVault] 读取密码库失败:', err);
      return [];
    }
  }
  return [];
}

export async function saveVaultCredential(payload: {
  origin: string;
  siteName?: string;
  username: string;
  password: string;
}): Promise<{ ok: boolean; id?: string; error?: string }> {
  const shell = getShellVault();
  if (!shell?.vaultSave) {
    return { ok: false, error: '当前运行环境不支持系统级加密密码库' };
  }
  try {
    return await shell.vaultSave(payload);
  } catch (err) {
    console.warn('[BrowserVault] 保存密码失败:', err);
    return { ok: false, error: '保存失败，请稍后重试' };
  }
}

export async function deleteVaultCredential(id: string): Promise<boolean> {
  const shell = getShellVault();
  if (!shell?.vaultDelete) return false;
  try {
    const res = await shell.vaultDelete(id);
    return Boolean(res?.ok);
  } catch (err) {
    console.warn('[BrowserVault] 删除密码失败:', err);
    return false;
  }
}

export async function fetchBrowserLoginStatus(currentUrl?: string): Promise<BrowserLoginStatus> {
  const empty: BrowserLoginStatus = {
    ok: false,
    current: { domain: '', loggedIn: false, cookieCount: 0, authCookieCount: 0 },
    activeSites: [],
  };
  const shell = getShellVault();
  if (!shell?.getBrowserLoginStatus) return empty;
  try {
    const res = await shell.getBrowserLoginStatus(currentUrl);
    return res && typeof res === 'object' ? res : empty;
  } catch (err) {
    console.warn('[BrowserVault] 查询登录状态失败:', err);
    return empty;
  }
}

export async function clearSiteLoginStatus(domainOrUrl: string): Promise<boolean> {
  const shell = getShellVault();
  if (!shell?.clearSiteCookies) return false;
  try {
    const res = await shell.clearSiteCookies(domainOrUrl);
    return Boolean(res?.ok);
  } catch (err) {
    console.warn('[BrowserVault] 清除站点登录态失败:', err);
    return false;
  }
}

/** 在当前 webview 页面内检测登录表单及用户已输入的账号密码 */
export async function detectPageLoginForm(
  controller: WebviewController | null,
): Promise<DetectedPageCredential | null> {
  if (!controller?.executeJavaScript) return null;
  const script = `(() => {
    try {
      const isVisible = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
        const rect = el.getBoundingClientRect();
        return rect.width > 20 && rect.height > 12;
      };
      const pwdInputs = Array.from(document.querySelectorAll('input[type="password"]')).filter(isVisible);
      const cached = window.__LIBAI_LAST_LOGIN__ || null;
      if (pwdInputs.length === 0) {
        if (cached && cached.username && cached.password) {
          return {
            hasPasswordField: false,
            username: String(cached.username || ''),
            password: String(cached.password || ''),
            origin: String(cached.origin || location.origin || ''),
            title: String(document.title || ''),
          };
        }
        return { hasPasswordField: false, username: '', password: '', origin: location.origin || '', title: document.title || '' };
      }
      const pwdEl = pwdInputs[0];
      const scope = pwdEl.form || pwdEl.closest('form') || document;
      const userCandidates = Array.from(
        scope.querySelectorAll('input[type="text"], input[type="email"], input[type="tel"], input:not([type])')
      ).filter((el) => isVisible(el) && !el.disabled && !el.readOnly);
      const userEl = userCandidates.find((el) => {
        const hint = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.placeholder || '') + ' ' + (el.autocomplete || '')).toLowerCase();
        return /(user|account|login|email|mail|phone|mobile|tel|name|账号|手机|邮箱|用户)/.test(hint);
      }) || userCandidates[0] || null;
      const username = String(userEl?.value || cached?.username || '').trim();
      const password = String(pwdEl?.value || cached?.password || '');
      return {
        hasPasswordField: true,
        username,
        password,
        origin: location.origin || '',
        title: document.title || '',
      };
    } catch {
      return null;
    }
  })()`;
  try {
    const res = await controller.executeJavaScript<DetectedPageCredential | null>(script);
    return res && typeof res === 'object' ? res : null;
  } catch {
    return null;
  }
}

/** 注入轻量级监听：用户在网页（含动态弹出的 SPA 登录窗）输入或提交登录表单时捕获账号密码，并写入 sessionStorage 防止登录后跳转丢失 */
export async function installPageCredentialWatcher(controller: WebviewController | null): Promise<void> {
  if (!controller?.executeJavaScript) return;
  const script = `(() => {
    try {
      if (window.__LIBAI_LOGIN_WATCHER__) return true;
      window.__LIBAI_LOGIN_WATCHER__ = true;
      const STORAGE_KEY = '__LIBAI_PENDING_SAVE__';
      const isVisible = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
        const rect = el.getBoundingClientRect();
        return rect.width > 16 && rect.height > 10;
      };
      const readCurrentPair = () => {
        const pwds = Array.from(document.querySelectorAll('input[type="password"]')).filter((el) => el.value && el.value.length > 0);
        if (pwds.length === 0) return null;
        const pwdEl = pwds.find(isVisible) || pwds[0];
        const scope = pwdEl.form || pwdEl.closest('form') || pwdEl.closest('[role="dialog"], .modal, .login, .auth') || document;
        const users = Array.from(
          scope.querySelectorAll('input[type="text"], input[type="email"], input[type="tel"], input:not([type])')
        ).filter((el) => el !== pwdEl && el.value && el.value.trim().length > 0 && el.value.trim().length < 160);
        const userEl = users.find((el) => {
          const hint = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.placeholder || '') + ' ' + (el.autocomplete || '')).toLowerCase();
          return /(user|account|login|email|mail|phone|mobile|tel|name|账号|手机|邮箱|用户)/.test(hint);
        }) || users.find(isVisible) || users[0];
        if (!userEl || !pwdEl.value) return null;
        return {
          origin: location.origin || '',
          siteName: document.title || location.hostname || '',
          username: userEl.value.trim(),
          password: pwdEl.value,
          ts: Date.now(),
        };
      };
      const stash = (markSubmitted) => {
        const pair = readCurrentPair();
        if (!pair) return;
        window.__LIBAI_LAST_LOGIN__ = pair;
        if (markSubmitted) {
          window.__LIBAI_PENDING_SAVE__ = pair;
          try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(pair)); } catch (err) { console.warn('[credentialAutofill] sessionStorage.setItem failed:', err); }
        }
      };
      document.addEventListener('input', () => stash(false), true);
      document.addEventListener('change', () => stash(true), true);
      document.addEventListener('submit', () => stash(true), true);
      document.addEventListener('click', (e) => {
        const target = e.target && e.target.closest ? e.target.closest('button, input[type="submit"], [role="button"], a') : null;
        if (!target) return;
        const txt = String(target.innerText || target.value || '').trim().toLowerCase();
        if (target.type === 'submit' || /(登录|登錄|sign in|log in|login|提交|确认|下一步)/.test(txt)) {
          stash(true);
        }
      }, true);
      return true;
    } catch {
      return false;
    }
  })()`;
  try {
    await controller.executeJavaScript(script);
  } catch {
    // 非法页面（about:blank / 跨域未就绪）静默跳过
  }
}

/** 读取并消费页面捕获到的待保存账号密码（兼容 SPA 弹窗与登录后跳转） */
export async function consumePendingPageCredential(
  controller: WebviewController | null,
): Promise<{ origin: string; siteName: string; username: string; password: string } | null> {
  if (!controller?.executeJavaScript) return null;
  const script = `(() => {
    try {
      const STORAGE_KEY = '__LIBAI_PENDING_SAVE__';
      let item = window.__LIBAI_PENDING_SAVE__ || null;
      if (!item) {
        const raw = sessionStorage.getItem(STORAGE_KEY);
        if (raw) item = JSON.parse(raw);
      }
      if (!item || !item.username || !item.password) return null;
      window.__LIBAI_PENDING_SAVE__ = null;
      try { sessionStorage.removeItem(STORAGE_KEY); } catch (err) { console.warn('[credentialAutofill] sessionStorage.removeItem failed:', err); }
      return {
        origin: String(item.origin || location.origin || ''),
        siteName: String(item.siteName || document.title || location.hostname || ''),
        username: String(item.username),
        password: String(item.password),
      };
    } catch {
      return null;
    }
  })()`;
  try {
    const res = await controller.executeJavaScript<{ origin: string; siteName: string; username: string; password: string } | null>(script);
    return res && res.username && res.password ? res : null;
  } catch {
    return null;
  }
}

/** 将已保存账号密码自动填充到当前网页表单（兼容 React/Vue 受控组件） */
export async function autofillPageLoginForm(
  controller: WebviewController | null,
  username: string,
  password: string,
): Promise<{ ok: boolean; filledFields: number }> {
  if (!controller?.executeJavaScript) return { ok: false, filledFields: 0 };
  const payloadJson = JSON.stringify({ username, password });
  const script = `(() => {
    try {
      const { username, password } = ${payloadJson};
      const isVisible = (el) => {
        if (!el) return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
        const rect = el.getBoundingClientRect();
        return rect.width > 20 && rect.height > 12;
      };
      const setNativeValue = (el, value) => {
        const proto = window.HTMLInputElement.prototype;
        const desc = Object.getOwnPropertyDescriptor(proto, 'value');
        if (desc && desc.set) desc.set.call(el, value);
        else el.value = value;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        el.dispatchEvent(new Event('blur', { bubbles: true }));
      };
      const pwdInputs = Array.from(document.querySelectorAll('input[type="password"]')).filter(isVisible);
      const pwdEl = pwdInputs[0] || null;
      const scope = (pwdEl && (pwdEl.form || pwdEl.closest('form'))) || document;
      const userCandidates = Array.from(
        scope.querySelectorAll('input[type="text"], input[type="email"], input[type="tel"], input:not([type])')
      ).filter((el) => isVisible(el) && !el.disabled && !el.readOnly);
      const userEl = userCandidates.find((el) => {
        const hint = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.placeholder || '') + ' ' + (el.autocomplete || '')).toLowerCase();
        return /(user|account|login|email|mail|phone|mobile|tel|name|账号|手机|邮箱|用户)/.test(hint);
      }) || userCandidates[0] || null;
      let filled = 0;
      if (userEl && username) {
        setNativeValue(userEl, username);
        filled += 1;
      }
      if (pwdEl && password) {
        setNativeValue(pwdEl, password);
        filled += 1;
      }
      return { ok: filled > 0, filledFields: filled };
    } catch {
      return { ok: false, filledFields: 0 };
    }
  })()`;
  try {
    const res = await controller.executeJavaScript<{ ok: boolean; filledFields: number }>(script);
    return res && typeof res === 'object' ? res : { ok: false, filledFields: 0 };
  } catch {
    return { ok: false, filledFields: 0 };
  }
}
