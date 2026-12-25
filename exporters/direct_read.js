// 鍵（FIGMA_TOKEN）を使わずに、いまの Figma を読むための後ろ半分（#205・2026-12-23）。
//
// **手で貼って使う物ではありません。**`tools/figma_direct.py` が、`export_frames.js` の行を作る部分の
// 後ろにこれをつなぎ、`REQ`（依頼の番号・読む物）を頭に付けて、use_figma へ渡すスクリプトを作ります。
// 行は `export_frames.js` の `walk` が作るので、保存してある書き出しと同じ形です（器は変えていません）。
//
// 返す物はどの種類も JSON 1つです。`nonce` と `seq` は、どの依頼の何番の読み取りかを表します。
//   inventory  許可したページの画面・部品の一覧と、名指しした ID の今の置き場所
//   digest     画面（変異）ごとの、行と ID の一覧のハッシュ
//   manifest   画面ごとの、行のハッシュと大きさ（変わった画面を取り直すとき）
//   rows       行の本体と「読めなかったもの」の本体
/** 64bit のハッシュ。`h()` は文字の下位バイトしか見ないので、日本語の違いを見落としうる */
function h64(s) {
  let a = 0x811c9dc5, b = 0xdab5307e;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    for (const x of [c & 255, c >> 8]) {
      a = Math.imul(a ^ x, 0x01000193) >>> 0;
      b = Math.imul(b ^ x, 0x85ebca6b) >>> 0;
    }
  }
  return a.toString(16).padStart(8, '0') + b.toString(16).padStart(8, '0');
}
function size8(s) {
  let n = 0;
  for (const ch of s) { const c = ch.codePointAt(0); n += c < 128 ? 1 : c < 2048 ? 2 : c < 65536 ? 3 : 4; }
  return n;
}
/** 途中で切れる区切り文字を JSON の書き方で逃がし、大きすぎる戻りは切れる前に止める */
function answer(o) {
  const t = JSON.stringify({ nonce: REQ.nonce, seq: REQ.seq, mode: REQ.mode, file: figma.root.name, ...o });
  let out = '';
  for (const ch of t) {
    const c = ch.charCodeAt(0);
    out += (c === 0x2028 || c === 0x2029 || c === 0x85) ? String.fromCharCode(92) + 'u' + c.toString(16).padStart(4, '0') : ch;
  }
  if (size8(out) > 18000) return JSON.stringify({ nonce: REQ.nonce, seq: REQ.seq, mode: REQ.mode, error: '戻りが大きすぎます' });
  return out;
}
/** 節点の置き場所: [ページ, 区画（外側から）, 途中に区画とページ以外の親があるか] */
function placeOf(n) {
  const sections = [];
  let p = n.parent, inner = false;
  while (p && p.type !== 'PAGE') {
    if (p.type === 'SECTION') sections.unshift(p.name); else inner = true;
    p = p.parent;
  }
  return [p ? p.name : null, sections, inner];
}
const shown = n => { for (let p = n; p && p.type !== 'PAGE'; p = p.parent) if (p.visible === false) return false; return true; };
const unitName = n => (n.type === 'COMPONENT' && n.parent && n.parent.type === 'COMPONENT_SET') ? n.parent.name + '/' + n.name : n.name;
const sectionOf = n => n.parent && n.parent.type === 'SECTION' && n.type === 'FRAME' ? n.parent.name : '';
for (const p of figma.root.children) if (REQ.pages.includes(p.name)) await p.loadAsync();
if (REQ.mode === 'inventory') {
  const list = [];
  for (const p of figma.root.children) {
    list.push(['page', p.id, p.name]);
    if (!REQ.pages.includes(p.name)) continue;
    const visit = children => {
      for (const c of children || []) {
        if (c.type === 'FRAME') list.push(['frame', c.id, c.name, ...placeOf(c).slice(0, 2), shown(c)]);
        else if (c.type === 'SECTION') visit(c.children);
      }
    };
    visit(p.children);
    if (REQ.components) {
      for (const n of p.findAllWithCriteria({ types: ['COMPONENT'] })) {
        const set = n.parent && n.parent.type === 'COMPONENT_SET' ? n.parent.name : null;
        // 5つ目は部品そのものの ID（同じ名前の部品を分けるため。#239）
        list.push(['component', n.id, set || n.name, set ? n.name : null, set ? n.parent.id : n.id]);
      }
    }
  }
  if (REQ.styles) {
    for (const [kind, all] of [['text', await figma.getLocalTextStylesAsync()], ['paint', await figma.getLocalPaintStylesAsync()],
      ['effect', await figma.getLocalEffectStylesAsync()]]) for (const s of all) list.push(['style', kind, s.name, h64((s.description || '').trim())]);
  }
  for (const id of REQ.lookup) {
    const n = await figma.getNodeByIdAsync(id);
    list.push(n && !n.removed ? ['at', id, n.name, ...placeOf(n), shown(n), n.type] : ['at', id, null]);
  }
  const items = [];
  let used = 0, i = REQ.start;
  for (; i < list.length; i++) {
    used += size8(JSON.stringify(list[i])) + 1;
    if (used > 16500) break;
    items.push(list[i]);
  }
  return answer({ total: list.length, start: REQ.start, next: i, listHash: h64(JSON.stringify(list)), items });
}
const units = {};
for (const id of REQ.ids) {
  const n = await figma.getNodeByIdAsync(id);
  if (!n || n.removed) { units[id] = null; continue; }
  const rows = [], ids = [], from = NOT_READ.length;
  await walk(n, 0, rows, ids);
  units[id] = { name: unitName(n), section: sectionOf(n), rows, ids, unread: NOT_READ.slice(from) };
}
const LF = String.fromCharCode(10);
/** 行から、高さと縦の位置を外した形。**本物の Figma は、同じ画面の高さを読むたびに少し違う値で返すことがある**（2026-12-25）ので、
 *  高さだけの違いを、ほかの変更と分けて言うために使う。合格の判定には使わない。tools/figma_direct.py の loosen と同じ形にする */
const loosen = r => r.replace(/^([0-9]+\|[\s\S]*?\|[A-Z_]+\|[-0-9.a-z]+\|)[-0-9.a-z]+\|([-0-9.a-z]+)\|[-0-9.a-z]+(?=\||$)/, '$1~|$2|~')
  .replace(/\|override=([0-9.]+)x[0-9.]+->([0-9.]+)x[0-9.]+(?=\||$)/, (m, a, b) => a === b ? '' : '|override=' + a + '->' + b)
  .replace(/\|at=([-0-9., ]+)(?=\||$)/, (m, at) => '|at=' + at.replace(/,[-0-9.]+/g, ',~'))
  .replace(/\|ov=[^|]*/g, m => m.replace(/"height":-?[0-9.]+/g, '"height":~'));      // 部品が上書きした高さ（文字の中の " は \" になるので当たらない）
const looseOf = u => h64([u.section, u.name, ...u.rows.map(loosen)].join(LF));
// 結んであるのに、変数の一覧に出ない変数（#239）。戻りを大きくしないよう、digest では名前だけを10件まで
const ghosts = await unlistedVars();
if (REQ.mode === 'digest') {
  return answer({ units: Object.entries(units).map(([id, u]) => u ? [id, u.rows.length, h64([u.section, u.name, ...u.rows].join(LF)), h64(JSON.stringify(u.ids)), u.unread.length, looseOf(u)] : [id, null]),
    ghosts: ghosts && { total: ghosts.length, first: ghosts.slice(0, 10).map(({ values, ...v }) => v) } });
}
const frames = {};
for (const [id, u] of Object.entries(units)) {
  if (!u) { frames[id] = null; continue; }
  const frameHash = h(JSON.stringify([u.section, u.name, u.rows]));
  if (REQ.mode === 'manifest') {
    frames[id] = { name: u.name, section: u.section, total: u.rows.length, hashes: u.rows.map(r => h(r)), frameHash, loose: looseOf(u),
      idsHash: h(JSON.stringify(u.ids)), bytes: u.rows.map((r, k) => size8(JSON.stringify([r, u.ids[k]]))),
      unread: u.unread.map(x => size8(JSON.stringify(x))), unreadHash: h(JSON.stringify(u.unread)) };
  } else {
    const want = REQ.want[id], rows = {}, ids = {};
    for (const k of want.rows) { rows[k] = u.rows[k]; ids[k] = u.ids[k]; }
    frames[id] = { frameHash, loose: looseOf(u), rows, ids, unreadStart: want.unread[0], unread: u.unread.slice(want.unread[0], want.unread[1]), unreadHash: h(JSON.stringify(u.unread)) };
  }
}
return answer({ frames, ...(REQ.mode === 'manifest' ? { ghosts } : {}) });
