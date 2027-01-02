# Claude利活用・シート適正化機能 実装設計書

- ステータス: Draft
- 最終更新: 2026-12-27
- 対象: `seat-analyzer` v1.0 以降の段階的拡張
- 関連文書: [Claude利活用・シート適正化機能提案書](./claude-adoption-cost-management-proposal.md)
- 進捗管理: [実装ステータス](./implementation-status.md)

## 1. この設計書の目的

本書は採用した機能の仕様と検証条件を定める。§18 では機能ごとの目的、依存関係と
受け入れ条件を示す。開発順と進捗は[実装ステータス](./implementation-status.md)を参照。

## 2. 小さく実装するための規則

### 2.1 1 Step、1つの振る舞い

各Stepは、原則として1つの外部から確認可能な振る舞いだけを追加する。

例:

- 任意カラムを読める
- 組織別の判定根拠を CSV に出せる
- upgrade候補だけをV2で判定できる
- GitHub認証をdoctorで確認できる
- 管理画面CSVを専用プロファイルのChromeと同梱拡張機能で取得できる

複数の振る舞いを同じPRへまとめない。

### 2.2 変更量の目安

- production codeは原則1〜3ファイル
- テストは対象機能ごとに1ファイル
- 大規模なrename、移動、全面リファクタリングを同時に行わない
- 新機能と既存コード整理を同じStepで行わない
- 既存のHTML全体を書き換えない

この目安を超える場合は、Stepをさらに分割する。

### 2.3 各Stepを独立してリリース可能にする

各 Step の時点で従来の利用方法で分析でき、全テストが通ることを確認する。
未完成の機能は利用者向けの手順に含めない。任意の入力や機能を有効にしない場合も、
通常の分析は実行できる。正式分析は v1.5.0 から V2 が既定で、現行版では V1 も指定できる（§22）。

### 2.4 将来機能を先回りしない

OpenTelemetry の収集基盤の構築は利用側の範囲とし、既存のイベントの取得と分析を
扱う（§27）。管理画面でのシート・クレジットの自動変更や、Jira・CI/CD などの別基盤の
ための抽象化は加えない（§25）。

## 3. 確定した要件

### 3.1 目的

- 全製品の需要と実課金を基に、Standard・Premium・追加クレジットの適正配置を支援する。
- 組織の担当者に判断の根拠と注意点を示す。
- 開発責任者に活用と成果の時系列を示す（§27）。
- 複数の組織を見る運用者が、やり方を聞く先と支援する先を毎月選べるようにする（§28）。

### 3.2 判定

正式分析 V2 は、必要な完全月がそろい、加入・変更直後などの保留条件に当たらない人を
評価する。昇格は追加クレジットの状態に応じて実課金、有限上限への到達、需要の継続性を
使い分ける。降格は評価窓の全完全月で需要と実課金の条件を確認する（§10・§12）。

### 3.3 運用

- 月次の正式分析でシート候補と根拠を確認する。月中は速報で需要の見通しとメンバー変動を見る。
- シートの変更は担当者が管理画面で行う。変更履歴の手入力は求めない。
- 公式 CSV の取得は手動でも行える。週次・月初の定期実行は任意（§14.5）。

### 3.4 データ取得

- Spend、Members、Code Analyticsは公式CSV
- 管理画面CSVは専用プロファイルのChromeと同梱拡張機能による取得を許容（§14）
- GitHubはローカルの認証済み`gh`を使用
- GitHubリポジトリはOrganization単位で自動発見
- ソースコード、diff、PR本文は取得しない

### 3.5 プロダクト

- 主製品は `product_policy.primary` で設定し、既定は Claude Code とする
- Chat、Cowork、Claude Design等はsupplementaryとする
- 費用には全プロダクトを含める
- シートの判定（昇格・降格・credit）は全プロダクトの需要で行い、primary / supplementaryの
  区別を条件にしない（Track 11）。開発者以外が主に使う組織では、CoworkやChatが主な利用先に
  なるため
- 利用の特徴量、usage-summary、dashboard の product 軸では、設定した主製品と全製品を区別する。
  活用の時系列資料（§27）では、主製品を使った人の割合と、主製品を含むどれかの製品を
  使った人の割合を、同じ月・同じ集まりで並べる（Step 81）
- 禁止機能はpolicy warningとする

### 3.6 分析単位

分析は `input/<組織名>/` ごとに独立して行う。一括分析でも、人の結合やシートの
判断は組織の中に限る。複数の Team スペースを持つ組織ではメールで対応付け、
ID の解決は各スペース内で行う（§8・§26）。GitHub の取得と集計は
`github_org` を設定した組織が対象（§15）。

## 4. ゴールと非ゴール

### 4.1 ゴール

- メンバー一覧の差分で加入・シート変更を検出し、正式分析 V2 で直後の判定を保留できる。
- 全製品の需要、実課金と追加クレジット上限から、必要な観測期間に応じた根拠を示せる。
- 公式 CSV と指定された領収書を専用 Chrome と同梱拡張機能で取得できる（§14）。
- GitHub の成果と OpenTelemetry の使い方を、設定に応じて活用の時系列で読める（§27）。
- 対象月の所属で過去の値をまとめ、同じ人たちの変化と聞き取りの結果を1枚で読める（§28）。

### 4.2 非ゴール

- シート・creditの自動変更
- 個人の人事評価
- PR指標を判定の正解ラベルにすること
- 5時間枠・週次上限の直接観測
- OpenTelemetry の収集基盤の構築と端末への配布
- 常時稼働サーバ
- リポジトリの手動列挙
- 非公開APIの利用
- プロンプト、レスポンス、コード本文の収集

## 5. アーキテクチャ

### 5.1 現行

```text
公式 CSV（手動・専用 Chrome） / members-info
  → 入力検査・読み込み
  → スペース別の需要・実課金・メンバー変動
  → 人別の合算とシート判定（主・副の扱いは §26）
  → 組織別の正式資料・速報
GitHub の月次キャッシュ → 正式分析の参考値
GitHub・OpenTelemetry の月次キャッシュ（任意） → 活用の時系列資料
```

### 5.2 目標

分析と出力はローカルで行う。組織別の資料、運用者向けの横断サマリ、開発責任者向けの
活用資料、運用者だけが読む横断分析の出力条件と共有先は §6.2 を参照。

### 5.3 モジュール

モジュールの一覧と層は `src/seat_analyzer/` の構成と `tests/test_module_deps.py` の
`LAYERS` を参照。入力は `ingest.py`、分析は `analyze/`、出力は `report/` が担う。
新しい出力は出力パッケージの中に形式ごとに足し、判定の版ごとの単一モジュールは作らない。
旧 Step 中の `analyze.py`、`report.py`、`report_v2.py` は、それぞれ現行の分析、
出力パッケージの責務を指す。

- V2判定の結線（SubjectHistoryの組み立てと判定の実行）は`decision_evidence.py`（層25）、CSVの書き出しは`report/evidence_csv.py`
- 設定の既定は`src/seat_analyzer/default-config.yaml`が唯一の源。リポジトリ直下・ワークスペースの`config.yaml`は差分だけを書く任意の上書きファイルで、gitignore済み。以降のStepで対象として`config.yaml`と書かれている箇所は`default-config.yaml`に読み替える
- email → GitHub loginの対応表は`members-info.csv`の`GitHub ID`列で持つ。以降のStepで`github-members.csv`と書かれている箇所は`members-info.csv`の`GitHub ID`列に読み替える
- モジュールを増やすときは`tests/test_module_deps.py`の`LAYERS`へ層を割り当てる。パッケージ内importは自分より厳密に下の層だけを指してよく、同層どうしのimportも認めない。層に無いモジュールを足すとテストが落ちる
- Track 6 は方式を変更し、Step 25〜30 を見送って Step 50〜51 で提供した（§14）

## 6. ディレクトリ

### 6.1 入力

```text
input/<org>/
  spend/
  members/
  code-analytics/
  members-info.csv        （GitHub ID 列を含む）
  github-cache/
    prs-YYYY-MM.json      （schema 2 から PR ごとのコミットを含む。§7.6）
  otel-cache/
    otel-YYYY-MM.json     （Claude Code の OpenTelemetry の集計。§7.7・§27）
```

管理用 CSV の形式と現在の扱いは §7.4・§7.5 を参照。

### 6.2 出力

組織別ファイルの既定の置き場は `reports/<組織名>/YYYY-MM/`。ファイル名は
`<種別>-YYYYMM-<組織名>.<拡張子>` で、表では種別と形式を示す。
名前は `report/naming.py` で組み立てる。

| 出力 | ファイル | 読者・用途 |
|---|---|---|
| 組織別・正式分析 | `report`（Markdown） | 対象組織の担当者。推奨・注意・考察 |
| 同上 | `details`（Markdown） | 対象組織の担当者。人別の根拠、部署・チーム、月中の推移 |
| 同上 | `dashboard`（HTML） | 対象組織の担当者。検索や並べ替えのできる自己完結の資料 |
| 同上 | `recommendations`（CSV） | 対象組織の担当者。推奨の表計算用データ |
| 同上 | `usage-summary`（CSV） | 対象組織の担当者。支出明細に現れる人の製品別利用 |
| 同上・V2 のみ | `decision-evidence`（CSV） | 対象組織の担当者。判定根拠 |
| 同上・GitHub 有効かつ対象月のキャッシュとリポジトリ一覧が利用可能 | `github-summary`（CSV） | 対象組織の担当者。GitHub の参考値。dashboard には載せない |
| 組織別・速報 | `preview`（Markdown） | 対象組織の担当者。一次判断と考察 |
| 組織別・速報 | `preview-dashboard`（HTML） | 対象組織の担当者。月途中の状況 |
| 横断・複数組織の正式分析 | `reports/summary/YYYY-MM.md` | 運用者本人。組織横断の比較と合計 |
| 活用・正式分析 | `reports/summary/adoption-people-YYYYMM-<組織名>.csv` | 開発責任者。人別の月次参考値 |
| 同上 | `reports/summary/adoption-teams-YYYYMM-<組織名>.csv` | 開発責任者。組織・部署・チームの月次集計 |
| 同上 | `reports/summary/adoption-report-YYYYMM-<組織名>.html` | 開発責任者。月ごとの変化 |
| 横断・`cross-org` | `reports/summary/cross-org-YYYYMM.html` | 運用者本人。やり方を聞く先と支援する先 |
| 同上 | `reports/summary/cross-org-data-YYYYMM.json` | 運用者本人。執筆と検算に使う数値 |
| 同上・初回だけ作成 | `reports/summary/cross-org-notes-YYYYMM.yaml` | 運用者本人。文章と聞き取りの控え。以後は入力 |

§27 の3ファイルは `adoption.enabled: true` のとき、単独の分析でも組織ごとに出力する。
§28 の3ファイルは `cross-org` の明示実行に限り、月に1組だけ置く。対象の組織名を
ファイル名に付けない。横断サマリ・活用資料・横断分析は組織の担当者に渡す資料に含めない。
`reports/summary/` をフォルダごと共有しない。

`doctor --format json` の検査結果は標準出力に書く。

### 6.3 取得のstaging

```text
~/.seat-analyzer/exports/<run_id>/
```

- stagingの配置（実行ごとに置くファイルと`run_id`の形）は、CSVの取得が§14.3、領収書の取得が
  §14.6が正
- 置き場所は`claude_export.staging_dir`で変更できる（§14.3・§21）
- CSV全体を走査せず、種別判定に必要なheaderだけを読む
- stagingのファイルは変更しない（`input/`へはコピーする）
- 利用者の通常のブラウザプロファイル・認証情報には触れない（使うのはツール専用のプロファイルだけ）

## 7. 正準データ

### 7.1 Spend

列名は正規化後の名前で示す。メンバー一覧（§7.2）との比較も以下にまとめる。

| 区分 | §7.1 支出レポート | §7.2 メンバー一覧 |
|---|---|---|
| 原本に必要 | `email`、`model`、`prompt_tokens`、`completion_tokens` | `email`、`seat_type` |
| 任意で、列がなければ欠損値（NA）の列を足す | `account_uuid`、`user_id`、`gross_spend`、`web_search_count` | `account_uuid`、`user_id`、`member_status`。状態は前後の空白だけ除き大文字・小文字を保つ |
| 任意で、列がなければ足さない | `product`、`net_spend`、`requests`。キャッシュ内訳の `uncached_input_tokens`、`cache_read_tokens`、`cache_write_5m_tokens`、`cache_write_1h_tokens` は4列すべてか、すべてなし。一部だけなら読み込みエラー | 観測日はファイル名から扱う。`snapshot_date` は入力・自動追加の列に含めない |
| 原本の外で持つ情報 | 対象月 `month` は読み込み時に追加。原本のパスは読み込み結果の付帯情報 | 原本のパスも同様。どちらにも `source_file` 列を要求・追加しない |

読み込み時に列が存在しないことと、集計時にゼロとして扱うことは別である。実課金の集計では
`net_spend` の列がない場合や欠けた値を 0 として扱う。課金がなかったと確認できるとは限らない。

### 7.2 Members

メンバー一覧の列は §7.1 の表を参照。席種は `standard`、`premium`、`unassigned`、
`unknown` に正規化する。

### 7.3 GitHub members

`input/<org>/members-info.csv`の`GitHub ID`列

```csv
email,部署,チーム,職種,追加クレジット上限,備考,GitHub ID
user@example.com,架空推進3部,Nebula-AI,エンジニア,250,,example-user
```

値:

- 空欄 = 未記入（未対応として扱いwarning）
- `なし` / `none` / `-` = 対象のGitHub Organizationで開発しない（PRを作らず、コミットもしない）と
  判断した人（未対応として扱うがwarningなし。月々のPRの有無では書き換えず、開発する場所が
  変わったらloginを書く）
- それ以外 = GitHubのlogin

制約:

- emailは一意（対応表として読むときは重複をerrorにする。属性のloaderは最後の行で畳む）
- loginは組織内で一意（大小文字を区別しない）
- 重複はerror
- 未対応はwarning

### 7.4 Admin organization

`admin/` の契約情報と人別の設定には、CSV を読み取って対象時点の値を選ぶ処理がある。
通常の `analyze`、`doctor`、`collect` はこれらの CSV を読み取らず、検査や判定にも使わない。
追加クレジットの上限は members-info とスペースの設定に従う（§26.3）。

読み取り処理が扱う形式は `input/<org>/admin/organization-YYYY-MM-DD.csv`。

| カラム | 必須 | 説明 |
|---|---:|---|
| `snapshot_date` | Yes | 取得日 |
| `standard_purchased` | No | 購入数 |
| `premium_purchased` | No | 購入数 |
| `billing_frequency` | No | monthly/annual |
| `renewal_date` | No | 更新日 |
| `standard_unit_price_usd` | No | 契約単価 |
| `premium_unit_price_usd` | No | 契約単価 |
| `org_credit_enabled` | No | 組織credit |
| `org_credit_limit_usd` | No | 組織上限 |
| `source` | Yes | browser/manual/invoice |

1ファイル1行とする。

### 7.5 Admin users

読み取り処理が扱う形式は `input/<org>/admin/users-YYYY-MM-DD.csv`。
通常の CLI での扱いは §7.4 を参照。

| カラム | 必須 | 説明 |
|---|---:|---|
| `snapshot_date` | Yes | 取得日 |
| `email` | Yes | メンバー |
| `account_uuid` | No | stable ID |
| `credit_enabled` | No | 有効・無効 |
| `credit_limit_usd` | No | 個人上限 |
| `credit_mtd_usd` | No | 月途中消費 |
| `source` | Yes | browser/manual |

### 7.6 GitHub PR cache

保存する:

- repository
- PR number
- author login
- createdAt
- mergedAt
- additions
- deletions
- isDraft
- author type

schema 2 から、PR ごとのコミットも保存する（§15.7。行数をコミットの作者に帰属させるため）:

- oid（SHA）
- author login（GitHub アカウントに結び付く場合。結び付かなければ null）
- author email（コミットの作者のメールアドレス。行数の集計では使わない。§15.7）
- additions
- deletions
- committedDate
- マージコミットか（親が2つ以上）
- PR の `merge_commit_oid`（PR のマージで作られたコミットの SHA。無ければ null）
- コミットの総数（GitHub は PR のコミットを250件までしか返さない。保存した件数は総数か、
  総数が250を超えるときは250に一致する）

schema 1 のキャッシュはそのまま読める。`collect`は schema 1 の内容を引き継がず、その月の
全窓を取り直して schema 2 で書く（キャッシュは GitHub から作り直せる）。

保存しない:

- branch name
- title
- body
- comments
- review本文
- files
- diff
- commit message
- commit author name
- code

一意キー:

```text
repository + "#" + PR number
```

### 7.7 OpenTelemetry cache

Claude Code の OpenTelemetry（§27）のイベントを BigQuery から読み、人 × 日 × 区分の集計だけを
月ごとに保存する。

保存する:

- schema（集計名と区分の語彙を変えたら上げる。読めない schema のキャッシュは、取り直しを
  案内して読まない）
- organization（入力ディレクトリの組織名）
- month
- source（project・dataset・table の名前）
- organization_ids（絞り込みに使った claude.ai の組織 UUID）
- scanned_events（月の範囲にあったイベントの総数。rows の件数の和と excluded_events の和を
  足すと、この数になる）
- excluded_events（集計しなかったイベントの件数。`organization.id`が空・`organization_ids`に
  一致しない・利用者のメールアドレスが空、の3つを分けて持つ）
- absent_attributes（表に列が無かった任意の属性の名前。§27.3）
- query（読み取り量の見積もり byte・実行日時 UTC）
- rows: 1 行が 人（`user.email`）× 日（UTC）× 集計名 × 区分の組 × 値
  - 集計名は、イベントの名前（接頭辞の`claude_code.`を除いたもの）
  - 区分は §27.3 の表に閉じる（それ以外の属性は SQL に書かない）
  - 値は件数。`api_request`はトークン数（入力・出力・キャッシュ読取・キャッシュ書込）も持つ
- sessions: 1 行が 人 × 日（UTC）× 端末の種類 × セッションの数（§27.3）。イベントの行とは
  別に持つ（イベントの名前と重ならないようにするため）

保存しない:

- プロンプト本文・応答本文（`prompt`・`prompt_text`・`response`）
- ツールの引数・入力・出力（`tool_parameters`・`tool_input`・Bash のコマンド）
- API の本文（`body`）
- エラー文（`error`）
- ホストのパス（`workspace.host_paths`）
- リポジトリの URL・owner・名前（`vcs.*`）
- ツール・エージェント・スキル・プラグイン・MCP サーバー・コマンドの名前と、`query_source`の
  値そのもの（決まった区分か有無に畳んで持つ。§27.3）
- 費用（`cost_usd`。Claude Code 自身の見積もりで、費用は spend の値を使う。§27.3）
- セッション ID・request ID（集計の粒度より細かい識別子）

一意キー:

```text
rows:     email + "|" + date + "|" + 集計名 + "|" + 区分の組
sessions: email + "|" + date + "|" + 端末の種類
```

キャッシュを読む側は、source と organization_ids が今の設定と一致することを確かめ、一致
しなければ取り直しを案内して読まない（設定を変える前のキャッシュを、変えた後の対象の完全な
結果として扱わないため）。

## 8. Identity

### 8.1 subject_id

優先順位:

1. `account:<account_uuid>`
2. `user:<user_id>`
3. `email:<normalized_email>`

### 8.2 ID伝播

- 正式分析 V2 は、スペースごとに採用したメンバー一覧と対象月の支出で本人を照合する。
  結び付いた記録の中で同種の ID が複数に分かれた場合は、本人を確定せず、
  判定保留の理由（`IDENTITY_CONFLICT`）になる。`account_uuid` と `user_id` が
  一つずつあるだけなら衝突ではない。
- 加入・シート変更の検出では、主スペースにある全月のうち、観測日が特定でき、
  データ行のあるメンバー一覧を使う。隣り合う観測の組ごとに ID を照合する。このときの衝突は
  分類できない観測として扱い、対象月の照合結果と区別する。
- 月次の利用集計と主副の対応には正規化したメールアドレスを使う。メール変更前後を
  すべての月・スペースで追跡する仕組みはない。

### 8.3 品質

decision-evidence の `identity_quality` 列には、本人照合の結果を次の値で出す。

| 値 | 条件 |
|---|---|
| `stable` | stable ID |
| `email_consistent` | 必要期間で同じemail |
| `email_fallback` | 履歴不足のemail |
| `conflict` | 複数ID |
| `unresolved` | emailもない |

- conflictは矛盾した連結成分全体を保留し、部分的なsubject確定を行わない
- `email_consistent`は必要期間の履歴を呼び出し側が確認した場合だけ使用し、証拠行数から
  自動推測しない。通常の分析は確認したemailを渡さないので、stable IDの無い人は
  `email_fallback`になる
- 本人照合の結果を一覧にする専用の表示や `doctor` の専用検査はない。判定保留の理由と
  入力検査は区別する。

## 9. Product usage

### 9.1 Policy

```yaml
product_policy:
  primary:
    - "Claude Code"
  supplementary:
    - "Chat"
    - "Cowork"
    - "Claude Design"
    - "Research"
    - "Code Review"
    - "Claude Tag"
    - "Claude in Chrome"
    - "Office Agents"
    - "Other"
    # 置き換えられた以前の名前
    - "Claude in Slack"
    - "Claude in Slack (legacy)"
  prohibited: []
  supplementary_high_usd: 100.0
```

product名は、支出レポートの`product`列に現れる表記で書く。照合は正規化（前後の空白の除去・
Unicodeの正規化・大小文字の同一視）の後の完全一致で、部分一致では拾わない（`Code Review`が
`Claude Code`に当たるような取り違えを避ける）。

既定の`supplementary`には、支出レポートに現れるproductのうちprimary以外の名前を並べる。

- 名前が置き換えられたproductは、以前の名前も残す（`Claude Tag`に置き換えられた
  `Claude in Slack`と、その別表記の`Claude in Slack (legacy)`）。以前の名前で書き出された
  CSVを分析したときに、同じ利用面として数えるため
- `Other`は特定のproductに帰属しない利用を表す値。Claude Codeの利用として数える根拠が
  無いので、supplementaryに入れる。どちらにも入れない案は採らなかった。`Other`の現れる
  月のたびに分類に無いproductの通知（§9.4）が出て、それを止めるには通知から外す名前の
  設定が要る

primaryにもsupplementaryにも書いていないproductの需要は、`total_demand_usd`には入るが、
`code_demand_usd`にも`supplementary_high`にも数えない。支出レポートのproductの名前は
増えたり置き換わったりするので、一覧に無い名前が現れたら通知する（§9.4）。

primary以外のproductをすべてsupplementaryとして数える（一覧を持たない）案は採らなかった。
新しく現れた名前がprimaryの側かsupplementaryの側かは、名前からは決められない（Claude Codeに
まとめられていた利用が、別の名前の明細に分かれて現れることがある）。分類は設定で決め、
決まっていない名前は通知にとどめる。

一覧を変えるときは、ワークスペースの`config.yaml`に一覧の全体を書く（リストは丸ごと
置き換わる）。一覧へ名前を足すだけの設定は持たない。

既定の一覧に名前を足すと、上書きの設定を持つ利用者に2つの影響がある。足した名前を
`primary`に書いている設定は、読み込み時にエラーになる（primaryとsupplementaryに同じ名前を
書けないため）。その名前を外した`supplementary`の全体も上書きに書けば、これまでの分類を
保てる。`supplementary`を上書きしている設定には、既定に足した名前は入らない。

`supplementary_high_usd`は`supplementary_high`の閾値。supplementary productの需要が
この額以上なら真とする。

`prohibited`は導入組織のポリシーに応じて設定する。公開する既定例には、
特定組織のセキュリティ方針を含めない。

### 9.2 特徴量

| 特徴量 | 定義 |
|---|---|
| `total_demand_usd` | 全productのAPI等価需要 |
| `code_demand_usd` | primary productの需要 |
| `code_demand_share` | code / total |
| `total_requests` | 全 product のリクエスト数の合計 |
| `code_requests` | primary に挙げた product のリクエスト数の合計 |
| `product_breadth` | requests比5%以上のproduct数 |
| `supplementary_high` | supplementary需要が閾値以上 |
| `prohibited_observed` | 禁止productの行がある |

`total_demand_usd=0`ならshareは`NA`とする。

### 9.3 判定への利用

- V2 の需要の条件（§12）は `total_demand_usd` を使う。`code_demand_usd`・`supplementary_high`は
  判定の条件にしない（Track 11で分類軸を外した）
- 活用のレポート（§27）の需要とマージ行あたりの費用には `code_demand_usd` を使う。
  使った人は `code_requests` と `total_requests` でそれぞれ数える（§27.5）
- 禁止productはseat判定へ影響させずpolicy warning

### 9.4 分類に無いproductの通知

指定した月の分析で特徴量の計算に使った利用者の明細に、primaryにもsupplementaryにも書いて
いない名前のproductがあれば、正式分析の実行時の出力で警告する
（`UNCLASSIFIED_PRODUCT_OBSERVED`）。支出レポートのproductの名前は予告なく増えたり
置き換わったりし、一覧に無い名前の需要は`code_demand_usd`にも`supplementary_high`にも
数えられないまま、実態とのずれに気づけないため。

- 警告はworkspaceごとに1件で、CSVに現れた表記と、分類に無い名前の行を持つ利用者の人数
  （名前ごとではなく全体で1つ。同じ人は1度だけ数える）を示し、`product_policy`への追記を
  案内する。禁止productの警告（`PROHIBITED_PRODUCT_OBSERVED`）と同じ形にする
- 名前の照合は特徴量と同じ規則（§9.1）。正規化で一覧の名前に当たる表記は通知しない
- `prohibited`だけに書いた名前は、分類が決まっていないので通知する（禁止productの警告と
  両方が出る）
- 特徴量の値は変えない。分類に無い行は、これまでどおりprimaryでもsupplementaryでもない
  行として数える
- 宛先は分析の実行者なので、成果物には載せず、終了コードも変えない。複数workspaceの
  組織では表示名を前に付ける。実行時の出力に出すpolicyのissueは、禁止productと分類に無い
  productの2つで、`CAPACITY_SIGNAL_UNAVAILABLE`はこれまでどおり出さない
- 設定での切り替えは持たない。成果物を変えない実行時の警告で、既定の設定のまま使う
  実行者にこそ要るため

通知しないもの:

- `product`列の無い入力と、product名が空（空白だけを含む）の行
  （`CAPACITY_SIGNAL_UNAVAILABLE`が扱う）
- 組織サービス利用の行にだけ現れる名前（特徴量の計算に入らない行なので、分類が無くても
  結果は変わらない）
- 指定した月より前の月の明細（`adoption.enabled`の表のために過去の月を分析し直すときの
  分を含む）
- 同じ月の、主データに採用しなかったスナップショットにだけ現れる名前
- 速報（productの特徴量を計算しない）

doctorの検査には足さない。単価表に無いモデル名（`UNKNOWN_MODEL`）と、公式の料金表と照合して
いないモデル名（`MODEL_PRICE_UNVERIFIED`）は、doctorと実行時の両方で知らせるが、あちらは費用の
計算に効く。productの分類はシートの判定と金額に効かないので、正式分析の実行時の1か所にとどめる。

## 10. Seat change event

### 10.1 正準event

```python
@dataclass(frozen=True)
class SeatChangeEvent:
    subject_id: str
    email: str
    from_seat: str
    to_seat: str
    changed_after: date
    changed_before: date
    detected_at: date
    previous_source: str
    current_source: str
```

### 10.2 event type

- `standard_to_premium`
- `premium_to_standard`
- `assigned_to_unassigned`
- `unassigned_to_assigned`
- `member_added`
- `member_removed`

### 10.3 重複

一意キー:

```text
subject_id + from_seat + to_seat + changed_after + changed_before
```

同じ入力で再実行しても判定に使うイベントは重複しない。

### 10.4 分類できない観測と不完全なスナップショット

- データ行が無いスナップショットは観測として扱わず、ペアの対象にしない
  （既存のdoctorが同じ入力をerrorとするのと整合させる）
- 不在と判断した側にIdentity値を1つも持たない行がある場合、その不在を根拠とする
  event（member_added / member_removed）は作らない（不在を確定できないため）
- unknown・identity conflict・同一時点でのシート食い違いは、変更の実体を分類
  できないためeventにしない。ただし「変更なし」と区別できるよう、検出器はeventとは
  別に未分類の観測（subject・区間・理由）を返す。V2判定はrecent窓と重なる未分類
  区間を`OBSERVE`側へ倒す材料としてこれを使う（§12.7）
- identityが確定しているsubjectについて、区間の両端が同じ値の組は、unknown
  どうしであっても観測を残さない。unknownの連なりへの出入りは必ず端のペアで
  未分類観測になるため、recent窓との重なりはそれで捕捉できる。窓が unknown の
  連なりの内側に収まる場合は月末時点のシートがunknownなので、V2のhard blocker
  （current seat unknown）が受け持つ
- identity conflictはシート値によらず観測を残す（両端が同じシートでも、別人の
  入れ替わり＝同一emailの再割当と区別できず、変更なしと確定できないため）

## 11. Usage interval

席の変更前後の利用を任意の区間に集計する旧案は見送り（§18 の Step 20）。
[利用者向けリファレンス](../reference.md)にあるとおり、月中の利用推移は
同月の累積スナップショットの差分で表示する。月中のメンバー変動と、V2 で判定に使う
変更検出は §10 と §18 の Step 9 を参照。

## 12. Decision V2

### 12.1 enum

```python
class DecisionStatus(StrEnum):
    RECOMMENDED = "recommended"
    OBSERVE = "observe"
    NO_DECISION = "no_decision"
    KEEP = "keep"
    EXCLUDED = "excluded"


class SeatAction(StrEnum):
    KEEP = "keep"
    UPGRADE_TO_PREMIUM = "upgrade_to_premium"
    DOWNGRADE_TO_STANDARD = "downgrade_to_standard"
    NONE = "none"


class CreditAction(StrEnum):
    KEEP = "keep"
    ENABLE_WITH_CAP = "enable_with_cap"
    REVIEW = "review"
    NONE = "none"
```

StrEnumは文字列と等値になるため、語彙をまたいだ等値比較が成立する（3つの`KEEP`
どうし、IssueCodeと同名のReasonCode等）。混同は型では防がれないので、V2の
値オブジェクト・関数境界は受け取る語彙を`isinstance`で検証し（`QualityIssue`と
同じ流儀）、異なる語彙を同じset・dictのキー空間に混ぜない。

### 12.2 reason code

- `SUSTAINED_LOW_TOTAL_DEMAND`
- `TOTAL_DEMAND_ABOVE_PREMIUM_LINE`
- `SUSTAINED_OVERAGE`
- `SUSTAINED_TOTAL_DEMAND_ABOVE_PREMIUM_LINE`
- `CREDIT_LIMIT_REACHED`
- `CREDIT_SETTING_UNKNOWN`
- `STANDARD_BILLING_ABOVE_SEAT_GAP`
- `CREDIT_CONSUMPTION_RISING`
- `RECENT_MEMBER`
- `RECENT_SEAT_CHANGE`
- `PARTIAL_MONTH`
- `INSUFFICIENT_HISTORY`
- `IDENTITY_CONFLICT`
- `CURRENT_SEAT_UNKNOWN`
- `CAPACITY_SIGNAL_UNAVAILABLE`
- `DATA_CONFIDENCE_LOW`（分類できない観測（§10.4）がrecent窓に重なるときの保留理由）

Track 11で削除した語彙（それ以前のdecision-evidenceにだけ現れる）: `SeatAction.REVIEW_ASSIGNMENT`、
`ReasonCode`の`ONE_MONTH_STRONG_CODE_DEMAND`・`SUSTAINED_LOW_CODE_DEMAND`・`HIGH_SUPPLEMENTARY_USAGE`・
`REVIEW_NON_CODE_USAGE`。いずれも需要の中身（Codeか補助productか）をシート判定の条件にしていた
名残で、§3.5・§9.3の変更で不要になった。

### 12.3 Cost

変更先シートの従量課金は観測できず、推定もしない。判定に使うのは観測できる事実と、方針
として決めた値だけとする。

- 観測: 現シートの実課金、usage credit上限κへの到達
- 方針: `premium_justification_usd`（Premiumシートが正当化される全product需要の下限）

月次需要だけから変更先の課金は推定しないため、V2判定ではallowanceを使わない。
V1は従来どおりallowanceを使う。需要の方針線は課金額の推定値ではない。

費用の比較はシート差額に閉じる。Standardの実課金がシート差額（Premium − Standard）を
`observed_billing_margin_usd`以上上回っていることを、席を上げる方針条件とする。差額と
ちょうど同額はこの条件を満たさない（条件は「上回った」ことなので）。

需要の側は方針線との比較だけで見る。降格は評価窓の全完全月で全product需要が方針線未満、
追加クレジットが無効な Standard の昇格は対象月の全product需要が方針線以上であることを条件とする。
方針線は推定値ではないので、allowanceとの大小関係は検証しない。

昇格と降格を毎月往復しないための歯止めは、ヒステリシスだけが担う。降格は評価窓
（`downgrade.min_complete_months`完全月）の全月で条件が成立することを要し、κ無効の昇格は
方針線以上が2完全月続くこと（または月内の継続上昇）を要し、recent窓（`recent_seat_change_days`）
がシート変更の直後の判定を観察へ倒す。方針線の付近を行き来する利用者の席は、最短でも数か月の
周期でしか動かない。往復が起きても戻せばよい（昇格・降格はいずれも可逆な操作）という運用を
前提に、需要の中身（Code需要）によるゲートは置かない（§3.5）。

5時間枠・週次上限を観測できないため、`CAPACITY_SIGNAL_UNAVAILABLE`を情報として付ける。
この理由だけで全候補を保留にはしない。

### 12.4 Upgrade

必要な完全月数は `decision_v2.upgrade.min_complete_months`（昇格、既定1）と
`decision_v2.downgrade.min_complete_months`（降格、既定2）で設定する。いずれも1以上の整数。
追加クレジットが無効な Standard で対象月からさかのぼり、方針線以上の需要が
完全月で2か月連続したかを見る条件は、必要な完全月数の設定とは別である。

追加クレジットが有効な Standard は、実課金が席料の差額を所定の幅以上上回るか、
有限の上限に到達すると、昇格の候補になる。この昇格判断に方針線は使わない。
Premium の降格は有効時も方針線を使い、評価する完全月のすべてで需要が方針線未満で、
実課金がないことを求める。

候補条件:

1. current seatがStandard
2. 設定した必要完全月数がそろっている
3. usage credit上限κの状態に応じた信号が成立
4. partial month、identity conflictではない

条件3は費用の軸で、シートの込み枠がproduct共通であることから全product合算で評価する。使う
信号は3つあり、どれを見るかはκの状態が決める。

| κ | 候補化の信号 | 結論 |
|---|---|---|
| 有効（正の有限値・無制限） | 実課金がシート差額を上回る、またはκへ到達 | 成立なら`UPGRADE_TO_PREMIUM`。不成立なら現状維持 |
| 無効（0） | 全product需要が方針線以上 | 継続性があれば`UPGRADE_TO_PREMIUM`、無ければ`ENABLE_WITH_CAP`（§12.6） |
| 不明（None） | 実課金がシート差額を上回る | 成立なら`UPGRADE_TO_PREMIUM` + `CreditAction.REVIEW`。不成立で需要が方針線以上なら席は動かさず`REVIEW`だけ |

実課金の経路は`observed_billing_margin_usd`以上の超過を要求し、超過が正であることも要求
する（`observed_billing_margin_usd: 0`の設定でも、シート差額とちょうど同額の実課金は
「上回った」を満たさない）。usage credit上限への到達だけは金額差ではなく上限そのものを
根拠にし、到達には実課金の発生を伴う（実課金ゼロを到達とみなさない）。

κが不明な場合、席を動かす判断は実課金だけで行う。有効か無効かが分からないと、実課金ゼロが
「枠内に収まっている」のか「そもそも課金されない設定」なのか決められないため。需要が方針線
以上でも席は動かさず、クレジット設定の確認（`REVIEW`）だけを作業として出す。

κが0（無効）と記入されているのに対象月の実課金が正である場合は、記入と観測が矛盾している
（記入ミス、または月中の設定変更）。この場合はκ不明として扱い、実課金という観測を捨てない。
見るのは対象月の実課金だけとする（前月の課金は設定変更より前のものでありうる）。

需要の中身（Codeか補助productか）は昇格の条件にしない（§3.5・§9.3）。費用の軸が成立した候補は
そのまま昇格の推奨とし、理由コードには候補化の信号（§12.6）と`CAPACITY_SIGNAL_UNAVAILABLE`を
添える。

### 12.5 Downgrade

必要な完全月数は §12.4 を参照。

候補条件:

1. current seatがPremium
2. 評価窓の全完全月で全製品の需要が方針線未満
3. 実課金・credit上限到達がない
4. 直近のシート変更ではない
5. partial month、identity conflictではない

条件2〜3の評価窓は直近の完全月`min_complete_months`ヶ月で、間に部分月が挟まる場合は
飛ばして完全月だけを採る。誤ったdowngradeは業務を止めるため、条件は窓の全月で成立する
ことを要求する。

条件3は窓のいずれかの月に実課金があれば候補から外す。
credit上限への到達は実課金の発生を伴うため、この検査に含まれる。

条件2は費用の軸で、窓の全月で全product需要が方針線（`premium_justification_usd`）未満で
あることを要求する。境界（ちょうど同額）は方針線以上として扱い、降格の候補にしない。
成立した降格の理由コードは`SUSTAINED_LOW_TOTAL_DEMAND`と`CAPACITY_SIGNAL_UNAVAILABLE`。

需要の中身（Codeか補助productか）は降格の条件にしない（§3.5・§9.3）。Code需要の大きい利用者も、
全製品の需要が評価窓で方針線未満なら、実課金などの条件と合わせて評価する。
方針線はシート差額の数倍の水準に置いてあり、その未満の需要はStandardの枠で足りるとみなす。

### 12.6 Credit

κが無効な組織で使える信号:

- 全product需要と方針線の比較（§12.3）

継続性:

- 1か月だけ方針線以上
- 2か月以上連続で方針線以上
- 週次snapshotで当月消費が継続上昇

一時的に方針線以上なら`ENABLE_WITH_CAP`、継続していれば`UPGRADE_TO_PREMIUM`とする。

credit設定が不明なら金額を断定せず`CreditAction.REVIEW`とする。

継続性のゲートを適用するのはcreditが無効な組織（上限κ=0）の昇格だけとし、
creditが有効な組織は §12.4 の完全月数と実課金・上限の条件で判定する。実課金という
観測がある組織では観測を優先し、観測が構造的に得られない組織（κ=0では実課金が常に0）でだけ
継続性で代替する。

κ=0で需要が方針線以上になったのが1か月だけの場合は、席を変えず`ENABLE_WITH_CAP`とする。
上限つきcreditの付与は可逆な計測手段で、1か月の課金実測を取ることが「実課金が構造的に0の
ためPremium昇格の根拠が永久に出ない」行き詰まりへの回答になる。

通常の分析は月内の消費の観測点を判定に渡さないため、`CREDIT_CONSUMPTION_RISING` は出ない。
判定関数に観測点を渡す場合、継続上昇は2完全月連続と同等の継続性として扱い、
対象月内の当月消費の観測点が3点以上あって取得日順に狭義単調増加していることを要求する。
当月消費は月次でリセットされるため比較は対象月の点だけで行い、
横ばいは上昇とみなさない（消費が止まった状態と区別できない）。

継続性はいずれの形（2完全月連続・月内の継続上昇）でも、対象月で需要が方針線以上であること
を前提とする（継続性は「その状態が続いているか」を見る条件で、それ自体は候補化の根拠に
ならない）。κ=0の結論は次の3つに分かれる: 方針線以上で継続性もあれば`UPGRADE_TO_PREMIUM`。
方針線以上だが継続性が無ければ`ENABLE_WITH_CAP`に留まる。方針線に届かなければ現状維持で、継続
上昇だけでは候補にならない。

credit設定が不明な場合、席を動かす判断は実課金だけで行う（§12.4）。credit側は上限も有効・
無効も分からず金額を断定できないため、`ENABLE_WITH_CAP`ではなく`REVIEW`を重ねる。`REVIEW`を
出すのは実課金または方針線で候補になったユーザだけで、どちらも成立しないユーザには出さない
（設定の不明だけで人へ回すと、確認すべき相手が組織の全員になる）。

statusは人が取るべきアクションがあるかで決まる。seat actionが`UPGRADE_TO_PREMIUM`・
`DOWNGRADE_TO_STANDARD`のとき、またはcredit actionが`ENABLE_WITH_CAP`・`REVIEW`のときは
`RECOMMENDED`とする。seat側が`OBSERVE`でもcredit側に作業があれば`RECOMMENDED`になり、
どちらの側の作業かはseat actionとcredit actionが示す。

理由コードは、方針線以上の需要に`TOTAL_DEMAND_ABOVE_PREMIUM_LINE`、それが2完全月連続で
続いている場合に`SUSTAINED_TOTAL_DEMAND_ABOVE_PREMIUM_LINE`、月内の消費上昇に
`CREDIT_CONSUMPTION_RISING`を使う。実課金がシート差額を上回って成立した候補には
`STANDARD_BILLING_ABOVE_SEAT_GAP`を、それが2完全月連続で続いている場合に
`SUSTAINED_OVERAGE`を添える。usage credit上限への到達だけで候補になった場合は実課金と
シート差額の関係を立証していないため`STANDARD_BILLING_ABOVE_SEAT_GAP`を添えない（§12.4）。
`TOTAL_DEMAND_ABOVE_PREMIUM_LINE`は方針線が候補化の信号になった場合（κ無効、またはκ不明で
実課金が条件を満たさない場合）にだけ添える。

### 12.7 Confidence

V2 の確度は、方針線の位置によってシートの結論が変わるかを示す。基準とその上下
100 USD の3通りで、基準と同じシートの結論になる回数（`policy_stability`）を数え、
3回なら高、2回なら中、1回なら低と表示する。追加クレジットの提案は比べない。
保留・判定対象外は「—」。

Billing 契約情報や OpenTelemetry は昇格・降格の必須条件にしない。

hard blocker:

- partial month
- identity conflict
- current seat unknown
- 必要履歴不足

current seat unknownは`CURRENT_SEAT_UNKNOWN`を理由に`NO_DECISION`とする（membersに行が
無い利用者。黙って除外すると判定から漏れたことが出力に残らない）。

recent memberとrecent seat changeは既定で`OBSERVE`へ落とす。

recent seat changeの判定材料はSeatChangeEvent（§10）とする。eventの区間
`changed_after..changed_before`が、分析月末から遡って`recent_seat_change_days`の
窓と重なる場合をrecentとみなす。スナップショット間隔が広く変更時点を絞れない場合は
区間が広がり、この重なり判定によって保留側（`OBSERVE`）へ倒れる。スナップショット
ペアが無くeventを検出できない場合は`RECENT_SEAT_CHANGE`を発火させずに判定を進め、
観測の組が無いことだけを理由に保留にはしない。分類できない
観測（§10.4）がrecent窓と重なるsubjectは、eventが無くても`OBSERVE`側へ倒す。
したがってV2判定はTrack 3のStep 10〜12を前提にしないが、Step 9には依存する。

## 13. Decision audit

旧案は推奨の控えと実際の変更を照合し、変更後の利用を評価するものだった。
目的と見送り理由は §18 の Step 10〜12・20〜24 を参照。現在の判定根拠は §12 と §18 の
Step 19、変更検出は §10 と Step 9 に示す。

## 14. Browser-assisted collection

入力のCSV 3種（members・支出レポート・Claude Code analytics）を、管理画面から人がダウンロード
しているのと同じ公式のエクスポートとして`collect --source claude`で取得する。既定では不活性で、
ワークスペースの`config.yaml`に`claude_export`（`profile`と`org_id`）を書いた組織／workspace
だけが対象になる（§21。mainへマージするコードは既定で不活性という運用に合わせる）。
モジュールは`claude_export.py`（層15）と、非.pyの同梱物`browser_extension/`。
請求書の領収書（PDF）も、同じ専用プロファイルと拡張機能で`collect --source receipt`が取得する
（§14.6）。

### 14.1 方式

- ツール専用のプロファイル（アカウントごとに1つ。`~/.seat-analyzer/profiles/<profile>`）で、
  自動操作の無い素のGoogle Chromeを起動する。同梱の拡張機能（unpacked・MV3）はそのプロファイルへ
  一度だけ読み込む
- CLIはChromeの実行ファイルにトリガーURL（`https://claude.ai/#seat-analyzer-run=<URLエンコードした
  JSON>`）を渡して起動し、stagingディレクトリ（`~/.seat-analyzer/exports/<run_id>/`）に
  manifest.jsonが出るのを待つ。実行内容はURLのフラグメントに載せるので、claude.aiのサーバーへは
  送られない
- 拡張機能は、組織の切替（Cookie）、3ページのエクスポート操作、ダウンロードのstagingへの振り分け、
  manifestの出力を行う
- 取得の操作が一定の間隔で並ばないよう、遷移の完了から操作までの待ち（2〜4秒）と、ボタンや
  選択肢を押す前の待ち（0.5〜1.5秒）は毎回一様乱数で選ぶ
- 拡張機能が作業タブの中で行う処理（画面の読み取り・押す操作・APIの読み取り）には、処理の中の
  待ちの上限（最長70秒）とは別に、実行ページの側にも応答を待つ上限（180秒）を置く。上限までに
  応答が無ければ、その処理を失敗として扱って先へ進む（作業タブが応答しない間、失敗も記録も
  残らないまま待ち続けないため）。CSVの取得の操作ではその種別を`page did not respond`の失敗にして
  作業タブを替え（§14.3）、領収書の取得では§14.6の扱いに従う。ページの状態の見回り（ログインと
  外部セキュリティ検証を人が済ませるのを待つ間）では、読めなかったものとして見回りを続ける
- ログインの確認（`--check-login`）では、拡張機能がclaude.aiを開いてページの状態・API
  （`/api/organizations`）の読み取り・セッションのCookie（`sessionKey`）の期限を`session.json`に
  書き、CLIがプロファイルごとに有効・期限間近・無効・不明を判定する。人の操作は待たない。
  取得の最後にもCookieの期限だけを書き、CLIが1行添える
- 再ログイン（`--login`）では、拡張機能がセッションのCookie（名前が`sessionKey`で始まるもの）を
  消してからログイン画面を開く。有効なセッションのままログイン画面を開くとアプリへ戻されて
  再認証にならないため、期限の前に更新するには先に消す。Cookieを消すのは、拡張機能が実行ページに
  出す「ログインし直す」を人が押したときだけで、トリガーURLの指示だけでは消さない
- 対象月は2モードだけ: 当月（支出は「今月」・旧表記の「月累計」と英語の「Month to date」も認識・
  Claude Codeは表示中の月）と前月（支出は「先月」・
  Claude Codeは月送り1回）。ツールが対応するのは当月と前月のみで、それより前の月は
  従来どおり手動のダウンロードで置く
- 取得できる時期はUTCの日付で決める（Step 55）。claude.aiのエクスポートの期間はUTC基準で、支出
  レポートの「今月」はUTCで完了した日まで、membersとClaude Code analyticsの取得日はUTCの日付に
  なる。ツールの当月・前月は実行機のローカル日付で決まる（`resolve_mode`）ので、UTCの今日が
  ローカルの月に追いつく前に取ると別の月の期間で届く（支出レポートとmembersは§14.3の検証で止まり、
  Claude Code analyticsは画面の表示月の名前で検証を通り、取得日が期間の外なので終了日の置き換えが
  働かず月末日の名前のまま当月に置かれうる）。当月モードはUTCの今日の年月がローカルの年月と同じで
  日が2以上のとき（当月にUTCで完了した日がある）、前月モードはUTCの今日の年月がローカルの年月と
  同じとき（UTCでも前月が終わっている）だけ取得し、それ以外はChromeを起動せずに理由を表示する。
  理由は3通り: 必要なUTCの時点（当月モードは対象月の2日0:00 UTC、前月モードは対象月の翌月の
  1日0:00 UTC）にまだ達していないときは「取得できる時刻」（その時点をローカル時刻に直したもの。
  UTCより東の1日・2日の朝のほか、UTCとローカルが同じ年月の1日も含む）、UTCが先に翌月へ進んで
  いるとき（UTCより西のローカルの月末の夜）は、当月モードなら「ローカルが翌月になってから前月
  モードで取る」、前月モードなら「claude.aiの先月はもう別の月なので手動で置く」（待っても取れる
  ようにならない）。`--month`を省略した実行は終了コード0（取るものが無いだけで失敗ではなく、
  定期実行が誤って通知しない）、`--month`を明示した実行は1（頼まれた月を取れていない）。`--dry-run`も
  同じ表示で、`--import`はrun.jsonの月で検証するので対象外。プロファイルは順に起動するので、
  各プロファイルの起動直前にも判定し直す: いまのローカル日付で`resolve_mode`を引き直して計画と
  同じモード・月になり、かつ時期の規則を満たすときだけ起動し、そうでなければ対象月を変えずに
  そのプロファイルを失敗にする（取得の途中でUTCの月が変わる、UTCとローカルが同時に翌月へ進む、
  など月末の0:00（UTC）の直前に始めた実行のため）。日本時間では当月は2日9:00以降、前月は1日
  9:00以降になる
- Playwright・Chrome remote debugging（CDP）・headlessは使わない。自動操作下では外部セキュリティ
  検証が反復して管理画面へ安定して到達できず、ダウンロード時にブラウザが異常終了することもある
  ため、素のChromeと拡張機能の組み合わせだけを使う
- OS依存はChromeの場所（OSごとの既定の場所か`claude_export.chrome_path`）、プロセスの列挙・
  終了、プロファイルのロック（Unixはflock、Windowsはmsvcrt.locking）の3箇所に閉じる。macOSで
  実機検証し、Linux・Windowsは設計上動く想定（実機は未検証。ロックとプロセスの一覧の解析は
  CIの3 OSでテストする）

### 14.2 守ること

- ID・パスワードを受け取らない。ログインと外部セキュリティ検証は人が行い、自動化・回避しない
  （画面に要操作を表示して待つ）
- 利用者の通常のブラウザプロファイルには触れず、ツールが作った専用プロファイルだけを使う。
  専用プロファイルの設定（Preferences）に書くのは、claude.aiと領収書のページ
  （`invoice.stripe.com`。§14.6）からの自動ダウンロードの許可と、ダウンロードの確認を出さない
  こと・ダウンロード先（staging）だけで、他の項目は保つ
- claude.ai上で押すのは、CSVの取得の操作（エクスポートのボタン・支出レポートの期間の選択と
  ダウンロード・Claude Codeの月送り）と、領収書の取得で請求書の表の続きを読み込むボタンだけで、
  シート・credit・プラン・支払いの設定を変更する操作を持たない。claude.aiの外で操作するのは
  領収書のページだけで、押すのは領収書のダウンロードのボタンだけ（§14.6）
- 拡張機能がページの中で行う処理（画面の読み取り・押す操作・APIの読み取り）は、どれも最初に、
  そのページが想定したページであることを確かめ、違えば何もしない。想定するページは、CSVの
  取得の操作がそれぞれの管理画面（スキーム・ホスト・パス）、領収書の取得が§14.6に定めるページ、
  ページの状態の確認・組織一覧・ログインの確認がclaude.ai（スキーム・ホスト。パスは問わない）
- セッションのCookieは期限だけを見て、値はファイルにもログにも書き出さない。Cookieを
  書き換えるのは組織の切替（`lastActiveOrg`）と、`--login`で人が実行ページのボタンを押したときの
  セッションのCookieの削除だけ
- トリガーURLと実行ページは外部のページからも開けるので、拡張機能は指示の出どころを
  確かめられない前提で設計する。状態を壊す操作（セッションのCookieの削除）は実行ページで人の操作を
  待つ。取得・領収書の取得・組織一覧・ログインの確認は、組織の切替を除けば画面の読み取りと
  stagingへの保存だけなので、指示だけで動かす（無人の定期取得では人を待てない）。コマンドから
  拡張機能へ認証つきで指示を渡す経路（native messaging・localhostの受け口）は、拡張機能がやりとり
  する相手をclaude.aiと領収書のページ（`invoice.stripe.com`）に限る方針と両立しないので採らない
  （領収書のPDFはブラウザが配信元から受け取り、拡張機能は配信元とやりとりしない）
- ダウンロード先は専用のstagingで、利用者のDownloadsや既存ファイルを変更・削除しない
- 別組織のデータを保存しないため、組織切替の確認が取れない組織は丸ごと飛ばす。切替の直後
  だけでなく支出レポートとClaude Codeのページを開くたびにも確かめ、取れなければその種別を
  飛ばす（ログインし直すと表示する組織が変わることがあるため）。CSVの配置の前にはファイル名の
  組織UUIDも設定の`org_id`と照合する（§14.3の検証。領収書の取得の確認は§14.6）
- 同じプロファイルを2つの実行が同時に使わない。CLIは取得・`--list-orgs`・`--check-login`・
  `--finish-setup`の間、`<staging_dir>/<profile>.lock`にOSのファイルロック（Unixはflock、Windowsは
  msvcrt.locking）を取り、別の実行が持っていれば止める。ロックは実行が終わると（異常終了を
  含めて）OSが外すので、取り残されたロックという状態は無く、ファイルは消さず空のまま残る。
  ロックを掛けられない環境（ネットワークのファイルシステム等）ではロック無しで進めずに止める。
  拡張機能もsessionストレージの`activeRun`で、同じChromeで進行中の別の実行があれば新しい
  実行を始めない（記録の時刻は、途中経過を書くたびと、領収書を1件処理するたびに更新し、最後の
  更新から1時間を超えた記録は無視する。何も書かない`--login`は対象外）
- 終了させるのは、プロファイル（`--user-data-dir`）が一致し、実行ファイルが起動に使ったものと
  一致するか名前にchrome / chromiumを含むプロセスだけ（Linuxの`google-chrome`はラッパー
  スクリプトで、プロセスには実体のパスが見えるため）。強制終了の前に列挙し直し、まだ一致して
  いるものだけを対象にする（待つ間に終わったpidが別のプロセスに再利用されていても終了させない）

### 14.3 manifestと配置

stagingの配置（run.jsonはCLI、それ以外は拡張機能が書く）:

```text
<staging_dir>/<run_id>/run.json                   起動の前に書くその実行の計画
<staging_dir>/<run_id>/progress.json              各手順の後に上書きする途中経過
<staging_dir>/<run_id>/session.json               ログインセッションの観測（--check-login と、取得のmanifestの前）
<staging_dir>/<run_id>/manifest.json              最後に書く結果（CLIはこれを待つ）
<staging_dir>/<run_id>/<dir>/<kind_dir>/<元ファイル名>
<staging_dir>/<run_id>/orgs.json                  組織一覧（--list-orgs）のとき
<staging_dir>/<profile>.lock                      OSのファイルロックの対象（空のまま残る）
```

`dir`は`<org>`か`<org>/<workspace>`（区切りはOSによらず`/`）、`kind_dir`は種別の入力
サブディレクトリ（members→`members`、spend→`spend`、code→`code-analytics`）。`run_id`は
`<profile>-<mode>-<YYYYMMDD-HHMMSS>`（ローカル時刻）。stagingを既定のダウンロード先にし、
manifest.json・progress.json・orgs.json・session.jsonは
`download`に`<run_id>/<固定名>`を直接指定し、返却IDだけを追跡する。listener登録後の検索で、
ID返却前に保存が完了した場合も拾う。JSONは共有routingを操作せず、開始前に
`jsonDownload:<Blob URL>`を独立したstorage.sessionキーとして登録し、
自拡張IDとURLが完全一致する場合だけ登録済みの相対名とoverwriteをbackgroundで指定する。
完了後は期待パスとの終端一致を確認し、登録削除とBlob URL解放を行う。登録・削除失敗でもURLを解放し、
後片付け失敗で元の例外を隠さない。

CSVのダウンロードの扱い:

取得対象は、保存先を設定した後に claude.ai のページが開始した所定の CSV ダウンロードである。
別の claude.ai タブから先に届く同種のダウンロードは識別できない。
追加の識別方法を検討する条件は [BACKLOG](../BACKLOG.md) の項目1を参照。

- claude.aiのCSVは、ページのスクリプトがデータを受け取ってから作るダウンロードで、Chromeには
  URLが`blob:https://claude.ai/`で始まるものとして見える。合成のページの検証では、この形の
  ダウンロードは、ページがデータを受け取る前に、別のページへ移るか、読み込み直すか、タブを
  閉じると、作られなかった（[検証記録](../download-probe.md)）
- CSVの取得中は、routingを置いた後に始まった（Chromeが記録する開始時刻で比べる）、この形の
  ダウンロードだけを、routingのprefixの下へ元のファイル名のまま振り分ける。routingを置く前に
  始まっていたダウンロードは、振り分けず、受け取らず、見張りを続ける。routingを置いた後に
  始まった最初のダウンロードがこの形なら、そのCSVとして受け取り、別の形なら、待たずにその
  種別を`unexpected download source`の失敗にする（組織の置き場にも入れない）
- 拡張機能はCSVごとに管理画面のページを開き直し、1つのページでは1回だけ押す。前のページで
  押した分のうち、ページを離れる前に作られたものは、次のroutingを置く前に始まっているので
  受け取らない。離れた時点でデータを受け取っていなかったものは、blobの形なら作られず、別の
  形なら受け取らない
- ダウンロードの見張りを始めてから120秒以内（ボタンが押せるようになるのを待つ時間を含む）に
  開始を確認できなければ、作業タブを閉じ、新しい作業タブで続ける（始まらなかったページを、
  タブの履歴にも残さない）。その種別は`download did not start`の失敗にし、残りの種別と組織は
  通常どおり取得する。CSVの取得の操作が応答の上限（§14.1）に掛かったときも、同じく作業タブを
  替える（押したかどうかが分からない処理を抱えたタブを残さない）
- Claude CodeのCSVは、開始を確認できなかったとき、新しい作業タブでページを開き直して1回だけ
  取り直す（ページの描画の途中に押した操作は無視されることがあるため）。取り直すのは、押す
  処理が返った後に開始を確認できなかったときだけで、押す処理そのものが応答の上限に掛かった
  ときは、作業タブを替えるだけで取り直さない。結果には、取り直した後の成否だけを1件記録する
  （1回目に開始を確認できなかったことは経過の記録に残す）。取り直しても開始を確認できなければ
  失敗にし、その実行の残りの組織では取り直さない（開始を待つ時間が重なるのを抑える。待ちの
  合計がCLIの待機の上限を超えたときは、§14.4の時間切れの扱いになる）
- 開始後の完了待ちの時間切れと、ボタンが見つからないなどの失敗では、作業タブを保ったまま次の
  取得へ進む
- claude.aiを開いた別のタブが作ったダウンロードが先に届く場合の識別は残課題

```json
{
  "run_id": "corp-previous-20261007-110009",
  "mode": "previous",
  "finished_at": "2026-10-07T02:00:49.000Z",
  "results": [
    {"dir": "example/main", "kind": "members", "ok": true, "filename": "members-...-2026-10-07.csv"},
    {"dir": "example/main", "kind": "spend", "ok": true, "filename": "spend-report-...-2026-09-01-to-2026-09-30.csv", "range": "2026-09-01 to 2026-09-30"},
    {"dir": "example/main", "kind": "code", "ok": false, "reason": "export button not present after 60s"}
  ],
  "log": ["..."]
}
```

- 壊れたJSON・`results`の欠落・オブジェクトでない要素は読み込みを止める。`ok`でもファイル名が
  無い（またはディレクトリ・ドライブ・`:`を含む）結果は失敗として扱う
- manifestの`dir`は計画の (配置先, 種別) と突き合わせるだけで、パスは常に計画の側から組む。
  計画にあってmanifestに無い組み合わせは「結果なし」の失敗、計画に無い結果は捨てる
- 拡張機能は`results`をspecの全 (org, kind) について1件ずつ書く。組織の切替を確認できずに
  飛ばした組織は、そのすべてのkindを`organization switch not confirmed`の失敗にする。支出
  レポートやClaude Codeのページで組織を確認できなければ、そのkindだけを同じ理由の失敗にする。
  `filename`はChromeが保存したファイルのbasename
- progress.jsonはmanifestと同じ形に`"status": "running"`を付けたもの。CLIは待機中に読めた
  ものから、増えた結果を1行ずつ表示する（書きかけで読めないmanifestは待ち続ける）
- run.jsonは`{run_id, profile, mode, month, created_at, spec}`。`--import <run_id>`はこれから
  計画を組み直し、Chromeに触れずに検証・配置だけを行う。対象はspecの (dir, uuid) を設定の
  対象と突き合わせて決め（設定に無いdirや、設定とUUIDが違うdirがあれば止める）、配置先は
  設定から組む。検証はその実行の対象月で行う（取り込む日の当月ではない）
- 組織一覧（`--list-orgs`）のrun_idは`<profile>-list-orgs-<YYYYMMDD-HHMMSS>`、specは
  `{run_id, action: "list-orgs"}`。拡張機能はclaude.aiのタブで`/api/organizations`を読み、
  orgs.jsonに`[{uuid, name, rate_limit_tier, plan}]`（planは`plan_display_name`。無い値は
  null）を書く。取得できなければ`{"error": 理由}`を書く。APIの読み取りには10秒の上限を付ける
- ログインの確認（`--check-login`）のrun_idは`<profile>-check-login-<YYYYMMDD-HHMMSS>`、specは
  `{run_id, action: "check-login"}`。拡張機能は`session.json`に`{run_id, checked_at,
  cookie_found, cookie_expires_at, page, api, log}`を書く。`page`は`app`・`login`・`challenge`・
  `unknown`、`api`は`{ok: true, status, organizations}`（件数だけ）・`{ok: false, status, reason}`・
  null。取得でもmanifest.jsonの前に、Cookieの期限だけを同じ形（`page`・`api`はnull）で書く
  （補助の情報なので、その失敗では取得を落とさない）
- 再ログイン（`--login`）のrun_idは`<profile>-login-<YYYYMMDD-HHMMSS>`、specは
  `{run_id, action: "login"}`。CLIは実行ディレクトリを作らず、ロックも取らない。拡張機能は
  stagingに何も書かず、進行中の実行の記録（`activeRun`）による拒否と登録の対象にもしない
  （ログイン待ちで止まった取得が同じChromeに残っていても再ログインできる）。run_idを開始済み
  として記録してから実行ページにボタンを出し、押されるまで待つ（時間の上限は無く、再読み込みでは
  開始済みとしてボタンを出さない）。押されたらセッションのCookieを消し、作業タブでログイン画面を開く

検証（最初に外れた理由を表示する）:

1. ファイルが存在し、空でない
2. 先頭行のヘッダに、種別ごとの必須の正準列がすべてある（照合は`columns.<種別>`のエイリアスと、
   分析の読み込みと同じ正規化で行い、欠けていれば最初の1列を理由にする）。先頭行は64 KiBまで
   読み、それを超えるものは途中で切れたヘッダとして失敗にする
   - members・支出レポート: 分析の読み込みが必須にする列（`ingest.REQUIRED_COLUMNS`。membersは
     email・seat_type、支出レポートはemail・model・prompt_tokens・completion_tokens）
   - Claude Code analytics: emailと月間のLoC（`loc_with_cc`）。エクスポートはこの2列で、
     支出レポートとの取り違えをLoCの列の有無で止める
3. membersと支出レポートは、ファイル名に組織UUIDの形が含まれていれば設定の`org_id`と同じ
   （大文字小文字は区別しない）。Claude Code analyticsのファイル名にはUUIDが入らないので見ない
4. ファイル名の期間が対象月に合う
   - 支出レポート: 期間付きで、開始が対象月の1日・終了が対象月の末日以前
   - Claude Code analytics: 期間付きで、開始が対象月の1日（終了日は部分月でも月末日になるので見ない）
   - members: スナップショットの日付が対象月の1日以降（前月モードでは当日＝翌月の日付になる）

配置:

- 配置先は`input/<org>/[<workspace>/]<kind_dir>/<元ファイル名>`。元のファイル名のまま置くので、
  分析側の期間の解釈（`ingest.file_period`）がそのまま効く
  - 例外: 当月モードのClaude Code analyticsは、ファイル名の期間の終了日を取得日に置き換えた名前で
    置く（Step 54。`claude_export.placement_name`）。エクスポートは部分月でも終了日が月末日で届くが、
    分析は終了日をスナップショットの時点に使う（`ingest.code_snapshots`）ため。取得日はUTCの日付
    （同じ実行のmembersのファイル名の日付と揃う）で、取得ではrun.jsonの`created_at`と同じ時刻から、
    `--import`では`created_at`から求める。取得日が期間の外か終了日と同じとき、前月モード、他の
    種別は元の名前のまま。検証はstagingの元の名前のファイルに対して行い、stagingの名前は変えない
- 組織ディレクトリ（入れ子レイアウトならworkspaceのディレクトリ）が無ければ配置しない
  （`init-org`で作ってから）。設定の綴り違いで新しい組織ができるのを防ぐ。種別のディレクトリは
  無ければ作る
- バイトのままコピーし、同じディレクトリの一時名から置き換える。同名は上書きする（同じ日の
  再取得は新しいスナップショット）
- 検証に通らないファイルは配置しない

### 14.4 フォールバック

- 失敗した種別は理由を表示し、ダウンロードしたファイルはstagingに残す
- 手動でダウンロードして従来どおり`input/`へ置けば分析は動く。分析そのものをブラウザに依存させない
- タイムアウト時はChromeを終了させず、ブラウザに出ている要操作の表示を確認するよう案内する。
  人の操作で取得が続いてmanifestが書かれたら、`--import <run_id>`で検証・配置だけをやり直す

### 14.5 定期実行の雛形（macOS launchd）

定期実行と通知はツールの機能にせず、`examples/launchd/`に置く雛形（Step 56）で行う。wheelには
入れない（利用者はリポジトリから取る）。CLIにインストールのサブコマンドも持たせない（OS固有の
インストール処理をツールに持ち込まないため）。

- 構成は4ファイル。`collect.zsh`（本体）、`seat-analyzer.collect-weekly.plist`・
  `seat-analyzer.collect-monthly.plist`（launchdのジョブ定義。パスは`__HOME__`・`__WORKSPACE__`の
  プレースホルダ。launchdは`~`や環境変数をパスに展開しない）、`install.zsh`（プレースホルダを埋めて
  `~/Library/LaunchAgents/`に置き`launchctl bootstrap`する。再実行は入れ替え、`--uninstall`は
  bootoutとplistの削除。ワークスペースに`config.yaml`が無ければ止める。
  埋める値をXMLとしてエスケープし、`plutil -lint`を通してからplistを置く。
  本体は`~/.seat-analyzer/scheduled/`へ写すので、実行時にリポジトリは要らない）
- 本体の動き: 引数はweekly / monthly。作業ディレクトリはplistの`WorkingDirectory`（ワークスペース）を
  そのまま使う。zshは`-f`で起動し、`.zshenv`も読まない。launchdが起動するzshは
  `.zprofile`・`.zshrc`を読まないので、コマンドの場所はplistの
  `EnvironmentVariables`で与える: PATHは`__HOME__/.local/bin`（`uv tool install`の置き場所）・
  Homebrew・OS標準の順、コマンドは`SEAT_ANALYZER_CMD`（既定`seat-analyzer`。開発機のように
  `uv run seat-analyzer`にもできる。本体はzshの`${=SEAT_ANALYZER_CMD}`で空白で単語に分けて
  実行する。引用符は解釈せず、空白を含むパスは非対応＝`uv tool install`の置き場所に空白は無く、
  必要ならsymlinkで避ける）。`PYTHONUNBUFFERED=1`で標準出力・標準エラーのログの行の順序を保つ。
  weeklyは`collect --source claude`（当月）、monthlyは`--month <前月>`（前月はzshの算術で求め、
  macOS固有の`date -v`は使わない）。どちらもそのあと`--check-login`。取得か`--check-login`の
  終了コードが0でなければmacOSの通知（`osascript`の`display notification`）を出し、全体の終了コードを
  1にする（出力の文字列は解釈しない。`--check-login`の1は期限間近・無効・不明・時間切れ・設定未完了・
  使用中を含み、通知の文はログを見るよう促すだけにする）。ログはlaunchdが`~/.seat-analyzer/logs/`へ
  追記する。`SEAT_ANALYZER_INPUT_DIR`があれば`--input-dir`に渡す（一時ディレクトリへ配置して試す）
- 既定の時刻は週次が日曜2:00、月次が毎月2日2:00（ローカル時刻）。どのタイムゾーンでも、月次の
  2日2:00はUTCで当月の1日か2日に入るので前月を取れる。週次が1日か2日に当たる日曜は、タイム
  ゾーンによってはツールの時期の判定（§14.1・Step 55）が「まだ」と表示して取得せずに終わる
  （UTC+14では2日2:00がUTCの1日12:00、UTC-12では2日14:00）。雛形は日付の規則を持たない
- plistは`caffeinate -is`（実行中の再スリープを止める。`-s`はAC電源のとき有効）→`lockf -k`（週次と
  月次が同じ時刻に重なっても順番に実行する。既定でロックが外れるまで待つ）→`/bin/zsh -f`の順に包む
- 起床の予約（`pmset`）は持たない。無人で予約するにはsudoersの変更が要るため。スリープするMacの
  扱いはdocs/setup.mdで案内する（電源接続時にスリープしない設定にするか、`sudo pmset repeat
  wakeorpoweron`を1回手で登録する。`pmset repeat`は1件しか持てない）。あわせてlaunchdの前提も
  書く: LaunchAgentsはGUIにログインした状態でだけ動く（電源投入後にログイン画面で止まっていれば
  動かない）、スリープ中に過ぎた予定は起床後に1回だけまとめて実行される、対象月は実行した時点の
  日付で決まる（長く止まっていた分の遡及はしない。予定した月が過ぎていれば手動で置く）
- 雛形に個人のパス・ラベル・組織名を含めない。ラベルは`seat-analyzer.collect-weekly`・
  `seat-analyzer.collect-monthly`
- テスト: plistの雛形を`plistlib`で読めること・必要なキーとプレースホルダだけを含むことを全OSで見る。
  `zsh`がある環境では`zsh -n`で構文を見る。Windows以外でzshがあれば偽の`seat-analyzer`をPATHに
  置いて、weekly / monthlyの呼び出し列と終了コード（取得か`--check-login`の失敗で1）を見る。
  偽のコマンドは`SEAT_ANALYZER_CMD`の単語分割（複数語）も確かめる。macOSでは偽の`launchctl`と
  一時的なHOMEで、`install.zsh`の配置・置換・再実行・`--uninstall`を見る

### 14.6 領収書の取得

管理画面の請求のページ（`/admin-settings/billing`）に並ぶ請求書ごとの領収書（PDF）を、人が行うのと
同じ操作（請求書の「表示」のリンク先で「領収書をダウンロード」を押す）で`collect --source receipt`が
取得し、指定したフォルダへ置く。分析の入力ではない（`input/`へは置かず、分析は領収書を読まない）。
専用プロファイル・拡張機能・staging・プロファイルのロック・ログインの扱いは、CSVの取得と共有する。

対象と期間:

- 対象は`claude_export`（`profile`と`org_id`）を書いた組織／workspace。CSVの取得と同じ設定を使い、
  設定キーは足さない（`kinds`はCSVの種別なので見ない）。`--org`は複数指定でき、省略時は全対象。
  workspaceを持つ組織は、`claude_export`を書いた全workspaceを取る（workspace単位の指定は持たない。
  `--profile`を指定すると、そのプロファイルを使う対象に絞る）
- 期間は`--month YYYY-MM`（その月の1日から末日）か`--date YYYY-MM-DD`（その日）のどちらか一方を
  必ず指定する。実行機の今日の月より先の月と、今日より先の日は指定できない（当月は指定でき、
  その時点で表に載っている請求書が対象になる）。当月・前月に限らず、請求のページの表に
  載っている請求書が対象になる
- 請求書がいつのものかは、表の「日付」の列に表示された日付で決める（画面の表示のままで、
  タイムゾーンの換算はしない）
- 保存先は`--output-dir`で必ず指定する（既定の置き場は持たない。領収書の渡し先は利用者ごとに
  違い、分析のワークスペースに置く理由が無いため）。無ければ配置のときに作る（`--dry-run`では
  作らない）
- 置く名前に入れるスペースの名前（`<組織>`か`<組織>-<workspace>`）が、設定した全対象のうちの
  違うスペースのあいだで同じになるときは、計画の時点で止める（完全に同じ名前のほか、
  大文字小文字と文字の合成の違いだけの名前も同じとして扱う）

拡張機能の操作（スペースごと。1つのスペースの失敗で残りを飛ばさない）:

1. 組織を切り替えて確かめる（§14.2）。請求のページを開いた後にも確かめ、取れなければその
   スペースを飛ばす。請求のページにいる間は、組織の通信に加えて、請求の通信（請求書の一覧など、
   URLに組織のUUIDを含むもの）も見張り（ページが行う通信のURLに含まれる組織のUUIDを見るだけで、
   呼び出しはしない）、対象と違うUUIDが現れたらそのスペースを失敗にする
2. 請求のページで請求書の表を読む。請求書の表は、行に領収書のページへのリンク（下の「開く
   リンクと、押す前の確認」）を持つ表とし、列の位置や見出しの文字には頼らない。この条件に
   合う表がちょうど1つであることを求める。表の行の数が3秒変わらなくなるまで待ってから読む
3. 表は一定の件数ずつ表示されるので、表にある最も古い日付が期間の開始日より前になるか、
   続きが無いと確かめられるまで、続きを読み込む（下の「続きの読み込み」）
4. 読み込みを終えた表から、行ごとの日付とリンクを1回の読み取りで組にして確定する（表を
   離れた後に、行の位置で対応を作り直さない）
5. 日付が期間に入る行を、表の並びの順に1件ずつ処理する。リンク先を作業タブで開き、「領収書を
   ダウンロード」のボタンを待って（上限30秒）押し、ダウンロードの完了を待つ（上限120秒）。
   ボタンが現れない請求書（領収書の無いもの）は、その1件を失敗にして次へ進む
6. スペースごとの結果をprogress.jsonへ、最後にmanifest.jsonへ書く

作業タブの中の処理が上限（§14.1）までに応答しないときは、表の読み取りと続きの読み込みでは
そのスペースを、領収書のボタンを待つ処理ではその1件を、ページを読めなかったものとして失敗にする。
領収書のボタンを押す処理では、押したかどうかが分からないものとして扱う（下の「ダウンロードの
扱い」）。

開くリンクと、押す前の確認:

- 行の領収書のページは、その行にある`https://invoice.stripe.com/i/`で始まるリンクとする。
  期間に入る行にこの形のリンクがちょうど1つあるときだけ開き、無い・2つ以上あるときは
  その1件を失敗にする。リンクは押さず、そのURLを作業タブで開く
- 開いた後、作業タブのURLが開こうとしたURLと同じ（スキーム・ホスト・パス・クエリ。
  フラグメントが付いていれば違うものとして扱う）であることを確かめる。遷移が上限（60秒）
  までに終わらないとき・別のURLになっているときは、その1件を失敗にする
- ページの中の処理が最初に確かめるページ（§14.2）は、表の読み取りと続きの読み込みが請求の
  ページ（`https://claude.ai/admin-settings/billing`）、領収書のボタンを探す処理と押す処理が
  開こうとした請求書のURL（上と同じ比べ方）
- 領収書のページにフォームか入力欄が1つでもあれば、何も押さずにその1件を失敗にする
- 領収書のボタンと続きの読み込みのボタンは、文字が完全一致する要素がちょうど1つで、表示されて
  いて無効でなく、`button`要素で、フォームに結び付いていないときだけ押す。満たさなければ
  押さずに失敗にする。表示されているかは、その要素のCSSの`visibility`が`visible`で大きさが
  正であることで、無効でないかは、フォームの部品としての無効（祖先の`fieldset`によるものを
  含む）とその要素の`aria-disabled`で判定する（透明度と、祖先の`aria-disabled`は見ない）

続きの読み込み:

- 請求書の表の区画は、表を含む要素のうち、見出しをちょうど1つ含む最も外側のものとする。
  区画を決められなければ、そのスペースを失敗にする
- 「さらに読み込む」（英語は`Load more`）のボタンは区画の中だけで探す。区画の中に、この文字に
  一致しないボタンがあるときは、そのスペースを失敗にする（表記が変わったときに、続きを
  読まないまま終えないため）
- 区画の中のボタンの有無は、表の行の数が3秒変わらなくなってから見る（最初に読むときも、
  続きを読み込んだ後も同じ）。その後、区画の中にボタンが無い状態が3秒続いたら、続きは無い
  ものとする
- 押した後は行の数が増えるのを待つ（上限30秒）。増えなければ失敗にする。押す回数は50回を
  上限にし、超えたら失敗にする

ダウンロードの扱い:

- 領収書のボタンを押す直前にダウンロードの見張りを始め、その後に最初に始まった1件を、その行の
  領収書とする。保存された場所がその実行のstagingの置き場であることを確かめ、Chromeが完了と
  報告した大きさを記録する
- 押した後、上限までにダウンロードが始まらない・終わらない・中断されたとき、押したかどうかが
  分からないとき、保存された場所が想定と違うときは、その1件を失敗にし、その実行の残りの行と
  残りのスペースを処理せずに失敗にして終える（遅れて届いたファイルを、後の行の領収書として
  取り違えないため。取り直せば続きを取得できる）
- ファイル名は、英数字と`.`・`_`・`-`だけの`.pdf`の名前に限る。それ以外の名前で届いたときは、
  名前を記録せずにその1件を失敗にする
- 同じスペースの中で、すでに受け取ったのと同じ名前（大文字小文字を区別しない）のファイルが
  届いたときは、両方の行を失敗にする

取りこぼさないための規則（黙って0件にせず、失敗にして理由を残す）:

- 請求書の表が見つからない・2つ以上あるスペースは失敗にする（請求書が1件も無いスペースも
  同じ扱いになる）
- 表の行の数が上限（60秒）までに落ち着かないスペースは失敗にする
- 行の日付は、行のセルのうち日付として読めるものの、最も左のセルの日付とする（請求の日付の
  右に、期限などの別の日付が並ぶ行があるため）。日付として読めるセルが1つも無い行がある
  スペースは失敗にする（その行が期間に入るかを決められないため）。対応する書式は
  `YYYY年M月D日`と、英語の`Mon D, YYYY`（月名は略称と正式名）。日本語表示で実機検証し、
  英語表示は表記を併記するが実機は未検証

押す操作と記録の規則:

- claude.aiの請求のページで押すのは「さらに読み込む」だけ、領収書のページで押すのは「領収書を
  ダウンロード」（英語は`Download receipt`）だけ。プランの変更・支払い方法・請求先・支払い・
  解約に関わる操作は持たない
- 請求書の一覧を得るためにAPIを直接呼ばない（§4.2。画面の表を読む）
- 請求書のURLは、知っていれば請求書を開けるものとして扱い、パスとクエリをprogress.json・
  manifest.json・session.json・run.json・実行ページのログ・コマンドの出力に書かない（書くのは
  ホスト名まで）。金額とシート数も書かない
- 領収書の取得で、拡張機能が経過の記録（`log`と実行ページの表示）と失敗の理由に書くのは、
  `run_id`・記録の時刻・スペースの名前・日付・行や件数の数・待ち時間・検査を通ったファイル名と
  大きさ・決まった語の理由と手順の名前・組織の確認で見えたUUIDの先頭・開いたclaude.aiの
  管理画面のパス・ログインのCookieの数と期限だけ（JSONの定義済みの項目は、それぞれの形のとおり。
  拡張機能の起動の経路の診断は、請求のページを開く前の記録で、この決まりの対象外）。請求の
  ページと領収書のページから読んだ文字、ブラウザが返すエラーの文とスタックは記録せず、決まった
  語の理由に置き換える。CLIも、決まった語に無い理由はそのまま表示せず、決まった文に置き換える
- 領収書1件ごとに、ボタンを待つ前・押す前・押す処理が返った後・ダウンロードを確かめた後に、
  手順の名前を経過の記録に残す（待ちが長引いたときに、どの手順で止まったかを記録の時刻から
  読めるようにする）
- 操作の前の待ち（§14.1の乱数）はCSVの取得と同じ

拡張機能の権限と連続ダウンロード:

- 拡張機能のホストの権限に`https://invoice.stripe.com/*`を足す。スクリプトを実行するのはclaude.aiと
  このホストのページだけで、PDFを配る別のホストには権限を持たない（ダウンロードはブラウザが行う）。
  権限は静的に宣言する。使う人だけが実行時に許可する方式（任意の権限）は、許可の操作とその状態の
  確認が増えるので採らない（拡張機能は専用プロファイルでしか動かず、このホストで押す操作は
  1つに限る）
- 専用プロファイルのPreferencesに、領収書のページからの自動ダウンロードの許可
  （`https://invoice.stripe.com:443,*`）を書く。同じタブから2件目以降の領収書を落とすときに、
  Chromeが確認を出して止めるため。`--finish-setup`がclaude.aiの分と一緒に書く
- 領収書の取得は、Chromeの起動前に、この許可が`--finish-setup`の書く値で入っていることを確かめ、
  そうでなければ起動せずに`collect --source claude --finish-setup <profile>`を案内する（この許可を
  書く前に作ったプロファイルは1回やり直す）。同梱の場所が変わらない更新では、拡張機能の読み込み
  直しは要らない（足した権限は、次にChromeを起動したときに有効になる）。CSVの取得の起動前の
  確認は変えない（この許可が無くてもCSVは取れる）
- 領収書ごとに新しいタブを開いて確認を避ける案は採らない（Chromeの制限の数え方に頼ることになる。
  CSVの取得と同じ設定の仕組みに揃える）

stagingとmanifest:

```text
<staging_dir>/<run_id>/run.json                   起動の前に書くその実行の計画
<staging_dir>/<run_id>/progress.json              スペースごとの途中経過
<staging_dir>/<run_id>/session.json               ログインセッションのCookieの期限（CSVの取得と同じ）
<staging_dir>/<run_id>/manifest.json              最後に書く結果（CLIはこれを待つ）
<staging_dir>/<run_id>/<dir>/receipts/<元ファイル名>
```

`run_id`は`<profile>-receipts-<YYYYMMDD-HHMMSS>`（ローカル時刻）、specは`{run_id, action:
"receipts", from, to, orgs: [{uuid, dir}]}`（`from`・`to`は期間の両端の日付）。拡張機能は、実行を
始める前（実行の登録・組織の切替・作業タブの作成より前）にspecを検査し、外れていれば何も
しない。`from`・`to`は実在する日付で、同じ日か、同じ月の1日と末日。`orgs`は1件以上で、`uuid`は
UUIDの形、`dir`はstagingの外を指さない名前で、重複しない。開くURL・押すボタン・保存先は
specから受け取らない。

run.jsonは`{run_id, profile, created_at, spec}`（その実行の計画の控え。配置のやり直しには
使わず、`collect --source claude --import`に領収書の`run_id`を渡すと、配置せずに終了コード1）。

```json
{
  "run_id": "corp-receipts-20261203-101500",
  "action": "receipts",
  "from": "2026-11-01",
  "to": "2026-11-30",
  "finished_at": "2026-12-03T01:16:40.000Z",
  "orgs": [
    {"dir": "example/main", "ok": true, "rows": 24, "matched": 2, "receipts": [
      {"date": "2026-11-18", "ok": true, "filename": "Receipt-0000-0000-0000.pdf", "size": 48213},
      {"date": "2026-11-02", "ok": false, "reason": "receipt button not found"}
    ]},
    {"dir": "example/second", "ok": false, "reason": "organization switch not confirmed"}
  ],
  "log": ["..."]
}
```

- `orgs`はspecの全スペースについて1件ずつ。スペースの`ok`は、組織の確認と表の読み取り
  （続きの読み込みを含む）まで終えたかどうかで、領収書ごとの成否は含めない。`ok`がfalseの
  スペースは`reason`を持ち、`receipts`を持たない
- `rows`は読み込んだ表の行の数、`matched`は日付が期間に入る行の数。`receipts`は期間に入る
  行ごとにちょうど1件（表の並びの順。処理せずに終えた行も失敗として1件持つ）で、`date`は表の
  日付をISO 8601の日付にしたもの、`filename`はChromeが保存したファイルのbasename、`size`は
  Chromeが完了と報告した大きさ（バイト）。`reason`は決まった語
- progress.jsonはmanifestと同じ形に`"status": "running"`を付け、`finished_at`の代わりに
  `updated_at`を持つもの（処理を終えたスペースまで）。CLIは途中経過の表示にだけ使い、検証と
  配置はmanifestで行う

CLIの検証と配置:

- manifestの`run_id`・`action`・`from`・`to`が実行の計画と同じであることを確かめる。スペースは
  計画の`dir`と突き合わせ、計画にあってmanifestに無いスペースは「結果なし」の失敗、計画に無い
  スペースは捨てる。同じ`dir`が2度現れるmanifestは読み込みを止める
- `ok`がfalseのスペースからは何も置かない。`ok`がtrueのスペースは、`receipts`の件数が`matched`と
  同じであることを確かめ、違えばそのスペースを失敗にして何も置かない
- 置く前に、スペースの成功した領収書の全件でファイル名の重なり（大文字小文字を区別しない）を
  調べ、重なった名前の領収書は1件も置かない
- 領収書ごとに、日付が期間に入ること、ファイル名が英数字と`.`・`_`・`-`だけの`.pdf`の名前で
  あること、stagingのファイルの大きさが`size`と同じで、先頭が`%PDF-`、末尾の空白と改行を
  除いた最後が`%%EOF`であることを確かめる（中身は解釈しない）
- 置く名前は`<日付>_<組織>[-<workspace>]_<元ファイル名>`（例:
  `2026-11-18_example-main_Receipt-0000-0000-0000.pdf`）。1つのフォルダに複数のスペース・月の
  領収書を置いても見分けられ、同じ日の複数の領収書は元の名前で分かれる
- 保存先に同じ名前があるときは、「取得済み」として成功にし、置かない（上書きしない。中身は
  比べない。置く名前に元のファイル名が入るので、同じ名前は同じ領収書として扱う）。置くときは、
  同じディレクトリに実行ごとに違う一時名で書いてから置き換える。保存先のほかのファイルには
  触れない
- 領収書1件ずつ、日付と、置いた名前か失敗の理由を表示する。期間に請求書が無いスペースは、
  その旨を表示して成功にする
- 終了コードは、すべてのスペースが成功し、失敗した領収書が無ければ0、それ以外は1

そのほか:

- `--dry-run`は計画（プロファイルごとの対象のスペース・期間・保存先）を表示して終わる
- 待機の上限は`claude_export.timeout_minutes`と`--timeout`（CSVの取得と同じ）。時間切れのときは
  終了コード1で、Chromeを終了させずに、ブラウザの表示を確かめてChromeを閉じてから取り直すよう
  案内する（必要なら`--timeout`を延ばす）。それ以外で終わったときは、`--keep-browser`が無ければ
  Chromeを終了させる。ダウンロードの扱いの打ち切りで終えた実行でChromeを残したときも、Chromeを
  閉じてから取り直すよう案内する。stagingからの配置のやり直し（`--import`）は持たない（取り直せば、
  置き終えた領収書は「取得済み」になる）
- 定期実行の雛形（§14.5）には含めない（保存先が利用者ごとに違い、請求の時期もスペースごとに違う）
- 請求書そのもののPDF（「請求書をダウンロード」）は取らない

## 15. GitHub collection

### 15.1 Config

```yaml
organizations:
  example:
    github_org: example-org
```

GitHub分析は組織ごとのopt-inとする。`organizations.<組織名>.github_org`を設定した組織だけが
対象で、収集・doctor検査・指標・出力のすべてが対象組織に限られる。未設定の組織はGitHub関連の
処理と警告の一切から除外される（対応表が無いこと自体を問題として報告しない）。

このゲートを持つのは消費側（doctor・指標）とし、対応表のloaderはゲートを持たない。loaderは
純粋な読み取りに徹し、「GitHub分析をするかどうか」の判断を呼び出し側へ残す。

### 15.2 認証

認証、確認可能な権限、利用可能な残量、Organization の参照可否を確認する。
すべての非公開リポジトリを参照できるかは検査しない。
`gh` を読み取り専用で使い、トークンを取り出さない。

### 15.3 自動発見

対象は参照できる範囲に限り、フォークとテンプレートを除く。アーカイブ済みは含める。PR は
merge された月で数えるので、収集までにアーカイブされたリポジトリでも、動いていた月の
実績であることは変わらない。

### 15.4 PR取得

指定月を1〜7日、8〜14日、15〜21日、22〜28日、残りの日に分けて検索する。
検索上限の1,000件を超える区間は日ごとに取り直す。日単位でも上限を超えた場合は
元の区間全体を未完了とし、結果を採用せずに停止する。完了した別の区間は再開時に利用できる。

検索は直列でページをたどる。利用上限に達した場合も停止し、完了区間から再開できる。

### 15.5 指標

```text
merged_pr_count:
  merge月に帰属

lead_time_hours:
  mergedAt - createdAt

summary:
  median
  P75
  P90
```

Draft期間は初期実装では含める。

対象者（母集団）は、その月にこの組織でシートを持つ人とする（2026-10-11 追加）。分析が採用した
メンバー一覧で`standard`か`premium`と確認できた人で、複数workspaceの組織は分析したworkspaceの
どれかで持てば対象になる。含めないのは`unassigned`、`unknown`（spendにいてmembersにいない人と、
シート種別を読めない人）、メンバー一覧に居ない人、未開始で分析から飛ばしたworkspaceだけで持つ人。
月内の在籍期間は復元しない（採用したメンバー一覧の時点で決まる）。

- 人ごとの行: 対象者のうち対応表にloginを持つ人（PR 0件の人も行を持つ）
- 組織全体の件数とlead time: 対象者のPRだけ（人ごとの行の合計）。対象者のloginに当たらない
  作成者（対応表に無い人と、対応表にあっても対象者でない人）と削除済みアカウントのPRは、
  件数の列にだけ残す
- 対象者が0人のときに対応表全体へ戻す代替は持たない
- 別のOrganizationでのPRは集計しない（そこで開発する人は対応表に`なし`と書く）

doctorの対応表の検査も同じ対象者だけを見る（入れ子の組織は開始済みworkspaceのメンバー一覧の
和集合）。

§28 の横断分析では、同じ人の変化を追うため、対象者と対応表を資料の対象月で固定する。
PR の範囲と §15.7 の帰属・重複除外には、集計する各月のキャッシュを使う。
この扱いを github-summary や §27 の月ごとの対象者に適用しない。

### 15.6 GitHubは参考情報

- V2 seat actionの必須条件にしない
- GitHub dataがなくても分析を成功させる
- 因果関係を断定しない
- 個人ランキングを作らない

### 15.7 コミット単位の帰属（行数）

PR 件数と所要時間は PR 作成者に、コミットの行数は作者の login で対応した対象者に帰属する。
PR の作成者と中のコミットの作者は別の人であることがある（引き継ぎ・共同作業）ので、
PR の additions / deletions を作成者に足さない。直接の対応がなく、
作者の login がない場合と `claude` の場合は、最初にマージされた PR の作成者が
対象者ならその人に帰属する（別の人の変更が混ざりうる）。その他の未対応の作者を
作成者に付け替えない。PR の集計対象外でも、中のコミットが対象になる場合がある。
上の例外を当てても対象者に帰属できないコミットは `unresolved` として件数だけ残し、
行数の合計に含めない。照合にメールアドレスと共著者は使わない
（同じアカウントに複数のアドレスが結び付くため、見分けるのは login）。

- 取得: 検索の GraphQL に`commits`を足し、PR ごとに oid・作者の login とメール・additions・
  deletions・committedDate を取る（§7.6）。1 回で取り切れない PR（総数が 1 回の上限を超える）は
  PR ごとに続きを辿る。コミットの親の数（マージコミットの判定）と、PR の mergeCommit の oid も
  取る。GitHub は PR のコミットを250件までしか返さない。コミットのメッセージ・ファイル一覧は
  問い合わせそのものに書かない。GitHub の GraphQL は約10秒で打ち切られるため、通常は検索の
  PR を10件・ネストしたコミットを50件にする。一時的な失敗（HTTP 502・503・504、応答待ちの
  打ち切り、本文が JSON でない200、時間切れを示す GraphQL のエラー）では、同じ位置から
  5件×20件、1件×10件と小さくして読み直す。PR 単位の続きは100・50・20件と縮める。
  最大3回・待ちは2秒と5秒で、成功した次のページは通常の大きさへ戻す。利用上限は時間切れより
  優先して止める。上限はページ数でなく受信件数の累計で見て、検索は1000件、コミットは250件を
  超えたら窓全体を未完了にする。次があるのに0件、または cursor が無いページでも止める
- 数えるコミット: 対象 repository の PR に含まれるコミットを oid で1つにまとめ、次を除いた
  ものを数える。PR の作成者の種別は見ない（Bot が作成した PR にも人のコミットが入りうるため）
  - マージコミット（親が2つ以上）。行数に、取り込んだ側の変更が含まれる
  - PR のマージで新しく作られたコミット（PR の`merge_commit_oid`のうち、その PR 自身の
    コミットに無いもの。squash マージなど）。元のコミットを既に数えている
  - 前の月までの PR に出ていたコミット（下の「月をまたぐ重複」）
- 対象 repository の範囲: 対象月のキャッシュの repository の一覧で決める。対象外 repository の
  PR は、対象月でも前の月でも、数える材料にも重複を除く材料にもしない。PR のマージで新しく
  作られたコミットの識別だけは、対象外 repository の PR も含めて、読んだキャッシュの全 PR を
  見る
- 帰属する PR と月: 同じコミットが複数の PR に出るとき（リリース用の PR など）は、最も早く
  merge された PR（`mergedAt`の昇順。同時刻は repository 名の小文字と番号の昇順）に帰属させ、
  その PR が merge された月に1回だけ数える
- 月をまたぐ重複: 対象月の前の`github.commit_lookback_months`（既定 3）か月のキャッシュを読み、
  そこの対象 repository の PR のコミットに出た oid は対象月で数えない（PR のマージで新しく
  作られたコミットも、上の規則で前の月の分まで除く）。前の月のキャッシュが無い・コミットを
  持たない（schema 1）・収集が完了していないときは、その月を挙げて、月をまたぐ重複を
  除けていないことを警告する

- 上限つき合計: 1 コミットの追加行が`github.large_commit_lines`（既定 5,000）を超える
  コミットは「大きな変更」として合計から外し、件数を別に数える（lock ファイル・生成物・
  外部コードの取り込みが行数の合計を決めてしまうため）。ファイル単位の除外はしない（PR ごとの
  追加の問い合わせが要り、「files を保存しない」を変えることになる）
- 母集団は §15.5 と同じ（その月にシートを持つ人）
- 数えられないもの: SHA が変わる操作（rebase でのマージ・cherry-pick）を経たコミットは、別の
  コミットとして数える。コミットが250件を超える PR は超えた分を数えられず、該当する PR の
  本数を警告する。コミットの行数の合計は PR の正味の差分とは一致しない（同じ行を書き直した
  コミットはどちらも数える）。共著者（`Co-authored-by`の行）の側にだけ対象者がいる
  コミットは、その人の成果に入らない（共著者はキャッシュに保存していない。保存するには
  形式の変更と取り直しが要り、1つのコミットを誰に数えるかの規則も増える）
- github-summary の末尾に列を足す。既存の列は変えない
  - `commit_count`: 数えたコミットの件数（大きな変更を含む）
  - `lines_added`・`lines_removed`: 数えたコミットの追加行・削除行の合計（大きな変更を含む）
  - `lines_added_capped`: 大きな変更を除いた追加行の合計
  - `large_commits`: 大きな変更の件数
  - `unresolved_author_commits`: 対象者に帰属できなかったコミットの件数（組織全体行のみ）
- コミットを持たないキャッシュ（schema 1）では新しい列を空欄にして、`collect`の再実行を案内する
  （`GH_COMMITS_MISSING`）

## 16. CLI

### 16.1 既存

```sh
uv run seat-analyzer analyze --month YYYY-MM
uv run seat-analyzer analyze --preview --days N
uv run seat-analyzer init-org <org>
```

### 16.2 段階追加

```sh
uv run seat-analyzer doctor --org <org> --month YYYY-MM --format text|json

uv run seat-analyzer cross-org --month YYYY-MM \
  [--config <file>] [--input-dir <dir>] [--output-dir <dir>]

uv run seat-analyzer analyze \
  --org <org> \
  --month YYYY-MM \
  --decision-version v1|v2

uv run seat-analyzer collect \
  --source claude \
  [--month YYYY-MM] \
  [--org <org> ...] \
  [--profile <name>] \
  [--dry-run] \
  [--keep-browser] \
  [--timeout <分>]

uv run seat-analyzer collect \
  --source claude \
  --import <run_id>

uv run seat-analyzer collect \
  --source claude \
  --setup|--finish-setup|--login|--list-orgs <profile>

uv run seat-analyzer collect \
  --source claude \
  --check-login [<profile>] \
  [--timeout <分>] [--keep-browser]

uv run seat-analyzer collect \
  --source receipt \
  --month YYYY-MM | --date YYYY-MM-DD \
  --output-dir <dir> \
  [--org <org> ...] \
  [--profile <name>] \
  [--dry-run] \
  [--keep-browser] \
  [--timeout <分>]

uv run seat-analyzer collect \
  --org <org> \
  --source github \
  --month YYYY-MM

uv run seat-analyzer collect \
  --org <org> \
  --source otel \
  --month YYYY-MM \
  [--dry-run]
```

`cross-org` は対象月を必ず指定し、全組織を対象に横断分析だけを作り直す。
文章の有無・不整合と終了コードは §28.1・§28.14 を参照。

`--source github`は、問い合わせを始める窓ごとに対象期間と今回の何番目か・窓の総数を1行で表示する。

`--source claude`の`--month`は当月か前月で、省略時は当月（§14.1）。取得できる時期（UTCの今日が
ローカルの月に追いついているか。§14.1・Step 55）を満たさなければChromeを起動せずに理由を表示し、
`--month`の省略時は終了コード0、明示時は1。`--org`は複数指定でき、
省略時は`claude_export`を設定した全組織。`--dry-run`は取得の計画（プロファイルごとのモードと、
対象・UUID・種別・配置先）を表示して終了する。`--keep-browser`は取得の後もChromeを終了させず、
`--timeout`は待機の上限（分。省略時は`claude_export.timeout_minutes`）を決める。`--import`は
stagingに残った実行の検証・配置だけをやり直す（§14.3）。`--setup`はプロファイルを作って
Chromeをログイン画面で起動し、人が行う手順（ログイン・拡張機能の読み込み）を表示して待たずに
終わる。人の操作が終わったら`--finish-setup`がChromeを終了させ、拡張機能が同梱の場所から
読み込まれていて無効でないことを確かめてからPreferencesを書く（ウィンドウを閉じてもChrome
本体が残る環境があり、人による終了を待つと完了を判定できないため、締めの操作をコマンドに
分ける）。拡張機能が無効なら書かずに止める。取得・`--login`・`--list-orgs`・`--check-login`は
Chromeの起動前に、ダウンロード先がstagingを指すことに加え、拡張機能が同梱の場所から
読み込まれていて無効でないことを確かめる。条件を満たさなければ起動せず、`--setup`と
`--finish-setup`を案内する。無効かどうかはChromeが拡張機能の項目に記録する無効の理由で
判定し、未知の形式の理由では止めない。Chromeが拡張機能を止めたときに記録する無効の理由を
見れば、デベロッパーモードを含め止まった原因によらず判定できるため、デベロッパーモードの
設定値は見ない。起動時に拡張機能が外れた回は起動前の確認を通るため、取得・`--list-orgs`・
`--check-login`は待機の時間切れになる（`--login`は起動後の結果を待たない）。
`--login`では、実行ページの「ログインし直す」が押されるとセッションのCookieを消してから
ログイン画面を開く。`--check-login`はログインセッションの状態をプロファイルごとに表示する
（§18 Step 52）。
`--setup`・`--finish-setup`・`--login`・`--list-orgs`・`--check-login`・`--import`は単独で使う
（`--list-orgs`と`--check-login`だけは`--timeout`・`--keep-browser`を併用できる）。claude専用の
オプションを`--source github`に付けると終了コード2。

`--source receipt`は、請求書の領収書（PDF）を取得して`--output-dir`へ置く（§14.6）。期間は
`--month`か`--date`のどちらか一方で、どちらも無い・両方ある・`--output-dir`が無いときは終了コード2。
`--org`は複数指定でき、省略時は`claude_export`を設定した全組織。`--profile`・`--dry-run`・
`--keep-browser`・`--timeout`の意味は`--source claude`と同じ。Chromeの起動前の確認は
`--source claude`の取得と同じで、加えて領収書のページからの自動ダウンロードの許可を確かめる。
プロファイルの準備（`--setup`・`--finish-setup`・`--login`・`--list-orgs`・`--check-login`）と
`--import`は`--source claude`でだけ使い、`--source receipt`に付けると終了コード2。`--date`と
`--output-dir`を`--source receipt`以外に付けても終了コード2。領収書は入力ディレクトリを読まないため、
`--input-dir`を`--source receipt`に付けても終了コード2。

`--source otel`は`organizations.<組織名>.otel`を設定した組織だけで、`--org`は1つ、`--month`は
必須。BigQuery を`bq` CLI で読んで月の集計を`otel-cache/`へ保存する（§27.3）。終わっていない月は
取得しない。`--dry-run`は表の定義の確認と読み取り量の見積もりだけを表示して終わり、保存しない。
見積もりが`otel.maximum_bytes_billed`を超えるときは実行しない。`--dry-run`を除くclaude専用の
オプションを付けると終了コード2。定期実行（§14.5）には含めない（サブスクリプションの外の課金が
生じるため、人が都度実行する）。

判定の版は「`--decision-version`の明示指定 > `config.yaml`の`decision.version` > `v2`」で決まる
（Track 11で既定を`v2`にした。それまでは`decision_v2.enabled`による併記のopt-inで、既定は`v1`）。
`v2`は主判定がV2で、report・details・dashboard・recommendationsの判定がV2の結論になり、
decision-evidenceを常に併記する。`v1`は従来の判定（allowanceモデル）で、decision-evidenceを
書かない。判定の版の移行は §22 を参照。速報モード（`--preview`）は
席に含まれる利用量を推定する方式で、`--decision-version` と併用できない。

## 17. 構造化issue

現在の入力検査や実行時の通知を示す。定義されているだけの語彙は発行条件と区別する。

### 入力

- `MISSING_SPEND`
- `MISSING_MEMBERS`
- `PARTIAL_MONTH`
- `MISSING_HISTORY_MONTH`
- `UNKNOWN_MODEL`
- `MODEL_PRICE_UNVERIFIED`
- `NUMERIC_PARSE_FAILED`
- `MEMBER_ROW_MISSING`
- `MEMBERS_INFO_UNREGISTERED`
- `MEMBERS_INFO_UNREADABLE`

`MODEL_PRICE_UNVERIFIED`は、単価パターンのどれかに一致するが、公式の料金表と照合した一覧
（`model_prices.verified_models`）に無いモデルの明細があるときのwarning。新しい版のモデルは
同じ系統の汎用パターンに一致するため`UNKNOWN_MODEL`にならず、前の版の単価とキャッシュ読取の
倍率で計算され続ける。doctorと、正式分析・速報の実行時に出し、計算は一致したパターンの単価で
続ける（新しいモデルが出るたびに分析を止めないため）。名前は末尾の日付を除いた完全一致で
比べる。汎用パターンをやめて`UNKNOWN_MODEL`に寄せる案は、未知の版に`default`の単価が当たって
誤差が大きくなるので採らない。料金表を自動で取得する案は、外部との通信が増え、ページの形に
依存するので採らない。

### Workspace

- `WORKSPACE_LAYOUT_MIXED`
- `WORKSPACE_CONFIG_MISMATCH`
- `WORKSPACE_PRIMARY_INVALID`
- `SECONDARY_ONLY_ACCOUNT`

複数のTeamスペースを運用する組織（§26）の構造と人の検査。`MEMBERS_INFO_UNREGISTERED`と
`MEMBERS_INFO_UNREADABLE`はレイアウトによらず持つ検査なので入力に置く（§26.8）。

### Identity

- `GITHUB_MAPPING_MISSING`
- `GITHUB_MAPPING_DUPLICATE`

### Seat/credit

- `SEAT_TYPE_UNKNOWN`
- `UNASSIGNED_WITH_USAGE`

変更直後やクレジット設定不明の判定理由は §12.2 を参照。管理用 CSV は通常の入力検査に
含めない（§7.4）。

### Browser issue

- `BROWSER_LOGIN_REQUIRED`
- `ADMIN_PAGE_CHANGED`
- `DOWNLOAD_FAILED`
- `DUPLICATE_DOWNLOAD`

語彙は`domain.IssueCode`に定義済みで、まだどこにも結線していない。`collect --source claude`
（§14）は取得の失敗を、拡張機能と配置前の検証が返す理由文のまま表示する。
`DUPLICATE_DOWNLOAD`は旧方式（download watcher）で定めた語彙。

### GitHub issue

- `GH_NOT_AUTHENTICATED`
- `GH_ORG_NOT_ACCESSIBLE`
- `GH_PERMISSION_INCOMPLETE`
- `GH_RATE_LIMITED`
- `GH_COMMITS_MISSING`
- `GITHUB_CONFIG_UNMATCHED`

`GITHUB_CONFIG_UNMATCHED`は、`organizations`のキーが入力の組織ディレクトリのどれとも
一致しない場合のwarning。綴り違いはGitHubの検査がまるごと飛ぶ形で表に出ないため、
有効にしたつもりの組織が黙って対象外になる。組織に属さないissueなのでscopeはorgではなく
`config_org`を持つ。

収集の未完了は CLI の出力とキャッシュの状態で分かる（§15.4）。

`GH_COMMITS_MISSING`は、対象月のキャッシュがコミットを持たない（schema 1）ために行数の列を
出せないことを、正式分析の実行時の出力で伝える通知（§15.7）。doctorの検査には足さない。

### OpenTelemetry issue

- `OTEL_COVERAGE_LOW`
- `OTEL_USER_MISSING`
- `OTEL_COVERAGE_UNAVAILABLE`

3つとも §27.4 の網羅率の検査で、doctor が warning として出す。テレメトリが一部しか届いて
いない人を「あまり使っていない人」と読ませないための issue で、人 × 月の表では、状態が
`low`・`missing`・`unknown`の人の OTel の件数の列を空欄にする（§27.8）。`OTEL_COVERAGE_LOW`は届いて
いる割合が閾値を下回る人、`OTEL_USER_MISSING`は OTel にイベントが1件も無い人、
`OTEL_COVERAGE_UNAVAILABLE`は割合を確かめられない場合（キャッシュを読めない・キャッシュに
出力トークンが無い・spend に、product 名が空の行か、対象 product で出力トークンを読めない
行がある）。`otel`を設定していない組織では OTel の issue は一切出ない。

取得の失敗（`bq`が無いか認証が切れている・project や dataset や表が見つからないか権限が
無い・必須の列が無い・読み取り量の見積もりが上限を超えた・行数が合わない）は issue に
しない。取得のコマンドが理由の文で表示する（§27.3）。doctor は BigQuery に接続しない。接続・
認証・表の定義・読み取り量の見積もりは、取得のコマンドの`--dry-run`で確かめられる。認証の
切れを、OTel を使わない検査の失敗にしないため。

### Policy

- `PROHIBITED_PRODUCT_OBSERVED`
- `CAPACITY_SIGNAL_UNAVAILABLE`
- `UNCLASSIFIED_PRODUCT_OBSERVED`

`UNCLASSIFIED_PRODUCT_OBSERVED`は、`product_policy`の分類に無い名前のproductが、指定した
月の利用者の明細に現れたことを、正式分析の実行時の出力で伝える警告（§9.4）。doctorの
検査には足さない。

## 18. マイクロステップ実装順序

旧 Step の番号は参照用に残す。開発順と着手時期は[実装ステータス](./implementation-status.md)の
冒頭を参照。

正式分析と速報の組織別出力、横断サマリ、活用資料の一覧・出力条件・共有先は §6.2。
正式分析の詳細資料と dashboard は、対応するスナップショットがそろうと月中の利用推移を表示する。
V2 では、累積実課金が 0 以下から正になった区間を「累積実課金が正に転じた区間」として示し、
込み量の消化とは説明しない（スナップショットの差分からは、課金が始まった時点も席に含まれる
利用量も確定できないため）。V1 と速報は込み枠を仮定する判定なので、従来の表示のまま残す。
表示の読み方は[利用者向けリファレンス](../reference.md)を参照。

### Track 0: 実機Feasibility

#### Step 0A: GitHub認証の手動smoke test

目的:

- 実装前に`gh`で対象Organizationを読めるか確認する

変更:

- コード変更なし
- 検証結果だけをローカルメモへ記録

確認:

- `gh auth status`
- Organization参照
- repository件数
- 直近1か月のmerged PR件数

受け入れ条件:

- private repositoryを少なくとも1件参照できる
- PR createdAt/mergedAtを取得できる
- scope不足なら不足内容が分かる

今回は行わない:

- collector実装
- cache保存

#### Step 0B: Playwright管理画面smoke test

目的:

- 公式CSVを1種類ダウンロードできるか確認する

対象:

- `scripts/spike_admin_download.py`

受け入れ条件:

- headed browserが開く
- 手動ログインできる
- 1組織のSpend CSVを一時ディレクトリへ取得できる
- シート・creditを変更しない

今回は行わない:

- production CLI
- Members/Code Analytics
- 自動ログイン

不採用時:

- scriptをproductionへ残さず、手動取得を継続する

実機検証結果:

- headed browserは起動できた
- 一時browser profileでは外部セキュリティ検証が反復した
- セキュリティ検証を回避する変更は行わない
- Playwright方式は不採用とし、検証用scriptは残さない

#### Step 0C: 通常ブラウザ＋download watcher smoke test

目的:

- 普段のブラウザセッションを使い、外部セキュリティ検証を回避せずに取得作業を
  補助できるか確認する

対象:

- `scripts/spike_download_watcher.py`

方式:

- OSの通常ブラウザを開く
- ログイン、Organization選択、Spend Exportは利用者が手動で行う
- scriptはdownload directoryを監視する
- 新規CSVのheaderだけを読み、Spend reportであることを確認する
- 検出したCSVを一時ディレクトリへコピーする

受け入れ条件:

- 既存のログイン済みブラウザを利用できる
- 1組織のSpend CSVを5分以内に検出できる
- 認証情報、Cookie、CSV本文をログ出力しない
- シート・creditを変更しない

今回は行わない:

- CSVの`input/`への自動配置
- Members/Code Analytics
- 画面操作の自動化
- PlaywrightやChrome remote debuggingの利用

### Track 1: 入力と品質

#### Step 1: Spend任意カラム

依存:

- なし

対象:

- `config.yaml`
- `src/seat_analyzer/ingest.py`
- `tests/test_ingest.py`

実装:

- account UUID
- user ID
- gross spend
- Web Search

受け入れ条件:

- 新旧CSVを読める
- 任意列なしは`NA`
- V1結果不変

今回は行わない:

- subject_id
- report追加

#### Step 2: Members任意カラム

依存:

- Step 1なしでも実施可能

対象:

- `config.yaml`
- `src/seat_analyzer/ingest.py`
- `tests/test_ingest.py`

実装:

- account UUID
- user ID
- member status

受け入れ条件:

- 既存Members CSV互換
- 未知statusを保持
- V1 seat判定不変

今回は行わない:

- ID join変更

#### Step 3: subject_id

依存:

- Step 1
- Step 2

対象:

- `src/seat_analyzer/identity.py`
- `tests/test_identity.py`

実装:

- subject_id
- quality
- conflict

受け入れ条件:

- email変更をstable IDで結合
- conflict検出
- V1はemail joinのまま

今回は行わない:

- V1 join置換

#### Step 4: QualityIssue

依存:

- なし

対象:

- `src/seat_analyzer/domain.py`
- `src/seat_analyzer/data_quality.py`
- `tests/test_data_quality.py`

実装:

- severity
- code
- scope
- JSON serializer

受け入れ条件:

- 決定的なcode
- JSON化
- 既存warning不変

今回は行わない:

- CLI

#### Step 5: doctorの既存入力検査

依存:

- Step 4

対象:

- `src/seat_analyzer/cli.py`
- `src/seat_analyzer/data_quality.py`
- `tests/test_cli.py`

実装:

- Spend/Membersの欠損・部分月・不整合
- text/json

受け入れ条件:

- errorでexit 1
- warningだけならexit 0
- `analyze`不変

今回は行わない:

- GitHub
- browser
- admin settings

### Track 2: Code中心の利用可視化

#### Step 6: product policy config

依存:

- なし

対象:

- `src/seat_analyzer/default-config.yaml`
- `src/seat_analyzer/config.py`
- `tests/test_hardening.py`

実装:

- primary
- supplementary
- prohibited
- `supplementary_high`の閾値

受け入れ条件:

- 省略時default（既定は`default-config.yaml`が持ち、ワークスペースの`config.yaml`は差分だけで上書きできる）
- 空primaryはerror
- 閾値の型・範囲を検証する
- 現行分析不変

今回は行わない:

- 集計

#### Step 7: Code/全product特徴量

依存:

- Step 6

対象:

- `src/seat_analyzer/product_usage.py`
- `src/seat_analyzer/analyze/__init__.py`
- `tests/test_product_usage.py`
- `tests/test_module_deps.py`

実装:

- §9.2の特徴量を過不足なく実装する（`total_demand_usd`・`code_demand_usd`・
  `code_demand_share`・`total_requests`・`code_requests`・`product_breadth`・
  `supplementary_high`・`prohibited_observed`）

受け入れ条件:

- Code alias対応
- 分母0は`NA`
- 全product費用とCode活用を分離
- `LAYERS`へ層15を割り当てる。`analyze`(20)と`report`(30)の双方から呼べる必要があり、
  同層importが禁止されているため20は使えない
- policyは引数で受け取り、`config`をimportしない。特徴量の計算を「DataFrameとpolicyを
  受けて返す純粋関数」に保つ
- 価格適用済みの明細から一度だけ呼び、結果を`AnalysisResult`へ保持する。Step 8以降は
  保持済みの値を出力するだけとし、Spendの再読込・再価格計算をしない（cost basisと
  採用snapshotが分析本体とCSVで食い違うのを防ぐ）
- 観測できない値を作らない。`product`名が空の行・`requests`が欠けた行・列そのものが無い
  入力は、どれも「その行の値が分からない」として同じ規則で扱う。分からない行の寄与を
  最小・最大に見積もった範囲を出し、結論が動かないときだけ値を確定させ、それ以外は`NA`に
  する。明細行数での代替はしない
  - 当初は「`product`列が無ければCode系の特徴量は`NA`」のように列の有無で書いていたが、
    それだと証明できる値まで`NA`になる（分からない行の正の寄与をすべて含めた上限が
    閾値未満なら`supplementary_high`は偽が確定する、primary行が1つも無ければCode回数は
    0が確定する、など。負の`cost_usd`がありうるため総需要では判定できず、上限で見る）。
    守りたいのは「証明できない値を出さない」ことなので、条件をそちらへ書き換えた
- `CAPACITY_SIGNAL_UNAVAILABLE`は`product`の列欠落またはセル欠損（product名が空の行）の
  ときに出す。`requests`の列が無いときは読み込み時に「任意カラムなし」の警告が出る。
  セルの空欄・数値変換失敗は警告なしで欠損になる。どちらも回数の欠けだけではこの
  issue を出さず、確定できない特徴量を`NA`にする。
  `product`は`REQUIRED_COLUMNS["spend"]`に含まれておらず、旧CSVは有効な入力として
  受け付けたままにする
- prohibitedに一致するproductの行があれば`PROHIBITED_PRODUCT_OBSERVED`を出す。
  seat判定へは影響させない

今回は行わない:

- seat判定
- report

#### Step 8: usage-summary.csv

依存:

- Step 7

対象:

- `src/seat_analyzer/report/usage_csv.py`
- `src/seat_analyzer/report/__init__.py`
- `src/seat_analyzer/cli.py`
- `tests/test_cli.py`
- `tests/golden/`

実装:

- 通常の`analyze`の成果物として`usage-summary.csv`を生成する

受け入れ条件:

- 常に生成する。opt-inのフラグは設けず、goldenのファイル集合へ追加する
- 既存出力不変（`report.md`・`recommendations.csv`・`dashboard.html`・`preview.md`・
  `preview-dashboard.html`・`summary/<month>.md`がバイト一致で変わらない）
- Code/totalを表示
- prohibited product warning

今回は行わない:

- dashboard

#### Step 8F: 統計参考値の掲載

v1.1.0で追加したStep。原設計には無い。個々のユーザの数値が組織の中でどの位置にあるかを
読み手が判断できるようにする。

Step 8D・8E・8Gとの実行順は`8F → 8G → 8E → 8D`とする。番号はPRの記録と対応しているため
振り直さず、順序だけをここで定める。デザイン（8D）は載せる中身が確定してから当てる。
8E・8Gを8Dの後に回すと、後から入ったsectionだけがデザインから浮くため。

依存:

- Step 8

対象:

- `src/seat_analyzer/report/stats.py`（新設）
- `src/seat_analyzer/report/format.py`
- `src/seat_analyzer/report/text.py`
- `src/seat_analyzer/report/markdown.py`
- `src/seat_analyzer/report/html.py`
- `src/seat_analyzer/templates/dashboard.html.j2`
- `src/seat_analyzer/templates/dashboard.css`
- `src/seat_analyzer/templates/partials/stats.html.j2`（新設）
- `src/seat_analyzer/prompts/aspects-full.md`
- `examples/generate_sample_data.py`
- `tests/golden/`

実装:

分布の計算（`report/stats.py`）

- 母集団は`current_seat == "unassigned"`を除いた分析対象ユーザ。利用ゼロのユーザは含める
  （除くと中央値が上振れし、遊休の存在が統計から消える）。`unknown`は含める（membersの
  更新漏れ疑いであって、シートが割り当てられていないとは限らない）。組織サービス行は
  analyzeの段階で分離済みのため元から対象外
- 指標ごとに欠損の扱いが違うため`n`が揃わない。`n`は指標ごとに必ず表示する

  | 指標 | 取得元 | 欠損の扱い |
  |---|---|---|
  | API換算需要 | `api_cost_usd` | `NaN`は0 |
  | input | `prompt_tokens` | `NaN`は0 |
  | output | `completion_tokens` | `NaN`は0 |
  | LoC | `loc_with_cc` | 列が無ければ行ごと省略。値が0のユーザは母集団から除く |
  | 実課金 | `billed_extra_usd` | `NaN`は0 |
  | リクエスト数 | `product_usage.features.total_requests` | 下記 |

- 統計量は`n`・平均・中央値・標準偏差・p25・p75・p90・最大。標準偏差は母標準偏差
  （`ddof=0`）とする。全数調査であり、`n=1`で未定義にならない
- 分位点はpandasの`Series.quantile`既定（線形補間）に固定し、docstringへ定義を書く。
  標準ライブラリの`statistics.quantiles`とは値が異なるため、どちらを使うかを決めておく
- 判定・推奨には一切使わない。表示専用の値であり、`analyze`には手を入れない

LoCの母集団

- `analyze`はcode-analyticsに行が無いユーザを`fillna(0)`で0にするため、`users`の段階では
  「行が無い」と「0行」を区別できない。LoCの欠落は「コードを書いていない」を意味しない
  ので、0を母集団から除いて`n`を併記する

リクエスト数

- `users`には無い。Step 8の`product_usage.features`（index=email）を左結合して得る
- `users`へ列を足さない。`recommendations.csv`は`result.users`の全列をそのまま書き出す
  ため、列を足すとこのCSVの列構成が変わる
- spendに行が無いユーザは0（回数ゼロが確定する）
- `total_requests`が`NA`のユーザは母集団から除く（`requests`列が無い・値が欠けている＝
  回数が分からない。0と区別する）
- spendに現れたユーザのうち確定値を持つ人が1人もいなければ、リクエスト数の行ごと省略する
  （残るのは利用ゼロのメンバーだけになり、全員0の退化した行になるため）

report.mdへの掲載

- 「## 組織内の分布（参考値）」を「詳細利用状況」の直後・「感度分析」の前に置く
- `discuss`へは追加の配線なしで渡る。`collect_materials`の資料1が`report.md`本体を
  そのまま渡すため
- `prompts/aspects-full.md`へ観点を1つ足す。個人の数値を分布上の位置として解釈すること、
  および歪みと打ち切りの注意を踏まえること

dashboard.htmlへの掲載

- 分布表を「詳細利用状況」の直後に置く（`partials/stats.html.j2`）
- 「ユーザ別 API 換算コスト」の棒に中央値・平均のガイド線を引く（`.track`内に絶対配置し、
  位置は`値 / max_cost`）
- 各棒の金額の右に順位を小さく添える（`api_cost_usd`の降順順位）。棒の並びは判定ステータス
  順（`_sorted_by_status`）のままなので、行番号ではなく値から計算した順位を出す
- 列を増やさない。推奨一覧・詳細利用状況テーブルの列構成は変えない

書式

- 金額はreport.mdが`_fmt_usd`、dashboardが`_fmt_compact`（既存の使い分けに従う）
- トークン・LoC・回数は統計表用の短縮表記を新設し、`format.py`へ置いて両形式で共有する
  （単位の刻みは詳細利用状況の`_fmt_tokens`と揃えて1e9以上はB・1e6以上はM・小数2桁、
  1e4以上はK・小数1桁、それ未満は桁区切り整数）。詳細利用状況の桁区切り整数はそのまま

注記（表の直下・固定文言は`text.py`で両形式が共有する）

- 平均は少数の大口利用に引かれやすいため「平均以下＝低活用」ではない（歪みの程度はデータ
  次第で、上限到達者が多い組織では平均と中央値が近いこともある。断定は書かない）
- 追加クレジット上限に到達したユーザは需要そのものが上限で止まっており、分布の右裾は
  実態より低い（既存の注意事項のセンサリングと同じ話を、分布の読み方として書く）
- LoCとspendは網羅範囲が一致せず、LoCの行が無いことは「書いていない」を意味しない
- 比較の母集団は当該組織内に閉じる

examplesの全部入りサンプル

- 条件つきsectionがすべて出る合成データを用意する。Step 8Dのデザイン作業を実データ抜きで
  行えるようにし、かつ欠けたsectionのまま作られたデザインが他組織で崩れるのを防ぐ
- 出る状態にする対象: 追加クレジット構成・前月からの変化・月中の利用推移・月中のメンバー
  変動・月中のClaude Code活動・込み枠の実測・追加クレジット付与候補・部署別/チーム別
  サマリ・LoC列・分布（リクエスト数の行を含む）
- 出力先は`examples/reports`（`reports/`へ出すと`org-a`・`org-b`が禁止語収集の対象になる）

受け入れ条件:

- `recommendations.csv`・`usage-summary.csv`・`preview.md`・`summary/<month>.md`が
  バイト一致で不変。数値が変わればこれらのどれかに必ず現れるので、これをもって
  「統計の追加がデータを壊していない」ことの検査とする
- `preview-dashboard.html`の差分は共有CSSの追加だけに限る。CSSは正式・速報で共有して
  いるため（Step 8Dでも共有を維持すると決めている）バイト一致にはできない。追加した
  セレクタに一致する要素が速報側に無いことをもって、表示が変わらないことを担保する
- 速報は対象外とする（`PreviewResult`は`product_usage`を持たない）
- 判定・推奨・警告の内容が変わらない
- 母集団の需要合計が、サマリの「全体のAPI換算需要」から未割当ユーザ分を引いた値と一致する
  ことをテストで突合する（統計が別経路の再計算になっていないことの検査）
- 既定の列構成で横スクロールが出ない
- 統計量の単体テスト（既知の小配列で中央値・母標準偏差・分位点を検証する）
- 境界: `n=0`・`n=1`、全員ゼロ、LoC列なし、`requests`列なし、実課金が全員ゼロ、
  未割当のみの組織

今回は行わない:

- dashboardの再設計（Step 8D）
- product軸の掲載（Step 8E）
- 個人の位置をテーブルの列として出すこと。詳細利用状況はトークン降順に並んでいるので順位列
  は行番号と同じになり、推奨一覧は8列の上限にある。棒グラフのガイド線と順位で代える

#### Step 8G: report.mdの再構成（考察メイン化とdetails.mdの分離）

v1.1.0で追加したStep。原設計には無い。dashboardが数値を担い、report.mdはアクションと
考察を中心にした短い文書にする。
ユーザ単位の数値表はdashboardと重複しており、report.mdの読者には過剰なため。

report.mdには読者向けでない役割がもう1つある。`discussion.collect_materials()`が
report.md本体を資料1としてモデルへ渡しており、表を削るとそのぶん考察の材料が消える。
このStepの中心は「読み手向けの文書」と「モデルへ渡す資料」の分離で、削った表の受け皿として
機械生成の`details.md`を新設する。

依存:

- Step 8F

対象:

- `src/seat_analyzer/report/markdown.py`
- `src/seat_analyzer/report/details.py`（新設）
- `src/seat_analyzer/report/__init__.py`
- `src/seat_analyzer/report/html.py`
- `src/seat_analyzer/templates/dashboard.html.j2`
- `src/seat_analyzer/templates/partials/e-dist.html.j2`（削除）
- `src/seat_analyzer/discussion.py`
- `src/seat_analyzer/cli.py`
- `tests/golden/`

実装:

report.mdの再構成

- 残すsection（この順）: サマリ / 前月からの変化 / 追加クレジット付与候補 /
  シート変更推奨 / 注意事項 / データ検証・警告 / 考察
- 「前月からの変化」は、月次の増減をレポート本文でも示すために残す
- シート変更推奨の表の凡例（列の読み方）は、表が空でない場合のみ表の直下に残す
- `details.md`へ移すsection: 全ユーザ / 凡例と備考 / 部署別サマリ / チーム別サマリ /
  詳細利用状況 / 組織内の分布（参考値） / 月中の利用推移 / 月中のClaude Code活動 /
  月中のメンバー変動 / 込み枠の実測 / 感度分析
- `_preserve_discussion()`の対象はreport.mdのまま（details.mdに考察sectionは無い）

details.md（新設・正式分析で常に生成）

- 表題は「分析詳細資料 — <組織> — <月>」。冒頭に「機械生成の詳細資料。dashboardと同じ
  数値のMarkdown版で、考察執筆（discuss）の資料を兼ねる」旨の1行を置く
- 中身は移したsectionをそのまま出す（数値・表の形式は変えない。移動のみ）。データが無い
  sectionは従来どおり省略する
- 対象組織のデータのみを含む（レポート成果物の組織分離ルールをそのまま適用）
- 実装は`report/details.py`。sectionの組み立て関数は`markdown.py`の既存関数を再利用する
  （同一パッケージ内のためモジュール層の変更なし）

discussの資料構成

- `collect_materials()`: 資料1 = report.md本体（slim） / 資料2 = details.md /
  資料3 = recommendations.csv。混入チェックの照合元（source_text）にdetails.md本文を
  加える（機械生成された当月の資料のみ、という前提は保たれる）
- details.mdが無い月（このStep以前に生成した旧レポート）は資料2を省略して従来どおり
  動く（後方互換。エラーにしない）
- 速報（preview）の資料構成は変えない
- `prompts/aspects-*.md`は変えない（「資料に〜があれば」の書き方なので、渡り先が
  details.mdに変わっても観点はそのまま機能する）

dashboardの変更（このStepで唯一のHTML変更）

- 「込み枠の実測（E = API換算需要 − 実課金）」sectionをdashboardから削除する。
  E行はユーザ単位では推奨一覧の2列の引き算にすぎず、集計値は運用者向けの
  キャリブレーション材料（allowance推定の検証）であって、dashboardの読者は
  行動につなげられないため。実測の記録はdetails.mdが引き継ぐ
- `_DASHBOARD_SECTIONS`から`_E_DIST_HTML`を外し、partial `e-dist.html.j2`と
  `_e_distribution_view()`を削除する。`_compute_e_distribution()`（analyze側）は
  details.mdが使うため残す

CLI・ドキュメント

- `cli.py`の出力一覧にdetails.mdのパスを足す
- `docs/usage.md`の成果物リストとsection説明を更新する。`README.md`・
  `.claude/commands/seat-analysis.md`にreport.mdのsection構成へ言及している箇所が
  あれば追従させる

受け入れ条件:

- 変わる出力は`report.md`と`dashboard.html`、新規の`details.md`だけ。
  `recommendations.csv`・`usage-summary.csv`・`preview.md`・`preview-dashboard.html`・
  `summary/<month>.md`はバイト一致で不変
- dashboard.htmlの差分は「込み枠の実測sectionの削除」のみ
- report.mdとdetails.mdを合わせると、移動対象sectionの内容が過不足なく存在する
  （数値の変更・欠落が無い。移動のみであることの検査）
- 判定・推奨・警告が変わらない
- `discuss --dry-run`のプロンプトにdetails.mdの内容が資料として入る。details.mdが
  無い月ディレクトリでも資料2を省略して動く
- 考察の保全（`_preserve_discussion`）が引き続き機能する
- golden（full系ケース）にdetails.mdを追加する

今回は行わない:

- preview.md / preview-dashboard.htmlの再構成（速報は現状のまま）
- dashboardの再設計（Step 8D）・product軸（Step 8E）
- 考察プロンプト（aspects）の観点変更

#### Step 8D: dashboardの再設計

組織別 dashboard では、名前欄にメールアドレスのローカル部を表示する。完全なアドレスは
`title` 属性に含まれ、ドメインを含む検索に利用できる。Markdown のレポート、詳細資料、
速報では完全なアドレスを表示する。

v1.1.0で追加したStep。原設計には無い。§2.2は「既存のHTML全体を書き換えない」としているが、
これは機能追加のついでに書き換えることを禁じる規則であり、再設計そのものを独立したStepに
する限りは趣旨に反しない。product軸の掲載はStep 8Eへ分ける。

デザイン仕様をtemplatesへ書き起こし、全組織・全データ状況で成立させる。

デザイン成果物は**そのまま流用できない**。Claude Designのランタイム前提の形式で、
描画ロジックはコンポーネントとして書かれ、スタイルの大半はインライン指定である。
成果物のREADME（配色・余白・タイポグラフィ・挙動を数値で確定させたもの）を仕様として、
Jinjaテンプレート + CSS + 素のJSへ書き起こす。

**作業量が大きいため2つのPRに分ける**（8D-1 = 見た目、8D-2 = 対話機能）。1つに畳むと
レビューが機能しない規模になる。

依存:

- Step 8E

##### 決定事項

- **フォントはシステムフォントのみ**（追加0KB）。デザインはIBM Plex Sans JP / IBM Plex Mono
  を指定しているが、`dashboard.html`は共有される自己完結HTMLなので外部参照を持てず、
  埋め込みは日本語フォントだけで5.4MBに達する。3案（全埋め込み+5.5MB / システムのみ+0KB /
  Mono欧文のみ+147KB）を実データで描画比較した結果、日本語の見た目はシステムフォントと
  ほとんど差が無く、差が出るのは等幅部分だけだったため、システムフォントで実装する。
  **字送り・ウェイト・サイズスケールはデザイン仕様どおりに再現し、書体だけを差し替える**
- **速報ダッシュボードも同じテイストで作る**。トークン・カード・表・バーの体裁を共有する。
  速報はsectionが少ないためタブ分割はせず、単一ページに積む
- タブ・テーマ切替のためにJSを導入する（現行はJSゼロ）。ただし**JSが無効でも内容が
  読めること**を条件にする（下記）

##### Step 8D-1: 見た目

対象:

- `src/seat_analyzer/templates/dashboard.css`
- `src/seat_analyzer/templates/dashboard.html.j2`
- `src/seat_analyzer/templates/preview-dashboard.html.j2`
- `src/seat_analyzer/templates/partials/*.html.j2`
- `src/seat_analyzer/templates/dashboard.js`（新規・タブとテーマのみ）
- `src/seat_analyzer/report/html.py`
- `tests/golden/`

実装:

- デザイントークン（`--bg` / `--surface` / `--ink` / `--accent` / `--std` / `--prem` /
  `--warn` / `--amber` / `--track` / `--dim` 等）をLight/Darkの2組でCSSカスタム
  プロパティとして定義する。Darkは`html[data-theme="dark"]`と
  `@media (prefers-color-scheme: dark)`の両方で効かせる
- テーマ切替（Light / Dark / Auto）。`html[data-theme]`の付け外しで表現し、選択値は
  localStorageに保存する。Autoは属性を外してOS設定に委ねる
- 5タブ構成（概要 / 推奨アクション / メンバー別 / 組織 / 前提と注意）。既存sectionの
  割り当ては次のとおりで、**sectionの中身は移動のみ**とする:
  - 概要: KPIカード4枚 / 月次推移 / 前月からの変化 / 追加クレジットの状態 / 月中のメンバー変動 / 主な増減
  - 推奨アクション: 判定サマリ / 追加クレジット付与候補 / 推奨一覧（この順。要約を先に置き、一覧は全幅で下段）
  - メンバー別: ユーザ別API換算コスト / 詳細利用状況 / 月中の利用推移 / 月中のClaude Code活動 / Codeと他プロダクトの需要 / Code・他product需要の内訳
  - 組織: 部署別サマリ / チーム別サマリ / 組織内の分布
  - 前提と注意: 前提と注意（件数を持たないタブ）
- カード・表・バー・バッジの体裁をデザイン仕様の数値どおりに実装する
- **JSが無効でも全section が読めるようにする**。タブの出し分けはJSが付けたクラスの下でのみ
  効かせ、JSが動かない環境では全sectionが縦に積まれた状態で表示される。共有先の閲覧環境を
  こちらで選べないため、JSに依存して内容が消える作りにはしない

受け入れ条件:

- `dashboard.html`と`preview-dashboard.html`以外の出力がバイト一致で不変
  （`report.md`・`details.md`・`recommendations.csv`・`usage-summary.csv`・`preview.md`・
  `summary/<month>.md`）。数値が変われば必ずこれらにも現れるので、これをもって
  「再設計がデータを壊していない」ことの検査とする
- 表示する数値を増やさない。既存の数値からその場で導ける表現（判定サマリ・追加クレジットの
  状態の帯・月次推移のバー・タブの件数バッジ）はデザインの一部として認めるが、新しい集計・
  新しい入力は足さない。件数バッジは**そのタブに実際に描画されている中身から数える**こと。
  組織タブは先頭に描画される集計軸（部署があれば部署、無ければチーム）の行数とし、軸が
  1つも無ければバッジを出さない（描画されない軸を数えると、部署が無くチームだけある組織で
  0 と出る）
- 既存sectionの中身は移動のみとする。ただしユーザ表記だけは例外で、**dashboard上のすべての
  ユーザ表示をローカル部 + `title`（フルアドレス）に統一する**。**Markdown側（`report.md`・
  `details.md`・`preview.md`）は完全なメールアドレスのまま**にする
  - 印刷やタッチ環境では`title`が読めず、異なるドメインで同じローカル部の場合、画面上の
    短縮表記だけでは区別できない。識別が必要な場面ではMarkdown側の完全なアドレスを確認する
- Light・Darkとも、文字として使う色が実際に載る背景に対して4.5:1以上であること（大きい文字
  は3:1）。デザインのトークンをそのまま採ると**両テーマとも**基準を下回る組み合わせがある
  （Lightは最小2.63、Darkは最小4.19）。トークンを動かすときは色相を保ったまま明暗だけを
  調整し、DOMに実在する組み合わせを実測して確かめる
- 条件つきsectionが出ない組織・LoC列が無い組織・実課金が全員ゼロの組織でも崩れない
- 外部参照（フォント・スクリプト・画像）を持たない。自己完結HTMLであることを維持する
- Jinjaのautoescapeを維持する。CSV由来の値をJSのコンテキストへ渡さない
- 判定・推奨の内容を変更しない（表示のみ）
- CSSとpartialは正式・速報で共有したままにする。速報側を旧デザインで固定するために
  テンプレートを二重化しない
- 既定の列構成で横スクロールが出ないことを確認する

##### Step 8D-2: 対話機能

対象:

- `src/seat_analyzer/templates/dashboard.js`
- `src/seat_analyzer/templates/dashboard.css`
- `tests/golden/`

実装:

以下をこのStepの仕様とする。

- **列ソート**: ヘッダクリックでトグル。初回は数値列が降順・文字列列が昇順。ソート中の列に
  `↑` / `↓` を表示する。数値は表示文字列を解釈して比較する（`$` `,` `+` `%` を除去し、
  `B` / `M` / `K` の接尾辞を 1e9 / 1e6 / 1e3 に展開）。解釈できない値（`—`・空）は最小に倒す。
  同値の行はもとの並び順を保つ（安定ソート）
- **検索**: ユーザ名＋メールアドレスの部分一致（大文字小文字を無視）。入力欄は幅200px・
  `padding: 7px 11px`・背景`--surface-2`・`border-radius: 8px`、フォーカス時に
  `border-color: --accent`。絞り込み中はカードの件数表示にその旨を添える
- **判定フィルタ**: 推奨一覧のみ。選択肢は実データに現れた判定から作る（固定リストにしない。
  出ない判定を選べると空表になる）
- **行数**: 表もバーも一覧の全行を出す。行数による折りたたみは持たない（表は下のスクロール
  領域と高さ変更で読む量を調整でき、気づかれない折りたたみは全体を確認する妨げになる）
- **ヘッダ固定**: スクロールコンテナ内で`th { position: sticky; top: 0; z-index: 2 }`
- **スクロール領域の高さ変更**: 各スクロールコンテナ直下に自前のグラブバーを置く
  （高さ18px・背景`--surface-2`・上線`--line`・中央に`28px × 3px`のグリップ2本`--dim`・
  `cursor: ns-resize`・hoverで`--accent-soft`）。`pointerdown` → `pointermove`で高さを増減
  （**縦のみ**、最小180px）、ドラッグ中は`body { user-select: none }`。ブラウザ標準の
  `resize`コーナーは使わない（ダークテーマで視認性が低いため）
- **初期高さ**: 推奨一覧・詳細利用状況は620px、その他の表は540px
- **hover**: 表の行は背景`--hover`、ソート可能なヘッダは文字色`--ink`
- **transition**: 色・背景のみ`.15s`。それ以外のアニメーションは持たない
- **触れる部品の輪郭**: 検索入力欄・判定フィルタ・テーマ切替の選択中セグメントは
  枠線に`--dim`を使う。デザインが指定する`--line`はカード面との比が
  Light 1.26 / Dark 1.25 で、UI部品の境界の目安3:1を大きく下回り「触れる部品だと分からない」
  ため。`--dim`ならLight 4.81 / Dark 4.95 で、両テーマの差も0.3以内に収まる。
  **グラブバーの上線は`--line`のまま据え置く**（掴めることはグリップ＝`--dim`が伝えており、
  上線を濃くすると表とカード脚注の間で罫線が情報より目立つため）。この据え置きは意図であって
  直し忘れではない

受け入れ条件:

- 8D-1と同じ出力不変条件を満たす
- JSが無効な環境では、ソート・検索・高さ変更のUIが現れず、全行が表示されたままになる。
  内容が欠けたり操作できないUIが残ったりしない
- ソート・検索・フィルタは表示の並べ替えと絞り込みに限る。数値を再計算しない
- 8D-1と同じく、CSV由来の値をJSのコンテキストへ渡さない（JSはDOM操作だけを行う）

#### Step 8E: dashboardへのproduct軸の掲載

v1.1.0で追加したStep。原設計には無い。Step 8Dより先に行う（§Step 8Fの実行順を参照）。
提案書§5.3「Codeと他プロダクトを分離して表示する」の掲載面。既存の詳細利用状況の
product構成は利用回数基準で金額とはズレるため、金額（API換算需要）基準の分離を
dashboardで読めるようにする。

依存:

- Step 8G

対象:

- `src/seat_analyzer/templates/dashboard.html.j2`（placeholder `<!--PRODUCT_SECTION-->`）
- `src/seat_analyzer/templates/partials/product.html.j2`（新規）
- `src/seat_analyzer/report/html.py`
- `src/seat_analyzer/analyze/__init__.py`（summaryへ表示用しきい値を1キー追加）
- `tests/golden/`

実装:

- 正式ダッシュボードへセクション「Codeと他プロダクトの需要（API換算）」を追加する。
  位置は「詳細利用状況」の直後・「組織内の分布（参考値）」の前。速報は対象外
  （PreviewResultはproduct_usageを持たない）
- データ源は`AnalysisResult.product_usage.features`のみで、再計算をしない。行の範囲は
  featuresの行（対象月のスペンドに明細のあるユーザ）で、利用ゼロのメンバーと
  組織サービス利用は含まれない（注記に明記する）
- 並びはtotal_demand_usdの降順・emailタイブレーク・欠損値は末尾
- 冒頭に組織サマリ1行:「Code需要 $X / 全需要 $Y（Z%）・対象 n名」。X・Yはcodeとtotalの
  両方が確定した行（m名）だけの合計とし、m < nなら確定分m名であることを併記、m = 0なら
  この行を出さない。比率はY > 0のときだけ出す
- 積み上げバー: ユーザ別API換算コストと同型（.bar / .track / .fill）。1本の棒を
  Code（var(--ok)）と他プロダクト（#9aa3ad）の2セグメントにinline styleで塗り分ける。
  code_demand_usdが欠損のユーザは全幅を斜線ハッチ（内訳不明）にし、total_demand_usdが
  欠損なら塗らない。値ラベルは「$X (Code Y%)」（欠損は—）
- テーブル6列: ユーザ / 需要（計） / Code需要 / Code比率 / 他product需要 / product数。
  他product需要 = total − code（どちらか欠損なら—）。Code比率は整数%。確定できない値は
  すべて—で、0や空文字で埋めない（usage-summary.csvと同じ規則）
- supplementary_highがTrueの行は他product需要セルに⚑を付ける（False・欠損は無印）。
  凡例に「⚑ = 補助プロダクトの需要がしきい値以上。Codeが低く他が高いユーザは自動変更
  ではなくレビュー対象（判定・推奨には未反映）」の趣旨を書く。しきい値の金額は
  `summary["supplementary_high_usd"]`（analyzeがconfigのproduct_policyから詰める。
  grant_suggested_cap_usdと同じ流儀）から表示し、テンプレートへ直書きしない
- prohibited_observedは載せない（禁止指定の報告はCLIのみ・§Step 8）
- セクションの表示条件: product_usageがあり、featuresが非空で、code_demand_usdに確定値が
  1つ以上あること。満たさなければセクションごと省略する（product列が無いことは、
  読み込み時の任意カラムなしの警告が伝える）
- CSSは変更しない: dashboard.cssは速報と共有され、変更するとpreview-dashboard.htmlの
  バイト一致が壊れる。既存クラスの再利用とpartial内のinline styleで作る

受け入れ条件:

- `dashboard.html`以外の出力がバイト一致で不変（`preview-dashboard.html`を含む）
- 差分が「productのセクションが増えただけ」であること
- 既存8列を増やさない
- 任意入力なしでも崩れない

今回は行わない:

- 判定への反映（Track 4）
- 速報ダッシュボードへの掲載
- report.md / details.md への掲載


#### Step 76: productの分類の既定を支出レポートの名前に合わせる

依存:

- Step 6

対象:

- `src/seat_analyzer/default-config.yaml`
- `examples/generate_sample_data.py`・`examples/input/`
- `tests/test_hardening.py`・`tests/test_golden.py`・`tests/golden/`
- `docs/reference.md`・`CHANGELOG.md`

実装:

- §9.1の既定
- サンプルの合成データのproduct名を、既定の一覧にある名前にする（`Design` → `Claude Design`）
- `docs/reference.md`と`CHANGELOG.md`に、上書きの設定を持つ利用者への注意を書く（§9.1）
- V1の成果物を固定したgoldenの説明に、サンプルの入力を変えたときはその差だけを作り直す
  ことを書く

受け入れ条件:

- 既定の`supplementary`が§9.1の一覧と一致し、`Design`を含まない
- サンプルの合成データのproduct名が、すべて既定のprimaryかsupplementaryに当たる
- サンプルの成果物の差は、product名の表示（`Design` → `Claude Design`）だけ。V1の成果物を
  固定したgoldenも、入力のproduct名を変えた分のこの差だけを作り直す
- シートの判定と金額は、判定の版（v1・v2）によらず変わらない。一覧に足した名前の需要が
  ある入力で変わりうるのは、`supplementary_high`とdashboardの印だけ
- 特徴量の計算・設定の検証・上書きの規則は変わらない

今回は行わない:

- 分類に無いproductの通知（Step 77）
- 一覧へ名前を足すだけの設定

#### Step 77: 分類に無いproductの通知

依存:

- Step 7
- Step 76（サンプルの分析で通知が出ない状態にしてから入れる）

対象:

- `src/seat_analyzer/domain.py`
- `src/seat_analyzer/product_usage.py`
- `src/seat_analyzer/cli.py`
- `src/seat_analyzer/report/html.py`（コメントだけ）
- `tests/test_product_usage.py`・`tests/test_cli.py`・`tests/test_data_quality.py`
- `docs/reference.md`・`CHANGELOG.md`

実装:

- §9.4の通知
- `docs/reference.md`に、警告の意味と一覧の変え方（一覧の全体を書く）を書く
- dashboardのproductのセクションを組み立てる処理の説明にある「`product`列が無いことは
  CLIの`CAPACITY_SIGNAL_UNAVAILABLE`警告が伝える」という記述を、実装（読み込み時の
  任意カラムなしの警告）に合わせる

受け入れ条件:

- 指定した月の利用者の明細に、primaryにもsupplementaryにも無い名前のproductがあると、
  正式分析の実行時の出力に警告が出る。警告は、CSVに現れた表記と、該当する利用者の全体の
  人数と、`product_policy`の案内を含む
- 分類に無い名前を含む合成の入力で、終了コードは0のまま、成果物に警告の文は載らない
- 照合は特徴量と同じ正規化で行う。前後の空白・Unicodeの正規化形式・大小文字の違いだけで
  一覧の名前に当たる表記は通知しない。部分一致では拾わない（`Design`は`Claude Design`に
  当たらず、通知する）
- `prohibited`だけに書いた名前は、禁止productの警告と分類に無いproductの警告の両方が出る
- `product`列の無い入力・product名が空の行・組織サービス利用の行にだけ現れる名前は
  通知しない
- 複数workspaceの組織ではworkspaceごとに、表示名を前に付けて出る
- `adoption.enabled`の分析で、過去の月にだけ現れる名前は出ず、指定した月の名前は1度だけ
  出る
- 特徴量と成果物（golden）は変わらない
- 速報とdoctorでは出ない。issueの種類の一覧には足す
- サンプルの分析では出ない

今回は行わない:

- doctorの検査への追加
- 組織サービス利用の行の通知
- 通知から外す名前の設定
- 名前ごとの人数

### Track 3: シート変更履歴

正式分析と速報では月中のメンバー変動を表示する。V2 は Step 9 の検出結果を使い、
加入・シート変更の直後を保留する（§10・§12）。

#### Step 9: SeatChangeEvent

依存:

- Step 3

対象:

- `src/seat_analyzer/seat_changes.py`
- `tests/test_seat_changes.py`

実装:

- Members snapshot pairから正準event

受け入れ条件:

- upgrade/downgrade
- added/removed
- unassigned
- 重複なし

今回は行わない:

- report
- 推奨照合

#### Step 10: seat-change-events.csv

変更の期間をたどる専用 CSV の案は見送り。直近の変更は §10 の検出と、
正式分析・速報の月中のメンバー変動で確認できる。

#### Step 11: decision snapshot保存

過去の推奨を再現する控えの案は見送り。再現には本人の照合に加え、当時の単価・設定が
必要になる。現行の判断の根拠は Step 19 の `decision-evidence` で読める。

#### Step 12: 推奨と実変更の照合

推奨と実際の変更の照合は見送り。変更日は観測間の範囲までしか分からず、人の合算需要と
スペース別の変更では単位が異なる。現在の変更の検出は Step 9 と §10 を参照。

### Track 4: V2判定

以下には判定根拠の併記までの初期実装を含む。主製品の条件は Track 11 で外し、現在は
§12 の全製品の規則が正式分析の既定。管理用 CSV の読み取り処理は通常の CLI では使わない
（§7.4・§7.5）。

#### Step 13: V2 domain

依存:

- Step 4

対象:

- `src/seat_analyzer/domain.py`
- `tests/test_decision_v2.py`

実装:

- status
- seat action
- credit action
- reason code

受け入れ条件:

- serialization
- stable value

今回は行わない:

- 判定関数

#### Step 14: asymmetric history config

依存:

- なし

対象:

- `config.yaml`
- `src/seat_analyzer/config.py`
- `tests/test_hardening.py`

実装:

- upgrade=1
- downgrade=2
- recent change期間

受け入れ条件:

- defaultあり
- V1 hysteresis不変

今回は行わない:

- V2判定

#### Step 15: Upgrade rule

初期の V2 は昇格候補に主製品の条件を使っていた。現在の昇格は §12.4・§12.6 の
完全月数と追加クレジットの状態ごとの規則に従う。Track 11 で製品の分類を条件から外した。

#### Step 16: Downgrade rule

評価窓の完全月数は `decision_v2.downgrade.min_complete_months`（既定2）。
初期の主製品の条件は Track 11 で外した。現在は評価窓の全完全月で全製品の需要と実課金を
確認する（§12.5）。

#### Step 17: Admin credit loader

依存:

- Step 2

対象:

- `src/seat_analyzer/admin_inputs.py`
- `config.yaml`
- `tests/test_admin_inputs.py`

実装:

- organization snapshot
- user credit snapshot
- as-of選択

受け入れ条件:

- 入力なしで空result
- 未知値は`NA`
- 同日重複はerror

今回は行わない:

- browser
- decision

#### Step 18: Credit comparator

依存:

- Step 15
- Step 17

対象:

- `src/seat_analyzer/decision_v2.py`
- `tests/test_decision_v2.py`

実装:

- κの3状態に応じた候補化の信号（§12.4の表）
- 継続性

受け入れ条件:

- 設定不明はreview
- 一時需要はcredit候補
- 継続需要はPremium候補

今回は行わない:

- UI

#### Step 19: decision-evidence.csv

依存:

- Step 15
- Step 16
- Step 18

対象:

- `src/seat_analyzer/decision_evidence.py`
- `src/seat_analyzer/report/evidence_csv.py`
- `src/seat_analyzer/cli.py`
- `tests/test_cli.py`

実装:

- `--decision-version v2`
- evidence CSV

受け入れ条件:

- reason codes
- Code/total分離
- V1選択可能
- V2をdefaultにしない

今回は行わない:

- dashboard

### Track 5: 変更後評価

#### Step 20: UsageInterval

変更前後の任意期間の利用集計は見送り。同月の累積支出の差分は詳細資料で読める。
既存の資料で読めない課金推移の候補は [BACKLOG](../BACKLOG.md) を参照。

#### Step 21: 2週間評価

変更後の最初の2週間の増減を評価する案は見送り。休暇や業務量の影響は短期の観測から
分離しにくい。月中の推移は詳細資料で確認できる。

#### Step 22: 4週間評価

変更後の4週間の評価は見送り。28日間は暦月とずれ、正式分析に加えて別の観測日を
維持する必要がある。比較には正式分析の月別の需要と実課金を使う。

#### Step 23: 8週間評価

変更後の8週間の評価は見送り。56日分の観測中の再変更や主副の切り替えが比較に影響する。
月別の需要・実課金と、副を継続する参考判断は §26.5 を参照。

#### Step 24: review.md

変更後の評価を独立した資料にまとめる案は見送り。推奨との照合と8週間の観測を要する。
現行の担当者向け資料は `report` の推奨と考察、`decision-evidence` の判定根拠を
備える（§6.2）。

### Track 6: Browser-assisted取得

Step 25〜30 の旧方式は見送り。現行は専用 Chrome と拡張機能で公式 CSV を取得し、
ログイン期限の確認と週次・月初の定期実行に対応する。領収書は指定時に取得する（§14）。

#### Step 25: Download watcher基盤

見送り（2026-10-07）。ダウンロード先を監視し、新しい CSV を見つける基盤の案は、
専用 Chrome と拡張機能による方式に置き換えた（Step 50〜51・§14）。

#### Step 26: Spend検出・配置

見送り（2026-10-07）。監視先で支出レポートを識別して配置する案は、
拡張機能の取得結果を検証して配置する方式に置き換えた（Step 50〜51・§14.3）。

#### Step 27: Members検出・配置

見送り（2026-10-07）。監視先からメンバー一覧を識別して配置する案は、
拡張機能の取得結果を検証して配置する方式に置き換えた（Step 50〜51・§14.3）。

#### Step 28: Code Analytics検出・配置

見送り（2026-10-07）。監視先から Claude Code analytics を識別して配置する案は、
拡張機能の取得結果を検証して配置する方式に置き換えた（Step 50〜51・§14.3）。

#### Step 29: Collection manifest

見送り（2026-10-07）。監視先を基に取得・配置結果を記録する案は、
拡張機能の実行ごとの manifest に置き換えた（Step 50〜51・§14.3）。

#### Step 30: collect CLI

見送り（2026-10-07）。ダウンロード先の監視を CLI で制御する案は、
拡張機能と `collect --source claude` に置き換えた（Step 50〜51・§14）。

#### Step 31: Admin credit入力補助

追加クレジットの設定用 CSV を作る入力補助は見送り。原本を増やすと二重更新になる。
上限は members-info とスペースの設定で管理する（§7.4・§7.5・§26.3）。

#### Step 50: claude.aiエクスポート取得の土台（config・計画・検証・配置・--dry-run）

依存:

- §14の方式（2026-10-07の実機検証で確定）

対象:

- `src/seat_analyzer/claude_export.py`（新規・層15。importは`ingest`だけ）
- `src/seat_analyzer/config.py`・`src/seat_analyzer/default-config.yaml`
- `src/seat_analyzer/cli.py`
- `tests/test_claude_export.py`・`tests/test_config.py`・`tests/test_cli.py`・
  `tests/test_module_deps.py`

実装:

- config: トップレベルの`claude_export`（`chrome_path`・`profiles_dir`・`staging_dir`・
  `timeout_minutes`）と、`organizations.<組織名>.claude_export`・
  `organizations.<組織名>.workspaces.<workspace名>.claude_export`（`profile`・`org_id`・`kinds`）。
  ロード時に検証する（UUIDの形式・プロファイル名・`kinds`（不活性の区画でも）・`org_id`の無い
  区画に書いた`profile`や既定と違う`kinds`・`workspaces`を持つ組織の直下の区画・同じ`org_id`の
  重複・未知のキー）。計画を作る時点で、大文字小文字や文字の合成の違いだけの組織名・
  workspace名も止める
- `claude_export.py`: 対象の列挙（`gated_targets`）、モードの決定と計画（`resolve_mode`・
  `plan_runs`）、拡張機能へ渡す実行内容とトリガーURL、manifestの読み取りと計画との突き合わせ、
  検証（`verify_export`）と配置（`place_export`）、Preferencesの更新、Chromeの場所・起動
  コマンド・プロセスの列挙と終了コマンドの組み立て（ここまで純粋関数）と、プロセスを起動・
  列挙・終了させる薄いラッパ
- CLI: `collect --source claude --dry-run`。`--org`を複数指定可にし、`--month`とともに必須を
  外す（githubは従来どおり`--org`1つと`--month`が必須で、欠ければ終了コード2）。`--profile`・
  `--dry-run`はclaude専用

受け入れ条件:

- 既定で不活性（`claude_export`未設定なら従来と同じ動き）
- goldenが不変
- `--dry-run`が計画を表示する
- 設定の誤りがロード時に止まる
- 検証で期間と種別の合わないCSVを配置しない
- 追加dependencyなし

今回は行わない:

- 拡張機能（`browser_extension/`）
- ブラウザの起動・待機・終了と配置のCLIへの結線（`--dry-run`の無い`--source claude`は使えない）
- `--setup`・`--login`・`--list-orgs`・`--keep-browser`・`--timeout`
- 利用者向けdocs（usage・setup・reference・README・CHANGELOG）

#### Step 51: 拡張機能とcollect --source claudeの結線

依存:

- Step 50

対象:

- `src/seat_analyzer/browser_extension/`（新規・非.pyの同梱物。wheelに入ることを確かめる）
- `src/seat_analyzer/claude_export.py`・`src/seat_analyzer/cli.py`・`src/seat_analyzer/config.py`・
  `src/seat_analyzer/default-config.yaml`・`src/seat_analyzer/templates/workspace-config.yaml`
- `docs/usage.md`・`docs/setup.md`・`docs/reference.md`・`docs/README.md`・`README.md`・
  `CHANGELOG.md`
- `tests/`

実装:

- 拡張機能（manifestの`key`に公開鍵を入れてIDを固定する。秘密鍵は置かない）: トリガーURLの
  受け取り（コンテンツスクリプトとタブのURL更新の2経路。同じタブは1回だけ起動し、同じ
  run_idは2度実行しない。同じChromeで進行中の別の実行があれば始めない）、組織の切替（Cookie）と
  切替後の確認（組織のAPIの直近の呼び出しが対象のUUIDに揃うこと。支出レポートとClaude Codeの
  ページでも確かめる）、3ページのエクスポート操作（支出レポートは期間の開始が1日であることを
  確かめてからダウンロードする。ダウンロードの受け取りと、開始を確認できないときの扱いは§14.3）、
  ダウンロードのstagingへの振り分け（固定名は拡張機能自身のダウンロードにだけ付ける）、progress.json・manifest.json・orgs.jsonの出力、ログインや外部セキュリティ検証が
  要るときの要操作の表示と待機（最大10分）
- CLI: Preferencesの確認（ダウンロード先がstaging）→ プロファイルのロック（OSのファイルロック）→ run.jsonの
  書き出し → Chromeの起動 → manifestの待機（途中経過の表示。進捗が60秒止まったらブラウザの
  要操作の確認を促し、時間切れではChromeを残して`--import`を案内）→ 検証（ファイル名の組織
  UUIDの照合を含む）・配置 → Chromeの終了（プロファイルが一致し、実行ファイルが起動に使った
  ものと一致するか名前にchrome / chromiumを含むプロセスだけ。見つからなければ警告だけ）→ ロックの解放。`--setup`（プロファイルを作ってChromeを起動し、手順を表示して待たずに終わる）・
  `--finish-setup`（Chromeを終了させ、拡張機能が同梱の場所から読み込まれていることを
  Secure Preferences・Preferencesで確かめてからPreferencesを書く）・`--login`・`--list-orgs`・
  `--import`・`--keep-browser`・`--timeout`
- config: `claude_export.profiles_dir`・`staging_dir`の相対パスの基準を設定ファイルの置き場所に
  する（`paths`と同じ）。`chrome_path`は絶対パスか空文字に限る（§21）
- 利用者向けの手順（初回のセットアップ・月次の取得・手動のフォールバック）

受け入れ条件:

- 実機で複数プロファイルの当月／前月の3種を設定した全スペースから無操作で取得
- ログイン期限切れを安全に扱う（要操作の表示と待機）
- シート／creditの変更操作が存在しない
- 手動フォールバックが動く

今回は行わない:

- 当月・前月以外の月の取得
- 管理画面のcredit設定の取得（Step 31）

#### Step 52: ログインセッションの期限の確認

依存:

- Step 51

対象:

- `src/seat_analyzer/browser_extension/run.js`・`src/seat_analyzer/claude_export.py`・
  `src/seat_analyzer/cli.py`・`src/seat_analyzer/config.py`・`src/seat_analyzer/default-config.yaml`・
  `src/seat_analyzer/templates/workspace-config.yaml`
- `docs/usage.md`・`docs/setup.md`・`docs/reference.md`・`CHANGELOG.md`
- `tests/`

目的:

- 取得の定期実行（日次・週次）を見据え、専用プロファイルのログインセッションがあと何日で
  切れるかを確かめ、期限が近い・切れているときに終了コード1で知らせる。再ログインは
  `--login <profile>`を使う

実装:

- 拡張機能: `action: "check-login"`を足す。claude.aiを開き（遷移の完了と2〜4秒の待ちの後）、
  ページの状態を1秒ごとに最大20秒見る。アプリかログイン画面に定まったら打ち切り、外部
  セキュリティ検証は自動で解けることがあるので上限まで見直す（上限まで検証のままなら
  `challenge`、一度も読めなければ`unknown`）。人の操作は待たない（要操作の表示と待機を使わない）。
  アプリが表示されたときだけ`/api/organizations`を1回読む（上限10秒。組織一覧と同じ関数で、
  HTTPのステータスも返す）。セッションのCookie（`sessionKey`）の有無と期限（期限の無いものが
  混じればnull、複数あれば最も早いもの）と合わせて`session.json`に書く。途中の失敗はできる
  限り観測として書く。Cookieの値は書き出さない
- 拡張機能: 取得の最後にも、manifest.jsonの前にCookieの期限だけを同じ形（`page`・`api`はnull）で
  `session.json`に書く。その失敗は記録だけしてmanifestの保存へ進む
- 拡張機能: `action: "login"`を足す。名前が`sessionKey`で始まるCookieだけを消してから、作業
  タブでログイン画面を開く（待たない・何も書かない）。他のCookie（`lastActiveOrg`等）には
  触れない
- `session.json`は取得のmanifestと独立したファイルにする（取得の結果の読み取りを変えない）
- 判定（`claude_export.session_status`）の優先順位は固定で、上から最初に当たったものを採る:
  1. ログイン画面が表示された → 無効
  2. APIの読み取りがHTTP 401 → 無効
  3. 外部セキュリティ検証のまま・ページの状態を読めなかった・APIの読み取りに失敗（403を
     含む401以外と応答なし。403は権限の問題でもありうるので無効にしない）・アプリなのに
     APIの結果が無い → 不明
  4. Cookieが無い・期限が無い → 不明
  5. 残り日数（期限までの時間を1日単位で切り捨て。表示と比較に同じ整数を使う）が
     `claude_export.login_warning_days`（既定3・0以上の整数）を下回る → 期限間近、それ以外 → 有効
- CLI: `collect --source claude --check-login [<profile>]`。省略時は`claude_export`を設定した
  プロファイルを初出順に重複なく、指定時はそのプロファイルだけ（設定に無くてもよい）を順に
  確かめる。プロファイルごとに設定の確認 → ロック → 起動 → `session.json`の待機（要操作の
  案内は出さない。時間切れはChromeを残してブラウザの確認を案内する。不明のときも`--login`
  ではなく`--check-login <profile> --keep-browser`での再確認を案内する）→ run_idの照合 → 1行の表示 →
  Chromeの終了。確かめた全プロファイルが有効のときだけ終了コード0。`--timeout`・
  `--keep-browser`以外とは併用できない。`claude_export`を設定した組織が無ければ何もせず1
- CLI: 通常の取得の配置の後に`session.json`があれば、Cookieの期限を1行添える（期限間近なら
  `--login`の案内も）。無ければ何も出さず、読めなければ警告1行だけ。取得の成否は変えない
- CLI: `--login`は拡張機能の`action: "login"`のトリガーURLで起動する（設定の済んでいない
  プロファイルでは起動しない）。`--setup`は従来どおりログイン画面を直接開く

注意:

- Cookieの有効期限は上限の目安で、サーバー側のセッションが先に切れることがある。そのため
  APIを実際に読めたかを先に見る
- 通知の手段（OSの通知・チャット）はこのStepの範囲外で、終了コードと表示までにする

受け入れ条件:

- 実機で残り日数が表示される
- 期限切れのプロファイルで「無効」と`--login`の案内が出る
- 有効だが期限間近のプロファイルで`--login` → 再ログイン → 再チェックで期限が更新される
- 既定で不活性（`claude_export`を書いた組織が無ければ何もしない）

今回は行わない:

- 定期実行の仕組みそのもの（launchd・cronの設定）
- 通知の送信

#### Step 53: ページ遷移の間の待ち時間に揺らぎを入れる

依存:

- Step 51

対象:

- `src/seat_analyzer/browser_extension/run.js`
- `tests/test_browser_extension.py`

目的:

- 取得の操作が一定の間隔で並ばないよう、ページ遷移の間に2〜4秒の揺らぎを入れる。現状は
  ページの読み込みが終わってから固定の待ち（2秒）を置いて操作に移るので、遷移の間隔が
  ほぼ一定になる

実装:

- 遷移の完了から操作までの固定の待ち（2秒）を、2〜4秒の一様乱数に置き換える。遷移の前に
  2〜4秒を足す案は、揺らぎの幅が同じで時間だけが延びるため採らない。選んだ待ちは遷移ごとに
  実行ページのログへ1行出す
- ボタンや選択肢を押す前（エクスポート・支出レポートの期間の選択とダウンロード・前月モードの
  Claude Codeの月送り）にも、0.5〜1.5秒の一様乱数の待ちを入れる。待ちはタブ内でボタンを
  探して押す処理を呼ぶ手前に置き、探してから押すまでの間は従来どおり空けない

影響:

- 遷移は組織ごとに3回（メンバー一覧・支出レポート・Claude Code）、押す操作は5回（前月
  モードは6回）なので、当月モードでは1組織あたり取得が平均8秒ほど（遷移の分が0〜6秒、
  押す前の分が2.5〜7.5秒）延び、プロファイルが持つ組織の数に比例する。待機の上限
  （`claude_export.timeout_minutes`、既定15分）に比べて小さい

受け入れ条件:

- 実機で、実行ページのログの時刻から遷移の間隔がばらついていることを確かめる
- 全スペースの取得が従来どおり通る

今回は行わない:

- 操作の順序の入れ替え
- マウス操作の模倣

#### Step 54: 当月モードのClaude Code analyticsの終了日を取得日にする

依存:

- Step 51

対象:

- `src/seat_analyzer/claude_export.py`・`src/seat_analyzer/cli.py`・`src/seat_analyzer/ingest.py`
- `docs/usage.md`・`docs/reference.md`・`CHANGELOG.md`
- `tests/test_claude_export.py`・`tests/test_cli.py`・`tests/test_filenames.py`

目的:

- 当月モードで取得したClaude Code analyticsを、ファイル名の終了日を取得日にした名前で置く。
  claude.aiのエクスポートは部分月でも終了日が月末日の名前で届き、分析はこの終了日をスナップ
  ショットの時点に使う（`ingest.code_snapshots`。速報の「月中のClaude Code活動」の見出しと最新
  区間の増分）。月末日のままでは見出しが月末日になり、週次の取得が同じ名前で上書きして時点が
  残らない。取得日時点のスナップショットとして扱える配置名にする

実装:

- `claude_export.placement_name(filename, kind, mode, fetched_on)`: 種別がcodeかつ当月モードの
  ときだけ、ファイル名の期間の終了日を取得日にする（置き換えるのは年月日の数字だけで、区切りと
  それ以外の文字は保つ。`ingest.replace_range_end`）。他の種別・前月モード・期間を読めない名前・
  取得日が期間の外か終了日と同じときは元の名前
- 取得日はUTCの日付（同じ実行でclaude.aiがmembersのファイル名に付ける日付と揃える）。取得では
  run.jsonの`created_at`と同じ時刻から、`--import`では`created_at`から求める
  （`claude_export.fetched_on_from_record`。無い・ISO 8601でない・タイムゾーンが無ければ止める）
- `place_export`に`dest_name`を足す（単一のファイル名でなければValueError）。検証はstagingの元の
  名前のファイルに対して従来どおり行い、stagingの名前は変えない
- CLI: 名前を変えたときは「配置:」の行に`（終了日を取得日 YYYY-MM-DD に変更）`を添える

受け入れ条件:

- 当月モードで取得したClaude Code analyticsが`…_to_<取得日>.csv`で置かれ、速報の「月中の
  Claude Code活動」の見出しが取得日になる
- 前月モードは元の名前のまま
- `--import`も同じ名前で置く（取得日はrun.jsonの`created_at`）
- stagingのファイルは元の名前のまま
- goldenが不変

#### Step 55: 取得できる時期をUTCの日付で判定する

依存:

- Step 54

対象:

- `src/seat_analyzer/claude_export.py`・`src/seat_analyzer/cli.py`
- `docs/usage.md`・`docs/reference.md`・`CHANGELOG.md`
- `tests/test_claude_export.py`・`tests/test_cli.py`

目的:

- claude.aiのエクスポートの期間はUTC基準で、ツールの当月・前月は実行機のローカル日付で決まる。UTCの
  今日がローカルの月に追いつく前に取ると、支出レポートとmembersは別の月の期間で届いて検証で止まり
  （終了コード1）、Claude Code analyticsは画面の表示月の名前で検証を通り、取得日が期間の外なので
  終了日の置き換えが働かず月末日の名前のまま当月に置かれうる。定期実行では1日・2日に当たる日に
  これが起き、誤った通知と誤った名前のファイルになる。日本時間に固有の「1日・2日は取らない」規則を
  定期実行のスクリプトに持たせる代わりに、タイムゾーンに依らない判定をツール側に置く（§14.1）

実装:

- `claude_export`に時期の判定を足す（例: `not_ready_reason(mode, month, local_today, utc_today)`。
  名前は実装時に決めてよい）。当月モードはUTCの今日の年月がローカルの年月と同じで日が2以上、
  前月モードはUTCの今日の年月がローカルの年月と同じなら`None`。満たさなければ理由の文。理由は
  §14.1の3通り: 必要なUTCの時点（当月は対象月の2日0:00 UTC、前月は翌月の1日0:00 UTC）に達して
  いなければ取得できるようになるローカルの時刻（その時点を`local_timezone()`で直したもの）、UTCが
  先に翌月へ進んでいれば、当月モードは「ローカルが翌月になってから前月モードで」、前月モードは
  「期間を過ぎたので手動で置く」
- CLI: `plan_runs`の後、Chromeを起動する前に判定する。満たさなければ理由を表示して、`--month`の
  省略時は終了コード0、明示時は1。`--dry-run`でも同じ表示（計画は出さない）。各プロファイルの
  起動直前にも判定し直す: いまのローカル日付で`resolve_mode`を引き直して計画と同じモード・月に
  なり、かつ時期の規則を満たすときだけ起動し、そうでなければ対象月を変えずにそのプロファイルを
  理由つきで失敗にする（残りのプロファイルも同じ）。`--import`・`--check-login`・`--list-orgs`・
  `--setup`・`--finish-setup`・`--login`は対象外
- 現在の日時は`claude_export.local_today()`と`claude_export.utc_now()`から取り、テストから差し替える。
  tests/test_cli.pyの`_dry_run`は`local_today`だけを固定しているので、`claude_env`と同じ瞬間に
  `utc_now`・`local_timezone`も固定する（固定しないと実行日によって落ちる）
- docs/usage.mdの「当月は実行機のローカル日付で決まる」に、取得できる時期（日本時間では当月は
  2日9:00以降、前月は1日9:00以降）・3通りの理由・終了コードを添える。docs/reference.mdの
  `--dry-run`（計画を出さない場合）と終了コード（省略時の0の例外）の説明を揃える

受け入れ条件:

- ローカルが日本時間のとき、当月モードは2日9:00以降、前月モードは1日9:00以降だけChromeを起動する。
  それより前は起動せず、理由と取得できる時刻を表示する
- UTCより西のタイムゾーン（例: UTC-8）でローカルの月末の夜に動かすと、UTCの今日が翌月なので当月・
  前月モードとも止まり、当月モードは翌月に前月モードで取るよう、前月モードは手動で置くよう案内する
- `--month`の省略時は終了コード0、明示時は1。`--dry-run`も同じ
- 2つ目以降のプロファイルの起動直前に、UTCの月が変わっている・UTCとローカルが同時に翌月へ進んで
  計画のモード・月と合わなくなった、のどちらでも、そのプロファイルは起動せずに失敗になる
- UTCとローカルが同じ年月の1日に当月モードを動かすと、2日0:00 UTCに当たるローカルの時刻を案内する
- テストはUTC+14とUTC-12、年末年始、2日0:00（UTC）の直前と直後を含み、既存のdry-runのテストが
  実行日によらず通る
- それ以外の日時では計画・取得・配置・表示が変わらない。goldenが不変

#### Step 56: 定期実行の雛形（macOS launchd）

依存:

- Step 55

対象:

- `examples/launchd/collect.zsh`・`examples/launchd/seat-analyzer.collect-weekly.plist`・
  `examples/launchd/seat-analyzer.collect-monthly.plist`・`examples/launchd/install.zsh`（新規）
- `docs/setup.md`・`docs/usage.md`・`docs/reference.md`・`README.md`・`CHANGELOG.md`
- `tests/test_examples_launchd.py`（新規）

目的:

- 週次（当月）と月次（前月）の取得とログインの確認を無人で回し、失敗と期限間近だけ通知する雛形を
  公開する（§14.5）。ツールの機能にはしない

実装:

- §14.5の構成と動き
- docs/setup.mdに「定期実行を設定する（macOS・任意）」の節: 4ファイルの取り方（リポジトリから）、
  `install.zsh <ワークスペース>`の実行と確認（`launchctl print`）、試し方（一時ディレクトリに
  `seat-analyzer init-org --input-dir <一時> <組織名> [--workspaces ...]`で配置先の組織ディレクトリを
  作ってから、`SEAT_ANALYZER_INPUT_DIR`でそこへ配置して本体を直接実行し、登録後は
  `launchctl kickstart`で1回動かす）、ログと通知、解除（`install.zsh --uninstall`）、スリープするMacの
  扱いとlaunchdの前提（§14.5の4点: GUIログイン・起床後の1回の実行・対象月は実行時点・遡及なし）、
  `login_warning_days`を10にする理由（週1回の確認と対応の猶予3日）
- docs/usage.mdの運用例と「定期実行と通知の仕組みはこのツールに含まない」の文を雛形への案内に
  変える。docs/reference.mdの`login_warning_days`の例に週次の値を添える。READMEに1行

受け入れ条件:

- `install.zsh <ワークスペース>`で2つのジョブが登録され、`launchctl print`で見える。再実行で
  入れ替わり、`--uninstall`で消える
- 一時ディレクトリへの配置で、weeklyが当月、monthlyが前月を取得し、どちらも最後に`--check-login`を
  行う。取得か`--check-login`の終了コードが0でないときだけ通知が出て終了コード1
- Step 55が「まだ」と判定する日時の週次は、取得せずにログイン確認へ進み、それが成功すれば正常終了する
  （Step 55の表示がログに残る。偽のコマンドで、取得が終了コード0で何も置かない場合を含める）
- テストが全OSで通る（zsh・macOS固有の検査はその環境でだけ行う）。雛形に個人のパス・組織名が無く、
  `check-text --diff`が0件

#### Step 78: 領収書の取得の土台（計画・検証・配置・Preferences・--dry-run）

依存:

- Step 51
- §14.6

対象:

- `src/seat_analyzer/claude_receipts.py`（新規・層20。importは`claude_export`だけ）
- `src/seat_analyzer/claude_export.py`・`src/seat_analyzer/cli.py`
- `tests/test_claude_receipts.py`・`tests/test_claude_export.py`・`tests/test_cli.py`・
  `tests/test_module_deps.py`

実装:

- 期間の決定（`--month`・`--date`から両端の日付。先の月・日は止める）と、対象の計画
  （プロファイルごと。`--org`・`--profile`の絞り込みと組織名の検査はCSVの取得と同じ。置く名前に
  入れるスペースの名前の重なりも止める）
- 拡張機能へ渡す実行内容（§14.6のspec）と`run_id`
- manifest・progressの読み取りと、計画との突き合わせ（壊れたJSON・形の違う要素は読み込みを止める）
- 検証と配置（§14.6の「CLIの検証と配置」）
- Preferences: 領収書のページからの自動ダウンロードの許可を書く処理と、許可の値の確認
  （`--finish-setup`への結線はStep 79）
- CLI: `collect --source receipt --dry-run`と、引数の組み合わせの検査（§16）。引数の検査を先に
  行い（外れていれば終了コード2）、検査を通った`--dry-run`の無い実行は、まだ使えないことを
  表示して終了コード1で終わる（Chromeを起動せず、何も書かない）

受け入れ条件:

- 既定で不活性（`--source receipt`を実行しなければ従来と同じ動き。`--finish-setup`の書く内容も
  変わらない）
- goldenが不変。CSVの取得の振る舞いが変わらない
- `--dry-run`が計画を表示し、保存先を作らない。`--month`と`--date`の誤り・先の月や日の指定・
  `--output-dir`の欠落（終了コード2）と、違うスペースの名前が同じになる設定（完全に同じ・
  大文字小文字の違いだけ）が止まる。当月の`--month`は通る
- 合成のmanifestとファイルで、検証に通らない領収書（期間の外・名前の形・大きさの食い違い・
  先頭がPDFでない・`%%EOF`で終わらない（`%%EOF`の後ろに続きがあるものを含む）・名前の重なり
  （大文字小文字の違いだけを含む）・件数の食い違い・`ok`がfalseのスペース）を置かない。
  保存先に同じ名前があれば「取得済み」になり、そのファイルは変わらない
- 許可を書く処理は冪等で、claude.aiの分とほかのキーを保つ。値の違う許可は、入っていないものと
  判定する
- 追加dependencyなし

今回は行わない:

- 拡張機能の操作と権限
- ブラウザの起動・待機・終了のCLIへの結線と、`--finish-setup`への結線
- 利用者向けdocs（usage・setup・reference・README・CHANGELOG）

#### Step 79: 拡張機能の領収書の操作とcollect --source receiptの結線

依存:

- Step 78

対象:

- `src/seat_analyzer/browser_extension/`
- `src/seat_analyzer/claude_receipts.py`・`src/seat_analyzer/cli.py`
- `tests/test_browser_extension.py`・`tests/test_cli.py`
- `docs/usage.md`・`docs/setup.md`・`docs/reference.md`・`docs/README.md`・`README.md`・
  `CHANGELOG.md`

実装:

- 拡張機能: ホストの権限、実行内容`receipts`の検査、§14.6の操作（表の読み取り・続きの読み込み・
  日付の解釈・開くリンクと押す前の確認・ダウンロードの扱い）、progress.json・manifest.json・
  session.jsonの出力、§14.6の記録の規則
- 拡張機能: ページの中で行う処理の最初のページの確認（§14.2）を、CSVの取得・組織一覧・
  ログインの確認を含むすべての処理に入れる
- CLI: `--finish-setup`が領収書のページからの自動ダウンロードの許可も書く。取得は、起動前の確認
  （CSVの取得と同じ確認と、自動ダウンロードの許可）→ プロファイルのロック → run.jsonの書き出し →
  Chromeの起動 → manifestの待機（途中経過の表示）→ 検証・配置 → Chromeの終了
- 拡張機能の静的テストのうち、ホストの権限とコードに現れるURLの検査を、claude.aiと領収書の
  ページに合わせる
- 利用者向けの手順（前から使っているプロファイルの`--finish-setup`のやり直し・月ごとの取得・
  拡張機能の権限が増えること）

受け入れ条件:

- 実機で、設定した全スペースの指定した月の領収書を無操作で取得し、保存先に§14.6の名前で置く
- 表の続きを読み込まないと出ない月と、`--date`の指定でも取得できる
- 同じ指定で取り直すと、前に置いた領収書は「取得済み」になり、保存先のファイルは変わらない
- 許可を書いていないプロファイルでは、Chromeを起動せずに`--finish-setup`を案内する。その
  プロファイルでも、CSVの取得とログインの確認は動く
- 合成の請求書のURL・金額・画面の文字（数字を含まないボタンの文字を含む）を使ったテストで、
  成功・ボタンが現れない・遷移の失敗・区画に別の文字のボタンがあるのどの経路でも、それらが
  progress.json・manifest.json・session.json・run.json・実行ページのログ・コマンドの出力に
  現れない
- 合成の画面のテストで、§14.6の条件を満たさない要素（文字が同じでフォームに結び付いたボタン・
  同じ文字の要素が2つ・区画の外のボタン・フォームか入力欄のある領収書のページのボタン）を
  1度も押さない
- 合成の画面のテストで、想定と違うページ（同じホストの別のパス・別のホスト）では、領収書の
  取得・CSVの取得・組織一覧のどの処理も、読み取りも押す操作もしない
- 形の外れた実行内容（実在しない日付・空の`orgs`・重複した`dir`）では、実行の登録・Cookieの
  操作・作業タブの作成が1度も起きない
- 合成の画面のテストで、続きの読み込みの終わり方（続きが無い・区画に別の文字のボタンがある・
  押しても行が増えない・上限の回数）と、ダウンロードが始まらないときの打ち切りが§14.6のとおりに
  なる
- 権限を足した拡張機能で、CSVの取得（当月・前月の3種）とログインの確認が従来どおり動く
- 拡張機能の変更がwheelに入る

今回は行わない:

- 請求書そのもののPDFの取得
- 定期実行の雛形への組み込み
- workspace単位の指定

#### Step 80: CSVのダウンロードの出どころの確認と、応答しない作業タブの扱い

依存:

- Step 79
- §14.1・§14.3・§14.6

対象:

- `src/seat_analyzer/browser_extension/`
- `tests/test_browser_extension.py`と、拡張機能の合成のテスト
- `scripts/`（blobの形のダウンロードの合成の検証）・`docs/download-probe.md`
- `docs/usage.md`・`docs/setup.md`・`docs/BACKLOG.md`・`CHANGELOG.md`

実装:

- CSVの取得: ダウンロードの振り分けと受け取りを、claude.aiのページが作り、routingを置いた後に
  始まったダウンロードに限る（§14.3）
- CSVの取得: 開始を確認できなかったときの作業タブの開き直しと、Claude CodeのCSVの1回の
  取り直し（§14.3）。同じプロファイルの残りの取得を打ち切る扱いは廃止する
- 進行中の実行の記録（`activeRun`）の時刻を、途中経過を書くたびと、領収書を1件処理する
  たびに更新する（§14.2）
- 作業タブの中の処理の、実行ページの側の上限（§14.1）と、CSVの取得の操作が上限に掛かった
  ときの作業タブの開き直し（§14.3）
- 領収書の取得: 手順の名前の記録（§14.6）
- blobの形のダウンロードが、ページがデータを受け取る前の読み込み直しとタブを閉じた後に
  作られないことを確かめる合成の検証を`scripts/`に置く。既存の合成の検証
  （`scripts/download_probe.*`）は、受け取るダウンロードの確認を入れた後も流れるように合わせる

受け入れ条件:

- 合成のテストで、routingを置いた後に始まった最初のダウンロードがclaude.aiのページのもので
  ないとき、その種別が`unexpected download source`の失敗になり、そのファイルが組織の置き場に
  入らない。routingを置く前に始まっていたダウンロードは、置き場に入れず、受け取らず、その後に
  届いた正しいCSVを受け取る。領収書の取得と、拡張機能自身のJSONの保存先は変わらない
- 合成のテストで、開始を確認できなかったとき、次の取得の前に作業タブが新しいタブに替わり、
  残りの種別と組織が取得される。Claude CodeのCSVは新しいタブで1回だけ取り直され、取り直しでも
  開始を確認できなければ、その実行の残りの組織では取り直さない
- 合成のテストで、作業タブの中の処理が上限までに応答しないとき、CSVの取得はその種別の失敗に
  なって作業タブが替わり（開始の待ちと応答の上限の両方に掛かったときも、取り直さない）、
  領収書の取得は§14.6の扱いになり、実行が最後の結果の書き出しまで進む
- 合成のテストで、進行中の実行の記録の時刻が、途中経過を書くたびと、領収書を1件処理する
  たびに更新される
- 合成の検証（実ブラウザ）で、blobの形のダウンロードが、ページがデータを受け取る前の読み込み
  直しとタブを閉じた後に作られない。既存の合成の検証は、ブラウザーなしの確認（CSVの受け取りと
  振り分けの模擬を含む）が通る
- 実機で、CSVの取得（当月・前月の3種）・領収書の取得・ログインの確認が従来どおり動く
- 領収書の取得の記録に、請求書のURL・金額・画面の文字が現れない（Step 79の検査のまま）
- 拡張機能の変更がwheelに入る

今回は行わない:

- Chromeの起動の指定の変更（裏に回ったウィンドウの処理を止めない指定）
- claude.aiを開いた別のタブが作ったダウンロードの識別
- 領収書の取得の、ダウンロードの扱いの打ち切りの見直し

### Track 7: GitHub

#### Step 32: GitHub mapping loader

依存:

- Step 3

対象:

- `src/seat_analyzer/github_collect.py`
- `tests/test_github_collect.py`

実装:

- github-members.csv

受け入れ条件:

- duplicate error
- missing warning

今回は行わない:

- gh実行

#### Step 33: GitHub doctor

依存:

- Step 5

初期の認証確認は Step 0A を参照。

対象:

- `src/seat_analyzer/data_quality.py`
- `src/seat_analyzer/github_collect.py`
- `tests/test_data_quality.py`

実装:

- auth
- org access
- rate status

受け入れ条件:

- token非表示
- 判別できる権限の不足は検査結果に出す（§15.2）。

今回は行わない:

- PR保存

#### Step 34: Repository自動発見

依存:

- Step 33

対象:

- `src/seat_analyzer/github_collect.py`
- `tests/test_github_collect.py`

実装:

- 参照できるリポジトリを列挙する（§15.3）。
- フォーク・テンプレートは除く。アーカイブ済みは含める。

受け入れ条件:

- 手動allowlist不要
- pagination
- fixture gh output

今回は行わない:

- PR

#### Step 35: PR検索とraw cache

依存:

- Step 34

対象:

- `src/seat_analyzer/github_collect.py`
- `src/seat_analyzer/cli.py`
- `tests/test_github_collect.py`
- `tests/test_cli.py`

実装:

- merge date range
- metadataだけ
- upsert
- `collect --source github`（§16.2）

受け入れ条件:

- title/body/codeを保存しない
- repo + numberで一意
- partial結果を明示

今回は行わない:

- 指標計算

#### Step 36: マージPR数

依存:

- Step 32
- Step 35

対象:

- `src/seat_analyzer/github_metrics.py`
- `tests/test_github_metrics.py`

実装:

- user/month merged count
- Bot除外

受け入れ条件:

- merge月帰属
- mapping不足は除外・warning

今回は行わない:

- lead time

#### Step 37: PR lead time

依存:

- Step 36

対象:

- `src/seat_analyzer/github_metrics.py`
- `tests/test_github_metrics.py`

実装:

- created→merged
- median/P75/P90

受け入れ条件:

- timezone正規化
- open/closed unmerged除外
- Draft期間含む

#### Step 38: github-summary.csv

依存:

- Step 37

対象:

- `src/seat_analyzer/report/github_csv.py`
- `tests/test_cli.py`

受け入れ条件:

- referenceラベル
- seat判定へ影響しない
- 任意の GitHub 入力がなくても通常の分析を実行できる

#### Step 39: GitHub follow-up参考表示

席の変更前後で GitHub の成果を比べる案は見送り。マージ月と作業月のずれ、
担当や PR 規模の違いを分けにくく、変更後の観測も要する。
チームの月ごとの推移は §27 の活用資料で読める。

### Track 8: Billingと表示

購入席の読み取り・比較と画面への統合は見送り。現在の dashboard は Step 8D・8E を参照。

#### Step 40: 購入席loader

購入数の読み取りは見送り。管理用 CSV に時点を選ぶ処理はあるが、通常の分析には
使わない（§7.4）。公式の入力で確認できる範囲は次の通り。

メンバー一覧が示すのは各メンバーへのシートの割当状態である。「未割当」の人数から、
購入済みで使われていない席数は求められない。支出レポートとメンバー一覧だけでは、
割当時点と同じ時点の購入数を確定できず、一時的な差から継続的な余剰や削減可能額も
判断できない。購入席との照合、空き席の表示、これらを含む dashboard への統合は対象外。
領収書は指定された PDF の取得に限り、内容は解析しない。

#### Step 41: 割当と購入の分離

購入数と割当数を比べる案は見送り。比較には同じ時点・スペース・席種の購入数と割当数が
必要で、一時的な差は継続的な余剰を示さない。メンバーの割当状態は §7.2、制約は Step 40 を参照。

#### Step 42: Dashboard統合

購入席・変更後評価・GitHub を dashboard に統合する案は見送り。購入席の制約は Step 40、
変更後評価の扱いは Step 24 を参照。GitHub の参考値と現行 dashboard の共有範囲は §6.2、
製品別の表示は Step 8E に示す。

### Track 9: 複数workspace

スペース別の観測、主への需要の合算、副の固定席、切り替えの観測は §26 を参照。

仕様は§26。Phase 1（Step 43〜48）で運用に必要な全部を出し、
Phase 2（Step 49）で主と副の切り替えの観測を足した。

#### Step 43: workspaceの発見と設定

依存:

- なし（既存レイアウトに対する追加）

対象:

- `src/seat_analyzer/ingest.py`（`discover_workspaces`・混在レイアウトの検出）
- `src/seat_analyzer/config.py`（`organizations.<組織>.workspaces`の検証）
- `src/seat_analyzer/leakcheck.py`（入れ子レイアウトを組織ディレクトリとみなす構造判定）
- `src/seat_analyzer/cli.py`（`init-org --workspaces`・doctorの構造検査の結線）
- `src/seat_analyzer/data_quality.py`（§26.8の構造検査）
- `tests/test_ingest.py`・`tests/test_config.py`・`tests/test_leakcheck.py`・`tests/test_data_quality.py`

実装:

- 組織ディレクトリの子で`spend/`を持つものをworkspaceとして列挙する。名前の規則は
  `validate_org_name`と同じ
- 従来レイアウト（組織直下に`spend/`）との混在はエラー
- configの`workspaces`と列挙結果の不一致・主の不在・主の重複はそれぞれ別のメッセージで
  エラー（黙って片方を採らない）
- 混入チェックの組織判定は入れ子レイアウトも組織とみなす。禁止語の収集は再帰なので変えない。
  workspace名は禁止語に加えない
- `init-org <組織名> --workspaces main,second`で入れ子の雛形を作る

受け入れ条件:

- 従来レイアウトの組織の挙動が不変（全既存テスト成功）
- 混在・不一致・主の不在がそれぞれ止まる
- 検査のmessageに絶対パスを含めない

#### Step 44: workspace別の分析と結合

依存:

- Step 43

対象:

- `src/seat_analyzer/analyze/workspaces.py`（新設。analyzeパッケージ内なので層は変えない）
- `src/seat_analyzer/analyze/__init__.py`・`src/seat_analyzer/analyze/pipeline.py`
- `src/seat_analyzer/ingest.py`（発見名とconfigの突き合わせの純粋関数。doctorと共用）
- `tests/test_analyze.py`

実装:

- workspaceごとに`analyze()`を呼び、組織単位の容れ物（workspace→`AnalysisResult`・主の名前・
  configのlabel・飛ばしたworkspace）へ束ねる。単一workspaceの組織は今の`AnalysisResult`が
  そのまま流れる。CLIの結線と`--allow-missing-workspace`はStep 47（出力が揃ってから開く）
- 入れ子レイアウトでは`members-info.csv`を組織直下から読む（workspaceのディレクトリではない）
- κの解決を「アカウント→κ」の1関数に閉じる（主はmembers-infoの列、副はworkspaceの既定値。
  §26.3）
- `fixed_seat`を書いたworkspaceのアカウントはV1判定の対象外ステータスにする
- 対象月にデータが無いworkspaceの扱い（§26.6。まだ始まっていないworkspaceは飛ばす。始まって
  いるのに無ければエラー。許可されたworkspaceは需要0として分析する）
- configと発見名の不一致・主の不在は分析の経路でもエラーにする（doctorだけに頼らない）

受け入れ条件:

- 従来レイアウトと、`workspaces`を1つだけ書いた組織の成果物がバイト一致
- 2 workspaceの各アカウント行の集計値（需要・実課金・トークン・product構成）が、その
  workspaceを単独の組織として実行した結果と一致（判定の合算はStep 45で入れる）
- 副が始まる前の月の再生成が止まらない。始まった後の欠月はフラグなしで止まる

#### Step 45: 人の層と判定（合算・払い出し・継続）

依存:

- Step 44

対象:

- `src/seat_analyzer/analyze/persons.py`（新設・純粋関数）
- `src/seat_analyzer/analyze/pipeline.py`・`src/seat_analyzer/analyze/workspaces.py`
  （合算需要の結線と、払い出した月の解決）
- `src/seat_analyzer/analyze/credits.py`（上限到達の述語）
- `src/seat_analyzer/report/format.py`（部署別・チーム別を人単位で数える）
- `tests/test_analyze.py`・`tests/test_persons.py`

実装:

- §26.4の人の行
- 複数アカウント保有者の主の行を合算需要で判定し直す（§26.4の両軸の規則。履歴の各月も合算）
- §26.5の払い出し判定・継続判定・複数アカウント保有者の実課金
- 部署別・チーム別サマリを人の層から計算する（アカウント数を人数として数えない）。集計の実体は
  `report/format._group_summary_rows`で、人の表を渡せば人単位になる（`report/stats.py`の
  分布はアカウント単位の指標なので触らない）

受け入れ条件:

- 主が$100・副が$300の合成データで、主の行の推奨が合算$400で決まる（単独$100なら降格に
  なる例）
- 各判定が定義どおり（合成データで閾値の境界・上限到達の1か月成立・払い出し月の除外・
  「データ蓄積待ち」・κ無効の「判断材料なし」を含む）
- 同じ入力から常に同じ行順（emailをタイブレークにする）
- 単一workspaceの部署別・チーム別が不変

#### Step 46: V2の合算（decision-evidence）

依存:

- Step 45

対象:

- `src/seat_analyzer/decision_evidence.py`（`evaluate_org`・人ごとの履歴と完全性）
- `src/seat_analyzer/analyze/pipeline.py`（V2の材料に明細を持たせる・`add_demand`の公開）
- `src/seat_analyzer/analyze/workspaces.py`（払い出した月の保持・`has_multiple_workspaces`）
- `src/seat_analyzer/report/evidence_csv.py`
- `tests/test_decision_evidence.py`・`tests/test_analyze.py`

実装:

- §26.9。複数アカウント保有者の`SubjectHistory`を月別合算で組み、主の行1本にする。副の行は
  作らない
- Identity解決はworkspaceごと（§26.4）。合算はemailで結ぶ
- 履歴と完全性は人ごと（副の部分月は不完全月・副の欠月は打ち切り）
- `workspace`列に主の名前を書く（configの`workspaces`が2つ以上の組織だけ）

受け入れ条件:

- 主$300・副$300の合成データで、evidenceの行が1本で需要$600になる
- 副が始まる前の月は主だけの値で、合算の月と暦で連続する
- 副の欠月で降格の評価窓がずれない。副にアカウントの無い人は副の部分月・欠月の影響を受けない
- 単一workspaceのdecision-evidenceがバイト一致
- 語彙（`SeatAction`・`ReasonCode`）を増やさない

#### Step 47: 複数workspaceの出力

依存:

- Step 46

対象:

- `src/seat_analyzer/ingest.py`（`discover_org_months`）・`src/seat_analyzer/config.py`
  （`label`の重複検査）
- `src/seat_analyzer/analyze/`（`OrgAnalysisResult.nested`・`single_org_result`・
  `summarize_org`・`own_demand_users`の公開・固定シートと違う種別の警告・
  `PersonLayer.payout_workspace`・`ContinuationJudgment.evaluation_months`・種別不一致の理由の文言）
- `src/seat_analyzer/report/`（markdown・details・html・csv_out・usage_csv・format・新設の
  `spaces.py`）
- `src/seat_analyzer/templates/`（partialの見出しに表示名・新設の`workspaces.html.j2`と
  `spaces.html.j2`）・`src/seat_analyzer/prompts/`（固定シートと複数スペースの観点）
- `src/seat_analyzer/cli.py`（入れ子レイアウトの結線・`--allow-missing-workspace`・速報の扱い・
  V2を`evaluate_org`に一本化）
- `examples/`（2 workspaceの合成組織org-cと`examples/config.yaml`）・`README.md`・
  `docs/setup.md`・`.github/workflows/ci.yml`（E2Eに`--config examples/config.yaml`）・
  `CHANGELOG.md`
- `tests/golden/`・`tests/test_golden.py`・`tests/test_spaces.py`（新設）・`tests/test_cli.py`・
  `tests/test_report_split.py`・`tests/test_dashboard_shell.py`・`tests/test_config.py`・
  `tests/test_persons.py`・`tests/test_analyze.py`

実装:

- §26.6（`--allow-missing-workspace`の検証）・§26.7
- `cli._reject_nested_layout`を廃止し、`analyze`（正式）・`discuss`・`collect`は入れ子レイアウトを
  通す。対象月の決定と欠月のスキップは組織単位（入れ子は全workspaceの月の和集合）
- 出力関数は`OrgAnalysisResult`を受け取り、複数workspaceの組織でなければ唯一のworkspaceの結果で
  従来の経路を通す（従来の`AnalysisResult`もそのまま受け付ける）

受け入れ条件:

- 単一workspaceのgolden 5ケースがバイト一致（`full/summary/2026-06.md`・速報2ケースを含む）
- `full-all`にorg-cの6種（report / details / dashboard / recommendations / usage-summary /
  decision-evidence）と`summary/2026-08.md`が追加され、org-bの2026-08の成果物は不変
- org-cの成果物で合成データの期待判定（払い出し・継続・主での実課金・V1の変更推奨）が出る
- recommendations / usage-summary / decision-evidenceの`workspace`列がemailの次にあり、副が
  始まっていない月でも列がある。連結で欠けた任意列は空欄／「—」で、生成が落ちない
- dashboardの3不変条件（メールはローカル部のみ・$100以上は整数・外部通信なし）がorg-cでも成立し、
  タブ並びはoverview / actions / members / org / spaces / notes、単一workspaceでは従来の5つ。
  `dashboard.css`・`dashboard.js`は不変
- `analyze --preview`は入れ子の組織を複数組織の実行では通知して飛ばし、単一対象では止まる。
  `--allow-missing-workspace`は未知の名前・`--preview`併用で止まり、指定したworkspaceの欠月は
  需要0で完走して警告がレポートに残る。全workspaceを指定した欠月も完走する。`discuss`・`collect`は
  入れ子レイアウトを受け付ける
- 固定シートのworkspaceでは感度分析・付与候補が出ず、`label`の重複はconfigのロードで止まる
- 追加した文言は`check-text`を通し、差分は`check-text --diff`で0件
- `uv run pytest`と`uv run ruff check .`が通り、CIの全ジョブが緑

#### Step 48: 速報・doctorの人の検査・docs（v1.3.0）

依存:

- Step 47

対象:

- `src/seat_analyzer/analyze/preview.py`（任意引数`workspace`・`members_info_dir`・
  `extra_demand`と、未丸めの観測需要`own_demand`）・`src/seat_analyzer/analyze/workspaces.py`
  （`OrgPreviewResult`・`preview_org`・`preview_days`。発見と設定の突き合わせを正式分析と共用）・
  `src/seat_analyzer/analyze/persons.py`（`preview_persons`）
- `src/seat_analyzer/report/`（markdown・html・spaces・text）・`src/seat_analyzer/templates/`
  （preview-dashboardのworkspaceごとの節・credit-reachの見出しに表示名・新設の
  `preview-workspaces.html.j2`と`preview-persons.html.j2`）・
  `src/seat_analyzer/prompts/aspects-preview.md`
- `src/seat_analyzer/cli.py`（速報の入れ子レイアウトの拒否を外す・観測日数の決定・
  `discuss --preview`）
- `src/seat_analyzer/data_quality.py`・`src/seat_analyzer/domain.py`（§26.8の人の検査と
  `MISSING_HISTORY_MONTH`の規則）
- `docs/usage.md`・`docs/reference.md`・`docs/setup.md`・`docs/README.md`・`README.md`・
  `CHANGELOG.md`
- `tests/golden/`（新ケース`preview-multi`）・`tests/test_golden.py`・`tests/test_preview.py`・
  `tests/test_cli.py`・`tests/test_data_quality.py`

実装:

- §26.7の速報。`preview()`は1 workspace分のまま任意引数を足し、組織単位は`preview_org`が束ねる
  （正式分析の`analyze`と`analyze_org`と同じ分担）。出力関数は複数workspaceの組織でなければ
  唯一のworkspaceの結果で従来の経路を通す
- §26.8の人の検査と`MISSING_HISTORY_MONTH`の規則と、まだ始まっていないworkspaceの対象月の
  検査（§26.8の「対象月」）
- 入力レイアウト・config・レポートの節・CSVの列・移行手順（既存の3ディレクトリを主workspaceへ
  移す。`members-info.csv`と`github-cache/`は動かさない）を文書化する。`fixed_seat`は副スペース
  （複数workspaceの組織）のための設定と書く

受け入れ条件:

- 単一workspaceの速報・正式分析のgolden 5ケースがバイト一致
- 新ケース`preview-multi`（org-cの2026-08）で、スペース別・連結した一次判断テーブル・人別の
  需要・workspaceごとの節がMarkdownとHTMLの両方に出て、主の行の需要は合算値・観測系は各
  アカウント自身の需要
- 固定シートのworkspaceのStandard / Premiumは「対象外（固定シート）」、観測需要がほぼゼロなら
  「遊休候補」、付与候補は出ない
- 移行手順どおりに動かした組織（`workspaces`が1つ）の速報・正式分析の出力が移行前とバイト一致
- 観測日数の食い違い・始まったworkspaceの欠月・`--allow-missing-workspace`との併用で止まり、
  未開始のworkspaceは警告して飛ぶ。`discuss --preview`が入れ子レイアウトを受け付ける
- doctorの3つの検査が定義どおりに出て、`MISSING_HISTORY_MONTH`が最古のspendの月より前の月に
  出ない。読めないmembers-infoがあっても`--format json`が出力される。まだ始まっていない
  workspaceは過去の月の検査でerrorにならない
- 追加した文言は`check-text`を通し、差分は`check-text --diff`で0件
- `uv run pytest`と`uv run ruff check .`が通り、CIの全ジョブが緑

#### Step 49: 切替の観測（Phase 2）

依存:

- Step 48
- 主と副で、月初からの観測の終了日が2回以上一致する入力（§26.10）

対象:

- `src/seat_analyzer/analyze/midmonth.py`
- `src/seat_analyzer/analyze/persons.py`・`src/seat_analyzer/analyze/__init__.py`
- `src/seat_analyzer/report/spaces.py`・`src/seat_analyzer/report/details.py`
- `src/seat_analyzer/prompts/aspects-full.md`・`tests/test_switch_observation.py`
- `docs/reference.md`・`docs/roadmap/implementation-design.md`・
  `docs/roadmap/implementation-status.md`・`CHANGELOG.md`

実装:

- 複数workspaceの組織のdetailsに「主と副の切り替え（副の表示名）」を副ごとに出す。
  並びは他のworkspaceごとの節と同じく、主の次は名前の昇順。
  対象は主にアカウントがあり、その副にシートのあるアカウント（`holds_seat`）を持つ人。
  主のシート種別は問わず、対象月の利用がゼロでも行を出す。副で未割当だけの人は除く
- 対象月の月初開始の累積スペンドについて、主と副の両方で1本ずつある終了日だけを使う。
  同じ終了日のファイルが複数ある日付は、そのworkspaceでは使わない。共通日が2つ未満、
  または対象者がいない副の節は出さない
- 最初は月初から最初の共通日まで、以後は前の共通日から次の共通日までを区間とする。
  表記は`月初→〜MM-DD`・`〜MM-DD→〜MM-DD`。日数は最初が`FilePeriod.days`、以後が終了日の差
- 列はユーザ・区間・日数・主のAPI換算需要の増分・副のAPI換算需要の増分・主の実課金の増分。
  需要は`computed_cost_usd`（`cost_basis`に依らない）、実課金は`net_spend`のemail別合計。
  emailの行が無い時点と実課金列が無い場合は0とし、丸め前の累積の差を取ってから小数2桁に
  丸め、既存の`_fmt_delta`で表示する。行はemail昇順・区間の古い順
- `_compute_snapshot_diff`の追加キーで終了日・日数・丸め前の累積を渡し、`persons.py`の
  純粋関数で突き合わせて`PersonLayer`に持たせる。既存キー・描画・警告は変えない
- detailsではworkspaceごとの月中推移の直後、Claude Code活動の前に置く。使った時点と、
  使わなかった時点の表示名・理由を表の前に示し、読み方を表の後に置く。
  見出し・描画・読み方は`spaces.py`にまとめる
- 節のある月だけreportの「複数スペースの利用」にdetailsへの案内を1行足す。
  考察プロンプトには継続判定の補助材料として読む指示を足す。dashboard・速報・CSVには出さず、
  新しいconfigキーや閾値は作らない

受け入れ条件:

- 終端日が一致しない区間は出さない（近い日付で無理に合わせない）
- 単一workspaceの出力が不変
- 同じ両端日の区間の増分は既存の月中の利用推移と一致する
- 同じ終了日のファイルが複数ある日付は使わない

### Track 10: Claude Code の習熟度の時系列

活用と開発成果の時系列資料は §27 を参照。習熟の段階の保留条件は §27.6、
作者が Claude のコミットの帰属は Step 75 と §15.7 に示す。主製品とどれかの製品の利用率は
Step 81 と §27.5・§27.8 を参照。組織をまたぐ運用者向けの資料は Step 82〜92 と §28 を参照。

#### Step 57: BigQuery の実態確認（調査）

依存:

- なし

対象:

- `docs/roadmap/implementation-status.md`（検証記録）
- ワークスペースの`config.yaml`（project・dataset の名前。公開しない）

実装:

- `bq` CLI で`INFORMATION_SCHEMA`と`--dry_run`だけを使い、テーブルの形（collector から BigQuery
  までの経路）、信号（メトリクス・イベント）、属性（`user.email`・`organization.id`・`vcs.*`・
  `app.version`）、content logging の有無、蓄積の開始日と保持期間、導入している組織、1 か月の
  読み取り量と費用を確かめる
- 読む前に dry-run の読み取り量を提示して許可を得る。本文・引数の列は SELECT しない

受け入れ条件:

- §27.3 の SQL テンプレートを書くのに要る事実（テーブル名・列名・属性の有無・パーティション列）が
  検証記録にある（一般化して書く。project・dataset・組織名は書かない）
- 網羅率（§27.4）の初期値の見当（導入した組織で、spend の Claude Code 需要に対する OpenTelemetry の
  費用の比）
- `otel.maximum_bytes_billed`の既定の根拠

今回は行わない:

- コードの変更

#### Step 58: PR キャッシュにコミットを保存

依存:

- Step 35

対象:

- `src/seat_analyzer/github_collect.py`
- `tests/test_github_collect.py`
- `docs/reference.md`

実装:

- 検索の GraphQL に`commits`を足す（§7.6・§15.7）。総数が 1 回の上限を超える PR は PR ごとに続きを
  辿る
- schema 2。schema 1 のキャッシュは読め、`collect`は全窓を取り直して schema 2 で書く

受け入れ条件:

- コミットのメッセージ・ファイル一覧・作者の名前を問い合わせに書かない（禁止フィールドのテスト）
- 1回で取り切れない PR は PR 単位で続きを辿る（GitHub の上限の250件まで）
- 読めない要素があればページ全体を読めなかった扱い（既存の規則）
- schema 1 のキャッシュを読んだ`collect`は全窓を取り直し、schema 2 の完了済みの窓は問い合わせない

今回は行わない:

- 集計・出力

#### Step 59: コミットの作者で行数を集計

依存:

- Step 58

対象:

- `src/seat_analyzer/github_metrics.py`
- `src/seat_analyzer/report/github_csv.py`
- `src/seat_analyzer/cli.py`（前の月のキャッシュの読み込みと通知）
- `src/seat_analyzer/config.py`・`src/seat_analyzer/default-config.yaml`
  （`github.large_commit_lines`・`github.commit_lookback_months`）
- `tests/test_github_metrics.py`・`tests/test_github_csv.py`・`tests/test_cli.py`・
  `tests/test_config.py`
- `docs/reference.md`

実装:

- §15.7

受け入れ条件:

- 既存の列（PR 数・lead time・内訳）の値は変わらず、新しい列は末尾に付く
- マージコミット、PR のマージで作られたコミット、前の月までの PR に出ていたコミットを数えない
- 複数の PR に出るコミットは、最も早く merge された PR で1回だけ数える
- 作者の解決は login → 帰属する PR の作成者 → `unresolved`の順で、メールアドレスを見ない
- Bot が作成した PR のコミットも作者で数える
- 上限を超えるコミットは上限つき合計から外れ、件数に残る
- 数えたコミットは対象者か`unresolved`のどちらか1つに入り、合計が一致する
- schema 1 のキャッシュでは新しい列が空欄で`GH_COMMITS_MISSING`
- 前の月のキャッシュが無い・コミットを持たない・収集が完了していないときは、月を挙げて警告する

今回は行わない:

- 人 × 月の表

#### Step 60: collect --source otel

依存:

- Step 57

対象:

- `src/seat_analyzer/otel_collect.py`（新規・層 15）
- `src/seat_analyzer/sql/`（同梱の SQL。`.py`でない同梱物）
- `src/seat_analyzer/cli.py`
- `src/seat_analyzer/config.py`・`src/seat_analyzer/default-config.yaml`
- `tests/test_otel_collect.py`
- `docs/setup.md`・`docs/usage.md`・`docs/reference.md`・`CHANGELOG.md`

実装:

- §27.2・§27.3・§7.7

受け入れ条件:

- 読むのはイベントの表だけで、メトリクスの表を読まない
- 同梱の SQL が参照する列が許可リストに閉じ、本文・引数・パス・リポジトリ・費用の列を
  含まない（テストが SQL を検査する）
- 名前を持ちうる属性（ツール・エージェント・スキル・プラグイン・MCP サーバー・コマンドの
  名前と`query_source`）の値が、区分か有無に畳まれてキャッシュに入る
- `organization.id`が`organization_ids`に一致しない・空のイベントと、利用者のメールアドレスが
  空のイベントを集計せず、件数を分けて記録する
- 必須の列が表に無ければ問い合わせずに止まり、任意の属性の列が無ければ、その属性を付いて
  いないものとして数えて名前を記録する
- 終わっていない月は取得しない。`--dry-run`は保存しない
- dry-run の見積もりが上限を超えたら実行しない
- `bq`の出力は fixture で検証し、unit test はネットワークに出ない
- 同じ問い合わせ結果から、同じ行の並びのキャッシュになる
- 認証なし・権限なし・0行の結果・行数や件数の不一致で、部分結果を完全な結果として保存しない
- 取得元の表か組織 UUID が今の設定と違うキャッシュを、読み戻しで受け付けない
- wheel に同梱の SQL が入る
- `otel`を設定していない組織の取得は設定の案内で止まり、分析の成果物は変わらない

今回は行わない:

- doctor・網羅率・指標
- 別の形の表への対応、`bq`の場所を指定する設定
- Windows での実機の確認（`bq`がバッチファイルで提供される環境での起動）

#### Step 61: OpenTelemetry の網羅率

依存:

- Step 60

対象:

- `src/seat_analyzer/data_quality.py`・`src/seat_analyzer/domain.py`
- `src/seat_analyzer/config.py`・`src/seat_analyzer/default-config.yaml`
- `src/seat_analyzer/cli.py`
- `tests/test_data_quality.py`・`tests/test_config.py`・`tests/test_cli.py`
- `docs/setup.md`・`docs/usage.md`・`docs/reference.md`・`CHANGELOG.md`

実装:

- §27.4・§27.2・§17

受け入れ条件:

- 比は出力トークンで見る（OpenTelemetry の API リクエストの出力トークン ÷ spend の対象
  product の出力トークン）
- 対象 product・比の閾値・判定する最小の出力トークンは config
- `otel`の無い組織では issue が出ない
- その月のキャッシュが無いとき・対象月の spend が無いか全月と確かめられないとき・workspace の
  構成が設定と食い違うときは、OpenTelemetry の issue が出ない
- 読めないキャッシュ・出力トークンの無いキャッシュ・spend の product 名が空の行と、対象
  product で出力トークンを読めない行を、届いていると扱わず、確かめられないことを issue で
  伝える
- 人 × 月の状態を後続が参照できる形（純粋関数の戻り値）で返す
- doctor は BigQuery に接続しない（`bq`を呼ばない）
- 分析の成果物は変わらない

今回は行わない:

- 人 × 月の表（OpenTelemetry 由来の列を空欄にするのは Step 71）
- 分析の実行時の通知（Step 71 で、列と一緒に出す）
- doctor からの BigQuery の検査（認証・表・列。取得のコマンドの`--dry-run`で確かめる）

#### Step 62: 人 × 月の表

依存:

- Step 59

対象:

- `src/seat_analyzer/adoption.py`（新規・層 25）
- `src/seat_analyzer/report/adoption_csv.py`（新規）
- `src/seat_analyzer/report/naming.py`
- `src/seat_analyzer/cli.py`（過去の月の作り直しと、GitHub の1か月分の手順の共有）
- `src/seat_analyzer/config.py`・`src/seat_analyzer/default-config.yaml`（`adoption.enabled`）
- `tests/test_adoption.py`・`tests/test_adoption_csv.py`・`tests/test_cli.py`・
  `tests/test_config.py`・`tests/test_module_deps.py`
- `docs/reference.md`・`docs/usage.md`

実装:

- §27.8 の人 × 月の表（`adoption-people`）。§27.5 のうち、元データが spend・code-analytics・
  GitHub の行（OpenTelemetry 由来の列・検知の列はまだ出さない）

受け入れ条件:

- `adoption.enabled: false`（既定）で既存の成果物がバイト一致し、`reports/summary/`に新しい
  ファイルを書かない
- 有効にした正式分析で`reports/summary/adoption-people-<YYYYMM>-<org>.csv`を書く（1組織だけの
  実行でも書く。速報では書かない）
- 行はその月にシートを持つ人 × 入力にある全月（対象月まで）で、メール昇順・月昇順
  （件数の多い順に並べない）
- どの月の行も、その月を対象月にして分析したときの値と一致する（対象月の行は usage-summary・
  github-summary の同じ人の値と一致する）
- GitHub 分析を有効にしていない組織でも書ける（該当の列が空欄）
- `github_data`の状態ごとに、規定の列だけが空欄になる（§27.8）。直前の月のキャッシュが
  読めない月はコミットの列が空欄で、`github.commit_lookback_months`が0ならこの扱いをしない。
  収集が完了していない月は、状態によらず`github_cache_complete`が False になる
- GitHub ID が login でない人は GitHub の列が空欄
- 複数スペースの組織は人で1行にし、需要・リクエスト数・LoC はアカウントの値の和
- 比率は分子と分母を列に持ち、分母が0・空欄なら空欄
- 過去の月が入力の欠けで分析できないときは、その月を飛ばして通知し、残りの月と対象月の
  成果物は書く
- github-summary の出力は変わらない

今回は行わない:

- チーム × 月の表・レポート・OpenTelemetry の列・検知

#### Step 63: 習熟の段階

習熟の段階は保留。案と見直す条件は §27.6 を参照。

#### Step 64: 管轄外の検知

依存:

- Step 62
- Step 65（レポートの印）

対象:

- `src/seat_analyzer/adoption.py`
- `src/seat_analyzer/report/adoption_csv.py`・`src/seat_analyzer/report/adoption_html.py`
- `src/seat_analyzer/templates/adoption-report.html.j2`・
  `src/seat_analyzer/templates/adoption-report.css`
- `src/seat_analyzer/config.py`・`src/seat_analyzer/default-config.yaml`
  （`adoption.outside_org_min_lines`）
- `src/seat_analyzer/cli.py`
- `tests/test_adoption.py`・`tests/test_adoption_csv.py`・`tests/test_adoption_html.py`・
  `tests/test_config.py`・`tests/test_cli.py`
- `docs/reference.md`・`docs/usage.md`・`CHANGELOG.md`

実装:

- §27.7（判定と、人 × 月の表の2列）・§27.5（集まりの人数）・§27.8（2つの表の列と、
  レポートの印と行）・§27.2（行数の下限の設定）

受け入れ条件:

- 該当した人を母集団から外さない（2つの表のほかの列と、レポートのほかの値が変わらない）
- OpenTelemetry に依存しない（`otel`の無い組織でも出る）
- 判定するのは GitHub ID が login の人だけで、`なし`と未記入の人は空欄
- GitHub の材料の状態が`ok`でない月・GitHub の収集が完了していない月・Claude Code が
  加えた行が空欄の月は空欄にする（該当なしと区別する）
- 該当するのは、加えた行が下限以上で、コミットもマージ PR も0件のときだけ（下限ちょうどは
  該当・コミットか PR のどちらかが1件でもあれば該当しない）
- 連続して該当した月数は、暦で連続する月で数え、該当しない月・判定できない月・行の無い月で
  途切れる
- チーム × 月の表の人数は、GitHub ID が login の人のうち該当した人の数で、login の人が
  0人の集まりと、login の人に判定できない人がいる月は空欄
- `adoption.outside_org_min_lines`は1以上の整数だけを受け付け、既定は 1000
- レポートの人ごとの一覧で、該当する月に印が付き、凡例と指標の読み方に意味が出る。
  集まりの数値の表に、人数の行が出る。支出レポートが月の途中までの月は、人数の行の
  前月比・3か月比を出さない
- GitHub 分析の無い組織では、3つの列が空欄で、レポートに印・凡例・行が出ない
- 2つの表のそれまでの列の並びと値、ほかの成果物の出力が不変

今回は行わない:

- リポジトリ属性による内訳・SHA 結合
- 該当した人を除いた値（マージ行あたりの費用など）の併記
- 集まりの一覧・散布図への追加

#### Step 65: レポート（HTML）

依存:

- Step 72

対象:

- `src/seat_analyzer/report/adoption_html.py`（新規）
- `src/seat_analyzer/templates/adoption-report.html.j2`・
  `src/seat_analyzer/templates/adoption-report.css`（新規）
- `src/seat_analyzer/report/adoption_csv.py`（セルの字句を作る関数の共有）
- `src/seat_analyzer/report/naming.py`・`src/seat_analyzer/report/__init__.py`
- `src/seat_analyzer/cli.py`
- `tests/test_adoption_html.py`・`tests/test_cli.py`
- `docs/reference.md`・`docs/usage.md`・`README.md`・`CHANGELOG.md`

実装:

- §27.8 のレポート（`adoption-report`）

受け入れ条件:

- `adoption.enabled`が有効な正式分析で、2つの表と同じ実行のなかで
  `reports/summary/adoption-report-<YYYYMM>-<org>.html`を書く（1組織だけの実行でも書く）。
  無効（既定）と速報では書かない。設定キーを足さない
- 表示する値は、人 × 月の表とチーム × 月の表の CSV の字句から計算できる値だけ
  （レポートのためだけの集計を足さない）
- 前月比は最新の月とその前の月、3か月比は直近3か月の平均とその前の3か月の平均で比べ、
  材料がそろわないとき・材料に途中の値があるときは出さない
- 月の軸は最初の月から最新の月までの暦の月で、行の無い月は値なしの月として並ぶ
- 途中の値の月に印が付き、冒頭に印の意味が出る
- GitHub 分析の無い組織では GitHub の指標を出さず、その旨が出る
- 集まりの一覧の名前（組織全体を含む）から、その集まりの数値の表へ移れる
- 需要が負の人がいても書ける
- 既存 dashboard と、既存の成果物・2つの表の出力が不変
- 外部通信なし・JavaScript なしで全内容が読める・メールはローカル部のみ
- 明るい配色と暗い配色の両方で読める
- 人の並びは部署とメールの順で、量の多い順に並べない
- 出力に HTML コメントを残さない
- 同じ入力から同じバイト列になる（絶対パス・時刻を書かない）
- wheel にテンプレートと CSS が入る

今回は行わない:

- 管轄外の印・OpenTelemetry の指標・段階・週次の粒度・色の段の境目の設定

#### Step 71: 表に OpenTelemetry の列を足す

依存:

- Step 61
- Step 72
- Step 65

対象:

- `src/seat_analyzer/otel_metrics.py`（新規・層 20）
- `src/seat_analyzer/data_quality.py`
- `src/seat_analyzer/adoption.py`
- `src/seat_analyzer/report/adoption_csv.py`・`src/seat_analyzer/report/adoption_html.py`
- `src/seat_analyzer/templates/adoption-report.html.j2`
- `src/seat_analyzer/cli.py`
- `tests/test_otel_metrics.py`・`tests/test_data_quality.py`・`tests/test_adoption.py`・
  `tests/test_adoption_csv.py`・`tests/test_adoption_html.py`・`tests/test_cli.py`・
  `tests/test_module_deps.py`
- `docs/reference.md`・`docs/usage.md`

実装:

- §27.5 の OpenTelemetry の値を、人 × 月の表・チーム × 月の表の列（§27.8）と、レポートの
  指標の行・図・読み方（§27.8 の「OTel の指標」）に足す
- OpenTelemetry の指標は、GitHub の成果の指標と同じ表・同じレポートに並べる。成果が変化した
  月に、使い方がどう動いていたかを読む手がかりにするため（§27.1）。OpenTelemetry だけの
  成果物は作らない
- 網羅率（§27.4）の判定を、分析の実行時に doctor と同じ入力で行う。月の状態・空欄にする
  人・実行時の通知は §27.4 と §27.8 のとおり
- キャッシュの形式と取得は変えない（指標は、今の集計名と区分から出せる）

受け入れ条件:

- `otel`の無い組織では、月の状態が`not_configured`で、ほかの OpenTelemetry の列が空欄に
  なる。それ以外の列の値は変わらない。レポートの出力も変わらない
- 網羅率の状態が`low`・`missing`・`unknown`の人 × 月は、件数の列が空欄で、集まりの値にも
  入れない。月の状態が`ok`の月では、表に行のある人の網羅率の状態が、同じ月の doctor の
  判定と一致する（判定の結果に居ない人は`not_judged`）
- 月の状態が`ok`でない月は、全員の網羅率の状態と件数の列が空欄になる。キャッシュを読めない
  月があっても、分析は最後まで終わり、通知が出る
- 集まりの人数・合計・中央値は、同じ月・同じ集まりの人の、人 × 月の行の値から数えた値と
  一致する
- 比は分子と分母を列に持ち、レポートの値を2つの表から検算できる
- スキル・エージェント・MCP・コマンドの名前を列にも値にも出さない

今回は行わない:

- 段階
- 集まりの一覧・最新の月の要約・人ごとの一覧・散布図への追加
- 表に出さないと決めた値（§27.5）と、非対話の内訳（§27.10）

#### Step 72: チーム × 月の表

依存:

- Step 62

対象:

- `src/seat_analyzer/adoption.py`
- `src/seat_analyzer/github_metrics.py`（対象者の PR ごとの値）
- `src/seat_analyzer/report/adoption_csv.py`
- `src/seat_analyzer/report/naming.py`
- `src/seat_analyzer/cli.py`
- `tests/test_adoption.py`・`tests/test_adoption_csv.py`・`tests/test_github_metrics.py`・
  `tests/test_cli.py`
- `docs/reference.md`

実装:

- §27.8 のチーム × 月の表（`adoption-teams`）と、§27.5 の集まりの指標

受け入れ条件:

- 行は組織全体・部署・チームの3種で、種別・名前・月の昇順
- 人数と合計は、同じ月・同じ集まりの人の、人 × 月の行の値（丸める前）から数えた値と
  一致する
- lead time と PR の大きさは、その集まりの人が作った PR の集合から出す（人ごとの中央値を
  平均しない）
- 兼務の人はそれぞれの集まりに1人として入り、部署・チームが未記入の人は組織全体にだけ入る
- 材料になる人の値が1人でも空欄なら、その集まりのその指標は空欄になる
- 分析できた月は、シートを持つ人が0人でも組織全体の行を持つ（飛ばした月と区別する）。
  部署・チームの行は、その月に1人以上いる集まりだけ
- 続けて使った人の数は、暦で連続する3か月が表にそろう月だけ値を持つ。数えるのはその月の
  集まりの人で、前の月にシートを持たない人は数えない
- 比率は分子と分母を列に持ち、分母が0・空欄なら空欄
- GitHub 分析を有効にしていない組織でも書ける（該当の列が空欄）
- GitHub の値の列は、人 × 月の表と同じ状態の月だけ値を持つ。GitHub の対象の人が0人の
  集まりは、GitHub の値の列が空欄になる
- `adoption.enabled: false`で既存の成果物がバイト一致し、人 × 月の表の出力は変わらない
- repository 名・login を書かない

今回は行わない:

- レポート・前月比などの変化の計算（レポートで計算する）
- コミットの共著の印の指標（Step 74）

#### Step 73: コミットの共著の印の調査（調査）

依存:

- Step 58

対象:

- `docs/roadmap/implementation-status.md`（検証記録）

実装:

- GitHub の GraphQL で、コミットの共著者（作者と`Co-authored-by`の行から GitHub が組み立てる
  一覧）を読み、Claude Code が既定で付ける共著の印を持つコミットの割合を、月とチームの粒度で
  確かめる。コミットのメッセージ本文は読まない
- 見るのは、共著者に既定の印のアドレスがあるかどうかだけ。共著者の名前・メールアドレスを
  保存しない

受け入れ条件:

- 印の付いたコミットの割合と、月・チームによる偏りの見当が検証記録にある（一般化して書く）。
  印の無いコミットは、Claude Code を使っていないのか、印を付けない設定なのかを区別できない
  前提で読む
- 指標にするか（キャッシュに共著の有無を保存し、チーム × 月の表に足すか）の判断材料がそろう
- GitHub への書き込みをしない

今回は行わない:

- コードの変更

#### Step 74: コミットの共著の印の指標（見送り）

見送った。コミットの共著者に Claude Code の既定の印（`Co-Authored-By`の行のアドレス）がある
コミットの割合を、チーム × 月の表とレポートに足す案だった。

見送った理由:

- 仕事量の把握には要らない。コミット数とマージ行は、印の有無によらずコミットの作者へ
  帰属させている（§15.7）。Claude Code に書かせた変更も、作者の人の成果に入っている
- 印の割合は、使った量と、印を付けるかどうかを区別できない。印は Claude Code が作った
  コミットに付き、設定で外せる。人が自分で作ったコミットには付かない。割合が動いても、
  使い方が変わったのか、印の付き方が変わったのかが分からない
- 取得でコミットごとに印の有無を保存する変更（キャッシュの形式の変更）と、過去の月の
  取り直しが要る

再開するときの材料:

- 印の有無は、コミットの作者と共著者の一覧（GraphQL の`Commit.authors`）のメールアドレス
  から、コミットのメッセージを読まずに判定できる（Step 73）。検索の問い合わせに足すと、
  利用上限の消費が入れ子の接続の数に応じて増える
- 出すなら、割合の分子と分母を列に持ち、印のある人の数を並べる。集まりどうしの比較には
  使わず、同じ集まりの月ごとの変化として読む

作者の login が Claude の場合の帰属は Step 75 と §15.7 を参照。

#### Step 75: 作者が Claude のコミットを PR の作成者へ帰属させる

依存:

- Step 59

対象:

- `src/seat_analyzer/github_metrics.py`
- `tests/test_github_metrics.py`
- `docs/reference.md`・`CHANGELOG.md`

実装:

- §15.7 の作者の解決（作者が Claude のコミット）

受け入れ条件:

- 作者の login が`claude`（大文字小文字を区別しない）で、どの対象者の login にも当たらない
  コミットは、帰属する PR の作成者が対象者ならその人の件数・行数・大きな変更に入り、
  対象者でなければ`unresolved`に入る
- 作者の login が対象者に当たるコミット・login の無いコミット・そのほかの login のコミットの
  扱いは変わらない
- 数えたコミットは対象者か`unresolved`のどちらか1つに入り、合計が一致する
- メールアドレスを見ない
- PR の件数と lead time、github-summary の列の並びは変わらない
- 人 × 月の表・チーム × 月の表・レポートは同じ集計を使うので、同じ規則になる

今回は行わない:

- 共著者（`Co-authored-by`の行）の側の対象者への帰属
- 作者が Claude のコミットを見分ける login を設定で変える
- コミットの共著の印の指標（Step 74）

#### Step 81: どれかの製品を使った人の割合

目的:

- Chat や Cowork だけを使う人も含めて、チーム・部署と組織全体で利用がどこまで広がったかを、
  主製品の利用率と並べて読めるようにする

依存:

- Step 7・62・72・65・71（製品別の利用、2つの表とレポート、OpenTelemetry の列）

変更:

- 人 × 月の表に全製品のリクエスト数 `total_requests`、チーム × 月の表にその回数が0より
  大きい人の数 `any_product_users` を足す（§27.5）。どちらも既存の最終列の後ろに置く
- 集まりごとの「Claude Code が加えた行の中央値」は、主製品を使った人（`code_requests > 0`）
  だけで取る。利用人数と中央値の対象をそろえる（§27.5）
- レポートの数値の表と集まりの一覧に、`any_product_users` を `seat_holders` で割った
  「どれかの製品を使った人の割合」を足す。表だけを見ても対象を区別できるよう、主製品の
  指標名を「Claude Code を使った人の割合」と「3 か月続けて Claude Code を使った人の割合」
  にそろえる（§27.8）
- [README](../../README.md) の利用率と[使い方](../usage.md)の活用資料の説明に、両方の対象を示す。
  [リファレンス](../reference.md)に2つの表の列と空欄の条件、中央値の対象、レポートの
  指標名・並び・読み方を反映し、主製品の指定が効く範囲を明記する

受け入れ条件:

- Claude Code と Chat を併用、Chat だけ、Cowork だけ、利用なしの4人がシートを持つ例では、
  既定の分類で主製品は1人（25%）、どれかの製品は3人（75%）。Chat を補助製品から外して
  主製品に Claude Code と Chat を指定すると、前者は2人（50%）になり、後者の回数・人数・
  割合は変わらない
- 需要が0でも回数が正なら数え、需要が正でも回数が0なら数えない。複数スペースの回数は
  人ごとに足し、兼務・所属の未記入・シートを持つ人が0人の月は §27.5 のとおりに数える
- 製品名の欠けと回数の欠けで、片方の割合だけが出せる場合を両方向とも確かめる。
  あるスペースで回数が正でも別のスペースで不明なら、その人を含む集まりの新しい人数は空欄
- 4人とも全製品の回数が正で、主製品の回数が順に −1・0・2・3回、Claude Code が加えた行が
  順に900・800・10・30行なら、主製品を使った人は2人、加えた行の中央値は20行になる。
  主製品の回数が負の人だけの集まりも行を出し、主製品を使った人は0人、中央値は空欄にする
- 2つの CSV の列順と書式、数値の表の15指標と一覧の並びが §27.8 のとおりであることを
  テストで確認する。人の回数から集まりの人数を、人数から割合と変化を検算できる。
  途中の月・利用ゼロの指定・過去の月の欠けがあっても、値の有無、印と通知が §27.8 と一致する
- 数値の表と指標の読み方で、3つの利用率の名前が §27.8 の表と一致する。集まりの一覧には
  月ごとの2つだけを同じ名前で並べる
- GitHub・OpenTelemetry のどちらも無い組織でも両方の割合が出る。部署・チームの記入が
  無くても組織全体で読める。OpenTelemetry に記録があっても、主製品を使っていない人は
  「使い方が見える人」に入らない
- 2つの CSV の既存の列名と並びを保つ。既存の列で値が変わるのは、主製品の回数が負の人を
  含む集まりの `loc_median_of_users` に限る。主製品の2つの割合の値と、ほかの成果物は変わらない
- 出力条件と共有先は §6.2、HTML の表示と外部通信の制約は §27.8 のまま。同じ入力から
  同じ出力を得られる

今回は行わない:

- どれかの製品を3か月続けて使った人の集計、製品ごとの内訳、設定の追加
- 主製品の2つの割合の定義、レポートの題名、要約のタイルと図の見出し「Claude Code を使った人」の変更
- 要約・組織全体の推移の図・人ごとの一覧・散布図への指標の追加、OpenTelemetry の対象の変更
- シートの判定、担当者向けの dashboard、過去の月の分析方法の変更

#### Step 82: 横断分析の数値ファイル（組織の席と回数）

目的:

- 対象月を指定して、全組織の席数と1席あたりの利用の推移を1か所で確認できるようにする

依存:

- Step 7・47・62・81（製品の分類、複数スペースの合算と人ごとの全製品の回数）

変更:

- 先行の整理で月別の材料作りと GitHub の対応表・帰属判定を既存の分析と共有する
- `cross-org --month YYYY-MM` で §6.2 の数値ファイルだけを出す。組織別の `early` と
  `rollout` を検査し、比較期間、月別の席数・全製品の回数・1席あたりの回数、注意と
  数値の印を入れる（§28.1〜28.5・28.11）
- [リファレンス](../reference.md)に実行条件、設定と数値の読み方を加える

受け入れ条件:

- 整理の前後で §27 の3ファイルと github-summary がバイト一致する
- 期間は組織別で、逆順・1か月だけの指定・月の誤りを拒む。型と値の誤りを分ける
- 2スペースで計300回使った人と利用0回の人なら2席で1席あたり150回。0席とは区別する
- 月末に最も近い一覧を使い、過去月と翌月8日の一覧では集計月と採用日が `issues` に残る。
  対象月内と翌月7日の一覧ではこの注意を出さない
- 支出がまだない組織と途中の組織は外す。対象月の正式分析が止まる誤りは、過去の月の
  ファイルが原因でも停止する。過去の月だけの欠けと途中の月は、その月の値を空けて知らせる。
  対象月より後の支出は数えない
- 引数の誤りと対象組織なしの終了は §28.1 に従う。既存資料の有無と置き場で結果が変わらず、
  正式分析・速報では横断分析を実行しない

今回は行わない:

- 比べる人の選出、製品別の普及、HTML と文章の出力、入力の取得

#### Step 83: 比べる人と PR の増減・確かさ

目的:

- 同じ人たちの PR の変化と、どの条件で判定が変わるかを読めるようにする

依存:

- Step 36・58・72・82（PR の帰属、控え、集まりと横断分析の数値ファイル）

変更:

- §28.3〜28.6 の人数と比較できない理由、月別の PR、期間別の中央値と平均、
  増・小幅・減の人数、判定と確かさを数値ファイルに加える
- `roles`・`min_people`・`min_early_prs`・`change_rate`・`check_rates`・`min_pr_change` を
  検査し、設定と判定の説明を[リファレンス](../reference.md)に加える

受け入れ条件:

- 職種を差し替えられ、人数の下限2人や割合の逆転を拒む。異動したときや対応表の記入を直したときは
  対象月の記入が支出より古い月の PR にも効く。兼務、部署、組織全体、同名を区別する
- 早い時期の2か月目だけに1件なら対象、3か月目だけなら対象外。直近のひと月の退席と
  スペースの移動を区別する。早い時期と直近がひと月でも重なれば比べない
- 完了した0件、形式1、控え・一覧なし、未完了、破損を区別する。条件が同じ月は §27 と一致する
- 人ごとの月平均から中央値を取る。各3か月の合計で10 → 13件は増、13 → 10件は減、
  25 → 30件は増。期間の月数が違う場合も割り算の前に判定する
- 4人中2人の増は過半数に入らない。1人、ひと月、増減の目安で変わる条件と年月を示し、
  3つすべて試せて変わらないときだけ「確か」になる

今回は行わない:

- 行の増減、PR ごとの時間と大きさ、候補の自動選出、§27 の対象者の変更

#### Step 84: マージした行と PR ごとの時間・大きさ

目的:

- PR の増減を、マージした行、マージまでの時間、もとからのリポジトリでの伸びと照らせるようにする

依存:

- Step 37・59・75・83（マージまでの時間、コミットの帰属と比べる人の PR）

変更:

- §15.7・§28.5〜28.6 の行の値と判定、PR ごとの時間・大きさ、新旧の内訳、並びに使う
  条件と §28.11 の執筆用の値を加える。PR と行の増減には同じ判定を使う
- `min_line_change`・`quick_minutes`・`slow_min_prs`・`slow_ratio`・`slow_without_one_ratio` を
  検査し、設定と集計の説明を[リファレンス](../reference.md)に加える

受け入れ条件:

- 月をまたぐ重複、Bot、マージコミット、作者が Claude の場合、行の上限が §15.7 と一致する
- 直前の控えがなく値なし・100・300行なら月平均は200行。使える月が1つなら「確か」とせず、
  変わる条件の後に「ひと月では試せない」と出す。行の欠けで PR の判定が変わらない
- 月0行から100行は増。3人のうち PR と行がそれぞれ2人で増え、両方増えた人が1人なら1人と数える
- 0分と10分なら中央5分、P90 は9分、10分以内は100%。0件なら時間と割合は値なし。もとからの所の
  2時間と4時間、新しい所の12時間なら、もとからの所は中央3時間、全体は4時間
- 月10件から12件で新規分が月3件なら0.9倍と150%。他の集まりだけの実績を混ぜない
- 遅い側の判定は早い時期と直近の29件と30件、1人を外すと1.5倍を割る例を区別し、
  前の期間に PR がなくても判定できる

今回は行わない:

- 取得範囲と重複除外の変更、個別の PR やリポジトリの表示

#### Step 85: 使う量と営業日をそろえた月別の伸び

目的:

- 使う量と PR・行の変化を同じ人たちで比べ、いつから伸びが続いたかを読めるようにする

依存:

- Step 84（比べる人の PR と行）

変更:

- §28.4〜28.7・28.11 の使う量、3系列の基準・倍率・▼、補正前の月別値を加える。
  使う量の増加にも §28.6 の共通の判定を使う
- `holidays`・`min_request_change`・`step_ratio` を検査し、設定と営業日補正を
  [リファレンス](../reference.md)に加える

受け入れ条件:

- 記録開始と導入の遅い方で前の期間を切り、線・▼の起点にする。最初の値は前の先頭より
  起点が早いときだけ出す。一部重なる場合と前が空の場合を区別する
- 一覧にいない人の明細も足す。300回・行なし・600回なら月平均300回。支出の欠けは値なし。
  最大の人が変わる場合、合計0、行だけ欠ける場合に割合と回数あたりの行が §28.6 と一致する
- 月5,000回から6,000回なら増、3,000回から3,900回は小幅。PR の増減別の利用増加人数、
  直近3か月とも主製品を使った人数、補正前の月ごとの PR と行の合計・中央値を確認できる
- 休みの重複や実在しない日を拒む。土日、会社の休業日、年越し、未指定年を区別する。
  20営業日で20件と10営業日で10件の補正値は等しく、使う量の線は回数のまま
- 1.4・1.3・1.4倍なら最後の月に▼が付く。欠月、基準0、起点から3か月未満を区別する

今回は行わない:

- HTML の出力、休日の取得、効率や個人の順位付け

#### Step 86: チームごとの月の動き（横断分析の HTML）

目的:

- 3期間の数字、月の動きと判定の根拠を1チーム1行で読めるようにする

依存:

- Step 65・85（活用資料の表示と横断分析のチームの数値）

変更:

- §6.2 の HTML に題と前書き、注意、節へのリンク、主表と読み方を置く（§28.7・28.12）。
  [リファレンス](../reference.md)に図と数値の見方を加える
- 主表に載らない集まりは、§28.9 の表ができるまで、名前と比べられない理由だけを、
  組織と理由ごとにまとめて主表の下に並べる

受け入れ条件:

- 判定の3区分、並べ方の1行、同点、試せない条件、半数ちょうどの説明が決まりと一致する
- 全チームの早い時期と使う量の起点のうち最も早い月から目盛りがそろう。年越し、範囲外、
  欠月を含めて帯、上下の線、点、▼、7行の数値、人数の印を数値ファイルと照合できる
- 使う量の線と▼の補正の違い、離れた一覧の年月日、比較の偏りと少人数の注意が読める。
  四捨五入で2.5件は3件、0.4件は「1未満」、0.5時間は30分と出る
- 該当なし、長い名前、狭い幅、明暗の両方で読める。外部参照、折りたたみ、JavaScript、
  コメントがなく、記号はタグにならない。同じ入力でバイト列が一致する

今回は行わない:

- 文章の差し込みと札、ほかの節、組織別 HTML の変更

#### Step 87: 月ごとの文章の雛形と差し込み

目的:

- 数値を読んで聞く先や支える先を選び、翌月に聞き取りと確認結果を書けるようにする

依存:

- Step 86（チームごとの月の動き）

変更:

- §28.13・28.14 の雛形と差し込みを `points`・`visits`・`support`・`groups` の `read`・
  `watch` と主表の札から始める。「先月から変わったこと」は `heard` と `replies` を載せる。
  この段階では相手を主表から選ぶ
- [使い方](../usage.md)に §28.15 の手順と書き方、[リファレンス](../reference.md)に記入欄と
  終了条件を加える。対話用の月次手順では、組織間の比較を書ける場所を横断サマリ・
  完了報告・横断分析の文章ファイルとし、手引きへ案内する

受け入れ条件:

- 初回の雛形は1欄1行で主表の全行に参照がある。空ファイルやコメントも含めて既存の
  文章を変えず、過去のファイルを読まない。先月から写した問いと今月の結果は並んで読める
- 同名の別組織、同じ相手への複数の「来月確かめること」、訪問と支援の重なりで札が正しい。
  件数を制限せず、書きかけは未記入とし、文のない行の参照外れは知らせない
- 数値の印の違いは記入後だけ冒頭と通知に示す。文章は残り終了コード0。参照外れと
  `groups` の重複は該当分だけを外し、欄と相手を示して1。印が違っていても他の文は残る
- YAML の読み取り失敗、未知・重複キーや型違い、月違いでは全ての文を外し、数値を出して1。
  文章を直しても数値と印は変わらず、コメントを転記しない
- 手引きで初回、修正、再出力、翌月の転記と照合までたどれる。未記入の雛形と記入済みの
  ファイルで入力の直し方を区別できる

今回は行わない:

- 自動執筆、主張の自動判定、過去の文章の取り込み、先月との差の計算

#### Step 88: 組織の見渡し

目的:

- 組織での広がりと定着、使い込みの深さを開発職の PR の変化と並べて読めるようにする

依存:

- Step 82・83・87（組織の利用、比べる人の PR と文章の差し込み）

変更:

- §28.8 の表と月別の2製品の回数を加える。`organizations` に読みを置き、聞き取り、
  先月の問いへの答え、来月の問いで組織も選べるようにする
- `cowork_products`・`depth_breaks` を検査し、設定・期間・記入欄を
  [リファレンス](../reference.md)に加える

受け入れ条件:

- Cowork の新旧の名前をまとめ、主製品との重複を拒む。組織の月別の回数と利用人数に
  在席者だけが入る。第三の製品だけの利用は全製品には入り、2製品の帯では0回になる
- 併用も1人月。0、999、1,000、10,000、30,000回は別の段に入り、月1万回以上は2人月になる
- 導入月で短くなった `previous` と継続の `previous_calendar` が区別できる。継続の分母は
  各3か月に共通の在席者で、前の分母がなければ直近だけを読める
- 開発職の PR は兼務を重複させず、比較できなければ §28.4 の理由が出る。GitHub がなくても
  利用の値と読みを確認でき、既存の文章も残る

今回は行わない:

- 組織の行を訪問・支援先に選ぶこと、§27 の利用率の変更

#### Step 89: PR に出ない仕事と、まだ比べられない所

目的:

- PR で比べられない集まりも含め、利用の変化を手掛かりに聞く先や支援先を選べるようにする

依存:

- Step 83・87・88（集まり、カード、製品別の利用）

変更:

- §28.9 の表と §28.11 の月別値を加える。`groups` に `ask` を足し、この表の集まりも
  相手に選べるようにする。[リファレンス](../reference.md)に対象者・分母と文章の表示先を加える
- Step 86 で主表の下に置いた一覧は、この表に置き換える

受け入れ条件:

- 各集まりは主表かこの表の片方だけに出る。組織全体、職種・ID の未記入、人数不足、
  期間の重なり、控え不足を含め、行ごとに §28.4 の理由と該当する人数・月が読める
- 直近の在席が1・2・5人なら線は各月の人数で割り、3か月の受け入れた行と PR は各合計を
  15で割る。行は §27 の人 × 月と一致し、月別に両製品の利用人数を確認できる
- ID が1人だけならその人の分で「5人中1人分」と添え、0人なら値なしと理由が出る
- どちらの表からも訪問・支援先を選べる。この表の訪問先は対象月の人数、主表は比べる人数。
  訪問の2件目だけが主表なら「聞きに行く 2」の札はその行だけに付く
- 控えを補って主表に移ると `read` も移り、表示先を失った `ask` は注意に出る。他の文も残る

今回は行わない:

- この表への札の追加、小さな集まりの合算、PR の有無による仕事の価値の推定

#### Step 90: 先月から変わったこと（判定・伸び・組織の利用）

目的:

- チームの判定や組織の利用の変化を、先月の問いと聞き取りと一緒に読めるようにする

依存:

- Step 85・87〜89（月別の伸び、文章と組織・集まりの各表）

変更:

- 「先月から変わったこと」に §28.10 の3行を足し、換算需要を §28.3 の範囲で求める。
  `min_cowork_change` を検査し、設定、補正、比較の条件を[リファレンス](../reference.md)に加える

受け入れ条件:

- 今月の人で前月を判定し、入れ替わりには今月の確かさを添える。早い時期が前月の判定用の
  期間だけに重なる場合は、比較できない理由を示して今月の判定を残す
- 下がった後の再上昇や行だけの▼も「今月から1.3倍を超えたもの」に入り、1か月だけと分かる
- 6席のまま20営業日から16営業日に変わるとき、合計56,000 → 44,800回は載らず、
  56,000 → 53,760回は元の1席あたりの値に補正後の +20% が付く。換算需要も営業日を
  そろえて判定し、`change_rate` の変更が効く
- 換算需要には在席者以外の利用も含み、組織サービス分とスペース間の二重計上を除く。
  実課金の設定で変わらない。Cowork の人数は10 → 13人と0 → 3人が載り、10 → 12人と
  0 → 1人は載らない
- 前月0なら増減率を付けず、両月0なら掲載なし。欠けは区別し、記入済みの2欄を保つ

今回は行わない:

- 以前の集計結果の利用、来月の条件の自動判定、費用の6か月の表

#### Step 91: チームの見渡しと使い方の中身

目的:

- 利用量が近くても伸び方が違うチームを見つけ、記録のある範囲で指示や任せ方を比べられるようにする

依存:

- Step 61・71・90（OTel の網羅率と月別の値、横断分析の各表と文章）

変更:

- 主表の前に §28.7 の矢印と `overview`、後に §28.9 の組織別の4指標と `groups` の
  `usage` を置く。[リファレンス](../reference.md)に両方の読み方と記入欄を加える

受け入れ条件:

- 矢印は営業日補正をせず、前と直近の月平均の中央値で決まる。主製品の明細に行がない
  月の0回を含めた始点が出る。3・4人は白抜き、5人は塗りつぶしになる
- 短い矢印、同一点、同名、範囲外と片方の欠けを区別する。全角と半角の混じる名前でも、
  右、左、番号の順に §28.12 の規則で配置される
- OTel の組織が0・1・複数、主表以外の集まりでも掲載対象が一致する。対象行がなければ
  使い方の節とリンクを省く。図と説明は残り、行のない `usage` の文は注意に出る
- 人ごとの合計の比と月別の比の平均を区別する。届きの不足、未判定、指示0、月別と直近の
  有効人数が下限の前後の例で、指標ごとの人数、中央値、欠けが §28.9 と一致する

今回は行わない:

- 新しいイベントの取得、未導入の組織への OTel の追加、利用の順位付け

#### Step 92: 参考（使う量と行の伸び、費用と出力の量）

目的:

- 伸びのばらつきを散布図で確かめ、金額の動きを出力の量の変化と照らせるようにする

依存:

- Step 90・91（換算需要、比べる人の月別の値と各節の画面）

変更:

- §28.10 の散布図、順位相関、費用の表、任意の `scatter_note`・`cost_note`・`no_difference` を
  加える。[リファレンス](../reference.md)に参考の計算と記入欄、[README](../../README.md)に
  用途と共有範囲を示し、[使い方](../usage.md)の手引きを全節でそろえる

受け入れ条件:

- 前か直近に行の欠けがある組織を除き、点数の下限、比べる人数、同点、該当なしを区別する。
  前の利用が300回・明細行なし・600回で直近の月平均が600回なら横は2倍。前の平均0は除き、
  直近0は端に置く
- 使う量と行、使う量と PR の組で有効な人が違うとき、組ごとに順位を付け直す。
  9人では相関を出さず、10人では同順位と片軸が一定の例を区別する。点に識別子を付けない
- §28.4 の 2025-09 の例で金額は4〜9月、出力の量は5〜6月と7〜9月を比べる。5月が欠ければ
  6月だけを使い年月を示す。前の平均0か片方が空なら倍率は出ない
- 単価を変えると過去の金額も変わり、費用の注と読み方に説明が残る。出力量は変わらない。
  参考の任意欄が空なら欄も「未記入」も出ない
- §20.4・§23 を満たし、既存の正式分析・速報・横断サマリ・活用資料を変えない

今回は行わない:

- 利用と成果の因果関係の判定、単価の変更、費用が動いた理由の自動執筆

### Track 11: V2判定の既定化

Step 66〜70 で、全製品の需要を使う V2 の結論を正式分析の成果物へ反映し、v1.5.0 で
既定にした。現行の判定は §12・§26.9、速報の変更と V1 の提供終了は §22 を参照。

#### Step 66: シート判定から分類軸（Code）を外す

依存:

- Step 19

対象:

- `src/seat_analyzer/domain.py`（`SeatAction`・`ReasonCode`）
- `src/seat_analyzer/decision_v2.py`
- `src/seat_analyzer/default-config.yaml`・`src/seat_analyzer/config.py`（削除するキーの検証）
- `src/seat_analyzer/decision_evidence.py`・`src/seat_analyzer/report/evidence_csv.py`（列）
- `src/seat_analyzer/analyze/pipeline.py`（使われなくなるV2の材料の削除）
- `src/seat_analyzer/cli.py`（V2の内訳の表示ラベル表から`REVIEW_ASSIGNMENT`を外す）
- `tests/test_decision_v2.py`・`tests/test_decision_evidence.py`・`tests/test_hardening.py`・
  `tests/test_analyze.py`・`tests/test_cli.py`・`tests/golden/full-all/`（decision-evidenceの再生成）
- `docs/reference.md`（decision-evidenceの列）

`cli.py`・`config.py`の変更は語彙と設定キーの削除に伴う参照側の数行で、語彙と同じStepで行う
（Enumの参照が残るとモジュールの読み込みで失敗し、検証が残ると既定設定のロードで失敗する）。

実装:

- 昇格（§12.4）: 費用の軸が成立した候補をそのまま`UPGRADE_TO_PREMIUM`にする。分類軸と
  `REVIEW_ASSIGNMENT`を削除する
- 降格（§12.5）: Code需要のゲートとsupplementary高の分岐を削除する。窓の全月で実課金なし・
  全product需要が方針線未満なら`DOWNGRADE_TO_STANDARD`
- 語彙: `SeatAction.REVIEW_ASSIGNMENT`と、`ReasonCode`の`ONE_MONTH_STRONG_CODE_DEMAND`・
  `SUSTAINED_LOW_CODE_DEMAND`・`HIGH_SUPPLEMENTARY_USAGE`・`REVIEW_NON_CODE_USAGE`を削除する
  （§12.2）。`DATA_CONFIDENCE_LOW`は残す（分類できない観測がrecent窓に重なるときの保留理由。
  §10.4・§12.7）
- config: `decision_v2.upgrade.min_code_demand_usd`・`decision_v2.downgrade.max_code_demand_usd`を
  既定設定と検証から削除する（利用者の設定に書いてあれば未知キーとしてロード時エラー）
- decision-evidence: `code_demand_usd`・`supplementary_high`の列を外す（判定に使わない値を材料
  として出さない。Codeの内訳はusage-summaryにある）

受け入れ条件:

- 合成データで、Code需要$0・全product需要が方針線以上のStandard（κ=0・2完全月連続）が
  `UPGRADE_TO_PREMIUM`になる
- 合成データで、全product需要が窓の全月で方針線未満のPremiumは、Code需要の大小によらず
  `DOWNGRADE_TO_STANDARD`になる
- `review_assignment`がどの経路でも出ない（語彙にも無い）
- 分類できない観測（§10.4）がrecent窓に重なるとき、従来どおり`DATA_CONFIDENCE_LOW`で`OBSERVE`になる
- `policy_stability`は経済軸だけで決まり、Code需要の値を変えても変わらない
- 既定（`v1`）と`--preview`の成果物がバイト一致（golden）。`full-all`のdecision-evidenceだけが
  列と理由コードの変更で変わり、意図どおりか目視して再生成する

今回は行わない:

- V2の結論を主成果物へ出すこと（Step 67〜69）
- 速報

#### Step 67: V2の結論を写す処理（apply）と設定キー

依存:

- Step 66

対象:

- `src/seat_analyzer/config.py`・`src/seat_analyzer/default-config.yaml`（`decision.version`の追加と
  `decision_v2.enabled`の廃止）
- `src/seat_analyzer/decision_evidence.py`（`apply`: V2の結論をusers・summary・付与候補・人の層へ
  写す純粋な関数）
- `src/seat_analyzer/analyze/pipeline.py`（`analyze(..., decision_version=)`: 判定窓に基づく警告の
  抑止・summaryの`decision_version`・新しい判定ラベル「対象外（副スペース）」の定数）
- `src/seat_analyzer/analyze/workspaces.py`（`analyze_org` の引数の受け渡し）・
  `src/seat_analyzer/analyze/__init__.py`（公開名）・`src/seat_analyzer/decision_v2.py`（docstring）
- `src/seat_analyzer/cli.py`（decision-evidenceを併記するかの判断を`decision_v2.enabled`から
  `decision.version`へ移す。挙動は従来と同じ）
- `src/seat_analyzer/data_quality.py`（`doctor`の部分月・欠月の説明を`decision.version`で分ける）
- `tests/test_decision_evidence.py`・`tests/test_analyze.py`・`tests/test_config.py`・`tests/test_cli.py`・
  `tests/test_data_quality.py`・`tests/test_decision_v2.py`・`tests/test_hardening.py`
- `README.md`・`docs/usage.md`・`docs/reference.md`・`CHANGELOG.md`

実装:

- 設定キー`decision.version: v1 | v2`を追加する。このStepの既定は`v1`。`decision_v2.enabled`は
  未知キーとしてロード時エラーにし、メッセージで`decision.version`へ案内する。CLIは
  `--decision-version` > `decision.version` > 既定の順で版を決め、このStepでは`v2`のときに
  decision-evidenceを併記するだけ（従来の`enabled: true`と同じ挙動。主成果物をV2にする結線は
  Step 69）
- `apply(org_result, rows, cfg) -> OrgAnalysisResult`: V2の判定行（`evaluate_org`の出力）を
  アカウントの行へ写し、summary・付与候補・人の層を組み直して返す。CLIからはまだ呼ばない。
  `analyze_org(..., decision_version="v2")`で分析した結果だけを受け付ける
  - `status`: 昇格・降格 → 変更推奨、`OBSERVE` → 要観察、`NO_DECISION`のうち`PARTIAL_MONTH`・
    `INSUFFICIENT_HISTORY` → 要観察（データ蓄積待ち）、`IDENTITY_CONFLICT` → 要観察、
    `CURRENT_SEAT_UNKNOWN` → シート不明、`EXCLUDED` → 対象外（シート未割当／固定シート）。
    credit側だけに作業がある人（`ENABLE_WITH_CAP`・`REVIEW`）のシートの判定は現状維持
  - `recommended_seat`: 昇格→`premium`、降格→`standard`、それ以外は現シート
  - `monthly_saving_usd`: シート差額ベース。降格は+差額、昇格は実課金−差額（実課金ゼロなら
    −差額。κの記入によらずこの式）、現状維持は0、判定しない行は空。変更先の従量課金は
    見積もらない（§12.3）
  - `confidence`: `policy_stability`の3/2/1を高/中/低、Noneは`—`
  - `reason`: 理由コードの日本語ラベルを`; `で連結した新しい列。ラベルの表はapplyが唯一の源で、
    decision-evidenceの`reason_codes`と順も対応する
  - V1だけの列（`cost_if_standard_usd`・`cost_if_premium_usd`・`rec_low`・`rec_high`・
    `cap_suspected`）はusersから落とす
  - summary: `n_change_recommended`・`n_watching`・`est_monthly_saving_usd`を再計算し、
    `decision_version`を持たせる。`n_cap_suspected`は持たない
  - 付与候補: `credit_action`が`ENABLE_WITH_CAP`の人（需要・推奨初期上限）。`REVIEW`の人は
    別の一覧（設定確認。`credit_reviews`）へ載せる。allowanceの超過見込みは使わない
  - 人の層（§26.5）はapplyの後に組み直す（人の`status`はアカウントの新しい`status`から決まる）
- 複数workspace（§26.9）: 主のアカウントは`evaluate_org`（合算）の行を写す。副のStandard /
  Premiumのアカウントは V2の判定を持たないので、`fixed_seat`があれば従来どおり「対象外（固定
  シート）」、無ければ新しいラベル「対象外（副スペース）」にする（種別の判定を行わず、続けるか
  戻すかは§26.5の継続判定が担う）。副の`unknown`（membersに居ないのにspendに現れた）は
  「シート不明」、`unassigned`は「対象外（シート未割当）」のまま。副の行はdecision-evidenceに
  足さない
- `analyze(..., decision_version=)`（既定`v1`）: `v2`では判定窓に基づく3つの警告（主の欠月・
  副の欠け・判定窓のあいだの加入とシート変更）を出さず、部分月の警告は観測の事実だけにする
  （「変更推奨を出していません」はV1の規則の説明なので、V2の結論と並べない）。summaryには
  `decision_version`と、昇格・降格の`min_complete_months`（表示の注記が設定値を使うため）を
  持たせる
- `doctor`（`data_quality.inspect_input`）の部分月・欠月の説明は設定の`decision.version`で分ける
  （`doctor`には`--decision-version`が無い）。`v2`では「対象月が部分月なら判定を保留し、過去の
  部分月は完全月に数えない」「欠月より前の月は履歴に入らない」とし、V1の判定窓の説明は`v1`の
  ときだけ出す。検出する月は版によらず同じで、説明の文だけを分ける

受け入れ条件:

- 既定（`v1`）と`--decision-version v2`の成果物がどちらもバイト一致（golden。applyはまだ結線
  しないので`full-all`も変わらない）
- applyの単体テストで、V2の判定行ごとに`status`・`recommended_seat`・`monthly_saving_usd`・
  `confidence`・`reason`が上の対応表どおりになる（昇格→変更推奨+`premium`、`OBSERVE`→要観察、
  `PARTIAL_MONTH`→要観察（データ蓄積待ち）、κ=0で実課金$150の昇格→+$50 など）
- applyの出力のsummary（変更推奨の人数・削減見込み・要観察）がusersの行から数えた値と一致し、
  `n_cap_suspected`を持たない
- 付与候補に`ENABLE_WITH_CAP`の人だけが載り、推奨初期上限が`suggested_credit_cap_usd`と同じ
- 複数workspaceの合成データで、人の層の`status`が主の行のV2の結論から決まり、`fixed_seat`の副の
  Standard / Premiumは対象外（固定シート）、`fixed_seat`の無い副のStandard / Premiumは対象外
  （副スペース）になる。副にだけ現れる`unknown`はシート不明、副の`unassigned`は対象外（シート
  未割当）のまま
- `decision_version="v2"`の`analyze`が判定窓に基づく警告を出さず、`v1`の警告は従来どおり
- `decision.version: v2`の設定で`doctor`の部分月・欠月の説明がV2の文になり、`v1`では従来の文のまま
- `decision_v2.enabled`を書いた設定はロード時エラー（移行の案内つき）。`decision.version: v2`は
  従来の`enabled: true`と同じ成果物を書く

今回は行わない:

- 表示の版対応（Step 68）
- CLIの結線（Step 69）

#### Step 68: 表示をV2に合わせる

依存:

- Step 67

対象:

- `src/seat_analyzer/report/text.py`・`markdown.py`・`details.py`・`html.py`・`spaces.py`
- `src/seat_analyzer/templates/dashboard.html.j2`・`partials/grant.html.j2`・`partials/snapshot.html.j2`
- `src/seat_analyzer/report/format.py`（版の判定と apply 済みの検査）・
  `src/seat_analyzer/report/__init__.py`（書き込み前の検査）
- `src/seat_analyzer/analyze/pipeline.py`（V2 の summary の方針線・月中の警告への版の受け渡し）・
  `src/seat_analyzer/analyze/midmonth.py`（月中のシート変更の警告の版分け）
- `src/seat_analyzer/decision_v2.py`（確度の幅の定数の公開名）・
  `src/seat_analyzer/decision_evidence.py`（連続月の関数の公開名）
- `tests/test_report_v2.py`・`tests/test_partials.py`
- `src/seat_analyzer/prompts/aspects-full.md`
- 表示のテスト（applyの出力を`report.write_all`に通して確かめる。CLIの結線はまだ無い）

実装:

- summaryの`decision_version`で分岐する。`v2`のとき、ユーザ表（report・details・dashboardの
  推奨一覧とユーザ別）にStandard時・Premium時・⚠上限フラグ・感度分析を出さず、確度の次に理由の
  列を足す（dashboard は判定のセルの次）
- 凡例・注意事項・「前提と注意」を版ごとの文にする（確度＝方針線を±$100ずらしても結論が同じか、
  判定の条件）。固定文言は`text.py`の`_TEXT`に版ごとのキーで持つ
- 削減見込み（`monthly_saving_usd`・サマリのKPI・人別の表・組織横断サマリ）は列名を変えず、`v2`の
  凡例と注記に「シート差額ベースの比較額で、変更後の従量課金を含まない。負は費用増」と書く
- サマリの「上限到達疑い（Standard）」行は`v2`で出さない。「判定に使用した月」は履歴の月と
  「判定に要る完全月数の下限: 昇格 N・降格 M」の注記にする（N・Mはsummaryに載せた設定値。
  既定は1と2）。履歴は組織に共通のもので、加入より前の月などは人ごとに除く
- 付与候補の節を、上限つき付与の一覧（需要・推奨初期上限）と設定確認の一覧の2段にする。
  dashboard のカードは V2 では固定シートでない主 workspace にだけ出す
- apply を通していない V2 の結果は、`write_all`・`write_org_summary` がディレクトリ作成と
  ファイル書き込みの前に止める
- 月中のシート変更の警告は V2 では検出した事実だけを伝える
- 月中の利用推移（§8）の停止疑いは観測なので残し、`v2`では「実効込み量の実測候補」の語を出さない
  （上限で止まった可能性に本人確認が要る旨は従来どおり）
- 複数workspaceの人別の表（`spaces.py`）の凡例を版ごとにする（「アカウントのV1判定」「上限到達
  疑い」の文言）
- 考察の観点（`aspects-full.md`）は版を受け取らないので、両方の版に通る書き方にする: 上限到達疑いの
  観点に「資料にあれば」を付け、追加クレジットの付与候補・設定確認の観点と、理由の列を根拠に
  変更推奨の妥当性を評価する観点を「資料にあれば」で足す
- HTML出力にコメントを残さない・外部通信なし・メールはローカル部のみ・JS無効でも読める、は従来
  どおり

受け入れ条件:

- applyの出力を`write_all`に通したreport・details・dashboardに、込み利用量の推定値（allowanceの
  3シナリオ）に基づく表示（Standard時・Premium時・⚠上限?・3シナリオの確度・超過見込み・
  感度分析）が現れない
- 理由の列の文言が、decision-evidenceの`reason_codes`の順と1対1で対応する
- 複数workspaceの合成データで、人別の表の凡例が`v2`の文になり、「対象外（副スペース）」の行が
  表示順・バッジを持つ
- 既定（`v1`）の成果物がバイト一致（golden不変）

今回は行わない:

- 速報の表示
- CLIの結線（Step 69）

#### Step 69: CLIの結線

依存:

- Step 68

対象:

- `src/seat_analyzer/cli.py`（実行順・残存evidenceの通知・結果の表示）
- `src/seat_analyzer/analyze/workspaces.py`（`summarize_org`が`decision_version`を運び、
  `n_cap_suspected`の合計は`v1`のときだけ持つ）
- `tests/test_cli.py`・`tests/test_spaces.py`・`tests/test_golden.py`・`tests/golden/`
  （`full-all-v1`と`full-v2`の新設・`full-all`の再生成）
- `docs/reference.md`・`docs/usage.md`（`--decision-version v2`の意味の更新）
- `src/seat_analyzer/default-config.yaml`（版の説明）・`README.md`・`CHANGELOG.md`
- `docs/roadmap/implementation-design.md`・`docs/roadmap/implementation-status.md`

実装:

- 先に`full-all-v1`（`full-all`と同じ月・組織で`--decision-version v1`を明示。decision-evidenceを
  含まない）をgoldenに加える。この時点の`v1`の主成果物はTrack 11の前と同じなので、複数workspaceの
  V1の基準はここで固定する（Step 70で作ると、`full-all`の主成果物がすでにV2になっていて基準が
  残らない）
- `analyze_org`に判定の版を渡す。`v2`のとき、analyze → SeatChanges → `evaluate_org` → `apply` →
  主成果物（report・details・dashboard・recommendations・usage-summary）→ decision-evidence の
  順で実行する。`v1`は従来どおり
  （applyを通らず、decision-evidenceを書かない）。既定は`v1`のまま
- `_stale_evidence_notices`（`v1`の実行で前回のdecision-evidenceが残っているとき）の文言を、
  「主成果物とdecision-evidenceの版が違う。`--decision-version v2`で再実行すると主成果物もV2に
  なる。比較用は別の`--output-dir`へ」に変える
- `summarize_org`は`decision_version`を返し、`v2`ではworkspaceの行・合計ともに
  `n_cap_suspected`を持たない（分析を飛ばしたworkspaceの行も同じ）
- 実行時の「上限到達疑い」は`v2`では単一・複数workspaceともに出さず、V2の内訳
  （既存の`_print_decision_evidence`）を出す

受け入れ条件:

- 既定（`v1`）の成果物がバイト一致（`full`・`full-snapshots`・`preview*`）
- `--decision-version v2`で、recommendationsの`status`・`recommended_seat`・`monthly_saving_usd`・
  `confidence`・`reason`がdecision-evidenceの同じ行と整合する
- `v2`のreportのサマリ（変更推奨の人数・削減見込み・要観察）がrecommendationsの行から数えた
  値と一致し、組織横断サマリの件数とも一致する
- `full-all-v1`の主成果物が、結線前の`full-all`の主成果物（decision-evidenceを除く）とバイト一致する
- `--decision-version v2`のgolden（`full-v2`。org-a / org-bの2026-06）を新設し、`full-all`（複数
  workspaceを含む`v2`）を再生成して固定する
- 同じ出力先で`v2`の後に`v1`を実行すると、残存evidenceの新しい通知が出て、主成果物は`v1`になる

今回は行わない:

- 既定の切り替え（Step 70）

#### Step 70: 既定をV2へ切り替える

依存:

- Step 69

対象:

- `src/seat_analyzer/default-config.yaml`（`decision.version: v2`）
- `src/seat_analyzer/cli.py`（ヘルプ）
- `src/seat_analyzer/report/__init__.py`・`src/seat_analyzer/report/naming.py`（コメント）
- `src/seat_analyzer/templates/workspace-config.yaml`・`src/seat_analyzer/prompts/aspects-full.md`
- `.claude/commands/seat-analysis.md`・`docs/setup.md`
- `tests/test_golden.py`・`tests/golden/`（既定のV2と従来のV1の成果物）
- `tests/test_cli.py`・`tests/test_data_quality.py`・`tests/test_hardening.py`・
  `tests/test_output_filenames.py`・`tests/test_report_split.py`
- `README.md`・`docs/usage.md`・`docs/reference.md`・`CHANGELOG.md`
- `docs/roadmap/implementation-design.md`（§22の状態）・`docs/roadmap/implementation-status.md`

実装:

- 既定を`v2`にする。`--decision-version v1`と`decision.version: v1`で従来の判定に戻せる
- V1の不変を固定するgoldenを3つ持つ（`--decision-version v1`を明示。単一workspace・月中差分・
  複数workspaceの3つの形）。`full-v1`・`full-snapshots-v1`は切り替え前の`full`・`full-snapshots`を
  名前を変えて残したもので、既定の切り替え前に再生成せず一致を確かめる
- `full-v2`を`full`へ名前替えし、`full-all`から版の指定を外して、既定の実行と再生成せず一致する
  ことを確かめる。新しく生成するのはV2の`full-snapshots`だけで、観測の数値がV1と同じことを
  確かめる。速報3ケースと`full-all-v1`も再生成しない
- docs: 判定ロジック概要をV2を主にして書き直し、V1は「`--decision-version v1`」の節に移す。
  recommendations・decision-evidenceの列、成果物の一覧、usageの手順。reference.mdに移行の節を
  書き、CHANGELOGはその節を指す1行にする（削除した設定キー3つ・`decision.version`の選び方・
  decision-evidenceから外した2列・既存の月を再生成すると考察は引き継がれるので判定が変わった月は
  `analyze --with-discussion --force-discussion`か`discuss --force`か手で書き直すこと）
- 版はMINOR（判定と成果物が変わる）

受け入れ条件:

- 引数を省略した`analyze`がV2の判定で成果物を書き、decision-evidenceを併記する
- `--decision-version v1`の成果物が切り替え前とバイト一致（`full-v1`・`full-snapshots-v1`・
  `full-all-v1`）
- `--preview`の成果物が不変
- 設定例・手順に`decision_v2.enabled`・`min_code_demand_usd`・`max_code_demand_usd`が残らず、
  移行の節にその3つが削除したキーとして書いてある

速報の変更と V1 の提供終了は §22 を参照。

## 19. Milestone

### Milestone A: Core data

入力検査、利用の可視化と資料の分割、dashboard を利用できる（Track 1・2）。
現行の製品分類と警告は §9.1・§9.4。

### Milestone B: Independent audit

加入・変更の検出（Step 9）と判定根拠（Step 19）がそろい、Track 11 で正式分析の既定に
反映した。専用履歴や変更後評価は §18 の見送り項目を参照。

### Milestone C: Collection automation

公式 CSV の取得と期限確認は §14・Step 50〜55、macOS の定期実行は §14.5。
領収書は取得の土台と拡張機能・`collect --source receipt` がそろった Step 79 から
指定時に取得できる（§14.6）。

### Milestone D: GitHub reference

GitHub の月別 PR 参考値は Step 38、コミットの保存・作者別集計と帰属の補正は
Step 58・59・75。組織別 CSV と開発責任者向けの時系列資料の条件は §6.2。

### Milestone E: Billing and UI

購入席の比較と画面への統合は §18 の Step 40〜42 を参照。現行の dashboard は Step 8D・8E で提供。

### Milestone F: Multi-workspace

正式分析・速報・入力検査は v1.3.0 から利用できる。切り替えの観測（Step 49）には
主副で観測日がそろう入力が要る（§26.7）。

### Milestone G: Maturity

人別とチーム別の表および HTML を利用できる（§27.8）。管轄外の検知と
OpenTelemetry の取得・網羅率・使い方は追加分（§27.3〜27.7）。
Step 81 では、どれかの製品を使った人の割合を HTML に、その根拠となる回数と人数を
それぞれ人別とチーム別の表に加える。主製品の利用率は見出しで区別し、Claude Code が
加えた行の中央値は主製品を使った人だけで取る。

組織をまたぐ分析は独立したコマンドで提供する。数値だけでも読め、執筆者が写した先月の
問いと今月の結果を同じ画面で読めることを目標とする（§28）。

### Milestone H: V2 default

正式分析は v1.5.0 で V2 が既定になった。新しい速報の利用開始と V1 の提供終了は同じ版（§22）。
着手時期は[実装ステータス](./implementation-status.md)冒頭を参照。



## 20. テスト戦略

### 20.1 全Step共通

```sh
uv run ruff check .
uv run pytest
```

- 既存テストをすべて通す
- 実データをfixtureへ含めない
- 外部ネットワークなしでunit testを実行する
- `gh`とbrowserはfixture/mockで検証する
- live smoke testは手動・明示実行だけ

### 20.2 必須不変条件

- V1 の明示指定が使える版では、V1 の判定と成果物の互換性を確認する。
- 部分月からシート変更を推奨しない。必要な完全月数（昇格は既定1、降格は既定2）と、
  追加クレジットが無効な Standard の連続月条件を分ける（§12）。
- シート判定の需要に全製品を含める。加入・変更のイベントを重複させない。
- GitHub・OpenTelemetry・ブラウザーを使わずに分析できる。
- GitHub の本文・コードを保存しない。作者への帰属と例外は §15.7 に従う。
- 管理画面の操作は §14.2・§14.6 の範囲とする。シート・クレジット・プラン・支払いの設定は変更しない。
- 欠測はゼロと区別する。実課金の集計は、列が無い場合と欠けた値を 0 として扱う（§7.1）。
- テレメトリが届いていない利用者は網羅率で区別する（§27.4）。
- 横断分析では人の照合を組織内に閉じる。§28.4 の比べる人を使う比較では、期間を変えても
  対象者を変えない。文章の有無で数値は変わらず、再出力で文章は変わらない。

### 20.3 Security

- CSV Formula Injection
- org path traversal
- Cookie・token非表示
- GitHub cache禁止フィールド
- OpenTelemetry cache禁止フィールド（プロンプト・ツール引数・本文・パス・URL）
- BigQueryの読み取り量の上限（dry-runの見積もりが上限を超えたら実行しない）
- download元ファイルを変更・削除しない

### 20.4 組織をまたぐ分析

- 合成の明細、一覧、対応表、2種類の控えから、人数、分母、月別値、判定と並びを照合する。
  途中加入、異動、兼務、同名、複数スペース、月末から離れた一覧、一覧にない人の利用、
  支出より古い PR、年越し、導入前の利用、期間の重なり、入力の欠けを含める
- 境目ちょうどの増減、試せない条件、営業日補正の前後、中央値・百分位・順位相関を、
  偶数件・同順位・分母0も含め、別に求めた値と比べる。画面の数・印・座標は数値ファイル
  と照合し、執筆用の内訳は画面に足さない
- 対象月だけの文章で、未記入、表の移動、印の違い、一部の除外、全体の誤りの表示と終了を
  §28.14 と照合する。数値・画面・初回の雛形と従来の出力を期待するバイト列と比べ、
  順序に意味のない入力の並べ替えで差が出ないことも確かめる
- タグ、引用符、改行、URL を含む名前と文章を文字として表示する。3ファイルには §28.1 の
  禁止項目を出さず、既存のコマンドの読み取りの通知とエラーは変えない。未設定の入力を開かず、
  取得・外部通信・自動執筆が起きないことを確かめる

## 21. Config

差分設定の例。実際に取得する際は接続先と組織 UUID を置き換える。

```yaml
organizations:
  example:
    github_org: example-org
    cross_org:
      early: ["2024-10", "2024-12"]
      rollout: "2025-05"
    # Claude CodeのOpenTelemetryのイベントをBigQueryに集めている組織だけ書く（組織ごとのopt-in。§27.2）
    otel:
      bigquery:
        project: example-project
        dataset: claude_code_otel
        logs_table: logs          # イベントの表（§27.1の形）
      # 絞り込みに使うclaude.aiの組織UUID。省略時はclaude_export.org_id（複数スペースは各workspace）
      organization_ids: []
    # 複数のTeamスペースを運用する組織だけ書く（§26.3）
    workspaces:
      main:
        primary: true
        label: 主スペース
        # claude.aiからのCSV取得（§14）。複数スペースの組織はworkspaceごとに書く
        claude_export:
          profile: corp
          org_id: 00000000-0000-4000-8000-000000000002
      second:
        label: 副スペース
        fixed_seat: premium
        credit_limit_default_usd: 0
        evaluation_months: 2
        claude_export:
          profile: corp
          org_id: 00000000-0000-4000-8000-000000000003
    secondary_breakeven_usd: 125.0
  example-single:
    # 単一スペースの組織は組織の直下に書く
    claude_export:
      profile: corp
      org_id: 00000000-0000-4000-8000-000000000001
      kinds: [members, spend, code]

product_policy:
  primary: ["Claude Code"]
  supplementary:              # 既定の一覧と、名前の決まりは§9.1
    - "Chat"
    - "Cowork"
    - "Claude Design"
    - "Research"
    - "Code Review"
    - "Claude Tag"
    - "Claude in Chrome"
    - "Office Agents"
    - "Other"
    - "Claude in Slack"
    - "Claude in Slack (legacy)"
  prohibited: []

decision:
  version: v2                 # 主判定の版（v1 | v2）。CLIの--decision-versionが優先する（§16.2）。
                              # hysteresis_months・buffer_ratio・censoring_marginは既存のキーで、
                              # V1の判定と速報の注記が使う

decision_v2:
  premium_justification_usd: 450.0
  upgrade:
    min_complete_months: 1     # 昇格に必要な完全月数
  downgrade:
    min_complete_months: 2     # 降格に必要な完全月数
  recent_seat_change_days: 28
  observed_billing_margin_usd: 20.0

github:
  large_commit_lines: 5000                  # これを超える追加行のコミットは上限つき合計から外す（§15.7）
  commit_lookback_months: 3                 # 月をまたぐ重複を除くために読む、前の月のキャッシュの数（§15.7）

claude_export:
  chrome_path: ""                           # 空文字 = OSごとの既定の場所を自動検出
  profiles_dir: ~/.seat-analyzer/profiles   # 専用プロファイルの置き場
  staging_dir: ~/.seat-analyzer/exports     # ブラウザがダウンロードする一時置き場
  timeout_minutes: 15                       # manifestを待つ上限
  login_warning_days: 3                     # --check-loginで「期限間近」にする残り日数

otel:
  maximum_bytes_billed: 2000000000          # 1回の問い合わせで読む量の上限（byte）。見積もりが超えたら実行しない
  coverage_products: ["Claude Code", "Cowork"]  # 網羅率の分母にするspendのproduct（OTelのイベントとして届くproduct。§27.4）
  coverage_warning_ratio: 0.7               # OTelの出力トークン ÷ spendの対象productの出力トークンがこれを下回る人×月を警告（§27.4）
  coverage_min_output_tokens: 100000        # spendの対象productの出力トークンがこれに満たない人×月は網羅率を判定しない

adoption:
  enabled: false                            # 人×月・チーム×月の表とレポート（§27.8）。既定は不活性
  outside_org_min_lines: 1000               # 管轄外の検知の行数の下限（§27.7）。1以上の整数

cross_org:                                  # 横断分析だけで使う。既定値と制約は §28.2
  roles: ["エンジニア", "QA"]
  cowork_products: ["Cowork"]
  holidays: ["2024-10-14", "2025-05-05"]    # 書式の例。期間全体の祝日・振替休日・会社の休業日を並べる
```

差分設定では、変更しないキーを省略できる。`decision.version`の既定は`v2`（Track 11以降。
`decision_v2.enabled`はTrack 11で廃止し、書いてあればロード時エラー）。
GitHub・OpenTelemetry の取得先は組織ごとに設定し、活用資料は別に有効化する。

`claude_export.profiles_dir`・`staging_dir`の相対パスは、`paths`と同じくそれを書いた設定
ファイルの置き場所が基準になる（`~`は展開し、絶対パスはそのまま使う）。パッケージの既定
（`~/.seat-analyzer/...`）は使う時点で`~`を展開する。`chrome_path`は実行ファイルの場所なので
設定ファイルの置き場所で解決せず、絶対パスか空文字（自動検出）に限る（相対パスはロード時に
エラー）。

## 22. Migration

### 22.1 V1/V2並行

Step 19 で V2 の判定根拠を併記し、Step 66〜70 で全製品の判定に移行して V2 を既定にした。

正式分析は v1.5.0 から V2 が既定。現在は `--decision-version v1` または
`decision.version: v1` で V1 も指定できる。速報の一次判断は席に含まれる利用量を推定する方式。

速報では月末需要の見込みを V2 と共通の方針線で示す予定。速報は月途中の見通しに限り、
シート変更の判断は正式分析で行う。同じリリースで V1 と、V1 に固有の込み枠推定・
上限到達疑い・出力を廃止する。実課金や追加クレジット上限の観測、V2 の上限つき付与候補と
設定確認は残る。着手時期は[実装ステータス](./implementation-status.md)の冒頭を参照。

### 22.2 Rollback

現行版で V1 を指定すると、込み枠を推定する旧方式で正式分析を行う。
`decision-evidence` の出力は V2 の正式分析に限る。

### 22.3 Read-only

通常の `analyze` は入力を変更しない。入力ディレクトリや設定の初期作成は
`init`・`init-org`、取得・配置は明示的な `collect` で行う。

## 23. リリース条件

### Core review

- 完全月数、加入・変更直後の保留、全製品の需要、実課金と上限の状態を §12 の規則で評価できる。
- 判定と担当者向け各資料の結論が一致する。速報の一次判断は見通しとして正式分析の結論と区別する。

### Browser-assisted collection release

- 当初は公式 CSV の連続取得を確認した。現行の変更では、許された操作、期限切れ時の扱いと
  手動への切り替えを確認する（§14.2〜14.4）。
- 定期実行は取得可能な時期と対象（§14.5）、領収書は指定時の PDF の取得と配置（§14.6）を確認する。
- 取り違え対策では保存先と取得対象、応答待ち対策では上限、記録、後続の処理を確認する。

### GitHub integration release

- 参照可能な範囲と対象外の種類を示し、上限による停止と未完了区間を区別する（§15.2〜15.4）。
- 読み取り専用とし、本文やコードを保存しない。完了した区間から再開でき、月をまたぐ
  コミットの重複を除く（§15.7）。

### Multi-workspace release（v1.3.0）

- v1.3.0 では複数スペースの正式分析・速報・入力検査を提供した（Step 43〜48）。
- 同じ版・判定条件で単一スペースの出力と比較し、主への合算、副の固定席、欠けの扱いを
  確認する（§26）。
- 切り替えの観測は、主副で比較できる観測日と対象者がそろう条件を別に確認する（Step 49）。

### Maturity release

- 習熟の段階と共著の印は活用資料の提供範囲から外す（Step 63・74）。
- 任意設定を使わない場合も通常の出力を確認する。活用資料を有効にした場合は、GitHub・
  OpenTelemetry の設定の有無によらず、組織全体・部署・チームごとに主製品とどれかの製品の
  利用率、Claude Code が加えた行の中央値を2つの表から検算できることを確認する（Step 81）。
- OpenTelemetry cacheと§27の成果物に禁止フィールド（§7.7・§27.9）が無い
- 網羅率の状態が`low`・`missing`・`unknown`の人×月はOpenTelemetryの件数の列が空欄になる
  （網羅率の状態の列は残る）
- §27の成果物にリポジトリ名・owner名・他組織の情報が無い
- `bq`の実行がdry-runの見積もりと上限の確認を経ないと起きない

### 組織をまたぐ活用の分析

- 数値だけでも読め、対象月の文章だけで聞き取りと先月の問いへの答えを載せられる。
  過去の集計や文章に依存せず、入力と設定から数値を作り直せる（§28）
- GitHub・OpenTelemetry の有無が異なる組織を一緒に扱える。両方の表から聞く先と
  支える先を選べ、比べられない理由と未記入を区別できる
- 記入後の印の違いは文章とともに示す。参照外れは該当分だけを外し、YAML として読めない、
  形が違う、月が違う場合だけ文章をすべて外す（§28.14）
- 明暗の配色・年越し・長い名前と期間・図の範囲外を含めて全節を読める。同梱の既定設定・
  テンプレート・CSS を wheel から利用できる
- §20.4 を満たし、正式分析・速報・横断サマリ・§27 のバイト列と共有範囲を保つ

## 24. 実装依頼テンプレート

各実装は次の形式で依頼する。

```text
docs/roadmap/implementation-design.md の「Step N: <名称>」だけを実装してください。

対象:
- 設計書記載のファイル

受け入れ条件:
- 設計書記載の条件

制約:
- 次のStepを先行実装しない
- production codeは原則1〜3ファイル
- 提供中の版の判定・成果物の互換性を確認する（§20.2）
- 実データを参照しない
- コミットしない

検証:
- uv run ruff check .
- uv run pytest
- 対象テスト
```

設計書だけでは判断できない場合は、実装者が独自にスコープを広げず、次を報告する。

- 不明点
- 影響するStep
- 選択肢
- 推奨する最小変更

## 25. 将来拡張

### OpenTelemetry

イベントの形式の確認、取得、網羅率と表への追加は Track 10 で提供した（§27）。
端末の設定の配布、収集の受け口、セキュリティの合意は、利用側の組織の前提。
残る拡張は §27.10。

### Jira・CI/CD

Jira・CI/CD・DORA・障害情報の連携は見送り。チケットから提供までの時間、品質、
デプロイ頻度や復旧の推移には、別の権限・識別子・イベント定義が要る。現行の PR と利用の値からは
推定できない。具体的な改善対象と利用基盤が決まった場合に検討する。

### Enterprise

Team を対象とし、提供プランの異なる Enterprise の Analytics API は範囲外。
Team では Admin API キーを前提にできない。

### 取得の定期実行

公式 CSV の毎日の定期取得は見送り。ログインや取得失敗への対応頻度が増える一方、
月次のシート判断で日々の値を使う用途は定義していない。

## 26. 複数workspace

同一の組織が複数のTeamスペース（claude.ai上では別のorganization）を運用する場合の仕様。
機能別の記録は Track 9（§18）を参照。

### 26.1 背景と前提

- 用途: 同じ人が各スペースに1アカウントずつ持ち、片方の利用上限（5時間・1週）に当たったら
  もう片方を使う構成で、副スペースのシートの需要と追加費用を比較し、払い出し・継続の判断を
  支援する。
- 公式の前提: 1つのClaudeアカウント（同じメール）は複数のTeam組織に所属でき、利用上限は
  メンバー単位でorganizationごとに持つ。利用量はStandardがProの1.25倍、Premiumが6.25倍で、
  容量あたりの単価は両シートで同じ。したがってこの運用の経済的な意味は「容量を$125刻みで
  買い足す手段を得ること」で、追加クレジットと比べると上限κで打ち切られず、消費した分の
  課金でもない固定費になる
- 用語: 組織（org）は`input/<組織名>/`＝レポート1セットの単位。workspaceはTeamスペース1つ。
  従来は両者が一致していた。レポートの読者は組織の担当者で変わらないので、組織分離の
  規則（他組織の情報を書かない）はそのまま
- 対象外: PremiumをStandard×2へ置き換える推奨は出さない。副スペースのシート種別は運用方針で
  決まる（`fixed_seat`）

### 26.2 入力レイアウト

```
input/<組織名>/
  members-info.csv          人単位（全workspace共通）。追加クレジット上限の列は主workspaceの設定
  github-cache/             組織単位（GitHubは人に紐づくので動かさない）
  <workspace名>/
    spend/
    members/
    code-analytics/
    admin/                  管理画面の写しはworkspaceごと
```

- 従来レイアウト（組織直下に`spend/`）は「workspaceが1つの組織」として今までどおり読む
- 2形式の混在（組織直下に`spend/`があり、子ディレクトリにも`spend/`がある）はエラー
- workspaceの発見は構造判定（`spend/`を持つ子ディレクトリ）。名前の規則は組織名と同じ
- configの`organizations.<組織>.workspaces`に発見した名前が全部書かれ、主が1つに決まること。
  食い違い（configにあるがディレクトリが無い・ディレクトリがあるがconfigに無い・主が0または
  2以上）はエラーにする。ディレクトリの置き忘れや綴りの違いを黙って無視しない
- `workspaces`に1つだけ書いた組織の出力は従来レイアウトとバイト一致させる。移行の検証手段に
  する

### 26.3 Config

`organizations.<組織>.workspaces.<名前>`の下に書けるキー:

- `primary`: 主workspace。ちょうど1つを`true`にする
- `label`: レポートの表示名。省略時はディレクトリ名
- `fixed_seat`: 運用方針で固定する席種（`standard` / `premium`）。
- `credit_limit_default_usd`: そのworkspaceのアカウントの追加クレジット上限κの既定。主は
  従来どおりmembers-infoの列を読み、既定値は列が空欄のときだけ使う。副は列を読まず既定値を
  使う（列は主の設定だから）。無ければ不明
- `evaluation_months`: §26.5の判定に必要な連続月数。省略時は`decision.hysteresis_months`

`organizations.<組織>`直下に`secondary_breakeven_usd`（§26.5の損益分岐。払い出し判定の
実課金閾値と継続判定の需要閾値の両方）を置ける。省略時は副の`fixed_seat`の価格（無ければ
Premiumの価格）。

`fixed_seat` は席種の固定を指定する。正式分析の既定の V2 では、主の有料席は
固定指定がなければ席種を判定し、固定なら対象外とする。副の有料席は固定指定があれば固定席、
なければ副スペースとして、いずれも席種の判定から外す。未割当・席種不明は区別する。
副の払い出し・継続は §26.5 の参考判断である。

V1 を指定した場合、固定されていない有料席は各スペースで旧方式のシート判定を行う。

### 26.4 集計の2層

- アカウント層＝(email, workspace)。V1の集計・判定・ヒステリシス・上限フラグ・κ・E分布・
  月中差分・前月比・メンバー変動・Claude Code活動をworkspaceごとに従来どおり計算する。
  ヒステリシスは対象月から暦で遡る判定窓で見て、判定窓に欠月・部分月があれば、推奨が現シートと
  違う人だけを「要観察（データ蓄積待ち）」にする。主の判定に需要を足す副は、副のspendがある
  最初の月以降の判定窓の月が欠け・部分月なら、副にアカウントがあるかを見分けず組織単位で主の
  全員にこの保留が効く（副が始まる前の月は需要0としても欠けとしても数えない）。判定窓のあいだの
  加入・シート種別の変更もmembersで確かめて保留する（単一スペースの組織にも効く。固定シートの
  workspaceは対象外）。窓の始まり以前のmembersが無くても採用ファイル以前の全ファイルを見るが、
  最初に読めるmembersより前の加入・シート変更は見つけられない。条件の詳細は reference.md の
  [判定ロジック概要](../reference.md#判定ロジック概要)を参照
- 人の層＝email。全workspaceのアカウント行を束ねる。members-infoの部署・チーム・職種・備考は
  人の属性なので全アカウントに同じ値を付ける。部署別・チーム別サマリは人の層で数える
  （アカウント数を人数として数えない）
- 人の行が持つ値: 保有シート（workspace→シート種別）・シート費合計・需要合計・実課金合計・
  現状費用合計・主と副それぞれの需要と実課金・副の需要比率
- 判定に入れる需要の規則（両軸）: どのくらい利活用しているかは人の合算で見る。副を活用して
  いるかは主と副を分けて見る
  - 複数アカウント保有者の主の行は、V1判定（推奨・ヒステリシス・確度・上限フラグ・付与候補の
    方向）の需要を全workspaceの合算に置き換えて判定する。履歴の各月も合算する。実課金・κ・
    現シート・シート変更eventは主のもの（主シートの費用と設定だから）。推奨表の需要列は
    合算値で、主のみの需要は人の表と details に出す
  - 副の行は`fixed_seat`があれば対象外。無ければ、V1 では副単独の需要で判定する。
    既定の V2 は副の席を判定しない（§26.3・§26.9）
  - E分布・上限到達・月中差分・メンバー変動・Claude Code活動・実課金の整合性警告は
    アカウント固有の量なのでアカウントごと
  - 1アカウントの人は合算＝単独なので、単一workspaceの組織は何も変わらない
- Identity解決（stable ID）はworkspaceごとに行う。spendの`user_id`はorganizationごとに
  振られうるので、workspaceをまたいで比較すると同一人物がconflictになる。workspace間の
  同一人物の結合はemailで行う（同じアカウントを両スペースへ招待する運用が前提）
- 実装形: 既存の`analyze()`をworkspaceごとに呼び、組織単位の容れ物へ束ねる。単一workspaceの
  組織は今の`AnalysisResult`がそのまま流れ、出力はバイト一致

### 26.5 人の層の判定

払い出し・継続は参考セクションに表示する。正式分析のシート判定は §26.9 を参照。
判断したい仮説は2つ。

- (1) 副を持たない人に副を払い出すべきか（主のシートを使い切っていて、副を足せばさらに
  仕事が進むか）
- (2) 副を持つ人が副を十分に活用しておらず、1アカウント運用へ戻すべきか

副を持つ人には、副の Standard・Premium と、支出にだけ現れる席種不明のアカウントを
持つ人を含む。未割当は払い出し・継続の判定では副の席として扱わず、需要の合算には含める。

副を払い出す判断には主の実課金、継続の判断には副の需要を使う。比較額は
`secondary_breakeven_usd` の設定値で、省略時は副の固定席の価格、固定指定がなければ
Premium の価格となる。副の需要は、主だけに戻した場合の実課金を確定するものではない。
戻す候補の削減見込みは、席料を求められる場合に副の席料から副の需要を引いた参考額である。
Premium シートの込み容量は非公開で「容量の何%を使ったか」は測れないので、
副の活用の度合いは需要の金額で測る。

上限到達は主の実課金と設定した有限上限の近さから判定する。副の需要が主の設定上限を
超えた月も、作業の停止や席の追加による効果までは分からない。

連続月数・完全月数は、対象月から暦で連続し、その workspace で全月そろった月だけを数える
（欠月・部分月で途切れる）。

1. 払い出し判定（主に有料席があり、副を持たない人）
   - 候補: 対象月に主の追加クレジット上限へ到達している、または主の実課金が損益分岐以上の月が
     `evaluation_months` 連続している
   - 観察: 候補に当たらず主の実課金が0より大きい（損益分岐未満の月がある、または損益分岐以上の
     月がまだ必要な連続月数に達していない）
   - 不要: 主の実課金が0
   - 判断材料なし: 主の追加クレジットが無効、または有効かどうか分からない（κが未記入で実課金も
     観測されていない。κが未記入でも実課金が観測されていれば有効として判定する）。
     払い出しに使う席種（副の固定席、指定がなければ Premium）が主の席種と異なる場合も
     「判断材料なし」
   - 併記する材料: 月別の実課金・上限到達の有無・需要・Code比率・LoC（あれば）
2. 継続判定（副にシートを持つ人）
   - 継続: 副の需要がbreakeven以上。副の需要が主の有限上限を超えた月は参考情報として示す
   - 戻す候補: 副の需要がbreakeven未満の完全月が`evaluation_months`連続。副の需要が
     `trend.idle_usd`未満なら「遊休」と併記する
   - データ蓄積待ち: 副を持ってからの完全月が`evaluation_months`に満たない（払い出した月は
     不完全月として数えない）
   - 観察: 上のどれにも当たらない（直近の月が損益分岐未満でも、未満の完全月が
     `evaluation_months`連続していない）
   - 払い出した月は、その workspaceでspendに行がある月とmembersスナップショットに載った月の
     早い方とする。membersは対象月末に最も近いファイルが採用されるので、月末から離れた
     スナップショットは在籍の証拠にしない（完全月を少なく数える側に倒す）
3. 複数アカウント保有者の実課金（事実の一覧）: 副を持ちながら主で実課金が発生した人について、
   月別の主の実課金を副の需要と並べる

判定は人ごとに月次で行い、ステータス（候補 / 観察 / 不要 / 判断材料なし / 継続 / 戻す候補 /
データ蓄積待ち）と連続月数を出す。閾値をそのworkspaceのシート料から導くので、副が
Standardの運用でも同じ規則で動く。

### 26.6 対象月にworkspaceのデータが無いとき

- まだ始まっていないworkspace（対象月以前にspendが1つも無い）は警告して飛ばす。過去月の
  再生成で止まらないようにする
- 始まっているのに対象月のspendが無いworkspaceはエラー。`analyze --allow-missing-workspace <名前>`
  を付けると需要0として続行し、その旨をレポートの警告に残す（利用が無くエクスポートしなかった
  月のための逃げ道）。membersは従来の「月末に最も近いスナップショット」で解決する
- `--allow-missing-workspace`は、`--preview`との同時指定・対象組織のどのconfigの`workspaces`にも
  無い名前（綴り違い）・2つ以上の対象組織のworkspace名に一致する名前（一般名なので別の組織の
  欠月まで需要0にしうる。`--org`で1つに絞る）をエラーにする。指定のある組織は、どのworkspaceにも
  対象月のspendが無くても欠月のスキップをせず分析へ回す（全workspaceを指定した月も完走する）。
  分析できたworkspaceが1つも無い組織は「対象月のデータが無い組織」と同じ扱い

### 26.7 出力

組織ごとに1セットのまま。複数workspaceの組織（configの`workspaces`が2つ以上。
副が未開始の月・`--allow-missing-workspace`の月も同じ形）だけ形が変わり、
それ以外の組織の成果物は従来とバイト一致する。

詳細資料の E の分布は需要と実課金の観測値を比較する。`cost_basis: computed` で
実課金が正の行を対象に、各スペース自身の API 換算需要からそのスペースの実課金を引いた値を
示す。主副の合算値は使わない。席に含まれる一定の月間利用枠はこの値から確定できない。

- 表の需要は2系統に分ける。判定系（全ユーザ・シート変更推奨・推奨一覧と判定サマリ・
  recommendations）は全アカウントを主→副の順に連結し、複数アカウント保有者の主の行の需要は
  合算値のまま出す（凡例に「縦に足すと副の分が二重になる」と書く）。観測系（詳細利用状況・
  ユーザ別の棒と順位・組織内の分布・Codeと他プロダクトの需要・usage-summary）は各アカウント
  自身の需要で出す
- workspaceごとの節は、見出しの末尾に表示名を添えた同じ階層の節（例: 「前月からの変化
  （主スペース）」）を主→副の順に並べる。入れ子の小見出しにはしない
- report: サマリに人数とアカウント数の両方・組織合計・workspaceごとの追加クレジット構成と
  判定に使用した月。サマリ直下に「スペース別」表（workspace別の人数・シート内訳・シート費・
  需要・実課金・変更推奨と合計。未開始と需要0として扱ったworkspaceは注記）。前月からの変化・
  追加クレジット付与候補はworkspaceごと。シート変更推奨にスペース列。「複数スペースの利用」
  節を新設し、スペースの一覧と閾値・払い出し判定・継続判定・副を持ちながら主で実課金が発生した
  人（§26.5）と判定の読み方を置く。人の表（全員1人1行）はdetailsに置く（reportは短い実行判断の
  文書・表はdetailsという分担）
- details: 全ユーザ（判定系・スペース列）、備考と部署別・チーム別サマリは人の層から数える、
  「人別の利用」（人の表。全アカウントのinput / outputトークンの合計を含む）を新設、
  「主と副の切り替え」（副ごと。主と副で終了日が2つ以上一致する月で対象者がいる場合だけ）、
  詳細利用状況（観測系・スペース列）。分布・月中の利用推移・
  Claude Code活動・メンバー変動・Eの実測・感度分析はworkspaceごと
- dashboard: 概要のKPIは人数（添え書きにアカウント数）、KPIの直下に「スペース別」の表、
  月次推移・前月からの変化・追加クレジット構成・メンバー変動・主な増減・付与候補・ユーザ別の
  棒・月中の推移・Claude Code活動・Codeと他プロダクト・分布はworkspaceごとのカード。推奨一覧と
  詳細利用状況にスペース列。新タブ「複数スペース」（組織タブの次。人別の利用・払い出し判定・
  継続判定・主での実課金）。前提と注意に判定の読み方。CSS・JSは単一workspaceと同じものを使う
- `fixed_seat`のworkspaceでは、V1の損益分岐判定に由来する感度分析と追加クレジット付与候補を
  出さない（判定していない状態を「全員一致」「該当者なし」と見せない）。追加クレジット構成は
  事実なので出す
- recommendations / usage-summary / decision-evidence: `workspace`列（ディレクトリ名）をemailの
  次に足す（まだ始まっていないworkspaceがある月も同じ形にして、月をまたいだ突き合わせで列の形が
  変わらないようにする）。連結で欠けた任意列（code-analytics等）は空欄、Markdown・HTMLでは「—」
- 表示名（`label`。省略時はディレクトリ名）は組織内で一意（configのロードで検査）。表・見出しは
  表示名だけで示し、CSVはディレクトリ名
- 横断サマリ（`reports/summary/`）: 複数workspaceの組織のメンバー列を「人数（アカウント数）」に
  する。合計行は人数の和で、複数workspaceの組織があればアカウント数の和を添える。変更推奨の
  列はアカウント単位のまま
- 人数以外の件数（変更推奨・要観察・上限到達疑い・一覧の件数）はアカウント単位で、その旨を
  注意事項に書く
- 速報（preview / preview-dashboard）: 複数workspaceの組織は、workspaceごとに従来の一次判断を
  出して組織1セットにまとめる（それ以外の組織の速報は従来とバイト一致）。§26.4の両軸に従い、
  副を先に計算して、主の行の一次判断を全workspaceの合算需要（未丸めの観測値の和を月末ペースに
  換算したもの）で決める。主の行の集合は主のmembersと主自身のspendのままで、副にだけ居る人の
  主の行は作らない。判定系（一次判断テーブル・一次判断の内訳・付与候補・追加クレジット残額）は
  全アカウントを主→副の順に連結し、観測系（月末ペース換算需要の棒・詳細利用状況・スペース別・
  サマリの観測需要の合計）は各アカウント自身の需要で出す
  - 新設の表: サマリ直下の「スペース別」（workspace別の人数・シート内訳・シート費・観測需要・
    月末ペース換算・実課金）、一次判断テーブルのスペース列、「人別の需要（スペース合算）」
    （1人1行。保有シート・シート費・観測需要と月末ペース換算の合計・主と副の換算需要・副の比率・
    実課金・主の一次判断）。副の比率はシートのある副アカウントが無い人と、換算需要の合計が0の人は
    「—」。払い出し判定・継続判定は完全月で行うので速報には置かない
  - workspaceごとの節（見出しに表示名）: 追加クレジットの状態・追加クレジット残額・月中の利用
    推移・月中のClaude Code活動・月中のメンバー変動・付与候補。LoCの観測時点はworkspaceごとに示す
  - `fixed_seat`のworkspaceのStandard / Premiumは「対象外（固定シート）」（観測需要がほぼゼロなら
    観測として「遊休候補」のまま）。そのworkspaceでは付与候補を出さない
  - 観測日数は全workspaceで同じにする。入れ子の組織は`--days`の有無によらず、日数の分かる
    workspaceどうしが食い違えば止める（`--days`では直らないので、同じ期間のspendをそろえる）。
    `--days`を省略したときはファイル名の期間から決め、期間を読めなければ`--days`を求める
  - まだ始まっていないworkspaceは警告して飛ばす。始まっているのに対象月のspendが無いworkspaceは
    止める（速報は`--allow-missing-workspace`を受け付けない。§26.6）。どのworkspaceにも対象月の
    spendが無い組織は、正式分析と同じく「対象月のデータが無い組織」として扱う
- workspace名は他組織の禁止語に加えない（一般名を推奨する。Teamの表示名を使うなら`label`に書く）

### 26.8 doctor

- 構造: 混在レイアウト・configとの不一致・主の不在と重複
- 対象月: workspace別のspend/membersの有無（§26.6の規則でerror/warning。まだ始まっていない
  workspaceは入力の検査をせずwarningを1件出し、始まっているのに対象月のspendが無いworkspaceは
  error）。ヒステリシス窓の
  欠月（`MISSING_HISTORY_MONTH`）は、その入力の最古のspendの月より前の月を数えない（まだ
  始まっていない月。従来レイアウトも同じ規則）
- 人: 対象月に始まっているworkspaceだけを見る（membersは月末に最も近いファイルを後の月からも
  採るので、未開始のworkspaceを含めると将来のメンバーと比べてしまう）
  - 副にだけアカウントがある人（副のStandard / Premiumのアカウントが主のmembersに居ない）を
    警告する（`SECONDARY_ONLY_ACCOUNT`）。許容するが、主の払い出し漏れかメールの相違の可能性が
    ある。主が未開始なら比べない
  - members-infoの未登録は、全workspaceのmembersと対象月のspendのメールの和集合で見る
    （`MEMBERS_INFO_UNREGISTERED`・組織単位で1件。従来レイアウトも同じ検査を持つ）。
    ファイルがあるのに読めないときはerror（`MEMBERS_INFO_UNREADABLE`。分析も同じ理由で止まる）
    にし、他の検査と`--format json`の出力は続ける

### 26.9 V2との関係

正式分析の既定は V2。副に対する払い出し・継続は §26.5 の参考判断を使う。

V2（decision-evidence）も§26.4の両軸に従う。複数アカウント保有者は主の行1本にし、
`SubjectHistory`の需要（全product）を全workspaceの月別合算で組む。
現シート・κ・実課金・シート変更event・加入の判定は主のもの。副の行はV2に持たない（副を
どうするかは§26.5の継続判定が担う）。V2の昇格・降格は主シートに対する結論と読む約束に
するので、語彙（`SeatAction`・`ReasonCode`）は増やさない。`workspace`列は主の名前を書く。
主判定がV2のとき（Track 11）、副のStandard / Premiumのアカウントの判定ラベルは、`fixed_seat`が
あれば従来どおり「対象外（固定シート）」、無ければ「対象外（副スペース）」とし、どちらも種別の
判定・削減額・付与候補の対象にしない。

- 履歴と完全性は人ごとに決める。副に払い出した月（§26.5）以降、副の部分月はその月を不完全月に
  し、副のspendが無い月（欠月）はその月以前を履歴から外す（主の欠月と同じ打ち切り。不完全月と
  して飛ばすと、降格の評価窓が古い月で補われて判定が変わる）。副にシートの無い人（未割当を
  含む）は主の履歴のまま
- Identityはworkspaceごとに解き、副でそのemailが衝突していれば`IDENTITY_CONFLICT`にする
  （workspace間でIDが違うこと自体は衝突にしない）
- 主が飛ばされた月（§26.6）は行を作らない。主に`fixed_seat`を書いた組織では、主のアカウントを
  V1と同じく判定しない（`excluded`）

### 26.10 段階

- v1.3.0（Step 43〜48）で複数スペースの正式分析・速報・入力検査を提供した。
- Step 49 の切り替えの観測には、月初からの観測の終了日が主副で2回以上一致することが必要。
  同じ終了日のファイルが重複した時点は使わない。

## 27. Claude Code の習熟度の時系列

主製品（既定は Claude Code）の活用と、全製品を対象にした利用の広がりを、チーム・部署と
組織全体で月ごとに追い、GitHub にマージされた成果と並べて見るための仕様。人ごとの値は
参考として添える。機能別の記録は Track 10（§18）を参照。読者は開発責任者で、シートの
判定には使わない。

### 27.1 背景と前提

- claude.ai のエクスポート（spend・code-analytics）だけでは「どれだけ使ったか」までしか分からず、
  「どう使ったか」（受け入れ・却下、自律の度合い、手戻り）は見えない。Claude Code の
  OpenTelemetry（以下 OTel）にはそれがある
- 見る単位はチーム・部署が主。人は時期によって役割が変わるので、人ごとの推移は参考にとどめ、
  チームの中の月ごとの変化を数値で読めるようにする
- 表とレポート（§27.8）と管轄外の検知（§27.7）は、claude.ai のエクスポートと GitHub の
  キャッシュだけで作れる。OTel は「どう使ったか」の列を足す任意の入力で、OTel の無い組織でも
  表・レポート・検知は出せる
- OTel は組織ごとに導入の有無が違う。導入した組織だけが`otel`を設定し（§27.2）、未設定の組織は
  OTel 関連の処理と警告から一切除外される（GitHub の`github_org`と同じゲート）
- OTel の指標は単独では読まない。GitHub の成果の指標（§15）と同じ集まり・同じ月に並べ、
  成果が変化した月に、使い方がどう動いていたかを読む手がかりにする。OTel だけのレポートは
  作らない。活用の度合いの変化も参考として読み、良し悪しを断定しない。
  GitHub と OpenTelemetry は個別に設定できる（§27.8）。
- OTel は利用側の収集基盤（collector → BigQuery）に蓄積されている前提で、このツールは BigQuery を
  読むだけ。collector の設定・配布・保持はこのツールの範囲外
- 対応する表の形は1つで、Cloud Logging のシンクでイベントを BigQuery へ入れたもの。1 行が
  1 イベントで、属性は`labels`の下の文字列として持ち（属性名の`.`は`_`になる）、`timestamp`の
  日付で分割されている。属性の列は、その属性を持つイベントが初めて届いたときに作られるので、
  Claude Code の版や収集の設定によって付かない属性は、列そのものが無いことがある（§27.3）。
- OpenTelemetry の取得対象は、Cloud Logging のシンクから BigQuery に出力した
  所定の形式のイベント表。日次メトリクスや別形式の表は取得しない。PR・コミットの作成数と
  GitHub のマージ数の比較は、数える範囲や期間の対応を確認するまで提供予定に含めない。
- 測るのは参考値。因果を断定せず、個人ランキングを作らない（§15.6 と同じ）。評価の根拠には
  使わない

### 27.2 Config

実際に取得する際は接続先と組織 UUID を置き換える。

```yaml
organizations:
  example:
    otel:
      bigquery:
        project: example-project
        dataset: claude_code_otel
        logs_table: logs
      organization_ids: ["00000000-0000-4000-8000-000000000001"]
otel:
  maximum_bytes_billed: 2000000000
  coverage_products: ["Claude Code", "Cowork"]
  coverage_warning_ratio: 0.7
  coverage_min_output_tokens: 100000
adoption:
  enabled: false
  outside_org_min_lines: 1000
```

- `organizations.<組織名>.otel`を書いた組織だけが OTel の対象。`project`・`dataset`・
  `logs_table`（イベントの表）は3つとも必須で、英数字と`_`・`-`だけを受け付ける（表の名前は
  SQL に埋め込むため。それ以外の文字はロード時にエラー）。3つとも空で`organization_ids`も
  空の`otel`は、書いていないのと同じに扱う（対象にしない）
- `organization_ids`は OTel の`organization.id`で絞る claude.ai の組織 UUID。省略時は
  `claude_export.org_id`（複数スペースの組織は各 workspace のもの）を使う。両方無ければロード時に
  エラー。一致しないイベントと`organization.id`が空のイベントは集計せず、除いた件数をキャッシュに
  記録して取得時に表示する。UUID は大文字と小文字を区別せずに比べる（設定の値もイベントの
  値も小文字にそろえる）
- `otel.maximum_bytes_billed`は1以上の整数。読み取り量は、その月のイベントの数（利用者の数と
  利用量）に比例する。見積もりが既定を超える組織は、`--dry-run`の見積もりを見て上げる
- `bq`の場所を指定する設定は持たない（PATH から探す。`gh`と同じ）
- `otel.coverage_products`は、網羅率（§27.4）の分母にする spend の product の名前。空でない
  文字列を1つ以上書く。照合の規則（§27.4）で同じになる名前を2回書くと、ロード時にエラー
- `otel.coverage_warning_ratio`は0より大きく1以下の数。`otel.coverage_min_output_tokens`は
  0以上の整数（0 は下限なし）
- `adoption.enabled`は OTel・GitHub の有無と独立で、どちらも無い組織でも有効にできる
- `adoption.outside_org_min_lines`は管轄外の検知（§27.7）の行数の下限で、1以上の整数。既定は
  1000。0 を受け付けないのは、Claude Code が加えた行が0の人まで該当になるため
- project・dataset の名前は workspace の`config.yaml`にだけ書く（公開リポジトリの docs・既定設定には
  書かない）

### 27.3 取得（`collect --source otel`）

1組織の1か月を、1回の問い合わせで人 × 日 × 区分の件数に畳んで保存する。

- `bq` CLI を subprocess で呼ぶ（`gh`と同じ流儀。認証は gcloud に任せ、token を Python へ取り出さ
  ない）。利用者の`bq`の設定ファイルは読ませない（結果の開始行や保存先の表などの既定を
  引き継ぐと、結果が欠けたり、ほかの表へ書き込んだりするため）
- 月の範囲と日の区切りは UTC にする。支出レポートの月と同じ境界にして、網羅率（§27.4）の
  比がずれないようにするため
- 終わっていない月は取得しない。翌月の2日（UTC）になるまでは、理由を表示して終了コード 1 で
  終わる。月の終わりから1日の余裕を置くのは、遅れて届くイベントを取りこぼさないため。
  途中までのキャッシュを作らないので、キャッシュを読む側は月の途中の値を扱わなくてよい。
  `--dry-run`は保存しないので、始まっている月ならいつでも実行できる
- 問い合わせの前に表の定義を読み（データは読まない）、SQL が参照する列があるかを確かめる
  - 必須の列（イベントの時刻・イベントの名前・利用者のメールアドレス・`organization.id`・
    `session.id`）が無ければ、問い合わせずに止める
  - 任意の属性の列が無ければ、その属性はどのイベントにも付いていないものとして数え、
    無かった属性の名前をキャッシュに記録して表示する。列が無いことと、列はあるが値が付いて
    いないことを、集計の値では区別しない
- 読む前に`--dry_run`で読み取り量（byte）を出し、`otel.maximum_bytes_billed`を超えるときは実行
  しない。実行時も同じ値を`--maximum_bytes_billed`に渡す
- SQL は同梱の1つ（`.py`でない同梱物なので wheel に入ることを確かめる）。月の範囲と
  `organization.id`は問い合わせの引数で渡し、SQL に埋め込むのは設定のロード時に検査した表の
  名前だけにする。日付のパーティション列で絞る
- SQL が参照する列は許可リストで管理する。許可リストは下の表の集計に要る列だけで、本文・
  引数・パスの列（§7.7 の「保存しない」）を含まない。テストは、同梱の SQL が許可リストの外の
  列を参照していないことを検査する
- イベントの費用（`api_request`の`cost_usd`）は読まない。Claude Code 自身の見積もりで、この
  ツールの単価計算と一致することを前提にできないため。費用は spend の値を使い、OTel からは
  件数とトークン数だけを取る
- 集計は SQL 側で人 × 日 × 区分まで行い、行の単位のデータをローカルへ持ち込まない
- 名前や自由な値を持ちうる属性は、SQL の中で決まった区分か有無に畳んでから持ち帰る。区分に
  当てはまらない値は`other`にする。属性が付いていないことに意味がある区分（`effort`・
  `permission_mode`・`command_source`）は、付いていないイベントを`none`として分けて持つ
- `organization.id`が`organization_ids`に一致しない・空のイベントと、利用者のメールアドレスが
  空のイベントは集計せず、件数を分けて記録して表示する
- 問い合わせは、結果の行数と、月の範囲にあったイベントの総数を一緒に返す（総数の行は、
  イベントが1件も無い月にも返る）。次のどれかに当たる結果は、途中までの結果として扱い、
  保存しない
  - 結果が0行
  - 受け取った行数が、問い合わせの返した行数と一致しない
  - イベントの行の件数の和と、集計しなかった件数の和を足しても、総数にならない
- 結果は`otel-cache/otel-YYYY-MM.json`（§7.7）。同じ月の再実行は置き換え。行の並びを固定し、
  同じ問い合わせ結果からは同じ行の並びになる
- 失敗は種類ごとの理由の文で表示し、終了コード 1 で終わる（`bq`が無い・認証が切れている・
  project や dataset や表が見つからないか権限が無い・必須の列が無い・見積もりが上限を
  超えた・行数が合わない）。部分結果を完全な結果として保存しない。`bq`は失敗の種類を
  終了コードで区別しないので、出力の文言で分類し、分類できない失敗は種類を決めずに`bq`の
  出力を添えて表示する
- 定期実行（§14.5）には含めない。サブスクリプションの外の課金が生じるため、人が都度実行する

集計名と区分:

| 集計名 | 区分 | 値と畳み方 |
|---|---|---|
| すべて | `terminal` | `interactive`・`non_interactive`。端末の種類（`terminal.type`）が非対話のイベントが`non_interactive`、それ以外と属性の無いイベントは`interactive` |
| `api_request` | `model` | モデル名。英数字と`.`・`_`・`:`・`[`・`]`・`-`だけの100字以内の値を通し、それ以外は`other` |
| `api_request` | `origin` | `query_source`が`repl_main_thread`なら`main`、`sdk`なら`sdk`、`agent:builtin:`で始まれば`subagent_builtin`、そのほかの`agent:`で始まる値は`subagent_custom`、それ以外と属性の無いイベントは`other` |
| `api_request` | `effort` | `low`・`medium`・`high`・`xhigh`・`max`・`none`・`other` |
| `api_request` | `agent`・`skill`・`mcp`・`plugin` | エージェント・スキル・MCP サーバー・プラグインの名前の属性が付いているか（true / false） |
| `tool_decision` | `tool` | `edit`（Edit・Write・MultiEdit・NotebookEdit）・`shell`（Bash・PowerShell）・`mcp`・`agent`（Agent・Task）・`skill`（Skill）・`other` |
| `tool_decision` | `decision` | `accept`・`reject`・`other` |
| `tool_decision` | `source` | `config`・`hook`・`user_permanent`・`user_temporary`・`user_abort`・`user_reject`・`other` |
| `tool_decision` | `permission_mode` | `default`・`plan`・`acceptEdits`・`bypassPermissions`・`dontAsk`・`auto`・`none`・`other` |
| `user_prompt` | `command_source` | `builtin`・`custom`・`mcp`・`none`・`other` |
| そのほかのイベント | `terminal`だけ | 件数だけを持つ |
| セッション（イベントの行とは別に持つ） | `terminal` | その月に`api_request`のあったセッションの数。月の中で最初の`api_request`の日に数える |

- イベントの名前は、英小文字・数字・`_`だけの64字以内の値を通し、それ以外は`other`に
  まとめる
- `origin`を接頭辞で畳むのは、イベントの`query_source`が固定の語彙ではなく、サブエージェントの
  名前を含むため。`other`には、要約や題名の生成などの補助の問い合わせが入る
- `tool`の`mcp`は、ツールの出どころ（`tool_source`）が`mcp`のイベント。出どころの属性が無い
  イベントでは、ツール名が`mcp_tool`（名前を伏せて送るときの値）か`mcp__`で始まるものを
  `mcp`にする。ホストのアプリが組み込みで持つツール（出どころが`sdk_host_builtin_mcp`）は、
  ツール名で`edit`・`shell`などに分け、当てはまらなければ`other`
- `terminal`を全部の集計に持つのは、非対話の分が混ざると、プロンプト数・セッション数・判断の
  出どころが読めなくなるため。非対話は、`claude -p`などの自動実行と、SDK を通す画面
  （デスクトップアプリなど）の両方を含み、この属性では分けられない（§27.10）。セッションは、
  非対話の`api_request`が1件でもあれば`non_interactive`
- `permission_mode`のように新しい版の Claude Code だけが付ける属性は、`none`の件数も持つ。
  付いているイベントだけを分母にできるようにするため（§27.10）
- セッションは、その月の範囲の中で、人ごとに数える。月をまたぐセッションは両方の月で1回ずつ
  数え、日ごとの値を月で足すと、その人がその月に`api_request`を出したセッションの数になる。
  セッション ID そのものは持ち込まない
- 上の表に無い属性（応答の速さの指定、自動承認の分類器の判定、圧縮やスキルの起動の
  きっかけなど）は持たない。要るようになったら区分を足して schema を上げ、月ごとに取り直す
  （表に残っている月は取り直せる）

### 27.4 網羅率

テレメトリが一部しか届いていない人を「あまり使っていない人」と読む誤りを防ぐため、OTel の
値を使う前に、人 × 月で届いている割合（網羅率）を確かめる。

- 網羅率は出力トークンの比。人 × 月で、OTel の`api_request`イベントの出力トークンの合計 ÷
  spend の対象 product の出力トークンの合計
- リクエストの件数の比では見ない。spend のリクエストと`api_request`イベントは1対1に対応
  しない（イベントを伴わないリクエストがある）ので、件数の比は、届いている人でも1に
  ならない。出力トークンの比は、生成された出力の量で重みを付けた割合になる。入力と
  キャッシュのトークンは、分子にも分母にも入れない
- 費用の比でも見ない（イベントの費用は Claude Code 自身の見積もりで、このツールの単価計算と
  一致することを前提にできない。§27.3）
- 対象 product は`otel.coverage_products`（既定は Claude Code と Cowork）。OTel のイベントは
  product を区別せず、Claude Code と同じ仕組みで動く product の利用も、同じイベントとして
  届くことがある。分母を、届く product にそろえる。テレメトリの設定がその product に
  届かない構成の組織は、一覧から外す。名前は、前後の空白を除き、Unicode の正規化形式と
  大文字小文字の違いを無視した完全一致で照合する（product の分類 §9.1 と同じ規則）
- 人はメールアドレスで突き合わせる（前後の空白を除き、小文字にそろえる）。spend は利用者の
  行だけを使い（組織サービスの行を除く）、シートの有無は問わない
- 複数 workspace の組織は、対象月に始まっている workspace（§26.6）の spend を、人ごとに全部
  足す（OTel のキャッシュは workspace を区別しない）。取得の対象の組織 UUID（§27.2）と、
  spend を足す workspace が、同じ範囲であることが前提。UUID が一部の workspace だけだと、
  ほかの workspace の利用が届いていないと出る。spend を置いていない workspace のイベントが
  キャッシュに入ると、比が高く出る

状態を持つのは、その月の spend か OTel のキャッシュに行のある人。どちらにも行の無い人は、
利用が見えない人なので、`not_judged`と同じに扱う。人 × 月の状態は次の5つで、上から順に
当てはめる。

| 状態 | 条件 |
|---|---|
| `unknown`（判定できない） | spend のその人の行に、product 名が空の行か、対象 product で出力トークンを数値として読めない行がある。または、キャッシュに出力トークンが無い（表に列が無かった。§27.3） |
| `not_judged`（判定しない） | spend の対象 product の出力トークンが、0 か、`otel.coverage_min_output_tokens`（既定 100000）に満たない |
| `missing`（届いていない） | OTel にその人のイベントが1件も無い |
| `low`（低い） | 網羅率が`otel.coverage_warning_ratio`（既定 0.7）を下回る |
| `ok` | 上のどれでもない |

- `unknown`を別に持つのは、分からない行を0として数えると分母が小さくなり、届いていない人を
  届いていると読むため。product の列が無い明細に行のある人は、`unknown`になる。対象外と
  分かる product の行は、出力トークンを読めなくても分母を変えないので、状態に効かない
- 出力トークンの下限を置くのは、利用の小さい人は、1つのセッションが届いたかどうかで比が
  大きく動くため。`not_judged`の人の OTel の値は、そのまま使う
- 比が1を超える側は検査しない（対象 product の一覧に、届いている product が足りないと起きる）
- 組織の網羅率は、spend に対象 product の出力トークンがある人（`unknown`の人を除く）の、
  OTel の出力トークンの合計 ÷ spend の対象 product の出力トークンの合計。分子と分母を同じ
  人でそろえ、spend に居ない人の OTel の分を入れない
- キャッシュが対象月の全体を観測していることが前提。収集を月の途中から始めた月と、表の
  保持期間を過ぎてから取得した月は、届いていた人も低く出る（組織の網羅率も一緒に下がる）
- 月の単位で判定しないのは、次のどれかのとき
  - その月の OTel のキャッシュが無い
  - 始まっている workspace のどれかで、対象月の spend が無いか、全月と確かめられない。
    キャッシュは終わった月の全体なので、途中までの spend と比べると比が高く出る。全月と
    確かめられるのは、ファイル名の期間が暦の日数に届いているときと、月だけの命名のとき。
    単日の日付の命名は期間を確かめられないので、判定しない（`PARTIAL_MONTH`と同じ判定）
  - workspace の構成が設定と食い違う（§26.8 の構造の検査が issue を出す）。分母から
    workspace が抜けると、比が高く出る

doctor は、`otel`を設定した組織の対象月について、状態を issue にする（§17）。どれも warning で、
シートの分析を止めない。

- `low`の人が居れば`OTEL_COVERAGE_LOW`、`missing`の人が居れば`OTEL_USER_MISSING`。人数と、
  例（比の小さい順に5人まで）と、組織の網羅率を伝える
- `unknown`の人が居るときと、キャッシュを読めないとき（形や語彙の不正、取得元の表か組織 UUID が
  今の設定と違う。§7.7）は`OTEL_COVERAGE_UNAVAILABLE`。確かめられないことを、届いている
  ことと区別して伝える
- 月の単位で判定しないときは、OTel の issue を出さない。取得は月が終わってから人が行う
  （§27.3）ので、当月の検査のたびに「キャッシュが無い」と出すと、ほかの警告が埋もれる。
  spend と workspace の構成の問題は、それぞれの検査（`MISSING_SPEND`・`PARTIAL_MONTH`・
  §26.8）が伝える
- doctor は BigQuery に接続しない（§17）

分析では、人 × 月の表に OTel の列を書くとき（§27.8）に、doctor と同じ判定を、同じ入力
（その月の spend とキャッシュ）で行う。表に行のある人の状態が、doctor の判定と食い違わない
ようにするため。doctor はシートを持たない人も判定し、名前を挙げるのは例だけなので、空欄に
した人の全員は、人 × 月の表の網羅率の状態の列（`otel_coverage`）で読む。

- `low`・`missing`・`unknown`の人 × 月は、件数の列（§27.8）を空欄にし、集まりの値にも
  入れない（段階を出す場合は`不明`にする）。網羅率の状態の列は残す。`ok`と`not_judged`の
  人の件数は、そのまま書く
- 月の単位で判定しない月は、その月の全員の網羅率の状態と件数の列を空欄にする。網羅率を
  確かめていない月の値を、確かめた月の値と並べないため。空欄の理由は、月の状態の列
  （§27.8 の`otel_data`）で読める
- キャッシュを読めない月も、その月の全員の網羅率の状態と件数の列を空欄にし、分析を止め
  ない。OTel の列は参考値で、取り直しには収集基盤の読み取りが要るので、シートの分析と
  残りの月の表を先に出せるようにする。doctor が同じ状態を warning にとどめるのとそろえる。
  GitHub のキャッシュは読めなければ実行を止めるので、扱いが分かれる
- 実行時の通知は次の3つ。どれも、表を書く実行（§27.8）で、`otel`を設定した組織にだけ出す
  - 対象月の spend が全月と確かめられるのに、対象月のキャッシュが無いとき。取得のコマンドを
    案内する。過去の月は通知しない（OTel の収集を始める前の月には、キャッシュが無いのが
    普通のため）
  - キャッシュを読めない月があるとき。月ごとに、読めない理由を出す（理由の文が、取り直しか、
    ファイルの状態の確認を案内する）
  - `low`・`missing`・`unknown`で件数の列を空欄にした人がいるとき。該当する月と人数を
    1件にまとめて出す。誰かは人 × 月の表で読め、理由と比の例は doctor で確かめられる
- 対象 product の一覧（`otel.coverage_products`）を途中で変えた組織でも、過去の月を今の
  設定で判定する（月ごとの設定は持たない。§27.10）

### 27.5 指標

人 × 月で次を持つ。イベントと属性の名前は Claude Code の OTel リファレンスのもの。

| 軸 | 指標 | 元データ |
|---|---|---|
| 活用 | 主製品と全製品の需要（API 換算）・リクエスト数 | spend（§9.2） |
| 活用 | Claude Code が加えた行 | code-analytics（claude.ai のエクスポート） |
| 活用 | 使った日数・指示の回数 | OTel のイベント（リクエストのあった日の数と、`user_prompt`の件数。リクエストの範囲は下の表） |
| 自律 | 1回の指示あたりのリクエスト・その場で確認した割合・サブエージェント経由の割合の、分子と分母になる件数（比は集まりの単位で出す） | イベント`api_request`（`query_source`を畳んだ区分）・`user_prompt`（件数）・`tool_decision`（端末の種類・ツールの区分・`source`） |
| 自律 | 自作のサブエージェント・スキル・MCP・自作のコマンドを使ったか | イベント`api_request`（`query_source`を畳んだ区分と、スキルの名前の属性の有無）・`tool_decision`（ツールの区分）・`user_prompt`（`command_source`） |
| 成果 | コミット単位のマージ行（上限つき）・コミット数・PR 数・lead time | GitHub（§15.5・§15.7） |
| 効率 | マージ行あたりの費用 | spend の主製品の需要 ÷ GitHub の上限つきのマージ行 |
| 検知 | この Organization に成果が見えない月 | code-analytics と GitHub（§27.7） |

- spend・code-analytics・GitHub の値は Step 62（検知は Step 64、全製品のリクエスト数は
  Step 81）、OTel のイベントの値は Step 71 で表に入る
- OTel のイベントの行は、キャッシュの集計名と区分（§27.3）から出し、GitHub の成果の指標と
  同じ表に並べる（§27.1）
- OTel のイベントは product を区別しない。Claude Code と同じ仕組みで動く product の利用が
  同じイベントとして届く組織では、OTel 由来の値はその分を含み、分けられない（§27.4）。
  列の説明とレポートの読み方に書く
- マージ行あたりの費用は、分子・分母を列に持ち、比率そのものも表で計算して列にする（元の
  値を失わない）。OTel の比は、分子と分母の列だけを持ち、レポートが割り算する（使った人の
  割合と同じ）
- 中央値のように日次から月次へ畳めない統計は持たない（件数・合計・トークンに閉じる）
- スキル・エージェント・MCP・コマンドの名前は保存しない（有無と件数だけ）

支出レポートでの利用の広がり（Step 81）

その月にシートを持つ人ごとに、支出レポートのリクエスト数（`requests`）の合計が0より
大きければ「使った」とする。2つの割合で変えるのは、合計に入れる製品の範囲だけとする。

- 主製品の回数（`code_requests`）は、`product_policy.primary` に挙げた製品の合計。
  複数の名前を指定した場合も照合は §9.1 に従う。製品名が分からず、主製品に当たるか
  どうかで合計が変わりうるときは空欄にする
- 全製品の回数（`total_requests`）は、本人の明細すべての合計。主製品も、補助製品も、
  分類に無い名前や禁止指定のある製品も含む。製品名が空の行や `product` 列の無い入力も、
  回数が分かれば足せる。人に帰属しない組織サービス利用は含めない
- 分析した各スペースの本人の値を1度ずつ足す。本人の明細が無いスペースの分は0。
  本人の明細に回数の欠けがあれば（`requests` 列が無い場合を含む）、全製品の回数は空欄。
  主製品の回数は、主製品に該当するか、その可能性のある行で回数が欠けたときに空欄にする。
  ほかの行や別のスペースで正の回数が分かっていても、合計を確定できないまま「使った」とは
  しない。明細の行数や需要で補わない
- 需要が正の人を数える案と、正式分析の「前月からの変化」のアクティブ人数と同じく需要が
  `trend.idle_usd` 以上の人を数える案では、製品の範囲に加えて金額の条件も変わる。
  少額の利用や需要が0の利用も、主製品と同じ基準で数えるため、両方とも回数を使う

たとえば、既定の分類での1人の1か月は次のようになる。2つの回数の空欄は独立に決まる。

| 本人の明細 | `code_requests` | `total_requests` |
|---|---:|---:|
| Claude Code が2回、Chat が3回 | 2 | 5 |
| Chat だけが3回 | 0 | 3 |
| 明細なし、またはすべて0回 | 0 | 0 |
| Claude Code が2回、Chat の回数が不明 | 2 | 空欄 |
| 製品名が空で3回 | 空欄 | 3 |

OTel のイベントから数える値は次のとおり。人 × 月の表は件数を持ち、比と中央値は集まりの
単位で出す。

| 値 | 数え方 |
|---|---|
| リクエスト | `api_request`のうち、`origin`が`main`・`sdk`・`subagent_builtin`・`subagent_custom`のもの |
| サブエージェント経由のリクエスト | リクエストのうち、`origin`が`subagent_builtin`・`subagent_custom`のもの |
| 自作のサブエージェントのリクエスト | リクエストのうち、`origin`が`subagent_custom`のもの |
| スキルのリクエスト | リクエストのうち、`skill`が true のもの |
| 使った日数 | リクエストのあった日（UTC）の数 |
| 指示の回数 | `user_prompt`の件数 |
| 自作のコマンドの指示 | `user_prompt`のうち、`command_source`が`custom`のもの |
| 確認の対象の判断 | `terminal`が`interactive`の`tool_decision`のうち、`tool`が`edit`・`shell`・`mcp`のもの |
| 人が答えた判断 | 確認の対象の判断のうち、`source`が`user_permanent`・`user_temporary`・`user_reject`・`user_abort`のもの |
| MCP の判断 | `tool_decision`のうち、`tool`が`mcp`のもの |

- リクエストから`origin`が`other`のものを除くのは、要約や題名の生成などの補助の問い合わせが、
  人の指示に応じた仕事ではないため。除かないと、1回の指示あたりのリクエストと
  サブエージェント経由の割合が、補助の問い合わせの量で動く
- `tool_decision`は、ツールを実行してよいかの判断の件数で、許可と却下の両方を含む
- 端末の種類で分けるのは、確認の対象の判断だけ。`source`の`user_permanent`・
  `user_temporary`・`user_reject`は、端末の対話では、確認の画面で人が答えたその1回にだけ
  付き、後から同じ許可に当たった実行は`config`になる。SDK と非対話の実行では、後の実行にも
  同じ値が付くので、人が答えた回数にならない（Claude Code の OTel リファレンスの`source`の
  説明による）。SDK を通す画面が中心の人は、この値が少ないか0になる
- 確認の対象を`edit`・`shell`・`mcp`に限るのは、読み取りなどのツールが確認なしで通るため。
  分母に入れると、割合が読み取りの量で薄まる
- そのほかの値は、端末の種類を問わずに数える。非対話の割合そのものは指標にしない。非対話は
  自動実行と SDK を通す画面の両方を含み（§27.3）、増減が自動化の進み具合なのか、使う画面の
  違いなのかを読み分けられないため
- 自作のコマンドには、プラグインが提供するコマンドを含む（`command_source`が区別しない）。
  スキルは、組み込みのものと自作のものを区別しない（キャッシュが持つのは有無だけ）
- 件数は、キャッシュが区分に分けたイベントの数。区分に使う属性（`query_source`・端末の
  種類・`source`など）が付いていないイベントは、`other`や既定の側に畳まれる（§27.3）ので、
  属性が届いていない月の0は、利用が無かったことを意味しない。網羅率（§27.4）が確かめるのは
  出力トークンの届き方で、属性の有無ではない。列の説明に書く
- キャッシュの区分にあるそのほかの値（判断の却下・API エラー・effort・権限モード・モデル別の
  トークン・セッション数）は、表に出さない。成果の変化と並べて読む行を絞るため。effort と
  権限モードは、製品の既定や Claude Code の版で値の入り方が変わり、月をまたいで比べにくい。
  どれもキャッシュには残るので、取り直さずに後から足せる（§27.10）

集まり（組織全体・部署・チーム）× 月では、人 × 月の値から次を出す。1人あたりの量を読めるよう、
合計と人数の両方を持つ。

| 見るもの | 指標 | 出し方 |
|---|---|---|
| 広がり | シートを持つ人の数（`seat_holders`） | その月の集まりの人数。2つの割合に共通の分母 |
| 広がり | 主製品を使った人の数（`code_users`） | `code_requests > 0` の人数 |
| 広がり | どれかの製品を使った人の数（`any_product_users`） | `total_requests > 0` の人数。複数の製品を使っても1人 |
| 定着 | 3か月続けて主製品を使った人の数（`code_users_3m`） | その月を含む、暦で連続する3か月とも主製品を使った人。3か月が表にそろわない月は空欄 |
| 量 | 主製品の需要の合計と中央値・Claude Code が加えた行の中央値 | 需要の中央値はシートを持つ人、加えた行の中央値は `code_users` に数えた人で取る |
| 成果 | GitHub の対象の人数・マージ行（上限つき）の合計・PR 数 | GitHub の対象は、GitHub ID が login の人 |
| 進め方 | PR の大きさ（追加行の中央値）・lead time の中央値と P90 | その集まりの人が作った PR の集合から出す |
| 効率 | マージ行あたりの費用 | GitHub の対象の人の需要の合計 ÷ その人たちのマージ行の合計 |
| 検知 | この Organization に成果が見えない人の数 | GitHub の対象の人のうち、その月に §27.7 に該当した人を数える |
| 使い方 | 使い方が見える人の数・届きが悪く除いた人の数 | OTel 由来の値を使える人と、網羅率で除いた人を数える（下の箇条） |
| 使い方 | 使った日数・指示の回数の中央値 | 使い方が見える人で取る |
| 使い方 | 1回の指示あたりのリクエスト・その場で確認した割合・サブエージェント経由の割合 | 使い方が見える人の件数の合計どうしの比（分子と分母の合計を持つ） |
| 使い方 | 自作のサブエージェント・スキル・MCP・自作のコマンドを使った人の数 | 使い方が見える人のうち、その月に1件以上ある人を数える |

- 対象と所属は、その月の正式分析が採用したメンバー一覧と members-info による（採用の規則は
  既存のまま）。分析したスペースのどれかで Standard か Premium と確認できた人が対象（§15.5）。
  未割当・席種不明のアカウントしかない人は含めない。組織内で小文字にそろえたメールアドレスが
  同じ人は、シートが複数あっても1人とする
- 集まりは members-info の部署・チームの列で決める。日付つきの members-info を月ごとに
  残していれば当時の所属になり、後のファイルを採用した月はそのファイルの所属になる
- 部署とチームは別々に扱う。`;`・`；` で分けた兼務先ごとに分母に1人を加え、使った人なら
  該当する分子にも1人を加える。同じ名前の重複は1回にまとめる。未記入の側には入れず、
  組織全体には所属を問わず1人として入れる。按分しないので、部署やチームの合計から
  組織全体の人数は求められない
- 部署・チームの行は、その月に1人以上いる集まりだけ作る（シートを持つ人が0人の月も行を
  持つのは組織全体だけ。このとき `seat_holders`・`code_users`・`any_product_users` は0で、
  2つの割合は値なし）
- 集まりに `total_requests` が空欄の人が1人でもいれば、その月の `any_product_users` は空欄。
  `seat_holders` は残す。分かる人だけに絞ると2つの割合で分母がずれ、分母を保ったまま
  その人を数えないと未使用と同じになる。主製品の回数が確定していれば主製品の人数は出し、
  逆に主製品の人数が空欄でも全製品の回数が全員分そろえば `any_product_users` は出す
- `any_product_users` は、値があれば0以上 `seat_holders` 以下の整数。回数がすべて非負で
  両方の人数が分かるとき、`any_product_users` から `code_users` を引くと、主製品以外だけを
  使った人数になる。入力は負の回数も受け付けるので、合計で相殺する場合まで一律に
  `code_users` 以上とはしない
- 3か月続けて主製品を使った人は、その月の集まりの人で数える（前の月の所属は問わない）。
  前の月にシートを持たない人は数えない
- 材料になる人の値が1人でも空欄（確定できない）なら、その集まりのその指標は空欄にする
  （分からない値を0として数えない）。マージ行あたりの費用は、分子と分母を同じ人（GitHub の
  対象の人。マージ行が0の人も含める）で取り、その中に需要が空欄の人がいれば空欄にする。
  マージ行が0の人を外すと、使っていてマージの無い人が多い集まりほど費用が小さく出るため
- GitHub の値を持つ月は、人 × 月の表と同じ（PR の値は PR の列を書く状態の月、マージ行と
  マージ行あたりの費用は`ok`の月だけ。§27.8）。この Organization に成果が見えない人の数は、
  人 × 月の表で該当するかを判定する月だけ値を持つ（§27.7）
- この Organization に成果が見えない人の数は、集まりの数字を読む材料として人数だけを並べる。
  該当した人を、マージ行あたりの費用などの分子・分母から外さない（どこで使ったかは
  分からないので、外すと別の Organization の業務と決めたことになるため）
- GitHub の対象の人が0人の集まりは、GitHub の値（PR 数・PR の大きさ・lead time・マージ行・
  GitHub の対象の人の需要の合計・マージ行あたりの費用・この Organization に成果が見えない
  人の数）を空欄にする（対象の人がいないことと、成果が0件だったことを区別する）。github-summary の組織全体の行は、この場合も PR を0件と
  書く（§15.5 のまま）ので、組織全体の PR 数はこの場合だけ github-summary と一致しない
- 合計と中央値は、丸める前の値から出す（1人ずつ丸めて書いた表の値の和とは、末尾の桁が
  違うことがある）
- Claude Code が加えた行は、1人の大きな値に合計が引かれるため、中央値で持つ。
  `loc_median_of_users` は `code_requests > 0` の人の `loc_with_cc` から求める。全製品の
  回数が正でも、主製品の回数の合計が0か負の人は含めない。`code_users` が0か空欄のとき、
  または対象者の `loc_with_cc` が1人でも空欄のときは、中央値も空欄にする
- lead time の中央値は短い PR が多いと動きにくいので、遅い側（P90）を並べて持つ
- 人ごとの中央値は足し合わせられないので、lead time と PR の大きさは PR の集合から出す
- 前月比と3か月比（直近3か月の平均とその前の3か月の平均の比較）は、レポートで計算する
  （表には持たない）
- 人数の少ない集まりは1人の動きで大きく振れる。閾値で隠さず、人数を並べて出す

「使い方」の行（OTel 由来）は、次の規則で出す。値を持つのは、月の状態（§27.8 の
`otel_data`）が`ok`の月だけ。

- 使い方が見える人は、集まりの人のうち、次の3つを満たす人
  - OTel の件数の列に値がある（網羅率の状態が`ok`か`not_judged`。§27.4）
  - その月に spend で主製品のリクエストがある（`code_requests > 0`。§9.2）
  - OTel のリクエストが1件以上ある
- 主製品を使った人に限るのは、OTel のイベントが product を区別しないため。全製品に広げると、
  既定の分類で、同じ仕組みで動くほかの product だけを使う人の値が Claude Code の使い方として
  入る。両方を使う人の値は、ほかの product の分を含んだままになる（分けられない）。
  両方の人数が分かるときは `otel_users` が `code_users` 以下になる
- 届きが悪く除いた人は、集まりの人のうち、網羅率の状態が`low`・`missing`・`unknown`の人。
  主製品を使ったかは問わない
- 網羅率で除く人がいても、集まりの値を空欄にせず、残りの人で出す（ほかの列の「材料になる
  人の値が1人でも空欄なら空欄」を当てはめない）。OTel は届かない人が出ることを前提にした
  入力で、1人の欠けで集まりの値が消えると表が読めなくなるため。代わりに、数えた人数と
  除いた人数を並べて出す
- OTel の件数の列に値がある人の`code_requests`が1人でも空欄なら、使い方が見える人を決め
  られないので、その人数と、それを材料にする値を空欄にする（除いた人数は書く）
- 使い方が見える人が0人の集まりは、2つの人数だけを書き、ほかの値を空欄にする（対象の人が
  いないことと、0件だったことを区別する）
- 量の比は、集まりの件数の合計どうしで出す（人ごとの比の中央値にしない）。分子と分母を
  列に持てて、人 × 月の行から検算できるため。利用の多い人の使い方に引かれるので、人数で
  数える指標（自作のサブエージェントを使った人の数など）と並べて読む

### 27.6 段階

保留（Step 63）。段階は人を軸にした見方で、チームの変化を主に読む方針（§27.1）から外れる。
段階の区別に必要な OpenTelemetry の入力を持つ組織が増えたときに見直す。以下は着手するときの案。

1 人の 1 か月を次のどれかに分ける。ルールは`adoption.stages`に置き、既定は Step 63 で実データの
分布を見てから決める。1 つの合成スコアにはしない（何が効いて動いたかが読めず、閾値の置き方に
結論が引きずられる）。

- `未使用`: Claude Code の利用が無い
- `試用`: 利用が少ない
- `定着`: 継続して使い、Claude Code が加えた行がある
- `自律`: 自動承認・サブエージェント・スキルを使っている
- `高度`: `自律`に加えて、カスタムコマンド・MCP を使い、効率の指標が組織の上位にある
- `不明`: 網羅率の状態が`low`・`missing`・`unknown`（§27.4）

`自律`と`高度`の判定には OTel の列が要る。OTel を設定していない組織での扱いは Step 63 で決める。

組織の見せ方は、段階ごとの人数の月次推移と、前月からの遷移（上がった人・下がった人の数）。

### 27.7 管轄外の検知

この組織の GitHub Organization で開発するはずの人が、Claude Code を使っているのに、その
Organization に成果が見えない人 × 月に印を付ける。該当した人を母集団から外さない（表の行と、
集まりの値の材料に残す）。

- 判定する人: GitHub の対象の人（GitHub ID が login の人）
- 条件: その月の Claude Code が加えた行（code-analytics）が`adoption.outside_org_min_lines`
  （既定 1000）以上で、その人に帰属したコミット（§15.7）もマージ PR（§15.5）も0件
- 人 × 月の表に、該当するか（True / False）と、その月まで連続して該当した月数を出す。
  チーム × 月の表に、集まりの GitHub の対象の人のうち該当した人の数を出す（§27.5）。レポートは、
  人ごとの一覧の該当する月に印を付け、集まりの数値の表に人数の行を出す（§27.8）
- 判定できないときは空欄にする（該当なしと区別する）
  - GitHub の材料の状態が`ok`でない月（人 × 月の表でコミットの列が空欄になる月）
  - GitHub の収集が完了していない月（途中までの収集では、コミットも PR も0件と言い切れない）
  - Claude Code が加えた行が空欄の月
- GitHub ID が`none`（対象の Organization で開発しないと申告済み）と未記入の人は、判定せず
  空欄にする（GitHub の値の列と同じ扱い）。`none`の人に印を付けないのは、印が確かめる
  きっかけだから。確かめた結果は対応表の`なし`で表し、`なし`にした対応表が採用される月では
  印が付かず、GitHub の対象の人からも外れる。申告済みの人にも付けると、確かめ終えた人の印が
  毎月残り、確かめる相手が埋もれる。申告済みの人が使った量は、同じ行の需要と Claude Code が
  加えた行の列で読める
- 対応表は月ごとに、その月の分析が採用した members-info から読む（§27.5 の所属と同じ）。
  日付つきの members-info を残している組織では、`なし`にする前のファイルが採用される月の
  印は残る
- 連続して該当した月数は、暦で連続する月で数える。該当しない月は0、判定できない月は空欄。
  判定できない月・その人の行が無い月（シートを持たない月と、分析できずに飛ばした月）で
  途切れ、次に該当した月から1に戻る
- 1か月だけの該当にも印を付ける。マージが翌月になっただけのこともあるので、続いているかは
  連続して該当した月数で読む
- 行数の下限は、少し試しただけの月を拾わないための線。1以上の整数にする（0 だと、加えた
  行が0の人まで該当になる）
- Claude Code が加えた行が月の途中までの月は、下限に届いていないだけのことがある。
  レポートは、支出レポートが月の途中までの月の人数を途中の値として扱う（§27.8）
- OTel に依存しない
- 参考値。分かるのは「この Organization に成果が見えない」ことまでで、どこで使ったかは
  分からない。ローカルだけの作業・未マージ・別の Organization の正当な業務を区別できないので、
  人に確かめるきっかけとして扱う

### 27.8 表とレポート

開発責任者向けの出力は、人 × 月の表、チーム × 月の表、時系列を読む HTML の3ファイル。
出力条件、ファイル名と共有先は §6.2 を参照。

主製品と全製品の利用率（§27.5）は、人 × 月の表に回数、チーム × 月の表に人数を持ち、
レポートで割合を出す。

活用の時系列資料では、GitHub と OpenTelemetry を個別に設定できる。GitHub が未設定でも、
OpenTelemetry の設定に応じて行と図を表示する。

共通の規則:

- `adoption.enabled: false`が既定。有効にすると、正式分析のたびに分析した組織ごとに書く
  （1組織だけの実行でも書く。速報では書かない）。GitHub・OTel の無い組織でも書ける（該当の
  値の列が空欄になり、状態の列がその旨を示す）
- 対象月は正式分析の結果を使う。過去の月のうち、少なくとも1つのスペースに spend がある
  月を今の設定で分析し直す。生データ（月次ファイル・週次累積・github-cache・otel-cache）
  が正で、追記型の履歴ファイルを持たない。主製品の指定を変えると過去の月にも効くが、
  全製品の回数・人数・割合は変わらない
- 行にするのは、その月にシートを持つ人（§15.5 の対象者と同じ）。複数スペースの組織は人の層
  （§26.4）で合算する。対象月の回数は usage-summary の本人のアカウントの値から検算できる
  （§27.5）。GitHub の値を書くときは github-summary と一致する（対象の人が0人の集まりの
  扱いは §27.5）
- その月までに spend が無いスペースは開始前として分析に含めない。開始済みで対象月の
  spend が無いスペースに `--allow-missing-workspace` で利用ゼロを指定した場合は、
  そのスペースの分だけ全月で0回として合算する。どちらも専用の列や印は無い。
  `spend_complete` は分析したすべてのスペースが全月なら True になる
- 過去の月には利用ゼロの指定を引き継がない。その月を対象月とした分析が入力の欠けや
  不整合で止まったときだけ、その組織の両方の表から該当月を外し、1件通知する。
  過去の月の分析で出た警告は再掲しない。どのスペースにも spend が無い過去の月は分析の
  候補に入らず、この通知も出ない。GitHub・OTel の材料の扱いは変えない
- 飛ばした月を0で埋めない。月ごとの利用率は次に分析できた月から再び計算する。主製品の
  `code_users_3m` は、欠けた月が直前の2か月に入る間は空欄になる
- 横断サマリと活用資料の共有先は §6.2 を参照。

人 × 月の表の列（Step 62。行はメール昇順・月昇順）:

| 列 | 内容 |
|---|---|
| `email`・`month` | 人と月 |
| `seat` | その月のシート種別。複数スペースの人は、主を先頭に`+`でつなぐ |
| `department`・`team`・`role` | その月の分析が採用した members-info の値 |
| `spend_complete` | その月の spend が全月データか（分析した全 workspace が全月なら True） |
| `total_demand_usd`・`code_demand_usd`・`code_requests` | 全製品の需要・主製品の需要とリクエスト数（アカウントの和。確定できない値は空欄） |
| `loc_with_cc` | Claude Code が加えた行（アカウントの和）。code-analytics に行の無い人は0、LoC の列を持つファイルがどの workspace にも無い月は空欄 |
| `github_id` | GitHub ID の対応表の状態（`login`・`none`＝対象の Organization で開発しない・`unset`＝未記入）。GitHub 分析の無い組織は空欄 |
| `github_data` | その月の GitHub の材料の状態（下の表） |
| `github_cache_complete` | その月の GitHub の収集が完了したか（True / False）。False の月の値は部分的。キャッシュが無い月と GitHub 分析の無い組織は空欄 |
| `merged_pr_count`・`lead_time_median_hours` | その人が作成した PR の件数と、lead time の中央値 |
| `commit_count`・`lines_added_capped`・`large_commits` | その人に帰属したコミットの件数・上限つきの追加行・大きな変更の件数（§15.7） |
| `cost_per_merged_line_usd` | `code_demand_usd` ÷ `lines_added_capped`（分母が0・どちらかが空欄なら空欄） |
| `outside_org`・`outside_org_months` | この Organization に成果が見えない月か（True / False。判定できない月・判定しない人は空欄）と、その月まで連続して該当した月数（§27.7） |
| `otel_data` | その月の OTel の材料の状態（下の表） |
| `otel_coverage` | その人の網羅率の状態（§27.4 の`ok`・`low`・`missing`・`not_judged`・`unknown`）。`otel_data`が`ok`の月だけ値を持つ。spend にもキャッシュにも行の無い人は`not_judged` |
| `otel_active_days`・`otel_prompts`・`otel_custom_command_prompts` | 使った日数・指示の回数・自作のコマンドの指示（§27.5） |
| `otel_requests`・`otel_subagent_requests`・`otel_custom_subagent_requests`・`otel_skill_requests` | リクエストと、そのうちサブエージェント経由・自作のサブエージェント・スキルのもの |
| `otel_interactive_decisions`・`otel_interactive_decisions_asked`・`otel_mcp_decisions` | 確認の対象の判断・そのうち人が答えた判断・MCP の判断 |
| `total_requests` | 全製品のリクエスト数（アカウントの和。確定できなければ空欄。Step 81） |

`total_requests` は `code_requests` と同じく、整数なら小数点を付けず、端数があれば丸めずに
書く。使ったかどうかだけを残すと、スペースをまたぐ合計を usage-summary と照合できない。

`github_data`は月ごとに全員同じ値で、上から順に最初に当てはまるものにする。

| 値 | 意味 | GitHub の列 |
|---|---|---|
| `not_configured` | GitHub 分析を有効にしていない組織 | すべて空欄 |
| `no_cache` | その月のキャッシュが無い | すべて空欄 |
| `no_repository_list` | キャッシュに repository の一覧が無い | すべて空欄 |
| `no_commits` | キャッシュがコミットを持たない | PR の列だけ書く |
| `no_previous_month` | 直前の月のキャッシュが無いか、コミットを持たない | PR の列だけ書く |
| `ok` | 上のどれでもない | 書く |

- 直前の月のキャッシュが読めない月は、月をまたぐ重複（§15.7）を除けず行数が多く出るので、
  コミットの列を空欄にする。時系列に並べると、その月だけ多く見えるため。github-summary は
  1か月の値なので、同じ月でも値を書いて通知する（§15.7 のまま）。
  `github.commit_lookback_months`が0のときは、重複を除かない設定なのでこの扱いをしない
- 直前の月が読めれば、それより前の月が欠けていてもコミットの列を書く
- 収集が完了していない月も、状態は上の表で決める。値が部分的であることは
  `github_cache_complete`で読む（状態の列に重ねると、ほかの状態と同時に起きたときに
  部分的な値であることが読めなくなるため）
- GitHub の列は、`github_id`が`login`の人だけが値を持つ

`otel_data`も月ごとに全員同じ値で、上から順に最初に当てはまるものにする。`ok`のほかは、
`otel_coverage`と件数の列をすべて空欄にする（`otel_data`は、どの月も値を持つ）。状態が
付くのは、その月の分析が成り立って行を作る月。入力の欠けで分析できずに飛ばした過去の月は、
行そのものが無い（共通の規則）。

| 値 | 意味 |
|---|---|
| `not_configured` | OTel を設定していない組織 |
| `spend_unconfirmed` | 始まっている workspace のどれかで、その月の spend が無いか、全月と確かめられない（§27.4） |
| `no_cache` | その月のキャッシュのファイルが無い |
| `unreadable` | その月のキャッシュのファイルはあるが、読めない（形や語彙の不正、取得元の表か組織 UUID が今の設定と違う。§7.7） |
| `ok` | 上のどれでもない |

- 順は doctor の検査（§27.4）と同じで、spend を先に見る。支出レポートが月の途中までの
  月は、全月の分母と確かめられないので、キャッシュがあっても`spend_unconfirmed`になる
- `spend_complete`が True の月でも、`spend_unconfirmed`になることがある。単日の日付の
  命名の spend は、分析では全月として扱うが、期間を確かめられないので網羅率を判定しない
  （§27.4）。spend の無い workspace に利用ゼロを指定した月も同じ（共通の規則）
- 件数の列は、`otel_data`が`ok`で、`otel_coverage`が`ok`か`not_judged`の人だけが値を持つ。
  値を持つ人のうち、キャッシュにイベントの無い人は0にする（`not_judged`の人の値はそのまま
  使う。§27.4）。イベントが無くても、`missing`の人は空欄のまま
- `otel_coverage`の列を持つのは、空欄の理由を人ごとに読めるようにするため。比は持たない
  （doctor が、比の小さい人を例として示す）

チーム × 月の表の列（Step 72。行は種別（組織全体・部署・チームの順）・名前・月の昇順）:

| 列 | 内容 |
|---|---|
| `scope`・`name`・`month` | 種別（`organization`・`department`・`team`）と名前（組織全体は空欄）と月 |
| `spend_complete`・`github_data`・`github_cache_complete` | 人 × 月の表と同じ |
| `seat_holders`・`code_users`・`code_users_3m` | シートを持つ人・その月に主製品を使った人・3か月続けて主製品を使った人の数 |
| `code_demand_usd`・`code_demand_median_usd` | 主製品の需要の合計と、シートを持つ人の中央値 |
| `loc_median_of_users` | `code_users` に数えた人の `loc_with_cc`（Claude Code が加えた行）の中央値（§27.5） |
| `github_people` | GitHub ID が login の人の数 |
| `merged_pr_count`・`pr_additions_median` | PR の件数と、1つの PR の追加行の中央値 |
| `lead_time_median_hours`・`lead_time_p90_hours` | lead time の中央値と P90 |
| `lines_added_capped` | 上限つきの追加行の合計 |
| `code_demand_usd_of_github_people`・`cost_per_merged_line_usd` | GitHub ID が login の人の需要の合計と、それ ÷ マージ行の合計 |
| `outside_org_people` | GitHub ID が login の人のうち、人 × 月の表の`outside_org`が True の人の数（login の人に空欄の人が1人でもいれば空欄） |
| `otel_data` | 人 × 月の表と同じ |
| `otel_users`・`otel_excluded_people` | 使い方が見える人の数と、届きが悪く除いた人の数（§27.5） |
| `otel_active_days_median`・`otel_prompts_median` | 使い方が見える人の、使った日数と指示の回数の中央値 |
| `otel_prompts`・`otel_requests`・`otel_subagent_requests` | 使い方が見える人の、指示の回数・リクエスト・サブエージェント経由のリクエストの合計 |
| `otel_interactive_decisions`・`otel_interactive_decisions_asked` | 使い方が見える人の、確認の対象の判断と、そのうち人が答えた判断の合計 |
| `otel_custom_subagent_users`・`otel_skill_users`・`otel_mcp_users`・`otel_custom_command_users` | 使い方が見える人のうち、自作のサブエージェントのリクエスト・スキルのリクエスト・MCP の判断・自作のコマンドの指示が、その月に1件以上ある人の数 |
| `any_product_users` | その月にどれかの製品を使った人の数（整数。1人でも `total_requests` が空欄なら空欄。Step 81） |

2つの表とも、管轄外の検知（`outside_org`で始まる列）、OTel（`otel_`で始まる列）の順に
追加した列の後ろに、Step 81 の列を1つずつ足す。既存の列の位置を保ち、GitHub・OTel の
設定によらず同じ列を出す。チーム × 月の表に割合の列は持たない。

レポート（Step 65。管轄外の検知の印と行は Step 64）:

- 入力は人 × 月の表とチーム × 月の表の行だけにする。数値は CSV に書く字句（丸めた後の値）
  から計算し、集まりの値を人の行から集計し直さない（レポートの値を2つの表から検算できる
  ようにするため）
- 並びは上から、最新の月の要約 → 組織全体 → チームごと → 部署ごと → 人ごとの一覧（参考）→
  人ごとの散布図（参考）→ 指標の読み方。冒頭に各節へのページ内のリンクを置く
- 利用率の説明は「指標の読み方」にまとめ、冒頭や OTel の説明では繰り返さない。その月に
  シートを持つ人のうち、支出レポートで対象製品のリクエスト数の合計が正の人を数える。
  全製品には主製品も含め、併用しても1人とする。合計が分からない人がいれば、その合計を
  使う割合は「—」になる
- 利用人数・利用率・需要の「Claude Code」は設定した主製品（`product_policy.primary`）を
  指すと注記する。各人の「Claude Code が加えた行」は主製品の指定によらず code-analytics
  の値を使い、集まりの中央値は主製品を使った人だけで取る
- 月の軸は、表の最初の月から最新の月までの暦の月を、間を空けずに並べる（古い月を省かない）。
  その間に組織全体の行が無い月は値なしの月として並べ、冒頭にその月を書く。特定の部署や
  チームだけに行が無い月は、その集まりだけ値なしにする。年は最初の月と各年の1月に添える
- 最新の月の要約: 組織全体の行の、主製品を使った人の数（シートを持つ人の数を並べる）・
  需要の合計・マージ行の合計・マージ行あたりの費用と、それぞれの前月比
- 組織全体: 月ごとの推移（1つの図に1つの指標の折れ線。主製品を使った人の数・需要の合計・
  Claude Code が加えた行の中央値・マージ行の合計・PR 数・マージ行あたりの費用）と、
  指標 × 月の数値の表
- チームごと・部署ごと: 集まりの一覧と、集まりごとの指標 × 月の数値の表。集まりの並びは
  最新の月の人数の多い順（同数は名前の順。最新の月に行の無い集まりは後ろ）。チーム・部署の
  行が無い組織では、その節を出さない
- 指標 × 月の数値の表は、下の表の15指標を行、月を列にし、前月比・3か月比・推移の小さな線を
  添える。OTel を設定した組織では、その下に OTel の11指標を並べる（この節の末尾）
- 集まりの一覧は、1行が1つの集まり（先頭は組織全体）で、下の表の「一覧」が○の指標に
  ついて、最新の月の値・前月比・3か月比・推移の小さな線を並べる。名前に最新の月の人数を
  添え（最新の月に行の無い集まりは値なし）、名前から、その集まりの数値の表へ移れる（組織
  全体を含む）。月の軸が6か月に満たない組織では、一覧に3か月比を書かない（数値の表の
  3か月比の列は残す）
- 利用率の指標名は、数値の表・集まりの一覧・指標の読み方など、レポート全体で下の表に
  そろえる。「どれかの製品を使った人の割合」は「Claude Code を使った人の割合」に続けて
  置く。数値の表では直下、チーム・部署の一覧では右隣とする（先頭の組織全体も同じ）。
  3か月連続の利用率の値は数値の表だけに載せる

| 指標 | 出し方（チーム × 月の表の列） | 変化 | 一覧 | 途中の値になる月 |
|---|---|---|---|---|
| シートを持つ人 | `seat_holders` | 差 | | なし |
| Claude Code を使った人の割合 | `code_users` ÷ `seat_holders` | 差 | ○ | 支出 |
| どれかの製品を使った人の割合 | `any_product_users` ÷ `seat_holders` | 差 | ○ | 支出 |
| 3 か月続けて Claude Code を使った人の割合 | `code_users_3m` ÷ `seat_holders` | 差 | | 支出 |
| 需要 / 人 | `code_demand_usd` ÷ `seat_holders` | 比 | ○ | 支出 |
| 需要の中央値 | `code_demand_median_usd` | 比 | | 支出 |
| Claude Code が加えた行の中央値 | `loc_median_of_users` | 比 | ○ | 支出 |
| GitHub の対象 | `github_people` | 差 | | なし |
| うち成果が見えない人 | `outside_org_people` | 差 | | 支出 |
| マージ行 / 人 | `lines_added_capped` ÷ `github_people` | 比 | ○ | GitHub |
| PR / 人 | `merged_pr_count` ÷ `github_people` | 比 | ○ | GitHub |
| PR の大きさ | `pr_additions_median` | 比 | | GitHub |
| lead time の中央値 | `lead_time_median_hours` | 比 | ○ | GitHub |
| lead time の P90 | `lead_time_p90_hours` | 比 | | GitHub |
| マージ行あたりの費用 | `cost_per_merged_line_usd` | 比 | ○ | 支出・GitHub |

- 量は1人あたりで出す（人数の増減の影響を除くため）。割り算は、分子か分母が空欄のとき・
  分母が0のときは値なし
- 「どれかの製品を使った人の割合」の書式・変化・途中の値の印・推移の線は、
  「Claude Code を使った人の割合」と同じ規則に従う
- 前月比は最新の月とその前の月、3か月比は直近3か月の平均とその前の3か月の平均で比べる。
  「差」は引き算（割合はポイント）、「比」は新しい方 ÷ 古い方 − 1。材料の値が1つでも
  無いとき・「比」で古い方が0のとき・材料に途中の値があるときは出さない
- 変化の数字に、増減の良し悪しを表す色を付けない（参考値で、良し悪しを断定しないため）
- 負の値は、図と色の段では0の位置に置く（数値の表と title 属性の値は変えない）
- 途中の値: 支出レポートが月の途中までの月（`spend_complete`が False）と、GitHub の収集が
  完了していない月（`github_cache_complete`が False）の値は、途中までの値として扱う。
  どの指標がどちらの月で途中の値になるかは上の表のとおり。
  「3 か月続けて Claude Code を使った人の割合」は、その月を含む3か月のどれかで支出レポートが
  月の途中までなら、途中の値として扱う。月の見出し・図の月のラベル・要約と一覧の最新の値・
  散布図の見出しの月に印を付け（前者は`＊`、後者は`†`）、冒頭に印の意味を書く
- GitHub 分析の無い組織（どの行も`github_data`が`not_configured`）では、GitHub の指標（上の
  表の「GitHub の対象」以下）の要約・図・表の行・一覧の列と、人ごとの一覧のマージ行・
  散布図・管轄外の検知の印の凡例と読み方を出さず、冒頭にその旨を書く。上の15指標のうち、
  数値の表には先頭の7指標、一覧にはそのうちの4指標が残る
- 人ごとの一覧（参考）: 人 × 月の色の濃淡で、需要・Claude Code が加えた行・マージ行を並べる。
  並びは部署とメールの順（部署は、その人の最後の月の行の値。未記入は末尾）で、量の多い順に
  しない。色は5段で、境目は固定の値にする（需要は0より大・50・200・1,000・3,000 USD、
  Claude Code が加えた行は1・100・1,000・10,000・100,000、マージ行は1・100・1,000・5,000・
  20,000）。色の段は見た目の区切りで、載せる行や数え方を変えないので、設定には置かない。
  0・値なし・GitHub ID が login でない人・その月にシートを持たない人・行の無い月は、
  色の段と別の見た目にする（行の無い月を、シートを持たない月と同じ見た目にしない）。
  セルの値は title 属性で読める
- 管轄外の検知（§27.7）の印: 人ごとの一覧のマージ行の枠で、人 × 月の表の`outside_org`が
  True の月のセルに「!」を置き、title 属性に Claude Code が加えた行と連続して該当した月数を
  添える。凡例と指標の読み方に印の意味を書く。印に、良し悪しを表す色を付けない。行数の
  下限の値はレポートに書かない（入力を2つの表の行だけに保つため）。うち成果が見えない人の
  行は、Claude Code が加えた行から決まるので、支出レポートが月の途中までの月は途中の値として
  扱う（Claude Code が加えた行の中央値と同じ）。GitHub の収集が完了していない月は値を
  持たない。集まりの一覧と散布図には足さない
- 人ごとの散布図（参考）: 最新の月の、Claude Code が加えた行 × マージ行と、需要 × マージ行
  （両対数。0 も置ける目盛り）。点は、その図の横軸とマージ行の両方に値のある人
- 過去の月の所属は、その月の分析が採用した members-info によることを注記する
- HTML は1ファイルで完結し、外部通信・JavaScript・折りたたみを使わず、出力にコメントを
  残さない。メールはローカル部のみ。明るい配色と暗い配色の両方で読める（閲覧する環境の
  設定に従う）。一覧や数値の表が幅に収まらないときは、表の枠の中で横にスクロールする

OTel の指標（Step 71）。指標 × 月の数値の表で、上の15指標の下に、区切りを入れて並べる。
成果の指標と同じ表の同じ月の列に置き、成果が動いた月の使い方を縦に読めるようにする
（§27.1）。

| 指標 | 出し方（チーム × 月の表の列） | 変化 |
|---|---|---|
| 使い方が見える人 | `otel_users` | 差 |
| 届きが悪く除いた人 | `otel_excluded_people` | 差 |
| 使った日数（中央値） | `otel_active_days_median` | 比 |
| 指示の回数（中央値） | `otel_prompts_median` | 比 |
| 1回の指示あたりのリクエスト | `otel_requests` ÷ `otel_prompts` | 比 |
| その場で確認した割合 | `otel_interactive_decisions_asked` ÷ `otel_interactive_decisions` | 差 |
| サブエージェント経由の割合 | `otel_subagent_requests` ÷ `otel_requests` | 差 |
| 自作のサブエージェントを使った人の割合 | `otel_custom_subagent_users` ÷ `otel_users` | 差 |
| スキルを使った人の割合 | `otel_skill_users` ÷ `otel_users` | 差 |
| MCP を使った人の割合 | `otel_mcp_users` ÷ `otel_users` | 差 |
| 自作のコマンドを使った人の割合 | `otel_custom_command_users` ÷ `otel_users` | 差 |

- 割り算・前月比・3か月比の規則は、15指標と同じ。途中の値にはならない（値を持つのは、
  spend が全月と確かめられる月だけ。§27.4）。その場で確認した割合は、値もポイントの差も
  小数1桁で書く
- 組織全体の推移の図に3つ足す（その場で確認した割合・サブエージェント経由の割合・自作の
  サブエージェントを使った人の割合）
- 集まりの一覧・最新の月の要約・人ごとの一覧・散布図には足さない。集まりの一覧に11指標を
  足すと横に収まらなくなる。人ごとの値は参考で、OTel の値は集まりの単位で読む（§27.1）
- 指標の読み方で「使い方が見える人」は主製品を使った人に限ると明記する。各指標の意味と、
  ほかの product の利用も含むこと（§27.5）、量の比は利用の多い人の使い方に引かれること、
  キャッシュの無い月と spend が全月と確かめられない月は値が無いことを書く
- OTel を設定していない組織（どの行も`otel_data`が`not_configured`）では、OTel の指標の
  行・図・読み方を出さない
- 月の状態や、空欄にした理由は、レポートに書かない（2つの表の`otel_data`・`otel_coverage`で
  読める。実行時の通知は §27.4）

### 27.9 保存しないもの

§7.7 の「保存しない」に加えて、§27 の成果物にも次を書かない。

- プロンプト・応答・ツールの引数・コマンド
- リポジトリ名・owner 名・ファイルパス
- スキル・エージェント・MCP・コマンドの名前
- 他組織の情報

### 27.10 後続

- 同じ人たちの変化を組織をまたいで読む資料は §28 を参照。§27 の表の粒度・対象者と
  リポジトリ名を持たない規則はそのままにする。
- Claude Code の行数が月途中までの月の目印は [BACKLOG](../BACKLOG.md) を参照。
- 共著の印は見送り。理由は §18 の Step 74 を参照。
- 作成数とマージ数の比較の制約は §27.1 を参照。
- レビューの往復回数と最初のレビューまでの時間には、PR のレビューの記録が必要。
- モデルの割合、稼働日、利用開始月別の推移、週次集計は現在の表示の範囲外。
- コミット SHA による結合にはイベントと GitHub の共通の識別子が必要。現在は月ごとの集計を並べる。
- 別形式の表と日次メトリクスは取得対象外。収集側に依存する追加属性（リポジトリや入口など）は
  活用資料の指標に含めない。網羅率の対象製品の設定は全組織・全月に適用する。

## 28. 組織をまたいだ活用の分析

チームに人が加わった月は、仕事の進め方が変わらなくても合計が増える。そこで、今のチームの
同じ人たちについて、使う量と GitHub に現れる仕事の変化を追う。まず、ほかのチームにも
広げられるやり方を聞きに行く先を選ぶ。次に、使い方や仕事の流れで困っている所を探す。
GitHub に現れにくい仕事にも、何を作り、どこで使っているかを聞く欄を設ける。

- [実行と共有範囲](#281-実行と共有範囲)・[設定](#282-設定)・[材料](#283-材料と照合)
- [期間と対象者](#284-期間と対象者)・[欠け](#285-欠けと途中の値)・[チームの数値](#286-チームの数値)
- [月の動き](#287-月の動きと見渡し)・[組織](#288-組織の見渡し)・[ほかの集まりと使い方](#289-ほかの集まりと使い方)
- [先月との差と参考](#2810-先月との差と参考)・[数値のファイル](#2811-数値のファイル)・[画面](#2812-画面)
- [文章の形](#2813-文章のファイル)・[文章の照合と再出力](#2814-文章の照合と再出力)・[月初の準備と書き方](#2815-月初の準備と書き方)

### 28.1 実行と共有範囲

`seat-analyzer cross-org --month YYYY-MM` で §6.2 の3ファイルを作る。
対象は正式分析で `--org` を省いたときの全組織。1組織でも実行でき、入力・出力・差分設定と
相対パスの基準は正式分析と共通とする。

- 月の途中の入力や一部の組織だけで画面を上書きしないよう、月を必須とし、組織の絞り込みと
  速報を受け付けない。コマンドの明示だけで有効にし、`adoption.enabled` に依存しない
- 文章の修正で組織別の資料まで作り直さずに済むよう、`analyze` から独立させる。
  §27 の CSV には支出の記録より古い月や PR ごとの値がないため、入力と設定から計算する
- 出力は `summary/` 直下だけ。全組織を見られる運用者本人が読み、組織名、部署・チーム名、
  金額を載せる。担当者向けの資料や考察、シート判定、人事評価、順位付けに使わない
- 新たな取得・外部通信・メール送信をせず、`discuss` や言語モデルを呼ばない。
  GitHub は保存済みのメタデータだけを使い、PR の題名・本文、レビュー本文、コード、
  プロンプト・応答の本文を読まない
- 3ファイルには個人名、メールとそのローカル部、login、個人を追える識別子、入力のパス、
  GitHub の owner・リポジトリ名・PR 番号・コミットの識別子、§27.9 の本文・引数・
  ツール等の名前を載せない。個人のページを作らず、1人の動きを述べる文も載せない。
  端末では、この資料の注意と、分析できなかった月の理由・エラーを、入力の修正箇所が分かるよう
  名前や場所を伏せずに出す。正式分析の警告は繰り返さない
- 成功は終了コード0。引数の不足・未対応のオプションは2。対象月の値・設定の誤り、
  §28.5 の停止条件、対象組織が残らない場合、入出力の失敗は1。文章の扱いは §28.14 に従う
- 画面を先に書き、組み立てに失敗したときは前に書いた画面と数値のファイルを残す

### 28.2 設定

§21 の `organizations.<組織名>.cross_org` に次の2つを置く。記録の古さから導入時期は
分からないため、組織ごとに指定し、毎月動かさない。年月は `"YYYY-MM"` とする。

| 指定 | 省略時 | 意味 |
|---|---|---|
| `early` | `[]` | 早い時期の初月と末月を含む2要素の配列。連続する2か月以上。空なら比較しない |
| `rollout` | `""` | 本格導入の月。空なら使う量の起点は記録の初月。早い時期との前後は問わない |

全組織に共通の設定は最上位の `cross_org` に置く。次が同梱する既定値である。

```yaml
cross_org:
  roles: ["エンジニア", "QA"]
  cowork_products: ["Cowork"]
  holidays: []
  min_people: 3
  min_early_prs: 1
  change_rate: 0.20
  check_rates: [0.10, 0.30]
  min_pr_change: 1
  min_line_change: 100
  min_request_change: 1000
  step_ratio: 1.3
  quick_minutes: 10
  slow_min_prs: 30
  slow_ratio: 2.0
  slow_without_one_ratio: 1.5
  min_cowork_change: 3
  depth_breaks: [1000, 10000, 30000]
```

- `roles` は前後の空白を除いた職種名、`cowork_products` は旧名も含められる製品名の一覧。
  どちらも空でない名前を重複なく1つ以上。製品名は §9.1 と同じ照合で、横断分析の実行時に
  主製品との重なりを拒む
- `holidays` は全組織に共通の平日の休み（祝日、振替休日、会社の休業日）。
  `"YYYY-MM-DD"` で実在する日を重複なく並べ、月〜金から除く。平日の指定がない年は
  平日だけで計算し、その年と営業日補正が暫定であることを通知と画面に示す。
  営業日数を数える月の平日がすべて休みなら停止する
- `min_people` は3以上で、集まりの人数、主表で比べる人数、OpenTelemetry（OTel）の
  月別・直近の有効人数、散布図の点数の下限に使う。白抜きと相関には別の決まりを使う
- 人数・件数・行数・回数・分数は正の整数。`depth_breaks` は昇順に異なる正の整数3つで、
  2番目は割合にも使う。`check_rates` は正の2値で、低い方、`change_rate`、高い方の順に
  厳密に大きくする。倍率は1超、`slow_without_one_ratio` は `slow_ratio` 以下とする
- 数値は有限とし、真偽値を受け付けない。差分設定では未知のキー、型・値の誤りを拒み、
  一覧は全体を置き換える。以降の数は既定値で示し、画面の説明には適用値を使う

### 28.3 材料と照合

対象月までの支出のある月は、その月を対象とした分析と人 × 月の材料作りを §27.8 と共有する。
過去の所属や当時の対応表で数えた PR と行は使わない。

- 席は各スペースで月末に最も近いメンバー一覧を使う。どれかで Standard か Premium の人を
  在席者とし、同じ組織で前後の空白を除き小文字にそろえたメールが同じなら1人とする。
  組織をまたいで人を結び付けない。スペースは最初の支出から含める
- 全製品と製品別の回数、出力トークン、換算需要は、その月の分析が選んだ同じ支出の明細を
  読み、組織サービス分を除いて各スペースの本人の分を1度ずつ足す。需要の基準 `cost_basis`
  を使わないので、分析結果や既存の利用特徴量の形は変えずに同じ明細を読み直せる
- 製品の照合と回数が確定する条件は §9・§27.5 と共通。使う量は主製品の回数で、
  「Claude Code」が指す `product_policy.primary` の内容を読み方に書く。Cowork は
  `cowork_products` に一致する明細の和。集計する人の範囲は次のとおり

| 対象 | 明細を使う人 |
|---|---|
| §28.4 の比べる人の使う量 | 固定した本人。各月の席を問わない |
| 組織の1席あたりの回数・人数・深さ・継続、ほかの集まりの利用 | その月の在席者 |
| 換算需要と出力の量 | 席を問わず全利用者。横断サマリの「API 換算需要」と同じ範囲 |

- 出力の量は全製品の `completion_tokens`、換算需要は全製品のトークンの API 換算額（USD）。
  過去の月も実行時の設定単価で計算し、§7.1 のキャッシュ内訳があれば4列に各単価を、
  なければ `prompt_tokens` 全量に入力単価を適用する。横断サマリが `net_spend` を使う場合、
  集計する人の範囲が同じでも金額は異なりうる
- 部署・チーム・職種と GitHub ID には、対象月の組織直下の members-info を全月に使う。
  日付つきは月末以前の最新、なければ最古を警告付きで使い、日付つきがなければ固定名を使う。
  過去の月の対応表は読まない。login を推定せず、控えにある取得時の login と照合する
- GitHub の対象者は対象月の在席者で固定する。支出のない月も含め、数える月のリポジトリ一覧を使う。
  PR とコミットの帰属は §15.5〜15.7 に従う。早い時期から対象月までと、
  各指標・重複除外に要る月の控えは、組織・月ごとに1実行で1度だけ読む
- 件数・時間・大きさ・新旧には同じ対象 PR を使う。新旧は組織内でリポジトリ名の
  大文字小文字を区別せず照合し、名前も代わりの識別子も保存しない。§27 の材料は変えない
- コミットは作成者で絞る前の全対象 PR から作者に帰属させ、Bot の PR に入った人の変更も含む。
  「マージした行」は大きな変更を除く `lines_added_capped` で、PR の追加行、Claude Code で
  受け入れた行とは区別する

月別の材料は分析・検査と §27 の上、横断の計算はその上、出力の下に置く（§5.3）。
表示側には集計結果だけを渡し、節ごとに分析を繰り返さない。

### 28.4 期間と対象者

暦月で決め、欠月を飛ばして期間を広げない。

| 呼び方 | 月の取り方 |
|---|---|
| 早い時期 | `early` の固定期間。導入前とは限らない |
| 直近3か月 | 対象月の2か月前〜対象月 |
| 記録の初月 | 全月の明細がそろい、在席者の誰かの全製品の合計回数が初めて正になる月 |
| 使う量の起点 | 記録の初月と本格導入月の遅い方。導入月の指定がなければ記録の初月 |
| 前の3か月 | 対象月の5か月前〜3か月前から、使う量の起点より前を除いた期間 |
| 使う量の最初の値 | 起点が前の期間の先頭より早いときだけ、起点から3か月。前と一部重なってもよい |
| 前月の判定用 | 対象月の3か月前〜1か月前。早い時期も人も今のまま |

起点が決まらないときや前が空のときは、前と使う量の最初の欄は「—」。組織の継続だけは
前も暦どおりの3か月を使う（§28.8）。直近は導入月で切らない。
早い時期の末月が直近の初月より前の場合だけ比べる。前月の判定にも同じ条件を当てる。

たとえば記録の初月が 2025-02、本格導入が 2025-05 なら起点は5月になる。

- 対象月が 2025-09 なら前は5〜6月、直近は7〜9月。起点と前の先頭が同じなので
  最初の値は出さない。線は5月から描き、▼の基準には5〜7月を使う
- 対象月が 2025-12 なら前は7〜9月、直近は10〜12月。7月が重なっても最初の値は5〜7月を使う

集まりは対象月の在席者から次の順で作り、最後に3人未満の集まりを除く。

1. チームの記入があればそのチーム。所属者にチームの記入が1人もない部署は部署でまとめる。
   未記入者だけを集めたり、小さなチームを除いた後で部署に戻したりしない
2. 組織内の全員で両方の記入がなければ「組織全体」を1つの集まりとする
3. 兼務は §27.5 と同じく半角・全角のセミコロンで分け、空白と空要素を除く。
   各所属に1回ずつ入れ、按分しない。組織では所属未記入者を含めて各人を1回だけ数える

参照 `ref` は集まりなら `[組織名, 種別, 名前]`、組織なら `[組織名]`。
種別は §27.8 の `team`・`department`・`organization`、組織全体の名前は空文字とする。
同じ組織で同じ種別・同じ名前なら1つにまとめる。

比べる人は次のすべてを満たす人。利用の多寡、管轄外の印、OTel の有無では外さない。

- 対象月の職種が `roles` のどれかと前後の空白を除いて完全一致し、有効な GitHub ID がある
- 直近の暦の3か月すべてに席がある。スペースの移動は退席にしない
- 早い時期の最初の2か月を合わせ、本人が作成しマージされた PR が `min_early_prs` 件以上ある

異動者の昔の値も今の所属に入れる。比べる人が3人以上で PR を判定できる集まりを主表に、
残りを §28.9 の表に1度だけ載せる。組織の開発職の PR にも同じ条件を使う。
§28.9 の各行と §28.8 の開発職の PR 欄で、比較できない理由を同じ言葉で示す。
2つ以上当てはまるときは、次の並びで先に当てはまった1つだけを出す。

- 「GitHub の設定がない」「職種か GitHub ID の記入がない」「早い時期の指定がない」
- 「早い時期と直近が重なる」「材料が足りない（該当年月と材料）」
- 人数まで求められたときは「比べられる人が3人未満（今は n 人）」

「記入がない」は、職種と GitHub ID（「なし」を含む）の両方を記入した人が、
集まりに1人もいないときとする。

### 28.5 欠けと途中の値

観測できた0と、材料不足・対象外・分母0を区別する。値なしは理由を残し、画面では「—」、
図では点を置かず線を切る。影響する組織・月・欄と必要な入力を知らせる。

| 条件 | 扱い |
|---|---|
| 対象月の支出がまだない、月の途中まで、全月と確認できない | その組織を外して知らせる。分析しないので、その組織のほかの入力の誤りでは止めない。支出のファイル名から月や採用するファイルを決められないときは、外すかを決められないので止める |
| 対象月の正式分析が止まる入力の誤り | 原因のファイルの月を問わず、同じく停止する。メンバー一覧が1つもない、対象月に開始済みの一部のスペースだけ支出がない場合を含む。V2 のシートの判定は行わず、その判定でだけ見つかる誤りでは止めない |
| 過去の月に限り、支出がない、月の途中まで、全月と確認できない、その月を対象にした分析が成立しない | その月の在席・利用に依存する値を出さずに知らせる。分析が成立しない月は §27.8 と同じく飛ばす。GitHub は独立に扱う |
| GitHub 未設定 | 控え・対応表を読まず、利用の値は残す |
| 控えなし、リポジトリ一覧なし、収集未完了 | その月の PR と行は値なし。収集済みの一部だけを使わない |
| 完了した控えと一覧はあるがコミットがない（形式 1） | 行だけ値なし。PR の件数、時間、大きさ、新旧は使える |
| 使う月の GitHub の控えの破損と組織・月の取り違え、対象月の対応表の誤り（email や login の重複など） | 停止する |
| OTel 未設定、控えが読めない | §28.9 の使い方だけに影響する。未設定なら読み取りも警告もせず、読めない控えは通知する |

- 支出の全月は §27.4 と同じく開始済みの全スペースで暦月全体か月だけの命名。単日名では
  確認できない。利用ゼロを指定して欠月を埋める方法は設けない
- 席は月末から離れた一覧でも数える。採用した一覧がその月のものでも月末の後7日以内でも
  なければ、組織・スペース、集計する月と一覧の年月日（月だけなら年月）を `issues` と
  画面の注意に示す。日付の判定は既存の検査と共通にする
- 全月の明細がそろえば本人の該当行がない月は0回。たとえば比べる人の前の3か月が
  300回・行なし・600回なら月平均は300回。席の一覧になくても明細の利用を含める。
  明細自体が欠ければ月平均は出さない。製品名や数値の欠けでは確定できない指標だけを空ける。
  出力トークンの欠けは出力量と換算需要、入力トークンだけの欠けは換算需要に影響する
- PR の判定には早い時期と直近の全月の控え、対象者の選出には直近全月の在席の確認が要る。
  各期間は原則として全月・全員の値を使う。前だけが欠けても早い時期と直近は比べる
- §15.7 の重複除外が有効で直前の控えがないかコミットを持たなければ、行だけ値なし
  （§27.8 の `no_previous_month`）。直前の収集が途中でも保存分は使い、さらに前の欠けも
  含めて除き切れない可能性を示す。月数0なら直前を求めない。形式 2 の PR 0件は
  コミットを持つ扱い。コミットが250件を超える PR は保存分の集計と知らせる。
  取り直しても変わらない知らせがほかの注意を埋めないよう、該当する月を添えて
  組織ごとに1件にまとめる
- 行の月平均は数えられる月だけを全員に使い、使った月と外した月を示す。使える月が
  なければ値と判定を出さない。回数1回あたりの行は同じ月の回数だけを分母にする。
  散布図の月は §28.10 に従う
- 行だけに関わる知らせは、主表に載る集まりのある組織だけに出す

### 28.6 チームの数値

期間の月平均と増減

PR とマージした行は早い時期 → 前 → 直近、使う量は最初の値 → 前 → 直近で示す。
人ごとの合計をその期間の採用月数で割り、その月平均の中央値と算術平均を取る。
偶数人の中央は中央2値の平均。中央値の人は期間で変わりうる。営業日補正はしない。

- PR と行は早い時期、使う量は前の期間を直近と比べる。人ごとに比較元の合計を `A`、
  月数を `m`、直近の合計を `B`、月数を `n` とする。下限は PR が月1件（`min_pr_change`）、
  行が月100行（`min_line_change`）、使う量が月1,000回（`min_request_change`）
- 月平均の差がちょうど境目にある例を正しく数えるため、割る前に次の共通の判定を使う。
  割合は `change_rate` または試す `check_rates` の値で、0.2なら5分の1として扱い、
  2進の小数の誤差を持ち込まない

  ```text
  差 = B × m − A × n
  境目 = max(A × n × 割合, 下限 × m × n)
  増は 差 ≥ 境目、減は −差 ≥ 境目、残りは小幅
  ```

- PR と行は別々に、増が過半数なら「増えた人が多い」、減が過半数なら「減った人が多い」、
  残りは「人によって分かれている」とする。後者の説明は「増えた人も減った人も、半分を超えない」
- 使う量が増えた人を PR の増・小幅・減ごとに数える。前と直近の利用を比べられなければ
  値なし。執筆用の人数は §28.11 にまとめる

判定の確かさ

対象者を選び直さず、次を1条件ずつ変えて判定し直す。人数の下限は元の集まりだけに使う。

1. 同じ1人を両期間から外す。全員について試し、変われば「1人で変わる」
2. 早い時期か直近の採用月をひと月ずつ外す。変われば「ひと月で変わる」に該当年月をすべて
   昇順で添える。片方が空になる試行はできない
3. 下限を保ち、割合だけを `check_rates` の各値に変える。変われば「増減の目安で変わる」

3つの試し方をすべて試せ、どれでも変わらないときだけ「確か」とする。それ以外は
変わる条件を上の順で並べ、続けて「ひと月では試せない」など試せない条件を示す。
誰を外したかは示さず、試せないものは並び順でも「確か」に含めない。

PR ごとの値

- 比べる人の各期間の PR をまとめ、作成からマージまでの時間（UTC、Draft を含む）の
  中央値と遅い1割の境目（P90）、`quick_minutes` 分以内の件数 ÷ 全件数、追加行の中央値を
  求める。百分位は昇順の先頭を0として `(件数 − 1) × 割合` の前後を線形補間する。
  0件なら件数だけが0になる
- もとからのリポジトリは、その集まりの比べる人が早い時期に PR を出した所に限る。
  その集合だけでも3期間のマージ時間の中央値と件数を求める。主表の時間と並びには全対象 PR を使う
- 全 PR の月あたり件数を早い時期 `A`、直近 `Z`、直近のうち集合にない分を `N` とする。
  「同じ所での伸び」は `(Z − N) ÷ A`。増えた分の新しいリポジトリの割合は `Z > A` のときだけ
  `N ÷ (Z − A)`。もとからの分が減れば100%を超えるので上限を付けない
- 遅い側が延びたかは並び順だけに使う。早い時期と直近がそれぞれ `slow_min_prs` 件以上で、
  直近の P90 が早い時期の `slow_ratio` 倍以上、同じ1人を両期間から外した全通りでも
  `slow_without_one_ratio` 倍以上なら該当。件数は外す前だけで確かめる。件数が足りない
  ときと、比が出ないときは判定不能とする（件数が少ないことは、延びていない根拠に
  ならない）。1人を外したどれかで倍率を下回れば、ほかに比が出ない人がいても該当しない

「最も使う1人」は使う量の3期間で、本人の月平均回数の最大値 ÷ 全員の月平均回数の和とし、
主表には前と直近を示す。期間ごとに求めるので、同じ人とは限らない。「回数1回あたりの行」は
使う量の3期間で、同じ人・月のマージした行の合計 ÷ 回数の合計とし、効率の順位には使わない。

### 28.7 月の動きと見渡し

月ごとの営業日数の違いを除くため、補正には `その月の値 ÷ 営業日数 × 20` を使う。

- PR と行の基準は、早い時期の補正値を人ごとに月平均した後の中央値（行の月は §28.5）。
  各月の倍率は、その月の補正値の中央値 ÷ 基準。基準が0か値なしなら倍率と▼を出さない
- 使う量の線は §28.4 の起点から、回数の中央値と平均をそのまま描く。▼だけは起点からの
  暦の3か月を基準に同じ補正で決める。3か月がそろえば、表の最初の値を省く場合も計算できる
- ▼はその月から対象月まで毎月 `step_ratio` を超えている最初の月。丸める前に判定し、
  ちょうど1.3倍と欠月は連続を切る。PR と行は早い時期の末月より後、使う量は起点より後
  （基準の2・3か月目も含む）を候補とする。3系列で求め、図に付けるのは PR と使う量だけ
- 主表の見出しは PR の判定で「増えた人が多い」「人によって分かれている」「減った人が多い」
  の順。主表の上に「PR の判定が確か → 遅い PR が延びていない → 行の判定が確か →
  ▼の早い順」と1行で書く。「人によって分かれている」だけは、これより先に比べる人数の
  多い順にし、そのことも同じ行に添える。時間の判定不能は並びでは非該当と同じ位置だが、
  延びていない根拠にはしない。▼は PR のもので、なければ最後。同点は §28.12 の名前の
  順で決める

見渡しは §28.6 の月平均の中央値を使い、横は使う量、縦は PR ÷ 早い時期の PR として、
前から直近へ矢印を引く。矢印の先に名前と点を置き、PR で増えた人が多い場合は青、
ほかは灰色。比べる人が3〜4人の点は白抜きにし、少人数で位置が動きやすいことを添える。

### 28.8 組織の見渡し

普及と定着はその月の在席者で見る。開発職の PR だけは §28.4 の比べる人を使う。

| 欄 | 数え方 |
|---|---|
| 席の数 | 対象月の在席者数 |
| 1席あたりの月の回数 | 全製品の合計回数 ÷ 在席者数。記録の初月から線を引き、直近3か月は万回で併記 |
| 使った人 | 主製品と Cowork それぞれで回数が正の人数。線と直近3か月の人数を並べる |
| 使い込みの深さ | 直近の在席者を人 × 月で数え、2製品の合計回数を5段の帯で示す。月1万回以上の人月の割合を添える |
| 3か月続けて使う人 | 各製品で毎月使った人数 ÷ 3か月とも在席した人数を、前 → 直近の人数の組で示す |
| 開発職の月の PR | 開発職の人数、比べる人数、3期間の中央値と増・小幅・減の人数。比べられないときは §28.4 の理由 |

- 帯は0回、0回超〜1千回未満、1千回以上〜1万回未満、1万回以上〜3万回未満、3万回以上。
  `depth_breaks` ちょうどは上の段。併用も1人月、3か月在席なら3人月で、0回も分母に含める
- 継続の前の期間は対象月の5〜3か月前。期間ごとに在席者の共通部分を取り、全月で回数が
  正の人を数える。前の3か月がそろわないか分母がなければ直近だけを示す

### 28.9 ほかの集まりと使い方

PR に出ない仕事と、まだ比べられない所

- 主表に載らない集まりに、対象月の人数と §28.4 の理由を添える。職種を限定しない。
  月ごとの値は利用・受け入れた行・PR のどれも、対象月の集まりのうちその月に在席した人で
  数える。利用はその合計回数 ÷ その人数とし、1〜2人の月も描く。主製品と Cowork の線は
  同じ目盛りで、直近の初月と末月の値を併記する
- 製品別に、直近3か月とも在席し毎月使った人数を示す。当時の所属は問わない
- 受け入れた行と PR は、直近3か月の合計をそれぞれ `3 × 対象月の人数` で割る。
  2本の線とは分母が違うと添える。行は §27 の人 × 月の `loc_with_cc` をそのまま使う
- PR は有効な GitHub ID がある人の分を数え、対応する人が1人でもいれば、未記入の人が
  いても分母を変えず「n 人中 m 人分」と添える（n は対象月の人数、m は ID がある人数）。
  対応する人がいない、または控えが不十分な場合は値なしとして理由を示す

使い方の中身

- OTel の記録がある組織で、両方の表から対象を取る。対象月の集まりのうち各月に在席し、
  月の状態と本人の網羅率がともに `ok` でリクエストが正の人月だけを使う。製品を分離できず、
  届きを確かめた人だけの値であることを示す。主製品の回数では絞らない
- リクエストは §27.5 の補助呼び出しを除いた件数。指示は `user_prompt` の件数、
  日数はリクエストのあった UTC 日数。サブエージェント経由は組み込みと自作を合わせる
- 大きい数字は直近3か月で人ごとにまとめた値の中央値。1回の指示で進む量はリクエストの和
  ÷ 指示の和、サブエージェントの割合は経由件数の和 ÷ リクエストの和。月の指示の回数と
  使った日数は本人の有効な月で月平均する。直近の対象実人数を添える
- 小さい数字は同じ4指標の月別の中央値。各指標で分母0の人を除き、月別・直近とも
  有効な人が3人未満ならその値を出さない。直近の対象人数が不足する集まりは行を作らない。
  行がなければ組織の表を、どこにもなければ節とリンクを省く

### 28.10 先月との差と参考

先月から変わったこと

1. 主表の各チームで、早い時期と比べる人を固定し、直近を1か月前にずらして PR を判定する。
   入れ替わったら「前月 → 今月」と今月の確かさを示す。先月の画面とは対象者が違いうる
2. 「今月から1.3倍を超えたもの」に、▼が対象月のものをチームごとに PR・行・使う量の順に
   挙げる。一度下がった後の再上昇も含み、まだ1か月だけと添える
3. 組織ごとに1席あたりの回数、Cowork を使った人数、換算需要の順に、前月から
   `change_rate` 以上動いたものを示す。次の規則で判定する

- 判定には §28.6 の式を使い、前月の合計を `A`、今月の合計を `B` とする。`m` と `n` には
  回数なら各月の席数 × 営業日数、換算需要なら営業日数、Cowork の人数なら1を入れ、
  営業日数の違いだけで動いたことにしない。下限は Cowork だけ `min_cowork_change` 人とし、
  ほかは0とする。両月とも0なら載せない
- 画面には元の前後の値と、判定と同じくそろえた符号つきの増減率を並べ、補正の有無を示す。
  前月が0なら増減率は出さない
- 各行で「該当なし」と「比較できない」を区別する。今月の文章による2欄を続ける（§28.13）

使う量の伸びと、マージした行の伸び

- 前と直近のどちらにも行の欠けた月がない組織で、§28.4 の比べる人ごとに月平均の倍率
  （直近 ÷ 前）を求める。横は使う量、縦は行で、営業日補正はしない。どちらかの前の平均が
  0か値が欠ければ点を置かない。直近が0なら0倍の点を置く
- 3点以上描ける組織のうち比べる人が最も多い1組織を選び、同数なら §28.12 の名前順で決める。
  組織・期間・点の人数を添え、同じ位置も人数に含める。該当組織がなければ理由だけを示す
- 使う量と行、使う量と PR の2組はそれぞれ、両方の倍率がある人だけを選んでから両軸の
  順位を付け直す。同順位には平均順位を使い、端に寄せる前の値で順位相関を求める。
  各組10人以上で両方の順位にばらつきがあるときだけ出す。点数の下限とは独立とする
- 点は匿名とし、繁忙などで両方が動きうるため、相関から利用による効果は分からないと添える

費用

金額の動きを、出力の量の変化と照らせるように、§28.3 の換算需要と出力トークンを並べる。

- 金額は対象月までの暦の6か月を千ドルで示す。過去分も実行時の単価を使うため、単価を
  見直すと当時の資料と一致しないことを費用の注と読み方に書く
- 出力の量の倍率は §28.4 の直近3か月の月平均 ÷ 前の3か月の月平均。
  各期間で値のある月だけを使い、使った年月を示す。片方が空か前の平均が0なら倍率を出さない
- §28.4 の 2025-09 の例では、金額は4〜9月、出力量は5〜6月に対する7〜9月の倍率を示す。
  5月の出力量が欠ければ6月だけで前の平均を取る

### 28.11 数値のファイル

`cross-org-data-YYYYMM.json` は、文章を書くときに表の行と図の系列を一緒に引けるよう、
同じ組織・集まりの下にまとめる。画面にも同じ集計結果を使い、画面の並びは §28.12 に従う。

| 最上位のキー | 内容 |
|---|---|
| `month`・`rules`・`calendar` | 対象月、適用した設定・主製品・重複除外月数・行の上限などの計算条件、月別の営業日数と暫定の年 |
| `organizations` | 組織の `ref`、記録の初月と使う量の起点、席・利用・開発職・費用の月別値と期間の値 |
| `groups` | 集まりの `ref`、人数、掲載する表と理由、§28.6〜28.9 の値、図の始点・終点 |
| `changes` | 前月と今月の判定、今月の確かさ、今月からの▼、組織の前後の値・補正・増減率と該当の有無 |
| `scatter` | 組織・期間、点の人数、横・縦の順に整列した倍率の対、2つの順位相関と各対象人数 |
| `issues` | 対象、年月、材料、影響する欄と理由。除いた組織と、離れた一覧の採用も含む |
| `data_id` | この印自身を除く内容から作る文字列。同じ内容なら常に同じ印になる |

- 月別は `months` に年月順、期間別は `periods` に `early`・`first_use`・`previous`・`recent` を
  分け、組織の継続の前の期間は `previous_calendar` とする。使った年月を指標ごとに残す
- 検算用には分子と分母、人数、件数、使った月、月別値を残す。中央値・百分位・相関は
  結果と人数か件数、判定は確かさと変わる条件・試せない条件も残す。人別の履歴、除いた人
  ごとの結果、点ごとの PR の値、伏せた値を復元できる明細は含めない
- 執筆用に次の値を加える。画面には欄を増やさない

  | 対象 | 値 |
  |---|---|
  | 主表の比べる人 | PR と行の両方が増えた人数、直近3か月とも主製品を使った人数、PR の増・小幅・減別に使う量が増えた人数 |
  | 主表のチーム | 月別の営業日補正前の PR と行の合計・中央値、もとからのリポジトリだけのマージ時間の中央値と件数（3期間） |
  | ほかの集まり | 線の各月と直近3か月の受け入れた行数、PR 件数、主製品と Cowork それぞれを使った人数 |
  | 組織 | 月ごとの在席者の主製品の回数と Cowork の回数 |

- 年月は `YYYY-MM`、時間は時間単位、金額は USD、出力量はトークン、割合は1が100%。
  数値は表示用に丸めず、非有限値は使わない。補正の有無を区別し、欠けは `null` と理由を
  残す。0、該当なし、検査不能を分ける
- 同じ入力と設定なら置き場や列挙順で内容と印が変わらない。注意は月・組織・集まり・材料の
  順に並べる。文章と端末の通知文は入れず、前の集計結果を読み戻さない。
  3ファイルとも作成時は UTF-8、BOM なし、LF、末尾改行あり

### 28.12 画面

§27.8 と同じく CSS と SVG を埋め込んだ静的な HTML 1枚で、明暗の両方に対応する。
折りたたみ、JavaScript、HTML・CSS のコメント、外部参照を含めない。リンクは固定した
節へのページ内移動だけ。タグはテンプレートだけに書き、入力は図の中も含めて文字として
表示する。属性名・識別子・スタイル・リンク先にはしない。

| 節 | 見せ方（上から順に） |
|---|---|
| 題と前書き | 「組織をまたいだ活用の分析 — YYYY-MM」。目的、同じ人を追うこと、順位や評価に使わないこと、節へのリンク、材料と文章の注意 |
| 今月の要点 | 箇条書き |
| 聞きに行く | 記入順に番号を振ったカード。相手、組織と人数、問い、見せる数字、聞くこと、答えの使い道、あれば注意 |
| 支える候補 | 相手、組織と人数、見せる数字、聞くことのカード |
| 先月から変わったこと | §28.10 の3行、聞いて分かったこと、先月の問いと今月の結果 |
| チームの見渡し | 左に前から直近への矢印、右に図から読めることと白抜きの説明 |
| チームごとの月の動き | §28.7 の3つの見出しで分けた主表。上に並べ方、凡例と月の軸 |
| 使い方の中身 | 組織別に §28.9 の4指標と読み。直近の値を大きく、横に小さな線、下に各月の値 |
| 組織の見渡し | 組織名、§28.8 の各欄、読み |
| PR に出ない仕事と、まだ比べられない所 | 名前・組織・人数と比較できない理由、2本の線、継続人数、直近の初月と末月、受け入れた行、PR、読みと聞くこと |
| 来月確かめること | 何を、いまの数字、どうなったらどうするか、の3列 |
| 参考 | 左に散布図と順位相関、右に費用の表。散布図の注、金額が動いた理由、差が出なかったものは任意 |
| 読み方 | 対象者、所属、期間、中央値、増減と確かさ、リポジトリ、行の除外、欠け、過去の金額の単価 |

- 聞く先と支える先は両方の集まりの表から選べる。組織名と、主表なら「比べる n 人」、
  ほかなら「対象月 n 人」を集計から添える。狭い画面ではカードと左右の欄を縦に並べる
- 組織名、種別、名前の順に Unicode コードポイント順で並べる。主表は §28.7 の順を優先し、
  矢印と判定の変化も主表の順。カードと箇条書きは記入順。同名なら組織名や種別を添える
- 数値だけでも期間・人数・目安と凡例を残す。対象がない節は理由を示すが、使い方の中身は
  §28.9 に従う。読み方には、マージ済みの PR から Claude の使用や価値・品質は分からない
  こと、最も使う1人の割合は少人数ほど大きくなること、早い時期に PR があった人に限るため
  件数の少ない集まりは減ったように見えやすいこと、名前を変えた・作り直したリポジトリを
  新しいリポジトリに数えることも書く

主表の1行

1. 名前、組織、対象月の何人中何人を比べるか、早い時期 → 前 → 直近の月の範囲
2. 3期間の薄い帯に、上段は PR の青い実線と行の細い灰色の線、下段は使う量の中央値を
   オレンジの実線、平均を同色の点線で描く。PR と使う量の中央値に月の点、系列色の▼と
   対象月の値を付ける。凡例に「使う量の線は回数のまま、▼は営業日をそろえて決める」と書く
3. 右に次の7行。中央を濃く、右を薄く書き、3期間を矢印で結ぶ。回数の最初の期間と
   行の計算から外した月を示す
4. PR の増・小幅・減の人数分だけ青い上向き三角・灰色の横棒・白抜きの下向き三角を
   区分ごとに並べ、PR と行それぞれの人数と確かさ、読み、札を置く。個人の並びは保たない

| 行 | 中央 | 右側 |
|---|---|---|
| PR | 月平均の中央値 | 平均 |
| マージした行 | 月平均の中央値 | 平均 |
| 使う量 | 月平均の中央値 | 平均 |
| 同じ所での伸び | 倍率 | 増えた分のうち新しいリポジトリの割合。増えていなければ省く |
| マージまで | 時間の中央値 | 遅い1割の境目 |
| 10分以内にマージ | 割合 | 1件の大きさ |
| 最も使う1人 | 前 → 直近の割合 | 回数1回あたりの行（使う量の3期間） |

図と数字の読み分け

- 主表の共通の月の軸は、全チームの早い時期の初月と使う量の起点のうち最も早い月から
  対象月まで。月を間引かず、増えたら間隔を詰め、それでも収まらない分は軸と各行を
  一緒に横に送る。初月と各年の1月、年をまたぐ期間の両端に年も付ける。上下とも対数で、
  上は 1/8〜8 倍（1/4・1・4）、下は千〜10万回（千・1万・10万）とする
- 見渡しは対数で横が千〜10万回（千・3千・1万・3万・10万）、縦が 1/2〜4.4 倍（1/2・1・2・4）。
  矢印が点の直径より短いか始点がなければ終点だけを置く。終点がなければ脇に名前と理由を示す。
  名前の幅は全角が文字の大きさ、半角がその0.6倍。点の右、左の順に試し、どちらも重なるか
  はみ出すときだけ点に番号を添え、脇で名前と対応させる。同一点には併記する
- 散布図は両軸とも対数の 1/8〜16 倍。横は 1/4・1/2・1・2・4・8・16、縦は
  1/4・1・4・16 に値を付け、青い点の縁を背景色にする
- 1倍は破線。範囲外は端に寄せて印と凡例を付け、0以下は対数を取る前に下限に置く。
  説明には元の値を使い、線種、記号、代替テキストでも系列・期間・単位・欠けを区別する
- 小さな線は0から欄の最大までの等間隔。全月0は水平、1点なら点。組織とほかの集まりは
  最も早い記録の月から対象月まで横をそろえ、記録前を空ける。主製品のオレンジと Cowork の
  緑は行内で上限をそろえる。深さの帯は人月の割合に合わせ灰色から青の濃淡で示す。
  使い方の線は組織ごとに OTel の最初の記録月から描く
- 表示時だけ四捨五入し、読み方に書く設定の目安は丸めない。件数・行数・回数・日数・
  百分率・P90 の時間は整数、倍率・中央の時間・指示あたりの量・万回・千ドルは小数1桁、
  回数あたりの行と相関は2桁。図の末尾の回数は千回で9,500回以上なら整数、それ未満は
  小数1桁。マージまでの時間は、四捨五入した分が60未満なら分で示す。0でない値が丸めで
  0になるときは件数・回数・行なら「1未満」、ほかも符号を保って最小表示単位未満と示す

### 28.13 文章のファイル

ツールが読む文章は対象月の `cross-org-notes-YYYYMM.yaml` だけ。順のあるカードと参照を
書き分けられるよう設定と同じ YAML を使う。文はすべて書式を持たない文字列とする。

| キー | 形と表示先 |
|---|---|
| `month`・`data_id` | 対象月と参照した数値の印。ともに必須の文字列 |
| `points`・`overview` | 今月の要点、矢印の図から読めること。それぞれ文字列の配列 |
| `visits` | `ref`、問い `question`、見せる数字 `show`、聞くこと `ask`、答えの使い道 `use`、任意の注意 `care` の配列 |
| `support` | `ref`、`show`、`ask` の配列 |
| `heard` | 今月載せる聞き取り。`ref` と記録 `text` の配列 |
| `replies` | `ref`、執筆者が写した先月の問い `asked`、今月の結果 `text` の配列 |
| `groups` | 集まりごとの `ref`、読み `read`、ほかの集まりで聞くこと `ask`、使い方の読み `usage` の配列 |
| `organizations` | 組織ごとの `ref` と読み `read` の配列 |
| `watch` | `ref`、何を `what`、いまの数字 `now`、条件と行動 `then` の配列 |
| `scatter_note`・`cost_note`・`no_difference` | 散布図の注、金額が動いた理由、差が出なかったもの。任意の文字列 |

- 既存ファイルがないときだけ、月と印を入れ、組織と集まりの全行に §28.4 の `ref` を
  用意する。雛形は1欄1行とし、文は空文字、相手を選ぶ前の参照は `[]` とする
- 訪問と支援は同じ集まりを選んでもよい。組織の行そのものは選べないが「組織全体」は
  選べる。`heard`・`replies`・`watch` は今回の組織か集まりを指定する
- 札は主表だけに、`ref` が一致する「聞きに行く 1」などの番号 →「支える候補」→
  「来月確かめる」→「様子を見る」の順で付ける。番号はほかの集まりを含む訪問の記入順。
  選択欄がすべて未記入のときは札も「未記入」とする

記入例（該当する欄だけ）

```yaml
groups:
  - ref: ["例の組織", "team", "青空"]
    read: "7〜9月は PR と行がともに増えた。ひと月を外すと行の判定が変わる。"
    ask: ""
    usage: ""
replies:
  - ref: ["例の組織", "team", "青空"]
    asked: "7〜9月もマージまでの中央が5時間以下なら、レビューの分担を聞く。"
    text: "中央は4.5時間だった。分担の決め方を聞く。"
```

### 28.14 文章の照合と再出力

同じコマンドで最新の数値と HTML だけを置き換える。既存の文章は空ファイルやコメントも
含めて1バイトも変えない。失敗時は更新できなかった出力を通知する。

| 状態 | 画面と通知 | 終了 |
|---|---|---|
| YAML として読めない、欄の形が違う、月が違う | 今月の文章をすべて外し、最新の数値を出す。冒頭と通知に理由を示す | 1 |
| 文のある行で参照先が見つからない、`groups` か `organizations` に同じ相手の行が重複 | その1件だけを外す。重複なら2件目以降。冒頭と通知に外した欄と相手を示す | 1 |
| 文があり数値の印が異なる | 文章を残し、冒頭と通知に「この文章は、数値が変わる前に書いたもの」と出す | 0 |
| 初回・未記入・記入済み | 書いた部分を最新の数値に添え、必要な空欄を「未記入」とする | 0 |

- 形の誤りは必須項目の欠落、未知のキー、重複キー、型違いを含む。重複キーは設定と同じ
  仕組みで拒む。参照は `ref` 全体で照合し、別の相手に付け替えない。印の違いと一部の
  除外が重なれば両方を知らせ、残りは表示して1で終える
- 空白だけの文も空とする。文が空の行は参照が外れても知らせず、ファイル全体に文がなければ
  印の違いも知らせない。相手だけを選んだ行、文だけを書いて `ref` が空か未指定の行、
  後から増えた記入欄の欠けは「未記入」とし、誤りにしない
- `groups` の `read` はその月に載る表に付け、`ask` はほかの集まりだけ、`usage` は使い方の
  行だけに付ける。相手はあるが表示先のない文は、欄と相手を添えて画面の注意に出す。
  文は読めるので、この場合だけなら終了コードは0とする
- 要点、図の説明、訪問、支援は記入が1つもないときだけ未記入とし、記入分はすべて出す。
  任意の `care` と集まりの `ask`、対象のない聞き取りと回答、参考の3つの任意欄は空なら省く
- 先月の問いの写し忘れは調べない。聞き取りは今月分だけを出し、過去の記録は各月の
  ファイルと画面に残す。文章中の数字の置換や、主張・条件文の自動判定は行わない

### 28.15 月初の準備と書き方

手順と執筆の手引きは[使い方](../usage.md)の月次運用に置き、既存の対話用の月次手順から
案内する。設定と数値・文章の説明は各機能と一緒に[リファレンス](../reference.md)に加える。

- 全期間の平日の休みを設定する。月初に正式分析の入力をそろえ、GitHub と導入済みの
  OTel の控えは翌月2日0時（UTC）以降に集める。早いと GitHub の最後の区間が未完了になる。
  行の重複除外が有効なら、早い時期より §15.7 の月数だけ前から、少なくとも直前の月も用意する
- 書き始める前に入力を直したら、未記入の雛形を消して出し直す。記入後は数字と主張を
  照合し、文を直してから `data_id` を写し直す
- 執筆者が先月の文章ファイルの `watch` をすべて `asked` に写してから答える。
  比べる人や期間の変更を添え、続いている聞き取りは今月の `heard` に書き直す
- 目安は要点3〜4項目、図の説明2〜3項目、訪問3件、支援3件ほど、主表の読み1〜3文。
  期間は月で書き、来月の条件には年月・数値と行動を入れる
- 各文の対象・期間・人数・単位・分母・増減を照合する。PR と行で別々に過半数でも、
  両方が増えた人が過半数とは限らない。「PR も行も増えた人が過半数」は両方が増えた人数で書く
- 数値ファイルにない値は材料・対象・期間と出し方を文のそばに YAML のコメントで残す。
  コメントも §28.1 に従い、画面には出さない
- 個人の動きを書かない。3〜4人なら判定が変わる条件や試せた範囲を添える。
  「最多」「全員」「いちばん」「戻った」は数値で確かめる。もとからのリポジトリを
  「同じ仕事」と言い切らず、因果を断定しない。仮説は「かもしれない」として聞き、
  未確認の事実を問いに織り込まない
