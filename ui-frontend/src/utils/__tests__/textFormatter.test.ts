import { describe, it, expect } from 'vitest';
import { planKeepFormatCleanupDetailed, smartFormatNovelContent } from '../textFormatter';

describe('smartFormatNovelContent 一键智能排版引擎', () => {
  it('应正确规范化中文标点并清理段首多余空格', () => {
    const raw = '   　　这是第一句话,真的吗?太好了!   \n\n   这是第二段...还有这种事?!';
    const result = smartFormatNovelContent(raw);

    expect(result.paragraphs.length).toBe(2);
    expect(result.paragraphs[0]).toBe('这是第一句话，真的吗？太好了！');
    expect(result.paragraphs[1]).toBe('这是第二段……还有这种事？！');
    expect(result.html).toBe('<p>这是第一句话，真的吗？太好了！</p><p>这是第二段……还有这种事？！</p>');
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

  it('英文句子与代码里的半角标点不误伤，中文引号括号转全角', () => {
    expect(smartFormatNovelContent('Hello, world. This is fine; really: yes!').paragraphs)
      .toEqual(['Hello, world. This is fine; really: yes!']);
    expect(smartFormatNovelContent('函数f(x,y)算完了,走吧!').paragraphs)
      .toEqual(['函数f(x,y)算完了，走吧！']);
    expect(smartFormatNovelContent('他说:"你好,世界!" (真的吗?)').paragraphs)
      .toEqual(['他说：“你好，世界！” （真的吗？）']);
  });

  it('网址不吞紧跟的中文，邮箱与版本号保护', () => {
    const r = smartFormatNovelContent('版本v1.0.71,邮箱a@b.com,网址https://x.com/a?b=1,c=2,后面还有话。');
    expect(r.paragraphs).toEqual(['版本v1.0.71，邮箱a@b.com，网址https://x.com/a?b=1,c=2，后面还有话。']);
  });

  it('标点前后多余空格清掉，强调标点保留个数，比分不误伤', () => {
    expect(smartFormatNovelContent('你好 ， 世界 。 他说 ： “走吧” ！').paragraphs)
      .toEqual(['你好，世界。他说：“走吧”！']);
    expect(smartFormatNovelContent('真的??太好了!!比分3:2,时间12:30。').paragraphs)
      .toEqual(['真的？？太好了！！比分3:2，时间12:30。']);
  });

  it('paragraphs 返回原文不转义，转义只进 html', () => {
    const r = smartFormatNovelContent('a<b且c>d&e,就这样。');
    expect(r.paragraphs).toEqual(['a<b且c>d&e，就这样。']);
    expect(r.html).toBe('<p>a&lt;b且c&gt;d&amp;e，就这样。</p>');
  });

  it('保格式档：含特殊节点的段跳过并计数上报，不静默', () => {
    const atomPara: any = {
      isTextblock: true, textContent: '  带提及的段  ', nodeSize: 10,
      content: { size: 99 }, descendants: () => {},
    };
    const doc: any = {
      childCount: 1, textContent: '', nodeSize: 12,
      descendants: (fn: any) => { fn(atomPara, 0, doc); },
    };
    const plan = planKeepFormatCleanupDetailed(doc);
    expect(plan.ranges).toEqual([]);
    expect(plan.skippedAtomParagraphs).toBe(1);
  });
});
