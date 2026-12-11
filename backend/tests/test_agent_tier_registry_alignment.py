"""T-013e 三档 ceiling 与真实注册表对齐 —— 覆盖率 / ghost 棘轮。

钉这些事（全部走真实注册表，不读手抄清单）：
  ① 注册表每个工具都必须在至少一个档位里（覆盖率 100%）；
  ② 每档的键必须能在注册表或「旧名→现名」别名映射里找到（ghost = 0）；
  ③ 规则表（SUBTIER_DENY_TOOLS / CREATIVE_WRITE_ALLOW / INCUBATION_WRITE_ALLOW /
     INCUBATION_ONLY_TOOL_KEYS / CREATIVE_ONLY_TOOL_KEYS / SHARED_CAPABILITY_TOOL_KEYS）
     只许引用注册表里真实存在的工具，且每条都带理由；
  ④ 权限规则的结构性保证：READ 必有归属（两档共有，或被域专属表显式划走），
     WRITE/SYSTEM/DELETE 默认只有 global（除非显式列进白名单）——
     **任何新增工具都不可能停留在「没登记档位」的状态**；
  ⑤ 已评审的 global-only 清单不得被悄悄放宽（删白名单 → 红；加进低档 → 红）；
  ⑥ 新增 READ 自动进共有面、新增 WRITE 自动只有 global（成员派生而非手抄）；
  ⑦ 注册表引导与 main.py 内联注册不得漂移；
  ⑧ T-013f 域差异：孵化与创作**同级不同集**（双向差集都非空、互不包含、都 ⊂ global），
     且两档各自覆盖本域标志性工具（孵化：立项/来源/方法论；创作：章节/守卫/审读/改写）。

棘轮演示（故意破坏 → 变红，验证完记得改回）：
  · 从 CREATIVE_WRITE_ALLOW 删掉 "save_chapter_content" →
    test_creative档必须放行创作核心工具[save_chapter_content] FAILED
  · 把 "delete_novel" 加进 CREATIVE_WRITE_ALLOW →
    test_已评审的global_only清单不得被放宽 FAILED
"""
import pathlib

import pytest

from app.core import agent_tier
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.agent_tier import (
    AgentTier,
    CREATIVE_ONLY_TOOL_KEYS,
    CREATIVE_WRITE_ALLOW,
    INCUBATION_ONLY_TOOL_KEYS,
    INCUBATION_WRITE_ALLOW,
    LEGACY_TOOL_ALIASES,
    MAIN_INLINE_TOOLS,
    SHARED_CAPABILITY_TOOL_KEYS,
    SUBTIER_DENY_TOOLS,
)

# 已评审的 global-only 清单（T-013e 逐条判明的结果，作为**审阅记录**而不是成员来源：
# 档位成员仍由 agent_tier 的规则 + 注册表派生，本清单只负责「不许悄悄放宽」）。
GLOBAL_ONLY_TOOLS_SNAPSHOT = frozenset({
    # 破坏性 / 伪只读
    "delete_novel", "cleanup_test_novels", "episodic_record",
    # 运维面：后台作业 / 工作流 / 学习管线
    # （T-013h：job_start / job_run_queued / workflow_run 内部走 AgentToolRegistry.execute_tool，
    #   不过 authorize_tool；只读过滤集里含 delete_novel / mcp_call_tool → 补门禁前不放低档）
    "job_start", "job_run_queued", "job_cancel", "job_list", "job_status",
    "workflow_run", "run_learn_pipeline",
    # 外部 MCP
    "mcp_add_server", "mcp_call_tool", "mcp_deploy_custom_server",
    "mcp_refresh_tools", "mcp_remove_server",
    # 前端 / 浏览器的**动作面**（T-013h 口径：只读面已抬两档共有，动作面仍 global-only）
    "execute_page_action", "insert_text", "fill_form", "push_notification",
    "query_frontend_registry",
    "browser.interact", "browser.assert", "browser.close_tab",
    # 系统 / 宿主级
    "terminal", "system_install",
    "plugin_install", "plugin_enable", "plugin_disable", "plugin_create",
    "plugin_uninstall", "plugin_translate",
    # AI 能力管理写面（系统级配置）
    "add_prompt_eval_case", "confirm_prompt_proposal", "create_prompt_draft",
    "publish_prompt_version", "reject_prompt_proposal", "rollback_prompt_version",
    # 待裁决：方法论/诊断写入与技能改写（判定不准 → 保守留 global-only）
    "analyze_contradiction", "profile_stakeholder", "slice_society",
    "trace_cognition", "skill.update",
    # 删除类
    "character.delete", "foreshadowing.delete", "outline.delete",
    "timeline.delete", "world_setting.delete",
})

REPO_DIR = pathlib.Path(__file__).resolve().parents[2]
MAIN_PY = REPO_DIR / "backend" / "app" / "main.py"

# 创作域真正的写/写入口工具：本任务点名「开闸后 creative 不得拒」的三个
CREATIVE_CORE = ("add_outline", "save_chapter_content", "update_character")


@pytest.fixture(scope="module", autouse=True)
def aligned_face():
    """按生产 startup 全量注册一遍，并用它重建三档 ceiling。"""
    agent_tier.refresh_ceilings(force=True)
    yield
    agent_tier.refresh_ceilings(force=True)


def _index():
    return agent_tier.registry_tool_index()


def _keys(tier):
    return agent_tier.ceiling_for(tier).tools


def _rebuild():
    agent_tier.refresh_ceilings(force=True)


def _register_scratch(name, permission_level):
    AgentToolRegistry.register_tool(
        name=name,
        description="T-013e 棘轮用例临时注册",
        func=lambda **kwargs: {"ok": True},
        schema={"type": "object", "properties": {}},
        category="tier-ratchet-test",
        permission_level=permission_level,
    )


def _unregister_scratch(*names):
    for name in names:
        AgentToolRegistry.unregister_tool(name)
    _rebuild()


# ============================================================
# ① 覆盖率：注册表每个工具都至少在一个档位里
# ============================================================

def test_注册表每个工具都至少进了一个档位():
    index = _index()
    covered = set()
    for tier in AgentTier:
        covered |= _keys(tier)
    uncovered = sorted(name for name in index if name not in covered)
    assert not uncovered, "这些注册表工具没有任何档位登记（开闸后所有档都调不动）：%s" % uncovered
    assert len(index) == len(_keys(AgentTier.GLOBAL)), "global 必须是注册表全量上限"


def test_注册表工具面非空且覆盖全部注册模块():
    index = _index()
    assert len(index) >= 100, "真实工具面应包含 v10 + crud + plugins + mcp + browser 等全部注册模块"
    for anchor in ("add_outline", "character.create", "plugin_list", "terminal", "browser.open_url"):
        assert anchor in index, anchor


# ============================================================
# ② ghost = 0：每档的键都能落到真实工具或别名上
# ============================================================

@pytest.mark.parametrize("tier", list(AgentTier), ids=lambda t: t.value)
def test_每档的键都能在注册表或别名里找到(tier):
    index = _index()
    ghosts = []
    aliased = {}
    for key in sorted(_keys(tier)):
        if key in index:
            continue
        target = LEGACY_TOOL_ALIASES.get(key)
        if target and target in index:
            aliased[key] = target
            continue
        ghosts.append(key)
    assert not ghosts, "%s 档存在注册表查不到、也没有别名的 ghost 键：%s" % (tier.value, ghosts)
    assert all(target in index for target in aliased.values())


def test_别名机制可用且必须指向真实工具(monkeypatch):
    """ghost 测试认别名：临时把内存里的一个旧名指向真实工具，resolver 必须解析成功。"""
    index = _index()
    monkeypatch.setitem(agent_tier.LEGACY_TOOL_ALIASES, "legacy.sample_tool", "read_chapter_content")
    assert "legacy.sample_tool" not in index
    assert agent_tier.resolve_ceiling_key("legacy.sample_tool") == "read_chapter_content"


def test_现有别名映射不得指向不存在的工具():
    bad = {old: new for old, new in LEGACY_TOOL_ALIASES.items() if new not in _index()}
    assert not bad, "别名指向了注册表里不存在的工具：%s" % bad


# ============================================================
# ③ 规则表只引用真实工具，且每条都带理由
# ============================================================

@pytest.mark.parametrize("rule_name", [
    "SUBTIER_DENY_TOOLS", "CREATIVE_WRITE_ALLOW", "INCUBATION_WRITE_ALLOW",
    "INCUBATION_ONLY_TOOL_KEYS", "CREATIVE_ONLY_TOOL_KEYS",
    "SHARED_CAPABILITY_TOOL_KEYS",
])
def test_规则表只引用注册表真实工具(rule_name):
    rules = getattr(agent_tier, rule_name)
    unknown = sorted(name for name in rules if name not in _index())
    assert not unknown, "%s 引用了注册表里不存在的工具：%s" % (rule_name, unknown)
    no_reason = sorted(name for name, reason in rules.items() if not str(reason).strip())
    assert not no_reason, "%s 里这些条目没有写理由：%s" % (rule_name, no_reason)


def test_低档ceiling是global档的子集():
    global_keys = _keys(AgentTier.GLOBAL)
    for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
        extra = sorted(_keys(tier) - global_keys)
        assert not extra, "%s 档出现 global 上限之外的键：%s" % (tier.value, extra)


# ============================================================
# ④ 权限规则的结构性保证（新增工具不可能「没登记档位」）
# ============================================================

def test_READ权限工具必有明确归属_共有或显式域专属():
    """READ 不再一律「两档都有」：要么共有，要么被域专属表显式划走（带理由）。

    只判「归属是否被决定过」，不判「够不够宽」：
      · 列进 SUBTIER_DENY_TOOLS → 两档都拒（危险 / 伪只读）
      · 列进任一域专属表       → 只进该域（并且不得两档都在或都不在）
      · 都不列                 → 两档共有（检索面）
    """
    index = _index()
    misdecided = []
    for name, permission in index.items():
        if permission != "READ":
            continue
        in_incubation = name in _keys(AgentTier.INCUBATION)
        in_creative = name in _keys(AgentTier.CREATIVE)
        if name in SUBTIER_DENY_TOOLS:
            if in_incubation or in_creative:
                misdecided.append(("denied-but-present", name))
            continue
        if name in INCUBATION_ONLY_TOOL_KEYS or name in CREATIVE_ONLY_TOOL_KEYS:
            if in_incubation == in_creative:
                misdecided.append(("domain-only-but-not-exclusive", name))
            continue
        if not (in_incubation and in_creative):
            misdecided.append(("shared-but-missing", name))
    assert not misdecided, "这些 READ 工具的归属没被规则决定（等于没做决定）：%s" % misdecided


def test_WRITE及以上权限工具默认只有global除非白名单():
    index = _index()
    leaks = []
    for name, permission in index.items():
        if permission == "READ":
            continue
        in_creative = name in _keys(AgentTier.CREATIVE)
        in_incubation = name in _keys(AgentTier.INCUBATION)
        if in_creative and name not in CREATIVE_WRITE_ALLOW:
            leaks.append(("creative", name, permission))
        if in_incubation and name not in INCUBATION_WRITE_ALLOW:
            leaks.append(("incubation", name, permission))
        if permission in ("DELETE", "SYSTEM") and (in_creative or in_incubation):
            leaks.append(("destructive/system", name, permission))
    assert not leaks, "写/系统类工具未经白名单就进了低档：%s" % leaks


def test_每档键数为非平凡值():
    global_n = len(_keys(AgentTier.GLOBAL))
    incubation_n = len(_keys(AgentTier.INCUBATION))
    creative_n = len(_keys(AgentTier.CREATIVE))
    assert global_n == len(_index())
    assert incubation_n > 0 and creative_n > 0
    # 创作档必须真的比孵化档更宽（多出创作写工具），否则说明规则塌了
    assert creative_n > incubation_n, (creative_n, incubation_n)


# ============================================================
# ⑤ 创作核心 / 危险工具双向钉住 + 已评审清单棘轮
# ============================================================

@pytest.mark.parametrize("tool_name", CREATIVE_CORE)
def test_creative档必须放行创作核心工具(tool_name):
    assert tool_name in _index(), "%s 必须真实注册（否则本用例失去意义）" % tool_name
    assert agent_tier.is_key_allowed(AgentTier.CREATIVE, tool_name), (
        "%s 是创作正常流程的核心工具，creative 档被拒 = 创作残废" % tool_name
    )


# agent_spawn 已按 T-013h 口径移到两档共有（派生不出任意工具），
# 不在这张危险清单里 —— 它放行与否由 ⑨ test_只读与派生类能力键两子档都放行 钉住。
@pytest.mark.parametrize("tool_name", sorted([
    "delete_novel", "cleanup_test_novels", "terminal",
    "plugin_install", "plugin_uninstall", "mcp_call_tool", "workflow_run",
    "job_start", "job_run_queued", "system_install",
]))
def test_危险工具在低档仍被拒(tool_name):
    assert tool_name in _index(), tool_name
    for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
        assert not agent_tier.is_key_allowed(tier, tool_name), (tier.value, tool_name)


def test_已评审的global_only清单不得被放宽():
    """棘轮：把任何 global-only 工具放进低档（或从 SUBTIER_DENY_TOOLS 删掉）→ 红。"""
    index = _index()
    incubation = _keys(AgentTier.INCUBATION)
    creative = _keys(AgentTier.CREATIVE)
    loosened = sorted(
        name for name in GLOBAL_ONLY_TOOLS_SNAPSHOT
        if name in index and (name in incubation or name in creative)
    )
    assert not loosened, (
        "这些已评审为 global-only 的工具被放进了低档档位（需有充分理由并更新快照）：%s" % loosened
    )


def test_global_only快照只包含真实工具():
    stale = sorted(name for name in GLOBAL_ONLY_TOOLS_SNAPSHOT if name not in _index())
    assert not stale, "快照里的工具已从注册表消失（删掉它并说明原因）：%s" % stale


# ============================================================
# ⑥ ceiling 真的是从注册表派生的（不是第二份手抄清单）
# ============================================================

def test_新增READ工具自动进两个低档():
    scratch = "t013e_scratch_read_tool"
    try:
        _register_scratch(scratch, "READ")
        _rebuild()
        assert scratch in _keys(AgentTier.GLOBAL)
        assert scratch in _keys(AgentTier.INCUBATION)
        assert scratch in _keys(AgentTier.CREATIVE)
    finally:
        _unregister_scratch(scratch)


def test_新增WRITE工具自动只有global():
    """新增写工具默认不放大低档：落进 global-only，且必须由人决定要不要进白名单。"""
    scratch = "t013e_scratch_write_tool"
    try:
        _register_scratch(scratch, "WRITE")
        _rebuild()
        assert scratch in _keys(AgentTier.GLOBAL)
        assert scratch not in _keys(AgentTier.INCUBATION)
        assert scratch not in _keys(AgentTier.CREATIVE)
        derived_global_only = set(_index()) - _keys(AgentTier.INCUBATION) - _keys(AgentTier.CREATIVE)
        assert scratch in derived_global_only
        assert derived_global_only != set(GLOBAL_ONLY_TOOLS_SNAPSHOT), (
            "新工具会改变 global-only 清单 —— 必须显式评审后更新快照"
        )
    finally:
        _unregister_scratch(scratch)


# ============================================================
# ⑦ 注册表引导与 main.py 内联注册不得漂移
# ============================================================

@pytest.mark.parametrize("tool_name", sorted(MAIN_INLINE_TOOLS))
def test_main内联注册的工具仍在main_py里注册(tool_name):
    source = MAIN_PY.read_text(encoding="utf-8", errors="ignore")
    assert 'name="%s"' % tool_name in source, (
        "MAIN_INLINE_TOOLS 里的 %s 已不在 main.py 注册（同步删掉这条桥接）" % tool_name
    )


def test_注册表引导无失败项():
    agent_tier.refresh_ceilings(force=True)
    assert agent_tier.bootstrap_registry() == [], (
        "注册表引导存在失败项，ceiling 会缺工具：%s" % agent_tier.bootstrap_registry()
    )


# ============================================================
# ⑧ T-013f 域差异：孵化 / 创作 同级不同集
# ============================================================

# 两域各自的标志性工具（本域必须放行；谁把某域收成「只有共有面」，这里先红）。
INCUBATION_DOMAIN_ANCHORS = (
    # 立项 / 阶段推进 / 来源分析 / 方法论 / 学习卡
    "get_incubation_progress", "generate_trend_report", "brainstorm",
    "query_methodology", "query_learning_method_cards", "narrative.yagni_check",
    # 两域都要的检索与大纲生成（共有面）
    "web_search", "reach_web_read", "query_novels", "add_outline",
)

CREATIVE_DOMAIN_ANCHORS = (
    # 章节读写 / 守卫 / 审读 / 改写
    "read_chapter_content", "save_chapter_content", "query_chapters",
    "review_chapter", "run_guards", "story.arc_check",
    "revision.plan", "narrative.refactor_plan",
    # 伏笔 / 因果 / 角色卡
    "query_foreshadows", "query_causality",
    "character.create", "update_character",
)


def test_两档双向差集都非空且互不包含():
    """设计守卫：孵化与创作「同级不同集」。塌成同一集（T-013e 的退化）→ 红。"""
    incubation = _keys(AgentTier.INCUBATION)
    creative = _keys(AgentTier.CREATIVE)
    assert incubation < _keys(AgentTier.GLOBAL)
    assert creative < _keys(AgentTier.GLOBAL)
    assert incubation - creative, "孵化档没有专属键：两档退化成了同一集"
    assert creative - incubation, "创作档没有专属键：两档退化成了同一集"
    assert not (incubation <= creative) and not (creative <= incubation)


def test_域专属声明表与派生结果完全一致():
    """声明表 → 派生结果，两个方向都不许漂移（表里有档里没有 / 档里有表里没有）。"""
    split = agent_tier.domain_tool_split()
    assert set(INCUBATION_ONLY_TOOL_KEYS) == set(split["incubation_only"])
    assert set(CREATIVE_ONLY_TOOL_KEYS) == set(split["creative_only"])
    assert split["shared"] == _keys(AgentTier.INCUBATION) & _keys(AgentTier.CREATIVE)


def test_域专属表不重叠且不与危险表冲突():
    incubation_only = set(INCUBATION_ONLY_TOOL_KEYS)
    creative_only = set(CREATIVE_ONLY_TOOL_KEYS)
    assert not (incubation_only & creative_only), "同一把工具不能既仅孵化又仅创作"
    conflict = (incubation_only | creative_only) & set(SUBTIER_DENY_TOOLS)
    assert not conflict, "危险工具必须两档都拒，域专属表不得把它捞进来：%s" % sorted(conflict)


def test_两档共有面非平凡且含检索核心键():
    shared = agent_tier.domain_tool_split()["shared"]
    assert len(shared) >= 50, "共有面塌了（两域都要查资料）：%d" % len(shared)
    for anchor in ("web_search", "hybrid_search", "query_novels", "read_chapter_content"):
        assert anchor in shared, anchor


@pytest.mark.parametrize("tool_name", INCUBATION_DOMAIN_ANCHORS)
def test_孵化档覆盖本域标志性工具(tool_name):
    assert tool_name in _index(), "%s 必须真实注册" % tool_name
    assert agent_tier.is_key_allowed(AgentTier.INCUBATION, tool_name), (
        "%s 属立项/前期策划/来源/方法论面，孵化档必须放行" % tool_name
    )


@pytest.mark.parametrize("tool_name", CREATIVE_DOMAIN_ANCHORS)
def test_创作档覆盖本域标志性工具(tool_name):
    assert tool_name in _index(), "%s 必须真实注册" % tool_name
    assert agent_tier.is_key_allowed(AgentTier.CREATIVE, tool_name), (
        "%s 属正文生产（章节/守卫/审读/改写/伏笔/角色卡），创作档必须放行" % tool_name
    )


def test_危险工具在域差异后仍两档都拒():
    for name in SUBTIER_DENY_TOOLS:
        for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
            assert name not in _keys(tier), (tier.value, name)


def test_新增READ工具自动进共有面_不进域专属():
    """域专属只能显式声明：新注册的 READ 工具默认落在共有面（两档都放行）。"""
    scratch = "t013f_scratch_shared_read_tool"
    try:
        _register_scratch(scratch, "READ")
        _rebuild()
        split = agent_tier.domain_tool_split()
        assert scratch in split["shared"]
        assert scratch not in split["incubation_only"]
        assert scratch not in split["creative_only"]
    finally:
        _unregister_scratch(scratch)


# ============================================================
# ⑨ T-013h 能力面口径：浏览器只读/动作、UI 导航/写、子 Agent、后台作业
# ------------------------------------------------------------
# 用户口径（不可改）：浏览器**只读给两子档、动作仅 global**；
# UI 驱动拆「导航/只读给两子档、写界面仅 global」；
# 子 Agent 派生与管理两档共有（派生不出任意工具）；
# 后台作业/工作流**保持仅 global**（内部 execute_tool 不过门禁，见 ⑩ 安全发现）。
# ============================================================

BROWSER_READ_KEYS = (
    "browser.open_url", "browser.read_page", "browser.snapshot", "browser.list_tabs",
    # P1-6：只读三动作与既有只读面同口径（两子档共有）
    "browser.extract", "browser.observe", "browser.screenshot",
)
BROWSER_ACTION_KEYS = ("browser.interact", "browser.assert", "browser.act")
UI_NAV_READ_KEYS = ("navigate_to_page", "open_chapter_in_editor", "read_page_state")
UI_WRITE_KEYS = ("insert_text", "fill_form", "execute_page_action", "push_notification")
SUB_AGENT_LIFECYCLE_KEYS = (
    "agent_spawn", "agent_spawn_and_wait", "agent_cancel",
    "agent_pause_all", "agent_resume_all",
)
JOB_ENTRY_KEYS = (
    "job_start", "job_run_queued", "job_cancel", "job_list", "job_status", "workflow_run",
)


@pytest.mark.parametrize(
    "tool_name", BROWSER_READ_KEYS + UI_NAV_READ_KEYS + SUB_AGENT_LIFECYCLE_KEYS
)
def test_只读与派生类能力键两子档都放行(tool_name):
    assert tool_name in _index(), "%s 必须真实注册" % tool_name
    for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
        assert agent_tier.is_key_allowed(tier, tool_name), (tier.value, tool_name)


@pytest.mark.parametrize(
    "tool_name", BROWSER_ACTION_KEYS + UI_WRITE_KEYS + JOB_ENTRY_KEYS
)
def test_动作面与作业入口两子档仍拒(tool_name):
    assert tool_name in _index(), "%s 必须真实注册" % tool_name
    for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
        assert not agent_tier.is_key_allowed(tier, tool_name), (tier.value, tool_name)


def test_共有面声明表与派生结果一致():
    """声明表 → 派生结果单向钉住：声明了共有，两档就必须真的都有它。"""
    shared = agent_tier.domain_tool_split()["shared"]
    declared = set(SHARED_CAPABILITY_TOOL_KEYS)
    missing = sorted(declared - shared)
    assert not missing, "声明为两档共有，派生结果里却不是共有：%s" % missing


def test_共有面声明表不得与危险表或域专属表重叠():
    declared = set(SHARED_CAPABILITY_TOOL_KEYS)
    assert not declared & set(SUBTIER_DENY_TOOLS), (
        "抬进共有面就要从 SUBTIER_DENY_TOOLS 删掉（重复声明 = 口径自相矛盾）"
    )
    assert not declared & (set(INCUBATION_ONLY_TOOL_KEYS) | set(CREATIVE_ONLY_TOOL_KEYS))
    assert not declared & (set(BROWSER_ACTION_KEYS) | set(UI_WRITE_KEYS) | set(JOB_ENTRY_KEYS))


def test_共有面声明表只收只读工具():
    """写工具仍必须走 CREATIVE_WRITE_ALLOW / INCUBATION_WRITE_ALLOW，不许拿这张表开后门。"""
    index = _index()
    non_read = sorted(name for name in SHARED_CAPABILITY_TOOL_KEYS if index.get(name) != "READ")
    assert not non_read, "SHARED_CAPABILITY_TOOL_KEYS 里出现非 READ 工具：%s" % non_read


def test_作业入口的只读过滤不是门禁_故必须留global():
    """⑩ T-013h 安全发现的回归钩子（发现 → 修好 → 本用例变红提醒同步放行）。

    事实（2026-10 核查）：job_start / job_run_queued / workflow_run 按名字执行另一个工具，
    执行路径是 AgentToolRegistry.execute_tool（job_runtime.py:83 / workflow_runtime.py:96），
    该函数是裸分发，**不过 agent_runtime.authorize_tool**；唯一过滤是
    AgentToolRegistry.get_read_only_tool_names()，而 delete_novel / cleanup_test_novels /
    mcp_call_tool 都标 READ → 放进低档就等于「子档用 job 代执行被禁工具」。
    所以这三把必须留在 SUBTIER_DENY_TOOLS，直到入口侧补上 authorize_tool。
    """
    readonly = AgentToolRegistry.get_read_only_tool_names()
    # T-350：delete_novel / cleanup_test_novels 已由 READ 改成 DELETE（删除类不得标只读），
    # 因此**不再**出现在 job 的只读过滤集里 —— 这是修好而不是放宽：job 侧本来就靠
    # 「只读集」当唯一过滤，删除工具退出该集合后，job 连代执行的路都没有了。
    # 仍留在只读集里的伪只读只剩 mcp_call_tool（外部工具，副作用在第三方，暂无登记手段）。
    assert "delete_novel" not in readonly and "cleanup_test_novels" not in readonly, (
        "删除类工具又回到只读集了 —— 检查 agent_tool_registry 里两处 permission_level"
    )
    assert "mcp_call_tool" in readonly, (
        "mcp_call_tool 已不在只读集 —— 请重新核查 job_runtime._execute 是否仍不过门禁，"
        "若已补门禁则本用例应改为「放行」并同步 agent_tier.SUBTIER_DENY_TOOLS"
    )
    for name in JOB_ENTRY_KEYS:
        assert name in SUBTIER_DENY_TOOLS, (
            "%s 必须显式留在 SUBTIER_DENY_TOOLS（不得只靠 READ 规则侥幸）" % name
        )



# ============================================================
# 放开类表的死条目：不许把设置页/对话整条打挂（v1.0.62 实测事故回归）
# ============================================================

def test_生产注册表下三档都能生成():
    """bootstrap 后三档 ceiling 必须都能建出来 —— 任一条规则表残留旧名都算事故。

    实测（v1.0.62）：CREATIVE_WRITE_ALLOW 留着历史别名 skill_save（现役只有
    skill.save），GET /api/settings/agent-policy 直接 500，「模型与设置」打不开。
    """
    from app.core.agent_tier import bootstrap_registry, refresh_ceilings

    bootstrap_registry()
    ceilings = refresh_ceilings(force=True)
    for tier in AgentTier:
        assert ceilings[tier].tools, "%s 档没有派生到任何工具" % tier.value
    assert ceilings[AgentTier.CREATIVE].tools < ceilings[AgentTier.GLOBAL].tools
    assert ceilings[AgentTier.INCUBATION].tools < ceilings[AgentTier.GLOBAL].tools


def test_放开类表的死条目只警告不抛错(monkeypatch):
    """CREATIVE_WRITE_ALLOW 出现不存在的键 → 继续派生（该工具不存在，放不出越权）。"""
    from app.core.agent_tier import bootstrap_registry, refresh_ceilings

    bootstrap_registry()
    monkeypatch.setitem(agent_tier.CREATIVE_WRITE_ALLOW, "__dead_key__", "回归用死条目")
    ceilings = refresh_ceilings(force=True)  # 不抛 = 通过
    assert ceilings[AgentTier.CREATIVE].tools


def test_收紧类表的死条目仍必须抛错():
    """SUBTIER_DENY_TOOLS 出现不存在的键 → 报配置错误（本该拦住的可能漏了）。"""
    from app.core.agent_tier import _assert_rule_sources_exist, registry_tool_index

    index = registry_tool_index()
    with pytest.raises(agent_tier.TierKeyConfigError):
        _assert_rule_sources_exist(index, {"__dead_key__": "回归用"}, "SUBTIER_DENY_TOOLS")
