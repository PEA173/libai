// @vitest-environment jsdom
/**
 * 「系统代生成的名字必须唯一」这条规则的本体，以及它在两个落点上的边界：
 * 孵化项目名（见 stores/__tests__/projectNaming.test.ts）与孵化转正式作品时的书名。
 *
 * 起因：侧栏里能并排躺着六个「新建孵化项目」，任何确认框都只能靠编号认——
 * 确认框是补救，源头就该分叉。但**用户自己起的名字不许被偷偷改**。
 */
import { describe, it, expect } from 'vitest';
import { uniqueName } from '@/utils/uniqueName';
import { incubationToNovelPayload } from '@/utils/incubationToNovel';
import type { IncubationProject } from '@/types/incubation';

function proj(over: { title?: string; name?: string } = {}) {
  return {
    project_id: 'ip_novel_1',
    project_name: over.name ?? '新建孵化项目',
    blueprint: {
      title: over.title ?? '',
      intro: '', genre: '', one_liner: '', selling_point: '', story_core: '',
      target_reader: '', channel: '', category: '', core_genres: [], key_tags: [],
    },
    stage_contents: {},
    ai_content: {},
  } as unknown as IncubationProject;
}

describe('uniqueName', () => {
  it('不冲突时原样返回；冲突时从 2 开始找空位，并跳过已被占的号', () => {
    expect(uniqueName('新建孵化项目', [])).toBe('新建孵化项目');
    expect(uniqueName('新建孵化项目', ['新建孵化项目'])).toBe('新建孵化项目 2');
    expect(uniqueName('新建孵化项目', ['新建孵化项目', '新建孵化项目 2'])).toBe('新建孵化项目 3');
  });
});

describe('incubationToNovelPayload 的书名', () => {
  it('蓝图书名原样交给后端（撞名是用户的事，不许偷偷加序号）', () => {
    expect(incubationToNovelPayload(proj({ title: '青玉坠' }), ['青玉坠']).title).toBe('青玉坠');
  });

  it('没书名时用项目名，同样原样', () => {
    expect(incubationToNovelPayload(proj({ name: '我的项目' }), ['我的项目']).title).toBe('我的项目');
  });

  it('两个都没有 → 代生成「未命名作品」且必须与已有作品分叉', () => {
    expect(incubationToNovelPayload(proj({ name: '' }), []).title).toBe('未命名作品');
    expect(incubationToNovelPayload(proj({ name: '' }), ['未命名作品']).title).toBe('未命名作品 2');
    expect(
      incubationToNovelPayload(proj({ name: '' }), ['未命名作品', '未命名作品 2']).title,
    ).toBe('未命名作品 3');
  });

  it('不传已有书名时行为不变（旧调用方不会被这条改动打坏）', () => {
    expect(incubationToNovelPayload(proj({ name: '' })).title).toBe('未命名作品');
  });
});
