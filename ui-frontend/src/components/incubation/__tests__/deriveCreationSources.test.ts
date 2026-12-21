import { describe, expect, it } from 'vitest';
import { deriveCreationSources } from '../SourceStagePanel';
import type { IncubationProject } from '@/types/incubation';

const proj = (cards: unknown[]): IncubationProject =>
  ({ ai_content: { source_cards: cards } } as unknown as IncubationProject);

describe('deriveCreationSources 创作来源自动判定', () => {
  it('恒为百书熔炼+AI自由发散主路径，不让用户选', () => {
    expect(deriveCreationSources(proj([]))).toEqual(['inspiration_ideation']);
  });
  it('扫榜/拆书素材卡不新增来源工作台', () => {
    expect(deriveCreationSources(proj([{ type: 'ranking' }, { type: 'book_analysis', origin: 'upload' }]))).toEqual(['inspiration_ideation']);
  });
});
