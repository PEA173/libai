/**
 * optionalEngines.ts — 可选引擎客户端（Ollama / LibreOffice / 语音模型 /
 * llama 视觉模型 / cloudflared 隧道 / Playwright 浏览器内核）。
 *
 * 安装包瘦身后两引擎不再内置：首次安装勾选或在本页一键下载。
 * 状态以后端为准：未下载就是未下载，页面不猜、不假装可用。
 * 数据源：GET /engines/optional；POST /engines/optional/{id}/install（失败同端点重试）。
 */
import client from './client';
import { unwrapPayload } from './unwrap';

export type OptionalEngineId =
  | 'ollama' | 'libreoffice' | 'asr' | 'vision' | 'cloudflared' | 'browser';
export type OptionalEngineState =
  | 'not_installed'
  | 'downloading'
  | 'verifying'
  | 'installing'
  | 'installed'
  | 'failed';

export interface OptionalEngineStatus {
  id: OptionalEngineId;
  title: string;
  purpose: string;
  approxSizeMb: number;
  version: string;
  state: OptionalEngineState;
  installed: boolean;
  available: boolean;
  /** downloaded=已下载那份 / bundled=随包内置（旧包）/ system=系统已装 / missing=没有 */
  availabilitySource: 'downloaded' | 'bundled' | 'system' | 'missing';
  installPath: string;
  /** 明示缺什么（未装/残缺时非空，如「mmproj 视觉投影文件」）；齐全为空数组 */
  missingFiles: string[];
  percent: number;
  downloadedBytes: number;
  totalBytes: number;
  message: string;
  error: string;
  downloadSourceConfigured: boolean;
  restartRequired: boolean;
}

const STATES: OptionalEngineState[] = [
  'not_installed', 'downloading', 'verifying', 'installing', 'installed', 'failed',
];

const str = (v: unknown, fallback = ''): string => (typeof v === 'string' ? v : fallback);
const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0);
const bool = (v: unknown): boolean => v === true;

export function mapOptionalEngine(raw: Record<string, any>): OptionalEngineStatus {
  const state = STATES.includes(raw?.state) ? (raw.state as OptionalEngineState) : 'not_installed';
  const source = ['downloaded', 'bundled', 'system', 'missing'].includes(raw?.availability_source)
    ? raw.availability_source
    : 'missing';
  return {
    id: (['ollama', 'libreoffice', 'asr', 'vision', 'cloudflared', 'browser'].includes(raw?.id)
      ? raw.id
      : 'ollama') as OptionalEngineId,
    title: str(raw?.title, '可选引擎'),
    purpose: str(raw?.purpose),
    approxSizeMb: num(raw?.approx_size_mb),
    version: str(raw?.version),
    state,
    installed: bool(raw?.installed),
    available: bool(raw?.available),
    availabilitySource: source,
    installPath: str(raw?.install_path),
    missingFiles: Array.isArray(raw?.missing_files)
      ? raw.missing_files.filter((x: unknown): x is string => typeof x === 'string')
      : [],
    percent: Math.max(0, Math.min(100, num(raw?.percent))),
    downloadedBytes: num(raw?.downloaded_bytes),
    totalBytes: num(raw?.total_bytes),
    message: str(raw?.message),
    error: str(raw?.error),
    downloadSourceConfigured: raw?.download_source_configured !== false,
    restartRequired: bool(raw?.restart_required),
  };
}

export async function fetchOptionalEngines(): Promise<OptionalEngineStatus[]> {
  const res = await client.get('/engines/optional', { timeout: 15000 });
  const payload = unwrapPayload(res);
  const engines = Array.isArray(payload?.engines) ? payload.engines : [];
  return engines.map((e: Record<string, any>) => mapOptionalEngine(e));
}

export async function installOptionalEngine(
  id: OptionalEngineId,
): Promise<OptionalEngineStatus> {
  const res = await client.post(`/engines/optional/${id}/install`, {}, { timeout: 30000 });
  const payload = unwrapPayload(res);
  return mapOptionalEngine((payload ?? {}) as Record<string, any>);
}

export const isEngineBusy = (s: OptionalEngineStatus): boolean =>
  s.state === 'downloading' || s.state === 'verifying' || s.state === 'installing';
