/**
 * 闭环报告器：一张表 + 一份可提交的断点清单。
 *
 * 用户要的不是「Playwright 输出了一堆 ✓」，而是「哪条闭环通了、哪条断在哪一段、断在哪个文件」。
 * 所以这里做两件事：
 *   ① 控制台打表：用例 | 结果 | 耗时 | 失败原因（退出码仍由 Playwright 决定：红=1）；
 *   ② 写 docs/audit/loops-report.md：总表 + 四段覆盖 + 断点清单（现象/复现/file:line）+ 全绿证据。
 *
 * 报告里的代码块用 ~~~ 围栏，行内命令用「」标注：本文件是模板字符串，反引号会把模板撕开。
 */
import fs from 'node:fs';
import path from 'node:path';
import type { FullConfig, FullResult, Reporter, Suite, TestCase, TestResult } from '@playwright/test/reporter';
import { readEvidence, PHASES, PHASE_LABEL, type LoopEvidence, type PhaseKey } from '../lib/evidence';
import { REPORT_PATH, EVIDENCE_DIR } from '../lib/paths';

interface Row {
  title: string;
  id: string;
  status: TestResult['status'];
  ms: number;
  reason: string;
  evidence?: LoopEvidence;
}

const RESULT_LABEL: Record<string, string> = {
  passed: '✅ 通过',
  failed: '❌ 失败',
  timedOut: '❌ 超时',
  skipped: '⏭ 跳过',
  interrupted: '❌ 中断',
};

/** 中文按两格算宽度，否则控制台表会歪 */
function pad(s: string, width: number): string {
  let w = 0;
  for (const ch of s) w += /[\u4e00-\u9fa5\u3000-\u303f\uff00-\uffef]/.test(ch) ? 2 : 1;
  return s + ' '.repeat(Math.max(0, width - w));
}

function loopIdOf(title: string): string {
  const m = /^(L\d{1,2})\b/.exec(title);
  return m ? m[1] : title.slice(0, 6);
}

function oneLine(text: string, max = 120): string {
  return text.replace(/\s+/g, ' ').trim().slice(0, max);
}

export default class LoopsReporter implements Reporter {
  private rows: Row[] = [];
  private started = Date.now();

  onBegin(_config: FullConfig, _suite: Suite): void {
    try {
      fs.rmSync(EVIDENCE_DIR, { recursive: true, force: true });
    } catch {
      /* 目录本来就可能不存在 */
    }
    this.started = Date.now();
  }

  onTestEnd(test: TestCase, result: TestResult): void {
    const err = result.errors.map((e) => e.message || e.value || '').join(' | ');
    this.rows.push({
      title: test.title,
      id: loopIdOf(test.title),
      status: result.status,
      ms: result.duration,
      reason: result.status === 'passed' ? '' : oneLine(err || RESULT_LABEL[result.status] || '未知失败', 160),
    });
  }

  async onEnd(result: FullResult): Promise<void> {
    const evidence = readEvidence();
    const byId = new Map(evidence.map((e) => [e.id, e]));
    for (const row of this.rows) row.evidence = byId.get(row.id);

    const cols = ['用例', '结果', '耗时', '失败原因'];
    const table = this.rows.map((r) => [
      r.id + ' ' + r.title.replace(/^L\d{1,2}\s*/, ''),
      RESULT_LABEL[r.status] || r.status,
      (r.ms / 1000).toFixed(1) + 's',
      r.reason || '—',
    ]);
    const widths = cols.map((c, i) => Math.max(...[c, ...table.map((t) => t[i])].map((s) => pad(s, 0).length)));
    const line = (cells: string[]) => '| ' + cells.map((c, i) => pad(c, widths[i])).join(' | ') + ' |';
    const sep = '|' + widths.map((w) => '-'.repeat(w + 2)).join('|') + '|';

    console.log('');
    console.log('============ T-450 功能闭环测试（隔离版） ============');
    console.log(line(cols));
    console.log(sep);
    for (const t of table) console.log(line(t));
    const failedCount = this.rows.filter((r) => r.status !== 'passed').length;
    console.log('---------------------------------------------------');
    console.log('用例 ' + this.rows.length + ' 条：通过 ' + (this.rows.length - failedCount) + '，未通过 ' + failedCount + '；用时 ' + ((Date.now() - this.started) / 1000).toFixed(1) + 's');
    console.log('报告：docs/audit/loops-report.md');
    console.log('===================================================');

    this.writeReport(result);
  }

  private writeReport(result: FullResult): void {
    const now = new Date().toLocaleString('zh-CN', { hour12: false });
    const failed = this.rows.filter((r) => r.status !== 'passed');
    const llm = this.rows.find((r) => r.evidence?.llm)?.evidence?.llm || 'stub';
    const L: string[] = [];

    L.push('# T-450 功能闭环测试报告（隔离版）');
    L.push('');
    L.push('> 本文件由 npm run e2e:loops 自动生成，**不要手改**：下一轮运行会整份覆盖。');
    L.push('');
    L.push('- 生成时间：' + now);
    L.push('- LLM 边界：' + (llm === 'stub' ? '**桩**（只有模型输出是桩；界面、后端、数据库全真实）' : '**真实模型**（不加任何改道）'));
    L.push('- 结果：' + this.rows.length + ' 条闭环，通过 ' + (this.rows.length - failed.length) + '，未通过 ' + failed.length + '（Playwright 结论 ' + result.status + '）');
    L.push('- 复跑命令：「cd ui-frontend && npm run e2e:loops」（连跑两次结果一致才叫可复跑）');
    L.push('- 端口：后端 8103 / 前端 5303（用户实例的 8000 / 5200 全程只读，见第一节后面的隔离自证）');
    L.push('- 数据目录：临时目录（%TEMP%\\lzh-e2e\\run-*），跑完即删；backend/data 一个字节都不写');
    L.push('');

    L.push('## 一、总表');
    L.push('');
    L.push('| 用例 | 结果 | 耗时 | 失败原因 |');
    L.push('| --- | --- | --- | --- |');
    for (const r of this.rows) {
      L.push('| ' + r.id + ' | ' + (RESULT_LABEL[r.status] || r.status) + ' | ' + (r.ms / 1000).toFixed(1) + 's | ' + (r.reason ? oneLine(r.reason, 200).replace(/\|/g, '/') : '—') + ' |');
    }
    L.push('');

    // 隔离自证（T-450 的第一要求）：内容由 stack.ts 的 teardown 现场生成，这里只搬运
    try {
      const isoMd = fs.readFileSync(path.join(EVIDENCE_DIR, '..', 'isolation.md'), 'utf8');
      L.push(isoMd);
    } catch {
      L.push('## 二、隔离自证（三元组）');
      L.push('');
      L.push('❌ 没有找到 .artifacts/isolation.md：说明 teardown 没跑完（栈中途被杀？）。');
      L.push('这一项**必须**有内容——没有自证的运行不算跑过。');
      L.push('');
    }

    L.push('## 三、四段断言覆盖（界面操作 / 后端接口 / 数据落库 / 回读界面）');
    L.push('');
    L.push('| 用例 | ' + PHASES.map((p) => PHASE_LABEL[p]).join(' | ') + ' |');
    L.push('| --- |' + PHASES.map(() => ' --- |').join(''));
    for (const r of this.rows) {
      const ev = r.evidence;
      const cells = PHASES.map((p: PhaseKey) => {
        const rec = ev?.phases.find((x) => x.phase === p);
        if (!rec) return '—';
        return (rec.ok ? '✅ ' : '❌ ') + oneLine(rec.detail, 70).replace(/\|/g, '/');
      });
      L.push('| ' + r.id + ' | ' + cells.join(' | ') + ' |');
    }
    L.push('');

    L.push('## 四、断点清单');
    L.push('');
    if (failed.length === 0) {
      L.push('本轮全部闭环通过，断点清单为空。**但这不等于可以收工**：');
      L.push('第五节逐条贴了「确实走了真实后端」的原始日志行，请连同它一起看待；');
      L.push('模型上游是桩（见第六节），真实引擎的现状不在本单结论之内。');
    } else {
      failed.forEach((r, i) => {
        const ev = r.evidence;
        const broken = ev?.brokenPhase ? PHASE_LABEL[ev.brokenPhase] : '（未记录到分段证据，见失败原因）';
        L.push('### ' + (i + 1) + '. ' + r.id + ' ' + r.title.replace(/^L\d{1,2}\s*/, ''));
        L.push('');
        L.push('- **现象**：断在「' + broken + '」——' + oneLine(r.reason || RESULT_LABEL[r.status], 400));
        L.push('- **最小复现**：「cd ui-frontend && npm run e2e:loops -- --grep ' + r.id + '」');
        const suspects = ev?.suspects ?? [];
        if (suspects.length) {
          L.push('- **涉及 file:line**：');
          for (const s of suspects) L.push('  - ' + s.file + (s.line ? ':' + s.line : '') + ' — ' + s.why);
        } else {
          L.push('- **涉及 file:line**：本用例未登记可疑点（报告生成器的缺陷，需补登记）');
        }
        const phases = ev?.phases ?? [];
        if (phases.length) {
          L.push('- **分段进度**：' + phases.map((p) => PHASE_LABEL[p.phase] + (p.ok ? ' ✅' : ' ❌')).join(' → '));
        }
        if (ev?.notes?.length) {
          L.push('- **现场记录**：');
          for (const n of ev.notes) L.push('  - ' + n);
        }
        L.push('');
      });
    }

    L.push('## 五、真实后端证据（每条闭环的后端访问日志行）');
    L.push('');
    L.push('桩只替换模型输出。下面这些行来自**本次闭环栈后端自己的 access log**（ui-frontend/e2e/loops/.artifacts/backend.log）：');
    L.push('');
    for (const r of this.rows) {
      L.push('### ' + r.id);
      L.push('');
      const log = r.evidence?.backendLog ?? [];
      if (log.length === 0) {
        L.push('（未抓到底层日志行：确认闭环栈后端日志写在 ui-frontend/e2e/loops/.artifacts/backend.log）');
      } else {
        L.push('~~~');
        for (const l of log.slice(0, 12)) L.push(l);
        L.push('~~~');
      }
      L.push('');
    }

    const stubNotes = this.rows.filter((r) => r.evidence?.stub);
    if (stubNotes.length) {
      L.push('## 六、桩侧记录（模型上游这一段确实是桩）');
      L.push('');
      for (const r of stubNotes) {
        const s = r.evidence!.stub!;
        L.push('- ' + r.id + '：桩被调用 ' + s.calls + ' 次，最后一次吐出 ' + s.contentChunks + ' 个 content 分片，分片间隔 ' + s.gapsMs.map((g) => g + 'ms').join(', '));
      }
      L.push('');
    }

    fs.mkdirSync(path.dirname(REPORT_PATH), { recursive: true });
    fs.writeFileSync(REPORT_PATH, L.join('\n'), 'utf8');
  }
}