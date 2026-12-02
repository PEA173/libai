/**
 * T-466：产出物回流（成果画布的数据源）守卫测试
 *
 * 验证（对应任务验收 b / c）：
 * 1. 内核 presented 帧 → 每个文件一条画布条目（标题=文件名，正文=路径+说明）
 * 2. 没有帧 / 空 files / 废条目 ⇒ 一条都不产出（画布保持空态，不造假）
 * 3. 同一帧重复到达（重连重放）幂等，不刷屏
 * 4. 不复制文件内容：条目正文只指向路径，不假装读过文件
 * 5. 三个流式入口都把 onPresented 接上（漏一个就有一半入口看不到产物）
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import {
  presentedArtifactsFrom,
  presentedBasename,
  presentedFilesFrom,
  mergePresentedArtifacts,
} from '../presentedArtifacts';

const AT = '2026-11-05T00:00:00.000Z';

describe('内核 present 投递 → 成果画布条目', () => {
  it('每个文件一条，标题取文件名，正文写明路径与说明', () => {
    const frame = {
      turn: 2,
      tool_call_id: 'call-9',
      files: [
        { path: 'G:/作品/第一章大纲.md', description: '一到三章' },
        { path: 'G:\\作品\\人物表.md' },
      ],
    };
    const artifacts = presentedArtifactsFrom(frame, AT);
    expect(artifacts).toHaveLength(2);
    expect(artifacts[0].title).toBe('第一章大纲.md');
    expect(artifacts[0].type).toBe('generic_doc');
    expect(artifacts[0].content).toContain('G:/作品/第一章大纲.md');
    expect(artifacts[0].content).toContain('说明：一到三章');
    expect(artifacts[1].title).toBe('人物表.md');
    expect(artifacts[1].content).not.toContain('说明：');
    expect(artifacts[0].createdAt).toBe(AT);
    // id 必须可判重（turn + callId + 序号）
    expect(new Set(artifacts.map((a) => a.id)).size).toBe(2);
  });

  it('没有投递就没有条目（空态不许造）', () => {
    expect(presentedArtifactsFrom(undefined, AT)).toEqual([]);
    expect(presentedArtifactsFrom({ turn: 1, tool_call_id: 'c' }, AT)).toEqual([]);
    expect(presentedArtifactsFrom({ turn: 1, tool_call_id: 'c', files: [] }, AT)).toEqual([]);
    expect(
      presentedArtifactsFrom({ files: [{ path: '   ' }, 'junk', null, { des: 1 }] }, AT),
    ).toEqual([]);
    expect(presentedFilesFrom('nonsense')).toEqual([]);
  });

  it('正文只指向文件，不把内容抄进画布', () => {
    const [artifact] = presentedArtifactsFrom({ files: [{ path: 'a/b.md' }] }, AT);
    expect(artifact.content).toContain('a/b.md');
    expect(artifact.content).toContain('不复制内容');
    expect(artifact.versions?.[0].content).toBe(artifact.content);
  });

  it('同一帧重复到达幂等：同 id 不重复入列，新条目排在最前', () => {
    const first = presentedArtifactsFrom({ turn: 1, tool_call_id: 'c', files: [{ path: 'a.md' }] }, AT);
    const second = presentedArtifactsFrom({ turn: 2, tool_call_id: 'd', files: [{ path: 'b.md' }] }, AT);
    const once = mergePresentedArtifacts([], first);
    const twice = mergePresentedArtifacts(once, first);
    expect(twice).toBe(once);
    expect(mergePresentedArtifacts(once, second).map((a) => a.title)).toEqual(['b.md', 'a.md']);
  });

  it('文件名解析同时认两种分隔符', () => {
    expect(presentedBasename('a/b/c.md')).toBe('c.md');
    expect(presentedBasename('a\\b\\c.md')).toBe('c.md');
    expect(presentedBasename('c.md')).toBe('c.md');
  });
});

describe('接线：三个流式入口都挂上了 onPresented', () => {
  const ASSISTANT = readFileSync(resolve(__dirname, '../../GlobalAIAssistant.tsx'), 'utf-8');
  const API = readFileSync(resolve(__dirname, '../../../api/ai.ts'), 'utf-8');

  it('SSE 解析器认 presented 帧并转交 onPresented', () => {
    expect(API).toContain("data.type === 'presented'");
    expect(API).toContain('callbacks.onPresented?.(');
  });

  it('全局助手的每个流式入口都传了同一个处理器', () => {
    const attached = ASSISTANT.split('onPresented: onPresentedArtifacts').length - 1;
    const toolProgressHooks = ASSISTANT.split('onToolProgress: (progress: ToolProgressEvent) => {').length - 1;
    expect(toolProgressHooks).toBeGreaterThanOrEqual(1);
    expect(attached).toBe(toolProgressHooks);
  });
});
