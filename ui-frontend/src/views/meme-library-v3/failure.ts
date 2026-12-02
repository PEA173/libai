/**
 * 梗库 V3 — 失败分级（规格 §15：失败必须给「具体原因 + 可能成因 + 可操作建议」，禁止静默/笼统报错）
 *
 * 依据后端错误码 / HTTP 状态 / 消息特征区分：429、超时、普通歧义非梗、内容过短、网络代理、其它。
 * 仅做展示层分类，不修改任何业务数据逻辑。
 */

export interface FailureInfo {
  title: string;
  reason: string;
  advice: string;
  retryable: boolean;
}

export function classifyFailure(err: unknown): FailureInfo {
  const m = (msg: unknown, def = '') => (typeof msg === 'string' && msg ? msg : def);
  const anyErr = (err ?? {}) as any;
  const status = Number(anyErr?.status ?? anyErr?.response?.status ?? 0);
  const rawMsg = m(anyErr?.message ?? anyErr?.response?.data?.detail ?? anyErr?.msg, '');
  const lower = rawMsg.toLowerCase();

  if (status === 429 || lower.includes('429') || lower.includes('rate limit') || lower.includes('限流')) {
    return {
      title: '请求过于频繁（429）',
      reason: '触发了模型调用限流/用量限制（如 API 并发或配额上限）。',
      advice: '稍等数十秒后重试；或到「模型配置」检查所选供应商的速率限制；长批量任务请拆成更小的批次。',
      retryable: true,
    };
  }
  if (lower.includes('timeout') || lower.includes('time out') || lower.includes('超时') || lower.includes('网关')) {
    return {
      title: '请求超时或网关错误',
      reason: '模型/服务在限定时间内未返回，可能是远端响应慢或网络抖动。',
      advice: '直接重试；若反复超时，可换一个供应商或降低一次性分析的内容体量。',
      retryable: true,
    };
  }
  if (lower.includes('proxy') || lower.includes('代理') || lower.includes('tunnel') || lower.includes('agent_') || lower.includes('connect') && status === 0) {
    return {
      title: '网络/代理连接失败',
      reason: '本地到远程服务的链路不通（本地代理或系统代理导致）。',
      advice: '确认当前环境的网络代理可用；本地请求请确认系统代理配置；海外/国内供应商按需要切换代理。',
      retryable: true,
    };
  }
  if (lower.includes('内容过短') || lower.includes('too short') || lower.includes('太短')) {
    return {
      title: '内容过短，无法识别',
      reason: '输入不足以形成候选现象。',
      advice: '补充至少一句完整发言或上下文后再分析；短句可能只是普通内容。',
      retryable: true,
    };
  }
  if (lower.includes('普通') || lower.includes('no meme') || lower.includes('未识别') || lower.includes('无法确认')) {
    return {
      title: '未识别出梗',
      reason: '这条内容目前没有可验证的形成机制，属于普通现象而非候选梗。',
      advice: '这并非故障；可换一条更典型的多人接梗/变体内容，或补充更多同主题样本。',
      retryable: false,
    };
  }
  return {
    title: '操作失败',
    reason: `服务返回异常（${status ? `HTTP ${status}` : '无状态码'}）${rawMsg ? `：${rawMsg}` : ''}。`,
    advice: status >= 500 ? '服务端异常，稍后重试；若持续可查看「健康诊断」。' : '请按提示修正后重试。',
    retryable: status === 0 || status >= 500,
  };
}

/** 安全取值：never throw 的取字符串/数组 */
export function str(v: unknown, def = ''): string {
  if (v === null || v === undefined) return def;
  if (typeof v === 'string') return v;
  if (typeof v === 'number') return String(v);
  return def;
}

export function arr<T = any>(v: unknown): T[] {
  return Array.isArray(v) ? (v as T[]) : [];
}