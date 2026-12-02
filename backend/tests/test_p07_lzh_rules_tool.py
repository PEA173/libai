"""P1-7 第二片：`lzh_rules` 工具（按需取全量作者规则）的功能闭环判据。

三条钉死的命题，缺一条都不算"工具闭环"：
  1. 五处名册逐条一致（注册表 / 网关别名 / 插件契约 / tool-face / 内核让位名单+补丁）；
  2. 真内核 ToolRuntime 上调用 `lzh_rules`：内核**让位**，插件自调 authorize 一次、
     领域端点一次，`kernelGateLog` 里不再出现这个工具名（不双重授权）；
  3. 领域端点是**真数据**：system 段只有 1200 字摘要，`build_detail` 给出完整明细，
     空壳作品不编造定位、来源网址不进规则块。

为什么不用"看源码猜"：第 2 条在真注册表上跑一次才能证明拦截点没重复；
第 3 条用上一片同一份夹具库，保证两段口径不会各自漂移。
"""
from __future__ import annotations

import importlib.util
import json
import re
import sqlite3
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FACE = REPO / "dsh" / "lzh-plugin" / "tool-face.json"
PLUGIN = REPO / "dsh" / "lzh-plugin" / "lib" / "index.js"
PATCH_P05 = REPO / "dsh" / "patches" / "P-05-kernel-tool-gate.patch"
REGISTRY = REPO / "backend" / "app" / "core" / "agent_tool_registry.py"

# 复用 T-175 的桩与探针驱动（同一份真内核 harness，不另起一套）
_spec = importlib.util.spec_from_file_location(
    "t175_kernel_gate", Path(__file__).with_name("test_dsh_kernel_tool_gate.py"))
t175 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(t175)

from app.api.agent import DOMAIN_READ_TOOLS, KERNEL_TOOL_ALIASES  # noqa: E402
from app.core import author_rules as ar  # noqa: E402

SAMPLE_TEXT = """
陈然死了。

被车撞死。

"这里是黄泉路。"马面说。

"排队吧。"

他抬起头，看见一张A4纸，上写【鬼门关】三个字。很奇怪，密室无门无窗，却很亮。
""" * 14


# ---------------------------------------------------------------- 1. 五处名册
def test_五处名册逐条一致():
    face = json.loads(FACE.read_text(encoding="utf-8"))

    # ① 后端领域注册表：工具在册、纯读、scope_key 让"当前作品"成为会话事实
    spec = DOMAIN_READ_TOOLS.get("author_rules.current")
    assert spec and spec.get("scope_key") == "novel_id", "领域注册表里缺 author_rules.current"
    assert spec.get("required") == (), "novel_id 不该是必填：模型不一定知道当前作品 id"
    registry_src = REGISTRY.read_text(encoding="utf-8")
    assert 'name="author_rules.current"' in registry_src, "AgentToolRegistry 没登记这个工具"
    assert '"author_rules.current": {' in registry_src, "注册表参数 schema 缺失"

    # ② API 网关别名：内核名 -> 领域名
    assert KERNEL_TOOL_ALIASES.get("lzh_rules") == "author_rules.current"

    # ③ 插件契约：TOOL_FACE 里真有这个工具，且指向同一个领域端点
    plugin_src = PLUGIN.read_text(encoding="utf-8")
    assert re.search(r"name:\s*'lzh_rules'", plugin_src), "插件没注册 lzh_rules"
    assert re.search(r"domainTool:\s*'author_rules\.current'", plugin_src)
    assert "required: []" in plugin_src, "novel_id 必须可空（会话补位）"

    # ④ tool-face.json：工具面 + 内核让位名单都要有
    rows = {item["kernel"]: item["domain"] for item in face["tools"]}
    assert rows.get("lzh_rules") == "author_rules.current"
    self_gated = face["gate"]["kernel_native_gate"]["self_gated_tools"]
    assert "lzh_rules" in self_gated, "self_gated_tools 漏了 lzh_rules"
    assert len(self_gated) == len(set(self_gated)), "让位名单有重复项"

    # ⑤ 内核让位名单的补丁声明（test_dsh_kernel_tool_gate#test_h 的 declared 来源）
    patch_src = PATCH_P05.read_text(encoding="utf-8")
    begin = patch_src.index("const LZH_SELF_GATED_TOOLS")
    block = patch_src[begin:patch_src.index("])", begin)]
    assert "'lzh_rules'" in block, "P-05 补丁的 Set 字面量漏声明 lzh_rules"


# ---------------------------------------------------------------- 2. 真内核让位
@pytest.mark.skipif(not t175.Path(t175.NODE).exists() and t175.shutil.which(str(t175.NODE)) is None,
                    reason="需要 node 才能驱动真内核注册表")
def test_真内核调用lzh_rules只授权一次且内核让位():
    with t175.FakeGate(mode="allow") as gate:
        payload, proc = t175.run_harness(
            gate_url=gate.gate_url, tool="lzh_rules", args={}, with_plugin=True)
    assert payload is not None, proc.stderr[-2000:]
    assert not payload["calls"][0]["isError"], payload["calls"][0]
    assert len(gate.authorize) == 1, f"授权往返 {len(gate.authorize)} 次（双重授权）"
    assert len(gate.tools) == 1, "领域端点调用次数不是 1"
    assert "author_rules.current" in gate.tools[0][0], gate.tools[0][0]
    assert not any("lzh_rules" in line for line in payload["gateLog"]), (
        "内核又拦了一次自带门禁的工具：" + json.dumps(payload["gateLog"], ensure_ascii=False))


# ---------------------------------------------------------------- 3. 真数据
@pytest.fixture()
def novel_db(tmp_path):
    path = tmp_path / "app.db"
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE novels (id INTEGER PRIMARY KEY, title TEXT, author TEXT, genre TEXT,"
        " tags TEXT, positioning TEXT, target_reader TEXT, selling_point TEXT, description TEXT)"
    )
    conn.execute("INSERT INTO novels VALUES (1, '诡语者联盟', '', '传统玄幻', '', '男频爽文', '', '', '')")
    conn.execute(
        "INSERT INTO novels VALUES (2, '《诡语者联盟》', '', '', '[]', '', '', '',"
        " '《诡语者联盟》来自: https://www.338i.org/book/26333/')"
    )
    conn.execute("CREATE TABLE chapters (novel_id INTEGER, chapter_number INTEGER, content TEXT)")
    for i in range(1, 4):
        conn.execute("INSERT INTO chapters VALUES (1, ?, ?)", (i, SAMPLE_TEXT))
        conn.execute("INSERT INTO chapters VALUES (2, ?, ?)", (i, SAMPLE_TEXT))
    conn.commit()
    conn.close()
    return path


def test_build_detail给出完整明细且标注来源(novel_db):
    detail = ar.build_detail(1, db_path=novel_db, packs=[])
    assert detail["found"] is True and detail["title"] == "诡语者联盟"
    assert detail["block"] and detail["block"] == ar.for_novel(1, db_path=novel_db, packs=[]), \
        "system 摘要与工具明细必须同源，不能各算一套"
    assert detail["style"] and detail["style_brief"], "正文统计是明细的一部分"
    assert detail["positioning"]["genre"] == "传统玄幻"
    assert "本作正文统计" in "、".join(detail["sources"]), detail["sources"]
    assert detail["text_chars"] > 0


def test_build_detail空壳作品不编造定位也不带来源网址(novel_db):
    detail = ar.build_detail(2, db_path=novel_db, packs=[])
    assert "338i.org" not in json.dumps(detail, ensure_ascii=False)
    assert "【作品定位】" not in detail["block"]
    assert detail["packs"] == [], "题材为空就不该命中任何模板声纹"
    assert detail["found"] is True, "有正文统计也算有可用事实"


def test_build_detail作品不存在时如实说没有(novel_db):
    detail = ar.build_detail(999, db_path=novel_db, packs=[])
    assert detail["found"] is False and detail["block"] == "" and detail["packs"] == []


def test_领域handler没有作品id时返回结构化空结果():
    import asyncio

    from app.api.agent import _domain_author_rules_current

    got = asyncio.run(_domain_author_rules_current({}))
    assert got["found"] is False and got["block"] == "" and got["packs"] == []
    assert got["message"], "必须给模型一句可转述的理由，而不是空对象"
