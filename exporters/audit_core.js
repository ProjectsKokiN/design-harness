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
//   A.word(n)      文字と名前だけの軽い記録 { id, name, type, vis, chars }（溜めない）
//
// **ページの全部の層を1回で歩かない**（2026-12-24）。本物の Figma で、17万層を超えるページが Figma のエラーで落ちました
// （10万層までは通る。溜める記録が多いほど早く落ちる）。`planFrom` が層を数えながら、1回で読む固まり（piece）に分けます。
//   { id }            その層と、中の全部          { id, self: true }  その層だけ
//   { id, from, to }  その層の子の from〜to-1 番目（中の全部を含む）
// どう分けても、足し合わせれば1回で読んだのと同じ数になります。
//
// 数は4つに分けて持ちます: [直接・見える, 直接・隠れている, 部品の中・見える, 部品の中・隠れている]
// 「部品の中」はインスタンスの中の層です。ここを数えたかどうかが、数の食い違いの元でした。

/** はみ出し・重なりとして数え始める大きさ（px）。これ以下は丸めの差と見なす */
const EPS = 1;
/** 1回の読み取りで、項目ごとに場所を書く上限（数は全部数える） */
const WHERE = 40;
/** 層の高さで決まる項目。Figma は、同じ層の高さを読むたびに少し違う値で返すことがある（2026-12-25。4480 と 4470 など）ので、
 *  ほかの項目と分けて返す（audit_plugin.js）。**高さや位置から数える項目を足したら、ここにも足す** */
const MEASURED = ['枠が中身を切っている（横）', '枠が中身を切っている（縦）', '子が枠からはみ出している（横）', '子が枠からはみ出している（縦）', '固定の枠より大きい文字',
  '絶対配置の子のはみ出し', '描かれる大きさを読めない固定の文字'];
/** 場所に書く名前の長さ。文字の層の名前は、本文そのもののことがある */
const short = s => { const c = [...s]; return c.length > 80 ? c.slice(0, 80).join('') + '…' : s; };
const PLACED = ['FRAME', 'INSTANCE', 'COMPONENT', 'COMPONENT_SET', 'SECTION', 'SLOT'];

/** 点検の単位: 区画の中の子（入れ子の区画は開く）と、ページの直下の子。区画そのものも、場所だけ持つ。**中の層は歩かない** */
function unitsOf(A, page) {
  const units = [], sections = [], nodes = [];
  const visit = (kids, section, vis) => {
    for (const n of kids) {
      const r = A.rec(n);
      if (r.type === 'SECTION') {
        sections.push({ id: r.id, name: r.name, parent: section, box: r.box, vis: vis && r.vis });
        visit(A.kids(n), r.id, vis && r.vis);
      } else {
        units.push({ id: r.id, name: r.name, type: r.type, section, box: r.box, vis: vis && r.vis });
        nodes.push(n);
      }
    }
  };
  visit(A.kids(page), null, true);
  return { units, sections, nodes };
}
/**
 * 層を数えながら、1つが limit 層以下の固まりに分ける。1回で歩くのは budget 層まで。
 * stack は続きの場所: [[親の ID（一番外は null）, 次に見る子の番号, 単位の番号], …]。
 * 戻り: { pieces: [[単位の番号, ID, 層の数, from, to]], stack }。from が無ければ中の全部、-1 ならその層だけ（to は子の数。読むときに照らす）。stack が空なら読み終わり
 */
async function planFrom(A, units, stack, limit, budget, find) {
  const pieces = [], left = { n: budget };
  stack = stack.map(x => [...x]);
  /** 隣の子と合わせて limit 層以下なら、1つの並びにまとめる */
  const add = (list, last, one) => {
    if (last && last[1] === one[1] && last[4] === one[3] && last[2] + one[2] <= limit) { last[2] += one[2]; last[4] = one[4]; return last; }
    list.push(one);
    return one;
  };
  const split = (n, unit) => {
    // 層の数を数え、limit を超えた所だけを「その層」と「子の並び」に開く
    if (--left.n < 0) return null;
    const kids = A.kids(n), id = n.id;
    if (!kids.length) return { n: 1, id };
    const cut = [[unit, id, 1, -1, kids.length]];
    let sum = 1, run = null;
    for (let i = 0; i < kids.length; i++) {
      const c = split(kids[i], unit);
      if (!c) return null;
      sum += c.n;
      if (c.cut) { run = null; cut.push(...c.cut); } else run = add(cut, run, [unit, id, c.n, i, i + 1]);
    }
    return sum <= limit ? { n: sum, id } : { n: sum, id, cut };
  };
  while (stack.length) {
    const top = stack[stack.length - 1], [parent, i, unit] = top, up = parent === null ? null : await find(parent);
    if (parent !== null && !up) throw new Error('数えている途中で消えた層があります: ' + parent);
    const n = parent === null ? units[i] : A.kids(up)[i], own = parent === null ? i : unit;
    if (!n) { stack.pop(); continue; }
    if (left.n <= 0) break;
    const fresh = left.n === budget, c = split(n, own);
    if (c) {
      if (c.cut) pieces.push(...c.cut);
      else if (parent === null) pieces.push([own, c.id, c.n]);
      else add(pieces, pieces[pieces.length - 1], [own, parent, c.n, i, i + 1]);
      top[1]++;
      continue;
    }
    // 1回で歩ける数より大きい層は、その層だけを出して、続きは子から数える
    if (fresh) { pieces.push([own, n.id, 1, -1, A.kids(n).length]); top[1]++; stack.push([n.id, 0, own]); }
    break;
  }
  return { pieces, stack };
}

/** `units` = [{ node, page, section, vis }]。固まりを読むときは { top, self, kids, up } も持つ（audit_plugin.js の openPiece）。opt = { placeholders: [仮の文字], header: 札の並びの名前 か null } */
async function auditUnits(A, units, opt) {
  const out = { counts: {}, where: {}, unseen: {}, usage: { 部品: {}, 変数: {}, スタイル: {} }, noPage: {}, placeholders: {},
    parts: [], bools: {}, used: {}, headers: [], nodes: 0 };
  const miss = (what, k = 1) => { out.unseen[what] = (out.unseen[what] || 0) + k; };
  const add = (item, slot, r, unit, note) => {
    (out.counts[item] = out.counts[item] || [0, 0, 0, 0])[slot]++;
    const w = out.where[item] = out.where[item] || [];
    if (slot === 0 && w.length < WHERE) w.push([unit.id, r.id, short(r.name), note || '']);
  };
  const use = (kind, id, name, remote, slot, page) => {
    const u = out.usage[kind][id] = out.usage[kind][id] || { name, remote: !!remote, n: [0, 0, 0, 0], pages: {} };
    u.n[slot]++;
    u.pages[page] = (u.pages[page] || 0) + 1;
  };
  /** 子が親の枠を超えている量（px）。[横, 縦] */
  const over = (p, c) => [Math.max(p.x - c.x, c.x + c.w - p.x - p.w), Math.max(p.y - c.y, c.y + c.h - p.y - p.h)];

  /** 表示の切り替え（BOOLEAN）が、どの層にも結ばれていないか。部品（変異の組）ごとの一覧と、変異ごとの数に分けて足す
   *  （組が大きくて分けて読むときも、変異ごとの数を足せば同じになる） */
  const booleans = r => Object.entries(r.defs || {}).filter(([, d]) => d.type === 'BOOLEAN').map(([k]) => k);
  const boolsOf = id => out.bools[id] = out.bools[id] || { id, name: null, page: null, keys: [], variants: 0, without: {} };
  function checkVariant(n, owner) {
    const keys = booleans(owner);
    if (!keys.length) return;
    const seen = new Set(), o = boolsOf(owner.id);
    const walk = x => { for (const c of A.kids(x)) { for (const k of Object.values(A.refs(c) || {})) seen.add(k); walk(c); } };
    walk(n);
    o.variants++;
    for (const k of keys) if (!seen.has(k)) o.without[k] = (o.without[k] || 0) + 1;
  }

  async function visit(n, unit, up) {
    const r = A.rec(n), vis = up.vis && r.vis, slot = (up.inst ? 2 : 0) + (vis ? 0 : 1);
    const def = up.def || r.type === 'COMPONENT' || r.type === 'COMPONENT_SET';
    const kids = A.kids(n);
    out.nodes++;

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
      const keys = booleans(r);
      if (keys.length) Object.assign(boolsOf(r.id), { name: r.name, page: unit.page, keys });
    }
    if (r.type === 'COMPONENT') checkVariant(n, up.set || r);
    if (unit.self) return;
    const next = { vis, inst: up.inst || r.type === 'INSTANCE', def, set: r.type === 'COMPONENT_SET' ? r : null };
    for (const c of kids) await visit(c, unit, next);
  }

  for (const u of units) {
    const r = A.rec(u.top || u.node), unit = { id: r.id, page: u.page, self: u.self }, top = u.up || { vis: u.vis !== false, inst: false, def: false, set: null };
    if (u.kids) { for (const c of u.kids) await visit(c, unit, top); continue; }
    if ((!u.top || u.top === u.node) && opt.header && r.name === opt.header) {
      const textIn = n => { const k = A.rec(n); if (k.type === 'TEXT') return k.chars; for (const c of A.kids(n)) { const t = textIn(c); if (t) return t; } return null; };
      out.headers.push({ section: u.section, id: r.id, columns: A.kids(u.node).map(c => [textIn(c), A.rec(c).box]).filter(c => c[0] && c[1]).map(([t, b]) => [t.trim(), b.x, b.w]) });
    }
    await visit(u.node, unit, top);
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

/**
 * 文字・層の名前・読み上げ名の表記の揃い。`units` は auditUnits と同じ形。
 * **分けて読んでも、またいだ違いが出るように、書き方を1つずつ返して、まとめるのは tools/figma_audit.py**。
 * whole（これで全部を読む）なら、書き方が2つ以上ある物だけを返す（戻りを小さくする）。
 * entries: { 種類: [[書き方, 数, 初めのページ, そろえた形のハッシュ（書き方そのものなら無し）]] }
 */
function auditWords(A, units, opt, whole) {
  const seen = { 文字: new Map(), 層の名前: new Map(), 読み上げ名: new Map() }, labels = new Map();
  const out = { entries: {}, kinds: {}, counts: {}, where: {}, unseen: {}, labels: [], nodes: 0 };
  const put = (kind, raw, page) => {
    const s = raw.trim(), k = plain(s);
    if (!k) return;
    const g = seen[kind].get(k) || seen[kind].set(k, new Map()).get(k), v = g.get(s) || g.set(s, { n: 0, page }).get(s);
    v.n++;
  };
  const visit = (n, page, unit, up) => {
    const r = A.word(n), vis = up.vis && r.vis;
    out.nodes++;
    if (vis && r.type === 'TEXT' && r.chars) {
      if (r.chars.length <= 60) put('文字', r.chars, page);
      else out.unseen['60字を超える文字'] = (out.unseen['60字を超える文字'] || 0) + 1;
    }
    if (!up.inst) {
      const at = opt.marker ? r.name.indexOf(opt.marker) : -1, name = at < 0 ? r.name : r.name.slice(0, at);
      if (AUTO_NAME.test(name.trim())) {
        out.counts['名前を付けていない層'] = (out.counts['名前を付けていない層'] || 0) + 1;
        const w = out.where['名前を付けていない層'] = out.where['名前を付けていない層'] || [];
        if (w.length < WHERE) w.push([unit.id, r.id, short(r.name), '']);
      } else if (r.type !== 'TEXT') put('層の名前', name, page);   // 文字の層の名前は、文字そのものになる
      if (at >= 0) {
        const label = r.name.slice(at + opt.marker.length).trim(), k = unit.id + '|' + label;
        put('読み上げ名', label, page);
        const l = labels.get(k) || labels.set(k, { unit: unit.id, label, n: 0, ids: [] }).get(k);
        l.n++;
        if (l.ids.length < 5) l.ids.push(r.id);
      }
    }
    if (unit.self) return;
    for (const c of A.kids(n)) visit(c, page, unit, { vis, inst: up.inst || r.type === 'INSTANCE' });
  };
  for (const u of units) {
    const unit = { id: A.word(u.top || u.node).id, self: u.self }, up = u.up || { vis: u.vis !== false, inst: false };
    for (const n of u.kids || [u.node]) visit(n, u.page, unit, up);
  }
  out.labels = [...labels.values()].filter(l => !whole || l.n > 1);
  for (const [kind, m] of Object.entries(seen)) {
    out.kinds[kind] = m.size;
    out.entries[kind] = [...m].filter(([, g]) => !whole || g.size > 1)
      .flatMap(([k, g]) => [...g].map(([s, v]) => k === s ? [s, v.n, v.page] : [s, v.n, v.page, h64(k)]));
  }
  return out;
}
