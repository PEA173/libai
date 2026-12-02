/**
 * T-426：「本地端点 vs 云端」的唯一判据（前端侧）。
 *
 * 用户原话：「本地视觉模型仍被当做云端需要 api」。
 * 一条模型行是不是本地，只看地址与 provider —— 与后端
 * `backend/app/core/model_provider_store.is_local_endpoint` 同一套判据：
 *
 *   · provider 属于本地家族（local-engine / ollama / local / llama_server / strata）⇒ 本地
 *   · host 是回环（127.0.0.1 / localhost / 0.0.0.0 / ::1 / 127.x）或私网段 ⇒ 本地
 *   · 其余 ⇒ 云端（要密钥、做 HTTP 探测）
 *
 * 本地端点**永远不需要密钥**；它的状态是「引擎是否在跑」，不是「连得通吗」。
 */
import {
  MODEL_LOCAL_NO_KEY,
  MODEL_LOCAL_STATE_RUNNING,
  MODEL_LOCAL_STATE_STARTING,
  MODEL_LOCAL_STATE_STOPPED,
  MODEL_LOCAL_STOP_HINT,
  MODEL_LOCAL_STOP_SHORT,
} from '@/design-system/copy/plainCopy';

/** 本地家族：服务端永远在「这台机器 / 这台机器的内网」上 */
export const LOCAL_PROVIDER_FAMILY: ReadonlySet<string> = new Set([
  'local-engine',
  'ollama',
  'local',
  'llama_server',
  'strata',
]);

/** 本地引擎在账本里的 provider id（模型行 provider 迁移后的值） */
export const LOCAL_ENGINE_PROVIDER_ID = 'local-engine';

const LOOPBACK_HOSTS = ['127.0.0.1', 'localhost', '0.0.0.0', '::1'];

/** host 是否私网段（RFC1918）：10/8、172.16-31、192.168/16 */
function isPrivateHost(host: string): boolean {
  const parts = host.split('.');
  if (parts.length !== 4) return false;
  const first = Number(parts[0]);
  const second = Number(parts[1]);
  if (parts.some((p) => !/^\d+$/.test(p) || Number(p) > 255)) return false;
  if (first === 10 || (first === 192 && second === 168)) return true;
  return first === 172 && second >= 16 && second <= 31;
}

/** baseUrl 解析出的 host（裸「主机:端口」也认）；解析不了给空串 */
export function hostOfBaseUrl(baseUrl?: string | null): string {
  const raw = String(baseUrl || '').trim();
  if (!raw) return '';
  const withScheme = raw.includes('://') ? raw : `http://${raw}`;
  try {
    const url = new URL(withScheme);
    return url.hostname.split('[').join('').split(']').join('').toLowerCase();
  } catch {
    return '';
  }
}

/** 本地端点判定（本地家族 provider / 回环 / 私网），与后端同一套规则 */
export function isLocalEndpoint(baseUrl?: string | null, provider?: string | null): boolean {
  const pid = String(provider || '').trim().toLowerCase();
  if (LOCAL_PROVIDER_FAMILY.has(pid)) return true;
  const host = hostOfBaseUrl(baseUrl);
  if (!host) return false;
  if (LOOPBACK_HOSTS.includes(host) || host.startsWith('127.')) return true;
  return isPrivateHost(host);
}

/** provider 的展示名：本地引擎按账本叫「本地引擎」，不再露出路由串 */
export function localProviderDisplayName(provider?: string | null): string {
  const pid = String(provider || '').trim();
  if (pid === LOCAL_ENGINE_PROVIDER_ID) return '本地引擎';
  if (pid === 'ollama') return 'Ollama (本地)';
  if (pid === 'local') return '本地模型';
  return pid;
}

/** 引擎状态 → 界面文案（运行中 / 启动中 / 未启动）；未知不编造 */
export function localEngineStateLabel(state?: string | null): string {
  if (state === 'ready') return MODEL_LOCAL_STATE_RUNNING;
  if (state === 'warming') return MODEL_LOCAL_STATE_STARTING;
  if (!state) return '';
  return MODEL_LOCAL_STATE_STOPPED;
}

/** 未运行时的可执行下一步；运行中返回空串（已经能用，不解释） */
export function localEngineHint(state?: string | null): string {
  if (state === 'ready' || !state) return '';
  return MODEL_LOCAL_STOP_HINT;
}

/** 本地模型行的第三段文案：永远「本地免 Key」，绝不出现「未配密钥」 */
export function localNoKeyText(): string {
  return MODEL_LOCAL_NO_KEY;
}

/** 行内短版下一步（完整那句见 localEngineHint，挂在悬浮提示上） */
export function localEngineShortHint(state?: string | null): string {
  if (state === 'ready' || !state) return '';
  return MODEL_LOCAL_STOP_SHORT;
}
