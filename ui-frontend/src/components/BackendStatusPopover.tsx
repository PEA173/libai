/**
 * BackendStatusPopover.tsx
 * 状态详情里的后端/本地模型真状态（单浮层内平铺，不再叠第二层卡）。
 *
 * 2026-12-19 整改：
 * - 本地模型只报模型真状态（未安装/已安装未加载/加载中/运行中/引擎未启动），
 *   真源是后端 health_state 的 model_label，与健康诊断同措辞；引擎空转、
 *   0 个模型时显示「未安装本地模型」中性色，不再绿点报「运行中/已就绪」。
 * - 通信架构/创作核心库/市场素材库/缓存服务等黑话折进「高级信息」，
 *   状态详情只留运行状态（MainLayout）、当前模型、本地模型、磁盘、用量、控制台。
 */
import React, { useEffect, useState, useCallback, type ReactNode } from 'react';
import { Popover, Tag, Badge, Button, Tooltip, Space, Typography, App, Spin } from 'antd';
import { ReloadOutlined, CloudServerOutlined } from '@ant-design/icons';
import { healthApi, type HealthStatus } from '@/api/health';
import { useConnectionStore } from '@/stores/useConnectionStore';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  LOCAL_MODEL_CHECKING,
  LOCAL_MODEL_NONE,
  LOCAL_MODEL_NOT_LOADED,
  LOCAL_MODEL_OFFLINE,
} from '@/design-system/copy/plainCopy';

const { Text } = Typography;

/**
 * 缓存措辞与健康诊断同真源：优先用后端 health_state 给的 label，
 * 旧后端缺字段时才回退旧口径（外部连通=已连接，否则进程内缓存正常，不报假警）。
 */
export function cacheStatusLabel(healthData: HealthStatus | null): string {
  if (healthData?.cache?.label) {
    const used = healthData.cache.used_memory_human;
    return healthData.cache.state === 'external_connected' && used
      ? `${healthData.cache.label}（${used}）`
      : healthData.cache.label;
  }
  return healthData?.redis?.status === 'connected'
    ? (healthData.redis.used_memory_human || '外部缓存已连接')
    : '进程内缓存（正常）';
}

export type LocalModelTone = 'neutral' | 'processing' | 'success' | 'warning';

export interface LocalModelTruth {
  label: string;
  tone: LocalModelTone;
  state: string;
}

/**
 * 本地模型真状态：只认后端 model_label/model_tone。
 * 旧后端没有新字段时按已下载数回退——0 个就是未安装，引擎在线也不报运行中；
 * 有已下载但不知驻留情况只报「已安装未加载」中性色，绝不冒充绿点就绪。
 */
export function localModelTruth(healthData: HealthStatus | null): LocalModelTruth | null {
  const engine = healthData?.local_engine;
  if (!engine) return null;
  if (engine.model_label) {
    return {
      label: engine.model_label,
      tone: engine.model_tone ?? (engine.is_problem ? 'warning' : 'neutral'),
      state: engine.model_state ?? engine.state,
    };
  }
  const downloaded = engine.downloaded_count ?? 0;
  if (engine.is_problem) {
    return { label: LOCAL_MODEL_OFFLINE, tone: 'warning', state: 'engine_not_running' };
  }
  if (downloaded === 0) {
    return { label: LOCAL_MODEL_NONE, tone: engine.wanted ? 'warning' : 'neutral', state: 'no_model' };
  }
  if (engine.state === 'running') {
    return { label: LOCAL_MODEL_NOT_LOADED, tone: 'neutral', state: 'installed_not_loaded' };
  }
  return { label: LOCAL_MODEL_OFFLINE, tone: engine.wanted ? 'warning' : 'neutral', state: 'engine_not_running' };
}

/** @deprecated 旧名保留兼容：返回模型真状态文案，不再是引擎 label */
export function localEngineStatusLabel(healthData: HealthStatus | null): string | null {
  return localModelTruth(healthData)?.label ?? null;
}

const toneBadge = (tone: LocalModelTone) =>
  tone === 'success' ? 'success' : tone === 'processing' ? 'processing' : tone === 'warning' ? 'warning' : 'default';

const toneColor = (tone: LocalModelTone) =>
  tone === 'success'
    ? 'var(--ds-color-success, var(--ds-success))'
    : tone === 'warning'
      ? 'var(--ds-color-warning, var(--ds-warning))'
      : 'var(--ds-text-secondary)';

function useHealthStatus(enabled: boolean) {
  const [loading, setLoading] = useState(false);
  const [healthData, setHealthData] = useState<HealthStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const fetchHealth = useCallback(async () => {
    setLoading(true);
    try {
      const res = await healthApi.getStatus();
      setHealthData((res?.data ?? res) || null);
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    setLoading(true);
    const timer = window.setTimeout(() => {
      if (alive) { setLoading(false); setFailed(true); }
    }, 8000);
    healthApi.getStatus()
      .then((res: any) => { if (alive) setHealthData((res?.data ?? res) || null); })
      .catch(() => { if (alive) setFailed(true); })
      .finally(() => { if (alive) { setLoading(false); window.clearTimeout(timer); } });
    return () => { alive = false; window.clearTimeout(timer); };
  }, [enabled]);
  return { loading, healthData, failed, fetchHealth };
}

const rowStyle: React.CSSProperties = {
  display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12, minHeight: 22,
};

/** 高级信息：黑话全折在这里，默认收起；健康诊断入口在折叠区底部。 */
const AdvancedInfo: React.FC<{
  healthData: HealthStatus | null;
  loading: boolean;
  failed: boolean;
  onOpenHealth?: () => void;
}> = ({ healthData, loading, failed, onOpenHealth }) => {
  const sub = (label: string, value: ReactNode) => (
    <div style={{ ...rowStyle, fontSize: 11, minHeight: 18 }}>
      <Text type="secondary">{label}</Text>
      <span style={{ color: 'var(--ds-text-secondary)' }}>{value}</span>
    </div>
  );
  return (
    <details data-status-advanced="true" style={{ borderTop: '1px solid var(--ds-border)', paddingTop: 4 }}>
      <summary style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', cursor: 'pointer', userSelect: 'none' }}>
        高级信息
      </summary>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 2, padding: '4px 0 2px' }}>
        {sub('通信架构', '本机直连')}
        {sub('创作核心库', healthData?.app_db?.exists
          ? `${healthData.app_db.size_mb ? `${healthData.app_db.size_mb} MB` : '就绪'}${Array.isArray(healthData.app_db.tables) ? `（${healthData.app_db.tables.length} 表）` : ''}`
          : loading ? '检测中…' : failed ? '检测失败' : '未就绪')}
        {sub('市场素材库', healthData?.crawler_db?.exists
          ? (healthData.crawler_db.size_mb ? `${healthData.crawler_db.size_mb} MB` : '就绪')
          : loading ? '检测中…' : '未挂载')}
        {sub('缓存服务', loading && !healthData ? '检测中…' : cacheStatusLabel(healthData))}
        {onOpenHealth && (
          <Button type="link" size="small" onClick={onOpenHealth} style={{ alignSelf: 'flex-start', padding: 0, fontSize: 11, height: 20 }}>
            打开健康诊断 ›
          </Button>
        )}
      </div>
    </details>
  );
};

export interface BackendStatusDetailProps {
  /** 点本地模型行：在同一浮层内切换到本地模型视图（不叠第二层） */
  onOpenLocal?: () => void;
  /** 高级信息里的健康诊断入口 */
  onOpenHealth?: () => void;
}

/**
 * 内嵌版：底栏「状态详情」单浮层里平铺。
 * 只出：本地模型真状态（可点进同层视图）、磁盘剩余、高级信息折叠。
 * 运行状态/当前模型/今日用量/控制台由 MainLayout 同层排布。
 */
export const BackendStatusDetail: React.FC<BackendStatusDetailProps> = ({ onOpenLocal, onOpenHealth }) => {
  const { loading, healthData, failed } = useHealthStatus(true);
  const truth = localModelTruth(healthData);
  const localLabel = truth?.label ?? (loading ? LOCAL_MODEL_CHECKING : failed ? '本地模型：检测失败' : LOCAL_MODEL_CHECKING);
  const localTone: LocalModelTone = truth?.tone ?? 'neutral';
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div
        data-status-id="status.connection.local"
        role={onOpenLocal ? 'button' : undefined}
        tabIndex={onOpenLocal ? 0 : undefined}
        aria-label={onOpenLocal ? '查看本地模型' : undefined}
        onClick={onOpenLocal}
        onKeyDown={onOpenLocal ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpenLocal(); } } : undefined}
        style={{ ...rowStyle, cursor: onOpenLocal ? 'pointer' : 'default' }}
      >
        <Text type="secondary">本地模型</Text>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, minWidth: 0 }}>
          <Badge status={toneBadge(localTone)} />
          <span style={{ color: toneColor(localTone), textAlign: 'right' }}>{localLabel}</span>
          {onOpenLocal && <span aria-hidden="true" className="ds-status-detail-chevron">›</span>}
        </span>
      </div>
      <div style={rowStyle}>
        <Text type="secondary">磁盘剩余</Text>
        <span>
          {healthData?.disk?.free_gb !== undefined
            ? `${healthData.disk.free_gb.toFixed(1)} GB`
            : loading ? '检测中…' : failed ? '检测失败' : '—'}
        </span>
      </div>
      <AdvancedInfo healthData={healthData} loading={loading} failed={failed} onOpenHealth={onOpenHealth} />
    </div>
  );
};

interface BackendStatusPopoverProps {
  children: ReactNode;
  isDark?: boolean;
}

/** 独立气泡版（兼容旧入口）：与内嵌版同内容同真源，Esc/点外关闭，宽度收敛。 */
export const BackendStatusPopover: React.FC<BackendStatusPopoverProps> = ({ children }) => {
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const { loading, healthData, failed, fetchHealth } = useHealthStatus(open);
  const { cloudStatus, retryConnection } = useConnectionStore();

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open ]);

  const truth = localModelTruth(healthData);
  const content = (
    <div style={{ width: 320, maxWidth: '92vw', display: 'flex', flexDirection: 'column', gap: 8, padding: '4px 2px', fontSize: 12 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', paddingBottom: 6, borderBottom: '1px solid var(--ds-border)' }}>
        <Space size={6} align="center">
          <CloudServerOutlined style={{ color: 'var(--ds-accent)', fontSize: 15 }} />
          <Text strong style={{ fontSize: 13 }}>运行状态</Text>
          <Tag color={cloudStatus === 'connected' ? 'success' : cloudStatus === 'unresponsive' ? 'warning' : cloudStatus === 'testing' ? 'processing' : 'error'} style={{ margin: 0, fontSize: 11 }}>
            {cloudStatus === 'connected' ? '正常响应' : cloudStatus === 'unresponsive' ? '忙碌中（响应超时）' : cloudStatus === 'testing' ? '检测中…' : '连接异常'}
          </Tag>
        </Space>
        <Tooltip title="主动重探">
          <Button
            type="text"
            size="small"
            icon={<ReloadOutlined spin={loading} />}
            loading={loading}
            onClick={async () => {
              const ok = await retryConnection();
              await fetchHealth();
              if (ok) message.success('后端已连接');
              else message.warning('后端仍未连接，请稍后再试');
            }}
          />
        </Tooltip>
      </div>
      <Spin spinning={loading && !healthData} size="small">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div style={rowStyle}>
            <Text type="secondary">本地模型</Text>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
              <Badge status={toneBadge(truth?.tone ?? 'neutral')} />
              <span style={{ color: toneColor(truth?.tone ?? 'neutral') }}>
                {truth?.label ?? (loading ? LOCAL_MODEL_CHECKING : failed ? '本地模型：检测失败' : LOCAL_MODEL_CHECKING)}
              </span>
            </span>
          </div>
          <div style={rowStyle}>
            <Text type="secondary">磁盘剩余</Text>
            <span>{healthData?.disk?.free_gb !== undefined ? `${healthData.disk.free_gb.toFixed(1)} GB` : loading ? '检测中…' : '—'}</span>
          </div>
          <AdvancedInfo healthData={healthData} loading={loading} failed={failed} />
        </div>
      </Spin>
    </div>
  );

  return (
    <Popover
      content={content}
      trigger="click"
      placement="topLeft"
      open={open}
      onOpenChange={setOpen}
      getPopupContainer={() => document.body}
      zIndex={DS_Z.slashMenu}
    >
      {children}
    </Popover>
  );
};

export default BackendStatusPopover;
