import { describe, it, expect } from 'vitest';
import { smartFormatNovelContent } from '../textFormatter';

describe('smartFormatNovelContent 一键智能排版引擎', () => {
  it('应正确规范化中文标点并清理段首多余空格', () => {
    const raw = '   　　这是第一句话,真的吗?太好了!   \n\n   这是第二段...还有这种事?!';
    const result = smartFormatNovelContent(raw);

    expect(result.paragraphs.length).toBe(2);
    expect(result.paragraphs[0]).toBe('这是第一句话，真的吗？太好了！');
    expect(result.paragraphs[1]).toBe('这是第二段……还有这种事！？');
    expect(result.html).toBe('<p>这是第一句话，真的吗？太好了！</p><p>这是第二段……还有这种事！？</p>');
  });

  it('应严格保护小数、千分位、时间与网址，不发生误伤替换', () => {
    const raw = (
      '萧炎算了一下,圆周率是 3.14159,胜率大概是 99.8%。\n' +
      '他拿出 1,000,000 金币,约定在明天 12:30 在山顶碰面。\n' +
      '详情请见网址 https://novel.lzh.com/chapter:123 查阅。'
    );

    const result = smartFormatNovelContent(raw);
    expect(result.paragraphs.length).toBe(3);

    // 验证小数与百分比保护
    expect(result.paragraphs[0]).toContain('3.14159');
    expect(result.paragraphs[0]).toContain('99.8%');
    expect(result.paragraphs[0]).toContain('萧炎算了一下，');

    // 验证千分位与时间保护
    expect(result.paragraphs[1]).toContain('1,000,000');
    expect(result.paragraphs[1]).toContain('12:30');
    expect(result.paragraphs[1]).toContain('金币，约定在明天');

    // 验证 URL 保护
    expect(result.paragraphs[2]).toContain('https://novel.lzh.com/chapter:123');
  });

  it('处理空字符串与纯空白文本应安全返回空', () => {
    expect(smartFormatNovelContent('')).toEqual({ paragraphs: [], html: '' });
    expect(smartFormatNovelContent('   \n\n\t  ')).toEqual({ paragraphs: [], html: '' });
  });
});
