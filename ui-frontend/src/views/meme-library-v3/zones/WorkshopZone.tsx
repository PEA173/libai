/**
 * WorkshopZone — 梗分析台（分析/识别层，规格 E）
 *
 * 把「上传市场内容 → 四段识别 → 候选核对 → 确认成梗」收敛到一张双栏工作台：
 * 上方固定演示「事实重建 → 信息状态重建 → 现象解释 → 证据验证」四步方法层，
 * 左栏为候选梗审查（已识别结果），右栏为内容输入与识别动作。
 * 识别过程由后端 AnalyzeProcessSteps 驱动，禁止 UI 反向决定机制分类。
 */
import React from 'react';
import { Typography } from 'antd';
import AnalyzeProcessSteps from '../AnalyzeProcessSteps';
import MemeUploadV3 from '../MemeUploadV3';
import MemeCandidatesV3 from '../MemeCandidatesV3';
import MechanismExplainer from '../MechanismExplainer';

const { Title, Paragraph, Text } = Typography;

/** 展示当前候选（若父级把识别结果回传）的机制解释，仅供演示机制可视化能力 */
const PreviewPanel: React.FC<{ detail: any }> = ({ detail }) => {
  if (!detail) return null;
  return (
    <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <Text className="mv3-dim" strong>识别到的机制结构</Text>
      <MechanismExplainer detail={detail} />
    </div>
  );
};

const WorkshopZone: React.FC = () => {
  const [preview, setPreview] = React.useState<any>(null);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* 四步识别方法层（H.2） */}
      <div className="ds-panel">
        <Title level={5} style={{ margin: '0 0 10px' }}>识别方法：四段强校验</Title>
        <Paragraph className="mv3-dim" style={{ margin: '0 0 12px' }}>
          上传样本不会直接变成「梗」。系统先重建事实与信息状态，再解释现象、绑定证据；
          只有证据支撑并形成明确认知机制的现象才会进入候选，普通内容会如实告知。
        </Paragraph>
        {/* 方法说明，不是实时进度：后端不回报分步进度，禁止预打勾冒充已完成 */}
        <AnalyzeProcessSteps active={-1} status="idle" />
      </div>

      {/* 双栏工作台（E.2：380px 候选审查 + 内容输入） */}
      <div className="mv3-workspace-grid">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <MemeCandidatesV3 />
          <PreviewPanel detail={preview} />
        </div>
        <div>
          <MemeUploadV3 onRecognized={(cand) => setPreview(cand)} />
        </div>
      </div>
    </div>
  );
};

export default WorkshopZone;