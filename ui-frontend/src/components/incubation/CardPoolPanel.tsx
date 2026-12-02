/**
 * CardPoolPanel - 动态卡池管理（Phase 4，挂在「分类与标签」阶段，与抽卡台并列）
 *
 * 四层池：素材池(material) → 候选池(candidate) → 可用池(available) → 用户池(user)。
 * 来源：AI 生成 / 扫榜分析 / 拆书分析 / 排行榜分析（后端 pool-source 端点）；
 * 内置种子卡在首次加载时自动写入素材池。
 * 统计：使用次数 / 用户采用 / 成功反馈；权重调整接口（未冻结算法，仅数值调整）。
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { App as AntdApp, Button, Tabs, Tag, Spin, Alert, Empty, Space } from 'antd';
import {
  DatabaseOutlined,
  PlusOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
  CheckOutlined,
  ThunderboltOutlined,
  ExperimentOutlined,
} from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import { useCardPoolStore } from '@/stores/useCardPoolStore';
import { useRankingStore } from '@/stores/useRankingStore';
import { useInspirationBoxStore } from '@/stores/useInspirationBoxStore';
import { fetchPoolSource } from '@/api/incubate';
import { cardCategoryLabel } from '@/utils/cardEngine';
import type { CardPoolLayer, PoolCard, CardCategory, CardSource } from '@/types/cardPool';

interface CardPoolPanelProps {
  project: IncubationProject;
  isDark: boolean;
}

const LAYER_ORDER: Array<{ key: CardPoolLayer; label: string }> = [
  { key: 'material', label: '素材池' },
  { key: 'candidate', label: '候选池' },
  { key: 'available', label: '可用池' },
  { key: 'user', label: '用户池' },
];

const NEXT_LAYER: Record<CardPoolLayer, CardPoolLayer> = {
  material: 'candidate',
  candidate: 'available',
  available: 'user',
  user: 'user',
};

const SOURCE_META: Array<{ key: string; label: string; icon: React.ReactNode }> = [
  { key: 'ai', label: 'AI 生成', icon: <ThunderboltOutlined /> },
  { key: 'scan_ranking', label: '扫榜分析', icon: <ExperimentOutlined /> },
  { key: 'deconstruct', label: '拆书分析', icon: <ExperimentOutlined /> },
  { key: 'ranking', label: '排行榜分析', icon: <DatabaseOutlined /> },
];

export const CardPoolPanel: React.FC<CardPoolPanelProps> = ({ project, isDark: _isDark }) => {
  const cards = useCardPoolStore((s) => s.cards);
  const isLoaded = useCardPoolStore((s) => s.isLoaded);
  const loadAll = useCardPoolStore((s) => s.loadAll);
  const addCards = useCardPoolStore((s) => s.addCards);
  const promoteCard = useCardPoolStore((s) => s.promoteCard);
  const removeCard = useCardPoolStore((s) => s.removeCard);
  const adjustWeight = useCardPoolStore((s) => s.adjustWeight);
  const recordCardSuccess = useCardPoolStore((s) => s.recordCardSuccess);
  const addGenerationRecord = useCardPoolStore((s) => s.addGenerationRecord);
  const { message: messageApi } = AntdApp.useApp();
  const [generating, setGenerating] = useState<string | null>(null);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const bp = project.blueprint;
  const anchors = useMemo(
    () => ({ channel: bp.channel, category: bp.category, genres: bp.core_genres, tags: bp.key_tags }),
    [bp.channel, bp.category, bp.core_genres, bp.key_tags]
  );

  // 真实来源资料（V22.20：现有数据直接复用，不新造来源库）
  const rankedBooks = useRankingStore((s) => s.rankedBooks);
  const hotTags = useRankingStore((s) => s.hotTags);
  const categoryTrends = useRankingStore((s) => s.categoryTrends);
  const inspItems = useInspirationBoxStore((s) => s.items);
  const fetchInspList = useInspirationBoxStore((s) => s.fetchList);

  /** 按来源组装真实资料与热度（扫榜/排行榜 → 榜单数据；拆书 → 灵感箱；AI 生成不注入） */
  const buildMaterials = useCallback(
    async (source: string): Promise<{ materials: string[]; market?: Record<string, number> }> => {
      if (source === 'ai') return { materials: [] };
      const materials: string[] = [];
      const projectCards: Array<Record<string, unknown>> = Array.isArray(project.ai_content?.source_cards)
        ? (project.ai_content.source_cards as unknown as Array<Record<string, unknown>>)
        : [];
      if (source === 'scan_ranking' || source === 'ranking') {
        projectCards
          .filter((c) => c.type === 'ranking')
          .slice(0, 10)
          .forEach((c) => {
            materials.push(
              `《${c.book_title ?? '未命名'}》 · 分类：${c.category ?? ''} · 热度：${c.heat ?? ''}` +
                (c.description ? `\n${String(c.description).slice(0, 120)}` : '')
            );
          });
        rankedBooks.slice(0, 10).forEach((b) => {
          materials.push(
            `《${b.name}》${b.status ?? ''} · 分类：${b.category ?? ''} · 热度：${b.readCount ?? ''}` +
              (b.description ? `\n${b.description.slice(0, 120)}` : '')
          );
        });
        hotTags.slice(0, 10).forEach((t) => {
          materials.push(`热门标签：${t.name}（热度 ${t.heat}${t.trend ? `，${t.trend}` : ''}）`);
        });
        const market: Record<string, number> = {};
        hotTags.slice(0, 10).forEach((t) => {
          if (t.name) market[t.name] = t.heat;
        });
        categoryTrends.slice(0, 10).forEach((t) => {
          if (t.name) market[t.name] = t.heat;
        });
        return { materials, market: Object.keys(market).length > 0 ? market : undefined };
      }
      if (source === 'deconstruct') {
        projectCards
          .filter((c) => c.type === 'book_analysis')
          .slice(0, 10)
          .forEach((c) => {
            const rep = (c.coverage as { report?: Record<string, unknown> } | undefined)?.report;
            const summary = rep
              ? [rep.genre_track, rep.one_line_story, JSON.stringify(rep.golden_finger ?? '')].filter(Boolean).join('；')
              : JSON.stringify(c.genes ?? '').slice(0, 200);
            materials.push(`拆书：《${c.book_title ?? '未命名'}》\n结构摘要：${summary || '（无）'}`);
          });
        let items = inspItems;
        if (items.length === 0) {
          try {
            await fetchInspList();
            items = useInspirationBoxStore.getState().items;
          } catch (err) {
            console.warn('获取灵感箱列表失败，跳过灵感箱素材注入:', err);
          }
        }
        items.slice(0, 10).forEach((it) => {
          materials.push(`灵感：《${it.title}》\n作者备注：${it.user_note || '（无）'}`);
        });
      }
      return { materials };
    },
    [project.ai_content?.source_cards, rankedBooks, hotTags, categoryTrends, inspItems, fetchInspList]
  );

  /** 从来源生成卡片 → 素材池（动态卡池：AI 生成 / 扫榜 / 拆书 / 排行榜） */
  const handleGenerate = useCallback(
    async (source: string, label: string) => {
      setGenerating(source);
      try {
        const { materials, market } = await buildMaterials(source);
        const res = await fetchPoolSource(source, anchors, market, materials);
        if (!res || res.cards.length === 0) {
          messageApi.warning('未生成卡片（AI 服务可能不可用），可稍后重试');
          return;
        }
        const CATEGORIES: CardCategory[] = ['category', 'genre', 'tag', 'world_variable', 'gold_finger', 'character', 'conflict', 'plot', 'satisfaction'];
        const SOURCES: Record<string, CardSource> = {
          ai: 'ai_generated',
          scan_ranking: 'scan_ranking',
          deconstruct: 'deconstruct',
          ranking: 'ranking',
        };
        await addCards(
          res.cards.map((c) => ({
            category: CATEGORIES.includes(c.category as CardCategory) ? (c.category as CardCategory) : 'plot',
            title: c.title,
            content: c.content,
            source: SOURCES[source] ?? 'ai_generated',
            weight: 1.0,
          }))
        );
        void addGenerationRecord({
          kind: 'pool_source',
          project_id: project.project_id,
          input: `${label} → 素材池${materials.length > 0 ? `（携带 ${materials.length} 条真实资料）` : ''}`,
          output: res.cards.map((c) => c.title).join('、'),
        });
        messageApi.success(
          `${label}：新增 ${res.cards.length} 张卡片到素材池${materials.length > 0 ? `（依据 ${materials.length} 条真实资料）` : ''}`
        );
      } finally {
        setGenerating(null);
      }
    },
    [anchors, project.project_id, addCards, addGenerationRecord, buildMaterials, messageApi]
  );

  const byLayer = useMemo(() => {
    const m = new Map<CardPoolLayer, PoolCard[]>();
    LAYER_ORDER.forEach((l) => m.set(l.key, []));
    cards.forEach((c) => m.get(c.layer)?.push(c));
    return m;
  }, [cards]);

  if (!isLoaded) {
    return (
      <section style={{ borderRadius: 12, border: '1px solid var(--ds-border)', padding: '20px', textAlign: 'center' }}>
        <Spin /> 卡池加载中…
      </section>
    );
  }

  const renderCard = (c: PoolCard) => (
    <div
      key={c.id}
      style={{
        borderRadius: 10,
        border: '1px solid var(--ds-border-light)',
        padding: '10px 12px',
        background: 'var(--ds-card-bg, var(--ds-surface))',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4, flexWrap: 'wrap' }}>
        <Tag color="purple" style={{ margin: 0, fontSize: 10.5 }}>{cardCategoryLabel(c.category)}</Tag>
        <span style={{ fontWeight: 600, fontSize: 12.5, color: 'var(--ds-text-primary)' }}>{c.title}</span>
        <span style={{ flex: 1 }} />
        <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>
          权重 {c.weight.toFixed(1)} · 用{c.stats.used} 采{c.stats.adopted} 成{c.stats.success}
        </span>
      </div>
      <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', lineHeight: 1.6, marginBottom: 6 }}>{c.content}</div>
      <Space size={4} style={{ display: 'flex', justifyContent: 'flex-end' }}>
        {c.layer !== 'user' && (
          <Button size="small" icon={<ArrowUpOutlined />} onClick={() => void promoteCard(c.id, NEXT_LAYER[c.layer])} style={{ fontSize: 11 }}>
            升入{NEXT_LAYER[c.layer] === 'user' ? '用户池' : NEXT_LAYER[c.layer] === 'available' ? '可用池' : '候选池'}
          </Button>
        )}
        <Button size="small" icon={<CheckOutlined />} onClick={() => void recordCardSuccess(c.id)} style={{ fontSize: 11 }}>
          标记好用
        </Button>
        <Button size="small" icon={<PlusOutlined />} onClick={() => void adjustWeight(c.id, 0.2)} style={{ fontSize: 11 }} title="提升权重">
          +
        </Button>
        <Button size="small" onClick={() => void adjustWeight(c.id, -0.2)} style={{ fontSize: 11 }} title="降低权重">
          −
        </Button>
        <Button size="small" danger icon={<DeleteOutlined />} onClick={() => void removeCard(c.id)} style={{ fontSize: 11 }} />
      </Space>
    </div>
  );

  return (
    <section
      style={{
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        padding: '14px 16px 16px',
      }}
      aria-label="动态卡池"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
        <DatabaseOutlined style={{ color: 'var(--ds-primary)' }} />
        <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>动态卡池</span>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>素材 → 候选 → 可用 → 用户（共 {cards.length} 张）</span>
      </div>

      {/* 来源接入 */}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
        {SOURCE_META.map((s) => (
          <Button
            key={s.key}
            size="small"
            icon={s.icon}
            loading={generating === s.key}
            onClick={() => void handleGenerate(s.key, s.label)}
            style={{ fontSize: 12 }}
          >
            {s.label}
          </Button>
        ))}
        <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', paddingTop: 3 }}>
          依据：分类/流派/标签锚点（{anchors.channel || '未选频道'} · {anchors.category || '未选分类'}）
        </span>
      </div>

      <Tabs
        size="small"
        items={LAYER_ORDER.map((l) => ({
          key: l.key,
          label: `${l.label} (${byLayer.get(l.key)?.length ?? 0})`,
          children:
            (byLayer.get(l.key)?.length ?? 0) === 0 ? (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={
                  <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                    {l.key === 'material' ? '暂无素材：点击上方来源按钮生成，或等待种子卡写入' : l.key === 'candidate' ? '暂无候选：从素材池升入候选' : l.key === 'available' ? '暂无可用：从候选池升入可用（抽卡台从此池抽卡）' : '暂无用户：采用抽卡方案后卡片自动进入用户池'}
                  </span>
                }
                style={{ margin: '8px 0' }}
              />
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>{byLayer.get(l.key)?.map(renderCard)}</div>
            ),
        }))}
      />

      <Alert
        type="info"
        showIcon
        description="卡片流转：素材池 → 候选池 → 可用池（抽卡台可抽）→ 用户池（被采用后自动升入）。使用/采用/成功次数用于反馈学习；权重可用 +/− 手动调整（权重算法未冻结，后续替换升级）。"
        style={{ borderRadius: 8, padding: '6px 12px', fontSize: 11.5 }}
      />
    </section>
  );
};

export default CardPoolPanel;
