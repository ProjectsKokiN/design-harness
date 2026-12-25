#!/usr/bin/env python3
"""画面の中で、変数のコレクションごとのモードが食い違っている所を報せる（#191・2026-11-04）。

## なぜ要るか

2026-11-04、portfolio のスマホの画面で、Typography のコレクションは SP のモードにしていたのに、Width&Height には
SP を付け忘れていた所が 32 あり、Icon/S の SP の値が使われていなかった。**どの検査にも出なかった。**
値の照合は「Figma に書いてある値」と実装を比べるので、Figma の中でモードを付け忘れると、間違った値どうしが一致する。

## 見るもの

画面の書き出しの `modes=`（節点に明示したモード。2026-11-04 からの器・REST 版が書く）を、親から子へ受け継いで、
**同じ名前のモード（SP など）を持つコレクションどうしが、別のモードになっている**節点を数える。
「同じ名前のモード」は Variables の書き出しの各コレクションの modes から決める（名前を決め打ちしない）。

報せるのは、モードを明示した節点だけ（その下の節点はすべて同じ食い違いを受け継ぐので、数えると同じことを何度も言う）。

## 既定のモードが替わっていないか（`--defaults`・#235・2026-12-24）

モードを明示していない画面は、コレクションの**既定のモード**で描かれる。既定が替わると、画面を1つも触っていないのに
見え方が一斉に変わる（ある案件で既定が Mobile から Desktop に替わり、既定に頼っていた枠が65あった）。

    mode_consistency_check.py --defaults design/figma/modes.json --variables … --frames … --update   # 取り直した直後に控える
    mode_consistency_check.py --defaults design/figma/modes.json --variables … --frames …            # 控えと比べる（段はこれ）

控えには、コレクションごとの既定のモードと、**モードを明示していない画面の数**が入る。

- 既定が替わっていたら**止める**。意図した変更なら、書き出しを取り直してから `--update` で控え直す
- 明示していない画面の数が変わったときは、名前を出すだけで止めない（画面を足せば変わる数なので）
- Figma が替わったことは、変数を取り直すまで分からない（REST の変数は Enterprise 限定で、鮮度の検査では読めない）
- 区画（SECTION）やページに付けたモードは、画面の書き出しに出ない。その画面も「明示していない」に数える

どちらの使い方でも、変数の書き出しにある注意（一覧に出ない変数・読めなかった値・同じ CSS の名前になる変数・#239）を並べる。

## 捕まえないもの

- モードの名前がコレクションごとに違う設計（例: Typography は SP・Width&Height は Mobile）。名前で対応を取るため
- どのモードにすべきか（それはデザイナーが決める）
- 確かめた方法: --self-test（食い違い・受け継ぎ・そろった例・明示の無い書き出し・入力が欠けた場合）

## 終了コード

    0  食い違いは無い
    1  食い違いがある（--defaults では、既定のモードが替わった）
    2  確かめられなかった（書き出し・Variables が無い、行が1つも無い、
       モードの明示が1つも無く、モードを書く器で取った書き出しかも分からない）
"""

import argparse
import json
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
sys.path.insert(0, _HERE)
try:
    import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
    from figma_names import css_collisions
finally:
    sys.path.remove(_HERE)


def collection_modes(variables):
    """コレクション名 → そのモードの名前の一覧（先頭が既定）"""
    out = {}
    for name, c in (variables.get("collections") or {}).items():
        if isinstance(c, dict) and isinstance(c.get("modes"), list):
            # 既定を先頭に置く。並びの先頭が既定とは限らない（#235）。既定の無い古い書き出しは、並びの先頭と見なす
            base = c.get("defaultMode")
            out[name] = ([base] if base in c["modes"] else []) + [m for m in c["modes"] if m != base]
    return out


def variable_notes(doc, bound=()):
    """変数の書き出しにある注意（#239）。止めないが、使う側が知らないと色が1つ欠ける。"""
    meta, out = doc.get("$meta") or {}, []
    for v in meta.get("一覧に出ない変数") or []:
        out.append(f'コレクションの一覧に出ない変数: {v.get("name")}（{v.get("id")}・{v.get("from")}）。使うなら案件の生成器で補う')
    # 層に結んであるのに一覧に出ない変数は、画面と部品の書き出しに名前が出る（2026-12-25 からの器）。無い書き出しは「見ていない」と言う
    known, unseen = {v.get("id") for v in meta.get("一覧に出ない変数") or []}, []
    for name, d in bound:
        ghosts = (d.get("$meta") or {}).get("一覧に出ない変数")
        if ghosts is None:
            unseen.append(name)
        for v in ghosts or []:
            if v.get("id") not in known:
                known.add(v.get("id"))
                out.append(f'層に結んであるのに、変数の一覧に出ない変数: {v.get("name") or "（引けません）"}（{v.get("id")}・{name} の {v.get("from")}）。'
                           "消した変数の結びつきが残っています。Figma で結び直すか、案件の生成器で補う")
    looked = meta.get("一覧に出ない変数を探した所")
    if looked is not None:
        out.append(f'一覧に出ない変数は、{"・".join([*looked, *(n for n, _ in bound if n not in unseen)])}を探しました'
                   + (f'。{"・".join(unseen)} だけが結んでいる変数は見ていません（2026-12-25 からの器で取り直すと分かります。REST の書き出しでは分かりません）' if unseen else "")
                   + ("" if "ファイルの変数の一覧" in looked else "（**Figma に、ファイルの変数の一覧を返す機能がありませんでした**）"))
    for v in meta.get("読めなかったもの") or []:
        out.append(f'値を読めなかった変数: {v.get("variable")}（{v.get("why")}）')
    names = [f'{v.get("name")}' for c in (doc.get("collections") or {}).values() if isinstance(c, dict)
             for v in c.get("variables") or [] if isinstance(v, dict) and any(ch.isalnum() for ch in str(v.get("name")))]
    for css, group in css_collisions(names).items():
        out.append(f'違う変数が、同じ CSS の変数名 {css} になる: {"・".join(group)}')
    return out


def unspecified(docs, cols):
    """モードが2つ以上あるコレクションごとの、モードを明示していない画面の名前。"""
    out = {c: [] for c, modes in sorted(cols.items()) if len(modes) > 1}
    for d in docs:
        for fid, fr in frames_of(d).items():
            rows = fr.get("rows") if isinstance(fr, dict) else None
            if not isinstance(rows, list) or not rows:
                continue
            own = own_modes(rows[0]) or {}
            for c in out:
                if c not in own:
                    out[c].append(f'{fr.get("name", fid)}（{fid}）')
    return out


def check_defaults(path, variables, docs, cols, update):
    """既定のモードを控えと比べる（#235）。"""
    raw = variables.get("collections") or {}
    old_form = [n for n in cols if not raw[n].get("defaultMode")]
    if old_form:
        print(f"**既定のモードを確かめられません**: 書き出しに defaultMode がありません（{'・'.join(old_form)}）。"
              "2026-12-24 からの export_variables.js で取り直してください", file=sys.stderr)
        return 2
    bare = unspecified(docs, cols)
    now = {n: {"既定": raw[n]["defaultMode"], "ID": (raw[n].get("modeIds") or {}).get(raw[n]["defaultMode"]),
               **({"明示していない画面": len(bare[n])} if n in bare else {})} for n in sorted(cols)}
    if update:
        path.write_text(json.dumps({"$これは何": "コレクションの既定のモードの控え（mode_consistency_check.py --defaults … --update が書く。手で直さない）",
                                    "collections": now}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"既定のモードを控えました: コレクション {len(now)}（{path}）")
        return 0
    try:
        old = json.loads(path.read_text(encoding="utf-8"))["collections"]
        if not isinstance(old, dict) or not old:
            raise ValueError("collections が空です")
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"**既定のモードの控えを読めません**: {path}（{type(e).__name__}）。書き出しを取り直した直後に --update で控えてください",
              file=sys.stderr)
        return 2
    bad, notes = [], []
    for n in sorted(set(old) | set(now)):
        if n not in now:
            bad.append(f"{n}: 控えにあるコレクションが、書き出しにありません（改名か削除）")
        elif n not in old:
            notes.append(f"{n}: 新しいコレクション（既定 {now[n]['既定']}）。--update で控える")
        else:
            a, b = old[n], now[n]
            same = a.get("ID") == b["ID"] if a.get("ID") and b["ID"] else a.get("既定") == b["既定"]
            if not same:
                names = bare.get(n, [])
                bad.append(f"{n}: 既定のモードが {a.get('既定')} → {b['既定']} に替わりました。" + (f"モードが1つだけになったので、このコレクションの変数を使う画面が全部、{b['既定']} で描かれます（枚数は数えていません）"
                           if n not in bare else f"モードを明示していない画面 {len(names)} 枚の見え方が変わります")
                           + (f": {'・'.join(names[:12])}{' ほか' if len(names) > 12 else ''}" if names else ""))
            elif a.get("既定") != b["既定"]:
                notes.append(f"{n}: 既定のモードの名前が {a.get('既定')} → {b['既定']} に変わりました（同じモード）")
            if same and a.get("明示していない画面") != b.get("明示していない画面"):
                notes.append(f"{n}: モードを明示していない画面の数が {a.get('明示していない画面')} → {b.get('明示していない画面')} に変わりました")
    for m in notes:
        print(f"  注意: {m}")
    if bad:
        print(f"**変数の既定のモードが、控えと違います**（{len(bad)} 件）:", file=sys.stderr)
        for m in bad:
            print(f"  {m}", file=sys.stderr)
        print("  意図した変更なら、画面と部品の書き出しを取り直してから --update で控え直してください", file=sys.stderr)
        return 1
    print(f"変数の既定のモード: 控えと同じ（コレクション {len(now)}・モードを明示していない画面 "
          + ("・".join(f"{n} {len(v)} 枚" for n, v in bare.items()) or "モードが2つ以上のコレクションなし") + "）")
    return 0


def writes_modes(doc):
    """節点のモードを書く器で取った書き出しだと分かるか。

    REST の器は「節点のモード」の印を書く。Plugin の器は、モードより後に足した「一覧に出ない変数」の欄で分かる。
    どちらも無ければ、明示が0件なのか、書かない古い器なのかを見分けられない。
    """
    meta = doc.get("$meta") or {}
    return meta.get("節点のモード") is True or "一覧に出ない変数" in meta


def can_differ(cols):
    """食い違いが起こり得るか。同じ名前のモードを、モードが2つ以上あるコレクションとほかのコレクションが持つときだけ。"""
    return any(mode in other for a, modes in cols.items() if len(modes) > 1 for mode in modes
               for b, other in cols.items() if b != a)


def frames_of(doc):
    if "frames" in doc:
        return {k: v for k, v in doc["frames"].items() if not k.startswith("$")}
    return {f"{s}/{v}": x for s, cs in (doc.get("componentSets") or {}).items()
            for v, x in (cs.get("variants") or {}).items()}


def own_modes(row):
    for col in row.split("|")[7:]:
        if col.startswith("modes="):
            try:
                return json.loads(col[len("modes="):])
            except json.JSONDecodeError:
                return None
    return {}


def check_frame(name, rows, cols):
    """1 画面ぶん。(場所, コレクション, いまのモード, そろえるモード) の一覧と、明示した節点の数"""
    found, stack, explicit = [], [], 0
    for row in rows:
        parts = row.split("|")
        if len(parts) < 7 or not parts[0].isdigit():
            continue
        depth = int(parts[0])
        while stack and stack[-1][0] >= depth:
            stack.pop()
        eff = dict(stack[-1][1]) if stack else {}
        own = own_modes(row)
        if own is None:
            found.append((f"{name} / {parts[1]}", "modes=", "読めない", "—"))
            continue
        eff.update(own)
        stack.append((depth, eff))
        if not own:
            continue
        explicit += 1
        for mode in sorted(set(eff.values())):
            for col, modes in sorted(cols.items()):
                if mode in modes and eff.get(col, modes[0]) != mode:
                    found.append((f"{name} / {parts[1]}", col, eff.get(col) or f"既定（{modes[0]}）", mode))
    return found, explicit


def main(argv=None):
    ap = argparse.ArgumentParser(description="画面の中で、コレクションごとのモードの食い違いを報せる")
    ap.add_argument("--frames", type=Path, action="append", default=[], help="画面か部品の書き出し（複数可）")
    ap.add_argument("--variables", type=Path, help="Variables の書き出し（export_variables.js）")
    ap.add_argument("--defaults", type=Path, help="既定のモードの控え。渡すと、食い違いではなく既定のモードを確かめる（#235）")
    ap.add_argument("--update", action="store_true", help="--defaults の控えを書き直す（書き出しを取り直した直後だけ）")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.frames or not a.variables:
        print("--frames と --variables が要ります", file=sys.stderr)
        return 2
    try:
        variables = json.loads(a.variables.read_text(encoding="utf-8"))
        if not isinstance(variables, dict) or not isinstance(variables.get("collections"), dict):
            raise ValueError("Variables の collections が、名前で引く形（export_variables.js の形）ではありません")
        cols = collection_modes(variables)
        docs = [json.loads(p.read_text(encoding="utf-8")) for p in a.frames]
    except (OSError, ValueError) as e:
        print(f"書き出しが読めません: {e}", file=sys.stderr)
        return 2
    if not cols:
        print("Variables の書き出しにコレクションがありません。モードを確かめられません", file=sys.stderr)
        return 2
    for m in variable_notes(variables, [(p.name, d) for p, d in zip(a.frames, docs)]):
        print(f"  注意: {m}", file=sys.stderr)
    if a.defaults:
        if not any(fr.get("rows") for d in docs for fr in frames_of(d).values() if isinstance(fr, dict)):
            print("画面が1つもありません。モードを明示していない画面を数えられません", file=sys.stderr)
            return 2
        return check_defaults(a.defaults, variables, docs, cols, a.update)
    found, explicit, n_frames, n_marked, bare, blind = [], 0, 0, 0, 0, []
    for path, d in zip(a.frames, docs):
        here = explicit
        for fid, fr in frames_of(d).items():
            rows = fr.get("rows") if isinstance(fr, dict) else None
            if not isinstance(rows, list):
                continue
            n_frames += 1
            f, e = check_frame(fr.get("name", fid), rows, cols)
            found += f
            explicit += e
            n_marked += bool(e)
            bare += not e and not writes_modes(d)
        if explicit == here and not writes_modes(d):
            blind.append(path.name)
    if not n_frames:
        print("画面が1つもありません。**0 件は「食い違いなし」ではなく「見ていない」です**", file=sys.stderr)
        return 2
    if found:
        print(f"**コレクションごとのモードが食い違っています**（{len(found)} 件）:", file=sys.stderr)
        for where, col, now, want in found[:40]:
            print(f"  {where}: {col} が {now}（ほかのコレクションは {want}）", file=sys.stderr)
        print("  Figma でその節点の変数のモードをそろえてください（付け忘れでなければ、どのモードにするかはデザイナーが決める）",
              file=sys.stderr)
        return 1
    if not can_differ(cols):
        print("モードの食い違い: 起こり得ません（同じ名前のモードを、2つ以上のコレクションが持っていません）")
        return 0
    if blind:
        print(f"**モードの食い違いを見ていません**: {'・'.join(blind)} に、明示したモードが1つもなく、モードを書く器で取った印もありません。\n"
              "  今の書き出し器で取り直すと、本当に明示が無いのか、書いていないだけなのかが分かります", file=sys.stderr)
        return 2
    print(f"モードの食い違い: 0 件（画面 {n_frames} 枚・うちモードの明示がある画面 {n_marked} 枚・モードを明示した節点 {explicit}）")
    if bare:
        print(f"  明示が無い画面のうち {bare} 枚は、モードを書く器で取った印が無い書き出しの物です。古い器で取った画面なら、見ていません")
    return 0


def self_test():
    import contextlib
    import io
    import tempfile
    ok = True

    def ck(c, m):
        nonlocal ok
        if not c:
            ok = False
            print(f"  NG: {m}")

    cols = {"Typography": ["PC", "SP"], "Width&Height": ["PC", "SP"], "Color": ["Light", "Dark"]}
    m = lambda d: "modes=" + json.dumps(d, ensure_ascii=False, separators=(",", ":"))   # noqa: E731
    f, e = check_frame("S", ["0|S|FRAME|1|1|0|0|" + m({"Typography": "SP"}), "1|A|TEXT|1|1|0|0"], cols)
    ck(f == [("S / S", "Width&Height", "既定（PC）", "SP")] and e == 1, f"**付け忘れを捕まえない**: {f}")
    f, _ = check_frame("S", ["0|S|FRAME|1|1|0|0|" + m({"Typography": "SP", "Width&Height": "SP"}),
                             "1|Card|INSTANCE|1|1|0|0|" + m({"Color": "Dark"})], cols)
    ck(f == [], f"そろっている（受け継いだ SP と別の名前の Dark）のに食い違いと言った: {f}")
    f, _ = check_frame("S", ["0|S|FRAME|1|1|0|0|" + m({"Typography": "SP", "Width&Height": "SP"}),
                             "1|Card|FRAME|1|1|0|0|" + m({"Width&Height": "PC"})], cols)
    ck(len(f) == 2 and {x[1] for x in f} == {"Typography", "Width&Height"},
       f"子で片方だけ戻した食い違いを、受け継いだモードと比べていない: {f}")
    f, _ = check_frame("S", ["0|S|FRAME|1|1|0|0|" + m({"Typography": "SP", "Width&Height": "SP"}),
                             "0|T|FRAME|1|1|0|0|" + m({"Typography": "SP"})], cols)
    ck(len(f) == 1 and f[0][0] == "S / T", f"兄弟（深さが戻った行）に前の行のモードを受け継がせた: {f}")
    with tempfile.TemporaryDirectory() as td:
        fr, vr = Path(td) / "f.json", Path(td) / "v.json"
        vr.write_text(json.dumps({"collections": {k: {"modes": v} for k, v in cols.items()}}), encoding="utf-8")
        fr.write_text(json.dumps({"frames": {"1:1": {"name": "SP_Top", "rows": ["0|SP_Top|FRAME|1|1|0|0|" + m({"Typography": "SP"})]}}}),
                      encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            ck(main(["--frames", str(fr), "--variables", str(vr)]) == 1, "食い違いがあるのに 1 でない")
            fr.write_text(json.dumps({"frames": {"1:1": {"name": "A", "rows": ["0|A|FRAME|1|1|0|0"]}}}), encoding="utf-8")
            ck(main(["--frames", str(fr), "--variables", str(vr)]) == 2, "**モードの記録が無い書き出しを、見たことにした**")
            for mark in ({"節点のモード": True}, {"一覧に出ない変数": []}):
                old = Path(td) / "old.json"
                old.write_text(fr.read_text(encoding="utf-8"), encoding="utf-8")
                fr.write_text(json.dumps({**json.loads(old.read_text(encoding="utf-8")), "$meta": mark}), encoding="utf-8")
                ck(main(["--frames", str(fr), "--variables", str(vr)]) == 0, f"モードを書く器で取った、明示の無い書き出しで 0 でない: {mark}")
                ck(main(["--frames", str(fr), "--frames", str(old), "--variables", str(vr)]) == 2, "片方の書き出しに記録が無いのに、見たことにした")
                fr.write_text(old.read_text(encoding="utf-8"), encoding="utf-8")
            # 一部の画面だけに明示があるとき、残りの枚数も言う
            keep = fr.read_text(encoding="utf-8")
            fr.write_text(json.dumps({"frames": {"1:1": {"name": "A", "rows": ["0|A|FRAME|1|1|0|0|" + m({"Typography": "SP", "Width&Height": "SP"})]}, "1:2": {"name": "B", "rows": ["0|B|FRAME|1|1|0|0"]},
                                                 "1:3": {"name": "C", "rows": ["0|C|FRAME|1|1|0|0"]}}}), encoding="utf-8")
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                rc = main(["--frames", str(fr), "--variables", str(vr)])
            ck(rc == 0 and "画面 3 枚" in said.getvalue() and "明示がある画面 1 枚" in said.getvalue() and "うち 2 枚" in said.getvalue(),
               f"明示の無い画面の枚数を言わない: {rc} {said.getvalue()}")
            fr.write_text(keep, encoding="utf-8")
            both = vr.read_text(encoding="utf-8")
            vr.write_text(json.dumps({"collections": {"A": {"modes": ["PC", "SP"]}, "B": {"modes": ["Light", "Dark"]}}}), encoding="utf-8")
            ck(main(["--frames", str(fr), "--variables", str(vr)]) == 0, "食い違いが起こり得ない案件で止めた")
            # 同じ名前のモードがあっても、どちらも1つだけなら食い違いようがない。片方が2つ以上なら起こり得る
            vr.write_text(json.dumps({"collections": {"A": {"modes": ["PC"]}, "B": {"modes": ["PC"]}}}), encoding="utf-8")
            ck(main(["--frames", str(fr), "--variables", str(vr)]) == 0, "モードが1つずつしか無い案件で止めた")
            vr.write_text(json.dumps({"collections": {"A": {"modes": ["PC", "SP"]}, "B": {"modes": ["PC"]}}}), encoding="utf-8")
            ck(main(["--frames", str(fr), "--variables", str(vr)]) == 2, "**片方だけモードが2つの案件で、起こり得ないと言った**")
            vr.write_text(both, encoding="utf-8")
            fr.write_text(json.dumps({"frames": {}}), encoding="utf-8")
            ck(main(["--frames", str(fr), "--variables", str(vr)]) == 2, "画面が無いのに 2 でない")
            ck(main(["--frames", str(fr)]) == 2, "Variables が無いのに 2 でない")
            ck(main(["--frames", str(Path(td) / "none.json"), "--variables", str(vr)]) == 2, "読めないのに 2 でない")
            vr.write_text(json.dumps({"collections": {}}), encoding="utf-8")
            ck(main(["--frames", str(fr), "--variables", str(vr)]) == 2, "コレクションが無いのに 2 でない")
    # ── 既定のモード（#235）と、変数の書き出しの注意（#239）──────────────────
    def variables(gap, meta=None, **more):
        return {"$meta": meta or {}, "collections": {
            "Gap": {"modes": ["Desktop", "Mobile"], "defaultMode": gap, "modeIds": {"Desktop": "1:0", "Mobile": "1:1"},
                    "variables": [{"name": "Gap/M"}, {"name": "Gap(M)"}]},
            "Color": {"modes": ["Light"], "defaultMode": "Light", "modeIds": {"Light": "2:0"}}, **more}}
    ck(collection_modes(variables("Mobile"))["Gap"] == ["Mobile", "Desktop"], "既定を先頭に置いていない")
    with tempfile.TemporaryDirectory() as td:
        fr, vr, rec = Path(td) / "f.json", Path(td) / "v.json", Path(td) / "modes.json"
        fr.write_text(json.dumps({"frames": {"1:1": {"name": "一覧", "rows": ["0|一覧|FRAME|1|1|0|0"]},
                                             "1:2": {"name": "詳細", "rows": ["0|詳細|FRAME|1|1|0|0|" + m({"Gap": "Mobile"})]}}}),
                      encoding="utf-8")

        def go(doc, *more):
            vr.write_text(json.dumps(doc), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stderr(out), contextlib.redirect_stdout(out):
                return main(["--frames", str(fr), "--variables", str(vr), "--defaults", str(rec), *more]), out.getvalue()
        ck(go(variables("Mobile"))[0] == 2, "控えが無いのに 2 でない")
        ck(go({"collections": [{"name": "Gap", "modes": ["Mobile"]}]})[0] == 2, "コレクションがリストの古い書き出しで 2 でない")
        ck(go(variables("Mobile"), "--update")[0] == 0
           and json.loads(rec.read_text(encoding="utf-8"))["collections"]["Gap"] == {"既定": "Mobile", "ID": "1:1", "明示していない画面": 1},
           "既定のモードと、明示していない画面の数が控えに残らない")
        ck(go(variables("Mobile"))[0] == 0, "替わっていないのに落ちた")
        rc, out = go(variables("Desktop"))
        ck(rc == 1 and "Mobile → Desktop" in out and "一覧（1:1）" in out and "詳細" not in out,
           f"**既定のモードが替わったのを、画面の名前つきで止めない**: {rc} {out}")
        ck(go(variables("Desktop"), "--update")[0] == 0 and go(variables("Desktop"))[0] == 0, "控え直しても通らない")
        go(variables("Mobile"), "--update")
        gone = variables("Mobile")
        del gone["collections"]["Gap"]
        ck(go(gone)[0] == 1, "控えにあるコレクションが消えたのを通した")
        named = variables("SP")
        named["collections"]["Gap"].update(modes=["Desktop", "SP"], modeIds={"Desktop": "1:0", "SP": "1:1"})
        rc, out = go(named)
        ck(rc == 0 and "同じモード" in out, f"モードの改名だけを、既定が替わったと言った: {rc} {out}")
        old_form = variables("Mobile")
        del old_form["collections"]["Color"]["defaultMode"]
        ck(go(old_form)[0] == 2 and go(old_form, "--update")[0] == 2, "既定の無い古い書き出しで 2 でない")
        fr.write_text(json.dumps({"frames": {"1:2": {"name": "詳細", "rows": ["0|詳細|FRAME|1|1|0|0|" + m({"Gap": "Mobile"})]}}}), encoding="utf-8")
        rc, out = go(variables("Mobile"))
        ck(rc == 0 and "1 → 0" in out, f"明示していない画面の数の変化を言わない: {rc} {out}")
        rc, out = go(variables("Mobile", {"一覧に出ない変数": [{"name": "Chart/3", "id": "V:9", "from": "別名の先"}],
                                          "読めなかったもの": [{"variable": "色/X/Light", "why": "形"}]}))
        ck(rc == 0 and "Chart/3（V:9" in out and "色/X/Light" in out and "--gap-m になる: Gap(M)・Gap/M" in out, f"変数の書き出しの注意を並べない: {out}")
        for looked, word in ((["ファイルの変数の一覧", "別名の先"], False), (["別名の先"], True)):
            rc, out = go(variables("Mobile", {"一覧に出ない変数": [], "一覧に出ない変数を探した所": looked}))
            ck(rc == 0 and "f.json だけが結んでいる変数は見ていません" in out and ("機能がありませんでした" in out) == word, f"一覧に出ない変数を、どこまで探したか言わない: {out}")
        had = json.loads(fr.read_text(encoding="utf-8"))
        for ghosts, word in (([{"id": "V:9", "name": "Chart/3", "from": "3:8"}], "層に結んであるのに、変数の一覧に出ない変数: Chart/3（V:9・f.json の 3:8）"), ([], "別名の先・f.jsonを探しました")):
            fr.write_text(json.dumps({**had, "$meta": {"一覧に出ない変数": ghosts}}), encoding="utf-8")
            rc, out = go(variables("Mobile", {"一覧に出ない変数": [], "一覧に出ない変数を探した所": ["別名の先"]}))
            ck(rc == 0 and word in out and "見ていません" not in out, f"画面だけが結んでいる変数を言わない: {out}")
        # モードが1つだけになったら、画面の数を 0 枚と言わない（本物の Figma で分かった形）
        one = variables("Mobile")
        fr.write_text(json.dumps(had), encoding="utf-8")
        go(one, "--update")
        one["collections"]["Gap"] = {**one["collections"]["Gap"], "modes": ["Desktop"], "defaultMode": "Desktop", "modeIds": {"Desktop": "gone"}}
        rc, out = go(one)
        ck(rc == 1 and "0 枚" not in out and "モードが1つだけになった" in out, f"モードが1つになったのに、影響する画面が 0 枚と言った: {out}")
        fr.write_text(json.dumps({"frames": {}}), encoding="utf-8")
        ck(go(variables("Mobile"))[0] == 2, "画面が無いのに 2 でない")
    print("self-test: OK" if ok else "self-test: NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
