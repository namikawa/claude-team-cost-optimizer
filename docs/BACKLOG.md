# 実施検討候補

最終更新: 2026-12-03

実施の検討から始めるべき項目を記録する。未採用の項目は実施要否の検討待ちであり、実装や納期を確約しない。優先度は調査順の仮置きとし、検証結果に応じて見直す。

リリース計画の正典は [実装ステータス](./roadmap/implementation-status.md) とする。この BACKLOG は実装検討前の候補と採否判断の記録を管理し、採用した項目の実装計画や進捗は正典へ反映する。採否判断では、実施または見送りとその理由を残し、実施する場合は最小範囲と受入条件も定める。

## 1. P1候補: ブラウザー拡張のダウンロード取り違え対策の要否

- 状態: 対策を採用（2026-10-21）。JSON保存は合成環境の実機受入済み（2026-10-22）。Claude CodeのCSVは自動の押し直しを廃止し、開始を確認できない場合は同じプロファイルの残りの取得を打ち切る。別件先着の識別は継続課題
- 対象: [run.js](../src/seat_analyzer/browser_extension/run.js) の `trackDownload`、[background.js](../src/seat_analyzer/browser_extension/background.js) の `onDeterminingFilename`、[claude_export.py](../src/seat_analyzer/claude_export.py)
- 採用理由: 専用Chromeと合成データでCSVの先着取り違え・3秒の後処理を超えた遅着の取り違えを再現し、JSON保存中も別件CSVの保存先が変わった。誤採用されたcode CSVを現行CLIは拒否できなかった。証拠と未確認点は[検証記録](./download-probe.md)に残す。実サービスでの発生条件・頻度は未確認。
- 最小範囲: JSONの保存先を直接指定し、Blob URLごとの独立した登録と自拡張ID・URLの完全一致で固定名を決め、返却IDだけを追跡する。保存完了時に期待パスとの一致を確認し、登録とBlob URLを片付ける。JSON用の共有routingとadoptによるID変更を廃止する。CSVの先着採用・再試行方式は当初のJSON対策の対象外。
- 受入条件: 別件先着や検索応答順に影響されずJSONの返却IDだけで完了すること、通常のパス・内容・同名上書きを維持すること、JSON保存が並行CSVの保存先を変えないこと、成功・失敗時にlistener・timer・Blob URLを片付けること。進捗と残確認は[実装ステータス](./roadmap/implementation-status.md)で管理する。
- CSV後続: 同じ画面で押し直した場合も、開始を確認できず次の組織へ進んだ場合も、遅れた初回応答を次の取得に対応付けるおそれがある。
- 別タブから先に届くダウンロードの取り違え対策は保留（2026-12-03）。再開時は合成データを使い、対象タブで押したリンクのURLとChromeが命名時に受け取るURLが一致したCSVだけを取り込み、別タブのファイルが通常の保存先に残ることを確認する。

## 2. P1候補: URL で起動する拡張機能操作の信頼境界の確認

- 状態: 対策を採用（2026-11-23）。再ログインで Cookie を消すのを、実行ページで人がボタンを押したときだけにした。取得・組織一覧・ログインの確認の起動は変えない
- 対象: [manifest.json](../src/seat_analyzer/browser_extension/manifest.json) の `run.html` 公開設定、[background.js](../src/seat_analyzer/browser_extension/background.js) の `startRun`、[run.js](../src/seat_analyzer/browser_extension/run.js) の `runLogin`・`main`、[trigger.js](../src/seat_analyzer/browser_extension/trigger.js)
- 採用理由: 実行内容は claude.ai のトリガー URL（`trigger.js` を経由）と、どのサイトからも開ける実行ページの URL のどちらでも届き、拡張機能はコマンドが開いた URL かどうかを確かめられない。再ログインは届いた時点でログインセッションの Cookie を消していたため、拡張機能を読み込んだプロファイルで細工された URL を開くと、そのプロファイルのログインセッションが切れうる構造だった。影響はログアウトにとどまり、データの送信や設定の変更は無い。
- 最小範囲: 再ログイン（`action: "login"`）は、run_id を開始済みとして記録してから実行ページに「ログインし直す」のボタンを出し、押されたときだけセッションの Cookie を消してログイン画面を開く。CLI の案内と docs をボタンの操作に合わせる。
- 見送ったもの: 取得・組織一覧・ログインの確認を、コマンドから認証つきで渡した指示だけに限ること。これらは、取得の組織の切替で `lastActiveOrg` の Cookie を書き換えるほかは、claude.ai の読み取りと staging への保存だけで、コマンドは自分で始めた実行の結果だけを取り込む。認証つきの経路には native messaging か localhost の受け口が要り、拡張機能がやりとりする相手を claude.ai と領収書のページ（`invoice.stripe.com`）に限る設計と両立せず、人の確認を挟むと無人の定期取得が止まる。実行ページの公開設定（web_accessible_resources）の削除も見送った。claude.ai を経由する起動が残るので単独では防げず、起動の経路を変えると定期取得が止まるおそれがある。
- 受入条件: ボタンを押す前は Cookie を消さず、作業タブも作らない。押した後は名前が `sessionKey` で始まる Cookie だけを消してログイン画面を開く。埋め込まれた状態と、開始済みの run_id の再読み込みではボタンを出さない。CLI の案内と docs がボタンの操作を案内する。実機の `--login` での確認の結果は[実装ステータス](./roadmap/implementation-status.md)に残す。

## 3. P3候補: 混入チェックの収集結果再利用の要否

- 状態: 実施要否の検討待ち
- 対象: [leakcheck.py](../src/seat_analyzer/leakcheck.py) の `forbidden_terms`・`_csv_paths`・`_group_terms`
- 根拠と未確認点: `forbidden_terms` の CSV 列挙と `_group_terms` の内部で同じ入力ツリーを再走査している。実行時間に占める I/O 負荷と、収集結果の再利用による改善効果は未計測。
- 最初の検討・検証: 合成データでファイル数や階層を変えて走査の負荷を実測し、再利用の効果と変更コストから必要性を判断する。
- 採否判断時に残す結論: 再利用の実施または見送りと理由。実施する場合は最小範囲を定め、収集結果の順序、例外処理、収集不能時に安全側へ停止する性質の維持を受入条件に含める。

## 4. P3候補: ブラウザー拡張の動作テスト追加の要否

- 状態: 実施要否の検討待ち
- 対象: [tests/test_browser_extension.py](../tests/test_browser_extension.py)、[tests/test_claude_export.py](../tests/test_claude_export.py)、[browser_extension/](../src/seat_analyzer/browser_extension/)
- 根拠と未確認点: 既存の静的検査やモックだけでは、実ブラウザーのイベントや権限を伴う重要操作を十分に保護できるか未確認。追加すべき最小範囲と CI・保守コストは未評価。
- 最初の検討・検証: 既存テストが保護する範囲を整理し、合成データで実アカウントを使わず検証できる重要操作と最小のブラウザーテスト範囲を検討する。実行環境、CI への組み込み、保守コストも比較する。
- 採否判断時に残す結論: テスト追加の実施または見送りと理由。実施する場合は対象操作と最小範囲を定め、実アカウント不要での再現性と継続運用できる実行コストを受入条件に含める。

## 5. P3候補: 静的型チェックの段階導入の要否

- 状態: 実施要否の検討待ち
- 対象: [pyproject.toml](../pyproject.toml)、入出力境界の例として [ingest.py](../src/seat_analyzer/ingest.py)・[claude_export.py](../src/seat_analyzer/claude_export.py)・[report/](../src/seat_analyzer/report/)
- 根拠と未確認点: 型チェッカーは現状未設定。対象を絞った適用で得られる利益、既存の型エラー、維持コストは未調査。
- 最初の検討・検証: 入出力境界の限定した範囲で検出内容と対応量を調べ、導入の利益と維持コストを比較する。依存追加や DataFrame の全面的な型変更は、この候補の記録では確定しない。
- 採否判断時に残す結論: 段階導入の実施または見送りと理由。実施する場合は対象と最小範囲を定め、検出したい誤り、既存エラーの扱い、継続確認の方法を受入条件に含める。

## 6. P2候補: 管理画面の Cowork の利用状況の取得の要否

- 状態: 実施要否の検討待ち
- 対象: [claude_export.py](../src/seat_analyzer/claude_export.py)、[browser_extension/](../src/seat_analyzer/browser_extension/)、[ingest.py](../src/seat_analyzer/ingest.py)
- 根拠と未確認点: Claude Code を使わない利用者が多い組織では、Cowork が主な利用先になる。spend の CSV からは Cowork の需要（費用）が product 別に分かるが、Claude Code analytics の LoC に当たる活動の指標は取得していない。管理画面に Cowork の利用状況の表示や CSV のエクスポートがあるか、どの指標が得られるかは未確認。
- 最初の検討・検証: 管理画面で Cowork の利用状況として得られる項目とエクスポートの有無を確かめ、spend の product 別需要だけでは足りない点があるかを整理する。取得する場合は、`collect --source claude` の取得対象に加える形と、手入力の CSV の形を比較する。
- 採否判断時に残す結論: 取得の実施または見送りと理由。実施する場合は取得する指標と最小範囲を定め、取得できない月や項目の欠けを分析が許容することを受入条件に含める。

## 7. P1候補: 領収書の取得が途中で長く止まる件

- 状態: 原因の確認と手当ての検討待ち（v1.8.0 の前に行う）
- 対象: [run.js](../src/seat_analyzer/browser_extension/run.js) の領収書の取得と作業用のタブでの処理、[claude_export.py](../src/seat_analyzer/claude_export.py) の Chrome の起動
- 根拠と未確認点: macOS で、領収書の取得が領収書のページを開いた直後に長く止まり、専用プロファイルの Chrome のウィンドウを表に出した頃に再開した例がある。止まっている間は実行ページのログが進まず、待ちの上限による失敗も記録されなかった。CLI は待ちの上限で時間切れにするので、利用者からは失敗に見える。同じ指定で流し直したときは、ウィンドウが他のウィンドウの裏にあっても止まらなかった。止まる条件（ウィンドウの隠れ方・Chrome が裏のタブの処理を止める扱い・OS）と、CSV の取得でも起きるかは未確認。
- 最初の検討・検証: ウィンドウを完全に隠したとき・最小化したときに、領収書の取得と CSV の取得が止まるかを確かめる。作業用のタブで処理を実行する箇所のうち、待ちの上限が無いものを洗い出す。止まる条件が分かれば、裏に回ったウィンドウの処理を止めない Chrome の起動の指定（`--disable-backgrounding-occluded-windows` など）で止まらなくなるかを確かめる。
- 採否判断時に残す結論: 起動の指定を足すか、待ちの上限を足すか、案内（取得の間はウィンドウを隠さない）で済ませるか、見送るかと理由。起動の指定を足す場合は、CSV の取得と定期取得が変わらないことを受入条件に含める。
