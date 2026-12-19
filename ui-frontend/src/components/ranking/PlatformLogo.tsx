import React from 'react';

const PLATFORM_ICON_MAP: Record<string, { src: string; alt: string }> = {
  fanqie: { src: '/platform-icons/fanqie.png', alt: '番茄小说' },
  qimao: { src: '/platform-icons/qimao.png', alt: '七猫中文网' },
  qidian: { src: '/platform-icons/qidian.png', alt: '起点中文网' },
  faloo: { src: '/platform-icons/faloo.png', alt: '飞卢小说' },
  jjwxc: { src: '/platform-icons/jjwxc.png', alt: '晋江文学城' },
  zhihu_yanyan: { src: '/platform-icons/zhihu_yanyan.png', alt: '知乎盐言故事' },
  yanyan: { src: '/platform-icons/zhihu_yanyan.png', alt: '知乎盐言故事' },
  // 红果短剧：官方应用图标（App Store 官方分发资产，北京笔墨留香科技有限公司）
  hongguo: { src: '/platform-icons/hongguo.png', alt: '红果短剧' },
};

interface PlatformLogoProps {
  platformId: string;
  size?: number;
  fallbackMark?: string;
}

export const PlatformLogo: React.FC<PlatformLogoProps> = ({
  platformId,
  size = 18,
  fallbackMark,
}) => {
  const key = (platformId || '').toLowerCase();
  const meta = PLATFORM_ICON_MAP[key];
  if (meta) {
    return (
      <img
        src={meta.src}
        alt={meta.alt}
        width={size}
        height={size}
        style={{
          width: size,
          height: size,
          borderRadius: Math.max(4, Math.round(size * 0.24)),
          objectFit: 'cover',
          flexShrink: 0,
          display: 'inline-block',
          verticalAlign: 'middle',
        }}
      />
    );
  }
  return (
    <span
      style={{
        width: size,
        height: size,
        borderRadius: Math.max(4, Math.round(size * 0.24)),
        background: 'var(--ds-accent)',
        color: 'var(--ds-text-inverse)',
        fontSize: Math.max(10, Math.round(size * 0.6)),
        fontWeight: 700,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        flexShrink: 0,
        lineHeight: 1,
      }}
    >
      {(fallbackMark || platformId || '?').slice(0, 1)}
    </span>
  );
};
