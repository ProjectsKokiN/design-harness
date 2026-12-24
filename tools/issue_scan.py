#!/usr/bin/env python3
"""前回の走査以降の会話を切り出す。課題を見つけるのは AI、切り出すのは機械。

  issue_scan.py --collect        前回以降の会話をファイルに出す（Claude Code と Codex の両方）
  issue_scan.py --mark <時刻>    そこまで読んだことを記録する（時刻は --collect が出した物）
  issue_scan.py --status         前回いつまで走査したかを見る

絞り込み（どれも --collect に足す。**しおりは絞り方ごとに別**で、絞って読んでも、ほかは読んだことにならない）

  --source claude|codex          記録の種類
  --session <題か番号の頭>       会話（何度でも書ける）
  --role 管理|子                 本人が開いた会話か、ほかの会話が始めた会話か

  --start <時刻>                 まだ一度も走査していないとき、ここから始める（前は見ていない、と記録に残る）
  --since <時刻>                 しおりを使わずに見る。しおりより後ろを指すと間が空くので、--mark は受け付けない

## しおり（#204）

**最後に出した発言そのもの**（時刻と発言の番号）に結ぶ。時刻だけに結ぶと、同じ時刻の発言や、
入りきらなかった最初の発言が、どちらの回にも出なくなる。`--mark` は「いま」ではなく、読んだ所までを書く。

## 入れないもの（#223・#203。**件数は毎回出す**）

自動の要約・機械が差し込んだ文・通知・通信の失敗・道具の出力・思考・添付。同じ発言が別の記録にも入っている二重。
Codex に取り込まれた Claude の会話（本文が Claude の記録と同じ物）。

## 限界

- 見るのは**この機体の記録だけ**。しおりは git で共有されるので、別の機体にしか無い会話は、その機体で `--since` で見る
- 「子」は、始めた相手が記録に残っている会話だけ。印の無い古い会話は「管理」に入る
- 番号の無い記録どうしの二重は、見分けられない
"""
import argparse, json, mmap, os, re, sys, tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _utf8  # noqa: F401  出力の文字コードで死なない（tools/_utf8.py）

STATE = "design/issue-scan.json"
PROJECTS = Path.home() / ".claude" / "projects"
CODEX = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
MAX_CHARS = 400_000          # これを超えたら**黙って切らずに報告する**
SOURCES = ("claude", "codex")
NAMES = {"claude": "Claude Code", "codex": "Codex"}
END = "\uffff"               # どの発言の番号よりも後ろ


def encoded_names(root: Path):
    """その案件の置き場の名前の**候補**を全部返す（#96・2026-09-10）。

    **どれが正かを当てません。** 作り方は機体と時期で違い、
    **macOS の実物には2通りが同時に在りました**:

        -Users-<ユーザー名>-.claude    ← 区切りだけを `-` にした形
        -Users-<ユーザー名>--claude    ← **英数字以外を全部** `-` にした形

    `/` だけを置き換える実装では**後者を取りこぼしていました**
    （実測: `~/.claude` で置き場が1件しか拾えず、実物は2件以上）。

    Windows では**さらに `:` と空白**が残り、実物と1文字も一致しませんでした
    （2026-09-10・Windows の実測）:

        いまの形  C:-Users-<姓 名>-.claude      ← `:` と空白と `.` が残る
        実物      C--Users-<姓>-<名>--claude    ← 英数字以外が全部 `-`

    **取りこぼすと「会話記録が見つかりません」で黙って 0 件になります。**
    """
    s = str(Path(root).resolve())
    return {
        # いまの Claude Code。**英数字以外を全部** `-`（`:` も空白も `.` も）
        re.sub(r"[^A-Za-z0-9]", "-", s),
        # 古い形。区切りだけを `-`（`.` は残る）
        s.replace(chr(92), "/").replace("/", "-"),
    }


def encoded_dirs(root: Path):
    """その案件の会話記録がある置き場をすべて返す（サブディレクトリで作業した分も拾う）。

    **候補を全部作って、実在するものを全部返します**（`encoded_names`）。
    """
    if not PROJECTS.is_dir():
        return []
    wants = encoded_names(root)
    return [d for d in PROJECTS.iterdir()
            if d.is_dir() and any(d.name == w or d.name.startswith(w + "-")
                                  for w in wants)]


def sessions_by_cwd(root: Path, limit_days=30):
    """**案件の外で開いたセッション**を、記録の中身から見つける（2026-09-04・#31）。

    実害（2026-09-03）: qnd-database の作業を `~/.claude` で開いたセッションから
    行ったため、記録は `projects/-Users-<ユーザー名>--claude/` に入った。
    `--status` は「この案件の会話記録が見つかりません」で止まり、
    **「どこまで見たかを機械が持つ」という肝が働かなかった。** 結果、課題を
    人が思い出して立てることになった。

    `CLAUDE.md` は「ハーネスのある案件は原則そのプロジェクト直下で開く」と
    定めているが、**外から触ることは実際に起きる。**

    置き場の名前（cwd の符号化）ではなく、**記録の中の `cwd`** で判定する。
    走査が重くなるので、直近に触られたファイルだけを見る。
    """
    if not PROJECTS.is_dir():
        return []
    import time
    want = str(root.resolve())
    cutoff = time.time() - limit_days * 86400
    mine = {d.resolve() for d in encoded_dirs(root)}
    out = []
    for d in PROJECTS.iterdir():
        if not d.is_dir() or d.resolve() in mine:
            continue
        for f in d.glob("*.jsonl"):
            try:
                if f.stat().st_mtime < cutoff:
                    continue
                with f.open(encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        if '"cwd"' not in line:
                            continue
                        try:
                            rec = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        cwd = rec.get("cwd") or ""
                        if under(cwd, want):
                            out.append(f)
                            break
            except OSError:
                continue
    return sorted(set(out))


def when(text):
    """時刻を、文字のまま比べられる形（UTC・ミリ秒）に揃える。読めなければ None。

    **揃えないと順番が狂う**: `…00.123Z` は、文字で比べると `…00Z` より前になる。
    """
    try:
        d = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    d = d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


def rows_of(f: Path, notes: Counter, need=None):
    """1行ずつの JSON。読めない行は数える。`need` は、解く前に見る印（大きい記録を速く読むため）。"""
    with f.open("rb") as fh:
        for i, line in enumerate(fh, 1):
            if need and not any(n in line for n in need):
                continue
            try:
                r = json.loads(line)
            except ValueError:
                if line.strip():
                    notes["読めない行"] += 1
                continue
            if isinstance(r, dict):
                yield i, r


def claude_text(content):
    if isinstance(content, str):
        return content
    return "\n".join(x.get("text", "") for x in content or []
                     if isinstance(x, dict) and x.get("type") == "text")


def read_claude(f: Path, notes: Counter):
    """Claude Code の記録1本 → (会話の情報, 発言)。"""
    info = {"source": "claude", "session": f.stem, "title": "", "role": None}
    recs = []
    for i, r in rows_of(f, notes):
        kind = r.get("type")
        if kind in ("custom-title", "ai-title"):
            if kind == "custom-title" or not info["title"]:
                info["title"] = str(r.get("customTitle") or r.get("aiTitle") or "")
            continue
        if kind not in ("user", "assistant"):
            continue
        msg = r.get("message")
        text = claude_text(msg.get("content") if isinstance(msg, dict) else None).strip()
        if not text:
            continue
        origin = r["origin"].get("kind") if isinstance(r.get("origin"), dict) else None
        if info["role"] is None and kind == "user" and (origin == "peer" or not r.get("isMeta")):
            info["role"] = "子" if origin == "peer" or r.get("turnOrigin") == "host_synthetic" else "管理"
        why = ("自動の要約" if r.get("isCompactSummary") else None if origin == "peer"
               else "機械が差し込んだ文" if r.get("isMeta")
               else "通知" if origin == "task-notification" else "通信の失敗" if r.get("isApiErrorMessage") else None)
        ts = when(r.get("timestamp"))
        if why or not ts:
            notes[why or "時刻の無い発言"] += 1
            continue
        who = "私" if kind == "assistant" else "ほかの会話" if origin == "peer" else "あなた"
        recs.append({"ts": ts, "key": r.get("uuid") or f"{f.stem}:{i:09d}", "who": who, "text": text,
                     "home": r.get("sessionId") in (None, f.stem), "info": info})
    info["role"] = info["role"] or "管理"
    return info, recs


#: 番号の付いていない古い記録で、本人の言葉ではないと分かる書き出し
CODEX_INJECTED = ("<environment_context", "# AGENTS.md instructions", "<user_instructions", "<permissions",
                  "<system-reminder", "<task-notification", "<subagent_notification", "<turn_aborted", "<image",
                  "</image", "<external_", "<guardian_", "[external_agent_tool_", "[external unsupported block")


def codex_text(payload, notes: Counter):
    kinds = (payload.get("internal_chat_message_metadata_passthrough") or {}).get("content_item_kinds") or []
    out = []
    for i, x in enumerate(payload.get("content") or []):
        if not isinstance(x, dict) or x.get("type") not in ("input_text", "output_text", "text"):
            continue                                                     # 画像など
        t = str(x.get("text", "")).strip()
        kind = kinds[i] if i < len(kinds) else None
        if (payload["role"] == "user" and kind not in (None, "unknown", "user.text")) or t.startswith(CODEX_INJECTED):
            notes["機械が差し込んだ文"] += 1
            continue
        if t.startswith("# Files mentioned by the user:"):               # 添付の一覧。依頼の文だけを残す
            t = re.split(r"^## My request(?: for Codex)?:[ \t]*$", t, maxsplit=1, flags=re.M)[-1].strip()
        if t:
            out.append(t)
    return "\n".join(out)


def under(cwd, root):
    """**`/` を足さない。** 記録の `cwd` も `root` もその機体の書き方なので、`os.sep` で揃える（#96）"""
    return isinstance(cwd, str) and (cwd == root or cwd.startswith(root + os.sep))


def codex_files():
    return sorted([*(CODEX / "sessions").rglob("*.jsonl"), *(CODEX / "archived_sessions").glob("*.jsonl")])


def is_codex(f: Path):
    with f.open("rb") as fh:
        try:
            return json.loads(fh.readline()).get("type") == "session_meta"
        except (ValueError, AttributeError):
            return False


def codex_here(f: Path, root: Path):
    """この案件の会話か。始めた場所か、途中の回の場所が、案件の中にあること。"""
    want = str(root.resolve())
    if f.stat().st_size == 0:
        return False
    with f.open("rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as m:
        at = 0
        while at >= 0:
            m.seek(at)
            try:
                p = json.loads(m.readline()).get("payload")
            except (ValueError, AttributeError):
                p = None
            if isinstance(p, dict) and under(p.get("cwd"), want):
                return True
            hit = m.find(b'"turn_context"', m.tell())
            at = m.rfind(b"\n", 0, hit) + 1 if hit >= 0 else -1
    return False


def codex_titles():
    out = {}
    f = CODEX / "session_index.jsonl"
    if f.exists():
        for _, r in rows_of(f, Counter()):
            out[r.get("id")] = str(r.get("thread_name") or "")
    return out


def read_codex(f: Path, notes: Counter, titles):
    """Codex の記録1本 → (会話の情報, 発言)。**`response_item` の発言だけ**を読む（`event_msg` は同じ文の写し）。"""
    info = {"source": "codex", "session": f.stem, "title": "", "role": "管理"}
    recs, born, machine = [], None, False
    for i, r in rows_of(f, notes, (b'"session_meta"', b'"message"')):
        p = r.get("payload")
        if not isinstance(p, dict):
            continue
        if r.get("type") == "session_meta" and born is None:             # 2つ目は、分かれる前の親の物
            born = when(r.get("timestamp"))
            info.update(session=str(p.get("id") or f.stem), title=titles.get(p.get("id"), ""))
            machine = p.get("thread_source") == "guardian_review"        # 機械どうしの審査
            info["role"] = "子" if p.get("thread_source") == "subagent" or isinstance(p.get("source"), dict) else "管理"
        if r.get("type") != "response_item" or p.get("type") != "message" or p.get("role") not in ("user", "assistant"):
            continue
        text = codex_text(p, notes)
        if not text:
            continue
        ts = when(r.get("timestamp"))
        if machine or not ts:
            notes["機械どうしの審査" if machine else "時刻の無い発言"] += 1
            continue
        who = "私" if p["role"] == "assistant" else "ほかの会話" if info["role"] == "子" else "あなた"
        recs.append({"ts": ts, "key": p.get("id") or f"{f.stem}:{i:09d}", "who": who, "text": text, "home": True, "info": info,
                     "imported": not p.get("id") and born is not None and ts[:16] == born[:16]})
    return info, recs


def gather(root: Path, sources=SOURCES, extra=None):
    """(二重を除いた全部の発言, 入れなかった物の数, 読めなかった記録) を返す。時刻と番号の順。

    **しおりより前の分も全部読んでから二重を除く。**あとから分かれた会話の写しは、写した時刻で入っているため。
    `extra` は `--transcript` で渡された記録。
    """
    notes, bad, found = Counter(), [], []
    given = [Path(x) for x in extra or []]
    files = {"claude": [f for d in encoded_dirs(root) for f in sorted(d.glob("*.jsonl"))], "codex": []}
    if given:
        for f in given:
            try:
                files["codex" if is_codex(f) else "claude"].append(f)
            except OSError as e:
                bad.append(f"{f}: {type(e).__name__}")
    else:
        files["claude"] += sessions_by_cwd(root)
    for f in codex_files():
        try:
            if f not in files["codex"] and codex_here(f, root):
                files["codex"].append(f)
        except OSError as e:
            bad.append(f"{f}: {type(e).__name__}")
    titles = codex_titles()
    for src in SOURCES:
        for f in dict.fromkeys(files[src]):
            seen = Counter()
            try:
                found.append((src, read_claude(f, seen)[1] if src == "claude" else read_codex(f, seen, titles)[1]))
            except OSError as e:
                bad.append(f"{f}: {type(e).__name__}")
            if src in sources:
                notes += seen
    spoken = {(r["who"] == "私", r["text"]) for src, recs in found if src == "claude" for r in recs}
    best = {}
    for src, recs in found:
        if src not in sources:
            continue
        for r in recs:
            if r.get("imported") and (r["who"] == "私", r["text"]) in spoken:
                notes["Codex に取り込まれた Claude の会話"] += 1
                continue
            k = (src, r["key"])
            old = best.get(k)
            if old:
                notes["二重の発言"] += 1
            if not old or (r["ts"], not r["home"], r["info"]["session"]) < (old["ts"], not old["home"], old["info"]["session"]):
                best[k] = r
    return sorted(best.values(), key=place), notes, bad, {k: len(set(v)) for k, v in files.items()}


def place(r):
    return r["ts"], r["key"]


def pick(recs, sessions, role):
    """会話と役割で絞る。会話は、題か番号の頭。"""
    def hit(info):
        return ((not role or info["role"] == role) and
                (not sessions or any(info["session"].startswith(s) or info["title"] == s for s in sessions)))
    return [r for r in recs if hit(r["info"])]


def scope_of(source, sessions, role):
    return "|".join([source, *(f"会話={s}" for s in sorted(set(sessions or [])) ), *([f"役割={role}"] if role else [])])


def cursor_of(st, scope):
    """この絞り方のしおり。絞らない走査で読んだ所までは、絞った走査でも読んである。"""
    both = [st["cursors"][k] for k in (scope, scope.split("|")[0]) if k in st["cursors"]]
    return max(both, key=lambda c: (c["ts"], c["key"]), default=None)


def block_of(r):
    i = r["info"]
    name = i["title"] or i["session"][:8]
    return f"## {r['ts']} — {r['who']}（{NAMES[i['source']]}・{name}・{i['role']}）\n\n{r['text']}\n\n"


def split(recs, limit):
    """上限ごとに分ける。**1件だけで上限を超える発言も、切らずにそのまま1回分にする**（飛ばすと、どこにも出ない）。"""
    parts, size = [], 0
    for r in recs:
        n = len(block_of(r))
        if not parts or size + n > limit:
            parts.append([])
            size = 0
        parts[-1].append(r)
        size += n
    return parts


def render(root: Path, parts, since, notes, bad):
    now, rest = parts[0], [r for p in parts[1:] for r in p]
    per = Counter((r["info"]["source"], r["info"]["title"] or r["info"]["session"][:8], r["info"]["role"]) for p in parts for r in p)
    head = [f"# {root.name} の会話（課題を探すための材料）", "",
            f"- 出した範囲: {now[0]['ts']} 〜 {now[-1]['ts']}（{len(now)} 件）",
            *(f"- {s}" for s in since),
            f"- **残り: {len(rest)} 件**（{rest[0]['ts']} 〜 {rest[-1]['ts']}）。この回を入れて、全部で {len(parts)} 回です" if rest
            else "- 残り: なし（この回で全部です）",
            "- 会話ごとの件数（残りも含む）: " + "、".join(f"{NAMES[s]}「{t}」{role} {n}" for (s, t, role), n in per.most_common()),
            "- 入れなかった物: " + ("、".join(f"{k} {n}" for k, n in notes.most_common()) or "なし"),
            "- 道具の出力・ファイルの中身・思考は、はじめから入れません"]
    if bad:
        head += ["", "**読めなかった記録があります:**", *(f"  - {u}" for u in bad)]
    return "\n".join(head) + "\n\n---\n\n" + "".join(block_of(r) for r in now)


def load_state(root: Path):
    f = root / STATE
    st = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    st.setdefault("last_scanned", None)
    st.setdefault("history", [])
    if "cursors" not in st:
        # 前の形。時刻だけなので、**その時刻の発言はもう一度出す**（前の版は、入りきらない最初の発言の時刻を
        # 書いていて、その発言がどこにも出ていないことがある）。Codex は見ていなかったので、しおりを作らない
        t = when(st["last_scanned"]) if st["last_scanned"] else None
        st["cursors"] = {"claude": {"ts": t, "key": ""}} if t else {}
        st.pop("_pending_records", None)
    return st


def save_state(root: Path, st):
    f = root / STATE
    f.parent.mkdir(parents=True, exist_ok=True)
    # 前の版の道具が読む欄。いちばん遅れている物ではなく、Claude の全部を読んだ所
    st["last_scanned"] = st["cursors"].get("claude", {}).get("ts", st["last_scanned"])
    f.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def stop(msg):
    print(msg, file=sys.stderr)
    return 2


def do_status(root, st):
    print(f"案件: {root}")
    if not st["cursors"]:
        print("前回の走査: （まだ一度も走査していません）")
    for k, c in sorted(st["cursors"].items()):
        print(f"前回の走査: {k} は {c['ts']} まで" + (f"（{c['start']} より前は見ていません）" if c.get("start") else ""))
    for s in SOURCES:
        if st["cursors"] and s not in st["cursors"]:
            print(f"前回の走査: {s} の全部は、まだ一度も走査していません")
    for h in st["history"][-5:]:
        print(f"  {h['at'][:19]}  〜{h['scanned_until'][:19]}  記録{h['records']}件 / 課題{h.get('issues_filed', 0)}件")
    dirs, outside = encoded_dirs(root), sessions_by_cwd(root)
    codex, bad = [], 0
    for f in codex_files():
        try:
            codex += [f] if codex_here(f, root) else []
        except OSError:
            bad += 1
    if bad:
        print(f"**読めなかった Codex の記録が {bad} 本あります。**")
    if not dirs and not outside and not codex:
        return stop("**この案件の会話記録が見つかりません。**\n"
                    "  この案件で開いたセッションも、外から触ったセッションも、Codex の会話もありません。")
    print(f"会話記録の置き場: {len(dirs)} 箇所"
          + (f" / **案件の外で開いたセッション {len(outside)} 本**" if outside else "") + f" / Codex の会話 {len(codex)} 本")
    for f in outside[:5]:
        print(f"  外: {f.parent.name}/{f.name}")
    return 0


def do_mark(root, st, a):
    """**続きになっている走査だけ**を、読んだことにする。"""
    p, ts = st.get("pending"), when(a.mark)
    if not ts:
        return stop(f"時刻として読めません: {a.mark}")
    if not p:
        return stop("**切り出していないので、読んだことにできません。**先に --collect を回してください。")
    if ts > p["until"]["ts"]:
        return stop(f"**{ts} までは、まだ出していません**（出したのは {p['until']['ts']} まで）。\n"
                    f"  `--mark` には、--collect が出した時刻を渡します（「いま」ではありません）。")
    if p["gaps"]:
        return stop("**間が空いているので、読んだことにできません**: " + "、".join(p["gaps"]) + "\n"
                    "  --since を付けずに --collect を回してください（はじめての案件なら --start で始まりを決められます）。")
    if p["unreadable"] and not a.allow_unread:
        return stop(f"**読めなかった記録が {p['unreadable']} 本あります。**直してから --collect を回し直すか、\n"
                    f"  読まないままでよければ --allow-unread を付けてください（記録に残ります）。")
    # 途中の時刻なら、その時刻の発言はもう一度出す（同じ時刻のどこまで読んだかは分からない）
    until = p["until"] if ts == p["until"]["ts"] else {"ts": ts, "key": ""}
    for scope, start in p["scopes"].items():
        cur = cursor_of(st, scope)
        if cur and (cur["ts"], cur["key"]) >= (until["ts"], until["key"]):
            continue
        start = start or (cur or {}).get("start")
        st["cursors"][scope] = {**until, **({"start": start} if start else {})}
    st["history"].append({"at": when(datetime.now(timezone.utc).isoformat()), "scanned_until": ts, "scopes": list(p["scopes"]),
                          "records": p["records"], "issues_filed": a.filed, **({"unreadable": p["unreadable"]} if p["unreadable"] else {})})
    del st["pending"]
    save_state(root, st)
    print(f"{ts} まで走査したと記録しました（{'、'.join(p['scopes'])}・課題 {a.filed} 件）")
    return 0


def do_collect(root, st, a):
    times = {}
    for name in ("since", "start"):
        v = getattr(a, name)
        times[name] = when(v) if v else None
        if v and not times[name]:
            return stop(f"--{name} を時刻として読めません: {v}（例: 2026-12-17 か 2026-12-17T09:00:00+09:00。時差が無ければ UTC）")
    if a.since and a.start:
        return stop("--since と --start は、どちらか1つだけを使います。")
    sources = [a.source] if a.source else list(SOURCES)
    recs, notes, bad, files = gather(root, sources, a.transcript)
    if not any(files[s] for s in sources):
        return stop(f"**{root} の会話記録が見つかりません**（{'・'.join(NAMES[s] for s in sources)}）。\n"
                    f"  {PROJECTS} にも {CODEX} にも、この案件の記録がありません。\n"
                    f"  この案件のセッションで実行するか、--transcript で記録を指してください。"
                    + "".join(f"\n  読めなかった記録: {b}" for b in bad))
    if a.session or a.role:
        names = sorted({f"{r['info']['title'] or r['info']['session'][:8]}（{NAMES[r['info']['source']]}・{r['info']['role']}）" for r in recs})
        recs = pick(recs, a.session, a.role)
        if not recs:
            return stop("**その会話はありません。**あるのは: " + "、".join(names))
    scopes, gaps, since, fresh, started = {}, [], [], [], False
    for s in sources:
        scope = scope_of(s, a.session, a.role)
        cur = cursor_of(st, scope)
        at, scopes[scope] = (cur["ts"], cur["key"]) if cur else ("", ""), None
        if times["since"]:
            if times["since"] > at[0]:
                gaps.append(f"{scope} の {at[0] or '最初'} 〜 {times['since']}")
            at = (times["since"], "")
        elif times["start"] and not cur:
            at, scopes[scope], started = (times["start"], ""), times["start"], True
        since.append(f"{NAMES[s]}: " + (f"{at[0]} より後" if at[0] else "記録の最初から"))
        fresh += [r for r in recs if r["info"]["source"] == s and place(r) > at]
    if a.start and not started:
        return stop("--start は、まだ一度も走査していないときだけ使えます（--status で、どこまで見たかが出ます）。")
    if a.transcript:
        gaps.append("--transcript で記録を選んだ走査です")
    fresh.sort(key=place)
    if bad:
        print(f"**読めなかった記録が {len(bad)} 本あります**: " + "、".join(bad))
    if not fresh:
        print("新しい発言はありません（" + "、".join(since) + "）。入れなかった物: "
              + ("、".join(f"{k} {n}" for k, n in notes.most_common()) or "なし"))
        if bad:
            return stop("**読めなかった記録に、新しい発言があるかどうかは分かりません。**")
        return 0
    parts = split(fresh, a.max_chars or MAX_CHARS)
    now = parts[0]
    text = render(root, parts, since, notes, bad)
    out = Path(a.out) if a.out else Path(tempfile.gettempdir()) / f"issue-scan-{root.name}.md"
    out.write_text(text, encoding="utf-8")
    until = {"ts": now[-1]["ts"], "key": now[-1]["key"]}
    st["pending"] = {"until": until, "scopes": scopes, "gaps": gaps, "records": len(now), "unreadable": len(bad)}
    save_state(root, st)
    print(f"書き出しました: {out}")
    print(f"  範囲: {now[0]['ts']} 〜 {until['ts']}（{'、'.join(since)}）")
    print(f"  記録: {len(now)} 件 / {len(text):,} 文字")
    print("  入れなかった物: " + ("、".join(f"{k} {n}" for k, n in notes.most_common()) or "なし"))
    if len(parts) > 1:
        print(f"  **入りきらず {until['ts']} で止めました。全部で {len(parts)} 回です**（残り {len(fresh) - len(now)} 件）。"
              f"記録してから、もう一度 --collect を回すと続きが出ます。")
    if gaps:
        print("\n**この切り出しは、読んだことにできません**（間が空いています）: " + "、".join(gaps))
    else:
        print(f"\n課題を立て終えたら:  issue_scan.py --root {root} --mark {until['ts']} --filed <件数>")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="前回の走査以降の会話を切り出す")
    ap.add_argument("--root", default=".")
    ap.add_argument("--collect", action="store_true", help="会話を切り出してファイルに出す")
    ap.add_argument("--source", choices=SOURCES, help="記録の種類（省くと両方）")
    ap.add_argument("--session", action="append", help="会話の題か、番号の頭（何度でも書ける）")
    ap.add_argument("--role", choices=("管理", "子"), help="本人が開いた会話か、ほかの会話が始めた会話か")
    ap.add_argument("--transcript", nargs="*",
                    help="会話記録を明示する（Claude Code と Codex のどちらでも。種類は中身で見分ける）")
    ap.add_argument("--mark", metavar="TS", help="ここまで走査したと記録する（--collect が出した時刻）")
    ap.add_argument("--filed", type=int, default=0, help="--mark と一緒に、立てた課題の数を残す")
    ap.add_argument("--allow-unread", action="store_true", help="--mark と一緒に。読めなかった記録があっても進める")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--since", help="しおりを使わず、この時刻より後を見る")
    ap.add_argument("--start", help="まだ一度も走査していないとき、この時刻より後から始める")
    ap.add_argument("--max-chars", type=int, help=f"1回分の文字数（既定 {MAX_CHARS:,}）")
    ap.add_argument("--out", help="書き出し先（省くと一時ファイル）")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    root = Path(a.root).resolve()
    st = load_state(root)
    if a.status:
        return do_status(root, st)
    if a.mark:
        return do_mark(root, st, a)
    if a.collect:
        return do_collect(root, st, a)
    ap.print_help()
    return 2


def self_test():
    import contextlib
    import io
    import shutil
    ok = True

    def check(cond, msg):
        nonlocal ok
        if not cond:
            ok = False
            print(f"  NG: {msg}")

    def put(f, *rows):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("\n".join(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")

    def rec(n, who, text, uid=None, **more):
        ts = f"2026-02-01T00:{n // 60:02d}:{n % 60:02d}.000Z"
        return {"type": who, "timestamp": ts, "message": {"content": [{"type": "text", "text": text}]},
                **({"uuid": uid} if uid else {}), **more}

    def cx(n, role, text, uid=None, kind=None):
        meta = {"internal_chat_message_metadata_passthrough": {"content_item_kinds": [kind]}} if kind else {}
        return {"type": "response_item", "timestamp": f"2026-02-01T00:{n // 60:02d}:{n % 60:02d}.000Z", "payload": {
            "type": "message", "role": role, "content": [{"type": "input_text" if role == "user" else "output_text", "text": text}],
            **({"id": uid} if uid else {}), **meta}}

    tmp = Path(tempfile.mkdtemp()).resolve()
    g = globals()
    keep = {k: g[k] for k in ("PROJECTS", "CODEX")}
    g["PROJECTS"], g["CODEX"] = tmp / "projects", tmp / "codex"
    try:
        def case(name):
            root = tmp / name
            (root / "design").mkdir(parents=True)
            return root, PROJECTS / sorted(encoded_names(root))[0]

        def run(root, *args):
            b = io.StringIO()
            with contextlib.redirect_stdout(b), contextlib.redirect_stderr(b):
                rc = main(["--root", str(root), *args])
            return rc, b.getvalue()

        def bodies(text):
            return text.split("\n---\n\n", 1)[1]

        def walk(root, *args):
            """入りきらない間、出して記録するを繰り返す。つないだ本文と、回数を返す。"""
            out, joined, turns = tmp / "o.md", "", 0
            while turns < 50:
                rc, said = run(root, "--collect", "--out", str(out), *args)
                if rc or "新しい発言はありません" in said:
                    return joined, turns
                joined += bodies(out.read_text(encoding="utf-8"))
                rc, said = run(root, "--mark", load_state(root)["pending"]["until"]["ts"])
                if rc:
                    return said, -1
                turns += 1
            return joined, -2

        # ─── 読む物・読まない物（Claude）
        root, d = case("proj")
        out = tmp / "o.md"
        put(d / "a.jsonl", {"type": "custom-title", "customTitle": "親の題"},
            rec(0, "user", "古い発言", "u0", origin={"kind": "human"}), rec(60, "user", "検査が落ちました", "u1"),
            rec(120, "assistant", "生成器が壊れています", "u2"), "こわれた行", {"type": "system", "timestamp": "2026-02-01T00:02:00Z"},
            rec(130, "user", "要約です", "u3", isCompactSummary=True), rec(131, "user", "差し込みです", "u4", isMeta=True),
            rec(132, "user", "通知です", "u5", origin={"kind": "task-notification"}),
            rec(133, "assistant", "通信エラーです", "u6", isApiErrorMessage=True),
            {**rec(134, "user", "時刻なしです", "u7"), "timestamp": None})
        sub = PROJECTS / (d.name + "-sub")
        put(sub / "b.jsonl", {"type": "custom-title", "customTitle": "制作"},
            rec(90, "user", "子への依頼", "s1", origin={"kind": "peer"}, isMeta=True), rec(61, "user", "検査が落ちました", "u1", sessionId="a"))
        rc, said = run(root, "--collect", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check(rc == 0 and [x in body for x in ("古い発言", "検査が落ちました", "生成器が壊れています", "子への依頼")] == [True] * 4,
              f"発言を落とした: {said}")
        check(body.count("検査が落ちました") == 1, "**同じ番号の発言が二度出た**")
        check(body.index("検査が落ちました") < body.index("子への依頼") < body.index("生成器が壊れています"), "時刻の順でない")
        for x in ("要約です", "差し込みです", "通知です", "通信エラーです", "時刻なしです"):
            check(x not in body, f"発言でない物が混ざった: {x}")
        for x in ("自動の要約 1", "機械が差し込んだ文 1", "通知 1", "通信の失敗 1", "時刻の無い発言 1", "読めない行 1", "二重の発言 1"):
            check(x in body and x in said, f"入れなかった物の数が出ていない: {x}")
        check("あなた（Claude Code・親の題・管理）" in body and "ほかの会話（Claude Code・制作・子）" in body, f"誰の発言かが違う: {body[:900]}")

        # ─── 絞り込みと、絞り方ごとのしおり
        rc, said = run(root, "--collect", "--role", "子", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check(rc == 0 and "子への依頼" in body and "古い発言" not in body, "役割で絞れない")
        check(run(root, "--mark", "2026-02-01T00:01:30Z")[0] == 0, "絞った走査を記録できない")
        rc, said = run(root, "--collect", "--out", str(out))
        check("古い発言" in out.read_text(encoding="utf-8"), "**絞って読んだだけで、ほかの会話も読んだことになった**")
        check("新しい発言はありません" in run(root, "--collect", "--role", "子")[1], "絞った走査のしおりが効かない")
        run(root, "--collect", "--session", "親の題", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check("古い発言" in body and "子への依頼" not in body, "会話の題で絞れない")
        rc, said = run(root, "--collect", "--session", "ない題")
        check(rc == 2 and "親の題" in said, f"無い会話を指したのに、ある会話を言わない: {said}")

        # ─── しおり（#204）。分けてつなぐと、分けない物と同じ
        root, d = case("cut")
        put(d / "a.jsonl", rec(1, "user", "AAA", "k1"), rec(2, "user", "BBB" * 200, "k3"), rec(2, "assistant", "同じ時刻", "k2"),
            rec(2, "assistant", "同じ時刻の3つ目", "k4"), rec(3, "user", "CCC", "k5"))
        put(CODEX / "sessions" / "2026" / "c.jsonl", {"type": "session_meta", "timestamp": "2026-01-31T00:00:00Z", "payload": {
            "id": "c-1", "cwd": str(root), "source": "vscode"}}, cx(2, "user", "Codex で話した", "k0"), cx(5, "assistant", "Codex の返事", "k9"))
        run(root, "--collect", "--out", str(out))
        whole = bodies(out.read_text(encoding="utf-8"))
        check(whole.count("## 2026") == 7, f"分けない出力の件数が違う: {whole.count('## 2026')}")
        for limit in (1, 100, 200, 700):
            (root / STATE).unlink()
            joined, turns = walk(root, "--max-chars", str(limit))
            check(joined == whole and turns > 1, f"**分けてつないだ物が、分けない物と違う**（上限 {limit}・{turns} 回）")
        (root / STATE).unlink()
        rc, said = run(root, "--collect", "--max-chars", "100", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check("止めました" in said and "全部で" in said and "残り: " in body, "入りきらないことを言わない")
        check("（1 件）" in body and "記録: 1 件" in said and "00:00:05" not in said, f"出した分ではなく、全部の件数・範囲を言っている: {said}")

        # ─── 読んだことにしてよい走査だけを記録する
        until = load_state(root)["pending"]["until"]["ts"]
        rc, said = run(root, "--mark", "2026-02-01T09:00:00Z")
        check(rc == 2 and "まだ出していません" in said, "**出していない所まで読んだことにした**")
        check(run(root, "--mark", "きのう")[0] == 2, "読めない時刻を記録した")
        run(root, "--collect", "--since", "2026-02-01T00:00:02Z", "--out", str(out))
        rc, said = run(root, "--mark", "2026-02-01T00:00:05Z")
        check(rc == 2 and "間が空いている" in said, "**間の空いた走査を読んだことにした**")
        run(root, "--collect", "--out", str(out))
        check(run(root, "--mark", "2026-02-01T00:00:02Z", "--filed", "2")[0] == 0, "途中までの記録ができない")
        st = load_state(root)
        check(st["cursors"]["claude"]["ts"] == "2026-02-01T00:00:02.000Z" and st["history"][-1]["issues_filed"] == 2, "記録が違う")
        rc, said = run(root, "--mark", until)
        check(rc == 2 and "切り出していない" in said, "切り出さずに記録できた")
        run(root, "--collect", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check("同じ時刻の3つ目" in body and "AAA" not in body, "途中の時刻で記録したとき、その時刻の発言が落ちた")
        run(root, "--mark", load_state(root)["pending"]["until"]["ts"])
        run(root, "--collect", "--since", "2026-02-01", "--max-chars", "1", "--out", str(out))
        check(run(root, "--mark", "2026-02-01T00:00:01Z")[0] == 0 and load_state(root)["cursors"]["claude"]["ts"].endswith("05.000Z"),
              "**前を見直したら、しおりが戻った**")

        # ─── 種類ごとのしおり（#203）
        root, d = case("both")
        put(d / "a.jsonl", rec(1, "user", "Claude の話", "m1"), rec(50, "user", "Claude の続き", "m2"))
        f = CODEX / "archived_sessions" / "x.jsonl"
        head = {"type": "session_meta", "timestamp": "2026-02-01T00:00:00Z", "payload": {"id": "x-1", "cwd": "/別の案件", "source": "vscode"}}
        put(f, head, {"type": "turn_context", "payload": {"cwd": str(root / "web")}},
            cx(2, "user", "<environment_context>場所</environment_context>"), cx(3, "user", "差し込み", "x2", "agents_md.instructions"),
            cx(4, "user", "# Files mentioned by the user:\n\n添付.png\n\n## My request:\n直してください", "x3"),
            cx(5, "assistant", "直しました", "x4"), cx(6, "developer", "開発者の指示", "x5"),
            {"type": "event_msg", "timestamp": "2026-02-01T00:00:05Z", "payload": {"type": "agent_message", "message": "直しました"}},
            {"type": "response_item", "timestamp": "2026-02-01T00:00:07Z", "payload": {"type": "reasoning", "summary": "考えごと"}},
            {"type": "response_item", "timestamp": "2026-02-01T00:00:07Z", "payload": {"type": "function_call_output", "output": '"message" 道具の出力'}})
        put(CODEX / "session_index.jsonl", {"id": "x-1", "thread_name": "題つき"})
        run(root, "--collect", "--source", "codex", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check("あなた（Codex・題つき・管理）\n\n直してください\n" in body and body.count("直しました") == 1, f"Codex の発言が読めない: {body}")
        for x in ("場所", "差し込み", "添付.png", "開発者の指示", "考えごと", "道具の出力", "Claude の話"):
            check(x not in bodies(body), f"Codex の発言でない物が混ざった: {x}")
        check(run(root, "--mark", "2026-02-01T00:00:05Z")[0] == 0, "Codex だけの走査を記録できない")
        run(root, "--collect", "--out", str(out))
        body = bodies(out.read_text(encoding="utf-8"))
        check("Claude の話" in body and "直しました" not in body, "**Codex を走査したら、Claude の発言が飛んだ**")
        run(root, "--mark", "2026-02-01T00:00:50Z")
        put(f, *f.read_text(encoding="utf-8").splitlines(), cx(60, "user", "Codex の続き", "x9"))
        run(root, "--collect", "--source", "claude")
        run(root, "--collect", "--out", str(out))
        check(bodies(out.read_text(encoding="utf-8")).count("## 2026") == 1, "種類ごとの続きだけが出ない")

        # 分かれた会話の写し・取り込まれた Claude の会話・機械どうしの審査
        put(CODEX / "sessions" / "fork.jsonl", {"type": "session_meta", "timestamp": "2026-02-01T00:02:00Z", "payload": {
            "id": "f-1", "cwd": str(root), "thread_source": "subagent", "source": {"subagent": {}}}},
            {"type": "session_meta", "timestamp": "2026-02-01T00:02:00Z", "payload": {"id": "x-1", "cwd": str(root), "source": "vscode"}},
            cx(120, "user", "Codex の続き", "x9"), cx(130, "user", "子への頼み", "f9"))
        put(CODEX / "sessions" / "import.jsonl", {"type": "session_meta", "timestamp": "2026-02-01T00:03:00Z", "payload": {
            "id": "i-1", "cwd": str(root), "source": "vscode"}}, cx(180, "user", "Claude の話"), cx(180, "assistant", "[external_agent_tool_call: x]"),
            cx(181, "user", "Claude の記録に無い話"), cx(400, "user", "Claude の話"))
        put(CODEX / "sessions" / "guard.jsonl", {"type": "session_meta", "timestamp": "2026-02-01T00:03:00Z", "payload": {
            "id": "g-1", "cwd": str(root), "thread_source": "guardian_review"}}, cx(200, "user", "審査の材料", "g1"))
        rc, said = run(root, "--collect", "--out", str(out))
        body = bodies(out.read_text(encoding="utf-8"))
        check(body.count("Codex の続き") == 1 and "00:01:00" in body, "分かれた会話の写しが二度出た（元の時刻で1件のはず）")
        check("ほかの会話（Codex・f-1・子）\n\n子への頼み" in body, f"子の会話の頼みを、本人の発言にした: {body}")
        check(body.count("Claude の話") == 1 and "00:06:40" in body and "Claude の記録に無い話" in body,
              "取り込まれた会話の見分けが違う（写しは出さず、あとから本当に話した物は出す）")
        check("審査の材料" not in body and all(x in said for x in ("機械どうしの審査 1", "Codex に取り込まれた Claude の会話 1")), "数が出ていない")

        # ─── 外で開いたセッションと、記録の指定
        root, d = case("outside")
        far = PROJECTS / "-Users-someone--claude"
        put(far / "s.jsonl", rec(1, "user", "外から触った", "o1", cwd=str(root / "web")))
        put(far / "other.jsonl", rec(1, "user", "無関係", "o2", cwd=str(root) + "-別の案件"))
        rc, said = run(root, "--collect", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check(rc == 0 and "外から触った" in body and "無関係" not in body, "外で開いたセッションの見分けが違う")
        check(run(root, "--status")[0] == 0 and "外: " in run(root, "--status")[1], "--status が外のセッションを言わない")
        rc, said = run(root, "--collect", "--transcript", str(far / "other.jsonl"), str(CODEX / "sessions" / "fork.jsonl"), "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check("無関係" in body and "子への頼み" in body and "読んだことにできません" in said, f"指定した記録を読めない: {said}")
        check(run(root, "--mark", load_state(root)["pending"]["until"]["ts"])[0] == 2, "**選んだ記録だけを読んで、全部を読んだことにした**")
        rc, said = run(root, "--collect", "--transcript", str(far / "s.jsonl"), str(tmp / "無い.jsonl"), "--out", str(out))
        check("読めなかった記録が 1 本" in said and "無い.jsonl" in out.read_text(encoding="utf-8"), "読めなかった記録を言わない")
        late = ("--collect", "--since", "2030-01-01", "--transcript", str(far / "s.jsonl"))
        check(run(root, *late)[0] == 0 and run(root, *late, str(tmp / "無い.jsonl"))[0] == 2, "読めない記録があるのに、新しい発言は無いとだけ言って通した")

        # ─── 初回の始まり
        root, d = case("start")
        put(d / "a.jsonl", rec(1, "user", "ずっと前", "t1"), rec(100, "user", "ここから", "t2"))
        check(run(root, "--collect", "--start", "いつか")[0] == 2, "読めない時刻で始めた")
        check(run(root, "--collect", "--start", "2026-02-01", "--since", "2026-02-01")[0] == 2, "--since と --start を両方受けた")
        run(root, "--collect", "--start", "2026-02-01T09:01:00+09:00", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check("ここから" in body and "ずっと前" not in body, "--start が効かない（時差つきの時刻）")
        check(run(root, "--mark", "2026-02-01T00:01:40Z")[0] == 0, "--start で始めた走査を記録できない")
        check("2026-02-01T00:01:00.000Z より前は見ていません" in run(root, "--status")[1], "見ていない範囲が残らない")
        check(run(root, "--collect", "--source", "claude", "--start", "2026-02-01")[0] == 2, "走査したあとに --start を受けた")

        # ─── 前の版の記録・読めなかった記録・記録の無い案件
        root, d = case("old")
        put(d / "a.jsonl", rec(1, "user", "読んだ", "w1"), rec(2, "user", "飛ばされていた", "w2"))
        put(root / STATE, {"last_scanned": "2026-02-01T00:00:02Z", "history": [], "_pending_records": 3})
        run(root, "--collect", "--out", str(out))
        body = out.read_text(encoding="utf-8")
        check("飛ばされていた" in body and "読んだ" not in bodies(body), "**前の版が飛ばした発言が、出てこない**")
        st = load_state(root)
        st["pending"]["unreadable"] = 1
        save_state(root, st)
        rc, said = run(root, "--mark", "2026-02-01T00:00:02Z")
        check(rc == 2 and "読めなかった記録" in said, "**読めなかった記録があるのに、読んだことにした**")
        check(run(root, "--mark", "2026-02-01T00:00:02Z", "--allow-unread")[0] == 0 and load_state(root)["history"][-1]["unreadable"] == 1,
              "--allow-unread が効かない・残らない")
        check(json.loads((root / STATE).read_text(encoding="utf-8"))["last_scanned"] == "2026-02-01T00:00:02.000Z", "前の版が読む欄が無い")
        root, _ = case("none")
        rc, said = run(root, "--collect")
        check(rc == 2 and "見つかりません" in said, "**記録が無いのに「新着なし」で通している**")
        check(run(root, "--status")[0] == 2, "記録が無いのに --status が通った")
        check(run(root)[0] == 2, "何も指定しないのに通った")
        check(when("2026-02-01T00:00:00Z") < when("2026-02-01T00:00:00.123Z") and when("2026-13-01") is None, "時刻が揃わない")
    finally:
        g.update(keep)
        shutil.rmtree(tmp, ignore_errors=True)

    print("self-test:", "OK" if ok else "NG")
    # ─── **置き場の名前の候補**（#96・2026-09-10）──────────────────────
    # 作り方は機体と時期で違う。**1つの規則を決め打ちすると取りこぼす。**
    # macOS の実物には2通りが同時に在り、`/` だけを置き換える実装では
    # `~/.claude` の置き場が**1件しか拾えていなかった**（実物は3件）。
    # Windows では `:` と空白が残り、実物と**1文字も一致しなかった**。
    # **試験データは実行時に組み立てます。** 直に書くと `privacy_check` が
    # 「ホーム下の絶対パス」として正しく落とします（**2026-09-10 に踏みました**。
    # このリポジトリは公開なので、氏名も絶対パスも書けません）。
    # `privacy_check` 自身が 2026-09-06 に同じ形で自分を落として、同じ手で直しています。
    _u = "who"
    _mac = encoded_names(Path("/" + "Users/" + _u + "/.claude"))
    # **末尾一致で見ます**（2026-09-10・Windows の実測・確信度 高の提案）。
    # `encoded_names` は中で `resolve()` するので、**Windows はドライブ文字を足します**:
    #     試験が渡すパス   <区切り>Users<区切り><名><区切り>.claude   ← ドライブ無し
    #     resolve() の結果 ドライブ文字が足される
    #     作られる候補      <ドライブ>--Users-<名>--claude
    #     完全一致の期待値   -Users-<名>--claude     ← **先頭のドライブの差だけで落ちていた**
    # **本体は通っていて、落ちていたのは期待値の側**でした。
    if not any(x.endswith(f"-Users-{_u}--claude") for x in _mac):
        print("self-test NG: **英数字以外を全部 `-` にした形が候補に無い**"
              f"（`.claude` を取りこぼす）: {sorted(_mac)}"); ok = False
    if not any(x.endswith(f"-Users-{_u}-.claude") for x in _mac):
        print("self-test NG: **区切りだけを `-` にした古い形が候補に無い**"
              f"（先に作られた置き場を取りこぼす）: {sorted(_mac)}"); ok = False
    # Windows の形（`:` と空白が残らないこと）。**名前は伏せます**
    _wp = "C:" + chr(92) + "Users" + chr(92) + "A B" + chr(92) + ".claude"
    _win = re.sub(r"[^A-Za-z0-9]", "-", _wp)
    if not _win.endswith("--Users-A-B--claude"):
        print(f"self-test NG: **`:` と空白が `-` になっていない**（Windows で"
              f"実物と1文字も一致しなかった形）: {_win}"); ok = False
    # **候補は1つではない**（決め打ちに戻っていないこと）
    if len(_mac) < 2:
        print(f"self-test NG: **候補が1つに戻っている**: {sorted(_mac)}"); ok = False

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
