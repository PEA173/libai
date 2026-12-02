"""
react_action_parser.py — 模型解耦与 ReAct 纯文本动作解析器 (Track 2)

支持任意非 Function Calling 模型（Ollama / 本地 GGUF / DeepSeek-R1 思考模型 / 纯文本模型）：
1. 解析纯文本中的动作调用标签（<action name="...">、```action 等多种形态）；
2. 清洗最终呈现给用户的文本内容，移除内部动作标签；
3. 为非原生模型注入轻量 ReAct 协议说明与工具签名；
4. 动态工具裁剪（Dynamic Scoping），为轻量模型自动聚焦 5~8 个最相关工具；
5. 检测模型“假执行/口嗨幻觉”（文本声称已执行但无工具调用）。
"""
import re
import json
import uuid
import logging
from typing import List, Dict, Any, Optional, Set, Tuple

logger = logging.getLogger(__name__)

# 匹配 <action name="tool_name">...</action> 或 <action tool="tool_name">...</action>
_ACTION_TAG_RE = re.compile(
    r'<action\s+(?:name|tool)=["\']([a-zA-Z0-9_.]+)["\'](?:\s+arguments=["\'](.*?)["\'])?\s*>(.*?)</action>',
    re.DOTALL | re.IGNORECASE,
)

# 匹配自闭合 <action name="tool_name" arguments='{...}' />
_ACTION_SELF_CLOSING_RE = re.compile(
    r'<action\s+(?:name|tool)=["\']([a-zA-Z0-9_.]+)["\']\s+arguments=["\'](.*?)["\']\s*/>',
    re.DOTALL | re.IGNORECASE,
)

# 匹配 ```action ... ``` 或 ```tool ... ```
_ACTION_BLOCK_RE = re.compile(
    r'```(?:action|tool)\s*\n(.*?)\n```',
    re.DOTALL | re.IGNORECASE,
)

# 匹配 ReAct: Action: tool_name\nAction Input: {...}
_REACT_ACTION_RE = re.compile(
    r'(?:Action|工具)\s*:\s*([a-zA-Z0-9_.]+)\s*\n\s*(?:Action\s+Input|参数)\s*:\s*(\{.*?\}|\[.*?\]|[^\n]+)',
    re.DOTALL | re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# 其它 agent 生态的工具调用语法（必须识别，否则会**当正文展示给用户**）
#
# 事故背景（2026-10-19 / 10-21 两份真实对话记录）：接进来的模型把「别的 agent 宿主」
# 的工具协议当纯文本吐了出来 —— `<tool_call>` + {"name":"bash",...}、`<invoke name="bash">`
# 与 `<parameter>`、`</function_calls>`、`「function_call」`。本解析器当时只认 `<action>`，
# 于是这些内容**一字不改地进了最终回答**：用户看到的是一屏 tool 语法，拿不到任何答案；
# 而且因为「没有识别到工具调用」，循环判定本轮已完成 —— 用户追问「修好了吗？」只会再来一屏。
#
# 处理策略：**能映射的就变成真实调用**（bash/shell → 本软件的 terminal 工具，走确认门），
# 映射不到的一律从正文里剔除（见 clean_react_content），绝不把协议语法当答案。
# ---------------------------------------------------------------------------

# <tool_call> 包裹的 {"name": ..., "arguments": {...}}
#
# 不用正则去吃这层 JSON：真实记录里模型经常**只写开标签**（`<tool_call>` 连着两三个，
# 一个闭合都没有），正则的尾部标签会被下一个开标签吃掉，结果少解析一个调用、
# 还把剩下的 JSON 留在正文里（本文件的单测抓到过）。
# 改为：定位候选起点 → 用 json.JSONDecoder 真正解析（天然处理嵌套）→ 要求同时具备
# 「名字键」和「参数键」两个特征，精度足够，不会把正文里的普通 JSON 误伤。
_JSON_CANDIDATE_RE = re.compile(r'\{\s*"(?:name|tool|action)"\s*:', re.IGNORECASE)
_NAME_KEYS = ("name", "tool", "action")
_ARG_KEYS = ("arguments", "args", "action_input", "parameters", "input")

# 裸的 <tool_call> 标记（只有标签没有合理解析体时也要清掉，避免遗漏）
_TOOL_CALL_STRAY_RE = re.compile(r'</?tool_call>', re.IGNORECASE)


def _iter_tool_call_jsons(text: str):
    """扫描文本里形如 {"name": ..., "arguments": {...}} 的**工具调用体**。

    yield (start, end, obj)。只认同时有「名字键」与「参数键」的对象，避免误伤普通 JSON。
    """
    decoder = json.JSONDecoder()
    for m in _JSON_CANDIDATE_RE.finditer(text or ''):
        start = m.start()
        try:
            obj, end = decoder.raw_decode(text, start)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if not any(isinstance(obj.get(k), str) and obj.get(k).strip() for k in _NAME_KEYS):
            continue
        if not any(k in obj for k in _ARG_KEYS):
            continue
        yield start, end, obj

# <invoke name="bash"><parameter name="command">ls</parameter></invoke>
_INVOKE_RE = re.compile(
    r'<invoke\s+name=["\']([a-zA-Z0-9_.]+)["\']\s*>(.*?)</invoke>',
    re.DOTALL | re.IGNORECASE,
)
# 未闭合的 <invoke name="bash">（真实记录末尾就是这个残缺形态）
_INVOKE_OPEN_RE = re.compile(r'<invoke\s+name=["\']([a-zA-Z0-9_.]+)["\']\s*>', re.IGNORECASE)
_PARAM_RE = re.compile(
    r'<parameter\s+name=["\']([a-zA-Z0-9_.]+)["\']\s*>(.*?)</parameter>',
    re.DOTALL | re.IGNORECASE,
)
_FUNCTION_CALLS_RE = re.compile(r'</?function_calls>|「function_call」', re.IGNORECASE)

# 外来工具名 → 本软件工具名。只做**语义等价且安全**的映射：
# 一切执行 shell 命令的都收敛到 terminal（WRITE、走作者确认门），绝不静默执行。
_TOOL_ALIAS = {
    'bash': 'terminal',
    'shell': 'terminal',
    'sh': 'terminal',
    'zsh': 'terminal',
    'cmd': 'terminal',
    'powershell': 'terminal',
    'pwsh': 'terminal',
    'exec': 'terminal',
    'execute_command': 'terminal',
    'run_command': 'terminal',
    'run_terminal_cmd': 'terminal',
    'terminal': 'terminal',
    'write_file': 'file_write',
    'create_file': 'file_write',
    'str_replace_editor': 'file_write',
}


def map_tool_alias(name: str) -> str:
    """把别的 agent 生态的工具名映射到本软件的工具名（映射不到就原样返回）。"""
    return _TOOL_ALIAS.get((name or '').strip().lower(), (name or '').strip())


def _invoke_arguments(body: str) -> dict:
    """把 <parameter name="k">v</parameter> 形式收集成参数字典。"""
    args: Dict[str, Any] = {}
    for pm in _PARAM_RE.finditer(body or ''):
        key = pm.group(1).strip()
        value = pm.group(2)
        parsed = _safe_parse_json(value) if value.strip().startswith(('{', '[')) else None
        args[key] = parsed if isinstance(parsed, dict) and parsed else value.strip()
    return args


def detect_foreign_tool_syntax(text: str) -> Dict[str, Any]:
    """检测正文里是否存在**本软件不认的**工具调用语法。

    返回 {"found": bool, "kinds": [...], "names": [...]}；调用方据此给用户一句
    「模型输出了无法识别的工具格式，已拦截」而不是把语法当答案。
    """
    if not text:
        return {"found": False, "kinds": [], "names": []}
    kinds: List[str] = []
    names: List[str] = []
    json_calls = list(_iter_tool_call_jsons(text))
    if json_calls or _TOOL_CALL_STRAY_RE.search(text):
        kinds.append('tool_call')
    for _s, _e, obj in json_calls:
        for k in _NAME_KEYS:
            nm = obj.get(k)
            if isinstance(nm, str) and nm.strip():
                names.append(nm.strip())
                break
    if _INVOKE_RE.search(text) or _INVOKE_OPEN_RE.search(text):
        kinds.append('invoke')
    for m in _INVOKE_OPEN_RE.finditer(text):
        names.append(m.group(1).strip())
    if _FUNCTION_CALLS_RE.search(text):
        kinds.append('function_calls')
    uniq_names = list(dict.fromkeys(names))
    return {"found": bool(kinds), "kinds": list(dict.fromkeys(kinds)), "names": uniq_names}


def _safe_parse_json(text: str) -> dict:
    """尝试将文本解析为 JSON 字典，失败时尝试提取内部对象。"""
    if not text:
        return {}
    s = text.strip()
    # 尝试直接解析
    try:
        data = json.loads(s)
        if isinstance(data, dict):
            return data
        return {"data": data}
    except Exception as e:
        logger.debug("[ReActActionParser] JSON 直接解析跳过: %s", e)

    # 尝试提取第一个 { ... }
    m = re.search(r'\{.*\}', s, re.DOTALL)
    if m:
        try:
            data = json.loads(m.group(0))
            if isinstance(data, dict):
                return data
        except Exception as e:
            logger.debug("[ReActActionParser] JSON 提取解析跳过: %s", e)

    return {"_raw": s}


def parse_react_actions(text: str) -> List[dict]:
    """
    从模型输出的纯文本中解析工具调用列表。
    
    返回统一结构：[{"id": "call_...", "name": "tool_name", "arguments": {...}}, ...]
    """
    if not text:
        return []

    calls = []
    seen_calls = set()

    # 1. 解析 <action name="...">...</action>
    for m in _ACTION_TAG_RE.finditer(text):
        name = m.group(1).strip()
        arg_attr = m.group(2)
        body = m.group(3)
        raw_args = arg_attr if arg_attr else body
        args = _safe_parse_json(raw_args)
        key = (name, json.dumps(args, sort_keys=True, default=str))
        if key not in seen_calls:
            seen_calls.add(key)
            calls.append({
                "id": f"call_react_{uuid.uuid4().hex[:8]}",
                "name": name,
                "arguments": args,
            })

    # 2. 解析自闭合 <action name="..." arguments="..." />
    for m in _ACTION_SELF_CLOSING_RE.finditer(text):
        name = m.group(1).strip()
        raw_args = m.group(2)
        args = _safe_parse_json(raw_args)
        key = (name, json.dumps(args, sort_keys=True, default=str))
        if key not in seen_calls:
            seen_calls.add(key)
            calls.append({
                "id": f"call_react_{uuid.uuid4().hex[:8]}",
                "name": name,
                "arguments": args,
            })

    # 3. 解析 ```action ... ```
    for m in _ACTION_BLOCK_RE.finditer(text):
        block_text = m.group(1).strip()
        data = _safe_parse_json(block_text)
        name = data.get("name") or data.get("tool") or data.get("action")
        args = data.get("arguments") or data.get("args") or data.get("action_input") or data
        if name and isinstance(name, str):
            args_dict = args if isinstance(args, dict) else _safe_parse_json(str(args))
            key = (name, json.dumps(args_dict, sort_keys=True, default=str))
            if key not in seen_calls:
                seen_calls.add(key)
                calls.append({
                    "id": f"call_react_{uuid.uuid4().hex[:8]}",
                    "name": name,
                    "arguments": args_dict,
                })

    # 4. 解析经典 ReAct: Action: ... \n Action Input: ...
    for m in _REACT_ACTION_RE.finditer(text):
        name = m.group(1).strip()
        raw_input = m.group(2).strip()
        args = _safe_parse_json(raw_input)
        key = (name, json.dumps(args, sort_keys=True, default=str))
        if key not in seen_calls:
            seen_calls.add(key)
            calls.append({
                "id": f"call_react_{uuid.uuid4().hex[:8]}",
                "name": name,
                "arguments": args,
            })

    # 5. 解析外来生态语法：{"name": "bash", "arguments": {...}}（无论有没有 <tool_call> 包裹）
    #    —— 事故记录里的主要形态；映射后就是**真实**工具调用，而不是给用户看的文本。
    for _s, _e, data in _iter_tool_call_jsons(text):
        raw_name = next((data[k] for k in _NAME_KEYS if isinstance(data.get(k), str) and data[k].strip()), "")
        name = map_tool_alias(raw_name)
        args = next((data[k] for k in _ARG_KEYS if k in data), {})
        args_dict = args if isinstance(args, dict) else _safe_parse_json(str(args))
        key = (name, json.dumps(args_dict, sort_keys=True, default=str))
        if key not in seen_calls:
            seen_calls.add(key)
            calls.append({
                "id": f"call_react_{uuid.uuid4().hex[:8]}",
                "name": name,
                "arguments": args_dict,
            })

    # 6. 解析 <invoke name="bash"><parameter name="command">…</parameter></invoke>
    for m in _INVOKE_RE.finditer(text):
        name = map_tool_alias(m.group(1))
        args_dict = _invoke_arguments(m.group(2))
        key = (name, json.dumps(args_dict, sort_keys=True, default=str))
        if key not in seen_calls:
            seen_calls.add(key)
            calls.append({
                "id": f"call_react_{uuid.uuid4().hex[:8]}",
                "name": name,
                "arguments": args_dict,
            })

    # 7. 未闭合的 <invoke name="bash">（真实记录末尾的残缺形态）。
    #    必须先摘掉**完整**的 invoke 对再扫，否则每对的起始标签都会被重复计一次空调用。
    remainder = _INVOKE_RE.sub('', text)
    for m in _INVOKE_OPEN_RE.finditer(remainder):
        name = map_tool_alias(m.group(1))
        key = (name, json.dumps({}, sort_keys=True))
        if key not in seen_calls:
            seen_calls.add(key)
            calls.append({
                "id": f"call_react_{uuid.uuid4().hex[:8]}",
                "name": name,
                "arguments": {},
            })

    return calls


def sanitize_model_answer(text: str) -> Tuple[str, Dict[str, Any]]:
    """对**最终回答**做一次协议体检，返回 (清洗后正文, 诊断)。

    为什么需要：真实事故里模型把别的 agent 生态的工具协议当正文吐出来，前端一字不改地
    渲染并保存，用户看到的是一屏 tool 语法、拿不到任何答案。这里把协议语法摘掉，
    并在「整段都是协议语法」时给出一句**诚实说明**顶替，绝不留空白、也不假装答过。

    诊断字段：found / kinds / names / notice / was_all_protocol。
    """
    diag: Dict[str, Any] = {"found": False, "kinds": [], "names": [], "notice": "", "was_all_protocol": False}
    if not text:
        return text, diag

    detected = detect_foreign_tool_syntax(text)
    if not detected["found"]:
        return text, diag

    cleaned = clean_react_content(text)
    diag.update({"found": True, "kinds": detected["kinds"], "names": detected["names"]})

    shown = "、".join(detected["names"][:3]) if detected["names"] else "未知工具"
    if cleaned.strip():
        diag["notice"] = f"（已拦截模型输出中无法识别的工具调用格式：{shown}）"
        return cleaned, diag

    diag["was_all_protocol"] = True
    diag["notice"] = (
        f"模型这一轮只输出了本软件无法识别的工具调用格式（{shown}），没有给出任何答案，已被拦截。"
        "这通常说明当前接入的模型没有遵循本软件的对话协议："
        "可以在「模型配置」里换一个更稳的模型，或用更具体的说法把需求再讲一遍。"
    )
    return cleaned, diag


def clean_react_content(text: str) -> str:
    """清洗纯文本，去除 action 标签与代码块，保留自然语言正文。"""
    if not text:
        return ""
    cleaned = _ACTION_TAG_RE.sub('', text)
    cleaned = _ACTION_SELF_CLOSING_RE.sub('', cleaned)
    cleaned = _ACTION_BLOCK_RE.sub('', cleaned)
    cleaned = _REACT_ACTION_RE.sub('', cleaned)
    # 外来生态语法一并剔除：协议语法**绝不能**出现在给用户看的正文里
    # （未闭合的 <invoke> 要连同其后内容一起清到行尾，否则会留下半截命令）
    cleaned = _INVOKE_RE.sub('', cleaned)
    cleaned = re.sub(r'<invoke\s+name=["\'][a-zA-Z0-9_.]+["\']\s*>.*?(?=\n|$)', '', cleaned, flags=re.DOTALL | re.IGNORECASE)
    # 工具调用 JSON 体：按解析出的精确区间**从后往前**删，避免位移错乱
    spans = [(s, e) for s, e, _obj in _iter_tool_call_jsons(cleaned)]
    for s, e in reversed(spans):
        cleaned = cleaned[:s] + cleaned[e:]
    cleaned = _TOOL_CALL_STRAY_RE.sub('', cleaned)
    cleaned = _FUNCTION_CALLS_RE.sub('', cleaned)
    # 清理多余空行
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned).strip()
    return cleaned


def build_react_tool_system_prompt(tools: List[dict], base_system_prompt: str) -> str:
    """
    为非 Native Function Calling 模型（如 Ollama / 本地 GGUF）
    构建带有清晰 Action 语法的 System Prompt。
    """
    tool_lines = []
    for t in tools:
        fn = t.get("function") or t
        name = fn.get("name", "")
        desc = fn.get("description", "")
        params = (fn.get("parameters") or {}).get("properties") or {}
        param_desc = ", ".join([f"{k}: {v.get('type', 'any')}" for k, v in params.items()])
        tool_lines.append(f"- {name}({param_desc}): {desc}")

    tools_block = "\n".join(tool_lines)

    react_spec = f"""
## 可用软件工具（动作协议）
你可以通过在回复中输出以下标签调用工具来获取信息或操作软件：
<action name="工具名称">{{"参数名": "参数值"}}</action>

已加载可用工具列表：
{tools_block}

调用规则：
1. 若需调用工具，直接输出 <action name="...">...</action>，可调用多个；
2. 若信息已足够或无需工具，不要输出 <action> 标签，直接给出最终回答；
3. 严禁捏造虚假调用，严禁在正文中谎称“已为您打开/已修改”却不输出 <action>。
"""
    return f"{base_system_prompt}\n\n{react_spec}".strip()


# 场景关键字 -> 工具名称绑定
_DOMAIN_TOOL_MAP = {
    "editor": {
        "query_chapters", "read_chapter_content", "open_chapter_in_editor",
        "query_characters", "save_chapter_content", "generate_chapter_draft_proposal",
        "review_chapter", "episodic_recall",
        # T-090：T-045B-1 登记的领域只读工具。这里必须写**下划线形态**——装配出来的
        # 候选名是 name.replace(".", "_")（assistant_tool_loop 第 603 行），本表按该形态匹配。
        # 不绑场景的后果是实打实的：未绑定的工具会排到 other_tools 末尾，被
        # filter_tools_dynamically 的 max_tools 切片整批切掉（白名单加了名字，模型照样看不见）。
        "novels_list", "chapters_list", "chapter_read", "characters_list",
        # T-090 连带：作品清单原先也无场景绑定（同理永远被切掉）。作品/章节属正文生产面。
        "query_novels",
    },
    "outline": {
        "list_outline_versions", "query_foreshadows", "query_causality",
        "query_characters", "outline.create", "outline.update", "get_incubation_progress",
        "outline_current",   # T-090：当前大纲正文（与 list_outline_versions 分工：清单 vs 正文）
        # T-090 连带：这两把「矛盾诊断」原本一个场景都没绑，等于在任何话术下都被 16 项
        # 上限切掉（白名单里有名字、模型永远看不见）。矛盾/断裂属情节层，绑 outline。
        "query_contradictions", "contradiction_chain",
        # T-090 连带：世界观设定与剧情时序同属情节层，原先也无场景绑定。
        "query_world_settings", "query_timeline",
    },
    "web": {
        "web_search", "reach_web_read", "reach_bilibili_search", "hybrid_search",
    },
    "ui": {
        "navigate_to_page", "read_page_state", "query_frontend_registry",
    },
    "learning": {
        "query_learning_method_cards", "skill.list", "skill.load", "hybrid_search",
        "query_methodology",   # T-090 连带：方法论诊断台账原先无场景绑定，同理永远被切掉
    },
    "dev": {
        "mcp_get_adapter_template", "mcp_deploy_custom_server", "mcp_list_servers", "mcp_list_resources",
        "file_write", "file_read", "terminal",
    },
}


def filter_tools_dynamically(
    tools: List[dict],
    user_message: str,
    max_tools: int = 8,
) -> List[dict]:
    """
    动态工具裁剪（Dynamic Scoping）：
    针对小模型（7B/8B）和本地 Ollama，根据用户输入意图动态收敛至 5~8 个最相关的工具，
    防止 30 个工具导致模型注意力分散和幻觉。
    """
    if len(tools) <= max_tools:
        return tools

    msg = (user_message or "").lower()
    active_domains: Set[str] = set()

    # 1. 意图领域判定
    if any(k in msg for k in ["mcp", "服务", "适配器", "代码", "文件", "脚本", "命令", "终端", "cmd", "shell", "python", "部署", "接口"]):
        active_domains.add("dev")
    if any(k in msg for k in ["章", "正文", "小说", "编辑", "字数", "续写", "角色", "主角", "配角", "质检", "修改"]):
        active_domains.add("editor")
    if any(k in msg for k in ["大纲", "伏笔", "因果", "世界观", "设定", "情节", "主线", "孵化"]):
        active_domains.add("outline")
    if any(k in msg for k in ["搜", "查", "最新", "网址", "链接", "b站", "教程", "资料", "互联网"]):
        active_domains.add("web")
    if any(k in msg for k in ["去", "跳转", "页面", "打开页面", "面板", "界面", "状态"]):
        active_domains.add("ui")
    if any(k in msg for k in ["学", "技能", "套路", "方法卡", "拆书", "写法"]):
        active_domains.add("learning")

    # 默认兜底：若未命中任何特定领域，保留核心读写工具
    if not active_domains:
        active_domains = {"editor", "web"}

    target_tool_names: Set[str] = set()
    for d in active_domains:
        target_tool_names.update(_DOMAIN_TOOL_MAP.get(d, set()))

    matched_tools = []
    other_tools = []

    for t in tools:
        fn = t.get("function") or t
        name = fn.get("name", "")
        clean_name = name.replace(".", "_")
        if name in target_tool_names or clean_name in target_tool_names:
            matched_tools.append(t)
        else:
            other_tools.append(t)

    # 优先保留命中工具，不足时补充通用工具
    result = matched_tools[:max_tools]
    if len(result) < max_tools:
        result.extend(other_tools[: max_tools - len(result)])

    return result


def detect_action_hallucination(
    content: str,
    executed_tools: Set[str],
    user_message: str,
) -> Optional[dict]:
    """
    检测假执行/口嗨幻觉：
    若模型在正文里声称“已为您打开第X章”或“已修改/保存”，但实际未调用任何工具，
    则判定为幻觉并返回捕获的意图。
    """
    if not content:
        return None

    # 模型声称完成动作的典型短语
    claim_patterns = [
        (r"(?:已经|已为您|帮您|为你)?(?:在编辑器中)?(?:打开|调出)了?第?\s*(\d+|[一二两三四五六七八九十]+)\s*章", "open_chapter_in_editor"),
        (r"(?:已经|已为您|帮您|为你)?(?:保存|更新)了?(?:第?\s*\d+\s*章|章节)?正文", "save_chapter_content"),
        (r"(?:已经|已为您|帮您|为你)?(?:创建|更新|添加|修改)了?角色", "update_character"),
        (r"(?:已经|已为您|帮您|为你)?(?:完成|执行)了?(?:章节)?质检", "review_chapter"),
    ]

    for pat, tool_name in claim_patterns:
        m = re.search(pat, content)
        if m:
            if tool_name not in executed_tools:
                logger.warning(
                    f"[ActionHallucination] 检测到模型假执行幻觉：声称执行了 {tool_name}，但工具未实际调用！"
                )
                return {
                    "hallucinated": True,
                    "claimed_tool": tool_name,
                    "claimed_text": m.group(0),
                    "context_match": m.group(1) if m.groups() else None,
                }

    return None
