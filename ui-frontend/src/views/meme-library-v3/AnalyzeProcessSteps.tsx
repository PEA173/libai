/**
 * AnalyzeProcessSteps — 四步识别方法说明（H.2）。后端不回报分步进度，
 * idle 时一律不打勾，禁止冒充实时进度。
 * 事实重建 → 信息状态重建 → 现象解释 → 证据验证
 */
const STEPS = [
  { key: 'facts', label: '事实重建', caption: '从输入内容还原原始事实与证据链' },
  { key: 'states', label: '信息状态重建', caption: '谁掌握了什么 / 谁知道什么 / 谁不知道' },
  { key: 'explain', label: '现象解释', caption: '提出机制假设与反事实' },
  { key: 'verify', label: '证据验证', caption: '验证假设、绑定证据' },
];

export type AnalyzeState = 'idle' | 'running' | 'success' | 'failed';

interface AnalyzeProcessStepsProps {
  /** 当前点亮步（0..3）；-1 表示未开始 */
  active: number;
  status?: AnalyzeState;
}

export function AnalyzeProcessSteps({ active, status = 'running' }: AnalyzeProcessStepsProps) {
  const started = active >= 0;
  const finished = status === 'success';
  const failed = status === 'failed';

  return (
    <div className="mv3-steps">
      {STEPS.map((s, i) => {
        let cls = 'mv3-step';
        if (finished) cls += ' mv3-step-done';
        else if (failed && i === active) cls += ' mv3-step-failed';
        else if (started && i < active) cls += ' mv3-step-done';
        else if (started && i === active) cls += ' mv3-step-active';
        return (
          <div key={s.key} className={cls}>
            <strong>
              {finished ? '✓' : started && i < active ? '✓' : failed && i === active ? '⚠' : `${i + 1}.`} {s.label}
            </strong>
            <div className="mv3-caption">{s.caption}</div>
          </div>
        );
      })}
    </div>
  );
}

export default AnalyzeProcessSteps;