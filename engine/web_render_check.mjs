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
// - #233: 意図した作りを違反に数えない。外した物は、型ごとの件数を結果の `passed` に出す（黙って捨てない）。
//   行の高さが字より低い縦のはみ出し・スクロール枠の外・何も塗っていない物の下・hover や focus で出る物。
//   allow には `by`（切った要素・上に重なった要素）を書ける。書けば、別の要素による指摘は残る
// - #218: `visible: [{selector, at}]` に、読めなければならない要素を書く。at は `load`（操作せずに全部読める）か
//   `scroll`（人がスクロールすれば読める）
// - #232: 1つの画面 × 幅と高さ × ブラウザを1件とし、`jobs`（--jobs N）で束に分けて並べて回す。最初の予定と
//   測り終えた件を突き合わせ、欠けがあれば 2。途中経過は $HARNESS_STAGE_PROGRESS に書く（時間切れでも残る）
//
// 判定は getBoundingClientRect・getComputedStyle・elementFromPoint・アニメーションのイベントだけで行う。
// **画像の見比べで合否を決めない**（見た目の評価はデザイナー本人）。
// 終了コード: 0 合格・1 確かめて違反・2 確かめられなかった（ブラウザが無い・動きが落ち着かない・宣言が足りない）。
import { appendFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { chromium, webkit } from 'playwright';

const CHECKS=['clipped','occluded','spill','unitWrap','brokenImage','hidden','flash','cancel','gap','overlap'];
const BY_CHECKS = ['clipped', 'occluded'];   // 相手（切った要素・上の要素）がある違反だけ、allow の by を書ける
const MIN_FRAMES=4;   // 動きの記録がこれより少なければ「見ていない」（stageshow の判定に倣う）

// ページの中に入れる記録係。読み込みの最初から動く
const INIT = () => {
  const S = window.__hr = {cancels: [], frames: 0, flashes: [], sampling: true, lastMut: performance.now()};
  // **ページの書き換えが止まったか**も見る。タイマーで1字ずつ出す作り（portfolio の reveal.js）は
  // CSS のアニメーションに出てこないので、それだけを待つと出し終わる前に数えてしまう（2026-11-03 実測）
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
  const opacity = el => { let o = 1; for (let n = el; n && n.nodeType === 1; n = n.parentElement) o *= parseFloat(getComputedStyle(n).opacity); return o; };
  S.opacity = opacity;
  // 違反に数えなかった物を、型ごとに要素の数で数える（同じ要素を、測る時点ごとに数え直さない・#233）
  S.passed = {};
  const passedSeen = {};
  S.pass = (kind, el) => {
    const seen = passedSeen[kind] ??= new WeakSet();
    if (!seen.has(el)) { seen.add(el); S.passed[kind] = (S.passed[kind] ?? 0) + 1; }
  };
  // その要素を切る祖先。position: fixed・absolute は、位置の基準にならない祖先には切られない
  S.clippers = el => {
    const out = [], root = getComputedStyle(document.documentElement);
    let pos = getComputedStyle(el).position;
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
  // 上に重なった要素が、その点に何かを塗っているか（#233）
  const alpha = color => {
    const m = /^rgba?\(([^)]+)\)$/.exec(color);
    if (m) { const v = m[1].split(/[ ,/]+/).filter(Boolean); return v.length > 3 ? parseFloat(v[3]) / (v[3].endsWith('%') ? 100 : 1) : 1; }
    const s = /\/\s*([\d.]+)(%?)\s*\)$/.exec(color);
    return color === 'transparent' ? 0 : s ? parseFloat(s[1]) / (s[2] ? 100 : 1) : 1;
  };
  const back = cs => cs.backgroundImage !== 'none' || (cs.backdropFilter && cs.backdropFilter !== 'none') ? 2 : alpha(cs.backgroundColor);
  // 返す値: 0 塗っていない・0〜1 塗りの濃さ・2 画像など、濃さを決められない塗り
  S.paint = (el, x, y) => {
    const o = opacity(el);
    if (o < 0.05) return 0;
    const cs = getComputedStyle(el), tag = el.tagName.toLowerCase();
    if (['img', 'video', 'canvas', 'iframe', 'object', 'embed'].includes(tag)) return 2;
    if (el.namespaceURI === 'http://www.w3.org/2000/svg' && tag !== 'svg') return 2;
    let v = back(cs);
    for (const pseudo of ['::before', '::after']) {
      const ps = getComputedStyle(el, pseudo);
      if (!['none', 'normal'].includes(ps.content) && ps.display !== 'none' && parseFloat(ps.opacity) >= 0.05) v = Math.max(v, back(ps));
    }
    if (['input', 'textarea', 'select', 'button', 'progress', 'meter'].includes(tag)) {
      const texty = tag === 'textarea' || (tag === 'input' && !['checkbox', 'radio', 'range', 'color', 'file', 'button', 'submit', 'reset', 'image'].includes(el.type));
      if (texty) { if (el.value || el.placeholder) v = 2; }
      else if (cs.appearance !== 'none' && !(tag === 'button' && !v)) v = 2;
      else if (tag === 'select' || (tag === 'input' && el.value && ['button', 'submit', 'reset'].includes(el.type))) v = 2;
    }
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || !n.textContent.trim()) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      if ([...range.getClientRects()].some(r => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom)) v = 2;
    }
    return v === 2 ? 2 : v * o;
  };
  // 点の上に重なっている要素を、上から順に。押せない要素（pointer-events: none）も当たり判定に入れる
  S.over = (el, x, y, skip) => {
    const out = [];
    for (const h of document.elementsFromPoint(x, y)) {
      if (h === el || el.contains(h) || h.contains(el)) break;
      if (!skip(h)) out.push(h);
    }
    return out;
  };
  S.hittable = on => {
    if (!on) { S.hitStyle?.remove(); S.hitStyle = null; return; }
    S.hitStyle = document.createElement('style');
    S.hitStyle.textContent = '*, *::before, *::after { pointer-events: auto !important; }';
    document.documentElement.append(S.hitStyle);
  };
  // hover・focus の規則が、この要素を見えるようにするか（CSS に書かれた物だけ。スクリプトで出す物は分からない）。
  // **自分自身の hover は数えない。**「重ねると少し薄くなるボタン」が、壊れて隠れたままでも通ってしまうため
  S.revealed = el => {
    const need = [];
    for (let n = el; n && n.nodeType === 1; n = n.parentElement)
      if (parseFloat(getComputedStyle(n).opacity) < 0.05) need.push(['opacity', n]);
    if (getComputedStyle(el).visibility === 'hidden') need.push(['visibility', el]);
    const met = new Set(), pseudo = /(?<!\\):(hover|focus-within|focus-visible|focus)(?![\w-])/g;
    const walk = (rules, parent) => {
      for (const r of rules) {
        if (r.media && r.type === 4 && !matchMedia(r.media.mediaText).matches) continue;
        let sel = parent;
        if (r.selectorText !== undefined)
          sel = !parent ? r.selectorText : r.selectorText.includes('&') ? r.selectorText.replaceAll('&', `:is(${parent})`) : `:is(${parent}) ${r.selectorText}`;
        if (r.style && sel && pseudo.test(sel)) {
          pseudo.lastIndex = 0;
          const rest = sel.replace(pseudo, (_, k) => k === 'hover' ? ':where(:not([data-hr-self]))' : ':where(*)');
          need.forEach(([prop, node], i) => {
            const v = r.style.getPropertyValue(prop);
            if (!v || (prop === 'opacity' ? !(parseFloat(v) >= (v.trim().endsWith('%') ? 90 : 0.9)) : v !== 'visible')) return;
            node.setAttribute('data-hr-self', '');
            try { if (prop === 'opacity' ? node.matches(rest) : node.closest(rest)) met.add(i); } catch { /* 読めない書き方は「出ない」のまま */ }
            node.removeAttribute('data-hr-self');
          });
        }
        pseudo.lastIndex = 0;
        if (r.cssRules) walk(r.cssRules, sel);
      }
    };
    for (const sheet of [...document.styleSheets, ...document.adoptedStyleSheets]) {
      if (sheet.disabled) continue;
      let rules; try { rules = sheet.cssRules; } catch { S.unreadable = true; continue; }
      walk(rules, '');
    }
    return need.length > 0 && need.every((_, i) => met.has(i));
  };
  const state = new WeakMap();
  const tick = () => {
    if (!S.sampling) return;
    S.frames++;
    const els = document.querySelectorAll('img, svg, [data-render-watch]');
    let i = 0;
    for (const el of els) {
      if (++i > 400) break;
      const r = el.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0 || r.bottom < 0 || r.top > innerHeight) continue;
      const o = opacity(el) * (getComputedStyle(el).visibility === 'hidden' ? 0 : 1);
      const s = state.get(el) || {seen: false, dipped: false};
      if (o > 0.5) { if (s.dipped) S.flashes.push(desc(el)); s.seen = true; s.dipped = false; }
      else if (o < 0.05 && s.seen) s.dipped = true;
      state.set(el, s);
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
};

// 画面の中で集める。allow は {check, selector, by} の配列、ignore は selector の配列（#192）
function collect({allow, ignore}) {
  const S = window.__hr, desc = S.desc, out = [];
  const ignored = el => ignore.some(sel => el.closest(sel));
  // by は「切った要素」「上に重なった要素」。書いてあれば、その相手による指摘だけを許す（#233）
  const allowed = (check, el, by) => allow.some(a => a.check === check && el.closest(a.selector)
    && (!a.by || (by && (check === 'clipped' ? by.matches(a.by) : by.closest(a.by)))));
  const push = (check, el, detail, by) => {
    if (allowed(check, el, by)) return false;
    out.push({check, target: desc(el), detail, ...(by ? {by: desc(by)} : {})});
    return true;
  };
  const vw = innerWidth, vh = innerHeight;
  const shown = el => { const cs = getComputedStyle(el); return cs.display !== 'none' && !el.closest('[aria-hidden="true"]'); };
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
  // 押せない要素を控えてから、当たり判定のあいだだけ全部を押せるようにする
  const pressable = new Map();
  for (const el of document.querySelectorAll('body *')) if (getComputedStyle(el).pointerEvents === 'none') pressable.set(el, false);
  S.hittable(true);
  for (const el of textEls) {
    const r = el.getBoundingClientRect();
    if (!inView(r)) continue;
    const cs = getComputedStyle(el);
    // 自分の枠からはみ出す（自分では切っていない）
    if (cs.display !== 'inline' && cs.overflowX === 'visible' && cs.overflowY === 'visible'
        && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) && el.clientWidth > 0) {
      // 行の高さが字の高さより低いと、字の上下が行からはみ出る（行の高さ 100% など）。その分だけの縦のはみ出しは数えない
      const own = document.createRange();
      const glyph = Math.max(0, ...[...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim())
        .flatMap(n => { own.selectNodeContents(n); return [...own.getClientRects()].map(q => q.height); }));
      const lineHeight = parseFloat(cs.lineHeight);
      if (el.scrollWidth <= el.clientWidth + 1 && lineHeight < glyph
          && el.scrollHeight - el.clientHeight <= Math.ceil((glyph - lineHeight) / 2) + 1) S.pass('行の高さによる縦のはみ出し', el);
      else push('spill', el, `中身 ${el.scrollWidth}×${el.scrollHeight} / 枠 ${el.clientWidth}×${el.clientHeight}`);
    }
    const ancestors = [];
    for (let p = el; p && p !== document.documentElement; p = p.parentElement) {
      ancestors.push({el: p, style: getComputedStyle(p), rect: p === el ? r : p.getBoundingClientRect()});
    }
    const range = document.createRange();
    const linesByText = [];
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || !n.textContent.trim()) continue;
      range.selectNodeContents(n);
      linesByText.push([...range.getClientRects()]);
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
        const x = line.left + line.width / 2, y = line.top + line.height / 2;
        if (x < 0 || y < 0 || x >= vw || y >= vh) continue;
        if (x < cl || x > cr || y < ct || y > cb) continue;   // 切られて描画されない行
        if (x < sl || x > sr || y < st || y > sb) { S.pass('スクロール枠の外', el); continue; }
        // ignore に書いた要素は、上に重なっていても無いものとして、その下の要素を相手にする（#192）
        const cover = S.over(el, x, y, ignored).find(h => {
          const v = S.paint(h, x, y);
          if (v === 0) { S.pass('何も塗っていない物の下', el); return false; }
          // 押せない飾り（薄いぼかし・影など）は、完全に塗りつぶしているときだけ「隠れている」とする
          if (pressable.get(h) === false && v < 0.95) { S.pass('押せない薄い飾りの下', el); return false; }
          if (allowed('occluded', el, h)) return false;
          return true;
        });
        if (cover) { push('occluded', el, `${desc(cover)} の下になっている`, cover); break; }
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
  // 隠れたままの画像・字、壊れた画像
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
    if (S.revealed(el)) S.pass('hover・focus で出る物', el);
    else push('hidden', el, `見えない（不透明度 ${o.toFixed(2)}）`);
  }
  // 動きのイベントは要素ではなく名前で残るので、許可は名前で突き合わせる
  const named = (sel, d) => [...document.querySelectorAll(sel)].some(el => desc(el) === d);
  const allowedName = (check, d) => ignore.some(sel => named(sel, d))
    || allow.some(a => a.check === check && named(a.selector, d));
  for (const c of S.cancels) if (!allowedName('cancel', c.target)) out.push({check: 'cancel', target: c.target, detail: `${c.type} ${c.name}`});
  for (const t of new Set(S.flashes)) if (!allowedName('flash', t)) out.push({check: 'flash', target: t, detail: '一度見えてから消えた'});
  S.cancels = []; S.flashes = [];
  return out;
}

// #218: 読めなければならない要素が、画面と全部の枠の見える範囲に入り、何にも覆われていないか。
// at が 'scroll' なら、**人が動かせる枠だけ**を動かしてから見る（overflow: hidden は、スクリプトなら動くが人は動かせない）
function seen({selector, at, ignore}) {
  const S = window.__hr, ignored = el => ignore.some(sel => el.closest(sel));
  const els = [...document.querySelectorAll(selector)];
  if (!els.length) return [{target: selector, detail: '要素がありません'}];
  const scrolls = v => v === 'auto' || v === 'scroll', cuts = v => v !== 'visible';
  const box = p => { const q = p.getBoundingClientRect(), l = q.left + p.clientLeft, t = q.top + p.clientTop; return {l, t, r: l + p.clientWidth, b: t + p.clientHeight}; };
  const out = [];
  for (const el of els) {
    const texts = [...el.querySelectorAll('*'), el].filter(n => [...n.childNodes].some(c => c.nodeType === 3 && c.textContent.trim()));
    const lines = () => {
      const all = [];
      for (const n of texts) for (const c of n.childNodes) {
        if (c.nodeType !== 3 || !c.textContent.trim()) continue;
        const range = document.createRange(); range.selectNodeContents(c);
        for (const q of range.getClientRects()) if (q.width > 0) all.push([n, q]);
      }
      return all.length ? all : [[el, el.getBoundingClientRect()]];
    };
    // 1行（字が無ければ要素全体）が読めない理由。読めるなら null
    const why = (n, q) => {
      if (q.width <= 0 || q.height <= 0) return '大きさがありません（表示されていません）';
      if (S.opacity(n) < 0.05 || getComputedStyle(n).visibility === 'hidden') return '見えません（不透明度か visibility）';
      const view = {l: 0, t: 0, r: innerWidth, b: innerHeight}, name = {l: '左', t: '上', r: '右', b: '下'};
      const out = (b, x, y) => (x && q.left < b.l - 0.5 && 'l') || (x && q.right > b.r + 0.5 && 'r') || (y && q.top < b.t - 0.5 && 't') || (y && q.bottom > b.b + 0.5 && 'b');
      for (const {el: p, cs} of S.clippers(n)) {
        const side = out(box(p), cuts(cs.overflowX), cuts(cs.overflowY));
        if (side) return `${S.desc(p)} の見える範囲の${name[side]}に出ています`;
      }
      const side = out(view, true, true);
      if (side) return `画面の${name[side]}に出ています`;
      const x = (q.left + q.right) / 2, y = (q.top + q.bottom) / 2;
      const cover = S.over(n, x, y, ignored).find(h => S.paint(h, x, y) > 0.05);
      return cover ? `${S.desc(cover)} の下になっています` : null;
    };
    const before = [];
    const move = (p, x, y) => { before.push([p, p.scrollLeft, p.scrollTop]); p.scrollTo({left: p.scrollLeft + x, top: p.scrollTop + y, behavior: 'instant'}); };
    const reach = (n, i) => {
      if (el.closest('[inert]')) return;
      const rect = () => lines()[i][1];
      for (const {el: p, cs} of S.clippers(n)) {
        const b = box(p), q = rect();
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
        const [n, q] = lines()[i], reason = why(n, q);
        if (reason) { out.push({target: S.desc(el), detail: `${at === 'load' ? '最初の表示で読めません' : 'スクロールしても読めません'}（${count} 行中 ${i + 1} 行目）: ${reason}`}); break; }
      }
    } finally {
      for (const [p, x, y] of before.reverse()) p.scrollTo({left: x, top: y, behavior: 'instant'});
      S.hittable(false);
    }
  }
  return out;
}

async function settle(page, ms) {
  // 有限の動きが走り終わり、**ページの書き換えが 0.3 秒止まる**まで待つ（繰り返し続ける飾りの動きは待たない）
  try {
    await page.waitForFunction(() => document.getAnimations().every(a => {
      if (a.playState !== 'running') return true;
      const t = a.effect && a.effect.getComputedTiming ? a.effect.getComputedTiming() : null;
      return t && t.endTime === Infinity;
    }) && performance.now() - window.__hr.lastMut > 300, null, {timeout: ms, polling: 50});
    await page.waitForTimeout(100);
    return true;
  } catch { return false; }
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

// 測る予定の全件（ブラウザ × 画面 × 幅と高さ）。名前は1件ずつ違う
function planOf(config, browsers) {
  const plan = [], used = new Map();
  for (const browser of browsers) for (const p of config.pages) for (const vp of p.viewports) {
    const base = `${browser} ${vp.width}x${vp.height} ${p.name ?? p.url}`.replace(/\s+/g, ' '), n = (used.get(base) ?? 0) + 1;
    used.set(base, n);
    plan.push({browser, p, vp, id: n > 1 ? `${base}（${n}つ目）` : base});
  }
  return plan;
}

// 途中経過。段の実行役（stage_run.py）が、時間切れのときに「測った物・測っていない物」を言うために読む
function progress(kind, id) {
  if (process.env.HARNESS_STAGE_PROGRESS) appendFileSync(process.env.HARNESS_STAGE_PROGRESS, `${kind}\t${id}\n`);
}

export async function check(config) {
  validate(config);
  const settleMs = config.settleMs ?? 5000;
  const results = [];
  const browsers = ['chromium', 'webkit'].filter(n => (config.browsers ?? ['chromium', 'webkit']).includes(n));
  const plan = planOf(config, browsers);
  if (!plan.length) throw new Error('測るブラウザがありません（対象0件）');
  const jobs = config.jobs ?? 1;
  if (!Number.isInteger(jobs) || jobs < 1) throw new Error(`jobs は 1 以上の整数で書きます: ${jobs}`);
  for (const u of plan) progress('plan', u.id);

  const measure = async (browser, {browser: name, p, vp}, results) => {
    const allow = (p.allow ?? []).map(a => ({check: a.check, selector: a.selector, by: a.by}));
    const ignore = [...(config.ignore ?? []), ...(p.ignore ?? [])].map(g => g.selector);
    const scope = {allow, ignore};
    const where = {browser: name, url: p.url, ...(p.name ? {name: p.name} : {}), viewport: `${vp.width}x${vp.height}`};
    const ctx = await browser.newContext({viewport: vp, reducedMotion: 'no-preference'});
    const page = await ctx.newPage();
    try {
      await page.addInitScript(INIT);
      const response = await page.goto(p.url, {waitUntil: 'load'});
      // 404 などの画面を、ふつうの画面として測らない（#217）。その番号が正しい画面は status に書く
      const code = response && /^https?:/.test(p.url) ? response.status() : null;
      if (code !== null && (p.status !== undefined ? code !== p.status : code >= 400)) {
        results.push({...where, status: 'failed', check: 'status', target: p.url, detail: `HTTP ${code} が返りました（${p.status !== undefined ? `宣言は ${p.status}` : '宣言が無いので 400 未満が要ります'}）。中身は測っていません`});
        return;
      }
      if (!await settle(page, settleMs)) { results.push({...where, status: 'unverified', why: `${settleMs}ms たっても動きが落ち着きません（測れません）`}); return; }
      // 動きの無いページは一瞬で落ち着くので、記録が最低枚数たまるまで待つ
      await page.waitForFunction(n => window.__hr.frames >= n, MIN_FRAMES, {timeout: 2000}).catch(() => {});
      const frames = await page.evaluate(() => window.__hr.frames);
      if (frames < MIN_FRAMES) { results.push({...where, status: 'unverified', why: `動きの記録が ${frames} 枚しかありません（見ていません）`}); return; }
      const findings = [];
      const add = (phase, list) => findings.push(...list.map(f => ({...f, phase})));
      add('読み込み直後', await page.evaluate(collect, scope));
      for (const v of p.visible ?? [])
        add(v.at === 'load' ? '最初の表示' : 'スクロールして届くか', (await page.evaluate(seen, {...v, ignore})).map(f => ({check: 'unseen', ...f})));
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
        add(`スクロール ${y}px`, (await page.evaluate(collect, scope)).filter(f => !['occluded', 'cancel'].includes(f.check)));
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
        await page.mouse.move(0, 0);
        await settle(page, settleMs);
        add(`ホバーの後（${sel}）`, await page.evaluate(collect, scope));
      }
      // 要素どうしの間隔と重なり（高さごとに測る・#177）
      await page.evaluate(() => window.scrollTo(0, 0));
      for (const g of p.gaps ?? []) {
        const m = await page.evaluate(({a, b, axis}) => {
          const A = document.querySelector(a), B = document.querySelector(b);
          if (!A || !B) return null;
          const ra = A.getBoundingClientRect(), rb = B.getBoundingClientRect();
          return axis === 'x' ? rb.left - ra.right : rb.top - ra.bottom;
        }, {a: g.a, b: g.b, axis: g.axis ?? 'y'});
        if (m === null) { findings.push({check: 'gap', target: `${g.a} → ${g.b}`, detail: '要素がありません', phase: '間隔'}); continue; }
        if (Math.abs(m - g.gap) > (g.tolerance ?? 1)) findings.push({check: 'gap', target: `${g.a} → ${g.b}`, detail: `間隔 ${m.toFixed(1)}px（Figma ${g.gap}px）`, phase: '間隔'});
      }
      for (const [a, b] of p.noOverlap ?? []) {
        const area = await page.evaluate(({a, b}) => {
          const A = document.querySelector(a), B = document.querySelector(b);
          if (!A || !B) return -1;
          const ra = A.getBoundingClientRect(), rb = B.getBoundingClientRect();
          return Math.max(0, Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left)) * Math.max(0, Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top));
        }, {a, b});
        if (area !== 0) findings.push({check: 'overlap', target: `${a} × ${b}`, detail: area < 0 ? '要素がありません' : `${area.toFixed(0)}px² 重なっている`, phase: '重なり'});
      }
      for (const f of findings) results.push({...where, status: 'failed', ...f});
      results.push({...where, status: 'checked', findings: findings.length, frames, passed: await page.evaluate(() => window.__hr.passed),
        ...(await page.evaluate(() => window.__hr.unreadable) ? {note: '読めないスタイルシートがあります（hover・focus で出る物を見分けられないことがあります）'} : {})});
    } catch (e) {
      results.push({...where, status: 'failed', why: String(e)});
    } finally { await ctx.close(); }
  };

  // 束ごとに自分のブラウザを起こす。1つの束のブラウザが落ちても、ほかの束は続く
  const done = new Set();
  const bundle = async units => {
    let browser, name;
    try {
      for (const u of units) {
        if (u.browser !== name) {
          if (browser) await browser.close();
          browser = null; name = u.browser;
          browser = await (name === 'chromium' ? chromium : webkit).launch({headless: true, ...(name === 'chromium' && config.chromiumChannel ? {channel: config.chromiumChannel} : {})});
        }
        const own = [];
        await measure(browser, u, own);
        results.push(...own);
        if (own.some(r => r.status === 'unverified')) continue;      // 測れなかった件は「測った」に入れない
        done.add(u.id);
        progress(own.some(r => r.status === 'failed') ? 'failed' : 'done', u.id);
      }
    } catch (e) {
      results.push({browser: name, status: 'unverified', why: String(e)});
    } finally { if (browser) await browser.close().catch(() => {}); }
  };
  // ブラウザごとに分ける（1つが起きなくても、もう1つは測る）。その中を束に分ける
  for (const name of browsers) {
    const units = plan.filter(u => u.browser === name), n = Math.min(jobs, units.length);
    await Promise.all(Array.from({length: n}, (_, k) => bundle(units.filter((_, i) => i % n === k))));
  }
  // **予定の全件と突き合わせる。**欠けがあれば、違反が無くても確かめられなかった（2）
  const left = plan.filter(u => !done.has(u.id)).map(u => u.id);
  if (left.length) results.push({status: 'unverified', why: `${plan.length} 件のうち ${left.length} 件を測っていません`, left});
  return {results, plan: {total: plan.length, measured: done.size, left}, limits: [
    '他の要素に隠れるかは、スクロールしていない最初の画面だけで見ています（固定の見出しがスクロール中に重なるのは対象外）',
    'hover・focus で出る物は、CSS に書かれた規則だけで見分けます（スクリプトで出す物は hidden に数えます）',
    'ホバーは宣言した要素だけ、高さは宣言した viewport だけを見ています',
    'Safari の操作バー・iOS 実機は見ていません',
  ]};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const {values, positionals} = parseArgs({options: {jobs: {type: 'string'}}, allowPositionals: true});
    const config = JSON.parse(await readFile(positionals[0], 'utf8'));
    if (values.jobs !== undefined) config.jobs = Number(values.jobs);
    const result = await check(config);
    process.stdout.write(JSON.stringify(result, null, 2) + '\n');
    process.exitCode = result.results.some(r => r.status === 'unverified') ? 2 : result.results.some(r => r.status === 'failed') ? 1 : 0;
  } catch (e) { process.stderr.write(String(e) + '\n'); process.exitCode = 2; }
}
