/**
 * AI 模型就绪前置守卫
 * ----------------------------------------------------
 * 在所有需要调用 AI 模型的功能入口处调用 ensureModelReady()。
 * 若模型未配置 / 未设置默认 / API Key 缺失 / 未连接，则弹出明确提醒，
 * 防止用户陷入"一直转圈 loading"的困惑等待。
 *
 * 约定：
 *  - 只弹出提醒（Modal + message），不做自动跳转，由用户决定下一步操作
 *  - 返回 true 表示模型就绪，可以继续执行 AI 调用
 *  - 返回 false 表示存在问题，调用方应立即中断后续流程
 */
import { Modal, message } from 'antd';
import { useSettingsStore, type ModelConfig } from '../stores/useSettingsStore';

/** 判断一个模型是否为本地模型（不需要 API Key） */
export function isLocalModel(provider: ModelConfig['provider']): boolean {
  return provider === 'ollama' || provider === 'local';
}

function normBaseUrl(url?: string): string {
  return String(url || '').trim().replace(/\/+$/, '').toLowerCase();
}

function hasDirectApiKey(m: any): boolean {
  if (!m) return false;
  const legacy = String(m.apiKey || m.api_key || m.token || '').trim();
  if (legacy) return true;
  if (Array.isArray(m.apiKeys)) {
    return m.apiKeys.some(
      (k: any) =>
        k &&
        k.enabled !== false &&
        ((k.keyId && k.keyId !== 'new') || Boolean(k.key) || Boolean(k.maskedKey)),
    );
  }
  return false;
}

/**
 * 判断模型自身或同提供商（相同 provider + 同 baseUrl）的共享密钥池是否已配置密钥。
 * 与后端多模型共享同一提供商密钥池的语义保持一致，避免前端误拦。
 */
function hasModelOrSharedKey(target: any, allModels: ModelConfig[]): boolean {
  if (hasDirectApiKey(target)) return true;
  const targetProvider = String(target?.provider || '').trim().toLowerCase();
  if (!targetProvider) return false;
  const targetBase = normBaseUrl(
    target?.baseUrl || target?.baseURL || target?.endpoint || target?.apiBase,
  );
  for (const peer of allModels || []) {
    if (!peer || peer.id === target?.id) continue;
    if (String(peer.provider || '').trim().toLowerCase() !== targetProvider) continue;
    const peerBase = normBaseUrl(peer.baseUrl);
    if (targetBase && peerBase && targetBase !== peerBase) continue;
    if (hasDirectApiKey(peer)) return true;
  }
  return false;
}

export interface ModelReadyResult {
  ok: boolean;
  reason?: string;
  suggestion?: string;
}

/**
 * 同步检查当前模型是否就绪（纯逻辑，不弹提醒）
 * 供需要自定义 UI 的场景使用
 */
export function checkModelReady(): ModelReadyResult {
  const store = useSettingsStore.getState();
  const { models, currentModelId, getCurrentModel, getCurrentChatModel, getModelConnectionStatus } = store;

  // 1. 是否配置了模型
  if (!models || models.length === 0) {
    return {
      ok: false,
      reason: '还未配置任何 AI 模型',
      suggestion: '请前往 「系统设置 → AI 工具箱 → 模型配置」 添加模型并设为默认',
    };
  }

  // 2. 是否设置了默认模型
  if (!currentModelId) {
    return {
      ok: false,
      reason: '未设置默认模型',
      suggestion: '请在 「模型配置」 中选中一个模型，并点击「设为默认」',
    };
  }

  const current = getCurrentModel();
  if (!current) {
    return {
      ok: false,
      reason: '当前默认模型不存在（可能已被删除）',
      suggestion: '请重新选择一个默认模型',
    };
  }

  // 2.5 当前模型不支持对话时，检查是否有可用的 chat 模型
  if (current.capabilities && current.capabilities.length > 0 && !current.capabilities.includes('chat')) {
    const chatModel = getCurrentChatModel();
    if (chatModel && chatModel.id !== current.id) {
      // 有可用的 chat 模型，静默切换（不报错）
      store.setCurrentModel(chatModel.id);
      return checkModelReady(); // 递归检查切换后的模型
    }
    return {
      ok: false,
      reason: `当前模型「${current.name || current.model}」不支持对话（仅支持 ${current.capabilities.join('、')}）`,
      suggestion: '请在 「模型配置」 中选择一个支持对话的模型设为默认',
    };
  }

  // 3. 云端模型需要 API Key（支持单密钥 apiKey、多密钥 apiKeys、同提供商共享密钥池，以及已验证连通的模型）
  if (!isLocalModel(current.provider)) {
    const isConnected = getModelConnectionStatus(currentModelId) === 'connected';
    if (!isConnected && !hasModelOrSharedKey(current, models)) {
      return {
        ok: false,
        reason: `当前模型「${current.name || current.model}」的 API 密钥未配置`,
        suggestion: '请在 「模型配置」 中为该模型填写正确的 API 密钥并保存',
      };
    }
  }

  // 4. 连接状态优化：
  // 后台心跳探测的偶发失败不应阻止用户主动发起的调用（后端拥有多密钥轮换与模型保底降级机制）。
  // 只要配置了 API Key 或为本地模型，允许调用尝试，并在尝试时重置探测状态。
  const status = getModelConnectionStatus(currentModelId);
  if (status === 'error') {
    store.setModelConnectionStatus(currentModelId, 'disconnected');
  }

  return { ok: true };
}

/**
 * 检查单个指定模型的就绪状态（供群聊等自定义选模型的场景使用）
 * 纯逻辑检查，不弹任何 UI 提醒
 */
export function checkOneModelReady(model: any): ModelReadyResult {
  if (!model) return { ok: false, reason: '未找到指定模型配置', suggestion: '请先在模型配置中添加该模型' };
  // 群聊等场景可能传入精简的 GroupModelOption（仅含 id/provider/name/modelId，缺 apiKey/apiKeys/baseUrl/model）；
  // 先按 id 从 store 反查完整模型配置，避免所有在线/本地模型被误判为「未就绪」
  let resolved = model;
  if (
    model.id &&
    !model.apiKey &&
    !model.api_key &&
    !model.token &&
    !Array.isArray(model.apiKeys)
  ) {
    const storeModels = useSettingsStore.getState().models;
    const found = Array.isArray(storeModels)
      ? storeModels.find((m) => m.id === model.id)
      : undefined;
    if (found) {
      resolved = { ...found, ...model, model: found.model || model.model || model.modelId };
    }
  }
  const provider = resolved.provider;
  // 本地模型：只需要确认模型名填了即可
  if (provider === 'ollama' || provider === 'lmstudio' || provider === 'local') {
    const localModelName = resolved.model || resolved.modelId || '';
    if (!localModelName.trim?.()) {
      return {
        ok: false,
        reason: `模型「${resolved.name || '未命名'}」的模型名未填写`,
        suggestion: '前往「AI 工具箱 → 模型配置」填写模型名（如 llama3:8b）并启动服务端',
      };
    }
    return { ok: true };
  }
  // 在线 API 类模型：必须填 API Key（支持单密钥、多密钥、同提供商共享密钥池及已连通模型）
  const baseUrl = resolved.baseURL || resolved.baseUrl || resolved.endpoint || resolved.apiBase || '';
  const storeState = useSettingsStore.getState();
  const isConnected = resolved.id ? storeState.getModelConnectionStatus(resolved.id) === 'connected' : false;
  const hasKey = isConnected || hasModelOrSharedKey(resolved, storeState.models || []);
  if (!hasKey && provider !== 'openai-compatible') {
    return {
      ok: false,
      reason: `模型「${resolved.name || resolved.model || resolved.modelId || '未命名'}」的 API 密钥未配置`,
      suggestion: '前往「AI 工具箱 → 模型配置」粘贴有效的 API 密钥',
    };
  }
  if (!hasKey && provider === 'openai-compatible' && !baseUrl.trim?.()) {
    return {
      ok: false,
      reason: `模型「${resolved.name || resolved.model || resolved.modelId || '未命名'}」的 API 密钥与接口地址都未配置`,
      suggestion: '前往「AI 工具箱 → 模型配置」填写 API 密钥或私有接口地址',
    };
  }
  return { ok: true };
}

/**
 * 需要调用 AI 模型的功能入口都调用此函数。
 * 未通过检查时以 Modal + message 双重方式提醒，防止用户漏看。
 *
 * @param featureName 当前功能名称（用于在提醒中标注来源），例如 "AI 品类分析"
 * @returns 是否允许继续执行 AI 调用
 */
export function ensureModelReady(featureName = '此功能'): boolean {
  const result = checkModelReady();
  if (result.ok) return true;

  const title = `无法使用「${featureName}」：${result.reason}`;
  const content = result.suggestion || '请检查模型配置后重试';

  // Modal 阻塞提醒（防止用户继续点击其他按钮）
  Modal.warning({
    title,
    content,
    okText: '我知道了',
    centered: true,
    maskClosable: true,
  });

  // 同时在右上角飘一条轻量提示，避免用户关闭 Modal 后忘了原因
  message.warning({
    content: title,
    duration: 4,
  });

  return false;
}

/**
 * 超时保护包装：
 * 给 Promise 加一个超时兜底，超时后抛出异常，
 * 避免前端 loading 状态长时间无法关闭。
 *
 * @param promise 原始异步任务
 * @param timeoutMs 超时毫秒数，默认 30s（AI 扫榜类长任务建议单独传 180s / 300s）
 * @param featureName 功能名，用于报错提示
 */
export function withTimeout<T>(
  promise: Promise<T>,
  timeoutMs = 30000,
  featureName = 'AI 请求',
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(
        new Error(
          `「${featureName}」超时（${(timeoutMs / 1000).toFixed(0)}s）。` +
            '请检查模型是否已连接、网络是否畅通，或稍后重试。',
        ),
      );
    }, timeoutMs);

    promise
      .then((v) => {
        clearTimeout(timer);
        resolve(v);
      })
      .catch((e) => {
        clearTimeout(timer);
        reject(e);
      });
  });
}
