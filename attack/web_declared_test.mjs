// 例外の宣言の共通の形（#236・#246）。画面の側（web_declared.mjs）と Figma の側（_declared.py）が、同じ見本で同じ答えを出すか。
// 配置の照合の known（測った差・色）が、ずれ・無くなった・引用先なしで落ちるか
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createServer } from 'node:http';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { citationError, entriesOf, loadDecisions, sayWhy, shapeError, unread, waiting } from '../engine/web_declared.mjs';
import { contrast, fromHex, resolver, toHex } from '../engine/web_color.mjs';
import { check } from '../engine/web_layout_check.mjs';

const LOG = `# 決定の記録
137. 2026-12-17 ユーザー確定（空の状態の画面を消す）。
     **空の状態の画面は、
     作らない**
138. 2026-12-17 別の決定。
## 2026-12-18 帯は変数に結ばない（決定140）

帯の高さは、その場の値でよい。
## 帯の色は青にする

青にする。取り消し前の文。
## 帯の色は緑にする

supersedes: 帯の色は青にする

\`\`\`
## 囲みの中の見出し
139. 2026-12-19 囲みの中の番号
\`\`\`
## 2026-11-28（log:150）段も選べる

1. 帯は状態にだけ出してよい
2. 件数は7行までにする
## 決定151 帯の余白

状態: 取り消し済み（2026-12-20）
帯の余白は広げてよいです
160. 2026-12-20 帯の影は付けてよい
161. 2026-12-21 決定160 を取り消す。決定137 は取り消さない。
## 決定170 送りの決まり

横は手で送る。一番下まで来たら次の段へ送る。
## 決定171 送りを止める

**supersedes-part: 決定170 送りの決まり / 「一番下まで来たら**次の段**へ送る」**
送りは使わないことにする。
# 参考
ここに書いた帯は10行まで広げてよい
`;
const D = (decision, why = '理由') => ({why, decision});
const SHAPES = [
  [D({id: '137', says: '2026-12-17'}), '日付を除いて'], [{why: '決定１３７のとおり', undecided: 'x'}, '決定137'], [{why: '決定 No.137 のとおり', undecided: 'x'}, '決定137'], [{why: 'log:137 のとおり', undecided: 'x'}, '決定137'],
  [{why: '理由', undecided: '本人に聞いている'}, null], [D({id: '137', says: '空の状態の画面は、作らない'}), null], [D({id: '137', says: '空の状態の画面'}, '決定137 のとおり'), null],
  [{}, '理由（why）'], [{why: ' ', undecided: 'x'}, '理由（why）'], [{why: '理由'}, 'decision）か'], [D({id: '137'}), 'says'], [D({id: '', says: '空の状態の画面'}), 'id'], [D({id: '137', says: '空の 画面'}), '6文字'],
  [D('137'), 'says'], [{why: '理由', undecided: ''}, 'undecided'], [{...D({id: '137', says: '空の状態の画面'}), undecided: 'x'}, 'どちらか'], [D({id: '137', says: '空の状態の画面'}, '決定60 で足した'), '決定60'],
  [{why: '決定 60 で足した', undecided: 'x'}, '決定60'], [D({id: '1370', says: '空の状態の画面'}, '決定137 のとおり'), '決定137'],
];
const CITES = [
  [D({id: '150', says: '帯は状態にだけ出してよい'}), null], [D({id: 'log:150', says: '件数は7行までにする'}), null], [D({id: '1', says: '帯は状態にだけ出してよい'}), '記録にありません'],
  [D({id: '151', says: '帯の余白は広げてよいです'}), '取り消されて'], [D({id: '160', says: '帯の影は付けてよい'}), '取り消されて'], [D({id: '161', says: '決定160 を取り消す'}), null], [D({id: '161', says: '帯は10行まで広げてよい'}), '引用した文'],
  [D({id: '170', says: '横は手で送る。'}), null], [D({id: '170', says: '一番下まで来たら次の段へ'}), '置き換えられています'], [D({id: '170', says: '手で送る。一番下まで来たら'}), '置き換えられています'],
  [D({id: '171', says: '一番下まで来たら次の段へ送る'}), '置き換えられています'], [D({id: '171', says: '送りは使わないことにする'}), null],
  [{why: '理由', undecided: 'x'}, null], [D({id: '137', says: '空の状態の画面は、作らない'}), null], [D({id: '140', says: 'その場の値でよい'}), null], [D({id: '帯の色は緑にする', says: '帯の色は緑にする'}), null],
  [D({id: '136', says: '空の状態の画面'}), '記録にありません'], [D({id: '138', says: '空の状態の画面'}), '引用した文'], [D({id: '帯の色は青にする', says: '青にする。取り消し前の文'}), '取り消されて'], [D({id: '139', says: '囲みの中の番号'}), '記録にありません'],
];

// 取り消しの書き方。[138 の文, 取り消された番号]
const GONE = [['決定137 を取り消す', '137'], ['決定137は取り消し', '137'], ['決定137 の取り消し', '137'], ['決定137 と決定136 を取り消す', '136 137'], ['決定137・136 を取り消す', '136 137'], ['決定１３７、１３６ は廃止', '136 137'],
  ['取り消し: 決定137', '137'], ['**取り消し**：決定137・決定136', '136 137'], ['決定137 は無効にする', '137'], ['決定137 を破棄する', '137'], ['決定 No.137 を撤回した', '137'], ['supersedes: 決定137', '137'], ['**supersedes: 決定137**', '137'], ['**supersedes：決定137、決定136**', '136 137'], ['supersedes: 137', '137'], ['supersedes: 137、136', '136 137'], ['supersedes: 125, 137', '137'], ['supersedes: 137（空の状態は出さない）', '137'], ['supersedes: 137（空の状態を作る）', ''], ['supersedes: 137（字の部分だけ）', ''],
  ['supersedes: 決定137（空の状態）', '137'], ['決定137 は取り消さない', ''], ['決定137 を無効にしない', ''], ['決定137 は無効ではない', ''], ['決定137 の取り消しはしない', ''], ['決定137 のとおり、決定136 を取り消す', '136'], ['決定137 に足す', ''],
  // 文が取り消しで終わる形だけを読む
  ['決定137 の取り消し。帯は赤', '137'], ['決定137 の取り消し（帯の色）', '137'], ['決定137 を廃止し、赤にする', '137'], ['決定137 を無効とする', '137'], ['決定137 は無効', '137'], ['決定137 は廃止された', '137'], ['決定137 を取り消す\n新しい色は赤', '137'], ['決定137 と\n決定136 を取り消す', '136 137'], ['log:137 を取り消す', '137'], ['**supersedes**: 決定137', '137'], ['supersedes : 決定137', '137'], ['状態: 取り消し済み（決定140 による）', '138'], ['帯の色\n- **状態**: 廃止', '138'],
  ...['決定137 の無効のボタンの色を灰にする', '決定137 は無効の状態にも当てる', '決定137 の廃止した帯の色', '決定137 を取り消すかは未決', '決定137 を取り消す案は却下', '決定137 の取り消し線の太さ', '決定137 の取り消しボタンは赤', '決定137 の取り消し\nボタンは赤', '決定137 を破棄するか本人に聞く', '決定137 は、取り消しの操作にも当てる', '決定137 は取り消し、削除、保存の3つ', '決定137 を廃止せず残す', '決定137 を取り消さず残す', '決定137 は取り消しではない', '決定137 の破棄の確認画面', '決定137 の無効', '取り消し: 決定137 のボタン', '無効: 決定137 の色を使う', '破棄: 決定137 の確認画面', '次の案は却下、決定137 を取り消す', '決定137 を取り消し、赤にするかは未決',
    '状態: 無効・ホバー・押下の3つ', '状態: 無効', '状態: 取り消し・元に戻すの2つ', '帯の状態: 取り消し', 'supersedes: 決定137 の余白だけ', 'supersedes: 決定137（余白だけ）', 'supersedes: 決定137、決定136 の色', 'supersedes: 決定137 帯の色は赤にする', 'supersedes: No.137', '決定137（空の状態）を取り消す', '「決定137」を取り消す'].map(t => [t, ''])];
// 取り消しかもしれないのに読まない文は、名前を出す。はっきり打ち消した文と、関係のない文は出さない
const UNREAD = [['決定137 を取り消すかは未決', 1], ['決定137（空の状態）を取り消す', 1], ['「決定137」を取り消す', 1], ['決定137 は、すべて取り消す', 1], ['決定137 をやめる', 1], ['決定137 の無効のボタンの色を灰にする', 1], ['supersedes: 決定137 の余白だけ', 1], ['supersedes: No.137', 1],
  ['決定137 を取り消さず残す', 0], ['決定137 は取り消しではない', 0], ['決定137 に足す', 0], ['決定136 を取り消すかは未決', 0], ['決定137 を取り消す', 0]];
const HEADS = [['決定137 の取り消し', '137'], ['決定137 と決定136 を取り消す（決定139）', '136 137'], ['決定139 帯の余白', '']];
const NOTE = '決定137 を補う帯の色（決定150）';        // 見出しそのものを指したら、中の番号は取り消さない
const LOGS = [...GONE.map(([t]) => `136. 2026-12-17 前の決定\n137. 2026-12-18 空の状態は出さない\n138. 2026-12-19 ${t}\n`), ...HEADS.map(([t]) => `## 決定136 前の決定\n\n本文\n## 決定137 空の状態\n\n出さない\n## ${t}\n\n本文\n`),
  `137. 2026-12-18 空の状態は出さない\n## ${NOTE}\n\n赤にする\n## 帯の色を変える\n\nsupersedes: ${NOTE}\n`];

test('取り消しの書き方を読む。画面の側と Figma の側で同じ（#236）', () => {
  const js = LOGS.map(t => entriesOf(t).filter(e => e.dead).map(e => e.ids[0]));
  const code = `import json,sys
sys.path.insert(0, sys.argv[1])
import _utf8, _declared as d
print(json.dumps([[e["ids"][0] for e in d.entries_of(t) if e["dead"]] for t in json.load(sys.stdin)]))`;
  const run = spawnSync(process.env.PYTHON ?? 'python3', ['-c', code, fileURLToPath(new URL('../tools', import.meta.url))], {input: JSON.stringify(LOGS), encoding: 'utf8'});
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(run.stdout), js);
  const said = [...GONE, ...HEADS, [NOTE, NOTE]].map(([t, want], i) => [t, js[i].map(n => /^決定(\d+) [前空]/.exec(n)?.[1] ?? n).join(' '), want]);
  assert.deepEqual(said.filter(([, got, want]) => got !== want), []);
  assert.ok(said.length > 60);
});

test('取り消しなのか読めない文は、引用した決定の名前を出す。画面の側と Figma の側で同じ（#236）', () => {
  const cite = [D({id: '137', says: '空の状態は出さない'})], logs = UNREAD.map(([t]) => `136. 2026-12-17 前の決定\n137. 2026-12-18 空の状態は出さない\n138. 2026-12-19 ${t}\n`);
  const js = logs.map(t => unread(cite, entriesOf(t)));
  const run = spawnSync(process.env.PYTHON ?? 'python3', ['-c', 'import json,sys\nsys.path.insert(0, sys.argv[1])\nimport _utf8, _declared as d\nx = json.load(sys.stdin)\nprint(json.dumps([d.unread(x[0], d.entries_of(t)) for t in x[1]]))', fileURLToPath(new URL('../tools', import.meta.url))], {input: JSON.stringify([cite, logs]), encoding: 'utf8'});
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(run.stdout), js);
  assert.deepEqual(UNREAD.map(([t], i) => [t, js[i].length]), UNREAD);
  assert.ok(js[0][0].includes('決定「137」を取り消したのか') && js[0][0].includes('未決'));
  assert.deepEqual(unread([{why: 'x', undecided: 'x'}], entriesOf(logs[0])), []);
});

test('例外の書き方と、決定の引用先を確かめる。画面の側と Figma の側で答えが同じ（#236）', async () => {
  const entries = entriesOf(LOG);
  const js = [...SHAPES.map(([d]) => shapeError(d)), shapeError({why: '理由'}, {needsDecision: false}), ...CITES.map(([d]) => citationError(d, entries)), citationError(CITES[1][0], null), ...CITES.slice(0, 2).map(([d]) => sayWhy(d)), waiting([]), waiting(SHAPES.map(s => s[0]))];
  [...SHAPES, [null, null], ...CITES, [null, '設定に decisions']].forEach(([d, want], i) => {
    if (want === null) assert.equal(js[i], null, JSON.stringify(d)); else assert.ok(js[i]?.includes(want), `${JSON.stringify(d)}: ${js[i]}`);
  });
  const code = `import json,sys
sys.path.insert(0, sys.argv[1])
import _utf8, _declared as d
x = json.load(sys.stdin); e = d.entries_of(x["log"])
print(json.dumps([*map(d.shape_error, x["shapes"]), d.shape_error({"why": "理由"}, False), *[d.citation_error(c, e) for c in x["cites"]], d.citation_error(x["cites"][1], None), *map(d.say_why, x["cites"][:2]), d.waiting([]), d.waiting(x["shapes"])]))`;
  const run = spawnSync(process.env.PYTHON ?? 'python3', ['-c', code, fileURLToPath(new URL('../tools', import.meta.url))], {input: JSON.stringify({log: LOG, shapes: SHAPES.map(s => s[0]), cites: CITES.map(c => c[0])}), encoding: 'utf8'});
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(run.stdout), js);
  await assert.rejects(loadDecisions([], '.'), /配列/);
  await assert.rejects(loadDecisions(['none.md'], '.'), /読めません/);
});

const VARS = {collections: {
  P: {modes: ['v'], defaultMode: 'v', variables: [{name: 'gray', values: {v: '#767676'}}, {name: 'white', values: {v: '#ffffff'}}, {name: 'black', values: {v: '#000000'}}, {name: 'step', values: {v: 4}}]},
  S: {modes: ['Light', 'Dark'], defaultMode: 'Light', variables: [
    {name: 'Text/Disabled', values: {Light: {alias: 'gray'}, Dark: {alias: 'white'}}}, {name: 'Frame/Base', values: {Light: {alias: 'white'}, Dark: {alias: 'black'}}},
    {name: 'Veil', values: {Light: {color: {alias: 'black'}, opacity: 50}, Dark: {unread: '{}'}}}, {name: 'loop', values: {Light: {alias: 'loop'}, Dark: {alias: 'loop'}}}]},
  T: {modes: ['a', 'b'], defaultMode: null, variables: [{name: 'free', values: {a: '#111111', b: '#222222'}}]},
}};

test('Figma の変数の名前から色を出す。決まらない物は理由を言う（#246）', () => {
  const r = resolver(VARS), c = (name, modes = {}) => r.color(name, modes);
  assert.deepEqual([c('Text/Disabled'), c('Text/Disabled', {S: 'Dark'}), c('Veil'), c('SOLID:#12ab34'), c('free', {T: 'b'})].map(x => x.value), ['#767676', '#ffffff', '#00000080', '#12ab34', '#222222']);
  for (const [name, modes, why] of [['none', {}, '書き出しにありません'], ['loop', {}, 'ひと回り'], ['Veil', {S: 'Dark'}, '読めない'], ['free', {}, 'どのモード'], ['step', {}, '色ではない'], ['GRADIENT_LINEAR:#000000@0>#ffffff@1', {}, '単色ではない'], ['IMAGE:abcd', {}, '単色ではない']])
    assert.ok(c(name, modes).unread?.includes(why), `${name}: ${JSON.stringify(c(name, modes))}`);
  const twice = {collections: {A: VARS.collections.P, B: VARS.collections.P}};
  assert.match(resolver(twice).color('gray', {}).unread, /同じ名前/);
  assert.equal(contrast(fromHex('#767676'), fromHex('#ffffff')).toFixed(2), '4.54');
  assert.equal(contrast(fromHex('#ffffff'), fromHex('#7096f8')).toFixed(2), '2.84');
  assert.equal(toHex([1, 2, 3, 0.5]), '#01020380');
});

const FRAMES = {F: {name: '一覧', rows: ['0|画面|FRAME|800|600|0|0|fill=Frame/Base', '1|Row|FRAME|300|44|20|80|fill=Frame/Base', '2|Label|TEXT|100|24|8|10|fill=Text/Disabled', '1|Night|FRAME|100|40|20|200|fill=Frame/Base|modes={"S":"Dark"}', '2|N|TEXT|50|20|5|5|fill=Text/Disabled', '1|Art|VECTOR|10|10|500|10|fill=gray'], ids: ['F', 'R', 'L', 'N', 'M', 'A']}};
const html = css => `<!doctype html><meta charset="utf-8"><style>*{box-sizing:border-box} body{margin:0} div,p{position:absolute;margin:0}
#row{left:20px;top:80px;width:300px;height:44px} #label{left:8px;top:10px;width:100px;height:24px;color:#767676} #night{left:20px;top:200px;width:100px;height:40px;background:#000;color:#fff} #n{left:5px;top:5px;width:50px;height:20px} #art{left:500px;top:10px;width:10px;height:10px}
${css}</style><div id="row"><p id="label">字</p></div><div id="night"><p id="n">夜</p></div><div id="art"></div>`;

test('参照とのずれと色の違いは、測った値と決定の引用があるときだけ認める（#236・#246）', {timeout: 540000}, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'web-declared-')), pages = {'/': '', '/tall': '#row{height:60px}', '/dark': '#label{color:#595959}', '/two': '#label::first-letter{color:red} #label{color:#767676}', '/bg': '#row{background:#eee}', '/thin': '#label{opacity:.5}', '/veil': '#row{opacity:.5}', '/filter': '#label{filter:brightness(.6)}', '/blend': '#label{mix-blend-mode:multiply}', '/same': '#row{background:#fff}', '/grad': '#row{background:linear-gradient(#fff,#eee)}', '/night': '#night{background:#fff}', '/oklch': '#label{color:oklch(from #767676 l c h)}'};
  const server = createServer((q, r) => { r.setHeader('content-type', 'text/html; charset=utf-8'); r.end(html(pages[q.url]) + (q.url === '/two' ? '<script>label.innerHTML="字<b style=color:red>赤</b>"</script>' : '')); });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  try {
    for (const [name, data] of [['frames.json', JSON.stringify({frames: FRAMES})], ['variables.json', JSON.stringify(VARS)], ['log.md', LOG]]) writeFileSync(join(dir, name), data);
    const run = (path, known, edit = () => {}) => {
      const c = {chromiumChannel: process.env.HARNESS_TEST_CHROME_CHANNEL, browsers: ['chromium', 'webkit'], decisions: ['log.md'], references: {figma: {kind: 'figma', file: 'frames.json', variables: 'variables.json'}}, screens: [{name: '一覧', url: `http://127.0.0.1:${server.address().port}${path}`, viewport: {width: 800, height: 600},
        parts: [{name: '本体', reference: 'figma', frame: 'F', origin: 'page', nodes: {R: '#row', L: '#label', N: '#night', M: '#n', A: '#art'}, ...(known ? {known} : {})}]}]};
      edit(c, c.screens[0].parts[0]); return check(c, dir);
    };
    const said = r => r.results.filter(x => x.status !== 'checked').map(x => x.detail ?? x.why), ok = {decision: {id: '140', says: '帯の高さは、その場の値でよい'}, why: '件数の違い'};
    const both = async (r, rx, label) => { const s = said(await r); assert.ok(s.length === 2 && s.every(x => rx.test(x)), `${label}: ${JSON.stringify(s)}`); };
    for (const p of ['/', '/oklch']) { const r = await run(p); assert.deepEqual(said(r), [], p); assert.ok(r.notes.some(n => n.includes('Art（A）: 色を照らしていません')), JSON.stringify(r.notes)); }

    // 宣言の無い差は落ちる。宣言した差は、測った値と合うときだけ通る
    await both(run('/tall'), /高さ 60.0（参照 44.0）/, '宣言の無い差');
    const good = await run('/tall', [{node: 'R', measured: {h: 15}, ...ok}]);
    assert.deepEqual(said(good), []);
    assert.ok(good.notes.some(n => n.includes('ずれ +16.0（宣言 +15.0）を認めました — 件数の違い（決定 140「帯の高さは')), JSON.stringify(good.notes));
    await both(run('/tall', [{node: 'R', measured: {h: 7}, ...ok}]), /宣言と違います（実測 \+16.0・宣言 \+7.0）/, '違う差');
    await both(run('/tall', [{node: 'R', measured: {h: -16}, ...ok}]), /宣言と違います/, '向きが逆');
    await both(run('/', [{node: 'R', measured: {h: 16}, ...ok}]), /もうありません/, '無くなった差');
    const wait = await run('/tall', [{node: 'R', measured: {h: 16}, why: '件数', undecided: '本人に聞いている'}]);
    assert.ok(!said(wait).length && wait.notes.some(n => n.includes('本人の判断待ち')), JSON.stringify(wait.notes));
    assert.match(said(await run('/tall', [{node: 'R', measured: {h: 16}, why: 'x', decision: {id: '138', says: '空の状態の画面'}}])).join(), /引用した文/);

    // 色。**実装が Figma から離れた色は、宣言が無ければ落ちる**
    await both(run('/dark'), /色 #595959（参照 #767676）/, '勝手に濃くした字');
    await both(run('/two'), /字の色が 2 色/, '途中で色が違う');
    await both(run('/bg'), /色 #eeeeee（参照 #ffffff）/, '背景');
    await both(run('/night'), /色 #ffffff（参照 #000000）/, 'モード');
    const grad = await run('/grad');
    assert.ok(!said(grad).length && grad.notes.some(n => n.includes('Row（R）: 色を照らしていません — 背景が絵か')), JSON.stringify(grad.notes));
    const color = v => [{node: 'L', measured: {color: v}, ...ok}];
    const tint = await run('/dark', color('#595959'));
    assert.ok(!said(tint).length && tint.notes.some(n => n.includes('色の違い #595959（参照 #767676）を認めました')), JSON.stringify(said(tint)));
    await both(run('/dark', color('#333333')), /宣言と違います（実測 #595959・宣言 #333333/, '違う色');
    await both(run('/', color('#595959')), /もうありません/, '無くなった色の差');
    await both(run('/grad', [{node: 'R', measured: {color: '#eeeeee'}, ...ok}]), /確かめられません/, '照らせない色の宣言');
    // 不透明度は色に掛けて比べる。filter と重ね方は、照らせないと名前で出す
    await both(run('/thin'), /色 #7676767f（参照 #767676）|色 #76767680（参照 #767676）/, '薄くした字');
    await both(run('/veil'), /色 #7676767f|色 #76767680/, '親を薄くした');
    for (const p of ['/filter', '/blend']) { const r = await run(p); assert.ok(r.notes.some(n => /Label（L）: 色を照らしていません — .*(filter|重ね方)/.test(n)), JSON.stringify(r.notes)); }
    const half = c => { writeFileSync(join(dir, 'half.json'), JSON.stringify({frames: {F: {...FRAMES.F, rows: FRAMES.F.rows.map(x => x.startsWith('2|Label') ? x + '|opacity=0.5' : x)}}})); c.references.figma.file = 'half.json'; };
    await both(run('/', null, half), /色 #767676（参照 #76767680）/, '参照だけ薄い');
    assert.deepEqual(said(await run('/thin', null, half)), []);
    // 塗りの無い枠は、実装も塗っていないことを確かめる。色が決まらない字は、名前で出す
    const bare = c => { writeFileSync(join(dir, 'bare.json'), JSON.stringify({frames: {F: {...FRAMES.F, rows: FRAMES.F.rows.map(x => /^(1\|Row|2\|Label)/.test(x) ? x.replace(/\|fill=[^|]*/, '') : x)}}})); c.references.figma.file = 'bare.json'; };
    await both(run('/bg', null, bare), /色 #eeeeee（参照 塗りなし）/, '足した背景');
    for (const p of ['/', '/same']) { const r = await run(p, null, bare); assert.deepEqual(said(r), [], p); assert.ok(r.notes.some(n => /Label（L）: 色を照らしていません — 参照の字に/.test(n)), JSON.stringify(r.notes)); }
    assert.deepEqual(said(await run('/bg', [{node: 'R', measured: {color: '#eeeeee'}, ...ok}], bare)), []);
    const plain = await run('/dark', null, c => { delete c.references.figma.variables; });
    assert.ok(!said(plain).length && plain.notes.some(n => n.includes('色は照らしていません')), JSON.stringify(plain.notes));

    for (const [known, rx, edit] of [[[{node: 'R', measured: {}, ...ok}], /known には/], [[{node: 'zz', measured: {h: 1}, ...ok}], /known には/], [[{node: 'R', measured: {h: '16'}, ...ok}], /known には/], [[{node: 'R', measured: {color: 'red'}, ...ok}], /known には/], [[{node: 'R', measured: {h: 16}, why: 'x'}], /決定の引用/],
      [[{node: 'R', measured: {h: 16}, ...ok}, {node: 'R', measured: {h: 16}, ...ok}], /2回/], [[{node: 'R', measured: {h: 16}, ...ok}], /2回/, (c, p) => { p.skip = [{node: 'R', dims: ['h'], why: 'x', undecided: 'y'}]; }], [color('#595959'), /variables がない/, c => { delete c.references.figma.variables; }],
      [null, /変数の書き出しを読めません/, c => { c.references.figma.variables = 'none.json'; }], [null, /collections/, c => { c.references.figma.variables = 'frames.json'; }]]) await assert.rejects(run('/', known, edit), rx);
  } finally { server.closeAllConnections(); await new Promise(r => server.close(r)); rmSync(dir, {recursive: true}); }
});
