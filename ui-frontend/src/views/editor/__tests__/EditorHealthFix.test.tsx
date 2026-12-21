// @vitest-environment jsdom
/** 本地体检一键修复：查出问题可点 → 对比预览 → 采纳写回 → 分数变化明示。模型用假的。 */
import { beforeEach, describe, expect, it, vi} from 'vitest';
import { fireEvent, render, screen, waitFor} from '@testing-library/react';
import EditorHealthStrip from '../EditorHealthStrip';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const polishMock = vi.fn();
vi.mock('../../../api/ai', () => ({
aiApi: { polish: (...args: unknown[]) => polishMock(...args)},
}));
vi.mock('../../../api/modelQueue', () => ({
fetchModelQueue: async () => [],
formatQueueAhead: () => '',
}));
vi.mock('../../../api/novel', () => ({
novelApi: { getChapter: async () => ({ content: ''})},
}));

const theme = {
border: '#ddd', toolbarBg: '#fff', textPrimary: '#111',
textSecondary: '#555', textTertiary: '#999', accent: '#06c',
};
const clicheText = [
'他深吸一口气，推开那扇锈了半边的铁门，门轴发出刺耳的响声。',
'“有人吗？出来说话，别躲着！”他喊了一声。“再不出来我可进去了，听见没有？”院子里还是没人答应，只有风吹过旧木箱，箱盖上的灰被掀起一角，露出下面压着的信封，信封边角已经发黄，上面没有字，只有一道新鲜的指痕，像是刚被人摸过，他的心跳快了起来。',
'他眼中闪过一丝警惕，慢慢退到墙边的阴影里，盯着那扇半掩的屋门。',
].join('\n');

describe('EditorHealthStrip 一键修复', () => {
it('编辑器真接线：ChapterEditor 必须传 onApplyHealthFix，防覆盖丢接线', () => {
const src = readFileSync(join(__dirname, '..', 'ChapterEditor.tsx'), 'utf8');
expect(src).toContain('onApplyHealthFix={(newText, label) => applyWholeDocumentAiEdit(plainTextToHtml(newText), label)}');
expect(src).toContain('dismissAiChange, applyWholeDocumentAiEdit,');
});
beforeEach(() => {
localStorage.clear();
polishMock.mockReset();
});

it('有套话时按钮可点，点后出对比预览，采纳写回并报分数变化', async () => {
polishMock.mockResolvedValue({
data: {
polished_text:
'\u3010\u6bb51\u3011他屏住气，推开那扇锈了半边的铁门，门轴发出刺耳的响声。\n\n\u3010\u6bb52\u3011他眯起眼，慢慢退到墙边的阴影里，盯着那扇半掩的屋门。',
},
});
const onApply = vi.fn(() => true);
render(
<EditorHealthStrip
chapterText={clicheText}
totalWordCount={5000}
theme={theme}
onApplyHealthFix={onApply}
/>,
);
const btn = screen.getByTestId('editor-health-fix') as HTMLButtonElement;
expect(btn.disabled).toBe(false);
fireEvent.click(btn);

// 对比预览逐段出现，正文还没被写
await waitFor(() => expect(screen.getByTestId('editor-health-fix-apply')).toBeTruthy());
expect(screen.getByText(/改前改后对比/)).toBeTruthy();
expect(screen.getByText(/他屏住气，推开/)).toBeTruthy();
expect(onApply).not.toHaveBeenCalled();
// 只送了问题段，没送中间那段
const sent = polishMock.mock.calls[0][0] as { text: string};
expect(sent.text).toContain('深吸一口气');
expect(sent.text).not.toContain('信封边角');

fireEvent.click(screen.getByTestId('editor-health-fix-apply'));
expect(onApply).toHaveBeenCalledTimes(1);
const [newText, label] = onApply.mock.calls[0] as unknown as [string, string];
expect(label).toBe('体检一键修复');
expect(newText).toContain('他屏住气');
expect(newText).toContain('信封边角已经发黄');
expect(newText).not.toContain('深吸一口气');
await waitFor(() => expect(screen.getByText(/已采纳，通顺度/)).toBeTruthy());
});

it('不采纳原样不动', async () => {
polishMock.mockResolvedValue({
data: { polished_text: '\u3010\u6bb51\u3011改一。\n\n\u3010\u6bb52\u3011改二。'},
});
const onApply = vi.fn(() => true);
render(
<EditorHealthStrip chapterText={clicheText} totalWordCount={5000} theme={theme} onApplyHealthFix={onApply} />,
);
fireEvent.click(screen.getByTestId('editor-health-fix'));
await waitFor(() => expect(screen.getByTestId('editor-health-fix-discard')).toBeTruthy());
fireEvent.click(screen.getByTestId('editor-health-fix-discard'));
expect(onApply).not.toHaveBeenCalled();
expect(screen.queryByTestId('editor-health-fix-apply')).toBeNull();
});

it('模型返回段数对不上时明示失败、不写正文', async () => {
polishMock.mockResolvedValue({ data: { polished_text: '没有标记'}});
const onApply = vi.fn(() => true);
render(
<EditorHealthStrip chapterText={clicheText} totalWordCount={5000} theme={theme} onApplyHealthFix={onApply} />,
);
fireEvent.click(screen.getByTestId('editor-health-fix'));
await waitFor(() => expect(screen.getByText(/段落对不上号/)).toBeTruthy());
expect(onApply).not.toHaveBeenCalled();
});

it('字数太少没查出问题时按钮置灰', () => {
render(
<EditorHealthStrip chapterText="他推开门。" totalWordCount={5} theme={theme} onApplyHealthFix={() => true} />,
);
const btn = screen.getByTestId('editor-health-fix') as HTMLButtonElement;
expect(btn.disabled).toBe(true);
expect(btn.title).toContain('没查出问题');
});
});
