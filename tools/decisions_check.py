#!/usr/bin/env python3
"""決定の取り消しを機械で扱う（2026-09-04 新設・#19）。

## 実害（aub-familywalk・2026-09-03）

**1日で決定が2回ひっくり返り、どちらも実装を変えてから戻す手戻り**になりました。

| 時刻順 | ユーザーの言葉 | 実装 |
|---|---|---|
| 先 | 「セーフエリアのところは透明に。**何も塗りの色をつけないでください**」 | 帯を内側へずらし、コメントに「**安全領域には何も塗りません**」と書いた |
| 後 | 「セーフエリアのところですが、今回のアプリでは**白塗り**に」 | 白で塗り、コメントを書き換えた |

**`DECISIONS.md` は追記式なので、前の決定（透明）がそのまま残り、生きている
ように読めます。** 実装コメントにも「何も塗りません」と書いてあったので、
**次に読む人（AI）は矛盾した2つの正を見ます。**

## 書き方

    ## 2026-09-03（2回目）安全領域は白で塗る

    **supersedes: 2026-09-03（1回目）安全領域には何も塗らない**

**取り消しは消しません**（経緯が要る）。ただし**取り消し済みと機械で分かる**
ようにします。

**一部だけを置き換えるとき**（#222）は、残る部分が生きているので、置き換えた文を引用します。

    **supersedes-part: 2026-09-03（1回目）送りの決まり / 「一番下まで来たら次の段へ送る」**

`supersedes: 決定137` のように番号でも指せます。**番号の後ろに字を書くなら、その決定の見出しと同じ字**にします。
合わなければ「指す決定がありません」で落とします（番号の書き間違いか、一部だけの取り消しかもしれないため）。

引用した文は、前の決定に**その文字のまま**（空白と `*` は無視）あることを確かめます。

## 記録の場所（#222）

案件が `design/decisions.json` に書きます。引数なしで、そこを読みます。

    {"files": ["design/decisions/DECISIONS.md", "design/decisions/log-*.md"], "impl": ["web/src"]}

無ければ `DECISIONS.md`・`design/DECISIONS.md`・`design/decisions/DECISIONS.md`・`docs/DECISIONS.md` を探し、
2つ以上あれば、どれが正かを決められないので 2 で止まります。
**記録ごとに、読めた決定の件数を出します。**1件も読めない記録が1つでもあれば 2 で止まります
（この道具が読む決定は `## ` の見出しだけです。`137. …` のように番号で並べた記録は読めません。
見出しが1件でもあれば、残りが番号の記録でも合格するので、出ている件数を見てください）。

## 記録を移したとき（#222。移した回に、手で1回だけ回す）

    decisions_check.py --moved-from HEAD~1:CLAUDE.md

前の記録の決定・解釈・未決の行が、いまの記録のどこかに、その文のまま残っているかを照らします。
前で取り消されていた決定が、いまも取り消し済みと読めるかも見ます。**言い回しを直して移した行も出ます**
（同じ意味かどうかは、機械では分かりません。1行ずつ読んで確かめます）。

## 落とすもの

| | |
|---|---|
| `supersedes` が指す見出しが実在しない | 落とす（綴り違い・消してしまった） |
| **取り消された決定の見出しを、実装が引用している** | 落とす（**今回まさに起きた形**） |
| 同じ見出しが2つある | 落とす（どちらを取り消したか決められない） |
| 自分自身を取り消している | 落とす |
| `supersedes-part` の引用が無い・短い・前の決定にその文が無い | 落とす |
| **置き換えられた文を、実装が引用している** | 落とす |
| 決定を1件も読めない記録がある | 確かめられなかった（2） |
| 取り消しがあるのに、見る実装のファイルが1つも無い | 確かめられなかった（2） |

## 捕まえないもの

- 決定の**中身が正しいか**
- 依存と組み立ての出力（`node_modules`・`.next` など）の中の引用。**飛ばした数と場所は毎回出します。**
  `build`・`out` という名前のフォルダは、git が無視している物だけを飛ばします
- 取り消しを**書き忘れた**こと。書いていない取り消しは機械には見えません
  （**だから「決定が変わったら supersedes を書く」を手順に置きます**）
- 確かめた方法: --self-test（4つそれぞれが仕込みで落ちること）
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

#: 決定の見出しは `## ` だけ。`### ` は節の中の小見出し（「決めたこと」など）で、
#: 同じ言葉が何度も出るのが普通（aub の実測: 53件の中に2つあった）
HEAD_RX = re.compile(r"^##\s+(?!#)(.+?)\s*$", re.M)
SUPERSEDES_RX = re.compile(r"supersedes(?:\*\*)?\s*[:：]\s*(.+?)\s*(?:\*\*)?\s*$", re.M | re.I)

#: 一部だけの置き換え。前の決定の見出しと、置き換えた文の引用
PART_RX = re.compile(r"supersedes-part(?:\*\*)?\s*[:：]\s*(.+?)\s*(?:\*\*)?\s*$", re.M | re.I)
PART_BODY_RX = re.compile(r"(.+)\s*[/／]\s*「(.+)」$")

CONFIG = "design/decisions.json"
PLACES = ("DECISIONS.md", "design/DECISIONS.md", "design/decisions/DECISIONS.md", "docs/DECISIONS.md")
#: 依存と組み立ての出力。人が書いた実装ではない
SKIP = {"node_modules", ".next", ".git", ".dart_tool", "__pycache__"}
#: 組み立ての出力にも、人が書いた実装のフォルダにも使う名前。**git が無視している物だけ**を飛ばす
MAYBE = {"out", "build"}
#: 移した行のうち、落ちていたら困る印
MARKS = (("解釈", re.compile("解釈|受け取り方")), ("未決", re.compile("未決|未確定|判断待ち|確認待ち|undecided")),
         ("決定", re.compile("ユーザー確定|本人確定|決定|supersedes|取り消")))

#: 取り消された見出しから、実装が引用していないか探すときの最小の長さ
MIN_QUOTE = 6


def parse(text):
    """見出しと、その節の supersedes を返す。"""
    heads = [(m.group(1).strip(), m.start()) for m in HEAD_RX.finditer(text)]
    out = []
    for i, (name, pos) in enumerate(heads):
        end = heads[i + 1][1] if i + 1 < len(heads) else len(text)
        body = text[pos:end]
        sup = [s.strip().strip("*") for s in SUPERSEDES_RX.findall(body)]
        out.append({"name": name, "supersedes": sup, "parts": PART_RX.findall(body), "body": body})
    return out


def pointed(raw, names):
    """`supersedes:` の後ろが指す見出し。番号だけなら、その番号を持つ見出し。**読めなければ書いてあるまま**（見出しに無いので落ちる）。"""
    from _declared import about, cited, targets, title_of
    own = {n: [x for x in names if n in cited(x) and n not in about(x)] for n in {n for x in names for n in cited(x)}}
    out = []
    for t in targets(raw, set(names), lambda n: [title_of(x, n) for x in own.get(n, [])]) or [raw]:
        out += own[t] if t not in names and len(own.get(t, [])) == 1 else [t]
    return out


def flat(text):
    return re.sub(r"[\s*`]+", "", text)


def ignored(root, files):
    """files のうち、git が無視している物。git の外なら空（＝飛ばさずに読む）。"""
    r = subprocess.run(["git", "-C", str(root), "check-ignore", "-z", "--stdin"], capture_output=True,
                       input="\0".join(map(str, files)).encode())
    return {Path(x) for x in r.stdout.decode("utf-8", "replace").split("\0") if x} if r.returncode == 0 else set()


def impl_files(root, impl_dirs, suffixes):
    """（見る実装, 飛ばした物 {場所: 数}）。"""
    seen, maybe, skipped = [], [], {}

    def skip(f, d, names):
        parts = f.relative_to(d).parts
        at = next(i for i, x in enumerate(parts) if x in names)
        place = d.joinpath(*parts[:at + 1]).relative_to(root).as_posix()
        skipped[place] = skipped.get(place, 0) + 1

    for d in impl_dirs:
        for f in sorted(d.rglob("*")) if d.exists() else ():
            if f.suffix not in suffixes or not f.is_file():
                continue
            parts = set(f.relative_to(d).parts[:-1])
            if parts & SKIP:
                skip(f, d, SKIP)
            else:
                seen.append(f)
                if parts & MAYBE:
                    maybe.append((f, d))
    drop = ignored(root, [f for f, _ in maybe]) if maybe else set()
    for f, d in maybe:
        if f in drop:
            seen.remove(f)
            skip(f, d, MAYBE)
    return seen, skipped


def quoted_in(files, phrase):
    """取り消された決定の言い回しを、実装が引用していないか。

    **語尾は変わります。** aub の実害では、決定の見出しが
    「安全領域には**何も塗らない**」で、実装のコメントが
    「安全領域には**何も塗りません**」でした。まるごと一致では当たりません。

    そこで2段で見ます。

    | | 出し方 |
    |---|---|
    | まるごと一致 | **引用しています**（確か） |
    | **前寄りの部分**が一致 | 言い回しが違うが**同じことを指していませんか**（疑い） |

    見るのは**コメント行だけ**です。文字列そのものは実装の値なので数えません。
    """
    hits = []
    core = phrase.split("）")[-1].strip() or phrase
    if len(core) < MIN_QUOTE:
        return hits
    head = core[:max(MIN_QUOTE, len(core) * 2 // 3)]
    for f in files:
        text = f.read_text(encoding="utf-8", errors="ignore")
        for i, line in enumerate(text.splitlines(), 1):
            t = line.strip()
            if not t.startswith(("//", "#", "*", "/*", "{/*")):
                continue
            if core in line:
                hits.append((f, i, t[:80], True))
            elif head in line:
                hits.append((f, i, t[:80], False))
    return hits


class CannotTell(Exception):
    """確かめられない（終了コード 2）。"""


def where(args):
    """決定の記録のファイルと、実装の置き場。引数 → 案件の宣言 → 決まった場所、の順。"""
    root = args.root
    conf, impl, how = root / CONFIG, args.impl, "引数"
    files = [args.decisions] if args.decisions else None
    if conf.exists():
        try:
            d = json.loads(conf.read_text(encoding="utf-8"))
            names, dirs = d["files"], d.get("impl")
            if not names or not all(isinstance(x, str) and x for x in [*names, *(dirs or [])]):
                raise ValueError("files と impl は、パスの配列で書きます")
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise CannotTell(f"{CONFIG} が読めません: {type(e).__name__}: {e}") from e
        impl = impl or dirs
        if not files:
            files, how = [], CONFIG
            for n in names:
                hit = sorted(root.glob(n)) if set(n) & set("*?[") else [root / n]
                if not hit:
                    raise CannotTell(f"決定の記録がありません: {n}（{CONFIG} に書いてある場所）")
                files += hit
    if not files:
        files, how = [root / p for p in PLACES if (root / p).exists()], "決まった場所"
        if not files:
            raise CannotTell("決定の記録が、探した場所にありません: " + "・".join(PLACES)
                             + f"\n  **別の場所にあるなら、{CONFIG} の files に書いてください。**")
        if len(files) > 1:
            raise CannotTell("決定の記録が2か所以上にあります: " + "・".join(f.relative_to(root).as_posix() for f in files)
                             + f"\n  どれを読むかを、{CONFIG} の files に書いてください。")
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise CannotTell(f"決定の記録がありません: {'・'.join(missing)}（{how}で指した場所）")
    return list(dict.fromkeys(files)), impl or ["lib"]


def old_text(root, spec):
    """移す前の記録。ファイルか、`<版>:<パス>`。"""
    f = root / spec
    if f.exists():
        return f.read_text(encoding="utf-8")
    r = subprocess.run(["git", "-C", str(root), "show", spec], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise CannotTell(f"移す前の記録を読めません: {spec}（ファイルか、<版>:<パス> で書きます）")
    return r.stdout


def moved(old, new):
    """移す前の行のうち、いまの記録に無い物。(印のある行, 印の無い行, 取り消しの印が消えた決定)"""
    from _declared import entries_of
    body, lost, plain = flat(new), [], []
    for i, line in enumerate(old.splitlines(), 1):
        t = flat(re.sub(r"^[\s>#|\-]+", "", line))
        if len(t) < 2 or t in body:
            continue
        mark = next((k for k, rx in MARKS if rx.search(line)), None) or ("決定" if re.match(r"##\s|\d+[.)]\s", line) else None)
        (lost if mark else plain).append((i, mark, line.strip()))
    alive = {n for e in entries_of(new) if not e["dead"] for n in e["ids"]}
    dead = {n for e in entries_of(new) if e["dead"] for n in e["ids"]}
    back = [e["ids"][0] for e in entries_of(old) if e["dead"] and alive & set(e["ids"]) and not dead & set(e["ids"])]
    return lost, plain, back


def main(argv=None):
    ap = argparse.ArgumentParser(description="決定の取り消しを見る")
    ap.add_argument("--decisions", type=Path, help=f"決定の記録（省くと {CONFIG} か、決まった場所）")
    ap.add_argument("--impl", nargs="*",
                    help="実装の置き場（取り消された文言の引用を探す。省くと宣言か lib）")
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--suffixes", nargs="*",
                    default=[".dart", ".ts", ".tsx", ".py", ".js", ".jsx", ".mjs", ".css", ".swift", ".kt"])
    ap.add_argument("--moved-from", nargs="+", metavar="前の記録",
                    help="記録を移した回に使う。前の記録（ファイルか <版>:<パス>）の行が、いまの記録に残っているか")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()

    try:
        files, places = where(args)
        texts = [f.read_text(encoding="utf-8") for f in files]
        olds = [old_text(args.root, x) for x in args.moved_from or []]
    except (CannotTell, OSError, UnicodeDecodeError) as e:
        print(f"{e}\n  **確かめていません**（決定が無い、という意味ではありません）。", file=sys.stderr)
        return 2
    each = [parse(t) for t in texts]
    items = [i for x in each for i in x]
    named = "・".join(f"{f}（{len(x)} 件）" for f, x in zip(files, each))
    blank = [str(f) for f, x in zip(files, each) if not x]
    if olds:
        return report_moved(args.moved_from, olds, "\n".join(texts), named)
    if not items:
        print(f"決定が1つも読めません: {named}\n"
              f"  決定の見出しは `## ` で書いてください。"
              f"**0件は「矛盾なし」ではありません。**", file=sys.stderr)
        return 2

    names = [i["name"] for i in items]
    errs = []
    dup = {n for n in names if names.count(n) > 1}
    for n in sorted(dup):
        errs.append(f"  同じ見出しが2つ以上あります: 「{n}」\n"
                    f"    **どちらを取り消したのか決められません。**")

    dead, parts = set(), []
    for it in items:
        for s in (n for raw in it["supersedes"] for n in pointed(raw, names)):
            if s == it["name"]:
                errs.append(f"  「{it['name']}」が**自分自身を取り消しています**。")
                continue
            if s not in names:
                errs.append(f"  「{it['name']}」の supersedes が指す決定が"
                            f"ありません: 「{s}」\n"
                            f"    綴り違いか、消してしまったか、番号の後ろの字がその決定の見出しと合いません"
                            f"（一部だけの取り消しなら supersedes-part: で書きます）。")
                continue
            dead.add(s)
        for raw in it["parts"]:
            m = PART_BODY_RX.match(raw)
            if not m or len(flat(m[2])) < MIN_QUOTE:
                errs.append(f"  「{it['name']}」の supersedes-part の書き方が違います: {raw}\n"
                            f"    `前の決定の見出し / 「置き換えた文」` と書きます（文は{MIN_QUOTE}文字以上）。")
                continue
            target, quote = m[1].strip().rstrip("/／").strip(), m[2]
            hit = [i for i in items if i["name"] == target]
            if target == it["name"]:
                errs.append(f"  「{it['name']}」が**自分自身を取り消しています**。")
            elif not hit:
                errs.append(f"  「{it['name']}」の supersedes-part が指す決定がありません: 「{target}」")
            elif not any(flat(quote) in flat(h["body"]) for h in hit):
                errs.append(f"  「{it['name']}」の supersedes-part の文が、「{target}」にありません: 「{quote}」\n"
                            f"    前の決定に書いてあるとおりに引用してください。")
            else:
                parts.append((target, quote))

    base = args.root.resolve()
    impl = [base / p for p in places]
    absent = [p for p, d in zip(places, impl) if not d.exists()]
    seen, skipped = impl_files(base, impl, tuple(args.suffixes))
    for s, phrase in [(s, s) for s in sorted(dead)] + parts:
        for f, line, snippet, exact in quoted_in(seen, phrase):
            how = ("**取り消された決定を実装が引用しています**" if exact
                   else "取り消された決定と**同じことを言っていませんか**"
                        "（語尾だけ違います）")
            errs.append(f"  {how}: {f.relative_to(base)}:{line}\n"
                        f"    「{phrase}」は取り消されました。\n"
                        f"    {snippet}\n"
                        f"    **次に読む人は矛盾した2つの正を見ます。**")

    count = f"決定 {len(items)} 件 / 取り消し済み {len(dead)} 件 / 一部の置き換え {len(parts)} 件"
    looked = f"実装 {len(seen)} ファイル（{'・'.join(places)}）" + (f"。**無い置き場: {'・'.join(absent)}**" if absent else "")
    from _declared import entries_of
    dim = list(dict.fromkeys(f"「{e['ids'][0][:30]}」について: {t.strip()[:60]}" for x in texts for e in entries_of(x)
                             if not e["dead"] for t in e["unread"] if not t.startswith("supersedes")))
    if dim:
        looked += f"\n  **取り消しなのか読めない文 {len(dim)} 件**（取り消しなら supersedes: で書いてください）: " + "／".join(dim[:5]) \
                  + (f" ほか {len(dim) - 5} 件" if len(dim) > 5 else "")
    if skipped:
        looked += "\n  見ていない（依存か、組み立ての出力）: " + "・".join(f"{p} の {n} ファイル" for p, n in sorted(skipped.items()))
    if errs:
        print(f"決定の記録に問題があります（{count}・{named}）:", file=sys.stderr)
        print("\n".join(errs), file=sys.stderr)
        if blank:
            print(f"  **決定を1件も読めない記録もあります**: {'・'.join(blank)}", file=sys.stderr)
        return 1
    if blank:
        print(f"決定を1件も読めない記録があります: {'・'.join(blank)}（{count}・{named}）\n"
              f"  決定の見出しは `## ` で書いてください。番号（`137. …`）で並べた記録は、この道具では読めません。\n"
              f"  **その記録の取り消しと、実装の引用を確かめていません。**", file=sys.stderr)
        return 2
    if (dead or parts) and not seen:
        print(f"取り消された文を、実装が引用していないかを**確かめていません**: 見る{looked}\n"
              f"  実装の置き場を、{CONFIG} の impl に書いてください（{count}）。", file=sys.stderr)
        return 2
    print(f"決定の記録: {count}。矛盾はありません。\n  読んだ記録: {named}\n  見た{looked}")
    return 0


def report_moved(specs, olds, new, named):
    bad = total = 0
    for spec, old in zip(specs, olds):
        lines = [x for x in old.splitlines() if x.strip()]
        total += len(lines)
        lost, plain, back = moved(old, new)
        bad += len(lost) + len(back)
        print(f"{spec}: {len(lines)} 行のうち、いまの記録に無い行 {len(lost) + len(plain)}（印のある行 {len(lost)}）")
        for i, mark, text in lost:
            print(f"  [{mark}] {i}行目: {text}")
        for n in back:
            print(f"  [取り消し] 「{n}」は、前は取り消し済みでしたが、いまは生きている決定に読めます")
        if plain:
            print(f"  印の無い行（落としません）: {'、'.join(str(i) for i, _, _ in plain)} 行目")
    if not total:
        print("移す前の記録に、行が1つもありません。**確かめていません。**", file=sys.stderr)
        return 2
    if bad:
        print(f"\n**移したときに落ちたか、言い回しが変わった行が {bad} 件あります**（いまの記録: {named}）", file=sys.stderr)
        return 1
    print(f"\n決定・解釈・未決の行は、すべていまの記録にあります（{named}）")
    return 0


def self_test():
    import contextlib
    import io
    import tempfile
    from _gitenv import isolate
    isolate()
    ok = True
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "lib").mkdir()
        dec = root / "DECISIONS.md"
        src = root / "lib" / "a.dart"

        def run(md, code="// ふつうのコメント\n"):
            dec.write_text(md, encoding="utf-8")
            src.write_text(code, encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(["--decisions", str(dec), "--root", str(root),
                           "--impl", "lib"])
            return rc, buf.getvalue()

        OKMD = ("## 2026-09-03（1回目）安全領域には何も塗らない\n\n本文\n\n"
                "## 2026-09-03（2回目）安全領域は白で塗る\n\n"
                "**supersedes: 2026-09-03（1回目）安全領域には何も塗らない**\n")
        rc, out = run(OKMD)
        if rc != 0 or "取り消し済み 1 件" not in out:
            print(f"self-test NG: 正しい取り消しで落ちた（{rc}）\n   {out[:300]}")
            ok = False

        # **取り消された決定を実装が引用している**（今回まさに起きた形）
        # **語尾が違っても捕まえる**（aub の実害そのもの）
        rc, out = run(OKMD, "// **安全領域には何も塗りません**\n")
        if rc != 1 or "同じことを言っていませんか" not in out:
            print(f"self-test NG: 語尾の違う引用を見逃した（{rc}）\n   {out[:300]}")
            ok = False
        # まるごと一致は「引用しています」と言い切る
        rc, out = run(OKMD, "// 安全領域には何も塗らない\n")
        if rc != 1 or "実装が引用しています" not in out:
            print(f"self-test NG: まるごと一致を見逃した（{rc}）"); ok = False

        # supersedes が実在しない見出しを指す
        rc, out = run(OKMD.replace("2026-09-03（1回目）安全領域には何も塗らない**",
                                   "2026-09-03（1回目）安全領域には何もぬらない**"))
        if rc != 1 or "指す決定がありません" not in out:
            print(f"self-test NG: 綴り違いの supersedes を通した（{rc}）"); ok = False

        # `###` の小見出しは決定として数えない（同じ言葉が何度も出るのが普通）
        rc, out = run(OKMD + "\n### 決めたこと\n\nx\n\n### 決めたこと\n\ny\n")
        if rc != 0:
            print(f"self-test NG: 小見出しを決定として数えた（{rc}）"); ok = False

        # 同じ見出しが2つ
        rc, out = run("## A\n\n本文\n\n## A\n\n本文\n")
        if rc != 1 or "同じ見出しが2つ" not in out:
            print(f"self-test NG: 同じ見出しを通した（{rc}）"); ok = False

        # 自分自身を取り消す
        rc, out = run("## A\n\n**supersedes: A**\n")
        if rc != 1 or "自分自身を取り消しています" not in out:
            print(f"self-test NG: 自己参照を通した（{rc}）"); ok = False

        # コメント以外の行は引用と数えない（**文字列そのものは実装の値**）
        rc, out = run(OKMD, "const s = '安全領域には何も塗りません';\n")
        if rc != 0:
            print(f"self-test NG: コメントでない行を引用と数えた（{rc}）"); ok = False

        # 決定が1つも読めなければ落ちる
        rc, out = run("見出しのない散文だけ\n")
        if rc != 2:
            print(f"self-test NG: 決定0件で通した（{rc}）"); ok = False

        # コロンが全角でも、番号だけで指しても、取り消しと読む
        for ref in ("supersedes：決定137", "**supersedes: 決定137、決定138**", "supersedes: 決定137 帯の色を赤にする"):
            rc, out = run(f"## 決定137 帯の色を赤にする\n\n本文\n\n## 決定138 字の色を黒にする\n\n本文\n\n## 決定139 青にする\n\n{ref}\n",
                          "// 決定137 帯の色を赤にする\n")
            if rc != 1 or "実装が引用しています" not in out:
                print(f"self-test NG: 取り消しと読まない: {ref}（{rc}）\n{out}"); ok = False
        rc, out = run("## 決定137 帯\n\n本文\n\n## 決定139 青にする\n\nsupersedes: 決定140\n")
        if rc != 1 or "「140」" not in out:
            print(f"self-test NG: 無い番号の取り消しを通した（{rc}）\n{out}"); ok = False
        # 番号の後ろの字が、その決定の見出しと合わない（番号の書き間違い・一部だけの取り消し）
        two = "## 決定137 空の状態は出さない\n\n本文\n\n## 決定173 帯の色は赤にする\n\n本文\n\n## 決定180 青\n\n**supersedes: {}**\n"
        for ref, want in (("決定137 帯の色は赤にする", 1), ("決定137 の余白だけ", 1), ("決定137（余白だけ）", 1), ("137（余白だけ）", 1), ("決定137、決定173 の余白", 1),
                          ("決定137 空の状態を出さない", 1), ("決定137 空の", 1), ("No.137", 1), ("決定137〜173", 1),
                          ("決定137", 0), ("決定137 空の状態は出さない", 0), ("決定137（空の状態は出さない）", 0), ("決定137 空の状態、決定173 帯の色は赤にする", 0), ("137、173", 0)):
            rc, out = run(two.format(ref))
            if rc != want or (want and "指す決定がありません" not in out):
                print(f"self-test NG: supersedes: {ref} が {rc}（{want} のはず）\n{out}"); ok = False
        rc, out = run(two.format("決定137").replace("**supersedes: 決定137**", "**supersedes**: 決定137"), "// 決定137 空の状態は出さない\n")
        if rc != 1:
            print(f"self-test NG: 太字がコロンの手前で終わる supersedes を読まない（{rc}）"); ok = False
        rc, out = run(two.format("決定173") + "\n決定137 を取り消すかは未決。\n")
        if rc != 0 or "読めない文 1 件" not in out or "取り消すかは未決" not in out:
            print(f"self-test NG: 取り消しかどうか読めない文の名前を出さない（{rc}）\n{out}"); ok = False

        # ─── 一部だけの置き換え（#222）
        def check(cond, msg):
            nonlocal ok
            if not cond:
                ok = False
                print(f"self-test NG: {msg}")

        def part(ref, code="// ふつうのコメント\n"):
            return run("## 1 送りの決まり\n\n横は手で送る。一番下まで来たら**次の段**へ送る。\n\n"
                       f"## 2 送りを止める\n\n**supersedes-part: {ref}**\n", code)

        GOOD = "1 送りの決まり / 「一番下まで来たら次の段へ送る」"
        rc, out = part(GOOD)
        check(rc == 0 and "一部の置き換え 1 件" in out and "取り消し済み 0 件" in out, f"一部の置き換えが書けない: {out}")
        rc, out = part(GOOD, "// 一番下まで来たら次の段へ送る\n")
        check(rc == 1 and "引用しています" in out, "置き換えられた文の引用を通した")
        check(part(GOOD, "// 横は手で送る\n")[0] == 0, "残っている文の引用で落ちた")
        for ref, word in (("1 送りの決まり", "書き方が違います"), ("1 送りの決まり / 「短い」", "書き方が違います"),
                          ("1 送りのきまり / 「一番下まで来たら次の段へ送る」", "指す決定がありません"),
                          ("1 送りの決まり / 「一番上まで来たら前の段へ送る」", "にありません"),
                          ("2 送りを止める / 「一番下まで来たら次の段へ送る」", "自分自身")):
            rc, out = part(ref)
            check(rc == 1 and word in out, f"間違った一部の置き換えを通した: {ref}: {out}")

        # ─── 記録の場所（#222）
        def bare(*extra):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(["--root", str(root), *extra])
            return rc, buf.getvalue()

        dec.unlink()
        rc, out = bare()
        check(rc == 2 and "design/decisions/DECISIONS.md" in out and "どこにも残っていない" not in out, f"探した場所を言わない: {out}")
        deep = root / "design" / "decisions"
        deep.mkdir(parents=True)
        (deep / "DECISIONS.md").write_text(OKMD, encoding="utf-8")
        src.write_text("// ふつう\n", encoding="utf-8")
        rc, out = bare()
        check(rc == 0 and "取り消し済み 1 件" in out, f"design/decisions の記録を見つけない: {out}")
        dec.write_text(OKMD, encoding="utf-8")
        check(bare()[0] == 2, "2か所にあるのに、どちらかを勝手に選んだ")
        conf = root / CONFIG
        (deep / "log-1.md").write_text("## 前の決定\n\n本文\n", encoding="utf-8")
        (deep / "DECISIONS.md").write_text("## 次の決定\n\n**supersedes: 前の決定**\n", encoding="utf-8")
        conf.write_text('{"files": ["design/decisions/DECISIONS.md", "design/decisions/log-*.md"], "impl": ["web"]}', encoding="utf-8")
        rc, out = bare()
        check(rc == 2 and "無い置き場: web" in out, f"見る実装が無いのに通した: {out}")
        (root / "web" / "node_modules").mkdir(parents=True)
        (root / "web" / "node_modules" / "x.ts").write_text("// 前の決定についての長い話\n", encoding="utf-8")
        check(bare()[0] == 2, "依存のファイルを、実装として数えた")
        (root / "web" / "a.css").write_text("/* ふつう */\n", encoding="utf-8")
        rc, out = bare()
        check(rc == 0 and "log-1.md" in out and "実装 1 ファイル" in out, f"宣言した場所を読まない: {out}")
        # 決定を1件も読めない記録が混ざっている（番号で並べた記録）
        (deep / "log-2.md").write_text("137. 2026-12-18 空の状態は出さない\n", encoding="utf-8")
        rc, out = bare()
        check(rc == 2 and "読めない記録があります" in out and "log-2.md（0 件）" in out and "log-1.md（1 件）" in out, f"読めない記録があるのに通した: {rc} {out}")
        (root / "web" / "a.css").write_text("/* 次の決定ではなく、前の決定についての話 */\n", encoding="utf-8")
        (deep / "log-1.md").write_text("## 前の決定についての話\n\n本文\n", encoding="utf-8")
        (deep / "DECISIONS.md").write_text("## 次の決定\n\n**supersedes: 前の決定についての話**\n", encoding="utf-8")
        rc, out = bare()
        check(rc == 1 and "読めない記録もあります" in out, f"違反があるとき、読めない記録を言わない: {out}")
        (deep / "log-2.md").unlink()
        # `build`・`out` という名前のフォルダの実装。git が無視している物だけを飛ばす
        (root / "web" / "a.css").write_text("/* ふつう */\n", encoding="utf-8")
        for name in ("build", "x/out"):
            made = root / "web" / name / "b.ts"
            made.parent.mkdir(parents=True)
            made.write_text("// 前の決定についての話\n", encoding="utf-8")
            check(bare()[0] == 1, f"git の外で、{name} の実装を飛ばした")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            check(bare()[0] == 1, f"git がまだ見ていない {name} の実装を飛ばした")
            (root / ".gitignore").write_text(f"/web/{name}/\n", encoding="utf-8")
            rc, out = bare()
            check(rc == 0 and f"web/{name} の 1 ファイル" in out and "web/node_modules の 1 ファイル" in out, f"飛ばした場所を言わない: {rc} {out}")
            subprocess.run(["git", "add", "-f", str(made)], cwd=root, check=True)
            check(bare()[0] == 1, f"git にある {name} の実装を飛ばした")
            made.unlink()
            (root / ".gitignore").unlink()
        for text in ("{}", '{"files": []}', '{"files": "DECISIONS.md"}', "こわれた", '{"files": ["無い.md"]}', '{"files": ["無い-*.md"]}'):
            conf.write_text(text, encoding="utf-8")
            check(bare()[0] == 2, f"読めない宣言・無い記録を通した: {text}")
        conf.unlink()

        # ─── 移したとき（#222 の追記）
        old = root / "old.md"
        old.write_text("# 決まり\n\n- 2026-01-01 ユーザー確定: 赤にする\n- 青にもする（この行は私の解釈）\n- 緑は未決\n- ただの説明\n\n"
                       "## 帯の色\n\n状態: 取り消し\n", encoding="utf-8")
        (deep / "DECISIONS.md").unlink()
        dec.write_text("## 色\n\n2026-01-01 **ユーザー確定**: 赤にする\n\n## 帯の色\n\n状態: 取り消し\n", encoding="utf-8")
        rc, out = bare("--moved-from", str(old))
        check(rc == 1 and "[解釈] 4行目" in out and "[未決] 5行目" in out and "[決定]" not in out and "落としません）: 1、6 行目" in out,
              f"移したときに落ちた行を言わない: {out}")
        dec.write_text(old.read_text(encoding="utf-8").replace("状態: 取り消し", "本文"), encoding="utf-8")
        old.write_text(old.read_text(encoding="utf-8").replace("状態: 取り消し", "状態: 取り消し\n\n本文"), encoding="utf-8")
        rc, out = bare("--moved-from", str(old))
        check(rc == 1 and "「帯の色」は、前は取り消し済み" in out, f"消えた取り消しの印を言わない: {out}")
        # 行は全部残っていて、取り消しの印だけが別の決定へ移った形
        keep_old, keep_log = old.read_text(encoding="utf-8"), dec.read_text(encoding="utf-8")
        old.write_text("## 帯の色\n\n帯は赤で塗る。\n\n状態: 取り消し\n\n## 字の色\n\n字は黒で書く。\n", encoding="utf-8")
        dec.write_text("## 帯の色\n\n帯は赤で塗る。\n\n## 字の色\n\n字は黒で書く。\n\n状態: 取り消し\n", encoding="utf-8")
        rc, out = bare("--moved-from", str(old))
        check(rc == 1 and "印のある行 0" in out and "「帯の色」は、前は取り消し済み" in out, f"行が残っていれば、移った取り消しの印を通した: {out}")
        old.write_text(keep_old, encoding="utf-8")
        dec.write_text(keep_log, encoding="utf-8")
        dec.write_text(old.read_text(encoding="utf-8"), encoding="utf-8")
        check(bare("--moved-from", str(old))[0] == 0, "そのまま移したのに落ちた")
        old.write_text("\n", encoding="utf-8")
        check(bare("--moved-from", str(old))[0] == 2, "空の記録と照らして通した")
        check(bare("--moved-from", "HEAD:無い.md")[0] == 2, "読めない記録と照らして通した")
    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
