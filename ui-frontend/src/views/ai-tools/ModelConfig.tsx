import { searchMatch } from '@/utils/pinyinSearch';
import { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import {
  Card, Button, Typography, Space, Tag, Form, Input,
  Tooltip, Popover, App as AntdApp, Popconfirm,
  Badge, Switch, Select,
} from 'antd';
import {
  PlusOutlined, QuestionCircleOutlined,
  EditOutlined, DeleteOutlined, KeyOutlined,
  ApiOutlined,
  ThunderboltOutlined,
  CloudDownloadOutlined,
  ReloadOutlined,
  ArrowLeftOutlined, FolderOpenOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { ModelManagerModal } from '@/components/ai/ModelManagerModal';
import { ManageModelsVisibilityModal } from '@/components/ai/ManageModelsVisibilityModal';
import { TokenSavingsRadar } from '../settings/TokenSavingsRadar';
import { ModelPickerModal } from './ModelPickerModal';
import { VRAMBudgeterModal } from './VRAMBudgeterModal';
import type { ModelPickerItem } from './ModelPickerModal';
import {
  catalogAddress,
  findCatalogEntry,
  useProviderCatalog,
} from '@/components/ai/providerCatalog';
import { useNavigate, useLocation } from 'react-router-dom';
import { usePageCapability } from '../../hooks/usePageCapability';
import { Icon } from '../../design-system/icons';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { healthApi } from '@/api/health';
import client, { aiClient } from '@/api/client';
import { lookupPresetContextWindow } from '@/data/providerPresets';
import { ensureContextCatalog, lookupModelsDevContext } from '@/lib/contextCatalog';
import { aiApi } from '@/api/ai';
import { ProviderAvatar } from '@/components/ProviderAvatar';
import { modelFetchFailureCopy } from './modelFetchCopy';
import { isLocalEndpoint } from './localEndpoint';
import { diagnosisStep } from './diagnosisView';
import {
  MODEL_FETCH_EMPTY_ONE,
  MODEL_DIALOG_NEED_PROVIDER_KEY,
  MODEL_PROVIDER_START_HERE,
  MODEL_PROVIDER_EDIT,
  MODEL_PROVIDER_DELETE,
  MODEL_PROVIDER_DELETE_TITLE,
  MODEL_PROVIDER_DELETE_DONE,
  MODEL_PROVIDER_DELETE_FAILED,
  MODEL_PROVIDER_EMPTY_MODELS,
  providerKeysLabel,
  DIAG_COPY_DONE,
  DIAG_COPY_FAILED,
} from '@/design-system/copy/plainCopy';
import {
  deleteProviderConfirmText,
  isRemovedProvider,
  matchLedgerRow,
  providerSummaryText,
  readProviderLedger,
  type ProviderLedgerRow,
  type ProviderProtocol,
} from './providerLedger';

const { Title, Text } = Typography;

export * from './modelConfigHelpers';
import {
  describeDeclaredWindowSource,
  LOCAL_ENGINE_PROVIDER,
  LOCAL_ENGINE_GROUP_NAME,
  isLocalModelProvider,
  isLocalEngineModel,
  describeEngineState,
  parseDeclaredContextWindow,
  type ModelInfo,
  type DiagnosisResult,
  type DeclaredWindowSource,
  PRESET_MODEL_DEFAULTS,
  normalizeModelName,
  getThemedStyles,
  FEATURE_DOMAINS,
  FEATURE_DOMAIN_CAPABILITY,
  readFallbackChain,
  type FallbackChainEntry,
} from './modelConfigHelpers';
import { DiagnosisResultModal } from './DiagnosisResultModal';
import { LocalModelEditModal } from './LocalModelEditModal';

export interface RecModelItem {
  name: string;
  tag?: string;
  size?: string;
  vram_required?: string;
  desc?: string;
  download_url?: string;
  [key: string]: unknown;
}

export interface GroupedProvider {
  provider: string;
  name: string;
  models: ModelInfo[];
  keys: Array<{ keyId: string; label?: string; maskedKey?: string; enabled?: boolean }>;
  hasEnabled: boolean;
  allEnabled: boolean;
  isLocalFamily: boolean;
  ledgerId?: string;
  baseUrl: string;
  protocol?: ProviderProtocol;
  modelCount?: number;
  keyCount?: number;
  removed?: boolean;
}

// 目录快照的模块级缓存：由组件内的 hook 更新，供本文件的 handler/子渲染查询。
// 取不到就是空数组 —— 一切调用方都必须按"没有就留空"处理，不许回退本地表。
let __providerCatalogCache: ReturnType<typeof useProviderCatalog>['providers'] = [];
const addrOfProvider = (id: string, region: 'auto' | 'cn' | 'intl' = 'auto') =>
  catalogAddress(__providerCatalogCache, id, region);
const entryOfProvider = (id: string) => findCatalogEntry(__providerCatalogCache, id);

// T-195/T-197：供应商地址**只来自后端目录**（GET /api/ai/providers），
// 本文件历史上那张 providerDefaultBaseUrl 表已删除 —— 禁止再加回本地地址表，
// 否则后端改了目录前端不跟着变（用户要求 #7「前后端必须一致」）。

export default function ModelConfig() {
  usePageCapability('/ai/models', 'ModelConfig', 'ai-tools', [
    { id: 'models.list', description: '列出所有模型', type: 'query', permission: 'auto' },
    { id: 'models.get_current', description: '获取当前模型', type: 'query', permission: 'auto' },
    { id: 'models.switch', description: '切换模型', type: 'mutation', permission: 'confirm' },
    { id: 'models.test', description: '测试模型连接', type: 'query', permission: 'auto' },
    { id: 'models.add', description: '添加新模型', type: 'mutation', permission: 'confirm' },
  ], () => [
    { name: 'currentModelId', type: 'string', description: '当前模型ID', value: useSettingsStore.getState().currentModelId || '' },
    { name: 'modelCount', type: 'number', description: '模型总数', value: useSettingsStore.getState().models?.length || 0 },
  ]);

  // 供应商目录（唯一真源：GET /api/ai/providers）。页面组件持有它：下拉选项、地址、
  // 展示名三处都从这里读；拉不到就是空 + 中性提示，不回退任何本地表（T-195 / T-216）。
  const providerCatalog = useProviderCatalog(true);
  // 同一次渲染内 addrOfProvider/entryOfProvider 要能同步读到最新快照，故在渲染体里同步缓存
  __providerCatalogCache = providerCatalog.providers;
  const providerOptions = useMemo(
    () => providerCatalog.providers.map((p) => ({ value: p.id, label: p.name || p.id })),
    [providerCatalog.providers],
  );

  const navigate = useNavigate();
  const location = useLocation();
  // 从其它页面「前往模型配置」跳转而来时显示返回按钮（如作品设置内嵌的 AI 封面创作）。
  // 封面工作台不再是独立路由（2026-09-30 归位到作品设置），故一律回退历史栈而非写死路径。
  const showPrevBack = Boolean((location.state as { from?: string } | null)?.from);
  const theme = useSettingsStore(state => state.theme);
  const models = useSettingsStore(state => state.models);
  const deleteModel = useSettingsStore(state => state.deleteModel);
  const setCurrentModel = useSettingsStore(state => state.setCurrentModel);
  const currentModelId = useSettingsStore(state => state.currentModelId);
  const fetchModels = useSettingsStore(state => state.fetchModels);
  const modelConnectionStatus = useSettingsStore(state => state.modelConnectionStatus);
  const isDark = theme === 'dark';
  const styles = getThemedStyles(isDark);
  
  // 使用 message API（消费 Context）
  const { message: messageApi } = AntdApp.useApp();
  
  // 组件挂载时从后端获取模型列表
  useEffect(() => {
    fetchModels();
  }, []);
  
  const [modalOpen, setModalOpen] = useState(false);
  const [visibilityModalOpen, setVisibilityModalOpen] = useState(false);
  const [vramModalOpen, setVramModalOpen] = useState(false);
  const [editingModel, setEditingModel] = useState<ModelInfo | null>(null);
  const [ggufDetecting, setGgufDetecting] = useState(false);
  const ggufDetectingRef = useRef(false);
  const [form] = Form.useForm();
  const watchedProvider = Form.useWatch('provider', form);
  /** 上下文窗口输入框的实时值：只用来显示「当前生效：… / 未知」，不参与保存判断 */

  const [contextCatalogTick, setContextCatalogTick] = useState(0);
  useEffect(() => {
    let alive = true;
    ensureContextCatalog().then(ok => {
      if (ok && alive) setContextCatalogTick(t => t + 1);
    });
    return () => { alive = false; };
  }, []);
  
  // 使用全局的模型连接状态
  const { 
    setModelConnectionStatus, 
  } = useSettingsStore();

  const toggleProviderEnabled = useSettingsStore(state => state.toggleProviderEnabled);
  // 功能域模型绑定（featureModelMapping）：保存走 store 既有同步（PUT /api/ai/model-config）
  const featureModelMapping = useSettingsStore(state => state.featureModelMapping);
  const setFeatureModelMapping = useSettingsStore(state => state.setFeatureModelMapping);

  // OpenCode 模式视图切换与弹窗控制
  // OpenCode 原生单一架构（已消融传统平铺卡片视图）
  const [managerModalOpen, setManagerModalOpen] = useState(false);
  const [managerInitialView, setManagerInitialView] = useState<'manage' | 'providers' | 'connect'>('manage');
  const [managerInitialProvider, setManagerInitialProvider] = useState<string | undefined>(undefined);
  /** 账本型提供商（ly 等）按 baseUrl 圈定作用域：它们的模型行 provider 都是 custom */
  const [managerInitialBaseUrl, setManagerInitialBaseUrl] = useState<string | undefined>(undefined);
  /** T-386：列表行点「编辑」时带上的模型配置 id —— 提供商弹窗据此就地展开那一行 */
  const [managerInitialModelId, setManagerInitialModelId] = useState<string | undefined>(undefined);
  const [providerSearchText, setProviderSearchText] = useState('');
  const [activeProviderLetter, setActiveProviderLetter] = useState<string | null>(null);
  const providerCardRefs = useRef<Record<string, HTMLDivElement | null>>({});

  // 诊断相关状态
  const [diagnosingModel, setDiagnosingModel] = useState<string | null>(null);
  const [diagnosisResult, setDiagnosisResult] = useState<DiagnosisResult | null>(null);
  const [diagnosisModalOpen, setDiagnosisModalOpen] = useState(false);

  // 架构自动检测状态
  const [detectedArch, setDetectedArch] = useState<{ id: string; preset: { schema?: unknown; label?: string } } | null>(null);


  // 密钥池健康状态（多密钥自动轮换）
  const [keyPools, setKeyPools] = useState<Array<{
    baseUrl: string;
    keys: Array<{
      keyId: string;
      maskedKey: string;
      label: string;
      enabled: boolean;
      status: string;
      statusLabel: string;
      cooldownUntil: number;
      failCount: number;
      lastError: string;
      lastUsedAt: number;
    }>;
  }>>([]);

  const loadKeyPools = useCallback(async () => {
    try {
      const resp = await aiApi.getKeyPools();
      const data = resp?.data ?? resp;
      if (Array.isArray(data)) setKeyPools(data);
    } catch { /* 静默：健康面板非关键路径 */ }
  }, []);

  const normalizePoolUrl = (u?: string) => (u || '').trim().replace(/\/+$/, '').toLowerCase();

  useEffect(() => { loadKeyPools(); }, [loadKeyPools, models]);

  // T-401：提供商账本（GET /api/ai/model-config 的 data.providers）。
  // 卡片上的「N 个模型 · M 份密钥」和协议**只读这里**（用户口径：不许前端自己数密钥）。
  // null = 后端没给 providers 段（老后端 / 拉取失败）：退回本页原有聚合，并且不显示后端数字。
  const [providerLedger, setProviderLedger] = useState<ProviderLedgerRow[] | null>(null);
  // 回退链：后端 PUT 接收引用 {provider, modelId}，地址与密钥由后端解析，前端不经手密钥。
  // null = 后端没给该段；[] = 明确为空链。readFallbackChain 只留 provider/modelId，不带密钥。
  const [fallbackChain, setFallbackChain] = useState<FallbackChainEntry[] | null>(null);
  const loadProviderLedger = useCallback(async () => {
    try {
      const resp = await aiApi.getModelConfigLedger();
      setProviderLedger(readProviderLedger(resp));
      setFallbackChain(readFallbackChain(resp));
    } catch {
      setProviderLedger(null);
      setFallbackChain(null);
    }
  }, []);

  useEffect(() => { loadProviderLedger(); }, [loadProviderLedger, models]);

  const openProviderEditor = (providerId: string, baseUrl?: string) => {
    setManagerInitialView('connect');
    // 传模型行的 provider（如 custom），不是账本 id（如 ly）：
    // 弹窗只认供应商目录 id 或模型行 provider，传 ledgerId 会命中不了、打开空白表单。
    setManagerInitialProvider(providerId);
    setManagerInitialBaseUrl(baseUrl);
    setManagerInitialModelId(undefined);
    setManagerModalOpen(true);
  };

  const [deletingProvider, setDeletingProvider] = useState<string | null>(null);
  /** 原子化删除一家提供商（调用后端 DELETE /ai/model-config/providers/{id} 并刷新账本与模型列表）。 */
  const handleDeleteProvider = async (group: GroupedProvider) => {
    const providerId = String(group.ledgerId || group.provider);
    setDeletingProvider(group.provider);
    try {
      // 走后端原子删除端点（自动剔除 provider + 关联模型 + 级联清洗 + allow_shrink=True，避免 409 缩水拦截）
      await aiApi.deleteProvider(providerId);
      await fetchModels();
      await loadProviderLedger();
      useSettingsStore.getState().fetchModels();
      messageApi.success(MODEL_PROVIDER_DELETE_DONE);
    } catch (err) {
      console.error('[ModelConfig] 删除模型供应商失败:', providerId, err);
      messageApi.error(MODEL_PROVIDER_DELETE_FAILED);
    } finally {
      setDeletingProvider(null);
    }
  };

  const handleResetKey = async (baseUrl: string, keyId: string) => {
    try {
      await aiApi.resetKeyPool({ baseUrl, keyId });
      messageApi.success('已解除标记');
      loadKeyPools();
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string; message?: string } } };
      messageApi.error(err?.response?.data?.detail || err?.response?.data?.message || '解除标记失败');
    }
  };
  
  // Ollama 状态
  const [ollamaStatus, setOllamaStatus] = useState<{ isRunning: boolean; models: string[]; runningModels: string[]; port?: number; url?: string; isEmbedded?: boolean; modelsDir?: string }>({ isRunning: false, models: [], runningModels: [] });

  /**
   * 本机推理引擎的实况（T-370）：状态 + 它真跑的上下文窗口。
   * 只用于「标注」，不参与可用性判断 —— 引擎没起，模型照样留在列表里，只标「未启动」。
   * 拉不到就留空：窗口退回声明/目录，实在没有就如实显示「未识别」，绝不编数字。
   */
  const [visionEngine, setVisionEngine] = useState<{ state: string; contextWindow?: number }>({ state: '' });

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await client.get<{ data?: { state?: string; context_window?: number }; state?: string; context_window?: number }>('/ai/engines/vision/status');
        const data = (res as { data?: { state?: string; context_window?: number } })?.data ?? res;
        if (!alive) return;
        const window = Number((data as { context_window?: number })?.context_window);
        setVisionEngine({
          state: String((data as { state?: string })?.state || ''),
          contextWindow: Number.isFinite(window) && window > 0 ? window : undefined,
        });
      } catch (err) {
        console.warn('[ModelConfig] 视觉引擎状态读取失败，按未启动显示', err);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);
  const [localModels, setLocalModels] = useState<Array<{ filename: string; size: number; size_human: string; registered: boolean }>>([]);

  // 获取本地模型文件列表
  const fetchLocalModels = useCallback(async () => {
    try {
      const res = await client.get<{ success?: boolean; data?: { models?: Array<{ filename: string; size: number; size_human: string; registered: boolean }> } }>('/ollama/local-models');
      const body = res as { success?: boolean; data?: { models?: Array<{ filename: string; size: number; size_human: string; registered: boolean }> } };
      if (body?.success) setLocalModels(body.data?.models || []);
    } catch { /* ignore */ }
  }, []);

  // 检查模型文件的下载/注册状态
  const getFileStatus = useCallback((repoId: string) => {
    const norm = repoId.toLowerCase().replace(/[^a-z0-9]/g, '');
    const local = localModels.find(m => {
      const mNorm = m.filename.replace('.gguf', '').toLowerCase().replace(/[^a-z0-9]/g, '');
      return mNorm.includes(norm) || norm.includes(mNorm);
    });
    if (!local) return null;
    return { downloaded: true, registered: local.registered };
  }, [localModels]);

  // 通用模型列表相关状态（替代原 OpenRouter 专用状态）
  /** 一键拉取全部提供商模型的进行中标记（逐家串行拉取，避免触发限流） */
  const [batchFetchLoading, setBatchFetchLoading] = useState(false);
  /** 一键拉取的候选：只进「选择要添加的模型」对话框，绝不直接落库 */
  const [remotePickerOpen, setRemotePickerOpen] = useState(false);
  const [remotePickerModels, setRemotePickerModels] = useState<ModelPickerItem[]>([]);
  /** 候选的来源地址与上下文元数据：按 uid（provider::modelId）回查，确认时装配 */
  const remotePickerMeta = useRef<Record<string, { baseUrl: string; contextLength?: number }>>({});
  /** 这次从各商真实取到的条数（含已入列的）：顶部提示只说这个数，不许说候选数 */
  const remotePickerTotal = useRef(0);
  /** 本次拉取中「成功返回但为空」的提供商，用于确认/取消后一并交代 */
  const remotePickerEmpty = useRef<string[]>([]);
  
  /**
   * T-382：编辑弹窗顶部那条「密钥与地址归提供商」的只读读数。
   * 本体里 provider 是一等配置对象，密钥/地址挂在提供商下；本单只改编辑界面，
   * 所以这里把同提供商已有条目上的地址与密钥状态**只读**汇总出来，要看/要改都跳提供商编辑。
   */
  const providerScopedInfo = useMemo(() => {
    const pid = String(editingModel?.provider || watchedProvider || '');
    if (!pid) return { providerId: '', label: '', address: '', hasKey: false };
    const siblings = (models || []).filter((m) => m.provider === pid);
    const address = siblings.map((m) => String(m.baseUrl || '').trim()).find(Boolean) || '';
    const hasKey = siblings.some((m) =>
      Array.isArray(m.apiKeys) && m.apiKeys.some((k) => k && k.enabled !== false));
    const label = String(providerOptions.find(p => p.value === pid)?.label || pid);
    return { providerId: pid, label, address, hasKey };
  }, [editingModel, watchedProvider, models, providerOptions]);

  /**
   * 每张模型卡上的「窗口 + 来源」标注（声明 / 目录 / 未识别）。
   * 与后端 resolve_context_window 同顺序，所以卡上写的数字就是预算条用的那个数。
   */
  const windowBadges = useMemo(() => {
    const map: Record<string, { window?: number; source: DeclaredWindowSource }> = {};
    for (const m of models || []) {
      const key = m.model || m.name || m.id;
      const declared = parseDeclaredContextWindow(m.contextWindow).value;
      const dev = declared ? undefined : lookupModelsDevContext(m.provider, key)?.context;
      const builtin = declared || dev ? undefined : lookupPresetContextWindow(m.provider, key);
      // 本地引擎：窗口读引擎启动参数（-c），那是它真跑的数，优先于声明与目录
      const engineWindow = isLocalEngineModel({ provider: m.provider, baseUrl: m.baseUrl, modelId: key })
        ? visionEngine.contextWindow
        : undefined;
      map[m.id] = {
        window: engineWindow ?? declared ?? dev ?? builtin,
        source: engineWindow
            ? 'engine'
            : declared ? 'model' : dev ? 'catalog:models.dev' : builtin ? 'catalog:builtin' : 'unknown',
      };
    }
    return map;
    // contextCatalogTick：目录异步到位后重算一次；引擎实况到位后也要重算
  }, [models, contextCatalogTick, visionEngine.contextWindow]);

  // 将 store 中的 ModelConfig 转换为组件使用的 ModelInfo
  // modelConnectionStatus 作为依赖确保 status 变化时触发重渲染
  const modelInfos: ModelInfo[] = (models || []).map(m => ({
    id: m.id,
    // 显示名与模型 ID 是两件事：弹窗里 name 就是「显示名」，缺省才回落成模型 ID
    name: m.name || m.model || m.id,
    provider: m.provider,
    // T-382：这三个字段原先进不了弹窗（映射时被丢掉），于是编辑时窗口/思考强度永远是空、
    // 启用开关永远是关，保存一次就把它们抹了。这里如实带过去。
    enabled: m.enabled,
    contextWindow: m.contextWindow,
    reasoningEfforts: Array.isArray(m.reasoningEfforts) ? m.reasoningEfforts : undefined,
    apiKey: m.apiKey || '',
    apiKeys: Array.isArray(m.apiKeys) ? m.apiKeys : [],
    baseUrl: m.baseUrl || '',
    modelId: m.model || m.name || m.id,
    maxTokens: m.maxTokens,
    temperature: m.temperature,
    isDefault: m.isDefault || false,
    status: modelConnectionStatus[m.id] || 'disconnected',
    capabilities: m.capabilities && Array.isArray(m.capabilities) ? m.capabilities : undefined,
    imageParams: m.imageParams || undefined,
    videoParams: m.videoParams || undefined,
  }));

  const testModelConnection = async (model: ModelInfo, showMessage = true) => {
    if (showMessage) {
      messageApi.loading({ content: `正在测试 ${model.modelId} 连接...`, key: 'test-conn' });
    }
    try {
      // 多密钥：前端不持有明文，用 keyId 引用后端存储的密钥
      const firstKey = (model.apiKeys || []).find(k => k.enabled !== false);
      const payload: Record<string, any> = {
        baseUrl: model.baseUrl,
        modelId: model.modelId,
        provider: model.provider,
        capabilities: model.capabilities,
      };
      if (model.apiKey) {
        payload.apiKey = model.apiKey;
      } else if (firstKey?.keyId) {
        payload.keyId = firstKey.keyId;
      }
      const resp = await fetch('/api/ai/model-config/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const result = await resp.json();
      const isConnected = result.status === 'connected';
      const errText = result.message || result.detail || '连接测试失败';
      // 保存连接状态到全局 store（含具体错误原因 + 延迟）
      setModelConnectionStatus(model.id, isConnected ? 'connected' : 'error', isConnected ? '' : errText, result.latency_ms || 0);
      if (showMessage) {
        if (isConnected) {
          messageApi.success({ content: '连接测试成功', key: 'test-conn' });
        } else {
          messageApi.error({ content: errText, key: 'test-conn' });
        }
      }
      return isConnected;
    } catch (e: unknown) {
      const errMsg = e instanceof Error ? e.message : String(e || '连接测试请求失败');
      setModelConnectionStatus(model.id, 'error', errMsg);
      if (showMessage) {
        messageApi.error({ content: errMsg, key: 'test-conn' });
      }
      return false;
    }
  };

  // ===== 操作 =====

  /** 一键升级旧配置：补全缺失的 baseUrl、modelId 字段 */
  const handleUpgradeConfig = async () => {
    if (!models || models.length === 0) {
      messageApi.info('没有需要升级的配置');
      return;
    }

    let upgradedCount = 0;
    const upgradedModels = models.map((m) => {
      const updated: Record<string, any> = { ...m };
      const preset = PRESET_MODEL_DEFAULTS[m.provider];
      let changed = false;

      // 补全 baseUrl：地址只来自后端目录，目录没给就留空（不拿本地表兜底）
      if (!updated.baseUrl) {
        const catalogUrl = addrOfProvider(m.provider);
        if (catalogUrl) {
          updated.baseUrl = catalogUrl;
          changed = true;
        }
      }
      // 补全 modelId
      if (!updated.modelId && preset?.modelId) {
        updated.modelId = preset.modelId;
        changed = true;
      }
      // 补全 maxTokens
      if ((!updated.maxTokens || updated.maxTokens === 0) && preset?.maxTokens) {
        updated.maxTokens = preset.maxTokens;
        changed = true;
      }

      if (changed) upgradedCount++;
      return updated;
    });

    if (upgradedCount === 0) {
      messageApi.success('所有配置已是最新，无需升级');
      return;
    }

    try {
      await client.put('/ai/model-config', { models: upgradedModels });
      messageApi.success(`升级完成：已补全 ${upgradedCount} 个模型的缺失字段`);
      fetchModels();
    } catch (e: unknown) {
      const errMsg = e instanceof Error ? e.message : String(e || '未知错误');
      messageApi.error('升级失败: ' + errMsg);
    }
  };

  /** 提供商切换时自动填充 Base URL、Model ID 并重置模型列表 */

  /**
   * T-386 分流（判据：isLocalModelProvider 一处）：
   * · 云端模型 → 提供商弹窗 + 就地展开那一行（照抄本体：模型行在提供商里行内编辑，**没有**独立弹窗）
   * · 本机模型 → 「本机模型设置」弹窗（GGUF 路径 / 加速层 / 线程 / Ollama 地址，本体无对应形态）
   */
  const openEdit = (model: ModelInfo) => {
    if (!isLocalModelProvider(model.provider)) {
      setManagerInitialView('providers');
      setManagerInitialProvider(model.provider);
      setManagerInitialBaseUrl(model.baseUrl);
      setManagerInitialModelId(model.id);
      setManagerModalOpen(true);
      return;
    }
    setManagerInitialModelId(undefined);
    setEditingModel(model);
    // 若已有架构预设，恢复 detectedArch 以驱动 Schema UI
    if (model.architecture && model.parameterSchema) {
      setDetectedArch({ id: model.architecture, preset: { schema: model.parameterSchema, label: model.architecture } });
    } else {
      setDetectedArch(null);
    }
    setModalOpen(true);
  };



  // 使用 useEffect 监听 modalOpen 和 editingModel，确保 Modal 挂载后再设置表单值
  useEffect(() => {
    if (modalOpen && editingModel) {
      // 自动纠正 Agnes 国际站旧地址 → 国内站（两站密钥不互通，国内站密钥在国际站必然 401）
      let baseUrl = editingModel.baseUrl;
      if (editingModel.provider === 'agnes' && baseUrl && baseUrl.includes('apihub.agnes-ai.com')) {
        baseUrl = 'https://api.agnes-ai.cn/v1';
      }
      form.setFieldsValue({
        provider: editingModel.provider,
        apiKey: editingModel.apiKey,
        baseUrl,
        modelId: editingModel.modelId,
        name: editingModel.name || editingModel.modelId,
        maxTokens: editingModel.maxTokens,
        contextWindow: editingModel.contextWindow,
        // 思考强度：静态声明（本体 reasoningEfforts），留空 = 该模型不支持
        reasoningEfforts: Array.isArray(editingModel.reasoningEfforts) && editingModel.reasoningEfforts.length > 0
          ? editingModel.reasoningEfforts
          : undefined,
        enabled: editingModel.enabled !== false,
        temperature: editingModel.temperature,
        capabilities: editingModel.capabilities && editingModel.capabilities.length > 0
          ? editingModel.capabilities
          : undefined,
        imageParams: editingModel.imageParams || undefined,
        videoParams: editingModel.videoParams || undefined,
        // 密钥不再进这个弹窗：apiKeys 一律不回填，保存时也不回传（后端保留原池）
      });
    }
  }, [modalOpen, editingModel, form]);

  /** 本地 GGUF：读取文件头元数据，自动填充模型名称与上下文长度 */
  const autoDetectGguf = async (filePath?: string): Promise<boolean> => {
    const path = (filePath ?? form.getFieldValue('filePath') ?? '').toString().trim();
    if (!path || ggufDetectingRef.current) return false;
    ggufDetectingRef.current = true;
    setGgufDetecting(true);
    try {
      const res = await healthApi.detectGguf(path);
      if (res?.success && res.data) {
        const updates: Record<string, unknown> = {};
        // 模型显示名称始终以文件元数据为准
        if (res.data.model_name) updates.modelId = res.data.model_name;
        // 上下文长度以文件元数据为准
        if (res.data.context_length && Number(res.data.context_length) > 0) updates.maxTokens = Number(res.data.context_length);
        if (Object.keys(updates).length > 0) form.setFieldsValue(updates);
        messageApi.success(`已自动识别模型：${res.data.model_name}${res.data.context_length ? `（上下文 ${res.data.context_length}）` : ''}`);
        return true;
      }
      messageApi.warning(res?.error_msg || '自动识别失败，请检查文件路径');
      return false;
    } catch (e: unknown) {
      const err = e as { response?: { data?: { error_msg?: string; detail?: string } } };
      messageApi.error(err?.response?.data?.error_msg || err?.response?.data?.detail || '自动识别失败，请检查后端服务');
      return false;
    } finally {
      ggufDetectingRef.current = false;
      setGgufDetecting(false);
    }
  };

  const handleSave = async () => {
    await form.validateFields().then(async (values) => {
      let modelId = form.getFieldValue('modelId');
      // 本地模型：仅填了路径时，自动从 GGUF 元数据识别模型名称
      if ((!modelId || !String(modelId).trim()) && values.provider === 'local' && values.filePath) {
        await autoDetectGguf(values.filePath);
        modelId = form.getFieldValue('modelId');
      }
      if (!modelId || !String(modelId).trim()) {
        messageApi.warning('请输入或选择模型 ID');
        return;
      }
      values.modelId = modelId;
      // 显示名可选：留空就与模型 ID 相同（本体里 name 缺省取 id）
      values.name = (values.name && String(values.name).trim()) || modelId;

      const isLocal = values.provider === 'local';
      const isOllama = values.provider === 'ollama';

      if (!isLocal && !isOllama && !values.baseUrl) {
        // 地址是提供商的属性：弹窗里没有输入框，缺地址说明该提供商还没配过
        messageApi.warning('该提供商还没有接口地址，请先在「管理该提供商的密钥与地址」里设置。');
        return;
      }

      // 密钥与接口地址属于提供商（T-382）：这个弹窗不再携带 apiKeys。
      // 后端 PUT 对「未提交 apiKeys」的存量模型保留原密钥池，对新模型也不凭空造密钥，
      // 所以这里既不回传明文，也不会误清提供商已配好的密钥 —— 改密钥请走提供商编辑。
      // ===== 保存动作：显式 PUT 携带 new/keep/replace/delete 标记 =====
      // 不走 store 的 updateModel/addModel（其整表同步会把 apiKeys 序列化为纯元数据，标记与明文全部丢失），
      // 保存完成后再 fetchModels()：GET 恒晚于 PUT 完成，返回的新掩码/删除结果校准 store，杜绝"保存后空白"与残留行。
      const storeState = useSettingsStore.getState();
      const currentDefaultId = storeState.currentModelId;
      const targetId = editingModel ? editingModel.id : String(Date.now());
      const targetPutModel: Record<string, any> = {
        id: targetId,
        name: values.name,
        provider: values.provider,
        // 不带 apiKeys：密钥是提供商的属性，见上面注释
        baseUrl: isLocal ? '' : (isOllama ? values.baseUrl : (values.baseUrl || '')),
        modelId: values.modelId,
        // 最大输出：不填就是「未知」，不编 8192 这种默认值（运行时另有后端兜底，界面不替它编）
        maxTokens: (() => {
          const raw = Number(values.maxTokens);
          return Number.isFinite(raw) && raw > 0 ? raw : undefined;
        })(),
        // 上下文窗口：选填。填了就以模型自己的声明为准；留空 = 不声明（不拿 maxTokens 冒充上下文）
        contextWindow: (() => {
          const parsed = parseDeclaredContextWindow(values.contextWindow);
          // 非法输入保留原值（校验已经拦过）；空 = 不声明
          if (!parsed.ok) return editingModel?.contextWindow || undefined;
          return parsed.value;
        })(),
        // 思考强度：静态声明（本体 reasoningEfforts）；留空则**不带这个字段**
        ...(Array.isArray(values.reasoningEfforts) && values.reasoningEfforts.length > 0
          ? { reasoningEfforts: values.reasoningEfforts }
          : {}),
        // 启用开关：模型行自己的字段（未开启的模型不出现在对话下拉里）
        enabled: values.enabled !== false,
        temperature: values.temperature ?? 0.7,
        topP: values.topP ?? 0.9,
        frequencyPenalty: values.frequencyPenalty ?? 0,
        presencePenalty: values.presencePenalty ?? 0,
        isDefault: !editingModel || currentDefaultId === editingModel.id,
        capabilities: values.capabilities && values.capabilities.length > 0
          ? values.capabilities
          : (editingModel ? editingModel.capabilities : undefined),
        imageParams: values.imageParams && Object.keys(values.imageParams).length > 0
          ? values.imageParams
          : editingModel?.imageParams || undefined,
        videoParams: values.videoParams && Object.keys(values.videoParams).length > 0
          ? values.videoParams
          : editingModel?.videoParams || undefined,
        architecture: values.architecture || detectedArch?.id || editingModel?.architecture || undefined,
        parameterSchema: detectedArch?.preset?.schema || editingModel?.parameterSchema || undefined,
      };
      const putModels: Array<Record<string, unknown>> = storeState.models
        .filter((m) => m.id !== targetId)
        .map((m) => ({
          id: m.id,
          name: m.name,
          provider: m.provider,
          // 非目标模型不携带 apiKeys：后端对未提交 apiKeys 的存量模型保留原池，防误清
          baseUrl: m.baseUrl || '',
          modelId: m.model,
          maxTokens: m.maxTokens || 8192,
          contextWindow: m.contextWindow || undefined,
          temperature: m.temperature ?? 1,
          topP: m.topP ?? 0.9,
          frequencyPenalty: m.frequencyPenalty ?? 0,
          presencePenalty: m.presencePenalty ?? 0,
          isDefault: m.id === currentDefaultId,
          capabilities: m.capabilities && m.capabilities.length > 0 ? m.capabilities : undefined,
          // 整表替换：别的模型行的「启用」与「思考强度」必须原样带上，否则会被这次保存抹掉
          enabled: m.enabled !== false,
          ...(Array.isArray(m.reasoningEfforts) && m.reasoningEfforts.length > 0
            ? { reasoningEfforts: m.reasoningEfforts }
            : {}),
          imageParams: m.imageParams || undefined,
          videoParams: m.videoParams || undefined,
          architecture: (m as unknown as { architecture?: string }).architecture || undefined,
          parameterSchema: (m as unknown as { parameterSchema?: unknown }).parameterSchema || undefined,
        }));
      putModels.push(targetPutModel);

      try {
        const body: Record<string, any> = { models: putModels };
        if (currentDefaultId || !editingModel) {
          body.defaultModelId = editingModel ? currentDefaultId : targetId;
        }
        const resp = await fetch('/api/ai/model-config', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (!resp.ok) {
          messageApi.error(`保存失败（HTTP ${resp.status}），请重试`);
          return;
        }
        if (!editingModel) {
          useSettingsStore.setState({ currentModelId: targetId });
        }
        await useSettingsStore.getState().fetchModels();
        messageApi.success(editingModel ? '模型配置已更新' : '模型添加成功并设为默认');
        if (!isLocal && !isOllama && !providerScopedInfo.hasKey) {
          // 模型行本身没存密钥（密钥归提供商），该提供商还没配过密钥就如实说明下一步
          messageApi.warning(MODEL_DIALOG_NEED_PROVIDER_KEY);
        }
        // 云端模型：保存后立即自动测试连接，更新卡片状态（无需用户手动点「深度检测」）
        const savedModel = (useSettingsStore.getState().models || []).find((m) => m.id === targetId);
        if (savedModel && savedModel.provider !== 'ollama' && savedModel.provider !== 'local') {
          await testModelConnection({
            id: targetId,
            name: savedModel.name,
            provider: savedModel.provider,
            apiKey: savedModel.apiKey ?? '',
            baseUrl: savedModel.baseUrl ?? '',
            modelId: savedModel.model,
            maxTokens: savedModel.maxTokens,
            temperature: savedModel.temperature,
            isDefault: savedModel.isDefault ?? false,
            status: 'connected' as const,
            apiKeys: savedModel.apiKeys,
            capabilities: savedModel.capabilities,
          }, false);
        }
      } catch (e: unknown) {
        const err = e as { message?: string };
        messageApi.error(err?.message || '保存失败，请检查后端服务');
        return;
      }
      setModalOpen(false);
    });
  };

  const handleDelete = async (id: string) => {
    deleteModel(id);
    messageApi.success('模型已删除');
    // 同步已由 Zustand Action 自动触发
  };

  // Ollama 状态检查
  const checkOllamaStatus = async () => {
    try {
      const resp = await fetch('/api/ollama/status');
      const data = await resp.json();
      if (data.success) {
        setOllamaStatus({
          isRunning: data.data?.is_running ?? false,
          models: data.data?.models ?? [],
          runningModels: data.data?.running_models ?? [],
          port: data.data?.port ?? 11434,
          url: data.data?.url ?? 'http://127.0.0.1:11434',
          isEmbedded: data.data?.is_embedded ?? false,
          modelsDir: data.data?.models_dir ?? '',
        });
      }
    } catch (e) {
      setOllamaStatus({ isRunning: false, models: [], runningModels: [] });
    }
  };

  // 仅展示已注册的本地模型 + 所有云端模型（未注册的本地 GGUF 不显示卡片）
  const visibleModelInfos = modelInfos.filter(m => {
    if (m.provider !== 'ollama' && m.provider !== 'local') return true;
    const isRegisteredInOllama = ollamaStatus.models.some(
      name => normalizeModelName(name) === normalizeModelName(m.id)
    );
    const fileStatus = getFileStatus(m.id);
    return isRegisteredInOllama || fileStatus?.registered;
  });

  // OpenCode 架构：按供应商聚合当前已有模型
  const groupedProviders = useMemo(() => {
    const kw = providerSearchText.trim().toLowerCase();
    const map = new Map<string, {
      provider: string;
      name: string;
      models: ModelInfo[];
      keys: Array<{ keyId: string; label?: string; maskedKey?: string; enabled?: boolean }>;
      hasEnabled: boolean;
      allEnabled: boolean;
      /** 本地家族（免 Key，不参与密钥轮换那套云端概念） */
      isLocalFamily: boolean;
      /** 账本里那行的 id（provider 路由字符串与账本 id 不一定同名：custom → ollama-cloud） */
      ledgerId?: string;
      /** 组内第一条非空 baseUrl：账本 id 对不上时按地址认人 */
      baseUrl: string;
      /** 下面三项只在拿到账本时才有值 —— 没有账本就不显示后端数字，也不编 */
      protocol?: ProviderProtocol;
      modelCount?: number;
      keyCount?: number;
      /** 账本说这家已经删掉了（停用 + 0 模型 + 0 密钥）：不再渲染 */
      removed?: boolean;
    }>();

    for (const m of visibleModelInfos) {
      if (kw) {
        const matchName = searchMatch(m.name || '', kw);
        const matchId = searchMatch(m.modelId || '', kw);
        const matchProvider = searchMatch(m.provider || '', kw);
        if (!matchName && !matchId && !matchProvider) continue;
      }
      // 本地引擎模型归到「本地模型」组：判据只认 isLocalEngineModel（读时归一），
      // 所以历史脏数据（provider=custom + 127.0.0.1:8090/v1）也会落到本地，不与云端混列。
      const pKey = isLocalEngineModel(m) ? LOCAL_ENGINE_PROVIDER : (m.provider || 'custom');
      if (!map.has(pKey)) {
        // 展示名只来自目录；目录没这家就显示标识本身，不从本地图标表里捞名字
        const catalogEntry = entryOfProvider(pKey);
        const displayName = pKey === LOCAL_ENGINE_PROVIDER
          ? LOCAL_ENGINE_GROUP_NAME
          : (catalogEntry?.name || pKey);
        map.set(pKey, {
          provider: pKey,
          name: displayName,
          models: [],
          keys: [],
          hasEnabled: false,
          allEnabled: true,
          // 本地家族：provider 身份 + 地址判据（回环 / 内网自定义端点同样免 Key，T-426）
          isLocalFamily: pKey === 'ollama' || pKey === 'local' || pKey === LOCAL_ENGINE_PROVIDER
            || isLocalEndpoint(m.baseUrl, pKey),
          baseUrl: '',
        });
      }
      const group = map.get(pKey)!;
      group.models.push(m);
      if (!group.baseUrl && m.baseUrl) group.baseUrl = m.baseUrl;
      if (m.enabled !== false) group.hasEnabled = true;
      if (m.enabled === false) group.allEnabled = false;

      // 提取密钥池信息
      if (m.apiKeys && m.apiKeys.length > 0) {
        for (const k of m.apiKeys) {
          if (!group.keys.some(ek => ek.keyId === k.keyId)) {
            group.keys.push({
              keyId: k.keyId,
              label: k.label || '密钥',
              maskedKey: k.maskedKey,
              enabled: k.enabled !== false,
            });
          }
        }
      } else if (m.apiKey && !group.keys.some(ek => ek.keyId === 'main')) {
        group.keys.push({
          keyId: 'main',
          label: '主密钥',
          maskedKey: m.apiKey.length > 8 ? `${m.apiKey.slice(0, 4)}...${m.apiKey.slice(-4)}` : '******',
          enabled: true,
        });
      }
    }

    const groups = Array.from(map.values());

    // ② 与后端账本对齐：协议 / 模型数 / 密钥数一律取后端 provider_summary 的字段，
    //    前端一个数都不算（T-401 用户口径）。没有账本就不填，卡片上也不出现这些字样。
    if (providerLedger) {
      // 一行账本最多认一个组：两组的 baseUrl 撞了也不许把同一份数字抄两遍
      const usedRows = new Set<string>();
      for (const group of groups) {
        const row = matchLedgerRow(providerLedger, group);
        if (!row || usedRows.has(row.id)) continue;
        usedRows.add(row.id);
        group.ledgerId = row.id;
        group.protocol = row.protocol || undefined;
        group.modelCount = row.modelCount;
        group.keyCount = row.keyCount;
        if (row.name) group.name = row.name;
        group.removed = isRemovedProvider(row);
      }
      // 账本里有、模型行还聚合不出组的提供商（例如它的模型都在本地列表还没拉到时）：
      // 照样给它一张卡 —— 数字来自后端，模型行只挂后端点名属于它的那些。
      const covered = new Set(groups.map(g => g.ledgerId).filter(Boolean) as string[]);
      for (const row of providerLedger) {
        if (covered.has(row.id) || isRemovedProvider(row)) continue;
        if (kw) {
          const hit = searchMatch([row.name, row.id], kw)
            || row.members.some(mb =>
              searchMatch([mb.name || '', mb.modelId || ''], kw));
          if (!hit) continue;
        }
        const memberIds = new Set(row.members.map(mb => mb.id).filter(Boolean));
        // 只挂后端点名属于这家的模型（按 id 认，绝不按"名字像"猜）——防串组
        const models = memberIds.size > 0 ? modelInfos.filter(m => memberIds.has(m.id)) : [];
        groups.push({
          provider: row.id,
          name: row.name || row.id,
          models,
          keys: [],
          hasEnabled: row.enabled && models.some(m => m.enabled !== false),
          allEnabled: models.every(m => m.enabled !== false),
          // 本地家族只按 provider 身份与地址认（ollama / local / local-engine / 回环 / 内网）：
          // 协议为 ollama 的远端服务照样有密钥，不能拿协议推断「免 Key」。
          isLocalFamily: row.id === 'ollama' || row.id === 'local' || row.id === LOCAL_ENGINE_PROVIDER
            || isLocalEndpoint(row.baseUrl, row.id),
          ledgerId: row.id,
          baseUrl: row.baseUrl,
          protocol: row.protocol || undefined,
          modelCount: row.modelCount,
          keyCount: row.keyCount,
        });
      }
    }

    return groups.filter(g => !g.removed);
    // 目录必须进依赖：展示名来自目录，目录是异步到的；漏了它，名字会卡在
    // "还没拿到目录"那一帧的标识上（'openai'），看起来像「本地表兜住了」。
  }, [visibleModelInfos, providerSearchText, providerCatalog.providers, providerLedger, modelInfos]);

  /** 把新增条目整表写回配置（与 handleSave 同一写入口径：存量模型不携带 apiKeys） */
  const persistAddedModels = async (added: Array<Record<string, any>>) => {
    const storeModels = useSettingsStore.getState().models || [];
    const currentDefaultId = useSettingsStore.getState().currentModelId;
    const putModels = [
      ...storeModels.map((m) => ({
        id: m.id,
        name: m.name,
        provider: m.provider,
        baseUrl: m.baseUrl || '',
        modelId: m.model,
        maxTokens: m.maxTokens || 8192,
        contextWindow: m.contextWindow || undefined,
        temperature: m.temperature ?? 1,
        topP: m.topP ?? 0.9,
        frequencyPenalty: m.frequencyPenalty ?? 0,
        presencePenalty: m.presencePenalty ?? 0,
        isDefault: m.id === currentDefaultId,
        enabled: m.enabled !== false,
        capabilities: m.capabilities && m.capabilities.length > 0 ? m.capabilities : undefined,
      })),
      ...added,
    ];
    const body: Record<string, any> = { models: putModels };
    if (currentDefaultId) body.defaultModelId = currentDefaultId;
    const resp = await fetch('/api/ai/model-config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return { ok: resp.ok, status: resp.status };
  };

  /**
   * 一键拉取：把所有已连接云端提供商的可用模型汇总成候选列表，
   * 交给「选择要添加的模型」勾选（views/ai-tools/ModelPickerModal，与 DSH 本体同构），
   * 只把勾选的项写进配置 —— 拉取不等于「全部启用入列」。
   * 候选里**不含**已在配置里的项（本体口径），条数不设上限、不分页（T-422）。
   * 前端不必持有明文密钥：后端 fetch-remote 对空 apiKey 按 provider 回退存储密钥；
   * 新增条目不携带 apiKeys，调用时按 Provider-Key Sharing 复用同商密钥池（get_model_credentials）。
   * 本地模型（ollama/local）没有 /models 列表接口，不参与。
   */
  const handleFetchAllRemoteModels = async () => {
    if (batchFetchLoading) return;
    // 只问云端：本地家族（ollama / local / local-engine）没有「这家有哪些云模型」这回事。
    // 特别是 T-370 之后本地视觉引擎自成一组（local-engine），漏掉它会让每次一键拉取
    // 都回一句「部分提供商拉取失败：本地模型」——那是我们自己的机器没在跑，不是拉取失败。
    const cloudGroups = groupedProviders.filter(
      (g: GroupedProvider) => !g.isLocalFamily && g.models.length > 0,
    );
    if (cloudGroups.length === 0) {
      messageApi.info('还没有已连接的云端提供商，请先点「连接提供商」接入一家');
      return;
    }
    setBatchFetchLoading(true);
    const candidates: ModelPickerItem[] = [];
    const meta: Record<string, { baseUrl: string; contextLength?: number }> = {};
    const emptyProviders: string[] = [];
    const failed: string[] = [];
    /** 这次真正取到的条数（含已在配置里的），顶部提示要说的是它 */
    let fetchedTotal = 0;
    try {
      const storeModels = useSettingsStore.getState().models || [];
      for (const g of cloudGroups) {
        // 拉取地址：该商任一模型的 baseUrl → 后端目录。**没有第三级**——
        // 本地地址表已删，目录也没给就如实报「缺接口地址」，不猜一个地址去请求。
        const baseUrl = g.models.find((m) => m.baseUrl)?.baseUrl
          || addrOfProvider(g.provider)
          || '';
        if (!baseUrl) {
          failed.push(`${g.name}（缺接口地址）`);
          continue;
        }
        try {
          const resp = await fetch('/api/ai/models/fetch-remote', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ provider: g.provider, baseUrl }),
          });
          const result = await resp.json();
          // 失败原因由后端归一成 reason（T-371）：空 ≠ 失败，其余按类给中性人话，
          // 不回显上游原文 / URL / 状态码（细节进后端日志）。
          if (result.code !== 0) {
            if (result?.data?.reason === 'empty') {
              emptyProviders.push(g.name);
              continue;
            }
            throw new Error(modelFetchFailureCopy(result?.data?.reason));
          }
          const remoteList: Array<{ id: string; name: string; context_length?: number | null }> =
            (result.data?.models || [])
              .map((m: { id?: string; name?: string; context_length?: number | null }) => ({
                id: String(m.id || m.name || ''),
                name: m.name ? String(m.name) : '',
                context_length: m.context_length,
              }))
              .filter((m: { id: string }) => m.id);
          // 空列表不是失败：这家确实没发布模型，记为「无候选」，由提示文案如实交代
          if (remoteList.length === 0) {
            emptyProviders.push(g.name);
            continue;
          }
          fetchedTotal += remoteList.length;
          const already = new Set(
            storeModels
              .filter((m) => m.provider === g.provider)
              .map((m) => String(m.model || '')),
          );
          for (const remote of remoteList) {
            // 已在配置里的**不进候选**（与 DSH 本体同口径）：候选集合本身就不含已添加项，
            // 于是不存在「已添加」置灰行，列表条数也不必再靠灰行凑数。
            if (already.has(remote.id)) continue;
            // 同 id 不同商是两个可勾项，uid 带上提供商
            const uid = `${g.provider}::${remote.id}`;
            meta[uid] = { baseUrl, contextLength: remote.context_length || undefined };
            candidates.push({
              id: remote.id,
              name: remote.name || remote.id,
              uid,
              provider: g.provider,
              providerName: g.name,
            });
          }
        } catch (e: unknown) {
          const err = e as { message?: string };
          failed.push(`${g.name}（${err?.message || '拉取失败'}）`);
        }
      }

      if (candidates.length === 0) {
        if (emptyProviders.length > 0) {
          // 只问了一家、它如实回了空列表 ⇒ 说「这家」（不是整体失败，也不夸大成网络/密钥问题）；
          // 多家都没给 ⇒ 传「没有取到模型，请手动填写」那句（T-371 / T-126R f）
          const onlyOneAsked = cloudGroups.length === 1 && failed.length === 0;
          messageApi.warning(onlyOneAsked ? MODEL_FETCH_EMPTY_ONE : modelFetchFailureCopy('empty'));
        }
        if (failed.length > 0) {
          messageApi.warning(`部分提供商拉取失败：${failed.join('；')}`);
        }
        // 取到了东西但一条都不进候选 ⇒ 只可能是「全都在配置里了」：如实说无新增，
        // 而不是弹一个空对话框
        const allAlreadyIn = fetchedTotal > 0 && emptyProviders.length === 0;
        if (failed.length === 0 && allAlreadyIn) {
          messageApi.success('已核对所有提供商，模型均已入列，无新增');
        }
        return;
      }

      remotePickerMeta.current = meta;
      remotePickerEmpty.current = emptyProviders;
      remotePickerTotal.current = fetchedTotal;
      setRemotePickerModels(candidates);
      if (failed.length > 0) {
        messageApi.warning(`部分提供商拉取失败：${failed.join('；')}`);
      }
      // 拉取到此为止：落库只发生在用户点「添加所选」之后
      setRemotePickerOpen(true);
    } finally {
      setBatchFetchLoading(false);
    }
  };

  /** 只把勾选的候选写进配置：未勾的一项都不加 */
  const handleRemotePickerConfirm = async (picked: ModelPickerItem[]) => {
    setRemotePickerOpen(false);
    if (picked.length === 0) return;
    const meta = remotePickerMeta.current;
    const added: Array<Record<string, any>> = picked.map((p, i) => {
      const provider = p.provider || 'custom';
      const source = meta[p.uid || p.id] || { baseUrl: '' };
      return {
        id: `m-${provider}-${Date.now()}-${i}`,
        name: p.id,
        provider,
        baseUrl: source.baseUrl,
        modelId: p.id,
        maxTokens: 8192,
        temperature: 1,
        topP: 0.9,
        frequencyPenalty: 0,
        presencePenalty: 0,
        isDefault: false,
        enabled: true,
        // 提供商若返回上下文元数据（OpenRouter context_length 等）则一并入列；
        // 没有时由预置目录兜底展示，不拿 maxTokens 冒充
        ...(source.contextLength ? { contextWindow: source.contextLength } : {}),
      };
    });
    const res = await persistAddedModels(added);
    if (!res.ok) {
      messageApi.error(`保存失败（HTTP ${res.status}），拉取结果未入列`);
      return;
    }
    await useSettingsStore.getState().fetchModels();
    const empty = remotePickerEmpty.current;
    // 一头一尾都如实说：这次取到几个（候选总数）、真正写进配置几个；
    // 有哪家回了空列表也点名（空不是失败，用户需要知道为什么少了那家）。
    // 说「取到多少个」用的是真实取得条数（含已在配置里的），不是候选数：
    // 候选数会随已添加量变小，读起来像被截断
    messageApi.success(
      `这次取到 ${remotePickerTotal.current} 个模型，已添加 ${added.length} 个`
      + (empty.length ? `；${empty.join('、')}没有返回模型列表` : ''),
    );
  };

  // 组件挂载时检查 Ollama 状态（带延迟重试 + 周期性刷新 runningModels）
  useEffect(() => {
    checkOllamaStatus();
    fetchLocalModels();
    const retryTimer = setTimeout(() => checkOllamaStatus(), 1500);

    // 每 30 秒刷新一次 runningModels（探测 VRAM 驻留变化）
    const refreshTimer = setInterval(() => checkOllamaStatus(), 30000);

    return () => {
      clearTimeout(retryTimer);
      clearInterval(refreshTimer);
    };
  }, []);

  // Ollama 就绪后，自动检测所有本地模型的连接状态（尊重手动断开黑名单）
  // currentModelId 作为依赖：用户切换默认模型时重新检测，确保新默认模型立即显示已连接
  // 同时修复 'error' 状态：ModelStatusIndicator 超时设为 error，但本地模型实际可用时自动恢复
  useEffect(() => {
    if (!ollamaStatus.isRunning || ollamaStatus.models.length === 0) return;
    const manuallyDisconnected = useSettingsStore.getState().manuallyDisconnected;
    const localModels = modelInfos.filter(
      m => (m.provider === 'ollama' || m.provider === 'local') && (m.status === 'disconnected' || m.status === 'error')
    );
    for (const m of localModels) {
      if (manuallyDisconnected[m.id]) continue;
      const isRegistered = ollamaStatus.models.some(
        name => normalizeModelName(name) === normalizeModelName(m.id)
      );
      if (isRegistered) {
        setModelConnectionStatus(m.id, 'connected');
      }
    }
  }, [ollamaStatus.isRunning, ollamaStatus.models, currentModelId]);

  const handleSetDefault = async (id: string) => {
    setCurrentModel(id);
    // 本地模型：立即同步连接状态 + 即时更新 runningModels + 后台预载入
    const targetModel = models.find(m => m.id === id);
    const isLocal = targetModel?.provider === 'ollama' || targetModel?.provider === 'local';
    if (isLocal) {
      const isRegistered = ollamaStatus.models.some(
        name => normalizeModelName(name) === normalizeModelName(id)
      );
      if (isRegistered && !useSettingsStore.getState().manuallyDisconnected[id]) {
        setModelConnectionStatus(id, 'connected');
        useSettingsStore.getState().addRunningModel(id);
        fetch('/api/health/test-llm', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model_name: id }),
        }).catch(() => {});
      }
    }
    messageApi.success('默认模型已设置');
  };



  const handleTestConnection = async (model: ModelInfo) => {
    await testModelConnection(model, true);
  };

  // 深度诊断 - 获取详细元数据（本地/云端双轨）
  const handleDiagnose = async (model: ModelInfo) => {
    setDiagnosingModel(model.id);
    setDiagnosisResult(null);
    setDiagnosisModalOpen(true);

    const isLocal = model.provider === 'ollama' || model.provider === 'local';

    try {
      let result: DiagnosisResult;
      if (isLocal) {
        // 本地模型：走 ollama 专属硬件诊断接口
        const resp = await aiClient.post('/ollama/diagnose', { model_name: model.modelId });
        const raw = ((resp as { data?: unknown })?.data ?? resp) as Record<string, any>;
        result = {
          status: raw.success ? 'connected' : 'error',
          message: raw.message || '',
          provider: model.provider,
          requestedModel: model.modelId,
          actualModel: raw.success ? model.modelId : null,
          requestId: null,
          latencyMs: null,
          usage: null,
          reasoningContent: null,
          responseContent: null,
          rawResponse: null,
          errorDetail: raw.success ? null : raw.message,
          diagnostics: raw.diagnostics || null,
        };
      } else {
        // 云端模型：走通用 API 测试接口
        const firstKey = (model.apiKeys || []).find(k => k.enabled !== false);
        const diagnosePayload: Record<string, any> = {
          baseUrl: model.baseUrl,
          modelId: model.modelId,
          provider: model.provider,
          capabilities: model.capabilities,
          testPrompt: '你好，请简短回复确认连接正常。',
        };
        if (model.apiKey) {
          diagnosePayload.apiKey = model.apiKey;
        } else if (firstKey?.keyId) {
          diagnosePayload.keyId = firstKey.keyId;
        }
        const rawResp = await aiClient.post('/ai/model-config/diagnose', diagnosePayload);
        const raw = ((rawResp as { data?: unknown })?.data ?? rawResp) as Record<string, any>;
        // T-420：失败时后端照样返回 reason / 真值字段，不能再整包丢掉。
        // 旧写法 raw.code !== 0 就换成一张全 null 的桩，面板才「全 - + 诊断失败」。
        if (raw && (raw.data || raw.status)) {
          result = (raw.data ?? raw) as DiagnosisResult;
        } else {
          // 后端前置拦截（例如没有可用密钥）时才走这里：把原话透出来，别吞成「诊断失败」
          const detail = raw?.detail || raw?.message || '';
          result = {
            status: 'error',
            message: detail,
            provider: model.provider,
            requestedModel: model.modelId,
            actualModel: null,
            requestId: null,
            latencyMs: null,
            usage: null,
            reasoningContent: null,
            responseContent: null,
            rawResponse: null,
            errorDetail: detail || null,
            diagnostics: null,
          };
        }
      }

      setDiagnosisResult(result);
      const diagOk = result.status === 'connected';
      setModelConnectionStatus(model.id, diagOk ? 'connected' : 'error', diagOk ? '' : diagnosisStep(result));
    } catch (e: unknown) {
      const err = e as { message?: string };
      const errMsg = err.message || '诊断请求失败';
      setDiagnosisResult({
        status: 'error',
        message: `诊断请求失败: ${errMsg}`,
        provider: model.provider,
        requestedModel: model.modelId,
        actualModel: null,
        requestId: null,
        latencyMs: null,
        usage: null,
        reasoningContent: null,
        responseContent: null,
        rawResponse: null,
        errorDetail: errMsg,
        diagnostics: null,
      });
      setModelConnectionStatus(model.id, 'error', errMsg);
    } finally {
      setDiagnosingModel(null);
    }
  };

  // 复制到剪贴板（失败要说话，不能静默）
  const copyToClipboard = (text: string, doneText = '已复制到剪贴板') => {
    navigator.clipboard.writeText(text)
      .then(() => messageApi.success(doneText))
      .catch(() => messageApi.error(DIAG_COPY_FAILED));
  };

  // T-420：一键带走可粘贴的排查文本（已脱敏，不含密钥）
  const handleCopyDiagnosis = (text: string) => copyToClipboard(text, DIAG_COPY_DONE);

  return (
    <div style={styles.container}>
      {/* Header */}
      <div style={styles.header}>
        <Space align="center" size={12}>
          <Icon name="settings" size={22} tone="accent" />
          <Title level={4} style={{ margin: 0, ...styles.textWhite }}>模型配置</Title>
          <Text style={styles.textMuted}>管理AI模型连接，配置API密钥和默认参数</Text>
          <Tooltip
            title={
              <div style={{ fontSize: 12, lineHeight: '1.7' }}>
                <strong>使用说明：</strong><br />
                1. 卡片用于配置各个云端 API 密钥和导入本地 GGUF 模型。<br />
                2. 点击卡片右侧「设为默认」可将其激活为全局写作大脑。<br />
                3. <strong>底部状态栏中的「模型名称 ( 在线/离线 )」代表当前默认模型的物理连接状态</strong>。<br />
                4. 如果底部显示离线，请在卡片中点击「立即连接」来激活它。
              </div>
            }
            styles={{ container: { maxWidth: 320 } }}
          >
            <QuestionCircleOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 16, cursor: 'pointer' }} />
          </Tooltip>
        </Space>
      </div>
      {showPrevBack && (
        <div style={{ marginBottom: 12 }}>
          <Button
            type="text"
            icon={<ArrowLeftOutlined />}
            onClick={() => navigate(-1)}
            style={{ color: styles.textWhite?.color, marginRight: 2 }}
          >
            返回
          </Button>
        </div>
      )}

      {/* 用量大盘（B11 从设置移来）：默认折叠，设置页「查看用量」跳到这里 */}
      {/* 用量折叠 + 本地模型入口并一张卡（原两条全宽横条叠放）；本地入口只留一处（B47） */}
      <div style={{ marginBottom: 16, background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', borderRadius: 8, padding: '12px 16px' }}>
      <details id="usage" open={typeof window !== 'undefined' && window.location.hash === '#usage'}>
        <summary style={{ fontSize: 13, fontWeight: 600, cursor: 'pointer', color: 'var(--ds-text-primary)' }}>用量与节省</summary>
        <div style={{ marginTop: 12 }}><TokenSavingsRadar /></div>
      </details>
      <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid var(--ds-border-subtle)', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap' }}>
        <Text style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>本地模型：引擎状态、按显卡推荐与下载都在「本地推理引擎」页。</Text>
        <Space size={8}>
          <Button size="small" onClick={() => setVisibilityModalOpen(true)}>管理在对话中显示的模型</Button>
          <Button size="small" onClick={() => navigate('/settings/local-engine')}>打开本地推理引擎</Button>
        </Space>
      </div>
      </div>

      {/* OpenCode 风格：顶部工具栏与架构视图切换 */}
      <div style={{
        display: 'flex',
        justifyContent: 'space-between',
        alignItems: 'center',
        marginTop: 0,
        marginBottom: 20,
        flexWrap: 'wrap',
        gap: 16,
        padding: '18px 22px',
        borderRadius: 'var(--ds-radius-card)',
        background: 'var(--ds-surface)',
        border: '1px solid var(--ds-border)',
      }}>
        <div style={{ minWidth: 260 }}>
          <Space size={8} align="center">
            <Title level={5} style={{ margin: 0, ...styles.textWhite }}>
              模型与提供商管理
            </Title>
            <span
              data-testid="provider-connected-total"
              style={{
                fontSize: 11,
                color: 'var(--ds-accent)',
                background: 'var(--ds-surface-selected)',
                padding: '1px 8px',
                borderRadius: 'var(--ds-radius-pill)',
                fontWeight: 500,
              }}
            >
              {providerSearchText.trim()
                ? `匹配 ${groupedProviders.length} 家供应商`
                : `共 ${groupedProviders.length} 家供应商`}
            </span>
          </Space>
          <Tooltip title="按提供商聚合 API 密钥与多 Key 自动轮换，精选模型货架一键接入，对话与创作自由切换。">
            <QuestionCircleOutlined
              aria-label="模型与提供商管理说明"
              style={{ color: 'var(--ds-text-tertiary)', fontSize: 14, cursor: 'pointer', marginLeft: 2 }}
            />
          </Tooltip>
        </div>

        <Space size={8} wrap>
          <Input
            prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)' }} />}
            placeholder="搜索模型或提供商..."
            allowClear
            value={providerSearchText}
            onChange={(e) => setProviderSearchText(e.target.value)}
            style={{ width: 200 }}
          />
        {(() => {
          const letterOfGroup = (g: GroupedProvider) => {
            const nCh = (g.name || '').trim().charAt(0).toUpperCase();
            if (nCh >= 'A' && nCh <= 'Z') return nCh;
            const pCh = (g.provider || '').trim().charAt(0).toUpperCase();
            if (pCh >= 'A' && pCh <= 'Z') return pCh;
            return '#';
          };
          const letters = Array.from(new Set(groupedProviders.map(letterOfGroup))).sort((a, b) => {
            if (a === '#') return 1;
            if (b === '#') return -1;
            return a.localeCompare(b, 'en');
          });
          if (letters.length <= 1) return null;
          return (
            <div
              data-testid="provider-list-alpha-bar"
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                gap: 4,
              }}
            >
              <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginRight: 4 }}>
                快跳
              </span>
              {letters.map((letter) => {
                const isActive = activeProviderLetter === letter;
                return (
                  <button
                    key={letter}
                    type="button"
                    data-testid={`provider-list-alpha-${letter}`}
                    onClick={() => {
                      setActiveProviderLetter(letter);
                      const el = providerCardRefs.current[letter];
                      if (el && typeof el.scrollIntoView === 'function') {
                        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
                      }
                    }}
                    title={`跳转到 ${letter} 开头的供应商`}
                    style={{
                      minWidth: 26,
                      height: 24,
                      padding: '0 7px',
                      borderRadius: 'var(--ds-radius-pill)',
                      border: `1px solid ${isActive ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                      background: isActive ? 'var(--ds-surface-selected)' : 'var(--ds-surface-hover)',
                      color: isActive ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                      fontSize: 11,
                      fontWeight: 600,
                      cursor: 'pointer',
                    }}
                  >
                    {letter}
                  </button>
                );
              })}
            </div>
          );
        })()}

          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => {
              setManagerInitialView('providers');
              setManagerInitialProvider(undefined);
              setManagerInitialBaseUrl(undefined);
              setManagerModalOpen(true);
            }}
            style={{ background: 'var(--ds-primary)', borderColor: 'var(--ds-primary)' }}
          >
            连接提供商
          </Button>
          <Tooltip title="拉取所有已连接云端提供商的可用模型，勾选后加入模型列表（密钥自动复用已存配置，无需逐家填写）">
            <Button
              icon={<CloudDownloadOutlined />}
              loading={batchFetchLoading}
              onClick={handleFetchAllRemoteModels}
            >
              一键拉取模型
            </Button>
          </Tooltip>
          <Tooltip title="检测并补齐缺失的模型配置">
            <Button onClick={handleUpgradeConfig}>补齐缺失配置</Button>
          </Tooltip>
          <Tooltip title="按本机显存估算能跑多大的本地模型">
            <Button
              icon={<ThunderboltOutlined />}
              onClick={() => setVramModalOpen(true)}
              style={{ color: 'var(--ds-primary)' }}
            >
              显存预算向导
            </Button>
          </Tooltip>
        </Space>
      </div>

      
      {/* 回落与功能域模型：回退链可编辑（只传引用，密钥后端解析）+
          功能域绑定可编辑（featureModelMapping，保存走既有 PUT /api/ai/model-config）。 */}
      <details
        data-testid="model-routing-card"
        style={{
          marginBottom: 20,
          padding: '16px 22px',
          borderRadius: 'var(--ds-radius-card)',
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
        }}
      >
        <summary style={{ cursor: 'pointer', fontSize: 14, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
          高级：模型回落与分工（默认不用改）
        </summary>
        <Space size={8} align="center" style={{ marginTop: 12 }}>
          <Title level={5} style={{ margin: 0, ...styles.textWhite }}>
            回落与功能域模型
          </Title>
          <Tooltip title="主模型调用失败时，后端按回退链顺序自动切换到下一条；功能域绑定让不同任务优先用指定模型，未绑定或绑定失效时跟随默认模型。">
            <QuestionCircleOutlined
              aria-label="回落与功能域模型说明"
              style={{ color: 'var(--ds-text-tertiary)', fontSize: 14, cursor: 'pointer' }}
            />
          </Tooltip>
        </Space>
        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(min(420px, 100%), 1fr))',
          gap: 24,
          marginTop: 16,
          alignItems: 'start',
        }}>
          <div>
            <Text strong style={{ ...styles.textWhite, fontSize: 13, display: 'block', marginBottom: 10 }}>
              回退链（失败时按顺序切换）
            </Text>
            {fallbackChain === null ? (
              <Text style={{ ...styles.textMuted, fontSize: 12 }}>
                回退链状态暂未读到，刷新页面后重试。
              </Text>
            ) : fallbackChain.length === 0 ? (
              <Text style={{ ...styles.textMuted, fontSize: 12 }}>
                当前没有手动配置回退链：主模型失败时，软件仍会自动从已启用的对话模型里按顺序补候选切换（最多共 5 条）；想固定顺序就在下面选，想完全不切换请停用其他模型。
              </Text>
            ) : null}
            <Select
              aria-label="回落模型选择"
              mode="multiple"
              allowClear
              placeholder="按顺序选择回落模型（主模型失败时依次切换）"
              style={{ width: '100%', marginTop: 12 }}
              value={(fallbackChain || []).map((e) => e.configId
                || (models || []).find((m: any) => m.provider === e.provider
                    && (m.modelId || m.model || m.name) === e.modelId)?.id
                || `${e.provider}::${e.modelId}`)}
              options={(models || [])
                .filter((m: any) => m.enabled !== false)
                .map((m: any) => ({
                  // value 用配置 id：改名/改 modelId 后回退链不失效、不报 400
                  value: m.id,
                  label: `${m.name || m.modelId || m.model || m.id}`,
                }))}
              onChange={async (values: string[]) => {
                const refs = values.slice(0, 8).map((configId) => {
                  const m: any = (models || []).find((x: any) => x.id === configId);
                  return { configId, provider: m?.provider || '',
                           modelId: m?.modelId || m?.model || '', enabled: true };
                });
                try {
                  await client.put('/ai/model-config', { fallbackChain: refs });
                  setFallbackChain(refs);
                  messageApi.success('回落模型已更新');
                } catch {
                  messageApi.error('回落模型保存失败，请重试');
                  loadProviderLedger();
                }
              }}
            />
            <Text style={{ ...styles.textMuted, fontSize: 12, display: 'block', marginTop: 8 }}>
              按选择顺序切换，最多选 8 条（实际尝试上限 5 条，含主模型）。
            </Text>
          </div>
          <div>
            <Text strong style={{ ...styles.textWhite, fontSize: 13, display: 'block', marginBottom: 10 }}>
              功能域模型绑定
            </Text>
            <div style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(min(240px, 100%), 1fr))',
              gap: 14,
            }}>
              {FEATURE_DOMAINS.map((domain) => {
                const cap = FEATURE_DOMAIN_CAPABILITY[domain.key];
                const options = [
                  { value: '', label: '跟随默认模型' },
                  { value: 'auto', label: '自动匹配' },
                  ...(models || [])
                    .filter((m: any) => m.enabled !== false)
                    .filter((m: any) => {
                      const caps: string[] = Array.isArray(m.capabilities) ? m.capabilities : [];
                      if (cap === 'image' || cap === 'video') return caps.includes(cap);
                      return caps.length === 0 || caps.includes('chat');
                    })
                    .map((m: any) => ({
                      value: m.id,
                      label: `${m.name || m.model || m.id}${m.provider ? `（${m.provider}）` : ''}`,
                    })),
                ];
                const current = featureModelMapping?.[domain.key] || '';
                // 绑定指向已删/已停用模型时如实显示失效值，不静默改写用户配置
                const shownOptions = options.some((o) => o.value === current)
                  ? options
                  : [...options, { value: current, label: `${current}（已失效，将跟随默认模型）` }];
                return (
                  <div
                    key={domain.key}
                    data-testid={`feature-domain-${domain.key}`}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 6,
                    }}
                  >
                    <span>
                      <span style={{ fontSize: 13, color: 'var(--ds-text-primary)', display: 'block' }}>
                        {domain.label}
                      </span>
                      <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', display: 'block' }}>
                        {domain.description}
                      </span>
                    </span>
                    <Select
                      aria-label={`${domain.label}模型`}
                      value={current}
                      options={shownOptions}
                      style={{ width: '100%' }}
                      onChange={(value: string) => {
                        setFeatureModelMapping(domain.key, value === '' ? null : value);
                        messageApi.success(`${domain.label}模型绑定已更新`);
                      }}
                    />
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </details>

        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(min(560px, 100%), 1fr))',
          gap: 20,
          alignItems: 'stretch',
        }}>
          {groupedProviders.length === 0 ? (
            <div style={{
              gridColumn: '1 / -1',
              padding: '32px 24px',
              borderRadius: 'var(--ds-radius-card)',
              border: '1px dashed var(--ds-border)',
              background: 'var(--ds-surface-hover)',
              textAlign: 'center',
            }}>
              <Icon name="boxes" size={40} tone="tertiary" />
              <Text
                strong
                data-testid="provider-empty-title"
                style={{ fontSize: 15, ...styles.textWhite, display: 'block', marginTop: 12, marginBottom: 6 }}
              >
                {MODEL_PROVIDER_START_HERE}
              </Text>
              <Text style={{ ...styles.textMuted, display: 'block', marginBottom: 16 }}>
                未找到匹配的模型或提供商：点下方「从精选货架连接提供商」开始：选一家云服务商填入密钥，模型会一起带进来
              </Text>
              <Button
                type="primary"
                icon={<PlusOutlined />}
                onClick={() => {
                  setManagerInitialView('providers');
                  setManagerInitialProvider(undefined);
                  setManagerModalOpen(true);
                }}
              >
                从精选货架连接提供商
              </Button>
            </div>
          ) : (
            (() => {
              providerCardRefs.current = {};
              const seenLetters = new Set<string>();
              return groupedProviders.map((group: GroupedProvider) => {
                const nCh = (group.name || '').trim().charAt(0).toUpperCase();
                const pCh = (group.provider || '').trim().charAt(0).toUpperCase();
                const groupLetter = (nCh >= 'A' && nCh <= 'Z') ? nCh : ((pCh >= 'A' && pCh <= 'Z') ? pCh : '#');
                const isFirstOfLetter = !seenLetters.has(groupLetter);
                if (isFirstOfLetter) seenLetters.add(groupLetter);
              const isGroupAllOn = group.models.length > 0 && group.models.every((m: ModelInfo) => m.enabled !== false);
              // 口径（T-401）：有账本就照抄后端的 modelCount / keyCount。
              // 没有账本（老后端 / 拉取失败）才退回本页聚合出来的行数与去重后的密钥条目
              // ——这是**兜底**，不是主口径：主口径在后端 provider_summary 里。
              const modelCount: number = typeof group.modelCount === 'number' ? group.modelCount : group.models.length;
              const keyCount: number = typeof group.keyCount === 'number'
                ? group.keyCount
                : (group.isLocalFamily ? 0 : group.keys.length);
              const protocol: string = group.protocol || '';
              const groupBaseUrl = group.baseUrl || group.models.find((m: ModelInfo) => m.baseUrl)?.baseUrl || '';
              const matchedPool = groupBaseUrl
                ? keyPools.find((p) => normalizePoolUrl(p.baseUrl) === normalizePoolUrl(groupBaseUrl))
                : undefined;
              const poolBadgeStatus: 'error' | 'warning' | 'success' | 'default' = (() => {
                const poolKeys = matchedPool?.keys ?? [];
                if (poolKeys.some((k) => k.status !== 'normal' && k.status !== 'cooldown')) return 'error';
                if (poolKeys.some((k) => k.status === 'cooldown')) return 'warning';
                if (poolKeys.length > 0) return 'success';
                return 'default';
              })();

              return (
                <div
                  key={group.provider}
                  ref={isFirstOfLetter ? (el) => { providerCardRefs.current[groupLetter] = el; } : undefined}
                  data-provider-letter={groupLetter}
                  // 帧率：屏外供应商卡跳过布局/绘制，滚动与静置都不为屏外列表买单
                  style={{ contentVisibility: 'auto', containIntrinsicSize: 'auto 360px' }}
                >
                <Card
                  data-testid="provider-group"
                  data-provider={group.provider}
                  style={{
                    background: 'var(--ds-surface)',
                    borderRadius: 'var(--ds-radius-card)',
                    border: '1px solid var(--ds-border)',
                    boxShadow: 'none',
                    height: '100%',
                  }}
                  styles={{ body: { padding: 20 } }}
                >
                  {/* 供应商头部 */}
                  <div style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'flex-start',
                    marginBottom: 14,
                    flexWrap: 'wrap',
                    gap: 12,
                    borderBottom: '1px solid var(--ds-border)',
                    paddingBottom: 14,
                  }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flex: '1 1 220px', minWidth: 0 }}>
                      <ProviderAvatar provider={group.provider} size={28} />
                      <div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ fontSize: 16, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                            {group.name}
                          </span>
                          {/* 本地家族（含本地推理引擎）先说「免 Key」：密钥轮换是云端概念，
                              本地模型不吃这一套，本地组里不出现任何轮换字样（T-370）。
                              拿到账本后这些字样已经由摘要行说清楚了（「openai · 4 个模型 · 2 份密钥」），
                              这里的旧标签只在后端没给 providers 段的兜底帧里出现，避免同一件事写两遍。 */}
                          {typeof group.keyCount !== 'number' && (group.isLocalFamily ? (
                            <Tag color="purple" style={{ fontSize: 11, margin: 0 }}>
                              💻 本地免 Key
                            </Tag>
                          ) : keyCount > 1 ? (
                            <Tag color="cyan" style={{ fontSize: 11, margin: 0 }}>
                              🔑 {keyCount} 密钥自动轮换
                            </Tag>
                          ) : keyCount === 1 ? (
                            <Tag style={{ fontSize: 11, margin: 0 }}>
                              🔑 1 密钥
                            </Tag>
                          ) : null)}
                          {group.provider === LOCAL_ENGINE_PROVIDER && (
                            <Tag
                              data-testid="vision-engine-state"
                              color={visionEngine.state === 'ready' ? 'success' : 'default'}
                              style={{ fontSize: 11, margin: 0 }}
                            >
                              {describeEngineState(visionEngine.state)}
                            </Tag>
                          )}
                        </div>
                        {/* 卡片的一句话摘要：协议 · N 个模型 · M 份密钥（数字全部来自后端账本） */}
                        <div
                          data-testid="provider-summary"
                          data-provider={group.provider}
                          data-protocol={protocol}
                          data-model-count={modelCount}
                          data-key-count={group.isLocalFamily ? '' : keyCount}
                          style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 3 }}
                        >
                          {providerSummaryText({
                            // 本地家族没有「协议」这回事：回环端点不按云端口径归类（T-426）
                            protocol: (group.isLocalFamily ? '' : protocol || '') as ProviderProtocol | '',
                            modelCount,
                            keyCount,
                            isLocalFamily: Boolean(group.isLocalFamily),
                          })}
                        </div>
                        {group.provider === LOCAL_ENGINE_PROVIDER ? (
                          <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
                            本机推理引擎 · 不联网、不需要密钥
                          </div>
                        ) : null}
                      </div>
                    </div>

                    {/* 供应商动作栏 */}
                    <Space size={8} wrap style={{ marginLeft: 'auto', justifyContent: 'flex-end', flex: '0 1 auto' }}>
                      {(group.provider === 'ollama' || group.provider === 'local') && (
                        <>
                          <Button
                            size="small"
                            type="primary"
                            icon={<ThunderboltOutlined />}
                            onClick={() => setVramModalOpen(true)}
                          >
                            显存预算与向导
                          </Button>
                          <Button
                            size="small"
                            icon={<FolderOpenOutlined />}
                            onClick={async () => {
                              try {
                                const res = await client.post<{ success?: boolean; message?: string }>('/ollama/open-folder');
                                const body = res as { success?: boolean; message?: string };
                                if (body.success) messageApi.success(body.message || '已打开本地模型文件夹');
                                else messageApi.warning(body.message || '打开失败');
                              } catch {
                                messageApi.error('打开模型文件夹失败');
                              }
                            }}
                          >
                            本地模型文件夹
                          </Button>
                        </>
                      )}
                      {/* 编辑 = 这家的名称/地址/协议/密钥（提供商层只有这一处可改） */}
                      {/* 不带铅笔图标：页面里 .anticon-edit 是「编辑这一行模型」的入口标识，
                          提供商层再挂一个会让「点行上的铅笔」落到这家提供商头上（T-369 e / T-386）。 */}
                      <Button
                        size="small"
                        data-testid="provider-edit"
                        onClick={() => openProviderEditor(String(group.provider), group.baseUrl)}
                      >
                        {MODEL_PROVIDER_EDIT}
                      </Button>
                      {/* 密钥（N）：N 是后端 keyCount，点开就是那家的密钥列表（多密钥轮换复用既有实现） */}
                      {!group.isLocalFamily && (
                        <>
                          <Button
                            size="small"
                            data-testid="provider-keys"
                            data-key-count={keyCount}
                            icon={<KeyOutlined />}
                            onClick={() => openProviderEditor(String(group.provider), group.baseUrl)}
                          >
                            {providerKeysLabel(keyCount)}
                          </Button>
                          <Popover
                            trigger="click"
                            placement="bottomRight"
                            onOpenChange={(open) => { if (open) loadKeyPools(); }}
                            title={(
                              <Space size={8}>
                                <span>密钥池状态（多密钥自动轮换）</span>
                                <Button
                                  size="small"
                                  type="text"
                                  aria-label="刷新密钥池状态"
                                  icon={<ReloadOutlined />}
                                  onClick={() => loadKeyPools()}
                                />
                              </Space>
                            )}
                            content={(
                              <div style={{ minWidth: 280, maxWidth: 420 }}>
                                {matchedPool && matchedPool.keys.length > 0 ? (
                                  matchedPool.keys.map((k) => (
                                    <div key={k.keyId} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6, flexWrap: 'wrap' }}>
                                      <span style={{ fontFamily: 'monospace' }}>{k.maskedKey}</span>
                                      {k.label && <span style={{ color: 'var(--ds-text-tertiary)' }}>{k.label}</span>}
                                      <Tag color={k.status === 'normal' ? 'green' : k.status === 'cooldown' ? 'orange' : 'red'} style={{ margin: 0 }}>
                                        {k.statusLabel}
                                        {k.status === 'cooldown' && k.cooldownUntil > 0
                                          ? `（${Math.max(0, Math.ceil((k.cooldownUntil - Date.now() / 1000)))}秒）`
                                          : ''}
                                      </Tag>
                                      {k.status !== 'normal' && (
                                        <Button size="small" type="link" onClick={() => handleResetKey(matchedPool.baseUrl, k.keyId)}>
                                          重试/解除标记
                                        </Button>
                                      )}
                                    </div>
                                  ))
                                ) : (
                                  <div style={{ color: 'var(--ds-text-tertiary)' }}>
                                    {keyCount > 0 ? '多密钥池已就绪，调用后将显示轮换状态' : '暂无密钥配置'}
                                  </div>
                                )}
                              </div>
                            )}
                          >
                            <Button size="small" type="text" data-testid="provider-key-pool-status">
                              <Space size={4}>
                                <Badge status={poolBadgeStatus} />
                                <span>密钥池状态</span>
                              </Space>
                            </Button>
                          </Popover>
                        </>
                      )}
                      {/* 删除：二次确认；下面还有模型时把「会连带删掉几个模型」说在前面 */}
                      <Popconfirm
                        title={MODEL_PROVIDER_DELETE_TITLE}
                        description={deleteProviderConfirmText(modelCount)}
                        okText={MODEL_PROVIDER_DELETE}
                        cancelText="取消"
                        getPopupContainer={() => document.body}
                        okButtonProps={{ danger: true, 'data-testid': 'provider-delete-ok' } as unknown as import('antd').ButtonProps}
                        onConfirm={() => handleDeleteProvider(group)}
                      >
                        <Button
                          size="small"
                          type="text"
                          danger
                          data-testid="provider-delete"
                          loading={deletingProvider === group.provider}
                        >
                          {MODEL_PROVIDER_DELETE}
                        </Button>
                      </Popconfirm>
                      {/* 「添加模型」编辑卡片已从已连接供应商移除（2026-10-22 用户要求）：
                          补模型走顶栏「一键拉取模型」，不再逐商开大弹窗 */}
                      {/* 本地引擎不归云端提供商管，整家开关对它无效 — 不渲染假开关 */}
                      {group.provider !== LOCAL_ENGINE_PROVIDER && (
                        <Space size={4}>
                          <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>整家开启</span>
                          <Switch
                            size="small"
                            checked={isGroupAllOn}
                            onChange={(checked) => toggleProviderEnabled(group.provider, checked)}
                          />
                        </Space>
                      )}
                    </Space>
                  </div>

                  {/* 该供应商下的模型行列表（紧凑单行：DeepSeek Harness 形态，降面积不降信息） */}
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {group.models.length === 0 && modelCount === 0 && (
                      <Text data-testid="provider-no-models" style={{ fontSize: 12, ...styles.textMuted }}>
                        {MODEL_PROVIDER_EMPTY_MODELS}
                      </Text>
                    )}
                    {group.models.map((model: ModelInfo) => {
                      const isModelOn = model.enabled !== false;
                      const isDefault = model.id === currentModelId;
                      const isImage = (model.capabilities || []).includes('image');
                      const isVideo = (model.capabilities || []).includes('video');
                      const isReasoning = (model.reasoningEfforts || []).length > 0;
                      // 视觉：能力表里有 vision，或这条本来就是本地视觉引擎（脏数据里可能漏了标签）
                      const isVision = (model.capabilities || []).includes('vision') || isLocalEngineModel(model);

                      return (
                        <div
                          key={model.id}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            padding: '8px 14px',
                            borderRadius: 'var(--ds-radius-control)',
                            background: 'var(--ds-surface-hover)',
                            flexWrap: 'wrap',
                            gap: 8,
                          }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: '1 1 auto', minWidth: 160, flexWrap: 'wrap' }}>
                            <span style={{
                              fontSize: 12.5,
                              fontWeight: isModelOn ? 600 : 400,
                              color: isModelOn ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
                            }}>
                              {model.name || model.modelId}
                            </span>
                            {model.modelId && model.modelId !== model.name && (
                              <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                                ({model.modelId})
                              </span>
                            )}
                            {isDefault && (
                              <Tag color="gold" style={{ fontSize: 10, margin: 0, padding: '0 8px', lineHeight: '18px', borderRadius: 999 }}>
                                ⭐ 默认
                              </Tag>
                            )}
                            {/* 能力标签标注 */}
                            {!isImage && !isVideo && (
                              <Tag color="blue" style={{ fontSize: 10, margin: 0, padding: '0 8px', lineHeight: '18px', borderRadius: 999 }}>
                                💬 对话
                              </Tag>
                            )}
                            {isImage && (
                              <Tag color="green" style={{ fontSize: 10, margin: 0, padding: '0 8px', lineHeight: '18px', borderRadius: 999 }}>
                                🎨 生图
                              </Tag>
                            )}
                            {isVideo && (
                              <Tag color="purple" style={{ fontSize: 10, margin: 0, padding: '0 8px', lineHeight: '18px', borderRadius: 999 }}>
                                🎬 视频
                              </Tag>
                            )}
                            {isVision && (
                              <Tag
                                data-testid="model-capability-vision"
                                color="cyan"
                                style={{ fontSize: 10, margin: 0, padding: '0 8px', lineHeight: '18px', borderRadius: 999 }}
                              >
                                👁 视觉
                              </Tag>
                            )}
                            {isReasoning && (
                              <Tag color="magenta" style={{ fontSize: 10, margin: 0, padding: '0 8px', lineHeight: '18px', borderRadius: 999 }}>
                                🧠 深度思考
                              </Tag>
                            )}
                            {/* 窗口读数 + 来源：这个数字哪来的，卡片上就要说清（声明 / 目录 / 未识别） */}
                            {(() => {
                              const info = windowBadges[model.id];
                              if (!info || !info.window) return null;
                              const label = describeDeclaredWindowSource(info.source);
                              return (
                                <Tag
                                  data-testid="model-window-badge"
                                  data-source={info.source}
                                  color={info.source === 'unknown' ? 'default' : 'cyan'}
                                  style={{ fontSize: 10, margin: 0, padding: '0 8px', lineHeight: '18px', borderRadius: 999 }}
                                >
                                  {info.window ? `窗口 ${info.window.toLocaleString()} · ${label}` : `窗口 ${label}`}
                                </Tag>
                              );
                            })()}
                          </div>

                          {/* 模型右侧动作 */}
                          <Space size={8} wrap>
                            {!isDefault && isModelOn && (
                              <Button
                                type="link"
                                size="small"
                                onClick={() => handleSetDefault(model.id)}
                                style={{ padding: 0, fontSize: 11, color: 'var(--ds-warning)' }}
                              >
                                设为默认
                              </Button>
                            )}
                            <Tooltip title="测试连通性">
                              <Button
                                type="text"
                                size="small"
                                icon={<ApiOutlined />}
                                onClick={() => handleTestConnection(model)}
                                style={{ color: 'var(--ds-info)' }}
                              />
                            </Tooltip>
                            <Tooltip title="深度诊断">
                              <Button
                                type="text"
                                size="small"
                                icon={<ThunderboltOutlined />}
                                onClick={() => handleDiagnose(model)}
                                style={{ color: 'var(--ds-warning)' }}
                              />
                            </Tooltip>
                            <Tooltip title={isLocalModelProvider(model.provider) ? '本机模型设置' : '编辑模型'}>
                              <Button
                                type="text"
                                size="small"
                                icon={<EditOutlined />}
                                data-testid="model-row-edit"
                                data-local={isLocalModelProvider(model.provider) ? 'true' : 'false'}
                                aria-label={isLocalModelProvider(model.provider) ? '本机模型设置' : '编辑模型'}
                                onClick={() => openEdit(model)}
                              />
                            </Tooltip>
                            <Popconfirm title="确定删除此模型？" onConfirm={() => handleDelete(model.id)}>
                              <Tooltip title="删除模型">
                                <Button
                                  type="text"
                                  size="small"
                                  icon={<DeleteOutlined />}
                                  danger
                                />
                              </Tooltip>
                            </Popconfirm>
                            {/* 批4A：可见性开关只留一处（上方「管理在对话中显示的模型」弹窗，与对话里同一入口），
                                这里只显示状态，不再双处各一个开关。 */}
                            {!isModelOn && <Tag style={{ margin: 0 }}>已停用</Tag>}
                          </Space>
                        </div>
                      );
                    })}
                  </div>
                </Card>
                </div>
              );
            });
            })()
          )}
        </div>

      {/* 本机模型设置（已抽取到独立子组件 LocalModelEditModal） */}
      <LocalModelEditModal
        open={modalOpen}
        onCancel={() => { setModalOpen(false); form.resetFields(); }}
        onOk={handleSave}
        form={form}
        watchedProvider={watchedProvider}
        ggufDetecting={ggufDetecting}
        autoDetectGguf={() => autoDetectGguf()}
      />

      {/* 诊断结果 Modal（已抽取到独立子组件 DiagnosisResultModal） */}
      <DiagnosisResultModal
        open={diagnosisModalOpen}
        onClose={() => setDiagnosisModalOpen(false)}
        diagnosingModel={diagnosingModel}
        diagnosisResult={diagnosisResult}
        isDark={isDark}
        providerOptions={providerOptions}
        onCopyDiagnosis={handleCopyDiagnosis}
      />

      {/* 一键拉取的候选：与模型管理弹窗同一个勾选对话框，未勾选的一律不落库 */}
      <ModelPickerModal
        open={remotePickerOpen}
        models={remotePickerModels}
        onCancel={() => setRemotePickerOpen(false)}
        onConfirm={handleRemotePickerConfirm}
      />

      <ManageModelsVisibilityModal open={visibilityModalOpen} onClose={() => setVisibilityModalOpen(false)} isDark={isDark} />
      {/* OpenCode 模型与提供商管理弹窗 */}
      <ModelManagerModal
        open={managerModalOpen}
        onClose={() => {
          setManagerModalOpen(false);
          setManagerInitialModelId(undefined);
          setManagerInitialBaseUrl(undefined);
        }}
        isDark={isDark}
        initialView={managerInitialView}
        initialProvider={managerInitialProvider}
        initialBaseUrl={managerInitialBaseUrl}
        initialModelId={managerInitialModelId}
      />

      {/* 本地显存预算器与开箱向导弹窗（不足 3 闭环） */}
      <VRAMBudgeterModal
        open={vramModalOpen}
        onClose={() => setVramModalOpen(false)}
        onSelectPreset={(modelTag) => {
          try { localStorage.setItem('libai_vram_preset_model', modelTag); } catch { /* ignore */ }
          setVramModalOpen(false);
          messageApi.info(`已记住推荐模型 ${modelTag}，去本地推理引擎页下载/启用它（尚未下载，也未切换当前模型）`);
          navigate('/settings/local-engine');
        }}
      />

    </div>
  );
}
