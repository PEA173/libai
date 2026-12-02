"""
用真实章节内容直接调用 LLM 世界观提取,验证能否产出实体+关系。
用法: python -m scripts.test_real_chapter_llm
"""
import asyncio
import os
import json
import logging
from pathlib import Path

backend_root = Path(__file__).resolve().parent.parent
os.chdir(backend_root)

# 加载 .env
env_path = backend_root / ".env"
if env_path.exists():
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip()
        if k and k not in os.environ:
            os.environ[k] = v

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

import sqlite3
from app.core.paths import DATABASE_PATH
from app.core.llm_helper import call_llm

NOVEL_ID = "1785351239165"


async def main():
    print("=" * 60)
    print("真实章节 LLM 提取测试")
    print(f"数据库: {DATABASE_PATH}")
    print("=" * 60)

    # 1. 加载第一章内容
    conn = sqlite3.connect(str(DATABASE_PATH), timeout=10)
    cur = conn.cursor()
    cur.execute(
        "SELECT id, chapter_number, title, content FROM chapters WHERE novel_id = ? ORDER BY chapter_number LIMIT 1",
        (NOVEL_ID,),
    )
    row = cur.fetchone()
    if not row:
        print("❌ 没有找到章节")
        return
    ch_id, ch_no, ch_title, content = row
    conn.close()

    print(f"章节: 第{ch_no}章 {ch_title}")
    print(f"内容长度: {len(content)} 字符")
    print(f"前100字: {content[:100]}")

    # 2. 截取前 3000 字 (避免 prompt 过长)
    text_slice = content[:3000]
    print(f"截取长度: {len(text_slice)} 字符")

    # 3. 构造与 world_incremental_extractor 相同的 prompt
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

    print(f"\n=== 调用 LongCat (meituan-longcat) ===")
    print(f"System prompt 长度: {len(system_prompt)}")
    print(f"User prompt 长度: {len(user_prompt)}")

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

        print(f"\n返回长度: {len(result_str)} 字符")
        if not result_str.strip():
            print("❌ 返回空字符串!")
            return

        print(f"前200字: {result_str[:200]}")

        # 解析 JSON
        text = result_str.strip()
        if text.startswith("```"):
            lines = [l for l in text.split("\n") if not l.strip().startswith("```")]
            text = "\n".join(lines)
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            start, end = text.find("{"), text.rfind("}")
            if start >= 0 and end > start:
                data = json.loads(text[start:end + 1])
            else:
                data = {}

        entities = data.get("entities", [])
        relationships = data.get("relationships", [])
        print(f"\n✅ 提取结果: {len(entities)} 实体, {len(relationships)} 关系")

        for e in entities[:8]:
            print(f"  实体: {e.get('name')} ({e.get('type')}) - {e.get('summary', e.get('description', ''))[:40]}")
        for r in relationships[:8]:
            print(f"  关系: {r.get('source')} --{r.get('predicate', r.get('relation', '?'))}--> {r.get('target')}")

        if entities and relationships:
            print(f"\n🎉🎉🎉 LLM 成功产出实体+关系! 可以全量重提。")
        elif entities:
            print(f"\n⚠️ 有实体但无关系,可能需要调整 prompt。")
        else:
            print(f"\n❌ 无实体无关系,LLM 返回空数据。")

    except Exception as e:
        print(f"\n❌ 调用失败: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(main())
