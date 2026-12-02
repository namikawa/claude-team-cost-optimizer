# ドキュメント

claude-team-cost-optimizer のドキュメント一覧。ツールの概要と最短の実行手順は
[リポジトリの README](../README.md) にある。

## 利用者向け

- [setup.md](./setup.md) — ゼロから動く状態にするまでのセットアップ手順（Claude Code に実行させる形式）、claude.ai からの CSV と領収書の取得の設定、定期実行の雛形（macOS）、OpenTelemetry の取得の設定
- [usage.md](./usage.md) — 入力データの構成、複数スペースの組織、CSV のエクスポート手順、月次運用、GitHub の PR メタデータの収集、claude.ai からの CSV 取得、請求書の領収書の取得、OpenTelemetry の集計の取得と割合の検査、速報モード
- [reference.md](./reference.md) — レポート各セクションと複数スペースの組織の読み方、人 × 月・チーム × 月の表の列と adoption-report の読み方、追加クレジットの上限、GitHub 分析の有効化、claude.ai からの CSV 取得の設定、請求書の領収書の取得の仕様、OpenTelemetry の取得の設定・キャッシュ・割合の検査、判定ロジックの前提、判定の版と移行
- [tooling.md](./tooling.md) — 考察の自動執筆（`discuss`）と公開テキストの検査（`check-text`）

## 保守者向け

- [release.md](./release.md) — リリース手順（タグと GitHub Releases）とブランチ運用
- [../CHANGELOG.md](../CHANGELOG.md) — バージョンごとの変更履歴
- [BACKLOG.md](./BACKLOG.md) — 候補と採否判断の記録（実装・納期の確約なし）
- [download-probe.md](./download-probe.md) — 合成ダウンロード検証の手順と記録

## 開発ロードマップ

将来機能の提案・設計・進捗管理。ツールを使うだけなら読む必要はない。

- [roadmap/claude-adoption-cost-management-proposal.md](./roadmap/claude-adoption-cost-management-proposal.md) — 機能の背景と優先順位をまとめた提案書
- [roadmap/implementation-design.md](./roadmap/implementation-design.md) — 各機能の実装内容と受け入れ条件
- [roadmap/implementation-status.md](./roadmap/implementation-status.md) — 実装の進捗管理
