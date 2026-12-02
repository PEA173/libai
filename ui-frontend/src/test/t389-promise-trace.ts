/**
 * T-389 · 诊断用：promise 续段跟踪器（只在 T389_TRACE_PROMISES=1 时装上，别在平时开）。
 *
 * 为什么需要它：调度器迟到的 flush 只是**症状**。真正要回答的是「哪个 promise 续段在用例结束后
 * 还在往 React 里 setState」。层的栈（setImmediate → schedulePerformWorkUntilDeadline）只能证明
 * 「调度器还有活儿」，看不到活儿是谁排的。所以这里给 Promise.prototype.then 套一层壳：
 * 每个续段登记它的创建栈，执行时注销；文件跑完时还挂在表里的那些，就是「用例结束后依然没落地
 * 的续段」，它们的创建栈直接指向 xxx.tsx:行号 —— 那就是真凶用例的续段位置。
 */
import fs from 'node:fs';

type Entry = { id: number; stack: string; testFile: string };

const pending = new Map<number, Entry>();
let installed = false;
const LOG = process.env.T389_TRACE_LOG ?? '';

const capture = () => (new Error('[T-389] continuation-created').stack ?? '').split(String.fromCharCode(10)).slice(2).join(String.fromCharCode(10));

export function installPromiseTrace(): void {
  if (installed) return;
  installed = true;
  const P = Promise as unknown as { prototype: Record<string, unknown> };
  const origThen = P.prototype.then as (a?: unknown, b?: unknown) => Promise<unknown>;
  let id = 0;

  P.prototype.then = function patchedThen(this: Promise<unknown>, onFulfilled?: unknown, onRejected?: unknown) {
    const myId = ++id;
    pending.set(myId, { id: myId, stack: capture(), testFile: '<see stack>' });
    const wrapOk = typeof onFulfilled === 'function'
      ? function wrapped(this: unknown, value: unknown) {
          pending.delete(myId);
          return (onFulfilled as (v: unknown) => unknown).call(this, value);
        }
      : (value: unknown) => {
          pending.delete(myId);
          return value;
        };
    const wrapErr = typeof onRejected === 'function'
      ? function wrapped(this: unknown, err: unknown) {
          pending.delete(myId);
          return (onRejected as (e: unknown) => unknown).call(this, err);
        }
      : (err: unknown) => {
          pending.delete(myId);
          throw err;
        };
    return origThen.call(this, wrapOk, wrapErr) as Promise<unknown>;
  };
}

/** 文件收尾时调用：把「用例结束后仍然没落地」的续段写出来（只保留指向本仓库源码的那些）。 */
export function dumpPendingContinuations(label: string): number {
  const rows = [...pending.values()].filter((e) => /[\\/](src|tests)[\\/].*\.(ts|tsx)/.test(e.stack));
  if (LOG && rows.length > 0) {
    try {
      for (const e of rows) {
        fs.appendFileSync(LOG, JSON.stringify({ kind: 'pending-continuation', testFile: label, trace: e.stack }) + String.fromCharCode(10));
      }
    } catch {
      /* 诊断日志写失败不影响测试结论 */
    }
  }
  return rows.length;
}
