"""双流派融合⑤：创作后回写人物库 / 世界观。

写完一章（或采纳一次 AI 改动）后，正文里冒出的新名字、新地名不会自己
走进人物库和世界观——拖到三十章后再回头补就已经对不上了。所以提供
`POST /creative/entities/extract`：复用既有抽取能力扫正文，和库内已有
设定比对后**只返回还没有的新设定**，由作者勾选回写（回写走既有
characters/world 创建接口，保证 world_model 同步等副作用一致）。

这里锁住三条纪律：
1. 抽取是昂贵的 LLM 调用——正文太短必须直接短路返回，不烧 token；
2. 「已入库」的判定要经得起噪声：名字带书名号/空白/标点的必须归一化后比对，
   否则同一个「林晚」换个写法就重复入库；
3. LLM 抽出来的脏数据（非 dict、空名、超长名）必须挡在返回值之外。
"""
import pytest
from unittest.mock import AsyncMock, patch

from app.api.creative import (
    _norm_entity_name,
    _is_generic_name,
    extract_entities_for_writeback,
    ExtractEntitiesRequest,
)


# ---------- 名字归一化 ----------

def test_norm_name_strips_wrappers_and_whitespace():
    assert _norm_entity_name(' 林晚 ') == '林晚'
    assert _norm_entity_name('《林晚》') == '林晚'
    assert _norm_entity_name('「林晚」') == '林晚'
    assert _norm_entity_name('林 晚') == '林晚'


def test_norm_name_case_insensitive_and_empty_safe():
    assert _norm_entity_name('ABC') == _norm_entity_name('abc')
    assert _norm_entity_name(None) == ''
    assert _norm_entity_name('') == ''
    assert _norm_entity_name('   ') == ''


# ---------- 占位泛称过滤 ----------

def test_generic_placeholder_names_are_flagged():
    """「同学甲/路人/弟子1」这类占位泛称必须拦下，回写进库就是垃圾条目"""
    for bad in ('同学甲', '同学乙', '路人', '路人丙', '弟子1', '群众', '围观群众',
                '某人', '某某', '侍卫甲', '同学AB'):
        assert _is_generic_name(bad), f'{bad} 应判为泛称'
    # 有真实指代的称谓不拦，交给作者勾选时把关
    for good in ('崔婶', '先知', '江贺', '父亲', '老板娘', '中州市', '沈青崖'):
        assert not _is_generic_name(good), f'{good} 不应判为泛称'
    assert _is_generic_name('A')  # 单字太短


# ---------- 短路纪律 ----------

@pytest.mark.asyncio
async def test_short_content_short_circuits_without_llm():
    """正文太短必须直接返回空，不触发 LLM 调用"""
    with patch('app.services.ai_helper.AIService.extract_entities_from_chapter', new_callable=AsyncMock) as mock_llm:
        resp = await extract_entities_for_writeback(ExtractEntitiesRequest(novel_id=1, content='太短了'))
    assert resp['data']['stats']['extracted'] == 0
    assert resp['data']['characters'] == []
    mock_llm.assert_not_called()


# ---------- 去重与脏数据 ----------

def _patch_db(monkeypatch, existing_chars, existing_worlds):
    """把 get_db 换成假连接，模拟库内已有设定"""
    class _FakeCursor:
        def __init__(self, rows):
            self._rows = rows

        async def fetchall(self):
            return self._rows

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _FakeConn:
        # aiosqlite 的 Connection.execute 返回「可 await 且可 async with」的游标对象，
        # 不是协程——所以这里必须是普通函数
        def execute(self, sql, *a, **k):
            if 'FROM characters' in sql:
                return _FakeCursor(existing_chars)
            return _FakeCursor(existing_worlds)

        async def close(self):
            pass

    async def _fake_get_db():
        return _FakeConn()

    import app.api.creative as creative_mod
    monkeypatch.setattr(creative_mod, 'get_db', _fake_get_db)


@pytest.mark.asyncio
async def test_existing_entities_are_skipped(monkeypatch):
    """库内已有的角色/世界观必须被过滤，不能重复回写"""
    _patch_db(
        monkeypatch,
        existing_chars=[('林晚', ''), ('沈青崖', '青崖居士')],
        existing_worlds=[('青云宗',)],
    )
    fake_extract = AsyncMock(return_value={
        'characters': [
            {'name': '林晚', 'identity': '女主', 'description': 'x'},
            {'name': '《林晚》', 'identity': '', 'description': ''},  # 同人换皮
            {'name': '青崖居士', 'identity': '', 'description': ''},  # 别名命中
            {'name': '新人物甲', 'identity': '配角', 'description': 'y'},
        ],
        'worldview_nodes': [
            {'name': '青云宗', 'node_type': '宗门', 'description': ''},
            {'name': '落霞谷', 'node_type': '秘境', 'description': ''},
        ],
        'relationships': [],
    })
    with patch('app.services.ai_helper.AIService.extract_entities_from_chapter', fake_extract):
        resp = await extract_entities_for_writeback(
            ExtractEntitiesRequest(novel_id=1, content='这是一段足够长的正文内容，用来通过最短长度检查。' * 5)
        )
    data = resp['data']
    assert [c['name'] for c in data['characters']] == ['新人物甲']
    assert [w['name'] for w in data['worldview_nodes']] == ['落霞谷']
    # 《林晚》与林晚归一化同 key，在抽取侧就作为重复被吞掉，不会重复出现在跳过名单里
    assert set(data['existing_skipped']) == {'林晚', '青崖居士', '青云宗'}
    assert data['stats']['new'] == 2
    assert data['stats']['existing_skipped'] == 3


@pytest.mark.asyncio
async def test_dirty_llm_output_is_filtered(monkeypatch):
    """LLM 输出的脏数据（非 dict / 空名 / 超长名 / 重名）必须挡在外面"""
    _patch_db(monkeypatch, existing_chars=[], existing_worlds=[])
    fake_extract = AsyncMock(return_value={
        'characters': [
            '不是字典的脏数据',
            {'name': '', 'identity': ''},
            {'name': 'a' * 30, 'identity': ''},  # 超长名
            {'name': '同学甲', 'identity': ''},  # 占位泛称
            {'name': '重复名', 'identity': '第一次'},
            {'name': '重复名', 'identity': '第二次'},  # 去重
            {'name': '干净角色', 'identity': '主角', 'description': 'ok'},
        ],
        'worldview_nodes': [None, {'name': '  ', 'node_type': ''}, {'name': '无名之地', 'node_type': '禁地'}],
        'relationships': [
            {'source': '', 'target': '没人'},  # 缺 source
            {'source': '干净角色', 'target': '重复名', 'relation_type': '宿敌'},
        ],
    })
    with patch('app.services.ai_helper.AIService.extract_entities_from_chapter', fake_extract):
        resp = await extract_entities_for_writeback(
            ExtractEntitiesRequest(novel_id=1, content='这是一段足够长的正文内容，用来通过最短长度检查。' * 5)
        )
    data = resp['data']
    assert [c['name'] for c in data['characters']] == ['重复名', '干净角色']
    assert [w['name'] for w in data['worldview_nodes']] == ['无名之地']
    assert len(data['relationships']) == 1
    assert data['relationships'][0]['source'] == '干净角色'
