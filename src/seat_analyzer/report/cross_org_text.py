"""組織をまたいだ集計の注意を、端末と画面で使える文にする。"""

from __future__ import annotations

from collections.abc import Sequence

from ..cross_org import BusinessCalendar, Issue, Material, MissingMaterial, Reason
from .cross_org_format import month_runs

_GROUP_TEXT = {
    Reason.GITHUB_NOT_CONFIGURED: "GitHub の設定がない",
    Reason.NO_ROLE_OR_GITHUB_ID: "職種か GitHub ID の記入がない",
    Reason.EARLY_NOT_SET: "早い時期の指定がない",
    Reason.EARLY_OVERLAPS_RECENT: "早い時期と直近が重なる",
    Reason.MISSING_MATERIAL: "材料が足りない",
}

_MATERIAL_TEXT = {
    Material.SPEND: "の支出レポート",
    Material.ANALYSIS: "の分析結果",
    Material.GITHUB: "の GitHub のキャッシュ",
}

_SPEND_TEXT = {
    Reason.NO_SPEND: "支出レポートが無い",
    Reason.PARTIAL_SPEND: "支出レポートが1か月分に足りない",
    Reason.UNCONFIRMED_SPEND: "支出レポートが1か月分あるかをファイル名から確かめられない",
}

_GITHUB_TEXT = {
    Reason.NO_CACHE: "GitHub のキャッシュが無い",
    Reason.NO_REPOSITORY_LIST: "GitHub のキャッシュに repository の一覧が無い",
    Reason.INCOMPLETE_CACHE: "GitHub の収集が完了していない",
}

_LINES_BLANK_TEXT = {
    Reason.NO_COMMITS: "の GitHub のキャッシュがコミットを持たない",
    Reason.NO_PREVIOUS_MONTH: "の直前の月の GitHub のキャッシュが無いかコミットを持たない",
}


def _month_list(months: Sequence[str]) -> str:
    """年月を並べ、3か月以上続く並びだけ両端を「〜」でつなぐ。"""
    return "・".join(
        f"{run[0]}〜{run[-1]}" if len(run) >= 3 else "・".join(run)
        for run in month_runs(months)
    )


def cross_org_issue_text(issue: Issue) -> str:
    """対象と月、材料の状態と集計への影響を一文で伝える。"""
    target = issue.organization
    if issue.workspace is not None:
        target += f"（{issue.workspace}）"

    reason = issue.reason
    compared = "compared" in issue.affects
    usage_blank = (
        "この月の席と利用の値を空欄にし、チームごとの変化も比べられません"
        if compared else "この月の席と利用の値を空欄にしました"
    )
    if reason in _SPEND_TEXT:
        context = _SPEND_TEXT[reason]
        if issue.affects == ("organization",):
            if reason is Reason.NO_SPEND:
                context = "支出レポートがまだ無い"
            detail = f" の{context}ため、この組織を分析から外しました"
        else:
            detail = f" の{context}ため、{usage_blank}"
    elif reason is Reason.ANALYSIS_FAILED:
        detail = f" を分析できないため、{usage_blank}"
    elif reason is Reason.UNKNOWN_REQUESTS:
        if issue.affects == ("primary_requests",):
            detail = " は主製品の回数の決まらない人がいるため、チームの使う量の値を空欄にしました"
        else:
            detail = " は回数の決まらない人がいるため、この月の利用の値を空欄にしました"
    elif reason is Reason.DISTANT_MEMBERS:
        detail = (
            f" の席は {issue.source_date} のメンバー一覧で数えました"
            "（月末から離れているため、当時の席と違うことがあります）"
        )
    elif reason in _GITHUB_TEXT:
        prs_blank = (
            "チームごとの変化を比べられません" if compared
            else "この月の PR とマージした行の値を空欄にしました"
        )
        detail = f" の {_GITHUB_TEXT[reason]}ため、{prs_blank}"
    elif reason in _LINES_BLANK_TEXT:
        detail = f" {_LINES_BLANK_TEXT[reason]}ため、この月のマージした行の値を空欄にしました"
    elif reason is Reason.INCOMPLETE_LOOKBACK:
        sources = _month_list(issue.source_months)
        detail = (
            f" のマージした行は、{sources} の GitHub のキャッシュがそろっていないため、"
            "前の月までに数えた行との重複を除き切れていないことがあります"
        )
    elif reason is Reason.TRUNCATED_COMMITS:
        sources = _month_list(issue.source_months)
        return (
            f"{target}: {sources} のマージした行は、コミットが250件を超える PR があるため、"
            "保存した250件までのコミットで数えました"
        )
    elif reason is Reason.LATER_MEMBERS_INFO:
        detail = (
            f" の所属・職種・GitHub ID は {issue.source_date} の members-info の記入を使いました"
            "（対象月の末日より後のため、当時と違うことがあります）"
        )
    else:
        raise ValueError(f"{reason} は注意に使う理由ではありません")
    return f"{target}: {issue.month}{detail}"


def group_reason_text(
    reason: Reason, min_people: int, missing: Sequence[MissingMaterial] = (),
) -> str:
    """集まりを比べられない理由を示し、材料不足には月と材料を添える。"""
    if reason is Reason.TOO_FEW_PEOPLE:
        return f"比べられる人が{min_people}人未満"
    label = _GROUP_TEXT[reason]
    if reason is not Reason.MISSING_MATERIAL or not missing:
        return label

    by_material: dict[Material, list[str]] = {}
    for item in missing:
        by_material.setdefault(item.material, []).append(item.month)
    details = "、".join(
        f"{_month_list(sorted(months))} {_MATERIAL_TEXT[material]}"
        for material, months in by_material.items()
    )
    return f"{label}（{details}）"


def provisional_calendar_text(calendar: BusinessCalendar) -> str:
    """平日の休みが未指定の年を連ね、営業日補正が暫定になる理由を一文で伝える。"""
    years = "・".join(calendar.provisional_years)
    return (
        f"{years} 年は cross_org.holidays に平日の休みの指定が無いため、"
        "土日だけを除いて営業日を数えました（月ごとの伸びは暫定の値です）"
    )
