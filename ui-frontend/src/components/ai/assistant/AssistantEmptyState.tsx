import React from 'react';
import { Spin } from 'antd';
import { getPageTitle, type PageRecommendation } from '@/components/GlobalAIAssistant.types';

export interface AssistantEmptyStateProps {
  currentModelId: string | null;
  models: Array<{ id: string; name: string; model?: string; provider?: string }>;
  isAiCustomized: boolean;
  locationPathname: string;
  activeTabTitle?: string;
  pageRecommendations: PageRecommendation[];
  isGeneratingAIRecommendations: boolean;
  onRecommendationClick: (rec: PageRecommendation) => void;
  onGenerateAIRecommendations: () => void;
  onShuffleRecommendations: () => void;
}

export const AssistantEmptyState: React.FC<AssistantEmptyStateProps> = ({
  currentModelId,
  models,
  isAiCustomized,
  locationPathname,
  activeTabTitle,
  pageRecommendations,
  isGeneratingAIRecommendations,
  onRecommendationClick,
  onGenerateAIRecommendations,
  onShuffleRecommendations,
}) => {
  const currentModel = currentModelId ? models.find((m) => m.id === currentModelId) : undefined;
  const pageTitle = (activeTabTitle || '').trim() || getPageTitle(locationPathname);

  return (
    <div className="ai-panel-empty">
      <div className="ai-panel-empty-title">AI 写作助手</div>
      <div
        className="ai-panel-empty-model-badge"
        style={currentModelId ? undefined : { background: 'var(--ds-surface-selected)', color: 'var(--ds-warning)' }}
      >
        {currentModel ? currentModel.provider : '未设置'}
        <span style={{ margin: '0 4px', opacity: 0.4 }}>·</span>
        <span style={{ fontWeight: 400, opacity: 0.8 }}>
          {currentModel ? currentModel.name || currentModel.model : 'AI 尚未就绪'}
        </span>
      </div>
      <div className="ai-panel-empty-desc">
        {isAiCustomized ? (
          <span style={{ color: 'var(--ds-accent)', fontWeight: 600 }}>
            ✨ 已结合当前屏幕内容为您生成 AI 专属定制推荐：
          </span>
        ) : pageTitle && pageTitle !== '梨最好食' ? (
          `我是您的AI写作助手，根据当前「${pageTitle}」为您推荐：`
        ) : (
          '我是您的AI写作助手，根据当前页面为您推荐：'
        )}
      </div>
      <div className="ai-panel-empty-tips">
        {pageRecommendations.map((rec, idx) => (
          <div key={idx} className="ai-panel-empty-tip" onClick={() => onRecommendationClick(rec)}>
            <span style={{ fontSize: 16 }}>{rec.icon}</span>
            <span>{rec.label}</span>
          </div>
        ))}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10, marginTop: 12 }}>
        <div
          className="ai-panel-empty-shuffle"
          style={{
            marginTop: 0,
            background: 'var(--ds-surface-hover)',
            borderColor: 'var(--ds-accent)',
            color: 'var(--ds-accent)',
            fontWeight: 600,
          }}
          onClick={onGenerateAIRecommendations}
        >
          {isGeneratingAIRecommendations ? <Spin size="small" /> : <span>✨</span>}
          {isGeneratingAIRecommendations ? 'AI 定制中...' : 'AI 实时深度定制'}
        </div>
        <div className="ai-panel-empty-shuffle" style={{ marginTop: 0 }} onClick={onShuffleRecommendations}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="1 4 1 10 7 10" />
            <polyline points="23 20 23 14 17 14" />
            <path d="M20.49 9A9 9 0 0 0 5.64 5.64L1 10m22 4l-4.64 4.36A9 9 0 0 1 3.51 15" />
          </svg>
          换一换
        </div>
      </div>
      <div className="ai-panel-empty-shortcuts">
        <span>快捷键：</span>
        <kbd>Ctrl</kbd>+<kbd>K</kbd>
        <span>打开/关闭</span>
        <span style={{ marginLeft: 8 }}>输入</span>
        <kbd>/</kbd>
        <span>查看命令</span>
      </div>
    </div>
  );
};
