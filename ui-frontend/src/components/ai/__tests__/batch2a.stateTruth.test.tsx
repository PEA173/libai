// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import { findCrossScopeCombos, findComboConflict } from '../../../hooks/useKeyboardShortcuts';
import { findLocalFile } from '../../../views/ai-tools/localModelPanels';
import { authorRulesHint } from '../ComposerAuthorRulesToggle';

describe('批2A 状态说谎', () => {
  it('跨 scope 同键可查到，同 scope 冲突仍拒绝', () => {
    // assistant.find(panel, Mod+F) 与 editor.find(manuscript, Mod+F) 跨 scope
    const cross = findCrossScopeCombos('assistant.find', 'Mod+F', {});
    expect(cross.map((d) => d.id)).toContain('editor.find');
    expect(findComboConflict('assistant.find', 'Mod+K', {})).toBeUndefined();
  });
  it('子串文件不冒认已安装，差量化后缀才算', () => {
    const files = [{ filename: 'Qwen3.5-27B-Q4_K_M.gguf', size: 1, size_human: '1', registered: true }];
    expect(findLocalFile(files, 'Qwen3')).toBeNull();
    expect(findLocalFile(files, 'Qwen3.5-27B')).not.toBeNull();
    expect(findLocalFile(files, 'Qwen3.5-27B-Q8_0')).toBeNull();
  });
  it('规则开但无作品明说不注入', () => {
    expect(authorRulesHint('on', false)).toContain('未指定作品');
    expect(authorRulesHint('on', true)).toContain('注入当前作品');
  });
});
