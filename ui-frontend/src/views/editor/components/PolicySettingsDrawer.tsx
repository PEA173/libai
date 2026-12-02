import React from 'react';
import { Drawer, Space, Typography } from 'antd';
import { SafetyOutlined } from '@ant-design/icons';
import PolicySettingsPanel from '../PolicySettingsPanel';
import type { ThemeColors } from '../editorTypes';

const { Text } = Typography;

export interface PolicySettingsDrawerProps {
  policyPanelOpen: boolean;
  setPolicyPanelOpen: (open: boolean) => void;
  novelId: string;
  chapterId: string;
  chapterNumber: number;
  editor: any;
  theme: ThemeColors;
}

export const PolicySettingsDrawer: React.FC<PolicySettingsDrawerProps> = ({
  policyPanelOpen,
  setPolicyPanelOpen,
  novelId,
  chapterId,
  chapterNumber,
  editor,
  theme,
}) => {
  return (
    <Drawer
      title={
        <Space align="center">
          <SafetyOutlined style={{ color: theme.accent }} />
          <Text style={{ color: theme.textPrimary, fontWeight: 500 }}>AI 增强策略</Text>
        </Space>
      }
      placement="right"
      size={560}
      open={policyPanelOpen}
      onClose={() => setPolicyPanelOpen(false)}
      destroyOnClose={true}
      styles={{
        header: {
          background: theme.cardBg,
          borderBottom: `1px solid ${theme.border}`,
        },
        body: {
          background: theme.bg,
          padding: 0,
        },
      }}
      closeIcon={<span style={{ color: theme.textSecondary }}>✕</span>}
    >
      <PolicySettingsPanel
        novelId={novelId}
        chapterId={chapterId}
        chapterNumber={chapterNumber}
        editor={editor}
        theme={theme}
      />
    </Drawer>
  );
};

export default PolicySettingsDrawer;
