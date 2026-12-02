import React from 'react';
import { Icon, type IconName } from '../icons';

/* ============================================================
 * CompactNote —— 可折叠说明（全站"说明书噪音"治理）
 *
 * 背景：多个页面首屏被大段机制/规则说明占据，真正可操作的内容被推到
 * 折叠线以下，作者第一眼看到的都是"说明书"。实测孵化工作区主区可视高度
 * 415px 而内容高 1612px，其中首屏几乎全是标题 + 说明文字。
 *
 * 使用约定（防回退）：
 * - 凡属「解释这个东西怎么用 / 为什么这样设计」的辅助文案，一律走
 *   CompactNote 折叠为一行，需要时作者主动展开。
 * - 功能内容（可输入、可点击、可见结果）永远优先于说明，
 *   说明不得占据首屏主要空间。
 * - 不要把 CompactNote 用在错误/警告上，那是 Alert 的职责。
 * ============================================================ */

export interface CompactNoteProps {
  /**
   * 说明正文。可省略——只传 summaryText 时，展开区直接显示 summaryText
   * （适用于「折叠态文案已经是完整说明」的场景）。
   */
  children?: React.ReactNode;
  /** 纯文本副本，用于折叠态单行截断与 title 悬浮全文；不传则取 children 的字符串 */
  summaryText?: string;
  /** 折叠态前缀图标名 */
  icon?: IconName;
  /** 是否默认展开（默认 false = 折叠） */
  defaultOpen?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

export const CompactNote = React.memo(function CompactNote({
  children,
  summaryText,
  icon = 'info',
  defaultOpen = false,
  className,
  style,
}: CompactNoteProps) {
  const [open, setOpen] = React.useState(defaultOpen);

  const text = React.useMemo(() => {
    if (summaryText) return summaryText;
    if (typeof children === 'string') return children;
    return '';
  }, [summaryText, children]);

  const hasExtraBody = children !== undefined && children !== null && children !== false && children !== text;
  const cls = ['ds-compact-note', className].filter(Boolean).join(' ');

  if (!hasExtraBody) {
    return (
      <div className={cls} style={style} data-open="false">
        <div className="ds-compact-note-toggle" style={{ cursor: 'default' }} title={text || undefined}>
          <Icon name={icon} size={12} tone="tertiary" />
          <span className="ds-compact-note-summary">{text}</span>
        </div>
      </div>
    );
  }

  return (
    <div className={cls} style={style} data-open={open ? 'true' : 'false'}>
      <button
        type="button"
        className="ds-compact-note-toggle"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        title={text || undefined}
      >
        <Icon name={icon} size={12} tone="tertiary" />
        <span className="ds-compact-note-summary">{text}</span>
        <span className="ds-compact-note-more">{open ? '收起' : '说明'}</span>
      </button>
      {open ? <div className="ds-compact-note-body">{children}</div> : null}
    </div>
  );
});

export default CompactNote;
