"""組織をまたいだ集計を、印付きの数値ファイルに書く（設計書 §28.11）。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..cross_org import (
    CrossOrgData,
    Group,
    GroupLines,
    GroupPrs,
    Organization,
    OrganizationMonth,
    Period,
    PeriodValue,
    PrDetails,
    Rules,
)
from .document import _atomic_write


def data_id(payload: dict) -> str:
    """印自身を含まない、整数の書き方をそろえた内容から SHA-256 の印を作る。"""
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _json_number(value: float | None) -> int | float | None:
    """整数に等しい回数は、元の表の型にかかわらず JSON の整数にそろえる。"""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _period(period: Period) -> dict:
    return {"months": period.months, "reason": period.reason}


def _month(month: OrganizationMonth) -> dict:
    return {
        "month": month.month,
        "seats": month.seats,
        "requests": _json_number(month.requests),
        "requests_per_seat": _json_number(month.requests_per_seat),
        "reasons": month.reasons,
    }


def _organization(org: Organization) -> dict:
    return {
        "ref": [org.name],
        "rollout": org.rollout,
        "record_start": org.record_start,
        "usage_start": org.usage_start,
        "periods": {
            "early": _period(org.periods.early),
            "first_use": _period(org.periods.first_use),
            "previous": _period(org.periods.previous),
            "previous_calendar": _period(org.periods.previous_calendar),
            "recent": _period(org.periods.recent),
        },
        "months": [_month(month) for month in org.months],
    }


def _rules(rules: Rules) -> dict:
    return {
        "roles": rules.roles,
        "min_people": rules.min_people,
        "min_early_prs": rules.min_early_prs,
        "change_rate": _json_number(rules.change_rate),
        "check_rates": [_json_number(rate) for rate in rules.check_rates],
        "min_pr_change": rules.min_pr_change,
        "min_line_change": rules.min_line_change,
        "quick_minutes": rules.quick_minutes,
        "slow_min_prs": rules.slow_min_prs,
        "slow_ratio": _json_number(rules.slow_ratio),
        "slow_without_one_ratio": _json_number(rules.slow_without_one_ratio),
        "commit_lookback_months": rules.commit_lookback_months,
        "large_commit_lines": rules.large_commit_lines,
    }


def _period_value(period: PeriodValue, details: PrDetails | None) -> dict:
    result = {
        "months": period.months,
        "total": _json_number(period.total),
        "median": _json_number(period.median),
        "mean": _json_number(period.mean),
        "reason": period.reason,
    }
    if details is not None:
        result["details"] = {
            "hours_median": _json_number(details.hours_median),
            "hours_p90": _json_number(details.hours_p90),
            "quick": details.quick,
            "quick_rate": _json_number(details.quick_rate),
            "additions_median": _json_number(details.additions_median),
            "existing": {
                "count": details.existing_count,
                "hours_median": _json_number(details.existing_hours_median),
            },
            "reason": details.reason,
        }
    return result


def _metric(
    metric: GroupPrs | GroupLines, details: tuple[PrDetails | None, ...] = (None, None, None),
) -> dict:
    change = metric.change
    return {
        "periods": {
            "early": _period_value(metric.early, details[0]),
            "previous": _period_value(metric.previous, details[1]),
            "recent": _period_value(metric.recent, details[2]),
        },
        "change": {
            "judgment": change.judgment,
            "increased": change.increased,
            "small": change.small,
            "decreased": change.decreased,
            "certain": change.certain,
            "changed_by": change.changed_by,
            "changed_months": change.changed_months,
            "untestable": change.untestable,
        } if change is not None else None,
        "months": [
            {
                "month": month.month,
                "total": _json_number(month.total),
                "median": _json_number(month.median),
                "reason": month.reason,
            }
            for month in metric.months
        ],
    }


def _prs(prs: GroupPrs) -> dict:
    result = _metric(prs, (prs.early_details, prs.previous_details, prs.recent_details))
    result["repositories"] = {
        "existing_growth": _json_number(prs.repositories.existing_growth),
        "new_share": _json_number(prs.repositories.new_share),
        "reason": prs.repositories.reason,
    }
    result["slower"] = {"value": prs.slower.value, "reason": prs.slower.reason}
    return result


def _group(group: Group) -> dict:
    return {
        "ref": group.ref,
        "table": group.table,
        "people": group.people,
        "compared": group.compared,
        "reason": group.reason,
        "missing": [{"month": item.month, "material": item.material} for item in group.missing],
        "prs": _prs(group.prs) if group.prs is not None else None,
        "lines": _metric(group.lines) if group.lines is not None else None,
        "prs_and_lines_increased": group.prs_and_lines_increased,
    }


def write_cross_org_data(data: CrossOrgData, path: Path) -> None:
    """集計全体の UTF-8 JSON を同じディレクトリの一時ファイル経由で置き換える。"""
    payload = {
        "month": data.month,
        "rules": _rules(data.rules),
        "organizations": [_organization(org) for org in data.organizations],
        "groups": [_group(group) for group in data.groups],
        "issues": [
            {
                "month": issue.month,
                "ref": [issue.organization],
                "workspace": issue.workspace,
                "material": issue.material,
                "affects": issue.affects,
                "reason": issue.reason,
                "source_date": issue.source_date,
                "source_months": issue.source_months,
            }
            for issue in data.issues
        ],
    }
    payload["data_id"] = data_id(payload)
    content = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, content)
