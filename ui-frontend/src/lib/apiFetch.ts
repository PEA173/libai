/**
 * 同源 JSON fetch 包装：给那些"必须用原生 fetch"的调用一条统一的失败归因。
 *
 * 为什么要有它（2026-10-02 实测）：
 * - 项目里 54 处裸 `fetch(`，其中两处拼的是绝对地址 `http://127.0.0.1:8001`
 *   （`constants.ts` 里那句"主后端(8000) / Reader(8001)"是过时口径，8001 就是
 *   唯一后端）。绝对地址既绕开 vite 代理又白担一层 CORS，跨源失败时
 *   浏览器只能给出 `Failed to fetch`，用户完全看不出是"后端没起"还是"CORS 挡了"。
 * - 另一处常见缺陷是**不判 `resp.ok`**：后端返回 500 时 `resp.json()` 抛一个
 *   语法错误，catch 里只剩 `console.error`，界面显示"没有数据"而不是"请求失败"。
 *
 * 所以这里只做三件事：强制同源相对路径、判 ok 并带出后端 detail、
 * 网络层失败时顺手让连接状态重新探一次（心跳是 30s 一次，等不起）。
 */

import { classifyAIError } from '@/utils/aiErrorHandler';
import { useConnectionStore } from '@/stores/useConnectionStore';

export class ApiHttpError extends Error {
  status: number;
  /** 后端 detail（能解析出来时），用于归因优先于 HTTP 状态词 */
  detail?: string;

  constructor(status: number, message: string, detail?: string) {
    super(message);
    this.name = 'ApiHttpError';
    this.status = status;
    this.detail = detail;
  }
}

/** 只允许同源相对路径；绝对地址在开发期就炸给开发者，而不是运行期变成 CORS 玄学 */
function assertSameOrigin(path: string): void {
  if (/^https?:\/\//i.test(path)) {
    throw new Error(
      `apiJson 只接受同源相对路径（走 /api 代理），收到绝对地址：${path}。`
      + '如果确实要跨源，请显式用 fetch 并自行处理 CORS。',
    );
  }
  if (!path.startsWith('/')) {
    throw new Error(`apiJson 只接受以 / 开头的路径，收到：${path}`);
  }
}

/**
 * 发一次同源 JSON 请求。
 * @throws 网络层失败时抛 TypeError（`Failed to fetch`），非 2xx 时抛 ApiHttpError。
 *         两种都会被 classifyAIError 正确归因。
 */
export async function apiJson<T = any>(path: string, init?: RequestInit): Promise<T> {
  assertSameOrigin(path);
  let resp: Response;
  try {
    const token = typeof localStorage !== 'undefined' ? localStorage.getItem('token') : null;
    const mergedInit: RequestInit | undefined = token
      ? {
          ...init,
          headers: {
            Authorization: `Bearer ${token}`,
            ...(init?.headers || {}),
          },
        }
      : init;
    resp = await fetch(path, mergedInit);
  } catch (err) {
    // 传输层失败：让连接层**真发一次探测**再同步状态，别等下一次 30s 心跳
    // （否则顶栏会在后端已经停机后继续亮半分钟"已连接"）。
    // 注意这里必须走 recheckBackend：syncConnectionStatus 只抄缓存、不发包。
    void useConnectionStore.getState().recheckBackend?.();
    throw err;
  }
  if (!resp.ok) {
    let detail: string | undefined;
    try {
      const text = await resp.text();
      if (text) {
        try {
          const j = JSON.parse(text);
          detail = j?.detail || j?.message || j?.msg;
        } catch {
          detail = text.slice(0, 200);
        }
      }
    } catch {
      detail = undefined;
    }
    // 5xx 且后端一句原因都没给：这台机器上的典型形态是 **vite 代理在 8001 停机时
    // 回 500 + 空 body**，它不是 fetch 拒绝，所以上面那个 catch 抓不到它。
    // 这里不自己下结论（不新建判据），只是请连接层现在就去探一次。
    if (resp.status >= 500 && !detail) void useConnectionStore.getState().recheckBackend?.();
    throw new ApiHttpError(
      resp.status,
      detail || `HTTP ${resp.status} ${resp.statusText || ''}`.trim(),
      detail,
    );
  }
  return await resp.json() as T;
}

/**
 * 把一次 fetch 异常翻译成给用户看的中文（与 AI 面板同一套判据，不建第二份表）。
 */
export function describeFetchFailure(err: unknown): string {
  return classifyAIError(err, {
    backendUnreachable: useConnectionStore.getState().isOnline === false,
  }).short;
}
