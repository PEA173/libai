"""40簇小体量批·线B：熔卡送熔炼/批量删 + 物品轨迹记流水。

覆盖：
- 熔卡 to-fusion 建会话带资产（source_ref=melt:<id>）；批量删去重、删后列表没了，
  已送熔炼的方案资产是独立副本不受影响。
- 物品新建带主人记首条流水；换主人/换地点追加流水；改名后轨迹仍按 item_id 关联；
  归属校验（错 novel_id 改不动）；轨迹追加事件同步回物品主人/地点、错归属拒绝。
"""
import json
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _card(title):
    from app.api.melt import _save_card

    return _save_card(
        {
            "type": "setting",
            "title": title,
            "content": f"{title} 的内容",
            "category": "",
            "tags": [],
            "rarity": "common",
            "append_to": "",
            "description": "测试卡",
            "source_title": "测试书",
        },
        task_id=None,
    )


@pytest.mark.asyncio
async def test_melt_card_to_fusion_and_batch_delete_keeps_fusion_asset():
    from app.api.melt import BatchDeleteIn, batch_delete_cards, card_to_fusion, list_cards
    from app.core.database import init_db
    from app.services.fusion_workspace_service import get_session

    await init_db()
    suffix = uuid.uuid4().hex[:6]
    keep_id = _card(f"线B保留卡-{suffix}")
    send_id = _card(f"线B送熔炼卡-{suffix}")
    del_id = _card(f"线B待删卡-{suffix}")

    resp = await card_to_fusion(send_id)
    session_id = resp["data"]["session_id"]
    session = await get_session(session_id)
    assets = session.get("assets") or []
    assert any(a.get("source_ref") == f"melt:{send_id}" for a in assets), assets

    # 批量删含已送熔炼的卡 + 重复 id 去重
    deleted = await batch_delete_cards(BatchDeleteIn(ids=[send_id, del_id, del_id]))
    assert deleted["data"]["deleted"] == 2
    listed = await list_cards(q=suffix, limit=50, offset=0)
    remaining = {c["id"] for c in listed["data"]["items"]}
    assert remaining == {keep_id}

    # 方案里的资产副本不受原卡删除影响
    session_after = await get_session(session_id)
    assert any(
        a.get("source_ref") == f"melt:{send_id}"
        for a in (session_after.get("assets") or [])
    )


@pytest.mark.asyncio
async def test_item_owner_location_changes_record_trajectory_and_rename_keeps_it():
    from app.core.database import init_db
    from app.services.creative_local import CREATIVE
    from app.services.creative_service import CreativeNotFoundError

    await init_db()
    novel_id = 990000 + int(uuid.uuid4().hex[:4], 16) % 9000
    created = await CREATIVE.create_item(
        {
            "novel_id": novel_id,
            "name": "线B青锋剑",
            "category": "神兵至宝",
            "effect": "削铁如泥",
            "owner_id": "林玄",
            "location_id": "青云宗",
        }
    )
    item_id = created["id"]

    async def traj():
        rows = await CREATIVE.list_item_trajectories(novel_id)
        mine = [r for r in rows if r.get("item_id") == item_id]
        assert len(mine) == 1, rows
        return mine[0]

    row = await traj()
    timeline = json.loads(row["timeline"])
    assert len(timeline) == 1
    assert timeline[0]["holder"] == "林玄" and timeline[0]["location"] == "青云宗"

    # 换主人 + 换地点 → 追加流水
    updated = await CREATIVE.update_item(
        item_id,
        {"owner_id": "苏晚", "location_id": "秘境深处"},
        expected_novel_id=novel_id,
    )
    assert updated["owner_id"] == "苏晚"
    row = await traj()
    timeline = json.loads(row["timeline"])
    assert len(timeline) == 2
    assert "林玄 → 苏晚" in timeline[1]["event"]
    assert row["current_holder"] == "苏晚" and row["current_location"] == "秘境深处"

    # 改名不断链：轨迹显示名同步，历史还在
    await CREATIVE.update_item(
        item_id, {"name": "线B青锋剑·觉醒"}, expected_novel_id=novel_id
    )
    row = await traj()
    assert row["item_name"] == "线B青锋剑·觉醒"
    assert len(json.loads(row["timeline"])) == 2

    # 归属校验：错 novel_id 改不动
    assert (
        await CREATIVE.update_item(
            item_id, {"owner_id": "外人"}, expected_novel_id=novel_id + 1
        )
        is None
    )
    items = await CREATIVE.list_items(novel_id)
    assert items[0]["owner_id"] == "苏晚"

    # 轨迹追加事件：错归属拒绝；正确追加同步回物品
    with pytest.raises(CreativeNotFoundError):
        await CREATIVE.append_item_trajectory_event(
            row["id"],
            {"novel_id": novel_id + 1, "chapter": "第9章", "holder": "外人"},
        )
    await CREATIVE.append_item_trajectory_event(
        row["id"],
        {
            "novel_id": novel_id,
            "chapter": "第12章",
            "holder": "林玄",
            "location": "宗门大殿",
            "event": "物归原主",
        },
    )
    items = await CREATIVE.list_items(novel_id)
    assert items[0]["owner_id"] == "林玄"
    assert items[0]["location_id"] == "宗门大殿"
    row = await traj()
    assert len(json.loads(row["timeline"])) == 3
