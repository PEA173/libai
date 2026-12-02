/**
 * 全局测试收尾：每个用例后卸载 RTL 渲染树（仅 jsdom 环境的用例需要），并在环境被拆之前
 * 把 React 调度器彻底冲干净（T-389）。
 *
 * 为什么必须有：vitest 配置里 globals 未开启，@testing-library/react 的自动 cleanup 不会注册。
 * 带 setInterval / setTimeout 的组件在用例结束后仍挂在树上，环境销毁后继续跑，就抛
 * 「ReferenceError: window is not defined」的 Unhandled Error——它不判用例失败，却让整个套件
 * 常年带 1-3 个 "Errors"、退出码常年是 1，真回归混在里面就看不出来了（T-385 / C-11）。
 *
 * 默认环境是 node（纯函数用例占多数），所以这里按 `window` 是否存在再动态挂载 RTL，
 * 免得给没有 DOM 的文件引入一个用不上的依赖。
 */
import { afterAll, afterEach } from 'vitest';
import { drainReactWork, installLateTaskGuard, reportTeardownSummary } from './scheduler-teardown-guard';
import { dumpPendingContinuations, installPromiseTrace } from './t389-promise-trace';
import { expect } from 'vitest';

/* 这里**故意不注册** process.on('unhandledRejection'/'uncaughtException')。
   原因在 vitest 的 worker 源码里（execute.*.js 的 catchError）：
     const listeners = process.listeners(event);
     if (listeners.length > 1) return;   // "if there is another listener, assume it's handled by user code"
   即：多注册一个监听器，vitest 就当我们已经处理了，自己不再上报 —— 于是 Unhandled Errors 从 2 变 0、
   退出码变 0，表面全绿而问题被藏起来（T-389 自测里真实复现过这一手，见 docs 的闸门自测一节）。
   所以归因与棘轮都放在主进程侧的 reporter（src/test/t389-unhandled-gate-reporter.ts）：
   那里拿到的是 vitest 官方通道送来的 unhandled errors，还附带 VITEST_TEST_PATH（来源用例文件）。 */

if (typeof window !== 'undefined') {
  /* T-389 层 B：必须在下面 import @testing-library/react（以及 react-dom）之前装好——
     scheduler 在模块初始化时就把 setImmediate 抓成局部变量了。 */
  installLateTaskGuard();
  /* 真凶定位用的诊断开关（T389_TRACE_PROMISES=1），平时不开。 */
  if (process.env.T389_TRACE_PROMISES === '1') installPromiseTrace();

  /* jsdom 没有 ResizeObserver，而 antd 的 autoSize TextArea（ComposerBar 的输入框）经
     rc-resize-observer 一定要用它：少了这个桩，任何「真挂载 AI 面板」的用例都会抛
     ReferenceError 而不是断言失败。放在共享收尾里一处解决，免得每个用例各写一遍。 */
  if (!(window as any).ResizeObserver) {
    (window as any).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }

  const { cleanup, configure } = await import('@testing-library/react');
  const { message, Modal, notification } = await import('antd');
  /* RTL 的 findBy 与 waitFor 家族默认超时是 1000ms。全量跑时几十个 worker 文件排队、
     机器满载，"等一个弹窗出现"过 1s 是常事——实测同一个文件单跑 3 次全绿、
     全量里红一次（Unable to find role="button" name /重新生成一份/）。
     这不是用例写错了，是默认值按"空机"给的；提到 5s，语义断言一条不放宽。 */
  configure({ asyncUtilTimeout: 5000 });

  afterEach(async () => {
    /* antd 的 message / Modal.confirm / notification 渲染在**它们自己建的 React root** 上，
       cleanup() 只管 RTL 渲染的那棵树，够不到它们。于是：用例里弹的一次 toast（保存成功、
       确认框…）带着自己的定时器活到文件结束，jsdom 环境拆掉之后它排的那次 React flush
       才执行 → `ReferenceError: window is not defined` 的 Unhandled Error。
       这条解释了为什么漏点会换文件：boardScore（message.warning + Modal.confirm）、
       InspirationQuickAdd（message.success）、ChapterTreeSaveGuard（Ctrl+S 保存成功提示）——
       共同形状是"弹过一次反馈"，不是某个组件的个性。所以必须在共享收尾里拆干净。 */
    message.destroy();
    Modal.destroyAll();
    notification.destroy();
    cleanup();
    /* cleanup() 是同步卸载，而 React 已经在 scheduler 的 setImmediate 队列里排好了
       「提交后的被动副作用 flush」——拆除 jsdom 时 window.close() 只清 jsdom 自己的定时器，
       清不到 Node 的 setImmediate；于是那一次 flush 在 window 已不存在之后才执行，
       函数第一行 `schedulerEvent = window.event` 就抛。
       所以收尾不能"固定冲 N 次"（T-385 试过 2 次仍漏、origin 还会迁移），
       而是连冲直到调度器不再产生新任务 —— 判据与轮次见 drainReactWork()。 */
    const drain = await drainReactWork();
    if (!drain.drained && !drain.skipped) {
      console.warn(
        '[T-389][layer-A] 收尾冲了 ' + drain.rounds + ' 轮调度器仍在产生新任务（每轮新增: '
          + drain.growth.join(',') + '；仍在排队的 0ms 级任务: ' + drain.pendingOneShot + '）',
      );
    }
  });

  /* 最后一次收尾机会：环境是在所有 afterAll 之后才拆的，所以这里再冲一次，
     把「最后一个用例的 afterEach 之后才排进来的活儿」（文件级副作用、最后一个 promise 续段）也吃掉。 */
  afterAll(async () => {
    await drainReactWork();
    reportTeardownSummary();
    if (process.env.T389_TRACE_PROMISES === '1') {
      const left = dumpPendingContinuations(String((expect.getState() as { testPath?: string }).testPath ?? '<unknown>'));
      if (left > 0) console.warn('[T-389][trace] ' + left + ' 个 promise 续段在用例结束后仍未落地（创建栈已写入 T389_TRACE_LOG）');
    }
  });
}
