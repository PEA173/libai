import React, { useEffect, useState, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { usePageCapability } from '../../hooks/usePageCapability';
import { Card, Button, Space, Tag, Spin, Typography, App, Alert, Empty, Divider, Row, Col, Statistic } from 'antd';
import {
  ReloadOutlined, ClearOutlined, CheckCircleOutlined, WarningOutlined,
  CloseCircleOutlined, ToolOutlined, ThunderboltOutlined, MedicineBoxOutlined,
  FolderOpenOutlined, RadarChartOutlined, QuestionCircleOutlined, CloudUploadOutlined,
} from '@ant-design/icons';
import client from '@/api/client';
import { healthApi, type HealthIssue, type HealthCheckRecord, type DiagnoseResult } from '@/api/health';
import { StatusProbesCard } from './StatusProbesCard';
import { MaintenanceToolsCard } from './MaintenanceToolsCard';

const { Text, Paragraph } = Typography;

/** 前端运行时轻量自检（本地存储读写 + 在线状态） */
function runClientRuntimeChecks(): { checks: HealthCheckRecord[]; issues: HealthIssue[] } {
  const checks: HealthCheckRecord[] = [];
  const issues: HealthIssue[] = [];
  const t0 = performance.now();

  let storageOk = true;
  let storageErr = '';
  try {
    const k = '__libai_health_probe__';
    window.localStorage.setItem(k, '1');
    const v = window.localStorage.getItem(k);
    window.localStorage.removeItem(k);
    if (v !== '1') {
      storageOk = false;
      storageErr = '读回值不一致';
    }
  } catch {
    storageOk = false;
    storageErr = '本地偏好存储当前不可写入';
  }

  checks.push({
    id: 'client_local_storage',
    title: '界面偏好存储',
    layer: 'CLIENT',
    status: storageOk ? 'ok' : 'warning',
    elapsed_ms: Math.max(1, Math.round(performance.now() - t0)),
    summary: storageOk ? '界面配置读写正常' : '界面本地存储不可写',
  });

  if (!storageOk) {
    issues.push({
      id: 'client_storage_unwritable',
      level: 'warning',
      layer: 'CLIENT',
      tier: 'L3',
      title: '界面本地偏好存储不可写',
      detail: '软件无法写入界面主题、布局等本地偏好缓存。',
      cause: '本地存储配额已满或受到运行环境限制。',
      impact: '重启软件后主题或面板布局可能无法记住。',
      evidence: storageErr,
      fixable: false,
      fix_action: null,
      needs_input: false,
      goto: null,
      guide: '建议重启软件或清理应用缓存后再试。',
    });
  }

  return { checks, issues };
}

/** 单条问题卡片 */
const IssueCard: React.FC<{
  issue: HealthIssue;
  repairing: boolean;
  onRepair: (issue: HealthIssue) => void;
  onGoto: (path: string) => void;
}> = ({ issue, repairing, onRepair, onGoto }) => {
  const isError = issue.level === 'error';
  const isIncomplete = issue.level === 'incomplete';
  const icon = isError ? (
    <CloseCircleOutlined style={{ color: 'var(--ds-error-600)', fontSize: 20 }} />
  ) : isIncomplete ? (
    <QuestionCircleOutlined style={{ color: 'var(--ds-text-secondary)', fontSize: 20 }} />
  ) : (
    <WarningOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 20 }} />
  );

  const levelLabel = isError ? '需要处理' : isIncomplete ? '这次没查完' : '需要注意';
  const levelColor = isError ? 'red' : isIncomplete ? 'default' : 'orange';
  const tierLabel = issue.tier === 'L1' ? '可安全修复' : issue.tier === 'L2' ? '需确认后果' : '';

  return (
    <div
      style={{
        display: 'flex',
        gap: 12,
        padding: '14px 16px',
        borderRadius: 'var(--ds-radius-control)',
        border: isError
          ? '1px solid var(--ds-error-border)'
          : isIncomplete
            ? '1px solid var(--ds-border)'
            : '1px solid var(--ds-warning-border)',
        background: isError
          ? 'var(--ds-error-bg)'
          : isIncomplete
            ? 'var(--ds-surface-hover)'
            : 'var(--ds-warning-bg)',
        marginBottom: 12,
      }}
    >
      <div style={{ paddingTop: 2 }}>{icon}</div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
          <Text strong style={{ fontSize: 15, color: isError ? 'var(--ds-error-600)' : 'var(--ds-text-primary)' }}>
            {issue.title}
          </Text>
          <Tag color={levelColor} style={{ marginInlineEnd: 0 }}>
            {levelLabel}
          </Tag>
          {tierLabel && (
            <Tag color={issue.tier === 'L1' ? 'blue' : 'gold'} style={{ marginInlineEnd: 0 }}>
              {tierLabel}
            </Tag>
          )}
        </div>
        <Paragraph style={{ margin: '2px 0', color: 'var(--ds-text-primary)', fontSize: 13 }}>
          {issue.detail}
        </Paragraph>
        <Paragraph style={{ margin: '2px 0', fontSize: 12 }}>
          <Text type="secondary" style={{ fontWeight: 500 }}>原因：</Text>
          {issue.cause}
        </Paragraph>
        {issue.impact && (
          <Paragraph style={{ margin: '2px 0', fontSize: 12 }}>
            <Text type="secondary" style={{ fontWeight: 500 }}>影响：</Text>
            {issue.impact}
          </Paragraph>
        )}
        {issue.evidence && (
          <Paragraph style={{ margin: '2px 0', fontSize: 11.5 }} type="secondary">
            核验详情：{issue.evidence}
          </Paragraph>
        )}
        {issue.guide && (
          <Alert
            type="info"
            showIcon
            style={{ marginTop: 8, fontSize: 12 }}
            description={<span style={{ fontSize: 12 }}>{issue.guide}</span>}
          />
        )}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
        {issue.fixable && issue.fix_action ? (
          <Button
            type="primary"
            danger={isError || issue.tier === 'L2'}
            icon={<ToolOutlined />}
            loading={repairing}
            onClick={() => onRepair(issue)}
          >
            {issue.fix_label || '一键修复'}
          </Button>
        ) : issue.goto && !issue.goto.startsWith('/settings/health') ? (
          <Button
            type="primary"
            icon={<ClearOutlined />}
            onClick={() => onGoto(issue.goto!)}
          >
            去处理
          </Button>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>在本页按上方说明手动处理</Text>
        )}
      </div>
    </div>
  );
};

export const HealthDiagnostic: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  const navigate = useNavigate();
  const { message: msg, modal } = App.useApp();

  const [loading, setLoading] = useState(true);
  const [scanMode, setScanMode] = useState<'fast' | 'deep'>('fast');
  const [diagFailed, setDiagFailed] = useState(false);
  const [showCheckDetails, setShowCheckDetails] = useState(false);
  const [result, setResult] = useState<DiagnoseResult | null>(null);
  const [repairingId, setRepairingId] = useState<string | null>(null);
  const [logInfo, setLogInfo] = useState<{ dir: string; files: Record<string, { path: string; exists: boolean }> } | null>(null);
  const [backingUp, setBackingUp] = useState(false);
  const [backupResult, setBackupResult] = useState<{ size_mb: number; verified: boolean } | null>(null);

  usePageCapability('/settings/health', 'HealthDiagnostic', 'settings', [
    { id: 'health.diagnose', description: '运行系统健康诊断', type: 'query', permission: 'auto' },
    { id: 'health.repair', description: '一键修复系统健康问题', type: 'mutation', permission: 'confirm' },
  ], () => [
    { name: 'healthy', type: 'boolean', description: '系统是否完全健康', value: result?.healthy ?? false },
    { name: 'issueCount', type: 'number', description: '发现的问题数', value: result?.issues?.length ?? 0 },
  ]);

  const fetchAll = useCallback(async (mode: 'fast' | 'deep' = 'fast') => {
    setLoading(true);
    setScanMode(mode);
    setDiagFailed(false);
    try {
      const diagRes: any = await healthApi.diagnose(mode);
      if (diagRes?.success) {
        const clientRes = runClientRuntimeChecks();
        const mergedChecks = [...(diagRes.checks ?? []), ...clientRes.checks];
        const mergedIssues = [...(diagRes.issues ?? []), ...clientRes.issues];
        const baseSummary = diagRes.summary ?? { error: 0, warning: 0, ok: 0, incomplete: 0 };
        const clientOk = clientRes.checks.filter((c) => c.status === 'ok').length;
        const clientWarn = clientRes.checks.filter((c) => c.status === 'warning').length;
        const summary = {
          error: baseSummary.error || 0,
          warning: (baseSummary.warning || 0) + clientWarn,
          incomplete: baseSummary.incomplete || 0,
          ok: (baseSummary.ok || 0) + clientOk,
        };
        setResult({
          ...diagRes,
          mode,
          summary,
          checks: mergedChecks,
          issues: mergedIssues,
          // 健康与否以问题条目为准：信息级检查（如未启用本地模型/进程内缓存）不算问题；
          // 但有未完成检查（incomplete）时不能报运行正常
          healthy: mergedIssues.length === 0 && summary.incomplete === 0,
        });
      } else {
        setResult(null);
        setDiagFailed(true);
        msg.warning('本次诊断未完成，请稍后重试');
      }
    } catch {
      setResult(null);
      setDiagFailed(true);
      msg.error('无法连接后台完成诊断，请稍后重试');
    } finally {
      setLoading(false);
    }
  }, [msg]);

  useEffect(() => { void fetchAll('fast'); }, [fetchAll]);

  // 批次 S / P0-1：诊断页打开即读真实日志落点，不编路径。
  useEffect(() => {
    let cancelled = false;
    void client.get('/logs/info').then((res: any) => {
      if (!cancelled && res?.success && res?.data?.dir) {
        setLogInfo({ dir: res.data.dir, files: res.data.files ?? {} });
      }
    }).catch(() => { /* 诊断页不因日志信息不可用而报错 */ });
    return () => { cancelled = true; };
  }, []);

  /** 批次 S / P1-5：一键备份业务库（路径由后端唯一真源定位，结果如实回报） */
  const triggerBackup = async () => {
    setBackingUp(true);
    setBackupResult(null);
    try {
      const res: any = await client.post('/health/backup/trigger', { light: true });
      if (res?.success && res?.data) {
        const ok = Boolean(res.data.verified);
        setBackupResult({ size_mb: Number(res.data.size_mb) || 0, verified: ok });
        if (ok) msg.success(`备份完成（${Number(res.data.size_mb || 0).toFixed(1)} MB），文件已校验`);
        else msg.warning('备份已生成，但校验未通过，建议检查备份文件');
      } else {
        msg.error('备份未完成，请稍后再试');
      }
    } catch {
      msg.error('备份未完成，请稍后再试');
    } finally {
      setBackingUp(false);
    }
  };

  const executeSingleRepair = async (issue: HealthIssue) => {
    const action = issue.fix_action;
    if (!action) return;
    setRepairingId(issue.id);
    try {
      const res: any = await healthApi.repair(action);
      if (res?.success) {
        msg.success(res.message || '修复完成且复查通过');
      } else {
        msg.warning(res?.message || '修复未完全生效，请查看最新状态');
      }
      await fetchAll(scanMode);
    } catch {
      msg.error('修复请求异常，请稍后重试');
    } finally {
      setRepairingId(null);
    }
  };

  const handleRepair = (issue: HealthIssue) => {
    if (issue.tier === 'L2') {
      modal.confirm({
        title: `确认执行「${issue.fix_label || issue.title}」？`,
        content: (
          <div style={{ fontSize: 13 }}>
            <p>该操作会修改核心数据文件，执行前系统会自动尝试保留备份。</p>
            <p style={{ color: 'var(--ds-text-secondary)' }}>影响说明：{issue.impact || issue.detail}</p>
          </div>
        ),
        okText: '确认并执行',
        okButtonProps: { danger: true },
        cancelText: '取消',
        onOk: () => executeSingleRepair(issue),
      });
      return;
    }
    void executeSingleRepair(issue);
  };

  const handleGoto = (path: string) => {
    navigate(path);
  };

  const openLogDir = async () => {
    try {
      const res: any = await client.post('/logs/open-dir');
      if (res?.success) {
        msg.success('已打开日志目录');
      } else {
        msg.error('请稍后再试');
      }
    } catch {
      msg.error('请稍后再试');
    }
  };

  /** 一键安全修复全部：白名单仅批量执行 tier === 'L1' 安全项；遇失败即停并汇总 */
  const repairAllSafe = () => {
    const safeFixable = (result?.issues ?? []).filter(
      (i) => i.fixable && i.fix_action && i.tier === 'L1',
    );
    if (safeFixable.length === 0) {
      msg.info('当前没有可安全自动修复的项目（高风险项请逐条确认）');
      return;
    }
    modal.confirm({
      title: `确认批量执行 ${safeFixable.length} 项安全修复？`,
      content: (
        <div style={{ fontSize: 13 }}>
          <div>将依次执行以下安全修复（改动配置前会自动备份，修完逐项复核）：</div>
          <ul style={{ paddingLeft: 18, marginTop: 8 }}>
            {safeFixable.map((i) => (
              <li key={i.id}>{i.title}（{i.fix_label || '一键修复'}）</li>
            ))}
          </ul>
        </div>
      ),
      okText: '开始安全修复',
      cancelText: '取消',
      onOk: async () => {
        const doneList: string[] = [];
        let failedTitle = '';
        for (const issue of safeFixable) {
          setRepairingId(issue.id);
          try {
            const res: any = await healthApi.repair(issue.fix_action!);
            if (res?.success) {
              doneList.push(issue.title);
            } else {
              failedTitle = `${issue.title}（${res?.message || '复查未通过'}）`;
              break;
            }
          } catch {
            failedTitle = `${issue.title}（请求异常）`;
            break;
          }
        }
        setRepairingId(null);
        if (failedTitle) {
          msg.warning(`已修复 ${doneList.length} 项，在「${failedTitle}」处停止，其余项未继续执行`);
        } else {
          msg.success(`全部 ${doneList.length} 项安全修复已完成并通过复核`);
        }
        await fetchAll(scanMode);
      },
    });
  };

  if (loading && !result && !diagFailed) {
    return (
      <div style={{ textAlign: 'center', padding: '80px 0' }}>
        <Spin size="large" />
        <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
          正在执行系统快速体检...
        </div>
      </div>
    );
  }

  const issues = result?.issues ?? [];
  const checks = result?.checks ?? [];
  // 顶部计数与问题列表同源：按问题条目计（信息级不进问题列表也不计数），
  // 「运行正常」按逐项检查的 ok 数计。
  const summary = {
    error: issues.filter((i) => i.level === 'error').length,
    warning: issues.filter((i) => i.level === 'warning').length,
    incomplete: issues.filter((i) => i.level === 'incomplete').length,
    ok: checks.filter((c) => c.status === 'ok').length,
  };
  const incompleteCount = summary.incomplete;
  const isHealthy = !diagFailed && !!result?.healthy;
  const problemCount = issues.length;
  const safeFixableCount = issues.filter((i) => i.fixable && i.fix_action && i.tier === 'L1').length;

  const checkTagColor = (st: HealthCheckRecord['status']) => {
    if (st === 'ok') return 'success';
    if (st === 'error') return 'error';
    if (st === 'warning') return 'warning';
    return 'default';
  };

  const checkTagIcon = (st: HealthCheckRecord['status']) => {
    if (st === 'ok') return <CheckCircleOutlined style={{ marginInlineEnd: 4 }} />;
    if (st === 'error') return <CloseCircleOutlined style={{ marginInlineEnd: 4 }} />;
    if (st === 'warning') return <WarningOutlined style={{ marginInlineEnd: 4 }} />;
    return <QuestionCircleOutlined style={{ marginInlineEnd: 4 }} />;
  };

  return (
    <div style={embedded ? undefined : { padding: 24 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12, marginBottom: 20 }}>
        <div>
          {embedded ? null : <h2 style={{ margin: 0 }}>系统健康诊断</h2>}
          <Text type="secondary" style={{ fontSize: 13, display: 'block' }}>
            {diagFailed
              ? '本次诊断未能完成，请重试'
              : isHealthy
                ? `一切正常（已完成${scanMode === 'deep' ? '深度' : '快速'}体检）`
                : `需要处理 ${summary.error} 项 · 需要注意 ${summary.warning} 项`}
          </Text>
        </div>
        <Space wrap>
          <Button onClick={() => void triggerBackup()} loading={backingUp} icon={<CloudUploadOutlined />}>
            立即备份数据
          </Button>
          <Button onClick={openLogDir} icon={<FolderOpenOutlined />}>
            打开日志目录
          </Button>
          <Button onClick={() => void fetchAll('fast')} icon={<ReloadOutlined />} loading={loading && scanMode === 'fast'}>
            快速检测
          </Button>
          <Button
            type={scanMode === 'deep' ? 'primary' : 'default'}
            onClick={() => void fetchAll('deep')}
            icon={<RadarChartOutlined />}
            loading={loading && scanMode === 'deep'}
          >
            深度检查
          </Button>
          {safeFixableCount > 0 && (
            <Button type="primary" icon={<ThunderboltOutlined />} onClick={repairAllSafe}>
              一键安全修复（{safeFixableCount}）
            </Button>
          )}
        </Space>
      </div>

      {/* 批次 S / P0-1：真实日志落点展示，路径来自后端，不编造 */}
      {logInfo && (
        <details style={{ marginBottom: 20, padding: '8px 12px', border: '1px solid var(--ds-border)', borderRadius: 6 }}>
          <summary style={{ fontSize: 12, cursor: 'pointer', color: 'var(--ds-text-secondary)' }}>日志位置（排查问题时用）</summary>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
            <Text type="secondary" style={{ fontSize: 12 }}>日志目录</Text>
            <Text copyable style={{ fontSize: 12, wordBreak: 'break-all' }}>{logInfo.dir}</Text>
          </div>
          <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginTop: 4 }}>
            {Object.entries(logInfo.files).map(([key, f]) => (
              <Text key={key} type="secondary" style={{ fontSize: 11 }}>
                {{ app: '运行日志', startup: '启动日志', exit: '退出日志', backend: '后端日志' }[key] || '日志'}：{f.exists ? '已生成' : '尚未生成'}
              </Text>
            ))}
          </div>
          {backupResult && (
            <div style={{ marginTop: 4 }}>
              <Text type={backupResult.verified ? 'success' : 'warning'} style={{ fontSize: 11 }}>
                最近一次备份：{backupResult.size_mb.toFixed(1)} MB · {backupResult.verified ? '已校验' : '未通过校验'}
              </Text>
            </div>
          )}
        </details>
      )}

      {diagFailed && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 20 }}
          description="本次健康诊断未能完成（后台服务暂时未响应），以上结果不代表系统正常。请点击「快速检测」重试。"
          action={
            <Button size="small" type="primary" onClick={() => void fetchAll(scanMode)}>
              立即重试
            </Button>
          }
        />
      )}

      {/* 总体四态横幅 */}
      {result && (
        <Card style={{ marginBottom: 20 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 20, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              {isHealthy ? (
                <CheckCircleOutlined style={{ color: 'var(--ds-success)', fontSize: 32 }} />
              ) : summary.error > 0 ? (
                <CloseCircleOutlined style={{ color: 'var(--ds-error-600)', fontSize: 32 }} />
              ) : (
                <WarningOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 32 }} />
              )}
              <div>
                <div style={{ fontSize: 18, fontWeight: 600 }}>
                  {isHealthy
                    ? '运行正常'
                    : incompleteCount > 0 && summary.error === 0 && summary.warning === 0
                      ? '部分检查未完成，请重试'
                      : '发现需要处理的问题'}
                </div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  检测模式：{scanMode === 'deep' ? '全量深度检查' : '秒级快速体检'} · 检测时间：
                  {result.checked_at?.replace('T', ' ').slice(0, 19) || '-'}
                </Text>
              </div>
            </div>
            <Divider type="vertical" style={{ height: 44 }} />
            <Row gutter={16} style={{ flex: 1 }}>
              <Col span={6}>
                <Statistic
                  title="需要处理"
                  value={summary.error}
                  styles={{ content: { color: summary.error > 0 ? 'var(--ds-error-600)' : 'var(--ds-success-600)' } }}
                />
              </Col>
              <Col span={6}>
                <Statistic
                  title="需要注意"
                  value={summary.warning}
                  styles={{ content: { color: summary.warning > 0 ? 'var(--ds-warning-600)' : 'var(--ds-success-600)' } }}
                />
              </Col>
              <Col span={6}>
                <Statistic
                  title="这次没查完"
                  value={incompleteCount}
                  styles={{ content: { color: incompleteCount > 0 ? 'var(--ds-text-secondary)' : 'var(--ds-success-600)' } }}
                />
              </Col>
              <Col span={6}>
                <Statistic
                  title="运行正常"
                  value={summary.ok}
                  styles={{ content: { color: 'var(--ds-success-600)' } }}
                />
              </Col>
            </Row>
          </div>
        </Card>
      )}

      {/* 问题清单 */}
      {!diagFailed && problemCount > 0 ? (
        <Card
          title={
            <Space>
              <MedicineBoxOutlined />
              <span>发现的问题（共 {problemCount} 项）</span>
            </Space>
          }
          style={{ marginBottom: 20 }}
        >
          {issues.map((issue) => (
            <IssueCard
              key={issue.id}
              issue={issue}
              repairing={repairingId === issue.id}
              onRepair={handleRepair}
              onGoto={handleGoto}
            />
          ))}
        </Card>
      ) : !diagFailed && result ? (
        <Card style={{ marginBottom: 20 }}>
          <Empty
            image={<CheckCircleOutlined style={{ fontSize: 48, color: 'var(--ds-success)' }} />}
            description={
              <div>
                <div style={{ fontSize: 15, fontWeight: 500, marginBottom: 4 }}>未发现任何问题</div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {scanMode === 'fast'
                    ? '当前快速体检全部通过；如需进一步核查云端密钥、备份完整性、更新通道与技能库，可点击右上角「深度检查」。'
                    : '全部快速与深度检测项目均运行正常，祝创作顺利！'}
                </Text>
              </div>
            }
          />
        </Card>
      ) : null}

      {/* 逐项检查明细 */}
      {checks.length > 0 && (
        <Card
          title={`检测项明细（共 ${checks.length} 项）`}
          size="small"
          style={{ marginBottom: 20 }}
        >
          {/* 批3 P2-9：正常项不再一排绿胶囊，汇总一句 + 按需展开；计数以明细本身为准 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <Text type="secondary" style={{ fontSize: 13 }}>
              共 {checks.length} 项：正常 {checks.filter((c) => c.status === 'ok').length} 项
              {checks.some((c) => c.status !== 'ok')
                ? problemCount > 0
                  ? ` · 未通过 ${checks.filter((c) => c.status !== 'ok').length} 项检查（对应上方 ${problemCount} 项问题）`
                  : ` · 另有 ${checks.filter((c) => c.status !== 'ok').length} 项信息提示（不算问题）`
                : ' · 全部通过'}
            </Text>
            <Button size="small" type="link" onClick={() => setShowCheckDetails((v) => !v)}>
              {showCheckDetails ? '收起明细' : '查看逐项明细'}
            </Button>
          </div>
          {showCheckDetails && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 8 }}>
              {checks.map((c) => (
                <div key={c.id} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
                  <Tag color={checkTagColor(c.status)} style={{ marginInlineEnd: 0 }}>
                    {checkTagIcon(c.status)}{c.status === 'ok' ? '正常' : c.status === 'error' ? '异常' : c.status === 'warning' ? '注意' : '未查完'}
                  </Tag>
                  <span style={{ color: 'var(--ds-text-primary)' }}>{c.title}</span>
                  <Text type="secondary">{c.summary}</Text>
                  <Text type="secondary" style={{ marginLeft: 'auto' }}>{c.elapsed_ms}ms</Text>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}

      {/* 40簇线C：索引重建 / 数据库维护 / 渠道组件更新（单一入口） */}
      <MaintenanceToolsCard />

      {/* 功能漏修复批2：此前无入口的状态端点只读展示（失败逐项明示） */}
      <StatusProbesCard />

      {/* 榜单数据源表移回扫榜页（B42）：健康页只留状态摘要 + 跳转，不再塞整表与 8 个同步入口 */}
      <Card size="small" title="榜单数据源" style={{ marginBottom: 20 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap' }}>
          <Text type="secondary" style={{ fontSize: 13 }}>各平台榜单的同步状态与手动同步在「扫榜」页查看。</Text>
          <Button size="small" onClick={() => navigate('/ranking')}>去扫榜页</Button>
        </div>
      </Card>
    </div>
  );
};

export default HealthDiagnostic;
