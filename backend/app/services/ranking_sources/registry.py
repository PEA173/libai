"""registry.py — 六平台 / 38 榜单元型注册表（唯一事实源，/ranking/sources 由它驱动）。

list_key 规则：`{platform}:{list_key}` 全局唯一；七猫的 list_key 形如 `hot_date`
（榜类型_周期），URL 由 adapter 按 list_key 拼装。
status 由 status.py 依据 dry-run 证据动态覆盖——这里登记的是「原型声明」，
不代表已经能取数。
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, List

SOURCES_DIR = "ranking_sources"

# status 阶梯：planned → dryrun_ok → active（连续 3 天 dry-run 通过）
# declared_status 只写「实现状态」；最终 status 由 status.py 合成。
PLATFORM_SOURCES: List[Dict[str, Any]] = [
    {
        "id": "fanqie",
        "name": "番茄小说",
        "declared_status": "active",  # 既有采集链路（crawler_simple），行为不变
        "adapter": "builtin",
        "heat_label": "在读",
        "lists": [
            {"list_key": "阅读榜|male", "name": "男频阅读榜", "rank_type": "阅读榜", "gender": "male"},
            {"list_key": "阅读榜|female", "name": "女频阅读榜", "rank_type": "阅读榜", "gender": "female"},
            {"list_key": "新书榜|male", "name": "男频新书榜", "rank_type": "新书榜", "gender": "male"},
            {"list_key": "新书榜|female", "name": "女频新书榜", "rank_type": "新书榜", "gender": "female"},
            {"list_key": "短故事|short", "name": "短故事", "rank_type": "短故事", "gender": "short"},
        ],
    },
    {
        "id": "qimao",
        "name": "七猫中文网",
        "declared_status": "active",  # 实机探通：/paihang/{boy|girl}/{type}/{date|month}/ SSR 可解析
        "adapter": "qimao_html",
        "heat_label": "热度",
        "lists": [
            {"list_key": "hot_date", "name": "大热榜·日", "url": "/paihang/{channel}/hot/date/"},
            {"list_key": "hot_month", "name": "大热榜·月", "url": "/paihang/{channel}/hot/month/"},
            {"list_key": "new_date", "name": "新书榜", "url": "/paihang/{channel}/new/date/"},
            {"list_key": "collect_date", "name": "收藏榜", "url": "/paihang/{channel}/collect/date/"},
            {"list_key": "update_date", "name": "更新榜", "url": "/paihang/{channel}/update/date/"},
            {"list_key": "over_date", "name": "完结榜", "url": "/paihang/{channel}/over/date/"},
        ],
        # channel 占位由 adapter 展开 boy/girl（两频道 × 5 元型 = 10 个实体榜，原型计 5）
    },
    {
        "id": "qidian",
        "name": "起点中文网",
        "declared_status": "active",
        "adapter": "qidian_html",
        "heat_label": "月票",
        "lists": [
            {"list_key": "yuepiao", "name": "月票榜", "url": "/rank/yuepiao"},
            {"list_key": "changxiao", "name": "畅销榜", "url": "/rank/changxiao"},
            {"list_key": "yuedu", "name": "阅读指数榜", "url": "/rank/yuedu"},
            {"list_key": "tuijian", "name": "推荐榜", "url": "/rank/tuijian"},
            {"list_key": "shuyou", "name": "书友榜", "url": "/rank/shuyou"},
            {"list_key": "xinshu", "name": "新书榜", "url": "/rank/xinshu"},
            {"list_key": "qianyue", "name": "签约新作榜", "url": "/rank/qianyue"},
            {"list_key": "newauthor", "name": "新人榜", "url": "/rank/newauthor"},
        ],
    },
    {
        "id": "faloo",
        "name": "飞卢小说网",
        "declared_status": "active",
        "adapter": "faloo_html",
        "heat_label": "点击",
        "lists": [
            {"list_key": "yuepiao", "name": "月票榜"},
            {"list_key": "xinshu_pk", "name": "新书PK榜"},
            {"list_key": "dianji", "name": "点击榜"},
            {"list_key": "dashang", "name": "打赏榜"},
            {"list_key": "xianhua", "name": "鲜花榜"},
            {"list_key": "shoucang", "name": "收藏榜"},
            {"list_key": "cuigeng", "name": "催更榜"},
            {"list_key": "wanben", "name": "完本榜"},
        ],
    },
    {
        "id": "jjwxc",
        "name": "晋江文学城",
        "declared_status": "active",
        "adapter": "jjwxc_html",
        "heat_label": "积分",
        "lists": [
            {"list_key": "totalpoints", "name": "总分榜", "url": "/topten.php?orderstr=7", "verified": True},
            {"list_key": "month", "name": "月榜", "url": "/topten.php?orderstr=5", "verified": True},
            {"list_key": "season", "name": "季榜", "url": "/topten.php?orderstr=4", "verified": True},
            {"list_key": "half", "name": "半年榜", "url": "/topten.php?orderstr=6", "verified": True},
            {"list_key": "qianzi", "name": "千字金榜", "url": "/topten.php?orderstr=21", "verified": True},
            {"list_key": "finish_quan", "name": "完结全订榜", "url": "/topten.php?orderstr=22", "verified": True},
            {"list_key": "new_vip", "name": "VIP新文榜", "url": "/topten.php?orderstr=24", "verified": True},
        ],
    },
    {
        "id": "zhihu_yanyan",
        "name": "知乎盐言故事",
        "declared_status": "active",
        "adapter": "yanyan_api",
        "heat_label": "盐值",
        "lists": [
            {"list_key": "hot", "name": "热度榜"},
            {"list_key": "hot_search", "name": "热搜榜"},
            {"list_key": "yan_value", "name": "盐气榜"},
            {"list_key": "new", "name": "新书榜"},
            {"list_key": "potential", "name": "潜力榜"},
            {"list_key": "koubei", "name": "口碑榜"},
            {"list_key": "interact", "name": "互动榜"},
            {"list_key": "changpian", "name": "长篇榜"},
        ],
    },
    {
        "id": "hongguo",
        "name": "红果短剧",
        "declared_status": "active",
        "adapter": "hongguo_api",
        "heat_label": "热度",
        "lists": [
            {"list_key": "subject_composite", "name": "题材综合榜"},
            {"list_key": "subject_supply", "name": "题材供需榜"},
            {"list_key": "subject_surge", "name": "题材飙升榜"},
            {"list_key": "hg_hot", "name": "红果热播榜"},
            {"list_key": "hg_good", "name": "红果好评榜"},
            {"list_key": "hg_reserve", "name": "红果预约榜"},
            {"list_key": "dy_hot", "name": "抖音热播榜"},
            {"list_key": "ip_pool", "name": "番茄短剧IP池"},
        ],
    },
]

_PLATFORM_ALIASES: Dict[str, str] = {
    "feilu": "faloo",
    "jinjiang": "jjwxc",
    "yanyue": "zhihu_yanyan",
    "yanyan": "zhihu_yanyan",
    "zhihu-yanyan": "zhihu_yanyan",
    "shortdramas": "hongguo",
    "hongguo_drama": "hongguo",
}


def normalize_platform_id(platform_id: str) -> str:
    raw = str(platform_id or "").strip().lower()
    return _PLATFORM_ALIASES.get(raw, raw)


def get_source(platform_id: str) -> Dict[str, Any] | None:
    norm = normalize_platform_id(platform_id)
    for s in PLATFORM_SOURCES:
        if s["id"] == norm:
            return s
    return None


def iter_lists(platform_id: str) -> Iterator[Dict[str, Any]]:
    s = get_source(platform_id) or {}
    for lst in s.get("lists", []):
        yield lst
