"""
backend/app/core/terminal_security.py — 终端安全与命令风险分级引擎
对标 VS Code (Workspace Trust) / Claude Code (Command Sandboxing) 规范
"""

import re
import shlex
from enum import Enum
from pathlib import Path
from typing import Optional, Tuple


class CommandRiskLevel(str, Enum):
    """终端命令风险等级"""
    SAFE_READ = "SAFE_READ"              # 只读/探测型命令（git status, dir, pytest, --version 等）
    WORKSPACE_MUTATE = "WORKSPACE_MUTATE"  # 工作区变更型命令（npm install, build, python 脚本执行等）
    DESTRUCTIVE_BLOCK = "DESTRUCTIVE_BLOCK"  # 高危系统破坏型命令（磁盘格式化, 关机, 破坏性删除系统盘等）


# 高危破坏性黑名单模式（不区分大小写，全通道严格拦截）
_DESTRUCTIVE_PATTERNS = [
    r"rm\s+-rf\s+/",
    r"rm\s+-rf\s+/\*",
    r"format\s+[a-z]:",
    r"del\s+.*[c-z]:[\\/]",
    r"del\s+/f\s+/s\s+/q\s+c:",
    r"del\s+/s\s+/q\s+c:",
    r"shutdown(\s+.*|$)",
    r"reg\s+delete",
    r"reg\s+add",
    r"mkfs",
    r"dd\s+if=",
    r":\(\)\{.*\}",  # fork bomb
    r"chmod\s+777\s+/",
    r"taskkill\s+/f\s+/im\s+(explorer|csrss|smss|wininit|services|lsass)\.exe",
    r"set-executionpolicy\s+unrestricted",
    r"remove-item\s+.*-recurse.*-force.*[c-z]:",
]

# 系统关键目录写操作模式（del/rd/erase/remove-item 等指向系统目录即拦截，全通道不可关闭）
_SYSTEM_DIR_DESTRUCTIVE_PATTERNS = [
    r"(?:del|erase|rd|rmdir|remove-item|\bri)\s+[^&|;]*[c-z]:[\\/]+windows\b",
    r"(?:del|erase|rd|rmdir|remove-item|\bri)\s+[^&|;]*system32",
    r"(?:del|erase|rd|rmdir|remove-item|\bri)\s+[^&|;]*[c-z]:[\\/]+program\s+files",
    r"(?:del|erase|rd|rmdir|remove-item|\bri)\s+[^&|;]*programdata",
    r"(?:del|erase|rd|rmdir|remove-item|\bri)\s+[^&|;]*\.ssh",
    r"(?:move|mv|ren|rename)\s+[^&|;]*[c-z]:[\\/]+windows\b",
]

_COMPILED_DESTRUCTIVE = [re.compile(p, re.IGNORECASE) for p in _DESTRUCTIVE_PATTERNS]
_COMPILED_SYSTEM_DIR = [re.compile(p, re.IGNORECASE) for p in _SYSTEM_DIR_DESTRUCTIVE_PATTERNS]

# 命令文本中提取盘符绝对路径 token（含引号包裹形式）
_ABS_PATH_TOKEN_RE = re.compile(r'[c-z]:[\\/][^\s"&|;<>]*', re.IGNORECASE)

# 只读探测型命令白名单（前缀或参数匹配）
_SAFE_READ_COMMANDS = {
    "pwd", "dir", "ls", "echo", "where", "which", "type", "cat",
    "head", "tail", "more", "findstr", "grep",
}

_SAFE_GIT_SUBCOMMANDS = {
    "status", "diff", "log", "show", "branch", "tag", "rev-parse",
    "remote", "describe", "config --get", "version",
}


def classify_command(command: str) -> Tuple[CommandRiskLevel, str]:
    """
    对终端命令行进行静态安全与风险分类。
    
    返回: (CommandRiskLevel, 判定理由)
    """
    if not command or not command.strip():
        return CommandRiskLevel.SAFE_READ, "空命令"

    cmd_clean = command.strip()

    # 1. 检测高危系统破坏模式
    for pattern in _COMPILED_DESTRUCTIVE:
        if pattern.search(cmd_clean):
            return CommandRiskLevel.DESTRUCTIVE_BLOCK, f"检测到高危系统破坏模式: {pattern.pattern}"

    # 1.5 检测系统关键目录写操作（完全权限下同样拦截，对标 Trae SOS / Claude Code bypass 仍 deny）
    for pattern in _COMPILED_SYSTEM_DIR:
        if pattern.search(cmd_clean):
            return CommandRiskLevel.DESTRUCTIVE_BLOCK, f"检测到针对系统关键目录的破坏性写操作: {pattern.pattern}"

    # 2. 分解命令行 token
    parts = cmd_clean.split()
    if not parts:
        return CommandRiskLevel.SAFE_READ, "空命令"

    first_token = parts[0].lower().replace(".exe", "").replace(".cmd", "").replace(".bat", "")
    
    # 路径形式的第一 token（如 ./pytest 或 python.exe）
    if "/" in first_token or "\\" in first_token:
        first_token = Path(first_token).name.lower().replace(".exe", "").replace(".cmd", "").replace(".bat", "")

    # 检测版本探测
    if len(parts) == 2 and parts[1].lower() in ("-v", "--version", "-version", "/?"):
        return CommandRiskLevel.SAFE_READ, f"版本或环境探测 ({parts[0]} {parts[1]})"

    # 检测只读基础命令
    if first_token in _SAFE_READ_COMMANDS:
        return CommandRiskLevel.SAFE_READ, f"只读系统基础命令 ({first_token})"

    # 检测 Git 命令
    if first_token == "git":
        if len(parts) >= 2:
            sub = parts[1].lower()
            if sub in _SAFE_GIT_SUBCOMMANDS:
                return CommandRiskLevel.SAFE_READ, f"Git 只读查询 (git {sub})"
            # 常见只读参数 (git diff --stat, git log -n 5)
            if any(sub.startswith(s) for s in ("diff", "log", "status", "branch")):
                return CommandRiskLevel.SAFE_READ, f"Git 只读查询 (git {sub})"
        return CommandRiskLevel.WORKSPACE_MUTATE, "Git 变更命令"

    # 检测质量自检与测试命令
    if first_token in ("pytest", "vitest", "jest"):
        return CommandRiskLevel.SAFE_READ, f"测试与质量验证 ({first_token})"

    if first_token == "npx" and len(parts) >= 2 and parts[1].lower() == "tsc":
        if "--noemit" in cmd_clean.lower():
            return CommandRiskLevel.SAFE_READ, "TypeScript 静态类型检查"

    if first_token == "python" or first_token == "python3":
        if len(parts) >= 2 and ("verify_logic.py" in parts[1].lower() or "verify_system.py" in parts[1].lower()):
            return CommandRiskLevel.SAFE_READ, f"系统自检脚本 ({parts[1]})"
        if len(parts) >= 3 and parts[1].lower() == "-m" and parts[2].lower() in ("pytest", "unittest"):
            return CommandRiskLevel.SAFE_READ, f"Python 单元测试 (python -m {parts[2]})"

    if first_token == "npm" and len(parts) >= 2 and parts[1].lower() in ("test", "run test"):
        return CommandRiskLevel.SAFE_READ, "npm 测试脚本"

    # 3. 默认为工作区修改型操作
    return CommandRiskLevel.WORKSPACE_MUTATE, f"工作区常规命令或脚本执行 ({first_token})"


def parse_cd_target(command: str) -> Optional[str]:
    """
    解析终端命令中的受控 cd / Set-Location 目录切换目标。
    仅当单条命令为独立的 cd 指令时返回目标路径字符串，不支持带管道/链式命令的暗度陈仓。
    
    例如:
      'cd ui-frontend'       -> 'ui-frontend'
      'cd ..'                -> '..'
      'cd "D:/project"'      -> 'D:/project'
      'cd /d "D:/project"'   -> 'D:/project'
      'cd'                   -> '.'
      'Set-Location src'     -> 'src'
      'cd foo && npm run'    -> None (混合命令不单独走 cd 状态机)
    """
    if not command:
        return None

    raw = command.strip()
    
    # 含有连接符 && || ; | 则说明是复合命令，交给 shell 处理
    if any(sep in raw for sep in ("&&", "||", ";", "|")):
        return None

    lower = raw.lower()

    if lower in ("cd", "cd.", "cd .", "pwd"):
        return "."

    target = None
    if lower.startswith("cd ") or lower.startswith("cd\t"):
        target = raw[3:].strip()
        # Windows cmd: cd /d "..."
        if target.lower().startswith("/d "):
            target = target[3:].strip()
    elif lower.startswith("set-location ") or lower.startswith("set-location\t"):
        target = raw[13:].strip()

    if target is None:
        return None

    # 去除外层引号
    if (target.startswith('"') and target.endswith('"')) or (target.startswith("'") and target.endswith("'")):
        target = target[1:-1].strip()

    return target


def find_protected_target(command: str, include_protected_dirs: bool = True) -> Optional[str]:
    """
    扫描命令文本中的盘符绝对路径 token，若命中系统关键目录保护清单或凭据敏感文件，
    返回拦截原因（用于全通道强制保护，任何权限档位均不可关闭）。

    与 classify_command() 的正则黑名单互补：黑名单覆盖已知破坏模式，
    本函数兜底覆盖 copy/echo>/tar 等任意写入系统目录的命令形态。

    include_protected_dirs=False 时仅检查凭据/密钥类敏感文件
    （用于只读命令：允许浏览系统目录，但仍禁止触碰凭据文件）。
    """
    if not command or not command.strip():
        return None

    # 延迟导入避免循环依赖（paths.py 不依赖本模块）
    from app.core.paths import is_protected_system_path, is_sensitive_file

    for match in _ABS_PATH_TOKEN_RE.finditer(command):
        token = match.group(0).strip().strip('"').strip("'")
        if not token:
            continue
        if include_protected_dirs:
            hit_protected, reason_protected = is_protected_system_path(token)
            if hit_protected:
                return reason_protected
        hit_sensitive, reason_sensitive = is_sensitive_file(token)
        if hit_sensitive:
            return reason_sensitive
    return None
