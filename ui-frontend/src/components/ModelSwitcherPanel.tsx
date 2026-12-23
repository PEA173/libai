/**
 * ModelSwitcherPanel.tsx
 * 状态栏「当前模型」选择弹层 — OpenCode 风格面板（单色扁平 + 等宽技术值 + 细边框）
 *
 * 2026-10-22 用户反馈重构（修复两个旧缺陷）：
 * 1. 【一键测试不再关闭面板】旧实现把「一键测试全部模型」做成 Menu item，rc-menu 点击
 *    即关闭 Dropdown；新实现用 Dropdown.popupRender 挂自定义面板，点击面板内部不关闭，
 *    只有切换模型时才收起。
 * 2. 【测试结果逐个实时点亮】旧菜单行内状态写成 `testingAll ? undefined : status`——
 *    批量测试期间全部遮蔽为「未检测」，必须等所有模型测完才一次性显示。新面板行内状态
 *    始终直读 useSettingsStore（setModelConnectionStatus 逐个写入，zustand 订阅即时刷新），
 *    正在测的行显示转圈，测完一行亮一行；底部进度条 + 实时在线/失效计数同步推进。
 *
 * OpenCode 面板风格要点：顶部搜索过滤、紧凑双行行（状态点 + 名称/提供商 + 右侧延迟或
 * 错误分类）、悬停浮现单模型快测按钮、底部批量测试与上次结果摘要。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import React, { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Dropdown, Input, Spin, Tooltip, message } from 'antd';
import type { InputRef } from 'antd';
import {
  SearchOutlined,
  ThunderboltOutlined,
  CheckOutlined,
  SettingOutlined,
  SlidersOutlined,
} from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { useSettingsStore, type ModelConfig } from '@/stores/useSettingsStore';
import { MODEL_CONFIG_CENTER } from '@/design-system/copy/plainCopy';
import {
  isLocalEndpoint,
  localEngineHint,
  localEngineShortHint,
  localEngineStateLabel,
  localNoKeyText,
  localProviderDisplayName,
} from '@/views/ai-tools/localEndpoint';
import { useLocalEngineState } from '@/views/ai-tools/useLocalEngineState';
import { ManageModelsVisibilityModal } from '@/components/ai/ManageModelsVisibilityModal';
import { DS_Z } from '@/design-system/tokens/layers';
import { diagnoseError } from './ModelStatusIndicator';

interface ModelSwitcherPanelProps {
  isDark?: boolean;
  children: ReactNode;
}

const formatLatency = (ms?: number): string => {
  if (!ms) return '在线';
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${ms}ms`;
};

const CAP_LABELS: Record<string, string> = {
  chat: '对话', image: '生图', video: '生视频', embedding: '嵌入',
};

/**
 * T-426：本地端点（本地家族 provider / 回环 / 私网）——永远不需要密钥，
 * 状态只看「引擎是否在跑」，不做云端那套鉴权探测。判据只此一份。
 */
const isLocalModel = (m: ModelConfig): boolean => isLocalEndpoint(m.baseUrl, m.provider);

const hasOwnKey = (m: ModelConfig): boolean =>
  Boolean(m.apiKey || (m.apiKeys || []).some((k) => (k.key || k.maskedKey) && k.enabled !== false));

const normBaseUrl = (u?: string): string => String(u || '').trim().replace(/\/+$/, '').toLowerCase();

/** 查找同提供商（相同 provider + 同 baseUrl）共享的可用密钥条目 */
const findSharedProviderKey = (m: ModelConfig, allModels: ModelConfig[]) => {
  const ownFirst = (m.apiKeys || []).find((k) => (k.key || k.maskedKey) && k.enabled !== false);
  if (m.apiKey || ownFirst) {
    return { apiKey: m.apiKey || '', keyId: ownFirst?.keyId || '' };
  }
  const p = String(m.provider || '').trim().toLowerCase();
  const b = normBaseUrl(m.baseUrl);
  if (!p) return null;
  for (const peer of allModels) {
    if (peer.id === m.id) continue;
    if (String(peer.provider || '').trim().toLowerCase() !== p) continue;
    if (b && normBaseUrl(peer.baseUrl) && normBaseUrl(peer.baseUrl) !== b) continue;
    if (peer.apiKey) return { apiKey: peer.apiKey, keyId: '' };
    const peerKey = (peer.apiKeys || []).find((k) => (k.key || k.maskedKey) && k.enabled !== false);
    if (peerKey) return { apiKey: '', keyId: peerKey.keyId || '' };
  }
  return null;
};

const hasKeyConfigured = (m: ModelConfig, allModels: ModelConfig[] = []): boolean =>
  hasOwnKey(m) || Boolean(findSharedProviderKey(m, allModels));

/** 与 ModelStatusIndicator / ModelConfig 页面同源的测试请求体（云端模型支持复用同提供商共享密钥，本地模型免） */
const buildTestPayload = (m: ModelConfig, allModels: ModelConfig[] = []): Record<string, unknown> => {
  const payload: Record<string, unknown> = {
    baseUrl: m.baseUrl || '',
    modelId: m.model || m.name || m.id,
    provider: m.provider || 'deepseek',
  };
  if (!isLocalModel(m)) {
    const resolved = findSharedProviderKey(m, allModels);
    if (resolved?.apiKey) payload.apiKey = resolved.apiKey;
    else if (resolved?.keyId) payload.keyId = resolved.keyId;
  }
  return payload;
};

const ModelSwitcherPanel: React.FC<ModelSwitcherPanelProps> = ({ isDark: _isDark = false, children }) => {
  const navigate = useNavigate();

  const [open, setOpen] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [testingId, setTestingId] = useState<string | null>(null);
  const [testingAll, setTestingAll] = useState(false);
  const [runStats, setRunStats] = useState({ online: 0, fail: 0 });
  const [lastRun, setLastRun] = useState<{ online: number; fail: number; total: number } | null>(null);
  const searchRef = useRef<InputRef>(null);

  const models = useSettingsStore((s) => s.models);
  // 仅展示与测速「已启用」的模型（设置中单条关闭或「整家开启」关闭后立即隐藏）
  const enabledModels = useMemo(() => models.filter((m) => m.enabled !== false), [models]);
  const hasLocalModel = useMemo(() => enabledModels.some((m) => isLocalModel(m)), [enabledModels]);
  const currentModelId = useSettingsStore((s) => s.currentModelId);
  const setCurrentModel = useSettingsStore((s) => s.setCurrentModel);
  const modelConnectionStatus = useSettingsStore((s) => s.modelConnectionStatus);
  const modelConnectionErrors = useSettingsStore((s) => s.modelConnectionErrors);
  const modelLatency = useSettingsStore((s) => s.modelLatency);
  const setModelConnectionStatus = useSettingsStore((s) => s.setModelConnectionStatus);
  // 本地引擎实况（T-426）：面板打开时才查，只回答「引擎在不在跑」
  const [engineRefresh, setEngineRefresh] = useState(0);
  const localEngines = useLocalEngineState(open && hasLocalModel, engineRefresh);

  // 弹层打开时聚焦搜索框（OpenCode 面板习惯：弹出即可输入过滤）
  useEffect(() => {
    if (open) {
      const t = setTimeout(() => searchRef.current?.focus(), 60);
      return () => clearTimeout(t);
    }
    return undefined;
  }, [open]);

  const displayProviderName = (m: ModelConfig): string => {
    const explicit = (m.providerName || '').trim();
    if (explicit) return explicit;
    return localProviderDisplayName(m.provider);
  };

  const filteredModels = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return enabledModels;
    return enabledModels.filter((m) =>
      searchMatch([m.name, m.model, m.provider, m.providerName, m.id], q),
    );
  }, [enabledModels, query]);

  /** 单模型连通性测试：结果立即写入 store（行内状态随 zustand 订阅实时点亮） */
  const testOne = async (m: ModelConfig): Promise<boolean> => {
    setTestingId(m.id);
    try {
      const resp = await fetch('/api/ai/model-config/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildTestPayload(m, models)),
      });
      if (resp.status === 400) {
        const errData = await resp.json().catch(() => ({}));
        setModelConnectionStatus(m.id, 'error', errData.detail || errData.message || '配置错误（baseUrl/modelId 缺失）');
        return false;
      }
      const data = await resp.json();
      // 本地模型：测完顺手把「引擎在不在跑」重新读一遍（行上显示的是它）
      if (isLocalModel(m)) setEngineRefresh((n) => n + 1);
      if (data.status === 'connected') {
        setModelConnectionStatus(m.id, 'connected', '', data.latency_ms || 0);
        return true;
      }
      setModelConnectionStatus(m.id, 'error', data.message || data.error_msg || '连接失败');
      return false;
    } catch (e: any) {
      setModelConnectionStatus(m.id, 'error', e?.message || '测试请求失败');
      return false;
    } finally {
      setTestingId(null);
    }
  };

  /** 一键测试全部：顺序执行（避免并发打爆服务商限流），每测完一个立即更新计数与行内状态 */
  const testAll = async () => {
    if (testingAll || enabledModels.length === 0) return;
    setTestingAll(true);
    setRunStats({ online: 0, fail: 0 });
    let online = 0;
    let fail = 0;
    for (const m of enabledModels) {
      const ok = await testOne(m);
      if (ok) online += 1;
      else fail += 1;
      setRunStats({ online, fail });
    }
    setTestingAll(false);
    setLastRun({ online, fail, total: enabledModels.length });
    message.success(`测试完成：${online} 个在线 / ${fail} 个失效`);
  };

  const selectModel = (m: ModelConfig) => {
    if (m.id !== currentModelId) {
      setCurrentModel(m.id);
      message.success(`已切换模型：${m.name || m.model}`);
    }
    setOpen(false);
  };

  // OpenCode 风格调色板（设计系统语义变量）
  const C = {
    bg: 'var(--ds-bg-container)',
    border: 'var(--ds-border-soft)',
    text: 'var(--ds-text-primary)',
    sub: 'var(--ds-text-secondary)',
    hover: 'var(--ds-bg-hover)',
    selected: 'var(--ds-accent-soft)',
    headerBg: 'var(--ds-bg-elevated, var(--ds-bg-container))',
    divider: 'var(--ds-border-soft)',
    chipBg: 'var(--ds-bg-spotlight, var(--ds-bg-hover))',
    inputBg: 'var(--ds-bg-base)',
    online: 'var(--ds-success)',
    error: 'var(--ds-error)',
    idle: 'var(--ds-text-muted)',
    accent: 'var(--ds-accent)',
    shadow: '0 10px 28px var(--ds-shadow-lg)',
  };

  const testingModel = enabledModels.find((m) => m.id === testingId);
  const doneCount = runStats.online + runStats.fail;
  const progressPct = enabledModels.length > 0 ? Math.round((doneCount / enabledModels.length) * 100) : 0;

  const statusView = (m: ModelConfig) => {
    const isTestingRow = testingId === m.id;
    if (isTestingRow) {
      return { key: 'testing', node: <span style={{ fontSize: 10.5, color: C.accent, display: 'inline-flex', alignItems: 'center', gap: 4 }}><Spin size="small" style={{ transform: 'scale(0.7)' }} />测速中</span> };
    }
    // T-426：本地端点不做「连接/鉴权」判定，只回答引擎在不在跑
    if (isLocalModel(m)) {
      const state = m.provider === 'ollama' || m.provider === 'local'
        ? localEngines.ollama
        : localEngines.vision;
      const label = localEngineStateLabel(state);
      if (!label) {
        return { key: 'idle', node: <span data-testid="msp-engine-state" style={{ fontSize: 10.5, color: C.idle }}>未检测</span> };
      }
      if (state === 'ready') {
        return { key: 'connected', node: <span data-testid="msp-engine-state" style={{ fontSize: 10.5, fontWeight: 600, color: C.online }}>{label}</span> };
      }
      return {
        key: state === 'warming' ? 'testing' : 'idle',
        node: (
          <span
            data-testid="msp-engine-state"
            data-engine-state={state}
            title={localEngineHint(state) || undefined}
            style={{ fontSize: 10.5, color: state === 'warming' ? C.accent : C.idle }}
          >
            {label}
          </span>
        ),
      };
    }
    const st = modelConnectionStatus[m.id];
    if (st === 'connected') {
      return { key: 'connected', node: <span style={{ fontSize: 10.5, fontWeight: 600, color: C.online, fontFamily: 'var(--ds-font-mono, monospace)' }}>{formatLatency(modelLatency[m.id])}</span> };
    }
    if (st === 'error') {
      const errMsg = modelConnectionErrors[m.id] || '';
      const diag = diagnoseError(errMsg);
      const fixTip = `${diag.category}${diag.suggestion ? `：${diag.suggestion}` : ''}（点击前往模型配置修复）`;
      return {
        key: 'error',
        node: (
          <Tooltip title={fixTip} placement="topRight">
            <span
              role="button"
              tabIndex={0}
              onClick={(e) => {
                e.stopPropagation();
                setOpen(false);
                navigate('/ai/models');
              }}
              style={{ fontSize: 10.5, color: C.error, cursor: 'pointer', textDecoration: 'underline dotted' }}
            >
              🔴 {diag.category}
            </span>
          </Tooltip>
        ),
      };
    }
    return { key: 'idle', node: <span style={{ fontSize: 10.5, color: C.idle }}>未检测</span> };
  };

  const panel = (
    <div
      style={{
        width: 392,
        maxHeight: '72vh',
        display: 'flex',
        flexDirection: 'column',
        background: C.bg,
        border: `1px solid ${C.border}`,
        borderRadius: 10,
        boxShadow: C.shadow,
        overflow: 'hidden',
      }}
      onClick={(e) => e.stopPropagation()}
    >
      {/* 悬停行才浮现「快测」按钮（与章节树删除按钮同一手法） */}
      <style>{`.msp-row .msp-quick-test { display: none; } .msp-row:hover .msp-quick-test { display: inline-flex; }`}</style>

      {/* 顶部：搜索过滤 + 数量 + 模型配置入口 */}
      <div
        style={{
          display: 'flex', alignItems: 'center', gap: 8,
          padding: '8px 10px',
          borderBottom: `1px solid ${C.divider}`,
          background: C.headerBg,
        }}
      >
        <Input
          ref={searchRef}
          size="small"
          variant="filled"
          prefix={<SearchOutlined style={{ fontSize: 12, color: C.sub }} />}
          placeholder="搜索模型 / 提供商…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          allowClear
          style={{ flex: 1, background: C.inputBg, fontSize: 12 }}
        />
        <span style={{ fontSize: 11, color: C.sub, fontFamily: 'var(--ds-font-mono, monospace)', whiteSpace: 'nowrap' }}>
          {filteredModels.length}/{enabledModels.length}
        </span>
        {/* 名字与本地模型气泡共用一份常量（T-224）：同一目标 /ai/models 不许两个叫法 */}
        <Tooltip title={MODEL_CONFIG_CENTER}>
          <span
            onClick={() => { setOpen(false); navigate('/ai/models'); }}
            style={{ fontSize: 13, color: C.sub, cursor: 'pointer', lineHeight: 1, padding: 2 }}
          >
            <SettingOutlined />
          </span>
        </Tooltip>
      </div>

      {/* 模型列表：状态点 + 名称/提供商 + 右侧延迟 / 错误分类 */}
      <div style={{ flex: 1, overflowY: 'auto', padding: '5px 6px', minHeight: 60 }}>
        {filteredModels.length === 0 ? (
          <div style={{ padding: '18px 0', textAlign: 'center', fontSize: 12, color: C.sub }}>
            {enabledModels.length === 0 ? '尚无已启用模型，请先在模型配置中心开启或添加' : `无匹配「${query.trim()}」的模型`}
          </div>
        ) : (
          filteredModels.map((m) => {
            const isCurrent = m.id === currentModelId;
            const isLocal = isLocalModel(m);
            const sv = statusView(m);
            const noKey = !isLocal && sv.key !== 'connected' && !hasKeyConfigured(m, models);
            const engineState = m.provider === 'ollama' || m.provider === 'local'
              ? localEngines.ollama
              : localEngines.vision;
            const localShortHint = isLocal ? localEngineShortHint(engineState) : '';
            const extraCaps = (m.capabilities || []).filter((c) => c !== 'chat');
            return (
              <div
                key={m.id}
                className="msp-row"
                data-testid="msp-row"
                data-model-id={m.id}
                data-local={isLocal ? 'true' : 'false'}
                title={m.name && m.name !== m.model ? `${m.name}（${m.model}）` : (m.name || m.model)}
                onClick={() => selectModel(m)}
                style={{
                  display: 'flex', alignItems: 'center', gap: 9,
                  padding: '7px 9px',
                  borderRadius: 7,
                  cursor: 'pointer',
                  background: isCurrent ? C.selected : 'transparent',
                  border: `1px solid ${isCurrent ? 'var(--ds-accent)' : 'transparent'}`,
                  transition: 'background 0.12s ease',
                }}
                onMouseEnter={(e) => { if (!isCurrent) e.currentTarget.style.background = C.hover; }}
                onMouseLeave={(e) => { if (!isCurrent) e.currentTarget.style.background = 'transparent'; }}
              >
                <span
                  style={{
                    width: 7, height: 7, borderRadius: '50%', flexShrink: 0,
                    background: sv.key === 'connected' ? C.online : sv.key === 'error' ? C.error : C.idle,
                    boxShadow: sv.key === 'connected' ? '0 0 4px var(--ds-success)' : sv.key === 'error' ? '0 0 4px var(--ds-error)' : 'none',
                  }}
                />
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 5, minWidth: 0 }}>
                    {isCurrent && <CheckOutlined style={{ fontSize: 11, color: C.accent, flexShrink: 0 }} />}
                    <span
                      style={{
                        fontSize: 12.5, fontWeight: isCurrent ? 600 : 500, color: C.text,
                        overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                      }}
                    >
                      {m.name || m.model}
                    </span>
                    {extraCaps.map((c) => (
                      <span
                        key={c}
                        style={{
                          fontSize: 9, lineHeight: '14px', padding: '0 4px', borderRadius: 3,
                          background: C.chipBg, color: C.sub, flexShrink: 0,
                        }}
                      >
                        {CAP_LABELS[c] || c}
                      </span>
                    ))}
                  </div>
                  <div
                    style={{
                      fontSize: 10.5, color: C.sub, marginTop: 1,
                      fontFamily: 'var(--ds-font-mono, monospace)',
                      overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                    }}
                  >
                    {displayProviderName(m)}
                    {isLocal
                      ? ` · ${localNoKeyText()}`
                      : `${m.model ? ` · ${m.model}` : ''}${noKey ? ' · ⚠ 未配密钥' : ''}`}
                    {localShortHint ? ` · ${localShortHint}` : ''}
                  </div>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                  <Tooltip title={`单独测试「${m.name || m.model}」连通性与延迟`}>
                    <span
                      className="msp-quick-test"
                      data-testid={`msp-quick-test-${m.id}`}
                      aria-label={`单独测试 ${m.name || m.model}`}
                      role="button"
                      onClick={(e) => { e.stopPropagation(); void testOne(m); }}
                      style={{
                        alignItems: 'center', justifyContent: 'center',
                        width: 22, height: 22, borderRadius: 5,
                        color: C.sub, fontSize: 11, cursor: 'pointer',
                        background: C.chipBg,
                      }}
                    >
                      <ThunderboltOutlined />
                    </span>
                  </Tooltip>
                  {sv.node}
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* 底部：一键测试与管理模型同行并排（2026-12-23 用户要求紧凑不占整行）；
          测试进度/上次结果在按钮行上方明示，点击测试不关闭面板 */}
      <div style={{ borderTop: `1px solid ${C.divider}`, padding: '8px 10px', display: 'flex', flexDirection: 'column', gap: 7 }}>
        {testingAll ? (
          <div>
            <div style={{ height: 3, borderRadius: 2, background: 'var(--ds-border-soft)', overflow: 'hidden' }}>
              <div style={{ width: `${progressPct}%`, height: '100%', background: C.accent, borderRadius: 2, transition: 'width 0.3s ease' }} />
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 5, fontSize: 10.5, color: C.sub, gap: 8 }}>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                正在测试 {Math.min(doneCount + 1, enabledModels.length)}/{enabledModels.length} · {testingModel?.name || testingModel?.model || '…'}
              </span>
              <span style={{ whiteSpace: 'nowrap' }}>
                <span style={{ color: C.online }}>在线 {runStats.online}</span> · <span style={{ color: C.error }}>失效 {runStats.fail}</span>
              </span>
            </div>
          </div>
        ) : (
          lastRun && (
            <div style={{ fontSize: 10.5, color: C.sub }}>
              上次测试：<span style={{ color: C.online }}>{lastRun.online} 在线</span> / <span style={{ color: C.error }}>{lastRun.fail} 失效</span>（共 {lastRun.total} 个）
            </div>
          )
        )}
        <div style={{ display: 'flex', gap: 8 }}>
          <button
            type="button"
            disabled={testingAll || enabledModels.length === 0}
            onClick={() => void testAll()}
            title="一键测试全部模型（连通性+延迟）"
            style={{
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 6,
              flex: 1, minWidth: 0, height: 28, borderRadius: 6, whiteSpace: 'nowrap',
              fontSize: 12, cursor: testingAll ? 'default' : 'pointer',
              color: testingAll ? C.accent : C.text,
              background: C.headerBg,
              border: `1px solid ${C.border}`,
              transition: 'all 0.12s ease',
            }}
            onMouseEnter={(e) => { if (!testingAll) e.currentTarget.style.borderColor = C.accent; }}
            onMouseLeave={(e) => { e.currentTarget.style.borderColor = C.border; }}
          >
            {testingAll
              ? <><Spin size="small" style={{ transform: 'scale(0.7)' }} /> 测试中…</>
              : <>🔍 一键测试全部模型</>}
          </button>
          <button
            type="button"
            onClick={() => {
              setOpen(false);
              setManageOpen(true);
            }}
            style={{
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 6,
              height: 28, padding: '0 12px', borderRadius: 6, whiteSpace: 'nowrap',
              fontSize: 12, fontWeight: 500, cursor: 'pointer',
              color: C.text,
              background: C.headerBg,
              border: `1px solid ${C.border}`,
              transition: 'all 0.12s ease',
            }}
            onMouseEnter={(e) => { e.currentTarget.style.borderColor = C.accent; }}
            onMouseLeave={(e) => { e.currentTarget.style.borderColor = C.border; }}
          >
            <SlidersOutlined style={{ fontSize: 13, color: C.sub }} />
            <span>管理模型</span>
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <>
      <Dropdown
        trigger={['click']}
        placement="topLeft"
        open={open}
        onOpenChange={setOpen}
        getPopupContainer={() => document.body}
        popupRender={() => panel}
        styles={{ root: { padding: 0, background: 'transparent', boxShadow: 'none', zIndex: DS_Z.slashMenu } }}
      >
        {children}
      </Dropdown>
      <ManageModelsVisibilityModal
        open={manageOpen}
        onClose={() => setManageOpen(false)}
        isDark={_isDark}
      />
    </>
  );
};

export default ModelSwitcherPanel;
