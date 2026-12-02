import pytest
import json
from unittest.mock import patch, MagicMock
from app.services.three_tier_outline_service import (
    get_three_tier_outline,
    ThreeTierOutline,
    VolumePlan,
    StoryChunk,
    ChapterCausalSentence,
)


def test_three_tier_outline_enrich_with_actual_chapters():
    """验证三层大纲自动挂载真实正文章节 ID、字数与全书大纲进度聚合"""
    mock_plan_data = {
        "novel_id": "novel_outline_01",
        "book_title": "凡人修仙大纲",
        "core_conflict": "资质平平与天道无情",
        "narrative_arc": "凡人崛起",
        "master_causal_statement": "韩立偶得掌天瓶，逆天改命",
        "volumes": [
            {
                "volume_index": 1,
                "volume_title": "第一卷 初入江湖",
                "volume_theme": "求生",
                "volume_goal": "立足七玄门",
                "chunks": [
                    {
                        "chunk_id": "chunk_1",
                        "chunk_index": 1,
                        "chunk_name": "七玄拜师",
                        "stage_desire": "拜入师门",
                        "realm_anchor": "凡人武夫",
                        "chunk_causal_story": "韩立进山考核，被墨大夫收留",
                        "closure_cliffhanger": "长春功初露异样",
                        "chapters": [
                            {
                                "chapter_index": 1,
                                "chapter_title": "第一章 山边小村",
                                "initial_state": "贫家少年",
                                "incident": "三叔引荐",
                                "confrontation": "离家别母",
                                "result": "抵达七玄门",
                                "hook": "骨相不合格",
                                "causal_statement": "因家贫求生而别离亲人，踏入江湖求存",
                                "target_words": 3000,
                                "pov_character": "韩立",
                            },
                            {
                                "chapter_index": 2,
                                "chapter_title": "第二章 墨大夫",
                                "initial_state": "落选待遣返",
                                "incident": "墨大夫挑选药童",
                                "confrontation": "搭脉测体",
                                "result": "成为药园弟子",
                                "hook": "传授长春功",
                                "causal_statement": "因特殊体质被墨大夫选为亲传，开启修仙前置",
                                "target_words": 3000,
                                "pov_character": "韩立",
                            },
                        ],
                    }
                ],
            }
        ],
    }

    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    # 第一次查询 three_tier_outlines 表返回大纲 json
    # 第二次查询 chapters 表返回章节 1（3200字）和章节 2（800字）
    mock_cursor.fetchone.return_value = [json.dumps(mock_plan_data, ensure_ascii=False)]
    mock_cursor.fetchall.return_value = [
        (1001, 1, 3200),  # id=1001, ch=1, words=3200 (>=1000 completed)
        (1002, 2, 800),   # id=1002, ch=2, words=800 (<1000 writing)
    ]

    with patch("sqlite3.connect", return_value=mock_conn):
        plan = get_three_tier_outline("novel_outline_01")
        assert plan.novel_id == "novel_outline_01"
        assert len(plan.volumes) == 1
        ch1 = plan.volumes[0].chunks[0].chapters[0]
        ch2 = plan.volumes[0].chunks[0].chapters[1]

        # 验证章节 1 挂载
        assert ch1.actual_chapter_id == "1001"
        assert ch1.actual_words == 3200
        assert ch1.is_completed is True

        # 验证章节 2 挂载
        assert ch2.actual_chapter_id == "1002"
        assert ch2.actual_words == 800
        assert ch2.is_completed is False

        # 验证全书进度聚合
        assert plan.total_target_words == 6000
        assert plan.total_actual_words == 4000
        assert plan.completion_rate == round(4000 / 6000 * 100, 1)
