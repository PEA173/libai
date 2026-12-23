import axios from 'axios';
import type { AxiosInstance, AxiosError, InternalAxiosRequestConfig } from 'axios';
import { messageBus } from '../utils/messageBus';
import { isRemoteAccess, isPageHidden } from '../utils/netEnv';

// 统一 API 配置
export const API_CONFIG = {
  baseURL: '/api',
  version: 'v1',
  timeout: 60000, // 普通API 60秒超时
  // 规则 D：AI 推理端点 300s，与后端 llm_helper 的 httpx read 超时对齐。
  // 这里曾写成 120000（注释却仍写"5分钟"），实测后果：孵化「AI 生成金手指」
  // 要一次产出 13 个维度，agnes 免费档单次就要 130s+，前端 120s 先到点直接判
  // 「生成失败 timeout of 120000ms exceeded」，而同一请求点「重试」是能成的。
  aiTimeout: 300000,
};

// 主 axios 实例 (baseURL: /api)
const client: AxiosInstance = axios.create({
  baseURL: API_CONFIG.baseURL,
  timeout: API_CONFIG.timeout,
  headers: {
    'Content-Type': 'application/json',
  },
});

// AI专用 axios 实例 (baseURL: /api, 5分钟超时)
export const aiClient: AxiosInstance = axios.create({
  baseURL: API_CONFIG.baseURL,
  timeout: API_CONFIG.aiTimeout,
  headers: {
    'Content-Type': 'application/json',
  },
});

let localDeviceTokenPromise: Promise<string> | null = null;

/** 本机前端自动领取设备密钥；并发删除/首请求共用同一次引导。 */
async function ensureLocalDeviceToken(): Promise<string> {
  if (localDeviceTokenPromise) return localDeviceTokenPromise;
  localDeviceTokenPromise = (async () => {
    try {
      const resp = await axios.get('/api/auth/local-bootstrap', { timeout: 3000 });
      const token = String(resp?.data?.token || '').trim();
      if (token) localStorage.setItem('token', token);
      return token;
    } catch (err) {
      console.warn('[API] 本机设备密钥引导失败:', err);
      return '';
    } finally {
      localDeviceTokenPromise = null;
    }
  })();
  return localDeviceTokenPromise;
}

/** 破坏性请求（所有 DELETE 与清空/批量删除类 POST）需携带设备密钥。 */
function isDestructiveRequest(config: InternalAxiosRequestConfig): boolean {
  const method = String(config.method || 'get').toLowerCase();
  const url = String(config.url || '');
  if (method === 'delete') return true;
  // 功能漏修复批2：GET 导出全部项目包同样只认设备密钥
  if (method === 'get') return /sync\/lan\/pack(?:\?|$)/.test(url);
  if (method !== 'post') return false;
  return /(?:settings\/mobile\/(?:tunnel\/(?:start|stop|pin|auto-start)|features|public-url|lan-remote|preferred-ip|test-url)|settings\/update\/apply|batch-delete|audit-clear|audit\/clear|memory\/clear|data\/clear|gene-blocks\/clear|preferences\/settings\/reset|key-pools\/reset|local-models\/(?:delete|cleanup)|import\/delete-document|import-file|cleanup-failed|\/remove\/|ai\/model-config\/reveal-key|ai\/agent-reach\/update|health\/db\/maintenance|sync\/webdav\/(?:upload|download|test)|sync\/lan\/toggle|ranking\/font-health\/rebuild|obsidian\/(?:vault\/config|sync\/(?:export|import)))(?:\?|$)/.test(url);
}

// 请求拦截器（async：删除请求首次发出前可能需要先取本机设备密钥）
const requestInterceptor = async (config: InternalAxiosRequestConfig) => {
  // 支持局域网客户端通过 URL 参数/hash ?authToken=... 一次写入后自动清除
  try {
    const params = new URLSearchParams(window.location.search);
    const qTok = params.get('authToken');
    if (qTok && qTok.trim()) {
      localStorage.setItem('token', qTok.trim());
      params.delete('authToken');
      const nextUrl = window.location.pathname + (params.toString() ? `?${params.toString()}` : '') + window.location.hash;
      window.history.replaceState({}, '', nextUrl);
    }
  } catch (err) {
    console.warn('[API] 解析 URL 鉴权参数失败:', err);
  }
  // 扫码落地：URL 里的 PIN 一次写入会话并从地址栏清除，之后每个 API 请求
  // 带 X-Libai-Pin 头（后端同时种 HttpOnly cookie 覆盖 fetch/WS 通道）
  try {
    const pinParams = new URLSearchParams(window.location.search);
    const qPin = pinParams.get('pin');
    if (qPin && qPin.trim()) {
      sessionStorage.setItem('lizuihaoshi_mobile_token', qPin.trim());
      pinParams.delete('pin');
      const nextUrl = window.location.pathname + (pinParams.toString() ? `?${pinParams.toString()}` : '') + window.location.hash;
      window.history.replaceState({}, '', nextUrl);
    }
    const sessionPin = sessionStorage.getItem('lizuihaoshi_mobile_token');
    if (sessionPin && config.headers) {
      config.headers['X-Libai-Pin'] = sessionPin;
    }
  } catch (err) {
    console.warn('[API] 解析 URL PIN 参数失败:', err);
  }
  let token = localStorage.getItem('token');
  if (!token && isDestructiveRequest(config) && !isRemoteAccess()) {
    token = await ensureLocalDeviceToken();
  }
  if (token && config.headers) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
};

/** 是否处于只读缓存模式（数据库异常时启用） */
let readOnlyMode = false;

/** 是否处于离线模式（网络断开时启用） */
let offlineMode = false;

/**
 * 预期重启窗（2026-12-23 安装版实测）：用户点补丁「立即重启」后后端按计划退出、
 * 桌面壳看门狗同端口拉起，中间几十秒 health 必然探不通。旧逻辑把这次计划内
 * 瞬断当真故障：心跳/任意失败请求立刻置离线并弹常驻「无法连接到后端服务，
 * 请确认后端已启动」，与「正在重启…」同屏，用户以为后端真死了。
 * 修法：重启发起方先开预期窗，窗内瞬断只记「检测中」不弹警告不进离线横幅；
 * 恢复（reachable）自动关窗；窗到期仍不通才按真故障明示，不无限抑制。
 */
let expectedRestartUntil = 0;
let expectedRestartTimer: ReturnType<typeof setTimeout> | null = null;

export function isExpectedBackendRestart(): boolean {
  return Date.now() < expectedRestartUntil;
}

export function beginExpectedBackendRestart(windowMs = 90_000): void {
  expectedRestartUntil = Date.now() + windowMs;
  // 重启前若已有离线警告常驻，先收掉，别和「正在重启」同屏
  messageBus.destroy('offline-warning');
  if (expectedRestartTimer !== null) clearTimeout(expectedRestartTimer);
  expectedRestartTimer = setTimeout(() => {
    expectedRestartTimer = null;
    expectedRestartUntil = 0;
    // 窗到期仍未恢复 = 后端真没回来，按真故障明示（不假装还在重启）
    if (cloudConnectionStatus !== 'connected') {
      cloudConnectionStatus = 'disconnected';
      if (!offlineMode) {
        offlineMode = true;
        messageBus.warning('无法连接到后端服务，请确认后端已启动', 'offline-warning', 0);
      }
    }
  }, windowMs);
}

export function endExpectedBackendRestart(): void {
  expectedRestartUntil = 0;
  if (expectedRestartTimer !== null) {
    clearTimeout(expectedRestartTimer);
    expectedRestartTimer = null;
  }
}

/** 心跳定时器引用（自续约：周期要随状态在 30s/5s 之间切换） */
let heartbeatTimer: ReturnType<typeof setTimeout> | null = null;

/** 从响应体中提取用户可读的错误消息 */
function extractErrorMessage(data: any, fallback: string): string {
  if (data && typeof data === 'object') {
    return data.msg || data.message || data.detail || data.error_msg || data.error || fallback;
  }
  return fallback;
}

/** 是否包含中文字符 */
function containsChinese(text: string): boolean {
  return /[\u4e00-\u9fff\u3400-\u4dbf]/.test(text);
}

/**
 * 前端兜底中文化：后端可能返回英文错误（如 fetch 直连、第三方错误透传），
 * 这里把常见英文模式翻译成中文；已含中文的直接返回。
 */
export function toChineseError(msg: unknown): string {
  if (msg === null || msg === undefined) return '请求失败';
  const text = String(msg).trim();
  if (!text) return '请求失败';
  // 中英混合的后端原文（如「获取章节内容失败: No module named 'bs4'」）也要翻译尾巴
  if (/no module named|modulenotfounderror/i.test(text)) return '后端缺少运行组件，请重启软件或重新安装后重试';
  if (containsChinese(text)) return text;

  const lower = text.toLowerCase();
  const phrases: Array<[string, string]> = [
    ['authentication credentials were not provided', '未提供认证凭据，请先登录'],
    ['could not validate credentials', '认证凭据无效，请重新登录'],
    ['not authenticated', '未登录，请先登录'],
    ['invalid or expired token', '登录凭证无效或已过期，请重新登录'],
    ['invalid token', '登录凭证无效，请重新登录'],
    ['token expired', '登录凭证已过期，请重新登录'],
    ['permission denied', '没有操作权限'],
    ['forbidden', '禁止访问'],
    ['unauthorized', '未授权，请先登录'],
    ['file not found', '文件不存在'],
    ['entity not found', '实体不存在'],
    ['novel not found', '小说不存在'],
    ['chapter not found', '章节不存在'],
    ['not found', '未找到对应内容或资源'],
    ['no valid fields to update', '没有需要更新的有效字段'],
    ['is required', '为必填项'],
    ['cannot be empty', '不能为空'],
    ['database is locked', '数据库暂时被锁定（可能正在写入），请稍后重试'],
    ['database not found', '数据库不存在'],
    ['err_connection_closed', '连接中途被断开，请检查网络或代理后重试'],
    ['err_connection_reset', '网络连接被重置，请稍后重试'],
    ['err_connection_timed_out', '网络连接超时，请稍后重试'],
    ['err_internet_disconnected', '当前网络已断开，请检查网络连接'],
    ['err_name_not_resolved', '无法解析服务器地址，请检查网络或 DNS 设置'],
    ['err_proxy_connection_failed', '代理服务器连接失败，请检查代理设置'],
    ['err_tunnel_connection_failed', '代理隧道连接失败，请检查代理设置'],
    ['socket hang up', '连接中途意外中断，请稍后重试'],
    ['econnreset', '网络连接被重置，请稍后重试'],
    ['etimedout', '网络连接超时，请稍后重试'],
    ['enotfound', '无法连接目标服务器，请检查网络设置'],
    ['connection refused', '连接被拒绝，服务可能未启动'],
    ['network error', '网络错误，请检查网络连接'],
    ['request timeout', '请求超时，请稍后重试'],
    ['timed out', '请求超时，请稍后重试'],
    ['service unavailable', '服务暂时不可用，请稍后重试'],
    ['no module named', '后端缺少运行组件，请重启软件或重新安装后重试'],
    ['modulenotfounderror', '后端缺少运行组件，请重启软件或重新安装后重试'],
    ['internal server error', '服务器内部错误'],
    ['too many requests', '请求过于频繁，请稍后再试'],
    ['rate limit', '请求过于频繁，请稍后再试'],
    ['model not found', '模型不存在，请检查模型名称'],
    ['model not installed', '模型未安装，请先下载对应模型'],
    ['model is loading', '模型正在加载中，请稍后再试'],
    ['ollama not running', '本地 Ollama 服务未启动'],
    ['already exists', '已存在，请勿重复创建'],
    ['operation failed', '操作失败'],
    ['unknown error', '未知错误'],
    ['unexpected error', '发生未知错误'],
    ['please try again', '请稍后重试'],
  ];
  for (const [en, zh] of phrases) {
    if (lower.includes(en)) return zh;
  }

  // 正则兜底：<名称> not found / failed to <动作> / invalid <对象>
  const notFound = /^(.+?)(?: was)? not found[.\s]*$/i.exec(text);
  if (notFound) return `${notFound[1]}不存在`;
  const failedTo = /^failed to (.+?)[.\s]*$/i.exec(text);
  if (failedTo) return `${failedTo[1]}失败`;
  const unableTo = /^unable to (.+?)[.\s]*$/i.exec(text);
  if (unableTo) return `无法${unableTo[1]}`;

  // axios 自带文案：`Request failed with status code 502` 或 `AxiosError: Request failed with status code 400`。
  const axiosStatus = /^(?:axioserror:\s*)?request failed with status code (\d{3})/i.exec(lower);
  if (axiosStatus) {
    const code = Number(axiosStatus[1]);
    return code >= 500
      ? `后端处理失败（HTTP ${code}），通常是模型或后端临时不可用，请稍后重试`
      : `请求未被后端接受（HTTP ${code}）`;
  }

  return `操作失败：${text}`;
}

/** 统一错误文案出口：所有 messageBus.error/warning 的文案先过中文化 */
export function zhErr(msg: unknown): string {
  return toChineseError(msg);
}

/**
 * 取后端信封负载。
 *
 * responseInterceptor 末尾 `return response.data`，所以通过 client/aiClient 拿到的
 * 已经是 `{code, message, data}` 这一层——负载在 `resp.data`，不是 `resp.data.data`。
 * 直接写 `resp.data?.data` 会取到不存在的第三层（undefined），调用方拿到空兜底却
 * 不报错（2026-09-25 小白走查实测：商业诊断、canonical 全部列表接口长期为空）。
 * 用本函数同时兼容「已解包」和「未走拦截器的裸 axios 响应」两种形态。
 */
export function unwrapData<T = any>(resp: unknown): T | undefined {
  const r = resp as any;
  return (r?.data?.data ?? r?.data) as T | undefined;
}

const GUIDANCE_PROMPT_RE = /未登录|请先|请登录|暂无|请配置|请添加|需要先|请填写|请检查|未配置|尚未/;
const isGuidancePrompt = (msg: string): boolean => GUIDANCE_PROMPT_RE.test(msg);

  // 响应拦截器 — 统一解包 + 业务错误拦截
const responseInterceptor = (response: any) => {
  const data = response.data;
  // 兼容当前后端：HTTP 200 + success:false 表示业务错误
  if (data && typeof data === 'object' && data.success === false) {
    const rawMsg = extractErrorMessage(data, '请求失败');
    const errorMsg = toChineseError(rawMsg);
    const reqUrl = response.config?.url || '';
    // 以下接口的错误由调用方自行处理，不弹全局 message：
    // - /ai/chat：AI 助手会显示详细的中文错误提示
    // - test_llm 等含 error_msg 的接口：状态栏自行处理
    const skipGlobalMessage = data.error_msg !== undefined || reqUrl.includes('/ai/chat')
      || (response.config?.headers as Record<string, unknown> | undefined)?.['X-Silent-Error'];
    if (skipGlobalMessage) {
      throw new Error(toChineseError(data.error_msg || errorMsg));
    }
    if (isGuidancePrompt(errorMsg)) {
      messageBus.info(errorMsg, 'api-info', 3);
    } else {
      messageBus.error(errorMsg, 'api-error', 3);
    }
    // 抛出 plain Error（无 .request 属性），errorInterceptor 会跳过已处理的错误
    throw new Error(errorMsg);
  }
  return data;
};

// 错误拦截器 — 处理网络异常 + 未来后端恢复标准 HTTP 状态码后的 4xx/5xx
export const errorInterceptor = async (error: AxiosError<any>, retryClient: AxiosInstance = client) => {
  // 来自 responseInterceptor 的已处理错误（success:false），直接传播
  if (!error.request) {
    return Promise.reject(error);
  }

  // 调用方主动中断（AbortController）不是网络故障：实测在界面上点「停止」，
  // 同一秒同时弹出「已停止：这一篇没有写入」和「网络请求失败，请稍后重试」，
  // 用户只会去检查自己的网。这里只咽掉提示，错误照旧抛给调用方（它靠这个停下轮次）。
  if (axios.isCancel(error) || error.code === 'ERR_CANCELED' || error.code === 'ECANCELED') {
    return Promise.reject(error);
  }

  // 调用方显式要求静默（X-Silent-Error）：只传播错误，不弹全局提示
  // 用于"后端过旧缺接口"等预期内失败
  try {
    const silent = (error.config?.headers as Record<string, unknown> | undefined)?.['X-Silent-Error'];
    if (silent) return Promise.reject(error);
  } catch { /* ignore */ }

  // 网络完全不可达 → 离线模式
  const isBackendDown =
    error.code === 'ECONNREFUSED' ||
    error.code === 'ERR_CONNECTION_REFUSED';
  const isCompleteNetworkFailure =
    error.code === 'ERR_NETWORK' && !error.response && !error.request?.responseURL;

  if (isBackendDown || isCompleteNetworkFailure) {
    // 预期重启窗内的瞬断是计划内断开：不弹「无法连接后端」、不置离线，
    // 错误照旧抛给调用方；窗到期仍不通由 beginExpectedBackendRestart 的
    // 到期处置按真故障明示。
    if (isExpectedBackendRestart()) {
      return Promise.reject(error);
    }
    if (!offlineMode) {
      offlineMode = true;
      messageBus.warning('无法连接到后端服务，请确认后端已启动', 'offline-warning', 0);
    }
    return Promise.reject(error);
  }

  // 无响应（超时 / DNS 失败等）
  if (!error.response) {
    const isTimeout = error.code === 'ECONNABORTED' || error.message?.includes('timeout');
    // 远程访问（局域网 / 隧道）+ 幂等 GET：超时自动重试一次再报错。
    // 实测（2026-10-22 手机经 cloudflare 隧道访问）：隧道冷启动丢首个请求很常见，
    // 重试通常即成功——直接弹「请求超时」会把用户支去检查根本没坏的网。
    const retryConfig = error.config as
      | (InternalAxiosRequestConfig & { __remoteNetRetry?: number })
      | undefined;
    const retryMethod = (retryConfig?.method || 'get').toLowerCase();
    if (
      retryConfig &&
      isRemoteAccess() &&
      retryMethod === 'get' &&
      !retryConfig.__remoteNetRetry &&
      !offlineMode
    ) {
      retryConfig.__remoteNetRetry = 1;
      await new Promise((resolve) => setTimeout(resolve, 800));
      try {
        return await retryClient.request(retryConfig);
      } catch (retryError) {
        // 重试仍失败：把错误换成重试的（仍是无响应形态），落到下方统一报错口径，不静默
        error = retryError as AxiosError<any>;
      }
    }
    if (!isExpectedBackendRestart()) {
      messageBus.error(
        isTimeout ? '请求超时，请稍后重试' : '网络请求失败，请稍后重试',
        'api-timeout',
        3,
      );
    }
    // 连响应都没有 = 现场证据：请连接层现在就去探一次，别等下一次 30 秒心跳。
    // 判"坏"仍然只有心跳那一份判据，这里不自己写状态。
    void forceBackendRecheck();
    return Promise.reject(error);
  }

  // HTTP 非 2xx 响应（后端恢复标准状态码后生效）
  const { status, data } = error.response;

  // ===== 启动窗口：延迟路由尚未挂载 → 503 warming_up =====
  // 后端把重型路由放到后台线程挂载，首页与核心 API 已同步就绪。用户在这几秒内
  // 点进某个页面时，旧实现拿到 404「功能不存在」；现在后端明确回 503 warming_up，
  // 这里静默退避重试（只重试幂等 GET），路由挂上后请求自己成功，用户无感。
  const authConfig = error.config as (InternalAxiosRequestConfig & { __authRetry?: boolean }) | undefined;
  if ((status === 401 || status === 403) && authConfig && !authConfig.__authRetry) {
    authConfig.__authRetry = true;
    if (!isRemoteAccess()) {
      try {
        const bootResp = await axios.get('/api/auth/local-bootstrap', { timeout: 3000 });
        const tok = String(bootResp?.data?.token || '').trim();
        if (tok) {
          localStorage.setItem('token', tok);
          if (authConfig.headers) {
            authConfig.headers.Authorization = `Bearer ${tok}`;
          }
          return retryClient.request(authConfig);
        }
      } catch (bootErr) {
        console.warn('[API] 本机鉴权引导失败:', bootErr);
      }
    } else if (!localStorage.getItem('token') && typeof window.prompt === 'function') {
      // 局域网/远程客户端：提示输入本机授权密钥并重放
      const manual = window.prompt('请输入电脑端访问密钥（可在本机浏览器打开任意页面，从开发者工具 localStorage["token"] 或数据目录 .auth_secret_key 获取）：');
      if (manual && manual.trim()) {
        const tok = manual.trim();
        localStorage.setItem('token', tok);
        if (authConfig.headers) {
          authConfig.headers.Authorization = `Bearer ${tok}`;
        }
        return retryClient.request(authConfig);
      }
    }
  }

  const warming = status === 503 && (data as any)?.detail === 'warming_up';
  if (warming) {
    const config = error.config as
      | (InternalAxiosRequestConfig & { __warmingRetry?: number })
      | undefined;
    const method = (config?.method || 'get').toLowerCase();
    const attempt = config?.__warmingRetry ?? 0;
    // 500ms × 60 = 30s，覆盖最坏冷启动；写操作不重试，避免重复落库。
    if (config && method === 'get' && attempt < 60) {
      config.__warmingRetry = attempt + 1;
      await new Promise((resolve) => setTimeout(resolve, 500));
      return retryClient.request(config);
    }
    return Promise.reject(error);
  }
  // 5xx 且后端一个字段都没给：这就是 **vite 代理在 8001 停机时回的形状**（500 + 空 body）。
  // 它不是 fetch 拒绝，所以走不到上面那个分支；同样只请连接层重探，不由这里下结论。
  if (status >= 500 && (data === '' || data === null || data === undefined)) {
    void forceBackendRecheck();
  }

  // 探测性请求或调用方声明跳过全局弹窗时静默，交由业务调用层处理
  const reqConfig = error.config as (InternalAxiosRequestConfig & { skipGlobalError?: boolean; silent?: boolean }) | undefined;
  const skipGlobal = reqConfig?.skipGlobalError || reqConfig?.silent;
  const isProbe = reqConfig?.url && /(?:probe|verify|check|status|ping|detect|timestamps)/i.test(reqConfig.url);
  if (skipGlobal || (status === 404 && isProbe)) {
    return Promise.reject(error);
  }

  const errorMsg = toChineseError(extractErrorMessage(data, `请求失败 (${status})`));

  if (status === 500) {
    const detail = typeof data?.detail === 'string' ? data.detail : '';
    if ((detail.includes('database is locked') || detail.includes('locked')) && !readOnlyMode) {
      readOnlyMode = true;
      messageBus.warning('数据库暂时锁定，已切换到只读缓存模式。您可以继续浏览，但保存操作可能失败。', undefined, 5);
    } else if (!readOnlyMode) {
      messageBus.error(errorMsg, 'server-error');
    }
  } else if (status === 503) {
    // 503：后端可能已经给了具体原因（例如域服务不可用时的中性占位文案），照它说。
    // 绝不补「正在使用本地缓存数据」这种半句 —— 拦截器这一层根本不知道调用方有没有缓存回退，
    // 写了就是在承诺做不到的事（实测现场：风格提取返回 503，界面却说已切到本地缓存）。
    const unavailableDetail = typeof data?.detail === 'string' ? data.detail.trim() : '';
    messageBus.warning(unavailableDetail || '服务暂时不可用，请稍后重试', undefined, 3);
  } else if (status === 401 || isGuidancePrompt(errorMsg)) {
    messageBus.info(errorMsg, 'api-info', 3);
  } else {
    messageBus.error(errorMsg, 'api-error', 3);
  }

  return Promise.reject(error);
};

/** 获取当前是否处于只读模式 */
export function isReadOnlyMode(): boolean {
  return readOnlyMode;
}

/** 重置只读模式（数据库恢复后调用） */
export function resetReadOnlyMode(): void {
  readOnlyMode = false;
}

/** 获取当前是否处于离线模式 */
export function isOfflineMode(): boolean {
  return offlineMode;
}

/** 重置离线模式（网络恢复后调用） */
export function resetOfflineMode(): void {
  offlineMode = false;
  messageBus.destroy('offline-warning');
}

/**
 * 后端心跳。
 *
 * V27.3（2026-10-03 实测复盘）：状态栏亮「后端服务: 连接异常」的同一时刻
 * `curl /api/health` 返回 200。老写法把三个缺陷叠在一起：
 *  1) 任何异常都立刻写 disconnected —— 包括一次 5s 超时。扫榜 74 任务并发 10、
 *     FTS 重建这类堵住事件循环的活会让 /api/health 排队超 5s，一次抖动就把灯焊死在红。
 *  2) 恢复只靠 30 秒后的下一跳：掉红快、回绿慢，"后端已经好了，界面还说连接异常"
 *     能持续整整半分钟。
 *  3) 超时分支刻意不置 offlineMode，于是顶栏「已连接」和状态栏「连接异常」同屏 ——
 *     两条通道各说各话，用户最后的结论只能是"软件在数错"。
 * 现在的口径：
 *  - 失败先立刻复查一次，两次都不行才定性（真停机时两次都瞬间失败，红灯不延迟）。
 *  - 明确不可达（进程不在，vite 代理回 500/拒绝）→ disconnected，并同步置离线标志，
 *    保证「已连接」不会和红灯同屏。
 *  - 连续超时（进程在但不答话）→ unresponsive，只说"响应超时"，不谎报断线。
 *  - 非绿灯期间每 5 秒重探一次，回到绿灯恢复 30 秒一跳。
 */
const HEALTH_URL = '/api/health';
const HEALTH_TIMEOUT_MS = 5000;
const HEARTBEAT_INTERVAL_MS = 30_000;
const RETRY_INTERVAL_MS = 5_000;
/** 按需重探的最小间隔：一次故障里的几十个失败请求只该换来一两次探测 */
const RECHECK_COOLDOWN_MS = 2_000;

/** 探测结果的三种性质：通了 / 明确没这个进程 / 连上了但不答话 */
type ProbeOutcome = 'reachable' | 'unreachable' | 'unresponsive';

function classifyProbeError(err: any): Exclude<ProbeOutcome, 'reachable'> {
  const isTimeout =
    err?.code === 'ECONNABORTED' ||
    err?.code === 'ETIMEDOUT' ||
    /timeout/i.test(String(err?.message ?? ''));
  return isTimeout ? 'unresponsive' : 'unreachable';
}

async function probeBackend(): Promise<ProbeOutcome> {
  try {
    await axios.get(HEALTH_URL, { timeout: HEALTH_TIMEOUT_MS });
    return 'reachable';
  } catch (err) {
    return classifyProbeError(err);
  }
}

/** 心跳是否在跑：续约前必须查，否则卸载时在途的探测回来后会把定时器点回来 */
let heartbeatActive = false;
/** 单次飞行：失败风暴里每个请求都可能要求重探，不许叠成探测风暴 */
let recheckInFlight: Promise<void> | null = null;
let lastRecheckAt = 0;

function applyProbeOutcome(outcome: ProbeOutcome): void {
  if (outcome === 'reachable') {
    // 后端回来了：预期重启窗使命完成，关窗防到期误报
    endExpectedBackendRestart();
    cloudConnectionStatus = 'connected';
    if (offlineMode) {
      // 心跳成功，静默恢复在线状态（不弹消息，避免打扰）
      offlineMode = false;
      messageBus.destroy('offline-warning');
      window.dispatchEvent(new CustomEvent('connection-restored'));
    }
    return;
  }
  if (isExpectedBackendRestart()) {
    // 计划内重启瞬断（不可达/不答话都一样）：只说「检测中」，
    // 不判红、不置离线、不弹无法连接；恢复或窗到期再定性。
    cloudConnectionStatus = 'testing';
    return;
  }
  if (outcome === 'unreachable') {
    cloudConnectionStatus = 'disconnected';
    if (!offlineMode) {
      offlineMode = true;
      messageBus.warning('无法连接到后端服务，请确认后端已启动', 'offline-warning', 0);
    }
    return;
  }
  // 连得上但 5s 内没回答：后端在忙，不是断了。说"连接异常"会把用户支去重启服务。
  cloudConnectionStatus = 'unresponsive';
}

/** 一次探测（含抖动复查）后写状态。心跳与按需重探共用这一份判据，不写第二份。 */
async function probeAndApply(): Promise<void> {
  let outcome = await probeBackend();
  if (outcome !== 'reachable') {
    // 单次失败可能是抖动：立刻复查，两次都不行才给用户看坏灯
    const confirmed = await probeBackend();
    if (confirmed === 'reachable') {
      console.warn('[heartbeat] 一次探测失败但复查成功，按抖动处理，状态灯不变');
      outcome = 'reachable';
    } else {
      outcome = confirmed;
    }
  }
  applyProbeOutcome(outcome);
}

/** 连续探不通的次数：自动重连退避限流，别在后端僵死时每 5 秒打两发探测堆连接 */
let heartbeatDownStreak = 0;
const RETRY_MAX_INTERVAL_MS = 30_000;

function scheduleHeartbeat(): void {
  if (!heartbeatActive) return;
  const down =
    cloudConnectionStatus === 'disconnected' ||
    cloudConnectionStatus === 'unresponsive' ||
    // 预期重启窗内状态是 testing，但要快探确认恢复，别等 30 秒常规心跳
    isExpectedBackendRestart();
  heartbeatDownStreak = down ? heartbeatDownStreak + 1 : 0;
  // 退避：5s → 10s → 20s → 30s 封顶；探通后归零恢复 30s 常规心跳。
  // 用户点「重试连接」走 forceBackendRecheck(true) 立刻探，不受退避影响。
  const delay = down
    ? Math.min(RETRY_INTERVAL_MS * 2 ** (heartbeatDownStreak - 1), RETRY_MAX_INTERVAL_MS)
    : HEARTBEAT_INTERVAL_MS;
  heartbeatTimer = setTimeout(() => {
    heartbeatTimer = null;
    void probeAndApply().then(scheduleHeartbeat);
  }, delay);
}

/** 启动后端服务心跳检测 */
export function startHeartbeat(): void {
  stopHeartbeat();
  // 退避计数随启停清零：不清的话上一次故障的退避会带进下一次，
  // 判红后首探被拖到 10~30 秒（heartbeatHonesty 用例抓出）
  heartbeatDownStreak = 0;
  heartbeatActive = true;
  void probeAndApply().then(scheduleHeartbeat);
}

/**
 * 立刻重探一次后端，不等下一次心跳。
 *
 * 给"手上已经有一只请求失败了"这种现场证据用：心跳最快也要 30 秒才跳一次，
 * 用户点一下按钮就失败的时刻，界面不该再撑半分钟才承认后端没了（实测：真停机后
 * 状态栏转坏要等 24 秒，就是在等这一跳）。
 * 判据仍然只有心跳这一份——这里没有新增状态写入方，只是把它的探测提前。
 * **`syncConnectionStatus()` 只是把模块缓存抄进 store，不发包**，别拿它当重探。
 */
export function forceBackendRecheck(force = false): Promise<void> {
  if (recheckInFlight) return recheckInFlight;
  // 冷却：一次故障期间界面上会有几十个失败请求（切页、轮询、重试）。
  // 只挡并发不够——串行的每一个都会重新点一次探测，实测 24 秒里打了 51 次 /api/health。
  // 第一次失败照旧立刻探，之后的 2 秒内搭同一班车。
  // force=true 只给用户亲手点的「重试连接」：点了必须真探，
  // 否则冷却期内点击等于没点（2026-12-22 重试无反应的一部分）。
  const now = Date.now();
  if (!force && now - lastRecheckAt < RECHECK_COOLDOWN_MS) return Promise.resolve();
  lastRecheckAt = now;
  recheckInFlight = (async () => {
    try {
      await probeAndApply();
      // 排程要等状态落地之后再定：探测途中按旧状态排，判红也会排成 30 秒
      // （这条是被自己的用例抓出来的——先 clear+schedule 时 fake 还是 connected）
      if (heartbeatActive) {
        if (heartbeatTimer !== null) clearTimeout(heartbeatTimer);
        scheduleHeartbeat();
      }
    } finally {
      recheckInFlight = null;
    }
  })();
  return recheckInFlight;
}

/** 停止心跳检测 */
export function stopHeartbeat(): void {
  heartbeatActive = false;
  if (heartbeatTimer !== null) {
    clearTimeout(heartbeatTimer);
    heartbeatTimer = null;
  }
}

// ========== 双轨制心跳：本地 Ollama 独立检测 ==========
let localHeartbeatTimer: ReturnType<typeof setInterval> | null = null;
let localConnectionStatus: 'offline' | 'loading' | 'online' = 'offline';
let localVram: string = '';

/** 启动本地心跳检测：读取 VRAM 诊断里的 Ollama 服务连接标志，不以模型是否正在推理判定在线。
 *
 * 2026-10-22 远程自适应：/api/health/vram-status 每次都要在后端起 nvidia-smi 子进程，
 * 手机经隧道访问时 10s 一跳既费流量又拖慢链路 → 远程降到 30s；页面后台（手机切走、
 * 标签页最小化）时暂停，回到前台立即补跳一次。
 */
export function startLocalHeartbeat(): void {
  stopLocalHeartbeat();
  const pollMs = isRemoteAccess() ? 30_000 : 10_000;
  const doLocalHeartbeat = async () => {
    try {
      const res = await axios.get('/api/health/vram-status', { timeout: 5000 });
      const data = res.data?.data ?? res.data;
      if (data?.ollama_service_online === true) {
        localConnectionStatus = 'online';
        // VRAM 只作可选的附加信息；服务在线但模型空闲是正常状态，不应标为未连接。
        const vram = Number(data?.used_vram_gb ?? 0);
        localVram = Number.isFinite(vram) && vram > 0 ? `${vram}GB` : '';
      } else {
        localConnectionStatus = 'offline';
        localVram = '';
      }
    } catch {
      localConnectionStatus = 'offline';
      localVram = '';
    }
  };
  doLocalHeartbeat();
  localHeartbeatTimer = setInterval(() => {
    if (isPageHidden()) return; // 页面后台：暂停本轮，省流量省后端子进程
    void doLocalHeartbeat();
  }, pollMs);
}

/** 停止本地心跳检测 */
export function stopLocalHeartbeat(): void {
  if (localHeartbeatTimer !== null) {
    clearInterval(localHeartbeatTimer);
    localHeartbeatTimer = null;
  }
}

/** 获取本地连接状态 */
export function getLocalStatus(): { status: 'offline' | 'loading' | 'online'; vram: string } {
  return { status: localConnectionStatus, vram: localVram };
}

// ========== 后端服务状态查询接口 ==========
/**
 * 四种状态，只有 connected 是绿、disconnected 是红。
 * unresponsive（连得上但不答话）必须是黄：把它写成红会把用户支去重启一个没坏的后端。
 * 初值是 testing 而不是 disconnected —— 首次心跳返回前没有任何证据说后端坏了。
 */
export type BackendStatus = 'testing' | 'connected' | 'unresponsive' | 'disconnected';
let cloudConnectionStatus: BackendStatus = 'testing';

/** 获取后端服务连接状态 */
export function getCloudStatus(): { status: BackendStatus } {
  return { status: cloudConnectionStatus };
}

// 应用拦截器
client.interceptors.request.use(requestInterceptor, (error: AxiosError) => Promise.reject(error));
client.interceptors.response.use(responseInterceptor, (e) => errorInterceptor(e, client));
aiClient.interceptors.request.use(requestInterceptor, (error: AxiosError) => Promise.reject(error));
aiClient.interceptors.response.use(responseInterceptor, (e) => errorInterceptor(e, aiClient));

/**
 * 创建带版本前缀的 API 客户端
 * @param version API 版本前缀，如 'v1'
 * @returns 配置好的 axios 实例
 */
export function createApiClient(version?: string): AxiosInstance {
  const instance = axios.create({
    baseURL: version ? `${API_CONFIG.baseURL}/${version}` : API_CONFIG.baseURL,
    timeout: API_CONFIG.timeout,
    headers: {
      'Content-Type': 'application/json',
    },
  });
  // 共享拦截器
  instance.interceptors.request.use(requestInterceptor, (error: AxiosError) => Promise.reject(error));
  instance.interceptors.response.use(responseInterceptor, (e) => errorInterceptor(e, instance));
  return instance;
}

// 预创建 v1 版本客户端 (用于 ranking 等需要 /api/v1 的模块)
export const clientV1 = createApiClient('v1');

export { client };
export default client;
