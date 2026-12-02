/**
 * AIThesisExplorer - AI 选题探索（作品孵化中心「分类与标签」联动模块）
 *
 * 关联随机组合三种模式（方案三）：
 * - 完全随机：全词库盲选，灵感爆破
 * - 关联随机（默认）：随机种子 → 沿关联图谱（强/中/弱）扩展，搭配自洽
 * - 定向随机：以已锁定流派/标签为锚点生成组合（🔒）
 *
 * 结果卡片包含：流派+标签组合、组合指标（市场关联度/新颖度/内部关联度/冲突风险）、
 * 来源依据（用户手动选择/AI扫榜推荐/排行榜数据/关联随机/AI综合推荐）、
 * AI 解释（为什么推荐/市场容量/新颖度/冲突规避）与参考样本数。
 * 「采用此方案」将组合写入作品蓝图（分类与标签 + 来源依据 + AI 评估）。
 *
 * 市场联动：市场特征关联库（ranking_books 榜单统计）注入引擎权重，
 * 使推荐随真实榜单热度浮动；后端不可用时降级为静态词库权重。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { App as AntdApp, Button, Radio, Tag, Spin, Progress, Alert, Tooltip, Empty } from 'antd';
import {
  ThunderboltOutlined,
  CheckOutlined,
  LockOutlined,
  ReloadOutlined,
  DatabaseOutlined,
} from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { channelName, type ChannelKey } from '@/constants/creationLexicon';
import {
  generateCombinations,
  describeParams,
  type ThesisCombination,
  type ThesisMode,
  type ThesisParams,
} from '@/utils/thesisEngine';
import { fetchMarketHeat, explainThesis, type ExplainResult } from '@/api/thesis';

interface AIThesisExplorerProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

const MODE_OPTIONS: Array<{ value: ThesisMode; label: string; desc: string }> = [
  { value: 'pure_random', label: '完全随机', desc: '全词库盲选，灵感爆破' },
  { value: 'associated', label: '关联随机', desc: '图谱驱动，搭配自洽（默认）' },
  { value: 'directed', label: '定向随机', desc: '围绕已锁定项生成' },
];

const CARD_STYLE = (_isDark?: boolean) => ({
  borderRadius: 10,
  border: '1px solid var(--ds-border)',
  background: 'var(--ds-surface)',
  padding: '12px 14px',
});

/** 解析后端 LLM 解释 JSON（失败时整段展示原始文本） */
function parseExplanation(raw: string): { why: string; market: string; novelty: string; conflict: string } {
  try {
    const obj = JSON.parse(raw);
    if (obj && typeof obj === 'object') {
      return {
        why: String(obj.why ?? ''),
        market: String(obj.market ?? ''),
        novelty: String(obj.novelty ?? ''),
        conflict: String(obj.conflict ?? ''),
      };
    }
  } catch {
    /* 非 JSON 时按纯文本整段展示 */
  }
  return { why: raw, market: '', novelty: '', conflict: '' };
}

export const AIThesisExplorer: React.FC<AIThesisExplorerProps> = ({
  project,
  isDark: _isDark,
  autoSave,
}) => {
  const bp = project.blueprint;
  const channel = bp.channel as ChannelKey | '';
  const { message: messageApi } = AntdApp.useApp();

  const [mode, setMode] = useState<ThesisMode>('associated');
  const [results, setResults] = useState<ThesisCombination[] | null>(null);
  const [generating, setGenerating] = useState(false);
  /** 每个组合的 AI 解释：'loading' | ExplainResult | 'failed' | null */
  const [explanations, setExplanations] = useState<Record<string, ExplainResult | 'loading' | 'failed' | null>>({});
  /** 结果区锚点：生成后自动滚动到结果，避免「点了没反应」的错觉 */
  const resultsRef = useRef<HTMLDivElement | null>(null);
  /** 市场特征关联库：{ 节点名: 热度 }（仅保留与词库同名的节点） */
  const [marketHeat, setMarketHeat] = useState<Record<string, number>>({});
  const [sampleCount, setSampleCount] = useState(0);
  const [marketUpdatedAt, setMarketUpdatedAt] = useState('');
  const [marketBooks, setMarketBooks] = useState(0);
  const [marketLoading, setMarketLoading] = useState(false);

  /** 加载市场特征关联库（排行榜 → 选题联动；失败静默降级静态权重） */
  const loadMarketHeat = useCallback(async () => {
    if (marketLoading) return;
    setMarketLoading(true);
    try {
      const data = await fetchMarketHeat();
      if (data && data.hot_tags && Array.isArray(data.hot_tags)) {
        const heatMap: Record<string, number> = {};
        data.hot_tags.forEach((t) => {
          if (t && typeof t.name === 'string') heatMap[t.name] = t.heat;
        });
        setMarketHeat(heatMap);
        setSampleCount(Number(data.sample_count) || 0);
        setMarketUpdatedAt(data.updated_at ?? '');
        setMarketBooks(Number(data.books_count) || 0);
      }
    } catch (err) {
      console.warn('市场特征关联库加载失败（使用静态词库权重）:', err);
    } finally {
      setMarketLoading(false);
    }
  }, [marketLoading]);

  useEffect(() => {
    loadMarketHeat();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** 生成组合：引擎同步产出 + AI 解释异步补充 */
  const handleGenerate = useCallback(() => {
    const params: ThesisParams = {
      mode,
      channel,
      category: bp.category,
      lockedGenres: bp.core_genres,
      lockedTags: bp.key_tags,
      genreCount: 3,
      tagCount: 4,
      marketHeat,
      sampleCount,
    };
    setGenerating(true);
    setExplanations({});
    // 引擎为纯函数，同步生成 3 组（含锁定/图谱/市场权重）
    const combos = generateCombinations(params, 3);
    setResults(combos);
    setGenerating(false);
    // 结果已出：滚动到结果区，否则用户在长页面里看不到变化，以为「点了没反应」
    if (combos.length > 0) {
      window.setTimeout(() => resultsRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 80);
    } else {
      messageApi.warning('没有生成任何组合：请确认已选择频道与分类，或换一个分类再试');
    }

    // 逐组异步请求 AI 解释（300s 超时客户端）
    combos.forEach((combo) => {
      setExplanations((prev) => ({ ...prev, [combo.id]: 'loading' }));
      explainThesis({
        channel: channelName(channel),
        category: bp.category,
        genres: combo.genres,
        tags: combo.tags,
        market_affinity: combo.metrics.marketAffinity,
        novelty: combo.metrics.novelty,
        conflict_risk: combo.metrics.conflictRisk,
        related_score: combo.metrics.relatedScore,
        sample_count: combo.metrics.sampleCount,
        mode: mode === 'pure_random' ? '完全随机' : mode === 'associated' ? '关联随机' : '定向随机',
      })
        .then((res) => {
          setExplanations((prev) => ({ ...prev, [combo.id]: res }));
        })
        .catch(() => {
          // 不再静默：标记失败，UI 上给出原因与重试入口
          setExplanations((prev) => ({ ...prev, [combo.id]: 'failed' }));
        });
    });
  }, [mode, channel, bp.category, bp.core_genres, bp.key_tags, marketHeat, sampleCount]);

  /** 采用此方案：写入分类与标签（含来源依据 + AI 评估） */
  const handleAdopt = useCallback(
    (combo: ThesisCombination) => {
      const explanation = explanations[combo.id];
      const aiText =
        explanation && explanation !== 'loading' && explanation !== 'failed' && explanation.explanation
          ? explanation.explanation
          : '';
      autoSave.schedule(
        {
          blueprint: {
            channel,
            category: bp.category,
            core_genres: combo.genres,
            key_tags: combo.tags,
            genre:
              channel && bp.category
                ? `${channelName(channel)}-${bp.category}`
                : '',
            thesis_source: combo.sources.join(' + '),
          } as IncubationProject['blueprint'],
          ai_content: {
            ...project.ai_content,
            category: {
              ...project.ai_content.category,
              generated: aiText || project.ai_content.category?.generated,
            },
          },
        },
        { flush: true }
      );
      messageApi.success(`已采用方案：${combo.genres.join('、')}`);
    },
    [autoSave, bp.category, channel, explanations, messageApi, project.ai_content]
  );

  const paramSummary = useMemo(() => describeParams({ mode, channel, category: bp.category, lockedGenres: bp.core_genres, lockedTags: bp.key_tags }), [mode, channel, bp.category, bp.core_genres, bp.key_tags]);
  const lockedCount = bp.core_genres.length + bp.key_tags.length;

  return (
    <section
      style={{
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        padding: '14px 16px 16px',
      }}
      aria-label="AI 选题探索（关联随机组合）"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
        <ThunderboltOutlined style={{ color: 'var(--ds-accent)' }} />
        <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
          AI 选题探索
        </span>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          关联随机组合 · 由关联图谱驱动
        </span>
        {marketLoading ? (
          <Spin size="small" />
        ) : marketBooks > 0 ? (
          <Tooltip title={`榜单样本 ${marketBooks} 本 · 更新于 ${marketUpdatedAt}`}>
            <Tag icon={<DatabaseOutlined />} color="green" style={{ margin: 0, fontSize: 11 }}>
              榜单样本 {marketBooks} 本
            </Tag>
          </Tooltip>
        ) : (
          <Tag style={{ margin: 0, fontSize: 11 }} color="default">
            未接入榜单数据（静态词库权重）
          </Tag>
        )}
      </div>

      {/* 模式切换 + 参数区 */}
      <div
        style={{
          display: 'flex',
          gap: 12,
          flexWrap: 'wrap',
          alignItems: 'flex-start',
          marginBottom: 10,
        }}
      >
        <Radio.Group
          value={mode}
          onChange={(e) => setMode(e.target.value as ThesisMode)}
          size="small"
          optionType="button"
          buttonStyle="solid"
          options={MODE_OPTIONS.map((m) => ({ label: m.label, value: m.value }))}
        />
        <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', paddingTop: 3, flex: 1, minWidth: 160 }}>
          {MODE_OPTIONS.find((m) => m.value === mode)?.desc}
          {lockedCount > 0 && (
            <Tag icon={<LockOutlined />} color="purple" style={{ marginLeft: 8 }}>
              已锁定 {lockedCount} 项
            </Tag>
          )}
        </div>
        <Button
          type="primary"
          size="small"
          icon={<ReloadOutlined />}
          loading={generating}
          onClick={handleGenerate}
          style={{ background: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
        >
          生成组合（3 组）
        </Button>
      </div>

      {paramSummary && (
        <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 10 }}>
          生成范围：{paramSummary}
        </div>
      )}

      {/* 结果区 */}
      {results === null ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={
            <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
              点击「生成组合」探索流派 × 标签的市场化搭配，可「采用此方案」写入分类与标签
            </span>
          }
          style={{ margin: '8px 0' }}
        />
      ) : (
        <div ref={resultsRef} style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {results.map((combo, idx) => {
            const exp = explanations[combo.id];
            const parsed = exp && exp !== 'loading' && exp !== 'failed' && exp.explanation ? parseExplanation(exp.explanation) : null;
            return (
              <div key={combo.id} style={CARD_STYLE()}>
                {/* 头部：序号 + 指标 */}
                <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 8, flexWrap: 'wrap' }}>
                  <span
                    style={{
                      width: 22, height: 22, borderRadius: 11,
                      background: 'var(--ds-accent)', color: 'var(--ds-text-inverse)',
                      display: 'flex', alignItems: 'center', justifyContent: 'center',
                      fontSize: 12, fontWeight: 600, flexShrink: 0,
                    }}
                  >
                    {idx + 1}
                  </span>
                  <Tooltip title="市场关联度（静态词库权重 × 榜单热度）">
                    <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                      市场关联
                      <Progress
                        percent={combo.metrics.marketAffinity}
                        size="small"
                        strokeColor="var(--ds-accent)"
                        format={(p) => `${p}`}
                        style={{ width: 70, margin: '0 2px' }}
                      />
                    </span>
                  </Tooltip>
                  <Tooltip title="组合新颖度（新套路高）">
                    <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                      新颖度
                      <Progress
                        percent={combo.metrics.novelty}
                        size="small"
                        strokeColor="var(--ds-warning)"
                        format={(p) => `${p}`}
                        style={{ width: 70, margin: '0 2px' }}
                      />
                    </span>
                  </Tooltip>
                  <Tooltip title="组合内部关联度（强/中/弱关联加权）">
                    <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                      关联度
                      <Progress
                        percent={combo.metrics.relatedScore}
                        size="small"
                        strokeColor="var(--ds-success)"
                        format={(p) => `${p}`}
                        style={{ width: 70, margin: '0 2px' }}
                      />
                    </span>
                  </Tooltip>
                  <Tag
                    color={combo.metrics.conflictRisk === '低' ? 'green' : combo.metrics.conflictRisk === '中' ? 'orange' : 'red'}
                    style={{ margin: 0 }}
                  >
                    冲突 {combo.metrics.conflictRisk}
                  </Tag>
                  <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', flex: 1, textAlign: 'right' }}>
                    参考样本 {combo.metrics.sampleCount} 本
                  </span>
                </div>

                {/* 组合内容 */}
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 6 }}>
                  {combo.genres.map((g) => (
                    <Tag key={`g_${g}`} color="blue" style={{ fontSize: 12.5, padding: '1px 10px' }}>
                      {g}
                    </Tag>
                  ))}
                  {combo.tags.map((t) => (
                    <Tag key={`t_${t}`} color="cyan" style={{ fontSize: 12 }}>
                      {t}
                    </Tag>
                  ))}
                </div>

                {/* 来源依据 */}
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                  <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)', paddingTop: 2 }}>
                    来源：
                  </span>
                  {combo.sources.map((s) => (
                    <Tag key={s} color="purple" style={{ fontSize: 10.5, margin: 0 }}>
                      {s}
                    </Tag>
                  ))}
                </div>

                {/* AI 解释 */}
                {exp === 'loading' ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                    <Spin size="small" /> AI 正在评估该组合…
                  </div>
                ) : exp === 'failed' ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                      AI 解释获取失败（不影响采用本方案）
                    </span>
                    <Button size="small" type="link" onClick={handleGenerate} style={{ fontSize: 11.5, padding: 0 }}>
                      重新生成
                    </Button>
                  </div>
                ) : exp ? (
                  <div
                    style={{
                      fontSize: 12,
                      color: 'var(--ds-text-secondary)',
                      background: 'var(--ds-surface-selected)',
                      borderRadius: 8,
                      padding: '8px 10px',
                      lineHeight: 1.7,
                    }}
                  >
                    {parsed && parsed.why && (
                      <div>
                        <b style={{ color: 'var(--ds-accent)' }}>为什么推荐：</b>
                        <div style={{ whiteSpace: 'pre-line' }}>{parsed.why}</div>
                      </div>
                    )}
                    {parsed?.market && <div style={{ marginTop: 4 }}>📊 {parsed.market}</div>}
                    {parsed?.novelty && <div style={{ marginTop: 2 }}>✨ {parsed.novelty}</div>}
                    {parsed?.conflict && <div style={{ marginTop: 2 }}>⚠️ {parsed.conflict}</div>}
                    {exp.degraded && (
                      <div style={{ marginTop: 4, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                        （AI 服务暂不可用，以上为规则模板评估）
                      </div>
                    )}
                  </div>
                ) : (
                  <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                    AI 解释获取失败（不影响采用本方案）
                  </div>
                )}

                <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 8 }}>
                  <Button
                    type="primary"
                    size="small"
                    icon={<CheckOutlined />}
                    onClick={() => handleAdopt(combo)}
                    style={{ background: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
                  >
                    采用此方案
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {results !== null && (
        <div style={{ marginTop: 8 }}>
          <Alert
            type="info"
            showIcon
            description="「采用此方案」将把组合写入上方「分类与标签」，并保留来源依据与 AI 评估；生成范围随频道的锁定项实时变化。"
            style={{ borderRadius: 8, padding: '6px 12px', fontSize: 11.5 }}
          />
        </div>
      )}
    </section>
  );
};

export default AIThesisExplorer;
