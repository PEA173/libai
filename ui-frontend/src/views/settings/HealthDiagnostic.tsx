import React, { useEffect, useState, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { usePageCapability } from '../../hooks/usePageCapability';
import { Card, Button, Space, Tag, Spin, Typography, App, Alert, Empty, Divider, Row, Col, Statistic } from 'antd';
import {
  ReloadOutlined, ClearOutlined, CheckCircleOutlined, WarningOutlined,
  CloseCircleOutlined, ToolOutlined, ThunderboltOutlined, MedicineBoxOutlined, FolderOpenOutlined,
} from '@ant-design/icons';
import client from '@/api/client';
import { healthApi, type HealthStatus, type HealthIssue, type DiagnoseResult } from '@/api/health';
import { RankingSourceDiagnosticSection } from './RankingSourceDiagnosticSection';

const { Text, Paragraph } = Typography;

/** 单条问题卡片 */
const IssueCard: React.FC<{
  issue: HealthIssue;
  repairing: boolean;
  onRepair: (issue: HealthIssue) => void;
  onGoto: (path: string) => void;
}> = ({ issue, repairing, onRepair, onGoto }) => {
  const isError = issue.level === 'error';
  const icon = isError ? (
    <CloseCircleOutlined style={{ color: 'var(--ds-error-600)', fontSize: 20 }} />
  ) : (
    <WarningOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 20 }} />
  );

  return (
    <div
      style={{
        display: 'flex',
        gap: 12,
        padding: '16px 18px',
        borderRadius: 10,
        border: isError ? '1px solid var(--ds-error-border)' : '1px solid var(--ds-warning-border)',
        background: isError ? 'var(--ds-error-bg)' : 'var(--ds-warning-bg)',
        marginBottom: 12,
      }}
    >
      <div style={{ paddingTop: 2 }}>{icon}</div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
          <Text strong style={{ fontSize: 15, color: isError ? 'var(--ds-error-600)' : 'var(--ds-warning-600)' }}>
            {issue.title}
          </Text>
          <Tag color={isError ? 'red' : 'orange'} style={{ marginInlineEnd: 0 }}>
            {isError ? '严重' : '提示'}
          </Tag>
        </div>
        <Paragraph style={{ margin: '2px 0', color: 'var(--ds-text-primary)', fontSize: 13 }}>
          {issue.detail}
        </Paragraph>
        <Paragraph style={{ margin: '2px 0', fontSize: 12 }}>
          <Text type="secondary" style={{ fontWeight: 500 }}>原因：</Text>
          {issue.cause}
        </Paragraph>
        {issue.guide && (
          <Alert
            type="info"
            showIcon
            style={{ marginTop: 8, fontSize: 12 }}
            description={<span style={{ fontSize: 12 }}>{issue.guide}</span>}
          />
        )}
      </div>
      <div style={{ display: 'flex', alignItems: 'center' }}>
        {issue.fixable && issue.fix_action ? (
          <Button
            type="primary"
            danger={isError}
            icon={<ToolOutlined />}
            loading={repairing}
            onClick={() => onRepair(issue)}
          >
            一键修复
          </Button>
        ) : issue.needs_input && issue.goto ? (
          <Button
            type="primary"
            icon={<ClearOutlined />}
            onClick={() => onGoto(issue.goto!)}
          >
            去修复
          </Button>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>需手动处理</Text>
        )}
      </div>
    </div>
  );
};

/**
 * embedded = 挂在系统设置页的「健康诊断」标签里。
 * 独立页时本组件自带 24px 内边距、980 上限居中和 h2 大标题；
 * 内嵌时这些外壳全部去掉——设置页已经有自己的标题与卡片内边距，
 * 再套一层就是双层留白 + 两个大标题。
 */
const HealthDiagnostic: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  const navigate = useNavigate();

  const [loading, setLoading] = useState(true);
  const [result, setResult] = useState<DiagnoseResult | null>(null);
  const [status, setStatus] = useState<HealthStatus | null>(null);
  const [repairingId, setRepairingId] = useState<string | null>(null);
  const [storageEstimate, setStorageEstimate] = useState<{ usageMB: number; quotaMB: number; percent: number } | null>(null);
  const { message: msg, modal } = App.useApp();

  useEffect(() => {
    if (typeof navigator !== 'undefined' && navigator.storage && navigator.storage.estimate) {
      navigator.storage.estimate().then((est) => {
        if (est.quota && est.usage !== undefined) {
          const usageMB = Math.round(est.usage / (1024 * 1024) * 10) / 10;
          const quotaMB = Math.round(est.quota / (1024 * 1024));
          const percent = quotaMB > 0 ? Math.round((usageMB / quotaMB) * 1000) / 10 : 0;
          setStorageEstimate({ usageMB, quotaMB, percent });
        }
      }).catch(() => {});
    }
  }, []);

  usePageCapability('/settings/health', 'HealthDiagnostic', 'settings', [
    { id: 'health.view', description: '查看健康诊断', type: 'query', permission: 'auto' },
    { id: 'health.run_diagnostic', description: '运行诊断', type: 'ui_control', permission: 'auto' },
    { id: 'health.view_report', description: '查看报告', type: 'query', permission: 'auto' },
  ], () => [
    { name: 'loading', type: 'boolean', description: '是否加载中', value: loading },
    { name: 'result', type: 'object', description: '诊断结果', value: result },
  ]);

  const fetchAll = useCallback(async () => {
    setLoading(true);
    try {
      const [diagRes, statusRes] = await Promise.allSettled([
        healthApi.diagnose(),
        healthApi.getStatus(),
      ]);
      if (diagRes.status === 'fulfilled' && diagRes.value?.success) {
        setResult(diagRes.value);
      }
      if (statusRes.status === 'fulfilled' && statusRes.value?.success) {
        setStatus(statusRes.value.data);
      }
    } catch {
      msg.error('获取健康状态失败');
    } finally {
      setLoading(false);
    }
  }, [msg]);

  useEffect(() => { fetchAll(); }, [fetchAll]);

  const handleRepair = async (issue: HealthIssue) => {
    const action = issue.fix_action;
    if (!action) return;
    setRepairingId(issue.id);
    try {
      const res: any = await healthApi.repair(action);
      if (res.success) {
        msg.success(res.message || '修复完成');
      } else {
        msg.error(res.message || '修复失败');
      }
      // 修复后自动复诊，立即刷新结果
      await fetchAll();
    } catch {
      msg.error('修复请求失败，请重试');
    } finally {
      setRepairingId(null);
    }
  };

  const handleGoto = (path: string) => {
    navigate(path);
  };

  /** 打开日志目录：中性文案，失败只说"请稍后再试"（不暴露路径实现与错误码）。 */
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

  const repairAll = () => {
    const fixable = (result?.issues ?? []).filter((i) => i.fixable && i.fix_action);
    if (fixable.length === 0) {
      msg.info('当前没有可一键修复的问题');
      return;
    }
    modal.confirm({
      title: '确认一键修复全部问题？',
      content: `将自动执行以下修复操作：${fixable.map((i) => i.title).join('、')}`,
      okText: '开始修复',
      cancelText: '取消',
      onOk: async () => {
        for (const issue of fixable) {
          setRepairingId(issue.id);
          try {
            const res: any = await healthApi.repair(issue.fix_action!);
            if (res.success) {
              msg.success(`${issue.title}：${res.message}`);
            } else {
              msg.error(`${issue.title}：${res.message}`);
            }
          } catch {
            msg.error(`${issue.title}：修复失败`);
          }
        }
        setRepairingId(null);
        await fetchAll();
      },
    });
  };

  if (loading && !result) {
    return (
      <div style={{ textAlign: 'center', padding: '80px 0' }}>
        <Spin size="large" />
        <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
          正在检查系统健康与本地存储状态...
        </div>
      </div>
    );
  }

  const issues = result?.issues ?? [];
  const summary = result?.summary ?? { error: 0, warning: 0, ok: 0 };
  const isHealthy = !!result?.healthy;
  const problemCount = issues.length;

  // 核心服务一行 inline 状态 tag（异常时红色 ✕，正常时绿色 ✓）
  const appDbOk = !!status?.app_db?.exists;
  const crawlerDbOk = !!status?.crawler_db?.exists;
  const redisOk = status?.redis?.status === 'connected';
  const diskOk = !!(status?.disk?.free_gb && status.disk.free_gb > 0.5); // >500MB 视为充足

  const statusTag = (label: string, ok: boolean) => (
    <Tag color={ok ? 'success' : 'error'} style={{ marginInlineEnd: 8 }}>
      {ok ? <CheckCircleOutlined style={{ marginInlineEnd: 4 }} /> : <CloseCircleOutlined style={{ marginInlineEnd: 4 }} />}
      {label}
    </Tag>
  );

  return (
    <div style={embedded ? undefined : { padding: 24, maxWidth: 980, margin: '0 auto' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12, marginBottom: 20 }}>
        <div>
          {embedded ? (
            <Text strong style={{ fontSize: 15, color: 'var(--ds-text-primary)' }}>
              系统健康诊断
            </Text>
          ) : (
            <h2 style={{ margin: 0 }}>系统健康诊断</h2>
          )}
          <Text type="secondary" style={{ fontSize: 13, display: 'block' }}>
            {isHealthy ? '一切正常，软件运行状态良好' : `共发现 ${problemCount} 个问题需要关注`}
          </Text>
        </div>
        <Space>
          <Button onClick={openLogDir} icon={<FolderOpenOutlined />}>
            打开日志目录
          </Button>
          <Button onClick={fetchAll} icon={<ReloadOutlined />} loading={loading}>
            重新检测
          </Button>
          {problemCount > 0 && (
            <Button type="primary" icon={<ThunderboltOutlined />} onClick={repairAll}>
              一键修复全部
            </Button>
          )}
        </Space>
      </div>

      {/* 总体状态横幅 */}
      <Card style={{ marginBottom: 20 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 20, flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            {isHealthy ? (
               <CheckCircleOutlined style={{ color: 'var(--ds-success)', fontSize: 32 }} />
            ) : (
              <WarningOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 32 }} />
            )}
            <div>
              <div style={{ fontSize: 18, fontWeight: 600 }}>
                {isHealthy ? '运行正常' : '发现需要处理的问题'}
              </div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                检测时间：{result?.checked_at?.replace('T', ' ').slice(0, 19) || '-'}
              </Text>
            </div>
          </div>
          <Divider type="vertical" style={{ height: 44 }} />
          <Row gutter={16} style={{ flex: 1 }}>
            <Col span={6}>
              <Statistic title="严重问题" value={summary.error} valueStyle={{ color: summary.error > 0 ? 'var(--ds-error-600)' : 'var(--ds-success-600)' }} />
            </Col>
            <Col span={6}>
              <Statistic title="提示" value={summary.warning} valueStyle={{ color: summary.warning > 0 ? 'var(--ds-warning-600)' : 'var(--ds-success-600)' }} />
            </Col>
            <Col span={6}>
              <Statistic title="运行正常" value={summary.ok} valueStyle={{ color: 'var(--ds-success-600)' }} />
            </Col>
            <Col span={6}>
              <Statistic title="检查项目" value={summary.error + summary.warning + summary.ok} />
            </Col>
          </Row>
        </div>
      </Card>

      {/* 问题清单 */}
      {problemCount > 0 ? (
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
      ) : (
        <Card style={{ marginBottom: 20 }}>
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <Space direction="vertical" size={4}>
                 <span style={{ fontSize: 15, fontWeight: 600, color: 'var(--ds-success)' }}>✓ 未发现任何问题</span>
                <span style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>软件的核心服务运行正常</span>
              </Space>
            }
          />
        </Card>
      )}

      {/* 核心服务运行状态：一行 inline tags */}
      <Card title="核心服务运行状态" style={{ marginBottom: 20 }}>
        <Space size={8} wrap>
          {statusTag('核心数据库', appDbOk)}
          {statusTag('榜单数据库', crawlerDbOk)}
          {statusTag(redisOk ? 'Redis 缓存' : '本地缓存（内存模式）', true)}
          {statusTag('磁盘空间', diskOk)}
        </Space>
      </Card>

      {/* 本地离线存储与缓存配额 */}
      <Card title="本地离线存储与缓存配额" style={{ marginBottom: 20 }}>
        {storageEstimate ? (
          <Row gutter={16} align="middle">
            <Col span={14}>
              <Statistic
                title="已用配额 / 总可用容量"
                value={`${storageEstimate.usageMB} MB / ${storageEstimate.quotaMB} MB`}
                valueStyle={{ fontSize: 16 }}
              />
              <Text type="secondary" style={{ fontSize: 12 }}>
                本地 IndexedDB 与离线章节快照使用率：{storageEstimate.percent}%
              </Text>
            </Col>
            <Col span={10} style={{ textAlign: 'right' }}>
              <Tag color={storageEstimate.usageMB > 500 ? 'warning' : 'success'} style={{ fontSize: 12, padding: '4px 8px' }}>
                {storageEstimate.usageMB > 500 ? '占用较多，建议定期清理缓存' : '存储空间充裕'}
              </Tag>
            </Col>
          </Row>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>
            浏览器与本地环境存储配额正常
          </Text>
        )}
      </Card>

      {/* 六平台榜单数据源与适配器健康诊断 + 手动导入兜底 */}
      <RankingSourceDiagnosticSection />
    </div>
  );
};

export default HealthDiagnostic;
