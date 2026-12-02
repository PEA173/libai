/**
 * AccountVaultPopover.tsx — 内置浏览器「账号密码与登录状态」管理面板
 *
 * 能力：
 * 1. 工具栏图标实时展示当前站点登录状态（绿点=已登录）与已保存账号数量；
 * 2. 「当前站点」页签：查看当前域名真实登录态、一键退出当前站点登录、
 *    一键自动填充已保存账号、从当前页面提取或手动新增保存密码；
 * 3. 「全部账号与登录态」页签：搜索/查看/复制/删除全部已保存账号（系统级加密），
 *    并列出全部保持登录的网站支持逐站点清除登录态。
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { App as AntdApp, Badge, Button, Divider, Empty, Input, Popover, Space, Tabs, Tag, Tooltip, Typography } from 'antd';
import {
  CopyOutlined,
  DeleteOutlined,
  EyeInvisibleOutlined,
  EyeOutlined,
  KeyOutlined,
  LoginOutlined,
  LogoutOutlined,
  PlusOutlined,
  SafetyCertificateOutlined,
  UserOutlined,
} from '@ant-design/icons';
import type { WebviewController } from './webviewPool';
import {
  type BrowserLoginStatus,
  type SavedCredential,
  autofillPageLoginForm,
  clearSiteLoginStatus,
  deleteVaultCredential,
  detectPageLoginForm,
  extractOrigin,
  fetchBrowserLoginStatus,
  listVaultCredentials,
  saveVaultCredential,
} from './credentialAutofill';

const { Text } = Typography;

export interface AccountVaultPopoverProps {
  currentUrl: string;
  currentTitle: string;
  getController: () => WebviewController | null;
  onNavigate: (url: string) => void;
  onReload?: () => void;
}

export const AccountVaultPopover: React.FC<AccountVaultPopoverProps> = ({
  currentUrl,
  currentTitle,
  getController,
  onNavigate,
  onReload,
}) => {
  const { message } = AntdApp.useApp();
  const [open, setOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<'current' | 'all'>('current');
  const [allCredentials, setAllCredentials] = useState<SavedCredential[]>([]);
  const [loginStatus, setLoginStatus] = useState<BrowserLoginStatus>({
    ok: false,
    current: { domain: '', loggedIn: false, cookieCount: 0, authCookieCount: 0 },
    activeSites: [],
  });
  const [searchText, setSearchText] = useState('');
  const [revealedIds, setRevealedIds] = useState<Record<string, boolean>>({});
  const [adding, setAdding] = useState(false);
  const [draftUser, setDraftUser] = useState('');
  const [draftPwd, setDraftPwd] = useState('');
  const [draftSiteName, setDraftSiteName] = useState('');

  const currentOrigin = useMemo(() => extractOrigin(currentUrl), [currentUrl]);

  const refreshData = useCallback(async () => {
    const [creds, status] = await Promise.all([
      listVaultCredentials(),
      fetchBrowserLoginStatus(currentUrl),
    ]);
    setAllCredentials(creds);
    setLoginStatus(status);
  }, [currentUrl]);

  useEffect(() => {
    void refreshData();
  }, [refreshData]);

  useEffect(() => {
    if (open) {
      void refreshData();
    }
  }, [open, refreshData]);

  const currentSiteCredentials = useMemo(
    () => (currentOrigin ? allCredentials.filter((c) => c.origin === currentOrigin) : []),
    [allCredentials, currentOrigin],
  );

  const filteredCredentials = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    if (!q) return allCredentials;
    return allCredentials.filter(
      (c) =>
        c.siteName.toLowerCase().includes(q) ||
        c.origin.toLowerCase().includes(q) ||
        c.username.toLowerCase().includes(q),
    );
  }, [allCredentials, searchText]);

  const handleAutofill = async (cred: SavedCredential) => {
    const ctrl = getController();
    const res = await autofillPageLoginForm(ctrl, cred.username, cred.password);
    if (res.ok) {
      message.success(`已自动填充账号：${cred.username}`);
      setOpen(false);
    } else {
      message.warning('当前页面未检测到可填充的登录输入框，可先点进登录页后再填充');
    }
  };

  const handleExtractFromPage = async () => {
    const ctrl = getController();
    const detected = await detectPageLoginForm(ctrl);
    if (!detected || (!detected.username && !detected.password)) {
      setAdding(true);
      setDraftSiteName(currentTitle || loginStatus.current.domain || '');
      message.info('当前页未读取到已输入的账号密码，请手动填写后保存');
      return;
    }
    setAdding(true);
    setDraftSiteName(detected.title || currentTitle || loginStatus.current.domain || '');
    setDraftUser(detected.username);
    setDraftPwd(detected.password);
    if (detected.username && detected.password) {
      message.success('已从当前页面提取到账号密码，确认后点击保存即可');
    }
  };

  const handleSaveManual = async () => {
    if (!currentOrigin) {
      message.warning('当前页面不是普通网页，无法保存密码');
      return;
    }
    if (!draftUser.trim() || !draftPwd) {
      message.warning('请填写账号和密码');
      return;
    }
    const res = await saveVaultCredential({
      origin: currentOrigin,
      siteName: draftSiteName.trim() || currentTitle || loginStatus.current.domain,
      username: draftUser.trim(),
      password: draftPwd,
    });
    if (res.ok) {
      message.success('账号密码已加密保存');
      setAdding(false);
      setDraftUser('');
      setDraftPwd('');
      setDraftSiteName('');
      await refreshData();
    } else {
      message.error(res.error || '保存失败');
    }
  };

  const handleDelete = async (id: string) => {
    const ok = await deleteVaultCredential(id);
    if (ok) {
      message.success('已删除该条账号记录');
      await refreshData();
    }
  };

  const handleCopy = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      message.success(`已复制${label}`);
    } catch (err) {
      console.warn('复制失败:', err);
      message.error('复制失败');
    }
  };

  const handleSignOutSite = async (domain: string, reloadAfter = false) => {
    const ok = await clearSiteLoginStatus(domain);
    if (ok) {
      message.success(`已清除 ${domain} 的登录状态`);
      await refreshData();
      if (reloadAfter) onReload?.();
    } else {
      message.error('清除登录状态失败');
    }
  };

  const isLoggedInCurrent = loginStatus.current.loggedIn;
  const tooltipText = currentOrigin
    ? `账号与密码 · ${isLoggedInCurrent ? '当前站点已登录' : '未登录'}${currentSiteCredentials.length > 0 ? ` · ${currentSiteCredentials.length} 个已保存账号` : ''}`
    : '账号密码与登录状态';

  const content = (
    <div style={{ width: 360 }}>
      <Tabs
        size="small"
        activeKey={activeTab}
        onChange={(k) => setActiveTab(k as 'current' | 'all')}
        items={[
          {
            key: 'current',
            label: (
              <Space size={4}>
                <UserOutlined />
                <span>当前站点</span>
                {currentSiteCredentials.length > 0 && (
                  <Tag color="blue" style={{ margin: 0, fontSize: 10, lineHeight: '16px', padding: '0 4px' }}>
                    {currentSiteCredentials.length}
                  </Tag>
                )}
              </Space>
            ),
            children: (
              <Space direction="vertical" size={10} style={{ width: '100%' }}>
                {/* 当前站点登录态卡片 */}
                <div
                  style={{
                    padding: '10px 12px',
                    borderRadius: 8,
                    background: 'var(--ds-canvas)',
                    border: '1px solid var(--ds-border)',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {loginStatus.current.domain || '未打开网页'}
                      </div>
                      <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
                        {currentOrigin
                          ? isLoggedInCurrent
                            ? `会话保持中（${loginStatus.current.cookieCount} 条站点 Cookie）`
                            : '当前未检测到登录会话'
                          : '打开任意 http/https 网站即可查看登录态'}
                      </div>
                    </div>
                    {currentOrigin && (
                      <Tag color={isLoggedInCurrent ? 'success' : 'default'} style={{ margin: 0 }}>
                        {isLoggedInCurrent ? '已登录' : '未登录'}
                      </Tag>
                    )}
                  </div>
                  {currentOrigin && isLoggedInCurrent && (
                    <div style={{ marginTop: 8, display: 'flex', justifyContent: 'flex-end' }}>
                      <Button
                        size="small"
                        danger
                        type="text"
                        icon={<LogoutOutlined />}
                        onClick={() => void handleSignOutSite(loginStatus.current.domain, true)}
                      >
                        退出当前站点登录
                      </Button>
                    </div>
                  )}
                </div>

                {/* 当前站点已保存账号（支持一键自动填充） */}
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <Text strong style={{ fontSize: 12 }}>本站点已保存账号</Text>
                  {currentOrigin && (
                    <Space size={4}>
                      <Button size="small" type="link" style={{ padding: 0, fontSize: 12 }} onClick={() => void handleExtractFromPage()}>
                        提取页面账号
                      </Button>
                      <Button
                        size="small"
                        type="text"
                        icon={<PlusOutlined />}
                        onClick={() => {
                          setAdding((v) => !v);
                          setDraftSiteName(currentTitle || loginStatus.current.domain || '');
                        }}
                      />
                    </Space>
                  )}
                </div>

                {adding && currentOrigin && (
                  <div
                    style={{
                      padding: 10,
                      borderRadius: 8,
                      border: '1px solid var(--ds-border)',
                      background: 'var(--ds-surface)',
                    }}
                  >
                    <Space direction="vertical" size={6} style={{ width: '100%' }}>
                      <Input
                        size="small"
                        value={draftSiteName}
                        onChange={(e) => setDraftSiteName(e.target.value)}
                        placeholder="站点名称（如：番茄作家平台）"
                      />
                      <Input
                        size="small"
                        value={draftUser}
                        onChange={(e) => setDraftUser(e.target.value)}
                        placeholder="账号 / 手机号 / 邮箱"
                      />
                      <Input.Password
                        size="small"
                        value={draftPwd}
                        onChange={(e) => setDraftPwd(e.target.value)}
                        placeholder="密码（本地系统级加密存储）"
                      />
                      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
                        <Button size="small" onClick={() => setAdding(false)}>取消</Button>
                        <Button size="small" type="primary" onClick={() => void handleSaveManual()}>保存</Button>
                      </div>
                    </Space>
                  </div>
                )}

                {currentSiteCredentials.length === 0 ? (
                  <div style={{ padding: '14px 0', textAlign: 'center', fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                    {currentOrigin ? '当前站点暂无已保存账号，可点击右上角 + 添加' : '请先打开需要登录的网站'}
                  </div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 200, overflowY: 'auto' }}>
                    {currentSiteCredentials.map((cred) => (
                      <div
                        key={cred.id}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                          padding: '8px 10px',
                          borderRadius: 8,
                          border: '1px solid var(--ds-border)',
                          background: 'var(--ds-surface)',
                        }}
                      >
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {cred.username}
                          </div>
                          <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                            {revealedIds[cred.id] ? cred.password : '••••••••'}
                          </div>
                        </div>
                        <Space size={2}>
                          <Tooltip title="一键自动填充到当前登录框">
                            <Button
                              size="small"
                              type="primary"
                              icon={<LoginOutlined />}
                              onClick={() => void handleAutofill(cred)}
                            >
                              填充
                            </Button>
                          </Tooltip>
                          <Button
                            size="small"
                            type="text"
                            icon={revealedIds[cred.id] ? <EyeInvisibleOutlined /> : <EyeOutlined />}
                            onClick={() => setRevealedIds((p) => ({ ...p, [cred.id]: !p[cred.id] }))}
                          />
                          <Button
                            size="small"
                            type="text"
                            danger
                            icon={<DeleteOutlined />}
                            onClick={() => void handleDelete(cred.id)}
                          />
                        </Space>
                      </div>
                    ))}
                  </div>
                )}
              </Space>
            ),
          },
          {
            key: 'all',
            label: (
              <Space size={4}>
                <KeyOutlined />
                <span>密码库与登录态</span>
              </Space>
            ),
            children: (
              <Space direction="vertical" size={10} style={{ width: '100%' }}>
                <Input
                  size="small"
                  allowClear
                  value={searchText}
                  onChange={(e) => setSearchText(e.target.value)}
                  placeholder="搜索网站或账号..."
                />

                <div style={{ maxHeight: 190, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {filteredCredentials.length === 0 ? (
                    <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无已保存密码" style={{ margin: '12px 0' }} />
                  ) : (
                    filteredCredentials.map((cred) => (
                      <div
                        key={cred.id}
                        style={{
                          padding: '7px 10px',
                          borderRadius: 8,
                          border: '1px solid var(--ds-border)',
                          background: 'var(--ds-surface)',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 8,
                        }}
                      >
                        <div
                          style={{ minWidth: 0, flex: 1, cursor: 'pointer' }}
                          onClick={() => {
                            onNavigate(cred.origin);
                            setOpen(false);
                          }}
                          title={`点击打开 ${cred.origin}`}
                        >
                          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {cred.siteName || cred.origin}
                          </div>
                          <div style={{ fontSize: 11, color: 'var(--ds-text-secondary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {cred.username} · {revealedIds[cred.id] ? cred.password : '••••••••'}
                          </div>
                        </div>
                        <Space size={2}>
                          <Tooltip title="显示/隐藏密码">
                            <Button
                              size="small"
                              type="text"
                              icon={revealedIds[cred.id] ? <EyeInvisibleOutlined /> : <EyeOutlined />}
                              onClick={() => setRevealedIds((p) => ({ ...p, [cred.id]: !p[cred.id] }))}
                            />
                          </Tooltip>
                          <Tooltip title="复制密码">
                            <Button
                              size="small"
                              type="text"
                              icon={<CopyOutlined />}
                              onClick={() => void handleCopy(cred.password, '密码')}
                            />
                          </Tooltip>
                          <Button
                            size="small"
                            type="text"
                            danger
                            icon={<DeleteOutlined />}
                            onClick={() => void handleDelete(cred.id)}
                          />
                        </Space>
                      </div>
                    ))
                  )}
                </div>

                <Divider style={{ margin: '4px 0' }} />

                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
                    <SafetyCertificateOutlined style={{ color: 'var(--ds-accent)' }} />
                    <Text strong style={{ fontSize: 12 }}>
                      已保持登录的网站（{loginStatus.activeSites.length}）
                    </Text>
                  </div>
                  <div style={{ maxHeight: 120, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 4 }}>
                    {loginStatus.activeSites.length === 0 ? (
                      <Text type="secondary" style={{ fontSize: 11.5 }}>暂无已登录站点会话</Text>
                    ) : (
                      loginStatus.activeSites.map((site) => (
                        <div
                          key={site.domain}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            padding: '4px 8px',
                            borderRadius: 6,
                            background: 'var(--ds-canvas)',
                            fontSize: 12,
                          }}
                        >
                          <span
                            style={{ cursor: 'pointer', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1 }}
                            onClick={() => {
                              onNavigate(`https://${site.domain}`);
                              setOpen(false);
                            }}
                          >
                            {site.domain}
                          </span>
                          <Button
                            size="small"
                            type="text"
                            danger
                            style={{ fontSize: 11 }}
                            onClick={() => void handleSignOutSite(site.domain, site.domain === loginStatus.current.domain)}
                          >
                            退出
                          </Button>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </Space>
            ),
          },
        ]}
      />
    </div>
  );

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      trigger="click"
      placement="bottomRight"
      content={content}
    >
      <Tooltip title={tooltipText}>
        <Badge dot={isLoggedInCurrent} status="success" offset={[-4, 5]}>
          <Button
            type="text"
            size="small"
            aria-label="账号密码与登录状态"
            data-testid="browser-btn-account-vault"
            icon={<KeyOutlined />}
          />
        </Badge>
      </Tooltip>
    </Popover>
  );
};

export default AccountVaultPopover;
