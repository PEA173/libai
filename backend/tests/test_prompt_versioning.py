# backend/tests/test_prompt_versioning.py
"""
Prompt Registry + Evaluation Engine 闭环测试

覆盖：
  - 注册 / 创建 draft / Diff / 发布（写文件生效）/ 回滚（线性历史）
  - 评测门禁（require_eval）与回归 FAIL 禁止发布
  - 磁盘同步（config/prompts 外部编辑 → 新发布版本）
  - 审计日志完整性
  - 评测计分（LLM-as-judge + 关键词混合）、基线 vs 候选回归判定
"""
import json

import aiosqlite
import pytest

from app.services import prompt_evaluation as pe
from app.services import prompt_versioning as pv


# ============================================================
# 夹具
# ============================================================

@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "prompt_versioning_test.db")


@pytest.fixture
async def env(monkeypatch, tmp_path, db_path):
    """独立临时库 + 独立 prompts/skills 目录，隔离真实仓库数据"""

    async def fake_standalone(name="app"):
        conn = await aiosqlite.connect(db_path)
        conn.row_factory = aiosqlite.Row
        return conn

    monkeypatch.setattr(pv, "get_standalone_db", fake_standalone)
    monkeypatch.setattr(pe, "get_standalone_db", fake_standalone)

    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    monkeypatch.setattr(pv, "PROMPTS_DIR", prompts_dir)
    monkeypatch.setattr(pv, "SKILLS_DIR", skills_dir)
    # 内置技能层（config/skills）也必须隔离：技能全量迁移后该目录有 120+ 个包，
    # 不 patch 会让 sync_from_disk / publish 扫到生产技能并把结果写回生产文件
    # （2026-10-23 实测：registered 变成 123 而非 1）。
    monkeypatch.setattr(pv, "BUILTIN_SKILLS_DIR", skills_dir)
    # ③ 隔离 legacy 导入的外部输入：真实 model_config.json / config/prompts
    # 不得影响测试（否则有用户编辑的机器上用例结果漂移）
    from app.core import llm_helper, prompt_registry
    # 必须是 Path：safe_load_json 依赖 path.exists()（patch 成 str 会让
    # load_model_config / legacy 导入静默走 except 分支）
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", tmp_path / "model_config.json")
    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", prompts_dir)
    # 技能层同样隔离：否则 get_prompt 优先命中生产 config/skills，
    # 「publish → 消费点」链路断言读到的是生产正文而非本次发布内容。
    monkeypatch.setattr(prompt_registry, "SKILLS_DIR", skills_dir)
    return {"prompts_dir": prompts_dir, "skills_dir": skills_dir, "db_path": db_path}


# ============================================================
# 版本 / Diff / 发布 / 回滚
# ============================================================

async def test_register_create_diff_publish_rollback(env):
    await pv.register_prompt(
        "demo", feature="test", title="演示",
        initial_content="第一版：写一个开头", actor="tester",
    )
    entry = await pv.get_prompt_entry("demo")
    assert entry["current_version"] == 1
    assert entry["published_version"] == 1

    created = await pv.create_version(
        "demo", "第二版：写一个悬念开头", author="ai", reason="强化钩子"
    )
    assert created["version"] == 2
    assert created["status"] == "draft"
    assert "第二版" in created["diff"]

    diff = await pv.diff_versions("demo", 1, 2)
    assert "-第一版" in diff["diff"] and "+第二版" in diff["diff"]

    # 发布 = 写文件（既有 get_prompt 即刻生效）
    pub = await pv.publish_version("demo", 2, actor="ai", reason="验证通过")
    assert pub["success"] and pub["previous_version"] == 1
    file_path = env["prompts_dir"] / "demo.md"
    assert file_path.read_text(encoding="utf-8") == "第二版：写一个悬念开头"

    entry = await pv.get_prompt_entry("demo")
    assert entry["published_version"] == 2
    versions = {v["version"]: v["status"] for v in await pv.list_versions("demo")}
    assert versions[2] == "published"
    assert versions[1] == "archived"

    # 回滚：以旧内容生成新版本 v3 并发布，历史不销毁
    rb = await pv.rollback_prompt("demo", 1, actor="user", reason="新版本效果差")
    assert rb["new_version"] == 3 and rb["restored_from"] == 1
    assert file_path.read_text(encoding="utf-8") == "第一版：写一个开头"
    versions = {v["version"]: v["status"] for v in await pv.list_versions("demo")}
    assert set(versions) == {1, 2, 3}
    assert versions[3] == "published" and versions[2] == "archived"

    # 审计链完整
    actions = [a["action"] for a in await pv.audit_log(prompt_id="demo")]
    assert actions == ["rollback", "publish", "create_version", "register"]


async def test_create_version_rejects_duplicate_and_missing_prompt(env):
    await pv.register_prompt("dup", initial_content="abc")
    with pytest.raises(ValueError, match="相同"):
        await pv.create_version("dup", "abc", author="ai")
    with pytest.raises(ValueError, match="未注册"):
        await pv.create_version("nope", "content")
    with pytest.raises(ValueError, match="不能为空"):
        await pv.create_version("dup", "   ")


async def test_publish_gate_requires_eval(env):
    await pv.register_prompt("gated", initial_content="v1")
    await pv.create_version("gated", "v2 改进", author="ai")

    with pytest.raises(ValueError, match="尚未通过评测"):
        await pv.publish_version("gated", 2, require_eval=True)

    forced = await pv.publish_version("gated", 2, require_eval=True, force=True)
    assert forced["success"] and forced["forced"] is True

    audit = await pv.audit_log(prompt_id="gated")
    assert any(a["action"] == "publish" and "force" in a["detail"] for a in audit)


async def test_disk_sync_registers_and_tracks_external_edits(env):
    target = env["prompts_dir"] / "synced.md"
    target.write_text("外部编辑的第一版", encoding="utf-8")

    r1 = await pv.sync_from_disk()
    assert r1["registered"] == 1
    entry = await pv.get_prompt_entry("synced")
    assert entry["published_version"] == 1 and entry["activation"] == "prompt_file"

    # 外部改文件 → 同步登记为新发布版本
    target.write_text("外部编辑的第二版", encoding="utf-8")
    r2 = await pv.sync_from_disk()
    assert r2["updated"] == 1
    entry = await pv.get_prompt_entry("synced")
    assert entry["current_version"] == 2 and entry["published_version"] == 2

    r3 = await pv.sync_from_disk()
    assert r3["unchanged"] == 1

    content = await pv.get_effective_content("synced")
    assert content == "外部编辑的第二版"


async def test_sync_registers_skill_files(env):
    skill_file = env["skills_dir"] / "开篇钩子.md"
    skill_file.write_text("---\nname: 开篇钩子\n---\n\n## Prompt\n技能正文", encoding="utf-8")

    await pv.sync_from_disk()
    entry = await pv.get_prompt_entry("skill.开篇钩子")
    assert entry is not None
    assert entry["owner"] == "skill"
    assert entry["activation"] == "skill_file"
    # 技能发布写回技能文件本身
    await pv.create_version("skill.开篇钩子", "改过的技能正文", author="ai")
    await pv.publish_version("skill.开篇钩子", 2, actor="ai")
    assert "改过的技能正文" in skill_file.read_text(encoding="utf-8")


async def test_sync_after_skill_write_never_raises(env, monkeypatch):
    """技能保存后的版本同步是旁路：成功即入库，失败只返回 success=False，绝不反噬主链路"""
    skill_file = env["skills_dir"] / "即时同步.md"
    skill_file.write_text("技能正文", encoding="utf-8")

    ok = await pv.sync_after_skill_write("skill_api", "即时同步")
    assert ok["success"] is True and ok["registered"] == 1
    assert await pv.get_prompt_entry("skill.即时同步") is not None

    async def _boom():
        raise RuntimeError("db locked")

    monkeypatch.setattr(pv, "sync_from_disk", _boom)
    bad = await pv.sync_after_skill_write("skill_api", "即时同步")
    assert bad["success"] is False and "db locked" in bad["error"]


# ============================================================
# 评测引擎
# ============================================================

def _fake_llm_factory(good_word: str = "优质"):
    """按 prompt 内容决定产出质量的假 LLM：prompt 含 good_word → 高分"""

    async def fake_call_llm(messages, **kwargs):
        head = messages[0].get("content") or ""
        if "评测员" in head:  # judge 调用（_JUDGE_SYSTEM 特征词）
            payload = json.loads(messages[1]["content"])
            sys_prompt = payload.get("system_prompt", "")
            score = 9 if good_word in sys_prompt else 2
            return json.dumps(
                {"score": score, "reasons": "命中/未命中关键词与指令", "checks": []},
                ensure_ascii=False,
            )
        # 生成调用
        return f"{good_word}输出：符合要求" if good_word in head else "劣质输出"

    return fake_call_llm


async def test_evaluation_scores_backfills_and_gates(env, monkeypatch):
    monkeypatch.setattr("app.core.llm_helper.call_llm", _fake_llm_factory())

    await pv.register_prompt("quality_check", initial_content="要求：输出必须优质")
    await pe.add_case(
        "quality_check", "基础产出",
        rubric="必须包含关键词且结构完整",
        expect_keywords=["优质"],
        weight=1.0,
    )

    # v1 = 优质 prompt → judge 9 + 关键词全中 → 0.6*9+0.4*10=9.4 → 94 分
    run = await pe.run_evaluation("quality_check", 1, actor="tester")
    assert run["score"] == pytest.approx(94.0)
    assert run["passed"] is True
    assert "PASS" in run["gate_detail"]

    ver = await pv.get_version("quality_check", 1)
    assert ver["eval_score"] == pytest.approx(94.0)
    # 已发布版本评测只回填分数，不降级 published 状态
    assert ver["status"] == "published"

    # 评测后发布门禁放行
    pub = await pv.publish_version("quality_check", 1, actor="tester", require_eval=True)
    assert pub["success"]


async def test_compare_detects_regression(env, monkeypatch):
    monkeypatch.setattr("app.core.llm_helper.call_llm", _fake_llm_factory())

    await pv.register_prompt("reg", initial_content="优质 的提示词")
    await pe.add_case("reg", "c1", expect_keywords=["优质"], weight=1.0)

    base = await pe.run_evaluation("reg", 1, actor="tester")
    assert base["passed"] is True

    await pv.create_version("reg", "劣质 的提示词", author="ai", reason="故意退化")
    cmp = await pe.compare_versions("reg", 1, 2, actor="tester")

    assert cmp["baseline_score"] == pytest.approx(base["score"])
    assert cmp["delta"] < -2
    assert cmp["passed"] is False
    assert "FAIL" in cmp["gate_detail"]

    # draft 版本评测后状态流转为 evaluated 且分数回填
    ver2 = await pv.get_version("reg", 2)
    assert ver2["status"] == "evaluated"
    assert ver2["eval_score"] is not None

    # 回归 FAIL → 发布门禁拦截
    with pytest.raises(ValueError, match="未通过"):
        await pv.publish_version("reg", 2, actor="ai", require_eval=True)
    forced = await pv.publish_version("reg", 2, actor="ai", require_eval=True, force=True)
    assert forced["success"] and forced["forced"] is True

    # 评测记录可回查
    runs = await pe.list_runs("reg")
    assert len(runs) >= 2
    audit_actions = [a["action"] for a in await pv.audit_log(prompt_id="reg")]
    assert "evaluate" in audit_actions


async def test_evaluation_requires_registered_prompt_and_cases(env):
    with pytest.raises(ValueError, match="未注册"):
        await pe.run_evaluation("ghost", 1)
    await pv.register_prompt("no_case", initial_content="x")
    with pytest.raises(ValueError, match="评测用例"):
        await pe.run_evaluation("no_case", 1)


# ============================================================
# Evaluation Governance（评审可靠性 + 门禁收紧）
# ============================================================

def _judge_only_llm(scores, outputs=None):
    """生成产出固定，评审按 scores 轮流返回（用于中位数/地板判定）"""

    async def fake_call_llm(messages, **kwargs):
        head = messages[0].get("content") or ""
        if "评测员" in head:
            s = scores.pop(0) if len(scores) > 1 else scores[0]
            return json.dumps({"score": s, "reasons": "轮转评审", "checks": []},
                              ensure_ascii=False)
        return (outputs or {}).get("head_default", "产出内容")

    return fake_call_llm


async def test_judge_median_resists_outlier_score(env, monkeypatch):
    """单次评审给 0 分的离群分不应拉垮整体：3 次取中位数"""
    async def fake_call_llm(messages, **kwargs):
        head = messages[0].get("content") or ""
        if "评测员" in head:
            # 第一次离群 0，后两次 9 → 中位数 9（旧实现取第一次会得 0）
            fake_call_llm.n += 1
            s = 0 if fake_call_llm.n == 1 else 9
            return json.dumps({"score": s, "reasons": "", "checks": []}, ensure_ascii=False)
        return "优质产出"
    fake_call_llm.n = 0
    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_call_llm)

    await pv.register_prompt("median_demo", initial_content="要求：优质")
    await pe.add_case("median_demo", "c1", expect_keywords=["优质"])

    run = await pe.run_evaluation("median_demo", 1, actor="tester")
    judged = run["cases"][0]
    assert judged["judge_scores"] == [0.0, 9.0, 9.0]
    assert judged["judge_score"] == 9.0  # 中位数，不是第一次也不是平均值
    assert run["passed"] is True


async def test_judge_partial_failure_still_scores(env, monkeypatch):
    """3 次评审失败 2 次：按成功样本取中位数并在 reasons 里如实标注"""
    async def fake_call_llm(messages, **kwargs):
        head = messages[0].get("content") or ""
        if "评测员" in head:
            fake_call_llm.n += 1
            if fake_call_llm.n <= 2:
                raise RuntimeError("judge 超时")
            return json.dumps({"score": 8, "reasons": "ok", "checks": []}, ensure_ascii=False)
        return "优质产出"
    fake_call_llm.n = 0
    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_call_llm)

    await pv.register_prompt("partial_judge", initial_content="要求：优质")
    await pe.add_case("partial_judge", "c1", expect_keywords=["优质"])
    run = await pe.run_evaluation("partial_judge", 1, actor="tester")
    judged = run["cases"][0]
    assert judged["judge_score"] == 8.0
    assert "次评审失败" in judged["reasons"]


async def test_keyword_floor_overrides_generous_judge(env, monkeypatch):
    """评审打高分但关键词大面积缺失 → keyword_floor 否决（确定性信号压过主观分）"""
    async def fake_call_llm(messages, **kwargs):
        head = messages[0].get("content") or ""
        if "评测员" in head:
            return json.dumps({"score": 10, "reasons": "完美", "checks": []}, ensure_ascii=False)
        return "这里只提到悬念"  # 3 个关键词命中 1 个 → 1/3
    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_call_llm)

    await pv.register_prompt("kw_floor", initial_content="要求：悬念 结构 文风")
    await pe.add_case("kw_floor", "c1", expect_keywords=["悬念", "结构", "文风"])

    run = await pe.run_evaluation("kw_floor", 1, actor="tester")
    # 分数本身不低：0.6*10 + 0.4*(1/3)*10 ≈ 7.33 → 73.3 ≥ min_score 70
    assert run["score"] >= pe.DEFAULT_MIN_SCORE
    assert run["keyword_ratio"] == pytest.approx(0.333, abs=0.01)
    assert run["passed"] is False
    assert "keyword_floor" in run["gate_detail"] and "FAIL" in run["gate_detail"]


async def test_publish_gate_recomputes_lenient_run(env, monkeypatch):
    """跑评测时传宽松阈值洗出的 passed=True，发布时按当前默认阈值复算 → 拦下"""
    async def fake_call_llm(messages, **kwargs):
        head = messages[0].get("content") or ""
        if "评测员" in head:
            return json.dumps({"score": 4, "reasons": "平庸", "checks": []}, ensure_ascii=False)
        return "平庸产出"
    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_call_llm)

    await pv.register_prompt("launder", initial_content="平庸的提示词")
    await pv.create_version("launder", "平庸的提示词 v2", author="ai", reason="测试")
    await pe.add_case("launder", "c1", expect_keywords=["平庸"])

    # 宽松阈值评测：0.6*4+0.4*10=6.4 → 64 分，低于当前默认 70，
    # 但在 min_score=50 下 run 自记 passed=True
    run = await pe.run_evaluation(
        "launder", 2, actor="tester", min_score=50.0, keyword_floor=0.0,
    )
    assert run["score"] == pytest.approx(64.0)
    assert run["passed"] is True

    # 发布门禁按当前默认（min_score=70）复算 → 拒绝
    with pytest.raises(ValueError, match="未通过"):
        await pv.publish_version("launder", 2, actor="tester", require_eval=True)
    forced = await pv.publish_version("launder", 2, actor="tester",
                                      require_eval=True, force=True)
    assert forced["success"] and forced["forced"] is True


async def test_case_deltas_pinpoint_regressed_case(env, monkeypatch):
    """对比评测返回逐用例 delta：稳定用例不动，退化用例被点名"""
    async def fake_call_llm(messages, **kwargs):
        head = messages[0].get("content") or ""
        if "评测员" in head:  # 评审分两版相同（都含「优质」），差异只能来自关键词硬校验
            return json.dumps({"score": 9, "reasons": "", "checks": []}, ensure_ascii=False)
        # 生成：改版 prompt 产出缺关键词的输出
        if "改版" in head:
            return "劣质产出"
        return "优质产出"
    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_call_llm)

    await pv.register_prompt("deltas", initial_content="优质 要求")
    await pe.add_case("deltas", "稳定用例", weight=1.0)          # 无关键词 → 两版同分
    await pe.add_case("deltas", "敏感用例", expect_keywords=["优质"], weight=1.0)

    base = await pe.run_evaluation("deltas", 1, actor="tester")
    assert base["passed"] is True  # 90 与 94 的均值 92

    await pv.create_version("deltas", "优质 要求（改版）", author="ai", reason="测试")
    cmp = await pe.compare_versions("deltas", 1, 2, actor="tester")

    assert len(cmp["case_deltas"]) == 2
    by_name = {d["name"]: d for d in cmp["case_deltas"]}
    assert by_name["稳定用例"]["delta"] == 0 and by_name["稳定用例"]["regressed"] is False
    assert by_name["敏感用例"]["delta"] < 0 and by_name["敏感用例"]["regressed"] is True
    # 总分回归也应被门禁拦下（评审分相同但关键词地板 + 回归双杀）
    assert cmp["passed"] is False


async def test_judge_model_separate_from_generator(env, monkeypatch):
    """judge_model 与生成 model 分离：评审调用带上独立 model，生成调用不带"""
    seen = {"gen_models": [], "judge_models": []}

    async def fake_call_llm(messages, **kwargs):
        head = messages[0].get("content") or ""
        if "评测员" in head:
            seen["judge_models"].append(kwargs.get("model", ""))
            return json.dumps({"score": 9, "reasons": "", "checks": []}, ensure_ascii=False)
        seen["gen_models"].append(kwargs.get("model", ""))
        return "产出"
    monkeypatch.setattr("app.core.llm_helper.call_llm", fake_call_llm)

    await pv.register_prompt("sep_model", initial_content="x")
    await pe.add_case("sep_model", "c1")
    await pe.run_evaluation(
        "sep_model", 1, actor="tester", model="gen-model", judge_model="judge-model",
    )
    assert set(seen["gen_models"]) == {"gen-model"}
    assert set(seen["judge_models"]) == {"judge-model"}
    assert all(m == "judge-model" for m in seen["judge_models"])


def test_compute_gate_pure_function():
    """门禁纯函数：三道独立判定，供评测与发布复算共用"""
    # 绝对阈值
    assert pe.compute_gate(69.9, None, [], min_score=70.0)["passed"] is False
    assert pe.compute_gate(70.0, None, [], min_score=70.0)["passed"] is True
    # 回归容忍
    g = pe.compute_gate(80.0, 83.0, [], tolerance=2.0, min_score=70.0)
    assert g["passed"] is False and g["delta"] == -3.0
    g = pe.compute_gate(81.0, 83.0, [], tolerance=2.0, min_score=70.0)
    assert g["passed"] is True
    # 关键词地板（只算配置了关键词的用例，无关键词用例不参与）
    cases = [
        {"error": "", "keywords_configured": True, "keyword_ratio": 0.4, "weight": 1.0},
        {"error": "", "keywords_configured": False, "keyword_ratio": 1.0, "weight": 9.0},
    ]
    g = pe.compute_gate(90.0, None, cases, min_score=70.0, keyword_floor=0.6)
    assert g["keyword_ratio"] == pytest.approx(0.4)
    assert g["passed"] is False  # 高总分也压不过关键词地板
    # 评测失败的用例不参与关键词聚合
    bad = [{"error": "timeout", "keywords_configured": True, "keyword_ratio": 0.0, "weight": 1.0}]
    assert pe.compute_gate(90.0, None, bad, min_score=70.0)["keyword_ratio"] is None


def test_parse_json_block_tolerates_fences():
    data = pe._parse_json_block('```json\n{"score": 7, "reasons": "ok"}\n```')
    assert data["score"] == 7
    data2 = pe._parse_json_block('前置说明 {"score": 8} 后置')
    assert data2["score"] == 8
    with pytest.raises(ValueError):
        pe._parse_json_block("没有 JSON")


def test_render_prompt_falls_back_on_bad_placeholders():
    assert pe._render_prompt("Hello {name}", {"name": "世界"}) == "Hello 世界"
    # 占位符缺失 / 花括号冲突 → 保持原文
    assert pe._render_prompt("Hello {missing}", {"name": "x"}) == "Hello {missing}"
    assert pe._render_prompt('JSON 例：{"a": 1}', {"name": "x"}) == 'JSON 例：{"a": 1}'


# ============================================================
# 受控 Prompt 生效闭环（首个采用者：Aris 身份声明）
# ============================================================

async def test_aris_identity_publish_reaches_layer1(env, monkeypatch):
    """端到端：注册 → 建版 → 发布写文件 → PromptLayerAssembler 层 1 换上新身份。

    钉死三件事：① 发布真的改变层 1（不只写进库）② 层 1 的身份缓存不吃旧值
    ③ 公理锁不随身份一起被注册表带走。
    """
    import app.core.prompt_registry as pr
    from app.core.prompt_layer_assembler import ARIS_IDENTITY_DEFAULT, PromptLayerAssembler

    prompts_dir = env["prompts_dir"]
    monkeypatch.setattr(pr, "PROMPTS_DIR", prompts_dir)
    # 类级缓存先清空，teardown 由 monkeypatch 还原，不污染其他用例
    monkeypatch.setattr(PromptLayerAssembler, "_layer1_cache", None)
    monkeypatch.setattr(PromptLayerAssembler, "_layer1_identity_key", None)

    assembler = PromptLayerAssembler()
    text1 = assembler.assemble_layer1_static([])
    assert ARIS_IDENTITY_DEFAULT.strip() in text1
    assert "HARDWIRED BASE AXIOM" in text1  # 公理锁不受注册表影响

    await pv.register_prompt(
        "aris_identity", feature="global_ai",
        initial_content=ARIS_IDENTITY_DEFAULT, actor="test",
    )
    await pv.create_version(
        "aris_identity", "\n你是完成身份迭代的 Aris V2。", author="ai", reason="身份迭代验证"
    )
    pub = await pv.publish_version("aris_identity", 2, actor="ai")
    assert pub["success"]
    assert (prompts_dir / "aris_identity.md").exists()

    text2 = assembler.assemble_layer1_static([])
    assert "Aris V2" in text2
    assert ARIS_IDENTITY_DEFAULT.strip() not in text2
    assert "HARDWIRED BASE AXIOM" in text2


# ============================================================
# 迁移批次：层 1 输出格式块 / grounding 硬约束 / 7 审读 Agent
# ============================================================

async def test_layer1_output_format_publish_reaches_assembler(env, monkeypatch):
    """端到端：层 1 输出格式块（tool_call 协议）发布后组装器换用新格式，公理锁不受影响。"""
    import app.core.prompt_registry as pr
    from app.core.prompt_layer_assembler import (
        LAYER1_OUTPUT_FORMAT_DEFAULT,
        PromptLayerAssembler,
    )

    prompts_dir = env["prompts_dir"]
    monkeypatch.setattr(pr, "PROMPTS_DIR", prompts_dir)
    monkeypatch.setattr(pr, "_cache", {})
    monkeypatch.setattr(PromptLayerAssembler, "_layer1_cache", None)
    monkeypatch.setattr(PromptLayerAssembler, "_layer1_output_format_key", None)

    assembler = PromptLayerAssembler()
    text1 = assembler.assemble_layer1_static([])
    assert LAYER1_OUTPUT_FORMAT_DEFAULT.strip() in text1
    assert "HARDWIRED BASE AXIOM" in text1

    await pv.register_prompt(
        "layer1_output_format", feature="global_ai",
        initial_content=LAYER1_OUTPUT_FORMAT_DEFAULT, actor="test",
    )
    await pv.create_version(
        "layer1_output_format",
        "== 输出格式 ==\n【V2 格式】需要工具时输出 tool_call JSON",
        author="ai", reason="格式迭代验证",
    )
    pub = await pv.publish_version("layer1_output_format", 2, actor="ai")
    assert pub["success"]
    assert (prompts_dir / "layer1_output_format.md").exists()

    # 四 key 缓存不吃旧格式：发布即换新
    text2 = assembler.assemble_layer1_static([])
    assert "【V2 格式】" in text2
    assert LAYER1_OUTPUT_FORMAT_DEFAULT.strip() not in text2
    assert "HARDWIRED BASE AXIOM" in text2  # 公理锁不随格式块被带走


async def test_grounding_constraint_uses_registry(env, monkeypatch):
    """get_grounding_constraint：无文件回落代码 default，有文件以文件为准。"""
    import app.core.prompt_registry as pr
    from app.core.creative_agent_loop import (
        GROUNDING_HARD_CONSTRAINT,
        get_grounding_constraint,
    )

    monkeypatch.setattr(pr, "PROMPTS_DIR", env["prompts_dir"])
    monkeypatch.setattr(pr, "_cache", {})

    assert get_grounding_constraint() == GROUNDING_HARD_CONSTRAINT.strip()

    (env["prompts_dir"] / "agent_grounding_hard_constraint.md").write_text(
        "【硬约束 V2】只回答有据内容", encoding="utf-8"
    )
    assert get_grounding_constraint() == "【硬约束 V2】只回答有据内容"


async def test_review_agent_system_prompt_uses_registry(env, monkeypatch):
    """审读 Agent 经 BaseReviewAgent.system_prompt 走 Registry：文件覆盖、缺文件回落类 default。"""
    import app.core.prompt_registry as pr
    from app.services.proseforge.agents.reader import ReaderAgent

    monkeypatch.setattr(pr, "PROMPTS_DIR", env["prompts_dir"])
    monkeypatch.setattr(pr, "_cache", {})

    agent = ReaderAgent()
    assert agent.system_prompt == ReaderAgent.SYSTEM_PROMPT.strip()

    (env["prompts_dir"] / "review_reader.md").write_text(
        "审读 V2：先看钩子再看文笔", encoding="utf-8"
    )
    assert agent.system_prompt == "审读 V2：先看钩子再看文笔"


async def test_register_adopted_prompts_and_seed_idempotent(env):
    """接入清单：25 条全部注册为 prompt_file + 播种种子用例；重复执行零副作用。"""
    from app.services import prompt_adoption as pa

    expected = {
        "aris_identity", "layer1_output_format", "agent_grounding_hard_constraint",
        "assistant_tool_planner",
        "review_reader", "review_prose", "review_plot", "review_detail",
        "review_continuity", "review_character", "review_chief_editor",
        "incubate_stage_category", "incubate_stage_title", "incubate_stage_intro",
        "incubate_stage_world", "incubate_stage_gold_finger",
        "incubate_stage_characters", "incubate_stage_outline",
        # ③ 迁移新增 7 条
        "ai_prose_generation_skeleton", "ai_prose_candidate_skeleton",
        "incubate_assistant_chat", "incubate_assistant_draft", "incubate_ranking_scan",
        "market_analysis_prompt", "ranking_analysis_prompt",
    }
    r1 = await pa.register_adopted_prompts(actor="test")
    assert set(r1["registered"]) == expected

    for pid in expected:
        entry = await pv.get_prompt_entry(pid)
        assert entry is not None, pid
        assert entry["activation"] == pv.ACT_PROMPT_FILE, pid
        assert entry["published_version"] == 1, pid
        # aris_identity 多一个「身份收敛合并草稿」（current=2、未发布）；其余注册即 v1 无草稿
        expected_current = 2 if pid == "aris_identity" else 1
        assert entry["current_version"] == expected_current, pid
        # ③ source_mode 机器可验证
        assert entry["source_mode"] == "canonical_registry", pid

    # 种子用例：协议块 2 条（tool_call/finish），其余各 1 条（规划器 2 条）
    layer1_cases = await pe.list_cases("layer1_output_format", enabled_only=False)
    assert {c["name"] for c in layer1_cases} == {"tool_call_protocol", "finish_protocol"}
    assert len(await pe.list_cases("review_reader", enabled_only=False)) == 1
    assert len(await pe.list_cases("agent_grounding_hard_constraint", enabled_only=False)) == 1
    planner_cases = await pe.list_cases("assistant_tool_planner", enabled_only=False)
    assert {c["name"] for c in planner_cases} == {"done_when_no_tool_needed", "web_search_routing"}
    assert len(await pe.list_cases("incubate_stage_title", enabled_only=False)) == 1

    # 幂等：重复注册不插新版本，重复播种 0 条
    r2 = await pa.register_adopted_prompts(actor="test")
    assert set(r2["registered"]) == expected
    assert all(s["seeded"] == 0 for s in r2["seeded"])
    entry = await pv.get_prompt_entry("layer1_output_format")
    assert entry["current_version"] == 1
    assert len(await pe.list_cases("layer1_output_format", enabled_only=False)) == 2


async def test_ensure_seed_cases_respects_existing_and_disabled(env):
    """播种幂等语义：已有用例不覆盖；人工禁用视为明确意图，重启不复活。"""
    seeds = [{"name": "c1", "context": "ctx", "rubric": "r", "expect_keywords": ["k"]}]
    r1 = await pe.ensure_seed_cases("seed_demo", seeds)
    assert r1 == {"prompt_id": "seed_demo", "seeded": 1, "existing": 0}

    r2 = await pe.ensure_seed_cases("seed_demo", seeds)
    assert r2["seeded"] == 0 and r2["existing"] == 1

    cases = await pe.list_cases("seed_demo", enabled_only=False)
    await pe.set_case_enabled(cases[0]["id"], False)
    r3 = await pe.ensure_seed_cases("seed_demo", seeds)
    assert r3["seeded"] == 0
    still = await pe.list_cases("seed_demo", enabled_only=False)
    assert len(still) == 1 and still[0]["enabled"] is False


async def test_pending_adoption_ledger_and_effective_flag(env):
    """待接入台账：动态拼接类如实上账 pending_adoption、零版本（不冒充可发布内容）。

    发布 pending 内容不拦截（预置是合法顺序）但响应如实标 effective=False——
    写文件 ≠ 生效；完成接线后经显式激活提升（register_prompt 传 activation），
    同一发布口径立即标生效。
    """
    from app.services import prompt_adoption as pa

    # 模拟生产库残留：两条旧 pending 登记（零版本）先于 ③ 存在
    await pv.register_prompt(
        "ai_prose_skeleton", feature="creative", title="旧登记",
        description="③ 前残留", activation=pv.ACT_PENDING, actor="legacy")
    await pv.register_prompt(
        "incubate_assistant_persona", feature="incubate", title="旧登记",
        description="③ 前残留", activation=pv.ACT_PENDING, actor="legacy")

    r = await pa.register_adopted_prompts(actor="test")
    # ③ 收敛：pending 剩 2 条（DYNAMIC_ASSEMBLER/OUTSIDE_REGISTRY）；
    # ai_prose_skeleton → generation+candidate（2 key）、
    # incubate_assistant_persona → chat+draft+ranking_scan（3 key）——均已退役
    assert set(r["pending"]) == {"llm_policy_injection", "sub_agent_skeleton"}
    assert set(r["retired"]) == {"ai_prose_skeleton", "incubate_assistant_persona"}
    # 退役行从台账消失
    for pid in ("ai_prose_skeleton", "incubate_assistant_persona"):
        assert await pv.get_prompt_entry(pid) is None, pid
    # 退役幂等：重复启动 not_found 不报错
    r2 = await pa.register_adopted_prompts(actor="test")
    assert set(r2["retired"]) == set()
    # 台账两类互斥：pending 不冒充已接入
    assert not (set(r2["pending"]) & set(r2["registered"]))

    for pid in r["pending"]:
        entry = await pv.get_prompt_entry(pid)
        assert entry["activation"] == pv.ACT_PENDING, pid
        assert entry["current_version"] == 0, pid

    # 列表面（AI 工具 _list_ai_prompts 同源）：version-0 条目不崩，activation 如实可见
    listed = {i["prompt_id"]: i for i in await pv.list_prompts()}
    for pid in r["pending"]:
        assert pid in listed, pid
        assert listed[pid]["activation"] == pv.ACT_PENDING, pid
        assert listed[pid]["published_eval_score"] is None, pid

    # pending 内容预置：发布放行，但响应/审计如实标注「暂不生效」
    await pv.create_version("sub_agent_skeleton", "预置骨架 v1", author="ai", reason="预置")
    pub = await pv.publish_version("sub_agent_skeleton", 1, actor="ai")
    assert pub["success"] and pub["effective"] is False
    assert pub["activation"] == pv.ACT_PENDING

    # 完成接线：显式注册 activation=prompt_file → 激活提升 → 发布标生效
    await pv.register_prompt("sub_agent_skeleton", activation=pv.ACT_PROMPT_FILE, actor="startup")
    entry = await pv.get_prompt_entry("sub_agent_skeleton")
    assert entry["activation"] == pv.ACT_PROMPT_FILE
    await pv.create_version("sub_agent_skeleton", "接线后骨架 v2", author="ai", reason="接线后发布")
    pub2 = await pv.publish_version("sub_agent_skeleton", 2, actor="ai")
    assert pub2["success"] and pub2["effective"] is True
    assert pub2["activation"] == pv.ACT_PROMPT_FILE


async def test_register_without_activation_never_touches_channel(env):
    """register_prompt 不传 activation = 历史行为原样：新建成 pending、已存在不改通道。"""
    await pv.register_prompt("chan_demo", feature="t", initial_content="v1", actor="test")
    entry = await pv.get_prompt_entry("chan_demo")
    assert entry["activation"] == pv.ACT_PENDING

    await pv.register_prompt("chan_demo", activation=pv.ACT_PROMPT_FILE, actor="test")
    entry = await pv.get_prompt_entry("chan_demo")
    assert entry["activation"] == pv.ACT_PROMPT_FILE

    # 不传 activation 的重注册（元数据更新）不把通道打回去
    await pv.register_prompt("chan_demo", feature="other", actor="test")
    entry = await pv.get_prompt_entry("chan_demo")
    assert entry["activation"] == pv.ACT_PROMPT_FILE
    assert entry["current_version"] == 1  # 元数据更新不插版本


async def test_identity_merge_draft_idempotent_and_never_publishes(env):
    """AgentCenter 身份收敛：旧 J.A.R.V.I.S 有价值小节只建一次待确认草稿，绝不自动发布。

    钉死三件事：① 草稿 ≠ 上线（published_version 不动）② 内容是 Aris 基础 + 筛选小节
    （不含第二身份名 J.A.R.V.I.S）③ 重复启动幂等（author 标记防重）。
    """
    from app.services.prompt_adoption import (
        IDENTITY_MERGE_AUTHOR,
        ensure_identity_merge_draft,
    )

    await pv.register_prompt(
        "aris_identity", feature="global_ai", initial_content="基础身份 v1", actor="test"
    )
    r1 = await ensure_identity_merge_draft(actor="test")
    assert r1["created"] is True

    entry = await pv.get_prompt_entry("aris_identity")
    assert entry["current_version"] == 2       # 草稿建出来了
    assert entry["published_version"] == 1     # 线上没动——Draft ≠ Publish

    versions = await pv.list_versions("aris_identity")
    merge = [v for v in versions if v["author"] == IDENTITY_MERGE_AUTHOR]
    assert len(merge) == 1
    assert merge[0]["status"] == "draft"

    ver = await pv.get_version("aris_identity", merge[0]["version"])
    assert ver["content"].startswith("基础身份") is False  # 合并内容基于代码 default 而非测试 v1
    assert "## 运行守则" in ver["content"] and "## 语言风格" in ver["content"]
    assert "J.A.R.V.I.S" not in ver["content"]  # 第二身份名不带入

    # 幂等：再调一次不产生第二个草稿
    r2 = await ensure_identity_merge_draft(actor="test")
    assert r2["created"] is False
    versions = await pv.list_versions("aris_identity")
    assert len([v for v in versions if v["author"] == IDENTITY_MERGE_AUTHOR]) == 1


# ============================================================
# Agent 工具侧
# ============================================================

async def test_capability_tools_converge_errors(env):
    from app.services import ai_capability_tools as tools

    ok = await tools._list_ai_prompts()
    assert ok["success"] and ok["count"] == 0

    bad = await tools._create_prompt_draft("not_registered", "content")
    assert bad["success"] is False and "未注册" in bad["error"]

    await pv.register_prompt("tool_demo", initial_content="v1")
    good = await tools._create_prompt_draft("tool_demo", "v2 内容", reason="测试")
    assert good["success"] and good["version"] == 2


async def test_eval_case_tools_bootstrap_loop(env):
    """AI 自举评测闭环：未注册 Prompt 拒登用例；逗号串关键词归一成列表"""
    from app.services import ai_capability_tools as tools

    bad = await tools._add_prompt_eval_case("ghost", "case")
    assert bad["success"] is False and "未注册" in bad["error"]

    await pv.register_prompt("case_demo", initial_content="v1")
    ok = await tools._add_prompt_eval_case(
        "case_demo", "基础用例",
        rubric="回答必须提到悬念与开头钩子",
        expect_keywords="悬念, 开头",
        weight=2.0,
    )
    assert ok["success"] and ok["id"]

    listed = await tools._list_prompt_eval_cases("case_demo")
    assert listed["count"] == 1
    case = listed["cases"][0]
    assert case["expect_keywords"] == ["悬念", "开头"]
    assert case["weight"] == 2.0
    assert case["rubric"] == "回答必须提到悬念与开头钩子"
