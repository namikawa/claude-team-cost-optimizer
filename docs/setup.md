# セットアップ手順（Claude Code に実行させる）

このツールをローカルマシンで動かせる状態にするための手順書。手順の実行者は人ではなく
Claude Code を想定している。macOS / Windows / Linux の差異は、Claude が実際の環境を
確認して判断する前提で書いてある。

やることは 2 つ。プログラムを GitHub Releases から導入し、データを置くワークスペースを
任意の場所に作る。プログラム本体とデータは分かれているため、リポジトリを clone する
必要はなく、git が入っていないマシンでも導入できる。

## 動作環境

- macOS / Windows / Linux で動作確認済み（CI で 3 OS すべてのテストを実行している）
- 必須なのは [uv](https://docs.astral.sh/uv/) のみ。Python（3.11 以上）は uv が用意するため、
  システムに Python が無くてもよい
- 任意で Claude Code CLI。レポートの考察を自動執筆する機能にだけ使う。分析そのものには不要
- 任意で Google Chrome。claude.ai からの CSV 取得（`collect --source claude`）と、請求書の領収書の
  取得（`collect --source receipt`）にだけ使う
- 任意で Google Cloud SDK の `bq`。OpenTelemetry の取得（`collect --source otel`）にだけ使う

## 人が行うこと

1. ローカルに Claude Code を用意する（この手順書を実行する主体）
   - インストール手順: https://docs.claude.com/ja/docs/claude-code/setup
   - Claude のサブスクリプション（Pro / Max / Team など）でログインしておく
2. 任意のディレクトリで Claude Code を起動し、次のように依頼する

   ```
   https://github.com/namikawa/claude-team-cost-optimizer の docs/setup.md を読んで、
   その手順どおりにセットアップして
   ```

   すでにリポジトリが手元にある場合は、そのディレクトリで Claude Code を起動して
   「docs/setup.md の手順どおりにセットアップして」と伝えればよい。
3. Claude が確認を求めてきたら答える（ツールのインストール、PATH の変更、ワークスペースを
   作る場所など）
4. 最後にセットアップ結果の報告を受け取り、[usage.md](./usage.md) の月次運用手順へ進む

ここから先は Claude 向けの指示。

---

## ゴール（完了条件）

次がすべて満たされた状態にする。各ステップの検証コマンドの結果で成否を判断し、
最後にまとめて報告する。

1. `uv --version` が通る
2. `seat-analyzer --version` が通る（プログラムが導入されている）
3. ワークスペースができている（`input/` と `config.yaml` がある任意のディレクトリ）
4. 合成データで分析が最後まで走り、レポート一式が生成される
5. 実データを置く組織ディレクトリの雛形ができている
6. 考察の自動執筆に使うヘッドレス Claude Code CLI の呼び出しが通る（任意）

## 守ること

- ワークスペースの `input/` と `reports/` には利用実績とメンバー情報が入る。公開の場所に
  置かない・コミットしない。`seat-analyzer init` が `.gitignore` を作るので、それを編集しない
- 次の操作は勝手に実行せず、何をするかをユーザに伝えて承認を得てから行う
  - `sudo` を伴うもの
  - システム全体へのインストール（Homebrew / winget / apt など）
  - シェルの設定ファイル・PATH・既存の Python 環境の書き換え
  - 破壊的な git 操作（`git reset --hard`・`git clean` など、未コミットの変更を捨てるもの）
- 既存の環境を壊さない。依存関係は uv がツール専用の隔離環境に入れる。
  `pip install` をグローバルに実行しない
- 検証コマンドを飛ばさない。「たぶん入っている」で次のステップへ進まない
- 途中で失敗したら、その場で切り分けてユーザに状況を伝える。エラーを握りつぶして
  「セットアップ完了」と報告しない

## ステップ 0: 環境を確認する

先に何が入っているかを調べ、以降の分岐に使う。無いものがあってもここでは止まらない。

```sh
uv --version
seat-analyzer --version
claude --version
```

OS とシェルも確認する（`uname -sm` / PowerShell なら `$PSVersionTable`）。
必須なのは uv だけ。Claude Code CLI は分析そのものには不要で、考察の自動執筆
（ステップ 6）にだけ使う。

## ステップ 1: uv を導入する

uv は Python 本体の取得・仮想環境・依存解決をまとめて行うツール。ステップ 0 で
`uv --version` が通っていればこのステップは飛ばす。

未導入なら、環境に合うものを 1 つ選び、ユーザに承認を得てから実行する。

- macOS / Linux（公式インストーラ。`~/.local/bin` に入り sudo 不要）

  ```sh
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

- macOS で Homebrew がすでにある場合

  ```sh
  brew install uv
  ```

- Windows（PowerShell）

  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```

- Windows で winget を使う場合

  ```powershell
  winget install --id=astral-sh.uv -e
  ```

インストール直後は PATH が反映されておらず `uv` が見つからないことがある。その場合は
新しいシェルで確認し直すか、インストーラが表示したディレクトリを PATH に足す。
シェルの設定ファイルを恒久的に書き換える場合はユーザに確認する。

検証:

```sh
uv --version
```

## ステップ 2: seat-analyzer を導入する

最新リリースの wheel を GitHub Releases から直接インストールする。この手順に git は
不要（入っていないマシンでも導入できる）。

まず最新リリースの情報を GitHub API から取得する。

- macOS / Linux（応答の JSON の `tag_name` が最新バージョン、`assets` の
  `browser_download_url` が wheel の URL）

  ```sh
  curl -s https://api.github.com/repos/namikawa/claude-team-cost-optimizer/releases/latest
  ```

- Windows（PowerShell。wheel の URL を直接出力する）

  ```powershell
  (irm https://api.github.com/repos/namikawa/claude-team-cost-optimizer/releases/latest).assets.browser_download_url
  ```

得られた wheel の URL（`.../releases/download/vX.Y.Z/seat_analyzer-X.Y.Z-py3-none-any.whl`）
を指定してインストールする。

```sh
uv tool install "seat-analyzer @ <wheel の URL>"
```

最新バージョンと wheel の URL は
[Releases](https://github.com/namikawa/claude-team-cost-optimizer/releases) のページでも
確認できる（API が使えない場合の代替）。

- 依存（pandas ほか）はツール専用の隔離環境に入る。システムの Python や既存の仮想環境は
  変更されない
- 「実行ファイルの置き場所が PATH に無い」と警告が出たら、`uv tool update-shell` を実行
  するか（シェルの設定ファイルを書き換えるのでユーザに確認する）、警告が示した
  ディレクトリを PATH に足す。場所は `uv tool dir --bin` でも確認できる
- Python のバージョンを理由に失敗する場合は
  `uv tool install --python 3.12 "seat-analyzer @ <wheel の URL>"` と指定して再実行する

検証:

```sh
seat-analyzer --version
seat-analyzer --help
```

サブコマンド `analyze` / `discuss` / `doctor` / `collect` / `check-text` / `init` /
`init-org` が並べば成功。

## ステップ 3: ワークスペースを作る

プログラムとは別に、データと設定を置くディレクトリ（ワークスペース）を作る。場所は
ユーザに確認する（例: `~/claude-seat-analysis`）。

```sh
mkdir ~/claude-seat-analysis
cd ~/claude-seat-analysis
seat-analyzer init
```

PowerShell では次のようにする。

```powershell
New-Item -ItemType Directory -Force ~\claude-seat-analysis
Set-Location ~\claude-seat-analysis
seat-analyzer init
```

作られるもの:

- `input/` — CSV を置くディレクトリ
- `config.yaml` — 設定の上書きファイル。全行コメントの雛形で、そのままでも動く。
  既定値はプログラムに同梱されているので、ここには既定から変えたい差分だけを書く
- `.gitignore` — `input/`・`reports/`・`config.yaml` を除外する行

以降 `analyze` / `doctor` / `discuss` / `collect` はワークスペースのルートで実行する。入力・出力・
設定をカレントディレクトリから解決するため、別の場所で実行すると入力が見つからない。
入力・出力だけをワークスペースの外に置く場合は `config.yaml` の `paths.input` /
`paths.output` に書く（相対パスは `config.yaml` の置き場所が基準）。コマンドに
`--input-dir` / `--output-dir` を付けた実行では、そのフラグが `config.yaml` の
`paths` より優先される。

検証:

```sh
ls input config.yaml
```

## ステップ 4: 合成データで動作確認する

実データを用意する前に、その場で作る最小の合成 CSV でパイプラインが最後まで走ることを
確認する。ワークスペースを汚さないよう、使い捨てのディレクトリで行う（既存のディレクトリは
使わない。下の作成コマンドが「既に存在する」エラーになったら別名にする。最後に削除するのは
ここで自分が作ったディレクトリだけ）。

```sh
mkdir /tmp/seat-analyzer-smoke
cd /tmp/seat-analyzer-smoke
seat-analyzer init-org demo-org

cat > input/demo-org/spend/spend_2026-06.csv <<'CSV'
Email,Product,Model,Request Count,Prompt Tokens,Completion Tokens,Total Net Spend USD
alice@example.com,Claude Code,claude-sonnet-4-5,120,2000000,200000,0
bob@example.com,Claude Code,claude-sonnet-4-5,2400,60000000,6000000,0
CSV

cat > input/demo-org/members/members_2026-06.csv <<'CSV'
Email,Seat Type
alice@example.com,Premium
bob@example.com,Standard
CSV

seat-analyzer analyze --month 2026-06
ls reports/demo-org/2026-06/
```

PowerShell ではヒアドキュメントの代わりにヒア文字列を使う（`@'` は行末、`'@` は行頭に
置く）。

```powershell
New-Item -ItemType Directory $env:TEMP\seat-analyzer-smoke
Set-Location $env:TEMP\seat-analyzer-smoke
seat-analyzer init-org demo-org

@'
Email,Product,Model,Request Count,Prompt Tokens,Completion Tokens,Total Net Spend USD
alice@example.com,Claude Code,claude-sonnet-4-5,120,2000000,200000,0
bob@example.com,Claude Code,claude-sonnet-4-5,2400,60000000,6000000,0
'@ | Set-Content -Encoding utf8 input\demo-org\spend\spend_2026-06.csv

@'
Email,Seat Type
alice@example.com,Premium
bob@example.com,Standard
'@ | Set-Content -Encoding utf8 input\demo-org\members\members_2026-06.csv

seat-analyzer analyze --month 2026-06
Get-ChildItem reports\demo-org\2026-06
```

期待される結果: 終了コード 0 で、メンバー 2 名・シート費用 $150.00/月 の分析結果が表示され、
`reports/demo-org/2026-06/` に `report-202606-demo-org.md`・`details-202606-demo-org.md`・
`dashboard-202606-demo-org.html`・`recommendations-202606-demo-org.csv`・
`usage-summary-202606-demo-org.csv`・`decision-evidence-202606-demo-org.csv` の 6 ファイルが生成される
（ファイル名は `{種別}-{YYYYMM}-{組織名}.{拡張子}`）。

警告が 2 件出るのは正常。

- 任意カラムなし（`uncached_input_tokens` などのキャッシュ内訳列）— 合成 CSV に無いため。
  この場合は prompt_tokens × 単価にフォールバックする
- `members-info.csv` に未登録のユーザ — 雛形がヘッダ行だけで中身が無いため

確認できたら使い捨てディレクトリを削除し、ステップ 3 で作ったワークスペースへ戻る
（以下の `~/claude-seat-analysis` は例。ステップ 3 で選んだ場所に読み替える）。

```sh
rm -rf /tmp/seat-analyzer-smoke
cd ~/claude-seat-analysis
```

```powershell
Remove-Item -Recurse -Force $env:TEMP\seat-analyzer-smoke
Set-Location ~\claude-seat-analysis
```

## ステップ 5: 実データ用のディレクトリを作る

ワークスペースのルートで、分析対象の組織（Team プランの workspace）ごとに雛形を作る。
組織名はレポートのタイトルと出力パスにそのまま使われる。ユーザに組織名を確認してから
実行する。

```sh
seat-analyzer init-org <組織名>
```

複数の Team スペースを運用する組織は `--workspaces main,second` を付ける。
配置と設定は [usage.md](./usage.md) の「複数の Team スペースを運用する組織」を参照する。

`input/<組織名>/{spend,members,code-analytics}/` と `reports/<組織名>/`、および
ヘッダ行だけの `input/<組織名>/members-info.csv` が作られる。CSV はまだ無くてよい。

エクスポート手順と月次の運用は [usage.md](./usage.md) の「月次運用手順」を参照する。
claude.ai からの取得をコマンドで行う場合（任意）は、下の「claude.ai からの CSV 取得を
設定する」で設定する。

## ステップ 6: 考察の自動執筆を疎通確認する（任意）

`seat-analyzer discuss`（と `analyze --with-discussion`）は、ローカルの Claude Code CLI を
ヘッドレスで呼び出してレポートの「考察」セクションを書かせる。Anthropic API キーは不要で、
ログイン済みの Claude サブスクリプション枠を消費する。このときレポートの内容
（メールアドレス・利用額を含む）がプロンプトとして Anthropic へ送信されるため、
実データで使う前に、組織の方針上問題ないかをユーザに確認する。分析そのもの
（`analyze`）には不要なので、このステップが通らなくても他の機能は使える。

1. CLI があること

   ```sh
   claude --version
   ```

   無ければ https://docs.claude.com/ja/docs/claude-code/setup に従って導入する。

2. ログイン済みであること。未ログインなら `claude` を対話で起動してユーザにログインを
   依頼する。ログイン操作は代行できないので、必ずユーザに行ってもらう。

3. ツールが使うフラグにそのバージョンが対応していること。次を実行して `ok` 相当が
   返れば疎通している。

   ```sh
   printf 'ok とだけ返してください' | claude -p --safe-mode --output-format text \
     --model opus --effort xhigh --tools "" --strict-mcp-config --no-session-persistence
   ```

   PowerShell では `"ok とだけ返してください" | claude -p ...` のようにシェルに合わせて
   書き換える。未知のフラグだというエラーが出たら Claude Code を最新に更新する。
   `claude` が PATH に無くフルパスで呼ぶ場合は、ワークスペースの `config.yaml` に
   `discussion.command` として書く。

レポートを生成済みの月があれば、LLM を呼ばずにプロンプトの組み立てだけを確認できる。

```sh
seat-analyzer discuss --org <組織名> --month YYYY-MM --dry-run
```

## ステップ 7: 報告する

次をユーザに報告してセットアップを終える。

- 新しく導入したもの（uv・seat-analyzer・Claude Code のバージョン）と、システムに加えた変更
  （インストール先、PATH の変更の有無）
- ワークスペースの場所
- 合成データでの動作確認の結果（生成されたファイル）
- ヘッドレス Claude Code CLI の疎通結果（未疎通ならその理由と、分析自体は使えること）
- 作成した組織ディレクトリ
- 次にユーザが行うこと（claude.ai からの CSV エクスポート。[usage.md](./usage.md) の月次運用手順）

---

## claude.ai からの CSV 取得を設定する（任意）

claude.ai の管理画面からダウンロードしている 3 種の CSV（メンバー一覧・支出レポート・
Claude Code analytics）を、`seat-analyzer collect --source claude` で取得して `input/` へ
置けるようにする。使わなければこの節は飛ばしてよい。手動でダウンロードして置く運用は
そのまま使える。

取得は、このツール専用の Chrome プロファイルに読み込んだ同梱の拡張機能が行う。
CSV の取得では管理画面のエクスポート系のボタンを押す。領収書の取得では請求のページの
「さらに読み込む」と、領収書のページの「領収書をダウンロード」を押す。シートや設定を
変える操作は持たない。ログインと外部セキュリティ検証の確認は人がブラウザで行い、
ID・パスワードはツールに渡さない。普段使いの Chrome のプロファイルには触れない。

### 前提

- Google Chrome が入っていること
- 取得する組織の管理画面を開けるアカウントでログインできること（支出レポートのエクスポートには
  Owner / Primary Owner 権限が要る）
- 実機での動作確認は macOS で行っている。Windows / Linux は設計上動く想定だが未検証

### 手順

各手順は「ターミナル（Claude Code）で実行するコマンド」と「人がブラウザで行う操作」に
分けて書く。コマンドは Claude Code が代行できる。ブラウザの操作（ログイン・拡張機能の
読み込み）は代行できないので、ユーザに依頼し、終わったと伝えられてから次のコマンドへ進む。
コマンドはワークスペースのルートで実行する。

1. プロファイル名を決める

   ログインするアカウントごとに 1 つ、英数字と `.` `_` `-` からなる名前をユーザと決める
   （例: `corp`）。1 つのアカウントで参加している複数の組織（スペース）を取得できる。
   アカウントが分かれているときは名前も分ける。

2. プロファイルを作る

   ターミナル:

   ```sh
   seat-analyzer collect --source claude --setup <プロファイル名>
   ```

   専用プロファイルの Chrome が claude.ai のログイン画面で開き、人が行う手順を表示して
   コマンドはすぐ終わる（Chrome は開いたまま）。

   人がブラウザで行う操作:

   1. claude.ai にログインする（メールに届くワンタイムコードを使う）
   2. アドレスバーに `chrome://extensions` を入力して開き、右上の「デベロッパーモード」を
      有効にして、「パッケージ化されていない拡張機能を読み込む」でコマンドが表示した
      フォルダを選ぶ。同梱の拡張機能は claude.ai のページと、領収書の取得で使う
      `invoice.stripe.com` の領収書のページを操作する
   3. 終わったことを伝える（Chrome は閉じなくてよい）

   ターミナル（人の操作が終わってから）:

   ```sh
   seat-analyzer collect --source claude --finish-setup <プロファイル名>
   ```

   コマンドがそのプロファイルの Chrome を終了させ、拡張機能が表示したフォルダから
   読み込まれていて有効であることを確かめてから、プロファイルの設定（claude.ai と
   領収書のページからの自動ダウンロードの許可と、ダウンロード先）を書く。どちらの
   コマンドも、何度実行しても同じ設定になるだけでプロファイルを壊さない。

   検証: 「プロファイル <名前> の設定を書きました」（2 回目以降は「設定は済んでいます」）と
   表示され、終了コード 0。

3. 取得する組織の UUID を調べる

   ターミナル:

   ```sh
   seat-analyzer collect --source claude --list-orgs <プロファイル名>
   ```

   Chrome が開き、アカウントが参加している組織の一覧（uuid・name・rate_limit_tier・plan）を
   表示してから Chrome を終了させる。ログインを求める画面が出たら、人がブラウザで
   ログインする（コマンドは待っている）。

4. `config.yaml` に取得する組織を書く

   取得する組織（スペース）と UUID の対応をユーザに確認してから書く。単一スペースの組織は
   組織の直下、複数スペースの組織は workspace ごとに書く（キーの意味は
   [reference.md](./reference.md) の「claude.ai からの CSV 取得」）。

   ```yaml
   organizations:
     example:
       claude_export:
         profile: corp
         org_id: 00000000-0000-4000-8000-000000000001
     example2:
       workspaces:
         main:
           primary: true
           claude_export:
             profile: corp
             org_id: 00000000-0000-4000-8000-000000000002
         second:
           claude_export:
             profile: corp
             org_id: 00000000-0000-4000-8000-000000000003
   ```

   配置先の組織ディレクトリ（入れ子レイアウトなら workspace のディレクトリ）が無ければ、
   先に `seat-analyzer init-org` で作る。無いディレクトリへは配置しない。

5. 計画を確かめる

   ターミナル:

   ```sh
   seat-analyzer collect --source claude --dry-run
   ```

   プロファイルごとのモードと対象月、対象・UUID・種別・配置先が表示される。ブラウザは
   起動しない。

6. 初回の取得

   ターミナル:

   ```sh
   seat-analyzer collect --source claude
   ```

   Chrome が開いて実行ページ（seat-analyzer export）に進み具合が表示され、組織を切り替え
   ながら 3 種の CSV をダウンロードする。終わるとコマンドが検証して `input/` に配置し、
   Chrome を終了させる。

   人がブラウザで行う操作: 実行ページに「要操作」が出たら（ログインや外部セキュリティ検証の
   確認）、その画面で操作を済ませる。済めば取得は続く。

   検証: 各行が「配置: <パス>」で、最後に「配置 N 件・失敗 0 件」と表示され、終了コード 0。

### 運用中に必要になること

- セッションの期限切れ（数週間に 1 度）: 取得中の実行ページに「要操作」が出るので、その場で
  ログインすれば取得は続く。前もって確かめるには、ターミナルで
  `seat-analyzer collect --source claude --check-login` を実行する（プロファイルごとに有効・
  期限間近・無効・不明と Cookie の期限までの日数を表示し、有効でないものがあれば終了コード 1。
  使い方は [usage.md](./usage.md) の「ログインセッションの確認」）。ログインし直すときは
  `seat-analyzer collect --source claude --login <プロファイル名>` を実行し、ブラウザに開く
  実行ページで「ログインし直す」を押す。押すとセッションの Cookie を消してからログイン画面を
  開くので、期限の前でも更新できる。ログインしたら Chrome を閉じる（次回の取得から有効）
- 外部セキュリティ検証の確認が出た: 人がチェックを入れれば取得は続く
- 既に使っているプロファイルで領収書を取得する: 領収書のページからの自動ダウンロードを
  許可するため、`--finish-setup <プロファイル名>` を 1 回やり直す。同梱の拡張機能の
  フォルダが同じ場所にあれば、ログインと拡張機能の読み込み直しは不要。フォルダの場所が
  変わった場合は次の「既にプロファイルがある」の手順を行う。seat-analyzer の更新後の
  初回実行は専用プロファイルの Chrome を閉じてから行う。追加された権限は次に Chrome を
  起動すると有効になる
- 既にプロファイルがある（seat-analyzer を入れ直して拡張機能のフォルダが変わった、別の手順で
  作ったプロファイルを使う等）: 手順 2 をもう一度行う（`--setup` → ブラウザで拡張機能を
  読み込み直す → `--finish-setup`）。ログインが残っていればログインは不要で、
  `chrome://extensions` に seat-analyzer export が既にあれば削除してから、コマンドが表示した
  フォルダを読み込み直す

### トラブル

- 「Chrome が見つかりません」: 既定の場所に Chrome が無い。`config.yaml` の
  `claude_export.chrome_path` に実行ファイルの絶対パスを書く
- 「プロファイル <名前> の設定が済んでいません」: 手順 2（`--setup` と、ブラウザの操作の後の
  `--finish-setup`）を行う
- 取得・`--check-login`・`--login`・`--list-orgs` が Chrome を起動せず、拡張機能を読み込めて
  いない、または無効だという表示で止まる: Chrome の更新の後などに拡張機能の登録が外れたり、
  デベロッパーモードがオフに戻ったりすることがある。手順 2 をやり直す（`--setup` →
  `chrome://extensions` でデベロッパーモードをオンにして表示されたフォルダを読み込む →
  `--finish-setup`）。ログインが残っていればログインは不要
- `--finish-setup` が「拡張機能の読み込みを確認できませんでした」で止まる: 拡張機能が
  読み込まれていない。`--setup` で Chrome を開き、`chrome://extensions` で表示された
  フォルダを読み込んでから、もう一度 `--finish-setup` を実行する
- `--finish-setup` が「拡張機能が別の場所から読み込まれています」で止まる: 以前の場所から
  読み込んだ拡張機能が残っている。`chrome://extensions` で seat-analyzer export を削除し、
  表示されたフォルダを読み込み直してから、もう一度 `--finish-setup` を実行する
- `--finish-setup` が「拡張機能が無効になっています」で止まる: `--setup` で Chrome を開き、
  `chrome://extensions` でデベロッパーモードと seat-analyzer export をオンにする。拡張機能を
  オンにできなければ、削除してから表示されたフォルダを読み込み直す。操作の後、もう一度
  `--finish-setup` を実行する
- 領収書の取得で「領収書のページからの自動ダウンロードの許可がありません」と表示された
  場合は、`collect --source claude --finish-setup <プロファイル名>` をやり直す
- 領収書の取得で時間切れになった場合は、ブラウザの表示を確認し、Chrome を閉じてから
  取り直す。待ち時間は `--timeout <分>` で延ばせる
- 領収書の取得の「失敗」の行は、スペース名だけならスペース全体、先頭に日付があれば
  その領収書の失敗を示す。理由の一覧は
  [reference.md](./reference.md#請求書の領収書の取得collect---source-receipt) を参照
- CSV の取得で「N 分待っても取得が終わりませんでした」（manifest が出ない）: Chrome は開いたまま残る。
  実行ページの表示（「要操作」やログ）を確認して必要な操作を済ませ、実行ページが「完了」に
  なったら、表示された `seat-analyzer collect --source claude --import <run_id>` で配置だけを
  やり直す。時間が足りないだけなら `--timeout <分>` で待ち時間を延ばす。実行ページが開かず
  claude.ai のタブだけが残っているときは、その起動で拡張機能が外れた可能性があるので
  （Chrome の更新の後など）、`chrome://extensions` を確かめ、外れていれば手順 2 をやり直す
- 「失敗: <組織> <種別> <理由>（<パス>）」: その種別は配置していない。取得と検証に成功した CSV は配置される
  - 英語の理由は拡張機能が管理画面の操作で失敗したもの（例: `spend report unavailable`）。
    `organization switch not confirmed` は、開いたページが対象の組織を表示していることを
    確かめられなかったもの。組織を切り替えた直後なら、その組織の種別をすべて飛ばす。
    支出レポートや Claude Code のページで確かめられなければ、その種別だけを飛ばす。
    括弧のパス（staging の実行ディレクトリ）の `manifest.json` の `log` に経過が残る。
    エクスポートのボタンが見つからなかったときは、そのページにあったボタンの表記も残る
    （画面の表記が変わったときの手がかりになる）
  - `download did not start` は、120秒待ってもダウンロードの開始を確認できなかったもの。Claude Code の
    CSV は、始まらなかったときに作業用のタブを開き直して1回取り直す（取り直したときは取り直しの結果
    （成否と理由）だけを記録する。取り直しても始まらなかった後は、その実行のほかの組織では取り直さない）。
    `unexpected download source` は、取得を始めた後に最初に始まったダウンロードが、claude.ai のページが
    作ったもの（URL が `blob:https://claude.ai/` で始まる）でなかったか、開始時刻を読めなかったもの
    （専用プロファイルの Chrome で、取得の間にほかのダウンロードを始めた場合など）。取り直しても続くときは、
    その CSV を手動でダウンロードして置く。`page did not respond` は、CSV の取得のボタンの操作や画面の
    読み取りで、作業用のタブの中の処理が180秒返らなかったもの。どれも
    [未取得の CSV を取り直す](#未取得の-csv-を取り直す) の手順で対象の組織を再取得する
  - 日本語の理由（ヘッダ・組織 UUID・期間）は、ダウンロードしたファイルが種別・組織・対象月に
    合わず配置しなかったもの。括弧のパスにファイルが残っているので中身を確かめる
  - 「配置先のディレクトリがありません」は、`init-org` で組織ディレクトリを作ってから
    `--import` で配置し直す
  - どの場合も、その CSV を手動でダウンロードして従来どおり `input/` に置けば分析は動く
- 「プロファイル <名前> は別の実行が使用中です」: 同じプロファイルの取得・組織一覧・
  ログインの確認・`--finish-setup`・`--import` が別に動いている。その実行が終わるのを
  待ってから実行する（ロックは実行が終わると外れる）
- 実行ページに「別の実行（<run_id>）が進行中です」と出て何もしない: 同じ Chrome で別の
  取得が進んでいる。その取得が終わってから実行し直す

### 未取得の CSV を取り直す

1. 前回の実行が完了し、取得・検証に成功した CSV が配置されたことを確認する。コマンドが先に時間切れに
   なった場合は、ブラウザの実行ページに「完了」が出てから `seat-analyzer collect --source claude --import <run_id>` で配置する。
2. 前回と同じプロファイルの専用 Chrome がまだ開いていれば終了する。`--keep-browser` を指定したときや
   コマンドが先に時間切れになったときは Chrome が残る。終了してから取り直すことで、前回の遅れた CSV を次の取得で拾うのを防ぐ。
3. 未取得の組織を `--org`、元の対象月を `--month YYYY-MM` で指定する。たとえば2026年12月に組織 `example` の11月分を取り直す場合は
   `seat-analyzer collect --source claude --month 2026-11 --org example` を実行する。
   対象月が前月より古い場合は、[月次運用手順](./usage.md#月次運用手順毎月月初組織ごとに実施) に沿って手動で取得・配置する。

## 定期実行を設定する（macOS・任意）

前節の CSV 取得の設定が済んでいることを前提に、launchd で無人の取得とログインの確認を
行う雛形を登録する。週次は日曜 2:00 に当月、月次は毎月 2 日 2:00 に前月を取得し、
どちらも続けて `--check-login` を行う。時刻は Mac のローカル時刻で、取得か確認の
終了コードが 0 でないときだけ macOS の通知を出す。

登録すると以後この Mac で定期的に Chrome が起動する。この内容と時刻・ワークスペースを
ユーザに伝え、承認を得てから登録する。

1 日・2 日に当たる日曜の週次は、タイムゾーンによっては取得せずに理由をログに残し、
正常に終わる（ログインの確認は行う）。取得できる時期の判定はツールに任せる
（[usage.md の「claude.ai からの CSV 取得」](./usage.md#claudeai-からの-csv-取得有効にした組織のみ)）。
月次の 2 日 2:00 は、どのタイムゾーンでも前月を取れる。

### 雛形の取得と設定

雛形の 4 ファイルは wheel に含まれない。導入している seat-analyzer と同じ版のタグの
`examples/launchd/` から取る。取得できる時期の判定など、ツールの動きに合わせてあるため、
版をそろえる。

ターミナル:

```sh
seat-analyzer --version
git clone --depth 1 --branch v<版> https://github.com/namikawa/claude-team-cost-optimizer.git <一時の場所>
ls <一時の場所>/examples/launchd/
```

検証: 表示された版とタグが一致し、`collect.zsh`・`install.zsh`・
`seat-analyzer.collect-weekly.plist`・`seat-analyzer.collect-monthly.plist` があること。

開発用の clone から `uv run seat-analyzer` で動かすときは、登録前に 2 つの plist の
`EnvironmentVariables` の `SEAT_ANALYZER_CMD` を変える。空白で単語に分け、
引用符は解釈しないので、空白を含むコマンドのパスは使えない（必要なら symlink を使う）。
時刻を変えるときも登録前に `StartCalendarInterval` を直す。

ワークスペースの `config.yaml` に次を設定する（既存の `claude_export` に追加する）。

```yaml
claude_export:
  login_warning_days: 10
```

確認は週 1 回なので、10 日にしておけば、期限間近の通知から期限まで少なくとも 3 日の
猶予が残る（7 日 + 3 日）。既定の 3 は日次で確かめる場合に向く。

### 登録と検証

ワークスペースは `config.yaml` のあるディレクトリを指定する。設定ファイルが無ければ
登録せずに止まる。

ターミナル（ユーザの承認後）:

```sh
zsh <一時の場所>/examples/launchd/install.zsh <ワークスペース>
launchctl print gui/$(id -u)/seat-analyzer.collect-weekly
launchctl print gui/$(id -u)/seat-analyzer.collect-monthly
```

検証: 2 つのジョブが表示され、ワークスペースと予定時刻が合っていること。登録した時点では
取得しない。本体は `~/.seat-analyzer/scheduled/collect.zsh` へ写るので、取った雛形は
登録後に消してよい。ワークスペースや雛形を変えたときは、同じ登録コマンドを再実行すると
入れ替わる。

### 一時ディレクトリで試す

Chrome が起動して CSV を取得することをユーザに伝える。ワークスペースから、まず
`claude_export` を設定した各組織の配置先を一時ディレクトリに作る。複数スペースの組織は
`--workspaces` に設定と同じ名前を並べる。

ターミナル:

```sh
seat-analyzer init-org --input-dir <一時の入力先> <組織名> [--workspaces ...]
SEAT_ANALYZER_INPUT_DIR=<一時の入力先> zsh ~/.seat-analyzer/scheduled/collect.zsh weekly
SEAT_ANALYZER_INPUT_DIR=<一時の入力先> zsh ~/.seat-analyzer/scheduled/collect.zsh monthly
```

plist の `SEAT_ANALYZER_CMD` を変えた場合は、直接実行するときも同じ環境変数を付ける。
検証: 取得できる時期なら一時の入力先に当月・前月の CSV が置かれ、続けてログインの確認が
行われること。取得できる時期より前なら理由が表示される。

登録後に launchd から 1 回動かす場合は、週次を実行する（月次も同じ仕組みで動く）。
こちらは本番と同じく、ワークスペースの `input/` へ置く。

ターミナル:

```sh
launchctl kickstart gui/$(id -u)/seat-analyzer.collect-weekly
tail -f ~/.seat-analyzer/logs/collect-weekly.log
```

検証: 下記のログに開始と終了の行があり、取得結果とログインの状態を確認できること。

### ログと通知

ログは `~/.seat-analyzer/logs/collect-weekly.log`・`collect-monthly.log` に追記される。
各回は `=== weekly 開始 ===` の行で始まり、`=== weekly 終了: 正常 ===` か
`=== weekly 終了: 要対応（…）===` の行で終わる（どちらの行も先頭に日時が付く。月次は
`monthly`）。

通知は要対応のときだけ出る。文はどの手順が失敗したかとログの場所だけなので、中身はログで
確かめる。ログインセッションが期限間近・無効なら `--login` でログインし直す。取得の失敗や
拡張機能の案内で止まった場合は、前節の「トラブル」を参照する。通知が出ないときは、
システム設定の「通知」で「スクリプトエディタ」の通知を許可する。

### 解除

ターミナル:

```sh
zsh <雛形の場所>/install.zsh --uninstall
```

雛形を消した後なら、手で解除して plist を削除する。

ターミナル:

```sh
launchctl bootout gui/$(id -u)/seat-analyzer.collect-weekly
launchctl bootout gui/$(id -u)/seat-analyzer.collect-monthly
rm -f ~/Library/LaunchAgents/seat-analyzer.collect-weekly.plist
rm -f ~/Library/LaunchAgents/seat-analyzer.collect-monthly.plist
```

検証: `launchctl print` で 2 つのジョブが見つからず、plist が無いこと。
`~/.seat-analyzer/scheduled/` とログは残る。要らなければ削除する。

### スリープする Mac と launchd の前提

雛形は起床を予約しない（無人で予約するには sudoers の変更が要るため）。電源に接続している
間はスリープしない設定にするか、毎日の起床を 1 回だけ手で登録する。`pmset repeat` は
起床・電源投入の予定を 1 組しか持てず、登録すると既存の予定を置き換える。
先に現在の予定を確かめる。

ターミナル:

```sh
pmset -g sched
```

既存の予定と、毎日 1:55 に起こす内容をユーザに伝える。次は `sudo` を伴うので、
承認を得てから実行する。

ターミナル（ユーザの承認後）:

```sh
sudo pmset repeat wakeorpoweron MTWRFSU 01:55:00
pmset -g sched
```

検証: 毎日の 1:55 の予定が表示されること。launchd には次の前提がある。

- LaunchAgents は GUI にログインしている間だけ動く。電源投入後にログイン画面で止まって
  いれば動かない
- スリープ中に過ぎた予定は、起床後に 1 回だけまとめて実行される
- 取得する月は、実行した時点の日付で決まる
- 長く止まっていた分はさかのぼらない。予定した月が過ぎていれば、その月は手動で置く

## OpenTelemetry の取得を設定する（任意）

Claude Code の OpenTelemetry のイベントを Cloud Logging のシンクで BigQuery に貯めている
組織だけが対象。対応するのは、最上位に `timestamp`（TIMESTAMP）、`labels`（RECORD）の下に
`event_name`・`user_email`・`organization_id`・`session_id` を持つイベント表の形だけ。
メトリクスの表は読まない。収集基盤の構築はこのツールでは行わない。

必要なのは Google Cloud SDK に含まれる `bq` コマンド（PATH に置く）、`gcloud auth login`
による認証、表を読む権限と、その project で問い合わせを実行する権限。
認証情報は gcloud に任せる。Windows でのこの取得の動作は確かめていない。

ワークスペースの `config.yaml` に次のように書く。例の表名と UUID は合成値なので、
導入した収集基盤の値に置き換える。名前は英数字と `_`・`-` だけを使う。

```yaml
organizations:
  org-a:
    otel:
      bigquery:
        project: example-project
        dataset: claude_code_otel
        logs_table: logs
      organization_ids: [00000000-0000-4000-8000-000000000001]
otel:
  maximum_bytes_billed: 2000000000
```

`organization_ids` を空にすると、組織直下または各 workspace の `claude_export.org_id` を
使う。どちらも無ければ設定エラーになる。表の3つの名前と UUID がすべて空なら無効。

始まっている月を指定して、表の定義と読み取り量の見積もりを確かめる。

```bash
seat-analyzer collect --source otel --org org-a --month 2026-10 --dry-run
```

`--dry-run` はキャッシュを書かない。見積もりが `otel.maximum_bytes_billed` を超える場合は
実行しない。必要なら読み取り量と課金を確認して上限を変更する。取得は月ごとに人が
都度実行し、定期実行には入れない。使い方と保存先は [usage.md](./usage.md) の
「OpenTelemetry の集計の取得」を参照。

取得した月は `doctor` で OpenTelemetry に届いている割合を確かめられる。分母にする
product は `otel.coverage_products`（既定は Claude Code と Cowork）で指定する。
テレメトリの設定が届かない product は一覧から外す。条件と設定の詳細は
[届いている割合の検査（doctor）](./reference.md#届いている割合の検査doctor)を参照。

## アップデート

導入と同じ手順で行う。最新リリースの wheel の URL をステップ 2 のコマンドで調べ、
その URL を指定してインストールし直す。

```sh
uv tool install "seat-analyzer @ <最新リリースの wheel の URL>"
```

ツールの環境が入れ替わるだけで、ワークスペースの `input/`・`reports/`・`config.yaml` には
触らない。作業ディレクトリはどこでもよい。

アップデートの前に [CHANGELOG](../CHANGELOG.md) で、入れる版までの変更を確かめる。設定キーの
廃止や判定の既定の変更がある版は、その行が案内する移行の手順に従う（判定の版の既定を v2 にした
1.5.0 は [reference.md の「判定の版と移行」](./reference.md#判定の版と移行)。廃止した設定キーが
ワークスペースの `config.yaml` に残っていると、読み込みでエラーになる）。

claude.ai からの CSV 取得を使っていて、アップデートで同梱の拡張機能のフォルダが変わった場合は、
[運用中に必要になること](#運用中に必要になること)の既存プロファイルの再設定手順を行う。

設定の注意: モデル単価・シート料金・入力 CSV のカラム対応表は、プログラムに同梱された
既定設定が持っている。これらはアップデートで新しい値が届くので、ワークスペースの
`config.yaml` に写さない（写すとその項目だけ古い値で固定される）。ここに書くのは、
この環境やこの組織に固有の設定に限る。

## Windows での注意

- `uv` と `seat-analyzer` のコマンドはシェルによらず同じ形で動く。ディレクトリの作成・
  ファイルの作成・パイプなど、シェル側の書き方が違うところは上に PowerShell 版を併記した
- 文字コードはツール側で UTF-8 に固定している。日本語 Windows のロケール既定（cp932）では
  表現できない文字がレポートに含まれるが、コンソールへの表示・ファイルへのリダイレクト・
  他のコマンドへのパイプで結果が変わることはない
- 出力先のファイルを Excel やエディタで開いたままだと、レポートを書き換えられずに失敗する
  （他プロセスが開いているファイルを置換できないため）。閉じてから再実行する
- WSL 上の Claude Code から使う場合は Linux 環境に該当する。uv と seat-analyzer を WSL 側に
  導入し、ワークスペースも WSL 側のファイルシステムに置く

## トラブルシュート

- `uv: command not found`（インストール直後）
  PATH が未反映。新しいシェルで確認するか、インストーラが表示したディレクトリを PATH に足す。
- `seat-analyzer: command not found`
  ツールの実行ファイルの置き場所が PATH に無い。`uv tool dir --bin` で場所を確認し、
  PATH に足す（`uv tool update-shell` はシェルの設定ファイルを書き換えるのでユーザに確認）。
  導入されているかどうかは `uv tool list` で分かる。
- インストールが Python のバージョンで失敗する / pandas のビルドで失敗する
  ホイールが提供されていない Python バージョンを引いている可能性が高い。
  `uv tool install --python 3.12 "seat-analyzer @ <wheel の URL>"` とバージョンを
  指定して再実行する。
- 分析実行時に「入力データがありません」と言われる
  ワークスペースのルート以外で実行している。`input/` がある場所へ移動して実行し直す。
  別の場所のデータを使う場合は `--input-dir` / `--output-dir` を指定する（毎回付けずに
  済ませるなら `config.yaml` の `paths.input` / `paths.output` に書く）。
- `config.yaml` に書いた設定が効かない / 「既定に存在しないキーです」と言われる
  上書きファイルはカレントディレクトリの `config.yaml` を読む。ワークスペースのルートで
  実行しているかを確認する。キー名は既定設定と一致していなければエラーになる
  （綴り違いで設定が黙って無効になるのを防ぐため）。
- 分析実行時に「直下の spend/ は旧レイアウトのため分析できません」と言われる
  組織ディレクトリを挟まない配置（`input/spend/` 直下）のデータが残っている。
  次の手順で組織ディレクトリ配下へ移す。
  1. `seat-analyzer init-org <組織名>` で雛形を作る。`--input-dir` で入力先を
     変えている場合は init-org にも同じ `--input-dir` を付ける（付けないと既定の
     `input/` に別のディレクトリができる）
  2. `input/spend/`・`input/members/`・`input/code-analytics/` の中身を
     `input/<組織名>/` 配下の同名ディレクトリへ移す（spend と members は必須、
     code-analytics は任意）
  3. `input/` 直下に `members-info.csv`（日付つきのものも含む）があれば
     `input/<組織名>/` へ移す
  4. 空になった `input/spend/` を削除する（中身が無くても旧レイアウトとして拒否される）
  5. 過去のレポート（`reports/<月>/`）を引き継ぐなら `reports/<組織名>/<月>/` へ移す。
     移さないと記入済みの考察が再生成時に引き継がれない
- `claude` が見つからない、またはフラグが未対応
  Claude Code を導入・更新する。PATH に置けない場合はワークスペースの `config.yaml` に
  `discussion.command` としてフルパスを書く。
- 考察の生成が「他組織情報の混入」で止まる
  複数組織を扱っている場合、他組織の部署名などが一般語と衝突して誤検出になることがある。
  表示された一致箇所を確認し、無害なら `--allow-term <語>` で許可する（詳細は
  [tooling.md](./tooling.md)）。

## セットアップ後

- CSV のエクスポート手順と月次運用: [usage.md](./usage.md) の「月次運用手順」
  スペンドレポートのエクスポートには Owner / Primary Owner 権限が必要で、
  90 日より前には遡れない
- 入力データの事前検査: `seat-analyzer doctor`
- claude.ai からの CSV 取得をコマンドで行う場合（任意・組織ごと）: 上の「claude.ai からの
  CSV 取得を設定する」。取得の運用は [usage.md](./usage.md) の「claude.ai からの CSV 取得」
- macOS で週次・月次の取得を自動化する場合（任意）: 上の
  [「定期実行を設定する（macOS・任意）」](#定期実行を設定するmacos任意)
- GitHub の PR 数・リードタイム・コミット単位の行数を参考値として使う場合（任意・組織ごと）:
  ワークスペースの `config.yaml` に対象組織の GitHub Organization 名を書き、`members-info.csv` の
  `GitHub ID` 列を記入する（[reference.md](./reference.md) の「GitHub 分析の有効化」）。
  収集は `seat-analyzer collect --source github`（[usage.md](./usage.md)）
- 料金前提の確認: 既定設定のシート料金とモデル単価は特定時点の値なので、使う前に最新の
  公式情報と照合する。変える必要があればワークスペースの `config.yaml` に差分を書く
- Claude Code のスラッシュコマンド `/seat-analysis` で、分析から考察執筆までを
  対話的に実行できる（リポジトリを clone している場合）

---

## 開発者向けセットアップ

ツールを使うだけなら不要。コードを変更する場合はリポジトリを clone して開発環境を作る。

```sh
git clone https://github.com/namikawa/claude-team-cost-optimizer.git
cd claude-team-cost-optimizer
uv sync
uv run pytest
```

- 開発時は `uv run seat-analyzer ...` で実行する（リポジトリの `.venv/` の中身を使う）。
  `uv tool install` で入れたものとは別の環境になる
- サンプル組織での E2E は出力先を分けて実行する。既定の `reports/` に出すと、実データの
  分析結果と混ざり `reports/summary/YYYY-MM.md` を上書きしてしまう。設定には合成データ用の
  `examples/config.yaml`（2つの Team スペースを運用するサンプル組織 org-c の workspace の
  設定）を添える

  ```sh
  uv run seat-analyzer analyze --config examples/config.yaml --input-dir examples/input --output-dir examples/reports --month 2026-06
  ```

- `seat-analyzer check-text` は「すでに公開されている内容」をリポジトリの HEAD から読む
  ため、リポジトリのルートで実行する（別の場所で実行する場合は `--repo-root` にルートを
  指定する）。用途と使い方は [tooling.md](./tooling.md)
- 設定の既定値は `src/seat_analyzer/default-config.yaml` が持つ。単価・カラムエイリアス・
  閾値の変更はここに入れる（利用者のワークスペースにはアップデートで届く）
- テストは生成物と同梱の見本をバイト単位で比べるため、ワークツリーの改行が CRLF に
  なっていると `tests/test_golden.py` が失敗する（`core.autocrlf` や `core.eol` を
  有効にしていると OS によらず起きる）。改行の差は `git status` にも `git diff` にも
  出ないので、失敗の原因としては見えにくい

  ```sh
  git ls-files --eol | grep 'w/crlf' | grep -v examples/input
  ```

  何も出なければ問題ない。行が出た場合はワークツリーを取り直す。次の操作は未コミットの
  変更を捨てる破壊的な操作なので、`git status` で残したい変更が無いことを確かめ、承認を
  得てから実行する（`git rm --cached` が中断したときに `git reset --hard` を走らせない
  ため `&&` で繋ぐ）。

  ```sh
  git pull --ff-only
  git rm --cached -r . && git reset --hard
  ```

- リリース手順は [release.md](./release.md)
