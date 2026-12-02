/**
 * T-210 缺陷④ 的闸门：浮层在任何位置都必须完整落在视口内。
 *
 * 用户截图现场：权限菜单挂在窗口最右边的图标上，菜单写死 left:0 + width:178，
 * 右半边（含「扩展能力（电脑软件/浏览器）…」说明）被窗口边缘切掉。
 *
 *   e. 贴右 ⇒ 翻到锚点左侧展开，右边界 ≤ 视口宽；贴左 ⇒ 左边界 ≥ 留白（反向验证：
 *      把定位改回固定左对齐，e 立刻红）
 *   f. 窄容器（420px 右面板）里同样不溢出，宽度按可用宽度收窄
 */
import { describe, it, expect } from 'vitest';
import { placeHorizontally, placeVertically } from '../placement';

const VIEWPORT = { width: 1440, height: 900 };
const MENU_WIDTH = 178;

describe('T-210 ④ 浮层水平定位', () => {
  it('e) 锚点贴窗口右缘 ⇒ 向左展开，右边界不超过视口', () => {
    const anchor = { left: 1300, right: 1340, top: 780, bottom: 804 };
    const placed = placeHorizontally(anchor, MENU_WIDTH, VIEWPORT, { preferredSide: 'right', margin: 8 });

    expect(placed.right).toBeLessThanOrEqual(VIEWPORT.width - 8);
    expect(placed.left).toBeGreaterThanOrEqual(8);
    expect(placed.side).toBe('left');
    // 翻到左后仍在锚点附近，不是随便挪到屏幕中间
    expect(placed.right).toBe(anchor.right);
  });

  it('e2) 锚点贴窗口左缘 ⇒ 保持向右展开，左边界不小于留白', () => {
    const anchor = { left: 0, right: 40, top: 400, bottom: 424 };
    const placed = placeHorizontally(anchor, MENU_WIDTH, VIEWPORT, { preferredSide: 'right', margin: 8 });

    expect(placed.left).toBe(8);
    expect(placed.side).toBe('right');
    expect(placed.right).toBeLessThanOrEqual(VIEWPORT.width - 8);
  });

  it('e3) 任意 x 位置扫一遍：没有一个位置会溢出视口', () => {
    for (let x = -40; x <= VIEWPORT.width + 40; x += 7) {
      const placed = placeHorizontally({ left: x, right: x + 40, top: 100, bottom: 124 }, MENU_WIDTH, VIEWPORT);
      expect(placed.left).toBeGreaterThanOrEqual(8);
      expect(placed.right).toBeLessThanOrEqual(VIEWPORT.width - 8);
    }
  });

  it('f) 窄容器 420px（右侧面板）里不横向溢出，宽度自动收窄', () => {
    const narrow = { width: 420, height: 820 };
    const placed = placeHorizontally({ left: 380, right: 412, top: 700, bottom: 724 }, MENU_WIDTH, narrow, { margin: 8 });

    expect(placed.left).toBeGreaterThanOrEqual(8);
    expect(placed.right).toBeLessThanOrEqual(narrow.width - 8);
    expect(placed.width).toBeLessThanOrEqual(narrow.width - 16);
  });

  it('f2) 视口比面板还窄时按可用宽度收窄而不是溢出', () => {
    const tiny = { width: 160, height: 600 };
    const placed = placeHorizontally({ left: 120, right: 150, top: 300, bottom: 324 }, MENU_WIDTH, tiny, { margin: 8 });
    expect(placed.width).toBe(144);
    expect(placed.left).toBe(8);
    expect(placed.right).toBeLessThanOrEqual(tiny.width - 8);
  });
});

describe('T-210 ④ 浮层垂直定位', () => {
  it('顶部锚点下方展开；底部锚点向上展开；两边都塞不下时夹在视口内', () => {
    const top = placeVertically({ left: 100, right: 140, top: 20, bottom: 44 }, 260, VIEWPORT);
    expect(top.side).toBe('below');
    expect(top.top).toBeGreaterThanOrEqual(8);

    const bottom = placeVertically({ left: 100, right: 140, top: 820, bottom: 844 }, 260, VIEWPORT);
    expect(bottom.side).toBe('above');
    expect(bottom.bottom).toBeLessThanOrEqual(VIEWPORT.height - 8);

    const tight = placeVertically({ left: 100, right: 140, top: 300, bottom: 324 }, 1000, VIEWPORT);
    expect(tight.top).toBeGreaterThanOrEqual(8);
    expect(tight.bottom).toBeLessThanOrEqual(VIEWPORT.height - 8);
  });
});
