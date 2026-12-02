// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import { openSkillPanel } from '../skillPanelEvents';
import SkillSettingPanelHost from '../SkillSettingPanelHost';

const mockList = vi.fn();
const mockDetail = vi.fn();
const mockSave = vi.fn();

vi.mock('@/api/skill', () => ({
  skillApi: {
    list: (...a: any[]) => mockList(...a),
    builtinDetail: (...a: any[]) => mockDetail(...a),
    builtinHistory: async () => ({ code: 0, data: { items: [] } }),
    saveBuiltin: (...a: any[]) => mockSave(...a),
    restoreBuiltin: async () => ({ code: 0 }),
    getActive: async () => ({ code: 0, data: { is_configured: false, active_skill_ids: [] } }),
  },
}));

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {
      return false;
    },
  });
}

const TEST_SKILL = {
  id: 'trend_wind_vane',
  name: 'trend_wind_vane',
  display_name: '今日创作风向标（结构化分析 + 灵感推荐）',
  description: '读榜单快照，输出结构化市场判断。',
  type: 'builtin',
  origin: 'builtin',
  source: '内置',
  active: true,
  editable: true,
};

async function flush() {
  await act(async () => {
    await Promise.resolve();
  });
  await act(async () => {
    await Promise.resolve();
  });
}

async function openHost(ids?: string[], focusId?: string) {
  await act(async () => {
    openSkillPanel(ids, focusId, '技能与提示词设置');
  });
  await flush();
  await flush();
}

describe('G-05: SkillSettingPanelHost 未保存脏标记提醒与自动草稿防护', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    sessionStorage.clear();
    mockList.mockResolvedValue({
      code: 0,
      data: { skills: [TEST_SKILL] },
    });
    mockDetail.mockResolvedValue({
      code: 0,
      data: {
        id: 'trend_wind_vane',
        name: 'trend_wind_vane',
        kind: 'builtin',
        content: '原始系统提示词：负责设计主线高潮节拍',
        editable: true,
        modified: false,
      },
    });
  });

  it('编辑内容时自动暂存草稿到 sessionStorage 并浮现「有未保存草稿」标记', async () => {
    render(
      <MemoryRouter>
        <App>
          <SkillSettingPanelHost />
        </App>
      </MemoryRouter>
    );

    await openHost(['trend_wind_vane'], 'trend_wind_vane');

    const textarea = (await screen.findByTestId('skill-content-editor')) as HTMLTextAreaElement;
    expect(textarea.value).toBe('原始系统提示词：负责设计主线高潮节拍');
    expect(screen.queryByTestId('skill-unsaved-badge')).not.toBeInTheDocument();

    // 模拟用户修改提示词
    await act(async () => {
      fireEvent.change(textarea, { target: { value: '用户改写的定制提示词：强调快节奏与打脸反转' } });
    });

    // 验证暂存到 sessionStorage
    expect(sessionStorage.getItem('skill_draft_trend_wind_vane')).toBe(
      '用户改写的定制提示词：强调快节奏与打脸反转'
    );

    // 验证标题栏出现黄色未保存警告 Tag
    expect(screen.getByTestId('skill-unsaved-badge')).toBeInTheDocument();
    expect(screen.getByText('有未保存草稿')).toBeInTheDocument();
  });

  it('打开已有草稿的技能时，自动恢复草稿并置脏提醒', async () => {
    sessionStorage.setItem('skill_draft_trend_wind_vane', '上一次意外断网暂存的草稿内容');

    render(
      <MemoryRouter>
        <App>
          <SkillSettingPanelHost />
        </App>
      </MemoryRouter>
    );

    await openHost(['trend_wind_vane'], 'trend_wind_vane');

    const textarea = (await screen.findByTestId('skill-content-editor')) as HTMLTextAreaElement;
    expect(textarea.value).toBe('上一次意外断网暂存的草稿内容');
    expect(screen.getByTestId('skill-unsaved-badge')).toBeInTheDocument();
  });

  it('点击「放弃修改」清空 sessionStorage 草稿并恢复原版内容', async () => {
    render(
      <MemoryRouter>
        <App>
          <SkillSettingPanelHost />
        </App>
      </MemoryRouter>
    );

    await openHost(['trend_wind_vane'], 'trend_wind_vane');

    const textarea = (await screen.findByTestId('skill-content-editor')) as HTMLTextAreaElement;
    await act(async () => {
      fireEvent.change(textarea, { target: { value: '临时输入的废弃内容' } });
    });
    expect(screen.getByTestId('skill-unsaved-badge')).toBeInTheDocument();

    const discardBtn = screen.getByRole('button', { name: /放弃修改/i });
    await act(async () => {
      fireEvent.click(discardBtn);
    });

    expect(textarea.value).toBe('原始系统提示词：负责设计主线高潮节拍');
    expect(sessionStorage.getItem('skill_draft_trend_wind_vane')).toBeNull();
    expect(screen.queryByTestId('skill-unsaved-badge')).not.toBeInTheDocument();
  });

  it('脏状态下尝试关闭面板时触发二次拦截确认', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false);

    render(
      <MemoryRouter>
        <App>
          <SkillSettingPanelHost />
        </App>
      </MemoryRouter>
    );

    await openHost(['trend_wind_vane'], 'trend_wind_vane');

    const textarea = (await screen.findByTestId('skill-content-editor')) as HTMLTextAreaElement;
    await act(async () => {
      fireEvent.change(textarea, { target: { value: '尚未保存的内容' } });
    });

    // 模拟按 Escape 关闭
    await act(async () => {
      fireEvent.keyDown(window, { key: 'Escape' });
    });

    expect(confirmSpy).toHaveBeenCalledWith(
      expect.stringContaining('当前技能有未保存的修改，关闭后将保留草稿但不会生效，确定关闭吗？')
    );

    // 因为 confirm 返回 false，面板必须保持打开
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    confirmSpy.mockRestore();
  });
});
