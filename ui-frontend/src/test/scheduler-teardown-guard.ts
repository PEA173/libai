/**
 * T-389 · 调度器收尾守卫：把「环境拆了以后调度器还在跑」这件事按机制解决。
 *
 * 失败形状（T-385 三次全量实测，origin 每次都换文件，说明不是某个用例的个性）：
 *   ReferenceError: window is not defined
 *    ❯ performWorkOnRootViaSchedulerTask react-dom-client.development.js:18936  → schedulerEvent = window.event
 *    ❯ Immediate.performWorkUntilDeadline  scheduler.development.js:45
 *    ❯ processImmediate node:internal/timers
 * 即：React 已经提交（commit）了渲染，但**被动副作用那次 flush 还挂在 scheduler 的 setImmediate 队列里**，
 * 用例结束 → vitest 拆掉 jsdom 环境 → 队列里的回调这时才被执行 → 函数第一行读 window 就炸。
 *
 * 为什么「多冲几次 0ms 定时器」治不住（T-385 试过冲 2 次，仍漏且 origin 会迁移）：
 *   1. jsdom 的 setTimeout 属于 window，环境拆除时 window.close() 会把它们连根拔掉；
 *      而 setImmediate 是 Node 的，拆除管不着它 —— 真正在拆后执行的是 setImmediate 队列，不是定时器队列。
 *   2. 每次 flush 本身可能再排下一次 flush（passive effects 里 setState → 又进一次调度），
 *      「固定次数」天然堵不住长度未知的链条；链条长度取决于该用例的 promise 续段有多深。
 *
 * 本文件分两层：
 *   层 A（治本）：drainReactWork() —— teardown 前连冲直到调度器不再产生新任务（判据见函数注释）。
 *   层 B（治标）：installLateTaskGuard() —— 把 setImmediate/setTimeout/setInterval/queueMicrotask
 *                换成「环境已不在就直接丢弃」的壳。层 A 漏掉的漏网之鱼（promise 续段比收尾还晚才 resolve）
 *                落到这里只是丢一次无效 flush，而不是一条 Unhandled Error 把退出码染红。
 *                它不解决「为什么还有工作没做完」，只让注定无效的 flush 变得无害。
 */
import { expect } from 'vitest';

type TaskKind = 'timeout' | 'interval' | 'immediate' | 'microtask';

const g = globalThis as any;

/* 先抓住真身：后面所有收尾动作都必须用真定时器，不能被 vi.useFakeTimers() 换掉，
   否则一个忘了 vi.useRealTimers() 的用例会让收尾整体静默失效。 */
const realSetTimeout: typeof setTimeout = g.setTimeout;
const realClearTimeout: typeof clearTimeout = g.clearTimeout;
const realSetInterval: typeof setInterval = g.setInterval;
const realClearInterval: typeof clearInterval = g.clearInterval;
const realSetImmediate: any = g.setImmediate;
const realClearImmediate: any = g.clearImmediate;
const realQueueMicrotask: (cb: () => void) => void = g.queueMicrotask;

const TRACE = process.env.T389_TRACE === '1';
const TRACE_LOG = process.env.T389_TRACE_LOG ?? '';

export const counters = {
  /** 单调递增：每排一个任务 +1。判「没有新任务」就靠它在整轮里的增量。 */
  scheduled: 0,
  fired: 0,
  byKind: { timeout: 0, interval: 0, immediate: 0, microtask: 0 } as Record<TaskKind, number>,
};

/** 宏任务侧（timeout / interval / immediate）：**就是会让退出码染红的那条队列**。
 *  微任务单列：act() 自己每调一次会排 2 个 microtask（实测），那是探测器自身的开销，
 *  混进宏任务计数里会让人误以为「永远冲不干净」（第一版就是这么写错的）。 */
export const macroScheduled = () =>
  counters.byKind.timeout + counters.byKind.interval + counters.byKind.immediate;
export const microScheduled = () => counters.byKind.microtask;
/** 当前还挂在队列里、没执行的 0ms 级任务（timeout / immediate / microtask，不含 interval）。 */
export const pendingOneShotCount = () => pendingOneShot;

const liveHandles = new Map<any, number>();
const liveKinds = new Map<number, TaskKind>();
let pendingOneShot = 0;

export type LateTask = {
  kind: TaskKind;
  /** 排这个任务时的调用栈（T389_TRACE=1 才有）。 */
  trace: string;
  /** 触发时正在跑的测试文件。 */
  testFile: string;
  /** 触发时正在跑的用例名（T389_TRACE=1 才有）。 */
  testName?: string;
  /** 触发前最近若干次任务调度（T389_TRACE=1 才有）：迟到的那次只是链条尾巴，
      真正的排程者（dispatchSetState / flushPassiveEffects）在环里。 */
  recent?: { stack: string; testName: string }[];
};

/** TRACE 下的调度环形缓冲：只留最近 24 条，够回溯一个 burst。 */
const recentSchedules: { stack: string; testName: string }[] = [];
const RECENT_MAX = 24;

function recordSchedule(trace: string) {
  if (!TRACE) return;
  recentSchedules.push({ stack: trace, testName: currentTestName() });
  if (recentSchedules.length > RECENT_MAX) recentSchedules.shift();
}

function currentTestName(): string {
  try {
    return (expect.getState() as any).currentTestName ?? '<no-test>';
  } catch {
    return '<no-test>';
  }
}

export const lateTasks: LateTask[] = [];
/** 层 B 丢弃过多少次「拆后 flush」。 */
export const droppedLateTasks = { count: 0 };

const envAlive = () => typeof window !== 'undefined';

function currentTestFile(): string {
  try {
    return (expect.getState() as any).testPath ?? '<unknown-file>';
  } catch {
    return '<unknown-file>';
  }
}

function captureStack(): string {
  const s = new Error('[T-389] scheduled-here').stack ?? '';
  return s.split(String.fromCharCode(10)).slice(2).join(String.fromCharCode(10));
}

function forgetHandle(handle: any) {
  const id = liveHandles.get(handle);
  if (id === undefined) return;
  liveHandles.delete(handle);
  const kind = liveKinds.get(id);
  if (kind) {
    liveKinds.delete(id);
    if (kind !== 'interval') pendingOneShot--;
  }
}

function onLateTask(kind: TaskKind, trace: string) {
  droppedLateTasks.count++;
  const entry: LateTask = {
    kind,
    trace,
    testFile: currentTestFile(),
    testName: currentTestName(),
    recent: TRACE ? [...recentSchedules] : undefined,
  };
  lateTasks.push(entry);
  if (TRACE_LOG) {
    try {
      const fs = globalThis.process.getBuiltinModule('node:fs') as typeof import('node:fs');
      fs.appendFileSync(TRACE_LOG, JSON.stringify(entry) + String.fromCharCode(10));
    } catch {
      /* 写日志失败不能反过来影响测试结论 */
    }
  }
  if (!TRACE) {
    console.warn('[T-389][layer-B] 环境已拆除后仍有 ' + kind + ' 回调被触发，已丢弃（否则就是一条 Unhandled Error）');
  }
}

/**
 * 层 B：把四个「能在环境拆掉之后才跑」的入口换成带存活检查的壳。
 *
 * 时机很关键 —— 必须在任何测试文件 import react-dom 之前装好：
 * scheduler 在**模块初始化**时就把 setImmediate 抓成了局部变量
 * （scheduler.development.js:211 `localSetImmediate = typeof setImmediate === 'function' ? setImmediate : null`），
 * 所以 setupFiles 里替换 globalThis.setImmediate 才会被它捕获；用例内部再替换就来不及了。
 */
export function installLateTaskGuard(): void {
  /* T389_LAYER_B=0 是**诊断开关**：关掉层 B（治标兜底），让「拆后 flush」真的炸出来，
     用来 A/B 复现 C-11 的最小案例。日常跑不要设。 */
  if (process.env.T389_LAYER_B === '0') return;
  if (g.__T389_GUARD_INSTALLED__) return;
  g.__T389_GUARD_INSTALLED__ = true;

  g.setImmediate = (cb: any, ...args: any[]) => {
    if (typeof cb !== 'function') return realSetImmediate(cb, ...args);
    const id = ++counters.scheduled;
    counters.byKind.immediate++;
    pendingOneShot++;
    liveKinds.set(id, 'immediate');
    const trace = TRACE ? captureStack() : '';
    recordSchedule(trace);
    const handle = realSetImmediate(() => {
      liveHandles.delete(handle);
      liveKinds.delete(id);
      pendingOneShot--;
      counters.fired++;
      if (!envAlive()) return onLateTask('immediate', trace);
      cb(...args);
    });
    liveHandles.set(handle, id);
    return handle;
  };
  g.clearImmediate = (handle: any) => {
    forgetHandle(handle);
    return realClearImmediate(handle);
  };

  g.setTimeout = (cb: any, ms?: number, ...args: any[]) => {
    if (typeof cb !== 'function') return realSetTimeout(cb, ms, ...args);
    const id = ++counters.scheduled;
    counters.byKind.timeout++;
    pendingOneShot++;
    liveKinds.set(id, 'timeout');
    const trace = TRACE ? captureStack() : '';
    recordSchedule(trace);
    const handle = realSetTimeout(() => {
      liveHandles.delete(handle);
      liveKinds.delete(id);
      pendingOneShot--;
      counters.fired++;
      if (!envAlive()) return onLateTask('timeout', trace);
      cb(...args);
    }, ms);
    liveHandles.set(handle, id);
    return handle;
  };
  g.clearTimeout = (handle: any) => {
    forgetHandle(handle);
    return realClearTimeout(handle);
  };

  g.setInterval = (cb: any, ms?: number, ...args: any[]) => {
    if (typeof cb !== 'function') return realSetInterval(cb, ms, ...args);
    const id = ++counters.scheduled;
    counters.byKind.interval++;
    liveKinds.set(id, 'interval');
    const trace = TRACE ? captureStack() : '';
    recordSchedule(trace);
    const handle = realSetInterval(() => {
      counters.fired++;
      if (!envAlive()) return onLateTask('interval', trace);
      cb(...args);
    }, ms);
    liveHandles.set(handle, id);
    return handle;
  };
  g.clearInterval = (handle: any) => {
    forgetHandle(handle);
    return realClearInterval(handle);
  };

  g.queueMicrotask = (cb: () => void) => {
    if (typeof cb !== 'function') return realQueueMicrotask(cb);
    const id = ++counters.scheduled;
    counters.byKind.microtask++;
    pendingOneShot++;
    const trace = TRACE ? captureStack() : '';
    recordSchedule(trace);
    realQueueMicrotask(() => {
      liveKinds.delete(id);
      pendingOneShot--;
      counters.fired++;
      if (!envAlive()) return onLateTask('microtask', trace);
      cb();
    });
  };

  /* 语言级 promise 续段（.then / await 的续段）不经过上面四个入口，层 B 够不到它们：
     那些只能在 teardown 之前由层 A 跑完。这是本层的边界，写清楚免得后来人以为它包打天下。 */
}

/**
 * 把微任务队列冲到静止：连续两趟 yield 都没有新 microtask 被排进来才算干净。
 * 单趟不够 —— 我们的续段排在队尾，排在它后面才入队的 microtask 会在它之后才跑（promise 续段的典型形状）。
 */
const flushMicrotasks = async (maxPasses = 200): Promise<boolean> => {
  let quiet = 0;
  for (let i = 0; i < maxPasses; i++) {
    const before = microScheduled();
    await Promise.resolve();
    if (microScheduled() === before) {
      quiet++;
      if (quiet >= 2) return true;
    } else {
      quiet = 0;
    }
  }
  return false;
};

export type DrainResult = {
  /** true = 冲干净了（连续两整轮没有任何新宏任务被排进来，且微任务队列静止）。 */
  drained: boolean;
  rounds: number;
  /** 每轮新增宏任务数（timeout/interval/immediate），收尾出问题时就是它不收敛。 */
  growth: number[];
  pendingOneShot: number;
  /** true = 这次没冲（T389_DRAIN_MAX=0 的诊断模式），调用方不要据此报警。 */
  skipped?: boolean;
};

/**
 * 层 A：连冲直到调度器不再产生新任务。
 *
 * 「没有新任务」的判据（不猜次数，用计数器）：
 *   一轮 = act() 里跑一次 0ms 真定时器 → act() 里跑一次真 setImmediate → 裸 setImmediate
 *        → 裸 0ms 真定时器 → 微任务队列冲到静止。
 *   整轮覆盖 React 的全部排队入口：
 *     · setImmediate —— scheduler 主队列，就是崩溃栈里的 Immediate.performWorkUntilDeadline；
 *     · 0ms 定时器   —— 同代任务，jsdom 定时器（注意它们会在拆环境时被 window.close() 清掉，
 *                       所以只看定时器永远看不到真凶，必须把 setImmediate 一起冲）；
 *     · 微任务       —— promise 续段（.then / await 的续段）在这里落地。
 *   判据用**宏任务调度计数**（macroScheduled）：整轮增量为 0 = 本轮没有任何新活儿被排进宏任务队列。
 *   连续两轮为 0 才判定静止 —— 单独一轮为 0 可能只是恰巧站在两代任务之间的缝隙里。
 *   （act() 自己每调用一次会排 2 个 microtask，那是探测器开销，所以微任务不参与收敛判据，
 *     而是用 flushMicrotasks() 单独冲到静止。）
 */
export async function drainReactWork(maxRounds = Number(process.env.T389_DRAIN_MAX ?? 25)): Promise<DrainResult> {
  /* T389_DRAIN_MAX=0 是**诊断开关**：关掉层 A 只留层 B，让漏网的调度任务真的迟到一次，
     好配合 T389_TRACE=1 记录它的排程栈（真凶定位用）。日常跑不要设这个变量。 */
  if (!Number.isFinite(maxRounds) || maxRounds <= 0) {
    return { drained: false, rounds: 0, growth: [], pendingOneShot, skipped: true };
  }

  /* 用例可能把 @testing-library/react 整个 vi.mock 掉（render 行为自查那类写法）。
     那种情况下真实的 act 拿不到，收尾不能因此炸掉整个文件——退化成纯等待即可。 */
  type ActFn = (cb: () => Promise<void>) => Promise<unknown>;
  let act: ActFn | null = null;
  try {
    const rtl = (await import('@testing-library/react')) as { act?: Function };
    if (typeof rtl.act === 'function') act = rtl.act as unknown as ActFn;
  } catch {
    act = null;
  }
  const inAct = async (cb: () => Promise<void>) => {
    const fn = act;
    if (fn) await fn(cb);
    else await cb();
  };
  const growth: number[] = [];
  let quietStreak = 0;

  for (let i = 0; i < maxRounds; i++) {
    const before = macroScheduled();
    await inAct(async () => {
      await new Promise<void>((r) => realSetTimeout(r, 0));
    });
    await inAct(async () => {
      await new Promise<void>((r) => realSetImmediate(r));
    });
    await new Promise<void>((r) => realSetImmediate(r));
    await new Promise<void>((r) => realSetTimeout(r, 0));
    const microQuiet = await flushMicrotasks();

    const grew = macroScheduled() - before;
    growth.push(grew);
    if (grew === 0 && microQuiet) {
      quietStreak++;
      if (quietStreak >= 2) return { drained: true, rounds: i + 1, growth, pendingOneShot };
    } else {
      quietStreak = 0;
    }
  }
  return { drained: false, rounds: maxRounds, growth, pendingOneShot };
}

/** 一个文件跑到最后时把收尾情况说清楚（只在真发生过时才吭声，全绿时不刷屏）。 */
export function reportTeardownSummary(): void {
  if (droppedLateTasks.count === 0) return;
  console.warn(
    '[T-389][layer-B] ' + currentTestFile() + '：拆环境后丢弃了 ' + droppedLateTasks.count + ' 次迟到的调度回调（层 A 没冲干净，层 B 兜住了）',
  );
}
