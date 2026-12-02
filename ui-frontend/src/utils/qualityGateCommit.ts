/**
 * Answer Integrity V1：提交门禁纯函数。
 *
 * 后端 quality_gate 事件是 commit 边界的唯一权威依据：
 * - FAIL（allow_commit=false）→ 不得将原始回答写入聊天历史，
 *   以阻断占位替代；错误原文永不 Commit。
 * - PARTIAL（commit_with_disclaimer）→ 提交原文 + disclaimer 后缀。
 * - PASS / 无门禁信息（旧后端、本地模拟、中止路径）→ 原样提交。
 */
import type { QualityGateInfo } from '../api/ai';

export interface GatedCommit {
  /** 最终写入聊天历史的内容 */
  content: string;
  /** 是否被门禁阻断（原文未提交） */
  blocked: boolean;
  /** 生效的门禁决策（无门禁信息时为 undefined） */
  decision?: 'PASS' | 'PARTIAL' | 'FAIL';
}

export function buildBlockedPlaceholder(gate: QualityGateInfo): string {
  const blockers = gate.blocker_count ?? 0;
  const majors = gate.major_count ?? 0;
  const reason = gate.block_reason ? `原因：${gate.block_reason}` : '';
  // 统一状态语义：BLOCKER>0→BLOCK，BLOCKER=0+MAJOR>0→FAIL，不得混用“已阻止”
  if (blockers > 0) {
    return (
      `⚠️ 该回答未通过质量门禁（BLOCK：${blockers} 个阻断项、${majors} 个主要问题），已阻止提交。` +
      (reason ? `\n${reason}` : '') +
      '\n请点击重新生成。'
    );
  }
  if (majors > 0) {
    return (
      `⚠️ 该回答未通过质量门禁（FAIL：0 个阻断项、${majors} 个主要问题，非 BLOCK），未通过提交。` +
      (reason ? `\n${reason}` : '') +
      '\n请点击重新生成。'
    );
  }
  return (
    `⚠️ 该回答未通过质量门禁（${blockers} 个阻断项、${majors} 个主要问题），已阻止提交。` +
    (reason ? `\n${reason}` : '') +
    '\n请点击重新生成。'
  );
}

export function applyQualityGateToCommit(
  streamedContent: string,
  gate?: QualityGateInfo | null,
): GatedCommit {
  if (!gate) {
    return { content: streamedContent, blocked: false };
  }
  if (gate.decision === 'FAIL' || gate.allow_commit === false) {
    return { content: buildBlockedPlaceholder(gate), blocked: true, decision: 'FAIL' };
  }
  // P0-8：原回答被自动修复并通过复核 —— 流式正文已发到界面，这里在 commit 边界
  // 整段替换为修复版；原文不得留在聊天历史里。修复版缺失时退回原文（不假装修复）。
  if (gate.commit_action === 'commit_repaired' && typeof gate.repaired_answer === 'string' && gate.repaired_answer) {
    return {
      content: `${gate.repaired_answer}${gate.disclaimer || ''}`,
      blocked: false,
      decision: gate.decision,
    };
  }
  if (gate.decision === 'PARTIAL' && gate.commit_action === 'commit_with_disclaimer' && gate.disclaimer) {
    return { content: `${streamedContent}${gate.disclaimer}`, blocked: false, decision: 'PARTIAL' };
  }
  // 守卫/引用备注也可能以 commit_with_disclaimer 但 decision=PASS 送达（只标注不阻断）
  if (gate.commit_action === 'commit_with_disclaimer' && gate.disclaimer) {
    return { content: `${streamedContent}${gate.disclaimer}`, blocked: false, decision: gate.decision };
  }
  return { content: streamedContent, blocked: false, decision: gate.decision };
}
