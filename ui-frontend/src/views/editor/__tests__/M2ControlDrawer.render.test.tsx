// @vitest-environment jsdom
/**
 * 临时渲染验证：M2ControlDrawer 四个页签（版本管理/世界分支/剧情模拟/一致性检查）
 * 目的：证明编辑器工具条「创作控制」菜单的 4 项 → 抽屉各 tab 能真实渲染出预期 UI。
 * 数据按真实后端空库基线 mock（main 根版本 + 无持久分支 + 无矛盾）。
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import M2ControlDrawer from '../M2ControlDrawer';
import { m2ControlApi } from '@/api/creative';

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  global.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  if (!window.getComputedStyle) {
    (window as any).getComputedStyle = (el: Element) => (el as any).style;
  }
  // 直接赋值：antd responsiveObserver 依赖 window.matchMedia，jsdom 未实现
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

beforeEach(() => {
  // 确保每个用例渲染前 matchMedia 仍被替换（避免别的 restore 影响）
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
  // 真实后端基线：main 根版本 + 空持久分支 + 空矛盾列表
  vi.spyOn(m2ControlApi, 'listSimulationBranches').mockResolvedValue({
    branches: [{ id: 'main', parent: null }],
  } as any);
  vi.spyOn(m2ControlApi, 'listWorldBranches').mockResolvedValue({
    success: true,
    branches: [],
  } as any);
  vi.spyOn(m2ControlApi, 'detectContradictions').mockResolvedValue({
    success: true,
    contradictions: [],
  } as any);
  vi.spyOn(m2ControlApi, 'previewSimulation').mockResolvedValue({
    simulation_id: 'sim_test',
    diff: { entity_changes: [], relationship_changes: [] },
    causal_chain: [],
    metrics: { changed_entities: 0, changed_relationships: 0 },
  } as any);
  vi.spyOn(m2ControlApi, 'commitSimulation').mockResolvedValue({
    branch_id: 'what_if_test',
    simulation_id: 'sim_test',
    result: { diff: { entity_changes: [], relationship_changes: [] } },
  } as any);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderDrawer(activeTab: string) {
  return render(
    <AntdApp>
      <M2ControlDrawer open onClose={() => {}} novelId={1782408427313} currentChapterNo={1} activeTab={activeTab} getChapterText={() => '测试正文内容。'} />
    </AntdApp>
  );
}

describe('M2ControlDrawer 四个页签渲染验证', () => {
  it('versions 页签：版本管理 + 持久化版本库说明 + 版本计数', async () => {
    renderDrawer('versions');
    expect(await screen.findByText('剧情沙盘（世界版本 / 分支 / 剧情模拟 / 一致性检查）')).toBeInTheDocument();
    expect(screen.getByText('持久化版本库（SQLite，刷新不丢）')).toBeInTheDocument();
    expect(screen.getByText(/已提交版本 1 个/)).toBeInTheDocument();
    expect(screen.getByText('main')).toBeInTheDocument();
  });

  it('branches 页签：持久化平行线路列表 + 创建表单', async () => {
    renderDrawer('branches');
    expect(await screen.findByText('创建新世界分支')).toBeInTheDocument();
    expect(screen.getByText('持久化平行线路 0 条')).toBeInTheDocument();
    // 分支列表由 mount effect 异步加载；等待真实空态，不在初始 Spin 帧上抢查。
    expect(await screen.findByText('暂无平行世界分支，使用下方表单创建第一条线路')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('分支名称（如：重生逆袭线）')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /创\s*建/ })).toBeInTheDocument();
  });

  it('simulation 页签：推演引擎说明 + 向导第 1 步源分支 + 下一步', async () => {
    renderDrawer('simulation');
    expect(await screen.findByText('推演引擎说明')).toBeInTheDocument();
    expect(screen.getByText('源分支（从此世界线派生推演）')).toBeInTheDocument();
    expect(screen.getByText('选择要推演的起点：main 为主流主线；其他选项为之前提交的模拟版本。')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /下一步/ })).toBeInTheDocument();
  });

  it('consistency 页签：时空守卫质检 + 拉取正文 + 开始单章检查按钮', async () => {
    renderDrawer('consistency');
    expect(await screen.findByText(/时空守卫质检/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /获取当前章节正文/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /开始单章检查/ })).toBeInTheDocument();
    const pull = screen.getByRole('button', { name: /获取当前章节正文/ });
    expect(pull).toBeEnabled();
    const textarea = screen.getByPlaceholderText(/待检正文/);
    expect(textarea).toBeInTheDocument();
  });

  it('simulation 交互：向导逐步（源分支→干预→预览→提交）→ 提交为新版本出提交提示', async () => {
    renderDrawer('simulation');
    await screen.findByText('推演引擎说明');
    // ① 选源分支 → ② 干预条件
    fireEvent.click(screen.getByRole('button', { name: /下一步/ }));
    // 添加干预
    fireEvent.click(screen.getByRole('button', { name: /添加干预/ }));
    const target = screen.getByPlaceholderText('目标标识（实体/关系ID）');
    fireEvent.change(target, { target: { value: '江贺' } });
    const field = screen.getByPlaceholderText('字段（如 status）');
    fireEvent.change(field, { target: { value: 'status' } });
    const newVal = screen.getByPlaceholderText('新值（如 dead）');
    fireEvent.change(newVal, { target: { value: 'awakened' } });
    // ② 干预条件 → ③ 差异对比：预览推演
    fireEvent.click(screen.getByRole('button', { name: /下一步/ }));
    fireEvent.click(screen.getByRole('button', { name: /预览推演/ }));
    expect(await screen.findByText('本次推演无差异输出（干预未命中变化字段）')).toBeInTheDocument();
    // ③ 差异对比 → ④ 提交版本：填写版本名并提交
    fireEvent.click(screen.getByRole('button', { name: /下一步/ }));
    fireEvent.change(screen.getByPlaceholderText('如：主角提前觉醒线'), { target: { value: '测试版本' } });
    fireEvent.click(screen.getByRole('button', { name: /提交为新版本/ }));
    expect(await screen.findByText(/已提交版本 what_if_test/)).toBeInTheDocument();
    expect(m2ControlApi.previewSimulation).toHaveBeenCalledWith(1782408427313, expect.objectContaining({ interventions: [{ type: 'entity_override', entity_id: '江贺', field: 'status', old_value: '', new_value: 'awakened' }] }));
    expect(m2ControlApi.commitSimulation).toHaveBeenCalledWith(1782408427313, expect.objectContaining({ name: '测试版本' }));
  });

  it('consistency 交互：获取当前章节正文填充 → 开始单章检查 → 显示无冲突结果', async () => {
    renderDrawer('consistency');
    await screen.findByText(/时空守卫质检/);
    // 拉取编辑器正文
    fireEvent.click(screen.getByRole('button', { name: /获取当前章节正文/ }));
    const textarea = screen.getByPlaceholderText(/待检正文/);
    expect((textarea as HTMLTextAreaElement).value).toContain('测试正文内容');
    // 执行一致性检查
    fireEvent.click(screen.getByRole('button', { name: /开始单章检查/ }));
    expect(await screen.findByText('暂无检测结果（输入正文并点击「开始单章检查」）')).toBeInTheDocument();
    expect(m2ControlApi.detectContradictions).toHaveBeenCalledWith(expect.objectContaining({ novel_id: 1782408427313, text: '测试正文内容。' }));
  });
});