// REST の応答（`GET /v1/files/<key>` か `…/nodes`）を、`exporters/audit_core.js` で点検する（#227・#228）。
//
// `tools/figma_audit.py rest` が呼ぶ部品です。**通信はしません**（ファイルを読むだけ）。
// 使い方: node tools/figma_audit_rest.mjs <条件の JSON> <応答の JSON>…
import { readFileSync } from 'node:fs';

const core = readFileSync(new URL('../exporters/audit_core.js', import.meta.url), 'utf8');
const direct = readFileSync(new URL('../exporters/direct_read.js', import.meta.url), 'utf8');   // h64（書き方をそろえた形のハッシュ）
const { unitsOf, auditUnits, auditWords } = new Function(direct.slice(direct.indexOf('function h64('), direct.indexOf('function size8(')) + core + '\nreturn { unitsOf, auditUnits, auditWords };')();
const opt = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const pages = [], components = {}, sets = {}, styles = {};
let whole = false;
const names = new Set();   // 応答に書いてある、Figma のファイルの名前（鍵は応答に入っていない）
for (const file of process.argv.slice(3)) {
  const d = JSON.parse(readFileSync(file, 'utf8'));
  const parts = d.document ? [d] : Object.values(d.nodes || {}).filter(Boolean);
  if (d.document) whole = true;
  if (typeof d.name === 'string') names.add(d.name);
  for (const p of parts) {
    Object.assign(components, p.components);
    Object.assign(sets, p.componentSets);
    Object.assign(styles, p.styles);
    pages.push(...(p.document.type === 'DOCUMENT' ? p.document.children : [p.document]).filter(x => x.type === 'CANVAS'));
  }
}
const known = new Set();
const mark = n => { if (n.type === 'COMPONENT') known.add(n.id); for (const c of n.children || []) mark(c); };
pages.forEach(mark);

const boxOf = b => b ? { x: b.x, y: b.y, w: b.width, h: b.height } : null;
const idsIn = v => (Array.isArray(v) ? v : v && !v.id && typeof v === 'object' ? Object.values(v) : [v]).filter(x => x && x.id).map(x => x.id);
const first = v => idsIn(v)[0] || null;
const paintsOf = v => (v || []).filter(p => p.visible !== false).map(p => ({ kind: p.type.startsWith('GRADIENT') ? 'GRADIENT' : p.type,
  vars: p.type.startsWith('GRADIENT') ? (p.gradientStops || []).map(s => first(s.boundVariables?.color)) : [first(p.boundVariables?.color)] }));
const CORNERS = ['RECTANGLE_TOP_LEFT_CORNER_RADIUS', 'RECTANGLE_TOP_RIGHT_CORNER_RADIUS', 'RECTANGLE_BOTTOM_RIGHT_CORNER_RADIUS', 'RECTANGLE_BOTTOM_LEFT_CORNER_RADIUS'];
const recs = new Map();
const A = {
  kids: n => n.children || [],
  refs: n => n.componentPropertyReferences,
  word: n => ({ id: n.id, name: n.name, type: n.type, vis: n.visible !== false, chars: n.type === 'TEXT' ? n.characters : null }),
  rec(n) {
    if (recs.has(n)) return recs.get(n);
    const bv = n.boundVariables || {}, st = n.styles || {}, s = n.style || {}, corner = bv.rectangleCornerRadii || {}, sides = bv.individualStrokeWeights || {};
    const r = { id: n.id, name: n.name, type: n.type, vis: n.visible !== false, box: boxOf(n.absoluteBoundingBox), clip: n.clipsContent === true,
      scroll: !['NONE', undefined].includes(n.overflowDirection), abs: n.layoutPositioning === 'ABSOLUTE', fills: paintsOf(n.fills), strokes: paintsOf(n.strokes),
      refs: n.componentPropertyReferences, defs: n.componentPropertyDefinitions, styles: Object.values(st),
      fillStyle: st.fill || st.fills || null, strokeStyle: st.stroke || st.strokes || null };
    r.radius = n.rectangleCornerRadii ? n.rectangleCornerRadii.map((v, i) => [v, first(corner[CORNERS[i]])])
      : [[n.cornerRadius, first(corner[CORNERS[0]]) || first(bv.cornerRadius) || first(bv.topLeftRadius)]];
    r.weight = !r.strokes.length ? [] : n.individualStrokeWeights
      ? ['top', 'right', 'bottom', 'left'].map(k => [n.individualStrokeWeights[k], first(sides[k] || sides[k.toUpperCase()] || sides[`STROKE_${k.toUpperCase()}_WEIGHT`])])
      : [[n.strokeWeight, first(bv.strokeWeight) || first(sides)]];
    const lay = n.layoutMode;
    r.space = !lay || lay === 'NONE' ? [] : ['paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft',
      ...(lay === 'GRID' ? ['gridRowGap', 'gridColumnGap'] : n.primaryAxisAlignItems === 'SPACE_BETWEEN' ? [] : ['itemSpacing'])].map(k => [n[k], first(bv[k])]);
    r.vars = Object.entries(bv).filter(([k]) => !['fills', 'strokes', 'componentProperties'].includes(k)).flatMap(([, v]) => idsIn(v));
    for (const p of [...r.fills, ...r.strokes]) for (const v of p.vars) if (v) r.vars.push(v);
    for (const e of n.effects || []) for (const v of Object.values(e.boundVariables || {})) r.vars.push(...idsIn(v));
    if (n.type === 'TEXT') {
      r.chars = n.characters;
      r.textStyle = st.text ? 'yes' : 'no';
      r.trunc = s.textAutoResize === 'TRUNCATE' || s.textTruncation === 'ENDING';
      r.fixedText = !s.textAutoResize || s.textAutoResize === 'NONE';
      r.ink = r.fixedText ? boxOf(n.absoluteRenderBounds) : null;
    }
    r.raw = String(n.sharedPluginData?.harness?.raw || '').split(',').map(x => x.trim());
    recs.set(n, r);
    return r;
  },
  async main(n) {
    const c = components[n.componentId];
    if (!c) return n.componentId ? { id: n.componentId, set: null, name: n.name, remote: false, onPage: known.has(n.componentId) || (whole ? false : null) } : null;
    const set = sets[c.componentSetId];
    return { id: n.componentId, set: c.componentSetId || null, name: set ? set.name : c.name, key: c.key, remote: !!c.remote,
      onPage: known.has(n.componentId) || (whole ? false : null) };
  },
  // REST は変数の名前を返さない。ライブラリの変数の ID は `VariableID:<40桁>/…` の形
  async variable(id) { return { name: id, remote: /^VariableID:[0-9a-f]{40}\//.test(id) }; },
  async style(id) { return styles[id] || null; },
};
const chosen = opt.pages.length ? pages.filter(p => opt.pages.includes(p.name)) : pages;
const size = n => (n.children || []).reduce((k, c) => k + size(c), 1);
const outline = { pages: chosen.map(p => { const { units, sections, nodes } = unitsOf(A, p); return { name: p.name, units: units.map((u, i) => ({ ...u, nodes: size(nodes[i]) })), sections }; }), unread: pages.filter(p => !chosen.includes(p)).map(p => p.name), whole, files: [...names] };
const list = [];
for (const p of chosen) {
  const open = (nodes, section, vis) => { for (const n of nodes) { if (n.type === 'SECTION') open(n.children || [], n.id, vis && n.visible !== false); else list.push({ node: n, page: p.name, section, vis }); } };
  open(p.children || [], null, true);
}
process.stdout.write(JSON.stringify({ outline, units: await auditUnits(A, list, opt), words: auditWords(A, list, opt, true) }));
