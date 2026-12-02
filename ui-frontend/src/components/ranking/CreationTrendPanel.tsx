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
  EyeOutlined,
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
} from '../../services/rankingApi';

const { Text, Title, Paragraph } = Typography;

const COLLAPSE_KEY = 'creation-trend-collapsed';

export interface CreationTrendPanelProps {
  platform: string;
  rankType: string;
  gender: string;
  category: string;
  dataAsOf?: string;
  modelId?: string;
  /** 提供「完整解读」入口：打开两页共用的榜单解读抽屉（MarketRadar 注入） */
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
      </Text>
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
  onOpenFullInsight,
}: CreationTrendPanelProps) {
  const [data, setData] = useState<CreationTrend | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [boardStats, setBoardStats] = useState<BoardStatsResponse | null>(null);
  const [activeTerm, setActiveTerm] = useState('');
  const [expanded, setExpanded] = useState(false);
  const [dates, setDates] = useState<string[]>([]);
  const [issueDate, setIssueDate] = useState('');
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    try { return localStorage.getItem(COLLAPSE_KEY) === '1'; } catch { return false; }
  });
  // 分类/期号切换很快时，旧请求可能晚于新请求返回；用序号丢弃过期响应。
  const requestSeq = useRef(0);

  const load = useCallback(async (force = false) => {
    if (!platform || !category) return;
    const seq = ++requestSeq.current;
    setLoading(true);
    setError('');
    try {
      const res = await getCreationTrend({
        platform, rankType, gender, category, force,
        date: issueDate || undefined,
        model: modelId,
      });
      if (seq !== requestSeq.current) return;
      if (res?.success) {
        setData(res);
        setActiveTerm(res.hot_terms?.[0]?.term || '');
        setExpanded(false);
      } else {
        // T-234：res.message 是后端自己的措辞（可能带字段名/端点），界面只说自己那句人话。
        // 有响应就交给"没拿到可用内容"的既有分支，绝不把后端原文塞进错误态。
        setData(res || null);
        setError(res ? '' : '暂无风向标数据');
      }
    } catch (e: any) {
      if (seq !== requestSeq.current) return;
      // T-225：任何异常都被说成"加载失败"、还把后端原文(detail/端点/堆栈)贴到界面。
      // 现在只分三类说人话：没连上 / 服务没给出结果 / 结果读不懂。
      setError(trendLoadFailureCopy(classifyTrendFailure(e)));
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
            <Text type="secondary" style={{ fontSize: 12 }}>
              {rankType} · {category}{dateText ? ` · ${dateText}` : ''}
            </Text>
          </div>
          {badge?.text ? (
            <Tag color={badge.color} style={{ borderRadius: 10, margin: 0 }}>{badge.text}</Tag>
          ) : null}
          {/* "缓存"只说明复用了今天的报告，不说明数据新鲜——过期时不再打这个容易误读的标 */}
          {data?.cached && !trendStale && <Tag style={{ borderRadius: 10, margin: 0 }}>缓存</Tag>}
          {onOpenFullInsight && (
            <Button size="small" type="link" icon={<EyeOutlined />} onClick={onOpenFullInsight}>
              完整解读
            </Button>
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
          <Tooltip title="重新生成（忽略缓存）">
            <Button size="small" type="text" icon={<ReloadOutlined spin={loading} />} onClick={() => load(true)} />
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
      <RankingSyncStamp />

      {collapsed ? null : (
        <>
          {loading && !data ? (
            <div style={{ marginTop: 14 }}><Skeleton active paragraph={{ rows: 6 }} /></div>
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
              {trendStale && (
                <Alert
                  style={{ marginBottom: 10 }}
                  type="warning"
                  showIcon
                  description={trendStaleNote}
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
                    </Tag>
                  </Tooltip>
                ))}
              </Space>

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
                        <Text strong style={{ fontSize: 12 }}><BulbOutlined style={{ color: 'var(--ds-warning)', marginRight: 4 }} />读者情绪</Text>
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
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                <Text strong style={{ fontSize: 14 }}>灵感推荐</Text>
                <Text type="secondary" style={{ fontSize: 11 }}>
                  {expanded ? `完整版：${(data.inspirations || []).length} 条通过筛选的灵感 + 工具箱` : `展示前 ${Math.min(3, (data.inspirations || []).length)} 条（共 ${(data.inspirations || []).length} 条）；展开看全部与工具`}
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
                <div style={{ textAlign: 'center', marginTop: 10 }}>
                  <Button type="link" onClick={() => setExpanded(true)}>
                    展开全部灵感与工具 <DownOutlined />
                  </Button>
                </div>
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
                      收起更多内容 <UpOutlined />
                    </Button>
                  </div>
                </>
              )}
            </div>
          ) : null}
        </>
      )}
    </Card>
  );
}
