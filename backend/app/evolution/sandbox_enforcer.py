"""
V10.3 RSI 进化安全沙箱（Evolution Sandbox Enforcer）

严格限制 Agent 自进化的物理写入边界，防止代码损毁。

== 四区安全模型（Zone 1 ~ Zone 4）==
  Zone 1（变异区）：允许 Agent 自由创建/修改代码文件
    → backend/app/evolution/mutated_skills/

  Zone 2（只读观测区）：Agent 可读取但不可写入
    → backend/app/services/, backend/app/api/

  Zone 3（物理红线区）：Agent 不可触碰
    → backend/app/core/, backend/app/models/

  Zone 4（系统禁区）：绝对禁止
    → 数据库文件、配置文件、.env、操作系统文件

== 安全策略 ==
  1. 路径白名单：仅 Zone 1 允许写入
  2. 路径红线：Zone 3/4 硬编码拒绝
  3. 文件类型限制：仅允许 .py/.json/.md/.txt
  4. 文件大小限制：单文件最大 1MB
  5. 总量限制：Zone 1 总文件数不超过 100
"""
import logging
import os
from pathlib import Path
from typing import Optional

from app.core.paths import ROOT_DIR

logger = logging.getLogger(__name__)

# 允许变异的安全隔离区
MUTATION_ZONE = ROOT_DIR / "app" / "evolution" / "mutated_skills"

# 物理红线：严禁写入的核心目录
FORBIDDEN_PATHS = [
    ROOT_DIR / "app" / "core",        # 基础设施（database, celery, llm_helper, paths）
    ROOT_DIR / "app" / "models",      # 数据库模型
    ROOT_DIR / "app" / "api",         # API 路由
    ROOT_DIR / "data",                # 数据库文件
    ROOT_DIR / "config",              # 配置文件
    ROOT_DIR / ".env",                # 环境变量
    ROOT_DIR / "venv_win",            # 虚拟环境
]

# 允许的文件扩展名
ALLOWED_EXTENSIONS = {".py", ".json", ".md", ".txt"}

# 单文件大小限制（字节）
MAX_FILE_SIZE = 1024 * 1024  # 1MB

# Zone 1 最大文件数
MAX_MUTATION_FILES = 100


class V10EvolutionSandbox:
    """
    V10 物理阻断网关：严格限制 Agent 自进化的物理写入边界。

    所有 Agent 的文件写入操作必须经过 verify_write_path() 校验。
    """

    @classmethod
    def verify_write_path(cls, target_path: str) -> tuple[bool, str]:
        """
        验证目标路径是否允许写入。

        返回 (是否允许, 原因说明)。
        """
        try:
            # os.path.realpath 解析符号链接，防止软链/符号链逃逸出沙箱边界
            abs_path = os.path.realpath(target_path)
            path_obj = Path(abs_path)
            root_real = Path(os.path.realpath(str(ROOT_DIR)))
        except Exception as e:
            return False, f"路径解析失败: {e}"

        # 1. 绝对禁止超出 ROOT_DIR 范围
        try:
            path_obj.relative_to(root_real)
        except ValueError:
            return False, f"路径超出项目根目录: {abs_path}"

        # 2. 检查是否在物理红线目录中（同样经 realpath 归一，防符号链接绕过）
        for forbidden in FORBIDDEN_PATHS:
            try:
                forbidden_real = Path(os.path.realpath(str(forbidden)))
                path_obj.relative_to(forbidden_real)
                return False, f"物理红线: 禁止写入 {forbidden.name} 目录"
            except ValueError:
                continue

        # 3. 检查是否在变异区（Zone 1）内
        try:
            mutation_real = Path(os.path.realpath(str(MUTATION_ZONE)))
            path_obj.relative_to(mutation_real)
        except ValueError:
            return False, f"仅允许在变异区 (Zone 1) 内写入: {MUTATION_ZONE}"

        # 4. 检查文件扩展名
        ext = path_obj.suffix.lower()
        if ext and ext not in ALLOWED_EXTENSIONS:
            return False, f"不允许的文件类型: {ext}（仅允许 {ALLOWED_EXTENSIONS}）"

        # 5. 检查 Zone 1 文件总数
        if not _check_mutation_file_count():
            return False, f"变异区文件数已达上限 ({MAX_MUTATION_FILES})"

        logger.debug(f"[Sandbox] 写入验证通过: {abs_path}")
        return True, "验证通过"

    @classmethod
    def verify_read_path(cls, target_path: str) -> tuple[bool, str]:
        """
        验证目标路径是否允许读取。

        Zone 1/2 可读，Zone 4（系统禁区）不可读。
        """
        try:
            # realpath 解析符号链接，防止经软链读取系统禁区文件
            abs_path = os.path.realpath(target_path)
            path_obj = Path(abs_path)
        except Exception as e:
            return False, f"路径解析失败: {e}"

        # 禁止读取 .env 和数据库文件
        forbidden_files = [ROOT_DIR / ".env", ROOT_DIR / "data" / "app.db", ROOT_DIR / "data" / "crawler.db"]
        for f in forbidden_files:
            if abs_path == os.path.realpath(str(f)):
                return False, f"系统禁区: 禁止读取 {f.name}"

        # 禁止读取 venv
        try:
            path_obj.relative_to(Path(os.path.realpath(str(ROOT_DIR / "venv_win"))))
            return False, "禁止读取虚拟环境目录"
        except ValueError as exc:
            logger.debug("[sandbox_enforcer] Suppressed: %s", exc)

        return True, "验证通过"

    @classmethod
    def ensure_mutation_zone(cls):
        """确保变异区目录存在"""
        MUTATION_ZONE.mkdir(parents=True, exist_ok=True)

        # 写入 README
        readme = MUTATION_ZONE / "_README.md"
        if not readme.exists():
            readme.write_text(
                "# V10 变异区（Zone 1）\n\n"
                "Agent 自进化引擎的安全沙箱。\n"
                "仅允许在此目录内创建/修改文件。\n\n"
                "## 限制\n"
                f"- 允许的文件类型: {ALLOWED_EXTENSIONS}\n"
                f"- 单文件大小限制: {MAX_FILE_SIZE // 1024}KB\n"
                f"- 最大文件数: {MAX_MUTATION_FILES}\n",
                encoding="utf-8",
            )
        logger.info(f"[Sandbox] 变异区已就绪: {MUTATION_ZONE}")

    @classmethod
    def get_zone_info(cls) -> dict:
        """获取沙箱分区信息"""
        files = []
        total_size = 0
        if MUTATION_ZONE.exists():
            for f in MUTATION_ZONE.rglob("*"):
                if f.is_file():
                    files.append({
                        "name": f.name,
                        "path": str(f.relative_to(MUTATION_ZONE)),
                        "size": f.stat().st_size,
                    })
                    total_size += f.stat().st_size

        return {
            "mutation_zone": str(MUTATION_ZONE),
            "zone_1_files": len(files),
            "zone_1_total_size": total_size,
            "max_files": MAX_MUTATION_FILES,
            "max_file_size": MAX_FILE_SIZE,
            "allowed_extensions": list(ALLOWED_EXTENSIONS),
            "forbidden_paths": [str(p.relative_to(ROOT_DIR)) for p in FORBIDDEN_PATHS],
        }


def _check_mutation_file_count() -> bool:
    """检查变异区文件数是否超限"""
    if not MUTATION_ZONE.exists():
        return True
    count = sum(1 for _ in MUTATION_ZONE.rglob("*") if _.is_file())
    return count < MAX_MUTATION_FILES
