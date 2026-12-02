/**
 * CoverReferenceBlock —— 「用参考图」形态的参考图块（T-274）
 *
 * 过去四种创作模式各有一段几乎一样的参考图渲染代码（风格参考 / 构图参考 /
 * 风格+构图 三段基本是复制粘贴），槽位语义还不一致。这里合并成**固定两槽**：
 *   槽 0 = 风格参考（画风 / 色彩 / 光影 / 质感）
 *   槽 1 = 构图参考（人物 / 背景 / 场景 / 构图）
 * 子模式（单槽 / 双槽）由 buildReferenceRequest 一侧按槽位内容推导，界面不再让用户选模式。
 */
import React from 'react';
import { Button, Tooltip, Typography } from 'antd';
import { DeleteOutlined, QuestionCircleOutlined, RobotOutlined } from '@ant-design/icons';
import { CoverRefSlotActions } from '../../../components/cover/CoverRefSlotActions';
import {
  COVER_ANALYZE_BUSY_LABEL,
  COVER_ANALYZE_COLOR_STATS_BUTTON,
  COVER_ANALYZE_NO_VISION_REASON,
  COVER_REF_ANALYZE_BOTH,
  COVER_REF_BLOCK_HINT,
  COVER_REF_SLOT_EMPTY,
  COVER_REF_SLOT_LABELS,
} from '../../../design-system/copy/plainCopy';
import type { CoverBlockTheme } from './blockTheme';

const { Text } = Typography;

export interface CoverReferenceBlockProps {
  refImages: string[];
  theme: CoverBlockTheme;
  /** 没有能看图的模型时：分析按钮禁用并给一行原因，同时交出「按色彩估算」 */
  canAnalyzeImage: boolean;
  analyzing: boolean;
  onUpload: (slot: 0 | 1) => (file: File) => unknown;
  onOpenPicker: (slot: 0 | 1) => void;
  onClearSlot: (slot: 0 | 1) => void;
  onAnalyzeBoth: () => void;
  onAnalyzeColorStats: () => void;
  toDisplayUrl: (url: string) => string;
}

const SLOTS: Array<0 | 1> = [0, 1];

export const CoverReferenceBlock: React.FC<CoverReferenceBlockProps> = ({
  refImages,
  theme,
  canAnalyzeImage,
  analyzing,
  onUpload,
  onOpenPicker,
  onClearSlot,
  onAnalyzeBoth,
  onAnalyzeColorStats,
  toDisplayUrl,
}) => {
  const bothFilled = !!refImages[0] && !!refImages[1];
  return (
    <div data-testid="cover-group-reference" style={{ background: theme.groupBg, borderRadius: 8, padding: '12px', marginBottom: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 5, marginBottom: 8 }}>
        <Text style={{ fontSize: 11, color: theme.textSecondary, fontWeight: 600, letterSpacing: 0.5 }}>
          参考图
        </Text>
        <Tooltip title={COVER_REF_BLOCK_HINT}>
          <QuestionCircleOutlined style={{ fontSize: 12, color: theme.textSecondary, cursor: 'help' }} />
        </Tooltip>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(100px, 1fr))', gap: 6 }}>
        {SLOTS.map((slot) => {
          const url = refImages[slot] || '';
          const { label, hint } = COVER_REF_SLOT_LABELS[slot];
          return (
            <div
              key={slot}
              data-testid={'cover-ref-slot-' + slot}
              style={{ border: '1px solid ' + theme.panelBorder, borderRadius: 8, padding: 8, background: theme.panelBg }}
            >
              <Text strong style={{ display: 'block', fontSize: 12, color: theme.textPrimary }}>{label}</Text>
              <Text style={{ display: 'block', fontSize: 10, color: theme.textSecondary, marginBottom: 6 }}>{hint}</Text>
              {url ? (
                <div style={{ position: 'relative', width: '100%', height: 118, borderRadius: 6, overflow: 'hidden', border: '1px solid ' + theme.panelBorder }}>
                  <img src={toDisplayUrl(url)} alt={label} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                  <Button
                    size="small" danger icon={<DeleteOutlined />}
                    aria-label={COVER_REF_SLOT_EMPTY(label)}
                    onClick={() => onClearSlot(slot)}
                    style={{ position: 'absolute', top: 4, right: 4 }}
                  />
                </div>
              ) : (
                <div style={{ width: '100%', height: 118, borderRadius: 6, border: '1px dashed ' + theme.panelBorder, display: 'flex', alignItems: 'center', justifyContent: 'center', color: theme.textSecondary, fontSize: 11 }}>
                  {COVER_REF_SLOT_EMPTY(label)}
                </div>
              )}
              <CoverRefSlotActions beforeUpload={onUpload(slot)} onOpenPicker={() => onOpenPicker(slot)} />
            </div>
          );
        })}
      </div>

      {bothFilled && (
        <div data-testid="cover-analyze-actions" style={{ marginTop: 8, marginBottom: 12 }}>
          <Button
            block size="small" icon={<RobotOutlined />} loading={analyzing}
            disabled={!canAnalyzeImage}
            onClick={onAnalyzeBoth}
          >
            {analyzing ? COVER_ANALYZE_BUSY_LABEL : COVER_REF_ANALYZE_BOTH}
          </Button>
          {!canAnalyzeImage && (
            <Text data-testid="cover-analyze-no-vision" style={{ display: 'block', fontSize: 11, color: theme.textSecondary, marginTop: 6 }}>
              {COVER_ANALYZE_NO_VISION_REASON}
            </Text>
          )}
          {!canAnalyzeImage && (
            <Button block size="small" style={{ marginTop: 6 }} onClick={onAnalyzeColorStats}>
              {COVER_ANALYZE_COLOR_STATS_BUTTON}
            </Button>
          )}
        </div>
      )}
    </div>
  );
};

export default CoverReferenceBlock;
