import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Button, Space } from 'antd';
import { ArrowLeftOutlined, DatabaseOutlined } from '@ant-design/icons';
import RAGSearch from '@/views/ai-tools/ragsearch';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

/**
 * 跨书 AI 智能检索 — 独立工作区标签页（/bookshelf/rag）
 * 带顶栏「← 返回」按钮，关闭标签并退回来源页面。
 */
const RAGSearchPage: React.FC = () => {
  const navigate = useNavigate();

  const handleBack = () => {
    const tabStore = useEditorTabsStore.getState();
    const cur = tabStore.tabs.find((t) => t.path.startsWith('/bookshelf/rag'));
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
    navigate('/');
  };

  return (
    <div style={{ height: '100%', display: 'flex', flexDirection: 'column', overflow: 'hidden', background: 'var(--ds-canvas)' }}>
      <div
        style={{
          padding: '10px 20px',
          borderBottom: '1px solid var(--ds-border)',
          background: 'var(--ds-surface)',
          flexShrink: 0,
          display: 'flex',
          alignItems: 'center',
        }}
      >
        <Space size={8}>
          <Button
            size="small"
            type="text"
            icon={<ArrowLeftOutlined />}
            onClick={handleBack}
            style={{ padding: '0 6px', color: 'var(--ds-text-secondary)' }}
          >
            返回
          </Button>
          <DatabaseOutlined style={{ color: 'var(--ds-accent)' }} />
          <span style={{ fontWeight: 600, fontSize: 14.5 }}>跨书 AI 智能检索</span>
        </Space>
      </div>
      <div style={{ flex: 1, minHeight: 0, overflow: 'auto' }}>
        <RAGSearch />
      </div>
    </div>
  );
};

export default RAGSearchPage;
