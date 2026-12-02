/**
 * ChapterQualityPanel - 章节质量报告面板
 *
 * 展示下载小说的完整度、缺失章节、内容不足章节，
 * 并提供一键补齐缺失章节的精准重试功能。
 *
 * 使用 antd Modal + Progress 实现紧凑的信息卡片布局。
 */

import React, { useState, useEffect, useCallback } from 'react';
import { Modal, Button, Progress, Tag, Space, Typography, App } from 'antd';
import {
  ReloadOutlined,
  WarningOutlined,
  ExclamationCircleOutlined,
} from '@ant-design/icons';
import { getQualityReport, retryMissingChapters, type QualityReport } from '@/api/downloader';

const { Text } = Typography;

interface Props {
  novelId: string;
  novelTitle: string;
  visible: boolean;
  onClose: () => void;
}

const ChapterQualityPanel: React.FC<Props> = ({ novelId, novelTitle, visible, onClose }) => {
  const [report, setReport] = useState<QualityReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const { message } = App.useApp();

  const fetchReport = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getQualityReport(novelId);
      setReport(data);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '获取质量报告失败');
    } finally {
      setLoading(false);
    }
  }, [novelId, message]);

  useEffect(() => {
    if (visible) {
      fetchReport();
    }
  }, [visible, fetchReport]);

  const handleRetry = async () => {
    setRetrying(true);
    try {
      const result = await retryMissingChapters(novelId, report?.missing_chapters);
      message.success(result.message);
      // 延迟刷新报告，等待后端开始重试
      setTimeout(() => fetchReport(), 1500);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '重试失败');
    } finally {
      setRetrying(false);
    }
  };

  const completenessColor = (val: number) => {
    if (val >= 0.95) return 'var(--ds-success-500)';
    if (val >= 0.8) return 'var(--ds-warning-500)';
    return 'var(--ds-error-500)';
  };

  // 防御性数值计算：确保 分子 <= 分母，完整度 <= 100%
  const total = report?.total_chapters || 0;
  const downloaded = total > 0 ? Math.min(report?.downloaded_chapters || 0, total) : (report?.downloaded_chapters || 0);
  const rawCompleteness = report ? (total > 0 ? downloaded / total : report.completeness) : 0;
  const completeness = Math.min(1.0, Math.max(0, rawCompleteness <= 1.0 ? rawCompleteness : rawCompleteness / 100));
  const completenessPercent = +(completeness * 100).toFixed(1);

  return (
    <Modal
      title={`章节质量报告 — ${novelTitle}`}
      open={visible}
      onCancel={onClose}
      width="min(680px, 92vw)"
      footer={[
        <Button key="refresh" icon={<ReloadOutlined />} onClick={fetchReport} loading={loading}>
          刷新
        </Button>,
        <Button
          key="retry"
          type="primary"
          icon={<ReloadOutlined />}
          onClick={handleRetry}
          loading={retrying}
          disabled={!report || report.missing_chapters.length === 0}
        >
          一键补齐缺失章节 ({report?.missing_chapters.length ?? 0})
        </Button>,
        <Button key="close" onClick={onClose}>关闭</Button>,
      ]}
    >
      {report && (
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          {/* 总体概览 */}
          <div style={{ display: 'flex', gap: 24, justifyContent: 'center' }}>
            <div style={{ textAlign: 'center' }}>
              <div style={{
                fontSize: 28,
                fontWeight: 'bold',
                color: completenessColor(completeness),
              }}>
                {completenessPercent}%
              </div>
              <Text type="secondary">完整度</Text>
            </div>
            <div style={{ textAlign: 'center' }}>
              <div style={{ fontSize: 28, fontWeight: 'bold', color: 'var(--ds-brand-500)' }}>
                {downloaded}/{total}
              </div>
              <Text type="secondary">已下载/总章节</Text>
            </div>
            <div style={{ textAlign: 'center' }}>
              <div style={{ fontSize: 28, fontWeight: 'bold', color: 'var(--ds-error-500)' }}>
                {report.missing_chapters.length}
              </div>
              <Text type="secondary">缺失章节</Text>
            </div>
          </div>

          <Progress
            percent={completenessPercent}
            strokeColor={completenessColor(completeness)}
            format={() => `${completenessPercent}%`}
          />

          {/* 缺失章节快速预览 */}
          {report.missing_chapters.length > 0 && (
            <div>
              <Text strong style={{ color: 'var(--ds-error-500)' }}>
                <WarningOutlined /> 缺失章节 ({report.missing_chapters.length})：
              </Text>
              <div style={{ marginTop: 8, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                {report.missing_chapters.slice(0, 50).map((num) => (
                  <Tag key={num} color="error">第{num}章</Tag>
                ))}
                {report.missing_chapters.length > 50 && (
                  <Tag>...还有 {report.missing_chapters.length - 50} 章</Tag>
                )}
              </div>
            </div>
          )}

          {/* 失败章节（内容不足） */}
          {report.failed_chapters.length > 0 && (
            <div>
              <Text strong style={{ color: 'var(--ds-warning-500)' }}>
                <ExclamationCircleOutlined /> 内容不足章节 ({report.failed_chapters.length})：
              </Text>
              <div style={{ marginTop: 8, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                {report.failed_chapters.slice(0, 30).map((num) => (
                  <Tag key={num} color="warning">第{num}章</Tag>
                ))}
              </div>
            </div>
          )}
        </Space>
      )}
    </Modal>
  );
};

export default ChapterQualityPanel;