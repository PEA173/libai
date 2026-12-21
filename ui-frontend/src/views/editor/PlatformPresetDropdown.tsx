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
import { client, unwrapData } from '@/api/client';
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
  // 按作品存（此前全局一个 key，所有书共用、互相串）；真源是后端
  // novel_platform_presets 表，localStorage 只作本机缓存。
  const storageKey = novelId ? `lzh_platform_preset_${novelId}` : '';
  const [activePresetId, setActivePresetId] = useState<string>(() => {
    return (storageKey && localStorage.getItem(storageKey)) || '';
  });
  const [presets, setPresets] = useState<PresetData[]>([]);
  // 列表加载状态：失败时菜单里明示+重试，不许菜单变空不解释
  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [reloadTick, setReloadTick] = useState(0);
  const [detailModalOpen, setDetailModalOpen] = useState(false);
  const [currentPreset, setCurrentPreset] = useState<PresetData | null>(null);
  // 详情可达（P0）：未选平台也能先看任意预设详情再决定，详情钮常驻可达
  const [detailPreset, setDetailPreset] = useState<PresetData | null>(null);
  const shownPreset = detailPreset || currentPreset;

  // 加载预设列表 + 本书当前生效预设（后端真源；未设置就明说未设置，
  // 不拿番茄默认冒充已注入）
  useEffect(() => {
    let cancelled = false;
    setLoadState('loading');
    client
      .get('/creative/platform-presets')
      .then(async (res: any) => {
        // client 拦截器已解包一层：res 是 {code,message,data}，负载在 res.data。
        // 此前多读一层 data.data，apply 成功也读不到 persisted，误报「未落库」。
        const presetsData = unwrapData<any>(res)?.presets;
        if (cancelled) return;
        if (!presetsData || !Array.isArray(presetsData)) {
          // 回包形状不对也算加载失败，明示可重试，不静默变空菜单
          setLoadState('error');
          return;
        }
        const list: PresetData[] = presetsData;
        setPresets(list);
        let activeId = '';
        if (novelId) {
          try {
            const act: any = await client.get('/creative/platform-presets/active', {
              params: { novel_id: String(novelId) },
            });
            activeId = unwrapData<any>(act)?.presetId || '';
          } catch {
            // 本书当前平台读不到：不能按「未设置」冒充，明示失败可重试
            if (!cancelled) setLoadState('error');
            return;
          }
        }
        if (cancelled) return;
        setActivePresetId(activeId);
        setCurrentPreset(list.find((p) => p.presetId === activeId) || null);
        if (storageKey) {
          if (activeId) localStorage.setItem(storageKey, activeId);
          else localStorage.removeItem(storageKey);
        }
        setLoadState('ready');
      })
      .catch(() => { if (!cancelled) setLoadState('error'); });
    return () => { cancelled = true; };
  }, [novelId, storageKey, reloadTick]);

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
      const applied = unwrapData<PresetData & { persisted?: boolean }>(res);
      if (applied?.persisted) {
        setActivePresetId(presetId);
        if (storageKey) localStorage.setItem(storageKey, presetId);
        setCurrentPreset(applied);
        setDetailPreset(applied);
        message.success(
          `本书已切换至【${applied.name}】，开篇准则与单章配额将随本书的 AI 写作注入`
        );
      } else {
        message.warning(res?.message || '切换未落库，未生效');
      }
    } catch {
      message.warning('切换平台策略失败，未生效');
    }
  };

  const retryLoad = () => setReloadTick((t) => t + 1);
  const statusMenuItems = loadState === 'ready' && presets.length > 0 ? [] : [
    loadState === 'loading' && presets.length === 0
      ? { key: '__loading', disabled: true, label: <span style={{ fontSize: 12 }}>平台列表加载中…</span> }
      : {
          key: '__error',
          label: (
            <span style={{ fontSize: 12, color: 'var(--ds-error)' }}>
              平台列表加载失败，点这里重试
            </span>
          ),
          onClick: retryLoad,
        },
  ];
  const menuItems = [...statusMenuItems, ...presets.map((p) => ({
    key: p.presetId,
    label: (
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', minWidth: 260, padding: '4px 0' }}>
        <Space size={8}>
          {PRESET_ICONS[p.presetId] || <CompassOutlined />}
          <span style={{ fontWeight: 600 }}>{p.name}</span>
          <Tag style={{ margin: 0, fontSize: 10 }}>{p.badge}</Tag>
        </Space>
        <Space size={4}>
          <Button
            type="link"
            size="small"
            aria-label={`查看${p.name}详情`}
            onClick={(e) => {
              e.stopPropagation();
              setDetailPreset(p);
              setDetailModalOpen(true);
            }}
          >
            详情
          </Button>
          {activePresetId === p.presetId && (
            <CheckCircleOutlined style={{ color: 'var(--ds-success)' }} />
          )}
        </Space>
      </div>
    ),
    onClick: () => handleSelectPreset(p.presetId),
  }))];

  return (
    <>
      <Space size={4}>
        {/* D线视觉修复：hover 触发+Tooltip 双浮层会盖住预设菜单前两行，只留 click、按钮文案自明 */}
        <Dropdown menu={{ items: menuItems }} trigger={['click']} placement="bottomLeft">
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
              {currentPreset?.name || (loadState === 'error' ? '平台加载失败 · 点重试' : loadState === 'loading' ? '平台加载中…' : '平台未设 · 点选')}
            </span>
          </Button>
        </Dropdown>

        {(
        <Tooltip placement="top" mouseEnterDelay={0.45} styles={{ root: { maxWidth: 280 }, container: { padding: '6px 10px', fontSize: 12, lineHeight: 1.5 } }} title={currentPreset ? '查看平台准则与开篇要求' : '先看平台准则，再选目标平台'}>
          <Button
            type="text"
            size="small"
            aria-label="查看平台预设详情"
            icon={<InfoCircleOutlined />}
            onClick={() => { setDetailPreset(null); setDetailModalOpen(true); }}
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
            {PRESET_ICONS[shownPreset?.presetId || '']}
            <span>{shownPreset ? `${shownPreset.name} · 微观节奏与爽点配额说明` : '选择本书目标平台'}</span>
            <Tag color="cyan">不足 2 闭环</Tag>
          </div>
        }
      >
        {!shownPreset && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10, paddingTop: 6 }}>
            <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', lineHeight: 1.7 }}>
              本书还没选目标平台，平台节奏/爽点准则尚未注入生成与审稿。先看详情对比，再选一个；
              选定后按本书落库，切换作品互不影响。
            </div>
            {presets.map((p) => (
              <div key={p.presetId} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <Space size={8}>
                  {PRESET_ICONS[p.presetId] || <CompassOutlined />}
                  <span style={{ fontWeight: 600 }}>{p.name}</span>
                  <Tag style={{ margin: 0, fontSize: 10 }}>{p.badge}</Tag>
                </Space>
                <Space size={4}>
                  <Button size="small" onClick={() => setDetailPreset(p)}>看详情</Button>
                  <Button size="small" type="primary" onClick={() => handleSelectPreset(p.presetId)}>
                    选为本书平台
                  </Button>
                </Space>
              </div>
            ))}
            {presets.length === 0 && (
              <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', display: 'flex', alignItems: 'center', gap: 8 }}>
                <span>
                  {loadState === 'loading'
                    ? '平台预设列表加载中…'
                    : '平台预设列表加载失败，未选平台时生成与审稿不带平台准则。'}
                </span>
                {loadState === 'error' && (
                  <Button size="small" onClick={retryLoad}>重试加载</Button>
                )}
              </div>
            )}
          </div>
        )}
        {shownPreset && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14, paddingTop: 6 }}>
            {/* 核心商业逻辑 */}
            <div style={{ background: 'var(--ds-bg-subtle)', padding: '10px 14px', borderRadius: 6, fontSize: 12.5 }}>
              <strong style={{ color: 'var(--ds-text-primary)' }}>核心阅读机制：</strong>
              <span style={{ color: 'var(--ds-text-secondary)', marginLeft: 6 }}>{shownPreset.corePhilosophy}</span>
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
                {shownPreset.openingGoldenRule}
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
                {shownPreset.chapterPacingQuota}
              </div>
            </div>

            {/* 前 3~5 章节奏蓝图 */}
            {shownPreset.structureBlueprint && shownPreset.structureBlueprint.length > 0 && (
              <div>
                <div style={{ fontSize: 13, fontWeight: 700, color: 'var(--ds-text-primary)', marginBottom: 6 }}>
                  推荐章节节奏蓝图：
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {shownPreset.structureBlueprint.map((step, idx) => (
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
                {shownPreset.systemPromptFragment}
              </pre>
            </div>
            <Space>
              {activePresetId === shownPreset.presetId ? (
                <Tag color="success">本书当前平台</Tag>
              ) : (
                <Button type="primary" onClick={() => handleSelectPreset(shownPreset.presetId)}>
                  选为本书平台
                </Button>
              )}
              {!currentPreset && (
                <Button onClick={() => setDetailPreset(null)}>返回平台列表</Button>
              )}
            </Space>
          </div>
        )}
      </Modal>
    </>
  );
};
