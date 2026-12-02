import { describe, it, expect } from 'vitest';
import { detectPerspectiveDirective } from '../useInlineAI';

describe('G-01 Perspective Lock (detectPerspectiveDirective)', () => {
  it('应当为第一人称文本生成第一人称强锁定指令', () => {
    const preceding = '我推开院门，心中泛起一阵冷意。我不知道自己还能在这里坚持多久。';
    const target = '我握紧手中的木剑，准备迎接接下来的挑战。';
    const directive = detectPerspectiveDirective(preceding, target);

    expect(directive).toContain('第一人称主视角（以“我”为叙述者）');
    expect(directive).toContain('严禁擅自篡改或切换视角');
    expect(directive).toContain('绝对禁止将“我”替换为第三人称');
  });

  it('应当为第三人称文本生成第三人称客观叙述指令', () => {
    const preceding = '萧炎站在山巅之上，望着远处的云雾。他深吸了一口气，体内的斗气开始缓缓运转。';
    const target = '他转过身，对身后的老者点了点头。';
    const directive = detectPerspectiveDirective(preceding, target);

    expect(directive).toContain('第三人称视角');
    expect(directive).toContain('叙事旁白严禁随意跳跃为第一人称“我”');
  });

  it('直接引语中的“我”不应干扰第三人称叙述判定', () => {
    const preceding = '林动面无表情，冷冷地看着对方。“我不会放过你的！”他说完，便拔出了长刀。他知道今天难逃一战。';
    const target = '他身形一动，化作一道残影暴掠而出。';
    const directive = detectPerspectiveDirective(preceding, target);

    // 引号内的“我不会放过你的”被忽略，正文为第三人称“他”
    expect(directive).toContain('第三人称视角');
  });
});
