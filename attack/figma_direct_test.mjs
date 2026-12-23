// 鍵の要らない読み取り（tools/figma_direct.py・#205）を、**本物の器の JavaScript で作った戻り**で通す。
// Python の自己試験は戻りを自分で作るので、JS と Python でハッシュや行の作りが違っても気づけない。
//
// 走らせ方: node --test attack/figma_direct_test.mjs（Figma には触らない）
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const PY = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');

/** 見本の Figma。画面2つ（区画の中の区画にも1つ）と、部品1組（変異2つ） */
function figmaOf() {
  const nodes = new Map();
  const add = (n, parent) => { n.parent = parent; nodes.set(n.id, n); for (const c of n.children || []) add(c, n); return n; };
  const box = (id, type, name, children, more = {}) => ({ id, type, name, width: 300, height: 400, x: 0, y: 0, children, ...more });
  const text = (id, chars) => ({ id, type: 'TEXT', name: '見出し', width: 80, height: 20, x: 1.005, y: 2, characters: chars, textStyleId: 't',
    textAlignHorizontal: 'LEFT', getStyledTextSegments: () => [{ start: 0, end: 1, fontName: { family: 'Inter', style: 'Regular' }, fontSize: 16 }] });
  const page = (id, name, children) => {
    const p = { id, name, type: 'PAGE', loadAsync: async () => {}, children };
    for (const c of children) add(c, p);
    p.findAllWithCriteria = ({ types }) => [...nodes.values()].filter(n => types.includes(n.type) && !n.removed && (function up(x) { return x === p || (x && up(x.parent)); })(n));
    return p;
  };
  const root = { name: '見本のファイル', children: [
    page('0:1', 'Design', [box('9:1', 'SECTION', '確定', [
      box('1:1', 'FRAME', 'ホーム', [text('1:2', '日本語😀\u2028 | 縦棒'), box('1:3', 'ELLIPSE', 'Dot', undefined, { width: 8, height: 8 }), box('1:4', 'ELLIPSE', 'Dot', undefined, { width: 8, height: 8 })]),
      box('9:2', 'SECTION', '中の区画', [box('2:1', 'FRAME', '詳細', [text('2:2', 'あ')])]),
    ])]),
    page('0:2', '部品', [box('5:0', 'COMPONENT_SET', 'Button', [box('5:1', 'COMPONENT', 'Size=M', [text('5:3', 'OK')]), box('5:2', 'COMPONENT', 'Size=L', [])])]),
    page('0:3', '退役', [box('7:1', 'FRAME', '古い画面', [])]),
  ] };
  const style = (name, description) => ({ name, description });
  return { root, nodes, mixed: Symbol('mixed'), getNodeByIdAsync: async id => nodes.get(id) || null,
    getStyleByIdAsync: async () => ({ name: 'Body/M' }), variables: { getVariableByIdAsync: async () => null, getVariableCollectionByIdAsync: async () => null },
    getLocalTextStylesAsync: async () => [style('Body/M', '本文 ')], getLocalPaintStylesAsync: async () => [], getLocalEffectStylesAsync: async () => [] };
}
/** 保存してある書き出し。**本物の器の walk で作る** */
async function saved(figma) {
  const src = readFileSync(join(root, 'exporters/export_frames.js'), 'utf8');
  const { walk } = await new AsyncFunction('figma', src.slice(src.indexOf('function h('), src.indexOf('const SECTIONS')) + '\nreturn { walk };')(figma);
  const one = async id => { const rows = [], ids = []; await walk(figma.nodes.get(id), 0, rows, ids); return { rows, ids }; };
  return {
    frames: { '1:1': { section: '確定', name: 'ホーム', ...await one('1:1') }, '2:1': { section: '中の区画', name: '詳細', ...await one('2:1') } },
    sets: { Button: { id: '5:0', kind: 'set', variants: { 'Size=M': { id: '5:1', ...await one('5:1') }, 'Size=L': { id: '5:2', ...await one('5:2') } } } },
  };
}
async function bench() {
  const dir = mkdtempSync(join(tmpdir(), 'figma-direct-'));
  const figma = figmaOf(), s = await saved(figma);
  const put = (n, d) => writeFileSync(join(dir, n), JSON.stringify(d));
  mkdirSync(join(dir, 'log'));
  put('frames.json', { frames: s.frames, $meta: {} });
  put('components.json', { componentSets: s.sets, $meta: {} });
  put('styles.json', { text: [{ name: 'Body/M' }], paint: [], effect: [] });
  put('descs.json', { textStyles: { 'Body/M': '本文' } });
  put('scope.json', { allowed: ['Design', '部品'] });
  put('conf.json', { fileKey: 'KEY', framesExport: 'frames.json', export: 'components.json', pageScope: 'scope.json', stylesExport: 'styles.json', descsExport: 'descs.json' });
  const played = new Set();
  const cli = (...a) => {
    const r = spawnSync(PY, [join(root, 'tools/figma_direct.py'), a[0], '--config', join(dir, 'conf.json'), '--state', join(dir, 'state'), '--transcript', join(dir, 'log'), ...a.slice(1)], { encoding: 'utf8' });
    return { rc: r.status, out: r.stdout + r.stderr };
  };
  const play = async () => {
    for (const f of readdirSync(join(dir, 'state')).filter(f => f.endsWith('.js')).sort()) {
      const code = readFileSync(join(dir, 'state', f), 'utf8');
      if (played.has(code)) continue;
      played.add(code);
      assert.ok(code.length < 50000, `use_figma の上限を超えた: ${code.length}`);
      const text = await new AsyncFunction('figma', code)(figma);
      const at = new Date().toISOString(), id = 'toolu_' + played.size;
      appendFileSync(join(dir, 'log', 'a.jsonl'), [
        { type: 'assistant', timestamp: at, message: { content: [{ type: 'tool_use', id, name: 'mcp__figma__use_figma', input: { fileKey: 'KEY', code } }] } },
        { type: 'user', timestamp: at, message: { content: [{ type: 'tool_result', tool_use_id: id, content: [{ type: 'text', text }] }] } },
      ].map(x => JSON.stringify(x) + '\n').join(''));
    }
  };
  const full = async () => { let r = cli('start'); assert.equal(r.rc, 0, r.out); await play(); r = cli('next'); if (r.out.includes('渡し終わったら')) { await play(); } return cli('check'); };
  return { dir, figma, cli, play, full, done: () => rmSync(dir, { recursive: true, force: true }) };
}
test('器の行と、保存した書き出しが一致する（画面・部品・スタイル）', async () => {
  const b = await bench();
  try {
    const r = await b.full();
    assert.equal(r.rc, 0, r.out);
    assert.match(r.out, /画面 2・部品の変異 2/);
  } finally { b.done(); }
});
test('文字を1つ変えると名指しし、その画面だけを差し替えると一致する', async () => {
  const b = await bench();
  try {
    b.figma.nodes.get('1:2').characters = '日本誒😀\u2028 | 縦棒';
    let r = await b.full();
    assert.equal(r.rc, 1, r.out);
    assert.match(r.out, /画面が変わっています: 確定\/ホーム/);
    assert.ok(!r.out.includes('中の区画/詳細'), r.out);
    const before = JSON.parse(readFileSync(join(b.dir, 'frames.json'), 'utf8'));
    r = b.cli('fetch');
    for (let i = 0; i < 3 && r.out.includes('渡し終わったら'); i++) { await b.play(); r = b.cli('next'); }
    r = b.cli('apply', '--write');
    assert.equal(r.rc, 0, r.out);
    const after = JSON.parse(readFileSync(join(b.dir, 'frames.json'), 'utf8'));
    assert.deepEqual(after.frames['2:1'], before.frames['2:1']);
    assert.ok(after.frames['1:1'].rows.some(x => x.includes('日本誒')), '新しい文字が入っていない');
    assert.equal(b.cli('check').rc, 0);
  } finally { b.done(); }
});
test('下位バイトが同じ別の文字に変わっても見つける（h64 は文字の両方のバイトを見る）', async () => {
  const b = await bench();
  try {
    b.figma.nodes.get('2:2').characters = String.fromCharCode('あ'.charCodeAt(0) + 0x100);
    const r = await b.full();
    assert.equal(r.rc, 1, r.out);
  } finally { b.done(); }
});
test('増えた部品・消えた変異・スタイルの説明の違いを言う', async () => {
  const b = await bench();
  try {
    const set = b.figma.nodes.get('5:0'), extra = { id: '5:9', type: 'COMPONENT', name: 'Size=S', width: 1, height: 1, x: 0, y: 0, children: [], parent: set };
    b.figma.nodes.set('5:9', extra);
    b.figma.nodes.get('5:2').removed = true;
    b.figma.getLocalTextStylesAsync = async () => [{ name: 'Body/M', description: '見出し' }];
    const r = await b.full();
    assert.equal(r.rc, 1, r.out);
    for (const w of ['Figma にしか無い部品: Button/Size=S', '部品が Figma から消えています: Button/Size=L', 'スタイルの説明が違います: Body/M']) assert.ok(r.out.includes(w), w + '\n' + r.out);
  } finally { b.done(); }
});
test('見ていない所（深すぎる子・元の部品を比べていないインスタンス）の件数を必ず言う', async () => {
  const b = await bench();
  try {
    let r = await b.full();
    assert.match(r.out, /読めなかったもの 0 件.*部品の中 0 件/);
    const home = b.figma.nodes.get('1:1'), box = (id, children) => ({ id, type: 'FRAME', name: id, width: 1, height: 1, x: 0, y: 0, children });
    const chain = (k, n) => box(`8:${k}`, k < n ? [chain(k + 1, n)] : []);
    const far = chain(1, 9), use = { ...box('8:50', []), type: 'INSTANCE', getMainComponentAsync: async () => ({ name: '外の部品', width: 1, height: 1, remote: true }) };
    for (const n of [far, use]) { home.children.push(n); (function add(x, p) { x.parent = p; b.figma.nodes.set(x.id, x); x.children.forEach(c => add(c, x)); })(n, home); }
    await b.full();
    r = b.cli('fetch');
    for (let i = 0; i < 3 && r.out.includes('渡し終わったら'); i++) { await b.play(); r = b.cli('next'); }
    r = b.cli('apply', '--write');
    assert.equal(r.rc, 0, r.out);
    r = await b.full();
    assert.equal(r.rc, 0, r.out);
    assert.match(r.out, /読めなかったもの 1 件.*部品の中 1 件/);
    b.figma.nodes.get('8:9').width = 500;                  // 見ていない所の変更。一致と出るので、件数で分かるようにしている
    r = await b.full();
    assert.equal(r.rc, 0, r.out);
    assert.match(r.out, /一致しました（上の「見ていない所」を除く）/);
  } finally { b.done(); }
});
test('許可したページが改名されていたら、確かめられなかった（2）', async () => {
  const b = await bench();
  try {
    b.figma.root.children[0].name = 'Design 2';
    const r = await b.full();
    assert.equal(r.rc, 2, r.out);
  } finally { b.done(); }
});
test('画面の台帳を、直接読み取りの結果で確かめる（0・1・2）', async () => {
  const b = await bench();
  try {
    const put = (n, d) => writeFileSync(join(b.dir, n), JSON.stringify(d));
    const conf = JSON.parse(readFileSync(join(b.dir, 'conf.json'), 'utf8'));
    const screen = (name, at, state, more = {}) => ({ name, at, state, ...more });
    const led = { freshness: 'conf.json', zones: { confirmed: ['Design'], review: ['Design/確認中'], retired: ['退役'] }, references: ['map.json'], screens: {
      '1:1': screen('ホーム', 'Design/確定', 'confirmed'), '2:1': screen('詳細', 'Design/確定/中の区画', 'confirmed'),
      '7:1': screen('古い画面', '退役', 'retired', { replacedBy: '1:1' }) } };
    put('ledger.json', led);
    put('map.json', { home: '1:1' });
    const ledger = () => {
      const env = { ...process.env };
      delete env.FIGMA_TOKEN;
      const r = spawnSync(PY, [join(root, 'tools/screen_ledger.py'), 'check', '--config', join(b.dir, 'ledger.json'), '--state', join(b.dir, 'state'), '--transcript', join(b.dir, 'log')], { encoding: 'utf8', env });
      return { rc: r.status, out: r.stdout + r.stderr };
    };
    await b.full();
    let r = ledger();                                      // 設定に台帳を書いていないので、台帳の ID は読めていない
    assert.equal(r.rc, 2, r.out);
    assert.match(r.out, /"screenLedger" でこの台帳を書いて/);
    put('conf.json', { ...conf, screenLedger: 'ledger.json' });
    r = ledger();                                          // 読み取りが、台帳を書く前の物
    assert.equal(r.rc, 2, r.out);
    assert.equal((await b.full()).rc, 0);
    r = ledger();
    assert.equal(r.rc, 0, r.out);
    assert.match(r.out, /直接読み取り/);
    put('map.json', { home: '1:1', old: '7:1' });          // 退役した画面を、まだ指している
    r = ledger();
    assert.equal(r.rc, 1, r.out);
    assert.match(r.out, /map\.json:1/);
    put('map.json', { home: '1:1' });
    const home = b.figma.nodes.get('1:1'), zone = home.parent, old = b.figma.root.children[2];   // 確定の画面が、退役のページへ移った
    zone.children = zone.children.filter(n => n !== home);
    old.children.push(home);
    home.parent = old;
    await b.full();
    r = ledger();
    assert.equal(r.rc, 1, r.out);
    assert.match(r.out, /移っています|退役/);
  } finally { b.done(); }
});
test('同じ名前の部品を ID で区別した書き出しを、変わったと言わない（#239）', async () => {
  const b = await bench();
  try {
    // 5:0 と同じ名前の部品 6:0 を足し、書き出しは器と同じ `名前#ID` で持つ
    const set = { ...b.figma.nodes.get('5:0'), id: '6:0' }, one = { ...b.figma.nodes.get('5:2'), id: '6:1', parent: set };
    set.children = [one];
    b.figma.nodes.set('6:0', set);
    b.figma.nodes.set('6:1', one);
    const file = join(b.dir, 'components.json'), doc = JSON.parse(readFileSync(file, 'utf8')), button = doc.componentSets.Button;
    const twin = { id: '6:0', kind: 'set', variants: { 'Size=L': { ...button.variants['Size=L'], id: '6:1', ids: ['6:1'] } } };
    writeFileSync(file, JSON.stringify({ componentSets: { 'Button#5:0': button, 'Button#6:0': twin }, $meta: {} }));
    let r = await b.full();
    assert.equal(r.rc, 0, r.out);
    // 正と宣言した物だけの書き出しなら、もう片方を「Figma にしか無い」と言わない
    const names = 正 => ({ 同名の部品: { Button: { ids: ['5:0', '6:0'], 正 } } });
    writeFileSync(file, JSON.stringify({ componentSets: { Button: button }, $meta: names('5:0') }));
    r = await b.full();
    assert.equal(r.rc, 0, r.out);
    // 宣言が無ければ、書き出しに無い部品として言う
    writeFileSync(file, JSON.stringify({ componentSets: { Button: button }, $meta: names(null) }));
    r = await b.full();
    assert.equal(r.rc, 1, r.out);
    assert.match(r.out, /Figma にしか無い部品: Button\/Size=L（6:1）/);
  } finally { b.done(); }
});
