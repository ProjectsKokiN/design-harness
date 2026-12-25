// 文字以外の色の対比（WCAG 1.4.11・3:1）を、画面の計算後の値で見る（#230）。
//
//   node web_contrast_check.mjs [--jobs N] design/web-contrast.json
//
// **いつも知らせるだけ**です（2026-12-23 ユーザー確定「いつも知らせるだけ」）。verify.sh では note（落とさない段）で呼ぶ。
// 届かない色が Figma のとおりなら、**実装で色を変えない**。Figma のとおりに作り、デザイナーへ差し戻す（DESIGN.md の品質フロア）。
//
// 見る物（操作できない状態の部品は、基準の対象外なので見ない）:
//   枠        入力欄・ボタン・選ぶ部品の枠線。枠線か塗りのどちらかが、外側の背景に 3:1 あればよい
//   フォーカス  1つずつフォーカスを当て、変わった線・影・枠・塗りの色
//   選択の印   選んだ状態（checked・selected・current・pressed）の部品が塗っている色。selected に書いた selector も見る
// **区切りの飾り線（カードの枠・罫線）は対象外**です。数だけ出します。飾りではない線は lines に selector で書くと見ます。
//
// 終了コード: 0 届かない所は無い・1 ある（**報せ**）・2 確かめられなかった。
import { realpathSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { contrast, installColor, toHex } from './web_color.mjs';
import { filled, isMap } from './web_declared.mjs';
import { arrive, checkSteps, exitCode, LINUX, named, OnTop, open, pickBrowsers, read, runPlan } from './web_run.mjs';
import { tell } from './web_findings.mjs';

const NEED = 3;

function validate(config) {
  if (!Array.isArray(config.pages) || !config.pages.length) throw new Error('pages がありません（対象0件）');
  const seen = new Set();
  for (const p of config.pages) {
    if (!isMap(p) || !filled(p.name) || !filled(p.url) || !(p.viewport?.width > 0) || !(p.viewport?.height > 0)) throw new Error(`pages には name・url・viewport が要ります: ${JSON.stringify(p)}`);
    if (seen.has(p.name)) throw new Error(`pages の name が重なっています: ${p.name}`);
    seen.add(p.name); checkSteps(p);
  }
  for (const k of ['lines', 'selected']) if (config[k] !== undefined && !(Array.isArray(config[k]) && config[k].every(filled))) throw new Error(`${k} には selector を配列で書きます`);
  for (const g of config.ignore ?? []) if (!isMap(g) || !filled(g.selector) || !filled(g.why)) throw new Error(`ignore には selector と why が要ります: ${JSON.stringify(g)}`);
}

// ページの中で、色を集める。{found: [{kind, target, sides: [[色, 背景]]}], lines, unsure}。sides のどれか1つでも 3:1 あればよい
async function collect({lines, selected, ignore}) {
  const H = window.__hc, out = [], unsure = [], skip = el => ignore.some(s => el.closest(s));
  const wait = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const shown = el => { const r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1 && (!el.checkVisibility || el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true, opacityProperty: true, visibilityProperty: true})) && !skip(el); };
  const off = el => el.matches(':disabled, [aria-disabled="true"]') || Boolean(el.closest('[inert], [aria-disabled="true"]'));
  const SIDES = ['Top', 'Right', 'Bottom', 'Left'];
  const borders = cs => SIDES.filter(s => parseFloat(cs[`border${s}Width`]) > 0 && !['none', 'hidden'].includes(cs[`border${s}Style`])).map(s => H.rgba(cs[`border${s}Color`])).filter(c => c[3] > 0);
  const outside = el => H.stack(H.up(el.parentElement ?? document.documentElement));
  const inside = el => H.stack(H.up(el));
  const put = (kind, el, colors, backs) => {
    if (backs.some(b => b.unsure)) { unsure.push(`${kind} ${H.desc(el)}: 背景が絵かグラデーションです`); return; }
    out.push({kind, target: H.desc(el), sides: colors.flatMap(c => backs.map(b => [H.over(c, b.color), b.color]))});
  };
  const FIELD = 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=range]):not([type=image]):not([type=button]):not([type=submit]):not([type=reset]), textarea, select, [role=textbox], [role=combobox], [role=searchbox], [contenteditable=true]';
  const CONTROL = `${FIELD}, button, [role=button], summary, input[type=button], input[type=submit], input[type=reset], [role=checkbox], [role=radio], [role=switch], [role=tab], [role=option], input[type=checkbox], input[type=radio]`;
  const native = el => el.matches('input[type=checkbox], input[type=radio]') && getComputedStyle(el).appearance !== 'none';

  // 枠。枠線か塗りのどちらかで、部品の範囲が分かればよい
  const controls = [...document.querySelectorAll(CONTROL)].filter(el => shown(el) && !off(el) && !native(el));
  for (const el of controls) {
    const cs = getComputedStyle(el), line = borders(cs), fill = H.rgba(cs.backgroundColor), box = el.matches(FIELD) || el.matches('[role=checkbox], [role=radio], [role=switch], input[type=checkbox], input[type=radio]');
    if (el.matches('[role=tab], [role=option]')) continue;                 // 線があれば選択の印。下で見る
    if (!line.length && !box) continue;                 // 字だけ・塗りだけのボタンは、字で分かる（基準の対象外）
    if (!line.length && fill[3] === 0) {
      if (cs.boxShadow === 'none' && !el.matches('[role=checkbox], [role=radio], [role=switch]')) unsure.push(`枠 ${H.desc(el)}: 部品そのものに枠線も塗りもありません（外側の要素が描いているなら、lines に書いてください）`);
      continue;
    }
    put('枠', el, fill[3] > 0 ? [...line, fill] : line, [outside(el)]);
  }
  // 飾りの線（数だけ）と、lines に書いた線
  const wanted = new Set(lines.flatMap(s => [...document.querySelectorAll(s)]));
  let plain = 0;
  for (const el of document.querySelectorAll('body *')) {
    if (!shown(el) || controls.includes(el)) continue;
    const cs = getComputedStyle(el), line = borders(cs);
    if (wanted.has(el)) {
      const thin = !line.length && Math.min(el.offsetWidth, el.offsetHeight) <= 4 ? [H.rgba(cs.backgroundColor)].filter(c => c[3] > 0) : line;
      if (thin.length) put('線', el, thin, [outside(el)]); else unsure.push(`線 ${H.desc(el)}: 線がありません`);
    } else if (line.length || el.tagName === 'HR') plain++;
  }
  // 選択の印。その部品が塗っている色（字の色は入れない）
  const ON = ':checked:not(option), [aria-selected=true], [aria-checked=true], [aria-pressed=true], [aria-current]:not([aria-current=false])';
  for (const el of new Set([...document.querySelectorAll(ON), ...selected.flatMap(s => [...document.querySelectorAll(s)])])) {
    if (!shown(el) || off(el) || native(el)) continue;
    const colors = [];
    for (const n of [el, ...el.querySelectorAll('*')]) for (const pseudo of [null, '::before', '::after']) {
      const cs = getComputedStyle(n, pseudo);
      if (pseudo && (cs.content === 'none' || cs.content === 'normal' || cs.display === 'none')) continue;
      if (cs.visibility === 'hidden' || parseFloat(cs.opacity) < 0.05) continue;
      colors.push(H.rgba(cs.backgroundColor), ...borders(cs));
      if (!pseudo && n instanceof SVGElement && n.tagName !== 'svg') for (const k of ['fill', 'stroke']) if (/^(rgb|color|okl|lab|lch|#)/.test(cs[k])) colors.push(H.rgba(cs[k]));
    }
    const painted = colors.filter(c => c[3] > 0);
    if (!painted.length) { unsure.push(`選択の印 ${H.desc(el)}: 塗りも線もありません（字の色や太さだけの印かもしれません）`); continue; }
    put('選択の印', el, painted, [outside(el)]);
  }
  // フォーカス。当てる前と後で変わった色だけを見る
  const look = el => { const c = getComputedStyle(el); return {outline: c.outlineStyle === 'none' || parseFloat(c.outlineWidth) === 0 ? '' : c.outlineColor, inner: parseFloat(c.outlineOffset) < 0, shadow: c.boxShadow === 'none' ? '' : c.boxShadow, border: borders(c).map(String).join(';'), fill: c.backgroundColor}; };
  const targets = [...document.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, summary, [tabindex], [contenteditable=true]')].filter(el => el.tabIndex >= 0 && shown(el) && !off(el));
  document.activeElement?.blur?.();
  const still = document.head.appendChild(Object.assign(document.createElement('style'), {textContent: '*,*::before,*::after{transition:none!important;animation-duration:0s!important}'}));
  let focused = 0;
  for (const el of targets) {
    const was = look(el), wasIn = inside(el);
    el.focus({focusVisible: true}); await wait();
    if (document.activeElement !== el) { unsure.push(`フォーカス ${H.desc(el)}: フォーカスを当てられません`); continue; }
    if (!el.matches(':focus-visible')) { unsure.push(`フォーカス ${H.desc(el)}: キーボードで当てた状態になりません`); el.blur(); continue; }
    focused++;
    const now = look(el), back = outside(el), own = inside(el), before = out.length, held = unsure.length;
    const marks = [];
    // 内側に引いた線は、部品の中の色と比べる
    if (now.outline && now.outline !== was.outline) marks.push([[H.rgba(now.outline)], now.inner ? own : back]);
    if (now.shadow && now.shadow !== was.shadow) for (const one of now.shadow.split(/,(?![^(]*\))/)) { const c = /(rgba?|color|oklch|oklab|lab|lch)\([^)]*\)/.exec(one)?.[0]; if (c && !was.shadow.includes(one.trim())) marks.push([[H.rgba(c)], /\binset\b/.test(one) ? own : back]); }
    if (now.border && now.border !== was.border) marks.push([borders(getComputedStyle(el)), back]);
    if (now.fill !== was.fill) marks.push([[H.rgba(now.fill)], wasIn]);
    // 印が2つ以上あれば、どれか1つが足りればよい（白と黒の二重の線など）
    const sides = marks.filter(([, b]) => !b.unsure).flatMap(([cs, b]) => cs.map(c => [H.over(c, b.color), b.color]));
    if (sides.length) out.push({kind: 'フォーカス', target: H.desc(el), sides});
    else if (marks.length) unsure.push(`フォーカス ${H.desc(el)}: 背景が絵かグラデーションです`);
    if (out.length === before && unsure.length === held) out.push({kind: 'フォーカス', target: H.desc(el), sides: []});
    el.blur();
  }
  still.remove();
  const miss = [...lines.map(s => ['lines', s]), ...selected.map(s => ['selected', s]), ...ignore.map(s => ['ignore', s])].filter(([, s]) => !document.querySelector(s)).map(a => a.join(' '));
  const left = ignore.map(s => [...document.querySelectorAll(CONTROL)].filter(el => el.closest(s)).length);
  return {left, found: out, plain, unsure, miss, native: [...document.querySelectorAll('input[type=checkbox], input[type=radio]')].filter(el => shown(el) && native(el)).length, counts: {枠: controls.length, フォーカス: focused}};
}

export async function check(config) {
  validate(config);
  const scope = {lines: config.lines ?? [], selected: config.selected ?? [], ignore: (config.ignore ?? []).map(g => g.selector)}, browsers = pickBrowsers(config, ['chromium']);
  const plan = named(browsers.flatMap(browser => config.pages.map(p => ({browser, p, label: `${p.viewport.width}x${p.viewport.height} ${p.name}`}))));
  const low = new Map(), unsure = new Map();
  const missed = new Map(), empty = [], left = scope.ignore.map(() => 0);
  let plain = 0, native = 0, opened = 0;
  const note = (map, key, at) => map.set(key, [...(map.get(key) ?? []), at]);
  const run = await runPlan(config, plan, async (browser, {browser: name, p}, rows) => {
    const where = {browser: name, name: p.name, url: p.url, viewport: `${p.viewport.width}x${p.viewport.height}`}, {context, page} = await open(browser, p);
    try {
      const why = await arrive(page, p);
      if (why) { rows.push({...where, status: 'unverified', why}); return; }
      await page.keyboard.press('Shift');            // キーボードで使っている状態にする（:focus-visible のため）
      await page.evaluate(installColor);
      const got = await read(page, collect, scope);
      plain += got.plain; native += got.native; opened++;
      got.left.forEach((n, i) => { left[i] += n; });
      for (const m of got.miss) note(missed, m, p.name);
      if (!got.found.length) empty.push(p.name);
      for (const u of got.unsure) note(unsure, u, p.name);
      let bad = 0;
      for (const f of got.found) {
        const best = f.sides.map(([c, b]) => ({c, b, v: contrast(c, b)})).sort((x, y) => y.v - x.v)[0];
        if (best && best.v >= NEED) continue;
        bad++;
        note(low, `${name}\n${f.kind}\n${best ? `${toHex(best.c)} と背景 ${toHex(best.b)} は ${(Math.floor(best.v * 100) / 100).toFixed(2)}:1` : '印が見つかりません（当てる前と変わりません）'}`, `${p.name} ${f.target}`);
      }
      // 部品はあるのに、1つも測れなかった画面を「届いている」と見せない
      if (!got.found.length && got.unsure.length) { rows.push({...where, status: 'unverified', why: `測れた物が0件で、確かめられない物が ${got.unsure.length} 件あります`}); return; }
      rows.push({...where, status: 'checked', looked: got.found.length, low: bad, ...got.counts});
    } catch (e) { rows.push({...where, status: 'unverified', why: e instanceof OnTop ? e.message : String(e)}); }
    finally { await context.close(); }
  });
  const few = l => { const u = [...new Set(l)]; return u.slice(0, 5).join('、') + (u.length > 5 ? ` ほか ${u.length - 5} 件` : ''); };
  for (const [key, l] of [...low].sort((a, b) => b[1].length - a[1].length)) { const [browser, kind, say] = key.split('\n'); run.results.push({browser, status: 'failed', check: 'contrast', kind, count: l.length, detail: `${say}（${NEED}:1 が要ります）`, where: few(l)}); }
  // 1つも照らしていないのに、届いているように見せない
  if (opened && !run.results.some(r => r.looked)) run.results.push({status: 'unverified', why: '照らした物が、どの画面にも1つもありません（見る対象が0件です）'});
  return {...run, notes: [
    ...(empty.length ? [`照らす物が1つも無かった画面: ${[...new Set(empty)].join('、')}`] : []),
    ...[...missed].filter(([, l]) => l.length === opened).map(([m]) => `設定の ${m} は、どの画面にもありません`),
    ...(config.ignore ?? []).map((g, i) => [g, left[i]]).filter(([, n]) => n).map(([g, n]) => `測らない部品: ${g.selector} の ${n} 件 — ${g.why}`),
    ...(native ? [`ブラウザが描く既定のチェックボックスとラジオ（対象外）: ${native} 件`] : []),
    `飾りの線（対象外）: ${plain} 件。飾りではない線は、設定の lines に書いてください`,
    ...[...unsure].map(([u, l]) => `確かめられない物: ${u}（${few(l)}）`),
    '**届かない色が Figma のとおりなら、実装で変えないでください。**そのまま作り、デザイナーへ差し戻します',
  ], limits: [
    '背景は、要素の親をたどって重ねた色です。別の要素が後ろに重なっている形・半透明の要素（opacity）は見ていません',
    '開いた画面の、いまの状態だけです（開いた後は steps に書く）。マウスを重ねた状態・アイコンの形・操作できない部品は見ていません',
    'iframe と shadow DOM の中は見ていません',
    'ブラウザが描く既定のチェックボックスとラジオは対象外です',
    `見たブラウザは ${browsers.join('・')} だけです`,
    LINUX,
  ]};
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  try {
    const {values, positionals} = parseArgs({options: {jobs: {type: 'string'}}, allowPositionals: true});
    if (!positionals[0]) throw new Error('設定（design/web-contrast.json）を渡してください');
    const config = JSON.parse(await readFile(positionals[0], 'utf8'));
    if (values.jobs !== undefined) config.jobs = Number(values.jobs);
    const result = await check(config);
    process.stdout.write(JSON.stringify(result, null, 2) + '\n');
    tell(result.results);
    process.exitCode = exitCode(result.results);
  } catch (e) { process.stderr.write(String(e) + '\n'); process.exitCode = 2; }
}
