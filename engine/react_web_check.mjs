// Reactの静的な見た目の値を読む。実行時の値とトークン対応は断定しない。
import { realpathSync } from 'node:fs';
import ts from 'typescript';
import { pathToFileURL } from 'node:url';

const colorKey = /^(?:color|background(?:Color)?|border(?:Top|Right|Bottom|Left)?Color|outlineColor|fill|stroke|caretColor|textDecorationColor)$/;
const dimensionKey = /^(?:(?:padding|margin)(?:Top|Right|Bottom|Left|Block|Inline|BlockStart|BlockEnd|InlineStart|InlineEnd)?|(?:row|column)?[Gg]ap|border(?:(?:Top|Bottom)(?:Left|Right)|(?:Start|End)(?:Start|End))?Radius)$/;
const rawUnit = /(?:^|[^\w-])-?(?:\d*\.)?\d+(?:px|rem|em|pt|vw|vh|%|ch|vmin|vmax)(?!\w)/i;
const rawColor = /#[\da-f]{3,8}\b|\b(?:rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch|color|color-mix)\s*\(/i;
const colorKeywords = new Set(['transparent', 'currentColor', 'inherit', 'none', 'unset', 'initial', 'revert']);
const cssModule = /\.module\.(?:css|scss|sass|less)$/;
const classJoiners = new Set(['clsx', 'clsx/lite', 'classnames', 'tailwind-merge']); // 引数のクラスを並べるだけの部品
const layoutKeywords = new Set(['0', 'auto', 'inherit', 'unset', 'initial', 'revert', 'normal']);

export function cssValue(value, kind) {
  value = value.trim();
  if ((kind === 'color' ? colorKeywords : layoutKeywords).has(value)) return 'ok';
  if (rawColor.test(value) || rawUnit.test(value)) return 'raw';
  // 名前に含まれる数字は寸法ではない。フォールバックは別に判定する。
  let v = value.replace(/var\(\s*--[\w-]+\s*\)/g, 'T');
  if (v === 'T') return 'ok';
  if (kind === 'color') return v.includes('var(') ? 'unknown' : 'raw';
  if (!v.includes('T')) return /^-?(?:\d*\.)?\d+$/.test(v) ? 'raw' : 'unknown';
  const remainder=value.replace(/var\(\s*--[\w-]+\s*\)/g,'').replace(/\b(?:calc|min|max|clamp)\b/g,'');
  if(/[a-zA-Z_]/.test(remainder)) return 'unknown';
  // 無次元の乗除係数だけを許す。加算の生値やfallbackは許さない。
  if (/\/\s*-?0(?:\.0+)?(?![\w.])/.test(v)) return 'unknown';
  v = v.replace(/([*/])\s*-?(?:\d*\.)?\d+(?![\w.])/g, '$1 S');
  v = v.replace(/-?(?:\d*\.)?\d+\s*\*/g, 'S *');
  if (/\d/.test(v)) return 'raw';
  if (/^T(?:\s+T){1,3}$/.test(v)) return 'ok'; // padding/marginのトークンだけの並記
  const math=ts.createSourceFile('math.ts',`const x=(${v});`,ts.ScriptTarget.Latest,true);
  if(math.parseDiagnostics.length) return 'unknown';
  const kindOf=n=>{
    if(ts.isParenthesizedExpression(n))return kindOf(n.expression);
    if(ts.isIdentifier(n))return n.text==='T'?'dimension':n.text==='S'?'scalar':null;
    if(ts.isPrefixUnaryExpression(n)&&[ts.SyntaxKind.PlusToken,ts.SyntaxKind.MinusToken].includes(n.operator))return kindOf(n.operand);
    if(ts.isCallExpression(n)&&ts.isIdentifier(n.expression)&&['calc','min','max','clamp'].includes(n.expression.text)) {
      const arity=n.expression.text==='clamp'?n.arguments.length===3:n.expression.text==='calc'?n.arguments.length===1:n.arguments.length>0;
      return arity&&n.arguments.every(a=>kindOf(a)==='dimension')?'dimension':null;
    }
    if(ts.isBinaryExpression(n)) {
      const a=kindOf(n.left),b=kindOf(n.right),op=n.operatorToken.kind;
      if([ts.SyntaxKind.PlusToken,ts.SyntaxKind.MinusToken].includes(op))return a===b?a:null;
      if(op===ts.SyntaxKind.AsteriskToken)return (a==='dimension'&&b==='scalar')||(a==='scalar'&&b==='dimension')?'dimension':null;
      if(op===ts.SyntaxKind.SlashToken)return a==='dimension'&&b==='scalar'?'dimension':null;
    }
    return null;
  };
  return kindOf(math.statements[0].declarationList.declarations[0].initializer)==='dimension'?'ok':'unknown';
}

export function analyze(source, filename = 'input.tsx') {
  const sf = ts.createSourceFile(filename, source, ts.ScriptTarget.Latest, true,
    filename.endsWith('.jsx') ? ts.ScriptKind.JSX : ts.ScriptKind.TSX);
  const out = { parsed: 0, unparsed: 0, violations: [], unknown: [], limits: [], files: 1, cssModules: [] };
  const loc = n => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1;
  const unknown = (n, why) => { out.unparsed++; out.unknown.push({ line: loc(n), why }); };
  const violation = (n, category, value) => out.violations.push({ line: loc(n), category, value });
  if (sf.parseDiagnostics.length) {
    for (const d of sf.parseDiagnostics) {
      const line = sf.getLineAndCharacterOfPosition(d.start ?? 0).line + 1;
      out.unparsed++; out.unknown.push({ line, why: ts.flattenDiagnosticMessageText(d.messageText, '\n') });
    }
    return out;
  }
  const declarations = new Map();
  const gather = n => {
    if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name)) {
      const list = declarations.get(n.name.text) ?? [];
      list.push(n); declarations.set(n.name.text, list);
    }
    ts.forEachChild(n, gather);
  };
  gather(sf);
  const mutated = new Set();
  const assigned = new Set();    // 名前そのものに入れ直した物。文字列は、関数に渡されても変わらない
  const identifierOf = n => {
    while (ts.isPropertyAccessExpression(n) || ts.isElementAccessExpression(n) || ts.isParenthesizedExpression(n) ||
      ts.isAsExpression(n) || ts.isSatisfiesExpression(n) || ts.isNonNullExpression(n) || ts.isTypeAssertionExpression(n)) n = n.expression;
    return ts.isIdentifier(n) ? n.text : null;
  };
  const findMutations = n => {
    if (ts.isBinaryExpression(n) && n.operatorToken.kind >= ts.SyntaxKind.FirstAssignment &&
        n.operatorToken.kind <= ts.SyntaxKind.LastAssignment) {
      mutated.add(identifierOf(n.left));
      const names = m => ts.isIdentifier(m) ? assigned.add(m.text) : ts.forEachChild(m, names);
      names(n.left);
    }
    if ((ts.isPrefixUnaryExpression(n) || ts.isPostfixUnaryExpression(n)) &&
        [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(n.operator)) mutated.add(identifierOf(n.operand));
    if (ts.isDeleteExpression(n)) mutated.add(identifierOf(n.expression));
    if (ts.isCallExpression(n)) {
      if (ts.isPropertyAccessExpression(n.expression)) mutated.add(identifierOf(n.expression.expression));
      for (const a of n.arguments) if (ts.isIdentifier(a)) mutated.add(a.text);
    }
    ts.forEachChild(n, findMutations);
  };
  findMutations(sf);
  // aliasや別オブジェクトに入れて変更しても、元の定数を静的値として信用しない。
  const dependencies = new Map();
  for (const [name, ds] of declarations) {
    const refs = new Set();
    const collect = n => {
      if (!n) return;
      if (ts.isIdentifier(n) && declarations.has(n.text)) refs.add(n.text);
      ts.forEachChild(n, collect);
    };
    for (const d of ds) collect(d.initializer);
    dependencies.set(name, refs);
  }
  let changed = true;
  while (changed) {
    changed = false;
    for (const name of [...mutated]) for (const ref of dependencies.get(name) ?? []) {
      if (!mutated.has(ref)) { mutated.add(ref); changed = true; }
    }
  }
  const unwrap = n => {
    while (n && (ts.isParenthesizedExpression(n) || ts.isAsExpression(n) ||
      ts.isSatisfiesExpression(n) || ts.isTypeAssertionExpression(n))) n = n.expression;
    return n;
  };
  // 同名・可変・別スコープの定数は推測しない。
  function binding(n, seen) {
    const bindsName = name => ts.isIdentifier(name) ? name.text === n.text :
      (ts.isObjectBindingPattern(name) || ts.isArrayBindingPattern(name)) &&
      name.elements.some(e => ts.isBindingElement(e) && bindsName(e.name));
    for (let p = n.parent; p; p = p.parent) {
      if (ts.isFunctionLike(p) && p.parameters.some(param => bindsName(param.name))) return null;
      if (ts.isCatchClause(p) && p.variableDeclaration && bindsName(p.variableDeclaration.name)) return null;
    }
    const ds = declarations.get(n.text);
    if (!ds || ds.length !== 1 || seen.has(ds[0]) || mutated.has(n.text)) return null;
    const d = ds[0];
    if (!(d.parent.flags & ts.NodeFlags.Const)) return null;
    let scope = d.parent.parent.parent;
    while (scope && !ts.isBlock(scope) && !ts.isSourceFile(scope)) scope = scope.parent;
    let p = n;
    while (p && p !== scope) p = p.parent;
    if (!p || d.pos > n.pos) return null;
    return [d.initializer, new Set([...seen, d])];
  }
  function string(n, seen = new Set()) {
    n = unwrap(n);
    if (!n) return null;
    if (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) return n.text;
    if (ts.isIdentifier(n)) { const b = binding(n, seen); return b ? string(...b) : null; }
    if (ts.isBinaryExpression(n) && n.operatorToken.kind === ts.SyntaxKind.PlusToken) {
      const a = string(n.left, seen), b = string(n.right, seen);
      return a !== null && b !== null ? a + b : null;
    }
    if (ts.isTemplateExpression(n)) {
      let s = n.head.text;
      for (const span of n.templateSpans) {
        const v = string(span.expression, seen);
        if (v === null) return null;
        s += v + span.literal.text;
      }
      return s;
    }
    return null;
  }
  function visibleRaw(n, kind) {
    n = unwrap(n);
    if (!n) return false;
    if (ts.isNumericLiteral(n)) return Number(n.text) !== 0;
    if (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) return cssValue(n.text, kind) === 'raw';
    if (ts.isTemplateExpression(n)) return [n.head, ...n.templateSpans.map(s => s.literal)]
      .some(s => rawUnit.test(s.text) || rawColor.test(s.text)) || n.templateSpans.some(s => visibleRaw(s.expression, kind));
    if (ts.isBinaryExpression(n)) {
      // 乗除の右辺の数字は係数。ただし左辺が寸法参照かは未検証。
      return visibleRaw(n.left, kind) ||
        (![ts.SyntaxKind.AsteriskToken, ts.SyntaxKind.SlashToken].includes(n.operatorToken.kind) && visibleRaw(n.right, kind));
    }
    if (ts.isConditionalExpression(n)) return visibleRaw(n.whenTrue, kind) || visibleRaw(n.whenFalse, kind);
    if (ts.isPrefixUnaryExpression(n)) return visibleRaw(n.operand, kind);
    return false;
  }
  function value(n, kind, seen = new Set()) {
    n = unwrap(n);
    if (ts.isIdentifier(n)) {
      const b = binding(n, seen);
      if (b) return value(b[0], kind, b[1]);
    }
    const s = string(n, seen);
    if (s !== null) {
      const result = cssValue(s, kind);
      if (result === 'unknown') unknown(n, 'CSS式を解釈できません');
      else { out.parsed++; if (result === 'raw') violation(n, 'style', s); }
      if (s.includes('var(')) out.limits.push('CSS変数の存在・用途・Figmaとの対応は未検証です');
    } else if (ts.isNumericLiteral(n) || (ts.isPrefixUnaryExpression(n) && ts.isNumericLiteral(n.operand))) {
      out.parsed++; if (Number(n.getText(sf)) !== 0) violation(n, 'style', n.getText(sf));
    } else {
      if (visibleRaw(n, kind)) violation(n, 'style', n.getText(sf));
      unknown(n, '動的な値・別ファイルの参照・未対応の式です');
    }
  }
  function object(n, seen = new Set()) {
    n = unwrap(n);
    if (!n) return;
    if (ts.isIdentifier(n)) {
      const b = binding(n, seen);
      if (b) return object(...b);
      unknown(n, 'styleの参照先を解析できません（別の.ts・可変値・循環・スコープ）'); return;
    }
    if (ts.isConditionalExpression(n)) {
      object(n.whenTrue, seen); object(n.whenFalse, seen);
      unknown(n, 'styleの条件分岐の実行結果は未検証です'); return;
    }
    if (!ts.isObjectLiteralExpression(n)) { unknown(n, 'styleオブジェクトを静的に解析できません'); return; }
    for (const p of n.properties) {
      if (ts.isSpreadAssignment(p)) { object(p.expression, seen); continue; }
      if (!ts.isPropertyAssignment(p) || ts.isComputedPropertyName(p.name)) { unknown(p, 'styleのキー・メソッド・省略形が未対応です'); continue; }
      const key = p.name.text;
      if (colorKey.test(key) || dimensionKey.test(key)) value(p.initializer, colorKey.test(key) ? 'color' : 'dimension', seen);
      else out.limits.push('色・余白・角丸以外のstyleプロパティはこのReact検査の対象外です');
    }
  }
  function classString(s, n) {
    // 閉じていない角括弧は、続きが動的な値の側にある（`p-[${x}px]`）。残りだけを見て通さない。
    if (/[[\]]/.test(s.replace(/\[[^\[\]]*\]/g, ''))) unknown(n, '途中で切れたTailwindの任意値は未解析です');
    // 空白を含む任意値も壊さず、任意variantの中の角括弧を値と混同しない。
    const classes = s.match(/(?:[^\s\[]|\[[^\]]*\])+/g) ?? [];
    for (const c of classes) {
      const m = c.match(/(?:^|:)(?:-?(?:p[trblxyse]?|m[trblxyse]?|gap(?:-[xy])?|space-[xy]|rounded(?:-[a-z]+)?|bg|text|border(?:-[a-z]+)?|fill|stroke))-\[(.*)\]!?$/);
      const arbitrary = c.match(/(?:^|:)\[([\w-]+):(.*)\]!?$/);
      const prop = arbitrary?.[1]?.replace(/-([a-z])/g, (_, x) => x.toUpperCase());
      const v = m?.[1] ?? arbitrary?.[2];
      if (v !== undefined && (!arbitrary || colorKey.test(prop) || dimensionKey.test(prop))) {
        const color = /(?:^|:)(?:bg|text|fill|stroke)-/.test(c) || (prop && colorKey.test(prop));
        const result = cssValue(v.replaceAll('_', ' '), color ? 'color' : 'dimension');
        if (result === 'unknown') unknown(n, `Tailwind任意値が未対応です: ${c}`);
        else { out.parsed++; if (result === 'raw') violation(n, 'tailwind', c); }
        if (v.includes('var(')) out.limits.push('CSS変数の存在・用途・Figmaとの対応は未検証です');
      } else {
        if (c.includes('[')) unknown(n, `対象外または未対応のTailwind構文です: ${c}`);
        else out.parsed++;
        out.limits.push('意味付きTailwindクラスとトークンの対応は未検証です');
      }
    }
  }
  // 名前が、いちばん近いどの宣言を指すか。`var` と、宣言が見つからない名前は推測しない。
  const patternElement = (name, text) => {
    if (ts.isIdentifier(name)) return null;
    for (const e of name.elements) {
      if (!ts.isBindingElement(e)) continue;
      if (ts.isIdentifier(e.name)) { if (e.name.text === text) return e; }
      else { const inner = patternElement(e.name, text); if (inner) return inner; }
    }
    return null;
  };
  const declares = (name, text) => ts.isIdentifier(name) ? name.text === text : patternElement(name, text) !== null;
  const vars = new Set();
  const gatherVars = n => {
    if (ts.isVariableDeclarationList(n) && !(n.flags & ts.NodeFlags.BlockScoped)) {
      for (const d of n.declarations) {
        const names = m => ts.isIdentifier(m) ? vars.add(m.text) : m.elements.forEach(e => ts.isBindingElement(e) && names(e.name));
        names(d.name);
      }
    }
    ts.forEachChild(n, gatherVars);
  };
  gatherVars(sf);
  function resolve(id) {
    const text = id.text;
    if (vars.has(text)) return null;
    for (let p = id.parent; p; p = p.parent) {
      if (ts.isFunctionLike(p)) {
        const param = p.parameters.find(x => declares(x.name, text));
        if (param) {
          const element = patternElement(param.name, text);
          return { kind: 'param', fn: p, param, element, node: element ?? param };
        }
        if ((ts.isFunctionExpression(p)) && p.name?.text === text) return null;
      }
      if (ts.isCatchClause(p) && p.variableDeclaration && declares(p.variableDeclaration.name, text)) return null;
      const lists = [];
      if (ts.isForStatement(p) || ts.isForInStatement(p) || ts.isForOfStatement(p)) {
        if (p.initializer && ts.isVariableDeclarationList(p.initializer)) lists.push(p.initializer);
      }
      for (const st of (ts.isBlock(p) || ts.isSourceFile(p) || ts.isCaseOrDefaultClause(p)) ? p.statements : []) {
        if (ts.isVariableStatement(st)) lists.push(st.declarationList);
        else if ((ts.isFunctionDeclaration(st) || ts.isClassDeclaration(st) || ts.isEnumDeclaration(st)) && st.name?.text === text) return null;
        else if (ts.isImportDeclaration(st) && st.importClause) {
          const from = st.moduleSpecifier.text, c = st.importClause, b = c.namedBindings;
          if (c.name?.text === text) return { kind: 'import', from, whole: true };
          if (b && ts.isNamespaceImport(b) && b.name.text === text) return { kind: 'import', from, whole: true };
          if (b && ts.isNamedImports(b) && b.elements.some(e => e.name.text === text)) return { kind: 'import', from, whole: false };
        }
      }
      for (const l of lists) for (const d of l.declarations) {
        if (!declares(d.name, text)) continue;
        const loop = !ts.isVariableStatement(l.parent);
        return l.flags & ts.NodeFlags.Const && !loop
          ? { kind: 'const', init: d.initializer, element: patternElement(d.name, text), pattern: d.name,
            node: patternElement(d.name, text) ?? d } : null;
      }
    }
    return null;
  }
  // 部品（大文字で始まる名前の関数）か。memo・forwardRef で包んだ物も見る。
  function isComponent(fn) {
    if (fn.name && ts.isIdentifier(fn.name)) return /^[A-Z]/.test(fn.name.text);
    let p = fn.parent;
    while (p && (ts.isParenthesizedExpression(p) || (ts.isCallExpression(p) &&
      /^(?:React\.)?(?:memo|forwardRef)$/.test(p.expression.getText(sf))))) p = p.parent;
    return !!p && ts.isVariableDeclaration(p) && ts.isIdentifier(p.name) && /^[A-Z]/.test(p.name.text);
  }
  const passed = '部品が受けたpropsのclassName/styleは、渡す側の属性で検査します（部品と別のファイルで、部品やcreateElementを別の名前・計算した名前・オブジェクトを通して使って渡す値と、別の名前のpropsが同じstyleを指しているときの書き換えは未検証です）';
  // --- 受けた props と、中身の決まった定数が、途中で書き換えられていないか ---------------------------
  // **書き換えの形を並べて禁じない。読むだけと分かる使い方だけを認める**（2026-12-23 の監査）。別の名前に取ってから
  // 書き換える・`Object.assign(props.style, …)`・分割代入など、並べた形の外から通っていた。
  const references = new Map();
  const isReference = n => {
    const p = n.parent;
    if ((ts.isPropertyAccessExpression(p) || ts.isPropertyAssignment(p) || ts.isJsxAttribute(p) || ts.isMethodDeclaration(p)) && p.name === n) return false;
    if (ts.isBindingElement(p)) return p.initializer === n;
    if ((ts.isParameter(p) || ts.isVariableDeclaration(p)) && p.name === n) return false;
    for (let q = p; q && !ts.isStatement(q); q = q.parent) if (ts.isTypeNode(q)) return false;
    return true;
  };
  const gatherReferences = n => {
    if (ts.isIdentifier(n) && isReference(n)) {
      const list = references.get(n.text) ?? [];
      list.push(n); references.set(n.text, list);
    }
    ts.forEachChild(n, gatherReferences);
  };
  gatherReferences(sf);
  const isLogical = n => ts.isBinaryExpression(n) && [ts.SyntaxKind.AmpersandAmpersandToken, ts.SyntaxKind.BarBarToken,
    ts.SyntaxKind.QuestionQuestionToken].includes(n.operatorToken.kind);
  // 値がそのまま出ていく所まで上がる。`null` は、真偽や比較に使うだけで値が出ていかない（読むだけ）
  function outlet(n) {
    for (let p = n.parent; ; n = p, p = n.parent) {
      if (ts.isParenthesizedExpression(p) || ts.isAsExpression(p) || ts.isSatisfiesExpression(p) ||
          ts.isNonNullExpression(p) || ts.isTypeAssertionExpression(p)) continue;
      if (ts.isConditionalExpression(p)) { if (p.condition === n) return null; continue; }
      if (isLogical(p)) {
        if (p.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken && p.left === n) return null;
        continue;
      }
      if (ts.isTypeOfExpression(p) || (ts.isPrefixUnaryExpression(p) && p.operator === ts.SyntaxKind.ExclamationToken)) return null;
      if ((ts.isIfStatement(p)) && p.expression === n) return null;
      if (ts.isBinaryExpression(p) && [ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.EqualsEqualsEqualsToken,
        ts.SyntaxKind.ExclamationEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.SyntaxKind.InKeyword]
        .includes(p.operatorToken.kind)) return null;
      return n;
    }
  }
  const inHookDeps = n => ts.isArrayLiteralExpression(n.parent) && ts.isCallExpression(n.parent.parent) &&
    n.parent.parent.arguments.indexOf(n.parent) > 0 &&
    /^(?:React\.)?use(?:Effect|LayoutEffect|InsertionEffect|Memo|Callback|ImperativeHandle)$/.test(n.parent.parent.expression.getText(sf));
  // props の写しや style を入れたオブジェクトも、JSX に渡すだけか（変数に取った写しは、style を共有する）
  // `style` でない名前で入れた style は、変数に取ったあとの使い方を追えない（`{ s: props.style }` の `q.s.padding = …`）
  const objectIsRead = (n, key = 'style') => {
    if (!ts.isObjectLiteralExpression(n)) return false;
    const p = (outlet(n) ?? n).parent;
    return ts.isJsxSpreadAttribute(p) || (ts.isVariableDeclaration(p) && key === 'style' && aliasIsRead(p, 'props'));
  };
  // 値を入れ直す所・消す所（`a.b = …`・`[a.b] = …`・`for (a.b of …)`・`delete a.b`・`a.b++`）か
  function isWritten(n) {
    for (let p = n.parent; p && !ts.isStatement(p) && !ts.isFunctionLike(p); n = p, p = n.parent) {
      if (ts.isDeleteExpression(p) || ts.isPostfixUnaryExpression(p)) return true;
      if (ts.isPrefixUnaryExpression(p)) return [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(p.operator);
      if (ts.isBinaryExpression(p)) {
        const op = p.operatorToken.kind;
        if (op >= ts.SyntaxKind.FirstAssignment && op <= ts.SyntaxKind.LastAssignment) { if (p.left === n) return true; }
        else return false;
      } else if (ts.isCallExpression(p) || ts.isJsxExpression(p) || ts.isPropertyAccessExpression(p) || ts.isElementAccessExpression(p) ||
                 ts.isConditionalExpression(p)) return false;
    }
    const p = n.parent;
    return !!p && (ts.isForOfStatement(p) || ts.isForInStatement(p)) && p.initializer === n;
  }
  // style の値（オブジェクト）を、読むだけの使い方か
  function readsStyle(n) {
    const v = outlet(n);
    if (!v) return true;
    const p = v.parent;
    if (ts.isJsxExpression(p) || ts.isSpreadAssignment(p) || ts.isJsxSpreadAttribute(p) || inHookDeps(v)) return true; // 写しは別の物になる
    if ((ts.isPropertyAccessExpression(p) || ts.isElementAccessExpression(p)) && p.expression === v)
      return !isWritten(p) && !(ts.isCallExpression(p.parent) && p.parent.expression === p);
    if ((ts.isPropertyAssignment(p) && p.initializer === v) || ts.isShorthandPropertyAssignment(p))
      return objectIsRead(p.parent, ts.isComputedPropertyName(p.name) ? null : p.name.text);
    if (ts.isVariableDeclaration(p) && p.initializer === v) return aliasIsRead(p, 'style');
    return false;
  }
  // props の全体（と残り全部）を、読むだけの使い方か
  function readsProps(n) {
    const v = outlet(n);
    if (!v) return true;
    const p = v.parent;
    if (ts.isJsxSpreadAttribute(p) || inHookDeps(v)) return true;
    if (ts.isSpreadAssignment(p)) return objectIsRead(p.parent);
    if ((ts.isPropertyAccessExpression(p) || ts.isElementAccessExpression(p)) && p.expression === v) {
      const key = ts.isPropertyAccessExpression(p) ? p.name.text : string(p.argumentExpression);
      if (key === 'style') return !isWritten(p) && readsStyle(p);
      return key !== null && (key !== 'className' || !isWritten(p));    // ほかの名前は、書き換えても見た目の値にならない
    }
    if (ts.isVariableDeclaration(p) && p.initializer === v) return aliasIsRead(p, 'props');
    return false;
  }
  // クラスの名前（文字）だけが並ぶ配列・対応の表を、読むだけの使い方か
  const listReaders = new Set(['join', 'filter', 'map', 'includes', 'indexOf', 'slice', 'concat', 'at']);
  function readsTable(n) {
    const v = outlet(n);
    if (!v) return true;
    const p = v.parent;
    if (ts.isSpreadElement(p) || ts.isSpreadAssignment(p) || inHookDeps(v)) return true;
    if ((ts.isPropertyAccessExpression(p) || ts.isElementAccessExpression(p)) && p.expression === v)
      return !isWritten(p) && (!(ts.isCallExpression(p.parent) && p.parent.expression === p) ||
        (ts.isPropertyAccessExpression(p) && listReaders.has(p.name.text)));
    if (ts.isVariableDeclaration(p) && p.initializer === v) return aliasIsRead(p, 'table');
    return false;
  }
  const readers = { style: readsStyle, props: readsProps, table: readsTable };
  const readOnly = new Map();
  // 宣言 node を指す text の使い方が、全部読むだけか
  function usesAreRead(node, text, reads) {
    const memo = readOnly.get(node);
    if (memo !== undefined) return memo;
    readOnly.set(node, true);                     // 互いに参照する間は、ほかの使い方で決める
    const ok = (references.get(text) ?? []).every(id => resolve(id)?.node !== node || reads(id));
    readOnly.set(node, ok);
    return ok;
  }
  // `const q = props`・`const { style, ...rest } = props` の、受けた側の名前も全部見る
  function aliasIsRead(d, kind) {
    if (!(d.parent.flags & ts.NodeFlags.Const)) return false;
    if (ts.isIdentifier(d.name)) return usesAreRead(d, d.name.text, readers[kind]);
    return patternIsRead(d.name, kind);
  }
  function patternIsRead(pattern, kind) {
    if (!ts.isObjectBindingPattern(pattern)) return false;
    if (kind !== 'props') return true;            // 中の値は文字か数。取り出しても元は変わらない
    return pattern.elements.every(e => {
      const key = e.propertyName ?? e.name;
      if (e.dotDotDotToken) return ts.isIdentifier(e.name) && usesAreRead(e, e.name.text, readsProps);
      if (!ts.isIdentifier(key) && !ts.isStringLiteral(key)) return false;   // 計算した名前
      if (key.text !== 'style') return true;
      return ts.isIdentifier(e.name) ? usesAreRead(e, e.name.text, readsStyle) : patternIsRead(e.name, 'style');
    });
  }
  // `arguments[0]` は、受けた props の別の名前になる
  const usesArguments = fn => !ts.isArrowFunction(fn) && (references.get('arguments') ?? []).some(id => {
    for (let p = id.parent; p; p = p.parent) if (p === fn) return true;
    return false;
  });
  function propsAreRead(fn, param) {
    if (usesArguments(fn)) return false;
    return ts.isIdentifier(param.name) ? usesAreRead(param, param.name.text, readsProps) : patternIsRead(param.name, 'props');
  }
  const forwarding = new Set();                   // 受けた props を通した部品。使われ方を最後に見る（strayUses）
  // 部品が受けた props から来た名前か。{ whole: true } は props 全体（と残り全部）、{ key, fallback } はその中の1つ。
  function fromProps(id, seen = new Set()) {
    if (!ts.isIdentifier(id) || assigned.has(id.text)) return null;
    const d = resolve(id);
    if (!d) return null;
    let element = d.element, pattern;
    if (d.kind === 'param') {
      if (!isComponent(d.fn) || d.fn.parameters[0] !== d.param) return null;
      const none = d.param.initializer;       // `({ className } = {})`
      if (none && !(ts.isObjectLiteralExpression(none) && !none.properties.length)) return null;
      // 分けて受けた className は文字なので、ほかの props が書き換えられても変わらない
      if (!(element && (element.propertyName ?? element.name).getText(sf) === 'className') && !propsAreRead(d.fn, d.param)) return null;
      forwarding.add(d.fn);
      pattern = d.param.name;
    } else if (d.kind === 'const' && d.init && !seen.has(d.init)) {
      const init = unwrap(d.init);
      if (!ts.isIdentifier(init) || !fromProps(init, new Set([...seen, d.init]))?.whole) return null;
      pattern = d.pattern;
    } else return null;
    if (!element) return { whole: true };
    if (element.parent !== pattern || !ts.isObjectBindingPattern(pattern)) return null; // 入れ子の中身は見ない
    if (element.dotDotDotToken) return { whole: true };
    const key = element.propertyName ?? element.name;
    return ts.isIdentifier(key) || ts.isStringLiteral(key) ? { key: key.text, fallback: element.initializer } : null;
  }
  // `props.className` と、分けて受けた `className` の両方。渡す側で検査する名前（className・style）だけを認める。
  function receivedProp(n, name, check) {
    if (ts.isPropertyAccessExpression(n) && n.name.text === name && fromProps(n.expression)?.whole) return true;
    const got = ts.isIdentifier(n) ? fromProps(n) : null;
    if (got?.key !== name) return false;
    if (got.fallback) check(got.fallback);        // 渡されなかったときの値は、ここにしか書かれていない
    return true;
  }
  function cssModuleOf(n) {
    const inside = ts.isPropertyAccessExpression(n) || ts.isElementAccessExpression(n);
    const id = inside ? n.expression : n;
    if (!ts.isIdentifier(id)) return null;
    const d = resolve(id);
    return d?.kind === 'import' && cssModule.test(d.from) && d.whole === inside ? d.from : null;
  }
  const isNothing = n => ts.isNumericLiteral(n) || [ts.SyntaxKind.NullKeyword, ts.SyntaxKind.FalseKeyword,
    ts.SyntaxKind.TrueKeyword].includes(n.kind) || (ts.isIdentifier(n) && n.text === 'undefined');
  // 中身が変わらない const の配列・オブジェクト。kind は、その定数の使い方の見方（`readers`）
  function constLiteral(n, test, kind = 'table') {
    n = unwrap(n);
    if (test(n)) return n;
    if (!ts.isIdentifier(n)) return null;
    const d = resolve(n);
    const init = d?.kind === 'const' && !d.element && d.init ? unwrap(d.init) : null;
    return init && test(init) && aliasIsRead(d.node, kind) ? init : null;
  }
  function classList(elements, seen) {
    for (const e of elements) {
      if (ts.isOmittedExpression(e)) continue;
      if (!ts.isSpreadElement(e)) { classes(e, seen); continue; }
      const list = constLiteral(e.expression, ts.isArrayLiteralExpression);
      if (list && !seen.has(list)) classList(list.elements, new Set([...seen, list]));
      else unknown(e, 'classNameの動的値・補間・参照先は未解析です');
    }
  }
  function classCall(n, seen) {
    const f = n.expression;
    // [a, b].filter(Boolean).join(' ')
    if (ts.isPropertyAccessExpression(f) && f.name.text === 'join' && n.arguments.length === 1 &&
        /^\s+$/.test(string(n.arguments[0]) ?? '')) {
      let list = unwrap(f.expression);
      if (ts.isCallExpression(list) && ts.isPropertyAccessExpression(list.expression) && list.expression.name.text === 'filter' &&
          list.arguments.length === 1 && list.arguments[0].getText(sf) === 'Boolean') list = unwrap(list.expression.expression);
      const literal = constLiteral(list, ts.isArrayLiteralExpression);
      if (literal && !seen.has(literal)) { classList(literal.elements, new Set([...seen, literal])); return true; }
    }
    // clsx(a, { [styles.b]: on })
    const d = ts.isIdentifier(f) ? resolve(f) : null;
    if (d?.kind !== 'import' || !classJoiners.has(d.from)) return false;
    const arg = a => {
      a = unwrap(a);
      if (ts.isArrayLiteralExpression(a)) a.elements.forEach(arg);
      else if (ts.isObjectLiteralExpression(a)) for (const p of a.properties) {
        if (!ts.isPropertyAssignment(p) && !ts.isShorthandPropertyAssignment(p)) unknown(p, 'classNameの動的値・補間・参照先は未解析です');
        else if (ts.isComputedPropertyName(p.name)) classes(p.name.expression, seen);
        else classString(p.name.text, p);
      } else if (ts.isBinaryExpression(a) && a.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken) arg(a.right);
      else classes(a, seen);
    };
    n.arguments.forEach(arg);
    return true;
  }
  function classes(n, seen = new Set()) {
    n = unwrap(n);
    const s = string(n);
    if (s !== null) return classString(s, n);
    if (isNothing(n)) return;
    const from = cssModuleOf(n);
    if (from) {
      out.parsed++;
      if (!out.cssModules.some(m => m.from === from)) out.cssModules.push({ from, line: loc(n) });
      return;
    }
    if (receivedProp(n, 'className', v => classes(v, seen))) { out.parsed++; out.limits.push(passed); return; }
    // どちらになっても検査が済むように、枝を全部見る。条件そのものは値にならない。
    if (ts.isConditionalExpression(n)) { classes(n.whenTrue, seen); classes(n.whenFalse, seen); return; }
    if (ts.isBinaryExpression(n)) {
      const op = n.operatorToken.kind;
      if (op === ts.SyntaxKind.AmpersandAmpersandToken) return classes(n.right, seen);
      if ([ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.PlusToken].includes(op)) {
        classes(n.left, seen); classes(n.right, seen); return;
      }
    }
    if (ts.isTemplateExpression(n)) {
      // 固定の文字は、つなげずに1つずつ見る。`p-[` のような途中までの物は未対応として残る。
      for (const t of [n.head, ...n.templateSpans.map(x => x.literal)]) classString(t.text, n);
      for (const span of n.templateSpans) classes(span.expression, seen);
      return;
    }
    if (ts.isIdentifier(n)) {
      const d = resolve(n);
      if (d?.kind === 'const' && !d.element && d.init && !seen.has(d.init)) return classes(d.init, new Set([...seen, d.init]));
    }
    if (ts.isPropertyAccessExpression(n) || ts.isElementAccessExpression(n)) {
      const table = constLiteral(n.expression, ts.isObjectLiteralExpression);
      if (table && !seen.has(table) && table.properties.every(ts.isPropertyAssignment)) {
        for (const p of table.properties) classes(p.initializer, new Set([...seen, table]));
        return;
      }
    }
    if (ts.isCallExpression(n) && classCall(n, seen)) return;
    unknown(n, 'classNameの動的値・補間・参照先は未解析です');
  }
  function styles(n) {
    if (receivedProp(unwrap(n), 'style', v => object(v))) { out.parsed++; out.limits.push(passed); return; }
    object(n);
  }
  function spread(n, seen = new Set()) {
    n = unwrap(n);
    if (isNothing(n)) return;
    if (ts.isConditionalExpression(n)) { spread(n.whenTrue, seen); spread(n.whenFalse, seen); return; }
    if (ts.isBinaryExpression(n) && n.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken) return spread(n.right, seen);
    if (fromProps(n)?.whole) { out.parsed++; out.limits.push(passed); return; }
    const literal = constLiteral(n, ts.isObjectLiteralExpression, 'props');
    if (!literal || seen.has(literal)) { unknown(n, 'JSXスプレッドに含まれるstyle/classNameは未解析です'); return; }
    out.parsed++;
    for (const p of literal.properties) {
      if (ts.isSpreadAssignment(p)) { spread(p.expression, new Set([...seen, literal])); continue; }
      if (ts.isComputedPropertyName(p.name)) { unknown(p, 'JSXスプレッドに含まれるstyle/classNameは未解析です'); continue; }
      if (!['className', 'style'].includes(p.name.text)) continue;
      const v = ts.isPropertyAssignment(p) ? p.initializer : null;
      // `{ className }` の省略形は、名前がプロパティの側にあるので、名前から宣言をたどる
      if (ts.isShorthandPropertyAssignment(p)) (p.name.text === 'style' ? styles : classes)(p.name);
      else if (!v) unknown(p, 'JSXスプレッドに含まれるstyle/classNameは未解析です');
      else (p.name.text === 'style' ? styles : classes)(v);
    }
  }
  // --- JSX の属性でない渡し方 ---------------------------------------------------------------------
  // 受けた側（`{...props}`）を通すので、渡す側はどの書き方でも見る（2026-12-23 の監査。前は受けた側で止まっていた）
  const creator = /^(?:React\.)?(?:createElement|cloneElement)$/;
  // 部品の名前か（このファイルの部品か、大文字で始まる名前で読み込んだ物）
  function namesComponent(n) {
    n = unwrap(n);
    if (!ts.isIdentifier(n) || !/^[A-Z]/.test(n.text)) return false;
    for (let p = n.parent; p; p = p.parent) for (const st of (ts.isBlock(p) || ts.isSourceFile(p)) ? p.statements : [])
      if (ts.isFunctionDeclaration(st) && st.name?.text === n.text) return true;
    const d = resolve(n);
    if (d?.kind === 'import') return true;
    let init = d?.kind === 'const' && !d.element && d.init ? unwrap(d.init) : null;
    while (init && ts.isCallExpression(init) && /^(?:React\.)?(?:memo|forwardRef)$/.test(init.expression.getText(sf))) init = unwrap(init.arguments[0]);
    return !!init && ts.isFunctionLike(init);
  }
  // 書き出した部品（`exports.B`）
  const exported = /^(?:module\.)?exports\.[A-Z]\w*$/;
  const passedElsewhere = n => unknown(n, '部品に渡すpropsのstyle/classNameは未解析です');
  function call(n) {
    const f = unwrap(n.expression), args = n.arguments;
    if (creator.test(f.getText(sf))) { if (args[1]) spread(args[1]); return; }
    if (namesComponent(f)) { if (args[0]) spread(args[0]); return; }                 // A({ style: … })
    if (!ts.isPropertyAccessExpression(f)) return;
    if (exported.test(f.getText(sf)) && args[0]) { spread(args[0]); return; }       // exports.B({ style: … })
    if (['call', 'apply', 'bind'].includes(f.name.text) && namesComponent(f.expression)) passedElsewhere(n);
    if (['map', 'flatMap', 'from'].includes(f.name.text)) for (const a of args) if (namesComponent(a)) passedElsewhere(a);
    if (f.getText(sf) === 'Object.assign' && args[0] && namesComponent(args[0])) for (const a of args.slice(1)) {
      const literal = constLiteral(a, ts.isObjectLiteralExpression, 'props');
      if (!literal) passedElsewhere(a);
      else for (const p of literal.properties) {
        const key = p.name && !ts.isComputedPropertyName(p.name) ? p.name.text : null;       // null は、spread と計算した名前
        if (key === 'defaultProps' && ts.isPropertyAssignment(p)) spread(p.initializer);
        else if (key === 'defaultProps' || key === null) passedElsewhere(p);
      }
    }
  }
  // --- 部品の使われ方 ---------------------------------------------------------------------------
  // **渡す書き方を並べて探さない。渡す側を見られると分かる使い方だけを認める**（2026-12-23 の監査）。`createElement` の別名・
  // `jsx()`・部品の別名・オブジェクトに入れて呼ぶ・`defineProperty` など、並べた形の外から13通りが通っていた。
  // このファイルで宣言した名前（どこの宣言でも。import は除く）と、文字か数しか入れていない項目の名前
  const declared = new Set(), scalar = new Set(), other = new Set();
  const plainArg = a => ts.isStringLiteralLike(a) || ts.isNumericLiteral(a);
  (function look(n) {
    if ((ts.isVariableDeclaration(n) || ts.isParameter(n) || ts.isBindingElement(n) || ts.isFunctionLike(n) || ts.isClassLike(n)) &&
        n.name && ts.isIdentifier(n.name)) declared.add(n.name.text);
    if (ts.isPropertyAssignment(n) && !ts.isComputedPropertyName(n.name)) (plainArg(n.initializer) ? scalar : other).add(n.name.text);
    if (ts.isShorthandPropertyAssignment(n)) other.add(n.name.text);
    if (ts.isBinaryExpression(n) && ts.isPropertyAccessExpression(n.left)) other.add(n.left.name.text);
    ts.forEachChild(n, look);
  })(sf);
  const plainKey = key => scalar.has(key) && !other.has(key);
  const local = id => !ts.isIdentifier(id) || declared.has(id.text);
  const wrapper = /^(?:(?:React\.)?(?:memo|forwardRef)|Object\.assign)$/;
  function strayUses(fn) {
    const stray = new Set(), seen = new Set(), seenHeld = new Set();
    // 部品を指す名前の使い方を全部見る。どの宣言か決められない同じ名前も、この部品とみなす。
    // held は、部品を中に持つ物（`{ Root, Item }`・`Card.Header = …` の Card）。取り出した物も、同じ決まりで見る
    const names = (text, node, held = false) => {
      const done = held ? seenHeld : seen;
      if (done.has(node)) return;
      done.add(node);
      for (const id of references.get(text) ?? []) {
        const p = id.parent, d = resolve(id);
        if ((p.name === id && !ts.isExportSpecifier(p) && !ts.isShorthandPropertyAssignment(p)) || ts.isImportSpecifier(p)) continue;
        if (!d || d.node === node) use(id, held);
      }
    };
    // 受け取る名前。`const M = …` と、残りをまとめない `const { Root, Item } = M`
    const bind = (name, node, held) => {
      if (ts.isIdentifier(name)) return names(name.text, node, held);
      if (held && ts.isObjectBindingPattern(name) && name.elements.every(e => !e.dotDotDotToken && !e.initializer && ts.isIdentifier(e.name)))
        return name.elements.forEach(e => { if (!plainKey((e.propertyName ?? e.name).text)) names(e.name.text, e, held); });
      stray.add(name);
    };
    const root = n => { while (ts.isPropertyAccessExpression(n) || ts.isCallExpression(n)) n = n.expression; return n; };
    // 部品を入れた表。props を一緒に入れている表は、誰がそれを部品へ渡すか追えない
    const hold = (literal, v) => {
      const carries = ts.isObjectLiteralExpression(literal) && literal.properties.some(q => !q.name || ts.isComputedPropertyName(q.name) ||
        /^(?:style|className|args|props|defaultProps)$/.test(q.name.text));
      carries ? stray.add(v) : use(literal, true);
    };
    const use = (n, held = false) => {
      const v = outlet(n);
      if (!v) return;
      const p = v.parent;
      if (ts.isJsxOpeningElement(p) || ts.isJsxSelfClosingElement(p) || ts.isJsxClosingElement(p) ||
          ts.isExportAssignment(p) || ts.isExportSpecifier(p) || ts.isExpressionStatement(p) || inHookDeps(v)) return;
      if (ts.isVariableDeclaration(p) && p.initializer === v && p.parent.flags & ts.NodeFlags.Const) return bind(p.name, p, held);
      if ((ts.isPropertyAssignment(p) && p.initializer === v && !ts.isComputedPropertyName(p.name)) || ts.isShorthandPropertyAssignment(p))
        return hold(p.parent, v);
      if (ts.isArrayLiteralExpression(p)) return hold(p, v);
      // 別のファイルの部品へ渡す（`<Box as={A}/>`）。このファイルの部品なら、受け取った名前で呼べるので認めない
      if (ts.isJsxExpression(p) && ts.isJsxAttribute(p.parent) && !local(root(p.parent.parent.parent.tagName))) return;
      if (ts.isBinaryExpression(p) && p.right === v && p.operatorToken.kind === ts.SyntaxKind.EqualsToken && ts.isPropertyAccessExpression(p.left)) {
        const to = p.left.expression, key = p.left.name.text;
        if (/^(?:module\.)?exports(?:\.\w+)?$/.test(p.left.getText(sf))) return;
        if (key !== 'defaultProps' && ts.isIdentifier(to)) return names(to.text, resolve(to)?.node ?? to, true);   // Card.Header = CardHeader
      }
      if (held && (ts.isPropertyAccessExpression(p) || ts.isElementAccessExpression(p)) && p.expression === v) {
        const key = ts.isPropertyAccessExpression(p) ? p.name.text : string(p.argumentExpression);
        if (plainKey(key)) return;                      // 表の id や見出し
        const written = ts.isBinaryExpression(p.parent) && p.parent.left === p, c = p.parent;
        if (!(ts.isCallExpression(c) && c.expression === p)) return key === 'defaultProps' || written ? undefined : use(p, true);
        const each = ['map', 'forEach'].includes(key) && c.arguments.length === 1 && unwrap(c.arguments[0]);
        if (each && ts.isFunctionLike(each) && each.parameters.length === 1 && !each.parameters[0].initializer)
          return bind(each.parameters[0].name, each.parameters[0], true);
      }
      if ((ts.isPropertyAccessExpression(p) || ts.isElementAccessExpression(p)) && p.expression === v) {
        const key = ts.isPropertyAccessExpression(p) ? p.name.text : string(p.argumentExpression);
        let top = p;
        while ((ts.isPropertyAccessExpression(top.parent) || ts.isElementAccessExpression(top.parent)) && top.parent.expression === top) top = top.parent;
        const sets = ts.isBinaryExpression(top.parent) && top.parent.left === top && top.parent.operatorToken.kind === ts.SyntaxKind.EqualsToken;
        const called = ts.isCallExpression(p.parent) && p.parent.expression === p;
        if (key !== null && (key === 'defaultProps' ? sets : !called || ['call', 'apply', 'bind'].includes(key)) && namesComponent(v)) return;
      } else if (ts.isCallExpression(p)) {
        const f = unwrap(p.expression), text = f.getText(sf), first = p.arguments[0] === v;
        if (p.expression === v && namesComponent(v)) return;                                // A({ style: … })
        if (first && creator.test(text)) return;
        if (first && wrapper.test(text)) return use(p, held);                               // 包んだ物も、同じ部品
        if (text === 'Object.assign' && ts.isIdentifier(p.arguments[0]) && ts.isObjectLiteralExpression(v)) {
          names(p.arguments[0].text, resolve(p.arguments[0])?.node ?? p.arguments[0], true);
          return use(p, true);
        }
        // 別のファイルの関数で包む・登録する（`observer(A)`）。ほかの引数で props を渡せる形は認めない
        if (!held && !local(root(f)) && ts.isIdentifier(root(f)) && !['call', 'apply', 'bind'].includes(f.name?.text) &&
            p.arguments.every(a => a === v || plainArg(a))) return use(p);
        if (ts.isPropertyAccessExpression(f) && ['map', 'flatMap', 'from'].includes(f.name.text) && namesComponent(v)) return;
      }
      stray.add(v);
    };
    if (ts.isFunctionDeclaration(fn)) { if (fn.name) names(fn.name.text, fn); }
    else {
      if (fn.name && ts.isIdentifier(fn.name)) names(fn.name.text, fn);
      use(fn);
    }
    return stray;
  }
  const walk = n => {
    if (ts.isCallExpression(n)) call(n);
    if (ts.isBinaryExpression(n) && n.operatorToken.kind === ts.SyntaxKind.EqualsToken) {      // A.defaultProps = …
      const path = [];
      let l = unwrap(n.left);
      while (ts.isPropertyAccessExpression(l) || ts.isElementAccessExpression(l)) {
        path.unshift(ts.isPropertyAccessExpression(l) ? l.name.text : string(l.argumentExpression)); l = unwrap(l.expression);
      }
      // `M.A.defaultProps = …`。部品を中に持つ物を通しても、大文字で始まる項目なら部品とみなす
      const at = path.indexOf('defaultProps');
      if (at > 0 && /^[A-Z]/.test(path[at - 1] ?? '')) path.splice(0, at);
      else if (at !== 0 || !namesComponent(l)) path.length = 0;
      if (path.length) {
        if (path.length === 1) spread(n.right);
        else if (path.length === 2 && path[1] === 'style') styles(n.right);
        else if (path.length === 2 && path[1] === 'className') classes(n.right);
        else if (path[1] === null || path[1] === 'style') passedElsewhere(n);
      }
    }
    if (ts.isJsxAttribute(n) && ['style', 'className'].includes(n.name.getText(sf))) {
      const v = n.initializer;
      if (!v) unknown(n, '値のないstyle/classNameです');
      else if (ts.isJsxExpression(v) && v.expression) {
        if (n.name.getText(sf) === 'style') styles(v.expression); else classes(v.expression);
      } else if (ts.isStringLiteral(v) && n.name.getText(sf) === 'className') classes(v);
      else unknown(n, '属性の形式が未対応です');
    }
    if (ts.isJsxSpreadAttribute(n)) spread(n.expression);
    ts.forEachChild(n, walk);
  };
  walk(sf);
  for (const n of new Set([...forwarding].flatMap(fn => [...strayUses(fn)])))
    unknown(n, '受けたpropsを通す部品を、渡す値を読み取れない形で使っています（別の名前・関数の引数・オブジェクトなど）');
  out.limits = [...new Set(out.limits)];
  return out;
}

export function analyzeExpectations(source, filename = 'test.mjs') {
  const sf=ts.createSourceFile(filename,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
  const out={parsed:0,unparsed:0,violations:[],unknown:[],files:1,
    limits:['期待値のファイル間参照・実行時データフローは未検証です']};
  if(sf.parseDiagnostics.length) {
    out.unparsed=sf.parseDiagnostics.length;
    out.unknown=sf.parseDiagnostics.map(d=>({line:1,why:ts.flattenDiagnosticMessageText(d.messageText,'\n')}));
    return out;
  }
  const check=(lhs,rhs)=>{
    const text=lhs.getText(sf);
    if(!/\b(?:style|background|color|backdropFilter|borderRadius|padding|margin|gap)|dataset\.(?:style|type|variant)/i.test(text)) return;
    const line=sf.getLineAndCharacterOfPosition(rhs.getStart(sf)).line+1;
    if(ts.isStringLiteral(rhs)||ts.isNoSubstitutionTemplateLiteral(rhs)||ts.isNumericLiteral(rhs)) {
      out.parsed++;
      if(rawUnit.test(rhs.text)||rawColor.test(rhs.text)||
        /dataset\.(?:style|type|variant)/i.test(text)||ts.isNumericLiteral(rhs))
        out.violations.push({line,category:'expectation',value:rhs.getText(sf)});
    } else {
      out.unparsed++; out.unknown.push({line,why:'期待値の式の出どころは静的に追跡していません'});
    }
  };
  const walk=n=>{
    if(ts.isBinaryExpression(n)&&[ts.SyntaxKind.EqualsEqualsToken,ts.SyntaxKind.EqualsEqualsEqualsToken,
      ts.SyntaxKind.ExclamationEqualsToken,ts.SyntaxKind.ExclamationEqualsEqualsToken].includes(n.operatorToken.kind)) check(n.left,n.right);
    if(ts.isCallExpression(n)&&/\.(?:equal|strictEqual|deepEqual)$/.test(n.expression.getText(sf))&&n.arguments.length>=2) check(n.arguments[0],n.arguments[1]);
    if(ts.isCallExpression(n)&&/^(?:evaluate|page\.evaluate)$/.test(n.expression.getText(sf))&&n.arguments[0]) {
      const arg=n.arguments[0];
      let inner=null;
      if(ts.isStringLiteral(arg)||ts.isNoSubstitutionTemplateLiteral(arg))inner=arg.text;
      else if(ts.isTemplateExpression(arg)) {
        inner=arg.head.text+arg.templateSpans.map(s=>'__HARNESS_DYNAMIC__'+s.literal.text).join('');
        out.unparsed++;out.unknown.push({line:sf.getLineAndCharacterOfPosition(arg.getStart(sf)).line+1,why:'ブラウザへ渡す式の補間は未検証です'});
      }
      if(inner!==null) {
        const report=analyzeExpectations(inner,filename);
        out.parsed+=report.parsed;out.unparsed+=report.unparsed;
        const offset=sf.getLineAndCharacterOfPosition(arg.getStart(sf)).line;
        out.violations.push(...report.violations.map(v=>({...v,line:v.line+offset})));
        out.unknown.push(...report.unknown.map(v=>({...v,line:v.line+offset})));
      }
    }
    ts.forEachChild(n,walk);
  };
  walk(sf);
  return out;
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  const { source, filename, mode } = JSON.parse(input);
  process.stdout.write(JSON.stringify(mode === 'expectations' ? analyzeExpectations(source, filename) : analyze(source, filename)));
}
