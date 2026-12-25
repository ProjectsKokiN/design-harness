// 組み立てた画面の枠の位置と大きさを、承認された参照と数値で照らす（#207・#234）。
//
//   node web_layout_check.mjs [--jobs N] design/web-layout.json
//   node web_layout_check.mjs --capture <画面の名前> --out <ファイル> design/web-layout.json
//
// - #207: 1つの画面を、部位（parts）に分けて別々の参照で照らす。部位ごとに、参照（Figma の書き出し・承認した時点の
//   実測）・画面の ID・座標の原点を書く。承認した時点の実測は、ファイルのハッシュと、承認した日・言葉で固定する。
//   **照らしていない枠・原点の位置・部品の中・承認した実測で照らした部位は、結果に名前で出す**
// - #234: Figma の書き出しにある画面の全部を、設定と突き合わせる。**載っていない画面があれば不合格**（状態と幅の違いも、
//   Figma では別の画面なので同じ）。照らさない画面は、理由つきで exclude に書く。中身で高さが決まる枠（HUG）の高さも照らす
//
// 判定は枠の数値だけで行う。**画像の見比べで合否を決めない。**
// 終了コード: 0 合格・1 確かめて違反・2 確かめられなかった（設定や参照が足りない・ブラウザが無い）。
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { exitCode, LINUX, named, OnTop, pickBrowsers, read, runPlan, touched, visit } from './web_run.mjs';

const DIMS = ['x', 'y', 'w', 'h'];
const JA = {x: '横の位置', y: '縦の位置', w: '幅', h: '高さ'};
const TOLERANCE = 2;
const STEPS = ['click', 'fill', 'press', 'hover', 'waitFor'];
const filled = v => typeof v === 'string' && v.trim() !== '';
const isDay = v => /^\d{4}-\d{2}-\d{2}$/.test(v ?? '') && !Number.isNaN(Date.parse(v)) && new Date(v).toISOString().startsWith(v) && Date.parse(v) <= Date.now() + 864e5;
const isMap = v => v !== null && typeof v === 'object' && !Array.isArray(v);

// ── 参照を読む ──
// 書き出しの行（深さ|名前|型|幅|高さ|x|y|k=v…）から、画面の左上を原点にした枠を作る。
// x・y は親の中での位置。グループは自分の座標を持たない（子の位置は、グループの外の枠から数える）
export function boxesOf(frame) {
  const {rows, ids} = frame;
  if (!Array.isArray(rows) || !rows.length) throw new Error('行がありません');
  if (!Array.isArray(ids) || ids.length !== rows.length) throw new Error('ノードの ID の一覧（ids）が、行と同じ数ありません。書き出しを取り直してください');
  const out = new Map(), stack = [];
  rows.forEach((row, i) => {
    const f = row.split('|'), depth = Number(f[0]), [w, h, x, y] = f.slice(3, 7).map(v => v === '' || v === '-' ? null : Number(v));
    const keys = Object.fromEntries(f.slice(7).map(s => [s.slice(0, s.indexOf('=')), s.slice(s.indexOf('=') + 1)]));
    stack.length = depth;
    const up = depth ? stack[depth - 1] : null;
    const base = {name: f[1], type: f[2], w, h, hidden: keys.vis === '0' || Boolean(up?.hidden)};
    const put = (id, px, py) => {
      const box = {...base, x: depth ? up.ox + px : 0, y: depth ? up.oy + py : 0};
      if (!base.hidden && DIMS.some(d => !Number.isFinite(box[d]))) throw new Error(`${id}（${f[1]}）の位置か大きさを読めません`);
      out.set(id, box);
      return box;
    };
    if (Array.isArray(ids[i])) {                    // 同じ形の兄弟を畳んだ行。位置は at= に並ぶ
      const at = (keys.at ?? '').split(' ').filter(Boolean).map(p => p.split(',').map(Number));
      if (at.length !== ids[i].length) throw new Error(`畳んだ行（${f[1]}）の位置の数が、ID の数と合いません`);
      // 畳む条件に高さは入っていないので、2つ目からの高さは分からない
      ids[i].forEach((id, k) => { put(id, ...at[k]).noHeight = k > 0; });
      stack[depth] = {ox: 0, oy: 0, hidden: base.hidden};
    } else {
      const box = put(ids[i], x, y), own = ['GROUP', 'BOOLEAN_OPERATION'].includes(f[2]);
      stack[depth] = {ox: own && depth ? up.ox : box.x, oy: own && depth ? up.oy : box.y, hidden: base.hidden};
    }
  });
  return out;
}

async function loadReference(name, ref, base) {
  const where = `参照「${name}」`;
  if (!isMap(ref) || !['figma', 'approved'].includes(ref.kind)) throw new Error(`${where}の kind は figma か approved で書きます`);
  if (!filled(ref.file)) throw new Error(`${where}に file がありません`);
  if (ref.kind === 'approved' && !/^[0-9a-f]{64}$/.test(ref.sha256 ?? '')) throw new Error(`${where}は、承認した時点のファイルのハッシュ（sha256・64桁）が要ります`);
  if (ref.kind === 'approved' && !filled(ref.why)) throw new Error(`${where}に、Figma ではなくこれを正とする理由（why）がありません`);
  if (ref.kind === 'approved' && (!isDay(ref.approvedAt) || !filled(ref.approvedWords))) throw new Error(`${where}に、承認した日（approvedAt・YYYY-MM-DD）と、承認した本人の言葉（approvedWords・原文）が要ります`);
  let raw;
  try { raw = await readFile(resolve(base, ref.file)); } catch (e) { throw new Error(`${where}を読めません: ${ref.file}（${e.code}）`); }
  const sha = createHash('sha256').update(raw).digest('hex');
  if (ref.sha256 !== undefined && ref.sha256 !== sha) throw new Error(`${where}の中身が、宣言したハッシュと違います（${ref.file}: ${sha}）。承認し直してから、ハッシュを書き換えてください`);
  let data;
  try { data = JSON.parse(raw.toString('utf8')); } catch { throw new Error(`${where}が JSON として読めません: ${ref.file}`); }
  if (ref.kind === 'figma') {
    if (!isMap(data.frames) || !Object.keys(data.frames).length) throw new Error(`${where}に画面（frames）がありません: ${ref.file}`);
    return {...ref, name, frames: data.frames};
  }
  if (!filled(data.state) || !isMap(data.viewport) || !isMap(data.boxes) || !Object.keys(data.boxes).length
      || Object.values(data.boxes).some(b => !isMap(b) || DIMS.some(d => !Number.isFinite(b[d]))))
    throw new Error(`${where}の形が違います（--capture で作ったファイルを指定してください）: ${ref.file}`);
  return {...ref, name, data};
}

// ── 設定を確かめる ──
function validate(config) {
  if (!isMap(config.references) || !Object.keys(config.references).length) throw new Error('references（参照）がありません');
  if (!Array.isArray(config.screens) || !config.screens.length) throw new Error('screens がありません（対象0件）');
  if (config.tolerance !== undefined && !(Number.isFinite(config.tolerance) && config.tolerance >= 0)) throw new Error('tolerance は 0 以上の数で書きます');
  if (config.tolerance > TOLERANCE && !filled(config.toleranceWhy)) throw new Error(`tolerance を ${TOLERANCE}px より広げるときは、理由（toleranceWhy）が要ります`);
  const seen = new Set();
  for (const s of config.screens) {
    if (!isMap(s) || !filled(s.name) || !filled(s.url)) throw new Error(`screens には name と url が要ります: ${JSON.stringify(s)}`);
    if (seen.has(s.name)) throw new Error(`screens の name が重なっています: ${s.name}`);
    seen.add(s.name);
    const at = `画面「${s.name}」`;
    if (!isMap(s.viewport) || !(s.viewport.width > 0) || !(s.viewport.height > 0)) throw new Error(`${at}に viewport（width・height）がありません`);
    for (const st of s.steps ?? []) if (!isMap(st) || STEPS.filter(k => filled(st[k])).length !== 1) throw new Error(`${at}の steps が読めません: ${JSON.stringify(st)}`);
    if (!Array.isArray(s.parts) || !s.parts.length) throw new Error(`${at}に parts（照らす部位）がありません`);
    for (const p of s.parts) {
      if (!isMap(p) || !filled(p.name)) throw new Error(`${at}の部位に name がありません`);
      const here = `${at}の部位「${p.name}」`, ref = config.references[p.reference];
      if (!ref) throw new Error(`${here}の reference が references にありません: ${p.reference}`);
      if (ref.kind === 'figma' && !filled(p.frame)) throw new Error(`${here}に frame（Figma の画面の ID）がありません`);
      if (ref.kind === 'approved' && !filled(p.state)) throw new Error(`${here}に state（承認した時点の画面の名前）がありません`);
      if (!isMap(p.nodes) || !Object.keys(p.nodes).length || !Object.values(p.nodes).every(filled)) throw new Error(`${here}に nodes（参照の ID → 画面の selector）がありません`);
      if (p.origin === undefined) throw new Error(`${here}に origin がありません（"page" か、原点にする枠の ID）`);
      if (p.origin !== 'page' && !p.nodes[p.origin]) throw new Error(`${here}の origin が nodes にありません: ${p.origin}`);
      if (p.noFrame !== undefined && !filled(p.noFrame)) throw new Error(`${here}の noFrame には、外枠が無い理由を書きます`);
      if (p.noFrame && p.origin === 'page') throw new Error(`${here}は外枠が無いので、origin に原点にする枠の ID を書きます`);
      for (const k of p.skip ?? []) {
        if (!isMap(k) || !p.nodes[k.node] || !Array.isArray(k.dims) || !k.dims.length || k.dims.some(d => !DIMS.includes(d)) || !filled(k.why))
          throw new Error(`${here}の skip には、node（nodes にある ID）・dims（x・y・w・h）・why（理由）が要ります: ${JSON.stringify(k)}`);
      }
    }
  }
  for (const e of config.exclude ?? []) {
    if (!isMap(e) || filled(e.frame) === filled(e.section) || !filled(e.why)) throw new Error(`exclude には、frame（画面の ID）か section（区画の名前）のどちらか1つと、why（理由）が要ります: ${JSON.stringify(e)}`);
  }
  for (const l of config.lists ?? []) {
    if (!isMap(l) || !filled(l.name) || !filled(l.file) || !filled(l.key)) throw new Error(`lists には name・file・key が要ります: ${JSON.stringify(l)}`);
    for (const x of l.except ?? []) if (!isMap(x) || !filled(x.url) || !filled(x.why)) throw new Error(`lists の except には url と why が要ります: ${JSON.stringify(x)}`);
  }
}

// 機体やポートで変わる頭を落として、画面の URL を比べる
const pathOf = url => { try { const u = new URL(url, 'http://localhost'); return u.pathname + u.search + u.hash; } catch { return url; } };

// Figma の画面の全部と、ほかの検査の対象の一覧を、設定と突き合わせる（ブラウザは要らない）
async function coverage(config, refs, base) {
  const rows = [], notes = [];
  const fail = (check, target, detail) => rows.push({status: 'failed', check, target, detail});
  const used = new Set(config.screens.flatMap(s => s.parts.map(p => `${p.reference}\n${p.frame}`)));
  const hit = new Set();
  let total = 0, excluded = 0;
  for (const ref of Object.values(refs)) {
    if (ref.kind !== 'figma') continue;
    for (const [id, f] of Object.entries(ref.frames)) {
      total++;
      const rules = (config.exclude ?? []).filter(e => e.frame === id || (e.section !== undefined && e.section === f.section));
      rules.forEach(e => hit.add(e));
      const named = `${f.section ? `${f.section} / ` : ''}${f.name}（${id}）`;
      if (used.has(`${ref.name}\n${id}`)) {
        if (rules.some(e => e.frame === id)) fail('coverage', named, '照らしているのに、exclude にも書かれています');
      } else if (rules.length) { excluded++; notes.push(`照らさない画面: ${named} — ${rules[0].why}`); }
      else fail('coverage', named, `Figma の書き出し（${ref.name}）にありますが、設定に載っていません`);
    }
  }
  for (const e of config.exclude ?? []) if (!hit.has(e)) fail('coverage', e.frame ?? e.section, 'exclude に書かれていますが、書き出しにありません（宣言が古い）');
  for (const l of config.lists ?? []) {
    let list;
    try {
      list = JSON.parse(await readFile(resolve(base, l.file), 'utf8'));
      for (const k of (l.at ?? '').split('.').filter(Boolean)) list = list[k];
      if (!Array.isArray(list)) throw new Error(`${l.at || '一番上'} が配列ではありません`);
    } catch (e) { throw new Error(`対象の一覧「${l.name}」を読めません: ${l.file}（${e.message}）`); }
    const have = new Set(list.map(x => pathOf(isMap(x) ? x[l.key] : x)));
    for (const url of new Set(config.screens.map(s => pathOf(s.url)))) {
      const x = (l.except ?? []).find(e => pathOf(e.url) === url);
      if (have.has(url)) continue;
      if (x) notes.push(`「${l.name}」の対象にしない画面: ${url} — ${x.why}`);
      else fail('coverage', url, `「${l.name}」の対象の一覧（${l.file}）に載っていません`);
    }
  }
  return {rows, notes, frames: {total, excluded}};
}

// ── 画面を測る ──
// ページの中で、selector ごとの見えている枠を測る。位置はページの左上から
function measureBoxes(nodes) {
  const shown = el => {
    if (!el.getClientRects().length || getComputedStyle(el).visibility === 'hidden') return false;
    let o = 1;
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) o *= parseFloat(getComputedStyle(n).opacity);
    return o >= 0.05;
  };
  return Object.fromEntries(Object.entries(nodes).map(([id, sel]) => {
    const all = [...document.querySelectorAll(sel)], seen = all.filter(shown);
    if (seen.length !== 1) return [id, {found: all.length, shown: seen.length}];
    const r = seen[0].getBoundingClientRect();
    return [id, {box: {x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height}}];
  }));
}

async function open(browser, s) {
  const context = await browser.newContext({viewport: s.viewport, reducedMotion: 'reduce'});
  const page = await context.newPage();
  if (isMap(s.storage)) await page.addInitScript(items => {
    for (const [k, v] of Object.entries(items)) if (localStorage.getItem(k) === null) localStorage.setItem(k, typeof v === 'string' ? v : JSON.stringify(v));
  }, s.storage);
  return {context, page};
}

async function arrive(page, s) {
  const response = await visit(page, s.url);
  const code = response && /^https?:/.test(s.url) ? response.status() : null;
  if (code !== null && (s.status !== undefined ? code !== s.status : code >= 400)) return `HTTP ${code} が返りました`;
  for (const st of s.steps ?? []) {
    try {
      const t = {timeout: 5000};
      if (st.click || st.hover) touched.add(page);
      if (st.click) await page.click(st.click, t);
      else if (st.fill) await page.fill(st.fill, String(st.value ?? ''), t);
      else if (st.press) await page.keyboard.press(st.press);
      else if (st.hover) await page.hover(st.hover, t);
      else await page.waitForSelector(st.waitFor, t);
    } catch (e) { return `操作できません: ${JSON.stringify(st)}（${String(e.message).split('\n')[0]}）`; }
  }
  return null;
}

// 書体が読み込まれ、続けて測った2回が同じになるまで待つ。落ち着かなければ null
async function steady(page, nodes, ms) {
  await page.evaluate(() => document.fonts.ready.then(() => true));
  const end = Date.now() + ms;
  let before = '', now;
  do {
    now = await read(page, measureBoxes, nodes);
    const text = JSON.stringify(now);
    if (text === before) return now;
    before = text;
    await page.waitForTimeout(150);
  } while (Date.now() < end);
  return null;
}

function expected(part, ref, s) {
  if (ref.kind === 'approved') {
    if (ref.data.state !== part.state) return {why: `参照は「${ref.data.state}」の実測です（宣言は「${part.state}」）`};
    if (ref.data.viewport.width !== s.viewport.width || ref.data.viewport.height !== s.viewport.height)
      return {why: `参照を測った画面は ${ref.data.viewport.width}×${ref.data.viewport.height} です（この画面は ${s.viewport.width}×${s.viewport.height}）`};
    return {boxes: new Map(Object.entries(ref.data.boxes))};
  }
  const frame = ref.frames[part.frame];
  if (!frame) return {why: `Figma の画面 ${part.frame} が書き出しにありません`};
  let boxes;
  try { boxes = boxesOf(frame); } catch (e) { return {unread: `Figma の画面 ${part.frame} を読めません: ${e.message}`}; }
  const [rootId, root] = boxes.entries().next().value;
  if (!part.noFrame && Math.abs(root.w - s.viewport.width) > 0.5) return {why: `Figma の画面の幅は ${root.w} です（この画面は ${s.viewport.width}）`};
  return {boxes, rootId};
}

function compare(part, ref, s, got, tolerance, browser, wide) {
  const out = [], notes = [], want = expected(part, ref, s);
  const target = id => `${part.name} ${want.boxes?.get(id)?.name ? `${want.boxes.get(id).name}（${id}）` : id}`;
  const fail = (id, detail) => out.push({check: 'layout', part: part.name, reference: ref.name, target: id === null ? part.name : target(id), detail});
  if (want.unread) return {out, notes, unread: want.unread};
  if (want.why) { fail(null, want.why); return {out, notes, compared: 0, unmapped: []}; }
  if (ref.kind === 'approved') notes.push(`${s.name}・${part.name}: Figma ではなく、承認した実測（${ref.name}）と照らしました — ${ref.why}（${ref.approvedAt} 承認「${ref.approvedWords}」）`);
  if (part.noFrame) notes.push(`${s.name}・${part.name}: 外枠を照らしていません — ${part.noFrame}`);
  const ok = id => {
    const b = want.boxes.get(id), g = got[id];
    if (!b) return `参照（${ref.name}）にこの ID がありません`;
    if (b.hidden) return '参照では隠れている枠です';
    if (g.box) return null;
    return g.found === 0 ? `画面にありません（${part.nodes[id]}）` : g.shown === 0 ? `画面で見えていません（${part.nodes[id]}）` : `見えている要素が ${g.shown} 件あります。1つに絞ってください（${part.nodes[id]}）`;
  };
  const zero = {x: 0, y: 0}, o = part.origin;
  if (o !== 'page' && ok(o)) { fail(o, `原点にする枠を測れません: ${ok(o)}`); return {out, notes, compared: 0, unmapped: []}; }
  // 原点の枠は、画面の中の位置で照らす。**外枠の無い窓は、参照に画面の中の位置が無い**
  if (part.noFrame) notes.push(`${s.name}・${target(o)}: 原点の位置は照らしていません — 参照に、画面の中の位置がありません`);
  const from = o === 'page' ? zero : want.boxes.get(o), here = o === 'page' ? zero : got[o].box;
  let compared = 0;
  for (const id of Object.keys(part.nodes)) {
    const why = ok(id);
    if (why) { fail(id, why); continue; }
    const b = want.boxes.get(id), g = got[id].box, off = [];
    let looked = 0;
    for (const d of DIMS) {
      const k = (part.skip ?? []).find(x => x.node === id && x.dims.includes(d));
      if (k) { notes.push(`${s.name}・${target(id)}: ${JA[d]}を照らしていません — ${k.why}`); continue; }
      if (d === 'h' && b.noHeight) { notes.push(`${s.name}・${target(id)}: 高さを照らしていません — 書き出しが同じ形の兄弟を1行に畳んでいて、2つ目からの高さが入っていません`); continue; }
      const place = d === 'x' || d === 'y', own = id === o;
      if (place && own && part.noFrame) continue;
      looked++;
      const w = b[d] - (place && !own ? from[d] : 0), v = g[d] - (place && !own ? here[d] : 0);
      if (Math.abs(v - w) > TOLERANCE && Math.abs(v - w) <= tolerance) wide.push(`${browser}・${s.name}・${target(id)}: ${JA[d]} ${v.toFixed(1)}（参照 ${w.toFixed(1)}）`);
      if (Math.abs(v - w) > tolerance) off.push(`${JA[d]} ${v.toFixed(1)}（参照 ${w.toFixed(1)}）`);
    }
    if (looked) compared++;
    if (off.length) fail(id, off.join('・'));
  }
  // 参照の枠のうち、対応を書いていない物。落とさないが、名前と ID を必ず出す。画面の外枠は、幅を viewport と照らしてあるので入れない
  const shown = [...want.boxes].filter(([, b]) => !b.hidden);
  const unmapped = shown.filter(([id]) => !part.nodes[id] && (id !== want.rootId || part.noFrame)).map(([id, b]) => b.name ? `${b.name}（${id}）` : id);
  if (want.rootId && !part.noFrame && !part.nodes[want.rootId]) notes.push(`${s.name}・${part.name}: 画面の外枠の高さは照らしていません — 参照 ${want.boxes.get(want.rootId).h}（幅だけを、画面の幅と照らしました）`);
  const closed = shown.filter(([, b]) => b.type === 'INSTANCE').length;
  if (unmapped.length) notes.push(`${s.name}・${part.name}: 照らしていない枠 ${unmapped.length} 件 — ${unmapped.join('、')}`);
  if (closed) notes.push(`${s.name}・${part.name}: 中の枠を照らせない部品 ${closed} 件（部品の中は、書き出しに入りません）`);
  return {out, notes, compared, unmapped, closed};
}

export async function check(config, base = '.') {
  validate(config);
  const refs = {};
  for (const [name, ref] of Object.entries(config.references)) refs[name] = await loadReference(name, ref, base);
  const cover = await coverage(config, refs, base);
  const browsers = pickBrowsers(config, ['chromium']), tolerance = config.tolerance ?? TOLERANCE, notes = [...cover.notes];
  const wide = [];
  const plan = named(browsers.flatMap(browser => config.screens.map(s => ({browser, s, label: `${s.viewport.width}x${s.viewport.height} ${s.name}`}))));
  const run = await runPlan(config, plan, async (browser, {browser: name, s}, rows) => {
    const where = {browser: name, name: s.name, url: s.url, viewport: `${s.viewport.width}x${s.viewport.height}`};
    const {context, page} = await open(browser, s);
    try {
      const why = await arrive(page, s);
      if (why) { rows.push({...where, status: 'failed', check: 'open', target: s.url, detail: why}); return; }
      const parts = [];
      for (const p of s.parts) {
        const got = await steady(page, p.nodes, config.settleMs ?? 5000);
        if (!got) { rows.push({...where, status: 'unverified', why: `部位「${p.name}」の枠が動き続けていて、測れません`}); return; }
        const r = compare(p, refs[p.reference], s, got, tolerance, name, wide);
        if (r.unread) { rows.push({...where, status: 'unverified', why: `部位「${p.name}」: ${r.unread}`}); return; }
        notes.push(...r.notes);
        for (const f of r.out) rows.push({...where, status: 'failed', ...f});
        if (!r.compared && !r.out.length) { rows.push({...where, status: 'unverified', why: `部位「${p.name}」は、全部の寸法を除いていて、1つも照らしていません`}); return; }
        parts.push({name: p.name, reference: p.reference, kind: refs[p.reference].kind, compared: r.compared, unmapped: r.unmapped, closed: r.closed ?? 0});
      }
      rows.push({...where, status: 'checked', parts});
    } catch (e) { rows.push(e instanceof OnTop ? {...where, status: 'unverified', why: e.message} : {...where, status: 'failed', check: 'open', target: s.url, detail: String(e)}); }
    finally { await context.close(); }
  });
  // 許す差を広げた設定は、**結果の一番上に**、広げなければ違反だった寸法の名前と一緒に出す（合格と見分けられるように）
  const warnings = tolerance > TOLERANCE ? [`**許す差を、決まりの ${TOLERANCE}px より広い ${tolerance}px にしています** — ${config.toleranceWhy}。${TOLERANCE}px なら違反になる寸法は ${wide.length} 件です`, ...wide] : [];
  if (!Object.values(refs).some(r => r.kind === 'figma')) warnings.push('**Figma の参照が1つもありません。**Figma の画面は1枚も照らしていません');
  return {...(warnings.length ? {warnings} : {}), results: [...cover.rows, ...run.results], plan: run.plan, tolerance, frames: cover.frames, notes: [...new Set(notes)], limits: [
    'nodes に書いた枠だけを照らしています。書いていない枠は、部位ごとの unmapped に名前と ID で出ます',
    'Figma の部品（インスタンス）の中の枠は、書き出しに入らないので照らせません。回転した枠の位置も正しく出ません',
    `見たブラウザは ${browsers.join('・')} だけです。色・書体・文字の折り返しは見ていません。ほかの物に覆われていても分かりません（表示の点検の仕事です）`,
    LINUX,
  ]};
}

// 承認した時点の実測を作る。**作っただけでは承認にならない**（ハッシュを references に書いて固定する）
export async function capture(config, name, base = '.') {
  const s = (config.screens ?? []).find(x => x.name === name);
  if (!s) throw new Error(`画面「${name}」が screens にありません`);
  if (!isMap(s.viewport) || !isMap(s.capture) || !Object.keys(s.capture).length) throw new Error(`画面「${name}」に viewport と capture（ID → selector）が要ります`);
  const plan = named(pickBrowsers(config, ['chromium']).slice(0, 1).map(browser => ({browser, label: name})));
  let boxes;
  const run = await runPlan(config, plan, async (browser, _, rows) => {
    const {context, page} = await open(browser, s);
    try {
      const why = await arrive(page, s), got = why ? null : await steady(page, s.capture, config.settleMs ?? 5000);
      const lost = got && Object.entries(got).filter(([, g]) => !g.box).map(([id]) => id);
      if (why || !got || lost.length) { rows.push({status: 'unverified', why: why ?? (got ? `1つに決まらない枠があります: ${lost.join('、')}` : '枠が動き続けています')}); return; }
      boxes = Object.fromEntries(Object.entries(got).map(([id, g]) => [id, g.box]));
      rows.push({status: 'checked'});
    } finally { await context.close(); }
  });
  if (!boxes) throw new Error(`実測を作れませんでした: ${run.results.map(r => r.why).filter(Boolean).join(' / ')}`);
  return {state: name, url: s.url, viewport: {width: s.viewport.width, height: s.viewport.height}, boxes};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const {values, positionals} = parseArgs({options: {jobs: {type: 'string'}, root: {type: 'string'}, capture: {type: 'string'}, out: {type: 'string'}}, allowPositionals: true});
    if (!positionals[0]) throw new Error('設定（design/web-layout.json）を渡してください');
    const config = JSON.parse(await readFile(positionals[0], 'utf8'));
    if (values.jobs !== undefined) config.jobs = Number(values.jobs);
    const base = values.root ?? '.';
    if (values.capture !== undefined) {
      if (!values.out) throw new Error('--out に書き出すファイルを渡してください');
      const text = JSON.stringify(await capture(config, values.capture, base), null, 2) + '\n';
      await writeFile(values.out, text);
      process.stdout.write(`${values.out} に書きました。sha256: ${createHash('sha256').update(text).digest('hex')}\n本人の承認を得てから、このハッシュと、承認した日（approvedAt）・本人の言葉（approvedWords）を references に書いてください\n`);
    } else {
      const result = await check(config, base);
      process.stdout.write(JSON.stringify(result, null, 2) + '\n');
      process.exitCode = exitCode(result.results);
    }
  } catch (e) { process.stderr.write(String(e) + '\n'); process.exitCode = 2; }
}
