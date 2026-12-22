"""ユーザ×月の集計と、シート損益分岐判定（ヒステリシス・感度分析・センサリング）。"""

from __future__ import annotations

import calendar
import datetime as dt
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd

from .. import ingest, pricing
from ..calendar_months import judgment_window, previous_month as _prev_month
from ..product_usage import (
    ProductUsage,
    compute as compute_product_usage,
    find_org_service_prohibited,
)
from .credits import (
    _attach_credits_mode,
    _compute_e_distribution,
    _credit_integrity_warnings,
    _credit_reached_emails,
    _credit_summary,
    _drop_unused_credit_columns,
    _grant_candidates,
    _usage_credits_cfg,
)
from .midmonth import _compute_trend, _diff_active, _midmonth_diffs

if TYPE_CHECKING:  # 実行時の import は循環する（workspaces が analyze を呼ぶため）
    from .workspaces import WorkspaceContext

# モデル名を表示用に短縮する（claude-opus-4-8 → Opus 4.8, claude-fable-5 → Fable 5）
_MODEL_SHORT_RE = re.compile(r"(opus|sonnet|haiku|fable|mythos)-(\d+)(?:-(\d+))?", re.IGNORECASE)


def _short_model(name: str) -> str:
    """API モデル名を表示用の短縮形にする。判別できない場合は元の文字列を返す。"""
    m = _MODEL_SHORT_RE.search(str(name))
    if not m:
        return str(name)
    family = m.group(1).capitalize()
    version = m.group(2) + (f".{m.group(3)}" if m.group(3) else "")
    return f"{family} {version}"

SCENARIOS = ("low", "mid", "high")
SEAT_LABELS = {"standard": "Standard", "premium": "Premium",
               "unassigned": "未割当", "unknown": "不明"}

# 判定ステータス文字列（report パッケージの表示順・バッジ分岐と結合。値は変更しないこと）。
STATUS_CHANGE = "変更推奨"
STATUS_WATCH = "要観察"
STATUS_WATCH_WAIT = "要観察（データ蓄積待ち）"
STATUS_KEEP = "現状維持"
STATUS_UNKNOWN = "シート不明"
# 運用方針でシート種別が決まっている workspace（config の fixed_seat）のアカウント。
# 損益分岐で選び直す対象ではないので、未割当と同じく判定の対象外に置く
STATUS_FIXED_SEAT = "対象外（固定シート）"
# 主判定が V2 のとき、fixed_seat の無い副の Standard / Premium は種別を判定しない。
# 続けるか戻すかは人の層の継続判定が担う
STATUS_SECONDARY = "対象外（副スペース）"
STATUS_EXCLUDED = "対象外（シート未割当）"

# 速報モードの一次判断ラベル（report パッケージの表示順・バッジ分岐と結合。値は変更しないこと）。
LABEL_IDLE = "遊休候補"
LABEL_STD_CAND = "Standard候補"
LABEL_PREM_CONSIDER = "Premium検討"
LABEL_HOLD = "判断保留"
LABEL_PREM_OK = "Premium妥当"
LABEL_STD_OK = "Standard妥当"
LABEL_EXCLUDED = "対象外（未割当）"

# 速報モード: 観測需要がこの額 [USD] 未満なら「遊休候補」（数日〜半月でこの水準は実質未使用）
PREVIEW_IDLE_OBS_USD = 1.0

# Identity 証拠として取り出す列。spend・members のどちらも ingest が任意列を NA で
# 補完するため、入力 CSV に列が無くても常に存在する
_IDENTITY_COLUMNS = ("email", "account_uuid", "user_id")

# 対象月の spend を読まずに需要 0 として分析したとき、sources["spend"] に残す印。
# 採用ファイルのパスが入る位置なので、パスと取り違えない固定の文言にする
NO_USAGE_SOURCE = "(利用なしとして扱う)"

# 警告に例として載せるユーザの数（人数と併記する）
_LISTED_USERS = 5


def consecutive_complete_months(
    month: str, months: Collection[str], complete: Mapping[str, bool]
) -> tuple[str, ...]:
    """対象月から暦で遡り、全月そろった月が途切れずに続くあいだの月（昇順）。

    数えるのは months（その workspace の months_used）にあり、complete が True の月。
    欠月（months に無い月）と部分月（complete が False の月）でそこから先を数えない。
    complete に無い月は全月と確かめられないので、途切れる側に倒す。

    主の V1 判定（判定窓の月がすべてこの中に入るか）と、人の層の払い出し判定・継続判定の
    連続月数が、この1つの規則を使う。
    """
    available = set(months)
    found: list[str] = []
    cursor = month
    while cursor in available and complete.get(cursor, False):
        found.append(cursor)
        cursor = _prev_month(cursor)
    return tuple(reversed(found))


@dataclass(frozen=True)
class DecisionContext:
    """V2 判定の材料。ロード済みの明細から analyze() が組む（後段が spend を読み直さないため）。

    後段が spend を読み直すと、採用ファイルの選択と cost basis の解決が分析本体と
    食い違いうる。判定に使う月次の値は、この文脈に載せて1度の読み込みから配る。

    months は months_used（昇順・最後が対象月）、complete は月 → その月の spend が
    全月データか、aggregates は月 → aggregate_month の結果、identity_rows は対象月の
    Identity 証拠行（email・account_uuid・user_id の3列）。
    """

    months: tuple[str, ...]
    complete: dict[str, bool]
    aggregates: dict[str, pd.DataFrame]
    identity_rows: pd.DataFrame


@dataclass
class AnalysisResult:
    month: str
    users: pd.DataFrame
    summary: dict
    org: str  # 組織名（input/<組織名>/ のディレクトリ名。レポートの表題・出力先に使う）
    warnings: list[str] = field(default_factory=list)
    months_used: list[str] = field(default_factory=list)
    sources: dict = field(default_factory=dict)
    # 前月からの変化・月次推移（初月は None）。report が「## 前月からの変化」を描画する
    trend: dict | None = None
    # 月中の利用推移（同一月の複数スナップショット差分。1つ以下なら None）
    snapshot: dict | None = None
    # 月中の Claude Code 活動（code-analytics スナップショット差分。1つ以下なら None）
    code_diff: dict | None = None
    # 月中のメンバー変動（members 単日スナップショット差分。1つ以下なら None）
    member_changes: dict | None = None
    # シートが吸収した量の実測（E = API換算需要 − 実課金）。実課金発生ユーザがいなければ None
    e_distribution: dict | None = None
    # 追加クレジット付与候補（昇格前に上限つきクレジットで課金実測を薦めるユーザ）
    grant_candidates: list = field(default_factory=list)
    # 追加クレジットの設定確認（V1 は常に空）
    credit_reviews: list = field(default_factory=list)
    # 対象月の product 利用特徴量（費用は全 product・活用は Code。判定には使わない）
    product_usage: ProductUsage | None = None
    # V2 判定の材料（decision_context=True で分析したときだけ入る）
    decision_context: DecisionContext | None = None
    # 月 → ユーザ×月集計（aggregate_month の結果）。この分析で読んだ履歴そのもので、
    # 複数 workspace の組織で人ごとに月別の需要を束ね直す側が読む（V1 の判定・出力は
    # users と summary だけを見るので、ここを読んでも成果物は変わらない）
    monthly: dict[str, pd.DataFrame] = field(default_factory=dict)
    # 月 → その月の spend が全月データか（この workspace 自身の値。DecisionContext.complete
    # と同じ値で、decision_context の有無によらず入る）。副の欠け・部分月を主の判定に
    # 含めるのは主の V1 判定の材料の中だけで、ここには載せない
    complete: dict[str, bool] = field(default_factory=dict)


def _seat_cost(api_cost: float, seat: str, scenario: str, cfg: dict) -> float:
    seat_cfg = cfg["seats"][seat]
    allowance = float(seat_cfg["allowance_usd"][scenario])
    return float(seat_cfg["price_usd"]) + max(0.0, api_cost - allowance)


def _recommend(api_cost: float, scenario: str, cfg: dict) -> tuple[str, float, float]:
    cost_std = _seat_cost(api_cost, "standard", scenario, cfg)
    cost_prem = _seat_cost(api_cost, "premium", scenario, cfg)
    rec = "standard" if cost_std <= cost_prem else "premium"
    return rec, cost_std, cost_prem


def _costs_for_current_seat(
    seat: str,
    api_cost: float,
    billed: float,
    scenario: str,
    cfg: dict,
) -> tuple[str, float, float]:
    """現シートは観測実績、変更先は allowance モデルで試算する。

    従量課金が有効な組織では billed（実課金）が「そのシートでの実コスト」の
    観測値であり、allowance 推定より信頼できる。変更先のコストは観測できない
    ため allowance モデルで試算するが、込み量の大小関係
    （Standard の込み量 ≤ Premium の込み量）から観測値で上下に拘束する:
      - Standard ユーザ → Premium に変えた場合の超過課金 ≤ 現在の実課金
      - Premium ユーザ → Standard に変えた場合の超過課金 ≥ 現在の実課金
    """
    std_price = float(cfg["seats"]["standard"]["price_usd"])
    prem_price = float(cfg["seats"]["premium"]["price_usd"])
    cost_std = _seat_cost(api_cost, "standard", scenario, cfg)
    cost_prem = _seat_cost(api_cost, "premium", scenario, cfg)
    if seat == "standard":
        cost_std = std_price + billed
        cost_prem = prem_price + min(cost_prem - prem_price, billed)
    elif seat == "premium":
        cost_prem = prem_price + billed
        cost_std = std_price + max(cost_std - std_price, billed)
    rec = "standard" if cost_std <= cost_prem else "premium"
    return rec, cost_std, cost_prem


def aggregate_month(spend_df: pd.DataFrame) -> pd.DataFrame:
    """スペンド明細（apply_cost_basis 適用済み・billed_usd 必須）→ ユーザ単位の月次集計。"""
    agg_spec = {
        "api_cost": ("cost_usd", "sum"),
        "prompt_tokens": ("prompt_tokens", "sum"),
        "completion_tokens": ("completion_tokens", "sum"),
        "billed": ("billed_usd", "sum"),
    }
    grouped = spend_df.groupby("email").agg(**agg_spec)
    if grouped.empty:
        # 行が1つも無い明細（利用が無かった月）。groupby().apply() はグループが1つも
        # 無いと空の DataFrame を返し、構成比の列へ代入できないため、列の形だけを揃える。
        # 列の有無の規則は行がある場合と同じにする（product 列が無ければ作らない）
        if "product" in spend_df.columns:
            grouped["product_breakdown"] = pd.Series([], index=grouped.index, dtype="object")
        grouped["model_breakdown"] = pd.Series([], index=grouped.index, dtype="object")
        return grouped.reset_index()

    if "product" in spend_df.columns:
        # product 構成比は「利用回数（リクエスト数）」基準。Cowork/Chat は API コストが
        # 小さくコスト基準だと埋もれるため、回数で見えるようにする。requests が無ければ
        # 明細行数で代替する
        weight_col = "requests" if "requests" in spend_df.columns else None
        tmp = spend_df.assign(_pw=spend_df[weight_col].fillna(0) if weight_col else 1.0)

        def product_bd(g: pd.DataFrame) -> str:
            # groupby の結果は product 昇順。安定ソートなら同率の product はその昇順のまま
            # 残るので、構成比の表示順が実行環境によらず一意に決まる
            by_product = g.groupby("product")["_pw"].sum().sort_values(
                ascending=False, kind="stable")
            total = by_product.sum()
            if total <= 0:
                return ""
            return " / ".join(f"{p} {v / total:.0%}" for p, v in by_product.items() if v / total >= 0.01)

        grouped["product_breakdown"] = (
            tmp.groupby("email")[["product", "_pw"]].apply(product_bd)
        )

    # model は load_spend の必須カラムのため常に存在する
    tmp = spend_df.assign(
        _tok=spend_df["prompt_tokens"].fillna(0) + spend_df["completion_tokens"].fillna(0)
    )

    def model_bd(g: pd.DataFrame) -> str:
        # モデル利用割合はトークン量（input+output）基準。寄与降順・1%未満は集約。
        # groupby の結果は model 昇順で、安定ソートなら同率のモデルはその昇順のまま残るので、
        # 表示順が実行環境によらず一意に決まる
        by_model = g.groupby("model")["_tok"].sum().sort_values(ascending=False, kind="stable")
        total = by_model.sum()
        if total <= 0:
            return ""
        return " / ".join(
            f"{_short_model(m)} {v / total:.0%}"
            for m, v in by_model.items() if v / total >= 0.01
        )

    grouped["model_breakdown"] = (
        tmp.groupby("email")[["model", "_tok"]].apply(model_bd)
    )
    return grouped.reset_index()


@dataclass(frozen=True)
class _SpendHistory:
    """分析用に読み込み・価格適用を済ませたスペンド履歴。

    complete は月 → その月の spend が全月データか（ファイル名の期間が暦日数に届いて
    いれば全月。期間の無い命名は従来どおり全月として扱う）。

    identity_rows は V2 判定の Identity 証拠行で、要求されたときだけ埋まる。
    product_usage は対象月の可視化に使う特徴量。
    """

    monthly: dict[str, pd.DataFrame]
    sources: dict[str, str]
    warnings: list[str]
    basis: str
    org_usage: dict
    product_usage: ProductUsage
    complete: dict[str, bool]
    identity_rows: pd.DataFrame | None


def _load_spend_history(
    input_dir: Path,
    month: str,
    months_used: list[str],
    cfg: dict,
    *,
    snapshot_active: bool,
    decision_context: bool = False,
    assume_no_usage: bool = False,
    window: Collection[str] = (),
    decision_version: str = "v1",
) -> _SpendHistory:
    """対象月までのスペンドを読み、全月へ同じ需要基準を適用する。

    decision_context=True のときだけ、V2 判定の材料（対象月の Identity 証拠行）も
    併せて組み立てる。

    assume_no_usage=True は対象月のファイルを読まず、空の明細（＝需要 0 の観測）で
    代替する。過去月は従来どおりファイルから読む。

    window は V1 の判定窓の月で、部分月の警告の文言を窓の内外で分けるためだけに使う。
    decision_version が v2 なら、部分月の警告は観測の事実だけを伝える。
    """
    warnings: list[str] = []
    raw: dict[str, pd.DataFrame] = {}
    sources: dict[str, str] = {}
    complete: dict[str, bool] = {}
    for current_month in months_used:
        if assume_no_usage and current_month == month:
            raw[current_month] = pricing.add_computed_cost(ingest.empty_spend(), cfg)
            sources[current_month] = NO_USAGE_SOURCE
            # 利用が無かった月そのものなので、部分月ではなく全月の観測として扱う
            complete[current_month] = True
            warnings.append(
                f"{current_month} のスペンドレポートが無いため、需要 0（利用なし）として"
                "分析しています"
            )
            continue
        result = ingest.load_spend(
            input_dir,
            current_month,
            cfg,
            snapshot_active=snapshot_active and current_month == month,
        )
        warnings.extend(result.warnings)
        sources[current_month] = str(result.source)
        raw[current_month] = pricing.add_computed_cost(result.df, cfg)

        # ファイル名の期間が全月に満たない場合、月額前提の判定が歪む（過小評価）ので、
        # 判定窓に入るあいだは変更推奨を出さない（analyze の判定窓の検査が complete を読む）
        complete[current_month] = True
        period = ingest.file_period(result.source)
        if period is not None and period.days is not None:
            year, mon = (int(part) for part in current_month.split("-"))
            if period.days < calendar.monthrange(year, mon)[1]:
                complete[current_month] = False
                observed = (
                    f"{result.source.name}: {current_month} は部分月データ"
                    f"（{period.start:%m-%d}〜{period.end:%m-%d} の {period.days}日分）"
                )
                if decision_version == "v2":
                    warnings.append(f"{observed}です")
                else:
                    warnings.append(
                        f"{observed}のため、この月が判定窓に入るあいだは変更推奨を出しません。"
                        "月中の一次判断には --preview を利用してください"
                        if current_month in window else
                        f"{observed}です。判定窓の外の月なので変更推奨の判定には使っていません"
                    )

    warnings.extend(
        _warn_model_prices(
            pd.concat([df["model"] for df in raw.values()]).unique(), cfg
        )
    )

    target_user_rows = raw[month][raw[month]["email"].str.contains("@", na=False)]
    # 需要基準は全月へ同じものを適用するため、行のある月から決める。対象月を需要 0 と
    # して扱う場合に空の明細から決めると、過去月の spend 列の意味まで取り違えたまま
    # 全月に適用されるので、直近の行がある月へ遡る
    basis_rows = target_user_rows
    if assume_no_usage:
        for past_month in reversed([m for m in months_used if m != month]):
            past_rows = raw[past_month][raw[past_month]["email"].str.contains("@", na=False)]
            if not past_rows.empty:
                basis_rows = past_rows
                break
    basis, basis_notes = pricing.resolve_cost_basis(basis_rows, cfg)
    warnings.extend(basis_notes)

    monthly: dict[str, pd.DataFrame] = {}
    org_usage: dict = {}
    product_usage: ProductUsage | None = None
    for current_month, raw_df in raw.items():
        df = pricing.apply_cost_basis(raw_df, basis)
        # 行が無い月に突合を掛けると「spend 列が無い」と同じ結果になるため対象外にする
        if current_month == month and basis == "net_spend" and not df.empty:
            warnings.extend(pricing.validate_spend(df, cfg))

        # ユーザ非帰属の組織利用（例: "(org service usage)" の Code Review 等）は
        # シート判定の対象外として分離し、別枠で計上する
        is_user = df["email"].str.contains("@", na=False)
        org_df = df[~is_user]
        if current_month == month and not org_df.empty:
            org_usage = {
                "cost_usd": round(float(org_df["billed_usd"].sum()), 2),
                "by_product": (
                    {
                        str(key): round(float(value), 2)
                        for key, value in org_df.groupby("product")["billed_usd"]
                        .sum()
                        .items()
                    }
                    if "product" in org_df.columns
                    else {}
                ),
            }
        if current_month == month:
            # 価格適用済みの明細から一度だけ計算する（後段が spend を読み直すと
            # cost basis や採用ファイルが分析本体と食い違いうるため）
            product_usage = compute_product_usage(
                df[is_user], cfg["product_policy"]
            )
            # 禁止 product の観測は判定対象のユーザ行に限らず報告する。特徴量は
            # ユーザ行だけで計算するので、組織サービス利用行の分をここで足す
            org_issue = find_org_service_prohibited(org_df, cfg["product_policy"])
            if org_issue is not None:
                product_usage = ProductUsage(
                    features=product_usage.features,
                    issues=[*product_usage.issues, org_issue],
                )
        monthly[current_month] = aggregate_month(df[is_user])

    # 対象月の存在は呼び出し側で検証済みなので、通常は到達しない内部不変条件。
    if product_usage is None:  # pragma: no cover
        raise AssertionError("対象月の product usage が構築されていません")
    return _SpendHistory(
        monthly=monthly,
        sources=sources,
        warnings=warnings,
        basis=basis,
        org_usage=org_usage,
        product_usage=product_usage,
        complete=complete,
        identity_rows=(
            target_user_rows[list(_IDENTITY_COLUMNS)] if decision_context else None
        ),
    )


def _min_saving(cfg: dict) -> float:
    """変更推奨に必要な最小削減額（シート差額 × decision.buffer_ratio）。"""
    seat_diff = (float(cfg["seats"]["premium"]["price_usd"])
                 - float(cfg["seats"]["standard"]["price_usd"]))
    return float(cfg["decision"]["buffer_ratio"]) * seat_diff


def credit_limit_for(column_value: float | None,
                     workspace: WorkspaceContext | None) -> float:
    """アカウントの追加クレジット上限 κ を解決する（不明は NaN）。

    主 workspace（単一 workspace の組織を含む）は members-info の列を読み、未記入の
    ときだけ workspace の既定値を使う。副 workspace は列を読まず既定値を使う（列は
    主の設定で、副のアカウントの上限ではないため）。

    「アカウント → κ」の解決はこの1関数に閉じる。副でも人ごとに上限が違う運用に
    なったときの上書き（<workspace>/members-info.csv）は、この関数の引数の中で解決
    できる形にしておく（呼び出し側は変えない）。
    """
    default = (
        float("nan") if workspace is None or workspace.credit_limit_default_usd is None
        else float(workspace.credit_limit_default_usd)
    )
    if workspace is not None and not workspace.primary:
        return default
    if column_value is None or pd.isna(column_value):
        return default
    return float(column_value)


def _merge_members_info(users: pd.DataFrame, input_dir: Path, cfg: dict,
                        sources: dict, month: str | None = None,
                        workspace: WorkspaceContext | None = None) -> list[str]:
    """任意ファイル members-info の department/team/role/note/credit_limit_usd を users に付与する。

    未登録メンバーは空文字列（credit_limit_usd は κ の既定値、無ければ NaN）。
    members-info にだけ居るメールは行を追加しない。ファイルが読めた場合のみ
    sources["members_info"] にパスを記録し、ロード時の警告（スナップショット解決・
    不正な上限値）と未登録ユーザの警告を返す。
    未登録の警告はファイルが読めた場合のみ（任意ファイルのため未使用の組織では出さない）。

    input_dir は members-info を置くディレクトリ（複数 workspace の組織では組織直下）。
    """
    info_result = ingest.load_members_info(input_dir, cfg, month=month)
    if info_result is None:
        for col in ("department", "team", "role", "note"):
            users[col] = ""
        users["credit_limit_usd"] = credit_limit_for(None, workspace)
        return []
    sources["members_info"] = str(info_result.source)
    info = info_result.df.set_index("email")
    for col in ("department", "team", "role", "note"):
        users[col] = users["email"].map(info[col]).fillna("") if col in info.columns else ""
    # 部署・チームは兼務（複数所属）を正規化した表示文字列で保持する（集計時に再分割）
    for col in ("department", "team"):
        users[col] = users[col].map(ingest.normalize_affiliations)
    column = (
        users["email"].map(info["credit_limit_usd"]).astype(float)
        if "credit_limit_usd" in info.columns
        else pd.Series(float("nan"), index=users.index)
    )
    users["credit_limit_usd"] = column.map(lambda v: credit_limit_for(v, workspace))
    # 管理画面へのメンバー追加に members-info の追記が追従していないと部署別サマリの
    # 人数が実態とズレるため、分析対象なのに members-info に行が無いユーザを通知する
    unregistered = sorted(set(users["email"]) - set(info.index))
    if not unregistered:
        return info_result.warnings
    return [
        *info_result.warnings,
        (f"members-info.csv に未登録のユーザ {len(unregistered)} 名: {unregistered}"
         "（部署・チーム・職種が空欄で集計されるため追記を推奨）"),
    ]


def _merge_code_analytics(users: pd.DataFrame,
                          code_result: ingest.LoadResult | None) -> None:
    """活用度（Claude Code 貢献データ）の列を users に結合する（正式・速報で共通）。

    ファイルが無い組織（code_result が None）や列を持たない CSV では列を足さない。
    列の有無がそのままレポートの LoC 列の出し分けになるので、0 で埋めた列を作らない。
    """
    if code_result is None:
        return
    cc = code_result.df.set_index("email")
    for col in ("prs_with_cc", "loc_with_cc"):
        if col in cc.columns:
            users[col] = users["email"].map(cc[col]).fillna(0).astype(int)


def _code_asof(path: Path) -> str | None:
    """採用した code-analytics ファイルの観測時点 "YYYY-MM-DD"（読めなければ None）。

    LoC は累積値で、その累積がいつまでの分かはファイル名の期間からしか分からない。
    単日スナップショット（kind=date）はその日、期間（kind=range）は末日が時点になる。
    月のみの命名（kind=month）は時点が決まらないので None を返す（推測して日付を
    書くと、実際より新しい・古い時点を断定することになる）。
    """
    period = ingest.file_period(path)
    if period is None or period.end is None:
        return None
    return f"{period.end:%Y-%m-%d}"


def _detail_columns(row) -> dict:
    """詳細利用状況の列（トークン数・モデル割合・product構成）。利用の無いユーザは 0 と空。"""
    return {
        "prompt_tokens": int(row["prompt_tokens"]) if row is not None else 0,
        "completion_tokens": int(row["completion_tokens"]) if row is not None else 0,
        "product_breakdown": (
            str(row["product_breakdown"])
            if row is not None and "product_breakdown" in row.index else ""
        ),
        # model は必須カラムのため row があれば model_breakdown は常に存在する
        "model_breakdown": str(row["model_breakdown"]) if row is not None else "",
    }


@dataclass(frozen=True)
class _AnalysisContext:
    """ユーザごとの正式判定で共有する、前処理済みの設定と月次表。

    fixed_seat は、その workspace のシート種別が運用方針で固定されている場合の種別
    （config の fixed_seat。単一 workspace の組織では常に None）。

    window は判定窓の月（昇順・最後が対象月）。window_ready は判定窓の月がすべて
    暦で連続し全月そろっているか（欠月・部分月・副の欠けがあれば False）、held は
    判定窓のあいだに加入・シート種別の変更が members で確かめられた email。
    window_ready が False の組織の全員と held の人は、推奨が現シートと違っても
    変更推奨を出さず「要観察（データ蓄積待ち）」にする。
    """

    cfg: dict
    monthly_by_email: dict[str, pd.DataFrame]
    censoring_margin: float
    min_saving: float
    standard_allowance_mid: float
    window: tuple[str, ...]
    window_ready: bool = True
    held: frozenset[str] = frozenset()
    fixed_seat: str | None = None


def _hysteresis_status(
    email: str,
    seat: str,
    recommendation: str,
    context: _AnalysisContext,
) -> str:
    """判定窓の各月の推奨と削減額から正式判定のステータスを返す。

    判定窓が揃っていない組織と、判定窓のあいだに加入・シート種別の変更があった人は、
    推奨が現シートと違えば保留（要観察（データ蓄積待ち））にする。
    """
    if seat == "unknown":
        return STATUS_UNKNOWN
    if recommendation == seat:
        return STATUS_KEEP
    if not context.window_ready or email in context.held:
        return STATUS_WATCH_WAIT

    checks = []
    for current_month in context.window:
        monthly = context.monthly_by_email[current_month]
        if email in monthly.index:
            api_cost = float(monthly.loc[email, "api_cost"])
            billed = float(monthly.loc[email, "billed"])
        else:
            api_cost, billed = 0.0, 0.0
        rec, cost_std, cost_prem = _costs_for_current_seat(
            seat, api_cost, billed, "mid", context.cfg
        )
        current_cost = cost_std if seat == "standard" else cost_prem
        saving = current_cost - min(cost_std, cost_prem)
        checks.append(rec == recommendation and saving >= context.min_saving)
    return STATUS_CHANGE if all(checks) else STATUS_WATCH


def _analysis_row(
    email: str,
    seat: str,
    monthly_row: pd.Series | None,
    context: _AnalysisContext,
) -> dict:
    """正式分析のユーザ1名ぶんの出力行を組み立てる。

    この行から作る users DataFrame は固定カラム（下記キー）を常に持つ。任意なのは
    code-analytics 由来の prs_with_cc / loc_with_cc のみ。
    """
    api_cost = float(monthly_row["api_cost"]) if monthly_row is not None else 0.0
    # billed は aggregate_month が常に付与するため row があれば必ず存在する
    billed = float(monthly_row["billed"]) if monthly_row is not None else 0.0

    if seat == "unassigned":
        # 意図的な未割当（別組織でアサイン済み・管理者等）は損益分岐判定の対象外。
        # シート料 $0 の現状が最安のため、推奨もコスト試算も行わない
        nan = float("nan")
        recommendation, cost_std, cost_prem = "unassigned", nan, nan
        rec_low = rec_high = "unassigned"
        current_cost, saving = nan, nan
        status, confidence = STATUS_EXCLUDED, "—"
        censored = False
    elif context.fixed_seat is not None and seat in ("standard", "premium"):
        # シート種別が運用方針で決まっている workspace のアカウント。選び直す対象では
        # ないので推奨・削減額・上限フラグを出さない。現状費用（シート料＋実課金）は
        # 組織のシート費として数えるため残す
        nan = float("nan")
        recommendation, cost_std, cost_prem = seat, nan, nan
        rec_low = rec_high = seat
        current_cost = float(context.cfg["seats"][seat]["price_usd"]) + billed
        saving = nan
        status, confidence = STATUS_FIXED_SEAT, "—"
        censored = False
    else:
        recommendations = {
            scenario: _costs_for_current_seat(
                seat, api_cost, billed, scenario, context.cfg
            )
            for scenario in SCENARIOS
        }
        recommendation, cost_std, cost_prem = recommendations["mid"]
        rec_low, rec_high = recommendations["low"][0], recommendations["high"][0]

        if seat == "standard":
            current_cost = cost_std
        elif seat == "premium":
            current_cost = cost_prem
        else:
            current_cost = float("nan")
        saving = current_cost - min(cost_std, cost_prem)

        status = _hysteresis_status(email, seat, recommendation, context)
        agree = sum(
            recommendations[scenario][0] == recommendation
            for scenario in ("low", "high")
        )
        confidence = {2: "高", 1: "中", 0: "低"}[agree]
        # 実課金ゼロなのに需要が込み量推定に迫る Standard ユーザ:
        # 「実効込み量が推定より大きい」か「上限で止められた」かの要確認フラグ
        censored = (
            seat == "standard"
            and billed == 0.0
            and api_cost
            >= context.censoring_margin * context.standard_allowance_mid
        )

    return {
        "email": email,
        "current_seat": seat,
        "api_cost_usd": round(api_cost, 2),
        "cost_if_standard_usd": round(cost_std, 2),
        "cost_if_premium_usd": round(cost_prem, 2),
        "cost_current_usd": (
            round(current_cost, 2) if not pd.isna(current_cost) else None
        ),
        "recommended_seat": recommendation,
        "monthly_saving_usd": round(saving, 2) if not pd.isna(saving) else None,
        "status": status,
        "confidence": confidence,
        "rec_low": rec_low,
        "rec_high": rec_high,
        "cap_suspected": censored,
        "billed_extra_usd": round(billed, 2),
        **_detail_columns(monthly_row),
    }


def _build_analysis_users(
    monthly: dict[str, pd.DataFrame],
    months_used: list[str],
    emails: list[str],
    seat_by_email: dict[str, str],
    cfg: dict,
    fixed_seat: str | None = None,
    *,
    window_ready: bool = True,
    held: Collection[str] = (),
) -> tuple[pd.DataFrame, int]:
    """月次表を索引化し、正式分析の全ユーザ行を構築する。

    monthly は月 → aggregate_month の結果。判定に使う需要をこの表が決めるので、
    月別に束ね直した表を渡せば、その値で判定し直せる。window_ready と held は
    判定を保留する条件（_AnalysisContext の同名の値）。
    """
    decision_cfg = cfg["decision"]
    hysteresis_months = int(decision_cfg["hysteresis_months"])
    monthly_by_email = {
        current_month: frame.set_index("email")
        for current_month, frame in monthly.items()
    }
    context = _AnalysisContext(
        cfg=cfg,
        monthly_by_email=monthly_by_email,
        censoring_margin=float(decision_cfg["censoring_margin"]),
        min_saving=_min_saving(cfg),
        standard_allowance_mid=float(
            cfg["seats"]["standard"]["allowance_usd"]["mid"]
        ),
        window=judgment_window(months_used[-1], hysteresis_months),
        window_ready=window_ready,
        held=frozenset(held),
        fixed_seat=fixed_seat,
    )
    target = monthly_by_email[months_used[-1]]
    rows = [
        _analysis_row(
            email,
            seat_by_email.get(email, "unknown"),
            target.loc[email] if email in target.index else None,
            context,
        )
        for email in emails
    ]
    users = pd.DataFrame(rows) if rows else _empty_analysis_users(context)
    return users, hysteresis_months


def add_demand(
    monthly: dict[str, pd.DataFrame],
    months_used: list[str],
    extra_demand: Sequence[Mapping[str, pd.DataFrame]],
) -> dict[str, pd.DataFrame]:
    """主の月次表に、他 workspace の同じ月の需要（api_cost）を email ごとに足す。

    足すのは需要だけで、実課金・トークン・構成比は主のアカウントの値のまま残す
    （そのシートの費用と設定は主のものなので、合算してよいのは需要だけ）。主の表に
    行が無い月・email は需要だけを持つ行として足し、主の月に無い月は無視する。
    入力の表は変更せず、行は email 昇順で返す。
    """
    merged: dict[str, pd.DataFrame] = {}
    for current_month in months_used:
        frame = monthly[current_month]
        added: dict[str, float] = {}
        for extra in extra_demand:
            other = extra.get(current_month)
            if other is None or other.empty:
                continue
            for email, api_cost in zip(other["email"], other["api_cost"], strict=False):
                added[str(email)] = added.get(str(email), 0.0) + float(api_cost)
        if not added:
            merged[current_month] = frame
            continue
        df = frame.copy()
        df["api_cost"] = df["api_cost"] + df["email"].map(added).fillna(0.0)
        new_emails = sorted(set(added) - set(df["email"].astype(str)))
        if new_emails:
            df = pd.concat(
                [df, pd.DataFrame([_demand_only_row(email, added[email], frame.columns)
                                   for email in new_emails])],
                ignore_index=True,
            )
        merged[current_month] = df.sort_values("email").reset_index(drop=True)
    return merged


def _demand_only_row(email: str, api_cost: float, columns) -> dict:
    """需要だけを持つ月次行（他 workspace にしか利用が無い月の埋め合わせ）。

    実課金とトークンは主のアカウントで観測されていないので 0、構成比は主の明細から
    導けないので空にする。列の有無は主の表に合わせる。
    """
    row = {"email": email, "api_cost": api_cost, "billed": 0.0,
           "prompt_tokens": 0, "completion_tokens": 0}
    for col in ("product_breakdown", "model_breakdown"):
        if col in columns:
            row[col] = ""
    return {col: row[col] for col in columns if col in row}


def _own_demand_users(users: pd.DataFrame, month_agg: pd.DataFrame) -> pd.DataFrame:
    """需要列をそのアカウント自身の観測へ差し替えた users の複製。

    合算需要で判定した users から、アカウント固有の量（シートが吸収した量 E・
    未割当なのに利用があるという不整合）を見るために使う。
    """
    own = month_agg.set_index("email")["api_cost"]
    copy = users.copy()
    copy["api_cost_usd"] = [
        round(float(own[email]), 2) if email in own.index else 0.0
        for email in copy["email"]
    ]
    return copy


def own_demand_users(result: AnalysisResult) -> pd.DataFrame:
    """分析結果の users を、需要列だけそのアカウント自身の観測に差し替えた複製。

    複数アカウント保有者の主の行は需要列が全 workspace の合算（判定に使う値）なので、
    アカウントごとの観測を並べる表（詳細利用状況・ユーザ別の棒・組織内の分布）はこちらを
    読む。他 workspace の需要を足していない結果では users と同じ値になる。
    """
    month_agg = result.monthly.get(result.month)
    if month_agg is None:
        # 月次表を持たない結果（手で組んだもの等）は合算もしていないので users のまま
        return result.users.copy()
    return _own_demand_users(result.users, month_agg)


def _warn_fixed_seat_mismatch(users: pd.DataFrame,
                              workspace: WorkspaceContext | None) -> list[str]:
    """シート種別を固定した workspace に、固定と違う種別のアカウントがある場合の警告。

    判定は変えない（固定シートの workspace のアカウントは種別によらず判定の対象外）。
    払い出しの運用と管理画面の設定が食い違っている可能性を実行者へ知らせるだけ。
    """
    if workspace is None or workspace.fixed_seat is None:
        return []
    other = next(
        (seat for seat in ("standard", "premium") if seat != workspace.fixed_seat), None)
    if other is None:
        return []
    found = sorted(users.loc[users["current_seat"] == other, "email"].astype(str))
    if not found:
        return []
    return [
        (f"workspace {workspace.name} は {SEAT_LABELS[workspace.fixed_seat]} 固定の方針ですが"
         f" {SEAT_LABELS[other]} のアカウントが {len(found)} 名います: {found[:5]}")
    ]


def _secondary_gap(result: AnalysisResult, month: str) -> str | None:
    """副 workspace のその月が、主の判定から見て欠けているか（"missing" / "partial" / None）。

    副の months_used の最古の月より前は、副が始まる前の月なので欠けとみなさない。
    --allow-missing-workspace で需要 0 とした対象月は全月の観測（complete=True）なので
    欠けに当たらない。
    """
    if not result.months_used or month < min(result.months_used):
        return None
    if month not in result.months_used:
        return "missing"
    if not result.complete.get(month, False):
        return "partial"
    return None


def _judged_complete(
    months_used: Sequence[str],
    complete: Mapping[str, bool],
    secondary_results: Mapping[str, AnalysisResult],
) -> dict[str, bool]:
    """主の V1 判定の材料にする月ごとの完全性（主自身の値に副の欠け・部分月を重ねる）。

    副のどれかがその月に欠け・部分月なら、主のその月を揃っていない月として扱う。副に
    アカウントがある人かどうかは見分けない（組織単位）。合わせた値は判定の材料の中だけで
    使い、AnalysisResult・DecisionContext には workspace 自身の値を載せる。
    """
    return {
        current_month: bool(complete.get(current_month, False)) and all(
            _secondary_gap(result, current_month) is None
            for result in secondary_results.values()
        )
        for current_month in months_used
    }


def _window_warnings(
    window: Sequence[str],
    months_used: Sequence[str],
    secondary_results: Mapping[str, AnalysisResult],
) -> list[str]:
    """判定窓の欠月・副の欠けで変更推奨を出していないことの警告（主の部分月はロード時に出す）。

    主の欠月は months_used の最古の月以降の月だけを挙げる（それより前の月が無いのは
    データの蓄積が足りないだけで、従来どおり警告しない）。
    """
    span = f"判定窓（{window[0]}〜{window[-1]}）"
    warnings: list[str] = []
    gaps = [m for m in window if m not in months_used and m >= months_used[0]]
    if gaps:
        warnings.append(
            f"{span}のうち {'/'.join(gaps)} のスペンドレポートが無いため、変更推奨を"
            f"出していません（推奨が現シートと違うユーザは「{STATUS_WATCH_WAIT}」）"
        )
    details = []
    for name, result in secondary_results.items():
        found = [(m, _secondary_gap(result, m)) for m in window]
        missing = [m for m, gap in found if gap == "missing"]
        partial = [m for m, gap in found if gap == "partial"]
        parts = [
            *([f"{'/'.join(missing)} が無い"] if missing else []),
            *([f"{'/'.join(partial)} が部分月"] if partial else []),
        ]
        if parts:
            details.append(f"{name} は {'・'.join(parts)}")
    if details:
        warnings.append(
            f"{span}で副 workspace のスペンドレポートがそろっていないため、変更推奨を"
            f"出していません（{' / '.join(details)}）"
        )
    return warnings


def _seat_history_held(
    input_dir: Path,
    window_start: str,
    adopted: Path,
    seat_by_email: Mapping[str, str],
    cfg: dict,
) -> frozenset[str]:
    """判定窓のあいだに加入・シート種別の変更があったと members で確かめられた email。

    見るのは、判定窓の最初の月の1日以前で代表日が最も新しいファイル（同じ代表日の
    ファイルはすべて）から、対象月の分析で採用したファイル（adopted）までの範囲に代表日が
    入る members。代表日はファイルの期間の終わり（単日はその日、月のみはその月の末日。
    採用ファイルを選ぶ ingest._nearest_to_month_end と同じ）。1日以前のファイルが無ければ、
    採用ファイルの代表日以前の全ファイルを見る。範囲内のどれか1つで、その人が居ない・
    シート種別が対象月と違えば保留の対象にする。対象は対象月のシートが Standard /
    Premium の人。範囲のファイルは警告を出さずに読む（警告は分析本体の採用ファイルの分だけ）。

    過去月ごとに月末に最も近い1ファイルを選ぶ形にしないのは、月末直前と翌月1日の
    ファイルがあると前月の分に翌月1日のファイルが選ばれ、1日付の加入を前月から在籍と
    読むため。判定窓の始まり以前の members が無いと、加入はその範囲で見つけられない。
    """
    targets = {
        str(email): seat for email, seat in seat_by_email.items()
        if seat in ingest.ASSIGNED_SEAT_TYPES
    }
    adopted_period = ingest.file_period(adopted)
    if not targets or adopted_period is None:
        return frozenset()
    adopted_day = adopted_period.interval()[1]
    year, mon = (int(part) for part in window_start.split("-"))
    first_day = dt.date(year, mon, 1)
    entries = [
        (period.interval()[1], path) for period, path in ingest.member_periods(input_dir)
    ]
    before = [day for day, _ in entries if day <= first_day]
    start = max(before) if before else None
    held: set[str] = set()
    for day, path in entries:
        if day > adopted_day or (start is not None and day < start):
            continue
        frame = ingest.load_members_file(path, cfg)
        seen = dict(zip(frame["email"].astype(str), frame["seat_type"], strict=True))
        held.update(email for email, seat in targets.items() if seen.get(email) != seat)
    return frozenset(held)


def _warn_seat_history_held(held: Sequence[str]) -> list[str]:
    """判定窓のあいだの加入・シート種別の変更で保留したユーザの警告（無ければ空）。"""
    if not held:
        return []
    return [
        (f"判定窓のあいだに加入・シート種別の変更があったユーザ {len(held)} 名は変更推奨を"
         f"出していません（「{STATUS_WATCH_WAIT}」）: {list(held[:_LISTED_USERS])}")
    ]


def _empty_analysis_users(context: _AnalysisContext) -> pd.DataFrame:
    """ユーザが1人も居ないときの users（列・並び・型を通常の行と揃えた0行の表）。

    行から作る DataFrame は行が無いと列も持たず、members-info の結合・サマリ・分布が
    列を前提にしているため落ちる。列名をここへ書き写すと _analysis_row との二重管理に
    なるので、捨てる雛形行を1つ作ってその形だけを借りる。固定シートの分岐は列の型が
    変わる（コスト列が欠損になる）ので、雛形は常に通常の判定の形で作る。
    """
    template = _analysis_row("", "standard", None, replace(context, fixed_seat=None))
    return pd.DataFrame([template]).iloc[:0]


def analyze(
    input_dir: str | Path,
    month: str,
    cfg: dict,
    org: str,
    *,
    decision_context: bool = False,
    decision_version: str = "v1",
    workspace: WorkspaceContext | None = None,
    members_info_dir: str | Path | None = None,
    assume_no_usage: bool = False,
    extra_demand: Sequence[Mapping[str, pd.DataFrame]] = (),
    secondary_results: Mapping[str, AnalysisResult] | None = None,
) -> AnalysisResult:
    """1 workspace 分の分析。input_dir はその入力ディレクトリ（spend/ 等を直下に持つ）。

    単一 workspace の組織では入力ディレクトリ＝組織ディレクトリで、workspace を
    渡さない従来どおりの呼び出しになる（任意引数はいずれも既定で従来と同じ挙動）。

    decision_context=True のとき、V2 判定の材料（DecisionContext）も組んで結果に載せる。
    既定では組まない。V1 の users・summary・warnings はどちらでも同じ。

    decision_version は警告と summary の版を選ぶ（v1 / v2）。v2 は V1 の判定窓に
    基づく警告を出さず、部分月は観測の事実だけを伝える。users の V1 計算は同じ。

    workspace はその workspace の運用設定（κ の既定値・固定シート）。
    members_info_dir は members-info を置くディレクトリ（既定は input_dir。複数
    workspace の組織では組織直下＝人単位の情報を workspace で分けない）。
    assume_no_usage=True は対象月の spend が無くても需要 0 として分析する。

    extra_demand は他 workspace の月次表（AnalysisResult.monthly）で、同じ人（email）の
    需要を月ごとに合算してからシート判定を行う（複数アカウント保有者の利活用は人の
    合算で見る・設計書 §26.4）。既定の空では合算の計算経路を通らない。

    secondary_results は主の判定に需要を足す副 workspace の分析結果（名前 → 結果）。
    判定窓の月に副の欠け・部分月があれば、主の全員の変更推奨を保留する（副の需要が
    黙って足されないまま判定しないため）。

    推奨が現シートと違う人のうち、判定窓（対象月から暦で遡る decision.hysteresis_months
    か月）の月が全月そろっていない（欠月・部分月・副の欠けがある）組織の全員と、判定窓の
    あいだに加入・シート種別の変更が members で確かめられた人は、変更推奨を出さず
    「要観察（データ蓄積待ち）」にする。それ以外の人は判定窓の各月の推奨と削減額で決める。
    """
    if decision_version not in ("v1", "v2"):
        raise ValueError("decision_version は v1 / v2 で指定してください")
    input_dir = Path(input_dir)
    secondary_results = secondary_results or {}
    n_hyst = int(cfg["decision"]["hysteresis_months"])
    window = judgment_window(month, n_hyst)

    # --- 対象月まで（ヒステリシス判定に必要な過去月含む）のスペンドをロード ---
    available = ingest.discover_months(input_dir)
    months_used = [m for m in available if m <= month]
    if month not in available:
        if not assume_no_usage:
            raise FileNotFoundError(
                f"{month} のスペンドレポートがありません。存在する月: {available or 'なし'}"
            )
        # 対象月を需要 0 の観測として履歴の末尾に足す（過去月は従来どおり読む）
        months_used = [*months_used, month]

    # 対象月に時点の違う入力が2つ以上あるなら月中差分を発動する。主データの採用は
    # 現行どおり（期間の広い方）で、重複警告の文言だけ差し替える。
    active = _diff_active(input_dir, month)
    history = _load_spend_history(
        input_dir,
        month,
        months_used,
        cfg,
        snapshot_active=active.spend,
        decision_context=decision_context,
        assume_no_usage=assume_no_usage,
        window=window,
        decision_version=decision_version,
    )
    warnings = history.warnings
    monthly = history.monthly
    sources: dict = {"spend": history.sources}

    members_result = ingest.load_members(input_dir, month, cfg, snapshot_active=active.members)
    warnings.extend(members_result.warnings)
    members = members_result.df
    sources["members"] = str(members_result.source)

    code_result = ingest.load_code_analytics(input_dir, month, cfg, snapshot_active=active.code)
    if code_result is not None:
        warnings.extend(code_result.warnings)
        sources["code_analytics"] = str(code_result.source)

    # --- 対象月テーブル: members と spend の全ユーザを対象にする（利用ゼロも含む）---
    emails = sorted(set(members["email"]) | set(monthly[month]["email"]))
    seat_by_email = members.set_index("email")["seat_type"].to_dict()

    # 部署・職種・備考・追加クレジット上限（任意ファイル members-info）の置き場所。
    # κ の月中変更もこのファイルから読むので、そのアカウントの κ を members-info が
    # 決める workspace（単一 workspace の組織と主）だけを検出の対象にする
    info_dir = Path(members_info_dir) if members_info_dir is not None else input_dir
    credit_limit_dir = info_dir if workspace is None or workspace.primary else None

    # 前月からの変化・月次推移（ロード済み monthly から毎回計算・初月は None）
    trend = _compute_trend(monthly, months_used, set(members["email"]), cfg)
    # 月中差分（利用推移・Claude Code 活動・メンバー変動。1つ以下なら None）
    snapshot, code_diff, member_changes, diff_warns = _midmonth_diffs(
        input_dir, month, cfg, seat_by_email, credit_limit_dir=credit_limit_dir,
        decision_version=decision_version,
    )
    warnings.extend(diff_warns)

    # 判定に使う需要（合算は複数アカウント保有者の主 workspace でのみ入る）。
    # 実課金・トークン・構成比は主のアカウントの観測のままなので、合算が影響するのは
    # 需要で決まる推奨・ヒステリシス・上限フラグ・付与候補の方向に限られる
    judged_monthly = (
        add_demand(monthly, months_used, extra_demand) if extra_demand else monthly
    )
    # 判定窓が揃っているか（主自身の欠月・部分月と、副の欠け・部分月）。揃っていなければ
    # 全員を保留するので、加入・シート変更の確かめ（members の読み直し）は揃ったときだけ行う
    fixed_seat = workspace.fixed_seat if workspace is not None else None
    judged_complete = _judged_complete(months_used, history.complete, secondary_results)
    window_ready = (
        len(consecutive_complete_months(month, months_used, judged_complete)) >= n_hyst
    )
    held = (
        _seat_history_held(input_dir, window[0], members_result.source, seat_by_email, cfg)
        if window_ready and fixed_seat is None else frozenset()
    )
    users, n_hyst = _build_analysis_users(
        judged_monthly, months_used, emails, seat_by_email, cfg,
        fixed_seat=fixed_seat, window_ready=window_ready, held=held,
    )
    if decision_version == "v1":
        warnings.extend(_window_warnings(window, months_used, secondary_results))
        warnings.extend(_warn_seat_history_held(sorted(
            users.loc[(users["status"] == STATUS_WATCH_WAIT) & users["email"].isin(list(held)),
                      "email"].astype(str)
        )))

    # 部署・職種・備考・追加クレジット上限（任意ファイル members-info）の結合
    warnings.extend(
        _merge_members_info(users, info_dir, cfg, sources, month, workspace=workspace)
    )

    # 追加クレジットのモード導出（当月までに実課金が観測されたユーザは enabled と自動確定）
    billed_ever = set()
    for m in months_used:
        dfm = monthly[m]
        billed_ever |= set(dfm.loc[dfm["billed"] > 0.0, "email"])
    _attach_credits_mode(users, billed_ever)

    # 活用度（Claude Code 貢献データ）の結合
    _merge_code_analytics(users, code_result)

    users = users.sort_values(
        ["status", "monthly_saving_usd"], ascending=[True, False]
    ).reset_index(drop=True)

    # アカウント固有の量（E 分布・未割当の不整合）は、合算前のこの workspace の需要で見る
    own_users = _own_demand_users(users, monthly[month]) if extra_demand else users

    # spend にいるが members にいないユーザ
    warnings.extend(_warn_orphan_users(users))
    warnings.extend(_warn_active_unassigned(own_users, "api_cost_usd"))
    warnings.extend(_warn_fixed_seat_mismatch(users, workspace))

    # 追加クレジットの整合性・上限到達の警告（表示専用・判定には影響しない）
    reached = _credit_reached_emails(users, cfg, "billed_extra_usd")
    if reached:
        warnings.append(
            f"追加クレジット: 上限到達 {len(reached)} 名: {reached[:10]}"
            "（月後半は枠内のみで稼働した可能性）"
        )
    warnings.extend(_credit_integrity_warnings(users, cfg, "billed_extra_usd"))

    summary = _summarize(users, monthly[month], cfg, months_used, n_hyst)
    summary["decision_version"] = decision_version
    if decision_version == "v2":
        summary["premium_justification_usd"] = float(cfg["decision_v2"]["premium_justification_usd"])
        for direction in ("upgrade", "downgrade"):
            summary[f"{direction}_min_complete_months"] = (
                cfg["decision_v2"][direction]["min_complete_months"]
            )
    summary["org_service_cost_usd"] = history.org_usage.get("cost_usd", 0.0)
    summary["org_service_by_product"] = history.org_usage.get("by_product", {})
    # E 分布は cost_basis=computed のときのみ（net_spend 基準では需要=課金で E が無意味）
    e_distribution = (
        _compute_e_distribution(own_users) if history.basis == "computed" else None
    )
    # 付与候補の昇格方向は「実課金で拘束する前の純モデル判定」で見る（無効ユーザは billed=0 で
    # 拘束後は常に Standard 推奨になり本命対象が漏れるため）
    upgrade = users["api_cost_usd"].map(lambda a: _recommend(float(a), "mid", cfg)[0] == "premium")
    # 固定シートの workspace のアカウントはシート種別が運用方針で決まっているので、
    # 課金実測でその判断を変える対象にしない（付与候補にも挙げない）
    grant_candidates = _grant_candidates(
        users, upgrade & (users["status"] != STATUS_FIXED_SEAT), cfg
    )
    users = _drop_unused_credit_columns(users, summary)
    return AnalysisResult(
        month=month, users=users, summary=summary, org=org,
        warnings=warnings, months_used=months_used, sources=sources,
        trend=trend, snapshot=snapshot, code_diff=code_diff, member_changes=member_changes,
        e_distribution=e_distribution, grant_candidates=grant_candidates,
        product_usage=history.product_usage,
        decision_context=(
            _decision_context(history, months_used, members_result.df)
            if decision_context else None
        ),
        monthly=monthly,
        complete=dict(history.complete),
    )


def _decision_context(
    history: _SpendHistory, months_used: list[str], members: pd.DataFrame
) -> DecisionContext:
    """ロード済みの明細から V2 判定の材料を組む。

    identity_rows は members → 対象月の spend の順に縦へ積み、同じ証拠の重複行だけを
    畳む（並びを入力の行順で決めることで、同じ入力からは常に同じ解決結果になる）。
    """
    # 材料つきで読み込んだ履歴からのみ組める（呼び出し側で保証済みの内部不変条件）
    if history.identity_rows is None:  # pragma: no cover
        raise AssertionError("V2 判定の材料が読み込まれていません")
    identity_rows = pd.concat(
        [members[list(_IDENTITY_COLUMNS)], history.identity_rows],
        ignore_index=True,
    ).drop_duplicates(ignore_index=True)
    return DecisionContext(
        months=tuple(months_used),
        complete=dict(history.complete),
        aggregates=dict(history.monthly),
        identity_rows=identity_rows,
    )


def _seat_summary(users: pd.DataFrame, cfg: dict) -> dict:
    """シート種別ごとの人数と現在のシート費用（analyze/preview サマリの共通部）。"""
    seats = users["current_seat"].value_counts().to_dict()
    std_price = float(cfg["seats"]["standard"]["price_usd"])
    prem_price = float(cfg["seats"]["premium"]["price_usd"])
    n_standard = int(seats.get("standard", 0))
    n_premium = int(seats.get("premium", 0))
    return {
        "n_members": len(users),
        "n_standard": n_standard,
        "n_premium": n_premium,
        "n_unassigned": int(seats.get("unassigned", 0)),
        "n_unknown": int(seats.get("unknown", 0)),
        "seat_cost_now_usd": round(n_standard * std_price + n_premium * prem_price, 2),
    }


def _warn_model_prices(models, cfg: dict) -> list[str]:
    """単価表に一致しないモデルと、公式の料金表と照合していないモデルの警告を返す。"""
    warnings = []
    unknown_models = pricing.unmatched_models(models, cfg)
    if unknown_models:
        warnings.append(
            f"model_prices: 単価表に一致しないモデルに default 単価を適用: {unknown_models}。"
            "config.yaml > model_prices にパターンを追記してください"
        )
    unverified_models = pricing.unverified_models(models, cfg)
    if unverified_models:
        message = pricing.unverified_models_message(unverified_models, cfg)
        warnings.append(f"model_prices: {message}")
    return warnings


def _warn_orphan_users(users: pd.DataFrame) -> list[str]:
    """members に居ないが spend に居る利用者（seat=unknown）の警告（無ければ空リスト）。"""
    orphan = users[users["current_seat"] == "unknown"]["email"].tolist()
    if not orphan:
        return []
    return [
        f"members に存在しない利用ユーザ {len(orphan)} 名（シート不明として集計）: {orphan[:5]}"
    ]


def decision_counts(users: pd.DataFrame) -> dict:
    """アカウントの判定から変更推奨・要観察の人数と削減見込みを数える。"""
    to_change = users[users["status"] == STATUS_CHANGE]
    watching = users[users["status"].str.startswith(STATUS_WATCH)]
    savings = float(to_change["monthly_saving_usd"].fillna(0).sum())

    return {
        "n_change_recommended": len(to_change),
        "n_watching": len(watching),
        "est_monthly_saving_usd": round(savings, 2),
    }


def _summarize(users: pd.DataFrame, month_agg: pd.DataFrame, cfg: dict,
               months_used: list[str], n_hyst: int) -> dict:
    summary = _seat_summary(users, cfg)
    summary.update({
        "seat_price_standard_usd": float(cfg["seats"]["standard"]["price_usd"]),
        "seat_price_premium_usd": float(cfg["seats"]["premium"]["price_usd"]),
        "total_api_cost_usd": round(float(month_agg["api_cost"].sum()), 2),
        **decision_counts(users),
        "n_cap_suspected": int(users["cap_suspected"].sum()),
        "total_billed_extra_usd": round(
            float(users["billed_extra_usd"].fillna(0).sum())
            if "billed_extra_usd" in users.columns else 0.0, 2),
        "months_used": months_used,
        "judgment_months": [
            m for m in judgment_window(months_used[-1], n_hyst) if m in months_used
        ],
        "hysteresis_months": n_hyst,
        "grant_suggested_cap_usd": _usage_credits_cfg(cfg)["grant_suggested_cap_usd"],
        # 補助プロダクトの需要が多いことの閾値（表示用。判定には使わない）。
        # レポート側がしきい値の金額を書けるように設定から運ぶ
        "supplementary_high_usd": float(cfg["product_policy"]["supplementary_high_usd"]),
    })
    summary.update(_credit_summary(users))
    return summary


def _warn_active_unassigned(users: pd.DataFrame, cost_col: str) -> list[str]:
    """シート未割当なのに利用実績があるユーザの警告（データ不整合・月中解約の手がかり）。"""
    active = users[
        (users["current_seat"] == "unassigned") & (users[cost_col] > 0)
    ]["email"].tolist()
    if not active:
        return []
    return [
        (f"シート未割当なのに利用実績があるユーザ {len(active)} 名: {active[:5]}"
         "（members の更新漏れ、または月中のシート解除の可能性）")
    ]
