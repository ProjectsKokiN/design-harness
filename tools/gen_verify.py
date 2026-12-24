#!/usr/bin/env python3
"""生成し直して差分が出たら落ちる（べき等性の検査）。**共有の正本**。

2026-09-02 に aub-familywalk の `design/gen/verify.py` から回収した。
それまで案件ごとの複製で、**3案件のうち1件しか台帳（generators.json）を
持っていなかった**（aub 9本＋台帳／FlashEnglish 8本・台帳なし／planttalk 0本）。

## なぜ要るか

**生成器を通さず生成物を手で直すと、ここで止まる。** 手直しが黙って残ると、
次に生成し直したときに消えて原因が分からなくなる。

さらに `impl_coverage_check` の `generated_by` は、それまで
**ディレクトリが在るかしか見ていなかった**——`design/gen/` という空の
ディレクトリがあるだけでトークン網羅の検査が全部消えていた。確かめて
いなかったのは3つ:

  1. 生成器が**回されたか**
  2. 生成物が**いまの書き出しと一致するか**
  3. 生成器の**入力が書き出しか**（`gen_input_check.py` の担当）

この道具が 1 と 2 を見る。

## 台帳（generators.json）が唯一の正

    {
      "generators": [
        {"file": "gen_colors.py", "out": "lib/theme/tokens/colors.g.dart",
         "in": "variables.json", "idempotent": true,
         "covers": ["variables:ColorPrimitive", "variables:ColorSemantic"]}
      ]
    }

書ける物（#241）:

| 欄 | 意味 |
|---|---|
| `file` | 台帳と同じフォルダの名前（`gen_*`）。**別の置き場の道具**（取得・変換など）は、案件の一番上からのパス（`scripts/gen-notes.py`） |
| `out`・`outs` | 出す物。いくつあっても、全部を見る |
| `args` | 渡す引数（文字列の配列） |
| `needs` | 要る原本（`path:原本/本文.pdf::直し方`・`envpath:PDF_DIR` など。段の `needs` と同じ書き方） |
| `idempotent` | false なら、出力の違いを見ない（**見ていない物として毎回出す**） |
| `scratch` | 一時フォルダや個人のフォルダのパスを書いてよい理由 |

**ここに手書きで並べない。** aub の 2026-08-29 の作り直し前、一覧が3か所にあって
足し忘れが起きた。台帳とディスクの**両方向**を突き合わせる:

  - 台帳に載っていない生成器 → **載せないと誰も回さず、生成物だけが古くなる**
  - 台帳にあるのに実在しない生成器 → 綴りか削除

## 落とすもの（#241）

- 回しても、出す物を**書かない**（前からあるファイルのまま「変化なし」と言わない）
- 出した物が、取り込み済みの物と違う・**2回目で変わる**（自分の出力を読んで足していく作り）
- 台帳に書いていない、git にあるファイルを変える
- 出した物は git にあるのに、生成器か、生成器が読む隣の部品が git に無い
- 生成器が一時フォルダ・個人のフォルダのパスを読み書きする

原本（`needs`）が無い機体では回さず、「一致を確かめていない」と名前を出して **2** で終わります。

## この検査が捕まえないもの

- 台帳に載っていない、`gen_*` ではない道具（別の置き場の物は、台帳に書いた分だけ見る）
- 環境変数や引数で渡された一時フォルダ（コードにパスが書いていない。`Path.home()`・`expanduser`・`$HOME`・シェルの `~/`・
  `tempfile.gettempdir()`・`os.tmpdir()` は見ます。その場で作って消す `mkdtemp`・`TemporaryDirectory` は落としません）
- 前の自分の出力を読んで、足さずに書き直すだけの生成器（原本が無くても「変化なし」になる。要る原本を `needs` に書くと「未実施」になります）
- 生成器のロジックの誤り（べき等でも間違った値を作れる）。それは
  `token_coverage_check` と照合テストの領域
- 生成器の入力が書き出しかどうか（`gen_input_check.py` の担当）
- 確かめた方法: --self-test（生成物を手で直したら落ちること・生成器が
  何も書かなくても落ちること・台帳とディスクのズレで落ちること）

## 使い方（案件のルートで）

    python3 design/harness/tools/gen_verify.py [--manifest design/gen/generators.json]
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
from stage_run import check_needs, parse_need

#: 一時フォルダと、個人のフォルダ。**ほかの回・ほかの機体には無い**
SCRATCH = re.compile(r"(?<![\w.])(?:/private)?/tmp/|/var/folders/|scratchpad|(?<![\w.])/(?:Users|home)/[^/\s\"']+/|[A-Za-z]:[\\\\/]+Users[\\\\/]", re.I)
#: パスの字を書かずに、個人のフォルダ・一時フォルダを指す書き方
HOMES = re.compile(r"\bPath\.home\(|\bexpanduser\(|\$\{?(?:HOME|TMPDIR|USERPROFILE)\b|\b(?:HOME|USERPROFILE|TMPDIR)[\"']\s*[\])]|\benv\.(?:HOME|USERPROFILE|TMPDIR)\b"
                   r"|\bgettempdir\w*\(|\bos\.(?:homedir|tmpdir)\(|(?<![\w.])(?:homedir|tmpdir)\(\)|\bsystemTemp\b|\bNS(?:TemporaryDirectory|HomeDirectory)\b|\btemporaryDirectory\b|\bhomeDirectoryForCurrentUser\b")
#: その回だけの置き場を作る書き方。前の回の物を読まない
TILDE = re.compile(r"(?:^|[\s=\"'(:])~/")      # シェルだけ。ほかの言語の `~/` は、案内の文に書いてあるだけで開かれない
FRESH = re.compile(r"mkdtemp|mkstemp|TemporaryDirectory\(|TemporaryFile\(|createTemp")
MARK_NS = 1_000_000_000            # 書いたかを見る印（1970年の時刻）。生成器が書けば、必ず変わる


def _restore(path, before):
    """実体を元に戻す。**この道具は作業ツリーを変えない**（#5）。"""
    try:
        if before is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(before)
    except OSError:
        pass


def outs_of(g):
    """出す物を全部。`out`（1つ）と `outs`（配列）のどちらに書いてもよい。"""
    return list(dict.fromkeys([*([g["out"]] if g.get("out") else []), *g.get("outs", [])]))


def shape_error(g):
    """台帳の1件の書き方の誤り。"""
    def words(v):
        return isinstance(v, list) and all(isinstance(x, str) and x for x in v)
    if not isinstance(g, dict) or not isinstance(g.get("file"), str) or not g["file"]:
        return "file（生成器）がありません"
    if not isinstance(g.get("out", ""), str) or not words(g.get("outs", [])) or not outs_of(g):
        return "out か outs（出す物のパス）がありません"
    if not words(g.get("args", [])):
        return "args は、文字列の配列で書きます"
    if not words(g.get("needs", [])) or not all(parse_need(n) for n in g.get("needs", [])):
        return "needs は、`path:原本/本文.pdf::直し方` の形の配列で書きます"
    if "scratch" in g and not (isinstance(g["scratch"], str) and g["scratch"].strip()):
        return "scratch には、理由を書きます"
    return None


def git(root, *args):
    """git の答え（NUL 区切りの一覧）。git の作業ツリーでなければ None。"""
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    return [x for x in r.stdout.decode("utf-8", "replace").split("\0") if x] if r.returncode == 0 else None


def tracked_state(root):
    """git にある物のうち、いま変わっているファイルと、その中身。"""
    names = git(root, "diff", "--name-only", "--relative", "-z")
    return None if names is None else {n: _read(root / n) for n in names}


def _read(path):
    return path.read_bytes() if path.is_file() else None


def source_errors(root, path, g):
    """生成器そのものの問題（git に無い・一時フォルダを読む）。(違反, 注意)"""
    errs, says = [], []
    code = path.read_text(encoding="utf-8", errors="replace")
    tracked, new = git(root, "ls-files", "-z"), git(root, "ls-files", "-o", "-z")
    parts = [(path, code)]
    if tracked is not None:
        tracked, new = set(tracked), set(new or [])
        rel = Path(os.path.relpath(path, root)).as_posix()
        near = [n for n in new if (root / n).parent == path.parent and n != rel and Path(n).suffix == path.suffix
                and re.search(rf"(?<![\w-]){re.escape(Path(n).stem)}(?![\w-])", code)]
        absent = ([rel] if rel not in tracked else []) + sorted(near)
        shown = [o for o in outs_of(g) if o in tracked]
        if absent and shown:
            errs.append(f"{'・'.join(shown)} は git にあるのに、作る側が git にありません: {'・'.join(absent)}")
        elif absent:
            says.append(f"まだ git にありません: {'・'.join(absent)}（出す物も、まだです）")
        parts += [(q, q.read_text(encoding="utf-8", errors="replace")) for q in sorted(path.parent.glob("*" + path.suffix))
                  if q != path and re.search(rf"(?<![\w-]){re.escape(q.stem)}(?![\w-])", code)]
    hits = [f"{q.name}:{i} {line.strip()[:70]}" for q, text in parts for i, line in enumerate(text.splitlines(), 1)
            if (SCRATCH.search(line) or HOMES.search(line) and not FRESH.search(line)
                or q.suffix == ".sh" and TILDE.search(line)) and not line.strip().startswith(("#", "//", "*", "/*"))]
    if hits and "scratch" not in g:
        errs.append("一時フォルダか個人のフォルダのパスを書いています（ほかの回・ほかの機体では回せません）: " + " / ".join(hits))
    elif hits:
        says.append(f"一時フォルダか個人のフォルダのパス {len(hits)} 件を認めました — {g['scratch']}")
    elif "scratch" in g:
        errs.append("scratch の理由がありますが、当たるパスはもうありません。消してください")
    return errs, says


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成し直して差分が出たら落ちる")
    ap.add_argument("--manifest", type=Path,
                    default=Path("design/gen/generators.json"))
    ap.add_argument("--root", type=Path,
                    help="案件のルート（既定: 台帳の親の親の親）")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()

    if not args.manifest.exists():
        print(f"生成器の台帳がありません: {args.manifest}\n"
              f"  **生成器の一覧が1か所に無い状態です。** 一覧が複数あると、"
              f"足し忘れた生成器を誰も回さず、生成物だけが古くなります。\n"
              f"  書式は design/harness/tools/gen_verify.py の冒頭を参照してください。",
              file=sys.stderr)
        return 2

    here = args.manifest.resolve().parent
    root = args.root.resolve() if args.root else here.parent.parent
    try:
        gens = json.loads(args.manifest.read_text(encoding="utf-8"))["generators"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
        print(f"台帳が読めません: {args.manifest}: {e}", file=sys.stderr)
        return 2

    if not gens:
        print(f"台帳に生成器が1つもありません: {args.manifest}\n"
              f"  **『差分なし』は『何も生成していない』という意味になります。**",
              file=sys.stderr)
        return 1
    odd = [f"{g.get('file') if isinstance(g, dict) else g}: {e}" for g in gens if (e := shape_error(g))]
    if odd:
        print(f"台帳の書き方が違います: {args.manifest}\n  " + "\n  ".join(odd), file=sys.stderr)
        return 2

    on_disk = {p.name for p in here.glob("gen_*.py")} | {p.name for p in here.glob("gen_*.dart")} \
        | {p.name for p in here.glob("gen_*.mjs")} | {p.name for p in here.glob("gen_*.js")} \
        | {p.name for p in here.glob("gen_*.swift")}
    far = [g["file"] for g in gens if "/" in g["file"]]      # 別の置き場の道具
    gone = [f for f in far if not (root / f).is_file()]
    if gone:
        print(f"[NG] 台帳にあるのに実在しない道具: {gone}（{root} からのパスで書きます）", file=sys.stderr)
        return 1
    listed = {g["file"] for g in gens} - set(far)
    if on_disk - listed:
        print(f"[NG] 台帳に載っていない生成器があります: {sorted(on_disk - listed)}\n"
              f"  {args.manifest} に足してください。"
              f"**載せないと誰も回さず、生成物だけが古くなります。**", file=sys.stderr)
        return 1
    if listed - on_disk:
        # **探索の規則を文言に書く**（2026-09-04・#33）。
        # qnd-database で `gen-tokens.py`（ハイフン）を載せて落ち続けたが、
        # 「アンダースコアで始める」はコードを読むまで分からなかった。
        missing = sorted(listed - on_disk)
        hint = ""
        for name in missing:
            if (here / name).exists():
                hint = (f"\n  **{name} は実在します。** ただしこの道具が探すのは"
                        f" `gen_*.py` / `gen_*.dart` / `gen_*.swift` / `gen_*.mjs` / `gen_*.js` で、"
                        f"\n  **アンダースコアで始まる名前**だけです"
                        f"（`gen-tokens.py` のようなハイフンは拾いません）。"
                        f"\n  生成器の名前を `gen_` で始めてください。")
                break
        print(f"[NG] 台帳にあるのに実在しない生成器: {missing}\n"
              f"  この道具が探す形: `gen_*.py` / `gen_*.dart` / `gen_*.swift` / `gen_*.mjs` /"
              f" `gen_*.js`（{here} の中）{hint}", file=sys.stderr)
        return 1

    failed, checked, free, waiting = [], 0, [], []

    def ng(name, msg):
        print(f"[NG] {name}{msg}", file=sys.stderr)
        failed.append(name)

    for g in gens:
        name, outs = g["file"], [root / o for o in outs_of(g)]
        path = root / name if "/" in name else here / name
        errs, says = source_errors(root, path, g)
        for e in errs:
            ng(name, f" — {e}")
        for w in says:
            print(f"  注意: {name} — {w}")
        lack = check_needs([_from(root, parse_need(n)) for n in g.get("needs", [])])
        if lack:
            waiting += outs_of(g)
            print(f"  **未実施**: {name}（{'・'.join(outs_of(g))} が、生成し直した物と同じかを確かめていません）\n"
                  + "\n".join(f"    {n['value']} が{n['why']}" + (f" → {n['how']}" if n["how"] else "") for n in lack))
            continue
        # **バイトで読む**（2026-09-04・#2）。テキストで読んでいたので、PNG などの
        # binary を出す生成器は台帳に載せると UnicodeDecodeError で落ちた。
        # **載せられないものは、べき等の検査から漏れる。**
        before = [_read(o) for o in outs]
        around = tracked_state(root)
        # **実体を元に戻す**（2026-09-04・#5）。この道具は「生成し直すと変わるか」を
        # 見るだけで、**作業ツリーを変えてよいわけではない。**
        try:
            bad = regenerate(_command(path) + g.get("args", []), root, outs, before, g.get("idempotent", True) is not False)
        finally:
            for o, b in zip(outs, before):
                _restore(o, b)
        after = tracked_state(root)
        others = [n for n in (after or {}) if after[n] != (around or {}).get(n, _MISSING) and root / n not in outs]
        if others:
            ng(name, f" が、台帳に書いていないファイルを変えました: {'・'.join(others)}\n"
                     f"  出す物なら outs に足してください。**変わったままにしてあります**（元の中身を持っていないため）。")
        for o, msg in bad:
            ng(name if o is None else os.path.relpath(o, root), msg)
        if bad:
            continue
        checked += len(outs)
        for o, b in zip(outs_of(g), before):
            if g.get("idempotent", True) is False:
                free.append(o)
                print(f"  変わってよい: {o}")
            else:
                print(f"  {'新規' if b is None else '変化なし'}: {o}")

    if free:
        print(f"\n出力の違いを見ていない物が {len(free)} 件あります（idempotent: false）: {'・'.join(free)}")
    if waiting:
        print(f"\n**一致を確かめていない物が {len(waiting)} 件あります**（原本がありません）: {'・'.join(waiting)}", file=sys.stderr)
    if failed:
        print(f"\n検査: 落ちました（{len(failed)} 件）", file=sys.stderr)
        return 1
    if waiting:
        return 2
    print(f"\n検査: 通った（生成物 {checked} ファイルが変わらない）")
    return 0


_MISSING = object()


def _from(root, need):
    """相対パスは、案件の一番上から見る。"""
    kind, value, how = need
    return (kind, str(root / value), how) if kind in ("path", "dir", "submodule") else need


def regenerate(cmd, root, outs, before, same):
    """2回続けて回して、書いたか・変わらないかを見る。返り値は（出す物, 何が悪いか）の並び。

    **書いたかどうかは、ファイルの時刻に印を付けて見る。**中身だけを比べると、何も書かない生成器が
    「変化なし」で通る。印のままの物は、消してからもう一度回す（同じ中身なら書かない作りを、落とさないため）。
    """
    def run():
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=root)
        return None if r.returncode == 0 else [(None, f" が落ちました:\n{r.stdout}{r.stderr}")]

    for o in outs:
        if o.exists():
            os.utime(o, ns=(MARK_NS, MARK_NS))
    if err := run():
        return err
    first = [_read(o) for o in outs]
    idle = [o for o in outs if o.exists() and o.stat().st_mtime_ns == MARK_NS]
    if idle:
        for o in idle:
            o.unlink()
        if err := run():
            return err
        first = [_read(o) for o in outs]
    none = [(o, " ができません。**生成器が何も書いていません。**") for o, f in zip(outs, first) if f is None]
    if none or not same:
        return none
    moved = [(o, " が生成し直しで変わりました。\n"
                 "  次のどちらかです。**原因はこの道具には分かりません。**\n"
                 "    - 生成器を通さず手で直した\n"
                 "    - 生成器が**機体をまたいで同じバイト列を出さない**（改行・並び順・時刻・浮動小数）\n"
                 "  前者なら生成器を回して差分をコミットし、後者なら生成器を直してください\n"
                 '  （出力が機体で変わってよいなら台帳に "idempotent": false）。')
             for o, b, f in zip(outs, before, first) if b is not None and b != f]
    if moved:
        return moved
    if err := run():
        return err
    return [(o, " が、**2回目で変わりました**。\n  自分の出力を読んで足している・時刻や乱数が入っている、のどちらかです。生成器を直してください。")
            for o, f in zip(outs, first) if _read(o) != f]


def _command(path):
    """拡張子から回し方を決める。Flutter では Dart の生成器が自然。"""
    if path.suffix == ".py":
        return [sys.executable, str(path)]
    if path.suffix == ".dart":
        return ["dart", "run", str(path)]
    if path.suffix == ".swift":
        # **`swift <ファイル>` で走る**（Xcode は要らない。Command Line Tools で足りる）
        return ["swift", str(path)]
    if path.suffix in (".mjs", ".js"):
        return ["node", str(path)]
    return [str(path)]


def self_test():
    import tempfile, os
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            print(f"self-test NG: {msg}"); ok = False

    from _gitenv import isolate
    isolate()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        gen = root / "design" / "gen"
        gen.mkdir(parents=True)
        (root / "out").mkdir()

        def writer(name, body):
            (gen / name).write_text(body, encoding="utf-8")

        def manifest(entries):
            (gen / "generators.json").write_text(
                json.dumps({"generators": entries}), encoding="utf-8")
            return ["--manifest", str(gen / "generators.json"), "--root", str(root)]

        writer("gen_a.py", "from pathlib import Path\n"
                           "Path('out/a.txt').write_text('X')\n")
        argv = manifest([{"file": "gen_a.py", "out": "out/a.txt"}])
        check(main(argv) == 0, "べき等なのに落ちた")

        # 生成物を手で直したら落ちる（この道具の本題）
        (root / "out" / "a.txt").write_text("手で直した", encoding="utf-8")
        check(main(argv) == 1, "手で直したのに落ちなかった")

        # **生成器が何も書かなくても落ちる**（2026-09-02 に塞いだ穴）
        writer("gen_a.py", "pass\n")
        (root / "out" / "a.txt").unlink()
        check(main(argv) == 1, "生成器が何も書かないのに通した")

        writer("gen_a.py", "from pathlib import Path\n"
                           "Path('out/a.txt').write_text('X')\n")
        check(main(argv) == 0, "戻したのに落ちた")

        # 台帳に載っていない生成器
        writer("gen_b.py", "pass\n")
        check(main(argv) == 1, "台帳に載っていない生成器を通した")
        (gen / "gen_b.py").unlink()

        # 台帳にあるのに実在しない
        check(main(manifest([{"file": "gen_a.py", "out": "out/a.txt"},
                             {"file": "gen_missing.py", "out": "out/b.txt"}])) == 1,
              "実在しない生成器を通した")

        # 台帳が空（空振り）
        check(main(manifest([])) == 1, "台帳が空なのに通した")

        # 生成器が落ちる
        argv = manifest([{"file": "gen_a.py", "out": "out/a.txt"}])
        writer("gen_a.py", "raise SystemExit(3)\n")
        check(main(argv) == 1, "生成器が落ちたのに通した")

        # 台帳が無い
        (gen / "generators.json").unlink()
        check(main(argv) == 2, "台帳が無いのに通した")

    # ─── #2 binary / #5 実体を戻す / #33 名前の規則 ────────────────
    import tempfile as _tf
    import contextlib as _ctx
    import io as _io
    with _tf.TemporaryDirectory() as td:
        root = Path(td)
        gen = root / "design" / "gen"
        gen.mkdir(parents=True)
        (root / "assets").mkdir()
        png = root / "assets" / "icon.png"
        PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(200, 256))
        # **binary を出す生成器**（テキストで読むと UnicodeDecodeError）
        (gen / "gen_png.py").write_text(
            "import pathlib\n"
            f"pathlib.Path('assets/icon.png').write_bytes({PNG!r})\n", encoding="utf-8")
        man = gen / "generators.json"
        man.write_text(json.dumps({"generators": [
            {"file": "gen_png.py", "out": "assets/icon.png"}]}), encoding="utf-8")
        png.write_bytes(PNG)

        def call():
            b = _io.StringIO()
            with _ctx.redirect_stdout(b), _ctx.redirect_stderr(b):
                rc = main(["--manifest", str(man), "--root", str(root)])
            return rc, b.getvalue()

        rc, out = call()
        check(rc == 0, f"binary の生成物で落ちた: {out[:300]}")

        # **実体を戻す**（機体差で毎回変わる生成器）
        (gen / "gen_png.py").write_text(
            "import pathlib, random\n"
            f"pathlib.Path('assets/icon.png').write_bytes(bytes([random.randrange(256)]*8))\n",
            encoding="utf-8")
        keep = png.read_bytes()
        rc, out = call()
        check(rc == 1, "毎回変わる生成物で落ちなかった")
        check(png.read_bytes() == keep,
              "**作業ツリーが汚れた**（生成物を元に戻していない）")
        check("原因はこの道具には分かりません" in out,
              "NG の文言が原因を断定している")

        # **生成器が落ちても実体を戻す**
        (gen / "gen_png.py").write_text(
            "import pathlib, sys\n"
            f"pathlib.Path('assets/icon.png').write_bytes(b'こわれた'.decode().encode())\n"
            "sys.exit(1)\n", encoding="utf-8")
        rc, out = call()
        check(rc == 1, "落ちる生成器で通った")
        check(png.read_bytes() == keep, "落ちたときに実体を戻していない")

        # **名前の規則を文言に書く**（#33）
        (gen / "gen_png.py").unlink()
        (gen / "gen-tokens.py").write_text("pass\n", encoding="utf-8")
        man.write_text(json.dumps({"generators": [
            {"file": "gen-tokens.py", "out": "assets/icon.png"}]}), encoding="utf-8")
        rc, out = call()
        check(rc == 1, "ハイフンの生成器で通った")
        check("アンダースコアで始まる名前" in out,
              f"名前の規則を書いていない: {out[:250]}")
        check("gen-tokens.py は実在します" in out, "実在することを言っていない")

    # ─── 書かない・2回目・git・一時フォルダ・原本（#241）──────────────
    with _tf.TemporaryDirectory() as td:
        root = Path(td).resolve()
        gen = root / "design" / "gen"
        gen.mkdir(parents=True)
        out_ = root / "out.txt"
        W = "from pathlib import Path\n"

        def go(code, name="gen_a.py", out=("X",), **extra):
            (root / name if "/" in name else gen / name).write_text(W + code, encoding="utf-8")
            if out is not None:
                out_.write_text(out[0], encoding="utf-8")
            (gen / "generators.json").write_text(json.dumps({"generators": [
                {"file": name, **({} if "outs" in extra else {"out": "out.txt"}), **extra}]}), encoding="utf-8")
            b = _io.StringIO()
            with _ctx.redirect_stdout(b), _ctx.redirect_stderr(b):
                rc = main(["--manifest", str(gen / "generators.json"), "--root", str(root)])
            return rc, b.getvalue()

        def want(code, msg, got, *words):
            check(got[0] == code and all(w in got[1] for w in words), f"{msg}（{got[0]}）: {got[1][:400]}")

        want(1, "**何も書かない生成器が「変化なし」で通った**", go("pass\n"), "何も書いていません")
        check(out_.read_text(encoding="utf-8") == "X", "消した出力を戻していない")
        want(0, "同じ中身なら書かない作りを落とした", go("p=Path('out.txt')\nif not p.exists(): p.write_text('X')\n"))
        want(1, "同じ中身なら書かない作りの、手直しを通した", go("p=Path('out.txt')\nif not p.exists(): p.write_text('X')\n", out=("手直し",)), "生成し直しで変わりました")
        want(0, "自分の出力を読むが、変わらない作りを落とした", go("p=Path('out.txt')\np.write_text(p.read_text().strip())\n"))
        want(1, "2回目で切れ端が増える生成器を通した", go("p=Path('out.txt')\np.write_text((p.read_text() if p.exists() else '') + 'X')\n", out=None if out_.unlink() else None), "2回目で変わりました")
        check(not out_.exists(), "無かった出力を残した")
        want(0, "変わってよい物を落とした", go("import random\nPath('out.txt').write_text(str(random.random()))\n", idempotent=False), "見ていない物が 1 件", "out.txt")
        want(1, "変わってよい物が、書かないのに通った", go("pass\n", idempotent=False), "何も書いていません")
        two = "Path('out.txt').write_text('X')\nPath('b.txt').write_text('Y')\n"
        (root / "b.txt").write_text("手直し", encoding="utf-8")
        want(1, "2つ目の出す物を見ていない", go(two, outs=["out.txt", "b.txt"]), "b.txt が生成し直しで変わりました")
        check((root / "b.txt").read_text(encoding="utf-8") == "手直し", "2つ目の出す物を戻していない")

        for bad in ({"outs": []}, {"outs": "out.txt"}, {"args": "x"}, {"needs": ["原本.pdf"]}, {"scratch": " "}):
            want(2, f"台帳の書き方の誤りを通した: {bad}", go("Path('out.txt').write_text('X')\n", **bad), "書き方が違います")
        want(2, "**原本が無いのに、合っていると言った**", go("raise SystemExit(9)\n", needs=["path:原本.pdf::もらう"]),
             "未実施", "確かめていない物が 1 件", "out.txt", "→ もらう")
        (root / "原本.pdf").write_text("x", encoding="utf-8")
        want(0, "原本があるのに回さない", go("import sys\nPath('out.txt').write_text(sys.argv[1])\n", needs=["path:原本.pdf"], args=["X"]))
        (root / "scripts").mkdir()
        want(1, "載せていない生成器を通した", go("Path('out.txt').write_text('X')\n", "scripts/gen-notes.py"), "台帳に載っていない")
        (gen / "gen_a.py").unlink()
        want(0, "別の置き場の道具を回せない", go("Path('out.txt').write_text('X')\n", "scripts/gen-notes.py"))
        (gen / "generators.json").write_text('{"generators": [{"file": "scripts/none.py", "out": "out.txt"}]}', encoding="utf-8")
        check(main(["--manifest", str(gen / "generators.json"), "--root", str(root)]) == 1, "実在しない道具を通した")

        GOOD = "Path('out.txt').write_text('X')\n"
        tmp_ = "/" + "tmp/"
        for line in (f"Path('{tmp_}x').exists()\n", "Path('" + "/Users" + "/who/x').exists()\n", "Path('C:" + chr(92) * 2 + "Users" + chr(92) * 2 + "who')\n", "x = '前の回の scratch" + "pad/a.json'\n"):
            want(1, f"一時フォルダ・個人のフォルダを読む生成器を通した: {line}", go(line + GOOD), "一時フォルダか個人")
        for line in ("p = Path.home() / 'x.json'\n", "import os\np = os.path.expanduser('~/x.json')\n", "import os\np = os.environ['HOME'] + '/x'\n",
                     "import tempfile\np = Path(tempfile.gettempdir()) / 'x.json'\n"):
            want(1, f"個人のフォルダか一時フォルダを指す書き方を通した: {line}", go(line + GOOD), "一時フォルダか個人のフォルダ")
        for line in ("process.env.HOME", "os.homedir()", "join(tmpdir(), 'x')", "cat $HOME/x", "cat ${TMPDIR}x", "Directory.systemTemp.path"):
            check(HOMES.search(line) and not FRESH.search(line), f"個人のフォルダか一時フォルダを指す書き方を読まない: {line}")
        want(0, "その場で作って消す置き場で落とした", go("import tempfile\nd = tempfile.mkdtemp(dir=tempfile.gettempdir())\nPath(d).rmdir()\n" + GOOD))
        want(0, "似た名前か、案内の文で落とした", go("home = 'a/home.json'\nx = '取り直し方: ~/dev/x を見る'\n" + GOOD))
        (root / "sh").mkdir(exist_ok=True)
        for text, bad in (("cp ~/x y\n", 1), ("cp a~/x y\n", 0)):
            (root / "sh" / "g.sh").write_text(text, encoding="utf-8")
            check(len([e for e in source_errors(root, root / "sh" / "g.sh", {"out": "o"})[0] if "個人のフォルダ" in e]) == bad, f"シェルの ~/ を見分けない: {text}")
        want(0, "理由つきの一時フォルダで落とした", go(f"Path('{tmp_}x').exists()\n" + GOOD, scratch="書いて消すだけ"), "1 件を認めました", "書いて消すだけ")
        want(1, "当たらなくなった理由を残したまま通した", go(GOOD, scratch="書いて消すだけ"), "もうありません")
        want(0, "コメントと、よく似たパスで落とした", go(f"# {tmp_}x に置いていた\nx = 'design{tmp_}x'\n" + GOOD))

        def g_(*a):
            subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
        g_("init", "-q")
        want(0, "どちらも git に無い、作りかけで落とした", go(GOOD), "まだ git にありません")
        g_("add", "out.txt")
        want(1, "**git に無い生成器を通した**", go(GOOD), "作る側が git にありません", "gen_a.py")
        g_("add", "design/gen/gen_a.py")
        want(0, "git にある生成器で落とした", go(GOOD))
        (gen / "_part.py").write_text("V = 'X'\n", encoding="utf-8")
        PART = "import sys\nsys.dont_write_bytecode = True\nimport _part\nPath('out.txt').write_text(_part.V)\n"
        want(1, "git に無い部品を読む生成器を通した", go(PART), "作る側が git にありません", "_part.py")
        g_("add", "design/gen/_part.py")
        want(0, "部品も git にあるのに落とした", go(PART))
        (gen / "_part.py").write_text(f"V = 'X'\nW = '{tmp_}x'\n", encoding="utf-8")
        want(1, "部品が一時フォルダを読むのを見ていない", go(PART), "_part.py:2")
        g_("add", "b.txt")
        want(1, "**台帳に無いファイルを変えたのに通した**", go(two), "台帳に書いていないファイル", "b.txt")
        (root / "b.txt").write_text("Y", encoding="utf-8")
        want(0, "前から変わっていたファイルを、生成器のせいにした", go(two))

    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
