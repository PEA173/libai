/**
 * CoverPlatformTargetsBlock —— 「目标平台」多选 chip + 画布理由（T-278）
 *
 * 用户原话里的工作流第一步是「以最高需求尺寸为画布」。所以这里只做两件事：
 *  1. 让用户勾选要投的平台；
 *  2. 把 pickCanvasSize 给的理由**原样**显示出来 —— 理由是这个功能唯一的解释，
 *     改写成「画布已优化」之类的空话就等于没解释。
 *
 * 勾选后比例/分辨率由 CoverStudio 跟随画布（不再让用户手调一个和平台矛盾的值），
 * 本块只负责把「跟随到了什么」写清楚。
 */
import React from 'react';
import { Typography } from 'antd';
import {
  COVER_CANVAS_FOLLOW,
  COVER_CANVAS_REASON_LABEL,
  COVER_PLATFORM_EMPTY_HINT,
  COVER_PLATFORM_GROUP_HINT,
  COVER_PLATFORM_GROUP_TITLE,
} from '../../../design-system/copy/plainCopy';
import type { CanvasChoice, CoverPlatformId } from '../coverPlatformSpecs';
import { getPlatform } from '../coverPlatformSpecs';
import { formatSize, PLATFORM_CHIP_ORDER, ratioFromSize } from '../coverCanvasOptions';
import type { CoverBlockTheme } from './blockTheme';

const { Text } = Typography;

export interface CoverPlatformTargetsBlockProps {
  selected: readonly CoverPlatformId[];
  /** pickCanvasSize 的结果；没选平台时为 null */
  canvas: CanvasChoice | null;
  theme: CoverBlockTheme;
  onChange: (next: CoverPlatformId[]) => void;
}

export const CoverPlatformTargetsBlock: React.FC<CoverPlatformTargetsBlockProps> = ({
  selected,
  canvas,
  theme,
  onChange,
}) => {
  const toggle = (id: CoverPlatformId) => {
    // 保持数据表顺序，勾选先后不影响 pickCanvasSize（它自己按面积排序）
    const next = selected.includes(id)
      ? selected.filter((item) => item !== id)
      : PLATFORM_CHIP_ORDER.filter((item) => item === id || selected.includes(item));
    onChange(next);
  };

  return (
    <div
      data-testid="cover-group-platforms"
      style={{ background: theme.groupBg, borderRadius: 8, padding: '12px 12px 10px', marginBottom: 12 }}
    >
      <Text
        style={{ display: 'block', fontSize: 11, color: theme.textSecondary, fontWeight: 600, letterSpacing: 0.5, marginBottom: 6 }}
      >
        {COVER_PLATFORM_GROUP_TITLE}
      </Text>
      <Text style={{ display: 'block', fontSize: 10, color: theme.textSecondary, lineHeight: 1.6, marginBottom: 8 }}>
        {COVER_PLATFORM_GROUP_HINT}
      </Text>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }} role="group" aria-label={COVER_PLATFORM_GROUP_TITLE}>
        {PLATFORM_CHIP_ORDER.map((id) => {
          const on = selected.includes(id);
          return (
            <button
              key={id}
              type="button"
              role="checkbox"
              aria-checked={on}
              data-testid={'cover-platform-chip-' + id}
              data-checked={on ? 'true' : 'false'}
              onClick={() => toggle(id)}
              style={{
                fontSize: 12,
                lineHeight: '20px',
                padding: '0 10px',
                borderRadius: 12,
                cursor: 'pointer',
                background: on ? theme.softBg : 'transparent',
                color: on ? theme.accent : theme.textSecondary,
                border: '1px solid ' + (on ? theme.accent : theme.panelBorder),
                fontWeight: on ? 600 : 400,
              }}
            >
              {getPlatform(id).name}
            </button>
          );
        })}
      </div>

      {canvas ? (
        <>
          <div
            data-testid="cover-canvas-reason"
            style={{ marginTop: 10, padding: '8px 10px', background: theme.softBg, borderRadius: 8 }}
          >
            <Text style={{ display: 'block', fontSize: 10, color: theme.textSecondary, marginBottom: 4 }}>
              {COVER_CANVAS_REASON_LABEL}
            </Text>
            {/* 理由原样显示：不压缩、不改写 */}
            <Text data-testid="cover-canvas-reason-text" style={{ fontSize: 11, color: theme.textPrimary, lineHeight: 1.7 }}>
              {canvas.reason}
            </Text>
          </div>
          <Text
            data-testid="cover-canvas-follow"
            style={{ display: 'block', marginTop: 6, fontSize: 11, color: theme.textSecondary, lineHeight: 1.6 }}
          >
            {COVER_CANVAS_FOLLOW(formatSize(canvas.width, canvas.height), ratioFromSize(canvas.width, canvas.height))}
          </Text>
        </>
      ) : (
        <Text data-testid="cover-platform-empty" style={{ display: 'block', marginTop: 8, fontSize: 10, color: theme.textSecondary }}>
          {COVER_PLATFORM_EMPTY_HINT}
        </Text>
      )}
    </div>
  );
};

export default CoverPlatformTargetsBlock;
