// Figma 側の点検を use_figma（鍵なし）で回すための後ろ半分（#227・#228・2026-12-24）。
//
// **手で貼って使う物ではありません。**`tools/figma_audit.py` が、`direct_read.js` の答え方の部分と
// `audit_core.js` の後ろにこれをつなぎ、`REQ` を頭に付けてスクリプトを作ります。**読むだけで、Figma は変えません。**
//
// REQ.mode: outline（REQ.page の単位の一覧）/ units（REQ.ids の点検）/ words（表記の揃い）
// 戻りが1回に収まらないときは、同じ計算をやり直して REQ.slice 番目だけを返します。ハッシュが違えば、途中で Figma が動いています。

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
if (REQ.mode === 'outline') {
  const p = chosen.find(x => x.name === REQ.page);
  if (!p) return answer({ error: `ページがありません: ${REQ.page}（いまのページ: ${figma.root.children.map(x => x.name).join('・')}）` });
  await p.loadAsync();
  result = { file: figma.root.name, page: { name: p.name, ...unitsOf(A, p) }, unread: figma.root.children.filter(x => !REQ.pages.includes(x.name)).map(x => x.name) };
} else if (REQ.mode === 'words') {
  for (const p of chosen) await p.loadAsync();
  result = auditWords(A, chosen.map(p => ({ name: p.name, node: p })), REQ.opt);
} else {
  const units = [];
  for (const p of chosen) if (REQ.load.includes(p.name)) await p.loadAsync();
  for (const id of REQ.ids) {
    const node = await figma.getNodeByIdAsync(id);
    if (!node) return answer({ error: '一覧を読んだあとに消えた単位があります: ' + id });
    let page = node, section = null, vis = true;
    for (let q = node.parent; q; q = q.parent) { page = q; if (q.type === 'PAGE') break; if (!section && q.type === 'SECTION') section = q.id; if (q.visible === false) vis = false; }
    units.push({ node, page: page.name, section, vis });
  }
  result = await auditUnits(A, units, REQ.opt);
}
const whole = JSON.stringify(result), cuts = [0];
while (cuts[cuts.length - 1] < whole.length) {
  let end = cuts[cuts.length - 1], size = 0;
  while (end < whole.length && size < 16000) {
    const ch = String.fromCodePoint(whole.codePointAt(end));      // 絵文字の途中で切らない
    size += ch === '"' || ch === '\\' ? 2 : ch.charCodeAt(0) < 128 ? 1 : 6;
    end += ch.length;
  }
  cuts.push(end);
}
return answer({ slice: REQ.slice, slices: cuts.length - 1, hash: h64(whole), data: whole.slice(cuts[REQ.slice], cuts[REQ.slice + 1]) });
