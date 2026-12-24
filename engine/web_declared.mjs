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
const cited = s => [...s.normalize('NFKC').matchAll(CITES)].map(m => m[1]), nums = s => s.match(/\d+/g) ?? [];
// 取り消し。**読む書き方は5つだけで、文がそこで終わる形に限る**（一覧と理由は tools/_declared.py の冒頭。2つは同じ決まり）
const GONE = '(?:取り?消し?|廃止|撤回|破棄|無効)', NOUN = '(?:取り?消し?|廃止|撤回|破棄)(?:済み?)?';
const VERB = '(?:取り?消(?:す|します|した|しました|された|されました)|(?:廃止|撤回|破棄)(?:する|します|した|しました|された|されました)|(?:取り?消し|廃止|撤回|破棄|無効)(?:と|に)(?:する|します|した|しました))';
const END = '(?=[^\\S\\v]*(?:$|\\())', STOP = '(?=\\s*(?:$|\\(|\\v))';
const DROPS = [`${REFS}\\s*(?:は|を)[、\\s]*(?:${VERB}${STOP}|(?:${NOUN}|無効)(?:です|だ|である)?${END})`, `${REFS}\\s*を[、\\s]*(?:取り?消し|(?:廃止|撤回|破棄)し|(?:無効|廃止)(?:と|に)し)(?:て)?、`,
  `${REFS}\\s*の[、\\s]*${NOUN}${END}`, `^\\s*${NOUN}\\s*:\\s*${REFS}${END}`].map(x => new RegExp(x, 'gi'));
const STATE = new RegExp(`^\\s*状態\\s*:\\s*${NOUN}${END}`), DOUBT = /未決|却下|検討|案(?!件|内)|かどうか|場合|なら|もし|仮に/;
const MAYBE = new RegExp(`${GONE}(?!し?(?:さな|さず|しな|しませ|せず|されな|されて(?:いな|いませ)|していな|(?:に|と)(?:は?しな|は?しませ)|では?(?:な|あ)|(?:は|を|も)\\s*(?:しな|しませ|見送|やめ)))|をやめ|置き換え`);
const ABOUT = new RegExp(`${REFS}\\s*(?:は|を|の)[、\\s]*${GONE}`, 'gi');
const ONLY = new RegExp(`^(?:${REFS}|(\\d+(?:\\s*[、,・]\\s*\\d+)*))$`, 'i'), ONE = new RegExp(`^(?:${REF}(\\d+)(?!\\d)|(\\d+)\\s*(?=\\())([^]+)$`, 'i');
const SUPERSEDES = /supersedes(?:\*\*)?\s*[:：]\s*(.+?)\s*(?:\*\*)?\s*$/gim;
// 見出しが**話題にしている**番号（「決定137 の取り消し」は、決定137 そのものではない）
const about = s => [...s.normalize('NFKC').matchAll(ABOUT)].flatMap(m => nums(m[1]));
// 1文ずつ。折り返した行は \v でつなぐ。箇条書き・見出し・表・空行で切る。supersedes の行は別に読むので抜く
function sentences(body) {
  const units = [''];
  for (const line of body.replace(/[*`]+/g, '').normalize('NFKC').split(/\r?\n/)) {
    const t = line.trim(), mark = /^(?:[-+・>|]|#+\s|\d+[.)]\s)[-+・>|#\s]*(?:\s*\d{4}-\d{2}-\d{2}\s)?/.exec(t)?.[0] ?? '';
    if (!t || /^supersedes/i.test(t.slice(mark.length))) units.push('');
    else if (mark) units.push(t.slice(mark.length).replace(/^\d{4}-\d{2}-\d{2}\s/, ''));
    else units[units.length - 1] += (units.at(-1) ? '\v' : '') + t;
  }
  return units.flatMap(u => u.split('。')).filter(x => x.trim());
}
function drops(body) {
  const gone = [], unread = [];
  let state = false;
  for (const s of sentences(body)) {
    if (STATE.test(s)) { state = true; continue; }
    const hit = DOUBT.test(s) ? [] : DROPS.flatMap(rx => [...s.matchAll(rx)].flatMap(m => nums(m[1])));
    gone.push(...hit);
    if (!hit.length && MAYBE.test(s)) unread.push(...[...new Set(cited(s))].map(n => [n, s.replaceAll('\v', '')]));
  }
  return {gone, unread, state};
}
const DATES = /\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?/g;
const bare = s => s.normalize('NFKC').replace(DATES, '').replace(/[\s*`「」()（）:：、。・]+/g, '');
const titleOf = (name, n) => bare(name.normalize('NFKC').replace(new RegExp(`^\\s*${n}[.)]\\s|${REF}${n}(?!\\d)`, 'gi'), ''));
// supersedes の後ろが指す番号か見出し。**読めなければ null**。番号の後ろに字があれば、その決定の見出し（か、4文字以上の書き出し）と合うときだけ読む
function targets(raw, known, titles) {
  const s = raw.trim().replace(/^\*+|\*+$/g, '').trim();
  if (known.has(s)) return [s];
  const t = s.normalize('NFKC').replace(/。+$/, '').trim(), all = ONLY.exec(t), out = [];
  if (all) return nums(all[1] ?? all[2]);
  for (const piece of t.split(new RegExp(`\\s*[、,]\\s*(?=${REF}\\d)`, 'i'))) {
    const only = ONLY.exec(piece), m = only ?? ONE.exec(piece);
    if (!m) return null;
    if (only) { out.push(...nums(m[1] ?? m[2])); continue; }
    const n = m[1] ?? m[2], rest = bare(m[3]);
    if (rest && !titles(n).some(x => x === rest || ([...rest].length >= 4 && x.startsWith(rest)))) return null;
    out.push(n);
  }
  return out;
}
// 一部だけの置き換え（書き方は tools/decisions_check.py）。置き換えられた文は、もう引用できない
const PART = /supersedes-part(?:\*\*)?\s*[:：]\s*(.+?)\s*[/／]\s*「(.+)」\s*(?:\*\*)?\s*$/gim;
// 引用してよい文。取り消しの行（前の決定の写し）と、一部だけ置き換えられた文を抜く
const living = e => e.gone.reduce((b, q) => b.replaceAll(q, '\0'), flat(e.body.replace(/^.*supersedes(?:-part)?(?:\*\*)?\s*[:：].*$/gim, '\0')));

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
    if (head) { out.push({name: head[1], ids: [head[1], ...cited(head[1]).filter(n => !about(head[1]).includes(n)).flatMap(n => [n, `log:${n}`])], body: ''}); open = titled = true; }
    else if (num && (!titled || num[2])) { out.push({name: num[1], ids: [num[1], `log:${num[1]}`], body: ''}); open = true; }
    if (open) out.at(-1).body += line + '\n';
  }
  const known = new Set(out.flatMap(e => e.ids)), dead = new Set(), unread = [];
  const titles = n => out.filter(e => e.ids.includes(n)).map(e => titleOf(e.ids[0] === n ? e.body : e.ids[0], n));
  for (const e of out) {
    for (const m of e.body.matchAll(SUPERSEDES)) {
      const hit = targets(m[1], known, titles);
      if (hit) hit.forEach(i => dead.add(i)); else unread.push(...[...new Set(nums(m[1].replace(DATES, '')))].map(n => [n, `supersedes: ${m[1]}`]));
    }
    const d = drops(e.body);
    e.state = d.state;
    for (const n of d.gone) if (!e.ids.includes(n)) dead.add(n);
    unread.push(...d.unread.filter(([n]) => !e.ids.includes(n)));
  }
  const parts = out.flatMap(e => [...e.body.matchAll(PART)].map(m => [m[1].replace(/^\*+|\*+$/g, '').trim(), flat(m[2])]));
  return out.map(({state, ...e}) => ({...e, gone: parts.filter(([t]) => e.ids.includes(t)).map(([, q]) => q), dead: state || e.ids.some(i => dead.has(i)), unread: unread.filter(([n]) => e.ids.includes(n)).map(([, t]) => t)}));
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

// 引用した決定について、取り消しかもしれないのに読めなかった文。結果に毎回出す
export const unread = (list, decisions) => [...new Set(list.filter(d => filled(d.decision?.id)).map(d => d.decision.id))].flatMap(i => [...new Set((decisions ?? []).filter(e => e.ids.includes(i) && !e.dead).flatMap(e => e.unread))]
  .map(t => `**決定「${i}」を取り消したのか、読めない行があります**: 「${[...t.trim()].slice(0, 80).join('')}」（人が読んで、取り消しなら supersedes: で書き直してください）`));

// 結果に毎回出す1行
export const sayWhy = d => `${d.why}${d.decision ? `（決定 ${d.decision.id}「${d.decision.says}」）` : d.undecided ? `（**本人の判断待ち**: ${d.undecided}）` : ''}`;
