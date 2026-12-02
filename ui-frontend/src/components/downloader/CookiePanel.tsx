import React, { useState, useEffect, useCallback, useRef } from 'react';
import { Card, Input, Button, Space, Alert, Tag, Popconfirm, Divider } from 'antd';
import {
  SafetyCertificateOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  DeleteOutlined,
  ReloadOutlined,
  ScanOutlined,
  LoadingOutlined,
} from '@ant-design/icons';
import {
  saveCookie, getCookieStatus, validateCookie, clearCookie,
  startBrowserLogin, getLoginStatus, cancelBrowserLogin,
} from '../../api/downloader';

const { TextArea } = Input;

interface CookieHealth {
  level: 'healthy' | 'degraded' | 'blocked';
  consecutiveFailures: number;
  recentFailRate: number;
  recommendedDelay: number;
}

interface CookieStatus {
  hasCookies: boolean;
  isValid: boolean;
  lastCheckTime: string | null;
  health: CookieHealth | null;
}

interface LoginStatus {
  status: 'idle' | 'waiting' | 'success' | 'timeout' | 'error' | 'cancelled';
  message: string;
}

interface CookiePanelProps {
  onAuthSuccess?: () => void;
  hideScanLogin?: boolean;
}

const CookiePanel: React.FC<CookiePanelProps> = ({ onAuthSuccess, hideScanLogin = false }) => {
  const [cookieString, setCookieString] = useState('');
  const [status, setStatus] = useState<CookieStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [alertInfo, setAlertInfo] = useState<{ type: 'success' | 'error' | 'info'; message: string } | null>(null);
  const [loginStatus, setLoginStatus] = useState<LoginStatus | null>(null);
  const loginPollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const fetchStatus = useCallback(async () => {
    try {
      const res: any = await getCookieStatus();
      const data = res?.data ?? res;
      const h = data.health ?? null;
      setStatus({
        hasCookies: data.has_cookies ?? data.hasCookies ?? false,
        isValid: data.is_valid ?? data.isValid ?? false,
        lastCheckTime: data.last_check_time ?? data.lastCheckTime ?? null,
        health: h ? {
          level: h.level ?? 'healthy',
          consecutiveFailures: h.consecutive_failures ?? h.consecutiveFailures ?? 0,
          recentFailRate: h.recent_fail_rate ?? h.recentFailRate ?? 0,
          recommendedDelay: h.recommended_delay ?? h.recommendedDelay ?? 0,
        } : null,
      });
    } catch (err) {
      console.error('获取Cookie状态失败', err);
    }
  }, []);

  useEffect(() => {
    fetchStatus();
    return () => {
      if (loginPollRef.current) clearInterval(loginPollRef.current);
    };
  }, [fetchStatus]);

  // 启动内置浏览器登录
  const handleBrowserLogin = async () => {
    setAlertInfo(null);
    try {
      const res: any = await startBrowserLogin();
      const data = res?.data ?? res;
      setLoginStatus({ status: 'waiting', message: data.message || '请在弹出的浏览器窗口中完成登录' });
      // 开始轮询登录状态
      loginPollRef.current = setInterval(async () => {
        try {
          const pollRes: any = await getLoginStatus();
          const pollData = pollRes?.data ?? pollRes;
          const ls: LoginStatus = { status: pollData.status, message: pollData.message || '' };
          setLoginStatus(ls);
          if (ls.status === 'success') {
            if (loginPollRef.current) clearInterval(loginPollRef.current);
            loginPollRef.current = null;
            setAlertInfo({ type: 'success', message: '登录成功，Cookie 已自动保存' });
            await fetchStatus();
            onAuthSuccess?.();
          } else if (ls.status === 'timeout' || ls.status === 'error' || ls.status === 'cancelled') {
            if (loginPollRef.current) clearInterval(loginPollRef.current);
            loginPollRef.current = null;
            if (ls.status !== 'cancelled') {
              setAlertInfo({ type: 'error', message: ls.message || '登录失败' });
            }
          }
        } catch {
          // 轮询失败忽略
        }
      }, 2000);
    } catch (err: any) {
      setAlertInfo({ type: 'error', message: err?.response?.data?.detail || err?.message || '启动登录失败（请确认已安装 Playwright 浏览器）' });
    }
  };

  const handleCancelLogin = async () => {
    try {
      await cancelBrowserLogin();
    } catch { /* ignore */ }
    if (loginPollRef.current) clearInterval(loginPollRef.current);
    loginPollRef.current = null;
    setLoginStatus(null);
  };

  const handleSave = async () => {
    if (!cookieString.trim()) {
      setAlertInfo({ type: 'error', message: '请输入Cookie字符串' });
      return;
    }
    setLoading(true);
    setAlertInfo(null);
    try {
      await saveCookie(cookieString.trim());
      setAlertInfo({ type: 'success', message: 'Cookie 保存成功' });
      setCookieString('');
      await fetchStatus();
      onAuthSuccess?.();
    } catch (err: any) {
      setAlertInfo({ type: 'error', message: err?.message || 'Cookie 保存失败' });
    } finally {
      setLoading(false);
    }
  };

  const [validateReport, setValidateReport] = useState<any>(null);

  const handleValidate = async () => {
    setAlertInfo(null);
    setValidateReport(null);
    try {
      const res: any = await validateCookie();
      const data = res?.data ?? res;
      const valid = data.valid ?? data.is_valid ?? data.isValid ?? false;
      const report = data.report ?? data;

      if (valid) {
        setAlertInfo({ type: 'success', message: 'Cookie 验证通过，数据源通道已就绪' });
      } else {
        const msg = report?.session_message || data.message || 'Cookie 已失效，请重新获取';
        setAlertInfo({ type: 'error', message: msg });
      }
      setValidateReport(report);
      await fetchStatus();
    } catch (err: any) {
      setAlertInfo({ type: 'error', message: err?.message || 'Cookie 验证失败' });
    }
  };

  const handleClear = async () => {
    setAlertInfo(null);
    try {
      await clearCookie();
      setAlertInfo({ type: 'info', message: 'Cookie 已清除' });
      setStatus(null);
      await fetchStatus();
      onAuthSuccess?.();
    } catch (err: any) {
      setAlertInfo({ type: 'error', message: err?.message || '清除失败' });
    }
  };

  const renderStatusTag = () => {
    if (!status) return null;
    if (!status.hasCookies) {
      return <Tag color="default">未配置</Tag>;
    }
    return status.isValid ? (
      <Tag icon={<CheckCircleOutlined />} color="success">有效</Tag>
    ) : (
      <Tag icon={<CloseCircleOutlined />} color="error">已失效</Tag>
    );
  };

  const renderHealthTag = () => {
    const h = status?.health;
    if (!h) return null;
    if (h.level === 'blocked') {
      return <Tag icon={<CloseCircleOutlined />} color="error">疑似失效</Tag>;
    }
    if (h.level === 'degraded') {
      return <Tag color="warning">受限·自动退避</Tag>;
    }
    return <Tag icon={<CheckCircleOutlined />} color="success">健康</Tag>;
  };

  return (
    <Card
      size="small"
      title={
        <Space>
          <SafetyCertificateOutlined />
          <span>Cookie 管理</span>
          {renderStatusTag()}
          {renderHealthTag()}
        </Space>
      }
      extra={
        <Button
          type="text"
          size="small"
          icon={<ReloadOutlined spin={refreshing} />}
          onClick={async () => {
            setRefreshing(true);
            await handleValidate();
            await new Promise(resolve => setTimeout(resolve, 300));
            setRefreshing(false);
          }}
        />
      }
    >
      <Space direction="vertical" style={{ width: '100%' }} size="middle">
        {status?.lastCheckTime && (
          <Alert
            type="info"
            showIcon
            description={`上次验证时间：${status.lastCheckTime}`}
          />
        )}

        {status?.health?.level === 'degraded' && (
          <Alert
            type="warning"
            showIcon
            description={`数据源正在限流，已自动放慢请求节奏（连续失败 ${status.health.consecutiveFailures} 次，退避 ${status.health.recommendedDelay}s）。无需操作，稍候即可恢复。`}
          />
        )}
        {status?.health?.level === 'blocked' && (
          <Alert
            type="error"
            showIcon
            description={`Cookie 疑似失效（连续失败 ${status.health.consecutiveFailures} 次）。请重新扫码登录以恢复数据源通道。`}
          />
        )}

        {alertInfo && (
          <Alert
            type={alertInfo.type}
            showIcon
            closable
            onClose={() => setAlertInfo(null)}
            description={alertInfo.message}
          />
        )}

        {/* 深度验证健康报告 */}
        {validateReport && (
          <div style={{
            fontSize: 12,
            lineHeight: 1.8,
            padding: '8px 12px',
            background: validateReport.session_valid ? 'var(--ds-success-bg)' : 'var(--ds-error-bg)',
            borderRadius: 6,
            border: `1px solid ${validateReport.session_valid ? 'var(--ds-success-border)' : 'var(--ds-error-border)'}`,
            fontFamily: 'monospace',
          }}>
            <div style={{ fontWeight: 600, marginBottom: 4, fontFamily: 'sans-serif' }}>授权安全健康检查报告</div>
            <div>
              <span style={{ color: validateReport.session_valid ? 'var(--ds-success-500)' : 'var(--ds-error-500)' }}>●</span>
              {' '}读者端会话有效性: {validateReport.session_valid ? '正常' : '异常'}
              {validateReport.session_message ? ` (${validateReport.session_message})` : ''}
            </div>
            <div>
              <span style={{ color: validateReport.no_captcha !== false ? 'var(--ds-success-500)' : 'var(--ds-error-500)' }}>●</span>
              {' '}风控网关: {validateReport.no_captcha !== false ? '安全 (无滑块拦截)' : '触发验证码风控'}
            </div>
            <div>
              <span style={{ color: validateReport.font_match_rate >= 100 ? 'var(--ds-success-500)' : validateReport.font_match_rate > 0 ? 'var(--ds-warning-500)' : 'var(--ds-text-tertiary)' }}>●</span>
              {' '}字形解密引擎:{' '}
              {validateReport.font_match_rate >= 100
                ? `100% 零误差就绪 (${validateReport.font_matched_glyphs}/${validateReport.font_total_glyphs} 字形碰撞)`
                : validateReport.font_match_rate > 0
                  ? `匹配率 ${validateReport.font_match_rate.toFixed(1)}% (${validateReport.font_matched_glyphs}/${validateReport.font_total_glyphs})`
                  : validateReport.font_match_rate === -1
                    ? '未测试 (响应中无字体数据)'
                    : '未就绪'}
              {validateReport.self_healed > 0 && ` [自愈修复 ${validateReport.self_healed} 个字形]`}
            </div>
          </div>
        )}

        {!hideScanLogin && (
          <>
            {/* 极速扫码/验证码登录 */}
            {loginStatus?.status === 'waiting' ? (
              <Alert
                type="info"
                showIcon
                icon={<LoadingOutlined />}
                description={
                  <Space direction="vertical" size={4}>
                    <span>{loginStatus.message || '等待登录中...'}</span>
                    <Button size="small" danger onClick={handleCancelLogin}>取消登录</Button>
                  </Space>
                }
              />
            ) : (
              <Button
                type="primary"
                icon={<ScanOutlined />}
                onClick={handleBrowserLogin}
                block
                style={{ background: 'linear-gradient(135deg, var(--ds-primary) 0%, var(--ds-accent) 100%)', border: 'none' }}
              >
                扫码 / 验证码登录（推荐）
              </Button>
            )}

            <Divider plain style={{ margin: '4px 0' }}>高级：手动粘贴 Cookie</Divider>
          </>
        )}

        <TextArea
          rows={4}
          placeholder="粘贴从浏览器获取的 Cookie 字符串..."
          value={cookieString}
          onChange={(e) => setCookieString(e.target.value)}
          allowClear
        />

        <Space wrap>
          <Button
            type="primary"
            onClick={handleSave}
            loading={loading}
            disabled={!cookieString.trim()}
          >
            保存Cookie
          </Button>
          <Popconfirm
            title="确认清除"
            description="确定要清除已保存的 Cookie 吗？"
            onConfirm={handleClear}
            okText="确定"
            cancelText="取消"
          >
            <Button
              danger
              icon={<DeleteOutlined />}
              disabled={!status?.hasCookies}
            >
              清除
            </Button>
          </Popconfirm>
        </Space>
      </Space>
    </Card>
  );
};

export default CookiePanel;
