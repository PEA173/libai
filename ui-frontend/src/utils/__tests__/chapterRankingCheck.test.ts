import { describe, it, expect } from 'vitest';
import { analyzeChapterRanking } from '../chapterRankingCheck';
import { analyzeLocalProseMetrics } from '../localProseMetrics';

/** 对照样本：平庸流水账 vs 优质钩子章（证据 .work-editor-p1/B-check-dimensions/samples.ts） */
// 对照样本：平庸（流水账/无钩子无爽点平收）vs 优质（危机+悬念源+兑现+章末钩）
const MEDIOCRE_CHAPTER = [
'清晨的阳光洒进小院，林小满起床洗漱，换了一身干净的衣裳，慢慢走到厨房里。',
'“今天天气真不错。”她自言自语道，给自己煮了一碗热腾腾的面条，还加了一个鸡蛋。',
'吃完早饭，她坐在窗边看了一会儿书，书里讲的是山川地理和各地风物，写得十分详细。',
'这个世界很大，有很多国家和城池，每个地方都有自己的风俗习惯和修炼方法，境界由低到高分为很多层。',
'中午她去街上买了些菜，街上人来人往很热闹，卖糖葫芦的老爷爷笑呵呵地和她打招呼。',
'“小满，又来买菜啦？”“是呀，今天的青菜真新鲜。”两个人聊了几句家常，气氛十分融洽。',
'下午她在院子里浇花，茉莉花开得正好，香气淡淡的，让人心情舒畅，什么烦恼都没有了。',
'邻居王婶送来一盘刚蒸好的包子，她连声道谢，两个人坐在石凳上聊了聊最近的天气和收成。',
'傍晚她做了一顿简单的晚饭，吃完后在院子里散步消食，看着天边的晚霞一点点变暗。',
'她想，明天也是平静的一天吧。洗漱完毕，她躺到床上，很快就睡着了，一夜无梦。',
].join('\n');

const QUALITY_CHAPTER = [
'退婚书拍在脸上时，林澈嘴角的血还没擦干。',
'“三天后宗门大比，你若还是炼气一层，就滚出内门。”长老把他的身份牌扔进泥里，围观弟子哄笑出声。',
'林澈没捡。他盯着掌心——昨夜觉醒的词条面板上，第一行字正在渗血：。',
'为什么是妹妹？她明明在三百里外的药王谷闭关。面板没有解释，只弹出第二行：。',
'“看什么看？废物也配瞪我？”未婚妻的护卫一脚踹来。林澈侧身扣住他的脚踝，词条亮起——拆解！',
'护卫的护体灵光当场碎成三块，整个人倒飞出去砸翻了茶摊。满院笑声戛然而止，有人失声喊：“他不是炼气一层吗？！”',
'林澈弯腰捡起身份牌，擦净泥，挂回腰间：“三天后大比，我亲自把退婚书还给你。到时候，跪着接。”',
'长老脸色铁青，却没敢再出手——刚才那一手，他看不出路数。围观弟子看林澈的眼神全变了。',
'回到柴房，林澈立刻锁门研究面板。规则浮现：拆解必得词条，但每次拆解，妹妹的倒计时就少一天。',
'十七天。他必须在大比前查清妹妹在哪、面板是谁留的。就在这时，门外传来三声叩门，妹妹的声音轻轻响起：“哥，开门。”',
'林澈浑身血液凝固——妹妹的声音，怎么会出现在宗门柴房外？',
].join('\n');

const QUALITY_CH2 = [
'门外站着的不是妹妹，是药王谷的信使，嗓音学得一模一样。',
'“你妹妹三天前失踪了。”信使递上半块玉佩，“谷主说，只有你能救她——但你得先活过今晚。”',
'话音未落，屋顶瓦片碎裂，黑衣人破窗而入，刀锋直取林澈咽喉。悬赏令上，他的命值五百灵石。',
'林澈反手拆解了刺客的毒针，词条入体，倒计时却跳成十六天。',
'“谁买的我的命？”他踩住刺客手腕。刺客冷笑：“你未婚妻的家族，怕你大比翻身。”',
'林澈搜出悬赏令，当众贴到宗门公告栏前。围观弟子一片哗然，长老被迫当场表态彻查。',
'夜里他用新词条配出解毒丹，救下中毒的信使，信使交出妹妹留下的地图残片。',
'地图指向宗门禁地。而禁地守卫，正是当年把他打成废柴的人。',
'信使临走前压低声音：“谷主还说，面板认主那天起，你的命就和妹妹绑在一起了。她死，你也活不成。”',
'林澈握紧玉佩，玉佩背面浮出一行血字：哥，别信宗主。窗外，监视他的弟子已经站了一夜，为什么偏偏是今晚？',
].join('\n');

const QUALITY_CH3 = [
'大比当日，擂台四周挤满了人。林澈的对手是炼气九层的首席弟子，未婚妻在台下等着看他出丑。',
'“认输吧，废物。”首席一剑劈来，剑气封死所有退路。',
'林澈不退反进，拆解剑气，词条与合成，掌心亮起从未见过的金纹。',
'一掌，首席的护体罡气碎裂，整个人跌下擂台。全场死寂，随即爆发出山呼海啸的惊呼。',
'宗主亲自起身：“此子，入核心弟子序列。”未婚妻脸色惨白，退婚书被林澈当众撕成两半。',
'“跪着接，就不必了。”林澈把碎纸撒在她脚边，“你不配。”',
'当夜，核心弟子洞府的石门后传来妹妹的传音符，内容只有一句：哥，别来禁地，他们等的就是你。',
'而倒计时，只剩十四天。林澈握紧地图，推开了禁地的门——门后站着的，竟是十年前死去的父亲。',
'父亲看着他，声音和记忆里一模一样：“澈儿，把面板交出来，妹妹就能活。”可面板的倒计时，正在这一刻疯狂跳动，他到底该不该交？交出去，妹妹真的能活吗？',
].join('\n');

const MEDIOCRE_CH2 = MEDIOCRE_CHAPTER.replace(/小满/g, '小满').replace('清晨', '第二天清晨');
const MEDIOCRE_CH3 = MEDIOCRE_CHAPTER.replace('清晨', '第三天清晨');

const dim = (r: ReturnType<typeof analyzeChapterRanking>, k: string) =>
  r.dimensions.find((d) => d.key === k)!;

describe('chapterRankingCheck 上榜维度', () => {
  it('平庸章通顺度不再虚高（旧口径 ≥85），上榜维度红牌低分', () => {
    const mediocreFluency = analyzeLocalProseMetrics(MEDIOCRE_CHAPTER).humanScore!;
    const qualityFluency = analyzeLocalProseMetrics(QUALITY_CHAPTER).humanScore!;
    expect(mediocreFluency).toBeLessThanOrEqual(75);
    expect(qualityFluency - mediocreFluency).toBeGreaterThanOrEqual(5);
    expect(qualityFluency).toBeGreaterThan(mediocreFluency);
    const r = analyzeChapterRanking({
      chapterText: MEDIOCRE_CHAPTER, chapterNo: 1,
      openingChapters: [MEDIOCRE_CHAPTER, MEDIOCRE_CH2, MEDIOCRE_CH3], chapterCount: 3,
    });
    expect(r.score!).toBeLessThanOrEqual(55);
    expect(dim(r, 'opening_hook').status).toBe('fail');
    expect(dim(r, 'payoff').status).toBe('fail');
    expect(dim(r, 'ending_hook').status).toBe('fail');
    expect(dim(r, 'golden_three').status).toBe('fail');
  });

  it('优质三章四维信号齐，总分封顶 92 不给满分', () => {
    const r = analyzeChapterRanking({
      chapterText: QUALITY_CHAPTER, chapterNo: 1,
      openingChapters: [QUALITY_CHAPTER, QUALITY_CH2, QUALITY_CH3], chapterCount: 3,
    });
    for (const d of r.dimensions) expect(d.status).toBe('pass');
    expect(r.score!).toBeGreaterThanOrEqual(75);
    expect(r.score!).toBeLessThanOrEqual(92);
    expect(r.scoreCap).toBe(92);
  });

  it('样本不足明示未评分，不造假分', () => {
    const r = analyzeChapterRanking({ chapterText: '他推开门。', chapterNo: 1, chapterCount: 1 });
    expect(r.score).toBeNull();
    for (const d of r.dimensions) {
      expect(d.score).toBeNull();
      expect(d.headline).toContain('未评分');
    }
  });

  it('黄金三章缺正文未评分并封顶 84；非前三章无正文为不适用不拖累', () => {
    const first = analyzeChapterRanking({ chapterText: QUALITY_CHAPTER, chapterNo: 1, chapterCount: 1 });
    expect(dim(first, 'golden_three').status).toBe('unscored');
    expect(first.scoreCap).toBe(84);
    expect(first.score!).toBeLessThanOrEqual(84);
    const tenth = analyzeChapterRanking({ chapterText: QUALITY_CHAPTER, chapterNo: 10 });
    expect(dim(tenth, 'golden_three').status).toBe('not_applicable');
    expect(dim(tenth, 'golden_three').score).toBeNull();
  });

  it('黄牌封顶 74 / 红牌封顶 55 与 prose-check 同口径', () => {
    // 章首/爽点强但章末平静闭环 → 章末红牌，总分不得超过 55
    const closed = QUALITY_CHAPTER + '\n他回到床上，很快就睡着了，一夜无梦，什么烦恼都没有了。';
    const r = analyzeChapterRanking({ chapterText: closed, chapterNo: 10 });
    if (dim(r, 'ending_hook').status === 'fail') {
      expect(r.scoreCap).toBe(55);
      expect(r.score!).toBeLessThanOrEqual(55);
    } else {
      expect(r.scoreCap).toBeLessThanOrEqual(74);
    }
  });

  it('新人失忆开局命中禁区检查（合同 4.15）', () => {
    const amnesia = '我是谁？这是哪里？他失忆了，脑海一片空白，想不起来任何事。' + MEDIOCRE_CHAPTER;
    const r = analyzeChapterRanking({ chapterText: amnesia, chapterNo: 1, chapterCount: 1 });
    const opening = dim(r, 'opening_hook');
    expect(opening.checks.some((c) => c.label.includes('失忆') && c.ok === false)).toBe(true);
    expect(opening.score!).toBeLessThan(45);
  });

  it('复读灌词堆信号封顶 55', () => {
    const stuffed = Array(12).fill('退婚悬赏倒计时，面板词条觉醒，他当众打脸，众人惊呼，门外传来脚步声，究竟是谁？').join('\n');
    const r = analyzeChapterRanking({ chapterText: stuffed, chapterNo: 10 });
    expect(r.scoreCap).toBe(55);
    expect(r.capReasons.join('')).toContain('复读');
    expect(r.score!).toBeLessThanOrEqual(55);
  });
});
