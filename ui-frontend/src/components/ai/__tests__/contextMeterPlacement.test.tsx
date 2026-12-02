// @vitest-environment jsdom
/**
 * T-117B 上下文计量条的位置（用户截图要求：输入区底部「上下文 x% (N/1M)」放左边）
 *
 * 三条闸门：
 *  a. 位置 —— 底部那排里它排在其它元素之前，且用 marginRight:'auto' 把整行留白吃到自己右边；
 *  b. 数值 —— 百分比 / 紧凑数字仍由 ContextBudgetBar 自己算，本测试不另算一份（同一份输入两处渲染逐字相同）；
 *  c. 回归 —— 编辑器页 ContextLinkBar 里那句 <ContextBudgetBar … /> 一个字符都没动。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

/* ContextBudgetBar 通过 client.get('/context/budget') 拿窗口上限；给一个真实形状的响应。
   注意：这里只提供「服务端返回」，不提供任何百分比/格式化结果 —— 那两个必须由组件算。 */
vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(async () => ({
      data: {
        // T-214：上限 = 模型声明的窗口(1M) − 预留(8k)；来源必须标 model:<id> 才算「已知」
        context_limit: 992_000,
        window: 1_000_000,
        window_known: true,
        reserved: 8000,
        used: 0,
        remaining: 992_000,
        usage_pct: 0,
        compression_status: 'normal',
        auto_clear: true,
        details: {},
        limit_source: 'model:m-placement',
      },
    })),
  },
}));

import { ContextMeter } from '../ContextMeter';
import { AssistantShell } from '../AssistantShell';
import ContextBudgetBar from '@/components/ContextBudgetBar';

const readSrc = (...seg: string[]) => readFileSync(resolve(__dirname, ...seg), 'utf-8');

describe('T-117B 上下文计量条位置', () => {
  /* T-228 取代 T-117B 的「贴左」定位：底栏压成一行，左侧是输入提示、右侧是上下文用量。
     T-117B 的 marginRight:'auto' 因此退役（它会和右槽位的 marginLeft:'auto' 打架）。
     位置归槽位管，计量条只负责读数 —— 下面钉住这层归属关系。 */
  it('a) 底栏一行：计量条在「用量」槽位里（用量靠右，提示靠左）', async () => {
    render(
      <AssistantShell
        width={540}
        onClose={() => {}}
        testId="shell"
        footerMeta={
          <>
            <ContextMeter activeTokenCount={2000} />
            <span data-testid="footer-tail">提示文字</span>
          </>
        }
      >
        <div>消息区</div>
      </AssistantShell>,
    );

    const row = screen.getByTestId('assistant-shell-footer-meta');
    const usage = screen.getByTestId('assistant-shell-footer-usage');
    const meter = screen.getByTestId('context-meter');

    // 一行 = 一个「用量」右槽位；槽位里第一个元素是计量条，警示文字排在它后面
    expect(row.children).toContain(usage);
    expect(usage.firstElementChild).toBe(meter);
    expect(usage.children[1]).toBe(screen.getByTestId('footer-tail'));

    // 几何意图：槽位自己用 marginLeft:auto 吃满左侧留白，计量条不再重复定位
    expect(usage.style.marginLeft).toBe('auto');
    expect(meter.style.marginLeft).not.toBe('auto');
    expect(meter.style.marginRight).not.toBe('auto');

    await waitFor(() => expect(meter.textContent).toContain('上下文'));
  });

  it('b) 数值与文案：0% 与「已用 2 千 / 上限 100 万」仍由 ContextBudgetBar 的真实计算给出', async () => {
    render(
      <>
        <ContextMeter activeTokenCount={2000} />
        <div data-testid="raw-budget">
          <ContextBudgetBar activeTokenCount={2000} />
        </div>
      </>,
    );

    const meter = screen.getByTestId('context-meter');
    // 等真数据到位：加载态文案也含「上下文」二字，拿它当就绪信号会偶发读到「读取中…」
    await waitFor(() => expect(meter.textContent).toContain('已用 2 千 / 当前模型窗口 100 万'));

    expect(meter.textContent).toContain('0%');
    // T-211：不再是 (2k/1M) 这种机器写法；T-214：上限跟着模型窗口走，并写明扣了多少预留
    expect(meter.textContent).toContain('已用 2 千 / 当前模型窗口 100 万（扣除预留 8 千）');
    expect(meter.textContent).not.toContain('(2k/1M)');

    // 同一份输入，ContextMeter 的输出与直接渲染 ContextBudgetBar 逐字相同
    // → 说明 ContextMeter 没有第二套百分比/格式化算法，只是把组件搬了个位置
    expect(meter.textContent).toBe(screen.getByTestId('raw-budget').textContent);
  });

  it('c) 编辑器页 ContextLinkBar 的用法未被本改动波及（回归保护）', () => {
    const linkBar = readSrc('../../../views/editor/components/ContextLinkBar.tsx');
    expect(linkBar).toContain('<ContextBudgetBar novelId={novelId} chapterId={chapterId} />');
    expect(linkBar).not.toContain('ContextMeter');
    expect(linkBar).not.toContain("marginRight: 'auto'");
  });

  it('创作面板（编辑器右侧 AI 对话面板）的 footerMeta 不再写 marginLeft:auto', () => {
    const editor = readSrc('../../../views/editor/ChapterEditor.tsx');
    const start = editor.indexOf('<ContextMeter');
    expect(start).toBeGreaterThan(-1);
    const end = editor.indexOf('/>', start);
    const usage = editor.slice(start, end);
    expect(usage).toContain('messages={aiMessages}');
    expect(usage).not.toContain('marginLeft');
    expect(usage).not.toContain("'auto'");
  });
});
