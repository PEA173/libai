import React, { useEffect, useMemo, useState } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  App, Modal, Input, Button, Segmented, Select, Switch, Typography, Tooltip,
  message as staticMessage,
} from 'antd';
import {
  PlusOutlined, DeleteOutlined, CloudDownloadOutlined, ReloadOutlined,
   EyeOutlined, EyeInvisibleOutlined,
} from '@ant-design/icons';
import { useSettingsStore } from '@/stores/useSettingsStore';
import type { ModelConfig } from '@/stores/useSettingsStore';
import { MODEL_PRESETS, seedModelRows } from '@/data/providerPresets';
import client from '@/api/client';
import {
  PROVIDER_EMPTY_HINT, PROVIDER_LOAD_ERROR,
  addressRegionOptions, entryAddress, hasAddressRegions,
  useProviderCatalog,
} from './providerCatalog';
import type { AddressRegion, ProviderCatalogEntry } from '@/api/providers';
import { modelFetchFailureCopy } from '@/views/ai-tools/modelFetchCopy';
import { buildModelConfigTable } from '@/views/ai-tools/modelRowFields';
import type { ModelRowPatch } from '@/views/ai-tools/modelRowFields';
import { normalizeBaseUrl } from '@/views/ai-tools/providerLedger';
import { panelModalProps } from '@/design-system/layout/panelBounds';
import { ModelPickerModal } from './ModelPickerModal';
import type { ModelPickerItem } from './ModelPickerModal';
import {
  PROVIDER_ADDRESS_PLACEHOLDER,
  PROVIDER_ADVANCED_CLOSE,
  PROVIDER_ADVANCED_OPEN,
  PROVIDER_CANCEL,
  PROVIDER_CUSTOM_MODELS,
  PROVIDER_CUSTOM_MODELS_PLACEHOLDER,
  PROVIDER_CUSTOM_NAME,
  PROVIDER_CUSTOM_NAME_PLACEHOLDER,
  PROVIDER_FIELD_ADDRESS,
  PROVIDER_FIELD_API_KEY,
  PROVIDER_FIELD_PROVIDER,
  PROVIDER_FIELD_REGION,
  PROVIDER_INTRO_CATALOG,
  PROVIDER_INTRO_CUSTOM,
  PROVIDER_KEY_ADD,
  PROVIDER_KEY_EMPTY,
  PROVIDER_KEY_HIDE,
  PROVIDER_KEY_LABEL_PLACEHOLDER,
  PROVIDER_KEY_REMOVE,
  PROVIDER_KEY_ROTATION_HINT,
  PROVIDER_KEY_SHOW,
  PROVIDER_MODAL_TITLE_EDIT,
  PROVIDER_MODAL_TITLE_NEW,
  PROVIDER_MODEL_ADD,
  PROVIDER_MODEL_FETCH,
  PROVIDER_MODEL_FETCH_NEED_ADDRESS,
  PROVIDER_MODEL_ID_PLACEHOLDER,
  PROVIDER_MODEL_NAME_PLACEHOLDER,
  PROVIDER_MODEL_REMOVE,
  PROVIDER_MODELS_CUSTOMIZED,
  PROVIDER_MODEL_RESTORE,
  PROVIDER_NEED_ADDRESS,
  PROVIDER_NEED_KEY,
  PROVIDER_NEED_MODEL,
  PROVIDER_NEED_PROVIDER,
  PROVIDER_PROVIDER_PLACEHOLDER,
  PROVIDER_REGION_HINT,
  PROVIDER_RELOAD,
  PROVIDER_REMOVE_CONFIRM_CANCEL,
  PROVIDER_REMOVE_CONFIRM_DETAIL,
  PROVIDER_REMOVE_CONFIRM_OK,
  providerRemoveConfirmTitle,
  PROVIDER_NOTHING_CHANGED,
  PROVIDER_SAVE,
  PROVIDER_SAVE_CONNECT,
  PROVIDER_SAVE_FAILED_NEXT,
  PROVIDER_SAVED,
  PROVIDER_SAVING,
  PROVIDER_SCOPE_HINT,
  PROVIDER_TAB_CATALOG,
  PROVIDER_TAB_CUSTOM,
  providerEnvMissingHint,
  providerEnvPresentHint,
  providerSaveBlockedCopy,
  providerKeyPlaceholderWithEnv,
  providerModelDirTitle,
} from '@/design-system/copy/plainCopy';

const { Text } = Typography;

export interface ModelManagerModalProps {
  open: boolean;
  onClose: () => void;
  isDark?: boolean;
  initialView?: 'manage' | 'providers' | 'connect';
  initialProvider?: string;
  /**
   * 账本型提供商（例如 ly）的模型行 provider 是 `custom`，但账本 id 是 `ly`。
   * 传入该组第一条 baseUrl，用来把 custom 路由下的模型按地址精确圈定，
   * 避免「编辑 ly」时把其它自定义端点的模型/密钥一起带上。
   */
  initialBaseUrl?: string;
  /**
   * T-386：列表行点「编辑」时打开本弹窗并定位到这个模型行（就地展开该行的高级字段）。
   * 没有它就只是「连接提供商」。
   */
  initialModelId?: string;
}

type TabKey = 'catalog' | 'custom';

/** 一行模型。字段与 DSH 本体一致：调用名 + 模型名 + 高级里的容量/输入类型/推理档位。 */
interface ModelRow {
  /** 渲染用稳定键 */
  key: string;
  /** 已保存的模型配置 id；新行没有 */
  configId?: string;
  /** 调用名（模型 ID） */
  id: string;
  /** 模型名（显示名）；留空就用调用名 */
  name: string;
  capabilities?: string[];
  reasoningEfforts?: string[];
  enabled: boolean;
}

/** 一行密钥。密钥池挂在提供商下，同一接口地址的模型共用它。 */
interface KeyRow {
  keyId: string;
  /** 明文；已存密钥拿不到明文时为空 */
  key: string;
  /** 已存密钥的掩码显示 */
  maskedKey?: string;
  label: string;
  enabled: boolean;
  stored: boolean;
  revealed: boolean;
}

type EnvKeyStatus = { env_name: string; present: boolean };

/** Segmented 的 value 必须与 TabKey 同域：选项文字只是 label，不能拿来当状态值 */
const TAB_OPTIONS: { label: string; value: TabKey }[] = [
  { label: PROVIDER_TAB_CATALOG, value: 'catalog' },
  { label: PROVIDER_TAB_CUSTOM, value: 'custom' },
];

const ZH_PINYIN_COLLATOR = new Intl.Collator('zh-Hans-CN-u-co-pinyin', {
  sensitivity: 'base',
  numeric: true,
});

const PINYIN_INITIAL_BOUNDS: ReadonlyArray<readonly [string, string]> = [
  ['A', '阿'], ['B', '芭'], ['C', '擦'], ['D', '搭'], ['E', '蛾'],
  ['F', '发'], ['G', '噶'], ['H', '哈'], ['J', '击'], ['K', '喀'],
  ['L', '垃'], ['M', '妈'], ['N', '拿'], ['O', '哦'], ['P', '啪'],
  ['Q', '期'], ['R', '然'], ['S', '撒'], ['T', '塌'], ['W', '挖'],
  ['X', '昔'], ['Y', '压'], ['Z', '匝'],
];

function providerSortInitial(label: string): string {
  const ch = (label || '').trim().charAt(0);
  if (!ch) return '~';
  if (/[A-Za-z]/.test(ch)) return ch.toUpperCase();
  if (/[\u4e00-\u9fff]/.test(ch)) {
    for (let i = PINYIN_INITIAL_BOUNDS.length - 1; i >= 0; i--) {
      if (ZH_PINYIN_COLLATOR.compare(ch, PINYIN_INITIAL_BOUNDS[i][1]) >= 0) {
        return PINYIN_INITIAL_BOUNDS[i][0];
      }
    }
    return 'A';
  }
  return ch.toUpperCase();
}

function compareProviderDisplayName(a: string, b: string): number {
  const ia = providerSortInitial(a);
  const ib = providerSortInitial(b);
  if (ia !== ib) return ia.localeCompare(ib, 'en', { numeric: true });
  return ZH_PINYIN_COLLATOR.compare(a, b);
}

const splitIds = (raw: string): string[] =>
  raw.split(/[\n,，]/).map(s => s.trim()).filter(s => s.length > 0);

/** 模型 id 的比对口径：取消勾选传回来的是展示用的 id，比对必须忽略空白与大小写 */
const normId = (raw: string): string => raw.trim().toLowerCase();

/** 提取提供商的 A–Z 首字母（优先英文显示名首字母，中文名回退到 id 首字母，其余归 #） */
const providerInitialLetter = (name?: string, id?: string): string => {
  const nCh = (name || '').trim().charAt(0).toUpperCase();
  if (nCh >= 'A' && nCh <= 'Z') return nCh;
  const iCh = (id || '').trim().charAt(0).toUpperCase();
  if (iCh >= 'A' && iCh <= 'Z') return iCh;
  return '#';
};

/** 掩码：只露头尾，中间固定省略号 */
const maskKey = (raw: string): string => {
  const text = raw.trim();
  if (text.length <= 8) return text.length === 0 ? '' : '••••';
  return text.slice(0, 5) + '••••' + text.slice(-4);
};

const blankKeyRow = (): KeyRow => ({
  keyId: 'new', key: '', label: '', enabled: true, stored: false, revealed: false,
});

let rowSeq = 0;
const nextRowKey = (): string => {
  rowSeq += 1;
  return 'row-' + String(rowSeq);
};

const modelToRow = (model: ModelConfig): ModelRow => {
  const raw = model as Record<string, any>;
  return {
    key: 'saved-' + model.id,
    configId: model.id,
    id: String(raw.model || raw.modelId || raw.name || ''),
    name: String(model.name || ''),
    capabilities: Array.isArray(raw.capabilities) ? raw.capabilities : undefined,
    reasoningEfforts: Array.isArray(raw.reasoningEfforts) && raw.reasoningEfforts.length > 0
      ? raw.reasoningEfforts
      : undefined,
    enabled: raw.enabled !== false,
  };
};

/** 预设行：只有 id/name，容量留空（靠占位提示，不编数字） */
const presetToRow = (row: { id: string; name: string }): ModelRow => ({
  key: nextRowKey(),
  id: row.id,
  name: row.name === row.id ? '' : row.name,
  enabled: true,
});

export const ModelManagerModal: React.FC<ModelManagerModalProps> = ({
  open,
  onClose,
  isDark: _isDark = false,
  initialProvider,
  initialBaseUrl,
  initialModelId,
}) => {
  const { models, addModel } = useSettingsStore();
  const appMessage = App.useApp()?.message;
  /**
   * <App> 上下文里拿到的 message 才渲染在视口内（antd v6 静态 message 会落在视口上方，
   * 实测 y≈-55px：DOM 有、用户看不见）。独立挂载（t388 harness / 单元测试）没有这层上下文，
   * 退回静态 message —— 那些场景没有真实用户在看。
   */
  const message = appMessage && typeof appMessage.success === 'function'
    ? appMessage
    : staticMessage;
  /**
   * 移除确认走 antd 的 modal 上下文（同在 <App> 里才渲染在视口内）；
   * 独立挂载（harness / 单元测试没有这层上下文）退回静态 Modal.confirm。
   */
  const appModal = App.useApp()?.modal;

  const [tab, setTab] = useState<TabKey>('catalog');
  const [providerId, setProviderId] = useState('');
  const [providerAlphaFilter, setProviderAlphaFilter] = useState<string | null>(null);
  const [keyRows, setKeyRows] = useState<KeyRow[]>([blankKeyRow()]);
  /** 用户动过密钥池（加/删/改/启停）才提交 apiKeys；没动就整段不提交，后端保留旧池 */
  const [keysTouched, setKeysTouched] = useState(false);
  const [baseUrl, setBaseUrl] = useState('');
  /**
   * custom 路由下的地址作用域：账本型提供商（ly 等）的 provider 字符串都是 custom，
   * 必须再按 baseUrl 圈定，否则编辑 ly 会连带其它自定义端点。
   */
  const [baseUrlScope, setBaseUrlScope] = useState('');
  const [modelRows, setModelRows] = useState<ModelRow[]>([]);

  const [showAdvanced, setShowAdvanced] = useState(false);
  const [envStatus, setEnvStatus] = useState<EnvKeyStatus | null>(null);
  const [fetching, setFetching] = useState(false);
  const [saving, setSaving] = useState(false);
  // 「选择要添加的模型」对话框：候选列表只来自本次拉取，勾选后才落进模型目录
  const [pickerOpen, setPickerOpen] = useState(false);
  const [remoteModels, setRemoteModels] = useState<ModelPickerItem[]>([]);
  // 地址区域：按供应商记（默认 auto = 由后端按本机区域解析）；单地址家不显示这项
  const [regionById, setRegionById] = useState<Record<string, AddressRegion>>({});
  // 用户手填地址后置 true：此后再怎么切区域都不许覆盖他填的地址
  const [baseUrlTouched, setBaseUrlTouched] = useState(false);

  // 自定义模型 API：手填名称 / 地址 / 模型 ID / 密钥
  const [customName, setCustomName] = useState('');
  const [customBaseUrl, setCustomBaseUrl] = useState('');
  const [customModelIds, setCustomModelIds] = useState('');
  const [customApiKey, setCustomApiKey] = useState('');

  // 供应商目录只来自后端（拉不到 = 空列表 + 中性提示，没有本地兜底表）
  const { providers, loading: catalogLoading, error: catalogError, reload: reloadCatalog } =
    useProviderCatalog(open);

  const findEntry = (pid: string): ProviderCatalogEntry | undefined =>
    providers.find(p => p.id === pid)
    || providers.find(p => Array.isArray(p.aliases) && p.aliases.includes(pid));

  const selectedProvider: ProviderCatalogEntry | undefined = useMemo(
    () => (providerId ? findEntry(providerId) : undefined),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [providerId, providers],
  );

  const region: AddressRegion = regionById[providerId] || 'auto';
  /** 当前应填进地址框的目录地址（auto = 后端解析结果） */
  const catalogDefaultUrl = entryAddress(selectedProvider, region);

  const activeProvider = tab === 'catalog' ? providerId : 'custom';
  const envName = envStatus?.env_name || '';
  const envPresent = envStatus?.present === true;
  const requiresKey = tab === 'custom' ? true : selectedProvider?.requiresKey !== false;

  /** 已保存的模型：编辑态判断、整表保存都要看它们 */
  const savedModels = useMemo(() => {
    if (tab !== 'catalog' || !providerId) return [];
    const scoped = providerId === 'custom' && Boolean(baseUrlScope);
    return models.filter(m => m.provider === providerId
      && (!scoped || normalizeBaseUrl(m.baseUrl) === baseUrlScope));
  }, [models, providerId, tab, baseUrlScope]);
  /** 已有模型 = 编辑；一个都没有 = 新建连接（底部按钮据此改文案） */
  const isEditingProvider = Boolean(initialModelId) || savedModels.length > 0;

  const providerOptions = useMemo(
    () =>
      [...providers]
        .sort((a, b) => compareProviderDisplayName(a.name || a.id, b.name || b.id))
        .map(p => {
          const configured = models.some(m => m.provider === p.id);
          return {
            value: p.id,
            label: configured ? ((p.name || p.id) + ' · 已配置') : (p.name || p.id),
            letter: providerInitialLetter(p.name, p.id),
          };
        }),
    [models, providers],
  );

  const providerLetters = useMemo(() => {
    const set = new Set<string>();
    for (const opt of providerOptions) set.add(opt.letter);
    return Array.from(set).sort((a, b) => {
      if (a === '#') return 1;
      if (b === '#') return -1;
      return a.localeCompare(b, 'en');
    });
  }, [providerOptions]);

  const displayedProviderOptions = useMemo(() => {
    if (!providerAlphaFilter) return providerOptions;
    return providerOptions.filter(opt => opt.letter === providerAlphaFilter);
  }, [providerOptions, providerAlphaFilter]);

  const firstTypedKey = (): string => {
    const typed = keyRows.find(row => row.enabled && row.stored === false && row.key.trim().length > 0);
    if (typed) return typed.key.trim();
    const stored = keyRows.find(row => row.enabled && row.stored && row.key.trim().length > 0);
    return stored ? stored.key.trim() : '';
  };

  /** 环境变量认证状态：只取后端探测结果，前端不自带 provider→变量名 的表 */
  const loadEnvStatus = async (provider: string) => {
    if (!provider) {
      setEnvStatus(null);
      return;
    }
    try {
      const data: any = await client.get('/ai/model-config/env-key-status', {
        params: { provider },
      });
      setEnvStatus({
        env_name: String(data?.env_name || ''),
        present: data?.present === true,
      });
    } catch {
      setEnvStatus(null);
    }
  };

  /** 该提供商已保存的密钥池（同一池在每行上重复存一份，这里按 keyId 去重） */
  const seedKeyRows = (pid: string, scopeBaseUrl: string = ''): KeyRow[] => {
    const pool: KeyRow[] = [];
    for (const model of models.filter(m => m.provider === pid
      && (!scopeBaseUrl || normalizeBaseUrl(m.baseUrl) === scopeBaseUrl))) {
      for (const entry of (model.apiKeys || [])) {
        if (!entry || !entry.keyId || pool.some(row => row.keyId === entry.keyId)) continue;
        pool.push({
          keyId: entry.keyId,
          key: String(entry.key || ''),
          maskedKey: String(entry.maskedKey || maskKey(String(entry.key || ''))),
          label: String(entry.label || ''),
          enabled: entry.enabled !== false,
          stored: true,
          revealed: false,
        });
      }
    }
    return pool.length > 0 ? pool : [blankKeyRow()];
  };

  /** 选中提供商后：回填该提供商已保存的地址、密钥池与模型目录，否则用目录地址 */
  const seedFromProvider = (
    pid: string,
    nextRegion: AddressRegion = 'auto',
    scopeBaseUrl: string = baseUrlScope,
  ) => {
    const entry = findEntry(pid);
    const scope = pid === 'custom' ? normalizeBaseUrl(scopeBaseUrl) : '';
    const existing = models.filter(m => m.provider === pid
      && (!scope || normalizeBaseUrl(m.baseUrl) === scope));
    setBaseUrlTouched(false);
    setKeysTouched(false);
    const seededKeys = seedKeyRows(pid, scope);
    setKeyRows(seededKeys);
    if (existing.length > 0) {
      setBaseUrl(existing[0].baseUrl || entryAddress(entry, nextRegion) || '');
      setModelRows(existing.map(modelToRow));
      return;
    }
    setBaseUrl(entryAddress(entry, nextRegion));
    // 未填写/未保存 API Key 的云端提供商默认留空模型目录，避免误以为已预装模型
    const hasStoredKey = seededKeys.some(k => k.stored || k.key.trim().length > 0);
    setModelRows(hasStoredKey || entry?.requiresKey === false ? seedModelRows(pid).map(presetToRow) : []);
  };

  /** 切地址区域：只有用户没手填过地址时才跟着目录换，手填的永远优先 */
  const handleRegionChange = (next: AddressRegion) => {
    if (!providerId) return;
    setRegionById(prev => ({ ...prev, [providerId]: next }));
    if (!baseUrlTouched) setBaseUrl(entryAddress(selectedProvider, next));
  };

  useEffect(() => {
    if (!open) return;
    setKeysTouched(false);
    setShowAdvanced(false);
    setSaving(false);
    setFetching(false);
    setPickerOpen(false);
    setProviderAlphaFilter(null);
    setRemoteModels([]);
    setCustomName('');
    setCustomBaseUrl('');
    setCustomModelIds('');
    setCustomApiKey('');
    // 提供商既可能在目录里，也可能是「自定义模型 API」这种目录外但已存了模型的行（provider 名仍在）
    const target = initialProvider && (
      providers.some(p => p.id === initialProvider || p.aliases.includes(initialProvider))
      || models.some(m => m.provider === initialProvider)
    )
      ? initialProvider
      : '';
    if (target) {
      const initialScope = target === 'custom' ? normalizeBaseUrl(initialBaseUrl) : '';
      setBaseUrlScope(initialScope);
      setTab('catalog');
      setProviderId(target);
      seedFromProvider(target, 'auto', initialScope);
      loadEnvStatus(target);
      // 列表行点「编辑」进来：把「自定义设置」展开——模型目录长在里面，不展开等于点了没反应
      setShowAdvanced(Boolean(initialModelId));
      return;
    }
    setTab('catalog');
    setProviderId('');
    setBaseUrl('');
    setBaseUrlScope('');
    setBaseUrlTouched(false);
    setModelRows([]);
    setKeyRows([blankKeyRow()]);
    setShowAdvanced(false);
    setEnvStatus(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialProvider, initialBaseUrl, initialModelId, providers.length]);

  useEffect(() => {
    if (!open) return;
    loadEnvStatus(activeProvider);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, activeProvider]);

  /** 切换提供商：已填密钥属于上一个端点，不能带进新提供商；地址/目录由 seedFromProvider 重设 */
  const handlePickProvider = (pid: string) => {
    if (pid === providerId) return;
    setProviderId(pid);
    setEnvStatus(null);
    setBaseUrlScope('');
    seedFromProvider(pid, 'auto', '');
  };

  /**
   * 切 tab：内容分支由 tab 单一驱动，同时清掉"属于上一个 tab"的输入。
   * 清：密钥（共用字段，跟着 A 的地址填的，存到 B 就是脏数据）、折叠态、认证提示、自定义三件套。
   * 留：目录 tab 的提供商选择（用户的目录选择而非输入），地址/目录回到该提供商的默认值。
   */
  const handleTabChange = (next: TabKey) => {
    if (next === tab) return;
    setKeysTouched(false);
    setKeyRows([blankKeyRow()]);
    setCustomApiKey('');
    setShowAdvanced(false);
    setEnvStatus(null);
    if (next === 'custom') {
      setCustomName('');
      setCustomBaseUrl('');
      setCustomModelIds('');
    } else if (providerId) {
      seedFromProvider(providerId);
    } else {
      setBaseUrl('');
      setModelRows([]);
    }
    setTab(next);
  };

  const currentBaseUrl = tab === 'catalog' ? baseUrl : customBaseUrl;
  /** 自定义地址是目录外的服务：没有地址就无从拉取，按钮直接禁用（本体 fetchNeedsBaseUrl 同口径） */
  const customFetchBlocked = customBaseUrl.trim().length === 0;

  /**
   * 拉取远程模型列表 → 只打开「选择要添加的模型」，绝不直接写进模型目录。
   * 旧行为（拉回多少就全塞进目录）已撤掉：目录只接受用户勾选的项。
   */
  const handleFetchRemoteModels = async () => {
    const provider = activeProvider;
    const url = (currentBaseUrl || '').trim() || catalogDefaultUrl || '';
    if (!provider || !url) {
      message.warning(tab === 'custom' ? PROVIDER_NEED_ADDRESS : '请先选择提供商并填写 API 地址');
      return;
    }
    setFetching(true);
    try {
      const result: any = await client.post('/ai/models/fetch-remote', {
        provider,
        baseUrl: url,
        apiKey: tab === 'catalog' ? firstTypedKey() : customApiKey.trim(),
      });
      // 失败原因由后端归一成 reason（T-371）：密钥坏 / 服务商不支持 / 网络 / 空 / 其它。
      // 界面只认这五句中性文案，不回显上游原文、URL、状态码（细节只进控制台）。
      if (result?.code !== 0) {
        // eslint-disable-next-line no-console
        console.warn('[model-manager] 获取模型列表失败', provider, url, result?.data?.reason);
        message.error(modelFetchFailureCopy(result?.data?.reason));
        return;
      }
      const raw: any[] = Array.isArray(result?.data?.models) ? result.data.models : [];
      const remote: ModelPickerItem[] = raw
        .map(m => ({ id: String(m?.id || m?.name || ''), name: String(m?.name || m?.id || '') }))
        .filter(m => m.id.length > 0);
      if (remote.length === 0) {
        message.warning(modelFetchFailureCopy('empty'));
        return;
      }
      setRemoteModels(remote);
      setPickerOpen(true);
      message.success('这次取到 ' + String(remote.length) + ' 个模型');
    } catch (e: any) {
      // 细节只进控制台：界面上不回显端点名与内部错误码
      // eslint-disable-next-line no-console
      console.warn('[model-manager] 获取模型列表失败', provider, url, e?.message);
      message.error(modelFetchFailureCopy('other'));
    } finally {
      setFetching(false);
    }
  };

  /** 目录里已有的 model id：供选择框置灰标「已添加」 */
  const directoryIds = useMemo(
    () => modelRows.map(row => row.id.trim()).filter(id => id.length > 0),
    [modelRows],
  );
  /** 选择框的「已添加」集合：目录 tab 看模型行，自定义 tab 看模型 ID 输入框里已经有的那串 */
  const pickerExistingIds = tab === 'custom' ? splitIds(customModelIds) : directoryIds;

  /**
   * 自定义 tab 的落点：勾选结果追加进「模型 ID」输入框（逗号分隔、去重、保留原有输入）。
   * 自定义地址没有模型目录这一层，勾了什么就只有那一串 ID。
   */
  const appendCustomModelIds = (picked: ModelPickerItem[]): number => {
    const existing = splitIds(customModelIds);
    const seen = new Set(existing.map(id => id.toLowerCase()));
    const additions: string[] = [];
    for (const item of picked) {
      const id = String(item.id || '').trim();
      if (id.length === 0) continue;
      const folded = id.toLowerCase();
      if (seen.has(folded)) continue;
      seen.add(folded);
      additions.push(id);
    }
    if (additions.length > 0) setCustomModelIds([...existing, ...additions].join(', '));
    return additions.length;
  };

  /**
   * 选择框的确认（T-464）。
   * 第一个参数 = 要新增的，第二个参数 = 用户取消勾选的已添加项（待移除）。
   *
   * 口径：移除在这里只是**标记**（把行从目录里撤下），真正写配置仍走 handleSave 的
   * 既有链路（removedSaved → 整表 PUT），而且保存前还会再确认一次。
   * 自定义 tab 没有「已保存的模型目录」这一层，待移除 = 从模型 ID 串里去掉。
   */
  const handlePickerConfirm = (picked: ModelPickerItem[], removed: ModelPickerItem[] = []) => {
    setPickerOpen(false);
    const removedIds = new Set(removed.map(m => normId(String(m.id || ''))));
    if (removedIds.size > 0) {
      if (tab === 'custom') {
        setCustomModelIds(splitIds(customModelIds).filter(id => !removedIds.has(normId(id))).join(', '));
      } else {
        setModelRows(prev => prev.filter(row => !removedIds.has(normId(row.id))));
      }
    }
    if (picked.length === 0) {
      if (removedIds.size > 0) {
        message.info('已标记待移除 ' + String(removedIds.size) + ' 个模型，点保存后才会生效');
      }
      return;
    }
    if (tab === 'custom') {
      const added = appendCustomModelIds(picked);
      if (added > 0) message.success('已填入 ' + String(added) + ' 个模型 ID');
      return;
    }
    setModelRows(prev => {
      const have = new Set(prev.map(row => row.id.trim().toLowerCase()).filter(id => id.length > 0));
      const additions = picked
        .filter(p => !have.has(p.id.trim().toLowerCase()))
        .map(p => presetToRow({ id: p.id, name: p.name || p.id }));
      return [...prev, ...additions];
    });
    message.success('已添加 ' + String(picked.length) + ' 个模型');
  };

  /**
   * 保存前的移除确认（T-464）：把「从哪家移除几个」摊开讲，
   * 点确定才提交，点取消回到弹窗、一个请求都不发。
   */
  const confirmRemoveSaved = (providerName: string, count: number): Promise<boolean> => new Promise(resolve => {
    const props = {
      title: providerRemoveConfirmTitle(providerName, count),
      content: PROVIDER_REMOVE_CONFIRM_DETAIL,
      okText: PROVIDER_REMOVE_CONFIRM_OK,
      cancelText: PROVIDER_REMOVE_CONFIRM_CANCEL,
      onOk: () => resolve(true),
      onCancel: () => resolve(false),
    };
    if (appModal && typeof appModal.confirm === 'function') {
      appModal.confirm(props);
      return;
    }
    Modal.confirm(props);
  });

  const handleRestoreDefaultModels = () => {
    if (!providerId) return;
    setModelRows(seedModelRows(providerId).map(presetToRow));
  };

  const patchRow = (key: string, patch: Partial<ModelRow>) => {
    setModelRows(prev => prev.map(row => (row.key === key ? { ...row, ...patch } : row)));
  };

  const removeRow = (key: string) => {
    setModelRows(prev => prev.filter(row => row.key !== key));
  };


  /** 目录被用户改过（有已保存的模型，或出现预设之外的 ID）→ 列表上方标一句「已自定义模型目录」 */
  const modelsCustomized = useMemo(() => {
    if (savedModels.length > 0) return true;
    const presetIds = new Set((MODEL_PRESETS[providerId] || []).map(preset => preset.id));
    return modelRows.some(row => row.id.trim().length > 0 && !presetIds.has(row.id.trim()));
  }, [savedModels, providerId, modelRows]);

  const buildCatalogTargets = (): Array<{ id: string; name: string }> =>
    modelRows.filter(row => row.id.trim().length > 0).map(row => ({
      id: row.id.trim(),
      name: (row.name || row.id).trim(),
    }));

  const buildCustomTargets = (): Array<{ id: string; name: string }> =>
    splitIds(customModelIds).map(id => ({
      id,
      name: customName.trim() ? (customName.trim() + ' · ' + id) : id,
    }));

  /**
   * 密钥池请求体（只有用户动过才生成）：
   * 已存密钥只提交 keyId/label/enabled（明文不回传，后端按 keyId 沿用存量）；
   * 新密钥用 keyId='new' 带明文；被删掉的整条不出现 = 删除。
   */
  const buildApiKeysPayload = (): Array<Record<string, unknown>> => {
    const payload: Array<Record<string, unknown>> = [];
    for (const row of keyRows) {
      if (row.stored) {
        if (row.key && row.key.trim().length > 0) {
          payload.push({ keyId: row.keyId, replace: true, key: row.key.trim(), label: row.label, enabled: row.enabled });
        } else {
          payload.push({ keyId: row.keyId, label: row.label, enabled: row.enabled });
        }
        continue;
      }
      const key = row.key.trim();
      if (!key) continue;
      payload.push({ keyId: 'new', key, label: row.label, enabled: row.enabled });
    }
    return payload;
  };

  /** 已存密钥里还有几条可用（没有可用密钥时的校验口径） */
  const storedEnabledKeys = keyRows.filter(
    row => row.stored && row.enabled && (row.key.trim().length > 0 || Boolean(row.maskedKey)),
  ).length;

  /**
   * 这一行相对已保存的配置有没有改动。
   * T-386：模型行只编辑调用名与显示名——其余字段（contextWindow / maxTokens /
   * input / reasoningEfforts / enabled）界面不碰，所以不参与判脏、也不进请求体，
   * 由「别的行原样带上」保住（整表替换不抹字段）。
   */
  const rowIsDirty = (row: ModelRow): boolean => {
    if (!row.configId) return false;
    const saved = savedModels.find(m => m.id === row.configId);
    if (!saved) return false;
    const raw = saved as Record<string, any>;
    return String(raw.model || '') !== row.id.trim()
      || String(saved.name || '') !== row.name.trim();
  };

  /** 提供商级有没有改动：地址换了，或密钥池动过 */
  const providerLevelDirty = (finalBaseUrl: string): boolean => {
    if (keysTouched) return true;
    if (savedModels.length === 0) return false;
    if (!finalBaseUrl) return false;
    return savedModels.some(model => String(model.baseUrl || '') !== finalBaseUrl);
  };

  /**
   * 保存的唯一出口（T-457）。
   *
   * 口径：**要么存上、要么说清**。三条硬要求：
   *   1. 点下去立刻进「正在保存…」（按钮 loading + 字样），不许点了没反应；
   *   2. 成功 → 中性回执「已保存」+ 重新拉一次配置 + 关窗；
   *   3. 失败 / 被保存防线拦下 → **留在弹窗**，中性文案 + 一句下一步，
   *      不回显 URL、状态码、堆栈、上游原文。
   */
  const handleSave = async () => {
    if (saving) return;
    const provider = tab === 'catalog' ? providerId : 'custom';
    if (!provider) {
      message.warning(PROVIDER_NEED_PROVIDER);
      return;
    }
    const hasNewKey = tab === 'catalog'
      ? keyRows.some(row => !row.stored && row.key.trim().length > 0)
      : customApiKey.trim().length > 0;
    // 环境认证：用户留空但环境变量已设置时放行；库里已有可用密钥也放行；三样都没有才拦
    if (requiresKey && !hasNewKey && !envPresent && storedEnabledKeys === 0) {
      message.warning(envName
        ? ('请填写 API 密钥，或先设置环境变量 ' + envName)
        : PROVIDER_NEED_KEY);
      return;
    }

    // 用户手填的地址优先；没填才用目录里当前区域的地址
    const finalBaseUrl = (currentBaseUrl || '').trim() || catalogDefaultUrl || '';
    const targets = tab === 'catalog' ? buildCatalogTargets() : buildCustomTargets();
    if (tab === 'custom' && !finalBaseUrl) {
      message.warning(PROVIDER_NEED_ADDRESS);
      return;
    }
    if (targets.length === 0) {
      message.warning(PROVIDER_NEED_MODEL);
      return;
    }

    // 作用域：
    //  · catalog 的 custom 组（ly 等）→ 按组 baseUrl 圈定；
    //  · custom 标签页 → 按用户正在填的地址圈定，绝不能把新端点的密钥刷到旧端点模型上。
    const baseScope = tab === 'catalog'
      ? (provider === 'custom' ? baseUrlScope : '')
      : normalizeBaseUrl(finalBaseUrl);
    const inScope = (m: ModelConfig) => m.provider === provider
      && (!baseScope || normalizeBaseUrl((m as { baseUrl?: string }).baseUrl) === baseScope);
    const existing = provider === 'custom' ? models.filter(inScope) : savedModels;
    const apiKeysPayload = tab === 'catalog'
      ? (keysTouched ? buildApiKeysPayload() : undefined)
      : (keysTouched || customApiKey.trim().length > 0
        ? (customApiKey.trim().length > 0
          ? [{ keyId: 'new', key: customApiKey.trim(), label: '主密钥', enabled: true }]
          : [])
        : undefined);

    // 这个提供商下还没有的模型 → 走 store 的 addModel（既有能力不回归）
    const newTargets = targets.filter(target => !models.some(
      m => inScope(m) && (m.model === target.id || m.id === target.id),
    ));

    // 已有行里被用户删掉的那些：删掉也要真写进配置，不能只从界面上消失
    const removedSaved = tab === 'catalog'
      ? savedModels.filter(model => !modelRows.some(row => row.configId === model.id))
      : [];
    const rowPatches: ModelRowPatch[] = tab === 'catalog'
      ? modelRows
        .filter(row => row.configId && rowIsDirty(row))
        .map(row => ({
          configId: String(row.configId),
          modelId: row.id.trim(),
          name: row.name.trim(),
        }))
      : [];
    const providerDirty = providerLevelDirty(finalBaseUrl);
    const needWrite = existing.length > 0
      && (rowPatches.length > 0 || removedSaved.length > 0 || providerDirty || apiKeysPayload !== undefined);

    // 一次都没改：说实话，不假装「已保存」（旧实现会静默关窗）
    if (!needWrite && newTargets.length === 0) {
      message.info(PROVIDER_NOTHING_CHANGED);
      return;
    }

    /**
     * T-464：这次保存要真的移除已保存的模型 ⇒ 先问一次。
     * 点取消就留在弹窗、什么都不改、一个请求都不发（写操作不能靠一次误点的勾选决定）。
     */
    if (removedSaved.length > 0) {
      const providerLabel = tab === 'catalog'
        ? ((selectedProvider?.name || providerId) || '')
        : '';
      const ok = await confirmRemoveSaved(providerLabel, removedSaved.length);
      if (!ok) return;
    }

    setSaving(true);
    try {
      for (const target of newTargets) {
        const meta = MODEL_PRESETS[provider]?.find(m => m.id === target.id);
        const lower = target.id.toLowerCase();
        const inferredImage = /image|diffusion|flux|sdxl|dall|imagen|seedream|kolors/.test(lower);
        const next: ModelConfig = {
          id: provider + '-' + target.id + '-' + String(Date.now()) + '-' + Math.random().toString(36).slice(2, 6),
          name: target.name || meta?.name || target.id,
          provider: provider as ModelConfig['provider'],
          ...(tab === 'custom' && customName.trim() ? { providerName: customName.trim() } : {}),
          apiKeys: apiKeysPayload as ModelConfig['apiKeys'],
          baseUrl: finalBaseUrl,
          model: target.id,
          maxTokens: 8192,
          temperature: 0.7,
          isDefault: false,
          enabled: meta?.enabledByDefault !== false,
          capabilities: meta?.capabilities || (inferredImage ? ['image'] : ['chat']),
          contextWindow: meta?.contextWindow,
          reasoningEfforts: meta?.reasoningEfforts,
          defaultReasoningEffort: meta?.defaultReasoningEffort,
        };
        await addModel(next);
      }

      // 2. 已有行的字段 / 提供商级改动 / 被删掉的模型行 → 整表 PUT：别的行原样带上
      if (needWrite) {
        const storeNow = useSettingsStore.getState();
        let table = buildModelConfigTable({
          models: storeNow.models,
          rowPatches,
          provider: {
            provider,
            baseUrl: finalBaseUrl,
            apiKeys: apiKeysPayload,
            scopeBaseUrl: baseScope,
          },
        });
        if (removedSaved.length > 0) {
          const gone = new Set(removedSaved.map(model => model.id));
          table = table.filter(row => !gone.has(String(row.id)));
        }
        const body: Record<string, unknown> = {
          models: table,
          allowShrink: removedSaved.length > 0,
          allow_shrink: removedSaved.length > 0,
        };
        if (storeNow.currentModelId) body.defaultModelId = storeNow.currentModelId;
        const resp = await fetch('/api/ai/model-config', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        if (!resp.ok) {
          // 只有「被保存防线拦下」才有可读的原因（409 + 结构化 detail）；
          // 其余失败一律中性一句话。上游原文/状态码只进 console.warn。
          const payload: any = await resp.json().catch(() => null);
          const detail = payload?.detail;
          // eslint-disable-next-line no-console
          console.warn('[model-manager] 保存被拒绝', resp.status, detail);
          message.error(
            resp.status === 409 && detail?.code === 'config_shrink_refused'
              ? providerSaveBlockedCopy(detail)
              : PROVIDER_SAVE_FAILED_NEXT,
          );
          return;
        }
        // 成功回执要落在「数据已经刷新」之后：界面上的值 = 磁盘上的值
        await useSettingsStore.getState().fetchModels();
      }

      // 3. 只有新建连接才验一次连接：编辑已有提供商时按钮就叫「保存」，不该声称连接
      if (!isEditingProvider) {
        try {
          const probe: any = await client.post('/ai/model-config/test', {
            provider,
            baseUrl: finalBaseUrl,
            modelId: targets[0]?.id || '',
            ...(hasNewKey ? { apiKey: tab === 'catalog' ? firstTypedKey() : customApiKey.trim() } : {}),
          });
          const resData = probe?.data ?? probe;
          if (resData?.code === 0 || resData?.success) {
            message.success('已保存，连接成功');
          } else {
            const failMsg = resData?.msg || resData?.message || '连接测试未通过，请检查密钥或地址';
            message.warning(`已保存，但${failMsg}`);
          }
        } catch (e: any) {
          const errMsg = e?.response?.data?.msg || e?.response?.data?.detail || e?.response?.data?.message || '连接不可达，请检查网络或地址';
          message.warning(`已保存，但${errMsg}`);
        }
      } else {
        message.success(PROVIDER_SAVED);
      }
      onClose();
    } catch (e: any) {
      // 留在弹窗：中性文案 + 一句下一步，用户不必猜「到底存没存上」
      message.error(PROVIDER_SAVE_FAILED_NEXT);
      // eslint-disable-next-line no-console
      console.warn('[model-manager] 保存失败', e?.message);
    } finally {
      setSaving(false);
    }
  };

  const bg = 'var(--ds-surface-card)';
  const borderCol = 'var(--ds-border-subtle)';
  const subTextCol = 'var(--ds-text-secondary)';
  const titleCol = 'var(--ds-text-primary)';
  const panelBg = 'var(--ds-surface-secondary)';

  const labelStyle: React.CSSProperties = {
    fontSize: 12, color: subTextCol, display: 'block', marginBottom: 4,
  };

  /* 弹窗骨架：尺寸/内部滚动来自 panelBounds，footer 作为 Modal 的固定底栏（不随内容滚动） */
  const shell = panelModalProps(560);
  const modalFooter = (
    <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, flexWrap: 'wrap' }}>
      <Button onClick={onClose} style={{ borderRadius: 8 }}>{PROVIDER_CANCEL}</Button>
      <Button
        type="primary"
        loading={saving}
        onClick={handleSave}
        data-testid="mm-save"
        style={{ borderRadius: 8 }}
      >
        {saving ? PROVIDER_SAVING : (isEditingProvider ? PROVIDER_SAVE : PROVIDER_SAVE_CONNECT)}
      </Button>
    </div>
  );

  const keyPlaceholder = providerKeyPlaceholderWithEnv(envName);
  const envHint = envName
    ? (envPresent ? providerEnvPresentHint(envName) : providerEnvMissingHint(envName))
    : '';

  const mutateKeys = (mutator: (rows: KeyRow[]) => KeyRow[]) => {
    setKeysTouched(true);
    setKeyRows(prev => mutator(prev));
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={isEditingProvider ? PROVIDER_MODAL_TITLE_EDIT : PROVIDER_MODAL_TITLE_NEW}
      destroyOnClose={false}
      /* 尺寸与滚动一律走共享约束件（T-388/T-419）：宽度 min(560, 100vw-32px)、
         高度 = min(视口高 − 顶部偏移 − 留白) 且内容区内部滚动，标题/底部按钮固定不动。
         不要再在这里写 style={{ top }} —— 顶部偏移已被算进高度预算，另写会让底部被截断。 */
      width={shell.width}
      style={shell.style}
      styles={{
        container: shell.styles.container,
        body: { ...shell.styles.body, backgroundColor: bg, borderRadius: 14, padding: '20px 24px' },
      }}
      footer={modalFooter}
    >
      <div data-testid="mm-root" data-editing={isEditingProvider ? 'true' : 'false'} data-model={initialModelId || ''}>
        <div data-testid="mm-tabs" style={{ marginBottom: 12 }}>
          <Segmented
            block
            value={tab}
            onChange={value => handleTabChange(value as TabKey)}
            options={TAB_OPTIONS}
          />
        </div>

        <Text style={{ fontSize: 13, color: subTextCol, display: 'block', marginBottom: 10 }}>
          {tab === 'catalog' ? PROVIDER_INTRO_CATALOG : PROVIDER_INTRO_CUSTOM}
        </Text>
        <Text data-testid="mm-scope-hint" style={{ fontSize: 11, color: subTextCol, display: 'block', marginBottom: 14 }}>
          {PROVIDER_SCOPE_HINT}
        </Text>

        {tab === 'catalog' ? (
          <>
            <div style={{ marginBottom: 14 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 4 }}>
                <span style={{ ...labelStyle, marginBottom: 0 }}>{PROVIDER_FIELD_PROVIDER}</span>
                {!catalogLoading && !catalogError && providerOptions.length > 0 ? (
                  <span
                    data-testid="mm-provider-total"
                    style={{
                      fontSize: 11,
                      color: 'var(--ds-accent)',
                      background: 'var(--ds-surface-selected)',
                      padding: '1px 8px',
                      borderRadius: 999,
                      fontWeight: 500,
                    }}
                  >
                    {providerAlphaFilter
                      ? `${providerAlphaFilter} 组 ${displayedProviderOptions.length} / 共 ${providerOptions.length} 家供应商`
                      : `共 ${providerOptions.length} 家供应商`}
                  </span>
                ) : null}
              </div>
              <Select
                data-testid="mm-provider"
                style={{ width: '100%' }}
                placeholder={PROVIDER_PROVIDER_PLACEHOLDER}
                value={providerId || undefined}
                onOpenChange={(nextOpen) => {
                  if (!nextOpen) setProviderAlphaFilter(null);
                }}
                onChange={(val) => {
                  setProviderAlphaFilter(null);
                  handlePickProvider(val);
                }}
                getPopupContainer={(trigger) => trigger.closest('.ant-modal-content, .ant-modal-container') || document.body}
                styles={{ popup: { root: { zIndex: DS_Z.topmost } } }}
                options={displayedProviderOptions}
                loading={catalogLoading}
                disabled={catalogLoading || Boolean(catalogError)}
                showSearch
                optionFilterProp="label"
                popupRender={(menu) => (
                  <div style={{ display: 'flex', alignItems: 'stretch' }}>
                    <div style={{ flex: 1, minWidth: 0 }}>{menu}</div>
                    {providerLetters.length > 1 && (
                      <div
                        data-testid="mm-provider-alpha-bar"
                        onMouseDown={(e) => e.preventDefault()}
                        style={{
                          width: 24,
                          flexShrink: 0,
                          maxHeight: 256,
                          overflowY: 'auto',
                          display: 'flex',
                          flexDirection: 'column',
                          alignItems: 'center',
                          gap: 1,
                          padding: '4px 0',
                          borderLeft: '1px solid var(--ds-border)',
                          background: 'var(--ds-surface)',
                        }}
                      >
                        <button
                          type="button"
                          data-testid="mm-provider-alpha-all"
                          onClick={() => setProviderAlphaFilter(null)}
                          title="显示全部供应商"
                          style={{
                            width: 18,
                            height: 18,
                            padding: 0,
                            borderRadius: '50%',
                            border: 'none',
                            background: !providerAlphaFilter ? 'var(--ds-accent)' : 'transparent',
                            color: !providerAlphaFilter ? 'var(--ds-text-inverse)' : 'var(--ds-text-tertiary)',
                            fontSize: 9,
                            fontWeight: 700,
                            lineHeight: '18px',
                            cursor: 'pointer',
                          }}
                        >
                          全
                        </button>
                        {providerLetters.map((letter) => {
                          const isActive = providerAlphaFilter === letter;
                          return (
                            <button
                              key={letter}
                              type="button"
                              data-testid={`mm-provider-alpha-${letter}`}
                              onClick={() => setProviderAlphaFilter((prev) => (prev === letter ? null : letter))}
                              title={`快速定位 ${letter} 开头的供应商`}
                              style={{
                                width: 18,
                                height: 18,
                                padding: 0,
                                borderRadius: '50%',
                                border: 'none',
                                background: isActive ? 'var(--ds-accent)' : 'transparent',
                                color: isActive ? 'var(--ds-text-inverse)' : 'var(--ds-text-tertiary)',
                                fontSize: 10,
                                fontWeight: 700,
                                lineHeight: '18px',
                                cursor: 'pointer',
                              }}
                            >
                              {letter}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                )}
              />
              {catalogError ? (
                <div data-testid="mm-provider-error" style={{ marginTop: 6 }}>
                  <Text style={{ fontSize: 12, color: subTextCol }}>{PROVIDER_LOAD_ERROR}</Text>
                  <Button size="small" type="link" onClick={reloadCatalog} style={{ padding: '0 6px' }}>
                    {PROVIDER_RELOAD}
                  </Button>
                </div>
              ) : null}
              {!catalogError && !catalogLoading && providerOptions.length === 0 ? (
                <Text
                  data-testid="mm-provider-empty"
                  style={{ fontSize: 12, color: subTextCol, display: 'block', marginTop: 6 }}
                >
                  {PROVIDER_EMPTY_HINT}
                </Text>
              ) : null}
            </div>

            <div style={{ marginBottom: 8 }}>
              <span style={labelStyle}>{PROVIDER_FIELD_API_KEY}</span>
              <div data-testid="mm-key-list" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {keyRows.map((row, index) => (
                  <div
                    key={row.stored ? row.keyId : 'new-' + String(index)}
                    data-testid="mm-key-row"
                    data-key-id={row.keyId}
                    data-stored={row.stored ? 'true' : 'false'}
                    style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}
                  >
                    <Input
                      size="small"
                      data-testid={index === 0 ? 'mm-apikey' : undefined}
                      type={row.revealed ? 'text' : 'password'}
                      placeholder={row.stored ? (row.maskedKey || keyPlaceholder) : keyPlaceholder}
                      value={row.stored && !row.revealed ? (row.maskedKey || maskKey(row.key)) : row.key}
                      disabled={row.stored && row.key.length === 0}
                      onChange={e => {
                        const value = e.target.value;
                        mutateKeys(rows => rows.map(r => (r === row ? { ...r, key: value } : r)));
                      }}
                      style={{ flex: '1 1 160px', minWidth: 0 }}
                    />
                    {row.stored && row.key.length === 0 ? null : (
                      <Tooltip title={row.revealed ? PROVIDER_KEY_HIDE : PROVIDER_KEY_SHOW}>
                        <Button
                          size="small"
                          type="text"
                          data-testid="mm-key-eye"
                          aria-label={row.revealed ? PROVIDER_KEY_HIDE : PROVIDER_KEY_SHOW}
                          icon={row.revealed ? <EyeInvisibleOutlined /> : <EyeOutlined />}
                          onClick={() => setKeyRows(rows => rows.map(r => (r === row ? { ...r, revealed: !r.revealed } : r)))}
                        />
                      </Tooltip>
                    )}
                    <Input
                      size="small"
                      data-testid="mm-key-label"
                      placeholder={PROVIDER_KEY_LABEL_PLACEHOLDER}
                      value={row.label}
                      onChange={e => {
                        const value = e.target.value;
                        mutateKeys(rows => rows.map(r => (r === row ? { ...r, label: value } : r)));
                      }}
                      style={{ flex: '1 1 120px', minWidth: 0 }}
                    />
                    <Switch
                      size="small"
                      aria-label="启用这个密钥"
                      checked={row.enabled}
                      onChange={checked => mutateKeys(rows => rows.map(r => (r === row ? { ...r, enabled: checked } : r)))}
                    />
                    <Button
                      size="small"
                      type="text"
                      data-testid="mm-key-remove"
                      aria-label={PROVIDER_KEY_REMOVE}
                      title={PROVIDER_KEY_REMOVE}
                      icon={<DeleteOutlined />}
                      disabled={keyRows.length === 1 && !row.stored && row.key.trim().length === 0}
                      onClick={() => {
                        mutateKeys(rows => (rows.length === 1
                          ? [blankKeyRow()]
                          : rows.filter(r => r !== row)));
                      }}
                    />
                  </div>
                ))}
              </div>
              <Button
                size="small"
                type="dashed"
                icon={<PlusOutlined />}
                data-testid="mm-key-add"
                onClick={() => setKeyRows(prev => [...prev, blankKeyRow()])}
                style={{ marginTop: 6, fontSize: 11 }}
              >
                {PROVIDER_KEY_ADD}
              </Button>
              {keyRows.every(row => !row.stored && row.key.trim().length === 0) ? (
                <Text data-testid="mm-key-empty" style={{ fontSize: 11, color: subTextCol, display: 'block', marginTop: 6 }}>
                  {PROVIDER_KEY_EMPTY}
                </Text>
              ) : null}
              <Text data-testid="mm-key-rotation" style={{ fontSize: 11, color: subTextCol, display: 'block', marginTop: 4 }}>
                {PROVIDER_KEY_ROTATION_HINT}
              </Text>
              {envHint ? (
                <Text
                  data-testid="mm-env-hint"
                  data-env-present={envPresent ? 'true' : 'false'}
                  style={{ fontSize: 11, color: subTextCol, display: 'block', marginTop: 6 }}
                >
                  {envHint}
                </Text>
              ) : null}
            </div>

            <button
              type="button"
              data-testid="mm-advanced-toggle"
              onClick={() => setShowAdvanced(v => !v)}
              style={{
                border: 'none', background: 'transparent', padding: 0,
                cursor: 'pointer', fontSize: 12, color: titleCol, marginBottom: 10,
              }}
            >
              {showAdvanced ? PROVIDER_ADVANCED_CLOSE : PROVIDER_ADVANCED_OPEN}
            </button>

            {showAdvanced ? (
              <div
                data-testid="mm-advanced"
                style={{ border: '1px solid ' + borderCol, borderRadius: 10, padding: 12, background: panelBg, marginBottom: 16 }}
              >
                {hasAddressRegions(selectedProvider) ? (
                  <div style={{ marginBottom: 12 }} data-testid="mm-region-block">
                    <span style={labelStyle}>{PROVIDER_FIELD_REGION}</span>
                    <Segmented
                      data-testid="mm-region"
                      size="small"
                      block
                      value={region}
                      onChange={value => handleRegionChange(value as AddressRegion)}
                      options={addressRegionOptions(selectedProvider)}
                    />
                    <Text style={{ fontSize: 11, color: subTextCol, display: 'block', marginTop: 4 }}>
                      {PROVIDER_REGION_HINT}
                    </Text>
                  </div>
                ) : null}
                <span style={labelStyle}>{PROVIDER_FIELD_ADDRESS}</span>
                <Input
                  data-testid="mm-baseurl"
                  placeholder={catalogDefaultUrl || PROVIDER_ADDRESS_PLACEHOLDER}
                  value={baseUrl}
                  onChange={e => {
                    setBaseUrl(e.target.value);
                    setBaseUrlTouched(true);
                  }}
                  style={{ marginBottom: 12 }}
                />

                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
                  <Text style={{ fontSize: 12, color: subTextCol }}>
                    {providerModelDirTitle(modelRows.length)}
                  </Text>
                  <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                    <Button
                      size="small" type="text" icon={<ReloadOutlined />}
                      onClick={handleRestoreDefaultModels}
                      data-testid="mm-restore"
                    >
                      {PROVIDER_MODEL_RESTORE}
                    </Button>
                    <Button
                      size="small" type="text" icon={<CloudDownloadOutlined />}
                      loading={fetching}
                      onClick={handleFetchRemoteModels}
                      data-testid="mm-fetch"
                    >
                      {PROVIDER_MODEL_FETCH}
                    </Button>
                  </div>
                </div>

                {modelsCustomized ? (
                  <Text
                    data-testid="mm-model-customized"
                    style={{ fontSize: 11, color: subTextCol, display: 'block', marginBottom: 4 }}
                  >
                    {PROVIDER_MODELS_CUSTOMIZED}
                  </Text>
                ) : null}
                <div data-testid="mm-model-dir" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {modelRows.map(row => (
                    <div
                      key={row.key}
                      data-testid="mm-model-row"
                      data-row-key={row.key}
                      data-row-config={row.configId || ''}
                      style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}
                    >
                      <Input
                        size="small"
                        data-testid="mm-row-id"
                        value={row.id}
                        placeholder={PROVIDER_MODEL_ID_PLACEHOLDER}
                        onChange={e => patchRow(row.key, { id: e.target.value })}
                        style={{ flex: '1 1 130px', minWidth: 0, fontSize: 11 }}
                      />
                      <Input
                        size="small"
                        data-testid="mm-row-name"
                        value={row.name}
                        placeholder={PROVIDER_MODEL_NAME_PLACEHOLDER}
                        onChange={e => patchRow(row.key, { name: e.target.value })}
                        style={{ flex: '1 1 130px', minWidth: 0, fontSize: 11 }}
                      />
                      <Button
                        size="small"
                        type="text"
                        data-testid="mm-row-remove"
                        aria-label={PROVIDER_MODEL_REMOVE}
                        title={PROVIDER_MODEL_REMOVE}
                        icon={<DeleteOutlined />}
                        onClick={() => removeRow(row.key)}
                      />
                    </div>
                  ))}
                </div>

                <Button
                  size="small" type="dashed" block icon={<PlusOutlined />}
                  onClick={() => setModelRows(prev => [...prev, presetToRow({ id: '', name: '' })])}
                  style={{ marginTop: 8, fontSize: 11 }}
                  data-testid="mm-add-model"
                >
                  {PROVIDER_MODEL_ADD}
                </Button>
              </div>
            ) : null}
          </>
        ) : (
          <>
            <div style={{ marginBottom: 14 }}>
              <span style={labelStyle}>{PROVIDER_CUSTOM_NAME}</span>
              <Input
                data-testid="mm-custom-name"
                placeholder={PROVIDER_CUSTOM_NAME_PLACEHOLDER}
                value={customName}
                onChange={e => setCustomName(e.target.value)}
              />
            </div>
            <div style={{ marginBottom: 14 }}>
              <span style={labelStyle}>{PROVIDER_FIELD_ADDRESS}</span>
              <Input
                data-testid="mm-custom-baseurl"
                placeholder={PROVIDER_ADDRESS_PLACEHOLDER}
                value={customBaseUrl}
                onChange={e => setCustomBaseUrl(e.target.value)}
              />
            </div>
            <div style={{ marginBottom: 14 }}>
              <span style={labelStyle}>{PROVIDER_CUSTOM_MODELS}</span>
              {/* 与 DSH 本体一致：地址没填就没得拉，按钮禁用并说明原因（悬停说明） */}
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <Input
                  data-testid="mm-custom-models"
                  placeholder={PROVIDER_CUSTOM_MODELS_PLACEHOLDER}
                  value={customModelIds}
                  onChange={e => setCustomModelIds(e.target.value)}
                  style={{ flex: '1 1 200px', minWidth: 0 }}
                />
                <Tooltip title={customFetchBlocked ? PROVIDER_MODEL_FETCH_NEED_ADDRESS : ''}>
                  <span data-testid="mm-custom-fetch-wrap" style={{ display: 'inline-flex' }}>
                    <Button
                      data-testid="mm-custom-fetch"
                      icon={<CloudDownloadOutlined />}
                      loading={fetching}
                      disabled={customFetchBlocked}
                      onClick={handleFetchRemoteModels}
                    >
                      {PROVIDER_MODEL_FETCH}
                    </Button>
                  </span>
                </Tooltip>
              </div>
            </div>
            <div style={{ marginBottom: 14 }}>
              <span style={labelStyle}>{PROVIDER_FIELD_API_KEY}</span>
              <Input
                data-testid="mm-custom-apikey"
                type="password"
                placeholder={keyPlaceholder}
                value={customApiKey}
                onChange={e => {
                  setCustomApiKey(e.target.value);
                  setKeysTouched(true);
                }}
              />
              {envHint ? (
                <Text
                  data-testid="mm-env-hint"
                  data-env-present={envPresent ? 'true' : 'false'}
                  style={{ fontSize: 11, color: subTextCol, display: 'block', marginTop: 6 }}
                >
                  {envHint}
                </Text>
              ) : null}
            </div>
          </>
        )}

        <ModelPickerModal
          open={pickerOpen}
          models={remoteModels}
          existingIds={pickerExistingIds}
          onCancel={() => setPickerOpen(false)}
          onConfirm={handlePickerConfirm}
        />

      </div>
    </Modal>
  );
};
