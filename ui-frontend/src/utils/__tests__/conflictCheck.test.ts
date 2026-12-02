// @vitest-environment jsdom
/**
 * 世界观铁则冲突检测接口（Phase 5）——纯函数单元测试
 *
 * 契约状态（规则 167/168）：L0-L3 语义判定规则冻结、无实施授权。
 * 本文件只验证「已授权实现」：L0 机械检测（缺失/过少）+ L1-L3 pending 登记 + 联动表派生。
 */
import { describe, it, expect } from 'vitest';
import { splitIronRules, checkIronRuleConflicts, ironRuleLinkages } from '@/utils/conflictCheck';

describe('conflictCheck splitIronRules', () => {
  it('按行/中文分号/英文分号切分并去空白', () => {
    expect(splitIronRules('天道守恒\n生死有定；因果必偿; 万物有偿')).toEqual([
      '天道守恒',
      '生死有定',
      '因果必偿',
      '万物有偿',
    ]);
  });

  it('空文本返回空数组', () => {
    expect(splitIronRules('  \n  ')).toEqual([]);
  });
});

describe('conflictCheck L0 机械检测', () => {
  it('铁则未填写 → L0 missing（所有新设定都无法执行铁则检查）', () => {
    const items = checkIronRuleConflicts({ ironRules: '' });
    expect(items.length).toBe(1);
    expect(items[0].level).toBe('L0');
    expect(items[0].status).toBe('missing');
    expect(items[0].message).toContain('未填写');
  });

  it('铁则少于 3 条 → L0 missing（覆盖不足存在盲区）', () => {
    const items = checkIronRuleConflicts({ ironRules: '天道守恒\n生死有定' });
    expect(items.length).toBe(1);
    expect(items[0].level).toBe('L0');
    expect(items[0].status).toBe('missing');
    expect(items[0].message).toContain('建议至少 3 条');
  });

  it('3 条及以上 → 无 L0 机械问题', () => {
    const items = checkIronRuleConflicts({ ironRules: '天道守恒\n生死有定\n因果必偿' });
    expect(items.filter((i) => i.level === 'L0')).toEqual([]);
  });
});

describe('conflictCheck L1-L3 语义判定（pending 登记）', () => {
  it('存在已填写模块 → 每条铁则登记 pending（判定规则冻结，待 AI 判定）', () => {
    const items = checkIronRuleConflicts({
      ironRules: '天道守恒\n生死有定\n因果必偿',
      modules: { gold_finger: '业火金瞳：焚烧业力换取力量' },
    });
    const l1 = items.filter((i) => i.level === 'L1');
    expect(l1.length).toBe(3);
    for (const item of l1) {
      expect(item.status).toBe('pending');
      expect(item.message).toContain('需 AI 判定');
    }
    // 每条铁则逐条登记（外层模块、内层铁则）
    expect(l1.map((i) => i.rule)).toEqual(['天道守恒', '生死有定', '因果必偿']);
  });

  it('模块为空文本 → 不登记 pending', () => {
    const items = checkIronRuleConflicts({
      ironRules: '天道守恒\n生死有定\n因果必偿',
      modules: { gold_finger: '  ' },
    });
    expect(items.filter((i) => i.level === 'L1')).toEqual([]);
  });
});

describe('conflictCheck ironRuleLinkages 联动表', () => {
  it('世界观铁则 → 返回需要过检的关联模块（由联动重检表派生）', () => {
    const links = ironRuleLinkages();
    expect(links.length).toBeGreaterThan(0);
    for (const l of links) {
      expect(l.stage.length).toBeGreaterThan(0);
      expect(l.label.length).toBeGreaterThan(0);
      expect(l.note.length).toBeGreaterThan(0);
    }
  });
});
