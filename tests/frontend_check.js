// -*- coding: utf-8 -*-
// index.html のインラインJSを、最小限のDOM/Leafletの代用品の中で実行して、
// news_data.json(サンプル)から大事件の帯・円・詳細パネルが論理的に組み立つことを確かめる。
// ブラウザ・jsdomなしで動く(node標準のvmだけ)。実行: node tests/frontend_check.js
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const mainScript = scripts[scripts.length - 1];
const sample = JSON.parse(fs.readFileSync(path.join(root, 'news_data.json'), 'utf8'));

function makeEl(id) {
  const classes = new Set();
  const el = {
    id, innerHTML: '', textContent: '', style: { setProperty() {} }, value: '', _attrs: {},
    classList: {
      add: (...c) => c.forEach(x => classes.add(x)),
      remove: (...c) => c.forEach(x => classes.delete(x)),
      toggle: (c, f) => { const on = f === undefined ? !classes.has(c) : !!f; on ? classes.add(c) : classes.delete(c); return on; },
      contains: c => classes.has(c),
    },
    setAttribute(k, v) { this._attrs[k] = v; },
    addEventListener() {}, appendChild() {}, remove() {}, focus() {},
    querySelector() { return makeEl('q'); }, querySelectorAll() { return []; }, closest() { return null; },
    getBoundingClientRect() { return { top: 0, left: 0, width: 0, height: 0 }; },
  };
  return el;
}

function makeContext(payload) {
  const els = {};
  const getEl = id => (els[id] = els[id] || makeEl(id));
  const rec = { eventMarkers: [], pinMarkers: [], flyTo: [], panes: [], clusterAdds: 0 };

  const L = {
    map() {
      const m = {
        setView() { return m; }, on() {}, getBounds: () => ({ contains: () => true }), getZoom: () => 3,
        flyTo: (...a) => rec.flyTo.push(a), removeLayer() {}, addLayer() {}, invalidateSize() {},
        createPane: n => rec.panes.push(n), getPane: () => ({ style: {} }),
        latLngToContainerPoint: () => ({ x: 0, y: 0 }), fitBounds() {},
      };
      return m;
    },
    control: { zoom: () => ({ addTo() {} }) },
    tileLayer: () => ({ addTo() {} }),
    markerClusterGroup: () => ({ on() {}, addLayers(ms) { rec.clusterAdds += ms.length; } }),
    circleMarker(latlng, opts) {
      const mk = { latlng, options: opts, on() {}, bindTooltip(h) { mk.tooltip = h; } };
      rec.pinMarkers.push(mk); return mk;
    },
    divIcon: o => o,
    marker(latlng, opts) {
      const mk = { latlng, options: opts, handlers: {}, on(ev, fn) { mk.handlers[ev] = fn; }, bindTooltip(h) { mk.tooltip = h; }, getElement: () => makeEl('m') };
      rec.eventMarkers.push(mk); return mk;
    },
    layerGroup() { const g = { layers: [], addLayer(l) { g.layers.push(l); }, addTo() { return g; } }; return g; },
  };

  const store = {};
  const ctx = {
    L, console, URL, encodeURIComponent, decodeURIComponent, Date, Math, JSON, Set, Map, Array, Object, String, Number, Promise, isFinite, parseInt,
    document: {
      getElementById: getEl, querySelector: () => null, querySelectorAll: () => [],
      createElement: () => makeEl('c'), addEventListener() {},
      documentElement: makeEl('html'), body: makeEl('body'), activeElement: null,
    },
    localStorage: { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } },
    location: { origin: 'https://sekanews.test', pathname: '/', hash: '', href: 'https://sekanews.test/' },
    navigator: { clipboard: { writeText: () => Promise.resolve() } },
    fetch: async () => ({ ok: true, json: async () => payload }),
    setTimeout: fn => { fn(); return 0; }, setInterval: () => 0,
    requestAnimationFrame: fn => { fn(0); return 0; }, performance: { now: () => 0 },
    gtag() {}, tailwind: {},
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  return { ctx, els, getEl, rec };
}

async function load(payload) {
  const h = makeContext(payload);
  vm.runInContext(mainScript, h.ctx);
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));
  h.ev = expr => vm.runInContext(expr, h.ctx);
  return h;
}

const tests = [];
const test = (name, fn) => tests.push([name, fn]);

test('サンプルJSON: 帯は国数の多い順、円は eventPane に国数ぶんの大きさで描かれる', async () => {
  const h = await load(sample);
  assert.strictEqual(h.ev('eventsData.length'), 2);
  const banner = h.getEl('event-banner');
  assert.ok(banner.classList.contains('event-banner-on'));
  const list = h.getEl('event-banner-list').innerHTML;
  const chips = list.split('class="event-chip"').length - 1;
  assert.strictEqual(chips, 2);
  assert.ok(list.indexOf('13カ国') < list.indexOf('9カ国'), '国数の多い順');
  assert.ok(list.includes('急上昇'));
  assert.deepStrictEqual(h.rec.panes, ['eventPane']);
  assert.strictEqual(h.rec.eventMarkers.length, 2);
  const sizes = h.rec.eventMarkers.map(m => m.options.icon.iconSize[0]);
  assert.ok(sizes[0] > sizes[1], '13カ国(特大)の円のほうが9カ国より大きい: ' + sizes);
  sizes.forEach(s => assert.ok(s >= 56 && s <= 132, 'スマホで画面を覆わない大きさ: ' + s));
  assert.ok(h.rec.eventMarkers[0].options.icon.html.includes('event-major'));
  assert.ok(!h.rec.eventMarkers[1].options.icon.html.includes('event-major'));
  assert.strictEqual(h.rec.eventMarkers[0].options.pane, 'eventPane');
  assert.strictEqual(h.rec.pinMarkers.length, sample.items.length);
});

test('帯をタップ: その場所へ移動して詳細(国数・媒体数・国の一覧・関連記事)を開く', async () => {
  const h = await load(sample);
  const order = Array.from(h.ev('eventsData.map(e => e.countriesCount)'));
  const i = order.indexOf(13);
  h.ev(`goToEvent(${i})`);
  assert.strictEqual(h.rec.flyTo.length, 1);
  assert.deepStrictEqual(Array.from(h.rec.flyTo[0][0]), [26.57, 56.25]);
  const side = h.getEl('sidebar-content').innerHTML;
  assert.ok(side.includes('13カ国・41媒体が報道'));
  assert.ok(side.includes('特大'));
  assert.ok(side.includes('報じている国') && side.includes('関連記事'));
  assert.ok(side.includes('Reuters') && side.includes('アメリカ'), '関連記事に媒体名と国');
  assert.ok(side.includes('href="https://example.com/events/hormuz-1"') && side.includes('rel="noopener noreferrer"'));
  assert.ok(side.includes('>  要約') || side.includes('要約\n') || /<\/i> 要約\s*<\/h3>/.test(side), '本文ベースは「要約」');
  assert.ok(!side.includes('見出しからの推測</h3>'));
  // 見出しだけの大事件は「見出しからの推測」
  const j = order.indexOf(9);
  h.ev(`openEvent(${j}, false)`);
  assert.ok(/見出しからの推測\s*<\/h3>/.test(h.getEl('sidebar-content').innerHTML));
  assert.strictEqual(h.rec.flyTo.length, 1, 'fly=falseなら移動しない');
});

test('ピンの詳細: 本文ベースは「要約」、見出しのみは「見出しからの推測」。AI表記・急上昇は出さない', async () => {
  const h = await load(sample);
  const bodyBased = sample.items.find(x => x.aiSummaryIsHeadlineOnly === false);
  const headlineOnly = sample.items.find(x => x.aiSummaryIsHeadlineOnly === true);
  h.ev(`openSidebar(newsData.find(n => n.id === ${bodyBased.id}))`);
  let side = h.getEl('sidebar-content').innerHTML;
  assert.ok(/<\/i> 要約\s*<\/h3>/.test(side) && side.includes('本文をもとに'));
  assert.ok(!side.includes('AI要約') && !side.includes('急上昇'));
  h.ev(`openSidebar(newsData.find(n => n.id === ${headlineOnly.id}))`);
  side = h.getEl('sidebar-content').innerHTML;
  assert.ok(/見出しからの推測\s*<\/h3>/.test(side));
  assert.ok(!/AIが/.test(html.replace(/\/\/.*$/gm, '')), '画面の文言に「AIが〜」を使わない');
});

test('要約が無いとき: 日本語タイトルなら「タイトルの和訳」、原文(英語など)のままなら「原文の見出し」', async () => {
  const p = JSON.parse(JSON.stringify(sample));
  const base = p.events[0];
  p.events = [
    { ...base, id: 'evt-ja', title: 'タンカーが拿捕された', summary: '' },
    { ...base, id: 'evt-en', title: "What Eisenkot's Government Must Do", summary: '' },
  ];
  const nopin = p.items[0];
  p.items = [
    { ...nopin, id: 9001, title: '橋が開通', aiSummary: '' },
    { ...nopin, id: 9002, title: 'Alcalde inaugura puente nuevo', aiSummary: '' },
  ];
  const h = await load(p);
  const labelOf = () => h.getEl('sidebar-content').innerHTML;
  h.ev('openEvent(eventsData.findIndex(e => e.id === "evt-ja"), false)');
  assert.ok(/タイトルの和訳\s*<\/h3>/.test(labelOf()));
  h.ev('openEvent(eventsData.findIndex(e => e.id === "evt-en"), false)');
  let side = labelOf();
  assert.ok(/原文の見出し\s*<\/h3>/.test(side) && !side.includes('タイトルの和訳') && side.includes('要約はまだありません'));
  h.ev('openSidebar(newsData.find(n => n.id === 9001))');
  assert.ok(/タイトルの和訳\s*<\/h3>/.test(labelOf()));
  h.ev('openSidebar(newsData.find(n => n.id === 9002))');
  side = labelOf();
  assert.ok(/原文の見出し\s*<\/h3>/.test(side) && !side.includes('タイトルの和訳'));
});

test('凡例は新ジャンル(11種)の決まった順。旧ジャンルや急上昇の表記は無い', async () => {
  const h = await load(sample);
  const legend = h.getEl('legend-container').innerHTML;
  const order = Array.from(h.ev('GENRE_ORDER'));
  assert.strictEqual(order.length, 11);
  const present = order.filter(g => legend.includes('</span>' + g));
  assert.ok(present.length >= 10);
  const idx = present.map(g => legend.indexOf('</span>' + g));
  assert.deepStrictEqual(idx, [...idx].sort((a, b) => a - b), 'GENRE_ORDER順');
  ['爆笑', 'コミカル', '驚き', '急上昇', 'SPIKE'].forEach(w => assert.ok(!legend.includes(w), w));
  assert.ok(!mainScript.includes('computeSpikyPlaces') && !mainScript.includes('SPIKE_THRESHOLD'));
});

test('大事件が0件(eventsなし/空)のときは帯を出さず、円も描かない', async () => {
  for (const events of [undefined, []]) {
    const p = { ...sample };
    if (events === undefined) delete p.events; else p.events = events;
    const h = await load(p);
    assert.ok(!h.getEl('event-banner').classList.contains('event-banner-on'));
    assert.strictEqual(h.rec.eventMarkers.length, 0);
    assert.strictEqual(h.getEl('event-banner-list').innerHTML, '');
  }
});

test('帯は最大5件。壊れた大事件(座標なし・id無し)は捨てる', async () => {
  const mk = (i, c) => ({ ...sample.events[0], id: 'evt-' + i, title: '出来事' + i, countriesCount: c, location: { lat: i, lng: i, name: 'p' + i } });
  const events = [8, 9, 10, 11, 12, 13, 14].map((c, i) => mk(i, c));
  events.push({ ...mk(99, 20), location: { lat: 'x', lng: 1 } }, { ...mk(98, 20), id: '' }, null, 'bad');
  const h = await load({ ...sample, events });
  assert.strictEqual(h.ev('eventsData.length'), 7);
  const list = h.getEl('event-banner-list').innerHTML;
  assert.strictEqual(list.split('class="event-chip"').length - 1, 5);
  assert.ok(list.includes('14カ国') && !list.includes('>8カ国') && !list.includes('>9カ国'));
  assert.strictEqual(h.rec.eventMarkers.length, 7, '円は全件');
});

test('XSS: タイトル・国名・媒体名はエスケープ、javascript: のURLはリンクにしない', async () => {
  const evil = '<img src=x onerror=alert(1)>';
  const ev = {
    ...sample.events[0], id: 'evt-x', title: evil, summary: evil, countries: [evil, '日本'],
    location: { lat: 1, lng: 2, name: evil },
    articles: [
      { title: evil, originalTitle: evil, url: 'javascript:alert(1)', sourceName: evil, country: evil },
      { title: 'ok', originalTitle: 'ok', url: 'https://ok.example/a?x=1&y=2', sourceName: evil, country: evil },
    ],
  };
  const item = { ...sample.items[0], title: evil, aiSummary: evil, location: { lat: 1, lng: 1, name: evil }, imageUrl: 'javascript:alert(1)' };
  const h = await load({ ...sample, items: [item, ...sample.items.slice(1)], events: [ev] });
  h.ev('goToEvent(0)');
  const outs = [h.getEl('event-banner-list').innerHTML, h.getEl('sidebar-content').innerHTML, h.getEl('portal-events').innerHTML,
                h.rec.eventMarkers[0].tooltip, h.rec.eventMarkers[0].options.icon.html];
  outs.forEach(o => { assert.ok(!o.includes('<img src=x'), '生のタグが出ている'); });
  const side = h.getEl('sidebar-content').innerHTML;
  assert.ok(!side.includes('javascript:'));
  assert.ok(side.includes('href="https://ok.example/a?x=1&amp;y=2"'));
  assert.ok(side.includes('&lt;img src=x onerror=alert(1)&gt;'));
  h.ev('openSidebar(newsData[0])');
  const pin = h.getEl('sidebar-content').innerHTML;
  assert.ok(!pin.includes('<img src=x') && !pin.includes('javascript:'));
});

test('#event=ID の固有リンクで大事件の詳細が開く / 総合画面に一覧が出る', async () => {
  const p = JSON.parse(JSON.stringify(sample));
  const h0 = makeContext(p);
  h0.ctx.location.hash = '#event=' + encodeURIComponent(sample.events[1].id);
  vm.runInContext(mainScript, h0.ctx);
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));
  assert.ok(h0.getEl('sidebar-content').innerHTML.includes('9カ国・27媒体が報道'));
  const portal = h0.getEl('portal-events').innerHTML;
  assert.ok(portal.includes('いま世界が見ている') && portal.includes('13カ国') && portal.includes('goToEvent('));
});

// pipeline.py が実際に書き出したJSON(環境変数 NEWS_DATA_JSON のパス)も、そのまま画面に載ることを確かめる
if (process.env.NEWS_DATA_JSON) {
  test('pipelineの出力JSONがそのまま画面に載る', async () => {
    const real = JSON.parse(fs.readFileSync(process.env.NEWS_DATA_JSON, 'utf8'));
    const h = await load(real);
    assert.strictEqual(h.ev('eventsData.length'), real.events.length);
    assert.strictEqual(h.rec.eventMarkers.length, real.events.length);
    assert.strictEqual(h.rec.pinMarkers.length, real.items.length);
    const chips = h.getEl('event-banner-list').innerHTML.split('class="event-chip"').length - 1;
    assert.strictEqual(chips, Math.min(5, real.events.length));
    if (real.events.length) { h.ev('goToEvent(0)'); assert.ok(/\d+カ国・\d+媒体が報道/.test(h.getEl('sidebar-content').innerHTML)); }
  });
}

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log('ok   - ' + name); }
    catch (e) { failed++; console.log('FAIL - ' + name + '\n       ' + (e && e.stack || e)); }
  }
  console.log(`\n${tests.length - failed}/${tests.length} passed`);
  process.exit(failed ? 1 : 0);
})();
