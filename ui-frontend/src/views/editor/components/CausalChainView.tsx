import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, Button, Empty, Input, Spin, Tag, Typography } from 'antd';
import { eventCausalityApi } from '@/api/creative';
import type { CausalEvent, CausalViewData } from '@/api/creative';
import { zhErr } from '@/api/client';

const { Text, Paragraph } = Typography;

/**
 * 因果链视图（m2_10 并入时间线抽屉，2026-12-20 处置批 B）。
 * 数据真源：per-novel world_model.db 的 events 表，parent_event_id 为因果边。
 * 与手动「故事时间线」是两套数据：这里没数据就明示空态，不拿时间线凑数。
 */

const CAUSAL_COL_W = 184;
const CAUSAL_CARD_W = 162;
const CAUSAL_CARD_H = 58;
const CAUSAL_ROW_H = 92;

/** 横轴因果图：事件按序横排，parent_event_id 画弧线箭头（父事件 → 后果），点选联动下方详情。 */
const CausalLinearGraph: React.FC<{
  events: CausalEvent[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}> = ({ events, selectedId, onSelect }) => {
  const ordered = useMemo(() => {
    const chapNo = (e: CausalEvent) => {
      const m = String(e.story_position || '').match(/(\d+)/);
      return m ? Number(m[1]) : Number.MAX_SAFE_INTEGER;
    };
    return events
      .map((e, i) => ({ e, i }))
      .sort((a, b) => chapNo(a.e) - chapNo(b.e) || a.i - b.i)
      .map(({ e }) => e);
  }, [events]);

  const indexOf = useMemo(() => new Map(ordered.map((e, i) => [e.id, i])), [ordered]);
  const depthOf = useMemo(() => {
    const byId = new Map(ordered.map((e) => [e.id, e]));
    const memo = new Map<string, number>();
    const depth = (e: CausalEvent, seen: Set<string>): number => {
      if (memo.has(e.id)) return memo.get(e.id)!;
      const parent = e.parent_event_id ? byId.get(e.parent_event_id) : undefined;
      const d = !parent || seen.has(e.id) ? 0 : depth(parent, new Set([...seen, e.id])) + 1;
      memo.set(e.id, d);
      return d;
    };
    for (const e of ordered) depth(e, new Set());
    return memo;
  }, [ordered]);

  const maxDepth = Math.max(0, ...ordered.map((e) => depthOf.get(e.id) ?? 0));
  const width = Math.max(1, ordered.length) * CAUSAL_COL_W + 24;
  const height = (maxDepth + 1) * CAUSAL_ROW_H + 16;
  const xOf = (e: CausalEvent) => (indexOf.get(e.id) ?? 0) * CAUSAL_COL_W + 12;
  const yOf = (e: CausalEvent) => (depthOf.get(e.id) ?? 0) * CAUSAL_ROW_H + 26;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <Text type="secondary" style={{ fontSize: 11.5 }}>
        横轴为事件顺序，弧线箭头表示因果（父事件 → 后果）；点节点联动下方前因链与后果，可横向滚动。
      </Text>
      <div
        data-testid="causal-linear-scroll"
        style={{
          overflowX: 'auto',
          overflowY: 'hidden',
          border: '1px solid var(--ds-border)',
          borderRadius: 10,
          background: 'var(--ds-canvas)',
        }}
      >
        <div style={{ position: 'relative', width, height }}>
          <svg width={width} height={height} style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} aria-hidden>
            <defs>
              <marker id="causal-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M 0 0 L 10 5 L 0 10 z" fill="var(--ds-warning)" />
              </marker>
            </defs>
            {ordered.map((e) => {
              const parent = e.parent_event_id
                ? ordered.find((p) => p.id === e.parent_event_id)
                : undefined;
              if (!parent) return null;
              const x1 = xOf(parent) + CAUSAL_CARD_W / 2;
              const y1 = yOf(parent);
              const x2 = xOf(e) + CAUSAL_CARD_W / 2;
              const y2 = yOf(e);
              const lift = Math.max(28, Math.abs(x2 - x1) * 0.22);
              return (
                <path
                  key={`arc-${e.id}`}
                  data-testid="causal-arc"
                  d={`M ${x1} ${y1} C ${x1} ${y1 - lift}, ${x2} ${y2 - lift}, ${x2} ${y2 - 3}`}
                  fill="none"
                  stroke="var(--ds-warning)"
                  strokeWidth={1.8}
                  markerEnd="url(#causal-arrow)"
                />
              );
            })}
          </svg>
          {ordered.map((e) => {
            const isSel = e.id === selectedId;
            return (
              <button
                key={e.id}
                type="button"
                data-testid={`causal-node-${e.id}`}
                onClick={() => onSelect(e.id)}
                style={{
                  position: 'absolute',
                  left: xOf(e),
                  top: yOf(e),
                  width: CAUSAL_CARD_W,
                  height: CAUSAL_CARD_H,
                  textAlign: 'left',
                  padding: '6px 8px',
                  borderRadius: 8,
                  border: `1px solid ${isSel ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                  background: isSel ? 'var(--ds-accent-soft)' : 'var(--ds-surface)',
                  cursor: 'pointer',
                  overflow: 'hidden',
                  zIndex: 1,
                }}
              >
                <div style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {e.story_position || e.event_type || (e.parent_event_id ? '有前因' : '根事件')}
                </div>
                <div
                  style={{
                    fontSize: 12.5,
                    fontWeight: 600,
                    color: 'var(--ds-text-primary)',
                    display: '-webkit-box',
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: 'vertical',
                    overflow: 'hidden',
                    lineHeight: 1.35,
                  }}
                >
                  {e.description || '（无描述）'}
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
};

export const CausalChainView: React.FC<{ novelId: string; active: boolean; onGoTimeline?: () => void }> = ({
  novelId,
  active,
  onGoTimeline,
}) => {
  const [events, setEvents] = useState<CausalEvent[]>([]);
  const [total, setTotal] = useState(0);
  const [linkedTotal, setLinkedTotal] = useState(0);
  const [listTruncated, setListTruncated] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [keyword, setKeyword] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [view, setView] = useState<CausalViewData | null>(null);
  const [viewLoading, setViewLoading] = useState(false);
  const [viewError, setViewError] = useState<string | null>(null);

  const loadEvents = useCallback(async () => {
    if (!novelId) return;
    setLoading(true);
    setLoadError(null);
    try {
      const data = await eventCausalityApi.listEvents(novelId);
      setEvents(Array.isArray(data?.events) ? data.events : []);
      setTotal(Number(data?.total ?? 0));
      setLinkedTotal(Number(data?.linked_total ?? 0));
      setListTruncated(Boolean(data?.truncated));
    } catch (err) {
      setEvents([]);
      setLoadError(zhErr(err));
    } finally {
      setLoading(false);
    }
  }, [novelId]);

  useEffect(() => {
    if (active) void loadEvents();
  }, [active, loadEvents]);

  const openEvent = useCallback(
    async (eventId: string) => {
      setSelectedId(eventId);
      setViewLoading(true);
      setViewError(null);
      try {
        const data = await eventCausalityApi.causalView(novelId, eventId);
        setView(data);
      } catch (err) {
        setView(null);
        setViewError(zhErr(err));
      } finally {
        setViewLoading(false);
      }
    },
    [novelId],
  );

  const filtered = useMemo(() => {
    const kw = keyword.trim();
    if (!kw) return events;
    return events.filter(
      (e) =>
        (e.description || '').includes(kw) ||
        (e.event_type || '').includes(kw) ||
        e.id.includes(kw),
    );
  }, [events, keyword]);

  if (loading) {
    return (
      <div style={{ textAlign: 'center', padding: '40px 0' }}>
        <Spin description="正在加载时间线事件…" />
      </div>
    );
  }

  if (loadError) {
    return (
      <Alert
        type="error"
        showIcon
        title="因果事件加载失败"
        description={loadError}
        action={
          <Button size="small" onClick={() => void loadEvents()}>
            重试
          </Button>
        }
      />
    );
  }

  if (events.length === 0) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description={
          <span>
            还没有时间线事件，因果链无从连起
            <br />
            <Text type="secondary" style={{ fontSize: 12 }}>
              因果链与「时间线」是同一份事件：先在时间线记事件，
              编辑时选「前因事件」，这里就会画出前因后果。
            </Text>
          </span>
        }
      >
        {onGoTimeline && (
          <Button size="small" type="primary" data-testid="causal-go-timeline" onClick={onGoTimeline}>
            去时间线记事件
          </Button>
        )}
      </Empty>
    );
  }

  const renderEventRow = (ev: CausalEvent, opts?: { current?: boolean }) => (
    <button
      key={ev.id}
      type="button"
      onClick={() => void openEvent(ev.id)}
      style={{
        display: 'block',
        width: '100%',
        textAlign: 'left',
        padding: '8px 10px',
        borderRadius: 8,
        border: `1px solid ${opts?.current ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
        background: opts?.current ? 'var(--ds-accent-soft)' : 'var(--ds-surface)',
        cursor: 'pointer',
      }}
    >
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        {ev.story_position && (
          <Tag style={{ margin: 0, fontSize: 11 }}>{ev.story_position}</Tag>
        )}
        {ev.event_type && (
          <Tag color="blue" style={{ margin: 0, fontSize: 11 }}>
            {ev.event_type}
          </Tag>
        )}
        {opts?.current && (
          <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>
            当前事件
          </Tag>
        )}
      </div>
      <Paragraph style={{ margin: '4px 0 0', fontSize: 12.5 }}>
        {ev.description || '（无描述）'}
      </Paragraph>
    </button>
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Text type="secondary" style={{ fontSize: 12 }}>
        时间线事件共 {total} 个，其中 {linkedTotal} 个选了前因事件。
        点任意事件看它的前因链与后果。
        {listTruncated && '列表已截断，只显示前 200 个。'}
      </Text>

      <CausalLinearGraph
        events={filtered}
        selectedId={selectedId}
        onSelect={(id) => void openEvent(id)}
      />

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'minmax(220px, 1fr) minmax(260px, 1.2fr)',
          gap: 12,
          alignItems: 'start',
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <Input
            size="small"
            allowClear
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="筛选事件（描述 / 类型 / id）"
          />
          {filtered.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="没有匹配筛选的事件"
            />
          ) : (
            filtered.map((ev) => (
              <div key={ev.id} style={{ position: 'relative' }}>
                {renderEventRow(ev, { current: ev.id === selectedId })}
                <div style={{ display: 'flex', gap: 4, marginTop: 2, flexWrap: 'wrap' }}>
                  <Tag style={{ margin: 0, fontSize: 11 }}>
                    {ev.parent_event_id ? '有前因' : '无前因（根事件）'}
                  </Tag>
                  <Tag style={{ margin: 0, fontSize: 11 }}>
                    直接后果 {ev.child_count ?? 0}
                  </Tag>
                </div>
              </div>
            ))
          )}
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {!selectedId && (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="从左侧选一个事件，这里显示它的前因链与后果"
            />
          )}
          {selectedId && viewLoading && (
            <div style={{ textAlign: 'center', padding: '32px 0' }}>
              <Spin description="正在查前因后果…" />
            </div>
          )}
          {selectedId && !viewLoading && viewError && (
            <Alert
              type="error"
              showIcon
              title="前因后果查询失败"
              description={viewError}
              action={
                <Button size="small" onClick={() => void openEvent(selectedId)}>
                  重试
                </Button>
              }
            />
          )}
          {selectedId && !viewLoading && !viewError && view && (
            <>
              {!view.integrity.is_valid && (
                <Alert
                  type="warning"
                  showIcon
                  title="因果图完整性异常"
                  description={view.integrity.message || view.integrity.error_code || ''}
                />
              )}
              <Text strong style={{ fontSize: 12.5 }}>
                前因链（{view.ancestors.length}）
                {view.ancestors_truncated && '，已达深度上限截断'}
              </Text>
              {view.ancestors.length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>
                  无前因——这是根事件，或还没挂父事件。
                </Text>
              ) : (
                view.ancestors.map((ev) => renderEventRow(ev))
              )}

              <Text strong style={{ fontSize: 12.5, marginTop: 4 }}>
                当前事件
              </Text>
              {renderEventRow(view.event, { current: true })}

              <Text strong style={{ fontSize: 12.5, marginTop: 4 }}>
                后果（{view.descendants.length}）
                {view.descendants_truncated && '，已达深度上限截断'}
              </Text>
              {view.descendants.length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>
                  暂无后果——还没有事件以它为前因。
                </Text>
              ) : (
                view.descendants.map((ev) => renderEventRow(ev))
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export default CausalChainView;
