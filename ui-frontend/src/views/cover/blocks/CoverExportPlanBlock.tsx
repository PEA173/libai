/**
 * CoverExportPlanBlock —— 导出面板：一行一个目标平台（T-278）
 *
 * 数据全部来自 T-270 的 planExports：尺寸 / 裁切说明（含像素数）/ 缩放倍数。
 * 这里只负责「照实说」：
 *  - 缩放倍数 > 100% 且被标成要放大的平台，必须给一条显式警告，
 *    否则用户看到「1400×2100」会以为画布够用，实际是拉上去糊掉；
 *  - 底部固定一条避坑说明（禁二维码 / 水印 / 真人露脸 + dpi），
 *    这两条是平台审核与法律风险，不是优化建议。
 */
import React from 'react';
import { Button, Typography } from 'antd';
import { DownloadOutlined } from '@ant-design/icons';
import {
  COVER_EXPORT_DPI_TITLE,
  COVER_EXPORT_FORBIDDEN_TITLE,
  COVER_EXPORT_GROUP_HINT,
  COVER_EXPORT_GROUP_TITLE,
  COVER_EXPORT_LIMIT,
  COVER_EXPORT_SCALE_DOWN,
  COVER_EXPORT_SCALE_SAME,
  COVER_EXPORT_SCALE_UP,
  COVER_EXPORT_SIZE,
  COVER_EXPORT_STILL_OVER,
  COVER_EXPORT_UPSCALED,
  COVER_EXPORT_VERDICT,
} from '../../../design-system/copy/plainCopy';
import {
  DPI_HINT,
  FORBIDDEN_ELEMENTS,
  getPlatform,
  humanBytes,
  type ExportPlan,
} from '../coverPlatformSpecs';
import type { CoverBlockTheme } from './blockTheme';

const { Text } = Typography;

export interface CoverExportVerdict {
  bytesLabel: string;
  quality: number | null;
  stillOver: boolean;
}

export interface CoverExportPlanBlockProps {
  plans: readonly ExportPlan[];
  theme: CoverBlockTheme;
  /** 上次下载的实际结算（有才显示，没有不摆空壳） */
  verdict?: CoverExportVerdict | null;
  /** P2-4：按每个平台规范尺寸与体积上限一键导出 */
  onExportAll?: () => void;
  exportingAll?: boolean;
  canExport?: boolean;
}

export const CoverExportPlanBlock: React.FC<CoverExportPlanBlockProps> = ({
  plans,
  theme,
  verdict,
  onExportAll,
  exportingAll,
  canExport,
}) => {
  if (plans.length === 0) return null;

  return (
    <div
      data-testid="cover-group-export"
      style={{ background: theme.groupBg, borderRadius: 8, padding: '12px 12px 10px', marginBottom: 12 }}
    >
      <Text
        style={{ display: 'block', fontSize: 11, color: theme.textSecondary, fontWeight: 600, letterSpacing: 0.5, marginBottom: 6 }}
      >
        {COVER_EXPORT_GROUP_TITLE}
      </Text>
      <Text style={{ display: 'block', fontSize: 10, color: theme.textSecondary, lineHeight: 1.6, marginBottom: 8 }}>
        {COVER_EXPORT_GROUP_HINT}
      </Text>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {plans.map((plan) => {
          const spec = getPlatform(plan.platform);
          return (
            <div
              key={plan.platform}
              data-testid={'cover-export-row-' + plan.platform}
              style={{ border: '1px solid ' + theme.panelBorder, borderRadius: 8, padding: '8px 10px', background: theme.panelBg }}
            >
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
                <Text strong style={{ fontSize: 12, color: theme.textPrimary }}>{spec.name}</Text>
                <Text data-testid={'cover-export-size-' + plan.platform} style={{ fontSize: 12, color: theme.textPrimary }}>
                  {COVER_EXPORT_SIZE(plan.width, plan.height)}
                </Text>
                <Text style={{ fontSize: 10, color: theme.textSecondary, marginLeft: 'auto' }}>
                  {COVER_EXPORT_LIMIT(humanBytes(plan.maxBytes))}
                </Text>
              </div>

              <Text
                data-testid={'cover-export-crop-' + plan.platform}
                style={{ display: 'block', marginTop: 4, fontSize: 10, color: theme.textSecondary, lineHeight: 1.6 }}
              >
                {plan.cropFrom}
              </Text>

              <Text
                data-testid={'cover-export-scale-' + plan.platform}
                style={{ display: 'block', marginTop: 2, fontSize: 10, color: plan.upscaled ? theme.accent : theme.textSecondary }}
              >
                {plan.upscaled
                  ? COVER_EXPORT_SCALE_UP(plan.scaleFactor)
                  : Math.abs(plan.scaleFactor - 1) < 0.005
                    ? COVER_EXPORT_SCALE_SAME
                    : COVER_EXPORT_SCALE_DOWN(plan.scaleFactor)}
              </Text>

              {plan.upscaled && (
                <Text
                  data-testid={'cover-export-upscaled-' + plan.platform}
                  style={{ display: 'block', marginTop: 4, fontSize: 10, color: theme.accent, lineHeight: 1.6 }}
                >
                  {COVER_EXPORT_UPSCALED}
                </Text>
              )}
            </div>
          );
        })}
      </div>

      {onExportAll && (
        <Button
          size="small"
          block
          icon={<DownloadOutlined />}
          loading={Boolean(exportingAll)}
          disabled={!canExport}
          data-testid="cover-export-all-platforms-button"
          onClick={onExportAll}
          style={{ marginTop: 8 }}
        >
          按各平台规范一键导出（{plans.length} 套）
        </Button>
      )}

      {verdict && (
        <Text
          data-testid="cover-export-verdict"
          style={{ display: 'block', marginTop: 8, fontSize: 10, color: theme.textPrimary, lineHeight: 1.6 }}
        >
          {COVER_EXPORT_VERDICT(verdict.bytesLabel, verdict.quality)}
        </Text>
      )}
      {verdict?.stillOver && (
        <Text
          data-testid="cover-export-still-over"
          style={{ display: 'block', marginTop: 2, fontSize: 10, color: theme.accent, lineHeight: 1.6 }}
        >
          {COVER_EXPORT_STILL_OVER}
        </Text>
      )}

      <div
        data-testid="cover-export-forbidden"
        style={{ marginTop: 10, paddingTop: 8, borderTop: '1px solid ' + theme.panelBorder }}
      >
        <Text style={{ display: 'block', fontSize: 10, color: theme.textSecondary, marginBottom: 4 }}>
          {COVER_EXPORT_FORBIDDEN_TITLE}
        </Text>
        {FORBIDDEN_ELEMENTS.map((element) => (
          <Text
            key={element.id}
            data-testid={'cover-export-forbidden-' + element.id}
            style={{ display: 'block', fontSize: 10, color: theme.textSecondary, lineHeight: 1.6 }}
          >
            {element.label}：{element.reason}
          </Text>
        ))}
        <Text
          data-testid="cover-export-dpi"
          style={{ display: 'block', marginTop: 6, fontSize: 10, color: theme.textSecondary, lineHeight: 1.6 }}
        >
          {COVER_EXPORT_DPI_TITLE}{DPI_HINT}
        </Text>
      </div>
    </div>
  );
};

export default CoverExportPlanBlock;
