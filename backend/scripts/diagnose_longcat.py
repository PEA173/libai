"""
诊断 LongCat API 400 Bad Request 根因。
打印完整的请求/响应信息。
"""
import asyncio
import httpx
import json
import sys
import os

# 加载 model_config.json
CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "config", "model_config.json")
with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    config = json.load(f)

longcat_model = next((m for m in config["models"] if m["id"] == "meituan-longcat"), None)
if not longcat_model:
    print("❌ 未找到 meituan-longcat 模型配置")
    sys.exit(1)

API_KEY = longcat_model["apiKey"]
BASE_URL = longcat_model["baseUrl"]
MODEL_ID = longcat_model["modelId"]

print(f"=== LongCat API 诊断 ===")
print(f"Base URL: {BASE_URL}")
print(f"Model ID: {MODEL_ID}")
print(f"API Key: {API_KEY[:10]}...{API_KEY[-4:]}")
print()

# 测试 1: 简单请求
async def test_simple():
    url = f"{BASE_URL.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
    }
    payload = {
        "model": MODEL_ID,
        "messages": [
            {"role": "system", "content": "直接输出JSON对象"},
            {"role": "user", "content": '输出: {"test": true}'},
        ],
        "temperature": 0.1,
        "max_tokens": 100,
    }
    print(f"=== 测试1: 简单请求 ===")
    print(f"URL: {url}")
    print(f"Payload model: {payload['model']}")
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            print(f"Status: {resp.status_code}")
            print(f"Response Headers: {dict(resp.headers)}")
            resp_text = resp.text
            print(f"Response Body (前2000字): {resp_text[:2000]}")
            if resp.status_code == 200:
                data = resp.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                print(f"\n✅ 成功! 内容: {content[:200]}")
                return True
            else:
                print(f"\n❌ 失败! Status={resp.status_code}")
                return False
    except Exception as e:
        print(f"❌ 异常: {type(e).__name__}: {e}")
        return False

# 测试 2: 模拟世界观提取请求 (max_tokens=6000)
async def test_world_extraction():
    url = f"{BASE_URL.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
    }
    system_prompt = "你是小说世界观分析引擎。直接输出JSON。"
    user_prompt = "已知实体：（无）\n当前：第1章\n正文：\n张三走进锦城。\n\n请直接输出JSON:"
    payload = {
        "model": MODEL_ID,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 6000,
    }
    print(f"\n=== 测试2: 世界观提取请求 (max_tokens=6000) ===")
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            print(f"Status: {resp.status_code}")
            resp_text = resp.text
            print(f"Response Body (前2000字): {resp_text[:2000]}")
            if resp.status_code == 200:
                data = resp.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                print(f"\n✅ 成功! 内容: {content[:300]}")
                return True
            else:
                print(f"\n❌ 失败! Status={resp.status_code}")
                return False
    except Exception as e:
        print(f"❌ 异常: {type(e).__name__}: {e}")
        return False

# 测试 3: 检查可用模型列表 (如果 API 支持)
async def test_list_models():
    url = f"{BASE_URL.rstrip('/')}/models"
    headers = {
        "Authorization": f"Bearer {API_KEY}",
    }
    print(f"\n=== 测试3: 查询可用模型列表 ===")
    print(f"URL: {url}")
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, headers=headers)
            print(f"Status: {resp.status_code}")
            print(f"Response Body (前2000字): {resp.text[:2000]}")
    except Exception as e:
        print(f"❌ 异常: {type(e).__name__}: {e}")

# 测试 4: 不同模型名变体
async def test_model_variants():
    """测试不同的模型名变体，找出正确的模型名"""
    url = f"{BASE_URL.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
    }
    variants = ["LongCat-2.0", "longcat-2.0", "longcat-chat", "LongCat-Flash", "LongCat-2.0-Flash"]
    print(f"\n=== 测试4: 模型名变体 ===")
    for variant in variants:
        payload = {
            "model": variant,
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 10,
        }
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                status = resp.status_code
                body = resp.text[:300]
                if status == 200:
                    print(f"  ✅ '{variant}' -> 200 OK")
                else:
                    print(f"  ❌ '{variant}' -> {status}: {body[:150]}")
        except Exception as e:
            print(f"  ❌ '{variant}' -> 异常: {e}")


async def main():
    await test_simple()
    await test_world_extraction()
    await test_list_models()
    await test_model_variants()


if __name__ == "__main__":
    asyncio.run(main())
