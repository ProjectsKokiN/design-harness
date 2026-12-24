"""例外の宣言の、共通の形と照合（#236・#246）。`figma_raw_values.py` と `figma_audit.py` が使う。

Web の画面の側は `engine/web_declared.mjs` が同じ決まりで見る（`attack/web_declared_test.mjs` が2つを同じ見本で比べる）。

    {"measured": …, "why": "理由", "decision": {"id": "137", "says": "決定の文の一部（原文）"}}
    {"measured": …, "why": "理由", "undecided": "本人に差し戻し中"}

- `decision` は、決定の記録に**その番号（か見出し）があり、引用した文がそこにある**ことまで確かめる。取り消された決定も落とす
- `undecided` は通すが、毎回「本人の判断待ち」として出す
- **限界**: 引用した文が、その例外を本当に認めているかは分からない（監査が読む）
- **取り消しと読む書き方**: `supersedes: 見出し`・`supersedes: 決定137、決定138`・`決定137 を（は・の）取り消し・取り消す・廃止・撤回・無効・破棄`
  ・`取り消し: 決定137`・その決定の `状態: 取り消し`。番号は「と」「、」「・」で並べてよい
- **読めない書き方**（引用しても落ちません）: `137 を取り消す`（「決定」が無い）・`決定137 をやめる`・`決定137 を置き換える`・`決定137〜140 を取り消す`（あいだの番号）。
  `supersedes:` で書き直してください。`supersedes: 114（…の部分だけ）` と `supersedes: [log:297,298]` も、丸ごとの取り消しとは読みません（一部だけなら `supersedes-part:`）。逆に「決定137 は、廃止した帯の代わりに置く」は、取り消しと読みます（止まる側の間違い）
"""
import re
import unicodedata
from pathlib import Path

REF = r"(?:決定\s*(?:No\.?\s*|#)?|log:\s*)"
CITES = re.compile(REF + r"([0-9]+)", re.I)
#: 並べた番号。「決定137 と決定138」「決定137・138」
REFS = rf"({REF}[0-9]+(?:\s*(?:と|や|、|,|・|および|及び)\s*(?:{REF})?[0-9]+(?![0-9]*[-.年月]))*)"
NOT = r"(?!さな|しな|しませ|されな|されて(?:いな|いませ)|していな|(?:に|と)(?:は?しな|は?しませ)|では?(?:な|あ)|し?(?:は|を|も)\s*(?:しな|しませ|見送|やめ))"
GONE = r"(?:取り?消し?|廃止|撤回|無効|破棄)"
DROPPED = re.compile(r"状態\**\s*[:：]\s*\**\s*" + GONE + NOT)
DROPS = (re.compile(REFS + r"\s*(?:は|を|の)[、\s]*" + GONE + NOT, re.I), re.compile(GONE + r"\**\s*:\s*\**\s*" + REFS, re.I))
LISTED = re.compile(rf"\s*(?:{REFS}|([0-9]+(?:\s*[、,・]\s*[0-9]+)+|[0-9]+(?=\s*\((?![^)]*(?:だけ|部分)))))", re.I)
DATES = re.compile(r"[0-9]{4}[-/.年][0-9]{1,2}[-/.月][0-9]{1,2}日?")
HEAD = re.compile(r"^##\s+(?!#)(.+?)\s*$")
NUM = re.compile(r"^([0-9]+)[.)]\s+([0-9]{4}-[0-9]{2}-[0-9]{2})?")
#: 一部だけの置き換え（書き方は decisions_check.py）。置き換えられた文は、もう引用できない
PART = re.compile(r"supersedes-part[:：]\s*(.+?)\s*[/／]\s*「(.+)」\s*(?:\*\*)?\s*$", re.M | re.I)
SUPERSEDES = re.compile(r"supersedes[:：]\s*(.+?)\s*(?:\*\*)?\s*$", re.M | re.I)


class CannotTell(Exception):
    """確かめられない（終了コード 2）。"""


def filled(v):
    return isinstance(v, str) and bool(v.strip())


def flat(s):
    return re.sub(r"[\s*`]+", "", s)


def cited(s):
    return CITES.findall(unicodedata.normalize("NFKC", s))


def dropped(s):
    """文の中で取り消された決定の番号。"""
    return [n for rx in DROPS for refs in rx.findall(unicodedata.normalize("NFKC", s)) for n in re.findall("[0-9]+", refs)]


def targets(s, known):
    """`supersedes:` の後ろが指す物。**見出しそのものなら、その見出しだけ**。番号の並びなら、全部の番号。"""
    if s in known:
        return [s]
    m = LISTED.match(unicodedata.normalize("NFKC", s))
    return re.findall("[0-9]+", m[1] or m[2]) if m else [s]


def entries_of(text):
    out, fence, open_, titled = [], False, False, False
    for line in text.splitlines():
        if re.match(r"\s*(```|~~~)", line):
            fence = not fence
        head, num = (None, None) if fence else (HEAD.match(line), NUM.match(line))
        if not fence and re.match(r"#\s", line):            # 別の章。前の決定の文に入れない
            open_ = titled = False
            continue
        # 見出しの中の番号つきの箇条書きは、その決定の文。日付で始まる番号だけを別の決定と読む
        if head:
            # 「決定137 の取り消し」という見出しは、決定137 そのものではない
            gone = dropped(head[1])
            out.append({"ids": [head[1], *(i for n in cited(head[1]) if n not in gone for i in (n, f"log:{n}"))], "body": ""})
            open_ = titled = True
        elif num and (not titled or num[2]):
            out.append({"ids": [num[1], f"log:{num[1]}"], "body": ""})
            open_ = True
        if open_:
            out[-1]["body"] += line + "\n"
    parts = [(t.strip("*").strip(), flat(q)) for e in out for t, q in PART.findall(e["body"])]
    known = {i for e in out for i in e["ids"]}
    dead = {n for e in out for s in SUPERSEDES.findall(e["body"]) for n in targets(s.strip("*").strip(), known)}
    dead |= {n for e in out for n in dropped(e["body"]) if n not in e["ids"]}
    for e in out:
        e["dead"] = any(i in dead for i in e["ids"]) or bool(DROPPED.search(e["body"]))
        e["gone"] = [q for t, q in parts if t in e["ids"]]
    return out


def living(e):
    """引用してよい文。取り消しの行（前の決定の写し）と、一部だけ置き換えられた文を抜く。"""
    body = flat(re.sub(r"^.*supersedes(?:-part)?[:：].*$", "\0", e["body"], flags=re.M | re.I))
    for q in e["gone"]:
        body = body.replace(q, "\0")
    return body


def load_decisions(files, base=Path(".")):
    if files is None:
        return None
    if not isinstance(files, list) or not files or not all(filled(f) for f in files):
        raise CannotTell("decisions には、決定の記録のファイルを配列で書きます")
    out = []
    for f in files:
        try:
            out += entries_of((Path(base) / f).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as e:
            raise CannotTell(f"決定の記録を読めません: {f}（{type(e).__name__}）") from e
    if not out:
        raise CannotTell(f"決定の記録から、決定を1件も読めません: {'・'.join(files)}")
    return out


def shape_error(d, needs_decision=True):
    """書き方の誤り。あれば文を返す（使う側は 2 で止める）。"""
    if not filled(d.get("why")):
        return "理由（why）がありません"
    dec, und = d.get("decision"), d.get("undecided")
    if "decision" in d and not (isinstance(dec, dict) and filled(dec.get("id")) and filled(dec.get("says")) and len(flat(DATES.sub("", dec["says"]))) >= 6):
        return "decision には、id（決定の番号か見出し）と says（その決定に書いてある文の一部・日付を除いて6文字以上）が要ります"
    if "undecided" in d and not filled(und):
        return "undecided には、誰の何を待っているかを書きます"
    if "decision" in d and "undecided" in d:
        return "decision と undecided は、どちらか1つだけを書きます"
    if needs_decision and "decision" not in d and "undecided" not in d:
        return "決定の引用（decision）か、決まっていないこと（undecided）を書いてください"
    named = re.findall(r"[0-9]+", dec["id"]) if dec else []
    loose = [n for n in cited(d["why"]) if n not in named]
    if loose:
        return f"理由の文に決定{loose[0]} とありますが、decision に書かれていません（文だけの引用は確かめられません）"
    return None


def citation_error(d, decisions):
    """引用先の誤り。あれば文を返す（使う側は 1 にする）。"""
    dec = d.get("decision")
    if not dec:
        return None
    if decisions is None:
        return "決定を引用していますが、設定に decisions（決定の記録のファイル）がありません"
    hit = [e for e in decisions if dec["id"] in e["ids"]]
    if not hit:
        return f"引用した決定「{dec['id']}」が、決定の記録にありません"
    says = [e for e in hit if flat(dec["says"]) in flat(e["body"])]
    if not says:
        return f"決定「{dec['id']}」に、引用した文「{dec['says']}」がありません"
    if all(e["dead"] for e in says):
        return f"決定「{dec['id']}」は、取り消されています"
    if not any(flat(dec["says"]) in living(e) for e in says if not e["dead"]):
        return f"引用した文「{dec['says']}」は、別の決定で置き換えられています（決定「{dec['id']}」）"
    return None


def waiting(items):
    """本人の判断待ちの数を、最後に1行で出す。"""
    held = [d["undecided"] for d in items if isinstance(d, dict) and filled(d.get("undecided"))]
    return [f"**本人の判断待ちの宣言が {len(held)} 件あります**: {'、'.join(dict.fromkeys(held))}"] if held else []


def say_why(d):
    dec = d.get("decision")
    tail = f"（決定 {dec['id']}「{dec['says']}」）" if dec else f"（**本人の判断待ち**: {d['undecided']}）" if d.get("undecided") else ""
    return d["why"] + tail
