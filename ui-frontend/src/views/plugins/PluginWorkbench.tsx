import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Button,
  Empty,
  Input,
  Modal,
  Popconfirm,
  Segmented,
  Space,
  Spin,
  Switch,
  Tag,
  Tooltip,
  Typography,
  message as antdMessage,
} from 'antd';
import client, { aiClient } from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';
import { useNovelStore } from '@/stores/useNovelStore';

const { Text } = Typography;

interface StaticCheckItem {
  name: string;
  ok: boolean;
  detail: string;
}

interface StaticCheckBundle {
  passed: boolean;
  checks: StaticCheckItem[];
}

interface MicroPluginSummary {
  id: string;
  name: string;
  description: string;
  category: string;
  version: string;
  permissions?: string[];
  builtin: boolean;
  corrupted?: boolean;
  fileCount?: number;
  file_count?: number;
  hasHtml?: boolean;
  has_html?: boolean;
  updatedAt?: string;
  updated_at?: string;
}

interface MicroPluginHistoryItem {
  version: string;
  prompt: string;
  summary: string;
  checks?: StaticCheckItem[];
  passed?: boolean;
  hasSnapshot?: boolean;
  has_snapshot?: boolean;
  timestamp: string;
}

interface MicroPluginDetail extends MicroPluginSummary {
  html: string;
  files: string[];
  fileContents?: Record<string, string>;
  file_contents?: Record<string, string>;
  history: MicroPluginHistoryItem[];
  checks?: StaticCheckBundle;
  snapshots?: string[];
}

interface RuntimeLogEntry {
  level: 'error' | 'warn' | 'info';
  message: string;
  time: string;
}

const QUICK_PROMPTS = [
  '优化视觉排版与卡片间距，支持暗色与浅色切换按钮',
  '使用 window.libai.storage 持久保存用户输入的数据，支持重置和导出 JSON',
  '调用 window.libai.novels.list() 读取书架作品并生成联动面板',
  '适配 390px 手机端单列流畅交互，防止文字溢出截断',
];

const CSP_META =
  '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; img-src data: blob:; font-src data:;" />';

/** 将工程内相对引用的 CSS/JS 内联进预览沙盒，保证多文件工程直接可预览 */
function inlineLocalAssets(html: string, filesMap: Record<string, string>): string {
  let out = html;
  for (const [fname, content] of Object.entries(filesMap)) {
    if (fname === 'index.html' || fname === 'manifest.json') continue;
    const escapedName = fname.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (fname.endsWith('.css')) {
      const linkRe = new RegExp(`<link\\b[^>]*href=["'](?:\\.\\/)?${escapedName}["'][^>]*>`, 'gi');
      out = out.replace(linkRe, `<style>\n${content}\n</style>`);
    } else if (fname.endsWith('.js')) {
      const scriptRe = new RegExp(`<script\\b[^>]*src=["'](?:\\.\\/)?${escapedName}["'][^>]*>\\s*</script>`, 'gi');
      out = out.replace(scriptRe, `<script>\n${content}\n</script>`);
    }
  }
  return out;
}

/** 向预览 srcDoc 注入严格离线 CSP、只读作品上下文、`window.libai` 宿主能力桥与报错采集 */
function buildSandboxedSrcDoc(
  rawHtml: string,
  filesMap: Record<string, string>,
  nonce: string,
  novelContext: Record<string, unknown> | null,
): string {
  const mergedHtml = inlineLocalAssets(rawHtml, filesMap);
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
  function report(level, msg) {
    try { window.parent.postMessage({ __libaiPluginRuntime: true, nonce: NONCE, level: level, message: String(msg || '') }, '*'); } catch (e) { if (origErr) origErr.call(console, e); }
  }
  function rpc(method, args) {
    return new Promise(function(resolve, reject) {
      var reqId = 'r_' + (++_seq) + '_' + Date.now();
      _pending[reqId] = { resolve: resolve, reject: reject };
      try {
        window.parent.postMessage({ __libaiPluginRpc: true, nonce: NONCE, reqId: reqId, method: method, args: args || {} }, '*');
      } catch (e) {
        delete _pending[reqId];
        reject(new Error('宿主桥接通信失败'));
      }
    });
  }
  window.addEventListener('message', function(ev) {
    var d = ev.data;
    if (!d || d.__libaiPluginRpcReply !== true || d.nonce !== NONCE) return;
    var p = _pending[d.reqId];
    if (!p) return;
    delete _pending[d.reqId];
    if (d.error) p.reject(new Error(d.error));
    else p.resolve(d.result);
  });
  window.libai = Object.freeze({
    version: 1,
    preview: true,
    novels: {
      list: function() { return rpc('novels.list', {}); }
    },
    ai: {
      chat: function(params) { return rpc('ai.chat', params || {}); }
    },
    storage: {
      get: function(key) { return rpc('storage.get', { key: key }); },
      set: function(key, value) { return rpc('storage.set', { key: key, value: value }); },
      remove: function(key) { return rpc('storage.remove', { key: key }); }
    },
    clipboard: {
      write: function(text) { return rpc('clipboard.write', { text: text }); }
    },
    ui: {
      toast: function(message) { return rpc('ui.toast', { message: message }); },
      theme: function() { return rpc('ui.theme', {}); }
    }
  });
  window.addEventListener('error', function(ev) {
    report('error', (ev && ev.message ? ev.message : '脚本运行异常') + (ev && ev.lineno ? ' (行 ' + ev.lineno + ')' : ''));
  });
  window.addEventListener('unhandledrejection', function(ev) {
    var reason = ev && ev.reason ? (ev.reason.message || String(ev.reason)) : '未处理的 Promise 异常';
    report('error', reason);
  });
  console.error = function() {
    report('error', Array.prototype.slice.call(arguments).map(String).join(' '));
    if (origErr) return origErr.apply(console, arguments);
  };
})();
</script>`;
  if (/<head\b[^>]*>/i.test(mergedHtml)) {
    return mergedHtml.replace(/<head\b[^>]*>/i, (m) => `${m}\n${bootstrap}`);
  }
  return `${bootstrap}\n${mergedHtml}`;
}

export const PluginWorkbench: React.FC<{ onInstalled?: () => void }> = ({ onInstalled }) => {
  const novels = useNovelStore((s) => s.novels);
  const currentNovel = useNovelStore((s) => s.currentNovel);
  const chapters = useNovelStore((s) => s.chapters);
  const currentChapter = useNovelStore((s) => s.currentChapter);

  const [items, setItems] = useState<MicroPluginSummary[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [selectedId, setSelectedId] = useState<string>('');
  const [detail, setDetail] = useState<MicroPluginDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [prompt, setPrompt] = useState('');
  const [refImages, setRefImages] = useState<string[]>([]);
  const [generating, setGenerating] = useState(false);
  const [savingCode, setSavingCode] = useState(false);
  const [installing, setInstalling] = useState(false);

  const [activeFile, setActiveFile] = useState<string>('index.html');
  const [codeDraft, setCodeDraft] = useState('');
  const [rightTab, setRightTab] = useState<'preview' | 'code' | 'console'>('preview');
  const [viewport, setViewport] = useState<'desktop' | 'mobile'>('desktop');
  const [bindNovel, setBindNovel] = useState(true);
  const [previewNonce, setPreviewNonce] = useState(() => `n_${Date.now()}`);
  const [runtimeLogs, setRuntimeLogs] = useState<RuntimeLogEntry[]>([]);

  // 新建插件弹窗
  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [newDesc, setNewDesc] = useState('');
  const [newCategory, setNewCategory] = useState('自定义工具');
  const [creating, setCreating] = useState(false);

  // 新建工程文件弹窗
  const [newFileOpen, setNewFileOpen] = useState(false);
  const [newFileName, setNewFileName] = useState('');

  // 竞态与取消控制 refs
  const loadSeqRef = useRef(0);
  const selectedIdRef = useRef('');
  const deletedIdsRef = useRef<Set<string>>(new Set());
  const abortCtrlRef = useRef<AbortController | null>(null);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);

  useEffect(() => {
    return () => {
      abortCtrlRef.current?.abort();
    };
  }, []);

  const detailFileContents = useMemo(() => {
    const rawMap = detail?.fileContents ?? detail?.file_contents ?? {};
    if (detail?.html && !rawMap['index.html']) {
      return { ...rawMap, 'index.html': detail.html };
    }
    return rawMap;
  }, [detail]);

  const savedActiveContent = detailFileContents[activeFile] ?? (activeFile === 'index.html' ? detail?.html || '' : '');
  const isDirty = Boolean(detail && codeDraft !== savedActiveContent);
  const checksPassed = Boolean(detail?.checks?.passed);

  // 监听沙盒 iframe 上报的运行时错误与 window.libai 宿主 RPC 调用
  useEffect(() => {
    const replyRpc = (reqId: string, result: unknown, error?: string) => {
      try {
        iframeRef.current?.contentWindow?.postMessage(
          { __libaiPluginRpcReply: true, nonce: previewNonce, reqId, result, error },
          '*',
        );
      } catch (err) {
        console.warn('[PluginWorkbench] RPC 回包失败:', err);
      }
    };

    const appendLog = (level: 'error' | 'warn' | 'info', msg: string) => {
      const now = new Date().toLocaleTimeString('zh-CN', { hour12: false });
      setRuntimeLogs((prev) => [...prev.slice(-29), { level, message: msg, time: now }]);
    };

    const onMsg = async (ev: MessageEvent) => {
      if (!iframeRef.current || ev.source !== iframeRef.current.contentWindow) return;
      const d = ev.data;
      if (!d || d.nonce !== previewNonce) return;

      if (d.__libaiPluginRuntime === true) {
        appendLog(d.level === 'warn' ? 'warn' : 'error', String(d.message || ''));
        return;
      }

      if (d.__libaiPluginRpc === true && detail) {
        const method = String(d.method || '');
        const args = d.args || {};
        const reqId = String(d.reqId || '');
        const perms = new Set(detail.permissions || []);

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
            const key = `libai_plugin_preview:${detail.id}:${String(args.key || '')}`;
            const raw = localStorage.getItem(key);
            replyRpc(reqId, raw ? JSON.parse(raw) : null);
          } else if (method === 'storage.set') {
            if (!requirePerm('storage')) return;
            const key = `libai_plugin_preview:${detail.id}:${String(args.key || '')}`;
            localStorage.setItem(key, JSON.stringify(args.value ?? null));
            appendLog('info', `storage.set(${String(args.key || '')})`);
            replyRpc(reqId, { ok: true });
          } else if (method === 'storage.remove') {
            if (!requirePerm('storage')) return;
            const key = `libai_plugin_preview:${detail.id}:${String(args.key || '')}`;
            localStorage.removeItem(key);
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
          } else if (method === 'ai.chat') {
            if (!requirePerm('ai.chat')) return;
            const resp: any = await aiClient.post(`/plugins/workbench/${encodeURIComponent(detail.id)}/bridge/ai`, {
              prompt: String(args.prompt || ''),
              temperature: typeof args.temperature === 'number' ? args.temperature : 0.7,
            });
            const text = resp?.data?.data?.text ?? '';
            appendLog('info', `window.libai.ai.chat() -> ${text.length} 字符`);
            replyRpc(reqId, { text });
          } else {
            replyRpc(reqId, null, `未知宿主能力：${method}`);
          }
        } catch (err: any) {
          const msg = err?.response?.data?.detail || err?.message || '宿主能力调用失败';
          appendLog('error', `${method} 失败: ${msg}`);
          replyRpc(reqId, null, msg);
        }
      }
    };

    window.addEventListener('message', onMsg);
    return () => window.removeEventListener('message', onMsg);
  }, [previewNonce, detail, novels]);

  const novelContextPayload = useMemo(() => {
    if (!bindNovel || !currentNovel) return null;
    const rawContent = currentChapter?.content || '';
    const plainExcerpt = rawContent.replace(/<[^>]+>/g, '\n').replace(/\n{2,}/g, '\n').trim().slice(0, 1500);
    return {
      novelTitle: currentNovel.title || '',
      novelSummary: currentNovel.description || '',
      chaptersCount: Array.isArray(chapters) ? chapters.length : 0,
      firstChapterExcerpt: plainExcerpt,
    };
  }, [bindNovel, currentNovel, chapters, currentChapter]);

  const sandboxedSrcDoc = useMemo(() => {
    const htmlEntry = detailFileContents['index.html'] || detail?.html || '';
    if (!htmlEntry) return '';
    return buildSandboxedSrcDoc(htmlEntry, detailFileContents, previewNonce, novelContextPayload);
  }, [detailFileContents, detail?.html, previewNonce, novelContextPayload]);

  const loadList = useCallback(async (preferId?: string) => {
    setLoadingList(true);
    try {
      const resp: any = await client.get('/plugins/workbench/list');
      const arr: MicroPluginSummary[] = Array.isArray(resp?.data?.data) ? resp.data.data : [];
      // 清除列表中现存（或同名重建）的 ID，避免删除守卫误伤后续生成
      arr.forEach((x) => deletedIdsRef.current.delete(x.id));
      setItems(arr);
      const nextId = preferId || selectedIdRef.current || (arr[0]?.id ?? '');
      if (nextId && arr.some((x) => x.id === nextId)) {
        setSelectedId(nextId);
      } else if (arr.length > 0) {
        setSelectedId(arr[0].id);
      } else {
        setSelectedId('');
        setDetail(null);
        setCodeDraft('');
      }
    } catch (err) {
      console.error('[PluginWorkbench] 加载微插件列表失败:', err);
      antdMessage.error('加载微插件列表失败，请稍后再试');
    } finally {
      setLoadingList(false);
    }
  }, []);

  const loadDetail = useCallback(async (slug: string) => {
    if (!slug) return;
    const seq = ++loadSeqRef.current;
    setLoadingDetail(true);
    try {
      const resp: any = await client.get(`/plugins/workbench/${encodeURIComponent(slug)}`);
      if (seq !== loadSeqRef.current) return;
      const d: MicroPluginDetail | null = resp?.data?.data ?? null;
      if (d) {
        setDetail(d);
        setActiveFile('index.html');
        setCodeDraft(d.html || '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}_${seq}`);
      }
    } catch (err) {
      if (seq !== loadSeqRef.current) return;
      console.error('[PluginWorkbench] 加载微插件详情失败:', err);
      antdMessage.error('加载微插件详情失败，请稍后再试');
    } finally {
      if (seq === loadSeqRef.current) setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  useEffect(() => {
    if (selectedId) {
      void loadDetail(selectedId);
    }
  }, [selectedId, loadDetail]);

  const requestSelectPlugin = (nextId: string) => {
    if (nextId === selectedId) return;
    if (isDirty) {
      Modal.confirm({
        title: '当前源码有未保存修改',
        content: '切换微插件将丢弃尚未保存的源码草稿，确定继续切换吗？',
        okText: '放弃草稿并切换',
        cancelText: '留在这里',
        zIndex: DS_Z.modal,
        onOk: () => setSelectedId(nextId),
      });
      return;
    }
    setSelectedId(nextId);
  };

  const requestSwitchFile = (fname: string) => {
    if (fname === activeFile) return;
    const applySwitch = () => {
      setActiveFile(fname);
      setCodeDraft(detailFileContents[fname] ?? '');
    };
    if (isDirty) {
      Modal.confirm({
        title: `${activeFile} 有未保存修改`,
        content: '切换文件将丢弃当前编辑草稿，确定切换吗？',
        okText: '放弃并切换',
        cancelText: '继续编辑',
        zIndex: DS_Z.modal,
        onOk: applySwitch,
      });
      return;
    }
    applySwitch();
  };

  const handleCreate = async () => {
    if (!newName.trim()) {
      antdMessage.warning('请先填写微插件名称');
      return;
    }
    setCreating(true);
    try {
      const resp: any = await client.post('/plugins/workbench/create', {
        name: newName.trim(),
        description: newDesc.trim(),
        category: newCategory.trim() || '自定义工具',
      });
      const created = resp?.data?.data;
      setCreateOpen(false);
      setNewName('');
      setNewDesc('');
      antdMessage.success('微插件已创建');
      await loadList(created?.id);
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '创建微插件失败，请稍后再试');
    } finally {
      setCreating(false);
    }
  };

  const handleUploadRefImages = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const remain = Math.max(0, 2 - refImages.length);
    if (remain === 0) {
      antdMessage.warning('最多附带 2 张参考截图');
      return;
    }
    Array.from(files).slice(0, remain).forEach((file) => {
      if (!file.type.startsWith('image/')) return;
      if (file.size > 4 * 1024 * 1024) {
        antdMessage.warning(`图片 ${file.name} 超过 4MB，请压缩后上传`);
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        if (typeof reader.result === 'string') {
          setRefImages((prev) => (prev.length < 2 ? [...prev, reader.result as string] : prev));
        }
      };
      reader.readAsDataURL(file);
    });
  };

  const handleGenerate = async (overridePrompt?: string) => {
    const targetSlug = selectedId;
    if (!targetSlug) {
      antdMessage.warning('请先在左侧选择或新建一个微插件');
      return;
    }
    const q = (overridePrompt ?? prompt).trim();
    if (!q) {
      antdMessage.warning('请输入你想要 AI 实现或优化的功能描述');
      return;
    }
    abortCtrlRef.current?.abort();
    const ctrl = new AbortController();
    abortCtrlRef.current = ctrl;

    setGenerating(true);
    try {
      const resp: any = await aiClient.post(
        `/plugins/workbench/${encodeURIComponent(targetSlug)}/generate`,
        {
          prompt: q,
          novel_context: novelContextPayload,
          reference_images: refImages,
        },
        { signal: ctrl.signal },
      );
      if (deletedIdsRef.current.has(targetSlug) || selectedIdRef.current !== targetSlug) {
        return;
      }
      const payload = resp?.data?.data;
      if (payload?.plugin) {
        const passed = Boolean(payload?.checks?.passed ?? payload.plugin?.checks?.passed);
        setDetail(payload.plugin);
        setActiveFile('index.html');
        setCodeDraft(payload.plugin.html || '');
        setPrompt('');
        setRefImages([]);
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
        setRightTab('preview');
        if (payload?.truncated_context_warning) {
          antdMessage.info(`已升级至 v${payload.plugin.version}（源码较长，已按上限截断上下文迭代）`);
        } else if (passed) {
          antdMessage.success(`已升级至 v${payload.plugin.version}，安全与结构自检全部通过`);
        } else {
          antdMessage.warning(`已升级至 v${payload.plugin.version}，请查看右侧自检详情`);
        }
        void loadList(targetSlug);
      }
    } catch (err: any) {
      if (err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError') {
        antdMessage.info('已取消本次生成');
        return;
      }
      antdMessage.error(err?.response?.data?.detail || 'AI 生成失败，请检查模型配置后重试');
    } finally {
      if (abortCtrlRef.current === ctrl) {
        setGenerating(false);
        abortCtrlRef.current = null;
      }
    }
  };

  const handleSaveCode = async () => {
    if (!selectedId) return;
    setSavingCode(true);
    try {
      const resp: any = activeFile === 'index.html'
        ? await client.put(`/plugins/workbench/${encodeURIComponent(selectedId)}/source`, {
            html: codeDraft,
            summary: '工作台源码手改保存',
          })
        : await client.put(`/plugins/workbench/${encodeURIComponent(selectedId)}/file`, {
            filename: activeFile,
            content: codeDraft,
          });
      const updated: MicroPluginDetail | undefined = resp?.data?.data;
      if (updated) {
        setDetail(updated);
        const contents = updated.fileContents ?? updated.file_contents ?? {};
        setCodeDraft(contents[activeFile] ?? updated.html ?? '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
        antdMessage.success(`${activeFile} 已保存（v${updated.version}）`);
        void loadList(selectedId);
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '保存失败，请检查文件内容是否通过安全与格式校验');
    } finally {
      setSavingCode(false);
    }
  };

  const handleCreateExtraFile = async () => {
    if (!selectedId) return;
    const fname = newFileName.trim();
    if (!fname) {
      antdMessage.warning('请输入文件名（如 style.css 或 app.js）');
      return;
    }
    try {
      const starter = fname.endsWith('.css')
        ? '/* 微插件附加样式 */\n'
        : fname.endsWith('.js')
          ? '// 微插件附加脚本\n'
          : '';
      const resp: any = await client.put(`/plugins/workbench/${encodeURIComponent(selectedId)}/file`, {
        filename: fname,
        content: starter,
      });
      const updated: MicroPluginDetail | undefined = resp?.data?.data;
      if (updated) {
        setDetail(updated);
        setActiveFile(fname);
        setCodeDraft(starter);
        setNewFileOpen(false);
        setNewFileName('');
        antdMessage.success(`已新建文件 ${fname}`);
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '新建文件失败');
    }
  };

  const handleInstallToLibai = async () => {
    if (!selectedId || !detail) return;
    if (isDirty) {
      antdMessage.warning('请先保存当前源码草稿后再安装');
      return;
    }
    if (!checksPassed) {
      antdMessage.error('当前版本未通过安全与结构自检，禁止安装');
      return;
    }
    setInstalling(true);
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(selectedId)}/install`);
      antdMessage.success(resp?.data?.message || `已安装 ${detail.name} 到梨白插件库`);
      onInstalled?.();
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '安装失败，请稍后再试');
    } finally {
      setInstalling(false);
    }
  };

  const handleRollback = async (targetVersion: string) => {
    if (!selectedId) return;
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(selectedId)}/rollback`, {
        version: targetVersion,
      });
      const updated: MicroPluginDetail | undefined = resp?.data?.data;
      if (updated) {
        setDetail(updated);
        setActiveFile('index.html');
        setCodeDraft(updated.html || '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
        antdMessage.success(`已回滚至快照 v${targetVersion}（当前版本 v${updated.version}）`);
        void loadList(selectedId);
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '回滚失败，请稍后再试');
    }
  };

  const handleRestoreBuiltin = async () => {
    if (!selectedId) return;
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(selectedId)}/restore`);
      const updated: MicroPluginDetail | undefined = resp?.data?.data;
      if (updated) {
        setDetail(updated);
        setActiveFile('index.html');
        setCodeDraft(updated.html || '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
        antdMessage.success('已恢复内置模板出厂默认源码');
        void loadList(selectedId);
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '恢复默认失败');
    }
  };

  const handleDelete = async (slug: string) => {
    try {
      deletedIdsRef.current.add(slug);
      if (selectedIdRef.current === slug) {
        abortCtrlRef.current?.abort();
      }
      await client.delete(`/plugins/workbench/${encodeURIComponent(slug)}`);
      antdMessage.success('已删除微插件');
      await loadList();
    } catch (err) {
      // 删除失败必须恢复守卫，否则后续对同一插件点生成会被静默吞掉
      deletedIdsRef.current.delete(slug);
      console.error('[PluginWorkbench] 删除微插件失败:', err);
      antdMessage.error('删除失败，请稍后再试');
    }
  };

  const handleExportHtml = () => {
    if (!detail?.html) return;
    if (isDirty) {
      antdMessage.warning('当前源码草稿尚未保存，请先保存并通过安全自检后再导出');
      return;
    }
    if (!checksPassed) {
      antdMessage.error('当前版本未通过安全/结构自检，禁止导出');
      return;
    }
    const merged = inlineLocalAssets(detail.html, detailFileContents);
    const blob = new Blob([merged], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${detail.id}-v${detail.version}.html`;
    a.click();
    URL.revokeObjectURL(url);
    antdMessage.success('已导出离线单文件 HTML');
  };

  const handleFixRuntimeErrors = () => {
    const errorsOnly = runtimeLogs.filter((l) => l.level === 'error');
    if (errorsOnly.length === 0) return;
    const summary = errorsOnly.slice(-5).map((l) => `- ${l.message}`).join('\n');
    void handleGenerate(`右侧沙盒预览捕获到以下运行时错误，请定位并彻底修复，保持原有功能和样式：\n${summary}`);
  };

  const errorCount = runtimeLogs.filter((l) => l.level === 'error').length;

  return (
    <div
      data-testid="micro-plugin-workbench"
      style={{
        display: 'grid',
        gridTemplateColumns: '236px minmax(310px, 1fr) minmax(420px, 1.35fr)',
        gap: 12,
        height: 'calc(100vh - 156px)',
        minHeight: 540,
      }}
    >
      {/* 左栏：微插件列表与新建 */}
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          border: '1px solid var(--ds-border)',
          borderRadius: 12,
          background: 'var(--ds-surface)',
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            padding: '10px 12px',
            borderBottom: '1px solid var(--ds-border)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
          }}
        >
          <strong style={{ fontSize: 13 }}>微插件库 ({items.length})</strong>
          <Button type="primary" size="small" onClick={() => setCreateOpen(true)}>
            + 新建
          </Button>
        </div>
        <div style={{ flex: 1, overflowY: 'auto', padding: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
          {loadingList ? (
            <div style={{ padding: 24, textAlign: 'center' }}><Spin size="small" /></div>
          ) : items.length === 0 ? (
            <Empty description="暂无微插件" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          ) : (
            items.map((it) => {
              const active = it.id === selectedId;
              const fCount = it.fileCount ?? it.file_count ?? 2;
              return (
                <div
                  key={it.id}
                  onClick={() => requestSelectPlugin(it.id)}
                  style={{
                    padding: '9px 10px',
                    borderRadius: 8,
                    border: `1px solid ${active ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                    background: active ? 'var(--ds-surface-selected)' : 'var(--ds-surface)',
                    cursor: 'pointer',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                    <span
                      style={{
                        fontSize: 13,
                        fontWeight: 600,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {it.name}
                    </span>
                    <Tag style={{ margin: 0, fontSize: 10 }}>v{it.version}</Tag>
                  </div>
                  <div
                    style={{
                      fontSize: 11,
                      color: 'var(--ds-text-tertiary)',
                      marginTop: 4,
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                    }}
                  >
                    <span>
                      {it.category} · {fCount} 个文件
                      {it.corrupted ? ' · 清单异常' : ''}
                    </span>
                    {!it.builtin && (
                      <Popconfirm
                        title="确定删除这个微插件吗？"
                        okText="删除"
                        cancelText="取消"
                        onConfirm={(e) => {
                          e?.stopPropagation();
                          void handleDelete(it.id);
                        }}
                      >
                        <Button
                          type="link"
                          size="small"
                          danger
                          style={{ padding: 0, height: 'auto', fontSize: 11 }}
                          onClick={(e) => e.stopPropagation()}
                        >
                          删除
                        </Button>
                      </Popconfirm>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* 中栏：AI 多模态对话迭代 + 权限标签 + 自检 + 版本快照回滚 */}
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          border: '1px solid var(--ds-border)',
          borderRadius: 12,
          background: 'var(--ds-surface)',
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            padding: '10px 14px',
            borderBottom: '1px solid var(--ds-border)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 8,
          }}
        >
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13.5, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {detail?.name || 'AI 插件研发工作台'}
            </div>
            <Text type="secondary" style={{ fontSize: 11 }}>
              离线安全沙盒 · 注入 window.libai 宿主能力桥
            </Text>
          </div>
          <Space size={4}>
            {detail?.builtin && (
              <Popconfirm
                title="恢复此内置模板为出厂默认源码？"
                okText="恢复"
                cancelText="取消"
                onConfirm={() => void handleRestoreBuiltin()}
              >
                <Button size="small">恢复默认</Button>
              </Popconfirm>
            )}
            {detail && (
              <Tag color={checksPassed ? 'green' : 'red'} style={{ margin: 0 }}>
                {checksPassed ? `v${detail.version} · 自检通过` : `v${detail.version} · 未通过`}
              </Tag>
            )}
          </Space>
        </div>

        {/* 声明权限 + 当前版本安全与结构自检条 */}
        {detail && (
          <div
            style={{
              padding: '6px 12px',
              borderBottom: '1px solid var(--ds-border)',
              background: 'var(--ds-surface-subtle)',
              display: 'flex',
              flexWrap: 'wrap',
              gap: 4,
              alignItems: 'center',
            }}
          >
            {(detail.permissions || []).map((perm) => (
              <Tag key={perm} color="blue" style={{ margin: 0, fontSize: 10 }}>
                权限: {perm}
              </Tag>
            ))}
            {detail.checks?.checks.map((c, idx) => (
              <Tooltip key={idx} title={c.detail}>
                <Tag color={c.ok ? 'green' : 'red'} style={{ margin: 0, fontSize: 10 }}>
                  {c.ok ? '✓' : '✗'} {c.name}
                </Tag>
              </Tooltip>
            ))}
          </div>
        )}

        {/* 历史迭代记录与一键回滚 */}
        <div style={{ flex: 1, overflowY: 'auto', padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
          {loadingDetail ? (
            <div style={{ padding: 28, textAlign: 'center' }}><Spin /></div>
          ) : !detail ? (
            <Empty description="请在左侧选择或新建微插件" />
          ) : (
            <>
              {(detail.history || []).map((h, i) => {
                const canRollback = Boolean(h.hasSnapshot ?? h.has_snapshot) && h.version !== detail.version;
                return (
                  <div
                    key={`${h.version}-${i}`}
                    style={{
                      padding: '10px 12px',
                      borderRadius: 10,
                      border: '1px solid var(--ds-border)',
                      background: 'var(--ds-surface-subtle)',
                      fontSize: 12,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                      <Space size={6}>
                        <Tag color="blue" style={{ margin: 0 }}>v{h.version}</Tag>
                        <strong style={{ fontSize: 12 }}>{h.prompt || '版本更新'}</strong>
                      </Space>
                      <Space size={6}>
                        {canRollback && (
                          <Popconfirm
                            title={`回滚到 v${h.version} 的历史快照？`}
                            okText="回滚"
                            cancelText="取消"
                            onConfirm={() => void handleRollback(h.version)}
                          >
                            <Button type="link" size="small" style={{ padding: 0, height: 'auto', fontSize: 11 }}>
                              回滚到此版
                            </Button>
                          </Popconfirm>
                        )}
                        <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>{h.timestamp}</span>
                      </Space>
                    </div>
                    <div style={{ color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>{h.summary}</div>
                    {Array.isArray(h.checks) && h.checks.length > 0 && (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 6 }}>
                        {h.checks.map((c, idx) => (
                          <Tag key={idx} color={c.ok ? 'green' : 'red'} style={{ margin: 0, fontSize: 10 }}>
                            {c.ok ? '✓' : '✗'} {c.name}
                          </Tag>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
              {generating && (
                <div style={{ padding: 16, textAlign: 'center', borderRadius: 10, border: '1px dashed var(--ds-border)' }}>
                  <Spin tip="AI 正在编写页面并执行安全与结构自检…" />
                </div>
              )}
            </>
          )}
        </div>

        {/* 快捷迭代提示 + 多模态参考图 + 输入框 */}
        <div style={{ padding: '10px 12px', borderTop: '1px solid var(--ds-border)', display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {QUICK_PROMPTS.map((q) => (
              <Tag
                key={q}
                style={{ margin: 0, fontSize: 11, cursor: 'pointer' }}
                onClick={() => setPrompt(q)}
              >
                {q}
              </Tag>
            ))}
          </div>

          {refImages.length > 0 && (
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              {refImages.map((src, idx) => (
                <div key={idx} style={{ position: 'relative', width: 52, height: 52, borderRadius: 6, overflow: 'hidden', border: '1px solid var(--ds-border)' }}>
                  <img src={src} alt="参考图" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                  <Button
                    size="small"
                    danger
                    type="text"
                    style={{ position: 'absolute', top: 0, right: 0, padding: '0 4px', height: 18, fontSize: 10, background: 'var(--ds-surface)' }}
                    onClick={() => setRefImages((prev) => prev.filter((_, i) => i !== idx))}
                  >
                    ×
                  </Button>
                </div>
              ))}
            </div>
          )}

          <Input.TextArea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            autoSize={{ minRows: 2, maxRows: 4 }}
            maxLength={8000}
            placeholder="描述你要让 AI 做什么（支持附带 1~2 张参考图；可调用 window.libai.novels/storage/ai）"
            onPressEnter={(e) => {
              if (!e.shiftKey) {
                e.preventDefault();
                void handleGenerate();
              }
            }}
          />
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <Space size={8}>
              <input
                ref={fileInputRef}
                type="file"
                accept="image/*"
                multiple
                style={{ display: 'none' }}
                onChange={(e) => {
                  handleUploadRefImages(e.target.files);
                  e.target.value = '';
                }}
              />
              <Button size="small" onClick={() => fileInputRef.current?.click()} disabled={refImages.length >= 2}>
                附参考图 ({refImages.length}/2)
              </Button>
              <Text type="secondary" style={{ fontSize: 11 }}>Enter 发送 · Shift+Enter 换行</Text>
            </Space>
            <Space size={6}>
              {generating && (
                <Button size="small" danger onClick={() => abortCtrlRef.current?.abort()}>
                  停止
                </Button>
              )}
              <Button
                type="primary"
                size="small"
                loading={generating}
                disabled={!selectedId}
                onClick={() => void handleGenerate()}
              >
                让 AI 生成 / 迭代
              </Button>
            </Space>
          </div>
        </div>
      </div>

      {/* 右栏：离线 CSP 沙盒预览 + 多文件源码编辑 + 桥接与报错控制台 + 安装 */}
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          border: '1px solid var(--ds-border)',
          borderRadius: 12,
          background: 'var(--ds-surface)',
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            padding: '8px 12px',
            borderBottom: '1px solid var(--ds-border)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 8,
            flexWrap: 'wrap',
          }}
        >
          <Segmented
            size="small"
            value={rightTab}
            onChange={(v) => setRightTab(v as 'preview' | 'code' | 'console')}
            options={[
              { label: '实时预览', value: 'preview' },
              { label: isDirty ? '工程源码 *' : '工程源码', value: 'code' },
              { label: errorCount > 0 ? `控制台 (${errorCount})` : '控制台', value: 'console' },
            ]}
          />
          <Space size={6} wrap>
            <Tooltip title={currentNovel ? `向沙盒注入只读作品信息：《${currentNovel.title}》` : '请先在书架打开一部小说以绑定作品上下文'}>
              <Space size={4} style={{ fontSize: 11 }}>
                <span>绑定作品</span>
                <Switch size="small" checked={bindNovel} disabled={!currentNovel} onChange={setBindNovel} />
              </Space>
            </Tooltip>
            {rightTab === 'preview' && (
              <Segmented
                size="small"
                value={viewport}
                onChange={(v) => setViewport(v as 'desktop' | 'mobile')}
                options={[
                  { label: '桌面', value: 'desktop' },
                  { label: '手机', value: 'mobile' },
                ]}
              />
            )}
            {rightTab === 'code' && (
              <Button type="primary" size="small" loading={savingCode} disabled={!isDirty} onClick={() => void handleSaveCode()}>
                保存 {activeFile}
              </Button>
            )}
            <Button
              size="small"
              type="primary"
              ghost
              loading={installing}
              disabled={!detail?.html || isDirty || !checksPassed}
              onClick={() => void handleInstallToLibai()}
            >
              安装到插件库
            </Button>
            <Tooltip
              title={
                isDirty
                  ? '请先保存源码草稿后再导出'
                  : !checksPassed
                    ? '当前版本未通过安全自检，禁止导出'
                    : '导出离线单文件 HTML'
              }
            >
              <Button size="small" disabled={!detail?.html || isDirty || !checksPassed} onClick={handleExportHtml}>
                导出
              </Button>
            </Tooltip>
          </Space>
        </div>

        {/* 多文件切换条（仅在工程源码模式显示） */}
        {rightTab === 'code' && detail && (
          <div
            style={{
              padding: '6px 12px',
              borderBottom: '1px solid var(--ds-border)',
              background: 'var(--ds-surface-subtle)',
              display: 'flex',
              alignItems: 'center',
              gap: 6,
              flexWrap: 'wrap',
            }}
          >
            {(detail.files || ['index.html', 'manifest.json']).map((fname) => (
              <Tag
                key={fname}
                color={fname === activeFile ? 'blue' : undefined}
                style={{ margin: 0, cursor: 'pointer', fontSize: 11 }}
                onClick={() => requestSwitchFile(fname)}
              >
                {fname}
              </Tag>
            ))}
            <Button size="small" style={{ fontSize: 11, height: 22 }} onClick={() => setNewFileOpen(true)}>
              + 新建文件
            </Button>
          </div>
        )}

        {/* 运行时报错拦截条 */}
        {errorCount > 0 && (
          <div
            style={{
              padding: '6px 12px',
              borderBottom: '1px solid var(--ds-border)',
              background: 'var(--ds-error-bg)',
              color: 'var(--ds-error)',
              fontSize: 11.5,
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 8,
            }}
          >
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              运行时捕获 {errorCount} 条异常：{runtimeLogs.filter((l) => l.level === 'error').slice(-1)[0]?.message}
            </span>
            <Space size={4}>
              <Button size="small" onClick={() => setRightTab('console')}>查看</Button>
              <Button size="small" type="primary" danger loading={generating} onClick={handleFixRuntimeErrors}>
                让 AI 修复报错
              </Button>
            </Space>
          </div>
        )}

        <div
          style={{
            flex: 1,
            background: 'var(--ds-surface-subtle)',
            display: 'flex',
            justifyContent: 'center',
            alignItems: 'stretch',
            overflow: 'hidden',
            padding: rightTab === 'preview' && viewport === 'mobile' ? 14 : 0,
          }}
        >
          {!detail ? (
            <div style={{ margin: 'auto' }}><Empty description="选择微插件即可实时预览" /></div>
          ) : rightTab === 'preview' ? (
            <iframe
              ref={iframeRef}
              key={`${detail.id}-${previewNonce}`}
              title={detail.name}
              srcDoc={sandboxedSrcDoc}
              sandbox="allow-scripts"
              referrerPolicy="no-referrer"
              style={{
                width: viewport === 'mobile' ? 390 : '100%',
                height: '100%',
                border: viewport === 'mobile' ? '1px solid var(--ds-border)' : 'none',
                borderRadius: viewport === 'mobile' ? 18 : 0,
                background: 'var(--ds-surface)',
              }}
            />
          ) : rightTab === 'code' ? (
            <Input.TextArea
              value={codeDraft}
              onChange={(e) => setCodeDraft(e.target.value)}
              style={{
                width: '100%',
                height: '100%',
                border: 'none',
                borderRadius: 0,
                resize: 'none',
                fontFamily: 'var(--ds-font-mono)',
                fontSize: 12,
                lineHeight: 1.6,
              }}
            />
          ) : (
            <div style={{ width: '100%', height: '100%', overflowY: 'auto', padding: 12, display: 'flex', flexDirection: 'column', gap: 6 }}>
              {runtimeLogs.length === 0 ? (
                <div style={{ margin: 'auto', textAlign: 'center', color: 'var(--ds-text-secondary)', fontSize: 12.5 }}>
                  <Tag color="green">运行健康</Tag>
                  <div style={{ marginTop: 6 }}>当前沙盒预览零 JS 报错，已注入 window.libai 能力桥并开启离线 CSP。</div>
                </div>
              ) : (
                runtimeLogs.map((l, idx) => (
                  <div
                    key={idx}
                    style={{
                      padding: '8px 10px',
                      borderRadius: 8,
                      border: '1px solid var(--ds-border)',
                      background: 'var(--ds-surface)',
                      fontFamily: 'var(--ds-font-mono)',
                      fontSize: 11.5,
                      color: l.level === 'error' ? 'var(--ds-error)' : l.level === 'warn' ? 'var(--ds-warning)' : 'var(--ds-text-secondary)',
                    }}
                  >
                    [{l.time}] [{l.level.toUpperCase()}] {l.message}
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      </div>

      {/* 新建微插件弹窗 */}
      <Modal
        open={createOpen}
        title="新建可视化微插件"
        okText="创建"
        cancelText="取消"
        confirmLoading={creating}
        zIndex={DS_Z.modal}
        onCancel={() => setCreateOpen(false)}
        onOk={() => void handleCreate()}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>插件名称 *</div>
            <Input
              value={newName}
              maxLength={32}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="例如：修仙境界战力计算器 / 人物谱线图 / 文字解谜番外"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>分类标签</div>
            <Input
              value={newCategory}
              maxLength={40}
              onChange={(e) => setNewCategory(e.target.value)}
              placeholder="世界观工具 / 发布预演 / 互动番外"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>一句话用途说明</div>
            <Input.TextArea
              value={newDesc}
              maxLength={500}
              onChange={(e) => setNewDesc(e.target.value)}
              rows={2}
              placeholder="创建后即可在中间栏直接用自然语言或参考截图让 AI 迭代界面"
            />
          </div>
        </div>
      </Modal>

      {/* 新建附加工程文件弹窗 */}
      <Modal
        open={newFileOpen}
        title="新建工程文件"
        okText="新建"
        cancelText="取消"
        zIndex={DS_Z.modal}
        onCancel={() => setNewFileOpen(false)}
        onOk={() => void handleCreateExtraFile()}
      >
        <Input
          value={newFileName}
          maxLength={64}
          onChange={(e) => setNewFileName(e.target.value)}
          placeholder="例如：style.css 或 app.js（在 index.html 用相对路径引入）"
        />
      </Modal>
    </div>
  );
};

export default PluginWorkbench;
