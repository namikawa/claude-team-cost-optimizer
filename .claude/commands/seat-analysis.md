---
description: Claude Team シート最適化分析を実行し、レポートに考察を追記する
# 判定の妥当性検証と考察の執筆に高い推論品質が必要なため、セッション設定に依存せず固定する。
# 指定はこのコマンド実行ターンのみ有効で、セッションの /model・/effort 設定は変更しない。
# model: opus は最新の Opus に自動追従する（特定版に固定したい場合は claude-opus-5 等の完全IDに変更）。
# 変更する場合はこの2行を編集する。effort に指定できる値は low / medium / high / xhigh / max。
model: opus
effort: xhigh
---

Claude Team プランのシート最適化分析を実行してください。

## 執筆の原則（厳守・すべての手順に適用）

組織別の成果物（`reports/<組織名>/<月>/` 以下の report・details・dashboard・
recommendations・usage-summary・preview・preview-dashboard の7種と、正式分析で判定の版が
v2（既定）のときに出る decision-evidence、opt-in の github-summary。ファイル名はいずれも
`{種別}-{YYYYMM}-{組織名}.{拡張子}`）は、**その組織の担当者に共有される前提**で書く。

- **他組織の情報を書かない**: 対象組織以外の組織名・ディレクトリ名・ユーザ名・メールアドレス・
  金額・行数・リクエスト数・部署名を、考察を含むあらゆる箇所に書かない
- 他組織の分析で得た知見を根拠に使う場合は、**出典組織を特定できない一般論に言い換える**
  （例: 「複数組織で同じ傾向を確認している」「一般に〜という現象が起きる」）。
  他組織の具体例を「傍証」「例示」として持ち出さない
- 組織間の比較や合計は運用者本人向けの横断サマリ `reports/summary/<月>.md` と完了報告に限る。
  開発責任者向けの活用資料を組織別の考察や共有物に含めない

## 0. 対象の決定

- 引数 `$ARGUMENTS` を解釈する: `YYYY-MM` 形式なら対象月、`preview` と日数
  （例: `preview 10` / `preview 10日`）があれば速報モード、それ以外の語は組織名
  （`input/` 直下のディレクトリ名）として扱う。指定が無ければ **全組織 × 最新月**
- **速報モードの場合**は以降の手順の代わりに:
  1. `uv run seat-analyzer analyze --preview --days <日数> [--org <組織名>] [--month YYYY-MM]` を実行
  2. 分析時と同じ対象組織・対象月の `reports/<組織名>/<月>/preview-<YYYYMM>-<組織名>.md` に
     「## 考察」を執筆する。出力形式・観点は `src/seat_analyzer/prompts/discussion.md` と
     `src/seat_analyzer/prompts/aspects-preview.md` に従う。
     **「執筆の原則」に従い、他組織の情報は書かない**
     （`uv run seat-analyzer discuss --preview --org <組織名> --month YYYY-MM` でも執筆できる）
  3. 手順5の速報用の照合と混入チェックを実施する
  4. 一次判断の内訳と考察の要点をユーザに報告して終了。
     `reports/<組織名>/<月>/preview-dashboard-<YYYYMM>-<組織名>.html` を
     対象組織の担当者向けとして案内する

## 1. 入力ファイルの確認

- 単一スペースでは `input/<組織名>/`、入れ子の構成では `input/<組織名>/<workspace名>/` ごとに
  `spend/`、`members/`、`code-analytics/` を確認する
- 前月分は対象の年月を明示する。任意の GitHub・OpenTelemetry は設定と取得の有無を確認する
- 対象月のスペンドレポートとメンバー一覧が揃っているか確認する。
  欠けている組織があれば docs/usage.md の月次運用手順を案内し、その組織を除外するか
  中断するかをユーザに確認する
  - ワークスペースの `config.yaml` に `claude_export` を設定した組織なら、当月と前月は
    `uv run seat-analyzer collect --source claude --month YYYY-MM [--org <組織名>]` で取得して
    配置できる（docs/usage.md の「claude.ai からの CSV 取得」）。ブラウザが起動するので、
    実行する前にユーザに確認する
- 既定の v2 が判定に使う履歴は、対象月から暦で連続する月（部分月も含む）。欠月があると、
  それより前の月は履歴に入らない。降格はその中の直近
  `decision_v2.downgrade.min_complete_months` 完全月を見て、部分月は飛ばす。
  対象月が部分月だと判定を保留する。前月分は 90 日以内なら取り直せる。
  条件の詳細は docs/reference.md の[判定ロジック概要](../../docs/reference.md#判定ロジック概要)を参照する
- ファイルのヘッダを確認し、`columns` のエイリアスで解決できないカラム名があれば
  エイリアスを追記する。追記先は既定設定 `src/seat_analyzer/default-config.yaml`
  （プログラムの更新で全利用者へ届く。実データのカラム名差異はここで吸収する設計）。
  その場でしのぐ場合はワークスペースの `config.yaml` の `columns` を上書きするが、
  リストは丸ごと置換されるため既定の一覧をすべて書き写す必要がある

## 2. 分析の実行

```sh
uv run seat-analyzer analyze [--month YYYY-MM] [--org <組織名>]
```

前月分は `--month YYYY-MM` を指定し、考察でも同じ対象月・組織を使う。
`--org` 省略で全組織を一括分析。エラーになった場合はメッセージに従い修正
（カラムマッピング追記など）して再実行する。

## 3. 結果の検証（組織ごと）

- CLI の警告を確認する。特に:
  - **spend突合の乖離警告** → 既定設定（`src/seat_analyzer/default-config.yaml`）の
    `model_prices` の単価が最新か、spend列の意味（実課金 vs API等価見積り）を確認し、
    docs/reference.md に解釈を記録する
  - **公式の料金表と照合していないモデルの警告** → 警告に出た単価（入力・出力・キャッシュ読取の
    倍率）を公式の料金表と比べ、既定設定（`src/seat_analyzer/default-config.yaml`）の
    `model_prices` の `verified_models` に足す。単価が違えば `patterns` にも、同じ系統の
    パターンより上に足す。`tests/test_pricing.py` の公式の単価の表（`_OFFICIAL_PRICES`）にも
    同じ値を足す。直したら、手順 4 に進む前に手順 2 と同じ対象月・組織で分析し直す
    （需要と推奨が変わることがある）。詳細は docs/reference.md の
    [モデル単価](../../docs/reference.md#モデル単価configyaml--model_prices)を参照する
  - **分類に無い product の警告** → 警告に出た名前を primary（開発利用の主軸）と
    supplementary（補助的な利用面）のどちらに数えるかを決め、ワークスペースの
    `config.yaml` の `product_policy` に一覧の全体を書く。書いたら、手順 4 に進む前に
    手順 2 と同じ対象月・組織で分析し直す（Code 需要と ⚑ が新しい分類で書き直される）。
    シートの判定と金額には影響しない。設定の詳細は docs/reference.md の[product の分類](../../docs/reference.md#product-の分類configyaml--product_policy)を参照する
  - **シート不明ユーザ** → members ファイルの更新漏れの可能性を指摘する
    （「対象外（シート未割当）」は意図的な未割当のため指摘不要）
  - **スキップされた組織** → 対象月のエクスポート漏れ。手順を案内する
  - **判定の保留** → 「要観察（データ蓄積待ち）」「要観察」になった人は、理由の列の
    「対象月が部分月」「完全月が足りない」「直近に加入」「直近にシート変更」
    「アカウントの照合が食い違う」などを確かめ、考察で保留の理由を書く。
    条件の詳細は docs/reference.md の[判定ロジック概要](../../docs/reference.md#判定ロジック概要)を参照する
- `reports/<組織名>/<月>/` の recommendations と details（全ユーザ表・月中の推移・
  組織内の分布）を読み、外れ値（極端な API換算コスト、前月からの急変）がないか確認する

## 4. 考察の執筆（組織ごと）

分析と同じ対象月・組織の `reports/<組織名>/<月>/report-<YYYYMM>-<組織名>.md` の
「## 考察」を書き換える。report はサマリ・シート変更推奨・考察の短い文書なので、
ユーザ単位の数値は同じディレクトリの details（全ユーザ表・部署別/チーム別サマリ・
詳細利用状況・組織内の分布・月中の推移）から引用する。

出力形式・執筆の原則・書くべき観点は以下のファイルに定義されている。**これを読んで従うこと**
（CLI の `seat-analyzer discuss` と同じ指示文を使い、二重管理による内容のずれを避けるため）:

- `src/seat_analyzer/prompts/discussion.md` — 出力形式・執筆の原則・検証すべき点
- `src/seat_analyzer/prompts/aspects-full.md` — 正式分析で書くべき観点
- `src/seat_analyzer/prompts/aspects-preview.md` — 速報モードで書くべき観点

考察は事実（数値）と解釈を分けて書き、数値はすべて対象組織の CSV / report /
details から引用すること。
他組織の数値・ユーザ名は引用元にしない（「執筆の原則」）。複数組織を分析した場合、
組織間の比較は各組織の report ではなく手順6の横断サマリに書く。

手順4と手順5は `uv run seat-analyzer discuss [--org <組織名>] [--month YYYY-MM]` でも実行できる
（ヘッドレス Claude CLI を呼び、混入チェックを機械的に行ってから書き込む）。対話的な検証を
挟まず一括で回したい場合や cron 等の無人実行ではそちらを使う。既に記入済みの考察は
上書きされないため、書き直させるには `--force` を付ける。

## 5. 混入チェック（組織ごと・考察の執筆後に必ず実施）

`seat-analyzer discuss` で執筆した場合はこの照合が自動で行われるため、手動確認は不要。
手動で書いた考察は、対象組織・対象月・今回の分析方式に合う資料で裏付ける。
正式分析では `report` の考察以外の部分、`details`、`recommendations` と照合する。
速報では同じ `preview` の考察以外の部分と対象組織の入力を使う。速報は
`recommendations` を生成しないため、以前の正式分析のファイルも照合に使わない。
どちらも他組織の名称や人名、メールアドレスのローカル部の混入を調べる。

- `input/` 直下のディレクトリ名一覧を取得し、**対象組織以外の組織名**が
  `reports/<組織名>/<月>/` の report / preview に含まれていないか grep で確認する
  （details は機械生成なので考察と違い混入の経路にならない）
- 見つかった箇所は「執筆の原則」に従って一般論へ書き換える。
  混入があった場合は完了報告でその旨をユーザに伝える

## 6. 完了報告

正式分析の削減見込み額・変更推奨・注意点を組織ごとにまとめ、その組織の担当者向けには
`reports/<組織名>/<月>/dashboard-<YYYYMM>-<組織名>.html` を案内する。

`reports/summary/<月>.md` の横断サマリは運用者本人向け。活用資料
（`adoption-people`・`adoption-teams`・`adoption-report`）は開発責任者向け。
今回生成したファイルを案内し、`reports/summary/` はフォルダごと共有しない。
