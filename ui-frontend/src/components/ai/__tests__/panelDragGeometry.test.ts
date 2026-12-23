import { describe, expect, it } from 'vitest';
import { clampPanelPos, clampPanelHeight, floatWidthCap, snapPanelPos, resizeFromLeftEdge, resizePanelFrame } from '../panelDragGeometry';

describe('panelDragGeometry', () => {
  it('左缘调宽右缘锚定：变宽左缘左移，右缘不动', () => {
    const r = resizeFromLeftEdge(700, 900, 1600);
    expect(r).toEqual({ width: 700, x: 200 });
    expect(r.x + r.width).toBe(900);
  });

  it('左缘顶到视口边距时宽度停住，右缘不被推出', () => {
    const r = resizeFromLeftEdge(1200, 900, 1600);
    expect(r.width).toBe(880); // 渲染上限，旧存储宽 1200 的死区不存在
    expect(r.x + r.width).toBe(900);
    const edge = resizeFromLeftEdge(1200, 700, 1600);
    expect(edge.x).toBe(8); // 左缘顶边距后宽度同步停住
    expect(edge.width).toBe(692);
  });

  it('窄视口渲染上限随视口收', () => {
    expect(floatWidthCap(800)).toBe(776);
    expect(resizeFromLeftEdge(880, 790, 800).width).toBe(776);
  });

  it('拖移钳制整面板留在视口内，不再大半出屏', () => {
    expect(clampPanelPos({ x: -700, y: -50 }, 800, 700, 1600, 1000, 46)).toEqual({ x: 8, y: 8 });
    expect(clampPanelPos({ x: 1500, y: 900 }, 800, 700, 1600, 1000, 46)).toEqual({ x: 792, y: 254 });
  });

  describe('resizePanelFrame 全框 resize（对边锚定、拖边跟光标）', () => {
    const start = { x: 700, y: 200, width: 540, height: 600 };
    const vp = { width: 1600, height: 1000 };

    it('e 右缘拉宽：左缘锚定', () => {
      expect(resizePanelFrame(start, 'e', 100, 0, vp)).toEqual({ x: 700, y: 200, width: 640, height: 600 });
    });
    it('w 左缘拉宽：右缘锚定、x 同步左移', () => {
      const r = resizePanelFrame(start, 'w', -100, 0, vp);
      expect(r).toEqual({ x: 600, y: 200, width: 640, height: 600 });
      expect(r.x + r.width).toBe(1240);
    });
    it('s 下缘拉高：顶缘锚定', () => {
      expect(resizePanelFrame(start, 's', 0, 80, vp)).toEqual({ x: 700, y: 200, width: 540, height: 680 });
    });
    it('n 上缘拉高：底缘锚定、y 同步上移', () => {
      const r = resizePanelFrame(start, 'n', 0, -80, vp);
      expect(r).toEqual({ x: 700, y: 120, width: 540, height: 680 });
      expect(r.y + r.height).toBe(800);
    });
    it('se 右下角斜拉：宽高同变、左上锚定', () => {
      expect(resizePanelFrame(start, 'se', 60, 40, vp)).toEqual({ x: 700, y: 200, width: 600, height: 640 });
    });
    it('nw 左上角斜拉：右下锚定、x/y 同步', () => {
      const r = resizePanelFrame(start, 'nw', -60, -40, vp);
      expect(r).toEqual({ x: 640, y: 160, width: 600, height: 640 });
      expect(r.x + r.width).toBe(1240);
      expect(r.y + r.height).toBe(800);
    });
    it('ne/sw 对角同样锚定对边', () => {
      expect(resizePanelFrame(start, 'ne', 60, -40, vp)).toEqual({ x: 700, y: 160, width: 600, height: 640 });
      expect(resizePanelFrame(start, 'sw', -60, 40, vp)).toEqual({ x: 640, y: 200, width: 600, height: 640 });
    });
    it('min 宽 360 / min 高 420 顶住不破', () => {
      expect(resizePanelFrame(start, 'e', -999, 0, vp).width).toBe(360);
      expect(resizePanelFrame(start, 'w', 999, 0, vp)).toEqual({ x: 880, y: 200, width: 360, height: 600 });
      expect(resizePanelFrame(start, 's', 0, -999, vp).height).toBe(420);
      expect(resizePanelFrame(start, 'n', 0, 999, vp)).toEqual({ x: 700, y: 380, width: 540, height: 420 });
    });
    it('整框钳制视口内：右/底不越边距与状态栏，左/顶顶边距停住', () => {
      const r = resizePanelFrame(start, 'se', 9999, 9999, vp);
      expect(r.width).toBe(880); // 渲染上限
      expect(r.x + r.width).toBeLessThanOrEqual(1600 - 8);
      expect(r.y + r.height).toBe(1000 - 46); // 底边让状态栏
      const l = resizePanelFrame(start, 'nw', -9999, -9999, vp);
      expect(l.x).toBeGreaterThanOrEqual(8);
      expect(l.y).toBe(8);
      expect(l.x + l.width).toBe(1240);
      expect(l.y + l.height).toBe(800);
    });
    it('maxWidth 取可达渲染宽时不越它（防死区），minWidth 展开态抬高', () => {
      expect(resizePanelFrame(start, 'e', 999, 0, vp, 46, 568).width).toBe(568);
      expect(resizePanelFrame(start, 'e', -999, 0, vp, 46, 880, 580).width).toBe(580);
    });
    it('贴边吸附：距边≤12吸边距，远了不动', () => {
      expect(snapPanelPos({ x: 16, y: 300 }, 800, 700, 1600, 1000, 46)).toEqual({ x: 8, y: 254 });
      expect(snapPanelPos({ x: 784, y: 14 }, 800, 700, 1600, 1000, 46)).toEqual({ x: 792, y: 8 });
      expect(snapPanelPos({ x: 400, y: 100 }, 800, 700, 1600, 1000, 46)).toEqual({ x: 400, y: 100 });
    });
    it('窄窗/小高窗下限让位视口不溢出', () => {
      expect(floatWidthCap(320)).toBe(304);
      expect(clampPanelHeight(760, 480)).toBe(426);
    });
    it('clampPanelHeight 夹进 [420, vh-46-8]', () => {
      expect(clampPanelHeight(100, 1000)).toBe(420);
      expect(clampPanelHeight(600, 1000)).toBe(600);
      expect(clampPanelHeight(9999, 1000)).toBe(946);
    });
  });
});
