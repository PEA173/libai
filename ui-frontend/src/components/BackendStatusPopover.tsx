/**
 * BackendStatusPopover.tsx
 * 后端服务与核心数据库状态轻量悬浮气泡（无全屏遮罩，附着在状态栏上方）
 */
import React, { useEffect, useState, useCallback, type ReactNode } from 'react';
import {
  Popover,
  Tag,
  Badge,
  Button,
  Tooltip,
  Space,
  Typography,
  App,
  Spin,
} from 'antd';
import {
  ReloadOutlined,
  CloudServerOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  DatabaseOutlined,
  HddOutlined,
} from '@ant-design/icons';
import { healthApi, type HealthStatus } from '@/api/health';
import { useConnectionStore } from '@/stores/useConnectionStore';
import { DS_Z } from '@/design-system/tokens/layers';

const { Text } = Typography;

interface BackendStatusPopoverProps {
  children: ReactNode;
  isDark?: boolean;
}

export const BackendStatusPopover: React.FC<BackendStatusPopoverProps> = ({
  children,
  isDark: _isDark = false,
}) => {
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [healthData, setHealthData] = useState<HealthStatus | null>(null);

  const { cloudStatus, recheckBackend } = useConnectionStore();

  const fetchHealth = useCallback(async () => {
    setLoading(true);
    try {
      const res = await healthApi.getStatus();
      const raw = res?.data ?? res;
      setHealthData(raw || null);
    } catch {
      message.error('获取后端运行状态失败');
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    if (open) {
      void fetchHealth();
    }
  }, [open, fetchHealth]);

  const popoverContent = (
    <div
      style={{
        width: 360,
        display: 'flex',
        flexDirection: 'column',
        gap: 12,
        padding: '6px 4px',
        fontSize: 12,
        background: 'var(--ds-surface)',
        borderRadius: 8,
      }}
    >
      {/* 顶部标题栏 */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          paddingBottom: 8,
          borderBottom: '1px solid var(--ds-border)',
        }}
      >
        <Space size={6} align="center">
          <CloudServerOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
          <Text strong style={{ fontSize: 14 }}>运行状态</Text>
          <Tag color={cloudStatus === 'connected' ? 'success' : 'error'} style={{ margin: 0, fontSize: 11 }}>
            {cloudStatus === 'connected' ? '运行中 (200 OK)' : '连接异常'}
          </Tag>
        </Space>
        <Tooltip title="主动重探">
          <Button
            type="text"
            size="small"
            icon={<ReloadOutlined spin={loading} />}
            onClick={async () => {
              message.info('正在重新探测后端服务...');
              await recheckBackend();
              await fetchHealth();
              message.success('探测已完成');
            }}
            loading={loading}
          />
        </Tooltip>
      </div>

      <Spin spinning={loading && !healthData} size="small">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {/* 服务协议与状态 */}
          <div
            style={{
              background: 'var(--ds-surface-secondary)',
              padding: '8px 10px',
              borderRadius: 6,
              border: '1px solid var(--ds-border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Text type="secondary">健康状态:</Text>
              {cloudStatus === 'connected' ? (
                <Space size={4}>
                  <CheckCircleOutlined style={{ color: 'var(--ds-color-success)' }} />
                  <Text strong style={{ color: 'var(--ds-color-success)' }}>正常响应</Text>
                </Space>
              ) : (
                <Space size={4}>
                  <CloseCircleOutlined style={{ color: 'var(--ds-color-error)' }} />
                  <Text type="danger" strong>异常</Text>
                </Space>
              )}
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Text type="secondary">通信架构:</Text>
              <Text style={{ fontSize: 11 }}>本机直连</Text>
            </div>
          </div>

          {/* 数据库与存储状态 */}
          <div
            style={{
              background: 'var(--ds-surface-secondary)',
              padding: '8px 10px',
              borderRadius: 6,
              border: '1px solid var(--ds-border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Space size={4}>
                <DatabaseOutlined style={{ color: 'var(--ds-accent)' }} />
                <span>创作核心库：</span>
              </Space>
              {healthData?.app_db?.exists ? (
                <Space size={4}>
                  <Badge status="success" />
                  <Tag color="blue" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                    {healthData.app_db.size_mb ? `${healthData.app_db.size_mb} MB` : '就绪'}
                  </Tag>
                  {Array.isArray(healthData.app_db.tables) && (
                    <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>({healthData.app_db.tables.length} 表)</span>
                  )}
                </Space>
              ) : loading ? (
                <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>检测中...</span>
              ) : (
                <Text type="danger">未就绪</Text>
              )}
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Space size={4}>
                <DatabaseOutlined style={{ color: 'var(--ds-color-success)' }} />
                <span>市场素材库：</span>
              </Space>
              {healthData?.crawler_db?.exists ? (
                <Tag color="cyan" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                  {healthData.crawler_db.size_mb ? `${healthData.crawler_db.size_mb} MB` : '就绪'}
                </Tag>
              ) : (
                <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>未挂载</span>
              )}
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Text type="secondary">缓存服务:</Text>
              {healthData?.redis?.status === 'connected' ? (
                <Tag color="purple" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                  {healthData.redis.used_memory_human || '已连接'}
                </Tag>
              ) : (
                <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>使用本地缓存</span>
              )}
            </div>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Space size={4}>
                <HddOutlined style={{ color: 'var(--ds-color-warning)' }} />
                <Text type="secondary">磁盘空间:</Text>
              </Space>
              {healthData?.disk?.free_gb !== undefined ? (
                <span style={{ fontSize: 11 }}>
                  剩余 <Text strong style={{ color: 'var(--ds-color-success)' }}>{healthData.disk.free_gb.toFixed(1)} GB</Text> (总 {healthData.disk.total_gb?.toFixed(1)} GB)
                </span>
              ) : (
                <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>检测中</span>
              )}
            </div>
          </div>
        </div>
      </Spin>
    </div>
  );

  return (
    <Popover
      content={popoverContent}
      trigger="click"
      placement="topLeft"
      open={open}
      onOpenChange={setOpen}
      getPopupContainer={() => document.body}
      zIndex={DS_Z.slashMenu}
    >
      {children}
    </Popover>
  );
};

export default BackendStatusPopover;
