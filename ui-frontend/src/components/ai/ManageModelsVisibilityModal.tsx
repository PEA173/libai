/**
 * ManageModelsVisibilityModal.tsx
 * 轻量「管理模型」弹窗：按供应商折叠展示所有已添加模型，支持整家开关、单模型开关、搜索过滤，
 * 以及右上角「+ 连接提供商」直达完整提供商连接弹窗（ModelManagerModal）。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import React, { useEffect, useMemo, useState } from 'react';
import { Button, Input, Modal, Switch } from 'antd';
import {
  DownOutlined,
  PlusOutlined,
  RightOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { useSettingsStore, type ModelConfig } from '@/stores/useSettingsStore';
import { ProviderAvatar } from '@/components/ProviderAvatar';
import { localProviderDisplayName } from '@/views/ai-tools/localEndpoint';
import { ModelManagerModal } from './ModelManagerModal';

export interface ManageModelsVisibilityModalProps {
  open: boolean;
  onClose: () => void;
  isDark?: boolean;
}

interface ProviderGroup {
  key: string;
  toggleKey: string;
  provider: string;
  displayName: string;
  models: ModelConfig[];
}

export const ManageModelsVisibilityModal: React.FC<ManageModelsVisibilityModalProps> = ({
  open,
  onClose,
  isDark = false,
}) => {
  const models = useSettingsStore((s) => s.models);
  const toggleModelEnabled = useSettingsStore((s) => s.toggleModelEnabled);
  const toggleProviderEnabled = useSettingsStore((s) => s.toggleProviderEnabled);

  const [query, setQuery] = useState('');
  const [expandedKeys, setExpandedKeys] = useState<Record<string, boolean>>({});
  const [connectOpen, setConnectOpen] = useState(false);

  const groups = useMemo<ProviderGroup[]>(() => {
    const map = new Map<string, ProviderGroup>();
    const q = query.trim().toLowerCase();

    for (const m of models) {
      const displayName = (m.providerName || '').trim() || localProviderDisplayName(m.provider);
      const toggleKey = (m.providerId || '').trim() || (m.providerName || '').trim() || m.provider;
      const key = `${m.provider}::${toggleKey}`;

      if (q) {
        if (!searchMatch([m.name, m.model, m.provider, m.providerName, displayName], q)) continue;
      }

      let grp = map.get(key);
      if (!grp) {
        grp = {
          key,
          toggleKey,
          provider: m.provider,
          displayName,
          models: [],
        };
        map.set(key, grp);
      }
      grp.models.push(m);
    }
    return Array.from(map.values());
  }, [models, query]);

  // 首次打开时默认展开第一个包含模型的供应商，方便直接看到子模型开关
  useEffect(() => {
    if (!open) {
      setQuery('');
      return;
    }
    if (groups.length > 0 && Object.keys(expandedKeys).length === 0) {
      setExpandedKeys({ [groups[0].key]: true });
    }
  }, [open, groups, expandedKeys]);

  const toggleExpand = (key: string) => {
    setExpandedKeys((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <>
      <Modal
        open={open}
        onCancel={onClose}
        footer={null}
        width={560}
        centered
        destroyOnHidden={false}
        closable={false}
        styles={{
          body: { padding: '20px 22px 22px' },
        }}
      >
        {/* 顶部标题行 + 右上角「+ 连接提供商」 */}
        <div
          style={{
            display: 'flex',
            alignItems: 'flex-start',
            justifyContent: 'space-between',
            gap: 12,
            marginBottom: 14,
          }}
        >
          <div>
            <div style={{ fontSize: 16, fontWeight: 600, color: 'var(--ds-text-primary)', lineHeight: 1.3 }}>
              管理模型
            </div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 4 }}>
              自定义模型选择器中显示的模型。
            </div>
          </div>
          <Button
            size="small"
            icon={<PlusOutlined />}
            onClick={() => setConnectOpen(true)}
            style={{ borderRadius: 8, height: 30, paddingInline: 12, fontSize: 12, fontWeight: 500 }}
          >
            连接提供商
          </Button>
        </div>

        {/* 搜索模型 */}
        <Input
          placeholder="搜索模型"
          prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)' }} />}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          allowClear
          style={{ marginBottom: 14, borderRadius: 8 }}
        />

        {/* 按供应商分组的折叠列表 */}
        <div
          style={{
            maxHeight: '56vh',
            overflowY: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            paddingRight: 2,
          }}
        >
          {groups.length === 0 ? (
            <div
              style={{
                padding: '32px 0',
                textAlign: 'center',
                fontSize: 13,
                color: 'var(--ds-text-tertiary)',
              }}
            >
              {models.length === 0 ? '尚未添加任何模型，请点击右上角「连接提供商」' : `无匹配「${query.trim()}」的模型`}
            </div>
          ) : (
            groups.map((grp) => {
              const isExpanded = Boolean(query.trim()) || Boolean(expandedKeys[grp.key]);
              const isAllEnabled = grp.models.length > 0 && grp.models.every((m) => m.enabled !== false);
              return (
                <div key={grp.key} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {/* 供应商折叠头 */}
                  <div
                    role="button"
                    tabIndex={0}
                    onClick={() => toggleExpand(grp.key)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        toggleExpand(grp.key);
                      }
                    }}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '8px 6px',
                      borderRadius: 8,
                      cursor: 'pointer',
                      userSelect: 'none',
                      transition: 'background 0.15s ease',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                      <span style={{ fontSize: 10, color: 'var(--ds-text-tertiary)', width: 14, display: 'inline-flex', justifyContent: 'center' }}>
                        {isExpanded ? <DownOutlined /> : <RightOutlined />}
                      </span>
                      <ProviderAvatar provider={grp.provider} size={18} />
                      <span
                        style={{
                          fontSize: 13,
                          fontWeight: 600,
                          color: 'var(--ds-text-primary)',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {grp.displayName}
                      </span>
                    </div>
                    <div onClick={(e) => e.stopPropagation()}>
                      <Switch
                        size="small"
                        aria-label={`整家开关 ${grp.displayName}`}
                        checked={isAllEnabled}
                        onChange={(checked) => toggleProviderEnabled(grp.toggleKey, checked)}
                      />
                    </div>
                  </div>

                  {/* 展开后的模型卡片列表 */}
                  {isExpanded && (
                    <div
                      style={{
                        border: '1px solid var(--ds-border-soft)',
                        borderRadius: 10,
                        background: 'var(--ds-bg-elevated, var(--ds-bg-container))',
                        overflow: 'hidden',
                      }}
                    >
                      {grp.models.map((m, idx) => {
                        const isOn = m.enabled !== false;
                        return (
                          <div
                            key={m.id}
                            onClick={() => toggleModelEnabled(m.id, !isOn)}
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              gap: 12,
                              padding: '10px 14px',
                              cursor: 'pointer',
                              borderTop: idx === 0 ? 'none' : '1px solid var(--ds-border-soft)',
                              transition: 'background 0.12s ease',
                            }}
                          >
                            <div style={{ minWidth: 0, flex: 1 }}>
                              <div
                                style={{
                                  fontSize: 13,
                                  fontWeight: 500,
                                  color: isOn ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
                                  overflow: 'hidden',
                                  textOverflow: 'ellipsis',
                                  whiteSpace: 'nowrap',
                                }}
                              >
                                {m.name || m.model}
                              </div>
                              {m.name && m.model && m.name !== m.model && (
                                <div
                                  style={{
                                    fontSize: 11,
                                    color: 'var(--ds-text-tertiary)',
                                    fontFamily: 'var(--ds-font-mono, monospace)',
                                    overflow: 'hidden',
                                    textOverflow: 'ellipsis',
                                    whiteSpace: 'nowrap',
                                  }}
                                >
                                  {m.model}
                                </div>
                              )}
                            </div>
                            <div onClick={(e) => e.stopPropagation()}>
                              <Switch
                                size="small"
                                aria-label={`切换模型 ${m.name || m.model}`}
                                checked={isOn}
                                onChange={(checked) => toggleModelEnabled(m.id, checked)}
                              />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </Modal>

      {/* 点击「+ 连接提供商」时打开完整提供商配置弹窗 */}
      <ModelManagerModal
        open={connectOpen}
        onClose={() => setConnectOpen(false)}
        isDark={isDark}
      />
    </>
  );
};

export default ManageModelsVisibilityModal;
