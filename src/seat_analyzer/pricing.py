"""モデル単価テーブルによる API 換算コスト計算（spend 列の検証・fallback 用）。"""

from __future__ import annotations

import re

import pandas as pd


def _matching_pattern(model: str, cfg: dict) -> dict | None:
    """モデル名に一致する単価パターン（部分一致・上から順に評価）。無ければ None。

    単価とキャッシュ読取倍率で同じパターンを引くため、照合の規則はここ1箇所に置く。
    """
    name = str(model).lower()
    for pat in cfg["model_prices"]["patterns"]:
        if str(pat["match"]).lower() in name:
            return pat
    return None


def price_for_model(model: str, cfg: dict) -> tuple[float, float]:
    """(input, output) 単価 [USD per 1M tokens] を返す。部分一致・上から順に評価。"""
    pat = _matching_pattern(model, cfg)
    if pat is None:
        pat = cfg["model_prices"]["default"]
    return float(pat["input"]), float(pat["output"])


def cache_read_multiplier_for_model(model: str, cfg: dict) -> float:
    """キャッシュ読取の実効単価倍率（入力単価に対する倍率）を返す。

    一致した単価パターンが `cache_read` を持てばその値、持たない場合とどのパターンにも
    一致しない場合は `cache_multipliers.read`。モデルによって倍率が違うため、行ごとに
    解決する（単価と同じパターンから引く）。
    """
    default = float(cfg.get("cache_multipliers", {}).get("read", 0.1))
    pat = _matching_pattern(model, cfg)
    if pat is None or pat.get("cache_read") is None:
        return default
    return float(pat["cache_read"])


def _model_names(models) -> set[str]:
    """欠損を除いた、重複の無いモデル名の集合。"""
    # m == m は NaN 判定のイディオム（NaN は自分自身と等しくない）。自己比較は意図的
    return {str(m) for m in models if m == m and m is not None}  # noqa: PLR0124


def unmatched_models(models, cfg: dict) -> list[str]:
    """単価表のどのパターンにも一致せず default 単価が適用されるモデル名の一覧。

    新モデルの登場や表記変更に気づかず誤った単価で試算し続けるのを防ぐため、
    呼び出し側で警告に載せる。
    """
    return sorted(name for name in _model_names(models) if _matching_pattern(name, cfg) is None)


def _normalized_model_name(name: str) -> str:
    """照合済みの一覧と比べるための名前（小文字にし、前後の空白と末尾の日付を除く）。"""
    return re.sub(r"-[0-9]{8}$", "", name.strip().lower())


def unverified_models(models, cfg: dict) -> list[str]:
    """単価パターンには一致するが、公式の料金表と照合していないモデル名の一覧。

    新しい版が同じ系統の汎用パターンに一致すると、前の版の単価とキャッシュ読取の
    倍率で計算されるため、照合済みの名前と比べて警告の対象を見つける。
    """
    verified = {_normalized_model_name(name) for name in cfg["model_prices"]["verified_models"]}
    return sorted(
        name for name in _model_names(models)
        if _matching_pattern(name, cfg) is not None and _normalized_model_name(name) not in verified
    )


def unverified_models_message(models: list[str], cfg: dict) -> str:
    """照合していないモデル名の一覧と、それぞれに当たる設定の単価を警告文にする。"""
    details = []
    for name in models:
        input_price, output_price = price_for_model(name, cfg)
        read_multiplier = cache_read_multiplier_for_model(name, cfg)
        details.append(
            f"{name}（設定の単価は入力 ${input_price:g}・出力 ${output_price:g}・"
            f"キャッシュ読取 {read_multiplier:g} 倍）"
        )
    return (
        f"公式の料金表と照合していないモデルがあります: {'、'.join(details)}。"
        "単価が違うと API 換算需要がずれます。プログラムを更新しても出る場合は、"
        "公式の料金表で単価を確かめ、config.yaml > model_prices の patterns と "
        "verified_models に、残す項目も含めた一覧の全体を書いてください"
    )


# キャッシュ内訳4列。ingest.SPEND_CACHE_COLUMNS と同じ並び（同じ層どうしは import
# できないので値を持ち、一致はテストで固定する）。一部だけある CSV は ingest が止める
CACHE_COLS = ("uncached_input_tokens", "cache_read_tokens",
              "cache_write_5m_tokens", "cache_write_1h_tokens")


def add_computed_cost(spend_df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """行ごとの tokens×単価 コスト computed_cost_usd を付与する。

    キャッシュ内訳列があれば実効単価（read / write 5m 1.25x / write 1h 2.0x）で計算する。
    キャッシュ読取の倍率はモデルごとに違うため行ごとに解決する。
    prompt_tokens はキャッシュ読取を含むため、内訳なしで全量×入力単価にすると過大になる。
    需要指標 cost_usd と実課金 billed_usd の採用は apply_cost_basis に一本化する。
    """
    df = spend_df.copy()
    prices = df["model"].map(lambda m: price_for_model(m, cfg))
    in_price = prices.map(lambda p: p[0])
    out_price = prices.map(lambda p: p[1])

    if all(c in df.columns for c in CACHE_COLS):
        mult = cfg.get("cache_multipliers", {})
        read_m = df["model"].map(lambda m: cache_read_multiplier_for_model(m, cfg))
        w5m_m = float(mult.get("write_5m", 1.25))
        w1h_m = float(mult.get("write_1h", 2.0))
        input_cost = (
            df["uncached_input_tokens"].fillna(0) / 1e6 * in_price
            + df["cache_read_tokens"].fillna(0) / 1e6 * in_price * read_m
            + df["cache_write_5m_tokens"].fillna(0) / 1e6 * in_price * w5m_m
            + df["cache_write_1h_tokens"].fillna(0) / 1e6 * in_price * w1h_m
        )
    else:
        input_cost = df["prompt_tokens"].fillna(0) / 1e6 * in_price
    df["computed_cost_usd"] = (
        input_cost + df["completion_tokens"].fillna(0) / 1e6 * out_price
    )
    return df


def resolve_cost_basis(df: pd.DataFrame, cfg: dict) -> tuple[str, list[str]]:
    """api_cost の算出基準（computed / net_spend）を決定する。

    auto の場合、net_spend 合計が computed 合計の 50% 未満なら「spend列は実課金額
    （シート込み分が $0）」とみなし computed を採用する。
    """
    configured = str(cfg.get("cost_basis", "auto")).lower()
    if configured in ("computed", "net_spend"):
        return configured, []
    if "net_spend" not in df.columns or df["net_spend"].isna().all():
        return "computed", ["spend列が無いため tokens×単価 の計算値を需要指標に使用。"]
    net_total = float(df["net_spend"].fillna(0).sum())
    comp_total = float(df["computed_cost_usd"].sum())
    if comp_total > 0 and net_total < 0.5 * comp_total:
        return "computed", [
            (f"cost_basis=auto: net_spend 合計 (${net_total:,.0f}) が API等価計算 "
             f"(${comp_total:,.0f}) の50%未満のため、spend列を実課金額と判定し "
             "computed（tokens×単価）を需要指標に採用しました。")
        ]
    return "net_spend", []


def apply_cost_basis(df: pd.DataFrame, basis: str) -> pd.DataFrame:
    """cost_usd（需要指標）と billed_usd（実課金）を basis に応じて設定する。"""
    df = df.copy()
    has_net = "net_spend" in df.columns
    if basis == "computed":
        df["cost_usd"] = df["computed_cost_usd"]
    elif has_net:
        df["cost_usd"] = df["net_spend"].where(df["net_spend"].notna(), df["computed_cost_usd"])
    else:
        df["cost_usd"] = df["computed_cost_usd"]
    df["billed_usd"] = df["net_spend"].fillna(0) if has_net else 0.0
    return df


def validate_spend(df: pd.DataFrame, cfg: dict) -> list[str]:
    """net_spend と computed_cost の乖離をユーザ単位で検証し、警告リストを返す。"""
    warnings: list[str] = []
    if "net_spend" not in df.columns or df["net_spend"].isna().all():
        warnings.append(
            "spend列（net_spend）が無いためモデル単価表による計算値を使用中。"
            "config.yaml > model_prices が最新か確認してください。"
        )
        return warnings

    threshold = float(cfg.get("spend_validation", {}).get("deviation_warn_ratio", 0.10))
    per_user = df.groupby("email")[["net_spend", "computed_cost_usd"]].sum()
    per_user = per_user[per_user["net_spend"] > 1.0]  # 少額ユーザはノイズが大きいので除外
    if per_user.empty:
        return warnings
    deviation = (per_user["net_spend"] - per_user["computed_cost_usd"]).abs() / per_user["net_spend"]
    outliers = deviation[deviation > threshold]
    if not outliers.empty:
        # groupby の結果は email 昇順。安定ソートなら同率の乖離はその昇順のまま残るので、
        # 例示に載る 5 名とその並びが実行環境によらず一意に決まる
        worst = outliers.sort_values(ascending=False, kind="stable").head(5)
        detail = ", ".join(f"{email} ({ratio:.0%})" for email, ratio in worst.items())
        warnings.append(
            f"spend突合: net_spend と tokens×単価 の乖離が {threshold:.0%} を超えるユーザが "
            f"{len(outliers)} 名います（例: {detail}）。ディスカウント適用・単価表の陳腐化・"
            "spend列の意味（実課金 vs API等価見積り）を確認してください。"
        )
    return warnings
