import { describe, it, expect } from 'vitest';
import {
  applySafeFixes,
  collectSafeFixKinds,
  fixCommaLineBreaks,
  fixDecorativeSymbols,
  fixLongParagraphs,
  fixUnclosedQuotes,
  runOfficialHardChecks,
  LONG_PARAGRAPH_CHARS,
} from '../officialHardChecks';

const codesOf = (text: string): string[] =>
  runOfficialHardChecks(text).issues.map((i) => i.code);

describe('officialHardChecks · 官方硬检测（7 条）', () => {
  it('能识别特殊装饰符号并确定性清除', () => {
    const text = '★ 他推门而入，※屋里空无一人。';
    const report = runOfficialHardChecks(text);
    const hits = report.issues.filter((i) => i.code === 'decorative_symbol');
    expect(hits).toHaveLength(2);
    expect(hits.every((h) => h.fixable && h.fix === 'decorative_symbol')).toBe(true);
    expect(fixDecorativeSymbols(text)).toBe(' 他推门而入，屋里空无一人。');
  });

  it('能识别伪精确量化描写（2mm 微笑 / 0.1 秒级动作）', () => {
    expect(codesOf('他嘴角的弧度精确上扬了2mm，露出一个标准微笑。')).toContain('fake_precision');
    expect(codesOf('她的睫毛以0.1秒的间隔颤了两下。')).toContain('fake_precision');
    // 正常模糊表述不应误报
    expect(codesOf('他往后退了半步，脸色有些发白。')).not.toContain('fake_precision');
  });

  it('能识别逗号处乱分行并一键接回', () => {
    const text = ['他推开门，', '看见桌上放着一封信，', '信封上没写名字。'].join('\n');
    const report = runOfficialHardChecks(text);
    expect(report.issues.filter((i) => i.code === 'comma_line_break')).toHaveLength(2);
    expect(fixCommaLineBreaks(text)).toBe('他推开门，看见桌上放着一封信，信封上没写名字。');
  });

  it('能识别设定科普糊脸句式', () => {
    const text = ['众所周知，这个世界的灵气分为九品。', '所谓剑修，就是以剑入道的人。'].join('\n');
    const hits = runOfficialHardChecks(text).issues.filter((i) => i.code === 'exposition_dump');
    expect(hits.length).toBeGreaterThanOrEqual(2);
  });

  it('能识别对话硬贴情绪标签（愤怒地说 / 大怒道）', () => {
    const text = ['他愤怒地说：“滚。”', '张三大怒道：“找死！”'].join('\n');
    expect(runOfficialHardChecks(text).issues.filter((i) => i.code === 'emotion_tag')).toHaveLength(2);
  });

  it('能识别非系统面板正文清单体，且单条列表符不误报', () => {
    const listText = ['系统提示如下：', '- 力量 +1', '- 敏捷 +2'].join('\n');
    expect(runOfficialHardChecks(listText).issues.filter((i) => i.code === 'list_body').length).toBeGreaterThanOrEqual(2);
    const singleListText = ['他随手记下一笔：', '- 力量 +1'].join('\n');
    expect(codesOf(singleListText)).not.toContain('list_body');
  });

  it('能识别同段他/她混指，单一指代不误报', () => {
    const mixed = '他把那封揉皱的信轻轻递给她，她却没有伸手去接，只是把脸转向窗外。';
    expect(codesOf(mixed)).toContain('pronoun_mix');
    const single = '他把那封揉皱的信放在桌上，又退回门边站着，什么也没说。';
    expect(codesOf(single)).not.toContain('pronoun_mix');
  });
});

describe('officialHardChecks · 平台友好度（4 条）', () => {
  it('AI 自纠错语病只在旁白区命中，角色台词中的“不对”不误报', () => {
    expect(codesOf('他走近三步——不对，是四步。')).toContain('self_correction');
    const dialogue = '“不对，是四步。”他说。';
    expect(codesOf(dialogue)).not.toContain('self_correction');
  });

  it('中文双引号未闭合判为 critical 并可一键补闭合，跨段续说不误报', () => {
    const text = '他低声说：“走吧。';
    const report = runOfficialHardChecks(text);
    const hit = report.issues.find((i) => i.code === 'unclosed_quote');
    expect(hit).toBeDefined();
    expect(hit!.severity).toBe('critical');
    expect(hit!.fixable).toBe(true);
    expect(fixUnclosedQuotes(text)).toBe('他低声说：“走吧。”');

    const continuation = ['“第一段还没说完。', '“第二段继续。”'].join('\n');
    expect(codesOf(continuation)).not.toContain('unclosed_quote');
  });

  it('能识别连续 3 句裸对话，插入动作后不误报', () => {
    const bare = ['“走吧。”', '“去哪？”', '“码头。”'].join('\n');
    expect(codesOf(bare)).toContain('bare_dialogue');
    const withBeat = ['“走吧。”', '他提起灯，推开门。', '“去哪？”', '“码头。”'].join('\n');
    expect(codesOf(withBeat)).not.toContain('bare_dialogue');
  });

  it('能识别超过 110 字的偏长段落，按句拆分后不改动原文', () => {
    const paragraph = '他走进屋子，看见桌上放着一盏灯。'.repeat(10);
    const report = runOfficialHardChecks(paragraph);
    const hit = report.issues.find((i) => i.code === 'long_paragraph');
    expect(hit).toBeDefined();
    expect(hit!.severity).toBe('info');
    expect(hit!.fixable).toBe(true);

    const fixed = fixLongParagraphs(paragraph);
    const lines = fixed.split('\n');
    expect(lines.length).toBeGreaterThan(1);
    lines.forEach((line) => {
      expect((line.match(/[\u4e00-\u9fa5A-Za-z0-9]/g) || []).length).toBeLessThanOrEqual(
        LONG_PARAGRAPH_CHARS,
      );
    });
    expect(fixed.replace(/\n/g, '')).toBe(paragraph);
  });
});

describe('officialHardChecks · 暗审高敏（5 条）', () => {
  it('真实海外政要名判为 critical 并阻断导出', () => {
    const report = runOfficialHardChecks('特朗普与普京在会场上握手。');
    expect(report.issues.filter((i) => i.code === 'real_politician_name')).toHaveLength(2);
    expect(report.criticalCount).toBeGreaterThanOrEqual(2);
    expect(report.pass).toBe(false);
  });

  it('现役航天军工代号判为 critical', () => {
    const report = runOfficialHardChecks('歼-20 从头顶低空掠过，引擎声压得人耳鸣。');
    expect(report.issues.map((i) => i.code)).toContain('military_space_code');
    expect(report.pass).toBe(false);
  });

  it('现实政经金融事件影射判为 critical', () => {
    const report = runOfficialHardChecks('那一年恒大暴雷，整条街的铺面都关了。');
    expect(report.issues.map((i) => i.code)).toContain('real_econ_event');
    expect(report.pass).toBe(false);
  });

  it('绝对化医疗承诺判为 critical', () => {
    const report = runOfficialHardChecks('这药包治百病，药到病除。');
    expect(report.issues.filter((i) => i.code === 'medical_absolute_claim')).toHaveLength(2);
    expect(report.pass).toBe(false);
  });

  it('敏感数字动作梗判为 warning 而非阻断', () => {
    const report = runOfficialHardChecks('他必须在三秒之内做出选择。');
    expect(report.issues.map((i) => i.code)).toContain('sensitive_number_action');
    expect(report.criticalCount).toBe(0);
    expect(report.pass).toBe(true);
  });
});

describe('officialHardChecks · 汇总与修复器', () => {
  it('自然网文正文零误报', () => {
    const humanText = [
      '门撞开了。',
      '老周拎着半壶冷酒，门槛也没跨，先拿脚尖把地上那张泛黄的欠条踢到桌底。',
      '“人跑了？”掌柜连眼皮都没抬，算盘珠子啪啪响得像下雹子。',
      '“跑得连鞋都没穿。”老周往长凳上一坐，木头吱呀一声差点散架，“城南码头刚封了口子，他最多藏在烂泥巷那几间塌了一半的盐仓里。”',
      '窗外风卷着砂砾拍在糊窗纸上。',
      '掌柜终于停了手，推开账本，把一枚缺了角的铜钱按在桌面正中：“天亮前带回来。活的给十两，死的折半。”',
    ].join('\n');
    const report = runOfficialHardChecks(humanText);
    expect(report.totalCount).toBe(0);
    expect(report.pass).toBe(true);
    expect(collectSafeFixKinds(report)).toEqual([]);
  });

  it('风险正文能汇总 critical / warning / info 与可修复项', () => {
    const text = [
      '★ 他愤怒地说：“走吧。',
      '特朗普在电视上露面，宣称这药包治百病，',
      '- 力量 +1',
      '- 敏捷 +2',
    ].join('\n');
    const report = runOfficialHardChecks(text);
    expect(report.criticalCount).toBeGreaterThanOrEqual(2);
    expect(report.warningCount).toBeGreaterThan(0);
    expect(report.pass).toBe(false);
    expect(report.fixableCount).toBeGreaterThan(0);
    expect(collectSafeFixKinds(report)).toEqual(
      expect.arrayContaining(['decorative_symbol', 'unclosed_quote', 'comma_line_break']),
    );
  });

  it('applySafeFixes 一次性清理可修复项且不丢正文', () => {
    const text = '★他推开门，\n看见桌上一封信。\n他低声说：“走吧。';
    const fixed = applySafeFixes(text, ['decorative_symbol', 'unclosed_quote', 'comma_line_break']);
    expect(fixed).not.toContain('★');
    expect(fixed).not.toContain('\n看见桌上一封信。');
    expect(fixed.endsWith('”')).toBe(true);
    expect(fixed.replace(/[\n★”“]/g, '')).toBe(text.replace(/[\n★”“]/g, ''));
  });
});
