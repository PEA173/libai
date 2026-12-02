/**
 * SourceSelectionSummary - 来源选择汇总条
 *
 * spec 10/11：「先选择，再确认」。底部固定汇总已选来源，
 * 未选任何来源时「确认并继续」禁用。
 * 
 * V2 增强：确认后显示"修改选择"按钮，支持撤销确认
 */
import React from 'react';
import { Button, Tag, Typography, Space } from 'antd';
import { RightOutlined, EditOutlined, ArrowLeftOutlined } from '@ant-design/icons';
import type { CreationSourceKey } from '@/types/incubation';
import { CREATION_SOURCE_MAP } from '@/constants/creationSources';

const { Text } = Typography;

interface SourceSelectionSummaryProps {
  selected: CreationSourceKey[];
  isDark: boolean;
  onConfirm: () => void;
  /** 当前项目名（展示用） */
  projectName: string;
  /** 是否已确认 */
  confirmed?: boolean;
  /** 撤销确认回调 */
  onUndo?: () => void;
  /** 孵化定位是否未完成（未完成 → 禁止进入工作区） */
  positioningIncomplete?: boolean;
}

export const SourceSelectionSummary: React.FC<SourceSelectionSummaryProps> = ({
  selected,
  isDark: _isDark,
  onConfirm,
  projectName,
  confirmed = false,
  onUndo,
  positioningIncomplete = false,
}) => {
  const count = selected.length;
  const multiple = count > 1;

  if (confirmed) {
    return (
      <div
        style={{
          position: 'sticky',
          bottom: 0,
          display: 'flex',
          alignItems: 'center',
          gap: 12,
          flexWrap: 'wrap',
          padding: '14px 20px',
          borderRadius: 12,
          background: 'var(--ds-bg-surface-elevated, var(--ds-surface))',
          border: '1px solid var(--ds-border-default)',
          boxShadow: 'var(--ds-shadow-card, 0 -4px 20px var(--ds-shadow-color))',
        }}
      >
        <div style={{ flex: 1, minWidth: 0 }}>
          <Text strong style={{ color: 'var(--ds-text-primary)', fontSize: 13 }}>
            已确认 {count} 个来源
          </Text>
          <div style={{ marginTop: 4, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {selected.map((k) => (
              <Tag key={k} color="green" style={{ margin: 0 }}>
                {CREATION_SOURCE_MAP[k]?.title || k}
              </Tag>
            ))}
          </div>
        </div>
        <Space>
          <Button
            type="primary"
            size="large"
            icon={<ArrowLeftOutlined />}
            onClick={onConfirm}
            style={{
              background: 'var(--ds-accent)',
              borderColor: 'var(--ds-accent)',
              fontWeight: 500,
            }}
          >
            进入孵化工作区{multiple ? `（${count} 项来源依次处理）` : ''}
          </Button>
          {onUndo && (
            <Button
              size="large"
              icon={<EditOutlined />}
              onClick={onUndo}
              style={{ color: 'var(--ds-status-warning-fg)', borderColor: 'var(--ds-status-warning-border)' }}
            >
              修改选择
            </Button>
          )}
        </Space>
        <Text type="secondary" style={{ fontSize: 11, width: 92, textAlign: 'right' }}>
          {projectName}
        </Text>
      </div>
    );
  }

  return (
    <div
      style={{
        position: 'sticky',
        bottom: 0,
        display: 'flex',
        alignItems: 'center',
        gap: 12,
        flexWrap: 'wrap',
        padding: '14px 20px',
        borderRadius: 12,
        background: 'var(--ds-bg-surface-elevated, var(--ds-surface))',
        border: '1px solid var(--ds-border-default)',
        boxShadow: 'var(--ds-shadow-card, 0 -4px 20px var(--ds-shadow-color))',
      }}
    >
      <div style={{ flex: 1, minWidth: 0 }}>
        <Text strong style={{ color: 'var(--ds-text-primary)', fontSize: 13 }}>
          {count === 0 ? '尚未选择来源' : `已选择 ${count} 个来源`}
        </Text>
        <div style={{ marginTop: 4, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          {selected.length === 0 ? (
            <Text type="secondary" style={{ fontSize: 12 }}>
              你可以选择一个或多个来源，后续会分别处理，再统一进入作品孵化。
            </Text>
          ) : (
            selected.map((k) => (
              <Tag key={k} color="geekblue" style={{ margin: 0 }}>
                {CREATION_SOURCE_MAP[k]?.title || k}
              </Tag>
            ))
          )}
        </div>
      </div>
      <Button
        type="primary"
        size="large"
        icon={<RightOutlined />}
        onClick={onConfirm}
        disabled={count === 0 || positioningIncomplete}
        style={{ fontWeight: 500 }}
      >
        确认并继续{multiple ? `（${count} 项来源依次处理）` : ''}
      </Button>
      <Text type="secondary" style={{ fontSize: 11, width: 92, textAlign: 'right' }}>
        {projectName}
      </Text>
    </div>
  );
};

export default SourceSelectionSummary;