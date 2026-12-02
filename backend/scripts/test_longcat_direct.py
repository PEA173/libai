"""
直接测试 LongCat API,查看实际返回结构,诊断"空数据"根因。
用法: python -m scripts.test_longcat_direct
"""
import os
import json
import httpx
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

api_key = os.environ.get("LONGCAT_API_KEY", "")
print(f"LongCat key: {api_key[:8]}... len={len(api_key)}")

url = "https://api.longcat.chat/openai/chat/completions"
headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}

# 测试1:简单 JSON 提取
payload = {
    "model": "LongCat-2.0",
    "messages": [
        {"role": "system", "content": "你是实体提取器。只输出JSON,不要任何其他文字。"},
        {"role": "user", "content": '从以下文本提取人物,输出JSON格式:\n林逸是青云门弟子,师父是玄明真人。师妹苏婉儿手持碧水剑。\n输出:{"entities":[{"name":"林逸","type":"character"},{"name":"玄明真人","type":"character"},{"name":"苏婉儿","type":"character"}]}'},
    ],
    "temperature": 0.1,
    "max_tokens": 500,
}

print("\n=== 测试1:简单JSON提取 ===")
try:
    resp = httpx.post(url, headers=headers, json=payload, timeout=30)
    print(f"Status: {resp.status_code}")
    data = resp.json()
    print(f"Response top keys: {list(data.keys())}")

    if "choices" in data:
        msg = data["choices"][0].get("message", {})
        print(f"Message keys: {list(msg.keys())}")
        content = msg.get("content", "")
        print(f"Content length: {len(content)}")
        print(f"Content: {repr(content[:500])}")
        if not content:
            rc = msg.get("reasoning_content", "")
            print(f"reasoning_content: {repr(rc[:300])}")
            print(f"Full message: {json.dumps(msg, ensure_ascii=False)[:500]}")
    elif "error" in data:
        print(f"Error: {json.dumps(data['error'], ensure_ascii=False)}")
    else:
        print(f"Full response: {json.dumps(data, ensure_ascii=False)[:800]}")
except Exception as e:
    print(f"请求失败: {e}")

# 测试2:与 world_incremental_extractor 相同的复杂 prompt
print("\n=== 测试2:复杂世界观提取prompt ===")
system_prompt = """你是小说世界观分析引擎。从章节文本中提取实体和关系。严格输出JSON。

【实体类型判定规则】
- person（人物）：必须有人的特征,姓名通常为2-4字中文。
- location（地点）：地名通常以"城/谷/山/门/宗"结尾。
- faction（阵营）：组织/门派/势力名。

【关系判定规则】
- 人际关系：source 和 target 必须都是 person。
- 空间关系：至少一方必须是 location 或 faction。

输出格式（纯JSON）：
{"entities":[{"name":"...","type":"character","aliases":[],"summary":"...","confidence":0.9}],"relationships":[{"source":"...","target":"...","predicate":"...","label":"...","polarity":"neutral","weight":5,"valid_from_chapter":1,"confidence":0.9,"evidence":{"quote":"","paragraph_index":null}}]}"""

user_prompt = """已知实体：（无）
当前：第1章
正文：
林逸站在青云山脚下，望着云雾缭绕的山峰。他是青云门的弟子，师父玄明真人教导他修炼十年。
"师兄，你终于来了。"师妹苏婉儿手持碧水剑，笑靥如花。
两人沿着石阶而上，穿过天罗宗的地界。天罗宗与青云门世代为仇。"""

payload2 = {
    "model": "LongCat-2.0",
    "messages": [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ],
    "temperature": 0.1,
    "max_tokens": 2000,
}

try:
    resp = httpx.post(url, headers=headers, json=payload2, timeout=60)
    print(f"Status: {resp.status_code}")
    data = resp.json()

    if "choices" in data:
        msg = data["choices"][0].get("message", {})
        content = msg.get("content", "")
        print(f"Content length: {len(content)}")
        print(f"Content (raw): {repr(content[:500])}")
        if not content:
            print(f"Message keys: {list(msg.keys())}")
            rc = msg.get("reasoning_content", "")
            print(f"reasoning_content: {repr(rc[:500])}")
    elif "error" in data:
        print(f"Error: {json.dumps(data['error'], ensure_ascii=False)}")
    else:
        print(f"Full response: {json.dumps(data, ensure_ascii=False)[:800]}")
except Exception as e:
    print(f"请求失败: {e}")
