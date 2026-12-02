/**
 * 撞梗守卫的「简介相似度」数字必须能用它自己的公式复算出来。
 *
 * 现场（2026-09-28，ip_muf4tc99 简介采纳）：弹窗报
 * 「与《天塌了，我带着小区穿越了！》的简介相似度 45%」「与《战争系统在末世》45%」，
 * 但用同一段Dice公式在本地复算，新稿对这些卡最高只有 0.121，旧稿同样 0.121。
 * 更硬的一条：《战争系统在末世》的简介只有 69 字，而对称 Dice 的上限是
 * 2·|B|/(|A|+|B|)，A≈220 字、B≈67 字时上限只有 0.30 —— 0.45 在数学上不可能出现。
 * 数字错会让用户放弃本来能用的稿（也可能反过来放行真换皮的稿），必须钉住。
 */
import { describe, it, expect } from 'vitest';
import { checkClash } from '@/utils/titleClashCheck';

const INTRO = [
  '【末日供应商】+【小区穿越】+【阵营博弈】+【杀伐果断】+【系统流】+【幕后流】+【经营建设流】',
  '林默刚被暴民拖进便利店，晶核只够买半瓶净水，生存方案即将耗尽。就在此时，末日供应商系统觉醒，',
  '他能把怪物弱点、辐射源等信息推演成可交易的方案。他先卖出简易陷阱方案反杀带头暴民，',
  '又以抗生素制造方案换来第一批忠诚护卫，瞬间从待宰羔羊变成小区幕后掌控者。保证每日更新，不烂尾不太监。',
  '签下永久忠诚契约，换来不死之身与顶级方案；拒绝签约，则面对系统抹杀与晶核归零。',
].join('\n');

const CARDS = [
  { type: 'ranking', book_title: '末日生存方案供应商', description: '板面王仔著。末世降临，全球进化。' + '主角获得系统，可以推演出一份份生存方案，卖给需要的人，从中获取报酬。' .repeat(6) },
  { type: 'ranking', book_title: '天塌了，我带着小区穿越了！', description: '美味汉堡皇著。天塌了，整个小区连同居民一起穿越到末世废土。' + '资源匮乏，异兽横行，人心比兽更险。他手握一份别人没有的方案清单。'.repeat(5) },
  { type: 'ranking', book_title: '战争系统在末世', description: '云贵高原的雄鹰著。末世+战争系统+基建+杀伐果断。' },
];

const bigrams = (s: string) => {
  const t = s.replace(/[《》【】\s：:，,。.!！?？…·—\-「」『』“”"'（）()]/g, '');
  const set = new Set<string>();
  for (let i = 0; i < t.length - 1; i++) set.add(t.slice(i, i + 2));
  return set;
};

describe('简介撞梗数字可复算', () => {
  it('短素材简介不可能把对称 Dice 推到 0.45：卡越短上限越低', () => {
    const mine = bigrams(INTRO);
    const other = bigrams(CARDS[2].description);
    const upperBound = (2 * Math.min(mine.size, other.size)) / (mine.size + other.size);
    expect(upperBound + 0.08).toBeLessThan(0.45);
  });

  it('这条正常稿不该被判撞梗（复算 sim 与显示值同源）', () => {
    const hits = checkClash(INTRO, CARDS);
    const introHits = hits.filter((h) => h.kind === 'intro');
    for (const h of introHits) {
      const card = CARDS.find((c) => c.book_title === h.bookTitle)!;
      const mine = bigrams(INTRO);
      const other = bigrams(card.description);
      let inter = 0;
      mine.forEach((x) => { if (other.has(x)) inter += 1; });
      const dice = (2 * inter) / (mine.size + other.size);
      // 显示值不得超过对称 Dice + 长片段加成，否则就是数字造假
      expect(h.sim).toBeLessThanOrEqual(dice + 0.08 + 1e-6);
    }
    expect(introHits).toEqual([]);
  });

  it('当年那起真换皮仍必须抓到（加成改对了不能把检测力一起改掉）', () => {
    // 《末日供应商事故》复盘里的原始数字：书名 bigram Dice = 0.40，阈值 0.38
    const hits = checkClash('末日供应商：我卖方案给全小区', [
      { type: 'ranking', book_title: '末日生存方案供应商', description: '末世降临，全球进化，主角把生存方案做成生意卖给所有人。' },
    ]);
    const titleHit = hits.find((h) => h.kind === 'title');
    expect(titleHit).toBeTruthy();
    expect(titleHit!.sim).toBeGreaterThanOrEqual(0.38);
  });

  it('书名与长片段命中时，报的是相似度不是阈值', () => {
    const hits = checkClash('因为我太无敌，我被重生者抢破头', [
      { type: 'ranking', book_title: '因为太无敌，我被重生者抢破头？', description: '' },
    ]);
    expect(hits.length).toBe(1);
    // 0.45/0.50 这种"正好等于阈值"的整值只可能来自旧的 Math.max(sim, th) 写法
    expect(hits[0].sim).not.toBe(0.45);
    expect(hits[0].sim).toBeGreaterThan(0.8);
  });
});
