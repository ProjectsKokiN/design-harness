#!/usr/bin/env python3
"""エンジン自身の妨害テスト。**全機能について「落ちるケース」を1つずつ持つ。**

QnD の教訓（2026-08-28）: 「作ったのに動いていない検査」を6回踏み、症状は
すべて「緑なのに何も検査していない」だった。通ることの確認だけでは、
何も見ていない可能性を排除できない。エンジンを変えたら必ずこれを走らせる。

    python3 attack/engine_attack_test.py

依存なし（標準ライブラリのみ）。一時ディレクトリに合成プロジェクトを作り、
エンジンをサブプロセスで呼んで exit code と出力を確かめる。
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent / "engine" / "design_check.py"

#: extends の合成は関数を直に呼んで確かめる（子プロセス越しでは見えないため）
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("_engine", ENGINE)
engine = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(engine)

PASSED, FAILED = [], []


def run(rules, files, stdin=None, args=None, expect_exit=None,
        expect_in=None, expect_not_in=None, label=""):
    """合成プロジェクトを作ってエンジンを1回呼ぶ。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / ".git").mkdir()                      # project_root 探索の目印
        design = root / "design"
        design.mkdir()
        (design / "rules.json").write_text(
            json.dumps(rules, ensure_ascii=False), encoding="utf-8")
        for rel, content in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")

        cmd = [sys.executable, str(ENGINE), "--rules", str(design / "rules.json")]
        cmd += args or []
        payload = json.dumps(stdin) if isinstance(stdin, dict) else stdin
        p = subprocess.run(cmd, input=payload, capture_output=True, text=True,
                           cwd=root,
                           env={**os.environ, "HARNESS_SOURCE": "test"})
        out = p.stdout + p.stderr

        problems = []
        if expect_exit is not None and p.returncode != expect_exit:
            problems.append(f"exit {p.returncode} (期待 {expect_exit})")
        for s in (expect_in or []):
            if s not in out:
                problems.append(f"出力に「{s}」が無い")
        for s in (expect_not_in or []):
            if s in out:
                problems.append(f"出力に「{s}」が出てはいけない")
        if problems:
            FAILED.append((label, problems, out[-400:]))
        else:
            PASSED.append(label)


RULES = {
    "version": 1,
    "file_extensions": [".dart"],
    "exclude_paths": ["lib/theme/"],
    "rules": [
        {"id": "no-raw-color", "severity": "error",
         "pattern": r"Color\(0x[0-9A-Fa-f]{8}\)",
         "forbidden": "生の色", "instead": "Sem.* を使う"},
        {"id": "warn-weight", "severity": "warn",
         "pattern": r"fontWeight:\s*FontWeight\.w\d+",
         "forbidden": "生のウェイト", "instead": "AppText を使う"},
    ],
}

BAD = "final c = Color(0xFFFF5800);\n"
GOOD = "final c = Sem.accent;\n"


def file_input(rel):
    return {"tool_input": {"file_path": rel}}


def main():
    # --- 基本: 捕まる・通る -------------------------------------------------
    run(RULES, {"lib/a.dart": BAD}, stdin=file_input("lib/a.dart"),
        expect_exit=2, expect_in=["no-raw-color"], label="基本: 違反で落ちる")
    run(RULES, {"lib/a.dart": GOOD}, stdin=file_input("lib/a.dart"),
        expect_exit=0, label="基本: 違反なしは通る")
    run(RULES, {"lib/theme/t.dart": BAD}, stdin=file_input("lib/theme/t.dart"),
        expect_exit=0, label="exclude_paths が効く")
    run({**RULES, "exclude_files": ["a.dart"]}, {"lib/a.dart": BAD},
        stdin=file_input("lib/a.dart"), expect_exit=0,
        label="exclude_files が効く（QnD 由来）")

    # --- fail-closed --------------------------------------------------------
    with tempfile.TemporaryDirectory() as td:
        p = subprocess.run(
            [sys.executable, str(ENGINE), "--rules", str(Path(td) / "nai.json"),
             "--all"],
            capture_output=True, text=True,
            env={**os.environ, "HARNESS_SOURCE": "test"})
        if p.returncode == 2 and "rules.json" in (p.stdout + p.stderr):
            PASSED.append("fail-closed: rules.json 不在で落ちる")
        else:
            FAILED.append(("fail-closed", [f"exit {p.returncode}"], p.stderr[-200:]))

    # --- 壊れた正規表現（一度も走らないルールの検出）-----------------------
    run({**RULES, "rules": RULES["rules"] + [
            {"id": "broken", "severity": "error", "pattern": "([unclosed"}]},
        {"lib/a.dart": GOOD}, stdin=file_input("lib/a.dart"),
        expect_exit=2, expect_in=["正規表現が壊れて"],
        label="壊れた正規表現で落ちる（flash 由来）")

    # --- harness-ignore -----------------------------------------------------
    run(RULES, {"lib/a.dart": "// 理由: スプラッシュだけの色 harness-ignore\n" + BAD},
        stdin=file_input("lib/a.dart"), expect_exit=0,
        label="harness-ignore（理由あり）で除外")
    run({**RULES, "ignore_reason_min": 10},
        {"lib/a.dart": "// harness-ignore\n" + BAD},
        stdin=file_input("lib/a.dart"), expect_exit=2,
        expect_in=["理由の書かれていない"],
        label="理由なし ignore は reason_min>0 で拒否（QnD 由来）")

    # --- ignore_for_file（planttalk 由来）----------------------------------
    run(RULES, {"lib/a.dart": "// ignore_for_file: no-raw-color\n" + BAD},
        stdin=file_input("lib/a.dart"), expect_exit=0,
        label="ignore_for_file（rules.json の id）")
    run(RULES, {"lib/a.dart": "// ignore_for_file: avoid_raw_color\n" + BAD},
        stdin=file_input("lib/a.dart"), expect_exit=0,
        label="ignore_for_file（lint の綴り avoid_raw_color）")

    # --- per-rule paths / extensions ---------------------------------------
    run({**RULES, "rules": [
            {"id": "ui-only", "severity": "error", "pattern": r"Prim\.",
             "paths": ["lib/ui/"]}]},
        {"lib/ui/s.dart": "x = Prim.a;\n"}, stdin=file_input("lib/ui/s.dart"),
        expect_exit=2, label="paths: 対象パスで捕まる")
    run({**RULES, "rules": [
            {"id": "ui-only", "severity": "error", "pattern": r"Prim\.",
             "paths": ["lib/ui/"]}]},
        {"lib/data/s.dart": "x = Prim.a;\n"}, stdin=file_input("lib/data/s.dart"),
        expect_exit=0, label="paths: 対象外パスは通る")
    run({**RULES, "rules": [
            {"id": "md-style", "severity": "error", "pattern": r"style=",
             "extensions": [".md"]}]},
        {"docs/a.md": '<div style="color:red">\n'}, stdin=file_input("docs/a.md"),
        expect_exit=2, label="extensions: ルール単位の拡張子（QnD 由来）")

    # --- multiline ----------------------------------------------------------
    run({**RULES, "rules": [
            {"id": "cross-line", "severity": "error", "multiline": True,
             "pattern": r"BoxDecoration\([^)]*?color:\s*Color\("}]},
        {"lib/a.dart": "BoxDecoration(\n  color: Color(0xFF000000),\n)\n"},
        stdin=file_input("lib/a.dart"),
        expect_exit=2, label="multiline: 行をまたぐ違反")

    # --- require-near（不在検査。2026-08-28 に初めて実装）-------------------
    REQ = {**RULES, "rules": [
        {"id": "require-semantics", "severity": "error", "type": "require-near",
         "trigger": r"GestureDetector\(", "require": r"Semantics\(",
         "within": 5, "forbidden": "識別子なしのタップ領域",
         "instead": "Semantics(identifier:) を近くに置く"}]}
    run(REQ, {"lib/a.dart": "GestureDetector(\n  onTap: f,\n)\n"},
        stdin=file_input("lib/a.dart"), expect_exit=2,
        label="require-near: 不在で落ちる")
    run(REQ, {"lib/a.dart": "Semantics(identifier: 'x',\n  child: GestureDetector(\n))\n"},
        stdin=file_input("lib/a.dart"), expect_exit=0,
        label="require-near: 近くにあれば通る")

    # --- soften（Figma に画面が無い対象は値ルールを warn に）----------------
    SOFT = {**RULES, "rules": [
        {"id": "no-raw-size", "severity": "error", "pattern": r"width:\s*\d",
         "soften_without_figma": True},
        {"id": "no-inline-style", "severity": "error", "pattern": r"style="}]}
    # soften は hooks 経由なので、エンジン単体では常に False（=error のまま）
    run(SOFT, {"lib/a.dart": "width: 240\n"}, stdin=file_input("lib/a.dart"),
        expect_exit=2, label="soften: hooks 無しでは error のまま")

    # --- Bash 経由 -----------------------------------------------------------
    run(RULES, {"lib/a.dart": BAD},
        stdin={"tool_input": {"command": "ls -la && grep -rn foo lib/"}},
        expect_exit=0, expect_not_in=["no-raw-color"],
        label="Bash: 読み取り系は検査しない")
    run(RULES, {"lib/a.dart": BAD},
        stdin={"tool_input": {"command": "sed -i s/a/b/ lib/a.dart"}},
        expect_exit=2, expect_in=["no-raw-color"],
        label="Bash: 書き込みの気配で全走査")

    # --- --all の空振り検知（QnD 由来）--------------------------------------
    run(RULES, {"lib/a.dart": GOOD}, args=["--all"], stdin="",
        expect_exit=0, expect_in=["ファイルを", "違反なし"],
        label="--all: 読んだ件数を必ず出す")
    run({**RULES, "file_extensions": [".nothing"]}, {"lib/a.dart": BAD},
        args=["--all"], stdin="",
        expect_exit=2, expect_in=["空振り"],
        label="--all: 1件も読まなければ失敗")

    # --- exclude_paths がルールの paths を全部潰す（flash 要望7の格上げ）----
    run({**RULES,
         "exclude_paths": ["lib/ui/"],
         "rules": [{"id": "ui-only", "severity": "error", "pattern": r"Prim\.",
                    "paths": ["lib/ui/"]}]},
        {"lib/a.dart": GOOD}, args=["--all"], stdin="",
        expect_exit=2, expect_in=["一度も走らない"],
        label="--all: paths が全部潰されたルールで落ちる")

    # --- harness-ignore の期限（aub 2026-08-29: 「あとで測る」が永久に有効だった）--
    run(RULES, {"lib/a.dart":
            "// 仮の値。expires=2020-01-01 に測る harness-ignore\n" + BAD},
        stdin=file_input("lib/a.dart"),
        expect_exit=2, expect_in=["期限の切れた"],
        label="harness-ignore: 期限切れは無効")
    run(RULES, {"lib/a.dart":
            "// 仮の値。expires=2099-12-31 に測る harness-ignore\n" + BAD},
        stdin=file_input("lib/a.dart"),
        expect_exit=0, label="harness-ignore: 期限内は有効")
    run({**RULES, "ignore_requires_expiry": True},
        {"lib/a.dart": "// 理由はあるが期限なし harness-ignore\n" + BAD},
        stdin=file_input("lib/a.dart"),
        expect_exit=2, expect_in=["期限の無い"],
        label="harness-ignore: 期限必須の案件では期限なしを拒否")

    # --- 実行できないルール（aub 2026-08-28・幽霊ルールの病そのもの）---------
    run({**RULES, "rules": RULES["rules"] + [
            {"id": "ghost", "kind": "totally-unknown", "severity": "error"}]},
        {"lib/a.dart": GOOD}, stdin=file_input("lib/a.dart"),
        expect_exit=2, expect_in=["実行できない形のルール"],
        label="実行できないルール（pattern も type も無い）で落ちる")
    run({**RULES, "rules": RULES["rules"] + [
            {"id": "typo", "type": "reqire-near", "severity": "error",
             "trigger": "x", "require": "y"}]},
        {"lib/a.dart": GOOD}, stdin=file_input("lib/a.dart"),
        expect_exit=2, expect_in=["知りません"],
        label="未知の type（綴りミス）で落ちる")

    # --- exclude_paths は project_root からの相対（qnd 2026-08-28）----------
    # クローン先のフォルダ名に "lib" が入っていても、対象が消えないこと
    run({**RULES, "exclude_paths": ["design/"]},
        {"lib/a.dart": BAD}, stdin=file_input("lib/a.dart"),
        expect_exit=2,
        label="除外はリポジトリ内の相対パスにだけ当たる")

    # --- 対象数のラチェット（expected_targets。7例目の対策）------------------
    run({**RULES, "expected_targets": 2},
        {"lib/a.dart": GOOD, "lib/b.dart": GOOD}, args=["--all"], stdin="",
        expect_exit=0, label="expected_targets: 宣言どおりで通る")
    run({**RULES, "expected_targets": 2, "exclude_paths": ["lib/sub/"]},
        {"lib/a.dart": GOOD, "lib/sub/b.dart": GOOD}, args=["--all"], stdin="",
        expect_exit=2, expect_in=["下回りました"],
        label="expected_targets: 除外で対象が減ったら落ちる")
    run({**RULES, "expected_targets": 1},
        {"lib/a.dart": GOOD, "lib/b.dart": GOOD}, args=["--all"], stdin="",
        expect_exit=0, expect_in=["上げてください"],
        label="expected_targets: 増えたら注意（落とさない）")

    # --- 件数がずれても、中身の違反は全部出す（#226・2026-12-23）---------------
    # 増えたら知らせるだけ（本人の答え「増えたら知らせる」）。それまでは6件以上で止まり、違反も隠れていた
    many = {f"lib/extra/x{i}.dart": GOOD for i in range(12)}
    run({**RULES, "expected_targets": 1}, {"lib/a.dart": GOOD, **many}, args=["--all"], stdin="",
        expect_exit=0, expect_in=["増えています", "12 件多い", "いまの内訳: lib/extra 12 / lib 1", "exclude_paths に足して",
                                  "対象は宣言より 12 件多いです"],
        label="expected_targets: 大きく増えても止めず、どこが増えたかを言う")
    run({**RULES, "expected_targets": 1}, {"lib/a.dart": BAD, **many}, args=["--all"], stdin="",
        expect_exit=2, expect_in=["増えています", "lib/a.dart", "no-raw-color"],
        label="expected_targets: 増えていても違反は止める")
    run({**RULES, "expected_targets": 9}, {"lib/a.dart": BAD, "lib/b.dart": BAD}, args=["--all"], stdin="",
        expect_exit=2, expect_in=["下回りました", "lib/a.dart", "lib/b.dart"],
        label="expected_targets: 減ったときも違反を全部出す")
    # 床にならない宣言は通さない（true は数の 1 として読めてしまう）
    for key in ("expected_targets", "expected_rules"):
        for v in (0, -1, True, False, "1", "", None, 1.0, []):
            run({**RULES, key: v}, {"lib/a.dart": GOOD}, args=["--all"], stdin="",
                expect_exit=2, expect_in=[key, "1 以上の数"], label=f"{key}: {v!r} を通さない")
    run({**RULES, "expected_targets": 0}, {"lib/a.dart": BAD}, args=["--all"], stdin="",
        expect_exit=2, expect_in=["1 以上の数", "lib/a.dart"], label="宣言が読めないときも違反を出す")
    # ルールが足りないときだけは、違反を出さない（除外も欠けていて、まちがいの違反が並ぶため）
    run({**RULES, "expected_rules": 99}, {"lib/a.dart": BAD}, args=["--all"], stdin="",
        expect_exit=2, expect_in=["expected_rules: 99"], expect_not_in=["lib/a.dart"],
        label="ルールが足りないときは、まちがいうる違反を並べない")
    run({**RULES, "rules": RULES["rules"] + [{"id": "never", "severity": "error", "pattern": "x", "extensions": [".zzz"],
                                              "paths": ["lib/theme/"]}]},
        {"lib/a.dart": BAD}, args=["--all"], stdin="", expect_exit=2, expect_in=["一度も走らない", "lib/a.dart"],
        label="走らないルールがあっても違反を出す")

    # git が無視する物は数えない。追跡している物・まだ入れていないだけの物は数える
    with tempfile.TemporaryDirectory() as td:
        root, other = Path(td).resolve() / "p", Path(td).resolve() / "other"
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

        def g(*a, at=root):
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=at, env=clean,
                           capture_output=True, check=True)

        def put(rel, text, at=root):
            (at / rel).parent.mkdir(parents=True, exist_ok=True)
            (at / rel).write_text(text, encoding="utf-8")

        def scan_all(name, code, has=(), hasnt=(), at=root, **extra):
            engine_env = {**clean, **extra, "HARNESS_SOURCE": "test"}
            r = subprocess.run([sys.executable, str(ENGINE), "--rules", str(at / "design/rules.json"), "--all"],
                               input="", capture_output=True, text=True, encoding="utf-8", cwd=at, env=engine_env)
            out = r.stdout + r.stderr
            ng = ([f"exit {r.returncode}（期待 {code}）"] if r.returncode != code else []) \
                + [f"出力に「{s}」が無い" for s in has if s not in out] + [f"出力に「{s}」がある" for s in hasnt if s in out]
            FAILED.append((name, ng, out[-600:])) if ng else PASSED.append(name)

        put("design/rules.json", json.dumps({**RULES, "expected_targets": 3}))
        put(".gitignore", ".vercel/\n*.gen.dart\n")
        put("lib/a.dart", GOOD)
        put("lib/kept.gen.dart", GOOD)          # 無視の決まりに当たるが、追跡している
        put(".vercel/deep/kept.dart", GOOD)     # 無視のフォルダの中で、追跡している
        put("other/x", "", at=Path(td))
        g("init", "-q"); g("add", "-A"); g("add", "-f", "lib/kept.gen.dart", ".vercel/deep/kept.dart"); g("commit", "-qm", "x")
        g("init", "-q", at=other)
        g("clone", "-q", str(root), str(Path(td).resolve() / "copy"))
        for i in range(8):
            put(f".vercel/out{i}.dart", BAD)
        put("lib/ガ.gen.dart", BAD)
        scan_all("無視: 書き出し先があっても件数は変わらない", 0, ["3 ファイルを", "見ていない 9 ファイル"], ["増えています"])
        scan_all("無視: 同じ版の写しと同じ件数", 0, ["3 ファイルを"], ["見ていない"], at=Path(td).resolve() / "copy")
        scan_all("無視: ほかのリポジトリの変数があっても同じ", 0, ["3 ファイルを", "見ていない 9 ファイル"],
                 GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other))
        put("lib/new.dart", BAD)
        scan_all("無視: まだ git に入れていない物は見て、名指しする", 2,
                 ["まだ git に入れていない物（1 件）: lib/new.dart", "no-raw-color"])
        put("lib/new.dart", GOOD)
        for rel in ("lib/kept.gen.dart", ".vercel/deep/kept.dart"):
            put(rel, BAD)
            scan_all(f"無視: 追跡している物の違反は止める（{rel}）", 2, [rel, "no-raw-color"])
            put(rel, GOOD)
        (root / "lib/new.dart").write_bytes(b"\xff\xfe\x00")
        put("lib/a.dart", BAD)
        scan_all("読めないファイルがあっても違反を出す", 2, ["読めないファイル", "new.dart", "no-raw-color"])
        (root / "lib/new.dart").unlink()
        put("lib/a.dart", GOOD)
        put(".gitignore", "*.dart\n")
        g("rm", "-rq", "--cached", "lib", ".vercel")
        scan_all("無視: 全部を無視したら、空振りとして落ちる", 2, ["下回りました", "中身を読んだファイルが 0"])
        (root / ".git/HEAD").write_text("こわれた\n", encoding="utf-8")
        scan_all("無視: git に聞けないときは、多めに見て、そう言う", 2, ["git に無視の一覧を聞けませんでした", "no-raw-color"])

    # 無視している CSS Modules を TSX が読んでいたら、誰も中身を見ない（#238 の抜けを作らない）。
    # TSX の解析には node が要るので、判定の関数を直に呼ぶ
    web = engine.load_rules(ENGINE.parent.parent / "rules" / "web.json")
    css_conf = {**web, "file_extensions": [".tsx", ".css"]}
    for ignore, want in (("", 0), ("*.module.css\n", 1)):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "v.module.css").write_text(".a { color: #ff0000; }\n", encoding="utf-8")
            (root / ".gitignore").write_text(ignore, encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True,
                           env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
            got = engine.css_module_gaps([{"from": "./v.module.css", "line": 1}], root / "v.tsx", "v.tsx", css_conf, root)
            name = f"CSS Modules: {'無視している物は、見ていないと言う' if ignore else '無視していない物は通す'}"
            if len(got) == want and all("git が無視している" in x for x in got):
                PASSED.append(name)
            else:
                FAILED.append((name, [f"{len(got)} 件（期待 {want}）"], str(got)))

    # CSS に当たるルールが**1つあるだけ**では、検査されているとみなさない（2026-12-23 の監査。前は止まっていた違反が通った）
    own = {"id": "own", "severity": "error", "extensions": [".css"]}
    italic = {**own, "pattern": r"font-style:\s*italic"}
    everything = {**own, "pattern": r"#[0-9a-f]{3,8}|rgb\(|\d(?:px|rem)"}
    for label, conf, want in (
            ("共通ルールで .css も対象", css_conf, None),
            ("file_extensions が .tsx だけ", {**web, "file_extensions": [".tsx"]}, "余白・角丸"),
            ("file_extensions が無い", {**web, "file_extensions": []}, None),      # 空は「全部」（ルールの側の読み方と同じ）
            ("余白に関係の無いルールだけ", {"file_extensions": [".tsx", ".css"], "rules": [italic]}, "色・余白・角丸"),
            ("自分のルールで全部止まる", {"file_extensions": [".tsx"], "rules": [everything]}, None),
            ("注意にとどまるルールだけ", {"file_extensions": [".tsx"], "rules": [{**everything, "severity": "warn"}]}, "色・余白・角丸"),
            ("別の場所だけのルール", {"file_extensions": [".tsx"], "rules": [{**everything, "paths": ["other/"]}]}, "色・余白・角丸"),
            ("角丸だけ抜けたルール", {"file_extensions": [".tsx"], "rules": [
                {**everything, "pattern": r"^(?!.*radius).*(?:#[0-9a-f]{3,8}|rgb\(|\d(?:px|rem))"}]}, "角丸")):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "v.module.css").write_text(".a { padding: 16px; }\n", encoding="utf-8")
            got = engine.css_module_gaps([{"from": "./v.module.css", "line": 1}], root / "v.tsx", "v.tsx", conf, root)
            name = f"CSS Modules の中身を見ているか: {label}"
            if (not got) if want is None else (len(got) == 1 and f"に{want}の直値を書いても止まりません" in got[0]):
                PASSED.append(name)
            else:
                FAILED.append((name, [f"期待: {want}"], str(got)))

    # --- 発火ログ -----------------------------------------------------------
    # HARNESS_SOURCE=test では書かない（QnD: ログの77%がテストで埋まった）
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / ".git").mkdir()
        d = root / "design"
        d.mkdir()
        (d / "rules.json").write_text(json.dumps(RULES), encoding="utf-8")
        (root / "lib").mkdir()
        (root / "lib/a.dart").write_text(BAD, encoding="utf-8")
        subprocess.run(
            [sys.executable, str(ENGINE), "--rules", str(d / "rules.json")],
            input=json.dumps(file_input("lib/a.dart")), capture_output=True,
            text=True, cwd=root, env={**os.environ, "HARNESS_SOURCE": "test"})
        if not (d / ".harness_log.jsonl").exists():
            PASSED.append("発火ログ: test では書かない")
        else:
            FAILED.append(("発火ログ", ["test なのに書いた"], ""))
        subprocess.run(
            [sys.executable, str(ENGINE), "--rules", str(d / "rules.json")],
            input=json.dumps(file_input("lib/a.dart")), capture_output=True,
            text=True, cwd=root, env={**os.environ, "HARNESS_SOURCE": "hook"})
        log = d / ".harness_log.jsonl"
        if log.exists() and '"kind": "hit"' in log.read_text(encoding="utf-8"):
            PASSED.append("発火ログ: hook では書く")
        else:
            FAILED.append(("発火ログ", ["hook で書かれていない"], ""))

    # **検査の前後で git status が変わらない**（#245・2026-12-23）。文科省の案件で、追跡している記録に
    # 1回で 16,514 行が増え、commit に混ざった。違反は今までどおり出ることも一緒に見る
    for how in ("追跡している", "無視していない", "無視している"):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            d = root / "design"
            (root / "lib").mkdir()
            d.mkdir()
            log = d / ".harness_log.jsonl"
            (d / "rules.json").write_text(json.dumps(RULES), encoding="utf-8")
            (root / "lib/a.dart").write_text(BAD, encoding="utf-8")
            if how == "追跡している":
                log.write_text("{}\n", encoding="utf-8")
            if how == "無視している":
                (root / ".gitignore").write_text(".harness_log.jsonl\n", encoding="utf-8")
            clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

            def git(*a):
                return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=root, env=clean,
                                      capture_output=True, text=True, encoding="utf-8", check=True).stdout
            git("init", "-q"); git("add", "-A"); git("commit", "-qm", "x")
            # 押す前のフックと同じ変数があっても同じ（場所の変数で、無視の決まりを読み違えない）
            for extra in ({}, {"GIT_DIR": str(root / ".git")}):
                for mode, args, data in (("全体", ["--all"], ""), ("保存時", [], json.dumps(file_input("lib/a.dart")))):
                    r = subprocess.run([sys.executable, str(ENGINE), "--rules", str(d / "rules.json"), *args],
                                       input=data, capture_output=True, text=True, encoding="utf-8", cwd=root,
                                       env={**clean, **extra, "HARNESS_SOURCE": "hook"})
                    ng = []
                    if git("status", "--porcelain", "-uall"):
                        ng.append("検査を回しただけで作業ツリーが汚れた")
                    if r.returncode != 2:
                        ng.append(f"違反があるのに終了コード {r.returncode}")
                    if (how == "無視している") != ('"kind": "hit"' in (log.read_text(encoding="utf-8") if log.exists() else "")):
                        ng.append("記録を書く・書かないが逆")
                    if mode == "全体" and ("記録していません" in r.stderr) != (how != "無視している"):
                        ng.append("書かなかったことを言う・言わないが逆")
                    name = f"発火ログ: {how}・{mode}{'・GIT_DIR あり' if extra else ''}"
                    FAILED.append((name, ng, r.stderr[:300])) if ng else PASSED.append(name)

    # --- extends の鎖（2026-08-29。A層→B層→C層の3段を組んだ時点で発覚）--------
    # それまで extends は1段しか読まず、親の extends が黙って無視されていた。
    # 414 を3層に組んだ結果、A層の no-raw-color / no-raw-fontsize が消えた。
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "a.json").write_text(json.dumps({
            "file_extensions": [".dart"],
            "rules": [{"id": "from-A", "severity": "error", "pattern": "AAA"}]}),
            encoding="utf-8")
        (d / "b.json").write_text(json.dumps({
            "extends": ["a.json"],
            "rules": [{"id": "from-B", "severity": "error", "pattern": "BBB"}]}),
            encoding="utf-8")
        (d / "c.json").write_text(json.dumps({
            "extends": ["b.json"],
            "rules": [{"id": "from-C", "severity": "error", "pattern": "CCC"}]}),
            encoding="utf-8")
        cfg = engine.load_rules(d / "c.json")
        ids = {r["id"] for r in (cfg or {}).get("rules", [])}
        if ids == {"from-A", "from-B", "from-C"}:
            PASSED.append("extends: 3段の鎖を最後までたどる")
        else:
            FAILED.append(("extends の鎖", [f"孫が落ちた: {sorted(ids)}"], ""))

        # 循環しても止まる（無限再帰で落ちない）
        (d / "x.json").write_text(json.dumps({
            "extends": ["y.json"], "rules": [{"id": "X", "pattern": "x"}]}),
            encoding="utf-8")
        (d / "y.json").write_text(json.dumps({
            "extends": ["x.json"], "rules": [{"id": "Y", "pattern": "y"}]}),
            encoding="utf-8")
        try:
            cfg = engine.load_rules(d / "x.json")
            got = {r["id"] for r in (cfg or {}).get("rules", [])}
            if got <= {"X", "Y"}:
                PASSED.append("extends: 循環しても止まる")
            else:
                FAILED.append(("extends の循環", [f"想定外の結果: {sorted(got)}"], ""))
        except RecursionError:
            FAILED.append(("extends の循環", ["無限再帰で落ちた"], ""))

    # --- ルール数のラチェット（2026-08-29。FlashEnglish で 12→7 の実害）------
    # extends を1段しか読まない古いピンで奥の層が届かず、ルールが静かに減っても
    # 「違反なし」で exit 0 だった。expected_targets はファイル数しか見ない。
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "proj"
        (d / "lib").mkdir(parents=True)
        (d / "design").mkdir()
        (d / "lib" / "a.dart").write_text("var ok = 1;\n", encoding="utf-8")

        def rules(n_rules, expected):
            (d / "design" / "rules.json").write_text(json.dumps({
                "file_extensions": [".dart"],
                "expected_rules": expected,
                "rules": [{"id": f"r{i}", "severity": "error", "pattern": f"ZZZ{i}"}
                          for i in range(n_rules)]}), encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(ENGINE),
                 "--rules", str(d / "design" / "rules.json"), "--all"],
                capture_output=True, text=True, cwd=d,
                env={**os.environ, "HARNESS_SOURCE": "test"})

        r = rules(3, 3)
        if r.returncode == 0:
            PASSED.append("ルール数ラチェット: 宣言どおりなら通る")
        else:
            FAILED.append(("ルール数ラチェット", ["宣言どおりなのに落ちた"],
                           r.stderr[-200:]))
        r = rules(2, 3)
        if r.returncode == 2:
            PASSED.append("ルール数ラチェット: 減ったら落ちる")
        else:
            FAILED.append(("ルール数ラチェット",
                           [f"ルールが減ったのに落ちなかった（{r.returncode}）"],
                           r.stderr[-200:]))

    # --- 同じ id の重複（A/B/C 層を並べて継承する形にしたため起こりうる）--------
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "p.json").write_text(json.dumps({
            "file_extensions": [".dart"],
            "rules": [{"id": "dup", "severity": "error", "pattern": "OLD"}]}),
            encoding="utf-8")
        (d / "c.json").write_text(json.dumps({
            "extends": ["p.json"],
            "rules": [{"id": "dup", "severity": "error", "pattern": "NEW"}]}),
            encoding="utf-8")
        cfg = engine.load_rules(d / "c.json")
        got = [r for r in (cfg or {}).get("rules", []) if r.get("id") == "dup"]
        if len(got) == 1 and got[0]["pattern"] == "NEW":
            PASSED.append("重複した id: 1件に畳まれ、子が勝つ")
        else:
            FAILED.append(("重複した id", [f"畳まれていない: {got}"], ""))

    # --- exclude_files の照合（2026-08-29。テンプレの ".g.dart" が無効だった）---
    # 完全一致だけだったため、全案件に配っていた ".g.dart" / ".freezed.dart" が
    # **1件も効いていなかった**。FlashEnglish と aub では exclude_paths の
    # lib/theme/ が生成物を覆っていて表に出ず、誤解されたまま配られていた。
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "proj"
        (d / "lib").mkdir(parents=True)
        (d / "design").mkdir()
        for n in ("normal.dart", "tokens.g.dart", "m.freezed.dart", "notes-2026.md"):
            (d / "lib" / n).write_text("var x = BAD;\n", encoding="utf-8")
        (d / "design" / "rules.json").write_text(json.dumps({
            "file_extensions": [".dart", ".md"],
            "exclude_files": [".g.dart", ".freezed.dart", "notes-*.md"],
            "rules": [{"id": "x", "severity": "error", "pattern": "BAD"}]}),
            encoding="utf-8")
        r = subprocess.run(
            [sys.executable, str(ENGINE),
             "--rules", str(d / "design" / "rules.json"), "--all"],
            capture_output=True, text=True, cwd=d,
            env={**os.environ, "HARNESS_SOURCE": "test"})
        # 違反は stderr に出る（stdout は要約だけ）
        hits = [l for l in (r.stdout + r.stderr).splitlines()
                if l.startswith("- [")]
        leaked = [h for h in hits if ".g.dart" in h or ".freezed.dart" in h
                  or "notes-" in h]
        if len(hits) == 1 and not leaked:
            PASSED.append("exclude_files: 接尾辞と glob が効く")
        else:
            FAILED.append(("exclude_files",
                           [f"除外できていない: {leaked or hits}"], r.stdout[-200:]))

    # --- 指摘の一覧（#208）: 行がずれても・置き場が違っても同じ目印。値の数は件数に入る ---
    def told(body, **conf):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "proj"
            (d / "lib").mkdir(parents=True)
            (d / "design").mkdir()
            (d / "lib/a.dart").write_text(body, encoding="utf-8")
            (d / "design/rules.json").write_text(json.dumps({"file_extensions": [".dart"], "rules": [
                {"id": "x", "severity": "error", "pattern": "BAD\\w*", "message": "だめ"}], **conf}), encoding="utf-8")
            subprocess.run([sys.executable, str(ENGINE), "--rules", str(d / "design/rules.json"), "--all"], capture_output=True, cwd=d,
                           env={**os.environ, "HARNESS_SOURCE": "test", "HARNESS_STAGE_FINDINGS": str(d / "f.txt")})
            f = d / "f.txt"
            return [tuple(line.split("\t")) for line in f.read_text(encoding="utf-8").splitlines()] if f.is_file() else None

    def keys(rows):
        return sorted(r[1] for r in rows or [])
    a, b, c = told("var x = BAD1;\n"), told("\n\nvar x = BAD1;\n"), told("var x = BAD1;\nvar y = BAD2;\n")
    grown = told("var x = BAD1;\n", expected_targets=5)
    problems = [why for bad, why in (
        (not a or a[0][0] != "finding", f"違反を書いていない: {a}"),
        (keys(a) != keys(b), f"行がずれただけで別の指摘になる: {keys(a)} {keys(b)}"),
        (len(set(keys(c))) != 2 or not set(keys(a)) < set(keys(c)), f"増えた違反を見分けられない: {keys(c)}"),
        (any("proj" in k for k in keys(a)), f"目印に置き場が入っている: {keys(a)}"),
        (len(grown or []) != 2 or any(r[0] == "partial" for r in grown), f"件数の異常と違反の両方が、指摘として出ていない: {grown}"),
        (told("var x = 1;\n"), "違反が無いのに書いた")) if bad]
    if problems:
        FAILED.append(("指摘の一覧", problems, ""))
    else:
        PASSED.append("指摘の一覧: 行と置き場が変わっても同じ目印")

    # --- 結果 ---------------------------------------------------------------
    print(f"妨害テスト: {len(PASSED)} 件 通過 / {len(FAILED)} 件 失敗")
    for label, problems, tail in FAILED:
        print(f"\nNG: {label}")
        for p in problems:
            print(f"  - {p}")
        if tail:
            print(f"  出力末尾: ...{tail}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
