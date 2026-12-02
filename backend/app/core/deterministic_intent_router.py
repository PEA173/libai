"""
deterministic_intent_router.py — 确定性意图快轨路由引擎 (Track 1)

为创作软件原生核心操作提供 100% 确定性、零 Token 消耗、高置信度的前置快轨：
1. 拦截高置信度操作指令（打开章节、阅读章节正文、质检、查询角色/大纲/伏笔/因果、页面跳转等）；
2. 支持斜杠命令（/open, /read, /char, /outline, /foreshadow, /goto, /review, /state）；
3. 绕过 LLM 概率推测，直接生成标准工具调用并执行或注入精确数据；
4. 保证即使接入的模型无 function calling 能力或离线，软件核心功能依然稳定可用。
"""
import re
import logging
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, Tuple, List

logger = logging.getLogger(__name__)

# 中文数字映射表
_CN_NUM_MAP = {
    '零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4,
    '五': 5, '六': 6, '七': 7, '八': 8, '九': 9,
    '十': 10, '百': 100, '千': 1000,
}


def parse_chinese_number(num_str: str) -> Optional[int]:
    """解析中文或阿拉伯数字字符串为整数。支持 '3', '第3章', '十二', '一百零八' 等。"""
    if not num_str:
        return None
    s = num_str.strip().replace('第', '').replace('章', '').strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)

    # 中文数字解析
    total = 0
    curr_section = 0
    curr_digit = 0
    has_cn = False

    for ch in s:
        if ch in _CN_NUM_MAP:
            val = _CN_NUM_MAP[ch]
            has_cn = True
            if val >= 10:
                if curr_digit == 0:
                    curr_digit = 1
                curr_section += curr_digit * val
                curr_digit = 0
            else:
                curr_digit = val
        elif ch.isdigit():
            # 混排容错
            curr_digit = int(ch)
            has_cn = True
        else:
            continue

    total += curr_section + curr_digit
    return total if (has_cn and total > 0) else None


@dataclass
class DeterministicRouteResult:
    """确定性意图路由命中结果"""
    matched: bool = False
    intent_name: str = ""
    tool_name: str = ""
    arguments: Dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.0
    is_direct_ui_action: bool = False  # 是否为直接 UI 动作（如打开编辑器、页面跳转）
    direct_response: Optional[str] = None  # UI 动作完成后的直接响应话术
    explanation: str = ""


class DeterministicIntentRouter:
    """
    确定性意图路由器：在 AI 对话和规划器前置运行。
    """

    @classmethod
    def route(
        cls,
        user_message: str,
        novel_id: Optional[str] = None,
        current_chapter_id: Optional[str] = None,
        page_context: Optional[dict] = None,
    ) -> DeterministicRouteResult:
        """
        分析用户输入，若命中高置信度确定性意图则返回路由结果。
        """
        msg = (user_message or "").strip()
        if not msg:
            return DeterministicRouteResult()

        nid = int(novel_id) if str(novel_id or "").isdigit() else None

        # -------------------------------------------------------------
        # 1. 斜杠命令快轨 (Slash Commands)
        # -------------------------------------------------------------
        if msg.startswith("/"):
            slash_res = cls._match_slash_command(msg, nid, current_chapter_id)
            if slash_res.matched:
                return slash_res

        # -------------------------------------------------------------
        # 2. 章节打开 / 跳转编辑器 (open_chapter_in_editor)
        # -------------------------------------------------------------
        open_ch_patterns = [
            r"^(?:请|帮我|麻烦)?(?:在编辑器中)?(?:打开|跳到|切换到|跳至)\s*第?\s*([0-9一二两三四五六七八九十百]+)\s*章?(?:编辑|页面)?$",
            r"^(?:打开|进入)\s*第?\s*([0-9一二两三四五六七八九十百]+)\s*章$",
            r"^(?:把|将)\s*第?\s*([0-9一二两三四五六七八九十百]+)\s*章\s*(?:打开|调出来)$",
        ]
        for pat in open_ch_patterns:
            m = re.search(pat, msg)
            if m:
                ch_num = parse_chinese_number(m.group(1))
                if ch_num and nid:
                    return DeterministicRouteResult(
                        matched=True,
                        intent_name="open_chapter",
                        tool_name="open_chapter_in_editor",
                        arguments={"novel_id": nid, "chapter_number": ch_num},
                        confidence=0.98,
                        is_direct_ui_action=True,
                        direct_response=f"已为您在前端编辑器中打开第 {ch_num} 章创作页面。",
                        explanation=f"高置信度命中打开第 {ch_num} 章",
                    )

        # -------------------------------------------------------------
        # 3. 章节正文阅读 / 读取 (read_chapter_content)
        # -------------------------------------------------------------
        read_ch_patterns = [
            r"^(?:请|帮我)?(?:读一下|看一下|查看|阅读|获取|调出)\s*第?\s*([0-9一二两三四五六七八九十百]+)\s*章(?:的?(?:内容|正文|详情))?$",
            r"^第?\s*([0-9一二两三四五六七八九十百]+)\s*章(?:的?(?:内容|正文|写了什么|讲了什么))$",
        ]
        for pat in read_ch_patterns:
            m = re.search(pat, msg)
            if m:
                ch_num = parse_chinese_number(m.group(1))
                if ch_num and nid:
                    return DeterministicRouteResult(
                        matched=True,
                        intent_name="read_chapter",
                        tool_name="read_chapter_content",
                        arguments={"novel_id": nid, "chapter_number": ch_num},
                        confidence=0.95,
                        is_direct_ui_action=False,
                        explanation=f"高置信度命中阅读第 {ch_num} 章正文",
                    )

        # -------------------------------------------------------------
        # 4. 角色设定查询 (query_characters)
        # -------------------------------------------------------------
        # 4.1 全量角色列表
        if any(msg == kw or msg == f"查看{kw}" or msg == f"查一下{kw}" or msg == f"看下{kw}"
               for kw in ["角色列表", "人物列表", "登场人物", "所有角色", "全部角色", "角色卡"]):
            if nid:
                return DeterministicRouteResult(
                    matched=True,
                    intent_name="query_characters_list",
                    tool_name="query_characters",
                    arguments={"novel_id": nid},
                    confidence=0.95,
                    is_direct_ui_action=False,
                    explanation="高置信度命中查询全书角色列表",
                )

        # 4.2 指定角色设定查询
        char_query_patterns = [
            r"^(?:查一下|查看|看下|谁是)?(?:角色)?\s*([^\s，。？！的]{1,12}?)\s*(?:的)?(?:设定|人设|背景|档案|角色卡|关系)$",
            r"^([^\s，。？！的]{1,12}?)\s*是(?:谁|什么人设|什么身份)$",
        ]
        for pat in char_query_patterns:
            m = re.search(pat, msg)
            if m:
                char_name = m.group(1).strip().rstrip('的').strip()
                # 排除通用动词/代词干扰
                if char_name and char_name not in ["这本", "当前", "小说", "主角", "配角", "反派", "这个"]:
                    if nid:
                        return DeterministicRouteResult(
                            matched=True,
                            intent_name="query_single_character",
                            tool_name="query_characters",
                            arguments={"novel_id": nid, "name": char_name},
                            confidence=0.92,
                            is_direct_ui_action=False,
                            explanation=f"高置信度命中查询角色【{char_name}】设定",
                        )

        # -------------------------------------------------------------
        # 5. 伏笔列表查询 (query_foreshadows)
        # -------------------------------------------------------------
        foreshadow_kws = ["伏笔列表", "查看伏笔", "查一下伏笔", "看下伏笔", "未收回伏笔", "有哪些伏笔", "埋下的伏笔"]
        if any(msg == kw or msg.startswith(kw) for kw in foreshadow_kws):
            if nid:
                return DeterministicRouteResult(
                    matched=True,
                    intent_name="query_foreshadows",
                    tool_name="query_foreshadows",
                    arguments={"novel_id": nid},
                    confidence=0.95,
                    is_direct_ui_action=False,
                    explanation="高置信度命中查询伏笔清单",
                )

        # -------------------------------------------------------------
        # 6. 因果链与情节逻辑 (query_causality)
        # -------------------------------------------------------------
        causality_kws = ["因果链", "查看因果", "因果关系", "查一下因果", "故事因果", "剧情因果"]
        if any(msg == kw or msg.startswith(kw) for kw in causality_kws):
            if nid:
                return DeterministicRouteResult(
                    matched=True,
                    intent_name="query_causality",
                    tool_name="query_causality",
                    arguments={"novel_id": nid},
                    confidence=0.95,
                    is_direct_ui_action=False,
                    explanation="高置信度命中查询因果链",
                )

        # -------------------------------------------------------------
        # 7. 大纲版本查询 (list_outline_versions)
        # -------------------------------------------------------------
        outline_kws = ["大纲列表", "查看大纲", "大纲版本", "看下大纲", "大纲历史", "大纲演变"]
        if any(msg == kw or msg == f"查看{kw}" or msg == f"查一下{kw}" for kw in outline_kws):
            if nid:
                return DeterministicRouteResult(
                    matched=True,
                    intent_name="list_outline_versions",
                    tool_name="list_outline_versions",
                    arguments={"novel_id": nid},
                    confidence=0.95,
                    is_direct_ui_action=False,
                    explanation="高置信度命中查询大纲版本列表",
                )

        # -------------------------------------------------------------
        # 8. 章节质检 / 故事健康审查 (review_chapter / story_arc_check)
        # -------------------------------------------------------------
        review_patterns = [
            r"^(?:请|帮我)?(?:质检|审查|检查)(?:一下)?(?:当前章节|本章|这章|故事连续性)?$",
            r"^(?:章节质检|故事体检|故事健康度)$",
        ]
        for pat in review_patterns:
            if re.search(pat, msg):
                ch_id = current_chapter_id or "current"
                return DeterministicRouteResult(
                    matched=True,
                    intent_name="review_chapter",
                    tool_name="review_chapter",
                    arguments={"chapter_id": str(ch_id), "novel_id": nid or 0},
                    confidence=0.92,
                    is_direct_ui_action=False,
                    explanation="高置信度命中章节质检与审查",
                )

        # -------------------------------------------------------------
        # 9. 界面导航跳转 (navigate_to_page)
        # -------------------------------------------------------------
        nav_pattern = r"^(?:请|帮我)?(?:去|跳转到|打开|切换到)\s*([^\s，。？！]{2,10})\s*(?:页|页面|面板|工作区)?$"
        m_nav = re.search(nav_pattern, msg)
        if m_nav:
            target_kw = m_nav.group(1).strip()
            route_map = {
                "大纲": f"/outline/{nid}" if nid else "/outline",
                "角色": f"/characters/{nid}" if nid else "/characters",
                "人物": f"/characters/{nid}" if nid else "/characters",
                "世界观": f"/world/{nid}" if nid else "/world",
                "孵化": f"/incubate/{nid}" if nid else "/incubate",
                "工作台": f"/chapters/{nid}" if nid else "/workspace",
                "编辑器": f"/chapters/{nid}" if nid else "/workspace",
                "灵感": "/inspiration",
                "学习": "/learning",
                "拆书": "/book-analysis",
                "设置": "/settings",
                "模型": "/settings",
            }
            for k, route in route_map.items():
                if k in target_kw:
                    return DeterministicRouteResult(
                        matched=True,
                        intent_name="navigate_to_page",
                        tool_name="navigate_to_page",
                        arguments={"path": route},
                        confidence=0.95,
                        is_direct_ui_action=True,
                        direct_response=f"已为您导航至【{target_kw}】页面（路由：{route}）。",
                        explanation=f"高置信度命中页面导航至 {route}",
                    )

        # -------------------------------------------------------------
        # 10. 孵化进度与题材设定 (get_incubation_progress)
        # -------------------------------------------------------------
        if any(msg == kw or msg == f"查看{kw}" or msg == f"查一下{kw}"
               for kw in ["孵化进度", "孵化状态", "孵化设定", "作品设定进度"]):
            if nid:
                return DeterministicRouteResult(
                    matched=True,
                    intent_name="get_incubation_progress",
                    tool_name="get_incubation_progress",
                    arguments={"novel_id": nid},
                    confidence=0.95,
                    is_direct_ui_action=False,
                    explanation="高置信度命中查询孵化进度",
                )

        # -------------------------------------------------------------
        # 11. 书架管理与批量清理测试小说 (cleanup_test_novels / delete_novel / query_novels)
        # -------------------------------------------------------------
        has_delete_kw = any(w in msg for w in ["删除", "清理", "清空", "删掉", "移除", "全删", "删了", "删除"])
        has_test_kw = any(w in msg for w in ["测试小说", "测试作品", "测试书籍", "测试数据", "测试的", "名为测试", "叫测试"])

        # 11.1 批量清理测试小说（语义双轨拦截，严禁口嗨纯文本确认，必须唤起面板）
        if (has_test_kw and has_delete_kw) or any(re.search(pat, msg) for pat in [
            r"(?:删除|清理|清空|删掉|移除).*(?:测试小说|测试作品|测试书籍|测试数据|测试书)",
            r"(?:测试小说|测试作品|测试书籍|测试数据|测试书).*(?:删除|清理|清空|删掉|移除|全删|删了)",
            r"一键(?:清理|删除|清空)测试",
        ]):
            return DeterministicRouteResult(
                matched=True,
                intent_name="cleanup_test_novels",
                tool_name="cleanup_test_novels",
                arguments={"keyword": "测试"},
                confidence=0.98,
                is_direct_ui_action=False,
                explanation="高置信度命中批量清理测试小说",
            )

        # 11.2 单本小说删除（支持 《书名》 或 小说xxx 删除）
        book_match = re.search(r"《([^》]+)》", msg)
        if book_match and has_delete_kw:
            del_title = book_match.group(1).strip()
            return DeterministicRouteResult(
                matched=True,
                intent_name="delete_novel",
                tool_name="delete_novel",
                arguments={"title": del_title},
                confidence=0.98,
                is_direct_ui_action=False,
                explanation=f"高置信度命中删除小说《{del_title}》",
            )

        delete_novel_patterns = [
            r"^(?:请|帮我)?(?:把|将)?\s*(?:小说|作品|书籍)?\s*《?([^》\s，。！？]+)》?\s*(?:删除|删掉|移除|删)(?:了|掉)?$",
            r"^(?:删除|删掉|移除|清空)\s*(?:小说|作品|书籍)?\s*《?([^》\s，。！？]+)》?$",
        ]
        del_excluded = (
            "作品", "小说", "书籍", "数据", "测试", "测试小说", "测试作品",
            "全部", "所有", "历史", "记录", "记忆", "对话", "会话", "缓存",
            "角色", "章节", "伏笔", "大纲", "因果", "世界观", "草稿"
        )
        for pat in delete_novel_patterns:
            m_del = re.search(pat, msg)
            if m_del:
                del_title = m_del.group(1).strip()
                if (
                    del_title
                    and del_title not in del_excluded
                    and not any(del_title.startswith(pfx) for pfx in ("角色", "章节", "伏笔", "大纲", "第", "这一", "当前", "这个"))
                ):
                    return DeterministicRouteResult(
                        matched=True,
                        intent_name="delete_novel",
                        tool_name="delete_novel",
                        arguments={"title": del_title},
                        confidence=0.95,
                        is_direct_ui_action=False,
                        explanation=f"高置信度命中删除小说《{del_title}》",
                    )

        # 11.3 书架作品全量列表查询
        if any(msg == kw or msg == f"查看{kw}" or msg == f"查一下{kw}" or msg == f"看下{kw}"
               for kw in ["书架列表", "作品列表", "我的小说", "所有小说", "全部小说", "书架有哪些书", "有哪些作品"]):
            return DeterministicRouteResult(
                matched=True,
                intent_name="query_novels",
                tool_name="query_novels",
                arguments={"limit": 50},
                confidence=0.95,
                is_direct_ui_action=False,
                explanation="高置信度命中查询全书架作品列表",
            )
        # -------------------------------------------------------------
        # 12. 终端指令执行 (terminal)
        # -------------------------------------------------------------
        term_patterns = [
            r"^(?:请|帮我)?(?:在终端(?:中)?|通过终端)?(?:执行|运行)(?:终端)?(?:命令|指令)[:：\s]+(.+)$",
            r"^(?:终端|命令行|shell|cmd)[:：\s]+(.+)$",
            r"^!(.+)$",
        ]
        for pat in term_patterns:
            m = re.search(pat, msg, re.IGNORECASE)
            if m:
                command_str = m.group(1).strip()
                if command_str and not command_str.startswith("="):
                    return DeterministicRouteResult(
                        matched=True,
                        intent_name="terminal_command",
                        tool_name="terminal",
                        arguments={"command": command_str, "workdir": ""},
                        confidence=0.96,
                        is_direct_ui_action=True,
                        explanation=f"高置信度命中终端指令: {command_str}",
                    )

        # -------------------------------------------------------------
        # 13. MCP 服务查询与模板 (mcp_list_servers / mcp_get_adapter_template)
        # -------------------------------------------------------------
        if any(msg == kw or msg == f"查看{kw}" or msg == f"查一下{kw}" or msg == f"看下{kw}"
               for kw in ["mcp服务", "mcp列表", "mcp服务器", "已连接的mcp", "有哪些mcp", "mcp", "mcp有哪些"]):
            return DeterministicRouteResult(
                matched=True,
                intent_name="mcp_list_servers",
                tool_name="mcp_list_servers",
                arguments={},
                confidence=0.96,
                is_direct_ui_action=False,
                explanation="高置信度命中查询 MCP 服务列表",
            )

        return DeterministicRouteResult(matched=False)

    @classmethod
    def _match_slash_command(
        cls,
        msg: str,
        novel_id: Optional[int],
        current_chapter_id: Optional[str],
    ) -> DeterministicRouteResult:
        """处理显式斜杠指令，置信度均为 1.0"""
        parts = msg[1:].strip().split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("open", "打开"):
            ch_num = parse_chinese_number(arg) or 1
            return DeterministicRouteResult(
                matched=True,
                intent_name="open_chapter",
                tool_name="open_chapter_in_editor",
                arguments={"novel_id": novel_id or 1, "chapter_number": ch_num},
                confidence=1.0,
                is_direct_ui_action=True,
                direct_response=f"已为您在前端编辑器中打开第 {ch_num} 章创作页面。",
                explanation=f"斜杠命令 /{cmd} 命中打开第 {ch_num} 章",
            )
        elif cmd in ("read", "读"):
            ch_num = parse_chinese_number(arg) or 1
            return DeterministicRouteResult(
                matched=True,
                intent_name="read_chapter",
                tool_name="read_chapter_content",
                arguments={"novel_id": novel_id or 1, "chapter_number": ch_num},
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中读取第 {ch_num} 章正文",
            )
        elif cmd in ("char", "chars", "character", "角色"):
            args = {"novel_id": novel_id or 1}
            if arg:
                args["name"] = arg
            return DeterministicRouteResult(
                matched=True,
                intent_name="query_characters",
                tool_name="query_characters",
                arguments=args,
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中查询角色",
            )
        elif cmd in ("outline", "大纲"):
            return DeterministicRouteResult(
                matched=True,
                intent_name="list_outline_versions",
                tool_name="list_outline_versions",
                arguments={"novel_id": novel_id or 1},
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中查询大纲",
            )
        elif cmd in ("foreshadow", "伏笔"):
            return DeterministicRouteResult(
                matched=True,
                intent_name="query_foreshadows",
                tool_name="query_foreshadows",
                arguments={"novel_id": novel_id or 1},
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中查询伏笔",
            )
        elif cmd in ("causality", "因果"):
            return DeterministicRouteResult(
                matched=True,
                intent_name="query_causality",
                tool_name="query_causality",
                arguments={"novel_id": novel_id or 1},
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中查询因果",
            )
        elif cmd in ("review", "check", "质检", "审查"):
            return DeterministicRouteResult(
                matched=True,
                intent_name="review_chapter",
                tool_name="review_chapter",
                arguments={"chapter_id": current_chapter_id or "current", "novel_id": novel_id or 0},
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中章节质检",
            )
        elif cmd in ("goto", "nav", "跳转"):
            route = arg if arg.startswith("/") else f"/{arg}"
            return DeterministicRouteResult(
                matched=True,
                intent_name="navigate_to_page",
                tool_name="navigate_to_page",
                arguments={"path": route},
                confidence=1.0,
                is_direct_ui_action=True,
                direct_response=f"已为您导航至页面（路由：{route}）。",
                explanation=f"斜杠命令 /{cmd} 命中跳转至 {route}",
            )
        elif cmd in ("cleanup", "clean", "清理测试"):
            return DeterministicRouteResult(
                matched=True,
                intent_name="cleanup_test_novels",
                tool_name="cleanup_test_novels",
                arguments={"keyword": arg or "测试"},
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中批量清理测试小说",
            )
        elif cmd in ("bookshelf", "novels", "书架", "作品列表"):
            return DeterministicRouteResult(
                matched=True,
                intent_name="query_novels",
                tool_name="query_novels",
                arguments={"limit": 50},
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中查询书架列表",
            )
        elif cmd in ("terminal", "term", "cmd", "sh", "shell", "run", "终端", "命令行"):
            command_str = arg.strip() or "dir"
            return DeterministicRouteResult(
                matched=True,
                intent_name="terminal_command",
                tool_name="terminal",
                arguments={"command": command_str, "workdir": ""},
                confidence=1.0,
                is_direct_ui_action=True,
                explanation=f"斜杠命令 /{cmd} 命中终端指令: {command_str}",
            )
        elif cmd in ("mcp", "mcp-list", "mcp_list", "mcp-template", "mcp_template"):
            sub = arg.strip().lower()
            if cmd in ("mcp-template", "mcp_template") or sub in ("template", "模板", "tpl", "wechat", "douyin", "general") or "微信" in sub or "抖音" in sub:
                tpl_type = "wechat" if ("wechat" in sub or "微信" in sub) else ("douyin" if ("douyin" in sub or "抖音" in sub) else "general")
                return DeterministicRouteResult(
                    matched=True,
                    intent_name="mcp_template",
                    tool_name="mcp_get_adapter_template",
                    arguments={"template_type": tpl_type},
                    confidence=1.0,
                    is_direct_ui_action=False,
                    explanation=f"斜杠命令 /{cmd} 命中获取 MCP {tpl_type} 适配器协议模板",
                )
            return DeterministicRouteResult(
                matched=True,
                intent_name="mcp_list_servers",
                tool_name="mcp_list_servers",
                arguments={},
                confidence=1.0,
                is_direct_ui_action=False,
                explanation=f"斜杠命令 /{cmd} 命中查询 MCP 服务器状态列表",
            )

        return DeterministicRouteResult(matched=False)
