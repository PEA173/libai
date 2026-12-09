/**
 * InsightReportSourcePanel - 「创作来源」阶段里，给解读来源项目用的专属来源面板。
 *
 * 手动新建的项目走「百书熔炉 / 灵感工作台」；从多榜 AI 解读创建的项目，
 * 创作来源**就是那份报告**，不该再让用户选书熔炼或补灵感。因此这里：
 *   · 默认只展示报告摘要与「查看完整报告」（抽屉内直接读，不用切标签页）；
 *   · 「标记本来源已完成」走原有完成链路；
 *   · 百书熔炉 / 灵感工作台折叠为「改用」入口，默认不展开。
 */
import React, { Suspense, useState } from 'react';
import { Alert, Button, Collapse, Space, Spin, Tag, Typography } from 'antd';
import { FileTextOutlined, CheckOutlined, AppstoreOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import { readInsightSource } from '@/utils/insightSource';
import InsightReportDrawer from './InsightReportDrawer';
import InspirationIdeationWorkbench from '@/views/incubation/InspirationIdeationWorkbench';

const { Text } = Typography;

export interface InsightReportSourcePanelProps {
  project: IncubationProject;
  onComplete: () => void;
}

export const InsightReportSourcePanel: React.FC<InsightReportSourcePanelProps> = ({
  project,
  onComplete,
}) => {
  const insight = readInsightSource(project);
  const [reportOpen, setReportOpen] = useState(false);

  const preview = insight.report
    .replace(/^【榜单 AI 解读报告[^\n]*】\s*/m, '')
    .replace(/[#*>`|]/g, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
    .slice(0, 560);
  const metaText = insight.totalBooks > 0
    ? `（${insight.totalBooks} 本样本${insight.boards.length ? ` · ${insight.boards.length} 个榜` : ''}）`
    : '';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Alert
        type="info"
        showIcon
        icon={<FileTextOutlined />}
        style={{ borderRadius: 8, padding: '6px 12px', fontSize: 12 }}
        description={
          <span>
            本项目的创作来源是「多榜 AI 解读」报告{metaText}：
            来源已确定，不需要再选书做百书熔炉或补灵感。
          </span>
        }
      />

      <Space wrap>
        <Button type="primary" icon={<FileTextOutlined />} onClick={() => setReportOpen(true)}>
          查看完整报告
        </Button>
        <Button icon={<CheckOutlined />} onClick={onComplete}>
          标记本来源已完成
        </Button>
        {insight.boards.length > 0 && (
          <Tag color="geekblue" style={{ margin: 0 }}>
            {insight.boards.slice(0, 4).join(' · ')}
            {insight.boards.length > 4 ? ' …' : ''}
          </Tag>
        )}
      </Space>

      {preview && (
        <div
          style={{
            borderRadius: 8,
            border: '1px solid var(--ds-border)',
            background: 'var(--ds-surface-hover)',
            padding: '10px 12px',
            fontSize: 12.5,
            lineHeight: 1.75,
            color: 'var(--ds-text-secondary)',
            maxHeight: 180,
            overflow: 'hidden',
            whiteSpace: 'pre-wrap',
          }}
        >
          {preview}…
        </div>
      )}

      <Collapse
        ghost
        items={[
          {
            key: 'legacy',
            label: (
              <span style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                <AppstoreOutlined style={{ marginRight: 6 }} />
                改用百书熔炉 / 灵感工作台（可选）
              </span>
            ),
            children: (
              <Suspense fallback={<div style={{ padding: 32, textAlign: 'center' }}><Spin /></div>}>
                <InspirationIdeationWorkbench
                  sourceKey="inspiration_ideation"
                  onComplete={onComplete}
                  project={project}
                />
              </Suspense>
            ),
          },
        ]}
      />

      <InsightReportDrawer
        open={reportOpen}
        onClose={() => setReportOpen(false)}
        report={insight.report}
        title={project.project_name || '多榜 AI 解读报告'}
        totalBooks={insight.totalBooks}
        boards={insight.boards}
      />

      <Text type="secondary" style={{ fontSize: 11.5 }}>
        报告已随项目保存；后续阶段随时可从顶栏「查看解读报告」再次打开。
      </Text>
    </div>
  );
};

export default InsightReportSourcePanel;
