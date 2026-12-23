"""例外の宣言の、共通の形と照合（#236・#246）。`figma_raw_values.py` と `figma_audit.py` が使う。

Web の画面の側は `engine/web_declared.mjs` が同じ決まりで見る（`attack/web_declared_test.mjs` が2つを同じ見本で比べる）。

    {"measured": …, "why": "理由", "decision": {"id": "137", "says": "決定の文の一部（原文）"}}
    {"measured": …, "why": "理由", "undecided": "本人に差し戻し中"}

- `decision` は、決定の記録に**その番号（か見出し）があり、引用した文がそこにある**ことまで確かめる。取り消された決定も落とす
- `undecided` は通すが、毎回「本人の判断待ち」として出す
- **限界**: 引用した文が、その例外を本当に認めているかは分からない（監査が読む）
"""
import re
from pathlib import Path

CITES = re.compile(r"決定\s*([0-9]+)")
HEAD = re.compile(r"^##\s+(?!#)(.+?)\s*$")
NUM = re.compile(r"^([0-9]+)[.)]\s+")
SUPERSEDES = re.compile(r"supersedes:\s*(.+?)\s*(?:\*\*)?\s*$", re.M | re.I)


class CannotTell(Exception):
    """確かめられない（終了コード 2）。"""


def filled(v):
    return isinstance(v, str) and bool(v.strip())


def flat(s):
    return re.sub(r"[\s*`]+", "", s)


def entries_of(text):
    out, fence = [], False
    for line in text.splitlines():
        if re.match(r"\s*(```|~~~)", line):
            fence = not fence
        head, num = (None, None) if fence else (HEAD.match(line), NUM.match(line))
        if head:
            out.append({"ids": [head[1], *CITES.findall(head[1])], "body": ""})
        elif num:
            out.append({"ids": [num[1]], "body": ""})
        if out:
            out[-1]["body"] += line + "\n"
    dead = {s.strip("*").strip() for e in out for s in SUPERSEDES.findall(e["body"])}
    for e in out:
        e["dead"] = any(i in dead for i in e["ids"])
    return out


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
    if "decision" in d and not (isinstance(dec, dict) and filled(dec.get("id")) and filled(dec.get("says")) and len(flat(dec["says"])) >= 6):
        return "decision には、id（決定の番号か見出し）と says（その決定に書いてある文の一部・6文字以上）が要ります"
    if "undecided" in d and not filled(und):
        return "undecided には、誰の何を待っているかを書きます"
    if "decision" in d and "undecided" in d:
        return "decision と undecided は、どちらか1つだけを書きます"
    if needs_decision and "decision" not in d and "undecided" not in d:
        return "決定の引用（decision）か、決まっていないこと（undecided）を書いてください"
    cited = re.findall(r"[0-9]+", dec["id"]) if dec else []
    loose = [n for n in CITES.findall(d["why"]) if n not in cited]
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
    return None


def say_why(d):
    dec = d.get("decision")
    tail = f"（決定 {dec['id']}「{dec['says']}」）" if dec else f"（**本人の判断待ち**: {d['undecided']}）" if d.get("undecided") else ""
    return d["why"] + tail
