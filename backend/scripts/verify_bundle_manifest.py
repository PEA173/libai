"""打包产物清单检查（T-185）—— 缺一项就退出码 1。

为什么需要它：`backend/bin/` 被 .gitignore 排除（.gitignore:186），仓库里零打包配置，
所以「内置本地推理引擎」在换机器后是否还在，**完全取决于打包时有没有把这份目录带出去**。
这个脚本把那条口头约定变成可执行的断言：打包产物里必须存在的文件少一个就红。

清单根（--root）两种等价形态，与代码里的路径锚定一致：
  · 开发态：`backend/`        → backend/bin、backend/config、backend/data
  · 打包态：可执行文件所在目录  → exe 同级 bin/ config/ data/
    （ollama_manager.resolve_paths 与 paths.py 在 sys.frozen 下都锚在 exe 同级）

用法：
  python backend/scripts/verify_bundle_manifest.py                      # 检查仓库 backend/
  python backend/scripts/verify_bundle_manifest.py --root D:\\dist\\梨最好食
  python backend/scripts/verify_bundle_manifest.py --quiet              # 只留结论行

退出码：0 = 齐全；1 = 有缺失或空文件（缺什么逐行列出）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 内置推理引擎本体：exe 少了起不来；它依赖的 CPU 后端 DLL 少一个同样是「引擎文件缺失」。
# GPU 后端（cuda/vulkan）目前一份都没有，所以清单里也不列 —— 列了就是假装支持。
REQUIRED_BIN_FILES = (
    "ollama.exe",
    "llama-server.exe",
    "llama-quantize.exe",
    "ggml.dll",
    "ggml-base.dll",
    "libllama.dll",
    "libllama-server-impl.dll",
    "libllama-common.dll",
    "libllama-quantize-impl.dll",
    "libmtmd.dll",
    "libomp.dll",
    "libwinpthread-1.dll",
    "libc++.dll",
    "libunwind.dll",
)

# 运行时配置：模型路由 / 本地引擎 host+port 的单一真源（llm_helper.get_runtime_config）。
REQUIRED_CONFIG_FILES = ("model_config.json",)

# 空目录骨架：拷贝/安装器最容易漏掉的东西 —— 少了它首次启动就没有落模型的地方。
REQUIRED_DATA_DIRS = ("data", "data/models")


def _missing_entries(root: Path) -> list:
    """返回缺失/空文件清单（相对 root 的 POSIX 路径）。空 = 齐全。"""
    problems = []

    for name in REQUIRED_BIN_FILES:
        target = root / "bin" / name
        if not target.is_file():
            problems.append(f"bin/{name}（缺失）")
        elif target.stat().st_size == 0:
            problems.append(f"bin/{name}（0 字节）")

    for name in REQUIRED_CONFIG_FILES:
        target = root / "config" / name
        if not target.is_file():
            problems.append(f"config/{name}（缺失）")
        elif target.stat().st_size == 0:
            problems.append(f"config/{name}（0 字节）")

    for rel in REQUIRED_DATA_DIRS:
        if not (root / rel).is_dir():
            problems.append(f"{rel}/（目录缺失）")

    return problems


def verify(root: Path, quiet: bool = False) -> int:
    if not root.is_dir():
        print(f"[bundle] 清单根不存在：{root}")
        return 1

    problems = _missing_entries(root)
    expected = len(REQUIRED_BIN_FILES) + len(REQUIRED_CONFIG_FILES) + len(REQUIRED_DATA_DIRS)

    if problems:
        for line in problems:
            print(f"[bundle] 缺少必需项：{line}")
        print(f"[bundle] FAIL 根={root} 应有 {expected} 项，缺 {len(problems)} 项")
        return 1

    if not quiet:
        print(f"[bundle] 根={root}")
        print(f"[bundle] 引擎文件 {len(REQUIRED_BIN_FILES)} 个 / 配置 {len(REQUIRED_CONFIG_FILES)} 个 / 数据目录 {len(REQUIRED_DATA_DIRS)} 个，逐项在位")
    print(f"[bundle] OK 根={root} 共 {expected} 项齐全")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="打包产物必需文件清单检查（缺一即退出码 1）")
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
        help="清单根：开发态 backend/，打包态可执行文件所在目录（默认仓库 backend/）",
    )
    parser.add_argument("--quiet", action="store_true", help="只输出结论行")
    args = parser.parse_args(argv)
    return verify(Path(args.root).resolve(), quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main())
