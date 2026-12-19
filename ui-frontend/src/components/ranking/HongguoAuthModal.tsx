/**
 * 红果短剧创作者中心 · 官方登录弹窗（排行榜 / AI 扫榜共用）。
 *
 * 两条登录路径，界面上都只说「登录」，不让用户碰任何要复制粘贴的东西：
 *   - 桌面客户端（canAutoCapture）：应用内浏览器打开创作者中心，用户用
 *     手机号验证码 / 密码登录，本机自动读取内置浏览器里该站点的登录态
 *     交后端校验保存（壳内只允许 shortdramas.com，见 desktop/main.mjs 的
 *     SITE_COOKIE_ALLOWLIST，不暴露其他网站的登录态）。
 *   - 非桌面壳（系统浏览器打开前端等）：调后端
 *     POST /ranking/hongguo-auth/login/start 打开官方登录窗口（Playwright），
 *     轮询 GET .../login/status，成功自动关窗回调；等待中可
 *     POST .../login/cancel 取消，关弹窗也会取消未完成的官方登录。
 *
 * 状态区读 GET /ranking/hongguo-auth/status：logged_in / saved_at /
 * last_verified_at / needs_relogin（后端新字段；旧后端缺字段时按未记录展示，
 * 不编时间）。退出登录调 DELETE /ranking/hongguo-auth/cookie，点之前先在
 * 弹窗内明示后果、二次确认。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Alert, Button, message, Modal, Space, Tag, Typography } from 'antd';
import { LoginOutlined, LogoutOutlined, ReloadOutlined } from '@ant-design/icons';
import client from '@/api/client';
import { registerPendingBrowserTabUrl } from '@/components/browser/shellNewTab';
import { readShellBridge } from '@/components/browser/shellBridge';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import { PlatformLogo } from './PlatformLogo';

const { Text } = Typography;

/** 短剧创作者中心：未登录时会自动跳到官方登录页（手机号验证码 / 密码） */
export const HONGGUO_LOGIN_URL = 'https://www.shortdramas.com/page/datacenter/ranking?rank=5';
/** 登录页固定占用一个浏览器标签：重复点击只回到它，不再一次开一个新标签 */
const HONGGUO_LOGIN_TAB_ID = 'browser-hongguo-auth';
const SHORTDRAMAS_ORIGIN = 'https://www.shortdramas.com';
/** 自动检测间隔与最长等待：登录通常十几秒，给足 5 分钟 */
const POLL_INTERVAL_MS = 2500;
const POLL_MAX_MS = 5 * 60 * 1000;
/** 官方登录状态轮询连续失败到这个次数才判失败（单次抖动不打扰用户） */
const OFFICIAL_POLL_MAX_FAILS = 5;

export interface HongguoAuthStatus {
  loggedIn: boolean;
  /** 登录状态保存时间（后端 saved_at 原样保留，展示时再格式化） */
  savedAt: string;
  /** 最近一次校验通过时间（后端 last_verified_at） */
  lastVerifiedAt: string;
  /** 已保存的登录状态已失效、需要重新登录 */
  needsRelogin: boolean;
}

export const EMPTY_HONGGUO_AUTH_STATUS: HongguoAuthStatus = {
  loggedIn: false,
  savedAt: '',
  lastVerifiedAt: '',
  needsRelogin: false,
};

type Raw = Record<string, unknown>;

function asRaw(v: unknown): Raw {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Raw) : {};
}

/** client 拦截器已解包一层，但测试 / 旧调用可能仍带 data；两种形状都认。 */
function unwrapPayload(resp: unknown): Raw {
  const data = asRaw((resp as Raw)?.data ?? resp);
  const inner = asRaw(data.data);
  const looksLikePayload = [
    'logged_in', 'loggedIn', 'saved_at', 'savedAt', 'needs_relogin', 'needsRelogin',
    'status', 'success', 'message',
  ].some((k) => k in data);
  return !looksLikePayload && Object.keys(inner).length > 0 ? inner : data;
}

function pickBool(obj: Raw, keys: string[]): boolean {
  for (const k of keys) {
    const v = obj[k];
    if (v === true || v === 1 || v === '1' || v === 'true') return true;
    if (v === false || v === 0 || v === '0' || v === 'false') return false;
  }
  return false;
}

function pickStr(obj: Raw, keys: string[]): string {
  for (const k of keys) {
    const v = obj[k];
    if (typeof v === 'string' && v.trim()) return v.trim();
    if (typeof v === 'number' && Number.isFinite(v)) return String(v);
  }
  return '';
}

/** status 端点响应 → 前端形状（snake/camel 都认；缺字段 = 未记录，不编造）。 */
export function normalizeHongguoAuthStatus(resp: unknown): HongguoAuthStatus {
  const payload = unwrapPayload(resp);
  const auth = asRaw(payload.auth);
  const src: Raw = { ...auth, ...payload };
  return {
    loggedIn: pickBool(src, ['logged_in', 'loggedIn', 'connected', 'has_cookie', 'hasCookie']),
    savedAt: pickStr(src, ['saved_at', 'savedAt', 'login_saved_at', 'updated_at', 'updatedAt']),
    lastVerifiedAt: pickStr(src, [
      'last_verified_at', 'lastVerifiedAt', 'verified_at', 'verifiedAt', 'last_checked_at',
    ]),
    needsRelogin: pickBool(src, ['needs_relogin', 'needsRelogin', 'need_relogin', 'expired']),
  };
}

/** ISO 时间 → 本地「YYYY-MM-DD HH:mm」；解析不了就原样显示后端给的字符串。 */
export function formatHongguoAuthTime(raw: string): string {
  const text = String(raw || '').trim();
  if (!text) return '';
  const ts = new Date(text).getTime();
  if (!Number.isFinite(ts)) return text;
  const d = new Date(ts);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export type OfficialLoginState = 'waiting' | 'success' | 'failed' | 'cancelled' | 'idle';

export interface OfficialLoginStatus {
  state: OfficialLoginState;
  message: string;
  auth: HongguoAuthStatus;
}

/**
 * login/start 与 login/status 响应 → 统一状态。后端另一线在建，字段做防御性
 * 兼容：status 文案多种写法都认；logged_in=true 直接判成功；success=false
 * 且不在等待中判失败。判不准时按 waiting 处理（继续轮询到超时），
 * 绝不把「还没登录完」误报成失败或成功。
 */
export function normalizeOfficialLoginStatus(resp: unknown): OfficialLoginStatus {
  const payload = unwrapPayload(resp);
  const auth = normalizeHongguoAuthStatus(payload);
  const msg = pickStr(payload, ['message', 'msg', 'detail']);
  const rawState = pickStr(payload, ['status', 'state', 'phase']).toLowerCase();

  if (['cancelled', 'canceled', 'cancel'].includes(rawState)) {
    return { state: 'cancelled', message: msg, auth };
  }
  if (auth.loggedIn && !auth.needsRelogin) {
    return { state: 'success', message: msg, auth };
  }
  if (['success', 'succeeded', 'logged_in', 'done', 'completed', 'ok', 'connected'].includes(rawState)) {
    // 后端明说成功但没带 logged_in：以状态为准，登录态视为已保存。
    return { state: 'success', message: msg, auth: { ...auth, loggedIn: true, needsRelogin: false } };
  }
  if (['failed', 'error', 'timeout', 'timed_out', 'expired', 'auth_required'].includes(rawState)) {
    return { state: 'failed', message: msg, auth };
  }
  if (['idle', 'not_started', 'none'].includes(rawState)) {
    return { state: 'idle', message: msg, auth };
  }
  if (payload.success === false && !['waiting', 'running', 'pending', 'opening', 'logging_in', 'in_progress', 'started'].includes(rawState)) {
    return { state: 'failed', message: msg, auth };
  }
  return { state: 'waiting', message: msg, auth };
}

function errorDetail(err: unknown): string {
  const e = err as { response?: { data?: Raw }; message?: string };
  return pickStr(asRaw(e?.response?.data), ['detail', 'message', 'msg']);
}

export interface HongguoAuthModalProps {
  open: boolean;
  onClose: () => void;
  /** 登录态变化时回调（true=已连接），父组件据此刷新榜单与按钮文案 */
  onStatusChange?: (loggedIn: boolean) => void;
}

export default function HongguoAuthModal({ open, onClose, onStatusChange }: HongguoAuthModalProps) {
  const [authStatus, setAuthStatus] = useState<HongguoAuthStatus>(EMPTY_HONGGUO_AUTH_STATUS);
  const [statusLoading, setStatusLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [checking, setChecking] = useState(false);
  /** 每点一次「打开创作者中心登录」就重启一轮自动检测（effect 依赖它） */
  const [scanNonce, setScanNonce] = useState(0);
  /** 非桌面壳官方登录窗口：idle / starting / waiting / failed / cancelled */
  const [officialPhase, setOfficialPhase] = useState<'idle' | 'starting' | 'waiting' | 'failed' | 'cancelled'>('idle');
  const [officialMessage, setOfficialMessage] = useState('');
  const [confirmingLogout, setConfirmingLogout] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  const canAutoCapture = Boolean(readShellBridge()?.getSiteCookie);
  const navigate = useNavigate();
  const { loggedIn, savedAt, lastVerifiedAt, needsRelogin } = authStatus;
  /** 有已保存的登录状态（已连接或已失效待重登）才给退出入口 */
  const hasSavedLogin = loggedIn || needsRelogin || Boolean(savedAt);
  const officialBusy = officialPhase === 'starting' || officialPhase === 'waiting';

  // 回调放进 ref：父组件用内联箭头函数也不会反复重启轮询
  const statusCbRef = useRef(onStatusChange);
  useEffect(() => {
    statusCbRef.current = onStatusChange;
  }, [onStatusChange]);
  // 连上后自动关窗（用户反馈：登录成功弹窗还杵着不关）
  const closeCbRef = useRef(onClose);
  useEffect(() => {
    closeCbRef.current = onClose;
  }, [onClose]);
  const officialPhaseRef = useRef(officialPhase);
  useEffect(() => {
    officialPhaseRef.current = officialPhase;
  }, [officialPhase]);

  /** 登录成功收尾（两条路径共用）：更新状态区、回调父组件、自动关窗。 */
  const handleConnected = useCallback((next: HongguoAuthStatus, successMessage?: string) => {
    setAuthStatus({ ...next, loggedIn: true, needsRelogin: false });
    setScanning(false);
    setOfficialPhase('idle');
    setOfficialMessage('');
    setConfirmingLogout(false);
    message.success(successMessage || '红果短剧创作者账号已连接，正在同步榜单');
    statusCbRef.current?.(true);
    closeCbRef.current?.();
  }, []);

  const refreshStatus = useCallback(async () => {
    setStatusLoading(true);
    try {
      const res = await client.get('/ranking/hongguo-auth/status', {
        headers: { 'X-Silent-Error': '1' },
      });
      setAuthStatus(normalizeHongguoAuthStatus(res));
    } catch {
      /* 读不到就保留当前展示，不打扰用户 */
    } finally {
      setStatusLoading(false);
    }
  }, []);

  // 打开时读一次当前登录状态（状态区展示 + 决定按钮文案）
  useEffect(() => {
    if (!open) return;
    setConfirmingLogout(false);
    void refreshStatus();
  }, [open, refreshStatus]);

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
      const payload = unwrapPayload(resp);
      handleConnected(
        normalizeHongguoAuthStatus(payload),
        pickStr(payload, ['message', 'msg']) || undefined,
      );
      return true;
    } catch (err) {
      if (!silent) {
        message.warning(errorDetail(err) || '还没检测到登录，完成登录后再等几秒');
      }
      return false;
    }
  }, [handleConnected]);

  // 桌面壳：未连接 / 需重新登录时每 2.5 秒自动检测一次；关窗 / 已连上 / 超时即停。
  // 非桌面壳不跑这条（读不到内置浏览器登录态，官方窗口路径在下方）。
  useEffect(() => {
    if (!open || !canAutoCapture || (loggedIn && !needsRelogin)) return;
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
  }, [open, canAutoCapture, loggedIn, needsRelogin, scanNonce, capture]);

  // 非桌面壳：官方登录窗口打开后轮询 login/status，成功自动关窗回调。
  useEffect(() => {
    if (!open || officialPhase !== 'waiting') return;
    let cancelled = false;
    let polling = false;
    let fails = 0;
    const startedAt = Date.now();
    const tick = async () => {
      if (cancelled || polling) return;
      if (Date.now() - startedAt > POLL_MAX_MS) {
        setOfficialPhase('failed');
        setOfficialMessage('等待登录超时，官方登录窗口已取消。请重新打开官方登录窗口再试。');
        void client.post('/ranking/hongguo-auth/login/cancel', {}, {
          headers: { 'X-Silent-Error': '1' },
        }).catch(() => undefined);
        return;
      }
      polling = true;
      try {
        const res = await client.get('/ranking/hongguo-auth/login/status', {
          headers: { 'X-Silent-Error': '1' },
        });
        if (cancelled) return;
        fails = 0;
        const next = normalizeOfficialLoginStatus(res);
        if (next.state === 'success') {
          handleConnected(next.auth, next.message || undefined);
        } else if (next.state === 'failed' || next.state === 'cancelled' || next.state === 'idle') {
          setOfficialPhase(next.state === 'cancelled' ? 'cancelled' : 'failed');
          setOfficialMessage(
            next.message
            || (next.state === 'cancelled'
              ? '官方登录已取消，未保存新的登录状态。'
              : '官方登录未完成，未保存新的登录状态。请重新打开官方登录窗口再试。'),
          );
        } else if (next.message) {
          setOfficialMessage(next.message);
        }
      } catch {
        if (cancelled) return;
        fails += 1;
        if (fails >= OFFICIAL_POLL_MAX_FAILS) {
          setOfficialPhase('failed');
          setOfficialMessage('登录状态暂时读不到，官方登录可能未完成。请重新打开官方登录窗口再试。');
        }
      } finally {
        polling = false;
      }
    };
    void tick();
    const timer = setInterval(() => void tick(), POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [open, officialPhase, handleConnected]);

  const openLoginPage = () => {
    // 固定一个登录标签页并**切过去**（重复点击只回到它，不再开一串后台新标签）。
    // 站点只有「手机号验证码 / 密码」两种登录方式；这里只负责把登录页放到眼前，
    // 登录态仍由上方轮询自动检测并保存。
    registerPendingBrowserTabUrl(HONGGUO_LOGIN_TAB_ID, HONGGUO_LOGIN_URL);
    useEditorTabsStore.getState().openTab({
      key: HONGGUO_LOGIN_TAB_ID,
      kind: 'browser',
      id: HONGGUO_LOGIN_TAB_ID,
      path: `/browser/${HONGGUO_LOGIN_TAB_ID}`,
      title: '红果短剧创作者中心',
    });
    navigate(`/browser/${HONGGUO_LOGIN_TAB_ID}`);
    setScanNonce((n) => n + 1);
  };

  /** 非桌面壳：打开后端官方登录窗口，之后由轮询 effect 接管。 */
  const startOfficialLogin = async () => {
    if (officialBusy) return;
    setOfficialPhase('starting');
    setOfficialMessage('');
    setConfirmingLogout(false);
    try {
      const res = await client.post('/ranking/hongguo-auth/login/start', {}, {
        headers: { 'X-Silent-Error': '1' },
      });
      const next = normalizeOfficialLoginStatus(res);
      if (next.state === 'success') {
        handleConnected(next.auth, next.message || undefined);
        return;
      }
      if (next.state === 'failed' || next.state === 'cancelled') {
        setOfficialPhase(next.state);
        setOfficialMessage(next.message || '打开官方登录窗口失败，请稍后再试。');
        return;
      }
      setOfficialPhase('waiting');
      setOfficialMessage(
        next.message
        || '官方登录窗口已打开，请在窗口中用手机号验证码或密码登录；登录成功后这里会自动保存并关闭。',
      );
    } catch (err) {
      setOfficialPhase('failed');
      setOfficialMessage(errorDetail(err) || '打开官方登录窗口失败，请确认后端已启动后重试。');
    }
  };

  const cancelOfficialLogin = async () => {
    // 先停本地轮询再发取消：取消请求慢/失败也不让状态机继续等。
    setOfficialPhase('cancelled');
    try {
      await client.post('/ranking/hongguo-auth/login/cancel', {}, {
        headers: { 'X-Silent-Error': '1' },
      });
      setOfficialMessage('已取消官方登录，未保存新的登录状态。');
    } catch {
      setOfficialMessage('取消请求未确认，官方登录窗口可能仍打开，可手动关闭该窗口；未保存新的登录状态。');
    }
  };

  /** 用户关弹窗：官方登录还在等就一并取消，不留一个没人管的登录窗口。 */
  const handleClose = () => {
    if (officialPhaseRef.current === 'waiting' || officialPhaseRef.current === 'starting') {
      setOfficialPhase('cancelled');
      void client.post('/ranking/hongguo-auth/login/cancel', {}, {
        headers: { 'X-Silent-Error': '1' },
      }).catch(() => undefined);
    }
    onClose();
  };

  const manualCheck = async () => {
    setChecking(true);
    try {
      await capture(false);
    } finally {
      setChecking(false);
    }
  };

  const logout = async () => {
    setLoggingOut(true);
    try {
      await client.delete('/ranking/hongguo-auth/cookie');
      setAuthStatus(EMPTY_HONGGUO_AUTH_STATUS);
      setConfirmingLogout(false);
      setOfficialPhase('idle');
      setOfficialMessage('');
      message.success('已退出红果短剧创作者账号，本机保存的登录状态已删除');
      statusCbRef.current?.(false);
    } catch {
      message.error('退出登录失败，请稍后再试');
    } finally {
      setLoggingOut(false);
    }
  };

  const statusTag = needsRelogin ? (
    <Tag color="warning">需重新登录</Tag>
  ) : loggedIn ? (
    <Tag color="success">已连接</Tag>
  ) : (
    <Tag>未连接</Tag>
  );

  return (
    <Modal
      open={open}
      title={<span style={{display:'inline-flex',alignItems:'center',gap:8}}><PlatformLogo platformId="hongguo" size={22} fallbackMark="果" />连接短剧创作者中心（红果短剧）</span>}
      onCancel={handleClose}
      footer={null}
      destroyOnHidden
      width={520}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <Alert
          type="info"
          showIcon
          description="红果短剧题材榜（综合/供需/飙升）、作品热播/好评/预约榜以及番茄短剧 IP 池需要短剧创作者中心的登录状态。登录一次后榜单会自动同步入库，并参与「AI 解读」双榜对照。"
        />

        {/* 状态区：已连接 / 保存时间 / 最近校验 / 需重新登录 */}
        <div
          aria-label="红果登录状态"
          style={{
            border: '1px solid var(--ds-border)',
            borderRadius: 10,
            padding: '10px 12px',
            display: 'flex',
            flexDirection: 'column',
            gap: 6,
          }}
        >
          <Space wrap>
            <Text strong>登录状态</Text>
            {statusTag}
            <Button
              size="small"
              type="text"
              icon={<ReloadOutlined spin={statusLoading} />}
              loading={statusLoading}
              onClick={() => void refreshStatus()}
            >
              刷新状态
            </Button>
          </Space>
          <Text type="secondary" style={{ fontSize: 12 }}>
            保存时间：{savedAt ? formatHongguoAuthTime(savedAt) : '暂无记录'}
            {' · '}
            最近校验：{lastVerifiedAt ? formatHongguoAuthTime(lastVerifiedAt) : '尚未校验'}
          </Text>
          {needsRelogin && (
            <Text type="warning" style={{ fontSize: 12 }}>
              已保存的登录状态已失效，需要重新登录后才能继续同步红果榜单。
            </Text>
          )}
        </div>

        {canAutoCapture ? (
          <>
            <Space wrap>
              <Button type="primary" icon={<LoginOutlined />} onClick={openLoginPage}>
                {needsRelogin ? '重新登录' : loggedIn ? '重新打开登录页' : '打开创作者中心登录'}
              </Button>
              <Button
                icon={<ReloadOutlined />}
                loading={checking}
                onClick={() => void manualCheck()}
              >
                我已登录，立即检测
              </Button>
            </Space>
            <Text type="secondary" style={{ fontSize: 12 }}>
              第 1 步：点上面按钮打开创作者中心（会自动切到浏览器标签）；第 2 步：用手机号验证码或密码登录；
              第 3 步：登录成功后回到这里，本窗口会自动检测并保存登录状态，不需要复制粘贴任何东西。
            </Text>
            {(!loggedIn || needsRelogin) && scanning && (
              <Text type="secondary" style={{ fontSize: 12 }}>
                等待登录…检测到登录后会自动保存（最多等 5 分钟，也可随时点「我已登录，立即检测」）。
              </Text>
            )}
          </>
        ) : (
          <>
            <Space wrap>
              <Button
                type="primary"
                icon={<LoginOutlined />}
                loading={officialPhase === 'starting'}
                disabled={officialPhase === 'waiting'}
                onClick={() => void startOfficialLogin()}
              >
                {officialPhase === 'waiting'
                  ? '等待官方窗口登录…'
                  : needsRelogin
                    ? '重新打开官方登录窗口'
                    : loggedIn
                      ? '重新登录（打开官方登录窗口）'
                      : '打开官方登录窗口'}
              </Button>
              {officialBusy && (
                <Button onClick={() => void cancelOfficialLogin()}>取消登录</Button>
              )}
            </Space>
            <Text type="secondary" style={{ fontSize: 12 }}>
              当前不是桌面客户端，将通过官方登录窗口登录：第 1 步点上面按钮打开窗口；
              第 2 步在窗口中用手机号验证码或密码登录；第 3 步登录成功后本窗口会自动保存并关闭，
              不需要复制粘贴任何东西。
            </Text>
            {officialMessage && (
              <Alert
                type={officialPhase === 'failed' ? 'warning' : 'info'}
                showIcon
                description={officialMessage}
              />
            )}
          </>
        )}

        {confirmingLogout && (
          <Alert
            type="warning"
            showIcon
            title="确定退出登录？"
            description="退出后将删除本机保存的红果短剧创作者登录状态，红果榜单同步会暂停；已同步入库的榜单数据不会被删除。再次同步前需要重新登录。"
            action={(
              <Space orientation="vertical" size={6}>
                <Button danger size="small" loading={loggingOut} onClick={() => void logout()}>
                  确认退出
                </Button>
                <Button size="small" disabled={loggingOut} onClick={() => setConfirmingLogout(false)}>
                  取消
                </Button>
              </Space>
            )}
          />
        )}

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          {hasSavedLogin && !confirmingLogout ? (
            <Button
              danger
              size="small"
              icon={<LogoutOutlined />}
              onClick={() => setConfirmingLogout(true)}
            >
              退出登录
            </Button>
          ) : <span />}
          <Button onClick={handleClose}>关闭</Button>
        </div>
      </div>
    </Modal>
  );
}
