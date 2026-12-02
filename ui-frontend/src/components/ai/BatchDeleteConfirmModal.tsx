import React, { useState, useMemo, useEffect } from 'react';
import { Modal, Checkbox, Button, Alert, Tag, Typography, message as antdMessage } from 'antd';
import { ExclamationCircleOutlined, DeleteOutlined, BookOutlined } from '@ant-design/icons';
import client from '../../api/client';
import { useNovelStore } from '../../stores/useNovelStore';

const { Text } = Typography;

export interface TargetNovelItem {
  id: string | number;
  title: string;
  word_count?: number;
  chapter_count?: number;
}

interface BatchDeleteConfirmModalProps {
  open: boolean;
  novels: TargetNovelItem[];
  onClose: () => void;
  onSuccess?: (deletedItems: TargetNovelItem[]) => void;
  onCancel?: () => void;
}

export const BatchDeleteConfirmModal: React.FC<BatchDeleteConfirmModalProps> = ({
  open,
  novels,
  onClose,
  onSuccess,
  onCancel,
}) => {
  // 选中的小说 ID 集合，默认全部勾选
  const [selectedIds, setSelectedIds] = useState<Set<string | number>>(new Set());
  const [submitting, setSubmitting] = useState(false);

  // 当弹窗打开或 novels 变更时，重置为全选状态
  useEffect(() => {
    if (open && novels.length > 0) {
      setSelectedIds(new Set(novels.map((n) => n.id)));
    } else {
      setSelectedIds(new Set());
    }
  }, [open, novels]);

  const allSelected = useMemo(() => {
    return novels.length > 0 && selectedIds.size === novels.length;
  }, [novels, selectedIds]);

  const indeterminate = useMemo(() => {
    return selectedIds.size > 0 && selectedIds.size < novels.length;
  }, [novels, selectedIds]);

  const handleToggleAll = (checked: boolean) => {
    if (checked) {
      setSelectedIds(new Set(novels.map((n) => n.id)));
    } else {
      setSelectedIds(new Set());
    }
  };

  const handleToggleItem = (id: string | number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const handleConfirmDelete = async () => {
    const idsToDelete = Array.from(selectedIds);
    if (idsToDelete.length === 0) return;

    setSubmitting(true);
    try {
      // 按照 AGENTS.md 规范：client 的 baseURL 已经是 /api，禁止加 /api 前缀
      await client.post('/novel/batch-delete', {
        novel_ids: idsToDelete,
      });

      antdMessage.success(`已彻底清理选中的 ${idsToDelete.length} 部小说`);

      // 乐观更新 UI 状态（0ms 响应，书架卡片瞬间消失）
      const idStrs = new Set(idsToDelete.map(String));
      useNovelStore.getState().setNovels(
        useNovelStore.getState().novels.filter((n) => !idStrs.has(String(n.id)))
      );

      // 后台重新加载书架列表，保持 UI 视图与数据库严格一致
      try {
        await useNovelStore.getState().loadNovels();
      } catch (loadErr) {
        console.error('[BatchDeleteConfirmModal] 刷新书架异常:', loadErr);
      }

      const deletedItems = novels.filter((n) => selectedIds.has(n.id));
      onSuccess?.(deletedItems);
      onClose();
    } catch (err: any) {
      console.error('[BatchDeleteConfirmModal] 批量删除失败:', err);
      const errMsg = err?.response?.data?.detail || err?.message || '删除失败，请稍后重试';
      antdMessage.error(`批量删除失败: ${errMsg}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancelClick = () => {
    onCancel?.();
    onClose();
  };

  const isSingle = novels.length === 1;
  const singleNovel = isSingle ? novels[0] : null;

  return (
    <Modal
      open={open}
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--ds-error)' }}>
          <ExclamationCircleOutlined style={{ fontSize: 20 }} />
          <span>
            {isSingle
              ? `确认彻底删除作品《${singleNovel?.title || ''}》？`
              : `确认批量清理作品 (共 ${novels.length} 部)`}
          </span>
        </div>
      }
      onCancel={handleCancelClick}
      width={560}
      destroyOnClose
      footer={[
        <Button key="cancel" onClick={handleCancelClick} disabled={submitting}>
          取消
        </Button>,
        <Button
          key="submit"
          type="primary"
          danger
          icon={<DeleteOutlined />}
          loading={submitting}
          disabled={selectedIds.size === 0}
          onClick={handleConfirmDelete}
        >
          {isSingle ? '确认彻底删除' : `彻底删除 (已选 ${selectedIds.size} 本)`}
        </Button>,
      ]}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <Alert
          type="error"
          showIcon
          description={
            isSingle
              ? `⚠️ 删除为不可逆物理级联操作，小说《${singleNovel?.title || ''}》及其所有章节正文、设定、大纲数据将从书架和数据库彻底清除，无法恢复！`
              : '⚠️ 本操作为不可逆物理级联删除，选中作品的大纲、章节正文、人物设定、世界观和伏笔记录将被永久清除，请谨慎核对！'
          }
        />

        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            padding: '4px 8px',
            borderBottom: '1px solid var(--ds-border-subtle)',
          }}
        >
          {isSingle ? (
            <span style={{ fontWeight: 600, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
              待删除作品明细（勾选确认）：
            </span>
          ) : (
            <Checkbox
              checked={allSelected}
              indeterminate={indeterminate}
              onChange={(e) => handleToggleAll(e.target.checked)}
              disabled={submitting}
            >
              <span style={{ fontWeight: 600 }}>
                全选所有作品 (共 ${novels.length} 本，已选 ${selectedIds.size} 本)
              </span>
            </Checkbox>
          )}
        </div>

        <div
          style={{
            maxHeight: 280,
            overflowY: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            paddingRight: 4,
          }}
        >
          {novels.length === 0 ? (
            <div style={{ textAlign: 'center', color: 'var(--ds-text-tertiary)', padding: '24px 0' }}>
              未检测到任何待删除小说
            </div>
          ) : (
            novels.map((novel) => {
              const isChecked = selectedIds.has(novel.id);
              return (
                <div
                  key={String(novel.id)}
                  onClick={() => !submitting && handleToggleItem(novel.id)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 12,
                    padding: '10px 12px',
                    borderRadius: 8,
                    cursor: submitting ? 'not-allowed' : 'pointer',
                    background: isChecked
                      ? 'var(--ds-error-bg)'
                      : 'var(--ds-surface-secondary)',
                    border: isChecked
                      ? '1px solid var(--ds-error-border)'
                      : '1px solid var(--ds-border-subtle)',
                    transition: 'all 0.2s ease',
                  }}
                >
                  <Checkbox
                    checked={isChecked}
                    disabled={submitting}
                    onChange={(e) => {
                      e.stopPropagation();
                      handleToggleItem(novel.id);
                    }}
                  />
                  <BookOutlined
                    style={{
                      fontSize: 18,
                      color: isChecked ? 'var(--ds-error)' : 'var(--ds-text-tertiary)',
                    }}
                  />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                      }}
                    >
                      <Text
                        strong
                        ellipsis
                        style={{
                          fontSize: 14,
                          color: isChecked ? 'var(--ds-error)' : undefined,
                        }}
                      >
                        {novel.title}
                      </Text>
                      {novel.word_count !== undefined && (
                        <Tag color={isChecked ? 'error' : 'default'} style={{ margin: 0 }}>
                          {novel.word_count.toLocaleString()} 字
                        </Tag>
                      )}
                    </div>
                    <div
                      style={{
                        fontSize: 12,
                        color: 'var(--ds-text-tertiary)',
                        marginTop: 2,
                        fontFamily: 'monospace',
                      }}
                    >
                      ID: {String(novel.id)}
                      {novel.chapter_count !== undefined && ` · ${novel.chapter_count} 章节`}
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </Modal>
  );
};
