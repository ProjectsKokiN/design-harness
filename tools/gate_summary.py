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

    条件1  禁止パターン    測って合格
    条件4  鮮度            確かめられなかった（宣言あり）
    条件4  鮮度            **この機体では見ていません**（design/ の担当は Mac mini）
    条件7  実装網羅        **確かめて違反**（宣言はあるが、覆えない）   ← **Figma と合っていません**
    条件9  見本            **異常な終わり方（終了コード 127）**（宣言では覆えない）

最後に「**保証していないもの**」を並べます。緑でも、そこは合っていません。

**前半が「段がどう終わったか」、括弧の中が「宣言で覆えたか」です**（2026-12-23）。

| 括弧の中 | 意味 |
|---|---|
| 宣言あり | 「まだ測れない」の宣言で覆えた |
| 「Figma の作り直し」の宣言で覆っている | 作り直しと無関係な push なので覆えた（#147）。**違反はある** |
| 宣言はあるが、覆えない ／ 宣言では覆えない | 違反か異常な終わり方。宣言を書いても関門は通らない |
| 宣言はあるが、効いていない: 期限切れ など | 覆える段だが、宣言が無効 |
| 宣言なし | 覆える段だが、宣言が無い |

それまでは「宣言が書いてあるか」だけを見て、**関門が拒んだ段にも「違反を宣言で覆っている」と
出していました。**この要約は完了報告にそのまま貼る決まりなので、止まった物を通ったと読み違えます。

## これは関門ではありません

判定は変えません。**言うだけ**です（verify.sh は `|| true` で呼びます）。
関門の判定は `not_yet_check.py` の `judge()` が持っています（#134 で中核の扱いを分けました）。
**ここは同じ `judge()` の結果を言葉にするだけ**で、覆えるかどうかを自分では決めません。

終了コード: 0 = 言えた / 2 = 入力が無い・壊れていて言えない。**1 は出しません**（判定しないため）。

入力: `--gate-file` … `<段の名前>\\t<終了コード>` を 1 行ずつ（verify.sh の全段）。
                        終了コードの無い行は飛ばさず、「控えが無い」と出します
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

**2026-12-26 に変えたこと**: 控えを渡されていないとき・読めないときは、終了コード 0 の段を「測って合格」と言いません。
担当でない機体で飛ばした段も 0 で終わり、控えの印でしか見分けられないためです。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
import not_yet_check as _ny
import stage_run as _sr

#: **関門と同じ物を使う**（写しを持つと、片方だけ直って食い違う）
COND_RX = _ny.COND_RX
KEY = _ny.KEY
#: 測って通った段の言い方。**これ以外の状態は、保証していない物に並べる**
PASSED = "測って合格"
#: 段の結果の控えが無い・読めないとき。担当でない機体で飛ばした段も終了コードは 0 なので、測ったとは言えない
UNSURE = "落ちていない（測ったのか、この機体で飛ばしたのかは、控えが無く言えません）"
#: 呼んだ側が「これから直す段」と予告した段（#251）。**落ちているのに検査全体は 0 で終わる**ので、止まったのか通ったのかを言う
EXPECTED = "**予告した段なので、関門の合否に数えていません（この段では止めていません）**"
#: 条件の意味（gate/production-gate.md の表から。**ここが正ではない。**表を読み替えたら直す）
MEANING = {
    "1": "禁止パターン 0・静的解析 0・テスト全通過",
    "4": "鮮度 — 書き出しが Figma の現状と一致",
    "5": "再現性の判定に穴が無い",
    "7": "実装網羅 100% — Figma にあるものが全部実装されている",
    "8": "検査が生きている — ルールが実際に発火する",
    "9": "見本と相互作用 — 形と数が Figma と一致",
}


def read_gate(path: Path):
    """段の結果 [(名前, 終了コード)]。読み方は関門と同じ（コードが無ければ None。**黙って飛ばさない**）。"""
    return _ny.parse_failed([l for l in path.read_text(encoding="utf-8", errors="replace").splitlines()
                             if l.strip()])


def declared(conf_path: Path | None):
    """(「まだ測れない」の宣言, 読めなかった理由)。**読めなければ宣言は None**（0 件と区別する）。

    `conf_path` が None なら宣言ファイルを持たない案件なので、空の辞書を返す。
    関門と同じ読み方なので、宣言の形が違う（辞書でない）ときも「読めない」になる。
    """
    if conf_path is None:
        return {}, ""
    try:
        return _ny.load(conf_path), ""
    except json.JSONDecodeError as e:
        return None, f"JSON として壊れています: {e}"
    except OSError as e:
        return None, f"ファイルが無いか、開けません: {e.strerror or e}"
    except ValueError as e:                     # 形が違う。どこが違うかは load が言う
        return None, str(e)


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


def read_elsewhere(path: Path | None):
    """担当でない機体なので、この機体では見ていない段 → 理由。**終了コードは 0 なので、控えの印でしか分からない。**"""
    if path is None:
        return {}
    try:
        rows = _sr.read_results(path)
    except (OSError, ValueError):
        return {}
    last = {str(d.get("name")): d for d in rows if not d.get("preflight")}
    return {n: "・".join(d["elsewhere"]) for n, d in last.items() if d.get("status") == "pass" and d.get("elsewhere")}


def wording(v: _ny.Verdict) -> str:
    """落ちた段1つを、「どう終わったか（宣言で覆えたか）」の1行にする。"""
    if v.rc is None:
        how = "終了コードの控えが無く、合否が分からない"
    elif v.rc == 2:
        how = "確かめられなかった"
    elif v.rc == 1:
        how = "**確かめて違反**"
    else:
        how = f"**異常な終わり方（終了コード {v.rc}）**"
    if v.kind == "declared":
        return how + "（宣言あり）"
    if v.kind == "rebuild":
        return how + f"（「{_ny.REBUILD_KEY}」の宣言で覆っている）"
    if v.kind == "undeclared":
        return how + "（**宣言なし**）"
    if v.kind == "invalid":
        return how + f"（**宣言はあるが、効いていない: {v.short}**）"
    return how + ("（**宣言はあるが、覆えない**）" if v.declared else "（宣言では覆えない）")


def classify(rows, decl, details=None, conf_path=None, today=None, root=None, away=None, passed=PASSED, expected=()):
    """条件番号 → [(段, 状態, 判定)]。通過した段と、担当でない機体で飛ばした段（`away`）の判定は None。

    `details` があれば、確かめられなかった中身を添える。
    """
    out: dict[str, list] = {}
    rows = [(name, rc) for name, rc in rows if COND_RX.search(name)]
    judged = iter(_ny.judge([r for r in rows if r[1] != 0], decl, conf_path,
                            today or dt.date.today(), root))
    for name, rc in rows:
        if rc == 0 and away and name in away:
            v, state = None, f"**{_sr.ELSE_JA}**（{away[name]}）"
        elif rc == 0:
            v, state = None, passed
        else:
            v = next(judged)
            state = wording(v)
            if name in expected:                # 呼んだ側が予告した段。落ちていても、検査全体は 0 で終わる
                state += f"。{EXPECTED}"
            if rc == 2 and details and details.get(name):
                state += f" — {details[name]}"
        for c in COND_RX.findall(name):
            out.setdefault(c, []).append((name, state, v))
    return out


def main(argv=None, today=None, root=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate-file", type=Path)
    ap.add_argument("--config", type=Path, default=None)
    ap.add_argument("--result-file", type=Path, default=None,
                    help="stage_run.py が控えた段の結果（未実施・中断の中身を言うため。無くてもよい）")
    ap.add_argument("--expected-file", type=Path, default=None,
                    help="呼んだ側が予告し、予告どおり落ちた段の一覧（1行1段）。関門に数えていないことを言うため")
    ap.add_argument("--self-test", "--selftest", dest="self_test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    decl, why = declared(a.config)
    if decl is None:
        print(f"宣言ファイルを読めません: {a.config} — {why}\n"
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
    unsure = a.result_file is None or details is None
    expected = set()
    if a.expected_file is not None:
        try:
            expected = {x.strip() for x in a.expected_file.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()}
        except OSError as e:
            print(f"注意: 予告した段の一覧を読めません: {a.expected_file}（{e.strerror or e}）。どの段が予告かは付けずに出します", file=sys.stderr)
    by = classify(rows, decl, details, a.config, today, root, read_elsewhere(a.result_file), UNSURE if unsure else PASSED, expected)
    if not by:
        print("**関門の条件（条件N）を名前に持つ段が 1 つもありません。**"
              "Figma との照合は、この結果からは何も言えません")
        return 0
    not_ok = []
    for c in sorted(by, key=int):
        for name, state, v in by[c]:
            short = COND_RX.sub("", name).replace("（:", "（").replace("（ ", "（")
            short = re.sub(r"（[^）]*）", "", short).strip() or name
            print(f"  条件{c}  {short:<18} {state}")
            if state not in (PASSED, UNSURE):
                not_ok.append((c, state, v))
    print()
    if unsure:
        why = "を渡されていない" if a.result_file is None else "を読めない"
        print(f"  {'' if not_ok else '落ちた条件はありません。'}**{'' if not_ok else 'ただし'}段の結果の控え（--result-file）{why}ので、この機体で飛ばした段があるかは言えません。**")
        if not not_ok:
            return 0
    if not not_ok:
        print("  **Figma との照合: 関門の条件はすべて測って合格しています。**")
        return 0
    print("  **この結果が保証していないもの:**")
    seen = set()
    for c, state, _ in not_ok:
        if (c, state) in seen:         # 同じ条件でも、終わり方が違えば両方言う
            continue
        seen.add((c, state))
        print(f"    条件{c}（{MEANING.get(c, '?')}）— {state}")
    not_ok = [x for x in not_ok if x[2] is not None]
    if any(v.rc == 1 for _, _, v in not_ok):
        print("  **「確かめて違反」は、Figma と合っていないことが分かっている状態です。**"
              "宣言で覆っていても、免除であって一致ではありません")
    if any(v.rc not in (None, 1, 2) for _, _, v in not_ok):
        print("  **「異常な終わり方」は、最後まで確かめたと言えない状態です**（違反を 1 以外の番号で知らせる"
              "道具のこともあります）。合っているとも、合っていないとも言えません。段の出力を見てください")
    return 0


def _test_same_as_gate(tmp: Path) -> bool:
    """**要約の文と、関門（not_yet_check.py）が実際に返す終了コードが食い違わないか**（2026-12-23）。

    段を1つずつ両方に渡し、「覆えた」と言うのは関門が 0 のときだけか、を総当たりで見る。
    """
    import contextlib
    import io
    import subprocess
    ng = []
    today = dt.date(2026, 9, 19)
    repo = tmp / "repo"
    (repo / "design").mkdir(parents=True)
    conf, lst = repo / "design" / "stages.json", tmp / "one.txt"

    def git(*a):
        subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                        "-c", "commit.gpgsign=false", *a], capture_output=True, check=True)
    # 送り先が無いと、触ったファイルを読み切れず「作り直しと無関係」が一度も起きない
    subprocess.run(["git", "init", "-q", "--bare", str(tmp / "remote.git")], capture_output=True, check=True)
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "x")
    git("remote", "add", "origin", str(tmp / "remote.git"))
    git("push", "-q", "-u", "origin", "HEAD")

    res = tmp / "one.jsonl"
    res.write_text(json.dumps({"name": "ほかの段", "status": "pass"}, ensure_ascii=False) + "\n", encoding="utf-8")

    def both(line):
        """(関門の終了コード, 要約の終了コード, 要約の文)"""
        lst.write_text(line + "\n", encoding="utf-8", newline="\n")
        buf = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()):
            gate = _ny.run(lst, conf, today, root=repo)
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = main(["--gate-file", str(lst), "--config", str(conf), "--result-file", str(res)], today, repo)
        return gate, rc, buf.getvalue()

    impl, fresh = "実装網羅（条件7: Figma にあるものは全部実装）", "鮮度（条件4: Figma 本体）"
    repro, plain = "再現性の判定（条件5: 描画で別物）", "アプリアイコン"
    good = {"why": "まだ無い", "reviewBy": "2026-10-31"}
    marks = {None: None, "期限内": good, "期限切れ": {**good, "reviewBy": "2026-09-18"},
             "理由なし": {"reviewBy": "2026-10-31"}, "日付でない": {**good, "reviewBy": "そのうち"},
             "辞書でない": "あとで", "失効": {**good, "figmaSha256": {"design/none.json": "0"}},
             "ハッシュの形": {**good, "figmaSha256": []}}
    redo = {"why": "作り直した", "reviewBy": "2026-10-31"}
    rebuilds = {None: None, "無関係": {**redo, _ny.REBUILD_PATHS: ["Sources/UI/"]},
                "触れた": {**redo, _ny.REBUILD_PATHS: ["design/"]},
                "期限切れ": {**redo, "reviewBy": "2026-09-18", _ny.REBUILD_PATHS: ["Sources/UI/"]}}
    n, seen_ends = 0, set()
    for name in (impl, fresh, repro, plain):
        for mark, decl in marks.items():
            for rb, rebuild in rebuilds.items():
                conf.write_text(json.dumps({KEY: {} if decl is None else {name: decl},
                                            **({_ny.REBUILD_KEY: rebuild} if rebuild else {})},
                                           ensure_ascii=False), encoding="utf-8")
                for code in ("0", "1", "2", "3", "127", "137", "-9", None):
                    n += 1
                    gate, rc, out = both(name if code is None else f"{name}\t{code}")
                    where = f"{name[:4]}・{code}・宣言 {mark}・作り直し {rb}"
                    if rc != 0:
                        ng.append(f"{where}: 要約の終了コードが {rc}")
                    if name == plain:               # 関門の条件ではない段は、要約に出さない
                        if plain in out or "1 つもありません" not in out:
                            ng.append(f"{where}: 条件ではない段を、Figma との照合として出した")
                        continue
                    if code == "0":                 # 通過した段は関門に渡らない。宣言の話もしない
                        if "すべて測って合格" not in out or "宣言" in out:
                            ng.append(f"{where}: 通過した段を、合格とだけ言わない")
                        continue
                    line = next((x for x in out.splitlines() if x.startswith("  条件")), "")
                    seen_ends.add(line.rsplit("（", 1)[-1].split(":")[0])
                    says = "（宣言あり）" in line or "の宣言で覆っている）" in line
                    stops = [w for w in ("覆えない", "宣言なし", "効いていない") if w in line]
                    if says != (gate == 0) or bool(stops) != (gate != 0):
                        ng.append(f"**{where}: 関門は {gate} なのに、要約は「{line.strip()}」**")
                    how = {"1": "確かめて違反", "2": "確かめられなかった", None: "合否が分からない"}.get(
                        code, f"異常な終わり方（終了コード {code}）")
                    if how not in line or ("違反" in line) != (code == "1"):
                        ng.append(f"{where}: 終わり方を取り違えている: {line.strip()}")
                    if code not in ("1", "2", None) and "最後まで確かめたと言えない" not in out:
                        ng.append(f"{where}: 異常な終わり方の読み方を添えていない")
                    if (code == "1") != ("合っていないことが分かっている状態" in out):
                        ng.append(f"{where}: 「合っていないことが分かっている」を言う・言わないが逆")
    if n != 4 * 8 * 4 * 8:
        ng.append(f"総当たりの数が違う（{n}）")
    # **6 通りの言い方が全部、実際に出たか。**出ていない言い方は、上の突き合わせが見ていない
    if len(seen_ends) != 6:
        ng.append(f"総当たりで出た言い方が 6 通りではない: {sorted(seen_ends)}")

    # 宣言が効かない理由を言う・同じ条件の段が2つあれば両方言う・宣言の形が違えば関門と同じく止まる
    conf.write_text(json.dumps({KEY: {impl: marks["期限切れ"]}}, ensure_ascii=False), encoding="utf-8")
    if "効いていない: 期限切れ 2026-09-18" not in both(impl + "\t2")[2]:
        ng.append("期限切れの宣言を、期限切れだと言わない")
    tail = both(f"{impl}\t2\n部品（条件7: もう1つの段）\t1")[2].split("保証していないもの")[-1]
    if "確かめられなかった" not in tail or "確かめて違反" not in tail.split("**「")[0]:
        ng.append("同じ条件の2つ目の段が落ちたことを、まとめに出さない")
    # **段と判定の組がずれないか。**通過した段を間に挟み、宣言の有無も変えて、1段ずつ名指しで見る
    conf.write_text(json.dumps({KEY: {impl: good}}, ensure_ascii=False), encoding="utf-8")
    out = both("\n".join([f"{fresh}\t1", "禁止パターン（全量・条件1）\t0", "アプリアイコン\t1", f"{impl}\t2",
                          f"{repro}\t127", "見本と検査（条件8・条件9）\t2"]))[2]
    for cond, want in (("4", "確かめて違反**（宣言では覆えない）"), ("1", "測って合格"), ("7", "確かめられなかった（宣言あり）"),
                       ("5", "異常な終わり方（終了コード 127）**（宣言では覆えない）"), ("8", "確かめられなかった（**宣言なし**）"),
                       ("9", "確かめられなかった（**宣言なし**）")):     # 8 と 9 は1つの段。両方に出す
        lines = [x for x in out.splitlines() if x.startswith(f"  条件{cond} ")]
        if len(lines) != 1 or want not in lines[0]:
            ng.append(f"**落ちた段が並ぶと、条件{cond} に違う段の結果を言う**（{want} のはず）: {lines}")
    conf.write_text(json.dumps({KEY: {impl: {**good, "why": 5}}}, ensure_ascii=False), encoding="utf-8")
    gate, rc, out = both(f"{impl}\t2\n{fresh}\t0")
    if gate == 0 or rc != 0 or "効いていない: why が文ではない" not in out or "測って合格" not in out:
        ng.append(f"why が数だと、要約が出ない（要約 {rc}・関門 {gate}）")

    # 読めない理由を取り違えない（無い・壊れている・形が違う）
    for label, text, want in (("宣言の欄が辞書でない", json.dumps({KEY: [impl]}, ensure_ascii=False), "辞書で書いて"),
                              ("一番外側が辞書でない", "[]", "一番外側は辞書で"),
                              ("壊れた JSON", "{こわれた", "JSON として壊れています"), ("無い", None, "無いか")):
        conf.unlink(missing_ok=True) if text is None else conf.write_text(text, encoding="utf-8")
        if both(impl + "\t2")[:2] != (2, 2):
            ng.append(f"{label}とき、関門は止まるのに要約は読めたことにした")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            main(["--gate-file", str(lst), "--config", str(conf)], today, repo)
        if want not in err.getvalue() or ("JSON として" in err.getvalue()) != (label == "壊れた JSON"):
            ng.append(f"{label}ときの案内が合っていない: {err.getvalue().splitlines()[:1]}")
    for x in ng[:12]:
        print(f"self-test NG: {x}")
    if len(ng) > 12:
        print(f"self-test NG: ほか {len(ng) - 12} 件")
    return not ng


def self_test() -> int:
    from _gitenv import isolate
    isolate()                    # 作る一時のリポジトリを、外のリポジトリに向けない
    import tempfile
    ok = True
    with tempfile.TemporaryDirectory() as td:
        r = Path(td)
        gate = r / "g.txt"
        conf = r / "stages.json"
        core = "実装網羅（条件7: Figma にあるものは全部実装）"
        conf.write_text(json.dumps({KEY: {core: {"why": "x", "reviewBy": "2099-01-01"}}},
                                   ensure_ascii=False), encoding="utf-8")

        full = r / "full.jsonl"
        full.write_text(json.dumps({"name": "ほかの段", "status": "pass"}, ensure_ascii=False) + "\n", encoding="utf-8")

        def run(lines, more=("--result-file", str(full))):
            import io, contextlib
            gate.write_text("\n".join(lines) + "\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["--gate-file", str(gate), "--config", str(conf), *more])
            return rc, buf.getvalue()

        rc, out = run([core + "\t1"])
        if "確かめて違反**（**宣言はあるが、覆えない**）" not in out or "覆っている" in out:
            print("self-test NG: **関門が拒む違反を、宣言で覆えたように言っています**"); ok = False
        if "合っていないことが分かっている状態" not in out:
            print("self-test NG: 違反が、Figma と合っていない状態だと言いません"); ok = False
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
        # 控えを渡されていなければ、飛ばした段があるかは分からない。落ちた段が並んでいても言う
        for lines in ([core + "\t0"], [core + "\t0", "鮮度（条件4: Figma 本体）\t2"]):
            rc, out = run(lines, ())
            if rc != 0 or PASSED in out or "飛ばした段があるかは言えません" not in out or UNSURE in out.split("飛ばした段があるか")[-1]:
                print(f"self-test NG: **控えを渡されていないのに、測って合格と言いました**:\n{out}"); ok = False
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
        # 担当でない機体で飛ばした段は、終了コード 0 でも「測って合格」と言わない
        rc, out = with_results(
            [core + "\t0", fresh + "\t0"],
            [{"name": core, "status": "pass", "reason": "passed"},
             {"name": fresh, "status": "pass", "reason": "passed", "elsewhere": ["design/ の担当は Mac mini"]}])
        if rc != 0 or "すべて測って合格" in out or "保証していないもの" not in out \
                or "見ていません**（design/ の担当は Mac mini）" not in out or out.count("測って合格") != 1:
            print(f"self-test NG: **担当でない機体で飛ばした鮮度を、測って合格と言いました**:\n{out}"); ok = False
        # **予告した中核の段が違反でも検査全体は 0。**止まったのか通ったのかを言う（#251）
        gate.write_text(core + "\t1\n" + fresh + "\t2\n", encoding="utf-8")
        ahead = r / "expected"
        for body, want in ((core + "\n", 1), ("", 0), (None, 0)):
            if body is not None:
                ahead.write_text(body, encoding="utf-8")
            elif ahead.exists():
                ahead.unlink()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = main(["--gate-file", str(gate), "--expected-file", str(ahead)])
            line = next((x for x in buf.getvalue().splitlines() if x.startswith("  条件") and "確かめて違反" in x), "")
            if rc != 0 or (EXPECTED in line) != bool(want) or ("一覧を読めません" in buf.getvalue()) != (body is None):
                print(f"self-test NG: **予告した段を、関門に数えていないと言いません**（{body!r}）:\n{buf.getvalue()}"); ok = False
        res.write_text("{壊れた\n", encoding="utf-8")
        gate.write_text(core + "\t0\n", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            main(["--gate-file", str(gate), "--result-file", str(res)])
        if PASSED in buf.getvalue():
            print("self-test NG: 控えを読めないのに、すべて測って合格と言いました"); ok = False
        gate.write_text(core + "\t2\n", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = main(["--gate-file", str(gate), "--result-file", str(res)])
        if rc != 0 or "確かめられなかった" not in buf.getvalue() or "未実施" in buf.getvalue():
            print("self-test NG: 控えが読めないとき、条件ごとの表示まで止めました"); ok = False
        ok = _test_same_as_gate(r) and ok
        if read_details(r / "ない.jsonl") is not None or read_details(None) != {}:
            print("self-test NG: 無い控えを「0 件」として読みました"); ok = False
    print("self-test: " + ("OK" if ok else "NG"))
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # 関門（not_yet_check.py）と同じく、例外は「言えない」にする
        print(f"例外で止まりました: {e}")
        sys.exit(2)
