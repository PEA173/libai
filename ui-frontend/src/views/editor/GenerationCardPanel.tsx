/**
 * @deprecated 死文件（2026-12-19 功能漏排查 C-04 标注）：零生产引用，
 * 仅专属测试还在 import。AI 面板已统一为 GlobalAIAssistant 一个面板
 * 按上下文切换（见 components/ai/panelCapabilities.ts），不要再往
 * 本文件接新能力。本批先标注不删：整删需连带专属测试一起处理，
 * 与并行修复批同改易冲突，留待统一死代码清理批整删。
 */
/**
 * GenerationCardPanel.tsx
 * 正文抽卡对比面板 — 创作 AI 助手核心链路 UI
 *
 * 每张卡独立展示：
 *   - 剧情方向摘要
 *   - 正文预览（前 400 字）
 *   - 连续性格守状态（PASS / WARN / FAIL）
 *   - 风险分级标签
 *   - 字数情报
 *
 * 支持操作：锁定 / 重抽单卡 / 全部重抽 / 选择 / 比较
 */
import React, { useState, useCallback, useRef } from 'react';
import { Button, Tag, Spin, Empty, Tooltip, Space, Typography, Select, message } from 'antd';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  ReloadOutlined,
  LockOutlined,
  UnlockOutlined,
  CheckOutlined,
  CloseOutlined,
  BugOutlined,
  SafetyOutlined,
  ThunderboltOutlined,
  TrophyOutlined,
} from '@ant-design/icons';
import { aiClient } from '../../api/client';
import { commitCard } from '../../api/ai';
import type { ThemeColors } from '../../views/editor/editorTypes';

const { Text, Paragraph } = Typography;

/* ========== 类型定义 ========== */

export type CardStatus = 'GENERATING' | 'READY' | 'STALE' | 'INVALID' | 'ADAPT_REQUIRED' | 'LOCKED' | 'SELECTED' | 'FAILED';

export type RiskLevel = 'LOW_RISK' | 'SEMANTIC' | 'CANON_CRITICAL' | 'WORLD_RULE_CRITICAL';

export interface CardContinuity {
  status: 'PASS' | 'WARN' | 'FAIL';
  issues: string[];
}

export interface GenerationCard {
  id: string;              // A / B / C ...
  direction: string;       // 剧情方向摘要
  preview: string;         // 正文预览（前 400 字）
  content?: string;        // 完整正文（选择后提交用）
  word_count: number;
  continuity: CardContinuity;
  risk_level: RiskLevel;
  model: string;
  temperature: number;
  status: CardStatus;
  error?: string;
}

export interface GenerationCardTask {
  task_id: string;
  cards: GenerationCard[];
  total: number;
  success: number;
  failed: number;
  model: string;
  temperature: number;
}

export interface GenerationCardPanelProps {
  theme: ThemeColors;
  isDark: boolean;
  /** 小说 ID */
  novelId: string;
  /** 章节 ID */
  chapterId: string;
  /** 章节号 */
  chapterNumber: number;
  /** 章节标题 */
  chapterTitle: string;
  /** 当前已写正文 */
  existingText: string;
  /** 目标字数 */
  targetWordCount: number;
  /** 用户指令（可为空） */
  instruction?: string;
  /** 当前模型 ID */
  selectedModel: string;
  /** 关闭面板 */
  onClose: () => void;
  /** 用户选择了某张卡后的回调（收到 commit 结果后触发） */
  onSelect: (card: GenerationCard, commitResult?: any) => void;
  /** 是否正在生成中 */
  isLoading: boolean;
  /** 设置加载状态 */
  setIsLoading: (v: boolean) => void;
  /** 当前任务 ID（用于 commit-card） */
  taskId?: string;
  /** 任务创建时回调（父组件存储 taskId） */
  onTaskCreated?: (taskId: string) => void;
}

/* ========== 工具函数 ========== */

const RISK_LABEL: Record<RiskLevel, string> = {
  LOW_RISK: '低风险',
  SEMANTIC: '语义风险',
  CANON_CRITICAL: '关键事实',
  WORLD_RULE_CRITICAL: '世界规则',
};

const RISK_COLOR: Record<RiskLevel, string> = {
  LOW_RISK: 'default',
  SEMANTIC: 'orange',
  CANON_CRITICAL: 'red',
  WORLD_RULE_CRITICAL: 'purple',
};

const CONTINUITY_COLOR: Record<string, string> = {
  PASS: 'green',
  WARN: 'orange',
  FAIL: 'red',
};

const CARD_DIRECTION_COLOR: Record<string, string> = {
  '冲突升级': 'var(--ds-red-6, var(--ds-error))',
  '人物关系': 'var(--ds-orange-6, var(--ds-warning))',
  '世界观展开': 'var(--ds-blue-6, var(--ds-primary))',
  '节奏变化': 'var(--ds-green-6, var(--ds-success))',
  '伏笔回收': 'var(--ds-purple-6, var(--ds-primary))',
  '行动推进': 'var(--ds-cyan-6, var(--ds-info))',
};

/* ========== 单张卡组件 ========== */

interface CardCellProps {
  card: GenerationCard;
  theme: ThemeColors;
  isDark: boolean;
  onReroll: (cardId: string) => void;
  onLock: (cardId: string) => void;
  onSelect: (card: GenerationCard) => void;
  isSelected: boolean;
  isLocked: boolean;
}

const CardCell: React.FC<CardCellProps> = ({
  card, theme, isDark, onReroll, onLock, onSelect, isSelected, isLocked,
}) => {
  const dirColor = CARD_DIRECTION_COLOR[card.direction.split('方向')[0].replace('【', '').replace('】', '').trim()] || 'var(--ds-text-tertiary)';

  return (
    <div
      style={{
        border: `1.5px solid ${isSelected ? theme.accent : isLocked ? 'var(--ds-warning)' : theme.border}`,
        borderRadius: 8,
        background: isDark ? 'var(--ds-surface)' : 'var(--ds-bg-container)',
        padding: 12,
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
        minHeight: 220,
        position: 'relative',
        opacity: card.status === 'GENERATING' ? 0.6 : 1,
        transition: 'all 0.2s',
      }}
    >
      {/* 顶部：ID + 风险标签 + 状态 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0 }}>
        <Tag
          style={{
            margin: 0,
            fontWeight: 700,
            fontSize: 13,
            background: isSelected ? theme.accent : isDark ? 'var(--ds-bg-elevated)' : 'var(--ds-bg-layout)',
            color: isSelected ? 'var(--ds-text-inverse)' : theme.textPrimary,
            border: 'none',
            minWidth: 24,
            textAlign: 'center',
          }}
        >
          {card.id}
        </Tag>
        <Space size={4}>
          <Tag
            color={RISK_COLOR[card.risk_level]}
            icon={card.risk_level === 'CANON_CRITICAL' || card.risk_level === 'WORLD_RULE_CRITICAL' ? <SafetyOutlined /> : undefined}
            style={{ margin: 0, fontSize: 10, padding: '0 4px' }}
          >
            {RISK_LABEL[card.risk_level]}
          </Tag>
          <Tag
            color={CONTINUITY_COLOR[card.continuity.status]}
            icon={card.continuity.status === 'PASS' ? <CheckOutlined /> : card.continuity.status === 'FAIL' ? <CloseOutlined /> : <BugOutlined />}
            style={{ margin: 0, fontSize: 10, padding: '0 4px' }}
          >
            {card.continuity.status}
          </Tag>
        </Space>
      </div>

      {/* 剧情方向 */}
      <div style={{ flexShrink: 0 }}>
        <Text
          style={{
            fontSize: 12,
            fontWeight: 600,
            color: dirColor,
            display: 'block',
            marginBottom: 2,
          }}
        >
          {card.direction}
        </Text>
      </div>

      {/* 正文预览 */}
      <div style={{ flex: 1, overflow: 'hidden' }}>
        <Paragraph
          style={{
            fontSize: 12,
            lineHeight: 1.75,
            color: theme.textSecondary,
            margin: 0,
            whiteSpace: 'pre-wrap',
            maxHeight: 160,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}
        >
          {card.status === 'GENERATING' ? (
            <span style={{ color: theme.textTertiary }}>
              <Spin size="small" style={{ marginRight: 4 }} />正在生成...
            </span>
          ) : card.content ? (
            card.content
          ) : card.preview ? (
            card.preview
          ) : (
            <span style={{ color: 'var(--ds-error)' }}>{card.error || '生成失败'}</span>
          )}
        </Paragraph>
      </div>

      {/* 底部信息行 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0, gap: 4 }}>
        <Text style={{ fontSize: 10, color: theme.textTertiary }}>
          {card.word_count} 字 · {card.model.split('/').pop() || card.model}
        </Text>
        {card.continuity.issues.length > 0 && (
          <Tooltip title={card.continuity.issues.join('\n')}>
            <Text style={{ fontSize: 10, color: 'var(--ds-error)', cursor: 'help' }}>
              {card.continuity.issues.length} 问题
            </Text>
          </Tooltip>
        )}
      </div>

      {/* 操作栏 */}
      <div style={{ display: 'flex', gap: 4, flexShrink: 0, borderTop: `1px solid ${theme.border}`, paddingTop: 6 }}>
        {card.status === 'READY' && (
          <Tooltip title={isLocked ? '解锁此卡' : '锁定此卡（选中后锁定，防止被覆盖）'}>
            <Button
              size="small"
              type="text"
              icon={isLocked ? <LockOutlined /> : <UnlockOutlined />}
              onClick={() => onLock(card.id)}
              style={{ color: isLocked ? 'var(--ds-warning)' : theme.textTertiary, padding: '0 4px' }}
            />
          </Tooltip>
        )}
        {(card.status === 'READY' || card.status === 'FAILED') && (
          <Tooltip title={card.status === 'FAILED' ? '重新生成此卡' : '重抽此卡'}>
            <Button
              size="small"
              type="text"
              icon={<ReloadOutlined />}
              onClick={() => onReroll(card.id)}
              style={{ color: theme.textTertiary, padding: '0 4px' }}
            />
          </Tooltip>
        )}
        {card.status === 'READY' && (
          <Tooltip title="选中此卡并写入编辑器">
            <Button
              size="small"
              type="text"
              icon={<TrophyOutlined />}
              onClick={() => onSelect(card)}
              style={{
                color: isSelected ? 'var(--ds-success)' : theme.textTertiary,
                padding: '0 4px',
                fontWeight: 600,
              }}
            />
          </Tooltip>
        )}
      </div>
    </div>
  );
};

/* ========== 主面板组件 ========== */

export default function GenerationCardPanel({
  theme,
  isDark,
  novelId,
  chapterId,
  chapterNumber,
  chapterTitle,
  existingText,
  targetWordCount,
  instruction,
  selectedModel,
  onClose,
  onSelect,
  isLoading,
  setIsLoading,
  taskId,
  onTaskCreated,
}: GenerationCardPanelProps) {
  const [task, setTask] = useState<GenerationCardTask | null>(null);
  const [cardCount, setCardCount] = useState(3);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [lockedIds, setLockedIds] = useState<Set<string>>(new Set());
  const [rerolling, setRerolling] = useState<Set<string>>(new Set());
  const [committing, setCommitting] = useState(false);
  const [lastCommitResult, setLastCommitResult] = useState<any>(null);
  const abortRef = useRef<AbortController | null>(null);

  const handleGenerate = useCallback(async () => {
    if (isLoading) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setIsLoading(true);
    setTask(null);
    setSelectedIds(new Set());
    setLockedIds(new Set());

    try {
      const res = await aiClient.post<any, any>(
        '/ai/generate-cards',
        {
          novel_id: novelId,
          chapter_id: chapterId,
          chapter_number: chapterNumber,
          title: chapterTitle,
          existing_text: existingText,
          card_count: cardCount,
          target_word_count: targetWordCount,
          instruction: instruction || '',
          model: selectedModel,
          temperature: 0.85,
          max_tokens: 2000,
        },
        { signal: controller.signal },
      );
      const data = res?.data;
      if (data) {
        // 将卡 ID 转为大写单字母
        const cards: GenerationCard[] = (data.cards || []).map((c: any) => ({
          ...c,
          id: c.id?.toUpperCase() || String.fromCharCode(65 + c.index),
        }));
        setTask({ ...data, cards });
        if (data.task_id && onTaskCreated) onTaskCreated(data.task_id);
      }
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        console.error('[GenerationCardPanel] 抽卡失败:', err);
      }
    } finally {
      if (!controller.signal.aborted) {
        setIsLoading(false);
      }
    }
  }, [isLoading, novelId, chapterId, chapterNumber, chapterTitle, existingText, targetWordCount, instruction, selectedModel, cardCount, setIsLoading]);

  const handleRerollOne = useCallback(async (cardId: string) => {
    if (rerolling.has(cardId) || isLoading) return;
    setRerolling(prev => new Set(prev).add(cardId));
    try {
      const res = await aiClient.post<any, any>(
        '/ai/generate-cards',
        {
          novel_id: novelId,
          chapter_id: chapterId,
          chapter_number: chapterNumber,
          title: chapterTitle,
          existing_text: existingText,
          card_count: 1,
          target_word_count: targetWordCount,
          instruction: instruction || '',
          model: selectedModel,
          temperature: 0.85 + Math.random() * 0.1,
          max_tokens: 2000,
        },
      );
      const data = res?.data;
      if (data && data.cards?.length > 0) {
        setTask(prev => {
          if (!prev) return prev;
          const newCards = prev.cards.map(c =>
            c.id === cardId ? { ...data.cards[0], id: cardId } : c,
          );
          return { ...prev, cards: newCards };
        });
      }
    } catch (err) {
      console.error(`[GenerationCardPanel] 重抽 ${cardId} 失败:`, err);
    } finally {
      setRerolling(prev => { const next = new Set(prev); next.delete(cardId); return next; });
    }
  }, [rerolling, isLoading, novelId, chapterId, chapterNumber, chapterTitle, existingText, targetWordCount, instruction, selectedModel]);

  const handleSelect = useCallback(async (card: GenerationCard) => {
    if (!taskId) {
      // 无 taskId 时直接触发（兼容旧流程）
      onSelect(card);
      onClose();
      return;
    }
    const cardId = `${taskId}-${card.id}`;
    setCommitting(true);
    setLastCommitResult(null);
    try {
      const res = await commitCard({ card_id: cardId });
      const data = res?.data;
      setLastCommitResult(data);
      if (data?.atomic_commit) {
        onSelect(card, data);
        onClose();
      } else if (data?.compatibility === 'INVALID') {
        message.error(`兼容性检查失败（${data.compatibility}），此卡无法提交：${(data.warnings || []).join('；')}`);
      } else {
        // ADAPT_REQUIRED：展示警告让用户决定
        setLastCommitResult(data);
        message.warning(`兼容性需适配：${(data.warnings || []).join('；')}，确认仍要写入？`, 0).then(() => {
          onSelect(card, data);
          onClose();
        });
      }
    } catch (err: any) {
      console.error('[GenerationCardPanel] 提交失败:', err);
      message.error(err?.response?.data?.detail || '提交失败，请重试');
    } finally {
      setCommitting(false);
    }
  }, [onSelect, onClose, taskId]);

  const handleLock = useCallback((cardId: string) => {
    setLockedIds(prev => {
      const next = new Set(prev);
      if (next.has(cardId)) next.delete(cardId); else next.add(cardId);
      return next;
    });
    setSelectedIds(prev => {
      const next = new Set(prev);
      if (next.has(cardId)) next.delete(cardId); else next.add(cardId);
      return next;
    });
  }, []);

  const selectedCard = task?.cards.find(c => selectedIds.has(c.id));

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: DS_Z.modal,
        background: 'var(--ds-alpha-black-40)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
      }}
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div
        style={{
          background: isDark ? 'var(--ds-surface)' : 'var(--ds-bg-layout)',
          borderRadius: 12,
          width: '92vw',
          maxWidth: 1200,
          maxHeight: '90vh',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          boxShadow: 'var(--ds-shadow-card)',
          border: `1px solid ${theme.border}`,
        }}
      >
        {/* 顶部标题栏 */}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '12px 16px',
            borderBottom: `1px solid ${theme.border}`,
            flexShrink: 0,
            background: isDark ? 'var(--ds-surface-elevated)' : 'var(--ds-bg-container)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <ThunderboltOutlined style={{ color: theme.accent, fontSize: 16 }} />
            <Text strong style={{ fontSize: 15, color: theme.textPrimary }}>
              正文抽卡 — {chapterTitle || `第${chapterNumber}章`}
            </Text>
            {task && (
              <Tag color="blue" style={{ margin: 0, fontSize: 11 }}>
                任务 {task.task_id} · {task.success}/{task.total} 成功
              </Tag>
            )}
          </div>
          <Space>
            <SelectCardCount value={cardCount} onChange={setCardCount} disabled={isLoading} />
            <Button icon={<ReloadOutlined />} onClick={handleGenerate} loading={isLoading} disabled={isLoading}>
              重新抽全部
            </Button>
            <Button onClick={onClose}>关闭</Button>
          </Space>
        </div>

        {/* 卡片区 */}
        <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
          {!task && !isLoading && (
            <Empty
              description="点击「重新抽全部」开始生成候选正文卡"
              style={{ marginTop: 80 }}
            />
          )}

          {isLoading && !task && (
            <div style={{ textAlign: 'center', padding: '80px 0' }}>
              <Spin size="large" />
              <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
                {`正在生成 ${cardCount} 张候选卡...`}
              </div>
            </div>
          )}

          {task && (
            <div style={{ display: 'grid', gridTemplateColumns: `repeat(${Math.min(task.total, 3)}, 1fr)`, gap: 12 }}>
              {task.cards.map(card => (
                <CardCell
                  key={card.id}
                  card={card}
                  theme={theme}
                  isDark={isDark}
                  onReroll={handleRerollOne}
                  onLock={handleLock}
                  onSelect={handleSelect}
                  isSelected={selectedIds.has(card.id)}
                  isLocked={lockedIds.has(card.id)}
                />
              ))}
            </div>
          )}

          {/* 连续性校验汇总 */}
          {task && task.cards.some(c => c.continuity.issues.length > 0) && (
            <div style={{ marginTop: 16, padding: 12, background: 'var(--ds-error-bg)', borderRadius: 8, border: '1px solid var(--ds-error-border)' }}>
              <Text strong style={{ color: 'var(--ds-error)', fontSize: 12, display: 'block', marginBottom: 6 }}>
                连续性格守警告
              </Text>
              {task.cards.filter(c => c.continuity.issues.length > 0).map(c => (
                <div key={c.id} style={{ fontSize: 11, color: theme.textSecondary, marginBottom: 4 }}>
                  <Text strong style={{ color: CONTINUITY_COLOR[c.continuity.status] }}>{c.id}:</Text>
                  {' '}
                  {c.continuity.issues.join('；')}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* 底部操作栏 */}
        {selectedCard && (
          <div
            style={{
              padding: '10px 16px',
              borderTop: `1px solid ${theme.border}`,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexShrink: 0,
              background: isDark ? 'var(--ds-surface-elevated)' : 'var(--ds-bg-container)',
            }}
          >
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <Text style={{ fontSize: 12, color: theme.textSecondary }}>
                已选择 <Text strong style={{ color: theme.accent }}>{selectedCard.id}</Text> 卡 · {selectedCard.direction} · {selectedCard.word_count} 字
                {selectedCard.risk_level !== 'LOW_RISK' && (
                  <Tag color={RISK_COLOR[selectedCard.risk_level]} style={{ marginLeft: 8, margin: 0 }}>{RISK_LABEL[selectedCard.risk_level]}</Tag>
                )}
              </Text>
              {lastCommitResult && (
                <Text style={{ fontSize: 11, color: lastCommitResult.atomic_commit ? 'var(--ds-success)' : 'var(--ds-warning)' }}>
                  {lastCommitResult.atomic_commit
                    ? `✅ 已提交（${lastCommitResult.commit_id}，${lastCommitResult.transitions_confirmed || 0} 条 Transition）`
                    : `⚠ ${lastCommitResult.compatibility}${lastCommitResult.warnings?.length ? '：' + lastCommitResult.warnings[0] : ''}`}
                </Text>
              )}
            </div>
            <Space>
              <Button
                onClick={() => handleSelect(selectedCard)}
                type="primary"
                loading={committing}
                disabled={committing}
              >
                {committing ? '提交中…' : '确认写入编辑器'}
              </Button>
              <Button onClick={() => setSelectedIds(new Set())}>取消选择</Button>
            </Space>
          </div>
        )}
      </div>
    </div>
  );
}

/* ========== 子组件：卡片数量选择 ========== */

function SelectCardCount({ value, onChange, disabled }: {
  value: number;
  onChange: (v: number) => void;
  disabled: boolean;
}) {
  return (
    <Select
      value={value}
      onChange={onChange}
      disabled={disabled}
      size="small"
      style={{ width: 80 }}
      options={[1, 2, 3, 4, 5].map(n => ({ value: n, label: `${n}张卡` }))}
    />
  );
}
