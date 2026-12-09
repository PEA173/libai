/**
 * AI ↔ 桌面内置 <webview> 的执行桥。
 *
 * 后端通过 /ws/notifications 下发固定 action，dispatcher 调到这里。
 * 这里不接受网页/模型传来的任意 JavaScript：仅实现白名单动作，
 * 页面脚本是内置常量，参数通过 JSON 序列化注入。
 */
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import { getWebviewPool, type WebviewController } from './webviewPool';

export interface WebviewBridgeResult {
  success: boolean;
  data?: Record<string, unknown>;
  error?: string;
}

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

type NavigateFn = (path: string) => void;
let appNavigate: NavigateFn | null = null;

/** 由挂载在 Router 内的 GlobalMessageListener 注入，保证激活标签走 React Router。 */
export function registerWebviewBridgeNavigate(fn: NavigateFn | null): void {
  appNavigate = fn;
}

function isElectron(): boolean {
  return typeof window !== 'undefined' && Boolean((window as unknown as {
    __LIZUI_SHELL__?: { kind?: string };
  }).__LIZUI_SHELL__);
}

function normalizeSessionId(raw: unknown): string {
  let sid = String(raw || '').trim();
  if (sid.startsWith('browser:')) sid = sid.slice('browser:'.length);
  return sid;
}

function activeBrowserSessionId(): string {
  const path = window.location.pathname;
  if (path.startsWith('/browser/')) {
    const fromPath = decodeURIComponent(path.slice('/browser/'.length).split('/')[0] || '');
    if (fromPath) return fromPath;
  }
  const tabs = useEditorTabsStore.getState().tabs.filter((tab) => tab.kind === 'browser');
  return tabs.length > 0 ? tabs[tabs.length - 1].id : '';
}

function resolveSessionId(raw: unknown): string {
  return normalizeSessionId(raw) || activeBrowserSessionId();
}

async function waitForController(sid: string, timeoutMs = 1200): Promise<WebviewController | null> {
  const pool = getWebviewPool();
  const deadline = Date.now() + timeoutMs;
  while (Date.now() <= deadline) {
    const entry = (pool as unknown as {
      entries?: Map<string, { controller?: WebviewController | null; webview?: unknown }>;
    }).entries?.get(sid);
    if (entry?.controller && entry.webview) return entry.controller;
    await sleep(80);
  }
  return null;
}

function tabState(sid: string, ctl: WebviewController, extra: Record<string, unknown> = {}) {
  return {
    session_id: sid,
    url: ctl.getURL(),
    title: ctl.getTitle(),
    transport: 'electron_webview',
    ...extra,
  };
}

const DIGEST_SCRIPT = `(options) => {
  const text = document.body ? (document.body.innerText || '') : '';
  let hash = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  let selectorMatches = 0;
  if (options && options.selector) {
    try { selectorMatches = document.querySelectorAll(String(options.selector)).length; }
    catch { selectorMatches = -1; }
  }
  const expectedText = options && options.expected_text ? String(options.expected_text) : '';
  return {
    url: location.href,
    title: document.title || '',
    ready_state: document.readyState,
    text_length: text.length,
    child_count: document.querySelectorAll('*').length,
    text_hash: String(hash >>> 0),
    resource_count: performance.getEntriesByType ? performance.getEntriesByType('resource').length : 0,
    selector_matches: selectorMatches,
    text_found: expectedText ? text.includes(expectedText) : false,
  };
}`;

const SNAPSHOT_SCRIPT = `(maxCount) => {
  const selectors = 'button, a, input, select, textarea, [role="button"], [role="link"], [contenteditable="true"]';
  const nodes = Array.from(document.querySelectorAll(selectors));
  const results = [];
  for (let i = 0; i < nodes.length && results.length < maxCount; i += 1) {
    const el = nodes[i];
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    if (rect.width <= 0 || rect.height <= 0 || style.visibility === 'hidden' || style.display === 'none') continue;
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
    const text = (el.innerText || el.value || el.getAttribute('placeholder') || el.getAttribute('aria-label') || '').trim().slice(0, 100);
    const ref = 'e' + (results.length + 1);
    el.setAttribute('data-ai-ref', ref);
    results.push({
      ref,
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role') || '',
      text,
      type: el.type || null,
      placeholder: el.getAttribute('placeholder') || '',
      id: el.id || null,
      className: String(el.className || '').slice(0, 100),
      href: el.getAttribute('href') || null,
      selector: '[data-ai-ref="' + ref + '"]',
    });
  }
  return results;
}`;

const PAGE_TEXT_SCRIPT = `(maxChars) => {
  const main = document.querySelector('article, main, [role="main"]') || document.body;
  const text = (main ? (main.innerText || '') : '').replace(/\\n{3,}/g, '\\n\\n');
  const headings = Array.from(document.querySelectorAll('h1,h2,h3')).slice(0, 60).map((h) => ({
    level: Number(h.tagName.slice(1)),
    text: String(h.innerText || '').trim().slice(0, 200),
  })).filter((h) => h.text);
  return { content: text.slice(0, maxChars), total_length: text.length, headings };
}`;

const EXTRACT_ROWS_SCRIPT = `([selector, fields, limit]) => {
  const nodes = Array.from(document.querySelectorAll(selector)).slice(0, limit);
  const readText = (el) => String((el.innerText || el.textContent || '')).trim();
  return nodes.map((el) => {
    const row = {};
    for (const [key, spec] of Object.entries(fields || {})) {
      const name = String(spec || '');
      let value = '';
      if (name === '@text') value = readText(el);
      else if (name === '@href') value = el.getAttribute('href') || '';
      else if (name === '@value') value = el.value !== undefined ? String(el.value) : '';
      else if (name.startsWith('attr:')) value = el.getAttribute(name.slice(5)) || '';
      else {
        const inner = el.querySelector(name);
        value = inner ? readText(inner) : '';
      }
      row[key] = value;
    }
    return row;
  });
}`;

async function evaluate<T>(ctl: WebviewController, script: string, arg?: unknown): Promise<T> {
  if (!ctl.executeJavaScript) throw new Error('当前标签不支持页面读取');
  const expression = arg === undefined ? `(${script})()` : `(${script})(${JSON.stringify(arg)})`;
  const result = await ctl.executeJavaScript<T>(expression);
  if (result === null || result === undefined) throw new Error('页面脚本没有返回结果');
  return result;
}

async function ensureSession(rawSid: unknown, url = '', activate = true): Promise<{ sid: string; ctl: WebviewController }> {
  const requested = normalizeSessionId(rawSid);
  let sid = requested || activeBrowserSessionId();
  if (!sid && url) sid = `ai_tab_${Date.now().toString(36)}`;
  if (!sid) throw new Error('当前没有打开的内置浏览器标签');

  const tabPath = `/browser/${encodeURIComponent(sid)}`;
  const tabs = useEditorTabsStore.getState().tabs;
  if (!tabs.some((tab) => tab.kind === 'browser' && tab.id === sid)) {
    useEditorTabsStore.getState().openTab({
      // 与 BrowserTab 保持一致：key/id 都是裸 sessionId。
      key: sid,
      kind: 'browser',
      id: sid,
      path: tabPath,
      title: '内置浏览器',
    });
  }
  if (activate && window.location.pathname !== tabPath) {
    if (appNavigate) appNavigate(tabPath);
    else {
      window.history.replaceState(window.history.state, '', tabPath);
      window.dispatchEvent(new PopStateEvent('popstate'));
    }
  }

  const ctl = await waitForController(sid, 4000);
  if (!ctl) throw new Error('浏览器标签尚未就绪');
  return { sid, ctl };
}

export const webviewAgentBridge = {
  available(): boolean {
    return isElectron();
  },

  status(): Record<string, unknown> {
    const path = window.location.pathname;
    const activeSid = path.startsWith('/browser/') ? normalizeSessionId(path.slice('/browser/'.length).split('/')[0]) : '';
    const tabs = useEditorTabsStore.getState().tabs
      .filter((tab) => tab.kind === 'browser')
      .map((tab) => ({ session_id: tab.id, title: tab.title, active: tab.id === activeSid }));
    return { available: isElectron(), active_session_id: activeSid, tabs };
  },

  async openUrl(params: Record<string, unknown>): Promise<WebviewBridgeResult> {
    try {
      const url = String(params.url || '').trim();
      if (!/^https?:\/\//i.test(url)) return { success: false, error: '仅支持 http/https 网址' };
      const activate = params.switch_to_tab !== false;
      const { sid, ctl } = await ensureSession(params.session_id, '', activate);
      if (activate) ctl.focus();
      // 控制器已经拿到，直接导航可避免“标签刚挂载、React 导航监听尚未注册”时丢事件。
      ctl.loadURL(url);
      const deadline = Date.now() + Math.min(15000, Math.max(3000, Number(params.timeout_ms) || 12000));
      let lastUrl = ctl.getURL();
      while (Date.now() < deadline) {
        await sleep(250);
        lastUrl = ctl.getURL();
        if (/^https?:\/\//i.test(lastUrl) && !/about:blank/i.test(lastUrl)) break;
      }
      return { success: true, data: tabState(sid, ctl, { requested_url: url, loaded_url: lastUrl }) };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : String(error) };
    }
  },

  async listTabs(): Promise<WebviewBridgeResult> {
    const status = this.status();
    return { success: true, data: { ...status, total: Array.isArray(status.tabs) ? status.tabs.length : 0 } };
  },

  async readPage(params: Record<string, unknown>): Promise<WebviewBridgeResult> {
    try {
      const { sid, ctl } = await ensureSession(params.session_id);
      const maxChars = Math.max(500, Math.min(30000, Number(params.max_chars) || 6000));
      const page = await evaluate<{ content: string; total_length: number; headings: unknown[] }>(
        ctl, PAGE_TEXT_SCRIPT, maxChars,
      );
      return { success: true, data: tabState(sid, ctl, page) };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : String(error) };
    }
  },

  async snapshot(params: Record<string, unknown>): Promise<WebviewBridgeResult> {
    try {
      const { sid, ctl } = await ensureSession(params.session_id);
      const maxElements = Math.max(1, Math.min(200, Number(params.max_elements) || 50));
      const elements = await evaluate<Array<Record<string, unknown>>>(ctl, SNAPSHOT_SCRIPT, maxElements);
      return {
        success: true,
        data: tabState(sid, ctl, { element_count: elements.length, elements }),
      };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : String(error) };
    }
  },

  async observe(params: Record<string, unknown>): Promise<WebviewBridgeResult> {
    try {
      const { sid, ctl } = await ensureSession(params.session_id);
      const raw = await evaluate<Record<string, unknown>>(ctl, DIGEST_SCRIPT, {
        selector: String(params.selector || ''),
        expected_text: String(params.expected_text || ''),
      });
      let elements: Array<Record<string, unknown>> = [];
      if (params.include_elements !== false) {
        const maxElements = Math.max(1, Math.min(200, Number(params.max_elements) || 20));
        elements = await evaluate<Array<Record<string, unknown>>>(ctl, SNAPSHOT_SCRIPT, maxElements);
      }
      return {
        success: true,
        data: {
          ...tabState(sid, ctl),
          ...raw,
          element_count: elements.length,
          elements,
        },
      };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : String(error) };
    }
  },

  async interact(params: Record<string, unknown>): Promise<WebviewBridgeResult> {
    try {
      const { sid, ctl } = await ensureSession(params.session_id);
      const action = String(params.action || '').toLowerCase();
      const ref = String(params.ref || '').trim();
      const value = String(params.value ?? '');
      const selector = ref ? `[data-ai-ref="${ref.replace(/[^a-zA-Z0-9_-]/g, '')}"]` : '';
      const before = await evaluate<Record<string, unknown>>(ctl, DIGEST_SCRIPT, {});

      if (action === 'click') {
        if (!selector) return { success: false, error: 'click 需要元素 ref' };
        const clicked = await evaluate<boolean>(ctl, `(sel) => {
          const el = document.querySelector(sel);
          if (!el) return false;
          el.scrollIntoView({ block: 'center', inline: 'center' });
          el.click();
          return true;
        }`, selector);
        if (!clicked) return { success: false, error: `元素 ${ref} 不存在，请重新 snapshot` };
      } else if (action === 'type') {
        if (!selector) return { success: false, error: 'type 需要元素 ref' };
        const filled = await evaluate<boolean>(ctl, `([sel, nextValue]) => {
          const el = document.querySelector(sel);
          if (!el) return false;
          el.focus();
          const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
          const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
          if (setter) setter.call(el, nextValue); else el.value = nextValue;
          el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: nextValue }));
          el.dispatchEvent(new Event('change', { bubbles: true }));
          return true;
        }`, [selector, value]);
        if (!filled) return { success: false, error: `元素 ${ref} 不存在，请重新 snapshot` };
      } else if (action === 'scroll') {
        await evaluate<boolean>(ctl, `(delta) => { window.scrollBy(0, delta); return true; }`, Number(params.scroll_y) || 300);
      } else if (action === 'press') {
        // 只允许少量导航/确认键，不把任意组合键注入用户页面。
        const key = value || 'Enter';
        const allowed = new Set(['Enter', 'Escape', 'Tab', 'ArrowDown', 'ArrowUp', 'PageDown', 'PageUp']);
        if (!allowed.has(key)) return { success: false, error: `不支持的按键：${key}` };
        if (!ctl.sendInputEvent) return { success: false, error: '当前标签不支持真实键盘事件' };
        const keyCode = key === 'Enter' ? 'Enter' : key === 'Escape' ? 'Escape' : key === 'Tab' ? 'Tab' : key;
        await ctl.sendInputEvent({ type: 'keyDown', keyCode });
        await ctl.sendInputEvent({ type: 'keyUp', keyCode });
      } else if (action === 'wait') {
        await sleep(Math.max(50, Math.min(5000, Number(params.wait_ms) || 500)));
      } else {
        return { success: false, error: `不支持的动作：${action}` };
      }

      await sleep(250);
      const after = await evaluate<Record<string, unknown>>(ctl, DIGEST_SCRIPT, {});
      return {
        success: true,
        data: { ...tabState(sid, ctl), action, ref, before, after },
      };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : String(error) };
    }
  },

  async extract(params: Record<string, unknown>): Promise<WebviewBridgeResult> {
    try {
      const { sid, ctl } = await ensureSession(params.session_id);
      const selector = String(params.selector || '').trim();
      const fields = params.fields && typeof params.fields === 'object' ? params.fields : {};
      const limit = Math.max(1, Math.min(100, Number(params.max_items) || 10));
      if (!selector || Object.keys(fields).length === 0) {
        return { success: false, error: 'selector+fields 抽取需要选择器和字段映射' };
      }
      const items = await evaluate<Array<Record<string, unknown>>>(
        ctl, EXTRACT_ROWS_SCRIPT, [selector, fields, limit],
      );
      return { success: true, data: tabState(sid, ctl, { count: items.length, items, mode: 'selector' }) };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : String(error) };
    }
  },

  async screenshot(params: Record<string, unknown>): Promise<WebviewBridgeResult> {
    try {
      const entry = (getWebviewPool() as unknown as {
        entries?: Map<string, { webview?: { capturePage?: () => Promise<{ toPNG: () => Uint8Array }> } }>;
      }).entries?.get(resolveSessionId(params.session_id));
      const webview = entry?.webview;
      if (!webview?.capturePage) return { success: false, error: '当前桌面版本不支持网页截图' };
      const image = await webview.capturePage();
      const bytes = image.toPNG();
      let binary = '';
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {
        binary += String.fromCharCode(...Array.from(bytes.subarray(i, i + chunk)));
      }
      return {
        success: true,
        data: { png_base64: window.btoa(binary), bytes: bytes.length, format: 'png' },
      };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : String(error) };
    }
  },
};
