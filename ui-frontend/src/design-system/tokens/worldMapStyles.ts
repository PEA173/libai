/* 世界观地图风格配色：真地形版，三套都是浅色、不深空。
 * 陆地形状由高度场等值线决定（见 worldMapTerrain），这里只管配色：
 * - 简洁（默认）：浅蓝海、清新绿陆地、分层设色+山体阴影，无衬线地名；
 * - 羊皮纸：暖米海面、赭黄陆地、等高线更明显，衬线地名；
 * - 水墨：近白宣纸海面、灰绿淡染陆地、海岸墨线最重，楷体地名，
 *   朱红只作选中色。
 * 这是地图内容色而非界面令牌——SVG 导出脱离页面也要能看，
 * 必须是具体色值，所以集中放在令牌目录统一管理。
 * 切换风格只换画法，不动地理数据（同一本书地形种子不变）。
 * - bg 是画布底色/深海色（导出文件靠它认风格）；
 * - terrain 是高度场分层设色：海三层（浅海→深海）、陆地六层
 *   （滩涂→低地→平原→丘陵→高山岩色→雪线），coast 海岸描边，
 *   contour 等高线，shade 山体阴影强度；
 * - regions[].fill 是国家/势力 Voronoi 淡色，stroke 是边界线，
 *   dot 是该区域圆点图钉的颜色；
 * - labelHalo 是地名描边光晕色（压在地形上也读得清）。
 */
export type WorldMapStyleKey = 'simple' | 'parchment' | 'ink';

export interface WorldMapStyle {
  label: string;
  /** 画布底色（浅色） */
  bg: string;
  /** 陆地填充（略亮于底色） */
  land: string;
  landStroke: string;
  regions: Array<{ fill: string; stroke: string; dot: string }>;
  /** 地名/图例字体 */
  fontFamily: string;
  labelColor: string;
  labelHalo: string;
  edge: string;
  edgeLabel: string;
  /** 传送线颜色（淡紫，与道路区分） */
  portal: string;
  selected: string;
  decor: string;
  /** 地形符号色（山峰符号/森林小树/河流） */
  mountain: string;
  mountainFill: string;
  forest: string;
  river: string;
  /** 高度场分层设色（hypsometric）+ 海岸/等高线/阴影强度 */
  terrain: TerrainPalette;
}

export interface TerrainPalette {
  seaDeep: string;
  sea: string;
  seaShallow: string;
  beach: string;
  lowland: string;
  plain: string;
  hill: string;
  highland: string;
  rock: string;
  snow: string;
  /** 森林成片底染（湿度高处叠加） */
  forestTint: string;
  /** 干旱区旱色（湿度低的低地向赭黄草原靠） */
  dryTint: string;
  /** 海岸泡沫边颜色 */
  foam: string;
  /** 纸纹颗粒强度 0~0.2（羊皮纸/水墨更重，简洁最轻） */
  grain: number;
  coast: string;
  contour: string;
  shallowLine: string;
  /** 山体阴影强度 0~1（越大体积感越强） */
  shade: number;
  /** 等高线不透明度 */
  contourOpacity: number;
}

export const WORLD_MAP_STYLES: Record<WorldMapStyleKey, WorldMapStyle> = {
  simple: {
    label: '简洁',
    bg: '#dbe9ec',
    land: '#fdfefc',
    landStroke: '#d3dbd2',
    regions: [
      { fill: '#e4efe1', stroke: '#b9d2b2', dot: '#5b8a5e' },
      { fill: '#f7ecd2', stroke: '#e3cd9c', dot: '#b9853c' },
      { fill: '#e0edf2', stroke: '#aecdd9', dot: '#4a87a0' },
      { fill: '#f4e4ee', stroke: '#dcb8cf', dot: '#a86a92' },
      { fill: '#eef0d6', stroke: '#ccd29a', dot: '#87913d' },
      { fill: '#e5e9f5', stroke: '#b6c1de', dot: '#6476ad' },
    ],
    fontFamily: '"PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif',
    labelColor: '#2f3833',
    labelHalo: '#fdfefc',
    edge: '#aebba9',
    edgeLabel: '#7c8a7c',
    portal: '#9a8ac0',
    selected: '#d95436',
    decor: '#c3cec0',
    mountain: '#5d6d57',
    mountainFill: '#cfc4a4',
    forest: '#3e6b3e',
    river: '#2f7cae',
    terrain: {
      seaDeep: '#7fb0c9', sea: '#a8cbdd', seaShallow: '#cfe8dd',
      beach: '#f0dfae', lowland: '#aecf92', plain: '#93bd76',
      hill: '#7cab64', highland: '#b39a5f', rock: '#8d7d68', snow: '#fcfdfa',
      forestTint: '#4e7f4c', dryTint: '#d9bd7d', foam: '#ffffff', grain: 0.05,
      coast: '#4c7263', contour: '#5f7f57',
      shallowLine: '#7fa8bc', shade: 0.68, contourOpacity: 0.2,
    },
  },
  parchment: {
    label: '羊皮纸',
    bg: '#e7d9b8',
    land: '#faf2dd',
    landStroke: '#d8c096',
    regions: [
      { fill: '#e9e8c8', stroke: '#c6c48e', dot: '#7d8440' },
      { fill: '#f6dfba', stroke: '#e0b978', dot: '#b07a30' },
      { fill: '#e2e4c9', stroke: '#b5ba8f', dot: '#6f7d4a' },
      { fill: '#f3dcc4', stroke: '#dda87e', dot: '#a86438' },
      { fill: '#efe3b8', stroke: '#d3ba72', dot: '#9a7d28' },
      { fill: '#e6ddc6', stroke: '#bfae8a', dot: '#7d6f4e' },
    ],
    fontFamily: '"Noto Serif SC", "Songti SC", "STSong", SimSun, serif',
    labelColor: '#4a3a24',
    labelHalo: '#faf2dd',
    edge: '#c4a97c',
    edgeLabel: '#97805c',
    portal: '#a08a68',
    selected: '#b84a32',
    decor: '#d0b98c',
    mountain: '#7d5a30',
    mountainFill: '#e0c491',
    forest: '#5f6d2e',
    river: '#4a7d99',
    terrain: {
      seaDeep: '#b3945e', sea: '#c6ab74', seaShallow: '#e0c996',
      beach: '#f2dd9f', lowland: '#c4b468', plain: '#b0a254',
      hill: '#978843', highland: '#96703c', rock: '#7d5f3d', snow: '#faf0d4',
      forestTint: '#67742f', dryTint: '#e0b96e', foam: '#fdf6dd', grain: 0.13,
      coast: '#75552c', contour: '#8a6a38',
      shallowLine: '#a8894e', shade: 0.72, contourOpacity: 0.42,
    },
  },
  ink: {
    label: '水墨',
    bg: '#e4eae6',
    land: '#fbfbf7',
    landStroke: '#c2cbc2',
    regions: [
      { fill: '#e3eae0', stroke: '#b3c2ae', dot: '#5c7260' },
      { fill: '#e8e6da', stroke: '#c2bda4', dot: '#7d765c' },
      { fill: '#dfe8e8', stroke: '#a9bfc0', dot: '#52787c' },
      { fill: '#e9e4e8', stroke: '#c0b2c0', dot: '#77647a' },
      { fill: '#e6ead9', stroke: '#b7c29c', dot: '#6d7d4e' },
      { fill: '#e0e5ec', stroke: '#aebacd', dot: '#5c6d8a' },
    ],
    fontFamily: '"KaiTi", "STKaiti", "Noto Serif SC", "Songti SC", serif',
    labelColor: '#2e3532',
    labelHalo: '#fbfbf7',
    edge: '#aeb8ae',
    edgeLabel: '#79857a',
    portal: '#8d84a8',
    selected: '#c0392b',
    decor: '#bfc9bf',
    mountain: '#43564a',
    mountainFill: '#c9cdb4',
    forest: '#3f5f47',
    river: '#3d6e84',
    terrain: {
      seaDeep: '#a9bfb4', sea: '#c3d2c6', seaShallow: '#dde7da',
      beach: '#ece2c6', lowland: '#b3c69b', plain: '#9db787',
      hill: '#7f9c72', highland: '#9a9470', rock: '#767a6c', snow: '#fcfcf6',
      forestTint: '#55755a', dryTint: '#cdbb8d', foam: '#fbfbf2', grain: 0.1,
      coast: '#37473e', contour: '#64755f',
      shallowLine: '#8ba391', shade: 0.6, contourOpacity: 0.3,
    },
  },
};

/**
 * 深色主题适配：软件切深色时地图跟着深底（不写死浅底）。
 * 三风格各一套深色版——简洁深板岩海+暗绿陆地、羊皮纸深棕纸面、
 * 水墨近黑宣纸+灰绿淡染；地形分层设色整体压暗但层次还在，
 * 雪线/地名保持亮色可读。组件按 useSettingsStore 的 theme 选
 * 浅/深，SVG 导出带当前主题的配色（具体色值，脱离页面可看）。
 */
export const WORLD_MAP_STYLES_DARK: Record<WorldMapStyleKey, WorldMapStyle> = {
  simple: {
    label: '简洁',
    bg: '#16242c',
    land: '#24382e',
    landStroke: '#3d5a4c',
    regions: [
      { fill: '#2c4a34', stroke: '#4a7a56', dot: '#8fce9a' },
      { fill: '#4a3d24', stroke: '#8a713f', dot: '#e3b96a' },
      { fill: '#27404e', stroke: '#4a7086', dot: '#8fc3dd' },
      { fill: '#422e3c', stroke: '#7a5570', dot: '#dda8cc' },
      { fill: '#3d4226', stroke: '#6f7a42', dot: '#c3cf7d' },
      { fill: '#2e3550', stroke: '#55639a', dot: '#a3b1e3' },
    ],
    fontFamily: '"PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif',
    labelColor: '#e8f0e9',
    labelHalo: '#1c2b26',
    edge: '#7d9484',
    edgeLabel: '#a9bda9',
    portal: '#b3a3dd',
    selected: '#ff7a59',
    decor: '#4a6355',
    mountain: '#b8c4ae',
    mountainFill: '#3d4f3c',
    forest: '#5d9668',
    river: '#5fa8d4',
    terrain: {
      seaDeep: '#0d1c26', sea: '#17303f', seaShallow: '#26505a',
      beach: '#77693f', lowland: '#2f5233', plain: '#3a6338',
      hill: '#4a703c', highland: '#75603a', rock: '#6b5f4f', snow: '#eef3f0',
      forestTint: '#1f4a2c', dryTint: '#8a713f', foam: '#cfe4e2', grain: 0.05,
      coast: '#8fb8a2', contour: '#5f8a63',
      shallowLine: '#2e5a6b', shade: 0.78, contourOpacity: 0.26,
    },
  },
  parchment: {
    label: '羊皮纸',
    bg: '#2b2114',
    land: '#3d2f1c',
    landStroke: '#6e5836',
    regions: [
      { fill: '#45401f', stroke: '#7d7742', dot: '#d3cf8a' },
      { fill: '#4f3a1e', stroke: '#96703a', dot: '#ecb96e' },
      { fill: '#3c4028', stroke: '#6d7448', dot: '#b9c48c' },
      { fill: '#4c3220', stroke: '#8f5f3a', dot: '#e0a878' },
      { fill: '#4a3f1c', stroke: '#8a7738', dot: '#dec878' },
      { fill: '#423a28', stroke: '#77694a', dot: '#c9b992' },
    ],
    fontFamily: '"Noto Serif SC", "Songti SC", "STSong", SimSun, serif',
    labelColor: '#f0e2c4',
    labelHalo: '#332818',
    edge: '#a8895c',
    edgeLabel: '#c4ab7d',
    portal: '#c9b083',
    selected: '#ff8a66',
    decor: '#6e5836',
    mountain: '#d3af6e',
    mountainFill: '#54401f',
    forest: '#7d8f45',
    river: '#7fb0c4',
    terrain: {
      seaDeep: '#1c1206', sea: '#2e2010', seaShallow: '#46341a',
      beach: '#866e3a', lowland: '#5c5426', plain: '#6b5e2a',
      hill: '#7d6830', highland: '#86622e', rock: '#75593a', snow: '#f4ead2',
      forestTint: '#47501f', dryTint: '#99753a', foam: '#e8d9ae', grain: 0.13,
      coast: '#d3af6e', contour: '#b08d4e',
      shallowLine: '#5f4a26', shade: 0.78, contourOpacity: 0.46,
    },
  },
  ink: {
    label: '水墨',
    bg: '#171c1a',
    land: '#232b27',
    landStroke: '#46544c',
    regions: [
      { fill: '#2c3d31', stroke: '#4f6b57', dot: '#9fc4a8' },
      { fill: '#3a382a', stroke: '#6b6750', dot: '#c9c29a' },
      { fill: '#28383a', stroke: '#4a666b', dot: '#93bcc0' },
      { fill: '#362e38', stroke: '#63556b', dot: '#bfa8c9' },
      { fill: '#333d28', stroke: '#5d6e47', dot: '#b3c48f' },
      { fill: '#2a3242', stroke: '#4f5d7d', dot: '#a3b3d1' },
    ],
    fontFamily: '"KaiTi", "STKaiti", "Noto Serif SC", "Songti SC", serif',
    labelColor: '#e6ebe4',
    labelHalo: '#202723',
    edge: '#7d8a80',
    edgeLabel: '#a9b5a9',
    portal: '#a99cc9',
    selected: '#ff6b57',
    decor: '#46544c',
    mountain: '#b4c2b2',
    mountainFill: '#36443a',
    forest: '#7ba586',
    river: '#6f9eb4',
    terrain: {
      seaDeep: '#0f1512', sea: '#1a2420', seaShallow: '#2a3a32',
      beach: '#68624a', lowland: '#2e4630', plain: '#3a563a',
      hill: '#4c6a48', highland: '#66624a', rock: '#5f6257', snow: '#f2f2ec',
      forestTint: '#274631', dryTint: '#7d7350', foam: '#dde5da', grain: 0.1,
      coast: '#c8d2c8', contour: '#71836c',
      shallowLine: '#3a4f44', shade: 0.7, contourOpacity: 0.34,
    },
  },
};
