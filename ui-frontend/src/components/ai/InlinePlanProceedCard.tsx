import React, { useEffect, useState } from 'react';
import { CheckOutlined, FileTextOutlined } from '@ant-design/icons';

export interface PlanCardOption {
  /** 选项主标签，如「方案A · 规则熔合型」 */
  label: string;
  /** 选项一句话说明，如对比卡里的卖点 */
  description?: string;
  /** 点击后发给助手的话 */
  prompt: string;
}

export interface PlanCardMeta {
  kind?: 'plan' | 'decision';
  title: string;
  summary: string;
  /** 仅 kind=plan 时用于「继续执行」 */
  proceedPrompt?: string;
  /** 仅 kind=decision 时用于并排拍板选项（由正文里的方案小节与对比卡生成） */
  options?: PlanCardOption[];
}

// 只有真正可执行的「方案/计划」标题才算，普通讨论/分析标题里出现「方案」字样不算
// （例：「关键分歧（决定 3-5 套方案怎么分叉）」是分析小节，不该弹出「继续执行」卡）
const PLAN_HEADING_RE =
  /(?:(?:执行|实施|行动|改造|升级|创作|写作|改稿|修订|开发|落地|细化|具体|完整|下一步|后续|推进|专项)(?:方案|计划|规划)|大纲|细纲|路线图|蓝图|步骤|Phase|Plan)/i;

const CONFIRM_CUE_RE =
  /(?:确认|继续|开工|下一步|是否同意|是否开始|批准|执行|Proceed|按此推进)/i;

const DECISION_CUE_RE =
  /(?:拍板|选定一套|选哪套|选一套|挑一套|请选择|选一个|对比卡|决策卡)/;

// 「### 方案A：规则熔合型『我能重构末世』」/「**方案一：…**」都算一套方案
const SCHEME_LINE_RE =
  /^(?:#{1,4}\s+)?(?:\*\*)?\s*(方案|方向)\s*([A-Za-z0-9一二三四五六七八九十]{1,3})\s*[：:、.．]\s*(.*?)(?:\*\*)?\s*$/;

const HEADING_LINE_RE = /^#{1,4}\s+\S/;

function cleanInlineMarkdown(text: string): string {
  return text
    .replace(/\*\*/g, '')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/`+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * 取「最终交付段」：跳过内部质检补全分隔标题与正文前的过程旁白（工具调用间的进度句），
 * 只从第一个 markdown 标题起、或在补全标题之后开始分析，避免把过程话术当成交付内容。
 */
function deliverableRegion(content: string): string {
  let region = content;
  const markerMatch = /^#{1,4}\s*阶段一质检补全\s*$/m.exec(content);
  if (markerMatch) {
    region = content.slice(markerMatch.index + markerMatch[0].length);
  }
  const firstHeading = region.search(/^#{1,4}\s+\S/m);
  if (firstHeading > 0) region = region.slice(firstHeading);
  return region.trim();
}

interface RawScheme {
  key: string;
  name: string;
  desc: string;
}

function extractSchemes(lines: string[]): RawScheme[] {
  const schemes: RawScheme[] = [];
  const seen = new Set<string>();
  for (const raw of lines) {
    const line = raw.trim();
    const m = line.match(SCHEME_LINE_RE);
    if (!m) continue;
    const key = `${m[1]}${m[2]}`;
    if (seen.has(key)) continue;
    const name = cleanInlineMarkdown(m[3] || '').slice(0, 24);
    if (!name) continue;
    seen.add(key);
    schemes.push({ key, name, desc: '' });
  }
  return schemes;
}

function extractTableRows(lines: string[]): string[][] {
  const rows: string[][] = [];
  for (const raw of lines) {
    const line = raw.trim();
    if (!line.startsWith('|') || !line.endsWith('|')) continue;
    if (/^\|[\s:\-|]+\|$/.test(line)) continue;
    const cells = line
      .slice(1, -1)
      .split('|')
      .map((c) => cleanInlineMarkdown(c));
    if (cells.length >= 2) rows.push(cells);
  }
  return rows;
}

/** 交付内容是「多套方案 + 拍板对比卡」时，生成拍板卡（标题/摘要/选项全部从正文推导） */
function extractDecisionCard(regionLines: string[], region: string): PlanCardMeta | null {
  const schemes = extractSchemes(regionLines);
  if (schemes.length < 2) return null;
  const rows = extractTableRows(regionLines);
  if (!DECISION_CUE_RE.test(region) && rows.length < 3) return null;

  const sellingRow = rows.find((r) => /卖点|一句话|概念|亮点/.test(r[0]));
  if (sellingRow) {
    schemes.forEach((s, idx) => {
      const cell = sellingRow[idx + 1] || '';
      if (cell) s.desc = cell;
    });
  }

  const decisionHeading = regionLines
    .filter((l) => HEADING_LINE_RE.test(l))
    .map((l) => cleanInlineMarkdown(l.replace(/^#{1,4}\s+/, '')))
    .find((h) => /拍板|决策|对比卡|方案对比/.test(h));
  const title =
    decisionHeading && decisionHeading.length <= 42
      ? decisionHeading
      : `${schemes.length} 套方案 · 待拍板`;

  const joined = schemes
    .map((s) => (s.desc ? `${s.key}「${s.name}」：${s.desc}` : `${s.key}「${s.name}」`))
    .join('；');
  const summary = joined.length > 125 ? `${joined.slice(0, 125)}…` : joined;

  const options: PlanCardOption[] = schemes.map((s) => ({
    label: `${s.key} · ${s.name}`.slice(0, 40),
    description: s.desc || undefined,
    prompt: `我选${s.key}（${s.name}），请按它推进。`,
  }));

  return { kind: 'decision', title, summary, options };
}

/**
 * 从 AI 回复正文中识别结构化方案 / 大纲 / 执行计划元数据。
 * 多套方案 + 拍板对比卡 → 拍板卡（选项来自正文方案）；普通计划 → 继续执行卡；短回复 → null。
 */
export function extractPlanCardMeta(rawContent: string): PlanCardMeta | null {
  const content = String(rawContent || '').trim();
  if (content.length < 50) return null;

  const region = deliverableRegion(content);
  if (!region) return null;
  const lines = region.split(/\r?\n/).map((l) => l.trim());

  const decision = extractDecisionCard(lines, region);
  if (decision) return decision;

  const headings = lines.filter((l) => HEADING_LINE_RE.test(l));
  const numberedSteps = lines.filter((l) => /^(?:\d+[.、)]|[-*]\s+\*\*Phase|\*\*阶段)/i.test(l));

  const hasPlanHeading = headings.some((h) => PLAN_HEADING_RE.test(h));
  const hasConfirmCue = CONFIRM_CUE_RE.test(region);

  // 防误报：「继续执行卡」只在正文本身是一份待批准的下一步执行计划时出现。
  // 必须有明确的确认/执行语义 + 2 条以上编号步骤 + 明确的计划/方案标题；
  // 普通讨论、分析、复盘类回复（即使文中提到「方案」「3-5 套方案」等词）不生成卡片。
  if (!hasConfirmCue || numberedSteps.length < 2) {
    return null;
  }
  if (headings.length > 0) {
    if (!hasPlanHeading) return null;
  } else if (numberedSteps.length < 3) {
    return null;
  }

  // 提取标题：优先第一个命中方案关键词的标题，否则取首个标题
  const pickedHeading =
    headings.find((h) => PLAN_HEADING_RE.test(h)) || headings[0] || '';
  const cleanedTitle = cleanInlineMarkdown(pickedHeading.replace(/^#{1,4}\s+/, ''));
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
      .replace(/`+/g, '')
      .replace(/\s+/g, ' ')
      .trim();
    if (cleaned.length < 8) continue;
    summaryParts.push(cleaned);
    if (summaryParts.join(' ').length >= 115) break;
  }

  const joinedSummary = summaryParts.join(' ').trim();
  const summary =
    joinedSummary.length > 125
      ? `${joinedSummary.slice(0, 125)}…`
      : joinedSummary || '点击卡片查看完整方案详情，或直接点击下方按钮继续执行。';

  return {
    kind: 'plan',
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
  /** 点击「继续执行」/拍板选项 / 按 Ctrl+Enter 时触发 */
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
  const [picked, setPicked] = useState<string | null>(null);

  const isDecision =
    meta.kind === 'decision' && Array.isArray(meta.options) && meta.options.length > 0;
  const canTrigger = !proceeded && !disabled;

  const handleProceed = (e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    if (!canTrigger) return;
    setProceeded(true);
    onProceed(meta.proceedPrompt || `同意「${meta.title}」，请继续执行下一步。`);
  };

  const handlePick = (e: React.MouseEvent, opt: PlanCardOption) => {
    e.stopPropagation();
    if (disabled || picked) return;
    setPicked(opt.label);
    onProceed(opt.prompt);
  };

  useEffect(() => {
    // 拍板卡有多个选项，不绑定 Ctrl+Enter，避免误触替用户做决定
    if (!isActive || !canTrigger || isDecision) return;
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
      onProceed(meta.proceedPrompt || `同意「${meta.title}」，请继续执行下一步。`);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isActive, canTrigger, isDecision, meta.proceedPrompt, meta.title, onProceed]);

  return (
    <div
      data-testid="inline-plan-proceed-card"
      data-kind={isDecision ? 'decision' : 'plan'}
      data-proceeded={proceeded || picked ? 'true' : 'false'}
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

      {isDecision ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {meta.options!.map((opt) => {
            const isPicked = picked === opt.label;
            const locked = Boolean(picked) || disabled;
            return (
              <button
                key={opt.label}
                type="button"
                data-testid="inline-plan-option-btn"
                disabled={locked}
                onClick={(e) => handlePick(e, opt)}
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'flex-start',
                  gap: 2,
                  padding: '8px 12px',
                  borderRadius: 10,
                  textAlign: 'left',
                  border: isPicked
                    ? '1px solid var(--ds-accent)'
                    : '1px solid var(--ds-border)',
                  background: isPicked
                    ? 'var(--ds-surface-selected)'
                    : 'var(--ds-surface-hover)',
                  color: 'var(--ds-text-primary)',
                  cursor: locked ? 'default' : 'pointer',
                  opacity: picked && !isPicked ? 0.55 : 1,
                  fontSize: 12.5,
                  lineHeight: 1.5,
                  transition: 'opacity 0.15s ease',
                }}
              >
                <span
                  style={{
                    fontWeight: 600,
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                  }}
                >
                  {isPicked && <CheckOutlined style={{ fontSize: 11 }} />}
                  {opt.label}
                </span>
                {opt.description && (
                  <span style={{ color: 'var(--ds-text-secondary)', fontSize: 12 }}>
                    {opt.description}
                  </span>
                )}
              </button>
            );
          })}
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
              {picked ? '已选定，正在按这套方案推进' : '选一套继续，或在下方输入你的微调意见'}
            </span>
            {onOpenCanvas && (
              <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                点击卡片查看全文
              </span>
            )}
          </div>
        </div>
      ) : (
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
              background: proceeded ? 'var(--ds-surface-hover)' : 'var(--ds-accent)',
              color: proceeded ? 'var(--ds-text-secondary)' : 'var(--ds-text-inverse)',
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
      )}
    </div>
  );
};

export default InlinePlanProceedCard;
