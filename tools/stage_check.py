#!/usr/bin/env python3
"""verify.sh の各段が「落ちるところを見た」道具かを見る（aub 提案10・2026-08-29）。

## 実害

> 何も見ていない検査が緑で並ぶ。**この日だけで2回踏んだ**（aub-familywalk）

「落ちることを見てから採用する」は文章の決まりとして書いてあったが、
文章では守れなかった。**手順ではなく検査にする。**

## 2つのモード

| | 見るもの |
|---|---|
| 既定 | 並んでいる段の**質**（その道具は落ちるところを見たか） |
| `--stages` | 並んでいる段の**数**（元ファイルにある段が、この案件から落ちていないか） |

`--stages` の実害（FlashEnglish・2026-09-02〜03）:

- `ci/verify.sh.template` に「ページの範囲」の段があるのに、案件の `verify.sh` から
  **その1行が落ちていた**。2026-08-29 に規則を決めてから 09-02 まで、
  3段構えのうち検査の段が**一度も走っていなかった**
- 関門の**条件5と条件7 を誰も測っていなかった**。条件7 は「飛ばしました。
  条件7 が誰も見ていません」と自分で言いながら CI は緑、条件5 は段そのものが無く、
  飛ばした記録すら残らない
- 元ファイルの18段のうち **7段がどこにも無かった**（`verify.sh`・CI・案件シムの
  いずれにも）。**数件は正しく不在**（設定がレジストリ側にあり、レジストリの CI が
  走らせている）だが、残りはそうではなかった

**問題は「段が無いこと」ではなく、「無い理由を宣言する場所が無いこと」。**
意図して当てはまらない段と、黙って落ちた段が区別できない。どちらも
「その行が無い」だけの見た目になる。だから**理由つきで宣言させる**
（`impl-coverage.json` の未実装宣言・`figma_layout_test` の notChecked と同じ形）。

分母は3つとも**導出する。手で書かない**:

    production-gate.md（正本）→ gate/conditions.json（生成物）→ 元ファイルの段の札
                                                              → 案件が走らせている段

## 見るもの（既定のモード）

`verify.sh` の `step "..." ...` の各行について:

1. design-harness の道具を呼んでいるなら、その道具に `--self-test` があるか
2. あるなら、**実際に走らせて通るか**
3. 無いなら、`README.md` の例外表に理由つきで載っているか

## 捕まえないもの

- 案件固有のコマンド（`flutter test` / `npx tsc` など）。外部の道具なので
  self-test の有無を問わない。**ただし一覧には出す**（何が無検査かを見えるように）
- **落ちるケースが本物か**（`--min-coverage` は行数しか見ない。1行通れば
  数には入る）。中身が正しいかは人が見る
- 確かめた方法: --self-test（self-test の無い道具を段に足すと落ちること）

## 使い方（案件のルートで）

    python3 design/harness/tools/stage_check.py [--verify design/verify.sh]
    python3 design/harness/tools/stage_check.py --stages    # 段の数を見る
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date

#: self-test 1 本あたりの上限（秒）。**時間切れは 2（確かめられなかった）**として扱う。
#: 遅い機体・CI では HARNESS_SELFTEST_TIMEOUT に秒を入れて伸ばせる。
SELFTEST_TIMEOUT = int(os.environ.get("HARNESS_SELFTEST_TIMEOUT", "300"))
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
import _exclusions
from _gitenv import other_repo, without_git

HERE = Path(__file__).resolve().parent
STEP_RX = re.compile(r'^\s*(?:step|note)\s+"([^"]+)"\s+(.*)$')
#: **段の終わり。**ここから先は後始末で、段ではない（2026-09-19）。
#: 入れないと、末尾で呼ぶ道具（not_yet_check.py など）が**最後の段の一部**として
#: 読まれ、その段の照合が狂う。実際に `テスト` が `flutter test` と一致しなくなった
TAIL_RX = re.compile(r'^\s*if\s+\[\s+"\$FAILED"\s+-ne\s+0\s+\]')
TOOL_RX = re.compile(r'(?:\$HARNESS|harness)/tools/([a-z_]+)\.py')
#: **案件ローカルの道具**（design-harness #136・2026-09-24）。
#:
#: それまで `TOOL_RX` は `$HARNESS/tools/` しか拾わず、**案件の道具は全部
#: 「外部の道具」に分類されて self-test の要求から外れて**いました。
#: PlantTalk で「自己検査なし（外部の道具）」に挙がっていた 4 件は、
#: **4 件とも案件の道具**で、外部（`flutter test` のような案件固有のコマンド）は 0 件。
#: **免除されていること自体が、文言のせいで見えません。**
#:
#: `engine/design_check.py` に self-test を入れたのに、段が相変わらず
#: 「自己検査なし」と言い続けたことから見つかりました。
LOCAL_TOOL_RX = re.compile(r'\$PY"?\s+"?((?:[\w.-]+/)*[\w-]+\.py)')
#: シムが「本体はどれか」を宣言する印。**シムには self_test の字が無い**ので、
#: これが無いと「self-test が無い道具」に見えます（`design/design_check.py` が実例）。
SHIM_RX = re.compile(r'harness-shim:\s*(\S+)')


def template_local(rel, template):
    """雛形を検査しているとき、案件の道具（`design/<名前>.py`）を、案件に写す元へ読み替える。

    CI はハーネスの雛形（`ci/verify.sh.template`）そのものを `--verify` に渡す。雛形には
    案件の根が無いので、案件から探すと `ci/design/design_check.py` という存在しない場所を
    見て「がありません」と落ちていた（#136 で案件の道具を拾うようにした 2026-09-24 から、
    CI のこの段が赤）。案件の `design/design_check.py` は `shims/design_check_shim.py` を
    写したものなので、雛形のときはそこを読む（2026-09-28）。
    """
    parts = Path(rel).parts
    if not parts or parts[0] != "design":
        return None
    cand = template.resolve().parent.parent / "shims" / f"{Path(rel).stem}_shim.py"
    return cand if cand.exists() else None


def template_body(decl, template):
    """雛形を検査しているとき、シムが宣言した本体（`harness/...`）をハーネスの中で引く。"""
    parts = Path(decl).parts
    root = template.resolve().parent.parent
    return root.joinpath(*parts[1:]) if parts and parts[0] == "harness" else root / decl
#: 段が走らせるファイルの名前（パスは落とす）。案件シム経由でも同じ名前になる
FILE_RX = re.compile(r"(?:^|[\s/\"'])([a-z_][a-z0-9_]*\.(?:py|sh))\b")
#: README の例外表から拾う道具名
EXC_RX = re.compile(r"^\|\s*`?([a-z_]+)`?[^|]*\|")


def logical_lines(text):
    """行継続（末尾の `\\`）をつないで1行にする。

    **2026-08-29 に自分で踏んだ**: verify.sh.template は
    `step "..." \\` で改行しており、継続を読まないと道具のパスが次の行に残る。
    その結果この道具は**全部の段を「外部の道具」と分類して緑を返した**——
    まさにこの道具が捕まえるはずの「何も見ていない検査」そのものだった。
    """
    out, buf = [], ""
    for line in text.splitlines():
        if line.rstrip().endswith("\\"):
            buf += line.rstrip()[:-1] + " "
            continue
        out.append(buf + line)
        buf = ""
    if buf:
        out.append(buf)
    return out


#: 案件が期限つきで宣言する「self-test を持たない道具」（2026-09-30 ユーザー確定「A」）
PROJ_EXC_KEY = "self-test を持たない道具"


def project_exceptions(proj, today=None):
    """案件の `design/stages.json` の宣言を読み、(効いている名前 → 期限, 効かない名前 → 理由) を返す。

    aub の実害（2026-09-30）: #136 で案件の道具にも self-test を求めたところ、試験の無い道具が
    22 本あり、例外表がハーネスの README にしか無いので**案件の中からは何も宣言できず**、
    push できなくなった。**理由（why）と期限（reviewBy）つきで宣言した道具だけ**を例外にし、
    期限が過ぎたら落とす。**案件の道具だけに効く**（ハーネスの道具は README の表で扱う）。
    """
    import datetime as _dt
    today = today or _dt.date.today()
    f = Path(proj) / "design" / "stages.json"
    if not f.exists():
        return {}, {}
    try:
        decl = json.loads(f.read_text(encoding="utf-8")).get(PROJ_EXC_KEY) or {}
    except (OSError, ValueError):
        return {}, {}
    ok, bad = {}, {}
    if not isinstance(decl, dict):
        return {}, {}
    for name, v in decl.items():
        name = Path(str(name)).stem
        if not isinstance(v, dict) or not str(v.get("why", "")).strip():
            bad[name] = "宣言に why（理由）がありません"
            continue
        try:
            due = _dt.date.fromisoformat(str(v.get("reviewBy", "")).strip())
        except ValueError:
            bad[name] = "宣言の reviewBy が日付ではありません（YYYY-MM-DD）"
            continue
        if due < today:
            bad[name] = f"宣言の期限が切れています（{due}）。self-test を足すか、期限を延ばす理由を書いてください"
            continue
        ok[name] = due
    return ok, bad


def documented_exceptions(readme):
    """README の「self-test を持たない道具」表に載っている道具名。"""
    if not readme.exists():
        return set()
    text = readme.read_text(encoding="utf-8")
    m = re.search(r"##\s*self-test を持たない道具.*?(?=\n##\s|\Z)", text, re.S)
    if not m:
        return set()
    out = set()
    for line in m.group(0).splitlines():
        mm = EXC_RX.match(line)
        if mm and mm.group(1) not in ("道具", "理由"):
            for name in re.findall(r"`([a-z_]+)`", line):
                out.add(name)
    return out


def self_test_prepush_resolve():
    """**案件がリポジトリの直下に無いとき**、フックを見つけられるか（#103）。

    QnD は `site/design/harness/verify.sh` にあり、`root` は
    `verify.resolve().parent.parent` = `site/design` になる。
    `core.hooksPath` の相対を **`root` からの相対**として繋いでいたため、
    `site/design/.githooks/pre-push` という**存在しない場所**を見て
    「押す前のフックがありません」と出ていた（2026-09-09 実測）。
    **相対はリポジトリの根から**が正しい。
    """
    import subprocess as _sp
    import tempfile
    ok = True

    def ck(c, m):
        nonlocal ok
        if not c:
            ok = False
            print(f"  NG: {m}")

    exe = shutil.which("git") if "shutil" in dir() else None
    import shutil as _sh
    exe = _sh.which("git")
    if not exe:
        print("git がありません。**確かめられないので飛ばします**", file=sys.stderr)
        return True

    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        _sp.run([exe, "init", "-q"], cwd=str(d), check=True)
        (d / ".githooks").mkdir()
        hk = d / ".githooks" / "pre-push"
        hk.write_text("#!/bin/sh\nsh site/design/harness/verify.sh\n", encoding="utf-8")
        (d / "site" / "design" / "harness").mkdir(parents=True)
        (d / "site" / "design" / "harness" / "verify.sh").write_text(
            "#!/bin/sh\n", encoding="utf-8")
        _sp.run([exe, "-C", str(d), "config", "core.hooksPath", ".githooks"], check=True)

        root = (d / "site/design/harness/verify.sh").resolve().parent.parent
        got, shipped = resolve_prepush(root, None)
        ck(got.exists(), f"**根の直下に無い案件でフックを見つけられない**（#103）: {got}")
        ck(shipped, "配られる扱いになっていない")

        # **明示で渡したものが最優先**（#103）
        other = d / "site" / "design" / "harness" / "my-pre-push"
        other.write_text("#!/bin/sh\n", encoding="utf-8")
        got2, _ = resolve_prepush(root, other)
        ck(got2 == other, f"**--prepush の明示が hooksPath に負けている**: {got2}")

        # 絶対パスで設定していても見つかる
        _sp.run([exe, "-C", str(d), "config", "core.hooksPath",
                 str((d / ".githooks").resolve())], check=True)
        got3, _ = resolve_prepush(root, None)
        ck(got3.exists(), f"絶対パスで設定したら見つけられない: {got3}")

    return ok


def self_test_template_sync():
    """**元ファイルの版**の妨害テスト（#95）。

    本体は「**元ファイルを1文字変えたら落ちること**」。落ちなければ、この道具は
    **段が腐ったことに気づけない**（`--stages` は段が在るかしか見ていない）。
    """
    import contextlib, io, json as _json, tempfile
    ok = True

    def check(c, m):
        nonlocal ok
        if not c:
            ok = False
            print(f"  NG: {m}")

    def run(tpl: Path, wv: Path):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = check_template_sync(tpl, wv)
        return rc, buf.getvalue()

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        tpl = base / "verify.sh.template"
        tpl.write_text('step "あ" "$PY" a.py\n', encoding="utf-8", newline="\n")
        wv = base / "stages.json"

        # 宣言のファイルが無い → **2（確かめられなかった）**
        rc, _ = run(tpl, wv)
        check(rc == 2, f"宣言が無いのに 2 を返さない: {rc}")

        # 宣言はあるが版の記録が無い → 1
        wv.write_text(_json.dumps({"notHere": {}}, ensure_ascii=False), encoding="utf-8")
        rc, out = run(tpl, wv)
        check(rc == 1, f"版の記録が無いのに落ちない: {rc}")
        check(TEMPLATE_KEY in out, "何を足せばよいか出していない")

        # **改行が違っても同じハッシュ**（#96・2026-09-10・Windows の実測）。
        # 生バイトを SHA-256 していたため、CRLF の機体では**原理的に通らなかった**
        # （差はちょうど `\r` の数）。ハッシュを打ち直しても、打ち直した先が LF の値なら
        # また落ちる。**直せない関門は `--no-verify` を選ばせるだけ。**
        tpl.write_text('step "あ" "$PY" a.py\n', encoding="utf-8", newline="\n")
        d_lf = template_digest(tpl)
        tpl.write_bytes(tpl.read_bytes().replace(b"\n", b"\r\n"))
        d_crlf = template_digest(tpl)
        check(d_lf == d_crlf,
              f"**改行が違うとハッシュが変わる**（CRLF の機体で原理的に落ちる）: "
              f"LF={d_lf} CRLF={d_crlf}")
        tpl.write_text('step "あ" "$PY" a.py\n', encoding="utf-8", newline="\n")

        # 記録して一致 → 0
        dig = template_digest(tpl)
        wv.write_text(_json.dumps(
            {"notHere": {}, TEMPLATE_KEY: {"ハッシュ": dig, "確かめた版": "abc1234",
                                           "確かめた日": "2026-09-07"}},
            ensure_ascii=False), encoding="utf-8")
        rc, _ = run(tpl, wv)
        check(rc == 0, f"一致しているのに落ちる: {rc}")

        # **元ファイルを1文字変える → 落ちる**（ここが本体）
        tpl.write_text('step "あ" "$PY" a.py --strict\n', encoding="utf-8", newline="\n")
        rc, out = run(tpl, wv)
        check(rc == 1, f"**元ファイルが変わったのに落ちない**: {rc}")
        check("git -C design/harness log -p" in out,
              "差分の見方を出していない（落とすだけでは直せない）")
        check("abc1234" in out, "どの版から見ればよいかを出していない")

        # 版を書き換えたら通る（「見た」の記録）
        wv.write_text(_json.dumps(
            {"notHere": {}, TEMPLATE_KEY: {"ハッシュ": template_digest(tpl),
                                           "確かめた版": "abc1234",
                                           "確かめた日": "2026-09-07"}},
            ensure_ascii=False), encoding="utf-8")
        rc, _ = run(tpl, wv)
        check(rc == 0, f"版を書き換えたのに落ちる: {rc}")

    return ok


def self_test_exclusions():
    """検査から除外した物に、代わりの検査があるか（#238）。**代わりが無い・回っていない・落ちないなら落ちること。**"""
    import subprocess as _sp
    import tempfile
    bad = []
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        ci = root / ".github/workflows"

        def put(rel, body):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False),
                                    encoding="utf-8", newline="\n")
        rules = {"project_root": "..", "file_extensions": [".css", ".tsx"], "exclude_paths": ["web", "node_modules", "out"],
                 "exclude_files": ["gen.css"], "rules": [{"id": "no-raw-hex", "pattern": "#[0-9a-f]{6}"}]}
        put("design/rules.json", rules)
        for f in ("web/a.tsx", "web/b.css", "site/gen.css", "site/c.css", "web/note.txt", "design/design_check.py"):
            put(f, "x\n")
        put(".gitignore", "out/\n")
        put("out/x.css", "x\n")            # git に入っていない物は、除外していても宣言は要らない
        _sp.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
        _sp.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)

        put("design/web/raw.mjs", "process.exit(process.argv.includes('--self-test') ? 0 : Number(process.argv[2] || 0));\n")
        put("design/web/raw.py", "import os, sys\nmode = sys.argv[1] if len(sys.argv) > 1 else '0'\n"
            "if mode == 'said':\n    open(os.environ['HARNESS_STAGE_REPORT'], 'a', encoding='utf-8').write('not_run\\t元データがありません\\n')\n"
            "elif mode == 'slow':\n    import time\n    time.sleep(60)\n"
            "elif mode == 'left':\n    import subprocess, time\n    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'], start_new_session=True)\n    time.sleep(60)\n"
            "elif mode == 'where':\n    sys.exit(0 if os.path.isfile('design/rules.json') else 1)\n"
            "else:\n    print('違反: web/a.tsx'); sys.exit(int(mode))\n")
        put("design/design_check.py", "raise SystemExit(0)\n")
        py = "python3 design/web/raw.py"

        def ask(decls):
            return _exclusions.check(root / "design/rules.json", decls, "stages.json")

        def want(name, n, word, decls, dim=0):
            errs, said, unsure = ask(decls)
            if len(errs) != n or len(unsure) != dim or (word and word not in "\n".join(errs + said + unsure)):
                bad.append(f"{name}: 落とす文 {len(errs)} 件（期待 {n}）・確かめられない {len(unsure)} 件（期待 {dim}）・「{word}」: {errs} {said} {unsure}")
        ok = {"why": "別の仕組み", "reviewBy": "2099-01-01"}
        gen = {"gen.css": {**ok, "かわりが要らない理由": "生成物"}}

        def by(command):
            return {"web": {**ok, "かわりの道具": command}, **gen}
        tool = by(py)
        want("宣言が無い", 2, "代わりの検査の宣言がありません", {})
        want("通る検査", 0, "回して、通りました", tool)
        want("パスだけ", 0, "回して、通りました", by("design/web/raw.py"))
        want("案件の場所で回す", 0, "回して、通りました", by(py + " where"))
        if shutil.which("node"):
            want("node の検査", 0, "回して、通りました", by("design/web/raw.mjs"))
            want("落ちる node の検査", 1, "落ちました", by("node design/web/raw.mjs 1"))
        # **実際に回して、落ちたら落ちる。**書き方は読まない（監査で、落ちない書き方 24 通りが通っていた）
        want("落ちる検査", 1, "違反: web/a.tsx", by(py + " 1"))
        want("確かめられない検査", 0, "確かめられませんでした", by(py + " 2"), 1)
        want("確かめていないと申告する検査", 0, "確かめられませんでした", by(py + " said"), 1)
        limit, _exclusions.TIMEOUT = _exclusions.TIMEOUT, 1
        want("終わらない検査", 0, "確かめられませんでした", by(py + " slow"), 1)
        if os.name != "nt":            # 切り離した子が出力をつかんだまま残っても、上限の時間で終わる
            began = time.monotonic()
            want("切り離した子を残す検査", 0, "確かめられませんでした", by(py + " left"), 1)
            if time.monotonic() - began > 15:
                bad.append(f"切り離した子が終わるまで待った（{time.monotonic() - began:.0f} 秒）")
        _exclusions.TIMEOUT = limit
        for name, command, word in (
                ("自己試験だけ", py + " --self-test", "検査をしないで終わる"), ("自己試験だけ・大文字", py + " --Self-Test", "検査をしないで終わる"),
                ("自己試験だけ・値つき", py + " --selftest=1", "検査をしないで終わる"),
                ("落ちても通す書き方", py + " 1 || true", "shell の書き方"), ("つなげた書き方", py + " 1; true", "shell の書き方"),
                ("流す書き方", py + " 1 | cat", "shell の書き方"), ("構文だけ", "bash -n design/web/raw.py", "がありません"),
                ("中身を出すだけ", "cat design/web/raw.py", "がありません"), ("何もしない", "true", "がありません"),
                ("何もしない・名前つき", "true design/web/raw.py", "がありません"), ("動かす物だけ", "bash", "パスがありません"),
                ("shell の文", 'bash -c "design/web/raw.py || true"', "がありません"), ("無い道具", "node design/web/none.mjs", "がありません"),
                ("外の道具", f"../{root.name}/design/web/raw.py", "がありません"),
                ("絶対パスの道具", f"python3 {(root / 'design/web/raw.py').as_posix()}", "がありません"), ("引用符", 'python3 "x', "引用符"),
                ("除外している検査そのもの", "python3 design/design_check.py --all", "そのもの"),
                ("除外している検査そのもの・同じルール", "python3 design/design_check.py --rules design/rules.json --all", "そのもの")):
            want(name, 1, word, by(command))
        want("別のルールで回す", 0, "回して、通りました", by("python3 design/design_check.py --rules design/other.json --all"))
        want("引用符の中の記号は引数", 0, "回して、通りました", by(py + " 0 'a|b' \"c;d\""))
        want("一覧を渡す引数", 0, "回して、通りました", by(py + " 0 --list=files.txt -H"))
        want("段の名前", 1, "使えません", {"web": {**ok, "かわりの段": "web の直値"}, **gen})
        for name, d, word in (("理由なし", {"reviewBy": "2099-01-01"}, "why"), ("期限なし", {"why": "x"}, "reviewBy"),
                              ("代わりなし", ok, "かわりの道具"), ("期限切れ", {**ok, "reviewBy": "2020-01-01", "かわりの道具": py}, "過ぎています"),
                              ("日付でない", {**ok, "reviewBy": "いつか", "かわりの道具": py}, "日付ではありません"),
                              ("代わりが2つ", {**ok, "かわりの道具": py, "かわりが要らない理由": "y"}, "2つ以上")):
            want(name, 1, word, {"web": d, **gen})
        want("古い宣言", 1, "もう何も隠していません", {**tool, "old": dict(ok)})
        want("書き方が違う", 1, "辞書で", [])
        os.environ[_exclusions.INSIDE] = "1"
        try:
            ask(tool)
            bad.append("代わりの検査の中から、もう一度始まったのに答えた")
        except _exclusions.CannotTell:
            pass
        finally:
            del os.environ[_exclusions.INSIDE]
        # ファイル全体の除外（ignore_for_file）も、同じ扱い
        put("site/c.css", "/* ignore_for_file: no-raw-hex */\n")
        want("ファイル全体の除外", 1, "site/c.css", tool)
        want("ファイル全体の除外の宣言", 0, "site/c.css", {**tool, "site/c.css": {**ok, "かわりが要らない理由": "外部の写し"}})
        put("site/c.css", "/* ignore_for_file: no-such */\n")
        want("無いルールの名前", 0, "", tool)
        # 入口（--stages）まで届くこと。終了コードは、代わりが無ければ 1・確かめられなければ 2
        import contextlib
        import io
        sh = 'step "web の直値" node design/web/raw.mjs --self\n'
        put("t.sh", sh)
        put("g.json", {"生きている条件": {}})

        def stages(decls, body=sh):
            put("design/verify.sh", body)
            put("design/stages.json", {_exclusions.KEY: decls})
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = check_stages(root / "t.sh", root / "design/verify.sh", None, root / "design/stages.json", root / "g.json")
            return rc, buf.getvalue()
        for name, decls, code, word in (("揃っている", tool, 0, "回して、通りました"), ("宣言なし", {}, 1, "代わりの検査が無いか"),
                                        ("落ちる代わり", by(py + " 1"), 1, "落ちました"), ("回せない代わり", by(py + " 2"), 2, "確かめられませんでした")):
            rc, out = stages(decls)
            if rc != code or word not in out:
                bad.append(f"入口・{name}: {rc}（期待 {code}）: {out}")
        put("design/rules.json", "{")
        rc, out = stages(tool)
        if rc != 2 or "確かめられません" not in out:
            bad.append(f"入口・壊れたルール: {rc}（期待 2）: {out}")
        put("design/rules.json", rules)
        # 確かめられないときは、合格にも違反にもしない
        for name, body in (("壊れたルール", "{"), ("解けない extends", {**rules, "extends": ["none.json"]})):
            put("design/rules.json", body)
            try:
                ask(tool)
                bad.append(f"{name}: 確かめられないのに答えた")
            except _exclusions.CannotTell:
                pass
        (root / "design/rules.json").unlink()
        want("ルールの無い案件", 0, "", {})
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "r.json").write_text('{"project_root": ".", "file_extensions": [".css"], "rules": []}', encoding="utf-8")
        try:
            _exclusions.hidden(Path(td) / "r.json")
            bad.append("リポジトリでない所: 確かめられないのに答えた")
        except _exclusions.CannotTell:
            pass
    for m in bad:
        print(f"self-test NG: 除外の代わり: {m}")
    return not bad


def self_test_stages():
    """--stages の妨害テスト（#4・#12）。

    **段が1つ落ちたら落ちること**が本体。落ちなければ、この道具は
    「黙って落ちた段」と「意図して当てはまらない段」を区別できていない。
    """
    import contextlib
    import io
    import tempfile
    ok = True
    TPL = (
        'step "禁止パターン（全量・条件1）" "$PY" design/design_check.py --all\n'
        'step "実装網羅（条件7: 全部実装）" \\\n'
        '  "$PY" "$HARNESS/tools/impl_coverage_check.py" --config impl-coverage.json\n'
        'step "再現性の判定（条件5: 描画で別物）" \\\n'
        '  "$PY" "$HARNESS/tools/check_render_gaps.py" --config c.json\n'
        'step "種まき（条件8: 発火するか）" "$PY" "$HARNESS/tools/seed_check.py"\n'
        'step "移植性（Windows でだけ落ちる書き方）" \\\n'
        '  "$PY" "$HARNESS/tools/portable_check.py" --style\n'
    )
    GATE = {"生きている条件": {c: {"見出し": f"じょうけん{c}"}
                              for c in ("1", "5", "7", "8")}}

    # **後始末の目印は、段が始まってからだけ見る**（2026-09-28）。出口の処理を関数
    # （finish）にまとめて先頭で定義したら、その中の `if [ "$FAILED" -ne 0 ]` で
    # 1 段目より前に読むのをやめ、元ファイルの段を 0 と読んだ。末尾の後始末は、
    # 今までどおり最後の段に入れない
    with tempfile.TemporaryDirectory() as td0:
        t0 = Path(td0) / "t.sh"
        t0.write_text(
            'finish() {\n'
            '  if [ "$FAILED" -ne 0 ]; then\n'
            '    "$PY" "$HARNESS/tools/not_yet_check.py" --stages-file x\n'
            '  fi\n'
            '}\n'
            'step "あ" "$PY" "$HARNESS/tools/a_check.py"\n'
            'step "い" "$PY" "$HARNESS/tools/b_check.py"\n'
            'if [ "$FAILED" -ne 0 ]; then\n'
            '  "$PY" "$HARNESS/tools/not_yet_check.py" --stages-file x\n'
            'fi\n', encoding="utf-8", newline="\n")
        got = template_stages(t0)
        leaked = sorted(k for k, v in got.items() if "not_yet_check" in repr(v))
        if sorted(got) != ["あ", "い"] or leaked:
            print(f"self-test NG: 後始末の目印の扱いが違う（読めた段 {sorted(got)}・"
                  f"後始末が入った段 {leaked}）")
            ok = False

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "design").mkdir()
        tpl = root / "template.sh"
        gate = root / "conditions.json"
        verify = root / "design" / "verify.sh"
        waivers = root / "design" / "stages.json"
        tpl.write_text(TPL, encoding="utf-8", newline="\n")
        gate.write_text(json.dumps(GATE, ensure_ascii=False), encoding="utf-8", newline="\n")

        full = ('python3 design/design_check.py --all\n'
                'python3 $HARNESS/tools/impl_coverage_check.py --config x\n'
                'python3 $HARNESS/tools/check_render_gaps.py --config c.json\n'
                'python3 $HARNESS/tools/seed_check.py\n'
                'python3 $HARNESS/tools/portable_check.py --style\n')

        ci_dir = root / "workflows"

        def run(sh, waiver=None, tpl_text=None, gate_data=None, ci=None):
            verify.write_text(sh, encoding="utf-8", newline="\n")
            tpl.write_text(tpl_text or TPL, encoding="utf-8", newline="\n")
            gate.write_text(json.dumps(gate_data or GATE, ensure_ascii=False),
                            encoding="utf-8", newline="\n")
            waivers.unlink(missing_ok=True)
            if waiver is not None:
                waivers.write_text(json.dumps({"notHere": waiver},
                                              ensure_ascii=False), encoding="utf-8", newline="\n")
            # CI の YAML（#87: 手元の verify.sh と CI で段が違うことがある）
            if ci_dir.exists():
                for f in ci_dir.iterdir():
                    f.unlink()
            if ci:
                ci_dir.mkdir(exist_ok=True)
                for name, body in ci.items():
                    (ci_dir / name).write_text(body, encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = check_stages(tpl, verify, ci_dir if ci else None, waivers, gate)
            return rc, buf.getvalue()

        def check(cond, msg):
            nonlocal ok
            if not cond:
                print(f"self-test NG: {msg}")
                ok = False

        def case(name, want, needle=None, **kw):
            nonlocal ok
            rc, out = run(**kw)
            if rc != want:
                print(f"self-test NG: {name} → exit {rc}（期待 {want}）")
                print("   " + out.strip().replace("\n", "\n   ")[:400])
                ok = False
            elif needle and needle not in out:
                print(f"self-test NG: {name} → 「{needle}」が出ていない")
                ok = False

        case("段が全部あれば通る", 0, sh=full)
        case("段が1つ落ちたら落ちる", 1, "黙って落ちた段と区別が付きません",
             sh=full.replace("python3 $HARNESS/tools/portable_check.py --style\n", ""))
        case("理由つきの宣言があれば通る", 0,
             sh=full.replace("python3 $HARNESS/tools/portable_check.py --style\n", ""),
             waiver={"移植性（Windows でだけ落ちる書き方）":
                     {"why": "Mac だけで開発している", "reviewBy": "2099-01-01"}})
        case("理由の無い宣言は通さない", 1, "why",
             sh=full.replace("python3 $HARNESS/tools/portable_check.py --style\n", ""),
             waiver={"移植性（Windows でだけ落ちる書き方）": {"reviewBy": "2099-01-01"}})

        # ─── #112: 同じ道具を呼ぶ段どうしを取り違えない ────────────────────
        # PlantTalk（2026-09-11）で**1日に4回**踏んだ。`verify.sh` から道具の参照を
        # grep で 0 件にしても「走っているのに不在と宣言されています。宣言のほうが
        # 古くなっています。消してください」と出る。指示どおり宣言を消すと、
        # **実際には走っていないのに宣言も無い**状態になり、取り違えた分だけ穴になる
        # **条件の札は付けない。** 付けると「条件を誰も測っていない」という
        # 別の（正しい）検査が先に落ちて、#112 の直しを測れない
        TWO = ('step "段A（消したい段）" "$PY" "$HARNESS/tools/seed_check.py" --config a.json\n'
               'step "段B（条件8: 発火するか）" "$PY" "$HARNESS/tools/seed_check.py" --config b.json\n')
        ONLY_B = 'step "段B（条件8: 発火するか）" "$PY" "$HARNESS/tools/seed_check.py" --config b.json\n'
        G2 = {"生きている条件": {"8": {"見出し": "じょうけん8"}}}
        case("**同じ道具を呼ぶ段を取り違えない**（消した段の宣言が受理される）", 0,
             sh=ONLY_B, tpl_text=TWO, gate_data=G2,
             waiver={"段A（消したい段）": {"why": "この案件には当てはまらない",
                                           "reviewBy": "2099-01-01"}})
        case("**戻したら宣言が古いと言う**（取り違えの直しで逆側を壊さない）", 1,
             "宣言のほうが古くなっています", sh=TWO, tpl_text=TWO, gate_data=G2,
             waiver={"段A（消したい段）": {"why": "この案件には当てはまらない",
                                           "reviewBy": "2099-01-01"}})
        # ─── #119: ひな形のテストの段が、案件に無ければ落ちる ──────────────
        # PlantTalk（2026-09-12）: 関門が走らせるテストが 0 本になっても
        # 「21段すべて緑」。**中身は案件ごとに違ってよいので見出しだけ見る**
        TPLT = TWO + 'step "テスト"          {{flutter test / npm test}}\n'
        case("**テストの段が無ければ落ちる**（ひな形が要求する）", 1,
             "見出しだけ合わせてください", sh=TWO, tpl_text=TPLT, gate_data=G2)
        case("見出しを合わせれば、中身は案件の自由", 0,
             sh=TWO + 'step "テスト"   flutter test --concurrency=1\n',
             tpl_text=TPLT, gate_data=G2)
        case("走らせないなら理由と期限つきで宣言できる", 0,
             sh=TWO, tpl_text=TPLT, gate_data=G2,
             waiver={"テスト": {"why": "この案件はまだテストを書いていない",
                                "reviewBy": "2099-01-01"}})
        case("理由の無い宣言では通さない", 1, "reviewBy",
             sh=TWO, tpl_text=TPLT, gate_data=G2,
             waiver={"テスト": {"why": "まだ"}})
        case("走っているのに不在と宣言していたら落ちる", 1, "宣言のほうが古く",
             sh=TWO + 'step "テスト"   flutter test\n', tpl_text=TPLT, gate_data=G2,
             waiver={"テスト": {"why": "x", "reviewBy": "2099-01-01"}})

        # ─── #120: 外した段が穴として残る（git から導く）────────────────
        # PlantTalk（2026-09-12）: 案件が独自に足した段（ゴールデン）を外したが
        # ひな形に無いので「元から無い」扱いになり、**穴として残らなかった**。
        # 同じ日に4段外して、代わりが1つも要求されなかった
        import os as _os
        _env = dict(_os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t",
                    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t")

        def with_history(before_sh, after_sh, waiver_all=None):
            """`origin/main` に before を置き、作業ツリーを after にして測る。"""
            with tempfile.TemporaryDirectory() as td2:
                up = Path(td2) / "up"; up.mkdir()
                for a in (["init", "-q", "-b", "main", "--bare"],):
                    subprocess.run(["git", *a, str(up)], capture_output=True, env=_env)
                wk = Path(td2) / "wk"; (wk / "design").mkdir(parents=True)
                for a in (["init", "-q", "-b", "main"],
                          ["remote", "add", "origin", str(up)]):
                    subprocess.run(["git", "-C", str(wk), *a], capture_output=True, env=_env)
                v2 = wk / "design" / "verify.sh"
                w2 = wk / "design" / "stages.json"
                t2 = wk / "template.sh"; g2 = wk / "gate.json"
                t2.write_text(TWO, encoding="utf-8")
                g2.write_text(json.dumps(G2, ensure_ascii=False), encoding="utf-8")
                v2.write_text(before_sh, encoding="utf-8")
                w2.write_text(json.dumps({"notHere": {}}, ensure_ascii=False), encoding="utf-8")
                for a in (["add", "-A"], ["commit", "-qm", "base"],
                          ["push", "-q", "origin", "main"]):
                    subprocess.run(["git", "-C", str(wk), *a], capture_output=True, env=_env)
                v2.write_text(after_sh, encoding="utf-8")
                if waiver_all is not None:
                    w2.write_text(json.dumps(waiver_all, ensure_ascii=False), encoding="utf-8")
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    rc = check_stages(t2, v2, None, w2, g2)
                return rc, buf.getvalue()

        EXTRA = TWO + 'step "ゴールデン（見た目の回帰）"   flutter test --tags golden\n'
        rc, out = with_history(EXTRA, TWO)
        check(rc == 1 and "外しています" in out,
              f"**段を外したのに穴として残らない**（exit {rc}）\n   {out[:300]}")
        check("かわりに" in out, "代わりに何が守るかを求めていない")
        rc, out = with_history(EXTRA, TWO, waiver_all={
            "notHere": {},
            "外した": {"ゴールデン（見た目の回帰）": {
                "why": "デザインを作り直すので値ごと捨てた",
                "かわりに": "穴のまま。作り直したあとに入れ直す",
                "reviewBy": "2099-01-01"}}})
        check(rc == 0, f"理由・代わり・期限を書いたのに落ちた（exit {rc}）\n   {out[:300]}")
        rc, out = with_history(EXTRA, TWO, waiver_all={
            "notHere": {},
            "外した": {"ゴールデン（見た目の回帰）": {"why": "x", "reviewBy": "2099-01-01"}}})
        check(rc == 1 and "かわりに" in out,
              f"**代わりを書いていないのに通した**（exit {rc}）")
        rc, out = with_history(TWO, TWO)
        check(rc == 0, f"何も外していないのに落ちた（exit {rc}）\n   {out[:300]}")
        # **改名は「外した」ではない**（道具の呼び出しが今も在る）。
        # 見出しだけで判定すると、改名のたびに宣言を求めることになる
        RENAMED = ('step "段A（名前を変えた）" "$PY" "$HARNESS/tools/seed_check.py" --config a.json\n'
                   'step "段B（条件8: 発火するか）" "$PY" "$HARNESS/tools/seed_check.py" --config b.json\n')
        rc, out = with_history(TWO, RENAMED)
        check(rc == 0, f"**見出しを変えただけなのに「外した」と言った**（exit {rc}）\n"
                       f"   {out[:300]}")
        rc, out = with_history(TWO, RENAMED.replace('--config a.json', '--config a.json --extra'))
        check(rc == 0, f'改名に補助的な旗を足しただけで外したと判定しました: {out[:300]}')
        # **道具ごと入れ替えたら「外した」**（仕事の中身が変わっている）。
        # 段Aが**別の道具**を呼んでいた形から始める（TWO は両方 seed_check なので、
        # 旗まで同じで**改名と区別が付かない**——それは #112 の家族の話）
        WAS = ('step "段A（消したい段）" "$PY" "$HARNESS/tools/portable_check.py" --style\n'
               'step "段B（条件8: 発火するか）" "$PY" "$HARNESS/tools/seed_check.py" --config b.json\n')
        NOW = ('step "段A（別の道具に）" "$PY" "$HARNESS/tools/seed_check.py" --config b.json\n'
               'step "段B（条件8: 発火するか）" "$PY" "$HARNESS/tools/seed_check.py" --config b.json\n')
        rc, out = with_history(WAS, NOW)
        check(rc == 1 and "外しています" in out,
              f"**道具ごと入れ替えたのに素通りした**（exit {rc}）\n   {out[:260]}")

        case("見出しだけ変えた案件は、これまでどおり走っているとみなす", 0,
             sh='step "見出しを変えた段" "$PY" "$HARNESS/tools/seed_check.py" --config a.json\n'
                + ONLY_B,
             tpl_text=TWO, gate_data=G2)
        case("棚卸しの期限が切れた宣言は通さない", 1, "期限",
             sh=full.replace("python3 $HARNESS/tools/portable_check.py --style\n", ""),
             waiver={"移植性（Windows でだけ落ちる書き方）":
                     {"why": "x", "reviewBy": "2020-01-01"}})
        case("走っている段の宣言が残っていたら落とす（宣言が古い）", 1,
             "宣言のほうが古くなっています", sh=full,
             waiver={"移植性（Windows でだけ落ちる書き方）":
                     {"why": "x", "reviewBy": "2099-01-01"}})
        # **コメントにして外した段は「走っている」と数えない**（2026-09-06 の実測）。
        # 段を消すと赤・コメントにすると緑では、いちばん起きやすい外し方が素通りする
        case("コメントアウトした段は走っていないと数える", 1,
             "黙って落ちた段と区別が付きません",
             sh=full.replace("python3 $HARNESS/tools/portable_check.py --style\n",
                             "# python3 $HARNESS/tools/portable_check.py --style\n"))
        case("コメントに道具名が出てくるだけでは走っていない", 1,
             "黙って落ちた段と区別が付きません",
             sh=full.replace("python3 $HARNESS/tools/portable_check.py --style\n",
                             "  # 以前は portable_check.py を回していた\n"))
        # **verify.sh は段の証拠にならない**（どの案件も持っている）
        case("verify.sh の名前だけでは段が走っていることにならない", 1,
             "黙って落ちた段と区別が付きません",
             tpl_text=TPL + 'step "段の健全性" "$PY" "$HARNESS/tools/stage_check.py" '
                            '--verify design/verify.sh\n',
             sh=full + 'echo "design/verify.sh を回しました"\n')
        # **CI だけで走る段を必ず言う**（#87。手元で緑でも CI が落ちる）
        case("CI だけで走る段を名指しする", 0, "**CI だけで走る段: 1 件。**",
             sh=full.replace("python3 $HARNESS/tools/portable_check.py --style\n", ""),
             ci={"verify.yml": "run: python3 $H/portable_check.py --style\n"})
        case("verify.sh と CI が同じ段なら、そう言う", 0,
             "CI だけで走る段はありません", sh=full)

        case("その道具を本当に呼んでいれば通る", 0,
             tpl_text=TPL + 'step "段の健全性" "$PY" "$HARNESS/tools/stage_check.py" '
                            '--verify design/verify.sh\n',
             sh=full + 'python3 $HARNESS/tools/stage_check.py --verify design/verify.sh\n')

        # 関門の条件を持つ段は、理由だけでは足りない。**どこで測っているか**
        gone = full.replace(
            "python3 $HARNESS/tools/check_render_gaps.py --config c.json\n", "")
        case("関門の段の宣言に measuredBy が無ければ落とす", 1, "measuredBy",
             sh=gone, waiver={"再現性の判定（条件5: 描画で別物）":
                              {"why": "設定がレジストリ側", "reviewBy": "2099-01-01"}})
        case("どこで測っているかを書けば通る", 0, sh=gone,
             waiver={"再現性の判定（条件5: 描画で別物）":
                     {"why": "設定がレジストリ側", "reviewBy": "2099-01-01",
                      "measuredBy": "design-systems の CI が走らせている"}})

        # 元ファイル自身の穴・廃止した条件・案件で測られていない条件
        case("生きている条件を元ファイルのどの段も測らないなら落とす", 1,
             "元ファイルのどの段も測ると言っていません", sh=full,
             gate_data={"生きている条件": {**GATE["生きている条件"],
                                          "9": {"見出し": "見本と相互作用"}}})
        case("廃止した条件を名乗る段があれば落とす", 1, "廃止済み", sh=full,
             tpl_text=TPL + 'step "照合体制（条件2: 廃止済み）" '
                            '"$PY" "$HARNESS/tools/coverage_check.py"\n')
        case("参考と書いてあれば札とみなさない", 0, sh=full + "coverage_check.py\n",
             tpl_text=TPL + 'step "照合体制（参考: 条件2 は廃止）" '
                            '"$PY" "$HARNESS/tools/coverage_check.py"\n')

        # ─── 関門の道具の無力化（#77・planttalk の形）──────────────────
        live2 = {"5": {"見出し": "再現性", "測る道具": ["check_render_gaps.py"]},
                 "7": {"見出し": "実装網羅", "測る道具": ["impl_coverage_check.py"]}}
        verify.write_text(
            'python3 $H/check_render_gaps.py --config c.json 2>&1 | tail -3 || true\n'
            'python3 $H/impl_coverage_check.py --config i.json | grep -E "^(OK|NG)" || true\n'
            'python3 $H/design_check.py --all 2>&1 || true\n', encoding="utf-8", newline="\n")
        r = check_neutered(verify, live2)
        if len(r) != 2 or "check_render_gaps.py" not in r[0] or "impl_coverage_check.py" not in r[1]:
            print(f"self-test NG: 無力化された関門の道具を捕まえていない: {len(r)} 件"); ok = False
        if any("design_check.py" in m for m in r):
            print("self-test NG: 関門の道具でないものまで咎めた"); ok = False
        verify.write_text('set -o pipefail\npython3 $H/check_render_gaps.py --config c.json 2>&1 | tail -3\n',
                          encoding="utf-8", newline="\n")
        if check_neutered(verify, live2):
            print("self-test NG: pipefail があるのにパイプを咎めた"); ok = False
        # pipefail があっても || true は消す（planttalk の実態）
        verify.write_text('set -euo pipefail\npython3 $H/check_render_gaps.py --config c.json 2>&1 | tail -3 || true\n',
                          encoding="utf-8", newline="\n")
        if not check_neutered(verify, live2):
            print("self-test NG: pipefail の下の || true を見逃した"); ok = False
        # **ひな形そのもの**が、この検査で落ちない（写した案件が、写しただけで「段の数」に落ちた・2026-12-24）
        repo = Path(__file__).resolve().parent.parent
        r = check_neutered(repo / "ci" / "verify.sh.template",
                           json.loads((repo / "gate" / "conditions.json").read_text(encoding="utf-8"))["生きている条件"])
        if r:
            print("self-test NG: **ひな形が、関門の道具の終了コードを消す書き方をしています**:\n" + "\n".join(r)); ok = False
        verify.write_text('python3 $H/check_render_gaps.py --config c.json\n', encoding="utf-8", newline="\n")
        if check_neutered(verify, live2):
            print("self-test NG: 素の呼び出しを咎めた"); ok = False

        # ─── push 前のフック（#60）────────────────────────────────
        pt = root / "pre-push-template"
        pp = root / ".githooks" / "pre-push"
        (root / ".githooks").mkdir(exist_ok=True)
        pt.write_text("sh design/verify.sh\n"
                      "python3 design/harness/tools/pin_check.py --root . || exit 1\n",
                      encoding="utf-8", newline="\n")

        def push_case(text, waiver=None):
            if text is None:
                pp.unlink(missing_ok=True)
            else:
                pp.write_text(text, encoding="utf-8", newline="\n")
            return check_prepush(pt, pp, waiver or {})

        r = push_case("sh design/verify.sh\n"
                      "python3 design/harness/tools/pin_check.py --root . || exit 1\n")
        if r:
            print(f"self-test NG: そろっているのに落ちた: {r}"); ok = False
        r = push_case("sh design/verify.sh\n")
        if not any("pin_check.py" in m and "呼んでいません" in m for m in r):
            print("self-test NG: フックから道具が落ちたのを見逃した"); ok = False
        # **握り潰しの形を捕まえる**（実在した書き方そのもの）
        r = push_case("sh design/verify.sh\n"
                      "python3 design/harness/tools/pin_check.py 2>/dev/null || true\n")
        if not any("握り潰して" in m for m in r):
            print("self-test NG: 2>/dev/null || true を通した"); ok = False
        r = push_case(None)
        if not any("フックがありません" in m for m in r):
            print("self-test NG: フックが無いのを見逃した"); ok = False
        # **追跡外の場所にあるフックは「配られていない」**（planttalk の実態）
        r = check_prepush(pt, pt, {}, shared=False)
        if not any("配られていません" in m for m in r):
            print("self-test NG: 追跡外のフックを通した"); ok = False
        r = push_case("sh design/verify.sh\n", waiver={"pin_check.py": {"why": "x"}})
        if r:
            print(f"self-test NG: 宣言があるのに落ちた: {r}"); ok = False

        # ─── #13: 関門が緩和策の上に立っている宣言 ─────────────────
        pp.write_text("sh design/verify.sh\n"
                      "python3 design/harness/tools/pin_check.py --root . || exit 1\n",
                      encoding="utf-8", newline="\n")
        rc, out = run(full, waiver={})
        MIT = {"what": "テストの並列度を1に落としている",
               "why": "時間に依存する試験が1本あり、確率で落ちる",
               "reviewBy": "2099-01-01"}

        def with_mitig(m):
            waivers.write_text(json.dumps({"notHere": {}, "緩和": m},
                                          ensure_ascii=False), encoding="utf-8", newline="\n")
            verify.write_text(full, encoding="utf-8", newline="\n")
            tpl.write_text(TPL, encoding="utf-8", newline="\n")
            gate.write_text(json.dumps(GATE, ensure_ascii=False), encoding="utf-8", newline="\n")
            b = io.StringIO()
            with contextlib.redirect_stdout(b), contextlib.redirect_stderr(b):
                r = check_stages(tpl, verify, None, waivers, gate, pp, pt)
            return r, b.getvalue()

        # ─── **条件の適用外**（#102・2026-09-09）───────────────────────
        # 条件5 を測る道具は Web では回せないが、**「当てはまらない」と宣言する
        # 置き場が無かった**ため、案件は落ちたままか黙って外すかの二択だった。
        #
        # QnD の形を作る: **段は理由つきで不在（`notHere`）にしてあるのに、
        # その条件を誰も測っていない**状態。
        _STAGE5 = "再現性の判定（条件5: 描画で別物）"
        _NOT_HERE = {_STAGE5: {"why": "この案件は Web で、測る道具が回せない",
                               "reviewBy": "2099-01-01"}}

        def with_na(na):
            waivers.write_text(json.dumps(
                {"notHere": _NOT_HERE, "条件の適用外": na}, ensure_ascii=False),
                encoding="utf-8", newline="\n")
            # 条件5 を測る段（check_render_gaps）を案件から外す
            verify.write_text("".join(
                l + "\n" for l in full.split("\n")
                if l.strip() and "check_render_gaps" not in l), encoding="utf-8")
            tpl.write_text(TPL, encoding="utf-8", newline="\n")
            gate.write_text(json.dumps(GATE, ensure_ascii=False), encoding="utf-8", newline="\n")
            b = io.StringIO()
            with contextlib.redirect_stdout(b), contextlib.redirect_stderr(b):
                r = check_stages(tpl, verify, None, waivers, gate, pp, pt)
            return r, b.getvalue()

        NA = {"why": "この案件は Web で、測る道具が Flutter の判定を分母にしている",
              "かわりに": "無い", "reviewBy": "2099-01-01"}
        r, o = with_na({})
        if r != 1 or "誰も測っていません" not in o:
            print(f"self-test NG: 条件を測らずに通した（{r}）\n   {o[:300]}"); ok = False
        elif "条件の適用外" not in o:
            print("self-test NG: **何を宣言すればよいかを出していない**（#102）"); ok = False
        r, o = with_na({"5": NA})
        if r != 0:
            print(f"self-test NG: **理由つきで宣言したのに落ちた**（#102）（{r}）\n   {o[:800]}")
            ok = False
        elif "当てはまらないと宣言されています" not in o:
            print("self-test NG: **宣言を黙って飲み込んだ**（件数を出していない）"); ok = False
        elif "すべて測っています" in o:
            # **測らないと決めたものを「測った」と言わない**（#102）
            print("self-test NG: **適用外があるのに『すべて測っています』と言った**")
            ok = False
        elif "当てはまらないと宣言 1 件" not in o:
            print(f"self-test NG: 要約に適用外の件数が出ていない\n   {o[:300]}"); ok = False
        # **人が実際に当たる文言に、宣言の道が書いてあるか**
        # **2つの文言のどちらに当たっても、宣言の道が分かること。**
        # 人が最初に当たるのは measuredBy の側で、そこに書いていないと
        # 「どこで測っているか」を書けと言われたまま行き止まりになる（#102）
        r, o = with_na({})
        if o.count('"条件の適用外"') < 2:
            print(f"self-test NG: **宣言の道が両方の文言に書いていない**（#102）"
                  f": {o.count(chr(34) + '条件の適用外' + chr(34))} 箇所\n   {o[:400]}")
            ok = False
        r, o = with_na({"5": {**NA, "why": "  "}})
        if r != 1 or "why" not in o:
            print(f"self-test NG: **理由の無い宣言を受け付けた**（#102）（{r}）"); ok = False
        r, o = with_na({"5": {**NA, "reviewBy": "2000-01-01"}})
        if r != 1 or "期限" not in o:
            print(f"self-test NG: **期限切れの宣言を受け付けた**（#102）（{r}）"); ok = False
        r, o = with_na({"999": NA})
        if r != 1 or "正本にその条件はありません" not in o:
            print(f"self-test NG: **無い条件を適用外にできた**（#102）（{r}）"); ok = False
        waivers.unlink(missing_ok=True)

        r, o = with_mitig([MIT])
        if r != 0 or "緩和の上に立っています" not in o:
            print(f"self-test NG: 緩和の宣言を表示していない（{r}）\n   {o[:300]}")
            ok = False
        r, o = with_mitig([{**MIT, "why": "  "}])
        if r != 1 or "why" not in o:
            print(f"self-test NG: 理由の無い緩和を通した（{r}）"); ok = False
        r, o = with_mitig([{**MIT, "reviewBy": "2020-01-01"}])
        if r != 1 or "まだこの緩和の上に関門が立っていますか" not in o:
            print(f"self-test NG: 期限切れの緩和を通した（{r}）"); ok = False
        waivers.unlink(missing_ok=True)

        # **シェルの書き方の誤りで 1**（2026-09-28・変異試験が見ていなかった経路）。
        # `mktemp -t` の雛形に XXXXXX が無いと Linux（CI）でだけ落ちる
        _keep = verify.read_text(encoding="utf-8")
        verify.write_text(_keep + '\nT=$(mktemp -t harness)\n', encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = check_stages(tpl, verify, None, waivers, gate)
        if rc != 1 or "XXXXXX" not in buf.getvalue():
            print(f"self-test NG: **`mktemp -t` の雛形に XXXXXX が無いのに通した**（exit {rc}）")
            ok = False
        verify.write_text(_keep, encoding="utf-8")

        # 関門の条件の一覧そのものが無ければ落とす
        gate.unlink()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = check_stages(tpl, verify, None, waivers, gate)
        if rc != 2 or "確かめる手段がない" not in buf.getvalue():
            print(f"self-test NG: 条件の一覧が無いのに通した（exit {rc}）"); ok = False
    return ok


#: **道具の自己検査に渡さない環境変数**（この検査自身が、段として回されているときの物）。
#: 渡すと、自己検査の作り物の段が**本物の検査の控えに書かれます**。2026-12-23 の監査で実測:
#: 新しい雛形で全体の検査を回すと、`stage_run.py` の自己検査の段（止まる段・空・負・回数）が
#: 控えに 20 行入り、全部の段が通っているのに未実施 3・中断 1 で落ちた
SELFTEST_ENV_DROP = ("HARNESS_RESULT_FILE", "HARNESS_STAGE_REPORT", "HARNESS_STAGE_PROGRESS", "HARNESS_STAGE_FINDINGS", "HARNESS_RUN_DIR")
#: 道具の自己検査を並べて回す数（2026-12-23）。1本ずつ回すと、段の健全性だけで 254 秒かかっていた
#: （監査の実測）。**回す道具も、網羅の測り方も減らしていません。**並べるだけです
JOBS_ENV = "HARNESS_SELFTEST_JOBS"
COVERAGE_SPLIT = 8      # 道具がこの数以上なら、網羅の計測を子に分けて並べる


def selftest_jobs():
    """並べて回す数。既定は、手元の CPU の半分（1〜4）。機体を占有しないため。"""
    text = os.environ.get(JOBS_ENV, "")
    if text.isdigit() and int(text) > 0:
        return int(text)
    return max(1, min(4, (os.cpu_count() or 2) // 2))


def run_selftest(path):
    """道具の自己検査を1本、子として回す。(終わり方, かかった秒数)。時間切れなら終わり方は None。"""
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, str(path), "--self-test"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=SELFTEST_TIMEOUT,
                           env=selftest_env())
    except subprocess.TimeoutExpired:
        r = None
    return r, time.time() - t0


def selftest_reason(r, limit=12):
    """落ちた自己検査の、落ちた理由の行。

    **最後の1行だけを出すと「self-test: NG」としか出ず、何が落ちたか分かりません**（2026-12-23 の監査:
    たまに落ちる自己検査が、理由を出さずに落ちた）。NG の行を全部と、標準エラーの終わりを出します。
    """
    ng = [l.strip() for l in (r.stdout + "\n" + r.stderr).splitlines()
          if "NG" in l and l.strip() != "self-test: NG"]
    lines = ng[:limit] + ([f"（ほか {len(ng) - limit} 行）"] if len(ng) > limit else [])
    if not lines:
        lines = [l.strip() for l in (r.stderr.strip() or r.stdout.strip()).splitlines()[-limit:]]
    return [l[:300] for l in lines] or [f"出力がありません（終了コード {r.returncode}）"]


def coverage_in_child(path):
    """網羅を、子のプロセスで測る。測り方は self_test_coverage と同じ。測れなければ例外。"""
    r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--coverage-of", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"終了コード {r.returncode}: {(r.stderr.strip().splitlines() or ['出力なし'])[-1][:200]}")
    got = json.loads(r.stdout.strip().splitlines()[-1])
    return tuple(got) if got is not None else None


def in_parallel(fn, items, jobs):
    """fn を並べて回し、**渡した順に** (結果, 例外) を返す。"""
    def one(x):
        try:
            return fn(x), None
        except Exception as e:      # 1本の失敗で、ほかの結果を捨てない。呼ぶ側が問題として出す
            return None, e
    if jobs <= 1 or len(items) <= 1:
        return [one(x) for x in items]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(jobs) as pool:
        return list(pool.map(one, items))


def selftest_env(environ=None):
    """道具の自己検査を起こすときの環境（純粋関数）。検査の控えの置き場などを外した写し。

    git がフックに渡す `GIT_DIR` なども外す（2026-12-23）。共有層の道具は自分でも外すが、
    **案件が自分で書いた道具は外していないかもしれない**ので、起こす側でも守る（`_gitenv.py`）。
    """
    src = os.environ if environ is None else environ
    return {k: v for k, v in without_git(src).items() if k not in SELFTEST_ENV_DROP}


def self_test_coverage(tool_path):
    """その道具の self-test が、本体を何行通るかを返す（2026-09-02 新設）。

    **`stage_check` はそれまで「self-test を持っているか」しか見ていなかった。**
    持っていても中身が薄ければ、何も見ていないのと同じ。実測で分かった例:

      fingerprint_parity   80行中  9行（11%）… 固定具の識別力だけを見ており、
                                              **main() を1行も通っていなかった**
      impl_coverage_check  36行中  7行（19%）… トークン照合の本体が0行
                                              （planttalk が 2026-09-02 に指摘）

    実行行は `ast` で数える（コメントと文字列だけの行を除くため）。
    戻りは (本体の行数, 通った行数) または None（self-test を持たない）。
    """
    import ast as _ast
    import importlib.util as _ilu
    import io as _io
    import contextlib as _ctx

    src = tool_path.read_text(encoding="utf-8")
    try:
        tree = _ast.parse(src)
    except SyntaxError:
        return None
    st = next((n for n in _ast.walk(tree)
               if isinstance(n, _ast.FunctionDef) and n.name == "self_test"), None)
    if st is None:
        return None
    st_lines = set(range(st.lineno, (st.end_lineno or st.lineno) + 1))
    body = {n.lineno for n in _ast.walk(tree)
            if isinstance(n, _ast.stmt) and n.lineno not in st_lines}
    if not body:
        return None

    spec = _ilu.spec_from_file_location(f"_cov_{tool_path.stem}", tool_path)
    mod = _ilu.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        return None

    hit = set()
    name = tool_path.name

    def tr(frame, ev, arg):
        if ev == "line" and frame.f_code.co_filename.endswith(name):
            hit.add(frame.f_lineno)
        return tr

    # **入れ子で呼ばれる**（この道具自身の self-test が main() を通ってここへ来る）。
    # 内側が `settrace(None)` で終わると**外側の計測がそこで止まる**ので、
    # 前の追跡係を保存して戻す。2026-09-04 の実測: この1行が無いために
    # stage_check の網羅が 53%（実は 27% までしか測れていない）と出ていた。
    # **計測そのものが嘘をついていた形**で、この段が捕まえるはずのものだった。
    prev = sys.gettrace()
    # この中で回す自己検査にも、検査の控えの置き場を見せない（selftest_env と同じ理由）
    keep = selftest_env()
    held = {k: os.environ.pop(k) for k in list(os.environ) if k not in keep}
    sys.settrace(tr)
    try:
        with _ctx.redirect_stdout(_io.StringIO()), _ctx.redirect_stderr(_io.StringIO()):
            mod.self_test()
    except SystemExit:
        pass
    except Exception:
        pass
    finally:
        sys.settrace(prev)
        os.environ.update(held)
    return len(body), len(body & hit)


# ─── 段の数（--stages）────────────────────────────────────────────────
#: 段の見出しに付いた関門の札。`step "実装網羅（条件7: …）"` の 7 を拾う
COND_RX = re.compile(r"条件(\d+)")
#: 廃止した条件を名乗っている段。`（参考: 条件2 は … 廃止）` は札ではない
COND_SKIP = "参考"

WAIVER_KEYS = ("why", "reviewBy")


#: `mktemp -t <雛形>` に `XXXXXX` が無い形。**GNU の mktemp（Linux・CI）で落ちます**
MKTEMP_RX = re.compile(r"mktemp\s+(?:-[^\s-]*\s+)*-t\s+([^\s\"')|;&`]+)")


def bad_mktemp(path):
    """`mktemp -t` の雛形に `XXXXXX` が無いものを挙げる（2026-09-19）。

    **macOS では通り、Linux では落ちます。**GNU の mktemp は `-t` の雛形に
    `XXXXXX` を要求し、無いと `too few X's in template` で失敗します。

    実害（2026-09-19・planttalk の CI）: `FAILED_LIST` が作れず、
    **「まだ測れない」の宣言が黙って効かなくなっていました。**
    手元（macOS）では通るので、**押すまで気づけません。**私が書いた行でした。
    """
    out = []
    for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines()):
        if line.lstrip().startswith("#"):
            continue
        m = MKTEMP_RX.search(line)
        if m and "XXX" not in m.group(1):
            out.append((i + 1, m.group(1), line.strip()[:70]))
    return out


def broken_continuations(path):
    """**行継続（`\\`）が注釈や空行で断ち切られていないか**（design-harness #129）。

    `bash -n` は通ります。**構文としては正しい**からです。しかし実行すると、

    - 前の段は**続きの引数を黙って失い**、別の検査になります
    - 宙に浮いた続きの行を shell が**コマンドとして実行**し、`set -e` で止まります

    実害（2026-09-19）: `ac0d8d1` で足した段が「共有されているか」の
    `--conflict \\` の直後に入り、その段が `--shared` と `--registry` を失い、
    宙に浮いた行が `--shared: command not found` で 127 になりました。
    **以降の段が1つも走りません。**

    **私がこれを作り、`bash -n` で確かめて通したつもりになっていました。**
    """
    out = []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for i, line in enumerate(lines):
        code = line.split("#", 1)[0] if not line.lstrip().startswith("#") else ""
        if not code.rstrip().endswith("\\"):
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if nxt.lstrip().startswith("#") or not nxt.strip():
            out.append((i + 1, line.strip()[:70], nxt.strip()[:50] or "(空行)"))
    return out


def template_stages(path):
    """元ファイルに並んでいる段を「見出し → 走らせるファイル名の集合」で返す。

    **道具名ではなくファイル名で持つ。** 案件は `$HARNESS/tools/design_check.py`
    ではなく案件シム（`design/design_check.py`）を呼ぶことがあり、道具名で
    照合すると**シム経由の段を「無い」と誤判定する**（2026-09-04 に self-test で
    発覚。この道具が捕まえるはずの偽の赤だった）。

    コメントアウトされた段（`# step "静的解析" {{…}}`）は数えない。
    案件が具体化するひな形であって、走る段ではない。
    """
    # **段は「見出しの行」ではなく「次の段までの塊」。**（2026-09-06・#84）
    # 見出しの1行だけを見ていたため、`bash -c '…'` の中で呼ぶ道具が段の識別から
    # 漏れていた。実測: 「鮮度（条件4）」は `machine_scope.py --owns` しか持たず、
    # **実際に測る figma_freshness.py が識別に入っていなかった**
    out, label, buf = {}, None, []
    lines = logical_lines(logical_text(path.read_text(encoding="utf-8")))
    for line in lines + [None]:
        # **後始末の目印は、段が始まってからだけ見る**（2026-09-28）。出口の処理を関数
        # （finish）にまとめて先頭で定義したら、その中の `if [ "$FAILED" -ne 0 ]` で
        # 1 段目より前に読むのをやめ、**元ファイルの段を 0 と読んだ**
        if line is not None and label is not None and TAIL_RX.match(line):
            line = None                  # **ここから先は後始末。段ではない**
        m = STEP_RX.match(line) if line is not None else None
        if m or line is None:
            if label is not None:
                out[label] = invocations("\n".join(buf))
            if line is None:
                break
            label, buf = m.group(1), [m.group(2)]
            continue
        if label is not None:
            buf.append(line)
    return out


#: 呼び出しの長い旗（`--stages` `--style` …）。**同じ道具を共有する段を分ける**のに使う
FLAG_RX = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]*)")


def invocations(text):
    """1つの段が呼ぶ「(ファイル名, 旗の集合)」の集合（2026-09-06・#84）。

    **ファイル名だけでは、同じ道具を別の引数で呼ぶ段を区別できません。**
    実測: FlashEnglish は `verify.sh` で `stage_check.py --stages`、CI で
    `stage_check.py --verify` を呼んでいます。名前だけで照合すると**片方しか
    回していなくても両方走っていることになります**（`exporter_check.py` は
    `--style` / `--samples` / `--pages` / 素の4段で共有）。

    旗はその行に出てくるもの全部を持ち、**どれが段を分けるか**は
    `distinguishing()` が元ファイルから導きます（一覧を手で書かない）。
    """
    flags = frozenset(FLAG_RX.findall(text))
    return {(n, flags) for n in FILE_RX.findall(text) if n not in NOT_EVIDENCE}


def distinguishing(stages):
    """道具ごとに「段を分ける旗」を**導く**（2026-09-06・#84）。

    その道具を使う段が1つだけなら、分ける旗は要りません（今までどおり名前で照合）。
    複数あるなら、**段によって有無が変わる旗**だけが識別に効きます。
    全部の段に共通の旗（`--config` など）は識別に使いません。
    """
    by_tool = {}
    for tools in stages.values():
        for name, flags in tools:
            by_tool.setdefault(name, []).append(flags)
    out = {}
    for name, sets in by_tool.items():
        if len(sets) < 2:
            out[name] = frozenset()
            continue
        common = frozenset.intersection(*sets)
        out[name] = frozenset().union(*sets) - common
    return out


def key_of(name, flags, dist):
    """照合の鍵。道具名と、**その道具で段を分ける旗**だけを見る。"""
    return (name, flags & dist.get(name, frozenset()))


#: 段の識別に使わない名前。**どの案件も必ず持っている**ので、これで一致しても
#: 「その段が走っている」証拠にならない（2026-09-06 実測: qnd は stage_check を
#: 1度も呼んでいないのに、雛形の引数 `--verify design/verify.sh` と自分の verify.sh が
#: 当たって「段の健全性」「段の数」の2段が走っていることになっていた）
NOT_EVIDENCE = {"verify.sh"}


def logical_text(text):
    """コメント行を落とした本文。**案件側もひな形側と同じ目で見る。**

    2026-09-06 の実測: ひな形側（`template_stages`）は `logical_lines` を通して
    コメントアウトされた段を数えないのに、案件側は本文を丸ごと正規表現に掛けていた。
    そのため **段を消すと赤・コメントにすると緑**という、いちばん起きやすい外し方だけが
    素通りしていた（合成で再現）。走らない行に書かれた道具名は証拠にならない。

    行の途中の `#` は落とさない（引用符の中の `#` と区別できないため）。
    """
    return "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))


def project_tools(verify_path, ci_dir):
    """この案件が実際に走らせているファイル名を集める。

    `verify.sh` だけでなく **CI の YAML も見る**。段は片方にしか無いことがある
    （鮮度は担当機だけ、実装網羅は CI だけ、など）。

    **コメント行は数えない**（`logical_text`）。**`verify.sh` も数えない**
    （`NOT_EVIDENCE`。どの案件も持っているので識別力がゼロ）。
    """
    seen, where = set(), {}

    def eat(text, src):
        for line in logical_lines(logical_text(text)):
            for name, flags in invocations(line):
                seen.add((name, flags))
                where.setdefault((name, flags), src)

    if verify_path.exists():
        eat(verify_path.read_text(encoding="utf-8"), verify_path.name)
    if ci_dir and ci_dir.exists():
        for y in sorted(ci_dir.glob("*.yml")) + sorted(ci_dir.glob("*.yaml")):
            eat(y.read_text(encoding="utf-8", errors="ignore"), y.name)
    return seen, where


#: 外した段の宣言に要る欄（#120）。**「代わりは無い（穴のまま）」も通してよいが、
#: 期限つきで明示的に書かせる**。黙って減るのを止めるのが目的
DROPPED_KEYS = ("why", "かわりに", "reviewBy")


def _dropped_decls(waivers_path):
    """`stages.json` の `外した` を読む（#120）。"""
    if not waivers_path or not Path(waivers_path).exists():
        return {}
    try:
        d = json.loads(Path(waivers_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out = d.get("外した")
    return out if isinstance(out, dict) else {}


def removed_stages(verify_path):
    """**この変更で `verify.sh` から消えた段の見出し**を返す（#120・2026-09-12）。

    `notHere` は「ひな形にあって案件に無い段」を宣言させますが、**案件が独自に
    足した段を外したとき**は、ひな形に無いので「元から無い」扱いになり、
    **穴として残りません。**

    実害（PlantTalk・2026-09-12）: デザインを作り直す決定に伴って「ゴールデン
    （見た目の回帰）」の段を外し、**代わりを入れませんでした。** その時点で関門が
    走らせるテストは 0 本になりましたが、`verify.sh` は「21段すべて緑」と
    報告し続けました。**同じ日に4段を外して、代わりが1つも要求されませんでした。**

    **宣言に頼らず git から導きます。** 「外した」を人が覚えて書く形にすると、
    忘れた分がそのまま穴になります（`$これから作る` の裏返しが無かったのが根）。
    比べる先は**既定ブランチとの分岐点**です（自分の作業で消したものだけを見る）。
    """
    root = verify_path.resolve().parent.parent

    def git(*args):
        try:
            r = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=30)
            return r.stdout if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None

    head = None
    for ref in ("origin/HEAD", "origin/main", "origin/master"):
        if git("rev-parse", "--verify", "-q", ref):
            head = git("merge-base", ref, "HEAD")
            break
    if not head:
        return None                      # **数えられないときは言わない**（断定しない）
    base = head.strip()
    try:
        rel = verify_path.resolve().relative_to(root).as_posix()
    except ValueError:
        return None
    before = git("show", f"{base}:{rel}")
    if before is None:
        return None                      # そのとき無かった（新設）
    was = set()
    for line in logical_lines(logical_text(before)):
        m = STEP_RX.match(line)
        if m:
            was.add(m.group(1))
    now = {m.group(1) for line in logical_lines(
        logical_text(verify_path.read_text(encoding="utf-8")))
        if (m := STEP_RX.match(line))}
    now_n = {_norm_label(x) for x in now}

    # **改名は「外した」ではない**（2026-09-15・aub で実物に当てて分かった）。
    # 見出しを変えただけで道具の呼び出しが今も在るなら、仕事は続いている。
    # 見出しだけで判定すると、改名のたびに宣言を求めることになる。
    #
    # **呼び出しが読めない段（`{{flutter test}}` のような案件固有のコマンド）は
    # 判定できないので、そのまま「外した」として報告する。**
    # 「分からないから通す」にはしない（0件は見ていない、の系）。
    def invs(text):
        out, label, buf = {}, None, []
        ls = logical_lines(logical_text(text))
        for line in ls + [None]:
            # 後始末の目印は、段が始まってからだけ見る（template_stages と同じ）
            if line is not None and label is not None and TAIL_RX.match(line):
                line = None              # **ここから先は後始末。段ではない**
            m = STEP_RX.match(line) if line is not None else None
            if m or line is None:
                if label is not None:
                    out[label] = invocations("\n".join(buf))
                if line is None:
                    break
                label, buf = m.group(1), [m.group(2)]
            elif label is not None:
                buf.append(line)
        return out

    was_inv = invs(before)
    # 同じ道具の別モードを区別する旗だけを照合に使う。補助的な旗の追加は改名を壊さない。
    dist = distinguishing(was_inv)
    now_inv = set()
    now_calls = set()
    for v in invs(verify_path.read_text(encoding="utf-8")).values():
        now_calls |= set(v)
        now_inv |= {key_of(name, flags, dist) for name, flags in v}
    gone = set()
    for x in was:
        if _norm_label(x) in now_n:
            continue
        had = {key_of(name, flags, dist) for name, flags in was_inv.get(x) or ()}
        if had and had <= now_inv:
            before_calls = set(was_inv.get(x) or ())
            changed = [(name, sorted(flags - new_flags), sorted(new_flags - flags))
                       for name, flags in before_calls for new_name, new_flags in now_calls
                       if name == new_name and key_of(name, flags, dist) == key_of(new_name, new_flags, dist)
                       and flags != new_flags]
            if changed:
                print(f'検査段の改名・引数変更: {x} / (道具, 外した旗, 足した旗): {changed}')
            continue                     # 見出しを変えただけ（道具は今も走る）
        gone.add(x)
    return gone


def project_stages(verify_path, ci_dir):
    """**この案件の段を「見出し → 走らせるファイル名」で返す**（#112・2026-09-11）。

    それまで案件側は `project_tools` で**ファイル名の集合**しか持っておらず、
    段の同定が「走らせるファイル名が在るか」だけでした。そのため
    **同じ道具を呼ぶ段どうしを取り違えます。**

    実害（PlantTalk・2026-09-11 に1日で4回）: `verify.sh` から道具の参照を
    grep で 0 件にしても「走っているのに `stages.json` で不在と宣言されています。
    宣言のほうが古くなっています。消してください」と出る。指示どおり宣言を消すと、
    **実際には走っていないのに宣言も無い**状態になり、
    「元ファイルにあってこの案件に無い段」を拾う仕組みが取り違えた分だけ穴になる。
    **黙って落ちた段と区別が付かなくなる。**

    CI の YAML は `- name: <見出し>` を段の見出しとして読みます。
    """
    out = {}

    def eat_sh(text):
        label, buf = None, []
        lines = logical_lines(logical_text(text))
        for line in lines + [None]:
            m = STEP_RX.match(line) if line is not None else None
            if m or line is None:
                if label is not None:
                    out.setdefault(label, set()).update(invocations("\n".join(buf)))
                if line is None:
                    break
                label, buf = m.group(1), [m.group(2)]
            elif label is not None:
                buf.append(line)

    def eat_yaml(text):
        label, buf = None, []
        for line in text.split("\n") + [None]:
            m = re.match(r"^\s*-?\s*name:\s*(.+?)\s*$", line) if line is not None else None
            if m or line is None:
                if label is not None:
                    out.setdefault(label, set()).update(invocations("\n".join(buf)))
                if line is None:
                    break
                label, buf = m.group(1).strip("\"'"), []
            elif label is not None:
                buf.append(line)

    if verify_path.exists():
        eat_sh(verify_path.read_text(encoding="utf-8"))
    if ci_dir and ci_dir.exists():
        for y in sorted(ci_dir.glob("*.yml")) + sorted(ci_dir.glob("*.yaml")):
            eat_yaml(y.read_text(encoding="utf-8", errors="ignore"))
    return out


def _norm_label(s):
    """見出しの揺れを吸収する（全角括弧・空白・記号を落として比べる）。"""
    return re.sub(r"[\s（）()・:：/／、。.*`\"']+", "", str(s or ""))


def _conditions_of(label):
    """段の見出しから関門の条件番号を拾う。「参考:」と書いてあれば札ではない。"""
    if COND_SKIP in label:
        return set()
    return set(COND_RX.findall(label))


def prepush_tools(path):
    """push 前のフックが呼んでいる道具の名前。"""
    if not path or not path.exists():
        return None
    return set(FILE_RX.findall(path.read_text(encoding="utf-8", errors="ignore")))


def resolve_prepush(root, given):
    """この案件で実際に働く push 前フックの場所を返す。

    `(パス, 配られるか)` を返す。**`.git/hooks/` に置いたフックは git の追跡外**で、
    その機体にしか無い。実測（2026-09-04）: planttalk は `core.hooksPath` を
    設定しておらず、フックが `.git/hooks/pre-push` にだけあった。
    **他の機体には1行も配られていない。**
    """
    # **明示で渡されたものを最優先します**（#103）。
    # `--prepush` で場所を教えても `core.hooksPath` に負けていたため、
    # 案件がリポジトリの直下に無いと**教える手段が無い**状態でした。
    if given and Path(given).exists():
        return Path(given), True

    # **`core.hooksPath` の相対は、リポジトリの根からです**（#103）。
    # `root` からの相対として繋いでいたため、案件がリポジトリの直下に無いと
    # （QnD は `site/design/harness/verify.sh`）`site/design/.githooks/pre-push`
    # という**存在しない場所**を見て「フックがありません」と出ていました。
    # **`GIT_DIR` があると、git は渡した場所をそのまま根と答えます**（2026-12-23）。根を探す git には渡しません
    top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", env=other_repo())
    base = Path(top.stdout.strip()) if top.returncode == 0 and top.stdout.strip() \
        else Path(root)

    r = subprocess.run(["git", "-C", str(root), "config", "core.hooksPath"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=other_repo())
    hp = r.stdout.strip() if r.returncode == 0 else ""
    if hp:
        d = Path(hp)
        return ((d if d.is_absolute() else base / d) / "pre-push"), True
    local = base / ".git" / "hooks" / "pre-push"
    if local.exists():
        return local, False
    return (base / ".githooks" / "pre-push"), True


def check_prepush(template, project, waivers, shared=True):
    """元ファイルの push 前フックが呼ぶ道具が、案件のフックにもあるかを見る。

    2026-09-04 新設（#60）。**`verify.sh` と CI だけを見ていたので、
    push 前のフックから段が落ちているのが見えなかった。**

    実測: `pin_check.py` を呼ぶ行を持っていたのは3案件のうち aub だけ
    （FlashEnglish と planttalk は0箇所）。しかもその aub でも
    `2>/dev/null || true` で**出力を捨てて必ず成功**していた。
    結果、ピンが枝の途中で16コミット遅れたまま誰も気づかなかった。
    """
    want = prepush_tools(template)
    if not want:
        return []
    got = prepush_tools(project)
    if got is not None and not shared:
        return [f"  push 前のフックが**追跡外の場所**にあります: {project}\n"
                f"    `core.hooksPath` が設定されていないので、"
                f"git の管理下にありません。\n"
                f"    **他の機体には1行も配られていません。**\n"
                f"    直す: cp {template} .githooks/pre-push && "
                f"git config core.hooksPath .githooks"]
    if got is None:
        return [f"  push 前のフックがありません: {project}\n"
                f"    元ファイル（{template}）は {len(want)} 本の道具を呼びます。\n"
                f"    **押す前に何も見ていない状態です。**\n"
                f"    入れる: cp {template} {project} && chmod +x {project}"]
    missing = sorted(want - got)
    errs = []
    for name in missing:
        if name in waivers:
            continue
        errs.append(f"  push 前のフックが `{name}` を呼んでいません: {project}\n"
                    f"    元ファイルには入っています。**この案件では誰も見ていません。**")
    # 握り潰しの形（出力を捨てて必ず成功）も見る
    text = project.read_text(encoding="utf-8", errors="ignore")
    for name in sorted(want & got):
        for bad in (f"{name} 2>/dev/null", f"{name} || true"):
            if bad in text:
                errs.append(f"  push 前のフックが `{name}` を握り潰しています"
                            f"（`{bad}`）。\n"
                            f"    **回っていますが、結果を誰も見ていません。**")
    return errs


#: 終了コードを消す書き方。`| tail` はパイプの最後の終了コードに置き換わり、`|| true` は必ず 0
NEUTER_RX = re.compile(r"\|\s*(?:tail|head|grep|sed|awk|cat|tee)\b|\|\|\s*(?:true|:|echo)\b")


def check_neutered(verify, live):
    """案件の verify.sh で、**関門の条件を測る道具**の呼び出しが終了コードを消していないか（#77）。

    planttalk 2026-09-05:
        check_render_gaps.py ... 2>&1 | tail -3 || true        ← 条件5
        impl_coverage_check.py ... | grep -E "..." || true      ← 条件7
    **パイプで終了コードが tail / grep のものに置き換わり、さらに || true で消える。
    落ちようがない。** 187行目には「失敗にはしません（段階適用）」と書いてあったが、
    条件5 と 7 は廃止されていない生きた関門。「関門ではない」と書きたいなら note を使う。

    同じファイルの `design_check.py --all 2>&1 || true` は**誤検出ではない**：出力を
    読み直して違反を数えている。行の形だけでは区別できないので、**関門の道具に限る**
    （関門でない道具は注意止まり）。set -o pipefail があればパイプは消えないので見ない。
    """
    if not verify.exists():
        return []
    tools = set()
    for c in live.values():
        for name in c.get("測る道具", []) if isinstance(c, dict) else []:
            tools.add(Path(name).name)
    if not tools:
        return []
    text = verify.read_text(encoding="utf-8", errors="ignore")
    pipefail = "pipefail" in text
    errs = []
    for ln in logical_lines(text):
        s = ln.strip()
        if s.startswith("#"):
            continue
        hit = [tname for tname in tools if tname in s]
        if not hit:
            continue
        # **全部の一致を見る。** pipefail があってもパイプの後ろの `|| true` は終了コードを消す
        # （planttalk は set -euo pipefail のうえで `| tail -3 || true` と書いていた）
        found = [m.group(0).strip() for m in NEUTER_RX.finditer(s)
                 if m.group(0).startswith("||") or not pipefail]
        if not found:
            continue
        errs.append(f"  関門の道具 `{hit[0]}` の呼び出しが終了コードを消しています"
                    f"（`{' '.join(found)}`）:\n    {s[:100]}\n"
                    f"    **回っていますが、落ちようがありません。** 関門でないなら note で呼んでください。")
    return errs


def matrix(template, projects):
    """段 × 案件の行列を**導出**する（2026-09-06 新設・#76）。

    #76 は「作った36段のうち13段が4案件のどこでも動いていない」という**実測**から
    生まれましたが、**その行列を出す手段がリポジトリにありませんでした**。
    PLAN.md に測った日の値が1行残っているだけで、次に知りたくなったら人が手で組み直す
    ことになります。**「宣言しない。導出する」に反したまま**でした。

        python3 tools/stage_check.py --matrix ~/dev/aub-familywalk ~/dev/FlashEnglish

    案件ごとに `design/verify.sh` と `.github/workflows/` を読み、雛形の段が
    走っているか（○）・理由つきで不在か（宣言）・宣言も無く落ちているか（**×**）を出します。
    最後に**どの案件でも走っていない段**を名指しします（0件なら0件と言う）。
    """
    if not template.exists():
        print(f"元ファイルがありません: {template}", file=sys.stderr)
        return 2
    stages = template_stages(template)
    if not stages:
        print(f"元ファイルから段を読めません: {template}", file=sys.stderr)
        return 2
    if not projects:
        print("案件が1つも渡されていません。**0件は「全部動いている」ではありません。**",
              file=sys.stderr)
        return 2

    # 名前は `missing` にしない。**溜めた指摘の一覧ではなく「測れなかった場所」**で、
    # 見てから帰るわけではない（swallow_check がその名前を指摘の一覧として見る）
    cols, unmeasurable = [], []
    for d in projects:
        d = Path(d).expanduser()
        verify = d / "design" / "verify.sh"
        if not verify.exists():
            unmeasurable.append(str(d))
            continue
        have, _ = project_tools(verify, d / ".github" / "workflows")
        try:
            waived = set(json.loads((d / "design" / "stages.json").read_text(
                encoding="utf-8")).get("notHere") or {})
        except (OSError, json.JSONDecodeError):
            waived = set()
        cols.append((d.name, have, waived))
    for m in unmeasurable:
        print(f"注意: {m} に design/verify.sh がありません（測れないので列に出しません）")
    if not cols:
        print("測れる案件が1つもありません。**空振りです。**", file=sys.stderr)
        return 2

    width = max(len(s) for s in stages)
    print(f"段 × 案件（雛形 {len(stages)}段 / 案件 {len(cols)}件）"
          f"  ○=走っている  宣=理由つきで不在  **×**=宣言も無く落ちている")
    print("  " + "段".ljust(width) + " | " + " | ".join(n for n, _, _ in cols))
    # **判定は check_stages と同じ規則にする。** 片方だけ厳しくすると、同じファイルの
    # 2つの口が違う答えを出す（#29 の「表示と集計の食い違い」と同じ形）
    dist = distinguishing(stages)
    nowhere, silent = [], []
    for label, tools in stages.items():
        want = {key_of(n, f, dist) for n, f in tools}
        marks, ran_any, all_waived = [], False, True
        for _n, have, waived in cols:
            if want & {key_of(n, f, dist) for n, f in have}:
                marks.append("○"); ran_any = True; all_waived = False
            elif label in waived:
                marks.append("宣")
            else:
                marks.append("**×**"); all_waived = False
        if not ran_any:
            (nowhere if all_waived else silent).append(label)
        print("  " + label.ljust(width) + " | " + " | ".join(marks))
    print(f"\nどの案件でも走っていない段: {len(nowhere) + len(silent)} 件"
          f"（全案件が理由つきで宣言 {len(nowhere)} / **宣言も無い {len(silent)}**）")
    for s in nowhere:
        print(f"  - {s}（全案件が理由つきで不在を宣言）")
    for s in silent:
        print(f"  - **{s}**（宣言も無く落ちている案件がある）")
    return 0


TEMPLATE_KEY = "$元ファイルの版"


#: 試験のデータを書くときは **`newline="\n"` を付けます**（2026-09-10・Windows の実測）。
#: `write_text(..., encoding="utf-8")` は **Windows のテキストモードで `\n` を `\r\n` に変えます。**
#: **改行そのものを試すコードでは、これが試験を壊しました**——CRLF 化のつもりで
#: `replace(b"\n", b"\r\n")` を当てると **`\r\r\n`** ができ、ハッシュが一致しませんでした。
#: `str(Path)` と同じ「**機体で結果が変わる書き方**」の仲間です。
def template_digest(template: Path) -> str:
    """元ファイルのハッシュ。**中身そのものから導く**（手で書かない）。

    **改行を揃えてから取ります**（2026-09-10・Windows の実測）。
    生バイトを SHA-256 していたため、**Windows では原理的に通りませんでした**:

        作業ツリー（CRLF・22,611 バイト）  → 4d6430b5013e4fb0   ← 検査が「いま」と言う値
        git の blob（LF・22,285 バイト）    → b543422a62a1bea9   ← 案件の記録と一致

    **差はちょうど 326 バイト＝`\r` の数**でした。`core.autocrlf` が効いている機体では
    作業ツリーが CRLF になるので、**ハッシュを打ち直しても、打ち直した先が LF の値なら
    また落ちます。** 直せない関門は `--no-verify` を選ばせるだけです（#103・#80 と同じ形）。

    **改行の違いは中身の違いではありません。** `\r\n` と `\r` を `\n` に畳んでから取ります。
    LF の機体では**値が変わらない**ので、記録済みのハッシュはそのまま使えます。
    """
    raw = template.read_bytes()
    return hashlib.sha256(
        raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()[:16]


def check_template_sync(template: Path, waivers_path: Path):
    """**元ファイルが変わったのに、この案件が見ていない**状態を落とす（#95）。

    ## 実害（2026-09-07・これが立った理由そのもの）

    `ci/verify.sh.template` の鮮度の段を `exit 1` → `exit 2` に直した（`851f586`）。
    **案件は2つとも `1` のままだった。** 気づいたのは、たまたま `FIGMA_TOKEN` を
    渡さずに走らせたからで、**検査は1つも鳴らなかった。**

    ## なぜ段の一覧では捕まらないか

    `--stages` は**段が在るか**を見ている。**段の中身は見ていない。**
    **段が消えるのは捕まえられるが、段が腐るのは捕まえられない。**
    案件は古い版を走らせ続け、CI は緑のまま。

    ## 全文一致では落とせない

    案件ごとの差（`--owns` の対象・案件固有の段・パスの読み替え）は**正当**。
    だから**中身を比べるのではなく、「元ファイルが変わったことに気づいたか」を見る。**
    ハッシュが変われば落とし、**人（か AI）が差分を読んでから版を書き換える**。
    書き換えることが「見た」の記録になる。

    **これは「同じであること」を求める検査ではない。**「見たこと」を求める検査。
    """
    if not template.exists():
        print(f"元ファイルがありません: {template}", file=sys.stderr)
        return 2
    now = template_digest(template)

    rec = {}
    if waivers_path and waivers_path.exists():
        try:
            rec = json.loads(waivers_path.read_text(
                encoding="utf-8")).get(TEMPLATE_KEY) or {}
        except (OSError, json.JSONDecodeError) as e:
            print(f"宣言が読めません: {waivers_path}: {e}", file=sys.stderr)
            return 2
    else:
        print(f"宣言がありません: {waivers_path}\n"
              f"  **確かめられないので落とします。**0件ではありません", file=sys.stderr)
        return 2

    # 旧い名前（`指紋`）で記録した案件も読めるようにしておく（2026-09-10 の言い換え）。
    # **書くのは新しい名前だけ**。読むほうだけ両方見る（機体ごとに版が揃わない期間があるため）。
    was = rec.get("ハッシュ") or rec.get("指紋")
    if not was:
        print(f"**元ファイルの版を、この案件が記録していません。**\n"
              f"  `{waivers_path}` に次を足してください:\n"
              f'    "{TEMPLATE_KEY}": {{"ハッシュ": "{now}", '
              f'"確かめた版": "<design/harness の sha>", "確かめた日": "<YYYY-MM-DD>"}}\n'
              f"  **足す前に元ファイルを一度読んでください。**"
              f"記録は「同じにした」ではなく「見た」の意味です", file=sys.stderr)
        return 1
    if was == now:
        print(f"元ファイルの版: 見たときから変わっていません（ハッシュ {now}）")
        return 0

    seen = rec.get("確かめた版") or "<記録なし>"
    print(f"**元ファイルが変わっています。この案件はまだ見ていません。**\n"
          f"  この案件が見たハッシュ: {was}（{rec.get('確かめた日', '日付なし')}・"
          f"harness {seen}）\n"
          f"  いまのハッシュ:        {now}\n"
          f"  差分を読んでください:\n"
          f"    git -C design/harness log -p {seen}..HEAD -- ci/verify.sh.template\n"
          f"  **この案件に要るものを入れてから**、`{TEMPLATE_KEY}` のハッシュを"
          f"`{now}` に書き換えてください。\n"
          f"  **要らないなら要らないと分かった上で書き換えてください。**"
          f"書き換えが「見た」の記録です", file=sys.stderr)
    return 1


def _na_keys(waivers_path):
    """`条件の適用外` に宣言されている条件番号（#102）。"""
    if not waivers_path or not Path(waivers_path).exists():
        return set()
    try:
        d = json.loads(Path(waivers_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    na = d.get("条件の適用外")
    return set(na) if isinstance(na, dict) else set()


def check_stages(template, verify, ci_dir, waivers_path, gate_path, prepush=None,
                 prepush_template=None):
    """元ファイルの段が、この案件から黙って落ちていないかを見る。"""
    if not template.exists():
        print(f"元ファイルがありません: {template}", file=sys.stderr)
        return 2
    stages = template_stages(template)
    if not stages:
        print(f"元ファイルから段を読めませんでした: {template}", file=sys.stderr)
        return 2

    # **行継続が注釈や空行で断ち切られていないか**（#129）。
    # `bash -n` は通るのに、実行すると前の段が引数を失い、宙に浮いた行で止まります
    cont = []
    for f in (template, verify):
        if f and f.exists():
            for ln, cur, nxt in broken_continuations(f):
                cont.append(f"  {f.name}:{ln} **行継続が断ち切られています**\n"
                            f"      この行: {cur}\n"
                            f"      次の行: {nxt}\n"
                            f"      前の段が引数を黙って失い、宙に浮いた行で止まります"
                            f"（`bash -n` は通ります）")
    # **`mktemp -t` の雛形に XXXXXX が無いか**（2026-09-19）。macOS では通り Linux で落ちる
    for f in (template, verify):
        if f and f.exists():
            for ln, tpl, src in bad_mktemp(f):
                cont.append(f"  {f.name}:{ln} **`mktemp -t {tpl}` に `XXXXXX` がありません**\n"
                            f"      {src}\n"
                            f"      GNU の mktemp（Linux・CI）は `too few X's in template` で"
                            f"落ちます。**macOS では通るので手元で気づけません**")
    if cont:
        print("\n".join(cont), file=sys.stderr)
        print(f"NG: shell の書き方が {len(cont)} か所おかしいです", file=sys.stderr)
        return 1
    have, where = project_tools(verify, ci_dir)
    # **見出しでも突き合わせる**（#112）。ファイル名だけだと、同じ道具を呼ぶ
    # 段どうしを取り違える
    proj = project_stages(verify, ci_dir)
    proj_labels = {_norm_label(x) for x in proj}
    tpl_labels = {_norm_label(x) for x in stages}

    live = {}
    if gate_path and gate_path.exists():
        try:
            live = json.loads(gate_path.read_text(
                encoding="utf-8")).get("生きている条件", {})
        except (OSError, json.JSONDecodeError) as e:
            print(f"関門の条件が読めません: {gate_path}: {e}", file=sys.stderr)
            return 2
    else:
        print(f"関門の条件がありません: {gate_path}\n"
              f"  `python3 tools/gen_gate.py` で生成してください。"
              f"**条件が何件かを確かめる手段がない状態です。**", file=sys.stderr)
        return 2

    waivers = {}
    if waivers_path and waivers_path.exists():
        try:
            waivers = json.loads(waivers_path.read_text(
                encoding="utf-8")).get("notHere", {})
        except (OSError, json.JSONDecodeError) as e:
            print(f"段の宣言が読めません: {waivers_path}: {e}", file=sys.stderr)
            return 2

    # **外した段を穴として残す**（#120）。宣言に頼らず git から導く
    dropped = _dropped_decls(waivers_path)
    gone_stages = removed_stages(verify)
    dist = distinguishing(stages)
    errs, waived, ran, ci_only, mismatched = [], [], [], [], []
    covered = set()          # この案件で実際に測っている関門の条件
    claimed = set()          # 元ファイルが測ると言っている条件

    for label, tools in stages.items():
        conds = _conditions_of(label)
        claimed |= conds
        if not tools:
            # 走らせるファイルが読めない段（案件固有のコマンド）。
            # **見出しで突き合わせる**（#119・2026-09-12）。
            #
            # それまでは**分母から外していました**（`flutter test` は案件ごとに
            # 形が違うため）。その結果、**ひな形のテストの段が誰にも要求されず**、
            # PlantTalk では関門が走らせるテストが 0 本になっても
            # 「21段すべて緑」と報告し続けました。アプリが起動して即座に壊れている
            # 状態を2回通し、**どちらもユーザーが実機で見つけました**。
            #
            # 中身（どのコマンドか）は案件の自由。**在るかどうかだけ**を見ます。
            if _norm_label(label) in proj_labels:
                ran.append(label)
                covered |= conds
                if label in waivers:
                    errs.append(f"  「{label}」は走っているのに、"
                                f"{waivers_path.name} で不在と宣言されています。\n"
                                f"    宣言のほうが古くなっています。消してください。")
                continue
            w = waivers.get(label)
            if not isinstance(w, dict):
                errs.append(
                    f"  「{label}」が この案件にありません（宣言もありません）。\n"
                    f"    元ファイル: {template}\n"
                    f"    **中身は案件ごとに違ってよいので、見出しだけ合わせてください**"
                    f"（例: `step \"{label}\"  flutter test`）。\n"
                    f"    走らせないなら {waivers_path.name} に理由と期限を"
                    f"書いてください。**黙って落ちた段と区別が付きません。**")
                continue
            missing = [k for k in WAIVER_KEYS if not str(w.get(k, "")).strip()]
            if missing:
                errs.append(f"  「{label}」の宣言に {' / '.join(missing)} が"
                            f"ありません（理由と棚卸しの期限は必須）。")
                continue
            waived.append(label)
            continue
        want = {key_of(n, f, dist) for n, f in tools}
        hit = [k for k in have if key_of(*k, dist) in want]
        # **見出しが案件に在れば、それがいちばん強い証拠**（#112）
        label_here = _norm_label(label) in proj_labels
        if hit and not label_here:
            # 見出しが無いのに道具だけ当たった。**その道具を呼んでいる案件の段が、
            # 元ファイルの別の段の見出しを名乗っているなら、これは取り違え**。
            # 案件が見出しを変えただけの場合（元ファイルのどの段にも当たらない
            # 見出しから呼ばれている）は、これまでどおり「走っている」とみなす
            owners = {pl for pl, invs in proj.items()
                      if any(key_of(*k, dist) in want
                             for k in invs if isinstance(k, tuple))}
            if owners and all(_norm_label(o) in tpl_labels for o in owners):
                hit = []
        if not hit:
            # 名前は合うのに旗が合わない＝**同じ道具を別の引数で呼んでいる**。
            # 段が抜けているのか、同じ目的の別表現なのかを人が見分けられるよう名指しする
            names = {n for n, _ in tools}
            near = [k for k in have if k[0] in names]
            if near:
                exp = " / ".join(sorted(x for n, fs in tools for x in (fs & dist.get(n, frozenset())))) 
                got = " / ".join(sorted({x for k in near for x in (k[1] & dist.get(k[0], frozenset()))}))
                mismatched.append((label, exp or "（旗なし）", got or "（旗なし）"))
        if hit:
            ran.append(label)
            # **手元の verify.sh で走るか、CI だけで走るか。**（2026-09-06・#87）
            # 手元で verify.sh を回して緑でも、CI が落ちることがある。実際に落とした
            srcs = {where.get(k) for k in hit}
            if verify.name not in srcs:
                ci_only.append((label, " / ".join(sorted(s for s in srcs if s))))
            covered |= conds
            if label in waivers:
                errs.append(f"  「{label}」は走っているのに、"
                            f"{waivers_path.name} で不在と宣言されています。\n"
                            f"    宣言のほうが古くなっています。消してください。")
            continue

        w = waivers.get(label)
        if not isinstance(w, dict):
            errs.append(f"  「{label}」が この案件にありません（宣言もありません）。\n"
                        f"    元ファイル: {template}\n"
                        f"    当てはまらないなら {waivers_path.name} に理由を"
                        f"書いてください。**黙って落ちた段と区別が付きません。**")
            continue
        missing = [k for k in WAIVER_KEYS if not str(w.get(k, "")).strip()]
        if missing:
            errs.append(f"  「{label}」の宣言に {' / '.join(missing)} が"
                        f"ありません（理由と棚卸しの期限は必須）。")
            continue
        if str(w["reviewBy"]) < date.today().isoformat():
            errs.append(f"  「{label}」の宣言は棚卸しの期限"
                        f"（{w['reviewBy']}）を過ぎています。\n"
                        f"    **理由がまだ生きているか確かめてください。**")
            continue
        if conds:
            # 関門の条件を持つ段は、理由だけでは足りない。
            # **どこで測っているか**を書かせる（条件は全部満たす、が正本の決まり）
            #
            # **ただし「この条件はこのスタックでは当てはまらない」ときは別**（#102）。
            # そのときは**どこでも測りません**——それがまさに言いたいことなので、
            # `measuredBy` を求めると**言えるようにする道が塞がります。**
            # 実害（2026-09-09・QnD）: 条件5 を測る道具は Web では回せないのに、
            # 「どこで測っているか」を書けと求められ、**落ちたままか黙って外すかの
            # 二択**になっていた。`条件の適用外` に宣言があるものは、ここを飛ばす。
            _na_all = all(c in _na_keys(waivers_path) for c in conds)
            if not _na_all and not str(w.get("measuredBy", "")).strip():
                _c = "／".join(sorted(conds))
                errs.append(
                    f"  「{label}」は関門の"
                    f"{' / '.join('条件' + c for c in sorted(conds))}を測る段です。\n"
                    f"    不在にするなら measuredBy に**どこで測っているか**"
                    f"を書いてください\n"
                    f"    （例: 「design-systems の CI が走らせている」）。"
                    f"理由だけでは足りません。\n"
                    f"    **このスタックでは当てはまらない**なら、"
                    f"`stages.json` の `条件の適用外` に理由と期限を書いてください:\n"
                    f'      "条件の適用外": {{"{_c}": {{"why": "…", '
                    f'"かわりに": "…", "reviewBy": "YYYY-MM-DD"}}}}')
                continue
            covered |= conds
        waived.append(label)

    pp, shared = resolve_prepush(verify.resolve().parent.parent, prepush)
    errs += check_prepush(prepush_template, pp, waivers, shared)
    errs += check_neutered(verify, live)

    # **関門が緩和策の上に立っていることを宣言させる**（2026-09-04・#13）。
    # 実害（FlashEnglish）: 「テストの並列度を1に落として揺らぎの確率を下げる」
    # という緩和の上に関門が立っていたが、**宣言する場所が無かった**。
    # 並列度1でも落ちるのを実測しており、**関門が運で決まる**状態だった。
    # 落ちたのが揺らぎか本物かを区別する仕組みも無い。
    mitig = []
    if waivers_path and waivers_path.exists():
        try:
            mitig = json.loads(waivers_path.read_text(
                encoding="utf-8")).get("緩和") or []
        except (OSError, json.JSONDecodeError):
            mitig = []
    for m in mitig:
        miss = [k for k in ("what", "why", "reviewBy")
                if not str(m.get(k, "")).strip()]
        if miss:
            errs.append(f"  緩和の宣言に {' / '.join(miss)} がありません: "
                        f"{m.get('what') or m}")
        elif str(m["reviewBy"]) < date.today().isoformat():
            errs.append(f"  緩和の宣言が棚卸しの期限（{m['reviewBy']}）を"
                        f"過ぎています: {m['what']}\n"
                        f"    **まだこの緩和の上に関門が立っていますか。**")

    # 元ファイル自身の穴: 生きている条件なのに、どの段も測ると言っていない
    for c in sorted(live):
        if c not in claimed:
            errs.append(f"  関門の条件{c}（{live[c].get('見出し')}）を、"
                        f"元ファイルのどの段も測ると言っていません。\n"
                        f"    {template} の段の見出しに「条件{c}」の札が要ります。")

    # 廃止した条件を名乗っている段
    for c in sorted(claimed - set(live)):
        errs.append(f"  段が条件{c} を名乗っていますが、正本にその条件は"
                    f"ありません（廃止済み）。\n"
                    f"    札を「参考」に付け替えてください。")

    # **この条件は、このスタックでは当てはまらない**を宣言できるようにする（#102）。
    #
    # 実害（2026-09-09・QnD で実測）: 条件5（描画再現性）を測る道具
    # `check_render_gaps.py` は `components.json` の flutter 判定を分母にしていて
    # **Web では回せません**。ところが**「当てはまらない」と宣言する置き場が
    # 無かった**ため、案件は**落ちたままか、黙って外すかの二択**になっていました。
    # **黙って外すのは規律に反します。**
    #
    # **宣言は緩和と同じ重さで扱います**——`why` と `reviewBy` が要り、
    # 期限を過ぎたら落とし、**通ったときも件数を出します**（黙って消えない）。
    na = {}
    if waivers_path and waivers_path.exists():
        try:
            na = json.loads(waivers_path.read_text(
                encoding="utf-8")).get("条件の適用外") or {}
        except (OSError, json.JSONDecodeError):
            na = {}
    if not isinstance(na, dict):
        errs.append("  `条件の適用外` は条件番号を鍵にした辞書で書いてください")
        na = {}
    for c, d in sorted(na.items()):
        if not isinstance(d, dict):
            errs.append(f"  条件{c} の適用外の宣言が辞書ではありません")
            continue
        miss = [k for k in ("why", "reviewBy") if not str(d.get(k, "")).strip()]
        if miss:
            errs.append(f"  条件{c} の適用外の宣言に {' / '.join(miss)} が"
                        f"ありません。**理由の無い宣言は受け付けません**")
        elif str(d["reviewBy"]) < date.today().isoformat():
            errs.append(f"  条件{c} の適用外の宣言が棚卸しの期限"
                        f"（{d['reviewBy']}）を過ぎています。\n"
                        f"    **まだこのスタックでは当てはまりませんか。**")
        if c not in live:
            errs.append(f"  条件{c} を適用外と宣言していますが、"
                        f"**正本にその条件はありません**（廃止済みか、番号違い）")

    # この案件で、生きている条件が全部測られているか
    for c in sorted(set(live) & claimed):
        if c not in covered:
            errs.append(f"  関門の条件{c}（{live[c].get('見出し')}）を、"
                        f"この案件では誰も測っていません。\n"
                        f"    **「条件は全部満たす」が正本の決まりです。**\n"
                        f"    このスタックでは当てはまらないなら、"
                        f"`stages.json` の `条件の適用外` に理由と期限を書いてください:\n"
                        f'      "条件の適用外": {{"{c}": {{"why": "…", '
                        f'"かわりに": "…", "reviewBy": "YYYY-MM-DD"}}}}')

    if gone_stages:
        for s in sorted(gone_stages):
            w = dropped.get(s)
            if not isinstance(w, dict):
                errs.append(
                    f"  **段「{s}」を外しています**（`verify.sh` から消えました）。\n"
                    f"    外した判断そのものは正しいことがあります。"
                    f"**問題は、外してできた穴が誰にも見えないことです。**\n"
                    f"    `{waivers_path.name if waivers_path else 'stages.json'}` の "
                    f"`外した` に書いてください:\n"
                    f'      "外した": {{"{s}": {{"why": "外した理由", '
                    f'"かわりに": "代わりに何が守るか（**無いなら「穴のまま」と書く**）", '
                    f'"reviewBy": "YYYY-MM-DD"}}}}')
                continue
            lack = [k for k in DROPPED_KEYS if not str(w.get(k, "")).strip()]
            if lack:
                errs.append(f"  段「{s}」を外した宣言に {' / '.join(lack)} が"
                            f"ありません（**代わりに何が守るかは必須**。"
                            f"無いなら「穴のまま」と書いてください）。")

    # **検査から除外した物に、代わりの検査があるか**（#238・2026-12-23）
    replaced = []
    try:
        decls = json.loads(waivers_path.read_text(encoding="utf-8")).get(
            _exclusions.KEY, {}) if waivers_path and waivers_path.exists() else {}
        bare, replaced, unsure = _exclusions.check(
            verify.parent / "rules.json", decls, waivers_path.name if waivers_path else "stages.json")
    except (_exclusions.CannotTell, OSError, ValueError) as e:
        print(f"検査から除外した物を確かめられません: {e}", file=sys.stderr)
        if errs:
            print("\n".join(errs), file=sys.stderr)
        return 1 if errs else 2

    if errs:
        print("元ファイルの段が、この案件から落ちています:", file=sys.stderr)
        print("\n".join(errs), file=sys.stderr)
    if bare:
        print("**検査から除外したまま、代わりの検査が無いか、落ちている物があります**（#238）:", file=sys.stderr)
        print("\n".join(bare), file=sys.stderr)
    if unsure:
        print("**検査から除外した物を、代わりの検査で確かめられませんでした**（#238）:", file=sys.stderr)
        print("\n".join(unsure), file=sys.stderr)
    if errs or bare or unsure:
        return 1 if errs or bare else 2
    if replaced:
        print(f"検査から除外した物（{len(replaced)} 件）の代わり:")
        for r in replaced:
            print(f"  - {r}")
    _na_live = sorted(c for c in na if c in live)
    for c, d in sorted(na.items()):
        if c in live:
            _alt = d.get("かわりに")
            print(f"**関門の条件{c}（{live[c].get('見出し')}）は、この案件では"
                  f"当てはまらないと宣言されています**: {d.get('why')}"
                  + (f"／かわりに: {_alt}" if _alt else "／**かわりの測り方はありません**")
                  + f"（棚卸しの期限 {d.get('reviewBy')}）")
    note = f" / 理由つきで不在 {len(waived)}段" if waived else ""
    if mitig:
        print(f"**この関門は {len(mitig)} 件の緩和の上に立っています**"
              f"（{' / '.join(str(m.get('what')) for m in mitig[:3])}）。")
    print(f"段の数: 元ファイル {len(stages)}段 → この案件 {len(ran)}段{note}。"
          + (f"関門の条件 {len(live)} 件、すべて測っています。"
             if not _na_live else
             # **「すべて測っています」と言いません**（#102）。適用外の宣言は
             # 「測らないと決めた」ことなので、**測ったことにしてはいけません**
             f"関門の条件 {len(live)} 件のうち、"
             f"**測っている {len(live) - len(_na_live)} 件 / "
             f"当てはまらないと宣言 {len(_na_live)} 件**（条件"
             + "・".join(sorted(_na_live)) + "）。"))
    # **同じ道具を別の引数で呼んでいないか**（2026-09-06・#84）。段の照合は道具の
    # ファイル名で行うので、`exporter_check.py --style` と `--samples` のように
    # 1本の道具を共有する段は、**片方しか回していなくても両方走っていることになる**
    if mismatched:
        print(f"\n注意: 同じ道具を**別の引数**で呼んでいる段が {len(mismatched)} 件あります。"
              f"段の照合は道具の名前で行うので、**片方しか回していなくても両方走っている**"
              f"ことになります（#84）:")
        for label, exp, got in mismatched:
            print(f"  - {label}: 元ファイルは `{exp}`、この案件は `{got}`")
        print("  → 同じ目的の別表現なら問題ありません"
              "（`--owns` と `--test-owns` など）。違うなら段が抜けています")

    # **手元で緑 ≠ CI で緑**（2026-09-06・#87）。手元は `design/verify.sh` を回すだけなので、
    # CI だけで走る段はここで初めて落ちる。実際に FlashEnglish の CI を1回赤にした
    if ci_only:
        print(f"\n**CI だけで走る段: {len(ci_only)} 件。**"
              f"手元で `{verify.name}` を回して緑でも、この段はまだ見ていません:")
        for label, src in ci_only:
            print(f"  - {label}（{src}）")
        print(f"  → push する前に、この段も手元で回してください")
    else:
        print(f"CI だけで走る段はありません（`{verify.name}` と CI は同じ段を見ています）。")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="verify.sh の段が検査済みの道具か")
    ap.add_argument("--verify", type=Path, default=Path("design/verify.sh"))
    ap.add_argument("--tools", type=Path, default=HERE)
    ap.add_argument("--readme", type=Path, default=HERE.parent / "README.md")
    ap.add_argument("--run", action="store_true", default=True,
                    help="self-test を実際に走らせる（既定）")
    ap.add_argument("--no-run", dest="run", action="store_false")
    ap.add_argument("--min-coverage", type=int, metavar="N",
                    help="self-test が道具の本体の N%% 以上を通ることを求める。"
                         "省くと測って表示するだけ")
    ap.add_argument("--stages", action="store_true",
                    help="元ファイルの段が、この案件から落ちていないかを見る")
    ap.add_argument("--matrix", nargs="*", metavar="案件のディレクトリ",
                    help="段 × 案件の行列を出す（#76。どの案件でも走っていない段を名指しする）")
    ap.add_argument("--template", type=Path,
                    default=HERE.parent / "ci" / "verify.sh.template")
    ap.add_argument("--ci", type=Path, default=Path(".github/workflows"))
    ap.add_argument("--waivers", type=Path, default=Path("design/stages.json"))
    ap.add_argument("--gate", type=Path, default=HERE.parent / "gate" / "conditions.json")
    ap.add_argument("--prepush", type=Path, default=Path(".githooks/pre-push"))
    ap.add_argument("--prepush-template", type=Path,
                    default=HERE.parent / "ci" / "app-pre-push")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--coverage-of", type=Path, help=argparse.SUPPRESS)   # 網羅の計測を子に分けるときの入口
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if args.coverage_of:
        print(json.dumps(self_test_coverage(args.coverage_of)))
        return 0

    if args.matrix is not None:
        return matrix(args.template, args.matrix)

    if args.stages:
        rc = check_stages(args.template, args.verify, args.ci,
                          args.waivers, args.gate, args.prepush,
                          args.prepush_template)
        # **同じ段の中で元ファイルの版も見る**（#95）。
        # **新しい段にしない**のが肝です——新しい段を足す方法しかないなら、
        # **その足し方こそが案件に届かない**（#95 が言っている問題そのもの）。
        # 既にある段の中に入れれば、**版を上げた瞬間に効きます。**
        print()
        rc2 = check_template_sync(args.template, args.waivers)
        return rc or rc2

    if not args.verify.exists():
        print(f"verify.sh がありません: {args.verify}\n"
              f"  統合検査の入口が無い状態です（関門は CI と pre-push）。",
              file=sys.stderr)
        return 2

    exceptions = documented_exceptions(args.readme)
    _vp0 = args.verify.resolve().parent
    proj_ok, proj_bad = project_exceptions(_vp0.parent if _vp0.name == "design" else _vp0)
    problems, foreign, checked, runs = [], [], [], []
    slow, slow_note = [], []

    _src = args.verify.read_text(encoding="utf-8")


    lines = logical_lines(_src)
    # **雛形そのものを検査しているか**（2026-09-28）。CI は雛形を `--verify` に渡す
    is_template = args.verify.resolve() == args.template.resolve()
    seen_step = False
    for line in lines:
        m = STEP_RX.match(line)
        if m:
            seen_step = True
            label, cmd = m.group(1), m.group(2)
        else:
            # `step "..."` の形でない verify.sh もある（案件が手で書いた場合）。
            # **形式に依らず道具の呼び出しを拾う**（2026-08-29。それまで step 行
            # だけを見ており、形式の違う3案件を「0段・OK」と報告していた——
            # まさにこの道具が捕まえるはずの偽の緑だった）
            if not TOOL_RX.search(line):
                continue
            label, cmd = line.strip()[:60], line
        tools = [(n, args.tools / f"{n}.py") for n in TOOL_RX.findall(cmd)]
        # **案件の道具も拾う**（#136）。ハーネスの道具は上で拾っているので除く
        # **案件の根は「design/ を含む場所」。**`design/verify.sh` なら 2 つ上、
        # そうでなければ 1 つ上（作り物や手書きの置き方に合わせる）
        _vp = args.verify.resolve().parent
        _proj = _vp.parent if _vp.name == "design" else _vp
        for rel in LOCAL_TOOL_RX.findall(cmd):
            if "harness/tools/" in rel:
                continue
            local = _proj / rel
            if is_template:
                local = template_local(rel, args.template) or local
            tools.append((Path(rel).stem, local))
        if not tools:
            foreign.append(label)
            continue
        for name, path in tools:
            if not path.exists():
                problems.append(f"「{label}」が呼ぶ {name}.py がありません")
                continue
            src = path.read_text(encoding="utf-8", errors="ignore")
            # **シムは本体を宣言する**（#136）。シム自身には self_test の字が無い
            _shim = SHIM_RX.search(src)
            if _shim and "self_test" not in src:
                _body = (path.parent / _shim.group(1))
                if not _body.exists():
                    _body = (_proj / _shim.group(1))
                if not _body.exists() and is_template:
                    _body = template_body(_shim.group(1), args.template)
                if _body.exists():
                    src = _body.read_text(encoding="utf-8", errors="ignore")
                    if is_template:
                        # 雛形の入口は案件の外では動かない（design/harness が無い）。
                        # **本体の self-test を回す**
                        path = _body
                else:
                    problems.append(
                        f"「{label}」の {name}.py が `harness-shim: {_shim.group(1)}` と"
                        f"宣言していますが、**その本体がありません**")
                    continue
            if "self_test" not in src:
                is_local = args.tools.resolve() not in path.resolve().parents
                if name in exceptions:
                    foreign.append(f"{label}（{name}: 例外として明記済み）")
                elif is_local and name in proj_ok:
                    foreign.append(f"{label}（{name}: 案件が期限つきで宣言済み・期限 {proj_ok[name]}）")
                elif is_local and name in proj_bad:
                    problems.append(f"「{label}」が呼ぶ {name}.py に self-test がありません。"
                                    f"{proj_bad[name]}")
                else:
                    problems.append(
                        f"「{label}」が呼ぶ {name}.py に self-test がありません。\n"
                        f"      **落ちるところを見ていない検査を段に置かない。**\n"
                        f"      落ちるケースを足すか、README の例外表に理由を書いてください")
                continue
            if not args.run:
                checked.append(name)
                continue
            # **時間切れは「違反」ではなく「確かめられなかった」**（2026-09-20 追加）。
            # それまでは TimeoutExpired がそのまま上がり、traceback で段が NG に
            # なっていた。**落ちるかどうかが機体の速さで決まる関門は、関門ではない。**
            #
            # 実測（PlantTalk・MacBook Air・2026-09-20）: 同じ machine_scope.py の
            # self-test が、あるときは 12 秒、あるときは 180 秒で時間切れ。
            # 原因はこの道具ではなく**機体側**で、`git --version` 1 回に 1.4 秒
            # かかっていた（`/bin/echo` は 0.19 秒）。self-test は git を 100 回
            # 近く呼ぶので、そのまま分単位になる。
            runs.append((label, name, path))

    # **同じ道具は、この1回の検査の中では1度だけ回し、結果を使い回します**（2026-12-23）。呼ぶ行の数だけ
    # 回していたので、段を回す道具（約30秒）は同じ自己検査を3回くり返していました
    paths = list(dict.fromkeys(path for _, _, path in runs))
    done = dict(zip(paths, in_parallel(run_selftest, paths, selftest_jobs())))
    for label, name, path in runs:
        got, err = done[path]
        if err is not None:
            problems.append(f"「{label}」の {name}.py の self-test を起こせませんでした: {err}")
            continue
        r, took = got
        if r is None:
            slow.append(f"「{label}」の {name}.py の self-test が "
                        f"{SELFTEST_TIMEOUT} 秒で終わりませんでした。"
                        f"**落ちたのではなく、確かめられていません。**")
        elif r.returncode != 0:
            problems.append(f"「{label}」の {name}.py の self-test が落ちました:\n      "
                            + "\n      ".join(selftest_reason(r)))
        else:
            checked.append(name)
            if took > SELFTEST_TIMEOUT / 3:
                slow_note.append(f"  {name}: {took:.0f} 秒"
                                 f"（上限 {SELFTEST_TIMEOUT} 秒の 1/3 を超えました）")

    # 空振り検知: 中身があるのに1つも拾えていないなら、読み方が合っていない
    meaningful = [l for l in lines
                  if l.strip() and not l.strip().startswith("#")]
    if not checked and not foreign and len(meaningful) > 5:
        print(f"デザインハーネス異常: {args.verify} に {len(meaningful)} 行あるのに、"
              f"検査の段を1つも拾えませんでした。\n"
              f"  **『0段・問題なし』は『何も見ていない』という意味です。**\n"
              f"  ハーネスの道具を design/harness/tools/ 経由で呼ぶか、"
              f"雛形（ci/verify.sh.template）の step 形式に寄せてください。",
              file=sys.stderr)
        return 2

    # **この道具が `--stages` で呼ばれているかを、この道具が見ます**（#99）。
    #
    # `--stages` は「元ファイルの段が案件から落ちていないか」「関門の条件が
    # 全部測られているか」を見る唯一の場所です。ところが**その段が案件から
    # 落ちていても、落ちていることを検知するのはその段自身**なので、
    # 無音のままになります（自己参照の穴）。
    #
    # 実害（2026-09-09・QnD で実測）: `--stages` 無しで呼んでいたため、
    # **関門の条件5と条件9を1つも測っていない**ことを誰も問わないまま、
    # 値の照合だけが緑で並んでいた。あとから当てると1行ずつ名指しで出た。
    #
    # **既定モードは案件の `verify.sh` を読んでいます。** その中に
    # `--stages` の呼び出しが在るかを見るだけで、この穴は塞がります。
    if "--stages" not in _src:
        print(f"**段の数を見る段が、この案件にありません**: {args.verify}\n"
              f"  `stage_check.py --stages` を呼んでいる行が1つもありません。\n"
              f"  **元ファイルの段が落ちていても、関門の条件が測られていなくても、"
              f"誰も問いません。**\n"
              f"  **落ちていることを検知するのはその段自身なので、無音になります。**\n"
              f"  足し方: `verify.sh` に次の段を入れてください\n"
              f'    step "段の数（元ファイルの段が落ちていないか・関門の条件が'
              f'全部測られているか）" \\\n'
              f'      "$PY" "$HARNESS/tools/stage_check.py" --stages'
              f' --verify {args.verify}\n'
              f"  実害（2026-09-09・QnD）: 関門の条件5と条件9を1つも測っていないまま"
              f"緑が並んでいました", file=sys.stderr)
        return 1

    print(f"段の健全性: 道具の段 {len(checked)}件が self-test 済み / "
          f"外部・例外の段 {len(foreign)}件")
    for f in foreign:
        print(f"  自己検査なし（外部の道具）: {f}")

    # **self-test の中身の薄さを測る**（2026-09-02 新設）。
    # それまで「持っているか」しか見ておらず、持っていても本体を1行も
    # 通らない道具があった（fingerprint_parity 11%・impl_coverage_check の
    # トークン照合は 0行）
    rows = []
    tool_files = sorted(args.tools.glob("*.py"))
    jobs = selftest_jobs()
    # 計測は1つのプロセスで1本しかできない（追跡係と標準出力を借りる）ので、並べるときは子に分ける。
    # 道具が少なければ、子を起こす手間のほうが大きいので、このプロセスで順に測る
    if jobs > 1 and len(tool_files) >= COVERAGE_SPLIT:
        measured = in_parallel(coverage_in_child, tool_files, jobs)
    else:
        measured = [(self_test_coverage(tp), None) for tp in tool_files]
    for tp, (r, err) in zip(tool_files, measured):
        if err is not None:
            problems.append(f"{tp.name} の self-test の網羅を測れませんでした: {err}")
            continue
        if r is None:
            continue
        body, hit = r
        rows.append((tp.stem, body, hit, hit * 100 // max(body, 1)))
    if rows:
        rows.sort(key=lambda x: x[3])
        thin = [r for r in rows if args.min_coverage and r[3] < args.min_coverage]
        print(f"\nself-test の網羅（道具 {len(rows)}本）: "
              f"最小 {rows[0][3]}% / 中央 {sorted(r[3] for r in rows)[len(rows)//2]}% / "
              f"最大 {rows[-1][3]}%")
        for name, body, hit, pct in rows[:5]:
            mark = "  ← **薄い**" if args.min_coverage and pct < args.min_coverage else ""
            print(f"  {name:<26} {hit:>3}/{body:<3}行 {pct:>3}%{mark}")
        if thin:
            problems.append(
                f"self-test が本体の {args.min_coverage}% を通らない道具が"
                f" {len(thin)} 本あります: "
                + " / ".join(f"{n}({p}%)" for n, _, _, p in thin)
                + "\n    **持っているだけでは何も証明していません。**"
                  "落ちるケースを足してください")

    if slow_note:
        print("**self-test に時間がかかっています**（機体が遅いと時間切れになります）:")
        for n in slow_note:
            print(n)
    if slow and not problems:
        # **違反ではない。**確かめられなかったので 2。1 に混ぜると「落ちた」と
        # 読めてしまい、宣言で覆う話になる。**落ちるかどうかが機体の速さで
        # 決まる関門は、関門ではない。**
        print("self-test を確かめられませんでした（**落ちたのではありません**）:",
              file=sys.stderr)
        for n in slow:
            print(f"  - {n}", file=sys.stderr)
        print(f"  上限は HARNESS_SELFTEST_TIMEOUT で伸ばせます（いま {SELFTEST_TIMEOUT} 秒）。\n"
              f"  **機体が遅いだけのことがあります。**PlantTalk の実測（2026-09-20）では "
              f"`git --version` 1 回に 1.4 秒かかっていました（`/bin/echo` は 0.19 秒）",
              file=sys.stderr)
        return 2
    problems.extend(slow)
    if problems:
        print("\n落ちるところを見ていない段があります:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    return 0


def self_test():
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    import tempfile
    ok = True
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        tools = base / "tools"; tools.mkdir()
        (tools / "good.py").write_text(
            "import sys\ndef self_test():\n    print('self-test: OK')\n    return 0\n"
            "if __name__ == '__main__':\n    sys.exit(self_test())\n", encoding="utf-8")
        (tools / "bad.py").write_text("print('検査したふり')\n", encoding="utf-8")
        # **`--stages` の段を作り物にも足すため**（#99）、この道具の身代わりを置く。
        # 置かないと「self-test を持たない道具」として毎回1件増え、
        # 本来見たい試験が全部その1点で落ちる
        (tools / "stage_check.py").write_text(
            "import sys\ndef self_test():\n    print('self-test: OK')\n    return 0\n"
            "if __name__ == '__main__':\n    sys.exit(self_test())\n", encoding="utf-8")
        (tools / "failing.py").write_text(
            "import sys\ndef self_test():\n    return 1\n"
            "if __name__ == '__main__':\n    sys.exit(self_test())\n", encoding="utf-8")
        readme = base / "README.md"
        readme.write_text("## self-test を持たない道具（意図的な例外）\n\n"
                          "| 道具 | 理由 |\n|---|---|\n| `bad` | 外部に依存する |\n",
                          encoding="utf-8")
        v = base / "verify.sh"

        # **既定モードは `--stages` の段が在ることを求めます**（#99）。
        # 作り物の `verify.sh` にも足しておかないと、以降の試験が
        # 全部その1点で落ちて、本来見たいものが見えなくなります
        _STAGES_LINE = ('step "段の数" "$PY" "$HARNESS/tools/stage_check.py"'
                        ' --stages --verify design/verify.sh\n')

        def run(body, with_stages=True):
            v.write_text((body + _STAGES_LINE) if with_stages else body,
                         encoding="utf-8")
            return main(["--verify", str(v), "--tools", str(tools),
                         "--readme", str(readme)])

        # ─── **段の数を見る段が無ければ落ちる**（#99・自己参照の穴）─────
        # `--stages` は「元ファイルの段が落ちていないか」「関門の条件が全部
        # 測られているか」を見る唯一の場所。**その段が案件から落ちていても、
        # 落ちていることを検知するのはその段自身**なので無音になる。
        # 実害（2026-09-09・QnD）: 関門の条件5と条件9を1つも測っていないまま
        # 値の照合だけが緑で並んでいた
        if run('step "よい段" "$PY" "$HARNESS/tools/good.py"\n',
               with_stages=False) != 1:
            print("self-test NG: **段の数を見る段が無いのに通した**（#99）"); ok = False

        # ─── **時間切れは 2（確かめられなかった）**（2026-09-20）─────────
        # それまでは TimeoutExpired がそのまま上がり、traceback で段が NG に
        # なっていた。**落ちるかどうかが機体の速さで決まる関門は、関門ではない。**
        # 実測（PlantTalk・MacBook Air）: 同じ self-test が 12 秒のときと
        # 180 秒で時間切れのときがあり、原因は道具ではなく機体だった
        # （`git --version` 1 回に 1.4 秒）。
        # **遅い道具は専用のディレクトリに置きます。**共通の `tools` に置くと、
        # **この後ろの全ケースが毎回その sleep を払います**（2026-09-20 に実測:
        # stage_check 自身の self-test が 4 秒 → 60 秒、CI の段が 191 秒）。
        slow_tools = base / "tools_slow"; slow_tools.mkdir()
        for _n in ("stage_check", "failing"):
            (slow_tools / f"{_n}.py").write_text((tools / f"{_n}.py").read_text(encoding="utf-8"),
                                                 encoding="utf-8")
        (slow_tools / "slow.py").write_text(
            "import sys, time\ndef self_test():\n    time.sleep(5)\n    return 0\n"
            "if __name__ == '__main__':\n    sys.exit(self_test())\n", encoding="utf-8")
        slow_v = base / "verify_slow.sh"

        def run_slow(body):
            slow_v.write_text(body + _STAGES_LINE, encoding="utf-8")
            return main(["--verify", str(slow_v), "--tools", str(slow_tools),
                         "--readme", str(readme)])

        g = globals()
        keep_to = g["SELFTEST_TIMEOUT"]
        g["SELFTEST_TIMEOUT"] = 1
        rc_slow = run_slow('step "遅い段" "$PY" "$HARNESS/tools/slow.py"\n')
        # **時間切れと本当の違反が混ざったら 1。**「確かめられなかった」で覆い隠さない
        rc_mix = run_slow('step "遅い段" "$PY" "$HARNESS/tools/slow.py"\n'
                          'step "落ちる段" "$PY" "$HARNESS/tools/failing.py"\n')
        g["SELFTEST_TIMEOUT"] = keep_to
        if rc_slow != 2:
            print(f"self-test NG: **時間切れを 2 で返していません**（返り値 {rc_slow}）"); ok = False
        if rc_mix != 1:
            print(f"self-test NG: **違反が混ざっているのに 1 を返していません**（{rc_mix}）"); ok = False

        # ── **道具の自己検査に、検査の控えの置き場を渡さない**（2026-12-23 の監査）──
        # 渡すと、`stage_run.py` の自己検査の作り物の段が本物の控えに書かれ、
        # 全部の段が通っている検査が落ちる。子として起こす道と、網羅を測る道の両方で見る
        hidden = SELFTEST_ENV_DROP + ("GIT_DIR",)       # git がフックに渡す変数も、同じ2つの道で渡さない
        env_tools = base / "tools_env"; env_tools.mkdir()
        (env_tools / "stage_check.py").write_text((tools / "stage_check.py").read_text(encoding="utf-8"),
                                                  encoding="utf-8")
        seen = base / "seen.txt"
        (env_tools / "envtool.py").write_text(
            "import os, sys\ndef self_test():\n"
            f"    with open({str(seen)!r}, 'a', encoding='utf-8') as f:\n"
            f"        f.write(','.join(k for k in {hidden!r} if k in os.environ) + '\\n')\n"
            "    return 0\n"
            "if __name__ == '__main__':\n    sys.exit(self_test())\n", encoding="utf-8")
        env_v = base / "verify_env.sh"
        env_v.write_text('step "環境を見る段" "$PY" "$HARNESS/tools/envtool.py"\n'
                         'step "同じ道具の段" "$PY" "$HARNESS/tools/envtool.py" --x\n' + _STAGES_LINE,
                         encoding="utf-8")
        outer = str(base / "outer")
        held_env = {k: os.environ.get(k) for k in hidden}
        for k in hidden:
            os.environ[k] = outer
        try:
            rc_env = main(["--verify", str(env_v), "--tools", str(env_tools), "--readme", str(readme)])
            kept = all(os.environ.get(k) == outer for k in hidden)
        finally:
            for k, val in held_env.items():
                if val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = val
        saw = seen.read_text(encoding="utf-8").splitlines() if seen.exists() else []
        if rc_env != 0 or len(saw) != 2:
            print(f"self-test NG: 環境を見る道具の自己検査が、2つの道で1回ずつ回っていない"
                  f"（rc={rc_env}・{len(saw)} 回）"); ok = False
        if any(saw):
            print(f"self-test NG: **道具の自己検査に、検査の控えの置き場が渡った**: {saw}"); ok = False
        if not kept:
            print("self-test NG: 自己検査を回したあと、呼び出し元の環境変数を戻していない"); ok = False
        if selftest_env({"A": "1", "HARNESS_RESULT_FILE": "x", "HARNESS_STAGE_REPORT": "y",
                         "HARNESS_RUN_DIR": "z"}) != {"A": "1"}:
            print("self-test NG: 自己検査に渡す環境から、控えの置き場を外していない"); ok = False
        if selftest_env({"GIT_DIR": "x", "GIT_INDEX_FILE": "y", "GIT_CONFIG_COUNT": "1",
                         "GIT_AUTHOR_NAME": "t"}) != {"GIT_AUTHOR_NAME": "t"}:
            print("self-test NG: **自己検査に渡す環境から、リポジトリの場所を変える GIT_ の変数を外していない**"); ok = False

        # ── **並べて回しても、順に回したときと同じ結果になる**（2026-12-23）─────────
        many = base / "tools_many"; many.mkdir()
        (many / "stage_check.py").write_text((tools / "stage_check.py").read_text(encoding="utf-8"),
                                             encoding="utf-8")
        for i in range(COVERAGE_SPLIT):
            body = "    return 1 if x else 2\n" if i % 2 else "    if x:\n        return 1\n    return 2\n"
            (many / f"tool_{'abcdefgh'[i]}.py").write_text(
                f"import sys, time\ndef work(x):\n{body}"
                f"def self_test():\n    time.sleep({0.2 if i == 0 else 0})\n    work(1)\n"
                + (f"    print('self-test NG: 理由の行 {i}')\n    print('self-test: NG')\n    return 1\n"
                   if i in (3, 5) else "    print('self-test: OK')\n    return 0\n")
                + "if __name__ == '__main__':\n    sys.exit(self_test())\n", encoding="utf-8")
        many_v = base / "verify_many.sh"
        many_v.write_text("".join(f'step "段{i}" "$PY" "$HARNESS/tools/tool_{'abcdefgh'[i]}.py"\n'
                                  for i in range(COVERAGE_SPLIT)) + _STAGES_LINE, encoding="utf-8")
        import contextlib as _ctxm, io as _iom
        said = {}
        held_jobs = os.environ.get(JOBS_ENV)
        try:
            for jobs in ("1", "4"):
                os.environ[JOBS_ENV] = jobs
                o, e = _iom.StringIO(), _iom.StringIO()
                with _ctxm.redirect_stdout(o), _ctxm.redirect_stderr(e):
                    rc_many = main(["--verify", str(many_v), "--tools", str(many), "--readme", str(readme)])
                said[jobs] = (rc_many, o.getvalue(), e.getvalue())
            os.environ[JOBS_ENV] = "0"
            floor = selftest_jobs()
        finally:
            os.environ.pop(JOBS_ENV, None)
            if held_jobs is not None:
                os.environ[JOBS_ENV] = held_jobs
        if said["1"] != said["4"]:
            print(f"self-test NG: **並べて回すと、順に回したときと結果が違う**\n  {said}"); ok = False
        rc_many, o, e = said["4"]
        if rc_many != 1 or e.count("self-test が落ちました") != 2:
            print(f"self-test NG: 並べて回した中の、落ちた2本を出していない（rc={rc_many}）: {e[:300]}"); ok = False
        if "理由の行 3" not in e or "理由の行 5" not in e:
            print(f"self-test NG: **落ちた自己検査の理由を出していない**: {e[:300]}"); ok = False
        if f"道具 {COVERAGE_SPLIT + 1}本" not in o or len(re.findall(r"  tool_[bdfh] +1/5 ", o)) != 4:
            print(f"self-test NG: 並べて測った網羅の数が違う: {o[:300]}"); ok = False
        if not 1 <= floor <= 4:
            print(f"self-test NG: 並べる数の既定が範囲の外: {floor}"); ok = False
        # 子が測れないときは、黙って飛ばさない
        try:
            coverage_in_child(base / "無い道具.py")
            print("self-test NG: 網羅を測れなかったのに、測れたことにした"); ok = False
        except RuntimeError:
            pass
        got = in_parallel(lambda x: 1 // x, [1, 0, 1], 2)
        if [g[0] for g in got] != [1, None, 1] or not isinstance(got[1][1], ZeroDivisionError):
            print(f"self-test NG: 1本の失敗で、ほかの結果を落とした: {got}"); ok = False
        _r = subprocess.CompletedProcess([], 1, "self-test: NG\n", "Traceback\nKeyError: 'x'\n")
        if "KeyError: 'x'" not in selftest_reason(_r) \
                or selftest_reason(subprocess.CompletedProcess([], 9, "", "")) != ["出力がありません（終了コード 9）"]:
            print(f"self-test NG: 例外で落ちた自己検査の理由を出していない: {selftest_reason(_r)}"); ok = False

        # ── **案件の道具も self-test を要求する**（#136・2026-09-24）─────
        # それまで `$HARNESS/tools/` しか拾わず、案件の道具は全部「外部の道具」に
        # 分類されて免除されていた。PlantTalk の「自己検査なし」4 件は**4 件とも
        # 案件の道具**で、外部は 0 件だった。**免除が文言のせいで見えない。**
        (base / "design").mkdir(exist_ok=True)
        (base / "design" / "local_good.py").write_text(
            "import sys\ndef self_test():\n    return 0\n", encoding="utf-8")
        (base / "design" / "local_bad.py").write_text("print('検査したふり')\n",
                                                      encoding="utf-8")
        if run('step "案件の道具（よい）" "$PY" design/local_good.py\n') != 0:
            print("self-test NG: 案件の道具で self-test があるのに落ちました"); ok = False
        if run('step "案件の道具（無し）" "$PY" design/local_bad.py\n') != 1:
            print("self-test NG: **案件の道具の self-test 無しを見逃しました**"); ok = False

        # ── **案件が期限つきで宣言した道具だけ例外にする**（2026-09-30・aub の 22 本）──────
        _sj = base / "design" / "stages.json"

        def exc(v):
            _sj.write_text(json.dumps({PROJ_EXC_KEY: v}, ensure_ascii=False), encoding="utf-8")
        exc({"local_bad": {"why": "試験を足すまで", "reviewBy": "2999-12-31"}})
        if run('step "案件の道具（宣言済み）" "$PY" design/local_bad.py\n') != 0:
            print("self-test NG: 期限つきで宣言した案件の道具で落ちました"); ok = False
        exc({"local_bad": {"why": "試験を足すまで", "reviewBy": "2020-01-01"}})
        if run('step "案件の道具（期限切れ）" "$PY" design/local_bad.py\n') != 1:
            print("self-test NG: **期限の切れた宣言で通しました**"); ok = False
        exc({"local_bad": {"reviewBy": "2999-12-31"}})
        if run('step "案件の道具（理由なし）" "$PY" design/local_bad.py\n') != 1:
            print("self-test NG: **理由の無い宣言で通しました**"); ok = False
        readme.write_text("（例外表なし）\n", encoding="utf-8")
        exc({"bad": {"why": "x", "reviewBy": "2999-12-31"}})
        if run('step "ハーネスの道具" "$PY" "$HARNESS/tools/bad.py"\n') != 1:
            print("self-test NG: **案件の宣言でハーネスの道具を例外にしました**"); ok = False
        _sj.unlink()
        # 後ろの場面のために、README の例外表を元に戻す（状態を持ち越さない）
        readme.write_text("## self-test を持たない道具（意図的な例外）\n\n"
                          "| 道具 | 理由 |\n|---|---|\n| `bad` | 外部に依存する |\n",
                          encoding="utf-8")

        # **シムは本体を宣言すれば通る**（シム自身に self_test の字は無い）
        (base / "design" / "shim.py").write_text(
            "# harness-shim: engine_body.py\nimport sys\n", encoding="utf-8")
        (base / "design" / "engine_body.py").write_text(
            "def self_test():\n    return 0\n", encoding="utf-8")
        if run('step "シム" "$PY" design/shim.py\n') != 0:
            print("self-test NG: **シムの宣言を辿れていません**"); ok = False
        # **宣言した本体が無ければ落ちる**（宣言だけで通さない）
        (base / "design" / "engine_body.py").unlink()
        if run('step "シム" "$PY" design/shim.py\n') != 1:
            print("self-test NG: **本体が無いのにシムの宣言で通しました**"); ok = False

        # ── **雛形そのものを検査するとき**（2026-09-28）──────────────────
        # CI は ci/verify.sh.template を --verify に渡す。案件の道具は案件に写す元
        # （shims/）を読み、シムの本体はハーネスの中で引く。**これが無いと CI の段が
        # 「design_check.py がありません」で落ちる**（9/24 から赤だった）
        h = base / "h"
        for d in ("ci", "shims", "engine"):
            (h / d).mkdir(parents=True, exist_ok=True)
        # 本物のシムと同じく、**案件の外（design/harness が無い所）では 2 で止まる**。
        # 何もせず 0 を返す作り物だと、シム自身の self-test を回しても通ってしまい区別できない
        (h / "shims" / "design_check_shim.py").write_text(
            "# harness-shim: harness/engine/design_check.py\nimport sys\nsys.exit(2)\n",
            encoding="utf-8")
        (h / "engine" / "design_check.py").write_text(
            "import sys\ndef self_test():\n    return 0\n"
            "if __name__ == '__main__':\n    sys.exit(self_test())\n", encoding="utf-8")
        tpl = h / "ci" / "verify.sh.template"
        tpl.write_text('step "禁止パターン（全量・条件1）"   "$PY" design/design_check.py --all\n'
                       + _STAGES_LINE, encoding="utf-8")

        def run_tpl():
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(["--verify", str(tpl), "--template", str(tpl), "--tools", str(tools),
                           "--readme", str(readme)])
            return rc, buf.getvalue()
        rc, out = run_tpl()
        if rc != 0 or "がありません" in out:
            print(f"self-test NG: **雛形を検査するとき、案件の道具を雛形の置き場で引けていません**"
                  f"（rc={rc}）"); ok = False
        # 本体が無ければ、雛形でも落ちる（読み替えで通さない）
        (h / "engine" / "design_check.py").unlink()
        rc, _ = run_tpl()
        if rc != 1:
            print(f"self-test NG: **雛形の入口が宣言した本体が無いのに通しました**（rc={rc}）"); ok = False

        if run('step "よい段" "$PY" "$HARNESS/tools/good.py"\n') != 0:
            print("self-test NG: self-test のある道具で落ちた"); ok = False
        if run('step "落ちる段" "$PY" "$HARNESS/tools/failing.py"\n') != 1:
            print("self-test NG: self-test が落ちる道具を通した"); ok = False
        if run('step "例外の段" "$PY" "$HARNESS/tools/bad.py"\n') != 0:
            print("self-test NG: README に明記した例外で落ちた"); ok = False
        readme.write_text("（例外表なし）\n", encoding="utf-8")
        if run('step "無検査の段" "$PY" "$HARNESS/tools/bad.py"\n') != 1:
            print("self-test NG: self-test の無い道具を黙って通した"); ok = False
        if run('step "外部の段" flutter test\n') != 0:
            print("self-test NG: 外部コマンドの段で落ちた"); ok = False

        # step 形式でない verify.sh でも道具を拾えること
        readme.write_text("（例外表なし）\n", encoding="utf-8")
        if run('#!/bin/sh\nset -e\n'
               'echo "検査します"\n'
               'python3 design/harness/tools/bad.py\n'
               'echo "おわり"\n') != 1:
            print("self-test NG: step 形式でない呼び出しを見逃した"); ok = False

        # 中身があるのに1つも拾えないなら落ちる（偽の緑を出さない）。
        # **ここは `--stages` の段も足しません**——足すと道具が1つ拾えてしまい、
        # 「1つも拾えない」という前提が崩れます
        if run("#!/bin/sh\nset -e\n" + "".join(
                f'echo "何かする {i}"\n' for i in range(8)),
               with_stages=False) != 2:
            print("self-test NG: 何も拾えないのに『問題なし』を出した"); ok = False
        if run('step "存在しない段" "$PY" "$HARNESS/tools/nope.py"\n') != 1:
            print("self-test NG: 存在しない道具を通した"); ok = False

        # 行継続（\\ で改行）を読めること。読めないと道具を「外部」と誤分類し、
        # **全段を素通りさせて緑を返す**（2026-08-29 に自分で踏んだ）
        readme.write_text("（例外表なし）\n", encoding="utf-8")
        if run('step "継続の段" \\\n  "$PY" "$HARNESS/tools/bad.py"\n') != 1:
            print("self-test NG: 行継続を読めず、無検査の道具を通した"); ok = False
        if run('step "継続でよい段" \\\n  "$PY" "$HARNESS/tools/good.py"\n') != 0:
            print("self-test NG: 行継続でよい道具を落とした"); ok = False

    # 網羅の計測が**入れ子で呼ばれても外側を壊さない**こと。
    # この1件が無いと、内側の settrace(None) が外側の計測を止めて
    # **網羅の数字が黙って小さく出る**（2026-09-04 に実測。この道具自身が
    # 53% と表示していたが、実際には 27% までしか測れていなかった）
    def _noop(frame, ev, arg):
        return None
    outer = sys.gettrace()          # **自分が外側の計測を壊さない**（同じ穴）
    sys.settrace(_noop)
    try:
        self_test_coverage(HERE / "figma_names.py")
        restored = sys.gettrace() is _noop
    finally:
        sys.settrace(outer)
    if not restored:
        print("self-test NG: 網羅の計測が外側の追跡係を壊した"); ok = False

    ok = self_test_stages() and ok
    ok = self_test_template_sync() and ok
    ok = self_test_exclusions() and ok
    ok = self_test_prepush_resolve() and ok

    # ─── --matrix（#76）: 行列を導出する ──────────────────────────
    import io as _io2, contextlib as _ctx2
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        tpl = base / "t.sh"
        tpl.write_text('step "あ" "$PY" "$H/a_check.py"\n'
                       'step "い" "$PY" "$H/b_check.py"\n'
                       'step "う" "$PY" "$H/c_check.py"\n', encoding="utf-8", newline="\n")

        def proj(name, sh, waived=None):
            d = base / name
            (d / "design").mkdir(parents=True, exist_ok=True)
            (d / "design" / "verify.sh").write_text(sh, encoding="utf-8")
            if waived is not None:
                (d / "design" / "stages.json").write_text(
                    json.dumps({"notHere": waived}, ensure_ascii=False), encoding="utf-8")
            return str(d)

        p1 = proj("p1", "python3 a_check.py\npython3 b_check.py\n")
        p2 = proj("p2", "python3 a_check.py\n", {"い": {"why": "当てはまらない"}})

        def run_matrix(*args):
            b2 = _io2.StringIO()
            with _ctx2.redirect_stdout(b2), _ctx2.redirect_stderr(b2):
                rc = matrix(tpl, list(args))
            return rc, b2.getvalue()

        rc, out = run_matrix(p1, p2)
        if rc != 0:
            print(f"self-test NG: 行列が出ない（{rc}）\n   {out[:300]}"); ok = False
        if "**宣言も無い 1**" not in out or "**う**" not in out:
            print(f"self-test NG: **宣言も無く落ちている段を名指ししない**\n   {out[:400]}")
            ok = False
        if "い（全案件が理由つきで不在を宣言）" in out:
            print("self-test NG: 片方で走っている段を「どこでも走っていない」と言った"); ok = False
        # 案件を渡さなければ空振り（0件を「全部動いている」と読ませない）
        if run_matrix()[0] != 2:
            print("self-test NG: 案件0件で 2 で止まらなかった"); ok = False
        # verify.sh の無いディレクトリは列に出さず、言う
        rc, out = run_matrix(p1, str(base / "no-such"))
        if rc != 0 or "design/verify.sh がありません" not in out:
            print(f"self-test NG: 測れない案件を黙って飛ばした（{rc}）"); ok = False

    # verify.sh が無い＝入口が無い（2）。違反（1）と区別する（変異試験 2026-09-05）
    import io as _io, contextlib as _ctx
    with tempfile.TemporaryDirectory() as td:
        _b = _io.StringIO()
        with _ctx.redirect_stderr(_b):
            rc = main(["--verify", str(Path(td) / "verify.sh"), "--no-run"])
        if rc != 2:
            print(f"self-test NG: verify.sh が無いのに 2 で止まらなかった（{rc}）"); ok = False

    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
