import React from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import MultiBoardInsightModal from '@/components/ranking/MultiBoardInsightModal';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

/**
 * 跨平台多榜 AI 解读 — 独立工作区标签页（/ranking/insight）
 * 复用 MultiBoardInsightModal 全部状态与流式引擎，通过 KeepAliveRoute 保活：
 * 深度精读耗时 1~2 分钟期间可自由切去其他标签页工作，随时切回查看进度与报告。
 */
const MultiBoardInsightPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const currentModelId = useSettingsStore((s) => s.currentModelId);

  const platform = searchParams.get('platform') || 'fanqie';
  const rankType = searchParams.get('rankType') || '阅读榜';
  const gender = searchParams.get('gender') || 'male';
  const category = searchParams.get('category') || '';
  const initialFocus = searchParams.get('focus') || '';

  const handleClose = () => {
    const tabStore = useEditorTabsStore.getState();
    const cur = tabStore.tabs.find((t) => t.path.startsWith('/ranking/insight'));
    const returnTo = cur?.returnTo;
    if (cur) {
      const next = tabStore.closeTab(cur.key);
      if (returnTo) {
        navigate(returnTo);
        return;
      }
      if (next?.path) {
        navigate(next.path);
        return;
      }
    }
    navigate('/ranking');
  };

  return (
    <MultiBoardInsightModal
      asPage
      open
      onClose={handleClose}
      initialPlatform={platform}
      initialRankType={rankType}
      initialGender={gender}
      initialCategory={category}
      initialFocus={initialFocus}
      modelId={currentModelId || undefined}
    />
  );
};

export default MultiBoardInsightPage;
