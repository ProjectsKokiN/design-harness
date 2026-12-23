// Figma 側の点検の、数え方の本体（#227・#228・2026-12-24）。
//
// **手で貼って使う物ではありません。**`tools/figma_audit.py` が、use_figma へ渡すスクリプト
// （後ろに `audit_plugin.js` をつなぐ）と、REST の応答を読むとき（`tools/figma_audit_rest.mjs`）の両方で使います。
// 数え方がここ1つなので、どちらで読んでも、誰が回しても、同じ入力なら同じ数になります。
// それまで制作と監査がその場でスクリプトを書き、同じ物を 5,465 件・6,447 件のように別々に数えていました。
//
// ノードの読み方の違いは、渡される A が受け持ちます。
//   A.kids(n)      子の一覧          A.rec(n)       下の欄を持つ記録
//   A.main(n)      主部品 { id, name, key, remote, onPage（true / false / null = 分からない） } か null
//   A.variable(id) { name, remote }   A.style(id)    { name, remote }
//
// 数は4つに分けて持ちます: [直接・見える, 直接・隠れている, 部品の中・見える, 部品の中・隠れている]
// 「部品の中」はインスタンスの中の層です。ここを数えたかどうかが、数の食い違いの元でした。

/** はみ出し・重なりとして数え始める大きさ（px）。これ以下は丸めの差と見なす */
const EPS = 1;
/** 1回の読み取りで、項目ごとに場所を書く上限（数は全部数える） */
const WHERE = 40;
const PLACED = ['FRAME', 'INSTANCE', 'COMPONENT', 'COMPONENT_SET', 'SECTION', 'SLOT'];

/** 点検の単位: 区画の中の子（入れ子の区画は開く）と、ページの直下の子。区画そのものも、場所だけ持つ */
function unitsOf(A, page) {
  const units = [], sections = [];
  const count = n => { let k = 1; for (const c of A.kids(n)) k += count(c); return k; };
  const visit = (nodes, section, vis) => {
    for (const n of nodes) {
      const r = A.rec(n);
      if (r.type === 'SECTION') {
        sections.push({ id: r.id, name: r.name, parent: section, box: r.box, vis: vis && r.vis });
        visit(A.kids(n), r.id, vis && r.vis);
      } else units.push({ id: r.id, name: r.name, type: r.type, section, box: r.box, vis: vis && r.vis, nodes: count(n) });
    }
  };
  visit(A.kids(page), null, true);
  return { units, sections };
}

/** `units` = [{ node, page, section }]。opt = { placeholders: [仮の文字], header: 札の並びの名前 か null } */
async function auditUnits(A, units, opt) {
  const out = { counts: {}, where: {}, unseen: {}, usage: { 部品: {}, 変数: {}, スタイル: {} }, noPage: {}, placeholders: {},
    parts: [], props: [], partialProps: [], used: {}, headers: [] };
  const miss = (what, k = 1) => { out.unseen[what] = (out.unseen[what] || 0) + k; };
  const add = (item, slot, r, unit, note) => {
    (out.counts[item] = out.counts[item] || [0, 0, 0, 0])[slot]++;
    const w = out.where[item] = out.where[item] || [];
    if (slot === 0 && w.length < WHERE) w.push([unit.id, r.id, r.name, note || '']);
  };
  const use = (kind, id, name, remote, slot, page) => {
    const u = out.usage[kind][id] = out.usage[kind][id] || { name, remote: !!remote, n: [0, 0, 0, 0], pages: {} };
    u.n[slot]++;
    u.pages[page] = (u.pages[page] || 0) + 1;
  };
  /** 子が親の枠を超えている量（px）。[横, 縦] */
  const over = (p, c) => [Math.max(p.x - c.x, c.x + c.w - p.x - p.w), Math.max(p.y - c.y, c.y + c.h - p.y - p.h)];

  /** 表示の切り替え（BOOLEAN）が、どの層にも結ばれていないか */
  function checkProps(n, r, page) {
    const variants = r.type === 'COMPONENT_SET' ? A.kids(n).filter(v => A.rec(v).type === 'COMPONENT') : [n];
    const refs = variants.map(v => {
      const seen = new Set();
      const walk = x => { for (const c of A.kids(x)) { for (const k of Object.values(A.rec(c).refs || {})) seen.add(k); walk(c); } };
      walk(v);
      return seen;
    });
    for (const [key, d] of Object.entries(r.defs || {})) {
      if (d.type !== 'BOOLEAN') continue;
      const without = refs.filter(s => !s.has(key)).length, item = { id: r.id, name: r.name, page, prop: key.replace(/#[^#]*$/, '') };
      if (without === variants.length) out.props.push(item);
      else if (without) out.partialProps.push({ ...item, without, variants: variants.length });
    }
  }

  async function visit(n, unit, up) {
    const r = A.rec(n), vis = up.vis && r.vis, slot = (up.inst ? 2 : 0) + (vis ? 0 : 1);
    const def = up.def || r.type === 'COMPONENT' || r.type === 'COMPONENT_SET';
    const kids = A.kids(n);

    // ── 切れ・はみ出し ──
    if (r.box && PLACED.includes(r.type) && kids.length) {
      if (r.scroll) miss('スクロールする枠の中のはみ出し');
      else {
        let x = 0, y = 0;
        for (const c of kids) {
          const k = A.rec(c);
          if (!k.vis || !k.box) continue;
          const [dx, dy] = over(r.box, k.box);
          if (k.abs) { if (dx > EPS || dy > EPS) miss('絶対配置の子のはみ出し'); continue; }
          x = Math.max(x, dx);
          y = Math.max(y, dy);
        }
        const what = r.clip ? '枠が中身を切っている' : '子が枠からはみ出している';
        if (x > EPS) add(what + '（横）', slot, r, unit, Math.round(x) + 'px');
        if (y > EPS) add(what + '（縦）', slot, r, unit, Math.round(y) + 'px');
      }
    }
    if (r.type === 'TEXT') {
      if (r.trunc) miss('省略記号で切る設定の文字（切れているかは数で分からない）');
      else if (r.fixedText && r.box && r.ink) {
        const [dx, dy] = over(r.box, r.ink);
        if (dx > EPS || dy > EPS) add('固定の枠より大きい文字', slot, r, unit, Math.round(Math.max(dx, dy)) + 'px');
      } else if (r.fixedText && vis) miss('描かれる大きさを読めない固定の文字');
      if (r.textStyle === 'no') add('文字スタイルの無い文字', slot, r, unit);
      if (r.textStyle === 'mixed') miss('途中で文字スタイルが変わる文字');
      const chars = (r.chars || '').trim();
      if (vis && !def && opt.placeholders.includes(chars)) {
        const p = out.placeholders[unit.id + '|' + chars] = out.placeholders[unit.id + '|' + chars] || { unit: unit.id, text: chars, n: 0, ids: [] };
        p.n++;
        if (p.ids.length < 5) p.ids.push(r.id);
      }
    }

    // ── 変数・スタイルに結ばれていない値 ──
    const loose = (item, field, note) => {
      if ((r.raw || []).includes(field)) miss('意図した直値の印がある値');
      else add(item, slot, r, unit, note);
    };
    for (const [paints, style, field] of [[r.fills, r.fillStyle, 'fill'], [r.strokes, r.strokeStyle, 'stroke']]) {
      for (const p of style ? [] : paints || []) {
        if (p.kind === 'SOLID' && !p.vars[0]) loose('変数の無い色', field, field === 'fill' ? '塗り' : '線');
        if (p.kind === 'GRADIENT') for (const v of p.vars) if (!v) loose('変数の無いグラデーションの止め色', field);
      }
    }
    for (const [item, field, list] of [['変数の無い角丸', 'radius', r.radius], ['変数の無い余白・すき間', 'padding', r.space], ['変数の無い線の太さ', 'strokeWeight', r.weight]]) {
      for (const [value, v] of list || []) if (value && !v) loose(item, field, String(value));
    }

    // ── 参照と使用箇所 ──
    for (const id of r.vars || []) { const v = await A.variable(id); use('変数', id, v ? v.name : id, v && v.remote, slot, unit.page); }
    for (const id of r.styles || []) { const s = await A.style(id); use('スタイル', id, s ? s.name : id, s && s.remote, slot, unit.page); }
    if (r.type === 'INSTANCE') {
      const m = await A.main(n);
      use('部品', m ? m.set || m.id : '?', m ? m.name : '（主部品を引けない）', m && m.remote, slot, unit.page);
      // 部品は ID で見分ける。名前だけだと、同じ名前の古い版を同じ物と見なす
      if (!up.inst && vis && m) (out.used[unit.id] = out.used[unit.id] || {})[m.set || m.id] = m.name;
      if (m && !m.remote && m.onPage === null) miss('主部品がページにあるか分からないインスタンス');
      else if (!m || (!m.remote && !m.onPage)) {
        const id = m ? m.id : '?';
        const o = out.noPage[id] = out.noPage[id] || { id, name: m ? m.name : '（主部品を引けない）', n: [0, 0, 0, 0], where: [] };
        o.n[slot]++;
        if (o.where.length < 5) o.where.push([unit.id, r.id]);
      }
    }
    if (r.type === 'COMPONENT_SET' || (r.type === 'COMPONENT' && !up.set)) {
      out.parts.push({ id: r.id, name: r.name, page: unit.page });
      checkProps(n, r, unit.page);
    }
    const next = { vis, inst: up.inst || r.type === 'INSTANCE', def, set: r.type === 'COMPONENT_SET' };
    for (const c of kids) await visit(c, unit, next);
  }

  for (const u of units) {
    const r = A.rec(u.node), unit = { id: r.id, page: u.page };
    if (opt.header && r.name === opt.header) {
      const textIn = n => { const k = A.rec(n); if (k.type === 'TEXT') return k.chars; for (const c of A.kids(n)) { const t = textIn(c); if (t) return t; } return null; };
      out.headers.push({ section: u.section, id: r.id, columns: A.kids(u.node).map(c => [textIn(c), A.rec(c).box]).filter(c => c[0] && c[1]).map(([t, b]) => [t.trim(), b.x, b.w]) });
    }
    await visit(u.node, unit, { vis: u.vis !== false, inst: false, def: false, set: false });
  }
  return out;
}

/** 表記をそろえて比べるための形。全角半角・大文字小文字・空白・記号・語の終わりの長音の違いを消す。
 *  **数字の入る物は空白と全角半角だけ**（「3-1」と「31」は別の物） */
function plain(s) {
  const t = s.normalize('NFKC').toLowerCase().replace(/\s+/g, '');
  return /\d/.test(t) ? t : t.replace(/([ァ-ヴ])ー(?![ァ-ヴー])/g, '$1').replace(/[\p{P}\p{S}]/gu, '');
}
/** 自分で名前を付けていない層の名前（Frame 12 など） */
const AUTO_NAME = /^(Frame|Group|Rectangle|Ellipse|Line|Vector|Text|Section|Component|Instance|Polygon|Star|Arrow|Image|Slice|Slot|Union|Subtract|Intersect|Exclude) ?\d+$/;

/** 文字・層の名前・読み上げ名の表記の揃い。**ファイルを分けずに1回で読む**（分けると、またいだ違いが出ない） */
function auditWords(A, pages, opt) {
  const seen = { 文字: new Map(), 層の名前: new Map(), 読み上げ名: new Map() }, out = { groups: {}, counts: {}, where: {}, unseen: {}, sameLabel: [] };
  const put = (kind, raw, page) => {
    const s = raw.trim(), k = plain(s);
    if (!k) return;
    const g = seen[kind].get(k) || seen[kind].set(k, new Map()).get(k), v = g.get(s) || g.set(s, { n: 0, page }).get(s);
    v.n++;
  };
  const visit = (n, page, unit, up) => {
    const r = A.rec(n), vis = up.vis && r.vis;
    if (vis && r.type === 'TEXT' && r.chars) {
      if (r.chars.length <= 60) put('文字', r.chars, page);
      else out.unseen['60字を超える文字'] = (out.unseen['60字を超える文字'] || 0) + 1;
    }
    if (!up.inst) {
      const at = opt.marker ? r.name.indexOf(opt.marker) : -1, name = at < 0 ? r.name : r.name.slice(0, at);
      if (AUTO_NAME.test(name.trim())) {
        out.counts['名前を付けていない層'] = (out.counts['名前を付けていない層'] || 0) + 1;
        const w = out.where['名前を付けていない層'] = out.where['名前を付けていない層'] || [];
        if (w.length < WHERE) w.push([unit, r.id, r.name, '']);
      } else if (r.type !== 'TEXT') put('層の名前', name, page);   // 文字の層の名前は、文字そのものになる
      if (at >= 0) {
        const label = r.name.slice(at + opt.marker.length).trim();
        put('読み上げ名', label, page);
        const k = unit + '|' + label;
        labels.set(k, [...(labels.get(k) || []), r.id]);
      }
    }
    for (const c of A.kids(n)) visit(c, page, unit, { vis, inst: up.inst || r.type === 'INSTANCE' });
  };
  const labels = new Map();
  for (const p of pages) {
    const go = (nodes, vis) => { for (const n of nodes) { const r = A.rec(n); if (r.type === 'SECTION') go(A.kids(n), vis && r.vis); else visit(n, p.name, r.id, { vis, inst: false }); } };
    go(A.kids(p.node), true);
  }
  for (const [k, ids] of labels) if (ids.length > 1) out.sameLabel.push({ unit: k.slice(0, k.indexOf('|')), label: k.slice(k.indexOf('|') + 1), n: ids.length, ids: ids.slice(0, 5) });
  for (const [kind, m] of Object.entries(seen)) {
    out.groups[kind] = [...m.values()].filter(g => g.size > 1).map(g => [...g].map(([s, v]) => [s, v.n, v.page]).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)));
    out.counts[kind + '（種類）'] = m.size;
  }
  return out;
}
