import { describe, expect, it} from 'vitest';
import { analyzeLocalProseMetrics} from '../localProseMetrics';
import {
applyHealthFixToText,
buildHealthFixPlan,
buildHealthFixRequestText,
collectHealthIssues,
parseHealthFixResponse,
} from '../healthFix';

const clicheText = [
'他深吸一口气，推开铁门。',
'“有人吗？出来说话，别躲着！”他喊了一声。“再不出来我可进去了，听见没有？”院子里还是没人答应，只有风吹过旧木箱，箱盖上的灰被掀起一角，露出下面压着的信封，信封边角已经发黄，上面没有字，只有一道新鲜的指痕，像是刚被人摸过。',
'他眼中闪过一丝警惕，慢慢退到墙边。',
].join('\n');

describe('healthFix 一键修复纯函数', () => {
it('套话命中算问题，只挑含套话的段', () => {
const m = analyzeLocalProseMetrics(clicheText);
expect(collectHealthIssues(m).some((i) => i.kind === 'cliche')).toBe(true);
const plan = buildHealthFixPlan(clicheText, m);
expect(plan.paragraphs.map((p) => p.index)).toEqual([0, 2]);
expect(buildHealthFixRequestText(plan)).toContain('\u3010\u6bb51\u3011');
expect(buildHealthFixRequestText(plan)).not.toContain('信封边角');
});

it('解析逐段返回并拼回，未送修段原样保留', () => {
const m = analyzeLocalProseMetrics(clicheText);
const plan = buildHealthFixPlan(clicheText, m);
const items = parseHealthFixResponse(
'\u3010\u6bb51\u3011他屏住气，推开铁门。\n\n\u3010\u6bb52\u3011他眯起眼，慢慢退到墙边。',
plan,
);
expect(items).not.toBeNull();
const merged = applyHealthFixToText(plan, items!);
expect(merged).toContain('他屏住气，推开铁门。');
expect(merged).toContain('信封边角已经发黄');
expect(merged).not.toContain('深吸一口气');
expect(analyzeLocalProseMetrics(merged).clicheTotalCount).toBe(0);
});

it('段数对不上整份作废，不猜着拼', () => {
const m = analyzeLocalProseMetrics(clicheText);
const plan = buildHealthFixPlan(clicheText, m);
expect(parseHealthFixResponse('\u3010\u6bb51\u3011只有一段。', plan)).toBeNull();
expect(parseHealthFixResponse('没有标记的整段返回', plan)).toBeNull();
expect(parseHealthFixResponse('', plan)).toBeNull();
});

it('没问题时问题清单为空', () => {
const clean = '他推开门。\n“回来啦？”母亲在厨房喊。\n他应了一声，把包放下，鞋底的泥在垫子上蹭了两下。\n饭菜的香味从门缝里钻出来。';
const m = analyzeLocalProseMetrics(clean);
// 字数不足 80 时 humanScore 为 null，同样不给修
expect(collectHealthIssues(m)).toEqual([]);
});
});

import { collectRankingIssues, healthFixFocus } from '../healthFix';
import type { ChapterRankingReport } from '../chapterRankingCheck';

describe('上榜维度低分进一键修复（截图态回归）', () => {
  const dim = (key: any, name: string, score: number, status: any) => ({
    key, name, score, status, headline: '', evidence: [],
    fix: `${name}改法`, checks: [{ label: `${name}缺失信号`, ok: false, detail: '' }],
  });
  const report = {
    effectiveChars: 2000, score: 43, scoreCap: 55, capReasons: [], scoreBasis: '',
    dimensions: [
      dim('opening_hook', '章首钩子', 40, 'fail'),
      dim('payoff', '爽点兑现', 51, 'warning'),
      dim('ending_hook', '章末悬念', 62, 'warning'),
      dim('golden_three', '黄金三章', 20, 'fail'),
    ],
  } as unknown as ChapterRankingReport;
  const text = Array.from({ length: 12 }, (_, i) =>
    `第${i + 1}段，他推开门走进院子，看见桌上放着一封信，信封边角发黄，窗外有人走过，脚步声停在门边，他把信拿起来翻到背面，背面只有一行小字，写着今晚不要出门，他皱起眉，把信塞进口袋，转身去关窗。`).join('\n');

  it('机械无问题但上榜红黄牌：问题清单非空且可送修，黄金三章不在前三章明示不可修', () => {
    const m = analyzeLocalProseMetrics(text);
    const issues = collectRankingIssues(report, 50);
    expect(issues.map((i) => i.label)).toEqual([
      '章首钩子 40 分（红牌）', '爽点兑现 51 分（黄牌）',
      '章末悬念 62 分（黄牌）', '黄金三章 20 分（红牌）',
    ]);
    expect(issues.filter((i) => i.fixable !== false)).toHaveLength(3);
    expect(issues.find((i) => i.dimensionKey === 'golden_three')?.fixable).toBe(false);
    const plan = buildHealthFixPlan(text, m, report, 50);
    expect(plan.paragraphs.length).toBeGreaterThan(0);
    expect(plan.paragraphs[0].index).toBe(0);
    expect(plan.paragraphs.some((p) => p.index === 11)).toBe(true);
    const focus = healthFixFocus(plan).join('\n');
    expect(focus).toContain('章首钩子改法');
    expect(focus).toContain('不保证上榜');
    expect(focus).not.toContain('黄金三章改法');
  });

  it('前三章内黄金三章可送修；无低分时清单为空', () => {
    expect(collectRankingIssues(report, 2).every((i) => i.fixable !== false)).toBe(true);
    const clean = { ...report, dimensions: report.dimensions.map((d) => ({ ...d, status: 'pass' as const })) };
    expect(collectRankingIssues(clean as ChapterRankingReport, 50)).toEqual([]);
  });
});
