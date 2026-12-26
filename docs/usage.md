# 入力データの準備と月次運用

claude.ai からエクスポートした CSV を配置し、毎月の分析を回すための手順。
セットアップが済んでいる前提で書いてある。

コマンドはワークスペース（`input/` と `config.yaml` があるディレクトリ）のルートで実行する。
リポジトリを clone した開発環境では `uv run seat-analyzer ...` の形で呼ぶ。CSV とレポートを
ワークスペースの外に置いている場合は、その場所を `config.yaml` の `paths.input` /
`paths.output`（または `--input-dir` / `--output-dir`）で指す。

- 環境構築: [setup.md](./setup.md)
- レポートの読み方と判定の仕様: [reference.md](./reference.md)
- 考察の自動執筆と公開テキストの検査: [tooling.md](./tooling.md)

## 入力データの構成（複数組織対応）

組織ごとに `input/<組織名>/` を作り、その配下に
CSV を配置する。組織名はディレクトリ名がそのまま識別子になる（レポートの
タイトル・出力先に使われる）。通常は Team プランの 1 スペースが 1 組織に対応する。
複数のスペースを運用する組織は後述の入れ子レイアウトを使う。

```
input/
  <組織名A>/
    spend/            spend_YYYY-MM.csv        （必須）
    members/          members_YYYY-MM.csv      （必須）
    code-analytics/   cc_YYYY-MM.csv           （任意）
    members-info.csv                           （任意）
    github-cache/     prs-YYYY-MM.json         （collect が作る。手で編集しない）
    otel-cache/       otel-YYYY-MM.json        （collect が作る。手で編集しない）
  <組織名B>/
    ...
```

`members-info.csv` は部署・チーム・職種・備考・追加クレジット上限・GitHub ID をメール
アドレスに紐づける任意のマッピングファイル。組織ディレクトリ直下に置く手動メンテの
ファイル。カラムは email（必須）・部署・チーム・職種・追加クレジット上限・備考・
GitHub ID で、`email` 以外はすべて空欄でよい。組織階層は部署 > チームだが、部署と
チームは別軸として扱うためどちらか一方だけの記入でもよい。日本語ヘッダ
（email,部署,チーム,職種,追加クレジット上限,備考,GitHub ID）と英語ヘッダ
（email,department,team,role,credit limit,note,github login）のどちらも使える。置くと
レポートに部署列・チーム列・部署別サマリ・チーム別サマリ・備考・追加クレジット関連の
表示が追加され（データがある軸のみ）、無ければ従来どおり動作する。
兼務は部署・チームのセルを `;`（半角セミコロン）で区切って複数記載できる（例:
`基盤チーム; SREチーム`）。部署別・チーム別サマリでは兼務者を所属数で均等按分（1/n）
して計上するため、各サマリの縦合計は常に全体と一致する。
分析対象ユーザのうち `members-info.csv` に行が無い人がいると警告が出る（管理画面への
メンバー追加に追記が追従していないと部署別・チーム別サマリの人数が実態とズレるため）。
ファイル自体を置いていない組織では出ない。

`GitHub ID` の列は GitHub 分析を有効にした組織だけが使う（`seat-analyzer doctor` が
記入状況を検査する）。その組織の PR とコミットの行数を誰の実績として数えるかがこの列で
決まるため、GitHub の login をそのまま書く。空欄は未記入で、記入を促す警告が出る。
対象の GitHub Organization で開発しない人（PR も作らず、コミットもしない）は `なし` と
書いておくとその警告から外れる。自分で PR を作らず、他の人の PR にコミットする人も
login を書く。有効にしていない組織では列そのものが不要で、空欄のままでも何も起きない。

`members-info.csv` は固定名のほか、日付つき（例: `members-info-2026-07-16.csv`）でも
置ける。日付つきが1つでもあると固定名は無視し、対象月の月末以前で最新の日付のものを
採用する（月末以前に無ければ最古へフォールバックして強警告を出す）。管理画面で設定を
変えた日に日付つきで保存し直しておくと、対象月当時の設定でさかのぼって分析できる。
対象月内に日付つきが2つ以上あると、追加クレジット上限の変更（誰が $X→$Y になったか）を
「月中のメンバー変動」セクションに併記する。

雛形は以下のコマンドで作成できる（`input/<組織名>/{spend,members,code-analytics}/` と
`reports/<組織名>/`、およびヘッダ行だけの `input/<組織名>/members-info.csv` をまとめて作る。
複数指定可）:

```sh
seat-analyzer init-org <組織名>
```

組織が1つだけの場合も同じ構成にする。`input/spend/` のように組織ディレクトリを挟まず
直下に置いた形は受け付けず、移行手順を示してエラー終了する（手順は [setup.md](./setup.md) の
[トラブルシュート](./setup.md#トラブルシュート)）。組織名 `spend` と `summary` は予約されていて
使えない。

### 必須の列とカラム名の差異

CSV はヘッダを正規化してから、`config.yaml` の `columns.<種別>` のエイリアス表で正準の列名へ
対応づけて読む。種別ごとの必須の正準列は次のとおりで、どれかが見つからなければ、実ファイルの
ヘッダを示してエラーになる。

| 種別（`columns` のキー） | ファイル | 必須の正準列 |
|---|---|---|
| `spend` | `spend/` のスペンドレポート | `email`・`model`・`prompt_tokens`・`completion_tokens` |
| `members` | `members/` のメンバー一覧 | `email`・`seat_type` |
| `code_analytics` | `code-analytics/` の Claude Code 分析 | `email` |
| `members_info` | `members-info.csv` | `email` |

スペンドレポートのキャッシュ内訳の4列（`uncached_input_tokens`・`cache_read_tokens`・
`cache_write_5m_tokens`・`cache_write_1h_tokens`）は任意だが、4列のうち一部だけが見つかった
場合もエラーになる（4列とも無い CSV は、入力分を `prompt_tokens` 全量で計算する）。

データ行にヘッダより多い列がある CSV は、列の対応を決められないので、どの種別でもエラーに
なる（ヘッダとデータ行の列数を揃える）。

Claude Code 分析の LoC の列（`loc_with_cc`）は任意だが、見つからない場合は実ファイルのヘッダを
示して警告する（このときレポートに LoC は出ない）。

ヘッダの正規化は、前後の空白を除いて小文字にし、`_` と `-` を空白に置き換え、連続する空白を
1つにまとめる。エイリアス表に挙げた名前のほか、正準の列名そのもの（`prompt_tokens` なら
`prompt tokens`）も照合の対象になる。

claude.ai の CSV の列名が変わって読めなくなったときは、ワークスペースの `config.yaml` の
`columns.<種別>.<正準列>` にエイリアスを足すと、プログラムの更新を待たずに吸収できる。上書き
ファイルにリストを書くと既定のリストを丸ごと置き換える（[上書きの規則](./reference.md#設定キーと既定値)）
ので、足すときは既定のエイリアスも並べる。既定のエイリアスの一覧は既定設定ファイル
（[default-config.yaml](../src/seat_analyzer/default-config.yaml)）の `columns` が正。

```yaml
columns:
  spend:
    model: ["model", "model name", "<新しい列名>"]
```

書いたリストは、プログラムの更新で届く既定のエイリアスに追従しなくなる。新しい列名に対応した
版へ更新したら、その行は消してよい。

## 複数の Team スペースを運用する組織（入れ子レイアウト）

1 つの組織に主スペースと副スペースがある場合、入力をスペースごとに分ける。
`members-info.csv`（日付つきも）と `github-cache/`・`otel-cache/` は組織直下に置く。

```
input/
  <組織名>/
    main/
      spend/
      members/
      code-analytics/
    second/
      spend/
      members/
      code-analytics/
    members-info.csv
    members-info-YYYY-MM-DD.csv
    github-cache/
    otel-cache/       otel-YYYY-MM.json
```

新しい組織の雛形は `seat-analyzer init-org <組織名> --workspaces main,second` で作れる。
従来レイアウトのデータが既にある組織ではこのコマンドは止まる。workspace 名には
`main` / `second` のような一般名を使い、Team 側の表示名は `label` に書く。

`config.yaml` の `organizations.<組織名>.workspaces` に各ディレクトリを登録する。
組織直下には必要に応じて `secondary_breakeven_usd` を書く。

```yaml
organizations:
  <組織名>:
    secondary_breakeven_usd: 125
    workspaces:
      main:
        primary: true
        label: 主スペース
      second:
        label: 副スペース
        fixed_seat: premium
        credit_limit_default_usd: 0
        evaluation_months: 2
```

`primary` は主の印で、ちょうど 1 つに付ける。`label` は成果物に出す表示名。
`fixed_seat` は副スペースで払い出すシート種別が運用方針で固定されているときに書く。
その workspace のアカウントはシートの判定と追加クレジットの提案の対象外になる。
`credit_limit_default_usd` は副アカウントの追加クレジット上限の既定、
`evaluation_months` は払い出し判定と継続判定に必要な連続月数（省略時は
`decision.hysteresis_months`）。連続月数は暦で連続し全月そろった月だけを数え、欠月・部分月で
途切れる。組織直下の `secondary_breakeven_usd` は副の損益分岐の設定で、
省略時は副の `fixed_seat` の価格を使う。workspace が 1 つの組織には `fixed_seat` を書かない。

スペンドレポート・メンバー一覧・code-analytics は、エクスポート元のスペースの
同名ディレクトリへ置く。code-analytics は主と副で同じ名前のファイルになることがあるため、
配置先を取り違えない。組織直下の `spend/` と workspace 配下の `spend/` が共存すると混在
レイアウトとして止まる。

対象月以前に spend が無い workspace は未開始として飛ばす。開始後に対象月の spend が無い場合は
正式分析を止める。利用が無くエクスポートしなかった月は
`analyze --allow-missing-workspace <名前>` で需要 0 として続行できる。速報ではこの指定は使えず、
始まっている全 workspace に対象月の spend が必要。`doctor` はレイアウトの混在、設定と
ディレクトリの不一致、主の設定、workspace ごとの入力、主に居ない副のアカウント、
members-info の未登録・読み取り失敗を検査する。`doctor` も未開始の workspace は検査せず、
警告して飛ばす。

### 既存の組織を複数スペースの構成へ移す

1. `input/<組織名>/main/` を作り、`spend/`・`members/`・`code-analytics/` をその下へ移す。
   `members-info.csv`（日付つきも）と `github-cache/`・`otel-cache/` は組織直下に残す。
   従来レイアウトのデータがある組織には `init-org --workspaces` を使えないので手で移す。
2. `config.yaml` の `organizations.<組織名>.workspaces` に、まず主の `main` だけを登録し、
   `primary: true` を付ける。
3. `seat-analyzer doctor --org <組織名>` で構造の検査が通ることを確かめる。
4. 移行前の最終月の `reports/<組織名>/<月>/` を別の場所へ複製し、同じ版のツールで
   `seat-analyzer analyze --org <組織名> --month <月>` を実行して複製と差分が無いことを確かめる。
   workspace が 1 つの間は従来レイアウトとバイト一致し、記入済みの考察も引き継ぐ。
5. `input/<組織名>/second/{spend,members,code-analytics}/` を作り、config に副を登録する。
   `label`・`fixed_seat`・`credit_limit_default_usd` と、必要なら `evaluation_months` を書く。
6. 副のエクスポートを副のディレクトリへ置く。`reports/<組織名>/` はそのまま使う。

## 月次運用手順（毎月月初・組織ごとに実施）

> ⚠️ スペンドレポートは90日より前に遡れません。毎月必ずエクスポートしてください。

1〜3 のエクスポートと配置は、`claude_export` を設定した組織では
`seat-analyzer collect --source claude` で行える（下の「claude.ai からの CSV 取得」）。

1. スペンドレポート（必須） — Owner / Primary Owner のみ
   - claude.ai 左下のイニシャル → Settings > Analytics（対象組織の workspace で）
   - 「How much is Claude costing?」セクション → Export spend report
   - 期間は Custom で対象月の1日から末日までを指定する（通常の月次運用では前月）
   - ダウンロードした CSV をそのままのファイル名で `input/<組織名>/spend/` に置く
     （従来レイアウトの場合。入れ子レイアウトでは `input/<組織名>/<workspace名>/spend/`）
2. メンバー一覧（必須）
   - 管理画面のメンバー管理からエクスポート（email とシート種別を含むもの）
   - そのまま `input/<組織名>/members/` に置く
     （従来レイアウトの場合。入れ子レイアウトでは `input/<組織名>/<workspace名>/members/`）
   - エクスポートが無い場合は `email,seat_type` の2列 CSV（ファイル名に YYYY-MM を含める）を手動作成でも可
3. Claude Code 分析（任意・活用度分析用）
   - https://claude.ai/analytics/claude-code → Leaderboard → Export all users
   - そのまま `input/<組織名>/code-analytics/` に置く
     （従来レイアウトの場合。入れ子レイアウトでは `input/<組織名>/<workspace名>/code-analytics/`）
   - 月の途中でエクスポートしたときは、ファイル名の終了日をエクスポートした日に書き換えて置く
     （終了日はスナップショットの時点として使われる）

ファイル名の解釈ルール（上記の Claude Code 分析の終了日を除き、リネーム不要）:

- 期間付き（`...-2026-06-01-to-2026-06-30.csv`、アンダースコア区切りも可）は開始月を対象月とする。
  月をまたぐ期間のエクスポートはエラーになるため、月単位でエクスポートすること
- 日付のみ（`members-...-2026-07-05.csv`）はエクスポート日の月のスナップショットとして扱う
- 同一月にファイルが複数ある場合、期間が包含関係なら広い方を自動採用し、警告を表示する。
  判断できない場合はエラー
- members は月ではなくファイル単位で、対象月の末日に最も近いスナップショットを採用する。
  月末までのデータは翌月の最初の営業日に取得することが多く、対象月末時点のシート構成は
  翌月初のファイルに入っているため（末日から8日以上離れたファイルしか無い場合は、当時の
  構成と異なる可能性が高い旨の警告を出す）。どのファイルを採用したかにかかわらず、月中の
  メンバー変動の検出には対象月内のスナップショットを使う。採用は実行時点で置いてある
  ファイルから選ぶため、過去の月を再実行すると採用ファイルが変わり、判定が変わることがある。
  加入・シート変更の検出に過去の members のスナップショットを使うので残しておく
  （v1 では判定窓の始まり以前のものも必要）。
- ファイル名の期間が暦日数に満たないスペンドレポートは部分月として扱い、通常分析に使うと警告が
  出る（速報モードを案内）。既定の v2 では対象月が部分月なら判定を保留し、過去の部分月は
  完全月に数えない。欠月より前の月は判定の履歴に入らない。v1 では部分月が判定窓（対象月から
  暦で遡る `decision.hysteresis_months` か月）に入るあいだは変更推奨を出さず、欠月・副スペースの
  欠け・判定窓のあいだの加入やシート変更でも、推奨が現シートと違う人は
  「要観察（データ蓄積待ち）」になる。期間の無い命名（日付のみ・月のみ）は全月として扱う
  （条件の詳細は reference.md の [判定ロジック概要](./reference.md#判定ロジック概要)を参照）。

4. 入力データの検査（任意）

   分析の前に、配置した CSV に不足や不整合がないかを確認できる。

   ```sh
   seat-analyzer doctor                           # 全組織を検査（最新月）
   seat-analyzer doctor --org <組織名> --month YYYY-MM
   seat-analyzer doctor --format json             # 機械可読な構造化 issue
   ```

   スペンドレポートとメンバー一覧では、対象月の欠損・部分月・判定に使う過去月の欠月・
   単価表に無いモデル・公式の料金表と照合していないモデル・数値として読めない値・
   メンバー一覧との突き合わせ不整合（spend にいるが members にいない、シート種別が判別できない、
   未割当なのに利用実績がある）を検出する。メンバー一覧が対象月のものでない場合も警告するが、
   対象月末の直後（7日以内）のスナップショットを採用したときは出さない（月末までのデータを
   翌月初に取得する通常の運用経路のため）。分析を止めるべき問題（error）があれば終了コード 1 を
   返し、警告だけなら 0 を返す。
   レポートは書き換えず、判定にも影響しない読み取り専用の検査。
   複数スペースの組織では構造・workspace ごとの入力・人（主に居ない副のアカウント）も
   検査する。両レイアウトで members-info の未登録と読めないファイルも検査する。

   `otel` を設定した組織では、対象月のキャッシュと全月の spend がそろうと、
   OpenTelemetry に届いている割合も検査する。条件と警告の詳細は
   [届いている割合の検査（doctor）](./reference.md#届いている割合の検査doctor)を参照。

5. 分析実行

   ```sh
   seat-analyzer analyze                          # 全組織を一括分析（最新月）
   seat-analyzer analyze --month YYYY-MM          # 月を指定
   seat-analyzer analyze --org <組織名>           # 特定組織のみ（複数指定可）
   seat-analyzer analyze --with-discussion        # 考察の執筆まで行う（tooling.md）
   seat-analyzer analyze --decision-version v1    # 従来の V1 判定で分析する
   ```

   リポジトリを clone している場合は、Claude Code から `/seat-analysis` を実行すると、
   分析に加えて警告の検証と考察の執筆までを対話的に行える。

   既定は V2 判定で分析し、report・details・dashboard・recommendations に結論と理由を出し、
   組織横断サマリの変更推奨の件数と削減見込みもその結論から数える。根拠の `decision-evidence`
   も出力する（usage-summary は版によらず同じ）。版は `--decision-version` の明示指定 >
   `config.yaml > decision.version` > 既定の v2。`--decision-version v1` か `decision.version: v1` で
   従来の V1 判定になり、decision-evidence を書かない。
   速報モード（`--preview`）は V2 判定を行わないため、このオプションと併用できない。
   考察を記入済みの月を別の版で再生成すると、考察は書き換わらずに引き継がれる。判定が変わった
   月は `discuss --force` で書き直すか、手で直す。
   列の意味は reference.md の [decision-evidence の列](./reference.md#decision-evidence-の列v2-判定)、
   切り替え時の手順は [判定の版と移行](./reference.md#判定の版と移行) を参照

6. 対象組織の担当者向けの資料が `reports/<組織名>/YYYY-MM/` に生成される。ファイル名は
   `{種別}-{YYYYMM}-{組織名}.{拡張子}` で、共有でフォルダの外へ出しても
   どの組織のいつの分析かが分かる（例: `report-202607-<組織名>.md`）
   - `report-YYYYMM-<組織名>.md` — サマリ + 前月からの変化 + 追加クレジットの付与候補と設定確認 + シート変更推奨 + 注意事項 + データ検証・警告 + 考察
   - `details-YYYYMM-<組織名>.md` — 利用状況、月中の推移、API 換算需要と実課金の差の分布などの
     詳細資料（感度分析は v1 のときだけ）
   - `dashboard-YYYYMM-<組織名>.html` — 対象組織の担当者向けダッシュボード（自己完結 HTML）
   - `recommendations-YYYYMM-<組織名>.csv` — スプレッドシート二次加工用（列の意味は reference.md の [recommendations の列](./reference.md#recommendations-の列)）
   - `usage-summary-YYYYMM-<組織名>.csv` — ユーザ単位の product 利用特徴量（全 product と Claude Code の需要・リクエスト数など。確定できない値は空欄）
   - `decision-evidence-YYYYMM-<組織名>.csv` — V2 判定の根拠（判定の版が v2 のとき＝既定。v1 の実行では出力しない）
   - `github-summary-YYYYMM-<組織名>.csv` — GitHub のマージ済み PR 数・lead time・コミット単位の
     行数の参考値（GitHub 分析を有効にした組織で、対象月のキャッシュとリポジトリ一覧が
     利用できる場合。dashboard には掲載しない）

   以下では種別名（report / details / dashboard …）で呼ぶ。

   report はアクションと考察を読むための短い文書で、ユーザ単位の数値は details と
   dashboard が持つ。details は dashboard と同じ数値の Markdown 版で、
   考察の執筆（`discuss`）へ渡す資料も兼ねる

   details / dashboard には「詳細利用状況」として、ユーザごとの input/output
   トークン量、モデル利用割合（トークン量基準）、LoC（code-analytics がある場合）を
   出力する。input トークンはキャッシュ読取分を含むため実入力量より大きく見えることがある

   その直後の「組織内の分布（参考値）」は、個々のユーザの数値が組織の中でどの位置に
   あるかを読むための統計量（n・平均・中央値・標準偏差・p25/p75/p90・最大）。母集団は
   シート未割当を除く分析対象ユーザで、利用ゼロのユーザも含む。表示専用でシートの判定には
   使わない。平均は少数の大口利用に引かれるため「平均以下＝低活用」とは読めない点に注意する

   複数組織を一括分析した場合は `reports/summary/YYYY-MM.md` に組織横断サマリ
   （組織別のシート費用・削減見込みと合計）も生成される。運用者本人が読む資料。

   `config.yaml` に `adoption:` の `enabled: true` を書くと、正式分析のたびに人 × 月の表
   `reports/summary/adoption-people-YYYYMM-<組織名>.csv`・チーム × 月の表
   `reports/summary/adoption-teams-YYYYMM-<組織名>.csv`・レポート
   `reports/summary/adoption-report-YYYYMM-<組織名>.html` の3つも開発責任者向けに生成される
   （既定は無効。1組織だけの実行でも書き、速報モードでは書かない。GitHub 分析を
   有効にしていない組織でも書き、GitHub の列は空欄になる）。
   人 × 月の表は全製品と主製品（既定では Claude Code）の需要・リクエスト数、Claude Code が
   加えた行と、GitHub の PR・コミット単位の行数を、対象月までの入力がある月について、
   1人の1か月を1行に並べた参考値で、チーム × 月の表はそれを組織全体・部署・チームごとの
   1か月へ畳んだもの。
   レポートは2つの表を、組織全体・チーム・部署の月ごとの変化として読める1枚の HTML に
   したもので、利用率は主製品（既定では Claude Code）を使った人とどれかの製品を使った人の
   割合を並べる。
   横断サマリと活用資料は担当者向けの共有物から外し、`reports/summary/` はフォルダごと共有しない
   （列と節の意味は reference.md の
   [adoption-people の列](./reference.md#adoption-people-の列人--月の表)・
   [adoption-teams の列](./reference.md#adoption-teams-の列チーム--月の表)・
   [adoption-report](./reference.md#adoption-reportレポート)）

   OpenTelemetry を設定した組織では、人 × 月の表とチーム × 月の表に、OpenTelemetry の
   月の状態と、キャッシュから数えた使い方の値が入る。レポートにも OpenTelemetry の
   使い方の指標の行と図が入る。

   人 × 月の表の `outside_org` とレポートの「!」は、Claude Code が加えた行が一定以上あるのに
   対象の GitHub Organization にコミットもマージ PR も無い月を、本人に確かめるきっかけとして
   示す参考値。確かめて別の Organization の業務と分かった人は members-info の GitHub ID を
   `なし` にする（詳細は [adoption-people の列](./reference.md#adoption-people-の列人--月の表)）。

   ファイル名の規則を変える前に生成した成果物（`report.md` 等）は自動で改名も削除も
   しない。再生成すると新旧が併存するので、旧名の整理は必要に応じて手で行う。
   記入済みの「## 考察」は旧名のレポートからも引き継がれる

## GitHub の PR メタデータの収集（有効にした組織のみ）

GitHub 分析は組織ごとの opt-in で、`config.yaml` の
`organizations.<組織名>.github_org` に GitHub の Organization 名を書いた組織だけが
対象になる（書き方は [reference.md](./reference.md) の GitHub 分析の有効化）。
設定していない組織でこのコマンドを実行すると、設定の場所を示して終了コード 1 を返す。

```sh
seat-analyzer collect --org <組織名> --source github --month YYYY-MM
```

対象月に merge された PR のメタデータを `input/<組織名>/github-cache/prs-YYYY-MM.json`
へ保存する。行数の集計は前の月のキャッシュも読むので、分析する月と、その前の
`github.commit_lookback_months` か月ぶんを月を変えて順に収集する。複数の月を分析するなら、
最も古い分析月の前の月ぶんも必要になる。人 × 月の表とチーム × 月の表（adoption-people・
adoption-teams）は、直前の月のキャッシュが無いかコミットを持たない月の行数を空欄にするので、
行数を最初の月から出したい場合は、その前の月のキャッシュも収集しておく。

- 保存するのは repository 名・PR 番号・作成者・作成日時・merge 日時・追加行数・
  削除行数・draft かどうかと、PR に含まれるコミットの SHA・作者の login とメール・
  追加行数・削除行数・日時・マージコミットかどうか、PR のマージで作られたコミットの
  SHA だけ。title・本文・レビュー本文・変更ファイル・diff・コミットメッセージ・作者の
  名前・ブランチ名・コードは取得も保存もしない（項目の一覧は [reference.md](./reference.md)
  の「github-cache（collect が作るキャッシュ）」）
- 以前の版で作ったキャッシュ（形式 1）は、次にその月を収集したときに、その月の全期間を
  取り直して新しい形式で保存する
- PR と一緒に、そのとき参照できた repository の一覧（fork / template を除いた名前と、
  除いた件数）も保存する。アーカイブ済みの repository は除かない。分析はこの一覧を読む
  ので、`analyze` は `gh` もネットワークも呼ばない
- 収集し直すと、一覧はそのときのものに置き換わる。名前が変わった・削除された repository の
  PR は数えられなくなるので、全期間を取り終えた月は、理由がなければ収集し直さない
- GitHub 側の情報は参照するだけで変更しない（読み取りの API しか呼ばない）
- 認証は GitHub CLI（`gh`）に委ねる。事前に `seat-analyzer doctor` で認証・権限・
  利用上限を確認できる
- GitHub 側の一時的なエラー（HTTP 502 など）や応答の時間切れは、少し待って1ページの
  件数を減らし、同じ位置から数回まで読み直す。本文が JSON でない応答も再試行する
- 取得中は問い合わせを始めた期間を1行ずつ表示する。PR の多い Organization では
  1か月分の収集に数十分かかることがある
- API の利用上限や、再試行しても解消しないエラーで止まった場合は、それまでに読み切れた
  期間を保存して終了コード 1 を返す。時間をおいて同じコマンドを実行すると続きから収集する
- 対象月がまだ終わっていない場合、期間の終わりから1日が過ぎていない部分は次回の実行でも
  取り直す（検索の反映遅れで日付境界の PR を取りこぼさないため）。同じ PR は何度取っても
  1件にまとまる
- 収集したキャッシュは `analyze` の判定と report などの成果物には影響しない。参考値の成果物
  `github-summary` と、`adoption.enabled` を有効にしたときの人 × 月の表・チーム × 月の表・
  レポートの材料になる（列の意味は [reference.md](./reference.md)）

## claude.ai からの CSV 取得（有効にした組織のみ）

月次運用手順の 1〜3（スペンドレポート・メンバー一覧・Claude Code 分析のエクスポートと
配置）をコマンドで行える。`config.yaml` に `claude_export` を書いた組織（スペース）だけが
対象で、初回の設定（専用の Chrome プロファイル・拡張機能の読み込み・組織の UUID の確認）は
[setup.md](./setup.md) の「claude.ai からの CSV 取得を設定する」で行う。設定していない
状態でこのコマンドを実行すると、設定の場所を示して終了コード 1 を返す。

```sh
seat-analyzer collect --source claude                    # 当月モード（設定した全組織）
seat-analyzer collect --source claude --month YYYY-MM    # 前月を指定すると前月モード
seat-analyzer collect --source claude --dry-run          # 計画の表示だけ（ブラウザを起動しない）
```

ツールが対応するのは当月と前月の 2 つのモードだけで、それ以外の月を指定するとエラーになる。
それより前の月は従来どおり手動でダウンロードして置く。
当月は実行機のローカル日付で決まる。

claude.ai の期間は UTC 基準なので、UTC の日付が対象に追いつくまでは取得しない。当月モードは
UTC で当月の 2 日 0:00 以降、前月モードは UTC で当月の 1 日 0:00 以降に取得できる
（日本時間では当月は 2 日 9:00 以降、前月は 1 日 9:00 以降）。それより前は Chrome を起動せず、
取得できる時刻を表示する。UTC より西のタイムゾーンで月末の夜に実行し、UTC が先に翌月へ
進んでいる場合も取得しない。当月分は実行機の日付が翌月になってから前月モードで取得し、
前月分は手動でダウンロードして置く。これらの理由で取得しない場合、`--month` を省略した実行は
標準出力に理由を表示して終了コード 0、指定した実行は標準エラーに表示して終了コード 1 を返す。

| モード | 指定 | 支出レポート | Claude Code analytics | メンバー一覧 |
|---|---|---|---|---|
| 当月 | `--month` を省略するか当月を指定 | 「今月」 | 表示中の月（ファイル名の終了日を取得日にして置く） | 取得した日のスナップショット |
| 前月 | `--month` に前月を指定 | 「先月」 | 表示を 1 か月戻した月（元のファイル名のまま） | 取得した日のスナップショット |

運用例:

- 週次: 当月モードで取得する。速報（`--preview`）と月中の推移の材料になる
- 月初: 前月モードで前月分を取得し、正式分析に使う

macOS では、この週次と月初の取得を launchd で定期実行する雛形がある
（[setup.md の「定期実行を設定する（macOS・任意）」](./setup.md#定期実行を設定するmacos任意)）。

どこに何が置かれるか:

- 配置先は `input/<組織名>/{members,spend,code-analytics}/`（入れ子レイアウトでは
  `input/<組織名>/<workspace名>/` の下）。ファイル名はダウンロードしたときのままなので、
  期間や日付の解釈は手動で置いた場合と同じ
- 例外として、当月モードの Claude Code analytics はファイル名の終了日を取得日（メンバー一覧の
  ファイル名と同じ UTC の日付）にして置く（例: 2026-10-10 に取得したら
  `claude_code_team_2026_10_01_to_2026_10_10.csv`）。claude.ai のエクスポートは部分月でも
  終了日が月末日の名前で届くが、分析はこの終了日をスナップショットの時点に使うため。月末日の
  名前のままでは週次の取得が同じ名前で上書きし、それまでの時点が残らない。名前を変えたときは
  「配置:」の行にその旨を添える。前月モードは元のファイル名のまま置く
- 同じ名前のファイルは上書きする（同じ日の再取得は新しいスナップショットになる）
- 配置の前に、種別ごとの必須の列・ファイル名の組織 UUID（メンバー一覧と支出レポート）・
  ファイル名の期間が対象の組織と対象月に合うかを確かめ、合わないファイルは配置しない。
  組織ディレクトリが無い組織にも配置しない（`init-org` で作る）

プロファイルごとに Chrome を 1 つずつ順に起動し、取得が終わると Chrome を終了させる。
起動前にダウンロード先と同梱の拡張機能の読み込み・有効状態を確かめ、準備が済んでいなければ
そのプロファイルは起動せずに `--setup` と `--finish-setup` を案内する（`--check-login`・
`--login`・`--list-orgs` も同じ）。
同じプロファイルの取得は同時に 1 つだけで、別の実行が使っている間は止まる。
Chrome の実行ページ（seat-analyzer export）に進み具合が表示され、コマンドにも組織と種別
ごとの途中経過が出る。最後に 1 件ずつ「配置: <パス>」か「失敗: <組織> <種別> <理由>
（<パス>）」を表示し、1 件でも失敗があれば終了コード 1 を返す。取得中にログインや外部
セキュリティ検証の確認が要るときは、実行ページに「要操作」が出る（途中経過が 1 分止まると
コマンドもブラウザの確認を促す）。人がブラウザで済ませれば取得は続く。

失敗したとき:

- CSV のダウンロードの開始を120秒以内に確認できなければ `download did not start` と記録し、
  作業用のタブを開き直して残りの種別と組織の取得を続ける。Claude Code の CSV は、始まらなかった
  ときに開き直したタブで1回取り直し、取り直したときは取り直しの結果（成否と理由）だけを記録する
  （取り直しても始まらなかった後は、その実行のほかの組織では取り直さない）。取得を始めた後に最初に
  始まったダウンロードが、claude.ai のページが作ったもの（URL が `blob:https://claude.ai/` で始まる）
  でなかったか、開始時刻を読めなかったときは、そのダウンロードを受け取らず、その種別を失敗にする。
  取得済みの CSV は通常どおり検証・配置する。未取得分は、同じプロファイルの専用 Chrome が終了した
  ことを確認し、元の対象月と組織を指定して取り直す。
  [未取得の CSV を取り直す](./setup.md#未取得の-csv-を取り直す)
- ダウンロード済みでも配置に失敗したファイルは staging（既定 `~/.seat-analyzer/exports/<run_id>/`）に残る。
  表示された理由とパスで中身を確かめる（理由の読み方は [setup.md](./setup.md) の
  トラブル）
- コマンドが実行結果の到着を待っている間に時間切れになったときは Chrome を終了させない。ブラウザの表示を確認し、取得が終わったら
  `seat-analyzer collect --source claude --import <run_id>` で検証と配置だけをやり直す
  （ブラウザは起動しない。検証はその実行の対象月で行う）。実行ページが開かないときは
  [setup.md](./setup.md) のトラブルを参照する
- 手動でダウンロードして置く運用はいつでも使える

オプション:

- `--org <組織名>`（複数指定可）: 取得する組織を絞る（省略時は設定した全組織）
- `--profile <プロファイル名>`: 使うプロファイルで絞る
- `--keep-browser`: 取得の後も Chrome を終了させない（実行ページのログを確かめたいとき）
- `--timeout <分>`: 取得を待つ上限（省略時は `claude_export.timeout_minutes`、既定 15 分）
- `--import <run_id>`: staging に残った実行の検証と配置だけをやり直す（単独で使う）
- `--check-login [<プロファイル名>]`: ログインセッションの状態を確かめる（下記。
  `--timeout`・`--keep-browser` のほかとは併用できない）

staging の実行ディレクトリは配置の後は使わない。ツールは自動では消さないので、不要に
なれば `<staging>/<run_id>` ごと削除してよい。

### ログインセッションの確認（--check-login）

専用プロファイルのログインは数週間ごとに切れる（メールのワンタイムコードでログインし直す）。
取得を定期実行（日次・週次）するときに切れる前に気づけるよう、確認だけを行える。

```sh
seat-analyzer collect --source claude --check-login          # claude_export を設定した全プロファイル
seat-analyzer collect --source claude --check-login <名前>   # 1 つのプロファイル（設定に無くてもよい）
```

プロファイルごとに順に Chrome を起動して claude.ai を開き、API を 1 つ読めるか（参加している
組織の一覧）と、ログインの Cookie の期限を確かめて 1 行ずつ表示する。ログイン画面や外部
セキュリティ検証が出ても人の操作は待たず、見えたままを判定する。確認が終わると Chrome を
終了させる（`--keep-browser` で残せる）。

表示例（2027-01-01 17:00 に確認した場合）:

```text
profile corp: 有効（API の読み取り OK・Cookie の期限 2027-01-15 17:00 まであと 14 日）
profile corp: 期限間近（API の読み取り OK・Cookie の期限 2027-01-03 17:00 まであと 2 日）。collect --source claude --login corp でログインし直してください
profile corp: 無効（ログイン画面が表示された）。collect --source claude --login corp でログインし直してください
profile corp: 不明（セキュリティ検証が表示された）。collect --source claude --check-login corp --keep-browser で再確認し、ブラウザの表示を確認してください
```

| 状態 | 意味 | 対応 |
|---|---|---|
| 有効 | API を読めて、Cookie の期限まで `claude_export.login_warning_days`（既定 3）日以上ある | 不要 |
| 期限間近 | API は読めるが、Cookie の期限までの日数が `login_warning_days` を下回る | `--login` でログインし直す |
| 無効 | ログイン画面が表示された、または API の読み取りが HTTP 401 | `--login` でログインし直す |
| 不明 | 外部セキュリティ検証が表示された・ページの状態を読めなかった・API の読み取りに失敗した（401 以外）・Cookie が無いか、その期限が分からない | `--check-login <名前> --keep-browser` で再確認し、残した Chrome の表示を確かめる（`--login` はセッションの Cookie を消すので、確かめるだけなら使わない） |

Cookie の期限は上限の目安で、サーバー側のセッションがそれより先に切れることがある。その
ため API を実際に読めるかを併せて見て、読めなければ Cookie の期限によらず有効にしない
（判定の順序は [reference.md](./reference.md) の「ログインセッションの判定」）。

終了コードは、確かめた全プロファイルが有効のときだけ 0。期限間近・無効・不明のほか、
時間切れ（`--timeout`。省略時は `claude_export.timeout_minutes`）や、設定が済んでいない、
拡張機能が使えない、または別の実行が使用中のプロファイルが 1 つでもあれば 1。定期実行
（cron・launchd など）から呼び、終了コード 1 を通知につなげる使い方を想定している。macOS 向けには
`examples/launchd/` に定期実行と通知の雛形がある
（[setup.md の「定期実行を設定する（macOS・任意）」](./setup.md#定期実行を設定するmacos任意)）。

`login_warning_days` は「確認の間隔 + 気づいてから対応するまでの猶予」で決める。日次で
確かめるなら既定の 3、週次なら 10 などにする（週 1 回の確認 + 対応の猶予 3 日。
`config.yaml` の `claude_export` に書く）。

通常の取得でも、配置の結果の後（Chrome を終了させる前）に Cookie の期限を 1 行添える。
期限間近なら `--login` の案内も添える。この行は取得の終了コードに影響しない（取得できた
こと自体がセッションの有効な証拠なので、API は読まない）。

```text
  ログインの Cookie の期限: 2027-01-15 17:00（あと 14 日）
```

Cookie が見つからないときや期限が分からないときは `ログインの Cookie の期限: 不明（<理由>）`
と出る。これも取得の終了コードには影響しない。

`--login <名前>` を実行すると、ブラウザに実行ページが開く。「ログインし直す」を押すと、その
プロファイルのセッションの Cookie を消してからログイン画面を開く。押すまでは何も消さない。
有効なセッションのままログイン画面を開くとアプリへ戻されるため、期限の前でも先に消して
ログインし直せるようにしている（消すのはセッションの Cookie だけで、組織の切替などに使う
他の Cookie は残す）。ログインしたら Chrome を閉じる。次回の取得から有効になる。

## 請求書の領収書の取得（有効にした組織のみ）

`seat-analyzer collect --source receipt` は、管理画面の請求のページにある請求書ごとの
領収書（PDF）を、指定したフォルダへ置く。領収書は分析用の `input/` と分けて管理する。

CSV の取得と同じ `claude_export` の設定と専用の Chrome プロファイルを使う。初回の設定は
[setup.md](./setup.md#claudeai-からの-csv-取得を設定する任意) を参照。既に使っている
プロファイルでは、領収書のページからの自動ダウンロードを許可するために
`seat-analyzer collect --source claude --finish-setup <名前>` を 1 回やり直す。

```sh
seat-analyzer collect --source receipt --month 2026-11 --output-dir /path/to/receipts
seat-analyzer collect --source receipt --date 2026-11-18 --org example --output-dir /path/to/receipts
seat-analyzer collect --source receipt --month 2026-11 --output-dir /path/to/receipts --dry-run
```

`--output-dir` は必須。保存先が無ければ配置のときに作る。`--dry-run` では対象・期間・
保存先を表示する。請求書が期間に入るかは、表の各行で日付として読める最も左のセル
（請求の日付）で決める。右に支払期限などの日付が並んでいても、判定に使うのは請求の
日付だけ。指定できるのは当月までの月、または今日までの日。過去の月も、請求のページの
表に載っていれば取得できる。

保存する名前は `<日付>_<組織>[-<workspace>]_<元のファイル名>`。保存先に同じ名前が
あれば、そのファイルを保って「取得済み」と表示する。表示例は次のとおり。

```text
期間: 2026-11-01〜2026-11-30
保存先: /path/to/receipts
profile corp: 領収書
  Chrome を起動しました（run_id corp-receipts-20261203-101500）。進み具合はブラウザの実行ページにも表示されます
  example: 請求書 24 行・期間内 2 件（取得 2・失敗 0）
  example2/main: 請求書 12 行・期間内 0 件（取得 0・失敗 0）
  配置: 2026-11-18 example → 2026-11-18_example_Receipt-0000-0000-0000.pdf
  取得済み: 2026-11-02 example → 2026-11-02_example_Receipt-0000-0000-0001.pdf
  対象なし: example2/main（期間に請求書がありません）
  配置 1 件・取得済み 1 件・失敗 0 件
  ログインの Cookie の期限: 2026-12-17 17:00（あと 14 日）
  Chrome を終了しました
```

すべてのスペースと領収書が成功したときは終了コード 0、取得や配置に失敗があれば 1。
「取得済み」と「対象なし」も成功に含む。未払いなどで領収書が無い請求書は、その 1 件を
失敗として表示する。取得する PDF は領収書のみ。請求書そのものの PDF と定期実行の雛形への
組み込みは対象外。

時間切れや打ち切りが起きたときは、ブラウザの表示を確認し、Chrome を閉じてから取り直す。
置き終えた領収書は「取得済み」になる。実機での確認は日本語表示で行った。英語表示の
表記にも対応するが、実機では未検証。設定・オプション・失敗の理由は
[reference.md](./reference.md#請求書の領収書の取得collect---source-receipt) を参照。

## OpenTelemetry の集計の取得（有効にした組織のみ）

`organizations.<組織名>.otel` を設定した組織の1か月を BigQuery から取得する。
設定手順は [setup.md](./setup.md) の「OpenTelemetry の取得を設定する」を参照。
取得元は Cloud Logging のシンクの形のイベント表だけで、メトリクスの表は読まない。

```bash
seat-analyzer collect --source otel --org org-a --month 2026-10 --dry-run
seat-analyzer collect --source otel --org org-a --month 2026-10
```

`--org` は1つ、`--month` は必須。取得できるのは翌月の2日（UTC）以降で、終わっていない月は
保存しない。`--dry-run` は始まっている月なら使え、表の定義の確認と読み取り量の見積もりを
表示して終わる（「（--dry-run のため取得していません）」を添え、保存しない）。

保存先は `input/org-a/otel-cache/otel-2026-10.json`。同じ月を再取得すると置き換える。
複数スペースの組織でも組織直下に置く。キャッシュは手で編集しない。

月次の正式分析の前に対象月の集計を取得しておく。取得していない月の OpenTelemetry の値は
空欄になり、`adoption.enabled` を有効にした正式分析で、対象月の spend が全月と確かめ
られる場合は、対象月の取得を案内する通知が出る。

表示の例（組織名・件数・読み取り量は合成値）:

```text
org-a 2026-10: 表の定義を確認しました（表に無い属性: permission_mode, tool_source）
org-a 2026-10: 読み取り量の見積もり 327.8 MiB（上限 1.9 GiB）
org-a 2026-10: 2 人・イベントの行 10 件・セッションの行 2 件 → input/org-a/otel-cache/otel-2026-10.json
  集計しなかったイベント: organization.id が空 3 件・別の組織 5 件・メールアドレスが空 2 件
```

表に無い任意属性がなければ1行目の括弧は出ない。集計したイベントが無く、除外だけがある
場合は、`organization_ids` と利用者のメールアドレスの属性を確かめる案内が出る。
集計名と区分、失敗の種類は [reference.md](./reference.md) の「OpenTelemetry の取得」を参照。

読み取り量は MiB・GiB（1024の累乗）で表示する。見積もりが `otel.maximum_bytes_billed`
（既定は 2000000000 byte）を超えれば実行せず、`--dry-run` でも終了コード1になる。
実行時にも同じ上限を渡す。問い合わせのたびに BigQuery の課金が生じうるので、定期実行には
入れず、人が都度実行する。失敗時や行数・件数が合わない場合は、既存キャッシュを変更しない。

取得した月は `seat-analyzer doctor --org org-a --month 2026-10` で OpenTelemetry に
届いている割合を確かめられる。取得しても、シートの判定と、組織の担当者へ共有する成果物は
変わらない。`adoption.enabled` を有効にした正式分析では、人 × 月の表・チーム × 月の表の
OpenTelemetry の列と、レポートの OpenTelemetry の指標に値が入る。

## 速報モード（部分月データでの一次判断）

導入直後の組織などで月初の正式分析を待たずにシート構成を確認したい場合、
月の途中までのスペンドレポート（例: 1日〜10日）を通常どおり
`input/<組織名>/spend/` に配置して実行する:

```sh
seat-analyzer analyze --preview [--org <組織名>] [--days 10]
```

観測日数はファイル名の期間（`...-2026-07-01-to-2026-07-10.csv` なら10日）から
自動判別される。期間の無いファイル名の場合のみ `--days` で指定する（複数スペースの組織は
この節の後の段落を参照）。

- 速報は対象組織の担当者向けの `preview`（Markdown）と `preview-dashboard`（HTML）を
  `reports/<組織名>/<月>/` に出力する。
  正式分析の判定と成果物には影響しない。github-summary と、`adoption.enabled` を有効にした
  ときの人 × 月の表・チーム × 月の表・レポートは書かない（有効にしている組織には、実行時に
  その旨を知らせる）
- 需要を月末ペースに日割り換算し、遊休候補 / Standard候補 / Premium妥当 /
  判断保留 などの一次判断ラベルを付ける。境界付近は判断保留に倒す
- 日割り換算は利用の偏りを補正しない参考値。シート変更の確定判断は正式分析で行うこと。
  速報の一次判断は込み利用量の推定に基づくモデル判定で、既定の正式分析（V2 判定）とは
  基準が違い、結論が食い違うことがある。速報の実行時にも V2 判定を行わない旨を通知する
- 月初に全月分のエクスポートで同じファイルを上書きすれば、そのまま正式分析に移行できる
- 複数スペースの組織では workspace ごとの一次判断、「スペース別」、
  「人別の需要（スペース合算）」を出す。主の行は全スペースの合算需要で一次判断する。
  観測日数は全 workspace で同じ必要がある。ファイル名の期間から分かる日数が workspace ごとに
  違えば、`--days` の指定によらず止まる（換算は全 workspace に同じ倍率を掛けるため。すべての
  workspace で同じ期間のスペンドレポートをそろえる）。期間の無い命名の workspace があり日数が
  分からないときは `--days` で指定する。開始済みの workspace に対象月の spend が無ければ止まる
