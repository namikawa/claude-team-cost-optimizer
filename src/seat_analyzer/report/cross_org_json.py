"""組織をまたいだ集計を、印付きの数値ファイルに書く（設計書 §28.11）。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..cross_org import CrossOrgData, Organization, OrganizationMonth, Period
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


def write_cross_org_data(data: CrossOrgData, path: Path) -> None:
    """集計全体の UTF-8 JSON を同じディレクトリの一時ファイル経由で置き換える。"""
    payload = {
        "month": data.month,
        "organizations": [_organization(org) for org in data.organizations],
        "issues": [
            {
                "month": issue.month,
                "ref": [issue.organization],
                "workspace": issue.workspace,
                "material": issue.material,
                "affects": issue.affects,
                "reason": issue.reason,
                "source_date": issue.source_date,
            }
            for issue in data.issues
        ],
    }
    payload["data_id"] = data_id(payload)
    content = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, content)
