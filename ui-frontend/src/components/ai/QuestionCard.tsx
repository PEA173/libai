/**
 * 助手主动提问卡片（分步 + 键盘导航 + 无字数上限「其他」+ 末尾独立自由填写步）。
 *
 * 交互设计：
 * - 无论 AI 提出几个问题，末尾始终额外追加 1 步独立的「其他」自由填写页，
 *   允许用户跳过前面所有选项直接自由表达；
 * - 每个问题内也自带「其他」输入框，且所有「其他」输入均不设字数上限；
 * - 支持键盘 ↑/↓ 切换选项、Enter 确认/下一步、Esc 取消。
 */
import React, { useMemo, useRef, useState } from 'react';

import { Icon } from '../../design-system/icons';
import type { ChatUserQuestion, ChatUserQuestionOption } from '../../api/ai';

export interface QuestionCardProps {
  questions: ChatUserQuestion[];
  /** 旧通道：文本会作为下一条用户消息发出 */
  onAnswer: (text: string) => void;
  /**
   * 阻塞式提问的结构化回答：按 {id, selected, custom?} 一批提交。
   */
  onSubmit?: (answers: Array<{ id: string; selected: string[]; custom?: string }>, text: string) => void;
  /** 可选：取消回调 */
  onCancel?: () => void;
  disabled?: boolean;
}

const OPTION_LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';

function normalizeOptions(raw: ChatUserQuestion['options']): ChatUserQuestionOption[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((o) => (typeof o === 'string' ? { label: o } : o));
}

export const QuestionCard: React.FC<QuestionCardProps> = ({
  questions,
  onAnswer,
  onSubmit,
  onCancel,
  disabled = false,
}) => {
  const [step, setStep] = useState(0);
  const [dismissed, setDismissed] = useState(false);
  /** 卡片收起/展开：收起后只留问题标题栏，避免长选项把对话区挤没 */
  const [collapsed, setCollapsed] = useState(false);
  /** 每个问题已选中的选项 label 列表 */
  const [selectedMap, setSelectedMap] = useState<Record<string, string[]>>({});
  /** 每个问题内嵌「其他」输入框文本（无字数上限） */
  const [inlineOtherMap, setInlineOtherMap] = useState<Record<string, string>>({});
  /** 末尾额外独立「其他」步骤文本（无字数上限） */
  const [standaloneOther, setStandaloneOther] = useState('');
  /** 当前步骤键盘高亮的选项索引（0..options.length-1） */
  const [focusIdx, setFocusIdx] = useState(0);

  const inlineOtherInputRef = useRef<HTMLInputElement | null>(null);
  const standaloneTextareaRef = useRef<HTMLTextAreaElement | null>(null);

  const safeQuestions = useMemo(() => (Array.isArray(questions) ? questions : []), [questions]);
  // 无论 AI 提出几个问题，末尾始终额外增加 1 个独立「其他」自由填写步
  const totalSteps = safeQuestions.length + 1;
  const isStandaloneOtherStep = step >= safeQuestions.length;
  const currentQuestion = !isStandaloneOtherStep ? safeQuestions[step] : null;
  const currentOptions = currentQuestion ? normalizeOptions(currentQuestion.options) : [];

  if (safeQuestions.length === 0 || dismissed) return null;

  const currentSelected = currentQuestion ? selectedMap[currentQuestion.id] || [] : [];
  const currentInlineOther = currentQuestion ? inlineOtherMap[currentQuestion.id] || '' : '';

  const hasAnyAnswer =
    standaloneOther.trim().length > 0 ||
    safeQuestions.some(
      (q) => (selectedMap[q.id]?.length ?? 0) > 0 || (inlineOtherMap[q.id]?.trim().length ?? 0) > 0,
    );

  const goToStep = (nextStep: number) => {
    const clamped = Math.max(0, Math.min(totalSteps - 1, nextStep));
    setStep(clamped);
    setFocusIdx(0);
    if (clamped >= safeQuestions.length) {
      setTimeout(() => standaloneTextareaRef.current?.focus(), 0);
    }
  };

  const commitAll = (
    overrideSelected?: Record<string, string[]>,
    overrideInlineOther?: Record<string, string>,
    overrideStandalone?: string,
  ) => {
    if (disabled) return;
    const selMap = overrideSelected ?? selectedMap;
    const othMap = overrideInlineOther ?? inlineOtherMap;
    const extraText = (overrideStandalone ?? standaloneOther).trim();

    const batch = safeQuestions.map((q) => {
      const picked = selMap[q.id] || [];
      const inlineCustom = (othMap[q.id] || '').trim();
      const combinedCustom = [inlineCustom, picked.length === 0 && !inlineCustom ? extraText : '']
        .filter(Boolean)
        .join('\n');
      return {
        id: q.id,
        selected: picked,
        ...(combinedCustom ? { custom: combinedCustom } : {}),
      };
    });

    const parts: string[] = [];
    for (const q of safeQuestions) {
      const picked = selMap[q.id] || [];
      const inlineCustom = (othMap[q.id] || '').trim();
      if (picked.length > 0 || inlineCustom) {
        const seg = [picked.join('、'), inlineCustom].filter(Boolean).join('（') + (picked.length > 0 && inlineCustom ? '）' : '');
        parts.push(safeQuestions.length > 1 ? `${q.header || q.question}：${seg}` : seg);
      }
    }
    if (extraText) {
      parts.push(parts.length > 0 ? `其他补充：${extraText}` : extraText);
    }

    const finalText = parts.join('；').trim();
    if (!finalText) return;

    if (onSubmit) {
      onSubmit(batch, finalText);
    } else {
      onAnswer(finalText);
    }
  };

  const handleOptionClick = (optLabel: string) => {
    if (disabled || !currentQuestion) return;
    if (currentQuestion.multi_select) {
      setSelectedMap((prev) => {
        const cur = prev[currentQuestion.id] || [];
        const next = cur.includes(optLabel) ? cur.filter((x) => x !== optLabel) : [...cur, optLabel];
        return { ...prev, [currentQuestion.id]: next };
      });
      return;
    }
    setSelectedMap((prev) => ({ ...prev, [currentQuestion.id]: [optLabel] }));
  };

  const handlePrimaryAction = () => {
    if (disabled) return;
    if (!isStandaloneOtherStep) {
      // 如果当前问题未选也没填，且键盘高亮在某个选项上，不强行代选；直接允许进入下一步
      goToStep(step + 1);
      return;
    }
    commitAll();
  };

  const handleCancel = () => {
    if (disabled) return;
    setDismissed(true);
    onCancel?.();
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (disabled) return;
    const targetTag = (e.target as HTMLElement | null)?.tagName;
    const isTextarea = targetTag === 'TEXTAREA';
    const isInput = targetTag === 'INPUT';

    if (e.key === 'Escape') {
      e.preventDefault();
      handleCancel();
      return;
    }

    if (!isStandaloneOtherStep && !isInput && !isTextarea) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (focusIdx < currentOptions.length - 1) {
          setFocusIdx(focusIdx + 1);
        } else {
          inlineOtherInputRef.current?.focus();
        }
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setFocusIdx((prev) => Math.max(0, prev - 1));
        return;
      }
      if (e.key === 'Enter') {
        e.preventDefault();
        const opt = currentOptions[focusIdx];
        if (opt && currentQuestion) {
          if (currentQuestion.multi_select) {
            handleOptionClick(opt.label);
          } else {
            const nextSel = { ...selectedMap, [currentQuestion.id]: [opt.label] };
            setSelectedMap(nextSel);
            goToStep(step + 1);
          }
        } else {
          goToStep(step + 1);
        }
        return;
      }
    }

    if (isInput && e.key === 'Enter') {
      e.preventDefault();
      goToStep(step + 1);
      return;
    }

    if (isTextarea && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      commitAll();
    }
  };

  return (
    <div
      tabIndex={0}
      onKeyDown={handleKeyDown}
      role="region"
      aria-label="向用户提问"
      style={{
        marginTop: 10,
        padding: '14px 16px 12px',
        borderRadius: 12,
        background: 'var(--ds-surface-elevated)',
        border: '1px solid var(--ds-border)',
        boxShadow: 'var(--ds-shadow-sm)',
        outline: 'none',
      }}
    >
      {/* 顶栏：问题标题 + 步骤翻页 (1 of N) + 关闭 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: 10,
          marginBottom: collapsed ? 0 : 12,
        }}
      >
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
            <Icon name="help" size={13} style={{ color: 'var(--ds-accent)', flexShrink: 0 }} />
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', fontWeight: 500 }}>
              {isStandaloneOtherStep ? '自由补充' : currentQuestion?.header || '需要你确认一下'}
            </span>
            {!isStandaloneOtherStep && currentQuestion?.multi_select && (
              <span
                style={{
                  fontSize: 10.5,
                  padding: '1px 6px',
                  borderRadius: 999,
                  background: 'var(--ds-accent-soft)',
                  color: 'var(--ds-accent)',
                }}
              >
                可多选
              </span>
            )}
          </div>
          <div style={{ fontSize: 13.5, fontWeight: 600, lineHeight: 1.5, color: 'var(--ds-text-primary)' }}>
            {isStandaloneOtherStep
              ? '其他（可以直接在这里写，无需做选择）'
              : currentQuestion?.question}
          </div>
        </div>

        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
          <button
            type="button"
            disabled={disabled || step <= 0}
            aria-label="上一个问题"
            onClick={() => goToStep(step - 1)}
            style={{
              width: 24,
              height: 24,
              borderRadius: 6,
              border: 'none',
              background: 'transparent',
              color: step <= 0 ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)',
              cursor: disabled || step <= 0 ? 'not-allowed' : 'pointer',
              opacity: step <= 0 ? 0.45 : 1,
              display: collapsed ? 'none' : 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            ∧
          </button>
          <span
            data-testid="question-step-indicator"
            style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', fontVariantNumeric: 'tabular-nums', minWidth: 42, textAlign: 'center' }}
          >
            {step + 1} of {totalSteps}
          </span>
          <button
            type="button"
            disabled={disabled || step >= totalSteps - 1}
            aria-label="下一个问题"
            onClick={() => goToStep(step + 1)}
            style={{
              width: 24,
              height: 24,
              borderRadius: 6,
              border: 'none',
              background: 'transparent',
              color: step >= totalSteps - 1 ? 'var(--ds-text-tertiary)' : 'var(--ds-text-secondary)',
              cursor: disabled || step >= totalSteps - 1 ? 'not-allowed' : 'pointer',
              opacity: step >= totalSteps - 1 ? 0.45 : 1,
              display: collapsed ? 'none' : 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            ∨
          </button>
          <button
            type="button"
            aria-label={collapsed ? '展开提问卡片' : '收起提问卡片'}
            aria-expanded={!collapsed}
            title={collapsed ? '展开' : '收起'}
            onClick={() => setCollapsed((v) => !v)}
            style={{
              width: 24,
              height: 24,
              borderRadius: 6,
              border: 'none',
              background: 'transparent',
              color: 'var(--ds-text-secondary)',
              cursor: 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 12,
            }}
          >
            {collapsed ? '▸' : '▾'}
          </button>
          <button
            type="button"
            disabled={disabled}
            aria-label="关闭提问"
            onClick={handleCancel}
            style={{
              width: 24,
              height: 24,
              borderRadius: 6,
              border: 'none',
              background: 'transparent',
              color: 'var(--ds-text-tertiary)',
              cursor: disabled ? 'not-allowed' : 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              marginLeft: 2,
            }}
          >
            ×
          </button>
        </div>
      </div>

      {/* 主体：问题选项 + 内嵌「其他」 或 末尾独立「其他」（收起时整块隐藏） */}
      {!collapsed && (
      <>
      {!isStandaloneOtherStep && currentQuestion ? (
        <div>
          {currentQuestion.detail && (
            <pre
              style={{
                margin: '0 0 10px',
                maxHeight: 220,
                overflow: 'auto',
                padding: 8,
                borderRadius: 8,
                background: 'var(--ds-canvas)',
                border: '1px solid var(--ds-border)',
                fontSize: 11.5,
                lineHeight: 1.55,
                whiteSpace: 'pre-wrap',
              }}
            >
              {currentQuestion.detail}
            </pre>
          )}

          {currentOptions.length > 0 && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {currentOptions.map((opt, idx) => {
                const letter = OPTION_LETTERS[idx] || String(idx + 1);
                const selected = currentSelected.includes(opt.label);
                const focused = focusIdx === idx;
                const recommended = /\(Recommended\)|（推荐）|\(推荐\)/i.test(opt.label);
                const displayLabel = opt.label.replace(/\s*[（(](Recommended|推荐)[）)]\s*/i, '').trim();
                return (
                  <button
                    key={`${currentQuestion.id}-${opt.label}-${idx}`}
                    type="button"
                    disabled={disabled}
                    aria-pressed={selected}
                    onMouseEnter={() => setFocusIdx(idx)}
                    onClick={() => handleOptionClick(opt.label)}
                    title={opt.description ? `${displayLabel}：${opt.description}` : displayLabel}
                    style={{
                      width: '100%',
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 10,
                      textAlign: 'left',
                      padding: '10px 12px',
                      borderRadius: 10,
                      fontSize: 13,
                      cursor: disabled ? 'not-allowed' : 'pointer',
                      background: selected
                        ? 'var(--ds-accent-soft)'
                        : focused
                          ? 'var(--ds-surface-hover)'
                          : 'var(--ds-surface)',
                      border: `1px solid ${selected ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                      boxShadow: selected ? '0 0 0 1px var(--ds-accent) inset' : 'none',
                      color: 'var(--ds-text-primary)',
                      opacity: disabled ? 0.6 : 1,
                      transition: 'background 0.12s ease, border-color 0.12s ease',
                    }}
                  >
                    <span
                      style={{
                        width: 22,
                        height: 22,
                        borderRadius: '50%',
                        display: 'inline-flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        fontWeight: 700,
                        fontSize: 12,
                        flexShrink: 0,
                        marginTop: 1,
                        background: selected ? 'var(--ds-accent)' : 'var(--ds-surface-hover)',
                        color: selected ? 'var(--ds-text-inverse)' : 'var(--ds-text-secondary)',
                        border: `1px solid ${selected ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                      }}
                    >
                      {selected ? '✓' : letter}
                    </span>
                    <span style={{ minWidth: 0, flex: 1 }}>
                      <span style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        <span style={{ fontWeight: 600, lineHeight: 1.45, color: 'var(--ds-text-primary)' }}>
                          {displayLabel}
                        </span>
                        {recommended && (
                          <span
                            style={{
                              fontSize: 10.5,
                              fontWeight: 600,
                              padding: '1px 7px',
                              borderRadius: 999,
                              background: 'var(--ds-accent)',
                              color: 'var(--ds-text-inverse)',
                              flexShrink: 0,
                            }}
                          >
                            推荐
                          </span>
                        )}
                      </span>
                      {opt.description && (
                        <span
                          style={{
                            display: 'block',
                            marginTop: 3,
                            fontSize: 12,
                            lineHeight: 1.6,
                            color: 'var(--ds-text-secondary)',
                            overflowWrap: 'anywhere',
                            whiteSpace: 'normal',
                          }}
                        >
                          {opt.description}
                        </span>
                      )}
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {/* 当前问题内嵌「其他」输入框（不设字数上限） */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              marginTop: 6,
              padding: '8px 12px',
              borderRadius: 10,
              border: '1px dashed var(--ds-border)',
              background: 'var(--ds-surface)',
            }}
          >
            <span style={{ fontSize: 12.5, fontWeight: 500, color: 'var(--ds-text-secondary)', flexShrink: 0 }}>
              其他
            </span>
            <input
              ref={inlineOtherInputRef}
              type="text"
              disabled={disabled}
              value={currentInlineOther}
              onChange={(e) => {
                const val = e.target.value;
                setInlineOtherMap((prev) => ({ ...prev, [currentQuestion.id]: val }));
              }}
              placeholder="请输入（不限字数）"
              aria-label={`问题 ${step + 1} 的其他输入`}
              style={{
                flex: 1,
                minWidth: 0,
                border: 'none',
                borderBottom: 'none',
                background: 'transparent',
                color: 'var(--ds-text-primary)',
                fontSize: 12.5,
                padding: '4px 2px',
                outline: 'none',
              }}
            />
          </div>
        </div>
      ) : (
        /* 末尾额外独立的「其他」自由填写步骤（不设字数上限） */
        <div>
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
            如果前面的提问都不符合你的想法，可以直接在这里自由说明（不限字数，无需选择任何选项）。
          </div>
          <textarea
            ref={standaloneTextareaRef}
            disabled={disabled}
            rows={4}
            value={standaloneOther}
            onChange={(e) => setStandaloneOther(e.target.value)}
            placeholder="请输入你的想法或补充要求（不限字数，Ctrl+Enter 可直接提交）..."
            aria-label="其他自由输入"
            style={{
              width: '100%',
              boxSizing: 'border-box',
              resize: 'vertical',
              minHeight: 88,
              padding: '8px 10px',
              borderRadius: 8,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-canvas)',
              color: 'var(--ds-text-primary)',
              fontSize: 13,
              lineHeight: 1.6,
              outline: 'none',
              fontFamily: 'inherit',
            }}
          />
        </div>
      )}

      {/* 底部操作栏：直达「其他」 + 取消 ESC + 下一步 / 提交 ↵ */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          marginTop: 12,
          paddingTop: 10,
          borderTop: '1px solid var(--ds-separator)',
        }}
      >
        <div>
          {!isStandaloneOtherStep && (
            <button
              type="button"
              disabled={disabled}
              onClick={() => goToStep(safeQuestions.length)}
              style={{
                border: 'none',
                background: 'transparent',
                color: 'var(--ds-text-secondary)',
                fontSize: 12,
                cursor: disabled ? 'not-allowed' : 'pointer',
                padding: '2px 4px',
              }}
            >
              都不合适？直接写「其他」→
            </button>
          )}
        </div>

        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          <button
            type="button"
            disabled={disabled}
            onClick={handleCancel}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '5px 12px',
              borderRadius: 8,
              fontSize: 12.5,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)',
              color: 'var(--ds-text-secondary)',
              cursor: disabled ? 'not-allowed' : 'pointer',
            }}
          >
            <span>取消</span>
            <kbd style={{ fontSize: 10, opacity: 0.7 }}>ESC</kbd>
          </button>

          {!isStandaloneOtherStep ? (
            <button
              type="button"
              disabled={disabled}
              onClick={handlePrimaryAction}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                padding: '5px 14px',
                borderRadius: 8,
                fontSize: 12.5,
                fontWeight: 500,
                border: 'none',
                background: 'var(--ds-interactive-bg)',
                color: 'var(--ds-text-inverse)',
                cursor: disabled ? 'not-allowed' : 'pointer',
                opacity: disabled ? 0.6 : 1,
              }}
            >
              <span>下一步</span>
              <span style={{ fontSize: 11 }}>↵</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={disabled || !hasAnyAnswer}
              onClick={() => commitAll()}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
                padding: '5px 14px',
                borderRadius: 8,
                fontSize: 12.5,
                fontWeight: 500,
                border: 'none',
                background: hasAnyAnswer ? 'var(--ds-interactive-bg)' : 'var(--ds-surface-hover)',
                color: hasAnyAnswer ? 'var(--ds-interactive-fg)' : 'var(--ds-text-tertiary)',
                cursor: disabled || !hasAnyAnswer ? 'not-allowed' : 'pointer',
                opacity: disabled ? 0.6 : 1,
              }}
            >
              <span>提交</span>
              <span style={{ fontSize: 11 }}>↵</span>
            </button>
          )}
        </div>
      </div>
      </>
      )}
    </div>
  );
};

export default QuestionCard;
