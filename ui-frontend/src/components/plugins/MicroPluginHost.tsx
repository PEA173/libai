/**
 * 公共微插件沙盒宿主（MicroPluginHost）
 *
 * 统一承载工作台预览与已安装微插件（导航独立页 / 后续编辑器侧栏等）的隔离运行：
 * - 锁死 sandbox="allow-scripts"（严禁 allow-same-origin），配合离线 CSP + nonce 校验；
 * - 内置 AI 调用并发/预算（20 次/挂载会话）/连续失败 3 次熔断；
 * - 支持 paused（页签隐藏/切走即暂停并中止进行中的 AI 请求）与卸载清理；
 * - 预览态（preview）与已安装态（installed）存储空间隔离。
 */
import React, { useEffect, useMemo, useRef } from 'react';
import { App } from 'antd';
import { aiClient, unwrapData } from '../../api/client';
import { useNovelStore } from '../../stores/useNovelStore';

export interface MicroPluginRuntimeLog {
  level: 'error' | 'warn' | 'info';
  message: string;
  time: string;
}

export interface MicroPluginChapterDiffProposal {
  mode?: 'replace_selection' | 'replace_text' | 'insert_cursor' | 'append';
  targetText?: string;
  replacementText: string;
  reason?: string;
}

export interface MicroPluginContextHandlers {
  getBook?: () => Promise<Record<string, unknown> | null> | Record<string, unknown> | null;
  getChapter?: (opts?: { offset?: number; limit?: number }) => Promise<Record<string, unknown> | null> | Record<string, unknown> | null;
  getSelection?: () => Promise<{ text: string; from?: number; to?: number } | null> | { text: string; from?: number; to?: number } | null;
  /** 只读人物表（context.characters.read）；宿主未提供时桥接明示错误，不造假数据 */
  getCharacters?: () => Promise<unknown> | unknown;
  /** 只读大纲（context.outline.read）；同上 */
  getOutline?: () => Promise<unknown> | unknown;
  /** 只读字数/章节统计（context.stats.read）；同上 */
  getStats?: () => Promise<unknown> | unknown;
  /** 只读真书伏笔库（context.foreshadows.read）；同上，本地记录与真书库分开 */
  getForeshadows?: () => Promise<unknown> | unknown;
  proposeChapterWrite?: (proposal: MicroPluginChapterDiffProposal) => Promise<{ applied: boolean; reason?: string }>;
}

export interface MicroPluginHostProps {
  pluginId: string;
  title: string;
  html: string;
  fileContents?: Record<string, string>;
  permissions?: string[];
  novelContext?: Record<string, unknown> | null;
  contextHandlers?: MicroPluginContextHandlers;
  mode?: 'preview' | 'installed';
  nonce?: string;
  paused?: boolean;
  style?: React.CSSProperties;
  onRuntimeLog?: (entry: MicroPluginRuntimeLog) => void;
}

const SANDBOX_ATTR = 'allow-scripts' as const;
const MAX_AI_BUDGET_PER_SESSION = 20;
const MAX_CONSECUTIVE_AI_FAILURES = 3;

/** 权限人话清单：安装/槽位/抽屉处统一展示，未知权限如实标未知不美化 */
export const MICRO_PLUGIN_PERMISSION_LABELS: Record<string, string> = {
  'context.book.read': '只读作品信息',
  'context.chapter.read': '只读当前章节',
  'context.selection.read': '只读划词',
  'context.characters.read': '只读人物',
  'context.outline.read': '只读大纲',
  'context.stats.read': '只读字数统计',
  'context.foreshadows.read': '只读伏笔',
  'context.chapter.write': '写回正文（须你逐次确认）',
  'ai.chat': '调用 AI',
  storage: '插件本地存档',
  'ui.toast': '弹出提示',
  'clipboard.write': '写入剪贴板',
  'fs.read': '只读作品列表',
};

export function microPluginPermissionLabel(perm: string): string {
  return MICRO_PLUGIN_PERMISSION_LABELS[perm] ?? `未知权限（${perm}）`;
}

const CSP_META =
  '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; img-src data: blob:; font-src data:;" />';

/** 将工程内相对引用的 CSS/JS 内联进沙盒文档 */
export function inlineMicroPluginAssets(html: string, filesMap: Record<string, string>): string {
  let out = html;
  for (const [fname, content] of Object.entries(filesMap)) {
    if (fname === 'index.html' || fname === 'manifest.json') continue;
    const escapedName = fname.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (fname.endsWith('.css')) {
      const linkRe = new RegExp(`<link\\b[^>]*href=["'](?:\\.\\/)?${escapedName}["'][^>]*>`, 'gi');
      out = out.replace(linkRe, () => `<style>\n${content}\n</style>`);
    } else if (fname.endsWith('.js')) {
      const scriptRe = new RegExp(
        `<script\\b[^>]*src=["'](?:\\.\\/)?${escapedName}["'][^>]*>\\s*</script>`,
        'gi',
      );
      out = out.replace(scriptRe, () => `<script>\n${content}\n</script>`);
    }
  }
  return out;
}

/** 构造离线 CSP + 只读上下文 + window.libai RPC 桥 */
/** 按权限过滤注入上下文：无 book.read/fs.read 不注入作品信息，无 chapter.read 剥正文摘录 */
export function sanitizeNovelContext(
  novelContext: Record<string, unknown> | null,
  permissions: string[] = [],
): Record<string, unknown> | null {
  if (!novelContext) return null;
  const perms = new Set(permissions);
  if (!perms.has('context.book.read') && !perms.has('fs.read')) return null;
  if (perms.has('context.chapter.read')) return novelContext;
  const { firstChapterExcerpt: _excerpt, chapterExcerpt: _ce, ...rest } = novelContext as Record<string, unknown>;
  return rest;
}

export function buildMicroPluginSrcDoc(
  rawHtml: string,
  filesMap: Record<string, string>,
  nonce: string,
  novelContext: Record<string, unknown> | null,
  permissions: string[] = [],
): string {
  const mergedHtml = inlineMicroPluginAssets(rawHtml, filesMap);
  const safeCtxJson = JSON.stringify(sanitizeNovelContext(novelContext, permissions))
    .replace(/</g, '\\u003c')
    .replace(/>/g, '\\u003e')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
  const safeNonce = JSON.stringify(nonce);
  const bootstrap = `${CSP_META}<script>
(function(){
  try { Object.defineProperty(window, '__LIBAI_CONTEXT__', { value: Object.freeze(${safeCtxJson}), writable: false, configurable: false }); } catch (e) { console.warn('[sandbox] ctx failed', e); }
  var NONCE = ${safeNonce};
  var _pending = {};
  var _seq = 0;
  var origErr = console.error;
  function postRuntime(level, msg) {
    try { parent.postMessage({ __libaiPluginRuntime: true, nonce: NONCE, level: level, message: String(msg || '') }, '*'); } catch (err) { if (origErr) origErr.call(console, err); }
  }
  console.error = function () {
    try { postRuntime('error', Array.prototype.slice.call(arguments).join(' ')); } catch (err) { if (origErr) origErr.call(console, err); }
    return origErr.apply(console, arguments);
  };
  window.addEventListener('error', function (ev) {
    postRuntime('error', (ev && ev.message ? ev.message : 'Script error') + (ev && ev.lineno ? ' (line ' + ev.lineno + ')' : ''));
  });
  window.addEventListener('unhandledrejection', function (ev) {
    var reason = ev && ev.reason;
    postRuntime('error', 'Promise rejected: ' + (reason && reason.message ? reason.message : String(reason || 'unknown')));
  });
  function rpc(method, args) {
    return new Promise(function (resolve, reject) {
      var reqId = 'r_' + (++_seq) + '_' + Date.now();
      _pending[reqId] = { resolve: resolve, reject: reject };
      try {
        parent.postMessage({ __libaiPluginRpc: true, nonce: NONCE, reqId: reqId, method: method, args: args || {} }, '*');
      } catch (err) {
        delete _pending[reqId];
        reject(err);
      }
    });
  }
  window.addEventListener('message', function (ev) {
    var d = ev && ev.data;
    if (!d || d.__libaiPluginRpcReply !== true || d.nonce !== NONCE) return;
    var p = _pending[d.reqId];
    if (!p) return;
    delete _pending[d.reqId];
    if (d.error) p.reject(new Error(d.error));
    else p.resolve(d.result);
  });
  try {
    Object.defineProperty(window, 'libai', {
      value: Object.freeze({
        novels: Object.freeze({ list: function () { return rpc('novels.list', {}); } }),
        storage: Object.freeze({
          get: function (key) { return rpc('storage.get', { key: String(key || '') }); },
          set: function (key, value) { return rpc('storage.set', { key: String(key || ''), value: value }); },
          remove: function (key) { return rpc('storage.remove', { key: String(key || '') }); }
        }),
        ai: Object.freeze({
          chat: function (opts) { return rpc('ai.chat', opts || {}); }
        }),
        ui: Object.freeze({
          toast: function (message) { return rpc('ui.toast', { message: String(message || '') }); },
          theme: function () { return rpc('ui.theme', {}); }
        }),
        clipboard: Object.freeze({
          write: function (text) { return rpc('clipboard.write', { text: String(text || '') }); }
        }),
        context: Object.freeze({
          book: Object.freeze({ read: function () { return rpc('context.book.read', {}); } }),
          chapter: Object.freeze({
            read: function (opts) { return rpc('context.chapter.read', opts || {}); },
            write: function (proposal) { return rpc('context.chapter.write', proposal || {}); }
          }),
          selection: Object.freeze({ read: function () { return rpc('context.selection.read', {}); } }),
          characters: Object.freeze({ read: function () { return rpc('context.characters.read', {}); } }),
          outline: Object.freeze({ read: function () { return rpc('context.outline.read', {}); } }),
          stats: Object.freeze({ read: function () { return rpc('context.stats.read', {}); } }),
          foreshadows: Object.freeze({ read: function () { return rpc('context.foreshadows.read', {}); } })
        })
      }),
      writable: false,
      configurable: false
    });
  } catch (e) { console.warn('[sandbox] libai bridge failed', e); }
})();
</script>`;
  if (/<head[^>]*>/i.test(mergedHtml)) {
    return mergedHtml.replace(/<head[^>]*>/i, (m) => `${m}\n${bootstrap}`);
  }
  return `${bootstrap}\n${mergedHtml}`;
}

export const previewStoragePrefix = (pluginId: string) => `libai_plugin_preview:${pluginId}:`;
export const installedStoragePrefix = (pluginId: string) => `libai_plugin_data:${pluginId}:`;

/** 预览态存了多少条数据（安装时提示迁移用） */
export function countPreviewStorageKeys(pluginId: string): number {
  try {
    const prefix = previewStoragePrefix(pluginId);
    let n = 0;
    for (let i = 0; i < localStorage.length; i += 1) {
      if (localStorage.key(i)?.startsWith(prefix)) n += 1;
    }
    return n;
  } catch {
    return 0;
  }
}

/** 把预览数据迁到已安装空间（已存在的键不覆盖），返回迁移条数 */
export function migratePreviewStorage(pluginId: string): number {
  try {
    const from = previewStoragePrefix(pluginId);
    const to = installedStoragePrefix(pluginId);
    let moved = 0;
    const keys: string[] = [];
    for (let i = 0; i < localStorage.length; i += 1) {
      const k = localStorage.key(i);
      if (k?.startsWith(from)) keys.push(k);
    }
    for (const k of keys) {
      const target = `${to}${k.slice(from.length)}`;
      if (localStorage.getItem(target) == null) {
        localStorage.setItem(target, localStorage.getItem(k) ?? 'null');
        moved += 1;
      }
    }
    return moved;
  } catch {
    return 0;
  }
}

/**
 * 离线单文件导出：注入 localStorage 版 window.libai 垫片。
 * storage/ui.toast/clipboard/context.book 在离线文件里真能用；
 * novels/ai/章节上下文离线没有宿主，明确 reject 并说明，不假装可用。
 */
export function buildOfflineMicroPluginHtml(
  rawHtml: string,
  filesMap: Record<string, string>,
  pluginId: string,
  novelContext: Record<string, unknown> | null = null,
): string {
  const mergedHtml = inlineMicroPluginAssets(rawHtml, filesMap);
  const safeCtxJson = JSON.stringify(novelContext || null)
    .replace(/</g, '\\u003c')
    .replace(/>/g, '\\u003e');
  const safePrefix = JSON.stringify(`libai_plugin_offline:${pluginId}:`);
  const shim = `<script>
(function(){
  var PREFIX = ${safePrefix};
  try { Object.defineProperty(window, '__LIBAI_CONTEXT__', { value: Object.freeze(${safeCtxJson}), writable: false, configurable: false }); } catch (e) {}
  function offline(name) {
    return Promise.reject(new Error(name + ' 在离线导出文件里不可用（需要梨白宿主），其余功能不受影响'));
  }
  function toast(msg) {
    var el = document.createElement('div');
    el.textContent = String(msg || '');
    el.style.cssText = 'position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:CanvasText;color:Canvas;padding:8px 14px;border-radius:8px;font-size:13px';
    document.body.appendChild(el);
    setTimeout(function(){ el.remove(); }, 2600);
    return Promise.resolve({ ok: true });
  }
  try {
    Object.defineProperty(window, 'libai', {
      value: Object.freeze({
        novels: Object.freeze({ list: function () { return offline('novels.list'); } }),
        storage: Object.freeze({
          get: function (key) {
            try { var raw = localStorage.getItem(PREFIX + String(key || '')); return Promise.resolve(raw ? JSON.parse(raw) : null); }
            catch (e) { return Promise.reject(e); }
          },
          set: function (key, value) {
            try { localStorage.setItem(PREFIX + String(key || ''), JSON.stringify(value == null ? null : value)); return Promise.resolve({ ok: true }); }
            catch (e) { return Promise.reject(e); }
          },
          remove: function (key) {
            try { localStorage.removeItem(PREFIX + String(key || '')); return Promise.resolve({ ok: true }); }
            catch (e) { return Promise.reject(e); }
          }
        }),
        ai: Object.freeze({ chat: function () { return offline('ai.chat'); } }),
        ui: Object.freeze({
          toast: toast,
          theme: function () { return Promise.resolve({ dark: !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) }); }
        }),
        clipboard: Object.freeze({
          write: function (text) {
            if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(String(text || '')).then(function(){ return { ok: true }; });
            return offline('clipboard.write');
          }
        }),
        context: Object.freeze({
          book: Object.freeze({ read: function () { return Promise.resolve(window.__LIBAI_CONTEXT__ || null); } }),
          chapter: Object.freeze({
            read: function () { return offline('context.chapter.read'); },
            write: function () { return offline('context.chapter.write'); }
          }),
          selection: Object.freeze({ read: function () { return offline('context.selection.read'); } }),
          characters: Object.freeze({ read: function () { return offline('context.characters.read'); } }),
          outline: Object.freeze({ read: function () { return offline('context.outline.read'); } }),
          stats: Object.freeze({ read: function () { return offline('context.stats.read'); } }),
          foreshadows: Object.freeze({ read: function () { return offline('context.foreshadows.read'); } })
        })
      }),
      writable: false,
      configurable: false
    });
  } catch (e) { console.warn('[offline] libai shim failed', e); }
})();
</script>`;
  if (/<head[^>]*>/i.test(mergedHtml)) {
    return mergedHtml.replace(/<head[^>]*>/i, (m) => `${m}\n${shim}`);
  }
  return `${shim}\n${mergedHtml}`;
}

export const MicroPluginHost: React.FC<MicroPluginHostProps> = ({
  pluginId,
  title,
  html,
  fileContents = {},
  permissions = [],
  novelContext = null,
  contextHandlers,
  mode = 'installed',
  nonce,
  paused = false,
  style,
  onRuntimeLog,
}) => {
  const { message: antdMessage } = App.useApp();
  const { novels } = useNovelStore();
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const aiAbortRef = useRef<AbortController | null>(null);
  const aiStateRef = useRef<{ inFlight: boolean; calls: number; failures: number }>({
    inFlight: false,
    calls: 0,
    failures: 0,
  });
  const writeInFlightRef = useRef(false);
  const readInFlightRef = useRef<Map<string, Promise<unknown>>>(new Map());

  const hostNonce = useMemo(
    () => nonce || `${pluginId}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    [nonce, pluginId],
  );
  const sessionKey = useMemo(
    () => `${mode}_${pluginId}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    [mode, pluginId],
  );

  useEffect(() => {
    aiStateRef.current = { inFlight: false, calls: 0, failures: 0 };
    return () => {
      aiAbortRef.current?.abort();
      aiAbortRef.current = null;
    };
  }, [sessionKey]);

  useEffect(() => {
    if (paused) {
      aiAbortRef.current?.abort();
      aiAbortRef.current = null;
      aiStateRef.current.inFlight = false;
    }
  }, [paused]);

  useEffect(() => {
    const appendLog = (level: 'error' | 'warn' | 'info', msg: string) => {
      const now = new Date().toLocaleTimeString('zh-CN', { hour12: false });
      onRuntimeLog?.({ level, message: msg, time: now });
    };

    const replyRpc = (reqId: string, result: unknown, error?: string) => {
      try {
        iframeRef.current?.contentWindow?.postMessage(
          { __libaiPluginRpcReply: true, nonce: hostNonce, reqId, result, error },
          '*',
        );
      } catch (err) {
        console.warn('[MicroPluginHost] RPC 回包失败:', err);
      }
    };

    const storagePrefix = mode === 'preview' ? previewStoragePrefix(pluginId) : installedStoragePrefix(pluginId);

    const onMsg = async (ev: MessageEvent) => {
      if (!iframeRef.current || ev.source !== iframeRef.current.contentWindow) return;
      const d = ev.data;
      if (!d || d.nonce !== hostNonce) return;

      if (d.__libaiPluginRuntime === true) {
        appendLog(d.level === 'warn' ? 'warn' : 'error', String(d.message || ''));
        return;
      }

      if (d.__libaiPluginRpc === true) {
        const method = String(d.method || '');
        const args = d.args || {};
        const reqId = String(d.reqId || '');

        if (paused) {
          replyRpc(reqId, null, '插件当前处于后台暂停状态，已中止请求');
          return;
        }

        const perms = new Set(permissions);
        const requirePerm = (perm: string): boolean => {
          if (perms.has(perm)) return true;
          const errMsg = `插件未在 manifest.json 声明 ${perm} 权限，已拒绝调用 ${method}`;
          appendLog('warn', errMsg);
          replyRpc(reqId, null, errMsg);
          return false;
        };

        try {
          if (method === 'novels.list') {
            if (!requirePerm('fs.read')) return;
            const list = (novels || []).map((n) => ({
              id: n.id,
              title: n.title,
              description: n.description || '',
            }));
            appendLog('info', `window.libai.novels.list() -> ${list.length} 部作品`);
            replyRpc(reqId, { novels: list });
          } else if (method === 'storage.get') {
            if (!requirePerm('storage')) return;
            const raw = localStorage.getItem(`${storagePrefix}${String(args.key || '').slice(0, 128)}`);
            replyRpc(reqId, raw ? JSON.parse(raw) : null);
          } else if (method === 'storage.set') {
            if (!requirePerm('storage')) return;
            const key = String(args.key || '');
            if (!key || key.length > 128) {
              replyRpc(reqId, null, 'storage key 不能为空且不能超过 128 字符');
              return;
            }
            const serialized = JSON.stringify(args.value ?? null);
            if (serialized.length > 256 * 1024) {
              replyRpc(reqId, null, 'storage 单条数据不能超过 256KB');
              return;
            }
            localStorage.setItem(`${storagePrefix}${key}`, serialized);
            appendLog('info', `storage.set(${String(args.key || '')})`);
            replyRpc(reqId, { ok: true });
          } else if (method === 'storage.remove') {
            if (!requirePerm('storage')) return;
            localStorage.removeItem(`${storagePrefix}${String(args.key || '')}`);
            replyRpc(reqId, { ok: true });
          } else if (method === 'ui.toast') {
            if (!requirePerm('ui.toast')) return;
            antdMessage.info(String(args.message || '').slice(0, 120));
            replyRpc(reqId, { ok: true });
          } else if (method === 'ui.theme') {
            const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
            replyRpc(reqId, { dark: isDark });
          } else if (method === 'clipboard.write') {
            if (!requirePerm('clipboard.write')) return;
            await navigator.clipboard.writeText(String(args.text || '').slice(0, 100_000));
            replyRpc(reqId, { ok: true });
          } else if (method === 'context.book.read') {
            if (!requirePerm('context.book.read')) return;
            const bookData = contextHandlers?.getBook ? await contextHandlers.getBook() : novelContext;
            appendLog('info', 'window.libai.context.book.read()');
            replyRpc(reqId, bookData ?? null);
          } else if (method === 'context.chapter.read') {
            if (!requirePerm('context.chapter.read')) return;
            if (!contextHandlers?.getChapter) {
              replyRpc(reqId, null, '当前宿主槽位未提供章节上下文');
              return;
            }
            const chapData = await contextHandlers.getChapter({
              offset: typeof args.offset === 'number' ? args.offset : undefined,
              limit: typeof args.limit === 'number' ? args.limit : undefined,
            });
            appendLog('info', 'window.libai.context.chapter.read()');
            replyRpc(reqId, chapData ?? null);
          } else if (method === 'context.selection.read') {
            if (!requirePerm('context.selection.read')) return;
            if (!contextHandlers?.getSelection) {
              replyRpc(reqId, null, '当前宿主槽位未提供划词上下文');
              return;
            }
            const selData = await contextHandlers.getSelection();
            appendLog('info', 'window.libai.context.selection.read()');
            replyRpc(reqId, selData ?? { text: '' });
          } else if (
            method === 'context.characters.read' ||
            method === 'context.outline.read' ||
            method === 'context.stats.read' ||
            method === 'context.foreshadows.read'
          ) {
            if (!requirePerm(method)) return;
            const handler =
              method === 'context.characters.read'
                ? contextHandlers?.getCharacters
                : method === 'context.outline.read'
                  ? contextHandlers?.getOutline
                  : method === 'context.stats.read'
                    ? contextHandlers?.getStats
                    : contextHandlers?.getForeshadows;
            if (!handler) {
              const what =
                method === 'context.characters.read'
                  ? '人物'
                  : method === 'context.outline.read'
                    ? '大纲'
                    : method === 'context.stats.read'
                      ? '字数统计'
                      : '伏笔';
              replyRpc(reqId, null, `当前宿主槽位未提供${what}上下文（请在编辑器扩展里运行，或该槽位尚未接入）`);
              return;
            }
            // 同方法在飞去重：插件高频轮询不重复打人物/大纲/伏笔接口
            let pending = readInFlightRef.current.get(method);
            if (!pending) {
              pending = Promise.resolve().then(() => handler());
              readInFlightRef.current.set(method, pending);
              void pending.catch(() => {}).finally(() => {
                if (readInFlightRef.current.get(method) === pending) readInFlightRef.current.delete(method);
              });
            }
            const data = await pending;
            appendLog('info', `window.libai.${method}()`);
            replyRpc(reqId, data ?? null);
          } else if (method === 'context.chapter.write') {
            if (!requirePerm('context.chapter.write')) return;
            if (!contextHandlers?.proposeChapterWrite) {
              replyRpc(reqId, null, '当前宿主槽位不支持章节写回');
              return;
            }
            const replacementText = String(args.replacementText ?? args.text ?? '');
            if (!replacementText.trim()) {
              replyRpc(reqId, null, '提议写入的文本不能为空');
              return;
            }
            if (replacementText.length > 200_000) {
              replyRpc(reqId, null, '提议写入的文本超过 20 万字上限，已拒绝');
              return;
            }
            if (writeInFlightRef.current) {
              replyRpc(reqId, null, '已有写回确认弹窗等待处理，请先确认或取消上一条');
              return;
            }
            writeInFlightRef.current = true;
            let writeRes;
            try {
              writeRes = await contextHandlers.proposeChapterWrite({
              mode: args.mode,
              targetText: typeof args.targetText === 'string' ? args.targetText : undefined,
              replacementText,
              reason: typeof args.reason === 'string' ? args.reason.slice(0, 500) : undefined,
              });
            } finally {
              writeInFlightRef.current = false;
            }
            appendLog('info', `window.libai.context.chapter.write() -> ${writeRes.applied ? '已确认写回' : '已取消'}`);
            replyRpc(reqId, writeRes);
          } else if (method === 'ai.chat') {
            if (!requirePerm('ai.chat')) return;
            const st = aiStateRef.current;
            if (st.inFlight) {
              replyRpc(reqId, null, '当前插件已有 AI 请求正在运行，请等待完成');
              return;
            }
            if (st.failures >= MAX_CONSECUTIVE_AI_FAILURES) {
              replyRpc(reqId, null, 'AI 调用连续失败 3 次已自动熔断，请检查模型配置后重试');
              return;
            }
            if (st.calls >= MAX_AI_BUDGET_PER_SESSION) {
              replyRpc(reqId, null, `已达到单次挂载 AI 调用预算上限（${MAX_AI_BUDGET_PER_SESSION} 次）`);
              return;
            }
            st.inFlight = true;
            st.calls += 1;
            const controller = new AbortController();
            aiAbortRef.current = controller;
            try {
              const resp: any = await aiClient.post(
                `/plugins/workbench/${encodeURIComponent(pluginId)}/bridge/ai`,
                {
                  prompt: String(args.prompt || ''),
                  temperature: typeof args.temperature === 'number' ? args.temperature : 0.7,
                  session_key: sessionKey,
                  // 预览态未安装也可调 AI（后端按 preview 读工作台清单）；
                  // 已安装态只认已安装副本，未安装后端如实 404
                  mode,
                },
                { signal: controller.signal, timeout: 95000 },
              );
              st.failures = 0;
              const text = unwrapData(resp)?.text ?? '';
              appendLog('info', `window.libai.ai.chat() -> ${text.length} 字符（${st.calls}/${MAX_AI_BUDGET_PER_SESSION}）`);
              replyRpc(reqId, { text });
            } catch (aiErr: any) {
              st.failures += 1;
              throw aiErr;
            } finally {
              st.inFlight = false;
              if (aiAbortRef.current === controller) {
                aiAbortRef.current = null;
              }
            }
          } else {
            replyRpc(reqId, null, `未知宿主能力：${method}`);
          }
        } catch (err: any) {
          const msg = err?.code === 'ERR_CANCELED'
            ? '插件 AI 请求已取消'
            : (err?.response?.data?.detail || err?.message || '宿主能力调用失败');
          appendLog('error', `${method} 失败: ${msg}`);
          replyRpc(reqId, null, msg);
        }
      }
    };

    window.addEventListener('message', onMsg);
    return () => window.removeEventListener('message', onMsg);
  }, [antdMessage, contextHandlers, hostNonce, mode, novelContext, novels, onRuntimeLog, paused, permissions, pluginId, sessionKey]);

  // paused 只拒 RPC 并中止 AI，不卸载 iframe：专注隐藏/切页签后插件状态真保留
  const sandboxedSrcDoc = useMemo(() => {
    const htmlEntry = fileContents['index.html'] || html || '';
    if (!htmlEntry) return '';
    return buildMicroPluginSrcDoc(htmlEntry, fileContents, hostNonce, novelContext, permissions);
  }, [fileContents, hostNonce, html, novelContext, permissions]);

  return (
    <iframe
      ref={iframeRef}
      key={`${pluginId}-${hostNonce}`}
      title={title}
      srcDoc={sandboxedSrcDoc}
      sandbox={SANDBOX_ATTR}
      referrerPolicy="no-referrer"
      style={{
        width: '100%',
        height: '100%',
        border: 'none',
        background: 'var(--ds-surface)',
        ...style,
      }}
    />
  );
};

export default MicroPluginHost;
