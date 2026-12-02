/**
 * Answer Integrity V1：提交门禁纯函数单测。
 * 验证：FAIL 阻止原文提交 / PARTIAL 附加声明 / PASS 与无门禁原样通过。
 */
import { describe, it, expect } from 'vitest';
import { applyQualityGateToCommit, buildBlockedPlaceholder } from '../qualityGateCommit';
import type { QualityGateInfo } from '../../api/ai';

const failGate: QualityGateInfo = {
  decision: 'FAIL',
  allow_commit: false,
  commit_action: 'block',
  block_reason: '检测到 1 个阻断项、0 个主要问题，已阻止提交，请重新生成。',
  blocker_count: 1,
  major_count: 0,
};

const partialGate: QualityGateInfo = {
  decision: 'PARTIAL',
  allow_commit: true,
  commit_action: 'commit_with_disclaimer',
  disclaimer: '\n\n[质量门禁备注] 检测到 1 个次要问题，以上内容已部分确认。',
};

const passGate: QualityGateInfo = {
  decision: 'PASS',
  allow_commit: true,
  commit_action: 'commit',
};

describe('applyQualityGateToCommit', () => {
  it('FAIL：错误原文不得提交，以占位替代', () => {
    const raw = '《斗破苍穹》是都市高武小说，分类：玄幻';
    const out = applyQualityGateToCommit(raw, failGate);
    expect(out.blocked).toBe(true);
    expect(out.decision).toBe('FAIL');
    // 原文不得出现在提交内容中
    expect(out.content).not.toContain('斗破苍穹');
    expect(out.content).toContain('未通过质量门禁');
    expect(out.content).toContain('重新生成');
  });

  it('FAIL：即使原文很长也不得泄露提交', () => {
    const raw = 'A'.repeat(5000);
    const out = applyQualityGateToCommit(raw, failGate);
    expect(out.blocked).toBe(true);
    expect(out.content.length).toBeLessThan(raw.length);
    expect(out.content).not.toContain('AAAA');
  });

  it('allow_commit=false 即使 decision 缺失也阻断', () => {
    const gate = { ...passGate, decision: 'PASS' as const, allow_commit: false };
    const out = applyQualityGateToCommit('原文', gate);
    expect(out.blocked).toBe(true);
  });

  it('PARTIAL：原文 + disclaimer 一并提交', () => {
    const raw = '正常回答正文';
    const out = applyQualityGateToCommit(raw, partialGate);
    expect(out.blocked).toBe(false);
    expect(out.decision).toBe('PARTIAL');
    expect(out.content.startsWith(raw)).toBe(true);
    expect(out.content).toContain('质量门禁备注');
  });

  it('PASS：原样提交', () => {
    const raw = '正常回答正文';
    const out = applyQualityGateToCommit(raw, passGate);
    expect(out.blocked).toBe(false);
    expect(out.content).toBe(raw);
  });

  it('无门禁信息（旧后端/本地模拟/中止）：原样提交', () => {
    expect(applyQualityGateToCommit('原文', undefined).content).toBe('原文');
    expect(applyQualityGateToCommit('原文', null).content).toBe('原文');
  });

  it('P0-8：自动修复版整段替换原文（原文不得留下）', () => {
    const gate: QualityGateInfo = {
      decision: 'PARTIAL',
      allow_commit: true,
      commit_action: 'commit_repaired',
      repaired: true,
      repaired_answer: '修复后的正文',
      disclaimer: '\n\n[质量门禁备注] 原回答未通过质量门禁，已自动修复一次并通过复核。',
    };
    const out = applyQualityGateToCommit('被拦下的原文', gate);
    expect(out.blocked).toBe(false);
    expect(out.content.startsWith('修复后的正文')).toBe(true);
    expect(out.content).not.toContain('被拦下的原文');
    expect(out.content).toContain('自动修复');
  });

  it('P0-8：commit_repaired 但缺修复版 → 不假装修复，退回原文', () => {
    const gate: QualityGateInfo = {
      decision: 'PARTIAL',
      allow_commit: true,
      commit_action: 'commit_repaired',
      repaired: true,
      repaired_answer: '',
    };
    expect(applyQualityGateToCommit('原文', gate).content).toBe('原文');
  });

  it('P0-8：守卫/引用备注（decision=PASS + commit_with_disclaimer）也追加说明', () => {
    const gate: QualityGateInfo = {
      decision: 'PASS',
      allow_commit: true,
      commit_action: 'commit_with_disclaimer',
      disclaimer: '\n\n[质量门禁备注] 回答里有 1 条链接本轮没能核对上。',
    };
    const out = applyQualityGateToCommit('正常正文', gate);
    expect(out.blocked).toBe(false);
    expect(out.content).toContain('正常正文');
    expect(out.content).toContain('没能核对上');
  });

  it('P0-8：协议清洗后的正文在阻断时同样不得提交', () => {
    const out = applyQualityGateToCommit('清洗后的正文（已剔除协议语法）', failGate);
    expect(out.blocked).toBe(true);
    expect(out.content).not.toContain('清洗后的正文');
  });

  it('占位符包含阻断统计与原因', () => {
    const text = buildBlockedPlaceholder(failGate);
    expect(text).toContain('1 个阻断项');
    expect(text).toContain('检测到 1 个阻断项');
  });
});
