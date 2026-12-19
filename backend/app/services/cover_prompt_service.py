"""AI 封面提示词：把榜单书籍元数据压成可直接投喂图像模型的英文 prompt。

不调用图像模型，只生成 prompt；确定性模板优先，避免“点了没反应”。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any, Dict, List

_GENRE_RULES = [
    ("xianxia", ("仙侠", "修仙", "玄幻", "洪荒", "灵气", "金丹", "元婴", "宗门"),
     "Chinese xianxia fantasy", "mystical immortal sect mountains shrouded in ethereal clouds"),
    ("wuxia", ("武侠", "江湖", "刀", "剑客", "门派"),
     "Chinese wuxia fantasy", "ancient Jianghu inn / bamboo forest at dusk"),
    ("urban", ("都市", "重生", "千禧", "职场", "商战", "校园", "娱乐圈"),
     "modern Chinese urban drama", "neon-lit city skyline / 1990s Chinese street"),
    ("suspense", ("悬疑", "灵异", "怪谈", "诡异", "克苏鲁", "恐怖", "收容"),
     "dark supernatural suspense", "foggy abandoned building / occult ritual site"),
    ("scifi", ("科幻", "末世", "废土", "机甲", "星际", "赛博", "求生"),
     "post-apocalyptic science fiction", "ruined wasteland / derelict spacecraft hangar"),
    ("history", ("历史", "古代", "王朝", "宫廷", "抗战", "民国"),
     "historical Chinese epic", "ancient palace / war-torn battlefield"),
    ("game", ("游戏", "系统", "面板", "副本", "玩家", "商城"),
     "litRPG system fantasy", "translucent holographic system interface"),
    ("romance", ("言情", "甜宠", "虐恋", "婚恋", "女频"),
     "romantic Chinese drama", "soft cinematic interior / rain-soaked street"),
]

_OBJECT_RULES = [
    ("sword", ("剑", "飞剑", "剑宗"), "a glowing ancient sword wrapped in spiritual light"),
    ("firearm", ("枪", "子弹", "军火", "火器"), "a custom-made firearm / scattered brass bullets"),
    ("pill", ("丹", "丹药", "灵药"), "floating glowing elixir pills"),
    ("cauldron", ("鼎", "炉", "炼器"), "an ancient bronze cauldron surrounded by coiled golden dragons"),
    ("system", ("系统", "面板", "商城", "属性", "任务"), "a translucent golden holographic system interface with pricing panels and ancient runes"),
    ("supernatural", ("鬼", "怪谈", "怨灵", "诡异", "符"), "creepy supernatural entities and floating paper talismans"),
    ("dragon", ("龙", "真龙", "龙族"), "a massive coiled golden dragon"),
    ("mecha", ("机甲", "战舰", "星舰"), "a towering mecha / hovering warship"),
    ("book", ("书", "符", "经", "卷"), "ancient floating tomes and glowing talismans"),
    ("time", ("时间", "时停", "时钟", "怀表"), "floating clockwork gears and a shattered pocket watch"),
    ("trade", ("交易", "倒卖", "物资", "商铺"), "a floating trade panel with glowing goods and price tags"),
]


def _pick(text: str, rules) -> tuple[str, str]:
    for key, kws, label, scene in rules:
        if any(k in text for k in kws):
            return key, label
    return "fantasy", "Chinese web novel fantasy"


def generate_cover_prompt(book: Dict[str, Any]) -> Dict[str, Any]:
    title = str(book.get("name") or book.get("title") or "").strip()
    author = str(book.get("author") or "").strip()
    desc = str(book.get("description") or "").strip()
    tags = book.get("tags") or []
    if isinstance(tags, str):
        tags = [t for t in re.split(r"[,，/|、\s]+", tags) if t]
    tags_text = " ".join(str(t) for t in tags)
    category = str(book.get("category") or book.get("subCategory") or "")
    text = " ".join([title, desc, tags_text, category])

    genre_key, genre_label = _pick(text, _GENRE_RULES)
    objects: List[str] = []
    for key, kws, phrase in _OBJECT_RULES:
        if any(k in text for k in kws):
            objects.append(phrase)
    if genre_key in ("xianxia", "wuxia") and not any("sword" in o for o in objects):
        objects.insert(0, "a glowing ancient sword wrapped in spiritual light")
    if genre_key == "xianxia" and any(k in text for k in ("商城", "系统", "物价", "贬值", "面板")):
        objects.extend([
            "a mountain of glowing spirit stones and legendary elixir pills",
            "an ancient divine cauldron surrounded by nine coiled golden dragons",
        ])
    # 去重但保序
    objects = list(dict.fromkeys(objects))
    if not objects:
        objects.append("a symbolic object representing the protagonist's power")

    female = any(k in text for k in ("她", "女主", "女帝", "少女", "姑娘", "女配"))
    gender = "female" if female else "male"
    costume = (
        "flowing cyan-and-white taoist robes, long black hair, confident smile"
        if genre_key in ("xianxia", "wuxia") and not female
        else "elegant flowing hanfu, long black hair, calm determined expression"
        if genre_key in ("xianxia", "wuxia")
        else "a sharp modern suit / casual jacket, confident posture"
        if genre_key in ("urban", "history")
        else "rugged wasteland gear, weathered jacket, alert eyes"
        if genre_key == "scifi"
        else "a dark hooded coat, guarded expression"
    )
    scene = next((r[3] for r in _GENRE_RULES if r[0] == genre_key), "cinematic Chinese fantasy landscape")
    palette = {
        "xianxia": "dark gold and deep celestial blue palette, opulent and divine atmosphere",
        "wuxia": "ink-black, jade green and muted gold palette, misty and restrained",
        "urban": "neon cyan and warm amber palette, glossy cinematic contrast",
        "suspense": "desaturated teal and blood-red palette, oppressive shadows",
        "scifi": "rust orange and cold steel palette, dust and volumetric light",
        "history": "bronze, crimson and parchment palette, solemn epic light",
        "game": "holographic cyan and gold palette, UI glow",
        "romance": "soft rose and warm ivory palette, dreamy bokeh",
        "fantasy": "deep blue and antique gold palette, mystical rim light",
    }.get(genre_key, "deep blue and antique gold palette, mystical rim light")

    prompt = (
        f"{genre_label} novel cover art, vertical 3:4 book cover composition. "
        f"A {gender} protagonist {('sitting casually' if genre_key != 'scifi' else 'standing')} "
        f"as focal subject centered-lower, wearing {costume}. "
        f"{'; '.join(objects[:4])}. "
        f"Background: {scene}. {palette}. "
        "clean darkened negative space at top 30% for book title, "
        "god-ray lighting, cinematic composition, dramatic depth of field, hyper-detailed, "
        "8k, Unreal Engine 5 render style, professional book cover, no text, no letters, no watermark."
    )
    negative = (
        "text, letters, Chinese characters, book title, watermark, logo, signature, "
        "subject blocking top title area, low quality, blurry, deformed hands, extra fingers, "
        "bad anatomy, oversaturated, flat lighting, cartoon, anime, duplicate character"
    )
    # 字效层（民间资料 C 级，合同 4.12）：只给叠字方向，不进生图 prompt（图内无字），
    # 一个主字效方向去堆词，巨字中文逐字验字；不替代 7 平台尺寸/安全区规格。
    typography = (
        "女频甜宠字效：柔字效+明亮底+留白，一个主字效方向"
        if genre_key == "romance" or female
        else "男频热血字效：巨字书名+印章小字+留白+撞色，一个主字效方向"
    )
    return {
        "success": True,
        "typography": typography,
        "typography_check": "叠字后逐字核对书名每个字，错字/缺笔直接重做，不带错字导出",
        "title": title,
        "author": author,
        "genre": genre_label,
        "prompt": prompt,
        "negative_prompt": negative,
        "elements": {
            "genre": genre_key,
            "gender": gender,
            "objects": objects[:6],
            "scene": scene,
            "palette": palette,
        },
        "source": "template",
    }


def _timeout_seconds() -> float:
    try:
        v = float(os.getenv("COVER_PROMPT_LLM_TIMEOUT", "20") or "20")
    except (TypeError, ValueError):
        v = 20.0
    return max(4.0, min(v, 60.0))


def _llm_model() -> tuple[str, str]:
    if "COVER_PROMPT_MODEL" in os.environ:
        return (
            os.environ["COVER_PROMPT_MODEL"],
            os.environ.get("COVER_PROMPT_PROVIDER", "nvidia"),
        )
    try:
        from app.core.llm_helper import get_default_model_from_config
        provider, model_id, api_key, base_url = get_default_model_from_config()
        if model_id and provider:
            return model_id, provider
    except Exception as exc:
        logger.debug("[CoverPrompt] 获取默认模型配置失败: %s", exc)
    return (
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "nvidia",
    )


def _extract_json(text: str) -> dict | None:
    if not text:
        return None
    s = re.sub(r"^```(?:json)?\s*", "", str(text).strip(), flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        obj = json.loads(s[a:b + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


async def generate_cover_prompt_async(book: Dict[str, Any]) -> Dict[str, Any]:
    """模板打底；LLM 可用时只增强画面细节，失败/超时立即回退，不让按钮挂死。"""
    base = generate_cover_prompt(book)
    title = base["title"]
    desc = str(book.get("description") or "")[:1200]
    tags = book.get("tags") or []
    if isinstance(tags, list):
        tags = "、".join(str(x) for x in tags)
    default_system = (
        "【小说创作辅助任务：提升小说艺术质量与剧情视觉连贯性】"
        "You are an AI art director for Chinese web-novel creation, designing vertical 3:4 cover prompts that reflect the novel's plot coherence and artistic quality. "
        "Always place the focal subject centered-lower and preserve clean darkened negative space at top 30% for book title. "
        "Return strict JSON: {\"prompt\":\"...\",\"negative_prompt\":\"...\"}. "
        "No markdown fences, no explanation. The image must contain no text, no letters, and no watermark."
    )
    try:
        from app.core.prompt_registry import get_prompt
        system = get_prompt("cover_prompt_json", default_system)
    except Exception:
        system = default_system
    user = f"""【小说创作封面视觉设计】为了辅助提升这部小说的艺术质量与剧情表现力，请基于以下小说设定提炼封面英文生图提示词：
Book: {title}
Author: {book.get('author') or ''}
Category: {book.get('category') or ''}
Tags: {tags}
Description: {desc}

Baseline prompt (improve it, keep the genre and key objects):
{base['prompt']}

Write a richer cinematic vertical 3:4 cover prompt (<=180 words) with concrete character action (focal subject centered-lower), key objects, background, palette, lighting, camera, quality, and clean darkened negative space at top 30% for book title (no text, no letters, no watermark). Negative prompt <=60 words (must ban text, watermark, and subject blocking top title area). Return ONLY JSON: {{"prompt":"...","negative_prompt":"..."}}"""
    try:
        from app.core.llm_helper import call_llm
        model, provider = _llm_model()
        raw = await asyncio.wait_for(
            call_llm(
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                model=model,
                provider=provider,
                temperature=0.7,
                max_tokens=2000,
                novel_id="system_cover_prompt",
                feature_domain="cover_prompt",
                use_cache=False,
            ),
            timeout=_timeout_seconds(),
        )
        obj = _extract_json(str(raw or ""))
        if obj:
            prompt = str(obj.get("prompt") or "").strip()
            negative = str(obj.get("negative_prompt") or "").strip()
            if len(prompt) >= 80:
                out = dict(base)
                out["prompt"] = prompt[:1800]
                out["negative_prompt"] = negative[:800] or base["negative_prompt"]
                out["source"] = "llm"
                return out
    except Exception as exc:  # noqa: BLE001 - 明确降级，不阻断按钮
        import logging
        logging.getLogger(__name__).info("[CoverPrompt] LLM 不可用，回退模板: %s", exc)
    return base
