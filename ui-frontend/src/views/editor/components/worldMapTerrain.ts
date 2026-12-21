import type { TerrainPalette } from '@/design-system/tokens/worldMapStyles';

/**
 * 真地形引擎：高度场生成幻想地图的地形，不再用色块肉团当陆地。
 *
 * - 高度场 = 种子化梯度噪声多尺度 fBm（带域扭曲）+ 大陆领地的
 *   多瓣隆起（主瓣+种子化子瓣，海岸自然长出海湾/半岛/离岛）
 *   + 脊线噪声山脉（ridged fBm 只在高处长，山脊成线、谷地成网，
 *   不是光滑土包）+ 地点锚点隆起（山川成脊、水域成洼地湖泊、
 *   城市小隆起保证落在陆地上）+ 边缘沉降成海。种子由书决定，
 *   同一本书地形稳定；不用 Math.random，同数据必同地形。
 * - 陆地形状 = 高度场海平面等值线（marching squares 提取海岸线），
 *   不是画出来的色块轮廓。海岸细节来自 60px/28px 两档细噪声，
 *   分形感而不是椭圆。
 * - 渲染 = 高清 canvas 分层设色（浅海→深海等深分带+泡沫边、
 *   滩涂、低地、平原、丘陵、高原、岩色、雪线）+ 干旱区旱色/
 *   森林湿度底染（带斑块噪声，成片有疏密）+ 陡坡露岩 +
 *   山体阴影（西北光）+ 谷地压暗 + 纸纹颗粒 + 边缘暗角；
 *   海岸线、浅海线、等高线、河流、山峰/森林符号、势力边界
 *   走矢量层，放大不糊。
 * - 河流 = D8 汇流：每个格子沿最陡下坡流，汇流量大的成河，
 *   从高处自然汇流到海/湖。洼地先 priority-flood 填平再路由，
 *   河不会断在坑里；水域地点的洼地低于海平面处渲染成湖。
 * - 森林按海拔+湿度+坡度成片（密林成片、边缘疏、留空地）；
 *   山峰符号落在脊线局部最高点，沿山脉成串。
 * 地形是示意（数据里没有真实高程），界面与图例明示，不编造地点。
 */

export interface TerrainAnchor {
  id: string;
  x: number;
  y: number;
  /** 地点类型（山川/水域/城市…） */
  type: string;
  depth: number;
  importance: number;
  territory: { x: number; y: number; w: number; h: number } | null;
}

export interface TerrainField {
  width: number;
  height: number;
  cell: number;
  cols: number;
  rows: number;
  seaLevel: number;
  /** 行主序高度，约 0~1.15，海平面 = seaLevel */
  heights: Float32Array;
  /** 行主序湿度 0~1（森林/旱色分布用） */
  moisture: Float32Array;
  seed: string;
}

/** 格子边长（地图坐标）：4px 一格，1600×1000 → 400×250，海岸/河道更细 */
export const TERRAIN_CELL = 4;
export const SEA_LEVEL = 0.5;

/* ── 种子化噪声（梯度噪声 Perlin + fBm），确定性 ── */
function hashSeed(seed: string): number {
  let h = 2166136261;
  for (let i = 0; i < seed.length; i += 1) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function mulberry32(a: number): () => number {
  let t = a >>> 0;
  return () => {
    t = (t + 0x6d2b79f5) >>> 0;
    let r = Math.imul(t ^ (t >>> 15), 1 | t);
    r ^= r + Math.imul(r ^ (r >>> 7), 61 | r);
    return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
  };
}

class GradientNoise {
  private perm: Uint8Array;
  private grad: Float32Array;

  constructor(seed: string) {
    const rand = mulberry32(hashSeed(seed));
    const p = new Uint8Array(256);
    for (let i = 0; i < 256; i += 1) p[i] = i;
    for (let i = 255; i > 0; i -= 1) {
      const j = Math.floor(rand() * (i + 1));
      const tmp = p[i];
      p[i] = p[j];
      p[j] = tmp;
    }
    this.perm = new Uint8Array(512);
    for (let i = 0; i < 512; i += 1) this.perm[i] = p[i & 255];
    this.grad = new Float32Array(512);
    for (let i = 0; i < 256; i += 1) {
      const a = rand() * Math.PI * 2;
      this.grad[i * 2] = Math.cos(a);
      this.grad[i * 2 + 1] = Math.sin(a);
    }
  }

  noise(x: number, y: number): number {
    const xi = Math.floor(x);
    const yi = Math.floor(y);
    const xf = x - xi;
    const yf = y - yi;
    const fade = (t: number) => t * t * t * (t * (t * 6 - 15) + 10);
    const u = fade(xf);
    const v = fade(yf);
    const corner = (cx: number, cy: number, dx: number, dy: number) => {
      const h = this.perm[(this.perm[cx & 255] + cy) & 255];
      return this.grad[h * 2] * dx + this.grad[h * 2 + 1] * dy;
    };
    const n00 = corner(xi, yi, xf, yf);
    const n10 = corner(xi + 1, yi, xf - 1, yf);
    const n01 = corner(xi, yi + 1, xf, yf - 1);
    const n11 = corner(xi + 1, yi + 1, xf - 1, yf - 1);
    const nx0 = n00 + u * (n10 - n00);
    const nx1 = n01 + u * (n11 - n01);
    return (nx0 + v * (nx1 - nx0)) * 1.4142;
  }

  fbm(x: number, y: number, octaves: number): number {
    let sum = 0;
    let amp = 0.5;
    let freq = 1;
    let norm = 0;
    for (let o = 0; o < octaves; o += 1) {
      sum += amp * this.noise(x * freq, y * freq);
      norm += amp;
      amp *= 0.5;
      freq *= 2.03;
    }
    return sum / norm;
  }

  /** 脊线噪声：1-|fBm| 折出尖脊，平方收紧——山脊成线、两侧成坡 */
  ridged(x: number, y: number, octaves: number): number {
    let sum = 0;
    let amp = 0.55;
    let freq = 1;
    let norm = 0;
    for (let o = 0; o < octaves; o += 1) {
      const n = 1 - Math.abs(this.noise(x * freq, y * freq));
      sum += amp * n * n;
      norm += amp;
      amp *= 0.52;
      freq *= 2.11;
    }
    return sum / norm; // 0~1，脊线处接近 1
  }
}

const clamp01 = (v: number) => Math.max(0, Math.min(1, v));
const smoothstep = (a: number, b: number, v: number) => {
  const t = clamp01((v - a) / (b - a));
  return t * t * (3 - 2 * t);
};

/** 锚点隆起参数：[振幅, 半径]；山川另有脊线带，水域是洼地 */
function anchorBump(a: TerrainAnchor): { amp: number; sigma: number } {
  switch (a.type) {
    case '山川':
      return { amp: 0.16, sigma: 66 };
    case '秘境':
      return { amp: 0.1, sigma: 72 };
    case '水域':
      return { amp: -0.2, sigma: 58 };
    case '大陆':
      return { amp: 0.02, sigma: 320 };
    case '国家':
    case '州郡':
      return { amp: 0.03, sigma: 190 };
    case '宗门':
    case '势力据点':
      return { amp: 0.055, sigma: 92 };
    case '城市':
      return { amp: 0.028, sigma: 68 };
    case '村镇':
      return { amp: 0.024, sigma: 58 };
    default:
      return { amp: 0.02, sigma: 56 };
  }
}

export function generateTerrain(
  seed: string,
  anchors: TerrainAnchor[],
  width: number,
  height: number,
): TerrainField {
  const cell = TERRAIN_CELL;
  const cols = Math.floor(width / cell) + 1;
  const rows = Math.floor(height / cell) + 1;
  const heights = new Float32Array(cols * rows);
  const moisture = new Float32Array(cols * rows);
  const noise = new GradientNoise(`terrain:${seed}`);
  const moistNoise = new GradientNoise(`moisture:${seed}`);
  const rand = mulberry32(hashSeed(`ranges:${seed}`));

  // 山脉带走向：每个山川锚点一条拉长的脊线带，走向种子化
  const ridges = anchors
    .filter((a) => a.type === '山川')
    .map((a) => ({ x: a.x, y: a.y, angle: rand() * Math.PI, amp: 0.24 }));
  if (ridges.length === 0 && anchors.length > 0) {
    ridges.push({
      x: width * (0.3 + rand() * 0.4),
      y: height * (0.28 + rand() * 0.3),
      angle: rand() * Math.PI,
      amp: 0.26,
    });
  }

  // 领地隆起：主瓣保证地点群落在陆地上，子瓣（种子化偏移的
  // 小隆起）让海岸长出半岛、海湾与近海离岛，不再是椭圆一坨。
  // 子瓣只往领地内圈偏，海岸形状由子瓣+多尺度噪声共同决定。
  interface Dome { cx: number; cy: number; rx: number; ry: number; amp: number }
  const domes: Dome[] = [];
  const territoryAnchors = anchors.filter((a) => a.territory && a.depth <= 1);
  for (const a of territoryAnchors) {
    const t = a.territory!;
    const cx = t.x + t.w / 2;
    const cy = t.y + t.h / 2;
    const rx = Math.max(150, t.w * 0.5);
    const ry = Math.max(120, t.h * 0.5);
    domes.push({ cx, cy, rx, ry, amp: a.depth === 0 ? 0.235 : 0.085 });
    const lobes = a.depth === 0 ? 7 : 3;
    for (let k = 0; k < lobes; k += 1) {
      const ang = rand() * Math.PI * 2;
      const dist = 0.45 + rand() * 0.5;
      domes.push({
        cx: cx + Math.cos(ang) * rx * dist,
        cy: cy + Math.sin(ang) * ry * dist,
        rx: rx * (0.3 + rand() * 0.24),
        ry: ry * (0.3 + rand() * 0.24),
        amp: (a.depth === 0 ? 0.1 : 0.05) * (0.7 + rand() * 0.6),
      });
    }
  }
  if (domes.length === 0) {
    domes.push({ cx: width / 2, cy: height / 2, rx: width * 0.44, ry: height * 0.44, amp: 0.3 });
    for (let k = 0; k < 7; k += 1) {
      const ang = rand() * Math.PI * 2;
      const dist = 0.45 + rand() * 0.5;
      domes.push({
        cx: width / 2 + Math.cos(ang) * width * 0.44 * dist,
        cy: height / 2 + Math.sin(ang) * height * 0.44 * dist,
        rx: width * 0.44 * (0.3 + rand() * 0.24),
        ry: height * 0.44 * (0.3 + rand() * 0.24),
        amp: 0.1 * (0.7 + rand() * 0.6),
      });
    }
  }

  const bumps = anchors.map((a) => ({ a, ...anchorBump(a) }));

  for (let j = 0; j < rows; j += 1) {
    const y = j * cell;
    for (let i = 0; i < cols; i += 1) {
      const x = i * cell;
      // 域扭曲：先扭坐标再采样，海岸线/山形不规则自然
      const px = x / 330;
      const py = y / 330;
      const warpX = noise.fbm(px + 5.2, py + 1.3, 2) * 0.85;
      const warpY = noise.fbm(px + 8.3, py + 2.8, 2) * 0.85;
      const wx = px + warpX;
      const wy = py + warpY;
      // 多尺度：大陆轮廓 / 区域起伏 / 海岸海湾 / 细部锯齿
      const base = noise.fbm(wx, wy, 4);
      const mid = noise.fbm(x / 148 + warpX * 0.6, y / 148 + warpY * 0.6, 3);
      const coastDetail = noise.fbm(x / 60 + 3.1, y / 60 + 7.7, 2);
      const micro = noise.fbm(x / 27 + 9.4, y / 27 + 2.2, 2);

      let h = SEA_LEVEL - 0.245 + base * 0.315 + mid * 0.095
        + coastDetail * 0.042 + micro * 0.016;

      for (const d of domes) {
        const dx = (x - d.cx) / d.rx;
        const dy = (y - d.cy) / d.ry;
        const d2 = dx * dx + dy * dy;
        if (d2 < 4) h += d.amp * Math.exp(-d2 * 1.35);
      }

      // 脊线山脉：只在本来就高的地方长，越高脊越利；低地保持平原
      const mountMask = smoothstep(SEA_LEVEL + 0.15, SEA_LEVEL + 0.34, h);
      if (mountMask > 0.01) {
        const r = noise.ridged(x / 118 + warpX * 0.5, y / 118 + warpY * 0.5, 3);
        h += mountMask * (r - 0.42) * 0.3;
      }
      // 山川锚点脊线带：沿走向拉长、横向收窄，带内脊线噪声起伏
      for (const r of ridges) {
        const dx = x - r.x;
        const dy = y - r.y;
        const along = dx * Math.cos(r.angle) + dy * Math.sin(r.angle);
        const perp = -dx * Math.sin(r.angle) + dy * Math.cos(r.angle);
        const fall = Math.exp(-((along / 250) ** 2 + (perp / 66) ** 2));
        if (fall < 0.01) continue;
        const ridgeTex = noise.ridged(along / 96 + 3.7, perp / 52, 3);
        h += r.amp * fall * (0.35 + ridgeTex * 0.95);
      }
      for (const b of bumps) {
        const dx = x - b.a.x;
        const dy = y - b.a.y;
        const d2 = dx * dx + dy * dy;
        const s2 = b.sigma * b.sigma;
        if (d2 < s2 * 9) h += b.amp * Math.exp(-d2 / s2);
      }
      // 画布边缘沉降成海（四边留海，海岸不贴框）
      const edge = Math.min(x, y, width - x, height - y);
      h -= (1 - smoothstep(0, 165, edge)) * 0.4;

      if (h > 0.94) h = 0.94 + (h - 0.94) * 0.3;
      heights[j * cols + i] = h;
      moisture[j * cols + i] = clamp01(
        0.5 + moistNoise.fbm(x / 330 + 11.1, y / 330 + 4.4, 3) * 0.88
        + moistNoise.fbm(x / 110 + 1.9, y / 110 + 8.6, 2) * 0.18,
      );
    }
  }

  // 轻模糊一遍：去掉格子级条纹，山体阴影才顺（海岸细节保留大半）
  {
    const src = new Float32Array(heights);
    for (let j = 1; j < rows - 1; j += 1) {
      for (let i = 1; i < cols - 1; i += 1) {
        const idx = j * cols + i;
        const avg = (src[idx - 1] + src[idx + 1] + src[idx - cols] + src[idx + cols]) * 0.25;
        heights[idx] = src[idx] * 0.62 + avg * 0.38;
      }
    }
  }

  // 保证地点落在该在的地形上：非水域抬到海平面以上、山川抬成
  // 高山、水域压成洼地。小半径修正只动锚点附近；半径收小，
  // 免得在海岸边顶出圆形小岛包。
  const enforce = (a: TerrainAnchor, target: number, sigma: number, raiseOnly: boolean) => {
    const ci = Math.round(a.x / cell);
    const cj = Math.round(a.y / cell);
    const cur = heights[Math.max(0, Math.min(rows - 1, cj)) * cols + Math.max(0, Math.min(cols - 1, ci))];
    const delta = target - cur;
    if (raiseOnly ? delta <= 0.005 : delta >= -0.005) return;
    const rad = Math.ceil((sigma * 2.2) / cell);
    for (let j = Math.max(0, cj - rad); j <= Math.min(rows - 1, cj + rad); j += 1) {
      for (let i = Math.max(0, ci - rad); i <= Math.min(cols - 1, ci + rad); i += 1) {
        const dx = i * cell - a.x;
        const dy = j * cell - a.y;
        // 修正量带噪声调制，抬升区边缘不呈正圆；中心调制归 1，
        // 保证锚点真的抬到目标高度（不然地点可能还泡在海里）
        const dist = Math.sqrt(dx * dx + dy * dy);
        const wobble = 1 + (0.82 + 0.36 * noise.fbm((i * cell) / 46 + a.x * 0.01, (j * cell) / 46, 2) - 1)
          * smoothstep(0, sigma, dist);
        heights[j * cols + i] += delta * wobble * Math.exp(-(dx * dx + dy * dy) / (sigma * sigma));
      }
    }
  };
  for (const a of anchors) {
    if (a.type === '水域') enforce(a, SEA_LEVEL - 0.065, 42, false);
  }
  for (const a of anchors) {
    if (a.type === '山川') enforce(a, SEA_LEVEL + 0.37, 46, true);
    else if (a.type !== '水域') enforce(a, SEA_LEVEL + 0.042, 48, true);
  }

  return { width, height, cell, cols, rows, seaLevel: SEA_LEVEL, heights, moisture, seed };
}

/** 双线性采样高度（地图坐标） */
export function sampleHeight(field: TerrainField, x: number, y: number): number {
  const gx = Math.max(0, Math.min(field.cols - 1.001, x / field.cell));
  const gy = Math.max(0, Math.min(field.rows - 1.001, y / field.cell));
  const i = Math.floor(gx);
  const j = Math.floor(gy);
  const fx = gx - i;
  const fy = gy - j;
  const { cols, heights: height } = field;
  const h00 = height[j * cols + i];
  const h10 = height[j * cols + i + 1];
  const h01 = height[(j + 1) * cols + i];
  const h11 = height[(j + 1) * cols + i + 1];
  return (
    h00 * (1 - fx) * (1 - fy) + h10 * fx * (1 - fy) +
    h01 * (1 - fx) * fy + h11 * fx * fy
  );
}

export function landFraction(field: TerrainField): number {
  let land = 0;
  for (let k = 0; k < field.heights.length; k += 1) {
    if (field.heights[k] > field.seaLevel) land += 1;
  }
  return land / field.heights.length;
}

/* ── 等值线（marching squares）：海岸线/浅海线/等高线 ── */
type Pt = [number, number];

function contourLoops(field: TerrainField, level: number): Pt[][] {
  const { cols, rows, cell, heights: height } = field;
  const segments: Array<[Pt, Pt]> = [];
  const interp = (x1: number, y1: number, h1: number, x2: number, y2: number, h2: number): Pt => {
    const t = (level - h1) / (h2 - h1 || 1e-9);
    return [x1 + (x2 - x1) * t, y1 + (y2 - y1) * t];
  };
  for (let j = 0; j < rows - 1; j += 1) {
    for (let i = 0; i < cols - 1; i += 1) {
      const h00 = height[j * cols + i];
      const h10 = height[j * cols + i + 1];
      const h11 = height[(j + 1) * cols + i + 1];
      const h01 = height[(j + 1) * cols + i];
      let idx = 0;
      if (h00 > level) idx |= 8;
      if (h10 > level) idx |= 4;
      if (h11 > level) idx |= 2;
      if (h01 > level) idx |= 1;
      if (idx === 0 || idx === 15) continue;
      const x = i * cell;
      const y = j * cell;
      const top = () => interp(x, y, h00, x + cell, y, h10);
      const right = () => interp(x + cell, y, h10, x + cell, y + cell, h11);
      const bottom = () => interp(x, y + cell, h01, x + cell, y + cell, h11);
      const left = () => interp(x, y, h00, x, y + cell, h01);
      const table: Record<number, Array<[() => Pt, () => Pt]>> = {
        1: [[left, bottom]],
        2: [[bottom, right]],
        3: [[left, right]],
        4: [[top, right]],
        5: [[left, top], [bottom, right]],
        6: [[top, bottom]],
        7: [[left, top]],
        8: [[top, left]],
        9: [[top, bottom]],
        10: [[top, right], [left, bottom]],
        11: [[top, right]],
        12: [[right, left]],
        13: [[right, bottom]],
        14: [[bottom, left]],
      };
      for (const [fa, fb] of table[idx] || []) segments.push([fa(), fb()]);
    }
  }
  // 把线段拼成环：无向邻接（marching squares 线段方向不保证
  // 首尾相接，只按起点拼会断成碎片、闭合环丢失、蒙版填充出错）
  const key = (p: Pt) => `${Math.round(p[0] * 4)},${Math.round(p[1] * 4)}`;
  const byPoint = new Map<string, number[]>();
  segments.forEach(([a, b], si) => {
    for (const p of [a, b]) {
      const arr = byPoint.get(key(p)) || [];
      arr.push(si);
      byPoint.set(key(p), arr);
    }
  });
  const used = new Uint8Array(segments.length);
  const loops: Pt[][] = [];
  for (let s0 = 0; s0 < segments.length; s0 += 1) {
    if (used[s0]) continue;
    used[s0] = 1;
    const loop: Pt[] = [segments[s0][0], segments[s0][1]];
    let guard = segments.length + 2;
    while (guard > 0) {
      guard -= 1;
      const tail = loop[loop.length - 1];
      if (loop.length > 2 && key(tail) === key(loop[0])) break;
      const nexts = byPoint.get(key(tail)) || [];
      const next = nexts.find((si) => !used[si]);
      if (next === undefined) break;
      used[next] = 1;
      const [a, b] = segments[next];
      loop.push(key(a) === key(tail) ? b : a);
    }
    if (loop.length >= 3) loops.push(loop);
  }
  return loops;
}

/** Chaikin 平滑一轮，去掉 marching squares 的格子锯齿（保留海湾细节） */
function chaikin(pts: Pt[], closed: boolean): Pt[] {
  if (pts.length < 3) return pts;
  const out: Pt[] = [];
  const n = pts.length;
  const last = closed ? n : n - 1;
  if (!closed) out.push(pts[0]);
  for (let i = 0; i < last; i += 1) {
    const a = pts[i];
    const b = pts[(i + 1) % n];
    out.push([a[0] * 0.75 + b[0] * 0.25, a[1] * 0.75 + b[1] * 0.25]);
    out.push([a[0] * 0.25 + b[0] * 0.75, a[1] * 0.25 + b[1] * 0.75]);
  }
  if (!closed) out.push(pts[n - 1]);
  return out;
}

function loopPath(pts: Pt[], closed: boolean): string {
  if (pts.length < 2) return '';
  const body = pts.map((p) => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' L ');
  return `M ${body}${closed ? ' Z' : ''}`;
}

/**
 * 某高度的等值线路径：海岸线（seaLevel）返回闭合环，
 * 可直接描边，也可 evenodd 填充当陆地蒙版（湖是环中环）。
 * 面积太小的碎环（噪点小岛/小坑）丢掉，海面保持干净。
 */
export function contourPath(field: TerrainField, level: number): string {
  return contourLoops(field, level)
    .filter((loop) => {
      let area = 0;
      for (let i = 0; i < loop.length; i += 1) {
        const a = loop[i];
        const b = loop[(i + 1) % loop.length];
        area += a[0] * b[1] - b[0] * a[1];
      }
      return Math.abs(area) / 2 > 260;
    })
    .map((loop) => {
      const closed =
        Math.hypot(loop[0][0] - loop[loop.length - 1][0], loop[0][1] - loop[loop.length - 1][1]) < field.cell;
      const pts = closed ? loop.slice(0, -1) : loop;
      return loopPath(chaikin(pts, closed), closed);
    })
    .filter(Boolean)
    .join(' ');
}

/* ── 河流：priority-flood 填洼 + D8 汇流 ── */
export interface RiverPath {
  points: Pt[];
  /** 线宽（按汇流量） */
  width: number;
  /** 汇流量（格子数），测试/调参用 */
  accumulation: number;
}

export function traceRivers(field: TerrainField): RiverPath[] {
  const { cols, rows, cell, heights: height, seaLevel } = field;
  const n = cols * rows;
  const filled = new Float32Array(height);
  const seen = new Uint8Array(n);
  const heapIdx: number[] = [];
  const heapVal: number[] = [];
  const push = (idx: number, val: number) => {
    heapIdx.push(idx);
    heapVal.push(val);
    let c = heapIdx.length - 1;
    while (c > 0) {
      const parent = (c - 1) >> 1;
      if (heapVal[parent] <= heapVal[c]) break;
      [heapIdx[parent], heapIdx[c]] = [heapIdx[c], heapIdx[parent]];
      [heapVal[parent], heapVal[c]] = [heapVal[c], heapVal[parent]];
      c = parent;
    }
  };
  const pop = (): number => {
    const top = heapIdx[0];
    const lastIdx = heapIdx.pop()!;
    const lastVal = heapVal.pop()!;
    if (heapIdx.length > 0) {
      heapIdx[0] = lastIdx;
      heapVal[0] = lastVal;
      let c = 0;
      for (;;) {
        const l = c * 2 + 1;
        const r = l + 1;
        let m = c;
        if (l < heapIdx.length && heapVal[l] < heapVal[m]) m = l;
        if (r < heapIdx.length && heapVal[r] < heapVal[m]) m = r;
        if (m === c) break;
        [heapIdx[m], heapIdx[c]] = [heapIdx[c], heapIdx[m]];
        [heapVal[m], heapVal[c]] = [heapVal[c], heapVal[m]];
        c = m;
      }
    }
    return top;
  };
  for (let i = 0; i < cols; i += 1) {
    for (const j of [0, rows - 1]) {
      const idx = j * cols + i;
      if (!seen[idx]) { seen[idx] = 1; push(idx, filled[idx]); }
    }
  }
  for (let j = 0; j < rows; j += 1) {
    for (const i of [0, cols - 1]) {
      const idx = j * cols + i;
      if (!seen[idx]) { seen[idx] = 1; push(idx, filled[idx]); }
    }
  }
  const dirs = [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]];
  while (heapIdx.length > 0) {
    const idx = pop();
    const ci = idx % cols;
    const cj = Math.floor(idx / cols);
    for (const [di, dj] of dirs) {
      const ni = ci + di;
      const nj = cj + dj;
      if (ni < 0 || nj < 0 || ni >= cols || nj >= rows) continue;
      const nidx = nj * cols + ni;
      if (seen[nidx]) continue;
      seen[nidx] = 1;
      filled[nidx] = Math.max(height[nidx], filled[idx] + 0.00004);
      push(nidx, filled[nidx]);
    }
  }

  const downstream = new Int32Array(n).fill(-1);
  for (let j = 0; j < rows; j += 1) {
    for (let i = 0; i < cols; i += 1) {
      const idx = j * cols + i;
      let best = -1;
      let bestVal = filled[idx];
      for (const [di, dj] of dirs) {
        const ni = i + di;
        const nj = j + dj;
        if (ni < 0 || nj < 0 || ni >= cols || nj >= rows) continue;
        const nidx = nj * cols + ni;
        const v = filled[nidx] + (di !== 0 && dj !== 0 ? 0.00002 : 0);
        if (v < bestVal) { bestVal = v; best = nidx; }
      }
      downstream[idx] = best;
    }
  }
  const order = Array.from({ length: n }, (_, i) => i).sort((a, b) => filled[b] - filled[a]);
  const accum = new Float32Array(n).fill(1);
  for (const idx of order) {
    const down = downstream[idx];
    if (down >= 0) accum[down] += accum[idx];
  }

  // 阈值自适应：河网格子约占陆地 2.4%，主河+支流成网又不糊
  const landCells: number[] = [];
  for (let k = 0; k < n; k += 1) if (height[k] > seaLevel) landCells.push(k);
  if (landCells.length === 0) return [];
  const sortedAccum = landCells.map((k) => accum[k]).sort((a, b) => b - a);
  const target = Math.max(80, Math.floor(landCells.length * 0.024));
  const threshold = Math.max(70, sortedAccum[Math.min(target, sortedAccum.length - 1)]);
  const isRiver = new Uint8Array(n);
  for (const k of landCells) if (accum[k] >= threshold) isRiver[k] = 1;
  const hasUpstreamRiver = new Uint8Array(n);
  for (let k = 0; k < n; k += 1) {
    if (isRiver[k] && downstream[k] >= 0) hasUpstreamRiver[downstream[k]] = 1;
  }

  const rivers: RiverPath[] = [];
  const traced = new Uint8Array(n);
  const sources = landCells
    .filter((k) => isRiver[k] && !hasUpstreamRiver[k])
    .sort((a, b) => accum[b] - accum[a]);
  for (const src of sources) {
    if (traced[src]) continue;
    const pts: Pt[] = [];
    let cur = src;
    let maxAccum = 0;
    let guard = n;
    while (cur >= 0 && guard > 0) {
      guard -= 1;
      if (traced[cur] && pts.length > 0) break;
      traced[cur] = 1;
      maxAccum = Math.max(maxAccum, accum[cur]);
      pts.push([(cur % cols) * cell, Math.floor(cur / cols) * cell]);
      if (height[cur] <= seaLevel) break;
      const next = downstream[cur];
      if (next >= 0 && height[next] <= seaLevel) {
        pts.push([(next % cols) * cell, Math.floor(next / cols) * cell]);
        break;
      }
      cur = next;
    }
    if (pts.length >= 7) {
      const thinned = pts.filter((_, i) => i % 2 === 0 || i === pts.length - 1);
      rivers.push({
        points: chaikin(chaikin(thinned, false), false),
        width: Math.min(4.4, 1.25 + Math.log10(Math.max(10, maxAccum)) * 0.78),
        accumulation: maxAccum,
      });
    }
  }
  return rivers.sort((a, b) => b.accumulation - a.accumulation).slice(0, 64);
}

/* ── 森林与山峰符号位置 ── */
export interface AvoidCircle { x: number; y: number; r: number }

export function forestPoints(
  field: TerrainField,
  avoid: AvoidCircle[],
): Array<{ x: number; y: number; h: number }> {
  const rand = mulberry32(hashSeed(`forest:${field.seed}`));
  const patch = new GradientNoise(`forest-patch:${field.seed}`);
  const out: Array<{ x: number; y: number; h: number }> = [];
  const step = 16;
  for (let y = step; y < field.height - 8; y += step) {
    for (let x = step; x < field.width - 8; x += step) {
      const jx = x + (rand() - 0.5) * step * 1.05;
      const jy = y + (rand() - 0.5) * step * 1.05;
      const h = sampleHeight(field, jx, jy);
      const t = (h - field.seaLevel) / 0.55;
      if (t < 0.025 || t > 0.5) continue;
      const ci = Math.min(field.cols - 1, Math.round(jx / field.cell));
      const cj = Math.min(field.rows - 1, Math.round(jy / field.cell));
      const moist = field.moisture[cj * field.cols + ci];
      if (moist < 0.44) continue;
      const slope =
        Math.abs(sampleHeight(field, jx + 12, jy) - sampleHeight(field, jx - 12, jy)) +
        Math.abs(sampleHeight(field, jx, jy + 12) - sampleHeight(field, jx, jy - 12));
      if (slope > 0.11) continue;
      if (avoid.some((a) => Math.hypot(a.x - jx, a.y - jy) < a.r)) continue;
      // 成片有界：斑块噪声决定林缘，湿度决定片内密度，留空地/草甸
      const patchiness = patch.fbm(jx / 150 + 4.2, jy / 150 + 9.1, 3);
      const density = clamp01((moist - 0.4) * 2.1 + patchiness * 0.55 - 0.08);
      if (rand() > density) continue;
      out.push({ x: jx, y: jy, h: 13 + rand() * 8 });
    }
  }
  return out.sort((a, b) => a.y - b.y).slice(0, 1200);
}

export function peakPoints(
  field: TerrainField,
  avoid: AvoidCircle[],
): Array<{ x: number; y: number; w: number; h: number }> {
  const { cols, rows, cell, heights: height, seaLevel } = field;
  const candidates: Array<{ x: number; y: number; hgt: number }> = [];
  const rad = 6; // 24px 内局部最高（脊线上的峰）
  for (let j = rad; j < rows - rad; j += 1) {
    for (let i = rad; i < cols - rad; i += 1) {
      const h = height[j * cols + i];
      if (h < seaLevel + 0.24) continue;
      let isMax = true;
      for (let dj = -rad; dj <= rad && isMax; dj += 2) {
        for (let di = -rad; di <= rad; di += 2) {
          if (height[(j + dj) * cols + (i + di)] > h + 0.004) { isMax = false; break; }
        }
      }
      if (isMax) candidates.push({ x: i * cell, y: j * cell, hgt: h });
    }
  }
  candidates.sort((a, b) => b.hgt - a.hgt);
  const out: Array<{ x: number; y: number; w: number; h: number }> = [];
  for (const c of candidates) {
    // 沿脊成串但不叠：高峰间距大、次峰可密一点
    const minDist = c.hgt > seaLevel + 0.36 ? 74 : 54;
    if (out.some((p) => Math.hypot(p.x - c.x, p.y - c.y) < minDist)) continue;
    if (avoid.some((a) => Math.hypot(a.x - c.x, a.y - c.y) < a.r)) continue;
    if (sampleHeight(field, c.x, c.y - 8) <= seaLevel + 0.2) continue;
    const scale = 0.78 + Math.min(0.85, (c.hgt - seaLevel - 0.22) * 1.9);
    out.push({ x: c.x, y: c.y + 9, w: 39 * scale, h: 26 * scale });
    if (out.length >= 48) break;
  }
  return out.sort((a, b) => a.y - b.y);
}

/* ── 高清 canvas 渲染：分层设色 + 纹理 + 山体阴影 ── */
function hexRgb(hex: string): [number, number, number] {
  const v = parseInt(hex.replace('#', ''), 16);
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
}

type Rgb = [number, number, number];
function ramp(stops: Array<[number, Rgb]>, t: number): Rgb {
  if (t <= stops[0][0]) return [...stops[0][1]] as Rgb;
  for (let i = 1; i < stops.length; i += 1) {
    if (t <= stops[i][0]) {
      const [t0, c0] = stops[i - 1];
      const [t1, c1] = stops[i];
      const f = (t - t0) / (t1 - t0 || 1);
      return [
        c0[0] + (c1[0] - c0[0]) * f,
        c0[1] + (c1[1] - c0[1]) * f,
        c0[2] + (c1[2] - c0[2]) * f,
      ];
    }
  }
  return [...stops[stops.length - 1][1]] as Rgb;
}

/** 整数哈希值噪声（渲染颗粒/斑块用，便宜且确定性） */
function hash2(x: number, y: number): number {
  let h = Math.imul(x, 374761393) + Math.imul(y, 668265263);
  h = Math.imul(h ^ (h >> 13), 1274126177);
  return ((h ^ (h >> 16)) >>> 0) / 4294967295;
}
function valueNoise(x: number, y: number): number {
  const xi = Math.floor(x);
  const yi = Math.floor(y);
  const xf = x - xi;
  const yf = y - yi;
  const u = xf * xf * (3 - 2 * xf);
  const v = yf * yf * (3 - 2 * yf);
  const a = hash2(xi, yi);
  const b = hash2(xi + 1, yi);
  const c = hash2(xi, yi + 1);
  const d = hash2(xi + 1, yi + 1);
  return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v; // 0~1
}

/**
 * 渲染地形栅格为 dataURL（JPEG，无文字层所以不糊字；海岸/河流/
 * 标签都在矢量层）。scale=1.45 → 2320×1450，放大 3 倍仍清晰。
 * 无 canvas 环境（单测 jsdom）返回 null，组件走矢量等值线兜底。
 */
export function renderTerrainDataUrl(
  field: TerrainField,
  palette: TerrainPalette,
  scale = 1.45,
): string | null {
  try {
    if (typeof document === 'undefined') return null;
    const w = Math.round(field.width * scale);
    const h = Math.round(field.height * scale);
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    const img = ctx.createImageData(w, h);
    const data = img.data;
    const { cols, rows, cell, heights, moisture, seaLevel: sea } = field;

    const seaStops: Array<[number, Rgb]> = [
      [0, hexRgb(palette.seaShallow)],
      [0.09, hexRgb(palette.sea)],
      [0.55, hexRgb(palette.seaDeep)],
      [1, hexRgb(palette.seaDeep)],
    ];
    const landStops: Array<[number, Rgb]> = [
      [0, hexRgb(palette.beach)],
      [0.05, hexRgb(palette.lowland)],
      [0.2, hexRgb(palette.plain)],
      [0.42, hexRgb(palette.hill)],
      [0.62, hexRgb(palette.highland)],
      [0.78, hexRgb(palette.rock)],
      [0.88, hexRgb(palette.rock)],
      [0.9, hexRgb(palette.snow)],
      [1, hexRgb(palette.snow)],
    ];
    // 颜色查表：每像素不再跑 ramp/分配数组（2560×1600 逐像素算）
    const lut = (stops: Array<[number, Rgb]>) => {
      const table = new Float32Array(256 * 3);
      for (let i = 0; i < 256; i += 1) {
        const c = ramp(stops, i / 255);
        table[i * 3] = c[0];
        table[i * 3 + 1] = c[1];
        table[i * 3 + 2] = c[2];
      }
      return table;
    };
    const seaLut = lut(seaStops);
    const landLut = lut(landStops);
    const [ftR, ftG, ftB] = hexRgb(palette.forestTint);
    const [dtR, dtG, dtB] = hexRgb(palette.dryTint);
    const [rkR, rkG, rkB] = hexRgb(palette.rock);
    const [snR, snG, snB] = hexRgb(palette.snow);
    const [fmR, fmG, fmB] = hexRgb(palette.foam);
    const grainAmt = palette.grain;
    const lx = -0.5;
    const ly = -0.64;
    const lz = 0.58;
    const shadeAmp = palette.shade;
    const bandAmt = 0.04 + palette.contourOpacity * 0.13;
    const invScale = 1 / scale;
    // 颗粒平铺表：逐像素 valueNoise 太贵，平铺 384px 重复（颗粒细，看不出接缝）
    const TILE = 384;
    const grainTile = new Float32Array(TILE * TILE);
    for (let ty = 0; ty < TILE; ty += 1) {
      for (let tx = 0; tx < TILE; tx += 1) {
        grainTile[ty * TILE + tx] = valueNoise(tx / (6 * scale), ty / (6 * scale));
      }
    }
    const invW = 1 / field.width;
    const invH = 1 / field.height;

    for (let py = 0; py < h; py += 1) {
      const my = py * invScale;
      const gy = Math.max(0, Math.min(rows - 1.001, my / cell));
      const gj = Math.floor(gy);
      const fy = gy - gj;
      const vy = (my * invH - 0.5) * 2;
      for (let px = 0; px < w; px += 1) {
        const mx = px * invScale;
        const gx = Math.max(0, Math.min(cols - 1.001, mx / cell));
        const gi = Math.floor(gx);
        const fx = gx - gi;
        const idx = gj * cols + gi;
        const h00 = heights[idx];
        const h10 = heights[idx + 1];
        const h01 = heights[idx + cols];
        const h11 = heights[idx + cols + 1];
        const hgt = h00 * (1 - fx) * (1 - fy) + h10 * fx * (1 - fy)
          + h01 * (1 - fx) * fy + h11 * fx * fy;
        let r: number;
        let g: number;
        let b: number;

        if (hgt <= sea) {
          const depth = clamp01((sea - hgt) / 0.3);
          const li = Math.min(255, Math.floor(Math.pow(depth, 0.72) * 255)) * 3;
          r = seaLut[li];
          g = seaLut[li + 1];
          b = seaLut[li + 2];
          // 等深分带：水深一档一档沉下去
          const band = Math.floor(depth * 8) / 8;
          const bi = Math.min(255, Math.floor(Math.pow(band, 0.72) * 255)) * 3;
          r += (seaLut[bi] - r) * 0.32;
          g += (seaLut[bi + 1] - g) * 0.32;
          b += (seaLut[bi + 2] - b) * 0.32;
          // 海面细纹 + 近岸投影 + 泡沫边
          const wave = valueNoise(mx / 80, my / 26);
          let wf = 1 + (wave - 0.5) * 0.055 * (0.35 + depth);
          if (depth < 0.16) wf *= 1 - (1 - depth / 0.16) * 0.1;
          r *= wf;
          g *= wf;
          b *= wf;
          if (depth < 0.05) {
            const foamNoise = valueNoise(mx / 16, my / 16) * 0.65 + valueNoise(mx / 5.5, my / 5.5) * 0.35;
            const foam = smoothstep(0.05, 0.004, depth) * smoothstep(0.34, 0.72, foamNoise) * 0.85;
            if (foam > 0) {
              r += (fmR - r) * foam;
              g += (fmG - g) * foam;
              b += (fmB - b) * foam;
            }
          }
        } else {
          const t = clamp01((hgt - sea) / 0.55);
          const li = Math.min(255, Math.floor(t * 255)) * 3;
          r = landLut[li];
          g = landLut[li + 1];
          b = landLut[li + 2];
          // 等高分带微 tint
          const bi = Math.min(255, Math.floor((Math.floor(t * 14) / 14) * 255)) * 3;
          r += (landLut[bi] - r) * bandAmt;
          g += (landLut[bi + 1] - g) * bandAmt;
          b += (landLut[bi + 2] - b) * bandAmt;
          const moist = moisture[idx];
          if (t > 0.03 && t < 0.52) {
            // 旱色：干燥低地向赭黄草原靠
            const dry = smoothstep(0.44, 0.16, moist)
              * smoothstep(0.03, 0.1, t) * (1 - smoothstep(0.4, 0.52, t)) * 0.62;
            if (dry > 0) {
              r += (dtR - r) * dry;
              g += (dtG - g) * dry;
              b += (dtB - b) * dry;
            }
            // 森林底染：湿度+斑块，成片有疏密
            if (moist > 0.4) {
              const patch = valueNoise(mx / 46, my / 46);
              const f = smoothstep(0.5, 0.8, moist + (patch - 0.5) * 0.34)
                * (1 - smoothstep(0.38, 0.52, t)) * 0.58;
              if (f > 0) {
                r += (ftR - r) * f;
                g += (ftG - g) * f;
                b += (ftB - b) * f;
              }
            }
          }
          const gradX = ((h10 - h00) * (1 - fy) + (h11 - h01) * fy) / cell;
          const gradY = ((h01 - h00) * (1 - fx) + (h11 - h10) * fx) / cell;
          const slope = Math.hypot(gradX, gradY);
          // 陡坡露岩
          const rockF = smoothstep(0.0028, 0.0075, slope) * smoothstep(0.1, 0.3, t) * 0.72;
          if (rockF > 0) {
            r += (rkR - r) * rockF;
            g += (rkG - g) * rockF;
            b += (rkB - b) * rockF;
          }
          // 雪线：高+缓坡积雪，雪缘不齐
          if (t > 0.68) {
            const snowNoise = (valueNoise(mx / 42, my / 42) - 0.5) * 0.07;
            const snowF = smoothstep(0.73, 0.85, t + snowNoise)
              * (1 - smoothstep(0.006, 0.011, slope) * 0.7);
            if (snowF > 0) {
              r += (snR - r) * snowF;
              g += (snG - g) * snowF;
              b += (snB - b) * snowF;
            }
          }
          // 山体阴影（西北光）+ 谷地压暗
          const nx = -gradX * 205;
          const ny = -gradY * 205;
          const len = Math.hypot(nx, ny, 1);
          const diffuse = Math.max(0, (nx * lx + ny * ly + lz) / len);
          const relief = smoothstep(0.015, 0.26, t);
          let factor = 1 + (diffuse - lz) * shadeAmp * (0.3 + 0.7 * relief);
          factor += Math.max(-0.07, Math.min(0.07, (h10 + h01 - 2 * h00) * 7)) * relief;
          factor = Math.max(0.68, Math.min(1.18, factor));
          r *= factor;
          g *= factor;
          b *= factor;
        }
        // 纸纹颗粒 + 边缘暗角
        const grain = grainTile[(py % TILE) * TILE + (px % TILE)] * 0.68 + hash2(px, py) * 0.32;
        let f = 1 + (grain - 0.5) * grainAmt;
        const vx = (mx * invW - 0.5) * 2;
        f *= 1 - Math.max(0, Math.hypot(vx, vy) - 0.92) * 0.13;
        const o = (py * w + px) * 4;
        data[o] = r * f;
        data[o + 1] = g * f;
        data[o + 2] = b * f;
        data[o + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);
    return canvas.toDataURL('image/jpeg', 0.92);
  } catch {
    return null;
  }
}
