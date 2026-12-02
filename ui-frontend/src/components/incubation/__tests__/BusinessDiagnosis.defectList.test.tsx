// @vitest-environment jsdom
/**
 * 已存内容的商业诊断必须把每一条病句都原样列出来——两处就显示两处。
 *
 * 背景（2026-09-28，读 `最新整合` 的【语言纯净度铁律】后对账 2219 条在榜简介正文）：
 * 「故事讲述了/本书主角」榜上 0 条，「爽点/伏笔/大纲/卡文/毒点/钩子/期待感」≤0.18%，
 * 而我们的成品里真有 3 处（两处「爽点不断」+ 一处「自动 rearranged」）。
 * 后端把这些项统一命名为「简介·病句（不计入结构分）」，而检查项列表原本用 `key={c.name}`：
 * 重名 key 会让 React 在列表变化时复用错行（改一处串到另一处），所以 key 已改成 name+序号。
 * 这里钉住的是用户红线：计数只报真正生效的量，判出 2 处就只能显示 2 处、且内容各不相同。
 *
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { BusinessDiagnosis } from '@/components/incubation/BusinessDiagnosis';
import type { DiagnoseResult } from '@/api/thesis';

const result = (names: string[]): DiagnoseResult => ({
  rating: '合格',
  checks: names.map((n) => ({
    name: '简介·病句（不计入结构分）',
    status: 'warn',
    detail: n,
  })),
  candidates: [],
  advice: '',
  benchmark: null,
} as unknown as DiagnoseResult);

describe('病句列表不许被 React key 吃掉', () => {
  it('两处病句就要渲染两行，内容各不相同', () => {
    render(<BusinessDiagnosis
      result={result(['讲述腔：出现「爽点」', '英文残留：出现「rearranged」'])}
      isDark={false}
      onAdopt={() => {}}
    />);
    expect(screen.getByText(/爽点/)).toBeTruthy();
    expect(screen.getByText(/rearranged/)).toBeTruthy();
    expect(screen.getAllByText('简介·病句（不计入结构分）')).toHaveLength(2);
  });

  it('一处病句时不许多出空行', () => {
    render(<BusinessDiagnosis
      result={result(['讲述腔：出现「伏笔」'])}
      isDark={false}
      onAdopt={() => {}}
    />);
    expect(screen.getAllByText('简介·病句（不计入结构分）')).toHaveLength(1);
  });
});
