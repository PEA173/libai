/**
 * T-389 · unhandled error 闸门（主进程侧 reporter）。
 *
 * 为什么要单独一道闸：vitest 只会把 unhandled error 汇总成结尾的 "Errors N"，
 * 那条信息里**没有文件名**（栈全是 react-dom / scheduler 内部帧），于是每次只能靠猜
 * 「是不是某个 antd toast」—— T-385 三次全量的 origin 每次都不一样，就是这么来的。
 *
 * 为什么放在主进程而不是 worker（踩过的坑，务必读）：
 *   vitest 的 worker 里 catchError() 有一句 `if (listeners.length > 1) return;`
 *   —— 只要多出第二个 process 监听器，它就把这条 unhandled error 当成「用户已自己处理」，
 *   既不上报也不置退出码。自测里实测：加了自己的 process.on('unhandledRejection') 之后
 *   vitest 从 "Errors 2 / exit 1" 变成 "Errors 0 / exit 0"，问题被静默吞掉。
 *   所以闸门只用 vitest 官方通道送来的 errors（reporter.onFinished 的第二参数），
 *   那条数据还带 VITEST_TEST_PATH（来源用例文件）与 VITEST_AFTER_ENV_TEARDOWN（是否拆环境后才炸）。
 *
 * 这道闸做三件事：
 *   1. 把每条 unhandled error 归到具体用例文件（VITEST_TEST_PATH / 栈里第一个源码帧）；
 *   2. 打印栈首 10 行，不必再去几千行日志里找那 5 行；
 *   3. 棘轮：src/test/unhandled-error-baseline.json 之外的任何一条 → GATE FAILED + 退出码 1。
 */
import type { Reporter } from 'vitest/node';
import { baselinePath, classify, loadBaseline, sourceFileOf, stackLines } from './t389-gate-shared';

type VitestError = {
  VITEST_TEST_PATH?: string;
  VITEST_TEST_NAME?: string;
  VITEST_AFTER_ENV_TEARDOWN?: boolean;
};

export default class T389UnhandledGate implements Reporter {
  onFinished(_files: unknown, errors: unknown) {
    const list: unknown[] = Array.isArray(errors) ? errors : [];
    if (list.length === 0) {
      console.warn('[T-389][gate] unhandled error 0 条 —— 退出码只由测试结论决定');
      return;
    }

    const baseline = loadBaseline();
    const outOfBaseline: unknown[] = [];
    console.warn('');
    console.warn('[T-389][gate] 捕获 ' + list.length + ' 条 unhandled error：');
    list.forEach((err, i) => {
      const meta = (err ?? {}) as VitestError;
      const verdict = classify(err, baseline);
      if (!verdict.inBaseline) outOfBaseline.push(err);
      /* VITEST_TEST_PATH 是 vitest 自己记的「这条是哪个用例文件里漏的活儿」，比栈可靠：
         拆环境后炸的栈里根本没有用例文件的帧。 */
      const from = meta.VITEST_TEST_PATH ?? sourceFileOf(err);
      console.warn('  [' + (i + 1) + '] ' + (verdict.inBaseline ? '基线内(已知类)' : '越界(新增)') + ' · ' + verdict.signature);
      console.warn('      来源用例: ' + from + (meta.VITEST_TEST_NAME ? ' > ' + meta.VITEST_TEST_NAME : ''));
      console.warn('      拆环境后才炸: ' + (meta.VITEST_AFTER_ENV_TEARDOWN ? '是（调度器迟到的 flush）' : '否'));
      console.warn('      栈首 10 行:');
      stackLines(err).slice(0, 10).forEach((l) => console.warn('        ' + l));
    });

    if (outOfBaseline.length > 0) {
      console.error('[T-389][gate] GATE FAILED：' + outOfBaseline.length + ' 条 unhandled error 不在基线内（栈见上）');
      console.error('[T-389][gate] 结论：这是新的一类，必须修；确认要当历史债才允许写进 ' + baselinePath());
      process.exitCode = 1;
      return;
    }
    console.warn('[T-389][gate] 全部命中基线内已知类：闸门本身不额外判失败；但 vitest 仍会因 unhandled error 把退出码置 1 —— 目标始终是把它们修到 0。');
  }
}
