import React, { useCallback, useId, useMemo, useRef, useState } from 'react';
// P1-9：Enter/Esc 迁入快捷键注册表（approval.allow / approval.deny）
import { useRegisterShortcutHandler } from '../../hooks/useKeyboardShortcuts';
import {
  AI_WRITE_CARD_AFTER,
  AI_WRITE_CARD_ALLOW,
  AI_WRITE_CARD_ALLOW_TOOL,
  AI_WRITE_CARD_ALLOW_TOOL_CANCEL,
  AI_WRITE_CARD_ALLOW_TOOL_CONFIRM,
  AI_WRITE_CARD_ARGS,
  AI_WRITE_CARD_BEFORE,
  AI_WRITE_CARD_CHANGE_CREATE,
  AI_WRITE_CARD_CHANGE_DELETE,
  AI_WRITE_CARD_CHANGE_UPDATE,
  AI_WRITE_CARD_CHANGE_WRITE,
  AI_WRITE_CARD_COLLAPSE,
  AI_WRITE_CARD_COMMAND,
  AI_WRITE_CARD_COPIED,
  AI_WRITE_CARD_COPY,
  AI_WRITE_CARD_CWD,
  AI_WRITE_CARD_CWD_MISSING,
  AI_WRITE_CARD_DENY,
  AI_WRITE_CARD_DENY_REASON,
  AI_WRITE_CARD_EXPAND,
  AI_WRITE_CARD_KEY_HINT,
  AI_WRITE_CARD_PREVIEW,
  AI_WRITE_CARD_RAW_HIDE,
  AI_WRITE_CARD_RAW_SHOW,
  AI_WRITE_CARD_RISK,
  AI_WRITE_CARD_SCOPE_ONCE,
  AI_WRITE_CARD_SCOPE_TOOL,
  AI_WRITE_CARD_TARGET,
  AI_WRITE_CARD_TITLE_COMMAND,
  AI_WRITE_CARD_TITLE_DELETE,
  AI_WRITE_CARD_TITLE_OTHER,
  AI_WRITE_CARD_TITLE_WRITE,
  AI_WRITE_CARD_TRUNCATED,
  AI_WRITE_RISK_COMMAND,
  AI_WRITE_RISK_DELETE,
  AI_WRITE_RISK_OTHER,
  AI_WRITE_RISK_OUTSIDE,
  AI_WRITE_RISK_WRITE,
  aiWriteAllowToolQuestion,
} from '../../design-system/copy/plainCopy';
import { DS_Z } from '../../design-system/tokens/layers';

/** 动作类型：卡片标题与风险话术都按它分叉（command / write / edit / delete / other）。 */
export type AIWriteActionKind = 'command' | 'write' | 'edit' | 'delete' | 'other';

const ACTION_KINDS: AIWriteActionKind[] = ['command', 'write', 'edit', 'delete', 'other'];

/**
 * 一张「AI 想改东西」的待确认工单。
 *
 * T-347 之前的字段（tool_label / summary / target_path …）一个都不删：老后端照旧能用。
 * 打 `?` 的是 T-347 后端新加的加法字段 —— 缺了就退化显示（不编内容）。
 */
export interface AIWriteTicket {
  ticket_id: string;
  tool: string;
  tool_label: string;
  summary: string[];
  target_path: string;
  status: string;
  status_text: string;
  created_at: number;
  expires_at: number;
  /** 服务端判定的动作类型 */
  action_kind?: AIWriteActionKind;
  /** 完整命令原文（命令类工具才有） */
  command?: string;
  /** 工作目录（服务端取不到就是 null） */
  cwd?: string | null;
  /** 目标已存在？null/undefined = 判不出来 */
  target_exists?: boolean | null;
  /** 会不会碰到工作区之外的路径 */
  touches_outside_workspace?: boolean;
  /** 完整参数副本（单字段 16K 上限） */
  arguments?: Record<string, unknown>;
  arguments_truncated?: boolean;
  arguments_original_length?: number;
  /** 剩余秒数（服务端时钟算的；前端只展示，不自己判过期） */
  expires_in_s?: number;
  /** 外部操控能力确认：非空 = 问「临时允许 / 总是允许 / 拒绝」该项能力 */
  capability?: string;
}

export const CAPABILITY_LABELS: Record<string, string> = {
  computer_use: '调用电脑软件',
  browser_control: '控制浏览器',
  app_launch: '启动第三方软件',
};

interface AIWriteApprovalCardProps {
  ticket: AIWriteTicket;
  busy?: boolean;
  /** 是否接管键盘（一屏多张时只有最上面那张接管） */
  active?: boolean;
  onAllow: (ticketId: string) => void;
  onDeny: (ticketId: string, reason?: string) => void;
  onAllowTool: (ticketId: string, tool: string) => void;
}

/** 工具名 → 动作类型（后端没给 action_kind 时前端自己认；认不出来落 other）。 */
const FALLBACK_ACTIONS: Record<string, AIWriteActionKind> = {
  bash: 'command',
  pwsh: 'command',
  shell: 'command',
  terminal: 'command',
  terminal_send: 'command',
  write: 'write',
  write_file: 'write',
  notebook_edit: 'write',
  edit: 'edit',
  replace_in_file: 'edit',
  str_replace_editor: 'edit',
  delete: 'delete',
  delete_file: 'delete',
  remove_file: 'delete',
  unlink: 'delete',
  delete_novel: 'delete',
  delete_chapter: 'delete',
  cleanup_test_novels: 'delete',
  'character.delete': 'delete',
  'world_rule.delete': 'delete',
  save_chapter_content: 'write',
  'character.create': 'write',
  'world_rule.create': 'write',
  'chapter.update': 'edit',
  'character.update': 'edit',
  'outline.rollback': 'edit',
  'outline.switch': 'edit',
};

export function resolveActionKind(ticket: AIWriteTicket): AIWriteActionKind {
  const declared = ticket.action_kind;
  if (declared && ACTION_KINDS.indexOf(declared) >= 0) return declared;
  const key = String(ticket.tool || '').trim().toLowerCase();
  return FALLBACK_ACTIONS[key] || 'other';
}

export function actionTitle(kind: AIWriteActionKind): string {
  if (kind === 'command') return AI_WRITE_CARD_TITLE_COMMAND;
  if (kind === 'delete') return AI_WRITE_CARD_TITLE_DELETE;
  if (kind === 'write' || kind === 'edit') return AI_WRITE_CARD_TITLE_WRITE;
  return AI_WRITE_CARD_TITLE_OTHER;
}

/** 风险一行：说清后果，不夸张也不美化。越界优先（那是最需要看见的一条）。 */
export function riskLine(kind: AIWriteActionKind, outside: boolean): { text: string; danger: boolean } {
  if (outside) return { text: AI_WRITE_RISK_OUTSIDE, danger: true };
  if (kind === 'delete') return { text: AI_WRITE_RISK_DELETE, danger: true };
  if (kind === 'command') return { text: AI_WRITE_RISK_COMMAND, danger: false };
  if (kind === 'write' || kind === 'edit') return { text: AI_WRITE_RISK_WRITE, danger: false };
  return { text: AI_WRITE_RISK_OTHER, danger: false };
}

/** 变更规模：新增 / 修改 / 删除 / 写入（判不出来就说"写入"，不猜）。 */
export function changeSizeText(kind: AIWriteActionKind, targetExists?: boolean | null): string {
  if (kind === 'delete') return AI_WRITE_CARD_CHANGE_DELETE;
  if (targetExists === true) return AI_WRITE_CARD_CHANGE_UPDATE;
  if (targetExists === false) return AI_WRITE_CARD_CHANGE_CREATE;
  return AI_WRITE_CARD_CHANGE_WRITE;
}

/** 取前 n 行（内容预览用；空内容返回空串）。 */
export function previewLines(text: string | undefined, count: number = 3): string {
  const raw = String(text || '').replace(/\r\n/g, '\n');
  if (!raw.trim()) return '';
  return raw.split('\n').slice(0, Math.max(1, count)).join('\n');
}

/** 展开原始参数的 JSON（不带参数就退回摘要，保证永远有东西看）。 */
export function ticketRawJson(ticket: AIWriteTicket): string {
  const payload = ticket.arguments && typeof ticket.arguments === 'object'
    ? ticket.arguments
    : { tool: ticket.tool, summary: ticket.summary };
  try {
    return JSON.stringify(payload, null, 2);
  } catch (err) {
    console.warn('[AIWriteApprovalCard] 原始参数序列化失败:', err);
    return ticket.summary.join('\n');
  }
}

/** 焦点在可编辑元素里？——键盘接管要让位（照抄本体 ApprovalPanel.tsx:52 的 closest 判据） */
export function isEditable(el: HTMLElement | null): boolean {
  if (!el || typeof el.closest !== 'function') return false;
  return el.closest('input, textarea, select, [contenteditable="true"], [contenteditable=""]') !== null;
}

const MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
/** 折叠状态下命令最多显示多少字符（超过就给"展开全部"，复制永远复制全文） */
export const COMMAND_FOLD_CHARS = 400;

async function copyToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (err) {
      console.warn('[AIWriteApprovalCard] 剪贴板不可用，改用回退方案:', err);
    }
  }
  try {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    const ok = typeof document.execCommand === 'function' ? document.execCommand('copy') : false;
    document.body.removeChild(area);
    return ok;
  } catch (err) {
    console.warn('[AIWriteApprovalCard] 复制失败:', err);
    return false;
  }
}

const labelStyle: React.CSSProperties = {
  fontSize: 11,
  fontWeight: 600,
  color: 'var(--ds-text-secondary)',
  letterSpacing: 0.2,
};

const boxStyle: React.CSSProperties = {
  marginTop: 4,
  padding: '7px 9px',
  borderRadius: 8,
  border: '1px solid var(--ds-border-default)',
  background: 'var(--ds-bg-surface-hover)',
  fontFamily: MONO,
  fontSize: 12,
  lineHeight: 1.65,
  color: 'var(--ds-text-primary)',
  whiteSpace: 'pre-wrap',
  wordBreak: 'break-word',
  overflowWrap: 'anywhere',
};

/**
 * 确认卡片（T-347）。判据只有一条：**用户能不能据此判断"要不要点允许"**。
 *
 * ① 标题按动作类型分（运行命令 / 修改文件 / 删除文件 / 其它改动）；
 * ② 正文给出：命令原文（等宽、可换行、可复制、超长可展开）、工作目录、目标路径 + 变更规模、
 *    内容前 3 行（有前后文本就显示前后对比）、一行中性风险；
 * ③ 生效范围两种后果各一行，都在按钮上方；过期时间说人话；
 * ④ 主按钮「允许这一次」/次按钮「拒绝」/危险项「以后都允许这个工具」（要二次确认）；
 * ⑤ 原始参数默认收起（普通用户别被 JSON 劝退，想深究的人点开就有）；
 * ⑥ 键盘（T-393 按本体改）：Enter = 允许这一次、Esc = 拒绝；**安全缓冲**是「焦点得先在卡上」——
 *    卡片出现时**不抢焦点**，因此刚冒出来时误按 Enter 什么也不会发生（本体 ApprovalPanel.tsx:51-58
 *    用的是同一条判据：currentTarget.contains(document.activeElement)）。
 */
export const AIWriteApprovalCard: React.FC<AIWriteApprovalCardProps> = ({
  ticket,
  busy = false,
  active = true,
  onAllow,
  onDeny,
  onAllowTool,
}) => {
  const kind = resolveActionKind(ticket);
  const capability = String(ticket.capability || '');
  const capabilityLabel = CAPABILITY_LABELS[capability] || capability;
  const titleId = useId();
  const descId = useId();
  const allowRef = useRef<HTMLButtonElement | null>(null);
  /** 卡片根：键盘判据「焦点在不在卡上」全部问它 */
  const cardRef = useRef<HTMLDivElement | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [rawOpen, setRawOpen] = useState(false);
  const [copiedTarget, setCopiedTarget] = useState<'command' | 'raw' | ''>('');
  const [confirmTool, setConfirmTool] = useState(false);
  const [reason, setReason] = useState('');

  const command = String(ticket.command || '');
  const commandFolded = command.length > COMMAND_FOLD_CHARS && !expanded;
  const commandShown = commandFolded ? command.slice(0, COMMAND_FOLD_CHARS) + '…' : command;
  const cwd = String(ticket.cwd || '');
  const risk = riskLine(kind, ticket.touches_outside_workspace === true);
  const changeText = changeSizeText(kind, ticket.target_exists);
  const args = (ticket.arguments || {}) as Record<string, unknown>;
  const afterText = typeof args.new_string === 'string'
    ? args.new_string
    : (typeof args.content === 'string' ? args.content : '');
  const beforeText = typeof args.old_string === 'string' ? args.old_string : '';
  const preview = useMemo(() => previewLines(afterText, 3), [afterText]);
  const beforePreview = useMemo(() => previewLines(beforeText, 3), [beforeText]);
  const rawJson = useMemo(() => ticketRawJson(ticket), [ticket]);

  const handleAllow = useCallback(() => {
    if (busy) return;
    onAllow(ticket.ticket_id);
  }, [busy, onAllow, ticket.ticket_id]);

  const handleDeny = useCallback(() => {
    if (busy) return;
    onDeny(ticket.ticket_id, reason.trim() || undefined);
  }, [busy, onDeny, reason, ticket.ticket_id]);

  /* 键盘接管（T-393，判据照抄本体 ApprovalPanel.tsx:51-58）：
       · Enter = 允许这一次 —— **只认**「焦点在卡上」这一种局面（安全缓冲：卡片出现时不抢焦点，
         所以刚冒出来时按 Enter 不会放行；要先用 Tab 过来、点一下卡，或在输入区按一次 Enter
         （那一下只把焦点交给卡片，见 AIWriteApprovalHost 的 composer 拦截））；
       · Esc = 拒绝 —— 不要求焦点在卡上（拒绝是安全方向，越早给出口越好）；只有当焦点落在
         **卡自己的**输入框（拒绝原因）里才让位，因为那里 Esc 属于输入法/编辑；
       · 焦点在卡内的按钮上按 Enter 不抢（原生 click 会处理它，别把「以后都允许」按成「允许」）；
       · 带修饰键（Ctrl/Cmd/Alt/Shift）一律让位；合成态（IME）/重复键不响应。
     P1-9：监听从组件自带 document keydown 迁入快捷键注册表（approval.allow / approval.deny，
     approval scope）——审批在注册表里排最前（模态优先），激活时先消费 Esc，不再漏给
     全局助手的 Esc（修掉「拒绝的同时把抽屉关掉」的双触发）；无待批工单（active=false）
     时动作注销，Escape 落回注册表后面的条目。按钮让位 = handler 返回 false（不消费、
     不 preventDefault，原生 click 保得住）。 */
  useRegisterShortcutHandler('approval.deny', !active ? null : (event) => {
    if (event.repeat || event.isComposing || event.keyCode === 229) return false;
    const target = event.target as HTMLElement | null;
    const root = cardRef.current;
    const inCard = !!(target && root && root.contains(target));
    // 焦点在卡自己的输入框（拒绝原因）里 → Esc 属于输入法/编辑，让位
    if (inCard && isEditable(target)) return false;
    if (event.ctrlKey || event.metaKey || event.altKey) return false;
    event.stopPropagation();
    handleDeny();
    return true;
  });
  useRegisterShortcutHandler('approval.allow', !active ? null : (event) => {
    if (event.repeat || event.isComposing || event.keyCode === 229) return false;
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return false;
    const root = cardRef.current;
    // 只认「焦点在卡上」这一种局面（安全缓冲，判据见上）
    if (!root || !root.contains(document.activeElement)) return false;
    const target = event.target as HTMLElement | null;
    if (target && root.contains(target) && isEditable(target)) return false;
    // 焦点在卡内按钮上 → 让位给原生 click（返回 false ⇒ 派发器不 preventDefault）
    if (target && typeof target.closest === 'function'
      && target.closest('button, a[href], [role="button"]')) return false;
    event.stopPropagation();
    handleAllow();
    return true;
  });

  const handleCopy = useCallback(async (text: string, which: 'command' | 'raw') => {
    const ok = await copyToClipboard(text);
    if (!ok) return;
    setCopiedTarget(which);
    window.setTimeout(() => setCopiedTarget((cur) => (cur === which ? '' : cur)), 1600);
  }, []);

  const button = (
    label: string,
    onClick: () => void,
    appearance: 'primary' | 'ghost' | 'danger',
    testId: string,
    ref?: React.RefObject<HTMLButtonElement | null>,
  ) => (
    <button
      type="button"
      key={testId}
      ref={ref}
      data-testid={testId}
      disabled={busy}
      onClick={onClick}
      style={{
        height: 30,
        padding: '0 12px',
        borderRadius: 8,
        fontSize: 12.5,
        fontWeight: appearance === 'primary' ? 600 : 500,
        cursor: busy ? 'progress' : 'pointer',
        border: '1px solid ' + (appearance === 'primary' ? 'transparent' : 'var(--ds-border-default)'),
        background: appearance === 'primary'
          ? 'var(--ds-interactive-bg)'
          : appearance === 'ghost'
            ? 'var(--ds-bg-surface-hover)'
            : 'transparent',
        color: appearance === 'primary'
          ? 'var(--ds-text-on-brand)'
          : appearance === 'danger'
            ? 'var(--ds-status-error-fg)'
            : 'var(--ds-text-primary)',
      }}
    >
      {label}
    </button>
  );

  const scopeLine = (text: string, testId: string) => (
    <div
      data-testid={testId}
      style={{ display: 'flex', gap: 6, fontSize: 11.5, lineHeight: 1.6, color: 'var(--ds-text-secondary)' }}
    >
      <span aria-hidden="true">·</span>
      <span>{text}</span>
    </div>
  );

  return (
    <div
      ref={cardRef}
      role="alertdialog"
      aria-labelledby={titleId}
      aria-describedby={descId}
      data-testid="ai-write-approval-card"
      data-action={kind}
      data-keyboard="enter-allow escape-deny focus-required"
      /* 不做 aria-modal：卡片不遮正文、不陷焦点；「模态」那条断言会与下面的安全缓冲直接矛盾 */
      tabIndex={0}
      style={{
        width: '100%',
        maxWidth: '100%',
        minWidth: 0,
        boxSizing: 'border-box',
        padding: '12px 13px',
        borderRadius: 12,
        border: kind === 'delete' ? '1px solid var(--ds-status-error-fg)' : '1px solid var(--ds-border-default)',
        borderLeft: kind === 'delete' ? '4px solid var(--ds-status-error-fg)' : undefined,
        background: 'var(--ds-bg-surface)',
        color: 'var(--ds-text-primary)',
        zIndex: DS_Z.panel,
        boxShadow: 'var(--ds-shadow-floating)',
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
        <div id={titleId} data-testid="ai-write-approval-title" style={{ fontSize: 13.5, fontWeight: 600 }}>
          {capability ? `AI 想${capabilityLabel}，需要你的允许` : actionTitle(kind)}
        </div>
        <span
          data-testid="ai-write-approval-tool"
          style={{ fontFamily: MONO, fontSize: 11, color: 'var(--ds-text-secondary)' }}
        >
          {ticket.tool}
        </span>
      </div>

      <div id={descId} style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 }}>
        {kind === 'command' && (
          <div data-testid="ai-write-command-block" style={{ minWidth: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span style={labelStyle}>{AI_WRITE_CARD_COMMAND}</span>
              {command && (
                <button
                  type="button"
                  data-testid="ai-write-command-copy"
                  onClick={() => void handleCopy(command, 'command')}
                  style={{
                    border: '1px solid var(--ds-border-default)',
                    background: 'transparent',
                    color: 'var(--ds-text-secondary)',
                    borderRadius: 6,
                    fontSize: 11,
                    padding: '1px 7px',
                    cursor: 'pointer',
                  }}
                >
                  {copiedTarget === 'command' ? AI_WRITE_CARD_COPIED : AI_WRITE_CARD_COPY}
                </button>
              )}
              {command.length > COMMAND_FOLD_CHARS && (
                <button
                  type="button"
                  data-testid="ai-write-command-expand"
                  onClick={() => setExpanded((v) => !v)}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: 'var(--ds-interactive-bg)',
                    fontSize: 11,
                    padding: 0,
                    cursor: 'pointer',
                  }}
                >
                  {expanded ? AI_WRITE_CARD_COLLAPSE : AI_WRITE_CARD_EXPAND}
                </button>
              )}
            </div>
            <pre data-testid="ai-write-command-text" style={{ ...boxStyle, margin: '4px 0 0', maxHeight: 168, overflow: 'auto' }}>
              {commandShown}
            </pre>
            <div data-testid="ai-write-cwd" style={{ marginTop: 6, fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
              {AI_WRITE_CARD_CWD}：
              <span style={{ fontFamily: MONO, wordBreak: 'break-all' }}>{cwd || AI_WRITE_CARD_CWD_MISSING}</span>
            </div>
          </div>
        )}

        {ticket.target_path && kind !== 'command' && (
          <div data-testid="ai-write-target-block" style={{ minWidth: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span style={labelStyle}>{AI_WRITE_CARD_TARGET}</span>
              <span
                data-testid="ai-write-change"
                style={{
                  fontSize: 11,
                  fontWeight: 600,
                  padding: '1px 7px',
                  borderRadius: 6,
                  color: 'var(--ds-text-primary)',
                  background: 'var(--ds-bg-surface-hover)',
                  border: '1px solid var(--ds-border-default)',
                }}
              >
                {changeText}
              </span>
            </div>
            <div
              data-testid="ai-write-target"
              style={{ ...boxStyle, fontFamily: MONO, overflowWrap: 'anywhere' }}
            >
              {ticket.target_path}
            </div>
          </div>
        )}

        {(kind === 'write' || kind === 'edit') && (preview || beforePreview) && (
          <div data-testid="ai-write-content-preview" style={{ minWidth: 0 }}>
            {beforePreview ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={labelStyle}>{AI_WRITE_CARD_BEFORE}</span>
                <pre style={{ ...boxStyle, margin: 0, maxHeight: 96, overflow: 'auto' }}>{beforePreview}</pre>
                <span style={labelStyle}>{AI_WRITE_CARD_AFTER}</span>
                <pre style={{ ...boxStyle, margin: 0, maxHeight: 96, overflow: 'auto' }}>{preview}</pre>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={labelStyle}>{AI_WRITE_CARD_PREVIEW}</span>
                <pre style={{ ...boxStyle, margin: 0, maxHeight: 96, overflow: 'auto' }}>{preview}</pre>
              </div>
            )}
          </div>
        )}

        {kind === 'other' && ticket.summary.length > 0 && (
          <div data-testid="ai-write-approval-args" style={{ fontSize: 12, lineHeight: 1.7 }}>
            <span style={labelStyle}>{AI_WRITE_CARD_ARGS}</span>
            {ticket.summary.map((line, idx) => (
              <div key={idx} style={{ wordBreak: 'break-all' }}>{line}</div>
            ))}
          </div>
        )}

        <div
          data-testid="ai-write-risk"
          data-danger={risk.danger ? 'true' : 'false'}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            fontSize: 12,
            lineHeight: 1.6,
            color: risk.danger ? 'var(--ds-status-error-fg)' : 'var(--ds-status-warning-fg)',
          }}
        >
          <span style={labelStyle}>{AI_WRITE_CARD_RISK}</span>
          <span>{risk.text}</span>
        </div>

        {ticket.arguments_truncated && (
          <div data-testid="ai-write-truncated-notice" style={{ fontSize: 11.5, color: 'var(--ds-status-warning-fg)' }}>
            {AI_WRITE_CARD_TRUNCATED}
          </div>
        )}
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {capability ? (
          <>
            {scopeLine('临时允许：仅本次会话有效，不改设置开关，会话结束失效', 'ai-write-scope-temp')}
            {scopeLine('总是允许：开启设置里的对应开关，以后不再弹；关开关即撤销', 'ai-write-scope-always')}
          </>
        ) : (
          <>
            {scopeLine(AI_WRITE_CARD_SCOPE_ONCE, 'ai-write-scope-once')}
            {scopeLine(AI_WRITE_CARD_SCOPE_TOOL, 'ai-write-scope-tool')}
          </>
        )}
      </div>

      <button
        type="button"
        data-testid="ai-write-raw-toggle"
        aria-expanded={rawOpen}
        onClick={() => setRawOpen((v) => !v)}
        style={{
          alignSelf: 'flex-start',
          border: 'none',
          background: 'transparent',
          color: 'var(--ds-text-secondary)',
          fontSize: 11.5,
          padding: 0,
          cursor: 'pointer',
          textDecoration: 'underline',
        }}
      >
        {rawOpen ? AI_WRITE_CARD_RAW_HIDE : AI_WRITE_CARD_RAW_SHOW}
      </button>

      {rawOpen && (
        <div style={{ minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={labelStyle}>{AI_WRITE_CARD_ARGS}</span>
            <button
              type="button"
              data-testid="ai-write-raw-copy"
              onClick={() => void handleCopy(rawJson, 'raw')}
              style={{
                border: '1px solid var(--ds-border-default)',
                background: 'transparent',
                color: 'var(--ds-text-secondary)',
                borderRadius: 6,
                fontSize: 11,
                padding: '1px 7px',
                cursor: 'pointer',
              }}
            >
              {copiedTarget === 'raw' ? AI_WRITE_CARD_COPIED : AI_WRITE_CARD_COPY}
            </button>
          </div>
          <pre data-testid="ai-write-raw-json" style={{ ...boxStyle, maxHeight: 168, overflow: 'auto' }}>
            {rawJson}
          </pre>
        </div>
      )}

      <input
        data-testid="ai-write-deny-reason"
        value={reason}
        disabled={busy}
        onChange={(event) => setReason(event.target.value)}
        placeholder={AI_WRITE_CARD_DENY_REASON}
        style={{
          height: 26,
          padding: '0 8px',
          borderRadius: 7,
          border: '1px solid var(--ds-border-default)',
          background: 'var(--ds-bg-canvas)',
          color: 'var(--ds-text-primary)',
          fontSize: 12,
        }}
      />

      {confirmTool && (
        <div
          data-testid="ai-write-allow-tool-confirm-box"
          style={{
            padding: '8px 9px',
            borderRadius: 8,
            border: '1px solid var(--ds-status-warning-border)',
            background: 'var(--ds-status-warning-bg)',
            display: 'flex',
            flexDirection: 'column',
            gap: 6,
          }}
        >
          <div style={{ fontSize: 12, lineHeight: 1.65, color: 'var(--ds-text-primary)' }}>
            {aiWriteAllowToolQuestion(ticket.tool)}
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            {button(
              AI_WRITE_CARD_ALLOW_TOOL_CONFIRM,
              () => {
                setConfirmTool(false);
                onAllowTool(ticket.ticket_id, ticket.tool);
              },
              'danger',
              'ai-write-allow-tool-confirm',
            )}
            {button(
              AI_WRITE_CARD_ALLOW_TOOL_CANCEL,
              () => setConfirmTool(false),
              'ghost',
              'ai-write-allow-tool-cancel',
            )}
          </div>
        </div>
      )}

      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
        {button(capability ? '临时允许' : AI_WRITE_CARD_ALLOW, handleAllow, 'primary', 'ai-write-allow', allowRef)}
        {button(AI_WRITE_CARD_DENY, handleDeny, 'ghost', 'ai-write-deny')}
        {button(
          capability ? '总是允许' : AI_WRITE_CARD_ALLOW_TOOL,
          capability ? () => onAllowTool(ticket.ticket_id, ticket.tool) : () => setConfirmTool(true),
          'danger',
          'ai-write-allow-tool',
        )}
      </div>

      {/* T-461：确认单号上屏 —— 用户点「允许」之后，日志/后端里那一行能跟这张卡对上号 */}
      <div
        data-testid="ai-write-ticket-id"
        title={ticket.ticket_id}
        style={{
          fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
          fontSize: 10.5,
          color: 'var(--ds-text-tertiary)',
        }}
      >
        {'确认单 ' + ticket.ticket_id}
      </div>

      <div data-testid="ai-write-key-hint" style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>
        {AI_WRITE_CARD_KEY_HINT}
      </div>
    </div>
  );
};

export default AIWriteApprovalCard;
