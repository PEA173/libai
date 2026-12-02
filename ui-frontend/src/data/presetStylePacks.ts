/**
 * G-001 12 Style Packs — 数据驱动预设风格
 * 基于 WriterHelper F-010 机制重建，内容为原创结构化描述（非直接复制受保护文本）
 * 每个风格包含：用词/句式/文风维度 + 标杆作者 + 高频词 + 金句
 */
import type { StyleProfile } from '../utils/styleProfile';

export const PRESET_STYLE_PACKS: StyleProfile[] = [
  {
    id: 'preset-romance',
    name: '言情 · 心动拉扯',
    description: '细腻情感、微动作传情，克制与试探中谈情',
    overallStyleSummary: '以情感为绝对主线，节奏如潮水退进，用微动作与感官词（眼神/指尖/气息）替代直陈喜欢；长短句交错，句尾留白，克制比汹涌更有力。',
    styleFeatures: [
      { name: '用词习惯', description: '多用微动作与程度副词（忽然/竟/偏偏/终于）放大在意', examples: ['耳根发烫', '目光躲闪', '欲言又止'] },
      { name: '句式结构', description: '短句定格心动，长句铺陈心理；自问自答写拉扯', examples: ['她忍不住想，他到底有没有放在心上？'] },
      { name: '文风文笔', description: '克制留白，让读者替主角心酸；伏笔闭环', examples: ['第一次心动用慢镜头'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-ancient',
    name: '古风 · 典雅含蓄',
    description: '意境营造、留白韵味，书卷气中见权谋',
    overallStyleSummary: '多短句与四字格，借风物酿意境（月/雪/落花）；话不说尽，以光影时序器物为情绪注脚，越痛字面越平静。',
    styleFeatures: [
      { name: '用词习惯', description: '动词凝练（负手/凭栏/剪烛），物象替情绪', examples: ['疏影', '衣袂', '清浅'] },
      { name: '句式结构', description: '短句为骨，舒缓长句点缀；对仗写景', examples: ['话未出口，先红了眼眶'] },
      { name: '文风文笔', description: '以景入题，典雅不堆砌，对白合礼', examples: ['借一盏灯，替她照完后半生归路'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-wuxia',
    name: '武侠 · 快意恩仇',
    description: '侠义风骨、招式画面感，苍凉洒脱',
    overallStyleSummary: '动词干脆有力，一招一式见筋骨；短句推战局，出手快收势慢，重诺与取舍高于煽情。',
    styleFeatures: [
      { name: '用词习惯', description: '重江湖价值词（快意/恩怨/重诺/风霜）', examples: ['剑芒', '身法', '快意恩仇'] },
      { name: '句式结构', description: '镜头式分句：身姿→一招→收势', examples: ['剑未出鞘，杀气已至'] },
      { name: '文风文笔', description: '恩仇有契约感，高手对决重气势', examples: ['赴的是一句当年承诺'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-xuanhuan',
    name: '玄幻 · 史诗升级',
    description: '宏大世界观、境界分明、热血逆袭',
    overallStyleSummary: '境界名词作刻度（灵气/秘境/血脉），力量外化为山河回应；成长如登山，底牌有代价，伏笔回收。',
    styleFeatures: [
      { name: '用词习惯', description: '宏大意象（天穹/星辰/古碑）抬史诗感', examples: ['境界', '秘境', '造化'] },
      { name: '句式结构', description: '战斗三段：蓄力-对撞-余波+反转', examples: ['那一掌未落，诸山先低三寸'] },
      { name: '文风文笔', description: '设定挤牙膏，前后自洽', examples: ['所谓机缘，不过是有人替你试过死路'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-suspense',
    name: '悬疑 · 冷峻反转',
    description: '悬念牵引、细节伏笔、证据链可验证',
    overallStyleSummary: '冷峻白描让事实说话，专业词撑可信度；双线并进，时间线是命门，谎言必在时间留破绽。',
    styleFeatures: [
      { name: '用词习惯', description: '动词名词多，形容词少；点到为止', examples: ['案卷', '时间线', '不在场证明'] },
      { name: '句式结构', description: '短句连环，一问一答如对弈', examples: ['一个谎言要十个圆，第十一个必露馅'] },
      { name: '文风文笔', description: '信息挤牙膏，反转意外却合理', examples: ['真相在最显眼处，只是没人敢信'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-horror',
    name: '恐怖 · 氛围压迫',
    description: '民俗禁忌、规则感、留白惊悚',
    overallStyleSummary: '日常物错位（灯/镜/门），感官递进（温度→声音→视觉），规则一经确立始终如一，结尾留半掩门。',
    styleFeatures: [
      { name: '用词习惯', description: '寻常名词错位即瘆人', examples: ['禁忌', '回廊', '影子'] },
      { name: '句式结构', description: '平静叙述包异样，“一切如常，只是…”', examples: ['镜子里的人慢了半拍'] },
      { name: '文风文笔', description: '给生路幻觉再堵死', examples: ['那扇门从外反锁，门内却传来敲门声'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-scifi',
    name: '科幻 · 冷峻自洽',
    description: '宏大设定自洽、时间尺度、人性落点',
    overallStyleSummary: '术语点到为止，名词求冰冷精确；长句铺宏大，短句收个体，宏大落到一个动作。',
    styleFeatures: [
      { name: '用词习惯', description: '精确名词（信号/轨道/氧气存量）', examples: ['星舰', '观测站', '轨道'] },
      { name: '句式结构', description: '对比并联：宇宙寂静×值班员揉眼', examples: ['别抬头，三字预警胜千言'] },
      { name: '文风文笔', description: '先自洽再奇诡，以时间放大情感', examples: ['信号穿过四十年，只为报一声平安'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-urban',
    name: '都市 · 烟火真实',
    description: '职场/生活/情感交织，细节见真实',
    overallStyleSummary: '用通勤/加班/租房等日常锚点真实感，对白口语自然，情绪在琐碎中累积。',
    styleFeatures: [
      { name: '用词习惯', description: '生活化动词与城市意象', examples: ['霓虹', '地铁', '加班'] },
      { name: '句式结构', description: '对话驱动，短平快', examples: ['“今晚加班吗？”“看老板脸色。”'] },
      { name: '文风文笔', description: '小确幸与高压并置', examples: ['便利店的热咖啡焐热整条巷子'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-history',
    name: '历史 · 厚重考据',
    description: '朝代质感、人物裹挟于大势',
    overallStyleSummary: '考据克制不掉书袋，以小人物视角切大历史，器物/礼制/称谓合乎时代。',
    styleFeatures: [
      { name: '用词习惯', description: '时代器物与职官称谓', examples: ['奏折', '驿站', '御史'] },
      { name: '句式结构', description: '编年体分段，夹叙夹议', examples: ['那年秋税，比往年早了半月'] },
      { name: '文风文笔', description: '大势不可逆，小人物挣扎', examples: ['一纸诏书，改了三代人的路'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-healing',
    name: '治愈 · 温柔日常',
    description: '平淡温馨、细水长流、小确幸',
    overallStyleSummary: '慢节奏，写光/风/食物等日常治愈物，情绪如温水，创伤轻描淡写作陪伴。',
    styleFeatures: [
      { name: '用词习惯', description: '温柔感官词', examples: ['微光', '晚风', '热汤'] },
      { name: '句式结构', description: '舒缓长句，句尾带余温', examples: ['那盏灯一直为她留着'] },
      { name: '文风文笔', description: '不贩卖焦虑，给出路', examples: ['天总会亮，粥总会热'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-hotblood',
    name: '热血 · 燃向成长',
    description: '逆袭、羁绊、燃点密集',
    overallStyleSummary: '节奏快，燃点密集；喊口号前必有铺垫，胜利靠汗水与羁绊换来。',
    styleFeatures: [
      { name: '用词习惯', description: '热血动词与团队词', examples: ['逆袭', '羁绊', '觉醒'] },
      { name: '句式结构', description: '排比蓄力，短句点燃', examples: ['再来一次！'] },
      { name: '文风文笔', description: '败—练—再战循环', examples: ['摔倒就爬起，这就是答案'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
  {
    id: 'preset-comedy',
    name: '搞笑 · 轻松解压',
    description: '反差、吐槽、包袱密集但不低俗',
    overallStyleSummary: '用反差与意外造包袱，吐槽克制，避免谐音梗堆砌，笑后有余味。',
    styleFeatures: [
      { name: '用词习惯', description: '口语吐槽与夸张', examples: ['离谱', '救命', '破防'] },
      { name: '句式结构', description: '先正经后转折', examples: ['他深吸一口气，然后被呛到了'] },
      { name: '文风文笔', description: '包袱为情节服务', examples: ['计划很完美，除了执行的人'] },
    ],
    createdAt: '2026-09-01T00:00:00Z',
    updatedAt: '2026-09-01T00:00:00Z',
  },
];

export function getPresetStylePackById(id: string): StyleProfile | null {
  return PRESET_STYLE_PACKS.find(p => p.id === id) || null;
}
