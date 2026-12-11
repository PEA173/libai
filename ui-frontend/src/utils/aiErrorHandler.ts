/**
 * AI 调用公共错误处理工具
 * 统一所有 AI 面板/工具页的错误归因与展示。
 *
 * 为什么要有 kind：光给一句中文文案，调用方就没法判断"这条回复到底算不算
 * 一次回复"。历史上出过两类事故：
 * 1) 网络失败的原文（`Failed to fetch`）被当成 AI 的回答写进会话，
 *    还被计入 token 估算、以 assistant 轮次重新发给模型；
 * 2) 429 限流被归因成"请检查模型配置"，把人指向错的地方。
 * 所以分类结果必须带上"是不是传输失败"这一层语义。
 */

export type AIErrorKind =
  | 'backendDown'   // 后端进程不在 / 网络层直接失败
  | 'rateLimited'   // 429 限流
  | 'unavailable'   // 503 服务商繁忙
  | 'timeout'       // 超时
  | 'auth'          // 401/密钥
  | 'billing'       // 402/余额
  | 'badEndpoint'   // 404/接口或模型 ID
  | 'serverError'   // 500
  | 'dns'
  | 'connect'
  | 'oom'
  | 'unknown';

export interface ClassifiedAIError {
  kind: AIErrorKind;
  /** 给用户看的中文详情（含可能原因与建议） */
  detail: string;
  /** 一行短文案，用于 Alert / toast */
  short: string;
  /** 传输层失败：没有产生任何模型输出，绝不能被当作"AI 的回答"记账或回放进上下文 */
  transportFailure: boolean;
}

/** 从异常对象里取原始文本（后端 detail 优先于 axios/TypeError 的英文） */
export function rawAIErrorText(error: any): string {
  const raw = error?.response?.data?.detail
    || error?.response?.data?.msg
    || error?.message
    || String(error ?? '');
  return String(raw || '');
}

/** 是不是"请求根本没打通"这一类（用于把连接状态拉回真相） */
export function isTransportFailure(error: any): boolean {
  return classifyAIError(error).transportFailure;
}

export function classifyAIError(error: any, opts?: { backendUnreachable?: boolean }): ClassifiedAIError {
  const errMsg = rawAIErrorText(error);
  const m = errMsg.toLowerCase();

  /**
   * 本地后端不在时，浏览器看到的往往是 vite 代理吐回来的
   * `HTTP 500`（body 是空的），而不是任何"服务商"字样的错误。
   * 按文本分类会归成"💥 服务商服务器异常 (500)"，把人指向完全错的地方——
   * 真实原因只是本机后端没起。连接层已经探到离线时，以它为准。
   */
  if (opts?.backendUnreachable) {
    return {
      kind: 'backendDown',
      transportFailure: true,
      short: '本地后端未启动，请求没有到达模型',
      detail: '🌐 本地后端未启动\n\n连接层已经探到本地后端不可达，所以这次失败与服务商、密钥、模型配置都无关。\n\n可能原因：\n• 后端进程未运行，请执行 start-all.ps1\n• 后端正在重启（冷启动约 1-3 分钟）\n• 端口被占用或防火墙拦截\n\n本次未产生任何模型输出。',
    };
  }

  if (m.includes('network error') || m.includes('failed to fetch')
    || m.includes('err_connection') || m.includes('无法连接到后端')) {
    return {
      kind: 'backendDown',
      transportFailure: true,
      short: '后端服务未启动或网络中断',
      detail: '🌐 后端服务未启动或网络中断\n\n可能原因：\n• 后端进程未运行，请执行 start-all.ps1 启动\n• 防火墙拦住了本地端口\n• 后端已崩溃，请查看控制台日志\n\n本次请求没有到达模型，未产生任何回复。',
    };
  }
  // 当日额度耗尽不是“等一分钟就好”的普通限频：归到 billing，引导换有额度的模型。
  if (/daily usage limit|group_daily_usage_limit|daily quota|今日额度|当天额度|当日.*(?:用尽|上限)|额度已用尽/.test(m)) {
    return {
      kind: 'billing',
      transportFailure: false,
      short: '当前模型今日调用额度已用尽',
      detail: '💰 当前模型今天的调用额度已经用完\n\n这不是密钥或网络故障，等待到额度恢复，或换一个仍有额度的模型/密钥账户后再试。已经生成的正文和执行记录会保留。',
    };
  }
  if (m.includes('429') || m.includes('限频') || m.includes('频繁')
    || m.includes('rate limit') || m.includes('rate_limit') || m.includes('too many requests')) {
    return {
      kind: 'rateLimited',
      transportFailure: true,
      short: '请求过于频繁，已被服务商限流 (429)',
      detail: '⏳ 请求过于频繁，已被服务商限流 (429)\n\n可能原因：\n• 短时间内发送了过多请求\n• API 账户的调用配额已用尽\n\n建议：等待 1-5 分钟后重试，或减少请求频率。本次未产生回复。',
    };
  }
  if (m.includes('503') || m.includes('high demand') || m.includes('unavailable') || m.includes('繁忙')
    || m.includes('暂时不可用') || m.includes('服务不可用') || m.includes('模型不可用')) {
    return {
      kind: 'unavailable',
      transportFailure: true,
      short: '服务商服务器暂时不可用 (503)',
      detail: '🔧 服务商服务器暂时不可用 (503)\n\n可能原因：\n• 模型服务端当前负载过高，处于高需求状态\n\n建议：这是临时性问题，请稍等 1-2 分钟后重试。',
    };
  }
  if (m.includes('timeout') || m.includes('超时') || m.includes('timed out') || m.includes('econnaborted')) {
    return {
      kind: 'timeout',
      transportFailure: true,
      short: 'AI 请求超时',
      detail: '⏱️ 请求超时\n\n可能原因：\n• 网络连接不稳定或代理设置问题\n• 模型响应过慢\n• 本地模型正在加载中\n\n建议：检查网络代理设置，或尝试更换更轻量的模型。',
    };
  }
  if (m.includes('401') || m.includes('unauthorized') || m.includes('invalid api key')
    || m.includes('密钥无效') || m.includes('未授权') || m.includes('apikey') || m.includes('api key')) {
    return {
      kind: 'auth',
      transportFailure: false,
      short: 'API 密钥验证失败 (401)',
      detail: '🔑 API 密钥验证失败 (401)\n\n可能原因：\n• API 密钥输入错误或已过期\n• API 密钥与所选模型不匹配\n\n建议：前往「AI工具箱 → 模型配置」检查并更新密钥。',
    };
  }
  if (m.includes('402') || m.includes('余额') || m.includes('balance') || m.includes('insufficient') || m.includes('欠费')
    || m.includes('额度不足') || m.includes('配额不足')) {
    return {
      kind: 'billing',
      transportFailure: false,
      short: 'API 账户余额不足 (402)',
      detail: '💰 API 账户余额不足 (402)\n\n可能原因：\n• 服务商账户余额已耗尽或已欠费\n\n建议：前往对应服务商官网充值后重试。',
    };
  }
  if (m.includes('quota')) {
    return {
      kind: 'billing',
      transportFailure: false,
      short: 'API 配额已用尽',
      detail: '💰 API 配额已用尽\n\n建议：前往对应服务商控制台确认配额，或更换模型后重试。',
    };
  }
  if (m.includes('404') || m.includes('not found') || m.includes('未找到')) {
    return {
      kind: 'badEndpoint',
      transportFailure: false,
      short: '接口地址或模型 ID 有误 (404)',
      detail: '❓ 接口地址错误 (404)\n\n可能原因：\n• 模型接口地址配置有误\n• 模型 ID 不存在或不可用\n\n建议：前往「AI工具箱 → 模型配置」检查接口地址和模型 ID。',
    };
  }
  if (m.includes('domain') || m.includes('dns') || m.includes('getaddrinfo')
    || m.includes('name resolution') || m.includes('域名解析')) {
    return {
      kind: 'dns',
      transportFailure: true,
      short: '域名解析失败',
      detail: '📡 域名解析失败\n\n可能原因：\n• DNS 服务器无法解析 API 地址\n• 系统代理/VPN 未正确配置\n\n建议：检查系统 DNS 设置或代理软件是否正常运行。',
    };
  }
  if (m.includes('oom') || m.includes('显存') || m.includes('vram') || m.includes('memory')) {
    return {
      kind: 'oom',
      transportFailure: false,
      short: '本地模型显存不足 (OOM)',
      detail: '💾 显存不足 (OOM)\n\n可能原因：\n• GPU 显存被其他模型占用\n• 当前模型过大超出显存容量\n\n建议：卸载其他模型，或使用更低量化版本的模型。',
    };
  }
  if (m.includes('connect') || m.includes('连接失败') || m.includes('connection refused') || m.includes('econnrefused')) {
    return {
      kind: 'connect',
      transportFailure: true,
      short: '网络连接失败',
      detail: '🔌 网络连接失败\n\n可能原因：\n• 无法连接到云端 API 服务器\n• 系统代理未生效或代理端口错误\n• 本地 Ollama 引擎未启动（本地模型）\n\n建议：检查 VPN/代理是否正常，或确认 Ollama 已启动。',
    };
  }
  if (m.includes('500') || m.includes('server error') || m.includes('internal server') || m.includes('崩溃')) {
    return {
      kind: 'serverError',
      transportFailure: false,
      short: '服务商服务器异常 (500)',
      detail: '💥 服务商服务器异常 (500)\n\n可能原因：\n• 服务商内部错误或临时故障\n\n建议：稍后重试，如持续出现请联系服务商。',
    };
  }
  return {
    kind: 'unknown',
    transportFailure: false,
    short: errMsg ? `AI 调用失败：${errMsg.slice(0, 120)}` : 'AI 调用失败（未知错误）',
    detail: errMsg
      ? `❌ AI 调用失败\n\n错误详情：${errMsg.slice(0, 200)}`
      : '❌ AI 调用失败，未知错误\n\n可能原因：\n• 后端服务异常\n• 模型配置不完整\n\n建议：检查后端日志或前往「AI工具箱 → 模型配置」确认配置。',
  };
}

/**
 * 根据错误类型返回用户友好的错误信息（一行短文案）。
 * 保留这个导出是给既有调用方用的；文案与 classifyAIError 同源。
 */
export function getAIErrorMessage(error: any): string {
  return classifyAIError(error).short;
}
