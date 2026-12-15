import React from 'react';
import { Space, Typography } from 'antd';
import { SafetyOutlined } from '@ant-design/icons';
import PolicySettingsPanel from '../PolicySettingsPanel';
import EditorBottomDock from './EditorBottomDock';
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
    <EditorBottomDock
      dockId="policy-settings"
      title={
        <Space align="center">
          <SafetyOutlined style={{ color: theme.accent }} />
          <Text style={{ color: theme.textPrimary, fontWeight: 500 }}>策略与洗稿</Text>
        </Space>
      }
      open={policyPanelOpen}
      onClose={() => setPolicyPanelOpen(false)}
      bodyPadding={0}
      bodyStyle={{ background: theme.bg }}
    >
      <PolicySettingsPanel
        novelId={novelId}
        chapterId={chapterId}
        chapterNumber={chapterNumber}
        editor={editor}
        theme={theme}
      />
    </EditorBottomDock>
  );
};

export default PolicySettingsDrawer;
