/**
 * coverFonts —— 封面叠字字体清单与系统已装检测（封面整批 批4-15）
 *
 * 清单取后端 FREE_COMMERCIAL_FONT_REGISTRY 的常用免费可商字体子集
 * （站酷 / 思源 / 霞鹜），不把大字体文件打进仓库：
 *  - 系统已装 ⇒ 直接用（canvas 测宽对比法检测，不靠 document.fonts.check 的假阳性）；
 *  - 未装且有在线源 ⇒ 用户点「在线加载」才按需拉取（明示来源，离线自动回退）；
 *  - 未装且无在线源 ⇒ 明说需系统安装，预览回退到近似字体，不假装已生效。
 */

export interface CoverFontOption {
  id: string;
  name: string;
  /** 检测与绘制用的首选 family 名 */
  family: string;
  cssFamily: string;
  /** 在线按需加载的 CSS 地址（Google Fonts）；无则只能系统安装 */
  webCssUrl?: string;
  note: string;
}

export const COVER_FONT_OPTIONS: readonly CoverFontOption[] = [
  {
    id: 'system',
    name: '系统黑体（默认）',
    family: 'Microsoft YaHei',
    cssFamily: '"PingFang SC", "Microsoft YaHei", sans-serif',
    note: '系统自带，零下载',
  },
  {
    id: 'siyuan_songti',
    name: '思源宋体',
    family: 'Source Han Serif SC',
    cssFamily: '"Source Han Serif CN", "Source Han Serif SC", "Noto Serif SC", "Songti SC", serif',
    webCssUrl: 'https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@600;900&display=swap',
    note: '免费可商（Adobe / Google）',
  },
  {
    id: 'siyuan_heiti',
    name: '思源黑体',
    family: 'Source Han Sans SC',
    cssFamily: '"Source Han Sans CN", "Source Han Sans SC", "Noto Sans SC", sans-serif',
    webCssUrl: 'https://fonts.googleapis.com/css2?family=Noto+Sans+SC:wght@500;900&display=swap',
    note: '免费可商（Adobe / Google）',
  },
  {
    id: 'zcool_kuaile',
    name: '站酷快乐体',
    family: 'ZCOOL KuaiLe',
    cssFamily: '"ZCOOL KuaiLe", "YouYuan", "PingFang SC", sans-serif',
    webCssUrl: 'https://fonts.googleapis.com/css2?family=ZCOOL+KuaiLe&display=swap',
    note: '免费可商（站酷）',
  },
  {
    id: 'zcool_wenyi',
    name: '站酷文艺体',
    family: 'ZCOOL XiaoWei',
    cssFamily: '"ZCOOL XiaoWei", "Noto Serif SC", "Songti SC", serif',
    webCssUrl: 'https://fonts.googleapis.com/css2?family=ZCOOL+XiaoWei&display=swap',
    note: '免费可商（站酷）',
  },
  {
    id: 'lxgw_wenkai',
    name: '霞鹜文楷',
    family: 'LXGW WenKai',
    cssFamily: '"LXGW WenKai", "Kaiti SC", "STKaiti", "KaiTi", serif',
    note: '免费可商（LXGW）；无在线源，需系统安装后生效',
  },
];

export function coverFontById(id: string): CoverFontOption {
  return COVER_FONT_OPTIONS.find((f) => f.id === id) || COVER_FONT_OPTIONS[0];
}

const PROBE_TEXT = '永国书封面AaBbGg0123';
const BASE_FAMILIES = ['monospace', 'serif', 'sans-serif'] as const;

/**
 * 系统是否已装某字体：同一串文字在「目标字体+基线字体」与纯基线下测宽不同
 * ⇒ 目标字体真实参与了渲染。measure 注入便于测试；浏览器默认走 Canvas。
 */
export function detectInstalledFont(
  family: string,
  measure?: (font: string, text: string) => number,
): boolean {
  if (!family) return false;
  const doMeasure =
    measure ||
    ((font: string, text: string) => {
      if (typeof document === 'undefined') return 0;
      const canvas = document.createElement('canvas');
      const ctx = canvas.getContext('2d');
      if (!ctx) return 0;
      ctx.font = font;
      return ctx.measureText(text).width;
    });
  try {
    return BASE_FAMILIES.some((base) => {
      const withTarget = doMeasure(`72px "${family}", ${base}`, PROBE_TEXT);
      const baseline = doMeasure(`72px ${base}`, PROBE_TEXT);
      return withTarget > 0 && baseline > 0 && Math.abs(withTarget - baseline) > 0.5;
    });
  } catch {
    return false;
  }
}

const loadedWebFonts = new Set<string>();

/** 按需在线加载字体 CSS（只在用户点击时调用；不下载字体文件进仓库） */
export async function loadCoverWebFont(option: CoverFontOption): Promise<boolean> {
  if (!option.webCssUrl || typeof document === 'undefined') return false;
  if (!loadedWebFonts.has(option.id)) {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = option.webCssUrl;
    link.dataset.coverFont = option.id;
    document.head.appendChild(link);
    loadedWebFonts.add(option.id);
  }
  try {
    await document.fonts?.load(`72px "${option.family}"`, PROBE_TEXT);
    await document.fonts?.ready;
  } catch {
    return false;
  }
  return detectInstalledFont(option.family);
}
