/**
 * AIWritingWorkbench.tsx
 * 三栏架构中间栏：AI 成文工作台
 *
 * 职责：
 *   - 统一管理 GenerationTask（SINGLE / CARD 共享基类）
 *   - 展示候选卡（卡片网格 / 单卡详情 / 比较 / 历史）
 *   - 发起生成（委托给后端 /ai/generate 统一端点，贯通 AI 安全策略）
 *   - 触发 Commit（委托给后端 /ai/commit-card）
 *   - 联动：AI 安全策略注入、去AI味初筛与审稿联动、创作 AI 助手双向精修、大纲指令带入
 *
 * 规格对应：§五 GenerationCardPanel 重新定位 / §六 AI Writing Workbench 模式
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import React, { useState, useCallback, useEffect, useRef, useMemo } from 'react';
import {
  Button, Tag, Spin, Empty, Tooltip, Space, Typography, Select, Alert,
  Input, InputNumber, Modal, message, Switch, Progress, Radio,
} from 'antd';
import {
  ReloadOutlined,
  LockOutlined,
  UnlockOutlined,
  CheckOutlined,
  CloseOutlined,
  BugOutlined,
  SafetyOutlined,
  SafetyCertificateOutlined,
  ThunderboltOutlined,
  TrophyOutlined,
  RobotOutlined,
  AuditOutlined,
  CopyOutlined,
  AppstoreOutlined,
  ExpandOutlined,
} from '@ant-design/icons';
import client from '../../api/client';
import { commitCard, generateCards } from '../../api/ai';
import { runPersonaReview } from '@/api/creative';
import { revisionApi } from '@/api/proseforgeApi';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { panelWidth } from '@/design-system/layout/panelBounds';
import type { ThemeColors } from './editorTypes';
import type {
  GenerationCard, GenerationTask, CommitResult,
  CardStatus, RiskLevel, GenerationMode,
} from './generationTaskTypes';
import { readStoredGenerationStrategy } from './enhancementTypes';
import { writeClipboardText } from '@/components/ai/messageClipboard';

const { Text, Paragraph } = Typography;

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

const CONTINUITY_COLOR: Record<string, string> = { PASS: 'green', WARN: 'orange', FAIL: 'red' };

const CARD_DIRECTION_COLOR: Record<string, string> = {
  '冲突升级': 'var(--ds-error-500)', '人物关系': 'var(--ds-warning-500)', '世界观展开': 'var(--ds-info-500)',
  '节奏变化': 'var(--ds-success-500)', '伏笔回收': 'var(--ds-accent)', '行动推进': 'var(--ds-interactive-bg)',
};

/* ========== 单张卡组件 ========== */

interface CardCellProps {
  card: GenerationCard;
  theme: ThemeColors;
  isDark: boolean;
  onReroll: (cardId: string) => void;
  onLock: (cardId: string) => void;
  onSelect: (card: GenerationCard) => void;
  onRefineWithAssistant: (card: GenerationCard) => void;
  onReviewCard: (card: GenerationCard) => void;
  onExpand: (card: GenerationCard) => void;
  isSelected: boolean;
  isLocked: boolean;
  isMultiModel?: boolean;
  isRerolling?: boolean;
}

const CardCell: React.FC<CardCellProps> = ({
  card, theme, isDark, onReroll, onLock, onSelect, onRefineWithAssistant, onReviewCard, onExpand, isSelected, isLocked, isMultiModel, isRerolling,
}) => {
  void isDark;
  const dirColor = isMultiModel
    ? theme.accent
    : (CARD_DIRECTION_COLOR[card.direction.split('方向')[0].replace('【', '').replace('】', '').trim()] || theme.textSecondary);
  const displayModel = card.model_label || card.model.split('/').pop() || card.model;

  return (
    <div
      style={{
        border: `1.5px solid ${isSelected ? 'var(--ds-accent)' : isLocked ? 'var(--ds-warning)' : 'var(--ds-border)'}`,
        borderRadius: 8,
        background: 'var(--ds-surface)',
        boxShadow: isSelected ? '0 0 0 1px var(--ds-accent), var(--ds-shadow-floating)' : 'var(--ds-shadow-card)',
        padding: 10,
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        minHeight: isMultiModel ? 280 : 180,
        position: 'relative',
        opacity: (card.status === 'GENERATING' || isRerolling) ? 0.65 : 1,
        transition: 'all 0.22s cubic-bezier(0.22, 1, 0.36, 1)',
      }}
    >
      {/* 顶部 ID/模型名 + 风险 + 连续性 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0, gap: 4 }}>
        <Space size={4} style={{ minWidth: 0 }}>
          <Tag style={{ margin: 0, fontWeight: 700, fontSize: 11, background: isSelected ? 'var(--ds-accent)' : 'var(--ds-canvas-secondary)', color: isSelected ? 'var(--ds-text-on-brand)' : 'var(--ds-text-primary)', border: 'none', minWidth: 20, textAlign: 'center' }}>
            {card.card_letter}
          </Tag>
          {isMultiModel && (
            <Tooltip title={`${displayModel}${card.provider ? ` (${card.provider})` : ''}`}>
              <Text strong ellipsis style={{ fontSize: 12, color: theme.textPrimary, maxWidth: 120 }}>
                {displayModel}
              </Text>
            </Tooltip>
          )}
        </Space>
        <Space size={3} style={{ flexShrink: 0 }}>
          <Tag color={RISK_COLOR[card.risk_level]} icon={card.risk_level === 'CANON_CRITICAL' || card.risk_level === 'WORLD_RULE_CRITICAL' ? <SafetyOutlined /> : undefined} style={{ margin: 0, fontSize: 9, padding: '0 3px' }}>
            {RISK_LABEL[card.risk_level]}
          </Tag>
          <Tag color={CONTINUITY_COLOR[card.continuity.status]} icon={card.continuity.status === 'PASS' ? <CheckOutlined /> : card.continuity.status === 'FAIL' ? <CloseOutlined /> : <BugOutlined />} style={{ margin: 0, fontSize: 9, padding: '0 3px' }}>
            {{ PASS: '连续性过', WARN: '连续性警告', FAIL: '连续性不过' }[card.continuity.status] || card.continuity.status}
          </Tag>
        </Space>
      </div>

      {/* 剧情方向（单模型抽卡模式显示；多模型模式已在顶部展示模型名） */}
      {!isMultiModel && (
        <Text style={{ fontSize: 11, fontWeight: 600, color: dirColor, display: 'block' }}>
          {card.direction}
        </Text>
      )}

      {/* 质检初筛与去AI味标签 */}
      {card.continuity.issues.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 2 }}>
          {card.continuity.issues.map((iss, i) => (
            <Tag key={i} color="orange" style={{ fontSize: 9, margin: 0, padding: '0 2px', lineHeight: '14px' }}>
              {iss}
            </Tag>
          ))}
        </div>
      )}

      {/* 正文预览（多模型分屏模式可滚动对照完整正文） */}
      <div style={{ flex: 1, overflowY: isMultiModel ? 'auto' : 'hidden', maxHeight: isMultiModel ? 340 : 120, paddingRight: isMultiModel ? 2 : 0 }}>
        <Paragraph style={{ fontSize: isMultiModel ? 12 : 11, lineHeight: 1.75, color: theme.textSecondary, margin: 0, whiteSpace: 'pre-wrap' }}>
          {(card.status === 'GENERATING' || isRerolling)
            ? <span style={{ color: theme.textTertiary }}><Spin size="small" style={{ marginRight: 4 }} />{isRerolling ? '正在重抽此列...' : '生成中...'}</span>
            : card.content ? card.content : <span style={{ color: 'var(--ds-status-error-fg)' }}>{card.error || '生成失败'}</span>}
        </Paragraph>
      </div>

      {/* 底部信息 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0 }}>
        <Text style={{ fontSize: 10, color: theme.textTertiary }}>
          {card.word_count} 字
          {typeof card.elapsed_ms === 'number' && card.elapsed_ms > 0 ? ` · ${(card.elapsed_ms / 1000).toFixed(1)}s` : ''}
          {!isMultiModel ? ` · ${displayModel}` : ''}
        </Text>
        {card.continuity.issues.length > 0 && (
          <Tooltip title={card.continuity.issues.join('\n')}>
            <Text style={{ fontSize: 9, color: 'var(--ds-status-error-fg)', cursor: 'help' }}>{card.continuity.issues.length} 项质检提示</Text>
          </Tooltip>
        )}
      </div>

      {/* 操作栏 */}
      <div style={{ display: 'flex', gap: 3, flexShrink: 0, borderTop: `1px solid ${theme.border}`, paddingTop: 5, justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ display: 'flex', gap: 2 }}>
          {card.status === 'READY' && (
            <Tooltip title="展开全文对比/复制">
              <Button size="small" type="text" icon={<ExpandOutlined />} onClick={() => onExpand(card)} style={{ color: theme.textTertiary, padding: '0 3px' }} />
            </Tooltip>
          )}
          {card.status === 'READY' && (
            <Tooltip title={isLocked ? '解锁此卡' : '锁定此卡'}>
              <Button size="small" type="text" icon={isLocked ? <LockOutlined /> : <UnlockOutlined />} onClick={() => onLock(card.card_id)} style={{ color: isLocked ? 'var(--ds-status-warning-fg)' : theme.textTertiary, padding: '0 3px' }} />
            </Tooltip>
          )}
          {(card.status === 'READY' || card.status === 'FAILED' || card.status === 'CANCELLED') && (
            <Tooltip title={isLocked ? '已锁定，解锁后才能重抽' : isMultiModel ? '仅重新生成此模型列' : '仅重新生成此卡，其他卡保留'}>
              <Button size="small" type="text" icon={<ReloadOutlined spin={isRerolling} />} disabled={isRerolling || isLocked} onClick={() => onReroll(card.card_id)} style={{ color: theme.textTertiary, padding: '0 3px' }} />
            </Tooltip>
          )}
          {card.status === 'READY' && (
            <>
              <Tooltip title="交由 AI 助手深度精修">
                <Button size="small" type="text" icon={<RobotOutlined />} onClick={() => onRefineWithAssistant(card)} style={{ color: theme.accent, padding: '0 3px' }} />
              </Tooltip>
              <Tooltip title="去AI味专项审查">
                <Button size="small" type="text" icon={<AuditOutlined />} onClick={() => onReviewCard(card)} style={{ color: theme.accent, padding: '0 3px' }} />
              </Tooltip>
            </>
          )}
        </div>
        {card.status === 'READY' && (
          <Tooltip title="选中此卡（底部确认后才写入正文）">
            <Button size="small" type="text" icon={<TrophyOutlined />} onClick={() => onSelect(card)} style={{ color: isSelected ? 'var(--ds-status-success-fg)' : theme.textTertiary, padding: '0 3px', fontWeight: 600 }} />
          </Tooltip>
        )}
      </div>
    </div>
  );
};

/* ========== 主工作台组件 ========== */

export interface AIWritingWorkbenchProps {
  theme: ThemeColors;
  isDark: boolean;
  novelId: string;
  chapterId: string;
  chapterNumber: number;
  chapterTitle: string;
  existingText: string;
  targetWordCount: number;
  selectedModel: string;
  /** 提交成功后回调（将 Committed Result 与正文内容通知父组件） */
  onCommitted: (chapterId: string, wordCount: number, transitionsCount: number, cardContent?: string, updatedAt?: string) => void;
  /** 收起工作台（外层页签行统一收起，本组件不再自带收起钮；保留入参兼容调用方） */
  onCollapse?: () => void;
  /** 初始剧情指导/大纲要点 */
  initialInstruction?: string;
}

export default function AIWritingWorkbench({
  theme, isDark, novelId, chapterId, chapterNumber, chapterTitle,
  existingText, targetWordCount, selectedModel, onCommitted,
  initialInstruction,
}: AIWritingWorkbenchProps) {
  const [task, setTask] = useState<GenerationTask | null>(null);
  const [cardCount, setCardCount] = useState(3);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [lockedIds, setLockedIds] = useState<Set<string>>(new Set());
  const [rerolling, setRerolling] = useState<Set<string>>(new Set());
  const [committing, setCommitting] = useState(false);
  const [lastCommit, setLastCommit] = useState<CommitResult | null>(null);
  const [generating, setGenerating] = useState(false);
  const [genElapsed, setGenElapsed] = useState(0);
  useEffect(() => {
    if (!generating) { setGenElapsed(0); return; }
    const t0 = Date.now();
    const timer = window.setInterval(() => setGenElapsed(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [generating]);
  // 目标字数自适应：入参曾误传全书总字数（几十万），钳到单章合理档
  const effectiveTarget = Math.min(3000, Math.max(1800, (existingText?.length || 0) + 800, targetWordCount > 0 && targetWordCount <= 6000 ? targetWordCount : 0));
  const [instruction, setInstruction] = useState(initialInstruction || '');
  const [multiModelOpen, setMultiModelOpen] = useState(false);
  const [expandedCard, setExpandedCard] = useState<GenerationCard | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);

  // 读取用户已配置的可用对话模型列表（用于多模型分屏同写）
  const storeModels = useSettingsStore((s) => s.models);
  const availableModels = useMemo(() => {
    return (Array.isArray(storeModels) ? storeModels : []).filter((m) => {
      if (m.enabled === false) return false;
      if (Array.isArray(m.capabilities) && m.capabilities.length > 0) {
        return m.capabilities.includes('chat') || m.capabilities.includes('reasoning');
      }
      return true;
    });
  }, [storeModels]);

  const [selectedModelIds, setSelectedModelIds] = useState<string[]>(() => {
    try {
      const saved = localStorage.getItem('ai_workbench_multi_models_v1');
      if (saved) {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed)) return parsed.filter((x) => typeof x === 'string');
      }
    } catch (e) {
      console.warn('[AIWritingWorkbench] 读取多模型选择缓存失败:', e);
    }
    return [];
  });

  // 当模型列表就绪且当前未选择（或缓存已失效）时，自动预选前 2-3 个可用模型
  useEffect(() => {
    if (availableModels.length === 0) return;
    const validIds = new Set(availableModels.map((m) => m.id));
    setSelectedModelIds((prev) => {
      const kept = prev.filter((id) => validIds.has(id));
      if (kept.length > 0) return kept;
      return availableModels.slice(0, Math.min(3, availableModels.length)).map((m) => m.id);
    });
  }, [availableModels]);

  const handleSelectedModelsChange = useCallback((ids: string[]) => {
    const next = ids.slice(0, 4);
    setSelectedModelIds(next);
    try {
      localStorage.setItem('ai_workbench_multi_models_v1', JSON.stringify(next));
    } catch (e) {
      console.warn('[AIWritingWorkbench] 保存多模型选择失败:', e);
    }
  }, []);

  const handleStopGenerate = useCallback(() => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    setGenerating(false);
  }, []);

  useEffect(() => {
    return () => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
    };
  }, []);

  // 审稿模态框状态与改写管线
  const [reviewingCard, setReviewingCard] = useState<GenerationCard | null>(null);
  const [revising, setRevising] = useState(false);
  const [cardReviewModal, setCardReviewModal] = useState<{ open: boolean; loading: boolean; report: string; title: string; scoreNote?: string }>({
    open: false,
    loading: false,
    report: '',
    title: '',
  });

  // 读取 AI 安全策略
  const [policySummary, setPolicySummary] = useState<{
    lockedCount: number;
    boundaryCount: number;
    rawPolicy: any;
  }>({ lockedCount: 0, boundaryCount: 0, rawPolicy: null });

  const loadPolicy = useCallback(() => {
    // 统一从 localStorage 归一读取：历史数据里锁定内容存的是 lockedSpans（camel），
    // 生成链路需要 locked_spans（snake）——不归一的话锁定内容会永远读成 0 条。
    const policy = readStoredGenerationStrategy(novelId);
    if (policy) {
      setPolicySummary({
        lockedCount: policy.locked_spans.length,
        boundaryCount: policy.boundaries.length,
        rawPolicy: policy,
      });
      return;
    }
    setPolicySummary({ lockedCount: 0, boundaryCount: 0, rawPolicy: null });
  }, [novelId]);

  useEffect(() => {
    loadPolicy();
  }, [loadPolicy]);

  useEffect(() => {
    if (initialInstruction !== undefined) {
      setInstruction(initialInstruction);
    }
  }, [initialInstruction]);

  const handleGenerate = useCallback(async (mode: GenerationMode = 'CARD') => {
    if (generating) return;

    let multiSpecs: Array<{ id?: string; model?: string; provider?: string; label?: string }> | undefined;
    if (mode === 'MULTI_MODEL') {
      const picked = selectedModelIds
        .map((id) => availableModels.find((m) => m.id === id))
        .filter((m): m is NonNullable<typeof m> => Boolean(m));
      if (picked.length === 0) {
        message.warning('请先选择至少 1 个模型再开始同写');
        return;
      }
      multiSpecs = picked.map((m) => ({
        id: m.id,
        model: m.model,
        provider: m.provider,
        label: m.name || m.model,
      }));
    }

    const controller = new AbortController();
    abortControllerRef.current = controller;
    setGenerating(true);
    setSelectedId(null);
    setLastCommit(null);
    const preservedLocked = task ? task.cards.filter((c) => lockedIds.has(c.card_id) && c.status === 'READY') : [];

    const strategyPayload = policySummary.rawPolicy ? {
      goals: policySummary.rawPolicy.goals,
      boundaries: policySummary.rawPolicy.boundaries,
      locked_spans: policySummary.rawPolicy.locked_spans,
      pacing: policySummary.rawPolicy.pacing,
      intensity: policySummary.rawPolicy.intensity,
      custom_prompt: policySummary.rawPolicy.custom_prompt,
    } : undefined;

    // 多模型分屏同写：立即渲染 N 列生成态卡片，各模型独立并发请求、谁先写完谁先出稿，互不阻塞
    if (mode === 'MULTI_MODEL' && multiSpecs && multiSpecs.length > 0) {
      const batchId = `multi-${Date.now()}`;
      const initialCards: GenerationCard[] = multiSpecs.map((spec, idx) => ({
        card_id: `${batchId}-${idx}`,
        task_id: batchId,
        card_letter: String.fromCharCode(65 + idx),
        direction: `多模型同写 · ${spec.label || spec.model || ''}`,
        content: '',
        preview: '',
        word_count: 0,
        continuity: { status: 'PASS', issues: [] },
        risk_level: 'LOW_RISK',
        model: spec.model || selectedModel,
        provider: spec.provider,
        model_label: spec.label || spec.model,
        temperature: 0.85,
        status: 'GENERATING',
      }));
      setTask({
        task_id: batchId,
        novel_id: novelId,
        chapter_id: chapterId,
        chapter_number: chapterNumber,
        chapter_title: chapterTitle,
        generation_mode: 'MULTI_MODEL',
        card_count: initialCards.length,
        base_content_hash: '',
        base_character_snapshot: '',
        base_world_snapshot: '',
        base_event_seq: 0,
        model: multiSpecs[0].model || selectedModel,
        temperature: 0.85,
        instruction: instruction.trim(),
        target_word_count: effectiveTarget,
        status: 'RUNNING',
        cards: initialCards,
        created_at: new Date().toISOString(),
      });

      try {
        await Promise.allSettled(
          multiSpecs.map(async (spec, idx) => {
            const placeholderId = `${batchId}-${idx}`;
            const letter = String.fromCharCode(65 + idx);
            try {
              const res = await generateCards({
                novel_id: novelId,
                chapter_id: chapterId,
                chapter_number: chapterNumber,
                title: chapterTitle,
                existing_text: existingText,
                card_count: 1,
                target_word_count: effectiveTarget,
                instruction: instruction.trim() || undefined,
                models: [spec],
                strategy: strategyPayload,
              }, { signal: controller.signal });
              const data = res?.data;
              const fresh = data?.cards?.[0];
              if (!data || !fresh) {
                throw new Error('模型未返回有效内容');
              }
              setTask((prev) => {
                if (!prev) return prev;
                return {
                  ...prev,
                  cards: prev.cards.map((c) =>
                    c.card_id === placeholderId
                      ? {
                          card_id: `${data.task_id}-${fresh.id}`,
                          task_id: data.task_id,
                          card_letter: letter,
                          direction: fresh.direction || c.direction,
                          content: fresh.content || '',
                          preview: fresh.preview || '',
                          word_count: fresh.word_count || 0,
                          continuity: (fresh.continuity as any) || { status: 'PASS', issues: [] },
                          risk_level: (fresh.risk_level as RiskLevel) || 'LOW_RISK',
                          model: fresh.model || c.model,
                          provider: fresh.provider || c.provider,
                          model_label: fresh.model_label || c.model_label,
                          elapsed_ms: fresh.elapsed_ms,
                          temperature: fresh.temperature || 0.85,
                          status: fresh.status === 'FAILED' ? 'FAILED' : 'READY',
                          error: fresh.error,
                          transitions: (fresh.transitions as any) || [],
                        }
                      : c,
                  ),
                };
              });
            } catch (err: any) {
              if (controller.signal.aborted || err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') {
                setTask((prev) => prev ? {
                  ...prev,
                  cards: prev.cards.map((c) => c.card_id === placeholderId ? { ...c, status: 'CANCELLED', error: '已停止生成' } : c),
                } : prev);
                return;
              }
              const errMsg = err?.response?.data?.detail || err?.response?.data?.message || err?.message || '生成失败';
              setTask((prev) => prev ? {
                ...prev,
                cards: prev.cards.map((c) => c.card_id === placeholderId ? { ...c, status: 'FAILED', error: String(errMsg).slice(0, 160) } : c),
              } : prev);
            }
          }),
        );
        setTask((prev) => (prev ? { ...prev, status: 'COMPLETED' } : prev));
      } finally {
        if (abortControllerRef.current === controller) {
          abortControllerRef.current = null;
        }
        setGenerating(false);
      }
      return;
    }

    setTask(null);

    try {
      const res = await generateCards({
        novel_id: novelId,
        chapter_id: chapterId,
        chapter_number: chapterNumber,
        title: chapterTitle,
        existing_text: existingText,
        card_count: mode === 'CARD' ? cardCount : 1,
        target_word_count: effectiveTarget,
        instruction: instruction.trim() || undefined,
        model: selectedModel,
        strategy: strategyPayload,
      }, { signal: controller.signal });
      const data = res?.data;
      if ((res as any)?.code && (res as any).code !== 0) throw new Error((res as any)?.message || '生成失败');
      if (!data?.cards?.length) throw new Error('模型未返回候选卡，请检查模型配置后重试');
      if (data) {
        const cards: GenerationCard[] = (data.cards || []).map((c: any, idx: number) => ({
          card_id: `${data.task_id}-${c.id}`,
          task_id: data.task_id,
          card_letter: c.id?.toUpperCase() || String.fromCharCode(65 + idx),
          direction: c.direction || '',
          content: c.content || '',
          preview: c.preview || '',
          word_count: c.word_count || 0,
          continuity: c.continuity || { status: 'PASS', issues: [] },
          risk_level: c.risk_level || 'LOW_RISK',
          model: c.model || selectedModel,
          provider: c.provider,
          model_label: c.model_label,
          elapsed_ms: c.elapsed_ms,
          temperature: c.temperature || 0.85,
          status: c.status === 'FAILED' ? 'FAILED' : 'READY',
          error: c.error,
          transitions: c.transitions || [],
        }));
        setTask({
          task_id: data.task_id,
          novel_id: novelId,
          chapter_id: chapterId,
          chapter_number: chapterNumber,
          chapter_title: chapterTitle,
          generation_mode: mode,
          card_count: cards.length,
          base_content_hash: '',
          base_character_snapshot: '',
          base_world_snapshot: '',
          base_event_seq: 0,
          model: data.model || selectedModel,
          temperature: data.temperature || 0.85,
          instruction: instruction.trim(),
          target_word_count: effectiveTarget,
          status: 'COMPLETED' as const,
          cards: [...preservedLocked, ...cards],
          created_at: new Date().toISOString(),
        });
      }
    } catch (err: any) {
      if (controller.signal.aborted || err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED') {
        return;
      }
      console.error('[AIWritingWorkbench] 生成失败:', err);
      message.error(`生成失败：${err?.response?.data?.detail || err?.message || '未知错误'}`);
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      setGenerating(false);
    }
  }, [generating, novelId, chapterId, chapterNumber, chapterTitle, existingText, targetWordCount, selectedModel, cardCount, instruction, policySummary, selectedModelIds, availableModels, task, lockedIds, effectiveTarget]);

  const handleRerollOne = useCallback(async (cardId: string) => {
    if (!task || rerolling.has(cardId) || generating) return;
    const targetCard = task.cards.find((c) => c.card_id === cardId);
    setRerolling(prev => new Set(prev).add(cardId));
    try {
      // 多模型分屏模式下：仅重抽该模型列，保留其他模型列的成文结果
      if (task.generation_mode === 'MULTI_MODEL' && targetCard) {
        const res = await generateCards({
          novel_id: novelId,
          chapter_id: chapterId,
          chapter_number: chapterNumber,
          title: chapterTitle,
          existing_text: existingText,
          card_count: 1,
          target_word_count: effectiveTarget,
          instruction: instruction.trim() || undefined,
          models: [{
            model: targetCard.model,
            provider: targetCard.provider,
            label: targetCard.model_label || targetCard.model,
          }],
          strategy: policySummary.rawPolicy ? {
            goals: policySummary.rawPolicy.goals,
            boundaries: policySummary.rawPolicy.boundaries,
            locked_spans: policySummary.rawPolicy.locked_spans,
            pacing: policySummary.rawPolicy.pacing,
            intensity: policySummary.rawPolicy.intensity,
            custom_prompt: policySummary.rawPolicy.custom_prompt,
          } : undefined,
        });
        const newData = res?.data;
        const fresh = newData?.cards?.[0];
        if (newData && fresh) {
          setTask((prev) => {
            if (!prev) return prev;
            return {
              ...prev,
              cards: prev.cards.map((c) => c.card_id === cardId ? {
                card_id: `${newData.task_id}-${fresh.id}`,
                task_id: newData.task_id,
                card_letter: c.card_letter,
                direction: fresh.direction || c.direction,
                content: fresh.content || '',
                preview: fresh.preview || '',
                word_count: fresh.word_count || 0,
                continuity: (fresh.continuity as any) || { status: 'PASS', issues: [] },
                risk_level: (fresh.risk_level as RiskLevel) || 'LOW_RISK',
                model: fresh.model || c.model,
                provider: fresh.provider || c.provider,
                model_label: fresh.model_label || c.model_label,
                elapsed_ms: fresh.elapsed_ms,
                temperature: fresh.temperature || 0.85,
                status: fresh.status === 'FAILED' ? 'FAILED' : 'READY',
                error: fresh.error,
                transitions: (fresh.transitions as any) || [],
              } : c),
            };
          });
          message.success(`${targetCard.model_label || targetCard.model} 已重新生成`);
        }
        return;
      }

      const res = await generateCards({
        novel_id: novelId, chapter_id: chapterId, chapter_number: chapterNumber,
        title: chapterTitle, existing_text: existingText, card_count: 1,
        target_word_count: effectiveTarget, instruction: instruction.trim() || undefined,
        model: selectedModel,
        strategy: policySummary.rawPolicy ? {
          goals: policySummary.rawPolicy.goals, boundaries: policySummary.rawPolicy.boundaries,
          locked_spans: policySummary.rawPolicy.locked_spans, pacing: policySummary.rawPolicy.pacing,
          intensity: policySummary.rawPolicy.intensity, custom_prompt: policySummary.rawPolicy.custom_prompt,
        } : undefined,
      });
      const nd = res?.data; const fresh = nd?.cards?.[0];
      if (!nd || !fresh || fresh.status === 'FAILED') throw new Error(fresh?.error || (res as any)?.message || '重新生成未返回内容');
      setTask((prev) => prev ? { ...prev, cards: prev.cards.map((c) => c.card_id === cardId ? {
        card_id: `${nd.task_id}-${fresh.id}`, task_id: nd.task_id, card_letter: c.card_letter,
        direction: fresh.direction || c.direction, content: fresh.content || '', preview: fresh.preview || '',
        word_count: fresh.word_count || 0, continuity: (fresh.continuity as any) || { status: 'PASS', issues: [] },
        risk_level: (fresh.risk_level as RiskLevel) || 'LOW_RISK', model: fresh.model || c.model,
        provider: fresh.provider, model_label: fresh.model_label, elapsed_ms: fresh.elapsed_ms,
        temperature: fresh.temperature || 0.85, status: 'READY', transitions: (fresh.transitions as any) || [],
      } : c) } : prev);
      message.success('此卡已重新生成，其他卡保留');
    } catch (err) {
      console.error(`[AIWritingWorkbench] 重抽 ${cardId} 失败:`, err);
      message.error(`重新生成失败：${(err as any)?.response?.data?.detail || (err as any)?.message || '未知错误'}`);
    } finally {
      setRerolling(prev => { const n = new Set(prev); n.delete(cardId); return n; });
    }
  }, [task, rerolling, generating, handleGenerate, novelId, chapterId, chapterNumber, chapterTitle, existingText, targetWordCount, instruction, policySummary]);

  const handleSelect = useCallback((card: GenerationCard) => {
    // 点奖杯只选中，不直接写正文；写入走底部「采纳写入正文」确认，避免误触与重复提交
    setSelectedId(card.card_id);
    setLastCommit(null);
  }, []);

  const handleCommit = useCallback(async (card: GenerationCard) => {
    if (!task || committing) return;
    if (card.status === 'COMMITTED') { message.info('此卡已写入正文，不重复提交'); return; }
    const cardId = card.card_id;
    setSelectedId(cardId);
    setCommitting(true);
    setLastCommit(null);
    try {
      const res = await commitCard({ card_id: cardId });
      const data = res?.data;
      setLastCommit(data as CommitResult);
      if (data?.atomic_commit) {
        onCommitted(data.chapter_id, data.word_count, data.transitions_confirmed || 0, card.content, data.updated_at);
        // 更新卡片状态
        setTask(prev => {
          if (!prev) return prev;
          return {
            ...prev,
            cards: prev.cards.map(c => c.card_id === cardId ? { ...c, status: 'COMMITTED' as CardStatus, committed_at: new Date().toISOString() } : c),
          };
        });
      }
      if (!data?.atomic_commit) {
        message.warning(`未写入正文：${(res as any)?.message || data?.warnings?.[0] || data?.compatibility || '提交被拦截'}`);
      }
    } catch (err: any) {
      console.error('[AIWritingWorkbench] 提交失败:', err);
      message.error(`写入失败：${err?.response?.data?.detail || err?.message || '未知错误'}，正文未改动`);
    } finally {
      setCommitting(false);
    }
  }, [task, onCommitted, committing]);

  const handleLock = useCallback((cardId: string) => {
    setLockedIds(prev => {
      const next = new Set(prev);
      if (next.has(cardId)) next.delete(cardId); else next.add(cardId);
      return next;
    });
    setSelectedId(prev => {
      if (prev === cardId) return null;
      return prev;
    });
  }, []);

  const handleRefineWithAssistant = useCallback(async (card: GenerationCard) => {
    const prompt = `请对以下《${chapterTitle || '本章'}》AI 候选卡正文进行深度精修，消除 AI 味、润色遣词造句并增强沉浸感：\n\n【方向】${card.direction}\n【正文】\n${card.content}`;
    useGlobalAIAssistantStore.getState().setPendingPrompt(prompt);
    useGlobalAIAssistantStore.getState().setOpen(true);
    message.success('已带入 AI 助手输入框，确认后发送精修');
  }, [chapterTitle]);

  const handleRunRevision = useCallback(async (targetCard: GenerationCard, reviewReport?: string) => {
    if (revising || !targetCard) return;
    setRevising(true);
    try {
      const res = await revisionApi.fullRun(
        targetCard.content,
        reviewReport ? { review_report: reviewReport } : undefined
      );
      const data = res?.data?.data || res?.data;
      const revisedText = data?.revised_text;
      if (revisedText && revisedText !== targetCard.content) {
        setTask(prev => {
          if (!prev) return prev;
          const updatedCards = prev.cards.map(c => {
            if (c.card_id === targetCard.card_id) {
              return {
                ...c,
                content: revisedText,
                preview: revisedText.slice(0, 120),
                word_count: revisedText.length,
              };
            }
            return c;
          });
          return { ...prev, cards: updatedCards };
        });
        message.success(`改写完成，共调整 ${data.changes_count ?? 1} 处`);
        setCardReviewModal(prev => ({ ...prev, open: false }));
      } else {
        message.info('当前文本已较规范，未检测到需自动改写的段落');
      }
    } catch (err) {
      console.error('[AIWritingWorkbench] 改写管线执行失败:', err);
      message.error('改写失败，请稍后再试');
    } finally {
      setRevising(false);
    }
  }, [revising]);

  const handleReviewCard = useCallback(async (card: GenerationCard) => {
    setReviewingCard(card);
    setCardReviewModal({
      open: true,
      loading: true,
      report: '',
      title: `候选卡 ${card.card_letter}（${card.direction}）去AI味审查`,
    });
    try {
      const res = await runPersonaReview({
        content: card.content,
        persona: 'review_de_ai',
        chapter_no: chapterNumber,
        novel_id: novelId,
        strategy: readStoredGenerationStrategy(String(novelId || '')),
      });
      setCardReviewModal(prev => ({
        ...prev,
        loading: false,
        // 空报告/无分必须明示未评分，不能报「未发现问题」冒充审查通过
        report: res.report || '未评分：审查未返回报告，无法判断有无 AI 味或毒点，请重新审查。',
        scoreNote: res.overallScore !== null
          ? `综合分 ${res.overallScore} / 100。${res.scoreNote || ''}`
          : `未评分：${res.scoreNote || '报告未给出可解析的综合分，不以默认分冒充'}`,
      }));
    } catch (e: any) {
      console.error('[AIWritingWorkbench] 去AI味审查失败:', e);
      setCardReviewModal(prev => ({
        ...prev,
        loading: false,
        report: `审查失败：${e?.response?.data?.detail || e?.message || '未知错误'}`,
      }));
    }
  }, [chapterNumber, novelId]);

  const [batchModalOpen, setBatchModalOpen] = useState(false);
  const [batchCount, setBatchCount] = useState<number>(3);
  const [batchTargetWords, setBatchTargetWords] = useState<number>(2200);
  const [batchFlagshipFirst3, setBatchFlagshipFirst3] = useState<boolean>(true);
  const [batchSubmitting, setBatchSubmitting] = useState<boolean>(false);
  const [batchTask, setBatchTask] = useState<any | null>(null);

  useEffect(() => {
    if (!batchModalOpen || !batchTask || !['running', 'pausing'].includes(batchTask.status)) return;
    const timer = window.setInterval(() => {
      void client
        .get('/novel/batch-write/tasks', { params: { novel_id: novelId } })
        .then((res: any) => {
          const list = Array.isArray(res?.data) ? res.data : [];
          const found = list.find((t: any) => t.task_id === batchTask.task_id);
          if (found) setBatchTask(found);
        })
        .catch((err) => {
          console.warn('[AIWritingWorkbench] 轮询连写进度失败:', err);
        });
    }, 2500);
    return () => window.clearInterval(timer);
  }, [batchModalOpen, batchTask, novelId]);

  // 打开弹窗时回填最近一次任务：进程重启/暂停/失败后可直接点「继续连写」
  useEffect(() => {
    if (!batchModalOpen || !novelId) return;
    let cancelled = false;
    void client
      .get('/novel/batch-write/tasks', { params: { novel_id: novelId } })
      .then((res: any) => {
        if (cancelled) return;
        const list = Array.isArray(res?.data) ? res.data : [];
        if (!list.length) return;
        setBatchTask((prev: any) => (
          prev && ['running', 'pausing'].includes(prev.status) ? prev : list[0]
        ));
      })
      .catch((err) => {
        console.warn('[AIWritingWorkbench] 读取最近连写任务失败:', err);
      });
    return () => { cancelled = true; };
  }, [batchModalOpen, novelId]);

  const handleStartBatchWrite = async () => {
    if (!novelId) return;
    // 小批量审批（≤5章）：生成前先明示范围，作者确认才启动，避免一口气连写失控
    const approved = await new Promise<boolean>((resolve) => {
      Modal.confirm({
        title: '连写前审批',
        content: `将连写 ${Math.min(5, batchCount)} 章，单章目标约 ${batchTargetWords} 字。生成中可安全暂停，已写章节保留为草稿，写完逐章质检。确认开始？`,
        okText: '确认开始',
        cancelText: '再想想',
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      });
    });
    if (!approved) return;
    setBatchSubmitting(true);
    try {
      const res: any = await client.post(`/novel/${encodeURIComponent(novelId)}/batch-write`, {
        chapter_count: Math.min(5, batchCount),
        target_words: batchTargetWords,
        flagship_first3: batchFlagshipFirst3,
        instruction,
        strategy: readStoredGenerationStrategy(String(novelId)),
      });
      const t = res?.data ?? res;
      setBatchTask(t);
      message.success(`已启动连写 ${batchCount} 章自动驾驶任务`);
    } catch (err) {
      console.error('[AIWritingWorkbench] 启动连写多章失败:', err);
      message.error('启动连写失败，请稍后再试');
    } finally {
      setBatchSubmitting(false);
    }
  };

  const handlePauseBatchWrite = async () => {
    if (!batchTask?.task_id) return;
    try {
      const res: any = await client.post(`/novel/batch-write/${encodeURIComponent(batchTask.task_id)}/pause`);
      setBatchTask(res?.data ?? res);
      message.info('已发出安全暂停信号，当前章完成后将自动停机');
    } catch (err) {
      console.error('[AIWritingWorkbench] 暂停连写失败:', err);
      message.error('暂停失败，请稍后再试');
    }
  };

  const handleCancelBatchWrite = async () => {
    if (!batchTask?.task_id) return;
    try {
      const res: any = await client.post(`/novel/batch-write/${encodeURIComponent(batchTask.task_id)}/cancel`);
      const task = res?.data ?? res;
      setBatchTask(task);
      message.info(task?.status === 'cancelling'
        ? '已请求取消，当前章写完后停止（已写章节保留）'
        : '连写任务已取消（已写章节保留）');
    } catch (err) {
      console.error('[AIWritingWorkbench] 取消连写失败:', err);
      message.error('取消失败，请稍后再试');
    }
  };

  const handleResumeBatchWrite = async () => {
    if (!batchTask?.task_id) return;
    setBatchSubmitting(true);
    try {
      const res: any = await client.post(`/novel/batch-write/${encodeURIComponent(batchTask.task_id)}/resume`);
      setBatchTask(res?.data ?? res);
      message.success(`已从第 ${batchTask.completed_chapters} 章断点继续连写`);
    } catch (err) {
      console.error('[AIWritingWorkbench] 继续连写失败:', err);
      message.error('继续连写失败，请稍后再试');
    } finally {
      setBatchSubmitting(false);
    }
  };

  const selectedCard = task?.cards.find(c => c.card_id === selectedId);

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        background: 'var(--ds-surface)',
        borderLeft: `1px solid ${theme.border}`,
        overflow: 'hidden',
      }}
    >
      {/* 动作栏（标题只留外层「AI 成文工作台 / 大纲管理」页签，这里不重复） */}
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        padding: '8px 12px', borderBottom: `1px solid ${theme.border}`, flexShrink: 0,
        background: 'var(--ds-bg-surface-elevated, var(--ds-surface))',
      }}>
        <Space size={8}>
          {policySummary.boundaryCount > 0 && (
            <Tooltip title={`AI 增强策略生效中：已锁 ${policySummary.lockedCount} 段文字，执行 ${policySummary.boundaryCount} 项创作边界。改策略去工具栏「工具 → 策略与洗稿」（唯一入口），这里只显示状态。`}>
              <Tag
                icon={<SafetyCertificateOutlined />}
                color="cyan"
                style={{ margin: 0, fontSize: 10 }}
              >
                策略生效({policySummary.boundaryCount})
              </Tag>
            </Tooltip>
          )}
          {task && (
            <Tag color="blue" style={{ margin: 0, fontSize: 10 }}>{task.task_id.slice(-6)}</Tag>
          )}
        </Space>
        <Space size={4}>
          <Tooltip title="连写多章自动驾驶：支持省钱模型切换、每章自动回写记忆与随时安全暂停">
            <Button
              size="small"
              data-testid="workbench-batch-write-btn"
              onClick={() => setBatchModalOpen(true)}
            >
              连写多章
            </Button>
          </Tooltip>
          <Select
            value={cardCount}
            onChange={setCardCount}
            disabled={generating}
            size="small"
            style={{ width: 70 }}
            options={[1, 2, 3, 4, 5].map(n => ({ value: n, label: `${n}卡` }))}
          />
        </Space>
      </div>

      {/* 剧情指导/大纲要点输入 */}
      <div style={{ padding: '6px 12px', borderBottom: `1px solid ${theme.border}`, background: theme.cardBg, flexShrink: 0 }}>
        <Input
          size="small"
          placeholder="剧情指导或大纲要求（选填，支持从大纲管理一键载入）..."
          value={instruction}
          onChange={e => setInstruction(e.target.value)}
          allowClear
          disabled={generating}
        />
      </div>

      {/* 操作栏 */}
      <div style={{ display: 'flex', gap: 6, padding: '8px 12px', borderBottom: `1px solid ${theme.border}`, flexShrink: 0, alignItems: 'center', flexWrap: 'wrap' }}>
        {generating ? (
          <Button size="small" danger type="primary" onClick={handleStopGenerate}>
            停止生成
          </Button>
        ) : (
          <>
            <Button size="small" type="primary" onClick={() => handleGenerate('SINGLE')}>
              直接成文
            </Button>
            <Button size="small" onClick={() => handleGenerate('CARD')}>
              抽卡成文
            </Button>
            <Tooltip title="选择 2~4 个不同模型，按相同大纲并发分屏写作，方便横向比稿">
              <Button
                size="small"
                type={multiModelOpen ? 'primary' : 'default'}
                ghost={multiModelOpen}
                icon={<AppstoreOutlined />}
                onClick={() => setMultiModelOpen((v) => !v)}
              >
                多模型同写
              </Button>
            </Tooltip>
          </>
        )}
      </div>

      {/* 多模型分屏同写选择器 */}
      {multiModelOpen && (
        <div
          style={{
            padding: '8px 12px',
            borderBottom: `1px solid ${theme.border}`,
            background: theme.cardBg,
            display: 'flex',
            flexDirection: 'column',
            gap: 6,
            flexShrink: 0,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <Text style={{ fontSize: 11, color: theme.textSecondary }}>
              选择参与分屏同写的模型（最多 4 个）
            </Text>
            <Button
              size="small"
              type="primary"
              icon={<ThunderboltOutlined />}
              disabled={generating || selectedModelIds.length === 0}
              onClick={() => handleGenerate('MULTI_MODEL')}
            >
              并发同写 ({selectedModelIds.length})
            </Button>
          </div>
          <Select
            mode="multiple"
            size="small"
            maxCount={4}
            style={{ width: '100%' }}
            placeholder="请选择要并排对比的模型..."
            value={selectedModelIds}
            onChange={handleSelectedModelsChange}
            disabled={generating}
            filterOption={pinyinFilterOption}
            options={availableModels.map((m) => ({
              value: m.id,
              label: `${m.name || m.model} (${m.provider})`,
            }))}
          />
          {availableModels.length < 2 && (
            <Text style={{ fontSize: 11, color: theme.textTertiary }}>
              当前仅启用 {availableModels.length} 个模型，可在左侧「模型与设置」中添加更多模型进行横向比稿。
            </Text>
          )}
        </div>
      )}

      {/* 卡片区 */}
      <div style={{ flex: 1, overflow: 'auto', padding: 10 }}>
        {!task && !generating && (
          <Empty description="还没有候选卡。写一句剧情指导（可空），点直接成文或抽卡成文" style={{ marginTop: 60 }}><Button type="primary" size="small" onClick={() => handleGenerate('CARD')}>抽卡成文</Button></Empty>
        )}
        {generating && !task && (
          <div style={{ textAlign: 'center', padding: '60px 0' }}>
            <Spin size="large" />
            <div style={{ marginTop: 12, color: theme.textSecondary, fontSize: 13 }}>
              正在生成候选卡…已等 {genElapsed} 秒（可点上方停止生成）
            </div>
          </div>
        )}
        {task && (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: task.generation_mode === 'MULTI_MODEL'
                ? `repeat(${Math.min(task.cards.length, 3)}, minmax(210px, 1fr))`
                : `repeat(${Math.min(task.cards.length, 3)}, 1fr)`,
              gap: 8,
            }}
          >
            {task.cards.map(card => (
              <CardCell
                key={card.card_id}
                card={card}
                theme={theme}
                isDark={isDark}
                onReroll={handleRerollOne}
                onLock={handleLock}
                onSelect={handleSelect}
                onRefineWithAssistant={handleRefineWithAssistant}
                onReviewCard={handleReviewCard}
                onExpand={setExpandedCard}
                isSelected={selectedId === card.card_id}
                isLocked={lockedIds.has(card.card_id)}
                isMultiModel={task.generation_mode === 'MULTI_MODEL'}
                isRerolling={rerolling.has(card.card_id)}
              />
            ))}
          </div>
        )}

        {/* 连续性与质检警告汇总 */}
        {task && task.cards.some(c => c.continuity.issues.length > 0) && (
          <Alert
            type="warning"
            showIcon
            style={{ marginTop: 10 }}
            message={<Text style={{ fontSize: 11 }}>连续性与质检提示</Text>}
            description={task.cards.filter(c => c.continuity.issues.length > 0).map(c => (
              <div key={c.card_id} style={{ fontSize: 10, color: theme.textSecondary, marginBottom: 2 }}>
                <Text strong style={{ color: CONTINUITY_COLOR[c.continuity.status] }}>{c.card_letter}:</Text>
                {' '}
                {c.continuity.issues.join('；')}
              </div>
            ))}
          />
        )}
      </div>

      {/* 底部：已选卡 + Commit 状态 */}
      {selectedCard && (
        <div style={{
          padding: '8px 12px', borderTop: `1px solid ${theme.border}`, flexShrink: 0,
          background: 'var(--ds-bg-surface-elevated, var(--ds-surface))',
        }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <Text style={{ fontSize: 11, color: theme.textSecondary }}>
              已选 <Text strong style={{ color: theme.accent }}>{selectedCard.card_letter}</Text> 卡
              · {selectedCard.direction}
              · {selectedCard.word_count} 字
              {selectedCard.risk_level !== 'LOW_RISK' && (
                <Tag color={RISK_COLOR[selectedCard.risk_level]} style={{ marginLeft: 6, margin: 0 }}>{RISK_LABEL[selectedCard.risk_level]}</Tag>
              )}
            </Text>
            {lastCommit && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <Text style={{ fontSize: 10, color: lastCommit.atomic_commit ? 'var(--ds-status-success-fg)' : 'var(--ds-status-warning-fg)' }}>
                  {lastCommit.atomic_commit
                    ? `✅ 已提交写入正文（${lastCommit.transitions_confirmed} 条状态确认）`
                    : `⚠ ${lastCommit.compatibility}${lastCommit.warnings?.length ? '：' + lastCommit.warnings[0] : ''}`}
                </Text>
                {lastCommit.atomic_commit && (
                  <Button
                    size="small"
                    type="link"
                    icon={<AuditOutlined />}
                    style={{ fontSize: 11, padding: 0, height: 'auto' }}
                    onClick={() => handleReviewCard(selectedCard)}
                  >
                    发起去AI味复审
                  </Button>
                )}
              </div>
            )}
          </div>
          <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
            <Button
              size="small" type="primary" onClick={() => handleCommit(selectedCard)}
              loading={committing} disabled={committing}
            >
              {committing ? '提交中…' : '采纳写入正文'}
            </Button>
            <Button
              size="small"
              icon={<ThunderboltOutlined />}
              loading={revising}
              disabled={revising}
              onClick={() => selectedCard && handleRunRevision(selectedCard)}
            >
              管线改写
            </Button>
            <Button size="small" icon={<RobotOutlined />} onClick={() => handleRefineWithAssistant(selectedCard)}>
              交由助手精修
            </Button>
            <Button size="small" onClick={() => setSelectedId(null)}>取消</Button>
          </div>
        </div>
      )}

      {/* 全文预览弹窗 */}
      <Modal
        title={expandedCard ? `候选 ${expandedCard.card_letter} · ${expandedCard.model_label || expandedCard.model}（${expandedCard.word_count} 字）` : ''}
        open={Boolean(expandedCard)}
        onCancel={() => setExpandedCard(null)}
        width={panelWidth(680)}
        footer={expandedCard ? [
          <Button
            key="copy"
            icon={<CopyOutlined />}
            onClick={async () => {
              if (await writeClipboardText(expandedCard.content)) message.success('已复制正文');
              else message.error('复制失败，请手动选中正文复制');
            }}
          >
            复制正文
          </Button>,
          <Button
            key="adopt"
            type="primary"
            icon={<TrophyOutlined />}
            onClick={() => {
              const target = expandedCard;
              setExpandedCard(null);
              handleCommit(target);
            }}
          >
            采纳写入正文
          </Button>,
          <Button key="close" onClick={() => setExpandedCard(null)}>
            关闭
          </Button>,
        ] : null}
      >
        {expandedCard && (
          <div style={{ maxHeight: '60vh', overflowY: 'auto', whiteSpace: 'pre-wrap', lineHeight: 1.9, fontSize: 14, color: 'var(--ds-text-primary)' }}>
            {expandedCard.content}
          </div>
        )}
      </Modal>

      {/* 审稿报告弹窗 */}
      <Modal
        title={cardReviewModal.title}
        open={cardReviewModal.open}
        onCancel={() => setCardReviewModal(prev => ({ ...prev, open: false }))}
        footer={[
          <Button key="copy" icon={<CopyOutlined />} onClick={async () => {
            if (await writeClipboardText(cardReviewModal.report)) message.success('已复制审查报告');
            else message.error('复制失败，请手动选中报告文本复制');
          }}>
            复制报告
          </Button>,
          <Button
            key="revision"
            type="primary"
            icon={<ThunderboltOutlined />}
            loading={revising}
            disabled={cardReviewModal.loading || !reviewingCard}
            onClick={() => reviewingCard && handleRunRevision(reviewingCard, cardReviewModal.report)}
          >
            执行自动改写
          </Button>,
          <Button key="assistant" icon={<RobotOutlined />} onClick={async () => {
            const p = `请根据以下审查报告对该候选卡片段进行修改优化：\n\n${cardReviewModal.report}`;
            if (!(await writeClipboardText(p))) {
              message.error('复制失败，未打开 AI 助手——请手动选中报告文本复制');
              return;
            }
            useGlobalAIAssistantStore.getState().setOpen(true);
            setCardReviewModal(prev => ({ ...prev, open: false }));
            message.success('已复制修改指令并展开 AI 助手');
          }}>
            带入 AI 助手修改
          </Button>,
          <Button key="close" onClick={() => setCardReviewModal(prev => ({ ...prev, open: false }))}>
            关闭
          </Button>,
        ]}
        width={panelWidth(680)}
      >
        {cardReviewModal.loading ? (
          <div style={{ textAlign: 'center', padding: '30px 0' }}>
            <Spin size="large" />
            <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
              正在进行去AI味深度审查与毒点扫描...
            </div>
          </div>
        ) : (
          <div>
            {cardReviewModal.scoreNote && (
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8, lineHeight: 1.6 }}>
                {cardReviewModal.scoreNote}
              </div>
            )}
            <div style={{ maxHeight: 420, overflow: 'auto', whiteSpace: 'pre-wrap', lineHeight: 1.8, fontSize: 13 }}>
              {cardReviewModal.report}
            </div>
          </div>
        )}
      </Modal>
      {/* Phase 4.1: 连写多章自动驾驶弹窗 */}
      <Modal
        open={batchModalOpen}
        title="连写多章自动驾驶"
        onCancel={() => setBatchModalOpen(false)}
        footer={[
          batchTask && ['running', 'pausing'].includes(batchTask.status) ? (
            <Button key="pause" danger onClick={() => void handlePauseBatchWrite()}>
              安全暂停
            </Button>
          ) : batchTask?.can_resume ? (
            <Button
              key="resume"
              type="primary"
              loading={batchSubmitting}
              onClick={() => void handleResumeBatchWrite()}
            >
              继续连写
            </Button>
          ) : (
            <Button
              key="start"
              type="primary"
              loading={batchSubmitting}
              onClick={() => void handleStartBatchWrite()}
            >
              开始连写
            </Button>
          ),
          batchTask && ['running', 'pausing', 'paused', 'interrupted', 'failed'].includes(batchTask.status) ? (
            <Button key="cancel" danger onClick={() => void handleCancelBatchWrite()}>
              取消任务
            </Button>
          ) : null,
          <Button key="close" onClick={() => setBatchModalOpen(false)}>
            关闭
          </Button>,
        ]}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, paddingTop: 4 }}>
          <div>
            <div style={{ fontSize: 12.5, marginBottom: 6 }}>连写章数：</div>
            <Space wrap size={8}>
              <Radio.Group
                size="small"
                optionType="button"
                buttonStyle="solid"
                value={[1, 3, 5].includes(batchCount) ? batchCount : -1}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  if (v > 0) setBatchCount(v);
                }}
                options={[
                  { label: '1 章', value: 1 },
                  { label: '3 章', value: 3 },
                  { label: '5 章（上限）', value: 5 },
                ]}
              />
              <InputNumber
                size="small"
                min={1}
                max={5}
                value={batchCount}
                onChange={(v) => setBatchCount(Math.min(5, Math.max(1, Number(v) || 3)))}
                style={{ width: 76 }}
              />
            </Space>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 12.5 }}>单章目标字数：</span>
            <InputNumber
              size="small"
              min={500}
              max={8000}
              step={200}
              value={batchTargetWords}
              onChange={(v) => setBatchTargetWords(Number(v) || 2200)}
              style={{ width: 96 }}
            />
            <span style={{ fontSize: 12, color: theme.textTertiary }}>字</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '8px 10px', borderRadius: 6, border: `1px solid ${theme.border}` }}>
            <div>
              <div style={{ fontSize: 12.5, fontWeight: 500 }}>省钱模式（黄金前三章旗舰 / 第 4 章起切快模型）</div>
              <div style={{ fontSize: 11.5, color: theme.textTertiary }}>每写完 1 章自动提炼滚动记忆并注入下一章</div>
            </div>
            <Switch checked={batchFlagshipFirst3} onChange={setBatchFlagshipFirst3} />
          </div>

          {batchTask && (
            <div style={{ padding: '10px 12px', borderRadius: 8, border: `1px solid ${theme.border}`, background: 'var(--ds-surface-elevated)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6, fontSize: 12.5 }}>
                <span>达标进度：{batchTask.completed_chapters} / {batchTask.total_chapters} 章{batchTask.degraded_count ? `（降级 ${batchTask.degraded_count} 项，不计完成）` : ''}</span>
                <Tag color={batchTask.status === 'completed' ? 'success' : batchTask.status === 'failed' ? 'error' : ['interrupted', 'degraded'].includes(batchTask.status) ? 'warning' : 'processing'} style={{ marginInlineEnd: 0 }}>
                  {{ running: '运行中', pausing: '暂停中', paused: '已暂停', completed: '已完成', degraded: '未达标（降级）', failed: '失败', interrupted: '已中断', cancelling: '取消中（当前章写完停）', cancelled: '已取消' }[batchTask.status as string] || batchTask.status}
                </Tag>
              </div>
              <Progress
                percent={Math.round((batchTask.completed_chapters / Math.max(1, batchTask.total_chapters)) * 100)}
                size="small"
              />
              {batchTask.status === 'degraded' && (
                <div style={{ marginTop: 8, fontSize: 11.5, color: 'var(--ds-status-warning-fg)', lineHeight: 1.6 }}>
                  本次连写未达标，降级章节已落库为草稿供人工修改，不计入完成：
                  {(batchTask.quality_issues || []).map((q: any, i: number) => (
                    <div key={i}>{q.chapter_no ? `第 ${q.chapter_no} 章：` : ''}{(q.issues || []).map((x: any) => x.message).join('；')}</div>
                  ))}
                  {!batchTask.quality_issues?.length && batchTask.degraded_reason ? <div>{batchTask.degraded_reason}</div> : null}
                </div>
              )}
              {batchTask.memory_count > 0 && (
                <div style={{ marginTop: 8, fontSize: 11.5, color: theme.textSecondary, lineHeight: 1.6 }}>
                  已积累 <b>{batchTask.memory_count}</b> 章 AI 摘要与人物/伏笔追踪
                  {batchTask.last_summary ? <div style={{ marginTop: 3 }}>最近摘要：{batchTask.last_summary}</div> : null}
                </div>
              )}
              {Array.isArray(batchTask.logs) && batchTask.logs.length > 0 && (
                <div style={{ marginTop: 8, maxHeight: 120, overflow: 'auto', fontSize: 11.5, color: theme.textSecondary, lineHeight: 1.6 }}>
                  {batchTask.logs.slice(-6).map((ln: string, i: number) => (
                    <div key={i}>{ln}</div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </Modal>
    </div>
  );
}
