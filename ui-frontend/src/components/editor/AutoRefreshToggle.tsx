/**
 * AutoRefreshToggle — T-475：目录「自动刷新」开关（默认开，域C D1-6）。
 *
 * B1：从正文纸面迁到章节目录列头部（compact 图标态）；它管目录就放目录头上，
 * 不再在正文上方常驻整句浮字。订阅副作用已与 UI 解耦、提升到 ChapterEditor
 * 顶层（startAutoRefresh），开关随目录列折叠卸载也不会丢订阅。
 * 关掉 = 不再订阅任何推送（退回手动刷新），状态落在 localStorage，
 * 下次打开还是关着的。data-fs-auto-refresh=on/off 是给验收断言用的锚点。
 */
import { Button, Tooltip, theme } from 'antd';
import { SyncOutlined } from '@ant-design/icons';
import { useNovelStore } from '@/stores/useNovelStore';
import { FS_AUTO_REFRESH_HINT, FS_AUTO_REFRESH_OFF, FS_AUTO_REFRESH_ON } from '@/design-system/copy/plainCopy';

export default function AutoRefreshToggle({ compact = false }: { compact?: boolean }) {
  const { token } = theme.useToken();
  const autoRefresh = useNovelStore((s) => s.autoRefresh);
  const setAutoRefresh = useNovelStore((s) => s.setAutoRefresh);

  const label = autoRefresh ? '目录自动更新：开' : '目录自动更新：关';
  const textLabel = autoRefresh ? FS_AUTO_REFRESH_ON : FS_AUTO_REFRESH_OFF;
  if (compact) {
    return (
      <Tooltip title={`${label}。${FS_AUTO_REFRESH_HINT}`}>
        <Button
          size="small"
          type="text"
          icon={<SyncOutlined />}
          aria-pressed={autoRefresh}
          aria-label={label}
          data-fs-auto-refresh={autoRefresh ? 'on' : 'off'}
          onClick={() => setAutoRefresh(!autoRefresh)}
          style={{
            width: 24, height: 24, padding: 0,
            color: autoRefresh ? token.colorTextSecondary : token.colorTextTertiary,
            opacity: autoRefresh ? 1 : 0.45,
            textDecoration: autoRefresh ? 'none' : 'line-through',
          }}
        />
      </Tooltip>
    );
  }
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
        {textLabel}
      </Button>
    </Tooltip>
  );
}
