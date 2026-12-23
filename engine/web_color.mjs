// 色を読む共通の部品（#246・#230）。単体では動かない
//
// - resolver: Figma の変数の書き出し（export_variables.js）から、行に書かれた色の名前を値にする（モード・別名・不透明度）
// - installColor: ページの中で、CSS の色を数値にする・要素の下に見えている背景の色を重ねて出す
// - contrast: WCAG の対比

// #rrggbb か #rrggbbaa を [r, g, b, a] に
export const fromHex = h => /^#[0-9a-f]{6}([0-9a-f]{2})?$/i.test(h ?? '') ? [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)).concat(h.length === 9 ? parseInt(h.slice(7), 16) / 255 : 1) : null;
export const toHex = c => '#' + c.slice(0, 3).map(v => Math.round(v).toString(16).padStart(2, '0')).join('') + (c[3] < 0.995 ? Math.round(c[3] * 255).toString(16).padStart(2, '0') : '');
export const sameColor = (a, b) => a.slice(0, 3).every((v, i) => Math.abs(v - b[i]) <= 2) && Math.abs(a[3] - b[3]) <= 0.02;
const lum = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
export const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

// 変数の名前を値にする関数を返す。modes は {コレクション名: モード名}（画面の行の modes=）。決められなければ {unread: 理由}
export function resolver(doc) {
  const by = new Map();
  for (const [col, c] of Object.entries(doc.collections ?? {})) for (const v of c.variables ?? []) by.set(v.name, [...(by.get(v.name) ?? []), {col, c, v}]);
  const variable = (name, modes, prefer, deep = 0) => {
    const hit = by.get(name) ?? [];
    if (hit.length !== 1) return {unread: hit.length ? `同じ名前の変数が ${hit.length} つあります: ${name}` : `変数の書き出しにありません: ${name}`};
    if (deep > 20) return {unread: `別名がひと回りしています: ${name}`};
    const {col, c, v} = hit[0], names = Object.keys(v.values);
    // 明示したモード → 指した側と同じ名前のモード → 既定のモード。どれも無ければ、1つしか無いときだけ決まる
    const mode = [modes[col], prefer, c.defaultMode].find(m => m && names.includes(m)) ?? (names.length === 1 ? names[0] : null);
    if (mode === null) return {unread: `どのモードの値か決まりません: ${name}`};
    return value(v.values[mode], modes, mode, deep + 1, name);
  };
  const value = (raw, modes, prefer, deep, name) => {
    if (typeof raw === 'number' || typeof raw === 'string') return {value: raw};
    if (raw?.alias) return variable(raw.alias, modes, prefer, deep);
    if (raw?.color !== undefined && raw.opacity !== undefined) {
      const c = value(raw.color, modes, prefer, deep, name), o = value(raw.opacity, modes, prefer, deep, name), rgb = fromHex(c.value);
      if (!rgb || typeof o.value !== 'number') return {unread: c.unread ?? o.unread ?? `読めない色です: ${name}`};
      return {value: toHex([rgb[0], rgb[1], rgb[2], rgb[3] * o.value / 100])};
    }
    return {unread: `読めない値です: ${name}`};
  };
  return {variable, color(fill, modes) {
    if (/^SOLID:#/.test(fill)) return {value: fill.slice(6)};
    if (/[+>]|^(GRADIENT|IMAGE|VIDEO|PATTERN)/.test(fill)) return {unread: '単色ではない塗りです'};
    const r = variable(fill, modes);
    return r.unread || fromHex(r.value) ? r : {unread: `色ではない値です: ${fill}`};
  }};
}

// ページの中に置く道具（window.__hc）
export function installColor() {
  if (window.__hc) return;
  const ctx = Object.assign(document.createElement('canvas'), {width: 1, height: 1}).getContext('2d', {willReadFrequently: true}), seen = new Map();
  const rgba = css => {
    if (!seen.has(css)) {
      ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = '#000'; ctx.fillStyle = css; ctx.fillRect(0, 0, 1, 1);
      const d = ctx.getImageData(0, 0, 1, 1).data, m = /^rgba?\(([\d.]+), ([\d.]+), ([\d.]+)(?:, ([\d.]+))?\)$/.exec(css);
      seen.set(css, m ? [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : +m[4]] : [d[0], d[1], d[2], d[3] / 255]);
    }
    return seen.get(css);
  };
  const over = (top, under) => { const a = top[3] + under[3] * (1 - top[3]); return a ? [0, 1, 2].map(i => (top[i] * top[3] + under[i] * under[3] * (1 - top[3])) / a).concat(a) : [0, 0, 0, 0]; };
  // 上から順の要素の並びで、見えている背景の色を重ねる。絵やグラデーションがあれば unsure
  const stack = els => {
    let c = [0, 0, 0, 0];
    for (const el of els) {
      const cs = getComputedStyle(el);
      if (cs.backgroundImage !== 'none' || ['IMG', 'VIDEO', 'CANVAS', 'SVG', 'PICTURE', 'IFRAME'].includes(el.tagName.toUpperCase())) return {color: c, unsure: true};
      c = over(c, rgba(cs.backgroundColor));
      if (c[3] >= 0.999) break;
    }
    return {color: over(c, [255, 255, 255, 1]), unsure: false};
  };
  const up = el => { const out = []; for (let n = el; n; n = n.parentElement ?? n.getRootNode().host) out.push(n); return out; };
  const desc = el => { const t = (el.innerText ?? el.value ?? '').trim().replace(/\s+/g, ' ').slice(0, 20); return el.tagName.toLowerCase() + (el.id ? '#' + el.id : typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\s+/)[0] : '') + (t ? `「${t}」` : ''); };
  window.__hc = {rgba, over, stack, up, desc};
}

// ページの中で測る色。kind は text（字の色。中の字が全部同じ色のときだけ決まる）か fill（背景の色）
export function measureColors(nodes) {
  const H = window.__hc;
  // 自分と祖先の不透明度を掛ける。色を変えずに薄くした字も、色の違いとして出る
  const veil = el => { let o = 1, mixed = null; for (const n of H.up(el)) { const c = getComputedStyle(n); o *= parseFloat(c.opacity); if (c.filter !== 'none') mixed ??= `${H.desc(n)} の filter`; if (c.mixBlendMode !== 'normal') mixed ??= `${H.desc(n)} の重ね方（mix-blend-mode）`; } return {o, mixed}; };
  const faded = (c, o) => [c[0], c[1], c[2], c[3] * o];
  return Object.fromEntries(Object.entries(nodes).map(([id, {sel, kind}]) => {
    const el = [...document.querySelectorAll(sel)].find(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
    if (!el) return [id, {unread: '画面にありません'}];
    const own = veil(el);
    if (own.mixed) return [id, {unread: `${own.mixed}で、見える色が変わっています`}];
    if (kind === 'fill' || kind === 'none') {
      const cs = getComputedStyle(el), back = H.rgba(cs.backgroundColor);
      if (cs.backgroundImage !== 'none') return [id, {unread: '背景が絵かグラデーションです'}];
      if (kind === 'none') {                         // 参照に塗りが無い枠。塗っていても、下に見える色と同じなら見え方は変わらない
        const s = back[3] > 0 && el.parentElement ? H.stack(H.up(el.parentElement)) : null;
        return [id, {color: faded(back, own.o), clear: !s || (!s.unsure && [0, 1, 2].every(i => Math.abs(H.over(back, s.color)[i] - s.color[i]) <= 2))}];
      }
      if (back[3] > 0) return [id, {color: faded(back, own.o)}];
      const s = H.stack(H.up(el));                   // 自分では塗っていない。下に見えている色で比べる
      return [id, s.unsure ? {unread: '下にある背景が絵かグラデーションです'} : {color: s.color}];
    }
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), found = new Map();
    for (let t; (t = walk.nextNode());) if (t.data.trim() && t.parentElement.getClientRects().length) {
      const c = getComputedStyle(t.parentElement), v = veil(t.parentElement);
      if (v.mixed) return [id, {unread: `${v.mixed}で、見える色が変わっています`}];
      const color = faded(H.rgba(c.webkitTextFillColor || c.color), v.o); found.set(color.map(n => n.toFixed(3)).join(), color);
    }
    if (!found.size && 'value' in el) { const c = getComputedStyle(el); found.set('', faded(H.rgba(c.webkitTextFillColor || c.color), own.o)); }
    const all = [...found.values()];
    if (!all.length) return [id, {unread: '字がありません'}];
    return [id, all.length > 1 ? {colors: all} : {color: all[0]}];
  }));
}
