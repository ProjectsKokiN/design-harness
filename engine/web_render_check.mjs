// 表示した画面を、画像ではなく数値で点検する（候補1・#176・#177・2026-11-03）。
//
// - 候補1: 文字が枠に切られる・他の要素に隠れる・自分の枠からはみ出す・数字と単位が別の行に分かれる・壊れた画像
// - #176: **動きを有効にしたまま**、読み込み直後・スクロールで現れた後・ホバーの後に
//   「隠れたままの画像・字」「一度見えてから消える（一瞬消える）」「途中で打ち切られた動き」を数える
//   （それまでの段は prefers-reduced-motion: reduce で測っていて、動きの状態を一度も見ていなかった）
// - #177: 同じ幅で**2つ以上の高さ**を測り、要素どうしの間隔（Figma の値）と重なりを比べる
// - #192: ページ（か設定の全体）の ignore: [{selector, why}] に書いた要素（下書きだけに出る PREVIEW の帯など）は、
//   点検される側にも、当たり判定の相手（上に重なっているもの）にもしない。**理由（why）が無ければ確かめない（2）**。
//   allow は「その要素のその違反を許す」、ignore は「その要素はページに無いものとして測る」
// - #233: 意図した作りを違反に数えない。外した物は、型ごとの件数を結果の `passed`、名前を `passedNames` に出す（黙って捨てない）。
//   行の高さが字より低い縦のはみ出し・スクロール枠の外・何も塗っていない物の下・hover や focus で出る物。
//   枠線・SVG の線・細い棒は、描かれた所が字にかかっていれば数える（丸い角・回転・疑似要素・開いた shadow DOM の中も）。
//   allow には `by`（切った要素・上に重なった要素）を書ける。書けば、別の要素による指摘は残る
// - #236: allow が**どの画面でも当たらなくなったら落とす**（宣言が古い）。`measured: {count}` に、許す要素の数（1画面で最も多いとき）を
//   書くと、実測と違うときに落ちる。`decision`・`undecided` は web_declared.mjs の形（引用先に無ければ落ちる）
// - #218: `visible: [{selector, at}]` に、読めなければならない要素を書く。at は `load`（操作せずに全部読める）か
//   `scroll`（人がスクロールすれば読める）
// - #232: 1つの画面 × 幅と高さ × ブラウザを1件とし、`jobs`（--jobs N）で束に分けて並べて回す。最初の予定と
//   測り終えた件を突き合わせ、欠けがあれば 2。途中経過は $HARNESS_STAGE_PROGRESS に書く（時間切れでも残る）
//
// 判定は getBoundingClientRect・getComputedStyle・elementFromPoint・アニメーションのイベントだけで行う。
// **画像の見比べで合否を決めない**（見た目の評価はデザイナー本人）。
// 終了コード: 0 合格・1 確かめて違反・2 確かめられなかった（ブラウザが無い・動きが落ち着かない・宣言が足りない）。
import { realpathSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { citationError, isMap, loadDecisions, sayWhy, shapeError, unread, waiting } from './web_declared.mjs';
import { exitCode, LINUX, mouseAway, named, OnTop, pickBrowsers, read, runPlan, visit } from './web_run.mjs';
import { tell } from './web_findings.mjs';

const CHECKS=['clipped','occluded','spill','unitWrap','brokenImage','hidden','flash','cancel','gap','overlap'];
const BY_CHECKS = ['clipped', 'occluded'];   // 相手（切った要素・上の要素）がある違反だけ、allow の by を書ける
const TIMED = ['flash', 'cancel'];           // 出るかどうかが時間で変わる。当たらなくても落とさない
const MIN_FRAMES=4;   // 動きの記録がこれより少なければ「見ていない」（stageshow の判定に倣う）

// ページの中に入れる記録係と、見えているかの測り方。読み込みの最初から動く
// （ブラウザの点検 web_browser_check.mjs も、JavaScript を無効にした画面でこれを使う・#217）
export const INIT = () => {
  const S = window.__hr = {cancels: [], frames: 0, flashes: [], sampling: true, lastMut: performance.now()};
  // **ページの書き換えが止まったか**も見る。タイマーで1字ずつ出す作り（portfolio の reveal.js）は
  // CSS のアニメーションに出てこないので、それだけを待つと出し終わる前に数えてしまう（2026-11-03 実測）
  // 静かになったかは、読み込みが終わってから数える。画像や書体を待つ間は、書き換えが無くても、まだ始まっていない
  addEventListener('load', () => { S.lastMut = performance.now(); }, true);
  // 有限の動きが走り終わり、ページの書き換えが 0.3 秒止まっているか（繰り返し続ける飾りの動きは待たない）
  S.still = () => document.getAnimations().every(a => {
    if (a.playState !== 'running') return true;
    const t = a.effect && a.effect.getComputedTiming ? a.effect.getComputedTiming() : null;
    return t && t.endTime === Infinity;
  }) && performance.now() - S.lastMut > 300;
  new MutationObserver(() => { S.lastMut = performance.now(); })
    .observe(document, {subtree: true, childList: true, attributes: true, characterData: true});
  const desc = el => el.getAttribute && (el.getAttribute('data-layout-id') ? '[data-layout-id="'+el.getAttribute('data-layout-id')+'"]'
    : el.id ? '#'+el.id : el.tagName.toLowerCase() + (el.classList && el.classList.length ? '.'+[...el.classList].join('.') : ''));
  S.desc = desc;
  // 読み込みに失敗した画像。WebKit は complete・naturalWidth の報せ方が Chromium と違うので、失敗の通知でも数える
  S.broken = new WeakSet();
  document.addEventListener('error', e => { if (e.target && e.target.tagName === 'IMG') S.broken.add(e.target); }, true);
  for (const t of ['animationcancel', 'transitioncancel'])
    document.addEventListener(t, e => S.cancels.push({type: t, target: desc(e.target), name: e.animationName || e.propertyName || ''}), true);
  // 閉じた shadow DOM の入れ物。中は shadowRoot からは見えないので、作られたときに控える（中を読んで合否は決めない）
  S.sealed = new Map(); S.sealedMarkup = false;
  const attach = Element.prototype.attachShadow;
  Element.prototype.attachShadow = function attachShadow(init) {
    const root = attach.apply(this, arguments);
    if (init && init.mode === 'closed') S.sealed.set(this, root);
    return root;
  };
  const opacity = el => {
    let o = 1;
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const cs = getComputedStyle(n), f = /(?:^|\s)opacity\(([\d.]+)(%?)\)/.exec(cs.filter ?? '');
      o *= parseFloat(cs.opacity) * (f ? parseFloat(f[1]) / (f[2] ? 100 : 1) : 1);
    }
    return o;
  };
  S.opacity = opacity;
  // 描かれているか。閉じた折りたたみ（details）の中などは、四角を持つのに描かれていない（content-visibility: hidden）。
  // display: contents の要素は自分の箱を持たないので、箱を持つ親で見る
  S.host = el => { while (el.parentElement && getComputedStyle(el).display === 'contents') el = el.parentElement; return el; };
  S.rendered = el => S.host(el).checkVisibility();
  // 違反に数えなかった物を、型ごとに要素の数で数える（同じ要素を、測る時点ごとに数え直さない・#233）
  S.passed = {}; S.passedNames = {}; S.known = new Set(); S.looked = new Set(); S.drew = false;
  const passedSeen = {};
  S.pass = (kind, el, note = '') => {
    const seen = passedSeen[kind] ??= new WeakSet();
    if (!seen.has(el)) { seen.add(el); S.passed[kind] = (S.passed[kind] ?? 0) + 1; }
    (S.passedNames[kind] ??= new Set()).add(S.desc(el) + note);      // 相手が2つあれば、名前も2つ残す
  };
  // その要素の字を切る枠。**自分の枠も入れる**（自分の overflow・行数の指定・1×1px の隠し方は、自分の字を切る・#218）。
  // position: fixed・absolute は、位置の基準にならない祖先には切られない
  S.clippers = el => {
    const out = [], root = getComputedStyle(document.documentElement), own = getComputedStyle(el);
    if (el !== document.body && !['contents', 'inline'].includes(own.display)) out.push({el, cs: own});
    let pos = own.position;
    for (let p = el.parentElement; p && p !== document.documentElement; p = p.parentElement) {
      const cs = getComputedStyle(p);
      const base = cs.transform !== 'none' || cs.filter !== 'none' || cs.perspective !== 'none' || /paint|layout|strict|content/.test(cs.contain);
      if (pos === 'fixed' && !base) continue;
      if (pos === 'absolute' && !base && cs.position === 'static') continue;
      pos = cs.position;
      if (cs.display === 'contents' || cs.display === 'inline') continue;
      // body の overflow は、html に指定が無ければ画面全体に効く（body の枠では切られない）
      if (p === document.body && root.overflowX === 'visible' && root.overflowY === 'visible') continue;
      out.push({el: p, cs});
    }
    return out;
  };
  // 枠の中の、見えている所（枠線の内側）を、画面の上の位置と大きさで返す。拡大・縮小と、180度の回転・裏返し（枠線の左右が入れ替わる）を換算する。
  // 端数の丸めを拡大と読まないよう、大きさの差が1px に満たなければ等倍とする。45度などに傾いた枠は、外接する四角でしか見られない
  S.port = p => {
    const q = p.getBoundingClientRect(), m = onScreen(p), level = m && Math.abs(m[1]) + Math.abs(m[2]) < 1e-3, fx = level && m[0] < 0, fy = level && m[3] < 0;
    const zoom = (now, own) => own && Math.abs(now - own) >= 1 ? now / own : 1, zx = zoom(q.width, p.offsetWidth), zy = zoom(q.height, p.offsetHeight);
    const wide = p.clientWidth * zx, tall = p.clientHeight * zy, l = fx ? q.right - p.clientLeft * zx - wide : q.left + p.clientLeft * zx, t = fy ? q.bottom - p.clientTop * zy - tall : q.top + p.clientTop * zy;
    return {l, t, r: l + wide, b: t + tall, zx, zy, fx, fy};
  };
  // 枠を本当に送れる範囲 [左（上）の端, 右（下）の端]。WebKit は、中央寄せ・右寄せで左や上へはみ出した中身へも送れる（Chromium は送れない）。
  // 計算では決められないので、送ってみて元に戻す
  const travel = (p, side) => {
    const was = [p.scrollLeft, p.scrollTop], key = side === 'x' ? 'scrollLeft' : 'scrollTop', go = n => { p.scrollTo({left: was[0], top: was[1], [side === 'x' ? 'left' : 'top']: n, behavior: 'instant'}); return p[key]; };
    try { return [go(-1e7), go(1e7)]; } finally { p.scrollTo({left: was[0], top: was[1], behavior: 'instant'}); }
  };
  // スクロールする枠の中の1行（字の塗られる範囲 k）が、**人がスクロールすれば読めるか**（#233）。読めないなら、その枠を返す。
  // 動かせる範囲で、字の高さが枠に入り、行の左端と右端のどちらにも届くこと。潰れた枠・動かしても届かない位置は読めない
  S.stuck = (el, k) => {
    let {l, t, r, b} = k;
    for (const {el: p, cs} of S.clippers(el)) {
      const sx = ['auto', 'scroll'].includes(cs.overflowX), sy = ['auto', 'scroll'].includes(cs.overflowY);
      if (!sx && !sy) continue;
      const v = S.port(p), {zx, zy, fx, fy} = v;
      // 180度回した枠・裏返した枠は、向きを戻してから比べる（送る向きが、画面の上では逆になる）
      const turn = () => { for (const k of [v, now]) { if (fx) [k.l, k.r] = [-k.r, -k.l]; if (fy) [k.t, k.b] = [-k.b, -k.t]; } }, now = {l, t, r, b};
      turn(); ({l, t, r, b} = now);
      const flex = /flex/.test(cs.display) ? cs.flexDirection : '';
      // 残りの動かせる距離 [戻る, 進む]。右から並べる枠は、位置が負の向きに進む
      const room = (at, most, minus, z) => (minus || at < 0 ? [-most - at, -at] : [-at, most - at]).map(n => n * z);
      let y = room(p.scrollTop, Math.max(0, p.scrollHeight - p.clientHeight), flex === 'column-reverse', zy);
      let x = room(p.scrollLeft, Math.max(0, p.scrollWidth - p.clientWidth), (cs.direction === 'rtl') !== (flex === 'row-reverse'), zx);
      const slack = Math.max(1, 0.15 * (b - t)) / 2;       // 上下で合わせて、字の高さの15%まで
      // 縦: 字の全部の高さが入る位置があるか
      const span = () => [Math.max(y[0], b - v.b - slack), Math.min(y[1], t - v.t + slack)], low = () => { const [a, z] = span(); return sy && a > z + 0.5; };
      // 横: 左端が見える位置と、右端が見える位置の両方があるか。枠の幅は、1字ぶんより広いこと
      const side = () => sx && (l - v.l < x[0] - 1 || r - v.r > x[1] + 1);
      // 届かないと言う前に、本当に送れる範囲で確かめる
      if (low()) { y = travel(p, 'y').map(n => (n - p.scrollTop) * zy); if (low()) return p; }
      if (sx && v.r - v.l < Math.min(r - l, b - t) - 1) return p;
      if (side()) { x = travel(p, 'x').map(n => (n - p.scrollLeft) * zx); if (side()) return p; }
      const [y0, y1] = span();
      const near = (lo, hi) => Math.min(hi, Math.max(lo, 0)), my = sy ? near(y0, y1) : 0, mx = sx ? near(x[0], Math.max(x[0], Math.min(x[1], l - v.l))) : 0;
      Object.assign(now, {t: Math.max(v.t, t - my), b: Math.min(v.b, b - my), l: Math.max(v.l, l - mx)});
      now.r = Math.min(v.r, Math.max(now.l + 1, r - mx));
      turn(); ({l, t, r, b} = now);
    }
    return null;
  };
  // 上に重なった要素が、その点に何かを塗っているか（#233）
  const alpha = color => {
    const m = /^rgba?\(([^)]+)\)$/.exec(color);
    if (m) { const v = m[1].split(/[ ,/]+/).filter(Boolean); return v.length > 3 ? parseFloat(v[3]) / (v[3].endsWith('%') ? 100 : 1) : 1; }
    const s = /\/\s*([\d.]+)(%?)\s*\)$/.exec(color);
    return color === 'transparent' ? 0 : s ? parseFloat(s[1]) / (s[2] ? 100 : 1) : 1;
  };
  const back = cs => cs.backgroundImage !== 'none' || (cs.backdropFilter && cs.backdropFilter !== 'none') ? 2 : alpha(cs.backgroundColor);
  // 枠線・枠線の画像・内側の影が、その点を塗っているか。k は箱（border box）の四辺
  const edge = (cs, k, x, y) => {
    let v = 0;
    const w = {t: parseFloat(cs.borderTopWidth) || 0, r: parseFloat(cs.borderRightWidth) || 0, b: parseFloat(cs.borderBottomWidth) || 0, l: parseFloat(cs.borderLeftWidth) || 0};
    const image = cs.borderImageSource && cs.borderImageSource !== 'none';
    for (const [on, color] of [[w.t && y <= k.t + w.t, cs.borderTopColor], [w.r && x >= k.r - w.r, cs.borderRightColor], [w.b && y >= k.b - w.b, cs.borderBottomColor], [w.l && x <= k.l + w.l, cs.borderLeftColor]])
      if (on) v = Math.max(v, image ? 2 : alpha(color));
    // 箱の内側に引いた線（outline-offset が負）。箱の外の線は、当たり判定に出ないので見られない
    const line = parseFloat(cs.outlineWidth) || 0, deep = -(parseFloat(cs.outlineOffset) || 0), inside = Math.min(x - k.l, k.r - x, y - k.t, k.b - y);
    if (cs.outlineStyle !== 'none' && line > 0 && inside >= deep - line && inside <= deep) v = Math.max(v, alpha(cs.outlineColor));
    for (const one of (cs.boxShadow ?? 'none').split(/,(?![^(]*\))/)) {
      if (!/\binset\b/.test(one)) continue;
      const color = /[a-z-]+\([^)]*\)/.exec(one)?.[0] ?? '', [dx = 0, dy = 0, blur = 0, spread = 0] = (one.replace(color, '').match(/-?[\d.]+px/g) ?? []).map(parseFloat);
      // 影の内側のふち（塗られない穴）から、点がどれだけ外にあるか。ぼかしの分は、ふちで半分の濃さになる
      const far = Math.max(k.l + w.l + spread + dx - x, x - (k.r - w.r - spread + dx), k.t + w.t + spread + dy - y, y - (k.b - w.b - spread + dy));
      v = Math.max(v, alpha(color) * (blur > 0 ? Math.min(1, Math.max(0, 0.5 + far / blur)) : far > 0 ? 1 : 0));
    }
    return v;
  };
  const box = el => { const q = el.getBoundingClientRect(); return {l: q.left, t: q.top, r: q.right, b: q.bottom}; };
  // 字の色の濃さ。背景を字の形に抜いた物（background-clip: text）は塗っているとする
  const inkAlpha = cs => (cs.webkitBackgroundClip === 'text' || cs.backgroundClip === 'text') ? 1 : alpha(cs.webkitTextFillColor || cs.color);
  S.inkAlpha = inkAlpha;
  // 疑似要素。**その点に本当にあるか**は、疑似要素だけを押せるようにして当たり判定で測る（箱の位置は読めないため）
  const drawn = ps => !['none', 'normal'].includes(ps.content) && ps.display !== 'none' && ps.visibility !== 'hidden' && parseFloat(ps.opacity) >= 0.05;
  const words = ps => drawn(ps) && !/^(?:"\s*"|''|url\(.*\)|.*-gradient\(.*\))$/.test(ps.content);
  const only = (el, pseudo, fn) => {
    el.setAttribute('data-hr-only', pseudo);
    try { return fn(); } finally { el.removeAttribute('data-hr-only'); }
  };
  // 行の中の要素が、z-index で背景の後ろに入っていれば、後ろへ下げた要素（自分か、行の中の親）
  const sunk = el => { for (let n = el; n; n = n.parentElement) { const cs = getComputedStyle(n); if (cs.display !== 'inline') return null; if (cs.position !== 'static' && parseInt(cs.zIndex) < 0) return n; } return null; };
  // 祖先 h が、その点で字の持ち主 el より上に当たるか
  const onTop = (h, el, x, y) => {
    // WebKit は、行の中の要素が背景の後ろにあると、前と後ろの2か所に返す。後ろにもあれば、h のほうが上。
    // 後ろの所は、字を持つ要素ではなく、後ろへ下げた親の名前で返ることがある
    const all = document.elementsFromPoint(x, y), i = all.indexOf(h), root = sunk(el);
    return i >= 0 && all.slice(i + 1).some(n => n === el || el.contains(n) || (n === root && !root.contains(h)));
  };
  // 祖先が字の上に当たっても、疑似要素（押したときの色を出す透明な層など）だけが上で、箱そのものは字の後ろのことがある
  const behind = (h, el, x, y) => h.contains(el) && !only(h, 'self', () => onTop(h, el, x, y));
  // SVG の図形が、その点に塗っている濃さ。透明な塗り（当たり判定を広げるための四角など）は塗りに数えない
  const shape = (el, cs, x, y) => {
    const ink = (v, o) => v === 'none' ? 0 : (/^url/.test(v) ? 1 : alpha(v)) * parseFloat(o || 1);
    const fill = ink(cs.fill, cs.fillOpacity), stroke = parseFloat(cs.strokeWidth) > 0 ? ink(cs.stroke, cs.strokeOpacity) : 0;
    if (!el.isPointInFill || !el.getScreenCTM) return 2;
    if ((fill >= 0.05) === (stroke >= 0.05) || cs.stroke === 'none' || cs.fill === 'none') return Math.max(fill, stroke);
    // 塗りと線の片方だけが透明なら、その点がどちらの上かで決める
    const m = el.getScreenCTM(), p = el.ownerSVGElement?.createSVGPoint();
    if (!m || !p) return 2;
    p.x = x; p.y = y;
    const q = p.matrixTransform(m.inverse());
    return Math.max(el.isPointInFill(q) ? fill : 0, el.isPointInStroke(q) ? stroke : 0);
  };
  // 返す値: 0 塗っていない・0〜1 塗りの濃さ・2 画像など、濃さを決められない塗り
  // text は、el の中の字（el は字の祖先）。疑似要素は、字より上に出ている物だけを数える。
  // rear なら、上に出ているのは疑似要素だけで、箱の背景や枠線は字の後ろなので数えない
  S.paint = (el, x, y, text = null, rear = false) => {
    const o = opacity(el);
    if (o < 0.05) return 0;
    const cs = getComputedStyle(el), tag = el.tagName.toLowerCase();
    if (cs.visibility === 'hidden') return 0;
    if (['img', 'video', 'canvas', 'iframe', 'object', 'embed'].includes(tag)) return 2;
    if (el.namespaceURI === 'http://www.w3.org/2000/svg' && tag !== 'svg') return shape(el, cs, x, y) === 2 ? 2 : shape(el, cs, x, y) * o;
    const k = box(el);
    let v = !rear && x >= k.l && x <= k.r && y >= k.t && y <= k.b ? Math.max(back(cs), edge(cs, k, x, y)) : 0;
    for (const pseudo of ['before', 'after']) {
      const ps = getComputedStyle(el, '::' + pseudo);
      if (!drawn(ps)) continue;
      // 枠線と影は、位置が分からないので、字を覆える太さ（6px 以上）があるときだけ塗りに数える
      const thick = ['Top', 'Right', 'Bottom', 'Left'].some(s => parseFloat(ps[`border${s}Width`]) >= 6 && alpha(ps[`border${s}Color`]) > 0)
        // 中身の大きさが無い疑似要素は、線そのもの。細くても、当たった点は線の上にある
        || ['Top', 'Right', 'Bottom', 'Left'].some(s => parseFloat(ps[`border${s}Width`]) >= 1 && alpha(ps[`border${s}Color`]) > 0) && (parseFloat(ps.height) < 2 || parseFloat(ps.width) < 2)
        || /inset/.test(ps.boxShadow ?? '') && (ps.boxShadow.match(/-?[\d.]+px/g) ?? []).some(n => Math.abs(parseFloat(n)) >= 6);
      const p = Math.max(words(ps) ? inkAlpha(ps) : 0, /^url\(|-gradient\(/.test(ps.content) ? 2 : 0, back(ps), thick ? 1 : 0);
      if (p > 0 && only(el, pseudo, () => text ? onTop(el, text, x, y) : document.elementsFromPoint(x, y).includes(el))) v = Math.max(v, p === 2 ? 2 : p * parseFloat(ps.opacity));
    }
    if (rear) return v === 2 ? 2 : v * o;
    if (['input', 'textarea', 'select', 'button', 'progress', 'meter'].includes(tag)) {
      const texty = tag === 'textarea' || (tag === 'input' && !['checkbox', 'radio', 'range', 'color', 'file', 'button', 'submit', 'reset', 'image'].includes(el.type));
      if (texty) { if (el.value || el.placeholder) v = 2; }
      else if (cs.appearance !== 'none' && !(tag === 'button' && !v)) v = 2;
      else if (tag === 'select' || (tag === 'input' && el.value && ['button', 'submit', 'reset'].includes(el.type))) v = 2;
    }
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || !n.textContent.trim()) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      const upright = cs.writingMode !== 'horizontal-tb';    // 縦書きは、列の箱ではなく字の幅で見る（となりの列の箱が重なるため）
      if ([...range.getClientRects()].map(q => upright ? S.ink(n, cs, q) : {l: q.left, t: q.top, r: q.right, b: q.bottom}).some(q => x >= q.l && x <= q.r && y >= q.t && y <= q.b)) v = Math.max(v, inkAlpha(cs));
    }
    return v === 2 ? 2 : v * o;
  };
  // shadow DOM の中の要素が、その点に塗っている濃さ（中は、外からの当たり判定には出てこない）
  S.shadow = (h, x, y) => {
    if (!h.shadowRoot) return 0;
    const v = Math.max(0, ...h.shadowRoot.elementsFromPoint(x, y).filter(n => n.getRootNode() === h.shadowRoot).map(n => Math.max(S.paint(n, x, y), S.shadow(n, x, y))));
    return v === 2 ? (opacity(h) < 0.05 ? 0 : 2) : v * opacity(h);
  };
  // HTML に書いた閉じた shadow DOM は、作られたことが分からない。その書き方がある画面でだけ、中身が無いのに大きさのある入れ物を疑う
  const maybeSealed = h => S.sealedMarkup && !h.shadowRoot && /^(?:article|aside|blockquote|div|footer|h[1-6]|header|main|nav|p|section|span)$|-/.test(h.localName)
    && ![...h.childNodes].some(n => n.nodeType === 1 ? n.getClientRects().length : n.nodeType === 3 && n.textContent.trim());
  // 押せない閉じた部品（知らせの入れ物など、画面の全部を覆う物）は、その場所に中の物があるときだけ数える。
  // 中の物が塗っているかは決めない。箱・字・箱の外の線・影のどれかがかかりうるなら「ある」とする
  // 中の物の位置は点によらないので、1回だけ調べて使い回す（札150枚 × 中の物600個で約48秒かかっていた・#253）。当たり判定のあいだは
  // 画面を動かさないので変わらない。始めるとき・スクロールしたときに忘れる（S.forget）
  let held = new Map();
  S.forget = () => { held = new Map(); };
  const holds = root => {
    if (held.has(root)) return held.get(root);
    const out = {always: false, boxes: [], deep: []}, add = (q, more = 0) => { if (q.width + more > 0 && q.height + more > 0) out.boxes.push([q.left - more, q.top - more, q.right + more, q.bottom + more]); };
    held.set(root, out);
    const spread = cs => (cs.outlineStyle === 'none' ? 0 : num(cs.outlineWidth) + Math.abs(num(cs.outlineOffset))) + num(cs.strokeWidth)
      + [cs.boxShadow, cs.textShadow, cs.filter].reduce((n, v) => n + (v && v !== 'none' ? (v.match(/-?[\d.]+px/g) ?? []).reduce((a, b) => a + Math.abs(num(b)), 0) * 2 : 0), 0);
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.nodeType === 3) {
        if (!n.textContent.trim() || /^(?:style|script|template)$/.test(n.parentElement?.localName ?? '')) continue;
        const range = document.createRange(); range.selectNodeContents(n);
        for (const q of range.getClientRects()) add(q);
        continue;
      }
      if (!n.getClientRects().length) continue;
      // 変形した親の中では、線や影も伸びる。疑似要素の線と影は位置を読めないので、あれば「ある」とする
      const more = spread(getComputedStyle(n));
      if ((more && tilted(n)) || ['::before', '::after'].some(p => { const ps = getComputedStyle(n, p); return drawn(ps) && spread(ps); })) { out.always = true; break; }
      if (more) { const q = n.getBoundingClientRect(); add(q, more * Math.max(1, n.offsetWidth ? q.width / n.offsetWidth : 1)); }
      const deep = n.shadowRoot ?? S.sealed.get(n);
      if (deep) out.deep.push(deep);
    }
    return out;
  };
  const heldAt = (root, x, y) => {
    if (root.elementsFromPoint(x, y).some(n => n.getRootNode() === root)) return true;     // 疑似要素も、持ち主の名前で当たる
    const {always, boxes, deep} = holds(root);
    return always || boxes.some(([l, t, r, b]) => x >= l && x <= r && y >= t && y <= b) || deep.some(one => heldAt(one, x, y));
  };
  // 字の上に、中を見られない物があれば、その入れ物。外から見える入れ物（一番外の host）の名前で返す
  const sealedOver = (el, k, skip) => {
    const known = [...S.sealed.keys()].filter(h => h.isConnected && opacity(h) >= 0.05), out = new Set();
    if (!known.length && !S.sealedMarkup) return out;
    const outer = h => { while (h.getRootNode().host) h = h.getRootNode().host; return h; }, hosts = known.map(h => [h, outer(h)]);
    const w = k.r - k.l, h = k.b - k.t, n = v => Math.min(60, Math.max(3, Math.ceil(v / 6))), [cols, rows] = [n(w), n(h)];
    for (let i = 0; i < cols; i++) for (let j = 0; j < rows; j++) {
      const x = k.l + (w * (i + 0.5)) / cols, y = k.t + (h * (j + 0.5)) / rows, over = S.over(el, x, y, skip);
      if (!over.length) continue;
      for (const [one, top] of hosts) if (!out.has(top) && !skip(one) && over.includes(top) && (one === top || one.getRootNode().elementsFromPoint(x, y).includes(one)) && (!S.unpressable?.has(one) || heldAt(S.sealed.get(one), x, y))) out.add(top);
      for (const one of over) if (!out.has(one) && maybeSealed(one) && opacity(one) >= 0.05) out.add(one);
    }
    return out;
  };
  // 縦書きの字の列が、行の真ん中からどれだけ右（負なら左）へずれて描かれているか。字は箱の真ん中に描かれるので（2026-12-26 に画素で実測）、
  // 行の真ん中との差がずれになる。行の真ん中は、行の高さがそろった段落でだけ計算できる。分からなければ null
  const lean = (el, mid, zoom, most) => {
    while (el.parentElement && getComputedStyle(el).display === 'inline') el = el.parentElement;
    const cs = getComputedStyle(el), line = parseFloat(cs.lineHeight) * zoom, q = el.getBoundingClientRect();
    if (!(line > 0) || !/^vertical/.test(cs.writingMode)) return null;
    const from = cs.writingMode === 'vertical-lr' ? q.left + (parseFloat(cs.borderLeftWidth) + parseFloat(cs.paddingLeft)) * zoom : q.right - (parseFloat(cs.borderRightWidth) + parseFloat(cs.paddingRight)) * zoom;
    const at = Math.abs(mid - from) / line - 0.5, off = (at - Math.round(at)) * line * (cs.writingMode === 'vertical-lr' ? 1 : -1);
    return Math.abs(off) <= most + 0.3 * zoom ? off : null;
  };
  // 行の箱のうち、字が実際に塗られる高さ。行の箱は字より高いので、そのまま比べると上下に並んだ行まで重なりに数える
  let brush = null;
  S.ink = (node, cs, q) => {
    const all = {l: q.left, t: q.top, r: q.right, b: q.bottom};
    if (cs.writingMode !== 'horizontal-tb') {
      // 縦書きの字は、列の中心に、字の大きさの幅で描かれる。列の箱は書体の上下の余白の分だけ広く、行の高さ1の正しい列どうしでも重なる
      const em = parseFloat(cs.fontSize) * (node.parentElement.offsetWidth ? node.parentElement.getBoundingClientRect().width / node.parentElement.offsetWidth : 1), mid = (q.left + q.right) / 2;
      const half = Math.min(q.width, em > 0 ? em : q.width) / 2;
      // Chromium は、書体の上下の合計を整数にした箱を、整数の位置に置く。行の幅との差が割り切れないと、箱だけが字の列から
      // 最大 0.75px ずれる（2026-12-25 に6書体 × 6つの大きさ × 5つの行の高さで実測）。その分は、端が分からないとする
      const zoom = em > 0 ? em / parseFloat(cs.fontSize) : 1, wide = q.width / zoom, odd = (wide - parseFloat(cs.lineHeight)) / 2;
      const slip = Math.abs(wide - Math.round(wide)) < 0.01 && Math.abs(odd - Math.round(odd)) > 0.01 ? 0.75 * zoom : 0;
      return {...all, l: mid - half, r: mid + half, size: half * 2, slip, lean: slip ? lean(node.parentElement, mid, zoom, slip) : 0};
    }
    brush ??= document.createElement('canvas').getContext('2d');
    brush.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
    const m = brush.measureText(node.textContent.trim()), full = m.fontBoundingBoxAscent + m.fontBoundingBoxDescent;
    if (!(full > 0)) return all;
    const at = d => q.top + (q.height * d) / full;
    return {...all, base: at(m.fontBoundingBoxAscent), t: at(m.fontBoundingBoxAscent - m.actualBoundingBoxAscent), b: at(m.fontBoundingBoxAscent + m.actualBoundingBoxDescent)};
  };
  // 枠に切られた残り。切られて塗られない所は重ならない
  const clip = S.clip = (k, el) => {
    for (const {el: p, cs} of S.clippers(el)) {
      const v = S.port(p);
      if (cs.overflowX !== 'visible') { k.l = Math.max(k.l, v.l); k.r = Math.min(k.r, v.r); }
      if (cs.overflowY !== 'visible') { k.t = Math.max(k.t, v.t); k.b = Math.min(k.b, v.b); }
    }
    return k;
  };
  // 細い線で描かれる物の一覧: SVG の図形・枠線・細い棒（疑似要素と、開いた shadow DOM の中も）
  const SIDES = ['Top', 'Right', 'Bottom', 'Left'], num = v => parseFloat(v) || 0;
  const outlines = () => {
    const list = [], put = t => { const {k} = t; if (k.r > 0 && k.b > 0 && k.l < innerWidth && k.t < innerHeight) list.push(t); };
    const walk = (nodes, root, host, o) => {
      for (const el of nodes) {
        const cs = getComputedStyle(el), svg = el.namespaceURI === 'http://www.w3.org/2000/svg';
        if (el.shadowRoot) walk(el.shadowRoot.querySelectorAll('*'), el.shadowRoot, host ?? el, o * opacity(el));
        const outer = host ?? el, q = el.getBoundingClientRect();
        if (svg && el.matches('path, line, polyline, polygon, rect, circle, ellipse, use')) {
          // 線の太さの分は、当たり判定で確かめるので、箱は少し広く取ってよい
          const wide = num(cs.strokeWidth);
          if ((q.width || q.height) && cs.visibility !== 'hidden' && opacity(el) * o >= 0.05) put({el, host: outer, root, thin: 1e9, alpha: (x, y) => { const v = S.paint(el, x, y); return v === 2 ? (o < 0.05 ? 0 : 2) : v * o; }, k: {l: q.left - wide, t: q.top - wide, r: q.right + wide, b: q.bottom + wide}});
        }
        if (svg && (el.ownerSVGElement || el.tagName !== 'svg')) continue;
        if (cs.visibility !== 'hidden') line(el, null, cs, q, {root, host: outer, o: o * opacity(el)}, put);
        for (const pseudo of ['before', 'after']) { const ps = getComputedStyle(el, '::' + pseudo); if (drawn(ps)) line(el, pseudo, ps, q, {root, host: outer, o: o * opacity(el) * num(ps.opacity)}, put); }
      }
    };
    walk(document.body.querySelectorAll('*'), null, null, 1);
    return list;
  };
  // 1つの箱の、枠線と細い塗りを一覧に足す
  const line = (el, pseudo, cs, q, {root, host, o}, put) => {
    if (o < 0.05 || cs.display === 'contents') return;
    const w = SIDES.map(s => num(cs[`border${s}Width`])), image = cs.borderImageSource && cs.borderImageSource !== 'none';
    const ink = SIDES.map((s, i) => w[i] > 0 ? (image ? 2 : alpha(cs[`border${s}Color`]) * o) : 0), fill = back(cs);
    const [bt, br, bb, bl] = w, border = ink.some(a => a >= 0.05);
    // 箱の外・内に引いた線（outline）と、ぼかしの無い影の線。[箱の辺から外への広がり, 内側のふち, 濃さ, ずれ]
    const shells = [], ow = cs.outlineStyle === 'none' ? 0 : num(cs.outlineWidth), gap = num(cs.outlineOffset);
    if (ow) shells.push([gap + ow, gap, alpha(cs.outlineColor) * o, 0, 0]);
    for (const one of (cs.boxShadow ?? 'none').split(/,(?![^(]*\))/)) {
      const color = /[a-z-]+\([^)]*\)/.exec(one)?.[0] ?? '', [x = 0, y = 0, blur = 0, spread = 0] = (one.replace(color, '').match(/-?[\d.]+px/g) ?? []).map(parseFloat), most = Math.max(0, ...w);
      if (spread <= 0 || (!/\binset\b/.test(one) && (blur > 1 || (cs.position === 'static' && cs.transform === 'none')))) continue;
      shells.push(/\binset\b/.test(one) ? [-most, -most - spread, alpha(color) * o * (blur ? 0.5 : 1), 0, 0] : [spread, 0, alpha(color) * o, x, y]);
    }
    if (!border && fill < 0.05 && !shells.some(a => a[2] >= 0.05)) return;
    const whole = cs.boxSizing === 'border-box', W = num(cs.width) + (whole ? 0 : num(cs.paddingLeft) + num(cs.paddingRight) + bl + br), H = num(cs.height) + (whole ? 0 : num(cs.paddingTop) + num(cs.paddingBottom) + bt + bb);
    const thin = Math.min(W, H), base = {el, pseudo, host, root, cut: cs.clipPath !== 'none', k: pseudo ? reach(el, cs, W, H) : {l: q.left, t: q.top, r: q.right, b: q.bottom}};
    if (cs.display !== 'inline' || pseudo) for (const [out, inn, a, x, y] of shells) if (a >= 0.05 && W + 2 * out > 0 && H + 2 * out > 0) {
      const z = pseudo ? stretch(onScreen(el) ?? [4, 0, 0, 4]) : !el.offsetWidth ? 1 : Math.max(1, q.width / el.offsetWidth), more = (Math.max(0, out) + Math.abs(x) + Math.abs(y)) * 1.5 * z, origin = cs.transformOrigin.split(' ').map(num);
      const grow = n => `${cs.transform === 'none' ? '' : cs.transform} translate(${x + W / 2 - origin[0]}px, ${y + H / 2 - origin[1]}px) scale(${Math.max(0, W + 2 * n) / W}, ${Math.max(0, H + 2 * n) / H}) translate(${origin[0] - W / 2}px, ${origin[1] - H / 2}px)`;
      put({...base, thin: Math.max(1, (out - inn) / 2), shell: [grow(out), W + 2 * inn > 0 && H + 2 * inn > 0 ? grow(inn) : null], alpha: () => a, bar: true, k: {l: base.k.l - more, t: base.k.t - more, r: base.k.r + more, b: base.k.b + more}});
    }
    // 行の中の箱（display: inline）は、行ごとに分かれるので切り抜けない。行ごとの辺を計算で見る
    if (cs.display === 'inline' && !pseudo) { if (border && el.getClientRects().length) put({...base, thin: 1, alpha: strips(el, w, ink), bar: true}); return; }
    // 自分の親の字と同じ流れに並ぶ疑似要素（見出しの前の印など）は、字に重ならない
    if (pseudo && cs.position === 'static' && cs.transform === 'none' && cs.translate === 'none' && SIDES.every(s => num(cs[`margin${s}`]) >= 0)) base.flow = true;
    if (fill >= 0.05 && thin > 0 && thin < 12) { const v = fill === 2 ? 2 : fill * o; put({...base, thin: Math.max(1, thin / 2), alpha: () => v, bar: true}); }
    if (!border) return;
    // 角の丸み。大きすぎる丸みは、CSS の決まりどおりに全部を同じ割合で縮める
    const R = ['TopLeft', 'TopRight', 'BottomRight', 'BottomLeft'].map(c => { const v = cs[`border${c}Radius`].split(' '); return [v[0], v[1] ?? v[0]].map((n, i) => n.endsWith('%') ? num(n) / 100 * (i ? H : W) : num(n)); });
    const f = Math.min(1, ...[[W, R[0][0] + R[1][0]], [W, R[3][0] + R[2][0]], [H, R[0][1] + R[3][1]], [H, R[1][1] + R[2][1]]].map(([len, sum]) => sum > 0 ? len / sum : 1));
    const inR = [[bl, bt], [br, bt], [br, bb], [bl, bb]].map(([x, y], i) => [Math.max(0, R[i][0] * f - x), Math.max(0, R[i][1] * f - y)]), px = list => list.map(n => n + 'px').join(' ');
    // 1辺の範囲。となりの辺との境は、外の角と内の角を結ぶ線
    const part = i => {
      const deep = Math.min(i % 2 ? W : H, w[(i + 1) % 4] + w[(i + 3) % 4] > 0 ? (i % 2 ? H : W) * w[i] / (w[(i + 1) % 4] + w[(i + 3) % 4]) : Infinity), at = n => w[n] / w[i] * deep;
      return [[[0, 0], [W, 0], [W - at(1), deep], [at(3), deep]], [[W, 0], [W, H], [W - deep, H - at(2)], [W - deep, at(0)]], [[0, H], [W, H], [W - at(1), H - deep], [at(3), H - deep]], [[0, 0], [0, H], [deep, H - at(2)], [deep, at(0)]]][i];
    };
    const same = ink.every((a, i) => !w[i] || a === Math.max(...ink));
    put({...base, thin: Math.max(1, Math.min(...w.filter(Boolean)) / 2), inner: `inset(${px(w)} round ${px(inR.map(r => r[0]))} / ${px(inR.map(r => r[1]))})`,
      sides: same ? [{path: 'none', a: Math.max(...ink)}] : [0, 1, 2, 3].filter(i => ink[i] >= 0.05).map(i => ({path: `polygon(${part(i).map(px).join(', ')})`, a: ink[i]}))});
  };
  // 描かれる順での親。差し込んだ要素（slot）の親は、shadow DOM の中の入れ物
  const above = n => n.assignedSlot ?? n.parentElement ?? n.getRootNode().host ?? null;
  // 傾けたか裏返した祖先がいるか（四角のままの計算が使えるか）
  const tilted = el => { for (let n = el; n?.nodeType === 1; n = above(n)) { const cs = getComputedStyle(n), m = /^matrix\(([^)]+)\)$/.exec(cs.transform)?.[1].split(',').map(Number); if ((cs.transform !== 'none' && !(m && m[0] > 0 && m[3] > 0 && Math.abs(m[1]) + Math.abs(m[2]) < 1e-3)) || cs.rotate !== 'none' || /-/.test(cs.scale ?? '')) return true; } return false; };
  // 行の中の箱の枠線。行ごとの四角の辺を見る。傾いていれば辺を決められないので、箱の全部を線とする
  const strips = (el, [bt, br, bb, bl], ink) => {
    const most = Math.max(...ink), list = [...el.getClientRects()], last = list.length - 1;
    if (tilted(el)) return () => most;
    return (x, y) => Math.max(0, ...list.map((q, i) => x < q.left || x > q.right || y < q.top || y > q.bottom ? 0 : Math.max(y <= q.top + bt ? ink[0] : 0, i === last && x >= q.right - br ? ink[1] : 0, y >= q.bottom - bb ? ink[2] : 0, !i && x <= q.left + bl ? ink[3] : 0)));
  };
  // 位置の基準になる親か（position: absolute の子の）。2026-12-24 に Chromium と WebKit で実測した一覧。
  // container-type・contain: size は基準にならない（版で変わったら、試験「疑似要素の基準の親」が落ちる）
  const anchors = cs => {
    const set = (v, off = 'none') => v !== undefined && v !== '' && v !== off;
    if (cs.display === 'contents') return false;
    // will-change は名前をそのまま比べる。似ているだけの名前（scroll-position・transform-origin・offset-position など）は、基準になる物とならない物があるので決められない
    const hint = (cs.willChange ?? '').split(',').map(n => n.trim());
    // 表の行には、contain・content-visibility が効かず、will-change の扱いも分かれる
    if (/^table-(?!cell|caption)/.test(cs.display)) return cs.position !== 'static' || (['transform', 'translate', 'scale', 'rotate', 'perspective', 'filter', 'backdropFilter', 'webkitBackdropFilter', 'offsetPath'].some(n => set(cs[n]))
      || set(cs.transformStyle, 'flat') || set(cs.contain) || set(cs.contentVisibility, 'visible') || set(cs.willChange, 'auto') ? null : false);
    // 行の中の箱には、変形も contain も効かない。will-change の扱いは Chromium と WebKit で違うので「決められない」（null）
    if (cs.display === 'inline') return cs.position !== 'static' || ['filter', 'backdropFilter', 'webkitBackdropFilter'].some(n => set(cs[n])) || (/\b(?:filter|backdrop-filter|position)\b/.test(cs.willChange ?? '') ? null : false);
    if (cs.position !== 'static' || ['transform', 'translate', 'scale', 'rotate', 'perspective', 'filter', 'backdropFilter', 'webkitBackdropFilter', 'offsetPath'].some(n => set(cs[n])) || set(cs.transformStyle, 'flat')) return true;
    if (/paint|layout|strict|content/.test(cs.contain) || set(cs.contentVisibility, 'visible')) return true;
    if (hint.some(n => /^(?:transform|translate|scale|rotate|perspective|filter|backdrop-filter|contain|position|transform-style|offset-path)$/.test(n))) return true;
    return hint.some(n => /transform|translate|scale|rotate|perspective|filter|contain|position|offset|visibility/.test(n)) ? null : false;
  };
  // 平面の変形（拡大・回転・裏返し・zoom）を [a, b, c, d] で返す。立体の変形と offset-path は決められない（null）
  const mul = (p, q) => [p[0] * q[0] + p[2] * q[1], p[1] * q[0] + p[3] * q[1], p[0] * q[2] + p[2] * q[3], p[1] * q[2] + p[3] * q[3]];
  const flat = cs => {
    if (cs.display === 'inline' || cs.display === 'contents') return {map: [1, 0, 0, 1], move: [0, 0]};     // 変形は効かない
    const m = cs.transform === 'none' ? [1, 0, 0, 1, 0, 0] : /^matrix\(([^)]+)\)$/.exec(cs.transform)?.[1].split(',').map(Number);
    const turn = (cs.rotate ?? 'none') === 'none' ? 0 : /^-?[\d.e-]+deg$/.test(cs.rotate) ? num(cs.rotate) * Math.PI / 180 : NaN;
    const size = (cs.scale ?? 'none') === 'none' ? [1, 1] : cs.scale.split(' ').map(Number);
    if (!m || Number.isNaN(turn) || size.length > 2 || (cs.offsetPath ?? 'none') !== 'none') return null;
    const own = mul([Math.cos(turn), Math.sin(turn), -Math.sin(turn), Math.cos(turn)], [size[0], 0, 0, size[1] ?? size[0]]);
    return {map: mul(own, m), move: [own[0] * m[4] + own[2] * m[5], own[1] * m[4] + own[3] * m[5]]};
  };
  // その要素の中の長さと向きが、画面の上でどうなるか（祖先の変形を全部合わせる）
  const onScreen = el => {
    let all = [1, 0, 0, 1];
    for (let n = el; n?.nodeType === 1; n = above(n)) { const cs = getComputedStyle(n), one = flat(cs); if (!one) return null; all = mul(one.map.map(v => v * (num(cs.zoom) || 1)), all); }
    return all;
  };
  // 変形で、長さがいちばん伸びる倍率
  const stretch = ([a, b, c, d]) => Math.sqrt((a * a + b * b + c * c + d * d + Math.hypot(a * a + b * b - c * c - d * d, 2 * (a * c + b * d))) / 2);
  // 疑似要素の範囲（本当にあるかは当たり判定で決める）。位置を計算できなければ画面の全部
  const reach = (el, cs, W, H) => {
    const all = {l: 0, t: 0, r: innerWidth, b: innerHeight}, own = flat(cs);
    if (!own || cs.position === 'fixed') return all;
    // 変形したあとの、中心のずれ
    const o = cs.transformOrigin.split(' ').map(num), ox = o[0] - W / 2, oy = o[1] - H / 2, [a, b, c, d] = own.map;
    const [tx = 0, ty = 0] = (cs.translate ?? 'none') === 'none' ? [] : cs.translate.split(' ').map((v, i) => num(v) * (v.endsWith('%') ? (i ? H : W) / 100 : 1));
    if (/calc/.test(cs.translate ?? '')) return all;
    const sx = own.move[0] + tx + ox - a * ox - c * oy, sy = own.move[1] + ty + oy - b * ox - d * oy;
    const around = (map, cx, cy) => {
      const m = mul(map, own.map), x = Math.abs(m[0]) * W / 2 + Math.abs(m[2]) * H / 2 + 2, y = Math.abs(m[1]) * W / 2 + Math.abs(m[3]) * H / 2 + 2;
      return {l: cx - x, t: cy - y, r: cx + x, b: cy + y};
    };
    // 四角 q のどこかから始まる、としか分からないとき。ずれの全部の長さだけ広げる
    const near = (q, map) => {
      const more = (SIDES.reduce((n, s) => n + Math.abs(num(cs[`margin${s}`])) + Math.abs(num(cs[s.toLowerCase()])), 0) + Math.abs(sx) + Math.abs(sy)) * stretch(map), k = around(map, 0, 0), x = more + (Math.abs(map[0]) * W + Math.abs(map[2]) * H) / 2, y = more + (Math.abs(map[1]) * W + Math.abs(map[3]) * H) / 2;
      return {l: q.left + k.l - x, t: q.top + k.t - y, r: q.right + k.r + x, b: q.bottom + k.b + y};
    };
    if (cs.position !== 'absolute') { const map = onScreen(el); return map && el.getClientRects().length ? near(el.getBoundingClientRect(), map) : all; }
    if (![cs.left, cs.top].every(v => v.endsWith('px'))) return all;
    let p = el;
    while (p) { const base = anchors(getComputedStyle(p)); if (base === null) return all; if (base || p === document.documentElement) break; p = above(p); if (S.sealed.has(p)) return all; }
    // 位置と大きさは、疑似要素の親の拡大（zoom）を除いた値で返る。基準の親との拡大のちがいを掛ける
    let zoom = 1;
    for (let n = el; n && n !== p; n = above(n)) zoom *= num(getComputedStyle(n).zoom) || 1;
    const place = (map, cx, cy) => { const k = around(map.map(v => v * zoom), cx, cy); return {...k, exact: [k.l + 2, k.t + 2, k.r - 2, k.b - 2], step: Math.max(1, stretch(map))}; };
    const map = p && onScreen(p), left = zoom * (num(cs.left) + num(cs.marginLeft) + W / 2 + sx), top = zoom * (num(cs.top) + num(cs.marginTop) + H / 2 + sy);
    if (!map) return all;
    // 親に基準が無ければ、ページの左上が基準
    const html = p === document.documentElement;
    if (html && !anchors(getComputedStyle(p))) return place(map, map[0] * left + map[2] * top - scrollX, map[1] * left + map[3] * top - scrollY);
    const q = p.getBoundingClientRect();
    if (!p.offsetWidth || !p.offsetHeight || getComputedStyle(p).display === 'inline') return near(q, map.map(v => v * zoom));
    // 変形しても、箱の中心は四角の中心のまま。中心からのずれに、変形を掛ける（html のスクロールは、四角の位置にもう入っている）
    // offsetWidth は整数に丸めた値なので、計算済みの大きさで端数を戻す
    const ps = getComputedStyle(p), sides = ps.boxSizing === 'border-box' ? [0, 0] : [['Left', 'Right'], ['Top', 'Bottom']].map(two => two.reduce((n, s) => n + num(ps['padding' + s]) + num(ps[`border${s}Width`]), 0));
    const [pw, ph] = [[p.offsetWidth, num(ps.width) + sides[0]], [p.offsetHeight, num(ps.height) + sides[1]]].map(([whole, fine]) => Math.abs(whole - fine) <= 1 ? fine : whole);
    const x = p.clientLeft - (html ? 0 : p.scrollLeft) + left - pw / 2, y = p.clientTop - (html ? 0 : p.scrollTop) + top - ph / 2;
    return place(map, (q.left + q.right) / 2 + map[0] * x + map[2] * y, (q.top + q.bottom) / 2 + map[1] * x + map[3] * y);
  };
  // 画面に出ている字の全部（1行ずつ）と、字を持つ疑似要素の親
  S.scan = () => {
    const texts = [], marks = [], seen = new Map();
    // shadow DOM の中の字は、外から見える入れ物（一番外の host）の字として見る。中の host の透明さも掛ける
    const nodes = [], walk = (root, host, o) => {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
      for (let n = walker.currentNode; n; n = walker.nextNode()) {
        if (n.nodeType === 3 && n.parentElement) nodes.push([n, host, o]);
        else if (n.nodeType === 1 && n.shadowRoot) walk(n.shadowRoot, host ?? n, o * opacity(n));
      }
    };
    walk(document.body, null, 1);
    for (const [n, outer, o] of nodes) {
      const el = n.parentElement;
      if (outer && !S.rendered(el)) continue;
      if (!n.textContent.trim() || ['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(el.tagName)) continue;
      if (!seen.has(el)) { const cs = getComputedStyle(el); seen.set(el, {cs, a: cs.visibility === 'hidden' ? 0 : opacity(el) * inkAlpha(cs)}); }
      const {cs} = seen.get(el), a = seen.get(el).a * o;
      if (a < 0.05) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      for (const q of range.getClientRects()) {
        if (q.width <= 0 || q.height <= 0 || q.bottom <= 0 || q.top >= innerHeight || q.right <= 0 || q.left >= innerWidth) continue;
        const k = clip(S.ink(n, cs, q), el);
        if (k.r > k.l && k.b > k.t) texts.push({el: outer ?? el, host: outer ?? S.host(el), inner: !!outer, a, k, n});
      }
    }
    for (const el of document.body.querySelectorAll('*')) for (const pseudo of ['before', 'after']) {
      const ps = getComputedStyle(el, '::' + pseudo);
      if (words(ps) && ps.fontSize !== '0px') { const a = opacity(el) * parseFloat(ps.opacity) * inkAlpha(ps); if (a >= 0.05) marks.push({el, pseudo, a}); }
    }
    return {texts, marks, shapes: outlines()};
  };
  // 枠線の点だけを残す。**位置・丸い角・回転を自分で計算しない。**内側だけ・1辺だけに切り抜いた箱を、ブラウザの当たり判定に聞く
  // （疑似要素は位置を読めず、丸い角と回転は四角の計算では外れる。読み込み中の輪・45度回した山形・丸囲み）
  // 切り抜きの形は、その要素の変数で渡す（スタイルシートを書き換えると、画面の全部の計算がやり直しになって遅い）
  const cutTo = (t, value, fn, how = 'cut') => {
    const had = t.el.hasAttribute('style'), kind = t.pseudo ?? 'self';
    t.el.style.setProperty('--hr-' + how, value);
    t.el.setAttribute('data-hr-' + how, kind + (t.cut || how === 'grow' ? ' still' : ''));
    try { return fn(); } finally { t.el.removeAttribute('data-hr-' + how); t.el.style.removeProperty('--hr-' + how); if (!had) t.el.removeAttribute('style'); }
  };
  const touch = (t, x, y) => (t.root ?? document).elementsFromPoint(x, y).includes(t.el);
  // 描かれた線が、字の範囲 [l, u, r, d] にかかっていれば、その濃さ。かかっていなければ 0
  const overlap = (el, k, t, [l, u, r, d], need, size, skip) => {
    const on = (x, y) => S.over(el, x, y, skip).includes(t.host) && (!t.root || touch(t, x, y));
    // 枠の内側は出っ張りの無い形なので、字の四隅が内側にあれば、字の全部が内側にある
    if (t.inner && cutTo(t, t.inner, () => [[l, u], [r - 0.1, u], [l, d - 0.1], [r - 0.1, d - 0.1]].every(([x, y]) => touch(t, x, y)))) return 0;
    // 箱の外・内に引いた線も同じ。線の内側のふちの中に字の四隅があれば、線は字にかからない
    if (t.shell?.[1] && cutTo(t, t.shell[1], () => [[l, u], [r - 0.1, u], [l, d - 0.1], [r - 0.1, d - 0.1]].every(([x, y]) => touch(t, x, y)), 'grow')) return 0;
    const grid = () => [Math.max(1, (r - l) / 160), Math.max(1, Math.min((d - u) / 16, t.thin))];
    let [dx, dy] = grid(); const flat = k.size !== undefined ? 1 : 0;
    const [head, tail] = flat ? [k.t, k.b] : [k.l, k.r], from = flat ? k.l : k.t;
    let spots = [];
    const look = () => {
      const add = (x, y) => { if (on(x, y)) spots.push([x, y, t.alpha ? t.alpha(x, y) : 0]); };
      for (let y = u + Math.min(dy, d - u) / 2; y < d; y += dy) for (let x = l + Math.min(dx, r - l) / 2; x < r; x += dx) add(x, y);
      // 横に長い範囲では、細い縦線が点の間に落ちる。字の高さの3か所だけ、1px ごとに見る
      if (dx > 1) for (const f of [0.25, 0.5, 0.75]) { const y = k.t + (k.b - k.t) * f; if (y > u && y < d) for (let x = l + 0.5; x < r; x++) add(x, y); }
    };
    // 箱の外の線は当たり判定に出ない。箱をその線の大きさまで広げて当て、線の内側の大きさで当たる所を除く
    if (t.shell) {
      cutTo(t, t.shell[0], look, 'grow');
      if (t.shell[1] && spots.length) cutTo(t, t.shell[1], () => { spots = spots.filter(([x, y]) => !touch(t, x, y)); }, 'grow');
    } else {
      look();
      // 疑似要素の範囲は見積もり（少し広い）。本当の端を探して、**別の要素で描いた同じ線と、同じ範囲・同じ刻み**で見直す。
      // 当たり判定は、上と左だけ、本当の端より画面の 1px 外から当たる（2026-12-24 に Chromium と WebKit で実測。拡大・裏返しでも同じ）
      if (t.pseudo && spots.length) {
        const [a, b] = [[l, u, r, d], t.k.exact], fit = (i, side, limit) => {                 // i: 0=横 1=縦。side: いちばん外の点から limit へ向かって、当たらなくなる所
          const edge = (side < 0 ? Math.min : Math.max)(...spots.map(p => p[i])), row = spots.filter(p => p[i] === edge), few = row.filter((_, n) => n % Math.ceil(row.length / 6) === 0);
          return (side < 0 ? Math.min : Math.max)(...few.map(p => {
            const at = v => i ? on(p[0], v) : on(v, p[1]);
            let hit = edge, miss = side < 0 ? limit - 1.01 : limit + 0.01;
            if (at(miss)) return limit;
            for (let n = 0; n < 9; n++) { const mid = (hit + miss) / 2; if (at(mid)) hit = mid; else miss = mid; }
            return side < 0 ? Math.max(limit, hit + 1) : hit;
          }));
        };
        // 位置を計算できていて、当たった端とほぼ同じなら、計算した端を使う（拡大した中では、当たり判定が 1px より大きくずれる）
        const end = (i, side, n) => { const hit = fit(i, side, a[n]), calc = b && (side < 0 ? Math.max : Math.min)(a[n], b[n]); return b && Math.abs(calc - hit) <= 2 * t.k.step ? calc : hit; };
        [l, u, r, d] = [end(0, -1, 0), end(1, -1, 1), end(0, 1, 2), end(1, 1, 3)];
        if (r <= l || d <= u) return 0;                   // 1px 手前の当たりだけ。描かれた線は字の範囲に入っていない
        [dx, dy] = grid(); spots = []; look();
      }
    }
    if (t.inner && spots.length) {
      cutTo(t, t.inner, () => { spots = spots.filter(([x, y]) => !touch(t, x, y)); });
      for (const {path, a} of t.sides) if (spots.length) cutTo(t, path, () => { for (const p of spots) if (touch(t, p[0], p[1])) p[2] = Math.max(p[2], a); });
    }
    // 字の両端に触れるだけの縦の枠線（選んだ物を囲む枠など）は、字の余白にかかるだけなので数えない。端から、字の高さの4分の1まで
    const drawn = t.sides || t.bar, edge = drawn ? Math.min(size, tail - head) / 4 : 0, step = [dx, dy];
    spots = spots.filter(p => p[2] >= 0.05 && p[flat] >= head + edge && p[flat] <= tail - edge);
    const wide = (list, i) => list.length ? Math.max(...list.map(p => p[i])) - Math.min(...list.map(p => p[i])) + step[i] : 0;
    // 字の下に引いた線（下線・罫線）は、字の下の端にかかるだけなら数えない。字の並びの線（ベースライン）より下か、
    // 字の高さの15%までの所にある、まっすぐな線だけ（輪の弧や山形の先は、いちばん上の列が短い）。縦書きは、左右の端に引いた線
    if (spots.length) {
      const at = spots.map(p => p[1 - flat]), lo = Math.min(...at), hi = Math.max(...at), half = step[1 - flat] / 2;
      const straight = side => wide(spots.filter(p => Math.abs(p[1 - flat] - side) < 0.01), flat) >= 0.75 * wide(spots, flat);
      // 縦書きは字の幅が狭く、点の間隔（1px）の丸めだけで、字の幅の5%ほど甘くなる。箱の辺が近くにあれば、その位置を使う
      const side = (v, e) => t.shell || Math.abs(e - v) > dx ? v : e, from = side(lo - half, t.pseudo ? l : t.k.l), to = side(hi + half, t.pseudo ? r : t.k.r);
      if (flat ? (from >= k.r - need - 0.01 - Math.max(0, k.lean ?? k.slip) && straight(lo)) || (to <= k.l + need + 0.01 + Math.max(0, -(k.lean ?? -k.slip)) && straight(hi)) : lo - half >= Math.min(k.base ?? Infinity, k.b - need) - 0.5 && straight(lo)) return 0;
    }
    // 字の高さの15%以上にかかる絵。細くても、字の真ん中の半分を横切る線と、字の高さの半分以上を縦に切る線は、字を消している
    const core = spots.filter(p => p[1 - flat] >= from + size / 4 && p[1 - flat] <= from + size * 3 / 4), along = wide(spots, flat), across = wide(spots, 1 - flat);
    if (!(along >= 2 && across >= (drawn ? Math.min(need, 1.9) : need)) && !(wide(core, flat) >= size / 2) && !(drawn && across >= size / 2)) return 0;
    return Math.max(...spots.map(p => p[2]));
  };
  // el の1行（字の塗られる範囲 k）の上に重なった要素と、その濃さ。points では箱・枠線・影・画像も見る。
  // **字どうしは、点ではなく塗られる範囲の重なりで見る**（#233。中心の1点だけでは、短い字・ずれた行を見逃す）
  S.covers = (el, k, points, skip, page) => {
    const out = new Map(), add = (h, v) => out.set(h, Math.max(out.get(h) ?? 0, v));
    out.words = new Set();                  // 字で覆っている物。飾りの許しは、字には使わない
    out.sealed = sealedOver(el, k, skip);   // 中を見られない物。塗っているかを言えないので、通さない
    const size = k.size ?? k.b - k.t, need = Math.max(2, 0.15 * size);   // size は字の高さ（縦書きは列の幅）
    const rear = new Set(), paint = (h, x, y) => {
      const back = behind(h, el, x, y);
      if (back) rear.add(h);
      return Math.max(S.paint(h, x, y, h.contains(el) ? el : null, back), S.shadow(h, x, y));
    };
    for (const [x, y] of points) for (const h of S.over(el, x, y, skip)) {
      add(h, paint(h, x, y));
      // 当たり判定に出ない線は、位置を計算して、字の高さの4分の1以上にかかっていれば覆っている（枠線は下の page.shapes で見る）
      const cs = getComputedStyle(h), q = box(h), tall = size / 4;
      const side = (l, t, r, b, color) => {
        const w = Math.min(r, k.r) - Math.max(l, k.l), d = Math.min(b, k.b) - Math.max(t, k.t);
        if (Math.min(r - l, b - t) >= tall && w >= tall && d >= tall) add(h, alpha(color) * opacity(h));
      };
      const [bt, bl] = ['Top', 'Left'].map(s => parseFloat(cs[`border${s}Width`]) || 0);
      // 箱の外に引いた線（outline）と、箇条書きの印。どちらも当たり判定には出ない
      const ow = cs.outlineStyle === 'none' ? 0 : parseFloat(cs.outlineWidth) || 0, g = parseFloat(cs.outlineOffset) || 0, a = {l: q.l - g, t: q.t - g, r: q.r + g, b: q.b + g};
      if (ow) {
        side(a.l - ow, a.t - ow, a.r + ow, a.t, cs.outlineColor); side(a.l - ow, a.b, a.r + ow, a.b + ow, cs.outlineColor);
        side(a.l - ow, a.t, a.l, a.b, cs.outlineColor); side(a.r, a.t, a.r + ow, a.b, cs.outlineColor);
      }
      if (!rear.has(h) && cs.display === 'list-item' && (cs.listStyleType !== 'none' || cs.listStyleImage !== 'none')) {
        const em = parseFloat(cs.fontSize), line = parseFloat(cs.lineHeight) || em * 1.2, inside = cs.listStylePosition === 'inside', x0 = inside ? q.l + bl : q.l - em * 1.5;
        side(x0, q.t + bt, x0 + em * 1.5, q.t + bt + line, getComputedStyle(h, '::marker').color || cs.color);
      }
    }
    for (const t of page.texts) {
      if (t.el === el || skip(t.el)) continue;
      const l = Math.max(k.l, t.k.l), r = Math.min(k.r, t.k.r), u = Math.max(k.t, t.k.t), d = Math.min(k.b, t.k.b);
      if (r - l < 2 || d - u < Math.max(2, 0.15 * Math.min(k.b - k.t, t.k.b - t.k.t))) continue;
      if (S.over(el, (l + r) / 2, (u + d) / 2, skip).includes(t.host)) { add(t.el, t.a); out.words.add(t.el); }
    }
    // SVG の絵・枠線・細い棒は、中心の1点ではなく、**描かれた線が字の範囲に入っている大きさ**で見る（細い線は、中心の点には当たらない）
    for (const t of page.shapes) {
      if (el.contains(t.host) || t.el.ownerSVGElement?.contains(el) || skip(t.host) || skip(t.el) || out.get(t.host) >= 0.5) continue;
      // 自分の親の枠線は、字の後ろにある。親が字の上に出ている（背景の後ろに入った字）ときだけ見る
      if (t.host.contains(el) && (t.pseudo ? t.flow : !out.has(t.host) || rear.has(t.host))) continue;
      const l = Math.max(k.l, t.k.l, 0), r = Math.min(k.r, t.k.r, innerWidth - 1), u = Math.max(k.t, t.k.t, 0), d = Math.min(k.b, t.k.b, innerHeight - 1);
      if (r - l < 0.5 || d - u < 0.5) continue;
      const v = t.pseudo ? only(t.el, t.pseudo, () => overlap(el, k, t, [l, u, r, d], need, size, skip)) : overlap(el, k, t, [l, u, r, d], need, size, skip);
      if (v) add(t.host, v);
    }
    if (page.marks.length) {
      const w = k.r - k.l, h = k.b - k.t, count = Math.min(12, Math.max(3, Math.ceil(w / 12)));
      const grid = []; for (let i = 0; i < count; i++) for (const f of [0.25, 0.5, 0.75]) grid.push([k.l + (w * (i + 0.5)) / count, k.t + h * f]);
      for (const m of page.marks) {
        if (m.el === el || m.el.contains(el) || el.contains(m.el) || skip(m.el)) continue;
        const near = grid.filter(([x, y]) => S.over(el, x, y, skip).includes(m.el));
        if (near.length && only(m.el, m.pseudo, () => near.some(([x, y]) => S.over(el, x, y, skip).includes(m.el)))) { add(m.el, m.a); out.words.add(m.el); }
      }
    }
    // 中心の点では塗っていない（か薄い）物が上にあるとき、**行の全体**を細かく見る。端だけを塗る疑似要素・中の要素を見逃さない
    if ([...out.values()].some(v => v < 0.5)) {
      const w = k.r - k.l, count = Math.min(60, Math.max(3, Math.ceil(w / 6))), run = new Map();
      for (let i = 0; i < count; i++) {
        const col = new Map(), x = k.l + (w * (i + 0.5)) / count;
        for (const f of [0.25, 0.5, 0.75]) for (const h of S.over(el, x, k.t + (k.b - k.t) * f, skip)) {
          const v = paint(h, x, k.t + (k.b - k.t) * f);
          if (v >= 0.05) { const c = col.get(h) ?? {n: 0, v: 0}; col.set(h, {n: c.n + 1, v: Math.max(c.v, v)}); }
        }
        // 細い縦線1本や、字の端に触れるだけの物は数えない（2列続けて、字の高さの半分以上）
        for (const h of [...run.keys()]) if (!((col.get(h)?.n ?? 0) >= 2)) run.delete(h);
        for (const [h, c] of col) if (c.n >= 2) { const was = run.get(h); run.set(h, c.v); if (was) add(h, Math.min(was, c.v)); }
      }
    }
    for (const h of out.sealed) if ((out.get(h) ?? 0) >= 0.5) out.sealed.delete(h); else add(h, 1);   // 塗っていると分かった物は、ふつうの覆い
    return out;
  };
  // 点の上に重なっている要素を、上から順に。押せない要素（pointer-events: none）も当たり判定に入れる
  S.over = (el, x, y, skip) => {
    const out = [], all = document.elementsFromPoint(x, y), own = all.findIndex(h => h === el || el.contains(h));
    // WebKit は、背景の後ろに入った行の中の要素を、いちばん前にも返す。字が本当にあるのは、いちばん後ろの所（#252）
    const root = sunk(el), last = root ? Math.max(all.lastIndexOf(el), all.lastIndexOf(root)) : -1;
    for (const [i, h] of all.entries()) {
      if (last >= 0) {
        if (i >= last) break;
        if (!(root.contains(h) && (h.contains(el) || el.contains(h))) && !skip(h)) out.push(h);
        continue;
      }
      // 祖先が自分より上に出るのは、z-index: -1 などで祖先の背景の後ろに入ったとき。そのときは祖先も「上にある物」
      if (h === el || el.contains(h) || (h.contains(el) && own < i)) break;
      if (!skip(h)) out.push(h);
    }
    return out;
  };
  const HIT = '*, *::before, *::after { pointer-events: auto !important; }'
    + '[data-hr-only], [data-hr-only]::before, [data-hr-only]::after { pointer-events: none !important; }'
    + '[data-hr-only="self"], [data-hr-only="before"]::before, [data-hr-only="after"]::after { pointer-events: auto !important; }'
    + '[data-hr-cut~="self"], [data-hr-cut~="before"]::before, [data-hr-cut~="after"]::after { clip-path: var(--hr-cut) !important; }'
    + '[data-hr-grow~="self"], [data-hr-grow~="before"]::before, [data-hr-grow~="after"]::after { transform: var(--hr-grow) !important; }'
    + ['cut', 'grow'].map(n => `[data-hr-${n}~="still"], [data-hr-${n}~="still"]::before, [data-hr-${n}~="still"]::after { transition: none !important; }`).join('');
  // 開いた shadow DOM の中にも同じ規則を入れる（外の規則は中に届かない）。ページのスタイルの一覧は、終わったら元に戻す
  S.hittable = on => {
    S.forget();
    if (!on) { for (const root of S.hitRoots ?? []) root.adoptedStyleSheets = [...root.adoptedStyleSheets].filter(x => x !== S.sheet); S.hitRoots = null; return; }
    S.sheet ??= new CSSStyleSheet();
    S.unpressable = new Set([...S.sealed.keys()].filter(h => h.isConnected && getComputedStyle(h).pointerEvents === 'none'));   // 規則を入れる前の値
    S.sheet.replaceSync(HIT);
    const roots = [document], look = root => { for (const el of root.querySelectorAll('*')) if (el.shadowRoot) { roots.push(el.shadowRoot); look(el.shadowRoot); } };
    look(document);
    for (const [h, root] of S.sealed) if (h.isConnected) { roots.push(root); look(root); }       // 閉じた中の押せない物も、上にあると分かるように
    for (const root of S.hitRoots = roots) root.adoptedStyleSheets = [...root.adoptedStyleSheets, S.sheet];
  };
  // hover・focus で本当に見えるようになる要素だけを返す（#233）。
  // **規則が書いてあるかではなく、重ねたとき・入ったときの計算済みの値で決める。**スタイルシートの :hover・:focus を
  // 同じ強さの属性に置き換え、重ねる相手とその祖先に属性を付けて測る。負けている規則・style 属性の opacity: 0・
  // 重ねられない相手（pointer-events: none・覆われている）は、見えるようにならない。測ったら元に戻す。
  // **見えていない要素に重ねて出る物は数えない。**そこに何かがあると分からないし、壊れて隠れたボタンが
  // 「重ねると濃くなる」規則だけで通ってしまうため。:focus-visible を並べて書いても同じ
  const PSEUDO = /(?<!\\):(hover|focus-within|focus-visible|focus)(?![\w-])/g;
  const MARK = {hover: 'data-hr-hover', 'focus-within': 'data-hr-within', 'focus-visible': 'data-hr-focus', focus: 'data-hr-focus'};
  const swap = sel => sel.replace(PSEUDO, (_, k) => `[${MARK[k]}]`);
  // 「:hover」が付いている相手の書き方（.card:hover .tip なら .card）。:is(:hover, …) のように中が空なら、外側の相手
  const subject = (sel, at) => {
    let i = at, end = at;
    for (;;) {
      let depth = 0;
      while (i > 0) {
        const c = sel[i - 1];
        if (c === ')' || c === ']') depth++;
        else if (c === '[' || (c === '(' && depth)) depth--;
        else if (!depth && /[\s>+~,(]/.test(c)) break;
        i--;
      }
      const own = sel.slice(i, end).replace(PSEUDO, '');
      if (own) return own;
      const head = /:(?:is|where|has|matches)\($/.exec(sel.slice(0, i).replace(/[^(]*$/, ''));
      if (!head) return null;
      end = i = head.index;
    }
  };
  const FOCUSABLE = 'a[href],area[href],button,input,select,textarea,summary,iframe,[tabindex],[contenteditable],audio[controls],video[controls]';
  const focusable = el => el.matches(FOCUSABLE) && el.tabIndex >= 0 && !el.disabled && !el.closest('[inert]')
    && getComputedStyle(el).visibility !== 'hidden' && el.getClientRects().length > 0;
  const inPage = n => n.matches('a[href]') && n.href.includes('#') && n.href.split('#')[0] === location.href.split('#')[0];
  S.revealed = list => {
    const out = new Map();
    if (!list.length) return out;
    const rules = [], undo = [];
    const walk = (group, parent) => {
      for (const r of group) {
        let sel = parent;
        if (r.selectorText !== undefined) {
          const own = r.selectorText;
          sel = !parent ? own : own.includes('&') ? own.replaceAll('&', `:is(${parent})`) : `:is(${parent}) ${own}`;
          if (own.search(PSEUDO) >= 0) undo.push([r, own]);
          if (sel.search(PSEUDO) >= 0 && ['opacity', 'visibility', 'all', 'filter'].some(p => r.style?.getPropertyValue(p))) rules.push(sel);
        }
        if (r.cssRules) walk(r.cssRules, sel);
      }
    };
    for (const sheet of [...document.styleSheets, ...document.adoptedStyleSheets]) {
      if (sheet.disabled) continue;
      let group; try { group = sheet.cssRules; } catch { S.unreadable = true; continue; }
      walk(group, '');
    }
    if (!rules.length) return out;
    const still = document.createElement('style');
    still.textContent = '*, *::before, *::after { transition: none !important; }';
    document.documentElement.append(still);
    const seen = el => opacity(el) * (getComputedStyle(el).visibility === 'hidden' ? 0 : 1);
    // 画面全体に付けた規則（body:hover など）は、重ねる相手が分からないので「重ねると出る」に数えない
    const whole = n => n === document.body || n === document.documentElement;
    const up = el => { const a = []; for (let n = el; n; n = n.parentElement) a.push(n); return a; };
    const marked = (marks, fn) => {
      for (const [name, els] of marks) for (const n of els) n.setAttribute(name, '');
      try { return fn(); } finally { for (const [name, els] of marks) for (const n of els) n.removeAttribute(name); }
    };
    // 人がその要素に重ねられるか。重ねられるなら、いちばん上の要素から上へ並べた一覧（:hover が付く相手）
    const pointed = el => {
      const look = () => {
        for (const q of el.getClientRects()) for (const fy of [0.5, 0.15, 0.85]) for (const fx of [0.5, 0.1, 0.9]) {
          const x = q.left + q.width * fx, y = q.top + q.height * fy;
          if (q.width <= 0 || q.height <= 0 || x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue;
          const chain = up(document.elementFromPoint(x, y));
          if (chain.includes(el)) return chain;
        }
        return null;
      };
      const now = look();
      if (now) return now;
      const q = el.getBoundingClientRect();
      if (q.top >= 0 && q.left >= 0 && q.bottom <= innerHeight && q.right <= innerWidth) return null;
      const places = [...up(el.parentElement), document.scrollingElement].map(p => [p, p.scrollLeft, p.scrollTop]);
      el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
      try { return look(); } finally { for (const [p, x, y] of places) p.scrollTo({left: x, top: y, behavior: 'instant'}); }
    };
    try {
      for (const [r, own] of undo) r.selectorText = swap(own);
      if (undo.some(([r, own]) => r.selectorText === own)) S.unreadable = true;   // 置き換えられない規則は「出ない」のまま
      const parts = rules.map(sel => {
        const hover = new Set(), within = new Set(), focus = new Set();
        for (const m of sel.matchAll(PSEUDO)) { const s = subject(sel, m.index); if (s) (m[1] === 'hover' ? hover : m[1] === 'focus-within' ? within : focus).add(s); }
        return {sel: swap(sel), any: sel.replace(PSEUDO, ':where(*)'), hover, within, focus};
      });
      const found = new Map();
      const all = s => { if (!found.has(s)) { let a = []; try { a = [...document.querySelectorAll(s)]; } catch { /* 読めない書き方は「出ない」のまま */ } found.set(s, a); } return found.get(s); };
      const hits = (el, s) => { try { return el.matches(s); } catch { return false; } };
      const point = new Map();
      for (const el of list) {
        const line = up(el), hiddenNodes = line.filter(n => seen(n) < 0.05);
        const mine = parts.filter(p => line.some(n => hits(n, p.any)));
        const near = sets => [...new Set(mine.flatMap(p => [...sets(p)].flatMap(all)))]
          .map(n => [n.contains(el) ? line.indexOf(n) : 1000 + line.findIndex(a => a.contains(n)), n]).filter(a => !whole(a[1])).sort((a, b) => a[0] - b[0]).slice(0, 200).map(a => a[1]);
        const shows = marks => marked(marks, () => mine.some(p => line.some(n => hits(n, p.sel))) && seen(el) >= 0.9);
        const byHover = near(p => p.hover).some(host => {
          if (!shows([['data-hr-hover', up(host).filter(n => !whole(n))]])) return false;
          if (!point.has(host)) point.set(host, pointed(host));
          const chain = point.get(host);
          return chain !== null && shows([['data-hr-hover', chain.filter(n => !whole(n) && seen(n) >= 0.05)]]);
        });
        // 重ねると出る作りなのに重ねて出せない物は、focus で出ても数えない
        const broken = () => shows([['data-hr-hover', [...line, ...hiddenNodes]]]) || near(p => p.hover).some(host => shows([['data-hr-hover', up(host)]]));
        const byFocus = () => [...near(p => p.focus), ...near(p => p.within).flatMap(n => [n, ...n.querySelectorAll(FOCUSABLE)].slice(0, 20))]
          // 見えていない物に focus が入って出るのは、画面の中へのリンク（「本文へ」）だけを認める。隠れたまま壊れたボタンと見分けられないため
          .some(n => focusable(n) && (seen(n) >= 0.05 || inPage(n)) && shows([['data-hr-focus', [n]], ['data-hr-within', up(n)]]));
        if (byHover || (byFocus() && !broken())) out.set(el, byHover ? 'hover' : 'focus');
      }
    } finally {
      for (const [r, own] of undo) r.selectorText = own;
      document.documentElement.offsetWidth;                 // 元の値に戻ってから、動きを戻す
      for (const el of list) getComputedStyle(el).opacity;
      still.remove();
    }
    return out;
  };
  // 字（字が無ければ要素）が読めない理由を、行ごとに調べる（#218・#217）。読めるなら null。
  // {why, sure: false} は、この測り方では決められない物（読めるとも読めないとも言わない）
  const scrolls = v => v === 'auto' || v === 'scroll';
  const NAME = {l: '左', t: '上', r: '右', b: '下'};
  const beyond = (q, b, x, y) => (x && q.left < b.l - 0.5 && 'l') || (x && q.right > b.r + 0.5 && 'r') || (y && q.top < b.t - 0.5 && 't') || (y && q.bottom > b.b + 0.5 && 'b');
  S.why = ([n, q, node], skip) => {
    const cs = getComputedStyle(n), no = why => ({why, sure: true});
    // 縦書きは、列の箱ではなく字の幅で見る（端の列の箱は、字が全部見えていても枠や画面の外へ出る）
    const box = q, k = node ? S.ink(node, cs, q) : {l: q.left, t: q.top, r: q.right, b: q.bottom};
    if (node && cs.writingMode !== 'horizontal-tb') { const l = k.l + k.slip, r = k.r - k.slip; q = {left: l, top: k.t, right: r, bottom: k.b, width: r - l, height: k.b - k.t}; }
    // 横書きは、行の箱ではなく字の塗られる高さで見る。行の高さ1の見出しや、上下の寸法が大きい書体は、箱だけが枠や画面の外へ出る（#253）
    const ink = node && cs.writingMode === 'horizontal-tb' ? {left: q.left, right: q.right, top: k.t, bottom: k.b} : q;
    if (q.width <= 0 || q.height <= 0 || !S.rendered(n)) return no('大きさがありません（表示されていません）');
    if (node && (q.height < 5 || parseFloat(cs.fontSize) < 1)) return no(`字が小さすぎます（高さ ${q.height.toFixed(1)}px）`);
    if (opacity(n) < 0.05 || cs.visibility === 'hidden') return no('見えません（不透明度か visibility）');
    if (node && inkAlpha(cs) < 0.05) return no('字の色が透明です');
    const faint = opacity(n) * (node ? inkAlpha(cs) : 1);
    if (faint < 0.3) return no(`薄すぎます（濃さ ${Math.round(faint * 100)}%）`);
    let blur = 0;
    for (let p = n; p; p = p.parentElement) blur += parseFloat(/(?:^|\s)blur\(([\d.]+)px\)/.exec(getComputedStyle(p).filter ?? '')?.[1] ?? 0);
    if (node && blur >= 2) return no(`ぼかしがかかっています（${blur}px）`);
    for (const {el: p, cs: pc} of S.clippers(n)) {
      const side = beyond(ink, S.port(p), pc.overflowX !== 'visible', pc.overflowY !== 'visible');
      if (side) return no(`${desc(p)} の見える範囲の${NAME[side]}に出ています`);
    }
    for (let p = n; p; p = p.parentElement) {
      const pc = getComputedStyle(p);
      const mask = [pc.maskImage, pc.webkitMaskImage].find(v => v && v !== 'none');
      if (mask) return {why: `${desc(p)} に mask があり、読めるかを測れません`, sure: false};
    }
    const side = beyond(ink, {l: 0, t: 0, r: innerWidth, b: innerHeight}, true, true);
    if (side) return no(`画面の${NAME[side]}に出ています`);
    // 行の一部だけを覆う物も見つけるため、字の高さごとに1点を取る
    const count = Math.min(120, Math.max(5, Math.ceil(q.width / Math.max(6, k.b - k.t))));
    const spots = [0.03, ...Array.from({length: count}, (_, i) => (i + 0.5) / count), 0.97];
    const at = f => spots.map(x => [Math.min(innerWidth - 1, Math.max(0, q.left + q.width * x)), Math.min(innerHeight - 1, Math.max(0, k.t + (k.b - k.t) * f))]);
    // 縦書きは、列に沿って、字の幅の中ほどを見る（左右の端に引いた傍線は、字を隠していない）
    const down = [0.03, ...Array.from({length: 12}, (_, i) => (i + 0.5) / 12), 0.97], tall = k.size !== undefined;
    const points = tall ? [0.25, 0.5, 0.75].flatMap(f => down.map(y => [Math.min(innerWidth - 1, Math.max(0, k.l + (k.r - k.l) * f)), Math.min(innerHeight - 1, Math.max(0, k.t + (k.b - k.t) * y))])) : at(0.5);
    if (n.closest('[inert]')) return null;                  // 当たり判定に出てこないので、ここから先は見られない
    const host = S.host(n);
    // clip・clip-path で切られた所は、当たり判定にも出てこない。行の高さより背の高い字は、行の外にも描かれるのに、当たり判定は
    // 行の中にしか無い（どこまで出るかは書体で違う）。横書きは、行の高さの中の点だけで見る
    const line = parseFloat(cs.lineHeight) * (n.offsetHeight ? n.getBoundingClientRect().height / n.offsetHeight : 1), out = node && !tall && line < box.height ? Math.max(0, line / 2 - 1) : Infinity, mid = (box.top + box.bottom) / 2;
    const row = ([x, y]) => [x, Math.min(mid + out, Math.max(mid - out, y))];
    if ([...points, ...at(0.15), ...at(0.85)].map(row).some(([x, y]) => !document.elementsFromPoint(x, y).some(h => host.contains(h)))) return no('その場所に描かれていません（clip-path などで切られています）');
    const over = S.covers(host, k, points, skip, S.scan());
    for (const [h, v] of over) if (v > 0.05) return no(over.sealed.has(h) ? `中を見られない物（閉じた shadow DOM の ${desc(h)}）が上にあります` : `${desc(h)} の下になっています`);
    return null;
  };
  // lines は [[要素, 四角, 字の節]] を返す関数（スクロールのたびに測り直す）。at が 'scroll' なら、
  // **人が動かせる枠だけ**を動かしてから見る（overflow: hidden は、スクリプトなら動くが人は動かせない）
  S.unread = (root, lines, at, skip) => {
    const before = [];
    const move = (p, x, y) => { before.push([p, p.scrollLeft, p.scrollTop]); p.scrollTo({left: p.scrollLeft + x, top: p.scrollTop + y, behavior: 'instant'}); S.forget(); };
    const reach = (n, i) => {
      if (root.closest('[inert]')) return;
      const rect = () => lines()[i][1];
      for (const {el: p, cs} of S.clippers(n)) {
        const b = S.port(p), q = rect();
        move(p, scrolls(cs.overflowX) ? (q.left + q.right - b.l - b.r) / 2 : 0, scrolls(cs.overflowY) ? (q.top + q.bottom - b.t - b.b) / 2 : 0);
      }
      const page = document.scrollingElement, q = rect();
      const locked = [document.documentElement, document.body].some(p => ['hidden', 'clip'].includes(getComputedStyle(p).overflowY));
      if (!locked) move(page, 0, (q.top + q.bottom - innerHeight) / 2);
    };
    S.hittable(true);
    try {
      const count = lines().length;
      for (let i = 0; i < count; i++) {
        if (at === 'scroll') reach(lines()[i][0], i);
        const bad = S.why(lines()[i], skip);
        if (bad) return {...bad, i, count};
      }
      return null;
    } finally {
      for (const [p, x, y] of before.reverse()) p.scrollTo({left: x, top: y, behavior: 'instant'});
      S.hittable(false);
    }
  };
  // 一度見えてから消えて、また見えた物（flash）。画面の書き換えごとに濃さを控える。
  // **遅い機械では、書き換えの間が 100ms 以上空き、その間に消えて戻ると控えに残らない**（GitHub の Mac で、約30ms の消えを見逃した）。
  // CSS と Web Animations の動きは、間の濃さをキーフレームから計算して埋める。計算できない物（タイマーの書き換えなど）は、
  // 消えたとも消えなかったとも言わず、確かめられなかったとする（S.unsure）
  const state = new WeakMap(), STEP = 16, SLOW = 20;         // STEP: 画面の書き換え1回ぶん。これより短い消えは、速い機械でも出るとは限らない
  let last = performance.now(), upto = 0;           // 前の控えの時刻と、そのときの動きの時計
  const moving = new Map(), known = new WeakMap(), prev = new WeakMap();
  S.unsure = new Set();
  const watched = () => [...document.querySelectorAll('img, svg, [data-render-watch]')].slice(0, 400).filter(el => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.bottom >= 0 && r.top <= innerHeight;
  });
  const shade = el => opacity(el) * (getComputedStyle(el).visibility === 'hidden' ? 0 : 1);
  const feel = (el, o) => {
    const s = state.get(el) || {seen: false, dipped: false};
    if (o > 0.5) { if (s.dipped) S.flashes.push(desc(el)); s.seen = true; s.dipped = false; }
    else if (o < 0.05 && s.seen) s.dipped = true;
    state.set(el, s);
  };
  const lerp = (a, b, x) => a + (b - a) * x;
  const FADES = {
    opacity: [parseFloat, lerp],
    visibility: [v => v === 'visible' ? 1 : 0, (a, b, x) => x <= 0 ? a : x >= 1 ? b : Math.max(a, b)],       // 途中は、片方が見えていれば見える
    filter: [v => { const f = /opacity\(([\d.]+)(%?)\)/.exec(v); return f ? parseFloat(f[1]) / (f[2] ? 100 : 1) : 1; }, lerp],
  };
  // 動きの、時刻 ms のときの濃さ {性質: 値}。ページの動きには触らず、対象の無い写しに計算させる
  const clock = timing => { const a = new Animation(new KeyframeEffect(null, null, timing)); return ms => { a.currentTime = ms; return a.effect.getComputedTiming().progress; }; };
  const track = effect => {
    const frames = effect.getKeyframes(), at = clock(effect.getTiming()), props = [];
    for (const [name, [read, mix]] of Object.entries(FADES)) {
      const keys = frames.filter(k => k[name] !== undefined).map(k => ({at: k.computedOffset, v: read(String(k[name])), ease: clock({duration: 1000, easing: k.easing, fill: 'both'})}));
      if (!keys.length) continue;
      const plain = {v: 1, ease: x => x / 1000};
      if (keys[0].at > 0) keys.unshift({at: 0, ...plain});
      if (keys.at(-1).at < 1) keys.push({at: 1, ...plain});
      props.push([name, p => {
        const n = Math.max(1, keys.findIndex((k, i) => i && p <= k.at)), [from, to] = [keys[n - 1], keys[n]], wide = to.at - from.at;
        return wide > 0 ? mix(from.v, to.v, from.ease(Math.min(1, Math.max(0, (p - from.at) / wide)) * 1000)) : to.v;
      }]);
    }
    return props.length ? ms => { const p = at(ms); return p === null ? null : props.map(([name, f]) => [name, f(p)]); } : null;   // null: 始まる前・終わった後で、動きの値が当たっていない
  };
  const values = el => { const cs = getComputedStyle(el); return Object.fromEntries(Object.entries(FADES).map(([name, [read]]) => [name, read(cs[name])])); };
  const all = map => [...map.values()].reduce((x, v) => x * v.opacity * v.visibility * v.filter, 1);
  // 動きの時計。いま読める見た目は、この時刻の物（処理が詰まると、performance.now() より遅れる）
  const beat = () => typeof document.timeline.currentTime === 'number' ? document.timeline.currentTime : performance.now();
  // いま動いている物と、その時刻を控える。控えた後に終わって消える動きも、これで計算できる。
  // 相手も控える（WebKit は、終わった動きの相手を消す）。fresh なら、まだ控えていない物だけを足す（時刻を後ろへ進めると、間の動きを飛ばす）
  const hold = fresh => {
    for (const a of document.getAnimations()) {
      const target = a.effect?.target, was = known.get(a);
      if (!target || a.effect.pseudoElement || typeof a.startTime !== 'number' && typeof a.currentTime !== 'number' || a.playState === 'paused' || a.playState === 'idle') continue;
      if (was && (fresh || a.playState !== 'running')) continue;
      const m = was ? {...was} : {target, name: a.animationName, at: track(a.effect), delay: a.effect.getTiming().delay, tail: a.effect.getTiming().endDelay, end: a.effect.getComputedTiming().endTime};
      m.rate = a.playbackRate;
      anchor(m, a);
      // 遅れて始まる動きの、始まる前の濃さ
      if (m.at && !m.base && !m.wait && m.at(m.ms) === null && early(m, m.ms)) m.base = values(target);
      known.set(a, m); moving.set(a, m);
    }
  };
  // 始まりの時刻が無い動きは、最初に描かれるのを待っている（wait）。終わった動きの currentTime は終わりで止まるので、始まった時刻から数える
  const anchor = (m, a) => {
    m.wait = typeof a.startTime !== 'number'; m.since = beat();
    m.ms = m.wait ? a.currentTime : (m.since - a.startTime) * m.rate;
  };
  const early = (m, ms) => m.rate < 0 ? ms > m.end - m.tail : ms < m.delay;
  // 時刻 t の、その動きの濃さ。'absent' は、まだ画面に出ていない（足される前・描かれるのを待つ間・始まる前の濃さが分からない間）
  const then = (m, t) => {
    const ms = m.ms + (t - m.since) * m.rate;
    if (m.wait || (m.rate < 0 ? ms > m.end : ms < 0)) return 'absent';
    return m.at(ms) ?? (early(m, ms) ? (m.base ? Object.entries(m.base) : 'absent') : 'over');
  };
  const fill = (els, now) => {
    for (const [a, m] of moving) if (m.wait && typeof a.startTime === 'number') anchor(m, a);       // 控えたあとに始まった
    const runs = [...moving.values()].filter(m => m.at);
    for (const el of els) {
      const mine = runs.filter(m => m.target.contains(el));
      if (!mine.length) continue;
      const own = new Map(mine.map(m => [m.target, values(m.target)])), still = all(own);
      const base = still > 0.001 ? shade(el) / still : 1;         // 動いていない祖先の濃さ。いま動きのせいで 0 なら割れないので、1 とみなす
      for (let t = upto + STEP; t < now; t += STEP) {
        const rows = mine.map(m => [m, then(m, t)]), live = rows.filter(([, v]) => v !== 'absent');
        let map = own, rest = base;
        if (live.length < rows.length) {
          // まだ出ていない動きがある間は、いまの濃さではなく、前の控えの濃さから計算する。前から動いている物が無ければ、前の控えのまま
          if (!live.length || live.some(([m, v]) => !m.last || v === 'over')) continue;
          map = new Map(live.map(([m]) => [m.target, m.last]));
          rest = all(map) > 0.001 ? prev.get(el) / all(map) : 1;
          if (!Number.isFinite(rest)) continue;
        }
        map = new Map([...map].map(([k, v]) => [k, {...v}]));
        for (const [m, v] of live) if (v !== 'over') for (const [name, x] of v) map.get(m.target)[name] = x;
        feel(el, all(map) * rest);
      }
    }
  };
  // いまの濃さを控える。画面の書き換えごとと、**結果を読む直前**に呼ぶ（次の書き換えを待つ間に動きが終わっていると、控えに残らない）
  S.sample = () => {
    const els = watched(), now = beat();
    hold(true);                                                 // 前の控えのあとに始まった動きも、始まりから計算する
    if (now - upto > SLOW) fill(els, now);
    for (const el of els) { const o = shade(el); feel(el, o); prev.set(el, o); }
    last = performance.now(); upto = now;
    for (const a of [...moving.keys()]) if (a.playState !== 'running') moving.delete(a);
    hold(false);
    for (const m of moving.values()) if (m.at) m.last = values(m.target);
  };
  const after = new MessageChannel();
  after.port1.onmessage = () => { if (S.sampling) hold(true); };       // ほかの書き換えの処理が始めた動きも、進む前に控える
  const tick = () => {
    if (!S.sampling) return;
    S.frames++;
    S.sample();
    after.port2.postMessage(0);
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
  // 書き換えの間に、タイマーなどで消して戻した物。速い機械なら画面に出るが、この機械で出たかは分からない
  const gone = new WeakMap();
  new MutationObserver(() => {
    const now = performance.now();
    if (!S.sampling || now - last <= SLOW) return;
    hold(true);
    for (const el of watched()) {
      const o = shade(el), from = gone.get(el), s = state.get(el);
      if (o < 0.05 && s?.seen && !s.dipped) { if (from?.last !== last) gone.set(el, {now, last}); }
      else if (o > 0.5 && from) { if (from.last === last && now - from.now >= STEP) S.unsure.add(desc(el)); gone.delete(el); }
    }
  }).observe(document, {subtree: true, childList: true, attributes: true});
};

// 画面の中で集める。allow は {check, selector, by} の配列、ignore は selector の配列（#192）
function collect({allow, ignore, still}) {
  if (still && !window.__hr.still()) return null;
  const S = window.__hr, desc = S.desc, out = [];
  const ignored = el => ignore.some(sel => el.closest(sel));
  // by は「切った要素」「上に重なった要素」。書いてあれば、その相手による指摘だけを許す（#233）
  // 当たった宣言と、許した要素を覚えておく（当たらない宣言・数の違いを、最後に言う・#236）
  const hits = S.hits ??= allow.map(() => new Set());
  const hit = (i, what) => { hits[i].add(what); return true; };
  const allowed = (check, el, by) => allow.map((a, i) => a.check === check && el.closest(a.selector)
    && (!a.by || (by && (check === 'clipped' ? by.matches(a.by) : by.closest(a.by)))) && hit(i, el)).some(Boolean);
  const push = (check, el, detail, by) => {
    if (allowed(check, el, by)) return false;
    out.push({check, target: desc(el), detail, ...(by ? {by: desc(by)} : {})});
    return true;
  };
  const vw = innerWidth, vh = innerHeight;
  const shown = el => S.rendered(el) && getComputedStyle(el).display !== 'none' && !el.closest('[aria-hidden="true"]');
  const inView = r => r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < vh && r.right > 0 && r.left < vw;
  const hardClip = value => value === 'hidden' || value === 'clip';
  const canScroll = value => value === 'auto' || value === 'scroll';
  const portRect = ({el, rect}) => ({
    left: rect.left + el.clientLeft, top: rect.top + el.clientTop,
    right: rect.left + el.clientLeft + el.clientWidth, bottom: rect.top + el.clientTop + el.clientHeight,
  });
  // 文字と一緒に動く内側の切り抜きは、スクロールしても解消しません。
  // 1つの通常のスクロール枠で、動かせる距離とすべての外側の可視範囲が重なる場合だけ除きます。
  const reachable = (ancestors, rect, axis) => {
    if (ancestors[0].el.closest('[inert]')) return false;
    const [overflow, start, end, scroll, size, client] = axis === 'x'
      ? ['overflowX', 'left', 'right', 'scrollLeft', 'scrollWidth', 'clientWidth']
      : ['overflowY', 'top', 'bottom', 'scrollTop', 'scrollHeight', 'clientHeight'];
    const scrollports = ancestors.slice(1).filter(({el, style}) =>
      style.display !== 'contents' && canScroll(style[overflow]) && el[size] > el[client]);
    if (scrollports.length !== 1) return false;
    const port = scrollports[0];
    const visiblePort = portRect(port);
    visiblePort.left = Math.max(0, visiblePort.left);
    visiblePort.top = Math.max(0, visiblePort.top);
    visiblePort.right = Math.min(vw, visiblePort.right);
    visiblePort.bottom = Math.min(vh, visiblePort.bottom);
    if (port.style.scrollSnapType !== 'none' || port.style.writingMode !== 'horizontal-tb'
        || (port.style.display.includes('flex') && port.style.flexDirection.endsWith('-reverse'))
        || (axis === 'x' && port.style.direction !== 'ltr')) return false;
    const portIndex = ancestors.indexOf(port);
    for (const a of ancestors.slice(portIndex + 1)) {
      const {overflowX, overflowY, display} = a.style;
      if (display === 'contents') continue;
      const bounds = portRect(a);
      if (hardClip(overflowX) || canScroll(overflowX)) {
        visiblePort.left = Math.max(visiblePort.left, bounds.left);
        visiblePort.right = Math.min(visiblePort.right, bounds.right);
      }
      if (hardClip(overflowY) || canScroll(overflowY)) {
        visiblePort.top = Math.max(visiblePort.top, bounds.top);
        visiblePort.bottom = Math.min(visiblePort.bottom, bounds.bottom);
      }
    }
    if (visiblePort.right <= visiblePort.left || visiblePort.bottom <= visiblePort.top) return false;
    if (ancestors.some(({style}, index) => (style.transform !== 'none' && !new DOMMatrixReadOnly(style.transform).isIdentity)
        || !['none', '1'].includes(style.zoom)
        || [style.scale, style.rotate, style.translate, style.perspective].some(value => value && value !== 'none')
        || (index < portIndex && ['fixed', 'sticky', 'absolute'].includes(style.position)))) return false;
    for (const a of ancestors.slice(1, portIndex)) {
      if (a.style.display === 'contents' || (!hardClip(a.style[overflow]) && !canScroll(a.style[overflow]))) continue;
      const bounds = portRect(a);
      if (rect[start] < bounds[start] - 0.5 || rect[end] > bounds[end] + 0.5) return false;
    }
    const minimum = Math.max(-port.el[scroll], rect[end] - visiblePort[end]);
    const maximum = Math.min(port.el[size] - port.el[client] - port.el[scroll], rect[start] - visiblePort[start]);
    return minimum <= maximum + 0.5;
  };
  const textEls = [...document.body.querySelectorAll('*')].filter(el =>
    !['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(el.tagName) && shown(el) && !ignored(el)
    && [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()));
  // 測った字と、まだ一度も画面に入っていない字を控える（見ていない物があるのに、合格とだけ言わない）
  for (const el of textEls) { S.known.add(el); if (inView(el.getBoundingClientRect())) S.looked.add(el); }
  S.drew ||= S.looked.size > 0 || [...document.querySelectorAll('img, svg, canvas, video, iframe, input, select, textarea')].some(el => shown(el) && inView(el.getBoundingClientRect()));
  // 押せない要素を控えてから、当たり判定のあいだだけ全部を押せるようにする
  const pressable = new Map(), page = S.scan();
  for (const el of document.querySelectorAll('body *')) if (getComputedStyle(el).pointerEvents === 'none') pressable.set(el, false);
  const pressed = el => el.closest('a[href], button, summary, label, [role="button"], [role="link"], [role="tab"], [role="menuitem"]');
  const inlineOf = t => { let n = t; while (n.parentElement && getComputedStyle(n).display === 'inline') n = n.parentElement; return n; };
  const blocks = new Map();
  for (const t of page.texts.filter(t => !t.inner)) { const b = inlineOf(t.el); blocks.set(b, [...(blocks.get(b) ?? []), t]); }
  // 行の高さが低すぎて、同じ文の行どうしの字が重なる（中の文字飾り・リンクの字も、同じ文の字として見る・#233）。
  // はみ出しの大きさでは決めない（正しく詰めた見出しと見分けられず、WebKit は、はみ出しを数えない）
  for (const [el, list] of blocks) {
    if (!shown(el) || ignored(el)) continue;
    // 行数で切った文（line-clamp）は、最後の行の四角が2つ返る。同じ行なので、行どうしとは見ない
    let deep = 0;
    const cs = getComputedStyle(el), cut = !['none', ''].includes(cs.webkitLineClamp ?? 'none');
    // 省略記号（text-overflow）で切った行も、Chromium は「切る前の行」と「見えている所」の四角を2つ返す。
    // 行の高さが1px に満たないと、別の行も同じ高さに並ぶので、そのときは今までどおり見る
    const dots = cs.textOverflow !== 'clip' && !(parseFloat(cs.lineHeight) < 1);
    for (let i = 0; i < list.length; i++) for (let j = i + 1; j < Math.min(list.length, i + 40); j++) {
      const a = list[i].k, b = list[j].k, w = Math.min(a.r, b.r) - Math.max(a.l, b.l), h = Math.min(a.b, b.b) - Math.max(a.t, b.t);
      if (cut && list[i].el === list[j].el && Math.abs(a.t - b.t) < 1) continue;
      if (dots && list[i].n === list[j].n && Math.abs(a.t - b.t) < 1) continue;
      if (w >= 2 && h >= Math.max(2, 0.15 * Math.min(a.b - a.t, b.b - b.t)) && ![list[i].el, list[j].el].some(n => ignored(n) || !shown(n))) deep = Math.max(deep, h);
    }
    if (deep) push('spill', el, `同じ文の行どうしが ${deep.toFixed(1)}px 重なっている（行の高さ ${getComputedStyle(el).lineHeight}・字 ${getComputedStyle(el).fontSize}）`);
  }
  S.hittable(true);
  for (const el of textEls) {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    // 幅か高さが 0 に潰れた枠の中の字は、要素の大きさも 0 になる。字そのものの範囲で見る
    if ((r.width <= 0 || r.height <= 0) && S.opacity(el) >= 0.05 && cs.visibility !== 'hidden') {
      const own = document.createRange();
      const lost = [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()).flatMap(n => { own.selectNodeContents(n); return [...own.getClientRects()].filter(inView).map(q => S.stuck(el, S.ink(n, cs, q))); }).find(Boolean);
      if (lost && !allowed('occluded', el, lost)) push('occluded', el, `${desc(lost)} をスクロールしても読めない（枠の見える大きさ ${lost.clientWidth}×${lost.clientHeight}）`, lost);
    }
    if (!inView(r)) continue;
    // 自分の枠からはみ出す（自分では切っていない）
    if (cs.display !== 'inline' && cs.overflowX === 'visible' && cs.overflowY === 'visible'
        && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) && el.clientWidth > 0) {
      // 行の高さが字の高さより低いと、字の上下が行からはみ出る（行の高さ 100% など）。その分だけのはみ出しは数えない。縦書きでは左右に出る
      const tate = /^(vertical|sideways)/.test(cs.writingMode);
      const wide = el.scrollWidth - el.clientWidth, tall = el.scrollHeight - el.clientHeight;
      const own = document.createRange();
      const glyph = Math.max(0, ...[...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim())
        .flatMap(n => { own.selectNodeContents(n); return [...own.getClientRects()].map(q => tate ? q.width / S.port(el).zx : q.height / S.port(el).zy); }));       // 縮めた枠の中でも、元の大きさで比べる
      const lineHeight = parseFloat(cs.lineHeight);
      if ((tate ? tall : wide) <= 1 && lineHeight < glyph
          && (tate ? wide : tall) <= Math.ceil((glyph - lineHeight) / 2) + 1) S.pass('行の高さによる縦のはみ出し', el);
      else push('spill', el, `中身 ${el.scrollWidth}×${el.scrollHeight} / 枠 ${el.clientWidth}×${el.clientHeight}`);
    }
    const ancestors = [];
    for (let p = el; p && p !== document.documentElement; p = p.parentElement) {
      ancestors.push({el: p, style: getComputedStyle(p), rect: p === el ? r : p.getBoundingClientRect()});
    }
    // 省略記号（text-overflow）で切った行は、切る前の長さの四角で返る。隣の物と比べるのは、枠の中の見えている所だけ
    let holder = el, hs = cs;
    while (hs.display === 'inline' && holder.parentElement) { holder = holder.parentElement; hs = getComputedStyle(holder); }
    const dotted = hs.textOverflow !== 'clip' && hardClip(hs.overflowX) && !/^(vertical|sideways)/.test(hs.writingMode) ? S.clip({l: -Infinity, t: -Infinity, r: Infinity, b: Infinity}, holder) : null;
    const within = (k, side) => { const l = Math.max(k.l, side.l), r = Math.min(k.r, side.r); return r > l ? {...k, l, r} : k; };
    // 「スクロールすれば読めるか」には、省略した枠だけで縮めた字を渡す。外側のスクロール枠でも縮めると、枠の外へはみ出して読めない分まで消える
    const own = dotted ? S.port(holder) : null;
    const range = document.createRange();
    const linesByText = [];
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || !n.textContent.trim()) continue;
      range.selectNodeContents(n);
      linesByText.push([...range.getClientRects()].map(q => { const ink = S.ink(n, cs, q); return Object.assign(q, {ink: dotted ? within(ink, dotted) : ink, whole: own ? within(ink, own) : ink}); }));
    }
    const lines = linesByText.flat();
    const canReadLines = axis => lines.length > 0 && lines.every(line => reachable(ancestors, line, axis));
    const reachableByAxis = {};
    // スクロールできる距離の中で枠に収まる軸だけ、外側の切り抜きの指摘を出しません。
    for (const {el: p, style: pc, rect: q} of ancestors.slice(1)) {
      const x = hardClip(pc.overflowX) ? Math.max(q.left - r.left, r.right - q.right) : 0;
      const y = hardClip(pc.overflowY) ? Math.max(q.top - r.top, r.bottom - q.bottom) : 0;
      const over = Math.max(
        x > 0.5 && !(reachableByAxis.x ??= canReadLines('x')) ? x : 0,
        y > 0.5 && !(reachableByAxis.y ??= canReadLines('y')) ? y : 0,
      );
      if (over > 0.5 && push('clipped', el, `${over.toFixed(1)}px 切られている（${desc(p)}）`, p)) break;
    }
    // 他の要素に隠れる（各行の中心で当たり判定）。
    // **自分か祖先の overflow で切られて描画されない行は数えない**（#189・2026-11-04）。line-clamp で 2 行に切った本文の
    // 3 行目以降は、描画されないのに位置だけを持ち、下の要素に「隠れている」と数えられていた（portfolio の Expertise カード）
    // スクロール枠の外にある行も、いまは描画されていない（#233。枠の外の座標には、隣の列や枠の外の要素がある）
    if (S.opacity(el) < 0.05 || cs.visibility === 'hidden') continue;   // 見えない字は hidden が数える
    let cl = -Infinity, ct = -Infinity, cr = Infinity, cb = Infinity;
    let sl = -Infinity, st = -Infinity, sr = Infinity, sb = Infinity;
    for (const {el: p, cs: pc} of S.clippers(el)) {
      const q = portRect({el: p, rect: p.getBoundingClientRect()});
      if (canScroll(pc.overflowX) || canScroll(pc.overflowY)) {
        sl = Math.max(sl, q.left); sr = Math.min(sr, q.right); st = Math.max(st, q.top); sb = Math.min(sb, q.bottom);
      }
    }
    for (const {style: pc, rect: q} of ancestors) {
      if (hardClip(pc.overflowX)) { cl = Math.max(cl, q.left); cr = Math.min(cr, q.right); }
      if (hardClip(pc.overflowY)) { ct = Math.max(ct, q.top); cb = Math.min(cb, q.bottom); }
    }
    for (const textLines of linesByText) {
      for (const line of textLines) {
        const x = dotted ? (line.ink.l + line.ink.r) / 2 : line.left + line.width / 2, y = line.top + line.height / 2;
        const stuck = x < cl || x > cr || y < ct || y > cb ? null : S.stuck(el, line.whole);
        if (stuck && !allowed('occluded', el, stuck)) { push('occluded', el, `${desc(stuck)} をスクロールしても読めない（枠の見える大きさ ${stuck.clientWidth}×${stuck.clientHeight}）`, stuck); break; }
        if (x < 0 || y < 0 || x >= vw || y >= vh) continue;
        if (x < cl || x > cr || y < ct || y > cb) { S.pass('枠に切られて描かれない行', el); continue; }
        if (x < sl || x > sr || y < st || y > sb) { S.pass('スクロール枠の外', el); continue; }
        // ignore に書いた要素は、上に重なっていても無いものとして、その下の要素を相手にする（#192）
        // 枠の下の端で切れている行は、見えている高さだけで比べる（切れて描かれない所に、枠の外の次の文がある）
        const part = S.clip({...line.ink}, el), cutRow = part.b > part.t && (part.t > line.ink.t || part.b < line.ink.b);
        const ink = cutRow ? {...line.ink, t: part.t, b: part.b} : line.ink;
        const over = S.covers(S.host(el), ink, [[x, cutRow ? (part.t + part.b) / 2 : y]], ignored, page);
        let clear = 1;                                       // 重なった薄い飾りは、濃さを合わせて見る
        const cover = [...over].find(([h, v]) => {
          if (v === 0) { S.pass('何も塗っていない物の下', el, `（上にある物 ${desc(h)}）`); return false; }
          // 押せない飾り（薄いぼかし・影など）は、半分以上の濃さで塗っているときだけ「隠れている」とする
          if (pressable.get(h) === false && v < 0.5 && !over.words.has(h)) {
            if (allowed('occluded', el, h)) return false;
            clear *= 1 - v;
            if (clear > 0.5) { S.pass('押せない薄い飾りの下', el, `（${desc(h)} 濃さ ${Math.round(v * 100)}%）`); return false; }
          }
          // 押せる物に、押したとき・重ねたときの薄い色の層を重ねた字（#253）。同じ押せる物の中だけ。画面を覆う幕など、外の物は今までどおり止める
          if (v < 0.5 && !over.words.has(h) && !over.sealed.has(h) && pressed(el)?.contains(h)) {
            if (allowed('occluded', el, h)) return false;
            clear *= 1 - v;
            if (clear > 0.5) { S.pass('押せる物の中の薄い色の下', el, `（${desc(h)} 濃さ ${Math.round(v * 100)}%）`); return false; }
          }
          if (allowed('occluded', el, h)) return false;
          return true;
        })?.[0];
        if (cover) { push('occluded', el, over.sealed.has(cover) ? `中を見られない物が上にある（閉じた shadow DOM の ${desc(cover)}）` : `${desc(cover)} の下になっている`, cover); break; }
      }
    }
    // 数字と単位が別の行に分かれる
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const map = []; let text = '';
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.parentElement !== el) continue;
      for (let i = 0; i < n.textContent.length; i++) map.push([n, i]);
      text += n.textContent;
    }
    const rx = /(\d)[\s ]*(?=([%％円年月日時分秒個件回人歳倍kKmMgGpxPX]))/g;
    for (let m; (m = rx.exec(text));) {
      const a = map[m.index], bi = text.indexOf(m[2], m.index + 1), b = map[bi];
      if (!a || !b) continue;
      const ra = document.createRange(); ra.setStart(a[0], a[1]); ra.setEnd(a[0], a[1] + 1);
      const rb = document.createRange(); rb.setStart(b[0], b[1]); rb.setEnd(b[0], b[1] + 1);
      const ya = ra.getBoundingClientRect(), yb = rb.getBoundingClientRect();
      if (ya.height && yb.height && Math.abs(yb.top - ya.top) > ya.height / 2) {
        push('unitWrap', el, `「${m[1]}」と「${m[2]}」が別の行`); break;
      }
    }
  }
  S.hittable(false);
  // 中身のごく一部しか見えない低い枠。動かせば読めるので違反にはしないが、潰れた枠かもしれないので名前を出す
  for (const p of new Set(textEls.flatMap(el => S.clippers(el).map(c => c.el)))) {
    const seen = p.clientHeight, all = p.scrollHeight;
    if (canScroll(getComputedStyle(p).overflowY) && seen > 0 && seen < 48 && seen < all * 0.1 && inView(p.getBoundingClientRect())) S.pass('中身のごく一部しか見えないスクロール枠', p, `（見える高さ ${seen}px・中身 ${all}px）`);
  }
  // 隠れたままの画像・字、壊れた画像
  const dark = new Map();
  for (const el of [...document.querySelectorAll('img, svg, [data-render-watch]'), ...textEls]) {
    const r = el.getBoundingClientRect();
    if (!shown(el) || ignored(el)) continue;
    // 壊れた画像は大きさで見ない。WebKit は alt が空の壊れた画像を 0×0 に潰す（2026-11-03 実測）
    if (el.tagName === 'IMG' && (S.broken.has(el) || (el.complete && el.naturalWidth === 0))) {
      push('brokenImage', el, el.getAttribute('src') || '');
      continue;
    }
    if (!inView(r)) continue;
    const o = S.opacity(el) * (getComputedStyle(el).visibility === 'hidden' ? 0 : 1);
    if (o >= 0.05) continue;
    dark.set(el, o);
  }
  const revealed = S.revealed([...dark.keys()].filter(el => !allowed('hidden', el)));
  for (const [el, o] of dark) {
    if (revealed.has(el)) S.pass('hover・focus で出る物', el, `（${revealed.get(el)}）`);
    else push('hidden', el, `見えない（不透明度 ${o.toFixed(2)}）`);
  }
  // 動きのイベントは要素ではなく名前で残るので、許可は名前で突き合わせる
  const named = (sel, d) => [...document.querySelectorAll(sel)].some(el => desc(el) === d);
  const allowedName = (check, d) => ignore.some(sel => named(sel, d))
    || allow.map((a, i) => a.check === check && named(a.selector, d) && hit(i, d)).some(Boolean);
  S.sample();
  for (const c of S.cancels) if (!allowedName('cancel', c.target)) out.push({check: 'cancel', target: c.target, detail: `${c.type} ${c.name}`});
  for (const t of new Set(S.flashes)) if (!allowedName('flash', t)) out.push({check: 'flash', target: t, detail: '一度見えてから消えた'});
  S.lost = [...new Set([...(S.lost ?? []), ...[...S.unsure].filter(t => !allowedName('flash', t))])];
  S.cancels = []; S.flashes = []; S.unsure.clear();
  return out;
}

// #218: 読めなければならない要素の全部の行が、画面と全部の枠（自分の枠も）の見える範囲に入り、何にも覆われていないか
function seen({selector, at, ignore}) {
  const S = window.__hr, skip = el => ignore.some(sel => el.closest(sel));
  const els = [...document.querySelectorAll(selector)];
  if (!els.length) return [{target: selector, detail: '要素がありません'}];
  const out = [];
  for (const el of els) {
    const texts = [...el.querySelectorAll('*'), el].filter(n => !['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(n.tagName))
      .flatMap(n => [...n.childNodes].filter(c => c.nodeType === 3 && c.textContent.trim()).map(c => [n, c]));
    // 中の読み上げ専用の字は、ignore に書けば外れる（要素そのものを外して、読めたことにはしない）
    const kept = texts.filter(([n]) => !ignore.some(sel => { const c = n.closest(sel); return c && c !== el && el.contains(c); }));
    const lines = () => {
      const all = [];
      for (const [n, c] of kept) {
        const range = document.createRange(); range.selectNodeContents(c);
        // 字の大きさが 0 の行も残す（消すと、残りの行だけで読めることになる）。幅の無い折り返しの空白だけを除く
        const rects = [...range.getClientRects()], real = rects.filter(q => q.width > 0);
        for (const q of real.length ? real : rects.slice(0, 1)) all.push([n, q, c]);
      }
      // 字があるのに1行も出ていなければ、要素の箱では代わりにしない
      return all.length ? all : [[el, texts.length ? new DOMRect() : el.getBoundingClientRect()]];
    };
    const bad = S.unread(el, lines, at, skip);
    if (bad) out.push({target: S.desc(el), sure: bad.sure, detail: `${!bad.sure ? '読めるかを確かめられません' : at === 'load' ? '最初の表示で読めません' : 'スクロールしても読めません'}（${bad.count} 行中 ${bad.i + 1} 行目）: ${bad.why}`});
  }
  return out;
}

async function settle(page, ms) {
  // 有限の動きが走り終わり、**ページの書き換えが 0.3 秒止まる**まで待つ（繰り返し続ける飾りの動きは待たない）
  try {
    await page.waitForFunction(() => window.__hr.still(), null, {timeout: ms, polling: 50});
    await page.waitForTimeout(100);
  } catch { return '動きが落ち着きません'; }
  // 書体が届く前に測ると、代わりの書体の大きさで字の高さを決めてしまう。字を一度測ると、そこで使う書体の
  // 読み込みが始まることがあるので、測ってから、そろうまで待つ（#233。WebKit で、行の重なりが時々出た）
  try {
    await page.evaluate(() => { window.__hr.scan(); });
    await page.waitForFunction(() => document.fonts.status === 'loaded', null, {timeout: ms, polling: 50});
    return null;
  } catch {
    // WebKit は、3秒を過ぎた書体を、まだ届いていなくても error と言う（2026-12-26 に実測）。待っている物が無ければ、そちらの名前を出す
    const names = await page.evaluate(() => [...new Set(['loading', 'error'].map(s => [...document.fonts].filter(f => f.status === s)).find(a => a.length)?.map(f => `${f.family.replace(/^["']|["']$/g, '')}（太さ ${f.weight}${f.style === 'normal' ? '' : `・${f.style}`}）`) ?? [])]).catch(() => []);
    return `書体の読み込みが終わりません${names.length ? `: ${names.slice(0, 8).join('、')}${names.length > 8 ? ` ほか ${names.length - 8} 件` : ''}` : ''}`;
  }
}

function validate(config) {
  if (!Array.isArray(config.pages) || !config.pages.length) throw new Error('pages がありません（対象0件）');
  for (const p of config.pages) {
    if (!p.url) throw new Error('url の無い page があります');
    const vps = p.viewports ?? [];
    if (vps.length < 2) throw new Error(`${p.url}: viewports は2つ以上（同じ幅で高さを変えたもの）が必要です（#177）`);
    const byWidth = new Map();
    for (const v of vps) byWidth.set(v.width, (byWidth.get(v.width) ?? new Set()).add(v.height));
    if (![...byWidth.values()].some(h => h.size >= 2))
      throw new Error(`${p.url}: 同じ幅で高さだけを変えた viewport が2つ以上ありません（#177）`);
    for (const a of p.allow ?? []) {
      if (!CHECKS.includes(a.check) || !a.selector) throw new Error(`${p.url}: allow の check か selector が不正です: ${JSON.stringify(a)}`);
      if (!a.why || !String(a.why).trim()) throw new Error(`${p.url}: allow に理由（why）がありません: ${a.selector}`);
      const bad = shapeError(a, {needsDecision: false});
      if (bad) throw new Error(`${p.url}: allow（${a.selector}）: ${bad}`);
      if (a.measured !== undefined && (!isMap(a.measured) || !Number.isInteger(a.measured.count) || a.measured.count < 1 || Object.keys(a.measured).length > 1 || TIMED.includes(a.check)))
        throw new Error(`${p.url}: allow の measured は {"count": 1画面で許す要素の数} です（${TIMED.join('・')} には書けません）: ${JSON.stringify(a)}`);
      if ('by' in a && (!a.by || typeof a.by !== 'string' || !BY_CHECKS.includes(a.check)))
        throw new Error(`${p.url}: allow の by は、${BY_CHECKS.join('・')} に、相手の要素の selector で書きます: ${JSON.stringify(a)}`);
    }
    for (const v of p.visible ?? []) {
      if (!v || !v.selector || !['load', 'scroll'].includes(v.at))
        throw new Error(`${p.url}: visible には selector と at（load か scroll）が要ります: ${JSON.stringify(v)}`);
    }
    for (const g of [...(config.ignore ?? []), ...(p.ignore ?? [])]) {
      if (!g || !g.selector) throw new Error(`${p.url}: ignore の selector がありません: ${JSON.stringify(g)}`);
      if (!g.why || !String(g.why).trim()) throw new Error(`${p.url}: ignore に理由（why）がありません: ${g.selector}`);
    }
    for (const g of p.gaps ?? []) if (!g.a || !g.b || typeof g.gap !== 'number') throw new Error(`${p.url}: gaps の a・b・gap が不正です`);
  }
}

export async function check(config, base = '.') {
  validate(config);
  const decisions = await loadDecisions(config.decisions, base), hits = new Map(config.pages.map(p => [p, (p.allow ?? []).map(() => 0)])), whole = new Map(config.pages.map(p => [p, 0])), skipped = new Map();
  const settleMs = config.settleMs ?? 5000;
  const browsers = pickBrowsers(config, ['chromium', 'webkit']);
  const plan = named(browsers.flatMap(browser => config.pages.flatMap(p => p.viewports.map(vp => ({browser, p, vp, label: `${vp.width}x${vp.height} ${p.name ?? p.url}`})))));

  const measure = async (browser, {browser: name, p, vp}, results) => {
    const allow = (p.allow ?? []).map(a => ({check: a.check, selector: a.selector, by: a.by}));
    const ignore = [...(config.ignore ?? []), ...(p.ignore ?? [])].map(g => g.selector);
    const scope = {allow, ignore};
    const where = {browser: name, url: p.url, ...(p.name ? {name: p.name} : {}), viewport: `${vp.width}x${vp.height}`};
    const ctx = await browser.newContext({viewport: vp, reducedMotion: 'no-preference'});
    const page = await ctx.newPage();
    try {
      await page.addInitScript(INIT);
      const response = await visit(page, p.url);
      // 404 などの画面を、ふつうの画面として測らない（#217）。その番号が正しい画面は status に書く
      const code = response && /^https?:/.test(p.url) ? response.status() : null;
      if (code !== null && (p.status !== undefined ? code !== p.status : code >= 400)) {
        results.push({...where, status: 'failed', check: 'status', target: p.url, detail: `HTTP ${code} が返りました（${p.status !== undefined ? `宣言は ${p.status}` : '宣言が無いので 400 未満が要ります'}）。中身は測っていません`});
        return;
      }
      const markup = await response?.text().catch(() => '') ?? '';
      if (/<template\b[^>]*\bshadowrootmode\s*=\s*["']?closed/i.test(markup)) await page.evaluate(() => { window.__hr.sealedMarkup = true; });
      const late = await settle(page, settleMs);
      if (late) { results.push({...where, status: 'unverified', why: `${settleMs}ms たっても${late}（測れません）`}); return; }
      // 動きの無いページは一瞬で落ち着くので、記録が最低枚数たまるまで待つ
      await page.waitForFunction(n => window.__hr.frames >= n, MIN_FRAMES, {timeout: 2000}).catch(() => {});
      const frames = await page.evaluate(() => window.__hr.frames);
      if (frames < MIN_FRAMES) { results.push({...where, status: 'unverified', why: `動きの記録が ${frames} 枚しかありません（見ていません）`}); return; }
      const look = (fn, arg) => read(page, fn, arg, () => settle(page, settleMs));   // 重ねていないときだけ読む
      const findings = [];
      const add = (phase, list) => findings.push(...list.map(f => ({...f, phase})));
      // 落ち着いたのを見てから読むまでに、次の動きが始まることがある（遅い機械で、出てくる途中の画像を「見えない」と数えた）。
      // **読むのと同じ1回の実行の中で**確かめ、始まっていれば読まずに、落ち着くのを待ち直す
      const until = performance.now() + settleMs;
      let first = await look(collect, {...scope, still: true});
      while (first === null) {
        if (await settle(page, settleMs) || performance.now() > until) { results.push({...where, status: 'unverified', why: `${settleMs}ms たっても動きが落ち着きません（測れません）`}); return; }
        first = await look(collect, {...scope, still: true});
      }
      add('読み込み直後', first);
      for (const v of p.visible ?? [])
        for (const {sure = true, ...f} of await look(seen, {...v, ignore})) {
          if (sure) add(v.at === 'load' ? '最初の表示' : 'スクロールして届くか', [{check: 'unseen', ...f}]);
          else results.push({...where, status: 'unverified', why: `${f.target}: ${f.detail}`});
        }
      // スクロールで現れるもの（下にあるもの）も、止まった状態で数える
      const height = await page.evaluate(() => document.documentElement.scrollHeight);
      for (let y = vp.height; y < height; y += vp.height) {
        // **人のスクロールに近づける**: 画面の 1/4 ずつ、間を空けて進める。一気に飛ぶと、WebKit は
        // 「画面に入った」の通知を出さないことがあり、出るはずの字を「隠れたまま」と数えた（2026-11-03 portfolio で実測）
        for (let k = 1; k <= 4; k++) {
          await page.evaluate(v => window.scrollTo(0, v), y - vp.height + (vp.height * k) / 4);
          await page.waitForTimeout(60);
        }
        await settle(page, settleMs);
        // スクロールの段の「打ち切り」は数えない。**検査が一気にスクロールしたこと自体**で、見出しの出し入れなどが
        // 途中で切り替わる（2026-11-03 portfolio で実測）。打ち切りは読み込み直後とホバーの後で数える
        add(`スクロール ${y}px`, (await look(collect, scope)).filter(f => !['occluded', 'cancel'].includes(f.check)));
      }
      await page.evaluate(() => window.scrollTo(0, 0));
      await settle(page, settleMs);
      await page.evaluate(() => { window.__hr.cancels = []; });   // 上へ戻した操作による打ち切りも捨てる
      for (const sel of p.hover ?? []) {
        const node = page.locator(sel).first();
        if (!await node.count()) { results.push({...where, status: 'failed', kind: 'hover', why: `ホバーの対象がありません: ${sel}`}); continue; }
        await node.scrollIntoViewIfNeeded();
        await node.hover();
        await settle(page, settleMs);
        await mouseAway(page);
        await settle(page, settleMs);
        add(`ホバーの後（${sel}）`, await look(collect, scope));
      }
      // 要素どうしの間隔と重なり（高さごとに測る・#177）
      await page.evaluate(() => window.scrollTo(0, 0));
      for (const g of p.gaps ?? []) {
        const m = await look(({a, b, axis}) => {
          const A = document.querySelector(a), B = document.querySelector(b);
          if (!A || !B) return null;
          const ra = A.getBoundingClientRect(), rb = B.getBoundingClientRect();
          return axis === 'x' ? rb.left - ra.right : rb.top - ra.bottom;
        }, {a: g.a, b: g.b, axis: g.axis ?? 'y'});
        if (m === null) { findings.push({check: 'gap', target: `${g.a} → ${g.b}`, detail: '要素がありません', phase: '間隔'}); continue; }
        if (Math.abs(m - g.gap) > (g.tolerance ?? 1)) findings.push({check: 'gap', target: `${g.a} → ${g.b}`, detail: `間隔 ${m.toFixed(1)}px（Figma ${g.gap}px）`, phase: '間隔'});
      }
      for (const [a, b] of p.noOverlap ?? []) {
        const area = await look(({a, b}) => {
          const A = document.querySelector(a), B = document.querySelector(b);
          if (!A || !B) return -1;
          const ra = A.getBoundingClientRect(), rb = B.getBoundingClientRect();
          return Math.max(0, Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left)) * Math.max(0, Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top));
        }, {a, b});
        if (area !== 0) findings.push({check: 'overlap', target: `${a} × ${b}`, detail: area < 0 ? '要素がありません' : `${area.toFixed(0)}px² 重なっている`, phase: '重なり'});
      }
      for (const [sel, n] of Object.entries(await page.evaluate(l => Object.fromEntries(l.map(s => [s, document.querySelectorAll(s).length])), ignore))) skipped.set(sel, Math.max(skipped.get(sel) ?? 0, n));
      for (const f of findings) results.push({...where, status: 'failed', ...f});
      const lost = (await page.evaluate(() => window.__hr.lost ?? [])).filter(t => !findings.some(f => f.check === 'flash' && f.target === t));
      if (lost.length) results.push({...where, status: 'unverified', why: `一瞬消えたかを確かめられません: ${lost.join('、')}（画面の書き換えが遅く、消えて戻るまでの間が画面に出たか分かりません。並べる数 jobs を減らすか、速い機械で測り直してください）`});
      const saw = await page.evaluate(() => {
        const S = window.__hr, rest = [...S.known].filter(el => !S.looked.has(el));
        return {drew: S.drew, texts: {seen: S.looked.size, notSeen: rest.length, names: [...new Set(rest.map(S.desc))]}};
      });
      if (!saw.drew && !findings.length) { results.push({...where, status: 'unverified', why: '画面に、字も絵も1つも出ていません（見る対象が0件です）'}); return; }
      (await page.evaluate(() => (window.__hr.hits ?? []).map(s => s.size))).forEach((n, i) => { hits.get(p)[i] = Math.max(hits.get(p)[i], n); });
      whole.set(p, whole.get(p) + 1);
      results.push({...where, status: 'checked', findings: findings.length, frames, texts: saw.texts, ...await page.evaluate(() => ({passed: window.__hr.passed, passedNames: Object.fromEntries(Object.entries(window.__hr.passedNames).map(([k, v]) => [k, [...v]]))})),
        ...(await page.evaluate(() => window.__hr.unreadable) ? {note: '読めないスタイルシートがあります（hover・focus で出る物を見分けられないことがあります）'} : {})});
    } catch (e) {
      results.push(e instanceof OnTop ? {...where, status: 'unverified', why: e.message} : {...where, status: 'failed', why: String(e)});
    } finally { await ctx.close(); }
  };

  const run = await runPlan(config, plan, measure), notes = [];
  // 同じ宣言を何ページにも写している案件があるので、同じ中身の宣言は1つと数える（どれかのページで当たればよい）
  const same = new Map();
  for (const p of config.pages) (p.allow ?? []).forEach((a, i) => { const k = JSON.stringify(a); same.set(k, [...(same.get(k) ?? []), {p, a, n: hits.get(p)[i]}]); });
  for (const group of same.values()) {
    const {a} = group[0], n = Math.max(...group.map(g => g.n)), of = group[0].p.name ?? group[0].p.url;
    const target = `allow ${a.check} ${a.selector}${a.by ? `（by ${a.by}）` : ''}`, at = {url: group[0].p.url, target, status: 'failed'}, say = `${group.length > 1 ? `${group.length} ページ` : of}・${target}`;
    const cite = citationError(a, decisions);
    if (cite) run.results.push({...at, check: 'decision', detail: cite});
    if (group.some(({p}) => whole.get(p) < plan.filter(u => u.p === p).length)) continue;       // 測れなかった画面があるうちは、当たらないとは言えない
    if (!n && TIMED.includes(a.check)) notes.push(`${say}: 今回は当たりませんでした`);
    else if (!n) run.results.push({...at, check: 'allow', detail: 'どの画面でも当たりません（宣言が古い）。消してください'});
    else if (a.measured && a.measured.count !== n) run.results.push({...at, check: 'allow', detail: `許した要素の数が、宣言と違います（1画面で最も多いとき 実測 ${n}・宣言 ${a.measured.count}）`});
    else notes.push(`${say}: 1画面で ${n} 個までの要素を許しました${a.measured || TIMED.includes(a.check) ? '' : '（数は宣言されていません）'} — ${sayWhy(a)}`);
  }
  // 点検から外した要素も、数と理由を出す（下書きだけに出る帯もあるので、当たらなくても落とさない）
  const outs = [...new Map([...(config.ignore ?? []), ...config.pages.flatMap(p => p.ignore ?? [])].map(g => [JSON.stringify(g), g])).values()];
  for (const g of outs) notes.push(`点検しない要素: ${g.selector} は1画面で ${skipped.get(g.selector) ?? 0} 件まで${skipped.get(g.selector) ? '' : '（どの画面にもありません）'} — ${g.why}`);
  const allows = [...new Map(config.pages.flatMap(p => p.allow ?? []).map(a => [JSON.stringify(a), a])).values()], loose = allows.filter(a => !a.measured && !TIMED.includes(a.check));
  const warnings = [...waiting(allows), ...unread(allows, decisions), ...(loose.length ? [`数を書いていない許し（allow）が ${loose.length} 種類あります。許した要素が増えても落ちません（measured.count を書くと落ちます）`] : [])];
  return {...(warnings.length ? {warnings} : {}), ...run, notes, limits: [
    '`texts.notSeen` は、宣言したスクロール位置では一度も画面に入らず、見ていない字の数です（名前は `texts.names`）',
    '一瞬消えたかは、画面の書き換えの間（遅い機械では 100ms 以上）に、消える動きと戻る動きが続けて足されて、両方とも終わると見逃します（消す transition のあとに戻す・親を消して戻す・消えるアニメーションのあとに出るアニメーション・スクリプトの動きを2つ続ける・逆回し）。この形は合格と出ても、確かめたことになりません',
    '他の要素に隠れるかは、スクロールしていない最初の画面だけで見ています（固定の見出しがスクロール中に重なるのは対象外）',
    'hover・focus で出る物は、CSS の規則を当てて測ります（スクリプトで出す物は hidden に数えます）',
    '閉じた shadow DOM の中は見られません。字の上にあれば「中を見られない物が上にある」と止めます（確かめたら allow で外せます）。スクリプトの setHTMLUnsafe などで作った物と、HTML に書いた物のうち、中の物が押せない形・差し込んだ子が見えている形（画面を覆う白い幕の中に札を差し込んだ形など）は見つけられません。スクリプトで作った押せない入れ物は、字の上に中の物が1つも無ければ通します',
    '疑似要素の線は、位置を見積もってから探します。疑似要素自身に zoom と位置のずれがある形と、拡大した疑似要素の離した外の線（outline-offset）は、字に重なっていても見逃すことがあります',
    'ぼかした影・行の中の要素（display: inline）の細い outline・字を直接持つ要素の、疑似要素か子の要素が自分の字に重なる形（ボタンの字の上に、同じボタンの ::after や中の span で描いた輪・白い箱など）は、覆いに数えていません',
    '押せる物の中の薄い色の層は、濃さが半分より薄ければ通すので、字が半分以上見えにくくなっても言わない形があります（mix-blend-mode: difference の層・::before と ::after に薄い色を1枚ずつ重ねた形。2枚の濃さは合わせて見ていません）',
    '「。」「、」など句読点だけの字は、枠に切れて欠けていても言わないことがあります',
    '字と背景の色の差（白い背景の白い字など）は見ていません',
    '縦書きの行の中の、字より少し大きい絵（行の高さの差の半分まで）のはみ出しは、横書きと違って数えません',
    'ホバーは宣言した要素だけ、高さは宣言した viewport だけを見ています',
    'Safari の操作バー・iOS 実機は見ていません',
    LINUX,
  ]};
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  try {
    const {values, positionals} = parseArgs({options: {jobs: {type: 'string'}}, allowPositionals: true});
    const config = JSON.parse(await readFile(positionals[0], 'utf8'));
    if (values.jobs !== undefined) config.jobs = Number(values.jobs);
    const result = await check(config);
    process.stdout.write(JSON.stringify(result, null, 2) + '\n');
    tell(result.results);
    process.exitCode = exitCode(result.results);
  } catch (e) { process.stderr.write(String(e) + '\n'); process.exitCode = 2; }
}
