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
export function buildMicroPluginSrcDoc(
  rawHtml: string,
  filesMap: Record<string, string>,
  nonce: string,
  novelContext: Record<string, unknown> | null,
): string {
  const mergedHtml = inlineMicroPluginAssets(rawHtml, filesMap);
  const safeCtxJson = JSON.stringify(novelContext || null)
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
          selection: Object.freeze({ read: function () { return rpc('context.selection.read', {}); } })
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

    const storagePrefix = mode === 'preview' ? `libai_plugin_preview:${pluginId}:` : `libai_plugin_data:${pluginId}:`;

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
            const raw = localStorage.getItem(`${storagePrefix}${String(args.key || '')}`);
            replyRpc(reqId, raw ? JSON.parse(raw) : null);
          } else if (method === 'storage.set') {
            if (!requirePerm('storage')) return;
            localStorage.setItem(`${storagePrefix}${String(args.key || '')}`, JSON.stringify(args.value ?? null));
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
            await navigator.clipboard.writeText(String(args.text || ''));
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
            const writeRes = await contextHandlers.proposeChapterWrite({
              mode: args.mode,
              targetText: typeof args.targetText === 'string' ? args.targetText : undefined,
              replacementText,
              reason: typeof args.reason === 'string' ? args.reason : undefined,
            });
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
                  sessionKey,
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

  const sandboxedSrcDoc = useMemo(() => {
    if (paused) return '';
    const htmlEntry = fileContents['index.html'] || html || '';
    if (!htmlEntry) return '';
    return buildMicroPluginSrcDoc(htmlEntry, fileContents, hostNonce, novelContext);
  }, [fileContents, hostNonce, html, novelContext, paused]);

  return (
    <iframe
      ref={iframeRef}
      key={`${pluginId}-${hostNonce}-${paused ? 'paused' : 'live'}`}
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
