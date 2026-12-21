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
