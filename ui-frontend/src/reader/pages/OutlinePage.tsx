import { useMemo } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { creativeIdFor } from '@/reader/api/bridge';
import OutlineManagementPanel from '@/views/editor/OutlineManagementPanel';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { getThemedColors } from '@/views/editor/editorTypes';

/**
 * OutlinePage.tsx
 * 阅读器视界下的大纲设定总览全景容器
 * 承接六大核心维度（大纲、世界观、人物拓扑、地理空间、时间线、势力冲突）
 * 彻底消除阅读器与编辑器之间孤立维护两套面板的问题
 */
export default function OutlinePage() {
  const { novelId = '' } = useParams<{ novelId: string }>();
  const [searchParams] = useSearchParams();

  const creativeId = useMemo(() => creativeIdFor(novelId), [novelId]);
  const defaultTab = searchParams.get('tab') || undefined;

  const isDark = useSettingsStore((s) => s.theme === 'dark');
  const theme = useMemo(() => getThemedColors(isDark), [isDark]);

  return (
    <div className="h-full w-full overflow-hidden bg-background">
      <OutlineManagementPanel
        novelId={creativeId}
        theme={theme}
        isDark={isDark}
        defaultActiveTab={defaultTab}
        isStandalonePage={true}
      />
    </div>
  );
}
