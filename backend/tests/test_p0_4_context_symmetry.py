"""P0-4 上下文对称与口径纠偏的棘轮测试。

三件事都曾是「声称与代码不一致」：
1. 显式勾选的参考作品 KB 只在回落臂注入，DSH 流式主臂静默忽略；
2. 只读档人设写「不能跨会话记事」，与情节记忆实际注入矛盾；
3. agents.md 写「助手 profile 无工具 / ASSISTANT_ENGINE 默认 legacy」，与代码脱节。

流式主臂是 3000 行生成器、真跑要模型，这里用源码级断言钉住注入点位置：
参考 KB 检索必须出现在 DSH 主臂组 prompt 之前（run_assistant_stream 调用之前），
且 context_manifest 必须有 reference_kb 清单项。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_reference_kb_injected_in_dsh_stream_arm():
    src = _read("backend/app/api/ai.py")
    arm_start = src.index("引擎选择点（流式主线")
    dsh_call = src.index("dsh_bridge.run_assistant_stream(", arm_start)
    inject = src.index("P0-4：显式勾选的参考作品 KB 注入 DSH 主臂", arm_start)
    assert arm_start < inject < dsh_call
    # 注入必须真的挂进 msgs 并发来源事件，不是只检索不使用
    block = src[inject:dsh_call]
    assert "_with_web_evidence(msgs, _ref_kb_block)" in block
    assert 'emit("sources"' in block
    assert "reference_novel_ids" in block


def test_reference_kb_in_context_manifest():
    src = _read("backend/app/api/ai.py")
    assert '"id": "reference_kb"' in src


def test_persona_memory_wording_matches_injection():
    for rel in (
        "dsh/lzh-plugin/profile-brain/cordis.patch.yml",
        "dsh/lzh-plugin/profile-kernel/cordis.patch.yml",
    ):
        text = _read(rel)
        assert "不能跨会话记事" not in text, rel
        assert "跨会话记忆由系统按相关性把历史片段带进本轮" in text, rel


def test_agents_md_engine_wording_matches_code():
    text = _read("agents.md")
    assert "默认 legacy" not in text
    assert "助手专用 profile（**无工具**）" not in text
    assert "DSH 为唯一 Agent 对话主引擎" in text
