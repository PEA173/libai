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
  /** Aris 承接摘要（真实计数文案）；无承接记忆时不传，不编造 */
  carrySummary?: string | null;
  /** 建议动作：继续上次 / 新开选题 / 查记忆 */
  onCarryAction?: (kind: 'continue' | 'new' | 'memory') => void;
}

export const AssistantEmptyState: React.FC<AssistantEmptyStateProps> = ({
  /* currentModelId/models 保留在 props 契约里（调用方照传），空态已不展示模型胶囊 */
  currentModelId: _currentModelId,
  models: _models,
  isAiCustomized,
  locationPathname,
  activeTabTitle,
  pageRecommendations,
  isGeneratingAIRecommendations,
  onRecommendationClick,
  onGenerateAIRecommendations,
  onShuffleRecommendations,
  carrySummary: _carrySummary,
  onCarryAction: _onCarryAction,
}) => {
  const pageTitle = (activeTabTitle || '').trim() || getPageTitle(locationPathname);

  return (
    <div className="ai-panel-empty">
      {/* C-14/C-16：面板名已在头部、模型名已在输入框底行选择器与状态栏，
          空态不再重复大字标题与模型胶囊。C-15：承接计数已在上方胶囊，
          这里只留建议动作，不再同文案第二遍。 */}
      {/* C-16（2026-12-18 定版）：欢迎区只留推荐卡一层。原三胶囊
          「继续上次/新开选题/查记忆」与头部新对话、对话列表、记忆胶囊
          逐一重复，删胶囊留推荐卡，信息不重复。carrySummary/onCarryAction
          props 保留契约兼容，空态不再渲染。 */}
      <div className="ai-panel-empty-desc">
        {isAiCustomized ? (
          <span style={{ color: 'var(--ds-accent)', fontWeight: 600 }}>
            ✨ 已结合当前屏幕内容为您生成 AI 专属定制推荐：
          </span>
        ) : pageTitle && pageTitle !== '梨最好食' ? (
          `我是 Aris，根据当前「${pageTitle}」为您推荐：`
        ) : (
          '我是 Aris，根据当前页面为您推荐：'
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
