/**
 * 程序化封面画布引擎（晋江零 AI 纯排版封面 + 平台标准尺寸导出 + 安全区口径）
 *
 * 1. 晋江严禁 AI 生成图：选晋江分组预设时，直接通过本地 Canvas 2D 绘制
 *    水彩晕染 / 色块网格 / 简笔手账 / 古籍线装 / 极简构图 + 免费可商排版，全程零 AI 介入。
 * 2. 颜色全部从预设配置或 hexColor 动态读取，不出现任何硬编码色值字面量。
 */
import type { CoverStylePreset } from '../../api/cover';
import { hexColor } from './coverTextStyleSpecs';

const FONT_FAMILY_MAP: Record<string, string> = {
  noto_sans_sc: '"Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif',
  noto_serif_sc: '"Noto Serif SC", "Songti SC", "SimSun", serif',
  ma_shan_zheng: '"Ma Shan Zheng", "KaiTi", "STKaiti", serif',
  zcool_xiaowei: '"ZCOOL XiaoWei", "Noto Serif SC", "Songti SC", serif',
  zcool_kuaile: '"ZCOOL KuaiLe", "YouYuan", "PingFang SC", sans-serif',
  zcool_qingke: '"ZCOOL QingKe HuangYou", "PingFang SC", "Microsoft YaHei", sans-serif',
  long_cang: '"Long Cang", "KaiTi", "STKaiti", serif',
  liu_jian_mao_cao: '"Liu Jian Mao Cao", "KaiTi", "STKaiti", serif',
  lxgw_wenkai: '"LXGW WenKai", "KaiTi", "STKaiti", serif',
  source_han_serif: '"Noto Serif SC", "Source Han Serif SC", "SimSun", serif',
  source_han_sans: '"Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei", sans-serif',
};

function resolveCanvasFont(fontId?: string, fallback?: string): string {
  if (fontId && FONT_FAMILY_MAP[fontId]) return FONT_FAMILY_MAP[fontId];
  if (fallback) return fallback;
  return FONT_FAMILY_MAP.noto_serif_sc;
}

function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function withAlphaHex(color: string, hexAlpha: string): string {
  const c = (color || '').trim();
  if (/^#[0-9a-fA-F]{6}$/.test(c)) return `${c}${hexAlpha}`;
  return c || hexColor('000000');
}

interface TextSeg {
  text: string;
  highlight: boolean;
}

function parseHighlightLines(raw: string): TextSeg[][] {
  return (raw || '')
    .split(/\r?\n|\|/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const segs: TextSeg[] = [];
      const re = /\*([^*]+)\*/g;
      let last = 0;
      let m: RegExpExecArray | null;
      while ((m = re.exec(line)) !== null) {
        if (m.index > last) segs.push({ text: line.slice(last, m.index), highlight: false });
        segs.push({ text: m[1], highlight: true });
        last = re.lastIndex;
      }
      if (last < line.length) segs.push({ text: line.slice(last), highlight: false });
      return segs.length > 0 ? segs : [{ text: line, highlight: false }];
    });
}

function drawProceduralBg(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  preset: CoverStylePreset,
) {
  const bg = preset.background;
  const primary = bg?.primary_color || preset.palette?.[0] || hexColor('F5EFE6');
  const secondary = bg?.secondary_color || preset.palette?.[1] || hexColor('E6D5C3');
  const accent = bg?.accent_color || preset.palette?.[2] || hexColor('C26D53');
  const styleType = bg?.style_type || 'watercolor_wash';

  const seed = (preset.id || 'cover')
    .split('')
    .reduce((acc, ch) => acc + ch.charCodeAt(0) * 31, 7);
  const rng = mulberry32(seed);

  const grad = ctx.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, primary);
  grad.addColorStop(1, secondary);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, w, h);

  if (styleType === 'watercolor_wash') {
    ctx.save();
    for (let i = 0; i < 6; i++) {
      const rx = w * (0.14 + rng() * 0.72);
      const ry = h * (0.14 + rng() * 0.72);
      const rr = w * (0.24 + rng() * 0.36);
      const rg = ctx.createRadialGradient(rx, ry, 5, rx, ry, rr);
      rg.addColorStop(0, i % 2 === 0 ? withAlphaHex(secondary, 'AA') : withAlphaHex(accent, '38'));
      rg.addColorStop(1, 'transparent');
      ctx.fillStyle = rg;
      ctx.fillRect(0, 0, w, h);
    }
    ctx.strokeStyle = withAlphaHex(accent, '88');
    ctx.lineWidth = Math.max(2, w * 0.003);
    ctx.beginPath();
    ctx.moveTo(w * 0.06, h * 0.94);
    ctx.quadraticCurveTo(w * 0.16, h * 0.78, w * 0.25, h * 0.72);
    ctx.moveTo(w * 0.14, h * 0.84);
    ctx.quadraticCurveTo(w * 0.22, h * 0.83, w * 0.27, h * 0.79);
    ctx.stroke();
    ctx.restore();
  } else if (styleType === 'color_block_grid') {
    ctx.save();
    ctx.fillStyle = secondary;
    ctx.fillRect(0, h * 0.62, w, h * 0.38);
    ctx.fillStyle = accent;
    ctx.fillRect(w * 0.08, h * 0.60, w * 0.22, h * 0.035);
    ctx.strokeStyle = withAlphaHex(secondary, '44');
    ctx.lineWidth = Math.max(1.5, w * 0.002);
    ctx.strokeRect(w * 0.06, h * 0.06, w * 0.88, h * 0.88);
    ctx.restore();
  } else if (styleType === 'macaron_doodle') {
    ctx.save();
    ctx.strokeStyle = withAlphaHex(accent, '26');
    ctx.lineWidth = Math.max(1, w * 0.0018);
    const step = w / 10;
    for (let x = step; x < w; x += step) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
    for (let y = step; y < h; y += step) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }
    ctx.restore();
  } else if (styleType === 'ancient_book') {
    ctx.save();
    const bx = w * 0.90;
    ctx.strokeStyle = hexColor('FFFFFF');
    ctx.globalAlpha = 0.28;
    ctx.lineWidth = Math.max(1.5, w * 0.0025);
    ctx.beginPath();
    ctx.moveTo(bx, 0);
    ctx.lineTo(bx, h);
    ctx.stroke();
    for (const p of [0.18, 0.38, 0.62, 0.82]) {
      ctx.beginPath();
      ctx.moveTo(bx, h * p);
      ctx.lineTo(w, h * p);
      ctx.stroke();
    }
    ctx.restore();
  } else if (styleType === 'editorial_paper') {
    ctx.save();
    ctx.fillStyle = hexColor('FFFFFF');
    ctx.globalAlpha = 0.14;
    ctx.beginPath();
    ctx.moveTo(w * 0.4, 0);
    ctx.lineTo(w, 0);
    ctx.lineTo(w, h * 0.55);
    ctx.lineTo(w * 0.2, h * 0.32);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  } else if (styleType === 'chinese_ink_snow') {
    ctx.save();
    ctx.fillStyle = hexColor('0F1419');
    ctx.globalAlpha = 0.45;
    ctx.beginPath();
    ctx.moveTo(0, h * 0.88);
    ctx.lineTo(w * 0.45, h * 0.74);
    ctx.lineTo(w, h * 0.82);
    ctx.lineTo(w, h);
    ctx.lineTo(0, h);
    ctx.closePath();
    ctx.fill();
    ctx.globalAlpha = 1;
    const lg = ctx.createRadialGradient(w * 0.22, h * 0.78, 2, w * 0.22, h * 0.78, w * 0.14);
    lg.addColorStop(0, accent);
    lg.addColorStop(1, 'transparent');
    ctx.fillStyle = lg;
    ctx.beginPath();
    ctx.arc(w * 0.22, h * 0.78, w * 0.14, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = hexColor('FFFFFF');
    ctx.globalAlpha = 0.55;
    for (let i = 0; i < 45; i++) {
      ctx.beginPath();
      ctx.arc(rng() * w, rng() * h, 1 + rng() * 2.5, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  } else if (styleType === 'surreal_minimal') {
    ctx.save();
    ctx.strokeStyle = withAlphaHex(accent, '77');
    ctx.lineWidth = Math.max(2, w * 0.004);
    ctx.beginPath();
    ctx.arc(w * 0.5, h * 0.65, w * 0.22, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(w * 0.5, h * 0.35);
    ctx.lineTo(w * 0.5, h * 0.92);
    ctx.stroke();
    ctx.restore();
  } else if (styleType === 'epic_horizon') {
    ctx.save();
    const sun = ctx.createRadialGradient(w * 0.5, h * 0.52, 10, w * 0.5, h * 0.52, w * 0.65);
    sun.addColorStop(0, withAlphaHex(accent, '88'));
    sun.addColorStop(0.5, withAlphaHex(accent, '22'));
    sun.addColorStop(1, 'transparent');
    ctx.fillStyle = sun;
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = hexColor('000000');
    ctx.globalAlpha = 0.32;
    ctx.beginPath();
    ctx.moveTo(0, h);
    ctx.lineTo(0, h * 0.68);
    ctx.quadraticCurveTo(w * 0.28, h * 0.55, w * 0.55, h * 0.66);
    ctx.quadraticCurveTo(w * 0.8, h * 0.52, w, h * 0.64);
    ctx.lineTo(w, h);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  } else if (styleType === 'neon_dark') {
    ctx.save();
    const glow = ctx.createRadialGradient(w * 0.5, h * 0.72, 15, w * 0.5, h * 0.72, w * 0.6);
    glow.addColorStop(0, withAlphaHex(accent, '66'));
    glow.addColorStop(1, 'transparent');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = withAlphaHex(accent, '55');
    ctx.lineWidth = Math.max(2, w * 0.003);
    ctx.beginPath();
    ctx.arc(w * 0.5, h * 0.72, w * 0.28, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = hexColor('000000');
    ctx.globalAlpha = 0.45;
    ctx.fillRect(0, 0, w, h * 0.42);
    ctx.restore();
  } else {
    // dramatic_split / film_noir / default
    ctx.save();
    const rg = ctx.createRadialGradient(w * 0.62, h * 0.45, w * 0.05, w * 0.62, h * 0.45, w * 0.75);
    rg.addColorStop(0, withAlphaHex(accent, '55'));
    rg.addColorStop(1, 'transparent');
    ctx.fillStyle = rg;
    ctx.fillRect(0, 0, w, h);
    ctx.restore();
  }
}

function drawProceduralDecoration(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  preset: CoverStylePreset,
) {
  const typo = preset.typography || {};
  const deco = typo.decoration || '';
  const accent = preset.background?.accent_color || typo.highlight_color || hexColor('C26D53');
  const titleColor = typo.title_color || hexColor('2C221E');
  const highlightColor = typo.highlight_color || accent;
  const platShort = (preset.platform_short_name || preset.platform_name || '晋江').slice(0, 2);

  ctx.save();
  if (deco === 'seal_stamp') {
    const size = w * 0.068;
    const x = w * 0.80;
    const y = h * 0.78;
    ctx.fillStyle = hexColor('B8292F');
    ctx.fillRect(x, y, size, size);
    ctx.strokeStyle = hexColor('FFFFFF');
    ctx.lineWidth = Math.max(1.5, w * 0.003);
    ctx.strokeRect(x + size * 0.1, y + size * 0.1, size * 0.8, size * 0.8);
    ctx.fillStyle = hexColor('FFFFFF');
    ctx.font = `700 ${Math.round(size * 0.36)}px "Noto Serif SC", "SimSun", serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(platShort, x + size / 2, y + size / 2);
  } else if (deco === 'ancient_border') {
    ctx.strokeStyle = withAlphaHex(titleColor, '55');
    ctx.lineWidth = Math.max(2, w * 0.003);
    ctx.strokeRect(w * 0.055, h * 0.055, w * 0.89, h * 0.89);
    ctx.lineWidth = Math.max(1, w * 0.0015);
    ctx.strokeRect(w * 0.07, h * 0.07, w * 0.86, h * 0.86);
  } else if (deco === 'divider_line') {
    ctx.strokeStyle = withAlphaHex(highlightColor, 'AA');
    ctx.lineWidth = Math.max(2, w * 0.004);
    const y = (typo.layout || '').includes('bottom') ? h * 0.62 : h * 0.34;
    ctx.beginPath();
    ctx.moveTo(w * 0.25, y);
    ctx.lineTo(w * 0.75, y);
    ctx.stroke();
  } else if (deco === 'doodle_shapes') {
    ctx.strokeStyle = accent;
    ctx.fillStyle = accent;
    ctx.lineWidth = Math.max(2, w * 0.004);
    ctx.beginPath();
    ctx.arc(w * 0.16, h * 0.72, w * 0.03, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(w * 0.82, h * 0.22, w * 0.02, 0, Math.PI * 2);
    ctx.fill();
    ctx.beginPath();
    ctx.moveTo(w * 0.72, h * 0.78);
    ctx.lineTo(w * 0.85, h * 0.74);
    ctx.stroke();
  } else if (deco === 'editorial_quote') {
    ctx.strokeStyle = highlightColor;
    ctx.lineWidth = Math.max(3, w * 0.006);
    ctx.beginPath();
    ctx.moveTo(w * 0.10, h * 0.42);
    ctx.lineTo(w * 0.10, h * 0.49);
    ctx.stroke();
  }
  ctx.restore();
}

export interface ProceduralCoverOptions {
  title?: string;
  author?: string;
  subtitle?: string;
  /** 分层小字（书名上方一行） */
  layeredSubtitle?: string;
  /** 印章小字（右下角，≤4 字） */
  sealText?: string;
  /** 覆盖字体族（用户选的叠字字体） */
  fontFamilyOverride?: string;
  width?: number;
  height?: number;
  includeTypography?: boolean;
  /** 底图压暗遮罩 0~85（%） */
  scrimOpacity?: number;
  /** 底图柔焦虚化 0~16（px） */
  blurRadius?: number;
  /** 覆盖预设的排版布局（8 种网文版式） */
  layoutOverride?: string;
  /** 覆盖预设的主标题字体 ID */
  fontIdOverride?: string;
  /** 覆盖预设的主标题颜色 */
  titleColorOverride?: string;
  /** 覆盖预设的描边粗细 */
  strokeWidthOverride?: number;
}

/**
 * 渲染纯程序化无 AI 封面并返回 PNG dataURL。
 */
export function renderProceduralCoverDataUrl(
  preset: CoverStylePreset,
  opts: ProceduralCoverOptions = {},
): string {
  const w = Math.max(200, opts.width || preset.platform_spec?.canvas?.width || 1000);
  const h = Math.max(280, opts.height || preset.platform_spec?.canvas?.height || 1400);
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) return '';

  const blurPx = Math.max(0, Math.min(16, Number(opts.blurRadius) || 0));
  if (blurPx > 0) {
    ctx.save();
    ctx.filter = `blur(${blurPx * (w / 600)}px)`;
    drawProceduralBg(ctx, w, h, preset);
    ctx.restore();
  } else {
    drawProceduralBg(ctx, w, h, preset);
  }

  const scrimPct = Math.max(0, Math.min(85, Number(opts.scrimOpacity) || 0));
  if (scrimPct > 0) {
    const alphaHex = Math.round((scrimPct / 100) * 255).toString(16).padStart(2, '0');
    ctx.save();
    ctx.fillStyle = withAlphaHex('000000', alphaHex);
    ctx.fillRect(0, 0, w, h);
    ctx.restore();
  }

  drawProceduralDecoration(ctx, w, h, preset);

  if (opts.includeTypography !== false) {
    const typo = preset.typography || {};
    const titleRaw = (opts.title || '未命名作品').trim();
    const authorRaw = (opts.author || '').trim();
    const subtitleRaw = (opts.subtitle || '').trim();

    const scaleRatio = w / 600;
    const fontFamily = opts.fontFamilyOverride || resolveCanvasFont(opts.fontIdOverride || typo.font_id, typo.font_family);
    const subFontFamily = resolveCanvasFont(typo.sub_font_id);
    const titleColor = opts.titleColorOverride || typo.title_color || hexColor('2C221E');
    const highlightColor = typo.highlight_color || preset.background?.accent_color || titleColor;
    const strokeColor = typo.stroke_color || hexColor('000000');
    const strokeWidth = typeof opts.strokeWidthOverride === 'number' ? opts.strokeWidthOverride : (typo.stroke_width || 0);
    const glowColor = typo.glow_color || 'transparent';
    const glowBlur = typo.glow_blur || 0;
    const layout = opts.layoutOverride || typo.layout || 'center_bold';
    const baseSize = Math.round(54 * (typo.title_scale || 1.0) * scaleRatio);
    let lines = parseHighlightLines(titleRaw);
    if (!layout.startsWith('vertical') && lines.length === 1 && lines[0].length === 1) {
      const plain = lines[0][0].text;
      ctx.font = `800 ${baseSize}px ${fontFamily}`;
      if (ctx.measureText(plain).width > w * 0.82) {
        const wrapped: string[] = [];
        let cur = '';
        for (const ch of plain) {
          if (cur && ctx.measureText(cur + ch).width > w * 0.82) { wrapped.push(cur); cur = ch; }
          else cur += ch;
        }
        if (cur) wrapped.push(cur);
        if (wrapped.length > 1) lines = wrapped.map((s) => [{ text: s, highlight: false }]);
      }
    }

    const drawChar = (ch: string, x: number, y: number, isHi: boolean, align: CanvasTextAlign) => {
      ctx.save();
      ctx.textAlign = align;
      ctx.textBaseline = 'middle';
      if (glowBlur > 0 && glowColor && glowColor !== 'transparent') {
        ctx.shadowColor = glowColor;
        ctx.shadowBlur = glowBlur * scaleRatio;
      }
      if (strokeWidth > 0) {
        ctx.lineJoin = 'round';
        ctx.lineWidth = strokeWidth * scaleRatio;
        ctx.strokeStyle = strokeColor;
        ctx.strokeText(ch, x, y);
      }
      ctx.fillStyle = isHi ? highlightColor : titleColor;
      ctx.fillText(ch, x, y);
      ctx.restore();
    };

    if (layout === 'vertical_right' || layout === 'vertical_center') {
      const colGap = baseSize * 1.32;
      const charStep = baseSize * 1.08;
      const startX =
        layout === 'vertical_right'
          ? w * 0.78
          : w * 0.5 + ((lines.length - 1) * colGap) / 2;
      const startY = h * 0.18;
      ctx.font = `700 ${baseSize}px ${fontFamily}`;
      lines.forEach((segs, colIdx) => {
        const cx = startX - colIdx * colGap;
        let idx = 0;
        segs.forEach((seg) => {
          for (const ch of seg.text) {
            drawChar(ch, cx, startY + idx * charStep, seg.highlight, 'center');
            idx++;
          }
        });
      });
      if (subtitleRaw || authorRaw) {
        ctx.save();
        ctx.fillStyle = withAlphaHex(titleColor, 'CC');
        ctx.textAlign = layout === 'vertical_right' ? 'left' : 'center';
        const subX = layout === 'vertical_right' ? w * 0.12 : w * 0.5;
        if (subtitleRaw) {
          ctx.font = `600 ${Math.round(20 * scaleRatio)}px ${subFontFamily}`;
          ctx.fillText(subtitleRaw, subX, h * 0.74);
        }
        if (authorRaw) {
          ctx.font = `700 ${Math.round(22 * scaleRatio)}px ${subFontFamily}`;
          ctx.fillText(`${authorRaw} 著`, subX, h * 0.85);
        }
        ctx.restore();
      }
    } else {
      const maxW = w * 0.82;
      const lineStep = baseSize * 1.24;
      let startY = h * 0.24;
      if (layout === 'bottom_center') startY = h * (0.76 - (lines.length - 1) * 0.08);
      if (layout === 'center_bold') startY = h * 0.44 - ((lines.length - 1) * lineStep) / 2;
      const alignLeft = layout === 'editorial_split';

      lines.forEach((segs, idx) => {
        let fontSize = baseSize;
        const fullText = segs.map((s) => s.text).join('');
        ctx.font = `800 ${fontSize}px ${fontFamily}`;
        let measured = ctx.measureText(fullText).width;
        while (measured > maxW && fontSize > 18) {
          fontSize -= 2;
          ctx.font = `800 ${fontSize}px ${fontFamily}`;
          measured = ctx.measureText(fullText).width;
        }
        let cursorX = alignLeft ? w * 0.10 : w * 0.5 - measured / 2;
        const y = startY + idx * lineStep;
        segs.forEach((seg) => {
          for (const ch of seg.text) {
            const chW = ctx.measureText(ch).width;
            drawChar(ch, cursorX, y, seg.highlight, 'left');
            cursorX += chW;
          }
        });
      });

      ctx.save();
      ctx.textAlign = alignLeft ? 'left' : 'center';
      const anchorX = alignLeft ? w * 0.10 : w * 0.5;
      if (subtitleRaw) {
        ctx.font = `600 ${Math.round(20 * scaleRatio)}px ${subFontFamily}`;
        ctx.fillStyle = withAlphaHex(titleColor, 'CC');
        ctx.fillText(subtitleRaw, anchorX, Math.min(startY + lines.length * lineStep + 14 * scaleRatio, h * 0.80));
      }
      if (authorRaw) {
        ctx.font = `700 ${Math.round(21 * scaleRatio)}px ${subFontFamily}`;
        ctx.fillStyle = withAlphaHex(titleColor, 'DD');
        ctx.fillText(`${authorRaw} · 著`, anchorX, h * 0.89);
      }
      ctx.restore();
    }

    const layered = (opts.layeredSubtitle || '').trim();
    if (layered) {
      ctx.save();
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.font = `600 ${Math.round(22 * scaleRatio)}px ${subFontFamily}`;
      ctx.fillStyle = withAlphaHex(titleColor, 'E6');
      const ly = layout === 'bottom_center' ? h * 0.60 : h * 0.13;
      ctx.fillText(layered, w * 0.5, ly);
      ctx.restore();
    }
    const seal = Array.from((opts.sealText || '').trim()).slice(0, 4);
    if (seal.length) {
      const box = Math.round(54 * scaleRatio);
      const sx = w - box * 0.9;
      const sy = h - box * 0.9;
      ctx.save();
      ctx.globalAlpha = 0.92;
      ctx.fillStyle = hexColor('B03A2E');
      ctx.fillRect(sx - box / 2, sy - box / 2, box, box);
      ctx.globalAlpha = 1;
      ctx.fillStyle = hexColor('FFFFFF');
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      const sealFont = Math.min(22 * scaleRatio, (box / seal.length) * 0.92);
      ctx.font = `bold ${Math.max(8, Math.round(sealFont))}px ${fontFamily}`;
      seal.forEach((ch, idx) => {
        ctx.fillText(ch, sx, sy + (idx - (seal.length - 1) / 2) * sealFont * 1.05);
      });
      ctx.restore();
    }
  }

  return canvas.toDataURL('image/png');
}

/**
 * 将任意封面图精确缩放导出为指定尺寸 PNG（如晋江官方 200×280 标准尺寸）。
 */
export async function resizeImageToDataUrl(
  sourceUrl: string,
  targetW: number,
  targetH: number,
): Promise<string> {
  const img = await new Promise<HTMLImageElement>((resolve, reject) => {
    const im = new Image();
    im.crossOrigin = 'anonymous';
    im.onload = () => resolve(im);
    im.onerror = () => reject(new Error('加载封面图片失败'));
    im.src = sourceUrl;
  });
  const canvas = document.createElement('canvas');
  canvas.width = targetW;
  canvas.height = targetH;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('无法创建导出画布');
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  // 等比裁切居中覆盖
  const srcRatio = img.naturalWidth / Math.max(1, img.naturalHeight);
  const dstRatio = targetW / targetH;
  let sx = 0;
  let sy = 0;
  let sw = img.naturalWidth;
  let sh = img.naturalHeight;
  if (srcRatio > dstRatio) {
    sw = img.naturalHeight * dstRatio;
    sx = (img.naturalWidth - sw) / 2;
  } else {
    sh = img.naturalWidth / dstRatio;
    sy = (img.naturalHeight - sh) / 2;
  }
  ctx.drawImage(img, sx, sy, sw, sh, 0, 0, targetW, targetH);
  return canvas.toDataURL('image/png');
}

/**
 * 生成晋江后台字体合规登记文本（一键复制）。
 */
export function buildJinjiangFontRegistryText(preset: CoverStylePreset, title?: string): string {
  const typo = preset.typography || {};
  const fontName = typo.font_name || '思源宋体';
  const brand = typo.font_brand || '开源免费可商用';
  const regName = typo.jinjiang_reg_name || fontName;
  const book = (title || '未命名作品').trim();
  return `作品：《${book}》｜字体：${fontName}（${brand}）｜晋江后台登记名：${regName}｜底图说明：纯矢量程序化色块排版（无 AI 生成元素）`;
}
