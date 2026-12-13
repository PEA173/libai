"""热度口径标签：同一列 heat 在六个平台是六种东西。

这组用例锁的是"不许把积分当在读"：番茄 heat=在读、晋江=总积分、
起点/飞卢按榜单是月票或点击、七猫/盐言=热度。取不到就返回空串，
由调用方决定措辞——后端不替平台编一个单位。
"""

from datetime import datetime

from app.api.ranking import book_info_to_response
from app.services.ranking_service import RankingBook
from app.services.ranking_sources.heat_labels import heat_label_of, list_key_of


def _book(platform: str, rank_type: str, tags: str = "[]", category: str = "古风世情") -> RankingBook:
    return RankingBook(
        id=1,
        book_id="x",
        rank=1,
        name="测试书",
        author="作者",
        category=category,
        sub_category="",
        words=100,
        status="连载中",
        platform=platform,
        heat=189000,
        heat_trend="stable",
        weekly_clicks=None,
        collection_count=0,
        rating=0,
        tags=tags,
        description="简介",
        cover_url="",
        rank_type=rank_type,
        gender="male",
        updated_at=datetime.now(),
    )


def test_fanqie_heat_is_readers_not_clicks():
    assert heat_label_of("fanqie", "阅读榜") == "在读"
    assert heat_label_of("fanqie", "新书榜") == "在读"
    assert heat_label_of("fanqie", "短故事") == "在读"


def test_qimao_and_yanyan_use_platform_heat():
    assert heat_label_of("qimao", "大热榜·日") == "热度"
    # 盐言平台默认是盐值，但热度榜这一榜的数是热度——按榜取，不按平台糊成一片
    assert heat_label_of("zhihu_yanyan", "热度榜") == "热度"
    assert heat_label_of("zhihu_yanyan", "盐气榜") == "盐值"


def test_jjwxc_heat_is_total_points():
    assert heat_label_of("jjwxc", "总分榜") == "积分"
    assert heat_label_of("jjwxc", "月榜") == "积分"


def test_qidian_and_faloo_labels_follow_the_board_not_the_site():
    # 起点平台默认月票，但畅销榜那一列不是月票
    assert heat_label_of("qidian", "月票榜") == "月票"
    assert heat_label_of("qidian", "畅销榜") == "热度"
    assert heat_label_of("qidian", "阅读指数榜") == "阅读"
    # 飞卢平台默认点击，但月票榜那一列不是点击
    assert heat_label_of("faloo", "月票榜") == "月票"
    assert heat_label_of("faloo", "点击榜") == "点击"


def test_unknown_platform_gets_empty_label_not_a_guess():
    # 不知道就是空串；调用方会退回「热度」，绝不冒充「在读」
    assert heat_label_of("不存在的平台", "月票榜") == ""
    assert heat_label_of("fanqie", "不存在的榜") == "在读"  # 平台级兜底仍在


def test_chinese_board_name_resolves_to_list_key():
    assert list_key_of("qidian", "月票榜") == "yuepiao"
    assert list_key_of("faloo", "月票榜") == "yuepiao"
    assert list_key_of("qidian", "") is None


def test_response_carries_label_and_backfills_tags_from_category():
    # 番茄主榜库里标签为空，但 category 是真实分类：读接口用分类补一位，不编标签
    resp = book_info_to_response(_book("fanqie", "阅读榜", tags="[]", category="古风世情"))
    assert resp is not None
    assert resp.heatLabel == "在读"
    assert resp.tags == ["古风世情"]

    # 本来就有标签的书不许被覆盖
    resp = book_info_to_response(_book("jjwxc", "总分榜", tags='["原创", "言情"]', category="原创-言情-近代现代-爱情"))
    assert resp is not None
    assert resp.heatLabel == "积分"
    assert resp.tags == ["原创", "言情"]
