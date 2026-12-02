import React from 'react';
import { useNavigate } from 'react-router-dom';
import { CrossPlatformIPModal } from './CrossPlatformIPModal';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

/**
 * 全网趋势与跨平台迁移 — 独立工作区标签页（/ranking/cross-platform）
 * 包含「跨平台迁移机会 / 跨平台 IP 对齐 / 宏观题材大盘」三大看板，
 * 通过 KeepAliveRoute 保活，可与「AI 解读」「孵化项目」Tab 自由切屏对照。
 */
const CrossPlatformIPPage: React.FC = () => {
  const navigate = useNavigate();

  const handleClose = () => {
    const tabStore = useEditorTabsStore.getState();
    const cur = tabStore.tabs.find((t) => t.path.startsWith('/ranking/cross-platform'));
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

  return <CrossPlatformIPModal asPage open onClose={handleClose} />;
};

export default CrossPlatformIPPage;
