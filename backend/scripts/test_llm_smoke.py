"""
LLM 烟囱测试:逐一尝试可用的 LLM provider,找到能正常返回 JSON 提取结果的模型。
用法: python -m scripts.test_llm_smoke
"""
import asyncio
import os
import sys
import json
from pathlib import Path

backend_root = Path(__file__).resolve().parent.parent
os.chdir(backend_root)

# 手动加载 .env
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

for key in ["DEEPSEEK_API_KEY", "MIMO_API_KEY", "OPENROUTER_API_KEY", "GOOGLE_API_KEY", "NVIDIA_API_KEY", "LONGCAT_API_KEY"]:
    val = os.environ.get(key, "")
    print(f"{key}: {'✅ loaded' if val else '❌ missing'} ({val[:12]}... len={len(val)})")

from app.core.llm_helper import call_llm

SYSTEM_PROMPT = """你是小说世界观分析引擎。从章节文本中提取实体和关系。严格输出JSON。
{"entities":[{"name":"...","type":"character|faction|location|artifact","aliases":[],"summary":"...","confidence":0.9}],"relationships":[{"source":"...","target":"...","predicate":"...","label":"...","polarity":"neutral","weight":5,"valid_from_chapter":1,"confidence":0.9,"evidence":{"quote":"","paragraph_index":null}}]}"""

USER_PROMPT = """已知实体：（无）
当前：第1章
正文：
林逸站在青云山脚下，望着云雾缭绕的山峰。他是青云门的弟子，师父玄明真人教导他修炼十年。
"师兄，你终于来了。"师妹苏婉儿手持碧水剑，笑靥如花。
两人沿着石阶而上，穿过天罗宗的地界。天罗宗与青云门世代为仇。"""

# 候选模型列表: (model_id, provider, model_name, base_url, api_key_env)
CANDIDATES = [
    ("mimo", "mimo", "mimo-v2.5-pro", "https://token-plan-cn.xiaomimimo.com/v1", "MIMO_API_KEY"),
    ("deepseek-chat", "deepseek", "deepseek-chat", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"),
    ("openrouter-deepseek", "openrouter", "deepseek/deepseek-chat", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    ("openrouter-free", "openrouter", "deepseek/deepseek-r1:free", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    ("gemini-flash", "google", "gemini-2.0-flash", "https://generativelanguage.googleapis.com/v1beta/openai", "GOOGLE_API_KEY"),
]


async def try_model(model_id, provider, model_name, base_url, api_key_env):
    api_key = os.environ.get(api_key_env, "")
    if not api_key:
        print(f"  ⏭️  {model_id}: 跳过(无 API key)")
        return False

    print(f"\n=== 尝试 {model_id} ({provider}/{model_name}) ===")
    try:
        result = await call_llm(
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": USER_PROMPT},
            ],
            temperature=0.1,
            max_tokens=2000,
            model=model_id,
            provider=provider,
            api_key=api_key,
            base_url=base_url,
        )
        print(f"  返回长度: {len(result)} 字符")
        if not result.strip():
            print(f"  ⚠️ 返回空字符串")
            return False

        # 尝试解析 JSON
        text = result.strip()
        if text.startswith("```"):
            lines = [l for l in text.split("\n") if not l.strip().startswith("```")]
            text = "\n".join(lines)
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            start, end = text.find("{"), text.rfind("}")
            if start >= 0 and end > start:
                try:
                    data = json.loads(text[start:end + 1])
                except json.JSONDecodeError:
                    data = {}
            else:
                data = {}

        entities = data.get("entities", [])
        relationships = data.get("relationships", [])
        print(f"  ✅ 提取成功: {len(entities)} 实体, {len(relationships)} 关系")
        for e in entities[:3]:
            print(f"     - {e.get('name')} ({e.get('type')})")
        for r in relationships[:3]:
            print(f"     - {r.get('source')} --{r.get('predicate')}--> {r.get('target')}")

        if entities:
            print(f"\n🎉🎉🎉 找到可用模型: {model_id} ({provider})")
            return True
        else:
            print(f"  ⚠️ 模型返回空数据(无实体)")
            return False
    except Exception as e:
        err_msg = str(e)[:150]
        print(f"  ❌ 调用失败: {err_msg}")
        return False


async def main():
    print("\n" + "=" * 60)
    print("LLM 多模型烟囱测试 - 寻找可用的世界观数据提取模型")
    print("=" * 60)

    for model_id, provider, model_name, base_url, api_key_env in CANDIDATES:
        ok = await try_model(model_id, provider, model_name, base_url, api_key_env)
        if ok:
            print(f"\n{'=' * 60}")
            print(f"✅ 推荐使用: {model_id} (provider={provider})")
            print(f"{'=' * 60}")
            return

    print(f"\n{'=' * 60}")
    print("❌ 所有候选模型均不可用，需检查 API keys 或网络连接")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    asyncio.run(main())
