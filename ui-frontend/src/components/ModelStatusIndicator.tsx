/**
 * ModelStatusIndicator.tsx
 * 模型活性心跳与延迟测速信号灯
 *
 * 紧贴模型选择器右侧展示：
 * - 🟡 测速中：Spin + "测速中..."
 * - 🟢 在线：绿色 Badge + 延迟毫秒数（可点击重测）
 * - 🔴 离线：红色 Badge + "离线"（悬浮看详细错误诊断）
 */
import React, { useEffect, useState, useCallback, useRef, memo } from 'react';
import { Badge, Tooltip, Spin } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import { aiClient } from '@/api/client';
import { useSettingsStore } from '@/stores/useSettingsStore';

type Status = 'checking' | 'online' | 'offline';

const formatLatency = (ms: number | undefined) => {
  if (!ms) return '-';
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${ms}ms`;
};

/** 根据错误信息推断错误分类和建议操作 */
export function diagnoseError(errorMsg: string): { category: string; suggestion: string } {
  const msg = (errorMsg || '').toLowerCase();

  if (msg.includes('429') || msg.includes('限频') || msg.includes('频繁') || msg.includes('rate limit')) {
    return {
      category: 'API 限流 (429)',
      suggestion: '请求过于频繁被服务商限流，请等待 1-5 分钟后重试，或减少自动轮询频率。',
    };
  }
  if (msg.includes('503') || msg.includes('high demand') || msg.includes('unavailable') || msg.includes('暂时不可用')) {
    return {
      category: '服务商繁忙 (503)',
      suggestion: '模型服务端暂时高需求，属于临时性问题，请稍后重试即可。',
    };
  }
  if (msg.includes('401') || msg.includes('unauthorized') || msg.includes('密钥无效') || msg.includes('api key')) {
    return {
      category: '认证失败 (401)',
      suggestion: 'API 密钥无效或已过期，请前往「AI工具箱 → 模型配置」检查并更新密钥。',
    };
  }
  if (msg.includes('402') || msg.includes('余额') || msg.includes('欠费') || msg.includes('balance') || msg.includes('quota')) {
    return {
      category: '余额不足 (402)',
      suggestion: '服务商账户余额不足或已欠费，请前往官方后台充值后再试。',
    };
  }
  if (msg.includes('404') || msg.includes('not found') || msg.includes('未找到')) {
    return {
      category: '接口错误 (404)',
      suggestion: '接口地址或模型 ID 配置有误，请检查模型配置中的 baseUrl 和 modelId。',
    };
  }
  if (msg.includes('timeout') || msg.includes('超时') || msg.includes('timed out')) {
    return {
      category: '请求超时',
      suggestion: '网络连接超时，请检查网络代理设置或尝试使用更轻量的模型。',
    };
  }
  if (msg.includes('本地') && (msg.includes('未启动') || msg.includes('ollama'))) {
    return {
      category: '本地引擎未启动',
      suggestion: 'Ollama 服务未运行，请确认 Ollama 已启动且 11434 端口可用。',
    };
  }
  if (msg.includes('域名解析失败') || msg.includes('getaddrinfo') || msg.includes('name resolution')) {
    return {
      category: '域名解析失败',
      suggestion: '无法解析服务商 API 地址，请检查 DNS 设置或网络代理是否正确配置。',
    };
  }
  if (msg.includes('网络连接失败') || msg.includes('无法连接到服务商')) {
    return {
      category: '网络连接失败',
      suggestion: '无法连接到云端 API 服务器，请检查网络连接、防火墙或代理设置。',
    };
  }
  if (msg.includes('连接被拒绝')) {
    return {
      category: '连接被拒绝',
      suggestion: '服务商拒绝了连接请求，请检查网络或代理设置。',
    };
  }
  if (msg.includes('oom') || msg.includes('显存') || msg.includes('vram') || msg.includes('崩溃')) {
    return {
      category: '显存溢出 (OOM)',
      suggestion: '显存不足导致推理崩溃，请卸载其他模型或使用更低量化版本的模型。',
    };
  }
  if (msg.includes('500') || msg.includes('server error') || msg.includes('崩溃')) {
    return {
      category: '服务商异常 (5xx)',
      suggestion: '服务商服务器异常，通常是临时性故障，请稍后重试。',
    };
  }

  return {
    category: '连接失败',
    suggestion: '请检查网络连接、API 密钥和模型配置是否正确，或点击重试。',
  };
}

/** 构建详细的错误 tooltip 内容 */
function buildErrorTooltip(
  modelName: string,
  provider: string,
  errorMsg: string,
  isLocal: boolean = false,
  onStartEngine?: () => void,
  isStartingEngine: boolean = false
): React.ReactNode {
  const { category, suggestion } = diagnoseError(errorMsg);
  return (
    <div style={{ maxWidth: 360, lineHeight: 1.6 }}>
      <div style={{ fontWeight: 700, marginBottom: 6, fontSize: 13 }}>模型连接诊断</div>
      <div style={{ marginBottom: 4 }}>
        <span style={{ color: 'var(--ds-text-tertiary)' }}>模型：</span>
        <span style={{ fontWeight: 600 }}>{modelName}</span>
        <span style={{ color: 'var(--ds-text-tertiary)', marginLeft: 8 }}>[{provider}]</span>
      </div>
      <div style={{ marginBottom: 4 }}>
        <span style={{ color: 'var(--ds-text-tertiary)' }}>分类：</span>
        <span style={{ color: 'var(--ds-error)', fontWeight: 600 }}>{category}</span>
      </div>
      <div style={{ marginBottom: 4 }}>
        <span style={{ color: 'var(--ds-text-tertiary)' }}>详情：</span>
        <span style={{ wordBreak: 'break-all' }}>{errorMsg || '未知错误'}</span>
      </div>
      <div style={{ marginTop: 6, paddingTop: 6, borderTop: '1px solid var(--ds-border)', color: 'var(--ds-warning)' }}>
        <span style={{ fontWeight: 600 }}>建议：</span>{suggestion}
      </div>
      {isLocal && (
        <div style={{ marginTop: 8, paddingTop: 6, borderTop: '1px solid var(--ds-border)', display: 'flex', justifyContent: 'flex-end' }}>
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onStartEngine?.();
            }}
            disabled={isStartingEngine}
            style={{
              background: 'var(--ds-primary)',
              color: 'var(--ds-text-inverse)',
              border: 'none',
              borderRadius: 4,
              padding: '2px 8px',
              fontSize: 11,
              fontWeight: 600,
              cursor: isStartingEngine ? 'not-allowed' : 'pointer',
              opacity: isStartingEngine ? 0.7 : 1,
            }}
          >
            {isStartingEngine ? '正在拉起引擎...' : '一键拉起本地引擎'}
          </button>
        </div>
      )}
      <div style={{ marginTop: 6, color: 'var(--ds-text-tertiary)', fontSize: 11 }}>
        {isLocal ? '点击「启动」或状态栏可拉起/重新测速' : '点击状态栏可重新测速'}
      </div>
    </div>
  );
}

interface ModelStatusIndicatorProps {
  modelId: string;
  isDark?: boolean;
  compact?: boolean;
}

const ModelStatusIndicator: React.FC<ModelStatusIndicatorProps> = ({ modelId, isDark: _isDark = false, compact = false }) => {
  const [status, setStatus] = useState<Status>(modelId ? 'checking' : 'offline');
  const [latency, setLatency] = useState<number>(0);
  const [errorMsg, setErrorMsg] = useState<string>(modelId ? '' : '未设置默认模型');
  const [inferenceMode, setInferenceMode] = useState<'gpu' | 'cpu' | 'idle'>('idle');
  const [isStartingEngine, setIsStartingEngine] = useState(false);
  const setModelConnectionStatus = useSettingsStore(s => s.setModelConnectionStatus);
  const connectModel = useSettingsStore(s => s.connectModel);
  const models = useSettingsStore(s => s.models);
  const manuallyDisconnected = useSettingsStore(s => s.manuallyDisconnected);
  const storeConnectionStatus = useSettingsStore(s => s.modelConnectionStatus);
  const storeConnectionErrors = useSettingsStore(s => s.modelConnectionErrors);
  const storeLatency = useSettingsStore(s => s.modelLatency);
  const modelsRef = useRef(models);
  modelsRef.current = models;
  const isInitialCheck = useRef(true);
  const prevModelId = useRef<string>('');

  const checkConnection = useCallback(async (id: string, showChecking: boolean = false) => {
    if (!id) return;
    if (showChecking) {
      setStatus('checking');
    }

    // 通过 provider 判断是否为本地模型（而非用 ID 关键词猜测）
    const model = modelsRef.current.find((m) => m.id === id);
    const isLocalModel = model?.provider === 'ollama' || model?.provider === 'local';

    try {
      // V16.1 统一使用 /api/ai/model-config/test 端点，与 ModelConfig 页面保持一致
      // 避免 /health/test-llm 与 /api/ai/model-config/test 使用不同逻辑导致状态不一致
      // 本地模型(ollama/local)无需 API Key，直接构建基础 payload
      const payload: Record<string, any> = {
        configId: model?.id || id,
        baseUrl: model?.baseUrl || '',
        modelId: model?.model || model?.name || id,
        provider: model?.provider || 'deepseek',
      };

      // 仅云端模型需要 API Key
      if (!isLocalModel) {
        // 支持多密钥：优先使用 apiKey，为空时使用 keyId
        const firstKey = (model?.apiKeys || []).find((k: any) => k.enabled !== false);
        if (model?.apiKey) {
          payload.apiKey = model.apiKey;
        } else if (firstKey?.keyId) {
          payload.keyId = firstKey.keyId;
        }
      }
      const resp = await fetch('/api/ai/model-config/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      // 关键修复：如果是 400 错误，尝试解析错误信息并给出提示，而不是抛出异常
      if (resp.status === 400) {
        const errData = await resp.json().catch(() => ({}));
        const msg = errData.message || errData.detail || errData.error_msg || '连接测试失败：配置错误';
        setLatency(0);
        setStatus('offline');
        setErrorMsg(msg);
        setModelConnectionStatus(id, 'error', msg);
        return;
      }
      const data = await resp.json();
      const isConnected = data.status === 'connected';

      if (isConnected) {
        setLatency(data.latency_ms || 0);
        setStatus('online');
        setErrorMsg('');
        setModelConnectionStatus(id, 'connected', '', data.latency_ms || 0);
        // 本地模型额外查询 VRAM 推理模式
        if (isLocalModel) {
          try {
            const vramRes = await aiClient.get<any>('/health/vram-status');
            const vramData = vramRes?.data ?? vramRes;
            setInferenceMode(vramData?.inference_mode || 'idle');
          } catch {
            setInferenceMode('idle');
          }
        }
      } else {
        const msg = data.message || data.error_msg || (isLocalModel ? '本地模型连接失败' : '未知连接错误');
        setLatency(0);
        setStatus('offline');
        setErrorMsg(msg);
        setInferenceMode('idle');
        setModelConnectionStatus(id, 'error', msg);
      }
    } catch (e: any) {
      // 从异常中提取后端返回的详细错误信息
      const msg = e?.message || (isLocalModel ? '本地模型引擎未启动或模型未注册' : '网关连接失败，请检查后端是否启动');
      setLatency(0);
      setStatus('offline');
      setErrorMsg(msg);
      setInferenceMode('idle');
      setModelConnectionStatus(id, 'error', msg);
    }
  }, [setModelConnectionStatus]);

  const handleStartEngine = useCallback(async (e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    if (isStartingEngine) return;
    setIsStartingEngine(true);
    setStatus('checking');
    try {
      const resp = await fetch('/api/health/repair', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'start_ollama' }),
      });
      const data = await resp.json().catch(() => ({}));
      if (data.success) {
        setTimeout(() => {
          checkConnection(modelId, true);
        }, 1200);
      } else {
        const msg = data.message || '启动本地引擎失败';
        setErrorMsg(msg);
        setStatus('offline');
        setModelConnectionStatus(modelId, 'error', msg);
      }
    } catch (err: any) {
      const msg = '启动服务请求异常：' + (err?.message || '网络错误');
      setErrorMsg(msg);
      setStatus('offline');
      setModelConnectionStatus(modelId, 'error', msg);
    } finally {
      setIsStartingEngine(false);
    }
  }, [isStartingEngine, modelId, checkConnection, setModelConnectionStatus]);

  // modelId 变化时：优先读取 store 缓存状态，无缓存时才测速；后台静默轮询
  useEffect(() => {
    // modelId 为空时：不测速、不轮询，直接标记为离线
    if (!modelId) {
      setStatus('offline');
      setErrorMsg('未设置默认模型');
      setLatency(0);
      setInferenceMode('idle');
      prevModelId.current = '';
      return;
    }

    // 用户手动断开时：不测速、不轮询，显示已断开
    if (manuallyDisconnected[modelId]) {
      setStatus('offline');
      setErrorMsg('已手动断开连接');
      setLatency(0);
      setInferenceMode('idle');
      prevModelId.current = modelId;
      return;
    }

    const isModelChanged = prevModelId.current !== modelId;

    // V16.2 优先读取 store 全局缓存状态（ModelConfig 页面测试连接后写入的）
    // 避免每次切换模型都重新测速，实现真正的全局状态同步
    const cachedStatus = storeConnectionStatus[modelId];
    const cachedError = storeConnectionErrors[modelId];

    if (cachedStatus === 'connected') {
      // 全局 store 已确认连通（例如用户在底栏测速通过或切回已连通模型）：立即同步为在线，绝不停留在陈旧的离线态
      setStatus('online');
      setErrorMsg('');
      setLatency(storeLatency[modelId] || 0);
      prevModelId.current = modelId;
      return;
    }

    if (isModelChanged && cachedStatus === 'error') {
      // 已有缓存错误状态，直接使用
      setStatus('offline');
      setErrorMsg(cachedError || '连接失败');
      setLatency(0);
      setInferenceMode('idle');
      prevModelId.current = modelId;
      return;
    }

    // modelId 变化时且无缓存：显示测速中 + 立即检测
    if (isModelChanged) {
      isInitialCheck.current = true;
      checkConnection(modelId, true);
    }
    prevModelId.current = modelId;

    // V22.8.1 防 token 滥用：在线时不再周期性真实测速（每次测速都是一次真实 LLM 请求），
    // 仅离线时 15s 自愈重试；在线状态变化由用户点击重测或真实调用报错时感知
    if (status !== 'offline') {
      return;
    }
    const timer = setInterval(() => {
      // 2026-10-22 页面后台（手机切走）暂停自愈重试：每次重试都是真实 LLM 请求，后台白花钱
      if (document.hidden) return;
      isInitialCheck.current = false;
      checkConnection(modelId, false);
    }, 15000);

    return () => clearInterval(timer);
  }, [modelId, checkConnection, status, manuallyDisconnected, storeConnectionStatus, storeConnectionErrors]);

  if (status === 'checking') {
    if (compact) {
      return (
        <Tooltip title="模型测速中..." placement="bottom">
          <span style={{ display: 'inline-flex', alignItems: 'center', padding: '0 2px' }}>
            <Spin size="small" style={{ transform: 'scale(0.6)' }} />
          </span>
        </Tooltip>
      );
    }
    return (
      <span
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 4,
          fontSize: 11,
          /* C-12：测速中是进行态不是警告，中性色 */
          color: 'var(--ds-text-secondary)',
          userSelect: 'none',
        }}
      >
        <Spin size="small" style={{ transform: 'scale(0.75)' }} />
        <span>测速中</span>
      </span>
    );
  }

  // 获取当前模型的显示信息
  const currentModel = models.find((m) => m.id === modelId);
  const modelDisplayName = currentModel?.name || currentModel?.model || modelId;
  const modelProvider = currentModel?.provider || 'unknown';

  if (status === 'offline') {
    // modelId 为空时：显示"未设置"而非"离线"
    if (!modelId) {
      if (compact) {
        return (
          <Tooltip title="未设置默认模型，请前往模型配置" placement="bottom">
            <span style={{ width: 8, height: 8, borderRadius: '50%', background: 'var(--ds-warning)', display: 'inline-block' }} />
          </Tooltip>
        );
      }
      return (
        <Tooltip title="未设置默认模型，请前往「AI工具箱 → 模型配置」选择默认模型" placement="bottom">
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              padding: '1px 6px',
              borderRadius: 4,
              fontSize: 11,
              fontWeight: 600,
              fontFamily: 'monospace',
              background: 'var(--ds-warning-bg)',
              border: '1px solid var(--ds-warning-border)',
              color: 'var(--ds-warning)',
            }}
          >
            <Badge status="warning" style={{ transform: 'scale(0.8)' }} />
            <span>未设置</span>
          </span>
        </Tooltip>
      );
    }
    const isLocal = currentModel?.provider === 'ollama' || currentModel?.provider === 'local';
    const errorTooltipContent = buildErrorTooltip(
      modelDisplayName,
      modelProvider,
      errorMsg,
      isLocal,
      handleStartEngine,
      isStartingEngine
    );

    if (compact) {
      return (
        <Tooltip
          title={errorTooltipContent}
          placement="bottom"
        >
          <span
            onClick={() => {
              if (manuallyDisconnected[modelId]) {
                connectModel(modelId);
              }
              checkConnection(modelId, true);
            }}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              cursor: 'pointer',
              padding: '2px',
            }}
          >
            <span
              style={{
                width: 8,
                height: 8,
                borderRadius: '50%',
                flexShrink: 0,
                background: 'var(--ds-error)',
                boxShadow: '0 0 5px var(--ds-error)',
              }}
            />
          </span>
        </Tooltip>
      );
    }
    return (
      <Tooltip
        title={errorTooltipContent}
        placement="bottom"
      >
        <span
          onClick={() => {
            // 如果是手动断开的，先清除黑名单再重新测速
            if (manuallyDisconnected[modelId]) {
              connectModel(modelId);
            }
            checkConnection(modelId, true);
          }}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 5,
            padding: '2px 8px',
            borderRadius: 10,
            fontSize: 11,
            fontWeight: 700,
            fontFamily: 'monospace',
            cursor: 'pointer',
            background: 'var(--ds-error-bg)',
            border: '1px solid var(--ds-error-border)',
            color: 'var(--ds-error)',
            boxShadow: '0 0 6px var(--ds-error-bg)',
          }}
        >
          <span
            style={{
              width: 8, height: 8, borderRadius: '50%', flexShrink: 0,
              background: 'var(--ds-error)',
              boxShadow: '0 0 5px var(--ds-error)',
            }}
          />
          <span style={{ color: 'var(--ds-error)' }}>离线</span>
          <ReloadOutlined style={{ fontSize: 10, opacity: 0.7 }} />
          {isLocal && (
            <span
              onClick={handleStartEngine}
              role="button"
              tabIndex={0}
              title="一键拉起本地 Ollama 引擎"
              style={{
                marginLeft: 4,
                padding: '1px 6px',
                borderRadius: 4,
                fontSize: 10,
                background: 'var(--ds-surface-elevated)',
                border: '1px solid var(--ds-border)',
                color: 'var(--ds-text-primary)',
                cursor: isStartingEngine ? 'not-allowed' : 'pointer',
                opacity: isStartingEngine ? 0.6 : 1,
              }}
            >
              {isStartingEngine ? '拉起中...' : '启动'}
            </span>
          )}
        </span>
      </Tooltip>
    );
  }

  const modeLabel = inferenceMode === 'cpu' ? 'CPU' : inferenceMode === 'gpu' ? 'GPU' : '';
  const modeColor = inferenceMode === 'cpu' ? 'var(--ds-warning)' : 'var(--ds-success)';

  if (compact) {
    return (
      <Tooltip title={`已连接大模型，链路延迟 ${formatLatency(latency)}${modeLabel ? `，${modeLabel}推理` : ''}。点击重新测速`} placement="bottom">
        <span
          onClick={() => checkConnection(modelId, true)}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            cursor: 'pointer',
            padding: '2px',
          }}
        >
          <span
            style={{
              width: 8,
              height: 8,
              borderRadius: '50%',
              flexShrink: 0,
              background: 'var(--ds-success)',
              boxShadow: '0 0 5px var(--ds-success)',
            }}
          />
        </span>
      </Tooltip>
    );
  }

  return (
    <Tooltip title={`已连接大模型，链路延迟 ${formatLatency(latency)}${modeLabel ? `，${modeLabel}推理` : ''}。点击重新测速`} placement="bottom">
      <span
        onClick={() => checkConnection(modelId, true)}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 5,
          padding: '2px 8px',
          borderRadius: 10,
          fontSize: 11,
          fontWeight: 700,
          fontFamily: 'monospace',
          cursor: 'pointer',
          background: 'var(--ds-success-bg)',
          border: '1px solid var(--ds-success-border)',
          color: 'var(--ds-success)',
          transition: 'all 0.15s',
          boxShadow: '0 0 6px var(--ds-success-bg)',
        }}
      >
        {/* 实心亮点（8px 纯绿 + 外圈光晕），替代默认小 Badge——颜色更醒目 */}
        <span
          style={{
            width: 8, height: 8, borderRadius: '50%', flexShrink: 0,
            background: 'var(--ds-success)',
            boxShadow: '0 0 5px var(--ds-success)',
          }}
        />
        <span style={{ color: 'var(--ds-success)' }}>
          {/* 裸「32.1s」没人知道是什么：标明是模型响应耗时 */}
          {latency ? `响应 ${formatLatency(latency)}` : '已连接'}
        </span>
        {modeLabel && (
          <span style={{
            fontSize: 8, lineHeight: '14px', padding: '0 3px', borderRadius: 2,
            background: modeColor, color: 'var(--ds-text-inverse)', fontWeight: 600,
          }}>
            {modeLabel}
          </span>
        )}
        <ReloadOutlined style={{ fontSize: 10, opacity: 0.6 }} />
      </span>
    </Tooltip>
  );
};

export default memo(ModelStatusIndicator);
