/**
 * 美观字体真加载：FontFace 从后端 /api/settings/fonts/file/<id> 拉真字体文件，
 * 注册进 document.fonts，并把编辑器字体变量切过去。加载失败如实返回 false，
 * 调用方不得报「已应用」。
 *
 * 正文可读性守卫（描边空心字修复）：
 * - 思源宋体后端下的是可变字体 NotoSerifSC[wght].ttf，fvar 默认轴 wght=200
 *   （ExtraLight，OS/2 weight=200）。FontFace 不带 weight 描述符时，字重匹配
 *   全靠浏览器猜，细笔画方角宋体在正文字号下形似描边空心。故注册时必须带
 *   weight 区间描述符，正文 font-weight:400 明确落到 wght 400。
 * - 只认目录内三款字体：未知/残留 family（旧设置导入、路径串、已下线字体）
 *   一律拒绝写入变量并清除，正文回退安全字体栈，永远可读。
 * - active 字体文件无效/未知时自动清除（变量 + 后端 reset）并把结果报给
 *   调用方明示，不静默假装、也不让坏字体常驻。
 */

export interface BeautyFontMeta {
  id: string;
  name: string;
  family: string;
  /** FontFace weight 描述符：可变字体给区间，静态字体给单值 */
  weight: string;
  /** 该字体缺字/加载失败时的安全回退栈（不含字体本身） */
  fallback: string;
}

const SANS_SAFE =
  '"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
const SERIF_SAFE =
  '"Songti SC", "STSong", "SimSun", "Noto Serif CJK SC", serif';

/** 正文默认（未选美观字体）的安全字体栈，CSS 侧同口径写死一份兜底。 */
export const EDITOR_FONT_SAFE_STACK = SANS_SAFE;

/** 与 backend beauty_font_service.BEAUTY_FONTS 同步的目录（id/family 必须逐字一致）。 */
export const BEAUTY_FONT_CATALOG: BeautyFontMeta[] = [
  { id: 'lxgw-wenkai', name: '霞鹜文楷', family: "'LXGW WenKai', serif", weight: '400', fallback: SERIF_SAFE },
  { id: 'smiley-sans', name: '得意黑', family: "'Smiley Sans', sans-serif", weight: '400', fallback: SANS_SAFE },
  { id: 'noto-serif-sc', name: '思源宋体', family: "'Noto Serif SC', serif", weight: '200 900', fallback: SERIF_SAFE },
];

export function beautyFontById(id: string): BeautyFontMeta | undefined {
  return BEAUTY_FONT_CATALOG.find((f) => f.id === id);
}

export function beautyFontByFamily(family: string): BeautyFontMeta | undefined {
  const name = fontFamilyName(family);
  if (!name) return undefined;
  return BEAUTY_FONT_CATALOG.find((f) => fontFamilyName(f.family) === name);
}

/** family 是否为目录内已知字体（残留/导入的未知串返回 false）。 */
export function isKnownBeautyFontFamily(family: string): boolean {
  return Boolean(beautyFontByFamily(family));
}

const loaded = new Set<string>();

export function fontFamilyName(family: string): string {
  return (family || '').split(',')[0].replace(/['"]/g, '').trim();
}

/** 拼正文实际 font-family：已知字体在前 + 安全回退栈；未知/空返回安全栈本身。 */
export function editorFontFamilyStack(family: string): string {
  const meta = beautyFontByFamily(family);
  if (!meta) return EDITOR_FONT_SAFE_STACK;
  return `${meta.family.split(',')[0].trim()}, ${meta.fallback}`;
}

export async function loadBeautyFont(id: string, family: string): Promise<boolean> {
  const meta = beautyFontById(id);
  // 未知 id 或 family 与目录对不上：不加载、不冒充
  if (!meta || fontFamilyName(family) !== fontFamilyName(meta.family)) return false;
  if (typeof document === 'undefined' || !('FontFace' in window)) return false;
  if (loaded.has(id)) return true;
  try {
    const face = new FontFace(fontFamilyName(meta.family), `url(/api/settings/fonts/file/${encodeURIComponent(id)})`, {
      weight: meta.weight,
      style: 'normal',
    });
    await face.load();
    if (face.status !== 'loaded') return false;
    document.fonts.add(face);
    // 真可用才算加载成功：400 字重下能命中该字体（可变字体同时验证轴匹配）
    if (typeof document.fonts.check === 'function'
      && !document.fonts.check(`400 18px "${fontFamilyName(meta.family)}"`)) {
      return false;
    }
    loaded.add(id);
    return true;
  } catch {
    loaded.delete(id);
    return false;
  }
}

/**
 * 把编辑器字体变量切到 family（空串=恢复默认）。
 * 未知 family 拒绝写入并清除残留变量，返回 false；正文靠 CSS 安全栈兜底。
 */
export function applyEditorFontFamily(family: string): boolean {
  if (typeof document === 'undefined') return false;
  const root = document.documentElement;
  if (!family) {
    root.style.removeProperty('--ds-editor-font-family');
    return true;
  }
  if (!isKnownBeautyFontFamily(family)) {
    root.style.removeProperty('--ds-editor-font-family');
    return false;
  }
  root.style.setProperty('--ds-editor-font-family', editorFontFamilyStack(family));
  return true;
}

/** 清除变量并通知后端 reset（active 无效自动清除 / 一键恢复默认共用）。 */
export async function resetEditorFont(): Promise<boolean> {
  applyEditorFontFamily('');
  try {
    const resp = await fetch('/api/settings/fonts/reset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    return resp.ok;
  } catch {
    return false;
  }
}

/** 最近一次字体异常（启动恢复自动清除后，Aa 浮层仍要能醒目提示，直到用户处理）。 */
let lastFontAbnormal: { name: string; reason: string } | null = null;
export function getLastFontAbnormal(): { name: string; reason: string } | null {
  return lastFontAbnormal;
}
export function noteFontAbnormal(name: string, reason: string): void {
  lastFontAbnormal = { name, reason };
}
export function clearLastFontAbnormal(): void {
  lastFontAbnormal = null;
}

export type RestoreBeautyFontResult =
  | { state: 'none' }
  | { state: 'applied'; id: string; name: string; family: string }
  | { state: 'cleared-invalid'; id: string; name: string; reason: string }
  | { state: 'unavailable'; reason: string };

/**
 * 启动时恢复后端记录的当前字体（active），真加载成功才切变量。
 * active 未知/文件无效/加载失败：自动清除变量 + 后端 reset，结果报
 * cleared-invalid 由调用方明示；后端不可达只回退默认、不清后端记录。
 */
export async function restoreActiveBeautyFont(): Promise<RestoreBeautyFontResult> {
  let active: any;
  try {
    const resp = await fetch('/api/settings/fonts/active');
    if (!resp.ok) {
      applyEditorFontFamily('');
      return { state: 'unavailable', reason: `字体服务返回 ${resp.status}` };
    }
    const body = await resp.json();
    active = body?.data;
  } catch {
    applyEditorFontFamily('');
    return { state: 'unavailable', reason: '字体服务不可达' };
  }
  if (!active?.id) {
    applyEditorFontFamily('');
    return { state: 'none' };
  }
  const meta = beautyFontById(active.id);
  const name = meta?.name || active.name || active.id;
  const invalidReason = !meta
    ? '未知字体'
    : active.installed === false || active.invalid
      ? '字体文件缺失或已损坏'
      : fontFamilyName(active.family || '') !== fontFamilyName(meta.family)
        ? '字体记录与目录不一致'
        : '';
  if (!meta || invalidReason) {
    const reason = invalidReason || '未知字体';
    noteFontAbnormal(name, reason);
    await resetEditorFont();
    return { state: 'cleared-invalid', id: active.id, name, reason };
  }
  if (await loadBeautyFont(meta.id, meta.family)) {
    applyEditorFontFamily(meta.family);
    return { state: 'applied', id: meta.id, name: meta.name, family: meta.family };
  }
  noteFontAbnormal(meta.name, '字体文件加载失败');
  await resetEditorFont();
  return { state: 'cleared-invalid', id: meta.id, name: meta.name, reason: '字体文件加载失败' };
}
