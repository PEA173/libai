import React, { useEffect, useState } from 'react';
import { Dropdown, Button, Modal, Tag, Tooltip, message, Space } from 'antd';
import {
  ThunderboltOutlined,
  CompassOutlined,
  FireOutlined,
  HeartOutlined,
  CheckCircleOutlined,
  InfoCircleOutlined,
} from '@ant-design/icons';
import { client } from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';
import { panelWidth } from '@/design-system/layout/panelBounds';

export interface PresetData {
  presetId: string;
  name: string;
  badge: string;
  targetPlatform: string;
  corePhilosophy?: string;
  openingGoldenRule: string;
  chapterPacingQuota: string;
  structureBlueprint: string[];
  microRules: Array<{
    ruleName: string;
    targetMetric: string;
    description: string;
    threshold: string;
  }>;
  systemPromptFragment: string;
}

const PRESET_ICONS: Record<string, React.ReactNode> = {
  qidian_master: <CompassOutlined style={{ color: 'var(--ds-info)' }} />,
  fanqie_burst: <ThunderboltOutlined style={{ color: 'var(--ds-warning)' }} />,
  jinjiang_emotion: <HeartOutlined style={{ color: 'var(--ds-success)' }} />,
  feilu_crush: <FireOutlined style={{ color: 'var(--ds-error)' }} />,
  salve_freedom: <CompassOutlined style={{ color: 'var(--ds-text-secondary)' }} />,
};

interface Props {
  novelId?: string | number;
  textColor?: string;
}

export const PlatformPresetDropdown: React.FC<Props> = ({ novelId, textColor }) => {
  const [activePresetId, setActivePresetId] = useState<string>(() => {
    return localStorage.getItem('lzh_active_platform_preset') || 'fanqie_burst';
  });
  const [presets, setPresets] = useState<PresetData[]>([]);
  const [detailModalOpen, setDetailModalOpen] = useState(false);
  const [currentPreset, setCurrentPreset] = useState<PresetData | null>(null);

  // 加载预设列表
  useEffect(() => {
    client
      .get('/creative/platform-presets')
      .then((res: any) => {
        const presetsData = res?.data?.presets || res?.data?.data?.presets || res?.presets;
        if (presetsData && Array.isArray(presetsData)) {
          const list: PresetData[] = presetsData;
          setPresets(list);
          const found = list.find((p) => p.presetId === activePresetId) || list[0];
          setCurrentPreset(found);
        }
      })
      .catch(() => {
        // 降级兜底
      });
  }, [activePresetId]);

  const handleSelectPreset = async (presetId: string) => {
    try {
      const res: any = await client.post('/creative/platform-presets/apply', {
        preset_id: presetId,
        novel_id: novelId,
      });
      if (res?.data?.data) {
        setActivePresetId(presetId);
        localStorage.setItem('lzh_active_platform_preset', presetId);
        const applied: PresetData = res.data.data;
        setCurrentPreset(applied);
        message.success(
          `已一键切换至【${applied.name}】：${applied.badge}。开篇准则与单章微观配额已注入 AI 写作管线！`
        );
      }
    } catch {
      message.warning('切换平台策略失败，请稍后重试');
    }
  };

  const menuItems = presets.map((p) => ({
    key: p.presetId,
    label: (
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', minWidth: 260, padding: '4px 0' }}>
        <Space size={8}>
          {PRESET_ICONS[p.presetId] || <CompassOutlined />}
          <span style={{ fontWeight: 600 }}>{p.name}</span>
          <Tag style={{ margin: 0, fontSize: 10 }}>{p.badge}</Tag>
        </Space>
        {activePresetId === p.presetId && (
          <CheckCircleOutlined style={{ color: 'var(--ds-success)', marginLeft: 8 }} />
        )}
      </div>
    ),
    onClick: () => handleSelectPreset(p.presetId),
  }));

  return (
    <>
      <Space size={4}>
        <Dropdown menu={{ items: menuItems }} trigger={['click', 'hover']} placement="bottomLeft">
          <Button
            size="small"
            type="text"
            style={{
              color: textColor || 'var(--ds-text-primary)',
              display: 'flex',
              alignItems: 'center',
              gap: 4,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-bg-subtle)',
              borderRadius: 6,
              padding: '0 8px',
              fontSize: 12,
            }}
          >
            {PRESET_ICONS[activePresetId] || <CompassOutlined />}
            <span>{currentPreset?.name || '平台微观节奏'}</span>
          </Button>
        </Dropdown>

        <Tooltip title="查看当前平台微观爽点配额与开篇准则">
          <Button
            type="text"
            size="small"
            icon={<InfoCircleOutlined />}
            onClick={() => setDetailModalOpen(true)}
            style={{ color: 'var(--ds-text-secondary)', padding: 0, width: 22 }}
          />
        </Tooltip>
      </Space>

      {/* 平台微观策略蓝图弹窗 */}
      <Modal
        open={detailModalOpen}
        onCancel={() => setDetailModalOpen(false)}
        footer={null}
        width={panelWidth(680)}
        style={{ zIndex: DS_Z.modal }}
        title={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {PRESET_ICONS[activePresetId]}
            <span>{currentPreset?.name} · 微观节奏与爽点配额说明</span>
            <Tag color="cyan">不足 2 闭环</Tag>
          </div>
        }
      >
        {currentPreset && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14, paddingTop: 6 }}>
            {/* 核心商业逻辑 */}
            <div style={{ background: 'var(--ds-bg-subtle)', padding: '10px 14px', borderRadius: 6, fontSize: 12.5 }}>
              <strong style={{ color: 'var(--ds-text-primary)' }}>核心阅读机制：</strong>
              <span style={{ color: 'var(--ds-text-secondary)', marginLeft: 6 }}>{currentPreset.corePhilosophy}</span>
            </div>

            {/* 黄金开篇准则 */}
            <div style={{
              background: 'var(--ds-warning-soft)',
              padding: '10px 14px',
              borderRadius: 6,
              border: '1px solid var(--ds-warning-border)',
              fontSize: 12.5,
            }}>
              <strong style={{ color: 'var(--ds-warning)' }}>黄金开篇准则（前 3000 字）：</strong>
              <div style={{ color: 'var(--ds-text-primary)', marginTop: 4, lineHeight: 1.6 }}>
                {currentPreset.openingGoldenRule}
              </div>
            </div>

            {/* 单章爽点配额 */}
            <div style={{
              background: 'var(--ds-surface-secondary)',
              padding: '10px 14px',
              borderRadius: 6,
              fontSize: 12.5,
            }}>
              <strong style={{ color: 'var(--ds-accent)' }}>单章微观爽点与情绪配额：</strong>
              <div style={{ color: 'var(--ds-text-secondary)', marginTop: 4, lineHeight: 1.6 }}>
                {currentPreset.chapterPacingQuota}
              </div>
            </div>

            {/* 前 3~5 章节奏蓝图 */}
            {currentPreset.structureBlueprint && currentPreset.structureBlueprint.length > 0 && (
              <div>
                <div style={{ fontSize: 13, fontWeight: 700, color: 'var(--ds-text-primary)', marginBottom: 6 }}>
                  推荐章节节奏蓝图：
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {currentPreset.structureBlueprint.map((step, idx) => (
                    <div
                      key={idx}
                      style={{
                        padding: '6px 10px',
                        background: 'var(--ds-card-bg)',
                        border: '1px solid var(--ds-border)',
                        borderRadius: 6,
                        fontSize: 12,
                        color: 'var(--ds-text-secondary)',
                      }}
                    >
                      {step}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* System Prompt 注入内容透视 */}
            <div style={{
              padding: '10px 14px',
              background: 'var(--ds-bg-subtle)',
              borderRadius: 6,
              border: '1px dashed var(--ds-border)',
              fontSize: 11.5,
              color: 'var(--ds-text-muted)',
            }}>
              <div style={{ fontWeight: 600, marginBottom: 4, color: 'var(--ds-text-secondary)' }}>
                🤖 AI 创作管线 System Prompt 实时注入片段：
              </div>
              <pre style={{ margin: 0, whiteSpace: 'pre-wrap', fontFamily: 'monospace' }}>
                {currentPreset.systemPromptFragment}
              </pre>
            </div>
          </div>
        )}
      </Modal>
    </>
  );
};
