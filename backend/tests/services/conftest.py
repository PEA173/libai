# -*- coding: utf-8 -*-
"""tests/services 通用夹具：把真榜快照装成隔离 crawler.db，让本目录在有语料下跑。

为什么语料库要单独放一份、而不是直接写进默认的 CRAWLER_DB_PATH（T-080 实测）：
  默认那个文件是 app 自己 init_crawler_tables() 要建的库，先把它占住会让建表变成 no-op
  （tests/test_db_split.py 实测 `no such column: platform`）。所以语料库单独一处，
  只在本目录把"大家看到的 CRAWLER_DB_PATH"指过去。
"""
import sys

import pytest

from tests.conftest import board_corpus_path_or_none, reset_board_caches


def _rebind_crawler_path(monkeypatch, old, new) -> None:
    """把 CRAWLER_DB_PATH 指向语料库——包括已经 `from app.core.paths import CRAWLER_DB_PATH`
    把值绑进模块命名空间的地方。

    为什么要扫 sys.modules：本目录有几个模块在 import 期就把路径写进常量
    （test_benchmark_all_categories / test_thesis_benchmark_bar 就是），
    只改 paths 上的属性它们看不见，于是"有语料却按无料跳过"——那是最难发现的一种假绿。
    """
    from app.core import paths

    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", new)
    for module in list(sys.modules.values()):
        if module is None or getattr(module, "__name__", "") in ("app.core.paths",):
            continue
        try:
            current = getattr(module, "CRAWLER_DB_PATH", None)
        except Exception:
            continue
        if current == old:
            monkeypatch.setattr(module, "CRAWLER_DB_PATH", new, raising=False)


@pytest.fixture(scope="module", autouse=True)
def board_corpus():
    """本目录每个模块开始时指向语料库，模块结束还原，并清空进程级缓存。

    为什么必须覆盖到**模块作用域**：本目录里有些 fixture 是 module 作用域
    （test_commercial_benchmark 的 real 就要先 load_profile 才决定跳不跳），
    pytest 先建高作用域的 fixture——函数作用域补丁来得太晚，它们会按"无语料"提前 skip。
    也不用 session 作用域：那会把 CRAWLER_DB_PATH 一直改到会话结束，本目录跑完之后
    其它目录的用例会莫名其妙拿到榜单语料。
    """
    from app.core import paths

    # LIZUI_TEST_NO_BOARD_CORPUS=1 时**不跳过**，就按"全新安装、没有语料"跑：
    # 三态语义（未检查 vs 通过）正是在这个状态下才需要被验证，跳掉它等于把要测的东西测掉了。
    db = board_corpus_path_or_none()
    if db is None:
        reset_board_caches()
        try:
            yield None
        finally:
            reset_board_caches()
        return
    mp = pytest.MonkeyPatch()
    _rebind_crawler_path(mp, paths.CRAWLER_DB_PATH, db)
    reset_board_caches()
    try:
        yield db
    finally:
        reset_board_caches()
        mp.undo()
