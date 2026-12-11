async def test_calculate_ratio(args: dict) -> dict:
    """
    计算中文字符与英文字符的比例。
    args: {"text": "输入文本"}
    返回: {"ratio": float, "chinese_count": int, "english_count": int}
    """
    text = args.get("text", "")
    chinese_count = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
    english_count = sum(1 for c in text if c.isascii() and c.isalpha())
    total = chinese_count + english_count
    ratio = chinese_count / total if total > 0 else 0.0
    return {"ratio": round(ratio, 4), "chinese_count": chinese_count, "english_count": english_count}