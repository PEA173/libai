/**
 * AutoRefreshToggle — T-475：目录「自动刷新」开关（默认开，域C D1-6）。
 *
 * 关掉 = 不再订阅任何推送（退回手动刷新），状态落在 localStorage，
 * 下次打开还是关着的。data-fs-auto-refresh=on/off 是给验收断言用的锚点。
 */
import { useEffect } from 'react';
import { Button, Tooltip, theme } from 'antd';
import { useNovelStore } from '@/stores/useNovelStore';
import {
  FS_AUTO_REFRESH_HINT,
  FS_AUTO_REFRESH_OFF,
  FS_AUTO_REFRESH_ON,
} from '@/design-system/copy/plainCopy';

export default function AutoRefreshToggle() {
  const { token } = theme.useToken();
  const autoRefresh = useNovelStore((s) => s.autoRefresh);
  const setAutoRefresh = useNovelStore((s) => s.setAutoRefresh);
  const startAutoRefresh = useNovelStore((s) => s.startAutoRefresh);

  useEffect(() => {
    if (autoRefresh) startAutoRefresh();
  }, [autoRefresh, startAutoRefresh]);

  const label = autoRefresh ? FS_AUTO_REFRESH_ON : FS_AUTO_REFRESH_OFF;
  return (
    <Tooltip title={FS_AUTO_REFRESH_HINT}>
      <Button
        size="small"
        type="text"
        aria-pressed={autoRefresh}
        data-fs-auto-refresh={autoRefresh ? 'on' : 'off'}
        onClick={() => setAutoRefresh(!autoRefresh)}
        style={{ fontSize: 12, color: token.colorTextTertiary }}
      >
        {label}
      </Button>
    </Tooltip>
  );
}
