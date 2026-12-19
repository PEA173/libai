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
  /** 工具栏紧凑态：未设置时警示色短标签常驻可见，不藏菜单底；隐藏详情钮 */
  compact?: boolean;
}

export const PlatformPresetDropdown: React.FC<Props> = ({ novelId, textColor, compact }) => {
  // 按作品存（此前全局一个 key，所有书共用、互相串）；真源是后端
  // novel_platform_presets 表，localStorage 只作本机缓存。
  const storageKey = novelId ? `lzh_platform_preset_${novelId}` : '';
  const [activePresetId, setActivePresetId] = useState<string>(() => {
    return (storageKey && localStorage.getItem(storageKey)) || '';
  });
  const [presets, setPresets] = useState<PresetData[]>([]);
  const [detailModalOpen, setDetailModalOpen] = useState(false);
  const [currentPreset, setCurrentPreset] = useState<PresetData | null>(null);

  // 加载预设列表 + 本书当前生效预设（后端真源；未设置就明说未设置，
  // 不拿番茄默认冒充已注入）
  useEffect(() => {
    let cancelled = false;
    client
      .get('/creative/platform-presets')
      .then(async (res: any) => {
        const presetsData = res?.data?.presets || res?.data?.data?.presets || res?.presets;
        if (!presetsData || !Array.isArray(presetsData) || cancelled) return;
        const list: PresetData[] = presetsData;
        setPresets(list);
        let activeId = '';
        if (novelId) {
          try {
            const act: any = await client.get('/creative/platform-presets/active', {
              params: { novel_id: String(novelId) },
            });
            activeId = act?.data?.data?.presetId || act?.data?.presetId || '';
          } catch { /* 读不到按未设置处理，不冒充 */ }
        }
        if (cancelled) return;
        setActivePresetId(activeId);
        setCurrentPreset(list.find((p) => p.presetId === activeId) || null);
        if (storageKey) {
          if (activeId) localStorage.setItem(storageKey, activeId);
          else localStorage.removeItem(storageKey);
        }
      })
      .catch(() => { /* 列表读不到时按钮保持未设置态 */ });
    return () => { cancelled = true; };
  }, [novelId, storageKey]);

  const handleSelectPreset = async (presetId: string) => {
    if (!novelId) {
      message.warning('当前没有打开的作品，平台预设无处落库，未切换');
      return;
    }
    try {
      const res: any = await client.post('/creative/platform-presets/apply', {
        preset_id: presetId,
        novel_id: novelId,
      });
      const applied: PresetData & { persisted?: boolean } = res?.data?.data;
      if (applied?.persisted) {
        setActivePresetId(presetId);
        if (storageKey) localStorage.setItem(storageKey, presetId);
        setCurrentPreset(applied);
        message.success(
          `本书已切换至【${applied.name}】，开篇准则与单章配额将随本书的 AI 写作注入`
        );
      } else {
        message.warning(res?.data?.message || '切换未落库，未生效');
      }
    } catch {
      message.warning('切换平台策略失败，未生效');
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
          <Tooltip title="平台预设：选目标平台，节奏/爽点准则随之注入生成与审稿">
          <Button
            size="small"
            type="text"
            aria-label={currentPreset ? `平台预设：${currentPreset.name}` : '平台预设：未设置'}
            style={{
              color: textColor || 'var(--ds-text-primary)',
              display: 'flex',
              alignItems: 'center',
              gap: 4,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-bg-subtle)',
              borderRadius: 6,
              padding: '0 6px',
              fontSize: 12,
            }}
          >
            {PRESET_ICONS[activePresetId] || <CompassOutlined />}
            <span style={!currentPreset ? { color: 'var(--ds-warning)', fontWeight: 600 } : undefined}>
              {currentPreset?.name || (compact ? '平台未设' : '平台预设未设置')}
            </span>
          </Button>
          </Tooltip>
        </Dropdown>

        {!compact && currentPreset && (
        <Tooltip title="查看当前平台微观爽点配额与开篇准则">
          <Button
            type="text"
            size="small"
            aria-label="查看当前平台微观爽点配额与开篇准则"
            icon={<InfoCircleOutlined />}
            onClick={() => setDetailModalOpen(true)}
            style={{ color: 'var(--ds-text-secondary)', padding: 0, width: 22 }}
          />
        </Tooltip>
        )}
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
                本书 AI 写作时注入的准则片段（选定后按作品落库）：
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
