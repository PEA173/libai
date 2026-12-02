/* ========================================
 * Design System V1 — FilledIcon（一级入口的实心图标）
 *
 * 与 <Icon> 的分工：<Icon> 只出 lucide 线框；实心版因为要「整块涂实 + 挖孔」，
 * 不是换 stroke-width 能得到的，所以单独一个渲染器，几何来自 ./filled.ts。
 *
 * 两条实现纪律：
 * ① 遮罩里只用 white / black 两个关键字，不写十六进制字面量 —— 它们不是主题色，
 *    是 mask 的亮度（白=留、黑=挖）；写成语义关键字也让「这不是配色」一眼可见，
 *    并且不会踩 verify_style.py 的硬编码颜色棘轮。
 * ② mask id 必须逐实例唯一（useId），否则同一页两个图标会共用第一张遮罩。
 * ======================================== */
import React, { useId } from 'react';
import {
  FILLED_ICON_GEOMETRY,
  type FilledCutout,
  type FilledIconKey,
  type FilledShape,
} from './filled';

export interface FilledIconProps extends Omit<React.SVGProps<SVGSVGElement>, 'name' | 'ref'> {
  /** 实心图标键（'book' | 'palette' | …） */
  name: FilledIconKey;
  /** 像素尺寸（默认 18；一级入口的图标位是 16） */
  size?: number;
}

/** 挖孔：圆按填充画，路径按描边画（宽度 = cut.width，缺省填充） */
function cutoutNode(cut: FilledCutout, i: number) {
  const s = cut.shape;
  if (s.kind === 'circle') {
    return <circle key={i} cx={s.cx} cy={s.cy} r={s.r} fill="black" stroke="none" />;
  }
  if (cut.width === undefined) {
    return <path key={i} d={s.d} fill="black" stroke="none" />;
  }
  return (
    <path
      key={i}
      d={s.d}
      fill="none"
      stroke="black"
      strokeWidth={cut.width}
      strokeLinecap={cut.cap ?? 'round'}
      strokeLinejoin="round"
    />
  );
}

/** 墨：fill / stroke 由父级 g 统一给（currentColor），这里只管形状 */
function inkNode(s: FilledShape, i: number) {
  return s.kind === 'circle'
    ? <circle key={i} cx={s.cx} cy={s.cy} r={s.r} />
    : <path key={i} d={s.d} />;
}

export const FilledIcon = React.memo(function FilledIcon({
  name,
  size = 18,
  className,
  ...rest
}: FilledIconProps) {
  const maskId = 'ds-filled-' + useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const geometry = FILLED_ICON_GEOMETRY[name];
  if (!geometry) return null;
  return (
    <svg
      {...rest}
      viewBox="0 0 24 24"
      width={size}
      height={size}
      aria-hidden="true"
      focusable="false"
      data-filled-icon={name}
      className={`ds-icon ds-icon-filled${className ? ' ' + className : ''}`}
    >
      <defs>
        <mask id={maskId} maskUnits="userSpaceOnUse" x="0" y="0" width="24" height="24">
          <rect x="-2" y="-2" width="28" height="28" fill="white" />
          {geometry.cutouts.map(cutoutNode)}
        </mask>
      </defs>
      <g
        fill="currentColor"
        stroke="currentColor"
        strokeWidth={geometry.strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
        mask={`url(#${maskId})`}
      >
        {geometry.ink.map(inkNode)}
      </g>
    </svg>
  );
});
