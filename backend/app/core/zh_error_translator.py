# -*- coding: utf-8 -*-
"""
集中式中文化错误翻译器

设计目标：让所有展示给用户的报错信息都是清晰直白的中文，同时不丢原始信息。

策略（三层，按优先级）：
1. 已含中文 → 原样返回（项目内 detail 大量已是中文，不做二次处理）
2. 高频短语映射表 → 精确替换（not found / invalid / unauthorized 等）
3. 正则模式兜底 → 覆盖动态拼接的错误（如 "Entity 12 not found"）
4. 完全未知英文 → 保留原文并加中文说明前缀，确保用户知道"操作失败了"，开发能看原文定位

本模块只做展示层翻译，不改变 HTTP 状态码与业务逻辑。
"""
from __future__ import annotations

import re

# 含任意 CJK 字符（\u4e00-\u9fff 基本区 + 扩展区）即视为已中文化
_CJK_RE = re.compile(r"[\u4e00-\u9fff\uf900-\ufaff\u3400-\u4dbf]")

# 高频短语映射表（按 先长后短 排序，避免 "not found" 先于 "file not found" 被命中）
_PHRASE_MAP: list[tuple[str, str]] = [
    # 认证 / 权限
    ("authentication credentials were not provided", "未提供认证凭据"),
    ("could not validate credentials", "认证凭据无效"),
    ("not authenticated", "未登录，请先登录"),
    ("invalid or expired token", "登录凭证无效或已过期"),
    ("invalid token", "登录凭证无效"),
    ("token expired", "登录凭证已过期"),
    ("unauthorized", "未授权，请先登录"),
    ("permission denied", "没有操作权限"),
    ("forbidden", "禁止访问"),
    ("access denied", "访问被拒绝"),
    ("login failed", "登录失败"),
    ("wrong password", "密码错误"),
    ("invalid password", "密码错误"),
    ("invalid username or password", "用户名或密码错误"),
    ("user already exists", "用户已存在"),
    ("user not found", "用户不存在"),
    ("account disabled", "账号已被禁用"),
    # 资源不存在
    ("file not found", "文件不存在"),
    ("page not found", "页面不存在"),
    ("route not found", "接口不存在"),
    ("endpoint not found", "接口不存在"),
    ("entity not found", "实体不存在"),
    ("novel not found", "小说不存在"),
    ("chapter not found", "章节不存在"),
    ("book not found", "书籍不存在"),
    ("character not found", "角色不存在"),
    ("artifact not found", "产物不存在"),
    ("asset not found", "资源不存在"),
    ("summary not found", "摘要不存在"),
    ("enhancement not found", "增强配置不存在"),
    ("snapshot not found", "快照不存在"),
    # 注意：宽泛的 "not found" 不放在短语表，交给正则兜底，
    # 否则会抢在 "model not found"/"Suggestion x not found" 等特定短语/动态拼接之前命中。
    # 参数校验
    ("must contain exactly one guard name", "必须恰好包含一个守卫名称"),
    ("must contain exactly one", "必须恰好包含一个"),
    ("no valid fields to update", "没有需要更新的有效字段"),
    ("is not a valid", "不是有效的"),
    ("is required", "为必填项"),
    ("must not be empty", "不能为空"),
    ("cannot be empty", "不能为空"),
    ("should not be empty", "不能为空"),
    ("must be a valid", "必须是有效的"),
    ("must be an integer", "必须是整数"),
    ("must be a number", "必须是数字"),
    ("must be one of", "必须是以下值之一"),
    ("out of range", "超出有效范围"),
    ("too long", "内容过长"),
    ("too short", "内容过短"),
    ("invalid request", "请求参数无效"),
    ("invalid parameter", "参数无效"),
    ("invalid parameters", "参数无效"),
    ("invalid input", "输入无效"),
    ("invalid argument", "参数无效"),
    ("invalid value", "参数值无效"),
    ("unsupported file type", "不支持的文件类型"),
    ("file too large", "文件过大"),
    ("exceeded maximum", "超出上限"),
    # 数据库 / 存储
    ("database is locked", "数据库暂时被锁定（可能有其他进程正在写入），请稍后重试"),
    ("database is busy", "数据库正忙，请稍后重试"),
    ("database not found", "数据库不存在"),
    ("database error", "数据库操作失败"),
    ("no such table", "数据表不存在（数据库可能未初始化）"),
    ("no such column", "数据字段不存在（数据库版本可能不匹配）"),
    ("unique constraint failed", "数据已存在，违反唯一性约束"),
    ("constraint failed", "数据校验失败（违反约束）"),
    ("disk full", "磁盘空间不足"),
    ("storage full", "存储空间不足"),
    ("write failed", "写入失败"),
    ("read failed", "读取失败"),
    ("permission error", "文件或目录无访问权限"),
    # LLM / 模型（放网络段之前：更长更具体，避免被 timeout/connect 等通用短语抢先命中）
    ("no llm provider configured", "未配置任何大模型服务，请在设置中配置"),
    ("llm provider not configured", "大模型服务未配置，请在设置中配置"),
    ("model not found", "模型不存在，请检查模型名称"),
    ("model not installed", "模型未安装，请先下载对应模型"),
    ("model is loading", "模型正在加载中，请稍后再试"),
    ("model not loaded", "模型尚未加载"),
    ("model is busy", "模型正忙，请稍后再试"),
    ("model timeout", "模型响应超时"),
    ("model unavailable", "模型服务不可用"),
    ("context length exceeded", "输入内容超过模型上下文长度限制"),
    ("context window exceeded", "输入内容超过模型上下文长度限制"),
    ("token limit exceeded", "内容超过 Token 数量限制"),
    ("ollama not running", "本地 Ollama 服务未启动，请在设置中启动"),
    ("could not connect to ollama", "无法连接到本地 Ollama 服务"),
    ("failed to connect to ollama", "无法连接到本地 Ollama 服务"),
    # 网络 / 连接
    ("connection refused", "连接被拒绝，服务可能未启动"),
    ("connection reset", "连接被重置"),
    ("connection timed out", "连接超时"),
    ("network error", "网络错误"),
    ("name or service not known", "无法解析主机名"),
    ("failed to connect", "连接失败"),
    ("service unavailable", "服务暂时不可用"),
    ("server error", "服务器内部错误"),
    ("internal server error", "服务器内部错误"),
    ("bad gateway", "网关错误"),
    ("timeout", "请求超时"),
    ("rate limit", "请求过于频繁，请稍后再试"),
    ("too many requests", "请求过于频繁，请稍后再试"),
    ("quota exceeded", "配额已用尽"),
    ("api key", "API Key"),
    ("invalid api key", "API Key 无效"),
    ("missing api key", "缺少 API Key"),
    # 内容 / 业务
    ("no such entity", "实体不存在"),
    ("already exists", "已存在，请勿重复创建"),
    ("already in progress", "任务正在进行中，请勿重复操作"),
    ("already running", "任务正在运行中，请勿重复操作"),
    ("duplicate", "内容重复"),
    ("cannot delete", "无法删除"),
    ("operation failed", "操作失败"),
    ("operation cancelled", "操作已取消"),
    ("action failed", "操作失败"),
    ("unknown error", "未知错误"),
    ("unexpected error", "发生未知错误"),
    ("please try again", "请稍后重试"),
    ("try again later", "请稍后重试"),
    ("no permission", "没有权限"),
    ("no such", "不存在"),
    ("empty result", "没有找到相关结果"),
    ("no results", "没有找到相关结果"),
    ("nothing found", "没有找到相关内容"),
]

# 正则模式兜底（动态拼接的错误，如 "Entity 12 not found" / "Invalid decision: x"）
_PATTERN_RULES: list[tuple[re.Pattern[str], str]] = [
    # 资源不存在：<名称> not found / 不存在
    (re.compile(r"^not found[.。]?$", re.IGNORECASE), r"内容不存在或已被删除"),
    (re.compile(r"^suggestion (.+?) not found(?:[.。]?)$", re.IGNORECASE), r"建议\1不存在"),
    (re.compile(r"^intervention (.+?) not found(?:[.。]?)$", re.IGNORECASE), r"干预记录\1不存在"),
    (re.compile(r"(.+?) (?:was )?not found(?:[.。]?)$", re.IGNORECASE), r"\1不存在"),
    (re.compile(r"no (?:such )?(.+?) (?:found|exists)(?:[.。]?)$", re.IGNORECASE), r"没有找到\1"),
    # 动态校验失败
    (re.compile(r"invalid (.+?)(?:[.。]?)$", re.IGNORECASE), r"\1无效"),
    (re.compile(r"unsupported (.+?)(?:[.。]?)$", re.IGNORECASE), r"不支持的\1"),
    (re.compile(r"failed to (.+?)(?:[.。]?)$", re.IGNORECASE), r"\1失败"),
    (re.compile(r"unable to (.+?)(?:[.。]?)$", re.IGNORECASE), r"无法\1"),
    (re.compile(r"missing (?:required )?(.+?)(?:[.。]?)$", re.IGNORECASE), r"缺少必填项：\1"),
    # 超限：exceeded xxx limit
    (re.compile(r"exceeded (.+?) limit(?:[.。]?)$", re.IGNORECASE), r"超过\1上限"),
]


def to_chinese_error(msg: object) -> str:
    """将后端错误消息转换为清晰的中文（翻译不了时保留原文并加中文前缀）。"""
    if msg is None:
        return "请求失败"
    text = str(msg).strip()
    if not text:
        return "请求失败"

    # 已含中文 → 原样返回（项目内 detail 大量已是中文）
    if _CJK_RE.search(text):
        return text

    # 短语映射（先长后短已在表内排好序）
    lower = text.lower()
    for en, zh in _PHRASE_MAP:
        if en in lower:
            return zh

    # 正则模式兜底
    for pattern, repl in _PATTERN_RULES:
        m = pattern.match(text)
        if m:
            return pattern.sub(repl, text)

    # 最终兜底：保留原文 + 中文说明，让用户知道操作失败、开发能定位
    return f"操作失败：{text}"
