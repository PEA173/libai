// ui-frontend/src/components/DraftPreviewPanel.tsx
// V17: 升级为行级 Diff + TrustDialog 审批流
// 兼容 V12 草稿预览模式（并排对比升级为行级 Diff）

import React, { useMemo } from 'react';
import { Drawer, Button, Space, Tag, App, Empty } from 'antd';
import {
  CheckOutlined,
  CloseOutlined,
  InfoCircleOutlined,
  ExclamationCircleOutlined,
  FileTextOutlined,
} from '@ant-design/icons';
import { diffLines } from 'diff';
import { useNovelStore } from '../stores/useNovelStore';
import { sendTrustDialogResponse } from '../hooks/useAgentSync';

// 行级 Diff 渲染组件
const LineDiffView: React.FC<{ before: string; after: string }> = ({ before, after }) => {
  const diffResult = useMemo(() => diffLines(before, after), [before, after]);

  return (
    <div
      style={{
        background: 'var(--ds-bg-canvas-secondary, var(--ds-canvas))',
        border: '1px solid var(--ds-border-default)',
        borderRadius: 8,
        padding: 12,
        height: '450px',
        overflowY: 'auto',
        fontSize: '13px',
        lineHeight: 1.8,
        fontFamily: 'Consolas, Monaco, "Courier New", monospace',
      }}
    >
      {diffResult.map((part, idx) => {
        const lines = part.value.split('\n');
        // 移除最后一个空行（split 产生的）
        if (lines[lines.length - 1] === '' && idx === diffResult.length - 1) {
          lines.pop();
        }

        if (part.added) {
          return lines.map((line, i) => (
            <div
              key={`add-${idx}-${i}`}
              style={{
                background: 'var(--ds-status-success-bg)',
                borderLeft: '3px solid var(--ds-status-success-fg)',
                paddingLeft: 8,
                color: 'var(--ds-status-success-fg)',
                whiteSpace: 'pre-wrap',
              }}
            >
              <span style={{ color: 'var(--ds-status-success-fg)', marginRight: 6 }}>+</span>
              {line || ' '}
            </div>
          ));
        }
        if (part.removed) {
          return lines.map((line, i) => (
            <div
              key={`del-${idx}-${i}`}
              style={{
                background: 'var(--ds-status-error-bg)',
                borderLeft: '3px solid var(--ds-status-error-fg)',
                paddingLeft: 8,
                color: 'var(--ds-status-error-fg)',
                textDecoration: 'line-through',
                whiteSpace: 'pre-wrap',
              }}
            >
              <span style={{ color: 'var(--ds-status-error-fg)', marginRight: 6 }}>-</span>
              {line || ' '}
            </div>
          ));
        }
        return lines.map((line, i) => (
          <div
            key={`eq-${idx}-${i}`}
            style={{
              paddingLeft: 8,
              color: 'var(--ds-text-secondary)',
              whiteSpace: 'pre-wrap',
            }}
          >
            <span style={{ color: 'var(--ds-text-tertiary)', marginRight: 6 }}> </span>
            {line || ' '}
          </div>
        ));
      })}
    </div>
  );
};

export const DraftPreviewPanel: React.FC = () => {
  const {
    // V12 草稿预览
    tempDraftContent,
    isDraftPreviewing,
    previewDiff,
    applyDraft,
    discardDraft,
    // V17 TrustDialog
    isTrustDialogOpen,
    trustDialogId,
    trustDialogDiff,
    closeTrustDialog,
  } = useNovelStore();

  // I-7: 使用 App.useApp() 获取 notification 实例（替代静态方法，遵守工作区规则）
  // 必须在所有条件返回之前调用，符合 React Hooks 规则
  const { notification } = App.useApp();

  // === V17: TrustDialog 模式 ===
  if (isTrustDialogOpen && trustDialogDiff) {
    const handleAccept = () => {
      if (trustDialogId) {
        sendTrustDialogResponse(trustDialogId, 'accept');
        notification.success({ message: '已采纳修改', description: '修改方案已应用' });
      }
      closeTrustDialog();
    };

    const handleReject = () => {
      if (trustDialogId) {
        sendTrustDialogResponse(trustDialogId, 'reject');
      }
      closeTrustDialog();
    };

    return (
      <Drawer
        destroyOnClose={true}
        title={
          <Space>
            <FileTextOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>主编审批 — Agent 修改方案</span>
          </Space>
        }
        placement="right"
        styles={{ wrapper: { width: 'min(780px, 92vw)' } }}
        open={true}
        onClose={handleReject}
        extra={
          <Space>
            <Button type="primary" icon={<CheckOutlined />} onClick={handleAccept}
              style={{ background: 'var(--ds-status-success-fg)', border: 'none' }}>
              采纳修改
            </Button>
            <Button danger icon={<CloseOutlined />} onClick={handleReject}>
              拒绝
            </Button>
          </Space>
        }
      >
        {/* 修改意图说明 */}
        {trustDialogDiff.intent && (
          <div style={{ marginBottom: 16 }}>
            <Tag color="purple" style={{ fontSize: 12 }}>
              修改意图: {trustDialogDiff.intent}
            </Tag>
            {trustDialogDiff.target_type && (
              <Tag color="blue" style={{ fontSize: 12 }}>
                目标: {trustDialogDiff.target_type}
                {trustDialogDiff.target_id ? ` #${trustDialogDiff.target_id}` : ''}
              </Tag>
            )}
          </div>
        )}

        {/* 统计信息 */}
        {trustDialogDiff.stats && (
          <div style={{ marginBottom: 12, fontSize: 12, color: 'var(--text-secondary)' }}>
            <span style={{ color: 'var(--ds-status-success-fg)' }}>+{trustDialogDiff.stats.additions || 0}</span>
            {' / '}
            <span style={{ color: 'var(--ds-status-error-fg)' }}>-{trustDialogDiff.stats.deletions || 0}</span>
            {' / '}
            <span>~{trustDialogDiff.stats.changes || 0} 变更</span>
          </div>
        )}

        {/* 行级 Diff 视图 */}
        <LineDiffView before={trustDialogDiff.before} after={trustDialogDiff.after} />
      </Drawer>
    );
  }

  // === V12 草稿预览模式（现有逻辑保持不变） ===
  const handleApply = () => {
    if (!tempDraftContent) return;
    applyDraft();
    notification.success({
      message: '草稿应用成功',
      description: 'AI 融合建议已正式覆盖并持久化存入数据库！',
    });
  };

  return (
    <Drawer
        destroyOnClose={true}
      title={
        <Space>
          <InfoCircleOutlined style={{ color: 'var(--ds-accent)' }} />
          <span>大纲融合预览</span>
        </Space>
      }
      placement="right"
        styles={{ wrapper: { width: 'min(720px, 92vw)' } }}
        open={isDraftPreviewing}
        onClose={discardDraft}
      extra={
        <Space>
          <Button type="primary" icon={<CheckOutlined />} onClick={handleApply}
            style={{ background: 'var(--ds-status-success-fg)', border: 'none' }}>
            采纳并覆盖写入
          </Button>
          <Button danger icon={<CloseOutlined />} onClick={discardDraft}>
            拒绝并丢弃
          </Button>
        </Space>
      }
    >
      {/* Diff 元数据标签 */}
      {previewDiff && (
        <div style={{ marginBottom: 16 }}>
          <Space wrap>
            {previewDiff.reason && (
              <Tag color="blue" style={{ fontSize: 12 }}>原因: {previewDiff.reason}</Tag>
            )}
            {previewDiff.basis && (
              <Tag color="cyan" style={{ fontSize: 12 }}>依据: {previewDiff.basis}</Tag>
            )}
            {previewDiff.benefits && (
              <Tag color="green" style={{ fontSize: 12 }}>收益: {previewDiff.benefits}</Tag>
            )}
            {previewDiff.risks && (
              <Tag color="orange" icon={<ExclamationCircleOutlined />} style={{ fontSize: 12 }}>
                风险: {previewDiff.risks}
              </Tag>
            )}
          </Space>
        </div>
      )}

      {/* 行级 Diff 视图（升级后统一使用） */}
      {previewDiff ? (
        <LineDiffView before={previewDiff.before || ''} after={previewDiff.after || tempDraftContent || ''} />
      ) : (
        <div
          style={{
            background: 'var(--ds-status-success-bg)',
            border: '1px solid var(--ds-status-success-border)',
            padding: 16,
            borderRadius: 8,
            minHeight: '300px',
            fontSize: '13px',
            lineHeight: 1.6,
            whiteSpace: 'pre-wrap',
          }}
        >
          {tempDraftContent || <Empty description="暂无草稿内容" />}
        </div>
      )}
    </Drawer>
  );
};
