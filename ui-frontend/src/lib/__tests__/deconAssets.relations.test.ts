/**
 * 关系网两级聚合（发起方 → 目标卡片）与语义色分类的回归测试。
 *
 * 对应用户反馈的四个痛点：
 * 1. 同一目标被机械割裂平铺 → groupRelations 必须按 (from, to) 收束成一张卡
 * 2. 全部标签一个颜色 → classifyRelation 必须按敌对/谋略/契约/盟友/日常分档
 * 3. 单次出场角色稀释主线 → minor 标记（全图对目标 ≤1 条交互）
 * 4. 展示与导出必须共用同一套聚合（deconExport 直接 import groupRelations）
 */
import { describe, it, expect } from 'vitest';
import {
  classifyRelation,
  groupRelations,
  REL_CATEGORY_META,
  type DeconRelation,
} from '../deconAssets';

describe('classifyRelation 关系大类语义分类', () => {
  it('敌对/威胁归红系', () => {
    expect(classifyRelation('敌对')).toBe('danger');
    expect(classifyRelation('追杀')).toBe('danger');
    expect(classifyRelation('死敌')).toBe('danger');
    expect(classifyRelation('背叛')).toBe('danger');
  });

  it('盟友/保护归绿系', () => {
    expect(classifyRelation('保护')).toBe('success');
    expect(classifyRelation('同盟')).toBe('success');
    expect(classifyRelation('战友')).toBe('success');
    expect(classifyRelation('亲属')).toBe('success');
  });

  it('层级/契约归靛蓝系', () => {
    expect(classifyRelation('上下级')).toBe('primary');
    expect(classifyRelation('雇佣')).toBe('primary');
    expect(classifyRelation('隶属')).toBe('primary');
  });

  it('欺骗/利用归琥珀系，且优先于字面上的亲属词', () => {
    // 「伪装亲属」表面含亲属，实质是初期假身份 → 谋略
    expect(classifyRelation('伪装亲属')).toBe('warning');
    expect(classifyRelation('虚构上下级')).toBe('warning');
    expect(classifyRelation('利益合作')).toBe('warning');
    expect(classifyRelation('忽悠')).toBe('warning');
  });

  it('无关键词兜底为日常/次要灰系', () => {
    expect(classifyRelation('租客')).toBe('neutral');
    expect(classifyRelation('借贷')).toBe('neutral');
    expect(classifyRelation('')).toBe('neutral');
    expect(classifyRelation('邻居')).toBe('neutral');
  });

  it('五个大类都有完整色值（背景/文字/边框）', () => {
    (['danger', 'success', 'primary', 'warning', 'neutral'] as const).forEach((k) => {
      const m = REL_CATEGORY_META[k];
      expect(m.label).toBeTruthy();
      expect(m.bg).toMatch(/^#/);
      expect(m.color).toMatch(/^#/);
      expect(m.border).toMatch(/^#/);
    });
  });
});

describe('groupRelations 两级聚合', () => {
  const relations: DeconRelation[] = [
    { from: '苏烬', type: '伪装亲属', to: '符青黛', description: '伪装表哥取得信任' },
    { from: '苏烬', type: '保护', to: '符青黛', description: '护其度过末世' },
    // 同目标重复行：类型与描述都要去重
    { from: '苏烬', type: '保护', to: '符青黛', description: '护其度过末世' },
    { from: '苏烬', type: '敌对', to: '高天方' },
    { from: '苏烬', type: '利益合作', to: '房主' },
    { from: '符青黛', type: '保护', to: '苏烬' },
  ];

  it('按发起方分组、按目标收束成唯一卡片', () => {
    const hubs = groupRelations(relations);
    expect(hubs.map((h) => h.from)).toEqual(['苏烬', '符青黛']);
    const su = hubs[0];
    expect(su.total).toBe(5);
    // 目标去重：高天方/房主是单次交互被折叠，符青黛是主线卡 → 卡片数 + 折叠数 = 3 人
    const qingdai = su.cards.find((c) => c.to === '符青黛');
    expect(qingdai).toBeDefined();
    expect(su.cards.length + su.minor.length).toBe(3);
  });

  it('同一目标的多条关系合并为多标签 + 多条演进描述（去重、保持顺序）', () => {
    const su = groupRelations(relations)[0];
    const qingdai = su.cards.find((c) => c.to === '符青黛')!;
    expect(qingdai.types).toEqual(['伪装亲属', '保护']); // 重复的「保护」被吸收
    expect(qingdai.descs).toEqual(['伪装表哥取得信任', '护其度过末世']);
    expect(qingdai.minor).toBe(false);
  });

  it('单次交互目标标记为 minor（全图 ≤1 条），主线卡片按关系丰富度排序', () => {
    const su = groupRelations(relations)[0];
    expect(su.minor.map((c) => c.to).sort()).toEqual(['房主', '高天方']);
    // 符青黛 2 类关系排前
    expect(su.cards[0].to).toBe('符青黛');
  });

  it('只有 1 个发起方时不产生多余分组，空输入返回空数组', () => {
    expect(groupRelations([])).toEqual([]);
    const one = groupRelations([{ from: 'A', type: '同盟', to: 'B' }]);
    expect(one).toHaveLength(1);
    // 纯函数按「全图目标 ≤1 条交互即 minor」标记；展示层在没有主线卡时会把 minor 提回主网格
    expect(one[0].cards).toHaveLength(0);
    expect(one[0].minor).toHaveLength(1);
  });

  it('缺失 from/to 的脏数据兜底为「未命名」而不是崩溃', () => {
    const hubs = groupRelations([{ from: '', type: '', to: '' }]);
    expect(hubs[0].from).toBe('未命名');
    expect(hubs[0].cards[0]?.to ?? hubs[0].minor[0]?.to).toBe('未命名');
    expect(hubs[0].cards[0]?.types ?? hubs[0].minor[0]?.types).toEqual(['关联']);
  });
});
