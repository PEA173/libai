# backend/app/llm/prompt/resolver.py
"""Prompt 版本解析器 - 支持 YAML + 语义化版本的 Prompt 管理"""

import re
from pathlib import Path
from string import Template

import yaml


class PromptResolver:
    """Prompt 版本解析器

    支持从 YAML 文件解析 Prompt 模板，提供版本管理和变量替换功能。

    YAML 文件格式:
        name: <analyzer_name>
        template: <prompt_template_with_{{variable}}_syntax>
    """

    def __init__(self, versions_dir: Path | str) -> None:
        """
        初始化 PromptResolver

        Args:
            versions_dir: Prompt 版本文件根目录，
                         预期结构为 versions_dir/<analyzer_type>/<version>.yaml
        """
        self.versions_dir = Path(versions_dir)
        self._cache: dict[str, dict] = {}

    def resolve(self, analyzer_type: str, version: str = "latest") -> str:
        """
        解析 Prompt 模板

        Args:
            analyzer_type: 分析器类型 (emotion | motivation | conflict | summary)
            version: 语义化版本号 (如 "v1", "v2") 或 "latest"

        Returns:
            Prompt 模板字符串

        Raises:
            FileNotFoundError: 当分析器类型或版本文件不存在时
        """
        if version == "latest":
            version = self._find_latest_version(analyzer_type)

        cache_key = f"{analyzer_type}/{version}"
        if cache_key not in self._cache:
            prompt_path = self.versions_dir / analyzer_type / f"{version}.yaml"
            if not prompt_path.exists():
                raise FileNotFoundError(
                    f"Prompt version file not found: {prompt_path}"
                )
            with open(prompt_path, "r", encoding="utf-8") as f:
                self._cache[cache_key] = yaml.safe_load(f)

        return self._cache[cache_key]["template"]

    def render(self, analyzer_type: str, context: dict, version: str = "latest") -> str:
        """
        渲染 Prompt 模板（注入变量）

        使用 string.Template 进行变量替换，模板中使用 {{variable}} 语法。

        Args:
            analyzer_type: 分析器类型
            context: 变量字典，键名为变量名，值为替换内容
            version: 版本号或 "latest"

        Returns:
            渲染后的 Prompt 字符串
        """
        template_str = self.resolve(analyzer_type, version)
        # 将 {{variable}} 语法转换为 string.Template 的 ${variable} 语法
        converted = re.sub(r"\{\{(\w+)\}\}", r"${\1}", template_str)
        template = Template(converted)
        return template.substitute(**context)

    def _find_latest_version(self, analyzer_type: str) -> str:
        """
        查找指定分析器类型的最新版本

        通过扫描版本目录中的 v*.yaml 文件，按语义化版本排序后返回最新版本。

        Args:
            analyzer_type: 分析器类型

        Returns:
            最新版本号字符串 (如 "v2")

        Raises:
            FileNotFoundError: 当分析器类型目录不存在或无版本文件时
        """
        type_dir = self.versions_dir / analyzer_type
        if not type_dir.exists():
            raise FileNotFoundError(
                f"Analyzer type directory not found: {type_dir}"
            )

        version_files = list(type_dir.glob("v*.yaml"))
        if not version_files:
            raise FileNotFoundError(
                f"No version files found for analyzer type: {analyzer_type}"
            )

        # 提取版本号并按数值排序 (v1 -> 1, v2 -> 2, v10 -> 10)
        versions = [f.stem for f in version_files]
        return sorted(versions, key=lambda v: int(v[1:]))[-1]
