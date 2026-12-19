// @vitest-environment jsdom
/**
 * 书名面板现行口径（批3B 改钉）：爆款熔炉融合开关已移出本面板，
 * 生成请求恒 fuse:false；AI 生成数量（3/6/12）必须真进请求体。
 * 旧 titleFusion 前端挑书工具已随死开关删除，不再有界面承诺与请求不一致。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App } from 'antd';
import { generateStageStrict } from '@/api/incubate';
import TitlePanel from '@/components/incubation/TitlePanel';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({ generateStageStrict: vi.fn() }));
vi.mock('@/api/thesis', () => ({ diagnoseThesis: vi.fn() }));
vi.mock('@/components/incubation/ProseQualityPanel', () => ({ default: () => null }));

const mockGenerate = generateStageStrict as unknown as ReturnType<typeof vi.fn>;

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const project = (): IncubationProject => ({
  project_id: 'ip_title',
  current_stage: 'title',
  blueprint: { channel: 'male', category: '都市高武', title: '旧书名', story_length: 'long' },
  stage_contents: { category: { draft: '已定分类' } },
  ai_content: { source_cards: [] },
}) as unknown as IncubationProject;

const autoSave = () => ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as
  ReturnType<typeof useAutoSaveIncubation>;

beforeEach(() => vi.clearAllMocks());

const clickGenerate = async () => {
  const trigger = await screen.findByText(/AI 生成书名/);
  trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  await waitFor(() => expect(mockGenerate).toHaveBeenCalled());
};

describe('书名面板：无熔炉死开关，生成数量真进请求', () => {
  it('没有熔炉勾选框，请求恒 fuse:false 且带默认 12 条', async () => {
    mockGenerate.mockResolvedValueOnce({ stage: 'title', candidates: [], text: '某书名' });
    render(<App><TitlePanel project={project()} autoSave={autoSave()} /></App>);
    expect(document.querySelector('[data-testid="title-fuse-checkbox"]')).toBeNull();
    expect(document.querySelector('[data-testid="title-fuse-books"]')).toBeNull();
    await clickGenerate();
    expect(mockGenerate.mock.calls[0][4]).toMatchObject({ fuse: false, titleCount: 12 });
  });

  it('选了 3 条就按 3 条发：数量必须真进请求，不能只改界面文案', async () => {
    mockGenerate.mockResolvedValueOnce({ stage: 'title', candidates: [], text: '某书名', title_count_target: 3 });
    render(<App><TitlePanel project={project()} autoSave={autoSave()} /></App>);
    const host = document.querySelector('[data-testid="title-count-select"]') as HTMLElement;
    expect(host).toBeTruthy();
    fireEvent.mouseDown(host.querySelector('.ant-select-selector') ?? host);
    const option = [...document.querySelectorAll('.ant-select-item-option')].find((el) =>
      (el.textContent ?? '').includes('3 条')
    ) as HTMLElement;
    expect(option).toBeTruthy();
    fireEvent.click(option);
    await clickGenerate();
    expect(mockGenerate.mock.calls[0][4]).toMatchObject({ fuse: false, titleCount: 3 });
  });
});
