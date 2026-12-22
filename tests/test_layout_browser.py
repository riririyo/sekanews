# -*- coding: utf-8 -*-
"""実ブラウザ(Playwright + Chromium)での配置と指の操作の確認: 部品どうしが重ならない・地図の出典が隠れない・
タップ領域が44px以上・次の街・一覧の引き上げ(3段階)・詳細の左右送りと「戻る」。
Playwright/Chromiumが無い、またはCDN(MapLibre)に届かない環境ではスキップ。
index.html は http://sekanews.test/ として配り、news_data.json と地図タイルは差し替える。"""
import json
import os
from datetime import datetime, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sync_api = pytest.importorskip("playwright.sync_api")
ARGS = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]

CITIES = [("Tokyo, Japan", "日本", 35.7, 139.7), ("Guayaquil, Ecuador", "エクアドル", -2.2, -79.9), ("Nairobi, Kenya", "ケニア", -1.3, 36.8),
          ("Seoul, South Korea", "韓国", 37.6, 127.0),
    ("Oslo, Norway", "ノルウェー", 59.9, 10.7), ("Lima, Peru", "ペルー", -12.0, -77.0), ("Sydney, Australia", "オーストラリア", -33.9, 151.2),
          ("Delhi, India", "インド", 28.6, 77.2), ("Toronto, Canada", "カナダ", 43.7, -79.4)]


def sample_payload(events=6):
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    items = []
    for i in range(27):
        place, country, lat, lng = CITIES[i % len(CITIES)]
        items.append({"id": i + 1, "title": f"{country}の街で起きた少し長めの見出しのニュース その{i}", "originalTitle": f"story {i}",
                      "url": f"https://news.example/{i}", "location": {"lat": lat, "lng": lng, "name": place}, "country": country,
                      "region": "中南米", "category": "暮らし", "score": 3, "sourceName": "example.com",
                      "aiSummary": "一番大事なことを書いた1文目。続きの説明。" * 4, "aiSummaryIsHeadlineOnly": False,
                      "publishedAt": now, "firstSeenAt": now, "imageUrl": None})
    evs = [{"id": f"evt-{i}", "eventKey": f"event {i}", "title": f"世界の多くの国が伝えている出来事の見出し {i}", "summary": "要点。",
            "summaryIsHeadlineOnly": False, "location": {"lat": 20 + i, "lng": 30 + i * 9, "name": "Cairo, Egypt"},
            "countriesCount": 13 - i, "sourcesCount": 20, "countries": ["日本", "ケニア"], "rising": i == 0, "articles": []}
           for i in range(events)]
    return json.dumps({"generated_at": now, "items": items, "events": evs}, ensure_ascii=False)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(args=ARGS)
        except Exception as e:  # ブラウザ未インストール
            pytest.skip(f"Chromiumを起動できません: {e}")
        yield b
        b.close()


@pytest.fixture
def open_page(browser):
    contexts = []

    def _open(width=390, height=844, mobile=True, payload=None):
        ctx = browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile,
                                  reduced_motion="reduce")
        contexts.append(ctx)
        ctx.add_init_script("try{localStorage.setItem('sekanews_seen','1')}catch(e){}")
        pg = ctx.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        data = payload or sample_payload()
        html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
        pg.route("http://sekanews.test/index.html", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html))
        pg.route("**/news_data.json*", lambda r: r.fulfill(status=200, content_type="application/json", body=data))
        pg.route("https://tiles.openfreemap.org/**", lambda r: r.fulfill(
            status=200, content_type="application/x-protobuf", body=b"", headers={"Access-Control-Allow-Origin": "*"}))
        pg.route("https://tiles.openfreemap.org/planet", lambda r: r.fulfill(
            status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"},
            body=json.dumps({"tilejson": "3.0.0", "tiles": ["https://tiles.openfreemap.org/stub/{z}/{x}/{y}.pbf"], "maxzoom": 14})))
        for host in ("googletagmanager.com", "fonts.googleapis.com"):
            pg.route(f"**/{host}/**", lambda r: r.abort())
        try:
            pg.goto("http://sekanews.test/index.html", timeout=30000)
            pg.wait_for_function("typeof maplibregl !== 'undefined' && mapReady && state.loaded", timeout=20000)
        except Exception as e:
            pytest.skip(f"CDN(MapLibre)に届かないためスキップ: {e}")
        pg.wait_for_timeout(500)
        pg.errors = errors
        return pg

    yield _open
    for ctx in contexts:
        ctx.close()


def rect(pg, sel):
    return pg.evaluate("""(s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect();
        const cs = getComputedStyle(e); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height,
        vis: cs.visibility !== 'hidden' && cs.display !== 'none' && r.height > 0}; }""", sel)


def overlap(a, b):
    return not (a["r"] <= b["l"] or b["r"] <= a["l"] or a["b"] <= b["t"] or b["b"] <= a["t"])


def small_targets(pg, scope="body"):
    """画面内に見えていて押せる部品のうち、44pxに満たないもの(文章中のリンクと地図の出典は除く)。"""
    return pg.evaluate("""(scope) => [...document.querySelector(scope).querySelectorAll('button, a.btn, input')].filter(e => {
        if (e.closest('#credit') || e.closest('[inert]')) return false;
        const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
        if (!r.width || cs.visibility === 'hidden' || r.bottom <= 0 || r.top >= innerHeight || r.right <= 0 || r.left >= innerWidth) return false;
        const hit = document.elementFromPoint(Math.min(innerWidth - 1, Math.max(0, r.left + r.width / 2)), Math.min(innerHeight - 1, Math.max(0, r.top + r.height / 2)));
        if (!hit || !(e === hit || e.contains(hit))) return false;
        return r.height < 43.5 || r.width < 43.5;
    }).map(e => (e.id || e.className || e.textContent).toString().slice(0, 40) + ' ' + Math.round(e.getBoundingClientRect().width) + 'x' + Math.round(e.getBoundingClientRect().height))""", scope)


def check_home(pg, width, height):
    """最初の画面: 上に地球儀、下に一覧。開いた瞬間に1本目が読める。"""
    top, sheet, credit, reticle, expand = (rect(pg, s) for s in ("#top", "#feed-sheet", "#credit", "#reticle", "#expand-btn"))
    nxt, lead = rect(pg, "#feed-next"), rect(pg, "#list .lead, #list .row")
    assert pg.evaluate("state.view") == "split"
    assert height * 0.3 <= sheet["t"] <= height * 0.42, "地球儀は上の3分の1ほど"
    assert nxt["vis"] and nxt["b"] <= height and lead["t"] < height - 80
    assert credit["vis"] and credit["b"] <= sheet["t"] + 0.5
    assert reticle["t"] >= top["b"] - 0.5 and reticle["b"] <= sheet["t"]
    assert not overlap(expand, top) and not overlap(expand, reticle)
    assert not rect(pg, "#events")["vis"], "一覧と一緒のときは、出来事は一覧の中に出す"
    assert pg.evaluate("document.documentElement.scrollWidth") <= width


def touch(pg, x0, y0, x1, y1, steps=8):
    cdp = pg.context.new_cdp_session(pg)
    send = lambda t, pts: cdp.send("Input.dispatchTouchEvent", {"type": t, "touchPoints": pts})
    send("touchStart", [{"x": x0, "y": y0, "id": 0}])
    for i in range(1, steps + 1):
        send("touchMove", [{"x": x0 + (x1 - x0) * i / steps, "y": y0 + (y1 - y0) * i / steps, "id": 0}])
        pg.wait_for_timeout(16)
    pg.wait_for_timeout(120)
    send("touchEnd", [])
    pg.wait_for_timeout(700)


def to_feed(pg):
    pg.evaluate("feedEl.scrollTop = feedThreshold()")
    pg.wait_for_timeout(400)


@pytest.mark.parametrize("width,height", [(390, 844), (320, 568), (430, 932)])
def test_mobile_home_nothing_overlaps(open_page, width, height):
    pg = open_page(width, height)
    check_home(pg, width, height)
    assert small_targets(pg) == []
    assert not pg.errors


def test_scrolling_the_feed_covers_the_globe_and_the_button_brings_it_back(open_page):
    pg = open_page(payload=sample_payload(events=0))
    touch(pg, 200, 700, 200, 250)
    pg.wait_for_timeout(600)
    assert pg.evaluate("state.view") == "feed"
    to_feed(pg)
    assert rect(pg, "#feed-head")["t"] <= 1
    rows = pg.evaluate("""[...document.querySelectorAll('#list .lead, #list .row')]
        .filter(e => { const r = e.getBoundingClientRect(); return r.top < innerHeight - 20; }).length""")
    assert rows >= 5
    assert small_targets(pg) == []
    pg.click("#globe-btn")
    pg.wait_for_timeout(900)
    assert pg.evaluate("[state.view, feedEl.scrollTop]") == ["split", 0]


def test_globe_can_be_made_large_and_back(open_page):
    pg = open_page()
    pg.click("#expand-btn")
    pg.wait_for_timeout(700)
    assert pg.evaluate("state.view") == "globe"
    sheet, reticle, credit = rect(pg, "#sheet"), rect(pg, "#reticle"), rect(pg, "#credit")
    assert sheet["vis"] and sheet["b"] >= 843 and reticle["b"] <= sheet["t"] and credit["b"] <= sheet["t"] + 0.5
    assert rect(pg, "#card .c-story")["b"] <= 844 and rect(pg, "#next-btn")["b"] <= 844.5
    assert small_targets(pg) == []
    touch(pg, 200, 740, 200, 600)
    assert pg.evaluate("state.view") == "split"
    touch(pg, 200, 420, 200, 620)      # 一覧の先頭から下へ引いても大きくなる
    assert pg.evaluate("state.view") == "globe"


def test_next_city_button_moves_the_map_and_the_feed(open_page):
    pg = open_page()
    seen = []
    for _ in range(4):
        seen.append(pg.inner_text("#feed-title h2"))
        pg.click("#feed-next")
        pg.wait_for_timeout(200)
        assert pg.evaluate("Math.abs(map.getCenter().lat - selectedCity().lat)") < 0.5, "選んだ街が照準に来る"
    assert len(set(seen)) == 4
    pg.click("#feed-prev")
    pg.wait_for_timeout(200)
    assert pg.inner_text("#feed-title h2") == seen[-1]


def test_tapping_a_dot_selects_that_city(open_page):
    pg = open_page()
    target = pg.evaluate("""() => { const c = state.cities.slice(1).find(c => { const p = map.project([c.lng, c.lat]);
        const el = document.elementFromPoint(p.x, p.y); return el && el.tagName === 'CANVAS' && distanceDeg(map.getCenter(), c) < 60; });
        if (!c) return null; const p = map.project([c.lng, c.lat]); return {key: c.key, x: p.x, y: p.y}; }""")
    if not target:
        pytest.skip("表側に2つ目の街が無い")
    pg.mouse.click(target["x"], target["y"])
    pg.wait_for_timeout(500)
    assert pg.evaluate("state.cityKey") == target["key"]


def test_detail_swipes_through_the_list_and_back_closes_in_one_step(open_page):
    pg = open_page()
    to_feed(pg)
    pg.evaluate("feedEl.scrollTop = feedThreshold() + 200")
    pg.wait_for_timeout(300)
    top = pg.evaluate("feedEl.scrollTop")
    pg.locator("#list .row").nth(3).click()
    pg.wait_for_timeout(500)
    start = pg.evaluate("detail.index")
    assert small_targets(pg, "#detail") == []
    for i in range(1, 4):
        touch(pg, 320, 500, 60, 505)
        assert pg.evaluate("detail.index") == start + i
        assert pg.evaluate("location.hash") == "#news=" + pg.evaluate("detail.order[detail.index]")
    touch(pg, 80, 500, 320, 505)
    assert pg.evaluate("detail.index") == start + 2
    touch(pg, 8, 500, 300, 500)        # 画面の端から始めた動きは、ブラウザの「戻る」に任せる
    assert pg.evaluate("!detail || detail.index === %d" % (start + 2))
    if pg.evaluate("!!detail"):
        assert pg.evaluate("document.querySelectorAll('#detail-stage > *').length") == 1
        pg.go_back()
        pg.wait_for_timeout(500)
    assert pg.evaluate("[!!detail, location.hash]") == [False, ""]
    assert pg.evaluate("feedEl.scrollTop") == top, "閉じたら同じ場所に戻る"


def test_releasing_over_empty_sea_offers_the_nearest_city(open_page):
    pg = open_page()
    pg.evaluate("map.jumpTo({center: [-35, -35]}); userMoved = true; pickAtReticle()")
    pg.wait_for_timeout(400)
    text = pg.inner_text("#list .near-note")
    assert "いちばん近い街" in text and "km" in text
    pg.click("#list .near-note")
    pg.wait_for_timeout(300)
    assert pg.evaluate("!!selectedCity()")


@pytest.mark.parametrize("opener,panel", [("#search-btn", "#search"), ("#filter-btn", "#filter"), ("#menu-btn", "#menu")])
def test_panels_open_and_close_with_escape(open_page, opener, panel):
    pg = open_page()
    pg.click(opener)
    pg.wait_for_timeout(400)
    assert pg.evaluate(f"document.querySelector('{panel}').classList.contains('on')")
    r = rect(pg, panel)
    assert r["vis"] and r["l"] >= -0.5 and r["r"] <= 390.5 and r["b"] <= 844.5
    assert small_targets(pg, panel) == []
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(400)
    assert not pg.evaluate(f"document.querySelector('{panel}').classList.contains('on')")


def test_events_appear_in_the_feed_and_zero_events_hides_them(open_page):
    pg = open_page()
    assert pg.evaluate("document.querySelectorAll('#feed-events-list .ev-chip').length") == 6
    assert rect(pg, "#feed-events")["vis"]
    pg.click("#expand-btn")
    pg.wait_for_timeout(700)
    assert rect(pg, "#events")["vis"] and rect(pg, "#events")["b"] < 844 * 0.25
    quiet = open_page(payload=sample_payload(events=0))
    assert not rect(quiet, "#feed-events")["vis"]


@pytest.mark.parametrize("width,height,mobile", [(390, 844, True), (320, 568, True), (1440, 900, False)])
def test_zoomed_all_the_way_out_the_globe_stays_big_and_names_stay_inside(open_page, width, height, mobile):
    pg = open_page(width, height, mobile=mobile)
    for center in ([-35, -30], [138, 60], [20, 0]):
        pg.evaluate("(c) => map.jumpTo({center: c, zoom: 0})", center)
        pg.wait_for_timeout(600)
        g = pg.evaluate("(() => { const g = visibleGlobe(); return {x: g.x, y: g.y, r: g.r, h: document.getElementById('map').clientHeight}; })()")
        want = width * 0.96 if mobile else g["h"] * 0.78
        assert g["r"] * 2 >= want, "いちばん引いても地球は大きいまま"
        outside = pg.evaluate("""() => { const g = visibleGlobe();
            return map.queryRenderedFeatures({layers: ['cityname']}).filter(f => f.state.in).filter(f => {
                const p = map.project(f.geometry.coordinates); return Math.hypot(p.x - g.x, p.y - g.y) > g.r; }).map(f => f.properties.name); }""")
        assert outside == []


@pytest.mark.parametrize("width,height,mobile", [(1440, 900, False), (1024, 700, False), (844, 390, True)])
def test_wide_screens_use_a_side_panel(open_page, width, height, mobile):
    pg = open_page(width, height, mobile=mobile)
    panel, reticle, events = rect(pg, "#feed"), rect(pg, "#reticle"), rect(pg, "#events")
    assert panel["l"] <= 0.5 and panel["w"] <= 441 and panel["b"] >= height - 0.5
    assert panel["t"] >= rect(pg, "#logo")["b"] - 0.5
    assert reticle["l"] > panel["r"]
    assert not events["vis"] or events["l"] >= panel["r"] - 0.5
    assert rect(pg, "#feed-next")["b"] <= height and not rect(pg, "#sheet")["vis"]
    assert small_targets(pg, "#feed") == []
    assert pg.evaluate("document.documentElement.scrollWidth") <= width
    assert not pg.errors


def test_card_buttons_are_disabled_until_the_first_city_is_ready(browser):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    try:
        pg = ctx.new_page()
        html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
        held = []                                                 # ニュースの応答を止めて、読み込み中のままにする
        pg.route("http://sekanews.test/index.html", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html))
        pg.route("**/news_data.json*", lambda r: held.append(r))
        for host in ("googletagmanager.com", "fonts.googleapis.com", "tiles.openfreemap.org"):
            pg.route(f"**/{host}/**", lambda r: r.abort())
        pg.goto("http://sekanews.test/index.html", wait_until="domcontentloaded", timeout=30000)
        pg.wait_for_timeout(1000)
        for sel in ("#feed-prev", "#feed-next", "#next-btn"):
            assert pg.is_disabled(sel), sel
        if not held:
            pytest.skip("CDN(MapLibre)に届かないためスキップ")
        held[0].fulfill(status=200, content_type="application/json", body=sample_payload())
        for sel in ("#feed-prev", "#feed-next"):
            pg.wait_for_selector(f"{sel}:not([disabled])", timeout=20000)
    finally:
        ctx.close()
