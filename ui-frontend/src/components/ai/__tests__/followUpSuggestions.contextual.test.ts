import { describe, expect, it } from 'vitest';
import { deriveFollowUpSuggestions } from '../assistant/followUpSuggestions';

const labels = (text: string, user = '') =>
  deriveFollowUpSuggestions(text, { pathname: '/', tabTitle: '新建孵化项目 副本', lastUserMessage: user })
    .map((p) => p.label);

describe('追问推荐必须贴合当前任务，而不是固定小说三连', () => {
  it('抖音任务里出现“人设/冲突”等举例词，仍推荐抖音相关操作', () => {
    const text = `
可以帮你做这些事：
- 看看我最近发的 10 个作品数据
- 把这个视频的文案提取出来
- 查一下这个视频下的评论
- 帮我建一个 AI 分身，人设是随性搞笑的女主播

我会先核对账号和工具状态。涉及发布/投稿这类写操作会先确认方案。
另外，写小说时常见的人设、人物关系与冲突也可以交给我处理。
`;
    const got = labels(text, '帮我看看抖音作品数据，再查一下评论');
    expect(got.length).toBeGreaterThan(0);
    expect(got.some((l) => l.includes('作品数据') || l.includes('评论') || l.includes('文案'))).toBe(true);
    expect(got).not.toContain('设计首次高光场面');
    expect(got).not.toContain('补全人物关系与冲突');
    expect(got).not.toContain('检查设定自洽性');
  });

  it('优先复用回复中列出的真实操作原话，而不是泛化主题建议', () => {
    const text = `
这些都可以直接做：
- “看看我最近发的 10 个作品数据”
- “把这个视频的文案提取出来”
- “查一下这个视频下的评论”
- “帮我建一个 AI 分身，人设是随性搞笑的女主播”

下一步：回复“登录”，我把授权二维码发你。
`;
    const got = deriveFollowUpSuggestions(text);
    expect(got[0]).toMatchObject({ label: '回复「登录」继续', prompt: '登录' });
    expect(got).toContainEqual({ label: '查看作品数据', prompt: '看看我最近发的 10 个作品数据' });
    expect(got).toContainEqual({ label: '提取视频文案', prompt: '把这个视频的文案提取出来' });
    expect(got).not.toContainEqual(expect.objectContaining({ label: '设计首次高光场面' }));
  });

  it('明确的「下一步：回复“登录”」优先成为第一个推荐', () => {
    const text = [
      '当前还没有连接账号，工具本身已经可用。',
      '下一步：回复“登录”，我把授权二维码发你。',
      '你也可以让我检查小说人设和世界观设定。',
    ].join('\n');
    const got = deriveFollowUpSuggestions(text);
    expect(got[0]?.label).toBe('回复「登录」继续');
    expect(got[0]?.prompt).toBe('登录');
  });

  it('纯工具/CLI 待办不推荐小说创作动作', () => {
    const text = `
刚查状态时发现 CLI 有新版，Windows 上自动升级不支持，需要手动跑 install.ps1 -Force。
不影响当前使用，想升级时说一声。下一步：回复“登录”，我把授权二维码发你。
`;
    const got = labels(text);
    expect(got[0]).toBe('回复「登录」继续');
    expect(got).not.toContain('细化第1章正文');
    expect(got).not.toContain('设计首次高光场面');
  });

  it('真正的人设回复仍然给角色设定建议', () => {
    const text = `
主角的人设需要更鲜明：他表面贪生怕死，实则在关键时刻最可靠。
反派与配角之间的利益冲突可以围绕资源分配展开，世界观中的境界体系也要统一。
`;
    const got = labels(text, '帮我完善人物设定');
    expect(got).toContain('设计首次高光场面');
    expect(got).toContain('补全人物关系与冲突');
  });

  it('无法识别主题时给通用下一步，不硬套小说建议', () => {
    const text = '这个问题可以从两个层面看：先确认事实，再决定下一步怎么处理。我们需要更多信息。';
    const got = labels(text);
    expect(got.some((l) => l.includes('深入展开') || l.includes('清单'))).toBe(true);
    expect(got).not.toContain('设计首次高光场面');
  });
});
