/**
 * InsightReportDrawer - 在孵化工作区内直接查看「多榜 AI 解读报告」。
 *
 * 背景（2026-12-09 用户反馈）：从 AI 解读进入孵化后，报告只能在「AI 解读」标签页看，
 * 切回来就没了。这里用抽屉把 ai_content.sources_text 原样渲染出来，
 * 不需要离开当前项目、也不需要切换标签页。
 */
import React from 'react';
import { Modal, Tag, Typography } from 'antd';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { panelWidth } from '@/design-system/layout/panelBounds';

const { Text } = Typography;

export interface InsightReportDrawerProps {
  open: boolean;
  onClose: () => void;
  report: string;
  /** 报告标题（一般用项目名/解读标题） */
  title?: string;
  /** 样本本数（0 = 没记录，不显示） */
  totalBooks?: number;
  /** 参与榜单名 */
  boards?: string[];
}

export const InsightReportDrawer: React.FC<InsightReportDrawerProps> = ({
  open,
  onClose,
  report,
  title,
  totalBooks = 0,
  boards = [],
}) => {
  return (
    <Modal
      open={open}
      onCancel={onClose}
      destroyOnHidden
      footer={null}
      centered
      width={panelWidth(780)}
      title={
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontWeight: 600 }}>{title || '多榜 AI 解读报告'}</span>
          {totalBooks > 0 && <Tag color="geekblue" style={{ margin: 0 }}>{totalBooks} 本样本</Tag>}
          {boards.length > 0 && <Tag style={{ margin: 0 }}>{boards.length} 个榜</Tag>}
        </span>
      }
    >
      <div style={{ maxHeight: '72vh', overflowY: 'auto' }}>
      {report ? (
        <div className="ds-markdown" style={{ fontSize: 13, lineHeight: 1.85, color: 'var(--ds-text-primary)' }}>
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{report}</ReactMarkdown>
        </div>
      ) : (
        <Text type="secondary" style={{ fontSize: 12.5 }}>
          这个项目没有保存解读报告正文（可能是早期版本创建的）。
        </Text>
      )}
      </div>
    </Modal>
  );
};

export default InsightReportDrawer;
