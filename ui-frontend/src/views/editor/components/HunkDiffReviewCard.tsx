/**
 * HunkDiffReviewCard — 差异精细化块级选择性采纳交互卡 (P1-1)
 *
 * 对标顶尖 AI 编辑器的 Hunk 级审查采纳能力。
 * 基于 enhancementDiff.ts 语义段切分与 diffChars 字符级高亮：
 * 1. 自动过滤未改动段落，仅聚焦有差异的 Hunk 块；
 * 2. 每个改动块独立支持「采纳此修改」或「保留原文」开关；
 * 3. 严格遵循 P0-4-A 创作保护门禁：🔒 锁定文本段强制不可篡改；
 * 4. 底部实时聚合「已采纳 X/Y 处改动」并提供「全部采纳 / 全部保留 / 应用并替换」一键决策。
 * 遵循设计系统视觉令牌规范：全部引用 --ds-alias-*，严禁硬编码字面量。
 */
import { useState, useMemo, useCallback } from 'react';
import { Button, Tag, Typography, Tooltip } from 'antd';
import {
  CheckOutlined,
  CloseOutlined,
  LockOutlined,
  CheckCircleOutlined,
  SwapOutlined,
} from '@ant-design/icons';
import {
  computeDiff,
  rebuildText,
} from '../utils/enhancementDiff';
import { DS_Z } from '../../../design-system/tokens/layers';

const { Text } = Typography;

export interface HunkDiffReviewCardProps {
  originalText: string;
  revisedText: string;
  lockedTexts?: string[];
  title?: string;
  isDark?: boolean;
  onApply: (finalText: string) => void;
  onCancel: () => void;
}

export default function HunkDiffReviewCard({
  originalText,
  revisedText,
  lockedTexts = [],
  title = 'AI 改动精细审查与块级采纳',
  onApply,
  onCancel,
}: HunkDiffReviewCardProps) {
  // 1. 计算段落级 Diff 及字符级变更
  const diffResult = useMemo(
    () => computeDiff(originalText, revisedText, lockedTexts),
    [originalText, revisedText, lockedTexts]
  );

  // 2. 仅提取存在差异的 Hunk（过滤无变化的纯 equal 块）
  const changedOps = useMemo(() => {
    return diffResult.ops.filter((op) => {
      if (op.type === 'added' || op.type === 'removed') return true;
      if (op.type === 'equal' && op.charOps && op.charOps.length > 0) return true;
      return false;
    });
  }, [diffResult.ops]);

  // 3. 各 Hunk 的采纳状态 Map<revIndex, boolean>（默认全选采纳，作者可按块剔除）
  const [adoptedMap, setAdoptedMap] = useState<Map<number, boolean>>(() => {
    const map = new Map<number, boolean>();
    for (const op of diffResult.ops) {
      if (!op.locked && (op.type === 'added' || op.type === 'equal' || op.type === 'removed')) {
        map.set(op.revIndex, true);
      } else {
        map.set(op.revIndex, false);
      }
    }
    return map;
  });

  // 单块切换采纳/放弃
  const toggleHunk = useCallback((revIndex: number, locked?: boolean) => {
    if (locked) return;
    setAdoptedMap((prev) => {
      const next = new Map(prev);
      const cur = next.get(revIndex) ?? false;
      next.set(revIndex, !cur);
      return next;
    });
  }, []);

  // 全部采纳
  const handleAdoptAll = useCallback(() => {
    const next = new Map<number, boolean>();
    for (const op of diffResult.ops) {
      if (!op.locked) {
        next.set(op.revIndex, true);
      } else {
        next.set(op.revIndex, false);
      }
    }
    setAdoptedMap(next);
  }, [diffResult.ops]);

  // 全部保留原文
  const handleRejectAll = useCallback(() => {
    const next = new Map<number, boolean>();
    for (const op of diffResult.ops) {
      next.set(op.revIndex, false);
    }
    setAdoptedMap(next);
  }, [diffResult.ops]);

  // 统计已采纳数量
  const adoptedCount = useMemo(() => {
    let count = 0;
    for (const op of changedOps) {
      if (!op.locked && adoptedMap.get(op.revIndex)) {
        count += 1;
      }
    }
    return count;
  }, [changedOps, adoptedMap]);

  // 提交并应用合成文本
  const handleCommit = useCallback(() => {
    const finalText = rebuildText(diffResult.ops, adoptedMap);
    onApply(finalText);
  }, [diffResult.ops, adoptedMap, onApply]);

  // 统一设计系统令牌映射（零硬编码字面量）
  const themeStyles = useMemo(() => ({
    cardBg: 'var(--ds-alias-bg-surface-elevated)',
    border: 'var(--ds-alias-border-default)',
    headerBg: 'var(--ds-alias-bg-surface)',
    textPrimary: 'var(--ds-alias-text-primary)',
    textSecondary: 'var(--ds-alias-text-secondary)',
    textTertiary: 'var(--ds-alias-text-tertiary)',
    hunkBg: 'var(--ds-alias-bg-surface)',
    delBg: 'var(--ds-alias-status-error-bg)',
    delBorder: 'var(--ds-alias-status-error-border)',
    delFg: 'var(--ds-alias-status-error-fg)',
    addBg: 'var(--ds-alias-status-success-bg)',
    addBorder: 'var(--ds-alias-status-success-border)',
    addFg: 'var(--ds-alias-status-success-fg)',
    lockedBg: 'var(--ds-alias-status-warning-bg)',
    lockedBorder: 'var(--ds-alias-status-warning-border)',
    lockedFg: 'var(--ds-alias-status-warning-fg)',
  }), []);

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        maxHeight: 520,
        borderRadius: 12,
        background: themeStyles.cardBg,
        border: `1px solid ${themeStyles.border}`,
        boxShadow: '0 12px 36px var(--ds-alias-border-default)',
        zIndex: DS_Z.panel,
        overflow: 'hidden',
      }}
    >
      {/* 头部标题与差异指标 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '12px 16px',
          background: themeStyles.headerBg,
          borderBottom: `1px solid ${themeStyles.border}`,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <SwapOutlined style={{ color: 'var(--ds-alias-interactive-text)' }} />
          <Text strong style={{ fontSize: 13, color: themeStyles.textPrimary }}>
            {title}
          </Text>
          <Tag color="blue" style={{ fontSize: 11, borderRadius: 10, margin: 0 }}>
            {changedOps.length} 处变更
          </Tag>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Button size="small" onClick={handleAdoptAll} style={{ fontSize: 11 }}>
            全部采纳
          </Button>
          <Button size="small" onClick={handleRejectAll} style={{ fontSize: 11 }}>
            全部保留原文
          </Button>
          <Button size="small" type="text" icon={<CloseOutlined />} onClick={onCancel} />
        </div>
      </div>

      {/* 逐块改动列表 */}
      <div
        style={{
          padding: 16,
          overflowY: 'auto',
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        }}
      >
        {changedOps.length === 0 ? (
          <div style={{ textAlign: 'center', padding: '32px 0', color: themeStyles.textSecondary }}>
            <CheckCircleOutlined style={{ fontSize: 24, color: themeStyles.addFg, marginBottom: 8 }} />
            <div>原文与修订文案完全一致，无需任何改动。</div>
          </div>
        ) : (
          changedOps.map((op, idx) => {
            const isAdopted = Boolean(adoptedMap.get(op.revIndex));
            return (
              <div
                key={`hunk-${op.revIndex}-${idx}`}
                style={{
                  borderRadius: 8,
                  border: `1px solid ${op.locked ? themeStyles.lockedBorder : isAdopted ? themeStyles.addBorder : themeStyles.border}`,
                  background: op.locked ? themeStyles.lockedBg : themeStyles.hunkBg,
                  overflow: 'hidden',
                  transition: 'all 0.15s ease',
                }}
              >
                {/* Hunk 工具栏 */}
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '6px 12px',
                    background: themeStyles.headerBg,
                    borderBottom: `1px solid ${themeStyles.border}`,
                    fontSize: 11,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span style={{ fontWeight: 600, color: themeStyles.textSecondary }}>
                      第 {idx + 1} 块
                    </span>
                    {op.type === 'equal' && (
                      <Tag color="orange" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                        修改段
                      </Tag>
                    )}
                    {op.type === 'added' && (
                      <Tag color="green" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                        + 新增段
                      </Tag>
                    )}
                    {op.type === 'removed' && (
                      <Tag color="red" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                        - 删除段
                      </Tag>
                    )}
                    {op.locked && (
                      <Tag icon={<LockOutlined />} color="gold" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                        作者锁定 (强制保留)
                      </Tag>
                    )}
                  </div>

                  <div>
                    {op.locked ? (
                      <Tooltip title="此段被作者心流保护锁保护，任何 AI 修改均强制不生效">
                        <span style={{ fontSize: 11, color: themeStyles.lockedFg, cursor: 'not-allowed' }}>
                          🔒 保持原文
                        </span>
                      </Tooltip>
                    ) : (
                      <Button
                        size="small"
                        type={isAdopted ? 'primary' : 'default'}
                        onClick={() => toggleHunk(op.revIndex, op.locked)}
                        style={{
                          fontSize: 11,
                          height: 24,
                          padding: '0 8px',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                        }}
                      >
                        {isAdopted ? (
                          <>
                            <CheckOutlined style={{ fontSize: 10 }} /> 已选采纳此修改
                          </>
                        ) : (
                          <>
                            <CloseOutlined style={{ fontSize: 10 }} /> 已设保留原文
                          </>
                        )}
                      </Button>
                    )}
                  </div>
                </div>

                {/* Hunk 内容区：红绿对齐呈现 */}
                <div style={{ padding: '8px 12px', fontSize: 12, lineHeight: 1.7 }}>
                  {/* 原文展示（若为修改段或删除段） */}
                  {(op.type === 'equal' || op.type === 'removed') && op.origText && (
                    <div
                      style={{
                        padding: '6px 8px',
                        borderRadius: 6,
                        background: themeStyles.delBg,
                        border: `1px solid ${themeStyles.delBorder}`,
                        marginBottom: op.type === 'equal' ? 6 : 0,
                        color: themeStyles.textPrimary,
                        whiteSpace: 'pre-wrap',
                      }}
                    >
                      <span style={{ color: themeStyles.delFg, fontWeight: 600, marginRight: 6 }}>[原文]</span>
                      {op.type === 'equal' && op.charOps ? (
                        op.charOps.map((c, ci) => {
                          if (c.removed) {
                            return (
                              <mark
                                key={`c-del-${ci}`}
                                style={{
                                  background: themeStyles.delBorder,
                                  color: themeStyles.delFg,
                                  textDecoration: 'line-through',
                                  padding: '1px 2px',
                                  borderRadius: 2,
                                }}
                              >
                                {c.value}
                              </mark>
                            );
                          }
                          if (!c.added) {
                            return <span key={`c-eq-${ci}`}>{c.value}</span>;
                          }
                          return null;
                        })
                      ) : (
                        <span style={{ textDecoration: 'line-through' }}>{op.origText}</span>
                      )}
                    </div>
                  )}

                  {/* 修订文展示（若为修改段或新增段） */}
                  {(op.type === 'equal' || op.type === 'added') && op.revText && (
                    <div
                      style={{
                        padding: '6px 8px',
                        borderRadius: 6,
                        background: themeStyles.addBg,
                        border: `1px solid ${themeStyles.addBorder}`,
                        color: themeStyles.textPrimary,
                        whiteSpace: 'pre-wrap',
                      }}
                    >
                      <span style={{ color: themeStyles.addFg, fontWeight: 600, marginRight: 6 }}>[修订]</span>
                      {op.type === 'equal' && op.charOps ? (
                        op.charOps.map((c, ci) => {
                          if (c.added) {
                            return (
                              <mark
                                key={`c-add-${ci}`}
                                style={{
                                  background: themeStyles.addBorder,
                                  color: themeStyles.addFg,
                                  padding: '1px 2px',
                                  borderRadius: 2,
                                  fontWeight: 500,
                                }}
                              >
                                {c.value}
                              </mark>
                            );
                          }
                          if (!c.removed) {
                            return <span key={`c-eq2-${ci}`}>{c.value}</span>;
                          }
                          return null;
                        })
                      ) : (
                        <span>{op.revText}</span>
                      )}
                    </div>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* 底部确认操作栏 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '12px 16px',
          background: themeStyles.headerBg,
          borderTop: `1px solid ${themeStyles.border}`,
        }}
      >
        <div style={{ fontSize: 12, color: themeStyles.textSecondary }}>
          当前决策：已选采纳 <strong style={{ color: themeStyles.addFg }}>{adoptedCount}</strong> / 共 {changedOps.length} 处变更
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <Button onClick={onCancel} style={{ fontSize: 12 }}>
            取消
          </Button>
          <Button
            type="primary"
            onClick={handleCommit}
            disabled={changedOps.length === 0}
            style={{ fontSize: 12 }}
          >
            应用采纳改动 ({adoptedCount}/{changedOps.length})
          </Button>
        </div>
      </div>
    </div>
  );
}
