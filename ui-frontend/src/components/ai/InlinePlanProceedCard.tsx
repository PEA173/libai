import React, { useEffect, useState } from 'react';
import { CheckOutlined, FileTextOutlined } from '@ant-design/icons';

export interface PlanCardMeta {
  title: string;
  summary: string;
  proceedPrompt: string;
}

const PLAN_HEADING_RE =
  /(?:方案|计划|大纲|细纲|阶段|规划|清单|改造|升级|设计|蓝图|路线图|策略|Phase|Plan)/i;

const CONFIRM_CUE_RE =
  /(?:确认|继续|开工|下一步|是否同意|是否开始|批准|执行|Proceed|按此推进)/i;

/**
 * 从 AI 回复正文中识别结构化方案 / 大纲 / 执行计划元数据。
 * 普通闲聊或短回复返回 null，不误弹方案卡。
 */
export function extractPlanCardMeta(rawContent: string): PlanCardMeta | null {
  const content = String(rawContent || '').trim();
  if (content.length < 50) return null;

  const lines = content.split(/\r?\n/).map((l) => l.trim());
  const headings = lines.filter((l) => /^#{1,4}\s+\S/.test(l));
  const numberedSteps = lines.filter((l) => /^(?:\d+[.、)]|[-*]\s+\*\*Phase|\*\*阶段)/i.test(l));

  const hasPlanHeading = headings.some((h) => PLAN_HEADING_RE.test(h));
  const hasStructuredSteps =
    (headings.length >= 1 && numberedSteps.length >= 2) || numberedSteps.length >= 3;
  const hasConfirmCue = CONFIRM_CUE_RE.test(content);

  if (!hasPlanHeading && !(hasStructuredSteps && hasConfirmCue)) {
    return null;
  }

  // 提取标题：优先第一个命中方案关键词的标题，否则取首个标题
  const pickedHeading =
    headings.find((h) => PLAN_HEADING_RE.test(h)) || headings[0] || '';
  const cleanedTitle = pickedHeading
    .replace(/^#{1,4}\s+/, '')
    .replace(/\*\*/g, '')
    .replace(/[`~]/g, '')
    .trim();
  const title =
    cleanedTitle.length > 0
      ? cleanedTitle.length > 42
        ? `${cleanedTitle.slice(0, 42)}…`
        : cleanedTitle
      : '执行方案';

  // 提取摘要：跳过标题、引用分隔线与表格分隔行，拼接前 2–3 条有信息量的正文
  const summaryParts: string[] = [];
  for (const line of lines) {
    if (!line) continue;
    if (/^#{1,4}\s+/.test(line)) continue;
    if (/^[-*_]{3,}$/.test(line)) continue;
    if (/^\|[\s:-]+\|$/.test(line)) continue;
    if (/^```/.test(line)) continue;
    const cleaned = line
      .replace(/^>\s*/, '')
      .replace(/^[-*]\s+/, '')
      .replace(/\|/g, ' · ')
      .replace(/\*\*/g, '')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/\s+/g, ' ')
      .trim();
    if (cleaned.length < 8) continue;
    summaryParts.push(cleaned);
    if (summaryParts.join(' ').length >= 115) break;
  }

  const joined = summaryParts.join(' ').trim();
  const summary =
    joined.length > 125
      ? `${joined.slice(0, 125)}…`
      : joined || '点击卡片查看完整方案详情，或直接点击下方按钮继续执行。';

  return {
    title,
    summary,
    proceedPrompt: `同意「${title}」，请继续执行下一步。`,
  };
}

export interface InlinePlanProceedCardProps {
  meta: PlanCardMeta;
  /** 仅最新一条未执行的 AI 回复绑定 Ctrl+Enter 快捷键 */
  isActive: boolean;
  /** 流式生成中禁用按钮 */
  disabled?: boolean;
  /** 点击卡片主体打开右侧画布查看全文 */
  onOpenCanvas?: () => void;
  /** 点击「继续执行」或按 Ctrl+Enter 时触发 */
  onProceed: (prompt: string) => void;
}

export const InlinePlanProceedCard: React.FC<InlinePlanProceedCardProps> = ({
  meta,
  isActive,
  disabled = false,
  onOpenCanvas,
  onProceed,
}) => {
  const [proceeded, setProceeded] = useState(false);

  const canTrigger = !proceeded && !disabled;

  const handleProceed = (e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    if (!canTrigger) return;
    setProceeded(true);
    onProceed(meta.proceedPrompt);
  };

  useEffect(() => {
    if (!isActive || !canTrigger) return;
    const onKeyDown = (ev: KeyboardEvent) => {
      if (!(ev.ctrlKey || ev.metaKey) || ev.key !== 'Enter') return;
      const target = ev.target as HTMLElement | null;
      // 若用户正在输入框里打字且已有内容，不抢占快捷键
      if (
        target &&
        (target.tagName === 'TEXTAREA' || target.tagName === 'INPUT') &&
        ((target as HTMLTextAreaElement).value || '').trim().length > 0
      ) {
        return;
      }
      ev.preventDefault();
      setProceeded(true);
      onProceed(meta.proceedPrompt);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isActive, canTrigger, meta.proceedPrompt, onProceed]);

  return (
    <div
      data-testid="inline-plan-proceed-card"
      data-proceeded={proceeded ? 'true' : 'false'}
      onClick={onOpenCanvas}
      role={onOpenCanvas ? 'button' : undefined}
      tabIndex={onOpenCanvas ? 0 : undefined}
      onKeyDown={(e) => {
        if (onOpenCanvas && (e.key === 'Enter' || e.key === ' ')) {
          e.preventDefault();
          onOpenCanvas();
        }
      }}
      style={{
        marginTop: 10,
        padding: '12px 14px',
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        cursor: onOpenCanvas ? 'pointer' : 'default',
        transition: 'border-color 0.15s ease',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 7,
          marginBottom: 6,
          color: 'var(--ds-text-primary)',
          fontWeight: 600,
          fontSize: 13.5,
          lineHeight: 1.35,
        }}
      >
        <FileTextOutlined style={{ fontSize: 14, color: 'var(--ds-text-secondary)' }} />
        <span>{meta.title}</span>
      </div>

      <div
        style={{
          fontSize: 12.5,
          lineHeight: 1.55,
          color: 'var(--ds-text-secondary)',
          marginBottom: 12,
          display: '-webkit-box',
          WebkitLineClamp: 3,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
        }}
      >
        {meta.summary}
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <button
          type="button"
          data-testid="inline-plan-proceed-btn"
          disabled={!canTrigger}
          onClick={handleProceed}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            padding: '5px 14px',
            borderRadius: 999,
            border: 'none',
            fontSize: 12.5,
            fontWeight: 600,
            cursor: canTrigger ? 'pointer' : 'default',
            background: proceeded
              ? 'var(--ds-surface-hover)'
              : 'var(--ds-accent)',
            color: proceeded
              ? 'var(--ds-text-secondary)'
              : 'var(--ds-text-inverse)',
            opacity: disabled && !proceeded ? 0.6 : 1,
            transition: 'opacity 0.15s ease',
          }}
        >
          {proceeded ? (
            <>
              <CheckOutlined style={{ fontSize: 11 }} />
              <span>已继续执行</span>
            </>
          ) : (
            <>
              <span>继续执行</span>
              {isActive && (
                <span style={{ fontSize: 11, opacity: 0.85, fontWeight: 500 }}>
                  Ctrl+↵
                </span>
              )}
            </>
          )}
        </button>

        {onOpenCanvas && (
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
            点击卡片查看全文
          </span>
        )}
      </div>
    </div>
  );
};

export default InlinePlanProceedCard;
