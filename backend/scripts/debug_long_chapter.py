"""
用真实完整章节内容测试 call_llm，诊断长文本下 LongCat 的返回行为。
"""
import asyncio
import sys
import os
import sqlite3

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.paths import DATABASE_PATH
from app.core.llm_helper import call_llm
from app.services.world_incremental_extractor import _parse_llm_json, MAX_CONTEXT_CHARS

NOVEL_ID = "1785351239165"


async def main():
    # 获取第1章完整内容
    conn = sqlite3.connect(str(DATABASE_PATH))
    cur = conn.execute(
        "SELECT chapter_number, title, content FROM chapters WHERE novel_id=? ORDER BY chapter_number LIMIT 1",
        (NOVEL_ID,),
    )
    row = cur.fetchone()
    conn.close()
    ch_no, ch_title, ch_content = row
    text_slice = ch_content[:MAX_CONTEXT_CHARS]
    print(f"章节: 第{ch_no}章 {ch_title}")
    print(f"完整内容长度: {len(ch_content)} 字")
    print(f"切片长度: {len(text_slice)} 字")
    print()

    # 使用与 _llm_extract 完全相同的 prompt
    system_prompt = """你是小说世界观分析引擎。从章节文本中提取实体和关系。

【输出强制要求 - 最重要】
你的响应必须直接以 { 开头,以 } 结尾。输出纯JSON对象。
严禁输出任何分析、解释、思考、前言、markdown标记(如 ```json)或其他非JSON文字。
严禁说"让我分析"或"用户要求"等对话性文字。直接输出JSON。

【实体类型判定规则】
- character（人物）：必须有人的特征（说话/动作/情感/称谓），姓名通常为2-4字中文，首字为姓氏。
- location（地点）：末字为地点后缀(城/谷/山/门/宗等)的必须判为 location,禁止判为 character。
- faction（阵营/势力）：组织/门派/势力名。
- artifact（法宝/物品）：正式命名的法宝/兵器。

【关系判定规则】
- 人际关系：source 和 target 必须都是 character。
- 空间关系：至少一方必须是 location 或 faction。

输出格式(直接以{开头):
{"entities":[{"name":"...","type":"character","aliases":[],"summary":"...","confidence":0.9}],"relationships":[{"source":"...","target":"...","predicate":"...","label":"...","polarity":"neutral","weight":5,"valid_from_chapter":1,"confidence":0.9,"evidence":{"quote":"","paragraph_index":null}}]}"""

    user_prompt = f"已知实体：（无）\n已知关系：\n（无）\n当前：第{ch_no}章\n正文：\n{text_slice}\n\n请直接输出JSON,不要任何分析或解释:"

    print(f"system_prompt 长度: {len(system_prompt)} 字")
    print(f"user_prompt 长度: {len(user_prompt)} 字")
    print(f"总输入长度: {len(system_prompt) + len(user_prompt)} 字")
    print()

    print("=== 调用 call_llm (完整章节内容) ===")
    try:
        result_str = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=6000,
            feature_domain="world_extraction",
            novel_id=NOVEL_ID,
        )
        print(f"返回值长度: {len(result_str)}")
        print(f"返回值前 300 字: >>>{result_str[:300]}<<<")
        print(f"返回值后 200 字: >>>{result_str[-200:]}<<<")
        print()

        data = _parse_llm_json(result_str)
        print(f"_parse_llm_json 结果: entities={len(data.get('entities', []))} relationships={len(data.get('relationships', []))}")
        if not data:
            print("❌ 空数据! 这就是'LLM 返回空数据'的原因")
        else:
            for e in data.get("entities", [])[:5]:
                print(f"  实体: {e.get('name')} ({e.get('type')}) conf={e.get('confidence')}")
    except Exception as e:
        print(f"❌ 异常: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(main())
