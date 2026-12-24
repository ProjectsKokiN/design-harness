# 複数の AI が同時に動くとき（書きかけを守る）

2026-12-24 に足しました（#237）。1つの AI の `git stash` が、ほかの AI の書きかけを丸ごと隠したことがありました。

## 1. 作業ツリーを分ける

**ファイルを書き換える AI が2つ以上になるときは、作業ツリーを分けます。**読むだけの AI は、同じ場所でかまいません。

1. 分ける前に、いまの書きかけを見る: `git status`。残っていれば、書いた AI が先に commit する
2. AI ごとに枝と場所を作る

```sh
git worktree add -b work/header ../<リポジトリの名前>-header
```

3. その場所でセッションを開く（案件の CLAUDE.md・hook が読み込まれるように、作業ツリーの一番上で開く）
4. submodule を使う案件は、その場所で `git submodule update --init` を回す。git に入れていない物（`node_modules`・`.env` など）は付いてこない
5. 終わったら commit し、1つの AI が順に取り込む。同じファイルを2つの AI に渡さない
6. 片づけは `git worktree remove <場所>`。**`--force` は付けない**（書きかけが残っていると、付けない限り断られる）

きれいな状態で検査を回したいときも、`git stash` ではなく `tools/verify_copy.py`（写しで回す）を使います。

## 2. 書きかけを消す・隠す操作で、確認を出す

`templates/git-wip-guard.py` は、Claude Code の PreToolUse の hook です。`stash`・`reset --hard`・`checkout .`・`clean -f` などの前に、
**書きかけが残っているときだけ**本人に確認を出します（消す操作なのに、どの場所の話かを読めないときも、書きかけの有無に関係なく出します。例: `git worktree remove --force "$1"`）。見る操作と、見ていない所は、ファイルの冒頭にあります。

案件だけに入れるなら、`.claude/settings.json` に足します（Windows は `python3` を `python` に）。

```json
{"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
  {"type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/design/harness/templates/git-wip-guard.py\"", "timeout": 60}]}]}}
```

全部の案件に入れるなら、ファイルを機体の hook の置き場へ写し、機体の設定に絶対パスで書きます。

**入れたら、必ず効いているかを確かめます。**

1. `python3 <置いた場所>/git-wip-guard.py --self-test` が OK になる
2. 捨てのリポジトリで1ファイルを書き換え、AI に `git stash` を頼む。確認が出て、断ると隠れない
3. PermissionRequest の hook で許可を自動にしている機体では、**念のための備え**として、その hook の中で同じ入力を
   `git-wip-guard.py --asks` に渡し、終了コードが 10 のときは何も出力しないで終わるようにします。
   PreToolUse の確認が、その hook で自動に許可されるかどうかは、返し方の形と版によります。いまは届いていても、
   返し方を直した日に黙って通るようになるのを防ぐためです

- Python が見つからないなど、hook そのものが動かないときは、**操作は止まらずに通ります**。1 の確かめを機体ごとに行います
- 確認を受ける人がいない実行（定期の自動実行など）では、操作は断られます
