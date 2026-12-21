/**
 * StylePresetPicker —— 六大网文平台分组封面预设选择器
 *
 * 架构：组级规范（画布尺寸、安全区、零AI/字体登记红线） + 预设级配方（题材、底图视觉、排版字体）。
 *  - 顶部平台标签一键切换 6 大平台组（番茄 / 七猫 / 起点 / 飞卢 / 晋江 / 盐言）及自定义训练组；
 *  - 单行紧凑组级规范条 + 「?」悬停提示（不占版面）；
 *  - 每张预设卡片内置程序化 3:4 迷你封面预览（按底图类型 + 排版布局 + 装饰元素实时绘制）；
 *  - 支持紧凑横条与展开网格两种形态，以及按预设名 / 题材 / 字体 / 平台快速检索。
 */
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { Tooltip } from 'antd';
import { QuestionCircleOutlined } from '@ant-design/icons';
import type { CoverPlatformPresetSpec, CoverStylePreset } from '../../api/cover';
import { COVER_PRESET_PLATFORM_GROUPS, COVER_PRESET_PLATFORM_ORDER, coverPresetPlatformShortName } from '../../views/cover/coverPlatformSpecs';

export type StylePresetLike = CoverStylePreset & { visual?: string; usage?: string };

export const STYLE_PRESET_SEARCH_THRESHOLD = 12;
export const STYLE_PRESET_STRIP_LIMIT = 8;
export const STYLE_PRESET_STRIP_MAX_HEIGHT = 130;
export const STYLE_PRESET_STRIP_CARD_WIDTH = 86;
export const STYLE_PRESET_STRIP_CARD_HEIGHT = 112;
export const STYLE_PRESET_STRIP_THUMB_SIZE = 86;
export const STYLE_PRESET_STRIP_NAME_HEIGHT = 14;
const STRIP_MARGIN_TOP = 6;
const STRIP_PADDING_BOTTOM = 2;
const GRID_CARD_MIN_WIDTH = 116;

const FALLBACK_PALETTE = ['var(--ds-surface)', 'var(--ds-border)', 'var(--ds-text-secondary)'];

/* 平台分组顺序/短名来自 coverPlatformSpecs 注册表（唯一真源）：
   盐言/自定义为预设专用组（exportable=false），不参与 7 平台导出。 */
const PLATFORM_ORDER: readonly string[] = COVER_PRESET_PLATFORM_ORDER;

const PLATFORM_SHORT_FALLBACK: Record<string, string> = Object.fromEntries(
  PLATFORM_ORDER.map((id) => [id, coverPresetPlatformShortName(id)]),
);

export function stylePresetThumbnail(preset: CoverStylePreset): string {
  return (preset.thumbnail || preset.example_image || '').trim();
}

export function stylePresetVisual(preset: CoverStylePreset): string {
  return ((preset as StylePresetLike).visual || '').trim();
}

export function stylePresetCaption(preset: CoverStylePreset): string {
  const visual = stylePresetVisual(preset);
  if (visual) return visual;
  return (preset.label || preset.id || '风格预设') + '：用这套风格出图';
}

export function stylePresetAriaLabel(preset: CoverStylePreset): string {
  const label = (preset.label || preset.id || '风格预设').trim();
  const visual = stylePresetVisual(preset);
  return visual ? label + '：' + visual : label;
}

export function stylePresetTooltip(preset: CoverStylePreset): { description: string; usage: string } {
  const p = preset as StylePresetLike;
  return {
    description: (preset.description || '').trim(),
    usage: (p.usage || '').trim(),
  };
}

function paletteOf(preset: CoverStylePreset): string[] {
  const bg = preset.background;
  if (bg?.primary_color && bg?.secondary_color) {
    return [bg.primary_color, bg.secondary_color, bg.accent_color || bg.secondary_color];
  }
  const p = Array.isArray(preset.palette) ? preset.palette.filter((c) => typeof c === 'string' && c.trim()) : [];
  return p.length >= 2 ? p.slice(0, 3) : FALLBACK_PALETTE;
}

/** 清理示例书名中的 *高亮* 与 | 换行标记，返回短预览行 */
function previewTitleLines(preset: CoverStylePreset): string[] {
  const raw = (preset.typography?.sample_title || preset.label || '').replace(/\*/g, '');
  const parts = raw.split(/[|｜：:]/).map((s) => s.trim()).filter(Boolean);
  if (parts.length >= 2) {
    return [parts[0].slice(0, 6), parts[1].slice(0, 7)];
  }
  const single = (parts[0] || preset.label || '').slice(0, 7);
  return [single];
}

/**
 * 程序化迷你封面 SVG 预览（依据预设的 background.style_type + palette + typography.layout/decoration 渲染）
 * 全部色彩均由预设数据或设计令牌提供，不含硬编码字面量色值。
 */
function MiniCoverSvg({ preset, compact = false }: { preset: CoverStylePreset; compact?: boolean }) {
  const [c1, c2, c3] = paletteOf(preset);
  const bgType = preset.background?.style_type || 'dramatic_split';
  const typo = preset.typography;
  const layout = typo?.layout || 'top_center';
  const titleColor = typo?.title_color || 'var(--ds-text-on-brand)';
  const highlightColor = typo?.highlight_color || c3;
  const strokeColor = typo?.stroke_color && typo.stroke_color !== 'transparent' ? typo.stroke_color : 'none';
  const deco = typo?.decoration || 'none';
  const gradId = `cg-${preset.id.replace(/[^a-zA-Z0-9_-]/g, '')}-${compact ? 's' : 'g'}`;
  const glowId = `gg-${preset.id.replace(/[^a-zA-Z0-9_-]/g, '')}-${compact ? 's' : 'g'}`;
  const lines = previewTitleLines(preset);
  const isVertical = layout === 'vertical_right' || layout === 'vertical_center';
  const isFeilu = layout === 'feilu_multiline_top';
  const isBottom = layout === 'bottom_center';
  const isEditorial = layout === 'editorial_split';
  const isDiagonal = layout === 'diagonal_badge';

  const titleY = isBottom ? 112 : isFeilu ? 26 : layout === 'center_bold' ? 68 : isEditorial ? 44 : 30;
  const fontSize = compact ? (isVertical ? 11 : 10.5) : (isVertical ? 13 : isFeilu ? 10.5 : 12);

  return (
    <svg
      viewBox="0 0 120 160"
      width="100%"
      height="100%"
      preserveAspectRatio="xMidYMid slice"
      role="img"
      aria-label={preset.label + '（预设视觉预览）'}
      data-style-thumb="procedural"
      data-style-id={preset.id}
      style={{ display: 'block', width: '100%', height: '100%' }}
    >
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={c1} />
          <stop offset="100%" stopColor={c2} />
        </linearGradient>
        <radialGradient id={glowId} cx="58%" cy={isFeilu ? '74%' : '52%'} r="62%">
          <stop offset="0%" stopColor={c3} stopOpacity="0.62" />
          <stop offset="60%" stopColor={c3} stopOpacity="0.16" />
          <stop offset="100%" stopColor={c3} stopOpacity="0" />
        </radialGradient>
      </defs>

      {/* 基础底色渐变 */}
      <rect x="0" y="0" width="120" height="160" fill={`url(#${gradId})`} />

      {/* 按 style_type 渲染特征图形 */}
      {bgType === 'dramatic_split' && (
        <>
          <rect x="0" y="0" width="120" height="160" fill={`url(#${glowId})`} />
          <line x1="-10" y1="54" x2="130" y2="28" stroke={c3} strokeOpacity="0.35" strokeWidth="1.5" />
          <line x1="-10" y1="92" x2="130" y2="66" stroke={c3} strokeOpacity="0.22" strokeWidth="1" />
          <circle cx="82" cy="86" r="26" fill={c3} fillOpacity="0.16" />
        </>
      )}

      {bgType === 'epic_horizon' && (
        <>
          <rect x="0" y="0" width="120" height="160" fill={`url(#${glowId})`} />
          <circle cx="60" cy="86" r="24" fill={c3} fillOpacity="0.32" />
          <path d="M0 160 L0 112 Q34 90 66 108 Q96 86 120 104 L120 160 Z" fill={c1} fillOpacity="0.58" />
        </>
      )}

      {bgType === 'neon_dark' && (
        <>
          <rect x="0" y="0" width="120" height="160" fill={`url(#${glowId})`} />
          <circle cx="60" cy="116" r="28" fill="none" stroke={c3} strokeOpacity="0.55" strokeWidth="1.5" />
          <circle cx="60" cy="116" r="16" fill={c3} fillOpacity="0.2" />
          <rect x="0" y="0" width="120" height="66" fill={c1} fillOpacity="0.55" />
        </>
      )}

      {bgType === 'film_noir' && (
        <>
          <rect x="44" y="54" width="32" height="74" fill={c3} fillOpacity="0.2" />
          <line x1="44" y1="54" x2="44" y2="128" stroke={c3} strokeOpacity="0.7" strokeWidth="1.5" />
          <ellipse cx="60" cy="132" rx="36" ry="8" fill={c3} fillOpacity="0.18" />
        </>
      )}

      {bgType === 'watercolor_wash' && (
        <>
          <circle cx="28" cy="122" r="44" fill={c2} fillOpacity="0.55" />
          <circle cx="96" cy="40" r="34" fill={c3} fillOpacity="0.22" />
          <path d="M16 138 Q42 114 68 124" fill="none" stroke={c3} strokeOpacity="0.48" strokeWidth="1.2" />
          <circle cx="52" cy="118" r="3" fill={c3} fillOpacity="0.4" />
        </>
      )}

      {bgType === 'color_block_grid' && (
        <>
          <rect x="0" y="96" width="120" height="64" fill={c2} />
          <polygon points="0,84 120,68 120,98 0,104" fill={c3} fillOpacity="0.9" />
          <rect x="10" y="10" width="100" height="140" fill="none" stroke={c2} strokeOpacity="0.24" strokeWidth="1" />
        </>
      )}

      {bgType === 'surreal_minimal' && (
        <>
          <circle cx="60" cy="104" r="32" fill="none" stroke={c3} strokeOpacity="0.45" strokeWidth="1.2" strokeDasharray="3 3" />
          <circle cx="60" cy="104" r="14" fill={c3} fillOpacity="0.28" />
          <line x1="16" y1="104" x2="104" y2="104" stroke={titleColor} strokeOpacity="0.22" strokeWidth="0.8" />
        </>
      )}

      {bgType === 'macaron_doodle' && (
        <>
          <circle cx="24" cy="30" r="12" fill={c3} fillOpacity="0.24" />
          <circle cx="98" cy="128" r="18" fill={c2} fillOpacity="0.65" />
          <rect x="14" y="108" width="20" height="20" rx="5" fill="none" stroke={c3} strokeOpacity="0.45" strokeWidth="1.5" />
          <circle cx="94" cy="32" r="5" fill={c3} fillOpacity="0.55" />
        </>
      )}

      {bgType === 'ancient_book' && (
        <>
          <rect x="8" y="8" width="104" height="144" fill="none" stroke={c3} strokeOpacity="0.42" strokeWidth="1.2" />
          <rect x="12" y="12" width="96" height="136" fill="none" stroke={c3} strokeOpacity="0.22" strokeWidth="0.8" />
          <line x1="102" y1="8" x2="102" y2="152" stroke={titleColor} strokeOpacity="0.28" strokeWidth="0.9" strokeDasharray="4 4" />
        </>
      )}

      {bgType === 'editorial_paper' && (
        <>
          <polygon points="74,0 120,0 120,160 54,160" fill={c2} fillOpacity="0.45" />
          <rect x="14" y="100" width="92" height="1" fill={c3} fillOpacity="0.45" />
          <rect x="14" y="106" width="52" height="3" rx="1.5" fill={c3} fillOpacity="0.3" />
        </>
      )}

      {bgType === 'chinese_ink_snow' && (
        <>
          <path d="M0 160 L0 122 Q30 104 64 118 Q94 108 120 120 L120 160 Z" fill={c2} fillOpacity="0.55" />
          <circle cx="90" cy="116" r="8" fill={c3} fillOpacity="0.88" />
          <circle cx="24" cy="48" r="1.4" fill={titleColor} fillOpacity="0.45" />
          <circle cx="46" cy="30" r="1.2" fill={titleColor} fillOpacity="0.35" />
          <circle cx="88" cy="64" r="1.6" fill={titleColor} fillOpacity="0.4" />
        </>
      )}

      {/* 底部暗角底托（短剧/高点击率风格） */}
      {(deco === 'bottom_scrim' || isBottom) && (
        <rect x="0" y="96" width="120" height="64" fill={c1} fillOpacity="0.55" />
      )}

      {/* 飞卢顶部 42% 超长标题安全区视觉标识 */}
      {isFeilu && (
        <rect x="8" y="8" width="104" height="58" rx="4" fill={c1} fillOpacity="0.52" stroke={highlightColor} strokeOpacity="0.35" strokeWidth="0.8" />
      )}

      {/* 轻小说斜切标签条 */}
      {isDiagonal && (
        <g transform="rotate(-5 60 60)">
          <rect x="8" y="24" width="104" height="28" rx="4" fill={c3} fillOpacity="0.92" />
        </g>
      )}

      {/* 排版缩略示意文字 */}
      {isVertical ? (
        <g>
          <text
            x={layout === 'vertical_right' ? 88 : 60}
            y={30}
            fill={titleColor}
            fontSize={fontSize}
            fontWeight="700"
            textAnchor="middle"
            style={{ writingMode: 'vertical-rl', letterSpacing: 2 }}
          >
            {(lines[0] || '').slice(0, 5)}
          </text>
          {deco === 'seal_stamp' && (
            <rect
              x={layout === 'vertical_right' ? 82 : 54}
              y={114}
              width="12"
              height="12"
              rx="2"
              fill={c3}
              fillOpacity="0.92"
            />
          )}
        </g>
      ) : (
        <g>
          {lines.map((line, i) => (
            <text
              key={i}
              x={isEditorial ? 14 : 60}
              y={titleY + i * (fontSize + 4)}
              fill={i === 1 ? highlightColor : titleColor}
              stroke={strokeColor !== 'none' && (typo?.stroke_width ?? 0) >= 4 ? strokeColor : 'none'}
              strokeWidth={strokeColor !== 'none' && (typo?.stroke_width ?? 0) >= 4 ? 1.6 : 0}
              paintOrder="stroke"
              fontSize={fontSize}
              fontWeight="700"
              textAnchor={isEditorial ? 'start' : 'middle'}
            >
              {line}
            </text>
          ))}
          {deco === 'divider_line' && (
            <line
              x1={isEditorial ? 14 : 34}
              y1={titleY + lines.length * (fontSize + 4) - 4}
              x2={isEditorial ? 76 : 86}
              y2={titleY + lines.length * (fontSize + 4) - 4}
              stroke={highlightColor}
              strokeOpacity="0.7"
              strokeWidth="1.2"
            />
          )}
          {deco === 'seal_stamp' && (
            <rect x="96" y="16" width="11" height="11" rx="2" fill={c3} fillOpacity="0.9" />
          )}
        </g>
      )}
    </svg>
  );
}

/** 色卡回退占位（用于不含 background 配置的旧预设或自定义预设） */
function StyleThumbPlaceholder({ preset, small = false }: { preset: CoverStylePreset; small?: boolean }) {
  const palette = paletteOf(preset);
  const initial = (preset.label || preset.id || '?').trim().charAt(0) || '?';
  const gradient =
    palette.length >= 3
      ? 'linear-gradient(135deg, ' + palette[0] + ' 0%, ' + palette[1] + ' 55%, ' + palette[2] + ' 100%)'
      : 'linear-gradient(135deg, ' + palette[0] + ' 0%, ' + palette[1] + ' 100%)';
  return (
    <span
      data-style-thumb="placeholder"
      data-style-id={preset.id}
      role="img"
      aria-label={preset.label + '（风格色卡占位）'}
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        width: '100%',
        height: '100%',
        background: gradient,
        color: 'var(--ds-text-on-brand)',
        fontSize: small ? 16 : 13,
        fontWeight: 600,
        letterSpacing: 1,
      }}
    >
      {initial}
    </span>
  );
}

type ThumbVariant = 'grid' | 'strip' | 'trigger';

function StylePresetThumb({ preset, variant }: { preset: CoverStylePreset; variant: ThumbVariant }) {
  const [broken, setBroken] = useState(false);
  const src = stylePresetThumbnail(preset);
  const hasProcedural = Boolean(preset.background?.style_type);
  const portrait = variant === 'grid';
  const frameStyle: CSSProperties =
    variant === 'strip'
      ? { position: 'relative', display: 'block', width: '100%', flex: '0 0 auto', height: STYLE_PRESET_STRIP_THUMB_SIZE, overflow: 'hidden', background: 'var(--ds-surface)' }
      : { position: 'relative', display: 'block', width: '100%', aspectRatio: portrait ? '3 / 4' : '1 / 1', borderRadius: 6, overflow: 'hidden', background: 'var(--ds-surface)' };

  const modeBadge =
    variant === 'grid' && preset.asset_mode === 'pure_vector_typo'
      ? '零AI纯排'
      : variant === 'grid' && preset.asset_mode === 'editorial_minimal'
        ? '杂志极简'
        : '';

  return (
    <span style={frameStyle} data-testid={'style-preset-thumb-' + variant + '-' + preset.id}>
      {src && !broken ? (
        <img
          src={src}
          alt={preset.label}
          loading="lazy"
          data-style-thumb="image"
          data-style-id={preset.id}
          onError={() => setBroken(true)}
          style={{ width: '100%', height: '100%', objectFit: 'cover', objectPosition: 'center 30%', display: 'block' }}
        />
      ) : hasProcedural ? (
        <MiniCoverSvg preset={preset} compact={variant !== 'grid'} />
      ) : (
        <StyleThumbPlaceholder preset={preset} small={!portrait} />
      )}
      {modeBadge && (
        <span
          style={{
            position: 'absolute',
            top: 4,
            right: 4,
            padding: '1px 5px',
            borderRadius: 4,
            fontSize: 9,
            fontWeight: 600,
            lineHeight: '14px',
            background: preset.asset_mode === 'pure_vector_typo' ? 'var(--ds-success)' : 'var(--ds-accent)',
            color: 'var(--ds-text-on-brand)',
          }}
        >
          {modeBadge}
        </span>
      )}
    </span>
  );
}

/** 悬停提示：覆盖分类 + 视觉与排版配方 + 免费可商字体信息 */
function PresetTooltipBody({ preset }: { preset: CoverStylePreset }) {
  const tip = stylePresetTooltip(preset);
  const genres = Array.isArray(preset.genres) ? preset.genres : [];
  const fontName = preset.typography?.jinjiang_reg_name || preset.typography?.font_name;
  const fontBrand = preset.typography?.font_brand;
  const noAi = preset.platform_spec?.allow_ai === false;
  return (
    <span data-testid={'style-preset-tooltip-' + preset.id} style={{ display: 'block', maxWidth: 270, lineHeight: 1.5, fontSize: 12 }}>
      <span style={{ display: 'block', fontWeight: 600, marginBottom: 3 }}>
        {preset.platform_name ? `${preset.platform_name} · ` : ''}{preset.label}
      </span>
      {genres.length > 0 && (
        <span style={{ display: 'block', opacity: 0.9, marginBottom: 3 }}>
          覆盖分类：{genres.join(' / ')}
        </span>
      )}
      {tip.description && <span style={{ display: 'block', marginBottom: 3 }}>{tip.description}</span>}
      {fontName && (
        <span style={{ display: 'block', opacity: 0.85 }}>
          免费可商字体：{fontName}{fontBrand ? `（${fontBrand}）` : ''}
        </span>
      )}
      {noAi && (
        <span style={{ display: 'block', marginTop: 2, fontWeight: 600 }}>
          晋江规范：严禁 AI 生成底图，仅用纯排/矢量底纹
        </span>
      )}
      {!fontName && tip.usage && (
        <span style={{ display: 'block', opacity: 0.75 }} data-style-usage={preset.id}>
          {tip.usage}
        </span>
      )}
    </span>
  );
}

/** 平台组规范问号悬停内容 */
function PlatformSpecTooltip({ spec }: { spec: CoverPlatformPresetSpec }) {
  const rules = Array.isArray(spec.rules) ? spec.rules : [];
  return (
    <div style={{ maxWidth: 280, fontSize: 12, lineHeight: 1.55 }}>
      <div style={{ fontWeight: 600, marginBottom: 4 }}>
        {spec.name}{spec.tagline ? ` · ${spec.tagline}` : ''}
      </div>
      {spec.canvas && (
        <div style={{ opacity: 0.9, marginBottom: 4 }}>
          创作画布：{spec.canvas.width}×{spec.canvas.height}（{spec.canvas.aspect_ratio}）
          {spec.canvas.thumb_width ? ` · 缩略图压测 ${spec.canvas.thumb_width}×${spec.canvas.thumb_height}` : ''}
        </div>
      )}
      <div style={{ opacity: 0.9, marginBottom: 4 }}>
        {spec.export_spec?.exportable && spec.export_spec.width
          ? `平台导出：${spec.export_spec.width}×${spec.export_spec.height}（${spec.export_spec.aspect_ratio}）`
            + (spec.export_spec.max_bytes
              ? ` · ${spec.export_spec.max_bytes_strict ? '<' : '≤'}${spec.export_spec.max_bytes >= 1024 * 1024
                  ? `${Math.round(spec.export_spec.max_bytes / 1024 / 1024)}MB`
                  : `${Math.round(spec.export_spec.max_bytes / 1024)}KB`}`
              : '')
          : '仅风格预设，不在 7 平台一键导出内'}
      </div>
      {rules.map((r, idx) => (
        <div key={idx} style={{ opacity: 0.9 }}>• {r}</div>
      ))}
    </div>
  );
}

export interface StylePresetPickerProps {
  presets: CoverStylePreset[];
  value: string;
  onChange: (id: string) => void;
  defaultExpanded?: boolean;
  disabled?: boolean;
  /** 预设加载失败原因；给了就明示失败，不再一直显示「加载中」 */
  loadError?: string;
  onRetryLoad?: () => void;
}

export function StylePresetPicker({
  presets,
  value,
  onChange,
  defaultExpanded = false,
  disabled = false,
  loadError = '',
  onRetryLoad,
}: StylePresetPickerProps) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const [query, setQuery] = useState('');
  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const cardRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const pendingFocusRef = useRef<number | null>(null);

  const list = Array.isArray(presets) ? presets : [];
  const active = list.find((p) => p.id === value);

  // 按平台分组（仅当预设带 platform_id 时启用平台分组标签）
  const platformGroups = useMemo(() => {
    const hasPlatform = list.some((p) => Boolean(p.platform_id));
    if (!hasPlatform) return [];
    const map = new Map<string, { id: string; shortName: string; name: string; spec?: CoverPlatformPresetSpec; items: CoverStylePreset[] }>();
    // 7 个可导出平台常驻成标签：后端暂时没给某平台预设（如 17K/纵横）也要看得见、点得开，
    // 明示暂无预设，而不是整组静默消失让人以为不支持这个平台。
    for (const g of COVER_PRESET_PLATFORM_GROUPS) {
      if (g.exportable) map.set(g.id, { id: g.id, shortName: g.shortName, name: g.name, items: [] });
    }
    for (const p of list) {
      const pid = p.platform_id || 'custom';
      if (!map.has(pid)) {
        map.set(pid, {
          id: pid,
          shortName: p.platform_short_name || PLATFORM_SHORT_FALLBACK[pid] || p.platform_name || pid,
          name: p.platform_name || PLATFORM_SHORT_FALLBACK[pid] || pid,
          spec: p.platform_spec,
          items: [],
        });
      } else if (!map.get(pid)!.spec && p.platform_spec) {
        map.get(pid)!.spec = p.platform_spec;
        if (p.platform_name) map.get(pid)!.name = p.platform_name;
      }
      map.get(pid)!.items.push(p);
    }
    return Array.from(map.values()).sort((a, b) => {
      const ia = PLATFORM_ORDER.indexOf(a.id);
      const ib = PLATFORM_ORDER.indexOf(b.id);
      return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
    });
  }, [list]);

  const [activePlatform, setActivePlatform] = useState<string>(() => active?.platform_id || platformGroups[0]?.id || '');

  // 外部 value 变更时同步所属平台标签
  useEffect(() => {
    if (platformGroups.length === 0) return;
    if (active?.platform_id) {
      setActivePlatform(active.platform_id);
    } else if (!platformGroups.some((g) => g.id === activePlatform)) {
      setActivePlatform(platformGroups[0].id);
    }
  }, [active?.platform_id, platformGroups, activePlatform]);

  const currentGroup = useMemo(
    () => platformGroups.find((g) => g.id === activePlatform) || platformGroups[0] || null,
    [platformGroups, activePlatform],
  );

  // 当前展示的池子：有平台分组且未输入搜索词时只看当前平台组；输入搜索词时跨全平台检索
  const q = query.trim().toLowerCase();
  const scopedList = useMemo(() => {
    if (q) return list;
    return currentGroup ? currentGroup.items : list;
  }, [q, list, currentGroup]);

  const stripItems = scopedList.slice(0, STYLE_PRESET_STRIP_LIMIT);
  const needsSearch = list.length > STYLE_PRESET_SEARCH_THRESHOLD;

  const visible = useMemo(() => {
    if (!q) return scopedList;
    return list.filter((p) => {
      const hay = [
        p.label || '',
        p.platform_name || '',
        p.platform_short_name || '',
        ...(Array.isArray(p.genres) ? p.genres : []),
        p.typography?.font_name || '',
        stylePresetVisual(p),
        stylePresetTooltip(p).description,
        p.id || '',
      ]
        .join(' ')
        .toLowerCase();
      return hay.includes(q);
    });
  }, [scopedList, list, q]);

  const focusCard = useCallback((index: number) => {
    const el = cardRefs.current[index];
    if (el) el.focus();
  }, []);

  const handleSelect = useCallback(
    (id: string) => {
      onChange(id);
      setExpanded(false);
      triggerRef.current?.focus();
    },
    [onChange],
  );

  const onCardKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
      const last = visible.length - 1;
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
        event.preventDefault();
        focusCard(index >= last ? 0 : index + 1);
        return;
      }
      if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
        event.preventDefault();
        focusCard(index <= 0 ? last : index - 1);
        return;
      }
      if (event.key === 'Enter') {
        event.preventDefault();
        handleSelect(visible[index].id);
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        setExpanded(false);
        triggerRef.current?.focus();
      }
    },
    [focusCard, handleSelect, visible],
  );

  const onTriggerKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLButtonElement>) => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (expanded) {
          focusCard(0);
          return;
        }
        pendingFocusRef.current = 0;
        setExpanded(true);
      }
      if (event.key === 'Escape') {
        setExpanded(false);
      }
    },
    [expanded, focusCard],
  );

  useEffect(() => {
    if (!expanded) return;
    const pending = pendingFocusRef.current;
    if (pending === null) return;
    pendingFocusRef.current = null;
    focusCard(pending);
  }, [expanded, focusCard]);

  useEffect(() => {
    if (!expanded) return;
    const onDocMouseDown = (event: MouseEvent) => {
      const root = rootRef.current;
      if (root && event.target instanceof Node && !root.contains(event.target)) setExpanded(false);
    };
    document.addEventListener('mousedown', onDocMouseDown);
    return () => document.removeEventListener('mousedown', onDocMouseDown);
  }, [expanded]);

  useEffect(() => {
    cardRefs.current.length = visible.length;
  }, [visible.length]);

  const triggerLabel = active
    ? (active.platform_short_name ? `${active.platform_short_name} · ${active.label}` : active.label)
    : '选择平台封面预设';
  const triggerVisual = active ? stylePresetCaption(active) : '';

  const specBar = currentGroup?.spec && !q ? (
    <div
      data-testid="style-preset-group-spec"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 6,
        marginTop: 6,
        padding: '4px 8px',
        borderRadius: 6,
        fontSize: 11,
        background: currentGroup.spec.allow_ai === false ? 'var(--ds-error-soft)' : 'var(--ds-canvas-secondary)',
        border: currentGroup.spec.allow_ai === false ? '1px solid var(--ds-error)' : '1px solid var(--ds-border)',
        color: currentGroup.spec.allow_ai === false ? 'var(--ds-error)' : 'var(--ds-text-secondary)',
      }}
    >
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontWeight: 500 }}>
        {currentGroup.spec.allow_ai === false
          ? `${currentGroup.name} · 零AI纯排 · 导出 ${currentGroup.spec.export_spec?.width ?? 200}×${currentGroup.spec.export_spec?.height ?? 280} · 可登记字体`
          : currentGroup.spec.export_spec?.exportable && currentGroup.spec.export_spec.width
            ? `${currentGroup.name} · 导出 ${currentGroup.spec.export_spec.width}×${currentGroup.spec.export_spec.height}（${currentGroup.spec.export_spec.aspect_ratio}）`
            : `${currentGroup.name} · 仅风格预设，不在 7 平台导出内`}
      </span>
      <Tooltip title={<PlatformSpecTooltip spec={currentGroup.spec} />} placement="topRight">
        <QuestionCircleOutlined style={{ fontSize: 12, cursor: 'help', flexShrink: 0 }} />
      </Tooltip>
    </div>
  ) : null;

  const platformTabBar = platformGroups.length > 0 ? (
    <div
      data-testid="style-preset-platform-tabs"
      role="tablist"
      aria-label="选择平台预设组"
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: 4,
        marginTop: 6,
      }}
    >
      {platformGroups.map((g) => {
        const isCurrent = g.id === currentGroup?.id && !q;
        const isJinjiang = g.id === 'jinjiang';
        return (
          <button
            key={g.id}
            type="button"
            role="tab"
            aria-selected={isCurrent}
            data-testid={'style-preset-platform-tab-' + g.id}
            onClick={() => {
              setQuery('');
              setActivePlatform(g.id);
            }}
            style={{
              padding: '2px 8px',
              borderRadius: 6,
              fontSize: 11,
              fontWeight: isCurrent ? 600 : 500,
              lineHeight: '18px',
              cursor: 'pointer',
              border: isCurrent
                ? `1px solid ${isJinjiang ? 'var(--ds-success)' : 'var(--ds-accent)'}`
                : '1px solid var(--ds-border)',
              background: isCurrent
                ? (isJinjiang ? 'var(--ds-success-soft)' : 'var(--ds-accent)')
                : 'var(--ds-surface)',
              color: isCurrent
                ? (isJinjiang ? 'var(--ds-success)' : 'var(--ds-text-on-brand)')
                : 'var(--ds-text-secondary)',
            }}
          >
            {g.shortName}
            <span style={{ opacity: 0.72, marginLeft: 3, fontSize: 10 }}>{g.items.length}</span>
          </button>
        );
      })}
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        style={{
          marginLeft: 'auto',
          padding: '2px 8px',
          borderRadius: 6,
          fontSize: 11,
          lineHeight: '18px',
          cursor: 'pointer',
          border: '1px dashed var(--ds-border)',
          background: 'transparent',
          color: 'var(--ds-accent)',
          fontWeight: 500,
        }}
      >
        {expanded ? '收起网格' : `展开全部 ${list.length} 套`}
      </button>
    </div>
  ) : null;

  return (
    <div ref={rootRef} data-testid="style-preset-picker" style={{ minWidth: 0, maxWidth: '100%' }}>
      {/* 当前选中触发条 */}
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        data-testid="style-preset-trigger"
        data-selected-style={active?.id || ''}
        aria-haspopup="listbox"
        aria-expanded={expanded}
        aria-label={'当前风格：' + (active ? stylePresetAriaLabel(active) : triggerLabel)}
        onClick={() => setExpanded((v) => !v)}
        onKeyDown={onTriggerKeyDown}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          width: '100%',
          minWidth: 0,
          padding: '3px 8px 3px 3px',
          border: '1px solid var(--ds-border)',
          borderRadius: 8,
          background: 'var(--ds-surface)',
          color: 'var(--ds-text-primary)',
          cursor: disabled ? 'not-allowed' : 'pointer',
          textAlign: 'left',
        }}
      >
        <span data-testid="style-preset-trigger-thumb" style={{ width: 28, flexShrink: 0, display: 'block' }}>
          {active ? (
            <StylePresetThumb preset={active} variant="trigger" />
          ) : (
            <span
              data-style-thumb="placeholder"
              style={{ display: 'block', width: '100%', aspectRatio: '1 / 1', borderRadius: 6, background: 'var(--ds-border)' }}
            />
          )}
        </span>
        <span style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
          <span
            data-testid="style-preset-trigger-label"
            style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontSize: 12.5, fontWeight: 600 }}
          >
            {triggerLabel}
          </span>
          {triggerVisual && (
            <span
              data-testid="style-preset-trigger-visual"
              style={{
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                fontSize: 10,
                lineHeight: '13px',
                color: 'var(--ds-text-secondary)',
              }}
            >
              {triggerVisual}
            </span>
          )}
        </span>
        <span
          data-testid="style-preset-trigger-caret"
          aria-hidden="true"
          style={{ flexShrink: 0, fontSize: 10, color: 'var(--ds-text-secondary)' }}
        >
          {expanded ? '▲' : '▼'}
        </span>
      </button>

      {list.length === 0 && (
        <div data-testid="style-preset-empty" style={{ marginTop: 6, fontSize: 11, color: loadError ? 'var(--ds-error)' : 'var(--ds-text-secondary)' }}>
          {loadError ? (
            <>
              风格预设没加载出来（{loadError}），不是没有预设。
              {onRetryLoad && (
                <button type="button" onClick={onRetryLoad} style={{ marginLeft: 6, padding: '1px 8px', borderRadius: 6, border: '1px solid var(--ds-border)', background: 'var(--ds-surface)', color: 'var(--ds-accent)', cursor: 'pointer', fontSize: 11 }}>
                  重新加载
                </button>
              )}
            </>
          ) : '风格预设加载中，请稍候'}
        </div>
      )}

      {list.length > 0 && !q && currentGroup && currentGroup.items.length === 0 && (
        <div data-testid="style-preset-group-empty" style={{ marginTop: 6, fontSize: 11, color: 'var(--ds-text-secondary)' }}>
          {currentGroup.name}暂时没有专属风格预设；导出尺寸和体积仍按该平台规格走，可以先用其它平台的预设或手动排版。
        </div>
      )}

      {/* 平台切换条 + 组级规范单行条 */}
      {list.length > 0 && platformTabBar}
      {list.length > 0 && specBar}

      {/* 收起态：当前平台横向紧凑条 */}
      {!expanded && list.length > 0 && (
        <div style={{ position: 'relative' }}>
        <div
          data-testid="style-preset-strip"
          role="listbox"
          aria-label="风格预设"
          data-count={stripItems.length + 1}
          style={{
            display: 'flex',
            flexWrap: 'nowrap',
            alignItems: 'flex-start',
            gap: 6,
            marginTop: STRIP_MARGIN_TOP,
            maxHeight: STYLE_PRESET_STRIP_MAX_HEIGHT,
            overflowX: 'auto',
            overflowY: 'hidden',
            paddingBottom: STRIP_PADDING_BOTTOM,
            minWidth: 0,
            maxWidth: '100%',
            boxSizing: 'border-box',
            maskImage: 'linear-gradient(to right, black calc(100% - 28px), transparent)',
            WebkitMaskImage: 'linear-gradient(to right, black calc(100% - 28px), transparent)',
          }}
        >
          {stripItems.map((preset) => {
            const selected = preset.id === value;
            return (
              <Tooltip key={preset.id} title={<PresetTooltipBody preset={preset} />} placement="top" mouseEnterDelay={0.15}>
                <button
                  type="button"
                  role="option"
                  aria-selected={selected}
                  aria-label={stylePresetAriaLabel(preset)}
                  data-testid={'style-preset-strip-card-' + preset.id}
                  data-style-id={preset.id}
                  data-selected={selected ? 'true' : 'false'}
                  onClick={() => onChange(preset.id)}
                  style={{
                    flex: '0 0 auto',
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'stretch',
                    width: STYLE_PRESET_STRIP_CARD_WIDTH,
                    height: STYLE_PRESET_STRIP_CARD_HEIGHT,
                    boxSizing: 'border-box',
                    padding: 0,
                    overflow: 'hidden',
                    borderRadius: 8,
                    textAlign: 'left',
                    cursor: 'pointer',
                    background: selected ? 'var(--ds-accent-soft)' : 'var(--ds-surface)',
                    border: selected ? '1px solid var(--ds-accent)' : '1px solid var(--ds-border)',
                    boxShadow: selected ? '0 0 0 1px var(--ds-accent)' : 'none',
                    color: 'var(--ds-text-primary)',
                  }}
                >
                  <StylePresetThumb preset={preset} variant="strip" />
                  <span
                    data-testid={'style-preset-strip-name-' + preset.id}
                    style={{
                      boxSizing: 'border-box',
                      padding: '4px 4px 2px',
                      fontSize: 10.5,
                      lineHeight: '14px',
                      fontWeight: selected ? 600 : 500,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {preset.label}
                  </span>
                </button>
              </Tooltip>
            );
          })}
          <button
            type="button"
            data-testid="style-preset-show-all"
            aria-label={'查看全部 ' + list.length + ' 个风格'}
            aria-expanded={false}
            aria-haspopup="listbox"
            onClick={() => setExpanded(true)}
            style={{
              flex: '0 0 auto',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 3,
              width: STYLE_PRESET_STRIP_CARD_WIDTH,
              height: STYLE_PRESET_STRIP_CARD_HEIGHT,
              boxSizing: 'border-box',
              padding: 4,
              borderRadius: 8,
              border: '1px dashed var(--ds-border)',
              background: 'transparent',
              color: 'var(--ds-text-secondary)',
              cursor: 'pointer',
              fontSize: 11,
            }}
          >
            <span aria-hidden="true" style={{ fontSize: 15 }}>⌄</span>
            <span>展开全部</span>
          </button>
        </div>
        <span
          aria-hidden="true"
          data-testid="style-preset-strip-scroll-hint"
          style={{
            position: 'absolute', right: 2, top: '42%', pointerEvents: 'none',
            fontSize: 14, color: 'var(--ds-text-secondary)',
            textShadow: '0 0 4px var(--ds-surface)',
          }}
        >
          ›
        </span>
        </div>
      )}

      {/* 展开态：当前平台完整网格 + 跨平台检索 */}
      {expanded && list.length > 0 && (
        <div style={{ marginTop: 6, minWidth: 0, maxWidth: '100%' }}>
          {needsSearch && (
            <input
              type="search"
              data-testid="style-preset-search"
              aria-label="按名称或分类筛选风格"
              placeholder={`搜索预设、分类或字体（共 ${list.length} 套）`}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              style={{
                width: '100%',
                boxSizing: 'border-box',
                marginBottom: 6,
                padding: '5px 8px',
                fontSize: 12,
                borderRadius: 6,
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-surface)',
                color: 'var(--ds-text-primary)',
              }}
            />
          )}

          <div
            role="listbox"
            aria-label="风格预设"
            data-testid="style-preset-grid"
            data-count={visible.length}
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(' + GRID_CARD_MIN_WIDTH + 'px, 1fr))',
              gap: 8,
              width: '100%',
              minWidth: 0,
              boxSizing: 'border-box',
            }}
          >
            {visible.map((preset, index) => {
              const selected = preset.id === value;
              const genres = Array.isArray(preset.genres) ? preset.genres : [];
              return (
                <Tooltip key={preset.id} title={<PresetTooltipBody preset={preset} />} placement="top" mouseEnterDelay={0.15}>
                  <button
                    ref={(el) => {
                      cardRefs.current[index] = el;
                    }}
                    type="button"
                    role="option"
                    aria-selected={selected}
                    aria-label={stylePresetAriaLabel(preset)}
                    tabIndex={0}
                    data-testid={'style-preset-card-' + preset.id}
                    data-style-id={preset.id}
                    data-selected={selected ? 'true' : 'false'}
                    onClick={() => handleSelect(preset.id)}
                    onKeyDown={(event) => onCardKeyDown(event, index)}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 5,
                      minWidth: 0,
                      padding: 5,
                      borderRadius: 8,
                      textAlign: 'left',
                      cursor: 'pointer',
                      background: selected ? 'var(--ds-accent-soft)' : 'var(--ds-surface)',
                      border: selected ? '1px solid var(--ds-accent)' : '1px solid var(--ds-border)',
                      boxShadow: selected ? '0 0 0 1px var(--ds-accent)' : 'none',
                      color: 'var(--ds-text-primary)',
                    }}
                  >
                    <StylePresetThumb preset={preset} variant="grid" />
                    <span
                      data-testid={'style-preset-name-' + preset.id}
                      style={{
                        fontSize: 11.5,
                        fontWeight: selected ? 600 : 500,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 2,
                      }}
                    >
                      {selected && (
                        <span data-testid={'style-preset-check-' + preset.id} aria-hidden="true">
                          ✓
                        </span>
                      )}
                      {preset.label}
                    </span>
                    {genres.length > 0 ? (
                      <span
                        data-testid={'style-preset-caption-' + preset.id}
                        style={{
                          display: 'flex',
                          flexWrap: 'wrap',
                          gap: 3,
                        }}
                      >
                        {genres.slice(0, 2).map((g) => (
                          <span
                            key={g}
                            style={{
                              fontSize: 9.5,
                              lineHeight: '14px',
                              padding: '0 4px',
                              borderRadius: 3,
                              background: 'var(--ds-canvas-secondary)',
                              color: 'var(--ds-text-secondary)',
                            }}
                          >
                            {g}
                          </span>
                        ))}
                        {genres.length > 2 && (
                          <span style={{ fontSize: 9.5, lineHeight: '14px', color: 'var(--ds-text-tertiary)' }}>
                            +{genres.length - 2}
                          </span>
                        )}
                      </span>
                    ) : (
                      <span
                        data-testid={'style-preset-caption-' + preset.id}
                        style={{
                          fontSize: 10,
                          lineHeight: 1.35,
                          color: 'var(--ds-text-secondary)',
                          display: '-webkit-box',
                          WebkitLineClamp: 2,
                          WebkitBoxOrient: 'vertical',
                          overflow: 'hidden',
                        }}
                      >
                        {stylePresetCaption(preset)}
                      </span>
                    )}
                  </button>
                </Tooltip>
              );
            })}
          </div>

          {visible.length === 0 && (
            <div data-testid="style-preset-no-match" style={{ fontSize: 11, color: 'var(--ds-text-secondary)', padding: '6px 0' }}>
              没有匹配的预设，换个关键字试试
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default StylePresetPicker;
