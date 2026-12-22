#!/usr/bin/env python3
"""**この結果が、Figma との照合として何を保証しているか**を条件ごとに言う（#135・2026-09-24）。

## なぜ要るか

planttalk（2026-09-19）で、`design_check.py` 違反 0・`swiftc -parse` 全通過・
`verify.sh` 終了コード 0 を「通った」と読んで完了とし、**実機では Figma と全く違う
画面が出ました。** 3 つとも Figma とは比べていません——禁止パターンを踏んでいないか、
構文が壊れていないか、落ちた段が宣言で覆われているか、を見ているだけです。

**緑の意味が出力のどこにも書かれていない**ので、読む側（AI も人も）が
「Figma と合っている」と取り違えます。実際に取り違えました。

## 何を出すか

関門の条件（1・4・5・7・8・9）ごとに、その条件を測る段の結果を 1 行で。

    条件7  実装網羅        違反を宣言で覆っている   ← **Figma と合っていません**
    条件4  鮮度            確かめられなかった（宣言あり）
    条件1  禁止パターン    測って合格

最後に「**保証していないもの**」を並べます。緑でも、そこは合っていません。

## これは関門ではありません

判定は変えません。**言うだけ**です（verify.sh は `|| true` で呼びます）。
関門の判定は `not_yet_check.py` が持っています（#134 で中核の扱いを分けました）。

終了コード: 0 = 言えた / 2 = 入力が無い・壊れていて言えない。**1 は出しません**（判定しないため）。

入力: `--gate-file` … `<段の名前>\\t<終了コード>` を 1 行ずつ（verify.sh の全段）
      `--config`    … design/stages.json（「まだ測れない」の宣言を読む）。**渡さなければ宣言は無いものとして読みます**

**2026-09-28 に変えたこと**: それまで `--config` に無いパスや壊れた JSON を渡されても、
宣言を 0 件として読んで最後まで出し、終了コード 0 で返していました。宣言があるのに
読めていないと、覆っている段まで「宣言なし」と出ます（**言うことが間違う**）。
渡されたのに読めないときは 2 で止めます。宣言を持たない案件は `--config` を渡しません
（`ci/verify.sh.template` は `design/stages.json` があるときだけ渡します）。

**2026-12-23 に足したこと**（#240・#225）: `--result-file`（`stage_run.py` が控えた段の結果）を
渡すと、「確かめられなかった」の中身を言います——**未実施**（準備不足・前提の段が通っていない・
この回に呼ばれなかった など）か、**中断**（時間切れ）か。渡さなければ今までどおりです。
控えが読めないときは、そう言って中身を付けずに出します（判定も終了コードも変えません）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
import stage_run as _sr

#: stage_check.py / not_yet_check.py と同じ見分け方
COND_RX = re.compile(r"条件(\d+)")
#: 条件の意味（gate/production-gate.md の表から。**ここが正ではない。**表を読み替えたら直す）
MEANING = {
    "1": "禁止パターン 0・静的解析 0・テスト全通過",
    "4": "鮮度 — 書き出しが Figma の現状と一致",
    "5": "再現性の判定に穴が無い",
    "7": "実装網羅 100% — Figma にあるものが全部実装されている",
    "8": "検査が生きている — ルールが実際に発火する",
    "9": "見本と相互作用 — 形と数が Figma と一致",
}
KEY = "まだ測れない"


def norm(s: str) -> str:
    return re.sub(r"[\s（）()・:：/／、。.*`\"'\-—]+", "", str(s or ""))


def read_gate(path: Path):
    rows = []
    for l in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "\t" not in l:
            continue
        name, rc = l.rsplit("\t", 1)
        try:
            rows.append((name.strip(), int(rc.strip())))
        except ValueError:
            continue
    return rows


def declared(conf_path: Path | None):
    """宣言した段の名前（正規化済み）。**読めなければ None**（0 件と区別する）。

    `conf_path` が None なら宣言ファイルを持たない案件なので、空の集合を返す。
    """
    if conf_path is None:
        return set()
    try:
        d = json.loads(conf_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    decl = d.get(KEY) or {}
    return {norm(k) for k in decl} if isinstance(decl, dict) else set()


def read_details(path: Path | None):
    """段の名前 → 「未実施: 準備不足」のような中身。**読めなければ None**（渡されていなければ空）。"""
    if path is None:
        return {}
    try:
        rows = _sr.read_results(path)
    except (OSError, ValueError):
        return None
    out = {}
    for d in rows:
        if d.get("preflight"):
            continue
        st = d.get("status")
        if st in ("not_run", "aborted"):
            out[str(d.get("name"))] = (f"{_sr.STATUS_JA[st]}: "
                                       f"{_sr.REASON_JA.get(d.get('reason'), '理由の控えなし')}")
        else:
            out.pop(str(d.get("name")), None)
    return out


def classify(rows, decl, details=None):
    """条件番号 → [(段, 状態)]。状態は 4 つ。`details` があれば、確かめられなかった中身を添える。"""
    out: dict[str, list] = {}
    for name, rc in rows:
        conds = COND_RX.findall(name)
        if not conds:
            continue
        has = norm(name) in decl
        if rc == 0:
            state = "測って合格"
        elif rc == 2:
            state = "確かめられなかった（宣言あり）" if has else "確かめられなかった（**宣言なし**）"
            if details and details.get(name):
                state += f" — {details[name]}"
        else:
            state = "**違反を宣言で覆っている**" if has else "**確かめて違反**"
        for c in conds:
            out.setdefault(c, []).append((name, state))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate-file", type=Path)
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--result-file", type=Path, default=None,
                    help="stage_run.py が控えた段の結果（未実施・中断の中身を言うため。無くてもよい）")
    ap.add_argument("--self-test", "--selftest", dest="self_test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    decl = declared(a.config)
    if decl is None:
        print(f"宣言ファイルを読めません: {a.config}（無いか、JSON として壊れています）\n"
              f"  「まだ測れない」の宣言を読めないので、どの段が宣言で覆われているかを言えません。"
              f"**0 件として読むと、言うことが間違います**", file=sys.stderr)
        return 2
    if not a.gate_file or not a.gate_file.is_file():
        print("段の結果の控えがありません。**何を保証したか言えません。**")
        return 2
    rows = read_gate(a.gate_file)
    if not rows:
        print("段の結果が 1 件もありません。**何を保証したか言えません。**")
        return 2
    details = read_details(a.result_file)
    if details is None:
        print(f"注意: 段の結果の控えを読めません: {a.result_file}。"
              f"「確かめられなかった」の中身（未実施か中断か）は付けずに出します", file=sys.stderr)
    by = classify(rows, decl, details)
    if not by:
        print("**関門の条件（条件N）を名前に持つ段が 1 つもありません。**"
              "Figma との照合は、この結果からは何も言えません")
        return 0
    not_ok = []
    for c in sorted(by, key=int):
        for name, state in by[c]:
            short = COND_RX.sub("", name).replace("（:", "（").replace("（ ", "（")
            short = re.sub(r"（[^）]*）", "", short).strip() or name
            print(f"  条件{c}  {short:<18} {state}")
            if state != "測って合格":
                not_ok.append((c, state))
    print()
    if not not_ok:
        print("  **Figma との照合: 関門の条件はすべて測って合格しています。**")
        return 0
    print("  **この結果が保証していないもの:**")
    seen = set()
    for c, state in not_ok:
        if c in seen:
            continue
        seen.add(c)
        print(f"    条件{c}（{MEANING.get(c, '?')}）— {state}")
    if any("違反" in st for _, st in not_ok):
        print("  **「違反を宣言で覆っている」は、Figma と合っていないことが分かっている状態です。**"
              "宣言は免除であって、一致ではありません")
    return 0


def self_test() -> int:
    import tempfile
    ok = True
    with tempfile.TemporaryDirectory() as td:
        r = Path(td)
        gate = r / "g.txt"
        conf = r / "stages.json"
        core = "実装網羅（条件7: Figma にあるものは全部実装）"
        conf.write_text(json.dumps({KEY: {core: {"why": "x", "reviewBy": "2099-01-01"}}},
                                   ensure_ascii=False), encoding="utf-8")

        def run(lines):
            import io, contextlib
            gate.write_text("\n".join(lines) + "\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["--gate-file", str(gate), "--config", str(conf)])
            return rc, buf.getvalue()

        rc, out = run([core + "\t1"])
        if "違反を宣言で覆っている" not in out:
            print("self-test NG: **違反を宣言で覆っているのに、そう言いません**"); ok = False
        if "保証していないもの" not in out:
            print("self-test NG: 保証していないものを出しません"); ok = False
        rc, out = run([core + "\t2"])
        if "確かめられなかった（宣言あり）" not in out:
            print("self-test NG: 確かめられなかった＋宣言あり、を区別できません"); ok = False
        rc, out = run(["鮮度（条件4: Figma 本体）\t2"])
        if "宣言なし" not in out:
            print("self-test NG: 宣言なしの 2 を区別できません"); ok = False
        rc, out = run([core + "\t0", "禁止パターン（全量・条件1）\t0"])
        if "すべて測って合格" not in out:
            print("self-test NG: 全部 0 なのに合格と言いません"); ok = False
        rc, out = run(["名前の照合（引いている名前）\t0"])
        if "1 つもありません" not in out:
            print("self-test NG: **中核の段が無いのに、何か保証したように見せています**"); ok = False
        if rc != 0:
            print("self-test NG: 判定を変えています（終了コードが 0 でない）"); ok = False

        # ── 入力が無い・壊れているときは 2（2026-09-28）──────────────────
        import io, contextlib

        def rc_of(argv):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return main(argv)
        gate.write_text(core + "\t1\n", encoding="utf-8")
        if rc_of(["--gate-file", str(gate), "--config", str(r / "ない.json")]) != 2:
            print("self-test NG: **無い宣言ファイルを 0 件として読みました**"); ok = False
        broken = r / "broken.json"
        broken.write_text("{壊れた", encoding="utf-8")
        if rc_of(["--gate-file", str(gate), "--config", str(broken)]) != 2:
            print("self-test NG: **壊れた宣言ファイルを 0 件として読みました**"); ok = False
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["--gate-file", str(gate)])
        if rc != 0 or "確かめて違反" not in buf.getvalue():
            print("self-test NG: 宣言ファイルを渡さないとき、宣言なしとして読んでいません"); ok = False
        if rc_of(["--gate-file", str(r / "ない.txt")]) != 2:
            print("self-test NG: **段の結果の控えが無いのに 2 で止まりません**"); ok = False
        gate.write_text("\n", encoding="utf-8")
        if rc_of(["--gate-file", str(gate)]) != 2:
            print("self-test NG: **段の結果が 0 件なのに 2 で止まりません**"); ok = False

        # ── 未実施・中断の中身を言う（#240・#225・2026-12-23）────────────
        res = r / "results.jsonl"

        def with_results(lines, recs):
            gate.write_text("\n".join(lines) + "\n", encoding="utf-8")
            res.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in recs),
                           encoding="utf-8", newline="\n")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                rc = main(["--gate-file", str(gate), "--result-file", str(res)])
            return rc, buf.getvalue()

        fresh = "鮮度（条件4: Figma 本体）"
        rc, out = with_results(
            [core + "\t2", fresh + "\t2"],
            [{"name": core, "status": "not_run", "reason": "missing"},
             {"name": fresh, "status": "aborted", "reason": "timeout"}])
        if "未実施: 準備不足" not in out or "中断: 時間切れ" not in out:
            print("self-test NG: 確かめられなかった段が、未実施か中断かを言いません"); ok = False
        if "宣言なし" not in out or rc != 0:
            print("self-test NG: 中身を付けたら、宣言の有無の表示か終了コードが変わりました"); ok = False
        rc, out = with_results(
            [core + "\t0"],
            [{"name": core, "status": "not_run", "reason": "missing"},
             {"name": core, "status": "pass", "reason": "passed"},
             {"name": fresh, "preflight": True, "ready": False}])
        if "未実施" in out or "すべて測って合格" not in out:
            print("self-test NG: 回し直して通った段に、前の未実施を付けました"); ok = False
        res.write_text("{壊れた\n", encoding="utf-8")
        gate.write_text(core + "\t2\n", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = main(["--gate-file", str(gate), "--result-file", str(res)])
        if rc != 0 or "確かめられなかった" not in buf.getvalue() or "未実施" in buf.getvalue():
            print("self-test NG: 控えが読めないとき、条件ごとの表示まで止めました"); ok = False
        if read_details(r / "ない.jsonl") is not None or read_details(None) != {}:
            print("self-test NG: 無い控えを「0 件」として読みました"); ok = False
    print("self-test: " + ("OK" if ok else "NG"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
