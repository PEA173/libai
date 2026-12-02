/**
 * ProviderAvatar — 统一的 AI 供应商头像组件
 *
 * 加载策略：
 * 1. 优先通过 Lobe Icons CDN 加载官方矢量 SVG（高清晰度、支持深色模式自适应）
 * 2. CDN 加载失败时自动回退到 emoji 系统（品牌色背景 + emoji 居中）
 * 3. 无 CDN 的供应商（local/custom/openai_compatible）直接使用 emoji 降级
 *
 * 品牌合规：
 * - SVG 通过 CDN 动态加载，颜色由 Lobe Icons 官方提供
 * - 容器 flex-shrink:0 防止变形
 * - 未知 provider 回退为灰色默认头像
 */

import React, { useState, useEffect, useMemo } from 'react';
import { getProviderLogo, getProviderCdnUrl } from '@/utils/providerLogos';

export interface ProviderAvatarProps {
  /** 供应商标识，如 'meituan' / 'deepseek' / 'openai' / 'google' / 'ollama' / 'local' 等 */
  provider: string;
  /** 头像尺寸（像素），默认 24 */
  size?: number;
  /** 是否显示圆形边框背景（用于大卡片场景），默认 false */
  withBorder?: boolean;
  /** 自定义 className */
  className?: string;
  /** 自定义 style */
  style?: React.CSSProperties;
}

export const ProviderAvatar: React.FC<ProviderAvatarProps> = ({
  provider,
  size = 24,
  withBorder = false,
  className,
  style,
}) => {
  const cdnUrl = useMemo(() => getProviderCdnUrl(provider), [provider]);
  const logo = useMemo(() => getProviderLogo(provider), [provider]);

  // CDN 图片是否加载失败 — 失败后回退到 emoji
  const [imgError, setImgError] = useState(false);

  // provider 变化时重置错误状态
  useEffect(() => {
    setImgError(false);
  }, [provider]);

  const containerStyle: React.CSSProperties = {
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
    width: size,
    height: size,
    borderRadius: '50%',
    overflow: 'hidden',
    ...(withBorder ? { border: '1px solid var(--ds-border)', background: 'var(--ds-surface-card)' } : {}),
    ...style,
  };

  // 有 CDN URL 且图片未出错 → 优先加载官方 SVG
  if (cdnUrl && !imgError) {
    return (
      <span className={className} style={containerStyle}>
        <img
          src={cdnUrl}
          alt={provider}
          width={size}
          height={size}
          style={{
            width: size,
            height: size,
            objectFit: 'contain',
            display: 'block',
          }}
          onError={() => setImgError(true)}
          loading="lazy"
        />
      </span>
    );
  }

  // 回退到 emoji 系统（品牌色背景 + emoji 居中）
  return (
    <span
      className={className}
      style={{
        ...containerStyle,
        background: logo.color,
        fontSize: size * 0.5,
        lineHeight: 1,
      }}
      title={provider}
    >
      {logo.emoji}
    </span>
  );
};

export default ProviderAvatar;
