/**
 * 工具协议标记剥离的闸门测试（T-117）
 *
 * 为什么要有它：用户截图里整屏都是孤立的 `</tool_call>` —— 旧实现只匹配"成对标签"
 * 与"尾部未闭合的开标签"，于是这种纯闭标签墙一条都没被清掉，直接糊在对话正文里。
 * 所以这里把"用户真的见到过的那种形态"钉成断言。
 */
import { describe, it, expect } from 'vitest';
import {
  stripToolProtocolArtifactsDetailed,
  TOOL_MARKER_ANOMALY_THRESHOLD,
  TOOL_PROTOCOL_EMPTY_HINT,
} from '../GlobalAIAssistant';

describe('工具协议标记剥离（T-117）', () => {
  it('整墙孤立闭标签（用户截图那种）必须清空且计入标记数', () => {
    const wall = '</tool_call>'.repeat(40);
    const r = stripToolProtocolArtifactsDetailed(wall);
    expect(r.text.trim()).toBe('');
    expect(r.text).not.toContain('tool_call');
    expect(r.markers).toBeGreaterThanOrEqual(TOOL_MARKER_ANOMALY_THRESHOLD);
  });

  it('成对区块只留正文，参数整段丢弃', () => {
    const raw = '先说明一句。<tool_call>{"name":"chapter.read","args":{"id":1}}</tool_call>后置一句。';
    const r = stripToolProtocolArtifactsDetailed(raw);
    expect(r.text).toContain('先说明一句');
    expect(r.text).toContain('后置一句');
    expect(r.text).not.toContain('chapter.read');
  });

  it('开标签在中间/结尾：其后的半截载荷一并丢弃', () => {
    const mid = '正文A<tool_call>{"name":"x"';
    const r = stripToolProtocolArtifactsDetailed(mid);
    expect(r.text).toBe('正文A');
  });

  it('转义形态 &lt;tool_call&gt; 同样要被清掉', () => {
    const r = stripToolProtocolArtifactsDetailed('正文&lt;tool_call&gt;{"a":1}&lt;/tool_call&gt;尾巴');
    expect(r.text).not.toContain('tool_call');
    expect(r.text).toContain('正文');
    expect(r.text).toContain('尾巴');
  });

  it('普通正文一字不改（防误伤）', () => {
    const plain = '这是一段普通回答，含英文 tool call 字样与 <b>标签</b>。';
    const r = stripToolProtocolArtifactsDetailed(plain);
    expect(r.text).toBe(plain);
    expect(r.markers).toBe(0);
  });

  it('清空提示是中性人话、且不含内部术语', () => {
    expect(TOOL_PROTOCOL_EMPTY_HINT).not.toMatch(/tool_call|协议|protocol/i);
    expect(TOOL_PROTOCOL_EMPTY_HINT.length).toBeGreaterThan(4);
  });

  it('思考标签不得漏进正文（用户截图 </thinking> 回归）', () => {
    const r = stripToolProtocolArtifactsDetailed('先看末尾。 </thinking>要点如下：');
    expect(r.text).toBe('要点如下：');
    expect(r.text).not.toMatch(/think/i);
  });

  it('成对 <thinking> 块整段丢弃；孤立闭标签前的思考残片也丢弃', () => {
    const paired = stripToolProtocolArtifactsDetailed('<thinking>内部推理</thinking>正式回答');
    expect(paired.text).toBe('正式回答');
    const orphan = stripToolProtocolArtifactsDetailed('内部推理残片</thinking>正式回答');
    expect(orphan.text).toBe('正式回答');
  });

  it('流式半截思考标签不闪现在正文里', () => {
    const r = stripToolProtocolArtifactsDetailed('正式回答</think', { partialTail: true });
    expect(r.text).toBe('正式回答');
  });
});
