/**
 * PanelSidebarToggleIcon — VS Code 式「会话边栏收起/展开」图标
 *
 * 参照 VS Code 聊天面板「隐藏/显示智能体会话边栏」按钮的字形：
 * 圆角矩形外框 + 靠一侧的填充块；填充块代表对话列表/面板。
 * - 可见态：填充块实心（currentColor）
 * - 收起态：填充块变为低透明度虚线框，暗示「此处藏有可展开的列表」
 *
 * 三个 AI 面板（全局 / 孵化 / 创作）的对话列表收起按钮共用，
 * 保证同一套交互语言；按钮位置由各面板自行决定，本组件只管字形。
 */
import React from 'react';

export interface PanelSidebarToggleIconProps {
  /** 对话列表/面板位于容器的哪一侧（填充块所在侧） */
  panelSide: 'left' | 'right';
  /** 列表当前是否处于收起（隐藏）态 */
  hidden?: boolean;
  /** 像素尺寸，默认 15 */
  size?: number;
  style?: React.CSSProperties;
}

// 外框几何（viewBox 0 0 16 16）
const OUTER = { x: 1.75, y: 2.75, w: 12.5, h: 10.5 } as const;
// 填充块宽（与外框内缘留 0.55 间隙的视觉补偿后与分割线对齐）
const FILL_W = 4.75;

export const PanelSidebarToggleIcon: React.FC<PanelSidebarToggleIconProps> = ({
  panelSide,
  hidden = false,
  size = 15,
  style,
}) => {
  const fillX = panelSide === 'left' ? OUTER.x : OUTER.x + OUTER.w - FILL_W;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      aria-hidden="true"
      style={style}
    >
      {hidden ? (
        <rect
          x={fillX}
          y={OUTER.y}
          width={FILL_W}
          height={OUTER.h}
          rx={1.2}
          stroke="currentColor"
          strokeWidth={1}
          strokeDasharray="2 1.6"
          opacity={0.55}
        />
      ) : (
        <rect
          x={fillX}
          y={OUTER.y}
          width={FILL_W}
          height={OUTER.h}
          rx={1.2}
          fill="currentColor"
          opacity={0.92}
        />
      )}
      <rect
        x={OUTER.x}
        y={OUTER.y}
        width={OUTER.w}
        height={OUTER.h}
        rx={1.8}
        stroke="currentColor"
        strokeWidth={1.3}
      />
    </svg>
  );
};

export default PanelSidebarToggleIcon;
