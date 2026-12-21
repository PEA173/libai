import { describe, it, expect } from 'vitest';
import {
  analyzeLocalProseMetrics,
  computeSigningProgress,
} from '../localProseMetrics';

describe('localProseMetrics', () => {
  it('正文不足 80 字时 humanScore 返回 null 且状态为待充实', () => {
    const res = analyzeLocalProseMetrics('雨落青石，少年推门而入。');
    expect(res.humanScore).toBeNull();
    expect(res.gradeLabel).toBe('待充实');
    expect(res.clicheTotalCount).toBe(0);
    expect(res.redlineTotalCount).toBe(0);
  });

  it('能精准识别高 AI 套话密度并拉低通顺度分', () => {
    const aiText = [
      '空气仿佛凝固了一般，林尘深吸一口气，眼中闪过一丝不易察觉的寒芒。',
      '他嘴角勾起一抹冷笑，心中涌起一股难以言喻的情绪，不由自主地握紧了拳头。',
      '一股无形的压力在空气中弥漫着，命运的齿轮开始转动，仿佛时间静止了一瞬。',
      '他瞳孔猛地一缩，心头一震，暗自下定决心，随后缓缓开口，沉声道：“走吧。”',
    ].join('\n');
    const res = analyzeLocalProseMetrics(aiText);
    expect(res.humanScore).not.toBeNull();
    expect(res.clicheTotalCount).toBeGreaterThanOrEqual(8);
    expect(res.humanScore!).toBeLessThan(70);
  });

  it('自然参差句长与适度对话的正文获得较高通顺度分', () => {
    const humanText = [
      '门撞开了。',
      '老周拎着半壶冷酒，门槛也没跨，先拿脚尖把地上那张泛黄的欠条踢到桌底。',
      '“人跑了？”掌柜连眼皮都没抬，算盘珠子啪啪响得像下雹子。',
      '“跑得连鞋都没穿。”老周往长凳上一坐，木头吱呀一声差点散架，“城南码头刚封了口子，他最多藏在烂泥巷那几间塌了一半的盐仓里。”',
      '窗外风卷着砂砾拍在糊窗纸上。',
      '掌柜终于停了手，推开账本，把一枚缺了角的铜钱按在桌面正中：“天亮前带回来。活的给十两，死的折半。”',
    ].join('\n');
    const res = analyzeLocalProseMetrics(humanText);
    expect(res.humanScore).not.toBeNull();
    expect(res.humanScore!).toBeGreaterThanOrEqual(75);
    expect(res.humanScore!).toBeLessThanOrEqual(88); // 封顶：没毛病也不给 93
    expect(res.clicheTotalCount).toBe(0);
    expect(res.dialoguePercent).toBeGreaterThan(20);
    expect(res.gradeLabel).toBe('自然');
  });

  it('红线词初筛能命中并计数', () => {
    const res = analyzeLocalProseMetrics('某地下团伙企图建立网络赌博平台并寻找洗钱渠道。');
    expect(res.redlineTotalCount).toBe(2);
    expect(res.redlineHits.map((h) => h.word)).toEqual(
      expect.arrayContaining(['网络赌博平台', '洗钱渠道']),
    );
  });

  it('签约进度条准确区分 2 万签约、15 万首秀与已达标三阶段', () => {
    const s1 = computeSigningProgress(8000);
    expect(s1.stageLabel).toBe('2万签约');
    expect(s1.percent).toBe(40);
    expect(s1.remainingWords).toBe(12000);

    const s2 = computeSigningProgress(60000);
    expect(s2.stageLabel).toBe('15万首秀');
    expect(s2.percent).toBe(40);
    expect(s2.remainingWords).toBe(90000);

    const s3 = computeSigningProgress(180000);
    expect(s3.stageLabel).toBe('已达首秀');
    expect(s3.completedAll).toBe(true);
    expect(s3.percent).toBe(100);
  });
});

describe('通顺度诚实口径（2026-12-21 校准）', () => {
  const mediocre = Array.from({ length: 8 }, () =>
    '他走进了房间里面，看了看周围的环境情况，心里想着今天发生的事情，觉得有些不太对劲的地方需要仔细想想。',
  ).join('\n');
  it('平庸复读文本落在 50–65，不再 90+', () => {
    const res = analyzeLocalProseMetrics(mediocre);
    expect(res.humanScore!).toBeGreaterThanOrEqual(50);
    expect(res.humanScore!).toBeLessThanOrEqual(65);
    expect(res.scoreLabel).toContain('非质量分');
  });
  it('红线命中必须扣分并列出命中词', () => {
    const clean = analyzeLocalProseMetrics(mediocre);
    const dirty = analyzeLocalProseMetrics(mediocre + '\n他听说有人在搞网络赌博平台和洗钱渠道。');
    expect(dirty.redlineTotalCount).toBe(2);
    expect(dirty.redlinePenalty).toBe(28);
    expect(dirty.humanScore!).toBeLessThan(clean.humanScore! - 15);
    expect(dirty.redlineHits.map((h) => h.word)).toEqual(
      expect.arrayContaining(['网络赌博平台', '洗钱渠道']),
    );
  });
});
