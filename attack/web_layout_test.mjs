// web_layout_check の試験（#207・#234）。合成の書き出しと画面で、部位ごとの参照・全量との突き合わせ・HUG の高さを見る
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createServer } from 'node:http';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { boxesOf, capture, check } from '../engine/web_layout_check.mjs';
import { atCorner, everyCorner } from './mouse_corner.mjs';

const TOOL = fileURLToPath(new URL('../engine/web_layout_check.mjs', import.meta.url));
const copy = v => JSON.parse(JSON.stringify(v));

// 画面3つ × 状態2つ × 幅2つ。行の高さは HUG（中身で決まる）
const frames = {};
for (const [i, screen] of ['一覧', '詳細', '設定'].entries()) for (const [k, state] of ['通常', '空'].entries()) for (const width of [800, 400]) {
  const id = `${i + 1}${k}:${width}`;
  frames[id] = {section: '確定', name: `${screen}・${state}・${width}`, rows: [
    `0|画面|FRAME|${width}|600|-900|40|layout=0,0,0,0,24,VERTICAL,FIXED,FIXED,MIN,MIN`,
    `1|Header|INSTANCE|${width}|60|0|0|of=Header`,
    '1|束|GROUP|300|100|20|80',
    '2|Row|FRAME|300|44|20|80|layout=10,0,10,0,8,VERTICAL,FIXED,HUG,MIN,MIN|sz=FIXED,HUG',
    '3|Label|FRAME|100|24|8|10',
    '1|Dot×3|ELLIPSE|10|10|-|-|at=20,200 40,200 60,200',
    '1|Old|FRAME|50|50|0|300|vis=0', '2|In|FRAME|10|10|5|5',
  ], ids: [id, `h${id}`, `g${id}`, `r${id}`, `l${id}`, [`a${id}`, `b${id}`, `c${id}`], `o${id}`, `i${id}`]};
}
const ALL = Object.keys(frames);

const html = (o = {}) => `<!doctype html><meta charset="utf-8"><style>*{box-sizing:border-box} [hidden]{display:none!important} body{margin:0} div,i{position:absolute;display:block}
#head{left:0;top:0;width:100%;height:60px} #row{left:20px;top:80px;width:300px;height:44px} #label{left:8px;top:10px;width:100px;height:24px}
.dot{top:200px;width:10px;height:10px} #panel{left:100px;top:300px;width:200px;height:120px} #ok{left:20px;top:70px;width:80px;height:30px}
${o.css ?? ''}</style><div id="head"></div><div id="row"><div id="label"></div></div>${[20, 40, 60].map((x, i) => `<i class="dot" id="dot${i}" style="left:${x}px"></i>`).join('')}
<button id="open" style="position:absolute;top:500px" onclick="document.getElementById('panel').hidden=false">開く</button><div id="panel" ${o.closed ? 'hidden' : ''}><div id="ok"></div></div>${o.extra ?? ''}`;

async function world(run, pages = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'web-layout-'));
  const server = createServer((req, res) => {
    const o = pages[req.url.split('?')[0]] ?? {};
    res.statusCode = o.code ?? 200; res.setHeader('content-type', 'text/html; charset=utf-8'); res.end(html(o));
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const put = (name, data) => { const text = JSON.stringify(data); writeFileSync(join(dir, name), text); return createHash('sha256').update(text).digest('hex'); };
  try { return await run({dir, put, url: `http://127.0.0.1:${server.address().port}`}); }
  finally { server.closeAllConnections(); await new Promise(r => server.close(r)); rmSync(dir, {recursive: true}); }
}

const approved = {state: '開いた窓', url: 'x', viewport: {width: 800, height: 600}, boxes: {panel: {x: 100, y: 300, w: 200, h: 120}, ok: {x: 120, y: 370, w: 80, h: 30}}};
const chromiumChannel = process.env.HARNESS_TEST_CHROME_CHANNEL;
function basic(url, sha) {
  const id = '10:800';
  return {chromiumChannel, settleMs: 3000,
    references: {figma: {kind: 'figma', file: 'frames.json'}, 本番: {kind: 'approved', file: 'approved.json', sha256: sha, why: 'この窓は Figma に無い', approvedAt: '2026-12-01', approvedWords: 'この形でよいです'}},
    screens: [{name: '一覧', url: url + '/', viewport: {width: 800, height: 600}, parts: [
      {name: '共通の部品', reference: 'figma', frame: id, origin: 'page', nodes: {[`h${id}`]: '#head', [`r${id}`]: '#row', [`l${id}`]: '#label', [`c${id}`]: '#dot2'}},
      {name: '固有の枠', reference: '本番', state: '開いた窓', origin: 'panel', nodes: {panel: '#panel', ok: '#ok'}},
    ]}],
    exclude: ALL.filter(f => f !== id).map(frame => ({frame, why: '試験の対象外'}))};
}
const bad = report => report.results.filter(r => r.status === 'failed');

test('書き出しの行から、グループ・畳んだ行・隠れた枠を読んで、画面の中の位置を出す', () => {
  const b = boxesOf(frames['10:800']), at = id => { const {x, y, w, h} = b.get(id); return [x, y, w, h]; };
  assert.deepEqual(at('10:800'), [0, 0, 800, 600]);
  assert.deepEqual(at('r10:800'), [20, 80, 300, 44]);      // グループの子は、グループの位置を足さない
  assert.deepEqual(at('l10:800'), [28, 90, 100, 24]);
  assert.deepEqual(at('c10:800'), [60, 200, 10, 10]);
  assert.ok(b.get('i10:800').hidden && !b.get('l10:800').hidden);
  assert.throws(() => boxesOf({rows: ['0|a|FRAME|1|1|0|0']}), /ids/);
  assert.throws(() => boxesOf({rows: ['0|a|FRAME|1|-|0|0'], ids: ['a']}), /読めません/);
  assert.throws(() => boxesOf({rows: ['0|a|FRAME|1|1|0|0', '1|b×2|FRAME|1|1|-|-|at=0,0'], ids: ['a', ['b', 'c']]}), /位置の数/);
});

test('部位ごとに別の参照と原点で照らし、ずれ・別の状態・別の原点・欠落・非表示で落ちる（#207）', {timeout: 540000}, async () => {
  const pages = {'/moved': {css: '#row{top:83px}'}, '/near': {css: '#row{top:81.5px}'}, '/tall': {css: '#row{height:60px}'}, '/panel': {css: '#panel{left:130px;top:350px}'}, '/inner': {css: '#ok{left:26px}'},
    '/nohead': {css: '#head{display:none}'}, '/faint': {css: '#head{opacity:0}'}, '/nook': {css: '#panel{visibility:hidden}'}, '/twice': {extra: '<div id="row"></div>'}, '/nf': {code: 404}, '/dot': {css: '#dot2{height:30px}'}};
  await world(async ({dir, put, url}) => {
    put('frames.json', {frames});
    const sha = put('approved.json', approved), run = (path, edit = () => {}) => { const c = basic(url, sha); c.screens[0].url = url + path; edit(c, c.screens[0].parts); return check(c, dir); };
    const good = await run('/');
    assert.deepEqual(bad(good), [], JSON.stringify(good.results));
    assert.deepEqual(good.results.find(r => r.status === 'checked').parts, [
      {name: '共通の部品', reference: 'figma', kind: 'figma', compared: 4, unmapped: ['束（g10:800）', 'Dot×3（a10:800）', 'Dot×3（b10:800）'], closed: 1},
      {name: '固有の枠', reference: '本番', kind: 'approved', compared: 2, unmapped: [], closed: 0}]);
    // 照らしていない枠は、名前と ID で。承認した実測で照らしたことは、理由・日・言葉つきで（6回目の監査）
    for (const say of ['照らしていない枠 3 件 — 束（g10:800）', '中の枠を照らせない部品 1 件', '承認した実測（本番）と照らしました — この窓は Figma に無い（2026-12-01 承認「この形でよいです」）'])
      assert.ok(good.notes.some(n => n.includes(say)), `${say}: ${JSON.stringify(good.notes)}`);
    assert.equal(good.warnings, undefined);
    assert.ok(good.notes.some(n => n.includes('画面の外枠の高さは照らしていません')), JSON.stringify(good.notes));
    assert.equal(good.tolerance, 2);
    assert.deepEqual([good.frames, good.plan.total, good.plan.left], [{total: 12, excluded: 11}, 1, []]);
    assert.deepEqual(bad(await run('/near')), []);
    // 原点の枠は、画面の中の位置も照らす。理由つきで外せば、窓の中の距離だけを照らす
    const moved = bad(await run('/panel'));
    assert.ok(moved.length === 1 && /横の位置 130.0（参照 100.0）・縦の位置 350.0（参照 300.0）/.test(moved[0].detail), JSON.stringify(moved));
    const free = await run('/panel', (c, p) => { p[1].skip = [{node: 'panel', dims: ['x', 'y'], why: '開く場所は決まっていない', undecided: '本人に聞いている'}]; });
    assert.deepEqual(bad(free), [], '原点からの距離で照らしていない');
    assert.ok(free.notes.some(n => /横の位置を照らしていません（実際のずれ \+30\.0） — 開く場所は決まっていない/.test(n)));
    const dot = await run('/dot');
    assert.deepEqual(bad(dot), []);
    assert.ok(dot.notes.some(n => n.includes('Dot×3') && n.includes('高さを照らしていません')), '分からない高さを言っていない');

    const cases = [
      ['/moved', null, '共通の部品 Row', /縦の位置 83.0（参照 80.0）/, 2], ['/tall', null, '共通の部品 Row', /高さ 60.0（参照 44.0）/, 1],
      ['/inner', null, '固有の枠 ok', /横の位置 26.0（参照 20.0）/, 1], ['/nohead', null, 'Header', /見えていません/, 1], ['/faint', null, 'Header', /見えていません/, 1],
      ['/nook', null, '固有の枠 panel', /原点にする枠を測れません.*見えていません/, 1], ['/twice', null, 'Row', /2 件あります/, 1], ['/nf', null, '/nf', /HTTP 404/, 1],
      ['/', (c, p) => { p[1].state = '閉じた窓'; }, '固有の枠', /「開いた窓」の実測です/, 1],
      ['/panel', (c, p) => { p[1].origin = 'ok'; p[1].nodes.panel = '#row'; }, '固有の枠 panel', /位置/, 2],
      ['/', c => { c.screens[0].viewport.height = 700; }, '固有の枠', /800×600/, 1],
      ['/', (c, p) => { p[0].frame = '10:400'; c.exclude = ALL.filter(f => f !== '10:400').map(frame => ({frame, why: 'x'})); }, '共通の部品', /幅は 400/, 1],
      ['/', (c, p) => { p[0].nodes['zz'] = '#row'; }, 'zz', /この ID がありません/, 1], ['/', (c, p) => { p[0].nodes['i10:800'] = '#row'; }, 'In', /隠れている枠/, 1],
      ['/', (c, p) => { p[0].nodes['h10:800'] = '#nothing'; }, 'Header', /画面にありません/, 1],
      ['/', c => { c.screens[0].steps = [{click: '#nothing'}]; }, '/', /操作できません/, 1],
    ];
    for (const [path, edit, target, detail, count] of cases) {
      const r = await run(path, edit ?? undefined), f = bad(r), say = `${path} ${target} ${JSON.stringify(r.results)}`;
      assert.equal(f.length, count, say);
      assert.ok(f.some(x => x.target.includes(target) && detail.test(x.detail)), say);
    }
    // 許す差を広げるには理由が要り、結果にも出る
    const wide = await run('/moved', c => { c.tolerance = 10; c.toleranceWhy = '実データの端数'; });
    assert.deepEqual([bad(wide), wide.tolerance], [[], 10]);
    assert.match(wide.warnings[0], /2px より広い 10px にしています\*\* — 実データの端数。2px なら違反になる寸法は [1-9]/);
    assert.ok(wide.warnings.length > 1 && Object.keys(wide)[0] === 'warnings', JSON.stringify(wide.warnings));
    // 全部の寸法を除いた枠は、照らした数に入れない。1つも照らしていない部位は、確かめられなかった
    const all = ['x', 'y', 'w', 'h'], off = node => ({node, dims: all, why: 'x', undecided: '本人に聞いている'});
    const most = await run('/', (c, p) => { p[0].skip = [off('r10:800')]; });
    assert.equal(most.results.find(r => r.status === 'checked').parts[0].compared, 3);
    const nothing = await run('/', (c, p) => { p[1].skip = [off('panel'), off('ok')]; });
    assert.ok(nothing.results.some(r => r.status === 'unverified' && r.why.includes('1つも照らしていません')) && !bad(nothing).length, JSON.stringify(nothing.results));
    const skip = await run('/tall', (c, p) => { p[0].skip = [{node: 'r10:800', dims: ['h'], why: '件数で変わる', undecided: '本人に聞いている'}]; });
    assert.deepEqual(bad(skip), []);
    assert.ok(skip.notes.some(n => n.includes('Row') && /高さを照らしていません（実際のずれ \+[\d.]+） — 件数で変わる（\*\*本人の判断待ち/.test(n)), JSON.stringify(skip.notes));
    assert.match(skip.warnings[0], /判断待ちの宣言が 1 件/);
    // skip の引用先も、決定の記録にあるかを確かめる
    const cite = await run('/', (c, p) => { p[0].skip = [{node: 'r10:800', dims: ['h'], why: '件数で変わる', decision: {id: '999', says: '無い決定の文です'}}]; });
    assert.ok(bad(cite).some(r => r.check === 'decision' && /decisions（決定の記録/.test(r.detail)), JSON.stringify(bad(cite)));
    const idle = await run('/', (c, p) => { p[0].skip = [{node: 'r10:800', dims: ['h'], why: '件数で変わる', undecided: '本人に聞いている'}]; });
    assert.ok(idle.notes.some(n => n.includes('いまは参照と合っています')), JSON.stringify(idle.notes));
    assert.equal(bad(await run('/moved', (c, p) => { p[0].skip = [{node: 'r10:800', dims: ['h'], why: '件数で変わる', undecided: '本人に聞いている'}]; })).length, 2, '高さの除外が、位置まで外した');
  }, pages);
});

test('設定に無い画面・状態・幅を全部出して落とす。ほかの検査の対象の一覧とも突き合わせる（#234）', {timeout: 360000}, async () => {
  await world(async ({dir, put, url}) => {
    put('frames.json', {frames});
    const sha = put('approved.json', approved);
    const run = edit => { const c = basic(url, sha); edit(c); return check(c, dir); };
    const none = bad(await run(c => { c.exclude = []; }));
    assert.deepEqual(none.map(r => r.check), Array(11).fill('coverage'));
    assert.deepEqual(none.map(r => /（(\d+:\d+)）$/.exec(r.target)[1]).sort(), ALL.filter(f => f !== '10:800').sort());
    const one = await run(c => { c.exclude = c.exclude.filter(e => e.frame !== '11:400'); });
    assert.ok(bad(one).length === 1 && bad(one)[0].target.includes('一覧・空・400'), JSON.stringify(bad(one)));
    const section = await run(c => { c.exclude = [{section: '確定', why: '試験'}]; });
    assert.deepEqual([bad(section), section.frames.excluded], [[], 11]);
    assert.ok(section.notes.filter(n => n.startsWith('照らさない画面')).length === 11);
    assert.match(bad(await run(c => { c.exclude.push({frame: '99:9', why: 'x'}); }))[0].detail, /宣言が古い/);
    assert.match(bad(await run(c => { c.exclude.push({frame: '10:800', why: 'x'}); }))[0].detail, /exclude にも/);

    const list = {name: '見やすさの検査', file: 'a11y.json', at: 'data.screens', key: 'url'};
    put('a11y.json', {data: {screens: [{url: 'http://127.0.0.1:1/?a=1'}]}});
    const miss = bad(await run(c => { c.lists = [list]; }));
    assert.ok(miss.length === 1 && miss[0].detail.includes('見やすさの検査'), JSON.stringify(miss));
    const except = await run(c => { c.lists = [{...list, except: [{url: '/', why: '印刷だけの画面'}]}]; });
    assert.ok(!bad(except).length && except.notes.some(n => n.includes('印刷だけの画面')));
    put('a11y.json', {data: {screens: [{url: 'http://127.0.0.1:1/'}]}});
    assert.deepEqual(bad(await run(c => { c.lists = [list]; })), [], 'ポートの違いで落とした');
    await assert.rejects(run(c => { c.lists = [{...list, at: 'nothing'}]; }), /読めません/);
  });
});

test('外枠の無い窓・押して開く窓を照らし、承認の実測を作って固定する（#207・#234）', {timeout: 360000}, async () => {
  const modal = {frames: {M: {section: '窓', name: '窓', rows: ['0|Modal|FRAME|200|120|5|5', '1|OK|FRAME|80|30|20|70'], ids: ['M', 'K']}}};
  await world(async ({dir, put, url}) => {
    put('modal.json', modal);
    const conf = {chromiumChannel, settleMs: 3000, references: {figma: {kind: 'figma', file: 'modal.json'}}, screens: [{name: '窓', url: url + '/closed', viewport: {width: 800, height: 600}, steps: [{click: '#open'}],
      parts: [{name: '窓', reference: 'figma', frame: 'M', origin: 'M', noFrame: '窓だけの画面', nodes: {M: '#panel', K: '#ok'}}], capture: {panel: '#panel', ok: '#ok'}}]};
    const r = await check(conf, dir);
    assert.deepEqual(bad(r), [], JSON.stringify(r.results));
    assert.ok(r.notes.some(n => n.includes('外枠を照らしていません — 窓だけの画面')));
    assert.ok(r.notes.some(n => n.includes('Modal（M）: 原点の位置は照らしていません')), JSON.stringify(r.notes));
    const part = copy(conf); part.screens[0].parts[0].nodes = {K: '#ok'}; part.screens[0].parts[0].origin = 'K';
    assert.deepEqual((await check(part, dir)).results.find(x => x.status === 'checked').parts[0].unmapped, ['Modal（M）'], '外枠を照らしていないことを言わない');
    const only = copy(conf), box = {state: '窓', viewport: {width: 800, height: 600}, boxes: {panel: approved.boxes.panel}};
    only.references = {実測: {kind: 'approved', file: 'only.json', sha256: put('only.json', box), why: 'x', approvedAt: '2026-12-01', approvedWords: 'はい'}};
    only.screens[0].parts = [{name: '窓', reference: '実測', state: '窓', origin: 'panel', nodes: {panel: '#panel'}}];
    const alone = await check(only, dir);
    assert.deepEqual(bad(alone), []);
    assert.ok(alone.warnings.some(n => n.includes('Figma の参照が1つもありません')), JSON.stringify(alone.warnings));
    // 隠れた枠の大きさが空でも照らせる。見えている枠が読めなければ、違反ではなく確かめられなかった
    const holey = vis => put('modal.json', {frames: {M: {...modal.frames.M, rows: [...modal.frames.M.rows, `1|Guide|FRAME|||0|0${vis}`], ids: ['M', 'K', 'G']}}});
    holey('|vis=0');
    assert.deepEqual((await check(conf, dir)).results.map(x => x.status), ['checked']);
    holey('');
    assert.ok((await check(conf, dir)).results.some(x => x.status === 'unverified' && /読めません/.test(x.why)));
    put('modal.json', modal);
    const plain = copy(conf); delete plain.screens[0].parts[0].noFrame;
    assert.match(bad(await check(plain, dir))[0].detail, /幅は 200/);
    const shut = copy(conf); delete shut.screens[0].steps;
    assert.match(bad(await check(shut, dir))[0].detail, /見えていません/);

    const shot = await capture(conf, '窓', dir);
    assert.deepEqual([shot.state, shot.boxes.ok], ['窓', {x: 120, y: 370, w: 80, h: 30}]);
    await assert.rejects(capture(shut, '窓', dir), /1つに決まらない/);
    await assert.rejects(capture(conf, '無い', dir), /screens にありません/);

    // 終了コード: 合格 0・違反 1・確かめられない 2。違反と測れない件が混ざったら 1
    const cli = (c, ...args) => new Promise(done => {
      writeFileSync(join(dir, 'c.json'), JSON.stringify(c));
      const p = spawn(process.execPath, [TOOL, '--root', dir, ...args, join(dir, 'c.json')]); let out = '';
      p.stdout.on('data', d => { out += d; }); p.stderr.on('data', d => { out += d; }); p.on('close', code => done([code, out]));
    });
    assert.equal((await cli(conf))[0], 0);
    assert.equal((await cli(shut))[0], 1);
    assert.equal((await cli({...conf, screens: []}))[0], 2);
    const moving = copy(conf); moving.settleMs = 600; moving.screens[0].url = url + '/moving'; delete moving.screens[0].steps;
    const [code, out] = await cli(moving);
    assert.ok(code === 2 && out.includes('動き続けていて'), out);
    moving.screens.push({...copy(shut.screens[0]), name: '閉じた窓'});
    assert.equal((await cli(moving, '--jobs', '2'))[0], 1, '違反が、測れない件に隠れた');
    const [ok, said] = await cli(conf, '--capture', '窓', '--out', join(dir, 'shot.json'));
    assert.ok(ok === 0 && said.includes(createHash('sha256').update(readFileSync(join(dir, 'shot.json'))).digest('hex')), said);
  }, {'/closed': {closed: true}, '/moving': {extra: '<script>let k=0;setInterval(()=>{document.getElementById("panel").style.left=100+(k=(k+7)%90)+"px"},20)</script>'}});
});

test('足りない宣言・読めない参照・替わった参照は、確かめられなかったにする（#207）', async () => {
  await world(async ({dir, put, url}) => {
    put('frames.json', {frames});
    const sha = put('approved.json', approved);
    const edits = [
      [c => { c.references.本番.sha256 = 'a'.repeat(64); }, /ハッシュと違います/], [c => { delete c.references.本番.sha256; }, /ハッシュ（sha256/], [c => { delete c.references.本番.why; }, /理由（why）/],
      [c => { delete c.references.本番.approvedAt; }, /承認した日/], [c => { c.references.本番.approvedAt = '2026-02-30'; }, /承認した日/], [c => { c.references.本番.approvedAt = '2099-01-01'; }, /承認した日/], [c => { c.references.本番.approvedWords = ' '; }, /本人の言葉/],
      [c => { c.tolerance = 3; }, /toleranceWhy/],
      [c => { c.references.figma.kind = 'x'; }, /kind は/], [c => { c.references.figma.file = 'none.json'; }, /読めません/], [c => { c.references.figma.file = 'approved.json'; }, /frames/],
      [c => { c.references = {}; }, /references/], [c => { c.screens.push(c.screens[0]); }, /重なって/], [c => { delete c.screens[0].viewport; }, /viewport/], [c => { c.screens[0].parts = []; }, /parts/],
      [c => { c.screens[0].parts[0].reference = 'x'; }, /reference/], [c => { delete c.screens[0].parts[0].frame; }, /frame/], [c => { delete c.screens[0].parts[1].state; }, /state/],
      [c => { c.screens[0].parts[0].nodes = {}; }, /nodes/], [c => { delete c.screens[0].parts[0].origin; }, /origin/], [c => { c.screens[0].parts[0].origin = 'x'; }, /origin/],
      [c => { c.screens[0].parts[0].noFrame = '窓'; }, /外枠が無いので/], [c => { c.screens[0].parts[0].skip = [{node: 'h10:800', dims: ['h']}]; }, /skip/], [c => { c.screens[0].parts[0].skip = [{node: 'h10:800', dims: ['h'], why: 'x'}]; }, /decision/], [c => { c.screens[0].parts[0].skip = [{node: 'h10:800', dims: ['h'], why: '決定137 のとおり', undecided: 'x'}]; }, /決定137/], [c => { c.screens[0].parts[0].skip = [{node: 'zz', dims: ['h'], why: 'x'}]; }, /skip/],
      [c => { delete c.exclude[0].why; }, /exclude/], [c => { c.screens[0].steps = [{tap: '#a'}]; }, /steps/], [c => { c.tolerance = '2'; }, /tolerance/], [c => { c.lists = [{name: 'x'}]; }, /lists/], [c => { c.browsers = []; }, /対象0件/],
    ];
    for (const [edit, why] of edits) { const c = basic(url, sha); edit(c); await assert.rejects(check(c, dir), why, String(edit)); }
    put('approved.json', {...approved, boxes: {panel: {x: 1}}});
    const c = basic(url, createHash('sha256').update(readFileSync(join(dir, 'approved.json'))).digest('hex'));
    await assert.rejects(check(c, dir), /形が違います/);
  });
});

// 通信の差し替え・HUG の高さ・縦の相対位置・均等な列（#256）。FLOW の見本は、案件の道具にも同じ物を渡して、同じ答えになることを確かめた（2026-12-26）
export const FLOW = {
  frame: {section: '確定', name: '流れ', rows: ['0|画面|FRAME|800|600|0|0|layout=0,0,0,0,0,VERTICAL,FIXED,FIXED,MIN,MIN', '1|導入|FRAME|300|44|20|80|layout=0,0,0,0,0,VERTICAL,HUG,FIXED,MIN,MIN',
    '1|一覧|FRAME|300|100|20|144|sz=FIXED,HUG', '1|操作|FRAME|300|40|20|264|sz=FIXED,FIXED', '1|本文|FRAME|720|200|40|320', '2|左の枠|FRAME|150|200|0|0', '2|右の枠|FRAME|550|200|170|0'],
    ids: ['f', 'intro', 'list', 'foot', 'grid', 'nav', 'sec']},
  html: css => `<!doctype html><meta charset="utf-8"><style>*{box-sizing:border-box} body{margin:0} #intro,#list,#foot{position:relative;left:20px;width:300px} #intro{margin-top:80px;height:44px} #list{margin-top:20px;height:100px} #foot{margin-top:20px;height:40px}
#grid{position:absolute;left:40px;top:320px;width:720px;height:200px;display:grid;grid-template-columns:repeat(4,1fr);column-gap:20px} #sec{grid-column:2/-1} ${css}</style><div style="overflow:hidden"><div id="intro" data-figma="intro"></div><div id="list" data-figma="list"></div><div id="foot" data-figma="foot"></div></div><div id="grid" data-figma="grid"><div id="nav" data-figma="nav"></div><div id="sec" data-figma="sec"></div></div>`,
  relativeY: {list: {anchor: 'intro', edge: 'bottom'}, foot: {anchor: 'list', edge: 'bottom'}}, grid: {container: 'grid', first: 'nav', rest: 'sec', columns: 4}, expectHeight: ['list'],
  // [画面の CSS, 落ちる枠]。導入の高さだけは外してある（一覧の高さは expectHeight、操作は HUG ではない）
  cases: {
    'そのまま': ['', []], '導入が中身で伸びて、下がそのまま下がる': ['#intro{height:60px}', []], '導入が縮む': ['#intro{height:20px}', []],
    '導入が伸びて、一覧が下がらない': ['#intro{height:60px;margin-bottom:-16px}', ['list']], '一覧との間が広い': ['#list{margin-top:30px}', ['list']], '一覧の高さが違う': ['#list{height:120px}', ['list']], '操作の高さが違う': ['#foot{height:56px}', ['foot']],
    '導入の幅が違う': ['#intro{width:320px}', ['intro']], '導入の位置が違う': ['#intro{margin-top:90px}', ['intro']], '基準の枠が無い': ['#intro{display:none}', ['intro', 'list']],
    '列が3つ': ['#grid{grid-template-columns:repeat(3,1fr)}', ['grid', 'nav', 'sec']], '列の間が広い': ['#grid{column-gap:40px}', ['grid', 'nav', 'sec']], 'Figma の幅のまま組む': ['#grid{grid-template-columns:150px 550px} #sec{grid-column:2}', ['grid', 'nav', 'sec']],
    '列の幅がばらばら': ['#grid{grid-template-columns:165px 100px 230px 165px}', ['grid']], '右の枠が最後の列まで届かない': ['#sec{grid-column:2/4}', ['sec']], '見た目は同じだが列で組んでいない': ['#grid{display:block} #nav{width:165px;height:200px} #sec{position:absolute;left:185px;top:0;width:535px;height:200px}', ['grid']],
  },
};
const undecided = '本人に聞いている';
async function flow(run, pages = {}) {
  const server = createServer((req, res) => {
    const o = pages[decodeURIComponent(req.url)];
    res.setHeader('content-type', 'text/html; charset=utf-8'); res.statusCode = o === undefined ? 404 : 200; res.end(o ?? '');
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const dir = mkdtempSync(join(tmpdir(), 'web-layout-'));
  writeFileSync(join(dir, 'f.json'), JSON.stringify({frames: {f: FLOW.frame}}));
  const url = `http://127.0.0.1:${server.address().port}`, why = 'データで量が変わる';
  const part = () => ({name: '流れ', reference: 'figma', frame: 'f', origin: 'page', nodes: Object.fromEntries(FLOW.frame.ids.slice(1).map(id => [id, `#${id}`])),
    hugTolerance: {why, undecided, expectHeight: FLOW.expectHeight}, relativeY: Object.fromEntries(Object.entries(FLOW.relativeY).map(([k, v]) => [k, {...v, why}])), responsiveGrid: {...FLOW.grid, why}});
  const go = list => check({chromiumChannel, jobs: 4, references: {figma: {kind: 'figma', file: 'f.json'}}, screens: list.map(([name, path, edit = () => {}, more = {}]) => { const p = part(); edit(p); return {name, url: url + path, viewport: {width: 800, height: 600}, ...more, parts: [p]}; })}, dir);
  try { return await run(go); } finally { server.closeAllConnections(); await new Promise(r => server.close(r)); rmSync(dir, {recursive: true}); }
}
const idsOf = (report, name) => [...new Set(bad(report).filter(r => r.name === name).map(r => /（([^（）]+)）$/.exec(r.target)?.[1] ?? r.check))].sort();

test('HUG の高さ・縦の相対位置・均等な列を宣言して照らし、外した枠とずれを結果に出す（#256）', {timeout: 360000}, async () => {
  const names = Object.keys(FLOW.cases);
  await flow(async go => {
    const all = await go(names.map(n => [n, '/' + n]));
    for (const n of names) assert.deepEqual(idsOf(all, n), [...FLOW.cases[n][1]].sort(), `${n}: ${JSON.stringify(bad(all).filter(r => r.name === n))}`);
    assert.equal(all.results.filter(r => r.status === 'checked').length, names.length);
    // 黙って緩めない。外した高さは結果の一番上に、枠の名前と実際のずれで。位置と列の照らし方を変えたことも出す
    const says = (list, ...words) => assert.ok(list.some(t => words.every(w => t.includes(w))), `${words}: ${JSON.stringify(list)}`);
    says(all.warnings, '導入が中身で伸びて', '1 件の高さを照らしていません', 'データで量が変わる', undecided, '参照と違う枠 1 件: 流れ 導入（intro） +16.0');
    says(all.warnings, 'そのまま', '参照と合っている枠 1 件: 流れ 導入（intro）');
    says(all.notes, '導入が中身で伸びて', '一覧（list）: 縦の位置は、流れ 導入（intro） の下端からの距離', 'ずれ +16.0 は見ていません');
    says(all.notes, 'そのまま', '左の枠（nav）', '4列に直した参照（1列 165.0・間隔 20.0）');
    // 宣言しなければ、これまでどおり落ちる
    const strict = await go([['高さ', '/' + names[1], p => { delete p.hugTolerance; }], ['位置', '/' + names[1], p => { delete p.relativeY; }], ['列', '/' + names[0], p => { delete p.responsiveGrid; }],
      // 上端からの距離・基準にだけ使う枠（at）。at の枠の高さが違えば落ちる
      ['上端', '/' + names[1], p => { p.relativeY.foot = {anchor: 'list', edge: 'top', why: '試験'}; }],
      ['基準だけ', '/' + names[1], p => { delete p.nodes.list; delete p.hugTolerance.expectHeight; delete p.relativeY.list; p.relativeY.foot.at = '#intro + div'; }], ['基準の高さ', '/一覧の高さが違う', p => { delete p.nodes.list; delete p.hugTolerance.expectHeight; delete p.relativeY.list; p.relativeY.foot.at = '#intro + div'; }]]);
    assert.deepEqual(['高さ', '位置', '列', '上端', '基準だけ', '基準の高さ'].map(n => idsOf(strict, n)), [['intro'], ['foot', 'list'], ['nav', 'sec'], [], [], ['list']], JSON.stringify(bad(strict)));
    says(strict.notes, '基準だけ', '操作（foot）', '基準の枠の位置も照らしていません');
    // 読めない・互いを基準にした・2重の宣言は、測る前に止める
    const refuse = [
      [p => { p.hugTolerance = true; }, /hugTolerance には/], [p => { delete p.hugTolerance.undecided; }, /決定の引用/], [p => { p.hugTolerance.expectHeight = ['x']; }, /nodes にある ID/], [p => { p.skip = [{node: 'list', dims: ['h'], why: 'x', undecided}]; }, /expectHeight と skip/],
      [p => { p.relativeY.list.edge = 'left'; }, /top か bottom/], [p => { delete p.relativeY.list.why; }, /why/], [p => { p.relativeY.list.anchor = 'foot'; }, /互いを基準/], [p => { p.relativeY.list.anchor = 'list'; }, /互いを基準/], [p => { p.relativeY.list.anchor = 'f'; }, /どちらか1つ/],
      [p => { p.relativeY.list.at = '#intro'; }, /どちらか1つ/], [p => { p.origin = 'list'; }, /原点の枠/], [p => { p.skip = [{node: 'foot', dims: ['y'], why: 'x', undecided}]; }, /relativeY と skip/],
      [p => { p.responsiveGrid.columns = 1; }, /responsiveGrid には/], [p => { p.responsiveGrid.rest = 'nav'; }, /responsiveGrid には/], [p => { p.skip = [{node: 'nav', dims: ['w'], why: 'x', undecided}]; }, /responsiveGrid と skip/],
    ];
    for (const [edit, why] of refuse) await assert.rejects(go([['x', '/', edit]]), why, String(edit));
  }, Object.fromEntries(names.map(n => ['/' + n, FLOW.html(FLOW.cases[n][0])])));
});

test('開く前に通信を差し替えて、読み込み中・失敗の画面を照らす。当たらない差し替えは落とす（#256）', {timeout: 360000}, async () => {
  // 通信の答えで、導入の高さが変わる: 読み込み中 44・成功 70・失敗 90
  const page = FLOW.html('') + '<script>const h=v=>document.getElementById("intro").style.height=v+"px";fetch("/api").then(r=>r.ok?r.json():Promise.reject()).then(d=>h(d.h??70)).catch(()=>h(90))</script>';
  const plain = p => { delete p.hugTolerance; }, at = (name, routes, path = '/page') => [name, path, plain, routes && {routes}];
  await flow(async go => {
    const r = await go([at('ふつう'), at('読み込み中', [{url: '**/api', hang: true}]), at('失敗', [{url: '**/api', status: 500, body: '{}'}]), at('中身', [{url: '**/api', body: '{"h":44}'}]), at('当たらない', [{url: '**/apx', hang: true}]), at('返らない絵', [{url: '**/slow.png', hang: true}], '/image')]);
    assert.deepEqual(['ふつう', '読み込み中', '失敗', '中身', '返らない絵'].map(n => idsOf(r, n)), [['intro'], [], ['intro'], [], []], JSON.stringify(r.results));
    assert.match(bad(r).find(f => f.name === 'ふつう').detail, /高さ 70/);
    assert.match(bad(r).find(f => f.name === '失敗').detail, /高さ 90/);
    assert.match(bad(r).find(f => f.name === '当たらない').detail, /1回も起きていません: \*\*\/apx/);
    for (const routes of [{}, [{}], [{url: '**/a', hang: 'yes'}], [{url: '**/a', hang: true, status: 500}], [{url: '**/a', status: 99}], [{url: '**/a', delay: 3}], [{url: '**/a', body: {}}]]) await assert.rejects(go([at('x', routes)]), /routes/, JSON.stringify(routes));
  }, {'/page': page, '/api': '{}', '/image': FLOW.html('') + '<img src="/slow.png" style="position:absolute;width:1px;height:1px">'});
});

test('マウスが左上に載って始まっても、あとから載り直しても、重ねていないときの配置を測る（GitHub の Linux で見つかった件）', {timeout: 360000}, async () => {
  await world(async ({dir, put, url}) => {
    put('frames.json', {frames});
    const config = basic(url, put('approved.json', approved)); config.screens[0].parts.pop();
    const run = () => check(config, dir);
    await everyCorner(run, report => assert.deepEqual(bad(report), []));
    const {results} = await atCorner(run, {stuck: true});
    assert.ok(results.some(r => r.status === 'unverified' && /マウスが画面の上に載ったまま.*html/.test(r.why)) && !results.some(r => r.status === 'failed'), JSON.stringify(results));
    // 操作した物の上にあるマウスは、そのままにして測る
    for (const step of [{hover: '#row'}, {click: '#row'}]) {
      const on = JSON.parse(JSON.stringify(config)); on.screens[0].url = url + '/on'; on.screens[0].steps = [step, {waitFor: '#row'}];
      assert.deepEqual(bad(await check(on, dir)), []);
      on.screens[0].steps = [];
      assert.notDeepEqual(bad(await check(on, dir)), []);
    }
  }, {'/': {css: 'html:hover #row{left:60px}'}, '/on': {css: '#row{margin-left:9px} #row:hover{margin-left:0}'}});
});
