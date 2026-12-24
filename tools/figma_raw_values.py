#!/usr/bin/env python3
"""**Figma の中で、変数・スタイルに結ばれていない値**を並べる（候補6・2026-11-03）。

**これはデザイナーへの報せです。実装の合否には使いません**（Figma が唯一の正なので、
Figma の直値を直すかどうかはデザイナーが決める）。verify.sh では note（落とさない段）で呼ぶ。

外部の実践例 ds-base-ui の `audit.figma.js`（自動レイアウトの余白・塗り・線・角丸が変数に
結ばれていない所と、文字スタイルの無い文字を全件洗い出す）から取り入れた。

## 見るもの（書き出しの行から）

    色       fill= の `SOLID:#…`（単色）とグラデーションの止め色の `#…`
    角丸     radius= の数字
    余白     layout= の上・右・下・左・すき間のうち 0 でない数字で、bind= に無いもの
             （**bind= は 2026-11-03 からの書き出し器が書く。**書き出しに1件も無ければ余白は見ていないと言う）
    線の太さ strokeWeight= の数字
    文字     ts=（文字スタイル）の無い文字
    寸法     width・height の**片方だけ**が bind= にあり、もう片方が固定（sz= が FIXED か、sz= が無い）のもの（#190）。
             Figma は縦横比を固定した節点で幅を変数に結ぶと、高さの結びを外す（2026-11-04 portfolio で実測。
             unlockAspectRatio してから両方を結ぶ）。片方だけの結びは、もう片方が直値になっている

**意図した直値**は、Figma の節点に印を付けて外す（`setSharedPluginData('harness', 'raw', '<欄,欄>')`。
欄は fill・radius・padding・gap・strokeWeight・textStyle）。書き出し器が `raw=` として行に書く。
印は理由を持てないので、外した数を毎回出す。**理由と決定を残したい物・数を止めたい物は、下の宣言に書く。**

## 理由つきの宣言（`--known`・#236・#224・2026-12-24）

    {"decisions": ["design/DECISIONS.md"],
     "known": [
       {"kind": "余白", "place": "部品 UI Stack > 帯", "measured": {"value": "itemSpacing=8", "count": 1},
        "why": "帯は変数に結ばなくてよい", "decision": {"id": "140", "says": "決定の文の一部（原文）"}},
       {"kind": "文字", "place": "*", "measured": {"count": 43}, "why": "…", "undecided": "本人に聞いている"}]}

- `place` は結果に出る場所のまま。後ろを `*` にすると、その頭で始まる全部
- `measured` の値と件数が実際と違う・当たる物が無い・引用先の決定が無いときは **1**。宣言に無い直値も 1
- `--kinds 文字` のように種類を絞ると、その種類だけを見る（「文字スタイルの無い文字」を止める段にするとき）

## 終了コード

    0  直値は無い（印つきは除く）
    1  直値がある（**報せ**。直すかどうかはデザイナーが決める）
    2  確かめられなかった（書き出しが無い・行が1つも無い）
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401
import _declared

HEX_RX = re.compile(r"#[0-9a-fA-F]{6,8}\b")
NUM_RX = re.compile(r"^-?\d+(?:\.\d+)?$")
KINDS = ("色", "角丸", "線の太さ", "文字", "寸法", "余白")
SPACING_FIELDS = ("paddingTop", "paddingRight", "paddingBottom", "paddingLeft", "itemSpacing")


def blocks_of(doc):
    """書き出しから (場所の名前, 行の一覧) を取り出す。"""
    out = []
    for fid, fr in (doc.get("frames") or {}).items():
        if isinstance(fr, dict) and isinstance(fr.get("rows"), list):
            out.append((f"画面 {fr.get('name') or fid}", fr["rows"]))
    for key in ("componentSets", "singleComponents"):
        sets = doc.get(key) or {}
        if not isinstance(sets, dict):
            continue
        for name, s in sets.items():
            # **古い形の書き出し**（414 の components.json は variants が数）は行を持たないので数えない。
            # 例外で止めず、行が1つも無ければ「見ていない」（2）になる（2026-11-03 FlashEnglish のセッションが踏んだ）
            variants = s.get("variants") if isinstance(s, dict) else None
            if not isinstance(variants, dict):
                continue
            for vname, v in variants.items():
                if isinstance(v, dict) and isinstance(v.get("rows"), list):
                    out.append((f"部品 {name}" + ("" if vname == "-" else f"/{vname}"), v["rows"]))
    return out


def scan_rows(where, rows, has_bind):
    found = []
    for row in rows:
        cols = row.split("|")
        if len(cols) < 3 or not cols[0].isdigit():
            continue
        name, kind = cols[1], cols[2]
        seg = {}
        for c in cols[3:]:
            k, sep, v = c.partition("=")
            if sep:
                seg[k] = v
        raw = {x.strip() for x in seg.get("raw", "").split(",") if x.strip()}
        place = f"{where} > {name}"
        fill = seg.get("fill", "")
        if fill and "fill" not in raw and ("SOLID:#" in fill or ("@" in fill and HEX_RX.search(fill))):
            found.append(("色", place, fill[:60]))
        if "radius" in seg and "radius" not in raw:
            nums = [x for x in seg["radius"].split(",") if NUM_RX.match(x) and float(x) != 0]
            if nums:
                found.append(("角丸", place, seg["radius"]))
        sw = seg.get("strokeWeight")
        # **線の無い節点は数えない。** 器は線の有無にかかわらず strokeWeight を書く（既定 1）。
        # 2026-11-03、aub で取り直した書き出しに当てると「線の太さ 860 件」と出た（線の無い節点の既定値）
        if sw and "stroke" in seg and "strokeWeight" not in raw and NUM_RX.match(sw) and float(sw) != 0:
            found.append(("線の太さ", place, sw))
        if kind == "TEXT" and "ts" not in seg and "textStyle" not in raw:
            found.append(("文字", place, "文字スタイルが無い"))
        bound = {b.split(":")[0] for b in seg.get("bind", "").split(",") if b}
        if has_bind and ("width" in bound) != ("height" in bound):
            have, other = ("width", "height") if "width" in bound else ("height", "width")
            sz = seg.get("sz", "FIXED,FIXED").split(",")
            fixed = (sz[1] if other == "height" else sz[0]) == "FIXED" if len(sz) == 2 else True
            if fixed and other not in raw:
                found.append(("寸法", place, f"{have} だけ結び、{other} は直値（縦横比の固定で結びが外れていないか）"))
        if has_bind and "layout" in seg:
            vals = seg["layout"].split(",")[:5]
            for f, v in zip(SPACING_FIELDS, vals):
                key = "gap" if f == "itemSpacing" else "padding"
                if NUM_RX.match(v) and float(v) != 0 and f not in bound and key not in raw and f not in raw:
                    found.append(("余白", place, f"{f}={v}"))
    return found


def load_known(path, kinds):
    """宣言を読む。(宣言, 決定の記録)。書き方の誤りは CannotTell。"""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise _declared.CannotTell(f"宣言を読めません: {path}: {e}") from e
    known = doc.get("known") if isinstance(doc, dict) else None
    if not isinstance(known, list):
        raise _declared.CannotTell(f"宣言に known（配列）がありません: {path}")
    for k in known:
        m = k.get("measured") if isinstance(k, dict) else None
        if not isinstance(m, dict) or k.get("kind") not in KINDS or not _declared.filled(k.get("place")) or type(m.get("count")) is not int \
                or m["count"] < 1 or set(m) - {"value", "count"} or ("value" in m and not _declared.filled(m["value"])):
            raise _declared.CannotTell(f"known には kind（{'・'.join(KINDS)}）・place・measured（count と、あれば value）が要ります: {json.dumps(k, ensure_ascii=False)}")
        bad = _declared.shape_error(k)
        if bad:
            raise _declared.CannotTell(f"known（{k['kind']} {k['place']}）: {bad}")
    return [k for k in known if k["kind"] in kinds], _declared.load_decisions(doc.get("decisions"))


def apply_known(found, known, decisions):
    """宣言を当てる。(宣言に無い物, 宣言の誤り, 認めた物の文)。1つの物に当てる宣言は、最初の1つだけ。"""
    hits, rest = [[] for _ in known], []
    for f in found:
        kind, place, detail = f
        at = [i for i, k in enumerate(known) if k["kind"] == kind and k["measured"].get("value", detail) == detail
              and (place.startswith(k["place"][:-1]) if k["place"].endswith("*") else place == k["place"])]
        (hits[at[0]] if at else rest).append(f)
    errors, said = [], []
    for k, h in zip(known, hits):
        head, want = f"{k['kind']} {k['place']}", k["measured"]["count"]
        cite = _declared.citation_error(k, decisions)
        if cite:
            errors.append(f"  {head}: {cite}")
        if not h:
            now = sorted({d for kind, place, d in rest if (kind, place) == (k["kind"], k["place"])})
            errors.append(f"  {head}: 当たる直値がありません（宣言が古い）" + (f"。いまの値は {'・'.join(now)}（宣言 {k['measured'].get('value')}）" if now else ""))
        elif len(h) != want:
            errors.append(f"  {head}: 件数が宣言と違います（実測 {len(h)}・宣言 {want}）" + ("" if len(h) > want else "。減ったので、宣言を直してください"))
        else:
            said.append(f"  認めた {head} {want} 件 — {_declared.say_why(k)}")
    return rest, errors, said + _declared.waiting(known) + _declared.unread(known, decisions)


def check(paths, known_path=None, kinds=KINDS):
    docs = []
    for p in paths:
        try:
            docs.append((p, json.loads(Path(p).read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError) as e:
            return 2, [f"書き出しが読めません: {p}: {e}"]
    blocks = [b for _, d in docs for b in blocks_of(d)]
    n_rows = sum(len(r) for _, r in blocks)
    if not blocks or not n_rows:
        return 2, [f"**行が1つもありません**（{', '.join(map(str, paths))}）。見ていません"]
    has_bind = any("|bind=" in r for _, rows in blocks for r in rows)
    found = [f for where, rows in blocks for f in scan_rows(where, rows, has_bind) if f[0] in kinds]
    marked = sum("|raw=" in r for _, rows in blocks for r in rows)
    errors, said = [], []
    if known_path is not None:
        try:
            known, decisions = load_known(known_path, kinds)
        except _declared.CannotTell as e:
            return 2, [str(e)]
        if not has_bind and any(k["kind"] in ("余白", "寸法") for k in known):
            return 2, ["余白・寸法の宣言がありますが、書き出しに bind= が無いので確かめられません（書き出し器で取り直す）"]
        found, errors, said = apply_known(found, known, decisions)
    head = (f"Figma の直値: 書き出し {len(docs)} 本・場所 {len(blocks)}・行 {n_rows}"
            + (f"・見た種類 {'・'.join(kinds)} だけ" if tuple(kinds) != KINDS else "")
            + (f"・**理由の無い印（raw=）で外した節点 {marked}**" if marked else "")
            + ("" if has_bind or not {'余白', '寸法'} & set(kinds) else "・**余白は見ていません**（書き出しに bind= が無い。2026-11-03 以降の書き出し器で取り直す）"))
    if not found and not errors:
        return 0, [head, *said, "  変数・スタイルに結ばれていない値はありません" + ("（認めた物のほかに）" if said else "")]
    by_kind = {}
    for k, place, detail in found:
        by_kind.setdefault(k, []).append(f"  {place}: {detail}")
    lines = ["**宣言が、実際と合いません**:", *errors] if errors else []
    if found:
        lines.append("**Figma の中に、変数・スタイルに結ばれていない値があります**（"
                     + ("宣言に無い物" if known_path is not None else "デザイナーへの報せ。実装の合否には使いません") + "）:")
    for k, items in by_kind.items():
        lines.append(f" {k} {len(items)} 件")
        lines += items[:30] + ([f"  …ほか {len(items) - 30} 件"] if len(items) > 30 else [])
    lines += said
    lines += ["  意図した直値なら、理由つきで --known の宣言に書くか、Figma の節点に印を付けると外れます: "
              "setSharedPluginData('harness', 'raw', '<fill,radius,padding,gap,strokeWeight,textStyle>')", head]
    return 1, lines


def self_test():
    import tempfile
    ok = True

    def ck(c, m):
        nonlocal ok
        if not c:
            ok = False
            print(f"  NG: {m}")

    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "frames.json"

        def run(rows):
            f.write_text(json.dumps({"frames": {"1:1": {"name": "Top", "rows": rows}}}), encoding="utf-8")
            return check([f])

        rc, out = run(["0|Top|FRAME|10|10|0|0|fill=Frame/Neutral/Default|layout=16,0,0,0,8,VERTICAL,HUG,FIXED,MIN,MIN|bind=paddingTop:Gap/M,itemSpacing:Gap/S",
                       "1|T|TEXT|1|1|0|0|fill=Text/Neutral/Default|ts=Body/M"])
        ck(rc == 0, f"結ばれている値を直値と言った: {rc} {out}")
        rc, out = run(["0|Top|FRAME|10|10|0|0|fill=SOLID:#ff0000|radius=8|strokeWeight=2|stroke=あり|layout=16,0,0,0,8,VERTICAL,HUG,FIXED,MIN,MIN|bind=paddingTop:Gap/M",
                       "1|T|TEXT|1|1|0|0|fill=Text/Neutral/Default"])
        text = "\n".join(out)
        ck(rc == 1, f"直値を報せない: {rc}")
        for k in ("色 1 件", "角丸 1 件", "線の太さ 1 件", "文字 1 件", "余白 1 件"):
            ck(k in text, f"{k} を数えていない: {text}")
        ck("itemSpacing=8" in text and "paddingTop" not in text.split("余白")[1], f"結んだ余白まで直値と言った: {text}")
        # 寸法の片方だけの結び（#190）。両方・どちらも無し・もう片方が伸びる（HUG）・印つきは報せない
        rc, out = run(["0|Top|FRAME|10|10|0|0|bind=paddingTop:Gap/M",
                       "1|Icon|INSTANCE|24|24|0|0|bind=width:Icon/M|sz=FIXED,FIXED"])
        ck(rc == 1 and any("寸法 1 件" in x for x in out) and any("width だけ結び" in x for x in out),
           f"**幅だけ結んだ寸法を報せない**: {out}")
        rc, out = run(["0|Top|FRAME|10|10|0|0|bind=paddingTop:Gap/M",
                       "1|A|INSTANCE|24|24|0|0|bind=width:Icon/M,height:Icon/M|sz=FIXED,FIXED",
                       "1|B|FRAME|24|24|0|0|bind=width:Icon/M|sz=FIXED,HUG",
                       "1|C|FRAME|24|24|0|0|bind=width:Icon/M|raw=height"])
        ck(rc == 0, f"両方の結び・伸びる高さ・印つきを報せた: {out}")
        rc, out = run(["0|Top|FRAME|10|10|0|0|strokeTopWeight=1|strokeWeight=1"])
        ck(rc == 0, f"線の無い節点の既定の太さを直値と言った: {rc} {out}")
        rc, out = run(["0|Top|FRAME|10|10|0|0|fill=SOLID:#ff0000|radius=8|raw=fill,radius"])
        ck(rc == 0, f"印を付けた直値を報せた: {rc} {out}")
        ck("印（raw=）で外した節点 1" in out[0], f"理由の無い印で外した数を言わない: {out}")

        # 理由つきの宣言（#236・#224）
        log, kf = Path(td) / "log.md", Path(td) / "known.json"
        log.write_text("140. 2026-12-18 帯は変数に結ばなくてよい\n", encoding="utf-8")
        f.write_text(json.dumps({"frames": {"1:1": {"name": "Top", "rows": [
            "0|Top|FRAME|10|10|0|0|bind=paddingTop:Gap/M", "1|帯|FRAME|9|9|0|0|layout=0,0,0,0,8,VERTICAL,HUG,FIXED,MIN,MIN",
            "1|T|TEXT|1|1|0|0|fill=Text/A", "1|T|TEXT|1|1|0|0|fill=Text/A", "1|U|TEXT|1|1|0|0|fill=Text/A"]}}}), encoding="utf-8")
        ok_dec = {"why": "帯は結ばない", "decision": {"id": "140", "says": "変数に結ばなくてよい"}}
        band = {"kind": "余白", "place": "画面 Top > 帯", "measured": {"value": "itemSpacing=8", "count": 1}, **ok_dec}
        text = {"kind": "文字", "place": "画面 Top > *", "measured": {"count": 3}, "why": "まだ付けていない", "undecided": "本人に聞いている"}

        def declared(*known, kinds=None, decisions=(str(log),)):
            kf.write_text(json.dumps({"decisions": list(decisions), "known": list(known)}), encoding="utf-8")
            r, o = check([f], kf, kinds or KINDS)
            return r, "\n".join(o)
        rc, out = declared(band, text)
        ck(rc == 0 and "認めた 余白 画面 Top > 帯 1 件 — 帯は結ばない（決定 140" in out and "本人の判断待ちの宣言が 1 件あります**: 本人に聞いている" in out, f"宣言した直値を認めない: {rc} {out}")
        ck(declared(band)[0] == 1 and "文字 3 件" in declared(band)[1], "**宣言の無い直値を通した**")
        for change, word in (({"measured": {"value": "itemSpacing=12", "count": 1}}, "いまの値は itemSpacing=8（宣言 itemSpacing=12）"), ({"place": "画面 Top > 無い"}, "当たる直値がありません"),
                             ({"decision": {"id": "141", "says": "変数に結ばなくてよい"}}, "記録にありません"), ({"decision": {"id": "140", "says": "書いていない文です"}}, "引用した文")):
            rc, out = declared({**band, **change}, text)
            ck(rc == 1 and word in out, f"**宣言が実際と違うのに通した**（{change}）: {rc} {out}")
        for n, word in ((2, "実測 3・宣言 2"), (4, "減ったので")):
            rc, out = declared(band, {**text, "measured": {"count": n}})
            ck(rc == 1 and word in out, f"**件数が違うのに通した**（{n}）: {rc} {out}")
        ck(declared(text, kinds=("文字",))[0] == 0 and declared(band, text, kinds=("文字",))[0] == 0 and declared(kinds=("文字",))[0] == 1, "種類を絞ったときの答えが違う")
        for bad in ({**band, "why": ""}, {**band, "measured": {}}, {**band, "kind": "x"}, {"kind": "余白", "place": "x", "measured": {"count": 1}, "why": "x"}, {**band, "measured": {"count": True}}, "x"):
            ck(declared(bad)[0] == 2, f"書き方の誤った宣言を 2 にしない: {bad}")
        ck(declared(band, text, decisions=("none.md",))[0] == 2 and check([f], Path(td) / "none.json")[0] == 2, "読めない宣言・決定を 2 にしない")
        f2 = Path(td) / "nobind.json"
        f2.write_text(json.dumps({"frames": {"1:1": {"rows": ["0|Top|FRAME|1|1|0|0|fill=Frame/A"]}}}), encoding="utf-8")
        declared(band)
        ck(check([f2], kf)[0] == 2, "余白を見られない書き出しで、余白の宣言を確かめたことにした")
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            declared(text)
            ck(main([str(f), "--known", str(kf), "--kinds", "文字"]) == 0 and main([str(f), "--known", str(kf)]) == 1 and main([str(f), "--kinds", "字"]) == 2, "入口が --known・--kinds を渡していない")
        rc, out = run(["0|Top|FRAME|10|10|0|0|fill=Frame/A>#ffffff@1"])
        ck(rc == 1 and "色 1 件" in "\n".join(out), f"グラデーションの止め色の直値を見ていない: {out}")
        rc, out = run(["0|Top|FRAME|10|10|0|0|layout=16,0,0,0,8,VERTICAL,HUG,FIXED,MIN,MIN"])
        ck(rc == 0 and any("余白は見ていません" in x for x in out), f"bind= の無い書き出しで、余白を見ていないと言わない: {out}")
        rc, _ = run([])
        ck(rc == 2, f"行が無いのに 2 でない: {rc}")
        comp = Path(td) / "components.json"
        comp.write_text(json.dumps({"componentSets": {"Button": {"variants": {"Size=M": {"rows": [
            "0|Size=M|COMPONENT|10|10|0|0|fill=SOLID:#000000"]}}}}}), encoding="utf-8")
        rc, out = check([comp])
        ck(rc == 1 and any("部品 Button/Size=M" in x for x in out), f"部品の直値を場所つきで言わない: {out}")
        old = Path(td) / "old.json"
        old.write_text(json.dumps({"componentSets": {"Button": {"variants": 4, "props": {}}}}), encoding="utf-8")
        rc, out = check([old])
        ck(rc == 2, f"古い形（variants が数）で 2 を返さない: {rc} {out}")
        ck(main([str(comp)]) == 1 and main([str(Path(td) / "none.json")]) == 2, "入口の終了コードが違う")
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()):
            ck(main([]) == 2, "書き出しを指定しないのに 2 でない")
        f.write_text(json.dumps({"frames": {"1:1": {"rows": ["0|Top|FRAME|1|1|0|0|fill=Frame/A"]}}}), encoding="utf-8")
        ck(main([str(f)]) == 0, "入口が直値の無い書き出しで 0 を返さない")

    print("self-test: OK" if ok else "self-test: NG")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Figma の中で変数・スタイルに結ばれていない値を並べる（報せ）")
    ap.add_argument("exports", nargs="*", type=Path, help="frames.json・components.json")
    ap.add_argument("--known", type=Path, help="理由つきの宣言（measured・why・decision か undecided）。渡すと、宣言に無い物・合わない宣言を違反（1）にする")
    ap.add_argument("--kinds", help=f"見る種類をカンマ区切りで（{'・'.join(KINDS)}）。省くと全部")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.exports:
        print("書き出しを指定してください（frames.json・components.json）。見ていません", file=sys.stderr)
        return 2
    kinds = tuple(k.strip() for k in a.kinds.split(",")) if a.kinds is not None else KINDS
    if set(kinds) - set(KINDS):
        print(f"知らない種類です: {a.kinds}（{'・'.join(KINDS)}）。見ていません", file=sys.stderr)
        return 2
    rc, lines = check(a.exports, a.known, kinds)
    for x in lines:
        print(x, file=sys.stderr if rc else sys.stdout)
    if rc == 2:
        return 2
    if rc != 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
