import React, { useState, useEffect } from 'react';
import {
  Modal,
  Button,
  Tag,
  Space,
  Spin,
  Select,
  Progress,
  message,
} from 'antd';
import {
  ThunderboltOutlined,
  ReloadOutlined,
  CheckCircleOutlined,
  WarningOutlined,
  CloseCircleOutlined,
  RocketOutlined,
  DesktopOutlined,
  DatabaseOutlined,
} from '@ant-design/icons';
import { client } from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';
import { panelWidth } from '@/design-system/layout/panelBounds';

export interface VRAMBudgeterModalProps {
  open: boolean;
  onClose: () => void;
  onSelectPreset?: (modelTag: string) => void;
}

export const VRAMBudgeterModal: React.FC<VRAMBudgeterModalProps> = ({
  open,
  onClose,
  onSelectPreset,
}) => {
  const [loading, setLoading] = useState(false);
  const [wizardData, setWizardData] = useState<any>(null);

  // 模拟器状态
  const [modelSizeB, setModelSizeB] = useState<number>(7.0);
  const [quantization, setQuantization] = useState<string>('Q4_K_M');
  const [contextLength, setContextLength] = useState<number>(4096);
  const [budgetResult, setBudgetResult] = useState<any>(null);
  const [selectedPreset, setSelectedPreset] = useState<string>('');

  const fetchWizard = async () => {
    setLoading(true);
    try {
      const res: any = await client.get('/ollama/hardware-wizard');
      const wizardPayload = res?.data?.data ?? res?.data;
      if ((res?.code === 0 || res?.data?.code === 0) && wizardPayload) {
        setWizardData(wizardPayload);
      }
    } catch (err) {
      console.error('[VRAMBudgeterModal] 硬件向导获取失败:', err);
      message.error('获取硬件向导失败，请重试');
    } finally {
      setLoading(false);
    }
  };

  const calculateBudget = async () => {
    try {
      const res: any = await client.post('/ollama/vram-budget', {
        model_size_b: modelSizeB,
        quantization: quantization,
        context_length: contextLength,
      });
      const budgetPayload = res?.data?.data ?? res?.data;
      if ((res?.code === 0 || res?.data?.code === 0) && budgetPayload) {
        setBudgetResult(budgetPayload);
      }
    } catch (err) {
      console.error('[VRAMBudgeterModal] 显存预算计算失败:', err);
    }
  };

  useEffect(() => {
    if (open) {
      fetchWizard();
      calculateBudget();
    }
  }, [open]);

  useEffect(() => {
    if (open) {
      calculateBudget();
    }
  }, [modelSizeB, quantization, contextLength]);

  const hw = wizardData?.hardware || budgetResult?.hardware;
  const isSafe = budgetResult?.status === 'safe' || budgetResult?.status === 'safe_cpu';
  const isWarning = budgetResult?.status === 'warning';

  return (
    <Modal
      title={
        <Space>
          <ThunderboltOutlined style={{ color: 'var(--ds-primary)' }} />
          <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            本地私有模型显存预算器与开箱向导
          </span>
          <Tag color="blue">防爆显存 OOM 护航</Tag>
        </Space>
      }
      open={open}
      onCancel={onClose}
      footer={[
        <Button key="close" onClick={onClose}>
          关闭
        </Button>,
        <Button
          key="refresh"
          icon={<ReloadOutlined />}
          loading={loading}
          onClick={fetchWizard}
        >
          重新检测硬件
        </Button>,
      ]}
      width={panelWidth(780)}
      zIndex={DS_Z.modal}
      styles={{
        body: {
          backgroundColor: 'var(--ds-bg-container)',
          maxHeight: '75vh',
          overflowY: 'auto',
          padding: '16px 20px',
        },
      }}
    >
      {loading && !wizardData ? (
        <div style={{ textAlign: 'center', padding: '40px 0' }}>
          <Spin size="large" />
          <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
            正在深度探测物理显存、CUDA驱动与系统内存...
          </div>
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {/* 硬件体检看板 */}
          <div
            style={{
              padding: '12px 16px',
              borderRadius: 8,
              backgroundColor: 'var(--ds-bg-elevated)',
              border: '1px solid var(--ds-border-subtle)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}
          >
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <DesktopOutlined style={{ color: 'var(--ds-primary)', fontSize: 16 }} />
                <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
                  {hw?.gpu_name || '物理硬件探测中...'}
                </span>
                <Tag color={hw?.gpu_detected ? 'success' : 'default'}>
                  {hw?.gpu_detected ? '独立显卡在线' : 'CPU / 核显模式'}
                </Tag>
              </div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 4 }}>
                总显存: {hw?.total_vram_gb || 0} GB | 当前空闲显存: {hw?.free_vram_gb || 0} GB | 物理内存: {hw?.system_ram_gb || 0} GB
              </div>
            </div>
            <div style={{ textAlign: 'right' }}>
              <Tag color="cyan">
                建议保留显存: 1.2 GB
              </Tag>
            </div>
          </div>

          {/* 3 档开箱即用推荐方案 */}
          <div>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: 'var(--ds-text-primary)', display: 'flex', alignItems: 'center', gap: 6 }}>
              <RocketOutlined style={{ color: 'var(--ds-primary)' }} />
              当前硬件黄金开箱配置（点击只改下方模拟器参数，不下载、不切换模型）
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12 }}>
              {wizardData?.presets?.map((p: any) => (
                <div
                  key={p.tier}
                  onClick={() => {
                    setModelSizeB(p.model_size_b);
                    setQuantization(p.quant);
                    setContextLength(p.ctx);
                    setSelectedPreset(p.model_tag);
                  }}
                  style={{
                    padding: '12px 14px',
                    borderRadius: 8,
                    backgroundColor: 'var(--ds-bg-elevated)',
                    border: selectedPreset === p.model_tag
                      ? '1px solid var(--ds-primary)'
                      : '1px solid var(--ds-border-subtle)',
                    cursor: 'pointer',
                    transition: 'all 0.2s',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>
                      {p.title}
                    </span>
                    <Tag color={p.tier === 'balance' ? 'blue' : p.tier === 'speed' ? 'green' : 'purple'}>
                      {p.mode}
                    </Tag>
                  </div>
                  <div style={{ fontSize: 12, fontWeight: 500, marginTop: 4, color: 'var(--ds-primary)' }}>
                    {p.model_tag}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 4, height: 32, overflow: 'hidden' }}>
                    {p.desc}
                  </div>
                  <div style={{ marginTop: 8, fontSize: 11, color: 'var(--ds-text-secondary)', display: 'flex', justifyContent: 'space-between' }}>
                    <span>需显存: {p.vram_req_gb}GB</span>
                    <span>CTX: {p.ctx}</span>
                  </div>
                  {selectedPreset === p.model_tag && (
                    <Button
                      size="small"
                      type="primary"
                      style={{ marginTop: 8, width: '100%' }}
                      onClick={(e) => { e.stopPropagation(); onSelectPreset?.(p.model_tag); }}
                    >
                      就用这个，去下载/启用
                    </Button>
                  )}
                </div>
              ))}
            </div>
          </div>

          {/* 交互式显存预算模拟器 */}
          <div
            style={{
              padding: '16px',
              borderRadius: 8,
              backgroundColor: 'var(--ds-bg-elevated)',
              border: '1px solid var(--ds-border-subtle)',
            }}
          >
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 12, color: 'var(--ds-text-primary)', display: 'flex', alignItems: 'center', gap: 6 }}>
              <DatabaseOutlined style={{ color: 'var(--ds-primary)' }} />
              自定义显存精算与防爆模拟器
            </div>

            {/* 参数调节行 */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 16 }}>
              <div>
                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4 }}>
                  模型参数规模 (B)
                </div>
                <Select
                  value={modelSizeB}
                  onChange={(v) => setModelSizeB(v)}
                  style={{ width: '100%' }}
                  options={[
                    { value: 1.5, label: '1.5B (轻量微型)' },
                    { value: 3.0, label: '3.0B (端侧极速)' },
                    { value: 7.0, label: '7.0B (创作主力)' },
                    { value: 8.0, label: '8.0B (Llama3/Qwen)' },
                    { value: 14.0, label: '14.0B (高智商大纲)' },
                    { value: 32.0, label: '32.0B (旗舰文学级)' },
                    { value: 70.0, label: '70.0B (超大模型)' },
                  ]}
                />
              </div>

              <div>
                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4 }}>
                  量化位宽等级 (Quant)
                </div>
                <Select
                  value={quantization}
                  onChange={(v) => setQuantization(v)}
                  style={{ width: '100%' }}
                  options={[
                    { value: 'Q3_K_M', label: 'Q3_K_M (3.5 bit 极限压缩)' },
                    { value: 'Q4_K_M', label: 'Q4_K_M (4.5 bit 黄金平衡)' },
                    { value: 'Q5_K_M', label: 'Q5_K_M (5.5 bit 高画质)' },
                    { value: 'Q8_0', label: 'Q8_0 (8.5 bit 接近无损)' },
                    { value: 'FP16', label: 'FP16 (16.0 bit 满血全精)' },
                  ]}
                />
              </div>

              <div>
                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4 }}>
                  目标上下文窗口 (Context)
                </div>
                <Select
                  value={contextLength}
                  onChange={(v) => setContextLength(v)}
                  style={{ width: '100%' }}
                  options={[
                    { value: 2048, label: '2048 tokens (短章快速)' },
                    { value: 4096, label: '4096 tokens (标准章节)' },
                    { value: 8192, label: '8192 tokens (长文连载)' },
                    { value: 16384, label: '16384 tokens (超长篇连贯)' },
                    { value: 32768, label: '32768 tokens (全卷大上下文)' },
                  ]}
                />
              </div>
            </div>

            {/* 预算精算结果卡片 */}
            {budgetResult && (
              <div style={{ marginTop: 16 }}>
                <div
                  style={{
                    padding: '12px 14px',
                    borderRadius: 6,
                    backgroundColor: 'var(--ds-bg-layout)',
                    border: '1px solid var(--ds-border-subtle)',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <Space>
                      {isSafe ? (
                        <CheckCircleOutlined style={{ color: 'var(--ds-success)' }} />
                      ) : isWarning ? (
                        <WarningOutlined style={{ color: 'var(--ds-warning)' }} />
                      ) : (
                        <CloseCircleOutlined style={{ color: 'var(--ds-error)' }} />
                      )}
                      <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>
                        总显存预算：{budgetResult.total_required_gb} GB
                      </span>
                      <Tag color={isSafe ? 'green' : isWarning ? 'orange' : 'red'}>
                        {isSafe ? '安全运行' : isWarning ? '显存临界' : '可能 OOM 爆显存'}
                      </Tag>
                    </Space>
                    <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                      推荐显卡分层: {budgetResult.recommended_gpu_layers} / {budgetResult.total_layers} 层
                    </div>
                  </div>

                  {/* 显存水槽条 */}
                  <div style={{ marginTop: 8 }}>
                    <Progress
                      percent={Math.min(100, Math.round((budgetResult.total_required_gb / Math.max(1, hw?.total_vram_gb || 8)) * 100))}
                      status={isSafe ? 'success' : isWarning ? 'normal' : 'exception'}
                      format={() => `${budgetResult.total_required_gb}GB / ${hw?.total_vram_gb || 0}GB`}
                    />
                  </div>

                  {/* 细分构成 */}
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 4 }}>
                    <span>权重显存: {budgetResult.weights_memory_gb}GB</span>
                    <span>KV Cache: {budgetResult.kv_cache_memory_gb}GB</span>
                    <span>CUDA开销: {budgetResult.cuda_runtime_gb}GB</span>
                    <span>安全余量: {budgetResult.safety_margin_gb}GB</span>
                    <span>安全CTX上限: {budgetResult.safe_context_limit}</span>
                  </div>

                  {/* 说明警告文案 */}
                  <div style={{ marginTop: 8, fontSize: 12, color: isSafe ? 'var(--ds-text-secondary)' : isWarning ? 'var(--ds-warning)' : 'var(--ds-error)' }}>
                    {budgetResult.summary}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
};
