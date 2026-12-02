/**
 * CardDrawPanel - AI 抽卡台（Phase 3，挂在「分类与标签」阶段）
 *
 * 九类卡（分类/流派/标签/世界变量/金手指/人物/冲突/剧情/爽点）：
 * - AI 抽卡：后端 draw 端点（卡池 + 锚点 → 一组方案 + 融合解释 + 冲突提示）；
 * - 本地组合：cardEngine.drawPlans 纯函数（随机/关联随机，多组指标对比，LLM 不可用时兜底）；
 * - 多方案融合：本地抽 2-3 组 → 后端 fuse 生成融合解释（失败降级 fusePlans 基础合并）。
 * 采用方案：按卡类型映射写入对应阶段 ai_content.generated（不覆盖用户内容），
 * 卡片记录使用/采用次数并升入「用户池」（动态卡池反馈闭环）。
 *
 * 边界：权重公式/评级/淘汰 = 未冻结，仅保留接口（规则 168）。
 */
import React, { useCallback, useMemo, useState } from 'react';
import { App as AntdApp, Button, Radio, Tag, Alert, Tooltip, Empty } from 'antd';
import {
  BulbOutlined,
  ThunderboltOutlined,
  MergeCellsOutlined,
  CheckOutlined,
  DatabaseOutlined,
} from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import type { PoolCard, CardCategory } from '@/types/cardPool';
import { useCardPoolStore } from '@/stores/useCardPoolStore';
import { drawPlans, fusePlans, cardCategoryLabel, type DrawParams, type CardPlan } from '@/utils/cardEngine';
import { aiDraw, aiFuse, fetchPoolSource, type DrawCardItem } from '@/api/incubate';

interface CardDrawPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

/** 卡类型 → 目标阶段（采纳时写入对应阶段的 AI 版本） */
const CARD_TO_STAGE: Record<string, IncubationStageKey> = {
  world_variable: 'world',
  gold_finger: 'gold_finger',
  character: 'characters',
  conflict: 'outline',
  plot: 'outline',
  satisfaction: 'outline',
};

export const CardDrawPanel: React.FC<CardDrawPanelProps> = ({ project, isDark: _isDark, autoSave }) => {
  const bp = project.blueprint;
  const cards = useCardPoolStore((s) => s.cards);
  const addCards = useCardPoolStore((s) => s.addCards);
  const recordCardUse = useCardPoolStore((s) => s.recordCardUse);
  const recordCardAdopt = useCardPoolStore((s) => s.recordCardAdopt);
  const promoteCard = useCardPoolStore((s) => s.promoteCard);
  const addGenerationRecord = useCardPoolStore((s) => s.addGenerationRecord);
  const { message: messageApi } = AntdApp.useApp();

  const [mode, setMode] = useState<'random' | 'associated'>('associated');
  const [aiResult, setAiResult] = useState<{ cards: DrawCardItem[]; fusion: string; warnings: string[]; degraded?: boolean } | null>(null);
  const [localPlans, setLocalPlans] = useState<CardPlan[] | null>(null);
  const [fused, setFused] = useState<{ cards: PoolCard[]; notes: string; aiNotes?: string } | null>(null);
  const [loading, setLoading] = useState<'ai' | 'local' | 'fuse' | null>(null);

  /** 可抽卡池：可用层 + 用户层（种子/素材/候选需流转后才能被抽中） */
  const drawablePool = useMemo(
    () => cards.filter((c) => c.layer === 'available' || c.layer === 'user'),
    [cards]
  );

  const anchors = useMemo(
    () => ({ channel: bp.channel, category: bp.category, genres: bp.core_genres, tags: bp.key_tags }),
    [bp.channel, bp.category, bp.core_genres, bp.key_tags]
  );

  const drawParams = useCallback(
    (groupCount: number): DrawParams => ({
      mode,
      anchors,
      count: 5,
      groupCount,
    }),
    [mode, anchors]
  );

  /**
   * 卡池为空时自助补卡：直接调 AI 生成一批卡片入库，
   * 避免「可用池为空」变成死路（用户只能干等种子卡）。
   */
  const handleFillPool = useCallback(async () => {
    setLoading('ai');
    try {
      const res = await fetchPoolSource('ai', anchors, {}, []);
      const gen = res?.cards ?? [];
      if (gen.length === 0) {
        messageApi.warning('AI 未返回卡片，请稍后重试或到「创作来源」补充素材');
        return;
      }
      await addCards(
        gen.map((c) => ({
          category: (c.category ?? 'plot') as CardCategory,
          title: c.title || '未命名卡片',
          content: c.content || '',
          source: 'ai_generated' as const,
          layer: 'available' as const,
          weight: 1,
        }))
      );
      messageApi.success(`已补入 ${gen.length} 张卡片，现在可以抽卡了`);
    } catch {
      messageApi.error('补卡失败，请检查后端与模型配置后重试');
    } finally {
      setLoading(null);
    }
  }, [anchors, addCards, messageApi]);

  /** AI 抽卡（后端 LLM） */
  const handleAiDraw = useCallback(async () => {
    if (drawablePool.length === 0) {
      messageApi.warning('可用池为空，请先在下方「动态卡池」补充卡片或等待种子卡初始化');
      return;
    }
    setLoading('ai');
    setLocalPlans(null);
    setFused(null);
    try {
      const res = await aiDraw(
        anchors,
        drawablePool.map((c) => ({ id: c.id, category: c.category, title: c.title, content: c.content })),
        5,
        mode
      );
      if (res) {
        setAiResult({ cards: res.cards, fusion: res.fusion, warnings: res.conflict_warnings, degraded: res.degraded });
        // 仅记录本次实际抽中的卡片使用次数（按 id 或 title 匹配）
        const drawnTitles = new Set(res.cards.map((c) => c.title));
        const drawnIds = new Set(res.cards.map((c) => (c as { id?: string }).id).filter(Boolean));
        drawablePool
          .filter((c) => drawnIds.has(c.id) || drawnTitles.has(c.title))
          .forEach((c) => void recordCardUse(c.id));
        void addGenerationRecord({
          kind: 'draw',
          project_id: project.project_id,
          input: `AI 抽卡（${mode === 'random' ? '完全随机' : '关联随机'}），锚点 ${JSON.stringify(anchors)}`,
          output: res.fusion.slice(0, 200),
        });
      } else {
        messageApi.warning('AI 抽卡失败，可尝试「本地组合」');
      }
    } finally {
      setLoading(null);
    }
  }, [drawablePool, anchors, mode, project.project_id, addGenerationRecord, recordCardUse, messageApi]);

  /** 本地组合（cardEngine 纯函数，多组对比） */
  const handleLocalDraw = useCallback(() => {
    if (drawablePool.length === 0) {
      messageApi.warning('可用池为空，请先补充卡片');
      return;
    }
    setLoading('local');
    setAiResult(null);
    setFused(null);
    const plans = drawPlans(drawablePool, drawParams(3));
    setLocalPlans(plans);
    const usedIds = new Set(plans.flatMap((p) => p.cards.map((c) => c.id)));
    usedIds.forEach((id) => void recordCardUse(id));
    void addGenerationRecord({
      kind: 'draw',
      project_id: project.project_id,
      input: `本地组合（${mode === 'random' ? '完全随机' : '关联随机'}）`,
      output: plans.map((p) => p.cards.map((c) => c.title).join('+')).join(' | '),
    });
    setLoading(null);
  }, [drawablePool, drawParams, mode, project.project_id, addGenerationRecord, recordCardUse, messageApi]);

  /** 多方案融合：本地抽 3 组 → 基础合并 + AI 融合解释 */
  const handleFuse = useCallback(async () => {
    if (drawablePool.length === 0) {
      messageApi.warning('可用池为空，请先补充卡片');
      return;
    }
    setLoading('fuse');
    setAiResult(null);
    try {
      const plans = drawPlans(drawablePool, drawParams(3));
      const merged = fusePlans(plans);
      const ai = await aiFuse(
        plans.map((p) => ({ cards: p.cards.map((c) => ({ title: c.title, category: c.category })) })),
        anchors
      );
      setFused({ cards: merged.cards, notes: ai ? `${ai.notes}${ai.fusion ? `\n${ai.fusion}` : ''}` : merged.notes });
      void addGenerationRecord({
        kind: 'fuse',
        project_id: project.project_id,
        input: '多方案融合（3 组）',
        output: merged.cards.map((c) => c.title).join('+'),
      });
    } finally {
      setLoading(null);
    }
  }, [drawablePool, drawParams, anchors, project.project_id, addGenerationRecord, messageApi]);

  /** 采纳整组（AI 结果 / 融合结果）：一次性合并各阶段 patch 写入 + 记录反馈 + 升入用户池 */
  const handleAdoptCards = useCallback(
    (items: Array<{ category: string; title: string; content: string }>, adoptIds: string[]) => {
      // 按目标阶段聚合
      const byStage = new Map<IncubationStageKey, string[]>();
      items.forEach((item) => {
        const stage = CARD_TO_STAGE[item.category] ?? 'world';
        const text = `【${cardCategoryLabel(item.category as never)}】${item.title}：${item.content}`;
        byStage.set(stage, [...(byStage.get(stage) ?? []), text]);
      });
      if (byStage.size === 0) {
        messageApi.warning('没有可写入的阶段内容');
        return;
      }
      const now = new Date().toISOString();
      const nextAiContent = { ...project.ai_content };
      const nextUserVersions = { ...(project.user_versions ?? {}) };
      byStage.forEach((lines, stage) => {
        const joined = lines.join('\n');
        const hasExisting = Boolean(project.ai_content[stage]?.generated || project.ai_versions?.[stage]?.length);
        if (!hasExisting) {
          nextAiContent[stage] = {
            ...nextAiContent[stage],
            generated: joined,
            accepted: joined,
          };
          nextUserVersions[stage] = [
            ...(nextUserVersions[stage] ?? []),
            {
              id: `uv_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`,
              source: 'adopt_draw',
              content: joined,
              created_at: now,
            },
          ];
        } else {
          nextAiContent[stage] = {
            ...nextAiContent[stage],
            generated: `${project.ai_content[stage]?.generated ?? ''}\n${joined}`.trim(),
          };
        }
      });
      autoSave.schedule(
        {
          ai_content: nextAiContent,
          user_versions: nextUserVersions,
        },
        { flush: true }
      );
      adoptIds.forEach((id) => {
        void recordCardAdopt(id, project.project_id);
        void promoteCard(id, 'user');
      });
      messageApi.success('方案已采纳：卡片写入对应阶段的 AI 版本（可在各阶段查看/采纳）');
    },
    [project, autoSave, recordCardAdopt, promoteCard, messageApi]
  );

  const cardTag = (title: string, category: string) => (
    <Tooltip title={category}>
      <Tag
        color={category === 'world_variable' || category === 'gold_finger' ? 'purple' : category === 'character' ? 'blue' : 'geekblue'}
        style={{ fontSize: 12, margin: 0 }}
      >
        {title}
      </Tag>
    </Tooltip>
  );

  return (
    <section
      style={{
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface-card)',
        padding: '14px 16px 16px',
      }}
      aria-label="AI 抽卡引擎"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
        <BulbOutlined style={{ color: 'var(--ds-primary)' }} />
        <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>AI 抽卡引擎</span>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          世界变量 / 金手指 / 人物 / 冲突 / 剧情 / 爽点 灵感组合
        </span>
        <Tag icon={<DatabaseOutlined />} style={{ margin: 0, fontSize: 11 }}>
          可抽卡 {drawablePool.length} 张
        </Tag>
      </div>

      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', marginBottom: 8 }}>
        <Radio.Group
          value={mode}
          onChange={(e) => setMode(e.target.value as 'random' | 'associated')}
          size="small"
          optionType="button"
          buttonStyle="solid"
          options={[
            { label: '关联随机', value: 'associated' },
            { label: '完全随机', value: 'random' },
          ]}
        />
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
          锚点：{anchors.channel ? `${anchors.channel} / ` : ''}
          {anchors.category || '未选分类'} · {anchors.genres.join('、') || '未选流派'} · {anchors.tags.join('、') || '未选标签'}
        </span>
      </div>

      {drawablePool.length === 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 10, borderRadius: 8 }}
          description={
            <span style={{ fontSize: 12 }}>
              可用卡池为空（{cards.length} 张卡片中无可抽层）。没有卡片就抽不了卡。
            </span>
          }
          action={
            <Button size="small" type="primary" loading={loading === 'ai'} onClick={handleFillPool}>
              AI 生成一批卡片
            </Button>
          }
        />
      )}

      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
        <Button type="primary" icon={<ThunderboltOutlined />} loading={loading === 'ai'} onClick={handleAiDraw}>
          AI 抽卡（融合解释）
        </Button>
        <Button icon={<BulbOutlined />} loading={loading === 'local'} onClick={handleLocalDraw}>
          本地组合 3 组
        </Button>
        <Button icon={<MergeCellsOutlined />} loading={loading === 'fuse'} onClick={handleFuse}>
          多方案融合
        </Button>
      </div>

      {/* AI 抽卡结果 */}
      {aiResult && (
        <div style={{ borderRadius: 10, border: '1px solid var(--ds-primary-border)', background: 'var(--ds-primary-bg)', padding: '12px 14px', marginBottom: 10 }}>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
            {aiResult.cards.map((c, i) => (
              <Tooltip key={i} title={c.content}>
                <span>{cardTag(c.title, c.category)}</span>
              </Tooltip>
            ))}
          </div>
          {aiResult.fusion && (
            <div style={{ fontSize: 12, color: 'var(--ds-primary)', lineHeight: 1.7, whiteSpace: 'pre-line' }}>
              💡 {aiResult.fusion}
            </div>
          )}
          {aiResult.warnings.length > 0 && (
            <div style={{ marginTop: 6, fontSize: 11.5, color: 'var(--ds-error)' }}>
              ⚠️ {aiResult.warnings.join('；')}
            </div>
          )}
          {aiResult.degraded && (
            <div style={{ marginTop: 4, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
              （AI 服务暂不可用，以上为规则模板评估）
            </div>
          )}
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 8 }}>
            <Button size="small" type="primary" icon={<CheckOutlined />} onClick={() => handleAdoptCards(aiResult.cards, [])}>
              采纳此方案
            </Button>
          </div>
        </div>
      )}

      {/* 本地组合结果 */}
      {localPlans && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 10 }}>
          {localPlans.map((plan) => (
            <div key={plan.id} style={{ borderRadius: 10, border: '1px solid var(--ds-border)', padding: '10px 12px', background: 'var(--ds-surface-elevated)' }}>
              <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', alignItems: 'center', marginBottom: 6 }}>
                {plan.cards.map((c) => (
                  <Tooltip key={c.id} title={c.content}>
                    <span>{cardTag(c.title, c.category)}</span>
                  </Tooltip>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 12, fontSize: 11, color: 'var(--ds-text-secondary)', alignItems: 'center', flexWrap: 'wrap' }}>
                <span>关联 {plan.metrics.relevance}</span>
                <span>新颖 {plan.metrics.novelty}</span>
                <Tag color={plan.metrics.conflictRisk === '低' ? 'green' : plan.metrics.conflictRisk === '中' ? 'orange' : 'red'} style={{ margin: 0, fontSize: 10.5 }}>
                  冲突 {plan.metrics.conflictRisk}
                </Tag>
                <span style={{ flex: 1 }} />
                <Button size="small" type="primary" ghost icon={<CheckOutlined />} onClick={() => handleAdoptCards(plan.cards.map((c) => ({ category: c.category, title: c.title, content: c.content })), plan.cards.map((c) => c.id))} style={{ fontSize: 11 }}>
                  采用
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 融合结果 */}
      {fused && (
        <div style={{ borderRadius: 10, border: '1px solid var(--ds-success-border)', background: 'var(--ds-success-bg)', padding: '12px 14px', marginBottom: 10 }}>
          <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginBottom: 8 }}>
            {fused.cards.map((c) => (
              <Tooltip key={c.id} title={c.content}>
                <span>{cardTag(c.title, c.category)}</span>
              </Tooltip>
            ))}
          </div>
          <div style={{ fontSize: 12, color: 'var(--ds-success)', lineHeight: 1.7, whiteSpace: 'pre-line' }}>
            🔀 {fused.notes}
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 8 }}>
            <Button size="small" type="primary" icon={<CheckOutlined />} onClick={() => handleAdoptCards(fused.cards.map((c) => ({ category: c.category, title: c.title, content: c.content })), fused.cards.map((c) => c.id))} style={{ background: 'var(--ds-success)', borderColor: 'var(--ds-success)' }}>
              采纳融合方案
            </Button>
          </div>
        </div>
      )}

      {!aiResult && !localPlans && !fused && (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={<span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>从卡池抽取创作灵感组合，可整组采纳写入对应阶段的 AI 版本</span>}
          style={{ margin: '4px 0' }}
        />
      )}

      <Alert
        type="info"
        showIcon
        description="抽中卡片会记录使用次数；「采用/采纳」会把卡片写入对应阶段 AI 版本并升入用户池（反馈闭环）。权重公式/评级等算法未冻结，当前为可替换的基础实现。"
        style={{ borderRadius: 8, padding: '6px 12px', fontSize: 11.5 }}
      />
    </section>
  );
};

export default CardDrawPanel;
