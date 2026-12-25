// 画面に出ている字の、計算後の文字スタイルが、案件の文字スタイル表のどれかに当たるかを照らす（#224）。
//
//   node web_style_check.mjs [--jobs N] design/web-style.json
//
// - 表は、Figma の変数の書き出し（export_variables.js の textStyles）か、案件が書いた表（{"styles": [{name, size, weight, lineHeight, letterSpacing}]}・px）
// - 見る値は、大きさ・太さ・行の高さ・字間の4つの**組み合わせ**。1つずつは表にあっても、組が無ければ外れ
//   1行の入力欄と選ぶ欄の行の高さは、ブラウザが決める（書いた値が効かない）ので見ない。組には `-` と出る
// - 表に無い組は**不合格**（2026-12-23 ユーザー確定「止める」）。残すものは known に、組・件数・理由・決定の引用を書く（web_declared.mjs）。
//   件数が変わったら落ちる（増えても減っても）
// - site に組み立てた出力（out/）を書くと、中の .html を全部測る。測らないページは理由つきで exclude に書く
//
// 終了コード: 0 合格・1 確かめて違反・2 確かめられなかった。**画像の見比べで合否を決めない。**
import { realpathSync } from 'node:fs';
import { readFile, readdir } from 'node:fs/promises';
import { join, relative, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { resolver } from './web_color.mjs';
import { citationError, filled, isMap, loadDecisions, sayWhy, shapeError, unread, waiting } from './web_declared.mjs';
import { arrive, checkSteps, exitCode, LINUX, named, OnTop, open, pickBrowsers, read, runPlan } from './web_run.mjs';
import { tell } from './web_findings.mjs';

const NEAR = 0.1;                    // 計算後の値の端数
const WEIGHTS = {thin: 100, hairline: 100, extralight: 200, ultralight: 200, light: 300, demilight: 350, regular: 400, normal: 400, book: 400, medium: 500, semibold: 600, demibold: 600, bold: 700, extrabold: 800, ultrabold: 800, black: 900, heavy: 900};
const r2 = v => Math.round(v * 100) / 100;
// 組の書き方。known の style も、この形で書く
export const keyOf = s => `${r2(s.size)}px/${s.weight}/${typeof s.lineHeight === 'string' ? s.lineHeight : `${r2(s.lineHeight)}px`}/${r2(s.letterSpacing)}px`;

// Figma の文字スタイルを、px の表にする。変数に結んだ値は、モードごとに1つずつ出す（SP と PC で大きさが違うため）
export function tableOf(doc) {
  const styles = [], unread = [], vars = resolver(doc);
  const home = new Map(Object.entries(doc.collections ?? {}).flatMap(([col, c]) => (c.variables ?? []).map(v => [v.name, {col, modes: Object.keys(v.values)}])));
  const modesOf = (name, deep = 0) => {      // その変数の値が変わりうる、コレクションとモードの全部
    const h = home.get(name);
    if (!h || deep > 20) return [];
    const v = doc.collections[h.col].variables.find(x => x.name === name);
    return [[h.col, h.modes], ...Object.values(v.values).flatMap(x => x?.alias ? modesOf(x.alias, deep + 1) : [])];
  };
  for (const s of doc.textStyles ?? []) {
    const bound = s.bound ?? {}, axes = [...new Map(['fontSize', 'lineHeight', 'letterSpacing', 'fontWeight', 'fontStyle'].flatMap(k => bound[k] ? modesOf(bound[k]) : []))];
    const combos = axes.reduce((all, [col, modes]) => all.flatMap(m => modes.map(x => ({...m, [col]: x}))), [{}]);
    for (const modes of combos) {
      const got = k => bound[k] ? vars.variable(bound[k], modes) : null;
      const size = got('fontSize') ?? {value: s.fontSize}, lh = got('lineHeight'), ls = got('letterSpacing'), w = got('fontWeight') ?? got('fontStyle') ?? {value: s.fontName?.style};
      const by = (own, raw) => own ? own.value : raw?.unit === 'AUTO' ? 'normal' : raw?.unit === 'PERCENT' ? size.value * raw.value / 100 : raw?.unit === 'PIXELS' ? raw.value : undefined;
      const row = {name: s.name, size: size.value, weight: typeof w.value === 'number' ? w.value : WEIGHTS[String(w.value ?? '').replace(/italic|oblique|[\s_-]/gi, '').toLowerCase() || 'regular'], lineHeight: by(lh, s.lineHeight), letterSpacing: by(ls, s.letterSpacing)};
      const bad = [['大きさ', row.size], ['太さ', row.weight], ['行の高さ', row.lineHeight === 'normal' ? 0 : row.lineHeight], ['字間', row.letterSpacing]].filter(([, v]) => typeof v !== 'number' || !Number.isFinite(v)).map(([k]) => k);
      if (bad.length) unread.push(`${s.name}（${bad.join('・')}）`); else styles.push(row);
    }
  }
  return {styles, unread: [...new Set(unread)]};
}

const hits = (s, t) => Math.abs(s.size - t.size) <= NEAR && s.weight === t.weight && Math.abs(s.letterSpacing - t.letterSpacing) <= NEAR
  && (s.lineHeight === '-' || (t.lineHeight === 'normal' || s.lineHeight === 'normal' ? s.lineHeight === t.lineHeight : Math.abs(s.lineHeight - t.lineHeight) <= NEAR));

async function loadTable(ref, base) {
  if (!isMap(ref) || !['figma', 'table'].includes(ref.kind) || !filled(ref.file)) throw new Error('styles には kind（figma か table）と file が要ります');
  let doc;
  try { doc = JSON.parse(await readFile(resolve(base, ref.file), 'utf8')); } catch (e) { throw new Error(`文字スタイル表を読めません: ${ref.file}（${e.code ?? 'JSON として読めません'}）`); }
  if (ref.kind === 'figma') {
    const t = tableOf(doc);
    if (t.unread.length) throw new Error(`値を読めない文字スタイルがあります: ${t.unread.join('、')}`);
    if (!t.styles.length) throw new Error(`文字スタイル（textStyles）が1つもありません: ${ref.file}`);
    return t.styles;
  }
  const n = v => typeof v === 'number' && Number.isFinite(v);
  if (!Array.isArray(doc.styles) || !doc.styles.length || doc.styles.some(s => !isMap(s) || !filled(s.name) || !n(s.size) || !n(s.weight) || !n(s.letterSpacing) || !(n(s.lineHeight) || s.lineHeight === 'normal')))
    throw new Error(`表の形が違います（styles に name・size・weight・lineHeight・letterSpacing を px の数で）: ${ref.file}`);
  return doc.styles;
}

// 測るページの一覧。site があれば、組み立てた出力の .html を全部足す
async function pagesOf(config, base) {
  const pages = [...(config.pages ?? [])], notes = [], rows = [];
  if (config.site !== undefined) {
    const s = config.site;
    if (!isMap(s) || !filled(s.dir) || !filled(s.url) || !isMap(s.viewport)) throw new Error('site には dir（組み立てた出力）・url（開く頭）・viewport が要ります');
    for (const e of s.exclude ?? []) if (!isMap(e) || !filled(e.path) || !filled(e.why)) throw new Error(`site の exclude には path と why が要ります: ${JSON.stringify(e)}`);
    const dir = resolve(base, s.dir);
    let files;
    try { files = (await readdir(dir, {recursive: true, withFileTypes: true})).filter(f => f.isFile() && f.name.endsWith('.html')).map(f => relative(dir, join(f.parentPath ?? f.path, f.name)).split(sep).join('/')).sort(); }
    catch (e) { throw new Error(`組み立てた出力を読めません: ${s.dir}（${e.code}）`); }
    if (!files.length) throw new Error(`組み立てた出力に .html がありません: ${s.dir}`);
    const used = new Set(), head = s.url.replace(/\/+$/, '');
    for (const f of files) {
      const path = '/' + f.replace(/(^|\/)index\.html$/, '$1'), x = (s.exclude ?? []).find(e => e.path === path || (e.path.endsWith('*') && path.startsWith(e.path.slice(0, -1))));
      if (x) { used.add(x); notes.push(`測らないページ: ${path} — ${x.why}`); continue; }
      pages.push({name: path, url: head + path.split('/').map(encodeURIComponent).join('/'), viewport: s.viewport});
    }
    for (const e of s.exclude ?? []) if (!used.has(e)) rows.push({status: 'failed', check: 'coverage', target: e.path, detail: 'exclude に書かれていますが、組み立てた出力にありません（宣言が古い）'});
  }
  return {pages, notes, rows};
}

function validate(config, pages) {
  if (!pages.length) throw new Error('pages も site もありません（対象0件）');
  const seen = new Set();
  for (const p of pages) {
    if (!isMap(p) || !filled(p.name) || !filled(p.url) || !(p.viewport?.width > 0) || !(p.viewport?.height > 0)) throw new Error(`pages には name・url・viewport が要ります: ${JSON.stringify(p)}`);
    if (seen.has(p.name)) throw new Error(`pages の name が重なっています: ${p.name}`);
    seen.add(p.name); checkSteps(p);
  }
  const keys = new Set();
  for (const k of config.known ?? []) {
    if (!isMap(k) || !/^[\d.]+px\/\d+\/(normal|-|[\d.]+px)\/-?[\d.]+px$/.test(k.style ?? '') || !isMap(k.measured) || !Number.isInteger(k.measured.count) || k.measured.count < 1)
      throw new Error(`known には style（結果に出る「14px/400/20px/0px」の形）と measured.count（件数）が要ります: ${JSON.stringify(k)}`);
    if (k.page !== undefined && !seen.has(k.page)) throw new Error(`known の page が、測るページにありません: ${k.page}`);
    const why = shapeError(k), id = `${k.style}\n${k.page ?? ''}`;
    if (why) throw new Error(`known（${k.style}）: ${why}`);
    if (keys.has(id)) throw new Error(`known に同じ宣言が2つあります: ${k.style}${k.page ? `・${k.page}` : ''}`);
    keys.add(id);
  }
}

// ページの中で、見えている字を持つ要素を1つずつ集める
function collect(ignore) {
  const ignored = ignore.map(() => 0), out = [];
  let hidden = 0;
  const seen = el => {
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'TITLE', 'OPTION'].includes(el.tagName.toUpperCase()) ) return false;
    if (el.checkVisibility && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true, opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: false})) return false;
    // 読み上げ専用の字（1×1px に切り取る形）は、画面に出ていない
    for (let n = el; n && n !== document.body; n = n.parentElement) { const c = getComputedStyle(n); if (c.display === 'inline') continue;         // 行の中の要素には、overflow も clip も効かない（clientWidth は 0 と出る）
      if (/hidden|clip/.test(c.overflowX) && n.clientWidth <= 1 && n.clientHeight <= 1 && n.getClientRects().length) return false; if (['absolute', 'fixed'].includes(c.position) && /^rect\((0|1)px, (0|1)px, (0|1)px, (0|1)px\)$/.test(c.clip)) return false; }
    return true;
  };
  const add = (el, text, field) => {
    const c = getComputedStyle(el), px = v => v === 'normal' ? null : parseFloat(v);
    out.push({size: parseFloat(c.fontSize), weight: Number(c.fontWeight), lineHeight: field && el.tagName !== 'TEXTAREA' ? '-' : px(c.lineHeight) ?? 'normal', letterSpacing: px(c.letterSpacing) ?? 0,
      target: el.tagName.toLowerCase() + (el.id ? '#' + el.id : el.classList[0] ? '.' + el.classList[0] : '') + `「${text.trim().replace(/\s+/g, ' ').slice(0, 20)}」`});
  };
  const walk = root => {
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) walk(el.shadowRoot);
      const own = [...el.childNodes].filter(n => n.nodeType === 3 && n.data.trim());
      const boxed = own.some(n => { const r = document.createRange(); r.selectNodeContents(n); return [...r.getClientRects()].some(q => q.width > 0 && q.height > 0); });
      const field = ['INPUT', 'SELECT'].includes(el.tagName) && !['hidden', 'checkbox', 'radio', 'range', 'color', 'file', 'image'].includes(el.type) ? (el.tagName === 'SELECT' ? el.selectedOptions[0]?.text : el.value || el.placeholder) : el.tagName === 'TEXTAREA' ? el.value || el.placeholder : '';
      if (!(boxed && el.tagName !== 'TEXTAREA') && !field?.trim()) continue;
      if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'TITLE', 'OPTION'].includes(el.tagName.toUpperCase())) continue;
      if (!seen(el)) { hidden++; continue; }
      const at = ignore.findIndex(sel => el.closest(sel));
      if (at >= 0) { ignored[at]++; continue; }
      add(el, field?.trim() ? field : own.map(n => n.data).join(''), Boolean(field?.trim()));
    }
  };
  walk(document);
  return {all: out, ignored, hidden};
}

export async function check(config, base = '.') {
  const {pages, notes, rows: early} = await pagesOf(config, base);
  validate(config, pages);
  for (const g of config.ignore ?? []) if (!isMap(g) || !filled(g.selector) || !filled(g.why)) throw new Error(`ignore には selector と why が要ります: ${JSON.stringify(g)}`);
  const table = await loadTable(config.styles, base), decisions = await loadDecisions(config.decisions, base), ignore = (config.ignore ?? []).map(g => g.selector);
  const browsers = pickBrowsers(config, ['chromium']), off = new Map(browsers.map(b => [b, []])), out = ignore.map(() => 0);
  const plan = named(browsers.flatMap(browser => pages.map(p => ({browser, p, label: `${p.viewport.width}x${p.viewport.height} ${p.name}`}))));
  const run = await runPlan(config, plan, async (browser, {browser: name, p}, rows) => {
    const where = {browser: name, name: p.name, url: p.url, viewport: `${p.viewport.width}x${p.viewport.height}`}, {context, page} = await open(browser, p);
    try {
      const why = await arrive(page, p);
      if (why) { rows.push({...where, status: 'failed', check: 'open', target: p.url, detail: why}); return; }
      await page.evaluate(() => document.fonts.ready.then(() => true));
      // あとから出る字も測る。続けて測った3回が同じになるまで待つ
      let seen, text = '', same = 0;
      for (const end = Date.now() + (config.settleMs ?? 5000); same < 3 && Date.now() < end;) {
        seen = await read(page, collect, ignore);
        const now = JSON.stringify(seen);
        same = now === text ? same + 1 : 1; text = now;
        if (same < 3) await page.waitForTimeout(300);
      }
      if (same < 3) { rows.push({...where, status: 'unverified', why: '字が変わり続けていて、測れません'}); return; }
      const {all, ignored, hidden} = seen;
      ignored.forEach((n, i) => { out[i] += n; });
      if (!all.length) { rows.push({...where, status: 'unverified', why: '見えている字が1つもありません'}); return; }
      const bad = all.filter(s => !table.some(t => hits(s, t)));
      off.get(name).push(...bad.map(s => ({key: keyOf(s), page: p.name, target: s.target})));
      rows.push({...where, status: 'checked', texts: all.length, ignored: ignored.reduce((a, b) => a + b, 0), hidden, off: bad.length});
    } catch (e) { rows.push(e instanceof OnTop ? {...where, status: 'unverified', why: e.message} : {...where, status: 'failed', check: 'open', target: p.url, detail: String(e)}); }
    finally { await context.close(); }
  });
  // 外した字は、数と理由を出す。どのページでも当たらない ignore は、古い宣言として落とす（測れなかったページがあるうちは言わない）
  (config.ignore ?? []).forEach((g, i) => {
    if (out[i]) notes.push(`測らない字: ${g.selector} の ${out[i]} 件 — ${g.why}`);
    else if (run.results.length && run.results.every(r => r.status === 'checked')) run.results.push({status: 'failed', check: 'ignore', target: g.selector, detail: 'どのページでも当たりません（宣言が古い）。消してください'});
  });
  const known = config.known ?? [];
  for (const k of known) { const c = citationError(k, decisions); if (c) early.push({status: 'failed', check: 'decision', target: k.style, detail: c}); }
  for (const b of browsers) {
    const list = off.get(b), got = new Map(known.map(k => [k, []])), rest = new Map();
    for (const o of list) {
      const k = known.find(k => k.style === o.key && k.page === o.page) ?? known.find(k => k.style === o.key && k.page === undefined);
      if (k) got.get(k).push(o); else rest.set(o.key, [...(rest.get(o.key) ?? []), o]);
    }
    const say = l => l.slice(0, 5).map(o => `${o.page} ${o.target}`).join('、') + (l.length > 5 ? ` ほか ${l.length - 5} 件` : '');
    for (const [key, l] of [...rest].sort((x, y) => y[1].length - x[1].length)) run.results.push({browser: b, status: 'failed', check: 'style', target: key, count: l.length, detail: `文字スタイル表に無い組です（${l.length} 件）: ${say(l)}`});
    // 測れなかったページがあるうちは、減った・無くなったとは言えない
    const whole = run.results.filter(r => r.browser === b && r.status === 'checked').length === pages.length;
    for (const [k, l] of got) {
      const head = `${k.style}${k.page ? `・${k.page}` : ''}`, fail = detail => run.results.push({browser: b, status: 'failed', check: 'known', target: head, count: l.length, detail});
      if (l.length > k.measured.count) fail(`宣言より増えました（実測 ${l.length}・宣言 ${k.measured.count}）: ${say(l)}`);
      else if (!whole && l.length < k.measured.count) continue;
      else if (!l.length) fail('当たる字がありません（宣言が古い）。消してください');
      else if (l.length < k.measured.count) fail(`宣言より減りました（実測 ${l.length}・宣言 ${k.measured.count}）。宣言を直してください`);
      else notes.push(`${b}: ${head} の ${l.length} 件を認めました — ${sayWhy(k)}`);
    }
  }
  const warnings = [...waiting(known), ...unread(known, decisions)];
  return {...(warnings.length ? {warnings} : {}), results: [...early, ...run.results], plan: run.plan, styles: table.length, notes: [...new Set(notes)], limits: [
    '見るのは大きさ・太さ・行の高さ・字間の組だけです。書体・色・字の置き換え（大文字）は見ていません',
    '::before・::after の字、iframe の中、絵の中の字は見ていません。開いた画面の、いまの状態だけです（操作の後は steps に書く）',
    'page を書かない known は、全部のページの合計で数えます。あるページで減って別のページで増えると、合計が同じなら分かりません',
    'transform・zoom で縮めた字は、縮める前の大きさで見ています。入力欄の薄い案内文（placeholder）の字は見ていません',
    `見たブラウザは ${browsers.join('・')} だけです`,
    LINUX,
  ]};
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  try {
    const {values, positionals} = parseArgs({options: {jobs: {type: 'string'}, root: {type: 'string'}}, allowPositionals: true});
    if (!positionals[0]) throw new Error('設定（design/web-style.json）を渡してください');
    const config = JSON.parse(await readFile(positionals[0], 'utf8'));
    if (values.jobs !== undefined) config.jobs = Number(values.jobs);
    const result = await check(config, values.root ?? '.');
    process.stdout.write(JSON.stringify(result, null, 2) + '\n');
    tell(result.results);
    process.exitCode = exitCode(result.results);
  } catch (e) { process.stderr.write(String(e) + '\n'); process.exitCode = 2; }
}
