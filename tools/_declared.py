"""例外の宣言の、共通の形と照合（#236・#246）。`figma_raw_values.py` と `figma_audit.py` が使う。

Web の画面の側は `engine/web_declared.mjs` が同じ決まりで見る（`attack/web_declared_test.mjs` が2つを同じ見本で比べる）。

    {"measured": …, "why": "理由", "decision": {"id": "137", "says": "決定の文の一部（原文）"}}
    {"measured": …, "why": "理由", "undecided": "本人に差し戻し中"}

- `decision` は、決定の記録に**その番号（か見出し）があり、引用した文がそこにある**ことまで確かめる。取り消された決定も落とす
- `undecided` は通すが、毎回「本人の判断待ち」として出す
- **限界**: 引用した文が、その例外を本当に認めているかは分からない（監査が読む）
- **取り消しと読む書き方は、次の5つだけ**。文がそこで終わる形だけを読む（「決定137 の取り消しボタンは赤」は、画面の話）
  1. `supersedes: 見出し`・`supersedes: 決定137、決定138`・`supersedes: 決定137 その決定の見出し`（番号の後ろに字があれば、その決定の見出しか書き出しと合うときだけ）
  2. `決定137 を取り消す。`（は・を ／ 取り消す・廃止する・撤回する・破棄する・無効とする・「〜し、」で続く文）
  3. `決定137 の取り消し。`（取り消し・廃止・撤回・破棄）
  4. `取り消し: 決定137`
  5. その決定の中の `状態: 取り消し済み（…）`（取り消し・廃止・撤回・破棄。**「無効」は画面の状態の名前でもあるので読まない**）
- **読めない書き方は、引用した決定について「取り消したのか読めない行があります」と名前を出す**（`決定137 を取り消すかは未決`・`決定137（余白）を取り消す`・`supersedes: 決定137 の余白だけ`）。止めはしない。
  一部だけなら `supersedes-part:`、丸ごとなら `supersedes:` で書き直す。`137 を取り消す`（「決定」が無い）・`決定137〜140 を取り消す`（あいだの番号）は、名前も出ない
"""
import re
import unicodedata
from pathlib import Path

REF = r"(?:決定\s*(?:No\.?\s*|#)?|log:\s*)"
CITES = re.compile(REF + r"([0-9]+)", re.I)
#: 並べた番号。「決定137 と決定138」「決定137・138」
REFS = rf"({REF}[0-9]+(?:\s*(?:と|や|、|,|・|および|及び)\s*(?:{REF})?[0-9]+(?![0-9]*[-.年月]))*)"
GONE = r"(?:取り?消し?|廃止|撤回|破棄|無効)"
NOUN = r"(?:取り?消し?|廃止|撤回|破棄)(?:済み?)?"
VERB = (r"(?:取り?消(?:す|します|した|しました|された|されました)|(?:廃止|撤回|破棄)(?:する|します|した|しました|された|されました)"
        r"|(?:取り?消し|廃止|撤回|破棄|無効)(?:と|に)(?:する|します|した|しました))")
#: 名詞で終わる形は、行の折り返し（\v）では終わりと見ない。次の行に「ボタン」と続くことがあるため
END, STOP = r"(?=[^\S\v]*(?:$|\())", r"(?=\s*(?:$|\(|\v))"
DROPS = tuple(re.compile(x, re.I) for x in (
    rf"{REFS}\s*(?:は|を)[、\s]*(?:{VERB}{STOP}|(?:{NOUN}|無効)(?:です|だ|である)?{END})",
    rf"{REFS}\s*を[、\s]*(?:取り?消し|(?:廃止|撤回|破棄)し|(?:無効|廃止)(?:と|に)し)(?:て)?、",
    rf"{REFS}\s*の[、\s]*{NOUN}{END}", rf"^\s*{NOUN}\s*:\s*{REFS}{END}"))
STATE = re.compile(rf"^\s*状態\s*:\s*{NOUN}{END}")
#: まだ決まっていない・別の案の話。取り消しと読まずに、名前を出す
DOUBT = re.compile(r"未決|却下|検討|案(?!件|内)|かどうか|場合|なら|もし|仮に")
#: 取り消しの話かもしれない文。はっきり打ち消している文は除く
MAYBE = re.compile(GONE + r"(?!し?(?:さな|さず|しな|しませ|せず|されな|されて(?:いな|いませ)|していな|(?:に|と)(?:は?しな|は?しませ)|では?(?:な|あ)|(?:は|を|も)\s*(?:しな|しませ|見送|やめ)))|をやめ|置き換え")
ABOUT = re.compile(rf"{REFS}\s*(?:は|を|の)[、\s]*{GONE}", re.I)
ONLY = re.compile(rf"(?:{REFS}|([0-9]+(?:\s*[、,・]\s*[0-9]+)*))$", re.I)
ONE = re.compile(rf"(?:{REF}([0-9]+)(?![0-9])|([0-9]+)\s*(?=\())(.+)$", re.I | re.S)
DATES = re.compile(r"[0-9]{4}[-/.年][0-9]{1,2}[-/.月][0-9]{1,2}日?")
HEAD = re.compile(r"^##\s+(?!#)(.+?)\s*$")
NUM = re.compile(r"^([0-9]+)[.)]\s+([0-9]{4}-[0-9]{2}-[0-9]{2})?")
#: 一部だけの置き換え（書き方は decisions_check.py）。置き換えられた文は、もう引用できない
PART = re.compile(r"supersedes-part(?:\*\*)?\s*[:：]\s*(.+?)\s*[/／]\s*「(.+)」\s*(?:\*\*)?\s*$", re.M | re.I)
SUPERSEDES = re.compile(r"supersedes(?:\*\*)?\s*[:：]\s*(.+?)\s*(?:\*\*)?\s*$", re.M | re.I)


class CannotTell(Exception):
    """確かめられない（終了コード 2）。"""


def filled(v):
    return isinstance(v, str) and bool(v.strip())


def flat(s):
    return re.sub(r"[\s*`]+", "", s)


def cited(s):
    return CITES.findall(unicodedata.normalize("NFKC", s))


def about(s):
    """「決定137 の取り消し」のように、文が**話題にしている**番号。その見出しは、決定137 そのものではない。"""
    return [n for refs in ABOUT.findall(unicodedata.normalize("NFKC", s)) for n in re.findall("[0-9]+", refs)]


def sentences(body):
    """1文ずつ。折り返した行は \v でつなぐ。箇条書き・見出し・表・空行で切る。`supersedes` の行は別に読むので抜く。"""
    units = [""]
    for line in unicodedata.normalize("NFKC", re.sub(r"[*`]+", "", body)).splitlines():
        t = line.strip()
        mark = re.match(r"(?:[-+・>|]|#+\s|[0-9]+[.)]\s)[-+・>|#\s]*(?:\s*[0-9]{4}-[0-9]{2}-[0-9]{2}\s)?", t)
        if not t or re.match(r"supersedes", t[mark.end():] if mark else t, re.I):
            units.append("")
        elif mark:
            units.append(re.sub(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\s", "", t[mark.end():]))
        else:
            units[-1] += ("\v" if units[-1] else "") + t
    return [x for u in units for x in u.split("。") if x.strip()]


def drops(body):
    """（取り消された番号, 読めない文 [(番号, 文)], この決定が取り消し済みか）。"""
    gone, unread, state = [], [], False
    for s in sentences(body):
        if STATE.search(s):
            state = True
            continue
        hit = [] if DOUBT.search(s) else [n for rx in DROPS for refs in rx.findall(s) for n in re.findall("[0-9]+", refs)]
        gone += hit
        if not hit and MAYBE.search(s):
            unread += [(n, s.replace("\v", "")) for n in dict.fromkeys(cited(s))]
    return gone, unread, state


def bare(s):
    return re.sub(r"[\s*`「」()（）:：、。・]+", "", DATES.sub("", unicodedata.normalize("NFKC", s)))


def title_of(name, n):
    """見出しか、番号で始まる決定の書き出しから、番号と日付を除いた字。"""
    return bare(re.sub(rf"^\s*{n}[.)]\s|{REF}{n}(?![0-9])", "", unicodedata.normalize("NFKC", name), flags=re.I))


def targets(s, known, titles):
    """`supersedes:` の後ろが指す番号か見出し。**読めなければ None**。titles(番号) は、その番号の決定の見出し。

    番号の後ろに字があれば、その決定の見出し（か、4文字以上の書き出し）と合うときだけ読む。番号の書き間違いと、
    「決定137 の余白だけ」という一部だけの取り消しを、丸ごとの取り消しと読まないため。
    """
    s = s.strip().strip("*").strip()
    if s in known:
        return [s]
    t = unicodedata.normalize("NFKC", s).rstrip("。").strip()
    m = ONLY.match(t)
    if m:
        return re.findall("[0-9]+", m[1] or m[2])
    out = []
    for piece in re.split(rf"\s*[、,]\s*(?={REF}[0-9])", t, flags=re.I):
        m = ONLY.match(piece) or ONE.match(piece)
        if not m:
            return None
        if m.re is ONLY:
            out += re.findall("[0-9]+", m[1] or m[2])
            continue
        n, rest = m[1] or m[2], bare(m[3])
        if rest and not any(x == rest or len(rest) >= 4 and x.startswith(rest) for x in titles(n)):
            return None
        out.append(n)
    return out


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
            gone = about(head[1])
            out.append({"ids": [head[1], *(i for n in cited(head[1]) if n not in gone for i in (n, f"log:{n}"))], "body": ""})
            open_ = titled = True
        elif num and (not titled or num[2]):
            out.append({"ids": [num[1], f"log:{num[1]}"], "body": ""})
            open_ = True
        if open_:
            out[-1]["body"] += line + "\n"
    parts = [(t.strip("*").strip(), flat(q)) for e in out for t, q in PART.findall(e["body"])]
    known = {i for e in out for i in e["ids"]}
    dead, unread = set(), []
    for e in out:
        e["dead"] = False
        for raw in SUPERSEDES.findall(e["body"]):
            hit = targets(raw, known, lambda n: [title_of(x["ids"][0] if n not in x["ids"][0:1] else x["body"], n) for x in out if n in x["ids"]])
            dead |= set(hit or [])
            unread += [(n, f"supersedes: {raw}") for n in dict.fromkeys(re.findall("[0-9]+", DATES.sub("", raw)))] if hit is None else []
        gone, dim, e["dead"] = drops(e["body"])
        dead |= {n for n in gone if n not in e["ids"]}
        unread += [(n, s) for n, s in dim if n not in e["ids"]]
    for e in out:
        e["dead"] = e["dead"] or any(i in dead for i in e["ids"])
        e["unread"] = [s for n, s in unread if n in e["ids"]]
        e["gone"] = [q for t, q in parts if t in e["ids"]]
    return out


def living(e):
    """引用してよい文。取り消しの行（前の決定の写し）と、一部だけ置き換えられた文を抜く。"""
    body = flat(re.sub(r"^.*supersedes(?:-part)?(?:\*\*)?\s*[:：].*$", "\0", e["body"], flags=re.M | re.I))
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


def unread(declared, decisions):
    """引用した決定について、取り消しかもしれないのに読めなかった文。結果に毎回出す。"""
    ids = dict.fromkeys(d["decision"]["id"] for d in declared if isinstance(d.get("decision"), dict) and filled(d["decision"].get("id")))
    return [f"**決定「{i}」を取り消したのか、読めない行があります**: 「{t.strip()[:80]}」（人が読んで、取り消しなら supersedes: で書き直してください）"
            for i in ids for t in dict.fromkeys(t for e in decisions or [] if i in e["ids"] and not e["dead"] for t in e["unread"])]


def say_why(d):
    dec = d.get("decision")
    tail = f"（決定 {dec['id']}「{dec['says']}」）" if dec else f"（**本人の判断待ち**: {d['undecided']}）" if d.get("undecided") else ""
    return d["why"] + tail
