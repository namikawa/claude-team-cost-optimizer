"""レポート生成: report / details / dashboard / recommendations / usage-summary

ファイル名は `{種別}-{YYYYMM}-{組織名}.{拡張子}`（組み立ては naming.py が持つ）。

V2 判定の根拠（decision-evidence）は上の5種とは別で、正式分析で判定の版が
v2（既定）のときに書く。write_all の成果物には含めない。

GitHub の参考値（github-summary）も上の5種とは別で、GitHub 分析を有効にした組織で
対象月のキャッシュがあるときだけ書く。同じく write_all の成果物には含めない。

人 × 月の表（adoption-people）・チーム × 月の表（adoption-teams）と、その2つの表の行から
作るレポート（adoption-report）は組織の担当者へ共有する成果物の外にあり、
`reports/summary/` へ書く（adoption.enabled の組織の正式分析だけ）。

組織をまたいだ分析の画面（cross-org）と数値（cross-org-data）は、cross-org が
全組織で月に1つずつ `reports/summary/` に書く。ファイル名に組織名を付けない。
"""

from __future__ import annotations

from pathlib import Path

from ..analyze import (
    AnalysisResult,
    OrgAnalysisResult,
    OrgPreviewResult,
    PreviewResult,
)
from .adoption_csv import (
    ADOPTION_PEOPLE_COLUMNS,
    ADOPTION_TEAMS_COLUMNS,
    write_adoption_people,
    write_adoption_teams,
)
from .adoption_html import write_adoption_report
from .cross_org_html import write_cross_org_html
from .cross_org_json import write_cross_org_data
from .cross_org_text import cross_org_issue_text, provisional_calendar_text
from .csv_out import write_csv
from .details import write_details
from .document import WriteResult, discussion_body, document_body, write_discussion
from .evidence_csv import EVIDENCE_COLUMNS, write_decision_evidence
from .format import _decision_version
from .github_csv import GITHUB_SUMMARY_COLUMNS, write_github_summary
from .html import write_html, write_preview_html
from .markdown import write_markdown, write_org_summary, write_preview_markdown
from .naming import (
    ADOPTION_PEOPLE,
    ADOPTION_REPORT,
    ADOPTION_TEAMS,
    CROSS_ORG_DATA,
    CROSS_ORG_HTML,
    DASHBOARD,
    DECISION_EVIDENCE,
    DETAILS,
    GITHUB_SUMMARY,
    PREVIEW,
    PREVIEW_DASHBOARD,
    RECOMMENDATIONS,
    REPORT,
    SUMMARY_DIRNAME,
    USAGE_SUMMARY,
    Artifact,
)
from .usage_csv import write_usage_csv

# 公開 API。write_preview_markdown は write_preview の内部実装なので含めない。
# 並びは役割順（オーケストレーション → 出力形式ごとの writer → 考察 → 成果物名）。
# 辞書順に並べ替えるとこの対応が読めなくなるため RUF022 は抑制する。
__all__ = [  # noqa: RUF022
    "write_all",
    "write_preview",
    "write_markdown",
    "write_details",
    "write_html",
    "write_preview_html",
    "write_csv",
    "write_usage_csv",
    "write_decision_evidence",
    "EVIDENCE_COLUMNS",
    "write_github_summary",
    "GITHUB_SUMMARY_COLUMNS",
    "write_adoption_people",
    "ADOPTION_PEOPLE_COLUMNS",
    "write_adoption_teams",
    "ADOPTION_TEAMS_COLUMNS",
    "write_adoption_report",
    "write_cross_org_html",
    "write_cross_org_data",
    "cross_org_issue_text",
    "provisional_calendar_text",
    "write_org_summary",
    "write_discussion",
    "WriteResult",
    "document_body",
    "discussion_body",
    "Artifact",
    "REPORT",
    "DETAILS",
    "DASHBOARD",
    "RECOMMENDATIONS",
    "USAGE_SUMMARY",
    "DECISION_EVIDENCE",
    "GITHUB_SUMMARY",
    "ADOPTION_PEOPLE",
    "ADOPTION_TEAMS",
    "ADOPTION_REPORT",
    "CROSS_ORG_HTML",
    "CROSS_ORG_DATA",
    "SUMMARY_DIRNAME",
    "PREVIEW",
    "PREVIEW_DASHBOARD",
]


def write_all(result: AnalysisResult | OrgAnalysisResult,
              output_dir: str | Path) -> dict[str, Path]:
    """正式分析の5種（recommendations / usage-summary / report / details / dashboard）。

    OrgAnalysisResult（analyze_org の戻り）をそのまま各 writer へ渡す。複数 workspace の
    組織だけ成果物の形が変わり、それ以外は唯一の workspace の結果で従来どおりに書く
    （判断は各 writer が OrgAnalysisResult.has_multiple_workspaces で行う）。
    従来の AnalysisResult も受け付ける。
    """
    _decision_version(result)
    month, org = result.month, result.org
    (Path(output_dir) / month).mkdir(parents=True, exist_ok=True)
    paths = {
        "csv": RECOMMENDATIONS.path(output_dir, month, org),
        "usage": USAGE_SUMMARY.path(output_dir, month, org),
        "markdown": REPORT.path(output_dir, month, org),
        "details": DETAILS.path(output_dir, month, org),
        "html": DASHBOARD.path(output_dir, month, org),
    }
    write_csv(result, paths["csv"])
    write_usage_csv(result, paths["usage"])
    write_markdown(result, paths["markdown"])
    write_details(result, paths["details"])
    write_html(result, paths["html"])
    return paths


def write_preview(result: PreviewResult | OrgPreviewResult,
                  output_dir: str | Path) -> dict[str, Path]:
    """速報モードの出力（reports/<組織>/<月>/ の preview と preview-dashboard）。

    正式レポート（report / details / dashboard / recommendations）には触れない。
    戻り値は正式側 write_all と同様の paths dict（keys: "markdown", "html"）。
    """
    month, org = result.month, result.org
    (Path(output_dir) / month).mkdir(parents=True, exist_ok=True)
    path = PREVIEW.path(output_dir, month, org)
    write_preview_markdown(result, path)

    html_path = PREVIEW_DASHBOARD.path(output_dir, month, org)
    write_preview_html(result, html_path)
    return {"markdown": path, "html": html_path}
