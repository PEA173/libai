/**
 * ExtensionToolbarButtons.tsx — 内置浏览器工具栏的扩展区（地址栏右边）
 *
 * - 已启用且有弹窗（hasPopup）的扩展，图标排在地址栏右边，点开 openPopup；
 * - 拼图按钮是扩展管理入口，跳设置页扩展区；
 * - 网页版没有桌面桥：拼图按钮照常显示，点开明说「扩展只在桌面版可用」，
 *   不静默消失（铁律：能力缺失入口常驻 + 明示）。
 * - 列表变化靠 onChanged 刷新；打开弹窗失败明示 error，不假装打开了。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Popover, Tooltip, message } from 'antd';
import { AppstoreOutlined } from '@ant-design/icons';
import { useInRouterContext, useNavigate } from 'react-router-dom';
import {
  bridgeErrorText,
  readExtensionsBridge,
  toolbarExtensions,
  type ExtensionRecord,
  type ExtensionsBridge,
} from './extensionBridge';
import { ExtensionIcon } from './ExtensionInstallConfirm';
import {
  BROWSER_TIP_EXTENSIONS,
  BROWSER_TIP_EXTENSIONS_DESKTOP_ONLY,
} from '@/design-system/copy/plainCopy';

export const EXTENSIONS_SETTINGS_PATH = '/settings?tab=extensions';
const MAX_TOOLBAR_ICONS = 8;

function ManageButton({
  onManage,
  bridge,
  loadError,
}: {
  onManage: () => void;
  bridge: ExtensionsBridge | null;
  loadError?: string | null;
}) {
  const manageTip = loadError
    ? `扩展列表读取失败：${loadError}。点开去设置页重试`
    : BROWSER_TIP_EXTENSIONS;
  if (!bridge) {
    return (
      <Popover
        trigger="click"
        placement="bottomRight"
        content={
          <div style={{ width: 240 }} data-testid="extensions-desktop-only-popover">
            <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>扩展只在桌面版可用</div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 10 }}>
              你现在是在系统浏览器里打开梨白（网页版），这里装不了扩展。打开梨白桌面版，
              再到设置里「浏览器扩展」安装。
            </div>
            <Button size="small" onClick={onManage}>
              去设置页看看
            </Button>
          </div>
        }
      >
        <Tooltip title={BROWSER_TIP_EXTENSIONS_DESKTOP_ONLY}>
          <Button
            type="text"
            size="small"
            aria-label={BROWSER_TIP_EXTENSIONS_DESKTOP_ONLY}
            title={BROWSER_TIP_EXTENSIONS_DESKTOP_ONLY}
            data-testid="browser-btn-extensions"
            icon={<AppstoreOutlined />}
          />
        </Tooltip>
      </Popover>
    );
  }
  return (
    <Tooltip title={manageTip}>
      <Button
        type="text"
        size="small"
        aria-label={manageTip}
        title={manageTip}
        data-testid="browser-btn-extensions"
        icon={<AppstoreOutlined style={loadError ? { color: 'var(--ds-warning)' } : undefined} />}
        onClick={onManage}
      />
    </Tooltip>
  );
}

/** 在路由里用 navigate 跳；不在路由里（实测台等）退到 pushState + popstate */
function RoutedManageButton({ bridge, loadError }: { bridge: ExtensionsBridge | null; loadError?: string | null }) {
  const navigate = useNavigate();
  return (
    <ManageButton bridge={bridge} loadError={loadError} onManage={() => navigate(EXTENSIONS_SETTINGS_PATH)} />
  );
}

function OverflowButton({ overflow, onManage }: { overflow: number; onManage: () => void }) {
  const tip = `还有 ${overflow} 个扩展，去设置页管理`;
  return (
    <Tooltip title={tip}>
      <Button
        type="text"
        size="small"
        aria-label={tip}
        title={tip}
        data-testid="browser-extension-overflow"
        onClick={onManage}
        style={{ padding: '0 4px', fontSize: 12 }}
      >
        +{overflow}
      </Button>
    </Tooltip>
  );
}

function RoutedOverflowButton({ overflow }: { overflow: number }) {
  const navigate = useNavigate();
  return <OverflowButton overflow={overflow} onManage={() => navigate(EXTENSIONS_SETTINGS_PATH)} />;
}

export function ExtensionToolbarButtons() {
  const inRouter = useInRouterContext();
  const [bridge] = useState(() => readExtensionsBridge());
  const [extensions, setExtensions] = useState<ExtensionRecord[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [openingId, setOpeningId] = useState<string | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const load = useCallback(async () => {
    if (!bridge) return;
    try {
      const result = await bridge.list();
      if (!mountedRef.current) return;
      if (result.ok) {
        setExtensions(result.extensions ?? []);
        setLoadError(null);
      } else {
        // 工具栏不弹窗刷屏，错误挂在管理按钮提示上，点进去设置页能看到详情
        setLoadError(bridgeErrorText(result, '读不到扩展列表'));
      }
    } catch (e) {
      if (mountedRef.current) setLoadError(bridgeErrorText(e, '读不到扩展列表'));
    }
  }, [bridge]);

  useEffect(() => {
    if (!bridge) return;
    void load();
    let off: (() => void) | void;
    try {
      off = bridge.onChanged(() => {
        void load();
      });
    } catch (e) {
      off = undefined;
      setLoadError(`扩展变化通知没接上，图标可能不会自动刷新：${bridgeErrorText(e)}`);
    }
    return () => {
      if (typeof off === 'function') off();
    };
  }, [bridge, load]);

  const openPopup = useCallback(
    async (record: ExtensionRecord) => {
      if (!bridge || openingId) return;
      setOpeningId(record.id);
      try {
        const result = await bridge.openPopup(record.id);
        if (!result.ok) message.error(`打不开「${record.name}」：${bridgeErrorText(result)}`);
      } catch (e) {
        message.error(`打不开「${record.name}」：${bridgeErrorText(e)}`);
      } finally {
        if (mountedRef.current) setOpeningId(null);
      }
    },
    [bridge, openingId],
  );

  const fallbackManage = useCallback(() => {
    window.history.pushState(null, '', EXTENSIONS_SETTINGS_PATH);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }, []);

  const visible = toolbarExtensions(extensions);
  const shown = visible.slice(0, MAX_TOOLBAR_ICONS);
  const overflow = visible.length - shown.length;

  return (
    <span
      data-testid="browser-extension-toolbar"
      style={{ display: 'inline-flex', alignItems: 'center', gap: 2, flexShrink: 0 }}
    >
      {shown.map((record) => (
        <Tooltip key={record.id} title={record.name}>
          <Button
            type="text"
            size="small"
            aria-label={`打开扩展「${record.name}」`}
            title={`打开扩展「${record.name}」`}
            data-testid={`browser-extension-icon-${record.id}`}
            loading={openingId === record.id}
            disabled={openingId !== null && openingId !== record.id}
            onClick={() => void openPopup(record)}
            style={{ width: 28, height: 28, padding: 0, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
          >
            <ExtensionIcon record={record} size={18} />
          </Button>
        </Tooltip>
      ))}
      {overflow > 0 &&
        (inRouter ? (
          <RoutedOverflowButton overflow={overflow} />
        ) : (
          <OverflowButton overflow={overflow} onManage={fallbackManage} />
        ))}
      {inRouter ? (
        <RoutedManageButton bridge={bridge} loadError={loadError} />
      ) : (
        <ManageButton bridge={bridge} loadError={loadError} onManage={fallbackManage} />
      )}
    </span>
  );
}

export default ExtensionToolbarButtons;
