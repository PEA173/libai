/**
 * Answer Integrity V1 Exclusion Record：可执行的隔离证据。
 *
 * 每个排除项在每次运行中重新验证：
 * 1. 记录字段完整（failure/root cause/component/dependency/evidence/decision）；
 * 2. 被排除文件确实与 V1 零引用（读文件源码断言，非文字声明）。
 */
import { describe, it, expect } from 'vitest';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { ANSWER_INTEGRITY_V1_EXCLUSIONS } from '../v1Exclusions';

const V1_MARKERS = ['qualityGateCommit', 'qualityGate', 'GlobalAIAssistant', 'api/ai'];

describe('Answer Integrity V1 exclusions', () => {
  it('每条记录字段完整且 v1_dependency 为 NONE', () => {
    expect(ANSWER_INTEGRITY_V1_EXCLUSIONS.length).toBeGreaterThan(0);
    for (const r of ANSWER_INTEGRITY_V1_EXCLUSIONS) {
      expect(r.failure_id).toBeTruthy();
      expect(r.test_file).toBeTruthy();
      expect(r.failed_tests.length).toBeGreaterThan(0);
      expect(r.root_cause).toBeTruthy();
      expect(r.affected_component).toBeTruthy();
      expect(r.v1_dependency).toBe('NONE');
      expect(r.isolation_evidence).toBeTruthy();
      expect(r.decision).toBe('EXCLUDED');
    }
  });

  it('被排除文件与 V1 零引用（源码级隔离证据）', () => {
    for (const r of ANSWER_INTEGRITY_V1_EXCLUSIONS) {
      // 测试文件位于 src/utils/__tests__，上跳两级即 src/，再接去前缀路径
      const rel = r.test_file.replace(/^src\//, '');
      const abs = path.resolve(__dirname, '..', '..', rel);
      expect(fs.existsSync(abs)).toBe(true);
      const src = fs.readFileSync(abs, 'utf-8');
      for (const marker of V1_MARKERS) {
        expect(
          src.includes(marker),
          `${r.test_file} 不应引用 V1 模块标记 ${marker}`,
        ).toBe(false);
      }
    }
  });
});
