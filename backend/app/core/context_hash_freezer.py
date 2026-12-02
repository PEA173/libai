# backend/app/core/context_hash_freezer.py
"""
上下文哈希冻结器 — M2.5-T4 升级版。

Layer 2 设定背景的 hash 冻结与缓存管理（单例模式）。

M2.5-T4 核心变更（用户约束）：
1. 保留现有 hash 算法（SHA-256，不变）
2. 替换 _build_settings_text() 数据源：
   - 旧：直接查询 legacy app.db（characters / world_settings / enhancement_policies）
   - 新：委托 context_builder.build_context() 获取叙事事实（来自 world_model.db）
   - 保留：enhancement_policies 查询（非世界模型数据，属写作风格引导，legacy 债务登记）
3. novel_id 统一 str：内部缓存 key 与 ContextBuilder 调用均用 str，
   入参兼容 int（旧调用方 creative_crud_tools.py 传 int，自动 normalize）
4. 新增 EventBus subscriber：EntityVersionCreatedEvent → invalidate(novel_id)
   实现实体版本创建时 Layer 2 缓存自动失效（用户 T4 核心约束）

不修改 PromptLayerAssembler 外部接口（用户 M2.5 冻结 1）：
- assemble_layer2_settings(novel_id) 签名不变，内部透传给 freezer

不负责（用户 T3 约束 + M2.5 冻结）：
- ContextBuilder 不缓存、不失效（本模块负责缓存/失效）
- 不引入新的 Context 存储格式（settings_text 仍是 str，hash 仍是 SHA-256）

已知债务（M2.5 不处理）：
- enhancement_policies 仍读 legacy app.db（写作风格引导，非世界模型数据）
  待后续 M2.6/M3 迁移到 world_model.db 或独立 settings store
"""
import hashlib
import logging
from typing import Dict, Optional, Tuple, Union

from pydantic import ValidationError

logger = logging.getLogger(__name__)


# novel_id 类型：兼容 int（旧调用方）与 str（新世界模型）
# 内部统一 normalize 为 str 作为缓存 key（避免 int/str 双 key 问题）
NovelId = Union[int, str]


def _normalize_novel_id(novel_id: NovelId) -> str:
    """将 novel_id 统一为 str（缓存 key + ContextBuilder 入参）。

    旧调用方（creative_crud_tools.py）传 int novel_id（来自 legacy app.db）；
    新调用方（EventBus subscriber）传 str novel_id（来自 world_model.db per-novel 标识）。
    统一为 str 避免同一 novel 的 int/str 双 key 缓存未命中。
    """
    return str(novel_id)


def _render_timeline(timeline) -> str:
    """TimelineContext → Layer 2 时间线段（三中心血缘 P0：世界观/大纲事件进入 AI 上下文）。

    断链背景：_build_settings_text 原先只取 bundle.settings_text（实体+关系），
    丢弃 bundle.timeline → 孵化确认的世界观（world_setting）/大纲（plot_arc）
    事件即使写入 world_model.db 也进不了 LLM prompt。此处补渲染。

    防御性：空 timeline / 空描述事件跳过；事件 dict 无 description 时降级用 event_type。
    """
    if timeline is None or getattr(timeline, "total_events", 0) <= 0:
        return ""

    def _fmt(evt: dict) -> str:
        desc = (evt.get("description") or "").strip()
        if not desc:
            return ""
        etype = evt.get("event_type") or ""
        return f"- [{etype}] {desc}"

    parts: list[str] = []
    prev_lines = [_fmt(e) for e in timeline.previous_events]
    prev_lines = [l for l in prev_lines if l]
    if prev_lines:
        # 背景设定类事件可能较多（世界观九项/大纲八项），截断避免撑爆 prompt
        shown = prev_lines[:16]
        parts.append("### 背景/历史事件（已确认设定，写作时须遵守）\n" + "\n".join(shown))
    curr_lines = [_fmt(e) for e in timeline.current_events]
    curr_lines = [l for l in curr_lines if l]
    if curr_lines:
        parts.append("### 当前焦点事件\n" + "\n".join(curr_lines))
    chain_lines = []
    for c in timeline.causal_chain:
        if not isinstance(c, dict):
            continue
        label = (c.get("description") or c.get("event_type") or "").strip()
        if label:
            chain_lines.append(label)
    if chain_lines:
        parts.append("### 主线因果链\n" + " → ".join(chain_lines[:12]))
    if not parts:
        return ""
    return "## 时间线\n" + "\n\n".join(parts)


class ContextHashFreezer:
    """
    设定背景哈希冻结管理器（单例模式，M2.5-T4 升级）。

    维护 RAM 缓存 {novel_id_str: {text, hash, db_queries, last_updated}}，
    在用户未修改人物卡/世界观/大纲时，返回 100% 物理一致的 text 和 hash。

    M2.5-T4 数据源迁移：
    - settings_text = precision_preamble + narrative_facts（来自 ContextBuilder）
                     + enhancement_policies（legacy，写作风格引导）
    - hash = SHA-256(settings_text)，算法不变
    """

    def __init__(self):
        self._cache: Dict[str, Dict] = {}
        self._event_bus_subscribed: bool = False

    async def get_settings(self, novel_id: NovelId) -> Tuple[str, str]:
        """
        获取设定背景文本和哈希。

        缓存命中时不查 DB，直接返回缓存的 (text, hash)。
        缓存未命中时通过 ContextBuilder 组装设定背景，计算 SHA-256，存入缓存。

        Args:
            novel_id: 小说 ID（int 兼容旧调用方，str 为新世界模型标准）

        Returns:
            (settings_text, content_hash) — settings_text 是 Markdown 格式的设定背景，
            content_hash 是 settings_text 的 SHA-256 十六进制摘要
        """
        novel_id_str = _normalize_novel_id(novel_id)

        if novel_id_str in self._cache:
            entry = self._cache[novel_id_str]
            return entry["text"], entry["hash"]

        # 缓存未命中 → 通过 ContextBuilder 组装设定背景
        settings_text = await self._build_settings_text(novel_id_str)
        content_hash = hashlib.sha256(settings_text.encode("utf-8")).hexdigest()

        self._cache[novel_id_str] = {
            "text": settings_text,
            "hash": content_hash,
            "db_queries": 1,
            "last_updated": "",
        }

        logger.debug(
            f"[HashFreezer] novel_id={novel_id_str} 缓存未命中，已构建设定背景 "
            f"(hash={content_hash[:8]}...)"
        )
        return settings_text, content_hash

    async def _build_settings_text(self, novel_id: str) -> str:
        """
        组装 Layer 2 设定背景文本（M2.5-T4 数据源迁移）。

        新数据源（M2.5-T3 ContextBuilder）：
        - precision_preamble + narrative_facts（来自 world_model.db，版本感知）
        - 替代旧的 characters + world_settings 查询

        保留 legacy 段（写作风格引导，非世界模型数据）：
        - enhancement_policies（perspective/tone_style/genre_positioning/banned_words/ai_assist_level）
        - 待后续迁移到独立 settings store（M2.5 不处理，债务登记）

        防御性（硬约束 6 + 9）：
        - ContextBuilder 异常 → 降级为空 narrative，保留 enhancement_policies
        - enhancement_policies 查询异常 → 跳过该段，不中断整体组装
        """
        parts: list[str] = []

        # ===== 1. ContextBuilder 段（precision_preamble + narrative_facts）=====
        try:
            from app.core.ai_context.context_builder import build_context

            bundle = build_context(novel_id)
            if bundle.settings_text:
                parts.append(bundle.settings_text)
        except Exception as e:
            # 硬约束 6 + 9：ContextBuilder 异常降级为空 narrative，不中断
            logger.warning(
                f"[HashFreezer] ContextBuilder 构建失败 novel_id={novel_id}: {e}，"
                "降级为空 narrative 段"
            )

        # ===== 1b. 时间线段（世界观/大纲事件 → AI 上下文；三中心血缘 P0）=====
        # build_context 是同步函数，在本 async 上下文里会把 timeline 降级为 None，
        # 因此独立 await timeline_builder（M2.6 设计：TimelineBuilder 独立于 ContextBuilder）。
        try:
            from app.core.ai_context.timeline_builder import get_timeline_builder

            timeline = await get_timeline_builder().build_timeline(novel_id)
            if timeline and timeline.total_events > 0:
                tl_text = _render_timeline(timeline)
                if tl_text:
                    parts.append(tl_text)
        except Exception as e:
            logger.warning(
                f"[HashFreezer] 时间线构建失败 novel_id={novel_id}: {e}，降级跳过时间线段"
            )

        # ===== 2. Enhancement Policy 段（legacy，写作风格引导）=====
        # 已知债务：enhancement_policies 仍读 legacy app.db，待后续迁移
        policy_text = await self._build_enhancement_policy_text(novel_id)
        if policy_text:
            parts.append(policy_text)

        return "\n\n".join(parts) if parts else "(暂无设定数据)"

    async def _build_enhancement_policy_text(self, novel_id: str) -> str:
        """查询 enhancement_policies 段（legacy app.db，写作风格引导）。

        已知债务（M2.5 不处理）：此段仍读 legacy app.db。
        enhancement_policies 不属于世界模型（非实体/关系），属写作风格引导，
        待后续迁移到独立 settings store。

        防御性（硬约束 6 + 9）：查询异常返回空串，不中断整体组装。
        """
        try:
            from app.core.database import get_standalone_db

            db = await get_standalone_db("app")
            try:
                cursor = await db.execute(
                    "SELECT perspective, tone_style, genre_positioning, banned_words, ai_assist_level "
                    "FROM enhancement_policies WHERE novel_id = ?",
                    (novel_id,),
                )
                row = await cursor.fetchone()
                if row:
                    lines: list[str] = ["== 作品增强策略 =="]
                    if row[0]:
                        lines.append(f"- 人称视角: {row[0]}")
                    if row[1]:
                        lines.append(f"- 语气风格: {row[1]}")
                    if row[2]:
                        lines.append(f"- 题材定位: {row[2]}")
                    if row[3]:
                        lines.append(f"- 禁用词汇: {row[3]}")
                    if row[4]:
                        lines.append(f"- AI辅助级别: {row[4]}")
                    return "\n".join(lines)
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[HashFreezer] 查询 Policy 失败: {e}")
        return ""

    def invalidate(self, novel_id: NovelId) -> None:
        """
        强制失效指定小说的设定缓存。

        M2.5-T4：除 WRITE 工具显式调用外，EventBus subscriber 也会在
        EntityVersionCreatedEvent 触发时自动调用此方法。

        Args:
            novel_id: 小说 ID（int 兼容旧调用方，str 为新世界模型标准）
        """
        novel_id_str = _normalize_novel_id(novel_id)
        if novel_id_str in self._cache:
            del self._cache[novel_id_str]
            logger.debug(f"[HashFreezer] novel_id={novel_id_str} 缓存已失效")

    def subscribe_to_event_bus(self, event_bus=None) -> None:
        """订阅 EventBus 的 EntityVersionCreatedEvent，实现自动缓存失效。

        M2.5-T4 核心约束：实体版本创建 → Layer 2 缓存自动失效。
        当 entity_versions 表新增版本时（change_processor / 手动 create_version），
        EventBus 发布 EntityVersionCreatedEvent，本订阅者调用 invalidate(novel_id)。

        幂等：多次调用只订阅一次（_event_bus_subscribed 标志位保护）。

        Args:
            event_bus: EventBus 实例（默认 None 时使用 get_event_bus() 单例）
        """
        if self._event_bus_subscribed:
            return

        if event_bus is None:
            try:
                from app.world_model.watcher import get_event_bus

                event_bus = get_event_bus()
            except Exception as e:
                logger.warning(
                    f"[HashFreezer] 获取 EventBus 单例失败，跳过订阅: {e}"
                )
                return

        try:
            # 双上下文兼容（项目约定）：
            # - 运行：uvicorn app.main:app → 包名 app.world_model.watcher
            # - 测试：python -m pytest → 包名 backend.app.world_model.watcher
            # 两种导入路径可能产生不同的 class 对象，需订阅两者避免事件丢失
            event_classes: set = set()
            try:
                from app.world_model.watcher import EntityVersionCreatedEvent
                event_classes.add(EntityVersionCreatedEvent)
            except ImportError as exc:
                logger.debug("[context_hash_freezer] Suppressed: %s", exc)
            try:
                from backend.app.world_model.watcher import (
                    EntityVersionCreatedEvent as _EVC_Backend,
                )
                event_classes.add(_EVC_Backend)
            except ImportError as exc:
                logger.debug("[context_hash_freezer] Suppressed: %s", exc)

            if not event_classes:
                logger.warning(
                    "[HashFreezer] 无法导入 EntityVersionCreatedEvent，跳过订阅"
                )
                return

            def _on_entity_version_created(event) -> None:
                """EntityVersionCreatedEvent handler → invalidate 缓存。

                硬约束 9：handler 异常不中断 EventBus 分发（EventBus 已 try-catch）。
                """
                logger.debug(
                    f"[HashFreezer] 收到 EntityVersionCreatedEvent "
                    f"novel={event.novel_id} entity={event.entity_id} "
                    f"v{event.version}，失效 Layer 2 缓存"
                )
                self.invalidate(event.novel_id)

            # 订阅所有导入路径的 event class（避免双上下文 class 身份不一致）
            for ec in event_classes:
                event_bus.subscribe(ec, _on_entity_version_created)

            self._event_bus_subscribed = True
            logger.info(
                f"[HashFreezer] 已订阅 EntityVersionCreatedEvent "
                f"({len(event_classes)} 个 class 引用)，"
                "实体版本创建将自动失效 Layer 2 缓存"
            )
        except Exception as e:
            logger.error(
                f"[HashFreezer] 订阅 EventBus 失败: {e}", exc_info=True
            )

    def clear_all(self) -> None:
        """清空所有缓存（测试用）"""
        self._cache.clear()

    def _get_cache_stats(self, novel_id: NovelId) -> Dict:
        """获取缓存统计信息（测试用）"""
        novel_id_str = _normalize_novel_id(novel_id)
        if novel_id_str in self._cache:
            return {"db_queries": self._cache[novel_id_str]["db_queries"]}
        return {"db_queries": 0}


# 全局单例
_context_hash_freezer: Optional[ContextHashFreezer] = None


def get_context_hash_freezer() -> ContextHashFreezer:
    """获取全局 ContextHashFreezer 单例"""
    global _context_hash_freezer
    if _context_hash_freezer is None:
        _context_hash_freezer = ContextHashFreezer()
    return _context_hash_freezer
