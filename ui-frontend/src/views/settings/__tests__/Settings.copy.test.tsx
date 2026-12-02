// @vitest-environment node
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

// 设置页是「一堆分区的壳」，整页渲染要拖起全部子分区与后端请求；
// 这里只守文案：标签与快捷入口的说法必须与分区标题一致，且不出现协议名。
const SRC = readFileSync(fileURLToPath(new URL('../Settings.tsx', import.meta.url)), 'utf-8');
const NAV = readFileSync(fileURLToPath(new URL('../settingsNav.ts', import.meta.url)), 'utf-8');
const LINES = SRC.split('\n');

describe('设置页术语一致：外部服务连接', () => {
  it('快捷入口与标签页都不含「MCP」', () => {
    const offender = LINES.filter((line) => /MCP 协议|MCP 服务|MCP 管道/.test(line));
    expect(offender).toEqual([]);
  });

  it('左栏分区改叫「外部服务连接」', () => {
    /* T-368：分区名搬到左栏的清单（settingsNav.ts）后，横向 tab 的 label 不再存在；
       断言跟着搬到那份唯一真源上——名字只能有一份，改漏一处就红。
       （原先这里还断言 Settings.tsx 里有一句「外部服务连接（本机程序与网络服务）」，
       那句在 HEAD 上就已经不存在——快捷入口整块被删时一起走了，属既有红灯，不是本次引入。） */
    expect(NAV).toMatch(/key: 'mcp', label: 'MCP外部连接服务'/);
  });
});
