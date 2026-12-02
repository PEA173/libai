/**
 * 技能列表（说人话版）—— T-226
 *
 * 用户原话：「你看看乱不乱？你站在新手小白用户角度了吗？」
 *
 * 一屏 15 项技术名 → 现在：
 *   分组（扫榜 / 封面 / 拆书 / 孵化 / 其它，每组一句人话）
 *   → 每一项三层：人话名 / 一句话作用 / 什么时候用
 *   → 默认只摊开本页相关的几条，「查看全部」再展开
 *   → 顶部一个搜索框（名字、作用、分组都能搜）
 *   → 原名只做次行小字（熟手还能认出来，小白不用先读技术名）
 *
 * 数据与文案分离：卡片来自 skillCatalog.buildSkillCards（文案在 plainCopy）。
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Empty, Input, Spin, Typography, theme } from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import {
  SKILL_PANEL_EMPTY,
  SKILL_PANEL_EMPTY_SEARCH_PREFIX,
  SKILL_PANEL_EMPTY_SEARCH_SUFFIX,
  SKILL_PANEL_ERROR,
  SKILL_PANEL_GLOSSARY,
  SKILL_PANEL_LOADING,
  SKILL_PANEL_RETRY,
  SKILL_PANEL_SEARCH_PLACEHOLDER,
  SKILL_PANEL_SHOW_PAGE_ONLY,
  SKILL_PANEL_STAGE_LABEL,
  SKILL_PANEL_TECH_LABEL,
  SKILL_PANEL_WHEN_LABEL,
  skillPanelShowAll,
} from '@/design-system/copy/plainCopy';
import { selectVisibleCards, type SkillCard } from './skillCatalog';

const { Text } = Typography;

export interface SkillCatalogListProps {
  cards: SkillCard[];
  /** 本页相关的技能 id：默认只摊开它们 */
  pageIds?: string[];
  activeId: string;
  onSelect: (skillId: string) => void;
  loading: boolean;
  /** 非空 = 读取失败（中性文案 + 重试），与"没有技能"是两件事 */
  error: string | null;
  onRetry: () => void;
  /** 默认摊开几条 */
  limit?: number;
}

export default function SkillCatalogList({
  cards, pageIds, activeId, onSelect, loading, error, onRetry, limit = 3,
}: SkillCatalogListProps) {
  const { token } = theme.useToken();
  const [query, setQuery] = useState('');
  const [expanded, setExpanded] = useState(false);
  /** 用户自己点过展开/收起之后，不再替他自动展开 */
  const userToggled = useRef(false);

  const view = useMemo(
    () => selectVisibleCards(cards, { pageIds, expanded, query, limit, focusId: activeId }),
    [cards, pageIds, expanded, query, limit, activeId],
  );

  /** 打开时若选中的那一条不在默认几条里，就把它露出来（否则左侧看着像没选中） */
  useEffect(() => {
    if (userToggled.current || expanded || query) return;
    if (!activeId) return;
    const shown = view.groups.some((g) => g.cards.some((c) => c.skillIds.includes(activeId)));
    if (!shown) setExpanded(true);
    // 只在默认态下校正一次，用户手动收起后不再干预
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId, view.groups, expanded, query]);

  const toggle = (next: boolean) => {
    userToggled.current = true;
    setExpanded(next);
  };

  const hasPageScope = Array.isArray(pageIds) && pageIds.length > 0;

  const renderCard = (card: SkillCard) => {
    const isActive = card.skillIds.includes(activeId);
    return (
      <div
        key={card.key}
        data-skill-item="1"
        data-skill-card={card.key}
        data-group={card.group}
        onClick={() => onSelect(card.skillIds[0])}
        style={{
          padding: '8px 9px', marginBottom: 4, borderRadius: token.borderRadiusSM, cursor: 'pointer',
          background: isActive ? token.colorPrimaryBg : 'transparent',
          border: `1px solid ${isActive ? token.colorPrimaryBorder : 'transparent'}`,
        }}
      >
        <Text data-skill-name="1" strong style={{ display: 'block', fontSize: 12.5, lineHeight: 1.35 }}>
          {card.plainName}
        </Text>
        <Text data-skill-purpose="1" type="secondary" style={{ display: 'block', fontSize: 11, lineHeight: 1.45, marginTop: 2 }}>
          {card.purpose}
        </Text>
        <Text data-skill-trigger="1" style={{ display: 'block', fontSize: 10.5, lineHeight: 1.45, color: token.colorTextTertiary }}>
          {SKILL_PANEL_WHEN_LABEL}：{card.trigger}
        </Text>

        {card.stages.length > 0 && (
          <div style={{ marginTop: 6, paddingLeft: 8, borderLeft: `2px solid ${token.colorBorderSecondary}` }}>
            {card.stages.map((stage) => {
              const stageActive = stage.skillId === activeId;
              return (
                <div
                  key={stage.skillId}
                  data-skill-stage={stage.skillId}
                  onClick={(e) => { e.stopPropagation(); onSelect(stage.skillId); }}
                  style={{
                    padding: '4px 6px', marginBottom: 2, borderRadius: token.borderRadiusSM, cursor: 'pointer',
                    background: stageActive ? token.colorPrimaryBg : 'transparent',
                  }}
                >
                  <Text data-skill-stage-name="1" style={{ display: 'block', fontSize: 11.5, fontWeight: 600 }}>
                    {SKILL_PANEL_STAGE_LABEL} · {stage.plainName}
                  </Text>
                  <Text data-skill-stage-purpose="1" type="secondary" style={{ display: 'block', fontSize: 10.5, lineHeight: 1.45 }}>
                    {stage.purpose}
                  </Text>
                  <Text data-skill-tech="1" style={{ display: 'block', fontSize: 9.5, color: token.colorTextQuaternary }}>
                    {SKILL_PANEL_TECH_LABEL}：{stage.techName}
                  </Text>
                </div>
              );
            })}
            {card.note && (
              <Text
                data-skill-note="1"
                style={{ display: 'block', fontSize: 10, lineHeight: 1.5, marginTop: 4, color: token.colorTextTertiary }}
              >
                {card.note}
              </Text>
            )}
          </div>
        )}

        {card.stages.length === 0 && (
          <Text data-skill-tech="1" style={{ display: 'block', fontSize: 9.5, color: token.colorTextQuaternary }}>
            {SKILL_PANEL_TECH_LABEL}：{card.techName}
          </Text>
        )}
      </div>
    );
  };

  return (
    <div data-skill-catalog="1" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <Text type="secondary" style={{ fontSize: 10.5, lineHeight: 1.5 }}>
        {SKILL_PANEL_GLOSSARY}
      </Text>

      <Input
        size="small"
        allowClear
        prefix={<SearchOutlined />}
        placeholder={SKILL_PANEL_SEARCH_PLACEHOLDER}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        aria-label={SKILL_PANEL_SEARCH_PLACEHOLDER}
        data-skill-search="1"
      />

      {loading ? (
        <div data-skill-loading="1" style={{ textAlign: 'center', padding: 18 }}>
          <Spin size="small" />
          <Text type="secondary" style={{ display: 'block', fontSize: 11, marginTop: 8 }}>
            {SKILL_PANEL_LOADING}
          </Text>
        </div>
      ) : error ? (
        <div data-skill-error="1" style={{ padding: '10px 4px' }}>
          <Text type="secondary" style={{ display: 'block', fontSize: 11, lineHeight: 1.5 }}>
            {SKILL_PANEL_ERROR}
          </Text>
          <Button size="small" style={{ marginTop: 8 }} onClick={onRetry} data-skill-retry="1">
            {SKILL_PANEL_RETRY}
          </Button>
        </div>
      ) : cards.length === 0 ? (
        <div data-skill-empty="list">
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={SKILL_PANEL_EMPTY} />
        </div>
      ) : view.shown === 0 ? (
        <Text data-skill-empty="search" type="secondary" style={{ fontSize: 11, padding: '10px 2px' }}>
          {SKILL_PANEL_EMPTY_SEARCH_PREFIX}{query.trim()}{SKILL_PANEL_EMPTY_SEARCH_SUFFIX}
        </Text>
      ) : (
        <div data-skill-groups="1">
          {view.groups.map((group) => (
            <div key={group.key} data-skill-group={group.key} style={{ marginBottom: 8 }}>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 6, marginBottom: 4 }}>
                <Text strong style={{ fontSize: 11.5 }}>{group.title}</Text>
                <Text type="secondary" style={{ fontSize: 10, lineHeight: 1.4 }}>{group.intro}</Text>
              </div>
              {group.cards.map(renderCard)}
            </div>
          ))}
        </div>
      )}

      {!loading && !error && !query && (
        view.hidden > 0 && !expanded ? (
          <Button
            size="small"
            type="link"
            data-skill-show-all="1"
            style={{ alignSelf: 'flex-start', padding: 0, height: 'auto', fontSize: 11 }}
            onClick={() => toggle(true)}
          >
            {skillPanelShowAll(view.total)}
          </Button>
        ) : expanded && hasPageScope ? (
          <Button
            size="small"
            type="link"
            data-skill-show-page="1"
            style={{ alignSelf: 'flex-start', padding: 0, height: 'auto', fontSize: 11 }}
            onClick={() => toggle(false)}
          >
            {SKILL_PANEL_SHOW_PAGE_ONLY}
          </Button>
        ) : null
      )}
    </div>
  );
}
