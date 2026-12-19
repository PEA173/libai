#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""依赖清单门禁（打包漏带批3，D-08）。

旧病：backend/requirements.txt 只声明 4 个包，backend/app 实际第三方
import 50+，打包机 venv 里有什么全靠历史积累，换机/重建 venv 就会打出
「能装、能开、功能一块块没」的包。

本脚本三方对账，任一必带项对不上直接非零退出（release.ps1 调用）：
1. AST 扫 backend/app 全部第三方 import（顶层模块名）；
2. 与 backend/requirements-full.txt 全量清单对照——代码 import 了但
   清单没登记 = 报错（新依赖必须先入清单）；
3. 与当前解释器（打包 venv）已装包对照——清单必带项没装 = 报错；
   标 optional 的可选/懒依赖没装只警告；清单里未锁定版本（无 ==）
   的只警告，提示在打包机补版本。

用法（打包机）：backend\\venv_win\\Scripts\\python.exe scripts\\release\\check_deps.py
"""
from __future__ import annotations

import ast
import importlib.metadata
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = REPO_ROOT / "backend" / "app"
FULL_REQUIREMENTS = REPO_ROOT / "backend" / "requirements-full.txt"

# import 顶层模块名 -> pip 发行包名（与 requirements-full.txt 同步维护）
MODULE_TO_DIST: dict[str, str | None] = {
    "PIL": "Pillow",
    "agent_reach": None,  # vendor/agent-reach 源码渠道，非 pip 包（D-10）
    "aiofiles": "aiofiles",
    "aiosqlite": "aiosqlite",
    "apscheduler": "APScheduler",
    "brotli": "Brotli",
    "bs4": "beautifulsoup4",
    "celery": "celery",
    "certifi": "certifi",
    "chromadb": "chromadb",
    "cryptography": "cryptography",
    "dashscope": "dashscope",
    "ddddocr": "ddddocr",
    "docx": "python-docx",
    "dotenv": "python-dotenv",
    "ebooklib": "EbookLib",
    "fastapi": "fastapi",
    "feedparser": "feedparser",
    "fontTools": "fonttools",
    "frontmatter": "python-frontmatter",
    "gguf": "gguf",
    "httpx": "httpx",
    "jieba": "jieba",
    "jsonpath_ng": "jsonpath-ng",
    "keyring": "keyring",
    "llama_cpp": "llama-cpp-python",
    "loguru": "loguru",
    "lxml": "lxml",
    "networkx": "networkx",
    "numpy": "numpy",
    "openpyxl": "openpyxl",
    "opensimplex": "opensimplex",
    "parsel": "parsel",
    "playwright": "playwright",
    "psutil": "psutil",
    "pydantic": "pydantic",
    "pydantic_settings": "pydantic-settings",
    "pytest": "pytest",
    "pytest_asyncio": "pytest-asyncio",
    "quickjs": "quickjs",
    "redis": "redis",
    "reportlab": "reportlab",
    "scipy": "scipy",
    "sherpa_onnx": "sherpa-onnx",
    "sklearn": "scikit-learn",
    "sqlalchemy": "SQLAlchemy",
    "starlette": "starlette",
    "torch": "torch",
    "uvicorn": "uvicorn",
    "watchfiles": "watchfiles",
    "websockets": "websockets",
    "yaml": "PyYAML",
    "zstandard": "zstandard",
}

# 代码内自有顶层名（非第三方）：app 为本包；backend 为历史绝对 import 前缀
INTERNAL_MODULES = {"app", "backend"}


def _norm(dist: str) -> str:
    return re.sub(r"[-_.]+", "-", dist).lower()


def scan_third_party_imports() -> dict[str, list[str]]:
    """AST 扫 backend/app，返回 {顶层模块名: [引用文件...]}（仅第三方）。"""
    found: dict[str, set[str]] = {}
    for path in sorted(APP_DIR.rglob("*.py")):
        if "__pycache__" in path.parts or ".pytest_cache" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:
            print(f"[check_deps] 警告: {path} 语法解析失败，跳过: {exc}")
            continue
        rel = str(path.relative_to(APP_DIR))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            for name in names:
                if name in sys.stdlib_module_names or name in INTERNAL_MODULES:
                    continue
                found.setdefault(name, set()).add(rel)
    return {k: sorted(v) for k, v in sorted(found.items())}


def parse_full_requirements() -> dict[str, dict]:
    """解析 requirements-full.txt：{规范化发行名: {name, version|None, optional}}。

    行格式：name[==version]  # import: mod; optional; ...
    """
    entries: dict[str, dict] = {}
    if not FULL_REQUIREMENTS.is_file():
        print(f"[check_deps] 错误: 全量依赖清单不存在: {FULL_REQUIREMENTS}")
        return entries
    for raw in FULL_REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        spec, _, comment = line.partition("#")
        spec = spec.strip()
        if not spec:
            continue
        match = re.match(r"^([A-Za-z0-9_.\-]+)(?:==([^\s;]+))?", spec)
        if not match:
            print(f"[check_deps] 警告: 无法解析清单行: {raw!r}")
            continue
        name, version = match.group(1), match.group(2)
        entries[_norm(name)] = {
            "name": name,
            "version": version,
            "optional": "optional" in comment,
            "comment": comment.strip(),
        }
    return entries


def main() -> int:
    imports = scan_third_party_imports()
    manifest = parse_full_requirements()
    errors: list[str] = []
    warnings: list[str] = []

    for module, files in imports.items():
        if module not in MODULE_TO_DIST:
            errors.append(
                f"代码 import 了未登记的第三方模块 {module!r}"
                f"（{files[0]} 等 {len(files)} 处）：先在 check_deps.py 的 "
                "MODULE_TO_DIST 与 backend/requirements-full.txt 登记再打包。")
            continue
        dist = MODULE_TO_DIST[module]
        if dist is None:
            warnings.append(f"{module}: 非 pip 包（vendor 源码渠道），不入清单校验。")
            continue
        entry = manifest.get(_norm(dist))
        if entry is None:
            errors.append(
                f"模块 {module!r}（发行包 {dist}）未登记进 "
                "backend/requirements-full.txt。")
            continue
        if entry["version"] is None:
            warnings.append(
                f"{dist}: 清单未锁定版本（沙箱 venv 查不到），"
                "请在打包机 venv_win 核版本后补 ==锁定。")
        try:
            installed = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            if entry["optional"]:
                warnings.append(f"{dist}: 可选依赖，当前 venv 未装（对应功能降级）。")
            else:
                errors.append(
                    f"必带依赖 {dist}（模块 {module!r}）在当前 venv 未安装，"
                    "打出包会缺这块功能。先 pip install -r "
                    "backend/requirements-full.txt 补齐。")
            continue
        if entry["version"] and installed != entry["version"]:
            warnings.append(
                f"{dist}: venv 版本 {installed} 与清单锁定 "
                f"{entry['version']} 不一致。")

    for norm_name, entry in sorted(manifest.items()):
        if norm_name not in {_norm(d) for d in MODULE_TO_DIST.values() if d}:
            warnings.append(
                f"清单登记了 {entry['name']}，但代码 import 扫描未见对应模块"
                "（可能是传递依赖/数据包，确认后可保留）。")

    for warning in warnings:
        print(f"[check_deps] 警告: {warning}")
    if errors:
        for error in errors:
            print(f"[check_deps] 错误: {error}")
        print(f"[check_deps] 依赖门禁未通过：{len(errors)} 个错误、"
              f"{len(warnings)} 个警告。")
        return 1
    print(f"[check_deps] 依赖门禁通过：第三方 import {len(imports)} 个、"
          f"清单登记 {len(manifest)} 个、警告 {len(warnings)} 个。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
