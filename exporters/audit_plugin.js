// Figma 側の点検を use_figma（鍵なし）で回すための後ろ半分（#227・#228・2026-12-24）。
//
// **手で貼って使う物ではありません。**`tools/figma_audit.py` が、`direct_read.js` の答え方の部分と
// `audit_core.js` の後ろにこれをつなぎ、`REQ` を頭に付けてスクリプトを作ります。**読むだけで、Figma は変えません。**
//
// REQ.mode: outline（REQ.page の単位の一覧と、層を数えた分）/ count（数える続き）/ units（REQ.pieces の点検）/ words（REQ.pieces の表記の揃い）
//
// **戻りが1回に収まらないときは、同じ計算をやり直して、続き（REQ.part）だけを返します。**本物の Figma は、同じ層の高さを
// 読むたびに少し違う値で返すことがあるので、答えを2つに分けます。
//   data      高さに左右されない分。文字列を切って返し、`hash` で照らす。違えば、途中で Figma が動いている（止める）
//   measured  高さで決まる分（{ 項目: 値 }）。**項目の途中では切らない**ので、1つの項目はいつも1回の計算でそろう。
//             `marks`（項目ごとのハッシュ）が計算ごとに違えば、揺れとして名指しする（止めない）
// 1本目は data の初めと、入る分の measured と、残りの分け方（cuts・later）を返します。続きの分け方は1本目だけが決めます。

// 見えない層も読む（既定で飛ばす設定だと、隠れている数が REST と食い違う）。読み方の設定で、ファイルは変わらない
figma.skipInvisibleInstanceChildren = false;

const g = (n, k) => { try { const v = n[k]; return v === undefined ? null : v; } catch (e) { return null; } };
const isMixed = v => typeof v === 'symbol';
const boxOf = b => b ? { x: b.x, y: b.y, w: b.width, h: b.height } : null;
const idsIn = v => (Array.isArray(v) ? v : v && !v.id && typeof v === 'object' ? Object.values(v) : [v]).filter(x => x && x.id).map(x => x.id);
const memo = f => { const m = new Map(); return async id => { if (!m.has(id)) m.set(id, await f(id)); return m.get(id); }; };
const paintsOf = v => (Array.isArray(v) ? v : []).filter(p => p.visible !== false).map(p => ({
  kind: p.type.startsWith('GRADIENT') ? 'GRADIENT' : p.type,
  vars: p.type.startsWith('GRADIENT') ? (p.gradientStops || []).map(s => idsIn(s.boundVariables && s.boundVariables.color)[0] || null)
    : [idsIn(p.boundVariables && p.boundVariables.color)[0] || null] }));
const RECS = new Map();
const A = {
  kids: n => n.children || [],
  refs: n => g(n, 'componentPropertyReferences'),
  word: n => ({ id: n.id, name: n.name, type: n.type, vis: n.visible !== false, chars: n.type === 'TEXT' ? n.characters : null }),
  rec(n) {
    if (RECS.has(n.id)) return RECS.get(n.id);
    const bv = g(n, 'boundVariables') || {}, one = k => idsIn(bv[k])[0] || null, type = n.type;
    const r = { id: n.id, name: n.name, type, vis: n.visible !== false, box: boxOf(g(n, 'absoluteBoundingBox')), clip: g(n, 'clipsContent') === true,
      scroll: !['NONE', null].includes(g(n, 'overflowDirection')), abs: g(n, 'layoutPositioning') === 'ABSOLUTE',
      fills: paintsOf(g(n, 'fills')), strokes: paintsOf(g(n, 'strokes')), refs: g(n, 'componentPropertyReferences'), styles: [] };
    for (const [k, to] of [['fillStyleId', 'fillStyle'], ['strokeStyleId', 'strokeStyle'], ['effectStyleId', null], ['gridStyleId', null], ['textStyleId', null]]) {
      const v = g(n, k);
      if (typeof v === 'string' && v) { r.styles.push(v); if (to) r[to] = v; }
    }
    const corner = ['topLeftRadius', 'topRightRadius', 'bottomRightRadius', 'bottomLeftRadius'];
    r.radius = isMixed(g(n, 'cornerRadius')) ? corner.map(k => [g(n, k), one(k)]) : [[g(n, 'cornerRadius'), one('topLeftRadius') || one('cornerRadius')]];
    const side = ['strokeTopWeight', 'strokeRightWeight', 'strokeBottomWeight', 'strokeLeftWeight'];
    r.weight = !r.strokes.length ? [] : isMixed(g(n, 'strokeWeight')) ? side.map(k => [g(n, k), one(k)]) : [[g(n, 'strokeWeight'), one('strokeWeight') || one('strokeTopWeight')]];
    const lay = g(n, 'layoutMode');
    r.space = !lay || lay === 'NONE' ? [] : ['paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft',
      ...(lay === 'GRID' ? ['gridRowGap', 'gridColumnGap'] : g(n, 'primaryAxisAlignItems') === 'SPACE_BETWEEN' ? [] : ['itemSpacing'])].map(k => [g(n, k), one(k)]);
    // 結んだ変数の全部。塗り・線は塗りの側（止め色を含む）から数え、二重に数えない
    r.vars = Object.entries(bv).filter(([k]) => !['fills', 'strokes', 'componentProperties'].includes(k)).flatMap(([, v]) => idsIn(v));
    for (const p of [...r.fills, ...r.strokes]) for (const v of p.vars) if (v) r.vars.push(v);
    for (const e of g(n, 'effects') || []) for (const v of Object.values((e && e.boundVariables) || {})) r.vars.push(...idsIn(v));
    if (type === 'TEXT') {
      const ts = g(n, 'textStyleId'), auto = g(n, 'textAutoResize');
      r.chars = n.characters;
      r.textStyle = isMixed(ts) ? 'mixed' : ts ? 'yes' : 'no';
      r.trunc = auto === 'TRUNCATE' || g(n, 'textTruncation') === 'ENDING';
      r.fixedText = auto === 'NONE';
      r.ink = r.fixedText ? boxOf(g(n, 'absoluteRenderBounds')) : null;
    }
    if (type === 'COMPONENT_SET' || (type === 'COMPONENT' && n.parent && n.parent.type !== 'COMPONENT_SET')) r.defs = g(n, 'componentPropertyDefinitions');
    try { r.raw = (n.getSharedPluginData('harness', 'raw') || '').split(',').map(s => s.trim()); } catch (e) { r.raw = []; }
    RECS.set(n.id, r);
    return r;
  },
  async main(n) {
    const m = await n.getMainComponentAsync();
    if (!m) return null;
    const set = m.parent && m.parent.type === 'COMPONENT_SET' ? m.parent : null;
    let p = m;
    while (p && p.type !== 'PAGE') p = p.parent;
    return { id: m.id, set: set ? set.id : null, name: set ? set.name : m.name, key: m.key, remote: m.remote, onPage: !!p };
  },
  variable: memo(id => figma.variables.getVariableByIdAsync(id)),
  style: memo(id => figma.getStyleByIdAsync(id)),
};
const chosen = figma.root.children.filter(p => REQ.pages.includes(p.name));
let result;
const tops = [];      // units: 固まりごとの、いちばん外の画面
/** 固まり1つを、点検が歩ける形にする。外側の様子（隠れている・部品の中・部品の本体）は、親をたどって決める */
async function openPiece([, id, , from, to]) {
  const node = await figma.getNodeByIdAsync(id);
  if (!node) return null;
  if (from === -1 && A.kids(node).length !== to) return { moved: true };
  const range = from >= 0, chain = [];
  let page = range ? node : node.parent, section = null, vis = true;
  for (; page && page.type !== 'PAGE'; page = page.parent) { chain.push(page); if (page.type === 'SECTION' && !section) section = page.id; if (page.visible === false) vis = false; }
  const inside = chain.filter(p => p.type !== 'SECTION'), near = inside[0];   // 単位の中の親。一番外が単位そのもの
  return { node, page: page.name, section, vis, self: from === -1, top: inside[inside.length - 1] || node, kids: range ? A.kids(node).slice(from, to) : null,
    up: { vis, inst: inside.some(p => p.type === 'INSTANCE'), def: inside.some(p => p.type === 'COMPONENT' || p.type === 'COMPONENT_SET'),
      set: near && near.type === 'COMPONENT_SET' ? A.rec(near) : null } };
}
if (REQ.mode === 'outline' || REQ.mode === 'count') {
  const p = chosen.find(x => x.name === REQ.page);
  if (!p) return answer({ error: `ページがありません: ${REQ.page}（いまのページ: ${figma.root.children.map(x => x.name).join('・')}）` });
  await p.loadAsync();
  const { units, sections, nodes } = unitsOf(A, p), unitsHash = h64(units.map(u => u.id).join(' '));
  if (REQ.unitsHash && REQ.unitsHash !== unitsHash) return answer({ error: '数えている途中で、ページの画面の並びが変わりました。start からやり直してください' });
  const plan = await planFrom(A, nodes, REQ.stack, REQ.limit, REQ.budget, id => figma.getNodeByIdAsync(id));
  result = REQ.mode === 'count' ? plan
    : { ...plan, unitsHash, page: { name: p.name, units, sections }, unread: figma.root.children.filter(x => !REQ.pages.includes(x.name)).map(x => x.name) };
} else {
  const units = [];
  for (const p of chosen) if (REQ.load.includes(p.name)) await p.loadAsync();
  for (const piece of REQ.pieces) {
    const u = await openPiece(piece);
    if (!u) return answer({ error: '一覧を読んだあとに消えた単位があります: ' + piece[1] + '（start からやり直してください）' });
    if (u.moved) return answer({ error: '数えたあとに中の層が増えたか減りました。start からやり直してください: ' + piece[1] });
    units.push(u);
    tops.push(u.top);
  }
  result = REQ.mode === 'words' ? auditWords(A, units, REQ.opt, REQ.whole) : await auditUnits(A, units, REQ.opt);
}
/** 高さで決まる分を result から抜き出す */
const measured = {};
if (REQ.mode === 'outline') {
  const LOT = 500, heights = result.page.units.map(u => u.box && u.box.h);
  for (let i = 0; i < heights.length; i += LOT) measured[i] = heights.slice(i, i + LOT);
  result.page.units = result.page.units.map(u => ({ ...u, box: u.box && { x: u.box.x, y: u.box.y, w: u.box.w } }));
}
if (REQ.mode === 'units') for (const k of MEASURED) {
  const m = {};
  for (const kind of ['counts', 'where', 'unseen']) if (k in result[kind]) { m[kind] = result[kind][k]; delete result[kind][k]; }
  if (Object.keys(m).length) measured[k] = m;
}
const marks = {};
for (const [k, v] of Object.entries(measured)) marks[k] = h64(JSON.stringify(v));
// 固まりごとの、画面の高さ。一覧の値と比べて、揺れている画面を名指しするため
const heights = REQ.mode === 'units' ? tops.map(n => { const b = A.rec(n).box; return b && Math.round(b.h * 100) / 100; }) : [];
const whole = JSON.stringify(result), ROOM = 16000, bytes = o => size8(JSON.stringify(o));
/** start から room に収まる所まで */
const cutAt = (start, room) => {
  let end = start, size = 0;
  while (end < whole.length && size < room) {
    const ch = String.fromCodePoint(whole.codePointAt(end));      // 絵文字の途中で切らない
    const c = ch.codePointAt(0);
    size += ch === '"' || ch === '\\' ? 2 : c < 128 ? 1 : c === 0x2028 || c === 0x2029 || c === 0x85 || (c >= 0xd800 && c < 0xe000) ? 6 : size8(ch);
    end += ch.length;
  }
  return end;
};
const base = { hash: h64(whole), size: whole.length, marks, heights };
const pick = keys => Object.fromEntries(keys.filter(k => k in measured).map(k => [k, measured[k]]));
if (REQ.part) return answer({ ...base, data: REQ.part.keys ? '' : whole.slice(REQ.part.from, REQ.part.to), measured: pick(REQ.part.keys || []) });
const now = [], later = [], fixed = bytes([marks, heights]);
let used = fixed, lot = 0;
for (const k of Object.keys(measured)) {
  const n = bytes(measured[k]) + size8(k) + 6;
  if (!later.length && used + n <= ROOM * 0.6) { now.push(k); used += n; continue; }
  if (!later.length || lot + n > ROOM - fixed) { later.push([]); lot = 0; }
  later[later.length - 1].push(k);
  lot += n;
}
const cuts = [0, cutAt(0, ROOM - used)];
while (cuts[cuts.length - 1] < whole.length) cuts.push(cutAt(cuts[cuts.length - 1], ROOM - fixed));
return answer({ ...base, data: whole.slice(0, cuts[1]), measured: pick(now), cuts, later });
