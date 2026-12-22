import copy

import pandas as pd
import pytest

from seat_analyzer import ingest, pricing

# 2026-12-22 に公式の料金表と照合した入力・出力単価とキャッシュ読取の倍率
_OFFICIAL_PRICES = {
    "claude-fable-5-2": (8.0, 40.0, 0.025),
    "claude-fable-5-1": (10.0, 50.0, 0.025),
    "claude-fable-5": (10.0, 50.0, 0.1),
    "claude-mythos-5-2": (8.0, 40.0, 0.025),
    "claude-mythos-5-1": (10.0, 50.0, 0.025),
    "claude-mythos-5": (10.0, 50.0, 0.1),
    "claude-opus-5-6": (4.0, 20.0, 0.05),
    "claude-opus-5-5": (4.0, 20.0, 0.05),
    "claude-opus-5": (5.0, 25.0, 0.1),
    "claude-opus-4-8": (5.0, 25.0, 0.1),
    "claude-opus-4-7": (5.0, 25.0, 0.1),
    "claude-opus-4-6": (5.0, 25.0, 0.1),
    "claude-opus-4-5": (5.0, 25.0, 0.1),
    "claude-opus-4-1": (15.0, 75.0, 0.1),
    "claude-sonnet-5-6": (2.0, 10.0, 0.05),
    "claude-sonnet-5-5": (2.0, 10.0, 0.05),
    "claude-sonnet-5": (2.0, 10.0, 0.1),  # 導入価格が正式価格になった
    "claude-sonnet-4-6": (3.0, 15.0, 0.1),
    "claude-sonnet-4-5": (3.0, 15.0, 0.1),
    "claude-haiku-5-5": (0.1, 0.5, 0.1),  # 10 万トークン以下の単価
    "claude-haiku-4-5": (1.0, 5.0, 0.1),
}


def test_verified_models_match_official_prices(cfg):
    """照合済みの一覧と、各モデルに適用する単価・読取倍率を公式の表に合わせる。"""
    verified = cfg["model_prices"]["verified_models"]
    assert set(verified) == set(_OFFICIAL_PRICES)
    assert len(verified) == len(_OFFICIAL_PRICES)
    for model, (input_price, output_price, read_multiplier) in _OFFICIAL_PRICES.items():
        assert pricing.price_for_model(model, cfg) == (input_price, output_price), model
        assert pricing.cache_read_multiplier_for_model(model, cfg) == read_multiplier, model


@pytest.mark.parametrize("model, dated", [
    ("claude-haiku-4-5", "claude-haiku-4-5-20251001"),
    ("claude-opus-4-1", "claude-opus-4-1-20250805"),
])
def test_dated_models_are_verified(cfg, model, dated):
    """日付付きのモデルは日付無しのモデルと同じ単価になり、警告の対象から外れる。"""
    assert pricing.price_for_model(dated, cfg) == pricing.price_for_model(model, cfg)
    assert (
        pricing.cache_read_multiplier_for_model(dated, cfg)
        == pricing.cache_read_multiplier_for_model(model, cfg)
    )
    assert pricing.unverified_models([dated], cfg) == []


def test_unverified_models_excludes_unmatched_and_missing(cfg):
    """単価パターンに一致する照合前のモデル名を、元の表記で昇順・重複なしで返す。"""
    models = [
        "claude-sonnet-9", "claude-opus-9-1", "claude-opus-9-1",
        "claude-haiku-9-9-20990101", "Claude-Opus-4-8", "claude-opus-5-6",
        "brand-new-model", float("nan"), None,
    ]
    assert pricing.unverified_models(models, cfg) == [
        "claude-haiku-9-9-20990101", "claude-opus-9-1", "claude-sonnet-9",
    ]
    assert pricing.unmatched_models(models, cfg) == ["brand-new-model"]


@pytest.mark.parametrize("model", [
    "claude-opus-5-6-turbo", "claude-opus-5-61", "claude-opus-5-6-２０２５１００１",
])
def test_verified_models_require_complete_name(cfg, model):
    """名前の途中だけの一致や全角数字の接尾辞は照合済みとして扱わない。"""
    assert pricing.unverified_models([model], cfg) == [model]


def test_adding_reported_model_to_verified_models_clears_warning(cfg):
    """日付と大文字を含む表記を一覧に足すと、表記の違いも含めて照合済みになる。"""
    reported = "Claude-Opus-9-1-20990101"
    assert pricing.unverified_models([reported], cfg) == [reported]
    cfg["model_prices"]["verified_models"].append(reported)
    assert pricing.unverified_models([reported, " claude-opus-9-1 "], cfg) == []


def test_unverified_models_message_lists_prices(cfg):
    """照合していないモデルの単価、読取倍率と対処を1件の警告に載せる。"""
    models = pricing.unverified_models(["claude-opus-9-1", "claude-haiku-9-9"], cfg)
    assert pricing.unverified_models_message(models, cfg) == (
        "公式の料金表と照合していないモデルがあります: "
        "claude-haiku-9-9（設定の単価は入力 $1・出力 $5・キャッシュ読取 0.1 倍）、"
        "claude-opus-9-1（設定の単価は入力 $5・出力 $25・キャッシュ読取 0.1 倍）。"
        "単価が違うと API 換算需要がずれます。プログラムを更新しても出る場合は、"
        "公式の料金表で単価を確かめ、config.yaml > model_prices の patterns と "
        "verified_models に、残す項目も含めた一覧の全体を書いてください"
    )


def test_unverified_models_message_preserves_fractional_prices(cfg):
    """警告には一致したパターンの小数単価と読取倍率を載せる。"""
    cfg["model_prices"]["patterns"].insert(
        0, {"match": "haiku-9-9", "input": 0.1, "output": 0.5, "cache_read": 0.025}
    )
    models = pricing.unverified_models(["claude-haiku-9-9"], cfg)
    assert "設定の単価は入力 $0.1・出力 $0.5・キャッシュ読取 0.025 倍" in (
        pricing.unverified_models_message(models, cfg)
    )


def test_spend_optional_columns_do_not_overlap_cache_columns():
    assert set(ingest.SPEND_OPTIONAL_COLUMNS).isdisjoint(pricing.CACHE_COLS)


def test_price_for_model_matching(cfg):
    assert pricing.price_for_model("claude-opus-4-8", cfg) == (5.0, 25.0)
    assert pricing.price_for_model("claude-sonnet-4-6", cfg) == (3.0, 15.0)
    assert pricing.price_for_model("unknown-model", cfg) == (5.0, 25.0)  # default


def test_add_computed_cost_prefers_net_spend(cfg):
    df = pd.DataFrame({
        "email": ["a@x.jp", "b@x.jp"],
        "model": ["claude-sonnet-4-6", "claude-sonnet-4-6"],
        "prompt_tokens": [1_000_000, 1_000_000],
        "completion_tokens": [100_000, 100_000],
        "net_spend": [9.99, None],  # b は欠損 → 計算値 fallback
    })
    out = pricing.add_computed_cost(df, cfg)
    # computed = 1.0*3 + 0.1*15 = 4.5
    assert out["computed_cost_usd"].round(2).tolist() == [4.5, 4.5]
    # cost_usd の採用（net_spend 優先・欠損は計算値）は apply_cost_basis に一本化
    out = pricing.apply_cost_basis(out, "net_spend")
    assert out["cost_usd"].round(2).tolist() == [9.99, 4.5]


def test_validate_spend_warns_on_deviation(cfg):
    df = pd.DataFrame({
        "email": ["a@x.jp"],
        "model": ["claude-sonnet-4-6"],
        "prompt_tokens": [10_000_000],
        "completion_tokens": [1_000_000],
        "net_spend": [100.0],  # computed = 45.0 → 乖離 55%
    })
    df = pricing.add_computed_cost(df, cfg)
    warnings = pricing.validate_spend(df, cfg)
    assert any("乖離" in w for w in warnings)


def test_validate_spend_ok_when_consistent(cfg):
    df = pd.DataFrame({
        "email": ["a@x.jp"],
        "model": ["claude-sonnet-4-6"],
        "prompt_tokens": [10_000_000],
        "completion_tokens": [1_000_000],
        "net_spend": [45.0],
    })
    df = pricing.add_computed_cost(df, cfg)
    assert pricing.validate_spend(df, cfg) == []


def test_cache_aware_computed_cost(cfg):
    # 合成入力。既定の Sonnet 単価は入力 $3/1M・出力 $15/1M。
    # 入力内訳は未キャッシュ 1M・読取 5M・書込5分 4M・書込1時間 3M（計13M）。
    # cache_multipliers の既定値より、(1×1.0 + 5×0.1 + 4×1.25 + 3×2.0)×3
    # + 出力2M×15 = 37.5 + 30 = $67.5。
    df = pd.DataFrame({
        "email": ["a@x.jp"],
        "model": ["claude-sonnet-4-6"],
        "prompt_tokens": [13_000_000],
        "completion_tokens": [2_000_000],
        "uncached_input_tokens": [1_000_000],
        "cache_read_tokens": [5_000_000],
        "cache_write_5m_tokens": [4_000_000],
        "cache_write_1h_tokens": [3_000_000],
        "net_spend": [67.5],
    })
    out = pricing.add_computed_cost(df, cfg)
    assert out["computed_cost_usd"].iloc[0] == 67.5
    assert pricing.validate_spend(out, cfg) == []


# --- キャッシュ読取の倍率（モデル別・2026-09-02 公式照合） ---

def _cache_read_only(models: list[str], tokens: int = 1_000_000) -> pd.DataFrame:
    """キャッシュ読取だけを持つ行（読取の倍率だけがコストに現れる）。"""
    n = len(models)
    return pd.DataFrame({
        "email": [f"u{i}@x.jp" for i in range(n)],
        "model": models,
        "prompt_tokens": [tokens] * n,
        "completion_tokens": [0] * n,
        "uncached_input_tokens": [0] * n,
        "cache_read_tokens": [tokens] * n,
        "cache_write_5m_tokens": [0] * n,
        "cache_write_1h_tokens": [0] * n,
    })


def test_cache_read_multiplier_is_per_model(cfg):
    """Fable 5.1 / Mythos 5.1 のキャッシュ読取は 0.025 倍で、無印は既定の 0.1 倍のまま。

    倍率を全モデル共通の1値で掛けると、キャッシュ読取が入力の大半を占めるユーザの
    需要が4倍に膨らむ。パターンの評価順（5-1 が汎用より上）もここで固定する。
    """
    models = ["claude-fable-5-1", "claude-fable-5", "claude-mythos-5-1", "claude-mythos-5"]
    out = pricing.add_computed_cost(_cache_read_only(models), cfg)

    # 基本入力単価は4モデルとも $10/1M なので、差は読取の倍率だけ
    assert out["computed_cost_usd"].round(4).tolist() == [0.25, 1.00, 0.25, 1.00]


def test_cache_read_multiplier_falls_back_to_cache_multipliers(cfg):
    """cache_read を持たないパターンは cache_multipliers.read を使う。"""
    cfg = copy.deepcopy(cfg)
    cfg["cache_multipliers"]["read"] = 0.5
    models = ["claude-sonnet-4-6", "claude-fable-5", "claude-fable-5-1", "brand-new-model"]

    assert [pricing.cache_read_multiplier_for_model(m, cfg) for m in models] == \
        [0.5, 0.5, 0.025, 0.5]
    out = pricing.add_computed_cost(_cache_read_only(models), cfg)
    # 入力単価 3.0 / 10.0 / 10.0 / 5.0（default）× 読取の倍率
    assert out["computed_cost_usd"].round(4).tolist() == [1.5, 5.0, 0.25, 2.5]


def test_unmatched_models_covers_new_patterns(cfg):
    """新しい単価パターンのモデル名は「単価表に無い」警告の対象にしない。"""
    models = ["claude-fable-5-1", "claude-mythos-5-1", "claude-mythos-5", "brand-new-model"]

    assert pricing.unmatched_models(models, cfg) == ["brand-new-model"]
