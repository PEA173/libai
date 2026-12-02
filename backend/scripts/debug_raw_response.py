"""
直接调用 LongCat API，对比简化 prompt vs 完整 prompt 的 content/reasoning_content。
"""
import asyncio
import httpx
import json
import os

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "config", "model_config.json")
with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    config = json.load(f)

longcat = next(m for m in config["models"] if m["id"] == "meituan-longcat")
API_KEY = longcat["apiKey"]
BASE_URL = longcat["baseUrl"]
MODEL_ID = longcat["modelId"]

# 简化版 prompt (成功版本)
SIMPLE_PROMPT = """你是小说世界观分析引擎。从章节文本中提取实体和关系。

【输出强制要求 - 最重要】
你的响应必须直接以 { 开头,以 } 结尾。输出纯JSON对象。
严禁输出任何分析、解释、思考、前言、markdown标记(如 ```json)或其他非JSON文字。

输出格式(直接以{开头):
{"entities":[{"name":"...","type":"character","aliases":[],"summary":"...","confidence":0.9}],"relationships":[]}"""

# 完整版 prompt (_llm_extract 使用的)
FULL_PROMPT = """你是小说世界观分析引擎。从章节文本中提取实体和关系。

【输出强制要求 - 最重要】
你的响应必须直接以 { 开头,以 } 结尾。输出纯JSON对象。
严禁输出任何分析、解释、思考、前言、markdown标记(如 ```json)或其他非JSON文字。
严禁说"让我分析"或"用户要求"等对话性文字。直接输出JSON。

【实体类型判定规则】
- character（人物）：必须有人的特征（说话/动作/情感/称谓），姓名通常为2-4字中文，首字为姓氏。
- location（地点）：地名通常以"城/谷/山/门/宗/阁/殿/宫/国/州/郡/岛/湖/河/关/营/塔/寺/院/林/海/漠/原/峡/渊/境/界/域/镇/村/寨/池"结尾。末字是这些后缀的【必须】判为 location，禁止判为 character（如"锦城""青云山""天罗宗"）。
- faction（阵营/势力）：组织/门派/势力名，如"青云门""司耀厅""第七大队"。
- artifact（法宝/物品）：法宝/兵器/灵物，如"诛仙剑""乾坤圈"。
- event（事件）：重大事件，如"封神之战""天地大劫"。
- concept（概念/境界）：修炼境界/抽象概念，如"觉境""金丹期"。

【关系判定规则】
- 人际关系（parent_of/child_of/mentor_of/disciple_of/spouse_of/enemy_of/ally_of/killed_by）：source 和 target 【必须都是 character】。地名/门派/物品不得作为人际关系端点。
- 空间关系（located_in/contains/adjacent_to）：至少一方必须是 location 或 faction。
- 关系谓词白名单：parent_of, child_of, mentor_of, disciple_of, spouse_of, enemy_of, ally_of, leader_of, member_of, located_in, owns, killed_by, related_to。

【质量要求】
- 只提取文本中【明确提及】的实体和关系，禁止脑补/猜测。
- 不确定的条目 confidence 给 0.3-0.6（会被自动过滤），确定的给 0.8-0.95。
- 禁止将"只见/但见/怒吼/怎么/没人"等叙事片段/副词当作实体名。
- 禁止将代词/虚词开头（我/你/他/这/那/谁/没/不/就）的词当作实体名。

输出格式（直接以{开头,不要任何其他文字）：
{"entities":[{"name":"...","type":"character|faction|location|artifact|event|concept","aliases":[],"summary":"...","confidence":0.0-1.0}],"relationships":[{"source":"...","target":"...","predicate":"...","label":"...","polarity":"positive|negative|neutral|mixed","weight":1-10,"valid_from_chapter":N,"confidence":0.0-1.0,"evidence":{"quote":"原文","paragraph_index":null}}]}"""

USER_PROMPT = "已知实体：（无）\n已知关系：\n（无）\n当前：第1章\n正文：\n任杰走进锦城，遇到了卫平生。卫平生是司耀厅的教官。\n\n请直接输出JSON,不要任何分析或解释:"


async def test_prompt(label: str, system_prompt: str):
    url = f"{BASE_URL.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
    }
    payload = {
        "model": MODEL_ID,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": USER_PROMPT},
        ],
        "temperature": 0.1,
        "max_tokens": 6000,
    }
    print(f"\n{'='*60}")
    print(f"=== {label} ===")
    print(f"system_prompt 长度: {len(system_prompt)} 字")
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            data = resp.json()
            message = data.get("choices", [{}])[0].get("message", {})
            content = message.get("content", "")
            reasoning = message.get("reasoning_content", "")
            usage = data.get("usage", {})

            print(f"content 长度: {len(content)}")
            print(f"content 前 200 字: >>>{content[:200]}<<<")
            print(f"reasoning_content 长度: {len(reasoning)}")
            print(f"reasoning_content 前 200 字: >>>{reasoning[:200]}<<<")
            print(f"usage: prompt_tokens={usage.get('prompt_tokens')}, completion_tokens={usage.get('completion_tokens')}, reasoning_tokens={usage.get('completion_tokens_details', {}).get('reasoning_tokens')}")
            print(f"finish_reason: {data.get('choices', [{}])[0].get('finish_reason')}")
    except Exception as e:
        print(f"❌ 异常: {type(e).__name__}: {e}")


async def main():
    await test_prompt("简化版 prompt (成功)", SIMPLE_PROMPT)
    await test_prompt("完整版 prompt (_llm_extract)", FULL_PROMPT)


if __name__ == "__main__":
    asyncio.run(main())
