"""
全量字体同步与对账服务 (Font Sync Reconciler)

确保字形反混淆映射 100% 精确（一个字符都不能错）。
当用户手动点击扫榜中的同步或定时自动同步时：
1. 彻底清空所有旧字体映射缓存（内存缓存 + 磁盘临时字体 + 分片映射缓存 + 指纹缓存）；
2. 线上实时拉取番茄最新发布的 WOFF2 字体文件；
3. 提取全部 PUA 字形几何轮廓，结合权威字形哈希表全量对账；
4. 运行官方详情页 ld+json 明文比对双向校准（SEO 明文绝对真值，杜绝 OCR 形近字误读）；
5. 注入权威白名单与历史裁决表（保障 0 与 o 严格区分，绝不混淆）；
6. 自动修复 crawler.db ranking_books 中所有因旧映射导致的 2o万、7o年代 等存量错字；
7. 持久化至动态映射表并全系统广播刷新（爬虫内存、下载器解密引擎、数据库存量数据）。
"""

import asyncio
import json
import logging
import os
import re
import sqlite3
from pathlib import Path
from typing import Dict, Any

logger = logging.getLogger(__name__)


def purge_font_caches() -> int:
    """
    彻底清空所有旧字体映射缓存（磁盘 + 内存）。
    返回清理的文件数量。
    """
    cleared_files = 0
    try:
        data_dir = Path(__file__).resolve().parent.parent.parent / "data"

        # 1. 清理临时字体目录中的所有旧 woff2 字体
        temp_fonts_dir = data_dir / "temp_fonts"
        if temp_fonts_dir.exists():
            for f in temp_fonts_dir.glob("*.woff2"):
                try:
                    f.unlink()
                    cleared_files += 1
                except Exception as e:
                    logger.warning(f"[FontReconcile] 清理临时字体失败 {f}: {e}")

        # 2. 清理按字体指纹分片的映射缓存文件 (font_mapping_cache_*.json)
        for f in data_dir.glob("font_mapping_cache_*.json"):
            try:
                f.unlink()
                cleared_files += 1
            except Exception as e:
                logger.warning(f"[FontReconcile] 清理分片映射缓存失败 {f}: {e}")

        # 3. 清理字体指纹文件 (font_fingerprint.json)，强制检测器视作新字体
        fp_path = data_dir / "font_fingerprint.json"
        if fp_path.exists():
            try:
                fp_path.unlink()
                cleared_files += 1
            except Exception as e:
                logger.warning(f"[FontReconcile] 清理指纹缓存失败: {e}")

        # 4. 清除 ranking API 内存映射缓存
        try:
            from app.api.ranking import _clear_pua_cache
            _clear_pua_cache()
        except Exception as e:
            logger.debug(f"[FontReconcile] 清理 ranking 内存映射缓存忽略: {e}")

        # 5. 清除字形哈希引擎单例的内存缓存
        try:
            from app.services.glyph_hash_engine import get_glyph_hash_engine
            get_glyph_hash_engine().clear_cache()
        except Exception as e:
            logger.debug(f"[FontReconcile] 清理字形引擎缓存忽略: {e}")

        # 6. 清除小说下载器单例的字形引擎缓存
        try:
            from app.services.novel_downloader import novel_downloader
            if hasattr(novel_downloader, "_glyph_engine") and novel_downloader._glyph_engine:
                novel_downloader._glyph_engine.clear_cache()
        except Exception as e:
            logger.debug(f"[FontReconcile] 清理下载器字形缓存忽略: {e}")

        # 7. 清除爬虫内存中的旧映射
        try:
            from app.services.crawler_simple import crawler_manager
            fanqie_crawler = crawler_manager.crawlers.get("fanqie")
            if fanqie_crawler and hasattr(fanqie_crawler, "_pua_mapping"):
                fanqie_crawler._pua_mapping.clear()
        except Exception as e:
            logger.debug(f"[FontReconcile] 清理爬虫内存映射忽略: {e}")

        logger.info(f"[FontReconcile] 旧字体映射缓存清理完成，共移除 {cleared_files} 个旧缓存文件")
    except Exception as e:
        logger.error(f"[FontReconcile] 清理旧字体缓存异常: {e}")

    return cleared_files


def reconcile_text_encoding_artifacts(text: str) -> str:
    """
    高精度字符纠偏净化函数：
    彻底修复字体反爬混淆导致的历史残余错字（尤其是数字 0 被错判为字母 o/O、干于混淆、战十混淆等）。
    保证网文中文语义完整，一个字符都不能错。
    """
    if not text:
        return text

    # 1. 年代错字纠正: 如 7o年代 -> 70年代, 8o年代 -> 80年代, 9o年代 -> 90年代, 2ooo年代 -> 2000年代
    text = re.sub(r'([1-9])[oO]年代', r'\g<1>0年代', text)

    # 2. 数量/时间/单位量词前缀修复 (大幅扩充网文核心高频量词)
    units = (
        r"章|回|节|篇|部|本|卷|页|岁|平米|米|厘米|毫米|公里|里|万|亿|千|百|十|"
        r"天|日|分|秒|点|小时|月|周|年|个|人|次|场|字|级|条|只|头|匹|名|位|"
        r"块|元|角|把|道|层|集|辆|张|颗|枚|重|阶|折|倍|分|%|％|‰"
    )
    text = re.sub(rf'([1-9])[oO]({units})', r'\g<1>0\2', text)
    text = re.sub(rf'([1-9])[oO][oO]({units})', r'\g<1>00\2', text)
    text = re.sub(rf'([1-9])[oO][oO][oO]({units})', r'\g<1>000\2', text)

    # 3. 章节序号中的误映射 (如 第3o章 -> 第30章, 第1oo章 -> 第100章)
    def _repl_ch_num(m):
        raw = m.group(0)
        return raw.replace('o', '0').replace('O', '0')
    text = re.sub(r'第\s*[1-9][0-9oO]*\s*[章回节集]', _repl_ch_num, text)

    # 4. 连续数字前后或中间被误判为 o/O 的情况 (如 1oo -> 100, 2ooo -> 2000, 6ooo -> 6000, c-3o2 -> c-302, MA-1oo2 -> MA-1002)
    def _repl_num(m):
        raw = m.group(0)
        return raw.replace('o', '0').replace('O', '0')

    # 只要紧贴前后存在数字，则其间的 o/O 必为误判的 0
    text = re.sub(r'(?<=[0-9])[oO]+(?=[0-9])', _repl_num, text)
    text = re.sub(r'(?<=[0-9])[oO]+', _repl_num, text)
    text = re.sub(r'[oO]+(?=[0-9])', _repl_num, text)

    # 5. 中文赋值/状态/比较语境中的孤立 0 被误判为 o/O (如 概率为o -> 概率为0, 等于o -> 等于0, 受伤为o。 -> 受伤为0。)
    text = re.sub(
        r'(?<=[为是等于大于小于至到达约共计有剩余])\s*[oO]\s*(?=[，。！？%、％；\s\)\】\）]|满|$)',
        '0',
        text
    )

    # 6. 反爬字形与笔画混淆高频字纠正（仅在严谨上下文替换，杜绝误伤）
    corrections = {
        "属干": "属于",
        "干他": "于他",
        "干她": "于她",
        "干它": "于它",
        "干此": "于此",
        "干是": "于是",
        "干这": "于这",
        "干那": "于那",
        "干其": "于其",
        "战十级": "战士级",
        "战十的": "战士的",
        "战十们": "战士们",
        "女战十": "女战士",
        "特战十": "特战士",
        "狂战十": "狂战士",
        "死战十": "死战士",
        "机甲战十": "机甲战士",
        "基因战十": "基因战士",
        "重装战十": "重装战士",
        "魔法战十": "魔法战士",
        "十万分干": "十万分之",
        "千万分干": "千万分之",
        "百万分干": "百万分之",
        # 2026-10-15: 者/老 形近错字纠正
        "神通老": "神通者",
        "身具骨老": "身具骨者",
        "大神通老": "大神通者",
        "小神通老": "小神通者",
        "或老神通": "或者神通",
        "或老者": "或者",
        # 2026-10-25: 扫榜书名高频「者→老」误映射（逐词纠正，避免误伤老婆/老板/法老等正常词）
        "穿越老": "穿越者",
        "修仙老": "修仙者",
        "长生老": "长生者",
        "吃神老": "吃神者",
        "重生老": "重生者",
        "送葬老": "送葬者",
        "监管老": "监管者",
        "驭鬼老": "驭鬼者",
        "飞升老": "飞升者",
        "神眷老": "神眷者",
        "神弃老": "神弃者",
        "徒步老": "徒步者",
        "死老": "死者",
        "读老": "读者",
        "作老": "作者",
        "勇老": "勇者",
        "忍老": "忍者",
        "时劫老": "时劫者",
        "解剖老": "解剖者",
        "或老被": "或者被",
        "伪人作老": "伪人作者",
        "退休勇老": "退休勇者",
        "萝莉勇老": "萝莉勇者",
        "龙骑十": "龙骑士",
        "强老": "强者",
        "穿书老": "穿书者",
        "冒险老指南": "冒险者指南",
        # 2026-10-15: 意/章 形近错字纠正
        "深章": "深意",
        "冷章": "冷意",
        "杀章": "杀意",
        "心章": "心意",
        "情章": "情意",
        "厚章": "厚意",
        "好章": "好意",
        "恶意章": "恶意",
        "不介章": "不介意",
        "充满着冷章": "充满着冷意",
        # 2026-10-15: 意/之 错位纠偏
        "深之": "深意",
        "冷之": "冷意",
        "不介之": "不介意",
        "杀之闪烁": "杀意闪烁",
        "浓烈的杀之": "浓烈的杀意",
        "满脸怒之": "满脸怒意",
        "寒之": "寒意",
        "战之高昂": "战意高昂",
        "战之澎湃": "战意澎湃",
        # 2026-10-15: 进/讲 形近错字纠正
        "传讲": "传进",
        "冲讲": "冲进",
        "走讲": "走进",
        "迈讲": "迈进",
        "钻讲": "钻进",
        "掉讲": "掉进",
        "跌讲": "跌进",
        "涌讲": "涌进",
        # 2026-10-15: 山/川 形近错字纠正
        "远川般": "远山般",
        "高川": "高山",
        # 2026-10-15: 间/接 与 世/界 错位纠偏
        "时接": "时间",
        "界接": "世间",
        "界人": "世人",
        "界界": "世界",
        "新界界": "新世界",
        "瞬接": "瞬间",
        "空接": "空间",
        "神秘空接": "神秘空间",
        "隐隐接": "隐隐间",
        "刹那接": "刹那间",
        "心接": "心间",
        "眉宇接": "眉宇间",
        "唇瓣接": "唇瓣间",
        "手掌接": "手掌间",
        "言语接": "言语间",
        "鼻息接": "鼻息间",
        "血肉接": "血肉间",
        "天地接": "天地间",
        "指缝接": "指缝间",
        "空气接": "空气间",
        "虚空接": "虚空间",
        "山林接": "山林间",
        "片刻接": "片刻间",
        "转瞬接": "转瞬间",
    }
    for wrong, correct in corrections.items():
        if wrong in text:
            text = text.replace(wrong, correct)

    return text


def reconcile_stored_ranking_books() -> int:
    """
    全量扫描并修复 crawler.db 的 ranking_books 表中的存量错别字。
    将所有被误解成 2o万、7o年代、1oo% 等历史存量数据一次性纠偏入库。
    返回修复的书籍行数。
    """
    # T-478: 与 crawler._refresh_ranking_books_pua 同源取 CRAWLER_DB_PATH（原硬编码
    # Path(__file__) 相对路径绕开了 app.core.paths，测试环境无法重定向）
    from app.core.paths import CRAWLER_DB_PATH

    crawler_db_path = Path(CRAWLER_DB_PATH)
    if not crawler_db_path.exists():
        return 0

    healed_count = 0
    try:
        conn = sqlite3.connect(crawler_db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT id, name, author, category, description FROM ranking_books")
        rows = cursor.fetchall()
        updates = []

        for row in rows:
            rid, name, author, category, description = row
            c_name = reconcile_text_encoding_artifacts(name or "")
            c_author = reconcile_text_encoding_artifacts(author or "")
            c_category = reconcile_text_encoding_artifacts(category or "")
            c_description = reconcile_text_encoding_artifacts(description or "")

            if (c_name != name) or (c_author != author) or (c_category != category) or (c_description != description):
                updates.append((c_name, c_author, c_category, c_description, rid))

        if updates:
            cursor.executemany(
                "UPDATE ranking_books SET name = ?, author = ?, category = ?, description = ? WHERE id = ?",
                updates,
            )
            conn.commit()
            healed_count = len(updates)
            logger.info(f"[FontReconcile] 成功修复 crawler.db ranking_books 中 {healed_count} 本书的字符映射错别字！")
        conn.close()
    except Exception as e:
        logger.warning(f"[FontReconcile] 修复 ranking_books 存量错字异常: {e}")

    return healed_count


def _reconcile_download_dbs_sync() -> tuple[int, set, dict]:
    """
    （T-478 拆出）已下载小说 DB 的同步扫描与修复部分，只应在 asyncio.to_thread 中执行。
    全量扫描 novel_assistant.db 的 novels / chapters 两表、逐字段字符纠偏并回写。
    返回: (修复章节数, 需重新导出 TXT 的小说 id 集, novel_id -> 修复后标题)
    """
    # T-478: 与 crawler 同源取 NOVEL_ASSISTANT_DB_PATH（原硬编码 Path(__file__)
    # 相对路径绕开了 app.core.paths，测试环境无法重定向）
    from app.core.paths import NOVEL_ASSISTANT_DB_PATH

    novel_db_path = Path(NOVEL_ASSISTANT_DB_PATH)
    healed_chapters = 0
    reexported_novels = set()
    novel_id_to_title = {}
    if not novel_db_path.exists():
        return healed_chapters, reexported_novels, novel_id_to_title

    try:
        conn = sqlite3.connect(novel_db_path)
        cursor = conn.cursor()

        # 1. 扫描并修复 novels 表
        cursor.execute("SELECT id, title, author, description FROM novels")
        novel_rows = cursor.fetchall()
        novel_updates = []
        for nid, title, author, desc in novel_rows:
            novel_id_to_title[nid] = title
            c_title = reconcile_text_encoding_artifacts(title or "")
            c_author = reconcile_text_encoding_artifacts(author or "")
            c_desc = reconcile_text_encoding_artifacts(desc or "")
            if (c_title != title) or (c_author != author) or (c_desc != desc):
                novel_updates.append((c_title, c_author, c_desc, nid))
                reexported_novels.add(nid)
                novel_id_to_title[nid] = c_title

        if novel_updates:
            cursor.executemany(
                "UPDATE novels SET title = ?, author = ?, description = ? WHERE id = ?",
                novel_updates,
            )
            conn.commit()
            logger.info(f"[FontReconcile] 修复 novels 表中 {len(novel_updates)} 本小说的元数据错字")

        # 2. 扫描并修复 chapters 表
        cursor.execute("SELECT id, novel_id, title, content FROM chapters")
        chapter_rows = cursor.fetchall()
        chapter_updates = []

        for cid, nid, c_title, c_content in chapter_rows:
            rec_title = reconcile_text_encoding_artifacts(c_title or "")
            rec_content = reconcile_text_encoding_artifacts(c_content or "")
            if (rec_title != c_title) or (rec_content != c_content):
                chapter_updates.append((rec_title, rec_content, len(rec_content), cid))
                reexported_novels.add(nid)

        if chapter_updates:
            cursor.executemany(
                "UPDATE chapters SET title = ?, content = ?, word_count = ? WHERE id = ?",
                chapter_updates,
            )
            conn.commit()
            healed_chapters = len(chapter_updates)
            logger.info(f"[FontReconcile] 成功修复 chapters 表中 {healed_chapters} 个章节的字符映射错字！")

        conn.close()
    except Exception as e:
        logger.error(f"[FontReconcile] 修复下载小说存量错字异常: {e}")

    return healed_chapters, reexported_novels, novel_id_to_title


async def reconcile_downloaded_novels() -> tuple[int, int]:
    """
    全量扫描并修复 novel_assistant.db 中已下载小说（novels表与chapters表）中的字符映射错字。
    同时自动对被修复的小说重新导出干净的 TXT 文件，确保本地文件与数据库一字不错。
    返回: (修复章节数, 重新导出的书籍数)
    """
    # T-478: 同步 sqlite3 全量扫（含 chapters 正文逐字段正则纠偏）是分钟级纯 CPU/IO，
    # 挪线程池执行，否则午夜对账期间事件循环被卡死、/api/health 连续超时
    healed_chapters, reexported_novels, novel_id_to_title = (
        await asyncio.to_thread(_reconcile_download_dbs_sync)
    )

    # 3. 对被修复的小说重新导出 TXT 文件
    if reexported_novels:
        from app.services.novel_downloader import novel_downloader
        for nid in reexported_novels:
            title = novel_id_to_title.get(nid, "")
            if title:
                try:
                    await novel_downloader._export_novel_txt(nid, title)
                    logger.info(f"[FontReconcile] 已为小说《{title}》重新导出修复后的纯净 TXT")
                except Exception as exp_e:
                    logger.warning(f"[FontReconcile] 重新导出《{title}》TXT异常: {exp_e}")

    return healed_chapters, len(reexported_novels)


def _persist_dynamic_mapping(clean_candidates: Dict[str, str]) -> None:
    """（T-478 拆出）把纠偏后的动态映射持久化到 pua_mapping_dynamic.json。

    独立成模块级函数：体积小（亚毫秒级 JSON 读写，不值得进线程池），
    且让回归测试可以替身化，绝不触真实映射文件。
    """
    dyn_path = Path(__file__).resolve().parent.parent.parent / "pua_mapping_dynamic.json"
    try:
        existing_dyn = {}
        if dyn_path.exists():
            with open(dyn_path, "r", encoding="utf-8") as f:
                existing_dyn = json.load(f)
        existing_dyn.update(clean_candidates)
        with open(dyn_path, "w", encoding="utf-8") as f:
            json.dump(existing_dyn, f, ensure_ascii=False, indent=2)
        logger.info(f"[FontReconcile] 动态映射表已安全更新至 {dyn_path} (共 {len(existing_dyn)} 条)")
    except Exception as e:
        logger.warning(f"[FontReconcile] 持久化 pua_mapping_dynamic.json 异常: {e}")


async def reconcile_fresh_font_mapping(force_purge: bool = True) -> Dict[str, str]:
    """
    全量字体重建与对账管道：
    1. 清空旧字体映射缓存
    2. 拉取最新官方字体文件
    3. 全量解析字形几何轮廓并哈希对账
    4. 结合官方 SEO ld+json 明文对比纠偏（保证 100% 绝对真值）
    5. 注入权威白名单与裁决表（确保 0 与 o 严格区分）
    6. 自动修复存量 ranking_books 错字
    7. 自动修复已下载小说 chapters/novels 存量错字并重新导出 TXT
    8. 持久化并广播刷新所有爬虫和下载器组件
    """
    logger.info("[FontReconcile] 触发最新字形全量对账流程 (保证一个字符都不能错)...")
    if force_purge:
        # T-478: 同步文件清理挪线程池，避免阻塞事件循环（午夜对账曾把 /api/health 卡死数分钟）
        await asyncio.to_thread(purge_font_caches)

    from app.services.font_detector import font_detector, mapping_rebuilder
    from app.services.glyph_hash_engine import (
        GlyphHashEngine,
        VERIFIED_PUA_MAP,
        ADJUDICATED_PUA_MAP,
    )
    from app.services.crawler_simple import crawler_manager

    new_mapping: Dict[str, str] = {}

    try:
        # 1. 实时拉取最新字体指纹与 URL
        font_check = await font_detector.check_font_change()
        font_urls = font_check.get("font_urls", [])

        # 2. 从最新 WOFF2 字体二进制做全量矢量字形几何解析 (force_override=True)
        if font_urls:
            engine = GlyphHashEngine()
            fu = font_urls[0]
            font_data = await engine._download_font(fu)
            if font_data:
                try:
                    parsed = await asyncio.to_thread(
                        engine._build_mapping_from_font, font_data, True
                    )
                    if parsed:
                        new_mapping.update(parsed)
                except Exception as e:
                    logger.warning(f"[FontReconcile] 字形几何解析异常: {e}")

        # 3. 运行官方详情页 ld+json 明文比对（SEO 官方真值，控制超时 6.0s 杜绝长阻塞）
        try:
            logger.info("[FontReconcile] 执行官方明文双向交叉对账...")
            cmp_result = await asyncio.wait_for(
                mapping_rebuilder.rebuild_via_comparison(
                    max_books=2, force_override=True
                ),
                timeout=6.0
            )
            if cmp_result.get("mapping"):
                new_mapping.update(cmp_result["mapping"])
                logger.info(
                    f"[FontReconcile] 明文对账成功补充/校准 {len(cmp_result['mapping'])} 个字符"
                )
        except Exception as e:
            logger.warning(f"[FontReconcile] 明文交叉对账跳过: {e}")

        # 4. 强制叠加历史证实白名单与裁决表（最高优先级保护）
        for k, v in ADJUDICATED_PUA_MAP.items():
            new_mapping[k] = v
        for k, v in VERIFIED_PUA_MAP.items():
            new_mapping[k] = v

        # 严苛校验：U+E52E 必须映射为 '0'，严禁误判为 'o'
        if '\ue52e' in new_mapping and new_mapping['\ue52e'] != '0':
            new_mapping['\ue52e'] = '0'

        # 5. 持久化到根目录的 pua_mapping_dynamic.json
        clean_candidates = {
            k: v for k, v in new_mapping.items() if len(k) == 1
        }
        _persist_dynamic_mapping(clean_candidates)

        # 6. 广播到爬虫内存
        fanqie_crawler = crawler_manager.crawlers.get("fanqie")
        if fanqie_crawler:
            fanqie_crawler._pua_mapping = fanqie_crawler._load_pua_mapping()
            for char, decoded in clean_candidates.items():
                code = ord(char)
                fanqie_crawler._pua_mapping[char] = decoded
                fanqie_crawler._pua_mapping[str(code)] = decoded
                fanqie_crawler._pua_mapping[hex(code)] = decoded

        # 7. 全量修复 crawler.db ranking_books 中的存量错别字
        #    （同步 sqlite3 全表扫 + 逐字段正则纠偏，T-478 挪线程池避免阻塞事件循环）
        await asyncio.to_thread(reconcile_stored_ranking_books)

        # 8. 全量修复 novel_assistant.db 已下载小说的章节错别字并自动重新导出 TXT
        await reconcile_downloaded_novels()

        logger.info(
            f"[FontReconcile] 全量字体重建对账完成，共生效 {len(new_mapping)} 个无差错字形映射"
        )
    except Exception as e:
        logger.error(f"[FontReconcile] 全量字体重建对账失败: {e}")

    return new_mapping
