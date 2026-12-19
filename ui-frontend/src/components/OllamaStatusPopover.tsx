/**
 * OllamaStatusPopover.tsx
 * 本地模型状态：单浮层内视图（状态详情里点「本地模型」同层切换进来，
 * 不再叠第二层浮层）+ 兼容旧入口的独立气泡版。
 *
 * 2026-12-19 整改：
 * - 真状态五态：未安装 / 已安装未加载 / 加载中 / 运行中（真驻留才绿）/ 引擎未启动；
 *   0 个模型只一句 + 去下载按钮，不摆大卡、不报「运行中/已就绪」。
 * - 显存收成一行（显卡 · 总量/空闲 · 可跑上限），不再百分比三处重复、一堆数字。
 * - 尺寸收敛 340px；Esc/点外全关（独立版自带，内嵌版由宿主浮层管）。
 */
import React, { useEffect, useState, useCallback, useMemo, type ReactNode } from 'react';
import { Popover, Tag, Badge, Button, Tooltip, Space, Typography, Popconfirm, App, Spin, Collapse } from 'antd';
import {
  ReloadOutlined,
  CopyOutlined,
  SettingOutlined,
  PoweroffOutlined,
  DesktopOutlined,
  ThunderboltOutlined,
  CheckOutlined,
  LeftOutlined,
} from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { healthApi, type OllamaStatusData, type VramStatusData } from '@/api/health';
import { useSettingsStore, type ModelConfig } from '@/stores/useSettingsStore';
import { MODEL_CONFIG_CENTER } from '@/design-system/copy/plainCopy';
import { DS_Z } from '@/design-system/tokens/layers';

const { Text } = Typography;

const normalizeName = (name: string): string => {
  if (!name) return '';
  return name.split(':')[0].replace(/[^a-zA-Z0-9]/g, '').toLowerCase();
};

export type LocalModelViewState = 'no_model' | 'installed_not_loaded' | 'loading' | 'running' | 'engine_not_running';

/** 浮层内真状态：与后端 health_state 同五态同措辞（数据来自同一批探针）。 */
export function localModelViewState(input: {
  isOnline: boolean;
  installedCount: number;
  residentModel: string | null;
  starting?: boolean;
}): { state: LocalModelViewState; label: string; tone: 'neutral' | 'processing' | 'success' | 'warning' } {
  if (input.starting) return { state: 'loading', label: '本地模型加载中…', tone: 'processing' };
  if (input.residentModel) return { state: 'running', label: `本地模型运行中：${input.residentModel}`, tone: 'success' };
  if (input.installedCount === 0) return { state: 'no_model', label: '未安装本地模型', tone: 'neutral' };
  if (!input.isOnline) {
    return { state: 'engine_not_running', label: `本地模型引擎未启动（已安装 ${input.installedCount} 个模型）`, tone: 'warning' };
  }
  return {
    state: 'installed_not_loaded',
    label: `已安装未加载（${input.installedCount} 个模型，调用时自动载入）`,
    tone: 'neutral',
  };
}

/** 显存一行：GTX 1060 · 显存 6.0GB，空闲 5.9GB · 可跑约 4.4GB 内模型 */
export function formatVramLine(vram: VramStatusData | null): string {
  if (!vram || !(vram.total_vram_gb > 0)) return '未检测到可用显卡，本地模型将用 CPU 运行（较慢）';
  const gpu = (vram.gpu_name || '显卡').replace(/^NVIDIA\s+(GeForce\s+)?/i, '').trim() || '显卡';
  const total = vram.total_vram_gb.toFixed(1);
  const free = Math.max(0, vram.free_vram_gb ?? 0).toFixed(1);
  const fit = vram.effective_free_vram_gb > 0 ? vram.effective_free_vram_gb : Math.max(0, (vram.free_vram_gb ?? 0) * 0.75);
  return `${gpu} · 显存 ${total}GB，空闲 ${free}GB · 可跑约 ${fit.toFixed(1)}GB 内模型`;
}

export interface OllamaStatusDetailProps {
  /** 同层切换时显示返回；独立气泡版不传 */
  onBack?: () => void;
  /** 跳转/关闭整个浮层（去下载、去配置时先关层再走） */
  onClose?: () => void;
}

export const OllamaStatusDetail: React.FC<OllamaStatusDetailProps> = ({ onBack, onClose }) => {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [loading, setLoading] = useState(false);
  const [unloading, setUnloading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [testingModel, setTestingModel] = useState<string | null>(null);
  const [latencies, setLatencies] = useState<Record<string, number>>({});
  const [ollamaData, setOllamaData] = useState<OllamaStatusData | null>(null);
  const [vramData, setVramData] = useState<VramStatusData | null>(null);

  const currentModelId = useSettingsStore((s) => s.currentModelId);
  const setCurrentModel = useSettingsStore((s) => s.setCurrentModel);
  const models = useSettingsStore((s) => s.models);
  const fetchModels = useSettingsStore((s) => s.fetchModels);

  const fetchStatus = useCallback(async () => {
    setLoading(true);
    try {
      const [r1, r2] = await Promise.allSettled([healthApi.getOllamaStatus(), healthApi.getVramStatus()]);
      if (r1.status === 'fulfilled') setOllamaData((r1.value?.data ?? r1.value) || null);
      if (r2.status === 'fulfilled') setVramData((r2.value?.data ?? r2.value) || null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void fetchStatus(); }, [fetchStatus]);

  const goModels = useCallback(() => {
    onClose?.();
    navigate('/ai/models');
  }, [navigate, onClose]);

  const handleCopy = (text: string, label: string) => {
    if (!text) return;
    navigator.clipboard.writeText(text).then(
      () => message.success(`已复制 ${label}`),
      () => message.error('复制失败'),
    );
  };

  const handleStartService = async () => {
    setStarting(true);
    try {
      const res = await healthApi.startOllamaService();
      if (res?.success) {
        message.success('本地模型引擎已启动');
        await fetchStatus();
      } else {
        message.warning(res?.message || '未能自动启动引擎，可先用云端模型');
      }
    } catch {
      message.warning('启动失败，可先用云端模型，或到模型配置查看引擎状态');
    } finally {
      setStarting(false);
    }
  };

  const handleTestLatency = async (modelName: string) => {
    if (!modelName) return;
    setTestingModel(modelName);
    try {
      const res = await healthApi.testOllamaModel(modelName);
      if (res?.success) {
        const ms = res?.data?.latency_ms ?? 0;
        setLatencies((prev) => ({ ...prev, [modelName]: ms }));
        message.success(`${modelName} 响应正常（${ms}ms）`);
      } else {
        message.warning(`${modelName} 测试未响应: ${res?.message || '模型载入超时'}`);
      }
    } catch {
      message.error('模型测试失败');
    } finally {
      setTestingModel(null);
    }
  };

  const handleSelectModel = async (modelName: string) => {
    const targetNorm = normalizeName(modelName);
    const existing = models.find(
      (m) => m.id === modelName || normalizeName(m.id) === targetNorm || m.model === modelName,
    );
    if (existing) {
      setCurrentModel(existing.id);
      message.success(`已切换当前模型为: ${modelName}`);
      return;
    }
    try {
      const newModel: ModelConfig = {
        id: modelName,
        name: modelName,
        provider: 'ollama',
        model: modelName,
        baseUrl: ollamaData?.url || 'http://127.0.0.1:11435',
        maxTokens: 4096,
        temperature: 0.7,
        isDefault: true,
        capabilities: ['chat'],
      };
      const resp = await fetch('/api/ai/model-config', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ models: [...models, newModel], defaultModelId: modelName }),
      });
      if (resp.ok) {
        await fetchModels();
        setCurrentModel(modelName);
        message.success(`已配置并切换为当前模型: ${modelName}`);
      } else {
        message.error('模型切换同步失败');
      }
    } catch {
      message.error('配置更新异常');
    }
  };

  const handleUnloadModel = async (modelName: string) => {
    if (!modelName) return;
    setUnloading(true);
    try {
      const res = await healthApi.unloadOllamaModel(modelName);
      if (res?.success !== false) {
        message.success(`模型 ${modelName} 已释放显存`);
        await fetchStatus();
      } else {
        message.warning(res?.msg || '释放未成功');
      }
    } catch {
      message.error('释放显存操作失败');
    } finally {
      setUnloading(false);
    }
  };

  const isOnline = Boolean(ollamaData?.is_running);
  const installedModels = Array.isArray(ollamaData?.models) ? ollamaData.models : [];
  const residentModel =
    vramData?.model_name ||
    (Array.isArray(ollamaData?.running_models) && ollamaData.running_models.length > 0
      ? ollamaData.running_models[0]
      : null);
  const truth = localModelViewState({
    isOnline,
    installedCount: installedModels.length,
    residentModel,
    starting: starting || Boolean(testingModel),
  });
  const currentModel = useMemo(
    () => models.find((m) => m.id === currentModelId) || null,
    [currentModelId, models],
  );
  const currentIsLocal = currentModel?.provider === 'ollama' || currentModel?.provider === 'local';
  const tagColor = truth.tone === 'success' ? 'success' : truth.tone === 'warning' ? 'warning' : truth.tone === 'processing' ? 'processing' : 'default';

  return (
    <div
      data-local-model-detail="true"
      style={{ width: 340, maxWidth: '92vw', maxHeight: '72vh', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8, fontSize: 12 }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', paddingBottom: 6, borderBottom: '1px solid var(--ds-border)' }}>
        <Space size={4} align="center">
          {onBack && (
            <Button type="text" size="small" icon={<LeftOutlined />} onClick={onBack} aria-label="返回状态详情" style={{ padding: '0 4px' }}>
              状态详情
            </Button>
          )}
          <DesktopOutlined style={{ color: 'var(--ds-info)', fontSize: 15 }} />
          <Text strong style={{ fontSize: 13 }}>本地模型</Text>
        </Space>
        <Space size={2}>
          <Tooltip title="刷新">
            <Button type="text" size="small" icon={<ReloadOutlined spin={loading} />} onClick={() => void fetchStatus()} loading={loading} />
          </Tooltip>
          <Tooltip title={MODEL_CONFIG_CENTER}>
            <Button type="text" size="small" icon={<SettingOutlined />} onClick={goModels} />
          </Tooltip>
        </Space>
      </div>

      <Spin spinning={loading && !ollamaData && !vramData} size="small">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {/* 真状态一行：绿只给真驻留运行 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Badge status={truth.tone === 'success' ? 'success' : truth.tone === 'processing' ? 'processing' : truth.tone === 'warning' ? 'warning' : 'default'} />
            <Tag color={tagColor} style={{ margin: 0, fontSize: 11 }}>{truth.label}</Tag>
          </div>

          {/* 显存一行，不摆大卡 */}
          <div style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>{formatVramLine(vramData)}</div>

          {truth.state === 'no_model' ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, padding: '4px 0 2px' }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {currentIsLocal
                  ? '当前选的是本地模型，但还没有安装任何本地模型，先下载一个或切换到云端模型。'
                  : '还没有安装本地模型，云端模型不受影响。想离线写作时再下载即可。'}
              </Text>
              <Button size="small" type="primary" ghost onClick={goModels} style={{ alignSelf: 'flex-start', fontSize: 11 }}>
                去下载本地模型
              </Button>
            </div>
          ) : (
            <>
              {/* 当前模型一行 */}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12 }}>
                <Text type="secondary">当前模型</Text>
                <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {currentModel?.name || currentModelId || '未选定'}
                  <Text type="secondary" style={{ fontSize: 11 }}>（{currentIsLocal ? '本地' : '云端'}）</Text>
                </span>
              </div>

              {/* 已安装列表：点选切换 */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                <Text type="secondary" style={{ fontSize: 11 }}>已安装模型 ({installedModels.length})，点击切换为当前模型</Text>
                {installedModels.map((m) => {
                  const isCurrent = m === currentModelId || normalizeName(m) === normalizeName(currentModelId || '');
                  const latency = latencies[m];
                  const isTesting = testingModel === m;
                  return (
                    <div
                      key={m}
                      onClick={() => void handleSelectModel(m)}
                      style={{
                        padding: '5px 9px', borderRadius: 6, cursor: 'pointer',
                        background: isCurrent ? 'var(--ds-surface-selected)' : 'var(--ds-surface)',
                        border: `1px solid ${isCurrent ? 'var(--ds-info)' : 'var(--ds-border)'}`,
                        display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6,
                      }}
                    >
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                        {isCurrent ? <CheckOutlined style={{ color: 'var(--ds-info)' }} /> : <DesktopOutlined style={{ color: 'var(--ds-text-tertiary)' }} />}
                        <Text strong style={{ fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{m}</Text>
                        {isCurrent && <Tag color="blue" style={{ fontSize: 10, lineHeight: '16px', margin: 0, padding: '0 4px' }}>当前</Tag>}
                        {m === residentModel && <Tag color="cyan" style={{ fontSize: 10, lineHeight: '16px', margin: 0, padding: '0 4px' }}>驻留中</Tag>}
                        {latency != null && <Tag color="green" style={{ fontSize: 10, lineHeight: '16px', margin: 0, padding: '0 4px' }}>响应 {latency}ms</Tag>}
                      </span>
                      <Space size={2} onClick={(e) => e.stopPropagation()}>
                        <Tooltip title="测试连通性">
                          <Button type="text" size="small" icon={<ThunderboltOutlined spin={isTesting} style={{ color: 'var(--ds-warning)', fontSize: 11 }} />} onClick={() => void handleTestLatency(m)} loading={isTesting} style={{ height: 22, width: 22, padding: 0 }} />
                        </Tooltip>
                        <Tooltip title="复制模型名称">
                          <Button type="text" size="small" icon={<CopyOutlined style={{ fontSize: 11 }} />} onClick={() => handleCopy(m, '模型名称')} style={{ height: 22, width: 22, padding: 0 }} />
                        </Tooltip>
                      </Space>
                    </div>
                  );
                })}
              </div>

              {/* 驻留/释放一行；未加载只一句，不摆卡 */}
              {residentModel ? (
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11, color: 'var(--ds-text-secondary)' }}>
                  <span>
                    {residentModel} 驻留显存{vramData?.model_vram_gb ? `约 ${vramData.model_vram_gb.toFixed(1)}GB` : ''}
                  </span>
                  <Popconfirm title="释放显存" description="卸载该模型？下次调用时会自动重新载入。" onConfirm={() => handleUnloadModel(residentModel)} okText="释放显存" cancelText="保留">
                    <Button danger size="small" icon={<PoweroffOutlined />} loading={unloading} style={{ fontSize: 11, height: 24, padding: '0 8px' }}>
                      释放显存
                    </Button>
                  </Popconfirm>
                </div>
              ) : isOnline ? (
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>当前无模型载入显存，写作调用时自动载入。</div>
              ) : (
                <Button type="primary" size="small" loading={starting} onClick={handleStartService} style={{ alignSelf: 'flex-start', fontSize: 11 }}>
                  启动本地模型引擎
                </Button>
              )}
            </>
          )}

          {/* 底层参数折叠 */}
          <Collapse
            ghost
            size="small"
            items={[{
              key: 'details',
              label: <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>高级信息</span>,
              children: (
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', display: 'flex', flexDirection: 'column', gap: 3 }}>
                  <div>服务地址: <Text code style={{ fontSize: 10 }}>{ollamaData?.url || 'http://127.0.0.1:11434'}</Text></div>
                  <div>运行模式: {!isOnline ? '引擎未启动' : ollamaData?.is_embedded ? '内置托管' : '外部本地服务'}</div>
                  {ollamaData?.models_dir && <div style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>模型路径: {ollamaData.models_dir}</div>}
                  {vramData?.driver_version && <div>显卡驱动: {vramData.driver_version}</div>}
                </div>
              ),
            }]}
          />
        </div>
      </Spin>
    </div>
  );
};

interface OllamaStatusPopoverProps {
  children: ReactNode;
  isDark?: boolean;
}

/** 独立气泡版（兼容旧入口）：Esc/点外关闭。状态详情里请用内嵌版同层切换。 */
export const OllamaStatusPopover: React.FC<OllamaStatusPopoverProps> = ({ children }) => {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open ]);
  return (
    <Popover
      content={open ? <OllamaStatusDetail onClose={() => setOpen(false)} /> : null}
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

export default OllamaStatusPopover;
