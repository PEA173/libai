# -*- coding: utf-8 -*-
"""config/prompts/*.md → config/skills/<id>/SKILL.md 一次性迁移转换器。

- 正文保真：SKILL.md 的 body = 原 prompt 文件全文（不改动内容，只换载体）
- frontmatter 对标 OpenWrite SKILL.md 格式（name/description/keywords + 扩展键）
- agent_visible=false 的基础设施提示词（Layer1 格式/grounding 硬约束/身份/规划器）
  不进 <available_skills> 索引，但仍是 get_prompt 的技能源
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # backend/
PROMPTS_DIR = ROOT / "app" / "config" / "prompts"
SKILLS_DIR = ROOT / "app" / "config" / "skills"

# 逐个手写的技能元数据（id 沿用 prompt_id，保证 get_prompt/prompt_ops 连续性）
META = {
    # ---- 正文生成套件 ----
    "ai_prose_generation_skeleton": {
        "display_name": "正文生成骨架",
        "description": "续写/直出正文的系统级方法论：章节阶段流、文风禁令、爽点节奏与收尾钩子的硬性骨架。",
        "keywords": ["续写", "正文", "生成", "直出", "文风", "骨架"],
        "agent_visible": True,
    },
    "ai_prose_candidate_skeleton": {
        "display_name": "候选正文骨架",
        "description": "多候选正文模式的生成骨架：并列候选、差异方向与择优标准的约束。",
        "keywords": ["候选", "多版本", "正文", "生成"],
        "agent_visible": True,
    },
    # ---- 孵化阶段套件 ----
    "incubate_stage_title": {
        "display_name": "书名孵化方法论",
        "description": "网文书名孵化：题材钩子、记忆点、平台合规与候选 diversity 的产出方法。",
        "keywords": ["书名", "标题", "孵化", "起名"],
        "agent_visible": True,
    },
    "incubate_stage_intro": {
        "display_name": "简介孵化方法论",
        "description": "作品简介孵化：黄金三句、悬念钩子、卖点前置与平台风格适配的写法。",
        "keywords": ["简介", "文案", "孵化", "介绍"],
        "agent_visible": True,
    },
    "incubate_stage_outline": {
        "display_name": "大纲孵化方法论",
        "description": "大纲孵化：主线-分卷-情节节拍的层级展开与因果链完整性要求。",
        "keywords": ["大纲", "主线", "情节", "孵化"],
        "agent_visible": True,
    },
    "incubate_stage_world": {
        "display_name": "世界观孵化方法论",
        "description": "世界观孵化：力量体系、地图层级、规则自洽与伏笔容量的搭建方法。",
        "keywords": ["世界观", "设定", "力量体系", "孵化"],
        "agent_visible": True,
    },
    "incubate_stage_gold_finger": {
        "display_name": "金手指孵化方法论",
        "description": "金手指孵化：外挂设定、成长曲线、限制与代价，以及与主线的绑定方式。",
        "keywords": ["金手指", "外挂", "设定", "孵化"],
        "agent_visible": True,
    },
    "incubate_stage_characters": {
        "display_name": "人物孵化方法论",
        "description": "主要人物孵化：动机-缺陷-弧光三角、关系网与登场冲击力的设计方法。",
        "keywords": ["人物", "角色", "人设", "孵化"],
        "agent_visible": True,
    },
    "incubate_stage_category": {
        "display_name": "分类与标签方法论",
        "description": "题材分类与标签选择：男频/女频赛道、细分品类与标签组合的判定方法。",
        "keywords": ["分类", "标签", "题材", "赛道"],
        "agent_visible": True,
    },
    "incubate_assistant_chat": {
        "display_name": "孵化助手对话人格",
        "description": "孵化阶段 AI 助手的对话人格与边界：引导式提问、不代做决定、简体中文短答。",
        "keywords": ["孵化", "助手", "对话", "聊天"],
        "agent_visible": True,
    },
    "incubate_assistant_draft": {
        "display_name": "孵化草稿拟写人格",
        "description": "孵化草稿拟写模式：按阶段字段把讨论共识落成可直接采用的草稿文本。",
        "keywords": ["孵化", "草稿", "拟写", "落稿"],
        "agent_visible": True,
    },
    "incubate_ranking_scan": {
        "display_name": "扫榜速读人格",
        "description": "扫榜场景的速读人格：从榜单条目快速提炼题材信号与差异化机会。",
        "keywords": ["扫榜", "榜单", "市场", "速读"],
        "agent_visible": True,
    },
    # ---- 审稿团套件 ----
    "review_chief_editor": {
        "display_name": "主编审稿人格",
        "description": "主编视角审稿：商业性、节奏与全局问题的终审判断标准与输出口径。",
        "keywords": ["审稿", "主编", "终审", "质量"],
        "agent_visible": True,
    },
    "review_prose": {
        "display_name": "文笔审稿人格",
        "description": "文笔视角审稿：句式重复、AI 腔、节奏拖沓与画面感的检出标准。",
        "keywords": ["审稿", "文笔", "AI味", "句式"],
        "agent_visible": True,
    },
    "review_plot": {
        "display_name": "情节审稿人格",
        "description": "情节视角审稿：因果断裂、推进乏力、冲突强度与节拍密度的检出标准。",
        "keywords": ["审稿", "情节", "冲突", "节奏"],
        "agent_visible": True,
    },
    "review_character": {
        "display_name": "人物审稿人格",
        "description": "人物视角审稿：OOC、动机缺失、工具人化与对话口癖的检出标准。",
        "keywords": ["审稿", "人物", "OOC", "对话"],
        "agent_visible": True,
    },
    "review_detail": {
        "display_name": "细节审稿人格",
        "description": "细节视角审稿：时间线、物品、称谓、场景连续性等细节矛盾的检出标准。",
        "keywords": ["审稿", "细节", "连续性", "矛盾"],
        "agent_visible": True,
    },
    "review_continuity": {
        "display_name": "连贯性审稿人格",
        "description": "连贯性视角审稿：跨章设定漂移、伏笔断线与前文矛盾的检出标准。",
        "keywords": ["审稿", "连贯", "伏笔", "跨章"],
        "agent_visible": True,
    },
    "review_reader": {
        "display_name": "读者视角审稿人格",
        "description": "读者视角审稿：追读动力、爽点兑现、弃书点的代入式检验标准。",
        "keywords": ["审稿", "读者", "追读", "爽点"],
        "agent_visible": True,
    },
    # ---- 市场分析套件 ----
    "market_analysis_prompt": {
        "display_name": "市场分析方法论",
        "description": "书籍市场分析：题材定位、竞品对标、受众画像与机会窗口的分析框架。",
        "keywords": ["市场", "分析", "竞品", "定位"],
        "agent_visible": True,
    },
    "ranking_analysis_prompt": {
        "display_name": "排行榜分析方法论",
        "description": "榜单语义分析：从榜单条目提炼题材趋势、标签热度与切入机会。",
        "keywords": ["榜单", "排行", "趋势", "分析"],
        "agent_visible": True,
    },
    # ---- 基础设施（不进 <available_skills> 索引） ----
    "layer1_output_format": {
        "display_name": "Layer1 输出格式约束",
        "description": "Agent Layer1 静态层的输出格式硬约束（基础设施，始终在场）。",
        "keywords": ["格式", "输出", "约束"],
        "agent_visible": False,
    },
    "agent_grounding_hard_constraint": {
        "display_name": "防幻觉硬约束",
        "description": "Agent 事实 grounding 硬约束：禁止编造设定/前文，无据可依时的降级口径（基础设施，始终在场）。",
        "keywords": ["grounding", "防幻觉", "硬约束"],
        "agent_visible": False,
    },
    "aris_identity": {
        "display_name": "助手身份人格",
        "description": "AI 写作助手（aris）的身份声明与语气边界（基础设施，始终在场）。",
        "keywords": ["身份", "人格", "助手"],
        "agent_visible": False,
    },
    "assistant_tool_planner": {
        "display_name": "工具规划器规则",
        "description": "MCP 工具规划器的 14 条选型与安全规则（基础设施，始终在场）。",
        "keywords": ["工具", "规划", "MCP", "安全"],
        "agent_visible": False,
    },
}


def yaml_str(s: str) -> str:
    """简单 YAML 字符串转义：含冒号/引号时用双引号包裹并转义。"""
    s = s.replace('"', '\\"')
    if re.search(r"[:#\[\]{}]", s) or s.strip() == "" or s != s.strip():
        return f'"{s}"'
    return s


def convert(pid: str, meta: dict) -> Path:
    src = PROMPTS_DIR / f"{pid}.md"
    body = src.read_text(encoding="utf-8").strip()
    kw_lines = "\n".join(f"  - {k}" for k in meta["keywords"])
    visible = "true" if meta["agent_visible"] else "false"
    frontmatter = (
        "---\n"
        f"name: {pid}\n"
        f"display_name: {yaml_str(meta['display_name'])}\n"
        f"description: {yaml_str(meta['description'])}\n"
        "keywords:\n"
        f"{kw_lines}\n"
        f"agent_visible: {visible}\n"
        "source: builtin\n"
        f"origin_prompt: {pid}\n"
        "version: 1.0.0\n"
        "---\n"
    )
    skill_dir = SKILLS_DIR / pid
    skill_dir.mkdir(parents=True, exist_ok=True)
    out = skill_dir / "SKILL.md"
    out.write_text(frontmatter + "\n" + body + "\n", encoding="utf-8")
    return out


def main() -> None:
    missing = [pid for pid in META if not (PROMPTS_DIR / f"{pid}.md").exists()]
    extra = [p.stem for p in PROMPTS_DIR.glob("*.md") if p.stem not in META]
    if missing or extra:
        raise SystemExit(f"清单不一致 missing={missing} extra={extra}")
    for pid, meta in META.items():
        out = convert(pid, meta)
        print(f"OK {pid} -> {out.relative_to(ROOT)}")
    print(f"total={len(META)}")


if __name__ == "__main__":
    main()
