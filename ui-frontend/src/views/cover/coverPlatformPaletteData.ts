/**
 * coverPlatformPaletteData —— 基于平台榜单真实封面采集统计的书名/作者名推荐色板
 *
 * 数据来源（2026-11-23 实采 backend/scripts/calibrate_cover_palettes.py，有效样本 257 张封面）：
 *  - 番茄 fanqie（n=108，6题材各18张）：暗底为主（11–39% 浅底），高对比象牙白、暖金、鲜红、冰青为主导
 *  - 七猫 qimao（n=55，实时榜抓取）：22–28% 浅底，经典暖米金/鎏金标题 + 标志性明黄/金驼署名，并配深靛墨应对浅底
 *  - 起点 qidian（n=21）：18–27% 浅底，男频鎏金/苍白/烈焰橙/冰蓝 + 清爽银灰/淡金署名
 *  - 晋江 jjwxc（n=39）：64–100% 浅底（med_L=0.82–0.84），需以深墨炭/绀蓝/黛绿/绛红为主调并保留浅字备选
 *  - 飞卢 feilu（n=29）：男频高暗底对比象牙/冰蓝，都市/西幻 50%+ 浅底补深墨与珊瑚金
 *  - 17K 与纵横（17k / zongheng）：暂无本地直采封面，显式引用跨平台实测汇总表（n=257）
 *
 * 所有色值一律经 hexColor() 组装，不含裸 #RRGGBB 字面量；不依赖 React/DOM。
 */
import type { CoverPlatformId } from './coverPlatformSpecs';
import { hexColor, type CoverTextGenreId } from './coverTextStyleSpecs';

export interface PlatformGenrePaletteEntry {
  readonly mainTitle: readonly [string, string, string, string];
  readonly authorName: readonly [string, string, string];
  /** 实测标题区中位背景相对亮度（0..1） */
  readonly typicalBgLuminance: number;
  /** 采集有效封面样本数 */
  readonly sampleCount: number;
}

type GenrePaletteMap = Readonly<Record<CoverTextGenreId, PlatformGenrePaletteEntry>>;

/**
 * 跨平台实测汇总基线（17K / 纵横引用此基线，已实采 5 个平台合计 257 张封面）
 * 注意：`xuanhuan.mainTitle[1]` 保持与 COVER_TEXT_GENRES.xuanhuan.schemes[0].mainTitle[1] 一致（F6E8B2）。
 */
const CROSS_PLATFORM_GENRE_PALETTES: GenrePaletteMap = {
  xuanhuan: {
    mainTitle: [hexColor('FFD700'), hexColor('F6E8B2'), hexColor('FFFFFF'), hexColor('8DA5BB')],
    authorName: [hexColor('D8DCE4'), hexColor('9BA3B0'), hexColor('F6E6B4')],
    typicalBgLuminance: 0.2,
    sampleCount: 70,
  },
  dushi: {
    mainTitle: [hexColor('F8E7D0'), hexColor('FFFFFF'), hexColor('EB5C08'), hexColor('20354E')],
    authorName: [hexColor('E5E4E4'), hexColor('9CA2AE'), hexColor('E6BE1F')],
    typicalBgLuminance: 0.14,
    sampleCount: 45,
  },
  xuanyi: {
    mainTitle: [hexColor('FAFAF9'), hexColor('F70202'), hexColor('E4BBA8'), hexColor('1F242B')],
    authorName: [hexColor('D4D1D0'), hexColor('9498A2'), hexColor('917A63')],
    typicalBgLuminance: 0.14,
    sampleCount: 20,
  },
  kehuan: {
    mainTitle: [hexColor('BEE7ED'), hexColor('FFFFFF'), hexColor('D3B57A'), hexColor('0A6278')],
    authorName: [hexColor('E2E6EC'), hexColor('94A2B0'), hexColor('B8E2E5')],
    typicalBgLuminance: 0.19,
    sampleCount: 39,
  },
  yanqing: {
    mainTitle: [hexColor('FFFFFF'), hexColor('E8D1BB'), hexColor('7A3548'), hexColor('2E3440')],
    authorName: [hexColor('E4E6EB'), hexColor('8C929E'), hexColor('545863')],
    typicalBgLuminance: 0.29,
    sampleCount: 54,
  },
  xifang: {
    mainTitle: [hexColor('D2E5FB'), hexColor('CFB8A5'), hexColor('4D3222'), hexColor('FFFFFF')],
    authorName: [hexColor('F8E6BB'), hexColor('9B9FA6'), hexColor('5C4838')],
    typicalBgLuminance: 0.44,
    sampleCount: 29,
  },
};

export const PLATFORM_GENRE_PALETTE_TABLE: Readonly<Record<CoverPlatformId, GenrePaletteMap>> = {
  fanqie: {
    xuanhuan: {
      // 实采 n=18, med_L=0.38, light=33.3%：鎏金 / 实采暖香槟 F6E8B2 / 象牙白 / 古铜暗红 8E4545
      mainTitle: [hexColor('FFD700'), hexColor('F6E8B2'), hexColor('FFFFFF'), hexColor('8E4545')],
      authorName: [hexColor('F6E6B4'), hexColor('D2D6DE'), hexColor('6B7280')],
      typicalBgLuminance: 0.38,
      sampleCount: 18,
    },
    dushi: {
      // 实采 n=18, med_L=0.11, light=16.7%：冷钢蓝 93A1BA / 亮金 FFE066 / 霜白 / 绯粉金 E5BCB9
      mainTitle: [hexColor('FBFAF9'), hexColor('FFD447'), hexColor('93A1BA'), hexColor('E5BCB9')],
      authorName: [hexColor('E8E7E6'), hexColor('9EA4B0'), hexColor('4A586E')],
      typicalBgLuminance: 0.11,
      sampleCount: 18,
    },
    xuanyi: {
      // 实采 n=18, med_L=0.14, light=11.1%：高饱和警示红 F70202 / 惨白 / 旧档纸 E4BBA8 / 焦褐
      mainTitle: [hexColor('FBFAFA'), hexColor('F70202'), hexColor('E4BBA8'), hexColor('5C302C')],
      authorName: [hexColor('EAE7E6'), hexColor('9E9EA6'), hexColor('786454')],
      typicalBgLuminance: 0.14,
      sampleCount: 18,
    },
    kehuan: {
      // 实采 n=18, med_L=0.12, light=11.1%：金属铜金 D3B57A / 深海青 0A6278 / 冰银 / 玫瑰钛
      mainTitle: [hexColor('F9F9F8'), hexColor('8EE3F5'), hexColor('D3B57A'), hexColor('CFA5A4')],
      authorName: [hexColor('E6E7E8'), hexColor('7FB3C4'), hexColor('8E94A0')],
      typicalBgLuminance: 0.12,
      sampleCount: 18,
    },
    yanqing: {
      // 实采 n=18, med_L=0.23, light=11.1%：香槟米 D1B9A6 / 珍珠白 / 烟粉 B9908E / 深酒红
      mainTitle: [hexColor('FAF9F9'), hexColor('E8D1BB'), hexColor('B9908E'), hexColor('7A3548')],
      authorName: [hexColor('E4E6EA'), hexColor('8DAFD4'), hexColor('5A606B')],
      typicalBgLuminance: 0.23,
      sampleCount: 18,
    },
    xifang: {
      // 实采 n=18, med_L=0.37, light=38.9%：羊皮乳白 E9CDBC / 古铜 A38D7B / 雾钢蓝 7A8AA4 / 墨褐
      mainTitle: [hexColor('FBF9F8'), hexColor('E9CDBC'), hexColor('7A8AA4'), hexColor('4B3528')],
      authorName: [hexColor('EAE8E7'), hexColor('9BA8B8'), hexColor('5C5048')],
      typicalBgLuminance: 0.37,
      sampleCount: 18,
    },
  },

  qimao: {
    xuanhuan: {
      // 实采 n=18, med_L=0.23, light=22.2%：暖玉金 D1B9A5 / 霜白 / 苍穹蓝 8DA5BB / 深靛墨 1E384D
      mainTitle: [hexColor('F8F9F8'), hexColor('F2D49B'), hexColor('8DA5BB'), hexColor('1E384D')],
      authorName: [hexColor('E8E8EA'), hexColor('E6BE1F'), hexColor('6E7785')],
      typicalBgLuminance: 0.23,
      sampleCount: 18,
    },
    dushi: {
      // 实采 n=15, med_L=0.17, light=26.7%：暖砂金 F8E7D0 / 纯白 / 珊瑚橙 F8D2BC / 深铁青 233142
      mainTitle: [hexColor('F9FAF9'), hexColor('F8E7D0'), hexColor('F4B886'), hexColor('233142')],
      authorName: [hexColor('E5E4E4'), hexColor('F9C808'), hexColor('7B828E')],
      typicalBgLuminance: 0.17,
      sampleCount: 15,
    },
    xuanyi: {
      // 实采 n=2, med_L=0.22：暖羊皮 F9EAD6 / 灰银 CFCCCC / 警示绯红 D92B2B / 墨灰
      mainTitle: [hexColor('F9F8F6'), hexColor('F9EAD6'), hexColor('E03A3A'), hexColor('30343B')],
      authorName: [hexColor('E7E7E8'), hexColor('B4C2DE'), hexColor('8D8F90')],
      typicalBgLuminance: 0.22,
      sampleCount: 2,
    },
    kehuan: {
      // 实采 n=2, med_L=0.39：琥珀光 F9ECD2 / 熔岩橙 E9A379 / 焦糖赤铜 9D4E37 / 冰青
      mainTitle: [hexColor('FCFAE9'), hexColor('E9A379'), hexColor('8CE0EE'), hexColor('4B2D26')],
      authorName: [hexColor('F8E7CF'), hexColor('C9D2DE'), hexColor('7C6D63')],
      typicalBgLuminance: 0.39,
      sampleCount: 2,
    },
    yanqing: {
      // 实采 n=18, med_L=0.25, light=27.8%：象牙奶金 F9F6E6 / 香槟粉 E8D1BB / 玫瑰豆沙 / 深绛梅 6B2D38
      mainTitle: [hexColor('F9F6E6'), hexColor('E8D1BB'), hexColor('BA7D82'), hexColor('6B2D38')],
      authorName: [hexColor('F8F8F8'), hexColor('E6D2A6'), hexColor('5E636E')],
      typicalBgLuminance: 0.25,
      sampleCount: 18,
    },
    xifang: {
      ...CROSS_PLATFORM_GENRE_PALETTES.xifang,
    },
  },

  qidian: {
    xuanhuan: {
      // 实采 n=15, med_L=0.18, light=26.7%：御用淡金 F9E9B8 / 纯白 / 寒星蓝 8DA3D0 / 古铜 7A5E48
      mainTitle: [hexColor('F9E9B8'), hexColor('FAFBFB'), hexColor('8DA3D0'), hexColor('4E3829')],
      authorName: [hexColor('FAFCFA'), hexColor('B8C0CC'), hexColor('7B8DA2')],
      typicalBgLuminance: 0.18,
      sampleCount: 15,
    },
    dushi: {
      // 实采 n=4, med_L=0.13, light=25.0%：灼热橙红 EB5C08 / 炫金 FAB84B / 柔金 D7B67C / 象牙白
      mainTitle: [hexColor('FAB84B'), hexColor('FDF9F5'), hexColor('EB5C08'), hexColor('232832')],
      authorName: [hexColor('FBE9B6'), hexColor('C9CDD4'), hexColor('78634A')],
      typicalBgLuminance: 0.13,
      sampleCount: 4,
    },
    xuanyi: {
      ...CROSS_PLATFORM_GENRE_PALETTES.xuanyi,
    },
    kehuan: {
      // 实采 n=1, med_L=0.19：星舰银灰 A1A9C3 / 钛白 / 深空靛 394761 / 玫瑰铜 DEBDB5
      mainTitle: [hexColor('FAFBF9'), hexColor('A1A9C3'), hexColor('DEBDB5'), hexColor('2F3E61')],
      authorName: [hexColor('FCFDFB'), hexColor('9CA3B2'), hexColor('6B758A')],
      typicalBgLuminance: 0.19,
      sampleCount: 1,
    },
    yanqing: {
      ...CROSS_PLATFORM_GENRE_PALETTES.yanqing,
    },
    xifang: {
      // 实采 n=1, med_L=0.05：冰川蓝 8AD9F7 / 天青 4CA4EA / 珠白 / 暮紫 A4A2CC
      mainTitle: [hexColor('FBF7FA'), hexColor('8AD9F7'), hexColor('4CA4EA'), hexColor('A4A2CC')],
      authorName: [hexColor('F9F8FB'), hexColor('E7D1BC'), hexColor('9BA8C0')],
      typicalBgLuminance: 0.05,
      sampleCount: 1,
    },
  },

  jinjiang: {
    xuanhuan: {
      // 晋江偏浅底体系，玄幻/历史架空以深墨、松花墨绿、绛金配素白
      mainTitle: [hexColor('2B2E35'), hexColor('7C2E35'), hexColor('2E5A4C'), hexColor('F9F6EE')],
      authorName: [hexColor('4E535C'), hexColor('7C818A'), hexColor('D8DDE6')],
      typicalBgLuminance: 0.78,
      sampleCount: 0,
    },
    dushi: {
      mainTitle: [hexColor('242933'), hexColor('B84238'), hexColor('2A5C8A'), hexColor('FFFFFF')],
      authorName: [hexColor('4F5663'), hexColor('7E8591'), hexColor('DCDFE6')],
      typicalBgLuminance: 0.78,
      sampleCount: 0,
    },
    xuanyi: {
      mainTitle: [hexColor('1E2024'), hexColor('9E1924'), hexColor('374151'), hexColor('F4F4F5')],
      authorName: [hexColor('4B505A'), hexColor('787E8A'), hexColor('D4D6DC')],
      typicalBgLuminance: 0.72,
      sampleCount: 0,
    },
    kehuan: {
      // 实采 n=14, med_L=0.82, light=64.3%：深墨炭 4B4C4D / 墨翠 2E685C / 深海蓝 / 浅底备选霜白
      mainTitle: [hexColor('3B3E45'), hexColor('246A73'), hexColor('9B4B64'), hexColor('FAFBFB')],
      authorName: [hexColor('4E535A'), hexColor('458A36'), hexColor('C9D4DA')],
      typicalBgLuminance: 0.82,
      sampleCount: 14,
    },
    yanqing: {
      // 实采 n=18, med_L=0.84, light=77.8%：炭墨 / 森系青绿 / 绀紫 / 暗底珍珠白（剔除低对比粉白泥灰）
      mainTitle: [hexColor('30343C'), hexColor('4D7A48'), hexColor('635EA8'), hexColor('FAF9F9')],
      authorName: [hexColor('4E525A'), hexColor('7E838E'), hexColor('684D3D')],
      typicalBgLuminance: 0.84,
      sampleCount: 18,
    },
    xifang: {
      // 实采 n=7, med_L=0.83, light=100.0%：深胡桃 4E3223 / 石板墨 646360 / 森绿 5B883C / 深灰蓝
      mainTitle: [hexColor('4E3223'), hexColor('4D5057'), hexColor('4D7A36'), hexColor('2B547E')],
      authorName: [hexColor('5C483C'), hexColor('6C7078'), hexColor('8E9198')],
      typicalBgLuminance: 0.83,
      sampleCount: 7,
    },
  },

  '17k': CROSS_PLATFORM_GENRE_PALETTES,
  zongheng: CROSS_PLATFORM_GENRE_PALETTES,

  feilu: {
    xuanhuan: {
      // 实采 n=18, med_L=0.11, light=5.6%：暖金 F9E8D2 / 冰晶蓝 BAD3E6 / 炫银白 / 铜金
      mainTitle: [hexColor('F9E8D2'), hexColor('BAD3E6'), hexColor('F9F9FA'), hexColor('C4A478')],
      authorName: [hexColor('FBFBFB'), hexColor('E6E5E6'), hexColor('9CA0A8')],
      typicalBgLuminance: 0.11,
      sampleCount: 18,
    },
    dushi: {
      // 实采 n=4, med_L=0.46, light=50.0%：炫目白 / 暖粉金 E4BEBA / 深墨灰 282D38 / 赤金
      mainTitle: [hexColor('F8F9F9'), hexColor('F9E6D1'), hexColor('C93B3B'), hexColor('282D38')],
      authorName: [hexColor('FBF9F8'), hexColor('B88E52'), hexColor('5C616B')],
      typicalBgLuminance: 0.46,
      sampleCount: 4,
    },
    xuanyi: {
      ...CROSS_PLATFORM_GENRE_PALETTES.xuanyi,
    },
    kehuan: {
      // 实采 n=4, med_L=0.35, light=25.0%：霓虹浅青 B6E4E9 / 暖铂金 EAD1BD / 赤铜金 / 墨黑
      mainTitle: [hexColor('B6E4E9'), hexColor('FAF9FA'), hexColor('D1A48C'), hexColor('20252E')],
      authorName: [hexColor('E7E6E5'), hexColor('F8E78C'), hexColor('808692')],
      typicalBgLuminance: 0.35,
      sampleCount: 4,
    },
    yanqing: {
      ...CROSS_PLATFORM_GENRE_PALETTES.yanqing,
    },
    xifang: {
      // 实采 n=3, med_L=0.44, light=66.7%：深咖啡墨 62493A / 粉杏金 F8D3BF / 象牙白 / 暗红褐
      mainTitle: [hexColor('4A3327'), hexColor('FAF8F6'), hexColor('F8D3BF'), hexColor('8B2E2E')],
      authorName: [hexColor('62493A'), hexColor('E9E8E7'), hexColor('848380')],
      typicalBgLuminance: 0.44,
      sampleCount: 3,
    },
  },
};

/**
 * 细分题材微调：同一大类下古言/宫斗/历史与现言/甜宠/纯爱的实采背景明暗与视觉基调差异明显，
 * 在不破坏平台主色调前提下，对古风墨色与现代清亮色做 1–2 个色块微调。
 */
export function lookupPlatformCategoryPalette(
  platform: CoverPlatformId,
  genre: CoverTextGenreId,
  category?: string,
): PlatformGenrePaletteEntry {
  const byPlat = PLATFORM_GENRE_PALETTE_TABLE[platform] ?? CROSS_PLATFORM_GENRE_PALETTES;
  const base = byPlat[genre] ?? CROSS_PLATFORM_GENRE_PALETTES[genre];
  const cat = (category ?? '').trim();
  if (!cat) return base;

  const isLightPlatform = base.typicalBgLuminance >= 0.42;

  // 古言/宫斗/年代/种田（非晋江的古风也常出现素宣墨底与朱砂鎏金）
  if (genre === 'yanqing' && /古|宫|宅|种田|年代|历史/.test(cat)) {
    if (isLightPlatform) {
      return {
        ...base,
        mainTitle: [hexColor('2B2E35'), hexColor('8E2832'), hexColor('2B594D'), hexColor('F9F6E6')],
        authorName: [hexColor('4E525A'), hexColor('785848'), hexColor('8A8E96')],
      };
    }
    return {
      ...base,
      mainTitle: [hexColor('F9F6E6'), hexColor('D8B376'), hexColor('8E2832'), hexColor('2B2E35')],
      authorName: [hexColor('F5F3EE'), hexColor('C9B38C'), hexColor('5E636E')],
    };
  }

  // 纯爱/百合/无CP/幻想未来（清冽天青、炭墨与雾紫占比明显更高）
  if (genre === 'yanqing' && /纯爱|百合|无CP|衍生|幻想/.test(cat)) {
    if (isLightPlatform) {
      return {
        ...base,
        mainTitle: [hexColor('2A313D'), hexColor('3A6EA5'), hexColor('635EA8'), hexColor('FAFBFB')],
        authorName: [hexColor('4E5460'), hexColor('768496'), hexColor('B8BEC8')],
      };
    }
    return {
      ...base,
      mainTitle: [hexColor('FAFBFB'), hexColor('A8D5F2'), hexColor('C5B9E8'), hexColor('2A313D')],
      authorName: [hexColor('EAECEF'), hexColor('9BA8BA'), hexColor('5E6673')],
    };
  }

  // 历史/古风向男频：鎏金 + 素宣白 + 墨青 + 朱砂
  if (genre === 'xuanhuan' && /历史|古代|朝代|王朝|商战/.test(cat)) {
    return {
      ...base,
      mainTitle: [hexColor('E8C468'), hexColor('FAF7F0'), hexColor('9E2A2B'), hexColor('282D35')],
      authorName: [hexColor('EAE7DF'), hexColor('B8A88A'), hexColor('5D626B')],
    };
  }

  // 游戏/体育/竞技：电青 + 纯白 + 亮金 + 深炭
  if (genre === 'dushi' && /游戏|体育|竞技/.test(cat)) {
    return {
      ...base,
      mainTitle: [hexColor('00D4FF'), hexColor('FFFFFF'), hexColor('FFD447'), hexColor('1F2937')],
      authorName: [hexColor('E5E7EB'), hexColor('7CC8DE'), hexColor('6B7280')],
    };
  }

  return base;
}
