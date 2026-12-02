/**
 * T-464 实测台：把真实的「模型管理弹窗」挂起来，好让验收截图与真实 PUT 请求体都能取证。
 *
 * 为什么要有它：截图必须是真组件跑出来的（不是拼图），PUT 请求体必须是真代码发出的。
 * 但验收绝对不能去动用户机器上的真实模型配置，所以：
 *   · axios 的读接口（供应商目录 / 环境变量探测 / 拉取模型）在本文件里离线答复；
 *   · fetch 只截获 PUT /api/ai/model-config，记进 #t464-put-log，然后回 200 —— 不落盘、不联网。
 *
 * 生产代码一行都不改：这里只是把 ModelManagerModal 换个宿主页面挂起来。
 */
import { createRoot } from 'react-dom/client';
import { App } from 'antd';
import client from '@/api/client';
import { ModelManagerModal } from '@/components/ai/ModelManagerModal';
import { useSettingsStore } from '@/stores/useSettingsStore';
import type { ModelConfig } from '@/stores/useSettingsStore';

const BASE = 'https://generativelanguage.googleapis.com/v1beta';

/** 用户截图里那一家：Google Gemini */
const CATALOG = {
  region: 'auto',
  resolvedRegion: 'intl',
  categories: ['国外'],
  total: 1,
  cachePresent: false,
  providers: [{
    id: 'google',
    name: 'Google Gemini',
    category: '国外',
    base_urls: { api: BASE },
    base_url: BASE,
    requires_key: false,
    key_env: 'GOOGLE_API_KEY',
    docs_url: '',
    aliases: ['gemini'],
  }],
};

/** 已连接的 3 个模型（其中 gemini-2.5-pro 就是截图里那条被灰掉的） */
const SAVED: ModelConfig[] = [
  { id: 'cfg-1', provider: 'google', model: 'gemini-2.5-flash', name: 'gemini-2.5-flash', baseUrl: BASE },
  { id: 'cfg-2', provider: 'google', model: 'gemini-2.5-pro', name: 'gemini-2.5-pro', baseUrl: BASE },
  { id: 'cfg-3', provider: 'google', model: 'gemini-3.8-flash', name: 'gemini-3.8-flash', baseUrl: BASE },
] as unknown as ModelConfig[];

const REMOTE = {
  models: [
    { id: 'gemini-2.5-flash', name: 'gemini-2.5-flash' },
    { id: 'gemini-2.5-pro', name: 'gemini-2.5-pro' },
    { id: 'gemini-3.8-flash', name: 'gemini-3.8-flash' },
    { id: 'gemini-3-flash-preview', name: 'gemini-3-flash-preview' },
  ],
};

const putLog = document.getElementById('t464-put-log');

/** 离线答复：只覆盖读接口，写接口不出这个页面 */
client.defaults.adapter = async (config) => {
  const url = String(config.url || '');
  let data: unknown = { code: 0, message: 'ok', data: {} };
  if (url.includes('/ai/providers')) {
    data = { code: 0, message: 'ok', data: CATALOG };
  } else if (url.includes('env-key-status')) {
    data = { code: 0, env_name: 'GOOGLE_API_KEY', present: true };
  } else if (url.includes('fetch-remote')) {
    data = { code: 0, message: 'ok', data: REMOTE };
  } else if (url.includes('model-config/test')) {
    data = { code: 0, message: 'ok' };
  }
  return { data, status: 200, statusText: 'OK', headers: {}, config } as never;
};

const realFetch = window.fetch.bind(window);
window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === 'string' ? input : String((input as Request)?.url || input);
  const method = String(init?.method || 'GET').toUpperCase();
  if (url.includes('/ai/model-config') && method === 'PUT') {
    const body = String(init?.body || '');
    if (putLog) putLog.textContent = body;
    return new Response(JSON.stringify({ code: 0, message: 'ok' }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }
  return realFetch(input, init);
}) as typeof fetch;

/** 真实 store：addModel / fetchModels 落到内存里（不联网） */
useSettingsStore.setState({
  models: SAVED,
  currentModelId: undefined,
  addModel: async (model: ModelConfig) => {
    useSettingsStore.setState(state => ({ models: [...state.models, model] }));
  },
  fetchModels: async () => {},
} as never);

createRoot(document.getElementById('root') as HTMLElement).render(
  <App>
    <ModelManagerModal
      open
      initialProvider="google"
      onClose={() => {}}
    />
  </App>,
);
