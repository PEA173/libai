/**
 * OllamaStatusPopover.tsx
 * 用户视角的本地模型（内置）轻量状态气泡（无全屏遮罩，附着在状态栏上方）
 *
 * 用户友好型优化亮点：
 * 1. 【一键切换模型】：点击已安装模型即可直接将其设为当前写作模型，无需跳转设置页；
 * 2. 【即时连通性测速】：每个模型自带快捷 ping 测速按钮，实时显示响应毫秒数（如 86ms · 极速）；
 * 3. 【一键拉起服务】：检测到离线时，提供醒目的「一键启动服务」主按钮，免除命令行操作；
 * 4. 【主次层级重构】：优先突出「当前主力模型」与「可用显存」，将底层技术路径/端口收纳到底部；
 * 5. 【平滑释放显存】：驻留模型一键卸载后原地无缝刷新显存条；
 * 6. 【纯净气泡无遮罩】：保留 Popover 悬浮特性，失焦自动收起。
 */
import React, { useEffect, useState, useCallback, useMemo, type ReactNode } from 'react';
import {
  Popover,
  Progress,
  Tag,
  Badge,
  Button,
  Tooltip,
  Space,
  Typography,
  Popconfirm,
  App,
  Spin,
  Collapse,
} from 'antd';
import {
  ReloadOutlined,
  CopyOutlined,
  SettingOutlined,
  PoweroffOutlined,
  ExclamationCircleOutlined,
  DesktopOutlined,
  DatabaseOutlined,
  ThunderboltOutlined,
  CheckCircleOutlined,
  PlayCircleOutlined,
  CheckOutlined,
  RightOutlined,
} from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { healthApi, type OllamaStatusData, type VramStatusData } from '@/api/health';
import { useConnectionStore } from '@/stores/useConnectionStore';
import { useSettingsStore, type ModelConfig } from '@/stores/useSettingsStore';
import { MODEL_CONFIG_CENTER } from '@/design-system/copy/plainCopy';
import { DS_Z } from '@/design-system/tokens/layers';

const { Text } = Typography;

interface OllamaStatusPopoverProps {
  children: ReactNode;
  isDark?: boolean;
}

const normalizeName = (name: string): string => {
  if (!name) return '';
  return name.split(':')[0].replace(/[^a-zA-Z0-9]/g, '').toLowerCase();
};

export const OllamaStatusPopover: React.FC<OllamaStatusPopoverProps> = ({
  children,
  isDark: _isDark = false,
}) => {
  const { message } = App.useApp();
  const navigate = useNavigate();

  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [unloading, setUnloading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [testingModel, setTestingModel] = useState<string | null>(null);
  const [latencies, setLatencies] = useState<Record<string, number>>({});
  const [ollamaData, setOllamaData] = useState<OllamaStatusData | null>(null);
  const [vramData, setVramData] = useState<VramStatusData | null>(null);

  const {
    localStatus,
    localVram,
  } = useConnectionStore();
  const currentModelId = useSettingsStore((s) => s.currentModelId);
  const setCurrentModel = useSettingsStore((s) => s.setCurrentModel);
  const models = useSettingsStore((s) => s.models);
  const fetchModels = useSettingsStore((s) => s.fetchModels);

  // 刷新状态数据
  const fetchStatus = useCallback(async () => {
    setLoading(true);
    try {
      const p1 = healthApi.getOllamaStatus()
        .then((res: any) => {
          const raw = res?.data ?? res;
          setOllamaData(raw || null);
        })
        .catch(() => setOllamaData(null));

      const p2 = healthApi.getVramStatus()
        .then((res: any) => {
          const raw = res?.data ?? res;
          setVramData(raw || null);
        })
        .catch(() => setVramData(null));

      await Promise.allSettled([p1, p2]);
    } catch {
      message.error('获取本地服务状态失败');
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    if (open) {
      void fetchStatus();
    }
  }, [open, fetchStatus]);

  // 复制文本
  const handleCopy = (text: string, label: string) => {
    if (!text) return;
    navigator.clipboard.writeText(text).then(
      () => message.success(`已复制 ${label}`),
      () => message.error('复制失败')
    );
  };

  // 一键拉起 Ollama 服务
  const handleStartService = async () => {
    setStarting(true);
    try {
      const res = await healthApi.startOllamaService();
      if (res?.success) {
        message.success('Ollama 服务已成功拉起');
        await fetchStatus();
      } else {
        message.warning(res?.message || '未能自动拉起服务，请确认是否已安装 Ollama');
      }
    } catch (e: any) {
      const raw = String(e?.message || '');
      const friendly = raw.includes('503')
        ? '本地服务暂未就绪，请稍候片刻重试；若尚未安装离线引擎，可直接使用云端模型。'
        : raw.includes('Request failed') || raw.includes('Network')
          ? '无法连接到本地模型服务，请确认软件后台正常后重试。'
          : (raw || '启动失败，请确认本机已安装离线模型引擎');
      message.warning(friendly);
    } finally {
      setStarting(false);
    }
  };

  // 测速模型连通性与响应时间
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

  // 一键切换写作模型
  const handleSelectModel = async (modelName: string) => {
    const targetNorm = normalizeName(modelName);
    const existing = models.find(
      (m) => m.id === modelName || normalizeName(m.id) === targetNorm || m.model === modelName
    );

    if (existing) {
      setCurrentModel(existing.id);
      message.success(`已切换当前主力模型为: ${modelName}`);
    } else {
      // 快速自动纳管到全局并切换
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
          body: JSON.stringify({
            models: [...models, newModel],
            defaultModelId: modelName,
          }),
        });
        if (resp.ok) {
          await fetchModels();
          setCurrentModel(modelName);
          message.success(`已配置并切换为主力模型: ${modelName}`);
        } else {
          message.error('模型切换同步失败');
        }
      } catch {
        message.error('配置更新异常');
      }
    }
  };

  // 卸载模型以释放显存
  const handleUnloadModel = async (modelName: string) => {
    if (!modelName) return;
    setUnloading(true);
    try {
      const res = await healthApi.unloadOllamaModel(modelName);
      if (res?.success !== false) {
        message.success(`模型 ${modelName} 显存已释放`);
        await fetchStatus();
      } else {
        message.warning(res?.msg || '卸载未成功');
      }
    } catch {
      message.error('释放显存操作失败');
    } finally {
      setUnloading(false);
    }
  };

  // 显存颜色映射
  const getLevelColor = (level?: string) => {
    switch (level) {
      case 'high':
        return 'var(--ds-success)';
      case 'medium':
        return 'var(--ds-info)';
      case 'low':
        return 'var(--ds-warning)';
      case 'critical':
        return 'var(--ds-error)';
      default:
        return 'var(--ds-text-tertiary)';
    }
  };

  const totalVram = vramData?.total_vram_gb ?? 0;
  const usedVram = vramData?.used_vram_gb ?? 0;
  const freeVram = vramData?.free_vram_gb ?? 0;
  const vramPercent = totalVram > 0 ? Math.min(100, Math.round((usedVram / totalVram) * 100)) : 0;
  const isOnline = (ollamaData && typeof ollamaData.is_running === 'boolean')
    ? ollamaData.is_running
    : (localStatus === 'online');

  const activeResidentModel =
    vramData?.model_name ||
    (Array.isArray(ollamaData?.running_models) && ollamaData.running_models.length > 0
      ? ollamaData.running_models[0]
      : null);

  const installedModels = Array.isArray(ollamaData?.models) ? ollamaData.models : [];

  // 当前全局激活的主力模型信息
  const currentActiveModelInfo = useMemo(() => {
    if (!currentModelId) return null;
    return models.find((m) => m.id === currentModelId) || null;
  }, [currentModelId, models]);

  const popoverContent = (
    <div
      style={{
        width: 390,
        maxHeight: '84vh',
        overflowY: 'auto',
        display: 'flex',
        flexDirection: 'column',
        gap: 10,
        padding: '6px 2px',
        fontSize: 12,
        background: 'var(--ds-surface)',
        borderRadius: 8,
      }}
    >
      {/* 1. 顶部标题与快速操作 */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          paddingBottom: 8,
          borderBottom: '1px solid var(--ds-border)',
        }}
      >
        <Space size={6} align="center">
          <DesktopOutlined style={{ color: 'var(--ds-info)', fontSize: 16 }} />
          <Text strong style={{ fontSize: 14 }}>
            {isOnline && ollamaData?.is_embedded === false ? '本地模型（外部服务）' : '本地模型（内置）'}
          </Text>
          <Tag color={isOnline ? 'success' : 'default'} style={{ margin: 0, fontSize: 11 }}>
            {isOnline ? '运行中' : '未连接'}
          </Tag>
          {localVram && (
            <Tag color="blue" style={{ margin: 0, fontSize: 11 }} title="显卡显存已占用的容量，不是模型文件大小">
              显存已用 {localVram}
            </Tag>
          )}
        </Space>
        <Space size={4}>
          <Tooltip title="刷新健康状态与显存">
            <Button
              type="text"
              size="small"
              icon={<ReloadOutlined spin={loading} />}
              onClick={() => void fetchStatus()}
              loading={loading}
            />
          </Tooltip>
          <Tooltip title={MODEL_CONFIG_CENTER}>
            <Button
              type="text"
              size="small"
              icon={<SettingOutlined />}
              onClick={() => {
                setOpen(false);
                navigate('/ai/models');
              }}
            />
          </Tooltip>
        </Space>
      </div>

      <Spin spinning={loading && !ollamaData && !vramData} size="small">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>

          {/* 2. 【核心焦点】当前写作主力模型卡片 */}
          <div
            style={{
              background: 'var(--ds-surface-selected)',
              padding: '9px 12px',
              borderRadius: 8,
              border: '1px solid var(--ds-info)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 8,
            }}
          >
            <div style={{ minWidth: 0, flex: 1 }}>
              <div style={{ fontSize: 11, color: 'var(--ds-info)', marginBottom: 2, display: 'flex', alignItems: 'center', gap: 4 }}>
                <CheckCircleOutlined /> 当前全局写作模型
              </div>
              <Text strong style={{ fontSize: 13, display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {currentActiveModelInfo?.name || currentModelId || '未选定默认模型'}
              </Text>
              <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                {(() => {
                  const isLocalProv = currentActiveModelInfo?.provider === 'ollama' || currentActiveModelInfo?.provider === 'local';
                  if (!isLocalProv) {
                    const provLabel = currentActiveModelInfo?.providerName || currentActiveModelInfo?.provider || '外部';
                    return `云端服务 (${provLabel})`;
                  }
                  const targetName = currentActiveModelInfo?.model || currentModelId || '';
                  const isInstalled = installedModels.some(
                    (m) => m === targetName || m === currentModelId || normalizeName(m) === normalizeName(targetName),
                  );
                  const isExternalLocal = isOnline && ollamaData?.is_embedded === false;
                  if (!ollamaData || isInstalled) {
                    return isExternalLocal ? '⚡ 正在用外部本地模型加速' : '⚡ 正在用内置本地模型加速';
                  }
                  return (
                    <span style={{ color: 'var(--ds-warning)' }}>
                      ⚠ 未在{isExternalLocal ? '外部本地' : '内置'}引擎中检测到该本地模型，请先下载或切换其他模型
                    </span>
                  );
                })()}
              </div>
            </div>
            <Button
              size="small"
              type="primary"
              ghost
              onClick={() => {
                setOpen(false);
                navigate('/ai/models');
              }}
              style={{ fontSize: 11, height: 26 }}
            >
              配置 <RightOutlined style={{ fontSize: 10 }} />
            </Button>
          </div>

          {/* 3. 【核心焦点】已安装模型库与一键切换 */}
          <div
            style={{
              background: 'var(--ds-surface)',
              padding: '10px 12px',
              borderRadius: 8,
              border: '1px solid var(--ds-border)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
              <Space size={4}>
                <DatabaseOutlined style={{ color: 'var(--ds-info)' }} />
                <Text strong style={{ fontSize: 12 }}>已安装模型 ({installedModels.length})</Text>
              </Space>
              <Text type="secondary" style={{ fontSize: 11 }}>
                点击模型即可直接切换
              </Text>
            </div>

            {installedModels.length > 0 ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {installedModels.map((m) => {
                  const isCurrent =
                    m === currentModelId ||
                    normalizeName(m) === normalizeName(currentModelId || '');
                  const latency = latencies[m];
                  const isTesting = testingModel === m;

                  return (
                    <div
                      key={m}
                      onClick={() => void handleSelectModel(m)}
                      style={{
                        padding: '6px 10px',
                        borderRadius: 6,
                        background: isCurrent
                          ? 'var(--ds-surface-selected)'
                          : 'var(--ds-surface)',
                        border: isCurrent
                          ? '1px solid var(--ds-info)'
                          : '1px solid var(--ds-border)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        cursor: 'pointer',
                        transition: 'all 0.15s ease-in-out',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1 }}>
                        <span style={{ color: isCurrent ? 'var(--ds-info)' : 'var(--ds-text-tertiary)' }}>
                          {isCurrent ? <CheckOutlined /> : <DesktopOutlined />}
                        </span>
                        <Text strong style={{ fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {m}
                        </Text>
                        {isCurrent && (
                          <Tag color="blue" style={{ fontSize: 10, lineHeight: '16px', margin: 0, padding: '0 4px' }}>
                            生效中
                          </Tag>
                        )}
                        {latency != null && (
                          <Tag color="green" style={{ fontSize: 10, lineHeight: '16px', margin: 0, padding: '0 4px' }}>
                            {latency}ms
                          </Tag>
                        )}
                      </div>

                      <Space size={2} onClick={(e) => e.stopPropagation()}>
                        <Tooltip title="测试该模型连通性与单次延迟">
                          <Button
                            type="text"
                            size="small"
                            icon={<ThunderboltOutlined spin={isTesting} style={{ color: 'var(--ds-warning)', fontSize: 11 }} />}
                            onClick={() => void handleTestLatency(m)}
                            loading={isTesting}
                            style={{ height: 22, width: 22, padding: 0 }}
                          />
                        </Tooltip>
                        <Tooltip title="复制模型名称">
                          <Button
                            type="text"
                            size="small"
                            icon={<CopyOutlined style={{ fontSize: 11 }} />}
                            onClick={() => handleCopy(m, '模型名称')}
                            style={{ height: 22, width: 22, padding: 0 }}
                          />
                        </Tooltip>
                      </Space>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div style={{ textAlign: 'center', padding: '12px 0' }}>
                <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 6 }}>
                  本地暂未安装任何模型
                </Text>
                <Button
                  size="small"
                  type="primary"
                  ghost
                  onClick={() => {
                    setOpen(false);
                    navigate('/ai/models');
                  }}
                  style={{ fontSize: 11 }}
                >
                  去模型市场下载推荐模型
                </Button>
              </div>
            )}
          </div>

          {/* 4. GPU 硬件与显存水位条 */}
          <div
            style={{
              background: 'var(--ds-surface)',
              padding: '9px 12px',
              borderRadius: 8,
              border: '1px solid var(--ds-border)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
              <Space size={4}>
                <ThunderboltOutlined style={{ color: 'var(--ds-warning)' }} />
                <Text strong>{vramData?.gpu_name || 'GPU 计算设备'}</Text>
              </Space>
              <Space size={4}>
                {vramData?.text && (
                  <Tag color={getLevelColor(vramData.level)} style={{ margin: 0, fontSize: 10, lineHeight: '18px' }}>
                    {vramData.text}
                  </Tag>
                )}
              </Space>
            </div>

            <Progress
              percent={vramPercent}
              strokeColor={getLevelColor(vramData?.level)}
              size="small"
              style={{ margin: '4px 0' }}
            />

            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, marginTop: 4 }}>
              <span>显存已用: <Text strong>{usedVram.toFixed(1)} GB</Text></span>
              <span>物理空闲: <Text strong style={{ color: 'var(--ds-success)' }}>{freeVram.toFixed(1)} GB</Text></span>
              <span style={{ color: 'var(--ds-text-tertiary)' }}>显存总量: {totalVram.toFixed(1)} GB</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 6, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
              <span>显存占用 {vramPercent.toFixed(0)}%</span>
              <span>{vramPercent >= 85 ? '显存紧张：可先卸载当前模型，或关闭其他 GPU 程序' : '显存水位正常'}</span>
            </div>

          </div>

          {/* 6. 显存驻留模型与释放 */}
          <div
            style={{
              background: activeResidentModel
                ? 'var(--ds-surface-hover)'
                : 'var(--ds-surface)',
              padding: '8px 12px',
              borderRadius: 8,
              border: activeResidentModel
                ? '1px solid var(--ds-warning)'
                : '1px solid var(--ds-border)',
            }}
          >
            {activeResidentModel ? (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <div>
                  <Space size={4}>
                    <Badge status="processing" />
                    <Text strong style={{ fontSize: 12 }}>{activeResidentModel}</Text>
                    <Tag color="cyan" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>正在驻留</Tag>
                  </Space>
                  <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
                    显存占用: {vramData?.model_vram_gb ? `${vramData.model_vram_gb.toFixed(1)} GB` : '计算中'}
                  </div>
                </div>
                <Popconfirm
                  title="释放显存"
                  description="卸载该驻留模型？写作再次提问时会自动秒级重新唤醒。"
                  onConfirm={() => handleUnloadModel(activeResidentModel)}
                  okText="释放显存"
                  cancelText="保留"
                >
                  <Button
                    danger
                    size="small"
                    icon={<PoweroffOutlined />}
                    loading={unloading}
                    style={{ fontSize: 11, height: 24, padding: '0 8px' }}
                  >
                    释放显存
                  </Button>
                </Popconfirm>
              </div>
            ) : (
              <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 11, textAlign: 'center', padding: '2px 0' }}>
                当前无常驻模型，显存处于空闲状态（写作调用时自动按需秒级载入）
              </div>
            )}
          </div>

          {/* 7. 离线故障排除与一键启动主按钮 */}
          {!isOnline && (
            <div
              style={{
                background: 'var(--ds-surface-hover)',
                border: '1px solid var(--ds-error)',
                padding: '10px 12px',
                borderRadius: 8,
                fontSize: 11,
                lineHeight: 1.6,
              }}
            >
              <div style={{ color: 'var(--ds-error)', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 4, marginBottom: 6 }}>
                <ExclamationCircleOutlined /> 本地模型暂未就绪
              </div>
              <Button
                type="primary"
                danger
                block
                icon={<PlayCircleOutlined />}
                loading={starting}
                onClick={handleStartService}
                style={{ marginBottom: 8, height: 28, fontSize: 12 }}
              >
                🚀 一键启动内置本地模型
              </Button>
              <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 11 }}>
                若本机尚未安装离线引擎，可点击上方「配置」直接使用云端模型，或前往模型配置查看离线引擎状态。
              </div>
            </div>
          )}

          {/* 8. 底层技术参数折叠（不打扰普通作者） */}
          <Collapse
            ghost
            size="small"
            items={[
              {
                key: 'details',
                label: <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>底层服务与存储路径</span>,
                children: (
                  <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', display: 'flex', flexDirection: 'column', gap: 4, padding: '2px 0' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <span>服务地址: <Text code style={{ fontSize: 10 }}>{ollamaData?.url || 'http://127.0.0.1:11434'}</Text></span>
                      <Button
                        type="text"
                        size="small"
                        icon={<CopyOutlined style={{ fontSize: 10 }} />}
                        onClick={() => handleCopy(ollamaData?.url || 'http://127.0.0.1:11434', '服务地址')}
                        style={{ height: 18, width: 18, padding: 0 }}
                      />
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <span>运行模式:</span>
                      <Tag style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                        {!isOnline
                          ? '未连接'
                          : ollamaData?.is_embedded
                            ? '内置托管'
                            : '外部本地服务'}
                      </Tag>
                    </div>
                    {ollamaData?.models_dir && (
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 280 }}>
                          模型路径: {ollamaData.models_dir}
                        </span>
                        <Button
                          type="text"
                          size="small"
                          icon={<CopyOutlined style={{ fontSize: 10 }} />}
                          onClick={() => handleCopy(ollamaData.models_dir || '', '存储路径')}
                          style={{ height: 18, width: 18, padding: 0 }}
                        />
                      </div>
                    )}
                    <div>显卡驱动: {vramData?.driver_version || 'N/A'}</div>
                  </div>
                ),
              },
            ]}
          />
        </div>
      </Spin>
    </div>
  );

  return (
    <Popover
      content={popoverContent}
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
