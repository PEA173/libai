"""
三路冲突决议引擎单元测试 (Stage 11 - 任务 11.2)
验证多设备（桌面端 vs 移动端）离线协同编辑同一章节时的自动化合并与冲突隔离标记。
"""
import pytest
from app.core.three_way_merger import three_way_merge, MergeResult


def test_three_way_merge_short_circuit():
    base = "第一行基准内容\n第二行基准内容\n第三行基准内容\n"

    # 1. local 没动，remote 修改
    res1 = three_way_merge(base=base, local=base, remote="远程全新内容\n")
    assert res1.has_conflict is False
    assert res1.merged_text == "远程全新内容\n"

    # 2. remote 没动，local 修改
    res2 = three_way_merge(base=base, local="本地修改内容\n", remote=base)
    assert res2.has_conflict is False
    assert res2.merged_text == "本地修改内容\n"

    # 3. 两端修改完全一致
    res3 = three_way_merge(base=base, local="一致修改\n", remote="一致修改\n")
    assert res3.has_conflict is False
    assert res3.merged_text == "一致修改\n"


def test_three_way_merge_clean_non_overlapping():
    base = "首段剧情草稿。\n中间过渡段落内容保持不变。\n尾段伏笔草稿。\n"
    local = "首段经过桌面端润色扩写，气势磅礴。\n中间过渡段落内容保持不变。\n尾段伏笔草稿。\n"
    remote = "首段剧情草稿。\n中间过渡段落内容保持不变。\n尾段在移动端地铁上完成了精彩反转铺垫。\n"

    res = three_way_merge(base=base, local=local, remote=remote)
    assert res.has_conflict is False
    assert res.auto_resolved_count >= 1
    # 验证两端改动均被完整合入
    assert "首段经过桌面端润色扩写" in res.merged_text
    assert "中间过渡段落内容保持不变" in res.merged_text
    assert "尾段在移动端地铁上完成了精彩反转铺垫" in res.merged_text


def test_three_way_merge_conflict_isolation():
    base = "原版本正文：主角走向了西边的山谷。"
    local = "桌面端修改：主角御剑飞向了西方的青云峰。"
    remote = "移动端修改：主角踏破虚空直接降临到了魔界裂隙。"

    res = three_way_merge(base=base, local=local, remote=remote)
    assert res.has_conflict is True
    assert res.conflict_count == 1
    # 验证标准冲突标记块
    assert "<<<<<<< 本地修改" in res.merged_text
    assert "桌面端修改：主角御剑飞向了西方的青云峰" in res.merged_text
    assert "=======" in res.merged_text
    assert "移动端修改：主角踏破虚空直接降临到了魔界裂隙" in res.merged_text
    assert ">>>>>>> 移动端修改" in res.merged_text
