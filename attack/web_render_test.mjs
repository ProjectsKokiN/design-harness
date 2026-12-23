// web_render_check の試験（候補1・#176・#177）。正常なページは両ブラウザ・両方の高さで違反0、
// 壊し方ごとに、その種類の違反で落ちることを見る。
// 正常なページには line-clamp で切った本文を置く（切られて描画されない行を「隠れている」と数えない・#189）。
// 正常なページには、本文の上に重なる PREVIEW の帯（下書きだけに出る）を置き、ignore で外す（#192）。
import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { check } from '../engine/web_render_check.mjs';

const IMG = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60"><rect width="100" height="60" fill="#888"/></svg>');

function html(broken) {
  const anim = broken === 'flash'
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
${broken === 'cancel' ? "setTimeout(()=>{document.getElementById('img').style.animation='none'},100);" : ''}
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

test('スクロール後に読める文字と、枠で切れたままの文字を区別します', {timeout: 60000}, async () => {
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

test('正常なページは違反0、壊し方ごとにその種類で落ちる', {timeout: 600000}, async () => {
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

// ── #233・#218・#232・#217 ──
async function serve(pages, run) {
  const server = createServer((req, res) => {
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
const each = (report, fn) => { for (const browser of ['chromium', 'webkit']) fn(report.results.filter(r => r.browser === browser), browser); };

test('意図した作りは数えず、型ごとの件数を出す。本物は残る（#233）', {timeout: 120000}, async () => {
  const page = `<style>
.tip{opacity:0} .host:hover .tip{opacity:1}
.skip{visibility:hidden} .host:focus-within .skip{visibility:visible}
@media (hover:hover){ .nest{ & .deep{opacity:0} &:hover .deep{opacity:100%} } }
.btn{opacity:0} .btn:hover{opacity:1}
.dim{opacity:0} .host:hover .dim{opacity:.5}
</style>
<h2 id="tight" style="margin:0 0 20px;font-size:40px;line-height:30px;width:300px">行の高さ</h2>
<h2 id="tall" style="margin:0 0 60px;font-size:40px;line-height:30px;width:300px;height:30px">高さを決めた枠に<br>二行目が入る</h2>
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
    });
  });
});

test('字の重なり・枠線・影・疑似要素の字は、塗っている物として数える（#233 の監査）', {timeout: 180000}, async () => {
  const over = (style, inside = '', tag = 'p') => `<${tag} style="position:absolute;left:0;top:0;${style}">${inside}</${tag}>`;
  const box = (more, text = '下になる文字の列です') => `<div class="box" style="width:300px;height:80px"><p id="t">${text}</p>${more}</div>`;
  const bad = {
    '短い字': box(over('', '値段'), 'とても長い見出しの文字がここに入ります'),
    '半行ずれた字': box('<div class="cover" style="padding-top:12px">ずれて重なる説明の文</div>'),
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
      for (const name of names) {
        const mine = rows.filter(r => r.name === name), hits = mine.filter(r => r.status === 'failed'), say = `${browser} ${name} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.status === 'checked').length, 2, say);
        // クリップの試験だけは、切られた字そのものが clipped になる（重なりには数えない）
        if (name in bad) assert.equal(hits.filter(r => r.check === 'occluded' && r.target === '#t').length, 2, say);
        else assert.ok(!hits.some(r => r.check === 'occluded') && (name === '枠に切られた字' || !hits.some(r => r.check !== 'spill')), say);
      }
    });
  });
});

test('hover・focus で出る物は、規則の有無ではなく、本当に見えるようになるかで決める（#233 の監査）', {timeout: 180000}, async () => {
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
      for (const name of names) {
        const mine = rows.filter(r => r.name === name), hits = mine.filter(r => r.check === 'hidden' && r.target.startsWith('#t')), say = `${browser} ${name} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.status === 'checked').length, 2, say);
        if (name in bad) assert.ok(hits.length >= 2, say); else assert.equal(hits.length, 0, say);
      }
    });
  });
});

test('allow の by は、書いた相手による指摘だけを許す（#233）', {timeout: 120000}, async () => {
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

test('最初から読めなければならない物と、スクロールで届けばよい物を分ける（#218）', {timeout: 180000}, async () => {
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

test('読めなければならない要素は、自分の枠・字の大きさ・切り抜きも見る（#218 の監査）', {timeout: 180000}, async () => {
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
      for (const name of names) for (const [at, want] of [['load', cases[name][1]], ['scroll', cases[name][2]]]) {
        const mine = rows.filter(r => r.name === `${name} ${at}`), say = `${browser} ${name} ${at} ${JSON.stringify(mine)}`;
        assert.equal(mine.filter(r => r.check === 'unseen').length, want === false ? 2 : 0, say);
        assert.equal(mine.filter(r => r.status === 'unverified' && r.why.includes('mask')).length, want === null ? 2 : 0, say);
      }
    });
  });
});

test('束に分けた合計が予定の全件と合い、欠けたら確かめられなかったにする（#232）。404 を測らない（#217）', {timeout: 180000}, async () => {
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
      const lost = await check({...common, settleMs: 700, jobs: 2, browsers: ['chromium'], pages: of('/a', '/move', '/c')});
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
