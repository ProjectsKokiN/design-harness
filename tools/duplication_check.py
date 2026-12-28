#!/usr/bin/env python3
"""複数案件に同じ名前で中身の違うファイルがないかを見る（2026-09-02 新設）。

## なぜ要るか

**このハーネスの改良は、いつも「どれかの案件が既に解いていたもの」の回収でした。**

| 解いていた案件 | 回収した日 | 何を |
|---|---|---|
| 5案件の複製 | 2026-08-28 | 検査エンジン（最大515行乖離していた） |
| FlashEnglish | 2026-08-30 | 余白の見張り（`no-raw-edgeinsets`） |
| 案件A | 2026-09-02 | 識別子の規則・べき等検査・単体 component の収集 |

**回収の候補を見つけるのは、毎回手作業でした。** この道具はそれを機械にします。

同じ名前で中身が違うファイルは、次のどれかです。

1. **回収すべき共通の道具**（`figma_freshness.py` が3案件で別物だった）
2. **案件ごとに違って当然のもの**（`gen_colors.py` はデザインシステムが違えば違う）
3. たまたま名前が同じ

1 と 2 を機械では区別できないので、**2 は宣言してもらいます**（`allow` に
`why` と `reviewBy`）。宣言できないものが 1 の候補です。

## 期限なしの許し（2026-12-23）

案件ごとに違って当たり前で、見直しても答えが変わらない物は、期限の代わりに次の2つを書きます。

    {"name": "gen_colors.py", "why": "…", "permanent": true,
     "decidedBy": "2026-12-23 ユーザー確定（原文: 期限をやめて閉じる）",
     "files": ["case-a/design/gen/gen_colors.py", "FlashEnglish/design/gen/gen_colors.py"]}

- `decidedBy` は**誰がいつ決めたか**（日付が要る）。AI が自分の判断で期限を外さないため
- `permanent` も `reviewBy` も無ければ、**書き忘れとして落とします**（期限なしとは読まない）。両方あっても落とします
- `files` は**違うと確かめたファイル**（`案件/パス`）。ここに無い同名のファイルが増えたら、許しは効かず候補に戻ります。
  書いたファイルが無くなっても落とします
- `imports` を書くと、**どのファイルもその部品を import しているときだけ**許します。共通の土台は揃える約束で、残りだけが
  違ってよい物に使います（`export_io.py` の土台は `gen_io`）。揃うまでは候補に出続けます
- 知らない欄は落とします（`import` のような書き間違いで、条件が黙って外れるのを止めるため）
- 名前が当たらなくなった宣言（改名・削除・中身が揃った）は、期限なしでも落とします

## この検査が捕まえないもの

- **名前が違う同じ実装**（`verify.py` と `check_gen.py` が同じ中身、など）。
  名前でしか照合しない
- 中身の similarity（1バイト違えば「違う」と言う）
- 確かめた方法: --self-test（同名で中身が違うと落ちること・宣言で通ること）

## 使い方

    python3 tools/duplication_check.py --config duplication.json

    {
      "roots": ["private:case-a", "~/dev/FlashEnglish", "~/dev/planttalk"],
      "scope": ["design"],
      "suffixes": [".py", ".js", ".mjs", ".sh"],
      "exclude": ["harness/", "__pycache__/", "seeds/"],
      "allow": [
        {"name": "gen_colors.py", "why": "デザインシステムごとに色の構造が違う",
         "reviewBy": "2026-12-31"}
      ]
    }
"""

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _private
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def is_date(s) -> bool:
    """暦に在る YYYY-MM-DD か（2026-02-31 は違う）。"""
    if not DATE_RX.match(str(s)):
        return False
    try:
        date.fromisoformat(str(s))
    except ValueError:
        return False
    return True


def permanent_problem(e):
    """期限なしの許しとして読めるか。None = 読める / 文 = 読めない理由。`issue_sync.py` も同じ判定を使う。"""
    if e.get("permanent") is not True:
        return "permanent は true だけです（期限なしにしないなら欄ごと消し、reviewBy を書いてください）"
    if any(e.get(k) for k in ("reviewBy", "expires")):
        return "permanent と期限の両方があります。どちらか片方にしてください"
    by = e.get("decidedBy")
    if not isinstance(by, str) or len(by) < 16 or not any(is_date(d) for d in re.findall(r"\d{4}-\d{2}-\d{2}", by)):
        return "permanent には decidedBy が要ります（いつ・誰が期限なしと決めたか。日付 YYYY-MM-DD を含める）"
    return None


#: 宣言に書いてよい欄。**知らない欄は落とす**（書き間違えた条件は、黙って効かない）
KEYS = {"name", "why", "reviewBy", "permanent", "decidedBy", "issue", "files", "imports"}


def scope_problems(e):
    """`files`・`imports` の書き方の問題。期限なしの許しには `files` が要る。"""
    out = [f"知らない欄です: {k}" for k in sorted(set(e) - KEYS)]
    files = e.get("files")
    if "files" in e or "permanent" in e:
        if (not isinstance(files, list) or len(files) < 2 or len(set(map(str, files))) != len(files)
                or not all(isinstance(f, str) and f.endswith("/" + str(e.get("name"))) for f in files)):
            out.append("files が要ります（違うと確かめたファイルを「案件/パス」で2つ以上。名前は name と同じ）")
    if "imports" in e and not (isinstance(e["imports"], str) and e["imports"].isidentifier()):
        out.append("imports は部品の名前を1つだけ書いてください")
    return out


def outside(e, hits, texts):
    """許しが効かない理由の一覧（空なら効く）。hits は同名のファイルの全部。"""
    out = []
    if "files" in e:
        out += [f"許しの files に無いファイルです: {p}/{rel}" for p, _, _, rel in hits if f"{p}/{rel}" not in e["files"]]
    if "imports" in e:
        rx = re.compile(rf"^\s*(?:import|from)\s+{re.escape(e['imports'])}\b", re.M)
        out += [f"共通の土台（{e['imports']}）を読んでいません: {p}/{rel}" for p, _, _, rel in hits
                if not rx.search(texts[f"{p}/{rel}"])]
    return out


def places(roots):
    """`{案件の名前: 置き場}` と、置き場の分からない仮の名前。

    公開しない案件は、`roots` に `private:case-a` と仮の名前で書く。実在の置き場は、リポジトリの外の一覧
    （`tools/_private.py`）から読む。読めないときは、手元に無い案件と同じ扱いにして、**そう言う**。
    """
    out, lost, alias = {}, [], None
    for r in roots:
        if not str(r).startswith("private:"):
            p = Path(r).expanduser()
            out[p.name] = p
            continue
        n = r[len("private:"):]
        if alias is None:
            try:
                alias = _private.load()[1]
            except _private.Unreadable:
                alias = {}
        if n not in alias:
            lost.append(n)
        out[n] = alias.get(n) or Path("/nonexistent") / n
    return out, lost


def scan(by_name, scope, suffixes, exclude):
    """name → [(案件, 大きさ, ハッシュ)] を返す。"""
    seen = {}
    for proj, root in by_name.items():
        if not root.exists():
            continue
        for sub in scope:
            base = root / sub
            if not base.exists():
                continue
            for f in sorted(base.rglob("*")):
                if not f.is_file() or f.suffix not in suffixes:
                    continue
                rel = f.relative_to(root).as_posix()
                if any(x in rel for x in exclude):
                    continue
                seen.setdefault(f.name, []).append(
                    (proj, f.stat().st_size,
                     hashlib.sha256(f.read_bytes()).hexdigest()[:8], rel))
    return seen


def main(argv=None):
    ap = argparse.ArgumentParser(description="案件をまたぐ複製を見つける")
    ap.add_argument("--config", type=Path)
    ap.add_argument("--today", help="期限の判定に使う日（試験用）")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.config:
        ap.error("--config が要ります（--self-test を除く）")

    try:
        conf = json.loads(args.config.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"設定が読めません: {args.config}: {e}", file=sys.stderr)
        return 2

    from datetime import datetime, timezone
    today = args.today or datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")

    roots = conf.get("roots") or []
    if len(roots) < 2:
        print("roots が2つ未満です。**案件をまたがないと複製は見つかりません。**",
              file=sys.stderr)
        return 2

    allow, problems, used, blocked = {}, [], set(), {}
    for i, e in enumerate(conf.get("allow", [])):
        where = f"allow[{i}]"
        why, review = e.get("why"), e.get("reviewBy")
        if not e.get("name"):
            problems.append(f"{where}: name が要ります")
            continue
        if not why or len(str(why)) < 8:
            problems.append(f"{where}: why が要ります（なぜ案件ごとに違ってよいのか。8文字以上）")
        if e["name"] in allow:
            problems.append(f"{where}: {e['name']} の宣言が2つあります。1つにまとめてください")
        bad_scope = scope_problems(e)
        problems += [f"{where}: {b}（{e['name']}）" for b in bad_scope]
        if bad_scope:
            blocked[e["name"]] = bad_scope
        if "permanent" in e:
            bad = permanent_problem(e)
            if bad:
                problems.append(f"{where}: {bad}（{e['name']}）")
        elif not review or not is_date(review):
            problems.append(f"{where}: reviewBy が要ります（YYYY-MM-DD）。**書き忘れを期限なしとは読みません**。"
                            f"期限なしにするなら permanent と decidedBy を書いてください（{e['name']}）")
        elif str(review) < today:
            problems.append(f"{where}: reviewBy {review} を過ぎています（{e['name']}）。"
                            f"まだ案件ごとに違ってよいか、見直してください")
        allow[e["name"]] = e

    by_name, lost = places(roots)
    if lost:
        print(f"置き場が分からないので、見ていない案件: {'、'.join(lost)}（tools/_private.py の一覧に alias: を書くと見ます）")
    seen = scan(by_name, conf.get("scope") or ["design"],
                tuple(conf.get("suffixes") or [".py", ".js", ".mjs", ".sh"]),
                conf.get("exclude") or ["harness/", "__pycache__/"])
    if not seen:
        print("走査したファイルが0件です。**複製が無いのではなく、見ていません。**\n"
              f"  roots と scope を確かめてください: {roots} / {conf.get('scope')}",
              file=sys.stderr)
        return 2

    candidates = []
    for name, hits in sorted(seen.items()):
        if len(hits) < 2:
            continue
        if len({h for _, _, h, _ in hits}) == 1:
            continue                      # 同名・同内容は複製だが乖離していない
        why_not = []
        if name in allow:
            used.add(name)
            texts = {f"{p}/{rel}": path.read_text(encoding="utf-8", errors="replace")
                     for (p, _, _, rel), path in ((h, by_name[h[0]] / h[3]) for h in hits)}
            why_not = blocked.get(name) or outside(allow[name], hits, texts)
            # 案件ごと手元に無いときは言わない（機体によって、置いてある案件が違う）
            away = {n for n, d in by_name.items() if not d.exists()}
            gone = [f for f in allow[name].get("files") or [] if f not in texts and f.split("/")[0] not in away] \
                if name not in blocked else []
            if gone:
                problems.append(f"{name}: 許しの files に書いたファイルがありません: {'、'.join(gone)}。"
                                "消すか、いまの場所に直してください")
            if not why_not:
                continue
        candidates.append((name, hits, why_not))

    n_files = sum(len(v) for v in seen.values())
    print(f"案件をまたぐ複製: {len(roots)}案件 / {n_files}ファイルを走査 / "
          f"同名{len([k for k,v in seen.items() if len(v)>1])}種 / "
          f"宣言{len(allow)}件（うち期限なし {sum('permanent' in e for e in allow.values())}件）")

    # **当たらなかった宣言**（2026-09-06・#81）。鍵が実体を指さなくなっても
    # 逆向き（宣言だけ残る）は無音で、赤くならずに残る
    fossils = sorted(set(allow) - used)
    if fossils:
        problems.append("当たらなくなった例外（allow.name）の宣言が "
                        f"{len(fossils)} 件あります:\n      "
                        + "\n      ".join(fossils)
                        + "\n      **鍵が実体を指していません**（改名・削除で古くなった"
                          "宣言は赤くならずに残ります・#81）。消すか、いまの名前に直してください")

    if candidates:
        print(f"\n**同名で中身が違うファイルが {len(candidates)} 種あります。**"
              f" 回収の候補です:")
        for name, hits, why_not in candidates:
            spread = max(s for _, s, _, _ in hits) / max(
                min(s for _, s, _, _ in hits), 1)
            mark = "  ← **大きさが{:.0f}倍違います**".format(spread) if spread >= 2 else ""
            print(f"  - {name}{mark}")
            for proj, size, _, rel in hits:
                print(f"      {proj:<18} {size:>7}B  {rel}")
            for w in why_not:
                print(f"      許しの宣言はありますが、効きません: {w}")
        print("\n  共有すべきものは design-harness へ回収してください。"
              "案件ごとに違ってよいものは allow に why と reviewBy を書いてください"
              "（**宣言できないものが回収の候補です**）。")

    if problems:
        print(f"\n宣言に問題があります:", file=sys.stderr)
        for m in problems:
            print(f"  - {m}", file=sys.stderr)
        return 1
    if candidates:
        return 1
    print("  OK: 同名で中身の違うファイルはありません。")
    return 0


def self_test():
    import tempfile
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            print(f"self-test NG: {msg}"); ok = False

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        for p in ("projA", "projB"):
            (base / p / "design").mkdir(parents=True)
        (base / "projA" / "design" / "same.py").write_text("X", encoding="utf-8")
        (base / "projB" / "design" / "same.py").write_text("X", encoding="utf-8")

        def cfg(**extra):
            d = {"roots": [str(base / "projA"), str(base / "projB")],
                 "scope": ["design"]}
            d.update(extra)
            (base / "c.json").write_text(json.dumps(d), encoding="utf-8")
            return ["--config", str(base / "c.json"), "--today", "2026-09-02"]

        check(main(cfg()) == 0, "同名・同内容で落ちた")

        # 同名で中身が違う → 落ちる（この道具の本題）
        (base / "projB" / "design" / "same.py").write_text("Y" * 500, encoding="utf-8")
        check(main(cfg()) == 1, "同名で中身が違うのに通した")

        # 宣言すれば通る
        check(main(cfg(allow=[{"name": "same.py", "why": "案件ごとに違ってよい理由",
                               "reviewBy": "2099-12-31"}])) == 0,
              "正しい宣言で落ちた")
        # why が無い宣言は落ちる
        check(main(cfg(allow=[{"name": "same.py"}])) == 1, "why の無い宣言を通した")
        # **当たらなくなった宣言は落とす**（#81）。改名・削除で鍵が実体を指さなくなっても
        # 逆向き（宣言だけ残る）は無音だった
        check(main(cfg(allow=[{"name": "same.py", "why": "案件ごとに違ってよい理由",
                               "reviewBy": "2099-01-01"},
                              {"name": "gone.py", "why": "もう無いファイル",
                               "reviewBy": "2099-01-01"}])) == 1,
              "**当たらなくなった例外の宣言を通した**")
        # 期限切れ
        check(main(cfg(allow=[{"name": "same.py", "why": "案件ごとに違ってよい理由",
                               "reviewBy": "2020-01-01"}])) == 1,
              "期限切れの宣言を通した")

        # **期限なしの許し**（2026-12-23）。書き忘れ・半端な書き方は、期限なしとして通さない
        base_e = {"name": "same.py", "why": "案件ごとに違ってよい理由"}
        by = "2026-12-23 ユーザー確定（原文: 期限をやめて閉じる）"
        both = ["projA/design/same.py", "projB/design/same.py"]
        good = {**base_e, "permanent": True, "decidedBy": by, "files": both}
        check(main(cfg(allow=[good])) == 0, "正しい期限なしの宣言で落ちた")
        check(main([*cfg(allow=[good])[:2], "--today", "2099-01-01"]) == 0, "期限なしの宣言が、日がたつと落ちた")
        for label, e in (
                ("期限の書き忘れ", base_e), ("空の期限", {**base_e, "reviewBy": ""}), ("null の期限", {**base_e, "reviewBy": None}),
                ("暦に無い期限", {**base_e, "reviewBy": "2099-02-31"}), ("決めた人だけ", {**base_e, "decidedBy": by}),
                ("決めた人の無い期限なし", {**base_e, "permanent": True}),
                ("日付の無い decidedBy", {**good, "decidedBy": "ユーザーが会話の中で確定しました"}),
                ("日付だけの decidedBy", {**good, "decidedBy": "2026-12-23"}),
                ("文字の true", {**good, "permanent": "true"}), ("数の 1", {**good, "permanent": 1}),
                ("false", {**good, "permanent": False}), ("null", {**good, "permanent": None}),
                ("ファイルの無い期限なし", {k: v for k, v in good.items() if k != "files"}),
                ("1つだけの files", {**good, "files": both[:1]}), ("文字の files", {**good, "files": "projA/design/same.py"}),
                ("別の名前の files", {**good, "files": [both[0], "projB/design/other.py"]}),
                ("書き間違えた欄", {**good, "import": "base"}), ("空の imports", {**good, "imports": ""}),
                ("期限と両方", {**good, "reviewBy": "2099-12-31"}), ("理由の無い期限なし", {**good, "why": ""})):
            check(main(cfg(allow=[e])) == 1, f"**{label}を期限なしとして通した**")
        check(main(cfg(allow=[good, {**good, "name": "gone.py", "files": ["projA/gone.py", "projB/gone.py"]}])) == 1,
              "当たらなくなった期限なしの宣言を通した")
        check(main(cfg(allow=[{**good, "files": [*both, "projZ/design/same.py"]}],
                       roots=[*(str(base / n) for n in ("projA", "projB", "projZ"))])) == 0, "手元に無い案件のことで落ちた")
        check(main(cfg(allow=[good, good])) == 1, "同じ名前の宣言が2つあるのに通した")
        check(main(cfg(allow=[{**good, "files": [*both, "projC/design/same.py"]}])) == 1, "無いファイルを書いた許しを通した")

        # **許しは、書いたファイルだけに効く。**別の案件・別の場所に同名の違いが増えたら候補に戻る
        (base / "projC" / "design").mkdir(parents=True)
        three = [str(base / n) for n in ("projA", "projB", "projC")]
        for where in ("projC/design", "projB/design/sub"):
            (base / where).mkdir(exist_ok=True)
            f = base / where / "same.py"
            f.write_text("Z", encoding="utf-8")
            check(main(cfg(allow=[good], roots=three)) == 1, f"**確かめていない {where} の同名の違いまで通した**")
            f.unlink()
        check(main(cfg(allow=[good], roots=three)) == 0, "同名が増えていないのに落ちた")

        # `imports`: 土台を読むまでは許さない（コメントに名前があるだけでは、読んだことにしない）
        based = {**good, "imports": "base_io"}
        a, b = (base / f for f in both)
        a.write_text("import base_io\nA = 1\n", encoding="utf-8")
        for text, want in (("B = 1\n", 1), ("# import base_io はまだ\nB = 1\n", 1), ("import base_io2\n", 1),
                           ("from base_io import load\nB = 1\n", 0)):
            b.write_text(text, encoding="utf-8")
            check(main(cfg(allow=[based])) == want, f"土台の条件の判定が違う: {text!r}")

        # **仮の名前で書いた案件**（2026-12-28）: 置き場は外の一覧から読む。読めなければ、見ていないと言う
        import contextlib, io, os
        keep = {k: os.environ.pop(k, None) for k in (_private.ENV, _private.ENV_FILE)}
        os.environ[_private.ENV_FILE] = str(base / "none.txt")
        def said(**kw):
            o = io.StringIO()
            with contextlib.redirect_stdout(o):
                rc = main(cfg(**kw))
            return rc, o.getvalue()
        a.write_text("A = 1\n", encoding="utf-8")
        pr = {"roots": ["private:case-z", str(base / "projB")]}
        alias = {**good, "files": ["case-z/design/same.py", both[1]]}
        rc, out = said(**pr)
        check(rc == 0 and "見ていない案件: case-z" in out, f"置き場が分からない案件を、黙って飛ばした: {rc}")
        os.environ[_private.ENV] = f"zorbify\nalias:case-z={base / 'projA'}\n"
        rc, out = said(**pr)
        check(rc == 1 and "case-z" in out and "projA" not in out, f"仮の名前の案件を見ていない・実の名前を出した: {rc}")
        check(said(**pr, allow=[alias])[0] == 0, "仮の名前で書いた許しが効かない")
        for k, v in keep.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

        # 走査が空振り → 落ちる
        check(main(cfg(scope=["no_such_dir"])) == 2, "空振りなのに通した")
        # roots が1つ → 落ちる
        d = {"roots": [str(base / "projA")], "scope": ["design"]}
        (base / "c.json").write_text(json.dumps(d), encoding="utf-8")
        check(main(["--config", str(base / "c.json")]) == 2, "roots 1つで通した")

    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
