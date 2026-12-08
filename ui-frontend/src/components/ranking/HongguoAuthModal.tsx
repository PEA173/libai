/**
 * 红果短剧创作者中心 · 扫码登录弹窗（排行榜 / AI 扫榜共用）。
 *
 * 旧流程要求用户 F12 → Network 复制 Cookie 再粘贴；现在改为扫码：
 *   1. 点「打开登录页扫码」→ 应用内浏览器打开创作者中心；
 *   2. 用手机 App 扫码登录（页面自带二维码）；
 *   3. 本机自动读取内置浏览器里该站点的登录态 → 后端校验并保存，无需粘贴。
 *
 * 登录态读取走桌面壳 IPC，壳内只允许 shortdramas.com 这一个站点
 * （见 desktop/main.mjs 的 SITE_COOKIE_ALLOWLIST），不暴露其他网站的 Cookie。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, message, Modal, Space, Tag, Typography } from 'antd';
import { QrcodeOutlined, ReloadOutlined } from '@ant-design/icons';
import client from '@/api/client';
import { openBrowserTabInApp } from '@/components/browser/shellNewTab';
import { readShellBridge } from '@/components/browser/shellBridge';

const { Text } = Typography;

/** 短剧创作者中心：未登录时会自动跳到扫码登录页 */
export const HONGGUO_LOGIN_URL = 'https://www.shortdramas.com/page/datacenter/ranking?rank=5';
const SHORTDRAMAS_ORIGIN = 'https://www.shortdramas.com';
/** 自动检测间隔与最长等待：扫码通常十几秒，给足 5 分钟 */
const POLL_INTERVAL_MS = 2500;
const POLL_MAX_MS = 5 * 60 * 1000;

export interface HongguoAuthModalProps {
  open: boolean;
  onClose: () => void;
  /** 登录态变化时回调（true=已连接），父组件据此刷新榜单与按钮文案 */
  onStatusChange?: (loggedIn: boolean) => void;
}

export default function HongguoAuthModal({ open, onClose, onStatusChange }: HongguoAuthModalProps) {
  const [loggedIn, setLoggedIn] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [checking, setChecking] = useState(false);
  /** 每点一次「打开登录页扫码」就重启一轮自动检测（effect 依赖它） */
  const [scanNonce, setScanNonce] = useState(0);

  const canAutoCapture = Boolean(readShellBridge()?.getSiteCookie);

  // 回调放进 ref：父组件用内联箭头函数也不会反复重启轮询
  const statusCbRef = useRef(onStatusChange);
  useEffect(() => {
    statusCbRef.current = onStatusChange;
  }, [onStatusChange]);

  // 打开时读一次当前登录态（只用于弹窗自己的显示）
  useEffect(() => {
    if (!open) return;
    let alive = true;
    client
      .get('/ranking/hongguo-auth/status', { headers: { 'X-Silent-Error': '1' } })
      .then((res: any) => {
        if (alive) setLoggedIn(Boolean(res?.loggedIn ?? res?.logged_in));
      })
      .catch(() => {
        /* 读不到就按未连接展示，不打扰用户 */
      });
    return () => {
      alive = false;
    };
  }, [open]);

  /** 读取壳里的站点登录态并交给后端校验保存；返回是否已连上 */
  const capture = useCallback(async (silent: boolean): Promise<boolean> => {
    const getSiteCookie = readShellBridge()?.getSiteCookie;
    if (!getSiteCookie) return false;
    try {
      const res = await getSiteCookie(SHORTDRAMAS_ORIGIN);
      const cookie = String(res?.cookie || '');
      if (!res?.ok || !cookie) return false;
      const resp: any = await client.post(
        '/ranking/hongguo-auth/cookie',
        { cookie },
        { headers: { 'X-Silent-Error': '1' } },
      );
      setLoggedIn(true);
      setScanning(false);
      message.success(resp?.message || '红果短剧创作者账号已连接，正在同步榜单');
      statusCbRef.current?.(true);
      return true;
    } catch (err: any) {
      if (!silent) {
        const detail = err?.response?.data?.detail || '';
        message.warning(detail || '还没检测到登录，完成扫码后再等几秒');
      }
      return false;
    }
  }, []);

  // 扫码等待期间每 2.5 秒自动检测一次；关窗 / 已连上 / 超时即停
  useEffect(() => {
    if (!open || loggedIn) return;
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
  }, [open, loggedIn, scanNonce, capture]);

  const openLoginPage = () => {
    openBrowserTabInApp(HONGGUO_LOGIN_URL);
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

  const clearCookie = async () => {
    try {
      await client.delete('/ranking/hongguo-auth/cookie');
      setLoggedIn(false);
      message.success('已清除红果短剧登录态');
      statusCbRef.current?.(false);
    } catch {
      message.error('清除失败，请稍后再试');
    }
  };

  return (
    <Modal
      open={open}
      title="扫码连接短剧创作者中心（红果短剧）"
      onCancel={onClose}
      footer={null}
      destroyOnHidden
      width={520}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <Alert
          type="info"
          showIcon
          description="红果短剧题材榜（综合/供需/飙升）、作品热播/好评/预约榜以及番茄短剧 IP 池需要短剧创作者中心的登录态。登录一次后榜单会自动同步入库，并参与「AI 解读」双榜对照。"
        />
        <Space wrap>
          <Button type="primary" icon={<QrcodeOutlined />} onClick={openLoginPage}>
            {loggedIn ? '重新打开登录页' : '打开登录页扫码'}
          </Button>
          <Button
            icon={<ReloadOutlined />}
            loading={checking}
            disabled={!canAutoCapture}
            onClick={() => void manualCheck()}
          >
            我已扫码，立即检测
          </Button>
          {loggedIn && <Tag color="success">已连接</Tag>}
        </Space>
        <Text type="secondary" style={{ fontSize: 12 }}>
          第 1 步：点上面按钮打开创作者中心；第 2 步：用手机扫码登录；第 3 步：本窗口会自动检测并保存登录态，
          不需要再粘贴 Cookie。
        </Text>
        {!loggedIn && scanning && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            等待扫码…检测到登录后会自动保存（最多等 5 分钟，也可随时点「我已扫码，立即检测」）。
          </Text>
        )}
        {!canAutoCapture && (
          <Alert
            type="warning"
            showIcon
            description="当前环境无法自动读取登录态，扫码登录请在桌面客户端中完成。"
          />
        )}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          {loggedIn ? (
            <Button danger size="small" onClick={() => void clearCookie()}>
              清除已保存登录态
            </Button>
          ) : <span />}
          <Button onClick={onClose}>关闭</Button>
        </div>
      </div>
    </Modal>
  );
}
