import test from 'node:test';
import assert from 'node:assert/strict';
import { analyze, analyzeExpectations } from '../engine/react_web_check.mjs';

const cases = [
  ['生の色・余白・角丸', '<div style={{ color: "white", padding:16, borderRadius:8 }}/>', 3, 0],
  ['入れ子', '<><div>{ok ? <span style={{marginTop:8}}/> : <span style={{borderRadius:4}}/>}</div></>', 2, 0],
  ['コメント・説明文字列', '<div>{/* padding:16; color:#fff */}<span title="style={{padding:16}} #fff" style={{padding:"var(--gap-xs)"}}/></div>', 0, 0],
  ['静的スプレッド', 'const s={padding:16}; const A=()=> <div style={{...s, borderRadius:8}}/>;', 2, 0, true],
  ['未知スプレッドと既知の生値', '<div style={{...unknown, padding:16}}/>', 1, 1],
  ['JSXスプレッド', '<div {...props}><span style={{padding:16}}/></div>', 1, 1],
  ['静的テンプレート', '<div className={`p-[16px] rounded-[8px]`}/>', 2, 0],
  ['動的テンプレート', '<div className={`p-[16px] ${dynamic} rounded-[8px]`}/>', 2, 1],
  ['任意プロパティと状態', '<div className="hover:p-[16px] md:rounded-[8px] [padding:12px]"/>', 3, 0],
  ['CSS変数', '<div style={{color:"var(--text-neutral-default)",padding:"var(--gap-xs)",borderRadius:"var(--radius-s)"}}/>', 0, 0],
  ['単位を混ぜた式', '<div style={{padding:"calc(var(--gap-xs) + 8px)"}}/>', 1, 0],
  ['フォールバック', '<div style={{padding:"var(--gap-xs, 8px)"}}/>', 1, 0],
  ['並記', '<div style={{padding:"var(--gap-xs) 8px"}}/>', 1, 0],
  ['無次元係数', '<div style={{padding:"calc(var(--gap-xs) * 2)"}}/>', 0, 0],
  ['左の無次元係数', '<div style={{padding:"calc(2 * var(--gap-xs))"}}/>', 0, 0],
  ['不正なCSS式を通さない', '<div style={{padding:"calc(var(--gap-xs) +*)"}}/>', 0, 1],
  ['未対応のCSS関数を通さない', '<div style={{padding:"mystery(var(--gap-xs))"}}/>', 0, 1],
  ['動的な混在式', '<div style={{padding:Spacing.md + 8}}/>', 1, 1],
  ['外部スタイル', '<div style={styles.card}/>', 0, 1],
  ['styleの条件分岐に生値がある', '<div style={flag ? {padding:16} : {padding:"var(--gap-xs)"}}/>', 1, 1],
  ['テンプレート内の色と動的値', '<div style={{color:`#fff ${x}`}}/>', 1, 1],
  ['計算キー', '<div style={{[key]:16}}/>', 0, 1],
  ['未知の関数', '<div style={{padding:compute()}}/>', 0, 1],
  ['トークンの任意値', '<div className="p-[var(--gap-xs)] rounded-[var(--radius-s)]"/>', 0, 0],
  ['意味付きクラス', '<div className="p-xs rounded-s bg-frame-neutral-default"/>', 0, 0],
  ['壊れた構文', '<div style={{padding:16}', 0, 1],
  ['循環', 'const s=s; const A=()=> <div style={s}/>;', 0, 1, true],
  ['不正な引用', '<div title="https://example.test/ // padding:16" style={{padding:16}}/>', 1, 0],
];
for (const suffix of ['tsx', 'jsx']) for (const [name, source, hits, missing, complete] of cases) {
  test(`${suffix}: ${name}`, () => {
    const r=analyze(complete ? source : `const A=()=>(${source});`, `a.${suffix}`);
    assert.equal(r.violations.length,hits,JSON.stringify(r));
    assert.equal(r.unparsed>0,missing>0,JSON.stringify(r));
    assert.ok(r.parsed>=r.violations.length || r.unparsed>0);
  });
}
test('文字列・正規表現をJSXと誤認しない', () => {
  const r=analyze('const s="<div style={{padding:16}}/>"; const r=/<div style=/; // #fff\n');
  assert.equal(r.parsed,0); assert.equal(r.violations.length,0);
});
test('対応関係の未検証範囲を出す', () => {
  const r=analyze('const A=()=> <div className="p-xs" style={{padding:"var(--gap-xs)"}}/>;');
  assert.ok(r.limits.some(x=>x.includes('Tailwind')));
  assert.ok(r.limits.some(x=>x.includes('Figma')));
});
test('未知のstyle参照を既知に丸めない',()=> {
  const r=analyze('import styles from "./styles"; const A=()=> <div style={styles}/>;');
  assert.equal(r.parsed,0); assert.equal(r.unparsed,1);
});
test('constオブジェクトが変更される場合は未解析に残す',()=> {
  const r=analyze('const s={padding:"var(--gap-xs)"}; s.padding=16; const A=()=> <div style={s}/>;');
  assert.equal(r.unparsed,1);assert.equal(r.parsed,0);
});
test('更新演算子・alias経由の変更を検証済みにしない',()=> {
  for (const source of [
    'const s={padding:0}; s.padding++; const A=()=> <div style={s}/>;',
    'const s={padding:0}; const alias=s; alias.padding=16; const A=()=> <div style={s}/>;',
    'const s={padding:0}; const container={inner:s}; container.inner.padding=16; const A=()=> <div style={s}/>;',
  ]) {
    const r=analyze(source); assert.equal(r.unparsed,1);assert.equal(r.parsed,0);
  }
});
test('引数・catchの同名変数を外側の定数と取り違えない',()=> {
  for (const source of [
    'const s={padding:"var(--gap-xs)"}; function A(s){return <div style={s}/>;}',
    'const s={padding:"var(--gap-xs)"}; function A({s}){return <div style={s}/>;}',
    'const s={padding:"var(--gap-xs)"}; try {throw 0;} catch(s){const A=()=> <div style={s}/>;}',
  ]) {
    const r=analyze(source);assert.equal(r.unparsed,1);assert.equal(r.parsed,0);
  }
});
test('Webの期待値の直書きを検出する',()=>{
  const r=analyzeExpectations('const ok=style.backdropFilter === "blur(8px)"; assert.equal(style.color,"rgb(0,0,0)");');
  assert.equal(r.violations.length,2);
  const good=analyzeExpectations('const ok=style.backdropFilter === expectedBlur; // variables.jsonから読む\n');
  assert.equal(good.violations.length,0);assert.equal(good.unparsed,1);
  const raw=analyzeExpectations('const ok=style.backdropFilter === "blur(8px)"; assert.equal(style.color,"rgb(0,0,0)");');
  assert.equal(raw.violations.length,2);
  const embedded=analyzeExpectations('await evaluate(`(()=>{return getComputedStyle(el).backdropFilter === "blur(8px)";})()`);');
  assert.equal(embedded.violations.length,1);
});

// #238: CSS Modules の className と、部品が受けた props は読める。**読めない物と直値は、今までどおり残る。**
const M='import styles from "./a.module.css";\n';
const readable = [
  // 受けた props を通す部品の、渡す値を見られる使い方
  ['部品の名前と表示名と export', 'export const A=(p)=> <div {...p}/>; A.displayName="A"; const B=()=> <A id="x"></A>; export {A as C}; export default A;'],
  ['包んだ部品', 'const Inner=React.forwardRef((p,ref)=> <div ref={ref} {...p}/>); const A=React.memo(Inner); export const B=()=> <A/>;'],
  ['名前つきの関数を包む', 'export default React.memo(function A(p){return <div {...p}/>;});'],
  // JSX で使うだけの表・付けた部品（2026-12-23 の監査で、止めすぎと分かった形）
  ...[
    ['Card.Header = CardHeader', '%const Card=(p)=> <div/>; Card.Header=A; export {Card}; const X=()=> <Card.Header id="x"/>;'],
    ['Object.assign で付ける', '%const Root=()=> <i/>; export const L=Object.assign(Root,{Item:A});'],
    ['名前空間の表', '%export const Menu={A}; const X=()=> <Menu.A id="x"/>;'],
    ['アイコンの表', '%const icons={home:A}; export function Icon({name}){const I=icons[name]; return <I id="x"/>;}'],
    ['配列の表', '%const l=[{id:1,label:"a",C:A}]; export const X=()=>l.map(i=> <i.C key={i.id} title={i.label}/>);'],
    ['配列の表を分けて受ける', '%const l=[{id:1,C:A}]; export const X=()=>l.map(({id,C})=> <C key={id}/>);'],
    ['外の関数で包む', 'import {observer} from "x"; %export default observer(A);'],
    ['外の関数を呼んだ物で包む', 'import {connect} from "x"; %export default connect(m)(A);'],
    ['外の関数に名前つきで登録', 'import {register} from "x"; %register("a",A);'],
    ['外の部品に渡す', 'import {Box,Grid} from "x"; %export const X=()=> <Box as={A}><Grid slots={{b:A}}/></Box>;'],
    ['module.exports', '%module.exports={A}; module.exports.B=A;'],
    ['meta の表', '%const meta={component:A}; export default meta;'],
  ].map(([k, s]) => [k, s.replace('%', 'const A=(p)=> <div {...p}/>; ')]),
  ['部品どうしの比べ', 'const A=(p)=> <div {...p}/>; const f=(c)=> c.type===A;'],
  ['同じ名前の別の物', 'const A=(p)=> <div {...p}/>; type T={A:string}; const f=({A})=> g(A);'],
  ['別の名前で写した style をその場で渡す', 'const A=(props)=> <B {...{s:props.style}} className={props.className}/>;'],
  ['CSS Modules', M+'const A=()=> <div className={styles.x}/>;'],
  ['CSS Modules・角括弧', M+'const A=({n})=> <div className={styles[`size${n}`]}/>;'],
  ['CSS Modules・名前つき', 'import { card } from "./a.module.scss"; const A=()=> <div className={card}/>;'],
  ['CSS Modules・まとめて', 'import * as s from "@/a.module.css"; const A=()=> <div className={s.card}/>;'],
  ['条件と論理', M+'const A=({on})=> <div className={on ? styles.a : on && styles.b}/>;'],
  ['配列をつなぐ', M+'const A=({on,className})=> <div className={[styles.a, on && styles.b, on ? styles.c : null, className].filter(Boolean).join(" ")}/>;'],
  ['テンプレートと入れ子', M+'const A=({on})=> <div className={`${styles.a}${on ? ` ${styles.b}` : ""}`}/>;'],
  ['定数・同じ名前が2つの部品にある', M+'const A=()=> {const c=styles.a; return <div className={c}/>;}; const B=()=> {const c=styles.b; return <div className={c}/>;};'],
  ['対応の表', M+'const T={a:styles.a,b:styles.b} as const; const A=({k})=> <div className={T[k]}/>;'],
  ['clsx', M+'import clsx from "clsx"; const A=({on,className})=> <div className={clsx(styles.a,{[styles.b]:on,"p-xs":on},[on && styles.c],className)}/>;'],
  ['受けた props', 'function A(props){return <div {...props}/>;}'],
  ['中の値のメソッドを呼んだ props', 'function A(props){const t=props.title.trim(); return <div {...props} title={t}/>;}'],
  ['受けた残り', 'const A=({a,...rest})=> <div {...rest}/>;'],
  ['分けて受けた残り', 'function A(props){const {a,className,...rest}=props; return <div {...rest} className={className}/>;}'],
  ['memo・forwardRef', 'const A=memo(forwardRef(({className,...rest},ref)=> <div {...rest} className={className} style={rest.style}/>));'],
  ['受けた style', 'const A=({style})=> <div style={style}/>;'],
  ['見た目でない名前だけ書き換えた写し', 'const A=({on,...rest})=> {const c={...rest}; delete (c as any)["aria-pressed"]; if(on) (c as any)["aria-current"]="page"; return <a {...c}/>;};'],
  ['読むだけの別名', 'function A(props){const q=props; const {style,...rest}=q; return <div {...rest} style={style} data-n={style ? 1 : 0}/>;}'],
  ['読むだけの style の中', 'const A=({style,...rest})=> <div {...rest} style={style} data-w={style?.width}/>;'],
  ['clsx の && の左（値にならない）', M+'import clsx from "clsx"; const A=()=> <div className={clsx("p-[16px]" && styles.a)}/>;'],
  ['ファイルの部品を、値なしで作る', 'const A=(p)=> <div {...p}/>; const B=()=> React.createElement(A,{id:"a"}); A.defaultProps={id:"b"};'],
  ['中身の分かる spread', M+'const A=({className,...rest})=> {const common={...rest,className,id:"a","data-x":1}; return <div {...common}/>;};'],
];
const still = [                                   // [名前, 中身, 直値の数]
  ['props ではない spread', 'const A=()=> <div {...getProps()}/>;', 0],
  ['部品ではない関数の引数', 'const a=(props)=> <div {...props}/>;', 0],
  ['配列の中の spread', 'const A=({units})=> units.map((u)=> <B {...u}/>);', 0],
  ['受けた props の中の1つ', 'const A=({inputProps})=> <div {...inputProps}/>;', 0],
  ['入れ子で受けた物', 'const A=({input:{className,style}})=> <div className={className} style={style}/>;', 0],
  ['渡す側で検査しない名前', 'const A=({labelClass})=> <div className={labelClass}/>;', 0],
  ['入れ直した className', 'const A=({className})=> {className=f(); return <div className={className}/>;};', 0],
  ['書き換えた props', 'const A=(props)=> {props.style=f(); return <div {...props}/>;};', 0],
  ['消した props・渡した props', 'const A=(props)=> {fix(props); return <div {...props}/>;};', 0],
  // 別の名前・中身・分割代入を通した書き換え（2026-12-23 の監査。形を並べて禁じると、並べた外から通る）
  ['別名の props', 'const A=(props)=> {const q=props; q.style={padding:16}; return <div {...props}/>;};', 0],
  ['別名の残り', 'const A=({a,...rest})=> {const q=rest; q.className="p-[16px]"; return <div {...rest}/>;};', 0],
  ['props.style の別名', 'const A=(props)=> {const s=props.style; s.padding=16; return <div {...props}/>;};', 0],
  ['分けて受けた style', 'const A=(props)=> {const {style}=props; style.padding=16; return <div {...props}/>;};', 0],
  ['props.style に足す', 'const A=(props)=> {Object.assign(props.style,{padding:16}); return <div {...props}/>;};', 0],
  ['分割代入', 'const A=(props)=> {({a:props.style}={a:{padding:16}}); return <div {...props}/>;};', 0],
  ['計算した名前に入れる', 'const A=(props)=> {for(const k of ["style"]) props[k]={padding:16}; return <div {...props}/>;};', 0],
  ['繰り返しの変数に入れる', 'const A=(props)=> {for(props.style of [{padding:16}]); return <div {...props}/>;};', 0],
  ['別名の、計算した名前に入れる', 'const A=(props)=> {const q=props; for(const k of ["style"]) q[k]={padding:16}; return <div {...props}/>;};', 0],
  ['別名の className を繰り返しの変数に', 'const A=(props)=> {const q=props; for(q.className of ["p-[16px]"]); return <div {...props}/>;};', 0],
  ['内側の関数から', 'const A=(props)=> {const f=()=>{props.style={padding:16};}; f(); return <div {...props}/>;};', 0],
  ['オブジェクトに入れて', 'const A=(props)=> {const o={p:props}; o.p.style={padding:16}; return <div {...props}/>;};', 0],
  ['写しの style の中', 'const A=(props)=> {const c={...props}; c.style.padding=16; return <div {...props}/>;};', 0],
  ['arguments から', 'function A(props){arguments[0].style={padding:16}; return <div {...props}/>;}', 0],
  ['型を書き添えて', 'const A=(props)=> {(props as any).style={padding:16}; return <div {...props}/>;};', 0],
  ['定数に型を書き添えて', 'const c={id:"a"}; (c as any).className="p-[16px]"; const A=()=> <div {...c}/>;', 0],
  ['定数の style の中', 'const c={style:{padding:"var(--a)"}}; Object.assign(c.style,{padding:16}); const A=()=> <div {...c}/>;', 0],
  ['対応の表に分割代入', 'const T={a:"x"}; [T.a]=["p-[16px]"]; const A=({k})=> <div className={T[k]}/>;', 0],
  ['配列に足す', 'const T=["x"]; const U=T; U.push("p-[16px]"); const A=()=> <div className={T.join(" ")}/>;', 0],
  // 受けた側を通す分、JSX の属性でない渡し方は渡す側で見る
  ['配列から部品を作る', 'const A=({className})=> <i className={className}/>; const L=()=> [{className:"p-[16px]"}].map(A);', 0],
  ['中身の分からない props で作る', 'const A=(p)=> <div {...p}/>; const B=({o})=> React.createElement(A,o);', 0],
  ['中の部品の、中身の分からない既定の props', 'import * as M from "./m"; M.A.defaultProps=make();', 0],
  ['中身の分からない既定の props', 'const A=(p)=> <div {...p}/>; A.defaultProps=make();', 0],
  ['bind で渡す', 'const A=(p)=> <div {...p}/>; const B=A.bind(null,{style:{padding:16}});', 0],
  // 部品を、渡す値を読み取れない形で使う（2026-12-23 の監査で通っていた形と、その隣）
  ...[
    ['createElement の別名', 'const h=React.createElement; %h(A,{style:{padding:16}});'],
    ['読み込んだ createElement の別名', 'import {createElement as h} from "react"; %h(A,{style:{padding:16}});'],
    ['React の別名', 'import * as R from "react"; %R.createElement(A,{style:{padding:16}});'],
    ['jsx 関数', 'import {jsx} from "react/jsx-runtime"; %jsx(A,{style:{padding:16}});'],
    ['部品の別名を呼ぶ', '%const B=A; B({style:{padding:16}});'],
    ['部品の小文字の別名を呼ぶ', '%const b=A; b({style:{padding:16}});'],
    ['別名の別名を呼ぶ', '%const B=A; const C=B; C({style:{padding:16}});'],
    ['条件で選んだ部品を呼ぶ', '%(x?A:B)({style:{padding:16}});'],
    ['オブジェクトに入れて呼ぶ', '%const o={A}; o.A({style:{padding:16}});'],
    ['名前を付けて入れて呼ぶ', '%const o={x:A}; o.x({style:{padding:16}});'],
    ['配列に入れて呼ぶ', '%[A][0]({style:{padding:16}});'],
    ['このファイルの関数に渡す', '%function make(C){C({style:{padding:16}});} make(A);'],
    ['このファイルの式の関数に渡す', '%const make=(C)=>C({style:{padding:16}}); make(A);'],
    ['外の関数に、props と一緒に渡す', 'import {h} from "x"; %h(A,{style:{padding:16}});'],
    ['外の関数に、変数の props と一緒に渡す', 'import {h} from "x"; %h(A,q);'],
    ['付けた部品を呼ぶ', '%const C=(p)=> <i/>; C.Item=A; C.Item({style:{padding:16}});'],
    ['付けた部品の別名を呼ぶ', '%const C=(p)=> <i/>; C.Item=A; const {Item}=C; Item({style:{padding:16}});'],
    ['表から計算した名前で取り出して呼ぶ', '%const o={A}; const B=o[k]; B({style:{padding:16}});'],
    ['表の表から呼ぶ', '%const o={x:{A}}; o.x.A({style:{padding:16}});'],
    ['Object.assign で付けて呼ぶ', '%const L=Object.assign(()=> <i/>,{A}); L.A({style:{padding:16}});'],
    ['Object.assign で付けた先を呼ぶ', '%function L(){return <i/>;} Object.assign(L,{A}); L.A({style:{padding:16}});'],
    ['配列の表を map で呼ぶ', '%const l=[{C:A}]; l.map(i=>i.C({style:{padding:16}}));'],
    ['配列の表を map で分けて呼ぶ', '%const l=[{C:A}]; l.map(({C})=>C({style:{padding:16}}));'],
    ['表をほかの関数に渡す', '%const o={A}; f(o);'],
    ['表を写す', '%const o={A}; const q={...o}; q.A({style:{padding:16}});'],
    ['props と一緒の表', '%export const t=[{component:A,props:{style:{padding:16}}}];'],
    ['このファイルの部品に渡す', '%function Box({as}){return as({style:{padding:16}});} const X=()=> <Box as={A}/>;'],
    ['style の付いた CSS を包む', 'import styled from "styled-components"; %const B=styled(A)`padding:16px`;'],
    ['reduce の中で呼ぶ', '%[{style:{padding:16}}].reduce((_,x)=>A(x),0);'],
    ['spread の defaultProps', '%Object.assign(A,{...{defaultProps:{style:{padding:16}}}});'],
    ['defineProperty', '%Object.defineProperty(A,"defaultProps",{value:{style:{padding:16}}});'],
    ['defaultProps を取り出して書き換え', '%const d=A.defaultProps; d.style={padding:16};'],
    ['計算した名前の静的な値', '%A[k]={style:{padding:16}};'],
    ['包んだ部品の別名を呼ぶ', '%const M=React.memo(A); M.type({style:{padding:16}}); f(M);'],
    ['あとから入れ直せる名前', '%let B=A; B({style:{padding:16}});'],
  ].flatMap(([k, s]) => [[`${k}（式の部品）`, s.replace('%', 'const A=(p)=> <div {...p}/>; '), 0],
    [`${k}（関数の部品）`, s.replace('%', 'function A({className}){return <div className={className}/>;} '), 0]]),
  ['包んだ関数を、このファイルの関数に渡す', 'const make=(C)=>C({style:{padding:16}}); const A=make(React.memo(function A(p){return <div {...p}/>;}));', 0],
  ['style を別の名前で写して書き換え', 'const A=(props)=> {const q={s:props.style}; q.s.padding=16; return <div {...props}/>;};', 0],
  ['style を別の名前で写して書き換え・省略形', 'const A=(props)=> {const {style:s}=props; const q={s}; q.s.padding=16; return <div {...props}/>;};', 0],
  ['書き換えた spread', 'const c={id:"a"}; c.className="p-[16px]"; const A=()=> <div {...c}/>;', 0],
  ['計算した名前の spread', 'const A=({k})=> <div {...{[k]:"p-[16px]"}}/>;', 0],
  ['同じ名前の引数', M+'const A=({styles})=> <div className={styles.x}/>;', 0],
  ['CSS Modules ではない読み込み', 'import styles from "./styles"; const A=()=> <div className={styles.x}/>;', 0],
  ['let', M+'const A=()=> {let c=styles.a; return <div className={c}/>;};', 0],
  ['内側の var', M+'const A=()=> {{var styles={x:"p-[16px]"};} return <div className={styles.x}/>;};', 0],
  ['途中で切れた任意値', 'const A=()=> <div className={`p-[${16}px]`}/>;', 0],
  ['途中で切れた任意値・足し算', 'const n=16; const A=()=> <div className={"p-[" + n + "px]"}/>;', 0],
  ['空白でない区切り', M+'const A=()=> <div className={["p-[16","px]"].join("")}/>;', 0],
  ['知らない関数', M+'const A=()=> <div className={cx(styles.a)}/>;', 0],
];
const raw = [                                     // 読めるようになった形の中の直値
  ['CSS Modules と並ぶ任意値', M+'const A=()=> <div className={`${styles.a} p-[16px]`}/>;', 1],
  ['CSS Modules と style', M+'const A=()=> <div className={styles.a} style={{padding:16}}/>;', 1],
  ['条件の両側', M+'const A=({on})=> <div className={on ? "p-[16px]" : "m-[8px]"}/>;', 2],
  ['配列の中', M+'const A=()=> <div className={[styles.a,"p-[16px]"].join(" ")}/>;', 1],
  ['clsx の名前と値', M+'import clsx from "clsx"; const A=({on})=> <div className={clsx({"p-[16px]":on},"m-[8px]")}/>;', 2],
  ['対応の表の中', M+'const T={a:styles.a,b:"p-[16px]"}; const A=({k})=> <div className={T[k]}/>;', 1],
  ['spread の中', 'const A=({...rest})=> {const c={...rest,className:"p-[16px]",style:{padding:16}}; return <div {...c}/>;};', 2],
  ['その場の spread', 'const A=({on})=> <div {...(on ? {style:{color:"#fff"}} : {})}/>;', 1],
  ['受けた className の既定の値', 'const A=({className="p-[16px]",style={padding:8}})=> <div className={className} style={style}/>;', 2],
  ['createElement', 'const A=(p)=> <div {...p}/>; const B=()=> React.createElement(A,{style:{padding:16},className:"p-[8px]"});', 2],
  ['cloneElement', 'const A=({children})=> React.cloneElement(children,{style:{padding:16}});', 1],
  ['部品を関数で呼ぶ', 'const A=(p)=> <div {...p}/>; const B=()=> A({style:{padding:16}});', 1],
  ['既定の props', 'const A=(p)=> <div {...p}/>; A.defaultProps={style:{padding:16}};', 1],
  ['中の部品の既定の props', 'import * as M from "./m"; M.A.defaultProps={style:{padding:16}};', 1],
  ['中の部品の既定の props を1つずつ', 'import * as M from "./m"; M.A.defaultProps.className="p-[16px]";', 1],
  ['書き出した部品を呼ぶ', 'const B=(p)=> <div {...p}/>; exports.B=B; exports.B({style:{padding:16}});', 1],
  ['module.exports の部品を呼ぶ', 'module.exports.B({style:{padding:16}});', 1],
  ['引用符の既定の props', 'const A=(p)=> <div {...p}/>; Object.assign(A,{"defaultProps":{style:{padding:16}}});', 1],
  ['既定の props を1つずつ', 'const A=(p)=> <div {...p}/>; A.defaultProps.className="p-[16px]";', 1],
  ['部品に渡す属性', 'const A=()=> <B className="p-[16px]" style={{padding:16}}/>;', 2],
];
for (const suffix of ['tsx','jsx']) {
  const run=src=>analyze(suffix==='jsx' ? src.replace(/ as (?:const|any)/g,'') : src,`a.${suffix}`);
  for (const [name,src] of readable) test(`${suffix}: 読める・${name}`,()=> {
    const r=run(src); assert.deepEqual(r.unknown,[]); assert.equal(r.violations.length,0); assert.ok(r.parsed>0);
  });
  for (const [name,src,hits] of still) test(`${suffix}: 未解析に残る・${name}`,()=> {
    const r=run(src); assert.ok(r.unparsed>0,JSON.stringify(r)); assert.equal(r.violations.length,hits);
  });
  for (const [name,src,hits] of raw) test(`${suffix}: 直値を出す・${name}`,()=> {
    const r=run(src); assert.equal(r.violations.length,hits,JSON.stringify(r)); assert.deepEqual(r.unknown,[]);
  });
}
test('使った CSS Modules のファイルを返す（検査の対象に入っているかは、呼ぶ側が見る）',()=> {
  const r=analyze(M+'const A=()=> <div className={styles.a}><b className={styles.b}/></div>;');
  assert.deepEqual(r.cssModules,[{from:'./a.module.css',line:2}]);
});
