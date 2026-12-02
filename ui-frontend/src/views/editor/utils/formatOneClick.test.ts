import { describe, it, expect } from 'vitest';
import { formatOneClick } from './formatOneClick';

describe('formatOneClick P0-004', () => {
  it('compresses 3+ blank lines to 2', () => {
    expect(formatOneClick('a\n\n\n\nb').formatted).toBe('a\n\nb');
  });
  it('trims trailing spaces', () => {
    expect(formatOneClick('hello   \nworld  ').formatted).toBe('hello\nworld');
  });
  it('empty returns empty', () => {
    expect(formatOneClick('').formatted).toBe('');
  });
  it('removes fullwidth space', () => {
    expect(formatOneClick('a\u3000b').formatted).toBe('ab');
  });
  it('normal text unchanged', () => {
    expect(formatOneClick('第一章\n\n正文').formatted).toBe('第一章\n\n正文');
  });
  it('reports changes', () => {
    const r = formatOneClick('a\n\n\nb');
    expect(r.changes).toBeGreaterThan(0);
  });
});
