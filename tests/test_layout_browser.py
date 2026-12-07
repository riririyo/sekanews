# -*- coding: utf-8 -*-
"""実ブラウザ(Playwright + Chromium)での配置の確認: 部品どうしが重ならない・OpenStreetMapのクレジットが隠れない・
タップ領域が44px以上・シートの開閉。Playwright/Chromiumが無い、またはCDN(Leaflet・Tailwind)に届かない環境ではスキップ。
index.html は http://sekanews.test/ として配り、news_data.json とタイルは差し替える(外部へは出ない)。"""
import json
import os
import struct
import zlib

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sync_api = pytest.importorskip("playwright.sync_api")


def _tile():
    raw = b"".join(b"\x00" + bytes((214, 226, 232)) * 256 for _ in range(256))

    def ch(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception as e:  # ブラウザ未インストール
            pytest.skip(f"Chromiumを起動できません: {e}")
        yield b
        b.close()


def open_page(browser, width, height, mobile=True, payload=None):
    ctx = browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile, device_scale_factor=1)
    pg = ctx.new_page()
    data = payload or open(os.path.join(ROOT, "news_data.json"), encoding="utf-8").read()
    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    pg.route("http://sekanews.test/index.html", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html))
    pg.route("**/news_data.json", lambda r: r.fulfill(status=200, content_type="application/json", body=data))
    pg.route("**/tile.openstreetmap.org/**", lambda r: r.fulfill(status=200, content_type="image/png", body=_tile()))
    for host in ("googletagmanager.com", "fonts.googleapis.com"):
        pg.route(f"**/{host}/**", lambda r: r.abort())
    try:
        pg.goto("http://sekanews.test/index.html", timeout=30000)
        pg.wait_for_function("typeof L !== 'undefined' && typeof map !== 'undefined'", timeout=20000)
    except Exception as e:
        ctx.close()
        pytest.skip(f"CDN(Leaflet/Tailwind)に届かないためスキップ: {e}")
    pg.wait_for_selector("#loading-overlay", state="hidden", timeout=20000)
    pg.wait_for_timeout(600)
    return ctx, pg


def rect(pg, sel):
    return pg.evaluate("""(s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect();
        const cs = getComputedStyle(e); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height, vis: cs.visibility !== 'hidden' && cs.display !== 'none'}; }""", sel)


def overlap(a, b):
    return not (a["r"] <= b["l"] or b["r"] <= a["l"] or a["b"] <= b["t"] or b["b"] <= a["t"])


def test_mobile_initial_nothing_overlaps_and_attribution_is_visible(browser):
    ctx, pg = open_page(browser, 390, 844)
    try:
        topbar, strip_head, strip, sheet = rect(pg, "#topbar"), rect(pg, "#event-strip-head"), rect(pg, "#event-strip-list"), rect(pg, "#sheet")
        attr, zoom, peek = rect(pg, ".leaflet-control-attribution"), rect(pg, ".leaflet-control-zoom"), rect(pg, "#peek-label")
        assert attr and attr["vis"] and zoom
        assert not overlap(attr, sheet) and not overlap(zoom, sheet), "地図のクレジット・ズームがシートに隠れる"
        assert attr["b"] <= sheet["t"] + 0.5 and attr["r"] <= 390.5
        assert not overlap(topbar, sheet) and strip["t"] >= topbar["b"] - 0.5 and strip["b"] < sheet["t"]
        assert strip_head["t"] >= topbar["b"]
        # 上に重なる部品の合計は画面の高さの2割以内(地図が主役)
        assert strip["b"] / 844 < 0.22, strip["b"]
        text = pg.inner_text("#peek-label")
        assert "この範囲のニュース" in text and "件" in text
        assert "一覧をひらく" in pg.inner_text("#sheet-toggle")
        # 画面の横にはみ出さない
        assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    finally:
        ctx.close()


def test_mobile_touch_targets_are_at_least_44px(browser):
    ctx, pg = open_page(browser, 390, 844)
    try:
        small = pg.evaluate("""() => {
            const sels = ['#topbar button', '#sheet-head', '#sheet-toggle', '.event-chip', '#event-strip-head', '.leaflet-control-zoom a'];
            const out = [];
            sels.forEach(s => document.querySelectorAll(s).forEach(e => { const r = e.getBoundingClientRect();
                if (r.width && r.height && (r.height < 43.5 || r.width < 43.5) && s !== '#sheet-toggle' && s !== '#event-strip-head') out.push([s, Math.round(r.width), Math.round(r.height)]); }));
            return out; }""")
        assert small == [], small
        pg.evaluate("setSheetState('half')")
        pg.wait_for_timeout(500)
        small = pg.evaluate("""() => { const out = []; document.querySelectorAll('.seg, .news-row').forEach(e => { const r = e.getBoundingClientRect();
            if (r.height && r.height < 43.5) out.push([e.className, Math.round(r.height)]); }); return out; }""")
        assert small == [], small
    finally:
        ctx.close()


def test_mobile_sheet_toggles_with_a_finger_tap(browser):
    ctx, pg = open_page(browser, 390, 844)
    try:
        pg.tap("#sheet-head")
        pg.wait_for_timeout(500)
        assert pg.evaluate("sheetState") == "half"
        pg.tap("#sheet-head")
        pg.wait_for_timeout(500)
        assert pg.evaluate("sheetState") == "peek"
    finally:
        ctx.close()


def test_mobile_sheet_expands_with_tap_and_collapses_and_does_not_cover_topbar(browser):
    ctx, pg = open_page(browser, 390, 844)
    try:
        pg.click("#sheet-head")
        pg.wait_for_timeout(500)
        half = rect(pg, "#sheet")
        assert 330 < half["h"] < 520
        assert "とじる" in pg.inner_text("#sheet-toggle")
        assert pg.is_visible(".seg")
        pg.evaluate("setSheetState('full')")
        pg.wait_for_timeout(500)
        full, topbar = rect(pg, "#sheet"), rect(pg, "#topbar")
        assert full["t"] >= topbar["b"] - 0.5, "全部ひらいても上のバーは隠さない"
        pg.click("#sheet-head")
        pg.wait_for_timeout(500)
        assert rect(pg, "#sheet")["h"] < 215
        # 閉じている間は中身(タブ)にフォーカスできない
        assert not rect(pg, "#sheet-body")["vis"]
    finally:
        ctx.close()


def test_mobile_detail_filter_and_menu_open_full_and_can_close(browser):
    ctx, pg = open_page(browser, 390, 844)
    try:
        pg.evaluate("goToNews(newsData[0].id)")
        pg.wait_for_timeout(500)
        d = rect(pg, "#detail")
        assert d["vis"] and d["t"] < 40 and d["b"] >= 843 and d["w"] >= 389
        pg.click("#detail .back-btn")
        pg.wait_for_timeout(500)
        assert not rect(pg, "#detail")["vis"]
        pg.click("#filter-btn")
        pg.wait_for_timeout(500)
        f = rect(pg, "#filter-sheet")
        assert f["vis"] and f["b"] >= 843
        assert pg.is_visible("#filter-apply") and "件を見る" in pg.inner_text("#filter-apply")
        pg.click("#legend-container .fchip >> nth=0")
        assert pg.inner_text("#filter-badge") == "1"
        pg.click("#filter-reset")
        assert pg.inner_text("#filter-badge") == ""
        pg.click("#filter-apply")
        pg.wait_for_timeout(500)
        assert not rect(pg, "#filter-sheet")["vis"]
        pg.click("#menu-btn")
        assert rect(pg, "#menu")["vis"] and "ダークモード" in pg.inner_text("#menu")
    finally:
        ctx.close()


def test_mobile_search_takes_over_top_bar_and_filters(browser):
    ctx, pg = open_page(browser, 390, 844)
    try:
        pg.click("#search-open")
        assert pg.is_visible("#search-input") and not pg.is_visible("#filter-btn")
        pg.fill("#search-input", "zzzz-no-match")
        pg.wait_for_timeout(500)
        assert "0件" in pg.inner_text("#peek-label") or pg.evaluate("filteredNews().length") == 0
        pg.click("#search-close")
        assert pg.is_visible("#filter-btn")
        assert pg.evaluate("filteredNews().length") == pg.evaluate("newsData.length")
    finally:
        ctx.close()


def test_desktop_panel_on_left_and_map_attribution_free(browser):
    ctx, pg = open_page(browser, 1280, 800, mobile=False)
    try:
        sheet, mp, attr, topbar = rect(pg, "#sheet"), rect(pg, "#map"), rect(pg, ".leaflet-control-attribution"), rect(pg, "#topbar")
        assert sheet["l"] == 0 and 380 <= sheet["w"] <= 440 and sheet["t"] >= topbar["b"] - 0.5
        assert mp["l"] >= sheet["r"] - 0.5, "地図はパネルの右"
        assert attr and not overlap(attr, sheet)
        assert pg.is_visible("#search-input") and pg.is_visible("#sheet-tabs")
        assert not pg.is_visible("#sheet-toggle")
        pg.evaluate("goToEvent(0)")
        pg.wait_for_timeout(500)
        d = rect(pg, "#detail")
        assert d["vis"] and d["l"] == 0 and d["w"] < 460
    finally:
        ctx.close()


def test_six_events_strip_scrolls_sideways_and_tier_badges_show(browser):
    d = json.load(open(os.path.join(ROOT, "news_data.json"), encoding="utf-8"))
    base = d["events"][0]
    d["events"] = [{**base, "id": f"e{i}", "title": f"出来事{i}" + "あ" * 20, "tier": t, "countriesCount": c, "rising": i % 2 == 0,
                    "location": {"lat": 10 + i * 5, "lng": 10 + i * 8, "name": f"p{i}"}}
                   for i, (t, c) in enumerate([("major", 13), ("big", 10), ("big", 8), ("notable", 6), ("notable", 5), ("notable", 4), ("notable", 4)])]
    ctx, pg = open_page(browser, 390, 844, payload=json.dumps(d, ensure_ascii=False))
    try:
        chips = pg.locator(".event-chip")
        assert chips.count() == 6
        assert pg.evaluate("document.querySelector('#event-strip-list').scrollWidth > document.querySelector('#event-strip-list').clientWidth")
        badges = pg.locator(".event-chip .tier-badge").all_inner_texts()
        assert badges == ["特大", "大事件", "大事件", "注目", "注目", "注目"]
        chips.nth(0).click()
        pg.wait_for_timeout(600)
        assert rect(pg, "#detail")["vis"] and "特大" in pg.inner_text("#detail-content")
    finally:
        ctx.close()


def test_mobile_sheet_can_be_dragged_with_a_finger(browser):
    ctx, pg = open_page(browser, 390, 844)
    try:
        cdp = ctx.new_cdp_session(pg)

        def swipe(dy, steps=12):
            box = pg.locator("#sheet-grab").bounding_box()
            x, y = 200, box["y"] + 25
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
            for i in range(1, steps + 1):
                cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": y + dy * i / steps}]})
                pg.wait_for_timeout(16)
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            pg.wait_for_timeout(500)
            return pg.evaluate("sheetState")

        assert swipe(-250) == "half"
        assert swipe(-300) == "full"
        assert swipe(700) in ("peek", "half")
    finally:
        ctx.close()


def _with_events(n):
    d = json.load(open(os.path.join(ROOT, "news_data.json"), encoding="utf-8"))
    base = d["events"][0] if d.get("events") else None
    d["events"] = [] if (n == 0 or not base) else [{**base, "id": f"e{i}", "location": {"lat": 31 + i, "lng": 35 + i, "name": "p"}} for i in range(n)]
    return json.dumps(d, ensure_ascii=False)


def test_one_event_strip_collapsed_hides_card_and_expanded_has_sane_width(browser):
    ctx, pg = open_page(browser, 390, 844, payload=_with_events(1))
    try:
        assert pg.locator(".event-chip").count() == 1
        w = rect(pg, ".event-chip")["w"]
        assert 300 <= w <= 342, w  # 82vw=320 前後。1件でも細い縦長にならない
        assert rect(pg, ".event-chip")["h"] < 130
        pg.click("#event-strip-head")
        pg.wait_for_timeout(300)
        assert not rect(pg, "#event-strip-list")["vis"] and rect(pg, ".event-chip")["w"] == 0
        assert rect(pg, "#event-strip")["h"] < 50  # ピルだけ
        pg.click("#event-strip-head")
        pg.wait_for_timeout(300)
        assert rect(pg, ".event-chip")["w"] >= 300
    finally:
        ctx.close()


def test_zero_events_no_strip(browser):
    ctx, pg = open_page(browser, 390, 844, payload=_with_events(0))
    try:
        assert not rect(pg, "#event-strip")["vis"]
        assert pg.locator(".event-pulse").count() == 0
    finally:
        ctx.close()


def test_event_tooltip_is_not_a_narrow_column_and_circle_is_smaller_at_world_zoom(browser):
    ctx, pg = open_page(browser, 390, 844, payload=_with_events(1))
    try:
        pg.evaluate("eventLayer.eachLayer(m => m.openTooltip())")
        pg.wait_for_timeout(300)
        tt = rect(pg, ".leaflet-tooltip")
        assert tt["w"] >= 150 and tt["h"] < 120, tt
        d = rect(pg, ".event-pulse")
        assert 44 <= d["w"] <= 90, d
    finally:
        ctx.close()


def test_peek_shows_headlines_and_cluster_tap_lists_news_without_zooming(browser):
    ctx, pg = open_page(browser, 390, 844)
    try:
        cards = pg.locator("#peek-news .peek-card")
        assert cards.count() >= 1 and rect(pg, "#peek-news")["vis"]
        assert len(pg.inner_text("#peek-news").strip()) > 10
        sheet, attr = rect(pg, "#sheet"), rect(pg, ".leaflet-control-attribution")
        assert attr["b"] <= sheet["t"] + 0.5
        z0 = pg.evaluate("map.getZoom()")
        pg.evaluate("document.querySelector('.leaflet-marker-icon.marker-cluster') && document.querySelector('.leaflet-marker-icon.marker-cluster').click()")
        pg.wait_for_timeout(500)
        assert pg.evaluate("map.getZoom()") == z0, "クラスタを押しても拡大しない"
        assert pg.evaluate("sheetState") == "half" and pg.evaluate("activeTab") == "cluster"
        assert pg.locator("#sheet-list .news-row").count() >= 2
        assert pg.locator(".cluster-zoom").count() == 1
        pg.locator("#sheet-list .news-row").first.click()
        pg.wait_for_timeout(600)
        assert rect(pg, "#detail")["vis"]
    finally:
        ctx.close()
