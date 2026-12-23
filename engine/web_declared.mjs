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
const CITES = /決定\s*(\d+)/g;

// 決定の記録を、1件ずつに分ける。見出し（## …）か、行の頭の番号（137. …）で始まる
export function entriesOf(text) {
  const out = [];
  let fence = false;
  for (const line of text.split(/\r?\n/)) {
    if (/^\s*(```|~~~)/.test(line)) fence = !fence;
    const head = fence ? null : /^##\s+(?!#)(.+?)\s*$/.exec(line), num = fence ? null : /^(\d+)[.)]\s+/.exec(line);
    // 見出しの中の「決定137」も番号と見る
    if (head) out.push({name: head[1], ids: [head[1], ...[...head[1].matchAll(CITES)].map(m => m[1])], body: ''});
    else if (num) out.push({name: num[1], ids: [num[1]], body: ''});
    if (out.length) out.at(-1).body += line + '\n';
  }
  const dead = new Set(out.flatMap(e => [...e.body.matchAll(/supersedes:\s*(.+?)\s*(?:\*\*)?\s*$/gim)].map(m => m[1].replace(/^\*+|\*+$/g, '').trim())));
  return out.map(e => ({...e, dead: e.ids.some(i => dead.has(i))}));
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
  if (d.decision !== undefined && (!isMap(d.decision) || !filled(d.decision.id) || !filled(d.decision.says) || flat(d.decision.says).length < 6))
    return 'decision には、id（決定の番号か見出し）と says（その決定に書いてある文の一部・6文字以上）が要ります';
  if (d.undecided !== undefined && !filled(d.undecided)) return 'undecided には、誰の何を待っているかを書きます';
  if (d.decision !== undefined && d.undecided !== undefined) return 'decision と undecided は、どちらか1つだけを書きます';
  if (needsDecision && d.decision === undefined && d.undecided === undefined) return '決定の引用（decision）か、決まっていないこと（undecided）を書いてください';
  const loose = [...d.why.matchAll(CITES)].map(m => m[1]).filter(n => ![...(d.decision?.id ?? '').matchAll(/\d+/g)].some(m => m[0] === n));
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
  return null;
}

// 結果に毎回出す1行
export const sayWhy = d => `${d.why}${d.decision ? `（決定 ${d.decision.id}「${d.decision.says}」）` : d.undecided ? `（**本人の判断待ち**: ${d.undecided}）` : ''}`;
