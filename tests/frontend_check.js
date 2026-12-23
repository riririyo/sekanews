// -*- coding: utf-8 -*-
// index.html のインラインJSを、最小限のDOM/MapLibreの代用品の中で実行して、
// news_data.json(サンプル)から街カード・出来事・一覧・詳細・絞り込み・検索が論理的に組み立つことを確かめる。
// ブラウザ・jsdomなしで動く(node標準のvmだけ)。実行: node tests/frontend_check.js
// 見た目と指の操作は tests/test_layout_browser.py(Playwright)で確かめる。
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const mainScript = scripts[scripts.length - 1];
const css = (html.match(/<style>([\s\S]*?)<\/style>/) || [])[1] || '';
const sample = JSON.parse(fs.readFileSync(path.join(root, 'news_data.json'), 'utf8'));
const clone = x => JSON.parse(JSON.stringify(x));

function makeEl(id) {
  const classes = new Set();
  const listeners = {};
  const children = {};
  return {
    id, innerHTML: '', textContent: '', value: '', hidden: false, disabled: false, title: '', type: '', className: '',
    offsetHeight: 0, offsetTop: 0, offsetWidth: 0, offsetLeft: 0, clientWidth: 390, clientHeight: 844, scrollTop: 0,
    style: { setProperty() {}, cssText: '', transform: '' }, dataset: {}, _attrs: {}, listeners,
    classList: {
      add: (...c) => c.forEach(x => classes.add(x)),
      remove: (...c) => c.forEach(x => classes.delete(x)),
      toggle: (c, f) => { const on = f === undefined ? !classes.has(c) : !!f; on ? classes.add(c) : classes.delete(c); return on; },
      contains: c => classes.has(c),
    },
    setAttribute(k, v) { this._attrs[k] = String(v); },
    getAttribute(k) { return k in this._attrs ? this._attrs[k] : null; },
    addEventListener(t, fn) { (listeners[t] = listeners[t] || []).push(fn); },
    removeEventListener() {}, appendChild() {}, remove() {}, focus() {}, blur() {}, setPointerCapture() {}, childNodes: [],
    querySelector(s) { return (children[s] = children[s] || makeEl(s)); }, querySelectorAll() { return []; }, closest() { return null; },
    getBoundingClientRect() { return { top: 0, left: 0, width: 390, height: 844 }; },
  };
}

function fakeMapLibre(rec) {
  class Map {
    constructor(options) {
      rec.mapOptions = options;
      this.handlers = {}; this.center = { lng: options.center[0], lat: options.center[1] }; this.zoom = options.zoom;
      this.container = makeEl('canvas-container'); this.canvas = makeEl('canvas'); rec.map = this;
    }
    on(type, fn) { (this.handlers[type] = this.handlers[type] || []).push(fn); }
    once(type, fn) { this.on(type, fn); }
    fire(type, e = {}) { (this.handlers[type] || []).forEach(fn => fn(e)); }
    getCanvasContainer() { return this.container; }
    getCanvas() { return this.canvas; }
    addSource(id, src) { rec.sourceData = src.data; }
    addLayer(l) { rec.layers.push(l.id); }
    getLayer() { return null; }
    setPaintProperty() {}
    setFeatureState(t, s) { if (s.sel) rec.selected = t.id; }
    removeFeatureState() {}
    getSource() { return { setData: d => { rec.sourceData = d; } }; }
    getCenter() { return { ...this.center }; }
    getZoom() { return this.zoom; }
    project(p) { const lng = p.lng ?? p[0], lat = p.lat ?? p[1]; return { x: 195 + (lng - this.center.lng) * 4, y: 400 - (lat - this.center.lat) * 4 }; }
    jumpTo(o) { this.center = { lng: o.center[0], lat: o.center[1] }; if (o.zoom !== undefined) this.zoom = o.zoom; rec.jumps.push(o); }
    easeTo() {} setPadding() {} resize() {} zoomIn() {} zoomOut() {}
    setMinZoom(z) { rec.minZoom = z; }
    isMoving() { return false; }
    queryRenderedFeatures() { return rec.hitFeatures; }
  }
  class Marker {
    constructor(o) { this.el = o.element; }
    setLngLat(p) { this.lngLat = { lng: p[0], lat: p[1] }; return this; }
    getLngLat() { return this.lngLat; }
    getElement() { return this.el; }
    addTo() { rec.markers.push(this); return this; }
    remove() { rec.markers.splice(rec.markers.indexOf(this), 1); }
  }
  return { Map, Marker };
}

async function load(payload, opts = {}) {
  const els = {};
  const getEl = id => (els[id] = els[id] || makeEl(id));
  const rec = { markers: [], layers: [], jumps: [], hitFeatures: [], history: [], sourceData: null, selected: null, map: null, fetches: [] };
  const store = { sekanews_seen: '1', ...(opts.store || {}) };
  const location = { origin: 'https://sekanews.test', pathname: '/', search: '', hash: opts.hash || '', href: 'https://sekanews.test/', reload() {} };
  const setHash = url => { if (typeof url === 'string') location.hash = url.includes('#') ? url.slice(url.indexOf('#')) : ''; };
  let clock = 0;
  const ctx = {
    console, URL, Intl, encodeURIComponent, decodeURIComponent, Date, Math, JSON, Set, Map, Array, Object, String, Number, Promise, RegExp, isFinite, isNaN, parseInt,
    document: {
      getElementById: getEl, querySelector: () => null, querySelectorAll: () => [],
      createElement: () => makeEl('created'), addEventListener() {},
      documentElement: makeEl('html'), body: makeEl('body'), activeElement: null, hidden: false,
    },
    localStorage: { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } },
    location,
    history: {
      pushState: (s, t, url) => { rec.history.push(['push', url]); setHash(url); },
      replaceState: (s, t, url) => { rec.history.push(['replace', url]); setHash(url); },
      back: () => { rec.history.push(['back']); location.hash = ''; },
    },
    navigator: { clipboard: { writeText: () => Promise.resolve() } },
    fetch: async url => { rec.fetches.push(url); if (opts.failFetch) throw new Error('offline'); return { ok: true, json: async () => clone(payload) }; },
    setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0,
    requestAnimationFrame: fn => { clock += 100000; fn(clock); return 0; }, cancelAnimationFrame() {},
    addEventListener() {}, innerWidth: opts.desktop ? 1440 : 390, innerHeight: 844,
    matchMedia: q => ({ matches: !!opts.desktop && /min-width/.test(q), addEventListener() {} }),
    gtag() {},
  };
  ctx.window = ctx;
  if (!opts.noMap) ctx.maplibregl = fakeMapLibre(rec);
  vm.createContext(ctx);
  vm.runInContext(mainScript, ctx);
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));
  if (rec.map) rec.map.fire('load');
  if (rec.map && !opts.noIdle) rec.map.fire('idle');     // 景色が読めた → 起動の演出が終わる
  const h = { ctx, els, getEl, rec, store, location };
  h.ev = expr => vm.runInContext(expr, ctx);
  h.act = (name, dataset = {}) => { ctx.__el = { dataset }; return vm.runInContext(`actions[${JSON.stringify(name)}](__el)`, ctx); };
  h.html = id => getEl(id).innerHTML;
  // 画面のどこかに書き込まれた文字列(HTML・吹き出し・マーカーの属性)を全部つなげる
  h.allHtml = () => Object.values(els).map(e => e.innerHTML).join('\n') + rec.markers.map(m => m.el.innerHTML).join('\n');
  return h;
}

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const count = (s, part) => s.split(part).length - 1;

const iso = hoursAgo => new Date(Date.now() - hoursAgo * 3600000).toISOString();
function item(i, over = {}) {
  return {
    id: i, title: `テストの記事${i}`, originalTitle: `test story ${i}`, url: `https://news.example/${i}`,
    location: { lat: -40 + i * 13, lng: -150 + i * 37, name: `Town${i}, Land` }, country: `国${i}`, region: '中南米',
    category: '暮らし', score: 3, sourceName: 'example.com', aiSummary: '一番大事なこと。その次の説明。', aiSummaryIsHeadlineOnly: false,
    publishedAt: iso(i), firstSeenAt: iso(i), imageUrl: null, ...over,
  };
}
const payload = (items, events = []) => ({ generated_at: iso(0), items, events });
function event(id, countries, over = {}) {
  return {
    id, eventKey: `Event ${id} happened`, title: `出来事${id}`, summary: '要点。続き。', summaryIsHeadlineOnly: false,
    location: { lat: 10, lng: 20, name: 'Cairo' }, countriesCount: countries, sourcesCount: countries + 1,
    countries: Array.from({ length: countries }, (_, i) => `国${i}`), rising: false,
    articles: [{ title: `関連記事${id}`, url: `https://news.example/ev/${id}`, sourceName: 's', country: '国0' }], ...over,
  };
}

test('サンプルJSON: 街の点が地図に載り、1位の街のカードと「次の街」が出る', async () => {
  const h = await load(sample);
  const n = h.ev('state.cities.length');
  assert.ok(n > 5);
  assert.ok(h.rec.minZoom > 1, '引きすぎて地球が小さな玉にならない下限を置く');
  assert.strictEqual(h.rec.sourceData.features.length, n);
  assert.deepStrictEqual(h.rec.layers.sort(), ['cityname', 'dots', 'glow', 'ring', 'selbase']);
  assert.strictEqual(h.rec.selected, 0);
  const card = h.html('card-body');
  assert.ok(card.includes(h.ev('escapeHtml(state.cities[0].ja)')) && card.includes(h.ev('escapeHtml(state.cities[0].top.title)')));
  assert.strictEqual(h.getEl('next-name').textContent, h.ev('state.cities[1].ja'));
});

test('次の街・前の街: 地球儀が回って選択が移り、一周して戻る', async () => {
  const h = await load(sample);
  const n = h.ev('state.cities.length'), first = h.ev('state.cityKey');
  const seen = new Set([first]);
  for (let i = 0; i < n; i++) {
    h.act('next');
    seen.add(h.ev('state.cityKey'));
    const c = h.ev('selectedCity()');
    assert.ok(Math.abs(h.rec.map.center.lng - c.lng) % 360 < 0.01, '選んだ街が地図の中心に来る');
    assert.strictEqual(h.rec.selected, h.ev('cityIndex(state.cityKey)'));
  }
  assert.strictEqual(seen.size, n);
  assert.strictEqual(h.ev('state.cityKey'), first);
  h.act('prev');
  assert.strictEqual(h.ev('cityIndex(state.cityKey)'), n - 1);
});

test('地図を回して離すと照準の街を拾う。何も無い場所では近くの街を案内する', async () => {
  const h = await load(payload([item(1), item(2)]));
  const move = (lng, lat) => { h.rec.map.center = { lng, lat }; h.rec.map.fire('move', { originalEvent: {} }); h.rec.map.fire('moveend'); };
  const b = h.ev('state.cities[1]');
  move(b.lng + 3, b.lat - 2);
  assert.strictEqual(h.ev('state.cityKey'), b.key);
  move(b.lng + 40, b.lat);
  assert.strictEqual(h.ev('state.cityKey'), null);
  const card = h.html('card-body');
  assert.ok(card.includes('いちばん近い街') && card.includes(b.ja) && card.includes(b.top.title), '近い街の下見を出す');
  assert.ok(/(北|北東|東|南東|南|南西|西|北西) [\d,]+km/.test(card), '方角と距離');
  assert.ok(!card.includes('まだニュースがありません'));
  assert.strictEqual(h.getEl('next-btn').querySelector('.lbl').textContent, 'この街へ');
  assert.strictEqual(h.getEl('next-name').textContent, '', '下見中はボタンに街の名前を繰り返さない');
  h.act('next');
  assert.strictEqual(h.ev('state.cityKey'), b.key);
  move(b.lng + 40, b.lat);
  h.act('city', { v: b.key });
  assert.strictEqual(h.ev('state.cityKey'), b.key, '下見のカードを押すとその街へ');
});

test('大きく出す1本は画像のある記事。画像が無い記事に枠は作らず、壊れた画像は別の記事に差し替える', async () => {
  const h = await load(payload([item(1), item(2, { imageUrl: 'https://img.example/a.jpg' }), item(3)]));
  const list = h.html('list');
  assert.strictEqual(count(list, '<img '), 1);
  assert.strictEqual(count(list, 'class="lead"'), 1);
  assert.strictEqual(count(list, 'class="row"'), 2);
  assert.ok(list.includes('onerror="imgBad(this)"'));
  h.ev("brokenImages.add('https://img.example/a.jpg'); renderFeed()");
  assert.ok(!h.html('list').includes('<img ') && !h.html('list').includes('lead-img'));
});

test('行の順番は見出し→要約1文→場所と時刻。推測の要約や見出しの言い直しは出さない。ジャンルは色と読み上げ名', async () => {
  const h = await load(payload([item(1, { title: '公園の池にカモが帰ってきた', aiSummary: '市の担当者は水質の改善が理由だと説明した。次の文。', category: '動物' }),
    item(2, { aiSummaryIsHeadlineOnly: true, aiSummary: '推測の文。' }), item(3, { title: '公園の池にカモが帰ってきた話', aiSummary: '公園の池にカモが帰ってきた。' })]));
  const list = h.html('list');
  assert.strictEqual(count(list, 'class="h-sum"'), 1);
  assert.ok(list.includes('<span class="h-sum">市の担当者は水質の改善が理由だと説明した。</span>'));
  assert.ok(list.indexOf('h-title') < list.indexOf('h-sum') && list.indexOf('h-sum') < list.indexOf('h-meta'));
  assert.ok(list.includes('<span class="sr-only">動物</span>') && !list.includes('class="genre"'));
});

test('地名に国名が重ならない。見出しの末尾の媒体名は画面側でも落とす', async () => {
  const h = await load(payload([item(1, { placeJa: 'クライストチャーチ, ニュージーランド', country: 'ニュージーランド', title: '犬を無事に救出（upi.com）', sourceName: 'upi.com' })]));
  assert.ok(h.html('list').includes('ニュージーランド・クライストチャーチ</span>'));
  assert.ok(h.html('list').includes('>犬を無事に救出<') && !h.html('list').includes('upi.com'));
  const clean = (t, s) => { h.ctx.__a = [t, s]; return h.ev('cleanHeadline(__a[0], __a[1])'); };
  assert.strictEqual(clean('メトロケーブルが営業再開 | エル・コロンビアーノ', 'El Colombiano'), 'メトロケーブルが営業再開');
  assert.strictEqual(clean('交通事故で14人死亡（公式）', 'Abidjan.net News'), '交通事故で14人死亡（公式）');
  assert.strictEqual(clean('見てください：タイでカピバラを回収', 'x'), 'タイでカピバラを回収');
});

test('おすすめ順は同じ国・近所が続かない。同じ地名の記事は1つの街にまとまる', async () => {
  const near = i => item(i, { country: 'ブラジル', location: { lat: -23 + i * 0.5, lng: -46, name: `B${i}, Brazil` }, score: 5 });
  const far = item(9, { country: '日本', location: { lat: 35, lng: 139, name: 'Tokyo, Japan' }, score: 1 });
  const same = item(10, { country: '日本', location: { lat: 35.02, lng: 139.02, name: 'Tokyo' }, score: 2 });
  const h = await load(payload([near(1), near(5), far, same]));
  assert.strictEqual(h.ev('state.cities.length'), 3);
  assert.strictEqual(h.ev('state.cities[1].ja'), '東京');
  assert.strictEqual(h.ev('state.cities[1].items.length'), 2);
});

test('街の名前と現地時刻: placeJa / tz を優先し、無い古い記事は辞書と国名で補う', async () => {
  const h = await load(payload([item(1)]));
  const info = it => { h.ctx.__it = it; return h.ev('placeInfo(__it)'); };
  const a = info({ placeJa: 'グアヤキル', tz: 'America/Guayaquil', location: { name: 'Guayaquil, Ecuador' }, country: 'エクアドル' });
  assert.deepStrictEqual([a.ja, a.tz], ['グアヤキル', 'America/Guayaquil']);
  const b = info({ location: { name: 'Nairobi, Kenya' }, country: 'ケニア' });
  assert.deepStrictEqual([b.ja, b.tz], ['ナイロビ', 'Africa/Nairobi']);
  const c = info({ location: { name: 'Smallville, Peru' }, country: 'ペルー' });
  assert.deepStrictEqual([c.ja, c.tz], ['Smallville', 'America/Lima']);
  assert.ok(/^\d\d:\d\d$/.test(h.ev('localClock("Asia/Tokyo").text')));
  assert.strictEqual(h.ev('localClock("No/Such_Zone")'), null);
});

test('詳細: 1文目を太字にし、本文からの要約と見出しからの推測を区別する。「AIが」は使わない', async () => {
  const h = await load(payload([item(1), item(2, { aiSummaryIsHeadlineOnly: true }), item(3, { aiSummary: '' }), item(4, { aiSummary: '', title: 'Untranslated headline' })]));
  const open = i => { h.act('item', { key: h.ev(`itemKey(state.items[${i}])`) }); return h.html('detail-content'); };
  assert.ok(/>要約</.test(open(0)) && h.html('detail-content').includes('<strong>一番大事なこと。</strong>その次の説明。'));
  assert.ok(/>見出しからの推測</.test(open(1)));
  assert.ok(/>タイトルの和訳</.test(open(2)));
  assert.ok(/>原文の見出し</.test(open(3)));
  assert.ok(/元記事を読む/.test(h.html('detail-foot')) && /保存/.test(h.html('detail-foot')));
  assert.ok(h.html('detail-content').includes('原文の見出し: test story 4'));
  const d = h.html('detail-content');
  assert.ok(d.indexOf('class="share"') > d.indexOf('class="d-summary"'), '読み進めを邪魔しないよう、共有は要約の後');
  assert.ok(!/AI(が|によ|厳選)/.test(html.replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '')), 'AIっぽい言い回しを使わない');
});

test('詳細は履歴に積み、戻る操作で閉じる', async () => {
  const h = await load(payload([item(1), item(2)]));
  h.act('item', { key: h.ev('itemKey(state.items[0])') });
  assert.ok(h.getEl('detail').classList.contains('on'));
  assert.ok(h.location.hash.startsWith('#news=a'));
  h.act('item', { key: h.ev('itemKey(state.items[1])') });
  assert.strictEqual(h.rec.history.filter(x => x[0] === 'push').length, 1, '詳細どうしの移動では履歴を増やさない');
  h.act('back');
  assert.ok(!h.getEl('detail').classList.contains('on'));
  assert.ok(h.rec.history.some(x => x[0] === 'back'));
});

test('詳細の左右送り: 開いた一覧の並びで前後に移り、履歴は増やさない。戻るは1回で閉じる', async () => {
  const h = await load(payload([item(1), item(2), item(3), item(4)]));
  const order = Array.from(h.ev('orders.feed'));
  h.act('item', { key: order[1] });
  assert.strictEqual(h.getEl('detail-pos').textContent, '2 / 4');
  h.act('detail-next');
  assert.strictEqual(h.location.hash, '#news=' + order[2]);
  h.act('detail-next'); h.act('detail-next');
  assert.ok(h.location.hash.endsWith(order[3]) && h.getEl('detail-next').disabled);
  h.act('detail-prev');
  assert.ok(h.location.hash.endsWith(order[2]));
  assert.strictEqual(h.rec.history.filter(x => x[0] === 'push').length, 1);
  const before = h.ev('state.cityKey');
  h.act('back');
  assert.strictEqual(h.ev('state.cityKey'), before, '閉じても一覧の街は変わらない');
});

test('固有リンク: #news=キー(昔の数字も) と #event=ID で詳細が開き、下に素のページを敷く', async () => {
  const p = payload([item(1), item(2)], [event('evt-x', 9)]);
  const key = (await load(p)).ev('itemKey(state.items[1])');
  for (const hash of [`#news=${key}`, '#news=2', '#event=evt-x']) {
    const h = await load(p, { hash });
    assert.ok(h.getEl('detail').classList.contains('on'), hash);
    assert.deepStrictEqual(h.rec.history.map(x => x[0]).slice(0, 2), ['replace', 'push'], hash);
    assert.ok(h.html('detail-content').includes(hash.includes('event') ? '出来事evt-x' : 'テストの記事2'), hash);
  }
  const h = await load(p, { hash: '#news=nothing' });
  assert.ok(!h.getEl('detail').classList.contains('on'));
});

test('出来事: 段階→急上昇→国数の順で最大6件。壊れたものは捨て、段階が無ければ国数から決める', async () => {
  const events = [event('a', 4), event('b', 13), event('c', 9), event('d', 9, { rising: true }), event('e', 5), event('f', 6), event('g', 4), event('h', 7),
    { id: 'broken', title: '座標なし', countriesCount: 20 }, event('', 20)];
  const h = await load(payload([item(1)], events));
  assert.strictEqual(h.ev('state.events.length'), 8);
  assert.deepStrictEqual(Array.from(h.ev('state.events.map(e => e.id)')).slice(0, 4), ['b', 'd', 'c', 'h']);
  assert.deepStrictEqual(Array.from(h.ev('state.events.map(e => e.tier)')).slice(0, 4), ['major', 'big', 'big', 'notable']);
  const list = h.html('events-list');
  assert.strictEqual(count(list, 'class="ev-chip'), 6);
  assert.strictEqual(count(h.html('feed-events-list'), 'class="ev-chip'), 8);
  assert.ok(!h.getEl('feed-events').hidden);
  assert.ok(list.includes('>特大<') && list.includes('>大事件<') && list.includes('>注目<') && list.includes('急上昇'));
  assert.ok(!h.getEl('events').hidden);
  assert.strictEqual(h.rec.markers.length, 8);
  assert.ok(/13カ国が報道/.test(h.rec.markers[0].el._attrs['aria-label']));
});

test('出来事を選ぶ: その場所へ回して詳細(国数・媒体数・国の一覧・各国の報道)。閉じるとカードに出来事が残る', async () => {
  const h = await load(payload([item(1)], [event('evt-y', 12)]));
  h.act('event', { id: 'evt-y' });
  assert.deepStrictEqual([h.rec.map.center.lng, h.rec.map.center.lat], [20, 10]);
  const d = h.html('detail-content');
  assert.ok(d.includes('12カ国・13媒体が報道') && d.includes('各国の報道') && d.includes('https://news.example/ev/evt-y') && d.includes('<span>国11</span>'));
  assert.ok(h.html('detail-foot').includes('代表の記事を読む'));
  h.act('back');
  assert.ok(h.html('card-body').includes('出来事evt-y') && h.html('card-body').includes('12カ国'));
});

test('出来事が0件(eventsが無い/空)なら、帯も一覧の中の出来事も出さない', async () => {
  for (const p of [{ items: [item(1)] }, payload([item(1)])]) {
    const h = await load(p);
    assert.ok(h.getEl('events').hidden && h.getEl('feed-events').hidden);
    assert.strictEqual(h.rec.markers.length, 0);
  }
});

test('一覧: この街のニュースが先、続けてほかの街を新しい順に40件ずつ', async () => {
  const items = Array.from({ length: 50 }, (_, i) => item(i, { location: { lat: (i % 10) * 12 - 50, lng: (i % 50) * 7 - 170, name: `T${i}, L` } }));
  const h = await load(payload(items));
  const list = h.html('list'), here = h.ev('selectedCity().top.title');
  assert.ok(list.indexOf(here) < list.indexOf('ほかの街のニュース'));
  assert.strictEqual(count(list, 'class="row"'), 41);
  assert.ok(list.includes('残り9件'));
  h.act('more');
  assert.strictEqual(count(h.html('list'), 'class="row"'), 50);
});

test('保存: 地図から消えた後も読めるように中身ごと端末に残る', async () => {
  const h = await load(payload([item(1)]));
  h.act('item', { key: h.ev('itemKey(state.items[0])') });
  h.act('save');
  const saved = JSON.parse(h.store.sekanews_saved);
  assert.strictEqual(saved[0].title, 'テストの記事1');
  assert.ok(h.html('detail-foot').includes('保存済み'));
  const later = await load(payload([item(2)]), { store: h.store });
  later.act('saved');
  assert.ok(later.html('list').includes('テストの記事1') && !later.html('list').includes('テストの記事2'));
  assert.ok(later.html('feed-title').includes('保存したニュース') && !later.html('list').includes('もっと見る'));
  later.act('saved');
  assert.ok(later.html('list').includes('テストの記事2'));
  h.act('save');
  assert.strictEqual(JSON.parse(h.store.sekanews_saved).length, 0);
});

test('絞り込み: ジャンルは決まった順で複数えらべる。0件なら解除ボタン。地域をえらぶと国が出る', async () => {
  const h = await load(payload([item(1, { category: '動物' }), item(2, { category: '政治', region: '西欧' }), item(3, { category: '爆笑' })]));
  h.act('filter');
  const g = h.html('f-genre');
  assert.strictEqual(count(g, 'data-act="genre"'), 2, '旧ジャンルのチップは出さない');
  assert.ok(g.indexOf('政治') < g.indexOf('動物'));
  h.act('genre', { v: '動物' });
  assert.strictEqual(h.ev('state.cities.length'), 1);
  assert.strictEqual(h.getEl('filter-badge').textContent, 1);
  assert.strictEqual(h.getEl('filter-apply').textContent, '1件を見る');
  h.act('region', { v: '西欧' });
  assert.strictEqual(h.ev('state.cities.length'), 0);
  assert.ok(h.html('card-body').includes('この条件に合うニュースはありません') && h.html('card-body').includes('data-act="clear"'));
  assert.ok(h.getEl('next-btn').disabled);
  h.act('clear');
  assert.strictEqual(h.ev('state.cities.length'), 3);
  h.act('region', { v: '西欧' });
  assert.ok(!h.getEl('f-country-sec').hidden && h.html('f-country').includes('国2'));
  h.act('reset');
  assert.strictEqual(h.ev('filterCount()'), 0);
});

test('ジャンルの早押し: すべて・ほっこり・動物・珍ニュースの順。一覧と点を同時に絞り、絞り込み画面とそろう', async () => {
  const h = await load(payload([item(1, { category: '動物' }), item(2, { category: '政治' })]));
  const chips = () => h.html('chips');
  const at = v => chips().indexOf(`data-v="${v}"`);
  assert.ok(at('') < at('ほっこり') && at('ほっこり') < at('動物') && at('動物') < at('珍ニュース') && at('珍ニュース') < at('政治'));
  assert.strictEqual(at('経済'), -1);
  h.act('quick', { v: '動物' });
  assert.strictEqual(h.rec.sourceData.features.length, 1);
  assert.ok(!h.html('list').includes('テストの記事2'));
  assert.ok(chips().includes('data-v="動物" aria-pressed="true"'));
  h.act('filter');
  assert.ok(h.html('f-genre').includes('data-v="動物" aria-pressed="true"'));
  h.act('quick', { v: 'ほっこり' });
  assert.ok(h.html('list').includes('この条件に合うニュースはありません') && h.html('list').includes('data-act="clear"'));
  h.act('quick', { v: '' });
  assert.strictEqual(h.rec.sourceData.features.length, 2);
});

test('画面の3段階: 最初は上に地球儀・下に一覧。広げる/戻る。地図が使えなければ一覧が全画面', async () => {
  const h = await load(sample);
  assert.strictEqual(h.ev('state.view'), 'split');
  h.act('globe-large'); assert.strictEqual(h.ev('state.view'), 'globe');
  h.act('open'); assert.strictEqual(h.ev('state.view'), 'split');
  h.act('saved-open'); assert.strictEqual(h.ev('state.view'), 'feed');
  h.act('globe'); assert.strictEqual(h.ev('state.view'), 'split');
  const n = await load(sample, { noMap: true });
  assert.strictEqual(n.ev('state.view'), 'feed');
});

test('検索: 街・国・見出しで探せる。見つからないときは案内', async () => {
  const h = await load(payload([item(1, { title: 'カピバラのパンが人気' }), item(2)]));
  h.act('search');
  assert.ok(h.html('search-results').includes('ニュースの多い街'));
  h.getEl('search-input').value = 'カピバラ';
  h.ev('renderSearch()');
  assert.ok(h.html('search-results').includes('カピバラのパンが人気') && !h.html('search-results').includes('テストの記事2'));
  h.getEl('search-input').value = '国2';
  h.ev('renderSearch()');
  assert.ok(h.html('search-results').includes('class="city-row"'));
  h.getEl('search-input').value = 'どこにもない';
  h.ev('renderSearch()');
  assert.ok(h.html('search-results').includes('見つかりませんでした'));
});

test('XSS: タイトル・地名・国名・媒体名はエスケープし、javascript: のURLはリンクにしない', async () => {
  const bad = '<img src=x onerror=alert(1)>';
  const evil = item(1, {
    title: bad, originalTitle: bad + 'o', country: bad, sourceName: bad, category: bad, aiSummary: bad + '。' + bad,
    url: 'javascript:alert(1)', imageUrl: 'javascript:alert(2)', placeJa: bad, region: bad,
    location: { lat: 1, lng: 2, name: bad },
  });
  const ev = event('"><img src=x>', 9, {
    title: bad, summary: bad, countries: [bad], placeJa: bad, location: { lat: 3, lng: 4, name: bad },
    articles: [{ title: bad, url: 'javascript:alert(3)', sourceName: bad, country: bad }, { title: bad, url: 'https://ok.example/"><img src=x>', sourceName: bad, country: bad }],
  });
  const h = await load(payload([evil, item(2, { country: bad, region: '西欧' })], [ev]));
  h.act('filter'); h.act('region', { v: '西欧' }); h.act('reset');
  h.act('search'); h.getEl('search-input').value = 'img'; h.ev('renderSearch()');
  const snapshots = [h.allHtml()];
  h.act('item', { key: h.ev('itemKey(state.items[0])') });
  h.act('save'); h.act('saved');
  snapshots.push(h.allHtml());
  h.act('event', { id: ev.id });
  snapshots.push(h.allHtml());
  for (const s of snapshots) {
    assert.ok(!s.includes('<img src=x'), 'エスケープ漏れ: ' + s.slice(s.indexOf('<img src=x') - 100, s.indexOf('<img src=x') + 50));
    assert.ok(!/(href|src)="javascript:/i.test(s));
  }
  assert.ok(snapshots[0].includes('&lt;img src=x'));
});

test('起動: 1位の街を引きで正面に置き、読めるまでカードは読み込み中。読めたら一度だけ寄る', async () => {
  const h = await load(sample, { noIdle: true, store: { sekanews_seen: '' } });
  const c = h.ev('state.cities[0]');
  assert.ok(Math.abs(h.rec.map.center.lng - c.lng) < 0.01, '最初から1位の街が正面');
  assert.strictEqual(h.rec.jumps.length, 1);
  assert.strictEqual(h.html('card-body'), '');
  const wide = h.rec.map.zoom;
  h.rec.map.fire('idle');
  assert.ok(h.html('card-body').includes('c-title'));
  assert.ok(h.rec.map.zoom > wide + 0.5);
  assert.ok(h.rec.jumps.every(j => Math.abs(j.center[0] - c.lng) < 0.01), '別の地域を経由しない');
});

test('起動: 演出中に地図を触ったら、すぐやめてカードを出す', async () => {
  const h = await load(sample, { noIdle: true, store: { sekanews_seen: '' } });
  h.rec.map.container.listeners.pointerdown.forEach(fn => fn());
  assert.ok(h.html('card-body').includes('c-title'));
  const n = h.rec.jumps.length;
  h.rec.map.fire('idle');
  assert.strictEqual(h.rec.jumps.length, n, '後から勝手に動かさない');
});

test('陸の層: タイルに足す図形は、下地の海の上に敷く', async () => {
  const h = await load(sample);
  const layers = h.rec.mapOptions.style.layers;
  assert.strictEqual(layers[0].paint['background-color'], h.ev('PALETTE.light.water'));
  assert.deepStrictEqual([layers[1].id, layers[1]['source-layer']], ['land', '_land']);
  assert.strictEqual(h.ev('landLayerBytes()[0]'), 0x1a);
});

test('地図が使えない端末でも、カードと一覧で読める', async () => {
  const h = await load(sample, { noMap: true });
  assert.ok(h.html('card-body').includes('c-title'));
  h.act('next');
  assert.strictEqual(h.ev('cityIndex(state.cityKey)'), 1);
  assert.ok(h.html('list').includes('class="lead"') || h.html('list').includes('class="row"'));
});

test('読み込みに失敗したら、理由と再読み込みボタンを出す', async () => {
  const h = await load(sample, { failFetch: true });
  assert.ok(h.html('card-body').includes('読み込めませんでした') && h.html('card-body').includes('data-act="reload"'));
});

test('更新が長く止まっていたら一覧で知らせる', async () => {
  const h = await load({ generated_at: iso(30), items: [item(1)] });
  assert.ok(h.html('list').includes('更新が長時間止まっている'));
});

test('PC幅では左に一覧が最初から出る。テーマは端末に覚える', async () => {
  const h = await load(sample, { desktop: true });
  assert.ok(h.html('list').includes('class="row"'));
  assert.strictEqual(h.ev('state.view'), 'split');
  h.act('theme', { v: 'dark' });
  assert.strictEqual(h.ctx.document.documentElement.getAttribute('data-theme'), 'dark');
  assert.strictEqual(h.store.sekanews_theme, 'dark');
  h.act('theme', { v: 'auto' });
  assert.strictEqual(h.ctx.document.documentElement.getAttribute('data-theme'), 'light');
});

test('地図の出典表記と、指で押せる大きさ(CSS)', async () => {
  assert.ok(/id="credit"[\s\S]{0,400}openstreetmap\.org\/copyright/.test(html), 'OpenStreetMapの帰属表示');
  const rule = sel => (css.match(new RegExp(`(?:^|\\n)\\s*${sel.replace(/[.#]/g, '\\$&')}\\s*\\{([^}]*)\\}`)) || [])[1] || '';
  for (const sel of ['.fab', '.btn', '.back', '.icon-btn', '.ev-mark', '#feed-next', '#chips button']) assert.ok(/height:\s*44px/.test(rule(sel)), sel + ' は44px以上');
  assert.ok(/min-height:\s*44px/.test(rule('.chip')));
  assert.ok(/font-size:\s*16px/.test(rule('#search-input')), 'iOSで勝手に拡大されない大きさ');
  assert.ok(/--safe-bottom:\s*env\(safe-area-inset-bottom/.test(css));
  const iconOnly = html.match(/<button[^>]*class="(?:fab|icon-btn)[^"]*"[^>]*>/g) || [];
  assert.ok(iconOnly.length >= 5);
  iconOnly.forEach(b => assert.ok(/aria-label=/.test(b), b));
});

test('座標が国レベルの記事は国でまとめて「◯◯全体」にし、記事の placeJa を街の名前にしない', async () => {
  const us = (i, over) => item(i, { country: 'アメリカ', location: { lat: 39.78 + i * 0.02, lng: -100.44, name: 'United States' }, tz: 'America/Chicago', ...over });
  const h = await load(payload([us(1, { placeJa: 'サンパウロ', category: 'ほっこり' }), us(2, { placeJa: 'オグデン', category: 'ほっこり', score: 5 }),
    item(3, { country: 'アメリカ', placeJa: 'ウィチタ', location: { lat: 39.8, lng: -100.4, name: 'Wichita, Kansas, United States' } })]));
  assert.deepStrictEqual(Array.from(h.ev("state.cities.map(c => c.ja).sort()")), ['アメリカ全体', 'ウィチタ']);
  h.act('quick', { v: 'ほっこり' });
  assert.strictEqual(h.ev('state.cities.length'), 1);
  assert.strictEqual(h.ev('selectedCity().ja'), 'アメリカ全体');
  assert.strictEqual(h.ev('selectedCity().tz'), '');
  assert.ok(h.html('feed-title').includes('<h2>アメリカ全体</h2>'));
  assert.ok(h.html('card-body').includes('この国 <b>2件</b>'));
  const all = h.html('feed-title') + h.html('card-body') + h.html('list');
  assert.ok(!all.includes('サンパウロ') && !all.includes('オグデン'));
  assert.ok(h.html('list').includes('<span class="h-place">アメリカ</span>'));
});

test('見出しをなぞっただけの要約1行は出さない。新しい事実がある文は出す', async () => {
  const h = await load(payload([item(1)]));
  const line = (title, aiSummary) => { h.ctx.__it = { title, aiSummary, aiSummaryIsHeadlineOnly: false }; return h.ev('summaryLine(__it)'); };
  assert.strictEqual(line('ヒューストンの歴史的新聞が長年のスポーツ記者を失う', 'ヒューストンの歴史的新聞が長年にわたり同紙で活躍していたスポーツ記者を失ったことが報じられた。'), '');
  assert.ok(line('札幌の住宅で火災', '札幌の住宅で火災があり、3人が死亡した。'));
  assert.ok(line('公園の池にカモが帰ってきた', '市の担当者は水質の改善が理由だと説明した。'));
});

test('場所と時刻の間の「・」の前に、行の間隔を重ねない', async () => {
  assert.ok(/\.h-place:not\(:empty\) \+ \.h-time\s*\{\s*margin-left:\s*-6px/.test(css));
});

// pipeline.py が実際に書き出したJSON(環境変数 NEWS_DATA_JSON のパス)も、そのまま画面に載ることを確かめる
if (process.env.NEWS_DATA_JSON) {
  test('pipelineの出力JSONがそのまま画面に載る', async () => {
    const real = JSON.parse(fs.readFileSync(process.env.NEWS_DATA_JSON, 'utf8'));
    const h = await load(real);
    assert.strictEqual(h.ev('state.items.length'), real.items.length);
    assert.strictEqual(h.ev('state.events.length'), real.events.length);
    assert.strictEqual(h.rec.markers.length, real.events.length);
    assert.strictEqual(h.ev('state.cities.reduce((n, c) => n + c.items.length, 0)'), real.items.length);
    assert.strictEqual(count(h.html('events-list'), 'class="ev-chip'), Math.min(6, real.events.length));
    if (real.events.length) { h.act('event', { id: h.ev('state.events[0].id') }); assert.ok(/\d+カ国・\d+媒体が報道/.test(h.html('detail-content'))); }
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
