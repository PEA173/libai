// @vitest-environment jsdom
/**
 * CharacterGraph3D 节点拖拽：
 * - 拖节点移动（override 位置、连线跟随）且不触发画布平移
 * - 点击/微抖（< 阈值）仍是选中，不产生 override；拖拽后的 click 被吞，不误触选中
 * - 缩放 + letterbox 下 client→图坐标换算正确（viewBox 900×640）
 * - 重置布局清 override；空白拖拽平移仍可用且不改节点图坐标
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import CharacterGraph3D, {
  graphDeltaFromClientDelta,
  clampGraphPosition,
  nodeRadiusForDegree,
  centerTransformForNode,
} from '../CharacterGraph3D';

// antd Table 分页用 matchMedia，jsdom 没有
if (typeof window !== 'undefined' && !window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as any;
}

vi.mock('@/api/creative', () => ({
  characterGraph3DApi: { getGraph: vi.fn().mockResolvedValue({ data: { nodes: [], links: [] } }) },
}));

const DATA = {
  nodes: [
    { id: '林玄', name: '林玄', faction: '青云宗', role: '主角', description: '剑仙' },
    { id: '苏清月', name: '苏清月', faction: '太玄圣地', description: '圣女' },
    { id: '沈孤鸿', name: '沈孤鸿', faction: '青云宗', description: '师兄' },
  ],
  links: [
    { source: '林玄', target: '苏清月', relation: '道侣', category: 'intimate' },
    { source: '林玄', target: '沈孤鸿', relation: '师兄弟', category: 'hierarchical' },
  ],
} as any;

function parseTranslate(el: Element): { x: number; y: number } {
  const m = /translate\(([-\d.]+)[ ,]+([-\d.]+)\)/.exec(el.getAttribute('transform') || '');
  if (!m) throw new Error(`no translate on ${el.tagName}: ${el.getAttribute('transform')}`);
  return { x: Number(m[1]), y: Number(m[2]) };
}

function setup(onSelectNode = vi.fn()) {
  const utils = render(
    <CharacterGraph3D data={DATA} isDark={true} onSelectNode={onSelectNode} />,
  );
  // 王者式默认中心关系全画（爱情/上下级也在），不用点图例
  const canvas = screen.getByTestId('character-graph-canvas');
  // 画布内的 svg 才是图谱本体（工具栏图标也是 svg，不能用 container 首个 svg）
  const svg = canvas.querySelector('svg')!;
  // 元素盒 1800×1280 → letterbox 显示比例 sf = min(1800/900, 1280/640) = 2
  vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
    width: 1800, height: 1280, left: 0, top: 0, right: 1800, bottom: 1280, x: 0, y: 0,
    toJSON: () => ({}),
  } as DOMRect);
  const node = (id: string) => screen.getByTestId(`character-node-${id}`);
  const viewG = () => svg.querySelector('g')!; // 首个 g 即平移/缩放变换层
  return { ...utils, svg, canvas, node, viewG, onSelectNode };
}

describe('graphDeltaFromClientDelta / clampGraphPosition', () => {
  it('letterbox 取 min 比例，缩放再除 scale', () => {
    // 盒 1800×640：sf=min(2,1)=1，scale=2 → 100px → 50 图单位
    expect(graphDeltaFromClientDelta(100, -40, { width: 1800, height: 640 }, 2)).toEqual({ x: 50, y: -20 });
    // 盒 450×640：sf=min(0.5,1)=0.5，scale=1 → 100px → 200 图单位
    expect(graphDeltaFromClientDelta(100, 0, { width: 450, height: 640 }, 1)).toEqual({ x: 200, y: 0 });
    // rect 无效回退 sf=1
    expect(graphDeltaFromClientDelta(30, 30, { width: 0, height: 0 }, 1)).toEqual({ x: 30, y: 30 });
    expect(graphDeltaFromClientDelta(30, 30, null, 0)).toEqual({ x: 30, y: 30 });
  });

  it('落点钳制在安全区', () => {
    expect(clampGraphPosition({ x: -999, y: 9999 })).toEqual({ x: 30, y: 600 });
    expect(clampGraphPosition({ x: 450, y: 320 })).toEqual({ x: 450, y: 320 });
  });
});

describe('CharacterGraph3D 节点拖拽', () => {
  it('拖节点：override 移动、连线跟随、画布不平移、拖后 click 不误触选中', () => {
    const { container, canvas, node, viewG, onSelectNode } = setup();
    const before = parseTranslate(node('林玄'));
    const otherBefore = parseTranslate(node('苏清月'));
    expect(screen.getByRole('button', { name: /重置布局/ })).toBeDisabled();

    fireEvent.mouseDown(node('林玄'), { button: 0, clientX: 400, clientY: 300 });
    // sf=2、scale=1：client 位移 (100,80) → 图位移 (50,40)
    fireEvent.mouseMove(canvas, { clientX: 500, clientY: 380 });
    fireEvent.mouseUp(canvas, { clientX: 500, clientY: 380 });

    const after = parseTranslate(node('林玄'));
    expect(after.x).toBeCloseTo(before.x + 50, 5);
    expect(after.y).toBeCloseTo(before.y + 40, 5);
    // 其他节点不动
    expect(parseTranslate(node('苏清月'))).toEqual(otherBefore);
    // 画布平移未被触发
    expect(viewG().getAttribute('transform')).toContain('translate(0, 0)');
    // 连线跟随：林玄为 source 的两条曲线起点贴在他的球边（随拖拽一起动）
    const lines = Array.from(container.querySelectorAll('[data-testid="graph-link"]'));
    expect(lines.length).toBe(2);
    for (const line of lines) {
      const m = /^M ([-\d.]+) ([-\d.]+)/.exec(line.getAttribute('d') || '');
      expect(m).toBeTruthy();
      const dist = Math.hypot(Number(m![1]) - after.x, Number(m![2]) - after.y);
      expect(dist).toBeLessThan(40);
      expect(dist).toBeGreaterThan(10);
    }
    // 重置布局可用
    expect(screen.getByRole('button', { name: /重置布局/ })).toBeEnabled();
    // 拖拽后浏览器紧跟的 click 被吞：不选中、不回调
    fireEvent.click(node('林玄'));
    expect(onSelectNode).not.toHaveBeenCalled();
    expect(screen.queryByText(/一度关联网络/)).toBeNull();
  });

  it('点击与微抖：换中心+选中，不产生 override', () => {
    const { canvas, node, onSelectNode } = setup();
    const before = parseTranslate(node('苏清月'));

    fireEvent.mouseDown(node('苏清月'), { button: 0, clientX: 300, clientY: 300 });
    fireEvent.mouseMove(canvas, { clientX: 302, clientY: 301 }); // < 4px 阈值
    fireEvent.mouseUp(canvas, { clientX: 302, clientY: 301 });
    fireEvent.click(node('苏清月'));

    expect(onSelectNode).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/一度关联网络/)).toBeInTheDocument();
    // 王者式同心圆：点内圈人物他变中心（450,320），不再停在原位
    expect(before).not.toEqual({ x: 450, y: 320 });
    expect(parseTranslate(node('苏清月'))).toEqual({ x: 450, y: 320 });
    expect(node('苏清月')).toHaveAttribute('data-ring', 'center');
    expect(screen.getByRole('button', { name: /重置布局/ })).toBeDisabled();
  });

  it('缩放后拖拽按 scale 换算（滚轮 1.1 倍）', () => {
    const { canvas, node, viewG } = setup();
    fireEvent.wheel(canvas, { deltaY: -100 });
    expect(viewG().getAttribute('transform')).toContain('scale(1.1)');

    const before = parseTranslate(node('沈孤鸿'));
    fireEvent.mouseDown(node('沈孤鸿'), { button: 0, clientX: 200, clientY: 200 });
    // client 位移 110 → 图位移 110/(sf2 × scale1.1) = 50
    fireEvent.mouseMove(canvas, { clientX: 310, clientY: 200 });
    fireEvent.mouseUp(canvas, { clientX: 310, clientY: 200 });

    const after = parseTranslate(node('沈孤鸿'));
    expect(after.x).toBeCloseTo(before.x + 50, 5);
    expect(after.y).toBeCloseTo(before.y, 5);
  });

  it('重置布局清 override 回基线位置', () => {
    const { canvas, node } = setup();
    const before = parseTranslate(node('林玄'));

    fireEvent.mouseDown(node('林玄'), { button: 0, clientX: 400, clientY: 300 });
    fireEvent.mouseMove(canvas, { clientX: 600, clientY: 460 });
    fireEvent.mouseUp(canvas, { clientX: 600, clientY: 460 });
    expect(parseTranslate(node('林玄'))).not.toEqual(before);

    fireEvent.click(screen.getByRole('button', { name: /重置布局/ }));
    expect(parseTranslate(node('林玄'))).toEqual(before);
    expect(screen.getByRole('button', { name: /重置布局/ })).toBeDisabled();
  });

  it('空白拖拽平移画布（跟手换算），节点图坐标不变', () => {
    const { canvas, node, viewG } = setup();
    const before = parseTranslate(node('林玄'));

    fireEvent.mouseDown(canvas, { button: 0, clientX: 100, clientY: 100 });
    // sf=2：client 位移 (100,60) → viewBox 平移 (50,30)
    fireEvent.mouseMove(canvas, { clientX: 200, clientY: 160 });
    fireEvent.mouseUp(canvas, { clientX: 200, clientY: 160 });

    expect(viewG().getAttribute('transform')).toContain('translate(50, 30)');
    expect(parseTranslate(node('林玄'))).toEqual(before);
    expect(screen.getByRole('button', { name: /重置布局/ })).toBeDisabled();
  });

  it('节点大小按度数、淡色圆头像渲染（无星云光晕）', () => {
    expect(nodeRadiusForDegree(0)).toBe(13);
    expect(nodeRadiusForDegree(4)).toBe(22);
    expect(nodeRadiusForDegree(100)).toBe(26);
    expect(nodeRadiusForDegree(0, true)).toBe(20);
    expect(centerTransformForNode({ x: 450, y: 320 }, 0.5)).toEqual({ scale: 1, x: -90, y: 0 });
    expect(centerTransformForNode({ x: 100, y: 100 }, 3)).toEqual({ scale: 1.6, x: 200, y: 160 });

    const { node } = setup();
    // 林玄度数 2（苏清月/沈孤鸿）且主角 → r=max(20, 13+√2*4.5)≈20；苏清月度数 1 → 17.5
    const hub = screen.getByTestId('character-disc-林玄');
    const leaf = screen.getByTestId('character-disc-苏清月');
    expect(hub.getAttribute('data-degree')).toBe('2');
    expect(Number(hub.getAttribute('r'))).toBeGreaterThan(Number(leaf.getAttribute('r')));
    expect(screen.queryByTestId('character-halo-林玄')).toBeNull();
    expect(screen.queryByTestId('faction-nebula-青云宗')).toBeNull();
    // 淡色底实心圆，不是渐变发光球
    expect(hub.getAttribute('fill')).not.toContain('url(');
    expect(node('林玄')).toBeInTheDocument();
  });

  it('花名册「图谱」定位：换中心+脉冲+详情，含附加档案字段', () => {
    const data = {
      nodes: [
        { id: '林玄', name: '林玄', faction: '青云宗', role: '主角', description: '剑仙', aliases: ['玄哥'], chapter_count: 42, realm: '化神期', inventory: ['青冥剑'], health_status: '左臂旧伤' },
        { id: '苏清月', name: '苏清月', faction: '太玄圣地', description: '圣女' },
      ],
      links: [{ source: '林玄', target: '苏清月', relation: '道侣', category: 'intimate' }],
    } as any;
    const { container } = render(<CharacterGraph3D data={data} isDark={true} />);
    fireEvent.click(screen.getByText('花名册'));
    const graphBtns = screen.getAllByText('图谱');
    fireEvent.click(graphBtns[graphBtns.length - 1]);

    // 定位脉冲 + 详情卡 + 附加字段
    expect(screen.getByTestId('locate-pulse-苏清月')).toBeInTheDocument();
    expect(screen.getByText(/一度关联网络/)).toBeInTheDocument();
    // 点邻居标签定位到林玄，详情带别名/出场/境界/持有/伤势
    fireEvent.click(screen.getByTestId('graph-node-relations').querySelector('.ant-tag')!);
    expect(screen.getByTestId('locate-pulse-林玄')).toBeInTheDocument();
    expect(screen.getByText(/别名：玄哥/)).toBeInTheDocument();
    expect(screen.getByText(/出场 42 章/)).toBeInTheDocument();
    expect(screen.getByText(/境界：化神期/)).toBeInTheDocument();
    expect(screen.getByText(/持有：青冥剑/)).toBeInTheDocument();
    expect(screen.getByText(/左臂旧伤/)).toBeInTheDocument();
    // 定位=换中心：林玄回到中心大圆，变换层复位
    const canvas = screen.getByTestId('character-graph-canvas');
    const viewG = canvas.querySelector('svg')!.querySelector('g')!;
    expect(viewG.getAttribute('transform')).toContain('translate(0, 0)');
    expect(parseTranslate(screen.getByTestId('character-node-林玄'))).toEqual({ x: 450, y: 320 });
    expect(container).toBeInTheDocument();
  });

  it('拖出画布被钳制，不丢节点', () => {
    const { canvas, node } = setup();
    fireEvent.mouseDown(node('林玄'), { button: 0, clientX: 400, clientY: 300 });
    fireEvent.mouseMove(canvas, { clientX: -5000, clientY: 9000 });
    fireEvent.mouseUp(canvas, { clientX: -5000, clientY: 9000 });
    expect(parseTranslate(node('林玄'))).toEqual({ x: 30, y: 600 });
  });
});
