// web_contrast_check の試験（#230）。枠・フォーカス・選択の印が 3:1 に届かないときに知らせ、飾りの線・操作できない部品では知らせない
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { check } from '../engine/web_contrast_check.mjs';
import { atCorner, everyCorner } from './mouse_corner.mjs';

const TOOL = fileURLToPath(new URL('../engine/web_contrast_check.mjs', import.meta.url));
const CSS = '<!doctype html><meta charset="utf-8"><style>body{margin:20px;background:#fff;font:16px sans-serif} *{box-sizing:border-box} input,button,select{appearance:none;border:1px solid #767676;background:#fff;color:#000;height:40px} :focus-visible{outline:2px solid #000} a{color:#000}</style>';
const BLUE = '#7096f8';               // 白に対して 2.84:1（Issue の実例）
const P = {
  '/good': '<input id="a"><button>送る</button><a href="#">次へ</a><hr><div style="border:1px solid #eee">カード</div>',
  '/border': `<input id="a" style="border-color:${BLUE}">`, '/filled': '<input id="a" style="border-color:#eee;background:#333">', '/pale': '<input id="a" style="border:0;background:#eee">',
  '/button': `<button style="border-color:${BLUE}">送る</button>`, '/text': '<button style="border:0;background:#eee">字で分かる</button>', '/off': `<input disabled style="border-color:#eee"><button aria-disabled="true" style="border-color:#eee">不可</button><a href="#">x</a>`,
  '/dark': '<style>:focus-visible{outline-color:#fff}</style><div style="background:#111;padding:9px"><input style="border-color:#333;background:#111"></div>', '/half': '<input style="border-color:rgba(0,0,0,.2)">',
  '/outline': `<style>:focus-visible{outline-color:${BLUE}}</style><a href="#">次へ</a>`, '/shadow': `<style>:focus-visible{outline:0;box-shadow:0 0 0 2px ${BLUE}}</style><a href="#">次へ</a>`, '/two': `<style>:focus-visible{outline:2px solid #fff;box-shadow:0 0 0 4px #000}</style><a href="#">次へ</a>`,
  '/nofocus': '<style>:focus-visible{outline:0}</style><a href="#">次へ</a>', '/inset': '<style>:focus-visible{outline:2px solid #fff;outline-offset:-4px}</style><button style="background:#222;color:#fff">濃い</button>', '/fillfocus': '<style>:focus-visible{outline:0;background:#fafafa}</style><a href="#">次へ</a>',
  '/tab': `<style>[role=tab]{border:0;background:none}[aria-selected=true]{border-bottom:3px solid ${BLUE}}</style><button role="tab" aria-selected="true">一</button><button role="tab">二</button>`, '/tabok': '<style>[role=tab]{border:0;background:none}[aria-selected=true]{border-bottom:3px solid #0017c1}</style><button role="tab" aria-selected="true">一</button>',
  '/pseudo': `<style>[aria-current]{position:relative}[aria-current]::before{content:"";position:absolute;left:0;bottom:0;width:9px;height:2px;background:${BLUE}}</style><a href="#" aria-current="page">いま</a>`, '/bold': '<a href="#" aria-current="page" style="font-weight:700">いま</a>',
  '/corner': '<style>html:hover input{border-color:#eee}</style><input><img src="/slow">', '/fade': '<style>input{transition:border-color 1.2s} html:hover input{border-color:#eee;transition:none}</style><input><img src="/slow">',
  '/plain': '<p>字だけの画面</p>',
  '/icon': `<a href="#" class="on"><svg width="9" height="9"><rect width="9" height="9" fill="${BLUE}"/></svg>x</a>`, '/native': '<input type="checkbox" checked style="appearance:auto">',
  '/line': `<div class="meter" style="border:1px solid #ddd">x</div><i class="bar" style="display:block;height:2px;width:50px;background:#ddd"></i>`, '/image': '<div style="background:linear-gradient(#fff,#000);padding:9px"><input></div>', '/bare': '<div style="border:1px solid #767676"><input style="border:0;background:none"></div>',
};

test('枠・フォーカス・選択の印が 3:1 に届かないと知らせ、飾り・操作できない物では知らせない（#230）', {timeout: 1200000}, async () => {
  const server = createServer((q, r) => { if (q.url === '/slow') { setTimeout(() => r.end(), 500); return; } r.statusCode = P[q.url] ? 200 : 404; r.setHeader('content-type', 'text/html; charset=utf-8'); r.end(CSS + (P[q.url] ?? '')); }), dir = mkdtempSync(join(tmpdir(), 'web-contrast-'));
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  try {
    const url = `http://127.0.0.1:${server.address().port}`, conf = (path, edit = {}) => ({chromiumChannel: process.env.HARNESS_TEST_CHROME_CHANNEL, browsers: ['chromium', 'webkit'], pages: [{name: path, url: url + path, viewport: {width: 800, height: 600}}], ...edit});
    const run = (path, edit) => check(conf(path, edit)), zero = x => x.status === 'unverified' && /0件/.test(x.why), low = r => r.results.filter(x => x.status !== 'checked' && !zero(x));
    const none = async (path, edit) => { const r = await run(path, edit); assert.deepEqual(low(r), [], path); return r; };
    const say = async (path, kind, rx, edit) => { const r = await run(path, edit), b = low(r); assert.ok(b.length === 2 && b.every(x => x.status === 'failed' && x.kind === kind && rx.test(x.detail)), `${path} ${JSON.stringify(b)} ${JSON.stringify(r.notes)}`); return r; };
    const noted = (r, rx) => assert.ok(r.notes.some(n => rx.test(n)), JSON.stringify(r.notes));

    const good = await none('/good');
    assert.ok(!good.results.some(zero), '照らしたのに0件と言った');
    assert.ok(good.limits.some(s => s.includes('Linux のブラウザでは未検証')));
    // マウスが左上に載って始まっても、載り直しても、重ねていないときの枠を見る（GitHub の Linux で見つかった件）
    for (const path of ['/corner', '/fade']) await everyCorner(() => run(path), r => assert.deepEqual(low(r), [], path));
    const stuck = await atCorner(() => run('/corner'), {stuck: true});
    assert.ok(stuck.results.some(x => x.browser === 'chromium' && x.status === 'unverified' && /マウスが画面の上に載ったまま.*html/.test(x.why)) && !stuck.results.some(x => x.status === 'failed'), JSON.stringify(stuck.results));
    // 照らす物が1つも無い画面・当たらない設定・対象外の部品は、名前か数で出る。全部の画面が0件なら、確かめられなかった
    const bare = await run('/text', {lines: ['.nothing'], ignore: [{selector: '.none', why: 'x'}]});
    const plain = await run('/plain');
    assert.ok(plain.results.some(zero), JSON.stringify(plain.results)); noted(plain, /照らす物が1つも無かった画面: \/plain/);
    noted(bare, /lines \.nothing は、どの画面にもありません/); noted(bare, /ignore \.none は/);
    const boxes = await run('/native');
    assert.ok(boxes.notes.some(n => /既定のチェックボックスとラジオ（対象外）: \d+ 件/.test(n)), JSON.stringify(boxes.notes));
    noted(good, /飾りの線（対象外）: 4 件/);           // hr とカードを、2つのブラウザで
    assert.deepEqual([good.results[0].枠, good.results[0].フォーカス], [2, 3]);
    await say('/border', '枠', /#7096f8 と背景 #ffffff は 2\.8\d:1/);
    await none('/filled'); await none('/text'); await none('/off');
    await say('/pale', '枠', /#eeeeee/); await say('/button', '枠', /#7096f8/); await say('/dark', '枠', /背景 #111111/); await say('/half', '枠', /#cccccc/);

    await say('/outline', 'フォーカス', /#7096f8/); await say('/shadow', 'フォーカス', /#7096f8/); await say('/nofocus', 'フォーカス', /印が見つかりません/); await say('/fillfocus', 'フォーカス', /#fafafa/);
    await none('/two'); await none('/inset');

    await say('/tab', '選択の印', /#7096f8/); await none('/tabok'); await say('/pseudo', '選択の印', /#7096f8/); await none('/native');
    noted(await none('/bold'), /選択の印 .*塗りも線もありません/);
    await none('/icon'); await say('/icon', '選択の印', /#7096f8/, {selected: ['.on']});

    await none('/line'); await say('/line', '線', /#dddddd/, {lines: ['.meter']}); await say('/line', '線', /#dddddd/, {lines: ['.bar']});
    // 部品はあるのに1つも測れなかった画面は、確かめられなかった（「照らした」に数えない）
    const image = await run('/image'); noted(image, /枠 .*絵かグラデーション/);
    assert.ok(image.results.filter(x => /測れた物が0件で、確かめられない物が \d+ 件/.test(x.why)).length === 2 && image.results.every(x => x.status === 'unverified'), JSON.stringify(image.results));
    noted(await none('/bare'), /枠線も塗りもありません/);          // フォーカスの印は測れている
    noted(await none('/border', {ignore: [{selector: '#a', why: '差し替え待ち'}]}), /測らない部品: #a の \d+ 件 — 差し替え待ち/);
    assert.ok(low(await run('/zzz')).every(x => x.status === 'unverified'), '開けない画面を、届かない色と言った');

    for (const [edit, rx] of [[{pages: []}, /対象0件/], [{lines: '.a'}, /lines/], [{selected: ['']}, /selected/], [{ignore: [{selector: 'x'}]}, /ignore/], [{pages: [{name: 'x'}]}, /viewport/]]) await assert.rejects(run('/good', edit), rx);
    const cli = c => new Promise(done => { writeFileSync(join(dir, 'c.json'), JSON.stringify(c)); spawn(process.execPath, [TOOL, join(dir, 'c.json')], {stdio: 'ignore'}).on('close', done); });
    assert.deepEqual([await cli(conf('/good')), await cli(conf('/border')), await cli(conf('/zzz')), await cli({})], [0, 1, 2, 2]);
  } finally { server.closeAllConnections(); await new Promise(r => server.close(r)); rmSync(dir, {recursive: true}); }
});
