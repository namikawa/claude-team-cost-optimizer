# claude-team-cost-optimizer

Claude Team プラン（Standard / Premium シート）のシート最適化分析ツール。

メンバーごとの利用実績（スペンドレポート）から API 換算コストを集計し、

- Premium で、全 product の需要が方針線に届かず実課金も無い月が続く → Standard へダウングレード推奨
- Standard で、実課金がシート差額を一定の幅（`decision_v2.observed_billing_margin_usd`）以上上回る、
  または追加クレジットが無効で需要が方針線以上の月が続く → Premium へアップグレード推奨。
  追加クレジットが無効で需要が方針線以上になったのが1か月だけなら、上限つきの追加クレジット付与を提案

を月次で判定・レポートします。詳しい条件は [判定ロジック概要](docs/reference.md#判定ロジック概要) を参照してください。
ローカルマシン上で実行し、分析（`analyze`）は手元で完結します。
考察の自動執筆（`discuss`）を使う場合のみ、レポートの内容が Claude（Anthropic）へ
送信されます。

> 免責: 本ツールは Anthropic 非公式のコミュニティツールです。シート料金・モデル単価・
> スペンドレポートの仕様は変更される可能性があるため、利用前に既定設定の単価
> （2026-07 時点の値）を最新の公式情報と照合してください。本ツールの分析結果に基づく
> 判断は利用者の責任で行ってください。

## 動作環境

macOS / Windows / Linux で動作確認済み。必須なのは [uv](https://docs.astral.sh/uv/) のみで、
Python（3.11 以上）は uv が用意します。レポートの考察を自動執筆する機能を使う場合は
ローカルの Claude Code CLI も必要です。claude.ai からの CSV 取得（`collect --source claude`）と、
請求書の領収書の取得（`collect --source receipt`）には Google Chrome が必要です（どちらも
実機での確認は macOS）。

OpenTelemetry の月の集計の取得（`collect --source otel`）は、イベントを BigQuery に
貯めている組織だけが使う任意の機能で、Google Cloud SDK の `bq` と認証・権限が必要です。
取得した月は `doctor` で、OpenTelemetry に届いている割合を確かめられます。
取得の設定は [セットアップ手順](docs/setup.md) を参照してください。

## インストール

[Releases](https://github.com/namikawa/claude-team-cost-optimizer/releases) で最新リリースに
添付された wheel（`seat_analyzer-X.Y.Z-py3-none-any.whl`）の URL を確認し、それを指定して
インストールします。git の入っていないマシンでも導入できます。

```sh
uv tool install "seat-analyzer @ <wheel の URL>"
seat-analyzer --version
```

アップデートは新しいリリースの wheel の URL で同じコマンドを実行し直すだけです。ゼロから
環境を作る手順は [docs/setup.md](docs/setup.md) にあります（Claude Code に読ませて実行させる
形式）。

## 使い方

1. データと設定を置くワークスペースを任意の場所に作る

   ```sh
   mkdir ~/claude-seat-analysis && cd ~/claude-seat-analysis
   seat-analyzer init
   ```

   `input/`・設定の上書きファイル `config.yaml`・`.gitignore` が作られます。設定は
   パッケージ同梱の既定に対して差分だけを書く形式なので、`config.yaml` は空のままでも
   動きます。以降のコマンドはこのディレクトリで実行します。CSV とレポートを別の場所に
   置く場合は `config.yaml` の `paths.input` / `paths.output` に書きます（コマンドごとに
   `--input-dir` / `--output-dir` を付けても指定できます）。

2. 組織（Team プランの workspace）ごとにディレクトリの雛形を作る

   ```sh
   seat-analyzer init-org <組織名>
   ```

   複数の Team スペースを運用する組織では `--workspaces main,second` を付けます。

   組織名はディレクトリ名がそのまま識別子になります。詳しくは
   [docs/usage.md](docs/usage.md) の入力データの構成と複数スペースの組織の節。

3. claude.ai からエクスポートした CSV を `input/<組織名>/` 配下に置く。
   スペンドレポートとメンバー一覧が必須、Claude Code 分析は任意。エクスポート手順と
   ファイル名の解釈ルールは [docs/usage.md](docs/usage.md) の月次運用手順。
   `config.yaml` に設定した組織では、`seat-analyzer collect --source claude` で 3 種の CSV の
   取得と配置をまとめて行えます（任意。専用プロファイルの Google Chrome を使う。設定は
   [docs/setup.md](docs/setup.md) の「claude.ai からの CSV 取得を設定する」）。
   同じ設定で `seat-analyzer collect --source receipt` を使うと、請求書の領収書（PDF）を
   指定したフォルダへ保存できます。
   macOS では週次・月次の取得を launchd で定期実行する雛形が `examples/launchd/` にあります
   （設定は [docs/setup.md の「定期実行を設定する（macOS・任意）」](docs/setup.md#定期実行を設定するmacos任意)）。

4. 分析を実行する

   ```sh
   seat-analyzer analyze --month YYYY-MM                    # 分析のみ
   seat-analyzer analyze --month YYYY-MM --with-discussion  # 考察の執筆まで
   ```

   `analyze` 単体ではレポートの「## 考察」は未記入のまま出力されます。執筆には
   ローカルの Claude Code CLI を使います（[docs/tooling.md](docs/tooling.md)）。

## 生成されるもの

組織ごとに `reports/<組織名>/YYYY-MM/` へ出力されます。ファイル名は
`{種別}-{YYYYMM}-{組織名}.{拡張子}` で、共有でフォルダの外へ出しても
どの組織のいつの分析かが分かるようになっています。

- `report-YYYYMM-<組織名>.md` — サマリ + 前月からの変化 + 追加クレジットの付与候補と設定確認 + シート変更推奨 + 注意事項 + データ検証・警告 + 考察
- `details-YYYYMM-<組織名>.md` — 機械生成の詳細資料（全ユーザ + 部署別/チーム別サマリ + 詳細利用状況 + 組織内の分布 + 月中の推移 + シートが吸収した量の実測。感度分析は判定の版が v1 のときだけ）
- `dashboard-YYYYMM-<組織名>.html` — 経営層共有用ダッシュボード（概要 / 推奨アクション / メンバー別 / 組織 / 前提と注意 の5タブ。複数スペースの組織では「複数スペース」タブが加わる。ソート・検索・テーマ切替つきの自己完結 HTML）
- `recommendations-YYYYMM-<組織名>.csv` — スプレッドシート二次加工用
- `usage-summary-YYYYMM-<組織名>.csv` — ユーザ単位の product 利用特徴量（全 product と Claude Code の需要・リクエスト数など。確定できない値は空欄）
- `decision-evidence-YYYYMM-<組織名>.csv` — V2 判定の根拠（判定の版が v2 のとき（既定）に出力します。`--decision-version v1` の実行では出力しません）
- `github-summary-YYYYMM-<組織名>.csv` — GitHub の merged PR 数・lead time・コミット単位の行数の参考値（GitHub 分析を有効にした組織で、対象月のキャッシュがあるときだけ）
- `reports/summary/YYYY-MM.md` — 複数組織を一括分析した場合の組織横断サマリ（この名前は変わりません）
- `reports/summary/adoption-people-YYYYMM-<組織名>.csv` — 人 × 月の表（Claude Code の需要・リクエスト数・Claude Code が加えた行、GitHub の PR・コミット単位の行数、OpenTelemetry から数えた使い方を、1人の1か月を1行に並べた参考値。Claude Code が加えた行が一定以上あるのに、対象の GitHub Organization にコミットもマージ PR も無い月の印（管轄外の検知）も持ちます。設定 `adoption.enabled: true` のときの正式分析だけで、分析した組織ごとに出力し、組織の担当者へ共有する成果物には含めません）
- `reports/summary/adoption-teams-YYYYMM-<組織名>.csv` — チーム × 月の表（人 × 月の表を組織全体・部署・チームごとの1か月へ畳んだ参考値。人数・Claude Code を使った人の数・需要の合計と中央値・PR 数・PR の大きさ・lead time・マージ行あたりの費用・OpenTelemetry から数えた使い方など。人 × 月の表と同じ設定・同じ条件で出力します）
- `reports/summary/adoption-report-YYYYMM-<組織名>.html` — レポート（2つの表を、組織全体・チーム・部署の月ごとの変化と人ごとの参考の一覧として読める1枚の HTML にしたもの。OpenTelemetry を設定した組織では、使い方の指標の行と図も載ります。JavaScript なし・外部通信なし。2つの表と同じ設定・同じ条件で出力します）

速報モード（`--preview`）は `preview-YYYYMM-<組織名>.md` と
`preview-dashboard-YYYYMM-<組織名>.html` を出します。

各セクションの読み方は [docs/reference.md](docs/reference.md) を参照。

## ドキュメント

| ドキュメント | 内容 |
| --- | --- |
| [docs/setup.md](docs/setup.md) | ゼロから動く状態にするまでのセットアップ手順（Claude Code に実行させる形式）、claude.ai からの CSV と領収書の取得の設定、定期実行の雛形（macOS） |
| [docs/usage.md](docs/usage.md) | 入力データの構成、複数スペースの組織、CSV のエクスポート手順、月次運用、GitHub の PR メタデータの収集、claude.ai からの CSV 取得、請求書の領収書の取得、速報モード |
| [docs/reference.md](docs/reference.md) | レポート各セクションと複数スペースの組織の読み方、人 × 月・チーム × 月の表の列と adoption-report の読み方、追加クレジットの上限、GitHub 分析の有効化、claude.ai からの CSV 取得の設定、請求書の領収書の取得の仕様、判定ロジックの前提、判定の版と移行 |
| [docs/tooling.md](docs/tooling.md) | 考察の自動執筆（`discuss`）と公開テキストの検査（`check-text`） |
| [CHANGELOG.md](CHANGELOG.md) | バージョンごとの変更履歴 |

一覧は [docs/README.md](docs/README.md) にある。

## 開発

リポジトリを clone して開発環境を作る。

```sh
uv sync
uv run pytest              # テスト
uv run ruff check .        # lint
```

開発時は `uv run seat-analyzer ...` で実行する（`uv tool install` で入れたものとは別の環境）。
サンプル組織での E2E は出力先を分け、合成データ用の設定 `examples/config.yaml` を添える
（2つの Team スペースを運用するサンプル組織 org-c の workspace の設定を持つ）。

```sh
uv run seat-analyzer analyze --config examples/config.yaml --input-dir examples/input --output-dir examples/reports --month 2026-06   # サンプル組織でE2E
uv run seat-analyzer analyze --config examples/config.yaml --input-dir examples/input --output-dir examples/reports --org org-b       # 特定組織のみ
uv run seat-analyzer analyze --config examples/config.yaml --input-dir examples/input --output-dir examples/reports --org org-b --month 2026-08   # 条件つきセクションが全部出る月
```

設定の既定値は `src/seat_analyzer/default-config.yaml`（単価・カラムエイリアス・閾値）。
リリース手順は [docs/release.md](docs/release.md)。
