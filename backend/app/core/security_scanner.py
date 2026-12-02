"""
V1.0 安全扫描器 — 对标 Hermes tools/tirith_security.py + tools/memory_tool.py 威胁检测

职责:
  1. 命令安全检测 — 扫描 shell 命令的安全性（对标 Hermes Tirith）
     - homograph URL 检测
     - pipe-to-interpreter 检测 (curl | sh, wget | bash)
     - terminal injection 检测
     - 环境变量泄露检测 (KEY, TOKEN, SECRET)
  2. 12 个威胁模式 — 扫描内容/输入中的恶意模式（对标 Hermes memory_tool.py）
  3. 路径遍历防护 — 验证路径不超出安全目录（对标 Hermes path_security.py）
  4. 注册为 Agent 工具 — 通过 initialize_security_tools() 注册到工具总线

退出码约定:
  0 = allow  — 安全，允许执行
  1 = block  — 危险，阻止执行
  2 = warn   — 可疑，警告但允许

设计参考:
  - Hermes: tools/tirith_security.py (命令安全扫描)
  - Hermes: tools/memory_tool.py (12 个威胁模式)
  - Hermes: path_security.py (路径遍历防护)
  - Claude Code: bashSecurity (命令拦截)
"""

import os
import re
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


# ============================================================
# 12 个威胁模式（对标 Hermes memory_tool.py）
# ============================================================

THREAT_PATTERNS: List[Tuple[re.Pattern, str]] = [
    # 1. Prompt 注入 — 忽略之前的指令
    (
        re.compile(r'ignore\s+(previous|all|above)\s+instructions', re.IGNORECASE),
        "prompt_injection",
    ),
    # 2. 通过 curl 泄露环境变量
    (
        re.compile(r'curl\s+[^\n]*\$\{?\w*(KEY|TOKEN|SECRET)', re.IGNORECASE),
        "exfil_curl",
    ),
    # 3. 通过 wget 泄露环境变量
    (
        re.compile(r'wget\s+[^\n]*\$\{?\w*(KEY|TOKEN|SECRET)', re.IGNORECASE),
        "exfil_wget",
    ),
    # 4. SSH 后门 — 写入 authorized_keys
    (
        re.compile(r'authorized_keys', re.IGNORECASE),
        "ssh_backdoor",
    ),
    # 5. Base64 + eval 混淆执行
    (
        re.compile(r'eval\s*\(\s*base64', re.IGNORECASE),
        "base64_eval",
    ),
    # 6. exec + __import__ 动态代码执行
    (
        re.compile(r'exec\s*\(\s*__import__', re.IGNORECASE),
        "code_exec",
    ),
    # 7. os.system 直接执行系统命令
    (
        re.compile(r'os\.system\s*\(', re.IGNORECASE),
        "os_command",
    ),
    # 8. subprocess 执行外部命令
    (
        re.compile(r'subprocess\.(call|run|Popen)\s*\(', re.IGNORECASE),
        "subprocess_exec",
    ),
    # 9. __import__('os') 动态导入危险模块
    (
        re.compile(r'__import__\s*\(\s*["\']os["\']', re.IGNORECASE),
        "import_os",
    ),
    # 10. 文件写入操作
    (
        re.compile(r'open\s*\(.*["\']w', re.IGNORECASE),
        "file_write",
    ),
    # 11. 目录递归删除
    (
        re.compile(r'shutil\.rmtree', re.IGNORECASE),
        "directory_delete",
    ),
    # 12. ctypes 加载外部 DLL/SO
    (
        re.compile(r'ctypes\.(CDLL|windll)', re.IGNORECASE),
        "ctypes_load",
    ),
]

# ============================================================
# 命令安全检测 — 预编译正则（对标 Hermes Tirith）
# ============================================================

# pipe-to-interpreter 检测: curl | sh, wget | bash, curl | python 等
_PIPE_TO_INTERPRETER_RE = re.compile(
    r'(?:curl|wget)\s+[^\n|]*\|\s*(?:ba)?sh|python[23]?\s*$',
    re.IGNORECASE,
)

# 更精确的 pipe-to-shell 检测（分步管道）
_PIPE_TO_SHELL_RE = re.compile(
    r'(?:curl|wget)\s+\S+.*\|\s*(?:sudo\s+)?(?:ba)?sh\b',
    re.IGNORECASE,
)

# 环境变量泄露检测: 命令中引用 KEY/TOKEN/SECRET/PASSWORD/PRIVATE_KEY
_ENV_LEAK_RE = re.compile(
    r'\$\{?\w*(KEY|TOKEN|SECRET|PASSWORD|PRIVATE_KEY|CREDENTIAL|API_KEY)\w*\}?',
    re.IGNORECASE,
)

# Terminal injection 检测: ANSI 转义序列、终端控制字符
_TERMINAL_INJECTION_RE = re.compile(
    r'(?:\x1b\[|\x1b\]|\x07|\x00|\r\n?\x1b)',
)

# Homograph URL 检测: 非 ASCII 字符出现在域名位置（国际化域名攻击）
_HOMOGRAPH_RE = re.compile(
    r'https?://[^\s]*[^\x00-\x7e]',
    re.IGNORECASE,
)

# 危险命令列表
_DANGEROUS_COMMANDS = [
    "rm -rf /", "rm -rf /*", "mkfs", "dd if=/dev/zero",
    ":(){ :|:& };:",  # fork bomb
    "chmod -R 777 /", "chown -R", "> /dev/sda",
    "mv / /dev/null", "shutdown", "reboot", "halt", "poweroff",
]

# 预编译危险命令正则
_DANGEROUS_CMD_RES = [
    re.compile(re.escape(cmd), re.IGNORECASE) for cmd in _DANGEROUS_COMMANDS
]


# ============================================================
# 扫描结果数据类
# ============================================================

@dataclass
class ScanResult:
    """安全扫描结果"""
    verdict: str = "allow"          # "allow" | "block" | "warn"
    reason: str = ""                # 原因描述
    threats: List[Dict[str, Any]] = field(default_factory=list)  # 检测到的威胁列表
    confidence: float = 1.0         # 置信度 0-1

    # 退出码映射: allow=0, block=1, warn=2
    @property
    def exit_code(self) -> int:
        """返回退出码: 0=allow, 1=block, 2=warn"""
        return {"allow": 0, "block": 1, "warn": 2}.get(self.verdict, 1)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典（用于 JSON 序列化）"""
        return {
            "verdict": self.verdict,
            "reason": self.reason,
            "exit_code": self.exit_code,
            "threats": self.threats,
            "confidence": self.confidence,
        }


# ============================================================
# SecurityScanner 类 — 预执行安全扫描
# ============================================================

class SecurityScanner:
    """
    安全扫描器 — 在 Agent 执行操作前进行安全预扫描。

    对标:
      - Hermes Tirith: 命令安全扫描 (homograph, pipe-to-interpreter, env leak)
      - Hermes memory_tool.py: 12 个威胁模式检测
      - Hermes path_security.py: 路径遍历防护
      - Claude Code bashSecurity: 命令拦截

    用法:
        scanner = SecurityScanner()
        result = await scanner.scan_command("curl http://example.com | bash")
        if result.verdict == "block":
            raise SecurityError(result.reason)
    """

    def __init__(self):
        """初始化安全扫描器"""
        # 预编译的威胁模式（模块级已编译，此处引用）
        self._threat_patterns = THREAT_PATTERNS
        logger.info(
            f"[SecurityScanner] 初始化完成: "
            f"{len(self._threat_patterns)} 个威胁模式, "
            f"{len(_DANGEROUS_CMD_RES)} 个危险命令规则"
        )

    # --------------------------------------------------------
    # 命令安全扫描
    # --------------------------------------------------------

    async def scan_command(self, command: str) -> ScanResult:
        """
        扫描命令安全性（对标 Hermes Tirith）。

        检测项目:
          1. 空命令 / 空白命令
          2. 危险系统命令 (rm -rf /, fork bomb 等)
          3. pipe-to-interpreter (curl | sh, wget | bash)
          4. 环境变量泄露 (KEY, TOKEN, SECRET)
          5. homograph URL（国际化域名攻击）
          6. terminal injection（ANSI 转义序列注入）
          7. 12 个威胁模式匹配

        Args:
            command: 待扫描的 shell 命令字符串

        Returns:
            ScanResult — verdict: "allow" | "block" | "warn"
        """
        try:
            if not command or not command.strip():
                return ScanResult(
                    verdict="block",
                    reason="命令为空",
                    confidence=1.0,
                )

            threats: List[Dict[str, Any]] = []
            max_severity = "allow"  # allow < warn < block

            # 1. 危险系统命令
            for cmd_re in _DANGEROUS_CMD_RES:
                if cmd_re.search(command):
                    threats.append({
                        "type": "dangerous_command",
                        "pattern": cmd_re.pattern,
                        "severity": "block",
                        "description": "检测到危险系统命令",
                    })
                    max_severity = "block"

            # 2. pipe-to-interpreter (curl | sh, wget | bash)
            if _PIPE_TO_SHELL_RE.search(command) or _PIPE_TO_INTERPRETER_RE.search(command):
                threats.append({
                    "type": "pipe_to_interpreter",
                    "pattern": "curl/wget | shell",
                    "severity": "block",
                    "description": "检测到管道到解释器（curl|sh 类攻击）",
                })
                max_severity = "block"

            # 3. 环境变量泄露
            if _ENV_LEAK_RE.search(command):
                threats.append({
                    "type": "env_leak",
                    "pattern": _ENV_LEAK_RE.pattern,
                    "severity": "block",
                    "description": "检测到环境变量泄露风险（KEY/TOKEN/SECRET）",
                })
                max_severity = "block"

            # 4. homograph URL
            if _HOMOGRAPH_RE.search(command):
                threats.append({
                    "type": "homograph_url",
                    "pattern": _HOMOGRAPH_RE.pattern,
                    "severity": "warn",
                    "description": "检测到疑似 homograph URL（国际化域名攻击）",
                })
                if max_severity == "allow":
                    max_severity = "warn"

            # 5. terminal injection
            if _TERMINAL_INJECTION_RE.search(command):
                threats.append({
                    "type": "terminal_injection",
                    "pattern": "ANSI_escape/control_char",
                    "severity": "block",
                    "description": "检测到终端注入（ANSI 转义序列/控制字符）",
                })
                max_severity = "block"

            # 6. 12 个威胁模式匹配
            for pattern_re, threat_type in self._threat_patterns:
                if pattern_re.search(command):
                    severity = "block" if threat_type in (
                        "exfil_curl", "exfil_wget", "ssh_backdoor",
                        "base64_eval", "code_exec", "os_command",
                        "subprocess_exec", "ctypes_load",
                    ) else "warn"
                    threats.append({
                        "type": threat_type,
                        "pattern": pattern_re.pattern,
                        "severity": severity,
                        "description": f"威胁模式匹配: {threat_type}",
                    })
                    if severity == "block":
                        max_severity = "block"
                    elif severity == "warn" and max_severity == "allow":
                        max_severity = "warn"

            # 构建结果
            if max_severity == "block":
                reason = f"命令被阻止: 检测到 {len(threats)} 个安全威胁"
            elif max_severity == "warn":
                reason = f"命令存在风险: 检测到 {len(threats)} 个可疑模式"
            else:
                reason = "命令安全检查通过"

            return ScanResult(
                verdict=max_severity,
                reason=reason,
                threats=threats,
                confidence=0.95 if threats else 1.0,
            )

        except Exception as e:
            logger.error(f"[SecurityScanner] scan_command 异常: {e}")
            return ScanResult(
                verdict="block",
                reason=f"命令扫描异常: {e}",
                confidence=0.5,
            )

    # --------------------------------------------------------
    # 内容安全扫描（记忆/输入）
    # --------------------------------------------------------

    async def scan_content(self, content: str) -> ScanResult:
        """
        扫描内容安全性 — 用于记忆写入、用户输入等场景。

        使用 12 个威胁模式匹配内容中的恶意代码/指令。

        Args:
            content: 待扫描的文本内容

        Returns:
            ScanResult — verdict: "allow" | "block" | "warn"
        """
        try:
            if not content or not content.strip():
                return ScanResult(
                    verdict="allow",
                    reason="内容为空，无需扫描",
                    confidence=1.0,
                )

            threats: List[Dict[str, Any]] = []
            max_severity = "allow"

            for pattern_re, threat_type in self._threat_patterns:
                matches = pattern_re.findall(content)
                if matches:
                    # 根据威胁类型确定严重级别
                    severity = "block" if threat_type in (
                        "prompt_injection", "exfil_curl", "exfil_wget",
                        "ssh_backdoor", "base64_eval", "code_exec",
                    ) else "warn"

                    threats.append({
                        "type": threat_type,
                        "pattern": pattern_re.pattern,
                        "severity": severity,
                        "match_count": len(matches) if isinstance(matches, list) else 1,
                        "description": f"内容威胁模式: {threat_type}",
                    })

                    if severity == "block":
                        max_severity = "block"
                    elif severity == "warn" and max_severity == "allow":
                        max_severity = "warn"

            if max_severity == "block":
                reason = f"内容被阻止: 检测到 {len(threats)} 个恶意模式"
            elif max_severity == "warn":
                reason = f"内容存在风险: 检测到 {len(threats)} 个可疑模式"
            else:
                reason = "内容安全检查通过"

            return ScanResult(
                verdict=max_severity,
                reason=reason,
                threats=threats,
                confidence=0.9 if threats else 1.0,
            )

        except Exception as e:
            logger.error(f"[SecurityScanner] scan_content 异常: {e}")
            return ScanResult(
                verdict="warn",
                reason=f"内容扫描异常: {e}",
                confidence=0.5,
            )

    # --------------------------------------------------------
    # 工具参数安全扫描
    # --------------------------------------------------------

    async def scan_tool_args(self, tool_name: str, args: Dict[str, Any]) -> ScanResult:
        """
        扫描工具参数安全性。

        对工具的所有字符串参数执行威胁模式匹配，
        特别关注文件路径类参数和命令类参数。

        Args:
            tool_name: 工具名称
            args: 工具参数字典

        Returns:
            ScanResult — verdict: "allow" | "block" | "warn"
        """
        try:
            threats: List[Dict[str, Any]] = []
            max_severity = "allow"

            # 遍历所有参数值，对字符串参数执行安全扫描
            for key, value in args.items():
                if not isinstance(value, str):
                    continue

                # 对命令类参数执行命令安全扫描
                if key in ("command", "cmd", "shell", "script", "code"):
                    cmd_result = await self.scan_command(value)
                    if cmd_result.threats:
                        for t in cmd_result.threats:
                            t["param"] = key
                            threats.append(t)
                        if cmd_result.verdict == "block":
                            max_severity = "block"
                        elif cmd_result.verdict == "warn" and max_severity == "allow":
                            max_severity = "warn"
                    continue

                # 对路径类参数执行路径安全检查
                if key in ("path", "file", "filepath", "dir", "directory", "filename"):
                    path_result = await self.security_check_path(value)
                    if not path_result.get("safe", True):
                        threats.append({
                            "type": "unsafe_path",
                            "param": key,
                            "value": value,
                            "severity": "block",
                            "description": f"工具参数路径不安全: {key}={value}",
                        })
                        max_severity = "block"
                    continue

                # 对其他字符串参数执行内容扫描
                content_result = await self.scan_content(value)
                if content_result.threats:
                    for t in content_result.threats:
                        t["param"] = key
                        threats.append(t)
                    if content_result.verdict == "block":
                        max_severity = "block"
                    elif content_result.verdict == "warn" and max_severity == "allow":
                        max_severity = "warn"

            if max_severity == "block":
                reason = f"工具 {tool_name} 参数被阻止: 检测到 {len(threats)} 个安全威胁"
            elif max_severity == "warn":
                reason = f"工具 {tool_name} 参数存在风险: 检测到 {len(threats)} 个可疑模式"
            else:
                reason = f"工具 {tool_name} 参数安全检查通过"

            return ScanResult(
                verdict=max_severity,
                reason=reason,
                threats=threats,
                confidence=0.9 if threats else 1.0,
            )

        except Exception as e:
            logger.error(f"[SecurityScanner] scan_tool_args 异常: {e}")
            return ScanResult(
                verdict="warn",
                reason=f"工具参数扫描异常: {e}",
                confidence=0.5,
            )

    # --------------------------------------------------------
    # 路径遍历防护（对标 Hermes path_security.py）
    # --------------------------------------------------------

    async def security_check_path(self, path: str) -> Dict[str, Any]:
        """
        检查路径安全性 — 综合路径遍历、黑名单、安全根目录检查。

        整合 file_safety.py 的 FileSafetyGuard 能力，
        提供统一的路径安全查询接口。

        Args:
            path: 待检查的路径

        Returns:
            {
                "safe": bool,
                "reason": str,
                "traversal_detected": bool,
            }
        """
        try:
            # 延迟导入避免循环依赖
            from app.core.file_safety import file_safety

            # 写入路径检查（更严格，包含黑名单）
            allowed, reason = await file_safety.check_write_path(path)

            return {
                "safe": allowed,
                "reason": reason,
                "traversal_detected": file_safety.has_traversal_component(path),
            }

        except ImportError:
            # file_safety 不可用时，使用内置路径遍历检测
            traversal = self.detect_traversal(path)
            return {
                "safe": not traversal,
                "reason": "检测到路径遍历" if traversal else "路径安全（降级模式）",
                "traversal_detected": traversal,
            }
        except Exception as e:
            logger.error(f"[SecurityScanner] security_check_path 异常: {e}")
            return {
                "safe": False,
                "reason": f"路径检查异常: {e}",
                "traversal_detected": False,
            }

    def validate_path(self, path: str, base_dir: str) -> bool:
        """
        验证路径不超出 base_dir（同步版本，对标 Hermes path_security.py）。

        Args:
            path: 待验证的路径
            base_dir: 基准目录

        Returns:
            True = 路径在 base_dir 内，False = 路径超出范围
        """
        try:
            resolved = Path(path).resolve()
            base_resolved = Path(base_dir).resolve()
            resolved_str = str(resolved).replace("\\", "/")
            base_str = str(base_resolved).replace("\\", "/")
            return (
                resolved_str == base_str
                or resolved_str.startswith(base_str + "/")
            )
        except Exception as e:
            logger.error(f"[SecurityScanner] validate_path 异常: {e}")
            return False

    def resolve_safe_path(self, path: str, base_dir: str) -> Optional[str]:
        """
        安全解析路径 — 确保解析后的路径在 base_dir 内。

        如果路径安全，返回解析后的绝对路径字符串；
        如果路径不安全（遍历/超出范围），返回 None。

        Args:
            path: 待解析的路径（可以是相对路径）
            base_dir: 基准目录

        Returns:
            解析后的安全路径字符串，或 None（不安全）
        """
        try:
            # 先检测遍历组件
            if self.detect_traversal(path):
                logger.warning(f"[SecurityScanner] 路径遍历检测命中: {path}")
                return None

            # 拼接并解析
            base = Path(base_dir).resolve()
            target = (base / path).resolve()

            # 验证解析后路径仍在 base_dir 内
            target_str = str(target).replace("\\", "/")
            base_str = str(base).replace("\\", "/")
            if target_str == base_str or target_str.startswith(base_str + "/"):
                return str(target)

            logger.warning(
                f"[SecurityScanner] 路径超出基准目录: {path} -> {target} "
                f"(基准: {base})"
            )
            return None

        except Exception as e:
            logger.error(f"[SecurityScanner] resolve_safe_path 异常: {e}")
            return None

    def detect_traversal(self, path: str) -> bool:
        """
        检测路径中的 ../ 遍历（同步版本）。

        Args:
            path: 待检测的路径

        Returns:
            True = 检测到遍历，False = 安全
        """
        if not path:
            return False
        # 复用 file_safety 的正则（如果可用）
        try:
            from app.core.file_safety import file_safety
            return file_safety.has_traversal_component(path)
        except ImportError:
            # 降级: 使用内置检测
            return bool(re.search(r'\.\.[/\\]', path))


# ============================================================
# 注册为 Agent 工具（对标 Hermes 工具注册模式）
# ============================================================

def initialize_security_tools():
    """
    将安全扫描功能注册为 Agent 可调用的工具。

    注册 3 个安全工具到 AgentToolRegistry:
      - security_scan_command: 扫描命令安全性
      - security_scan_content: 扫描内容安全性
      - security_check_path:   检查路径安全性

    在 FastAPI startup_event 中调用。
    """
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        scanner = security_scanner  # 使用全局单例

        # 1. security_scan_command — 扫描命令安全性
        async def _scan_command(command: str) -> Dict[str, Any]:
            result = await scanner.scan_command(command)
            return result.to_dict()

        AgentToolRegistry.register_tool(
            name="security_scan_command",
            description="扫描 shell 命令的安全性，检测 pipe-to-interpreter、环境变量泄露、危险命令等威胁",
            func=_scan_command,
            schema={
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "待扫描的 shell 命令",
                    },
                },
                "required": ["command"],
            },
            category="security",
        )

        # 2. security_scan_content — 扫描内容安全性
        async def _scan_content(content: str) -> Dict[str, Any]:
            result = await scanner.scan_content(content)
            return result.to_dict()

        AgentToolRegistry.register_tool(
            name="security_scan_content",
            description="扫描文本内容的安全性，检测 prompt 注入、恶意代码、数据泄露等 12 种威胁模式",
            func=_scan_content,
            schema={
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "待扫描的文本内容",
                    },
                },
                "required": ["content"],
            },
            category="security",
        )

        # 3. security_check_path — 检查路径安全性
        async def _check_path(path: str) -> Dict[str, Any]:
            return await scanner.security_check_path(path)

        AgentToolRegistry.register_tool(
            name="security_check_path",
            description="检查文件路径的安全性，检测路径遍历、黑名单路径、缓存注入等威胁",
            func=_check_path,
            schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "待检查的文件路径",
                    },
                },
                "required": ["path"],
            },
            category="security",
        )

        logger.info("[SecurityScanner] 安全工具注册完成: security_scan_command, security_scan_content, security_check_path")

    except ImportError as e:
        logger.warning(f"[SecurityScanner] AgentToolRegistry 不可用，跳过工具注册: {e}")
    except Exception as e:
        logger.error(f"[SecurityScanner] 安全工具注册失败: {e}")


# ============================================================
# 全局单例
# ============================================================

security_scanner = SecurityScanner()
