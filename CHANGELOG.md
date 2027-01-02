# 変更履歴

## [未リリース]

### 追加

- `cross-org` で、運用者向けに全組織の席数と利用の月別の値を JSON に出力できるようにした。組織ごとの比較期間と本格導入月を設定できる
- `cross-org` の JSON に、チームごとの PR の増減と確かさ、比べられない理由を足した。比べる職種と人数、増減の目安を設定できる
- `cross-org` の JSON に、チームごとのマージした行の増減、PR ごとの時間と大きさ、もとからのリポジトリでの伸びを足した。行の増減と時間の判定の目安を設定できる
- `cross-org` の JSON に、チームごとの主製品の回数と、営業日数をそろえた月ごとの伸びを足した。平日の休みと、回数の増減・伸びの目安を設定できる
- `cross-org` で、チームごとの月の動きを1枚の HTML でも出力できるようにした。早い時期と直近の数字、月ごとの図、増えた人と減った人の数を並べる

### 修正

- `collect --source github` で、アーカイブ済みの repository も集計の対象に入れるようにした（収集までにアーカイブされていると、動いていた月の PR とコミットも `github-summary` と活用の時系列資料から外れていた。収集済みの月の値は、その月を収集し直すまで変わらない）

## [1.9.1] - 2026-12-22

### 追加

- 公式の料金表と照合していないモデルの明細があるとき、`doctor` と分析（速報を含む）の実行時に警告するようにした（照合済みのモデルの一覧は `model_prices.verified_models`）

### 修正

- モデル単価を公式の料金表に合わせた（Opus 5.5・5.6、Sonnet 5.5・5.6、Haiku 5.5、Fable 5.2、Mythos 5.2）。これらのモデルの API 換算需要を過大に計算していたため、使っていた人の需要が下がり、シートの推奨が変わることがある（`model_prices.patterns` を上書きしている設定には入らない）

## [1.9.0] - 2026-12-18

### 追加

- 活用の時系列資料（`adoption.enabled`）の人 × 月の表に全製品のリクエスト数の列 `total_requests` を、チーム × 月の表にそれが正の人の数の列 `any_product_users` を足した（どちらも最後の列）
- 活用の時系列資料のレポートに「どれかの製品を使った人の割合」を足した（数値の表は「Claude Code を使った人の割合」の直下、チーム・部署の一覧はその右隣）

### 変更

- 活用の時系列資料のレポートで、主製品の利用率の指標名を「Claude Code を使った人の割合」「3 か月続けて Claude Code を使った人の割合」に変えた（「Claude Code」は設定の主製品を指す）

### 修正

- dashboard の需要の棒グラフの金額を、表と同じ書式（$100 以上は整数・桁区切りあり）で表示するようにした（$100 以上でもセントまで表示していた）
- 正式分析（V2）の詳細資料と dashboard の月中の利用推移で、累積実課金が正に転じた区間を込み量の消化と説明しないようにした（前後の累積需要と、区間の終わりまでの累積実課金を示す。V1 と速報の表示は変えない）
- 活用の時系列資料のチーム × 月の表で、Claude Code が加えた行の中央値（`loc_median_of_users`）を、主製品のリクエスト数が正の人だけで取るようにした（回数が負の人も対象に入れていて、そういう人と 0 回の人だけの集まりでは分析が止まっていた）

## [1.8.1] - 2026-12-12

### 修正

- データ行がヘッダより多い列を持ち、列がずれて読まれる形の入力の CSV（members-info・支出レポート・メンバー一覧・Claude Code analytics）を、ずれたまま読まずにエラーで止めるようにした（GitHub ID の対応表は前から止めていた）

## [1.8.0] - 2026-12-04

### 追加

- `collect --source receipt` で、管理画面の請求書の領収書（PDF）を月か日で指定して取得し、`--output-dir` に保存できるようにした

### 変更

- `collect --source claude --finish-setup` が、領収書のページからの自動ダウンロードの許可も書くようになった（前から使っているプロファイルで領収書を取得するには 1 回やり直す）
- `collect --source claude --login` は、ブラウザに開く実行ページの「ログインし直す」を押したときだけ、セッションの Cookie を消してログイン画面を開くようにした（押すまでは何も消さない）
- `collect --source claude` で Claude Code の CSV のエクスポートを押し直さないようにした。120秒以内にダウンロードの開始を確認できなければ、作業用のタブを開き直して1回だけ取り直す（取り直しても始まらなかった後は、その実行のほかの組織では取り直さない）
- `collect --source claude` で、CSV として受け取るのを、claude.ai のページが作り、その種別の取得を始めた後に始まったダウンロードに限るようにした。取得を始めた後に最初に始まったダウンロードが claude.ai のページのものでないときは、それを受け取らずに、その種別を失敗にする
- claude.ai の CSV と領収書の取得・`--check-login`・`--list-orgs` で、作業用のタブの中の処理が180秒返らないときに、待ち続けずに先へ進むようにした（CSV の取得のボタンの操作や画面の読み取りでは、その種別を `page did not respond` の失敗にし、作業用のタブを開き直す）
- CSV の取得・組織一覧・ログインの確認は、ページを読む前やボタンを押す前に、開いているページが想定と一致することを確かめるようにした（違うページでは読み取りも操作もせず、CSV の取得の操作がこの確認で止まった場合は、その種別の失敗理由を `unexpected page` とする）
- 同梱の拡張機能が操作できるページに、領収書の取得で使う請求書の領収書のページ（`invoice.stripe.com`）を足した（権限は、次に専用プロファイルの Chrome を起動したときに有効になる）

### 修正

- 設定ファイルの YAML で `<<: [*a, *b]` のように複数のマッピングをマージしたとき、同じキーに先頭の値が適用されるように、依存関係から PyYAML 6.0.4 を除外した

## [1.7.2] - 2026-11-23

### 追加

- 正式分析の実行時に、`product_policy` の primary にも supplementary にも無い名前の product が対象月の利用者の明細にあれば、警告するようにした

### 変更

- `product_policy.supplementary` の既定を、支出レポートの product の名前に合わせた（`Design` を `Claude Design` に改め、`Claude Tag`・`Claude in Chrome`・`Office Agents`・`Other`・`Claude in Slack (legacy)` を足した）。足した product の需要は usage-summary の `supplementary_high` と dashboard の ⚑ に数えられる（`supplementary` を上書きしている設定には、足した名前は入らない）
- `product_policy.supplementary` を上書きしていない設定で、既定に足した名前を `product_policy.primary` に書いていると、読み込み時にエラーになる（その名前を外した `supplementary` の全体も書く）

## [1.7.1] - 2026-11-22

### 変更

- claude.ai の CSV の取得・`--check-login`・`--login`・`--list-orgs` で、Chrome を起動する前に拡張機能が読み込まれていて無効でないことを確かめ、満たさなければ起動せずに直し方を表示するようにした（`--finish-setup` も無効の拡張機能では止まる）
- `collect --source claude` で、支出レポートのエクスポートのボタンが見つからないときに、そのページにあったボタンの表記を実行の記録に残すようにした

### 修正

- `collect --source claude` で、支出レポートのページのエクスポートのボタンが「エクスポート」とだけ表示されると取得できなかった（従来の「支出レポートをエクスポート」・「Export spend report」とあわせて「エクスポート」・「Export」も認識するようにした）

## [1.7.0] - 2026-11-19

### 追加

- OpenTelemetry の月の集計を取得するコマンド `collect --source otel` を追加した
- 設定 `organizations.<組織名>.otel`・`otel.maximum_bytes_billed` を追加した
- `doctor` に OpenTelemetry に届いている割合の検査を追加した
- 設定 `otel.coverage_products`・`otel.coverage_warning_ratio`・`otel.coverage_min_output_tokens` を追加した
- 人 × 月の表とチーム × 月の表に、OpenTelemetry から数えた使い方の列を追加した
- 正式分析の実行時に、OpenTelemetry のキャッシュが無い・読めない月と、網羅率で件数を空欄にした人を知らせるようにした
- レポートに、OpenTelemetry から数えた使い方の指標の行と図を追加した

## [1.6.1] - 2026-11-18

### 追加

- 人 × 月の表・チーム × 月の表・レポートに、Claude Code が加えた行があるのに対象の GitHub Organization にコミットもマージ PR も無い月の印（管轄外の検知）を追加した
- 設定 `adoption.outside_org_min_lines`（管轄外の検知の行数の下限。既定は 1000）を追加した

### 変更

- 作者が Claude のコミット（作者の GitHub login が `claude`）を、その PR を作成した人のコミット数と行数に数えるようにした（github-summary と、人 × 月の表・チーム × 月の表・レポート。これまでは誰にも数えていなかった）

## [1.6.0] - 2026-11-17

### 追加

- github-summary にコミット単位の行数の列を追加した
- github-summary の行数について、集計から外したコミットや前の月のキャッシュの不足などを実行時に知らせるようにした
- 設定 `github.large_commit_lines`・`github.commit_lookback_months` を追加した
- 人 × 月の表 `reports/summary/adoption-people-YYYYMM-<組織名>.csv`（Claude Code の利用と GitHub の成果を1人の1か月を1行に並べた参考値）を追加した
- チーム × 月の表 `reports/summary/adoption-teams-YYYYMM-<組織名>.csv`（人 × 月の表を組織全体・部署・チームごとの1か月へ畳んだ参考値）を追加した
- レポート `reports/summary/adoption-report-YYYYMM-<組織名>.html`（2つの表を、組織全体・チーム・部署の月ごとの変化として読める1枚の HTML にしたもの）を追加した
- 設定 `adoption.enabled`（人 × 月の表・チーム × 月の表・レポートを書くか。既定は無効）を追加した

### 変更

- members-info の GitHub ID の `なし` を、対象の GitHub Organization で PR もコミットもしない人を表す値にした（これまでは PR を作らない人）

## [1.5.0] - 2026-11-10

### 変更

- 判定の版の既定を `v2` にした（`decision.version: v1` か `--decision-version v1` で従来の判定に戻せる。移行の手順は [docs/reference.md の「判定の版と移行」](docs/reference.md#判定の版と移行)）
- 判定の版が `v2` の実行（`--decision-version v2` か `decision.version: v2`）で、report・details・dashboard・recommendations と組織横断サマリを V2 判定の結論で出力するようにした（判定の理由の列を加え、込み利用量の推定に基づく列・上限到達疑い・感度分析は出さず、追加クレジットは上限つき付与と設定確認の 2 段で示す）
- 判定の版を設定 `decision.version`（`v1` / `v2`）で選ぶようにし、`decision_v2.enabled` を廃止した（書いてある設定は読み込み時にエラーになり、書き換え先を表示する）
- 設定 `decision_v2.upgrade.min_code_demand_usd`・`decision_v2.downgrade.max_code_demand_usd` を廃止し、書いてある場合は読み込み時にエラーとするようにした
- decision-evidence.csv の `code_demand_usd`・`supplementary_high` の 2 列を削除した
- V2 のシート判定が、需要の中身を条件にせず全 product の需要で昇格・降格を判定するようにした
- V2 の `review_assignment` と理由コード `ONE_MONTH_STRONG_CODE_DEMAND`・`SUSTAINED_LOW_CODE_DEMAND`・`HIGH_SUPPLEMENTARY_USAGE`・`REVIEW_NON_CODE_USAGE` を廃止した
- `decision.version` が `v2` のとき、`doctor` の部分月・欠月の説明を V2 の判定の扱いに合わせた

## [1.4.6] - 2026-11-08

### 追加

- `collect --source github` が PR ごとのコミット（SHA・作者の login とメール・追加と削除行・日時・マージコミットか）と、PR のマージで作られたコミットの SHA もキャッシュに保存するようにした（キャッシュの形式は 2 に上がり、古い形式のキャッシュは次の収集でその月の全期間を取り直す）
- `collect --source github` が取得中の期間と進み具合を 1 行ずつ表示するようにした
- `analyze` が、Claude Code analytics の CSV に LoC の列が見つからないとき、ファイルの見出しを添えて警告するようにした

### 修正

- Claude Code analytics の CSV の LoC の列の見出しが「Lines accepted」になると、`collect --source claude` で配置できず、`analyze` も LoC を出力しなかった（従来の「Lines this Month」とあわせて認識するようにした）
- `collect --source github` で時間切れになったページを同じ位置から小さくして読み直し、本文が JSON でない応答も再試行するようにした

## [1.4.5] - 2026-11-02

### 修正

- `collect --source claude` で、メンバー一覧のエクスポートのボタンが「CSV をエクスポート」（空白入り）と表示されると取得できなかった（従来の「CSVをエクスポート」・「Export CSV」とあわせて認識するようにした）

## [1.4.4] - 2026-10-25

### 修正

- `collect --source claude` の当月モードで、支出レポートの期間が「今月」と表示されると取得できなかった（従来の「月累計」・「Month to date」とあわせて認識するようにした）
- `collect --source claude` の結果 JSON の保存で、並行ダウンロードの完了判定や保存先を取り違えることがあった（JSON ごとに ID と保存先を確認し、CSV の保存先に干渉しないようにした）

## [1.4.3] - 2026-10-19

### 追加

- `collect --source claude` を macOS の launchd で週次（当月）・月次（前月）に実行し、取得かログインの確認が失敗したときだけ通知する雛形を `examples/launchd/` に追加した（wheel には含まない）

### 変更

- `collect --source claude` が、claude.ai の期間（UTC 基準）が対象月に追いつく前（日本時間では当月は 2 日 9:00・前月は 1 日 9:00 より前）は取得せず、取得できる時刻を表示するようにした（`--month` を省略した実行は終了コード 0）

### 修正

- `collect --source claude` の途中経過で、各プロファイルの最後の手順の行が出ないことが多かった（取得の完了を確かめた後にも途中経過を表示するようにした）

## [1.4.2] - 2026-10-18

### 追加

- 複数スペースの組織の details に、主と副で日付がそろった区間ごとの需要を並べる「主と副の切り替え」を追加した

### 修正

- report と dashboard の「判定に使用した月」に判定窓の外の月まで並んでいた（判定窓の月だけにした）
- 速報の注意書きの月数が `decision.hysteresis_months` の設定によらず 2 ヶ月だった（設定値を表示するようにした）
- `doctor` の部分月の警告が、判定窓に入るあいだは正式分析で変更推奨を出さないことに触れていなかった（判定窓の内外に応じて文言を分けた）
- `discuss`（`--force` なし）が、考察の生成中に `analyze` で report が作り直されると、古い内容から書いた考察を書き込んでいた（生成を始めた時点から report が変わっていれば書き込まず、再実行を求めるようにした）
- `collect --source claude --import` が、同じプロファイルの取得・ログインの確認などと同時に動けた（取得と同じプロファイルのロックを取り、使用中なら止めるようにした）
- `check-text --diff` が、引用符で囲まれたパス（日本語のファイル名など）・空白を含む名前の rename / copy・特殊な改行文字を含む追加行を正しく検査できていなかった（解釈できない差分は終了コード 1 で止めるようにした）

## [1.4.1] - 2026-10-12

### 追加

- analyze の GitHub の参考値で、シートを持つのに GitHub login に対応づかない人を警告するようにした

### 変更

- 正式分析の判定窓（対象月から暦で遡る `decision.hysteresis_months` か月）に欠月・部分月が
  あるあいだは変更推奨を出さず、推奨が現シートと違う人を「要観察（データ蓄積待ち）」にした
- 複数スペースの組織で、副スペースのスペンドレポートが判定窓の月に無い・部分月のあいだは、
  主スペースの変更推奨を出さないようにした
- 判定窓のあいだに加入・シート種別の変更があったと members のスナップショットで確かめられた人は、
  変更推奨を出さず「要観察（データ蓄積待ち）」にした
- 複数スペースの払い出し判定・継続判定の連続月数を、暦で連続し全月そろった月だけで数えるようにした
- GitHub の参考値（github-summary）の対象を、その月にシートを持つ人に揃えた（組織全体の行の
  件数・リードタイムもシートを持つ人の PR だけで数え、シートを持たない人の PR は
  `unmapped_authors`・`unmapped_prs` に入れる）
- members-info の GitHub ID の「なし」を、対象の GitHub Organization で PR を作らない人（アカウントが
  無い人と、別の Organization で開発する人）を表す値にした
- スペンドレポートのキャッシュ内訳の4列のうち一部だけがある CSV をエラーにした

### 修正

- 速報（`--preview`）で入れ子の組織の workspace ごとの観測日数が違うとき、`--days` を付けると
  1 つの日数で全 workspace を月末ペースに換算していた（`--days` の指定によらず止めるようにした）
- `doctor` で、GitHub login に対応づかないメンバーの検査が、入れ子レイアウトの組織では行われて
  いなかった（あわせて、この検査の対象をシートを持つメンバーに絞った）

## [1.4.0] - 2026-10-10

### 追加

- `collect --source claude` で claude.ai から 3 種の CSV（メンバー一覧・支出レポート・
  Claude Code analytics）を取得して `input/` へ配置できるようにした（当月・前月の 2 モード。
  専用プロファイルの準備は `--setup` / `--finish-setup` / `--login` / `--list-orgs`）
- config に `claude_export`（Chrome・プロファイル・staging の場所と、組織／workspace ごとの
  取得対象）を追加した
- `collect --source claude --check-login [<プロファイル名>]` でログインセッションの状態（API の
  読み取りと Cookie の期限までの日数）を確かめられるようにした（期限間近・無効・不明なら終了
  コード 1。期限間近にする日数は config の `claude_export.login_warning_days`、既定 3）
- `collect --source claude` の当月モードで取得した Claude Code analytics は、ファイル名の
  終了日を取得日にして置くようにした（前月モードは元のファイル名のまま）
- `collect --source claude --login` は、専用プロファイルのセッションの Cookie を消してから
  ログイン画面を開くようにした（期限の前でもログインし直せる）
- `collect --source claude` の取得の最後に、ログインの Cookie の期限を 1 行表示するようにした
- `collect --source claude` では `--org` を複数指定でき、`--month` を省略できるようにした

## [1.3.0] - 2026-10-03

### 追加

- `input/<組織名>/<workspace名>/spend/` の入れ子レイアウト（1 つの組織が複数の Team
  スペースを運用する形）を組織として認識するようにした
- 入れ子レイアウトの組織を `analyze`（正式分析）・`discuss`・`collect` で扱えるようにした
  （複数 workspace の組織の成果物に、スペース列・workspace ごとの節・人別の利用・
  「複数スペースの利用」・dashboard の「複数スペース」タブが加わる）
- 速報（`--preview`）で複数 workspace の組織を扱えるようにした（workspace ごとの一次判断・人別の需要）
- `organizations.<組織名>.workspaces` に workspace ごとの設定（`primary` / `label` /
  `fixed_seat` / `credit_limit_default_usd` / `evaluation_months`）と、組織直下の
  `secondary_breakeven_usd` を書けるようにした
- `init-org --workspaces main,second` で入れ子レイアウトの雛形を作れるようにした
- `analyze --allow-missing-workspace <名前>` で、対象月のスペンドレポートが無い workspace を
  需要 0 として分析できるようにした
- 複数 workspace の組織の recommendations / usage-summary に `workspace` 列を付けるようにした
- 複数 workspace の組織の decision-evidence で、複数アカウントを持つ人を主 workspace の行1本に
  まとめ（需要は全 workspace の合算）、`workspace` 列を付けるようにした
- 組織横断サマリで、複数 workspace の組織のメンバー数を「人数（アカウント数）」で示すようにした
- `doctor` に複数 workspace の構造検査（レイアウトの混在・config との不一致・主 workspace）を
  追加し、入れ子レイアウトの組織では workspace ごとに入力を検査するようにした
- `doctor` に主に居ない副のアカウントの警告と、members-info の検査（未登録・読めないファイル）を追加した
- シート種別を固定した workspace に、固定と違う種別のアカウントがあると警告するようにした

### 変更

- `organizations.<組織名>.github_org` を任意にした（書かない組織は GitHub 分析が無効になる）
- workspace の `label` が組織内で重複していると、config のロードで止まるようにした
- 従来レイアウトの組織に `workspaces` を書いた config では、`analyze` も不一致として止まるように
  した（これまでは `doctor` だけが報告していた）
- `doctor` の `MISSING_HISTORY_MONTH` を、スペンドレポートが始まる前の月には出さないようにした
- `doctor` が、まだ始まっていない workspace を過去の月で error にせず、警告して検査を飛ばすようにした

## [1.2.0] - 2026-09-05

### 追加

- `collect --source github` で GitHub の merged PR のメタデータを `input/<組織名>/github-cache/`
  に収集できるようにした（`organizations.<組織名>.github_org` を設定した組織だけが対象）
- `analyze` が GitHub 分析を有効にした組織で `github-summary-YYYYMM-<組織名>.csv`
  （merged PR 数と lead time の参考値）を出力するようになった（`collect --source github`
  のキャッシュがある月だけ。判定と他の成果物は変わらない）
- `collect --source github` が repository の一覧（archived / fork / template を除いたもの）
  もキャッシュへ保存するようになった（既存のキャッシュは再実行で一覧が付く）
- members-info の GitHub ID 列に `なし` と書くと、GitHub アカウントを持たない人として
  未対応の警告が出ないようにした
- `analyze --decision-version v2` で V2 判定の根拠 `decision-evidence-YYYYMM-<組織名>.csv`
  を出力できるようにした（V1 の判定・成果物は変わらない。省略時は `decision_v2.enabled` に従い既定は v1）

### 変更

- GitHub の email → login の対応表を `github-members.csv` から `members-info.csv` の
  `GitHub ID` 列へ移した（旧ファイルが残っていると読み取り時にエラーで案内する）
- V2 判定の設定に `decision_v2.premium_justification_usd` を追加し、
  `min_assignment_saving_usd` を `observed_billing_margin_usd` に改名した
  （V2 は `enabled: false` のままで判定・出力に影響しない）

## [1.1.2] - 2026-09-02

### 追加

- Fable 5.1 / Mythos の単価パターンを追加し、モデル別のキャッシュ読取倍率
  （Fable 5.1 と Mythos 5.1 は 0.025 倍）を設定できるようにした
- `doctor` に GitHub の検査（`gh` の認証・token の権限・Organization の参照・API の利用上限・
  `github-members.csv` の email → GitHub login の対応表）を追加した。`config.yaml > organizations`
  に `github_org` を書いた組織だけが対象

### 変更

- dashboard / preview-dashboard の出力 HTML から CSS・JS のコメントを除去した
- details の「込み枠の実測」を「シートが吸収した量の実測」に改め、allowance との倍率比較を削除した
- members-info の追加クレジット上限の列で、全角数字・円記号・桁区切りの `_`・数値として非有限に
  なる値（`Infinity` 等）を「不明」として警告するようにした（従来は黙って別の金額や「無制限」
  として通っていた）

### 修正

- 速報の追加クレジットの上限到達見込みで、到達日を数値として確定できないと処理が失敗した
- 月中のシート変更・追加クレジット上限変更の警告で、変更の件数を人数として表示していた

## [1.1.1] - 2026-08-22

### 追加

- 入出力ディレクトリの既定を `config.yaml` の `paths.input` / `paths.output` で指定可能にした
- 速報ダッシュボードに「詳細利用状況（観測値）」を追加した

### 変更

- 組織×月ディレクトリの成果物のファイル名に対象月と組織名を含める形へ変えた
  （`report.md` → `report-YYYYMM-<組織名>.md`。7 種すべてが対象）
- 旧名の成果物は自動で改名も削除もしない。記入済みの「## 考察」は旧名からも引き継ぐ
- dashboard のタブ構成を見直した（5 タブ・推奨アクションを要約先行に・「前提と注意」を専用タブへ）
- dashboard の一覧は最初から全行を表示する（行の折りたたみを廃止）

## [1.1.0] - 2026-08-18

### 追加

- 詳細資料 `details.md` を正式分析で常に生成する。`report.md` はサマリ・シート変更推奨・
  考察を読むための短い文書になった
- `usage-summary.csv` を正式分析で常に生成する
- product の分類設定 `config.yaml > product_policy` を追加した
- dashboard に「Codeと他プロダクトの需要（API換算）」と「組織内の分布（参考値）」を追加した

### 変更

- dashboard を刷新した（4 タブ構成・テーマ切替・列ソート・検索・判定フィルタ）
- メンバー一覧の採用規則を「対象月末に最も近いスナップショット」に変えた。過去の月を
  再実行すると採用ファイルが変わり、判定が変わることがある
- `doctor` は、対象月末の直後（7 日以内）のメンバー一覧を採用した場合に警告を出さなくなった

### 修正

- メンバー一覧が対象月に無い場合、対象月から最も遠いスナップショットが選ばれていた

## [1.0.0] - 2026-08-11

初回リリース。

### 追加

- シートコストの損益分岐分析（`analyze`）。「Standard + 従量課金」と「Premium」のコストを
  比較してシート変更を推奨する
- 出力は組織ごとに `reports/<組織名>/YYYY-MM/` へ 3 種類（`report.md`・`dashboard.html`・
  `recommendations.csv`）
- 速報モード（`analyze --preview`）。月の途中までのデータを月末ペースに換算して一次判断の
  ラベルを付ける
- 入力データの事前検査（`doctor`）
- 考察の自動執筆（`discuss` / `analyze --with-discussion`）
- 組織別レポートに他組織の情報が混ざらないことの機械的な検査
- 公開テキストの検査（`check-text`）
- マルチ組織。組織ごとに独立して分析し、複数組織を一括実行すると組織横断サマリも出力する
- 任意の `members-info.csv`（部署・チーム・職種・追加クレジット上限・備考）
- 前月からの変化のセクション
- スナップショット差分。月中の利用の伸び・停止と込み量の消化を検出する
- ワークスペースとプログラムの分離（`uv tool install` と `init` / `init-org`）
- macOS / Windows / Linux で動作確認済み

[1.9.1]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.9.1
[1.9.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.9.0
[1.8.1]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.8.1
[1.8.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.8.0
[1.7.2]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.7.2
[1.7.1]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.7.1
[1.7.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.7.0
[1.6.1]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.6.1
[1.6.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.6.0
[1.5.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.5.0
[1.4.6]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.4.6
[1.4.5]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.4.5
[1.4.4]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.4.4
[1.4.3]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.4.3
[1.4.2]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.4.2
[1.4.1]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.4.1
[1.4.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.4.0
[1.3.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.3.0
[1.2.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.2.0
[1.1.2]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.1.2
[1.1.1]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.1.1
[1.1.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.1.0
[1.0.0]: https://github.com/namikawa/claude-team-cost-optimizer/releases/tag/v1.0.0
