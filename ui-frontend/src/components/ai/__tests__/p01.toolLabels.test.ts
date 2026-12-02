// @vitest-environment jsdom
/**
 * P0-1 / P1-6：工具卡中文名映射（梨侧 lzh_* 工具一个都不能落到原始名）。
 *
 * 判据不是「写了几个」，而是「内核工具面里每一个 lzh_* 都有中文标签」——
 * P1-6 加了浏览器四动作，这个用例就必须跟着覆盖，否则工具卡会露 `lzh_browser_act`。
 */
import { describe, expect, it } from 'vitest';
import { TOOL_SEMANTIC_MAP, getToolSemanticInfo } from '../chat-renderer';

const LZH_TOOLS = [
  'lzh_query_novels', 'lzh_list_chapters', 'lzh_read_chapter', 'lzh_read_outline',
  'lzh_list_characters', 'lzh_save_chapter_content', 'lzh_update_outline',
  'lzh_browser_open', 'lzh_browser_read', 'lzh_browser_tabs', 'lzh_browser_close',
  // P1-6：自动化四动作
  'lzh_browser_observe', 'lzh_browser_act', 'lzh_browser_extract', 'lzh_browser_screenshot',
  'lzh_tools_search', 'lzh_tools_call',
];

describe('P0-1 工具卡中文名', () => {
  it('梨侧 17 个工具都有中文标签', () => {
    for (const name of LZH_TOOLS) {
      const info = getToolSemanticInfo(name);
      expect(info.label, name).not.toBe(name);
      expect(info.label.length, name).toBeGreaterThan(0);
      expect(TOOL_SEMANTIC_MAP[name], name).toBeTruthy();
    }
    expect(Object.keys(TOOL_SEMANTIC_MAP).filter((k) => k.startsWith('lzh_')).length).toBe(17);
  });

  it('网关两个元工具显示为「检索/调用创作工具」', () => {
    expect(getToolSemanticInfo('lzh_tools_search').label).toBe('检索创作工具');
    expect(getToolSemanticInfo('lzh_tools_call').label).toBe('调用创作工具');
  });

  it('P1-6 四动作各有独立中文名（不是同一个兜底标签）', () => {
    const labels = ['lzh_browser_observe', 'lzh_browser_act', 'lzh_browser_extract', 'lzh_browser_screenshot']
      .map((n) => getToolSemanticInfo(n).label);
    expect(new Set(labels).size).toBe(4);
    expect(labels).not.toContain('操作');
  });

  it('梨侧助手用的点号浏览器工具名也有中文标签', () => {
    // 梨侧（内置浏览器动作面）用的是 browser.* 点号名；缺一条就会在工具卡上露原始名。
    const dotTools = [
      'browser.open_url', 'browser.read_page', 'browser.list_tabs', 'browser.close_tab',
      'browser.snapshot', 'browser.interact', 'browser.assert',
      'browser.observe', 'browser.act', 'browser.extract', 'browser.screenshot',
    ];
    for (const name of dotTools) {
      const info = getToolSemanticInfo(name);
      expect(info.label, name).not.toBe(name);
      expect(TOOL_SEMANTIC_MAP[name], name).toBeTruthy();
    }
  });
});
