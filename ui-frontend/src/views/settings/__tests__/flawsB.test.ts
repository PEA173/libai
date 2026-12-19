import { describe, expect, it } from 'vitest';
import { humanizeScopeText } from '../GrowthSection';
import { capsuleIsEmpty, cleanCapsuleContent } from '../MemoryCenterSection';
import { gpuLayersText } from '../localEngineTelemetry';
import { accelText } from '../EngineTelemetry';

describe('B组瑕疵修复纯函数', () => {
  it('成长页内部 ID 换人话（B33）', () => {
    const out = humanizeScopeText('novel:1797225800427 与 project:ip_mxstnk8l_5tmtzu 及 global');
    expect(out).not.toMatch(/novel:|project:|global/);
    expect(out).toContain('这部作品');
  });

  it('胶囊模板注释与重复暂无记录清洗（B28）', () => {
    const raw = '<!-- aris-capsule scope=novel:123 -->\n## 偏好\n- 暂无记录\n- 暂无记录\n- 暂无记录\n## 作品\n- 暂无记录\n';
    const cleaned = cleanCapsuleContent(raw);
    expect(cleaned).not.toContain('aris-capsule');
    expect(cleaned).not.toContain('novel:');
    expect((cleaned.match(/暂无记录/g) || []).length).toBeLessThanOrEqual(1);
    expect(capsuleIsEmpty(raw)).toBe(true);
    expect(capsuleIsEmpty('## 偏好\n- 喜欢短句')).toBe(false);
    expect(capsuleIsEmpty('【孵化项目胶囊】（派生自己登记记录）\n当前目标\n暂无记录\n已拍板\n暂无记录\n下一步')).toBe(true);
  });

  it('无 GPU 时 999/999 哨兵不直出（B46）', () => {
    const t = gpuLayersText({ offloaded: 999, total: 999, estimated: false });
    expect(t.main).not.toContain('999');
    expect(t.main).toContain('未检测到可用显卡');
    const a = accelText({ kind: 'cpu', gpuLayers: 999, reason: 'x', verifiedBy: 'probe' });
    expect(a.layersText).not.toContain('999');
    expect(a.layersText).toContain('CPU');
  });
});
