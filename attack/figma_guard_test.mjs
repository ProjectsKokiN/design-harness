// 書き換えの前後の写し（tools/figma_guard.py・#229・#231）を、**本物の器の JavaScript で作った戻り**で通す。
// Python の自己試験は戻りを自分で作るので、器が欄を落としても・ハッシュの作りが違っても気づけない。
//
// 走らせ方: node --test attack/figma_guard_test.mjs（Figma には触らない）
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const PY = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const MIXED = Symbol('mixed');

/** 見本の Figma。部品「ボタン」と、それを使う画面。インスタンスの中の子は、元の部品と別の節点として持つ */
function figmaOf() {
  const nodes = new Map();
  const add = (n, parent) => { n.parent = parent; nodes.set(n.id, n); for (const c of n.children || []) add(c, n); return n; };
  const node = (id, type, name, more = {}) => ({ id, type, name, x: 0, y: 0, width: 100, height: 40, visible: true, opacity: 1, fills: [], boundVariables: {}, ...more });
  const text = (id, characters, more = {}) => node(id, 'TEXT', '字', { characters, fontSize: 16, getStyledTextSegments: () => [{ characters, fontSize: 16 }], ...more });
  const label = text('2:1', 'OK'), icon = node('2:2', 'VECTOR', '印', { vectorPaths: [{ data: 'M0 0 L10 10' }] });
  const button = node('2:0', 'COMPONENT', 'ボタン', { key: 'k1', remote: false, children: [label, icon], componentPropertyDefinitions: { 'Show#1:0': { type: 'BOOLEAN', defaultValue: true } } });
  const use = id => node(id, 'INSTANCE', 'ボタン', {
    children: [text(`I${id};2:1`, 'OK'), node(`I${id};2:2`, 'VECTOR', '印', { vectorPaths: [{ data: 'M0 0 L10 10' }] })],
    componentProperties: { 'Show#1:0': { type: 'BOOLEAN', value: true } }, getMainComponentAsync: async () => button,
    // 値は元と同じでも、印だけが残っている上書き
    overrides: [{ id: `I${id};2:1`, overriddenFields: ['characters', 'fills'] }, { id, overriddenFields: ['componentProperties'] }] });
  const keep = node('1:3', 'FRAME', '料金', { cornerRadius: MIXED, topLeftRadius: 8, children: [text('1:4', '100円', { reactions: [{ a: 'x'.repeat(5000) + '1' }] }), use('1:5')] });
  const screen = node('1:1', 'FRAME', '画面', { layoutMode: 'VERTICAL', children: [text('1:2', '見出し\u2028 | 😀', { fontSize: MIXED }), keep] });
  const page = { id: '0:1', name: 'デザイン', type: 'PAGE', loadAsync: async () => { page.loaded = true; }, children: [screen, node('3:1', 'FRAME', 'となりの画面')] };
  const parts = { id: '0:2', name: '部品', type: 'PAGE', loadAsync: async () => { parts.loaded = true; }, children: [button] };
  const doc = { id: '0:0', type: 'DOCUMENT', name: '見本のファイル', children: [page, parts] };
  for (const p of doc.children) add(p, doc);
  return { root: doc, nodes, mixed: MIXED, page, parts, screen, keep, button, node, text, use, add,
    getNodeByIdAsync: async id => nodes.get(id) || null,
    remove(id) { const n = nodes.get(id); n.parent.children.splice(n.parent.children.indexOf(n), 1); const go = x => { nodes.delete(x.id); (x.children || []).forEach(go); }; go(n); },
    append(n, parent) { parent.children.push(n); add(n, parent); return n; } };
}
/** 器が何かを書き込んだら落ちる Figma */
function readOnly(x, seen = new Map()) {
  if (typeof x !== 'object' || x === null) return x;
  if (seen.has(x)) return seen.get(x);
  const p = new Proxy(x, {
    get(t, k) { const v = t[k]; return typeof v === 'function' ? (...a) => { const r = v.apply(t, a); return r instanceof Promise ? r.then(y => readOnly(y, seen)) : r; } : readOnly(v, seen); },
    set(t, k, v) { if (k === 'skipInvisibleInstanceChildren') return true; throw new Error(`書き込みました: ${String(k)}`); },
    deleteProperty(t, k) { throw new Error(`消しました: ${String(k)}`); } });
  seen.set(x, p);
  return p;
}
function bench(nodes = [{ id: '1:3', name: '料金の枠', said: '触らないで' }]) {
  const dir = mkdtempSync(join(tmpdir(), 'figma-guard-')), f = figmaOf(), played = new Set();
  mkdirSync(join(dir, 'log'));
  writeFileSync(join(dir, 'conf.json'), JSON.stringify({ fileKey: 'KEY', figmaProtected: 'list.json' }));
  writeFileSync(join(dir, 'list.json'), JSON.stringify({ nodes }));
  const cli = (cmd, name, ...a) => {
    const r = spawnSync(PY, [join(root, 'tools/figma_guard.py'), cmd, '--config', join(dir, 'conf.json'), '--state', join(dir, 'state'), '--transcript', join(dir, 'log'), '--name', name, ...a], { encoding: 'utf8' });
    return { rc: r.status, out: r.stdout + r.stderr };
  };
  const play = async name => {
    for (const file of readdirSync(join(dir, 'state', name)).filter(x => x.endsWith('.js')).sort()) {
      const code = readFileSync(join(dir, 'state', name, file), 'utf8');
      if (played.has(code)) continue;
      played.add(code);
      assert.ok(code.length < 50000, `use_figma の上限を超えた: ${code.length}`);
      f.turn = (f.turn || 0) + 1;      // 高さの揺れの見本: 1本のスクリプトの中では同じ値、次の1本では別の値
      // 時計の見本: f.tick があれば、時計を見るたびに進む。f.limit を超えた1本は、本物と同じように Figma が止める
      let clock = 0;
      const Clock = f.tick ? { now: () => clock += f.tick } : Date;
      const text = await new AsyncFunction('figma', 'Date', code)(readOnly(f), Clock), late = f.limit && clock > f.limit, at = new Date().toISOString(), id = 'toolu_' + played.size;
      f.asked = [...(f.asked || []), [Number(/"start":(\d+)/.exec(code)?.[1]), Number(/"total\\?":(\d+)/.exec(text)?.[1])]];      // 目次の始めの番号と、範囲の全部の数
      assert.ok(Buffer.byteLength(text) < 20000, `戻りが切れる大きさ: ${Buffer.byteLength(text)}`);
      appendFileSync(join(dir, 'log', 'a.jsonl'), [
        { type: 'assistant', timestamp: at, message: { content: [{ type: 'tool_use', id, name: 'mcp__figma__use_figma', input: { fileKey: 'KEY', code } }] } },
        { type: 'user', timestamp: at, message: { content: [{ type: 'tool_result', tool_use_id: id, is_error: Boolean(late || f.flaky), content: [{ type: 'text', text: late ? 'Error: the plugin ran past its execution deadline' : f.flaky ? 'An unexpected error occurred' : text }] }] } },
      ].map(x => JSON.stringify(x) + '\n').join(''));
    }
  };
  const take = async (cmd, name, ...a) => {
    let r = cli(cmd, name, ...a);
    const said = [r.out];
    for (let i = 0; i < 40 && r.out.includes('渡し終わったら'); i++) { await play(name); r = cli('next', name); said.push(r.out); if (f.flaky) break; }
    return { ...r, said: said.join('\n') };
  };
  /** 前 → 書き換え → 後 */
  const job = async (work, scope = ['1:1'], trace = true) => {
    const r = await take('before', '作業', '--scope', ...scope);
    assert.equal(r.rc, 0, r.out);
    await work(f);
    if (trace) appendFileSync(join(dir, 'log', 'a.jsonl'), JSON.stringify({ type: 'assistant', timestamp: new Date().toISOString(), message: { content: [
      { type: 'tool_use', id: 'toolu_edit', name: 'mcp__figma__use_figma', input: { fileKey: 'KEY', code: 'node.remove()' } }] } }) + '\n');
    return take('after', '作業');
  };
  return { dir, f, cli, play, take, job, done: () => rmSync(dir, { recursive: true, force: true }) };
}
const it = (name, work, want, words, nodes, scope, first) => test(name, async () => {
  const b = bench(nodes);
  try {
    if (first) first(b.f);
    const r = await b.job(work, scope);
    assert.equal(r.rc, want, r.out);
    for (const w of words) assert.ok(r.out.includes(w), `「${w}」が無い\n${r.out}`);
  } finally { b.done(); }
});

it('何も変えなければ 0。上書きは印と値の2つで言う', () => {}, 0, ['守る物は変わっていません', '印 3 → 3／うち値が元の部品と違う 0 → 0／比べられない 0 → 0', '変わっていません']);
it('範囲の中だけの変化は、前と後の値を出して 0', f => { f.nodes.get('1:2').characters = '新しい'; }, 0, ['字（TEXT 1:2）: characters: "見出し', '→ "新しい"']);
it('守る物の中の字の上書き', f => { f.nodes.get('1:4').characters = '200円'; }, 1, ['characters: "100円" → "200円"', '料金の枠']);
it('守る物の削除', f => f.remove('1:3'), 1, ['削除: 料金（FRAME 1:3）']);
it('複製して元を消す（作り直し）', f => { f.remove('1:3'); f.append(f.node('8:3', 'FRAME', '料金', { children: [f.text('8:4', '100円')] }), f.screen); }, 1, ['作り直し: 料金（FRAME 1:3） が消えて、同じ名前の 8:3']);
it('範囲の外側ごと消す', f => f.remove('1:1'), 1, ['削除: 料金']);
it('外側の画面を隠す', f => { f.screen.visible = false; }, 1, ['外側の枠']);
it('インスタンスの字を上書きする', f => { f.nodes.get('I1:5;2:1').characters = 'NG'; }, 1, ['上書き 字 の characters: "OK" → "NG"', '違う 0 → 1']);
it('インスタンスの上書きを、値を変えずに外す（印だけの変化）', f => { f.nodes.get('1:5').overrides = []; }, 1, ['印なし', '印 3 → 0']);
it('インスタンスの中の、印に残らない変化', f => { f.nodes.get('I1:5;2:2').vectorPaths = [{ data: 'M0 0 L9 9' }]; }, 1, ['インスタンスの中の vectorPaths が変わった']);
it('インスタンスを別の部品に差し替える', f => { const other = { ...f.button, id: '2:9', name: '別のボタン' }; f.nodes.get('1:5').getMainComponentAsync = async () => other; }, 1, ['mainComponent', '別のボタン']);
it('透けの 0 と、小さい値の変化を落とさない', f => { f.nodes.get('1:4').opacity = 0; }, 1, ['opacity: （なし・既定） → 0']);
it('並び順だけの変化', f => { f.keep.children.reverse(); }, 1, ['並び順']);
it('読めない欄がある守る物は、変わっていないと言わない', f => { Object.defineProperty(f.nodes.get('1:4'), 'effects', { get() { throw new Error('x'); }, enumerable: true }); }, 2, ['読めなかった欄があります', 'effects']);
it('範囲の外に複製が増えたら言う', f => { f.append(f.node('8:9', 'FRAME', '料金'), f.page); }, 0, ['**変わっています**（1 個 → 2 個']);
it('インスタンスの中の節点を名指しで守る', f => { f.nodes.get('I1:5;2:1').characters = 'NG'; }, 1, ['字（TEXT I1:5;2:1）'], [{ id: 'I1:5;2:1', name: 'ボタンの字', said: 'そのまま' }]);
it('長い値は、同じ長さで後ろだけ変わっても言う', f => { f.nodes.get('1:4').reactions = [{ a: 'x'.repeat(5000) + '2' }]; }, 1, ['reactions', 'ハッシュで比べました']);

it('インスタンスの中に読めない欄があれば、変わっていないと言わない', f => { Object.defineProperty(f.nodes.get('I1:5;2:2'), 'effects', { get() { throw new Error('x'); }, enumerable: true }); }, 2, ['読めなかった欄があります', '中の effects']);
it('字の一部だけの書式の変化', f => {
  const n = f.nodes.get('1:4'), part = c => [{ characters: '10', fontSize: 16 }, { characters: '0円', fontSize: 20, fills: [{ type: 'SOLID', color: c }] }];
  n.getStyledTextSegments = () => part('青');
}, 1, ['segments', '"青"'], undefined, undefined, f => {
  const n = f.nodes.get('1:4');
  n.fontSize = MIXED;
  n.getStyledTextSegments = () => [{ characters: '10', fontSize: 16 }, { characters: '0円', fontSize: 20, fills: [{ type: 'SOLID', color: '赤' }] }];
});
test('書き換えの跡も変化も無ければ、合格にしない（書き換えたあとに「前」を取った形）', async () => {
  const b = bench();
  try {
    b.f.nodes.get('1:4').characters = '200円';      // 前の写しより先に書き換えてしまった
    const r = await b.job(() => {}, ['1:1'], false);
    assert.equal(r.rc, 2, r.out);
    assert.match(r.out, /比べる書き換えがありません/);
  } finally { b.done(); }
});

test('大きい範囲は束に分け、全部を1つずつ読む。開いていないページは読み込まない', async () => {
  const b = bench();
  try {
    for (let i = 0; i < 400; i++) b.f.append(b.f.text(`5:${i}`, `行 ${i} `.repeat(10)), b.f.screen);
    const r = await b.job(f => { f.nodes.get('5:399').characters = '最後の行'; });
    assert.equal(r.rc, 0, r.out);
    assert.ok(r.out.includes('5:399') && r.out.includes('変わった物（守る物の外）: 1 件'), r.out);
    const doc = JSON.parse(readFileSync(join(b.dir, 'state', '作業', 'before.json'), 'utf8'));
    assert.ok(doc.chunks.length > 2, `束 ${doc.chunks.length}`);
    assert.equal(doc.total, 405);
    assert.ok(b.f.page.loaded && !b.f.parts.loaded, 'ページの読み込み');
  } finally { b.done(); }
});
test('Figma に無い ID があれば、前の写しを保存しない', async () => {
  const b = bench();
  try {
    const r = await b.take('before', '作業', '--scope', '1:1', '99:1');
    assert.equal(r.rc, 2, r.out);
    assert.match(r.out, /Figma に無い ID があります: 99:1/);
    assert.ok(!existsSync(join(b.dir, 'state', '作業', 'before.json')));
  } finally { b.done(); }
});

/** 守る枠の高さと、その中の物の縦の位置・インスタンスの中の高さを、when が真のときだけ別の値にする */
const tall = (f, when) => {
  const flip = (id, k, a, c) => Object.defineProperty(f.nodes.get(id), k, { configurable: true, enumerable: true, get: () => when(f) ? c : a });
  flip('1:3', 'height', 40, 38);
  flip('1:5', 'y', 0, -2);
  flip('I1:5;2:2', 'height', 40, 39);
};
const odd = f => f.turn % 2 === 1;
it('高さだけが違うときは、変わったとも変わっていないとも言わず、揺れの可能性を名指しする', f => tall(f, () => true), 2,
  ['高さか縦の位置だけが違います（', '**揺れの可能性**', 'after --redo', 'height: 40 → 38', '料金（FRAME 1:3）', 'インスタンスの中の 高さか縦の位置 が変わった']);
it('高さが揺れていても、中の字の変更は変わったと言う', f => { tall(f, () => true); f.nodes.get('1:4').characters = '200円'; }, 1, ['characters: "100円" → "200円"', '守る物が変わっています（1 件）']);
it('高さは同じで、縦に動かしただけなら、変わったと言う', f => { f.nodes.get('1:5').y = 30; }, 1, ['y: 0 → 30', '守る物が変わっています']);
it('幅も変わっていれば、変わったと言う', f => { f.keep.height = 38; f.keep.width = 99; }, 1, ['width: 100 → 99']);
it('インスタンスの中の幅の変化は、変わったと言う', f => { f.nodes.get('I1:5;2:2').width = 99; }, 1, ['インスタンスの中の 横の位置か幅 が変わった']);
it('範囲の外の高さだけの違いも、揺れの可能性と言う', f => { f.nodes.get('3:1').height = 41; }, 0, ['高さか縦の位置だけが違います（**揺れの可能性**。1 個 → 1 個']);
test('写しを取っている間に高さが行き来しても、止まらない。取り直して前と同じ値が出れば 0', async () => {
  const b = bench();
  try {
    tall(b.f, odd);                                        // 束の切れ目を決めたときと、中身を読んだときで値が違う
    let r = await b.job(() => {});
    assert.ok(!r.out.includes('途中で Figma が動いた'), r.out);
    assert.match(r.out, /前の写しを取る間に、高さが読むたびに違う値で返りました（\*\*揺れの可能性\*\*）: 画面（1:1）/);
    assert.equal(r.rc, 0, r.out);
    b.f.turn++;                                            // 後の写しだけ、別の値が返る並び
    r = await b.take('after', '作業', '--redo');
    assert.equal(r.rc, 2, r.out);
    b.f.turn++;
    r = await b.take('after', '作業', '--redo');
    assert.equal(r.rc, 0, r.out);
  } finally { b.done(); }
});
/** 部品が自分の高さを上書きしている形。many は、上書きの一覧が長くてハッシュになる形 */
const stretch = (f, many) => {
  const use = f.nodes.get('1:5');
  use.overrides = [...use.overrides, { id: '1:5', overriddenFields: ['height'] }];
  if (many) {
    use.children.push(...Array.from({ length: 120 }, (_, i) => f.text(`I1:5;2:${i + 10}`, `長い一覧にするための字 ${i}`)));
    for (const c of use.children.slice(2)) { c.parent = use; f.nodes.set(c.id, c); use.overrides.push({ id: c.id, overriddenFields: ['characters'] }); }
  }
};
const grow = (f, when) => Object.defineProperty(f.nodes.get('1:5'), 'height', { configurable: true, enumerable: true, get: () => when(f) ? 38 : 40 });
for (const many of [false, true]) {
  const kind = many ? '（上書きの一覧が長いとき）' : '';
  test(`部品が上書きした高さが揺れても、写しを最後まで取れる${kind}`, async () => {
    const b = bench();
    try {
      stretch(b.f, many);
      grow(b.f, odd);
      const r = await b.job(() => {});
      assert.ok(!r.out.includes('途中で Figma が動いた'), r.out);
      assert.match(r.out, /前の写しを取る間に、高さが読むたびに違う値で返りました/);
      if (many) assert.equal(JSON.stringify(JSON.parse(readFileSync(join(b.dir, 'state', '作業', 'before.json'), 'utf8')).chunks).includes('"tall":[['), true);
    } finally { b.done(); }
  });
  it(`部品が上書きした高さだけが変わったら、変わっていないとは言わない${kind}`, f => grow(f, () => true), 2, ['高さか縦の位置だけが違います（', 'height'], undefined, undefined, f => stretch(f, many));
  it(`高さと一緒に、ほかの上書きも変わったら、変わったと言う${kind}`, f => { grow(f, () => true); f.nodes.get('I1:5;2:1').characters = 'NG'; }, 1, ['守る物が変わっています'], undefined, undefined, f => stretch(f, many));
  it(`高さと一緒に、上書きの印だけが1つ消えても、変わったと言う${kind}`, f => { grow(f, () => true); f.nodes.get('1:5').overrides.pop(); }, 1, ['守る物が変わっています'], undefined, undefined, f => { stretch(f, many); if (!many) f.nodes.get('1:5').overrides.reverse(); });
}
test('写しを取っている間に字が変わったら、高さが揺れていても止める', async () => {
  const b = bench();
  try {
    tall(b.f, odd);
    Object.defineProperty(b.f.nodes.get('1:4'), 'characters', { configurable: true, enumerable: true, get: () => b.f.turn > 1 ? '200円' : '100円' });
    const r = await b.take('before', '作業', '--scope', '1:1');
    assert.ok(r.rc === 2 && /途中で Figma が動いた/.test(r.out), r.out);
  } finally { b.done(); }
});

// 大きい画面（#254）。1本に時間をかけすぎると Figma が止めるので、目次を途中で切り上げて次の1本へ渡す
const big = f => { for (let i = 0; i < 60; i++) f.append(f.node(`7:${i}`, 'FRAME', `枠${i}`, { reactions: [{ a: String(i).repeat(300) }] }), f.screen); };
const steps = said => [...said.matchAll(/(\d+)-before-index\.js/g)].map(m => m[1]).filter((x, i, a) => a.indexOf(x) === i).length;
test('時間が足りなければ目次を自動で分け、続きを入れた本数を書き換える前に言う。結果は1本で読んだときと同じ（#254）', async () => {
  const run = async (set, edit) => { const b = bench(); try { big(b.f); Object.assign(b.f, set); const first = await b.take('before', '大', '--scope', '1:1'); if (first.rc) return first; edit(b.f); const last = await b.take('after', '大'); return { ...last, said: first.said, all: last.said }; } finally { b.done(); } };
  const edit = f => { f.nodes.get('7:50').name = '改名'; };
  const whole = await run({}, edit), slow = await run({ tick: 500 }, edit), stop = await run({ tick: 500, limit: 3000 }, edit);
  assert.equal(steps(whole.said), 1, whole.said);
  for (const r of [whole, slow, stop]) { assert.equal(r.rc, 0, r.out); assert.ok(r.out.includes('名前: 枠50 → 改名'), r.out); }
  assert.ok(steps(slow.said) > 2 && /本数の目安: 前の写しに全部でおよそ \d+ 本（目次 \d+・中身 \d+）/.test(slow.said) && /本数の見込み: 前の写しに全部で \d+ 本.*合わせておよそ \d+ 本/.test(slow.said), slow.said);
  // 言った本数と、実際に渡した本数が合う
  const said = Number(/本数の見込み: 前の写しに全部で (\d+) 本/.exec(slow.said)[1]), used = new Set([...slow.said.matchAll(/(\d+)-before-(?:index|rows)\.js/g)].map(m => m[1])).size;
  assert.equal(said, used, slow.said);
  const rough = Number(/本数の目安: 前の写しに全部でおよそ (\d+) 本/.exec(slow.said)[1]);
  assert.ok(Math.abs(rough - used) <= used * 0.35, `目安 ${rough}・実際 ${used}`);
  assert.ok(/Figma の時間の上限で止まりました。1本にかける時間を 4 秒までに/.test(stop.said) && /2 秒までに/.test(stop.said), stop.said);
  assert.ok((stop.all.match(/時間の上限で止まりました/g) || []).length <= 3, stop.all);
});
test('いくら短くしても時間切れなら、分け方を言って 2 で止まる。範囲の外だけが残っても読む（#254）', async () => {
  const b = bench(); try { big(b.f); Object.assign(b.f, { tick: 500, limit: 400 }); const r = await b.take('before', '大', '--scope', '1:1'); assert.equal(r.rc, 2, r.out); assert.ok(r.out.includes('--scope を画面1つ・その中の枠1つまで小さくして') && r.out.includes('--skip-outside'), r.out); } finally { b.done(); }
  // どこかの速さでは、範囲をちょうど読み終えた所で時間が切れる。範囲の外は、次の1本（始まり＝範囲の全部の数）で読む
  let apart = 0;
  for (const tick of [900, 1100, 1300, 1600, 2000, 2500]) { const d = bench(); try { d.f.tick = tick; const r = await d.take('before', '外', '--scope', '1:1'); assert.equal(r.rc, 0, r.out); if (d.f.asked.some(([start, total]) => start > 0 && start === total)) apart++; } finally { d.done(); } }
  assert.ok(apart > 0, '範囲の外を、時間の切れた1本で続けて読んでいる');
  const c = bench(); try { c.f.tick = 2500; const r = await c.job(f => { f.append(f.node('8:9', 'FRAME', '料金'), f.page); }); assert.equal(r.rc, 0, r.out); assert.ok(r.out.includes('**変わっています**（1 個 → 2 個'), r.out); } finally { c.done(); }
});
test('Figma の一時的な失敗は、同じ物をもう1回渡すように言い、渡し直せば通る（#254）', async () => {
  const b = bench(); try { b.f.flaky = true; const r = await b.take('before', '小', '--scope', '1:1'); assert.equal(r.rc, 2, r.out); assert.ok(r.out.includes('An unexpected error occurred') && r.out.includes('同じファイルをもう1回そのまま渡せば通ります'), r.out); assert.ok(!r.out.includes('時間の上限'), r.out); } finally { b.done(); }
});
test('写しの中身の1本が時間切れになったら、くり返させず、範囲を小さくする案内を出す（#254）', async () => {
  const b = bench(); try {
    b.cli('before', '小', '--scope', '1:1'); await b.play('小');
    const rows = b.cli('next', '小'); assert.ok(/before-rows\.js/.test(rows.out) && !rows.out.includes('時間の上限'), rows.out);
    Object.assign(b.f, { tick: 5, limit: 1 }); await b.play('小');
    const r = b.cli('next', '小');
    assert.equal(r.rc, 2, r.out); assert.ok(/時間の上限で止まりました（\d+-before-rows\.js/.test(r.out) && r.out.includes('--scope を画面1つ・その中の枠1つまで小さくして') && !r.out.includes('一時的な失敗'), r.out);
  } finally { b.done(); }
});
