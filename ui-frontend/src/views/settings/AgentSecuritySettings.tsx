import React, { useState, useEffect, useCallback } from 'react';
import {
  Card,
  Typography,
  Radio,
  Button,
  Space,
  Tag,
  Table,
  Popconfirm,
  App,
  Row,
  Col,
  Alert,
  Divider,
  Statistic,
  Badge,
  Switch,
  Input,
  Select,
  Collapse,
} from 'antd';
import {
  SafetyCertificateOutlined,
  LockOutlined,
  ThunderboltOutlined,
  CheckCircleOutlined,
  StopOutlined,
  HistoryOutlined,
  DeleteOutlined,
  ReloadOutlined,
  SearchOutlined,
  FolderOpenOutlined,
} from '@ant-design/icons';
import client from '../../api/client';
import { Icon } from '../../design-system/icons';
import { WorkspaceRootSection } from '../../components/settings/WorkspaceRootSection';
import {
  PERMISSION_SETTINGS_READONLY,
  PERMISSION_SETTINGS_CURRENT,
  WORKSPACE_ROOT_TITLE,
  permissionTierLabel,
  normalizePermissionTier,
} from '../../design-system/copy/plainCopy';

const { Text, Paragraph } = Typography;

// ============================================================
// 权限档（access_mode）：仅可查看 / 工作区内修改 / 自动执行 / 完全权限
// 生效方式 = 档位 ceiling ∩ 用户策略 ∩ access_mode（后端 agent_access_mode.judge_action
// 是唯一判定）。T-346：切换档位的控件只有对话面板顶部那一颗，本页只做**只读**回显。
// ============================================================
type AccessMode = 'read_only' | 'workspace_write' | 'auto' | 'full';

// 档位名只有一处真源：plainCopy.PERMISSION_TIER_LABELS（与后端 ACCESS_MODE_LABELS 逐字一致），
// 本页不再写第二份字面量。

interface AgentPolicy {
  mutationGateMode: 'always_ask' | 'read_only' | 'auto' | 'autonomous_whitelist';
  planApprovalEnforced: boolean;
  auditLoggingEnabled: boolean;
  allowTerminal: boolean;
  autonomousWhitelist?: string[];
  capabilities?: Record<string, boolean>;
  // T-035：权限选择器 + 工作区两层（作品范围 / 目录范围）
  accessMode: AccessMode;
}

// 外部操控能力（与后端 VALID_CAPABILITY_KEYS 及 host_control_tools / browser_action_tools 绑定）
const CAPABILITY_META: Array<{ key: string; label: string; desc: string }> = [
  { key: 'computer_use', label: '调用电脑软件', desc: '截屏、切换桌面窗口并受控执行键鼠操作（每次需你确认）' },
  { key: 'browser_control', label: '控制浏览器', desc: '驱动内置或系统浏览器打开网页、点击与填写表单（每次需你确认）' },
  { key: 'app_launch', label: '启动第三方软件', desc: '列举当前运行应用或启动本机已安装软件（每次需你确认）' },
];
const CAPABILITY_KEYS = CAPABILITY_META.map((c) => c.key);
// ============================================================
// 三档分层（global / incubation / creative）
// 层级关系与每档上限由后端 agent_tier.py 写死；本页面只负责呈现与「上限内收窄」
// ============================================================
type AgentTier = 'global' | 'incubation' | 'creative';

interface TierLockedKey {
  key: string;
  reason: string;
  granted_by?: string;
  kind?: string;
  field?: string;
}

interface TierPreset {
  capabilities: string[];
  tools: string[];
}

interface TierMeta {
  label: string;
  description: string;
  ceiling: { capabilities: string[]; tools: string[] };
  lockedCapabilities: TierLockedKey[];
  presets: Record<string, TierPreset>;
  presetLabels: Record<string, string>;
  effectiveNote: string;
}

const TIER_TABS: Array<{ key: AgentTier; label: string; hint: string }> = [
  { key: 'global', label: '全局 AI', hint: '全局助手与系统级操作权限' },
  { key: 'incubation', label: '孵化 AI', hint: '作品孵化与素材整理场景下的权限范围' },
  { key: 'creative', label: '创作 AI', hint: '正文写作与编辑场景下的权限范围' },
];

const PRESET_ORDER: Array<'conservative' | 'recommended' | 'loose'> = ['conservative', 'recommended', 'loose'];

interface PolicyAuditChange {
  field: string;
  from: unknown;
  to: unknown;
}

interface PolicyAuditEntry {
  who: string;
  when: string;
  tier: string;
  tier_label?: string;
  changes: PolicyAuditChange[];
}

const formatAuditValue = (value: unknown): string => {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'boolean') return value ? '开启' : '关闭';
  if (Array.isArray(value)) return value.length === 0 ? '空' : value.join('、');
  return String(value);
};

interface AuditStats {
  total: number;
  successCount: number;
  failCount: number;
  lastCall: string;
}

interface ToolDefinition {
  name: string;
  category: string;
  level: 'READ' | 'WRITE' | 'DELETE' | 'SYSTEM';
  description: string;
  gateBehavior: string;
}

// 工具矩阵的唯一真源是后端实时注册表（GET /settings/tool-registry-matrix）。
// 旧版本在这里维护 60+ 行硬编码工具清单做「请求失败兜底」：用户会以为那是真实运行态，
// 所以已整块删除；读不到注册表时界面明说「加载失败」，不回退任何本地假数据。

export const AgentSecuritySettings: React.FC = () => {
  const { message } = App.useApp();

  const [policy, setPolicy] = useState<AgentPolicy>({
    mutationGateMode: 'always_ask',
    planApprovalEnforced: true,
    auditLoggingEnabled: true,
    allowTerminal: false,
    capabilities: { computer_use: false, browser_control: false, app_launch: false },
    // 后端缺失 access_mode 时按 full 返回（老策略兼容，不静默收紧）
    accessMode: 'full',
  });
  const [loadingPolicy, setLoadingPolicy] = useState<boolean>(false);
  const [savingPolicy, setSavingPolicy] = useState<boolean>(false);

  const [auditStats, setAuditStats] = useState<AuditStats>({
    total: 0,
    successCount: 0,
    failCount: 0,
    lastCall: '-',
  });
  const [loadingStats, setLoadingStats] = useState<boolean>(false);
  // true = 后端明确报失败或数据缺失：界面显示「暂不可用」，绝不显示 0
  const [statsUnavailable, setStatsUnavailable] = useState<boolean>(false);
  const [clearingAudit, setClearingAudit] = useState<boolean>(false);

  const [toolsMatrix, setToolsMatrix] = useState<ToolDefinition[]>([]);
  const [loadingMatrix, setLoadingMatrix] = useState<boolean>(false);
  // true = 工具注册表读不到：界面显示「加载失败」，不回退任何本地清单
  const [matrixUnavailable, setMatrixUnavailable] = useState<boolean>(false);
  const [matrixSearch, setMatrixSearch] = useState<string>('');
  const [matrixCategory, setMatrixCategory] = useState<string>('all');

  // 三档分层：默认 global（与三档前行为一致）；切换层只换呈现与上限，不新建页面
  const [tier, setTier] = useState<AgentTier>('global');
  const [tierMeta, setTierMeta] = useState<TierMeta | null>(null);
  const [auditTier, setAuditTier] = useState<AgentTier | 'all'>('all');
  const [auditEntries, setAuditEntries] = useState<PolicyAuditEntry[]>([]);
  const [loadingAudit, setLoadingAudit] = useState<boolean>(false);

  // 把后端返回的策略体灌进表单（同时兼容 snake_case / camelCase）
  const applyPolicyPayload = useCallback((data: Record<string, any> | null | undefined) => {
    if (!data || typeof data !== 'object') return;
    // capabilities 深合并：后端未返回的键一律视为关闭（Fail-Closed）
    const rawCaps = data.capabilities && typeof data.capabilities === 'object' ? data.capabilities : {};
    const mergedCaps: Record<string, boolean> = {};
    for (const capKey of CAPABILITY_KEYS) {
      mergedCaps[capKey] = Boolean(rawCaps[capKey]);
    }
    // 权限档：缺失 / 非法一律 full（后端语义），旧值（confirm / workspace）就地折成四档
    // 旧值（confirm / workspace）的迁移表也只有 plainCopy 那一份
    const accessMode = normalizePermissionTier(
      String(data.access_mode ?? data.accessMode ?? 'full'),
    ) as AccessMode;
    setPolicy({
      mutationGateMode: data.mutation_gate_mode || data.mutationGateMode || 'always_ask',
      planApprovalEnforced: data.plan_approval_enforced ?? data.planApprovalEnforced ?? true,
      auditLoggingEnabled: data.audit_logging_enabled ?? data.auditLoggingEnabled ?? true,
      allowTerminal: Boolean(data.allow_terminal ?? data.allowTerminal ?? false),
      autonomousWhitelist: data.autonomous_whitelist ?? data.autonomousWhitelist ?? [],
      capabilities: mergedCaps,
      accessMode,
    });
    const ceiling = data.ceiling;
    if (ceiling && typeof ceiling === 'object') {
      setTierMeta({
        label: data.label || '',
        description: data.description || '',
        ceiling: {
          capabilities: Array.isArray(ceiling.capabilities) ? ceiling.capabilities : [],
          tools: Array.isArray(ceiling.tools) ? ceiling.tools : [],
        },
        lockedCapabilities: Array.isArray(data.locked_capabilities) ? data.locked_capabilities : [],
        presets: data.presets && typeof data.presets === 'object' ? data.presets : {},
        presetLabels: data.preset_labels && typeof data.preset_labels === 'object' ? data.preset_labels : {},
        effectiveNote: data.effective_note || '保存后将在下次会话生效',
      });
    } else {
      // 后端未回传上限（老后端）：不做任何禁用，行为与三档前一致
      setTierMeta(null);
    }
  }, []);

  const fetchPolicy = useCallback(async (tierKey: AgentTier) => {
    setLoadingPolicy(true);
    try {
      const res = await client.get('/settings/agent-policy', { params: { tier: tierKey } });
      const body = res as Record<string, any>;
      applyPolicyPayload(body?.data?.data ?? body?.data ?? body);
    } catch (err: unknown) {
      const e = err as { message?: string };
      try {
        const fallback = await client.get('/settings/agent-policy');
        const fbBody = fallback as Record<string, any>;
        applyPolicyPayload(fbBody?.data?.data ?? fbBody?.data ?? fbBody);
        message.info('已按全局安全策略展示');
      } catch (fallbackErr: unknown) {
        const fe = fallbackErr as { message?: string };
        message.error('读取安全策略失败: ' + String(fe?.message || e?.message || '网络异常'));
      }
    } finally {
      setLoadingPolicy(false);
    }
  }, [applyPolicyPayload, message]);

  // 策略变更审计（who / when / tier / from→to）
  const fetchAudit = useCallback(async (filter: AgentTier | 'all') => {
    setLoadingAudit(true);
    try {
      const params: Record<string, string | number> = { limit: 20 };
      if (filter !== 'all') params.tier = filter;
      const res = await client.get('/settings/agent-policy/audit', { params });
      const resBody = res as Record<string, any>;
      const data = resBody?.data?.data ?? resBody?.data ?? resBody;
      setAuditEntries(Array.isArray(data?.entries) ? data.entries : []);
    } catch (err) {
      console.warn('[AgentSecuritySettings] 读取策略变更审计失败:', err);
      setAuditEntries([]);
    } finally {
      setLoadingAudit(false);
    }
  }, []);

  const isToolAllowed = useCallback(
    (name: string) => !tierMeta || tierMeta.ceiling.tools.includes(name),
    [tierMeta],
  );
  const isCapabilityAllowed = useCallback(
    (key: string) => !tierMeta || tierMeta.ceiling.capabilities.includes(key),
    [tierMeta],
  );

  const fetchStats = useCallback(async () => {
    setLoadingStats(true);
    try {
      const res = await client.get('/settings/audit-stats');
      // 兼容两种响应形态：拦截器返回的响应体 / 直传的 { code, success, data }
      const resObj = res as Record<string, any>;
      const body = resObj && typeof resObj === 'object' && resObj.success !== undefined ? resObj : (resObj?.data ?? {});
      const data = body?.data;
      // 失败或没有数据就报「暂不可用」：把失败显示成 0 会让人误判成「门禁从未拦截过任何操作」
      if (body?.success === false || !data || typeof data !== 'object' || typeof data.total !== 'number') {
        setStatsUnavailable(true);
        return;
      }
      setAuditStats({
        total: data.total,
        successCount: Number(data.success_count ?? data.successCount) || 0,
        failCount: Number(data.fail_count ?? data.failCount) || 0,
        lastCall: data.last_call || data.lastCall || '-',
      });
      setStatsUnavailable(false);
    } catch (err) {
      console.warn('[AgentSecuritySettings] 读取审计统计失败:', err);
      setStatsUnavailable(true);
    } finally {
      setLoadingStats(false);
    }
  }, []);

  const fetchToolsMatrix = useCallback(async () => {
    setLoadingMatrix(true);
    try {
      const res = await client.get('/settings/tool-registry-matrix');
      const resObj = res as Record<string, any>;
      const rawList = resObj?.data?.data?.tools ?? resObj?.data?.tools ?? resObj?.tools;
      if (!Array.isArray(rawList)) {
        // 响应里没有工具清单 = 没读到注册表：不能拿本地清单冒充真实运行态
        setToolsMatrix([]);
        setMatrixUnavailable(true);
        return;
      }
      const mapped: ToolDefinition[] = rawList.map((item: Record<string, any>) => ({
        name: item.name,
        category: item.category || '通用',
        level: (item.level?.toUpperCase() || 'READ') as ToolDefinition['level'],
        description: item.description || '',
        gateBehavior: item.gate_behavior || item.effective_status || '放行',
      }));
      setToolsMatrix(mapped);
      setMatrixUnavailable(false);
    } catch (err) {
      console.warn('[AgentSecuritySettings] 读取工具注册表失败:', err);
      setToolsMatrix([]);
      setMatrixUnavailable(true);
    } finally {
      setLoadingMatrix(false);
    }
  }, []);

  useEffect(() => {
    void fetchPolicy(tier);
  }, [fetchPolicy, tier]);

  // 对话面板顶部切换权限档时，设置页立即同步刷新「AI 权限」与「智能体写入拦截模式」
  useEffect(() => {
    const onPermissionChanged = () => {
      void fetchPolicy(tier);
    };
    window.addEventListener('agent-permission-changed', onPermissionChanged);
    return () => {
      window.removeEventListener('agent-permission-changed', onPermissionChanged);
    };
  }, [fetchPolicy, tier]);

  useEffect(() => {
    fetchStats();
    fetchToolsMatrix();
    void fetchAudit(auditTier);
  }, [fetchStats, fetchToolsMatrix, fetchAudit, auditTier]);

  const handleUpdatePolicy = async (newPolicy: Partial<AgentPolicy>) => {
    const merged = { ...policy, ...newPolicy };
    setSavingPolicy(true);
    try {
      // 显式带 tier：global 档仍写入同一存储位，不传 tier 的四个既有调用方行为不变
      const res = await client.post(
        '/settings/agent-policy',
        {
          mutation_gate_mode: merged.mutationGateMode,
          plan_approval_enforced: merged.planApprovalEnforced,
          audit_logging_enabled: merged.auditLoggingEnabled,
          allow_terminal: merged.allowTerminal,
          autonomous_whitelist: merged.autonomousWhitelist ?? [],
          capabilities: merged.capabilities ?? {},
          // 权限档；工作区目录/作品范围由 WorkspaceRootSection 自己按「读-改-写」落库
          access_mode: merged.accessMode,
          tier,
        },
        { headers: { 'X-Silent-Error': '1' } },
      );
      const resObj = res as Record<string, any>;
      const payload = resObj?.data ?? resObj;
      if (payload && (payload.success !== false)) {
        setPolicy(merged);
        window.dispatchEvent(new CustomEvent('agent-permission-changed', { detail: { mode: merged.accessMode } }));
        const tierLabel = TIER_TABS.find((item) => item.key === tier)?.label || tier;
        message.success(tierLabel + ' 策略已保存，将在下次会话生效');
        void fetchToolsMatrix();
        void fetchAudit(auditTier);
      } else {
        message.error(payload?.message || '保存策略失败');
      }
    } catch (err: unknown) {
      const e = err as { response?: { data?: { detail?: Record<string, any> } }; message?: string };
      // 超上限：后端 400 会逐项指出「哪个键超限、为什么（属于哪个更高档）」
      const detail = e?.response?.data?.detail;
      const violations = detail?.data?.violations;
      const fieldErrors = detail?.data?.errors;
      if (Array.isArray(fieldErrors) && fieldErrors.length > 0) {
        // 权限档 / 工作区字段非法：后端 400 逐字段说明，这里逐条弹给人看
        message.error(detail?.message || '权限策略字段校验失败');
        fieldErrors.forEach((item: { field?: string; message?: string }) => {
          message.warning(String(item?.field || '字段') + '：' + String(item?.message || '取值非法'));
        });
      } else if (Array.isArray(violations) && violations.length > 0) {
        message.error(detail?.message || '本档不允许放开该能力');
        violations.forEach((item: TierLockedKey) => {
          message.warning(item.key + '：' + item.reason);
        });
      } else {
        message.error('保存策略失败: ' + String(e?.message || '网络异常'));
      }
    } finally {
      setSavingPolicy(false);
    }
  };

  // 三档预设（保守 / 推荐 / 宽松）→ 本档上限内的三组子集，免去逐项勾选
  const handleApplyPreset = async (presetKey: 'conservative' | 'recommended' | 'loose') => {
    const preset = tierMeta?.presets?.[presetKey];
    if (!preset) return;
    const allowedCaps = new Set(preset.capabilities || []);
    const capabilities: Record<string, boolean> = {};
    for (const capKey of CAPABILITY_KEYS) {
      capabilities[capKey] = allowedCaps.has(capKey);
    }
    const writable = new Set(
      toolsMatrix
        .filter((tool) => tool.level === 'WRITE')
        .map((tool) => tool.name),
    );
    // 工具清单读不到时不改白名单：把空清单当「没有可放行的写工具」会清掉用户已有配置
    const whitelist = matrixUnavailable
      ? (policy.autonomousWhitelist ?? [])
      : (preset.tools || []).filter((name) => writable.has(name));
    await handleUpdatePolicy({ capabilities, autonomousWhitelist: whitelist });
  };

  const handleClearAudit = async () => {
    setClearingAudit(true);
    try {
      const res = await client.post('/settings/audit-clear');
      const resObj = res as Record<string, any>;
      const payload = resObj?.data ?? resObj;
      if (payload && (payload.success !== false)) {
        message.success('工具调用审计日志已清空');
        fetchStats();
      } else {
        message.error(payload?.message || '清空失败');
      }
    } catch (err: unknown) {
      const e = err as { message?: string };
      message.error(`清空审计日志失败: ${e?.message || '网络异常'}`);
    } finally {
      setClearingAudit(false);
    }
  };

  const getLevelTag = (level: string) => {
    switch (level) {
      case 'WRITE':
        return <Tag color="orange">写入</Tag>;
      case 'DELETE':
        return <Tag color="red">删除</Tag>;
      case 'SYSTEM':
        return <Tag color="purple">系统命令</Tag>;
      case 'READ':
      default:
        return <Tag color="blue">只读</Tag>;
    }
  };

  const getStatusBadge = (tool: ToolDefinition) => {
    // 权限档是外层上限：先按 access_mode 判定（后端 access_mode 层先于其余判定）
    const looksLikeFileTool = /(^|[._-])(file|files|fs|dir|path|terminal|bash|shell|cmd|command|workspace)([._-]|$)/i
      .test(tool.name);
    if (policy.accessMode === 'read_only') {
      if (tool.level === 'READ' && !looksLikeFileTool) {
        return <Badge status="warning" text="仅可查看档：只读可用" />;
      }
      return <Badge status="error" text="阻断（仅可查看档）" />;
    }
    if (
      policy.accessMode === 'workspace_write'
      && (tool.level === 'SYSTEM' || tool.level === 'DELETE')
      && tool.name !== 'terminal'
    ) {
      return <Badge status="error" text="阻断（工作区内修改档）" />;
    }
    if (policy.mutationGateMode === 'read_only') {
      if (tool.level === 'READ') {
        return <Badge status="success" text="允许" />;
      }
      return <Badge status="error" text="只读拦截" />;
    }
    if (tool.level === 'READ') {
      return <Badge status="success" text="自动执行" />;
    }
    if (tool.level === 'WRITE') {
      if (
        policy.mutationGateMode === 'autonomous_whitelist' &&
        policy.autonomousWhitelist?.includes(tool.name)
      ) {
        if (!policy.planApprovalEnforced) {
          return <Badge status="processing" text="白名单自动执行" />;
        } else {
          return <Badge status="warning" text="需确认（任务暂停优先）" />;
        }
      }
      return <Badge status="warning" text="需确认" />;
    }
    if (tool.name === 'terminal') {
      return policy.allowTerminal
        ? <Badge status="warning" text="需确认" />
        : <Badge status="error" text="已禁用" />;
    }
    return <Badge status="error" text="默认拦截" />;
  };

  const columns = [
    {
      title: '工具名称',
      dataIndex: 'name',
      key: 'name',
      render: (text: string) => <Text code copyable>{text}</Text>,
    },
    {
      title: '分类',
      dataIndex: 'category',
      key: 'category',
      width: 120,
    },
    {
      title: '权限级别',
      dataIndex: 'level',
      key: 'level',
      width: 110,
      render: (level: string) => getLevelTag(level),
    },
    {
      title: '说明',
      dataIndex: 'description',
      key: 'description',
    },
    {
      title: '当前场景',
      key: 'tierScope',
      width: 130,
      render: (_: unknown, record: ToolDefinition) =>
        isToolAllowed(record.name) ? (
          <Tag color="success">可用</Tag>
        ) : (
          <Tag>仅全局 AI</Tag>
        ),
    },
    {
      title: '执行策略',
      key: 'gateBehavior',
      width: 160,
      render: (_: unknown, record: ToolDefinition) => getStatusBadge(record),
    },
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* 执行方式与只读保护（新方案一）：顶栏切「直接干 / 先问我」，这里可开启「只看不改」 */}
      <Card
        size="small"
        title={
          <Space>
            <LockOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>AI 执行方式</span>
            <Tag
              data-testid="permission-level-readonly"
              color={policy.accessMode === 'read_only' ? 'default' : policy.accessMode === 'full' ? 'success' : 'processing'}
            >
              {PERMISSION_SETTINGS_CURRENT}{permissionTierLabel(policy.accessMode)}
            </Tag>
          </Space>
        }
        loading={loadingPolicy && !tierMeta}
        style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {PERMISSION_SETTINGS_READONLY}
          </Text>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingTop: 4, borderTop: '1px solid var(--ds-border)' }}>
            <div>
              <div style={{ fontSize: 13, fontWeight: 500 }}>只看不改（只读防误改）</div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                开启后 AI 只能查看与检索，不改动任何文件或设定；关闭后恢复开启前的执行方式。
              </Text>
            </div>
            <Switch
              data-testid="permission-readonly-switch"
              checked={policy.accessMode === 'read_only'}
              onChange={async (checked) => {
                const prevKey = 'libai_prev_non_readonly_mode';
                if (checked && policy.accessMode !== 'read_only') {
                  try { localStorage.setItem(prevKey, policy.accessMode); } catch { /* ignore storage error */ }
                }
                let restoredMode: 'full' | 'workspace_write' | 'auto' = 'full';
                if (!checked) {
                  try {
                    const saved = localStorage.getItem(prevKey);
                    if (saved === 'workspace_write' || saved === 'auto' || saved === 'full') {
                      restoredMode = saved;
                    }
                  } catch { /* ignore storage error */ }
                }
                const nextMode = checked ? 'read_only' : restoredMode;
                try {
                  await client.post('/settings/ai-write-permission', { mode: nextMode });
                  setPolicy((prev) => ({ ...prev, accessMode: nextMode }));
                  window.dispatchEvent(new CustomEvent('agent-permission-changed', { detail: { mode: nextMode } }));
                  message.success(checked ? '已开启只看不改模式' : `已恢复「${permissionTierLabel(nextMode)}」模式`);
                } catch (err) {
                  console.error('[AgentSecuritySettings] 切换只读模式失败:', err);
                  message.error('切换失败，请稍后再试');
                }
              }}
            />
          </div>
        </div>
      </Card>

      {/* 工作区目录（T-346）：独立设置项，任何权限档下都在。
          D-26：读可以跨项目，写只限这个目录；这是文件写入的唯一落点。 */}
      <Card
        size="small"
        title={
          <Space>
            <FolderOpenOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>{WORKSPACE_ROOT_TITLE}</span>
          </Space>
        }
        loading={loadingPolicy && !tierMeta}
        style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
      >
        {/* 与设置页「通用」里那一节是**同一个组件、同一份数据源**（T-362）：
            这里保留是因为权限语境下要连着作品范围一起看；路径展示与操作不再有第二份实现。 */}
        <WorkspaceRootSection tier={tier} showNovel />
      </Card>

      {/* 场景权限切换：全局 / 孵化 / 创作 */}
      <Card
        size="small"
        title={
          <Space>
            <SafetyCertificateOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>AI 场景权限</span>
          </Space>
        }
        loading={loadingPolicy && !tierMeta}
        style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
      >
        <Radio.Group
          value={tier}
          onChange={(e) => setTier(e.target.value as AgentTier)}
          optionType="button"
          buttonStyle="solid"
          disabled={savingPolicy}
          options={TIER_TABS.map((item) => ({ label: item.label, value: item.key }))}
        />
        <Paragraph type="secondary" style={{ fontSize: 12, margin: '10px 0 0 0' }}>
          {TIER_TABS.find((item) => item.key === tier)?.hint}
        </Paragraph>
        <div style={{ marginTop: 12 }}>
          <Text style={{ fontSize: 12, marginRight: 8 }}>快速预设：</Text>
          <Space wrap size={8}>
            {PRESET_ORDER.map((presetKey) => (
              <Button
                key={presetKey}
                size="small"
                loading={savingPolicy}
                disabled={!tierMeta || loadingPolicy}
                onClick={() => { void handleApplyPreset(presetKey); }}
              >
                {tierMeta?.presetLabels?.[presetKey] || presetKey}
              </Button>
            ))}
          </Space>
        </div>
      </Card>

      {/* 核心防护模式切换 */}
      <Card
        size="small"
        title={
          <Space>
            <LockOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>AI 修改确认方式</span>
          </Space>
        }
        loading={loadingPolicy}
        style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
      >
        <Radio.Group
          value={policy.mutationGateMode}
          onChange={(e) => handleUpdatePolicy({ mutationGateMode: e.target.value })}
          disabled={savingPolicy}
          style={{ width: '100%' }}
        >
          <Row gutter={[16, 16]}>
            <Col xs={24} md={6}>
              <Card
                hoverable
                size="small"
                onClick={() => handleUpdatePolicy({ mutationGateMode: 'read_only' })}
                style={{
                  height: '100%',
                  borderColor: policy.mutationGateMode === 'read_only' ? 'var(--ds-error-500)' : undefined,
                  background: policy.mutationGateMode === 'read_only' ? 'var(--ds-error-bg)' : undefined,
                }}
              >
                <Radio value="read_only">
                  <Text strong style={{ color: 'var(--ds-error-500)' }}>只读模式</Text>
                </Radio>
                <Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
                  仅允许 AI 查询和检索内容，禁止修改作品数据与本地文件。
                </Paragraph>
              </Card>
            </Col>

            <Col xs={24} md={6}>
              <Card
                hoverable
                size="small"
                onClick={() => handleUpdatePolicy({ mutationGateMode: 'always_ask' })}
                style={{
                  height: '100%',
                  borderColor: policy.mutationGateMode === 'always_ask' ? 'var(--ds-accent)' : undefined,
                  background: policy.mutationGateMode === 'always_ask' ? 'var(--ds-primary-bg)' : undefined,
                }}
              >
                <Radio value="always_ask">
                  <Text strong>修改前确认（推荐）</Text>
                </Radio>
                <Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
                  AI 修改角色、大纲、章节或文件前，会先弹出确认，经你同意后再执行。
                </Paragraph>
              </Card>
            </Col>

            <Col xs={24} md={6}>
              <Card
                hoverable
                size="small"
                onClick={() => handleUpdatePolicy({ mutationGateMode: 'auto' })}
                style={{
                  height: '100%',
                  borderColor: policy.mutationGateMode === 'auto' ? 'var(--ds-success-500)' : undefined,
                  background: policy.mutationGateMode === 'auto' ? 'var(--ds-success-bg)' : undefined,
                }}
              >
                <Radio value="auto">
                  <Text strong style={{ color: 'var(--ds-success-600)' }}>自动执行</Text>
                </Radio>
                <Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
                  工作区内的常规写作与整理操作自动完成；删除文件和系统命令仍需你确认。
                </Paragraph>
              </Card>
            </Col>

            <Col xs={24} md={6}>
              <Card
                hoverable
                size="small"
                onClick={() => handleUpdatePolicy({ mutationGateMode: 'autonomous_whitelist' })}
                style={{
                  height: '100%',
                  borderColor: policy.mutationGateMode === 'autonomous_whitelist' ? 'var(--ds-warning-500)' : undefined,
                  background: policy.mutationGateMode === 'autonomous_whitelist' ? 'var(--ds-warning-bg)' : undefined,
                }}
              >
                <Radio value="autonomous_whitelist">
                  <Text strong>指定工具自动执行</Text>
                </Radio>
                <Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
                  仅允许下方勾选的工具自动执行，其余修改和删除操作仍需你确认。
                </Paragraph>
              </Card>
            </Col>
          </Row>
        </Radio.Group>

        {policy.mutationGateMode === 'autonomous_whitelist' && (
          <div
            style={{
              marginTop: 16,
              padding: '12px 16px',
              background: 'var(--ds-warning-bg)',
              borderRadius: 6,
              border: '1px dashed var(--ds-warning-500)',
            }}
          >
            <div style={{ marginBottom: 8 }}>
              <Text strong style={{ color: 'var(--ds-warning-600)' }}>
                允许自动执行的工具
              </Text>
              <Paragraph type="secondary" style={{ fontSize: 12, margin: '4px 0 8px 0' }}>
                勾选的工具在关闭「任务执行遇修改时暂停」后可直接执行；开启该项时仍会先暂停等待确认。
              </Paragraph>
            </div>
            <Select
              mode="multiple"
              allowClear
              style={{ width: '100%' }}
              placeholder={
                matrixUnavailable
                  ? '工具清单暂不可用，请稍后再试'
                  : '选择允许自动执行的写入工具...'
              }
              value={policy.autonomousWhitelist || []}
              onChange={(vals: string[]) => handleUpdatePolicy({ autonomousWhitelist: vals })}
              disabled={savingPolicy || matrixUnavailable}
              options={toolsMatrix
                .filter((t) => t.level === 'WRITE' && isToolAllowed(t.name))
                .map((t) => ({
                  label: t.name + '（' + t.category + ' - ' + t.description + '）',
                  value: t.name,
                }))}
            />
          </div>
        )}

        <Divider style={{ margin: '16px 0' }} />

        {/* 细项安全开关 */}
        <Row gutter={[24, 16]}>
          <Col xs={24} sm={12} md={8}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
              <div>
                <Text style={{ display: 'block', fontWeight: 500 }}>任务执行遇修改时暂停</Text>
                <Text type="secondary" style={{ fontSize: 11 }}>多步任务遇到需要确认的修改时暂停等待</Text>
              </div>
              <Switch
                checked={policy.planApprovalEnforced}
                onChange={(checked) => handleUpdatePolicy({ planApprovalEnforced: checked })}
                disabled={savingPolicy}
              />
            </div>
          </Col>

          <Col xs={24} sm={12} md={8}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
              <div>
                <Text style={{ display: 'block', fontWeight: 500 }}>记录操作日志</Text>
                <Text type="secondary" style={{ fontSize: 11 }}>记录 AI 调用工具的结果，便于排查问题</Text>
              </div>
              <Switch
                checked={policy.auditLoggingEnabled}
                onChange={(checked) => handleUpdatePolicy({ auditLoggingEnabled: checked })}
                disabled={savingPolicy}
              />
            </div>
          </Col>

          {isToolAllowed('terminal') && (
            <Col xs={24} sm={12} md={8}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                <div>
                  <Text style={{ display: 'block', fontWeight: 500 }}>允许执行系统命令</Text>
                  <Text type="secondary" style={{ fontSize: 11 }}>开启后允许 AI 运行本地脚本或终端命令（默认关闭）</Text>
                </div>
                <Switch
                  checked={policy.allowTerminal}
                  onChange={(checked) => handleUpdatePolicy({ allowTerminal: checked })}
                  disabled={savingPolicy || loadingPolicy}
                />
              </div>
            </Col>
          )}
        </Row>

        {CAPABILITY_META.some((cap) => isCapabilityAllowed(cap.key)) && (
          <>
            <Divider style={{ margin: '16px 0' }} />
            <div style={{ marginBottom: 10 }}>
              <Text strong style={{ fontSize: 13 }}>外部操控权限</Text>
              <Text type="secondary" style={{ fontSize: 11, marginLeft: 8 }}>
                开启后 AI 执行外部操作前仍会逐次弹窗请你确认
              </Text>
            </div>
            <Row gutter={[24, 16]}>
              {CAPABILITY_META.filter((cap) => isCapabilityAllowed(cap.key)).map((cap) => (
                <Col xs={24} sm={12} md={8} key={cap.key}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                    <div>
                      <Text style={{ display: 'block', fontWeight: 500 }}>{cap.label}</Text>
                      <Text type="secondary" style={{ fontSize: 11 }}>{cap.desc}</Text>
                    </div>
                    <Switch
                      checked={Boolean(policy.capabilities?.[cap.key])}
                      onChange={(checked) =>
                        handleUpdatePolicy({ capabilities: { ...(policy.capabilities || {}), [cap.key]: checked } })
                      }
                      disabled={savingPolicy || loadingPolicy}
                    />
                  </div>
                </Col>
              ))}
            </Row>
          </>
        )}
      </Card>

      {/* 低频诊断信息：默认折叠，避免干扰日常使用 */}
      <Collapse
        ghost
        style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)', borderRadius: 8 }}
        items={[
          {
            key: 'advanced',
            label: (
              <Space>
                <HistoryOutlined style={{ color: 'var(--ds-accent)' }} />
                <Text strong style={{ fontSize: 13 }}>高级：操作统计、变更记录与工具明细</Text>
                {!matrixUnavailable && (
                  <Tag color="blue">{toolsMatrix.length} 项工具</Tag>
                )}
              </Space>
            ),
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                {/* 操作统计 */}
                <Card
                  size="small"
                  title={
                    <Space>
                      <HistoryOutlined style={{ color: 'var(--ds-accent)' }} />
                      <span>工具调用统计</span>
                    </Space>
                  }
                  extra={
                    <Space>
                      <Button
                        size="small"
                        icon={<ReloadOutlined />}
                        onClick={fetchStats}
                        loading={loadingStats}
                      >
                        刷新
                      </Button>
                      <Popconfirm
                        title="确定要清空全部操作日志吗？"
                        description="清空后历史记录不可恢复，不会影响作品数据。"
                        onConfirm={handleClearAudit}
                        okText="清空"
                        cancelText="取消"
                      >
                        <Button
                          size="small"
                          danger
                          icon={<DeleteOutlined />}
                          loading={clearingAudit}
                        >
                          清空日志
                        </Button>
                      </Popconfirm>
                    </Space>
                  }
                  style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
                >
                  {statsUnavailable ? (
                    <Alert
                      type="warning"
                      showIcon
                      description="操作统计暂不可用，请稍后再试。"
                    />
                  ) : (
                    <Row gutter={[16, 16]}>
                      <Col xs={12} sm={6}>
                        <Statistic title="累计调用" value={auditStats.total} prefix={<ThunderboltOutlined />} />
                      </Col>
                      <Col xs={12} sm={6}>
                        <Statistic
                          title="执行成功"
                          value={auditStats.successCount}
                          valueStyle={{ color: 'var(--ds-success-500)' }}
                          prefix={<CheckCircleOutlined />}
                        />
                      </Col>
                      <Col xs={12} sm={6}>
                        <Statistic
                          title="拦截 / 失败"
                          value={auditStats.failCount}
                          valueStyle={{ color: auditStats.failCount > 0 ? 'var(--ds-error-500)' : 'inherit' }}
                          prefix={<StopOutlined />}
                        />
                      </Col>
                      <Col xs={12} sm={6}>
                        <Statistic
                          title="最近调用"
                          value={auditStats.lastCall === '-' ? '暂无记录' : auditStats.lastCall.slice(0, 19).replace('T', ' ')}
                          valueStyle={{ fontSize: 14 }}
                          prefix={<HistoryOutlined />}
                        />
                      </Col>
                    </Row>
                  )}
                </Card>

                {/* 策略变更记录 */}
                <Card
                  size="small"
                  title={
                    <Space>
                      <HistoryOutlined style={{ color: 'var(--ds-accent)' }} />
                      <span>策略变更记录</span>
                      <Tag color="processing">{auditEntries.length} 条</Tag>
                    </Space>
                  }
                  extra={
                    <Space>
                      <Select
                        size="small"
                        style={{ width: 120 }}
                        value={auditTier}
                        onChange={(value) => setAuditTier(value as AgentTier | 'all')}
                        options={[
                          { label: '全部场景', value: 'all' },
                          ...TIER_TABS.map((item) => ({ label: item.label, value: item.key })),
                        ]}
                      />
                      <Button
                        size="small"
                        icon={<ReloadOutlined />}
                        loading={loadingAudit}
                        onClick={() => { void fetchAudit(auditTier); }}
                      >
                        刷新
                      </Button>
                    </Space>
                  }
                  style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
                >
                  <Table
                    dataSource={auditEntries}
                    rowKey={(record: PolicyAuditEntry) => record.when + '-' + record.who + '-' + record.tier}
                    size="small"
                    loading={loadingAudit}
                    pagination={{ pageSize: 5, hideOnSinglePage: true }}
                    locale={{ emptyText: '暂无变更记录' }}
                    columns={[
                      { title: '时间', dataIndex: 'when', key: 'when', width: 170 },
                      { title: '操作者', dataIndex: 'who', key: 'who', width: 140 },
                      {
                        title: '场景',
                        dataIndex: 'tier',
                        key: 'tier',
                        width: 110,
                        render: (value: string, record: PolicyAuditEntry) => (
                          <Tag color={value === 'global' ? 'red' : 'blue'}>{record.tier_label || value}</Tag>
                        ),
                      },
                      {
                        title: '变更内容',
                        key: 'changes',
                        render: (_: unknown, record: PolicyAuditEntry) => (
                          <Space direction="vertical" size={2}>
                            {(record.changes || []).map((change, index) => (
                              <Text key={record.when + '-' + change.field + '-' + String(index)} style={{ fontSize: 12 }}>
                                <Text code>{change.field}</Text>：{formatAuditValue(change.from)} → {formatAuditValue(change.to)}
                              </Text>
                            ))}
                          </Space>
                        ),
                      },
                    ]}
                  />
                </Card>

                {/* 工具权限明细 */}
                <Card
                  size="small"
                  title={
                    <Space>
                      <Icon name="layers" size={14} />
                      <span>可用工具权限明细</span>
                      {!matrixUnavailable && (
                        <Tag color="blue">共 {toolsMatrix.length} 项</Tag>
                      )}
                    </Space>
                  }
                  extra={
                    <Space>
                      <Input
                        placeholder="搜索工具名或说明..."
                        prefix={<SearchOutlined />}
                        value={matrixSearch}
                        onChange={e => setMatrixSearch(e.target.value)}
                        allowClear
                        style={{ width: 180 }}
                        size="small"
                      />
                      <Select
                        value={matrixCategory}
                        onChange={val => setMatrixCategory(val)}
                        size="small"
                        style={{ width: 130 }}
                        options={[
                          { label: '全部分类', value: 'all' },
                          ...Array.from(new Set(toolsMatrix.map(t => t.category).filter(Boolean))).map(cat => ({
                            label: cat,
                            value: cat,
                          })),
                        ]}
                      />
                      <Button
                        size="small"
                        icon={<ReloadOutlined />}
                        onClick={fetchToolsMatrix}
                        loading={loadingMatrix}
                      >
                        刷新
                      </Button>
                    </Space>
                  }
                  style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
                >
                  {matrixUnavailable ? (
                    <Alert
                      type="warning"
                      showIcon
                      description="工具清单加载失败，请重试。"
                      action={
                        <Button
                          size="small"
                          icon={<ReloadOutlined />}
                          onClick={fetchToolsMatrix}
                          loading={loadingMatrix}
                        >
                          重试
                        </Button>
                      }
                    />
                  ) : (
                    <Table
                      onRow={(record: ToolDefinition) => ({
                        style: isToolAllowed(record.name) ? undefined : { opacity: 0.55 },
                      })}
                      dataSource={toolsMatrix.filter(t => {
                        const matchSearch = !matrixSearch || t.name.toLowerCase().includes(matrixSearch.toLowerCase()) || t.description.toLowerCase().includes(matrixSearch.toLowerCase());
                        const matchCategory = matrixCategory === 'all' || t.category === matrixCategory;
                        return matchSearch && matchCategory;
                      })}
                      columns={columns}
                      rowKey="name"
                      size="small"
                      loading={loadingMatrix}
                      pagination={{ pageSize: 10, showSizeChanger: true }}
                      style={{ fontSize: 12 }}
                    />
                  )}
                </Card>
              </div>
            ),
          },
        ]}
      />
    </div>
  );
};
export default AgentSecuritySettings;
