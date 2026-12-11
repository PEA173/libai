/**
 * 通用平台账号连接弹窗（登录 / 会员身份检测）。
 *
 * 流程与红果一致：应用内浏览器打开平台登录页 → 用户自行登录 → 壳读取该站点
 * 登录态 → 后端校验并保存身份。只读取白名单站点，不导出其他网站 Cookie。
 *
 * 边界：登录成功只代表“身份已确认”，是否拥有会员/是否已购买某章，
 * 仍由平台官方接口决定；界面必须如实区分，不能把“已登录”说成“有会员”。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Alert, Button, message, Modal, Space, Tag, Typography } from 'antd';
import { LoginOutlined, ReloadOutlined } from '@ant-design/icons';
import { platformAuthApi, type PlatformAuthSpec, type PlatformIdentity } from '@/api/platformAuth';
import { registerPendingBrowserTabUrl } from '@/components/browser/shellNewTab';
import { readShellBridge } from '@/components/browser/shellBridge';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

const { Text } = Typography;

const POLL_INTERVAL_MS = 2500;
const POLL_MAX_MS = 5 * 60 * 1000;

export const PLATFORM_AUTH_OPEN_EVENT = 'platform-auth:open';

export interface PlatformAuthOpenDetail {
  platform: string;
  /** 打开弹窗的原因，用于正文/熔炼页给出上下文 */
  reason?: string;
}

/** 任意页面发起「连接某平台账号」的唯一入口 */
export function openPlatformAuth(platform: string, reason?: string): void {
  window.dispatchEvent(
    new CustomEvent<PlatformAuthOpenDetail>(PLATFORM_AUTH_OPEN_EVENT, {
      detail: { platform, reason },
    }),
  );
}

function platformLoginOrigin(loginUrl: string): string {
  try {
    return new URL(loginUrl).origin;
  } catch {
    return loginUrl;
  }
}

export default function PlatformAuthModal({
  platform,
  open,
  reason,
  onClose,
  onIdentity,
}: {
  platform: string;
  open: boolean;
  reason?: string;
  onClose: () => void;
  onIdentity?: (identity: PlatformIdentity | null) => void;
}) {
  const navigate = useNavigate();
  const [spec, setSpec] = useState<PlatformAuthSpec | null>(null);
  const [identity, setIdentity] = useState<PlatformIdentity | null>(null);
  const [checking, setChecking] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scanNonce, setScanNonce] = useState(0);
  const [specError, setSpecError] = useState('');

  const canAutoCapture = Boolean(readShellBridge()?.getSiteCookie);
  const identityCbRef = useRef(onIdentity);
  const closeCbRef = useRef(onClose);
  useEffect(() => { identityCbRef.current = onIdentity; }, [onIdentity]);
  useEffect(() => { closeCbRef.current = onClose; }, [onClose]);

  useEffect(() => {
    if (!open || !platform) return;
    let alive = true;
    setSpec(null);
    setSpecError('');
    platformAuthApi
      .specs()
      .then((res) => {
        if (!alive) return;
        const found = res?.platforms?.[platform];
        if (!found) {
          setSpecError('该平台的登录入口还没有登记');
          return;
        }
        setSpec(found);
      })
      .catch(() => {
        if (alive) setSpecError('登录入口暂时读不到，请稍后再试');
      });
    platformAuthApi
      .status(platform, true)
      .then((res) => {
        if (!alive) return;
        setIdentity(res?.identity ?? null);
        identityCbRef.current?.(res?.identity ?? null);
      })
      .catch(() => { /* 读不到就按未连接展示 */ });
    return () => { alive = false; };
  }, [open, platform]);

  const capture = useCallback(
    async (silent: boolean): Promise<boolean> => {
      const getSiteCookie = readShellBridge()?.getSiteCookie;
      if (!getSiteCookie || !spec) return false;
      const origin = platformLoginOrigin(spec.login_url);
      try {
        const res = await getSiteCookie(origin);
        const cookie = String(res?.cookie || '');
        if (!res?.ok || !cookie) {
          if (!silent) message.warning(res?.error || '还没检测到登录，完成登录后再等几秒');
          return false;
        }
        const saved = await platformAuthApi.saveCookie(platform, cookie);
        const next = saved?.identity ?? null;
        setIdentity(next);
        identityCbRef.current?.(next);
        setScanning(false);
        message.success(`${spec.label} 账号已连接${next?.nickname ? `（${next.nickname}）` : ''}`);
        closeCbRef.current?.();
        return true;
      } catch (err: any) {
        if (!silent) {
          message.warning(err?.response?.data?.detail || '登录态保存失败，请重试');
        }
        return false;
      }
    },
    [platform, spec],
  );

  useEffect(() => {
    if (!open || !spec || identity?.loggedIn) return;
    let cancelled = false;
    let verifying = false;
    const startedAt = Date.now();
    setScanning(true);
    const tick = async () => {
      if (cancelled || verifying) return;
      if (Date.now() - startedAt > POLL_MAX_MS) {
        setScanning(false);
        return;
      }
      verifying = true;
      try {
        await capture(true);
      } finally {
        verifying = false;
      }
    };
    void tick();
    const timer = setInterval(() => void tick(), POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [open, spec, identity?.loggedIn, scanNonce, capture]);

  const openLoginPage = () => {
    if (!spec) return;
    const tabId = `browser-auth-${platform.replace(/[^a-zA-Z0-9_-]/g, '_')}`;
    registerPendingBrowserTabUrl(tabId, spec.login_url);
    useEditorTabsStore.getState().openTab({
      key: tabId,
      kind: 'browser',
      id: tabId,
      path: `/browser/${tabId}`,
      title: `${spec.label} · 登录`,
    });
    navigate(`/browser/${tabId}`);
    setScanNonce((n) => n + 1);
  };

  const manualCheck = async () => {
    setChecking(true);
    try {
      await capture(false);
    } finally {
      setChecking(false);
    }
  };

  const clear = async () => {
    try {
      await platformAuthApi.clearCookie(platform);
      setIdentity(null);
      identityCbRef.current?.(null);
      message.success('已清除本机保存的登录态');
    } catch {
      message.error('清除失败，请稍后再试');
    }
  };

  const vipText = identity?.vipKnown
    ? identity?.vip
      ? '会员：已确认'
      : '会员：未检测到'
    : '会员：未知（以平台页面为准）';

  return (
    <Modal
      open={open}
      title={spec ? `连接账号 · ${spec.label}` : '连接平台账号'}
      onCancel={onClose}
      footer={null}
      destroyOnHidden
      width={540}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <Alert
          type="info"
          showIcon
          description={
            reason
              || (spec?.vip_hint || '登录后可在本机检测身份；是否拥有会员或已购买某章，以平台官方返回为准。')
          }
        />
        {specError && <Alert type="warning" showIcon description={specError} />}
        <Space wrap>
          <Button type="primary" icon={<LoginOutlined />} disabled={!spec} onClick={openLoginPage}>
            {identity?.loggedIn ? '重新打开登录页' : '打开登录页'}
          </Button>
          <Button
            icon={<ReloadOutlined />}
            loading={checking}
            disabled={!canAutoCapture || !spec}
            onClick={() => void manualCheck()}
          >
            我已登录，立即检测
          </Button>
          {identity?.loggedIn ? <Tag color="success">已登录</Tag> : <Tag>未连接</Tag>}
        </Space>
        {identity?.loggedIn && (
          <Text style={{ fontSize: 12.5 }}>
            身份：{identity.nickname || '已确认登录'} · {vipText}
          </Text>
        )}
        {identity?.reason && !identity?.loggedIn && (
          <Text type="secondary" style={{ fontSize: 12 }}>{identity.reason}</Text>
        )}
        <Text type="secondary" style={{ fontSize: 12 }}>
          第 1 步：点「打开登录页」；第 2 步：完成该平台自己的登录/订阅；
          第 3 步：本窗口会自动读取并保存登录态，不需要粘贴 Cookie。
        </Text>
        {!identity?.loggedIn && scanning && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            等待登录…检测到后自动保存（最多等 5 分钟）。
          </Text>
        )}
        {!canAutoCapture && (
          <Alert
            type="warning"
            showIcon
            description="当前环境无法自动读取登录态，请在桌面客户端中完成连接。"
          />
        )}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          {identity?.loggedIn ? (
            <Button danger size="small" onClick={() => void clear()}>清除已保存登录态</Button>
          ) : <span />}
          <Button onClick={onClose}>关闭</Button>
        </div>
      </div>
    </Modal>
  );
}
