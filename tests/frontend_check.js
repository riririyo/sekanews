// -*- coding: utf-8 -*-
// index.html のインラインJSを、最小限のDOM/Leafletの代用品の中で実行して、
// news_data.json(サンプル)から出来事の帯・円・シート・絞り込み・詳細が論理的に組み立つことを確かめる。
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
    id, innerHTML: '', textContent: '', style: { setProperty() {} }, value: '', _attrs: {}, dataset: {}, offsetHeight: 0, scrollTop: 0, className: '',
    classList: {
      add: (...c) => c.forEach(x => classes.add(x)),
      remove: (...c) => c.forEach(x => classes.delete(x)),
      toggle: (c, f) => { const on = f === undefined ? !classes.has(c) : !!f; on ? classes.add(c) : classes.delete(c); return on; },
      contains: c => classes.has(c),
    },
    setAttribute(k, v) { this._attrs[k] = v; },
    getAttribute(k) { return this._attrs[k]; },
    addEventListener() {}, appendChild() {}, remove() {}, focus() {},
    querySelector() { return makeEl('q'); }, querySelectorAll() { return []; }, closest() { return null; },
    getBoundingClientRect() { return { top: 0, left: 0, width: 0, height: 0 }; },
  };
  return el;
}

function makeContext(payload, opts = {}) {
  const els = {};
  const getEl = id => (els[id] = els[id] || makeEl(id));
  const rec = { eventMarkers: [], pinMarkers: [], flyTo: [], panes: [], clusterAdds: 0 };

  const L = {
    map() {
      const m = {
        setView() { return m; }, on() {}, getBounds: () => ({ contains: () => true }), getZoom: () => 3,
        flyTo: (...a) => rec.flyTo.push(a), removeLayer() {}, addLayer() {}, invalidateSize() {}, fitBounds(...a) { rec.fit = a; },
        createPane: n => rec.panes.push(n), getPane: () => ({ style: {} }),
        latLngToContainerPoint: () => ({ x: 0, y: 0 }),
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
    gtag() {}, tailwind: {}, addEventListener() {}, innerHeight: 844,
    matchMedia: () => ({ matches: !!opts.desktop }),
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  return { ctx, els, getEl, rec };
}

async function load(payload, opts = {}) {
  const h = makeContext(payload, opts);
  vm.runInContext(mainScript, h.ctx);
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));
  h.ev = expr => vm.runInContext(expr, h.ctx);
  return h;
}

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const chipCount = html => html.split('class="event-chip ').length - 1;

test('サンプルJSON: 出来事は段階順(特大→大事件→注目)、円は eventPane に段階ごとの大きさで描かれる', async () => {
  const h = await load(sample);
  assert.strictEqual(h.ev('eventsData.length'), 3);
  assert.deepStrictEqual(Array.from(h.ev('eventsData.map(e => e.tier)')), ['major', 'big', 'notable']);
  const strip = h.getEl('event-strip');
  assert.ok(strip.classList.contains('on'));
  const list = h.getEl('event-strip-list').innerHTML;
  assert.strictEqual(chipCount(list), 3);
  assert.ok(list.indexOf('13カ国') < list.indexOf('9カ国') && list.indexOf('9カ国') < list.indexOf('5カ国'), '段階順');
  assert.ok(list.includes('>特大<') && list.includes('>大事件<') && list.includes('>注目<'), '段階のラベルが見える');
  assert.ok(list.includes('急上昇'));
  assert.deepStrictEqual(h.rec.panes, ['eventPane']);
  assert.strictEqual(h.rec.eventMarkers.length, 3);
  const sizes = h.rec.eventMarkers.map(m => m.options.icon.iconSize[0]);
  assert.ok(sizes[0] > sizes[1] && sizes[1] > sizes[2], '特大 > 大事件 > 注目: ' + sizes);
  assert.ok(sizes[0] <= 132 && sizes[1] >= 56 && sizes[2] >= 44 && sizes[2] <= 72, 'スマホで画面を覆わない大きさ: ' + sizes);
  const htmls = h.rec.eventMarkers.map(m => m.options.icon.html);
  assert.ok(htmls[0].includes('event-major') && !htmls[1].includes('event-major') && !htmls[1].includes('event-notable'));
  assert.ok(htmls[2].includes('event-notable'), '注目は控えめなスタイル');
  assert.strictEqual((htmls[2].match(/event-ring/g) || []).length, 1, '注目のリングは1本');
  assert.strictEqual((htmls[1].match(/class="event-ring/g) || []).length, 2);
  assert.strictEqual(h.rec.eventMarkers[0].options.pane, 'eventPane');
  assert.strictEqual(h.rec.pinMarkers.length, sample.items.length);
});

test('帯をタップ: その場所へ移動して詳細(国数・媒体数・国の一覧・関連記事)を開く', async () => {
  const h = await load(sample);
  h.ev('goToEvent(0)');
  assert.strictEqual(h.rec.flyTo.length, 1);
  assert.deepStrictEqual(Array.from(h.rec.flyTo[0][0]), [26.57, 56.25]);
  const side = h.getEl('detail-content').innerHTML;
  assert.ok(side.includes('13カ国・41媒体が報道'));
  assert.ok(side.includes('特大'));
  assert.ok(side.includes('報じている国') && side.includes('関連記事'));
  assert.ok(side.includes('Reuters') && side.includes('アメリカ'), '関連記事に媒体名と国');
  assert.ok(side.includes('href="https://example.com/events/hormuz-1"') && side.includes('rel="noopener noreferrer"'));
  assert.ok(/<\/i> 要約\s*<\/h3>/.test(side), '本文ベースは「要約」');
  assert.ok(!side.includes('見出しからの推測</h3>'));
  const j = h.ev('eventsData.findIndex(e => e.countriesCount === 9)');
  h.ev(`openEvent(${j}, false)`);
  assert.ok(/見出しからの推測\s*<\/h3>/.test(h.getEl('detail-content').innerHTML));
  assert.strictEqual(h.rec.flyTo.length, 1, 'fly=falseなら移動しない');
  h.ev('openEvent(2, false)');
  assert.ok(h.getEl('detail-content').innerHTML.includes('>注目<'));
  assert.ok(h.getEl('detail').classList.contains('open'));
  h.ev('closeDetail()');
  assert.ok(!h.getEl('detail').classList.contains('open'));
});

test('ピンの詳細: 本文ベースは「要約」、見出しのみは「見出しからの推測」。AI表記・急上昇は出さない', async () => {
  const h = await load(sample);
  const bodyBased = sample.items.find(x => x.aiSummaryIsHeadlineOnly === false);
  const headlineOnly = sample.items.find(x => x.aiSummaryIsHeadlineOnly === true);
  h.ev(`openSidebar(newsData.find(n => n.id === ${bodyBased.id}))`);
  let side = h.getEl('detail-content').innerHTML;
  assert.ok(/<\/i> 要約\s*<\/h3>/.test(side) && side.includes('本文をもとに'));
  assert.ok(!side.includes('AI要約') && !side.includes('急上昇'));
  assert.ok(side.includes('元記事を読む') && side.includes('LINE') && side.includes('コピー') && side.includes('後で読む'));
  h.ev(`openSidebar(newsData.find(n => n.id === ${headlineOnly.id}))`);
  side = h.getEl('detail-content').innerHTML;
  assert.ok(/見出しからの推測\s*<\/h3>/.test(side));
  assert.ok(!/AIが/.test(html.replace(/\/\/.*$/gm, '')), '画面の文言に「AIが〜」を使わない');
  assert.ok(!/AI(が|によ|厳選)/.test(html.replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '')), 'AIっぽい言い回しを使わない');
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
  const labelOf = () => h.getEl('detail-content').innerHTML;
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

test('絞り込みシート: ジャンルは新ジャンル(11種)の決まった順。複数えらべて、件数とバッジが変わる。旧ジャンルは無い', async () => {
  const h = await load(sample);
  h.ev('buildFilterSheet()');
  const legend = h.getEl('legend-container').innerHTML;
  const order = Array.from(h.ev('GENRE_ORDER'));
  assert.strictEqual(order.length, 11);
  const present = order.filter(g => legend.includes(`data-v="${g}"`));
  assert.ok(present.length >= 10);
  const idx = present.map(g => legend.indexOf(`data-v="${g}"`));
  assert.deepStrictEqual(idx, [...idx].sort((a, b) => a - b), 'GENRE_ORDER順');
  ['爆笑', 'コミカル', '驚き', '急上昇', 'SPIKE'].forEach(w => assert.ok(!legend.includes(w), w));
  assert.ok(!mainScript.includes('computeSpikyPlaces') && !mainScript.includes('SPIKE_THRESHOLD'));
  assert.ok(legend.includes('aria-pressed="false"') && !legend.includes('aria-pressed="true"'), '最初は絞り込み無し');
  const total = sample.items.length;
  assert.strictEqual(h.rec.pinMarkers.length, total);
  const nPolitics = sample.items.filter(n => n.category === '政治').length;
  const nAnimals = sample.items.filter(n => n.category === '動物').length;
  h.ev('toggleCategory("政治")');
  assert.strictEqual(h.ev('filteredNews().length'), nPolitics);
  h.ev('toggleCategory("動物")');
  assert.strictEqual(h.ev('filteredNews().length'), nPolitics + nAnimals, '複数えらべる');
  assert.strictEqual(h.getEl('filter-badge').textContent, '2');
  assert.ok(h.getEl('filter-badge').classList.contains('on'));
  assert.ok(h.getEl('filter-apply').textContent.includes(`${nPolitics + nAnimals}件を見る`));
  assert.ok(h.getEl('legend-container').innerHTML.includes('aria-pressed="true"'));
  h.ev('toggleCategory("政治")'); h.ev('toggleCategory("動物")');
  assert.strictEqual(h.ev('filteredNews().length'), total);
  assert.strictEqual(h.getEl('filter-badge').textContent, '');
});

test('絞り込みシート: 地域をえらぶと国の一覧が出て、地図のピンもその地域だけになる。リセットで戻る', async () => {
  const h = await load(sample);
  const region = sample.items.find(n => n.region).region;
  const inRegion = sample.items.filter(n => n.region === region);
  h.ev(`setRegion(${JSON.stringify(region)})`);
  assert.strictEqual(h.ev('filteredNews().length'), inRegion.length);
  assert.strictEqual(h.getEl('country-sec').style.display, 'block');
  const country = inRegion[0].country;
  assert.ok(h.getEl('country-container').innerHTML.includes(`data-v="${country}"`));
  h.ev(`setCountry(${JSON.stringify(country)})`);
  assert.strictEqual(h.ev('filteredNews().length'), inRegion.filter(n => n.country === country).length);
  assert.ok(h.rec.fit, '選んだ範囲に地図を合わせる');
  h.ev('resetFilters()');
  assert.strictEqual(h.ev('filteredNews().length'), sample.items.length);
  assert.strictEqual(h.getEl('country-sec').style.display, 'none');
});

test('検索: 見出し・場所・国で絞り込み、一覧は「すべて」に切り替わる', async () => {
  const h = await load(sample);
  const w = sample.items[0].title.slice(0, 3);
  h.ev(`applySearch(${JSON.stringify(w)})`);
  assert.ok(h.ev('activeTab') === 'all');
  const expect = sample.items.filter(n => `${n.title} ${n.originalTitle || ''} ${n.aiSummary || ''} ${n.location.name} ${n.country || ''}`.toLowerCase().includes(w.toLowerCase())).length;
  assert.strictEqual(h.ev('filteredNews().length'), expect);
  h.ev('applySearch("")');
  assert.strictEqual(h.ev('filteredNews().length'), sample.items.length);
});

test('下のシート: 閉じた状態で「この範囲のニュース N件」が見え、タブは この範囲/すべて/出来事/保存', async () => {
  const h = await load(sample);
  const peek = h.getEl('peek-label').innerHTML;
  assert.ok(peek.includes('この範囲のニュース') && peek.includes(`<b>${sample.items.length}件</b>`), peek);
  assert.strictEqual(h.ev('sheetState'), 'peek');
  assert.ok(h.getEl('sheet-toggle-text').textContent.includes('一覧をひらく'));
  const tabs = h.getEl('sheet-tabs').innerHTML;
  ['この範囲', 'すべて', '出来事', '保存'].forEach(t => assert.ok(tabs.includes(t), t));
  assert.ok(tabs.includes(`すべて<small>${sample.items.length}</small>`) && tabs.includes('出来事<small>3</small>'));
  h.ev('sheetHeadTap()');
  assert.strictEqual(h.ev('sheetState'), 'half');
  assert.ok(h.getEl('sheet-toggle-text').textContent.includes('とじる'));
  assert.strictEqual(h.getEl('sheet-head')._attrs['aria-expanded'], 'true');
  const list = h.getEl('sheet-list').innerHTML;
  assert.ok(list.includes('news-row') && list.includes('goToNews('));
  h.ev('setTab("events")');
  const evl = h.getEl('sheet-list').innerHTML;
  assert.ok(evl.includes('goToEvent(0)') && evl.includes('特大') && evl.includes('注目'));
  h.ev('setTab("saved")');
  assert.ok(h.getEl('sheet-list').innerHTML.includes('保存したニュースはまだありません'));
  h.ev('toggleBookmark(' + sample.items[0].id + ', null)');
  h.ev('setTab("saved")');
  assert.ok(h.getEl('sheet-list').innerHTML.includes(`goToNews(${sample.items[0].id})`));
  h.ev('sheetHeadTap()');
  assert.strictEqual(h.ev('sheetState'), 'peek');
});

test('一覧は新しい順/おすすめ順。ピンから詳細が開き、地図の帯・一覧の行に色・国・時間が出る', async () => {
  const h = await load(sample);
  h.ev('setSheetState("full")');
  const rows = h.getEl('sheet-list').innerHTML;
  const first = h.ev('viewNews().sort(newsRank)[0]');
  assert.ok(rows.indexOf(`goToNews(${first.id})`) >= 0 && rows.indexOf(`goToNews(${first.id})`) < 400);
  assert.ok(rows.includes('--genre:') && rows.includes('news-row-meta'));
  h.ev(`goToNews(${first.id})`);
  assert.ok(h.getEl('detail').classList.contains('open'));
  assert.strictEqual(h.ev('sheetState'), 'peek', '詳細を開くときシートは閉じる');
  assert.ok(h.rec.flyTo.length >= 1);
});

test('出来事が0件(eventsなし/空)のときは帯を出さず、円も描かない。タブは0件', async () => {
  for (const events of [undefined, []]) {
    const p = { ...sample };
    if (events === undefined) delete p.events; else p.events = events;
    const h = await load(p);
    assert.ok(!h.getEl('event-strip').classList.contains('on'));
    assert.strictEqual(h.rec.eventMarkers.length, 0);
    assert.strictEqual(h.getEl('event-strip-list').innerHTML, '');
    assert.ok(h.getEl('sheet-tabs').innerHTML.includes('出来事<small>0</small>'));
    h.ev('setTab("events")');
    assert.ok(h.getEl('sheet-list').innerHTML.includes('出来事はありません'));
  }
});

test('帯は最大6件。段階→急上昇→国数の順。壊れた出来事(座標なし・id無し)は捨てる。段階が無ければ国数から決める', async () => {
  const mk = (i, c, extra) => ({ ...sample.events[0], id: 'evt-' + i, title: '出来事' + i, countriesCount: c, tier: undefined, rising: false,
                                  location: { lat: i, lng: i, name: 'p' + i }, ...extra });
  const events = [4, 5, 6, 8, 9, 12, 13, 7].map((c, i) => mk(i, c));
  events.push(mk(20, 9, { rising: true, title: '急上昇の出来事' }));
  events.push({ ...mk(99, 20), location: { lat: 'x', lng: 1 } }, { ...mk(98, 20), id: '' }, null, 'bad');
  const h = await load({ ...sample, events });
  assert.strictEqual(h.ev('eventsData.length'), 9);
  assert.deepStrictEqual(Array.from(h.ev('eventsData.map(e => e.tier)')),
    ['major', 'major', 'big', 'big', 'big', 'notable', 'notable', 'notable', 'notable']);
  assert.deepStrictEqual(Array.from(h.ev('eventsData.slice(0, 5).map(e => e.countriesCount)')), [13, 12, 9, 9, 8], '急上昇の9カ国が通常の9カ国より先');
  assert.strictEqual(h.ev('eventsData[2].rising'), true);
  const list = h.getEl('event-strip-list').innerHTML;
  assert.strictEqual(chipCount(list), 6);
  assert.ok(list.includes('13カ国') && list.includes('>7カ国') && !list.includes('>4カ国') && !list.includes('>5カ国'));
  assert.strictEqual(h.rec.eventMarkers.length, 9, '円は全件');
});

test('XSS: タイトル・国名・媒体名はエスケープ、javascript: のURLはリンクにしない(一覧・帯・詳細・ツールチップ)', async () => {
  const evil = '<img src=x onerror=alert(1)>';
  const ev = {
    ...sample.events[0], id: 'evt-x', title: evil, summary: evil, countries: [evil, '日本'],
    location: { lat: 1, lng: 2, name: evil },
    articles: [
      { title: evil, originalTitle: evil, url: 'javascript:alert(1)', sourceName: evil, country: evil },
      { title: 'ok', originalTitle: 'ok', url: 'https://ok.example/a?x=1&y=2', sourceName: evil, country: evil },
    ],
  };
  const item = { ...sample.items[0], title: evil, aiSummary: evil, country: evil, region: evil, category: '政治', location: { lat: 1, lng: 1, name: evil }, imageUrl: 'javascript:alert(1)' };
  const h = await load({ ...sample, items: [item, ...sample.items.slice(1)], events: [ev] });
  h.ev('goToEvent(0)');
  h.ev('setSheetState("full")');
  const outs = [h.getEl('event-strip-list').innerHTML, h.getEl('detail-content').innerHTML, h.getEl('sheet-list').innerHTML,
                h.getEl('legend-container').innerHTML, h.getEl('region-container').innerHTML,
                h.rec.eventMarkers[0].tooltip, h.rec.eventMarkers[0].options.icon.html, h.rec.pinMarkers[0].tooltip];
  h.ev('setTab("events")'); outs.push(h.getEl('sheet-list').innerHTML);
  h.ev('setTab("all")'); outs.push(h.getEl('sheet-list').innerHTML);
  h.ev('setRegion(newsData[0].region)'); outs.push(h.getEl('country-container').innerHTML);
  outs.forEach(o => { assert.ok(!o.includes('<img src=x'), '生のタグが出ている'); });
  const side = h.getEl('detail-content').innerHTML;
  assert.ok(!side.includes('javascript:'));
  assert.ok(side.includes('href="https://ok.example/a?x=1&amp;y=2"'));
  assert.ok(side.includes('&lt;img src=x onerror=alert(1)&gt;'));
  h.ev('openSidebar(newsData[0])');
  const pin = h.getEl('detail-content').innerHTML;
  assert.ok(!pin.includes('<img src=x') && !pin.includes('javascript:'));
  h.ev('setTab("all")');
  assert.ok(!h.getEl('sheet-list').innerHTML.includes('javascript:'));
});

test('#event=ID の固有リンクで出来事の詳細が開く / #news=ID で記事の詳細が開く', async () => {
  const p = JSON.parse(JSON.stringify(sample));
  const h0 = makeContext(p);
  h0.ctx.location.hash = '#event=' + encodeURIComponent(sample.events[1].id);
  vm.runInContext(mainScript, h0.ctx);
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));
  assert.ok(h0.getEl('detail-content').innerHTML.includes('9カ国・27媒体が報道'));
  assert.ok(h0.getEl('detail').classList.contains('open'));
  const h1 = makeContext(p);
  h1.ctx.location.hash = '#news=' + sample.items[2].id;
  vm.runInContext(mainScript, h1.ctx);
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));
  assert.ok(h1.getEl('detail-content').innerHTML.includes(sample.items[2].title.replace(/&/g, '&amp;')));
});

test('PC幅(900px以上)では一覧は常に開いた左パネル。スマホ幅ではシートは閉じて始まる', async () => {
  const hd = await load(sample, { desktop: true });
  assert.ok(hd.getEl('sheet-list').innerHTML.includes('news-row'), 'PCは最初から一覧が出ている');
  const hm = await load(sample);
  assert.strictEqual(hm.getEl('sheet-list').innerHTML, '', 'スマホは閉じている間は一覧を作らない');
});

test('メニュー: ダークモード切替(文言が変わる)・最終更新・利用規約・OpenStreetMapの表記がある', async () => {
  const h = await load(sample);
  h.ev('toggleTheme()');
  assert.ok(h.getEl('theme-label').textContent.includes('ライトモード'));
  h.ev('toggleTheme()');
  assert.ok(h.getEl('theme-label').textContent.includes('ダークモード'));
  assert.ok(h.getEl('menu-updated').textContent.startsWith('最終更新: '));
  assert.ok(/最終更新: /.test(h.getEl('last-updated').textContent));
  assert.ok(html.includes('info.html#terms') && html.includes('和訳・要約は自動作成'));
  h.ev('toggleMenu()');
  assert.ok(h.getEl('menu').classList.contains('open'));
  h.ev('closeMenu()');
  assert.ok(!h.getEl('menu').classList.contains('open'));
});

test('構造: 流れる「おすすめ」帯・ポータル・折りたたみヘッダーは無い。操作部品にはラベルがある', async () => {
  ['id="ticker"', 'ticker-track', 'portal-panel', 'header-card', 'area-news-btn', 'event-banner'].forEach(w =>
    assert.ok(!html.includes(w), w + ' が残っている'));
  assert.ok(/<span>絞り込み<\/span>/.test(html), '絞り込みボタンに文字ラベル');
  assert.ok(html.includes('id="peek-label"') && html.includes('一覧をひらく'));
  // アイコンだけのボタンには aria-label が付いている
  const iconOnly = [...html.matchAll(/<button[^>]*>\s*<i class="ph[^"]*"[^>]*><\/i>\s*<\/button>/g)].map(m => m[0]);
  iconOnly.forEach(b => assert.ok(/aria-label=/.test(b), b));
  assert.ok(html.includes('viewport-fit=cover') && html.includes('safe-area-inset-bottom') && html.includes('safe-area-inset-top'));
});

test('レイアウト(CSS): 地図の下端はシートを閉じた高さで止まる=OpenStreetMapのクレジットが隠れない。タップ領域は44px以上', async () => {
  const css = html.match(/<style>([\s\S]*?)<\/style>/)[1];
  const rule = (sel) => { const m = css.match(new RegExp(sel.replace(/[#.]/g, c => '\\' + c) + '\\s*\\{([^}]*)\\}')); return m ? m[1] : ''; };
  assert.ok(/bottom:\s*var\(--peek-h\)/.test(rule('#map')), '#map の下端 = --peek-h');
  assert.ok(/height:\s*var\(--peek-h\)/.test(rule('#sheet')), '#sheet の閉じた高さ = --peek-h');
  assert.ok(/--peek-h:[^;]*var\(--safe-bottom\)/.test(css) && /--safe-bottom:\s*env\(safe-area-inset-bottom/.test(css));
  assert.ok(/attribution:\s*['"]&copy; <a href="https:\/\/www\.openstreetmap\.org\/copyright">OpenStreetMap/.test(mainScript), 'タイルの帰属表示');
  assert.ok(!/attributionControl:\s*false/.test(mainScript), 'クレジットを消していない');
  assert.ok(/#sheet-foot[\s\S]*openstreetmap\.org\/copyright/.test(html), 'シート下部にも表記');
  for (const sel of ['.tb-btn', '.seg', '.fchip', '.back-btn', '.menu-item']) {
    const r = rule(sel);
    const m = r.match(/(?:min-)?height:\s*(\d+)px/);
    assert.ok(m && Number(m[1]) >= 44, `${sel} の高さは44px以上: ${r.slice(0, 80)}`);
  }
  assert.ok(/#sheet-head\s*\{[^}]*height:\s*52px/.test(css));
  assert.ok(/\.leaflet-touch \.leaflet-bar a\s*\{[^}]*44px/.test(css), 'ズームボタン44px');
  // 地図より手前に固定される部品の下端が、地図のクレジット(下端−peek)に食い込まない: 下端に固定されるのは #sheet と #filter-sheet だけ
  const fixedBottom = [...css.matchAll(/(#[\w-]+)\s*\{[^}]*position:\s*fixed;[^}]*bottom:\s*0/g)].map(m => m[1]);
  assert.deepStrictEqual(fixedBottom.sort(), ['#detail', '#filter-sheet', '#sheet'].sort());
});

// pipeline.py が実際に書き出したJSON(環境変数 NEWS_DATA_JSON のパス)も、そのまま画面に載ることを確かめる
if (process.env.NEWS_DATA_JSON) {
  test('pipelineの出力JSONがそのまま画面に載る', async () => {
    const real = JSON.parse(fs.readFileSync(process.env.NEWS_DATA_JSON, 'utf8'));
    const h = await load(real);
    assert.strictEqual(h.ev('eventsData.length'), real.events.length);
    assert.strictEqual(h.rec.eventMarkers.length, real.events.length);
    assert.strictEqual(h.rec.pinMarkers.length, real.items.length);
    assert.strictEqual(chipCount(h.getEl('event-strip-list').innerHTML), Math.min(6, real.events.length));
    if (real.events.length) { h.ev('goToEvent(0)'); assert.ok(/\d+カ国・\d+媒体が報道/.test(h.getEl('detail-content').innerHTML)); }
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
