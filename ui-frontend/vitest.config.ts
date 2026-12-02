/**
 * vitest.config.ts - M2.4-T4 单元测试配置
 *
 * 复用 vite 的 @ → src 路径别名；测试目录为项目根 tests/。
 * graphAdapter 为纯函数（import type 在编译期擦除，运行时零外部依赖），
 * 故采用 node 环境即可，无需 jsdom。
 */
import { defineConfig } from 'vitest/config';
import { resolve } from 'path';

export default defineConfig({
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  test: {
    environment: 'node',
    // 重型 React 渲染测试（M2ControlDrawer/IncubationWorkspace 等）在并行负载下
    // 单测耗时可达 8s+，默认 5s 会误报超时；放宽至 30s（这些文件单独全绿）
    testTimeout: 30000,
    hookTimeout: 30000,
    include: ['tests/**/*.test.ts', 'src/**/*.test.ts', 'src/**/*.test.tsx'],
    // 全局收尾：jsdom 用例跑完卸载 RTL 渲染树，并在环境拆除前把 React 调度器冲干（T-389）
    setupFiles: ['./src/test/setup-cleanup.ts'],
    // T-389 闸门：把 unhandled error 归因到来源文件、打印栈首 10 行；基线之外的任何一条
    // 都会打 GATE FAILED 并把退出码置 1（基线见 src/test/unhandled-error-baseline.json）。
    // 只影响 reporter 选择，不改变测试环境与收集范围。
    reporters: ['default', './src/test/t389-unhandled-gate-reporter.ts'],
  },
});
