/**
 * 插件（Plugins）页 —— 梨最好食的插件管理。
 *
 * 页面只呈现能用的东西：不可用的入口不渲染，也不在页面上解释为什么不可用。
 *
 * 结构：
 *   1) 工具行：刷新 + 「添加插件」（安装第三方插件 / 新建骨架 / 让 Agent 创建插件）
 *   2) 原生安装：开关开启时才渲染；输入包名 → 安装 / 校验
 *   3) 已安装插件：只列能用的三类（可用 / 自带界面 / 需转换）+ 「为什么」展开可核实依据；
 *      微插件装完也进这里，行上标明四槽位出现位置（导航/编辑器/孵化/命令）
 *   4) 实验性插件：仅实验性内置能力（非实验性子系统已有各自设置入口，B36 不在此另开第二入口）
 *   6) 钩子插件：仅当真有处理器挂载时才渲染（空卡是多此一举，2026-12-19 用户问「这是什么」）
 *   7) 添加插件弹窗 / 新建骨架弹窗
 *
 * 说明：页面同时以「独立路由 /plugins」与「设置页 ?tab=plugins」两种方式挂载，
 * 内容抽成 PluginsSettingsSection，避免两套实现。
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Alert, App, Button, Card, Dropdown, Input, Modal, Popconfirm,
  Segmented, Select, Space, Spin, Switch, Tag, Tooltip, Typography,
} from 'antd';
import { PluginWorkbench } from './PluginWorkbench';
import { MICRO_PLUGIN_SLOT_LABEL, normalizeSlots } from '../../components/plugins/microPluginSlots';
import client, { unwrapData } from '../../api/client';
import { Icon, type IconName } from '../../design-system/icons';
import { usePageCapability } from '../../hooks/usePageCapability';
import { useGlobalAIAssistantStore } from '../../stores/useGlobalAIAssistantStore';
import {
  NPM_REGISTRY_PRESETS, pluginsApi, githubPluginApi, GITHUB_TOKEN_CREATE_URL, buildPluginEntries, filterDisplayableEntries,
  PLUGIN_SCOPE_TAG, prettifyPluginName,
  formatSpawnCommand, isSpawnBlocked, pluginSpawnCommands,
  type BuiltinPlugin, type FactState, type NativePluginInstallResult, type NativePluginStatus,
  type PluginInstallStep, type PluginKind, type PluginListData, type PluginRecord,
  type PluginSpawnCommand, type PluginUsabilityEntry, type GitHubPluginStatus,
} from '../../api/plugins';

const { Text, Title } = Typography;

const EMPTY_DATA: PluginListData = {
  installed: [],
  builtins: [],
  stats: { total: 0, enabled: 0, error: 0, byKind: {} },
};

const KIND_LABEL: Record<PluginKind, string> = {
  mcp: 'MCP 服务器',
  skill: 'Agent 技能',
  tools: '工具清单',
  openapi: 'OpenAPI',
  package: '普通包',
};

const KIND_ICON: Record<PluginKind, IconName> = {
  mcp: 'layers',
  skill: 'sparkles',
  tools: 'wrench',
  openapi: 'globe',
  package: 'package',
};

const SOURCE_LABEL: Record<string, string> = {
  npm: 'npm',
  github: 'GitHub',
  local: '本地目录',
  remote: '远程清单',
};

/** 插件显示名：行标题、消息、卸载确认共用一份口径（历史重复前缀在显示层收干净） */
const pluginLabel = (rec: PluginRecord): string => prettifyPluginName(rec.displayName || rec.name);

/** 内置插件图标的底色轮换（不同子系统给不同色相，视觉可区分） */
const TONES = [
  { color: 'var(--ds-accent)', soft: 'var(--ds-accent-soft)' },
  { color: 'var(--ds-success)', soft: 'var(--ds-success-soft)' },
  { color: 'var(--ds-warning)', soft: 'var(--ds-warning-soft)' },
  { color: 'var(--ds-primary)', soft: 'var(--ds-brand-50)' },
  { color: 'var(--ds-info)', soft: 'var(--ds-info-soft)' },
];

const RowIcon: React.FC<{ name: string; toneIndex: number; size?: number }> = ({ name, toneIndex, size = 38 }) => {
  const tone = TONES[toneIndex % TONES.length];
  const iconName = (name || 'package') as IconName;
  return (
    <div style={{
      width: size, height: size, borderRadius: size >= 34 ? 10 : 8, flexShrink: 0,
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      background: tone.soft, color: tone.color, border: `1px solid ${tone.color}22`,
    }}>
      <Icon name={iconName} size={size >= 34 ? 18 : 15} />
    </div>
  );
};

/**
 * 一段「图标 + 标题 + 描述 + 右侧控件」的插件行；给 onClick 时整行可点。
 * dense=true → 内置能力区专用的紧凑行（图标 28、行高 ~44）：这些行只是入口，
 * 不需要按「插件卡」的体量占位（用户实拍反馈：八行把首屏吃掉了）。
 */
const PluginRow: React.FC<{
  icon: string;
  toneIndex: number;
  title: React.ReactNode;
  description: React.ReactNode;
  control?: React.ReactNode;
  onClick?: () => void;
  last?: boolean;
  dense?: boolean;
}> = ({ icon, toneIndex, title, description, control, onClick, last, dense }) => (
  <div
    className={`ds-plugin-row${onClick ? ' ds-plugin-row-clickable' : ''}`}
    role={onClick ? 'button' : undefined}
    tabIndex={onClick ? 0 : undefined}
    onClick={onClick}
    onKeyDown={onClick ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick(); } } : undefined}
    style={{
      // 图标与右侧控件对齐标题行（flex-start），不用 center：
      // 高卡（多行描述/徽章）时 center 会把图标沉到第三行、标题悬空（careless P1-13）
      display: 'flex', alignItems: 'flex-start', gap: dense ? 10 : 12, padding: dense ? '7px 6px' : '12px 6px',
      borderBottom: last ? 'none' : '1px solid var(--ds-separator)',
    }}
  >
    <RowIcon name={icon} toneIndex={toneIndex} size={dense ? 28 : undefined} />
    <div style={{ flex: 1, minWidth: 0 }}>
      <div style={{ fontSize: dense ? 13 : 13.5, fontWeight: 600, color: 'var(--ds-text-primary)', display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
        {title}
      </div>
      <div style={{ fontSize: dense ? 11.5 : 12, color: 'var(--ds-text-tertiary)', marginTop: dense ? 1 : 2, lineHeight: 1.5 }}>
        {description}
      </div>
    </div>
    {control && <div style={{ flexShrink: 0 }}>{control}</div>}
  </div>
);

const SectionCard: React.FC<{ title: React.ReactNode; extra?: React.ReactNode; children: React.ReactNode }> = ({ title, extra, children }) => (
  <Card
    size="small"
    style={{ marginBottom: 16, background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
    styles={{ body: { padding: '4px 16px 8px' } }}
    title={<span style={{ fontSize: 13.5, fontWeight: 650 }}>{title}</span>}
    extra={extra}
  >
    {children}
  </Card>
);

/** 一行本机命令：等宽、可换行 —— 用户要能一眼看清这个插件到底跑什么 */
const CommandLine: React.FC<{ text: string }> = ({ text }) => (
  <pre
    data-testid="spawn-command-line"
    style={{
      margin: '4px 0 0', padding: '6px 8px', borderRadius: 6, overflowX: 'auto',
      background: 'var(--ds-canvas)', border: '1px solid var(--ds-separator)',
      fontFamily: 'var(--ds-font-mono)', fontSize: 11, lineHeight: 1.5,
      color: 'var(--ds-text-secondary)', whiteSpace: 'pre-wrap', wordBreak: 'break-all',
    }}
  >
    {text}
  </pre>
);

// --------------------------------------------------------------------------
// 主体（可嵌入设置页 / 独立页）
// --------------------------------------------------------------------------

/**
 * 内置 GitHub 连接器插件卡（对标 Muse 插件列表的 GitHub 行）：
 * 未装 → 「＋安装」；已装未连接 → 「查看 / 连接账号」；已连接 → 账号 + 查看 / 断开。
 * 查看弹窗：连接状态、权限范围、作品绑定与同步、最近调用、卸载。
 * 令牌只经后端加密存储，界面不回显。
 */
const GITHUB_AUTH_LABEL: Record<string, string> = {
  oauth: '账号授权登录', pat: '令牌（PAT）', gh: '本机 gh CLI',
};

const GitHubPluginCard: React.FC = () => {
  const { message } = App.useApp();
  const [status, setStatus] = useState<GitHubPluginStatus | null>(null);
  const [statusLoadFailed, setStatusLoadFailed] = useState(false);
  const [busy, setBusy] = useState('');
  const [viewOpen, setViewOpen] = useState(false);
  const [pat, setPat] = useState('');
  const [clientId, setClientId] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [tokenStep, setTokenStep] = useState(false);
  const [device, setDevice] = useState<{ userCode: string; verificationUri: string; interval: number } | null>(null);
  const [novels, setNovels] = useState<Array<{ id: string; title: string }>>([]);
  const [bindNovelId, setBindNovelId] = useState('');
  const [bindRepo, setBindRepo] = useState('');
  const [bindBranch, setBindBranch] = useState('');
  const [bindPrefix, setBindPrefix] = useState('');

  const errText = (err: any) =>
    err?.response?.data?.message || err?.response?.data?.detail || err?.message || '操作失败，请稍后再试';

  const loadStatus = useCallback(async () => {
    try {
      const res = await githubPluginApi.status();
      if (res?.code !== undefined && res.code !== 0) throw new Error(res?.message || '状态读取失败');
      setStatus(res?.data ?? null);
      setStatusLoadFailed(false);
    } catch (err) {
      console.warn('[Plugins] GitHub 插件状态加载失败:', err);
      setStatusLoadFailed(true);
    }
  }, []);

  useEffect(() => { void loadStatus(); }, [loadStatus]);

  useEffect(() => {
    if (!viewOpen) return;
    githubPluginApi.novels()
      .then((res) => setNovels(Array.isArray(res?.data) ? res.data : []))
      .catch((err) => console.warn('[Plugins] 作品列表加载失败:', err));
  }, [viewOpen]);

  // 设备码轮询：用户在 GitHub 页面输码授权后自动完成连接
  useEffect(() => {
    if (!device) return;
    let cancelled = false;
    const timer = setInterval(async () => {
      try {
        const res = await githubPluginApi.devicePoll();
        if (cancelled) return;
        if (res?.data && res.data.pending === false) {
          setDevice(null);
          if (res.data.status) setStatus(res.data.status);
          message.success('GitHub 账号已连接');
        }
      } catch (err: any) {
        if (cancelled) return;
        setDevice(null);
        message.error(errText(err));
      }
    }, Math.max(3, device.interval + 1) * 1000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [device, message]);

  const run = useCallback(async (key: string, fn: () => Promise<any>, okMsg?: string) => {
    setBusy(key);
    try {
      const res = await fn();
      if ((res?.code !== undefined && res.code !== 0) || res?.success === false || res?.data?.success === false) {
        message.error(res?.message || res?.data?.message || '操作失败，请稍后再试');
        return null;
      }
      if (res?.data && typeof res.data === 'object' && 'installed' in res.data) {
        setStatus(res.data as GitHubPluginStatus);
      }
      if (okMsg) message.success(okMsg);
      return res;
    } catch (err: any) {
      message.error(errText(err));
      return null;
    } finally {
      setBusy('');
    }
  }, [message]);

  const handleInstall = async () => {
    const res = await run('install', () => githubPluginApi.install(), 'GitHub 插件已安装，请连接账号');
    if (res) setViewOpen(true);
  };

  const connected = Boolean(status?.connected);
  const installed = Boolean(status?.installed);
  const login = status?.account?.login || '';
  const ghReady = Boolean(status?.gh?.available && status?.gh?.loggedIn);
  const oauthReady = Boolean(status?.oauthConfigured);

  const patForm = (
    <Space.Compact style={{ width: '100%' }}>
      <Input.Password value={pat} onChange={(e) => setPat(e.target.value)}
        placeholder="把刚复制的令牌粘贴到这里" autoComplete="off" data-testid="github-pat-input" />
      <Button type="primary" loading={busy === 'pat'} disabled={!pat.trim()} onClick={async () => {
        const res = await run('pat', () => githubPluginApi.connectPat(pat.trim()), 'GitHub 账号已连接');
        if (res) { setPat(''); setTokenStep(false); }
      }}>连接</Button>
    </Space.Compact>
  );

  return (
    <>
      <SectionCard title="内置插件">
        <PluginRow
          icon="github"
          toneIndex={3}
          last
          title={(
            <>
              <span data-testid="github-plugin-name">GitHub</span>
              {installed && connected && <Tag color="green" style={{ margin: 0, fontSize: 10 }}>已连接 @{login}</Tag>}
              {installed && !connected && <Tag color="orange" style={{ margin: 0, fontSize: 10 }}>未连接账号</Tag>}
            </>
          )}
          description="借助 GitHub 连接器与 CLI 的混合工作流，完成仓库检查、Pull Request、Issues 与稿件同步。"
          control={(
            <Space size={8}>
              {statusLoadFailed && !status ? (
                <>
                  <Tag color="error" style={{ margin: 0, fontSize: 10 }}>状态没读到</Tag>
                  <Button size="small" onClick={() => void loadStatus()}>重试</Button>
                </>
              ) : !installed ? (
                <Button type="primary" size="small" loading={busy === 'install'}
                  data-testid="github-install" onClick={() => void handleInstall()}>
                  ＋安装
                </Button>
              ) : (
                <>
                  <Button size="small" data-testid="github-view" onClick={() => setViewOpen(true)}>查看</Button>
                  {connected ? (
                    <Popconfirm
                      title="断开 GitHub 账号"
                      description="将删除本地保存的令牌，GitHub 上的数据不受影响。"
                      okText="断开" cancelText="取消"
                      onConfirm={() => void run('disconnect', () => githubPluginApi.disconnect(), '已断开，本地令牌已删除')}
                    >
                      <Button size="small" type="text" loading={busy === 'disconnect'}>断开</Button>
                    </Popconfirm>
                  ) : (
                    ghReady ? (
                      <Button type="primary" size="small" data-testid="github-connect" loading={busy === 'gh'}
                        onClick={() => void run('gh', () => githubPluginApi.connectGh(), 'GitHub 账号已连接')}>
                        一键连接{status?.gh?.account ? ` @${status.gh.account}` : ''}
                      </Button>
                    ) : (
                      <Button type="primary" size="small" data-testid="github-connect"
                        onClick={() => setViewOpen(true)}>连接账号</Button>
                    )
                  )}
                </>
              )}
            </Space>
          )}
        />
      </SectionCard>

      <Modal
        open={viewOpen}
        onCancel={() => { setViewOpen(false); setDevice(null); }}
        title="GitHub 插件"
        width={640}
        footer={<Button type="primary" onClick={() => { setViewOpen(false); setDevice(null); }}>完成</Button>}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, fontSize: 13 }}>
          <div>
            <div style={{ fontWeight: 600, marginBottom: 4 }}>连接状态</div>
            {connected ? (
              <div style={{ color: 'var(--ds-text-secondary)', lineHeight: 1.7 }}>
                已连接 <Text strong>@{login}</Text>
                {status?.account?.name ? `（${status.account.name}）` : ''}
                {' · '}方式：{GITHUB_AUTH_LABEL[status?.authMethod || ''] || status?.authMethod}
                {status?.rateLimit?.remaining ? ` · 接口额度剩余 ${status.rateLimit.remaining}/${status.rateLimit.limit || ''}` : ''}
                <div>权限范围：{(status?.scopes || []).join('、') || '—'}</div>
                <div>
                  本机 gh CLI：{status?.gh?.available
                    ? (status.gh.loggedIn ? `已登录${status.gh.account ? ` @${status.gh.account}` : ''}，可作补充通道` : '已安装但未登录')
                    : '未安装（不影响使用，走纯 API）'}
                </div>
                <Popconfirm
                  title="断开 GitHub 账号"
                  description="将删除本地保存的令牌，GitHub 上的数据不受影响。"
                  okText="断开" cancelText="取消"
                  onConfirm={() => void run('disconnect', () => githubPluginApi.disconnect(), '已断开，本地令牌已删除')}
                >
                  <Button size="small" type="text" danger style={{ padding: 0 }} loading={busy === 'disconnect'}>断开连接</Button>
                </Popconfirm>
                {' · '}
                <a href="https://github.com/settings/applications" target="_blank" rel="noreferrer"
                  style={{ fontSize: 12 }}>在 GitHub 撤销授权</a>
                {status?.needsReconnect && (
                  <div style={{ color: 'var(--ds-error)', marginTop: 4 }}>
                    登录已过期且自动刷新失败：请先断开，再重新连接账号。
                  </div>
                )}
              </div>
            ) : (
              <div style={{ color: 'var(--ds-text-secondary)' }}>还没连接账号。连接后助手才能查仓库、Issues、PR 并同步稿件；写操作每次都会先问你确认。</div>
            )}
          </div>

          {!connected && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {ghReady ? (
                <div>
                  <Button type="primary" size="large" block loading={busy === 'gh'} data-testid="github-one-click"
                    onClick={() => void run('gh', () => githubPluginApi.connectGh(), 'GitHub 账号已连接')}>
                    一键连接{status?.gh?.account ? ` @${status.gh.account}` : ''}
                  </Button>
                  <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 12, marginTop: 6, lineHeight: 1.7 }}>
                    已检测到本机 gh 已登录，点一下就行，不用填任何东西。复用本机登录态，令牌不落盘。
                  </div>
                </div>
              ) : oauthReady ? (
                <div>
                  {device ? (
                    <div style={{ lineHeight: 1.8 }}>
                      打开 <a href={device.verificationUri} target="_blank" rel="noreferrer">{device.verificationUri}</a>
                      {' '}输入代码 <Text code style={{ fontSize: 15 }}>{device.userCode}</Text> 并点授权，授权后这里自动完成连接（代码 15 分钟内有效）。
                    </div>
                  ) : (
                    <>
                    <Button type="primary" size="large" block loading={busy === 'device'} data-testid="github-one-click"
                      onClick={async () => {
                        const res = await run('device', () => githubPluginApi.deviceStart());
                        if (res?.data?.userCode) setDevice(res.data);
                      }}>连接 GitHub 账号</Button>
                    <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 12, marginTop: 6, lineHeight: 1.7 }}>
                      点了会给一个 8 位代码，在打开的 GitHub 页面输入并授权即可，不用建令牌。
                      授权范围是你的全部仓库读写（GitHub 授权页会明示）；写操作每次都会先问你确认。
                      只想授权单个仓库的，在高级连接方式里用令牌。
                    </div>
                    </>
                  )}
                </div>
              ) : (
                <div>
                  <Button type="primary" size="large" block data-testid="github-one-click"
                    onClick={() => { window.open(GITHUB_TOKEN_CREATE_URL, '_blank', 'noopener,noreferrer'); setTokenStep(true); }}>
                    打开 GitHub 创建令牌
                  </Button>
                  <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 12, marginTop: 6, lineHeight: 1.7 }}>
                    权限已预填好：在打开的页面选要用的仓库 → 点生成 → 复制令牌，回来粘贴即可。
                    令牌加密保存在本机，不回显、不进日志。
                  </div>
                  {tokenStep && <div style={{ marginTop: 8 }}>{patForm}</div>}
                </div>
              )}

              <div>
                <Button type="text" size="small" style={{ padding: 0 }} data-testid="github-advanced-toggle"
                  onClick={() => setShowAdvanced((v) => !v)}>
                  {showAdvanced ? '▾' : '▸'} 高级连接方式
                </Button>
                {showAdvanced && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 8 }}>
                    {!tokenStep && (
                      <div>
                        <div style={{ fontWeight: 600, marginBottom: 4 }}>粘贴已有令牌</div>
                        {patForm}
                      </div>
                    )}
                    <div>
                      <div style={{ fontWeight: 600, marginBottom: 4 }}>自备 OAuth App（一般不用）</div>
                      <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 12, lineHeight: 1.7, marginBottom: 6 }}>
                        已内置梨白的 OAuth App，上面的主按钮直接可用；只有你想换成自己注册的
                        OAuth App 时才在这里填 client_id，普通连接不用管。
                      </div>
                      <Space.Compact style={{ width: '100%' }}>
                        <Input value={clientId} onChange={(e) => setClientId(e.target.value)}
                          placeholder="OAuth App 的 client_id" />
                        <Button loading={busy === 'oauth-config'} disabled={!clientId.trim()} onClick={async () => {
                          const res = await run('oauth-config', () => githubPluginApi.oauthConfig(clientId.trim()), '已保存');
                          if (res) { setClientId(''); void loadStatus(); }
                        }}>保存</Button>
                      </Space.Compact>
                    </div>
                    {!ghReady && (
                      <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 12, lineHeight: 1.7 }}>
                        本机 gh {status?.gh?.available ? '已安装但未登录' : '未安装'}，一键复用登录态不可用；
                        在终端运行 gh auth login 登录后，这里会出现一键连接。
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          <div>
            <div style={{ fontWeight: 600, marginBottom: 4 }}>作品绑定仓库（备份 / 同步稿件）</div>
            {(status?.bindings || []).length === 0 ? (
              <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 12, marginBottom: 6 }}>
                还没有绑定。绑定后可手动把章节稿件同步到仓库，不会自动推送。
              </div>
            ) : (status?.bindings || []).map((b) => (
              <div key={b.novelId} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 0', borderBottom: '1px solid var(--ds-separator)' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div>{b.novelTitle || b.novelId} → <Text code>{b.repo}</Text>{b.branch ? `（${b.branch}）` : ''}{b.pathPrefix ? ` / ${b.pathPrefix}` : ''}</div>
                  <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                    {b.lastSyncAt ? `上次同步 ${new Date(b.lastSyncAt * 1000).toLocaleString()}${b.lastSyncDetail ? ` · ${b.lastSyncDetail}` : ''}` : '尚未同步'}
                  </div>
                </div>
                <Popconfirm
                  title="同步稿件到 GitHub"
                  description={`将把《${b.novelTitle || b.novelId}》全部章节提交到 ${b.repo}${b.branch ? ` 的 ${b.branch} 分支` : ''}。`}
                  okText="同步" cancelText="取消"
                  onConfirm={async () => {
                    const res = await run(`sync-${b.novelId}`, () => githubPluginApi.sync(b.novelId));
                    if (res?.code === 0) { message.success(res.message || '同步完成'); void loadStatus(); }
                    else if (res) message.error(res.message || '同步失败');
                  }}
                >
                  <Button size="small" loading={busy === `sync-${b.novelId}`} disabled={!connected}>同步稿件</Button>
                </Popconfirm>
                <Button size="small" type="text" danger loading={busy === `unbind-${b.novelId}`} onClick={async () => {
                  await run(`unbind-${b.novelId}`, () => githubPluginApi.unbind(b.novelId), '已解除绑定');
                  void loadStatus();
                }}>解绑</Button>
              </div>
            ))}
            <div style={{ display: 'flex', gap: 8, marginTop: 8, flexWrap: 'wrap' }}>
              <Select
                style={{ width: 180 }} placeholder="选择作品" value={bindNovelId || undefined}
                onChange={setBindNovelId}
                options={novels.map((n) => ({ value: n.id, label: n.title }))}
              />
              <Input style={{ width: 200 }} value={bindRepo} onChange={(e) => setBindRepo(e.target.value)}
                placeholder="owner/repo" />
              <Input style={{ width: 110 }} value={bindBranch} onChange={(e) => setBindBranch(e.target.value)}
                placeholder="分支（可选）" />
              <Input style={{ width: 130 }} value={bindPrefix} onChange={(e) => setBindPrefix(e.target.value)}
                placeholder="目录（可选）" />
              <Button loading={busy === 'bind'} disabled={!bindNovelId || !bindRepo.trim()} onClick={async () => {
                const res = await run('bind', () => githubPluginApi.bind({
                  novelId: bindNovelId, repo: bindRepo.trim(),
                  branch: bindBranch.trim() || undefined, pathPrefix: bindPrefix.trim() || undefined,
                }), '作品已绑定仓库');
                if (res) { setBindRepo(''); setBindBranch(''); setBindPrefix(''); void loadStatus(); }
              }}>绑定</Button>
            </div>
          </div>

          <div>
            <div style={{ fontWeight: 600, marginBottom: 4 }}>最近调用</div>
            {(status?.recentCalls || []).length === 0 ? (
              <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 12 }}>暂无调用记录。</div>
            ) : (status?.recentCalls || []).slice(0, 8).map((c, i) => (
              <div key={`${c.ts}-${i}`} style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.8 }}>
                <span style={{ color: c.ok ? 'var(--ds-success)' : 'var(--ds-error)' }}>{c.ok ? '✓' : '✗'}</span>
                {' '}{new Date(c.ts * 1000).toLocaleString()} · {c.tool}{c.repo ? ` · ${c.repo}` : ''}
                {!c.ok && c.detail ? ` · ${c.detail}` : ''}
              </div>
            ))}
          </div>

          <div style={{ borderTop: '1px solid var(--ds-separator)', paddingTop: 12 }}>
            <Popconfirm
              title="卸载 GitHub 插件"
              description="将删除本地令牌、账号与作品绑定；GitHub 上的仓库数据不受影响。"
              okText="卸载" cancelText="取消" okButtonProps={{ danger: true }}
              onConfirm={async () => {
                await run('uninstall', () => githubPluginApi.uninstall(), 'GitHub 插件已卸载（远程数据未动）');
                setViewOpen(false);
              }}
            >
              <Button danger size="small" loading={busy === 'uninstall'}>卸载插件</Button>
            </Popconfirm>
          </div>
        </div>
      </Modal>
    </>
  );
};

export const PluginsSettingsSection: React.FC = () => {
  const [sectionTab, setSectionTab] = useState<'list' | 'workbench'>(() =>
    typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('tab') === 'workbench'
      ? 'workbench' : 'list');
  // 深链 ?tab=workbench 进来时工作台必须直接挂载，否则页签亮着、下面是空白
  const [workbenchMounted, setWorkbenchMounted] = useState(
    () => typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('tab') === 'workbench',
  );
  const navigate = useNavigate();
  const { message } = App.useApp();
  const setAssistantOpen = useGlobalAIAssistantStore((s) => s.setOpen);

  const [data, setData] = useState<PluginListData>(EMPTY_DATA);
  const [cliTools, setCliTools] = useState<any[]>([]);
  const [cliProbeError, setCliProbeError] = useState('');
  const [cliProbeLoading, setCliProbeLoading] = useState(true);
  const [syncingCliId, setSyncingCliId] = useState('');
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [addOpen, setAddOpen] = useState(false);

  // 添加插件表单
  const [source, setSource] = useState('');
  const [sourceType, setSourceType] = useState('');
  const [registryPreset, setRegistryPreset] = useState<string>('mirror');
  const [customRegistry, setCustomRegistry] = useState('');
  const [guideOpen, setGuideOpen] = useState(false);
  const [installing, setInstalling] = useState(false);
  /** 原生安装（T-021C）：开关状态 + 待装包名 + 进行中 */
  const [nativeStatus, setNativeStatus] = useState<NativePluginStatus | null>(null);
  const [nativeStatusFailed, setNativeStatusFailed] = useState(false);
  const [nativeStatusLoading, setNativeStatusLoading] = useState(true);
  const [nativePkg, setNativePkg] = useState('');
  const [nativeBusy, setNativeBusy] = useState(false);
  /** 正在执行「转换成等效插件」的插件 id（用于行内 loading） */
  const [translatingId, setTranslatingId] = useState<string | null>(null);
  /** 安装详情（成功/失败都保留，让用户看到装到哪、跑了什么命令、输出是什么） */
  const [installDetail, setInstallDetail] = useState<{
    steps: PluginInstallStep[];
    ok: boolean;
    name: string;
    path?: string;
    /** 这个插件会在本机执行哪条命令（安装结果给出，确认框里原样列出） */
    spawnCommands?: PluginSpawnCommand[];
  } | null>(null);

  /** 安装前预览（仅本地目录）：这份清单会执行哪些命令、当前权限档允不允许 */
  const [spawnPreview, setSpawnPreview] = useState<{
    commands: PluginSpawnCommand[];
    allowed: boolean;
  } | null>(null);

  // 新建插件骨架（「造插件」）
  const [scaffoldOpen, setScaffoldOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [scName, setScName] = useState('');
  const [scKind, setScKind] = useState('skill');
  const [scDesc, setScDesc] = useState('');
  const [scWhen, setScWhen] = useState('');
  const [scEnable, setScEnable] = useState(true);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await pluginsApi.list();
      const payload = res?.data;
      setData({
        installed: Array.isArray(payload?.installed) ? payload.installed : [],
        builtins: Array.isArray(payload?.builtins) ? payload.builtins : [],
        stats: payload?.stats ?? EMPTY_DATA.stats,
        spawnPolicy: payload?.spawnPolicy,
      });
    } catch (err: any) {
      message.error(`插件列表加载失败：${err?.response?.data?.detail || err?.message || '未知错误'}`);
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => { load(); }, [load]);

  const loadCliTools = useCallback(async () => {
    setCliProbeLoading(true);
    try {
      const resp: any = await client.get('/plugins/cli/status');
      const raw = unwrapData(resp);
      setCliTools(Array.isArray(raw) ? raw : []);
      setCliProbeError('');
    } catch (err: any) {
      // 探测失败要上屏明示，不能只打控制台让整块静默消失、冒充「本机没装工具」
      setCliProbeError(err?.response?.data?.detail || err?.message || '未知错误');
    } finally {
      setCliProbeLoading(false);
    }
  }, []);

  useEffect(() => { loadCliTools(); }, [loadCliTools]);

  const builtinExperimental = useMemo(() => data.builtins.filter((b) => b.experimental), [data.builtins]);

  /** 当前权限档是否允许在本机起进程（后端没给就按默认的全权处理，不擅自收紧） */
  const spawnAllowed = data.spawnPolicy?.allowed !== false;

  /**
   * 插件清单 = 登记表里的每个插件，再过掉「当前没有可用能力」的条目：
   * 页面不广告用不了的东西。
   */
  const pluginEntries = useMemo<PluginUsabilityEntry[]>(
    () => filterDisplayableEntries(buildPluginEntries(data.installed, spawnAllowed)),
    [data.installed, spawnAllowed],
  );

  const handleToggle = useCallback(async (rec: PluginRecord, next: boolean) => {
    // 拒绝在界面上装成功：受限权限档下它起不了命令，就别让它显示成「已启用」
    if (next && isSpawnBlocked(rec, spawnAllowed)) {
      message.warning(`「${pluginLabel(rec)}」需要在本机运行命令，当前权限档不允许，因此无法启用。`);
      return;
    }
    setBusyId(rec.id);
    try {
      const res = next ? await pluginsApi.enable(rec.id) : await pluginsApi.disable(rec.id);
      if (res?.code !== 0) {
        message.error(res?.message || '操作失败');
      } else {
        message.success(next ? `已启用「${pluginLabel(rec)}」` : `已停用「${pluginLabel(rec)}」`);
      }
      await load(true);
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
    } catch (err: any) {
      const body = err?.response?.data;
      // 后端对受限权限档返回 409 + 可读原因：如实展示，不吞成「未知错误」
      const text = typeof body?.message === 'string' ? body.message
        : typeof body?.detail === 'string' ? body.detail
          : err?.message || '未知错误';
      message.error(text);
      await load(true);
    } finally {
      setBusyId('');
    }
  }, [load, message, spawnAllowed]);

  const handleUninstall = useCallback(async (rec: PluginRecord) => {
    setBusyId(rec.id);
    try {
      const res = await pluginsApi.uninstall(rec.id);
      if (res?.code !== 0) {
        message.error(res?.message || '卸载失败');
      } else {
        message.success(`已卸载「${pluginLabel(rec)}」`);
      }
      await load(true);
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
    } catch (err: any) {
      message.error(`卸载失败：${err?.response?.data?.detail || err?.message || '未知错误'}`);
    } finally {
      setBusyId('');
    }
  }, [load, message]);

  const installSource = registryPreset === 'custom'
    ? customRegistry.trim()
    : (NPM_REGISTRY_PRESETS.find((p) => p.key === registryPreset)?.value || '');

  const handleInstall = useCallback(async () => {
    const value = source.trim();
    if (!value) {
      message.warning('请输入插件的包名、GitHub 仓库地址或本地目录路径');
      return;
    }
    setInstalling(true);
    try {
      const res = await pluginsApi.install({
        source: value,
        sourceType: sourceType || undefined,
        installSource: installSource || undefined,
        enable: true,
      });
      const payload = res?.data;
      if (res?.code !== 0 || payload?.success === false) {
        message.error(res?.message || payload?.error || '安装失败');
        // 失败的步骤同样要能看到（哪一步挂了、命令是什么、输出是什么）
        setInstallDetail({
          steps: payload?.steps || [],
          ok: false,
          name: value,
          path: payload?.installPath,
          spawnCommands: payload?.spawnCommands,
        });
      } else {
        const activation = payload?.activation;
        const name = payload?.manifest?.displayName || payload?.manifest?.name || value;
        if (activation && activation.success === false) {
          if (activation.reason === 'no_capability') {
            // 原生宿主插件（只有 JS 入口）无法直接执行：是「已登记」而不是失败
            message.info(`插件「${name}」已登记。${activation.error || ''}`);
          } else if (activation.reason === 'spawn_denied') {
            // 受限权限档：装上了但没启用 —— 必须说清楚，不能让用户以为它在工作
            message.warning(
              `插件「${name}」已安装，但它需要在本机运行命令，当前权限档不允许，因此没有启用。`,
            );
          } else {
            message.warning(`插件「${name}」已安装，但启用失败：${activation.error || '未知原因'}`);
          }
        } else {
          message.success(`插件「${name}」安装成功`);
        }
        // 不再立刻关窗：先把安装详情摊开给用户看（装到哪 / 跑了什么 / 输出是什么）
        setInstallDetail({
          steps: payload?.steps || [],
          ok: true,
          name,
          path: payload?.installPath,
          spawnCommands: payload?.spawnCommands,
        });
        setSource('');
        setSourceType('');
      }
      await load(true);
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
    } catch (err: any) {
      message.error(`安装失败：${err?.response?.data?.detail || err?.message || '未知错误'}`);
    } finally {
      setInstalling(false);
    }
  }, [installSource, load, message, source, sourceType]);

  /**
   * 安装前预览（只对本地目录生效）：边输入边解析清单，把「将会执行的命令」摊在确认框里。
   * npm / GitHub / 远程清单要先下载才知道清单内容 —— 那几个源不预览，安装结果里照样会列出来。
   */
  useEffect(() => {
    const value = source.trim();
    const isLocalPath = /^(?:[A-Za-z]:[\\/]|\\\\|\/)/.test(value);
    if (!addOpen || !isLocalPath) {
      setSpawnPreview(null);
      return;
    }
    let cancelled = false;
    const timer = setTimeout(() => {
      pluginsApi.detect(value)
        .then((res) => {
          if (cancelled) return;
          const list = res?.data?.manifest?.spawnCommands;
          setSpawnPreview({
            commands: Array.isArray(list) ? list : [],
            allowed: res?.data?.spawnPolicy?.allowed !== false,
          });
        })
        .catch((err) => {
          if (cancelled) return;
          setSpawnPreview(null);
          console.warn('[Plugins] 安装前预览失败:', err);
        });
    }, 400);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [addOpen, source]);

  /**
   * 宿主原生插件 → 等效原生插件（可选项 ④）。
   * 三种结果必须给不同措辞：能力已有原生实现 / 已生成等效技能 / 无法等效 —— 绝不混为一谈。
   */
  /** 原生安装：读开关与本机插件包现状（只读，失败不清空已有状态） */
  const loadNativeStatus = useCallback(async () => {
    setNativeStatusLoading(true);
    try {
      const res = await pluginsApi.nativeStatus();
      setNativeStatus((res?.data as NativePluginStatus) ?? null);
      setNativeStatusFailed(false);
    } catch {
      // A4：读取失败与开关关闭分开说，不再同形消失
      setNativeStatusFailed(true);
    } finally {
      setNativeStatusLoading(false);
    }
  }, []);

  useEffect(() => { void loadNativeStatus(); }, [loadNativeStatus]);

  /** 原生安装：成功只报包名，失败一律中性文案（不暴露内部开关名与实现细节） */
  const handleNativeInstall = useCallback(async (checkOnly: boolean) => {
    const pkg = nativePkg.trim();
    if (!pkg) {
      message.warning('请先填写要安装的包名');
      return;
    }
    setNativeBusy(true);
    try {
      const res = await pluginsApi.nativeInstall({ package: pkg, check_only: checkOnly });
      const d = res?.data as NativePluginInstallResult | undefined;
      if (d?.ok) {
        message.success(`${checkOnly ? '校验通过' : '已安装'}：${pkg}`);
      } else {
        message.error(`${checkOnly ? '校验失败' : '安装失败'}，请稍后再试`);
      }
      void loadNativeStatus();
    } catch {
      message.error(`${checkOnly ? '校验失败' : '安装失败'}，请稍后再试`);
    } finally {
      setNativeBusy(false);
    }
  }, [nativePkg, loadNativeStatus, message]);

  const handleTranslate = useCallback(async (rec: PluginRecord) => {
    const label = pluginLabel(rec);
    setTranslatingId(rec.id);
    try {
      const res = await pluginsApi.translate(rec.id);
      const d = res?.data;
      if (d?.strategy === 'native-covered') {
        const where = (d.native_features || []).join('、') || '原生功能';
        message.info(`无需转换：「${label}」的能力本软件已有原生实现 —— ${where}`);
      } else if (d?.strategy === 'translated') {
        message.success(
          `已生成等效插件「${d.created_plugin_id}」并注册可用；注意原插件的界面形态无法移植，保留的是能力语义。`,
        );
      } else {
        message.warning(d?.error || res?.message || `无法为「${label}」生成等效插件`);
      }
      await load(true);
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
    } catch (err: any) {
      message.error(`转换失败：${err?.response?.data?.detail || err?.message || '未知错误'}`);
    } finally {
      setTranslatingId(null);
    }
  }, [load, message]);

  const handleAskAgent = useCallback(() => {
    setAssistantOpen(true);
    window.dispatchEvent(new CustomEvent('ai-assistant-prefill', {
      detail: { text: '帮我创建一个插件：' },
    }));
  }, [setAssistantOpen]);

  const handleScaffold = useCallback(async () => {
    const name = scName.trim();
    if (!name) {
      message.warning('请输入插件名称');
      return;
    }
    setCreating(true);
    try {
      const res = await pluginsApi.scaffold({
        name,
        kind: scKind,
        description: scDesc.trim(),
        whenToUse: scWhen.trim(),
        enable: scEnable,
      });
      if (res?.code !== 0 || res?.data?.success === false) {
        message.error(res?.message || res?.data?.error || '创建插件失败');
      } else {
        const activation = res?.data?.installation?.activation;
        if (activation && activation.success === false) {
          message.info(`插件「${name}」骨架已生成，但未启用：${activation.error || ''}`);
        } else {
          message.success(`插件「${name}」已创建${scEnable ? '并启用' : ''}`);
        }
        setScaffoldOpen(false);
        setScName('');
        setScDesc('');
        setScWhen('');
      }
      await load(true);
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
    } catch (err: any) {
      message.error(`创建插件失败：${err?.response?.data?.detail || err?.message || '未知错误'}`);
    } finally {
      setCreating(false);
    }
  }, [load, message, scDesc, scEnable, scKind, scName, scWhen]);

  const addMenuItems = [
    {
      key: 'install',
      label: (
        <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start', padding: '4px 0', minWidth: 250 }}>
          <Icon name="package" size={16} style={{ marginTop: 2, flexShrink: 0 }} />
          <div>
            <div style={{ fontSize: 13 }}>安装第三方插件</div>
            <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 1 }}>
              支持 npm 包、Git 仓库和本地目录
            </div>
          </div>
        </div>
      ),
    },
    {
      key: 'scaffold',
      label: (
        <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start', padding: '4px 0', minWidth: 250 }}>
          <Icon name="wrench" size={16} style={{ marginTop: 2, flexShrink: 0 }} />
          <div>
            <div style={{ fontSize: 13 }}>新建插件骨架</div>
            <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 1 }}>
              生成插件清单与技能说明等骨架并立即登记
            </div>
          </div>
        </div>
      ),
    },
    {
      key: 'agent',
      label: (
        <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start', padding: '4px 0', minWidth: 250 }}>
          <Icon name="sparkles" size={16} style={{ marginTop: 2, flexShrink: 0 }} />
          <div>
            <div style={{ fontSize: 13 }}>让 Agent 创建插件</div>
            <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 1 }}>
              进入创造模式，用自然语言制作属于你的插件
            </div>
          </div>
        </div>
      ),
    },
  ];

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        flex: 1,
        minHeight: 'calc(100dvh - 196px)',
        height: '100%',
        minWidth: 0,
      }}
    >
      {/* 顶部模式切换 + 工具行 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 8, flexWrap: 'wrap', flexShrink: 0 }}>
        <Segmented
          size="small"
          value={sectionTab}
          onChange={(v) => {
            const next = v as 'list' | 'workbench';
            if (next === 'workbench') setWorkbenchMounted(true);
            setSectionTab(next);
          }}
          options={[
            { label: '已装插件', value: 'list' },
            { label: '微插件工作台', value: 'workbench' },
          ]}
        />
        {sectionTab === 'list' && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Tooltip title="刷新插件列表">
              <Button size="small" type="text" onClick={() => load()} aria-label="刷新插件列表">
                <Icon name="refresh" size={15} />
              </Button>
            </Tooltip>
            <Dropdown
              menu={{
                items: addMenuItems,
                onClick: ({ key }) => {
                  if (key === 'install') { setInstallDetail(null); setAddOpen(true); }
                  else if (key === 'scaffold') setScaffoldOpen(true);
                  else handleAskAgent();
                },
              }}
              trigger={['click']}
            >
              <Button type="primary" size="small">
                <Space size={4}>
                  <span style={{ fontSize: 14, lineHeight: 1 }}>+</span>
                  添加插件
                  <Icon name="chevron-down" size={12} />
                </Space>
              </Button>
            </Dropdown>
          </div>
        )}
      </div>

      {sectionTab === 'list' && (
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 8, flexShrink: 0 }}>
          这里管装好的插件（第三方包与微插件都在内）；自己做带界面的小工具去「微插件工作台」，装完按安装位置出现在导航、编辑器、孵化或命令面板。
        </div>
      )}
      {workbenchMounted && (
        <div
          style={{
            display: sectionTab === 'workbench' ? 'flex' : 'none',
            flex: 1,
            minHeight: 0,
            minWidth: 0,
            // 堆叠单列/极矮窗口时工作台高于可用高，在此层滚，不撑破整页
            overflowY: 'auto',
          }}
        >
          <PluginWorkbench
            active={sectionTab === 'workbench'}
            onInstalled={() => {
              void load();
              window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
            }}
          />
        </div>
      )}
      <div
        style={{
          display: sectionTab === 'list' ? 'block' : 'none',
          flex: 1,
          minHeight: 0,
          overflowY: 'auto',
          paddingRight: 2,
        }}
      >

      {loading ? (
        <div style={{ padding: '48px 0', textAlign: 'center' }}>
          <Spin />
        </div>
      ) : (
        <>

          {/* 已装页签先列已装（careless P1-13）：已安装在最前，内置（可能未装）与高级安装在其后单独分区，不混进已装列表 */}
          {/* 已安装插件（T-044：每一项都标使用范围 + 一句原因 + 「为什么」判定依据） */}
          <SectionCard
            title="已安装插件"
            extra={<Text type="secondary" style={{ fontSize: 12 }}>{pluginEntries.length} 个 · 已启用 {data.stats.enabled}</Text>}
          >
            {pluginEntries.length === 0 ? (
              <Text type="secondary" style={{ fontSize: 13 }}>还没有安装插件，点右上角「添加插件」开始。</Text>
            ) : (
              pluginEntries.map((entry, idx) => (
                <InstalledPluginRow
                  key={entry.key}
                  entry={entry}
                  toneIndex={idx}
                  last={idx === pluginEntries.length - 1}
                  busy={Boolean(entry.record && busyId === entry.record.id)}
                  translating={Boolean(entry.record && translatingId === entry.record.id)}
                  spawnAllowed={spawnAllowed}
                  onToggle={handleToggle}
                  onUninstall={handleUninstall}
                  onTranslate={handleTranslate}
                  onOpenMicro={(slug) => navigate(`/plugins/run/${encodeURIComponent(slug)}`)}
                  onGotoSkills={() => navigate('/ai/skills')}
                />
              ))
            )}
          </SectionCard>


          {/* 内置 GitHub 连接器插件卡（安装/连接/查看） */}
          <GitHubPluginCard />

          {/* A4：高级安装入口常驻——关时置灰明示去哪开，读取失败单独提示+重试。
              后端无开关设置接口（仅环境变量 PLUGIN_NATIVE，见 dsh_native_plugins.py），
              前端不假装能开：明示需设置 PLUGIN_NATIVE=dsh 后重启后端（需后端配合做设置开关）。 */}
          {nativeStatus?.enabled ? (
            <details style={{ marginBottom: 16, background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', borderRadius: 8, padding: '12px 16px' }}>
              <summary style={{ fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>高级安装</summary>
              <Space direction="vertical" size={10} style={{ width: '100%', marginTop: 12 }}>
                <Space.Compact style={{ width: '100%' }}>
                  <Input
                    value={nativePkg}
                    onChange={(e) => setNativePkg(e.target.value)}
                    placeholder="npm 包名或 github:owner/repo"
                  />
                  <Button
                    type="primary"
                    loading={nativeBusy}
                    onClick={() => void handleNativeInstall(false)}
                  >
                    安装
                  </Button>
                  <Button
                    loading={nativeBusy}
                    onClick={() => void handleNativeInstall(true)}
                  >
                    校验
                  </Button>
                </Space.Compact>
              </Space>
            </details>
          ) : (
            <details
              data-testid="native-install-disabled"
              style={{ marginBottom: 16, background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', borderRadius: 8, padding: '12px 16px', opacity: 0.75 }}
            >
              <summary style={{ fontSize: 13, fontWeight: 600, cursor: 'pointer', color: 'var(--ds-text-secondary)' }}>
                高级安装（未开启）
              </summary>
              <Space direction="vertical" size={8} style={{ width: '100%', marginTop: 12 }}>
                {nativeStatusFailed ? (
                  <Text type="danger" style={{ fontSize: 12.5 }}>
                    高级安装状态读取失败，暂时无法确认是否开启（不等于未开启）。
                  </Text>
                ) : (
                  <Text type="secondary" style={{ fontSize: 12.5 }}>
                    原生插件安装未开启，安装入口已置灰。开启方法：给后端设置环境变量
                    PLUGIN_NATIVE=dsh 后重启后端，再回来刷新本页。软件内暂无此开关（需后端提供设置接口后才能在界面里开）。
                  </Text>
                )}
                <Space>
                  <Input disabled placeholder="npm 包名或 github:owner/repo（未开启不可填）" style={{ width: 280 }} />
                  <Button disabled>安装</Button>
                  <Button loading={nativeStatusLoading} onClick={() => void loadNativeStatus()}>
                    重新读取状态
                  </Button>
                </Space>
              </Space>
            </details>
          )}

          {/* 3. 实验性插件：仅当确实存在实验性项时才展示 */}
          {builtinExperimental.length > 0 ? (
            <SectionCard
              title="实验性插件"
              extra={<Text type="secondary" style={{ fontSize: 12 }}>实验性能力，行为可能随版本调整</Text>}
            >
              {builtinExperimental.map((item, idx) => (
                <ExperimentalRowView
                  key={item.id}
                  item={item}
                  toneIndex={idx + 2}
                  last={idx === builtinExperimental.length - 1}
                />
              ))}
            </SectionCard>
          ) : null}


          {/* 本机 CLI 移到页尾高级折叠（B37）：不占插件主流程，技能同步功能保留 */}
          {(
            <details style={{ marginBottom: 16, background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', borderRadius: 8, padding: '12px 16px' }}>
              <summary style={{ fontSize: 13, fontWeight: 600, cursor: 'pointer' }}>
                高级：本机命令行工具（{cliProbeLoading ? '探测中…' : cliProbeError ? '探测失败' : `${cliTools.length} 个已就绪`}）
              </summary>
              <div style={{ marginTop: 8 }}>
              {cliProbeError ? (
                <div style={{ fontSize: 12, color: 'var(--ds-error, #cf1322)' }}>
                  本机命令行工具没探测成功（{cliProbeError}），不等于本机没装。
                  <Button size="small" type="link" loading={cliProbeLoading} onClick={loadCliTools}>重新探测</Button>
                </div>
              ) : !cliProbeLoading && cliTools.length === 0 ? (
                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                  本机暂时没探测到可接入的命令行工具；装好对应工具后点
                  <Button size="small" type="link" loading={cliProbeLoading} onClick={loadCliTools}>重新探测</Button>
                  即可。
                </div>
              ) : null}
              {cliTools.map((cli, idx) => (
                <PluginRow
                  key={cli.id}
                  icon="terminal"
                  toneIndex={idx + 1}
                  last={idx === cliTools.length - 1}
                  title={
                    <>
                      <span>{cli.name}</span>
                      {cli.version ? <Tag style={{ margin: 0, fontSize: 10 }}>{cli.version}</Tag> : null}
                      {cli.skill_synced ? (
                        <Tag color="green" style={{ margin: 0, fontSize: 10 }}>技能已接入</Tag>
                      ) : null}
                    </>
                  }
                  description={`${cli.description || ''}（${cli.binary_path || ''}）`}
                  control={
                    cli.skill_id && cli.skill_source_available && !cli.skill_synced ? (
                      <Button
                        size="small"
                        type="primary"
                        loading={syncingCliId === cli.id}
                        onClick={async () => {
                          setSyncingCliId(cli.id);
                          try {
                            const syncRes: any = await client.post('/plugins/cli/sync-skill', { cli_id: cli.id });
                            if (syncRes?.code !== undefined && syncRes.code !== 0) {
                              throw new Error(syncRes?.message || '后端没有确认同步成功');
                            }
                            message.success(`已将 ${cli.name} 技能同步到梨白`);
                            const resp: any = await client.get('/plugins/cli/status');
                            const raw = unwrapData(resp);
                            setCliTools(Array.isArray(raw) ? raw : []);
                          } catch {
                            message.error('同步失败，请稍后再试');
                          } finally {
                            setSyncingCliId('');
                          }
                        }}
                      >
                        同步技能
                      </Button>
                    ) : null
                  }
                />
              ))}
              </div>
            </details>
          )}
        </>
      )}

      {/* 添加插件弹窗 */}
      <Modal
        open={addOpen}
        onCancel={() => { setAddOpen(false); setInstallDetail(null); }}
        title={installDetail ? '安装详情' : '添加插件'}
        width={620}
        footer={installDetail ? (
          <Button
            type="primary"
            size="large"
            block
            onClick={() => { setAddOpen(false); setInstallDetail(null); }}
            style={{ height: 40, borderRadius: 10, fontWeight: 600 }}
          >
            完成
          </Button>
        ) : (
          <Button
            type="primary"
            size="large"
            block
            loading={installing}
            disabled={!source.trim()}
            onClick={handleInstall}
            style={{ height: 40, borderRadius: 10, fontWeight: 600 }}
          >
            安装
          </Button>
        )}
      >
        {/* 安装详情：装到哪 / 跑了什么命令 / 输出是什么（成功失败都展示） */}
        {installDetail && (
          <div style={{ marginBottom: 14 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
              <Icon name={installDetail.ok ? 'check-circle' : 'close'} size={14}
                style={{ color: installDetail.ok ? 'var(--ds-success)' : 'var(--ds-error)' }} />
              <span style={{ fontSize: 13, fontWeight: 600 }}>
                {installDetail.ok ? `「${installDetail.name}」安装完成` : `「${installDetail.name}」安装失败`}
              </span>
            </div>
            {installDetail.path && (
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8, wordBreak: 'break-all' }}>
                安装位置：<code style={{ fontFamily: 'var(--ds-font-mono)' }}>{installDetail.path}</code>
              </div>
            )}
            {(installDetail.spawnCommands?.length ?? 0) > 0 && (
              <div data-testid="install-detail-spawn" style={{ marginBottom: 10 }}>
                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 2 }}>
                  这个插件会在本机运行：
                </div>
                {(installDetail.spawnCommands || []).map((c, i) => (
                  <CommandLine key={`${c.command}-${i}`} text={formatSpawnCommand(c)} />
                ))}
              </div>
            )}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {installDetail.steps.length === 0 && (
                <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>本次安装没有返回步骤详情。</div>
              )}
              {installDetail.steps.map((s, idx) => (
                <div
                  key={`${s.step}-${idx}`}
                  style={{
                    border: '1px solid var(--ds-separator)', borderRadius: 8, padding: '8px 10px',
                    background: 'var(--ds-canvas-secondary)',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
                    <Icon name={s.ok ? 'check-circle' : 'close'} size={12}
                      style={{ color: s.ok ? 'var(--ds-success)' : 'var(--ds-error)', flexShrink: 0 }} />
                    <span style={{ fontWeight: 600 }}>{s.label}</span>
                  </div>
                  {s.command && (
                    <pre style={{
                      margin: '6px 0 0', padding: '6px 8px', borderRadius: 6, overflowX: 'auto',
                      background: 'var(--ds-canvas)', border: '1px solid var(--ds-separator)',
                      fontFamily: 'var(--ds-font-mono)', fontSize: 11, lineHeight: 1.5,
                      color: 'var(--ds-text-secondary)', whiteSpace: 'pre-wrap', wordBreak: 'break-all',
                    }}>
                      $ {s.command}
                    </pre>
                  )}
                  {s.output && (
                    <pre style={{
                      margin: '6px 0 0', padding: '6px 8px', borderRadius: 6, maxHeight: 140, overflow: 'auto',
                      background: 'var(--ds-canvas)', border: '1px solid var(--ds-separator)',
                      fontFamily: 'var(--ds-font-mono)', fontSize: 11, lineHeight: 1.5,
                      color: 'var(--ds-text-tertiary)', whiteSpace: 'pre-wrap', wordBreak: 'break-word',
                    }}>
                      {s.output}
                    </pre>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', marginBottom: 10 }}>
          输入插件的包名、GitHub 仓库地址或本地目录路径。
        </div>
        <Input
          value={source}
          onChange={(e) => setSource(e.target.value)}
          placeholder="例如 story-rhythm"
          onPressEnter={handleInstall}
          allowClear
        />

        {/* 安装前授权可见：本地目录能直接解析清单，就把会跑的命令摊开；其余源安装后列出 */}
        {spawnPreview && spawnPreview.commands.length > 0 && (
          <div
            data-testid="install-spawn-preview"
            style={{
              marginTop: 10, padding: '8px 10px', borderRadius: 8,
              border: '1px solid var(--ds-border)', background: 'var(--ds-canvas-secondary)',
            }}
          >
            <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
              这个插件会在本机运行以下命令
            </div>
            {spawnPreview.commands.map((c, i) => (
              <CommandLine key={`${c.command}-${i}`} text={formatSpawnCommand(c)} />
            ))}
            {!spawnPreview.allowed && (
              <div style={{ marginTop: 6, fontSize: 11.5, color: 'var(--ds-warning)' }}>
                当前权限档不允许运行本地命令，安装后它不会被启用。
              </div>
            )}
          </div>
        )}
        <div style={{ marginTop: 8, fontSize: 11.5, color: 'var(--ds-text-tertiary)', lineHeight: 1.6 }}>
          插件通过在本机运行一条命令来提供能力；它会跑哪条命令，安装完成后列在插件条目上，启用前你就能看到。
        </div>

        <div style={{ marginTop: 12, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <Button type="link" size="small" style={{ paddingLeft: 0 }} onClick={() => setGuideOpen((v) => !v)}>
            <Space size={4}>
              <Icon name={guideOpen ? 'chevron-down' : 'chevron-right'} size={12} />
              插件安装引导和示例
            </Space>
          </Button>
          <Space size={6}>
            <Text type="secondary" style={{ fontSize: 12 }}>安装源</Text>
            <Select
              size="small"
              value={registryPreset}
              style={{ width: 170 }}
              onChange={setRegistryPreset}
              options={NPM_REGISTRY_PRESETS.map((p) => ({ value: p.key, label: p.label }))}
            />
          </Space>
        </div>

        {guideOpen && (
          <div style={{
            marginTop: 8, padding: '10px 12px', borderRadius: 8,
            border: '1px solid var(--ds-border)', background: 'var(--ds-canvas-secondary)',
          }}>
            <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 }}>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)' }}>填入插件 npm 包名</div>
                <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginTop: 4, lineHeight: 1.6 }}>
                  插件包名即 npm 包名（如 story-rhythm 或 @作者/插件名）；社区插件的 README
                  给出安装命令时，取 <Text code>npm install</Text> 或 <Text code>pnpm add</Text> 后面的包名。
                  <br />
                  示例：<Text code>story-rhythm</Text>
                </div>
              </div>
              <Button size="small" onClick={() => setSource('story-rhythm')}>填入示例</Button>
            </div>

            {registryPreset === 'custom' && (
              <div style={{ marginTop: 10 }}>
                <Input
                  size="small"
                  value={customRegistry}
                  onChange={(e) => setCustomRegistry(e.target.value)}
                  placeholder="https://npm.example.com/"
                />
                <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 4, lineHeight: 1.6 }}>
                  填写内网或私有 npm 源地址，以 http:// 或 https:// 开头。若为需要登录的源，请把凭据放在本机的 ~/.npmrc 里。
                </div>
              </div>
            )}
            {registryPreset !== 'custom' && (
              <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 8 }}>
                当前安装源：{NPM_REGISTRY_PRESETS.find((p) => p.key === registryPreset)?.value || '默认'}
              </div>
            )}
          </div>
        )}

        <Alert
          style={{ marginTop: 12 }}
          type="warning"
          showIcon
          description={(
            <div style={{ fontSize: 12, lineHeight: 1.7 }}>
              请确认插件来源可信。插件在本机以你的权限运行，来源不明的插件可能损坏梨最好食，或读取及泄露你的数据。
              插件的写入与外呼能力默认需要你在对话中确认后才会执行；其他插件请在更新时先卸载再安装新版。
            </div>
          )}
        />
      </Modal>

      {/* 新建插件骨架弹窗（「造插件」：生成 plugin.json + SKILL.md/能力声明并立即入库） */}
      <Modal
        open={scaffoldOpen}
        onCancel={() => setScaffoldOpen(false)}
        title="新建插件骨架"
        width={560}
        footer={[
          <Button key="cancel" onClick={() => setScaffoldOpen(false)}>取消</Button>,
          <Button key="create" type="primary" loading={creating} disabled={!scName.trim()} onClick={handleScaffold}>
            创建
          </Button>,
        ]}
      >
        <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', marginBottom: 12 }}>
          在本机 <Text code>data/plugins/</Text> 生成一个可用的插件骨架，并立即登记为「本地目录」插件。
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>插件名称</div>
            <Input
              value={scName}
              onChange={(e) => setScName(e.target.value)}
              placeholder="例如 章节节奏顾问"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>插件形态</div>
            <Select
              value={scKind}
              style={{ width: '100%' }}
              onChange={setScKind}
              options={[
                { value: 'skill', label: '技能包（生成技能说明，助手自动按场景调用）' },
                { value: 'mcp', label: '外部服务（生成启动命令声明骨架）' },
                { value: 'tools', label: '工具清单（生成工具参数说明骨架）' },
                { value: 'openapi', label: '接口文档（生成接口描述骨架）' },
              ]}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>描述</div>
            <Input value={scDesc} onChange={(e) => setScDesc(e.target.value)} placeholder="这个插件做什么" />
          </div>
          {scKind === 'skill' && (
            <div>
              <div style={{ fontSize: 12, marginBottom: 4 }}>使用场景（逗号分隔，写入 keywords）</div>
              <Input
                value={scWhen}
                onChange={(e) => setScWhen(e.target.value)}
                placeholder="检查节奏，评估章末钩子"
              />
            </div>
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Switch size="small" checked={scEnable} onChange={setScEnable} aria-label="创建后立即启用" />
            <span style={{ fontSize: 12 }}>创建后立即启用</span>
          </div>
        </div>
      </Modal>
      </div>
    </div>
  );
};

/** 判定依据的一行：✓ / ✗ / — + 事实描述（只陈述事实，不写主观结论） */
const FactLine: React.FC<{ fact: string; state: FactState; text: string }> = ({ fact, state, text }) => (
  <div
    data-fact={fact}
    data-state={state}
    style={{ display: 'flex', gap: 6, fontSize: 11.5, lineHeight: 1.7 }}
  >
    <span
      aria-hidden
      style={{
        fontWeight: 700,
        color: state === 'yes'
          ? 'var(--ds-success)'
          : state === 'no' ? 'var(--ds-error)' : 'var(--ds-text-tertiary)',
      }}
    >
      {state === 'yes' ? '✓' : state === 'no' ? '✗' : '—'}
    </span>
    <span style={{ color: 'var(--ds-text-secondary)' }}>{text}</span>
  </div>
);

/**
 * 已安装插件行：
 *   - 使用范围标签只三档（可用 / 自带界面 / 需转换）+ 一句中性原因
 *   - 「为什么」展开可核实依据（✓ / ✗ / —）
 *   - 用不了的条目不渲染（「不可用」在上层就被过滤掉，这里拿到的都是能用的）
 *   - 需转换的条目不放开开关（它跑不起来），只给「转换成等效插件」这一个动作
 */
const InstalledPluginRow: React.FC<{
  entry: PluginUsabilityEntry;
  toneIndex: number;
  last: boolean;
  busy: boolean;
  translating: boolean;
  /** 当前权限档是否允许在本机起进程 */
  spawnAllowed: boolean;
  onToggle: (rec: PluginRecord, next: boolean) => void;
  onUninstall: (rec: PluginRecord) => void;
  onTranslate: (rec: PluginRecord) => void;
  onOpenMicro?: (slug: string) => void;
  onGotoSkills?: () => void;
}> = ({ entry, toneIndex, last, busy, translating, spawnAllowed, onToggle, onUninstall, onTranslate, onOpenMicro, onGotoSkills }) => {
  const [whyOpen, setWhyOpen] = useState(false);
  const rec = entry.record;
  const { usability } = entry;
  const name = prettifyPluginName(rec ? (rec.displayName || rec.name) : entry.packageName);
  /** 授权可见性：它会在本机跑哪条命令 / 这个权限档允不允许跑 */
  const spawnCommands = pluginSpawnCommands(rec);
  const spawnBlocked = isSpawnBlocked(rec, spawnAllowed);
  // 徽章去重（careless P1-13）：微插件只留 范围+版本+一个合并的出现位置 pill，
  // 不再叠「普通包/来源」与四槽位四 pill；来源只认已知映射，空/「—」等占位不渲染空 pill。
  const microSlug = (rec?.manifest as any)?.microWorkbenchSlug || (rec?.manifest as any)?.micro_workbench_slug;
  const slotLabels = microSlug
    ? normalizeSlots((rec?.manifest as any)?.slots).map((s) => MICRO_PLUGIN_SLOT_LABEL[s] || s)
    : [];
  const isMicro = slotLabels.length > 0;
  const versionLabel = rec?.version && !['—', '-', ''].includes(rec.version.trim()) ? rec.version : '';
  const kindLabel = !isMicro && rec && rec.kind !== 'package' ? (KIND_LABEL[rec.kind] || '') : '';
  const sourceLabel = !isMicro && rec ? (SOURCE_LABEL[rec.sourceType] || '') : '';
  const descText = rec ? (rec.description || '').trim() : '';
  // 正文只留一处：微插件的出现位置已在合并 pill 里，reason 不再复述四槽位；
  // 描述与 reason 逐字相同也不重复渲染第二遍。
  const showReason = !isMicro && usability.reason.trim() !== descText;

  /** 后端原文只进控制台：界面统一说「请稍后再试」，不回显内部开关名与命令 */
  useEffect(() => {
    if (rec?.status === 'error' && rec.lastError) {
      console.warn('[Plugins] 插件失败原因:', rec.name, rec.lastError);
    }
  }, [rec?.status, rec?.name, rec?.lastError]);

  return (
    <PluginRow
      icon={rec ? (KIND_ICON[rec.kind] || 'package') : 'package'}
      toneIndex={toneIndex}
      last={last}
      title={(
        <>
          <Tooltip
            title={
              rec
                ? '包名：' + (rec.name || rec.sourceRef || rec.id) + (rec.sourceRef ? ' · 来源：' + rec.sourceRef : '')
                : '包名：' + entry.packageName
            }
          >
            <span data-testid={'plugin-package-' + entry.key}>{name}</span>
          </Tooltip>
          <Tag color={PLUGIN_SCOPE_TAG[usability.scope]} style={{ margin: 0, fontSize: 10 }}>
            {usability.label}
          </Tag>
          {versionLabel && <Tag style={{ margin: 0, fontSize: 10 }}>{versionLabel}</Tag>}
          {kindLabel && <Tag color="blue" style={{ margin: 0, fontSize: 10 }}>{kindLabel}</Tag>}
          {sourceLabel && <Tag style={{ margin: 0, fontSize: 10 }}>{sourceLabel}</Tag>}
          {rec?.status === 'registered' && <Tag style={{ margin: 0, fontSize: 10 }}>仅登记</Tag>}
          {isMicro && (
            <Tag color="purple" style={{ margin: 0, fontSize: 10 }}>
              出现位置：{slotLabels.join('、')}
            </Tag>
          )}
          {rec?.status === 'error' && (
            <Tag color={spawnBlocked ? 'orange' : 'red'} style={{ margin: 0, fontSize: 10 }}>
              {spawnBlocked ? '需要本地命令' : '启用失败'}
            </Tag>
          )}
        </>
      )}
      description={(
        <>
          {descText && descText !== '—' && <div>{descText}</div>}
          {showReason && (
            <div style={{ marginTop: descText ? 2 : 0, color: 'var(--ds-text-secondary)' }}>{usability.reason}</div>
          )}
          {spawnCommands.length > 0 && (
            <div data-testid={`spawn-cmd-${entry.key}`} style={{ marginTop: 4 }}>
              <span style={{ color: 'var(--ds-text-secondary)' }}>会在本机运行：</span>
              {spawnCommands.map((c, i) => (
                <CommandLine key={`${c.command}-${i}`} text={formatSpawnCommand(c)} />
              ))}
            </div>
          )}
          {spawnBlocked && (
            <div
              data-testid={`spawn-blocked-${entry.key}`}
              style={{ marginTop: 4, color: 'var(--ds-warning)' }}
            >
              需要在本机运行命令，当前权限档不允许，所以它没有运行。
            </div>
          )}
          <button
            type="button"
            onClick={() => setWhyOpen((v) => !v)}
            aria-expanded={whyOpen}
            aria-label={`为什么：${name}`}
            style={{
              marginTop: 4, padding: '0 6px', fontSize: 11, lineHeight: 1.7,
              background: 'transparent', color: 'var(--ds-accent)',
              border: '1px solid var(--ds-border)', borderRadius: 6, cursor: 'pointer',
            }}
          >
            为什么{whyOpen ? ' ▴' : ' ▾'}
          </button>
          {whyOpen && (
            <div
              data-testid={`facts-${entry.key}`}
              style={{
                marginTop: 6, padding: '8px 10px', borderRadius: 8,
                background: 'var(--ds-canvas-secondary)', border: '1px solid var(--ds-separator)',
              }}
            >
              <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 4 }}>
                判定依据（只列可核实的事实）
              </div>
              {/* 技能插件：先把「为什么算可用」那条事实摆出来。
                  只列工具/界面两行时，纯技能插件会变成「可用 + 两个 ✗」，判定与依据互相打架。 */}
              {usability.facts.skillCount > 0 && (
                <FactLine
                  fact="skills"
                  state="yes"
                  text={`已登记 ${usability.facts.skillCount} 项 Agent 技能 —— 到技能库查看与使用`}
                />
              )}
              <FactLine fact="tools" state={usability.facts.serverTools} text="有工具注册 —— 助手可以直接调用它" />
              <FactLine fact="client" state={usability.facts.clientUi} text="自带界面 —— 装好后重启生效" />
            </div>
          )}
          {/* 微插件的能力就是界面本身、纯技能的项数已在 reason 里说过，不再第三遍复述 */}
          {rec && !isMicro && usability.facts.skillCount === 0 && rec.capabilities.length > 0 && (
            <div style={{ marginTop: 2, opacity: 0.85 }}>
              已启用 {rec.capabilities.length} 项能力
            </div>
          )}
          {/* 批次 S / P0-2：技能插件给「去技能库」入口，不让它装好了却只能在这看见名字 */}
          {rec?.kind === 'skill' && onGotoSkills && (
            <Button
              type="link"
              size="small"
              data-testid={`goto-skills-${entry.key}`}
              style={{ padding: '0 4px', fontSize: 11, height: 'auto' }}
              onClick={(e) => { e.stopPropagation(); onGotoSkills(); }}
            >
              去技能库
            </Button>
          )}
          {usability.scope === 'convertible' && (
            <div style={{ marginTop: 2, color: 'var(--ds-text-tertiary)' }}>
              {'本软件不能直接运行它 ——'}
              <Button
                type="link"
                size="small"
                loading={translating}
                style={{ padding: '0 4px', fontSize: 11, height: 'auto' }}
                onClick={(e) => {
                  e.stopPropagation();
                  onTranslate(rec as PluginRecord);
                }}
              >
                转换成等效插件
              </Button>
            </div>
          )}
          {rec?.status === 'error' && rec.lastError && !spawnBlocked && (
            <div style={{ marginTop: 2, color: 'var(--ds-error)' }}>
              安装或启用失败，请稍后再试
            </div>
          )}
        </>
      )}
      control={rec ? (
        <Space size={8}>
          {rec.enabled && ((rec.manifest as any)?.microWorkbenchSlug || (rec.manifest as any)?.micro_workbench_slug) && onOpenMicro && (
            <Button
              size="small"
              type="primary"
              ghost
              onClick={() => onOpenMicro(String((rec.manifest as any).microWorkbenchSlug || (rec.manifest as any).micro_workbench_slug))}
            >
              打开
            </Button>
          )}
          {usability.scope === 'convertible' ? null : (
            <Switch
              size="small"
              checked={rec.enabled}
              loading={busy}
              disabled={spawnBlocked && !rec.enabled}
              onChange={(v) => onToggle(rec, v)}
              aria-label={`启用或停用 ${name}`}
            />
          )}
          <Popconfirm
            title="卸载插件"
            description={`确定卸载「${name}」？其已激活的能力会被撤销。`}
            okText="卸载"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={() => onUninstall(rec)}
          >
            <Button size="small" danger type="text" loading={busy} aria-label="卸载插件">
              <Icon name="trash" size={14} />
            </Button>
          </Popconfirm>
        </Space>
      ) : null}
    />
  );
};

/**
 * 内置能力行的统一口径（T-163 乙案）：标题「梨白内置能力 · 中文名」，
 * 内部标识收进 tooltip（界面上不出现任何第三方包名前缀）。
 */
function builtinTitle(item: BuiltinPlugin): string {
  return item.name;
}

/** 内置能力标识（tooltip 用；真实来源是登记表里的 id，不编造包名） */
const builtinIdentity = (_item: BuiltinPlugin) => '随软件内置的实验性能力';

/**
 * 实验性插件行：右侧放开关。
 * 这些能力目前没有全局开关（在 AI 面板中按需开启），所以开关是 **disabled** 的，
 * 并用 tooltip 说明去哪里开 —— 宁可给一个说明清楚的禁用开关，也不放一个点了没反应的假开关。
 */
const ExperimentalRowView: React.FC<{
  item: BuiltinPlugin;
  toneIndex: number;
  last: boolean;
}> = ({ item, toneIndex, last }) => (
  <PluginRow
    icon={item.icon}
    toneIndex={toneIndex}
    last={last}
    title={(
      <>
        <Tooltip title={builtinIdentity(item)}>
          <span data-testid={'builtin-name-' + item.id}>{builtinTitle(item)}</span>
        </Tooltip>
        <Tag color="orange" style={{ margin: 0, fontSize: 10 }}>实验性</Tag>
      </>
    )}
    description={item.description}
    control={item.route ? <Icon name="chevron-right" size={14} style={{ color: 'var(--ds-text-tertiary)' }} /> : null}
  />
);

/** 独立页面（/plugins）：页头 + 主体 */
export default function Plugins() {
  usePageCapability('/plugins', 'Plugins', 'ai-tools', [
    { id: 'plugins.view', description: '查看插件列表', type: 'query', permission: 'auto' },
    { id: 'plugins.install', description: '安装插件', type: 'mutation', permission: 'confirm' },
    { id: 'plugins.toggle', description: '启用或停用插件', type: 'mutation', permission: 'confirm' },
    { id: 'plugins.uninstall', description: '卸载插件', type: 'mutation', permission: 'confirm' },
  ], () => [
    // 插件数据由 PluginsSettingsSection 持有；这里不复制一份状态，避免两个真源
    { name: 'page', type: 'string', description: '当前页面', value: 'plugins' },
  ]);

  return (
    <div
      style={{
        padding: '12px 16px',
        height: '100%',
        boxSizing: 'border-box',
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginBottom: 10, flexShrink: 0, flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Title level={4} style={{ margin: 0, color: 'var(--ds-text-primary)' }}>插件</Title>
          <Tooltip title="插件用来扩展软件能力：可接入外部服务、技能包、工具清单或自定义工具">
            <span style={{ color: 'var(--ds-text-tertiary)', cursor: 'help', display: 'inline-flex' }}>
              <Icon name="info" size={14} />
            </span>
          </Tooltip>
        </div>
        <Text type="secondary" style={{ fontSize: 13 }}>安装、启用和配置插件</Text>
      </div>
      <PluginsSettingsSection />
    </div>
  );
}
