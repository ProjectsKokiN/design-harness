// Figma を書き換える前と後の写しを、use_figma で読むための後ろ半分（#229・#231・2026-12-24）。
//
// **手で貼って使う物ではありません。**`tools/figma_guard.py` が、`direct_read.js` の共通の部分（ハッシュと戻しの形）の
// 後ろにこれをつなぎ、`REQ`（依頼の番号・範囲の ID・読む欄の名前）を頭に付けます。**Figma には何も書き込みません。**
//
// `export_frames.js` の行を使わないのは、あちらが、同じ形の兄弟を畳む・部品の中へ降りない・9段より深い子を飛ばす・
// 名前と位置の上書きを落とすためです。書き換えの前後では、そこが変わっていても言えなければなりません。
//
//   index  範囲の全部を読み、件数・束の切れ目・束ごとのハッシュと、範囲の外（同じページ）のまとめのハッシュを返す
//          時間が足りなければ途中で切り上げ、`next`（続きの番号）を返す。続きは `REQ.start` から読む
//   rows   束1つの中身。[ID, 親の番号, 名前, 種類, x, y, 幅, 高さ, 欄の番号]。欄の中身は重なるので pool に1回だけ書く
//
// インスタンスの中の子は1つずつ返さず、**欄ごとのハッシュ**（`inside`）と、上書きの一覧（`overrides`）にします。
try { figma.skipInvisibleInstanceChildren = false; } catch (e) { /* 決められない所では、引けない上書きを「読めない」と数える */ }
/** 比べられる形にする。鍵は名前の順、数は小数4桁、字ごとに違う値（figma.mixed）は 'MIXED' */
function norm(v) {
  if (typeof v === 'symbol') return 'MIXED';
  if (typeof v === 'number') return Math.round(v * 10000) / 10000 || 0;
  if (Array.isArray(v)) return v.map(norm);
  if (v && typeof v === 'object') {
    const o = {};
    for (const k of Object.keys(v).sort()) if (v[k] !== undefined && typeof v[k] !== 'function') o[k] = norm(v[k]);
    return o;
  }
  return v === undefined ? null : v;
}
/** 長い値はハッシュにする。頭の 80 字だけ残す */
function cap(v, max) {
  const t = JSON.stringify(v);
  return size8(t) <= max ? v : { '#': h64(t), size: size8(t), head: t.slice(0, 80) };
}
/** 書かなくてよい値（既定・無い）。**opacity の 0 と visible の false は、書く** */
function plain(k, v) {
  if (k === 'visible') return v === true;
  if (k === 'opacity') return v === 1;
  return v === null || v === '' || v === false || v === 0 || (typeof v === 'object' && !Object.keys(v).length);
}
const inSet = n => n.parent && n.parent.type === 'COMPONENT_SET';
const SEG = ['fontSize', 'fontName', 'fontWeight', 'textDecoration', 'textCase', 'lineHeight', 'letterSpacing', 'fills', 'textStyleId',
  'fillStyleId', 'listOptions', 'listSpacing', 'indentation', 'paragraphIndent', 'paragraphSpacing', 'hyperlink', 'openTypeFeatures', 'boundVariables'];
/** 節点1つの欄 {名前: 値}。**読めなかった欄は `unread` に名前を残す**（黙って落とさない） */
function fieldsOf(n) {
  const o = {}, unread = [];
  let mixed = false;
  for (const k of REQ.fields) {
    if (k === 'componentPropertyDefinitions' && !(n.type === 'COMPONENT_SET' || (n.type === 'COMPONENT' && !inSet(n)))) continue;
    if (k === 'variantProperties' && !(n.type === 'COMPONENT' && inSet(n))) continue;
    let v;
    try { if (!(k in n)) continue; v = norm(n[k]); } catch (e) { unread.push(k); continue; }
    if (v === 'MIXED') mixed = true;
    if (!plain(k, v)) o[k] = v;
  }
  try {
    if (n.type === 'TEXT' && mixed) o.segments = norm(n.getStyledTextSegments(SEG));
    else if (mixed && o.fills === 'MIXED') o.vectorNetwork = norm(n.vectorNetwork);
  } catch (e) { unread.push(n.type === 'TEXT' ? 'segments' : 'vectorNetwork'); }
  if (unread.length) o.unread = unread;
  return o;
}
const box = n => ['x', 'y', 'width', 'height'].map(k => { try { return k in n ? norm(n[k]) : null; } catch (e) { return null; } });
/** インスタンスの中。欄ごとに、全部の子の値をまとめたハッシュ */
function insideOf(n) {
  const by = {}, unread = new Set();
  let count = 0;
  const visit = p => {
    for (const c of p.children || []) {
      count++;
      const at = c.id.split(';').slice(1).join(';') || c.id, f = fieldsOf(c);
      for (const k of f.unread || []) unread.add(k);
      delete f.unread;
      const [x, y, w, h] = box(c);      // 高さと縦の位置（tall）は、読むたびに揺れることがあるので分ける
      for (const [k, v] of [['node', [c.name, c.type]], ['box', [x, w]], ['tall', [y, h]], ...Object.entries(f)]) (by[k] = by[k] || []).push(at + JSON.stringify(v));
      visit(c);
    }
  };
  visit(n);
  const out = {};
  for (const k of Object.keys(by).sort()) out[k] = h64(by[k].join('\n')).slice(0, 12);
  return { count, hash: out, unread: [...unread] };
}
/** 上書き1つが、元の部品と同じ値か。比べられなければ null */
async function sameAsMain(n, main, node, k) {
  try {
    if (!main) return null;
    if (node.id === n.id && k === 'componentProperties') {
      const defs = (inSet(main) ? main.parent : main).componentPropertyDefinitions;
      return Object.entries(n.componentProperties).every(([p, v]) => v.type === 'VARIANT' || (defs[p] && JSON.stringify(norm(v.value)) === JSON.stringify(norm(defs[p].defaultValue))));
    }
    const rest = node.id.split(';').slice(1);
    const src = node.id === n.id ? main : await figma.getNodeByIdAsync((rest.length > 1 ? 'I' : '') + rest.join(';'));
    if (!src || !(k in src) || !(k in node)) return null;
    return JSON.stringify(norm(src[k])) === JSON.stringify(norm(node[k]));
  } catch (e) { return null; }
}
/** インスタンスの上書き。marks＝印の数（Figma の overriddenFields の数）、differ＝元の部品と値が違う数、unknown＝比べられない数 */
async function overridesOf(n, main) {
  const list = [], t = { marks: 0, differ: 0, unknown: 0 };
  for (const o of n.overrides || []) {
    const node = await figma.getNodeByIdAsync(o.id);
    for (const k of [...o.overriddenFields].sort()) {
      t.marks++;
      const same = node ? await sameAsMain(n, main, node, k) : null;
      if (same === null) t.unknown++; else if (!same) t.differ++;
      let v = null;
      try { v = node && k in node ? cap(norm(node[k]), 200) : null; } catch (e) { v = null; }
      list.push([o.id === n.id ? '' : o.id.split(';').slice(1).join(';'), node ? node.name : '?', k, same, v]);
    }
  }
  list.sort((a, b) => { const x = a[0] + ' ' + a[2], y = b[0] + ' ' + b[2]; return x < y ? -1 : x > y ? 1 : 0; });
  return { ...t, list };
}
async function record(n, up) {
  const f = fieldsOf(n);
  if (n.type === 'INSTANCE') {
    let m = null;
    try { m = await n.getMainComponentAsync(); } catch (e) { (f.unread = f.unread || []).push('mainComponent'); }
    f.mainComponent = m ? { id: m.id, name: (inSet(m) ? m.parent.name + '/' : '') + m.name, key: m.key, remote: !!m.remote } : null;
    try {
      f.overrides = await overridesOf(n, m);
      const inside = insideOf(n);
      f.inside = inside.hash;
      f.insideCount = inside.count;
      if (inside.unread.length) f.insideUnread = inside.unread;
    } catch (e) { (f.unread = f.unread || []).push('inside'); }
  }
  if (up) f.up = up;
  for (const k of Object.keys(f)) if (!['overrides', 'inside'].includes(k)) f[k] = cap(f[k], k === 'characters' ? 3000 : k === 'vectorPaths' ? 60 : 900);
  // 1つで1回の戻りを超えないように、大きい欄から順にハッシュにする
  while (size8(JSON.stringify(f)) > 9000) {
    const big = Object.keys(f).sort((a, b) => size8(JSON.stringify(f[b])) - size8(JSON.stringify(f[a])))[0];
    if (big === 'overrides' && Array.isArray(f.overrides.list)) {
      // 高さの上書きは分けて残す。まとめてハッシュにすると、高さの揺れと、ほかの上書きの変更を分けられない
      const { list } = f.overrides;
      f.overrides = { ...f.overrides, list: cap(list.filter(x => !TALL.includes(x[2])), 60), tall: cap(list.filter(x => TALL.includes(x[2])), 900) };
    } else f[big] = cap(f[big], 60);
  }
  return f;
}
/** 範囲の外側の枠。隠された・透けたことも、守る物が見えなくなる変化なので残す */
function upOf(n) {
  const out = [];
  for (let p = n.parent; p && p.type !== 'DOCUMENT'; p = p.parent) out.push([p.id, p.visible !== false, p.opacity === undefined ? 1 : norm(p.opacity)]);
  return out;
}
const wanted = new Set(REQ.ids), order = [], seen = new Map(), missing = [], tops = [];
for (const id of REQ.ids) {
  const n = await figma.getNodeByIdAsync(id);
  if (!n || n.removed) { missing.push(id); continue; }
  let nested = false, page = n;
  for (let p = n.parent; p; p = p.parent) { if (wanted.has(p.id)) nested = true; if (p.type === 'PAGE') page = p; }
  if (page.loadAsync) await page.loadAsync();      // 範囲のあるページだけを読み込む
  tops.push([nested, n]);
}
const enter = (n, parent) => {
  if (seen.has(n.id)) return;
  const at = order.length;
  seen.set(n.id, at);
  order.push([n, parent]);
  if (n.type !== 'INSTANCE') for (const c of n.children || []) enter(c, at);
};
for (const [nested, n] of tops) if (!nested) enter(n, -1);
for (const [, n] of tops) enter(n, -1);      // インスタンスの中を名指しした物は、ここで入る
/** 高さと縦の位置（インスタンスの中の分も）を外したハッシュ。**本物の Figma は、同じ画面の高さを読むたびに少し違う値で返すことがある**
 *  （2026-12-25）ので、高さだけの違いを、ほかの変更と分けるために使う。tools/figma_guard.py の loose_hash と同じ形にする */
const TALL = ['height', 'y'];
function looseOf(pool, items) {
  return h64(JSON.stringify(items.map(x => {
    const f = { ...pool[x[8]] };
    if (f.inside && 'tall' in f.inside) { f.inside = { ...f.inside }; delete f.inside.tall; }
    if (f.overrides && 'marks' in f.overrides) {      // 部品が上書きした高さ。元の部品と違う数（differ）も、高さで変わる
      const o = f.overrides = { ...f.overrides };
      delete o.tall;
      delete o.differ;
      if (Array.isArray(o.list)) o.list = o.list.map(x => TALL.includes(x[2]) ? x.slice(0, 3) : x);
    }
    return [x[0], x[1], x[2], x[3], x[4], x[6], f];
  })));
}
/** 1本にかけてよい時間（REQ.ms）を過ぎたか。**Figma は長い1本を途中で止める**ので、その前に切り上げて、残りを次の1本で読む（#254） */
const began = Date.now(), late = () => Boolean(REQ.ms) && Date.now() - began > REQ.ms;
async function pack(start, end) {
  const pool = [], at = new Map(), items = [];
  let used = 0, i = start;
  for (; i < end; i++) {
    if (REQ.mode === 'index' && items.length && late()) break;      // ここまでを1つの束にして、残りは次の1本に任せる
    const [n, parent] = order[i], f = JSON.stringify(norm(await record(n, wanted.has(n.id) ? upOf(n) : null)));
    const row = [n.id, parent, n.name, n.type, ...box(n)];
    const cost = size8(JSON.stringify(row)) + 8 + (at.has(f) ? 0 : size8(f) + 1);
    if (REQ.mode === 'index' && items.length && used + cost > REQ.bytes) break;
    used += cost;
    if (!at.has(f)) { at.set(f, pool.length); pool.push(JSON.parse(f)); }
    items.push([...row, at.get(f)]);
  }
  return { pool, items, next: i, hash: h64(JSON.stringify([pool, items])), loose: looseOf(pool, items) };
}
if (REQ.mode === 'rows') {
  const c = await pack(REQ.start, Math.min(REQ.end, order.length));
  return answer({ total: order.length, start: REQ.start, pool: c.pool, items: c.items });
}
const chunks = [];
let next = REQ.start || 0;
for (let i = next; i < order.length && !(chunks.length && late());) {
  const c = await pack(i, order.length);
  chunks.push([i, c.next, c.hash, c.loose]);
  i = next = c.next;
}
// 範囲を読み終えたときに時間が残っていなければ、範囲の外は次の1本で読む
const rest = next < order.length || (REQ.outside && chunks.length > 0 && late());
if (rest) return answer({ total: order.length, missing, chunks, outside: [], next });
// 範囲の外。同じページの、ほかの節点の骨組みと位置だけ（どれが変わったかは言えない）
const outside = [];
if (REQ.outside) {
  const pages = new Set();
  for (const [, n] of tops) { let p = n; while (p && p.type !== 'PAGE') p = p.parent; if (p) pages.add(p.id); }
  for (const p of figma.root.children) {
    if (!pages.has(p.id)) continue;      // 節点は === で比べられるとは限らない
    const rows = [], loose = [];
    const visit = q => { for (const c of q.children || []) if (!seen.has(c.id)) { const at = box(c), seen = c.visible !== false; rows.push(JSON.stringify([c.id, c.name, c.type, at, seen])); loose.push(JSON.stringify([c.id, c.name, c.type, at[0], at[2], seen])); if (c.type !== 'INSTANCE') visit(c); } };
    visit(p);
    outside.push([p.id, p.name, rows.length, h64(rows.join('\n')), h64(loose.join('\n'))]);
  }
}
return answer({ total: order.length, missing, chunks, outside });
