// web_render_check の試験（候補1・#176・#177）。正常なページは両ブラウザ・両方の高さで違反0、
// 壊し方ごとに、その種類の違反で落ちることを見る。
// 正常なページには line-clamp で切った本文を置く（切られて描画されない行を「隠れている」と数えない・#189）。
// 正常なページには、本文の上に重なる PREVIEW の帯（下書きだけに出る）を置き、ignore で外す（#192）。
import { pathToFileURL } from 'node:url';
import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { chromium, webkit } from 'playwright';
import { check, INIT } from '../engine/web_render_check.mjs';
import { atCorner, everyCorner } from './mouse_corner.mjs';

const IMG = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60"><rect width="100" height="60" fill="#888"/></svg>');

function html(broken) {
  // cancel は、動きが 100ms 進んでから止める。1度も描かれないうちに止めると、ブラウザは打ち切りの合図を出さない。動きが短いと、止める前に終わる
  const anim = broken === 'cancel' ? '@keyframes fadein{from{opacity:0}to{opacity:1}} #img{animation:fadein 20s linear both}' : broken === 'flash'
    ? '@keyframes fadein{0%{opacity:1}50%{opacity:0}100%{opacity:1}} #img{animation:fadein .6s linear both}'
    : '@keyframes fadein{from{opacity:0}to{opacity:1}} #img{animation:fadein .3s ease-out both}';
  const gaugeTop = broken === 'height' ? 'calc(100vh - 600px)' : '200px';
  return `<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:0;font:16px/1.5 sans-serif}
h1{margin:0 0 24px;font-size:24px;line-height:32px}
#img{display:block;width:100px;height:60px;margin:0}
${anim}
#card{width:200px;padding:8px}
#cap{opacity:0;transition:opacity .2s} #card:hover #cap{opacity:1}
.hid{opacity:0}
.row{position:relative;height:300px}
#rowtext{margin:0}
#gauge{position:absolute;left:0;top:${gaugeTop};width:300px;height:10px;background:#333}
#below{margin-top:1200px}
</style></head><body>
<h1 id="title">見出し</h1>
<p id="banner" style="position:fixed;left:0;top:4px;margin:0;width:120px;background:#000;color:#fff">PREVIEW</p>
<img id="img" src="${IMG}" alt="">
<div id="card"><p id="name">名前</p><p id="cap">ホバーで出る説明</p></div>
<div class="row"><p id="rowtext">行の文字</p><div id="gauge"></div></div>
<p id="price">価格は ${broken === 'unit' ? '1200<br>円' : '1200円'}</p>
${broken === 'clip' ? '<div style="width:80px;overflow:hidden"><p id="clipt" style="width:200px;margin:0">切られる文字です切られる</p></div>' : ''}
${broken === 'occlude' ? '<div style="position:relative"><p id="occ" style="margin:0">隠れる文字</p><div style="position:absolute;inset:0;background:#fff"></div></div>' : ''}
${broken === 'spill' ? '<p id="sp" style="width:50px;white-space:nowrap">はみ出す長い文字です</p>' : ''}
${broken === 'brokenImage' ? '<img id="bad" src="/missing.png" alt="" style="width:20px;height:20px">' : ''}
<div id="clampbox"><p id="clamp" style="margin:0;width:120px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden">行数を制限した長い本文です行数を制限した長い本文です行数を制限した長い本文です行数を制限した長い本文です</p><p id="after" style="margin:0;background:#eee">次の段落</p></div>
<p id="below" ${broken === 'hidden' ? 'style="opacity:0"' : ''}>下の段落</p>
<script>
${broken === 'stuck' ? "document.getElementById('card').addEventListener('mouseenter',()=>document.getElementById('name').classList.add('hid'));" : ''}
${broken === 'cancel' ? "{const i=document.getElementById('img'),go=()=>{if(i.getAnimations()[0]?.currentTime>=100)i.style.animation='none';else requestAnimationFrame(go)};go()}" : ''}
</script></body></html>`;
}

const page = url => ({
  url,
  viewports: [{width: 800, height: 900}, {width: 800, height: 600}],
  hover: ['#card'],
  allow: [{check: 'hidden', selector: '#cap', why: 'ホバーで出す説明。止まっている間は隠す'}],
  gaps: [{a: '#title', b: '#img', gap: 24}],
  noOverlap: [['#rowtext', '#gauge']],
  ignore: [{selector: '#banner', why: '下書きの組み立てにだけ出る帯'}],
});

test('スクロール後に読める文字と、枠で切れたままの文字を区別します', {timeout: 180000}, async () => {
  const fixture = `<!doctype html><meta charset="utf-8"><style>
body { margin: 0; font: 16px/24px sans-serif; }
.window { position: relative; display: inline-block; width: 180px; height: 100px; overflow: clip; }
.scroll { height: 100px; overflow: auto; }
.blocked { overflow: hidden; }
.gap { height: 180px; }
.inner-clip { height: 10px; overflow: hidden; }
.border-clip { height: 8px; border-bottom: 20px solid; overflow: clip; }
.reverse { display: flex; flex-direction: column-reverse; }
.reverse p { position: relative; top: 100px; flex: 0 0 24px; }
.reverse .gap { flex: 0 0 250px; }
.outside { position: fixed; top: calc(100vh + 20px); left: 0; height: 84px; }
.outside .scroll { height: 84px; }
.outside .gap { height: 55px; }
.outside .tail { height: 300px; }
p { margin: 0; }
aside { position: absolute; inset: 0 0 auto 0; height: 24px; background: white; }
</style>
<div class="window"><div class="scroll"><div class="gap"></div><p id="reachable" style="transform:translateY(0px)">スクロールで読めます<br>下の行も読めます<br>高さより長い段落です<br>上から順に読めます<br>途中も切れません<br>最後の行です</p></div></div>
<div class="window"><div class="scroll"><div class="gap"></div><div class="inner-clip"><p id="inner">内側で切れます</p></div></div></div>
<div class="window"><div class="scroll blocked"><div class="gap"></div><p id="blocked">操作では読めません</p></div></div>
<div class="window"><div class="scroll"><p id="covered">枠内で覆われます</p></div><aside></aside></div><br>
<div class="window"><div class="scroll" inert><div class="gap"></div><p id="inert">操作できない枠です</p></div></div>
<div class="window"><div class="scroll reverse"><p id="reverse">逆向きのスクロール枠です</p><div class="gap"></div></div></div>
<div class="window"><div class="scroll"><div class="gap"></div><div class="border-clip"><p id="border">枠線の内側で切れます</p></div></div></div>
<div class="window outside"><div id="outside-port" class="scroll"><div class="gap"></div><p id="outside">画面外の枠です</p><div class="tail"></div></div></div>
<script>document.getElementById('outside-port').scrollTop = 120;</script>`;
  const url = `data:text/html;charset=utf-8,${encodeURIComponent(fixture)}`;
  const report = await check({chromiumChannel: process.env.HARNESS_TEST_CHROME_CHANNEL,
    pages: [{url, viewports: [{width: 820, height: 620}, {width: 820, height: 500}]}]});
  assert.equal(report.results.filter(row => row.status === 'checked').length, 4, JSON.stringify(report.results));
  for (const browser of ['chromium', 'webkit']) {
    for (const viewport of ['820x620', '820x500']) {
      const failures = report.results.filter(row => row.browser === browser && row.viewport === viewport && row.status === 'failed');
      assert.ok(!failures.some(row => row.target === '#reachable'), JSON.stringify(failures));
      assert.ok(failures.some(row => row.target === '#inner' && row.check === 'clipped'), JSON.stringify(failures));
      assert.ok(failures.some(row => row.target === '#blocked' && row.check === 'clipped'), JSON.stringify(failures));
      assert.ok(failures.some(row => row.target === '#covered' && row.check === 'occluded'), JSON.stringify(failures));
      assert.ok(failures.some(row => row.target === '#inert' && row.check === 'clipped'), JSON.stringify(failures));
      assert.ok(failures.some(row => row.target === '#reverse' && row.check === 'clipped'), JSON.stringify(failures));
      assert.ok(failures.some(row => row.target === '#border' && row.check === 'clipped'), JSON.stringify(failures));
      assert.ok(failures.some(row => row.target === '#outside' && row.check === 'clipped'), JSON.stringify(failures));
    }
  }
});

test('正常なページは違反0、壊し方ごとにその種類で落ちる', {timeout: 1800000}, async () => {
  let broken = null;
  const server = createServer((req, res) => {
    if (req.url.startsWith('/missing')) { res.statusCode = 404; res.end(); return; }
    res.setHeader('content-type', 'text/html; charset=utf-8');
    res.end(html(broken));
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const url = `http://127.0.0.1:${server.address().port}/`;
  const base = {chromiumChannel: process.env.HARNESS_TEST_CHROME_CHANNEL, settleMs: 4000};
  try {
    const good = await check({...base, pages: [page(url)]});
    const bad = good.results.filter(r => r.status !== 'checked');
    assert.equal(bad.length, 0, JSON.stringify(bad, null, 1));
    assert.equal(good.results.length, 4, '2ブラウザ × 2つの高さを測っていない');

    const expect = {
      clip: 'clipped', occlude: 'occluded', spill: 'spill', unit: 'unitWrap',
      brokenImage: 'brokenImage', hidden: 'hidden', flash: 'flash', stuck: 'hidden',
      cancel: 'cancel', height: 'overlap',
    };
    for (const [b, kind] of Object.entries(expect)) {
      broken = b;
      const r = await check({...base, pages: [page(url)]});
      for (const browser of ['chromium', 'webkit']) {
        const hits = r.results.filter(x => x.browser === browser && x.status === 'failed' && x.check === kind);
        assert.ok(hits.length > 0, `${b}: ${browser} で ${kind} を数えていない ${JSON.stringify(r.results.filter(x => x.browser === browser), null, 1)}`);
        if (b === 'height') {
          // 高さを変えたときだけずれる配置は、低いほうの高さでだけ落ちる（#177）
          assert.ok(hits.every(x => x.viewport === '800x600'), JSON.stringify(hits));
        }
        if (b === 'stuck') assert.ok(hits.some(x => x.phase.startsWith('ホバーの後')), JSON.stringify(hits));
      }
    }

    assert.ok(good.limits.some(n => /消える動きと戻る動きが続けて足されて/.test(n)), '見逃す形を limits に書いていない');
    assert.ok(good.notes.some(n => /点検しない要素: #banner は1画面で 1 件まで — 下書き/.test(n)), JSON.stringify(good.notes));
    const gone = await check({...base, pages: [{...page(url), ignore: [...page(url).ignore, {selector: '#gone', why: '帯'}]}]});
    assert.ok(gone.notes.some(n => /#gone は1画面で 0 件まで（どの画面にもありません）/.test(n)), JSON.stringify(gone.notes));

    // ignore を外すと、帯の下の見出しを「隠れている」と数える（宣言した要素だけを外している・#192）
    broken = null;
    const noIgnore = await check({...base, pages: [{...page(url), ignore: []}]});
    for (const browser of ['chromium', 'webkit']) {
      const hits = noIgnore.results.filter(x => x.browser === browser && x.check === 'occluded');
      assert.ok(hits.some(x => x.target.includes('title') && x.detail.includes('banner')),
        `ignore を外しても ${browser} で帯の下の見出しを数えていない ${JSON.stringify(noIgnore.results.filter(x => x.browser === browser), null, 1)}`);
    }

    // 宣言が足りなければ確かめない（2 にする）
    await assert.rejects(check({pages: [{...page(url), ignore: [{selector: '#banner'}]}]}), /ignore に理由/);
    await assert.rejects(check({pages: [{...page(url), viewports: [{width: 800, height: 900}]}]}), /viewports/);
    await assert.rejects(check({pages: [{...page(url), allow: [{check: 'hidden', selector: '#cap'}]}]}), /理由/);
  } finally { await new Promise(r => server.close(r)); }
});

// 遅い機械の見逃し（GitHub の Mac で落ちた件）。画面の書き換えを控える間を、わざと空ける
test('画面の書き換えが遅くても、一瞬消えた物を見逃したまま合格にしない', {timeout: 360000}, async () => {
  const slow = '<script>{const raf = requestAnimationFrame; window.requestAnimationFrame = f => raf(() => setTimeout(() => raf(f), 400));}</script>';
  // 本当に処理が詰まる形。動きが 200ms まで進んだら、消えて戻る所をまたいで 200ms 止める
  const stall = "<script>{const go = () => { const a = document.getElementById('img').getAnimations()[0]; if (a && a.currentTime >= 200) { const end = performance.now() + 200; while (performance.now() < end); } else requestAnimationFrame(go); }; requestAnimationFrame(go);}</script>";
  const img = (css, more = '') => `<style>${css}</style><p>本文</p><div id="wrap"><img id="img" src="${IMG}" alt=""></div>${more}`;
  const blink = '@keyframes k{0%{opacity:1}50%{opacity:0}100%{opacity:1}}';
  const short = '@keyframes k{0%{opacity:1}20%,80%{opacity:0}100%{opacity:1}}';
  // 画像が見えたあとの控えから 100ms あとに `js`。読み込みの速さで、控えと重なったり重ならなかったりしないようにする
  const after = js => slow.replace('raf(f), 400', 'raf(t => { f(t); if (document.readyState === "complete" && !window.done && ++window.seen > 2) { window.done = true; setTimeout(() => {' + js + '}, 100); } }), 400').replace('<script>', '<script>window.seen = 0;');
  const toggle = ms => after(`const s = document.getElementById('img').style; s.opacity = 0; setTimeout(() => { s.opacity = 1; }, ${ms});`);
  const late = css => after(`document.getElementById('img').style.animation = '${css}';`);
  // 書き換えの控えには触らず、ページの処理だけを詰まらせる（`w` ms の処理のあとに `js`、続けて 400ms）。いつも隠れていて、一度も消えない
  const busy = ms => `{const e = performance.now() + ${ms}; while (performance.now() < e);}`;
  // 詰まり始めるまでは書き換えを続ける。遅い機械で描く番が遅れても、始まる前を「落ち着いた」と読ませない
  const jam = js => `<script>addEventListener('load', () => {const live = setInterval(() => document.body.toggleAttribute('data-live'), 40); setTimeout(() => requestAnimationFrame(() => {clearInterval(live); setTimeout(() => {}, 0); ${busy(30)} ${js}; setTimeout(() => ${busy(400)}, 0);}), 300);});</script>`;
  const fade = '@keyframes f{from{opacity:0}to{opacity:1}}', enter = "document.getElementById('img').classList.add('in')";
  const pages = {
    '詰まる間に始まる transition': ['ok', img('#img{opacity:0;transition:opacity .4s}#img.in{opacity:1}', `<script>addEventListener('load', () => {setTimeout(() => ${enter}, 250); let i = 0; const go = () => {${busy(150)} if (++i < 8) setTimeout(go, 0);}; setTimeout(go, 200);});</script>`)],
    '詰まる間に始まる淡い出（fill なし）': ['ok', img(`${fade} #img{opacity:0}#img.in{opacity:1;animation:f .3s ease}`, jam(enter))],
    '詰まる間に始まる淡い出（forwards）': ['ok', img(`${fade} #img{opacity:0}#img.in{animation:f .3s ease forwards}`, jam(enter))],
    '詰まる間に始まる淡い出（both）': ['ok', img(`${fade} #img{opacity:0}#img.in{animation:f .3s ease both}`, jam(enter))],
    '詰まる間に足した画像の淡い出': ['ok', img(`${fade} .n{animation:f .3s ease}`, jam("const c = document.getElementById('img').cloneNode(); c.id = 'n'; c.className = 'n'; document.getElementById('wrap').append(c)"))],
    // 読み込みが遅い画面（絵が 600ms 遅れて届く）。静かになったかを、読み込みの前から数えると、出てくる前を読む（GitHub の Mac で落ちた件）
    '遅い読み込みのあとの淡い出': ['ok', img(`${fade} #img{opacity:0}#img.in{animation:f .3s ease both}`, `<img src="/slow" alt="" width="1" height="1"><script>addEventListener('load', () => setTimeout(() => ${enter}, 250));</script>`)],
    // 落ち着いたと見たあと、読む前に始まる淡い出。書体の状態を聞かれた時（読む直前）に始める
    '読む直前に始まる淡い出': ['ok', img(`${fade} #img{opacity:0}#img.in{animation:f .3s ease .2s both}`, `<script>{const get = Object.getOwnPropertyDescriptor(FontFaceSet.prototype, 'status').get; Object.defineProperty(FontFaceSet.prototype, "status", {configurable: true, get() { if (!window.done) { window.done = true; ${enter}; } return get.call(this); }});}</script>`)],
    '控えの間に始まる淡い出（fill なし）': ['ok', img(`${fade} #img{opacity:0}#img.in{opacity:1;animation:f .3s ease}`, after(enter))],
    '遅れて始まる淡い出（forwards だけ）': ['ok', img(`${fade} #img{opacity:0;animation:f .2s .3s forwards}`, slow)],
    '見えている画像に、淡い出を掛け直す': ['flash', img(`${fade} #img.in{animation:f .3s ease}`, after(enter))],
    '処理が詰まる間に消える': ['flash', img(`${blink} #img{animation:k .6s linear both}`, stall)],
    '控えの間に消える': ['flash', img(`${blink} #img{animation:k .6s linear .1s both}`, slow)],
    '親が消える': ['flash', img(`${blink} #wrap{animation:k .6s ease-in-out .1s both}`, slow)],
    '控えの間に始まって終わる': ['flash', img(`${short} #img{animation:k .15s linear .5s}`, slow)],
    '控えのあとに足されて、次の控えの前に終わる': ['flash', img(short, late('k .15s linear both'))],
    '見えなくする指定で消える': ['flash', img('@keyframes k{0%,40%{visibility:visible}41%,60%{visibility:hidden}61%,100%{visibility:visible}} #img{animation:k .6s linear .1s both}', slow)],
    'タイマーで消して戻す': ['unsure', img('', toggle(80))],
    'ふつうに出てくる': ['ok', img('@keyframes k{from{opacity:0}to{opacity:1}} #img{animation:k .3s ease-out both}', slow)],
    '薄くなるだけ': ['ok', img('@keyframes k{0%{opacity:1}50%{opacity:.3}100%{opacity:1}} #img{animation:k .6s linear both}', slow)],
    '消えたまま待ってから出る': ['ok', img('@keyframes k{0%,60%{opacity:0}100%{opacity:1}} #img{animation:k .6s linear both}', slow)],
    '濃さの変わらない動き': ['ok', img('@keyframes k{to{transform:translateX(20px)}} #img{animation:k .6s linear both}', late('k .1s linear'))],
  };
  const names = Object.keys(pages);
  await serve(Object.fromEntries(names.map((n, i) => ['/' + i, pages[n][1]])), async url => {
    const run = allow => check({...common, jobs: 2, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two, allow}))});
    const wrong = [];
    each(await run(), (rows, browser) => {
      for (const name of names) {
        const mine = rows.filter(r => r.name === name), flash = mine.filter(r => r.check === 'flash').length, unsure = mine.filter(r => r.status === 'unverified' && /^一瞬消えたかを確かめられません: #img/.test(r.why)).length;
        const want = {flash: [2, 0], unsure: [0, 2], ok: [0, 0]}[pages[name][0]], other = mine.filter(r => r.status === 'failed' && r.check !== 'flash').length;
        if (flash !== want[0] || unsure !== want[1] || other || mine.filter(r => r.status === 'checked').length !== 2) wrong.push(`${browser} ${name}: ${JSON.stringify(mine)}`);
      }
    });
    each(await run([{check: 'flash', selector: '#img', why: '点滅する見本'}]), (rows, browser) => wrong.push(...rows.filter(r => r.status !== 'checked').map(r => `${browser} 許したのに止まった: ${JSON.stringify(r)}`)));
    assert.deepEqual(wrong, []);
  });
});

// ── #233・#218・#232・#217 ──
// 見本を全件見てから、違った物をまとめて出す。最初の1件で止めると、後ろの見本の違いが、そこを直すまで分からない
function every(list, look) {
  const wrong = [];
  for (const x of list) try { look(x); } catch (e) { wrong.push(e.message); }
  assert.deepEqual(wrong, []);
}

async function serve(pages, run) {
  const server = createServer((req, res) => {
    if (req.url === '/slow') { setTimeout(() => { res.setHeader('content-type', 'image/svg+xml'); res.end('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"><rect width="1" height="1"/></svg>'); }, 600); return; }
    const hit = pages[req.url];
    res.statusCode = Array.isArray(hit) ? hit[0] : hit === undefined ? 404 : 200;
    res.setHeader('content-type', 'text/html; charset=utf-8');
    res.end(`<!doctype html><meta charset="utf-8"><style>body{margin:0;font:16px/24px sans-serif} p{margin:0} .box{position:relative;width:200px;height:40px} .cover{position:absolute;inset:0}</style>${Array.isArray(hit) ? hit[1] : hit ?? '<p>ありません</p>'}`);
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  try { return await run(`http://127.0.0.1:${server.address().port}`); }
  finally { server.closeAllConnections(); await new Promise(r => server.close(r)); }
}
const two = [{width: 800, height: 600}, {width: 800, height: 500}];
const common = {chromiumChannel: process.env.HARNESS_TEST_CHROME_CHANNEL, settleMs: 4000};
const each = (report, fn) => every(['chromium', 'webkit'], browser => fn(report.results.filter(r => r.browser === browser), browser));

test('意図した作りは数えず、型ごとの件数を出す。本物は残る（#233）', {timeout: 360000}, async () => {
  const page = `<style>
.tip{opacity:0} .host:hover .tip{opacity:1}
.skip{visibility:hidden} .host:focus-within .skip{visibility:visible}
@media (hover:hover){ .nest{ & .deep{opacity:0} &:hover .deep{opacity:100%} } }
.btn{opacity:0} .btn:hover{opacity:1}
.dim{opacity:0} .host:hover .dim{opacity:.5}
</style>
<h2 id="tight" style="margin:0 0 20px;font-size:40px;line-height:30px;width:300px">行の高さ</h2>
<h2 id="tall" style="margin:0 0 90px;font-size:40px;line-height:30px;width:300px;height:30px">高さを決めた枠に<br>二行目が入る</h2>
<div class="box"><p id="label" style="pointer-events:none;position:absolute;z-index:2">押せない札</p><div class="cover" style="background:#fff"></div></div>
<div class="box"><p id="under-input">透明な入力欄</p><input class="cover" style="opacity:0"></div>
<div class="box"><p id="under-link">カード全体のリンク</p><a class="cover" href="#x"></a></div>
<div class="box"><p id="under-fade">押せない薄い飾り</p><i class="cover" style="pointer-events:none;background:rgba(0,0,0,.2)"></i></div>
<div class="box"><p id="under-wall">押せない壁の下</p><i class="cover" style="pointer-events:none;background:#fff"></i></div>
<div class="box"><p id="under-pseudo">塗った飾りの下</p><style>#veil::after{content:"";position:absolute;inset:0;background:#fff}</style><b id="veil" class="cover"></b></div>
<div class="box"><p id="under-value">字の入った入力欄</p><input class="cover" value="入力済みの長い文字です入力済み" style="background:none;border:0;padding:0;font:inherit;height:24px"></div>
<div style="position:relative;height:40px"><div style="width:200px;overflow-x:auto;white-space:nowrap"><span style="display:inline-block;width:260px">最初の項目</span><span id="beyond">枠の外の項目</span></div>
<div style="position:absolute;left:210px;top:0;width:300px;height:40px;background:#eee"></div></div>
<div class="host"><p class="tip" id="tip">重ねると出る</p><p class="skip" id="skip">入ると出る</p><a href="#x">入れる物</a><p class="dim" id="dim">薄くしか出ない</p></div>
<div class="nest"><p class="deep" id="deep">入れ子の規則</p></div>
<p class="btn" id="btn">自分の hover だけ</p>`;
  await serve({'/': page}, async url => {
    each(await check({...common, pages: [{url: url + '/', viewports: [{width: 800, height: 900}, {width: 800, height: 800}]}]}), (rows, browser) => {
      const bad = rows.filter(r => r.status === 'failed').map(r => `${r.check} ${r.target}`), say = `${browser} ${JSON.stringify(rows)}`;
      assert.deepEqual([...new Set(bad)].sort(), ['hidden #btn', 'hidden #dim', 'occluded #under-pseudo', 'occluded #under-value', 'occluded #under-wall', 'spill #tall'], say);
      const checked = rows.filter(r => r.status === 'checked');
      assert.equal(checked.length, 2, say);
      // WebKit は、行からはみ出た字を中身の高さに入れないので、行の高さの型は Chromium だけに出る
      for (const r of checked) assert.deepEqual(r.passed, {...(browser === 'chromium' ? {'行の高さによる縦のはみ出し': 1} : {}), '何も塗っていない物の下': 2, '押せない薄い飾りの下': 1, 'スクロール枠の外': 1, 'hover・focus で出る物': 3}, say);
      // 件数だけでなく、名前も出る
      for (const r of checked) for (const [k, n] of Object.entries(r.passed)) assert.ok(new Set(r.passedNames[k].map(name => name.split('（')[0])).size >= 1 && new Set(r.passedNames[k].map(name => name.split('（')[0])).size <= n, say);
      for (const r of checked) assert.ok(r.passedNames['押せない薄い飾りの下'].join() === '#under-fade（i.cover 濃さ 20%）' && r.passedNames['hover・focus で出る物'].includes('#tip（hover）') && r.passedNames['hover・focus で出る物'].includes('#skip（focus）'), say);
    });
  });
});

test('字の上に透明な層が載っただけのボタンと、省略記号で切った1行は止めず、本当に隠れる字・重なる行は止める', {timeout: 720000}, async () => {
  // ボタンは白い背景を持つ。層（::before）が字の上に当たっても、ボタン自身の背景は字の後ろにある
  const button = (layer, css = '', text = '<span id="t">一覧を見る</span>', more = '') => `<style>#b{position:relative;display:inline-block;background:#fff;border:0;padding:8px 16px;font:inherit;${css}} #b::before{content:"";position:absolute;inset:0;${layer}}${more}</style><button id="b">${text}</button>`;
  const line = (css, text = '枠の幅に入り切らないので、終わりが点々になる長い題名の文字列です') => `<p id="t" style="width:160px;overflow:hidden;text-overflow:ellipsis;${css}">${text}</p>`;
  const bad = {
    '塗った層': ['occluded', button('background:#fff')], '半分より濃い層': ['occluded', button('background:rgba(255,255,255,.95)')],
    '太い内側の影の層': ['occluded', button('box-shadow:inset 0 0 0 40px #fff')], '後から載る塗った層': ['occluded', button('', '', undefined, '#b::after{content:"";position:absolute;inset:0;background:#fff}')],
    '層は透明で、字が背景の後ろ': ['occluded', '<div style="position:relative;z-index:0">' + button('', 'position:static', '<span id="t" style="position:relative;z-index:-1">一覧を見る</span>') + '</div>'],
    '層のほかに、別の箱が隠す': ['occluded', '<div style="position:relative;width:200px">' + button('') + '<i style="position:absolute;inset:0;background:#fff"></i></div>'],
    '省略した長い題名を隠す箱': ['occluded', `<div style="position:relative;width:160px">${line('white-space:nowrap', '枠の幅に入り切らない題名の文字列'.repeat(5))}<i style="position:absolute;inset:0;background:#fff"></i></div>`],
    '省略した題名の右半分を隠す箱': ['occluded', `<div style="position:relative;width:160px">${line('white-space:nowrap')}<i style="position:absolute;inset:0 0 0 50px;background:#fff"></i></div>`],
    '枠が低くて読めない省略した題名': ['occluded', `<div style="height:8px;overflow:auto">${line('white-space:nowrap')}</div>`],
    // スクロール枠の左は、送っても戻せない。省略の指定があっても、枠の外へはみ出した字は読めない
    'スクロール枠の左へはみ出した省略した題名': ['occluded', `<div style="width:200px;overflow:auto">${line('white-space:nowrap;margin:0 0 0 -60px')}</div>`],
    'スクロール枠の左へはみ出した、省略の起きない短い題名': ['occluded', `<div style="width:200px;overflow:auto">${line('white-space:nowrap;margin:0 0 0 -60px', '短い題名の文字')}</div>`],
    // WebKit は、中央寄せでも左端まで送れて読める（2026-12-26 に Chromium 153 と WebKit 26.6 で送って確かめた。#252）
    '中央寄せの横送りで、左端が戻せない題名': ['occluded', `<div style="width:300px;overflow-x:auto;display:flex;justify-content:center"><div style="flex:none">${line('white-space:nowrap;margin:0', '一番目の見出し')}</div>${'<div style="flex:none;width:120px">見出し</div>'.repeat(2)}</div>`, 'chromium'],
    '幅の潰れたスクロール枠の省略した題名': ['occluded', `<div style="width:6px;overflow-x:auto">${line('white-space:nowrap')}</div>`],
    '折り返して重なる行': ['spill', line('line-height:8px')], '高さ0の行': ['spill', line('line-height:0;overflow:visible;margin:20px 0')],
  };
  const good = {
    '透明な層': button(''), '縁の細い線の層': button('box-shadow:inset 0 0 0 .5px #333;border-radius:999px'), '位置を決めた字': button('', '', '<span id="t" style="position:relative">一覧を見る</span>'), '前に出した字と塗った層': button('background:#ddd', 'z-index:0', '<span id="t" style="position:relative;z-index:1">一覧を見る</span>'),
    '背景の後ろの塗った層': '<div style="position:relative;z-index:0">' + button('background:#ddd;z-index:-1', 'z-index:auto;background:none') + '</div>',
    '枠線のあるボタン': button('', 'border:1px solid #333'), '箇条書きの項目': '<ul style="margin:0;padding:0 0 0 24px"><li style="position:relative;background:#fff"><span id="t">項目の文字</span><style>li::before{content:"";position:absolute;inset:0}</style></li></ul>',
    '1行で切った文': line('white-space:nowrap'), '枠より少しだけ長い文': line('white-space:nowrap;width:150px', '十文字とすこしの題名'), '右から左の文': line('white-space:nowrap;direction:rtl'),
    // 切る前の長さが、隣の列や枠の外まで届く
    '隣の列がある省略した題名': `<div style="display:flex">${line('white-space:nowrap;flex:none', '枠の幅より少し長い題名の文字列')}<ul style="margin:0;padding:0;list-style:none;position:relative;background:#fff;width:200px"><li>隣の列の題名の文字</li></ul></div>`,
    '隣の列がある、中のリンクごと切った題名': `<div style="display:flex">${line('white-space:nowrap;flex:none', '<a href="#">枠の幅より少し長い題名の文字列</a>')}<div style="position:relative;background:#fff;width:200px">隣の列の題名の文字</div></div>`,
    'スクロール枠の右端の省略した題名': `<div style="width:170px;overflow:auto">${line('white-space:nowrap', '枠の幅より少し長い題名の文字列')}</div>`,
    '横へ送れば読める省略した題名': `<div style="width:200px;overflow-x:auto"><div style="width:500px"><div style="margin-left:120px">${line('white-space:nowrap')}</div></div></div>`,
    '縮めて出したスクロール枠の省略した題名': `<div style="width:200px;overflow-x:auto;transform:scale(.8);transform-origin:0 0">${line('white-space:nowrap')}</div>`,
    '中のリンクごと切った文': line('white-space:nowrap', '<a href="#">枠の幅に入り切らない</a>ので、終わりが点々になる長い題名'),
  };
  const names = [...Object.keys(bad), ...Object.keys(good)];
  await serve(Object.fromEntries(names.map((n, i) => ['/' + i, bad[n]?.[1] ?? good[n]])), async url => {
    each(await check({...common, jobs: 4, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two}))}), (rows, browser) => {
      every(names, name => {
        const mine = rows.filter(r => r.name === name), hits = mine.filter(r => r.status === 'failed'), say = `${browser} ${name} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.status === 'checked').length, 2, say);
        if (bad[name] && (bad[name][2] ?? browser) === browser) assert.ok(hits.filter(r => r.check === bad[name][0] && r.target === '#t').length >= 2, say);
        // 中のリンクだけが枠で切れている指摘（clipped）は、この試験の対象の外
        else assert.deepEqual(hits.filter(r => !(r.check === 'clipped' && r.target === 'a')), [], say);
      });
    });
  });
});

test('字の重なり・枠線・影・疑似要素の字は、塗っている物として数える（#233 の監査）', {timeout: 540000}, async () => {
  const over = (style, inside = '', tag = 'p') => `<${tag} style="position:absolute;left:0;top:0;${style}">${inside}</${tag}>`;
  const box = (more, text = '下になる文字の列です') => `<div class="box" style="width:300px;height:80px"><p id="t">${text}</p>${more}</div>`;
  const bad = {
    '短い字': box(over('', '値段'), 'とても長い見出しの文字がここに入ります'),
    '半行ずれた字': box('<div class="cover" style="padding-top:10px">ずれて重なる説明の文</div>'),
    '2行目に短い字': box(over('top:30px;width:200px', '980円'), '長い商品名が二行に折り返した場合の題名の表示').replace('id="t"', 'id="t" style="width:200px"'),
    '太い枠線': box(over('width:300px;height:0;border-top:24px solid #000', '', 'div')),
    '上下の枠線': box(over('width:300px;height:24px;box-sizing:border-box;border:10px solid #333', '', 'div')),
    '内側の影': box('<div class="cover" style="box-shadow:inset 0 0 0 40px #fff"></div>'),
    '疑似要素の字': '<style>#v::after{content:"売り切れました売り切れ"}</style>' + box('<b id="v" class="cover"></b>'),
    '疑似要素の短い字': '<style>#v::after{content:"新着"}</style>' + box('<b id="v" class="cover"></b>', 'とても長い見出しの文字がここに入ります'),
    '押せない濃い幕': box('<i class="cover" style="pointer-events:none;background:rgba(255,255,255,.94)"></i>'),
    '枠に切られた残りの字': box('<div style="position:absolute;left:0;top:0;width:40px;overflow:hidden"><p style="width:300px;white-space:nowrap">切られた残りが左の端に重なる字</p></div>', 'とても長い見出しの文字がここに入ります'),
    '箱の無い要素の字': box('<div class="cover"><span style="display:contents">上に乗る文字</span></div>'),
  };
  const good = {
    '詰めた行': '<p id="t" style="line-height:16px">上の行の文字 gjpqy</p><p style="line-height:16px">下の行の文字 ABCDl</p>',
    '字の箱だけが重なる行': '<div style="font:40px/34px sans-serif"><p id="t">acemnorsuvwxz</p><p>acemnorsuvwxz</p></div>',
    '細い枠線と影': box('<div class="cover" style="border:2px solid #333;box-shadow:inset 0 0 4px 1px #000"></div>'),
    '疑似要素は別の所': '<style>#v::after{content:"新着";position:absolute;right:0;bottom:0;background:#fff}</style>' + box('<b id="v" class="cover"></b>', '短い'),
    '字の色が透明': box(over('color:transparent', '見えない字が重なる')),
    '枠に切られた字': box('<div style="position:absolute;left:0;top:30px;width:200px;height:24px;overflow:hidden"><p style="position:relative;top:-30px">切られて見えない</p></div>'),
    '閉じた折りたたみ': '<details><summary id="t">開く</summary><p>中の文</p></details><p>すぐ下の文</p>',
  };
  const all = {...bad, ...good}, names = Object.keys(all);
  await serve(Object.fromEntries(names.map((n, i) => ['/' + i, all[n]])), async url => {
    each(await check({...common, jobs: 4, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two}))}), (rows, browser) => {
      every(names, name => {
        const mine = rows.filter(r => r.name === name), hits = mine.filter(r => r.status === 'failed'), say = `${browser} ${name} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.status === 'checked').length, 2, say);
        // クリップの試験だけは、切られた字そのものが clipped になる（重なりには数えない）
        if (name in bad) assert.equal(hits.filter(r => r.check === 'occluded' && r.target === '#t').length, 2, say);
        else assert.ok(!hits.some(r => r.check === 'occluded') && (name === '枠に切られた字' || !hits.some(r => r.check !== 'spill')), say);
      });
    });
  });
});

test('絵の線・潰れたスクロール枠・重なった行・shadow DOM を見分け、よく似た正しい画面は通す（#233 の再監査）', {timeout: 720000}, async () => {
  const box = (more, text = '選ぶ欄の長い文字の列', css = '') => `<div class="box" style="width:300px;height:40px;${css}"><p id="t" style="white-space:nowrap;display:inline-block">${text}</p>${more}</div>`;
  const svg = (left, inner, css = '') => `<svg style="position:absolute;left:${left}px;top:0;${css}" width="24" height="24" viewBox="0 0 24 24">${inner}</svg>`;
  const arrow = '<path d="M6 9l6 6 6-6" fill="none" stroke="#000" stroke-width="2"/>', glass = '<circle cx="11" cy="11" r="7" fill="none" stroke="#000" stroke-width="2"/><path d="M16 16l5 5" stroke="#000" stroke-width="2"/>';
  const list = (css, n = 3, first = '') => `<div style="overflow-y:auto;${css}"><p id="t" style="${first}">一覧の一行目の文</p>${'<p>続きの行の文</p>'.repeat(n)}</div>`;
  const shadow = (inner, mode = 'open') => box('<x-b class="cover"></x-b>') + `<script>customElements.define('x-b', class extends HTMLElement { connectedCallback() { this.attachShadow({mode: '${mode}'}).innerHTML = '${inner}'; } })</script>`;
  const bad = {
    '矢印が字の真ん中': ['occluded', box(svg(68, arrow))], '矢印が字の端': ['occluded', box(svg(110, arrow))], '拡大鏡が字の上': ['occluded', box(svg(60, glass))],
    '塗った絵': ['occluded', box(svg(60, '<rect width="24" height="24" fill="#fff"/>'))], '使い回しの絵': ['occluded', box(svg(60, `<defs><g id="a">${arrow}</g></defs><use href="#a"/>`))],
    '内側に引いた線': ['occluded', box('<div class="cover" style="outline:20px solid #000;outline-offset:-20px"></div>')],
    '高さ0の枠': ['occluded', `<div style="display:flex;flex-direction:column;height:60px">${list('flex:1 1 0;min-height:0')}<p style="flex:none;height:60px">合計の表示</p></div>`], '高さ10pxの枠': ['occluded', list('height:10px')],
    '幅0の枠': ['occluded', '<div style="display:flex;width:300px"><div style="flex:1 1 0;min-width:0;overflow:auto;white-space:nowrap"><p id="t">表の文字の列です</p></div><div style="flex:none;width:300px">右の列の文字</div></div>'],
    '届かない上': ['occluded', '<p>見出し</p><p>見出し</p>' + list('height:48px', 3, 'margin-top:-24px')], '中央そろえの高い窓': ['occluded', `<p>見出し</p><p>見出し</p><p>見出し</p><div style="height:100px;overflow:auto;display:flex;align-items:center"><div style="flex:none"><p id="t">窓の題</p>${'<p>本文</p>'.repeat(6)}</div></div>`],
    '中の枠は動くが外で届かない': ['occluded', `<div style="height:10px;overflow:auto">${list('height:48px')}</div>`],
    '低い行': ['spill', '<p id="t" style="width:160px;line-height:8px">長い文章が三行に折り返して自分の行どうしが重なる文章です</p>'], '単位の書き間違い': ['spill', '<p id="t" style="width:160px;line-height:1.6px;margin:20px 0">長い文章が三行に折り返して自分の行どうしが重なる文章です</p>'],
    '低い行の中のリンク': ['spill', '<p id="t" style="width:160px;line-height:8px"><a href="#">長い文章が三行に折り返して</a><b>自分の行どうしが重なる文章です</b></p>'],
    '影の中の箱': ['occluded', shadow('<div style="height:40px;background:#fff"></div>')], '影の中の字': ['occluded', shadow('<span style="font:16px/24px sans-serif">上に乗る文字の列です</span>')],
    '影の中の短い字': ['occluded', shadow('<span style="font:16px/24px sans-serif">値段</span>')], '縮小した枠': ['occluded', `<div style="transform:scale(.5);transform-origin:0 0">${list('height:12px;font-size:32px;line-height:1')}</div>`],
    '親の背景の後ろ': ['occluded', '<div style="position:relative;z-index:0"><div style="background:#fff;height:40px"><p id="t" style="position:relative;z-index:-1">後ろの文字</p></div></div>'],
    '画面全体の hover': ['hidden', '<style>#t{opacity:0} body:hover #t{opacity:1}</style><p id="t">本文</p>'],
  };
  const good = {
    '字の右の矢印': box(svg(200, arrow)), '矢印の空いた所だけが重なる': box(svg(60, '<path d="M6 21l6 2 6-2" fill="none" stroke="#000"/>')), '透明な絵': box(svg(60, '<rect width="24" height="24" fill="transparent"/>')),
    '透明な塗りと、字の外の線': box(svg(60, '<rect width="24" height="24" fill="#0000" stroke="#000" transform="translate(0 0)" stroke-width="0"/>')), '字の下に引いた絵の背景': `<div class="box">${svg(0, '<rect width="24" height="24" fill="#eee"/>')}<p id="t" style="position:relative">上の字</p></div>`,
    '図の細い目盛り線': box('<svg style="position:absolute;left:0;top:0" width="300" height="40"><path d="M0 1H300" stroke="#ccc"/><path d="M0 38H300" stroke="#ccc"/></svg>'), 'ボタンの中の絵': '<button style="display:flex;align-items:center;gap:4px"><span id="t">開く</span><svg width="24" height="24" viewBox="0 0 24 24">' + arrow + '</svg></button>',
    '選んだ印の線': box('<div class="cover" style="outline:2px solid #000;outline-offset:-2px"></div>'),
    'ふつうの一覧': list('height:48px') + '<p>下の文</p>', '1行だけ見える一覧': list('height:24px') + '<p>下の文</p>', '下から並ぶ会話': '<div style="height:60px;background:#eee">上の帯</div><div style="height:48px;overflow-y:auto;display:flex;flex-direction:column-reverse"><p>三</p><p>二</p><p id="t">一</p></div><p>下の文</p>',
    '右から左の表': '<div dir="rtl" style="width:120px;overflow-x:auto;white-space:nowrap"><p id="t" style="width:max-content">とても長い表の見出しの文字が続いています</p></div>', '横に長い表': '<div style="width:120px;overflow-x:auto"><div style="display:flex;width:max-content"><p>一列目の字の列</p><p>二列目の字の列</p><p id="t">三列目の字の列</p></div></div><p>下</p>',
    '二重の枠': `<div style="height:60px;overflow:auto"><p>上</p><p>上</p><p>上</p>${list('height:48px')}</div><p>下</p>`,
    '詰めた見出し': '<p id="t" style="width:160px;font-size:32px;line-height:29px">見出しの大きな字</p>', '行数で切った文': '<p id="t" style="width:160px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden">長い文章が何行にも折り返して、二行で切れて点々が付く文章です。まだまだ続きます</p>',
    '上付きと読み仮名': '<p id="t" style="width:200px">面積は 10m<sup>2</sup> で<ruby>漢字<rt>かんじ</rt></ruby>の読み仮名が付いた文です</p>',
    '縮小したふつうの枠': `<div style="transform:scale(.5);transform-origin:0 0">${list('height:60px')}</div>`, '影の中の閉じた字': shadow('<details><summary></summary>閉じた中の字</details>').replace('class="cover"', 'style="position:absolute;left:0;top:0;width:200px;opacity:0"'),
    '影の中は別の所': shadow('<div style="position:absolute;left:250px;width:9px;height:9px;background:#000"></div>'), '透明な親の後ろ': '<div style="position:relative;z-index:0"><div style="height:40px"><p id="t" style="position:relative;z-index:-1">後ろの文字</p></div></div>',
    '札の hover': '<style>#t{opacity:0} .card:hover #t{opacity:1}</style><div class="card" style="height:60px">札<p id="t">説明</p></div>',
  };
  const names = [...Object.keys(bad), ...Object.keys(good)], html = n => bad[n]?.[1] ?? good[n];
  await serve(Object.fromEntries(names.map((n, i) => ['/' + i, html(n)])), async url => {
    each(await check({...common, jobs: 4, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two}))}), (rows, browser) => {
      every(names, name => {
        const mine = rows.filter(r => r.name === name), hits = mine.filter(r => r.status === 'failed'), say = `${browser} ${name} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.status === 'checked').length, 2, say);
        if (bad[name]) assert.equal(hits.filter(r => r.check === bad[name][0] && r.target === '#t').length >= 2, true, say);
        else assert.deepEqual(hits, [], say);
      });
    });
  });
  // 読めなければならない要素: 行の一部を覆う帯・ぼかし・薄い字
  const line = (more, css = '') => `<div style="position:relative;width:780px"><p id="s" style="white-space:nowrap;${css}">${'出典の長い行の文字'.repeat(5)}</p>${more}</div>`, strip = (l, w) => `<div style="position:absolute;left:${l}%;top:0;width:${w}%;height:24px;background:#fff"></div>`;
  const lost = {'帯 5-22%': line(strip(5, 17)), '帯 49-67%': line(strip(49, 18)), '帯 30-34%': line(strip(30, 4)), 'ぼかし': line('', 'filter:blur(4px)'), '薄い字': line('', 'opacity:.08'), '薄い色': line('', 'color:rgba(0,0,0,.07)')}, fine = {'ふつう': line(''), '少し薄い': line('', 'opacity:.6'), '帯は字の外': line(strip(96, 4))};
  const all = {...lost, ...fine};
  await serve(Object.fromEntries(Object.keys(all).map((n, i) => ['/' + i, all[n]])), async url => {
    each(await check({...common, jobs: 4, pages: Object.keys(all).map((name, i) => ({name, url: `${url}/${i}`, viewports: two, visible: [{selector: '#s', at: 'load'}]}))}), (rows, browser) => {
      every(Object.keys(all), name => assert.equal(rows.some(r => r.name === name && r.check === 'unseen'), name in lost, `${browser} ${name} ${JSON.stringify(rows.filter(r => r.name === name))}`));
    });
  });
});

// 字の上下の寸法だけが違う、四角い字の小さな書体（自作）。GitHub の Linux と Mac では書体が違い、行の中の字の位置も箱の大きさも変わる。
// 手元の書体だけで確かめると、別の環境で判定が変わることに気づけない（2026-12-25 に GitHub の検査だけが落ちた）
const FONTS = {
  'Mac に近い': 'AAEAAAAMAIAAAwBAT1MvMnUj450AAAFIAAAAYGNtYXCsN7dcAAABsAAAANxnbHlm60frRQAAApQAAAA0aGVhZDGln2YAAADMAAAANmhoZWEHWgOuAAABBAAAACRobXR4BCQAPAAAAagAAAAGbG9jYQAaAA0AAAKMAAAABm1heHAABAAGAAABKAAAACBuYW1l8A8TigAAAsgAAABUcG9zdAADAAAAAAMcAAAAIHZoZWEF6AInAAADPAAAACR2bXR4BCQAPAAAA2AAAAAGAAEAAAABAAAwujhKXw889QADA+gAAAAA51MtzAAAAADnUy3MADz/ugOsAzQAAAADAAIAAAAAAAAAAQAAA3D/iAAAA+gAPAA8A6wAAQAAAAAAAAAAAAAAAAAAAAEAAQAAAAIABAABAAAAAAACAAAAAAAAAAAAAAAAAAAAAAADA+gBkAAFAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAgAAAAAAAAAAAAA/Pz8/AAAwRJV3A3D/iAAAA3AAeAAAAAAAAAAAAAAAAAAAACAAAAPoADwAPAAAAAAAAgAAAAMAAAAUAAMAAQAAABQABADIAAAALAAgAAQADDBEME0wVzBfMGswbjCBMJJOC06MUfpSF1knW1dlh2b4du5+JomLinCVd///AAAwRDBNMFcwXzBqMG4wgTCSTgpOjFH6UhdZJ1tXZYdm+HbufiaJi4pwlXf//8+9z7TPqs+iAADPk8+Az28AALF1rget6qbapKqaepkJiROB23Z2dZFqigABAAAAAAAAAAAAJAAAAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQABAAEAAQAAAA0AGgAAAAEAPP+6A6wDNAADAAAXESERPANwRgN6/IYAAQA8/7oDrAM0AAMAABcRIRE8A3BGA3r8hgAAAAQANgABAAAAAAABAAMAAAABAAAAAAACAAcAAwADAAEECQABAAYACgADAAEECQACAA4AEEJveFJlZ3VsYXIAQgBvAHgAUgBlAGcAdQBsAGEAcgADAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEAAAH0/gwAAAPoADwAMgO2AAAAAAAAAAAAAAAAAAAAAAABA+gAPAA8AAA=',
  'Linux に近い': 'AAEAAAAMAIAAAwBAT1MvMnXH41kAAAFIAAAAYGNtYXCsN7dcAAABsAAAANxnbHlm62/rbQAAApQAAAA0aGVhZDGln2YAAADMAAAANmhoZWEHigM6AAABBAAAACRobXR4BCQAPAAAAagAAAAGbG9jYQAaAA0AAAKMAAAABm1heHAABAAGAAABKAAAACBuYW1l8A8TigAAAsgAAABUcG9zdAADAAAAAAMcAAAAIHZoZWEF6AH/AAADPAAAACR2bXR4A/wAFAAAA2AAAAAGAAEAAAABAAAvEjoKXw889QADA+gAAAAA51MtzAAAAADnUy3MADz/kgOsA1wAAAADAAIAAAAAAAAAAQAAA6D/FAAAA+gAPAA8A6wAAQAAAAAAAAAAAAAAAAAAAAEAAQAAAAIABAABAAAAAAACAAAAAAAAAAAAAAAAAAAAAAADA+gBkAAFAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAgAAAAAAAAAAAAA/Pz8/AAAwRJV3A6D/FAAAA6AA7AAAAAAAAAAAAAAAAAAAACAAAAPoADwAPAAAAAAAAgAAAAMAAAAUAAMAAQAAABQABADIAAAALAAgAAQADDBEME0wVzBfMGswbjCBMJJOC06MUfpSF1knW1dlh2b4du5+JomLinCVd///AAAwRDBNMFcwXzBqMG4wgTCSTgpOjFH6UhdZJ1tXZYdm+HbufiaJi4pwlXf//8+9z7TPqs+iAADPk8+Az28AALF1rget6qbapKqaepkJiROB23Z2dZFqigABAAAAAAAAAAAAJAAAAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQABAAEAAQAAAA0AGgAAAAEAPP+SA6wDXAADAAAXESERPANwbgPK/DYAAQA8/5IDrANcAAMAABcRIRE8A3BuA8r8NgAAAAQANgABAAAAAAABAAMAAAABAAAAAAACAAcAAwADAAEECQABAAYACgADAAEECQACAA4AEEJveFJlZ3VsYXIAQgBvAHgAUgBlAGcAdQBsAGEAcgADAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEAAAH0/gwAAAPoABQACgPeAAAAAAAAAAAAAAAAAAAAAAABA+gAFAAUAAA=',
  '上下が 1.2': 'AAEAAAAMAIAAAwBAT1MvMnXr42EAAAFIAAAAYGNtYXCsN7dcAAABsAAAANxnbHlm62/rbQAAApQAAAA0aGVhZDGln2YAAADMAAAANmhoZWEHoAMsAAABBAAAACRobXR4BCQAPAAAAagAAAAGbG9jYQAaAA0AAAKMAAAABm1heHAABAAGAAABKAAAACBuYW1l8A8TigAAAsgAAABUcG9zdAADAAAAAAMcAAAAIHZoZWEF6AH/AAADPAAAACR2bXR4A/wAFAAAA2AAAAAGAAEAAAABAAAunjoWXw889QADA+gAAAAA51MtzAAAAADnUy3MADz/kgOsA1wAAAADAAIAAAAAAAAAAQAAA7b/BgAAA+gAPAA8A6wAAQAAAAAAAAAAAAAAAAAAAAEAAQAAAAIABAABAAAAAAACAAAAAAAAAAAAAAAAAAAAAAADA+gBkAAFAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAgAAAAAAAAAAAAA/Pz8/AAAwRJV3A7b/BgAAA7YA+gAAAAAAAAAAAAAAAAAAACAAAAPoADwAPAAAAAAAAgAAAAMAAAAUAAMAAQAAABQABADIAAAALAAgAAQADDBEME0wVzBfMGswbjCBMJJOC06MUfpSF1knW1dlh2b4du5+JomLinCVd///AAAwRDBNMFcwXzBqMG4wgTCSTgpOjFH6UhdZJ1tXZYdm+HbufiaJi4pwlXf//8+9z7TPqs+iAADPk8+Az28AALF1rget6qbapKqaepkJiROB23Z2dZFqigABAAAAAAAAAAAAJAAAAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQABAAEAAQAAAA0AGgAAAAEAPP+SA6wDXAADAAAXESERPANwbgPK/DYAAQA8/5IDrANcAAMAABcRIRE8A3BuA8r8NgAAAAQANgABAAAAAAABAAMAAAABAAAAAAACAAcAAwADAAEECQABAAYACgADAAEECQACAA4AEEJveFJlZ3VsYXIAQgBvAHgAUgBlAGcAdQBsAGEAcgADAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEAAAH0/gwAAAPoABQACgPeAAAAAAAAAAAAAAAAAAAAAAABA+gAFAAUAAA=',
  '上下が広い': 'AAEAAAAMAIAAAwBAT1MvMnbj5A0AAAFIAAAAYGNtYXCsN7dcAAABsAAAANxnbHlm62/rbQAAApQAAAA0aGVhZDGln2YAAADMAAAANmhoZWEIcgMGAAABBAAAACRobXR4BCQAPAAAAagAAAAGbG9jYQAaAA0AAAKMAAAABm1heHAABAAGAAABKAAAACBuYW1l8A8TigAAAsgAAABUcG9zdAADAAAAAAMcAAAAIHZoZWEF6AH/AAADPAAAACR2bXR4A/wAFAAAA2AAAAAGAAEAAAABAAArCjkKXw889QADA+gAAAAA51MtzAAAAADnUy3MADz/kgOsA1wAAAADAAIAAAAAAAAAAQAABIj+4AAAA+gAPAA8A6wAAQAAAAAAAAAAAAAAAAAAAAEAAQAAAAIABAABAAAAAAACAAAAAAAAAAAAAAAAAAAAAAADA+gBkAAFAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAgAAAAAAAAAAAAA/Pz8/AAAwRJV3BIj+4AAABIgBIAAAAAAAAAAAAAAAAAAAACAAAAPoADwAPAAAAAAAAgAAAAMAAAAUAAMAAQAAABQABADIAAAALAAgAAQADDBEME0wVzBfMGswbjCBMJJOC06MUfpSF1knW1dlh2b4du5+JomLinCVd///AAAwRDBNMFcwXzBqMG4wgTCSTgpOjFH6UhdZJ1tXZYdm+HbufiaJi4pwlXf//8+9z7TPqs+iAADPk8+Az28AALF1rget6qbapKqaepkJiROB23Z2dZFqigABAAAAAAAAAAAAJAAAAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQABAAEAAQAAAA0AGgAAAAEAPP+SA6wDXAADAAAXESERPANwbgPK/DYAAQA8/5IDrANcAAMAABcRIRE8A3BuA8r8NgAAAAQANgABAAAAAAABAAMAAAABAAAAAAACAAcAAwADAAEECQABAAYACgADAAEECQACAA4AEEJveFJlZ3VsYXIAQgBvAHgAUgBlAGcAdQBsAGEAcgADAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEAAAH0/gwAAAPoABQACgPeAAAAAAAAAAAAAAAAAAAAAAABA+gAFAAUAAA=',
};
test('書体の寸法が違っても、マウスが始めから左上に載っていても、同じ判定になる（GitHub の Linux で落ちた件）', {timeout: 720000}, async () => {
  const v = (css, text = '縦に書いた長い文字の列', more = '') => `<div class="box" style="height:200px"><p id="t" style="writing-mode:vertical-rl;height:180px;white-space:nowrap;${css}">${text}</p>${more}</div>`;
  const bar = (left, w = 2) => `<i id="v" style="position:absolute;left:${left}px;top:0;width:${w}px;height:180px;background:#d00"></i>`;
  const good = {
    '縦書き・行の高さ1': v('line-height:1'), '縦書き・行の高さ1.5・17px': v('line-height:1.5;font-size:17px', '縦に書いた文字'), '縦書きの傍線': v('line-height:1', undefined, bar(14)),
    '縮小した縦書き': `<div style="transform:scale(.5);transform-origin:0 0">${v('line-height:1')}</div>`,
    '詰めた見出し': '<p id="t" style="margin:20px 0;font-size:40px;line-height:30px;width:300px">詰めた見出し</p>',
    '枠の下の端で半分切れた行': '<div style="height:60px;overflow:auto"><p>上</p><p>上</p><p id="t">上</p><p>上</p></div><p>下</p>',
  };
  const bad = {
    '縦書きの真ん中の線': ['occluded', v('line-height:1', undefined, bar(7))], '縦書きの右の3分の1を覆う帯': ['occluded', v('line-height:1', undefined, bar(10, 6))],
    '見えている所が覆われた、半分切れた行': ['occluded', '<div class="box"><div style="height:60px;overflow:auto"><p>上</p><p>上</p><p id="t">上</p><p>上</p></div><i style="position:absolute;left:0;top:46px;width:40px;height:14px;background:#fff"></i></div>'],
    '見出しの下が切れている': ['unseen', '<p id="t" style="font-size:40px;line-height:30px;width:300px;clip-path:inset(0 0 40% 0)">詰めた見出し</p>'],
    '左上の、画面全体の hover': ['hidden', '<style>#t{opacity:0} body:hover #t{opacity:1}</style><p id="t">上</p>'],
  };
  const names = [...Object.keys(good), ...Object.keys(bad)], kinds = Object.keys(FONTS), pages = {}, list = [];
  for (const [f, font] of kinds.entries()) for (const [i, name] of names.entries()) {
    pages[`/${f}-${i}`] = `<style>@font-face{font-family:Box;src:url(data:font/ttf;base64,${FONTS[kinds[f]]})} body{font-family:Box,sans-serif}</style>` + (good[name] ?? bad[name][1]);
    list.push({f, i, name});
  }
  await atCorner(async () => {
    await serve(pages, async url => {
      const at = x => `${url}/${x.f}-${x.i}`;
      each(await check({...common, jobs: 4, pages: list.map(x => ({name: `${kinds[x.f]}・${x.name}`, url: at(x), viewports: two, visible: x.name.includes('hover') || x.name.includes('半分切れた') ? [] : [{selector: '#t', at: 'load'}]}))}), (rows, browser) => {
        every(list, x => {
          const mine = rows.filter(r => r.url === at(x)), hits = mine.filter(r => r.status === 'failed' && r.check !== 'spill'), say = `${browser} ${kinds[x.f]}・${x.name} ${JSON.stringify(mine)}`;
          assert.equal(mine.filter(r => r.status === 'checked').length, 2, say);
          if (good[x.name]) assert.deepEqual(hits, [], say); else assert.equal(hits.filter(r => r.check === bad[x.name][0] && r.target === '#t').length, 2, say);
        });
      });
    });
  });
  // あとから載り直しても、重ねると出る字を「見えている」にせず、重ねると動く物の間隔を測り違えない
  await serve({'/': bad['左上の、画面全体の hover'][1] + '<style>#b{margin-top:10px} html:hover #b{margin-top:40px}</style><div id="a">上</div><div id="b">下</div>'}, async url => {
    await everyCorner(() => check({...common, pages: [{url: url + '/', viewports: two, gaps: [{a: '#a', b: '#b', gap: 10}]}]}), ({results}) => {
      assert.equal(results.filter(r => r.check === 'hidden' && r.target === '#t').length, 4, JSON.stringify(results));
      assert.deepEqual(results.filter(r => r.check === 'gap' || r.status === 'unverified'), []);
    });
  });
  // マウスを外へ出せない画面は、重ねていないときの見え方を測れないので、合格にしない
  await serve({'/': bad['左上の、画面全体の hover'][1]}, async url => {
    const {results} = await atCorner(() => check({...common, pages: [{url: url + '/', viewports: two}]}), {stuck: true});
    const mine = results.filter(r => r.browser === 'chromium');
    assert.ok(mine.length === 2 && mine.every(r => r.status === 'unverified' && r.why.includes('マウスが画面の上に載ったまま')), JSON.stringify(mine));
  });
});

// 送れる向き・裏返し・拡大・縮小・背景の後ろの字・書体の上下の寸法・縦書きの端の線（#252・#253）。
// 値は [見本, 止まるはずの検査（null なら通る）, 書体]。ブラウザで実際の見え方が違う物は {chromium, webkit} で書く
test('枠を送れる向き・裏返し・縮小・背景の後ろの字・書体の寸法を、両方のブラウザで実際の見え方どおりに見る（#252・#253）', {timeout: 1200000}, async () => {
  const title = (css = '', text = '一番目の見出し') => `<p id="t" style="width:160px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;${css}">${text}</p>`, long = '枠の幅よりずっと長い題名の文字列が続きます'.repeat(3);
  const behind = (pseudo, layer, text = '<span id="t" style="position:relative;z-index:-1">一覧を見る</span>') => `<div style="position:relative;z-index:0"><style>#b{display:inline-block;background:none;border:0;padding:8px 16px;font:inherit}#b::${pseudo}{content:"";position:absolute;inset:0;z-index:-1;${layer}}</style><button id="b">${text}</button></div>`;
  const row = (css, more = 'flex:none;width:120px') => `<div style="width:300px;overflow-x:auto;display:flex;${css}"><div style="flex:none">${title()}</div>${`<div style="${more}">見出し</div>`.repeat(2)}</div>`;
  const frame = (css, inner) => `<p>上</p><div style="width:200px;overflow-x:auto;${css}">${inner}</div>`, wide = (left, w = 500) => `<div style="width:${w}px"><div style="margin-left:${left}px">${title()}</div></div>`;
  const press = (a, tag = 'button') => `<style>#b{position:relative;display:inline-block;background:#06c;color:#fff;border:0;padding:8px 16px;font:inherit}#b::after{content:"";position:absolute;inset:0;background:rgba(0,0,0,${a})}</style><${tag} id="b"><span id="t">申し込む</span></${tag}>`;
  const tate = (size, lh, x, w, more = '') => `<div style="position:relative;margin:20px;width:${size * lh}px;height:200px"><p id="t" style="writing-mode:vertical-rl;height:180px;white-space:nowrap;font-size:${size}px;line-height:${lh}">縦に書いた長い文字の列</p><i style="position:absolute;left:${x}px;top:0;width:${w}px;height:180px;background:#d00"></i>${more}</div>`;
  const head = (css, box = 'overflow:hidden;margin:20px', text = '設定をひらく') => `<div style="${box}"><h2 id="t" style="margin:0;font-size:40px;${css}">${text}</h2></div>`;
  const only = {chromium: 'occluded', webkit: null};
  const cases = {
    // #252-1
    '後ろへ下げた字と、その上の塗った層': [behind('after', 'background:#fff'), 'occluded'], '後ろへ下げた字の、そのまた後ろの層': [behind('before', 'background:#fff'), null], '後ろへ下げた字と、透明な層': [behind('after', ''), null],
    '後ろへ下げた親の中の字と、塗った層': [behind('after', 'background:#fff', '<span style="position:relative;z-index:-1"><b id="t">一覧を見る</b></span>'), 'occluded'],
    // #252-2。Chromium は左や上へ送れず、本当に読めない
    '中央寄せの横送り': [row('justify-content:center'), only], '右寄せの横送り': [row('justify-content:flex-end'), only],
    'grid の中央寄せ': ['<div style="width:300px;overflow-x:auto;display:grid;grid-template-columns:160px 160px 160px;justify-content:center"><div id="t">一番目の見出し</div><div>二</div><div>三</div></div>', only],
    '縦の中央寄せ': [`<div style="height:60px;margin-top:60px;overflow-y:auto;display:flex;flex-direction:column;justify-content:center"><p id="t" style="flex:none">一行目</p>${'<p style="flex:none">行</p>'.repeat(5)}</div>`, only],
    '余白で左へはみ出した題名': [`<div style="width:200px;overflow:auto">${title('margin:0 0 0 -60px')}</div>`, 'occluded'],
    // #252-3
    '180度回した枠の、左へはみ出した題名': [frame('transform:rotate(180deg)', wide(-60)), 'occluded'], '180度回した枠の、送れば読める題名': [frame('transform:rotate(180deg)', wide(120)), null],
    '180度回した、枠線の太い枠の右の端': [frame('transform:rotate(180deg);border-left:30px solid #ccc', wide(150, 360)), null], '左右を裏返した枠の、左へはみ出した題名': [frame('transform:scaleX(-1)', wide(-60)), 'occluded'],
    // #252-4・5
    '半分に縮めた長い題名の、左の切れ': [`<div style="width:100px;overflow-x:auto">${title('width:200px;transform:scale(.5);transform-origin:0 0;margin-left:-60px', long)}</div>`, 'occluded'],
    '半分に縮めた長い題名': [`<div style="width:120px;overflow-x:auto">${title('width:200px;transform:scale(.5);transform-origin:0 0', long)}</div>`, null],
    '縮めた、低くて読めない枠': [`<div style="height:11px;overflow:auto;transform:scale(.5);transform-origin:0 0">${title()}</div>`, 'occluded'], '広げた、1行ぶんの枠': [`<div style="height:20px;overflow:auto;transform:scale(2);transform-origin:0 0">${title('line-height:20px')}</div>`, null],
    // #253-1・2
    '上下の広い書体で、画面の上の端の見出し': [head('line-height:1.2', ''), null, '上下が広い'], '上下の広い書体で、縮めた縦書き': ['<div style="transform:scale(.5);transform-origin:0 0"><p id="t" style="writing-mode:vertical-rl;height:180px;line-height:1;white-space:nowrap">縦に書いた長い文字の列</p></div>', null, '上下が広い'],
    '画面の上に切れた見出し': [head('line-height:1.2', 'margin-top:-20px'), 'unseen', '上下が広い'], '縮めた、本当にはみ出す縦書き': ['<div style="transform:scale(.5);transform-origin:0 0"><p id="t" style="writing-mode:vertical-rl;height:60px;width:20px;line-height:1.2">縦に書いた長い文章が</p></div>', 'spill', '上下が広い'],
    '隠し枠の中の、行の高さ1の見出し': [head('line-height:1'), null, 'Mac に近い'], '隠し枠の中の、行の高さ1.1の見出し': [head('line-height:1.1', undefined, '縦に書いた字'), null, '上下が広い'],
    '隠し枠で上下が切れた見出し': [head('line-height:.7'), 'unseen', 'Mac に近い'], '隠し枠の上へずれた見出し': [head('line-height:1;margin-top:-12px', 'overflow:hidden;margin:20px;height:40px'), 'unseen', 'Mac に近い'],
    // #253-3。押せる物の外から覆う幕は、薄くても止める
    '押せるボタンの、薄い色の層': [press(.08), null], '押せるボタンの、濃い色の層': [press(.8), 'occluded'], '押せない見出しの、押せる薄い層': [press(.08, 'div'), 'occluded'],
    'ボタンを外から覆う、押せる薄い幕': ['<div class="box"><button><span id="t">申し込む</span></button><i class="cover" style="background:rgba(0,0,0,.2)"></i></div>', 'occluded'],
    // #253-5。字の幅の15%まで（箱が行の真ん中からずれる書体は、そのずれの分だけ広い）
    '縦書きの左の端に、2割かかる線': [tate(16, 1, -2, 5.5), 'occluded', 'Linux に近い'], '縦書きの右の端に、2割かかる線': [tate(20, 1, 16.4, 5), 'occluded', '上下が広い'], '縦書きの左の端の傍線': [tate(16, 1, -3, 5), null, 'Linux に近い'], '縦書きの右の端の傍線': [tate(16, 1, 14, 2), null, 'Linux に近い'],
  };
  const names = Object.keys(cases), face = f => f ? `<style>@font-face{font-family:Box;src:url(data:font/ttf;base64,${FONTS[f]})} body{font-family:Box,sans-serif}</style>` : '';
  await serve(Object.fromEntries(names.map((n, i) => ['/' + i, face(cases[n][2]) + cases[n][0]])), async url => {
    const pages = names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two, visible: /^(?:上下の広い|画面の上に|隠し枠)/.test(name) ? [{selector: '#t', at: 'load'}] : []}));
    each(await check({...common, jobs: 4, pages}), (rows, browser) => {
      every(names, name => {
        const mine = rows.filter(r => r.name === name), hits = mine.filter(r => ['failed', 'unverified'].includes(r.status)), want = cases[name][1]?.[browser] === undefined ? cases[name][1] : cases[name][1][browser], say = `${browser} ${name} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.status === 'checked').length, 2, say);
        if (want === null || typeof want === 'object') assert.deepEqual(hits, [], say); else assert.equal(hits.filter(r => r.check === want && r.target === '#t').length, 2, say);
      });
    });
  });
});

test('押せない閉じた部品の中に物が多くても、時間が中の物の数で延びない（#253）', {timeout: 600000}, async () => {
  const page = n => `<style>.c{display:inline-block;width:180px;height:60px;margin:2px}</style>${Array.from({length: 100}, (_, i) => `<div class="c"><p>札の文 ${i}</p></div>`).join('')}<x-c style="position:fixed;inset:0;pointer-events:none"></x-c><script>document.querySelector('x-c').attachShadow({mode:'closed'}).innerHTML='<div style="position:absolute;right:0;bottom:0;width:200px;height:40px;overflow:hidden">'+'<b style="display:block"><i>札</i></b>'.repeat(${n})+'</div>'</script>`;
  await serve({'/2': page(2), '/300': page(300)}, async url => {
    const time = async n => { const at = Date.now(), {results} = await check({...common, browsers: ['chromium'], pages: [{url: `${url}/${n}`, viewports: [{width: 1280, height: 900}, {width: 1280, height: 700}]}]}); return [Date.now() - at, results.filter(r => r.status === 'failed').length]; };
    const [few] = await time(2), [many, bad] = await time(300);
    assert.ok(many < few * 4, `中の物 4個 ${few}ms・600個 ${many}ms`);
    assert.equal(bad, 0);
  });
});

// 許す型ごとの表（#233）。`stop` は main（許しを入れる前）で止まり、いまも止まる欠陥。`why` は main で止まり、いまは通る「意図した作り」の説明。
// `more` は main では通っていて、いまは止まる物。**説明の無い差は1件も許さない**。
// 前の版と比べるとき: HARNESS_BASE_RENDER=<前の版の engine/web_render_check.mjs> node --test --test-name-pattern "許す型" attack/web_render_test.mjs
const ALLOWED = (() => {
  const box = (more, text = '下になる文字の列です', css = '') => `<div class="box" style="width:300px;height:40px;${css}"><p id="t" style="white-space:nowrap;display:inline-block">${text}</p>${more}</div>`;
  const link = (css, inside = '') => box(`<a class="cover" id="v" href="#x" style="${css}">${inside}</a>`), pseudo = css => `<style>#v::after{content:"";position:absolute;${css}}</style>` + link('');
  const list = (css, inside = '<p id="t">一覧の一行目の文</p>' + '<p>続きの行の文</p>'.repeat(3)) => `<p>見出し</p><p>見出し</p><div style="overflow-y:auto;${css}">${inside}</div>`;
  const veil = (n, a, css = 'pointer-events:none;') => box(`<i class="cover" style="${css}background:rgba(255,255,255,${a})"></i>`.repeat(n)), off = 'position:absolute;left:0;top:0;pointer-events:none;';
  const x = '.x{opacity:0}', low = (css, text = '長い文章が三行に折り返して自分の行どうしが重なる文章です') => `<p id="t" style="width:160px;${css}">${text}</p>`;
  return {
    '何も塗っていない物の下': {
      stop: {
        '白い箱': link('background:#fff'), 'グラデーション': link('background:linear-gradient(#fff,#eee)'), '後ろをぼかす箱': link('backdrop-filter:blur(8px)'), '画像': box('<img class="cover" alt="" style="width:300px;height:40px" src="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%229%22 height=%229%22/%3E">'),
        '端だけを塗る疑似要素': pseudo('left:0;top:0;width:50px;height:40px;background:#fff'), '右の端だけの疑似要素': pseudo('left:110px;top:0;width:50px;height:40px;background:#fff'), '疑似要素の5pxの線': pseudo('left:0;top:10px;width:200px;border-top:5px solid #000'),
        '端だけを塗る中の要素': link('', '<b style="position:absolute;left:0;top:0;width:50px;height:40px;background:#fff"></b>'), '左の太い枠線': link('border-left:40px solid #333'), '右の太い枠線': box('<a class="cover" href="#x" style="width:120px;border-right:30px solid #333"></a>'),
        '左の6pxの枠線': link('border-left:6px solid #333'), '右の6pxの枠線': box('<a class="cover" href="#x" style="width:120px;box-sizing:border-box;border-right:6px solid #333"></a>'),
        '箱の外に引いた線': box('<a class="cover" href="#x" style="left:50px;top:0;width:60px;right:auto;outline:40px solid #000"></a>'), '箇条書きの印': box('<ul style="position:absolute;left:60px;top:0;margin:0;padding:0;width:200px;height:40px"><li style="height:24px"></li></ul>'),
        '字の入った欄': box('<input class="cover" value="入力済みの長い文字です" style="background:none;border:0;padding:0;font:inherit;height:24px;width:300px">'), '薄い押せる幕': link('background:rgba(255,255,255,.3)'),
      },
      why: {
        '透明なリンク': [link(''), 'カードの全体を押せるようにした透明なリンク。字はそのまま読める'], '透明な入力欄': [box('<input class="cover" style="opacity:0;width:300px">'), '見た目を自作した欄に重ねた、透明な本物の欄'],
        '細い枠のあるリンク': [link('border:2px solid #333'), '枠線は字にかからない。中は透明'], '字の外の印': [pseudo('left:260px;top:8px;width:16px;height:16px;background:#000'), '印は字の右の空いた所にある'],
        '選んだ印の線': [link('outline:2px solid #000;outline-offset:2px'), '選んだ物を囲む細い線。字にかからない'],
      },
    },
    '押せない札と飾り': {
      stop: {
        '薄い字がほかの字に重なる': box(`<p style="${off}color:rgba(0,0,0,.49)">上に乗る文字の列です</p>`),
        '押せない札が白い箱の下': box('<div class="cover" style="background:#fff"></div>').replace('id="t" style="', 'id="t" style="pointer-events:none;'), '押せない札に字が重なる': box('<p style="position:absolute;left:0;top:0">上に乗る文字の列です</p>').replace('id="t" style="', 'id="t" style="pointer-events:none;'),
      },
      why: {'箱の上の押せない札': [box('<div class="cover" style="background:#eee"></div>').replace('id="t" style="', 'id="t" style="pointer-events:none;position:relative;z-index:2;'), '札は箱の上に描かれている。当たり判定だけが下の箱に当たる']},
      more: {'押せない濃い幕': veil(1, .5), '薄い幕が4枚': veil(4, .49), '薄い幕が2枚': veil(2, .3), '薄い幕の端だけが濃い': `<style>#v::after{content:"";position:absolute;left:0;top:0;width:50px;height:40px;background:#fff}</style>` + box('<i id="v" class="cover" style="pointer-events:none;background:rgba(255,255,255,.2)"></i>'), '薄い疑似要素の字': `<style>#v::after{content:"売り切れました売り切れ";opacity:.4}</style>` + box('<b id="v" class="cover" style="pointer-events:none"></b>')},
      fine: {'薄い幕が1枚': veil(1, .49), 'ごく薄い幕が3枚': veil(3, .1)},
    },
    'スクロール枠の外': {
      stop: {
        '高さ0の枠': `<div style="display:flex;flex-direction:column;height:120px">${list('flex:1 1 0;min-height:0')}<p style="flex:none;height:72px;position:relative">合計の表示</p></div>`, '高さ6pxの枠': list('height:6px') + '<p>下の文</p>',
        '枠より上へ出た字': list('height:48px', '<p id="t" style="margin-top:-24px">一覧の一行目の文</p>' + '<p>続き</p>'.repeat(4)), '中央そろえの高い窓': `<p>見出し</p>` + list('height:60px;display:flex;align-items:center', `<div style="flex:none"><p id="t">窓の題</p>${'<p>本文</p>'.repeat(5)}</div>`),
        '左へ出た列': '<div style="padding-left:200px;position:relative"><div style="position:absolute;left:0;width:200px;height:24px;background:#eee">左の列</div><div style="width:200px;overflow-x:auto;white-space:nowrap"><p id="t" style="margin-left:-120px;width:max-content">表の文字の列です</p></div></div>',
      },
      why: {'隣の列に重なる位置の項目': ['<div style="position:relative;height:40px"><div style="width:200px;overflow-x:auto;white-space:nowrap"><span style="display:inline-block;width:260px">最初の項目</span><span id="t">枠の外の項目</span></div><div style="position:absolute;left:210px;top:0;width:300px;height:40px;background:#eee"></div></div>', '横に動かせば枠に入って読める'],
        '動かせる一覧の続き': ['<div style="height:48px;overflow-y:auto"><p>一</p><p>二</p><p id="t">三</p><p>四</p></div><p>すぐ下の文</p>', '縦に動かせば枠に入って読める'],
        '小さな字が1行入る低い枠': [`<div style="height:10px;overflow-y:auto;font-size:7px;line-height:9px"><p>一</p><p id="t">二の行</p><p>三</p></div><p>すぐ下の文</p>`, '枠は低いが、動かせば字の1行が丸ごと入る']},
      more: {'幅0の枠': '<div style="display:flex;width:300px"><div style="flex:1 1 0;min-width:0;overflow:auto;white-space:nowrap"><p id="t">表の文字の列です</p></div><div style="flex:none;width:300px">右の列の文字</div></div>'},
    },
    '行の高さによる縦のはみ出し': {
      stop: {'行どうしが重なる': low('line-height:8px;height:12px'), '単位の書き間違い': low('line-height:1.6px;margin:20px 0;height:3px'), '枠より行が多い': low('line-height:16px;height:16px;font-size:20px'), '横にもはみ出す': '<p id="t" style="font-size:40px;line-height:30px;width:100px;white-space:nowrap">見出しの大きな字</p>',
        '縦書きで、縦にもはみ出す': '<p id="t" style="writing-mode:vertical-rl;font-size:40px;line-height:30px;height:100px;white-space:nowrap">見出しの大きな字</p>', '縦書きで、枠より行が多い': '<p id="t" style="writing-mode:vertical-rl;font-size:20px;line-height:24px;height:60px;width:24px;margin:0 200px">縦に書いた文字の列</p>'},
      why: {'詰めた縦書きの見出し': ['<p id="t" style="writing-mode:vertical-rl;height:300px;font-size:40px;line-height:30px;margin:0 60px">行の高さ</p>', '縦書きでは、字の箱が行より左右に広い'], '詰めた見出し': ['<p id="t" style="width:300px;font-size:40px;line-height:30px;margin:20px 0">行の高さ</p>', '字の箱だけが行より高い。描かれた字は重ならない']},
    },
    'hover・focus で出る物': {
      stop: {
        '自分の hover だけのボタン': `<style>${x}.x:hover{opacity:1}</style><button class="x" id="t">送信する</button>`, '自分の focus だけのボタン': `<style>${x}.x:focus{opacity:1}</style><button class="x" id="t">送信する</button>`, 'hover は半分・focus は全部のボタン': `<style>${x}.x:hover{opacity:.5}.x:focus{opacity:1}</style><button class="x" id="t">送信する</button>`,
        'tabindex の付いた本文': `<style>${x}.x:focus{opacity:1}</style><p class="x" id="t" tabindex="0">本文の文章です</p>`, '別の画面へのリンク': `<style>${x}.x:focus{opacity:1}</style><a class="x" id="t" href="/other#x">次へ進む</a>`, '見えない枠の中のボタン': `<style>${x}.x:focus-within{opacity:1}</style><div class="x"><button id="t">送信する</button></div>`,
        '半分しか出ない説明': `<style>${x}.h:hover .x{opacity:.5}</style><div class="h">札<p class="x" id="t">説明</p></div>`, '画面全体の hover': `<style>${x}body:hover .x{opacity:1}</style><p class="x" id="t">本文</p>`, '動きが止まって隠れた文': '<p id="t" style="opacity:0">本文</p>',
      },
      why: {'札に重ねると出る説明': [`<style>${x}.h:hover .x{opacity:1}</style><div class="h">札<p class="x" id="t">説明</p></div>`, '見えている札に重ねると、全部見える'], '本文へ飛ぶリンク': [`<style>${x}.x:focus{opacity:1}</style><a class="x" id="t" href="#main">本文へ</a><p id="main">本文</p>`, 'キーボードで入ると出る、画面の中へのリンク'],
        '見えている欄に入ると出る注意': [`<style>${x}.h:focus-within .x{opacity:1}</style><div class="h"><input><p class="x" id="t">8文字以上</p></div>`, '見えている欄に入ると、全部見える']},
    },
    '描かれていない字': {
      stop: {'開いた折りたたみの中の字': '<details open><summary>開く</summary><div class="box"><p id="t">中の文章の列です</p><div class="cover" style="background:#fff"></div></div></details>'},
      why: {'閉じた折りたたみの中の字': ['<details><summary>開く</summary><p id="t">中の文</p></details><p>すぐ下の文</p>', '閉じている間は描かれていない']},
    },
  };
})();

// 枠線・細い棒・影の中の絵の形（#233 の3回目の監査）。`bad` は字にかかる絵、`good` は、よく似ているが字にかからない絵
const LINES = (() => {
  const box = (more, text = '選ぶ欄の長い文字の列', css = '') => `<div class="box" style="width:300px;height:40px;${css}"><p id="t" style="white-space:nowrap;display:inline-block">${text}</p>${more}</div>`;
  const at = (l, t, w, css, tag = 'i') => `<${tag} id="v" style="position:absolute;left:${l}px;top:${t}px;width:${w}px;height:${w}px;box-sizing:border-box;${css}"></${tag}>`;
  const ring = 'border:3px solid #000;border-top-color:transparent;border-radius:50%', chev = 'border:solid #000;border-width:0 2px 2px 0;transform:rotate(45deg)';
  const pseudo = (css, host = '') => `<style>#v::after{content:"";box-sizing:border-box;${css}}</style>` + box(`<b id="v" style="${host}"></b>`);
  const shadow = inner => box('<x-b id="v" class="cover"></x-b>') + `<script>customElements.define('x-b', class extends HTMLElement { connectedCallback() { this.attachShadow({mode: 'open'}).innerHTML = '${inner}'; } })</script>`;
  // 閉じた shadow DOM。中の字・絵は外から見えない（#233 の4回目の監査）
  const sealed = (inner, more = '', css = '') => `<x-c id="v" ${css}></x-c>${more}<script>customElements.define('x-c', class extends HTMLElement { connectedCallback() { this.attachShadow({mode: 'closed'}).innerHTML = '${inner}'; } })</script>`;
  // 画面の全部を覆う、押せない閉じた部品（知らせの入れ物）
  const quietSealed = (inner, more = '', off = ';pointer-events:none') => box('') + `<x-c id="v" style="position:fixed;inset:0${off}"></x-c><script>${more}customElements.define('x-c', class extends HTMLElement { connectedCallback() { this.attachShadow({mode: 'closed'}).innerHTML = '${inner}'; } })</script>`;
  // 基準にならない親・余白のある html・表の行が基準と読まれると、輪の位置を取りちがえる形
  const farBased = css => `<style>#v::after{content:"";box-sizing:border-box;position:absolute;left:70px;top:2px;width:20px;height:20px;${ring}}</style><div style="position:relative;width:300px;height:200px"><p id="t">選ぶ欄の長い文字の列</p><div style="${css};margin:100px 0 0 150px;width:40px;height:20px"><b id="v"></b></div></div>`;
  const htmlBased = css => `<style>html{margin:60px 0 0 90px;${css}}#v::after{content:"";box-sizing:border-box;position:absolute;left:70px;top:2px;width:20px;height:20px;${ring}}</style><p id="t">選ぶ欄の長い文字の列</p><b id="v"></b>`;
  const rowBased = css => `<style>#v::after{content:"";box-sizing:border-box;position:absolute;left:70px;top:2px;width:20px;height:20px;${ring}}</style><div style="position:relative;width:300px"><p id="t">選ぶ欄の長い文字の列</p><table style="margin-top:80px"><tr style="${css}"><td><b id="v">.</b></td></tr></table></div>`;
  // 位置の基準になる親（position は static のまま）の中の疑似要素の輪。box の左上から 70px 右にある
  const based = css => `<style>#v::after{content:"";box-sizing:border-box;position:absolute;left:0;top:0;width:20px;height:20px;${ring}}</style>` + box(`<b id="v" style="display:block;width:20px;height:20px;margin:-24px 0 0 70px;${css}"></b>`);
  // 字の並びの線（ベースライン）から y px 下に、上の端をそろえた 2px の線。書体の寸法によらず同じ位置に引ける
  const rule = (y, size, text) => `<div style="margin-top:20px;font-size:${size}px;line-height:1;white-space:nowrap"><span id="t">${text}</span><b id="v" style="display:inline-block;width:160px;height:2px;margin-left:-160px;position:relative;top:${y + 2}px;background:#d00"></b></div>`;
  // 字の右の端から、内側へ in px の所に、箱の外の線（3px）の内側のふちを置く。幅を px で決めると、書体の幅の違い（Mac の PingFang は
  // 10字で 1.9px 広い）で、線が字にかかったり離れたりする（GitHub の Mac で落ちた件）。字の間を変えて、幅の違う書体の代わりにする
  const atEnd = (deep, gap) => `<div style="position:relative;display:inline-block;height:40px;margin:8px"><p id="t" style="white-space:nowrap;display:inline-block;letter-spacing:${gap}">選ぶ欄の長い文字の列</p><a id="v" href="#x" style="position:absolute;left:0;top:0;right:${deep}px;height:40px;outline:3px solid #333"></a></div>`;
  const EDGES = ['0', '.2px', '-.5px'];
  const card = (css, inner = '<p id="t">札の中の文です</p>') => `<style>.card{position:relative;margin:4px;padding:16px;width:260px}.card::after{content:"";position:absolute;pointer-events:none;${css}}</style><div class="card">${inner}</div>`;
  return {
    bad: {
      '輪': box(at(70, 2, 20, ring)), '回した山形': box(at(74, 4, 12, chev)), '山形が字の端': box(at(130, 6, 12, chev)), '細い丸': box(at(70, 0, 24, 'border:1.5px solid #000;border-radius:50%')), '押せない輪': box(at(70, 2, 20, ring + ';pointer-events:none')),
      '大きな丸の斜めの所': box(at(62, -6, 120, 'border:3px solid #000;border-radius:50%')), '二重線の丸': box(at(70, 0, 24, 'border:4px double #000;border-radius:50%')), '別々の丸みの枠': box(at(60, 3, 30, 'border:2px solid #000;border-radius:12px 2px 40% 0')), '三角': box(at(74, 8, 0, 'border:6px solid transparent;border-top-color:#000')),
      ...Object.fromEntries(EDGES.map(gap => [`最後の字を縦に切る箱の外の線（字の間 ${gap}）`, atEnd(8, gap)])),
      '字の真ん中を横切る1pxの枠線': box('<i id="v" style="position:absolute;left:30px;top:9px;width:120px;height:28px;border:1px solid #d00;box-sizing:border-box"></i>'), '字の途中の縦の枠線': box('<a id="v" href="#x" style="position:absolute;left:60px;top:0;width:200px;height:40px;border-left:3px solid #333"></a>'), '字の真ん中の2pxの棒': box('<i id="v" style="position:absolute;left:0;top:14px;width:150px;height:2px;background:#000"></i>'),
      '傾いた親の中の輪': box(`<div style="position:absolute;left:60px;top:0;width:30px;height:24px;transform:rotate(30deg)">${at(5, 2, 20, ring)}</div>`), '縮小した親の中の輪': box(`<div style="position:absolute;left:60px;top:0;width:60px;height:48px;transform:scale(.5);transform-origin:0 0">${at(10, 4, 40, 'border:6px solid #000;border-radius:50%')}</div>`),
      '箱の外の線の丸': box(at(72, 4, 16, 'outline:2px solid #000;border-radius:50%')), '箱の内の線': box(at(60, 0, 34, 'outline:2px solid #000;outline-offset:-10px')), '影で描いた丸': box(at(72, 4, 16, 'box-shadow:0 0 0 2px #000;border-radius:50%')), '内側の影の線': box(at(70, 2, 20, 'box-shadow:inset 0 0 0 2px #000')),
      '疑似要素の、影で描いた丸': pseudo('position:absolute;left:72px;top:4px;width:16px;height:16px;border-radius:50%;box-shadow:0 0 0 2px #000'), '回した箱の外の線': box(at(72, 4, 14, 'outline:2px solid #000;transform:rotate(45deg)')), '字を縦に切る1pxの線': box('<i id="v" style="position:absolute;left:101px;top:0;width:150px;height:40px;border-left:1px solid #d00"></i>'),
      '疑似要素の輪': pseudo('position:absolute;left:70px;top:2px;width:20px;height:20px;' + ring), '疑似要素の山形': pseudo('position:absolute;left:74px;top:4px;width:12px;height:12px;' + chev), '疑似要素の輪・中央そろえ': pseudo(`position:absolute;left:50%;top:50%;width:20px;height:20px;transform:translate(-50%,-50%);${ring}`, 'position:absolute;left:0;top:0;width:160px;height:24px'),
      '上の辺だけの1pxの線': box('<i id="v" style="position:absolute;left:30px;top:9px;width:120px;height:0;border-top:1px solid #d00"></i>'), '左右を裏返した親の疑似要素の輪': pseudo('position:absolute;left:40px;top:0;width:20px;height:20px;' + ring, 'position:absolute;left:70px;top:2px;width:20px;height:20px;transform:scaleX(-1)'), '裏返した親の疑似要素の輪': pseudo('position:absolute;left:40px;top:0;width:20px;height:20px;' + ring, 'position:absolute;left:70px;top:2px;width:20px;height:20px;transform:rotate(180deg)'),
      '流れに並ぶ疑似要素の輪': pseudo('display:block;width:20px;height:20px;' + ring, 'position:absolute;left:70px;top:2px'), '疑似要素の細い線': pseudo('position:absolute;left:0;top:14px;width:150px;height:1px;background:#000'), '札の上の疑似要素の輪': card('left:60px;top:18px;width:20px;height:20px;box-sizing:border-box;' + ring),
      '行の中の枠': box('<a id="v" href="#x" style="border:4px solid #000;font-size:2px">.</a>').replace('<a id="v" href="#x" style="', '<a id="v" href="#x" style="position:relative;left:-100px;top:-4px;'),
      '影の中の矢印': shadow('<svg style="position:absolute;left:68px;top:0" width="24" height="24" viewBox="0 0 24 24"><path d="M6 9l6 6 6-6" fill="none" stroke="#000" stroke-width="2"/></svg>'), '影の中の輪': shadow(`<i style="position:absolute;left:70px;top:2px;width:20px;height:20px;box-sizing:border-box;${ring}"></i>`), '影の中の押せない矢印': shadow('<svg style="position:absolute;left:68px;top:0;pointer-events:none" width="24" height="24" viewBox="0 0 24 24"><path d="M6 9l6 6 6-6" fill="none" stroke="#000" stroke-width="2"/></svg>'),
      '影の中の疑似要素の輪': shadow(`<style>i::before{content:"";position:absolute;left:70px;top:2px;width:20px;height:20px;box-sizing:border-box;${ring}}</style><i></i>`),
      ...Object.fromEntries(['will-change:transform', 'will-change:filter', 'will-change:offset-position', 'perspective:500px', 'translate:0 0', 'scale:1', 'scale:.9', 'rotate:0deg', 'backdrop-filter:blur(0px)', 'content-visibility:auto', 'transform-style:preserve-3d', 'contain:content', 'offset-path:path("M0 0L1 1");offset-rotate:0deg;offset-anchor:0 0;position:relative'].map(css => [`基準の親が ${css}`, based(css.replaceAll('"', '&quot;'))])),
      '基準にならない親（container-type）': `<div style="position:relative;left:70px;width:20px"><style>#v::after{content:"";box-sizing:border-box;position:absolute;left:0;top:-22px;width:20px;height:20px;${ring}}</style><div style="position:relative;left:-70px;width:300px;height:0"><p id="t" style="white-space:nowrap;position:absolute;top:-24px">選ぶ欄の長い文字の列</p></div><b id="v" style="display:block;margin-left:200px;width:20px;height:20px;container-type:inline-size"></b></div>`.replace('<div style="', '<div style="margin-top:40px;'),
      '拡大した親の中の疑似要素の輪': `<div style="zoom:1.5">${pseudo('position:absolute;left:70px;top:2px;width:20px;height:20px;' + ring)}</div>`, '大きさの指定で裏返した親の疑似要素の輪': pseudo('position:absolute;left:40px;top:0;width:20px;height:20px;' + ring, 'position:absolute;left:70px;top:2px;width:20px;height:20px;scale:-1 1'),
      '輪の上の端が字の下にかかる': box(at(70, 15, 20, ring.replace('-top', '-bottom'))), '字の下半分からの帯': box('<i id="v" style="position:absolute;left:0;top:15px;width:160px;height:9px;background:#000"></i>'), '字の下の端より少し上の線': box('<i id="v" style="position:absolute;left:0;top:15px;width:160px;height:2px;background:#000"></i>'), '縦書きの字の右側にかかる線': `<div class="box" style="height:200px"><p id="t" style="writing-mode:vertical-rl;height:180px;white-space:nowrap">縦に書いた長い文字の列</p><i id="v" style="position:absolute;left:15px;top:0;width:2px;height:180px;background:#000"></i></div>`,
      '45度回した、行の中の枠': box('<div style="position:absolute;left:70px;top:10px;width:60px;height:60px;transform:rotate(45deg)"><a id="v" href="#x" style="border:2px solid #000;padding:27px;font-size:2px;line-height:60px">.</a></div>'),
      '大きな字の下の端にかかる輪の弧': `<div style="margin-top:20px;font-size:40px;line-height:1;white-space:nowrap"><span id="t">gypq gypq</span><b id="v" style="display:inline-block;box-sizing:border-box;width:20px;height:20px;margin-left:-60px;position:relative;top:21px;${ring.replace('-top', '-bottom')}"></b></div>`, '字の下の端の15%より上の線': rule(-9, 40, 'HEADING'),
      '閉じた部品の白い箱': box(sealed('<b style="position:absolute;inset:0;background:#fff"></b>')), '閉じた部品の輪': box(sealed(`<i style="position:absolute;left:70px;top:2px;width:20px;height:20px;box-sizing:border-box;${ring}"></i>`)), '閉じた部品の押せない字': box(sealed('<b style="position:absolute;left:20px;top:0;pointer-events:none">重なる字</b>')),
      '開いた部品の中の閉じた部品': box('<x-o id="v"></x-o>' + sealed('<b style="position:absolute;inset:0;background:#fff"></b>').replace('<x-c id="v" ></x-c>', '')) + `<script>customElements.define('x-o', class extends HTMLElement { connectedCallback() { this.attachShadow({mode: 'open'}).innerHTML = '<x-c></x-c>'; } })</script>`, 'HTML に書いた閉じた部品': box('<div id="v" class="cover"><template shadowrootmode="closed"><b style="position:absolute;inset:0;background:#fff"></b></template></div>'),
      // will-change の名前の一部が似ているだけの指定・余白のある html が基準の形・表の行（#233 の5回目の監査。main は止める）
      ...Object.fromEntries(['scroll-position', 'transform-origin', 'perspective-origin', 'object-position', 'background-position', 'mask-position', 'transform-box'].map(n => [`基準の親ではない will-change（${n}）`, farBased(`will-change:${n}`)])),
      ...Object.fromEntries(['position:relative', 'transform:translate(0)', 'will-change:transform'].map(css => [`余白のある html が基準（${css}）`, htmlBased(css)])),
      ...Object.fromEntries(['will-change:contain', 'content-visibility:auto', 'contain:layout'].map(css => [`表の行（${css}）`, rowBased(css)])),
      '押せない閉じた部品の、上にある札': quietSealed(`<b style="position:absolute;left:0;top:0;width:160px;height:24px;background:#fff"></b>`), '押せない閉じた部品の、上にある字': quietSealed('知らせの長い文字の列です'),
      '押せない閉じた部品の、上にある影': quietSealed('<b style="position:absolute;left:200px;top:0;width:10px;height:24px;box-shadow:-130px 0 0 30px #000"></b>'), '押せない閉じた部品の、上にある外の線': quietSealed('<b style="position:absolute;left:200px;top:0;width:60px;height:24px;outline:100px solid #000"></b>'),
      '押せない閉じた部品の、上にある疑似要素': quietSealed('<style>b::after{content:"";position:absolute;left:0;top:0;width:160px;height:24px;background:#fff}</style><b></b>'), '押せない閉じた部品の中の部品': quietSealed('<x-i></x-i>', `customElements.define('x-i', class extends HTMLElement { connectedCallback() { this.attachShadow({mode: 'closed'}).innerHTML = '<b style="position:absolute;left:0;top:0;width:160px;height:24px;background:#fff"></b>'; } });`),
      '押せる閉じた部品の、空の入れ物': quietSealed('', '', ''),
      '縦書きの字の上の輪': `<div class="box" style="height:200px"><p id="t" style="writing-mode:vertical-rl;height:180px;white-space:nowrap">縦に書いた長い文字の列</p>${at(2, 60, 20, ring)}</div>`,
    },
    good: {
      '輪が字の右': box(at(200, 2, 20, ring)), '山形が字の右': box(at(200, 4, 12, chev)), '丸の角だけが字にかかる': box(at(153, -44, 60, 'border:3px solid #000;border-radius:50%')), '回した枠の角の外': box(at(160, 14, 40, 'border:2px solid #000;transform:rotate(45deg)')),
      '透明な辺だけが字にかかる': box(at(100, 4, 80, 'border:4px solid transparent;border-bottom-color:#000')), '全部が透明な枠': box(at(70, 2, 20, 'border:3px solid transparent;border-radius:50%')), '見えない輪': box(at(70, 2, 20, ring + ';opacity:0')),
      '字を囲む細い枠': box('<i id="v" style="position:absolute;left:-4px;top:-2px;width:180px;height:30px;border:2px solid #d00;box-sizing:border-box;border-radius:8px"></i>'), '字を囲む1pxの枠': box('<a id="v" class="cover" href="#x" style="border:1px solid #999"></a>'), '字の端に触れる縦の枠線': box('<a id="v" href="#x" style="position:absolute;left:0;top:0;width:157px;height:40px;border:3px solid #333;border-width:0 3px"></a>'), '下線': box('<i id="v" style="position:absolute;left:0;top:22px;width:160px;height:2px;background:#000"></i>'),
      '札を囲む疑似要素の枠': card('inset:0;border:1px solid #999;border-radius:8px'), '画面の下にはみ出す札の枠': card('inset:0;border:2px solid #999', '<p id="t">札の中の文です</p><div style="height:900px"></div>'), '欄の枠と山形': '<div style="position:relative;width:180px;height:34px;border:1px solid #999;box-sizing:border-box"><span id="t" style="position:absolute;left:8px;top:4px;white-space:nowrap">算数</span>' + at(150, 8, 10, chev) + '</div>',
      '選んだ印の外の線': box('<a id="v" class="cover" href="#x" style="outline:2px solid #000;outline-offset:2px;border-radius:8px"></a>'), '札を囲む影の線': card('inset:0;box-shadow:0 0 0 2px #000;border-radius:8px'), '落とした影のある箱が右にある': box(at(200, 2, 20, 'box-shadow:0 2px 6px rgba(0,0,0,.6)')), '影の線が字の右': box(at(200, 2, 20, 'box-shadow:0 0 0 3px #000')), '透明な影の線': box(at(72, 4, 16, 'box-shadow:0 0 0 2px transparent')),
      '見出しの前の印': '<style>#t::before{content:"";display:inline-block;width:8px;height:8px;border:2px solid #000;border-radius:50%;margin-right:4px}</style><p id="t">見出しの文です</p>', '一覧の点': '<style>li{position:relative;list-style:none;padding-left:14px}li::before{content:"";position:absolute;left:2px;top:10px;width:4px;height:4px;background:#000}</style><ul style="margin:0;padding:0"><li id="t">一つ目の文です</li></ul>',
      '字の後ろの輪': `<div class="box">${at(70, 2, 20, ring)}<p id="t" style="position:relative">上に出した文字の列です</p></div>`, '切り抜いて見えない輪': box(at(70, 2, 20, ring + ';clip-path:inset(0 0 100% 0)')), '影の中の、字の右の矢印': shadow('<svg style="position:absolute;left:230px;top:0" width="24" height="24" viewBox="0 0 24 24"><path d="M6 9l6 6 6-6" fill="none" stroke="#000" stroke-width="2"/></svg>'),
      '縦書き・行の高さ1': '<p id="t" style="writing-mode:vertical-rl;height:120px;line-height:1">縦に書いた長い文章が何行にも折り返しても重ならない文です</p>', '縦書き・英字まじり': '<p id="t" style="writing-mode:vertical-rl;height:120px;line-height:1.1">縦書きの English gypsy words が混ざる文章がつづく例です</p>', '縦書きの2列': '<div style="display:flex"><p id="t" style="writing-mode:vertical-rl;line-height:1;height:100px">一列目の字</p><p style="writing-mode:vertical-rl;line-height:1;height:100px">二列目の字</p></div>',
      '行の高さ1の下線': box('<i id="v" style="position:absolute;left:0;top:14px;width:160px;height:2px;background:#d00"></i>', '圧縮した表の gypq 文字', 'font-size:14px;line-height:1;margin-top:20px'), '短い赤い下線': box('<i id="v" style="position:absolute;left:0;top:14px;width:80px;height:2px;background:#d00"></i>', '選んだ見出しの文字の列', 'font-size:14px;line-height:1;margin-top:20px'),
      '疑似要素の罫線（行の高さ1.2）': '<style>#v{position:relative;width:200px;font-size:13px;line-height:1.2}#v::after{content:"";position:absolute;left:0;bottom:0;width:100%;height:1px;background:#999}</style><div id="v"><p id="t">Type gypq 1,234</p></div>', '真下の札の上の枠（行の高さ1）': '<p id="t" style="font-size:16px;line-height:1;margin-top:20px">Type gypq 札の文</p><div style="border-top:2px solid #06c;height:20px;position:relative"></div>', '影で描いた下線': box('<i id="v" style="position:absolute;left:0;top:12px;width:160px;height:2px;box-shadow:0 2px 0 0 #d00"></i>', '選んだ見出しの文字の列', 'font-size:14px;line-height:1;margin-top:20px'),
      ...Object.fromEntries(EDGES.map(gap => [`字の端に触れる箱の外の線（字の間 ${gap}）`, atEnd(3, gap)])), '縦書きの、となりが大きな字の列': '<div style="display:flex;margin-left:20px"><p id="t" style="writing-mode:vertical-rl;line-height:1;height:100px">一列目の字</p><p style="writing-mode:vertical-rl;font-size:200px;line-height:1.4;height:220px;margin-left:-41px">大</p></div>', '足の長い字の、足だけを横切る下線': rule(1, 40, 'gypq gypq'), '足の無い字の、下の端に触れる線': rule(-3, 40, 'HEADING'),
      '縦書きの傍線': `<div class="box" style="height:200px"><p id="t" style="writing-mode:vertical-rl;height:180px;line-height:1;white-space:nowrap">縦に書いた長い文字の列</p><i id="v" style="position:absolute;left:14px;top:0;width:2px;height:180px;background:#d00"></i></div>`,
      // 位置を計算できない疑似要素（流れに並べて、少し上げた下線）
      // 書体を名指しする。機体の Chrome は、日本語の設定だと sans-serif がヒラギノになり（試験用の Chromium は Helvetica）、字が 2px 下がって
      // 太さ4pxの線が字の並びの線の 1px 上から始まる。本当に字の下の端へ少しかかるので、判定ではなく見本の側をそろえる（#253）
      ...Object.fromEntries([[14, 2], [28, 4]].map(([size, h]) => [`流れに並べた下線（${size}px）`, `<style>#v{font-family:Helvetica,Arial,sans-serif;font-size:${size}px;line-height:1;display:inline-block;margin:20px}#v::after{content:"";display:block;position:relative;top:-${h}px;height:${h}px;background:#06c}</style><div id="v"><span id="t">Settings page</span></div>`])),
      '押せない閉じた部品の、空の入れ物': quietSealed(''), '押せない閉じた部品の、右下の札': quietSealed('<style>b{position:absolute;right:8px;bottom:8px;width:120px;height:40px;background:#000;box-shadow:0 2px 8px #000;color:#fff}</style><b>保存しました</b>'),
      '閉じた部品が字の右': box(sealed('<b style="position:absolute;left:200px;top:0;width:60px;height:24px;background:#fff"></b>')), '閉じた部品に差し込んだ字': sealed('<div style="padding:8px"><slot></slot></div>').replace('></x-c>', '><p id="t">部品の中の文です</p></x-c>'), '見えない閉じた部品': box(sealed('<b style="position:absolute;inset:0;background:#fff"></b>', '', 'style="opacity:0"')), '字の後ろの閉じた部品': box(sealed('<b style="position:absolute;inset:0;background:#eee"></b>', '<p id="t" style="position:relative">上に出した文字の列です</p>')).replace(/<p id="t" style="white.*?<\/p>/, ''),
      '縮小した縦書き': '<div style="transform:scale(.5);transform-origin:0 0"><p id="t" style="writing-mode:vertical-rl;height:120px;line-height:1">縦に書いた長い文章が何行にも折り返しても重ならない文です</p></div>',
    },
  };
})();

test('枠線・細い棒・影の中の絵は、描かれた所が字にかかるときだけ止める（#233 の3回目の監査）', {timeout: 1200000}, async () => {
  const all = {...LINES.bad, ...LINES.good}, names = Object.keys(all);
  assert.equal(names.length, Object.keys(LINES.bad).length + Object.keys(LINES.good).length);
  await serve({...Object.fromEntries(names.map((n, i) => ['/' + i, all[n]])), '/two': '<div class="box" style="width:300px;height:40px"><p id="t">下の文</p><a id="one" class="cover" href="#x"></a><a id="other" class="cover" href="#y"></a></div>',
    '/low': `<div id="low" style="height:10px;overflow-y:auto;font-size:7px;line-height:9px">${'<p>短い文</p>'.repeat(60)}</div><p>下の文</p>`, '/list': `<div id="low" style="height:120px;overflow-y:auto">${'<p>短い文</p>'.repeat(200)}</div>`}, async url => {
    const wrong = [];
    each(await check({...common, jobs: 4, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two}))}), (rows, browser) => {
      for (const name of names) {
        const mine = rows.filter(r => r.name === name), hits = mine.filter(r => r.status === 'failed'), stop = name in LINES.bad;
        const right = mine.filter(r => r.status === 'checked').length === 2 && (stop ? hits.filter(r => r.check === 'occluded' && r.target === '#t').length === 2 : !hits.length);
        if (!right) wrong.push(`${browser} ${name}: ${stop ? '止まらない' : '止まった'} ${JSON.stringify(mine)}`);
      }
    });
    // 読めなければならない要素（visible）でも、同じ絵は「読めない」
    each(await check({...common, jobs: 4, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two, visible: [{selector: '#t', at: 'load'}]}))}), (rows, browser) => {
      for (const name of names) { const lost = rows.some(r => r.name === name && r.check === 'unseen'); if (lost !== name in LINES.bad) wrong.push(`${browser} visible ${name}: ${JSON.stringify(rows.filter(r => r.name === name))}`); }
    });
    assert.deepEqual(wrong, []);
    // 通した物には、上にある相手の名前を全部出す。中身のごく一部しか見えない枠も名前を出す
    each(await check({...common, pages: ['two', 'low', 'list'].map(name => ({name, url: `${url}/${name}`, viewports: two}))}), rows => {
      const names = (page, kind) => rows.filter(r => r.name === page && r.status === 'checked').map(r => (r.passedNames?.[kind] ?? []).join());
      assert.deepEqual(names('two', '何も塗っていない物の下'), Array(2).fill('#t（上にある物 #other）,#t（上にある物 #one）'), JSON.stringify(rows));
      assert.ok(names('low', '中身のごく一部しか見えないスクロール枠').every(n => /^#low（見える高さ 10px・中身 \d+px）$/.test(n)), JSON.stringify(rows));
      assert.deepEqual(names('list', '中身のごく一部しか見えないスクロール枠'), ['', '']);
    });
  });
});

test('閉じた shadow DOM が字の上にあれば、中を見られない物として名前つきで止め、allow で外せる（#233 の4回目の監査）', {timeout: 180000}, async () => {
  await serve({'/': LINES.bad['閉じた部品の白い箱']}, async url => {
    const run = allow => check({...common, pages: [{url: `${url}/`, viewports: two, allow}]});
    each(await run(undefined), rows => {
      const hits = rows.filter(r => r.status === 'failed');
      assert.ok(hits.length === 2 && hits.every(r => r.check === 'occluded' && /^中を見られない物が上にある（閉じた shadow DOM の #v）/.test(r.detail)), JSON.stringify(rows));
    });
    // visible でも、相手の名前を出して「読めない」とする
    each(await check({...common, pages: [{url: `${url}/`, viewports: two, visible: [{selector: '#t', at: 'load'}]}]}), rows => assert.equal(rows.filter(r => r.check === 'unseen' && /中を見られない物（閉じた shadow DOM の #v）が上にあります/.test(r.detail)).length, 2, JSON.stringify(rows)));
    each(await run([{check: 'occluded', selector: '#t', by: '#v', why: '確かめた。字の横だけを塗る部品'}]), rows => assert.ok(rows.every(r => r.status !== 'failed'), JSON.stringify(rows)));
    each(await run([{check: 'occluded', selector: '#t', by: '.other', why: '別の相手'}]), rows => assert.ok(rows.some(r => r.status === 'failed'), JSON.stringify(rows)));
  });
});

test('同じ線は、::before・::after で引いても別の要素で引いても同じ結果になる（#233 の5回目の監査。両方のブラウザ）', {timeout: 1200000}, async () => {
  // 行の高さ1の箱の下の端に引くと、字の並びの線（ベースライン）の位置が書体で違い、同じ見本でも線が字にかかったり離れたりする
  // （20px の字と4pxの線は、Mac では字の下、Linux では字の下の端に 1px かかる）。線の上の端を、字の並びの線より下に置いてから、上げる
  const place = h => `<script>{const b = document.getElementById('b'), m = document.createElement('i'); m.style.cssText = 'display:inline-block;width:0;height:0';
    void b.offsetHeight; document.fonts.ready.then(() => { b.append(m); const foot = m.offsetTop; m.remove(); b.style.setProperty('--down', Math.max(0, foot - (b.offsetHeight - ${h})) + 'px'); });}</script>`;
  const pages = [], line = (how, wrap, h, css, text) => {
    const l = `position:absolute;background:#06c;height:${h}px;${css}`;
    return (how === 'i' ? `<div id="b" style="position:relative;display:inline-block;margin:20px;${wrap}"><span id="t">${text}</span><i style="${l}"></i></div>`
      : `<style>#b::${how}{content:"";z-index:1;${l}}</style><div id="b" style="position:relative;display:inline-block;margin:20px;${wrap}"><span id="t">${text}</span></div>`) + place(h);
  };
  // 通るはずの線（ナビの下線・見出しの短い線など）と、字の下の端から字の真ん中まで少しずつ上げた線
  for (const [size, lh, h, extra] of [[14, 1, 2, 'right:0'], [28, 1, 4, 'right:0'], [28, 1, 4, 'width:40px'], [20, 1, 4, 'right:0'], [14, 1.2, 3, 'right:0'], [13, 1, 1, 'right:0']])
    for (const up of [0, 1, 3, 6]) for (const text of up ? ['Settings page'] : ['Settings page', '12,800']) for (const zoom of up ? [''] : ['', ';transform:scale(1.5);transform-origin:0 0'])
      pages.push({name: `${text} ${size}px 行${lh} 線${h}px ${extra} 上へ${up}${zoom}`, up, zoom, make: how => line(how, `font-size:${size}px;line-height:${lh}${zoom}`, h, `left:0;bottom:calc(${up}px - var(--down, 0px));${extra}`, text)});
  const hows = ['i', 'before', 'after'], html = Object.fromEntries(pages.flatMap((p, i) => hows.map(how => [`/${how}${i}`, p.make(how)])));
  await serve(html, async url => {
    const all = await check({...common, jobs: 4, pages: pages.flatMap((p, i) => hows.map(how => ({name: p.name + how, url: `${url}/${how}${i}`, viewports: two})))}), wrong = [], count = {};
    each(all, (rows, browser) => {
      const stop = (i, how) => { const mine = rows.filter(r => r.url === `${url}/${how}${i}`); assert.ok(mine.some(r => r.status !== 'unverified'), `${browser} ${pages[i].name}: 測れていません`); return mine.some(r => r.check === 'occluded'); };
      for (const [i, p] of pages.entries()) {
        const [one, before, after] = hows.map(how => stop(i, how));
        count[one] = (count[one] ?? 0) + 1;
        if (one !== before || one !== after || (!p.up && !p.zoom && one)) wrong.push(`${browser} ${p.name}: 要素 ${one} before ${before} after ${after}`);
      }
    });
    assert.deepEqual(wrong, []);
    assert.ok(count.true >= 10 && count.false >= 10, '止まる線と通る線の両方が要ります: ' + JSON.stringify(count));
  });
});

test('疑似要素の位置の見積もりは、本当にある所を必ず含む（基準の親の指定ごと。両方のブラウザ）', {timeout: 360000}, async () => {
  const css = ['', 'position:relative', 'transform:rotate(30deg) scale(1.2,.8)', 'transform:scaleX(-1)', 'translate:10px 5px', 'scale:1.3', 'scale:-1 1', 'rotate:40deg', 'perspective:500px', 'filter:blur(0px)', 'backdrop-filter:blur(0px)', 'contain:layout', 'contain:paint;height:60px', 'contain:size;height:60px', 'contain:inline-size', 'container-type:size;height:60px', 'container-type:inline-size',
    'content-visibility:auto', 'offset-path:path("M0 0L50 50")', 'transform-style:preserve-3d', 'zoom:1.5', 'display:contents;position:relative', 'border:4px solid;position:relative', 'overflow:auto;height:30px;position:relative', 'display:table-row', ...['contain:layout', 'will-change:contain', 'content-visibility:auto', 'transform:scale(1.2)', 'position:relative'].map(n => `display:table-row;${n}`), ...['scroll-position', 'transform-origin', '-webkit-transform'].map(n => `will-change:${n}`), 'position:relative;transform:scale(.2)', ...['transform', 'translate', 'scale', 'rotate', 'perspective', 'filter', 'backdrop-filter', 'contain', 'position', 'opacity', 'transform-style', 'offset-path', 'container-type'].map(n => `will-change:${n}`)];
  const own = ['left:12px;top:6px', 'right:4px;bottom:3px;transform:translate(-50%,20%) rotate(45deg)', 'left:20%;scale:-1.5 1;transform-origin:0 0', 'left:90px;top:10px', 'left:30px;top:2px;translate:-60px 40%', ''];
  const cases = css.flatMap(a => ['div', 'b'].flatMap(tag => own.map(o => [`${tag} ${a} / ${o}`, `<style>#v::after{content:"";position:absolute;width:24px;height:14px;border:3px solid #000;${o}}</style><div style="padding:90px 160px"><div style='position:relative;zoom:.9;width:60px;height:60px'><div style="padding-left:130px;width:150px"><${tag} id=v style='${a}'>文字の列</${tag}></div></div></div>`])));
  const wrong = [];
  for (const [name, type] of Object.entries({chromium, webkit})) {
    const browser = await type.launch(type === chromium && common.chromiumChannel ? {channel: common.chromiumChannel} : {});
    try {
      const page = await browser.newPage({viewport: {width: 480, height: 320}});
      await page.addInitScript(INIT);
      await page.goto('about:blank');
      let found = 0;
      for (const [label, html] of cases) {
        await page.setContent('<!doctype html><body style="margin:0;font:16px/24px sans-serif">' + html);
        const {k, spots} = await page.evaluate(() => {
          const S = window.__hr, k = S.scan().shapes.find(t => t.pseudo === 'after' && t.inner)?.k, v = document.querySelector('#v'), spots = [];
          S.hittable(true); v.setAttribute('data-hr-only', 'after');
          for (let y = 1; y < innerHeight; y += 4) for (let x = 1; x < innerWidth; x += 4) if (document.elementsFromPoint(x, y).includes(v)) spots.push([x, y]);
          v.removeAttribute('data-hr-only'); S.hittable(false);
          return {k, spots};
        });
        if (spots.length) found++;
        if (spots.some(([x, y]) => !k || x < k.l - 1 || x > k.r + 1 || y < k.t - 1 || y > k.b + 1)) wrong.push(`${name} ${label}: ${JSON.stringify(k)} ${spots[0]}`);
      }
      assert.ok(found > cases.length * 0.8, `${name}: 疑似要素が見つかった形が ${found}/${cases.length} しかありません`);
    } finally { await browser.close(); }
  }
  assert.deepEqual(wrong, []);
});

test('許す型ごとに、main で止まる欠陥はいまも止まる。通るのは説明のある作りだけ（#233）', {timeout: 1200000}, async () => {
  const rows = Object.entries(ALLOWED).flatMap(([type, t]) => ['stop', 'why', 'more', 'fine'].flatMap(kind => Object.entries(t[kind] ?? {}).map(([name, v]) => ({kind, name: `${type}・${name}`, html: Array.isArray(v) ? v[0] : v, why: v[1]}))));
  assert.equal(new Set(rows.map(r => r.name)).size, rows.length);
  const pages = Object.fromEntries(rows.map((r, i) => ['/' + i, r.html]));
  await serve(pages, async url => {
    const run = async fn => { const r = await fn({...common, jobs: 4, pages: rows.map(({name}, i) => ({name, url: `${url}/${i}`, viewports: two}))}), out = {};
      each(r, (list, browser) => { for (const [i, {name}] of rows.entries()) { const mine = list.filter(x => x.url === `${url}/${i}`); out[`${browser} ${name}`] = {bad: mine.filter(x => x.status === 'failed' && ['#t', 'p'].includes(x.target)).map(x => x.check), sure: mine.some(x => x.status !== 'unverified'), mine}; } });
      return out; };
    const now = await run(check), wrong = [];
    for (const browser of ['chromium', 'webkit']) for (const {kind, name} of rows) {
      const r = now[`${browser} ${name}`], stop = ['stop', 'more'].includes(kind);
      if (!r.sure || r.bad.length > 0 !== stop) wrong.push(`${browser} ${name}: ${stop ? '止まらない' : '止まった'} ${JSON.stringify(r.mine.map(x => [x.status, x.check, x.target, x.detail, x.passed]))}`);
    }
    assert.deepEqual(wrong, []);
    if (!process.env.HARNESS_BASE_RENDER) return;
    const base = await run((await import(pathToFileURL(process.env.HARNESS_BASE_RENDER).href)).check), diff = [], table = [];
    for (const browser of ['chromium', 'webkit']) for (const {kind, name, why} of rows) {
      const was = base[`${browser} ${name}`].bad.length > 0, is = now[`${browser} ${name}`].bad.length > 0;
      if (was && !is) { table.push(`前だけ止まる  ${browser} ${name} — ${why ?? '**説明なし**'}`); if (!why) diff.push(`${browser} ${name}`); }
      if (!was && is) table.push(`いまだけ止まる ${browser} ${name}`);
      if (kind === 'stop' && !was) diff.push(`${browser} ${name}（stop の行なのに、前は止まらない）`);
    }
    process.stdout.write(table.map(l => `# ${l}\n`).join('') + `# 比べた数 ${rows.length * 2}・差 ${table.length}・合わない行 ${diff.length}\n`);
    assert.deepEqual(diff, []);
  });
});

test('読めなければならない要素の中の読み上げ専用の字は、ignore に書いたときだけ外れる（#218）', {timeout: 180000}, async () => {
  const sr = '<span class="sr" style="position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap">新しいタブで開きます</span>';
  const pages = {ふつう: `<p id="s">出典の名前${sr}</p>`, 隠れた字もある: `<p id="s" style="width:200px;overflow:hidden;white-space:nowrap">出典の名前${sr}がとても長くて右で切れています</p>`, 専用の字だけ: `<p id="s">${sr}</p><p>本文</p>`}, plain = '<p id="s">全部読める</p>', names = Object.keys(pages);
  await serve({...Object.fromEntries(names.map((n, i) => ['/' + i, pages[n]])), '/plain': plain}, async url => {
    const run = ignore => check({...common, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two, visible: [{selector: '#s', at: 'load'}], ignore}))});
    const lost = rows => names.filter(n => rows.some(r => r.name === n && r.check === 'unseen'));
    each(await run([]), rows => assert.deepEqual(lost(rows), names));
    each(await run([{selector: '.sr', why: '読み上げ専用'}]), rows => assert.deepEqual(lost(rows), names.slice(1), JSON.stringify(rows)));
    each(await run([{selector: '#s', why: '要素そのもの'}]), rows => assert.deepEqual(lost(rows), names));
    // 要素そのものを ignore に書いても、読める物を「読めない」とはしない
    const same = await check({...common, pages: [{url: url + '/plain', viewports: two, visible: [{selector: '#s', at: 'load'}], ignore: [{selector: '#s', why: '要素そのもの'}]}]});
    assert.ok(!same.results.some(r => r.check === 'unseen'), JSON.stringify(same.results));
  });
});

test('書体が届くまで待ってから測り、届かなければ確かめられなかったにする（#233）', {timeout: 180000}, async () => {
  const page = n => `<!doctype html><meta charset="utf-8"><style>@font-face{font-family:X;src:url(/${n}.woff2)}</style><p>本文</p><script>addEventListener('load', () => setTimeout(() => { document.querySelector('p').style.fontFamily = 'X, sans-serif'; }, 50))</script>`;
  const asked = {}, server = createServer((req, res) => {
    if (req.url === '/late.woff2') { setTimeout(() => { asked.late = true; res.statusCode = 404; res.end(); }, 1500); return; }
    if (req.url === '/never.woff2') return;
    res.setHeader('content-type', 'text/html; charset=utf-8'); res.end(page(req.url.slice(1)));
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  try {
    const url = `http://127.0.0.1:${server.address().port}`, report = await check({...common, settleMs: 3000, pages: ['late', 'never'].map(name => ({name, url: `${url}/${name}`, viewports: two}))});
    assert.ok(asked.late);
    each(report, (rows, browser) => {
      const say = `${browser} ${JSON.stringify(rows)}`;
      assert.ok(rows.filter(r => r.name === 'late').every(r => r.status === 'checked'), say);
      assert.ok(rows.filter(r => r.name === 'never').every(r => r.status === 'unverified' && /書体の読み込みが終わりません: X（/.test(r.why)), say);     // どの書体かも言う（#253）
    });
  } finally { server.closeAllConnections(); await new Promise(r => server.close(r)); }
});

test('真っ白な画面は合格にせず、見ていない字を名前で出す', {timeout: 180000}, async () => {
  const pages = {白: '', 隠れた画面: '<main style="display:none"><p>本文</p></main>', 枠の奥: '<p>上</p><div style="height:100px;overflow:auto"><div style="height:3000px"></div><p id="low">下</p></div>', 画面の下: '<p>上</p><div style="height:3000px"></div><p>下</p>', 絵だけ: '<svg width="50" height="50"><rect width="50" height="50"/></svg>'}, names = Object.keys(pages);
  await serve(Object.fromEntries(names.map((n, i) => ['/' + i, pages[n]])), async url => {
    each(await check({...common, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two}))}), rows => {
      const of = n => rows.filter(r => r.name === n);
      for (const n of ['白', '隠れた画面']) assert.ok(of(n).length === 2 && of(n).every(r => r.status === 'unverified' && /0件/.test(r.why)), JSON.stringify(of(n)));
      for (const r of of('枠の奥')) assert.deepEqual([r.status, r.texts], ['checked', {seen: 1, notSeen: 1, names: ['#low']}]);
      for (const r of of('画面の下')) assert.deepEqual([r.status, r.texts], ['checked', {seen: 2, notSeen: 0, names: []}]);
      for (const r of of('絵だけ')) assert.equal(r.status, 'checked', JSON.stringify(r));
    });
  });
});

test('hover・focus で出る物は、規則の有無ではなく、本当に見えるようになるかで決める（#233 の監査）', {timeout: 540000}, async () => {
  const css = '.x{opacity:0}.h:hover .x{opacity:1}';
  const bad = {
    '自分の hover と focus-visible': '<style>.b{opacity:0}.b:hover,.b:focus-visible{opacity:1}</style><button class="b" id="t">送信する</button>',
    'style 属性の opacity 0': `<style>${css}</style><div class="h">札<p class="x" id="t" style="opacity:0">出ない文</p></div>`,
    '強い規則に負ける': `<style>${css} #t.x{opacity:0}</style><div class="h">札<p class="x" id="t">出ない文</p></div>`,
    '重ねられない親': `<style>${css}</style><div class="h" style="pointer-events:none">札<p class="x" id="t">出ない文</p></div>`,
    '覆われた親': `<style>${css}</style><div class="box" style="height:90px"><div class="h"><img alt="" width="20" height="20" src="${IMG}"><p class="x" id="t">出ない文</p></div><a class="cover" href="#x"></a></div>`,
    '重ねられない親と focus-within': `<style>${css}.h:focus-within .x{opacity:1}</style><div class="h" style="pointer-events:none"><a href="#x">札</a><p class="x" id="t">出ない文</p></div>`,
    '入れる物が無い focus-within': '<style>.x{opacity:0}.h:focus-within .x{opacity:1}</style><div class="h">札<p class="x" id="t">出ない文</p></div>',
    '親も見えない': '<style>.x,.h{opacity:0}.h:hover,.h:hover .x{opacity:1}</style><div class="h"><p class="x" id="t">出ない文</p></div>',
  };
  const good = {
    '親に重ねる': `<style>${css}</style><div class="h">札<p class="x" id="t">出る文</p></div>`,
    '隣に重ねる': '<style>.x{opacity:0;transition:opacity 1s}.p:hover ~ .x{opacity:1}</style><button class="p">札</button><p class="x" id="t">出る文</p>',
    ':is の中に並べた hover': '<style>.x{opacity:0}.h:is(:hover,:focus-within) .x{opacity:1}</style><div class="h">札<p class="x" id="t">出る文</p></div>',
    ':is の中の hover': '<style>.x{opacity:0}.x:is(:where(.h):hover *){opacity:1}</style><div class="h">札<p class="x" id="t">出る文</p></div>',
    '親の hover か自分の focus': `<style>${css}.x:focus-visible{opacity:1}</style><div class="h">札<button class="x" id="t">写す</button></div>`,
    'focus で出る飛ばしリンク': '<style>.x{opacity:0}.x:focus{opacity:1}</style><a class="x" id="t" href="#x">本文へ</a><p>本文</p>',
    '画面の下の札': '<style>.x{opacity:0}.h:has(.p:hover) .x{opacity:1}</style><div class="h" style="padding-top:450px"><p class="x" id="t">出る文</p><p class="p" style="margin-top:300px">札</p></div>',
  };
  const all = {...bad, ...good}, names = Object.keys(all);
  await serve(Object.fromEntries(names.map((n, i) => ['/' + i, all[n]])), async url => {
    each(await check({...common, jobs: 4, pages: names.map((name, i) => ({name, url: `${url}/${i}`, viewports: two}))}), (rows, browser) => {
      every(names, name => {
        const mine = rows.filter(r => r.name === name), hits = mine.filter(r => r.check === 'hidden' && r.target.startsWith('#t')), say = `${browser} ${name} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.status === 'checked').length, 2, say);
        if (name in bad) assert.ok(hits.length >= 2, say); else assert.equal(hits.length, 0, say);
      });
    });
  });
});

test('allow の by は、書いた相手による指摘だけを許す（#233）', {timeout: 360000}, async () => {
  const page = `<div class="outer" style="width:60px;overflow:hidden"><div class="inner" style="width:90px;overflow:hidden"><p id="cut" style="width:200px">二重に切られる長い文字です</p></div></div>
<div class="box"><p id="hid">二重に隠れる</p><div class="cover" id="low" style="background:#eee"></div><div class="cover" id="high" style="background:#fff"></div></div>`;
  await serve({'/': page}, async url => {
    const run = allow => check({...common, pages: [{url: url + '/', viewports: two, allow}]});
    const all = [['clipped', '#cut', '.inner'], ['clipped', '#cut', '.outer'], ['occluded', '#hid', '#low'], ['occluded', '#hid', '#high']]
      .map(([check, selector, by]) => ({check, selector, by, why: '試験'}));
    each(await run(all), rows => assert.ok(!rows.some(r => r.status === 'failed'), JSON.stringify(rows)));
    for (let i = 0; i < all.length; i++)
      each(await run(all.filter((_, k) => k !== i)), rows => {
        const bad = rows.filter(r => r.status === 'failed');
        assert.equal(bad.length, 2, `${all[i].by} ${JSON.stringify(rows)}`);
        assert.ok(bad.every(r => r.check === all[i].check && r.by.includes(all[i].by.slice(1))), JSON.stringify(bad));
      });
    // 当たらない宣言・数の違い・引用先に無い決定で落ちる（#236）
    const more = (extra, edit = {}) => check({...common, ...edit, pages: [{url: url + '/', viewports: two, allow: [...all, ...extra]}]});
    const say = r => r.results.filter(x => x.status === 'failed').map(x => `${x.check} ${x.detail}`).join('\n');
    assert.match(say(await more([{check: 'spill', selector: '#none', why: '試験'}])), /^allow どの画面でも当たりません/);
    assert.equal(say(await more([{check: 'flash', selector: '#none', why: '試験'}])), '', '時間で変わる物を、当たらないだけで落とした');
    const counted = n => all.map((a, i) => i ? a : {...a, measured: {count: n}});
    const same = {url: url + '/', viewports: two, allow: counted(1)}, two2 = {...same, name: '2枚目'};
    const good = await check({...common, pages: [same, two2]});
    assert.equal(say(good), '');
    assert.ok(good.notes.some(n => n.startsWith('2 ページ・allow clipped #cut') && n.includes('1 個まで')), JSON.stringify(good.notes));
    assert.match(good.warnings.join(), /^数を書いていない許し（allow）が \d+ 種類/);
    const held = await check({...common, pages: [{...same, allow: [{...all[0], undecided: '本人に聞いている'}, ...all.slice(1)]}]});
    assert.match(held.warnings[0], /判断待ちの宣言が 1 件.*本人に聞いている/);
    assert.match(say(await check({...common, pages: [{...same, allow: counted(3)}]})), /実測 1・宣言 3/);
    const gone = await check({...common, pages: [{...same, allow: [...all, {check: 'spill', selector: '#none', why: '試験'}]}, {url: url + '/none', viewports: two, allow: [{check: 'spill', selector: '#other', why: '試験'}]}]});
    assert.ok(gone.results.some(x => x.check === 'status') && !gone.results.some(x => x.target?.includes('#other')), '測れなかったページの宣言を、当たらないと言った');
    const cited = [{...all[0], decision: {id: '9999', says: '無い決定の文です'}}, ...all.slice(1)];
    assert.match(say(await check({...common, pages: [{...same, allow: cited}]})), /^decision .*decisions（決定の記録/);
    await assert.rejects(more([{check: 'spill', selector: '#cut', why: '決定12 のとおり'}]), /文だけの引用/);
    for (const measured of [{count: 0}, {count: 1, px: 2}, 3]) await assert.rejects(more([{check: 'spill', selector: '#cut', why: '試験', measured}]), /measured は/);
    await assert.rejects(more([{check: 'flash', selector: '#cut', why: '試験', measured: {count: 1}}]), /measured は/);
    await assert.rejects(run([{check: 'hidden', selector: '#cut', by: '#x', why: '試験'}]), /by は/);
    await assert.rejects(run([{check: 'clipped', selector: '#cut', by: '', why: '試験'}]), /by は/);
  });
});

test('最初から読めなければならない物と、スクロールで届けばよい物を分ける（#218）', {timeout: 540000}, async () => {
  const col = (style, tail = '') => `<div id="col" style="width:200px;height:100px;${style}"><p>一行目</p><p style="height:100px">二行目</p><p id="source">出典の名前</p>${tail}</div>`;
  const pages = {
    '/col': col('overflow:auto'), '/snap': col('overflow:auto;scroll-snap-type:y proximity;scroll-behavior:smooth', '<p style="height:300px">続き</p>'),
    '/hidden': col('overflow:hidden'), '/open': col('overflow:visible'), '/inert': col('overflow:auto').replace('<div', '<div inert'),
    '/low': '<div style="height:900px"></div><p id="source">出典</p>',
    '/lock': '<style>html{overflow:hidden}</style><div style="height:900px"></div><p id="source">出典</p>',
    '/under': '<div class="box"><p id="source">出典</p><div class="cover" style="background:#fff"></div></div>',
    '/clear': '<div class="box"><p id="source">出典</p><a class="cover" href="#x"></a></div>',
    '/faint': '<p id="source" style="opacity:0">出典</p>', '/none': '<p id="source" style="display:none">出典</p>',
    '/fixed': '<div style="height:20px;overflow:hidden"><p id="source" style="position:fixed;top:200px">出典</p></div>',
    '/half': '<div style="height:30px;overflow:auto;width:200px"><p id="source">出典の一行目<br>出典の二行目</p></div>',
  };
  //            [最初から, スクロールで]  true は読める
  const want = {'/col': [false, true], '/snap': [false, true], '/hidden': [false, false], '/open': [true, true], '/inert': [false, false],
    '/low': [false, true], '/lock': [false, false], '/under': [false, false], '/clear': [true, true], '/faint': [false, false],
    '/none': [false, false], '/fixed': [true, true], '/half': [false, true], '/col#none': [false, false]};
  await serve(pages, async url => {
    const list = Object.keys(want).flatMap(path => ['load', 'scroll'].map(at => ({name: `${path} ${at}`, url: url + path, viewports: two, visible: [{selector: path.endsWith('#none') ? '#nothing' : '#source', at}]})));
    each(await check({...common, jobs: 4, pages: list}), (rows, browser) => {
      for (const [path, [load, scroll]] of Object.entries(want)) for (const [at, ok] of [['load', load], ['scroll', scroll]]) {
        const mine = rows.filter(r => r.name === `${path} ${at}`), bad = mine.filter(r => r.check === 'unseen');
        assert.equal(mine.filter(r => r.status === 'checked').length, 2, JSON.stringify(mine));
        assert.equal(bad.length, ok ? 0 : 2, `${browser} ${path} ${at} ${JSON.stringify(mine)}`);
      }
    });
    await assert.rejects(check({...common, pages: [{url, viewports: two, visible: [{selector: '#a'}]}]}), /at（load か scroll）/);
  });
});

test('読めなければならない要素は、自分の枠・字の大きさ・切り抜きも見る（#218 の監査）', {timeout: 540000}, async () => {
  const p = (style, text = '出典の名前がとても長い') => `<p id="s" style="${style}">${text}</p>`;
  //             [中身, 最初から, スクロールで]  null は「確かめられない」
  const cases = {
    'そのまま': [p(''), true, true],
    '自分の枠で省略': [p('width:60px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis'), false, false],
    '自分がスクロール枠': ['<div id="s" style="width:200px;height:30px;overflow:auto">一行目<br>二行目<br>三行目</div>', false, true],
    '行数の指定': [p('width:100px;display:-webkit-box;-webkit-line-clamp:1;-webkit-box-orient:vertical;overflow:hidden', '一行目は読めるが二行目は切れる出典'), false, false],
    '読み上げ専用': [p('position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap'), false, false],
    '詰めた見出し': ['<h2 id="s" style="margin:20px 0;font-size:40px;line-height:30px;width:300px">詰めた見出しの文字を二行</h2>', true, true],
    '箱はあるが字が出ていない': ['<p id="s" style="height:24px"><span style="display:none">出典</span></p>', false, false],
    'clip で下だけ': [p('position:absolute;clip:rect(0,400px,14px,0)'), false, false],
    'clip-path で下だけ': [p('clip-path:inset(0 0 40% 0)'), false, false],
    'clip だけ': [p('position:absolute;clip:rect(0,20px,20px,0)'), false, false],
    '字の大きさ 0': [p('font-size:0;height:24px'), false, false],
    '一部だけ字の大きさ 0': [p('', '出典<span style="font-size:0">の名前</span>'), false, false],
    'clip-path で全部': [p('clip-path:inset(100%)'), false, false],
    'clip-path で右半分': [p('width:180px;clip-path:inset(0 50% 0 0)'), false, false],
    '字の色が透明': [p('color:transparent'), false, false],
    'filter で透明': [p('filter:opacity(0)'), false, false],
    '短い字が重なる': ['<div class="box">' + p('') + '<p style="position:absolute;left:0;top:0">値段</p></div>', false, false],
    '端だけ覆われる': ['<div class="box">' + p('') + '<i style="position:absolute;left:0;top:0;width:20px;height:24px;background:#fff"></i></div>', false, false],
    '閉じた折りたたみ': ['<details><summary>開く</summary>' + p('') + '</details>', false, false],
    '閉じて操作もできない折りたたみ': ['<details inert><summary>開く</summary>' + p('') + '</details>', false, false],
    'mask': [p('-webkit-mask-image:linear-gradient(#000,transparent);mask-image:linear-gradient(#000,transparent)'), null, null],
  };
  const names = Object.keys(cases);
  await serve(Object.fromEntries(names.map((n, i) => ['/' + i, cases[n][0]])), async url => {
    const list = names.flatMap((name, i) => ['load', 'scroll'].map(at => ({name: `${name} ${at}`, url: `${url}/${i}`, viewports: two, visible: [{selector: '#s', at}]})));
    each(await check({...common, jobs: 4, pages: list}), (rows, browser) => {
      every(names.flatMap(name => [[name, 'load', cases[name][1]], [name, 'scroll', cases[name][2]]]), ([name, at, want]) => {
        const mine = rows.filter(r => r.name === `${name} ${at}`), say = `${browser} ${name} ${at} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.check === 'unseen').length, want === false ? 2 : 0, say);
        assert.equal(mine.filter(r => r.status === 'unverified' && r.why.includes('mask')).length, want === null ? 2 : 0, say);
      });
    });
  });
});

test('束に分けた合計が予定の全件と合い、欠けたら確かめられなかったにする（#232）。404 を測らない（#217）', {timeout: 540000}, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'render-progress-'));
  const log = join(dir, 'progress.txt');
  process.env.HARNESS_STAGE_PROGRESS = log;
  const read = () => readFileSync(log, 'utf8').trim().split('\n').map(l => l.split('\t'));
  try {
    await serve({'/a': '<p>一</p>', '/b': '<p>二</p>', '/c': '<p style="width:20px;white-space:nowrap">はみ出す文字</p>', '/nf': [404, '<p>お探しのページはありません</p>'],
      '/move': '<style>@keyframes m{to{left:9px}} p{position:relative;animation:m 60s}</style><p>動き続ける</p>'}, async url => {
      const of = (...paths) => paths.map(p => ({url: url + p, viewports: two}));
      const good = await check({...common, jobs: 3, pages: of('/a', '/b', '/a')});
      assert.deepEqual([good.plan.total, good.plan.measured, good.plan.left], [12, 12, []]);
      assert.ok(good.results.every(r => r.status === 'checked'), JSON.stringify(good.results));
      const rows = read(), names = kind => rows.filter(r => r[0] === kind).map(r => r[1]).sort();
      assert.equal(new Set(names('plan')).size, 12);
      assert.deepEqual(names('plan'), names('done'));

      rmSync(log);
      const lost = await check({...common, settleMs: 2500, jobs: 2, browsers: ['chromium'], pages: of('/a', '/move', '/c')});
      assert.deepEqual([lost.plan.total, lost.plan.measured, lost.plan.left.length], [6, 4, 2], JSON.stringify(lost.results));
      assert.ok(lost.plan.left.every(id => id.includes('/move')));
      assert.ok(lost.results.some(r => r.status === 'unverified' && r.left?.length === 2 && r.why.includes('6 件のうち 2 件')));
      assert.equal(read().filter(r => r[0] === 'failed' && r[1].includes('/c')).length, 2);
      assert.equal(read().filter(r => r[0] !== 'plan').length, 4);

      const dead = await check({...common, chromiumChannel: 'no-such-channel', jobs: 2, pages: of('/a')});
      assert.deepEqual([dead.plan.measured, dead.plan.left.length], [2, 2]);
      assert.ok(dead.plan.left.every(id => id.startsWith('chromium')));

      const nf = await check({...common, browsers: ['chromium'], pages: [...of('/nf'), {...of('/nf')[0], name: '404', status: 404}, {...of('/a')[0], name: '見かけ', status: 404}]});
      const bad = nf.results.filter(r => r.status === 'failed');
      assert.deepEqual(bad.map(r => [r.check, r.name]), [['status', undefined], ['status', undefined], ['status', '見かけ'], ['status', '見かけ']], JSON.stringify(nf.results));
      assert.equal(nf.results.filter(r => r.status === 'checked' && r.name === '404').length, 2);
      await assert.rejects(check({...common, jobs: 0, pages: of('/a')}), /jobs は/);
      await assert.rejects(check({...common, browsers: ['firefox'], pages: of('/a')}), /対象0件/);
    });
  } finally { delete process.env.HARNESS_STAGE_PROGRESS; rmSync(dir, {recursive: true}); }
});
