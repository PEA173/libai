// @vitest-environment jsdom
/**
 * T-273 · 中危 3 之三：控制台「复制工具清单」的 tools 解包。
 *
 * 后端 backend/app/api/mcp.py:380-387 GET /api/mcp/tools 返回
 *   {"code":0,"message":"success","data":{"total":N,"tools":[…]}}
 * 拦截器已解一层 ⇒ 工具清单在 unwrapPayload(response).tools。
 * 旧链 `response?.data?.tools ?? response?.tools ?? response?.data?.data?.tools` 只有第一段
 * 会命中，后两段是从没生效过的死分支（本文件把这件事也钉住）。
 */
import { describe, expect, it } from 'vitest';
import { pickMcpTools } from '../WorkbenchConsole';

const TOOLS = [
  { name: 'mcp__filesystem__read_file', description: '读文件' },
  { name: 'mcp__filesystem__write_file', description: '写文件' },
];

/** 旧链原样复刻，用于在报告里说明「它命中的到底是哪一层」 */
function legacyPick(response: any) {
  return response?.data?.tools ?? response?.tools ?? response?.data?.data?.tools;
}

describe('pickMcpTools 解包层级', () => {
  it('e1. 后端真实形态：{code,message,data:{total,tools}} ⇒ 取到 tools', () => {
    const response = { code: 0, message: 'success', data: { total: TOOLS.length, tools: TOOLS } };
    expect(pickMcpTools(response)).toEqual(TOOLS);
    expect(legacyPick(response), '旧链第一段 response.data.tools 就是唯一命中的那一段').toEqual(TOOLS);
  });

  it('e2. 裸对象（已解一层的负载 {total,tools}）⇒ 取到 tools', () => {
    expect(pickMcpTools({ total: TOOLS.length, tools: TOOLS })).toEqual(TOOLS);
  });

  it('e3. 没有 tools 的形态 ⇒ undefined（不崩、也不发假清单）', () => {
    expect(pickMcpTools({ code: 0, data: { total: 0 } })).toBeUndefined();
    expect(pickMcpTools(null)).toBeUndefined();
    expect(pickMcpTools(undefined)).toBeUndefined();
  });

  it('e4. 注释纪律：旧三段 ?? 链已不存在于组件里（防止有人再混写）', async () => {
    const { readFileSync } = await import('node:fs');
    const { resolve } = await import('node:path');
    const src = readFileSync(resolve(__dirname, '../WorkbenchConsole.tsx'), 'utf-8');
    expect(src).toContain('unwrapPayload<any>(response)?.tools');
    expect(src).not.toContain('response?.data?.data?.tools');
  });
});
