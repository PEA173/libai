/**
 * SourcePanel - 来源资料区（spec 五）
 *
 * 三栏布局左侧栏：列出已选择创作来源（✓ 已完成标记）。
 * - 点击来源 → 进入来源处理页（查看/修改），自动保存，返回作品孵化中心；
 * - 提供「管理来源」入口（增删来源同样自动保存）；
 * - 提供「加入熔炼（选择灵感）」入口：从全局灵感暂存箱选择灵感，关联到当前孵化项目；
 * - 空态：无来源时引导返回来源选择。
 */
import React, { useEffect, useState } from 'react';
import { Tag, Button, Modal, Checkbox, message, Spin, Radio, Select } from 'antd';
import { CheckCircleFilled, PlusOutlined, BulbOutlined, LeftOutlined, RightOutlined, AimOutlined } from '@ant-design/icons';
import { CREATION_SOURCE_MAP, CREATION_SOURCES } from '@/constants/creationSources';
import { channelName, categoriesOfChannel, CREATION_CHANNELS, type ChannelKey } from '@/constants/creationLexicon';
import type { IncubationProject } from '@/types/incubation';
import { useInspirationBoxStore } from '@/stores/useInspirationBoxStore';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { CompactNote } from '@/design-system';

interface SourcePanelProps {
  project: IncubationProject;
  isDark: boolean;
  /** 点击某来源 → 定位到中间工作区该来源的填写位置（不再跳来源选择页） */
  onSelectSource?: (key: string) => void;
}

export const SourcePanel: React.FC<SourcePanelProps> = ({ project, isDark: _isDark, onSelectSource }) => {
  const updateProject = useIncubationStore((s) => s.updateProject);
  const rawSources = project.selected_sources ?? [];
  const sources = rawSources.length > 0 ? rawSources : (['inspiration_ideation'] as typeof rawSources);

  // 单来源免选：未选来源的旧项目自动补全默认「百书熔炉 · 灵感工作台」，不再让用户三选一
  useEffect(() => {
    if (rawSources.length === 0) {
      void updateProject(project.project_id, {
        selected_sources: ['inspiration_ideation'] as typeof rawSources,
        source_selection_status: 'confirmed',
      });
    }
  }, [project.project_id, rawSources.length, updateProject]);
  const [meltOpen, setMeltOpen] = useState(false);
  const [meltChecked, setMeltChecked] = useState<Set<string>>(new Set());
  /** V28: 添加来源 Modal（原 Dropdown 在空态下不可发现，两个 Empty 态按钮都指向这里） */
  const [addOpen, setAddOpen] = useState(false);
  /** 孵化定位折叠编辑（用户要求：定位修改也进来源面板，无需跳选择页） */
  const [posOpen, setPosOpen] = useState(false);
  const bpChannel = (project.blueprint?.channel || '') as ChannelKey | '';
  const bpCategory = project.blueprint?.category || '';
  const inspirationItems = useInspirationBoxStore((s) => s.items);
  const inspirationLoading = useInspirationBoxStore((s) => s.loading);
  const fetchInspirations = useInspirationBoxStore((s) => s.fetchList);

  /** 侧栏收起/展开：收起为 44px 竖条，把横向空间让给工作区；状态记入 localStorage */
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem('incubation-source-panel-collapsed') === '1'
  );
  useEffect(() => {
    localStorage.setItem('incubation-source-panel-collapsed', collapsed ? '1' : '0');
  }, [collapsed]);

  const handleAddInspirations = async () => {
    const selectedIds = Array.from(meltChecked);
    if (selectedIds.length === 0) {
      message.warning('请至少选择 1 条灵感');
      return;
    }
    const selectedObjs = inspirationItems.filter((it: any) => selectedIds.includes(it.id));
    const inspirationRefs = selectedObjs.map((it: any) => ({
      id: it.id,
      title: it.title,
      source_type: it.source_type,
      user_note: it.user_note,
    }));

    const currentSourceContent = project.stage_contents?.source || {};
    const currentFields = currentSourceContent.fields || {};
    let existingRefs: Array<{ id: string; title: string; source_type: string; user_note: string }> = [];
    if (currentFields.inspiration_refs) {
      try {
        const parsed = JSON.parse(currentFields.inspiration_refs);
        if (Array.isArray(parsed)) existingRefs = parsed;
      } catch (err) {
        console.warn('解析已关联灵感失败，重置列表:', err);
      }
    }

    // 合并去重（按 id）
    const mergedRefs = [...existingRefs];
    for (const ref of inspirationRefs) {
      if (!mergedRefs.some((r) => r.id === ref.id)) {
        mergedRefs.push(ref);
      }
    }

    // 同时写入 ai_content.source_cards（type='inspiration'），供创作来源页与下游上下文组装直接消费
    const existingCards = Array.isArray(project.ai_content?.source_cards)
      ? [...project.ai_content.source_cards]
      : [];
    const nowIso = new Date().toISOString();
    for (const ref of inspirationRefs) {
      const cardId = `insp_box_${ref.id}`;
      if (!existingCards.some((c) => c.id === cardId || (c.type === 'inspiration' && c.title === ref.title))) {
        existingCards.push({
          type: 'inspiration',
          id: cardId,
          title: ref.title || '未命名灵感',
          content: ref.user_note || ref.title || '',
          added_at: nowIso,
        });
      }
    }

    try {
      await updateProject(project.project_id, {
        stage_contents: {
          ...project.stage_contents,
          source: {
            ...currentSourceContent,
            fields: {
              ...currentFields,
              inspiration_refs: JSON.stringify(mergedRefs),
            },
          },
        },
        ai_content: {
          ...project.ai_content,
          source_cards: existingCards,
        },
      });
      message.success(`已关联 ${inspirationRefs.length} 条灵感到当前孵化项目`);
      setMeltOpen(false);
      setMeltChecked(new Set());
    } catch (e: any) {
      message.error(`关联失败: ${e?.message || String(e)}`);
    }
  };

  /** 空态引导按钮一键打开「添加来源」（修复：原 onClick 仅 setCollapsed(false)，侧栏已展开时是死按钮）；
   *  中间工作区 Empty 态的「去选择来源」通过 CustomEvent 也走到这里 */
  useEffect(() => {
    const open = () => {
      setCollapsed(false);
      setAddOpen(true);
    };
    window.addEventListener('incubation:open-add-source', open);
    return () => window.removeEventListener('incubation:open-add-source', open);
  }, []);

  const handleAddSource = (key: string) => {
    void updateProject(project.project_id, {
      selected_sources: [...sources, key as unknown as typeof sources[number]] as unknown as typeof sources,
    });
    const meta = CREATION_SOURCE_MAP[key as keyof typeof CREATION_SOURCE_MAP];
    message.success(`已添加来源：${meta?.title ?? key}`);
  };

  return (
    <aside
      style={{
        display: 'flex',
        flexDirection: 'column',
        // 原 220px 内容稀疏、留白过多；收窄到 178px 把横向空间让给中间工作区。
        // 收起时为 44px 竖条（仅展开按钮 + 竖排标题 + 来源数）。
        width: collapsed ? 44 : 196,
        minWidth: collapsed ? 44 : 196,
        alignItems: collapsed ? 'center' : 'stretch',
        borderRight: '1px solid var(--ds-border)',
        background: 'var(--ds-surface-hover)',
        padding: collapsed ? '10px 4px' : '10px 8px',
        gap: collapsed ? 10 : 8,
        overflowY: 'auto',
        transition: 'width 0.2s ease, min-width 0.2s ease',
      }}
      aria-label="来源资料区"
    >
      {/* V28: 以下两块（说明脚注/孵化定位）仅展开态渲染——收起成 44px 竖条时
          它们会被挤成文字碎片（「容互」/竖排溢出），此前无条件渲染导致收起态花屏 */}
      {!collapsed && (
        <>
          <CompactNote
            summaryText="来源资料与正式作品内容相互独立，可随时返回修改"
            style={{ marginBottom: 4, paddingBottom: 6, borderBottom: '1px solid var(--ds-border)' }}
          >
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
              来源资料与正式作品内容相互独立，可随时返回修改
            </span>
          </CompactNote>
          {/* 孵化定位折叠编辑（用户要求：定位修改也进来源面板）——收起显示摘要，展开即改即存 */}
          <div
            style={{
              border: '1px solid var(--ds-border)',
              borderRadius: 10,
              padding: posOpen ? '8px' : '6px 8px',
              background: 'var(--ds-surface)',
            }}
          >
            <button
              type="button"
              onClick={() => setPosOpen((v) => !v)}
              style={{
                display: 'flex', alignItems: 'center', gap: 6, width: '100%',
                border: 'none', background: 'transparent', cursor: 'pointer',
                padding: 0, color: 'inherit', textAlign: 'left',
              }}
              aria-expanded={posOpen}
            >
              <AimOutlined style={{ color: 'var(--ds-accent)', fontSize: 13 }} />
              <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>孵化定位</span>
              <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginLeft: 'auto' }}>
                {project.blueprint?.story_length === 'short'
                  ? (bpCategory ? `短篇 · ${bpCategory}` : '未设定')
                  : (bpChannel && bpCategory ? `${channelName(bpChannel)} · ${bpCategory}` : '未设定')}
              </span>
            </button>
            {posOpen && (
              <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 8 }}>
                {/* 窄面板专用轻量竖排编辑（宽版 SourcePositioningCard 在 196px 下无法适配） */}
                {project.blueprint?.story_length !== 'short' && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                    <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>频道（单选）</span>
                    <Radio.Group
                      size="small"
                      value={bpChannel || undefined}
                      onChange={(e) => {
                        const next = e.target.value as ChannelKey;
                        void updateProject(project.project_id, {
                          blueprint: {
                            ...project.blueprint,
                            channel: next,
                            category: '',
                            genre: '',
                          },
                        });
                      }}
                      options={CREATION_CHANNELS.map((c) => ({ label: c.name, value: c.id }))}
                      optionType="button"
                      buttonStyle="solid"
                      style={{ display: 'flex' }}
                    />
                  </div>
                )}
                <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                  <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>
                    {project.blueprint?.story_length === 'short'
                      ? '短篇题材（单选）'
                      : `分类（单选${bpChannel ? ` · ${channelName(bpChannel)}` : ''}）`}
                  </span>
                  <Select
                    size="small"
                    showSearch
                    optionFilterProp="label"
                    placeholder={project.blueprint?.story_length === 'short' ? '选择短篇题材' : (bpChannel ? '选择分类' : '请先选择频道')}
                    value={bpCategory || undefined}
                    disabled={project.blueprint?.story_length !== 'short' && !bpChannel}
                    onChange={(v) => {
                      void updateProject(project.project_id, {
                        blueprint: {
                          ...project.blueprint,
                          category: v,
                          genre: project.blueprint?.story_length === 'short' ? `短篇-${v}` : `${channelName(bpChannel as ChannelKey)}-${v}`,
                        },
                      });
                    }}
                    options={categoriesOfChannel(
                      bpChannel as ChannelKey,
                      project.blueprint?.story_length === 'short' ? 'short' : 'long',
                    ).map((c) => ({ label: c, value: c }))}
                  />
                </div>
                <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>
                  扫榜、灵感卡与质量检查都以此为基准筛选素材。
                </span>
              </div>
            )}
          </div>
        </>
      )}

      {collapsed ? (
        /* 收起态：整列就是一个按钮（与右侧 AI 助手一致），点哪儿都能展开 */
        <button
          type="button"
          onClick={() => setCollapsed(false)}
          aria-label="展开来源资料"
          title="展开来源资料"
          style={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: 12,
            width: '100%',
            border: 'none',
            background: 'transparent',
            cursor: 'pointer',
            color: 'var(--ds-text-tertiary)',
            padding: '4px 0',
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.color = 'var(--ds-accent)';
            e.currentTarget.style.background = 'var(--ds-surface-selected)';
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.color = 'var(--ds-text-tertiary)';
            e.currentTarget.style.background = 'transparent';
          }}
        >
          {/* 左栏收起后向右展开 */}
          <RightOutlined style={{ fontSize: 12 }} />
          <span
            style={{
              writingMode: 'vertical-rl',
              fontWeight: 600,
              fontSize: 12.5,
              color: 'inherit',
              letterSpacing: 2,
              userSelect: 'none',
            }}
          >
            来源资料
          </span>
          {sources.length > 0 && (
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                minWidth: 18,
                height: 18,
                padding: '0 4px',
                borderRadius: 9,
                background: 'var(--ds-accent)',
                color: 'var(--ds-text-inverse)',
                fontSize: 10.5,
                fontWeight: 600,
              }}
              aria-label={`已选 ${sources.length} 个来源`}
            >
              {sources.length}
            </span>
          )}
        </button>
      ) : (
      <>
      <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
        <span style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--ds-text-primary)', flexShrink: 0 }}>
          来源资料
        </span>
        <Button
          type="text"
          size="small"
          icon={<LeftOutlined />}
          onClick={() => setCollapsed(true)}
          aria-label="收起来源资料"
          title="收起来源资料"
          style={{ color: 'var(--ds-text-tertiary)', flexShrink: 0, borderRadius: 8, marginLeft: 'auto' }}
        />
      </div>
      <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
        关联全局灵感与孵化定位（修改自动保存）
      </span>

      {(() => {
        const legacyExtraSources = sources.filter((k) => k !== 'inspiration_ideation');
        if (legacyExtraSources.length === 0) return null;
        return legacyExtraSources.map((key) => {
          const meta = CREATION_SOURCE_MAP[key];
          const state = project.source_processing_status?.[key];
          const done = state === 'completed';
          return (
            <button
              key={key}
              type="button"
              onClick={() => onSelectSource?.(key)}
              aria-label={`跳转填写来源：${meta?.title ?? key}`}
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 4,
                padding: '8px 10px',
                borderRadius: 10,
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-surface)',
                cursor: 'pointer',
                textAlign: 'left',
                transition: 'border-color 0.15s',
                color: 'inherit',
              }}
              onMouseEnter={(e) => (e.currentTarget.style.borderColor = 'var(--ds-accent)')}
              onMouseLeave={(e) =>
                (e.currentTarget.style.borderColor = 'var(--ds-border)')
              }
            >
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, width: '100%' }}>
                <span style={{ color: 'var(--ds-accent)', fontSize: 14, lineHeight: '18px', flexShrink: 0 }}>{meta?.icon}</span>
                <span
                  style={{
                    flex: 1, minWidth: 0,
                    fontSize: 13, fontWeight: 500, color: 'var(--ds-text-primary)',
                    whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                  }}
                >
                  {meta?.title ?? key}
                </span>
                {done ? (
                  <CheckCircleFilled style={{ color: 'var(--ds-success)', fontSize: 14, flexShrink: 0 }} />
                ) : (
                  <Tag color="orange" style={{ margin: 0, fontSize: 10.5, lineHeight: '16px', flexShrink: 0 }}>
                    待处理
                  </Tag>
                )}
                <span
                  role="button"
                  tabIndex={-1}
                  aria-label={`移除来源：${meta?.title ?? key}`}
                  title="移除该来源"
                  onClick={(e) => {
                    e.stopPropagation();
                    void updateProject(project.project_id, {
                      selected_sources: sources.filter((k) => k !== key) as unknown as typeof sources,
                    });
                  }}
                  style={{
                    color: 'var(--ds-text-tertiary)',
                    fontSize: 12,
                    lineHeight: '16px',
                    cursor: 'pointer',
                    userSelect: 'none',
                    flexShrink: 0,
                  }}
                  onMouseEnter={(e) => (e.currentTarget.style.color = 'var(--ds-error)')}
                  onMouseLeave={(e) => (e.currentTarget.style.color = 'var(--ds-text-tertiary)')}
                >
                  ×
                </span>
              </span>
              <span style={{ display: 'block', width: '100%', fontSize: 11.5, lineHeight: 1.5, color: 'var(--ds-text-tertiary)' }}>
                {meta?.description}
              </span>
            </button>
          );
        });
      })()}

      {/* 面板内直接添加来源（空态时已有 Empty 引导按钮，仅在非空且仍有可用来源时显示，避免同功能按钮重复） */}
      {(() => {
        const available = CREATION_SOURCES.filter(
          (s) => !s.deprecated && !sources.includes(s.key)
        );
        if (sources.length === 0 || available.length === 0) return null;
        return (
          <Button
            type="dashed"
            icon={<PlusOutlined />}
            block
            size="small"
            style={{ marginTop: 8, color: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
            onClick={() => setAddOpen(true)}
          >
            添加来源
          </Button>
        );
      })()}

      {/* 关联灵感：从全局灵感暂存箱选择灵感，建立引用到当前孵化项目 */}
      <Button
        type="primary"
        icon={<BulbOutlined />}
        block
        size="small"
        style={{ marginTop: 8, background: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
        onClick={() => {
          setMeltOpen(true);
          setMeltChecked(new Set());
          void fetchInspirations();
        }}
      >
        关联灵感
      </Button>
      </>
      )}

      <Modal
        title="选择灵感关联到当前孵化项目"
        open={meltOpen}
        onCancel={() => setMeltOpen(false)}
        footer={[
          <Button key="cancel" onClick={() => setMeltOpen(false)}>取消</Button>,
          <Button
            key="submit"
            type="primary"
            disabled={meltChecked.size === 0}
            onClick={handleAddInspirations}
          >
            关联选中灵感
          </Button>,
        ]}
        width={560}
        destroyOnClose
      >
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 8 }}>
          选择一个或多个灵感（复用全局灵感暂存箱，不复制灵感实体，仅建立关联），关联后可在「创作来源」阶段查看与引用。
        </div>
        {inspirationItems.length === 0 ? (
          <div style={{ textAlign: 'center', padding: 24, color: 'var(--ds-text-tertiary)' }}>
            {inspirationLoading && <Spin spinning />}
            <div style={{ marginTop: 8, fontSize: 12 }}>
              {inspirationLoading ? '正在加载灵感箱…' : '暂无灵感卡片，请先去灵感箱收藏'}
            </div>
          </div>
        ) : (
          <div style={{ maxHeight: 320, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
            {inspirationItems.slice(0, 20).map((it: any) => (
              <label key={it.id} style={{ display: 'flex', gap: 8, padding: '8px 10px', border: `1px solid ${meltChecked.has(it.id) ? 'var(--ds-accent)' : 'var(--ds-border)'}`, borderRadius: 8, background: meltChecked.has(it.id) ? 'var(--ds-surface-selected)' : 'var(--ds-surface)', cursor: 'pointer' }}>
                <Checkbox checked={meltChecked.has(it.id)} onChange={(e) => {
                  const next = new Set(meltChecked);
                  if (e.target.checked) next.add(it.id); else next.delete(it.id);
                  setMeltChecked(next);
                }} />
                <span style={{ flex: 1, minWidth: 0 }}>
                  <span style={{ display: 'block', fontSize: 13, fontWeight: 500, color: 'var(--ds-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{it.title || '未命名灵感'}</span>
                  <span style={{ display: 'block', fontSize: 11, color: 'var(--ds-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{(it.user_note || '').slice(0, 60) || '—'}</span>
                </span>
                <Tag style={{ fontSize: 10, margin: 0 }}>{it.source_type || '灵感'}</Tag>
              </label>
            ))}
          </div>
        )}
        <div style={{ marginTop: 8, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
          已选 {meltChecked.size} 条
        </div>
      </Modal>

      {/* V28: 添加来源 Modal（原 Dropdown 菜单迁移至此，空态引导按钮/中间工作区均可触达） */}
      <Modal
        title="添加创作来源"
        open={addOpen}
        onCancel={() => setAddOpen(false)}
        footer={null}
        width={480}
        centered
        destroyOnClose
      >
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 10 }}>
          选择本次创作要使用的来源类型，加入后可在左侧面板随时返回修改；添加立即生效。
        </div>
        {(() => {
          const available = CREATION_SOURCES.filter(
            (s) => !s.deprecated && !sources.includes(s.key)
          );
          if (available.length === 0) {
            return (
              <div style={{ textAlign: 'center', padding: 20, fontSize: 12.5, color: 'var(--ds-text-tertiary)' }}>
                全部来源类型均已添加
              </div>
            );
          }
          return (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {available.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => handleAddSource(s.key)}
                  style={{
                    display: 'flex', gap: 10, alignItems: 'center', width: '100%',
                    padding: '10px 12px', borderRadius: 10, cursor: 'pointer', textAlign: 'left',
                    border: '1px solid var(--ds-border)',
                    background: 'var(--ds-surface)', color: 'inherit',
                  }}
                  onMouseEnter={(e) => (e.currentTarget.style.borderColor = 'var(--ds-accent)')}
                  onMouseLeave={(e) => (e.currentTarget.style.borderColor = 'var(--ds-border)')}
                >
                  <span style={{ color: 'var(--ds-accent)', fontSize: 16, flexShrink: 0 }}>{s.icon}</span>
                  <span style={{ flex: 1, minWidth: 0 }}>
                    <span style={{ display: 'block', fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)' }}>{s.title}</span>
                    <span style={{ display: 'block', fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>{s.description}</span>
                  </span>
                  <PlusOutlined style={{ color: 'var(--ds-accent)', flexShrink: 0 }} />
                </button>
              ))}
            </div>
          );
        })()}
      </Modal>
    </aside>
  );
};

export default SourcePanel;