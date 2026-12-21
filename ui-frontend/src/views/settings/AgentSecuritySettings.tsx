import React, { useState, useEffect, useCallback } from 'react';
import { App, Button, Card, Popconfirm, Radio, Space, Switch, Tag, Typography } from 'antd';
import { LockOutlined } from '@ant-design/icons';
import client from '../../api/client';
import { WorkspaceRootSection } from '../../components/settings/WorkspaceRootSection';
import { AssistantModeSettings, RagSwitchSettings } from './AssistantModeSettings';
import {
  PERMISSION_PICKER_ORDER,
  PERMISSION_TIER_DESCRIPTIONS,
  PERMISSION_TIER_LABELS,
  normalizePermissionTier,
  permissionTierLabel,
  type PermissionTier,
} from '../../design-system/copy/plainCopy';

const { Text } = Typography;

/**
 * 助手与权限（2026-12-19 瘦身）：权限只有一套，不分全局/孵化/创作场景。
 * 日常只管三件事：放手程度（直接干 / 先问我，与对话面板同源）、只看不改、
 * 永久允许的工具（可撤销）。其余（助手模式、作品范围、外部操控开关）
 * 收进「高级权限」折叠区。审计/统计/工具明细不在本页展示（后端仍记录）。
 */

interface AgentPolicy {
  mutationGateMode: string;
  planApprovalEnforced: boolean;
  auditLoggingEnabled: boolean;
  allowTerminal: boolean;
  autonomousWhitelist: string[];
  capabilities: Record<string, boolean>;
  accessMode: PermissionTier;
}

const CAPABILITY_META: Array<{ key: string; label: string; desc: string }> = [
  { key: 'computer_use', label: '调用电脑软件', desc: '截屏、切换桌面窗口并受控执行键鼠操作' },
  { key: 'browser_control', label: '控制浏览器', desc: '驱动内置或系统浏览器打开网页、点击与填写表单' },
  { key: 'app_launch', label: '启动第三方软件', desc: '列举当前运行应用或启动本机已安装软件' },
];

const PREV_MODE_KEY = 'libai_prev_non_readonly_mode';

export const AgentSecuritySettings: React.FC = () => {
  const { message } = App.useApp();
  const [policy, setPolicy] = useState<AgentPolicy>({
    mutationGateMode: 'always_ask',
    planApprovalEnforced: true,
    auditLoggingEnabled: true,
    allowTerminal: false,
    autonomousWhitelist: [],
    capabilities: { computer_use: false, browser_control: false, app_launch: false },
    accessMode: 'full',
  });
  // 放手程度与永久允许清单的真源：/settings/ai-write-permission（与对话面板同一端点）
  // null = 还没读到真值，绝不先假装「直接干」
  const [globalMode, setGlobalMode] = useState<PermissionTier | null>(null);
  const [modeLoadFailed, setModeLoadFailed] = useState(false);
  const [allowedTools, setAllowedTools] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [revoking, setRevoking] = useState('');

  const fetchPolicy = useCallback(async () => {
    try {
      const res: any = await client.get('/settings/agent-policy');
      const data = res?.data?.data ?? res?.data ?? res ?? {};
      const rawCaps = data.capabilities && typeof data.capabilities === 'object' ? data.capabilities : {};
      const capabilities: Record<string, boolean> = {};
      for (const cap of CAPABILITY_META) capabilities[cap.key] = Boolean(rawCaps[cap.key]);
      setPolicy({
        mutationGateMode: data.mutation_gate_mode || 'always_ask',
        planApprovalEnforced: data.plan_approval_enforced ?? true,
        auditLoggingEnabled: data.audit_logging_enabled ?? true,
        allowTerminal: Boolean(data.allow_terminal ?? false),
        autonomousWhitelist: Array.isArray(data.autonomous_whitelist) ? data.autonomous_whitelist : [],
        capabilities,
        accessMode: normalizePermissionTier(String(data.access_mode ?? 'full')),
      });
    } catch {
      message.error('读取权限设置失败，请稍后再试');
    }
  }, [message]);

  const fetchWritePermission = useCallback(async () => {
    try {
      const res: any = await client.get('/settings/ai-write-permission');
      const data = res?.data?.data ?? res?.data ?? res ?? {};
      const raw = String(data.mode ?? data.access_mode ?? '');
      if (!raw) { setModeLoadFailed(true); return; }
      setModeLoadFailed(false);
      setGlobalMode(normalizePermissionTier(raw));
      setAllowedTools(Array.isArray(data.allowed_tools) ? data.allowed_tools.map(String) : []);
    } catch {
      setModeLoadFailed(true);
    }
  }, []);

  useEffect(() => {
    void fetchPolicy();
    void fetchWritePermission();
    const onChanged = () => {
      void fetchWritePermission();
      void fetchPolicy();
    };
    window.addEventListener('agent-permission-changed', onChanged);
    return () => window.removeEventListener('agent-permission-changed', onChanged);
  }, [fetchPolicy, fetchWritePermission]);

  /** 切放手程度 / 只看不改：与对话面板同一端点，变更记录由后端记账。 */
  const switchMode = useCallback(async (nextMode: PermissionTier, successText?: string) => {
    setSaving(true);
    try {
      const res: any = await client.post('/settings/ai-write-permission', { mode: nextMode });
      const payload = res?.data?.data ?? res?.data ?? res;
      // 后端失败时回 success:false（HTTP 仍 200）：不查就报「已切换」是假成功
      if (res?.success === false || payload?.success === false || (payload?.mode && payload.mode !== nextMode)) {
        message.error(res?.message || payload?.message || '切换失败，后台没有确认新档位');
        return;
      }
      setGlobalMode((payload?.mode as PermissionTier) || nextMode);
      window.dispatchEvent(new CustomEvent('agent-permission-changed', { detail: { mode: nextMode } }));
      message.success(successText || `已切换：${permissionTierLabel(nextMode)}`);
    } catch {
      message.error('切换失败，请稍后再试');
    } finally {
      setSaving(false);
    }
  }, [message]);

  const handleReadonlyToggle = async (checked: boolean) => {
    if (checked) {
      if (globalMode && globalMode !== 'read_only') {
        try { localStorage.setItem(PREV_MODE_KEY, globalMode); } catch { /* ignore */ }
      }
      await switchMode('read_only', '已开启只看不改');
      return;
    }
    let restored: PermissionTier = 'workspace_write';
    try {
      const saved = localStorage.getItem(PREV_MODE_KEY);
      if (saved === 'full' || saved === 'workspace_write' || saved === 'auto') restored = saved;
    } catch { /* ignore */ }
    await switchMode(restored, `已恢复「${permissionTierLabel(restored)}」`);
  };

  const handleRevokeTool = async (tool: string) => {
    setRevoking(tool);
    try {
      const res: any = await client.post('/settings/ai-write-permission/revoke-tool', { tool });
      const data = res?.data?.data ?? res?.data ?? {};
      if (res?.success === false || data?.success === false) {
        message.error(res?.message || data?.message || '撤销失败，后台没有确认');
        return;
      }
      if (Array.isArray(data.allowed_tools)) setAllowedTools(data.allowed_tools.map(String));
      else setAllowedTools((prev) => prev.filter((t) => t !== tool));
      message.success(data.revoked === '' ? `「${tool}」本来就不在永久允许名单里` : `已撤销「${tool}」的永久允许`);
    } catch {
      message.error('撤销失败，请稍后再试');
    } finally {
      setRevoking('');
    }
  };

  /** 高级区开关（外部操控 / 记录只读调用）：统一策略行落库。 */
  const handleUpdatePolicy = async (patch: Partial<AgentPolicy>) => {
    const merged = { ...policy, ...patch };
    setSaving(true);
    try {
      const res: any = await client.post(
        '/settings/agent-policy',
        {
          mutation_gate_mode: merged.mutationGateMode,
          plan_approval_enforced: merged.planApprovalEnforced,
          audit_logging_enabled: merged.auditLoggingEnabled,
          allow_terminal: merged.allowTerminal,
          autonomous_whitelist: merged.autonomousWhitelist,
          capabilities: merged.capabilities,
          access_mode: globalMode ?? policy.accessMode,
        },
        { headers: { 'X-Silent-Error': '1' } },
      );
      const payload = res?.data ?? res;
      if (payload && payload.success !== false) {
        setPolicy(merged);
        message.success('已保存，立即生效');
      } else {
        message.error(payload?.message || '保存失败');
      }
    } catch {
      message.error('保存失败，请稍后再试');
    } finally {
      setSaving(false);
    }
  };

  const rowStyle: React.CSSProperties = {
    display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 24,
  };
  const dividerStyle: React.CSSProperties = {
    borderTop: '1px solid var(--ds-border)', paddingTop: 14, marginTop: 14,
  };
  const sectionTitle: React.CSSProperties = {
    fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 8,
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <Card
        size="small"
        title={
          <Space>
            <LockOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>放手程度</span>
          </Space>
        }
        style={{ background: 'var(--ds-surface)', border: '1px solid var(--ds-border)' }}
      >
        <div style={rowStyle}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13, fontWeight: 500 }}>AI 干活前问不问你</div>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {globalMode
                ? `${PERMISSION_TIER_DESCRIPTIONS[globalMode]}（与对话面板顶部同一开关）`
                : modeLoadFailed
                  ? '没读到当前放手程度，点选任意一档即可重新设定（与对话面板顶部同一开关）'
                  : '正在读取当前放手程度…（与对话面板顶部同一开关）'}
            </Text>
          </div>
          <Radio.Group
            data-testid="permission-mode-switch"
            value={globalMode ?? undefined}
            onChange={(e) => { void switchMode(e.target.value as PermissionTier); }}
            optionType="button"
            buttonStyle="solid"
            disabled={saving}
            options={(globalMode && !PERMISSION_PICKER_ORDER.includes(globalMode)
              ? [globalMode, ...PERMISSION_PICKER_ORDER]
              : PERMISSION_PICKER_ORDER).map((key) => ({
              label: PERMISSION_PICKER_ORDER.includes(key)
                ? PERMISSION_TIER_LABELS[key]
                : `${PERMISSION_TIER_LABELS[key]}（当前）`,
              value: key,
            }))}
          />
        </div>

        <div style={{ ...rowStyle, ...dividerStyle }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13, fontWeight: 500 }}>只看不改</div>
            <Text type="secondary" style={{ fontSize: 12 }}>
              开启后 AI 只能查看与检索，不改动任何文件或设定。
            </Text>
          </div>
          <Switch
            data-testid="permission-readonly-switch"
            checked={globalMode === 'read_only'}
            disabled={saving}
            onChange={(checked) => { void handleReadonlyToggle(checked); }}
          />
        </div>

        <div style={dividerStyle}>
          <div style={{ fontSize: 13, fontWeight: 500, marginBottom: 4 }}>永久允许的工具</div>
          {allowedTools.length === 0 ? (
            <Text type="secondary" style={{ fontSize: 12 }}>
              暂无。在对话确认里选「永久允许」后会出现在这里，可随时撤销。
            </Text>
          ) : (
            <Space wrap size={8}>
              {allowedTools.map((tool) => (
                <Tag key={tool} style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '2px 8px' }}>
                  <Text code style={{ fontSize: 12 }}>{tool}</Text>
                  <Popconfirm
                    title={`撤销「${tool}」的永久允许？`}
                    description="撤销后该工具每次执行前都会重新确认。"
                    okText="撤销"
                    cancelText="取消"
                    onConfirm={() => { void handleRevokeTool(tool); }}
                  >
                    <Button
                      type="link"
                      size="small"
                      danger
                      loading={revoking === tool}
                      data-testid={`revoke-allowed-tool-${tool}`}
                      style={{ padding: 0, height: 'auto', fontSize: 12 }}
                    >
                      撤销
                    </Button>
                  </Popconfirm>
                </Tag>
              ))}
            </Space>
          )}
        </div>
      </Card>

      <Card size="small" style={{ marginTop: 16 }}>
        <RagSwitchSettings />
      </Card>

      <details
        style={{
          background: 'var(--ds-surface)', border: '1px solid var(--ds-border)',
          borderRadius: 8, padding: '12px 16px',
        }}
      >
        <summary style={{ fontSize: 13, fontWeight: 600, cursor: 'pointer', color: 'var(--ds-text-primary)' }}>
          高级权限
        </summary>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20, marginTop: 16 }}>
          <div>
            <div style={sectionTitle}>助手模式</div>
            <AssistantModeSettings />
          </div>

          <div>
            <WorkspaceRootSection showNovel hideRoot />
          </div>

          <div>
            <div style={sectionTitle}>外部操控权限</div>
            <Text type="secondary" style={{ display: 'block', fontSize: 12, marginBottom: 10 }}>
              默认关闭。对话中 AI 需要时会在确认卡里问你：临时允许（仅本次会话）或总是允许（开启这里的开关）。
              手动关掉开关 = 撤销总是允许，下次使用会重新弹卡确认。
            </Text>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {CAPABILITY_META.map((cap) => (
                <div key={cap.key} style={rowStyle}>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: 13, fontWeight: 500 }}>{cap.label}</div>
                    <Text type="secondary" style={{ fontSize: 12 }}>{cap.desc}</Text>
                  </div>
                  <Switch
                    data-testid={`capability-switch-${cap.key}`}
                    checked={Boolean(policy.capabilities[cap.key])}
                    disabled={saving}
                    onChange={(checked) => {
                      void handleUpdatePolicy({
                        capabilities: { ...policy.capabilities, [cap.key]: checked },
                      });
                    }}
                  />
                </div>
              ))}
            </div>
          </div>

          <div style={rowStyle}>
            <div style={{ minWidth: 0 }}>
              <div style={{ fontSize: 13, fontWeight: 500 }}>记录成功的只读调用</div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                关闭后仍记录写入、失败与确认工单等安全审计。
              </Text>
            </div>
            <Switch
              checked={policy.auditLoggingEnabled}
              disabled={saving}
              onChange={(checked) => { void handleUpdatePolicy({ auditLoggingEnabled: checked }); }}
            />
          </div>
        </div>
      </details>
    </div>
  );
};

export default AgentSecuritySettings;
