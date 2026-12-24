#!/usr/bin/env python3
"""原本と取り込んだ物を、全量・完全一致で照らす（#242・2026-12-24 新設）。

## なぜ要るか

PDF やページから文を取り込んだ案件で、網羅の表が「先頭14字か末尾12字がどこかにあれば
取り込み済み」と判定していた。「取り込み済み」の 4〜12% は実際は無く、「未取り込み」の
5〜8% は実際は入っていた。確認の道具は前の監査で名指しした33か所しか見ず、同じ崩れが
ほかの頁に残っていた。**標本・前方一致・名指しの確認は、全部あることの証拠になりません。**

## 使い方

    python3 tools/full_match_check.py [--config design/full-match.json] [--table 表.md]

`design/full-match.json`:

    {"pairs": [{
      "name": "国語",
      "source": "design/original/kokugo.json",      原本から作った一覧
      "taken":  "design/taken/kokugo.json",         取り込んだ物から作った一覧
      "exclude":    [{"text": "第1章", "page": 3, "why": "つめ"}],   page は省いてよい
      "emptyPages": [{"page": 12, "why": "写真だけの頁。目で読んで文が無いことを確かめた"}]
    }]}

一覧の形（2つとも同じ。原本の側は `pages` に**全部の頁**を書く）:

    {"readBy": "pdftotext -layout",
     "pages": [1, 2, 3],
     "items": [{"page": 1, "text": "……"}]}

頁のかわりに段・節の名前を書いてもよい。比べるときに消すのは**空白と改行だけ**。

## 終了コード

- 0: 抜け・余り・頁の違い・重なりが、全部の頁で 0 件
- 1: 食い違いがある。または、当たらなくなった除外・空の頁の宣言が残っている
- 2: 確かめられなかった（設定や一覧が無い・0件・文の無い項目・項目の無い頁・
  両方の一覧の `readBy` が同じ＝**同じ読み方での読み直しは、確認に数えません**）

## この検査が捕まえないもの

- **原本の一覧そのものの抜け。**`pages` に書き忘れた頁と、読み方が拾えなかった文は見えません。
  だから項目の無い頁は名前を出して止めます
- 読み方が本当に別か（`readBy` に書かれた言葉だけで見ます）
- 図・表の形・並び順（文が在るかだけを見ます）
- `design/full-match.json` に書いていない原本
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: E402,F401

SHOW = 20


class Unread(Exception):
    """確かめられなかった（終了コード 2）。"""


def squash(text):
    return re.sub(r"\s+", "", text)


def read_json(path, what):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Unread(f"{what} を読めません: {path}（{type(e).__name__}）") from None


def load_list(path, what, need_pages):
    data = read_json(path, what)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise Unread(f"{what} に items の一覧がありません: {path}")
    read_by = data.get("readBy")
    if not isinstance(read_by, str) or not read_by.strip():
        raise Unread(f"{what} に readBy（何で読んだか）がありません: {path}")
    if not data["items"]:
        raise Unread(f"{what} の項目が 0 件です: {path}")
    items = []
    for n, it in enumerate(data["items"], 1):
        ok = isinstance(it, dict) and isinstance(it.get("text"), str) and it.get("page") is not None
        if not ok or not squash(it["text"]):
            raise Unread(f"{what} の {n} 番目の項目に、文か頁がありません: {path}")
        items.append((str(it["page"]), it["text"]))
    pages = data.get("pages")
    if need_pages:
        if not isinstance(pages, list) or not pages:
            raise Unread(f"{what} に pages（原本の全部の頁）がありません: {path}")
        pages = [str(p) for p in pages]
        stray = sorted({p for p, _ in items} - set(pages))
        if stray:
            raise Unread(f"{what} の項目に、pages に無い頁があります: {', '.join(stray)}")
    return {"readBy": read_by, "pages": pages, "items": items}


def reasons(pair, key, field):
    out = []
    for e in pair.get(key) or []:
        if not isinstance(e, dict) or e.get(field) in (None, "") or not str(e.get("why") or "").strip():
            raise Unread(f"{pair['name']}: {key} の項目に {field} か理由（why）がありません")
        out.append(e)
    return out


def drop(items, excludes, used):
    """除外に当たる項目を外す。**全体が一致したときだけ**（含む・前方一致では外さない）。"""
    kept, n = [], 0
    for page, text in items:
        hit = None
        for i, e in enumerate(excludes):
            if squash(e["text"]) == squash(text) and str(e.get("page", page)) == page:
                hit = i
                break
        if hit is None:
            kept.append((page, text))
        else:
            used.add(hit)
            n += 1
    return kept, n


def compare(src, taken):
    """（抜け, 余り, 頁の違い, 重なり, 一致した数の頁ごとの Counter）を返す。"""
    s, t, shown = {}, {}, {}
    for box, items in ((s, src), (t, taken)):
        for page, text in items:
            box.setdefault(squash(text), Counter())[page] += 1
            shown.setdefault(squash(text), text)
    missing, extra, moved, doubled, same = [], [], [], [], Counter()
    for key in {**s, **t}:
        a, b = s.get(key, Counter()), t.get(key, Counter())
        both = a & b
        same.update(both)
        left, right = sorted((a - b).elements()), sorted((b - a).elements())
        pairs = min(len(left), len(right))
        moved += [(p, q, shown[key]) for p, q in zip(left[:pairs], right[:pairs])]
        missing += [(p, shown[key]) for p in left[pairs:]]
        # 原本にもある文が余分に入っている = 重なり。原本に無い文 = 余り
        (doubled if a else extra).extend((q, shown[key]) for q in right[pairs:])
    return missing, extra, moved, doubled, same


def cut_hint(missing, extra):
    """抜けた文の一部だけが入っている組（前方一致なら「ある」と数えていた形）。"""
    n = 0
    for _, m in missing:
        n += any(len(squash(x)) >= 4 and (squash(x) in squash(m) or squash(m) in squash(x))
                 for _, x in extra)
    return n


def order(pages):
    return sorted(pages, key=lambda p: [(0, int(x), "") if x.isdigit() else (1, 0, x)
                                        for x in re.findall(r"\d+|\D+", p)])


def short(text):
    one = " ".join(text.split())
    return one if len(one) <= 40 else one[:40] + f"…（全{len(one)}字）"


def check_pair(pair, base):
    """（違反の行, 確かめられなかった行, 知らせる行, 表の行）を返す。"""
    name = pair["name"]
    src = load_list(base / pair["source"], f"{name}: 原本の一覧", True)
    taken = load_list(base / pair["taken"], f"{name}: 取り込んだ物の一覧", False)
    bad, unsure, info = [], [], []
    if " ".join(src["readBy"].lower().split()) == " ".join(taken["readBy"].lower().split()):
        unsure.append(f"{name}: 原本と取り込んだ物の読み方が同じです（{src['readBy']}）。"
                      "同じ読み方での読み直しは、確認に数えません。別の読み方で一覧を作ってください")
    excludes = reasons(pair, "exclude", "text")
    used = set()
    s_items, s_out = drop(src["items"], excludes, used)
    t_items, t_out = drop(taken["items"], excludes, used)
    for i, e in enumerate(excludes):
        if i not in used:
            bad.append(f"{name}: 除外が、どの項目にも当たりません: 「{short(e['text'])}」")
    if not s_items:
        unsure.append(f"{name}: 除外したら、原本の項目が 0 件になりました")
    filled = {p for p, _ in src["items"]}
    declared = {str(e["page"]) for e in reasons(pair, "emptyPages", "page")}
    for p in order(declared & filled):
        bad.append(f"{name}: 「文が無い」と宣言した頁に、項目があります: {p}")
    for p in order(declared - set(src["pages"])):
        bad.append(f"{name}: 「文が無い」と宣言した頁が、原本の頁にありません: {p}")
    blank = order(set(src["pages"]) - filled - declared)
    if blank:
        unsure.append(f"{name}: 原本から1件も読めていない頁が {len(blank)} 頁あります"
                      f"（画像だけの頁かもしれません）: {', '.join(blank)}")
    missing, extra, moved, doubled, same = compare(s_items, t_items)
    for label, rows in (("抜け", missing), ("余り", extra), ("重なり", doubled)):
        if rows:
            bad.append(f"{name}: {label} {len(rows)} 件")
            bad += [f"    {p} 頁「{short(t)}」" for p, t in rows[:SHOW]]
            if len(rows) > SHOW:
                bad.append(f"    ほか {len(rows) - SHOW} 件（--table で頁ごとの数が出ます）")
    if moved:
        bad.append(f"{name}: 頁の違い {len(moved)} 件")
        bad += [f"    原本 {p} 頁 → 取り込み {q} 頁「{short(t)}」" for p, q, t in moved[:SHOW]]
        if len(moved) > SHOW:
            bad.append(f"    ほか {len(moved) - SHOW} 件（--table で頁ごとの数が出ます）")
    cut = cut_hint(missing, extra)
    if cut:
        info.append(f"{name}: 抜けのうち {cut} 件は、一部だけが入っています（途中で切れた・つながった形）")
    info.append(f"{name}: 原本 {len(src['pages'])} 頁・{len(src['items'])} 件（{src['readBy']}）／"
                f"取り込み {len(taken['items'])} 件（{taken['readBy']}）／"
                f"除外 原本 {s_out} 件・取り込み {t_out} 件／文が無いと宣言した頁 {len(declared)} 頁")
    # 抜けた文を除外に書いても一致になる。**何をなぜ外したかを、毎回出す**
    info += [f"{name}: 除外「{short(e['text'])}」" + (f"（{e['page']} 頁）" if e.get("page") is not None else "") + f" — {e['why']}"
             for e in excludes]
    rows = []
    s_n, t_n = Counter(p for p, _ in s_items), Counter(p for p, _ in t_items)
    m_n, x_n, d_n = (Counter(p for p, _ in r) for r in (missing, extra, doubled))
    v_n = Counter(p for p, _, _ in moved)
    for p in order(set(src["pages"]) | set(t_n)):
        rows.append((name, p, s_n[p], t_n[p], same[p], m_n[p], x_n[p], v_n[p], d_n[p]))
    return bad, unsure, info, rows


HEAD = ("組", "頁", "原本", "取り込み", "一致", "抜け", "余り", "頁の違い", "重なり")


def table(rows):
    out = ["| " + " | ".join(HEAD) + " |", "|" + "---|" * len(HEAD)]
    out += ["| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |" for r in rows]
    total = [sum(r[i] for r in rows) for i in range(2, len(HEAD))]
    out.append("| **合計** | " + str(len(rows)) + " 頁 | " + " | ".join(map(str, total)) + " |")
    return "\n".join(out)


def run(config, table_to=None, base=None):
    base = Path(base or ".")
    bad, unsure, info, rows = [], [], [], []
    try:
        conf = read_json(config, "全量の照合の設定")
        pairs = conf.get("pairs") if isinstance(conf, dict) else None
        if not isinstance(pairs, list) or not pairs:
            raise Unread(f"照らす組（pairs）が 0 件です: {config}")
        for n, p in enumerate(pairs, 1):
            if not isinstance(p, dict) or not all(isinstance(p.get(k), str) and p[k]
                                                  for k in ("name", "source", "taken")):
                raise Unread(f"{n} 番目の組に name・source・taken のどれかがありません")
    except Unread as e:
        print(f"確かめていません: {e}")
        return 2
    for p in pairs:
        try:
            b, u, i, r = check_pair(p, base)
        except Unread as e:
            unsure.append(str(e))
            continue
        bad += b
        unsure += u
        info += i
        rows += r
    for line in info:
        print(line)
    if rows:
        text = table(rows)
        if table_to:
            Path(table_to).write_text(text + "\n", encoding="utf-8", newline="\n")
            print(f"頁ごとの全量の表を書きました: {table_to}（{len(rows)} 行）")
            print(text.splitlines()[-1])
        else:
            print(text)
    for line in bad:
        print(f"違反: {line}" if not line.startswith("    ") else line)
    for line in unsure:
        print(f"確かめていません: {line}")
    if bad:
        return 1
    if unsure:
        return 2
    print(f"{len(pairs)} 組とも、全部の頁で完全に一致しました")
    return 0


def self_test():
    import contextlib
    import io
    import tempfile

    good_s = {"readBy": "pdftotext", "pages": [1, 2], "items": [
        {"page": 1, "text": "第1章"}, {"page": 1, "text": "言葉による見方・考え方を働かせ、言語活動を通す"},
        {"page": 2, "text": "同じ文"}, {"page": 2, "text": "同じ文"}]}
    good_t = {"readBy": "公開したページの DOM", "items": [
        {"page": 1, "text": "言葉による見方・考え方を\n 働かせ、言語活動を通す"},
        {"page": "2", "text": "同じ文"}, {"page": 2, "text": "同じ　文"}]}
    pair = {"name": "国語", "source": "s.json", "taken": "t.json",
            "exclude": [{"text": "第1章", "page": 1, "why": "見出し"}]}
    fails = []

    def case(label, want, words, s=None, t=None, p=None, conf=None, table_to=None):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "s.json").write_text(json.dumps(s or good_s), encoding="utf-8")
            (d / "t.json").write_text(json.dumps(t or good_t), encoding="utf-8")
            if conf != "無い":
                (d / "c.json").write_text(json.dumps(conf or {"pairs": [{**pair, **(p or {})}]}),
                                          encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = run(d / "c.json", d / table_to if table_to else None, d)
            text = out.getvalue()
            if table_to:
                text += (d / table_to).read_text(encoding="utf-8")
        lost = [w for w in words if w not in text]
        if rc != want or lost:
            fails.append(f"{label}: {rc}（{want} のはず）{lost}\n{text}")

    def swap(base, i, **kw):
        items = [dict(x) for x in base["items"]]
        items[i].update(kw)
        return {**base, "items": items}

    def less(base, i):
        return {**base, "items": [x for n, x in enumerate(base["items"]) if n != i]}

    case("空白だけの違いは一致", 0, ["完全に一致", "除外 原本 1 件", "国語: 除外「第1章」（1 頁） — 見出し", "| 国語 | 2 | 2 | 2 | 2 | 0 |"])
    case("表をファイルへ", 0, ["| **合計** | 2 頁 | 3 | 3 | 3 | 0 |"], table_to="o.md")
    case("途中で切れた文は一致にしない", 1, ["抜け 1 件", "余り 1 件", "一部だけが入っています"],
         t=swap(good_t, 0, text="言葉による見方・考え方を働かせ、"))
    case("読点の違いも落とす", 1, ["抜け 1 件"],
         t=swap(good_t, 0, text="言葉による見方・考え方を働かせ言語活動を通す"))
    case("抜け", 1, ["抜け 1 件", "1 頁「言葉"], t=less(good_t, 0))
    case("2回ある文が1回しか無い", 1, ["抜け 1 件"], t=less(good_t, 1))
    case("余り", 1, ["余り 1 件"],
         t={**good_t, "items": good_t["items"] + [{"page": 2, "text": "原本に無い"}]})
    case("重なり", 1, ["重なり 1 件"],
         t={**good_t, "items": good_t["items"] + [{"page": 2, "text": "同じ文"}]})
    case("頁の違い", 1, ["頁の違い 1 件", "原本 2 頁 → 取り込み 1 頁"], t=swap(good_t, 1, page=1))
    many = [{"page": 1, "text": f"文{i}"} for i in range(25)]
    case("多いときは残りの件数を言う", 1, ["抜け 25 件", "ほか 5 件"],
         s={**good_s, "items": good_s["items"] + many})
    case("頁の違いが多いとき", 1, ["頁の違い 25 件", "ほか 5 件"],
         s={**good_s, "items": good_s["items"] + many},
         t={**good_t, "items": good_t["items"] + [{**m, "page": 2} for m in many]})
    case("除外は全体の一致だけ", 1, ["当たりません", "抜け 1 件"],
         p={"exclude": [{"text": "第1", "why": "つめ"}]})
    case("除外の頁が違う", 1, ["当たりません"],
         p={"exclude": [{"text": "第1章", "page": 2, "why": "つめ"}]})
    case("理由の無い除外", 2, ["理由（why）"], p={"exclude": [{"text": "第1章"}]})
    case("全部を除外", 2, ["0 件になりました"],
         s={"readBy": "a", "pages": [1], "items": [{"page": 1, "text": "第1章"}]},
         t={"readBy": "b", "items": [{"page": 1, "text": "第1章"}]})
    three = {**good_s, "pages": [1, 2, 3]}
    case("項目の無い頁", 2, ["1 頁あります", "画像だけ", ": 3"], s=three)
    case("項目の無い頁の宣言", 0, ["宣言した頁 1 頁"], s=three,
         p={"emptyPages": [{"page": 3, "why": "写真だけ"}]})
    case("宣言した頁に項目がある", 1, ["項目があります: 2"],
         p={"emptyPages": [{"page": 2, "why": "写真だけ"}]})
    case("宣言した頁が原本に無い", 1, ["原本の頁にありません: 9"],
         p={"emptyPages": [{"page": 9, "why": "写真だけ"}]})
    case("同じ読み方", 2, ["同じ読み方"], t={**good_t, "readBy": " PDFtotext "})
    case("同じ読み方でも食い違いは違反", 1, ["同じ読み方", "抜け 1 件"],
         t={**less(good_t, 0), "readBy": "pdftotext"})
    case("読み方が無い", 2, ["readBy"], t={"items": good_t["items"]})
    case("0件", 2, ["0 件です"], t={**good_t, "items": []})
    case("items が無い", 2, ["items の一覧"], t={"readBy": "x"})
    case("文の無い項目", 2, ["2 番目の項目"], t=swap(good_t, 1, text=" 　"))
    case("頁の無い項目", 2, ["1 番目の項目"], t=swap(good_t, 0, page=None))
    case("pages が無い", 2, ["全部の頁"], s={"readBy": "x", "items": good_s["items"]})
    case("pages に無い頁", 2, ["pages に無い頁があります: 2"], s={**good_s, "pages": [1]})
    case("設定が無い", 2, ["設定 を読めません"], conf="無い")
    case("組が0件", 2, ["0 件です"], conf={"pairs": []})
    case("組の書き方", 2, ["name・source・taken"], conf={"pairs": [{"name": "x"}]})
    case("一部の組だけ読めない", 2, ["国語: 原本", "無い: 原本の一覧 を読めません"],
         conf={"pairs": [pair, {"name": "無い", "source": "n.json", "taken": "t.json"}]})
    for f in fails:
        print("NG", f)
    print("self-test:", "NG" if fails else "OK")
    return 1 if fails else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default="design/full-match.json")
    ap.add_argument("--table", help="頁ごとの全量の表を書き出す先")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    return self_test() if a.self_test else run(a.config, a.table)


if __name__ == "__main__":
    sys.exit(main())
