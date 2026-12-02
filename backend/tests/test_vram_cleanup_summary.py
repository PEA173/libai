# backend/tests/test_vram_cleanup_summary.py
"""显存净化与清理中心 — 可回收汇总统计单元测试。

背景（2026-10-22）：显存清理中心整合进本地推理引擎面板显卡卡片，
新增「一键净化」与「预计可回收显存」徽标，汇总数字由后端
`_summarize_vram_programs` 统一计算，前端与面板共用同一口径。

覆盖：
- 只有「可强杀 + OS 存活 + 显存已知」的程序计入 reclaimable_mb；
- 受保护（can_kill=False）与回收中（os_alive=False）的程序不计入可回收；
- 显存数值未知（WDDM 未知）的程序计入 killable_programs 但不虚报 MB；
- 空列表返回零值汇总（形状稳定，前端无需防御）。
"""
from app.api.health import _summarize_vram_programs


class TestSummarizeVramPrograms:
    def test_only_killable_alive_known_counted(self):
        data = [
            # 可强杀、存活、显存已知 → 计入
            {"name": "farmer.exe", "can_kill": True, "os_alive": True,
             "used_mem_known": True, "used_mem_mb": 198.8},
            # 可强杀、存活、显存未知（WDDM）→ 计入条数，不计入 MB
            {"name": "mystery.exe", "can_kill": True, "os_alive": True,
             "used_mem_known": False, "used_mem_mb": -1},
            # 受保护 → 完全不计入
            {"name": "backend.exe", "can_kill": False, "os_alive": True,
             "used_mem_known": True, "used_mem_mb": 157.4},
            # 回收中（OS 已死，GPU 上下文回收中）→ 不计入
            {"name": "dying.exe", "can_kill": False, "os_alive": False,
             "used_mem_known": True, "used_mem_mb": 57.0},
        ]
        s = _summarize_vram_programs(data)
        assert s["killable_programs"] == 2
        assert s["total_programs"] == 4
        assert s["reclaimable_known"] is True
        assert abs(s["reclaimable_mb"] - 198.8) < 0.05

    def test_empty_list_returns_zero_summary(self):
        s = _summarize_vram_programs([])
        assert s == {
            "reclaimable_mb": 0.0,
            "reclaimable_known": False,
            "killable_programs": 0,
            "total_programs": 0,
        }

    def test_all_unknown_memory_marks_reclaimable_unknown(self):
        data = [
            {"name": "a.exe", "can_kill": True, "os_alive": True,
             "used_mem_known": False, "used_mem_mb": -1},
            {"name": "b.exe", "can_kill": True, "os_alive": True,
             "used_mem_known": False, "used_mem_mb": -1},
        ]
        s = _summarize_vram_programs(data)
        assert s["killable_programs"] == 2
        assert s["reclaimable_known"] is False
        assert s["reclaimable_mb"] == 0.0

    def test_bad_memory_value_does_not_crash(self):
        data = [
            {"name": "a.exe", "can_kill": True, "os_alive": True,
             "used_mem_known": True, "used_mem_mb": "not-a-number"},
            {"name": "b.exe", "can_kill": True, "os_alive": True,
             "used_mem_known": True, "used_mem_mb": 102.4},
        ]
        s = _summarize_vram_programs(data)
        assert s["killable_programs"] == 2
        assert s["reclaimable_known"] is True
        assert abs(s["reclaimable_mb"] - 102.4) < 0.05
