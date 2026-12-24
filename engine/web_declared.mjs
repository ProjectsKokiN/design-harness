// 例外の宣言の、共通の形と照合（#236・#246）。単体では動かない。Figma の側の道具は tools/_declared.py が同じ決まりで見る
//
//   {"measured": {…}, "why": "理由", "decision": {"id": "137", "says": "決定の文の一部（原文）"}}
//   {"measured": {…}, "why": "理由", "undecided": "本人に差し戻し中（2026-12-20 に聞いた）"}
//
// - measured: 宣言した数値。実測とずれたら、使う側の道具が落とす。**数字を理由の文だけに書かない**（実測とずれても誰も気づかない）
// - decision: 決定の記録（config の decisions）の、番号か見出しと、そこに書いてある文の一部。無い番号・無い文・取り消された決定なら落とす
// - undecided: まだ決まっていないとき。通すが、毎回「本人の判断待ち」として出す
//
// **限界**: 引用した文が、その例外を本当に認めているかは、機械では分からない（監査が読む）。
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';

export const filled = v => typeof v === 'string' && v.trim() !== '';
export const isMap = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const flat = s => s.replace(/[\s*`]+/g, '');
// 決定の番号。「決定137」「log:137」。全角の数字・No. も同じ物と見る
const REF = '(?:決定\\s*(?:No\\.?\\s*|#)?|log:\\s*)', CITES = new RegExp(`${REF}(\\d+)`, 'gi');
// 並べた番号。「決定137 と決定138」「決定137・138」
const REFS = `(${REF}\\d+(?:\\s*(?:と|や|、|,|・|および|及び)\\s*(?:${REF})?\\d+(?!\\d*[-.年月]))*)`;
const cited = s => [...s.normalize('NFKC').matchAll(CITES)].map(m => m[1]);
const NOT = '(?!さな|しな|しませ|されな|されて(?:いな|いませ)|していな|(?:に|と)(?:は?しな|は?しませ)|では?(?:な|あ)|し?(?:は|を|も)\\s*(?:しな|しませ|見送|やめ))', GONE = '(?:取り?消し?|廃止|撤回|無効|破棄)';
// 取り消し。supersedes の行のほか、その決定の「状態: 取り消し」と、ほかの決定の「決定137 を取り消す」「取り消し: 決定137」も読む。**読めない書き方は tools/_declared.py の冒頭**
const DROPPED = new RegExp(`状態\\**\\s*[:：]\\s*\\**\\s*${GONE}${NOT}`), DROPS = [new RegExp(`${REFS}\\s*(?:は|を|の)[、\\s]*${GONE}${NOT}`, 'gi'), new RegExp(`${GONE}\\**\\s*:\\s*\\**\\s*${REFS}`, 'gi')];
const LISTED = new RegExp(`^\\s*(?:${REFS}|(\\d+(?:\\s*[、,・]\\s*\\d+)+|\\d+(?=\\s*\\((?![^)]*(?:だけ|部分)))))`, 'i');
const dropped = s => DROPS.flatMap(rx => [...s.normalize('NFKC').matchAll(rx)].flatMap(m => m[1].match(/\d+/g)));
// supersedes の後ろが指す物。見出しそのものなら、その見出しだけ。番号の並びなら、全部の番号
const targets = (s, known) => { const m = known.has(s) ? null : LISTED.exec(s.normalize('NFKC')); return m ? (m[1] ?? m[2]).match(/\d+/g) : [s]; };
// 一部だけの置き換え（書き方は tools/decisions_check.py）。置き換えられた文は、もう引用できない
const PART = /supersedes-part[:：]\s*(.+?)\s*[/／]\s*「(.+)」\s*(?:\*\*)?\s*$/gim;
// 引用してよい文。取り消しの行（前の決定の写し）と、一部だけ置き換えられた文を抜く
const living = e => e.gone.reduce((b, q) => b.replaceAll(q, '\0'), flat(e.body.replace(/^.*supersedes(?:-part)?[:：].*$/gim, '\0')));
const DATES = /\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?/g;

// 決定の記録を、1件ずつに分ける。見出し（## …）か、行の頭の番号（137. …）で始まる
export function entriesOf(text) {
  const out = [];
  let fence = false, open = false, titled = false;
  for (const line of text.split(/\r?\n/)) {
    if (/^\s*(```|~~~)/.test(line)) fence = !fence;
    const head = fence ? null : /^##\s+(?!#)(.+?)\s*$/.exec(line), num = fence ? null : /^(\d+)[.)]\s+(\d{4}-\d{2}-\d{2})?/.exec(line);
    if (!fence && /^#\s/.test(line)) { open = titled = false; continue; }          // 別の章。前の決定の文に入れない
    // 見出しの中の「決定137」も番号と見る。「決定137 の取り消し」という見出しは、決定137 そのものではない
    // 見出しの中の番号つきの箇条書きは、その決定の文。**日付で始まる番号だけ**を別の決定と読む
    if (head) { out.push({name: head[1], ids: [head[1], ...cited(head[1]).filter(n => !dropped(head[1]).includes(n)).flatMap(n => [n, `log:${n}`])], body: ''}); open = titled = true; }
    else if (num && (!titled || num[2])) { out.push({name: num[1], ids: [num[1], `log:${num[1]}`], body: ''}); open = true; }
    if (open) out.at(-1).body += line + '\n';
  }
  const known = new Set(out.flatMap(e => e.ids));
  const dead = new Set(out.flatMap(e => [...e.body.matchAll(/supersedes[:：]\s*(.+?)\s*(?:\*\*)?\s*$/gim)].flatMap(m => targets(m[1].replace(/^\*+|\*+$/g, '').trim(), known))));
  for (const e of out) for (const n of dropped(e.body)) if (!e.ids.includes(n)) dead.add(n);
  const parts = out.flatMap(e => [...e.body.matchAll(PART)].map(m => [m[1].replace(/^\*+|\*+$/g, '').trim(), flat(m[2])]));
  return out.map(e => ({...e, gone: parts.filter(([t]) => e.ids.includes(t)).map(([, q]) => q), dead: e.ids.some(i => dead.has(i)) || DROPPED.test(e.body)}));
}

export async function loadDecisions(files, base) {
  if (files === undefined) return null;
  if (!Array.isArray(files) || !files.length || !files.every(filled)) throw new Error('decisions には、決定の記録のファイルを配列で書きます');
  const out = [];
  for (const f of files) {
    let text;
    try { text = await readFile(resolve(base, f), 'utf8'); } catch (e) { throw new Error(`決定の記録を読めません: ${f}（${e.code}）`); }
    out.push(...entriesOf(text));
  }
  if (!out.length) throw new Error(`決定の記録から、決定を1件も読めません: ${files.join('・')}`);
  return out;
}

// 書き方の誤り。あれば文を返す（使う側は、確かめられなかった（2）で止める）
export function shapeError(d, {needsDecision = true} = {}) {
  if (!filled(d.why)) return '理由（why）がありません';
  if (d.decision !== undefined && (!isMap(d.decision) || !filled(d.decision.id) || !filled(d.decision.says) || flat(d.decision.says.replace(DATES, '')).length < 6))
    return 'decision には、id（決定の番号か見出し）と says（その決定に書いてある文の一部・日付を除いて6文字以上）が要ります';
  if (d.undecided !== undefined && !filled(d.undecided)) return 'undecided には、誰の何を待っているかを書きます';
  if (d.decision !== undefined && d.undecided !== undefined) return 'decision と undecided は、どちらか1つだけを書きます';
  if (needsDecision && d.decision === undefined && d.undecided === undefined) return '決定の引用（decision）か、決まっていないこと（undecided）を書いてください';
  const loose = cited(d.why).filter(n => ![...(d.decision?.id ?? '').matchAll(/\d+/g)].some(m => m[0] === n));
  if (loose.length) return `理由の文に決定${loose[0]} とありますが、decision に書かれていません（文だけの引用は確かめられません）`;
  return null;
}

// 引用先の誤り。あれば文を返す（使う側は、違反（1）にする）
export function citationError(d, decisions) {
  if (!d.decision) return null;
  if (!decisions) return '決定を引用していますが、設定に decisions（決定の記録のファイル）がありません';
  const hit = decisions.filter(e => e.ids.includes(d.decision.id));
  if (!hit.length) return `引用した決定「${d.decision.id}」が、決定の記録にありません`;
  const says = hit.filter(e => flat(e.body).includes(flat(d.decision.says)));
  if (!says.length) return `決定「${d.decision.id}」に、引用した文「${d.decision.says}」がありません`;
  if (says.every(e => e.dead)) return `決定「${d.decision.id}」は、取り消されています`;
  if (!says.some(e => !e.dead && living(e).includes(flat(d.decision.says)))) return `引用した文「${d.decision.says}」は、別の決定で置き換えられています（決定「${d.decision.id}」）`;
  return null;
}

// 本人の判断待ちの数を、結果の一番上に1行で出す（画面が多いと、注記の中に埋もれるため）
export const waiting = list => { const l = list.filter(d => d.undecided); return l.length ? [`**本人の判断待ちの宣言が ${l.length} 件あります**: ${[...new Set(l.map(d => d.undecided))].join('、')}`] : []; };

// 結果に毎回出す1行
export const sayWhy = d => `${d.why}${d.decision ? `（決定 ${d.decision.id}「${d.decision.says}」）` : d.undecided ? `（**本人の判断待ち**: ${d.undecided}）` : ''}`;
