// web_style_check の試験（#224）。合成の画面で、文字スタイル表に無い字・宣言の増減・組み立てた出力の全ページを見る
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { check, keyOf, tableOf } from '../engine/web_style_check.mjs';
import { atCorner, everyCorner } from './mouse_corner.mjs';

const TOOL = fileURLToPath(new URL('../engine/web_style_check.mjs', import.meta.url));
const VARS = {
  collections: {Type: {modes: ['PC', 'SP'], defaultMode: 'PC', variables: [{name: 'Size/M', values: {PC: 16, SP: 14}}, {name: 'LH/M', values: {PC: {alias: 'Raw/24'}, SP: 20}}]}, Raw: {modes: ['v'], defaultMode: 'v', variables: [{name: 'Raw/24', values: {v: 24}}]}},
  textStyles: [
    {name: 'Body/M', fontName: {family: 'Inter', style: 'Regular'}, fontSize: 16, lineHeight: {unit: 'PIXELS', value: 24}, letterSpacing: {unit: 'PERCENT', value: 0}, bound: {fontSize: 'Size/M', lineHeight: 'LH/M'}},
    {name: 'Title', fontName: {family: 'Inter', style: 'Semi Bold Italic'}, fontSize: 20, lineHeight: {unit: 'PERCENT', value: 140}, letterSpacing: {unit: 'PERCENT', value: 5}, bound: {}},
    {name: 'Auto', fontName: {family: 'Inter', style: 'Medium'}, fontSize: 12, lineHeight: {unit: 'AUTO'}, letterSpacing: {unit: 'PIXELS', value: -0.5}, bound: {}},
  ]};
const CSS = '<meta charset="utf-8"><style>body{margin:0;font:400 16px/24px sans-serif} h1{font:600 20px/1.4 sans-serif;letter-spacing:.05em;margin:0} .auto{font:500 12px/normal sans-serif;letter-spacing:-.5px} .off{font-size:15px} input{font:inherit;letter-spacing:0}</style>';
const GOOD = '<h1>見出し</h1><p>本文</p><p class="auto">注</p><p style="font-size:14px;line-height:20px">スマホの本文</p>';

test('Figma の文字スタイルを px の表にする。モードごとの値も入る', () => {
  const t = tableOf(VARS);
  assert.deepEqual(t.unread, []);
  assert.deepEqual(t.styles.map(keyOf), ['16px/400/24px/0px', '14px/400/20px/0px', '20px/600/28px/1px', '12px/500/normal/-0.5px']);
  const odd = structuredClone(VARS);
  odd.textStyles[1].fontName.style = 'W7'; odd.textStyles[2].lineHeight = 'MIXED'; odd.textStyles[0].bound.fontSize = 'none';
  assert.deepEqual(tableOf(odd).unread.sort(), ['Auto（行の高さ）', 'Body/M（大きさ・字間）', 'Title（太さ）']);
});

test('表に無い組の字で落ち、宣言した件数のときだけ通る（#224）', {timeout: 240000}, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'web-style-')), pages = {
    '/': GOOD, '/off': GOOD + '<p class="off">外れ</p><p class="off">外れ2</p>', '/one': GOOD + '<p class="off">外れ</p>', '/three': GOOD + '<p class="off">1</p><p class="off">2</p><p class="off">3</p>',
    '/weight': '<p style="font-weight:700">太い</p>', '/lh': '<p style="line-height:22px">行</p>', '/ls': '<p style="letter-spacing:1px">字間</p>', '/normal': '<p style="line-height:normal">行</p>',
    '/input': '<p>本文</p><input class="off" value="入力">', '/holder': '<p>本文</p><input class="off" placeholder="例">', '/select': '<p>本文</p><select class="off" style="line-height:24px;letter-spacing:0"><option>選択</option></select>', '/area': '<p>本文</p><textarea class="off" style="font:400 15px/24px serif;letter-spacing:0">長い</textarea>', '/field': '<p>本文</p><input value="入力">', '/shadow': '<p>本文</p><div id="h"></div><script>h.attachShadow({mode:"open"}).innerHTML="<b style=font-weight:900>影</b>"</script>',
    '/hidden': '<p>本文</p><p class="off" style="display:none">無</p><p class="off" style="visibility:hidden">無</p><p class="off" style="opacity:0">無</p><p class="off" style="position:absolute;width:1px;height:1px;overflow:hidden">読み上げ</p><script class="off">1</script><details><summary>開く</summary><p class="off">中</p></details>',
    '/open': '<p>本文</p><details><summary>開く</summary><p class="off">中</p></details>', '/span': '<p>本文</p><p><span class="off" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">切る字</span></p>', '/clip': '<p>本文</p><span style="overflow:clip"><b class="off">切る字</b></span>', '/late': '<p>本文</p><script>setTimeout(()=>{const p=document.createElement("p");p.className="off";p.textContent="あとの字";document.body.append(p)},400)</script>', '/none': '<p style="display:none">無</p>', '/corner': '<style>body{margin:8px} html:hover p{font-size:15px}</style><p>本文</p>', '/ignored': '<p>本文</p><div class="badge"><b class="off">下書き</b></div>',
  };
  const server = createServer((q, r) => { const p = pages[decodeURI(q.url)]; r.statusCode = p === undefined ? 404 : 200; r.setHeader('content-type', 'text/html; charset=utf-8'); r.end('<!doctype html>' + CSS + (p ?? '無い')); });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  try {
    const url = `http://127.0.0.1:${server.address().port}`, viewport = {width: 800, height: 600}, both = ['chromium', 'webkit'];
    writeFileSync(join(dir, 'variables.json'), JSON.stringify(VARS)); writeFileSync(join(dir, 'log.md'), '7. 2026-12-01 この字は残してよい\n');
    const conf = (paths, edit = {}) => ({chromiumChannel: process.env.HARNESS_TEST_CHROME_CHANNEL, browsers: both, decisions: ['log.md'], styles: {kind: 'figma', file: 'variables.json'}, pages: [paths].flat().map(p => ({name: p, url: url + p, viewport})), ...edit});
    const run = (paths, edit) => check(conf(paths, edit), dir), bad = r => r.results.filter(x => x.status !== 'checked');
    const good = await run('/');
    assert.deepEqual(bad(good), []);
    assert.deepEqual([good.styles, good.results[0].texts, good.results[0].off], [4, 4, 0]);
    for (const [path, key, count] of [['/off', '15px/400/24px/0px', 2], ['/weight', '16px/700/24px/0px', 1], ['/lh', '16px/400/22px/0px', 1], ['/ls', '16px/400/24px/1px', 1], ['/normal', '16px/400/normal/0px', 1], ['/input', '15px/400/-/0px', 1], ['/holder', '15px/400/-/0px', 1], ['/select', '15px/400/-/0px', 1], ['/area', '15px/400/24px/0px', 1], ['/shadow', '16px/900/24px/0px', 1]]) {
      const b = bad(await run(path));
      assert.deepEqual(b.map(x => [x.browser, x.check, x.target, x.count]), both.map(n => [n, 'style', key, count]), `${path} ${JSON.stringify(b)}`);
    }
    assert.deepEqual(bad(await run('/field')), [], '行の高さの効かない欄を落とした');
    assert.deepEqual(bad(await run('/hidden')), [], '見えない字を数えた');
    const opened = conf('/open'); opened.pages[0].steps = [{click: 'summary'}];
    assert.equal(bad(await check(opened, dir)).length, 2, '開いた後の字を見ていない');
    // マウスが左上に載って始まっても、載り直しても、重ねていないときの字を見る（GitHub の Linux で見つかった件）
    await everyCorner(() => run('/corner'), r => assert.deepEqual(bad(r), []));
    const stuck = await atCorner(() => run('/corner'), {stuck: true});
    assert.ok(stuck.results.some(x => x.browser === 'chromium' && x.status === 'unverified' && /マウスが画面の上に載ったまま.*html/.test(x.why)) && !stuck.results.some(x => x.status === 'failed'), JSON.stringify(stuck.results));
    const none = bad(await run('/none'));
    assert.ok(none.every(x => x.status === 'unverified') && none.filter(x => /1つもありません/.test(x.why)).length === 2, JSON.stringify(none));
    assert.match(bad(await run('/zzz'))[0].detail, /HTTP 404/);
    assert.equal(bad(await run('/ignored')).length, 2);
    // 行の中の要素の overflow は効かないので、読み上げ専用の字と間違えない。あとから出る字も測る
    for (const p of ['/span', '/clip', '/late']) assert.equal(bad(await run(p)).filter(r => r.check === 'style').length, 2, p);
    assert.ok((await run('/open')).results.find(r => r.status === 'checked').hidden >= 1);
    const held = await run('/ignored', {ignore: [{selector: '.badge', why: '下書きの帯'}]});
    assert.deepEqual([bad(held), held.results.find(r => r.status === 'checked').ignored], [[], 1]);
    assert.ok(held.notes.some(n => /測らない字: \.badge の \d+ 件 — 下書きの帯/.test(n)), JSON.stringify(held.notes));
    assert.ok(bad(await run('/ignored', {ignore: [{selector: '.gone', why: 'x'}]})).some(r => r.check === 'ignore' && /宣言が古い/.test(r.detail)));

    // 宣言。件数が合うときだけ通る
    const known = (count, more = {}) => ({known: [{style: '15px/400/24px/0px', measured: {count}, why: '差し替え待ち', decision: {id: '7', says: 'この字は残してよい'}, ...more}]});
    const ok = await run('/off', known(2));
    assert.deepEqual(bad(ok), []);
    assert.ok(ok.notes.some(n => n.includes('15px/400/24px/0px の 2 件を認めました — 差し替え待ち（決定 7')), JSON.stringify(ok.notes));
    for (const [path, rx] of [['/three', /増えました（実測 3・宣言 2）/], ['/one', /減りました（実測 1・宣言 2）/], ['/', /当たる字がありません/]]) {
      const b = bad(await run(path, known(2)));
      assert.ok(b.length === 2 && b.every(x => x.check === 'known' && rx.test(x.detail)), `${path} ${JSON.stringify(b)}`);
    }
    assert.match(bad(await run('/off', known(2, {decision: {id: '8', says: 'この字は残してよい'}}))).map(x => x.detail).join(), /記録にありません/);
    // ページごとの宣言は、別のページで増えた分を隠さない。測れないページがあるときは、減ったと言わない
    const paged = await run(['/off', '/one'], known(2, {page: '/off'}));
    assert.deepEqual(bad(paged).map(x => [x.check, x.count]), [['style', 1], ['style', 1]]);
    const broken = bad(await run(['/one', '/zzz'], known(2)));
    assert.ok(broken.length && broken.every(x => x.check !== 'known'), JSON.stringify(broken));

    // 組み立てた出力の全部のページ
    mkdirSync(join(dir, 'out/a b'), {recursive: true}); mkdirSync(join(dir, 'out/old'));
    for (const f of ['index.html', 'off/index.html', 'old/x.html', 'a b/index.html']) { mkdirSync(join(dir, 'out', f, '..'), {recursive: true}); writeFileSync(join(dir, 'out', f), ''); }
    pages['/off/'] = pages['/off']; pages['/a b/'] = GOOD;
    const site = {pages: undefined, site: {dir: 'out', url: url + '/', viewport, exclude: [{path: '/old/*', why: '旧版'}]}};
    const all = await run([], site);
    assert.deepEqual(all.results.filter(x => x.status === 'checked' && x.browser === 'chromium').map(x => x.name), ['/a b/', '/', '/off/']);
    assert.deepEqual(bad(all).map(x => x.count), [2, 2]);
    assert.ok(all.notes.some(n => n.includes('/old/x.html — 旧版')));
    assert.match(bad(await run([], {...site, site: {...site.site, exclude: [...site.site.exclude, {path: '/gone/', why: 'x'}]}}))[0].detail, /宣言が古い/);

    // 案件が書いた表
    writeFileSync(join(dir, 'table.json'), JSON.stringify({styles: [{name: 'x', size: 15, weight: 400, lineHeight: 24, letterSpacing: 0}]}));
    assert.deepEqual([...new Set(bad(await run('/off', {styles: {kind: 'table', file: 'table.json'}})).map(x => x.target))].length, 4);

    for (const [edit, rx] of [[{styles: undefined}, /styles には/], [{styles: {kind: 'figma', file: 'none.json'}}, /読めません/], [{styles: {kind: 'table', file: 'variables.json'}}, /表の形/], [{styles: {kind: 'figma', file: 'table.json'}}, /textStyles/], [{pages: []}, /対象0件/], [known(0), /known には/], [known(2, {style: '15px'}), /known には/],
      [known(2, {page: 'x'}), /page が/], [known(2, {why: ''}), /理由/], [{known: [...known(2).known, ...known(3).known]}, /同じ宣言/], [{ignore: [{selector: 'x'}]}, /ignore には/], [{site: {dir: 'none', url, viewport}}, /出力を読めません/], [{site: {dir: 'out/old/none'}}, /site には/], [{decisions: ['none.md']}, /読めません/]]) await assert.rejects(run('/', edit), rx, String(rx));
    const twice = conf(['/', '/']); await assert.rejects(check(twice, dir), /重なって/);
    const steps = conf('/'); steps.pages[0].steps = [{tap: 'x'}]; await assert.rejects(check(steps, dir), /steps/);

    symlinkSync(TOOL, join(dir, 'link.mjs'));            // リンク越しに呼んでも、測らずに 0 で終わらない
    const cli = (c, tool = TOOL) => new Promise(done => { writeFileSync(join(dir, 'c.json'), JSON.stringify(c)); spawn(process.execPath, [tool, '--root', dir, '--jobs', '2', join(dir, 'c.json')], {stdio: 'ignore'}).on('close', done); });
    assert.equal(await cli(conf('/off'), join(dir, 'link.mjs')), 1);
    assert.deepEqual([await cli(conf('/')), await cli(conf('/off')), await cli(conf('/none')), await cli({})], [0, 1, 2, 2]);
  } finally { server.closeAllConnections(); await new Promise(r => server.close(r)); rmSync(dir, {recursive: true}); }
});
