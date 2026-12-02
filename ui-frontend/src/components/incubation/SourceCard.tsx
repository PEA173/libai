/**
 * SourceCard - 创作来源选择卡片
 *
 * spec 10.2：四个来源卡片（我的灵感 / 扫榜分析 / 拆书分析 / AI构思）。
 * 支持单选与多选：已选态显示圆形勾选标识；选中不立即跳转，由父级「确认并继续」统一推进。
 * 
 * V2 增强：预览按钮、禁用态
 */
import React from 'react';
import { Typography, Tooltip } from 'antd';
import { CheckCircleFilled, CheckCircleOutlined, EyeOutlined } from '@ant-design/icons';
import type { CreationSourceMeta } from '@/constants/creationSources';

const { Text } = Typography;

interface SourceCardProps {
  source: CreationSourceMeta;
  selected: boolean;
  isDark?: boolean;
  onToggle: (key: CreationSourceMeta['key']) => void;
  disabled?: boolean;
  onPreview?: () => void;
}

export const SourceCard: React.FC<SourceCardProps> = ({ source, selected, isDark: _isDark, onToggle, disabled = false, onPreview }) => {
  const handleClick = () => {
    if (!disabled) onToggle(source.key);
  };

  const handlePreviewClick = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (onPreview) onPreview();
  };

  return (
    <div
      role="checkbox"
      aria-checked={selected}
      aria-disabled={disabled}
      onClick={handleClick}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 14,
        padding: '18px 20px',
        borderRadius: 12,
        cursor: disabled ? 'not-allowed' : 'pointer',
        transition: 'all 0.2s',
        opacity: disabled ? 0.6 : 1,
        background: selected
          ? 'var(--ds-color-primary-bg)'
          : 'var(--ds-surface)',
        border: selected
          ? '1.5px solid var(--ds-accent)'
          : '1px solid var(--ds-border)',
        boxShadow: selected ? 'var(--ds-shadow-floating)' : 'none',
      }}
      onMouseEnter={(e) => {
        if (!selected && !disabled) e.currentTarget.style.borderColor = 'var(--ds-border-hover)';
      }}
      onMouseLeave={(e) => {
        if (!selected && !disabled)
          e.currentTarget.style.borderColor = 'var(--ds-border)';
      }}
    >
      <div
        style={{
          width: 44,
          height: 44,
          borderRadius: 12,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          flexShrink: 0,
          color: selected ? 'var(--ds-text-inverse)' : 'var(--ds-accent)',
          background: selected ? 'var(--ds-accent)' : 'var(--ds-surface-secondary)',
        }}
      >
        {source.icon}
      </div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <Text strong style={{ fontSize: 15, color: 'var(--ds-text-primary)', display: 'block' }}>
          {source.title}
        </Text>
        <Text style={{ fontSize: 13, color: 'var(--ds-text-secondary)', display: 'block', marginTop: 2 }}>
          {source.description}
        </Text>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
        {onPreview && (
          <Tooltip title="预览典型产出">
            <span
              onClick={handlePreviewClick}
              style={{
                width: 32,
                height: 32,
                borderRadius: 8,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: 'var(--ds-text-secondary)',
                background: 'var(--ds-surface-secondary)',
                cursor: 'pointer',
                transition: 'all 0.15s',
              }}
            >
              <EyeOutlined style={{ fontSize: 14 }} />
            </span>
          </Tooltip>
        )}
        <div style={{ flexShrink: 0, fontSize: 22 }}>
          {selected ? (
            <CheckCircleFilled style={{ color: 'var(--ds-accent)' }} />
          ) : (
            <CheckCircleOutlined style={{ color: 'var(--ds-text-disabled)' }} />
          )}
        </div>
      </div>
    </div>
  );
};

export default SourceCard;