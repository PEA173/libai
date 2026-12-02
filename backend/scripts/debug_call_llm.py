"""
直接调用 call_llm 测试原始返回值，诊断为何 _llm_extract 收到空数据。
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.llm_helper import call_llm, validate_and_resolve_model, DEFAULT_MODEL

NOVEL_ID = "1785351239165"

async def main():
    print(f"DEFAULT_MODEL = {DEFAULT_MODEL}")
    print()

    # 1. 测试 validate_and_resolve_model
    print("=== validate_and_resolve_model 测试 ===")
    try:
        result = validate_and_resolve_model(
            model_id=DEFAULT_MODEL,
            provider="deepseek",
            feature_domain="world_extraction",
        )
        print(f"解析结果: provider={result[0]}, model={result[1]}, key={result[2][:10]}..., url={result[3]}, config_id={result[4]}")
    except Exception as e:
        print(f"❌ 解析失败: {e}")
    print()

    # 2. 直接调用 call_llm（与 _llm_extract 相同的参数）
    print("=== call_llm 测试 (与 _llm_extract 相同参数) ===")
    system_prompt = """你是小说世界观分析引擎。从章节文本中提取实体和关系。

【输出强制要求 - 最重要】
你的响应必须直接以 { 开头,以 } 结尾。输出纯JSON对象。
严禁输出任何分析、解释、思考、前言、markdown标记(如 ```json)或其他非JSON文字。

输出格式（直接以{开头,不要任何其他文字）：
{"entities":[{"name":"...","type":"character","aliases":[],"summary":"...","confidence":0.9}],"relationships":[{"source":"...","target":"...","predicate":"...","label":"...","polarity":"neutral","weight":5,"valid_from_chapter":1,"confidence":0.9,"evidence":{"quote":"","paragraph_index":null}}]}"""

    user_prompt = "已知实体：（无）\n当前：第1章\n正文：\n任杰走进锦城，遇到了卫平生。\n\n请直接输出JSON,不要任何分析或解释:"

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
        print(f"call_llm 返回值长度: {len(result_str)}")
        print(f"call_llm 返回值前 500 字: {result_str[:500]}")
        print(f"call_llm 返回值后 200 字: {result_str[-200:]}")
        print()

        # 尝试解析
        from app.services.world_incremental_extractor import _parse_llm_json
        data = _parse_llm_json(result_str)
        print(f"_parse_llm_json 解析结果: {data}")
        print(f"entities 数量: {len(data.get('entities', []))}")
        print(f"relationships 数量: {len(data.get('relationships', []))}")
    except Exception as e:
        print(f"❌ call_llm 异常: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(main())
