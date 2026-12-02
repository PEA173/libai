import React from 'react';
import { useSettingsStore } from '@/stores/useSettingsStore';

export interface AssistantModelConfigPanelProps {
  open: boolean;
  currentModelId: string | null;
  models: Array<{
    id: string;
    name: string;
    model?: string;
    provider?: string;
    baseUrl?: string;
    apiKey?: string;
    apiKeys?: Array<{ enabled?: boolean; maskedKey?: string }>;
  }>;
  textSecondary: string;
  textTertiary: string;
  accent: string;
  onNavigate: (path: string) => void;
}

export const AssistantModelConfigPanel: React.FC<AssistantModelConfigPanelProps> = ({
  open,
  currentModelId,
  models,
  textSecondary,
  textTertiary,
  accent,
  onNavigate,
}) => {
  if (!open) return null;

  return (
    <div
      style={{
        padding: '8px 12px',
        borderBottom: '1px solid var(--ds-border)',
        background: 'var(--ds-surface-hover)',
        fontSize: 11,
        color: textSecondary,
        lineHeight: 1.8,
      }}
    >
      <div style={{ fontSize: 11, color: textSecondary, marginBottom: 6 }}>
        当前模型配置
      </div>
      {currentModelId && (() => {
        const m = models.find(m => m.id === currentModelId);
        if (!m) return <div style={{ color: 'var(--ds-warning)' }}>⚠ 未设置默认模型</div>;
        return (
          <>
            <div>
              <span style={{ color: textTertiary }}>模型：</span>
              {m.model || m.name}
            </div>
            <div>
              <span style={{ color: textTertiary }}>提供商：</span>
              {m.provider}
            </div>
            <div>
              <span style={{ color: textTertiary }}>API地址：</span>
              {m.baseUrl || '默认'}
            </div>
            <div>
              <span style={{ color: textTertiary }}>API 密钥：</span>
              {(() => {
                const firstKey = (m.apiKeys || []).find(k => k.enabled !== false);
                if (firstKey?.maskedKey) return firstKey.maskedKey;
                return m.apiKey ? '****' + String(m.apiKey).slice(-4) : '未设置';
              })()}
            </div>
          </>
        );
      })()}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4 }}>
        <button
          onClick={() => onNavigate('/ai/models')}
          style={{
            padding: 0,
            fontSize: 11,
            background: 'none',
            border: 'none',
            color: accent,
            cursor: 'pointer',
          }}
        >
          前往完整配置 →
        </button>
        {currentModelId && (() => {
          const m = models.find(m => m.id === currentModelId);
          if (!m) return null;
          return (
            <button
              onClick={() => {
                const { disconnectModel } = useSettingsStore.getState();
                disconnectModel(currentModelId);
              }}
              style={{
                padding: 0,
                fontSize: 11,
                background: 'none',
                border: 'none',
                color: 'var(--ds-error)',
                cursor: 'pointer',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 2,
              }}
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M18.84 12.25l1.72-1.71h-.02a5.004 5.004 0 0 0-.12-7.07 5.006 5.006 0 0 0-6.95 0l-1.72 1.71" />
                <path d="M5.17 11.75l-1.71 1.71a5.004 5.004 0 0 0 .12 7.07 5.006 5.006 0 0 0 6.95 0l1.71-1.71" />
                <line x1="8" y1="2" x2="8" y2="5" />
                <line x1="2" y1="8" x2="5" y2="8" />
                <line x1="16" y1="19" x2="16" y2="22" />
                <line x1="19" y1="16" x2="22" y2="16" />
              </svg>
              断开连接
            </button>
          );
        })()}
      </div>
    </div>
  );
};
