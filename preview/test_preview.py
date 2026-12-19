"""候选版的离线测试。MP、网盘和网络均使用测试替身。"""

import importlib
import sys
from enum import Enum
from types import ModuleType, SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from build import build

REF = "a" * 40


@pytest.fixture
def mp(tmp_path, monkeypatch):
    build(tmp_path / "preview_plugin", backend_only=True)
    monkeypatch.syspath_prepend(str(tmp_path))

    def module(path, **members):
        m = ModuleType(path)
        m.__dict__.update(members)
        monkeypatch.setitem(sys.modules, path, m)

    module("app.core.event", Event=object, eventmanager=NS(register=lambda keys: lambda fn: fn))
    module("app.core.security", verify_token=lambda: None)
    module("app.core.config", settings=NS(PROXY={"https": "http://proxy.example"}))
    module("app.log", logger=NS(warning=lambda msg: None))
    module("app.schemas.types", MediaType=Enum("MediaType", {"TV": "电视剧", "MOVIE": "电影"}, type=str),
           EventType=NS(SubscribeAdded="add", SubscribeModified="edit"))
    module("app.plugins", _PluginBase=object)
    module("app.core.plugin", PluginManager=lambda: NS(running_plugins={}))
    module("app.plugins.p115strmhelper.schemas.offline", AddOfflineTaskPayload=NS)
    module("app.db.subscribe_oper", SubscribeOper=lambda: None)
    module("app.chain.subscribe", SubscribeChain=object, _subscribe_recognize_kwargs=None,
           build_subscribe_meta=None)
    try:
        yield importlib.import_module("preview_plugin")
    finally:
        for n in list(sys.modules):
            if n == "preview_plugin" or n.startswith("preview_plugin."):
                sys.modules.pop(n)


def test_channel_parse(mp):
    from preview_plugin.search.yihuagong.client import parse_page
    html = f"""<article class="zsky-result-row">
      <a class="zsky-result-link" href="/hash/{REF}.html">
      <span class="zsky-result-category"><span class="yh-category-label">影视</span></span>
      Big <mark>Buck</mark> Bunny (2008) 1080p</a>
      <div class="zsky-result-meta"><span>大小：253.4 MB</span></div></article>"""
    item, = parse_page(html.encode())
    assert item["title"] == "Big Buck Bunny (2008) 1080p"
    assert item["resource_ref"] == REF and item["size"] > 250_000_000
    assert not parse_page(html.replace("影视", "软件").encode())
    assert not parse_page(html.replace("1080p", "1080p.exe").encode())
    assert not parse_page(b'<div class="zsky-empty-card"></div>')
    with pytest.raises(mp.SearchError):
        parse_page(html.replace("/hash/", "https://external.invalid/hash/").encode())
    with pytest.raises(mp.SearchError):
        parse_page(b"challenge")


@pytest.mark.parametrize("title,ok", [
    ("Example.S02E04.1080p", True), ("Example.S02E03-E07", True),
    ("Example.S02E06", False), ("Example.S01E04", False), ("Example.S02E04.Trailer", False),
    ("ExampleX.S02E04", False), ("例子第二季第04集", True),
    ("例子第三季第04集", False), ("Example.S02E04.CAMRip", False),
])
def test_tv(mp, title, ok):
    q = mp.SearchQuery(NS(), "电视剧", season=2, target_episodes=(4,))
    row, _ = mp.assess(dict(title=title + " [中文字幕]", resource_ref=REF), q, ["Example", "例子"])
    assert bool(row) is ok


def test_strict_subtitles(mp):
    from preview_plugin.search.yihuagong.service import subtitle_marker
    for marker in ("中字", "中文字幕", "简体中文字幕", "繁體中文字幕", "中英双字", "中英双语字幕",
                   "内封简中", "簡英特效字幕", "國粵雙語繁英字幕", "简繁英字幕", "简繁双语特效字幕",
                   "CHS.SUBS", "zh-Hant.srt", "Chinese.Subtitles", "SUB.CHT", "字幕：中文"):
        assert subtitle_marker("Example.2008.[" + marker + "].mkv"), marker
    for marker in ("国语", "中文配音", "双语", "简体中文配音", "中英双语", "无字幕", "无中文字幕",
                   "无中字", "不含中英字幕", "中文配音.英文字幕", "English Subtitles", "简中配音",
                   "中文字幕组", "双语字幕", "国语中字另下", "NO Chinese Subs", "CHS.Audio", "国语.英字"):
        assert not subtitle_marker("Example.2008.[" + marker + "].mkv"), marker


def test_http_guardrails(mp, monkeypatch):
    import time
    from preview_plugin.search.yihuagong import client as c
    calls = []

    class Response:
        status_code = 429
        headers = {"Retry-After": "3600"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class Session(Response):
        headers = {}
        proxies = {}

        def get(self, url, **kwargs):
            assert not self.trust_env
            assert self.proxies == {"https": "http://proxy.example"}
            assert kwargs["verify"] and not kwargs["allow_redirects"]
            calls.append(url)
            return Response()

    monkeypatch.setattr(c, "Session", Session)
    client = c.YihuaClient()
    with pytest.raises(c.SearchError, match="暂停 60 分钟"):
        client.search("Big Buck Bunny")
    assert client._blocked > time.monotonic() + 3590
    with pytest.raises(c.SearchError, match="等待"):
        client.search("Another")
    assert calls == [c.BASE + "/"]
    assert c._cooldown("not a date") == 1800
    assert c._cooldown("30") == 1800


def test_official_form(mp, monkeypatch):
    from preview_plugin.search.yihuagong import client as c
    from contextlib import contextmanager
    client = c.YihuaClient()
    home = b"<html></html>"
    calls = []
    location = "/search-big%20buck%20bunny-1-1-1.html"
    second = "/search-big%20buck%20bunny-1-1-2.html?pager_direction=next&time_range=all"

    @contextmanager
    def open_page(session, path, **kwargs):
        calls.append(path)
        if path == "/search-filter":
            assert kwargs["params"] == {"q": "big buck bunny", "category": "1", "order": "1",
                                        "size_range": "all", "time_range": "all"}
            yield NS(status_code=302, headers={"Location": location})
        else:
            next_link = second if path == location else "https://other.example/untrusted"
            html = f'<meta charset="utf-8"><div class="zsky-empty-card"></div><a href="{next_link}">下一页</a>'
            yield NS(status_code=200, iter_content=lambda size: [home if path == "/" else html.encode()])

    monkeypatch.setattr(client, "_open", open_page)
    assert client.search("Big Buck Bunny") == []
    assert client.search("Big Buck Bunny") == []
    assert calls == ["/", "/search-filter", location, second]
    location = "https://other.example" + location
    with pytest.raises(c.SearchError, match="非搜索页"):
        client._search_form(None, "big buck bunny")
    assert calls[-1] == "/search-filter"


def test_detail_integrity(mp, monkeypatch):
    from preview_plugin.search.yihuagong import client as c
    client = c.YihuaClient()
    href = "magnet:?xt=urn:btih:"
    html = '<a class="zsky-resource-download" href="{}"></a>'
    monkeypatch.setattr(client, "_get", lambda path: html.format(href + "b" * 40))
    with pytest.raises(c.SearchError):
        client.resolve(REF)
    monkeypatch.setattr(client, "_get", lambda path: html.format(href + REF))
    assert client.resolve(REF) == href + REF
    with pytest.raises(c.SearchError):
        client.resolve("../bogus")
    with pytest.raises(HTTPException) as exc:
        mp._admin(NS(super_user=False))
    assert exc.value.status_code == 403


def test_year_sorting_and_dedup(mp):
    q = mp.SearchQuery(NS(title="Example", year=2019), "电影", subscribe=NS(name="例子", resolution="1080p"))
    service = mp.YihuaDefinition.create_service(NS(search=lambda kw: [
        dict(title="Example (2019) 720p 中英双字", size=999, recent="2020", resource_ref="a"),
        dict(title="Example (2019) 1080p 繁英字幕", size=555, recent="2026", resource_ref="b"),
        dict(title="Example (2008) 1080p", size=888, recent="", resource_ref="c"),
        dict(title="Example.S01E02.1080p", size=777, recent="", resource_ref="d"),
        dict(title="Example (2019) 4k 国语", size=3000, recent="", resource_ref="e"),
        dict(title="Example (2019) 4k 无中字", size=4000, recent="", resource_ref="f"),
    ]), {})
    rows, rejects = service.collect(q)
    assert [i["resource_ref"] for i in rows] == ["a", "b"]
    assert all(i["subtitle"] for i in rows)
    assert rejects == {"年份不符": 1, "类型不符": 1, "未明确标注中文字幕": 2}


def test_merge_before_limit(mp):
    q = mp.SearchQuery(NS(title="Example", year=2019), "电影", subscribe=NS(name="例子"), result_limit=2)
    def search(kw):
        sizes = [1, 2, 3, 4, 5, 6] if kw == "例子" else [5, 7]
        return [dict(title="Example (2019) 中字", size=s, recent="", resource_ref=str(s)) for s in sizes]
    service = mp.YihuaDefinition.create_service(NS(search=search), {})
    assert [i["size"] for i in service.search(q)] == [7, 6]


def test_old_cache_is_not_submittable(mp, monkeypatch):
    monkeypatch.setattr(mp, "SubscribeOper", lambda: NS(list=lambda: []))
    plugin = mp.CloudSubscribe()
    plugin.get_data = lambda key: dict(auto=False, results={"2": {"items": [{"resource_ref": REF}]}},
                                       orders={REF: "已提交"})
    plugin.init_plugin()
    try:
        assert not plugin._data["results"]
        assert not plugin._data["auto"] and plugin._data["orders"][REF] == "已提交"
        with pytest.raises(HTTPException) as err:
            plugin.submit(mp.Submission(sid=2, ref=REF, confirmed=True))
        assert err.value.status_code == 409
    finally:
        plugin.stop_service()


def test_flow(mp, monkeypatch):
    from preview_plugin.search.yihuagong.client import YihuaClient
    sub = NS(id=2, name="Example", year=2019, type="电影", state="R", season=None)
    monkeypatch.setattr(mp, "SubscribeOper", lambda: NS(list=lambda: [sub], get=lambda sid: sub))
    monkeypatch.setattr(mp, "_query", lambda sub: mp.SearchQuery(NS(title=sub.name, year=2019),
                                                                  "电影", subscribe=sub))
    monkeypatch.setattr(YihuaClient, "search", lambda self, kw: [
        dict(title="Example (2019) 1080p 中文字幕", size=10, resource_ref=REF, recent="")])
    monkeypatch.setattr(YihuaClient, "resolve", lambda self, ref: "fake")
    sent = []
    helper = NS(get_state=lambda: True, api=NS(add_offline_task_api=lambda payload:
                                              sent.append(payload) or NS(code=0)))
    monkeypatch.setattr(mp, "PluginManager", lambda: NS(running_plugins={"P115StrmHelper": helper}))
    plugin = mp.CloudSubscribe()
    plugin.get_data = lambda key: None
    plugin.save_data = lambda *args: None
    plugin.init_plugin()
    try:
        plugin.on_subscribe(NS(event_data={"subscribe_id": 2}))
        plugin._pool.submit(lambda: None).result(timeout=5)
        assert not sent
        assert len(plugin.board()["rows"][0]["items"]) == 1
        for sid, ref, confirm in [(0, REF, True), (2, REF, False), (2, "b" * 40, True)]:
            with pytest.raises(HTTPException):
                plugin.submit(mp.Submission(sid=sid, ref=ref, confirmed=confirm))
        payload = mp.Submission(sid=2, ref=REF, confirmed=True)
        sub.state = "S"
        with pytest.raises(HTTPException):
            plugin.submit(payload)
        sub.state = "R"
        assert not sent
        plugin.submit(payload)
        with pytest.raises(HTTPException):
            plugin.submit(payload)
        assert len(sent) == 1
    finally:
        plugin.stop_service()
