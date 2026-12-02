import React, { useEffect, useMemo, useRef, useState } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { useTraceStore, type TraceEvent as TraceEventType } from '../stores/useTraceStore';
import { Icon, type IconName } from '../design-system/icons';
import { sanitizeForRender } from './ai/toolProtocolSanitizer';
// T-360：轨迹口径（轮次/调用/时长/筛选）与对话时间线同源，全部来自这一份投影
import {
  TRACE_EVENT,
  isStreamTraceEvent,
  matchesQuickCategory,
  traceStats,
  traceToCopyText,
  type QuickCategory,
} from './ai/trace/traceProjection';
// T-405：表格视图（时间/事件/状态/用时/tokens）与回合用量胶囊
import { TraceUsageCapsules } from './ai/trace/TraceUsageCapsules';
import {
  buildTraceRows,
  formatDuration,
  formatRelativeClock,
  sortTraceRows,
  traceEventDurationMs,
  type SortDirection,
  type TraceSortKey,
  type TraceTableRow,
} from './ai/trace/traceTable';
import { readTraceViewMode, writeTraceViewMode, type TraceViewMode } from './ai/trace/traceViewPreference';
import {
  TRACE_TABLE_COL_DURATION,
  TRACE_TABLE_COL_EVENT,
  TRACE_TABLE_COL_STATUS,
  TRACE_TABLE_COL_TIME,
  TRACE_TABLE_COL_TOKENS,
  TRACE_TABLE_EMPTY_TOKENS,
  TRACE_VIEW_TABLE,
  TRACE_VIEW_TIMELINE,
} from '../design-system/copy/plainCopy';

/**
 * V3：门禁类事件不再展示（后端研究链路不再发射；此处防御性过滤历史残留）。
 * 研究轨迹只显示真实研究过程，不显示评审拦截类内容。
 */
const HIDDEN_EVENT_TYPES: ReadonlySet<string> = new Set([
  'QUALITY_GATE_STARTED',
  'QUALITY_GATE_PASSED',
  'QUALITY_GATE_FAILED',
  'QUALITY_RESULT',
  'REPAIR_STARTED',
  'REPAIR_COMPLETED',
  'FINAL_GATE_STARTED',
  'FINAL_GATE_COMPLETED',
  'ANSWER_COMMITTED',
  'ANSWER_BLOCKED',
  'CLAIM_CHECK_STARTED',
  'CLAIM_CHECK_COMPLETED',
]);

/** 展开完整事件 JSON 时折叠大字段，避免把正文 / 截图灌进面板 */
const REDACTED_METADATA_KEYS: ReadonlySet<string> = new Set(['url', 'content', 'html', 'screenshot', 'base64']);

type ToneKey = 'accent' | 'success' | 'warning' | 'error' | 'info' | 'purple' | 'pink' | 'muted';

const TONE_STYLE: Record<ToneKey, { color: string; soft: string }> = {
  accent: { color: 'var(--ds-accent)', soft: 'var(--ds-accent-soft)' },
  success: { color: 'var(--ds-success)', soft: 'var(--ds-success-soft)' },
  warning: { color: 'var(--ds-warning)', soft: 'var(--ds-warning-soft)' },
  error: { color: 'var(--ds-error)', soft: 'var(--ds-error-soft)' },
  info: { color: 'var(--ds-info)', soft: 'var(--ds-info-soft)' },
  purple: { color: 'var(--ds-primary)', soft: 'var(--ds-primary-bg)' },
  pink: { color: 'var(--ds-error)', soft: 'var(--ds-error-bg)' },
  muted: { color: 'var(--ds-text-tertiary)', soft: 'var(--ds-surface-selected)' },
};

function eventMeta(eventType: string, status?: string): { icon: IconName; tone: ToneKey } {
  const type = eventType.toUpperCase();
  const runStatus = String(status || '').toUpperCase();
  // T-360：内核流事件（对话同源投影）先判定，避免被通用的 FAILED/ERROR 规则抢先
  if (type === TRACE_EVENT.TURN_START) return { icon: 'flag', tone: 'accent' };
  if (type === TRACE_EVENT.TURN_END) return { icon: 'flag', tone: 'muted' };
  if (type === TRACE_EVENT.STEP_START) return { icon: 'activity', tone: 'info' };
  if (type === TRACE_EVENT.STEP_END) return { icon: 'check-circle', tone: 'success' };
  if (type === TRACE_EVENT.THINKING) return { icon: 'brain', tone: 'purple' };
  if (type === TRACE_EVENT.TOOL_CALL) {
    if (runStatus === 'FAILED') return { icon: 'x-circle', tone: 'error' };
    if (runStatus === 'RUNNING') return { icon: 'wrench', tone: 'info' };
    return { icon: 'wrench', tone: 'success' };
  }
  if (type === TRACE_EVENT.CONTENT) return { icon: 'scroll', tone: 'accent' };
  if (type === TRACE_EVENT.RUN_COMPLETED) return { icon: 'check-circle', tone: 'success' };
  if (type === TRACE_EVENT.RUN_ERROR) return { icon: 'x-circle', tone: 'error' };
  if (type === TRACE_EVENT.RUN_INTERRUPTED) return { icon: 'clock', tone: 'warning' };
  if (type.includes('FAILED') || type.includes('BLOCKED') || type.includes('ERROR')) return { icon: 'x-circle', tone: 'error' };
  if (type.includes('CANCELLED') || type.includes('SUPERSEDED') || type.includes('SKIPPED')) return { icon: 'clock', tone: 'muted' };
  if (type.startsWith('REQUEST_RECEIVED')) return { icon: 'send', tone: 'accent' };
  if (type.startsWith('REQUEST_UNDERSTOOD') || type.startsWith('INTENT_UNDERSTOOD')) return { icon: 'brain', tone: 'purple' };
  if (type.startsWith('CONSTRAINTS')) return { icon: 'lock', tone: 'warning' };
  if (type.startsWith('PLAN_')) return { icon: 'list', tone: 'success' };
  if (type.startsWith('TOOL_DECISION')) return { icon: type.endsWith('COMPLETED') ? 'check-circle' : 'wrench', tone: type.endsWith('COMPLETED') ? 'success' : 'info' };
  if (type.startsWith('PAGE_FETCH') || type.startsWith('CACHE')) return { icon: type.endsWith('COMPLETED') ? 'check-circle' : 'globe', tone: type.endsWith('COMPLETED') ? 'success' : 'info' };
  if (type.startsWith('QUERY')) return { icon: type.endsWith('COMPLETED') ? 'check-circle' : 'search', tone: type.endsWith('COMPLETED') ? 'success' : 'pink' };
  if (type.startsWith('EVIDENCE')) return { icon: type.endsWith('COMPLETED') ? 'check-circle' : 'shield', tone: type.endsWith('COMPLETED') ? 'success' : 'purple' };
  if (type.startsWith('SYNTHESIS')) return { icon: type.endsWith('COMPLETED') ? 'check-circle' : 'layers', tone: type.endsWith('COMPLETED') ? 'success' : 'purple' };
  if (type.startsWith('RESEARCH')) return { icon: type.endsWith('COMPLETED') ? 'check-circle' : 'search', tone: type.endsWith('COMPLETED') ? 'success' : 'info' };
  if (type.startsWith('CANDIDATE')) return { icon: type.endsWith('COMPLETED') ? 'check-circle' : 'target', tone: type.endsWith('COMPLETED') ? 'success' : 'purple' };
  if (type.startsWith('PROGRESS')) return { icon: 'activity', tone: 'warning' };
  return { icon: 'circle-dot', tone: 'muted' };
}

function statusMeta(status: string): { label: string; color: string; soft: string } {
  switch (String(status || '').toUpperCase()) {
    case 'COMPLETED':
    case 'CACHED':
      return { label: '完成', color: 'var(--ds-success)', soft: 'var(--ds-success-soft)' };
    case 'FAILED':
    case 'BLOCKED':
      return { label: '失败', color: 'var(--ds-error)', soft: 'var(--ds-error-soft)' };
    case 'RUNNING':
      return { label: '进行中', color: 'var(--ds-warning)', soft: 'var(--ds-warning-soft)' };
    case 'PLANNED':
      return { label: '计划中', color: 'var(--ds-text-tertiary)', soft: 'var(--ds-surface-selected)' };
    case 'CANCELLED':
      return { label: '已取消', color: 'var(--ds-text-tertiary)', soft: 'var(--ds-surface-selected)' };
    case 'SUPERSEDED':
      return { label: '已替代', color: 'var(--ds-text-tertiary)', soft: 'var(--ds-surface-selected)' };
    case 'SKIPPED':
      return { label: '跳过', color: 'var(--ds-text-tertiary)', soft: 'var(--ds-surface-selected)' };
    default:
      return { label: status || '进行中', color: 'var(--ds-text-tertiary)', soft: 'var(--ds-surface-selected)' };
  }
}

/** trace 事件的时间戳是「秒」（与 completed_at 同源），展示成本地时钟 */
function formatClock(timestamp: number): string {
  if (!Number.isFinite(timestamp)) return '—';
  const date = new Date(timestamp * 1000);
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

/** 复制文本到剪贴板 */
function copyTextSafely(text: string, onSuccess?: () => void) {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(onSuccess).catch(() => fallbackCopy(text, onSuccess));
  } else {
    fallbackCopy(text, onSuccess);
  }
}

function fallbackCopy(text: string, onSuccess?: () => void) {
  try {
    const el = document.createElement('textarea');
    el.value = text;
    el.style.position = 'fixed';
    el.style.opacity = '0';
    document.body.appendChild(el);
    el.select();
    document.execCommand('copy');
    document.body.removeChild(el);
    onSuccess?.();
  } catch {
    // ignore
  }
}

/** 一轮（run）里都发生了什么：工具 / 检索 / 抓取 / 证据… */
const RUN_FAMILIES: ReadonlyArray<{ key: string; label: string; match: (type: string) => boolean }> = [
  { key: 'tool', label: '工具', match: (type) => type.startsWith('TOOL_DECISION') },
  { key: 'query', label: '检索', match: (type) => type.startsWith('QUERY') || type.startsWith('RESEARCH') },
  { key: 'fetch', label: '抓取', match: (type) => type.startsWith('PAGE_FETCH') || type.startsWith('CACHE') },
  { key: 'evidence', label: '证据', match: (type) => type.startsWith('EVIDENCE') },
  { key: 'candidate', label: '候选', match: (type) => type.startsWith('CANDIDATE') },
  { key: 'plan', label: '计划', match: (type) => type.startsWith('PLAN') },
  { key: 'synthesis', label: '综合', match: (type) => type.startsWith('SYNTHESIS') },
];

function summarizeRun(events: TraceEventType[]): string {
  const parts = RUN_FAMILIES
    .map((family) => ({
      label: family.label,
      count: events.filter((event) => family.match(event.event_type.toUpperCase())).length,
    }))
    .filter((entry) => entry.count > 0)
    .map((entry) => `${entry.count} 次${entry.label}`);
  return parts.length > 0 ? parts.join(' · ') : `${events.length} 个事件`;
}

function groupSpanMs(events: TraceEventType[]): number {
  const start = Math.min(...events.map((event) => event.started_at ?? event.timestamp));
  const end = Math.max(...events.map((event) => event.completed_at ?? event.timestamp));
  return Number.isFinite(start) && Number.isFinite(end) ? Math.max(end - start, 0) * 1000 : 0;
}

/** 完整事件 JSON（大字段折叠），即 DeepSeek Harness 轨迹里「点击展开」看到的内容 */
function safeEventJson(event: TraceEventType): string {
  const redact = (value: unknown): unknown => {
    if (Array.isArray(value)) return value.map(redact);
    if (value && typeof value === 'object') {
      return Object.fromEntries(
        Object.entries(value as Record<string, unknown>).map(([key, item]) => [
          key,
          REDACTED_METADATA_KEYS.has(key.toLowerCase()) ? `«已在面板中折叠 ${String(item).length} 字符»` : redact(item),
        ]),
      );
    }
    if (typeof value === 'string' && value.length > 600) return `${value.slice(0, 600)}…（已截断，共 ${value.length} 字符）`;
    return value;
  };
  return JSON.stringify(redact(event), null, 2);
}

interface TraceEventDetailProps {
  event: TraceEventType;
}

/**
 * 一条事件的详情（结构化预览 / 完整 JSON）。
 * T-405：时间线与表格两个视图**共用这一个组件** —— 点开哪一行看到的内容都一样。
 */
const TraceEventDetail: React.FC<TraceEventDetailProps> = ({ event }) => {
  const [detailTab, setDetailTab] = useState<'structured' | 'raw'>('structured');
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const json = safeEventJson(event);

  const handleCopy = (text: string, key: string, e?: React.MouseEvent) => {
    e?.stopPropagation();
    copyTextSafely(text, () => {
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(null), 1500);
    });
  };

  const metadata = event.metadata || {};
  const toolArgs = metadata.arguments ?? metadata.args ?? metadata.params ?? metadata.input ?? null;
  const toolResult = metadata.result ?? metadata.output ?? metadata.response ?? metadata.observation ?? null;
  const errorMsg = metadata.error || metadata.exception || (event.status === 'FAILED' ? event.summary : null);

  return (
    <div
      data-testid="trace-event-detail"
      onClick={(e) => e.stopPropagation()}
      style={{
        marginTop: 10, paddingTop: 8, borderTop: '1px solid var(--ds-separator)',
        cursor: 'default',
      }}
    >
      {/* 详情子标签切换：结构化预览 vs 原始 JSON */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
        <div style={{ display: 'inline-flex', gap: 4, background: 'var(--ds-surface-selected)', padding: 2, borderRadius: 6 }}>
          <button
            type="button"
            onClick={() => setDetailTab('structured')}
            style={{
              border: 'none', borderRadius: 4, padding: '2px 8px', fontSize: 10.5, cursor: 'pointer',
              background: detailTab === 'structured' ? 'var(--ds-canvas)' : 'transparent',
              color: detailTab === 'structured' ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
              fontWeight: detailTab === 'structured' ? 600 : 400,
            }}
          >
            结构化预览
          </button>
          <button
            type="button"
            onClick={() => setDetailTab('raw')}
            style={{
              border: 'none', borderRadius: 4, padding: '2px 8px', fontSize: 10.5, cursor: 'pointer',
              background: detailTab === 'raw' ? 'var(--ds-canvas)' : 'transparent',
              color: detailTab === 'raw' ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
              fontWeight: detailTab === 'raw' ? 600 : 400,
            }}
          >
            完整 JSON
          </button>
        </div>

        {detailTab === 'raw' && (
          <button
            type="button"
            onClick={() => handleCopy(json, 'full-raw')}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 4, padding: '2px 7px',
              borderRadius: 4, border: '1px solid var(--ds-border)', background: 'var(--ds-canvas-secondary)',
              fontSize: 10, color: copiedKey === 'full-raw' ? 'var(--ds-success)' : 'var(--ds-text-secondary)',
              cursor: 'pointer',
            }}
          >
            <Icon name={copiedKey === 'full-raw' ? 'check' : 'copy'} size={10} />
            {copiedKey === 'full-raw' ? '已复制' : '复制 JSON'}
          </button>
        )}
      </div>

      {/* 结构化视图 */}
      {detailTab === 'structured' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {/* 错误提示区 */}
          {errorMsg && (
            <div style={{
              padding: '6px 8px', borderRadius: 6,
              background: 'var(--ds-error-soft)', border: '1px solid var(--ds-error)',
              color: 'var(--ds-error)', fontSize: 11, lineHeight: 1.4,
            }}>
              <b>异常 / 失败原因：</b>
              <div style={{ marginTop: 2, wordBreak: 'break-word' }}>{String(errorMsg)}</div>
            </div>
          )}

          {/* 工具调用参数区 */}
          {toolArgs != null && (
            <div style={{
              background: 'var(--ds-canvas-secondary)', borderRadius: 6, padding: '6px 8px',
              border: '1px solid var(--ds-separator)',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                <span style={{ fontSize: 10.5, fontWeight: 600, color: 'var(--ds-accent)' }}>
                  入参参数 (Input Args)
                </span>
                <button
                  type="button"
                  onClick={() => handleCopy(typeof toolArgs === 'object' ? JSON.stringify(toolArgs, null, 2) : String(toolArgs), 'args')}
                  style={{
                    border: 'none', background: 'transparent', padding: '1px 4px', fontSize: 10,
                    color: copiedKey === 'args' ? 'var(--ds-success)' : 'var(--ds-text-tertiary)',
                    cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 3,
                  }}
                >
                  <Icon name={copiedKey === 'args' ? 'check' : 'copy'} size={10} />
                  {copiedKey === 'args' ? '已复制' : '复制参数'}
                </button>
              </div>
              <pre style={{
                margin: 0, fontSize: 10.5, fontFamily: 'var(--ds-font-mono)', lineHeight: 1.45,
                color: 'var(--ds-text-secondary)', maxHeight: 160, overflow: 'auto',
                whiteSpace: 'pre-wrap', wordBreak: 'break-word',
              }}>
                {typeof toolArgs === 'object' ? JSON.stringify(toolArgs, null, 2) : String(toolArgs)}
              </pre>
            </div>
          )}

          {/* 工具执行结果区 */}
          {toolResult != null && (
            <div style={{
              background: 'var(--ds-canvas-secondary)', borderRadius: 6, padding: '6px 8px',
              border: '1px solid var(--ds-separator)',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                <span style={{ fontSize: 10.5, fontWeight: 600, color: 'var(--ds-success)' }}>
                  执行输出 (Observation / Output)
                </span>
                <button
                  type="button"
                  onClick={() => handleCopy(typeof toolResult === 'object' ? JSON.stringify(toolResult, null, 2) : String(toolResult), 'result')}
                  style={{
                    border: 'none', background: 'transparent', padding: '1px 4px', fontSize: 10,
                    color: copiedKey === 'result' ? 'var(--ds-success)' : 'var(--ds-text-tertiary)',
                    cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 3,
                  }}
                >
                  <Icon name={copiedKey === 'result' ? 'check' : 'copy'} size={10} />
                  {copiedKey === 'result' ? '已复制' : '复制结果'}
                </button>
              </div>
              <pre style={{
                margin: 0, fontSize: 10.5, fontFamily: 'var(--ds-font-mono)', lineHeight: 1.45,
                color: 'var(--ds-text-secondary)', maxHeight: 180, overflow: 'auto',
                whiteSpace: 'pre-wrap', wordBreak: 'break-word',
              }}>
                {typeof toolResult === 'object' ? JSON.stringify(toolResult, null, 2) : String(toolResult)}
              </pre>
            </div>
          )}

          {/* 如果无特定入参和输出，显示普通字段列表 */}
          {!toolArgs && !toolResult && (
            <pre style={{
              margin: 0, padding: '6px 8px', borderRadius: 6,
              background: 'var(--ds-canvas-secondary)', border: '1px solid var(--ds-separator)',
              fontFamily: 'var(--ds-font-mono)', fontSize: 10.5, lineHeight: 1.45,
              color: 'var(--ds-text-secondary)', maxHeight: 180, overflow: 'auto',
              whiteSpace: 'pre-wrap', wordBreak: 'break-word',
            }}>
              {json}
            </pre>
          )}
        </div>
      )}

      {/* 完整 JSON 视图 */}
      {detailTab === 'raw' && (
        <pre style={{
          margin: 0, padding: '8px 10px', borderRadius: 6,
          background: 'var(--ds-canvas-secondary)', border: '1px solid var(--ds-separator)',
          fontFamily: 'var(--ds-font-mono)', fontSize: 10.5, lineHeight: 1.5,
          color: 'var(--ds-text-secondary)', maxHeight: 240, overflow: 'auto',
          whiteSpace: 'pre-wrap', wordBreak: 'break-word',
        }}>
          {json}
        </pre>
      )}
    </div>
  );
};

interface TraceEventRowProps {
  event: TraceEventType;
  isLast: boolean;
  highlighted: boolean;
  isExpanded: boolean;
  onToggleExpand: () => void;
}

const TraceEventRow: React.FC<TraceEventRowProps> = ({
  event,
  isLast,
  highlighted,
  isExpanded,
  onToggleExpand,
}) => {
  const [hovered, setHovered] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const meta = eventMeta(event.event_type, event.status);
  const tone = TONE_STYLE[meta.tone];
  const status = statusMeta(event.status);
  const duration = traceEventDurationMs(event);

  const handleCopy = (text: string, key: string, e?: React.MouseEvent) => {
    e?.stopPropagation();
    copyTextSafely(text, () => {
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(null), 1500);
    });
  };

  // 提取结构化数据（工具入参、输出观察、思考推演）
  const metadata = event.metadata || {};
  const toolName = metadata.tool || metadata.tool_name || (event.event_type.startsWith('TOOL_DECISION') ? metadata.name : null);

  return (
    <div
      id={`trace-evt-${event.event_id}`}
      style={{ display: 'flex', alignItems: 'stretch', position: 'relative' }}
    >
      {/* 时间线导轨：竖线 + 事件节点 */}
      <div style={{ width: 36, flexShrink: 0, position: 'relative' }}>
        {!isLast && (
          <div style={{
            position: 'absolute', left: 17, top: 34, bottom: -6, width: 1,
            background: 'var(--ds-separator)',
          }} />
        )}
        <div style={{
          position: 'relative', margin: '10px 0 0 4px', width: 27, height: 27, borderRadius: 9,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          background: tone.soft, color: tone.color,
          border: `1px solid ${tone.color}33`,
        }}>
          <Icon name={meta.icon} size={13} strokeWidth={2} />
        </div>
      </div>

      {/* 事件卡片：整行可点，点击展开完整事件详情与操作 */}
      <div
        role="button"
        tabIndex={0}
        aria-expanded={isExpanded}
        title="点击展开/收起事件详情"
        onClick={onToggleExpand}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onToggleExpand();
          }
        }}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        style={{
          flex: 1, minWidth: 0, margin: '6px 0 6px 2px', padding: '9px 12px',
          background: isExpanded || hovered ? 'var(--ds-surface-selected)' : 'var(--ds-canvas)',
          border: `1px solid ${highlighted ? 'var(--ds-accent)' : hovered ? 'var(--ds-border-strong, var(--ds-border))' : 'var(--ds-border)'}`,
          borderRadius: 10, boxShadow: highlighted ? '0 0 0 2px var(--ds-accent-soft)' : 'var(--ds-shadow-subtle)',
          cursor: 'pointer', outline: 'none',
          transition: 'background 0.12s ease, border-color 0.12s ease, box-shadow 0.15s ease',
        }}
      >
        {/* 卡片顶栏 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{
            flex: 1, minWidth: 0, fontSize: 11.5, fontWeight: 650, letterSpacing: '0.015em',
            color: 'var(--ds-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          }}>
            {event.event_type.replace(/_/g, ' ')}
          </span>
          <span style={{ flexShrink: 0, fontSize: 10.5, color: 'var(--ds-text-tertiary)', fontVariantNumeric: 'tabular-nums' }}>
            {formatClock(event.timestamp)}
            <span style={{ marginLeft: 6 }}>#{event.seq}</span>
            {duration != null && <span style={{ marginLeft: 6 }}>{formatDuration(duration)}</span>}
          </span>

          {/* 快捷复制该事件操作 */}
          <button
            type="button"
            title="复制此事件完整 JSON"
            onClick={(e) => handleCopy(safeEventJson(event), `event-${event.event_id}`, e)}
            style={{
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
              width: 22, height: 22, padding: 0, borderRadius: 5, border: 'none',
              background: copiedKey === `event-${event.event_id}` ? 'var(--ds-success-soft)' : 'transparent',
              color: copiedKey === `event-${event.event_id}` ? 'var(--ds-success)' : 'var(--ds-text-tertiary)',
              cursor: 'pointer', flexShrink: 0,
            }}
          >
            <Icon name={copiedKey === `event-${event.event_id}` ? 'check' : 'copy'} size={11} />
          </button>

          <Icon
            name={isExpanded ? 'chevron-up' : 'chevron-down'}
            size={12}
            style={{ flexShrink: 0, color: 'var(--ds-text-tertiary)' }}
          />
        </div>

        {/* 摘要与说明 */}
        {event.summary && (
          <div style={{
            marginTop: 4, fontSize: 12, lineHeight: 1.5, color: 'var(--ds-text-secondary)',
            wordBreak: 'break-word',
          }}>
            {sanitizeForRender(event.summary).text}
          </div>
        )}

        {/* 状态与元信息标签 */}
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 5, marginTop: 6 }}>
          <span style={{
            display: 'inline-flex', alignItems: 'center', gap: 4, padding: '1px 7px',
            borderRadius: 999, fontSize: 10, fontWeight: 600, color: status.color, background: status.soft,
          }}>
            <span style={{ width: 5, height: 5, borderRadius: '50%', background: status.color }} />
            {status.label}
          </span>
          {event.stage && (
            <span style={{
              padding: '1px 7px', borderRadius: 999, fontSize: 10,
              color: 'var(--ds-text-tertiary)', background: 'var(--ds-surface-selected)',
            }}>
              {event.stage}
            </span>
          )}
          {toolName && (
            <span style={{
              padding: '1px 7px', borderRadius: 999, fontSize: 10, fontWeight: 550,
              color: 'var(--ds-accent)', background: 'var(--ds-accent-soft)',
            }}>
              🔧 {String(toolName)}
            </span>
          )}
          {event.parallel_group_id && (
            <span style={{
              padding: '1px 7px', borderRadius: 999, fontSize: 10,
              color: TONE_STYLE.purple.color, background: TONE_STYLE.purple.soft,
            }}>
              并行组 {event.parallel_group_id}
            </span>
          )}
        </div>

        {/* 展开的详情（T-405：与表格视图共用同一个组件） */}
        {isExpanded && <TraceEventDetail event={event} />}
      </div>
    </div>
  );
};

/* ==================== T-405：表格视图 ==================== */

const TABLE_GRID = '92px minmax(0, 1.7fr) 62px 62px minmax(88px, 132px)';

interface TraceTableHeaderProps {
  sortKey: TraceSortKey;
  sortDirection: SortDirection;
  onSort: (key: TraceSortKey) => void;
}

const TraceTableHeader: React.FC<TraceTableHeaderProps> = ({ sortKey, sortDirection, onSort }) => {
  const sortable = (key: TraceSortKey, label: string) => {
    const active = sortKey === key;
    return (
      <button
        type="button"
        data-testid={`trace-sort-${key}`}
        aria-sort={active ? (sortDirection === 'asc' ? 'ascending' : 'descending') : 'none'}
        title={active && sortDirection === 'asc' ? '点击按降序' : '点击按升序'}
        onClick={() => onSort(key)}
        style={{
          display: 'inline-flex', alignItems: 'center', gap: 3, padding: 0,
          border: 'none', background: 'transparent', cursor: 'pointer',
          fontSize: 10.5, fontWeight: 650, letterSpacing: '0.02em',
          color: active ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
        }}
      >
        {label}
        <Icon name={active && sortDirection === 'desc' ? 'chevron-down' : 'chevron-up'} size={10} />
      </button>
    );
  };

  return (
    <div role="row" style={{
      display: 'grid', gridTemplateColumns: TABLE_GRID, gap: 8,
      padding: '0 10px 6px', borderBottom: '1px solid var(--ds-separator)',
    }}>
      <div role="columnheader">{sortable('time', TRACE_TABLE_COL_TIME)}</div>
      <div role="columnheader" style={{ fontSize: 10.5, fontWeight: 650, color: 'var(--ds-text-tertiary)' }}>{TRACE_TABLE_COL_EVENT}</div>
      <div role="columnheader" style={{ fontSize: 10.5, fontWeight: 650, color: 'var(--ds-text-tertiary)' }}>{TRACE_TABLE_COL_STATUS}</div>
      <div role="columnheader">{sortable('duration', TRACE_TABLE_COL_DURATION)}</div>
      <div role="columnheader" style={{ fontSize: 10.5, fontWeight: 650, color: 'var(--ds-text-tertiary)' }}>{TRACE_TABLE_COL_TOKENS}</div>
    </div>
  );
};

interface TraceTableRowViewProps {
  row: TraceTableRow;
  expanded: boolean;
  onToggle: () => void;
}

/** 表格一行：五列 + 点开详情（详情与时间线是同一个组件） */
const TraceTableRowView: React.FC<TraceTableRowViewProps> = ({ row, expanded, onToggle }) => {
  const { event } = row;
  const status = statusMeta(event.status);
  return (
    <div
      role="presentation"
      data-testid="trace-table-row"
      data-failed={row.failed ? '1' : '0'}
      style={{
        borderBottom: '1px solid var(--ds-separator)',
        background: row.failed
          ? 'var(--ds-error-soft)'
          : expanded ? 'var(--ds-surface-selected)' : 'transparent',
        borderLeft: row.failed ? '2px solid var(--ds-error)' : '2px solid transparent',
      }}
    >
      <div
        role="row"
        tabIndex={0}
        data-testid="trace-table-row-main"
        aria-expanded={expanded}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onToggle();
          }
        }}
        style={{
          display: 'grid', gridTemplateColumns: TABLE_GRID, gap: 8, alignItems: 'center',
          padding: '7px 10px', cursor: 'pointer', outline: 'none',
        }}
      >
        <span role="cell" data-testid="trace-cell-time" style={{
          fontSize: 10.5, color: 'var(--ds-text-tertiary)',
          fontFamily: 'var(--ds-font-mono)', fontVariantNumeric: 'tabular-nums',
        }}>
          {formatRelativeClock(row.offsetMs)}
        </span>
        <span role="cell" data-testid="trace-cell-event" title={event.summary || event.event_type} style={{
          minWidth: 0, fontSize: 11.5, fontWeight: 600,
          color: row.failed ? 'var(--ds-error)' : 'var(--ds-text-primary)',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>
          {event.event_type.replace(/_/g, ' ')}
        </span>
        <span role="cell" style={{
          display: 'inline-flex', alignItems: 'center', gap: 4,
          fontSize: 10, fontWeight: 600, color: status.color,
        }}>
          <span style={{ width: 5, height: 5, borderRadius: '50%', background: status.color }} />
          {status.label}
        </span>
        <span role="cell" data-testid="trace-cell-duration" style={{
          fontSize: 10.5, color: 'var(--ds-text-secondary)', fontVariantNumeric: 'tabular-nums',
        }}>
          {row.durationMs != null ? formatDuration(row.durationMs) : '—'}
        </span>
        <span role="cell" data-testid="trace-cell-tokens" style={{
          fontSize: 10.5, color: 'var(--ds-text-tertiary)', fontVariantNumeric: 'tabular-nums',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>
          {row.tokens || TRACE_TABLE_EMPTY_TOKENS}
        </span>
      </div>
      {expanded && (
        <div style={{ padding: '0 10px 8px' }}>
          <TraceEventDetail event={event} />
        </div>
      )}
    </div>
  );
};

interface TraceGroupHeaderProps {
  index: number;
  events: TraceEventType[];
  collapsed: boolean;
  onToggle: () => void;
}

const TraceGroupHeader: React.FC<TraceGroupHeaderProps> = ({ index, events, collapsed, onToggle }) => (
  <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 0 1px', flexShrink: 0 }}>
    <button
      type="button"
      aria-expanded={!collapsed}
      onClick={onToggle}
      title={collapsed ? '展开这一轮' : '折叠这一轮'}
      style={{
        display: 'inline-flex', alignItems: 'center', gap: 5, padding: '1px 7px',
        border: '1px solid var(--ds-separator)', borderRadius: 999, background: 'var(--ds-canvas-secondary)',
        color: 'var(--ds-text-secondary)', fontSize: 10.5, fontWeight: 650, cursor: 'pointer',
      }}
    >
      <Icon name={collapsed ? 'chevron-right' : 'chevron-down'} size={11} />
      轮次 {index}
      <span style={{ color: 'var(--ds-text-tertiary)', fontWeight: 500 }}>{events.length}</span>
      <span style={{ color: 'var(--ds-text-tertiary)', fontWeight: 500 }}>{formatDuration(groupSpanMs(events))}</span>
    </button>
    <span style={{ flex: 1, minWidth: 8, height: 1, background: 'var(--ds-separator)' }} />
    <span style={{
      fontSize: 10.5, color: 'var(--ds-text-tertiary)', whiteSpace: 'nowrap',
      overflow: 'hidden', textOverflow: 'ellipsis',
    }}>
      {summarizeRun(events)}
    </span>
  </div>
);

interface TypeFilterDropdownProps {
  entries: Array<{ type: string; count: number }>;
  selected: string[];
  onChange: (types: string[]) => void;
}

const TypeFilterDropdown: React.FC<TypeFilterDropdownProps> = ({ entries, selected, onChange }) => {
  const [open, setOpen] = useState(false);
  const selectedSet = new Set(selected);

  const toggleType = (type: string) => {
    const next = new Set(selectedSet);
    if (next.has(type)) next.delete(type);
    else next.add(type);
    onChange(Array.from(next));
  };

  return (
    <div style={{ position: 'relative', flexShrink: 0 }}>
      <button
        type="button"
        title="按事件类型过滤"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        style={{
          display: 'inline-flex', alignItems: 'center', gap: 4, height: 24, padding: '0 8px',
          borderRadius: 6, cursor: 'pointer', fontSize: 11,
          border: `1px solid ${selected.length > 0 ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
          background: selected.length > 0 ? 'var(--ds-accent-soft)' : 'var(--ds-canvas-secondary)',
          color: selected.length > 0 ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
        }}
      >
        <Icon name="filter" size={11} />
        类型{selected.length > 0 ? ` · ${selected.length}` : ''}
        <Icon name={open ? 'chevron-up' : 'chevron-down'} size={11} />
      </button>

      {open && (
        <>
          <div
            onClick={() => setOpen(false)}
            style={{ position: 'fixed', inset: 0, zIndex: DS_Z.modal, background: 'transparent' }}
          />
          <div style={{
            position: 'absolute', right: 0, top: 28, zIndex: DS_Z.panel, width: 240, maxHeight: 264,
            overflowY: 'auto', padding: '6px 4px', borderRadius: 8,
            background: 'var(--ds-canvas)', border: '1px solid var(--ds-border)',
            boxShadow: 'var(--ds-shadow-dropdown)',
          }}>
            <div style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between',
              padding: '2px 6px 6px', fontSize: 10, color: 'var(--ds-text-tertiary)',
            }}>
              <span>事件类型</span>
              <button
                type="button"
                onClick={() => onChange([])}
                disabled={selected.length === 0}
                style={{
                  border: 'none', background: 'transparent', padding: 0, fontSize: 10,
                  color: selected.length > 0 ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
                  cursor: selected.length > 0 ? 'pointer' : 'default',
                }}
              >
                全部显示
              </button>
            </div>
            {entries.map(({ type, count }) => (
              <label
                key={type}
                style={{
                  display: 'flex', alignItems: 'center', gap: 7, padding: '4px 6px',
                  borderRadius: 5, cursor: 'pointer', fontSize: 11,
                  color: selectedSet.has(type) ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
                }}
              >
                <input
                  type="checkbox"
                  checked={selectedSet.has(type)}
                  onChange={() => toggleType(type)}
                  style={{ margin: 0, accentColor: 'var(--ds-accent)' }}
                />
                <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {type.replace(/_/g, ' ')}
                </span>
                <span style={{ color: 'var(--ds-text-tertiary)', fontVariantNumeric: 'tabular-nums' }}>{count}</span>
              </label>
            ))}
          </div>
        </>
      )}
    </div>
  );
};

interface TracePanelProps {
  onClose?: () => void;
}

export const TracePanel: React.FC<TracePanelProps> = ({ onClose }) => {
  const {
    activeTrace,
    getFilteredEvents,
    traceFilter,
    setTraceFilter,
  } = useTraceStore();

  const [typeFilter, setTypeFilter] = useState<string[]>([]);
  const [quickCategory, setQuickCategory] = useState<QuickCategory>('all');
  const [collapsedGroups, setCollapsedGroups] = useState<string[]>([]);
  const [expandedEventIds, setExpandedEventIds] = useState<Set<string>>(new Set());
  const [highlightedSeq, setHighlightedSeq] = useState<number | null>(null);
  const [followTail, setFollowTail] = useState<boolean>(true);
  const [fullTraceCopied, setFullTraceCopied] = useState<boolean>(false);
  // 进行中的「时长」每秒往前走；收尾后 traceStats 定格，不再刷新
  const [nowTick, setNowTick] = useState<number>(() => Date.now());
  // T-405：时间线 / 表格二选一，选择记在 localStorage；排序只在表格里用
  const [viewMode, setViewMode] = useState<TraceViewMode>(() => readTraceViewMode());
  const [sortKey, setSortKey] = useState<TraceSortKey>('time');
  const [sortDirection, setSortDirection] = useState<SortDirection>('asc');

  // DeepSeek Harness：Esc 退出轨迹视图
  useEffect(() => {
    if (!onClose) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  // 搜索命中的事件高亮只闪一次，避免长期挂在界面上
  useEffect(() => {
    if (highlightedSeq == null) return;
    const timer = window.setTimeout(() => setHighlightedSeq(null), 1600);
    return () => window.clearTimeout(timer);
  }, [highlightedSeq]);

  const visibleEvents = useMemo(
    () => getFilteredEvents().filter((event) => !HIDDEN_EVENT_TYPES.has(event.event_type)),
    [getFilteredEvents, activeTrace, traceFilter],
  );

  const typeEntries = useMemo(() => {
    const counter = new Map<string, number>();
    visibleEvents.forEach((event) => counter.set(event.event_type, (counter.get(event.event_type) || 0) + 1));
    return Array.from(counter, ([type, count]) => ({ type, count }))
      .sort((a, b) => b.count - a.count || a.type.localeCompare(b.type));
  }, [visibleEvents]);

  // 快捷类别过滤（全部 / 仅工具 / 仅思考 / 仅异常）——口径在 traceProjection，面板不另写一套
  const categoryFilteredEvents = useMemo(
    () => visibleEvents.filter((e) => matchesQuickCategory(e, quickCategory)),
    [visibleEvents, quickCategory],
  );

  const events = useMemo(
    () => (typeFilter.length === 0 ? categoryFilteredEvents : categoryFilteredEvents.filter((event) => typeFilter.includes(event.event_type))),
    [categoryFilteredEvents, typeFilter],
  );

  // 表格行：同一批事件 ⇒ 相对时间 / 用时 / tokens（排序只在用户点表头时发生）
  const tableRows = useMemo(
    () => sortTraceRows(buildTraceRows(events), sortKey, sortDirection),
    [events, sortKey, sortDirection],
  );

  const switchView = (mode: TraceViewMode) => {
    setViewMode(mode);
    writeTraceViewMode(mode);
  };

  // 点表头：同一列再点一次翻转方向，换列从升序开始
  const handleSort = (key: TraceSortKey) => {
    if (key === sortKey) {
      setSortDirection((prev) => (prev === 'asc' ? 'desc' : 'asc'));
      return;
    }
    setSortKey(key);
    setSortDirection('asc');
  };

  // 头部统计（轮次/调用/时长）：同一份投影口径；进行中每秒刷新，收尾即定格
  const stats = useMemo(() => traceStats(events, nowTick), [events, nowTick]);
  const duration = stats.durationMs;
  useEffect(() => {
    if (!stats.running) return;
    const timer = window.setInterval(() => setNowTick(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [stats.running]);
  const listRef = useRef<HTMLDivElement>(null);

  // 流式追加时跟随尾部；用户向上滚动后暂停跟随，避免打断回看。
  useEffect(() => {
    if (!followTail) return;
    const el = listRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [events.length, followTail]);

  const overview = useMemo(() => {
    const timed = events.filter((e) => typeof e.timestamp === 'number' && Number.isFinite(e.timestamp));
    if (timed.length === 0) return null;
    const start = Math.min(...timed.map((e) => e.started_at ?? e.timestamp));
    const end = Math.max(
      ...timed.map((e) => e.completed_at ?? e.timestamp),
      start + 0.001,
    );
    const span = Math.max(end - start, 0.001);
    const lanes: Array<{ key: 'input' | 'model' | 'tools'; label: string; color: string }> = [
      { key: 'input', label: '输入', color: 'var(--ds-accent)' },
      { key: 'model', label: '模型', color: 'var(--ds-primary)' },
      { key: 'tools', label: '工具', color: 'var(--ds-warning)' },
    ];
    const laneOf = (type: string): 'input' | 'model' | 'tools' => {
      const t = type.toUpperCase();
      if (t.startsWith('REQUEST_') || t.startsWith('CONSTRAINTS') || t.startsWith('PLAN_') || t.startsWith('INTENT_')) return 'input';
      if (t.startsWith('TOOL_DECISION') || t.startsWith('SYNTHESIS') || t.startsWith('PROGRESS')) return 'model';
      return 'tools';
    };
    const spans = timed.map((e) => {
      const s = e.started_at ?? e.timestamp;
      const en = e.completed_at ?? (e.timestamp + Math.max((e.duration_ms ?? 120) / 1000, 0.08));
      return {
        event: e,
        lane: laneOf(e.event_type),
        left: Math.max(0, Math.min(100, ((s - start) / span) * 100)),
        width: Math.max(0.6, Math.min(100, ((en - s) / span) * 100)),
        color: e.status === 'FAILED' || e.status === 'BLOCKED'
          ? 'var(--ds-error)'
          : lanes.find((l) => l.key === laneOf(e.event_type))?.color || 'var(--ds-accent)',
        title: `${formatClock(e.timestamp)} · ${e.event_type.replace(/_/g, ' ')}${e.summary ? ` · ${e.summary}` : ''}`,
      };
    });
    return { start, end, lanes, spans };
  }, [events]);

  const groups = useMemo(() => {
    const buckets = new Map<string, TraceEventType[]>();
    events.forEach((event) => {
      const key = event.generation_id || 'run';
      const bucket = buckets.get(key);
      if (bucket) bucket.push(event);
      else buckets.set(key, [event]);
    });
    return Array.from(buckets, ([key, groupEvents]) => ({ key, events: groupEvents }));
  }, [events]);

  // 轮次 / 调用：内核流用投影口径（轮次=turn 数、调用=工具条目数）；
  // 老链路（研究任务）没有 turn 概念，仍按生成批次与完成事件统计，两种来源都不编数字。
  const hasKernelStream = events.some(isStreamTraceEvent);
  const turnCount = hasKernelStream
    ? stats.turnCount
    : Math.max(1, new Set(events.map((e) => e.generation_id).filter(Boolean)).size);
  const callCount = hasKernelStream
    ? stats.callCount
    : events.filter((e) =>
      /TOOL_DECISION_COMPLETED|QUERY_COMPLETED|PAGE_FETCH_COMPLETED|EVIDENCE_COMPLETED/.test(e.event_type),
    ).length;

  // 点击甘特图块：展开所属轮次 + 滚动定位 + 自动展开卡片详情
  const jumpToEvent = (event: TraceEventType) => {
    setFollowTail(false);
    setHighlightedSeq(event.seq);

    // 自动展开所在轮次
    if (event.generation_id && collapsedGroups.includes(event.generation_id)) {
      setCollapsedGroups((prev) => prev.filter((k) => k !== event.generation_id));
    }

    // 自动展开该事件卡片
    setExpandedEventIds((prev) => {
      const next = new Set(prev);
      next.add(event.event_id);
      return next;
    });

    document.getElementById(`trace-evt-${event.event_id}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  };

  // 一键全部展开 / 全部收起
  const allExpanded = events.length > 0 && events.every((e) => expandedEventIds.has(e.event_id));
  const toggleExpandAll = () => {
    if (allExpanded) {
      setExpandedEventIds(new Set());
    } else {
      setExpandedEventIds(new Set(events.map((e) => e.event_id)));
    }
  };

  const toggleEventExpand = (eventId: string) => {
    setExpandedEventIds((prev) => {
      const next = new Set(prev);
      if (next.has(eventId)) next.delete(eventId);
      else next.add(eventId);
      return next;
    });
  };

  // 复制完整轨迹 JSON
  const handleCopyFullTrace = () => {
    const fullJson = traceToCopyText(events);
    copyTextSafely(fullJson, () => {
      setFullTraceCopied(true);
      setTimeout(() => setFullTraceCopied(false), 1600);
    });
  };

  if (!activeTrace) {
    return (
      <div style={{
        height: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
        gap: 8, color: 'var(--ds-text-tertiary)', background: 'var(--ds-surface)', padding: 24,
      }}>
        <Icon name="search" size={28} />
        <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>暂无轨迹数据</div>
        <div style={{ fontSize: 11 }}>发送消息后将显示实时处理轨迹</div>
      </div>
    );
  }

  return (
    <div className="trace-panel" style={{
      height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0,
      background: 'var(--ds-surface)', color: 'var(--ds-text-primary)',
    }}>
      {/* 顶层工具栏：指标统计 + 快捷操作 */}
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8,
        padding: '8px 12px 6px', flexShrink: 0, borderBottom: '1px solid var(--ds-separator)',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>
            时长 <b style={{ color: 'var(--ds-text-secondary)', fontWeight: 600 }}>{formatDuration(duration)}</b>
          </span>
          <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>
            轮次 <b style={{ color: 'var(--ds-text-secondary)', fontWeight: 600 }}>{turnCount}</b>
          </span>
          <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>
            调用 <b style={{ color: 'var(--ds-text-secondary)', fontWeight: 600 }}>{callCount}</b>
          </span>
        </div>

        {/* 快捷操作组：视图切换、全部展开/折叠、跟随最新开关、一键导出 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
          {/* T-405：时间线 / 表格 二选一（选择记在 localStorage） */}
          <div style={{
            display: 'inline-flex', gap: 2, padding: 2, borderRadius: 6,
            background: 'var(--ds-surface-selected)',
          }}>
            {(['timeline', 'table'] as const).map((mode) => {
              const active = viewMode === mode;
              const label = mode === 'timeline' ? TRACE_VIEW_TIMELINE : TRACE_VIEW_TABLE;
              return (
                <button
                  key={mode}
                  type="button"
                  data-testid={`trace-view-${mode}`}
                  aria-pressed={active}
                  title={mode === 'timeline' ? '按时间线看轨迹' : '按表格看轨迹（时间 / 事件 / 状态 / 用时 / tokens）'}
                  onClick={() => switchView(mode)}
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 4, height: 20, padding: '0 8px',
                    borderRadius: 4, border: 'none', cursor: 'pointer', fontSize: 10.5,
                    fontWeight: active ? 650 : 400,
                    background: active ? 'var(--ds-canvas)' : 'transparent',
                    color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
                  }}
                >
                  <Icon name={mode === 'timeline' ? 'activity' : 'list'} size={11} />
                  {label}
                </button>
              );
            })}
          </div>

          <button
            type="button"
            title={allExpanded ? '折叠所有卡片明细' : '展开所有卡片明细'}
            onClick={toggleExpandAll}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 4, height: 22, padding: '0 7px',
              borderRadius: 5, border: '1px solid var(--ds-border)', background: 'var(--ds-canvas-secondary)',
              color: 'var(--ds-text-secondary)', fontSize: 10.5, cursor: 'pointer',
            }}
          >
            <Icon name={allExpanded ? 'chevron-up' : 'chevron-down'} size={11} />
            {allExpanded ? '收起全部' : '展开全部'}
          </button>

          <button
            type="button"
            title={followTail ? '自动跟随最新轨迹（点击暂停）' : '已暂停跟随（点击恢复跟随最新）'}
            onClick={() => setFollowTail(!followTail)}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 4, height: 22, padding: '0 7px',
              borderRadius: 5, border: `1px solid ${followTail ? 'var(--ds-success)' : 'var(--ds-border)'}`,
              background: followTail ? 'var(--ds-success-soft)' : 'var(--ds-canvas-secondary)',
              color: followTail ? 'var(--ds-success)' : 'var(--ds-text-tertiary)', fontSize: 10.5, cursor: 'pointer',
            }}
          >
            <span style={{ width: 5, height: 5, borderRadius: '50%', background: followTail ? 'var(--ds-success)' : 'var(--ds-text-tertiary)' }} />
            {followTail ? '跟随最新' : '锁定视图'}
          </button>

          <button
            type="button"
            title="一键复制完整轨迹 JSON"
            onClick={handleCopyFullTrace}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 4, height: 22, padding: '0 7px',
              borderRadius: 5, border: '1px solid var(--ds-border)', background: 'var(--ds-canvas-secondary)',
              color: fullTraceCopied ? 'var(--ds-success)' : 'var(--ds-text-secondary)', fontSize: 10.5, cursor: 'pointer',
            }}
          >
            <Icon name={fullTraceCopied ? 'check' : 'copy'} size={11} />
            {fullTraceCopied ? '已复制' : '复制轨迹'}
          </button>
        </div>
      </div>

      {/* 搜索 + 分类快捷 Pills */}
      <div style={{
        display: 'flex', alignItems: 'center', gap: 8, padding: '6px 12px 6px',
        flexShrink: 0,
      }}>
        {/* 快速分流 Pills（DeepSeek Harness 范式） */}
        <div style={{ display: 'inline-flex', gap: 3, flexShrink: 0 }}>
          {(['all', 'tools', 'thinking', 'errors'] as const).map((cat) => {
            const labels = {
              all: '全部',
              tools: '工具',
              thinking: '思考',
              errors: '异常',
            };
            const active = quickCategory === cat;
            return (
              <button
                key={cat}
                type="button"
                onClick={() => setQuickCategory(cat)}
                style={{
                  border: 'none', borderRadius: 5, padding: '2px 7px', fontSize: 11,
                  background: active ? 'var(--ds-accent)' : 'var(--ds-surface-selected)',
                  color: active ? 'var(--ds-text-inverse)' : 'var(--ds-text-secondary)',
                  fontWeight: active ? 600 : 400, cursor: 'pointer',
                  transition: 'background 0.12s ease',
                }}
              >
                {labels[cat]}
              </button>
            );
          })}
        </div>

        {/* 搜索框 */}
        <div style={{ position: 'relative', flex: 1, minWidth: 0 }}>
          <Icon name="search" size={11} style={{
            position: 'absolute', left: 8, top: '50%', transform: 'translateY(-50%)',
            color: 'var(--ds-text-tertiary)', pointerEvents: 'none',
          }} />
          <input
            type="text"
            value={traceFilter}
            onChange={(e) => setTraceFilter(e.target.value)}
            placeholder="搜索轨迹内容..."
            style={{
              width: '100%', height: 24, boxSizing: 'border-box', padding: '0 8px 0 24px',
              borderRadius: 6, border: '1px solid var(--ds-border)',
              background: 'var(--ds-canvas-secondary)', color: 'var(--ds-text-primary)',
              fontSize: 11, outline: 'none',
            }}
          />
        </div>

        <TypeFilterDropdown entries={typeEntries} selected={typeFilter} onChange={setTypeFilter} />
      </div>

      {/* 时间概览甘特图：输入 / 模型 / 工具 三轨（点击色块可直达并展开对应事件） */}
      {overview && (
        <div style={{
          display: 'grid', gridTemplateColumns: '34px minmax(0, 1fr)', height: 56,
          flexShrink: 0, margin: '0 12px 6px', borderRadius: 8,
          background: 'var(--ds-canvas-secondary)', border: '1px solid var(--ds-separator)',
          overflow: 'hidden',
        }}>
          <div style={{ position: 'relative', borderRight: '1px solid var(--ds-separator)' }}>
            {overview.lanes.map((lane, idx) => (
              <span key={lane.key} style={{
                position: 'absolute', right: 4, top: 7 + idx * 14,
                fontSize: 9.5, lineHeight: 1, color: 'var(--ds-text-tertiary)',
              }}>
                {lane.label}
              </span>
            ))}
          </div>
          <div style={{ position: 'relative' }}>
            {[1, 2, 3].map((i) => (
              <div key={i} style={{
                position: 'absolute', left: `${(i / 4) * 100}%`, top: 5, bottom: 5, width: 1,
                background: 'var(--ds-separator)',
              }} />
            ))}
            {overview.spans.map((span) => {
              const laneIdx = overview.lanes.findIndex((l) => l.key === span.lane);
              return (
                <button
                  key={span.event.event_id}
                  type="button"
                  title={span.title}
                  onClick={() => jumpToEvent(span.event)}
                  style={{
                    position: 'absolute', top: 7 + laneIdx * 14, height: 8, padding: 0,
                    left: `${span.left}%`, width: `${span.width}%`,
                    minWidth: 2, maxWidth: '100%', border: 'none', borderRadius: 3,
                    background: span.color, opacity: 0.78, cursor: 'pointer',
                  }}
                />
              );
            })}
          </div>
        </div>
      )}

      {/* 事件记录列表容器 */}
      <div
        ref={listRef}
        className="trace-events-container"
        onScroll={(e) => {
          const el = e.currentTarget;
          const isNearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
          if (followTail && !isNearBottom) {
            setFollowTail(false);
          }
        }}
        style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '0 12px 8px', position: 'relative' }}
      >
        {events.length === 0 ? (
          <div style={{
            display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6,
            padding: '36px 0', color: 'var(--ds-text-tertiary)', fontSize: 12,
          }}>
            <Icon name="activity" size={22} />
            {traceFilter || typeFilter.length > 0 || quickCategory !== 'all' ? '没有匹配的轨迹事件' : '等待事件...'}
          </div>
        ) : viewMode === 'table' ? (
          /* T-405：表格视图 —— 五列可排序，行可点开（详情与时间线同一个组件） */
          <div data-testid="trace-table" role="table" aria-label="轨迹表格" style={{ paddingTop: 8 }}>
            <TraceTableHeader sortKey={sortKey} sortDirection={sortDirection} onSort={handleSort} />
            {tableRows.map((row) => (
              <TraceTableRowView
                key={row.event.event_id}
                row={row}
                expanded={expandedEventIds.has(row.event.event_id)}
                onToggle={() => toggleEventExpand(row.event.event_id)}
              />
            ))}
            {/* 整轮合计的用量胶囊（表格把各轮摊平成一张表，胶囊挂在表尾） */}
            <TraceUsageCapsules events={events} />
          </div>
        ) : (
          groups.map((group, groupIdx) => {
            const collapsed = collapsedGroups.includes(group.key);
            return (
              <React.Fragment key={group.key}>
                <TraceGroupHeader
                  index={groupIdx + 1}
                  events={group.events}
                  collapsed={collapsed}
                  onToggle={() => setCollapsedGroups((prev) => (
                    prev.includes(group.key) ? prev.filter((k) => k !== group.key) : [...prev, group.key]
                  ))}
                />
                {!collapsed && group.events.map((event, idx) => (
                  <TraceEventRow
                    key={event.event_id}
                    event={event}
                    isLast={groupIdx === groups.length - 1 && idx === group.events.length - 1}
                    highlighted={highlightedSeq === event.seq}
                    isExpanded={expandedEventIds.has(event.event_id)}
                    onToggleExpand={() => toggleEventExpand(event.event_id)}
                  />
                ))}
                {/* T-405：回合结束处的用量胶囊（有数据才出，没有就整块不渲染） */}
                {!collapsed && <TraceUsageCapsules events={group.events} />}
              </React.Fragment>
            );
          })
        )}
      </div>

      {/* 底部悬浮：未跟随最新时的快速回到最新按钮 */}
      {!followTail && events.length > 0 && (
        <div style={{ position: 'relative', width: '100%', height: 0, pointerEvents: 'none' }}>
          <button
            type="button"
            onClick={() => {
              setFollowTail(true);
              const el = listRef.current;
              if (el) el.scrollTop = el.scrollHeight;
            }}
            style={{
              position: 'absolute', right: 16, bottom: 8, pointerEvents: 'auto',
              display: 'inline-flex', alignItems: 'center', gap: 5, padding: '4px 10px',
              borderRadius: 999, border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)', color: 'var(--ds-accent)',
              fontSize: 11, fontWeight: 600, boxShadow: 'var(--ds-shadow-dropdown)',
              cursor: 'pointer',
            }}
          >
            <Icon name="arrow-down" size={11} />
            回到底部
          </button>
        </div>
      )}

      {/* 底部图例 + Request 信息 */}
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8,
        padding: '6px 12px', borderTop: '1px solid var(--ds-separator)', flexShrink: 0,
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 10, color: 'var(--ds-text-tertiary)' }}>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--ds-success)' }} />完成
          </span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--ds-error)' }} />失败
          </span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--ds-warning)' }} />进行中
          </span>
        </div>
        <span
          title={activeTrace.request_id}
          style={{
            fontSize: 10, color: 'var(--ds-text-tertiary)', fontFamily: 'var(--ds-font-mono)',
            maxWidth: 150, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          }}
        >
          {activeTrace.request_id.slice(0, 12)}…
        </span>
      </div>
    </div>
  );
};

export default TracePanel;
