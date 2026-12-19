/**
 * TopicHotspotRadarPanel.tsx — 题材潜力差额挖掘与趋势看板（网文题材 + 全网热点研究双视角）
 *
 * 深度消融进 MarketRadar 页面：
 * - 网文题材差额：基于当前榜单作品实时本地聚类评分（热度 / 拥挤度 / 蓝海差额 + 趋势折线），零额外 Token 消耗；
 * - 全网热点研究：支持输入任意日常/行业/科技/学习主题，调用后端 aiClient 生成细分赛道差额卡片看板。
 */
import React, { useEffect, useState } from 'react';
import { App as AntdApp, Button, Input, Progress, Segmented, Space, Spin, Tag, Tooltip, Typography } from 'antd';
import { EmptyState } from '@/design-system/feedback';
import {
  BulbOutlined,
  DownOutlined,
  FireOutlined,
  RadarChartOutlined,
  RightOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import client, { aiClient } from '@/api/client';
import type { RankedBook } from '@/stores/useRankingStore';

const { Text } = Typography;

export interface TopicGapCard {
  topic: string;
  stage: string;
  heatScore: number;
  crowdingScore: number;
  gapScore: number;
  bookCount?: number;
  over10kCount?: number;
  headRatio?: number | null;
  bestRank?: number;
  avgRank?: number;
  trend: number[];
  samples: string[];
  opportunity: string;
  risk: string;
}

interface BoardKpiSummary {
  totalBooks: number;
  over10kCount: number;
  over10kRate: number;
  topBook?: { title: string; readers: number; rank: number } | null;
  headConcentrationRatio?: number | null;
  topOver10kBooks?: Array<{ title: string; readers: number; rank: number }>;
}

function formatReaders(val?: number): string {
  if (!val || val <= 0) return '—';
  if (val >= 10000) return `${(val / 10000).toFixed(1)}万`;
  return String(val);
}

interface TopicHotspotRadarPanelProps {
  books: RankedBook[];
  modelId?: string;
  onSendToIncubation?: (topic: TopicGapCard) => void;
  /** 趋势入口合并：全网趋势与机会只从这里进，扫榜页不再重复摆按钮 */
  onOpenCrossPlatform?: () => void;
}

function stageTagColor(stage: string): string {
  if (stage.includes('蓝海')) return 'success';
  if (stage.includes('红海')) return 'error';
  if (stage.includes('热门')) return 'processing';
  return 'default';
}

/** 极简内联 SVG 趋势折线（零额外图表库依赖，颜色走设计系统令牌） */
const MiniSparkline: React.FC<{ points: number[]; highlight?: boolean }> = ({ points, highlight = false }) => {
  // 批1B：没有真实趋势点就不画线（原默认 [40,45,50,55,60] 编一条上升线），
  // 明示暂无历史趋势。
  if (!Array.isArray(points) || points.length < 2) {
    return (
      <Text type="secondary" style={{ fontSize: 10.5, flexShrink: 0 }}>
        暂无历史趋势
      </Text>
    );
  }
  const safe = points;
  const width = 96;
  const height = 26;
  const maxV = Math.max(...safe, 100);
  const minV = Math.min(...safe, 0);
  const span = Math.max(1, maxV - minV);
  const coords = safe
    .map((v, i) => {
      const x = (i / (safe.length - 1)) * (width - 4) + 2;
      const y = height - 3 - ((v - minV) / span) * (height - 6);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true" style={{ flexShrink: 0 }}>
      <polyline
        fill="none"
        stroke={highlight ? 'var(--ds-success)' : 'var(--ds-accent)'}
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        points={coords}
      />
    </svg>
  );
};

export const TopicHotspotRadarPanel: React.FC<TopicHotspotRadarPanelProps> = ({
  books,
  modelId,
  onSendToIncubation,
  onOpenCrossPlatform,
}) => {
  const { message } = AntdApp.useApp();
  const [expanded, setExpanded] = useState(false);
  const [mode, setMode] = useState<'novel' | 'general'>('novel');

  // 网文题材差额态
  const [novelLoading, setNovelLoading] = useState(false);
  const [novelSummary, setNovelSummary] = useState('');
  const [novelTopics, setNovelTopics] = useState<TopicGapCard[]>([]);
  const [novelKpi, setNovelKpi] = useState<BoardKpiSummary | null>(null);

  // 通用热点研究态
  const [generalQuery, setGeneralQuery] = useState('');
  const [generalLoading, setGeneralLoading] = useState(false);
  const [generalSummary, setGeneralSummary] = useState('');
  const [generalSourceNote, setGeneralSourceNote] = useState('');
  const [generalTopics, setGeneralTopics] = useState<TopicGapCard[]>([]);

  useEffect(() => {
    if (!expanded || mode !== 'novel') return;
    if (!Array.isArray(books) || books.length === 0) {
      setNovelTopics([]);
      setNovelSummary('当前榜单暂无作品，请先选择或刷新榜单。');
      return;
    }
    let cancelled = false;
    setNovelLoading(true);
    const slimBooks = books.slice(0, 80).map((b, idx) => {
      const raw = b as unknown as Record<string, unknown>;
      return {
        title: b.name,
        author: b.author,
        rank: b.rank || idx + 1,
        category: b.category,
        tags: Array.isArray(b.tags) ? b.tags : [],
        readCount: raw.readCount ?? raw.read_count ?? raw.readers ?? raw.hot ?? raw.score ?? 0,
      };
    });
    client
      .post('/market/topic-radar/novel', { books: slimBooks, topN: 12 })
      .then((res: any) => {
        if (cancelled) return;
        const payload = res?.data ?? res;
        const list = Array.isArray(payload?.topics) ? payload.topics : [];
        setNovelTopics(list);
        setNovelSummary(String(payload?.summary || ''));
        setNovelKpi(payload?.boardKpi || null);
      })
      .catch((err) => {
        if (cancelled) return;
        console.warn('[TopicHotspotRadar] 网文题材差额计算失败:', err);
        setNovelTopics([]);
      })
      .finally(() => {
        if (!cancelled) setNovelLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [expanded, mode, books]);

  const handleMineGeneral = async () => {
    const q = generalQuery.trim();
    if (!q) {
      message.warning('请输入想要挖掘的热点或行业主题');
      return;
    }
    setGeneralLoading(true);
    try {
      const res: any = await aiClient.post('/market/topic-radar/general', {
        query: q,
        modelId: modelId || '',
      });
      const ok = res?.success !== false;
      const payload = res?.data ?? res;
      if (!ok || !Array.isArray(payload?.topics)) {
        message.warning(res?.message || '热点挖掘未返回有效结果，请稍后重试');
        return;
      }
      setGeneralTopics(payload.topics);
      setGeneralSummary(String(payload.summary || ''));
      setGeneralSourceNote(String(payload.source_note || payload.sourceNote || ''));
    } catch (err) {
      console.warn('[TopicHotspotRadar] 全网热点挖掘失败:', err);
      message.warning('热点挖掘暂时不可用，请检查模型配置后重试');
    } finally {
      setGeneralLoading(false);
    }
  };

  const activeTopics = mode === 'novel' ? novelTopics : generalTopics;
  const activeSummary = mode === 'novel' ? novelSummary : generalSummary;
  const isLoading = mode === 'novel' ? novelLoading : generalLoading;

  return (
    <div
      data-testid="topic-hotspot-radar"
      style={{
        marginBottom: 14,
        borderRadius: 10,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        overflow: 'hidden',
      }}
    >
      {/* 紧凑折叠头部 */}
      <div
        role="button"
        tabIndex={0}
        onClick={() => setExpanded((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            setExpanded((v) => !v);
          }
        }}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          padding: '10px 14px',
          cursor: 'pointer',
          userSelect: 'none',
          borderBottom: expanded ? '1px solid var(--ds-border)' : 'none',
        }}
      >
        <Space size={8} align="center" wrap>
          {expanded ? <DownOutlined style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }} /> : <RightOutlined style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }} />}
          <RadarChartOutlined style={{ color: 'var(--ds-accent)', fontSize: 15 }} />
          <Text strong style={{ fontSize: 13.5, color: 'var(--ds-text-primary)' }}>
            题材潜力
          </Text>
          {!expanded && (
            <Text type="secondary" style={{ fontSize: 12 }}>
              热度高、写的人少的题材
            </Text>
          )}
        </Space>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }} onClick={(e) => e.stopPropagation()}>
          {onOpenCrossPlatform && (
            <Button size="small" type="link" style={{ padding: 0 }} onClick={onOpenCrossPlatform}>
              全网趋势与机会 →
            </Button>
          )}
          {expanded && (
            <Segmented
              size="small"
              value={mode}
              onChange={(val) => setMode(val as 'novel' | 'general')}
              options={[
                { label: '网文题材', value: 'novel' },
                { label: '全网热点', value: 'general' },
              ]}
            />
          )}
        </div>
      </div>

      {expanded && (
        <div style={{ padding: '12px 14px' }}>
          {mode === 'general' && (
            <div style={{ display: 'flex', gap: 8, marginBottom: 12, flexWrap: 'wrap' }}>
              <Input
                value={generalQuery}
                onChange={(e) => setGeneralQuery(e.target.value)}
                onPressEnter={() => void handleMineGeneral()}
                placeholder="输入任意行业、科技、商业或内容主题（如：AI Agent、短剧出海、银发经济、个人副业）..."
                prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)' }} />}
                style={{ flex: 1, minWidth: 260 }}
              />
              <Button
                type="primary"
                icon={<FireOutlined />}
                loading={generalLoading}
                onClick={() => void handleMineGeneral()}
              >
                挖掘潜力差额
              </Button>
            </div>
          )}

          {mode === 'novel' && novelKpi && novelKpi.totalBooks > 0 && (
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                gap: 12,
                padding: '8px 12px',
                marginBottom: 10,
                borderRadius: 8,
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-surface)',
                fontSize: 12,
              }}
            >
              <span>
                <Text type="secondary">榜单样本：</Text>
                <Text strong>{novelKpi.totalBooks} 本</Text>
              </span>
              {novelKpi.over10kCount > 0 && (
                <span>
                  <Text type="secondary">热度破万：</Text>
                  <Text strong style={{ color: 'var(--ds-accent)' }}>
                    {novelKpi.over10kCount} 本（{novelKpi.over10kRate}%）
                  </Text>
                </span>
              )}
              {novelKpi.headConcentrationRatio != null && (
                <Tooltip title="榜首与第 5 名热度值比值（口径随平台）；≥ 5x 说明头部赢家通吃明显，中后排需强差异化突围">
                  <span>
                    <Text type="secondary">头部集中度：</Text>
                    <Text
                      strong
                      style={{
                        color: novelKpi.headConcentrationRatio >= 5
                          ? 'var(--ds-danger)'
                          : 'var(--ds-success)',
                      }}
                    >
                      {novelKpi.headConcentrationRatio}x
                    </Text>
                  </span>
                </Tooltip>
              )}
              {novelKpi.topBook?.title && (
                <span>
                  <Text type="secondary">榜首领跑：</Text>
                  <Text strong>《{novelKpi.topBook.title}》</Text>
                  {novelKpi.topBook.readers > 0 && (
                    <Text type="secondary">（热度 {formatReaders(novelKpi.topBook.readers)}）</Text>
                  )}
                </span>
              )}
            </div>
          )}

          {activeSummary && (
            <div style={{ marginBottom: 10, fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
              {activeSummary}
            </div>
          )}
          {mode === 'general' && generalTopics.length > 0 && (
            <div style={{ marginBottom: 10, fontSize: 12, color: 'var(--ds-warning)' }}>
              {generalSourceNote || '未联网核实：以下为模型基于已有知识的推测拆解，分数与案例未经实时检索验证，仅作选题参考。'}
            </div>
          )}

          <Spin spinning={isLoading}>
            {activeTopics.length === 0 ? (
              <EmptyState
                size="compact"
                icon="trending"
                title={mode === 'novel' ? '当前榜单暂无可聚类的题材数据' : '输入研究主题拆解赛道'}
                description={mode === 'novel' ? undefined : '一键拆解细分赛道的热度、拥挤度与蓝海差额'}
              />
            ) : (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))',
                  gap: 10,
                }}
              >
                {activeTopics.map((item) => {
                  const isBlue = item.stage.includes('蓝海');
                  return (
                    <div
                      key={item.topic}
                      style={{
                        padding: '10px 12px',
                        borderRadius: 8,
                        border: isBlue ? '1px solid var(--ds-success)' : '1px solid var(--ds-border)',
                        background: 'var(--ds-canvas)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 8,
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                        <Space size={6} align="center" wrap>
                          <Text strong style={{ fontSize: 13.5, color: 'var(--ds-text-primary)' }}>
                            {item.topic}
                          </Text>
                          <Tag color={stageTagColor(item.stage)} style={{ margin: 0, fontSize: 10.5 }}>
                            {item.stage}
                          </Tag>
                          {typeof item.over10kCount === 'number' && item.over10kCount > 0 && (
                            <Tag color="gold" style={{ margin: 0, fontSize: 10.5 }}>
                              破万 {item.over10kCount}
                            </Tag>
                          )}
                          {typeof item.headRatio === 'number' && item.headRatio >= 5 && (
                            <Tag color="volcano" style={{ margin: 0, fontSize: 10.5 }}>
                              头部 {item.headRatio}x
                            </Tag>
                          )}
                        </Space>
                        <MiniSparkline points={item.trend} highlight={isBlue} />
                      </div>

                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 11.5 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ width: 52, color: 'var(--ds-text-tertiary)' }}>潜力差额</span>
                          <Progress
                            percent={item.gapScore}
                            size="small"
                            showInfo={false}
                            strokeColor={isBlue ? 'var(--ds-success)' : 'var(--ds-accent)'}
                            style={{ flex: 1, margin: 0 }}
                          />
                          <Text strong style={{ width: 26, textAlign: 'right', fontSize: 11.5 }}>{item.gapScore}</Text>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ width: 52, color: 'var(--ds-text-tertiary)' }}>当前热度</span>
                          <Progress
                            percent={item.heatScore}
                            size="small"
                            showInfo={false}
                            strokeColor="var(--ds-warning)"
                            style={{ flex: 1, margin: 0 }}
                          />
                          <Text style={{ width: 26, textAlign: 'right', fontSize: 11.5 }}>{item.heatScore}</Text>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ width: 52, color: 'var(--ds-text-tertiary)' }}>拥挤度</span>
                          <Progress
                            percent={item.crowdingScore}
                            size="small"
                            showInfo={false}
                            strokeColor="var(--ds-error)"
                            style={{ flex: 1, margin: 0 }}
                          />
                          <Text style={{ width: 26, textAlign: 'right', fontSize: 11.5 }}>{item.crowdingScore}</Text>
                        </div>
                      </div>

                      {item.opportunity && (
                        <Text style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.5 }}>
                          {item.opportunity}
                        </Text>
                      )}

                      {Array.isArray(item.samples) && item.samples.length > 0 && (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                          {item.samples.map((s, idx) => (
                            <Tag key={idx} style={{ margin: 0, fontSize: 10.5 }}>
                              {s}
                            </Tag>
                          ))}
                        </div>
                      )}

                      {mode === 'novel' && onSendToIncubation && (
                        <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 'auto' }}>
                          <Tooltip title="带着该蓝海题材与切入建议前往灵感孵化">
                            <Button
                              size="small"
                              type="link"
                              icon={<BulbOutlined />}
                              style={{ padding: 0, fontSize: 12 }}
                              onClick={() => onSendToIncubation(item)}
                            >
                              送入灵感孵化
                            </Button>
                          </Tooltip>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </Spin>
        </div>
      )}
    </div>
  );
};

export default TopicHotspotRadarPanel;
