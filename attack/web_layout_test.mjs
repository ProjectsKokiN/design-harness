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

test('部位ごとに別の参照と原点で照らし、ずれ・別の状態・別の原点・欠落・非表示で落ちる（#207）', {timeout: 180000}, async () => {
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

test('設定に無い画面・状態・幅を全部出して落とす。ほかの検査の対象の一覧とも突き合わせる（#234）', {timeout: 120000}, async () => {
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

test('外枠の無い窓・押して開く窓を照らし、承認の実測を作って固定する（#207・#234）', {timeout: 120000}, async () => {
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

test('マウスが左上に載って始まっても、あとから載り直しても、重ねていないときの配置を測る（GitHub の Linux で見つかった件）', {timeout: 120000}, async () => {
  await world(async ({dir, put, url}) => {
    put('frames.json', {frames});
    const config = basic(url, put('approved.json', approved)); config.screens[0].parts.pop();
    const run = () => check(config, dir);
    await everyCorner(run, report => assert.deepEqual(bad(report), []));
    const {results} = await atCorner(run, {stuck: true});
    assert.ok(results.some(r => r.status === 'unverified' && /マウスが画面の上に載ったまま.*html/.test(r.why)) && !results.some(r => r.status === 'failed'), JSON.stringify(results));
    // 操作した物の上にあるマウスは、そのままにする。左上に載り直したら、操作した所へ戻してから測る
    for (const step of [{hover: '#row'}, {click: '#row'}]) {
      const on = JSON.parse(JSON.stringify(config)); on.screens[0].url = url + '/on'; on.screens[0].steps = [step, {waitFor: '#row'}];
      await everyCorner(() => check(on, dir), report => assert.deepEqual(bad(report), []));
      on.screens[0].steps = [];
      assert.notDeepEqual(bad(await check(on, dir)), []);
    }
  }, {'/': {css: 'html:hover #row{left:60px}'}, '/on': {css: '#row{margin-left:9px} #row:hover{margin-left:0}'}});
});
