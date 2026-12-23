#!/usr/bin/env python3
"""下流のファイルが上流より古くないかを見る（鮮度差の検査）。

414 の実害（2026-08-28 発覚）: Figma の全量書き出し（figma/components.json・
08-27 更新）に判定記録（components/components.json・08-12 更新）が15日
追随せず、その断絶を検知する仕組みが無かった。依存の鎖のうち

    Figma 本体 → 書き出し        … figma_freshness.py が見る
    書き出し → 判定・生成物      … ★ここ（この検査）
    判定・生成物 → 実装          … 各案件の照合テストが見る

の真ん中だけが無検査だった。

設定はリポジトリ側の staleness.json に「上流・下流の対」を書く:

    {
      "pairs": [
        {"up": "414/figma/components.json", "down": "414/components/components.json"},
        {"up": "414/figma/variables.json",  "down": "414/tokens/tokens.json"},
        {"up": "414/figma/styles.json",     "down": "414/FLUTTER_GAPS.md"}
      ]
    }

比較は次の優先順位:
  1. 両方の JSON に $meta.updatedAt / $meta.syncedAt があれば、その日付
  2. 無ければ git の最終コミット日時（作業ツリーの mtime は使わない——
     クローンやブランチ切り替えで動くため。generation-rules-flutter.md の
     「古さは更新時刻で見ない」と同じ理由。git 履歴はその点で安定）
  3. git 管理外なら mtime（最後の手段。その旨を表示する）

使い方:
    python3 tools/staleness_check.py --config <staleness.json>
    python3 tools/staleness_check.py --config <staleness.json> --max-lag-days 3

下流が上流より古ければ exit 1。対の一方が無ければ exit 2（設定の誤り）。
"""

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）
from _gitenv import other_repo

DATE_KEYS = ("updatedAt", "syncedAt", "verifiedAt", "extractedAt", "fetchedAt")


def json_meta_date(path):
    """JSON の $meta から日付を読む。無ければ None。"""
    if path.suffix != ".json":
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    meta = doc.get("$meta", {}) if isinstance(doc, dict) else {}
    for key in DATE_KEYS:
        v = meta.get(key)
        if isinstance(v, str) and len(v) >= 10:
            try:
                return datetime.fromisoformat(v[:10]).replace(tzinfo=timezone.utc), f"$meta.{key}"
            except ValueError:
                continue
    return None


def git_date(path):
    """git の最終コミット日時。管理外なら None。"""
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cI", "--", path.name],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=path.parent, check=True,
            env=other_repo(),           # `GIT_DIR` があると、ファイルの場所をリポジトリの根と読み違える
        ).stdout.strip()
    except (subprocess.CalledProcessError, OSError):
        return None
    if not out:
        return None
    try:
        return datetime.fromisoformat(out), "git"
    except ValueError:
        return None


def date_of(path):
    """比較に使う日付と、その出どころを返す。"""
    for getter in (json_meta_date, git_date):
        got = getter(path)
        if got:
            return got
    return (datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc),
            "mtime（git 管理外。クローンで動くため参考値）")


def main(argv=None):
    ap = argparse.ArgumentParser(description="下流が上流より古くないかを見る")
    ap.add_argument("--config", type=Path,
                    help="pairs を書いた staleness.json")
    ap.add_argument("--max-lag-days", type=int, default=0,
                    help="許容する遅れ（日）。既定 0 = 上流より1日でも古ければ失敗")
    ap.add_argument("--generators", type=Path, metavar="generators.json",
                    help="生成器の台帳から対（figma/<in> → <out>）を導く。手で pairs を書かない")
    ap.add_argument("--figma", type=Path, help="書き出しの置き場（既定 design/figma。台帳の root 基準）")
    ap.add_argument("--only", nargs="+", metavar="接頭辞",
                    help="この接頭辞で始まる対だけを見る（#113）。"
                         "台帳が全デザインシステム共通のとき、**他の案件の鮮度で"
                         "自分の push が止まる**のを避ける")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.config and not args.generators:
        print("--config か --generators が要ります（--self-test を除く）", file=sys.stderr)
        return 2

    conf, pairs, base = {}, [], None
    if args.config:
        try:
            conf = json.loads(args.config.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"設定が読めません: {args.config}: {e}", file=sys.stderr)
            return 2
        base = args.config.resolve().parent
        pairs = list(conf.get("pairs", []))
        if args.only:
            # **他の案件の鮮度で自分の push を止めない**（#113・2026-09-11）。
            #
            # 台帳（`design-systems/staleness.json`）は全デザインシステム共通で、
            # 対を絞る口がありませんでした。その結果 PlantTalk の `verify.sh` が
            # 毎回 414（FlashEnglish のデザインシステム）のミラーを読みに行き、
            # **414 が1日古いだけで PlantTalk の push が止まりました。**
            # PlantTalk 側では直しようがありません。
            #
            # 回避として段ごと外す案件が出ましたが、**それでは鮮度差そのものを
            # 誰も見なくなります。** だから「見ない」ではなく「自分の分だけ見る」。
            keep, dropped = [], []
            for pr in pairs:
                up = str(pr.get("up", ""))
                if any(up.startswith(x) for x in args.only):
                    keep.append(pr)
                else:
                    dropped.append(up)
            if not keep:
                print(f"`--only {' '.join(args.only)}` に当たる対が1つもありません"
                      f"（台帳の対 {len(pairs)} 件）。\n"
                      f"  **0 件は「鮮度差なし」ではなく「見ていない」です。**\n"
                      f"  接頭辞が台帳の `up` の書き方と合っているか確かめてください",
                      file=sys.stderr)
                return 2
            pairs = keep
            if dropped:
                print(f"`--only` で {len(dropped)} 件の対を外しました"
                      f"（他の案件の分）。見るのは {len(pairs)} 件です。")

    # **対を手で書かない。台帳から導く**（#73）。aub の staleness.json は3組で、
    # 書き出し35件のうち pairs に現れるのは2件だった。残り33件の鮮度差は誰も見ていなかった。
    # 生成器の台帳（generators.json）は「何を読んで（in）何を書くか（out）」を持つので、
    # 上流＝figma/<in>・下流＝<out> の対をそこから全部作る
    unread = []
    if args.generators:
        try:
            man = json.loads(args.generators.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            print(f"台帳が読めません: {args.generators}: {e}", file=sys.stderr)
            return 2
        root = args.generators.resolve().parents[2]
        base = base or root
        figma = (args.figma or Path("design/figma"))
        figma_abs = figma if figma.is_absolute() else root / figma
        gens = man.get("generators", man) if isinstance(man, dict) else man
        read_names = set()
        for g in gens if isinstance(gens, list) else []:
            ins = g.get("in") or g.get("reads") or []
            ins = [ins] if isinstance(ins, str) else ins
            # aub の台帳は "in": "components.json + wrap.json" のように + / , で束ねる
            ins = [x.strip() for s in ins for x in re.split(r"\s*[+,]\s*", str(s)) if x.strip()]
            out = g.get("out")
            for i in ins:
                read_names.add(Path(i).name)
                if not out:
                    continue
                # 書き出し（figma/ の下）か、案件の別の場所（assets/… など root 基準）か
                up = figma_abs / i if (figma_abs / i).exists() or "/" not in i else root / i
                pairs.append({"up": str(up.resolve()), "down": str((root / out).resolve()),
                              "$導出": g.get("file")})
        if figma_abs.exists():
            unread = sorted(f.name for f in figma_abs.glob("*.json")
                            if f.name not in read_names and not f.name.startswith("_"))
    if not pairs:
        print("見る対が1つもありません（pairs も台帳の in/out も無い）", file=sys.stderr)
        return 2

    stale, broken = [], []
    for pair in pairs:
        up = (base / pair["up"]).resolve()
        down = (base / pair["down"]).resolve()
        if not up.exists() or not down.exists():
            broken.append(f"  対の一方がありません: {pair['up']} → {pair['down']}")
            continue
        (u_date, u_src), (d_date, d_src) = date_of(up), date_of(down)
        lag = u_date - d_date
        mark = "OK" if lag <= timedelta(days=args.max_lag_days) else "NG"
        print(f"{mark}: {pair['down']}"
              f"（下流 {d_date.date()} / 上流 {pair['up']} {u_date.date()}"
              f"・遅れ {max(lag.days, 0)} 日・出どころ {d_src} / {u_src}）")
        if mark == "NG":
            stale.append(pair["down"])

    if unread:
        print(f"\n注意: どの生成器も読んでいない書き出し {len(unread)} 件（鮮度差の対に入らない）: "
              + " / ".join(unread[:12]) + ("…" if len(unread) > 12 else ""))
    if broken:
        print("\n設定の誤り:", file=sys.stderr)
        print("\n".join(broken), file=sys.stderr)
        return 2
    if stale:
        print(f"\n{len(stale)} 件の下流が上流より古くなっています。"
              "取り直すか、意図した保留なら $meta に日付と理由を書いてください。",
              file=sys.stderr)
        return 1
    print(f"\n{len(pairs)} 対すべて鮮度に問題ありません。")
    return 0


def self_test():
    """落ちるケースを持つ（この道具だけ self-test が無く、2026-08-29 に足した）。"""
    import tempfile
    ok = True
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)

        def w(name, date):
            (base / name).write_text(
                json.dumps({"$meta": {"syncedAt": date}}), encoding="utf-8")

        def cfg(pairs, **kw):
            d = {"pairs": pairs}
            (base / "c.json").write_text(json.dumps(d), encoding="utf-8")
            a = ["--config", str(base / "c.json")]
            for k, v in kw.items():
                a += [f"--{k.replace('_', '-')}", str(v)]
            return a

        # 下流が新しい → 通る
        w("up.json", "2026-08-01"); w("down.json", "2026-08-05")
        if main(cfg([{"up": "up.json", "down": "down.json"}])) != 0:
            print("self-test NG: 下流が新しいのに落ちた"); ok = False

        # 下流が古い → 落ちる（本体）
        w("down.json", "2026-07-20")
        if main(cfg([{"up": "up.json", "down": "down.json"}])) != 1:
            print("self-test NG: 下流が古いのに落ちなかった"); ok = False

        # 猶予の範囲内なら通る
        if main(cfg([{"up": "up.json", "down": "down.json"}], max_lag_days=30)) != 0:
            print("self-test NG: 猶予の範囲内なのに落ちた"); ok = False

        # 対の一方が無い → 落ちる（黙って skip しない）
        if main(cfg([{"up": "up.json", "down": "missing.json"}])) == 0:
            print("self-test NG: 対の一方が無いのに通した"); ok = False

        # pairs が空 → 落ちる（空振りを通さない）
        if main(cfg([])) != 2:
            print("self-test NG: pairs が空なのに落ちなかった"); ok = False

        # ─── #113: 自分の対だけを見る ───────────────────────────────────
        # 台帳が全デザインシステム共通で対を絞る口が無く、PlantTalk の verify.sh が
        # 毎回 414 のミラーを読みに行って、**414 が1日古いだけで PlantTalk の
        # push が止まった**（PlantTalk 側では直しようがない）
        import os as _os
        _os.makedirs(base / "mine", exist_ok=True)
        _os.makedirs(base / "other", exist_ok=True)
        w("mine/up.json", "2026-08-01"); w("mine/down.json", "2026-08-05")
        w("other/up.json", "2026-08-01"); w("other/down.json", "2026-07-01")  # 古い
        BOTH = [{"up": "mine/up.json", "down": "mine/down.json"},
                {"up": "other/up.json", "down": "other/down.json"}]
        if main(cfg(BOTH)) != 1:
            print("self-test NG: 他の案件の対が古いのに落ちなかった"); ok = False
        rc = main(cfg(BOTH) + ["--only", "mine/"])
        if rc != 0:
            print(f"self-test NG: **--only で自分の対だけを見られない**（{rc}）"); ok = False
        rc = main(cfg(BOTH) + ["--only", "other/"])
        if rc != 1:
            print(f"self-test NG: --only で指した側の古さを見逃した（{rc}）"); ok = False
        # **当たらない接頭辞は 2**（0 件を「鮮度差なし」と読ませない）。
        # 終了コードだけ見ると、`pairs` が空のときの既存の検査が同じ 2 を返すので
        # **この分岐が測られません**。文言まで見て、接頭辞の話だと分かることを確かめる
        import contextlib as _c, io as _io
        _b = _io.StringIO()
        with _c.redirect_stdout(_b), _c.redirect_stderr(_b):
            rc = main(cfg(BOTH) + ["--only", "nowhere/"])
        if rc != 2:
            print(f"self-test NG: 当たらない接頭辞で {rc} を返した（2 であるべき）"); ok = False
        if "接頭辞" not in _b.getvalue():
            print("self-test NG: **接頭辞が当たらなかったことを言っていない**"
                  f"（`pairs` が空のときと同じ文言）: {_b.getvalue()[:120]}"); ok = False

    # 台帳から対を導く（#73）。+ で束ねた in も割れる
    import tempfile as _tf, io as _io, contextlib as _ctx
    with _tf.TemporaryDirectory() as td2:
        root = Path(td2); (root / "design" / "gen").mkdir(parents=True); (root / "design" / "figma").mkdir()
        (root / "lib").mkdir()
        for n in ("a.json", "b.json", "c.json"):
            (root / "design" / "figma" / n).write_text('{"$meta":{"updatedAt":"2026-09-01"}}', encoding="utf-8")
        (root / "lib" / "x.g.dart").write_text("// gen", encoding="utf-8")
        (root / "design" / "gen" / "generators.json").write_text(json.dumps({"generators": [
            {"file": "gen_x.py", "in": "a.json + b.json", "out": "lib/x.g.dart"}]}), encoding="utf-8")
        buf = _io.StringIO()
        with _ctx.redirect_stdout(buf), _ctx.redirect_stderr(buf):
            rc = main(["--generators", str(root / "design" / "gen" / "generators.json"),
                       "--figma", str(root / "design" / "figma"), "--max-lag-days", "9999"])
        out2 = buf.getvalue()
        if out2.count("x.g.dart") < 2:
            print(f"self-test NG: + で束ねた in が2つの対に割れていない\n   {out2[:300]}"); ok = False
        if "c.json" not in out2 or "読んでいない書き出し" not in out2:
            print("self-test NG: どの生成器も読まない書き出しを名指ししていない"); ok = False

    print("self-test:", "OK" if ok else "NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
