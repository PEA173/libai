"""P0 纠偏：空正文不再阻断 AI 成文 / 抽卡"""
import asyncio
import sys
sys.path.insert(0, ".")

from app.api.ai import _build_write_context


async def main():
    # 测试1: 空白章节（第5章）
    ctx = await _build_write_context({
        "novel_id": "1",
        "chapter_id": "ch_empty",
        "chapter_number": 5,
        "title": "第五章",
        "existing_text": "",
    })
    assert ctx is not None, "空正文应仍能构建 Context"
    print(f"PASS: 空白章节 Context 构建成功 (novel_title={ctx.get('novel_title', '')!r})")

    # 测试2: 新作品第一章
    ctx2 = await _build_write_context({
        "novel_id": "1",
        "chapter_id": "ch1",
        "chapter_number": 1,
        "title": "第一章",
        "existing_text": "",
    })
    assert ctx2 is not None
    print(f"PASS: 新作品第一章 Context 构建成功")

    # 测试3: 有正文的章节（正常续写）
    ctx3 = await _build_write_context({
        "novel_id": "1",
        "chapter_id": "ch2",
        "chapter_number": 2,
        "title": "第二章",
        "existing_text": "从前有座山，山里有座庙。",
    })
    assert ctx3 is not None
    assert ctx3.get("existing_text", "") == "从前有座山，山里有座庙。"
    print(f"PASS: 有正文章节 Context 构建成功（续写模式）")

    print("\n[P0纠偏验证] 全部通过：空正文不再阻断 AI 成文/抽卡")


if __name__ == "__main__":
    asyncio.run(main())
