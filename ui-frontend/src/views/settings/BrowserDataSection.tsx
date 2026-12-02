/**
 * 浏览数据（登录状态）—— T-192
 *
 * 内置浏览器把番茄/起点等站点的登录状态存在软件目录里。用户在设置页要能：
 *   1. 看见它占了多少（真实数字，不估算）；
 *   2. 一键清掉（二次确认 —— 会关掉当前网页、下次要重新登录）；
 *   3. 选择「每次关闭软件时自动清除」，默认关（默认保留登录状态，免得每次开机重登）。
 *
 * 文案纪律：界面上只说「浏览数据」「登录状态」，不出现内核名字、不出现 profile 字样 ——
 * 用户关心的是「我的登录信息存在哪、占多少、怎么删」，不是我们用了哪个浏览器。
 */
import { useCallback, useEffect, useState } from 'react';
import { App, Button, Space, Switch, Typography } from 'antd';
import { DeleteOutlined, ReloadOutlined } from '@ant-design/icons';
import { unwrapData, zhErr } from '@/api/client';
import {
  browserDataApi,
  type BrowserClearResult,
  type BrowserDataState,
} from '@/api/webBrowser';

const { Text } = Typography;

/** 占用多少（0 字节就直说没有，不显示 0 MB 这种像坏了的话） */
function sizeText(mb: number, bytes: number): string {
  if (!bytes) return '暂无';
  return mb >= 0.1 ? `${mb.toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export function BrowserDataSection() {
  const { message, modal } = App.useApp();
  const [state, setState] = useState<BrowserDataState | null>(null);
  const [loading, setLoading] = useState(false);
  const [clearing, setClearing] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = unwrapData<BrowserDataState>(await browserDataApi.get());
      if (data) setState(data);
    } catch (e) {
      // 读不到就保留上次数值并说一句人话；不编一个 0 出来骗人
      message.error(zhErr(e));
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    void load();
  }, [load]);

  const doClear = useCallback(async () => {
    setClearing(true);
    try {
      const shellClear = (window as unknown as { __LIZUI_SHELL__?: { clearWebviewData?: () => Promise<{ ok?: boolean }> } })
        .__LIZUI_SHELL__?.clearWebviewData;
      if (typeof shellClear === 'function') {
        await shellClear().catch((err) => console.warn('[BrowserData] 清理桌面 webview 分区异常:', err));
      }
      const result = unwrapData<BrowserClearResult>(await browserDataApi.clear());
      if (!result) {
        message.error('请稍后再试');
        return;
      }
      if (result.ok) {
        message.success(`已清除 ${result.cleared} 处浏览数据，释放 ${result.freed_mb} MB`);
      } else {
        message.warning(
          `已清除 ${result.cleared} 处，仍有 ${result.failed.length} 处被占用，请关掉正在浏览的网页后再试`,
        );
      }
      await load();
    } catch (e) {
      message.error(zhErr(e));
    } finally {
      setClearing(false);
    }
  }, [load, message]);

  const confirmClear = useCallback(() => {
    modal.confirm({
      title: '清除浏览数据？',
      content:
        '会清空内置浏览器保存的登录状态、缓存与本地存储，当前打开的网页会一并关闭；下次打开需要重新登录。',
      okText: '清除',
      cancelText: '取消',
      okButtonProps: { danger: true },
      onOk: doClear,
    });
  }, [doClear, modal]);

  const onToggleClearOnClose = useCallback(
    async (enabled: boolean) => {
      setState((prev) => (prev ? { ...prev, clear_on_close: enabled } : prev));
      try {
        await browserDataApi.setClearOnClose(enabled);
      } catch (e) {
        setState((prev) => (prev ? { ...prev, clear_on_close: !enabled } : prev));
        message.error(zhErr(e));
      }
    },
    [message],
  );

  const stats = state?.stats;
  const sessions = stats?.sessions ?? 0;
  const bytes = stats?.bytes ?? 0;

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <Text style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
        内置浏览器打开番茄、起点等站点时，会把登录状态存在本软件目录里。
      </Text>

      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <Text style={{ fontSize: 12 }}>
          当前占用：<Text strong>{sizeText(stats?.mb ?? 0, bytes)}</Text>
          {sessions > 0 ? `（${sessions} 处）` : ''}
        </Text>
        <Button size="small" icon={<ReloadOutlined />} onClick={() => void load()} loading={loading}>
          刷新
        </Button>
        <Button
          size="small"
          danger
          icon={<DeleteOutlined />}
          onClick={confirmClear}
          loading={clearing}
          disabled={!sessions}
        >
          清除浏览数据
        </Button>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <Switch
          size="small"
          checked={Boolean(state?.clear_on_close)}
          onChange={(checked) => void onToggleClearOnClose(checked)}
        />
        <Text style={{ fontSize: 12 }}>每次关闭软件时自动清除</Text>
        <Text type="secondary" style={{ fontSize: 12 }}>
          关闭时保留登录状态；开启后每次退出都清空，下次打开需要重新登录
        </Text>
      </div>
    </Space>
  );
}

export default BrowserDataSection;
