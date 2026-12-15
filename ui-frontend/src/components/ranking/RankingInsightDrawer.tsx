import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Button, DatePicker, Divider, Empty, Modal, Segmented, Select, Space, Spin, Tag, Typography, message,
} from 'antd';
import { panelWidth } from '@/design-system/layout/panelBounds';
import { CopyOutlined, RobotOutlined } from '@ant-design/icons';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import dayjs from 'dayjs';
import { ensureModelReady } from '../../lib/modelReadyGuard';
import { useSettingsStore } from '../../stores/useSettingsStore';
import {
  getBoardStats,
  getBoardInsight,
  getTrendAnalysis,
  getHistoryByDate,
  getTrendReportsHistory,
  type BoardStatsResponse,
} from '../../services/rankingApi';

const { Text, Title } = Typography;

export interface RankingInsightDrawerProps {
  open: boolean;
  onClose: () => void;
  platform: string;
  rankType: string;
  gender: string;
  /** '' = 跨分类全局口径（与 GET /ranking/{platform} 一致） */
  category: string;
  title: string;
  modelId?: string;
}

type DrawerTab = 'facts' | 'insight' | 'history';

function formatHeat(n: number | undefined | null): string {
  if (typeof n !== 'number' || !Number.isFinite(n)) return '—';
  if (n >= 10000) return (n / 10000).toFixed(1) + '万';
  if (n >= 1000) return (n / 1000).toFixed(1) + '千';
  return String(n);
}

/**
 * 榜单解读共用抽屉（AI 扫榜 / 排行榜两页同一个）：
 *   数据事实（零 LLM）· AI 解读（自动生成）· 历史与趋势（历史解读 + 7/30 天趋势 + 按日期回看）。
 * 数据链路：/ranking/board-stats → /ranking/board-insight（统计 → registry 提示词 →
 * llm_helper → 引用校验，规则 C/D）。历史段自取数，两页功能完全同步。
 */
export default function RankingInsightDrawer({
  open,
  onClose,
  platform,
  rankType,
  gender,
  category,
  title,
  modelId,
}: RankingInsightDrawerProps) {
  const [boardStats, setBoardStats] = useState<BoardStatsResponse | null>(null);
  const [analysisReport, setAnalysisReport] = useState('');
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [tab, setTab] = useState<DrawerTab>('insight');
  // 抽屉级模型选择：默认跟随页面当前模型，可在解读时单独切换（切换即重解读）
  const { models } = useSettingsStore();
  const [effModel, setEffModel] = useState('');

  // 历史与趋势段（自取数；两页同源同口径）
  const [trendPeriod, setTrendPeriod] = useState<number>(7);
  const [trendData, setTrendData] = useState<Record<string, unknown> | null>(null);
  const [trendLoading, setTrendLoading] = useState(false);
  const [trendDate, setTrendDate] = useState<string>('');
  const [reports, setReports] = useState<Array<{ id?: string; analysis_date?: string; report_content?: string }>>([]);
  const [reportsLoading, setReportsLoading] = useState(false);
  const [historyDetail, setHistoryDetail] = useState<string | null>(null);
  const seqRef = useRef(0);

  const generate = useCallback(async (force: boolean) => {
    const modelReady = ensureModelReady('榜单解读');
    if (!modelReady) {
      setAnalysisReport('模型未就绪，无法生成解读。请前往「AI 工具箱 → 模型配置」配置默认模型并确保其已连接。');
      return;
    }
    const seq = ++seqRef.current;
    setAnalysisLoading(true);
    if (!force) setAnalysisReport('');
    try {
      const res = await getBoardInsight({
        platform,
        rankType,
        gender,
        category,
        model: effModel || modelId || '',
        force,
      });
      if (seq !== seqRef.current) return;
      if (res?.insight?.sections?.length) {
        setAnalysisReport(res.insight.sections.map((s) => `## ${s.title}\n\n${s.markdown}`).join('\n\n'));
        const invalid = res.insight.citation_validation?.unverifiable || [];
        if (invalid.length > 0) {
          message.warning(`解读中 ${invalid.length} 个引用未能回源到本期榜单，请以榜单数据为准`);
        }
      } else if (res?.ai_unavailable_reason === 'ai_not_configured') {
        setAnalysisReport('可在「模型配置」中配置模型后生成解读；统计数字为本地真实计算。');
      } else {
        setAnalysisReport(res?.message || '解读暂时无法生成，可点击「重新解读」重试。');
      }
    } catch {
      if (seq === seqRef.current) setAnalysisReport('解读暂时无法生成，请稍后再试。');
    } finally {
      if (seq === seqRef.current) setAnalysisLoading(false);
    }
  }, [platform, rankType, gender, category, effModel, modelId]);

  const fetchTrend = useCallback(async (period: number) => {
    const seq = ++seqRef.current;
    setTrendLoading(true);
    try {
      const data = await getTrendAnalysis({ platform, rankType, gender, category, period });
      if (seq === seqRef.current) setTrendData(data as Record<string, unknown>);
    } catch {
      if (seq === seqRef.current) message.warning('趋势分析请求失败，请稍后再试');
    } finally {
      if (seq === seqRef.current) setTrendLoading(false);
    }
  }, [platform, rankType, gender, category]);

  const fetchHistory = useCallback(async (date: string) => {
    const seq = ++seqRef.current;
    setTrendLoading(true);
    try {
      const data = await getHistoryByDate({ platform, rankType, gender, category, date });
      if (seq === seqRef.current) setTrendData({ type: 'history', date, data });
    } catch {
      if (seq === seqRef.current) {
        message.warning(`未找到 ${date} 的历史数据`);
        setTrendData(null);
      }
    } finally {
      if (seq === seqRef.current) setTrendLoading(false);
    }
  }, [platform, rankType, gender, category]);

  const fetchReports = useCallback(async () => {
    setReportsLoading(true);
    try {
      const res = await getTrendReportsHistory({ platform, category });
      setReports(Array.isArray(res?.reports) ? res.reports : []);
    } catch {
      setReports([]);
    } finally {
      setReportsLoading(false);
    }
  }, [platform, category]);

  // 打开（或换榜）时：统计先上屏、解读自动生成一次
  useEffect(() => {
    if (open) setEffModel(modelId || '');
  }, [open, modelId]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    getBoardStats({ platform, rankType, gender, category })
      .then((r) => { if (!cancelled) setBoardStats(r?.success === false ? null : r); })
      .catch(() => { if (!cancelled) setBoardStats(null); });
    void generate(false);
    return () => { cancelled = true; };
  }, [open, platform, rankType, gender, category, generate]);

  // 首次进入「历史与趋势」页签才拉历史解读（加 historyFetchedRef 阻断 reports 为空时的无限轮询死循环）
  const historyFetchedRef = useRef(false);
  useEffect(() => {
    historyFetchedRef.current = false;
  }, [platform, category]);

  useEffect(() => {
    if (open && tab === 'history' && !historyFetchedRef.current && !reportsLoading) {
      historyFetchedRef.current = true;
      void fetchReports();
    }
  }, [open, tab, reportsLoading, fetchReports]);

  // 关闭时清态，避免下次打开闪旧内容
  useEffect(() => {
    if (!open) {
      seqRef.current += 1;
      historyFetchedRef.current = false;
      setAnalysisReport('');
      setBoardStats(null);
      setTrendData(null);
      setHistoryDetail(null);
      setTab('insight');
    }
  }, [open]);

  const stats = boardStats?.stats;
  const trend = (trendData || {}) as {
    type?: string;
    date?: string;
    data?: { books?: Array<Record<string, unknown>>; total?: number };
    trend_summary?: { period_days?: number; clicks_change?: number | null; collections_change?: number; trending_up_tags?: Array<{ tag: string; change: number }>; trending_down_tags?: Array<{ tag: string; change: number }> };
    prediction?: { next_period_days?: number; predicted_clicks_change?: number | null; predicted_collections_change?: number; trending_tags?: string[]; declining_tags?: string[]; confidence?: string; note?: string };
    daily_stats?: Array<{ date: string; book_count: number; total_clicks?: number; total_collections?: number; top_tags?: Array<[string, number]> }>;
  };

  const renderFacts = () => (
    <div>
      {stats ? (
        <>
          <Space size={8} wrap>
            <Tag color="blue">在榜 {stats.book_count ?? '—'}</Tag>
            {stats.words?.median != null && (
              <Tag color="gold">字数中位 {(stats.words.median / 10000).toFixed(1)}万（n={stats.words.n}）</Tag>
            )}
            {stats.heat?.median != null && (
              <Tag color="geekblue">热度中位 {formatHeat(stats.heat.median)}（n={stats.heat.n}）</Tag>
            )}
            {stats.heat?.top3_share != null && (
              <Tag color="purple">前三占比 {Math.round(stats.heat.top3_share * 100)}%</Tag>
            )}
            {boardStats?.is_first_snapshot && <Tag>首次扫描，无对比</Tag>}
          </Space>
          {boardStats?.deltas && (
            <div style={{ marginTop: 8 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {boardStats.prev_snapshot_date ? `与 ${boardStats.prev_snapshot_date} 比：` : '与上一次比：'}
                {boardStats.deltas.new_entries_total != null ? `新上榜 ${boardStats.deltas.new_entries_total} 本` : ''}
                {boardStats.deltas.max_rise ? ` · 上升最多 ${boardStats.deltas.max_rise.name}（+${boardStats.deltas.max_rise.delta}）` : ''}
                {boardStats.deltas.dropouts_total != null ? ` · 掉出榜 ${boardStats.deltas.dropouts_total} 本` : ''}
              </Text>
            </div>
          )}
          {boardStats?.available === false && (
            <Alert
              style={{ marginTop: 8 }}
              type="info"
              showIcon
              description={boardStats.unavailable_reason === 'empty_corpus'
                ? '本地暂无该榜快照，请先同步榜单数据。'
                : `样本不足（${boardStats.sample_count ?? 0}/${boardStats.min_sample ?? 0}），统计已停用，不做解读。`}
            />
          )}
          {stats.top_tags && stats.top_tags.length > 0 && (
            <div style={{ marginTop: 8 }}>
              {stats.top_tags.slice(0, 10).map((t) => (
                <Tag key={t.tag} style={{ fontSize: 11, margin: '0 4px 4px 0' }}>{t.tag}({t.count})</Tag>
              ))}
            </div>
          )}
        </>
      ) : (
        <Empty description="统计加载中…" />
      )}
    </div>
  );

  const renderInsight = () => (
    <div style={{ fontSize: 13, lineHeight: 1.8, wordBreak: 'break-word', color: 'var(--ds-text-primary)' }}>
      {analysisLoading ? (
        <div style={{ textAlign: 'center', padding: 24 }}><Spin /></div>
      ) : analysisReport ? (
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{analysisReport}</ReactMarkdown>
      ) : (
        <Empty description="解读生成中…" />
      )}
    </div>
  );

  const renderTrendData = () => {
    if (trend.type === 'history') {
      const books = trend.data?.books || [];
      return (
        <div>
          <Title level={5} style={{ margin: '0 0 8px', fontSize: 14, color: 'var(--ds-text-primary)' }}>
            {trend.date} 历史榜单 · {books.length} 本
          </Title>
          <div style={{ maxHeight: '32vh', overflow: 'auto' }}>
            {books.map((b, i) => (
              <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '5px 0', borderBottom: '1px solid var(--ds-border)', fontSize: 12.5 }}>
                <Text style={{ width: 30, color: 'var(--ds-text-tertiary)' }}>{String(b.rank ?? i + 1)}</Text>
                <Text style={{ flex: 1, color: 'var(--ds-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {String(b.name || '')}
                </Text>
                <Text type="secondary" style={{ width: 70, textAlign: 'right' }}>{typeof b.heat === 'number' ? formatHeat(b.heat) : '—'}</Text>
                <Text type="secondary" style={{ width: 70, textAlign: 'right' }}>{typeof b.words === 'number' && b.words > 0 ? `${(b.words / 10000).toFixed(0)}万` : '—'}</Text>
              </div>
            ))}
          </div>
        </div>
      );
    }
    const ts = trend.trend_summary;
    const pred = trend.prediction;
    const daily = trend.daily_stats || [];
    return (
      <div>
        {ts && (
          <div style={{ marginBottom: 16 }}>
            <Title level={5} style={{ margin: '0 0 8px', fontSize: 14, color: 'var(--ds-text-primary)' }}>
              趋势总结（近{ts.period_days ?? trendPeriod}天）
            </Title>
            <Space size={10} wrap>
              {typeof ts.clicks_change === 'number' && (
                <Tag color={ts.clicks_change >= 0 ? 'success' : 'error'} style={{ fontSize: 12 }}>
                  总热度变化 {ts.clicks_change >= 0 ? '+' : ''}{formatHeat(ts.clicks_change)}
                </Tag>
              )}
              <Tag color={(ts.collections_change ?? 0) >= 0 ? 'success' : 'error'} style={{ fontSize: 12 }}>
                总收藏变化 {(ts.collections_change ?? 0) >= 0 ? '+' : ''}{formatHeat(ts.collections_change)}
              </Tag>
              <Tag style={{ fontSize: 12 }}>有数据天数 {ts.period_days ?? trendPeriod} 天</Tag>
            </Space>
            {ts.trending_up_tags && ts.trending_up_tags.length > 0 && (
              <div style={{ marginTop: 8 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>上升标签：</Text>
                {ts.trending_up_tags.slice(0, 8).map((t) => (
                  <Tag key={t.tag} color="success" style={{ fontSize: 11, margin: '2px 4px 2px 0' }}>{t.tag} (+{t.change})</Tag>
                ))}
              </div>
            )}
            {ts.trending_down_tags && ts.trending_down_tags.length > 0 && (
              <div style={{ marginTop: 4 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>下降标签：</Text>
                {ts.trending_down_tags.slice(0, 8).map((t) => (
                  <Tag key={t.tag} color="error" style={{ fontSize: 11, margin: '2px 4px 2px 0' }}>{t.tag} ({t.change})</Tag>
                ))}
              </div>
            )}
          </div>
        )}
        {pred && (
          <div style={{ marginBottom: 16 }}>
            <Title level={5} style={{ margin: '0 0 8px', fontSize: 14, color: 'var(--ds-text-primary)' }}>
              趋势预测（未来{pred.next_period_days ?? 7}天）
            </Title>
            <Space size={10} wrap>
              {typeof pred.predicted_clicks_change === 'number' && (
                <Tag color={pred.predicted_clicks_change >= 0 ? 'success' : 'error'} style={{ fontSize: 12 }}>
                  预测热度 {pred.predicted_clicks_change >= 0 ? '+' : ''}{formatHeat(pred.predicted_clicks_change)}
                </Tag>
              )}
              <Tag color={(pred.predicted_collections_change ?? 0) >= 0 ? 'success' : 'error'} style={{ fontSize: 12 }}>
                预测收藏 {(pred.predicted_collections_change ?? 0) >= 0 ? '+' : ''}{formatHeat(pred.predicted_collections_change)}
              </Tag>
            </Space>
            {pred.trending_tags && pred.trending_tags.length > 0 && (
              <div style={{ marginTop: 6 }}>
                {pred.trending_tags.map((t) => <Tag key={t} color="processing" style={{ fontSize: 11, margin: '2px 4px 2px 0' }}>{t}</Tag>)}
                {pred.declining_tags?.map((t) => <Tag key={t} color="warning" style={{ fontSize: 11, margin: '2px 4px 2px 0' }}>{t}</Tag>)}
              </div>
            )}
            <div style={{ marginTop: 6 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                置信度：{pred.confidence === 'low' ? '低（数据不足）' : '中'}{pred.note ? ` · ${pred.note}` : ''}
              </Text>
            </div>
          </div>
        )}
        {daily.length > 0 && (
          <div>
            <Title level={5} style={{ margin: '0 0 8px', fontSize: 14, color: 'var(--ds-text-primary)' }}>每日数据明细</Title>
            <div style={{ maxHeight: '26vh', overflow: 'auto' }}>
              {daily.map((d) => (
                <div key={d.date} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '5px 0', borderBottom: '1px solid var(--ds-border)', fontSize: 12.5 }}>
                  <Text style={{ width: 84, color: 'var(--ds-text-primary)' }}>{d.date}</Text>
                  <Text type="secondary" style={{ width: 60 }}>{d.book_count} 本</Text>
                  {typeof d.total_clicks === 'number' && (
                    <Text type="secondary" style={{ width: 90 }}>在读 {formatHeat(d.total_clicks)}</Text>
                  )}
                  <Text type="secondary" style={{ width: 90 }}>收藏 {formatHeat(d.total_collections)}</Text>
                  <div style={{ flex: 1, overflow: 'hidden' }}>
                    {(d.top_tags || []).slice(0, 3).map((t) => (
                      <Tag key={t[0]} style={{ fontSize: 11, margin: 0 }}>{t[0]}({t[1]})</Tag>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
        {!ts && !pred && daily.length === 0 && (
          <Empty description="选择周期后生成榜单趋势，或按日期查看历史榜单。" />
        )}
      </div>
    );
  };

  const renderHistory = () => (
    <div>
      <Space size={8} wrap style={{ marginBottom: 12 }}>
        <Text style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>周期</Text>
        <Segmented
          size="small"
          value={trendPeriod}
          onChange={(v) => setTrendPeriod(v as number)}
          options={[{ label: '7天', value: 7 }, { label: '30天', value: 30 }]}
        />
        <Button
          size="small"
          type="primary"
          loading={trendLoading}
          onClick={() => void fetchTrend(trendPeriod)}
        >
          生成趋势
        </Button>
        <DatePicker
          size="small"
          allowClear
          disabledDate={(d) => d.isAfter(dayjs(), 'day')}
          onChange={(d) => setTrendDate(d ? d.format('YYYY-MM-DD') : '')}
          placeholder="按日期回看历史"
        />
        <Button size="small" disabled={!trendDate} onClick={() => trendDate && void fetchHistory(trendDate)}>
          查看历史
        </Button>
      </Space>
      <Spin spinning={trendLoading}>{trendData ? renderTrendData() : <Empty description="选择周期后生成榜单趋势，或按日期查看历史榜单。" />}</Spin>
      <Divider style={{ margin: '16px 0 10px' }} />
      <Space style={{ marginBottom: 8 }}>
        <Text strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>历史解读</Text>
        <Tag color="blue" style={{ fontSize: 11 }}>{reports.length} 篇</Tag>
      </Space>
      <Spin spinning={reportsLoading} size="small">
        {reports.length === 0 ? (
          <Text type="secondary" style={{ fontSize: 12 }}>暂无历史解读，生成后自动保存在这里。</Text>
        ) : (
          <div style={{ maxHeight: 200, overflowY: 'auto' }}>
            {reports.map((r, i) => (
              <div
                key={r.id || i}
                onClick={() => setHistoryDetail(historyDetail === r.report_content ? null : (r.report_content || null))}
                style={{ padding: '8px 10px', marginBottom: 6, borderRadius: 6, cursor: 'pointer', background: 'var(--ds-surface-secondary)', border: '1px solid var(--ds-border)' }}
              >
                <Text style={{ color: 'var(--ds-text-primary)', fontSize: 12.5, fontWeight: i === 0 ? 600 : 400 }}>
                  {i === 0 ? '最新' : `#${i + 1}`} · {r.analysis_date}
                </Text>
                <Text type="secondary" style={{ display: 'block', fontSize: 11, marginTop: 2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {String(r.report_content || '').replace(/[#*]/g, '').slice(0, 90)}...
                </Text>
              </div>
            ))}
            {historyDetail && (
              <div className="markdown-body" style={{ color: 'var(--ds-text-primary)', lineHeight: 1.8, fontSize: 13, padding: '10px 12px', borderRadius: 6, border: '1px solid var(--ds-border)', marginTop: 6 }}>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{historyDetail}</ReactMarkdown>
              </div>
            )}
          </div>
        )}
      </Spin>
    </div>
  );

  return (
    <Modal
      destroyOnClose={true}
      centered
      width={panelWidth(820)}
      title={
        <Space>
          <RobotOutlined style={{ color: 'var(--ds-success)' }} />
          <span>{title}</span>
        </Space>
      }
      open={open}
      onCancel={onClose}
      footer={
        <Space style={{ display: 'flex', justifyContent: 'flex-end' }}>
          <Button
            icon={<CopyOutlined />}
            disabled={!analysisReport}
            onClick={() => {
              navigator.clipboard.writeText(analysisReport);
              message.success('已复制到剪贴板');
            }}
          >
            复制解读
          </Button>
          <Button
            icon={<RobotOutlined />}
            loading={analysisLoading}
            onClick={() => void generate(true)}
          >
            重新解读
          </Button>
          <Button type="primary" onClick={onClose}>
            关闭
          </Button>
        </Space>
      }
    >
      <div style={{ marginBottom: 12, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <Segmented
          size="small"
          value={tab}
          onChange={(v) => setTab(v as DrawerTab)}
          options={[
            { label: '数据事实', value: 'facts' },
            { label: 'AI 解读', value: 'insight' },
            { label: '历史与趋势', value: 'history' },
          ]}
        />
        {tab === 'insight' && (
          <Space size={6}>
            <Text type="secondary" style={{ fontSize: 12 }}>解读模型</Text>
            <Select
              size="small"
              style={{ width: 180 }}
              value={effModel || undefined}
              placeholder="使用页面当前模型"
              allowClear
              popupMatchSelectWidth={false}
              onChange={(v) => { setEffModel(v || ''); if (open) void generate(true); }}
              options={(Array.isArray(models) ? models : []).map((m) => ({ label: m.name, value: m.id }))}
            />
          </Space>
        )}
      </div>
      {tab === 'facts' && renderFacts()}
      {tab === 'insight' && renderInsight()}
      {tab === 'history' && renderHistory()}
    </Modal>
  );
}
