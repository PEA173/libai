/**
 * G-004 7维初始化向导 — 数据驱动 Wizard
 * 7维: audience, genre, storyType, length, tone, pitfall, timeEra
 * 复用现有 IncubationWorkspace Stepper 思想，无第二套 State/Persistence
 */
import { useState, useMemo } from 'react';
import { Modal, Steps, Button, Radio, Tag, Typography, Space, Divider, message } from 'antd';
import { INIT_DIMENSIONS, getDefaultSelections, getEstimatedChapters, type NovelInitSelections } from '../data/novelInitConfig';

const { Text, Title } = Typography;

interface NovelInitWizardProps {
  open: boolean;
  onClose: () => void;
  onConfirm: (selections: NovelInitSelections, novelTitle: string) => Promise<void>;
  initialTitle?: string;
}

export default function NovelInitWizard({ open, onClose, onConfirm, initialTitle = '' }: NovelInitWizardProps) {
  const [currentStep, setCurrentStep] = useState(0);
  const [selections, setSelections] = useState<NovelInitSelections>(getDefaultSelections());
  const [novelTitle, setNovelTitle] = useState(initialTitle);
  const [creating, setCreating] = useState(false);
  // P1-002 极简模式
  const [isMinimal, setIsMinimal] = useState(false);

  const currentDim = INIT_DIMENSIONS[currentStep];
  const isLastStep = currentStep === INIT_DIMENSIONS.length - 1;
  const isReview = currentStep === INIT_DIMENSIONS.length; // 额外 Review 步

  const handleSelect = (value: string) => {
    if (!currentDim) return;
    setSelections(prev => ({ ...prev, [currentDim.id]: value }));
  };

  const handleNext = () => {
    if (currentDim?.required && !selections[currentDim.id]) {
      message.warning(`请选择${currentDim.label}`);
      return;
    }
    if (isLastStep) {
      setCurrentStep(prev => prev + 1); // 进入 Review
    } else {
      setCurrentStep(prev => prev + 1);
    }
  };

  const handleBack = () => {
    setCurrentStep(prev => Math.max(0, prev - 1));
  };

  const handleCreate = async () => {
    if (!novelTitle.trim()) {
      message.warning('请输入作品标题');
      return;
    }
    setCreating(true);
    try {
      // P1-002 极简模式通过 selections 透传 (需上层处理 mode)
      (selections as any)._minimal = isMinimal;
      await onConfirm(selections, novelTitle.trim());
      message.success(`作品「${novelTitle}」创建成功${isMinimal ? ' (极简)' : ''}`);
      setCurrentStep(0);
      setSelections(getDefaultSelections());
      setNovelTitle('');
      setIsMinimal(false);
      onClose();
    } catch (e: any) {
      message.error(e?.message || '创建失败');
    } finally {
      setCreating(false);
    }
  };

  const handleCancel = () => {
    setCurrentStep(0);
    setSelections(getDefaultSelections());
    setNovelTitle(initialTitle);
    onClose();
  };

  const estimatedChapters = useMemo(() => getEstimatedChapters(selections.length), [selections.length]);

  return (
    <Modal
      open={open}
      onCancel={handleCancel}
      footer={null}
      width="min(640px, 92vw)"
      title="初始化向导 · 7维配置"
      destroyOnClose
    >
      <div style={{ marginBottom: 12, display: 'flex', alignItems: 'center', gap: 8, background: isMinimal ? 'var(--ds-success-50, var(--ds-bg-layout))' : 'transparent', padding: isMinimal ? '6px 10px' : 0, borderRadius: 6, border: isMinimal ? '1px solid var(--ds-success-200, var(--ds-border))' : '1px solid transparent' }}>
        <input type="checkbox" checked={isMinimal} onChange={e => setIsMinimal(e.target.checked)} id="minimal-toggle" />
        <label htmlFor="minimal-toggle" style={{ fontSize: 12, cursor: 'pointer' }}>极简模式 (仅创建人物库/世界观/首章 3件套, 跳过7维, 适合快速开写)</label>
      </div>
      <Steps
        current={Math.min(currentStep, INIT_DIMENSIONS.length - 1)}
        size="small"
        style={{ marginBottom: 20 }}
        items={INIT_DIMENSIONS.map(d => ({ title: d.label }))}
      />

      {!isReview ? (
        <>
          <div style={{ minHeight: 220 }}>
            <Title level={5} style={{ marginBottom: 4 }}>{currentDim.label}</Title>
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 12 }}>{currentDim.description} {currentDim.required ? '· 必选' : '· 可选'}</Text>
            <Radio.Group
              value={selections[currentDim.id]}
              onChange={e => handleSelect(e.target.value)}
              style={{ width: '100%' }}
            >
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                {currentDim.options.map(opt => (
                  <Radio.Button key={opt || 'empty'} value={opt} style={{ marginBottom: 4 }}>
                    {opt || '不选'}
                  </Radio.Button>
                ))}
                {!currentDim.required && !currentDim.options.includes('') && (
                  <Radio.Button value="">不选</Radio.Button>
                )}
              </div>
            </Radio.Group>
            {currentDim.id === 'length' && (
              <Text type="secondary" style={{ fontSize: 12, marginTop: 8, display: 'block' }}>
                预估章节: {estimatedChapters === 0 ? '无限制' : `${estimatedChapters}章`}
              </Text>
            )}
          </div>
          <Divider style={{ margin: '16px 0' }} />
          <div style={{ display: 'flex', justifyContent: 'space-between' }}>
            <Button onClick={handleCancel}>取消</Button>
            <Space>
              {currentStep > 0 && <Button onClick={handleBack}>上一步</Button>}
              <Button type="primary" onClick={handleNext}>
                {isLastStep ? '去预览' : '下一步'}
              </Button>
            </Space>
          </div>
        </>
      ) : (
        <>
          <div style={{ minHeight: 220 }}>
            <Title level={5}>预览确认</Title>
            <div style={{ marginBottom: 12 }}>
              <Text strong>作品标题: </Text>
              <input
                value={novelTitle}
                onChange={e => setNovelTitle(e.target.value)}
                placeholder="输入作品标题"
                style={{ width: '100%', padding: '6px 10px', borderRadius: 6, border: '1px solid var(--ds-border)', marginTop: 6 }}
              />
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {INIT_DIMENSIONS.map(dim => (
                <div key={dim.id} style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 10px', background: 'var(--ds-bg-layout)', borderRadius: 6 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>{dim.label}:</Text>
                  <Tag color={selections[dim.id] ? 'blue' : 'default'}>{selections[dim.id] || '未选'}</Tag>
                </div>
              ))}
              <div style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 10px', background: 'var(--ds-brand-50, var(--ds-bg-layout))', borderRadius: 6 }}>
                <Text strong style={{ fontSize: 12 }}>预估章节:</Text>
                <Tag color="purple">{estimatedChapters === 0 ? '无限制' : `${estimatedChapters}章`}</Tag>
              </div>
            </div>
          </div>
          <Divider style={{ margin: '16px 0' }} />
          <div style={{ display: 'flex', justifyContent: 'space-between' }}>
            <Button onClick={handleCancel}>取消</Button>
            <Space>
              <Button onClick={handleBack}>上一步</Button>
              <Button type="primary" loading={creating} onClick={handleCreate}>确认创建</Button>
            </Space>
          </div>
        </>
      )}
    </Modal>
  );
}
