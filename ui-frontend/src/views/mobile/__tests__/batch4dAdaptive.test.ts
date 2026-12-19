import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
const src = (p: string) => readFileSync(resolve(__dirname, '../../..', p), 'utf8');
describe('批4D 自适应+重复+黑话人话', () => {
  it('技能: 中文名自动编号, 刷新入口合并', () => {
    const t = src('views/ai-tools/SkillManagerPro.tsx');
    expect(t).toContain('autoSkillId');
    expect(t).toContain('编号会自动生成');
    expect(t).not.toContain('英文 id');
    expect(t).not.toContain('复制路径');
    expect((t.match(/刷新技能列表/g) || []).length).toBeGreaterThan(0);
    expect(t).not.toContain('>重新扫描<');
  });
  it('漫剧: 分钟/元输入, 无圣经/token黑话', () => {
    const w = src('views/drama/DramaWorkshop.tsx');
    expect(w).toContain('单集时长（分钟）'); expect(w).toContain('预算记录（元');
    expect(w).not.toContain('预算记录（分');
    const d = src('views/drama/DramaProjectDetail.tsx');
    expect(d).not.toContain('改编圣经'); expect(d).not.toContain('0 token');
  });
  it('检索/学习: 无排序分/置信度数字', () => {
    expect(src('views/ai-tools/ragsearch.tsx')).not.toContain('排序分');
    expect(src('views/ai-tools/LearningEngine.tsx')).not.toContain('置信度');
  });
  it('手机/群聊/浏览器/下载: 黑话与重复入口清除', () => {
    expect(src('views/mobile/MobileCompanionView.tsx')).not.toContain('信令中枢');
    expect(src('components/ai/GroupChatConsensusCard.tsx')).not.toContain('圆桌议题');
    expect(src('components/browser/NovelDeconstructModal.tsx')).not.toContain('深度解构');
    const dl = src('components/downloader/FanqieNovelDetailModal.tsx');
    expect(dl).not.toContain('复制书籍 ID'); expect(dl).not.toContain("key: 'export_txt'");
  });
  it('封面: 复现编号人话+点记录自动锁定', () => {
    const t = src('views/cover/CoverStudio.tsx');
    expect(t).toContain('复现编号'); expect(t).toContain('setLockSeed(true)');
    expect(t).not.toContain('>随机种子<');
  });
});
