/**
 * 一轮失败后的提示卡。
 *
 * 设计约束（来自用户实测）：
 *  1. 已经生成的正文不能被这块提示覆盖 —— 正文由消息时间线/Markdown 正常渲染；
 *  2. 不能只有“服务不可用，请稍后再试” —— 必须说清具体原因、下一步；
 *  3. 原始英文错误/候选模型记录默认折叠，需要排查时可展开、可复制；
 *  4. 密钥等敏感信息在进入组件前已脱敏，这里不再做任何拼接请求。
 */
import React, { useMemo, useState } from 'react';
import { Icon } from '@/design-system/icons';
import {
  buildFailureInfo,
  type FailureAttemptLike,
} from './failureCopy';

export interface AssistantFailureNoticeProps {
  /** 后端给的中性原因，或本地归因短句 */
  reason: string;
  /** 后端 reason_kind / 本地 errorKind */
  kind?: string;
  suggestion?: string;
  detail?: string;
  raw?: string;
  attempts?: FailureAttemptLike[];
  /** 保留入口：颜色全部走 CSS 变量，深浅主题由外层令牌切换 */
  isDark?: boolean;
  onCopyDiagnostics?: (text: string) => void;
}

const boxStyle: React.CSSProperties = {
  marginTop: 8,
  padding: '9px 11px',
  borderRadius: 8,
  border: '1px solid var(--ds-border)',
  background: 'var(--ds-surface-hover)',
  color: 'var(--ds-text-primary)',
  fontSize: 13,
  lineHeight: 1.65,
  minWidth: 0,
  maxWidth: '100%',
};

export const AssistantFailureNotice: React.FC<AssistantFailureNoticeProps> = ({
  reason,
  kind,
  suggestion,
  detail,
  raw,
  attempts,
  onCopyDiagnostics,
}) => {
  const [showRaw, setShowRaw] = useState(false);
  const info = useMemo(
    () => buildFailureInfo(reason, kind, { suggestion, rawReason: raw, attempts }),
    [reason, kind, suggestion, raw, attempts],
  );
  const extraDetail = detail || info.detail;
  // 始终使用 buildFailureInfo 脱敏后的版本，避免旧会话里存过未脱敏原文。
  const rawText = info.raw || '';
  const attemptLines = useMemo(() => {
    const list = Array.isArray(info.attempts) ? info.attempts : [];
    return list.slice(0, 8).map((a, i) => {
      const name = String(a.model_id || a.model || a.provider || `候选 ${i + 1}`);
      const why = String(a.kind || a.status || 'failed');
      const reasonText = String(a.reason || '').replace(/\s+/g, ' ').slice(0, 240);
      return `${i + 1}. ${name} — ${why}${reasonText ? `：${reasonText}` : ''}`;
    });
  }, [attempts]);

  const diagnostics = [
    `原因：${info.reason}`,
    `下一步：${info.nextStep}`,
    info.reasonKind ? `分类：${info.reasonKind}` : '',
    extraDetail || '',
    rawText ? `原始错误：${rawText}` : '',
    attemptLines.length ? `候选尝试：\n${attemptLines.join('\n')}` : '',
  ].filter(Boolean).join('\n\n');

  return (
    <div
      role="alert"
      data-testid="assistant-failure-notice"
      data-reason-kind={kind || info.reasonKind || ''}
      style={boxStyle}
    >
      <div style={{ display: 'flex', gap: 7, alignItems: 'flex-start' }}>
        <Icon
          name="x-circle"
          size={14}
          style={{ flexShrink: 0, marginTop: 3, color: 'var(--ds-status-error-fg, var(--ds-error))' }}
        />
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ fontWeight: 600, color: 'var(--ds-status-error-fg, var(--ds-error))' }}>
            这一轮没有完成
          </div>
          <div style={{ marginTop: 2, wordBreak: 'break-word' }}>
            原因：{info.reason}
          </div>
          <div style={{ color: 'var(--ds-text-secondary)', wordBreak: 'break-word' }}>
            下一步：{info.nextStep}
          </div>
          {extraDetail && (
            <div
              data-testid="assistant-failure-detail"
              style={{
                marginTop: 6,
                paddingTop: 6,
                borderTop: '1px dashed var(--ds-border)',
                color: 'var(--ds-text-secondary)',
                fontSize: 12.5,
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
              }}
            >
              {extraDetail}
            </div>
          )}

          {(rawText || attemptLines.length > 0) && (
            <div style={{ marginTop: 6 }}>
              <button
                type="button"
                data-testid="assistant-failure-raw-toggle"
                aria-expanded={showRaw}
                onClick={() => setShowRaw((v) => !v)}
                style={{
                  border: 0,
                  background: 'transparent',
                  color: 'var(--ds-text-tertiary)',
                  cursor: 'pointer',
                  padding: 0,
                  fontSize: 12,
                }}
              >
                {showRaw ? '收起详细错误' : '查看详细错误'}
              </button>
              {showRaw && (
                <div
                  data-testid="assistant-failure-raw"
                  style={{
                    marginTop: 6,
                    padding: '7px 8px',
                    borderRadius: 6,
                    background: 'var(--ds-surface)',
                    color: 'var(--ds-text-tertiary)',
                    fontFamily: 'var(--ds-font-mono, Consolas, monospace)',
                    fontSize: 11.5,
                    lineHeight: 1.55,
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-all',
                    maxHeight: 180,
                    overflowY: 'auto',
                  }}
                >
                  {attemptLines.length > 0 && (
                    <div style={{ marginBottom: rawText ? 6 : 0 }}>
                      {attemptLines.join('\n')}
                    </div>
                  )}
                  {rawText && <div>{rawText}</div>}
                </div>
              )}
            </div>
          )}
        </div>
        {onCopyDiagnostics && (
          <button
            type="button"
            title="复制诊断信息（已脱敏）"
            aria-label="复制诊断信息"
            onClick={() => onCopyDiagnostics(diagnostics)}
            style={{
              flexShrink: 0,
              border: 0,
              background: 'transparent',
              color: 'var(--ds-text-tertiary)',
              cursor: 'pointer',
              padding: 2,
            }}
          >
            <Icon name="copy" size={13} />
          </button>
        )}
      </div>
    </div>
  );
};

export default AssistantFailureNotice;
