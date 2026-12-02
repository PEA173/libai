/**
 * 后端接口断言用的薄客户端。
 *
 * 只用 Playwright 的 APIRequestContext（它自带真实 cookie 与真实 TLS），
 * 不做任何 mock：闭环第二段必须打到真后端。
 */
import type { APIRequestContext } from '@playwright/test';
import { API_URL } from './paths';

export interface ApiResult<T = any> {
  status: number;
  ok: boolean;
  body: T;
}

export async function apiGet<T = any>(request: APIRequestContext, p: string): Promise<ApiResult<T>> {
  const res = await request.get(API_URL + p, { timeout: 60_000 });
  let body: any = null;
  try {
    body = await res.json();
  } catch {
    body = await res.text().catch(() => null);
  }
  return { status: res.status(), ok: res.ok(), body };
}

export async function apiPost<T = any>(
  request: APIRequestContext,
  p: string,
  data: unknown,
): Promise<ApiResult<T>> {
  const res = await request.post(API_URL + p, { data: data as any, timeout: 120_000 });
  let body: any = null;
  try {
    body = await res.json();
  } catch {
    body = await res.text().catch(() => null);
  }
  return { status: res.status(), ok: res.ok(), body };
}

/** 后端统一信封的 data 取用（code 0 才算成功，别的都当错误原文抛出去） */
export function unwrap<T = any>(res: ApiResult<any>, what: string): T {
  const body = res.body;
  if (!res.ok) throw new Error(what + ' 返回 HTTP ' + res.status + '：' + JSON.stringify(body).slice(0, 300));
  if (body && typeof body === 'object' && 'code' in body && body.code !== 0) {
    throw new Error(what + ' 返回 code=' + body.code + '：' + String(body.message || '').slice(0, 200));
  }
  return (body && typeof body === 'object' && 'data' in body ? body.data : body) as T;
}
