/**
 * P0-4 AI 增强策略系统：结果面板。
 *
 * 展示：程序化「为什么这样改」（plan）→ 流式正文预览 → Validator 报告 →
 * 段落级 Segment Diff（🔒 锁定段强制不采纳）→ 局部采纳 / 全部采纳 / 重新生成。
 *
 * P0-4-A：本面板只负责展示与用户决策；写正文的唯一入口是 useEnhancement 的
 * acceptAll / acceptParagraphs（用户点击采纳按钮后触发）。
 */
import { useEffect, useMemo, useState } from 'react';
import { Alert, Button, Checkbox, Divider, Empty, Space, Spin, Tag, Typography } from 'antd';
import {
  CheckOutlined,
  LockOutlined,
  RedoOutlined,
  StopOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import type { ThemeColors } from './editorTypes';
import type { DiffResult, EnhancementIssue, ValidatorReport } from './enhancementTypes';

const { Text } = Typography;

interface EnhancementResultPanelProps {
  theme: ThemeColors;
  status: 'idle' | 'running' | 'done' | 'error';
  issues: EnhancementIssue[];
  resolvedNotes: string[];
  effectiveIntensity: string;
  content: string;
  diff: DiffResult | null;
  report: ValidatorReport | null;
  error: string | null;
  reviseMsg: string | null;
  isStreaming: boolean;
  onReset: () => void;
  onRegenerate: () => void;
  onAcceptAll: () => void;
  onAcceptSelected: (adopted: Map<number, boolean>) => void;
}

const VERDICT_META: Record<string, { color: string; label: string }> = {
  pass: { color: 'green', label: '校验通过' },
  warn: { color: 'orange', label: '有提示' },
  fail: { color: 'red', label: '未通过' },
};

export default function EnhancementResultPanel({
  theme,
  status,
  issues,
  resolvedNotes,
  effectiveIntensity,
  content,
  diff,
  report,
  error,
  reviseMsg,
  isStreaming,
  onReset,
  onRegenerate,
  onAcceptAll,
  onAcceptSelected,
}: EnhancementResultPanelProps) {
  // 局部采纳决策：revIndex → adopted（默认全部不采纳：原文保护优先）
  const [adopted, setAdopted] = useState<Map<number, boolean>>(new Map());

  const ops = diff?.ops ?? [];
  const hasDiff = ops.length > 0;

  // 新结果（重新生成/新任务）到来时清空上一轮的勾选决策，回到「全部不采纳」原文保护默认
  useEffect(() => {
    setAdopted(new Map());
  }, [diff]);

  const toggleAdopt = (revIndex: number, locked: boolean | undefined) => {
    if (locked) return; // 🔒 锁定段不可采纳
    setAdopted((prev) => {
      const next = new Map(prev);
      next.set(revIndex, !(next.get(revIndex) ?? false));
      return next;
    });
  };

  const adoptedCount = useMemo(
    () => [...adopted.values()].filter(Boolean).length,
    [adopted],
  );

  if (status === 'idle') return null;

  return (
    <div style={{ marginTop: 12 }}>
      <Divider style={{ borderColor: theme.border, margin: '12px 0' }} />

      {/* ===== 计划帧：为什么这样改 ===== */}
      {(issues.length > 0 || resolvedNotes.length > 0) && (
        <div
          style={{
            padding: 10,
            borderRadius: 8,
            background: `${theme.accent}10`,
            border: `1px solid ${theme.accent}30`,
            marginBottom: 10,
          }}
        >
          <Space align="center" style={{ marginBottom: 6 }}>
            <ThunderboltOutlined style={{ color: theme.accent }} />
            <Text style={{ color: theme.textPrimary, fontWeight: 500, fontSize: 12 }}>
              为什么这样改（检测到 {issues.length} 个可优化点）
            </Text>
            <Tag color="blue" style={{ fontSize: 11, margin: 0 }}>
              强度定档：{effectiveIntensity || 'standard'}
            </Tag>
          </Space>
          {resolvedNotes.map((n, i) => (
            <div key={i} style={{ color: theme.textSecondary, fontSize: 11 }}>
              · {n}
            </div>
          ))}
          {issues.map((issue, i) => (
            <div key={i} style={{ marginTop: 4 }}>
              <Text style={{ color: theme.textPrimary, fontSize: 12 }}>
                [{issue.severity}] {issue.message}
              </Text>
              <Text style={{ color: theme.textTertiary, fontSize: 11, display: 'block' }}>
                → {issue.fix_hint}
              </Text>
            </div>
          ))}
        </div>
      )}

      {/* 无理由数据时明示，不编造「为什么这样改」 */}
      {issues.length === 0 && resolvedNotes.length === 0 && !error && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 10 }}
          message="本次没有检测到可优化点"
          description="程序化诊断没有给出改动理由；如仍生成改写，请逐段对照下方差异再决定是否采纳。"
        />
      )}

      {/* ===== 流式正文预览（只读，永不写回编辑器） ===== */}
      {content && (
        <div
          style={{
            padding: 10,
            borderRadius: 8,
            background: theme.cardBg,
            border: `1px solid ${theme.border}`,
            maxHeight: 200,
            overflowY: 'auto',
            marginBottom: 10,
            whiteSpace: 'pre-wrap',
            fontFamily: 'inherit',
            fontSize: 13,
            lineHeight: 1.7,
            color: theme.textSecondary,
          }}
        >
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              marginBottom: 6,
            }}
          >
            <Text style={{ color: theme.textTertiary, fontSize: 11 }}>AI 输出预览（未写入正文）</Text>
            {isStreaming && <Spin size="small" />}
          </div>
          {content}
        </div>
      )}

      {/* ===== 段落定向修正（监控器说明） ===== */}
      {reviseMsg && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 10 }}
          message="段落结构修正"
          description={reviseMsg}
        />
      )}

      {/* ===== Validator 报告 ===== */}
      {report && (
        <div style={{ marginBottom: 10 }}>
          <Space align="center" style={{ marginBottom: 4 }}>
            <Text style={{ color: theme.textPrimary, fontSize: 12, fontWeight: 500 }}>校验报告</Text>
            <Tag color={VERDICT_META[report.verdict]?.color ?? 'default'} style={{ fontSize: 11, margin: 0 }}>
              {VERDICT_META[report.verdict]?.label ?? report.verdict}
            </Tag>
          </Space>
          {report.issues.map((msg, i) => (
            <div key={i} style={{ color: theme.textSecondary, fontSize: 11, marginTop: 2 }}>
              · {msg}
            </div>
          ))}
        </div>
      )}

      {/* ===== 错误（P0-4-A：任何失败路径正文保持原文） ===== */}
      {error && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 10 }}
          message="增强未完成"
          description={error}
        />
      )}

      {/* ===== Segment Diff（采纳单位 = 语义段） ===== */}
      {status === 'done' && hasDiff && !error && (
        <div>
          <Divider style={{ borderColor: theme.border, margin: '12px 0' }} />
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              marginBottom: 8,
            }}
          >
            <Text style={{ color: theme.textPrimary, fontSize: 12, fontWeight: 500 }}>
              差异采纳（已选 {adoptedCount} 段；未勾选保持原文）
            </Text>
            <Space size={4}>
              <Button
                size="small"
                icon={<StopOutlined />}
                onClick={onReset}
                style={{ fontSize: 11 }}
              >
                撤销
              </Button>
              <Button
                size="small"
                icon={<RedoOutlined />}
                onClick={onRegenerate}
                style={{ fontSize: 11 }}
              >
                重新生成
              </Button>
              <Button
                size="small"
                type="primary"
                icon={<CheckOutlined />}
                disabled={status !== 'done'}
                onClick={() => onAcceptSelected(adopted)}
                style={{ background: theme.accent, borderColor: theme.accent, fontSize: 11 }}
              >
                采纳所选
              </Button>
              <Button
                size="small"
                type="primary"
                ghost
                onClick={onAcceptAll}
                style={{ fontSize: 11 }}
              >
                全部采纳
              </Button>
            </Space>
          </div>

          {ops.map((op) => {
            const isNew = op.type === 'added';
            const isDel = op.type === 'removed';
            const checked = !op.locked && (adopted.get(op.revIndex) ?? false);
            return (
              <div
                key={op.revIndex}
                style={{
                  display: 'flex',
                  gap: 8,
                  padding: '8px 10px',
                  marginBottom: 6,
                  borderRadius: 6,
                  background: op.locked ? `${theme.accent}12` : theme.cardBg,
                  border: `1px solid ${op.locked ? `${theme.accent}40` : theme.border}`,
                }}
              >
                <Checkbox
                  checked={checked}
                  disabled={!!op.locked}
                  onChange={() => toggleAdopt(op.revIndex, op.locked)}
                  style={{ marginTop: 2 }}
                />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginBottom: 4 }}>
                    {op.locked && (
                      <Tag icon={<LockOutlined />} color="gold" style={{ fontSize: 10, margin: 0 }}>
                        作者锁定
                      </Tag>
                    )}
                    {isNew && <Tag color="green" style={{ fontSize: 10, margin: 0 }}>AI 新增</Tag>}
                    {isDel && <Tag color="red" style={{ fontSize: 10, margin: 0 }}>AI 删除</Tag>}
                    {!isNew && !isDel && op.charOps && (
                      <Tag color="blue" style={{ fontSize: 10, margin: 0 }}>有修改</Tag>
                    )}
                    <Text style={{ color: theme.textTertiary, fontSize: 10 }}>
                      {op.locked ? '锁定内容必须逐字保留' : checked ? '采纳此段' : '保持原文'}
                    </Text>
                  </div>
                  {op.origText && (
                    <div style={{ fontSize: 13, lineHeight: 1.6, color: theme.textSecondary }}>
                      <Text style={{ color: theme.textTertiary, fontSize: 10, display: 'block' }}>
                        原文
                      </Text>
                      {op.origText}
                    </div>
                  )}
                  {op.revText && op.revText !== op.origText && (
                    <div
                      style={{
                        fontSize: 13,
                        lineHeight: 1.6,
                        color: theme.textPrimary,
                        marginTop: 4,
                      }}
                    >
                      <Text style={{ color: isNew ? 'green' : theme.textTertiary, fontSize: 10, display: 'block' }}>
                        {isNew ? '新增' : '修订'}
                      </Text>
                      {renderSegment(op, theme)}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {status === 'done' && !hasDiff && !error && (
        <Empty description="未检测到差异（输出与原文相同）" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      )}
    </div>
  );
}

/** 段内字符级 Diff 渲染（词粒度展示；采纳单位始终是整段） */
function renderSegment(
  op: { charOps?: Array<{ added?: boolean; removed?: boolean; value: string }>; revText?: string },
  theme: ThemeColors,
) {
  if (!op.charOps || op.charOps.length === 0) {
    return <span>{op.revText}</span>;
  }
  return (
    <span>
      {op.charOps.map((c, i) =>
        c.added ? (
          <mark key={i} style={{ background: 'var(--ds-success-bg, var(--ds-surface-secondary))', padding: '0 1px', borderRadius: 2 }}>
            {c.value}
          </mark>
        ) : c.removed ? (
          <span key={i} style={{ textDecoration: 'line-through', color: theme.textTertiary }}>
            {c.value}
          </span>
        ) : (
          <span key={i}>{c.value}</span>
        ),
      )}
    </span>
  );
}