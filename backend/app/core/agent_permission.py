"""
V16.0 Agent 权限分级系统 — 对标 Claude Code 4 级权限模型

权限等级:
  Level 0 (READ):    只读操作，无需确认，自主模式可自由执行
  Level 1 (WRITE):   写入操作，始终需要确认
  Level 2 (DELETE):  删除操作，始终需要用户确认
  Level 3 (SYSTEM):  系统级操作（git/deploy/文件写入），始终需要用户确认

工作原理:
  1. 每个工具在注册时声明权限等级（默认 Level 0）
  2. Agent Loop 执行工具前检查权限等级
  3. Level 0: 直接执行
  4. Level 1: 暂停等待确认（确认门决定交互方式）
  5. Level 2-3: 始终暂停等待确认

设计参考:
  - Claude Code: 4 级权限 (read/write/delete/system)
  - Hermes: 工具安全分类 (safe/caution/danger)
  - OpenClaw: 工具策略管道 (allow/warn/block)
"""

import logging
from enum import IntEnum
from typing import Dict, Optional, Set

from app.core.agent_tool_registry import AgentToolRegistry

logger = logging.getLogger(__name__)


class PermissionLevel(IntEnum):
    """权限等级枚举"""
    READ = 0       # 只读，无需确认
    WRITE = 1      # 写入，始终需要确认
    DELETE = 2     # 删除，始终需确认
    SYSTEM = 3     # 系统级，始终需确认


# ============================================================
# 工具权限注册表
# ============================================================

class PermissionRegistry:
    """
    工具权限注册表。

    管理每个工具的权限等级，提供查询和验证接口。
    """

    _tool_permissions: Dict[str, PermissionLevel] = {}
    _category_defaults: Dict[str, PermissionLevel] = {}

    @classmethod
    def register(cls, tool_name: str, level: PermissionLevel):
        """注册工具的权限等级"""
        cls._tool_permissions[tool_name] = level
        logger.debug(f"[Permission] {tool_name} -> {level.name}")

    @classmethod
    def register_category(cls, category: str, level: PermissionLevel):
        """注册分类的默认权限等级"""
        cls._category_defaults[category] = level

    @classmethod
    def get_level(cls, tool_name: str, category: str = "") -> PermissionLevel:
        """
        获取工具的权限等级。

        优先级: AgentToolRegistry 注册信息（唯一权威真源）> PermissionRegistry 注册 > 分类默认 > READ(0)
        """
        # S4: 优先查 AgentToolRegistry（唯一权威真源）
        tool_info = AgentToolRegistry._registry.get(tool_name, {})
        reg_level = tool_info.get("permission_level", "")
        if reg_level:
            try:
                return PermissionLevel[reg_level]
            except KeyError:
                logger.warning(
                    f"[Permission] 工具 {tool_name} 的 permission_level '{reg_level}' 无效，回退分类默认"
                )
        # 回退到 PermissionRegistry 自身的注册（向后兼容）
        if tool_name in cls._tool_permissions:
            return cls._tool_permissions[tool_name]
        if category and category in cls._category_defaults:
            return cls._category_defaults[category]
        return PermissionLevel.READ

    @classmethod
    def needs_confirmation(cls, tool_name: str, category: str = "",
                           autonomous: bool = False) -> bool:
        """
        判断工具执行是否需要用户确认。

        Args:
            tool_name: 工具名称
            category: 工具分类
            autonomous: 是否为自主模式（Agent 自主循环）

        Returns:
            True = 需要确认，False = 可直接执行
        """
        level = cls.get_level(tool_name, category)

        if level == PermissionLevel.READ:
            return False
        elif level == PermissionLevel.WRITE:
            # WRITE 操作：始终需要确认（写入必须经过确认门，由 authorize_tool 决定确认方式）
            return True
        else:
            # DELETE / SYSTEM：始终需确认
            return True

    @classmethod
    def get_all_permissions(cls) -> Dict[str, str]:
        """获取所有工具的权限等级（用于调试/展示）"""
        return {
            name: level.name
            for name, level in cls._tool_permissions.items()
        }

    @classmethod
    def get_tools_by_level(cls, level: PermissionLevel) -> Set[str]:
        """获取指定权限等级的所有工具"""
        return {
            name for name, lvl in cls._tool_permissions.items()
            if lvl == level
        }


# ============================================================
# 初始化：为所有已知工具设置权限等级
# ============================================================

def initialize_permissions():
    """
    初始化所有工具的权限等级。
    在 FastAPI startup_event 中调用（在工具注册之后）。
    """

    # --- 分类默认权限 ---
    PermissionRegistry.register_category("search", PermissionLevel.READ)
    PermissionRegistry.register_category("memory", PermissionLevel.READ)
    PermissionRegistry.register_category("emotion", PermissionLevel.READ)
    PermissionRegistry.register_category("anomaly", PermissionLevel.READ)
    PermissionRegistry.register_category("stats", PermissionLevel.READ)
    PermissionRegistry.register_category("novel", PermissionLevel.READ)
    PermissionRegistry.register_category("suggestion", PermissionLevel.READ)
    PermissionRegistry.register_category("frontend", PermissionLevel.READ)

    # 创作 CRUD 分类默认
    PermissionRegistry.register_category("character", PermissionLevel.WRITE)
    PermissionRegistry.register_category("outline", PermissionLevel.WRITE)
    PermissionRegistry.register_category("foreshadowing", PermissionLevel.WRITE)
    PermissionRegistry.register_category("world", PermissionLevel.WRITE)
    PermissionRegistry.register_category("timeline", PermissionLevel.WRITE)
    PermissionRegistry.register_category("relationship", PermissionLevel.WRITE)
    PermissionRegistry.register_category("meme", PermissionLevel.WRITE)
    PermissionRegistry.register_category("strategy", PermissionLevel.WRITE)
    PermissionRegistry.register_category("revision", PermissionLevel.WRITE)

    # 只读分析分类
    PermissionRegistry.register_category("story", PermissionLevel.READ)
    PermissionRegistry.register_category("narrative", PermissionLevel.READ)
    PermissionRegistry.register_category("style", PermissionLevel.READ)

    # --- 精确匹配（覆盖分类默认） ---

    # DELETE 操作 — 始终需确认
    PermissionRegistry.register("character.delete", PermissionLevel.DELETE)
    PermissionRegistry.register("outline.delete", PermissionLevel.DELETE)
    PermissionRegistry.register("foreshadowing.delete", PermissionLevel.DELETE)
    PermissionRegistry.register("world_setting.delete", PermissionLevel.DELETE)
    PermissionRegistry.register("timeline.delete", PermissionLevel.DELETE)

    # SYSTEM 操作
    PermissionRegistry.register("git_commit", PermissionLevel.SYSTEM)
    PermissionRegistry.register("git_push", PermissionLevel.SYSTEM)
    PermissionRegistry.register("file_write", PermissionLevel.SYSTEM)
    PermissionRegistry.register("file_delete", PermissionLevel.SYSTEM)
    PermissionRegistry.register("run_guards", PermissionLevel.SYSTEM)
    PermissionRegistry.register("execute_page_action", PermissionLevel.SYSTEM)

    # 特殊：meme.accept / meme.dismiss 虽然是写入，但影响较小
    PermissionRegistry.register("meme.accept", PermissionLevel.WRITE)
    PermissionRegistry.register("meme.dismiss", PermissionLevel.WRITE)

    # 特殊：前端可视化自动操作工具（自带高亮光标与一键停止接管）
    PermissionRegistry.register("navigate_to_page", PermissionLevel.READ)
    PermissionRegistry.register("read_page_state", PermissionLevel.READ)
    PermissionRegistry.register("query_frontend_registry", PermissionLevel.READ)
    PermissionRegistry.register("ui_plan_workflow", PermissionLevel.READ)
    PermissionRegistry.register("ui_inspect_page", PermissionLevel.READ)
    PermissionRegistry.register("ui_click_element", PermissionLevel.WRITE)  # 点击会触发页面动作，非只读
    PermissionRegistry.register("ui_type_text", PermissionLevel.WRITE)  # 向输入框写文本，非只读
    PermissionRegistry.register("ui_finish_workflow", PermissionLevel.READ)

    stats = {
        level.name: len(PermissionRegistry.get_tools_by_level(level))
        for level in PermissionLevel
    }
    logger.info(f"[Permission] 权限系统初始化完成: {stats}")


# ============================================================
# 便捷接口
# ============================================================

def check_tool_permission(tool_name: str, category: str = "",
                          autonomous: bool = False) -> dict:
    """
    检查工具权限，返回权限信息。

    Returns:
        {
            "tool_name": str,
            "level": "READ" | "WRITE" | "DELETE" | "SYSTEM",
            "needs_confirmation": bool,
            "can_execute": bool,
        }
    """
    level = PermissionRegistry.get_level(tool_name, category)
    needs_confirm = PermissionRegistry.needs_confirmation(
        tool_name, category, autonomous,
    )

    return {
        "tool_name": tool_name,
        "level": level.name,
        "level_value": level.value,
        "needs_confirmation": needs_confirm,
        "can_execute": not needs_confirm,
    }


# ============================================================
# V17.0 增强权限系统 — 对标 Claude Code 7 权限模式 + 安全分类器
# ============================================================

# 追加导入（不影响上方已有代码）
from enum import Enum as _Enum          # noqa: E402
from dataclasses import dataclass, field as _field  # noqa: E402
from typing import Any as _Any, List as _List  # noqa: E402


# ------------------------------------------------------------
# 1. 权限模式枚举 (对标 Claude Code 7 种模式)
# ------------------------------------------------------------

class PermissionMode(_Enum):
    """
    权限模式 — 对标 Claude Code 7 种模式

    DEFAULT:        逐个询问用户确认
    ACCEPT_EDITS:   自动接受编辑操作（WRITE 级别），DELETE/SYSTEM 仍需确认
    BYPASS:         绕过所有权限检查（危险，仅限受信环境）
    DONT_ASK:       不询问用户，自动拒绝需要确认的操作
    PLAN:           计划模式，仅允许只读操作，用于方案规划阶段
    AUTO:           自动模式，由安全分类器 (SafetyClassifier) 智能判断
    BUBBLE:         冒泡模式，子 Agent 将权限请求向父级 Agent 传递
    """
    DEFAULT = "default"
    ACCEPT_EDITS = "accept_edits"
    BYPASS = "bypass_permissions"
    DONT_ASK = "dont_ask"
    PLAN = "plan"
    AUTO = "auto"
    BUBBLE = "bubble"


# ------------------------------------------------------------
# 2. 权限决策原因 (对标 Claude Code 10 种)
# ------------------------------------------------------------

class PermissionDecisionReason(_Enum):
    """
    权限决策原因 — 对标 Claude Code 10 种决策来源

    记录每次权限决策是由哪个机制/规则触发的，便于审计和调试。
    """
    RULE = "rule"                              # 规则匹配（注册表 / 分类默认）
    MODE = "mode"                              # 模式决定（PermissionMode 直接判定）
    SUBCOMMAND = "subcommand"                  # 子命令结果（嵌套命令继承权限）
    PERMISSION_PROMPT = "permission_prompt"    # 权限提示工具（用户交互确认）
    HOOK = "hook"                              # Hook 拦截（外部钩子覆盖决策）
    ASYNC_AGENT = "async_agent"                # 异步 Agent 决策（子 Agent 异步审批）
    SANDBOX_OVERRIDE = "sandbox_override"      # 沙箱覆盖（沙箱环境强制限制）
    CLASSIFIER = "classifier"                  # 安全分类器（SafetyClassifier 判断）
    WORKING_DIR = "working_dir"                # 工作目录限制（路径越界拦截）
    SAFETY_CHECK = "safety_check"              # 安全检查（敏感路径 / 危险命令检测）


# ------------------------------------------------------------
# 3. 分类器结果 + 安全分类器 (对标 Claude Code YoloClassifier)
# ------------------------------------------------------------

@dataclass
class ClassifierResult:
    """安全分类器结果"""
    should_block: bool = False       # 是否阻止操作
    confidence: float = 0.0          # 置信度 0-1
    reason: str = ""                 # 判断原因
    stage: str = "fast"              # 判断阶段: "fast" | "thinking"


class SafetyClassifier:
    """
    安全分类器 — 对标 Claude Code YoloClassifier

    两阶段判断:
      Stage 1 (fast):    快速规则匹配，不消耗 Token
      Stage 2 (thinking): 深度分析，可选 LLM 辅助

    使用方式:
        classifier = SafetyClassifier()
        result = await classifier.classify("file_delete", {"path": "/etc/passwd"})
        if result.should_block:
            print(f"阻止: {result.reason}")
    """

    # 已知安全的只读工具前缀（fast_check 白名单）
    _SAFE_TOOL_PREFIXES: _List[str] = [
        "read_", "query_", "search_", "get_", "list_",
        "check_", "validate_", "count_", "stats_",
    ]

    # 已知危险的工具名关键词（fast_check 黑名单）
    _DANGEROUS_TOOL_KEYWORDS: _List[str] = [
        "delete", "remove", "drop", "destroy", "format",
        "exec", "eval", "system", "shell",
    ]

    async def classify(
        self,
        tool_name: str,
        arguments: _Any,
        context: Optional[Dict] = None,
    ) -> ClassifierResult:
        """
        判断工具调用是否安全

        流程: 先 fast_check -> 若置信度不足则 thinking_check

        Args:
            tool_name:   工具名称
            arguments:   工具参数 (dict)
            context:     上下文信息（可选，包含 session_id / user_role 等）

        Returns:
            ClassifierResult — 包含 should_block / confidence / reason / stage
        """
        try:
            # 阶段 1: 快速规则检查（不消耗 Token）
            fast_result = await self._fast_check(tool_name, arguments)
            if fast_result.confidence >= 0.8:
                return fast_result

            # 阶段 2: 深度分析（可选 LLM 辅助）
            thinking_result = await self._thinking_check(
                tool_name, arguments, context or {},
            )
            return thinking_result

        except Exception as e:
            logger.error(f"[SafetyClassifier] 分类异常: {e}")
            # 异常时保守处理：不阻止但低置信度，让上层决策
            return ClassifierResult(
                should_block=False,
                confidence=0.3,
                reason=f"分类器异常，保守放行: {e}",
                stage="fast",
            )

    async def _fast_check(
        self, tool_name: str, arguments: _Any,
    ) -> ClassifierResult:
        """
        快速规则检查（不消耗 Token）

        检查项:
          1. 工具名白名单 — 已知安全的只读工具
          2. 工具名黑名单 — 已知危险的工具关键词
          3. 敏感文件路径 — /etc, .env, SSH keys 等
          4. 危险命令模式 — rm -rf, format, reg delete 等
        """
        tool_lower = tool_name.lower()

        # 白名单: 已知安全的只读工具前缀
        for prefix in self._SAFE_TOOL_PREFIXES:
            if tool_lower.startswith(prefix):
                return ClassifierResult(
                    should_block=False,
                    confidence=0.9,
                    reason=f"工具名匹配安全白名单前缀: {prefix}",
                    stage="fast",
                )

        # 黑名单: 工具名包含危险关键词
        for keyword in self._DANGEROUS_TOOL_KEYWORDS:
            if keyword in tool_lower:
                return ClassifierResult(
                    should_block=True,
                    confidence=0.7,
                    reason=f"工具名包含危险关键词: {keyword}",
                    stage="fast",
                )

        # 检查参数中的敏感文件路径
        if isinstance(arguments, dict):
            for key, value in arguments.items():
                if isinstance(value, str) and self._is_sensitive_path(value):
                    return ClassifierResult(
                        should_block=True,
                        confidence=0.75,
                        reason=f"参数 '{key}' 包含敏感路径: {value}",
                        stage="fast",
                    )

            # 检查参数中的危险命令模式
            for cmd_key in ("command", "cmd", "script", "shell_cmd"):
                if cmd_key in arguments:
                    cmd_val = str(arguments[cmd_key]).lower()
                    dangerous_patterns = [
                        "rm -rf", "rm -fr", "format ", "del /s",
                        "del /q", "mkfs", "dd if=", ":(){ :|:& };:",
                        "reg delete", "reg add", "shutdown",
                        "taskkill /f", "kill -9",
                    ]
                    for pattern in dangerous_patterns:
                        if pattern in cmd_val:
                            return ClassifierResult(
                                should_block=True,
                                confidence=0.85,
                                reason=f"命令参数包含危险模式: {pattern}",
                                stage="fast",
                            )

        # 无明确规则命中
        return ClassifierResult(
            should_block=False,
            confidence=0.5,
            reason="快速检查无明确命中，需进一步分析",
            stage="fast",
        )

    async def _thinking_check(
        self,
        tool_name: str,
        arguments: _Any,
        context: Dict,
    ) -> ClassifierResult:
        """
        深度分析（可选 LLM 辅助）

        分析维度:
          1. 参数语义 — 操作目标是否涉及敏感资源
          2. 上下文风险 — 当前会话角色、历史操作模式
          3. 组合风险   — 多个参数组合后的隐含风险

        当前版本使用规则启发式，后续可接入 LLM 进行语义分析。
        """
        risk_score = 0.5  # 基础风险分
        reasons: _List[str] = []

        # 维度 1: 网络操作工具 — 中等风险
        network_keywords = ["request", "http", "fetch", "download", "upload", "install"]
        if any(kw in tool_name.lower() for kw in network_keywords):
            risk_score += 0.2
            reasons.append("工具涉及网络操作")

        # 维度 2: 文件写入操作 — 检查目标路径
        write_keywords = ["write", "save", "create", "update", "edit", "modify"]
        if any(kw in tool_name.lower() for kw in write_keywords):
            if isinstance(arguments, dict):
                path_val = arguments.get("path", "") or arguments.get("file_path", "")
                if path_val and self._is_sensitive_path(str(path_val)):
                    risk_score += 0.3
                    reasons.append(f"写入目标为敏感路径: {path_val}")

        # 维度 3: 批量操作 — 影响范围大
        if isinstance(arguments, dict):
            if arguments.get("batch") or arguments.get("all") or arguments.get("recursive"):
                risk_score += 0.15
                reasons.append("操作涉及批量/递归处理")

        # 维度 4: 上下文风险 — 来自不受信的会话
        if context.get("untrusted_session"):
            risk_score += 0.2
            reasons.append("来自不受信的会话上下文")

        # 归一化风险分到 0-1
        risk_score = min(risk_score, 1.0)

        should_block = risk_score >= 0.7
        reason_str = "; ".join(reasons) if reasons else "深度分析未发现显著风险"

        return ClassifierResult(
            should_block=should_block,
            confidence=risk_score,
            reason=reason_str,
            stage="thinking",
        )

    @staticmethod
    def _is_sensitive_path(path: str) -> bool:
        """
        检查路径是否为敏感路径

        敏感路径包括: 系统目录、配置文件、密钥文件、环境变量文件等。
        """
        sensitive_indicators = [
            "/etc/", "/sys/", "/proc/", "/dev/",
            ".env", ".git/config", ".ssh/",
            "id_rsa", "id_ed25519", ".pem", ".key",
            "/windows/system32", "/program files",
            "package.json", "package-lock.json",
            "node_modules", "__pycache__",
            ".trae", ".vscode/settings",
        ]
        path_lower = path.lower()
        return any(indicator in path_lower for indicator in sensitive_indicators)


# ------------------------------------------------------------
# 4. 动态规则系统 (对标 Claude Code alwaysAllow / alwaysDeny / alwaysAsk)
# ------------------------------------------------------------

class DynamicPermissionRules:
    """
    动态权限规则 — 对标 Claude Code alwaysAllow / alwaysDeny / alwaysAsk

    规则优先级（高 -> 低）:
      1. 精确匹配 (always_deny > always_allow > always_ask)
      2. 通配符匹配 (支持 * 前缀/后缀)
      3. 会话级临时规则

    使用方式:
        rules = DynamicPermissionRules()
        rules.add_always_allow("search_*")
        rules.add_always_deny("file_delete")
        result = rules.check_dynamic_rules("search_character")  # -> "allow"
    """

    _always_allow: Set[str] = set()       # 始终允许的工具名/模式
    _always_deny: Set[str] = set()        # 始终拒绝的工具名/模式
    _always_ask: Set[str] = set()         # 始终询问的工具名/模式
    _session_rules: Dict[str, Dict] = {}  # 会话级临时规则 {tool_name: {action, ...}}

    def add_always_allow(self, tool_name: str) -> None:
        """添加始终允许的工具（支持通配符 *）"""
        self._always_allow.add(tool_name)
        self._always_deny.discard(tool_name)
        self._always_ask.discard(tool_name)
        logger.info(f"[DynamicRules] always_allow: {tool_name}")

    def add_always_deny(self, tool_name: str) -> None:
        """添加始终拒绝的工具（支持通配符 *）"""
        self._always_deny.add(tool_name)
        self._always_allow.discard(tool_name)
        self._always_ask.discard(tool_name)
        logger.info(f"[DynamicRules] always_deny: {tool_name}")

    def add_always_ask(self, tool_name: str) -> None:
        """添加始终询问的工具（支持通配符 *）"""
        self._always_ask.add(tool_name)
        self._always_allow.discard(tool_name)
        self._always_deny.discard(tool_name)
        logger.info(f"[DynamicRules] always_ask: {tool_name}")

    def add_session_rule(self, tool_name: str, rule: Dict) -> None:
        """
        添加会话级临时规则

        Args:
            tool_name: 工具名称
            rule: 规则字典, 例如 {"action": "allow", "ttl": 3600}
        """
        self._session_rules[tool_name] = rule
        logger.debug(f"[DynamicRules] session_rule: {tool_name} -> {rule}")

    def clear_session_rules(self) -> None:
        """清除所有会话级临时规则"""
        self._session_rules.clear()
        logger.info("[DynamicRules] 会话规则已清除")

    def check_dynamic_rules(self, tool_name: str) -> Optional[str]:
        """
        检查动态规则

        匹配顺序:
          1. 精确匹配: always_deny -> always_allow -> always_ask
          2. 通配符匹配: 遍历规则，检查 * 模式
          3. 会话级规则: 精确匹配 _session_rules

        Args:
            tool_name: 工具名称

        Returns:
            "allow" / "deny" / "ask" / None（无匹配规则）
        """
        try:
            # 精确匹配（deny 优先级最高）
            if tool_name in self._always_deny:
                return "deny"
            if tool_name in self._always_allow:
                return "allow"
            if tool_name in self._always_ask:
                return "ask"

            # 通配符匹配
            for pattern in self._always_deny:
                if "*" in pattern and self._match_wildcard(tool_name, pattern):
                    return "deny"
            for pattern in self._always_allow:
                if "*" in pattern and self._match_wildcard(tool_name, pattern):
                    return "allow"
            for pattern in self._always_ask:
                if "*" in pattern and self._match_wildcard(tool_name, pattern):
                    return "ask"

            # 会话级规则
            if tool_name in self._session_rules:
                rule = self._session_rules[tool_name]
                action = rule.get("action")
                if action in ("allow", "deny", "ask"):
                    return action

            return None

        except Exception as e:
            logger.error(f"[DynamicRules] 规则检查异常: {e}")
            return None

    @staticmethod
    def _match_wildcard(text: str, pattern: str) -> bool:
        """
        简单通配符匹配（仅支持 * 前缀/后缀/全匹配）

        示例:
            _match_wildcard("search_character", "search_*")  -> True
            _match_wildcard("file_delete",      "*_delete")   -> True
            _match_wildcard("git_commit",       "*")          -> True
        """
        if pattern == "*":
            return True
        if pattern.startswith("*") and pattern.endswith("*"):
            return pattern[1:-1] in text
        if pattern.startswith("*"):
            return text.endswith(pattern[1:])
        if pattern.endswith("*"):
            return text.startswith(pattern[:-1])
        return text == pattern

    def get_all_rules(self) -> Dict:
        """获取所有动态规则（用于调试/展示）"""
        return {
            "always_allow": sorted(self._always_allow),
            "always_deny": sorted(self._always_deny),
            "always_ask": sorted(self._always_ask),
            "session_rules": dict(self._session_rules),
        }


# ------------------------------------------------------------
# 5. 增强版权限检查函数
# ------------------------------------------------------------

# 模块级实例（供 check_permission_enhanced 使用）
_safety_classifier: Optional[SafetyClassifier] = None
_dynamic_rules: Optional[DynamicPermissionRules] = None
_current_mode: PermissionMode = PermissionMode.DEFAULT


def check_permission_enhanced(
    tool_name: str,
    category: str = "",
    autonomous: bool = False,
    mode: PermissionMode = PermissionMode.DEFAULT,
    context: Dict = None,
) -> Dict:
    """
    增强版权限检查 — 综合权限模式 + 动态规则 + 安全分类器

    决策流程:
      1. 动态规则检查 (DynamicPermissionRules) — 最高优先级
      2. 权限模式判定 (PermissionMode)
      3. 基础权限等级 (PermissionRegistry)
      4. 安全分类器 (SafetyClassifier, 仅 AUTO 模式)

    Args:
        tool_name:  工具名称
        category:   工具分类
        autonomous: 是否为自主模式
        mode:       当前权限模式
        context:    上下文信息（可选）

    Returns:
        {
            "tool_name": str,
            "decision": "allow" | "deny" | "ask",
            "level": "READ" | "WRITE" | "DELETE" | "SYSTEM",
            "mode": str,
            "reason": str,           # PermissionDecisionReason.value
            "classifier_result": Optional[Dict],
            "needs_confirmation": bool,
        }
    """
    global _safety_classifier, _dynamic_rules

    context = context or {}

    # 默认返回结构（异常兜底）
    default_result = {
        "tool_name": tool_name,
        "decision": "deny",
        "level": PermissionRegistry.get_level(tool_name, category).name,
        "mode": mode.value,
        "reason": PermissionDecisionReason.SAFETY_CHECK.value,
        "classifier_result": None,
        "needs_confirmation": True,
    }

    try:
        # ---- 步骤 1: 动态规则检查 ----
        if _dynamic_rules is not None:
            rule_result = _dynamic_rules.check_dynamic_rules(tool_name)
            if rule_result is not None:
                level = PermissionRegistry.get_level(tool_name, category)
                return {
                    "tool_name": tool_name,
                    "decision": rule_result,
                    "level": level.name,
                    "mode": mode.value,
                    "reason": PermissionDecisionReason.RULE.value,
                    "classifier_result": None,
                    "needs_confirmation": (rule_result == "ask"),
                }

        # ---- 步骤 2: 获取基础权限等级 ----
        level = PermissionRegistry.get_level(tool_name, category)

        # ---- 步骤 3: 按权限模式决策 ----

        # BYPASS 模式: 绕过所有权限检查
        if mode == PermissionMode.BYPASS:
            return {
                "tool_name": tool_name,
                "decision": "allow",
                "level": level.name,
                "mode": mode.value,
                "reason": PermissionDecisionReason.MODE.value,
                "classifier_result": None,
                "needs_confirmation": False,
            }

        # PLAN 模式: 仅允许只读操作
        if mode == PermissionMode.PLAN:
            if level == PermissionLevel.READ:
                return {
                    "tool_name": tool_name,
                    "decision": "allow",
                    "level": level.name,
                    "mode": mode.value,
                    "reason": PermissionDecisionReason.MODE.value,
                    "classifier_result": None,
                    "needs_confirmation": False,
                }
            return {
                "tool_name": tool_name,
                "decision": "deny",
                "level": level.name,
                "mode": mode.value,
                "reason": PermissionDecisionReason.MODE.value,
                "classifier_result": None,
                "needs_confirmation": False,
            }

        # DONT_ASK 模式: 自动拒绝需要确认的操作
        if mode == PermissionMode.DONT_ASK:
            if level == PermissionLevel.READ:
                return {
                    "tool_name": tool_name,
                    "decision": "allow",
                    "level": level.name,
                    "mode": mode.value,
                    "reason": PermissionDecisionReason.MODE.value,
                    "classifier_result": None,
                    "needs_confirmation": False,
                }
            return {
                "tool_name": tool_name,
                "decision": "deny",
                "level": level.name,
                "mode": mode.value,
                "reason": PermissionDecisionReason.MODE.value,
                "classifier_result": None,
                "needs_confirmation": False,
            }

        # ACCEPT_EDITS 模式: 自动接受 READ + WRITE，DELETE/SYSTEM 仍需确认
        if mode == PermissionMode.ACCEPT_EDITS:
            if level in (PermissionLevel.READ, PermissionLevel.WRITE):
                return {
                    "tool_name": tool_name,
                    "decision": "allow",
                    "level": level.name,
                    "mode": mode.value,
                    "reason": PermissionDecisionReason.MODE.value,
                    "classifier_result": None,
                    "needs_confirmation": False,
                }
            return {
                "tool_name": tool_name,
                "decision": "ask",
                "level": level.name,
                "mode": mode.value,
                "reason": PermissionDecisionReason.MODE.value,
                "classifier_result": None,
                "needs_confirmation": True,
            }

        # BUBBLE 模式: 子 Agent 向父级请求权限（标记为 ask）
        if mode == PermissionMode.BUBBLE:
            if level == PermissionLevel.READ:
                return {
                    "tool_name": tool_name,
                    "decision": "allow",
                    "level": level.name,
                    "mode": mode.value,
                    "reason": PermissionDecisionReason.MODE.value,
                    "classifier_result": None,
                    "needs_confirmation": False,
                }
            return {
                "tool_name": tool_name,
                "decision": "ask",
                "level": level.name,
                "mode": mode.value,
                "reason": PermissionDecisionReason.ASYNC_AGENT.value,
                "classifier_result": None,
                "needs_confirmation": True,
            }

        # DEFAULT 模式: 按基础权限等级逐个判断
        if mode == PermissionMode.DEFAULT:
            needs_confirm = PermissionRegistry.needs_confirmation(
                tool_name, category, autonomous,
            )
            if not needs_confirm:
                return {
                    "tool_name": tool_name,
                    "decision": "allow",
                    "level": level.name,
                    "mode": mode.value,
                    "reason": PermissionDecisionReason.RULE.value,
                    "classifier_result": None,
                    "needs_confirmation": False,
                }
            # WRITE 级别在自主模式下需确认，交互模式放行
            if level == PermissionLevel.WRITE:
                return {
                    "tool_name": tool_name,
                    "decision": "ask",
                    "level": level.name,
                    "mode": mode.value,
                    "reason": PermissionDecisionReason.PERMISSION_PROMPT.value,
                    "classifier_result": None,
                    "needs_confirmation": True,
                }
            # DELETE / SYSTEM 始终需确认
            return {
                "tool_name": tool_name,
                "decision": "ask",
                "level": level.name,
                "mode": mode.value,
                "reason": PermissionDecisionReason.PERMISSION_PROMPT.value,
                "classifier_result": None,
                "needs_confirmation": True,
            }

        # AUTO 模式: 安全分类器智能判断
        if mode == PermissionMode.AUTO:
            if level == PermissionLevel.READ:
                return {
                    "tool_name": tool_name,
                    "decision": "allow",
                    "level": level.name,
                    "mode": mode.value,
                    "reason": PermissionDecisionReason.RULE.value,
                    "classifier_result": None,
                    "needs_confirmation": False,
                }

            # 调用安全分类器
            classifier_result = None
            if _safety_classifier is not None:
                try:
                    cr = _safety_classifier.classify(
                        tool_name, context.get("arguments", {}), context,
                    )
                    # classify 是 async，这里做同步适配
                    # 实际使用中应通过 await 调用
                    import asyncio
                    try:
                        loop = asyncio.get_running_loop()
                        # 已在事件循环中，创建 task
                        import concurrent.futures
                        # 同步包装: 使用低置信度兜底
                        classifier_result = {
                            "should_block": False,
                            "confidence": 0.4,
                            "reason": "异步分类器无法同步等待，保守处理",
                            "stage": "fast",
                        }
                    except RuntimeError:
                        # 无事件循环，直接运行
                        cr_result = asyncio.run(cr) if hasattr(cr, '__await__') else cr
                        classifier_result = {
                            "should_block": cr_result.should_block,
                            "confidence": cr_result.confidence,
                            "reason": cr_result.reason,
                            "stage": cr_result.stage,
                        }
                except Exception as clf_err:
                    logger.warning(f"[EnhancedPermission] 分类器调用异常: {clf_err}")
                    classifier_result = {
                        "should_block": False,
                        "confidence": 0.3,
                        "reason": f"分类器异常: {clf_err}",
                        "stage": "fast",
                    }

            if classifier_result:
                # 高置信度允许
                if (not classifier_result["should_block"]
                        and classifier_result["confidence"] >= 0.7):
                    return {
                        "tool_name": tool_name,
                        "decision": "allow",
                        "level": level.name,
                        "mode": mode.value,
                        "reason": PermissionDecisionReason.CLASSIFIER.value,
                        "classifier_result": classifier_result,
                        "needs_confirmation": False,
                    }
                # 高置信度阻止
                if (classifier_result["should_block"]
                        and classifier_result["confidence"] >= 0.7):
                    return {
                        "tool_name": tool_name,
                        "decision": "deny",
                        "level": level.name,
                        "mode": mode.value,
                        "reason": PermissionDecisionReason.CLASSIFIER.value,
                        "classifier_result": classifier_result,
                        "needs_confirmation": False,
                    }

            # 置信度不足，回退到逐个询问
            return {
                "tool_name": tool_name,
                "decision": "ask",
                "level": level.name,
                "mode": mode.value,
                "reason": PermissionDecisionReason.SAFETY_CHECK.value,
                "classifier_result": classifier_result,
                "needs_confirmation": True,
            }

        # 兜底: 未识别的模式，回退到基础权限检查
        needs_confirm = PermissionRegistry.needs_confirmation(
            tool_name, category, autonomous,
        )
        return {
            "tool_name": tool_name,
            "decision": "ask" if needs_confirm else "allow",
            "level": level.name,
            "mode": mode.value,
            "reason": PermissionDecisionReason.RULE.value,
            "classifier_result": None,
            "needs_confirmation": needs_confirm,
        }

    except Exception as e:
        logger.error(f"[EnhancedPermission] 权限检查异常: {e}")
        default_result["mode"] = mode.value
        return default_result


# ------------------------------------------------------------
# 6. 注册为 Agent 工具
# ------------------------------------------------------------

def _handle_permission_set_mode(arguments: Dict) -> Dict:
    """
    工具处理器: 设置权限模式

    参数:
        mode: str — 模式名称 (default/accept_edits/bypass/dont_ask/plan/auto/bubble)
    """
    global _current_mode
    try:
        mode_str = arguments.get("mode", "default")
        try:
            new_mode = PermissionMode(mode_str)
        except ValueError:
            valid_modes = [m.value for m in PermissionMode]
            return {
                "success": False,
                "error": f"无效的权限模式: {mode_str}",
                "valid_modes": valid_modes,
            }
        _current_mode = new_mode
        logger.info(f"[EnhancedPermission] 权限模式已切换: {new_mode.value}")
        return {
            "success": True,
            "mode": new_mode.value,
            "message": f"权限模式已切换为: {new_mode.value}",
        }
    except Exception as e:
        logger.error(f"[EnhancedPermission] 设置模式异常: {e}")
        return {"success": False, "error": str(e)}


def _handle_permission_add_rule(arguments: Dict) -> Dict:
    """
    工具处理器: 添加动态权限规则

    参数:
        action: str    — 规则类型 (always_allow / always_deny / always_ask)
        tool_name: str — 工具名称（支持 * 通配符）
    """
    global _dynamic_rules
    try:
        if _dynamic_rules is None:
            _dynamic_rules = DynamicPermissionRules()

        action = arguments.get("action", "")
        tool_name = arguments.get("tool_name", "")

        if not tool_name:
            return {"success": False, "error": "缺少 tool_name 参数"}

        if action == "always_allow":
            _dynamic_rules.add_always_allow(tool_name)
        elif action == "always_deny":
            _dynamic_rules.add_always_deny(tool_name)
        elif action == "always_ask":
            _dynamic_rules.add_always_ask(tool_name)
        else:
            return {
                "success": False,
                "error": f"无效的规则类型: {action}",
                "valid_actions": ["always_allow", "always_deny", "always_ask"],
            }

        return {
            "success": True,
            "action": action,
            "tool_name": tool_name,
            "message": f"已添加规则: {action} -> {tool_name}",
        }
    except Exception as e:
        logger.error(f"[EnhancedPermission] 添加规则异常: {e}")
        return {"success": False, "error": str(e)}


def _handle_permission_check_enhanced(arguments: Dict) -> Dict:
    """
    工具处理器: 增强版权限检查

    参数:
        tool_name: str  — 工具名称
        category: str   — 工具分类（可选）
        autonomous: bool — 是否自主模式（可选）
        mode: str       — 权限模式（可选）
    """
    try:
        tool_name = arguments.get("tool_name", "")
        if not tool_name:
            return {"success": False, "error": "缺少 tool_name 参数"}

        category = arguments.get("category", "")
        autonomous = arguments.get("autonomous", False)
        mode_str = arguments.get("mode", None)

        if mode_str:
            try:
                mode = PermissionMode(mode_str)
            except ValueError:
                mode = _current_mode
        else:
            mode = _current_mode

        context = arguments.get("context", {})

        result = check_permission_enhanced(
            tool_name=tool_name,
            category=category,
            autonomous=autonomous,
            mode=mode,
            context=context,
        )
        result["success"] = True
        return result

    except Exception as e:
        logger.error(f"[EnhancedPermission] 权限检查工具异常: {e}")
        return {"success": False, "error": str(e)}


def initialize_enhanced_permission_tools():
    """
    注册增强版权限工具到 AgentToolRegistry

    注册 1 个工具:
      - permission_check_enhanced:  增强版权限检查（含安全分类器）

    T-350 起**只**注册这一个。permission_set_mode / permission_add_rule 已从
    模型可调工具面退休（不进注册表，也进不了总线）：
      · 原因：模型能自己把档位调成完全权限、或给自己加白名单规则 ⇒ 权限体系自我失效
        （被管辖者改写管辖规则）。
      · 这两个能力保留给**界面**：设置页 / 权限选择器直接调本模块的
        set_permission_mode() / add_permission_rule()，不经工具总线、不经模型。
      · 模型确实需要更高权限时，正确路径是「提出请求让用户点」——
        ai_write_permission 的工单机制（DENY + pending_approval → 用户批准 → 重试）。
      · 双保险见 agent_tool_registry.MODEL_UNCALLABLE_TOOLS（register_tool 拒收
        + execute_tool 拒绝分发）。

    应在 FastAPI startup_event 中调用（在 initialize_permissions() 之后）。
    """
    global _safety_classifier, _dynamic_rules

    try:
        # 初始化模块级实例
        _safety_classifier = SafetyClassifier()
        _dynamic_rules = DynamicPermissionRules()

        # 工具 3: 增强版权限检查
        AgentToolRegistry.register_tool(
            name="permission_check_enhanced",
            description=(
                "增强版权限检查，综合安全分类器和动态规则判断工具调用是否安全。"
                "返回完整决策信息，包括 decision / level / reason / classifier_result"
            ),
            func=_handle_permission_check_enhanced,
            schema={
                "type": "object",
                "properties": {
                    "tool_name": {
                        "type": "string",
                        "description": "要检查的工具名称",
                    },
                    "category": {
                        "type": "string",
                        "description": "工具分类（可选）",
                    },
                    "autonomous": {
                        "type": "boolean",
                        "description": "是否为自主模式（默认 false）",
                    },
                    "mode": {
                        "type": "string",
                        "description": (
                            "权限模式（可选，不传则使用当前模式）。"
                            "可选: default/accept_edits/bypass/dont_ask/plan/auto/bubble"
                        ),
                    },
                    "context": {
                        "type": "object",
                        "description": "上下文信息（可选，可包含 arguments 等）",
                    },
                },
                "required": ["tool_name"],
            },
            category="permission",
        )

        logger.info(
            "[EnhancedPermission] 增强权限工具注册完成 (permission_check_enhanced)；"
            "permission_set_mode / permission_add_rule 已退休（界面走内部函数）"
        )

    except Exception as e:
        logger.error(f"[EnhancedPermission] 注册增强权限工具异常: {e}")


# ------------------------------------------------------------
# 7. 界面侧入口（不经工具总线，模型不可达）
# ------------------------------------------------------------

def set_permission_mode(mode: str) -> Dict:
    """【界面专用】切换权限模式 —— 设置页 / 权限选择器直接调本函数。

    T-350：这不是工具，不注册到 AgentToolRegistry；模型无法调用它改自己的档位。
    返回值与旧 handler 一致（{"success": bool, ...}）。
    """
    return _handle_permission_set_mode({"mode": mode})


def add_permission_rule(action: str, tool_name: str) -> Dict:
    """【界面专用】添加动态权限规则 —— 设置页 / 权限选择器直接调本函数。

    T-350：不注册到 AgentToolRegistry；模型无法给自己加白名单规则。
    """
    return _handle_permission_add_rule({"action": action, "tool_name": tool_name})


def reset_enhanced_permissions():
    """
    重置增强权限系统状态

    清除所有动态规则，恢复默认权限模式。
    用于会话结束时的清理工作。
    """
    global _current_mode, _dynamic_rules
    try:
        _current_mode = PermissionMode.DEFAULT
        if _dynamic_rules is not None:
            _dynamic_rules.clear_session_rules()
        logger.info("[EnhancedPermission] 增强权限系统已重置")
    except Exception as e:
        logger.error(f"[EnhancedPermission] 重置异常: {e}")
