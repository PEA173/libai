import React, { useState, useMemo, useEffect } from 'react';
import { Button, Checkbox, Tag, Modal, Alert } from 'antd';
import {
  ExclamationCircleFilled,
  DeleteOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  LoadingOutlined,
  ThunderboltFilled,
  AppstoreOutlined,
} from '@ant-design/icons';
import type { MessageActionCard, TargetNovelItem } from '../GlobalAIAssistant.types';

/* ==================== 1. 真实居中交互弹窗 (AgentActionModal) ==================== */

export interface AgentActionModalProps {
  open: boolean;
  card: MessageActionCard | null;
  isDark?: boolean;
  onConfirm: (selectedNovelIds: (string | number)[]) => void;
  onCancel: () => void;
}

/**
 * 现代 Agent 级独立操作审查与确认选择弹窗
 * 对标顶尖 Agent（Antigravity ask_question / Trae approval modal / Cursor）：
 * 居中弹出、暗色遮罩、全信息卡片勾选、规范操作按键与键位响应，
 * 解决“弹窗显示的格式面板不对、位置不对”的问题。
 */
export const AgentActionModal: React.FC<AgentActionModalProps> = ({
  open,
  card,
  isDark: _isDark = false,
  onConfirm,
  onCancel,
}) => {
  if (!card) return null;
  const isDelete = card.type === 'confirm_delete_novels';
  const novels: TargetNovelItem[] = useMemo(() => {
    return Array.isArray(card.novels) ? card.novels : [];
  }, [card.novels]);

  const [selectedIds, setSelectedIds] = useState<Set<string | number>>(() => {
    return new Set(novels.map((n) => n.id));
  });

  // 当 card 或作品列表变动时重置选中集合
  useEffect(() => {
    setSelectedIds(new Set(novels.map((n) => n.id)));
  }, [novels]);

  const isAllSelected = novels.length > 0 && selectedIds.size === novels.length;
  const isIndeterminate = selectedIds.size > 0 && selectedIds.size < novels.length;

  const toggleSelectAll = (checked: boolean) => {
    if (checked) {
      setSelectedIds(new Set(novels.map((n) => n.id)));
    } else {
      setSelectedIds(new Set());
    }
  };

  const toggleSelectOne = (id: string | number, checked: boolean) => {
    const next = new Set(selectedIds);
    if (checked) {
      next.add(id);
    } else {
      next.delete(id);
    }
    setSelectedIds(next);
  };

  const isSubmitting = card.status === 'submitting';

  return (
    <Modal
      open={open}
      centered
      width={520}
      destroyOnClose
      maskClosable={false}
      closable={!isSubmitting}
      onCancel={onCancel}
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '4px 0' }}>
          <div
            style={{
              width: 36,
              height: 36,
              borderRadius: 8,
              background: isDelete ? 'var(--ds-status-error-bg)' : 'var(--ds-interactive-bg)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: isDelete ? 'var(--ds-status-error-fg)' : 'var(--ds-interactive-accent)',
              fontSize: 18,
            }}
          >
            {isDelete ? <DeleteOutlined /> : <ThunderboltFilled />}
          </div>
          <div>
            <div style={{ fontSize: 16, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
              {card.title || (isDelete ? '确认彻底删除作品' : 'Agent 决策与操作审批')}
            </div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 2, fontWeight: 400 }}>
              {isDelete ? '危险物理级联删除 · 请复选并二次确认' : 'Agent 提议执行系统变更 · 需用户授权确认'}
            </div>
          </div>
        </div>
      }
      footer={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '6px 0' }}>
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            {novels.length > 0 ? (
              <span>已勾选 <strong>{selectedIds.size}</strong> / {novels.length} 部作品</span>
            ) : (
              <span>{isDelete ? '物理清除不可撤销' : '操作将立即生效'}</span>
            )}
          </div>
          <div style={{ display: 'flex', gap: 10 }}>
            <Button disabled={isSubmitting} onClick={onCancel} style={{ borderRadius: 6 }}>
              取消 (Esc)
            </Button>
            <Button
              type="primary"
              danger={isDelete}
              loading={isSubmitting}
              disabled={isDelete && novels.length > 0 && selectedIds.size === 0}
              onClick={() => onConfirm(Array.from(selectedIds))}
              style={{ borderRadius: 6, fontWeight: 500 }}
            >
              {isSubmitting
                ? (isDelete ? '正在物理清理…' : '正在执行…')
                : isDelete
                ? `确认彻底删除${selectedIds.size > 0 ? ` (${selectedIds.size}部)` : ''}`
                : '批准并执行 (Enter)'}
            </Button>
          </div>
        </div>
      }
    >
      <div style={{ padding: '8px 0' }}>
        <Alert
          type={isDelete ? 'error' : 'info'}
          showIcon
          description={
            card.description ||
            (isDelete
              ? '此操作将永久级联删除作品正文、目录与关联设定，数据库记录将被物理清除，不可撤销。'
              : 'Agent 提议执行上述系统变更，请核对无误后点击批准。')
          }
          style={{ marginBottom: 16, borderRadius: 8 }}
        />

        {novels.length > 0 && (
          <div>
            {novels.length > 1 && (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  marginBottom: 8,
                  padding: '4px 6px',
                  fontSize: 12,
                  color: 'var(--ds-text-secondary)',
                }}
              >
                <Checkbox
                  checked={isAllSelected}
                  indeterminate={isIndeterminate}
                  disabled={isSubmitting}
                  onChange={(e) => toggleSelectAll(e.target.checked)}
                >
                  <span style={{ fontSize: 13, fontWeight: 500 }}>
                    全选作品（已选 {selectedIds.size} / {novels.length} 部）
                  </span>
                </Checkbox>
              </div>
            )}

            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
                maxHeight: 260,
                overflowY: 'auto',
                paddingRight: 4,
              }}
            >
              {novels.map((novel) => {
                const isSelected = selectedIds.has(novel.id);
                return (
                  <div
                    key={String(novel.id)}
                    onClick={() => {
                      if (!isSubmitting) toggleSelectOne(novel.id, !isSelected);
                    }}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '10px 12px',
                      borderRadius: 8,
                      cursor: isSubmitting ? 'not-allowed' : 'pointer',
                      background: isSelected
                        ? 'var(--ds-status-error-bg)'
                        : 'var(--ds-surface-subtle)',
                      border: `1px solid ${
                        isSelected
                          ? 'var(--ds-status-error-fg)'
                          : 'var(--ds-border-subtle)'
                      }`,
                      transition: 'all 0.2s',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10, flex: 1, minWidth: 0 }}>
                      <Checkbox
                        checked={isSelected}
                        disabled={isSubmitting}
                        onChange={(e) => {
                          e.stopPropagation();
                          toggleSelectOne(novel.id, e.target.checked);
                        }}
                      />
                      <span style={{ fontSize: 16 }}>📖</span>
                      <span
                        style={{
                          fontWeight: 600,
                          fontSize: 13,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          color: 'var(--ds-text-primary)',
                        }}
                        title={novel.title}
                      >
                        《{novel.title}》
                      </span>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                      {novel.word_count !== undefined && (
                        <Tag style={{ margin: 0, fontSize: 11 }}>
                          {Number(novel.word_count).toLocaleString()} 字
                        </Tag>
                      )}
                      {novel.chapter_count !== undefined && (
                        <Tag style={{ margin: 0, fontSize: 11 }}>
                          {novel.chapter_count} 节
                        </Tag>
                      )}
                      <span
                        style={{
                          fontSize: 11,
                          fontFamily: 'var(--ds-font-mono, monospace)',
                          color: 'var(--ds-text-muted)',
                        }}
                      >
                        ID: {String(novel.id).slice(0, 14)}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
};

/* ==================== 2. 底部常驻悬浮审批舱 (AgentActionBottomDock) ==================== */

export interface AgentActionBottomDockProps {
  card: MessageActionCard;
  isDark?: boolean;
  onOpenModal: () => void;
  onConfirmQuick: (selectedNovelIds: (string | number)[]) => void;
  onCancelQuick: () => void;
}

/**
 * 现代 Agent 级底部常驻悬浮审批舱
 * 悬浮在输入框正上方（用户视觉与打字焦点处），绝不被上方滚动消息淹没。
 */
export const AgentActionBottomDock: React.FC<AgentActionBottomDockProps> = ({
  card,
  isDark: _isDark = false,
  onOpenModal,
  onConfirmQuick,
  onCancelQuick,
}) => {
  const isDelete = card.type === 'confirm_delete_novels';
  const novels: TargetNovelItem[] = Array.isArray(card.novels) ? card.novels : [];
  const isSubmitting = card.status === 'submitting';

  return (
    <div
      data-testid="agent-action-dock"
      // T-348：它就在输入区内部、输入框的**前面**，走布局流 ⇒ 永远不会盖住输入框
      data-placement="above-input"
      style={{
        margin: '0 0 8px 0',
        padding: '10px 14px',
        borderRadius: 10,
        background: isDelete ? 'var(--ds-status-error-bg)' : 'var(--ds-interactive-bg)',
        border: `1px solid ${isDelete ? 'var(--ds-status-error-fg)' : 'var(--ds-interactive-accent)'}`,
        boxShadow: 'var(--ds-shadow-md)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 12,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0, flex: 1 }}>
        <div
          style={{
            width: 32,
            height: 32,
            borderRadius: 6,
            background: isDelete ? 'var(--ds-status-error-bg)' : 'var(--ds-interactive-bg)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: isDelete ? 'var(--ds-status-error-fg)' : 'var(--ds-interactive-accent)',
            fontSize: 16,
            flexShrink: 0,
          }}
        >
          {isDelete ? <ExclamationCircleFilled /> : <ThunderboltFilled />}
        </div>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div
            style={{
              fontSize: 13,
              fontWeight: 600,
              color: 'var(--ds-text-primary)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {card.title || (isDelete ? '确认彻底删除作品' : 'Agent 决策与操作审批')}
          </div>
          <div
            style={{
              fontSize: 11,
              color: 'var(--ds-text-secondary)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
              marginTop: 1,
            }}
          >
            {novels.length > 0 ? `涉及 ${novels.length} 部作品 · 需用户确认` : '操作需用户授权'}
          </div>
        </div>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
        <Button
          size="small"
          onClick={onOpenModal}
          icon={<AppstoreOutlined />}
          style={{ borderRadius: 6, fontSize: 12 }}
        >
          在弹窗中选择
        </Button>
        <Button
          size="small"
          disabled={isSubmitting}
          onClick={onCancelQuick}
          style={{ borderRadius: 6, fontSize: 12 }}
        >
          取消
        </Button>
        <Button
          size="small"
          type="primary"
          danger={isDelete}
          loading={isSubmitting}
          onClick={() => onConfirmQuick(novels.map((n) => n.id))}
          style={{ borderRadius: 6, fontSize: 12, fontWeight: 500 }}
        >
          {isSubmitting ? '执行中…' : isDelete ? '彻底删除' : '确认执行'}
        </Button>
      </div>
    </div>
  );
};

/* ==================== 3. 消息流内联审计卡片 (InlineActionConfirmCard) ==================== */

export interface InlineActionConfirmCardProps {
  card: MessageActionCard;
  isDark?: boolean;
  onConfirm: (selectedNovelIds: (string | number)[]) => void;
  onCancel: () => void;
  onOpenModal?: () => void;
}

export const InlineActionConfirmCard: React.FC<InlineActionConfirmCardProps> = ({
  card,
  isDark: _isDark = false,
  onConfirm,
  onCancel,
  onOpenModal,
}) => {
  const isDelete = card.type === 'confirm_delete_novels';
  const novels: TargetNovelItem[] = useMemo(() => {
    return Array.isArray(card.novels) ? card.novels : [];
  }, [card.novels]);

  const [selectedIds, setSelectedIds] = useState<Set<string | number>>(() => {
    return new Set(novels.map((n) => n.id));
  });

  const isAllSelected = novels.length > 0 && selectedIds.size === novels.length;
  const isIndeterminate = selectedIds.size > 0 && selectedIds.size < novels.length;

  const toggleSelectAll = (checked: boolean) => {
    if (checked) {
      setSelectedIds(new Set(novels.map((n) => n.id)));
    } else {
      setSelectedIds(new Set());
    }
  };

  const toggleSelectOne = (id: string | number, checked: boolean) => {
    const next = new Set(selectedIds);
    if (checked) {
      next.add(id);
    } else {
      next.delete(id);
    }
    setSelectedIds(next);
  };

  const isSubmitting = card.status === 'submitting';
  const isConfirmed = card.status === 'confirmed';
  const isCancelled = card.status === 'cancelled';

  // 1. 如果已执行确认，展示紧凑审计条
  if (isConfirmed) {
    return (
      <div
        style={{
          margin: '8px 0 4px 0',
          padding: '8px 12px',
          borderRadius: 8,
          background: 'var(--ds-status-success-bg)',
          border: '1px solid var(--ds-status-success-fg)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          fontSize: 12,
          color: 'var(--ds-status-success-fg)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1 }}>
          <CheckCircleFilled style={{ fontSize: 14 }} />
          <span style={{ fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {isDelete
              ? `已确认彻底删除，相关作品与章节已物理清理并从书架移除`
              : `已批准并执行操作：${card.title || '系统变更'}`}
          </span>
        </div>
        {card.executedAt && (
          <span style={{ fontSize: 11, color: 'var(--ds-status-success-fg)', opacity: 0.8, marginLeft: 8 }}>
            {card.executedAt}
          </span>
        )}
      </div>
    );
  }

  // 2. 如果已取消，展示紧凑取消条
  if (isCancelled) {
    return (
      <div
        style={{
          margin: '8px 0 4px 0',
          padding: '8px 12px',
          borderRadius: 8,
          background: 'var(--ds-surface-subtle)',
          border: '1px solid var(--ds-border-subtle)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          fontSize: 12,
          color: 'var(--ds-text-secondary)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <CloseCircleFilled style={{ fontSize: 14 }} />
          <span>{isDelete ? '已取消本次删除操作，未对书架进行任何更改' : '已拒绝本次操作请求'}</span>
        </div>
        {card.executedAt && (
          <span style={{ fontSize: 11, opacity: 0.7 }}>{card.executedAt}</span>
        )}
      </div>
    );
  }

  // 3. 待确认状态：卡片支持内联操作，也支持点击在弹窗中处理
  return (
    <div
      style={{
        margin: '10px 0 6px 0',
        borderRadius: 10,
        border: `1px solid ${isDelete ? 'var(--ds-status-error-fg)' : 'var(--ds-interactive-accent)'}`,
        background: isDelete ? 'var(--ds-status-error-bg)' : 'var(--ds-interactive-bg)',
        boxShadow: 'var(--ds-shadow-md)',
        overflow: 'hidden',
        fontSize: 13,
      }}
    >
      {/* 头部 */}
      <div
        style={{
          padding: '10px 14px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          borderBottom: '1px solid var(--ds-border-subtle)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <ExclamationCircleFilled style={{ color: isDelete ? 'var(--ds-status-error-fg)' : 'var(--ds-interactive-accent)', fontSize: 16 }} />
          <span
            style={{
              fontWeight: 600,
              fontSize: 13,
              color: isDelete ? 'var(--ds-status-error-fg)' : 'var(--ds-interactive-accent)',
            }}
          >
            {card.title || (isDelete ? '确认彻底删除作品' : '操作确认')}
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          {onOpenModal && (
            <Button
              size="small"
              onClick={onOpenModal}
              icon={<AppstoreOutlined />}
              style={{ fontSize: 11, height: 22, padding: '0 6px', borderRadius: 4 }}
            >
              弹窗选择
            </Button>
          )}
          <Tag color={isDelete ? 'error' : 'processing'} style={{ margin: 0, fontSize: 11, borderRadius: 4 }}>
            {isDelete ? '危险操作 · 需二次确认' : '修改请求 · 需批准'}
          </Tag>
        </div>
      </div>

      {/* 主体 */}
      <div style={{ padding: '12px 14px' }}>
        <div
          style={{
            fontSize: 12,
            lineHeight: 1.6,
            color: 'var(--ds-text-primary)',
            marginBottom: novels.length > 0 ? 10 : 0,
          }}
        >
          {card.description ||
            (isDelete
              ? '此操作将永久级联删除作品正文、目录与关联设定，数据库记录将被物理清除，不可撤销。'
              : 'Agent 提议执行上述修改操作，是否允许执行？')}
        </div>

        {novels.length > 0 && (
          <div style={{ marginTop: 6 }}>
            {novels.length > 1 && (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  marginBottom: 8,
                  padding: '4px 6px',
                  fontSize: 12,
                  color: 'var(--ds-text-secondary)',
                }}
              >
                <Checkbox
                  checked={isAllSelected}
                  indeterminate={isIndeterminate}
                  disabled={isSubmitting}
                  onChange={(e) => toggleSelectAll(e.target.checked)}
                >
                  <span style={{ fontSize: 12, fontWeight: 500 }}>
                    全选作品（已选 {selectedIds.size} / {novels.length} 部）
                  </span>
                </Checkbox>
              </div>
            )}

            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
                maxHeight: 180,
                overflowY: 'auto',
              }}
            >
              {novels.map((novel) => {
                const isSelected = selectedIds.has(novel.id);
                return (
                  <div
                    key={String(novel.id)}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '8px 10px',
                      borderRadius: 6,
                      background: isSelected
                        ? 'var(--ds-status-error-bg)'
                        : 'var(--ds-surface-subtle)',
                      border: `1px solid ${
                        isSelected
                          ? 'var(--ds-status-error-fg)'
                          : 'var(--ds-border-subtle)'
                      }`,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: 1, minWidth: 0 }}>
                      {novels.length > 1 && (
                        <Checkbox
                          checked={isSelected}
                          disabled={isSubmitting}
                          onChange={(e) => toggleSelectOne(novel.id, e.target.checked)}
                        />
                      )}
                      <span style={{ fontSize: 14 }}>📖</span>
                      <span
                        style={{
                          fontWeight: 600,
                          fontSize: 13,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          color: 'var(--ds-text-primary)',
                        }}
                        title={novel.title}
                      >
                        《{novel.title}》
                      </span>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0, marginLeft: 8 }}>
                      {novel.word_count !== undefined && (
                        <span
                          style={{
                            fontSize: 11,
                            padding: '1px 6px',
                            borderRadius: 4,
                            background: 'var(--ds-surface-subtle)',
                            color: 'var(--ds-text-secondary)',
                          }}
                        >
                          {Number(novel.word_count).toLocaleString()} 字
                        </span>
                      )}
                      {novel.chapter_count !== undefined && (
                        <span
                          style={{
                            fontSize: 11,
                            padding: '1px 6px',
                            borderRadius: 4,
                            background: 'var(--ds-surface-subtle)',
                            color: 'var(--ds-text-secondary)',
                          }}
                        >
                          {novel.chapter_count} 节
                        </span>
                      )}
                      <span
                        style={{
                          fontSize: 10,
                          fontFamily: 'var(--ds-font-mono, monospace)',
                          color: 'var(--ds-text-muted)',
                        }}
                      >
                        ID: {String(novel.id).slice(0, 16)}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* 按钮栏 */}
      <div
        style={{
          padding: '10px 14px',
          background: 'var(--ds-surface-subtle)',
          borderTop: '1px solid var(--ds-border-subtle)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}
      >
        <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          {isDelete ? (
            novels.length > 0 ? (
              <span>已选 <strong>{selectedIds.size}</strong> / {novels.length} 部作品</span>
            ) : (
              <span>执行后无法撤销</span>
            )
          ) : (
            <span>Agent 提议变更，请核对确认</span>
          )}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Button
            size="middle"
            disabled={isSubmitting}
            onClick={onCancel}
            style={{ borderRadius: 6, fontSize: 12 }}
          >
            {isDelete ? '取消' : '拒绝'}
          </Button>
          <Button
            type="primary"
            danger={isDelete}
            size="middle"
            icon={isSubmitting ? <LoadingOutlined /> : isDelete ? <DeleteOutlined /> : <CheckCircleFilled />}
            disabled={isDelete && novels.length > 0 && selectedIds.size === 0}
            loading={isSubmitting}
            onClick={() => onConfirm(Array.from(selectedIds))}
            style={{
              borderRadius: 6,
              fontSize: 12,
              fontWeight: 500,
              boxShadow: isDelete ? 'var(--ds-shadow-sm)' : undefined,
            }}
          >
            {isSubmitting
              ? (isDelete ? '正在物理清理…' : '正在执行…')
              : (isDelete ? '确认彻底删除' : '允许执行')}
          </Button>
        </div>
      </div>
    </div>
  );
};

export default InlineActionConfirmCard;
