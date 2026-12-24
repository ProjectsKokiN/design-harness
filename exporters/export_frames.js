// frames.json を作る。**画面のノード木の機械書き出し。**
//
// 2026-09-04 に aub-familywalk から回収した（#14）。
// `production-gate.md` は「画面固有の値の照合先は figma/frames.json（画面の
// ノード木の機械書き出し）。これが無い案件は記録層を消せない」と書いていたのに、
// **その書き出し器が共有層に無かった。** aub には在り、414 と FlashEnglish には
// 無い（414 の frames.json は `surfaces`＝部品にならない枠で、画面ではない）。
//
// 結果、FlashEnglish の手書きの記録層は 63 件 assert したまま残り、
// **そのうち置き換えられるのは 9 件だけ**だった。残り 54 件はほぼ全部が
// 画面固有の値（body.margin / Illusts.* / QuizScreen.* / MyPage.*）で、
// **照合先が存在しなかった。** 「記録層を廃止する」という 2026-08-29 の決定は、
// 画面の値については**実行不可能**だった。決定から5日、誰も気づいていない。
//
// 案件ごとに書き換えるのは末尾の4つ（PAGE / SECTIONS / ONLY_IDS / 画面の見分け方）。
// 前提条件が満たせているかは `tools/screen_export_check.py` が測る。
// **「在る」と「足りている」は違う**（FlashEnglish は 3 件の frames.json を
// 持っていたので、前提条件を満たしているように見えていた）。
//
// 出すもの: design/screens.json に並べた画面の全部。
// **行形式で返す**（JSON はキーの繰り返しで嵩み、20KB で切られる。2026-08-30 実測）。
//
//   1行 = 深さ|名前|型|w|h|x|y|k=v|k=v...
//
// 読み取りの決まり:
//   - 部品のインスタンスは `instanceOf`（セット名とバリアント）まで。**中には降りない**
//     （部品の仕様は ⚙️_Styles&Components の定義ノードが正。画面は使われ方だけ）
//   - **ただし寸法は画面が正。** 定義と実寸が違えば `override=48x48->360x360` を足す
//     （余白・すき間・塗り・角丸・文字スタイルは定義が正。寸法と伸び方だけ画面が正）
//   - 色・文字スタイル・効果は**変数／スタイルの名前**で書く。解決しない
//   - **ただし文字は実際の書体と大きさも書く**（`font=SF Pro/Regular/13`。#145）。
//     スタイル名だけだと、スタイルの中身が変わったことに行から気づけない
//
// 2026-09-28 に足した欄（PlantTalk のレジストリの器から回収。**今までの欄は変えていない**）:
//   - `fill=` … **変数の名前だけで書くのは、塗りが 1 つで単色のときだけ**。グラデーションは
//     止め色を `変数名か#hex@位置` にして `>` でつなぐ（#149。止め色に変数を結んだ
//     グラデーションが `fill=<変数名>`＝透明の単色に潰れていた）
//   - `fillStyle=` … 塗りのスタイルの名前（#149。それまでどこでも読んでいなかった）
//   - `radius=左上,右上,右下,左下` … 角ごとに違うとき（#149。それまで何も書かなかった）
//   - `props=` … インスタンスの性質の値（BOOLEAN / TEXT / INSTANCE_SWAP。名前の #id は落とす。#150）
//   - `ov=` … インスタンスの中で上書きした欄と値（`[[中の経路, {欄: 値}], …]`。#152）。
//     引けない上書き（隠れた子への上書きなど）は `$meta.読めなかったもの` に並べる。
//     案件は pack で notcaptured.json の「読めなかったもの」へ写す
//   - `$meta.一覧に出ない変数` … 層に結んであるのに、変数の一覧に出ない変数（消したあとも結びつきだけ残った物など。#239）
//   - JSON を入れる欄（`text=` `props=` `ov=`）では、行の区切りの `|` を JSON の書き方で逃がす
//
// **戻しが失われる形は 2 つあり、見分けられる**（#148）:
//   - **丸ごと失われる**: 文字に U+2028 / U+2029 / U+0085（Figma の Shift+Enter の改行など）が
//     入っていると、use_figma の転送が行の途中で切れ、`Failed to parse SSE message … EOF while
//     parsing a string` になる。**大きさに関係なく、その画面は何度回しても落ちる。**
//     返す直前に JSON の書き方で逃がす（`safe()`）。JSON として読めば元の文字に戻る
//   - **切り詰めて返る**: 20KB を超えると `// truncated to 20kb` が付いて返る。ONLY_IDS で分ける
//   - **同じ形の兄弟は畳む**（ビンゴの 5x5 は 25 行ではなく 1 行 + 位置の列）
function h(s){let x=0x811c9dc5;for(let i=0;i<s.length;i++){x^=s.charCodeAt(i)&0xFF;x=(x+((x<<1)+(x<<4)+(x<<7)+(x<<8)+(x<<24)))>>>0;}return x>>>0;}
function hex(c){const b=x=>Math.round(x*255).toString(16).padStart(2,'0');const a=c.a==null?1:c.a;return '#'+b(c.r)+b(c.g)+b(c.b)+(a===1?'':b(a));}
const R = x => x == null ? null : Math.round(x * 100) / 100;
/** 層に結んである変数（ID → { v, from: 最初に見つけた層の ID }）。**変数の一覧に出ない変数を名指しする**ために溜める（#239）。
 *  消したあとも結びつきだけ残った変数は、Figma のどの一覧にも出ず、ID を知っているときだけ引ける */
const BOUND_VARS = new Map();
async function varOf(id, n) {
  if (!BOUND_VARS.has(id)) BOUND_VARS.set(id, { v: await figma.variables.getVariableByIdAsync(id), from: n ? n.id : null });
  return BOUND_VARS.get(id).v;
}
/** その層が結んでいる変数を全部引く（行に書かない欄や、塗り・線・効果の中も） */
async function noteVars(n) {
  const ids = new Set();
  const dig = x => {
    if (!x || typeof x !== 'object') return;
    if (x.type === 'VARIABLE_ALIAS' || (typeof x.id === 'string' && x.id.startsWith('VariableID:'))) { ids.add(x.id); return; }
    for (const y of Object.values(x)) dig(y);
  };
  dig(n.boundVariables);
  for (const k of ['fills', 'strokes', 'effects']) {
    const list = rv(n, k);
    for (const p of Array.isArray(list) ? list : []) { dig(p.boundVariables); for (const g of p.gradientStops || []) dig(g.boundVariables); }
  }
  for (const id of ids) await varOf(id, n);
}
/** 結んであるのに、変数の一覧（コレクション）に出ない変数。ライブラリの変数は除く。name が null なら、引くこともできない。
 *  **null は「無い」ではなく「見ていない」**（一覧を読む機能が無い） */
async function unlistedVars() {
  if (!figma.variables.getLocalVariableCollectionsAsync) return null;
  const listed = new Set(), out = [];
  for (const c of await figma.variables.getLocalVariableCollectionsAsync()) for (const id of c.variableIds) listed.add(id);
  const plain = x => x && x.type === 'VARIABLE_ALIAS' ? { alias: x.id } : x && typeof x.r === 'number' ? hex(x) : x;
  for (const [id, { v, from }] of BOUND_VARS) {
    if (listed.has(id) || (v && v.remote)) continue;
    out.push(v ? { id, name: v.name, type: v.resolvedType, collectionId: v.variableCollectionId ?? null,
      values: Object.fromEntries(Object.entries(v.valuesByMode || {}).map(([m, x]) => [m, plain(x)])), from } : { id, name: null, from });
  }
  return out;
}
async function bn(n, f) {
  const bv = n.boundVariables && n.boundVariables[f];
  const e = Array.isArray(bv) ? bv[0] : bv;
  if (!e) return null;
  const v = await varOf(e.id, n);
  return v ? v.name : null;
}
/**
 * 文字の**実際の**書体と大きさ（#145・2026-09-25）。字ごとに違えば区間を + でつなぐ。
 *
 * それまで `ts=`（スタイル名）だけを書いていた。**スタイルの中身が変わっても行は
 * 変わらない**ので、Chip の段が caption2 → caption1 に変わったことを、PlantTalk は
 * 行の高さ（13 → 16）から**導いて**確かめていた。
 *
 * `getStyledTextSegments` は figma.mixed を返さない。素の `fontName` / `fontSize` は
 * 字ごとに違うと Symbol を返し、書き出しごと止まる（#32 と同じ形）ので読まない。
 */
function fontOf(n) {
  const seen = [];
  for (const seg of n.getStyledTextSegments(['fontName', 'fontSize'])) {
    const { fontName: f, fontSize: z } = seg;
    const k = f.family + '/' + f.style + '/' + R(z);
    if (!seen.includes(k)) seen.push(k);
  }
  return seen.join('+');
}
/** 値を1つ安全に読む（_preamble.js の val と同じ働き。**この器は前置きを貼らない**ので、ここにも持つ。
 *  部品の器は前置きを貼るので、名前をずらしてある）。figma.mixed は 'MIXED'、無い・読めないは null */
function rv(n, key) {
  let v;
  try { v = n[key]; } catch (e) { return null; }
  if (typeof v === 'symbol') return 'MIXED';
  return v === undefined ? null : v;
}
const rn = (n, key) => { const v = rv(n, key); return typeof v === 'number' ? R(v) : v; };
async function sn(id) {
  if (!id || id === figma.mixed || id === 'MIXED') return null;
  const s = await figma.getStyleByIdAsync(id);
  return s ? s.name : null;
}
/** 行の区切り（|）を JSON の欄の中に入れない（#150・#152）。逃がした形は JSON の書き方なので、
 *  読む側が JSON として読めば元に戻る。**逃がした形をコードに直に書かない**（use_figma に渡す途中で
 *  文字に戻される。#148） */
const BS = String.fromCharCode(92);
const esc = t => t.split('|').join(BS + 'u007c');
/** 戻しの区切り文字（U+2028 / U+2029 / U+0085）を JSON の書き方で逃がす（#148） */
function safe(t) {
  let out = '';
  for (let i = 0; i < t.length; i++) {
    const c = t.charCodeAt(i);
    out += (c === 0x2028 || c === 0x2029 || c === 0x85) ? BS + 'u' + c.toString(16).padStart(4, '0') : t[i];
  }
  return out;
}
/** 書き出せなかったもの。器の戻しの `$meta.読めなかったもの` に入れる（#152）。
 *  **同じものを 2 回並べない**（形は行を書くときと、兄弟を畳むために比べるときの 2 回作る） */
const NOT_READ = [];
const NOT_READ_SEEN = new Set();
/** 塗り 1 つ（#149）。単色は変数の名前（無ければ SOLID:#hex）、グラデーションは止め色を
 *  `変数名か#hex@位置` にして `>` でつなぐ、画像はハッシュの頭 8 桁 */
async function paintOf(f, n) {
  const vn = async a => {
    if (!a) return null;
    const v = await varOf(a.id, n);
    return v ? v.name : null;
  };
  if (f.type === 'SOLID') return (await vn(f.boundVariables && f.boundVariables.color)) || ('SOLID:' + hex(f.color));
  if (f.type.startsWith('GRADIENT')) {
    const st = [];
    for (const g of f.gradientStops || []) st.push(((await vn(g.boundVariables && g.boundVariables.color)) || hex(g.color)) + '@' + R(g.position));
    return f.type + ':' + st.join('>');
  }
  return f.type + (f.imageHash ? ':' + f.imageHash.slice(0, 8) : '');
}
/** 見えている塗りを全部書く。**変数の名前だけで書くのは、塗りが 1 つで単色のときだけ**（#149） */
async function fillsOf(n) {
  const fl = rv(n, 'fills');
  if (!Array.isArray(fl) || !fl.length) return null;
  const vis = fl.filter(f => f.visible !== false);
  if (!vis.length) return null;
  const v = await bn(n, 'fills');
  if (vis.length === 1 && vis[0].type === 'SOLID' && v) return v;
  const parts = [];
  for (const f of vis) parts.push(await paintOf(f, n));
  return parts.join('+');
}
/** インスタンスの性質の値（#150）。VARIANT は of= に出すので書かない。名前の #id は落とす */
async function propsOf(n) {
  const props = {};
  // **名前の順に並べる**（#179・2026-11-03）。Plugin API が返す順は定義の順でも ID の順でもなく、REST の器と
  // 合わせられないため。順に意味は無い
  const entries = Object.entries(n.componentProperties || {})
    .sort((a, b) => { const x = a[0].replace(/#[^#]*$/, ''), y = b[0].replace(/#[^#]*$/, ''); return x < y ? -1 : x > y ? 1 : 0; });
  for (const [k, v] of entries) {
    const key = k.replace(/#[^#]*$/, '');
    if (v.type === 'BOOLEAN' || v.type === 'TEXT') props[key] = v.value;
    else if (v.type === 'INSTANCE_SWAP') {
      const c = await figma.getNodeByIdAsync(v.value);
      props[key] = c ? c.name : v.value;
    }
  }
  return props;
}
/** 上書きされた欄 1 つの、いまの値（ov= に入れる）。**意味に翻訳しない**（Figma の欄の名前と値のまま） */
async function ovValue(node, f) {
  switch (f) {
    case 'characters': return node.characters;
    case 'fills': return await fillsOf(node);
    case 'strokes': return (await bn(node, 'strokes')) || ((rv(node, 'strokes') || []).length ? 'あり' : null);
    case 'componentProperties': return await propsOf(node);
    case 'textStyleId': case 'fillStyleId': case 'strokeStyleId': case 'effectStyleId': return await sn(rv(node, f));
    case 'fontName': case 'fontSize': return node.type === 'TEXT' ? fontOf(node) : null;
    case 'boundVariables': {
      // どの欄にどの変数を結んだか（「あり」だけでは、上書きの中身が分からない）
      const out = {};
      for (const [k, v] of Object.entries(node.boundVariables || {})) {
        if (node.type === 'TEXT' && rv(node, 'textStyleId') &&
            ['fontSize', 'lineHeight', 'fontName', 'fontFamily', 'fontStyle', 'fontWeight'].includes(k)) {
          const e = Array.isArray(v) ? v[0] : v;
          const variable = e?.id ? await varOf(e.id, node) : null;
          let resolved = null;
          try { resolved = variable?.resolveForConsumer(node)?.value; } catch (_) { /* 未取得は下で記録する */ }
          const actual = rv(node, k);
          if (resolved === null || resolved === undefined || typeof actual !== 'number' || resolved !== actual) {
            NOT_READ.push({ instance: node.id, name: node.name, fields: [k],
              why: '文字スタイルの実際の値と変数の束縛が不一致、または照合不能' });
            continue;
          }
        }
        const e = Array.isArray(v) ? v[0] : v;
        if (!e || !e.id) continue;
        const x = await varOf(e.id, node);
        out[k] = x ? x.name : '?';
      }
      return out;
    }
    default: {
      const v = rv(node, f);
      if (typeof v === 'number') return R(v);
      if (typeof v === 'string' || typeof v === 'boolean' || v === null) return v;
      return 'あり';
    }
  }
}
/** インスタンスの中で上書きした欄と値（#152）。名前と位置の上書きは落とす（形に効かない）。
 *  **引けない上書きは行に ? で残し、`$meta.読めなかったもの` にも並べる**（黙って落とさない） */
async function overridesOf(n) {
  const ovs = [];
  for (const o of (n.overrides || [])) {
    const node = await figma.getNodeByIdAsync(o.id);
    if (!node) {
      ovs.push(['?', o.overriddenFields.join('+')]);
      if (!NOT_READ_SEEN.has(n.id + '|' + o.id)) {
        NOT_READ_SEEN.add(n.id + '|' + o.id);
        NOT_READ.push({ instance: n.id, name: n.name, fields: o.overriddenFields,
                        why: 'ノードが引けない（隠れた子への上書きなど。skipInvisibleInstanceChildren）' });
      }
      continue;
    }
    const path = [];
    let cur = node;
    while (cur && cur.id !== n.id) { path.unshift(cur.name); cur = cur.parent; }
    const vals = {};
    await noteVars(node);
    for (const f of o.overriddenFields) {
      if (['name', 'x', 'y', 'relativeTransform', 'pluginData', 'autoRename', 'expanded'].includes(f)) continue;
      vals[f] = await ovValue(node, f);
    }
    if (Object.keys(vals).length) ovs.push([path.join('/'), vals]);
  }
  return ovs;
}
/** そのノードの「形」（位置を除いた全部）を1行で返す */
async function shape(n) {
  const p = [];
  await noteVars(n);
  for (const k of ['isMask', 'layoutPositioning', 'constraints', 'clipsContent', 'numberOfFixedChildren',
      'strokeAlign', 'strokeTopWeight', 'strokeRightWeight', 'strokeBottomWeight', 'strokeLeftWeight']) {
    const v = rv(n, k);
    if (v !== null && v !== undefined) p.push(k + '=' + esc(JSON.stringify(v)));
  }
  const sw = rv(n, 'strokeWeight');
  if (sw !== null && sw !== undefined) p.push('strokeWeight=' + ((await bn(n, 'strokeWeight')) || sw));
  if (n.visible === false) p.push('vis=0');
  if (n.opacity != null && n.opacity !== 1) p.push('opacity=' + R(n.opacity));
  // **見えている塗りを全部書く。** 2026-08-30 まで fills[0] だけを見て、
  // しかも変数名を優先していたため、Splash の
  // 「グラデーション＋画像」の画像が隠れていた（白地に白のロゴに見えた）。
  //
  // **変数の名前だけで書くのは、塗りが 1 つで単色のときだけ**（#149・2026-09-28）。
  // 止め色に変数を結んだグラデーションは boundVariables.fills に止め色の変数が出るため、
  // 「塗りが 1 つで変数がある」だけを見ていると `fill=Translucent/Black/0`（透明の単色）に潰れた
  // （PlantTalk の Header / Footer 53 か所。字どおりに読むとヘッダーの背景を透明にしてしまう）
  const fl = await fillsOf(n); if (fl) p.push('fill=' + fl);
  // **塗りのスタイル**（#149）。それまで書いておらず、Header / Footer の塗りのスタイルが行から消えていた
  const fst = await sn(rv(n, 'fillStyleId')); if (fst) p.push('fillStyle=' + fst);
  // 線の塗り・太さと向き・グリッド（#184。portfolio が案件の拡張 build-frames.mjs で足していた欄を共通にした）
  // 太さは辺ごとに違うと figma.mixed（Symbol）。rn を通して MIXED にする（素で R に入れると器が落ちる・2026-11-03 414）
  if (n.strokes && n.strokes.length) {
    p.push('stroke=' + (await bn(n, 'strokes') || await paintOf(n.strokes[0], n)));
    if (n.type !== 'LINE') p.push('outline=' + [(await bn(n, 'strokeWeight')) || rn(n, 'strokeWeight'), n.strokeAlign].join(','));
  }
  if (n.type === 'LINE') {
    p.push('line=' + [(await bn(n, 'strokeWeight')) || rn(n, 'strokeWeight'), n.strokeAlign, Math.round(n.rotation)].join(','));
  }
  const es = await sn(n.effectStyleId); if (es) p.push('effect=' + es);
  if (n.layoutMode && n.layoutMode !== 'NONE') {
    p.push('layout=' + [n.paddingTop, n.paddingRight, n.paddingBottom, n.paddingLeft,
      n.itemSpacing, n.layoutMode,
      n.primaryAxisSizingMode === 'AUTO' ? 'HUG' : 'FIXED',
      n.counterAxisSizingMode === 'AUTO' ? 'HUG' : 'FIXED',
      n.primaryAxisAlignItems, n.counterAxisAlignItems].join(','));
  }
  // 重なり順（Auto Layout の itemReverseZIndex）。true のときだけ書く（並びは描画順ではない・#10。2026-11-04 FlashEnglish の依頼）
  if (rv(n, 'itemReverseZIndex') === true) p.push('itemReverseZIndex=true');
  // **節点に明示した変数のモード**（#191・2026-11-04）。コレクション名 → モード名を名前の順で書く。
  // portfolio のスマホの画面で Typography だけ SP にして Width&Height を付け忘れた 32 か所が、どの検査にも出なかった
  const evm = rv(n, 'explicitVariableModes');
  if (evm && typeof evm === 'object' && Object.keys(evm).length) {
    const m = {};
    for (const [cid, mid] of Object.entries(evm)) {
      const col = await figma.variables.getVariableCollectionByIdAsync(cid);
      const mode = col && col.modes.find(x => x.modeId === mid);
      m[col ? col.name : cid] = mode ? mode.name : mid;
    }
    p.push('modes=' + esc(JSON.stringify(Object.fromEntries(Object.keys(m).sort().map(k => [k, m[k]])))));
  }
  if (n.layoutMode === 'GRID') {
    const sz = a => (a || []).map(x => x.type === 'FIXED' ? 'FIXED:' + R(x.value) : x.type + ':' + R(x.value)).join(';');
    p.push('grid=' + [n.gridRowCount, n.gridColumnCount, (await bn(n, 'gridRowGap')) || rn(n, 'gridRowGap'),
      (await bn(n, 'gridColumnGap')) || rn(n, 'gridColumnGap'), sz(n.gridRowSizes), sz(n.gridColumnSizes)].join(','));
  }
  if (n.parent && n.parent.layoutMode === 'GRID') {
    p.push('cell=' + [rv(n, 'gridRowAnchorIndex'), rv(n, 'gridColumnAnchorIndex'), rv(n, 'gridRowSpan'), rv(n, 'gridColumnSpan'),
      rv(n, 'gridChildHorizontalAlign'), rv(n, 'gridChildVerticalAlign')].join(','));
  }
  // **余白・寸法に結んだ変数**（候補6・2026-11-03）。`layout=` は数字だけなので、変数に結んでいるかが
  // 行から分からず、Figma の中の直値を数えられなかった
  const binds = [];
  for (const k of ['paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'itemSpacing',
      'counterAxisSpacing', 'width', 'height', 'minWidth', 'maxWidth', 'minHeight', 'maxHeight']) {
    const v = await bn(n, k); if (v) binds.push(k + ':' + v);
  }
  if (binds.length) p.push('bind=' + binds.join(','));
  // **デザイナーが「意図した直値」と印を付けた欄**（ds-base-ui の setSharedPluginData に倣う。
  // 印は namespace 'harness'・key 'raw' に欄の名前をカンマ区切りで入れる）
  try {
    const raw = n.getSharedPluginData ? n.getSharedPluginData('harness', 'raw') : '';
    if (raw) p.push('raw=' + raw.replace(/[|\n]/g, ' '));
  } catch (_) { /* 読めない節点は印なしとして扱う */ }
  // **親が Auto Layout のときの伸び方**（FILL / HUG / FIXED）。
  //
  // 2026-09-02 まで書いていなかった。`layout=` は**その節点が親として**
  // 子をどう並べるかで、**その節点が親の中でどう伸びるか**とは別の話。
  // そのため「画面幅いっぱいに伸びる」が書き出しに1件も入っておらず、
  // 実装は 390 で測った固定値を写していた（実機で 14 件のずれ。issue #8）。
  const par = n.parent;
  if (par && par.layoutMode && par.layoutMode !== 'NONE' &&
      'layoutSizingHorizontal' in n) {
    p.push('sz=' + n.layoutSizingHorizontal + ',' + n.layoutSizingVertical);
  }
  // **角ごとに違う角丸も書く**（#149・2026-09-28）。それまで figma.mixed のときは何も書かず、
  // 下から出るシート 8 枚（上だけ XXXL・下は 0）の角丸が行から消えていた。左上・右上・右下・左下の順
  const cr = rv(n, 'cornerRadius');
  if (cr === 'MIXED') {
    const c = [];
    for (const k of ['topLeftRadius', 'topRightRadius', 'bottomRightRadius', 'bottomLeftRadius']) c.push((await bn(n, k)) || rn(n, k));
    p.push('radius=' + c.join(','));
  } else if (cr != null && cr !== 0) {
    p.push('radius=' + (await bn(n, 'topLeftRadius') || R(cr)));
  }
  if (n.type === 'TEXT') {
    try {
      if (n.getStyledTextSegments) {
        const segs = n.getStyledTextSegments(['listOptions', 'indentation']);
        p.push('listSegments=' + esc(JSON.stringify(segs.map(s => ({
          start: s.start, end: s.end, listOptions: s.listOptions, indentation: s.indentation
        })))));
        if (segs.some(s => s.indentation > 0)) NOT_READ.push({
          instance: n.id, name: n.name, fields: ['listIndentWidth'],
          why: '箇条書きの字下げ段は取得したが、字下げの描画実寸は未検証'
        });
      } else NOT_READ.push({ instance: n.id, name: n.name, fields: ['listOptions', 'indentation'], why: '文字区間のAPIが無い' });
    } catch (e) {
      NOT_READ.push({ instance: n.id, name: n.name, fields: ['listOptions', 'indentation'], why: String(e) });
    }
    p.push('text=' + esc(JSON.stringify(n.characters)));   // | を逃がす（行が割れない）
    const ts = await sn(rv(n, 'textStyleId')); if (ts) p.push('ts=' + ts);
    const fo = fontOf(n); if (fo) p.push('font=' + fo);   // 書体/太さ/大きさ（#145）
    p.push('align=' + n.textAlignHorizontal);
  }
  if (n.type === 'INSTANCE') {
    const m = await n.getMainComponentAsync();
    if (m) {
      const set = (m.parent && m.parent.type === 'COMPONENT_SET') ? m.parent.name : m.name;
      p.push('of=' + set + (m.variantProperties ? '/' + Object.values(m.variantProperties).join(',') : ''));
      if (m.remote) p.push('remote=1');
      // **画面が寸法を上書きしていたら、そう書く**（2026-09-04・#26）。
      //
      // インスタンスは `of=` で止めて中に降りない。それは正しい方針だが、
      // **寸法だけは画面が正**（Figma でインスタンスの寸法は上書きできる）。
      // 上書きが行に出ないと、読む側は部品の定義の固定値を写す。
      //
      // aub の実害: `Images` の定義は固定 48。カメラは 360、スクラップボードは
      // 334、ALBUM は別の値で上書きしていた。**画面が全部 48 で描かれ、
      // 写真が潰れた。** 定義と実寸の両方が行にあれば気づける。
      if (R(m.width) !== R(n.width) || R(m.height) !== R(n.height)) {
        p.push('override=' + R(m.width) + 'x' + R(m.height) +
               '->' + R(n.width) + 'x' + R(n.height));
      }
    } else p.push('of=?');
    // **インスタンスの性質の値**（#150・2026-09-28）。中へは降りないので、表示の切り替え
    // （ShowSlot* / ShowChips*）と文字（TextChip など）がそれまで行に 1 つも無かった
    const props = await propsOf(n);
    if (Object.keys(props).length) p.push('props=' + esc(JSON.stringify(props)));
    // **中で上書きした欄と値**（#152・2026-09-28）。部品の中のアイコンの塗り・書体の上書きが
    // どこにも無かった（PlantTalk の Chips/Plain・Chips/Text の Icon 396 個）
    const ovs = await overridesOf(n);
    if (ovs.length) p.push('ov=' + esc(JSON.stringify(ovs)));
  }
  return p.join('|');
}
// **ids は rows と同じ順のノード ID**（畳んだ行は ID の配列）。行の外に置くので、行とそのハッシュは変わらない
// （2026-11-03 ユーザー確定「行の外に ID の一覧を足す」。FlashEnglish の読み手が子のノード ID を引く・#157）
async function walk(n, depth, rows, ids = []) {
  const sh = await shape(n);
  ids.push(n.id);
  rows.push([depth, n.name, n.type, R(n.width), R(n.height), R(n.x), R(n.y)].join('|') + (sh ? '|' + sh : ''));
  if (depth >= 8) {
    if (n.children?.length) NOT_READ.push({ instance: n.id, name: n.name, fields: ['children'], why: '深さの上限8で未取得' });
    return;
  }
  if (n.type === 'INSTANCE') {
    // 定義の木は再展開せず、差し込まれたSLOTの木だけを書く。
    const findSlots = async (node, path) => {
      for (const child of node.children || []) {
        const next = [...path, child.name];
        if (child.type === 'SLOT') {
          const start = rows.length;
          await walk(child, depth + 1, rows, ids);
          if (rows.length > start) rows[start] += '|slotPath=' + esc(next.join('/'));
        } else if (child.type !== 'INSTANCE') await findSlots(child, next);
      }
    };
    await findSlots(n, []);
    return;
  }
  if (!n.children || !n.children.length) return;
  // 同じ形の兄弟を畳む
  const shapes = [];
  for (const c of n.children) shapes.push(await shape(c));
  let i = 0;
  while (i < n.children.length) {
    let j = i;
    while (j + 1 < n.children.length &&
           n.children[j + 1].type === n.children[i].type &&
           shapes[j + 1] === shapes[i] &&
           R(n.children[j + 1].width) === R(n.children[i].width) &&
           (!n.children[i].children || !n.children[i].children.length)) j++;
    if (j > i) {
      const pos = n.children.slice(i, j + 1).map(c => R(c.x) + ',' + R(c.y)).join(' ');
      rows.push([depth + 1, n.children[i].name + '×' + (j - i + 1), n.children[i].type,
        R(n.children[i].width), R(n.children[i].height), '-', '-'].join('|') +
        (shapes[i] ? '|' + shapes[i] : '') + '|at=' + pos);
      ids.push(n.children.slice(i, j + 1).map(c => c.id));
    } else {
      await walk(n.children[i], depth + 1, rows, ids);
    }
    i = j + 1;
  }
}
const SECTIONS = ['{{節の名前}}'];   // ← ここを書き換えて複数回まわす
// 1枚だけ回したいとき（節が 20KB に収まらないとき）。空なら節の全部。
const ONLY_IDS = [];
const TRANSFER_MODE = 'full'; // full / manifest / rows / notread
const ROW_INDICES = [];      // rowsモードで取得する行の0始まりの番号
const NOT_READ_RANGE = [0, 50]; // notreadモードで返す「読めなかったもの」の範囲 [始め, 終わり)
const page = figma.root.children.find(p => p.name === '{{ページ名}}');
await page.loadAsync();
const out = {};
for (const sec of page.children) {
  if (sec.type !== 'SECTION' || !SECTIONS.includes(sec.name)) continue;
  for (const fr of sec.children) {
    // 画面の見分け方。案件の版面の幅に書き換える
    if (fr.type !== 'FRAME' || Math.round(fr.width) !== {{版面の幅}} || fr.height <= 60) continue;
    if (ONLY_IDS.length && !ONLY_IDS.includes(fr.id)) continue;
    const rows = [], ids = [];
    await walk(fr, 0, rows, ids);
    out[fr.id] = { section: sec.name, name: fr.name, rows, ids };
  }
}
const body = JSON.stringify(out);
if (TRANSFER_MODE !== 'full') {
  const frames = {};
  for (const [id, fr] of Object.entries(out)) {
    const frameHash = h(JSON.stringify([fr.section, fr.name, fr.rows]));
    if (TRANSFER_MODE === 'manifest') {
      frames[id] = { name: fr.name, section: fr.section, total: fr.rows.length,
        hashes: fr.rows.map(row => h(row)), frameHash, idsHash: h(JSON.stringify(fr.ids)) };
    } else if (TRANSFER_MODE === 'rows') {
      const rows = {}, ids = {};
      for (const i of ROW_INDICES) {
        if (!Number.isInteger(i) || i < 0 || i >= fr.rows.length) throw new Error('行番号が範囲外: ' + i);
        rows[i] = fr.rows[i];
        ids[i] = fr.ids[i];
      }
      frames[id] = { frameHash, rows, ids };
    } else if (TRANSFER_MODE !== 'notread') throw new Error('未知のTRANSFER_MODE: ' + TRANSFER_MODE);
  }
  // **「読めなかったもの」は件数とハッシュだけを載せ、本体は notread モードで分けて取る**（#182）。
  // 毎回全部を返すと 1 画面 7〜10KB になり、portfolio の Profile では 1 回に取れる行が 8〜17 行まで減った
  const notRead = { notReadCount: NOT_READ.length, notReadHash: h(JSON.stringify(NOT_READ)),
    ...(TRANSFER_MODE === 'manifest' ? { 一覧に出ない変数: await unlistedVars() } : {}) };   // #239
  const result = safe(JSON.stringify(TRANSFER_MODE === 'notread'
    ? { mode: 'notread', start: NOT_READ_RANGE[0], items: NOT_READ.slice(NOT_READ_RANGE[0], NOT_READ_RANGE[1]), $meta: notRead }
    : { mode: TRANSFER_MODE, frames, $meta: notRead }));
  // 転送が途中で切れるより、分割が必要だと明示して止める。
  let bytes = 0;
  for (const ch of result) {
    const code = ch.codePointAt(0);
    bytes += code <= 0x7f ? 1 : code <= 0x7ff ? 2 : code <= 0xffff ? 3 : 4;
  }
  if (bytes > 18000) return JSON.stringify({ error: '分割の範囲が大きすぎます。ONLY_IDS・ROW_INDICES・NOT_READ_RANGE を絞ってください' });
  return result;
}
// **区切り文字を逃がして返す**（#148）。FNV は元の文字で取ってある（JSON として読めば元に戻る）
return safe(JSON.stringify({ frames: out,
  $meta: { 読めなかったもの: NOT_READ, 一覧に出ない変数: await unlistedVars() },
  digest: { algo: 'FNV-1a 32bit', rows: Object.keys(out).length, chars: body.length, value: h(body) } }));
