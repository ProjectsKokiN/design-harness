// Figma 側の点検（tools/figma_audit.py・#227・#228）の試験。
//
// 見本の Figma を1つ作り、use_figma の往復（会話の記録から読む）と、REST の応答の両方で読んで、
// **同じ数になる**ことと、わざと入れた間違いを1つずつ数えることを見る。通信はしない。
import test from 'node:test';
import assert from 'node:assert/strict';
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const root = fileURLToPath(new URL('..', import.meta.url));
const PY = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
const LIB = 'VariableID:' + 'a'.repeat(40) + '/1:1';
const alias = id => ({ type: 'VARIABLE_ALIAS', id });
const solid = v => ({ type: 'SOLID', color: { r: 1, g: 0, b: 0 }, ...(v ? { boundVariables: { color: alias(v) } } : {}) });

/** 見本を REST の形で書く。n(種類, ID, 名前, [x, y, 幅, 高さ], 子, ほか) */
const n = (type, id, name, [x, y, width, height], children, more = {}) =>
  ({ id, name, type, absoluteBoundingBox: { x, y, width, height }, ...(children ? { children } : {}), ...more });
const text = (id, characters, box = [0, 0, 10, 10], more = {}, style = {}) =>
  n('TEXT', id, characters, box, null, { characters, style: { textAutoResize: 'WIDTH_AND_HEIGHT', ...style }, styles: { text: 'S:t' }, ...more });
function sample() {
  const card = (id, x, kids = []) => n('INSTANCE', id, 'Card', [x, 20, 50, 50], [text(`I${id};5:2`, '本文', [x, 20, 10, 10]), ...kids], { componentId: '5:1' });
  const design = { id: '0:1', type: 'CANVAS', name: 'Design', children: [
    n('SECTION', '9:1', '一覧', [0, 0, 1000, 500], [
      n('FRAME', '9:2', '札', [0, 0, 900, 10], [
        n('FRAME', '9:3', '札1', [100, 0, 300, 10], [text('9:4', 'Ideal', [100, 0, 10, 10])]), n('FRAME', '9:5', '札2', [500, 0, 300, 10], [text('9:6', 'Loading', [500, 0, 10, 10])])]),
      n('FRAME', '1:1', '一覧', [100, 20, 300, 300], [
        card('1:2', 100),
        text('1:3', '保存する', [100, 20, 10, 10]), text('1:4', '保存 する', [100, 20, 10, 10]),
        text('1:5', '長い文字', [100, 100, 20, 10], { absoluteRenderBounds: { x: 100, y: 100, width: 60, height: 10 } }, { textAutoResize: 'NONE' }),
        text('1:6', '省略', [100, 100, 20, 10], {}, { textTruncation: 'ENDING' }),
        text('1:7', 'スタイルなし', [100, 100, 20, 10], { styles: {} }),
        n('RECTANGLE', '1:8', '色', [100, 100, 10, 10], null, { fills: [solid(), solid(LIB)], strokes: [solid('V:1')], strokeWeight: 1, cornerRadius: 4 }),
        n('RECTANGLE', '1:9', 'グラデーション', [100, 100, 10, 10], null, { fills: [{ type: 'GRADIENT_LINEAR', gradientStops: [{ color: {} }, { color: {}, boundVariables: { color: alias('V:1') } }] }] }),
        n('FRAME', '1:10', 'Frame 12', [100, 200, 100, 50], [n('RECTANGLE', '1:11', '横に長い', [100, 200, 130, 10], null), n('RECTANGLE', '1:12', '隠れた長い物', [100, 200, 10, 900], null, { visible: false })],
          { clipsContent: true, layoutMode: 'HORIZONTAL', paddingLeft: 8, itemSpacing: 4, boundVariables: { itemSpacing: alias('V:1') } }),
      ], { fills: [solid('V:1')] }),
      n('FRAME', '1:20', '一覧（読み込み中）', [500, 20, 300, 300], [
        n('INSTANCE', '1:21', 'Spinner', [500, 20, 10, 10], [], { componentId: '5:9' }),
        n('INSTANCE', '1:22', '消えた部品', [500, 20, 10, 10], [], { componentId: '6:6' }),
        n('INSTANCE', '1:23', '外の部品', [500, 20, 10, 10], [], { componentId: '7:7' }),
        n('FRAME', '1:24', '隠れた枠', [500, 20, 10, 10], [text('1:25', 'スタイルなし2', [500, 20, 5, 5], { styles: {} })], { visible: false }),
        n('INSTANCE', '1:26', 'Card', [500, 20, 50, 50], [text('I1:26;5:2', 'Label', [500, 20, 10, 10])], { componentId: '5:1' }),
        text('1:27', '保存する😀" \\', [500, 20, 10, 10]),
      ]),
    ]),
    n('FRAME', '1:30', '重なる画面', [2000, 0, 100, 100], []), n('FRAME', '1:31', '重なる画面2', [2050, 50, 100, 100], []),
  ] };
  const parts = { id: '0:2', type: 'CANVAS', name: '部品', children: [
    n('COMPONENT', '5:1', 'Card', [0, 0, 50, 50], [text('5:2', 'Label', [0, 0, 10, 10], { componentPropertyReferences: { visible: 'Show#1:0', characters: '文字#1:1' } })],
      { componentPropertyDefinitions: { 'Show#1:0': { type: 'BOOLEAN' }, 'Dead#1:2': { type: 'BOOLEAN' }, '文字#1:1': { type: 'TEXT' } } }),
    n('COMPONENT_SET', '5:7', 'Spinner', [100, 0, 50, 50], [
      n('COMPONENT', '5:9', 'Size=M', [100, 0, 10, 10], [n('ELLIPSE', '5:10', '輪', [100, 0, 5, 5], null, { componentPropertyReferences: { visible: 'Ring#2:0' } })]),
      n('COMPONENT', '5:11', 'Size=L', [120, 0, 10, 10], [])], { componentPropertyDefinitions: { 'Ring#2:0': { type: 'BOOLEAN' } } }),
  ] };
  return { document: { id: '0:0', type: 'DOCUMENT', name: '見本', children: [design, parts, { id: '0:3', type: 'CANVAS', name: '退役', children: [] }] },
    name: '見本', components: { '5:1': { key: 'a', name: 'Card' }, '5:9': { key: 'b', name: 'Size=M', componentSetId: '5:7' }, '5:11': { key: 'c', name: 'Size=L', componentSetId: '5:7' },
      '6:6': { key: 'd', name: '消えた部品' }, '7:7': { key: 'e', name: '外の部品', remote: true } },
    componentSets: { '5:7': { key: 's', name: 'Spinner' } }, styles: { 'S:t': { key: 't', name: 'Body/M', styleType: 'TEXT' } } };
}

/** REST の形の見本から、同じ中身の Plugin API の節点を作る */
function pluginOf(rest) {
  const nodes = new Map();
  // 本物の Figma は、1本のスクリプトで歩く層が多すぎると落ちる（10万層は通り、17万層を超えるページは落ちた）
  const seen = { ids: new Set(), max: 0 };
  const kidsOf = (o, list) => Object.defineProperty(o, 'children', { configurable: true, get() {
    seen.ids.add(o.id);
    for (const c of list) seen.ids.add(c.id);
    if (seen.ids.size > 100000) throw new Error('Unknown error in async plugin code');
    return list;
  } });
  const make = (r, parent) => {
    const o = { id: r.id, name: r.name, type: r.type === 'CANVAS' ? 'PAGE' : r.type, parent, visible: r.visible, absoluteBoundingBox: r.absoluteBoundingBox, clipsContent: r.clipsContent,
      fills: r.fills || [], strokes: r.strokes || [], strokeWeight: r.strokeWeight, cornerRadius: r.cornerRadius, layoutMode: r.layoutMode || 'NONE', itemSpacing: r.itemSpacing, paddingLeft: r.paddingLeft,
      boundVariables: r.boundVariables || {}, componentPropertyReferences: r.componentPropertyReferences || null, getSharedPluginData: () => '', loadAsync: async () => {} };
    if (r.type === 'TEXT') Object.assign(o, { characters: r.characters, textStyleId: (r.styles || {}).text || '', textAutoResize: r.style.textAutoResize, textTruncation: r.style.textTruncation || 'DISABLED', absoluteRenderBounds: r.absoluteRenderBounds });
    // 本物と同じく、変異は定義を持てない（読むと例外）
    if (r.type.startsWith('COMPONENT')) Object.defineProperty(o, 'componentPropertyDefinitions', { get() { if (parent.type === 'COMPONENT_SET') throw new Error('変異からは読めない'); return r.componentPropertyDefinitions || {}; } });
    if (r.type === 'INSTANCE') o.getMainComponentAsync = async () => nodes.get(r.componentId) || (c => ({ id: r.componentId, name: c.name, key: c.key, remote: !!c.remote, parent: null }))(rest.components[r.componentId]);
    if (r.children) kidsOf(o, r.children.map(c => make(c, o)));
    nodes.set(r.id, o);
    return o;
  };
  const doc = { name: 'Document', type: 'DOCUMENT' };   // use_figma では、どのファイルでもこの名前で返る
  doc.children = rest.document.children.map(p => make(p, doc));
  return { root: doc, nodes, seen, kidsOf, getNodeByIdAsync: async id => nodes.get(id) || null, getStyleByIdAsync: async id => rest.styles[id] || null,
    variables: { getVariableByIdAsync: async id => ({ name: id, remote: id === LIB }) } };
}
function bench(conf = {}) {
  const dir = mkdtempSync(join(tmpdir(), 'figma-audit-')), rest = sample(), figma = pluginOf(rest);
  const put = (f, d) => writeFileSync(join(dir, f), JSON.stringify(d));
  mkdirSync(join(dir, 'log'));
  put('scope.json', { allowed: ['Design', '部品'] });
  put('audit.json', { fileKey: 'KEY', pageScope: 'scope.json', stateColumns: { header: '札', ideal: 'Ideal', states: ['Loading'] }, ...conf });
  put('rest.json', rest);
  const cli = (...a) => {
    const r = spawnSync(PY, [join(root, 'tools/figma_audit.py'), a[0], '--config', join(dir, 'audit.json'), '--state', join(dir, 'state'), '--transcript', join(dir, 'log'), ...a.slice(1)], { encoding: 'utf8' });
    return { rc: r.status, out: r.stdout + r.stderr };
  };
  const played = new Set();
  const play = async () => {
    for (const f of readdirSync(join(dir, 'state')).filter(f => f.endsWith('.js')).sort()) {
      const code = readFileSync(join(dir, 'state', f), 'utf8');
      if (played.has(code)) continue;
      played.add(code);
      assert.ok(code.length < 50000, `use_figma の上限を超えた: ${code.length}`);
      figma.seen.ids.clear();
      const back = await new AsyncFunction('figma', code)(figma), at = new Date().toISOString(), id = 'toolu_' + played.size;
      figma.seen.max = Math.max(figma.seen.max, figma.seen.ids.size);
      assert.ok(Buffer.byteLength(back) <= 18000, `戻りが大きすぎる: ${Buffer.byteLength(back)}`);
      appendFileSync(join(dir, 'log', 'a.jsonl'), [
        { type: 'assistant', timestamp: at, message: { content: [{ type: 'tool_use', id, name: 'mcp__figma__use_figma', input: { fileKey: 'KEY', code } }] } },
        { type: 'user', timestamp: at, message: { content: [{ type: 'tool_result', tool_use_id: id, content: [{ type: 'text', text: back }] }] } },
      ].map(x => JSON.stringify(x) + '\n').join(''));
    }
  };
  const full = async (...more) => {
    let r = cli('start', ...more);
    for (let i = 0; i < 60 && r.out.includes('渡し終わったら'); i++) { await play(); r = cli('next'); }
    return r;
  };
  return { dir, figma, cli, play, full, put, played, result: () => JSON.parse(readFileSync(join(dir, 'figma-audit-result.json'), 'utf8')), done: () => rmSync(dir, { recursive: true, force: true }) };
}
// ファイルの名前は、REST の応答にしか無い
const same = d => { const { how, readAt, file, ...rest } = d; return rest; };

test('use_figma で読んでも REST で読んでも、分け方を変えても、同じ結果になる', async () => {
  const b = bench();
  try {
    await b.full();
    const once = same(b.result());
    await b.full('--nodes-per-call', '1');
    assert.ok(b.played.size > 8, '分けて読んでいない');
    assert.deepEqual(same(b.result()), once);
    for (const n of ['2', '3', '5', '11']) { await b.full('--nodes-per-call', n); assert.deepEqual(same(b.result()), once, `${n} 層ずつ`); }
    b.cli('rest', '--input', join(b.dir, 'rest.json'));
    assert.deepEqual(same(b.result()), once);
  } finally { b.done(); }
});
test('わざと入れた間違いを、1つずつ数える（#227）', async () => {
  const b = bench();
  try {
    const r = await b.full(), d = b.result();
    assert.deepEqual(d.counts, {
      '画面が区画からはみ出している': [0, 0, 0, 0], '画面どうしの重なり': [1, 0, 0, 0], '区画どうしの重なり': [0, 0, 0, 0],
      '固定の枠より大きい文字': [1, 0, 0, 0], '枠が中身を切っている（横）': [1, 0, 0, 0], '文字スタイルの無い文字': [1, 1, 0, 0],
      '変数の無い色': [1, 0, 0, 0], '変数の無いグラデーションの止め色': [1, 0, 0, 0], '変数の無い角丸': [1, 0, 0, 0],
      '変数の無い線の太さ': [1, 0, 0, 0], '変数の無い余白・すき間': [1, 0, 0, 0] });
    assert.deepEqual(d.unread, ['退役']);
    assert.deepEqual([d.fileKey, d.file], ['KEY', null]);
    assert.deepEqual(d.used['1:20'], { '5:1': 'Card', '5:7': 'Spinner', '6:6': '消えた部品', '7:7': '外の部品' });
    assert.equal(d.unseen['省略記号で切る設定の文字（切れているかは数で分からない）'], 1);
    assert.deepEqual(d.usage.部品['5:1'].n, [2, 0, 0, 0]);
    assert.deepEqual(d.usage.部品['7:7'].remote, true);
    assert.deepEqual(d.usage.変数['V:1'].n, [4, 0, 0, 0]);
    assert.deepEqual(d.usage.変数[LIB], { name: LIB, remote: true, n: [1, 0, 0, 0], pages: { Design: 1 } });
    assert.deepEqual(d.words.groups.文字, [[['保存 する', 1, 'Design'], ['保存する', 1, 'Design'], ['保存する😀" \\', 1, 'Design']]]);
    assert.equal(d.words.counts['名前を付けていない層'], 1);
    assert.match(r.out, /読んでいないページ: 退役/);
  } finally { b.done(); }
});
test('17万層を超えるページでも、1段目と表記の段が落ちずに最後まで読める（#227・#228）', async () => {
  const b = bench();
  try {
    // 小さい画面 40 枚（各 500 層）と、1枚で 16 万層の画面。どちらも最後の層に、数えるべき物を1つ入れる
    const page = b.figma.root.children[0], list = [...page.children];
    const add = (id, type, name, parent, more = {}) => {
      const o = { id, name, type, parent, fills: [], strokes: [], layoutMode: 'NONE', boundVariables: {}, absoluteBoundingBox: { x: 0, y: 0, width: 1, height: 1 }, getSharedPluginData: () => '', ...more };
      b.figma.nodes.set(id, o);
      return o;
    };
    const fill = (id, parent, groups, leaves) => {
      const unit = add(id, 'FRAME', '大きい画面', parent, { absoluteBoundingBox: { x: 0, y: 99999, width: 9, height: 9 } });
      b.figma.kidsOf(unit, Array.from({ length: groups }, (_, i) => {
        const g = add(`${id}${i + 1}00000`, 'FRAME', '組', unit);
        b.figma.kidsOf(g, Array.from({ length: leaves }, (_, k) => add(`${id}${i + 1}0${10000 + k}`, 'RECTANGLE', k === leaves - 1 ? '最後の 層' : '層', g, k === leaves - 1 ? { fills: [solid()] } : {})));
        return g;
      }));
      list.push(unit);
    };
    for (let i = 0; i < 40; i++) fill(`7${i}:`, page, 1, 498);
    fill('80:', page, 160, 999);
    add('90:1', 'RECTANGLE', '最後の層', page);
    list.push(b.figma.nodes.get('90:1'));
    b.figma.kidsOf(page, list);
    const r = await b.full(), d = b.result();
    assert.match(r.out, /対象: fileKey KEY/);
    const nodes = d.targets[0].nodes;
    assert.ok(nodes > 180000, `層の数 ${nodes}`);
    assert.equal(d.counts['変数の無い色'][0], 1 + 40 + 160);
    assert.deepEqual(d.words.groups.層の名前, [[['最後の 層', 200, 'Design'], ['最後の層', 1, 'Design']]]);
    assert.ok(b.figma.seen.max <= 60000, `1本で歩いた層 ${b.figma.seen.max}`);
  } finally { b.done(); }
});
test('本数の見込みを最初に出す。数えたあとに層が増えたら止める', async () => {
  const b = bench();
  try {
    assert.match(b.cli('start', '--nodes-per-call', '10').out, /まず、ページごとに画面の一覧と層の数を読みます（2 本）/);
    await b.play();
    const r = b.cli('next'), n = r.out.match(/本数の見込み: 全部で (\d+) 層なので、あと (\d+) 本です（点検 (\d+)・表記の揃い (\d+)）/);
    assert.ok(n && +n[2] === +n[3] + +n[4] && r.out.includes(`次の ${n[2]} 本を`), r.out);
    const unit = b.figma.nodes.get('1:1'), before = unit.children;
    const extra = { ...b.figma.nodes.get('1:9'), id: '1:999', parent: unit };
    before.push(extra);
    await b.play();
    const end = b.cli('next');
    assert.ok(end.rc === 2 && /層の数が、数えたときと違います|数えたあとに中の層が増えたか減りました/.test(end.out), end.out);
  } finally { b.done(); }
  // 分けずに丸ごと読む画面の中で増えたときは、層の数の食い違いで止まる
  const c = bench();
  try {
    c.cli('start');
    await c.play();
    assert.match(c.cli('next').out, /本数の見込み/);
    const unit = c.figma.nodes.get('1:1');
    unit.children.push({ ...c.figma.nodes.get('1:9'), id: '1:999', parent: unit });
    await c.play();
    const end = c.cli('next');
    assert.ok(end.rc === 2 && /層の数が、数えたときと違います/.test(end.out), end.out);
  } finally { c.done(); }
});
test('use_figma で読んだときは、ファイルの名前で止めない。別の fileKey に渡した物は使わない（#227）', async () => {
  const b = bench({ fileName: '見本' });
  try {
    const r = await b.full();
    assert.notEqual(r.rc, 2, r.out);
    assert.ok(!r.out.includes('Document'), r.out);
    b.put('audit.json', { ...JSON.parse(readFileSync(join(b.dir, 'audit.json'), 'utf8')), fileKey: 'OTHER' });
    assert.equal(b.cli('check').rc, 2);
    const s = b.cli('start');
    await b.play();   // 見本の会話の記録は、いつも KEY に渡している
    assert.match(b.cli('next').out, /別の Figma ファイルに渡しています/, s.out);
  } finally { b.done(); }
});
test('4つの型を止め、理由つきの宣言があれば通す（#228）', async () => {
  const b = bench();
  try {
    let r = await b.full();
    assert.equal(r.rc, 1, r.out);
    for (const m of [/主部品がページに無い: 消えた部品 .*id 6:6/, /結ばれていない切り替え: 部品 Card の Dead /, /仮の文字: 一覧（読み込み中） に、仮の文字「Label」が 1 か所/,
      /状態の列: 一覧（読み込み中）（Loading の列）だけが、Ideal の列に無い部品 Spinner /]) assert.match(r.out, m);
    assert.ok(!/の Show は/.test(r.out) && !/部品 Card を使って/.test(r.out), r.out);
    assert.match(r.out, /注意: 部品 Spinner の Ring は、変異 2 のうち 1 で/);
    const allow = [['主部品がページに無い', '6:6', '消えた部品'], ['結ばれていない切り替え', '5:1', 'Dead'], ['仮の文字', '1:20', 'Label'], ['状態の列', '*', 'Spinner'],
      ['状態の列', '*', '消えた部品'], ['状態の列', '*', '外の部品']].map(([kind, id, name]) => ({ kind, id, name, why: '見本' }));
    b.put('audit.json', { ...JSON.parse(readFileSync(join(b.dir, 'audit.json'), 'utf8')), allow });
    r = b.cli('check');
    assert.equal(r.rc, 0, r.out);
  } finally { b.done(); }
});
test('読んでいる途中で Figma が動いた・消えた単位・別のファイル・部品のページの無い応答は、確かめられなかったと言う', async () => {
  const b = bench();
  try {
    b.cli('start');
    await b.play();
    b.cli('next');
    b.figma.nodes.delete('1:30');
    await b.play();
    let r = b.cli('next');
    assert.match(r.out, /一覧を読んだあとに消えた単位があります: 1:30/);
    b.put('scope.json', { allowed: ['Design'] });
    assert.equal(b.cli('next').rc, 2);
    const rest = sample();
    b.put('nodes.json', { nodes: { '0:1': { document: rest.document.children[0], components: rest.components, componentSets: rest.componentSets, styles: rest.styles } } });
    b.put('audit.json', { pageScope: 'scope.json', placeholders: ['なし'] });
    r = b.cli('rest', '--input', join(b.dir, 'nodes.json'));
    assert.equal(r.rc, 2, r.out);
    assert.match(r.out, /主部品がページにあるか分からないインスタンス/);
    // 別々のファイルの応答を混ぜない。fileName があれば、応答の名前と照らす（応答に鍵は入っていない）
    b.put('scope.json', { allowed: ['Design', '部品'] });
    b.put('a.json', sample());
    b.put('b.json', { ...sample(), name: '別の見本' });
    r = b.cli('rest', '--input', join(b.dir, 'a.json'), '--input', join(b.dir, 'b.json'));
    assert.ok(r.rc === 2 && /別々の Figma ファイルの応答/.test(r.out), r.out);
    b.put('audit.json', { pageScope: 'scope.json', placeholders: ['なし'], fileName: '見本' });
    r = b.cli('rest', '--input', join(b.dir, 'b.json'));
    assert.ok(r.rc === 2 && /名前「別の見本」が、設定の fileName「見本」と違います/.test(r.out), r.out);
    assert.match(b.cli('rest', '--input', join(b.dir, 'nodes.json')).out, /許可したページが、応答にありません: 部品/);
  } finally { b.done(); }
});
test('大きい戻りを分けて読み、つなぎ直す', async () => {
  const b = bench();
  try {
    const page = b.figma.root.children[0], list = page.children;
    for (let i = 0; i < 400; i++) {
      const f = { id: `8:${i}`, type: 'FRAME', name: `😀"\\\u2028画面 ${i}`, parent: page, children: [], fills: [], strokes: [], layoutMode: 'NONE', boundVariables: {}, absoluteBoundingBox: { x: i * 100, y: 9000, width: 50, height: 50 } };
      list.push(f);
      b.figma.nodes.set(f.id, f);
    }
    await b.full();
    assert.equal(b.result().targets[0].units, 405);
    assert.equal(b.result().units['8:399'][0], '😀"\\\u2028画面 399');
  } finally { b.done(); }
});
test('読み上げ名の重なりと揃い、外部の参照の出どころ、見ていない層を数える', async () => {
  const b = bench({ labelMarker: '｜読み上げ名：', libraries: { 共通ライブラリ: ['外の', 'VariableID:aaaa'] }, stateColumns: undefined });
  try {
    b.figma.nodes.get('1:8').name = '×｜読み上げ名：閉じる';
    b.figma.nodes.get('1:9').name = '×｜読み上げ名：閉じる';
    b.figma.nodes.get('1:21').name = '×｜読み上げ名：閉 じる';
    b.figma.nodes.get('1:11').layoutPositioning = 'ABSOLUTE';
    b.figma.nodes.get('1:8').getSharedPluginData = () => 'fill,radius';
    const r = await b.full(), d = b.result();
    assert.deepEqual(d.words.sameLabel, [{ unit: '1:1', label: '閉じる', n: 2, ids: ['1:8', '1:9'] }]);
    assert.deepEqual(d.words.groups.読み上げ名.map(g => g.map(x => x.slice(0, 2))), [[['閉じる', 2], ['閉 じる', 1]]]);
    assert.ok(!('枠が中身を切っている（横）' in d.counts) && d.unseen['絶対配置の子のはみ出し'] === 1);
    assert.ok(!('変数の無い色' in d.counts) && !('変数の無い角丸' in d.counts) && d.unseen['意図した直値の印がある値'] === 2);
    assert.match(r.out, /部品: 4 種・5 か所。外部のライブラリ: 共通ライブラリ 1 種 1 か所/);
    assert.match(r.out, /状態の列（設定に stateColumns がありません）/);
  } finally { b.done(); }
});
