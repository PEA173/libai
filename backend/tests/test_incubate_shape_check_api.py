"""整模块形状验收一次性算回来（0 token）：橙牌必须能在重进阶段后仍然显示

为什么加这个（2026-09-26 用户选 A 要求重写 21 个未过格）：
- 形状验收结果原先只存在面板的 useState 里：刷新或切阶段后全部消失，
  实测重进世界观阶段，12 个格子全在但橙牌 0 条、「只补缺项」按钮 0 个，
  尽管后端判定这 21 格仍然不过 —— 缺陷从"脸上"消失了，用户会以为它过了；
- 没有验收态就没有重写入口，"重写未过格"这件事在 UI 上根本做不到。

check_field 是纯本地判定，所以恢复它不该花任何 token：整批算一次直接返回。
"""
import json
import urllib.request

import pytest

from app.api.incubate import FieldShapeCheckRequest, field_shape_check

WORLD_FIELDS = {
    "cognition": "这个世界有武道，有宗门，有王朝，一切都运转得很好，人们崇拜强者。",
    "iron_rules": "1. 灵气是有限资源；2. 突破必须服用丹药；3. 宗门弟子不得下山。",
}


@pytest.mark.asyncio
async def test_整批验收返回每格缺项且不调用模型():
    resp = await field_shape_check(
        FieldShapeCheckRequest(stage="world", fields=WORLD_FIELDS)
    )
    data = resp["data"]
    by_key = {c["key"]: c for c in data["cells"]}
    assert set(by_key) == set(WORLD_FIELDS), "每一格都要有结论，不能只回有判据的"
    # 空泛的 cognition 应当报缺项；带 3 条铁则的 iron_rules 形状已过（件数够）
    assert by_key["cognition"]["criteria"] is True
    assert isinstance(by_key["cognition"]["passed"], bool)
    assert data["failed"] >= 1, "这批夹具本该至少抓出一格不合格"
    assert data["tokens_spent"] == 0, "恢复验收态不许花钱"


@pytest.mark.asyncio
async def test_未过格要给出可直接用的缺项清单():
    resp = await field_shape_check(
        FieldShapeCheckRequest(stage="world", fields=WORLD_FIELDS)
    )
    cells = {c["key"]: c for c in resp["data"]["cells"]}
    bad = [k for k, c in cells.items() if c["criteria"] and c["passed"] is False]
    assert bad, "夹具没有未过格，测不到清单"
    for k in bad:
        assert cells[k]["missing"], f"{k} 未过却没说缺什么"


@pytest.mark.asyncio
async def test_没有判据的格子如实标出来():
    resp = await field_shape_check(
        FieldShapeCheckRequest(stage="world", fields={"not_a_real_key": "随便写点什么"})
    )
    cells = {c["key"]: c for c in resp["data"]["cells"]}
    assert cells["not_a_real_key"]["criteria"] is False
    assert cells["not_a_real_key"]["passed"] is None, "查不了不能渲染成通过或未通过"
    assert "还没有可机械检查的判据" in resp["data"]["notes"][0] or any(
        "判据" in n for n in resp["data"]["notes"]
    )
