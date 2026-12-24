// VariablesとText/Effect/Color Stylesを全モードで書き出す。案件はCOLLECTION_SCOPEを指定する。
//
// **use_figma の戻りは約 20KB で切れます。**1つのコレクションだけで 42KB になった案件があるので、収まらないときは
// 自分で分けて返します（#239）。戻りに `"$part": {"n": 0, "of": 4}` があったら、下の PART を 1・2・3 に替えて回し、
// 返ってきた物をそのままファイルに置いて `tools/variables_join.py` でつなぎます（欠け・写し間違いは、ハッシュで止まります）。
// 収まるときは、これまでと同じ形をそのまま返します。
function val(n, key) {
  let v;
  try { v = n[key]; } catch (e) { return null; }
  if (typeof v === 'symbol') return 'MIXED';
  return v === undefined ? null : v;
}
const r2 = x => Math.round(x * 100) / 100;
const hex = c => {
  const to = x => Math.round(x * 255).toString(16).padStart(2, '0');
  return '#' + to(c.r) + to(c.g) + to(c.b) + (c.a != null && c.a < 1 ? to(c.a) : '');
};
const ALIASED = new Set();   // 別名・スタイルが指した変数の ID
const nameOfVar = async id => { ALIASED.add(id); const v = await figma.variables.getVariableByIdAsync(id); if (!v) throw new Error('別名参照を取得できません: ' + id); return v.name; };
/** 値の形が分からず、そのまま書けなかったもの。`$meta.読めなかったもの` に入る（#239） */
const NOT_READ = [];
const isAlias = x => !!x && x.type === 'VARIABLE_ALIAS';
const isRgb = x => !!x && [x.r, x.g, x.b].every(v => typeof v === 'number');
/**
 * 変数の値1つ。**別名に不透明度を掛けた色（VariableComposedColor）は `{ color, opacity }` のまま書く**（#239）。
 *
 * それまで別名でない色を全部 r/g/b と見て hex に入れていたため、`#NaNNaNNaN` という値になっていた。
 * color は `{ alias }` か `#hex`、opacity は 0〜100 の数か `{ alias }`。**一番外に `alias` を置かない**
 * （置くと、不透明度を知らない読み手が、不透明の色として黙って使う）。
 * 知らない形は `{ unread }` で残して名指しする（壊れた値を書かない）。
 */
async function valueOf(raw, type, where) {
  if (isAlias(raw)) return { alias: await nameOfVar(raw.id) };
  if (type === 'COLOR' && raw && typeof raw === 'object') {
    if (isRgb(raw)) return hex(raw);
    const { color, opacity } = raw;
    if ((isAlias(color) || isRgb(color)) && (isAlias(opacity) || typeof opacity === 'number')) {
      return { color: isAlias(color) ? { alias: await nameOfVar(color.id) } : hex(color),
               opacity: isAlias(opacity) ? { alias: await nameOfVar(opacity.id) } : r2(opacity) };
    }
    NOT_READ.push({ variable: where, fields: Object.keys(raw), why: '色の値の形が分からない' });
    return { unread: JSON.stringify(raw) };
  }
  return typeof raw === 'number' ? r2(raw) : raw;
}
const boundNames = async bv => {
  const o = {};
  for (const [k, b] of Object.entries(bv || {})) {
    if (Array.isArray(b)) continue;
    if (b && b.id) o[k] = await nameOfVar(b.id);
  }
  return o;
};

const out = { $meta: {
  source: 'Figma Plugin API（getLocalVariableCollectionsAsync / getLocalTextStylesAsync / getLocalEffectStylesAsync / getLocalPaintStylesAsync）',
  fileKey: figma.fileKey ?? null,
  note: 'この書き出しを design/gen/gen_tokens.py が読む。手で編集しない',
}, collections: {}, textStyles: [], effectStyles: [], colorStyles: [] };

// この案件の生成器が扱うコレクションだけを読む。Figmaの作業用コレクションは取り込まない。
const PART = 0;               // 何番目を返すか（1回に収まらなかったときだけ 1 以上にする）
const COLLECTION_SCOPE = []; // 空なら全コレクション。絞るときは案件が指定する。
out.$meta.collectionScope = COLLECTION_SCOPE;

const LISTED = new Set(), SKIPPED = new Set();   // 一覧に出た変数 / 範囲の外と宣言したコレクション
for (const col of await figma.variables.getLocalVariableCollectionsAsync()) {
  for (const id of col.variableIds) LISTED.add(id);
  if (COLLECTION_SCOPE.length && !COLLECTION_SCOPE.includes(col.name)) SKIPPED.add(col.id);
  if (COLLECTION_SCOPE.length && !COLLECTION_SCOPE.includes(col.name)) continue;
  const modes = col.modes.map(m => m.name);
  if (new Set(modes).size !== modes.length || out.collections[col.name]) throw new Error('コレクションまたはモード名が重複しています: ' + col.name);
  const rows = [];
  for (const id of col.variableIds) {
    const v = await figma.variables.getVariableByIdAsync(id);
    if (!v) throw new Error('変数を取得できません: ' + id);
    const row = { name: v.name, type: v.resolvedType, values: {} };
    for (const m of col.modes) {
      const raw = v.valuesByMode[m.modeId];
      if (raw === undefined) throw new Error('モードの値がありません: ' + v.name + '/' + m.name);
      row.values[m.name] = await valueOf(raw, v.resolvedType, col.name + '/' + v.name + '/' + m.name);
    }
    row.scopes = v.scopes;
    // **key を書く**（候補6・2026-11-03）。作り直すと key が変わり、使う側のつながりが切れる
    if (v.key) row.key = v.key;
    // **id も書く**（#179・2026-11-03）。REST は変数を id でしか返さないので、名前に引く対応表になる
    row.id = v.id;
    if (v.description) row.description = v.description;
    rows.push(row);
  }
  // **コレクションとモードの ID も書く**（#191・2026-11-04）。画面の書き出しは節点に明示したモードを
  // コレクション ID → モード ID で持つので（REST）、名前に引く対応表になる
  // **既定のモードも書く**（#235）。モードを明示していない画面は既定で描かれるので、替わると見え方が一斉に変わる
  const base = col.modes.find(m => m.modeId === col.defaultModeId);
  out.collections[col.name] = { modes, variables: rows, id: col.id, defaultMode: base ? base.name : null,
    modeIds: Object.fromEntries(col.modes.map(m => [m.name, m.modeId])) };
}

// **コレクションの一覧に出ない変数を名指しする**（#239）。部品や別の変数が結んでいるのに、上の一覧には無い変数がある
// （消したあとも参照だけ残った物など）。それまで書き出しに1つも出ず、使う側で名前が引けなくて初めて分かった。
// 値も一緒に書くので、案件は読み直さずに補える。**本体（collections）には混ぜない**（正かどうかは人が決める）
const UNLISTED = [];
const seenIds = new Set();
async function noteUnlisted(v, from) {
  if (!v || v.remote || LISTED.has(v.id) || seenIds.has(v.id) || SKIPPED.has(v.variableCollectionId)) return;
  seenIds.add(v.id);
  const values = {};
  for (const [m, raw] of Object.entries(v.valuesByMode || {})) {
    try { values[m] = await valueOf(raw, v.resolvedType, v.name + '/' + m); }
    catch (e) { values[m] = { unread: String(e) }; }
  }
  UNLISTED.push({ id: v.id, name: v.name, type: v.resolvedType, collectionId: v.variableCollectionId ?? null, values, from });
}
const CAN_LIST = !!figma.variables.getLocalVariablesAsync;
if (CAN_LIST) {
  for (const v of await figma.variables.getLocalVariablesAsync()) await noteUnlisted(v, 'ファイルの変数の一覧');
}

for (const s of await figma.getLocalTextStylesAsync()) {
  const lh = val(s, 'lineHeight'), ls = val(s, 'letterSpacing');
  out.textStyles.push({
    name: s.name,
    fontName: s.fontName,
    fontSize: s.fontSize,
    lineHeight: lh && lh !== 'MIXED' ? (lh.unit === 'AUTO' ? { unit: 'AUTO' } : { unit: lh.unit, value: r2(lh.value) }) : lh,
    letterSpacing: ls && ls !== 'MIXED' ? { unit: ls.unit, value: r2(ls.value) } : ls,
    paragraphSpacing: s.paragraphSpacing,
    textCase: s.textCase, textDecoration: s.textDecoration,
    bound: await boundNames(s.boundVariables),
  });
}

for (const s of await figma.getLocalEffectStylesAsync()) {
  const effects = [];
  for (const e of s.effects) {
    const o = { type: e.type, visible: e.visible !== false };
    if (e.radius != null) o.radius = e.radius;
    if (e.blurType) o.blurType = e.blurType;
    if (e.startRadius != null) o.startRadius = e.startRadius;
    if (e.startOffset) o.startOffset = e.startOffset;
    if (e.endOffset) o.endOffset = e.endOffset;
    if (e.color) o.color = hex(e.color);
    if (e.offset) o.offset = e.offset;
    if (e.spread != null) o.spread = e.spread;
    if (e.blendMode) o.blendMode = e.blendMode;
    if (e.type === 'NOISE') {
      o.noiseType = e.noiseType;
      o.noiseSize = e.noiseSize;
      if (e.noiseSizeVector) o.noiseSizeVector = e.noiseSizeVector;
      o.density = e.density;
      if (e.secondaryColor) o.secondaryColor = hex(e.secondaryColor);
    }
    o.bound = await boundNames(e.boundVariables);
    effects.push(o);
  }
  out.effectStyles.push({ name: s.name, effects });
}

for (const s of await figma.getLocalPaintStylesAsync()) {
  const paints = [];
  for (const p of s.paints) {
    const o = { type: p.type, visible: p.visible !== false, opacity: p.opacity };
    if (p.gradientStops) o.stops = [];
    for (const g of p.gradientStops || []) {
      const b = g.boundVariables && g.boundVariables.color;
      o.stops.push({ position: r2(g.position), color: hex(g.color), alias: b ? await nameOfVar(b.id) : null });
    }
    if (p.gradientTransform) o.gradientTransform = p.gradientTransform.map(r => r.map(r2));
    if (p.color) { o.color = hex(p.color); const b = p.boundVariables && p.boundVariables.color; if (b) o.alias = await nameOfVar(b.id); }
    paints.push(o);
  }
  out.colorStyles.push({ name: s.name, paints });
}

for (const id of [...ALIASED]) await noteUnlisted(await figma.variables.getVariableByIdAsync(id), '別名の先');
out.$meta['一覧に出ない変数'] = UNLISTED;
// **空でも「無い」とは限らない。**どこまで探したかを一緒に残す
out.$meta['一覧に出ない変数を探した所'] = [...(CAN_LIST ? ['ファイルの変数の一覧'] : []), '別名の先', 'スタイル'];
out.$meta['読めなかったもの'] = NOT_READ;
out.$meta.declared = {
  collections: Object.keys(out.collections).length,
  variables: Object.values(out.collections).reduce((n, c) => n + c.variables.length, 0),
  textStyles: out.textStyles.length,
  effectStyles: out.effectStyles.length,
  colorStyles: out.colorStyles.length,
};
// 中身のハッシュ（design/harness/tools/digest_check.py と同じ式）。
// 写した後に手で直していないか・写し間違いが無いかの証明になる
const canon = v => Array.isArray(v) ? '[' + v.map(canon).join(',') + ']'
  : (v && typeof v === 'object') ? '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + canon(v[k])).join(',') + '}'
  : JSON.stringify(v);
const fnv = s => { let x = 0x811c9dc5; for (const ch of s) { x ^= ch.codePointAt(0) & 0xFF; x = (x + ((x << 1) + (x << 4) + (x << 7) + (x << 8) + (x << 24))) >>> 0; } return x >>> 0; };
const payload = Object.fromEntries(Object.entries(out).filter(([k]) => k !== '$meta'));
// 値の無い欄（undefined）は JSON に出ないので、出る形にそろえてから数える
const jsonOf = v => JSON.parse(JSON.stringify(v));
const body = canon(jsonOf(payload));
out.$meta.payloadDigest = { algo: 'FNV-1a 32bit', rows: Object.keys(payload).length, chars: [...body].length, value: fnv(body) };
const size8 = s => { let n = 0; for (const ch of s) { const c = ch.codePointAt(0); n += c < 128 ? 1 : c < 2048 ? 2 : c < 65536 ? 3 : 4; } return n; };
/** 途中で切れる区切り文字を、JSON の書き方で逃がす（#148）。JSON として読めば元に戻る */
const safe = t => { let o = ''; for (const ch of t) { const c = ch.charCodeAt(0); o += c === 0x2028 || c === 0x2029 || c === 0x85 ? String.fromCharCode(92) + 'u' + c.toString(16).padStart(4, '0') : ch; } return o; };
// ONLY_META: 中身を写し終えたあと、$meta だけを取り直すとき true にする
if (typeof ONLY_META !== 'undefined' && ONLY_META) return safe(JSON.stringify(out.$meta));
const LIMIT = 17000;
const whole = safe(JSON.stringify(out));
if (size8(whole) <= LIMIT) {
  if (PART) throw new Error('PART は 0 にしてください（1回に収まります）');
  return whole;
}
// 分けるとき: [[入れる場所, 値], …] に並べ、1回に収まる分ずつ返す。一覧（変数・スタイル・$meta の一覧）は1件ずつに分ける
const items = [];
const spread = (path, v) => {
  if (Array.isArray(v) && v.some(x => x && typeof x === 'object')) { items.push([path, []]); for (const x of v) items.push([[...path, '+'], x]); } else items.push([path, v]);
};
for (const [k, v] of Object.entries(out.$meta)) spread(['$meta', k], v);
items.push([['collections'], {}]);
for (const [name, c] of Object.entries(out.collections)) {
  items.push([['collections', name], {}]);
  for (const [k, v] of Object.entries(c)) spread(['collections', name, k], v);
}
for (const k of ['textStyles', 'effectStyles', 'colorStyles']) spread([k], out[k]);
const parts = [[]];
let used = 0;
for (const x of items) {
  const n = size8(safe(JSON.stringify(x))) + 1;
  if (n > LIMIT) throw new Error('1件だけで戻りの上限を超えます: ' + x[0].join(' / ') + ' ' + ((x[1] && x[1].name) || ''));
  if (used + n > LIMIT) { parts.push([]); used = 0; }
  parts[parts.length - 1].push(x);
  used += n;
}
if (!parts[PART]) throw new Error('PART は 0〜' + (parts.length - 1) + ' です');
return safe(JSON.stringify({ $part: { n: PART, of: parts.length, payload: out.$meta.payloadDigest.value, items: fnv(canon(jsonOf(parts[PART]))) }, items: parts[PART] }));
