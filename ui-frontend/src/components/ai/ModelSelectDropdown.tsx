import React, { useState, useMemo, useRef, useLayoutEffect, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { Input, Dropdown } from 'antd';
import {
  SearchOutlined, SettingOutlined, CheckOutlined,
  DownOutlined
} from '@ant-design/icons';
import { useSettingsStore, type ModelConfig } from '@/stores/useSettingsStore';
import { ProviderAvatar } from '@/components/ProviderAvatar';
import { ModelHoverCard } from './ModelHoverCard';
import { useProviderCatalog, findCatalogEntry } from './providerCatalog';
import { ManageModelsVisibilityModal } from './ManageModelsVisibilityModal';
import { isModelSupportReasoning } from '@/data/providerPresets';
import { DS_Z } from '@/design-system/tokens/layers';
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  groupModels,
  ledgerProviderOfModel,
  modelMainLabel,
  modelMatchesQuery,
  useModelDisplaySources,
  type ModelGroup,
} from './modelDisplayNames';

export interface Rect4 { left: number; right: number; top: number; bottom: number }
export interface Size2 { width: number; height: number }

/** 悬停卡与行的水平间距 */
export const HOVER_CARD_GAP = 8;
/** 卡片与视口边缘的安全边距（圆角/阴影不贴死屏幕） */
export const HOVER_CARD_EDGE = 8;
/** 测量前的兜底尺寸：ModelHoverCard 固定宽 250，六行内容约 172 高 */
export const HOVER_CARD_FALLBACK_SIZE: Size2 = { width: 250, height: 172 };

export interface HoverCardPlacement {
  left: number;
  top: number;
  /** 卡片落在行的哪一侧 */
  side: 'right' | 'left';
  /** 展开方向：向下对齐行顶；贴底时向上、对齐行底 */
  vertical: 'down' | 'up';
}

const clampNumber = (v: number, min: number, max: number) => Math.min(Math.max(v, min), max);

/**
 * 悬停卡定位（T-123）：默认贴行右侧；右侧装不下就翻到行左侧，上下同理贴底翻上，
 * 最后整体夹进视口。纯函数——视口与卡片尺寸都由调用方测量后传入，用例可直接断言。
 */
export function computeHoverCardPlacement(
  row: Rect4,
  card: Size2,
  viewport: Size2,
): HoverCardPlacement {
  const spaceRight = viewport.width - row.right - HOVER_CARD_GAP - HOVER_CARD_EDGE;
  const spaceLeft = row.left - HOVER_CARD_GAP - HOVER_CARD_EDGE;
  let side: 'right' | 'left';
  if (spaceRight >= card.width) side = 'right';
  else if (spaceLeft >= card.width) side = 'left';
  else side = spaceRight >= spaceLeft ? 'right' : 'left';

  const rawLeft = side === 'right'
    ? row.right + HOVER_CARD_GAP
    : row.left - HOVER_CARD_GAP - card.width;
  const maxLeft = Math.max(HOVER_CARD_EDGE, viewport.width - card.width - HOVER_CARD_EDGE);

  let vertical: 'down' | 'up';
  if (row.top + card.height + HOVER_CARD_EDGE <= viewport.height) vertical = 'down';
  else if (row.bottom - card.height - HOVER_CARD_EDGE >= 0) vertical = 'up';
  else vertical = 'down';

  const rawTop = vertical === 'down' ? row.top : row.bottom - card.height;
  const maxTop = Math.max(HOVER_CARD_EDGE, viewport.height - card.height - HOVER_CARD_EDGE);

  return {
    side,
    vertical,
    left: clampNumber(rawLeft, HOVER_CARD_EDGE, maxLeft),
    top: clampNumber(rawTop, HOVER_CARD_EDGE, maxTop),
  };
}

/**
 * T-444：弹出层设计宽 = 320。这是「面板允许的最大宽度」——
 * 走 T-388 共享约束件（`min(320px, calc(100vw - 32px))`），窄窗口自动跟着收，
 * 不再写死一个会和面板/窗口打架的字面量。名字靠**换行**完整显示，不靠宽度硬挤、不省略号。
 */
export const MODEL_SELECT_PANEL_WIDTH = 320;
export const MODEL_SELECT_WIDTH = panelWidth(MODEL_SELECT_PANEL_WIDTH);

export interface ModelSelectDropdownProps {
  isDark?: boolean;
  value?: string | null;
  onChange?: (modelId: string) => void;
  /** 仅展示某种能力的模型（可选，默认全部已启用的非隐藏模型） */
  capabilityFilter?: 'chat' | 'image' | 'video';
  style?: React.CSSProperties;
  size?: 'small' | 'middle';
  /**
   * T-343：并进同一个控件的第二段内容（思考强度）。
   * 面板里排在模型列表之下、「管理模型」之上 —— 模型与强度合成一个下拉，
   * 顶部不再出现两个并列控件。
   */
  section?: React.ReactNode;
  /** T-343：触发器里跟在模型名后面的当前值（如「· 自动」），合成一行显示 */
  suffix?: React.ReactNode;
  /** T-343：触发器上显示的模型短名（收起态用；缺省用 name/model 全名） */
  displayName?: string;
  /** T-343：窄面板形态 —— 只留强度，模型名让位（全名进 title/tooltip） */
  dense?: boolean;
}

export const ModelSelectDropdown: React.FC<ModelSelectDropdownProps> = ({
  isDark = false,
  value,
  onChange,
  capabilityFilter,
  style,
  size = 'small',
  section,
  suffix,
  displayName,
  dense = false,
}) => {
  const {
    models,
    currentModelId,
    setCurrentModel,
  } = useSettingsStore();

  // 供应商展示名只来自目录：在下拉这一层取一次，悬停卡要用就传下去（卡片里不再自己拉）
  const { providers: catalogProviders } = useProviderCatalog();
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [searchKey, setSearchKey] = useState('');
  const [hoveredModel, setHoveredModel] = useState<ModelConfig | null>(null);
  // 悬停行的视口矩形：卡片是 position: fixed（视口坐标系），这里只存视口坐标
  const [hoverRect, setHoverRect] = useState<Rect4 | null>(null);
  const [cardSize, setCardSize] = useState<Size2>(HOVER_CARD_FALLBACK_SIZE);
  const cardRef = useRef<HTMLDivElement>(null);

  const activeId = value || currentModelId;
  const currentModel = useMemo(() => {
    return models.find(m => m.id === activeId) || models.find(m => m.isDefault) || models[0];
  }, [models, activeId]);

  // 过滤已启用的模型列表（OpenCode 逻辑：只显示 enabled !== false 的模型）
  const activeModels = useMemo(() => {
    return models.filter(m => {
      if (m.enabled === false) return false;
      if (capabilityFilter && m.capabilities && m.capabilities.length > 0) {
        return m.capabilities.includes(capabilityFilter);
      }
      return true;
    });
  }, [models, capabilityFilter]);

  // T-444：显示名与分组的来源（目录里的 name + 账本里的提供商显示名）
  const providerIds = useMemo(
    () => Array.from(new Set(activeModels.map(m => String(m.provider || '')))),
    [activeModels],
  );
  const displaySources = useModelDisplaySources(providerIds);
  const directoryNameOf = useCallback(
    (providerId: string) => findCatalogEntry(catalogProviders, providerId)?.name,
    [catalogProviders],
  );

  // 分组（选中项所在组置顶，其余按账本顺序）+ 按搜索词过滤。
  // 搜索同时认显示名与 id 片段：用户可能只记得 id（T-444 d）。
  const groupedRows = useMemo<Array<ModelGroup<ModelConfig>>>(() => {
    // 置顶的那一组按账本归属算（配置里的 provider 可能是 custom，账本记在 Ollama Cloud）
    const selectedProviderId = currentModel
      ? ledgerProviderOfModel(currentModel, displaySources.ledger)
      : '';
    const groups = groupModels(activeModels as ModelConfig[], displaySources, selectedProviderId, directoryNameOf);
    const kw = searchKey.trim();
    if (!kw) return groups;
    return groups
      .map(group => ({ ...group, rows: group.rows.filter(m => modelMatchesQuery(m, modelMainLabel(m, group.providerId, displaySources), group.label, kw)) }))
      .filter(group => group.rows.length > 0);
  }, [activeModels, displaySources, currentModel, directoryNameOf, searchKey]);

  const displayedModels = useMemo(() => groupedRows.flatMap(g => g.rows), [groupedRows]);

  // 收起态写的也是显示名：目录里有名字就用名字，没有就沿用调用方给的短名（T-444 ⑤）
  const currentLabel = useMemo(() => {
    if (!currentModel) return '';
    const providerId = ledgerProviderOfModel(currentModel, displaySources.ledger);
    const label = modelMainLabel(currentModel, providerId, displaySources);
    const rawIds = [currentModel.model, currentModel.id].map(v => String(v || '').trim());
    const isRealName = Boolean(label) && !rawIds.includes(label);
    return isRealName ? label : (displayName || currentModel.name || currentModel.model || '');
  }, [currentModel, displaySources, displayName]);

  // 卡片真实尺寸只能渲染后量：量到就用真实值，量不到（或 jsdom 无布局）保留兜底尺寸
  useLayoutEffect(() => {
    const el = cardRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    setCardSize(prev => (prev.width === r.width && prev.height === r.height
      ? prev
      : { width: r.width, height: r.height }));
  }, [hoveredModel, isDark]);

  const placement = useMemo(() => {
    if (!hoverRect) return null;
    return computeHoverCardPlacement(
      hoverRect,
      cardSize,
      { width: window.innerWidth, height: window.innerHeight },
    );
  }, [hoverRect, cardSize]);

  const handleSelect = (modelId: string) => {
    if (onChange) {
      onChange(modelId);
    } else {
      setCurrentModel(modelId);
    }
    setDropdownOpen(false);
    setHoveredModel(null);
  };

  const bgMenu = 'var(--ds-bg-container)';
  const borderCol = 'var(--ds-border-soft)';
  const textCol = 'var(--ds-text-primary)';
  const subTextCol = 'var(--ds-text-secondary)';
  const hoverBg = 'var(--ds-bg-hover)';

  // 下拉面板内容
  const dropdownContent = (
    <div
      data-testid="model-select-panel"
      style={{
        width: MODEL_SELECT_WIDTH,
        backgroundColor: bgMenu,
        border: `1px solid ${borderCol}`,
        borderRadius: 10,
        boxShadow: '0 12px 32px var(--ds-shadow-lg)',
        padding: '6px 0',
        position: 'relative',
      }}
      onClick={e => e.stopPropagation()}
    >
      {/* 搜索框 (对齐截图 1) */}
      <div style={{ padding: '4px 10px 8px 10px', borderBottom: `1px solid ${borderCol}` }}>
        <Input
          prefix={<SearchOutlined style={{ color: subTextCol, fontSize: 13 }} />}
          placeholder="搜索模型"
          size="small"
          allowClear
          value={searchKey}
          onChange={e => setSearchKey(e.target.value)}
          style={{
            borderRadius: 6,
            backgroundColor: 'var(--ds-bg-base)',
            borderColor: borderCol,
            fontSize: 12,
          }}
        />
      </div>

      {/* 模型列表 */}
      <div
        style={{
          maxHeight: 280,
          overflowY: 'auto',
          padding: '4px 0',
        }}
        onScroll={() => {
          setHoveredModel(null);
          setHoverRect(null);
        }}
      >
        {displayedModels.length === 0 ? (
          <div style={{ padding: '24px 12px', textAlign: 'center', color: subTextCol, fontSize: 12 }}>
            无匹配模型
          </div>
        ) : (
          groupedRows.map(group => (
            <div key={group.providerId} data-testid="model-select-group-wrap" data-provider={group.providerId}>
              {/* 分组标题 = 账本里的提供商显示名（不是内部 id）；T-444 c */}
              <div
                data-testid="model-select-group"
                data-provider={group.providerId}
                style={{
                  padding: '6px 12px 2px 12px',
                  fontSize: 10,
                  lineHeight: '15px',
                  letterSpacing: 0.3,
                  color: subTextCol,
                  userSelect: 'none',
                }}
              >
                {group.label}
              </div>
              {group.rows.map(m => {
                const isSelected = m.id === currentModel?.id;
                const isHovered = hoveredModel?.id === m.id;
                const isReasoning = isModelSupportReasoning(m);
                const isImage = (m.capabilities || []).includes('image');
                const isVideo = (m.capabilities || []).includes('video');
                const mainLabel = modelMainLabel(m, group.providerId, displaySources);
                // id 只进悬停提示：行里的主文本是名字，id 不再当主文本（T-444 a）
                const idHint = String(m.model || m.id || '');

                return (
                <div
                  key={m.id}
                  data-testid="model-select-row"
                  data-model-id={m.id}
                  data-provider={m.provider}
                  onClick={() => handleSelect(m.id)}
                  onMouseEnter={e => {
                    const r = e.currentTarget.getBoundingClientRect();
                    setHoverRect({ left: r.left, right: r.right, top: r.top, bottom: r.bottom });
                    setHoveredModel(m);
                  }}
                  onMouseLeave={() => {
                    setHoveredModel(null);
                    setHoverRect(null);
                  }}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 6,
                    padding: '7px 12px',
                    cursor: 'pointer',
                    backgroundColor: isHovered ? hoverBg : 'transparent',
                    transition: 'background-color 0.15s ease',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 7, flex: 1, minWidth: 0 }}>
                    {/* 供应商图标来自**这一行的 provider**（英伟达/Ollama/DeepSeek 各不相同）；T-444 e */}
                    <span
                      data-testid="model-select-row-icon"
                      data-provider={m.provider}
                      style={{ display: 'inline-flex', alignItems: 'center', flexShrink: 0 }}
                    >
                      <ProviderAvatar provider={m.provider} size={16} />
                    </span>
                    <span
                      data-testid="model-select-row-name"
                      title={idHint}
                      style={{
                        flex: 1,
                        minWidth: 0,
                        fontSize: 12,
                        lineHeight: '17px',
                        fontWeight: isSelected ? 600 : 400,
                        color: isSelected ? 'var(--ds-accent)' : textCol,
                        // 不省略号截断：放不下就换行，名字必须整段可见（T-444 b）
                        whiteSpace: 'normal',
                        wordBreak: 'break-word',
                        overflowWrap: 'anywhere',
                      }}
                    >
                      {mainLabel}
                    </span>
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                    {isReasoning && (
                      <span
                        style={{
                          fontSize: 10,
                          padding: '1px 4px',
                          borderRadius: 4,
                          backgroundColor: 'var(--ds-success-soft)',
                          color: 'var(--ds-success)',
                        }}
                      >
                        深度思考
                      </span>
                    )}
                    {isImage && (
                      <span
                        style={{
                          fontSize: 10,
                          padding: '1px 4px',
                          borderRadius: 4,
                          backgroundColor: 'var(--ds-accent-soft)',
                          color: 'var(--ds-accent)',
                        }}
                      >
                        生图
                      </span>
                    )}
                    {isVideo && (
                      <span
                        style={{
                          fontSize: 10,
                          padding: '1px 4px',
                          borderRadius: 4,
                          backgroundColor: 'var(--ds-info-soft, var(--ds-accent-soft))',
                          color: 'var(--ds-info, var(--ds-accent))',
                        }}
                      >
                        视频
                      </span>
                    )}

                    {isSelected && (
                      <CheckOutlined style={{ fontSize: 11, color: 'var(--ds-accent)' }} />
                    )}
                  </div>
                </div>
                );
              })}
            </div>
          ))
        )}
      </div>

      {/* T-343：第二段 —— 思考强度并进同一个面板，紧跟模型列表 */}
      {section}

      {/* 底部固定：管理模型 (对齐截图 1 红框) */}
      <div
        onClick={() => {
          setDropdownOpen(false);
          setHoveredModel(null);
          setModalOpen(true);
        }}
        style={{
          borderTop: `1px solid ${borderCol}`,
          padding: '8px 12px',
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          cursor: 'pointer',
          color: textCol,
          fontSize: 12,
          fontWeight: 500,
          transition: 'background-color 0.15s',
        }}
        onMouseEnter={e => (e.currentTarget.style.backgroundColor = hoverBg)}
        onMouseLeave={e => (e.currentTarget.style.backgroundColor = 'transparent')}
      >
        <SettingOutlined style={{ fontSize: 13, color: subTextCol }} />
        <span>管理模型</span>
      </div>

    </div>
  );

  // 悬停规格卡：portal 到 body —— 必须脱离 antd 下拉弹层自己的层叠上下文（弹层自带 z-index，
  // 是个 stacking context），否则卡片画在弹层内部，DS_Z 档位再高也压不过弹层本身。
  const hoverCard = hoveredModel && placement
    ? createPortal(
      <div
        ref={cardRef}
        data-testid="model-hover-card"
        style={{
          position: 'fixed',
          left: placement.left,
          top: placement.top,
          zIndex: DS_Z.slashMenu,
        }}
      >
        <ModelHoverCard
          model={hoveredModel}
          isDark={isDark}
          // 展示名来自供应商目录；目录没这家就交给卡片显示标识本身（不回退本地名字表）
          providerName={hoveredModel.providerName || findCatalogEntry(catalogProviders, hoveredModel.provider)?.name}
        />
      </div>,
      document.body,
    )
    : null;

  return (
    <>
      <Dropdown
        open={dropdownOpen}
        onOpenChange={open => {
          setDropdownOpen(open);
          if (!open) setHoveredModel(null);
        }}
        popupRender={() => dropdownContent}
        trigger={['click']}
        placement="bottomLeft"
      >
        <div
          data-testid="model-select-trigger"
          data-dense={dense ? '1' : undefined}
          title={dense && currentModel ? (currentModel.name || currentModel.model) : undefined}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            // 收起态合成一行：模型短名 · 当前强度。窄了由 name 那段的 ellipsis 让位，
            // 绝不换行把输入区撑高（T-343）
            flexWrap: 'nowrap',
            whiteSpace: 'nowrap',
            maxWidth: '100%',
            overflow: 'hidden',
            padding: size === 'small' ? '3px 8px' : '5px 12px',
            borderRadius: 6,
            border: `1px solid ${borderCol}`,
            backgroundColor: 'var(--ds-bg-container)',
            cursor: 'pointer',
            userSelect: 'none',
            fontSize: size === 'small' ? 12 : 13,
            color: textCol,
            transition: 'all 0.2s',
            ...style,
          }}
        >
          {currentModel ? (
            <>
              {!dense && (
                <ProviderAvatar provider={currentModel.provider} size={size === 'small' ? 16 : 18} />
              )}
              {!dense && (
                <span
                  style={{
                    fontWeight: 500,
                    maxWidth: 140,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  title={currentModel.name || currentModel.model}
                >
                  {currentLabel}
                </span>
              )}
              {suffix}
            </>
          ) : (
            <span style={{ color: subTextCol }}>选择模型...</span>
          )}
          <DownOutlined style={{ fontSize: 10, color: subTextCol, marginLeft: 2 }} />
        </div>
      </Dropdown>

      {hoverCard}

      {/* 管理模型弹窗（可勾选显示哪些模型，右上角可直达连接提供商） */}
      <ManageModelsVisibilityModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        isDark={isDark}
      />
    </>
  );
};
