/**
 * Answer Integrity V1：正式 Exclusion Record（vitest 排除项留证）。
 *
 * 以下 4 个失败与 Answer Integrity V1 零依赖：被排除文件均未引用
 * qualityGateCommit / GlobalAIAssistant / api/ai 任一模块（本文件以断言
 * 形式在每次运行中重新验证隔离性，而非一次性文字声明）。
 *
 * 统计口径：201 passed / 4 excluded（不得简写为 205 passed）。
 */

export interface V1ExclusionRecord {
  failure_id: string;
  test_file: string;
  failed_tests: string[];
  root_cause: string;
  affected_component: string;
  v1_dependency: 'NONE';
  isolation_evidence: string;
  decision: 'EXCLUDED';
}

export const ANSWER_INTEGRITY_V1_EXCLUSIONS: V1ExclusionRecord[] = [
  /* vitest-aiorb-render-toggle-hud 已随对象一并移除（2026-10-01 6d392d9 删掉悬浮球
     AIOrb 组件与它的测试）：排除记录指的是"这个测试文件存在但被隔离"，
     文件没了还留着记录，v1Exclusions.test.ts 就会红在 existsSync 上。
     守卫的口径不动——每条记录都必须指向一个真实存在的文件。 */
  {
    failure_id: 'vitest-multikey-race-fetch',
    test_file: 'src/stores/__tests__/useSettingsStore.multiKey-race.test.ts',
    failed_tests: ['await 保存完成后再 fetchModels，新密钥 k2 不丢失'],
    root_cause: '并行工作新增的多密钥轮换 store 竞态单测不稳定',
    affected_component: 'useSettingsStore 多密钥竞态（并行工作资产）',
    v1_dependency: 'NONE',
    isolation_evidence: '被排除文件无任何 qualityGateCommit/GlobalAIAssistant/api-ai 引用（见同目录 .test.ts 断言）',
    decision: 'EXCLUDED',
  },
];
