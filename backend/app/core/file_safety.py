"""
V1.0 文件安全系统 — 对标 Hermes agent/file_safety.py + Claude Code bashSecurity + OpenClaw 主机环境安全

职责:
  1. 写入路径黑名单 — 阻止对系统关键文件的写入（对标 Hermes 17 个精确路径）
  2. 目录前缀黑名单 — 阻止对敏感目录的访问（对标 Hermes 9 个敏感目录）
  3. 缓存注入防护 — 阻止读取 Agent 内部缓存文件，防止 prompt injection（对标 Hermes）
  4. 安全根目录 — 通过环境变量限制写入范围（对标 Hermes HERMES_WRITE_SAFE_ROOT）
  5. 路径遍历检测 — 检测 ../ 等路径遍历攻击

设计参考:
  - Hermes: agent/file_safety.py (WRITE_DENIED_PATHS, DENIED_DIR_PREFIXES, HERMES_WRITE_SAFE_ROOT)
  - Claude Code: bashSecurity (命令安全拦截)
  - OpenClaw: 主机环境安全 (路径沙箱)
"""

import os
import re
import logging
from pathlib import Path
from typing import List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


# ============================================================
# 写入黑名单 — 17 个精确路径（对标 Hermes）
# ============================================================

WRITE_DENIED_PATHS: List[str] = [
    ".ssh/authorized_keys",      # SSH 授权密钥
    ".ssh/id_rsa",               # RSA 私钥
    ".ssh/id_ed25519",           # Ed25519 私钥
    ".aws/credentials",          # AWS 凭证
    ".gnupg/",                   # GPG 密钥环
    ".kube/config",              # Kubernetes 配置
    ".docker/config.json",       # Docker 凭证配置
    ".env",                      # 环境变量文件（含密钥）
    ".bashrc",                   # Bash 启动脚本
    ".zshrc",                    # Zsh 启动脚本
    ".profile",                  # Shell Profile
    ".gitconfig",                # Git 全局配置
    "/etc/sudoers",              # sudo 权限配置
    "/etc/passwd",               # 用户账户信息
    "/etc/shadow",               # 用户密码哈希
    "/etc/hosts",                # 主机名映射
    "npmrc",                     # npm 凭证配置（.npmrc）
]

# ============================================================
# 目录前缀黑名单 — 9 个敏感目录（对标 Hermes）
# ============================================================

DENIED_DIR_PREFIXES: List[str] = [
    ".ssh/",                     # SSH 配置与密钥
    ".aws/",                     # AWS 凭证与配置
    ".gnupg/",                   # GPG 密钥环
    ".kube/",                    # Kubernetes 配置
    ".docker/",                  # Docker 配置
    ".config/gcloud/",           # Google Cloud 配置
    ".azure/",                   # Azure 配置
    ".gcp/",                     # GCP 配置
    ".terraform/",               # Terraform 状态
]

# ============================================================
# 缓存注入防护 — 阻止读取 Agent 内部缓存文件（对标 Hermes）
# ============================================================

# 阻止读取的路径模式（防止 prompt injection 通过缓存文件传播）
CACHE_INJECTION_PATTERNS: List[str] = [
    ".checkpoints/",             # Agent 检查点文件
    "tool_audit",                # 工具审计数据库文件
    ".agent_cache/",             # Agent 内部缓存
    ".memory_store/",            # Agent 记忆存储
    ".injection_buffer/",        # 注入缓冲区
]

# 预编译缓存注入正则
_CACHE_INJECTION_RE = [
    re.compile(re.escape(p), re.IGNORECASE) for p in CACHE_INJECTION_PATTERNS
]

# ============================================================
# 路径遍历检测 — 预编译正则（对标 Hermes path_security.py）
# ============================================================

# 匹配路径遍历组件: ../ 或 ..\ 或 URL 编码变体
_TRAVERSAL_RE = re.compile(
    r'(?:\.\./|\.\.\\|%2e%2e%2f|%2e%2e/|\.\.%2f|%2e%2e%5c)',
    re.IGNORECASE,
)

# 匹配空字节注入（null byte injection）
_NULL_BYTE_RE = re.compile(r'\x00')


# ============================================================
# FileSafetyGuard 类
# ============================================================

class FileSafetyGuard:
    """
    文件安全守卫 — 统一管理文件读写安全检查。

    对标:
      - Hermes HERMES_WRITE_SAFE_ROOT: 通过环境变量 NOVEL_WRITE_SAFE_ROOT 限制写入范围
      - Hermes file_safety.py: 写入黑名单 + 目录前缀黑名单
      - Claude Code bashSecurity: 路径安全检查
      - OpenClaw: 主机环境路径沙箱

    用法:
        guard = FileSafetyGuard()
        ok, reason = guard.check_write_path("/some/path")
        if not ok:
            raise PermissionError(reason)
    """

    def __init__(self, safe_root: Optional[str] = None):
        """
        初始化文件安全守卫。

        Args:
            safe_root: 安全写入根目录。
                       优先使用参数，其次读取环境变量 NOVEL_WRITE_SAFE_ROOT，
                       最后默认为 None（不限制根目录，仅使用黑名单）。
        """
        self._safe_root: Optional[Path] = None

        # 确定安全根目录
        root_str = safe_root or os.environ.get("NOVEL_WRITE_SAFE_ROOT")
        if root_str:
            self._safe_root = Path(root_str).resolve()
            logger.info(f"[FileSafety] 安全写入根目录: {self._safe_root}")
        else:
            logger.info("[FileSafety] 未配置安全写入根目录，仅使用黑名单防护")

        # 预构建黑名单集合（规范化路径片段，用于快速匹配）
        self._denied_exact: Set[str] = set()
        self._denied_suffixes: List[str] = []
        for p in WRITE_DENIED_PATHS:
            normalized = p.replace("\\", "/").lower()
            self._denied_exact.add(normalized)
            # 同时记录不含前导路径的部分，用于后缀匹配
            if "/" in normalized:
                self._denied_suffixes.append(normalized)

        self._denied_prefixes: List[str] = [
            p.replace("\\", "/").lower() for p in DENIED_DIR_PREFIXES
        ]

    # --------------------------------------------------------
    # 写入路径检查
    # --------------------------------------------------------

    async def check_write_path(self, path: str) -> Tuple[bool, str]:
        """
        检查写入路径是否安全。

        检查顺序:
          1. 空字节注入检测
          2. 路径遍历检测
          3. 精确路径黑名单匹配
          4. 目录前缀黑名单匹配
          5. 安全根目录范围验证（如已配置）

        Args:
            path: 待检查的文件路径（字符串）

        Returns:
            (allowed, reason) — allowed=True 表示安全，False 表示被拒绝
        """
        try:
            if not path or not path.strip():
                return False, "路径为空"

            # 1. 空字节注入
            if self._has_null_byte(path):
                return False, f"检测到空字节注入: {repr(path)}"

            # 2. 路径遍历
            if self.has_traversal_component(path):
                return False, f"检测到路径遍历组件: {path}"

            # 规范化路径（统一分隔符 + 小写）
            normalized = path.replace("\\", "/").lower()
            # 去掉前导斜杠用于后缀匹配
            normalized_stripped = normalized.lstrip("/")

            # 3. 精确路径黑名单
            for denied in self._denied_exact:
                denied_stripped = denied.lstrip("/")
                # 精确匹配: 路径以黑名单条目结尾，或路径中包含该条目
                if (normalized_stripped == denied_stripped
                        or normalized_stripped.endswith("/" + denied_stripped)):
                    return False, f"写入路径命中黑名单: {denied}"

            # 4. 目录前缀黑名单
            for prefix in self._denied_prefixes:
                if prefix in normalized_stripped:
                    return False, f"写入路径命中敏感目录前缀: {prefix}"

            # 5. 安全根目录验证
            if self._safe_root is not None:
                within = await self.validate_within_dir(path, [str(self._safe_root)])
                if not within:
                    return False, (
                        f"写入路径超出安全根目录: {path} "
                        f"(允许范围: {self._safe_root})"
                    )

            return True, "写入路径安全"

        except Exception as e:
            logger.error(f"[FileSafety] check_write_path 异常: {e}")
            # 优雅降级: 异常时拒绝（安全优先）
            return False, f"路径检查异常: {e}"

    # --------------------------------------------------------
    # 读取路径检查
    # --------------------------------------------------------

    async def check_read_path(self, path: str) -> Tuple[bool, str]:
        """
        检查读取路径是否安全。

        除了包含写入检查的路径遍历和空字节检测外，
        还额外检查缓存注入防护（对标 Hermes memory_tool.py 威胁检测）。

        Args:
            path: 待检查的文件路径（字符串）

        Returns:
            (allowed, reason) — allowed=True 表示安全，False 表示被拒绝
        """
        try:
            if not path or not path.strip():
                return False, "路径为空"

            # 1. 空字节注入
            if self._has_null_byte(path):
                return False, f"检测到空字节注入: {repr(path)}"

            # 2. 路径遍历
            if self.has_traversal_component(path):
                return False, f"检测到路径遍历组件: {path}"

            # 3. 缓存注入防护 — 阻止读取 Agent 内部缓存文件
            normalized = path.replace("\\", "/")
            for pattern_re in _CACHE_INJECTION_RE:
                if pattern_re.search(normalized):
                    return False, f"检测到缓存注入风险，禁止读取: {path}"

            # 4. 安全根目录验证（读取也受限制）
            if self._safe_root is not None:
                within = await self.validate_within_dir(path, [str(self._safe_root)])
                if not within:
                    return False, (
                        f"读取路径超出安全根目录: {path} "
                        f"(允许范围: {self._safe_root})"
                    )

            return True, "读取路径安全"

        except Exception as e:
            logger.error(f"[FileSafety] check_read_path 异常: {e}")
            return False, f"路径检查异常: {e}"

    # --------------------------------------------------------
    # 目录范围验证
    # --------------------------------------------------------

    async def validate_within_dir(
        self, path: str, allowed_dirs: List[str]
    ) -> bool:
        """
        验证路径是否在允许的目录范围内。

        将路径 resolve 后检查是否以某个允许目录为前缀。

        Args:
            path: 待验证的路径
            allowed_dirs: 允许的目录列表（绝对路径）

        Returns:
            True = 在允许范围内，False = 超出范围
        """
        try:
            resolved = Path(path).resolve()
            resolved_str = str(resolved).replace("\\", "/").lower()

            for allowed in allowed_dirs:
                allowed_resolved = Path(allowed).resolve()
                allowed_str = str(allowed_resolved).replace("\\", "/").lower()
                # 确保是目录前缀匹配（避免 /foo/bar 匹配 /foo/barbaz）
                if (resolved_str == allowed_str
                        or resolved_str.startswith(allowed_str + "/")):
                    return True

            return False

        except Exception as e:
            logger.error(f"[FileSafety] validate_within_dir 异常: {e}")
            return False

    # --------------------------------------------------------
    # 路径遍历检测
    # --------------------------------------------------------

    def has_traversal_component(self, path: str) -> bool:
        """
        检测路径是否包含遍历组件（../ 或其变体）。

        支持检测:
          - 标准遍历: ../  ..\\
          - URL 编码: %2e%2e%2f  %2e%2e/  ..%2f  %2e%2e%5c
          - 空字节: \\x00

        Args:
            path: 待检测的路径字符串

        Returns:
            True = 检测到遍历组件，False = 安全
        """
        if not path:
            return False
        return bool(_TRAVERSAL_RE.search(path))

    # --------------------------------------------------------
    # 空字节检测（内部方法）
    # --------------------------------------------------------

    @staticmethod
    def _has_null_byte(path: str) -> bool:
        """检测路径中是否包含空字节（null byte injection）"""
        return bool(_NULL_BYTE_RE.search(path))

    # --------------------------------------------------------
    # 状态报告
    # --------------------------------------------------------

    def get_status(self) -> dict:
        """获取文件安全守卫状态（用于调试/监控）"""
        return {
            "safe_root": str(self._safe_root) if self._safe_root else None,
            "write_denied_count": len(WRITE_DENIED_PATHS),
            "dir_prefix_denied_count": len(DENIED_DIR_PREFIXES),
            "cache_injection_pattern_count": len(CACHE_INJECTION_PATTERNS),
            "env_safe_root": os.environ.get("NOVEL_WRITE_SAFE_ROOT"),
        }


# ============================================================
# 全局单例
# ============================================================

file_safety = FileSafetyGuard()
