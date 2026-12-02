// @vitest-environment jsdom
/**
 * 「AI 只填了 N/M 个维度」这张黄牌必须说出**是哪几个**，而且名字要和表单上一样。
 *
 * 实测（2026-09-25 小白走查第 5/6/7 步）：
 * 金手指弹「本次 AI 只填了 4/13 个维度」却不点名，因为弹窗里的 FIELD_LABELS 只写了
 * AI 会产出的那 4 个键；主线大纲弹「漏答 1 项：发展阶段」，实际空着 4 项
 * （另 3 项 主线驱动力/关键剧情节点/因果链 压根没进那张表）。
 * 用户看到的是一个数字和一句泛指，回到表单还得自己数哪 9 个格子空着。
 *
 * 这里把弹窗用的键名与面板真正渲染的分节钉在一起：两边任一侧漂移就红灯。
 */
import { describe, it, expect } from 'vitest';
import { FIELD_LABELS, STAGE_FORM_DIMENSIONS } from '../StageAiGenerateButton';
import { SECTIONS as GOLD_FINGER_SECTIONS } from '../GoldFingerPanel';
import { SECTIONS as CHARACTERS_SECTIONS } from '../CharactersPanel';
import { SECTIONS as OUTLINE_SECTIONS } from '../OutlinePanel';
import { SECTIONS as WORLD_SECTIONS } from '../WorldViewPanel';

const CASES: Array<[string, typeof GOLD_FINGER_SECTIONS]> = [
  ['gold_finger', GOLD_FINGER_SECTIONS],
  ['characters', CHARACTERS_SECTIONS],
  ['outline', OUTLINE_SECTIONS],
  ['world', WORLD_SECTIONS],
];

describe('生成预览弹窗点名的维度 = 表单真实分节', () => {
  it.each(CASES)('%s：每个分节都要在弹窗的字段名表里，且中文名一致', (stage, sections) => {
    const labels = FIELD_LABELS[stage] ?? {};
    for (const s of sections) {
      expect(labels[s.key], `${stage} 缺字段名 ${s.key}`).toBe(s.label);
    }
  });

  it.each(CASES)('%s：分母用表单真实节数', (stage, sections) => {
    expect(STAGE_FORM_DIMENSIONS[stage]).toBe(sections.length);
  });

  it('节数：世界观 10 / 金手指 13 / 人设 10 / 大纲 11（2026-09-25 按平台审核项补入六格）', () => {
    expect(WORLD_SECTIONS).toHaveLength(10);   // +力量层级与升级刻度
    expect(GOLD_FINGER_SECTIONS).toHaveLength(13);
    expect(CHARACTERS_SECTIONS).toHaveLength(10); // +代入感锚点 +情感线与多线
    expect(OUTLINE_SECTIONS).toHaveLength(11);    // +爽点节奏刻度 +毒点与劝退清单 +伏笔埋-收登记表
  });
});
