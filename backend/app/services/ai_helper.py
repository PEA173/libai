"""
AI 辅助服务层
- 实体与关系智能提取（角色、关系、世界观节点）
- ProseForge 多 Agent 质控审读（毒点、逻辑、文笔）
"""

import json
import logging
import difflib
from typing import Dict, Any, List

import httpx

from app.core.json_repair import safe_parse_json
from app.core.llm_helper import call_llm
from app.core.prompt_registry import get_prompt


def parse_llm_exception(e: Exception, provider: str = "") -> str:
    """
    深度解析 LLM 调用异常，精细区分余额不足、密钥无效、本地未启动或显存溢出。
    provider: 模型提供商（如 ollama/nvidia/google/deepseek），用于区分本地和云端连接错误。
    """
    exc_str = str(e).lower()
    is_local = provider in ("ollama", "local", "")

    # 1. HTTP 状态码异常
    if isinstance(e, httpx.HTTPStatusError):
        status_code = e.response.status_code
        # 尝试从响应体中提取服务商返回的具体错误信息
        provider_err_detail = ""
        try:
            err_data = json.loads(e.response.text)
            if isinstance(err_data, dict):
                provider_err_detail = err_data.get("error", {}).get("message", "") if isinstance(err_data.get("error"), dict) else str(err_data.get("error", ""))
                err_code = err_data.get("error", {}).get("code", "") if isinstance(err_data.get("error"), dict) else ""
                err_msg = provider_err_detail.lower()
                if any(k in err_msg for k in ("balance", "insufficient", "quota")) or err_code == "insufficient_balance":
                    return "服务商账户余额不足（或欠费），请前往官方后台充值后再试。"
                if "invalid api key" in err_msg or "unauthorized" in err_msg:
                    return "API Key 校验失败：密钥无效或已失效，请检查参数配置。"
                if "model" in err_msg and "not found" in err_msg:
                    return "模型加载失败：服务商端未找到该模型，请核对模型 ID。"
                if "high demand" in err_msg or "unavailable" in err_msg:
                    return f"服务商模型暂时不可用 (HTTP {status_code})：{provider_err_detail[:150]}"
        except Exception as exc:
            logger.debug("[ai_helper] Suppressed: %s", exc)
        if status_code == 401:
            return "API Key 验证失败：未授权 (401)，请核对您的密钥。"
        if status_code == 402:
            return "API 账户欠费或余额不足 (402)，请前往官方后台充值。"
        if status_code == 404:
            return "接口终点不存在 (404)，请检查 Base URL 是否有多余斜杠或路径错误。"
        if status_code == 429:
            return "请求过于频繁 (429)：已被服务商限频，请稍后再试或降低并发。"
        if status_code >= 500:
            detail = f"：{provider_err_detail[:150]}" if provider_err_detail else ""
            return f"服务商服务器异常 (HTTP {status_code}){detail}，请稍后重试。"
        # 其他 HTTP 错误码，附上服务商返回的原始信息
        detail = f"：{provider_err_detail[:150]}" if provider_err_detail else ""
        return f"请求失败 (HTTP {status_code}){detail}"

    # 2. 网络 / Socket 异常 — 区分本地和云端
    if "connection refused" in exc_str or "connection rejected" in exc_str:
        if is_local:
            return "本地自托管引擎未启动：请确认 Ollama 服务已开启，且 11434 端口未被占用。"
        return "连接被拒绝：服务商拒绝了连接请求，请检查网络或代理设置。"
    if "connect" in exc_str or "getaddrinfo" in exc_str or "name resolution" in exc_str:
        if is_local:
            return "本地自托管引擎未启动：请确认 Ollama 服务已开启，且 11434 端口未被占用。"
        # 云端连接失败：可能是 DNS 解析失败、网络不通、需要代理等
        if "getaddrinfo" in exc_str or "name resolution" in exc_str or "nodename" in exc_str:
            return "域名解析失败：无法解析服务商 API 地址，请检查网络连接或 DNS/代理设置。"
        if "timed out" in exc_str or "timeout" in exc_str:
            return "网络连接超时：无法连接到服务商 API，请检查网络代理设置。"
        return "网络连接失败：无法连接到服务商 API 服务器，请检查网络连接或代理设置。"
    if "timeout" in exc_str or "timed out" in exc_str:
        return "网络连接超时：请求大模型响应超时，请检查网络代理，或改用更轻量的模型。"
    if "exit status 1" in exc_str or "terminated" in exc_str:
        return "本地推理引擎崩溃：通常原因为显存 (VRAM) 不足导致 OOM，请尝试卸载其他模型或使用低量化版。"

    # 3. 响应解析异常 — KeyError/ValueError 等
    if isinstance(e, KeyError):
        return f"API 响应格式异常：缺少必要字段 '{e}'，服务商返回结构可能不兼容。"
    if isinstance(e, ValueError) and "choices" in exc_str:
        return "API 响应格式异常：缺少 choices 字段，请检查 Base URL 是否正确。"

    return f"连接失败：{str(e)[:200]}"

logger = logging.getLogger(__name__)

SAFETY_THRESHOLD = 6000


def chunk_text(text: str, max_chars: int = SAFETY_THRESHOLD) -> List[str]:
    """将超长文本按段落切分为多个安全分片，防止单次推理挤爆显存。"""
    paragraphs = text.split("\n")
    chunks: List[str] = []
    current_chunk: List[str] = []
    current_length = 0

    for p in paragraphs:
        p_len = len(p)
        if p_len > max_chars:
            if current_chunk:
                chunks.append("\n".join(current_chunk))
                current_chunk = []
                current_length = 0
            chunks.append(p[:max_chars])
            continue
        if current_length + p_len > max_chars:
            chunks.append("\n".join(current_chunk))
            current_chunk = [p]
            current_length = p_len
        else:
            current_chunk.append(p)
            current_length += p_len + 1

    if current_chunk:
        chunks.append("\n".join(current_chunk))
    return chunks


class AIService:

    @classmethod
    async def extract_entities_from_chapter(cls, chapter_content: str) -> Dict[str, Any]:
        """从章节中提取角色、关系与地理节点（输出严格 JSON）"""
        system_prompt = (
            get_prompt("ai_helper_system", "你是一个精通网络文学解构的 AI 助手。请从用户给出的章节正文中，抽取出出现的人物、"
            "他们之间的关系、以及出现的地理位置（势力、地图节点）。"
            "你必须严格以下列 JSON 格式输出，不要包含任何 markdown 标记、解释或额外文字：\n"
            "{\n"
            '  "characters": [{"name": "名字", "faction": "阵营/势力", "identity": "身份标签", '
            '"importance": "main/supporting/extra", "description": "简短描述"}],\n'
            '  "relationships": [{"source": "源角色名", "target": "目标角色名", '
            '"relation_type": "关系类型(如师徒/宿敌)", "affinity_score": 亲密度(-100到100), '
            '"description": "关系备注"}],\n'
            '  "worldview_nodes": [{"name": "地点名称", "node_type": "宗门/禁地/国家/城市等", '
            '"parent_name": "父级地点(没有可空)", "description": "特色备注"}]\n'
            "}")
        )

        prompt = f"请解析以下网文章节内容，提取实体及关系：\n\n{chapter_content}"

        raw_response = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=4096,
        )

        cleaned_json = raw_response.replace("```json", "").replace("```", "").strip()
        parsed = safe_parse_json(cleaned_json)
        if parsed is not None:
            return parsed
        logger.warning("JSON 解析失败")
        return {"characters": [], "relationships": [], "worldview_nodes": []}

    @classmethod
    async def proseforge_review_chapter(cls, chapter_title: str, chapter_content: str) -> Dict[str, Any]:
        """多 Agent 质控审读（逻辑官、文风官、避雷官三重审读）"""

        user_content = f"章节标题: {chapter_title}\n正文:\n{chapter_content}"

        # 1. 避雷官：毒点与敏感红线扫描
        poisons_prompt = (
            get_prompt("poisons", "作为【读者避雷官】，你的职责是扫描网文中的读者毒点、憋屈情节、"
            "严重降智行为、主角人设崩溃或违背市场爽点规律的地方。请严格按照以下 JSON 格式输出：\n"
            '[{"issue": "具体毒点表现", "level": "severity_level(warning/critical)", '
            '"suggestion": "修改建议"}]'
)        )
        poisons_raw = await call_llm(
            messages=[
                {"role": "system", "content": poisons_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.3,
            max_tokens=2048,
        )

        # 2. 逻辑审计官：时间线、逻辑漏洞与前后矛盾审计
        logic_prompt = (
            get_prompt("logic", "作为【逻辑审计官】，你的职责是找出本章中逻辑无法闭环、伏笔断链、"
            "战斗力崩溃、时间线混乱或人物动机极其不合理的地方。请严格按照以下 JSON 格式输出：\n"
            '[{"hole": "逻辑矛盾描述", "location": "出处或涉及人物", '
            '"suggestion": "闭环修改方案"}]'
)        )
        logic_raw = await call_llm(
            messages=[
                {"role": "system", "content": logic_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.1,
            max_tokens=2048,
        )

        # 3. 文笔修辞官：节奏、流畅度与叙事冗余分析
        style_prompt = (
            get_prompt("style", "作为【文笔修辞官】，请分析这一章的节奏是紧凑还是拖沓，词汇运用是否合理，"
            "是否有过多废话/注水，并给出文笔优化的具体方向。请严格以 JSON 格式输出：\n"
            '{"style_rating": "分数(1-10)", "positives": ["优点"], '
            '"negatives": ["缺点或废话注水点"], "suggestions": ["文笔修饰建议"]}'
)        )
        style_raw = await call_llm(
            messages=[
                {"role": "system", "content": style_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.4,
            max_tokens=2048,
        )

        def safe_json(raw: str, default: Any) -> Any:
            cleaned = raw.replace("```json", "").replace("```", "").strip()
            parsed = safe_parse_json(cleaned)
            return parsed if parsed is not None else default

        return {
            "summary": f"针对章节《{chapter_title}》的 ProseForge 多 Agent 质控审读已完成。",
            "poisons": safe_json(poisons_raw, []),
            "logic_holes": safe_json(logic_raw, []),
            "style_review": safe_json(style_raw, {}),
        }

    @classmethod
    async def generate_style_skill(cls, novel_text: str, skill_name: str) -> Dict[str, Any]:
        """
        从小说文本分析写作风格，生成可复用的风格技能。

        分析维度：
        1. 叙事视角（第一/第三人称、全知/限知）
        2. 语言风格（正式/口语/文言/白话）
        3. 对话特色（方言/术语/修辞）
        4. 描写手法（白描/工笔/意识流）
        5. 特色表达示例（5-10个）
        """
        from app.core.llm_helper import call_llm

        # 限制输入长度
        max_input = 8000
        text = novel_text[:max_input] if len(novel_text) > max_input else novel_text

        system_prompt = get_prompt("ai_helper_system_2", """你是专业的文学风格分析师。请分析给定小说文本的写作风格，生成可复用的风格技能指南。

请按以下格式输出 Markdown：

## 风格概览
（一句话总结风格特点）

## 叙事视角
- 视角类型：（第一人称/第三人称限知/第三人称全知）
- 视角特点：（具体描述）

## 语言风格
- 语体：（正式/口语/文言/白话混合）
- 用词特点：（具体描述）
- 句式特征：（长句/短句/混合/特殊句式）

## 对话特色
- 对话风格：（具体描述）
- 方言/术语使用：（如有）

## 描写手法
- 主要手法：（白描/工笔/意识流/蒙太奇等）
- 感官运用：（视觉/听觉/触觉/嗅觉等偏好）
- 节奏控制：（快节奏/慢节奏/张弛有度）

## 特色表达示例
1. （原文摘录）—— （特色说明）
2. ...
（5-10个）

## 创作建议
- 模仿此风格时的注意事项
- 需要避免的误区"""
)
        user_prompt = f"请分析以下小说文本的写作风格：\n\n{text}"

        result = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=2000,
        )

        return {
            "skill_name": skill_name,
            "content": result.strip() if result else "",
            "text_length": len(novel_text),
        }


class DifferentialAuditor:
    """基于 difflib 的增量内容差分审计器。"""

    @staticmethod
    def extract_diff_with_context(old_content: str, new_content: str, context_lines: int = 4) -> str:
        """计算文本差异，附带修改处上下 N 行上下文。"""
        old_lines = old_content.splitlines()
        new_lines = new_content.splitlines()
        diff_generator = difflib.unified_diff(old_lines, new_lines, n=context_lines, lineterm='')
        return '\n'.join(list(diff_generator))

    @classmethod
    async def incremental_review(
        cls,
        old_content: str,
        new_content: str,
        old_report: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        增量差异化审计：比对差异，只将修改范围投递给大模型，在旧报告基础上合并更新。
        """
        diff_segment = cls.extract_diff_with_context(old_content, new_content, context_lines=4)

        if not diff_segment.strip():
            logger.info("[增量审计] 文本无实质变动，直接返回旧报告缓存。")
            return old_report

        system_prompt = (
            get_prompt("ai_helper_system_3", "你是【终审总编辑】。章节进行了局部修改。你需要：\n"
            "1. 阅读旧审读报告和局部文本差分（'-' 行为删除，'+' 行为新增）。\n"
            "2. 若修改修复了旧报告中的某个问题，则移除该项。\n"
            "3. 若修改引入了新问题，则追加到列表中。\n"
            "4. 未受影响的内容予以保留。\n"
            "严格以 JSON 格式输出更新后的完整报告：\n"
            "{\n"
            '  "summary": "增量审计概述",\n'
            '  "poisons": [{"issue": "毒点", "level": "warning/critical", "suggestion": "建议"}],\n'
            '  "logic_holes": [{"hole": "矛盾", "location": "出处", "suggestion": "方案"}],\n'
            '  "style_review": {"style_rating": "1-10", "positives": [], "negatives": [], "suggestions": []}\n'
            "}")
        )

        prompt = (
            f"【旧审读报告】:\n{json.dumps(old_report, ensure_ascii=False, indent=2)}\n\n"
            f"【局部修改差分】:\n{diff_segment}\n\n"
            f"请评估修改影响，输出更新合并后的 JSON 报告。"
        )

        raw_res = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1, max_tokens=2048,
        )

        parsed = safe_parse_json(raw_res)
        if parsed is not None:
            return parsed
        logger.warning("[增量审计] JSON 合并解析失败，返回旧报告兜底。")
        return old_report
