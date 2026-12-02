/**
 * 每条闭环的四段证据：界面操作 / 后端接口 / 数据落库 / 回读界面。
 *
 * 为什么自己造一套而不是靠 Playwright 的 step：
 *   · 报告要能回答「断在哪一段」——Playwright 只给一句断言失败，
 *     而产品缺陷的分诊信息恰恰是"界面点了、接口也回了、但库里没有"；
 *   · 断点清单要 file:line——每条闭环登记自己牵涉的产品文件，
 *     红了就把这些行随失败一起交给报告。
 */
import fs from 'node:fs';
import path from 'node:path';
import { EVIDENCE_DIR } from './paths';
import { findBackendRequests } from './backendLog';

export type PhaseKey = 'ui' | 'api' | 'db' | 'reload';

/** 四段的固定顺序与中文名（报告表头直接用） */
export const PHASES: PhaseKey[] = ['ui', 'api', 'db', 'reload'];

export const PHASE_LABEL: Record<PhaseKey, string> = {
  ui: '界面操作',
  api: '后端接口',
  db: '数据落库',
  reload: '回读界面',
};

/** 产品侧可疑点：断在哪一段时，报告要指到具体文件 */
export interface Suspect {
  /** 仓库相对路径，例如 ui-frontend/src/api/ai.ts */
  file: string;
  /** 行号（能定位就写，定位不到写 0） */
  line: number;
  /** 这一处为什么可疑 */
  why: string;
}

export interface PhaseRecord {
  phase: PhaseKey;
  ok: boolean;
  /** 断言通过时是证据描述，失败时是失败原因 */
  detail: string;
  ms: number;
}

export interface LoopEvidence {
  id: string;
  title: string;
  /** 本轮 LLM 边界：stub / real */
  llm: string;
  phases: PhaseRecord[];
  suspects: Suspect[];
  /** 失败所在段（全绿时为 null） */
  brokenPhase: PhaseKey | null;
  stub?: { calls: number; contentChunks: number; gapsMs: number[] };
  /** 后端自己的访问日志行：证明这一步真的走到了后端（不是桩自己演完的） */
  backendLog?: string[];
  notes: string[];
}

const now = () => Date.now();

export class LoopRecorder {
  readonly data: LoopEvidence;
  private phaseStart = now();

  constructor(id: string, title: string, suspects: Suspect[], llm: string) {
    this.data = { id, title, llm, phases: [], suspects, brokenPhase: null, notes: [] };
    fs.mkdirSync(EVIDENCE_DIR, { recursive: true });
  }

  /** 记一条自由说明（进报告，不参与断言） */
  note(text: string): void {
    this.data.notes.push(text);
  }

  /** 抓后端访问日志里与本条闭环相关的请求行（报告第四节用） */
  recordBackendRequests(patterns: string[]): string[] {
    try {
      const hits = findBackendRequests(patterns);
      this.data.backendLog = hits.map((h) => h.file + ' > ' + h.line);
      return this.data.backendLog;
    } catch {
      this.data.backendLog = [];
      return [];
    }
  }

  /**
   * 跑一段断言：成功记证据，失败记原因并把 brokenPhase 标到这一段，然后原样抛出。
   * 抛出是必须的——闭环不许用「记录失败但继续」把自己跑绿。
   */
  async phase<T>(phase: PhaseKey, detail: string, fn: () => Promise<T> | T): Promise<T> {
    this.phaseStart = now();
    try {
      const value = await fn();
      this.data.phases.push({ phase, ok: true, detail, ms: now() - this.phaseStart });
      return value;
    } catch (err) {
      const reason = err instanceof Error ? (err.message || String(err)) : String(err);
      this.data.phases.push({ phase, ok: false, detail: reason, ms: now() - this.phaseStart });
      if (!this.data.brokenPhase) this.data.brokenPhase = phase;
      throw err;
    }
  }

  /** 把证据落盘（报告生成器读这些文件填断点清单） */
  async persist(): Promise<string> {
    fs.mkdirSync(EVIDENCE_DIR, { recursive: true });
    const file = path.join(EVIDENCE_DIR, this.data.id + '.json');
    fs.writeFileSync(file, JSON.stringify(this.data, null, 2), 'utf8');
    return file;
  }
}

/** 读回全部证据（报告生成器用） */
export function readEvidence(): LoopEvidence[] {
  if (!fs.existsSync(EVIDENCE_DIR)) return [];
  return fs
    .readdirSync(EVIDENCE_DIR)
    .filter((f) => f.endsWith('.json'))
    .map((f) => {
      try {
        return JSON.parse(fs.readFileSync(path.join(EVIDENCE_DIR, f), 'utf8')) as LoopEvidence;
      } catch {
        return null;
      }
    })
    .filter((x): x is LoopEvidence => x !== null)
    .sort((a, b) => a.id.localeCompare(b.id));
}
