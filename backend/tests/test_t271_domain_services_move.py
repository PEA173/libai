"""T-271：三个域 facade 类搬出 core 的验收测试。

守的是「搬迁是透明的」这件事，而不是「搬家成功」这句口号：

- a：Step 5（T-290）之后三个过渡 getter 与三个 apply_* 钩子已删除，三个 facade 类仍在本模块；
- b：三个类的**方法名集合 + 每个方法的参数列表**与搬前（git HEAD 的旧模块）逐条相同；
- c：`backend/app` 下再没有任何旧模块名的引用；
- d：旧模块文件已删除、任何导入形式都失败、整个 `backend` 的 .py 里没有残留引用；
- e：`import app.main` 仍然 IMPORT_OK（子进程，避免污染本进程）。
"""

from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "t271_domain_services_api.json"
API_SNAPSHOT = json.loads(FIXTURE.read_text(encoding="utf-8"))

# 旧模块名拼在一起，避免本文件自己被 c/d 的源码扫描命中（扫描不能给自己开后门）
_OLD_MODULE = "domain_" + "plugins"
_OLD_DOTTED = "app.core." + _OLD_MODULE


def _run(code: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _norm_signature(func) -> list:
    """把运行时签名归一化成 fixture 里的 ast 形式（顺序必须与生成脚本一致）。"""
    params = list(inspect.signature(func).parameters.values())
    plain = {
        p.name
        for p in params
        if p.kind is p.POSITIONAL_OR_KEYWORD and p.default is not p.empty
    }
    out = []
    for p in params:
        if p.kind is p.POSITIONAL_ONLY:
            out.append(("arg=" if p.default is not p.empty else "arg:") + p.name)
        elif p.kind is p.POSITIONAL_OR_KEYWORD:
            out.append(("arg=" if p.name in plain else "arg:") + p.name)
    for p in params:
        if p.kind is p.KEYWORD_ONLY:
            out.append(("kw=" if p.default is not p.empty else "kw:") + p.name)
    for p in params:
        if p.kind is p.VAR_POSITIONAL:
            out.append("*:" + p.name)
        elif p.kind is p.VAR_KEYWORD:
            out.append("**:" + p.name)
    return out


# ---------------------------------------------------------------------------
# a：三个 getter 的返回值语义（真实断言，不是「不报错」）
# ---------------------------------------------------------------------------

def test_a_transition_getters_and_apply_hooks_are_gone() -> None:
    """Step 5（T-290）：三个问内核的 getter 与三个 apply_* 钩子连定义一起删了。"""
    from app.services import domain_services

    for name in ("get_creative_service", "get_guard_service", "get_ai_caps_service",
                 "apply_creative", "apply_guards", "apply_ai_caps"):
        assert not hasattr(domain_services, name), name + " 又回来了"


def test_a_facade_classes_still_live_here() -> None:
    """搬迁成果不随 getter 删除而消失：三个 facade 类仍在 domain_services 里一份。"""
    from app.services import domain_services

    assert isinstance(domain_services.CreativeService, type)
    assert isinstance(domain_services.GuardService, type)
    caps = domain_services.AICapsService()
    assert caps.versioning is not None and caps.evaluation is not None


# ---------------------------------------------------------------------------
# b：方法名集合 + 参数列表 与搬前逐条一致
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("class_name", sorted(API_SNAPSHOT))
def test_b_public_api_identical_to_pre_move(class_name: str) -> None:
    from app.services import domain_services

    expected = API_SNAPSHOT[class_name]
    cls = getattr(domain_services, class_name)

    defined = {
        name
        for name, value in vars(cls).items()
        if inspect.isfunction(value) or isinstance(value, (staticmethod, classmethod))
    }
    assert defined == set(expected["methods"]), f"{class_name} 方法集合变了"

    for method_name, expected_params in sorted(expected["methods"].items()):
        func = getattr(cls, method_name)
        actual = _norm_signature(func)
        assert actual == expected_params, (
            f"{class_name}.{method_name} 签名变了：搬前 {expected_params} / 现在 {actual}"
        )


def test_b_creative_service_keeps_long_tail_base() -> None:
    """继承关系也必须原样：业务本体仍在 app/services/creative_service.py 一份。"""
    from app.services import domain_services
    from app.services.creative_service import CreativeLongTailService

    assert domain_services.CreativeService.__bases__ == (CreativeLongTailService,)


# ---------------------------------------------------------------------------
# c：backend/app 下不再出现旧模块名（子进程断言）
# ---------------------------------------------------------------------------

_SCAN_APP = """
import pathlib, sys
needle = sys.argv[1]
hits = []
for p in pathlib.Path("app").rglob("*.py"):
    for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if needle in line:
            hits.append(f"{p}:{i}: {line.strip()}")
for h in hits:
    print(h)
"""


def test_c_no_old_module_reference_under_app() -> None:
    proc = subprocess.run(
        [sys.executable, "-c", _SCAN_APP, _OLD_MODULE],
        cwd=str(BACKEND_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "", f"backend/app 仍引用旧模块：\n{proc.stdout}"


# ---------------------------------------------------------------------------
# d：旧模块已删除 + 任何导入形式都失败 + 整个 backend 无残留
# ---------------------------------------------------------------------------

def test_d_old_module_file_is_gone() -> None:
    assert not (BACKEND_ROOT / "app" / "core" / (_OLD_MODULE + ".py")).exists()


def test_d_old_module_cannot_be_imported() -> None:
    proc = _run(f"import {_OLD_DOTTED}")
    assert proc.returncode != 0
    assert "ModuleNotFoundError" in proc.stderr or "ImportError" in proc.stderr, proc.stderr


_SCAN_ROOTS = ("app", "tests", "scripts")  # 会 import 到内核的全部代码目录


def _py_files():
    for name in _SCAN_ROOTS:
        yield from (BACKEND_ROOT / name).rglob("*.py")


def test_d_no_old_import_form_anywhere_in_backend() -> None:
    hits = []
    for path in _py_files():
        for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if _OLD_MODULE in line:
                hits.append(f"{path.relative_to(BACKEND_ROOT)}:{i}: {line.strip()}")
    assert hits == [], "backend 下仍有旧模块引用：\n" + "\n".join(hits)


# ---------------------------------------------------------------------------
# e：应用整体仍可导入
# ---------------------------------------------------------------------------

def test_e_app_main_imports() -> None:
    proc = _run("import app.main; print('IMPORT_OK')")
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "IMPORT_OK" in proc.stdout
