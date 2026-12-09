import React from 'react';
import { createPortal } from 'react-dom';
import { DS_Z } from '@/design-system/tokens/layers';
import { ProviderAvatar } from '@/components/ProviderAvatar';
import type { GroupModelOption, GroupCollaborationMode } from '@/api/ai';

export interface GroupModelSelectorModalProps {
  open: boolean;
  isGroupMode?: boolean;
  models: Array<{ id: string; provider?: string; name?: string; model?: string }>;
  selectedGroupModels: GroupModelOption[];
  groupRounds: number;
  /** 批次 F：协作模式。auto=按任务结构自动选择。 */
  groupMode?: GroupCollaborationMode;
  /** 混合模式评审模型 id（空=默认第一个模型）。 */
  groupReviewerModelId?: string;
  accent: string;
  textSecondary: string;
  onClose: () => void;
  onExitGroupChat?: () => void;
  onSelectGroupRounds: (rounds: number) => void;
  onSelectGroupMode?: (mode: GroupCollaborationMode) => void;
  onSelectReviewerModel?: (modelId: string) => void;
  onToggleModel: (model: { id: string; provider?: string; name?: string; model?: string }) => void;
  onConfirmGroupChat: () => void;
}

export const GroupModelSelectorModal: React.FC<GroupModelSelectorModalProps> = ({
  open,
  isGroupMode = false,
  models,
  selectedGroupModels,
  groupRounds,
  groupMode = 'auto',
  groupReviewerModelId = '',
  accent,
  textSecondary,
  onClose,
  onExitGroupChat,
  onSelectGroupRounds,
  onSelectGroupMode,
  onSelectReviewerModel,
  onToggleModel,
  onConfirmGroupChat,
}) => {
  // 评审模型只在 auto/hybrid 生效；其余模式仍显示（置灰），避免用户误以为没有该设置。
  const reviewerEnabled = groupMode === 'hybrid' || groupMode === 'auto';
  if (!open) return null;

  return createPortal(
    <div
      className="ai-slash-menu-portal"
      style={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        background: 'var(--ds-bg-scrim)',
        zIndex: DS_Z.topmost,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        style={{
          width: 460,
          maxWidth: '90vw',
          maxHeight: '70vh',
          overflow: 'auto',
          background: 'var(--ds-surface)',
          borderRadius: 12,
          padding: 20,
          boxShadow: 'var(--ds-shadow-lg)',
        }}
      >
        <div style={{ fontSize: 16, fontWeight: 700, marginBottom: 4, color: 'var(--ds-text-primary)' }}>
          🔥 多模型群聊
        </div>
        <div style={{ fontSize: 12, color: textSecondary, marginBottom: 16 }}>
          {groupMode === 'auto'
            ? '自动：按任务结构选择——有前后依赖走串行接力，可独立多视角走并行，需要结论/评审走混合（并行征询→评审聚合）'
            : groupMode === 'parallel'
              ? '并行：同一轮云端模型同时作答（同轮互不可见，下一轮才互相可见）；含本地模型时自动按顺序执行'
              : groupMode === 'hybrid'
                ? '混合：先并行征询各模型，再由评审模型汇总共识、分歧与结论；每轮多 1 次调用'
                : '串行接力：后一个模型能看到前面所有模型的发言'}
        </div>

        {/* 轮次设置 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 16 }}>
          <span style={{ fontSize: 13, color: textSecondary }}>讨论轮次：</span>
          {[1, 2, 3].map((r) => (
            <button
              key={r}
              onClick={() => onSelectGroupRounds(r)}
              style={{
                padding: '4px 12px',
                borderRadius: 6,
                fontSize: 12,
                fontWeight: 600,
                cursor: 'pointer',
                border: 'none',
                background: groupRounds === r ? accent : 'var(--ds-surface-hover)',
                color: groupRounds === r ? 'var(--ds-text-inverse)' : textSecondary,
              }}
            >
              {r} 轮
            </button>
          ))}
          <span style={{ fontSize: 11, color: textSecondary, marginLeft: 4 }}>
            ({selectedGroupModels.length * groupRounds} 次调用)
          </span>
        </div>

        {/* 协作模式（批次 F）：自动 / 并行 / 串行 / 混合 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 16, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 13, color: textSecondary }}>协作模式：</span>
          {([
            { key: 'auto', label: '自动（推荐）' },
            { key: 'parallel', label: '并行' },
            { key: 'serial', label: '串行接力' },
            { key: 'hybrid', label: '混合评审' },
          ] as const).map((item) => (
            <button
              key={item.key}
              type="button"
              data-testid={`group-chat-mode-${item.key}`}
              onClick={() => onSelectGroupMode?.(item.key)}
              style={{
                padding: '4px 12px',
                borderRadius: 6,
                fontSize: 12,
                fontWeight: 600,
                cursor: 'pointer',
                border: 'none',
                background: groupMode === item.key ? accent : 'var(--ds-surface-hover)',
                color: groupMode === item.key ? 'var(--ds-text-inverse)' : textSecondary,
              }}
            >
              {item.label}
            </button>
          ))}
        </div>

        {/* 评审模型（仅自动/混合生效；其余模式置灰但保持可见） */}
        <div
          style={{
            display: 'flex', alignItems: 'center', gap: 8, marginBottom: 16,
            opacity: reviewerEnabled ? 1 : 0.55,
          }}
        >
          <span style={{ fontSize: 13, color: textSecondary }}>评审模型：</span>
          <select
            data-testid="group-chat-reviewer-select"
            disabled={!reviewerEnabled}
            value={
              selectedGroupModels.some((sm) => sm.id === groupReviewerModelId)
                ? groupReviewerModelId
                : ''
            }
            onChange={(e) => onSelectReviewerModel?.(e.target.value)}
            style={{
              flex: 1,
              padding: '6px 10px',
              borderRadius: 6,
              fontSize: 12,
              color: 'var(--ds-text-primary)',
              background: 'var(--ds-surface-hover)',
              border: '1px solid var(--ds-border)',
            }}
          >
            <option value="">默认（第一个模型）</option>
            {selectedGroupModels.map((sm) => (
              <option key={sm.id} value={sm.id}>
                {sm.name || sm.modelId || sm.id}
              </option>
            ))}
          </select>
          {!reviewerEnabled && (
            <span style={{ fontSize: 11, color: textSecondary }}>仅自动 / 混合模式使用</span>
          )}
        </div>

        {/* 模型列表 */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 16 }}>
          {models.map((m) => {
            const isSelected = selectedGroupModels.some((sm) => sm.id === m.id);
            const isLocal = m.provider === 'ollama';
            return (
              <div
                key={m.id}
                onClick={() => onToggleModel(m)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '10px 12px',
                  borderRadius: 8,
                  cursor: 'pointer',
                  border: `1px solid ${isSelected ? accent : 'var(--ds-border)'}`,
                  background: isSelected ? 'var(--ds-surface-selected)' : 'var(--ds-surface-hover)',
                }}
              >
                <div
                  style={{
                    width: 18,
                    height: 18,
                    borderRadius: 4,
                    border: `2px solid ${isSelected ? accent : 'var(--ds-border)'}`,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    flexShrink: 0,
                  }}
                >
                  {isSelected && (
                    <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke={accent} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
                      <polyline points="20 6 9 17 4 12" />
                    </svg>
                  )}
                </div>
                <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  <ProviderAvatar provider={m.provider || 'default'} size={16} /> {m.name || m.model || m.id}
                </span>
                <span
                  style={{
                    fontSize: 10,
                    padding: '1px 6px',
                    borderRadius: 3,
                    background: 'var(--ds-surface-selected)',
                    color: isLocal ? 'var(--ds-success)' : 'var(--ds-info)',
                    fontWeight: 600,
                  }}
                >
                  {isLocal ? '本地' : '云端'} · {m.provider}
                </span>
              </div>
            );
          })}
        </div>

        {/* 操作按钮 */}
        <div style={{ display: 'flex', gap: 8, justifyContent: 'space-between', alignItems: 'center' }}>
          <div>
            {isGroupMode && onExitGroupChat && (
              <button
                type="button"
                data-testid="group-chat-exit-btn"
                onClick={onExitGroupChat}
                style={{
                  padding: '8px 14px',
                  borderRadius: 8,
                  fontSize: 13,
                  fontWeight: 600,
                  cursor: 'pointer',
                  border: '1px solid var(--ds-error)',
                  background: 'var(--ds-error-soft)',
                  color: 'var(--ds-error)',
                }}
              >
                退出群聊
              </button>
            )}
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              onClick={onClose}
              style={{
                padding: '8px 16px',
                borderRadius: 8,
                fontSize: 13,
                fontWeight: 600,
                cursor: 'pointer',
                border: 'none',
                background: 'var(--ds-surface-hover)',
                color: textSecondary,
              }}
            >
              取消
            </button>
            <button
              type="button"
              onClick={onConfirmGroupChat}
              disabled={selectedGroupModels.length < 2}
              style={{
                padding: '8px 16px',
                borderRadius: 8,
                fontSize: 13,
                fontWeight: 600,
                cursor: selectedGroupModels.length < 2 ? 'not-allowed' : 'pointer',
                border: 'none',
                background: selectedGroupModels.length < 2 ? 'var(--ds-border)' : accent,
                color: 'var(--ds-text-inverse)',
              }}
            >
              {isGroupMode ? `保存设置 (${selectedGroupModels.length})` : `开启群聊 (${selectedGroupModels.length})`}
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
};
