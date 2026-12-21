// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import {
  PLUGIN_SCOPE_LABEL, buildPluginEntries, buildPluginFacts, filterDisplayableEntries,
  resolvePluginUsability, type PluginRecord,
} from '../../../api/plugins';

function record(partial: Partial<PluginRecord>): PluginRecord {
  return {
    id: 'x', name: 'x', displayName: 'x', version: '1.0.0', description: '',
    kind: 'package', sourceType: 'npm', sourceRef: 'x', installPath: 'data/plugins/x',
    manifest: { id: 'x', name: 'x', kind: 'package' },
    enabled: false, experimental: false, status: 'installed', lastError: '',
    capabilities: [], createdAt: 0, updatedAt: 0,
    ...partial,
  };
}

/** 注册了工具：助手能直接调用 */
const TOOL_PLUGIN = record({ id: 'tooling', name: 'tooling', capabilities: ['tool:check_chapter'] });
/** 只带自己的界面 */
const UI_PLUGIN = record({
  id: 'widget', name: 'widget', hasWebWidget: true, capabilities: ['web:http://127.0.0.1:18472/'],
});
/** 别的软件的原生插件清单：本软件不能直接跑，但有转换引擎 */
const OTHER_SOFTWARE_PLUGIN = record({
  id: 'foreign', name: 'foreign',
  manifest: { id: 'foreign', name: 'foreign', kind: 'package', hostNative: true },
});
/** 什么都没有 */
const EMPTY_PLUGIN = record({ id: 'empty', name: 'empty' });
/** GitHub 技能插件：capabilities 全是 skill: 前缀，无工具、无界面、无本机命令（批次 S / P0-2 现场） */
const SKILL_PLUGIN = record({
  id: 'github-github-github-mcp-server',
  name: 'github-github-github-mcp-server',
  kind: 'skill',
  displayName: '',
  description: '',
  status: 'active',
  enabled: true,
  capabilities: Array.from({ length: 18 }, (_, i) =>
    `skill:github-github-github-mcp-server${i ? '#' + (i + 1) : ''}`),
});

const usabilityOf = (rec: PluginRecord) => resolvePluginUsability(buildPluginFacts(rec));

describe('插件可用性判定（事实驱动，T-093）', () => {
  it('有工具注册 ⇒ 可用（助手能直接调用）', () => {
    const u = usabilityOf(TOOL_PLUGIN);
    expect(u.scope).toBe('usable');
    expect(u.label).toBe(PLUGIN_SCOPE_LABEL.usable);
    expect(u.reason).toContain('助手可以直接调用');
    expect(u.facts.serverTools).toBe('yes');
  });

  it('有界面声明 ⇒ 自带界面：仍留在清单里（能装能启用），只说「重启后生效」', () => {
    const u = usabilityOf(UI_PLUGIN);
    expect(u.scope).toBe('ui');
    expect(u.label).toBe(PLUGIN_SCOPE_LABEL.ui);
    expect(u.facts.clientUi).toBe('yes');
    expect(u.reason).toContain('重启后生效');
    // 不承诺具体渲染位置之外的实现细节
    expect(u.reason).not.toContain('不渲染');
  });

  it('别的软件的原生插件 ⇒ 需转换（给转换入口，不给假开关）', () => {
    const u = usabilityOf(OTHER_SOFTWARE_PLUGIN);
    expect(u.scope).toBe('convertible');
    expect(u.label).toBe(PLUGIN_SCOPE_LABEL.convertible);
    expect(u.facts.hostNative).toBe(true);
    expect(u.reason).toContain('转换成等效插件');
  });

  it('既没工具也没界面 ⇒ 不可用，但仍上屏（标明原因、能卸载，不静默消失）', () => {
    const u = usabilityOf(EMPTY_PLUGIN);
    expect(u.scope).toBe('unusable');
    expect(u.label).toBe(PLUGIN_SCOPE_LABEL.unusable);
    expect(filterDisplayableEntries(buildPluginEntries([EMPTY_PLUGIN])).map((e) => e.key))
      .toEqual(['empty']);
  });

  it('纯技能插件必须可见：已安装 active、18 条 skill 能力不得被当成「不可用」过滤', () => {
    const u = usabilityOf(SKILL_PLUGIN);
    expect(u.scope).toBe('usable');
    expect(buildPluginFacts(SKILL_PLUGIN).skillCount).toBe(18);
    expect(u.reason).toContain('18 项 Agent 技能');
    expect(u.reason).toContain('技能库');
    expect(filterDisplayableEntries(buildPluginEntries([SKILL_PLUGIN])).map((e) => e.key))
      .toEqual(['github-github-github-mcp-server']);
  });

  it('读不到包内声明的条目：两项标 unknown，不当成「有」', () => {
    const facts = buildPluginFacts(null);
    expect(facts.clientUi).toBe('unknown');
    expect(facts.serverTools).toBe('unknown');
    expect(facts.hostNative).toBe(false);
    expect(resolvePluginUsability(facts).scope).toBe('unusable');
  });

  it('清单只来自登记表：四类全上屏，不可用的标明原因不藏', () => {
    const entries = buildPluginEntries([TOOL_PLUGIN, EMPTY_PLUGIN, UI_PLUGIN, OTHER_SOFTWARE_PLUGIN]);
    expect(entries.map((e) => e.key)).toEqual(['tooling', 'empty', 'widget', 'foreign']);
    expect(filterDisplayableEntries(entries).map((e) => e.key))
      .toEqual(['tooling', 'empty', 'widget', 'foreign']);
  });

  it('声明了本机命令的插件即使没启用也上屏，并说清是权限档不允许', () => {
    const cmd = record({
      id: 'cmd', name: 'cmd', status: 'error', spawnBlocked: true,
      spawnCommands: [{ command: 'python', args: ['-m', 'demo_srv'] }],
    });
    const shown = filterDisplayableEntries(buildPluginEntries([cmd], false));
    expect(shown.map((e) => e.key)).toEqual(['cmd']);
    expect(shown[0].usability.reason).toContain('当前权限档不允许');
  });

  it('判定文案不含外来字样（大小写都查）', () => {
    for (const rec of [TOOL_PLUGIN, UI_PLUGIN, OTHER_SOFTWARE_PLUGIN, EMPTY_PLUGIN]) {
      const u = usabilityOf(rec);
      for (const word of ['dsh', 'profile', 'bundle']) {
        expect(u.label.toLowerCase()).not.toContain(word);
        expect(u.reason.toLowerCase()).not.toContain(word);
      }
    }
  });
});
