"""The loopback server behind the VectorCraft panel.

Unlike the stdio helper this one can be reached by anything on the machine,
including web pages open in the same browser, so most of what is tested here is
what it refuses.
"""

import http.client
import json
import threading

import pytest

from cameo_helper import driver, web
from fake_vectorcraft import FakeVectorCraft, node, path

TOKEN = "s3cret"


@pytest.fixture
def server(tmp_path):
    srv = web.PanelServer(web.App(
        TOKEN, str(tmp_path), settings_file=str(tmp_path / "panel" / "settings.json")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def request(server, method, url, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
    conn.request(method, url, body=None if body is None else json.dumps(body),
                 headers=headers or {})
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response, data


def post(server, url, body=None, token=TOKEN, **headers):
    return request(server, "POST", url, body or {}, dict({"X-Cameo-Token": token}, **headers))


def rpc(server, method, params=None):
    response, data = post(server, "/api/rpc", {"method": method, "params": params or {}})
    assert response.status == 200
    return [json.loads(line) for line in data.splitlines()]


def test_the_page_is_the_illustrator_panel_with_another_host(server):
    response, page = request(server, "GET", "/")

    assert response.status == 200
    assert b'id="send"' in page
    assert b"js/host-web.js" in page
    assert b"CSInterface" not in page and b"host-illustrator" not in page
    assert "default-src 'self'" in response.getheader("Content-Security-Policy")


def test_only_the_listed_files_are_served(server):
    for url in ("/css/style.css", "/js/main.js", "/js/host-web.js"):
        assert request(server, "GET", url)[0].status == 200
    for url in ("/js/helper.js", "/index.html", "/../helper/cameo_helper/web.py",
                "/CSXS/manifest.xml", "/favicon.ico"):
        assert request(server, "GET", url)[0].status == 404


def test_the_api_needs_the_token(server):
    for token in ("", "wrong", TOKEN + "x"):
        assert post(server, "/api/extract", token=token)[0].status == 403


def test_another_host_name_is_refused(server):
    # DNS rebinding: a page on evil.example resolving its own name to 127.0.0.1.
    assert post(server, "/api/alive", Host="evil.example")[0].status == 403
    assert request(server, "GET", "/", headers={"Host": "evil.example"})[0].status == 403


def test_cross_origin_preflight_is_not_answered(server):
    response, _ = request(server, "OPTIONS", "/api/rpc", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})

    assert response.status == 501
    assert response.getheader("Access-Control-Allow-Origin") is None


def test_ping(server):
    assert rpc(server, "ping")[-1]["ok"] is True


def test_a_page_cannot_shut_the_server_down(server):
    reply = rpc(server, "shutdown")[-1]

    assert reply["ok"] is False and reply["error"]["kind"] == "protocol"


def test_without_vectorcraft_the_reason_reaches_the_panel(server):
    payload = json.loads(post(server, "/api/extract")[1])

    assert payload["ok"] is False
    assert "Let AI agents use this window" in payload["error"]


@pytest.mark.skipif(not driver.available(), reason="driver unavailable")
def test_from_vectorcraft_to_a_dry_run(server, tmp_path):
    square = [[72, 72], [144, 72], [144, 144], [72, 144], [72, 72]]
    with FakeVectorCraft(tmp_path, layers=[node(1, "Layer", path(2))]) as app:
        app.lines = {2: [square]}
        payload = json.loads(post(server, "/api/extract")[1])

    messages = rpc(server, "cut", {
        "paths": payload["paths"],
        "media_width": payload["artboard"]["width_mm"],
        "media_height": payload["artboard"]["height_mm"],
        "dry_run": True, "return_preview": True,
    })

    assert [m["event"] for m in messages[:-1]] and messages[-1]["ok"] is True
    result = messages[-1]["result"]
    assert result["preview_paths"] == 1
    assert result["bbox"]["width_mm"] == pytest.approx(25.4, abs=0.05)


def test_settings_outlast_the_server(server, tmp_path):
    assert json.loads(post(server, "/api/settings")[1]) == {}

    post(server, "/api/settings", {"save": {"media": "106", "materials": {}}})

    assert json.loads(post(server, "/api/settings")[1])["media"] == "106"
    again = web.Settings(str(tmp_path / "panel" / "settings.json"))
    assert again.load()["media"] == "106"


def test_a_damaged_settings_file_is_ignored(tmp_path):
    damaged = tmp_path / "settings.json"
    damaged.write_text("{not json")

    assert web.Settings(str(damaged)).load() == {}


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_the_server_stops_after_the_last_tab_closes():
    clock = Clock()
    life = web.Lifecycle(clock)
    life.seen("a")
    life.seen("b")
    life.closed("a")
    clock.now = 60
    assert life.finished(busy=False) is None

    life.closed("b")
    clock.now = 65
    assert life.finished(busy=False) is None  # a reload would be back by now
    clock.now = 71
    assert life.finished(busy=False) == "The panel was closed"


def test_a_reload_keeps_the_server():
    clock = Clock()
    life = web.Lifecycle(clock)
    life.seen("old")
    life.closed("old")
    clock.now = 1
    life.seen("new")
    clock.now = 100
    assert life.finished(busy=False) is None


def test_a_tab_whose_goodbye_was_lost_does_not_count_for_ever():
    clock = Clock()
    life = web.Lifecycle(clock)
    life.seen("lost")
    clock.now = life.PAGE_SECONDS + 1
    life.seen("b")
    life.closed("b")
    clock.now += life.CLOSED_SECONDS
    assert life.finished(busy=False) == "The panel was closed"


def test_the_server_never_stops_during_a_cut():
    clock = Clock()
    life = web.Lifecycle(clock)
    life.seen("a")
    life.closed("a")
    clock.now = 10_000
    assert life.finished(busy=True) is None
