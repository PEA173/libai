/**
 * 3D 球形人物关系图谱配色令牌（Three.js WebGL 场景唯一色源，浅/深双主题同步）。
 * 与 CSS design-system 保持分离：WebGL 材质/Canvas 贴图只能接收标准颜色字面量，
 * 集中收敛于 tokens 目录避免组件内散落硬编码色值。
 */

export interface Graph3DSceneTheme {
  bg: string;
  sphereWire: string;
  sphereWireOpacity: number;
  showStars: boolean;
  starColor: string;
  linkMuted: string;
  linkDimmed: string;
  linkBaseOpacity: number;
  linkMutedOpacity: number;
  labelText: string;
  labelMuted: string;
  labelBg: string;
  labelFocusBg: string;
  labelBorder: string;
  hudBg: string;
  hudBorder: string;
  hudText: string;
  hudSubText: string;
  protagonistRing: string;
  antagonistRing: string;
  selectedRing: string;
  ambientIntensity: number;
  emissiveBase: number;
  emissiveFocus: number;
  emissiveDim: number;
  useAdditiveGlow: boolean;
}

export const GRAPH3D_THEMES: Record<'dark' | 'light', Graph3DSceneTheme> = {
  dark: {
    bg: '#070b14',
    sphereWire: '#38bdf8',
    sphereWireOpacity: 0.07,
    showStars: true,
    starColor: '#cbd5e1',
    linkMuted: '#64748b',
    linkDimmed: '#334155',
    linkBaseOpacity: 0.56,
    linkMutedOpacity: 0.24,
    labelText: '#f8fafc',
    labelMuted: '#94a3b8',
    labelBg: 'rgba(15, 23, 42, 0.80)',
    labelFocusBg: 'rgba(15, 23, 42, 0.96)',
    labelBorder: 'rgba(148, 163, 184, 0.28)',
    hudBg: 'rgba(15, 23, 42, 0.80)',
    hudBorder: 'rgba(148, 163, 184, 0.22)',
    hudText: '#e2e8f0',
    hudSubText: '#94a3b8',
    protagonistRing: '#fbbf24',
    antagonistRing: '#f43f5e',
    selectedRing: '#38bdf8',
    ambientIntensity: 0.95,
    emissiveBase: 0.72,
    emissiveFocus: 1.25,
    emissiveDim: 0.16,
    useAdditiveGlow: true,
  },
  light: {
    bg: '#f5f7fb',
    sphereWire: '#94a3b8',
    sphereWireOpacity: 0.16,
    showStars: false,
    starColor: '#cbd5e1',
    linkMuted: '#94a3b8',
    linkDimmed: '#cbd5e1',
    linkBaseOpacity: 0.68,
    linkMutedOpacity: 0.34,
    labelText: '#0f172a',
    labelMuted: '#64748b',
    labelBg: 'rgba(255, 255, 255, 0.92)',
    labelFocusBg: 'rgba(255, 255, 255, 0.99)',
    labelBorder: 'rgba(15, 23, 42, 0.14)',
    hudBg: 'rgba(255, 255, 255, 0.88)',
    hudBorder: 'rgba(15, 23, 42, 0.12)',
    hudText: '#0f172a',
    hudSubText: '#475569',
    protagonistRing: '#d97706',
    antagonistRing: '#e11d48',
    selectedRing: '#2563eb',
    ambientIntensity: 1.15,
    emissiveBase: 0.22,
    emissiveFocus: 0.45,
    emissiveDim: 0.06,
    useAdditiveGlow: false,
  },
};

/** 兼容旧引用的默认暗色常量别名 */
export const GRAPH3D_SCENE = {
  ...GRAPH3D_THEMES.dark,
  darkBg: GRAPH3D_THEMES.dark.bg,
  lightBg: GRAPH3D_THEMES.light.bg,
  transparent: 'rgba(0, 0, 0, 0)',
} as const;

/** 按当前主题取场景令牌（形状与 GRAPH3D_SCENE 一致） */
export function graph3dScene(isDark: boolean): typeof GRAPH3D_SCENE {
  return {
    ...(isDark ? GRAPH3D_THEMES.dark : GRAPH3D_THEMES.light),
    darkBg: GRAPH3D_THEMES.dark.bg,
    lightBg: GRAPH3D_THEMES.light.bg,
    transparent: 'rgba(0, 0, 0, 0)',
  };
}

/** 深色主题势力色盘（深空背景下发色通透） */
export const GRAPH3D_FACTION_PALETTE = [
  '#38bdf8', // 天青蓝
  '#f59e0b', // 琥珀金
  '#fb7185', // 珊瑚红
  '#34d399', // 翡翠绿
  '#a78bfa', // 星云紫
  '#2dd4bf', // 碧玉青
  '#f97316', // 炽焰橙
  '#60a5fa', // 钴蓝
  '#e879f9', // 紫玫粉
  '#a3e635', // 荧光柠
] as const;

/** 浅色主题势力色盘（浅底上浓郁醒目、对比度达标） */
export const GRAPH3D_FACTION_PALETTE_LIGHT = [
  '#0284c7', // 深天蓝
  '#d97706', // 暖琥珀
  '#e11d48', // 绯红
  '#059669', // 翠绿
  '#7c3aed', // 绛紫
  '#0d9488', // 黛青
  '#ea580c', // 朱橙
  '#2563eb', // 宝蓝
  '#c026d3', // 梅紫
  '#65a30d', // 苔绿
] as const;

export const GRAPH3D_ROLE_COLORS = {
  protagonist: '#fbbf24',
  antagonist: '#f43f5e',
  default: '#94a3b8',
} as const;

export const GRAPH3D_ROLE_COLORS_LIGHT = {
  protagonist: '#d97706',
  antagonist: '#e11d48',
  default: '#64748b',
} as const;

export const GRAPH3D_RELATION_COLORS: Record<string, string> = {
  hostile: '#f43f5e',
  ally: '#38bdf8',
  family: '#34d399',
  intimate: '#fb923c',
  mentor: '#a78bfa',
  hierarchical: '#94a3b8',
  social: '#2dd4bf',
  other: '#64748b',
};

export const GRAPH3D_RELATION_COLORS_LIGHT: Record<string, string> = {
  hostile: '#e11d48',
  ally: '#0284c7',
  family: '#059669',
  intimate: '#ea580c',
  mentor: '#7c3aed',
  hierarchical: '#64748b',
  social: '#0d9488',
  other: '#94a3b8',
};

export function hashString(input: string): number {
  let h = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export function factionColorOf(faction?: string, role?: string, isDark = true): string {
  const palette = isDark ? GRAPH3D_FACTION_PALETTE : GRAPH3D_FACTION_PALETTE_LIGHT;
  const roles = isDark ? GRAPH3D_ROLE_COLORS : GRAPH3D_ROLE_COLORS_LIGHT;
  const f = String(faction || '').trim();
  if (f && f !== '未分势力' && f !== '未知' && f !== '无') {
    return palette[hashString(f) % palette.length];
  }
  if (role === '主角') return roles.protagonist;
  if (role === '反派') return roles.antagonist;
  return roles.default;
}
