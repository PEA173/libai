// @vitest-environment jsdom
/**
 * T-210 缺陷② 的闸门：创作内阁抽屉的第一行不许被抽屉头/裁切吃掉。
 *
 * 用户截图现场：抽屉最上方有一行文字只剩半截，下面才是「已发言守卫 0/6 · 发言总数 0 …」。
 * 原因是 body 用 overflow:hidden 当裁刀、内层 height:100% 装不下就硬切。
 *
 * 这里锁住三件事（jsdom 没有真实排版，所以断言的是"决定排版的那几个 style"）：
 *   c. 内容容器本身是滚动容器（overflowY:auto + minHeight:0 + 不再写死 height:100%），
 *      且存在顶部留白 —— 首行永远在滚动起点之上，不会被边缘压掉；
 *   c2. 「启动会议」块在「已发言守卫…」事实行之前（从上往下读的第一行就是它）；
 *   c3. 长发言按词/按字换行（overflowWrap），不在窄抽屉里横向溢出。
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import { SwarmRoundtablePanel } from '../SwarmRoundtablePanel';
import { debateApi } from '../../../api/debate';
import { useDebateStore } from '../../../stores/useDebateStore';
// 文案是唯一源（T-211 把「守卫」改成「评委」），断言跟着常量走，不写死会被文案改动带红的字面量
import { JUDGES_SPOKEN } from '../../../design-system/copy/plainCopy';

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  global.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  (window as any).matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
});

function resetStore() {
  useDebateStore.setState({
    debateId: null,
    topic: '',
    status: 'unknown',
    activeRound: 0,
    history: [],
    mutedAgents: [],
    streamingAgent: null,
    streamingContent: '',
    snapshot: null,
    loading: false,
    error: null,
  });
}

beforeEach(() => {
  resetStore();
  vi.spyOn(debateApi, 'history').mockImplementation(async () => ({ success: true, messages: [], status: 'debating' }));
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('T-210 ② 创作内阁抽屉顶部不裁切', () => {
  it('c) 内容容器可滚动、不再写死 height:100%，且有顶部留白', async () => {
    render(
      <AntdApp>
        <SwarmRoundtablePanel visible onClose={() => {}} novelId={1} chapterTitle="第一章" debateId={7} />
      </AntdApp>,
    );

    const body = await screen.findByTestId('swarm-scroll-body');
    // 装不下就整块可滚（原来是 overflow:hidden 直接裁掉首行）
    expect(body.style.overflowY).toBe('auto');
    expect(body.style.minHeight).toBe('0px');
    // 不再用 height:100% 硬撑（那正是首行被切的写法）
    expect(body.style.height).toBe('');

    // 顶部区域（事实行的父容器）有上下留白 + 自己的滚动起点
    const region = body.firstElementChild as HTMLElement;
    expect(region.style.paddingTop).toBe('12px');
    expect(region.style.scrollPaddingTop).toBe('8px');
  });

  it('c2) 首行就是「启动会议」块，事实行排在它之后（从上往下读得通）', async () => {
    render(
      <AntdApp>
        <SwarmRoundtablePanel visible onClose={() => {}} novelId={1} chapterTitle="第一章" />
      </AntdApp>,
    );

    const body = await screen.findByTestId('swarm-scroll-body');
    const region = body.firstElementChild as HTMLElement;
    const text = region.textContent || '';

    const startIdx = text.indexOf('启动本章');
    const factsIdx = text.indexOf(JUDGES_SPOKEN);
    expect(startIdx).toBeGreaterThanOrEqual(0);
    expect(factsIdx).toBeGreaterThan(startIdx);
    // 首行块不是被绝对定位顶出容器的那一类（没有 position:absolute / 负 margin）
    const firstBlock = region.firstElementChild as HTMLElement;
    expect(firstBlock.style.position).not.toBe('absolute');
    expect(firstBlock.style.marginTop).toBe('');
  });

  it('c3) 长发言整段换行，不横向溢出', async () => {
    // 面板挂载后会自己拉 history 并回写 store，所以「后端返回的那一份」必须带长发言
    vi.spyOn(debateApi, 'history').mockImplementation(async () => ({
      success: true,
      status: 'debating',
      messages: [
        {
          id: 1,
          agent_name: 'ProseAgent',
          color: '',
          content: '长串内容 '.repeat(120),
          round_number: 1,
          created_at: '',
        },
      ],
    } as any));

    render(
      <AntdApp>
        <SwarmRoundtablePanel visible onClose={() => {}} novelId={1} chapterTitle="第一章" debateId={7} />
      </AntdApp>,
    );

    // 展开发言流
    // 折叠按钮的文案被 <Button> 拆成多个文本节点，按 role+name 取
    const toggle = await screen.findByRole('button', { name: /发言流/ });
    // 默认是展开态：只在收起时才点开，避免把它点没了
    if (toggle.getAttribute('aria-expanded') !== 'true') fireEvent.click(toggle);

    // 展开后发言流里必须出现承载正文的块（带折行规则），而不是把长句塞进单行再裁掉
    await waitFor(() => expect(document.querySelectorAll<HTMLElement>('div[style*="overflow-wrap"]').length).toBeGreaterThan(0));
    const wrapped = Array.from(document.querySelectorAll<HTMLElement>('div[style*="overflow-wrap"]'))
      .filter((el) => (el.textContent || '').includes('长串内容'));
    expect(wrapped.length).toBeGreaterThan(0);
    expect(wrapped[0].style.overflowWrap).toBe('anywhere');
    expect(wrapped[0].style.wordBreak).toBe('break-word');
  });
});
