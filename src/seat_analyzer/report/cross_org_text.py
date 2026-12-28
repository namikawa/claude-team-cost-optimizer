"""組織をまたいだ集計の注意を、端末と画面で使える文にする。"""

from __future__ import annotations

from ..cross_org import Issue, Reason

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


def cross_org_issue_text(issue: Issue) -> str:
    """対象と月、材料の状態と集計への影響を一文で伝える。"""
    target = issue.organization
    if issue.workspace is not None:
        target += f"（{issue.workspace}）"

    reason = issue.reason
    compared = "compared" in issue.affects
    usage_blank = (
        "この月の席と利用の値を空欄にし、チームの PR の増減も比べられません"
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
        detail = " は回数の決まらない人がいるため、この月の利用の値を空欄にしました"
    elif reason is Reason.DISTANT_MEMBERS:
        detail = (
            f" の席は {issue.source_date} のメンバー一覧で数えました"
            "（月末から離れているため、当時の席と違うことがあります）"
        )
    elif reason in _GITHUB_TEXT:
        prs_blank = (
            "チームの PR の増減を比べられません" if compared
            else "この月の PR の値を空欄にしました"
        )
        detail = f" の {_GITHUB_TEXT[reason]}ため、{prs_blank}"
    elif reason is Reason.LATER_MEMBERS_INFO:
        detail = (
            f" の所属・職種・GitHub ID は {issue.source_date} の members-info の記入を使いました"
            "（対象月の末日より後のため、当時と違うことがあります）"
        )
    else:
        raise ValueError(f"{reason} は注意に使う理由ではありません")
    return f"{target}: {issue.month}{detail}"
