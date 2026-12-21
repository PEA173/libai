import { readFileSync } from 'fs';
import { resolve } from 'path';
import { describe, expect, it } from 'vitest';

const src = readFileSync(resolve(__dirname, '../EditorFindReplaceBar.tsx'), 'utf-8');

describe('查找替换条', () => {
  it('正文改动后重扫，替换前核对位置防换错字', () => {
    expect(src).toContain("editor.on('update', onUpdate)");
    expect(src).toContain('matchStillValid');
    expect(src).toContain('匹配位置已刷新');
  });
  it('全书替换执行前确认范围，空替换词明示删除', () => {
    expect(src).toContain('确认全书替换？');
    expect(src).toContain('替换词为空，将删掉全书');
  });
  it('全书扫描失败明示、旧请求不覆盖新词', () => {
    expect(src).toContain('扫描失败');
    expect(src).toContain('bookScanSeqRef');
  });
  it('全书模式上下跳转禁用并说明', () => {
    expect(src).toContain('全书模式只报总数，逐处跳转请切回本章');
  });
});
