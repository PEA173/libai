/**
 * SessionLedger —— 轨迹页的新本体：**会话账本**（T-442）。
 *
 * 用户原话：「轨迹改成会话账本：按轮列 输入/输出/思考/模型/工具调用与结果/耗时」。
 *
 * 两件事在这一页里同时成立：
 *  1. 默认看到的是**按轮的账**（本文件渲染，数据由 sessionLedger.ts 投影）；
 *  2. 原来的业务审计台账（components/TracePanel）**不删**，退到页头那颗
 *     「详细日志」二级入口后面 —— 排障还要用，但不新开一级导航，也不抢默认视线。
 *
 * 三处面板共用这一份（全局 / 孵化 / 创作 经由 components/ai/TracePanel.tsx 的转出），
 * 所以长得一样、口径一样；面板只把「当前模型」和「这个会话里用户说过的话」交进来，
 * 交不出来就不显示那一行，不编。
 */
import React, { useEffect, useMemo, useState } from 'react';
import { Icon } from '@/design-system/icons';
import client from '@/api/client';
import { useTraceStore } from '@/stores/useTraceStore';
import { TracePanel as BusinessTraceLog } from '@/components/TracePanel';
import {
  AI_TRACE_CLOSE,
  ASSISTANT_STEP_DONE,
  ASSISTANT_STEP_FAILED,
  ASSISTANT_STEP_RUNNING,
  LEDGER_DETAIL_BACK,
  LEDGER_DETAIL_ENTRY,
  LEDGER_DETAIL_HINT,
  LEDGER_EMPTY,
  LEDGER_FIELD_ELAPSED,
  LEDGER_FIELD_FAILED,
  LEDGER_FIELD_INPUT,
  LEDGER_FIELD_MODEL,
  LEDGER_FIELD_OUTPUT,
  LEDGER_FIELD_THINKING,
  LEDGER_FIELD_TOOLS,
  LEDGER_NO_INPUT,
  LEDGER_NO_MODEL,
  LEDGER_NO_OUTPUT,
  LEDGER_NO_THINKING,
  LEDGER_NO_TOOLS,
  LEDGER_RUNNING,
  LEDGER_SUBTITLE,
  LEDGER_TITLE,
  LEDGER_TOOL_ARGS,
  LEDGER_TOOL_RESULT,
  LEDGER_UNKNOWN_ELAPSED,
  assistantTurnElapsed,
  ledgerToolCalls,
  ledgerTurnTitle,
} from '@/design-system/copy/plainCopy';
import { buildSessionLedger, ledgerSeconds, type LedgerToolCall, type SessionLedgerTurn } from './sessionLedger';

export interface SessionLedgerViewProps {
  /** 切回对话视图 */
  onClose?: () => void;
  /** 当前选的模型（真实值；面板给不出来就不显示模型那行） */
  model?: string;
  /** 这个会话里用户说过的话，按先后（第 N 轮取第 N 条） */
  prompts?: string[];
  /**
   * P1-8：会话账本归属键（全局/创作=会话 id，孵化=项目级稳定键）。
   * 传了才显示「内核原样账」入口 —— 它读后端 session_ledger（DSH 内核 NDJSON 的
   * 原样投影），是「与 DSH session log 对得上」的判据所在；给不出会话键就不显示，
   * 不显示一个查不到数据的空壳。
   */
  chatSessionId?: string;
}

// ---- P1-8：内核原样账（本地文案；账本域的词不进公共 plainCopy，避免跨域串用） ----
const KERNEL_LEDGER_TITLE = '内核原样账';
const KERNEL_LEDGER_HINT = 'DSH 内核 NDJSON 的原样投影，与 session log 逐条对应';
const KERNEL_LEDGER_BACK = '返回账本';
const KERNEL_LEDGER_EMPTY = '这个会话还没有内核账目（发起一轮对话后可查看）。';
const KERNEL_LEDGER_FAILED = '账本读取失败，请稍后再试。';
const KERNEL_LEDGER_EXPORT = '导出 JSON';
const KERNEL_LEDGER_THINKING = '思考';
const KERNEL_LEDGER_ASSISTANT = '输出';

interface KernelSegment {
  kind?: string;
  event_type?: string;
  text?: string;
  chars?: number;
  event?: unknown;
  truncated?: boolean;
  seq?: number;
  created_at?: string;
}

/** 内核原样账：读后端聚合视图（delta 已聚成段），并提供原样 JSON 导出。 */
const KernelLedgerPane: React.FC<{ chatSessionId: string }> = ({ chatSessionId }) => {
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [segments, setSegments] = useState<KernelSegment[]>([]);
  const [count, setCount] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setFailed(false);
    client
      .get(`/agent/ledger/${encodeURIComponent(chatSessionId)}`)
      .then(({ data }) => {
        if (!alive) return;
        setSegments(Array.isArray(data?.segments) ? data.segments : []);
        setCount(Number(data?.count) || 0);
      })
      .catch(() => {
        if (alive) setFailed(true);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [chatSessionId]);

  if (loading) {
    return (
      <div data-testid="assistant-kernel-ledger" style={{ padding: 12, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
        正在读取内核账目…
      </div>
    );
  }
  if (failed) {
    return (
      <div data-testid="assistant-kernel-ledger" style={{ padding: 12, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
        {KERNEL_LEDGER_FAILED}
      </div>
    );
  }
  return (
    <div
      data-testid="assistant-kernel-ledger"
      style={{ flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8, padding: 12 }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
        <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
          共 {count} 条原始事件
        </span>
        <a
          data-testid="assistant-kernel-ledger-export"
          href={`/api/agent/ledger/${encodeURIComponent(chatSessionId)}/export`}
          download
          style={{
            marginLeft: 'auto',
            fontSize: 11,
            padding: '2px 8px',
            borderRadius: 'var(--ds-radius-pill)',
            border: '1px solid var(--ds-border-default)',
            color: 'var(--ds-text-secondary)',
            textDecoration: 'none',
          }}
        >
          {KERNEL_LEDGER_EXPORT}
        </a>
      </div>
      {segments.length === 0 ? (
        <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>{KERNEL_LEDGER_EMPTY}</span>
      ) : (
        segments.map((seg, i) => {
          if (seg.event_type === 'thinking') {
            return (
              <div
                key={`t${i}`}
                style={{
                  fontSize: 12,
                  lineHeight: 1.6,
                  color: 'var(--ds-text-secondary)',
                  whiteSpace: 'pre-wrap',
                  borderLeft: '2px solid var(--ds-border-subtle)',
                  paddingLeft: 8,
                }}
              >
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 2 }}>
                  {KERNEL_LEDGER_THINKING} · {seg.chars ?? 0} 字
                </div>
                {seg.text}
              </div>
            );
          }
          if (seg.event_type === 'assistant_text') {
            return (
              <div
                key={`a${i}`}
                style={{
                  fontSize: 12,
                  lineHeight: 1.6,
                  color: 'var(--ds-text-primary)',
                  whiteSpace: 'pre-wrap',
                }}
              >
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 2 }}>
                  {KERNEL_LEDGER_ASSISTANT} · {seg.chars ?? 0} 字
                </div>
                {seg.text}
              </div>
            );
          }
          return (
            <div
              key={`r${i}`}
              style={{
                fontSize: 11,
                color: 'var(--ds-text-tertiary)',
                fontFamily: 'var(--ds-font-mono, monospace)',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-all',
              }}
            >
              [{seg.kind}/{seg.event_type}]
              {seg.truncated ? '（超长已截断）' : ''}
              {' '}
              {typeof seg.event === 'string' ? seg.event : JSON.stringify(seg.event)}
            </div>
          );
        })
      )}
    </div>
  );
};

const LABEL_STYLE: React.CSSProperties = {
  fontSize: 11,
  color: 'var(--ds-text-tertiary)',
  flexShrink: 0,
  minWidth: 44,
};

const BODY_STYLE: React.CSSProperties = {
  fontSize: 12,
  color: 'var(--ds-text-secondary)',
  whiteSpace: 'pre-wrap',
  wordBreak: 'break-word',
  maxHeight: 120,
  overflowY: 'auto',
  margin: 0,
  fontFamily: 'inherit',
  lineHeight: 1.6,
};

function toolStatusLabel(tool: LedgerToolCall): string {
  if (tool.status === 'failed') return ASSISTANT_STEP_FAILED;
  if (tool.status === 'running') return ASSISTANT_STEP_RUNNING;
  return ASSISTANT_STEP_DONE;
}

const LedgerToolRow: React.FC<{ tool: LedgerToolCall }> = ({ tool }) => {
  const [open, setOpen] = useState(false);
  const hasDetail = tool.argumentsText.length > 0 || tool.resultText.length > 0;
  return (
    <div data-testid="assistant-ledger-tool" data-tool-status={tool.status} style={{ minWidth: 0 }}>
      <div
        role={hasDetail ? 'button' : undefined}
        aria-expanded={hasDetail ? open : undefined}
        onClick={hasDetail ? () => setOpen((v) => !v) : undefined}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          minHeight: 20,
          cursor: hasDetail ? 'pointer' : 'default',
          userSelect: 'none',
          minWidth: 0,
        }}
      >
        <span
          data-testid="assistant-ledger-tool-name"
          style={{ fontSize: 12, color: 'var(--ds-text-secondary)', flexShrink: 0 }}
        >
          {tool.name}
        </span>
        <span
          data-testid="assistant-ledger-tool-status"
          style={{
            fontSize: 11,
            color: tool.status === 'failed' ? 'var(--ds-status-error-fg)' : 'var(--ds-text-tertiary)',
            flexShrink: 0,
          }}
        >
          {toolStatusLabel(tool)}
        </span>
        <span
          style={{
            fontSize: 11,
            color: 'var(--ds-text-tertiary)',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            minWidth: 0,
          }}
        >
          {tool.summary}
        </span>
        {hasDetail && (
          <Icon
            name={open ? 'chevron-up' : 'chevron-down'}
            size={11}
            style={{ marginLeft: 'auto', flexShrink: 0, opacity: 0.7 }}
          />
        )}
      </div>
      {open && hasDetail && (
        <div
          data-testid="assistant-ledger-tool-detail"
          style={{
            margin: '2px 0 4px 10px',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            fontSize: 11,
            color: 'var(--ds-text-secondary)',
          }}
        >
          {tool.argumentsText.length > 0 && (
            <pre style={BODY_STYLE}>
              {LEDGER_TOOL_ARGS}：{tool.argumentsText}
            </pre>
          )}
          {tool.resultText.length > 0 && (
            <pre style={BODY_STYLE}>
              {LEDGER_TOOL_RESULT}：{tool.resultText}
            </pre>
          )}
          {/* 耗时从工具行搬到了账本里（T-442 ⑤）：对话里那一行不再显示它，排障仍然查得到 */}
          {tool.durationMs !== null && (
            <span data-testid="assistant-ledger-tool-duration" style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
              {LEDGER_FIELD_ELAPSED}：{assistantTurnElapsed(tool.durationMs / 1000)}
            </span>
          )}
        </div>
      )}
    </div>
  );
};

const LedgerRow: React.FC<{ label: string; testId: string; children: React.ReactNode }> = ({
  label,
  testId,
  children,
}) => (
  <div style={{ display: 'flex', gap: 8, minWidth: 0, alignItems: 'flex-start' }}>
    <span style={LABEL_STYLE}>{label}</span>
    <div data-testid={testId} style={{ minWidth: 0, flex: 1 }}>
      {children}
    </div>
  </div>
);

const LedgerTurnCard: React.FC<{ turn: SessionLedgerTurn }> = ({ turn }) => {
  const seconds = ledgerSeconds(turn);
  return (
    <div
      data-testid="assistant-ledger-turn"
      data-turn={turn.turn}
      data-running={turn.running ? '1' : '0'}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 4,
        minWidth: 0,
        padding: 'var(--ds-space-2)',
        borderRadius: 'var(--ds-radius-control)',
        background: 'var(--ds-bg-surface)',
        border: '1px solid var(--ds-border-default)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
        <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
          {ledgerTurnTitle(turn.turn)}
        </span>
        {turn.running && (
          <span data-testid="assistant-ledger-running" style={{ fontSize: 11, color: 'var(--ds-accent)' }}>
            {LEDGER_RUNNING}
          </span>
        )}
        <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: 4 }}>
          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{LEDGER_FIELD_ELAPSED}</span>
          <span
            data-testid="assistant-ledger-elapsed"
            style={{ fontSize: 11, color: 'var(--ds-text-secondary)', fontVariantNumeric: 'tabular-nums' }}
          >
            {seconds === null ? LEDGER_UNKNOWN_ELAPSED : assistantTurnElapsed(seconds)}
          </span>
        </span>
      </div>

      <LedgerRow label={LEDGER_FIELD_INPUT} testId="assistant-ledger-input">
        <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
          {turn.input ? turn.input : LEDGER_NO_INPUT}
        </span>
      </LedgerRow>

      <LedgerRow label={LEDGER_FIELD_OUTPUT} testId="assistant-ledger-output">
        {turn.output ? <pre style={BODY_STYLE}>{turn.output}</pre> : (
          <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>{LEDGER_NO_OUTPUT}</span>
        )}
      </LedgerRow>

      <LedgerRow label={LEDGER_FIELD_THINKING} testId="assistant-ledger-thinking">
        {turn.thinking.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            {turn.thinking.map((text, idx) => (
              <pre key={'think-' + idx} style={BODY_STYLE}>{text}</pre>
            ))}
          </div>
        ) : (
          <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>{LEDGER_NO_THINKING}</span>
        )}
      </LedgerRow>

      {/* T-451：这一轮为什么没出字 —— 账本里必须查得到，不能只有界面上闪一下 */}
      {turn.error && (
        <LedgerRow label={LEDGER_FIELD_FAILED} testId="assistant-ledger-failed">
          <span
            data-testid="assistant-ledger-failed-text"
            style={{ fontSize: 12, color: 'var(--ds-status-error-fg)', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}
          >
            {turn.error}
          </span>
        </LedgerRow>
      )}

      <LedgerRow label={LEDGER_FIELD_MODEL} testId="assistant-ledger-model">
        <span style={{ fontSize: 12, color: turn.model ? 'var(--ds-text-secondary)' : 'var(--ds-text-tertiary)' }}>
          {turn.model ? turn.model : LEDGER_NO_MODEL}
        </span>
      </LedgerRow>

      <LedgerRow label={LEDGER_FIELD_TOOLS} testId="assistant-ledger-tools">
        {turn.tools.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{ledgerToolCalls(turn.tools.length)}</span>
            {turn.tools.map((tool, idx) => (
              <LedgerToolRow key={tool.name + '-' + idx} tool={tool} />
            ))}
          </div>
        ) : (
          <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>{LEDGER_NO_TOOLS}</span>
        )}
      </LedgerRow>
    </div>
  );
};

export const SessionLedgerView: React.FC<SessionLedgerViewProps> = ({ onClose, model, prompts, chatSessionId }) => {
  const events = useTraceStore((s) => s.activeTrace?.events ?? null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [kernelOpen, setKernelOpen] = useState(false);
  const turns = useMemo(() => buildSessionLedger(events, { model, prompts }), [events, model, prompts]);

  return (
    <div
      data-testid="assistant-ledger-view"
      data-ai-capability="trace"
      style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          padding: '8px 12px',
          borderBottom: '1px solid var(--ds-border-subtle)',
          flexShrink: 0,
          minWidth: 0,
        }}
      >
        <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', flexShrink: 0 }}>
          {LEDGER_TITLE}
        </span>
        <span
          style={{
            fontSize: 11,
            color: 'var(--ds-text-tertiary)',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            minWidth: 0,
          }}
        >
          {LEDGER_SUBTITLE}
        </span>
        {/* P1-8：内核原样账 —— 与 DSH session log 逐条对应的那份（有会话键才显示） */}
        {chatSessionId && (
          <button
            type="button"
            data-testid="assistant-ledger-kernel-toggle"
            aria-pressed={kernelOpen}
            title={KERNEL_LEDGER_HINT}
            onClick={() => setKernelOpen((v) => !v)}
            style={{
              marginLeft: 'auto',
              flexShrink: 0,
              fontSize: 11,
              padding: '2px 8px',
              borderRadius: 'var(--ds-radius-pill)',
              border: '1px solid var(--ds-border-default)',
              background: kernelOpen ? 'var(--ds-bg-surface-selected)' : 'transparent',
              color: 'var(--ds-text-secondary)',
              cursor: 'pointer',
            }}
          >
            {kernelOpen ? KERNEL_LEDGER_BACK : KERNEL_LEDGER_TITLE}
          </button>
        )}
        {/* 二级入口：业务审计台账（排障用）就藏在页头这一颗按钮后面，不新开一级导航 */}
        <button
          type="button"
          data-testid="assistant-ledger-detail-toggle"
          aria-pressed={detailOpen}
          title={LEDGER_DETAIL_HINT}
          onClick={() => setDetailOpen((v) => !v)}
          style={{
            marginLeft: chatSessionId ? 0 : 'auto',
            flexShrink: 0,
            fontSize: 11,
            padding: '2px 8px',
            borderRadius: 'var(--ds-radius-pill)',
            border: '1px solid var(--ds-border-default)',
            background: detailOpen ? 'var(--ds-bg-surface-selected)' : 'transparent',
            color: 'var(--ds-text-secondary)',
            cursor: 'pointer',
          }}
        >
          {detailOpen ? LEDGER_DETAIL_BACK : LEDGER_DETAIL_ENTRY}
        </button>
        {onClose && !detailOpen && !kernelOpen && (
          <button
            type="button"
            data-testid="assistant-ledger-close"
            onClick={onClose}
            style={{
              flexShrink: 0,
              fontSize: 11,
              padding: '2px 8px',
              borderRadius: 'var(--ds-radius-pill)',
              border: '1px solid var(--ds-border-default)',
              background: 'transparent',
              color: 'var(--ds-text-tertiary)',
              cursor: 'pointer',
            }}
          >
            {AI_TRACE_CLOSE}
          </button>
        )}
      </div>

      {detailOpen ? (
        <div
          data-testid="assistant-ledger-detail-pane"
          style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}
        >
          <BusinessTraceLog onClose={() => setDetailOpen(false)} />
        </div>
      ) : kernelOpen && chatSessionId ? (
        <KernelLedgerPane chatSessionId={chatSessionId} />
      ) : (
        <div
          data-testid="assistant-ledger"
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            padding: 12,
          }}
        >
          {turns.length === 0 ? (
            <span data-testid="assistant-ledger-empty" style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
              {LEDGER_EMPTY}
            </span>
          ) : (
            turns.map((turn) => <LedgerTurnCard key={turn.turn} turn={turn} />)
          )}
        </div>
      )}
    </div>
  );
};

export default SessionLedgerView;
