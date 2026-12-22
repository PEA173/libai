import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { useIncubationStore } from '@/stores/useIncubationStore';
import {
  Alert,
  Button,
  Card,
  Col,
  Divider,
  Row,
  Select,
  Skeleton,
  Space,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import {
  BulbOutlined,
  CopyOutlined,
  DownOutlined,
  FireOutlined,
  ReloadOutlined,
  RiseOutlined,
  SafetyCertificateOutlined,
  ThunderboltOutlined,
  UpOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import RankingSyncStamp, { describeAge, type AgeReadout } from './RankingSyncStamp';
import {
  TREND_BADGE_AI_NOT_CONFIGURED,
  TREND_BADGE_EMPTY,
  TREND_BADGE_GENERATING,
  TREND_BADGE_HEURISTIC,
  TREND_BADGE_LLM,
  TREND_BADGE_STRUCTURE_CHANGED,
  TREND_BADGE_UNKNOWN_REASON,
  TREND_BADGE_UPSTREAM_FAILED,
  TREND_FIELD_EMPTY,
  TREND_NOTE_AI_NOT_CONFIGURED,
  TREND_NOTE_EMPTY,
  TREND_NOTE_STRUCTURE_CHANGED,
  TREND_NOTE_TOO_FEW,
  TREND_NOTE_UNKNOWN_REASON,
  TREND_NOTE_UPSTREAM_FAILED,
  classifyTrendFailure,
  formatClockMinute,
  trendAiReasonCopy,
  trendBadgeTooFew,
  trendLoadFailureCopy,
} from '../../design-system/copy/plainCopy';
import {
  getCreationTrend,
  getRankingHistoryDates,
  getBoardStats,
  type CreationTrend,
  type CreationTrendInspiration,
  type BoardStatsResponse,
  type CreationTrendCandidate,
} from '../../services/rankingApi';
import { FanqieNovelDetailModal } from '../downloader/FanqieNovelDetailModal';

const { Text, Title, Paragraph } = Typography;

const COLLAPSE_KEY = 'creation-trend-collapsed';

export interface CreationTrendPanelProps {
  platform: string;
  rankType: string;
  gender: string;
  category: string;
  dataAsOf?: string;
  modelId?: string;
  /** 已合并：完整解读改为展开本报告证据/工具箱，此 prop 保留兼容旧调用方，不再另开 AI 分析 */
  onOpenFullInsight?: () => void;
}

/**
 * T-222：徽标只说四件事，且绝不含糊。
 *
 * 老实现是 sourceLabel(source)：llm→AI 生成 / heuristic→本地兜底 / **其余全部→样本不足**。
 * 调用处传的是 data?.source，数据还没到（loading）时就是 undefined ⇒ 界面直接喊
 * 「样本不足」，而该分类实际在榜 60 本 —— 这是状态撒谎，用户被假警报劝退。
 *
 * 现在的口径：
 *  - 数据未到（pending）  ⇒「生成中…」（骨架屏自己也在表达），**绝不出现「样本不足」**；
 *  - 已生成              ⇒「AI 生成」/「本地兜底」；来源未标注就不贴标签（不猜）；
 *  - 后端明确 available=false ⇒ 按 unavailable_reason 各说各的一句人话，
 *    只有 too_few_samples 才配「样本不足（N/M 本）」，N/M 全部来自后端真实计数。
 */
interface TrendState {
  kind: 'pending' | 'failed' | 'ready' | 'unavailable';
  badge?: string;
  color?: string;
  note?: string;
  retry?: boolean;
}

function readTrendState(data: CreationTrend | null, error: string): TrendState {
  if (!data) {
    // 数据没到就是"还没生成"，和"样本不足"是两件事
    return error
      ? { kind: 'failed' }
      : { kind: 'pending', badge: TREND_BADGE_GENERATING, color: 'default' };
  }
  if (data.available === false) {
    const count = Number(data.sample_count);
    const min = Number(data.min_sample);
    switch (data.unavailable_reason) {
      case 'too_few_samples':
        // 只有这里允许出现"样本不足"，且必须带后端给的真实计数与阈值；给不出数字就只说"偏少"
        return {
          kind: 'unavailable',
          badge: Number.isFinite(count) && Number.isFinite(min) && min > 0
            ? trendBadgeTooFew(count, min)
            : TREND_BADGE_UNKNOWN_REASON,
          color: 'default',
          note: TREND_NOTE_TOO_FEW,
        };
      case 'ai_not_configured':
        return { kind: 'unavailable', badge: TREND_BADGE_AI_NOT_CONFIGURED, color: 'default', note: TREND_NOTE_AI_NOT_CONFIGURED };
      case 'upstream_failed':
        return { kind: 'unavailable', badge: TREND_BADGE_UPSTREAM_FAILED, color: 'volcano', note: TREND_NOTE_UPSTREAM_FAILED, retry: true };
      case 'structure_changed':
        return { kind: 'unavailable', badge: TREND_BADGE_STRUCTURE_CHANGED, color: 'volcano', note: TREND_NOTE_STRUCTURE_CHANGED, retry: true };
      case 'empty_corpus':
        return { kind: 'unavailable', badge: TREND_BADGE_EMPTY, color: 'default', note: TREND_NOTE_EMPTY, retry: true };
      default:
        // 后端说不可用却没说是哪种：只许说"暂不可用"，不许自己猜一个原因
        return { kind: 'unavailable', badge: TREND_BADGE_UNKNOWN_REASON, color: 'default', note: TREND_NOTE_UNKNOWN_REASON, retry: true };
    }
  }
  // 老响应没有 available 字段：只有 source=empty 才算"没生成"
  if (data.source === 'empty') {
    return { kind: 'unavailable', badge: TREND_BADGE_EMPTY, color: 'default', note: TREND_NOTE_EMPTY, retry: true };
  }
  return { kind: 'ready' };
}

/** 已生成时才有来源徽标：来源没标注就不贴（未标注 ≠ 样本不足） */
function sourceBadge(data: CreationTrend | null): { text: string; color: string } | null {
  if (!data || data.available === false) return null;
  if (data.source === 'llm') return { text: TREND_BADGE_LLM, color: 'success' };
  if (data.source === 'heuristic') return { text: TREND_BADGE_HEURISTIC, color: 'warning' };
  return null;
}

interface InspirationBacktrace {
  platform?: string;
  rank_type?: string;
  gender?: string;
  category?: string;
  snapshot_date?: string;
}

function InspirationCard({ item, backtrace }: { item: CreationTrendInspiration; backtrace?: InspirationBacktrace }) {
  const navigate = useNavigate();
  const createProject = useIncubationStore((s) => s.createProject);
  const updateProject = useIncubationStore((s) => s.updateProject);
  const appendSourceCards = useIncubationStore((s) => s.appendSourceCards);
  const [creating, setCreating] = useState(false);

  const oneLiner = item.one_liner || item.hook || '';
  const mechanism = item.mechanism || item.goldenFinger || '';
  const tags = item.tags?.length ? item.tags : (item.sellingPoints || []);

  const handleCreateIncubateProject = async () => {
    // 严格落实用户指示 1：书名必须完整填入孵化项目中，绝不截断！
    const fullTitle = (item.title || '').trim();
    if (!fullTitle) {
      message.warning('灵感缺少完整书名');
      return;
    }
    setCreating(true);
    try {
      const project = await createProject();
      await updateProject(project.project_id, {
        project_name: fullTitle,
        blueprint: {
          title: fullTitle,
          intro: oneLiner || '',
          one_liner: oneLiner || '',
          selling_point: mechanism || '',
          key_tags: tags || [],
        },
      });
      await appendSourceCards(project.project_id, [{
        id: `card_${Date.now()}`,
        title: fullTitle,
        summary: oneLiner,
        protagonist: item.protagonist || '',
        mechanism: mechanism,
        tags: tags || [],
        type: 'inspiration',
        // 回溯字段：这张灵感卡诞生自哪一期哪个榜（孵化端可反查原榜行）
        platform: backtrace?.platform || '',
        rank_type: backtrace?.rank_type || '',
        gender: backtrace?.gender || '',
        category: backtrace?.category || '',
        snapshot_date: backtrace?.snapshot_date || '',
      }]);
      message.success(`已将《${fullTitle}》完整立项至孵化中心`);
      navigate(`/incubate?project_id=${project.project_id}`);
    } catch (e: any) {
      message.error(`立项失败：${e?.message || '未知错误'}`);
    } finally {
      setCreating(false);
    }
  };

  const copy = async () => {
    const text = [
      item.title,
      oneLiner,
      `主角：${item.protagonist}`,
      `机制：${mechanism}`,
      `标签：${(tags || []).join(' / ')}`,
    ].join('\n');
    try {
      await navigator.clipboard.writeText(text);
      message.success('灵感已复制');
    } catch {
      message.warning('复制失败，请手动选中');
    }
  };

  return (
    <Card
      size="small"
      style={{
        height: '100%',
        borderRadius: 10,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
      }}
      styles={{ body: { padding: 14, display: 'flex', flexDirection: 'column', height: '100%' } }}
    >
      <Text strong style={{ fontSize: 13.5, lineHeight: 1.45, color: 'var(--ds-text-primary)' }}>
        {item.title}
        {typeof item.titleScore === 'number' && (
          <Tooltip title={`书名分依据：${item.titleScoreBasis || ''}`}>
            <Tag color={item.titleScore >= 80 ? 'green' : item.titleScore >= 70 ? 'gold' : 'red'}
              style={{ marginLeft: 6, borderRadius: 6, fontSize: 10.5, lineHeight: '16px', padding: '0 5px' }}>
              书名 {item.titleScore} 分
            </Tag>
          </Tooltip>
        )}
      </Text>
      {item.titleDegraded && item.titleQualityNote && (
        <Text type="warning" style={{ display: 'block', marginTop: 4, fontSize: 11, lineHeight: 1.5 }}>
          {item.titleQualityNote}
        </Text>
      )}
      {(item.titleCandidates || []).filter(c => c.title !== item.title).length > 0 && (
        <Text type="secondary" style={{ display: 'block', marginTop: 4, fontSize: 11, lineHeight: 1.5 }}>
          备选书名：{(item.titleCandidates || []).filter(c => c.title !== item.title)
            .slice(0, 3).map(c => `《${c.title}》${c.score}分`).join('、')}
        </Text>
      )}
      {oneLiner && (
        <Text type="secondary" style={{ display: 'block', margin: '6px 0 8px', fontSize: 12, lineHeight: 1.55 }}>
          {oneLiner}
        </Text>
      )}
      <div style={{ display: 'grid', gap: 4, fontSize: 12, lineHeight: 1.55, flex: 1 }}>
        <div><Text type="secondary">主角：</Text><Text>{item.protagonist || '—'}</Text></div>
        <div><Text type="secondary">机制：</Text><Text>{mechanism || '—'}</Text></div>
      </div>
      {tags.length > 0 && (
        <Space size={4} wrap style={{ marginTop: 10 }}>
          {(tags || []).slice(0, 4).map(t => (
            <Tag key={t} style={{ margin: 0, borderRadius: 6, fontSize: 11, lineHeight: '18px', padding: '0 6px' }}>{t}</Tag>
          ))}
        </Space>
      )}
      <div
        style={{
          marginTop: 10,
          paddingTop: 8,
          borderTop: '1px solid var(--ds-border-subtle)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
        }}
      >
        <Button type="text" size="small" icon={<CopyOutlined />} onClick={copy} style={{ padding: '0 6px', fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          复制
        </Button>
        <Button
          type="primary"
          size="small"
          loading={creating}
          icon={<ThunderboltOutlined />}
          style={{ borderRadius: 6, fontSize: 12, fontWeight: 500 }}
          onClick={handleCreateIncubateProject}
        >
          立项孵化
        </Button>
      </div>
    </Card>
  );
}

function BulletColumn({ title, icon, items }: { title: string; icon: ReactNode; items?: string[] }) {
  return (
    <Card
      size="small"
      style={{ height: '100%', borderRadius: 10, border: '1px solid var(--ds-border)', background: 'var(--ds-surface)' }}
      styles={{ body: { padding: 14 } }}
    >
      <Text strong style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
        {icon}{title}
      </Text>
      <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12, lineHeight: 1.75 }}>
        {(items || []).slice(0, 5).map((x, i) => {
          const idx = x.indexOf('：');
          if (idx > 0 && idx < 30) {
            return (
              <li key={i}>
                <Text strong>{x.slice(0, idx)}</Text>：{x.slice(idx + 1)}
              </li>
            );
          }
          return <li key={i}>{x}</li>;
        })}
      </ul>
    </Card>
  );
}

export default function CreationTrendPanel({
  platform,
  rankType,
  gender,
  category,
  dataAsOf,
  modelId,
  onOpenFullInsight: _onOpenFullInsight,
}: CreationTrendPanelProps) {
  void _onOpenFullInsight;
  const [data, setData] = useState<CreationTrend | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [boardStats, setBoardStats] = useState<BoardStatsResponse | null>(null);
  const [activeTerm, setActiveTerm] = useState('');
  const [pickedCandidateId, setPickedCandidateId] = useState('');
  const [detailBook, setDetailBook] = useState<{ bookId: string; title: string; author?: string } | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [dates, setDates] = useState<string[]>([]);
  const [issueDate, setIssueDate] = useState('');
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try { return localStorage.getItem(COLLAPSE_KEY) === '1'; } catch { return false; }
  });
  // 读当日缓存是秒开的：骨架延迟 400ms 再出现，缓存命中不闪骨架，
  // 只有真生成（慢）才显示骨架。
  const [showSkeleton, setShowSkeleton] = useState(false);
  // 生成可能要几分钟：明示已等待秒数，转圈有进度感；后端总时限 300 秒内必有终点
  const [loadingSecs, setLoadingSecs] = useState(0);
  useEffect(() => {
    if (!loading) { setLoadingSecs(0); return; }
    const t0 = Date.now();
    const t = setInterval(() => setLoadingSecs(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(t);
  }, [loading]);
  useEffect(() => {
    if (!loading || data) { setShowSkeleton(false); return; }
    const t = setTimeout(() => setShowSkeleton(true), 400);
    return () => clearTimeout(t);
  }, [loading, data]);
  // 分类/期号切换很快时，旧请求可能晚于新请求返回；用序号丢弃过期响应。
  const requestSeq = useRef(0);

  const load = useCallback(async (force = false) => {
    if (!platform || !category) return null;
    const seq = ++requestSeq.current;
    setLoading(true);
    setError('');
    try {
      const res = await getCreationTrend({
        platform, rankType, gender, category, force,
        date: issueDate || undefined,
        model: modelId,
      });
      if (seq !== requestSeq.current) return null;
      if (res?.success) {
        setData(res);
        setActiveTerm(res.hot_terms?.[0]?.term || '');
        setPickedCandidateId('');
        setExpanded(false);
      } else {
        // T-234：res.message 是后端自己的措辞（可能带字段名/端点），界面只说自己那句人话。
        // 有响应就交给"没拿到可用内容"的既有分支，绝不把后端原文塞进错误态。
        setData(res || null);
        setError(res ? '' : '暂无风向标数据');
      }
      return res || null;
    } catch (e: any) {
      if (seq !== requestSeq.current) return null;
      // T-225：任何异常都被说成"加载失败"、还把后端原文(detail/端点/堆栈)贴到界面。
      // 现在只分三类说人话：没连上 / 服务没给出结果 / 结果读不懂。
      setError(trendLoadFailureCopy(classifyTrendFailure(e)));
      return null;
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [platform, rankType, gender, category, issueDate, modelId]);

  useEffect(() => {
    let cancelled = false;
    getRankingHistoryDates({ platform, rankType, gender, category, days: 60 })
      .then(r => { if (!cancelled) setDates(r?.dates || []); })
      .catch(() => { if (!cancelled) setDates([]); });
    return () => { cancelled = true; };
  }, [platform, rankType, gender, category]);

  // 本地统计真值（零 LLM）：替换历史硬编码的「108.7万字 / 38%」；样本不足就不渲染
  useEffect(() => {
    let cancelled = false;
    getBoardStats({ platform, rankType, gender, category, date: issueDate || undefined })
      .then(r => { if (!cancelled) setBoardStats(r?.success === false ? null : r); })
      .catch(() => { if (!cancelled) setBoardStats(null); });
    return () => { cancelled = true; };
  }, [platform, rankType, gender, category, issueDate]);

  useEffect(() => {
    setData(null);
    setActiveTerm('');
    setIssueDate('');
    // load 由参数/issueDate 变化驱动；这里只重置展示态
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [platform, rankType, gender, category]);

  useEffect(() => {
    void load(false);
  }, [load]);

  useEffect(() => {
    try { localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0'); } catch { /* ignore */ }
  }, [collapsed]);

  const terms = data?.hot_terms || [];
  const state = readTrendState(data, error);
  // 徽标：生成中 / 不可用原因 / 已生成的来源；三者互斥，且"样本不足"只可能在不可用分支里出现
  const badge = state.kind === 'pending' || state.kind === 'unavailable'
    ? { text: state.badge, color: state.color }
    : sourceBadge(data);
  // 时间戳只到分钟：界面不显示微秒（2026-10-30 06:12:14.98085… → 2026-10-30 06:12）
  const dateText = formatClockMinute(data?.data_as_of || dataAsOf || '');
  // 后端说不可用、但确实回了一段内容时，内容照旧给看，只是必须挂上原因说明
  const hasContent = Boolean(
    data && (data.headline || data.thesis || terms.length || (data.inspirations || []).length),
  );

  // T-203：灵感推荐是靠榜单快照生成的，快照旧了推荐也就旧了。
  // 后端说 stale=true（过期 / 无快照 / 拉取失败）时，这份推荐必须**标出来**，
  // 并且不许再自称"今日"。这里选的是"标注 + 仍可看"，理由见 docs/T-203-数据新鲜度.md：
  // 历史快照本身对写作仍有参考价值，直接不可用等于把已有素材全作废；
  // 但把它包装成"今天的最新趋势"是编造，绝不能做。
  const trendStale = data?.stale === true;
  // T-225：快照时间有"读得懂 / 读不出来 / 根本没有"三态，不许用"较早之前"顶替未知
  const trendTime: AgeReadout = [describeAge(data?.snapshot_at), describeAge(data?.data_as_of)]
    .find((r) => r.kind !== 'none') ?? { kind: 'none' };
  const trendStaleNote = trendTime.kind === 'age'
    ? `这份灵感推荐基于 ${trendTime.text}的榜单快照，数据已过期（无法更新），仅供参照。`
    : '这份灵感推荐的榜单快照时间读不出来，数据已过期（无法更新），仅供参照。';
  // T-225：AI 这一环没成时，说清是哪一种（没接 / 超时 / 报错），不把它埋在"本地兜底"里
  const aiNote = data && data.available !== false ? trendAiReasonCopy((data as any).ai_unavailable_reason) : null;

  /* 无内容（没同步下来/不可用）时整卡收成一行状态：原因一句 + 一个重试，
     不再展开大卡叠同步戳、徽标、警告条重复播报同一件事 */
  if (!loading && !hasContent && (error || state.kind === 'unavailable')) {
    return (
      <Card
        style={{
          marginBottom: 12,
          borderRadius: 12,
          border: '1px solid var(--ds-border)',
          background: 'var(--ds-surface)',
        }}
        styles={{ body: { padding: '10px 14px' } }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <RiseOutlined style={{ color: 'var(--ds-text-secondary)' }} />
          <Text strong style={{ fontSize: 13 }}>今日创作风向标</Text>
          {badge?.text ? (
            <Tag color={badge.color} style={{ borderRadius: 10, margin: 0 }}>{badge.text}</Tag>
          ) : null}
          <Text type="secondary" style={{ fontSize: 12, flex: 1, minWidth: 200 }}>
            {error || state.note || '榜单还没同步下来，同步后这里会给出风向。'}
          </Text>
          {(error || state.retry) && (
            <Button size="small" onClick={() => load(true)}>重试</Button>
          )}
        </div>
      </Card>
    );
  }

  return (
    <Card
      style={{
        marginBottom: 12,
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        overflow: 'hidden',
      }}
      styles={{ body: { padding: collapsed ? '10px 14px' : 16 } }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <Space size={8} align="center" wrap>
          <span style={{
            width: 30, height: 30, borderRadius: 9, display: 'inline-flex',
            alignItems: 'center', justifyContent: 'center',
            background: 'linear-gradient(135deg, var(--ds-success), var(--ds-info))', color: 'var(--ds-text-inverse)',
          }}>
            <RiseOutlined />
          </span>
          <div>
            <Title level={5} style={{ margin: 0, fontSize: 16 }}>
              {trendStale ? '创作风向标（历史快照）' : '今日创作风向标'}
            </Title>
            {dateText && (
              <Text type="secondary" style={{ fontSize: 12 }}>{dateText}</Text>
            )}
            {/* 面板头标清范围：单分类结论不冒充全网风向 */}
            <Text type="secondary" style={{ display: 'block', fontSize: 11.5 }}>
              {data?.scope?.scopeText
                || `${platform} · ${gender} · ${rankType} · ${category || '全部分类'}（单榜单截面，不是全网风向）`}
            </Text>
          </div>
          {badge?.text ? (
            <Tag color={badge.color} style={{ borderRadius: 10, margin: 0 }}>{badge.text}</Tag>
          ) : null}
          {/* 当日已生成直接读缓存，不重复生成；手动点重新生成才换一版 */}
          {data?.cached && data.cache_status === 'today' && !trendStale && (
            <Tag color="green" style={{ borderRadius: 10, margin: 0 }}>
              今日已生成{data.generated_at ? ` ${formatClockMinute(data.generated_at).slice(11)}` : ''}
            </Tag>
          )}
          {data?.board_updated_since_generation && (
            <Tag color="gold" style={{ borderRadius: 10, margin: 0 }}>榜单已更新，可手动重新生成</Tag>
          )}
          {trendStale && <Tag color="orange" style={{ borderRadius: 10, margin: 0 }}>数据过期</Tag>}
          {dates.length > 0 && (
            <Select
              size="small"
              value={issueDate || data?.data_as_of || dates[0]}
              style={{ width: 190 }}
              options={dates.slice(0, 40).map(d => ({
                value: d,
                label: `${d.replace(/-/g, '')}期 · ${d}`,
              }))}
              onChange={v => setIssueDate(v)}
            />
          )}
        </Space>
        <Space size={6} align="center" wrap>
          {boardStats?.stats?.words?.median != null && (
            <Tag color="gold" style={{ borderRadius: 6, margin: 0, fontWeight: 600, fontSize: 11 }}>
              📊 字数中位: {(boardStats.stats.words.median / 10000).toFixed(1)}万（n={boardStats.stats.words.n}）
            </Tag>
          )}
          {boardStats?.stats?.heat?.top3_share != null && (
            <Tag color="blue" style={{ borderRadius: 6, margin: 0, fontWeight: 600, fontSize: 11 }}>
              ⚡ 前三占比: {Math.round(boardStats.stats.heat.top3_share * 100)}%（{boardStats.stats.heat.label || '在读'}）
            </Tag>
          )}
          <Tooltip title="手动重新生成一版（自动避开上一版热词、结论与书名，不重复）">
            <Button size="small" type="text" icon={<ReloadOutlined spin={loading} />}
              loading={loading} onClick={() => load(true)}>
              {loading ? `生成中…已等待 ${loadingSecs} 秒` : '重新生成'}
            </Button>
          </Tooltip>
          <Button
            size="small"
            type="text"
            icon={collapsed ? <DownOutlined /> : <UpOutlined />}
            onClick={() => setCollapsed(v => !v)}
          >
            {collapsed ? '展开' : '收起'}
          </Button>
        </Space>
      </div>

      {/* T-203：榜单数据新鲜度 + 同步状态（扫榜页要一眼看出"多久没更新 / 有没有在失败"） */}
      <RankingSyncStamp
        onRetryTrend={async () => {
          const res = await load(true);
          if (!res) {
            message.error('风向标重新生成失败，仍显示旧数据，请稍后再试');
          } else if (res.stale) {
            message.warning('榜单快照仍是旧的，风向标未能更新到最新');
          } else {
            message.success('风向标已更新');
          }
        }}
      />

      {collapsed ? null : (
        <>
          {loading && !data ? (
            showSkeleton
              ? <div style={{ marginTop: 14 }}><Skeleton active paragraph={{ rows: 6 }} /></div>
              : <div style={{ marginTop: 14, minHeight: 24 }} />
          ) : error && !data ? (
            <Alert
              style={{ marginTop: 12 }}
              type="warning"
              showIcon
              message={error}
              action={<Button size="small" onClick={() => load(true)}>重试</Button>}
            />
          ) : data && state.kind === 'unavailable' && !hasContent ? (
            // "没生成"就用"没生成"的说法：原因一句人话，可重试的给重试；这里不摆任何报告骨架
            <Alert
              style={{ marginTop: 12 }}
              type="warning"
              showIcon
              description={state.note}
              action={state.retry ? <Button size="small" onClick={() => load(true)}>重试</Button> : undefined}
            />
          ) : data ? (
            <div style={{ marginTop: 12 }}>
              {state.kind === 'unavailable' && (
                <Alert
                  style={{ marginBottom: 10 }}
                  type="warning"
                  showIcon
                  description={state.note}
                  action={state.retry ? <Button size="small" onClick={() => load(true)}>重试</Button> : undefined}
                />
              )}
              {aiNote && (
                <Alert
                  style={{ marginBottom: 12, borderRadius: 8 }}
                  type="info"
                  showIcon
                  description={aiNote}
                  action={
                    <Button size="small" type="primary" ghost loading={loading} onClick={() => load(true)}>
                      重新用 AI 生成
                    </Button>
                  }
                />
              )}
              {error && (
                <Alert
                  style={{ marginBottom: 10 }}
                  type="error"
                  showIcon
                  description={`风向标更新失败：${error}。下方仍是上次生成的内容。`}
                  action={<Button size="small" loading={loading} onClick={() => load(true)}>重试</Button>}
                />
              )}
              {trendStale && (
                <Alert
                  style={{ marginBottom: 10 }}
                  type="warning"
                  showIcon
                  description={trendStaleNote}
                />
              )}
              {data.duplicate_warning && (
                <Alert
                  style={{ marginBottom: 10 }}
                  type="warning"
                  showIcon
                  description={data.duplicate_warning}
                />
              )}
              <Space size={6} wrap style={{ marginBottom: 10 }}>
                <Text type="secondary" style={{ fontSize: 12, marginRight: 2 }}>
                  <FireOutlined style={{ color: 'var(--ds-warning)', marginRight: 4 }} />创作热词
                </Text>
                {terms.map(t => (
                  <Tooltip key={t.term} title={[t.why, t.evidence].filter(Boolean).join('；') || t.term}>
                    <Tag
                      color={activeTerm === t.term ? 'green' : undefined}
                      style={{ cursor: 'pointer', borderRadius: 14, margin: 0, fontSize: 12 }}
                      onClick={() => setActiveTerm(t.term)}
                    >
                      {t.term}
                      {typeof t.hitCount === 'number' ? ` · ${t.hitCount}本` : ''}
                      {typeof t.tagDelta === 'number' && t.tagDelta !== 0
                        ? ` (${t.tagDelta > 0 ? '+' : ''}${t.tagDelta})` : ''}
                    </Tag>
                  </Tooltip>
                ))}
              </Space>
              {/* 热词证据：代表书可回指书名+排名，点开详情 */}
              {(() => {
                const active = terms.find(t => t.term === activeTerm);
                if (!active) return null;
                const reps = active.representatives || [];
                return (
                  <div style={{ marginBottom: 10, fontSize: 12 }}>
                    <Text type="secondary">
                      「{active.term}」证据：Top{data.scope?.sampleTopN ?? '—'} 中命中 {active.hitCount ?? 0} 本
                      {active.hitCount === 0 ? '（无命中证据，慎用）' : ''}
                    </Text>
                    {reps.length > 0 && (
                      <Space size={6} wrap style={{ marginLeft: 8 }}>
                        {reps.map(r => (
                          <Button
                            key={`${r.name}-${r.rank}`}
                            size="small" type="link"
                            style={{ padding: 0, fontSize: 12 }}
                            disabled={!r.bookId}
                            onClick={() => r.bookId && setDetailBook({
                              bookId: r.bookId, title: r.name, author: r.author,
                            })}
                          >
                            《{r.name}》#{r.rank}
                          </Button>
                        ))}
                      </Space>
                    )}
                  </div>
                );
              })()}
              {/* 硬指标：后端确定性计算，数字可核；无历史明说只做截面 */}
              {data.hardMetrics && (
                <div style={{
                  marginBottom: 12, padding: 12, borderRadius: 10,
                  background: 'var(--ds-surface)', border: '1px solid var(--ds-border)',
                  fontSize: 12, lineHeight: 1.8,
                }}>
                  <Text strong>趋势硬指标</Text>
                  <Text type="secondary">（后端计算，非模型估算）</Text>
                  <div>{data.hardMetrics.historyNote}</div>
                  {data.hardMetrics.hasHistory && data.hardMetrics.vsBaseline ? (
                    <>
                      <div>
                        基线 {data.hardMetrics.vsBaseline.fromDate} → {data.hardMetrics.vsBaseline.toDate}：
                        新进榜 {data.hardMetrics.vsBaseline.newEntriesTotal} 本 ·
                        掉榜 {data.hardMetrics.vsBaseline.dropoutsTotal} 本
                        {data.hardMetrics.vsBaseline.heatMedianDelta != null
                          ? ` · 热度中位 ${data.hardMetrics.vsBaseline.heatMedianDelta >= 0 ? '+' : ''}${Math.round(data.hardMetrics.vsBaseline.heatMedianDelta)}` : ''}
                        {data.hardMetrics.vsBaseline.wordsMedianDelta != null
                          ? ` · 字数中位 ${data.hardMetrics.vsBaseline.wordsMedianDelta >= 0 ? '+' : ''}${(data.hardMetrics.vsBaseline.wordsMedianDelta / 10000).toFixed(1)}万` : ''}
                      </div>
                      {data.hardMetrics.vsBaseline.risers.length > 0 && (
                        <div>上升：{data.hardMetrics.vsBaseline.risers.map(r => `《${r.name}》#${r.from}→#${r.to}`).join('、')}</div>
                      )}
                      {data.hardMetrics.vsBaseline.newEntries.length > 0 && (
                        <div>新进：{data.hardMetrics.vsBaseline.newEntries.slice(0, 5).map(r => `《${r.name}》#${r.rank}`).join('、')}</div>
                      )}
                      {data.hardMetrics.vsBaseline.tagDeltas.length > 0 && (
                        <div>标签增减：{data.hardMetrics.vsBaseline.tagDeltas.slice(0, 6).map(d => `${d.tag} ${d.delta > 0 ? '+' : ''}${d.delta}`).join('、')}</div>
                      )}
                    </>
                  ) : (
                    <div>
                      当日截面：字数中位 {data.hardMetrics.current.wordsMedian != null
                        ? `${(data.hardMetrics.current.wordsMedian / 10000).toFixed(1)}万` : '—'}
                      {data.hardMetrics.current.heatTop3Share != null
                        ? ` · 前三热度占比 ${Math.round(data.hardMetrics.current.heatTop3Share * 100)}%` : ''}
                      {data.hardMetrics.current.wordsBuckets
                        ? ` · 字数分布 ${Object.entries(data.hardMetrics.current.wordsBuckets).map(([k, v]) => `${k}:${v}`).join(' ')}` : ''}
                    </div>
                  )}
                </div>
              )}

              <Row gutter={[12, 12]}>
                <Col xs={24} lg={16}>
                  <div style={{
                    padding: 14, borderRadius: 10, background: 'var(--ds-surface)',
                    border: '1px solid var(--ds-border)',
                  }}>
                    <Text strong style={{ fontSize: 15 }}>{data.headline || '本期市场判断'}</Text>
                    <Paragraph style={{ margin: '8px 0 0', fontSize: 13, lineHeight: 1.75, color: 'var(--ds-text-secondary)' }}>
                      {data.thesis || TREND_FIELD_EMPTY}
                    </Paragraph>
                  </div>
                  <Row gutter={[12, 12]} style={{ marginTop: 10 }}>
                    <Col xs={24} md={12}>
                      <div style={{ padding: 12, borderRadius: 10, background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', height: '100%' }}>
                        <Text strong style={{ fontSize: 12 }}><BulbOutlined style={{ color: 'var(--ds-warning)', marginRight: 4 }} />证据边界</Text>
                        <Paragraph style={{ margin: '6px 0 0', fontSize: 12, lineHeight: 1.7 }}>{data.reader_emotion || TREND_FIELD_EMPTY}</Paragraph>
                      </div>
                    </Col>
                    <Col xs={24} md={12}>
                      <div style={{ padding: 12, borderRadius: 10, background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', height: '100%' }}>
                        <Text strong style={{ fontSize: 12 }}><ThunderboltOutlined style={{ color: 'var(--ds-info)', marginRight: 4 }} />赛道机会</Text>
                        <Paragraph style={{ margin: '6px 0 0', fontSize: 12, lineHeight: 1.7 }}>{data.market_opportunity || TREND_FIELD_EMPTY}</Paragraph>
                      </div>
                    </Col>
                  </Row>
                </Col>
                <Col xs={24} lg={8}>
                  <Space direction="vertical" size={10} style={{ width: '100%' }}>
                    <div style={{ padding: 12, borderRadius: 10, background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}>
                      <Text strong style={{ fontSize: 12 }}><SafetyCertificateOutlined style={{ color: 'var(--ds-success)', marginRight: 4 }} />写作建议</Text>
                      <div style={{ margin: '6px 0 0', fontSize: 12, lineHeight: 1.75 }}>
                        {(data.writing_advice || []).map((x, i) => <Paragraph key={i} style={{ margin: '0 0 4px', fontSize: 12, lineHeight: 1.75 }}>{x}</Paragraph>)}
                      </div>
                    </div>
                    <div style={{ padding: 12, borderRadius: 10, background: 'var(--ds-status-error-bg)', border: '1px solid var(--ds-status-error-border)' }}>
                      <Text strong style={{ fontSize: 12 }}><WarningOutlined style={{ color: 'var(--ds-error)', marginRight: 4 }} />风险提醒</Text>
                      <div style={{ margin: '6px 0 0', fontSize: 12, lineHeight: 1.75 }}>
                        {(data.risk_alerts || []).map((x, i) => <Paragraph key={i} style={{ margin: '0 0 4px', fontSize: 12, lineHeight: 1.75 }}>{x}</Paragraph>)}
                      </div>
                    </div>
                  </Space>
                </Col>
              </Row>

              <Divider style={{ margin: '14px 0 10px' }} />
              {/* 灵感候选制：先列候选，用户挑 1 个才扩写 */}
              {(data.candidates || []).length > 0 && (
                <div style={{ marginBottom: 14 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                    <Text strong style={{ fontSize: 14 }}>
                      灵感候选（{(data.candidates || []).length} 个，挑 1 个扩写）
                    </Text>
                    {data.candidateDiversity && (
                      <Text type="secondary" style={{ fontSize: 11 }}>
                        候选差异度检查：最大相似度 {data.candidateDiversity.maxSimilarity}
                        {data.candidateDiversity.ok ? '（无换皮）' : '（有换皮风险）'}
                      </Text>
                    )}
                  </div>
                  <div style={{ display: 'grid', gap: 8, marginTop: 8 }}>
                    {(data.candidates || []).map((cand: CreationTrendCandidate) => {
                      const picked = pickedCandidateId === cand.id;
                      return (
                        <div key={cand.id} style={{
                          padding: 12, borderRadius: 10,
                          border: `1px solid ${picked ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                          background: 'var(--ds-surface)',
                        }}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                            <Text strong style={{ fontSize: 13 }}>{cand.sellingPoint}</Text>
                            <Space size={6}>
                              <Tag color="blue" style={{ margin: 0 }}>
                                市场依据 {cand.marketEvidence.score} 分
                              </Tag>
                              <Button
                                size="small" type={picked ? 'default' : 'primary'}
                                onClick={() => setPickedCandidateId(picked ? '' : cand.id)}
                              >
                                {picked ? '收起扩写' : '挑这个扩写'}
                              </Button>
                            </Space>
                          </div>
                          <div style={{ fontSize: 12, lineHeight: 1.7, marginTop: 6 }}>
                            <div>
                              <Text type="secondary">基因来源：</Text>
                              {cand.geneSources.length
                                ? cand.geneSources.map(g => `《${g.name}》#${g.rank}`).join('、')
                                : '无代表书证据'}
                            </div>
                            <div><Text type="secondary">与榜上书差异：</Text>{cand.difference}</div>
                            <div><Text type="secondary">评分依据：</Text>{cand.marketEvidence.scoreBasis}</div>
                          </div>
                          {picked && (
                            <div style={{
                              marginTop: 10, paddingTop: 10,
                              borderTop: '1px solid var(--ds-border-subtle)',
                              fontSize: 12, lineHeight: 1.75,
                            }}>
                              <Text strong style={{ fontSize: 13.5 }}>
                                《{cand.expansion.title}》（{cand.expansion.title.length} 字）
                              </Text>
                              <div><Text type="secondary">简介：</Text>{cand.expansion.intro}</div>
                              <div><Text type="secondary">金手指：</Text>{cand.expansion.goldenFinger}</div>
                              <div><Text type="secondary">金手指代价：</Text>{cand.expansion.goldenFingerCost}</div>
                              <div><Text type="secondary">前三章钩子：</Text></div>
                              <ul style={{ margin: '2px 0 6px', paddingLeft: 18 }}>
                                {cand.expansion.openingHooks.map((h, i) => <li key={i}>{h}</li>)}
                              </ul>
                              <div>
                                <Text type="secondary">网文认知合同检查：</Text>
                                {cand.expansion.cognitionChecks.map(c => (
                                  <Tag key={c.item} color={c.pass ? 'green' : 'orange'} style={{ marginRight: 4 }}>
                                    {c.pass ? '✓' : '!'} {c.item}
                                  </Tag>
                                ))}
                              </div>
                              <div style={{ marginTop: 10, maxWidth: 420 }}>
                                <InspirationCard
                                  item={{
                                    title: cand.expansion.title,
                                    hook: cand.sellingPoint,
                                    protagonist: '',
                                    goldenFinger: cand.expansion.goldenFinger,
                                    sellingPoints: [],
                                    keywords: [],
                                  }}
                                  backtrace={{
                                    platform: boardStats?.scope?.platform || platform,
                                    rank_type: boardStats?.scope?.rank_type || rankType,
                                    gender: boardStats?.scope?.gender || gender,
                                    category: boardStats?.scope?.category || category,
                                    snapshot_date: boardStats?.scope?.snapshot_date || dataAsOf || '',
                                  }}
                                />
                              </div>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                <Text strong style={{ fontSize: 14 }}>灵感推荐</Text>
                <Text type="secondary" style={{ fontSize: 11 }}>
                  {expanded
                    ? `已展开全部 ${(data.inspirations || []).length} 条灵感，下方是标题句式/开篇钩子/剧情装置/避坑提醒`
                    : `先看前 ${Math.min(3, (data.inspirations || []).length)} 条（共 ${(data.inspirations || []).length} 条）`}
                </Text>
              </div>
              <Row gutter={[12, 12]} style={{ marginTop: 8 }}>
                {(expanded ? (data.inspirations || []) : (data.inspirations || []).slice(0, 3)).map((item, i) => (
                  <Col xs={24} md={12} xl={8} key={`${item.title}-${i}`}>
                    <InspirationCard
                      item={item}
                      backtrace={{
                        platform: boardStats?.scope?.platform || platform,
                        rank_type: boardStats?.scope?.rank_type || rankType,
                        gender: boardStats?.scope?.gender || gender,
                        category: boardStats?.scope?.category || category,
                        snapshot_date: boardStats?.scope?.snapshot_date || dataAsOf || '',
                      }}
                    />
                  </Col>
                ))}
              </Row>

              {!expanded ? (
                ((data.inspirations || []).length > 3 || (data.title_patterns || []).length > 0) && (
                <div style={{ textAlign: 'center', marginTop: 10 }}>
                  <Button type="link" onClick={() => setExpanded(true)}>
                    展开其余灵感与写作工具（标题句式/开篇钩子/剧情装置/避坑） <DownOutlined />
                  </Button>
                </div>
                )
              ) : (
                <>
                  <Row gutter={[12, 12]} style={{ marginTop: 12 }}>
                    <Col xs={24} md={12} xl={6}><BulletColumn title="标题句式" icon={<BulbOutlined />} items={data.title_patterns} /></Col>
                    <Col xs={24} md={12} xl={6}><BulletColumn title="开篇钩子" icon={<ThunderboltOutlined />} items={data.opening_hooks} /></Col>
                    <Col xs={24} md={12} xl={6}><BulletColumn title="剧情装置" icon={<FireOutlined />} items={data.plot_devices} /></Col>
                    <Col xs={24} md={12} xl={6}><BulletColumn title="避坑提醒" icon={<WarningOutlined />} items={data.pitfalls} /></Col>
                  </Row>
                  <div style={{ textAlign: 'center', marginTop: 8 }}>
                    <Button type="link" size="small" onClick={() => setExpanded(false)}>
                      收起其余灵感与写作工具 <UpOutlined />
                    </Button>
                  </div>
                </>
              )}
            </div>
          ) : null}
        </>
      )}
      {detailBook && (
        <FanqieNovelDetailModal
          open
          bookId={detailBook.bookId}
          initialTitle={detailBook.title}
          initialAuthor={detailBook.author}
          onClose={() => setDetailBook(null)}
        />
      )}
    </Card>
  );
}
