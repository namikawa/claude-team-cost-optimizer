"""設定のロード（パッケージ内の既定設定 + ワークスペース側の差分上書き）。

既定値はパッケージに同梱する default-config.yaml が持ち、利用者のワークスペースに置く
config.yaml は差分だけを書く上書きファイルとして扱う。モデル単価やカラムのエイリアス表は
プログラムの更新で全利用者へ配り、組織固有の設定だけが手元に残る形にするため。
"""

from __future__ import annotations

import copy
import datetime as dt
import math
import os
import re
from pathlib import Path, PurePath

import yaml

from . import calendar_months, claude_export, otel_collect
from .admin_inputs import ORGANIZATION_OPTIONAL_COLUMNS, USERS_OPTIONAL_COLUMNS
from .github_collect import is_github_org_name
from .ingest import (
    MEMBERS_OPTIONAL_COLUMNS,
    REQUIRED_COLUMNS,
    SPEND_OPTIONAL_COLUMNS,
    check_org_name_collisions,
    validate_org_name,
)
from .product_usage import normalize_product_name

# 入力の正準化で参照する任意列（セクション → 正準名）。入力CSV上では省略できるが、
# 正準化の設定そのもの（エイリアス定義）は必須にする
_OPTIONAL_COLUMNS = {
    "spend": SPEND_OPTIONAL_COLUMNS,
    "members": MEMBERS_OPTIONAL_COLUMNS,
    "admin_organization": ORGANIZATION_OPTIONAL_COLUMNS,
    "admin_users": USERS_OPTIONAL_COLUMNS,
}

# パッケージ同梱の既定設定（prompts/・templates/ と同じ流儀でパッケージ内から読む）
PACKAGE_CONFIG_PATH = Path(__file__).parent / "default-config.yaml"
# ワークスペースに置く上書きファイルの名前（--config 省略時にカレントから探す）
WORKSPACE_CONFIG_NAME = "config.yaml"


def load_config(path: str | Path | None = None) -> dict:
    """既定設定に上書きファイルを重ねた設定。

    path を省略するとカレントの config.yaml を上書きとして使う（無ければ既定のみ）。
    path を明示した場合はそのファイルが必須で、無ければ FileNotFoundError にする。
    """
    cfg = _read_mapping(PACKAGE_CONFIG_PATH, allow_empty=False)
    override_path = Path(path) if path is not None else Path(WORKSPACE_CONFIG_NAME)
    if override_path.is_file():
        override = _read_mapping(override_path, allow_empty=True)
        if override:
            override = _rebase_paths(override, override_path)
            cfg = _merge_override(cfg, override, label=str(override_path))
    elif path is not None:
        raise FileNotFoundError(f"設定ファイルが見つかりません: {override_path}")
    else:
        # 省略時は「無ければ既定のみ」で続行するが、それは存在しないときだけ。
        # ディレクトリやリンク切れを黙って無視すると、上書きしたつもりの設定が
        # 効かないまま分析が完走する
        validate_config_path(override_path)

    for key in ("paths", "seats", "decision", "model_prices", "columns", "discussion",
                "product_policy"):
        if key not in cfg:
            raise ValueError(f"設定に '{key}' セクションがありません")
    _validate(cfg)
    return cfg


def validate_config_path(path: Path) -> None:
    """設定ファイルとして読める形かを確かめる（存在しない場合は何もしない）。

    存在するのに通常のファイルでない（ディレクトリ・リンク切れ等）ときにエラーにする。
    """
    if path.is_file() or not (path.is_symlink() or path.exists()):
        return
    raise ValueError(
        f"{path} は通常のファイルではありません"
        "（ディレクトリやリンク切れを設定ファイルとして読めません。"
        "取り除くか --config で別のファイルを指定してください）"
    )


# YAML のマージキー（`<<: *anchor`）が持つタグ。キーそのものに値は無く、基底の
# 実装が展開して取り除く
_MERGE_TAG = "tag:yaml.org,2002:merge"


class _StrictLoader(yaml.SafeLoader):
    """マッピングの重複キーを拒否する SafeLoader。

    既定の読み込みは同じキーが2度現れると後の値で黙って上書きする。同じセクションを
    2回書いた設定では先に書いた側が丸ごと消え、そこに混ざった綴り違いのキーも
    既定との突合に届かないまま「効いているつもり」の状態になる。

    アンカーの展開は基底の実装に任せる（重複の判定は明示的に書かれたキーどうしだけで
    行う。マージで来たキーを明示キーで上書きするのは YAML の仕様）。マージキー自身は
    1つのマッピングに1つだけ許す。2つ並べると展開の優先が正規のリスト形式
    （`<<: [*a, *b]` は先に書いた基底が勝つ）と逆になるため、書いた順序の読み方が
    形によって変わってしまう。
    """

    def construct_mapping(self, node, deep: bool = False):
        seen: set = set()
        merge_keys = 0
        for key_node, _ in node.value:
            if key_node.tag == _MERGE_TAG:
                # 値を持たないキー（構成子が無いため construct_object では作れない）。
                # 複数の基底を使うときは1つのマージキーにリストで並べる
                merge_keys += 1
                if merge_keys > 1:
                    raise yaml.constructor.ConstructorError(
                        None, None, "キー '<<' が重複しています", key_node.start_mark)
                continue
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicated = key in seen
            except TypeError:
                continue  # ハッシュできないキーは基底の実装がエラーにする
            if duplicated:
                raise yaml.constructor.ConstructorError(
                    None, None, f"キー '{key}' が重複しています", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _read_mapping(path: Path, *, allow_empty: bool) -> dict:
    """YAML をマッピングとして読む。allow_empty なら空ファイル（全行コメント）は {}。"""
    try:
        with path.open(encoding="utf-8") as f:
            data = yaml.load(f, Loader=_StrictLoader)
    except FileNotFoundError:
        if path == PACKAGE_CONFIG_PATH:
            raise FileNotFoundError(
                f"既定の設定ファイルが見つかりません: {path}"
                "（インストールが壊れている可能性があります）"
            ) from None
        raise
    except yaml.YAMLError as e:
        raise ValueError(f"{path} の YAML が不正です: {e}") from None
    if data is None and allow_empty:
        return {}
    if not isinstance(data, dict):
        # 設定の不正は ValueError に統一する（種類を変えると CLI のメッセージと終了コードが変わる）
        raise ValueError(f"{path} の内容が設定のマッピングではありません")  # noqa: TRY004
    return data


def _is_package_config(path: Path) -> bool:
    """path がパッケージ同梱の既定設定そのものか。

    比較は解決後のパスで行う（相対指定・symlink 経由でも同じ判定にする）。解決できない
    環境では、ファイルシステムに触れない字句の比較へ落とす。既定と判定できないと
    _rebase_paths が paths をパッケージのディレクトリ基準へ書き換えてしまうため、
    相対表記で既定を指した場合だけは resolve 抜きでも拾えるようにしておく
    （symlink 経由の指定と resolve の失敗が重なった場合は判定できない。ここは許容する）。
    """
    try:
        return path.resolve() == PACKAGE_CONFIG_PATH.resolve()
    except OSError:
        return _same_lexical_path(path, PACKAGE_CONFIG_PATH)


def _same_lexical_path(a: Path, b: Path) -> bool:
    """ファイルシステムに触れずに2つのパスを比べる。

    絶対化して `.` や `..` を畳み、Windows では大文字小文字と区切りの違いも吸収する
    （symlink は解決しないので、経路が違えば別のパスとして扱う）。
    """
    def key(path: Path) -> str:
        return os.path.normcase(os.path.normpath(path.absolute()))

    return key(a) == key(b)


# 設定ファイルの置き場所を基準に解決するディレクトリの設定（セクション → キー。None は
# セクションのすべてのキー）
_REBASED_PATHS: dict[str, tuple[str, ...] | None] = {
    "paths": None,
    "claude_export": ("profiles_dir", "staging_dir"),
}


def _rebase_paths(override: dict, config_path: Path) -> dict:
    """上書きファイルのディレクトリの設定を、その設定ファイルの置き場所を基準に解決した上書きを返す。

    対象は paths（入出力先）と claude_export の profiles_dir・staging_dir
    （`_REBASED_PATHS`）。ワークスペースの config.yaml に書いたディレクトリは、どの
    ディレクトリから実行しても同じ場所を指す（--config で別の場所の設定を読んだときは、
    その設定の隣を見る）。基準を与えるのは上書きファイルに書かれた値だけで、パッケージ内の
    既定（input / reports）と CLI のフラグはカレントディレクトリ基準のままにする。
    重ねたあとの設定からは値の出所が分からなくなるため、マージの前に解決する。
    claude_export.chrome_path は実行ファイルの場所なので解決しない（絶対パスか空文字に
    限ることを _validate_claude_export が確かめる）。

    --config でパッケージ内の既定そのものを指した場合も既定として扱う
    （指した場所がパッケージの中なので、解決するとそこを入力先にしてしまう）。
    同じファイルかどうかは書き方に依らせない（相対指定でも既定は既定）。
    """
    if _is_package_config(config_path):
        return override
    base = config_path.parent
    rebased = dict(override)
    for section_name, keys in _REBASED_PATHS.items():
        section = override.get(section_name)
        if not isinstance(section, dict):
            continue    # 種別の誤りは _merge_override が既定と突き合わせて報告する
        resolved = dict(section)
        for key in section if keys is None else keys:
            value = section.get(key)
            # 文字列でない値と空文字は解決せずに通し、_merge_override と _validate に報告させる
            if isinstance(value, str) and value.strip():
                resolved[key] = _resolve_path_value(
                    value, base, label=f"{config_path} の {section_name}.{key}")
        rebased[section_name] = resolved
    return rebased


def _resolve_path_value(value: str, base: Path, *, label: str) -> str:
    """設定に書かれたディレクトリを、基準 base から解決した絶対パスにする。

    `~` は自分で展開する。設定ファイルはシェルを介さないため、展開しないと `~` という
    名前のディレクトリを黙って指す（雛形の作成ではそれが実際に作られる）。
    絶対パスと展開後のホーム配下はそのまま使う（pathlib の連結は右側が絶対なら基準を捨てる）。

    基準は絶対化してから連結する。カレントの config.yaml を暗黙に読んだ場合の親は `.` で、
    そのまま連結すると相対パスのまま残り、「設定の置き場所が基準」ではなく実行時の
    カレント基準になってしまう。
    """
    try:
        path = Path(value).expanduser()
    except RuntimeError:
        # ホームディレクトリを特定できない環境。書かれたとおりに `~` のディレクトリを
        # 指すより、意図と違う場所を使わずに止める
        raise ValueError(f"{label} の '~' を展開できません（ホームディレクトリが不明です）") from None
    if _is_ambiguous_path(path):
        raise ValueError(
            f"{label} の値 '{value}' は起点が実行時に決まる曖昧なパスです"
            "（ドライブ文字から始まる絶対パスか、設定ファイルからの相対パスで書いてください）"
        )
    return str(base.absolute() / path)


def _is_ambiguous_path(path: PurePath) -> bool:
    """ドライブかルートだけを持ち、起点が実行時に決まるパスか。

    Windows の `D:data`（D ドライブのカレント基準）と `/foo`（カレントドライブのルート
    基準）が該当する。どちらも連結では基準を捨てるうえ、指す場所がプロセスの状態で
    変わるため、入出力先としては受け付けない。POSIX では `D:data` はただの相対名、
    `/foo` は絶対パスなので該当しない（判定はネイティブの Path で行うこと）。
    """
    return bool(path.drive or path.root) and not path.is_absolute()


def _kind(value) -> str:
    """マージで区別する値の種別（表示用の名前）。

    辞書とそれ以外だけを見分けると、数値の位置にリストを書いた上書きが素通りして、
    後段の計算まで進んでから型エラーになる。
    """
    if isinstance(value, dict):
        return "辞書"
    if isinstance(value, list):
        return "リスト"
    return "値"


# 利用者が名前を決めるキー（組織名・workspace 名）の位置を表す記号。この位置だけは
# どんな名前とも一致し、他の階層のキーは既定との突き合わせで従来どおり閉じたままにする。
_ANY_NAME = "*"

# claude.ai からの CSV 取得（collect --source claude）の区画。単一スペースの組織は組織直下、
# 複数スペースの組織は workspace ごとに書く。org_id が空のままなら取得の対象にならない
# （書いた組織／workspace だけが対象）。kinds は省略時に 3 種すべて。
_CLAUDE_EXPORT_ENTRY = {
    "profile": "",
    "org_id": "",
    "kinds": list(claude_export.KINDS),
}

# organizations.<組織名> に書けるキーと、未指定を表す既定値。
# github_org は任意で、空のままなら GitHub 分析は無効（設定を書いた組織だけが対象）。
# secondary_breakeven_usd は副 workspace の損益分岐で、未指定は None で表す。
_ORGANIZATION_ENTRY = {
    "github_org": "",
    "workspaces": {},
    "secondary_breakeven_usd": None,
    "claude_export": _CLAUDE_EXPORT_ENTRY,
    "otel": {
        "bigquery": {"project": "", "dataset": "", "logs_table": ""},
        "organization_ids": [],
    },
    "cross_org": {"early": [], "rollout": ""},
}

# organizations.<組織名>.workspaces.<workspace名> に書けるキーと、未指定を表す既定値。
# 読む側が「書かれていない」を区別できるよう、空文字と None を未指定の印にする
# （上書き側に null を書くのは従来どおり拒否する）。
_WORKSPACE_ENTRY = {
    "primary": False,
    "label": "",
    "fixed_seat": "",
    "credit_limit_default_usd": None,
    "evaluation_months": None,
    "claude_export": _CLAUDE_EXPORT_ENTRY,
}

# 既定に列挙できないキー（利用者ごとの組織名・workspace 名）を書けるセクションと、その
# 各エントリの雛形。エントリの中身は雛形との突き合わせで従来どおり厳格に検査する
# （書けるキー・値の種別・空値の扱いが既定のセクションと同じになる）。
_DYNAMIC_ENTRIES: dict[tuple[str, ...], dict] = {
    ("organizations",): _ORGANIZATION_ENTRY,
    ("organizations", _ANY_NAME, "workspaces"): _WORKSPACE_ENTRY,
}


def _dynamic_entry(path: tuple[str, ...]) -> dict | None:
    """path の直下が利用者の決める名前を受けるなら、その各エントリの雛形。

    組織名は設定に書かれるまで分からないため、workspaces の位置は組織名を
    _ANY_NAME で伏せた形で照合する（静的なタプルでは一致しない）。
    """
    for pattern, template in _DYNAMIC_ENTRIES.items():
        if len(pattern) == len(path) and all(
            expected in (_ANY_NAME, actual)
            for expected, actual in zip(pattern, path)
        ):
            return template
    return None


# 廃止したキー（設定の階層のタプル）と書き換え先の案内。書いてあると、汎用の
# 「既定に存在しないキー」の代わりにこの案内つきでロードを止める
_REMOVED_KEYS = {
    ("decision_v2", "enabled"): (
        "廃止したキーです。判定の版は decision.version で選びます。"
        "従来の enabled: true は version: v2、enabled: false は version: v1 と同じです"
    ),
}


def _merge_override(base: dict, override: dict, *, label: str, path: tuple[str, ...] = ()) -> dict:
    """既定設定 base に上書き override を重ねた辞書を返す（base は変更しない）。

    辞書はキー単位で再帰マージし、リストと値は丸ごと置換する（単価表のような一覧は
    部分的に混ぜると意図しない並びになるため）。

    この設定はどの階層でもキーが閉じた集合なので、既定に無いキーはエラーにする。
    綴り違い（columns.spend.emial 等）を黙って無視すると、上書きしたつもりの値が
    効かないまま既定で分析が完走してしまう。例外は `_DYNAMIC_ENTRIES` に挙げた
    セクションの直下だけで、そこは利用者が名前を決めるキー（組織名）を受ける。
    """
    merged = dict(base)
    for key, value in override.items():
        where = ".".join((*path, str(key)))
        if key not in base:
            removed = _REMOVED_KEYS.get((*path, str(key)))
            if removed is not None:
                raise ValueError(f"{label} の '{where}' は{removed}")
            template = _dynamic_entry(path)
            if template is None:
                raise ValueError(
                    f"{label} の '{where}' は既定に存在しないキーです（綴りを確認してください）")
            # 雛形は入れ子の辞書とリストを持つ。エントリごとに複製し、書かなかった項目が
            # 組織どうし・雛形そのものと同じオブジェクトを共有しないようにする
            current = copy.deepcopy(template)
        else:
            current = base[key]
        if value is None:
            raise ValueError(
                f"{label} の '{where}' の値が空です"
                "（既定のままにする項目は行ごと消してください）"
            )
        want, got = _kind(current), _kind(value)
        if want != got:
            raise ValueError(
                f"{label} の '{where}' は{want}で指定してください（{got}が書かれています）")
        merged[key] = (
            _merge_override(current, value, label=label, path=(*path, str(key)))
            if want == "辞書" else value
        )
    return merged


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite(value: object) -> bool:
    """有限の実数か。float 化で桁あふれする巨大な int も False。

    金額・比率には NaN・Infinity も使えない（比較が常に偽になり、判定が黙って
    変わる）ので、数値の検査はすべてこちらを通す。
    """
    try:
        return _is_number(value) and math.isfinite(value)
    except OverflowError:
        return False


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_paths(cfg: dict, errors: list[str]) -> None:
    # 入出力ディレクトリ。空文字はカレントディレクトリとして解決され、意図しない場所を
    # 入力元・出力先にする（--input-dir の省略時にだけ効くので気づきにくい）
    paths = cfg["paths"]
    if not isinstance(paths, dict):
        errors.append("paths セクションが辞書ではありません")
        return
    for key in ("input", "output"):
        if not _is_text(paths.get(key)):
            errors.append(f"paths.{key} は空でない文字列が必要です")


def _validate_seats(cfg: dict, errors: list[str]) -> None:
    seats = cfg["seats"]
    for seat in ("standard", "premium"):
        settings = seats.get(seat)
        if not isinstance(settings, dict):
            errors.append(f"seats.{seat} がありません")
            continue
        if not _is_finite(settings.get("price_usd")) or settings["price_usd"] < 0:
            errors.append(f"seats.{seat}.price_usd は 0 以上の有限な数値が必要です")
        allowance = settings.get("allowance_usd")
        if not isinstance(allowance, dict):
            errors.append(f"seats.{seat}.allowance_usd がありません")
            continue
        for scenario in ("low", "mid", "high"):
            value = allowance.get(scenario)
            if not _is_finite(value) or value < 0:
                errors.append(
                    f"seats.{seat}.allowance_usd.{scenario} は 0 以上の有限な数値が必要です"
                )
        if all(
            _is_finite(allowance.get(key)) for key in ("low", "mid", "high")
        ) and not allowance["low"] <= allowance["mid"] <= allowance["high"]:
            errors.append(
                f"seats.{seat}.allowance_usd は low <= mid <= high が必要です"
            )

    standard, premium = seats.get("standard"), seats.get("premium")
    if (
        isinstance(standard, dict)
        and isinstance(premium, dict)
        and _is_finite(standard.get("price_usd"))
        and _is_finite(premium.get("price_usd"))
        and premium["price_usd"] <= standard["price_usd"]
    ):
        errors.append("seats.premium.price_usd は standard より大きい必要があります")


def _validate_decision(cfg: dict, errors: list[str]) -> None:
    decision = cfg["decision"]
    if decision.get("version") not in ("v1", "v2"):
        errors.append("decision.version は v1 / v2 で指定してください")
    # 真偽値は int の一種なので _is_integer で除く（yes と書くと 1 として通ってしまう）
    if (
        not _is_integer(decision.get("hysteresis_months"))
        or decision["hysteresis_months"] < 1
    ):
        errors.append("decision.hysteresis_months は 1 以上の整数が必要です")
    if (
        not _is_finite(decision.get("buffer_ratio"))
        or not 0 <= decision["buffer_ratio"] <= 1
    ):
        errors.append("decision.buffer_ratio は 0〜1 の数値が必要です")
    if (
        not _is_finite(decision.get("censoring_margin"))
        or decision["censoring_margin"] <= 0
    ):
        errors.append("decision.censoring_margin は正の数値が必要です")


def _validate_decision_v2(cfg: dict, errors: list[str]) -> None:
    # V2判定の設定。版が v1 のあいだも値を検査する（有効化した時点で壊れている
    # 設定に気づくのでは遅い。編集ミスは編集した実行で検出する）
    decision = cfg["decision_v2"]
    if not isinstance(decision, dict):
        errors.append("decision_v2 セクションが辞書ではありません")
        return
    for direction in ("upgrade", "downgrade"):
        section = decision.get(direction)
        months = (
            section.get("min_complete_months") if isinstance(section, dict) else None
        )
        if not _is_integer(months) or months < 1:
            errors.append(
                f"decision_v2.{direction}.min_complete_months は 1 以上の整数が必要です"
            )
    days = decision.get("recent_seat_change_days")
    if not _is_integer(days) or days < 1:
        errors.append("decision_v2.recent_seat_change_days は 1 以上の整数が必要です")
    # Premium を正当化する需要の線。0 以下だと需要ゼロのユーザまで線を上回ったことに
    # なり、降格の候補が全員消えて昇格の候補が全員になる（allowance の推定値ではなく
    # 方針として決める額なので、大小関係の検査は持たない）
    line = decision.get("premium_justification_usd")
    if not _is_finite(line) or line <= 0:
        errors.append(
            "decision_v2.premium_justification_usd は正の有限な数値が必要です"
        )
    margin = decision.get("observed_billing_margin_usd")
    if not _is_finite(margin) or margin < 0:
        errors.append(
            "decision_v2.observed_billing_margin_usd は 0 以上の有限な数値が必要です"
        )


def _validate_usage_credits(cfg: dict, errors: list[str]) -> None:
    # 追加クレジットの表示閾値。既定設定が必ず持ち、上書きはキーを消せないため常に検査する
    # （NaN は上限到達の判定を黙って変え、非有限値は設定値の金額表示も壊す）
    usage_credits = cfg["usage_credits"]
    if not isinstance(usage_credits, dict):
        errors.append("usage_credits セクションが辞書ではありません")
        return
    for key in ("cap_tolerance_usd", "grant_suggested_cap_usd"):
        if not _is_finite(usage_credits.get(key)) or usage_credits[key] < 0:
            errors.append(f"usage_credits.{key} は 0 以上の有限な数値が必要です")


def _validate_github(cfg: dict, errors: list[str]) -> None:
    """コミット行数の閾値と、過去キャッシュを読む月数を検査する。"""
    section = cfg["github"]
    if not isinstance(section, dict):
        errors.append("github セクションが辞書ではありません")
        return
    lines = section.get("large_commit_lines")
    if not _is_integer(lines) or lines < 1:
        errors.append("github.large_commit_lines は 1 以上の整数が必要です")
    months = section.get("commit_lookback_months")
    if not _is_integer(months) or not 0 <= months <= 12:
        errors.append("github.commit_lookback_months は 0 以上 12 以下の整数が必要です")


def _validate_adoption(cfg: dict, errors: list[str]) -> None:
    """表とレポートの有効・無効（真偽値）と、管轄外の検知の下限を検査する。

    数値や文字列を真偽として読むと、`enabled: "false"` のような書き方が有効の意味に
    なるため。下限は1以上の整数（真偽値は不可）で、無効でも検査する。
    null と未知のキーは上書きのマージが止める。
    """
    section = cfg["adoption"]
    if not isinstance(section, dict):
        errors.append("adoption セクションが辞書ではありません")
        return
    if not isinstance(section.get("enabled"), bool):
        errors.append("adoption.enabled は真偽値（true / false）が必要です")
    minimum = section.get("outside_org_min_lines")
    if not _is_integer(minimum) or minimum < 1:
        errors.append("adoption.outside_org_min_lines は1以上の整数が必要です")


def _validate_otel(cfg: dict, errors: list[str]) -> None:
    """取得元の字句・UUID、読み取り量の上限と網羅率の設定を検査する。"""
    common = cfg["otel"]
    if not isinstance(common, dict):
        errors.append("otel セクションが辞書ではありません")
        return
    maximum = common.get("maximum_bytes_billed")
    if not _is_integer(maximum) or maximum < 1:
        errors.append("otel.maximum_bytes_billed は 1 以上の整数が必要です")
    products = common.get("coverage_products")
    if not isinstance(products, list) or not products or not all(map(_is_text, products)):
        errors.append("otel.coverage_products は空でない文字列を1つ以上持つリストが必要です")
    for name in _duplicate_product_names(common, "coverage_products"):
        errors.append(f"otel.coverage_products に同じ product 名が複数あります: {name}")
    ratio = common.get("coverage_warning_ratio")
    if not _is_finite(ratio) or not 0 < ratio <= 1:
        errors.append("otel.coverage_warning_ratio は 0 より大きく 1 以下の数値が必要です")
    minimum = common.get("coverage_min_output_tokens")
    if not _is_integer(minimum) or minimum < 0:
        errors.append("otel.coverage_min_output_tokens は 0 以上の整数が必要です")
    organizations = cfg["organizations"]
    if not isinstance(organizations, dict):
        return
    for name, entry in organizations.items():
        if not isinstance(entry, dict):
            continue
        section = entry.get("otel", {})
        where = f"organizations.{name}.otel"
        if not isinstance(section, dict):
            errors.append(f"{where} は辞書が必要です")
            continue
        bq = section.get("bigquery", {})
        if not isinstance(bq, dict):
            errors.append(f"{where}.bigquery は辞書が必要です")
            continue
        values = [bq.get(key, "") for key in ("project", "dataset", "logs_table")]
        for key, value in zip(("project", "dataset", "logs_table"), values):
            if value != "" and not otel_collect.is_bigquery_name(value):
                errors.append(f"{where}.bigquery.{key} は英数字と _・- の文字列が必要です")
        ids = section.get("organization_ids", [])
        if not isinstance(ids, list) or not all(
            isinstance(value, str) and _CLAUDE_ORG_ID_RE.fullmatch(value) for value in ids
        ):
            errors.append(f"{where}.organization_ids は claude.ai の組織 UUID のリストが必要です")
            continue
        normalized = [value.lower() for value in ids]
        if len(set(normalized)) != len(normalized):
            errors.append(f"{where}.organization_ids に重複があります")
        if not any(values) and not ids:
            continue
        if not all(values):
            errors.append(f"{where}.bigquery は project・dataset・logs_table の3つとも必要です")
        # 不正な claude_export の形は既存の検査が報告する。継承の関数には検査できる
        # 形だけを渡し、利用者の型の誤りを内部の TypeError にしない。
        sections = [entry.get("claude_export", {})]
        workspaces = entry.get("workspaces", {})
        if not isinstance(workspaces, dict):
            continue
        if any(not isinstance(value, dict) for value in workspaces.values()):
            continue
        sections.extend(value.get("claude_export", {}) for value in workspaces.values())
        if any(not isinstance(value, dict) or not isinstance(value.get("org_id", ""), str)
               for value in sections):
            continue
        if not otel_collect.organization_ids(entry):
            errors.append(f"{where} の絞り込みに使う組織 UUID がありません。"
                          "organization_ids または claude_export.org_id を設定してください")


def _validate_cross_org(cfg: dict, errors: list[str]) -> None:
    """共通の比較条件と、組織ごとの比較期間と本格導入月を検査する。"""
    common = cfg["cross_org"]
    if isinstance(common, dict):
        roles = common.get("roles")
        if not isinstance(roles, list) or not roles or not all(map(_is_text, roles)):
            errors.append("cross_org.roles は空でない文字列を1つ以上持つリストが必要です")
        elif len({role.strip() for role in roles}) != len(roles):
            errors.append("cross_org.roles は前後の空白を除いた職種名が重複しないようにしてください")
        for key, minimum in (
            ("min_people", 3), ("min_early_prs", 1), ("min_pr_change", 1),
            ("min_line_change", 1), ("quick_minutes", 1), ("slow_min_prs", 1),
            ("min_request_change", 1),
        ):
            value = common.get(key)
            if not _is_integer(value) or value < minimum:
                errors.append(f"cross_org.{key} は {minimum} 以上の整数が必要です")
        rate = common.get("change_rate")
        valid_rate = _is_finite(rate) and rate > 0
        if not valid_rate:
            errors.append("cross_org.change_rate は 0 より大きい有限な数値が必要です")
        checks = common.get("check_rates")
        if not isinstance(checks, list) or len(checks) != 2:
            errors.append("cross_org.check_rates は2つの数値のリストが必要です")
        elif any(not _is_finite(check) or check <= 0 for check in checks):
            errors.append("cross_org.check_rates の各値は 0 より大きい有限な数値が必要です")
        elif valid_rate and not checks[0] < rate < checks[1]:
            errors.append("cross_org.check_rates は 1つ目 < change_rate < 2つ目 にしてください")
        slow_ratios = {}
        for key in ("slow_ratio", "slow_without_one_ratio"):
            value = common.get(key)
            if _is_finite(value) and value > 1:
                slow_ratios[key] = value
            else:
                errors.append(f"cross_org.{key} は 1 より大きい有限な数値が必要です")
        if (
            len(slow_ratios) == 2
            and slow_ratios["slow_without_one_ratio"] > slow_ratios["slow_ratio"]
        ):
            errors.append("cross_org.slow_without_one_ratio は slow_ratio 以下にしてください")
        step_ratio = common.get("step_ratio")
        if not _is_finite(step_ratio) or step_ratio <= 1:
            errors.append("cross_org.step_ratio は 1 より大きい有限な数値が必要です")
        _validate_cross_org_holidays(common.get("holidays"), errors)
    else:
        errors.append("cross_org セクションが辞書ではありません")

    organizations = cfg["organizations"]
    if not isinstance(organizations, dict):
        return
    for name, entry in organizations.items():
        if not isinstance(entry, dict):
            continue
        section = entry.get("cross_org", {})
        where = f"organizations.{name}.cross_org"
        if not isinstance(section, dict):
            errors.append(f"{where} は辞書が必要です")
            continue
        early = section.get("early", [])
        if not isinstance(early, list) or (early and len(early) != 2):
            errors.append(f"{where}.early は初月と末月のリスト（指定しない場合は空）が必要です")
        elif any(not isinstance(month, str) for month in early):
            errors.append(f"{where}.early の各月は引用符で囲んだ文字列で指定してください")
        elif any(not calendar_months.is_month(month) for month in early):
            errors.append(f"{where}.early の各月は YYYY-MM 形式で指定してください")
        elif early and early[0] >= early[1]:
            errors.append(f"{where}.early は初月より後の月を末月に指定してください（2か月以上）")
        rollout = section.get("rollout", "")
        if not isinstance(rollout, str):
            errors.append(f"{where}.rollout は引用符で囲んだ文字列で指定してください")
        elif rollout and not calendar_months.is_month(rollout):
            errors.append(f"{where}.rollout は YYYY-MM 形式で指定してください")


def _validate_cross_org_holidays(holidays: object, errors: list[str]) -> None:
    if not isinstance(holidays, list):
        errors.append("cross_org.holidays はリストで指定してください")
        return
    if any(not isinstance(day, str) for day in holidays):
        errors.append("cross_org.holidays の各日は引用符で囲んだ文字列で指定してください")
    seen = set()
    for day in holidays:
        if not isinstance(day, str):
            continue
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
                raise ValueError
            dt.date.fromisoformat(day)
        except ValueError:
            errors.append(f"cross_org.holidays の {day!r} は YYYY-MM-DD 形式の実在する日が必要です")
            continue
        if day in seen:
            errors.append(f"cross_org.holidays の {day!r} が重複しています")
        seen.add(day)


def _validate_claude_export(cfg: dict, errors: list[str]) -> None:
    # claude.ai からの CSV 取得の共通設定。既定設定が必ず持ち、上書きはキーを消せないため
    # 常に検査する（取得を使わない組織しかなくても、編集ミスは編集した実行で検出する）
    section = cfg["claude_export"]
    if not isinstance(section, dict):
        errors.append("claude_export セクションが辞書ではありません")
        return
    chrome_path = section.get("chrome_path")
    if not isinstance(chrome_path, str):
        errors.append("claude_export.chrome_path は文字列が必要です（空文字で自動検出）")
    elif chrome_path and not _is_absolute_setting(chrome_path):
        # 実行ファイルの場所は設定ファイルの置き場所を基準に解決しない（どこから実行しても
        # 同じ Chrome を指すよう、絶対パスで書いてもらう）
        errors.append(
            "claude_export.chrome_path は Chrome の実行ファイルの絶対パスか、空文字"
            "（自動検出）が必要です"
        )
    # 空文字はカレントディレクトリとして解決され、プロファイルやダウンロードを意図しない
    # 場所へ置く
    for key in ("profiles_dir", "staging_dir"):
        if not _is_text(section.get(key)):
            errors.append(f"claude_export.{key} は空でない文字列が必要です")
    minutes = section.get("timeout_minutes")
    if not _is_integer(minutes) or minutes < 1:
        errors.append("claude_export.timeout_minutes は 1 以上の整数が必要です")
    # 0 は「期限を過ぎたものだけを期限間近にする」の意味で使える
    days = section.get("login_warning_days")
    if not _is_integer(days) or days < 0:
        errors.append("claude_export.login_warning_days は 0 以上の整数が必要です")


def _is_absolute_setting(value: str) -> bool:
    """`~` を展開したうえで絶対パスか（展開できなければ False）。"""
    try:
        return Path(value).expanduser().is_absolute()
    except RuntimeError:
        return False


# claude.ai の組織 UUID（8-4-4-4-12 桁の16進。大文字小文字は問わない）
_CLAUDE_ORG_ID_RE = re.compile(
    r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")


def _validate_claude_export_entry(
    where: str, section: object, errors: list[str], org_ids: dict[str, list[str]]
) -> None:
    """組織または workspace の claude_export 区画を検査する。

    org_id が空なら不活性。ただし profile や既定と違う kinds が書かれている形は
    エラーにする（有効にしたつもりの設定を黙って不活性にしない）。kinds の型・値・重複は
    不活性の区画でも検査する。有効な区画の org_id は org_ids へ集め、同じスペースを
    2か所に書いた設定を呼び出し側が検出できるようにする。
    """
    where = f"{where}.claude_export"
    if not isinstance(section, dict):
        errors.append(f"{where} は辞書が必要です")
        return
    kinds = section.get("kinds")
    if not (
        isinstance(kinds, list)
        and kinds
        and all(isinstance(kind, str) and kind in claude_export.KINDS for kind in kinds)
        and len(set(kinds)) == len(kinds)
    ):
        errors.append(
            f"{where}.kinds は {' / '.join(claude_export.KINDS)} から重複なく1つ以上を"
            "並べたリストが必要です"
        )
    org_id, profile = section.get("org_id", ""), section.get("profile", "")
    if not isinstance(org_id, str):
        errors.append(f"{where}.org_id は文字列が必要です")
        return
    if not isinstance(profile, str):
        errors.append(f"{where}.profile は文字列が必要です")
        return
    if not org_id:
        if profile or kinds != _CLAUDE_EXPORT_ENTRY["kinds"]:
            errors.append(
                f"{where} に org_id がありません。取得を有効にするには org_id"
                "（claude.ai の組織 UUID）が必要です。使わない組織では claude_export を"
                "書かないでください"
            )
        return
    if _CLAUDE_ORG_ID_RE.fullmatch(org_id):
        org_ids.setdefault(org_id.lower(), []).append(where)
    else:
        errors.append(
            f"{where}.org_id は claude.ai の組織 UUID（8-4-4-4-12 桁の16進）が必要です")
    if not claude_export.is_profile_name(profile):
        errors.append(
            f"{where}.profile は英数字と . _ - からなる名前が必要です"
            "（プロファイルのディレクトリ名になります。. と .. は使えません）"
        )


# fixed_seat に書けるシート種別（空文字は「固定なし」）
_FIXED_SEATS = ("standard", "premium")


def _validate_workspaces(
    name: str, entry: dict, errors: list[str], org_ids: dict[str, list[str]]
) -> None:
    """組織の workspaces と、それに付随する損益分岐の設定を検査する。

    workspaces を書いた組織は主 workspace がちょうど1つに決まる必要がある。主が
    決まらないと、どのシートと設定を「その人の主アカウント」として読むかが決まらず、
    判定そのものが成立しない。0個と2個以上は原因が違うので別の文言で報告する。
    """
    breakeven = entry.get("secondary_breakeven_usd")
    if breakeven is not None and (not _is_finite(breakeven) or breakeven <= 0):
        errors.append(
            f"organizations.{name}.secondary_breakeven_usd は 0 より大きい有限な数値が"
            "必要です"
        )
    workspaces = entry.get("workspaces", {})
    if not isinstance(workspaces, dict):
        errors.append(f"organizations.{name}.workspaces は辞書が必要です")
        return

    primaries: list[str] = []
    named: list[str] = []
    # 表示名 → それを使う workspace。レポートは workspace を表示名だけで示すので、
    # 同じ表示名が2つあるとどちらのスペースの行・節なのかが読めなくなる
    labels: dict[str, list[str]] = {}
    for workspace, settings in workspaces.items():
        where = f"organizations.{name}.workspaces.{workspace}"
        if not _is_text(workspace):
            errors.append(
                f"organizations.{name}.workspaces のキーには workspace 名が必要です: "
                f"{workspace!r}"
            )
            continue
        # 名前の規則は組織名と同じ（ディレクトリ名になり、レポートの表示にも使う）。
        # 検証しないと、パス区切りや予約名を書いた設定がロードを通り、ディレクトリと
        # 突き合わせる検査のメッセージにそのまま載る
        try:
            validate_org_name(str(workspace))
        except ValueError as exc:
            errors.append(f"{where} は workspace 名として使えません: {exc}")
        else:
            named.append(str(workspace))
        if not isinstance(settings, dict):
            errors.append(f"{where} は辞書が必要です")
            continue
        primary = settings.get("primary", False)
        if not isinstance(primary, bool):
            errors.append(f"{where}.primary は真偽値が必要です")
        elif primary:
            primaries.append(str(workspace))
        label = settings.get("label", "")
        if not isinstance(label, str):
            errors.append(f"{where}.label は文字列が必要です")
        else:
            # 省略時の表示名はディレクトリ名（analyze の WorkspaceContext と同じ解決）
            labels.setdefault(label or str(workspace), []).append(str(workspace))
        seat = settings.get("fixed_seat", "")
        if not (isinstance(seat, str) and (not seat or seat in _FIXED_SEATS)):
            errors.append(
                f"{where}.fixed_seat は {' / '.join(_FIXED_SEATS)} のいずれかが必要です"
                "（省略するとシート種別を固定しません）"
            )
        limit = settings.get("credit_limit_default_usd")
        if limit is not None and (not _is_finite(limit) or limit < 0):
            errors.append(
                f"{where}.credit_limit_default_usd は 0 以上の有限な数値が必要です"
            )
        months = settings.get("evaluation_months")
        if months is not None and (not _is_integer(months) or months < 1):
            errors.append(f"{where}.evaluation_months は 1 以上の整数が必要です")
        _validate_claude_export_entry(where, settings.get("claude_export", {}), errors, org_ids)

    # 同じ入力ディレクトリを指しうる名前の組み合わせ（大文字小文字・文字の合成の違い）
    # は、どちらの workspace の設定なのかが環境によって変わるため拒否する
    try:
        check_org_name_collisions(named)
    except ValueError as exc:
        errors.append(f"organizations.{name}.workspaces の名前が衝突しています: {exc}")

    for label, owners in sorted(labels.items()):
        if len(owners) > 1:
            errors.append(
                f"organizations.{name}.workspaces の表示名（label。省略時は workspace 名）"
                f"「{label}」が重複しています（{' / '.join(sorted(owners))}）。"
                "レポートでスペースを見分けられるよう、組織内で別の名前にしてください"
            )

    if not workspaces:
        return
    if not primaries:
        errors.append(
            f"organizations.{name}.workspaces に primary: true の workspace が"
            "ありません（主 workspace をちょうど1つ決めてください）"
        )
    elif len(primaries) > 1:
        errors.append(
            f"organizations.{name}.workspaces の primary: true が複数あります"
            f"（{' / '.join(sorted(primaries))}）。主 workspace は1つだけにしてください"
        )


def _validate_organizations(cfg: dict, errors: list[str]) -> None:
    """組織ごとの設定（GitHub の対応表・複数 workspace）を検査する。

    キーの綴り違いは「一致する組織ディレクトリが無い」形になるため、ここでは止めずに
    doctor が報告する（入力の配置はロード時に分からない）。値の側は、GitHub の
    Organization 名として読める字句かをここで確かめる。読めない値を通すと、そのまま
    リクエストのパスへ入って「参照できません」とだけ報告することになり、設定の書き
    間違いだと分からなくなる。

    github_org は任意で、空のままなら GitHub 分析は無効（workspaces だけを書く組織が
    あるため、エントリの存在ではなく github_org の有無で有効・無効が決まる）。
    claude_export も同じく任意で、org_id を書いた組織／workspace だけが取得の対象になる。
    """
    organizations = cfg["organizations"]
    if not isinstance(organizations, dict):
        errors.append("organizations セクションが辞書ではありません")
        return
    # claude.ai の組織 UUID（小文字）→ それを書いた区画。同じスペースを2つの配置先へ
    # 落とすと、どちらの入力にも同じ CSV が入り、別々のスペースとして集計される
    org_ids: dict[str, list[str]] = {}
    for name, entry in organizations.items():
        if not _is_text(name):
            errors.append(f"organizations のキーには組織名が必要です: {name!r}")
            continue
        if not isinstance(entry, dict):
            errors.append(f"organizations.{name} は辞書が必要です")
            continue
        github_org = entry.get("github_org", "")
        if github_org != "" and not is_github_org_name(github_org):
            errors.append(
                f"organizations.{name}.github_org は GitHub の Organization 名が"
                "必要です（英数字とハイフンの1〜39文字。先頭と末尾は英数字で、"
                "ハイフンは連続しません）"
            )
        workspaces = entry.get("workspaces", {})
        section = entry.get("claude_export", _CLAUDE_EXPORT_ENTRY)
        if isinstance(workspaces, dict) and workspaces and section != _CLAUDE_EXPORT_ENTRY:
            # 入れ子レイアウトの組織は配置先が workspace ごとに分かれるので、組織直下の
            # 区画からはどの workspace へ置くかが決まらない
            errors.append(
                f"organizations.{name}.claude_export は workspaces を持つ組織には書けません"
                f"（organizations.{name}.workspaces.<workspace名>.claude_export に"
                " workspace ごとに書いてください）"
            )
        else:
            _validate_claude_export_entry(
                f"organizations.{name}", section, errors, org_ids)
        _validate_workspaces(name, entry, errors, org_ids)

    for org_id, owners in org_ids.items():
        if len(owners) > 1:
            errors.append(
                f"claude_export.org_id {org_id} が複数の区画に書かれています"
                f"（{' / '.join(owners)}）。1つのスペースは1か所にだけ書いてください"
            )


def _validate_cost_basis(cfg: dict, errors: list[str]) -> None:
    # 需要指標の算出基準。綴り違いは auto と同じ扱いで黙って通るため列挙を検証する
    # （小文字化して照合するのは pricing.resolve_cost_basis に合わせるため）
    basis = cfg.get("cost_basis", "auto")
    allowed = ("computed", "net_spend", "auto")
    if not (isinstance(basis, str) and basis.lower() in allowed):
        errors.append(f"cost_basis は {' / '.join(allowed)} のいずれかが必要です")


def _product_names(policy: dict, key: str) -> list[tuple[str, str]]:
    """正規化した product 名と設定上の表記を、記述順で返す。

    前後空白・大小文字・Unicode の正規化形式の違いは同じ product 名として扱う
    （設定ミスを拾うのが目的なので取りこぼしより誤検出に倒す）。比較そのものは
    組織名の衝突判定 ingest.check_org_name_collisions と同じだが、組織名は前後空白を
    含むこと自体を不正にしているのに対し、product 名は前後空白を落としてから
    比較する点だけが異なる。
    """
    names = policy.get(key)
    if not isinstance(names, list):
        return []
    return [
        (normalized, value.strip())
        for value in names
        if _is_text(value)
        and (normalized := normalize_product_name(value)) is not None
    ]


def _duplicate_product_names(policy: dict, key: str) -> list[str]:
    """同じ正規化名を2回目以降に記述したときの、元の表記。

    報告は設定の記述順（集合の反復順に依らない）。
    """
    seen: set[str] = set()
    repeated: list[str] = []
    for normalized, written in _product_names(policy, key):
        if normalized in seen:
            repeated.append(written)
        seen.add(normalized)
    return repeated


def _validate_product_policy(cfg: dict, errors: list[str]) -> None:
    # product の分類。既定設定が必ず持ち、上書きはキーを消せないため常に検査する
    # （欠けている場合は既定設定の破損として同じ経路で報告する）
    policy = cfg["product_policy"]
    if not isinstance(policy, dict):
        errors.append("product_policy セクションが辞書ではありません")
        return

    for key in ("primary", "supplementary", "prohibited"):
        names = policy.get(key)
        if not (isinstance(names, list) and all(_is_text(value) for value in names)):
            errors.append(f"product_policy.{key} は空でない文字列のリストが必要です")
    # 空リストは supplementary・prohibited では正当（該当なし）だが、primary が空だと
    # 「開発利用の主軸」を定義できず、活用の評価そのものが成立しない
    if isinstance(policy.get("primary"), list) and not policy["primary"]:
        errors.append("product_policy.primary には1つ以上の product 名が必要です")
    threshold = policy.get("supplementary_high_usd")
    if not _is_finite(threshold) or threshold < 0:
        errors.append(
            "product_policy.supplementary_high_usd は 0 以上の有限な数値が必要です"
        )

    # 同一リスト内の重複は分類こそ決まるが書き間違いなので弾く
    for key in ("primary", "supplementary", "prohibited"):
        repeated = _duplicate_product_names(policy, key)
        if repeated:
            errors.append(
                f"product_policy.{key} に同じ product 名が複数あります: "
                + ", ".join(repeated)
            )

    # 分類として排他なのは primary と supplementary だけ。prohibited は「この組織で
    # 使わせない」という直交する指定なので、primary・supplementary と重ねて書ける
    supplementary = {
        normalized for normalized, _ in _product_names(policy, "supplementary")
    }
    overlap = [
        written
        for normalized, written in _product_names(policy, "primary")
        if normalized in supplementary
    ]
    if overlap:
        errors.append(
            "product_policy の primary と supplementary に同じ product 名があります"
            "（どちらの分類として数えるかが決まりません）: " + ", ".join(overlap)
        )


def _validate_discussion_ranges(discussion: dict, errors: list[str]) -> None:
    """discussion の型検査後に、整数・秒数の範囲を検査する。

    回数は int() で黙って切り捨てられると意図と違う挙動になるため整数を要求する。
    秒数は inf/NaN を弾く（time.sleep(inf) は OverflowError で実行を止める）。
    """
    if (
        _is_integer(discussion.get("max_attempts"))
        and discussion["max_attempts"] < 1
    ):
        errors.append("discussion.max_attempts は 1 以上が必要です")
    if (
        _is_integer(discussion.get("min_output_chars"))
        and discussion["min_output_chars"] < 1
    ):
        errors.append("discussion.min_output_chars は 1 以上が必要です")
    if _is_integer(discussion.get("retries")) and discussion["retries"] < 0:
        errors.append("discussion.retries は 0 以上が必要です")
    if (
        not _is_finite(discussion.get("timeout_seconds"))
        or discussion["timeout_seconds"] <= 0
    ):
        errors.append("discussion.timeout_seconds は正の有限な数値が必要です")
    if (
        not _is_finite(discussion.get("retry_wait_seconds"))
        or discussion["retry_wait_seconds"] < 0
    ):
        errors.append("discussion.retry_wait_seconds は 0 以上の有限な数値が必要です")


def _validate_discussion(cfg: dict, errors: list[str]) -> None:
    # discussion の各項目は既定設定が必ず持ち、上書きはキーを消せないため、値の有無を
    # 条件にせず常に検査する（欠けている場合は既定設定の破損として同じ経路で報告する）
    discussion = cfg["discussion"]
    if not isinstance(discussion, dict):
        errors.append("discussion セクションが辞書ではありません")
        return

    for key in ("command", "model", "effort"):
        if not _is_text(discussion.get(key)):
            errors.append(f"discussion.{key} は空でない文字列が必要です")
    efforts = ("low", "medium", "high", "xhigh", "max")
    if discussion.get("effort") not in efforts:
        errors.append(f"discussion.effort は {'/'.join(efforts)} のいずれかが必要です")
    for key in ("max_attempts", "min_output_chars", "retries"):
        if not _is_integer(discussion.get(key)):
            errors.append(f"discussion.{key} は整数が必要です")
    _validate_discussion_ranges(discussion, errors)
    terms = discussion.get("allow_terms")
    if not (
        isinstance(terms, list)
        and all(isinstance(value, str) and value.strip() for value in terms)
    ):
        errors.append("discussion.allow_terms は空でない文字列のリストが必要です")


# 単価パターンに書けるキー。単価表はリストなので `_merge_override` のキー検査が届かない
# （リストは丸ごと置換され、要素の中身は突き合わせの対象にならない）。「どの階層でも
# キーが閉じた集合」を保つため、要素のキーはここで閉じる
_MODEL_PRICE_PATTERN_KEYS = frozenset({"match", "input", "output", "cache_read"})


def _validate_model_prices(cfg: dict, errors: list[str]) -> None:
    model_prices = cfg["model_prices"]
    patterns = model_prices.get("patterns")
    if not isinstance(patterns, list) or not patterns:
        errors.append("model_prices.patterns が空です")
    else:
        # match はモデル名との部分一致に使う文字列。数値等が入ると照合の時点で落ちる
        for index, pattern in enumerate(patterns):
            if isinstance(pattern, dict):
                # 綴り違いは「書いた設定が効かない」形になる（cache_raed と書くと倍率が
                # 黙って既定へ落ちる）。必須キーの検査より先に置くのは、必須キーの綴りを
                # 誤った場合に「無い」ではなく「その綴りは無い」と名指しできるため。
                # 並びは set の反復順に依らせない（同じ設定から常に同じ並びで報告する）
                for key in sorted(set(map(str, pattern)) - _MODEL_PRICE_PATTERN_KEYS):
                    errors.append(
                        f"'model_prices.patterns[{index}].{key}' は既定に存在しない"
                        "キーです（綴りを確認してください）"
                    )
            if (
                not isinstance(pattern, dict)
                or not _is_text(pattern.get("match"))
                or not _is_finite(pattern.get("input"))
                or not _is_finite(pattern.get("output"))
            ):
                errors.append(
                    f"model_prices.patterns[{index}] には match（空でない文字列）と"
                    "input/output（有限な数値）が必要です"
                )
                continue
            # cache_read（キャッシュ読取の倍率）は任意。0 以下・非有限の倍率は需要を
            # 黙って過小に（あるいは無限に）見せるので、書かれた場合だけ検査する
            if "cache_read" in pattern and not (
                _is_finite(pattern["cache_read"]) and pattern["cache_read"] > 0
            ):
                errors.append(
                    f"model_prices.patterns[{index}].cache_read は正の有限な数値が必要です"
                    "（省略すると cache_multipliers.read を使います）"
                )
    default = model_prices.get("default")
    if (
        not isinstance(default, dict)
        or not _is_finite(default.get("input"))
        or not _is_finite(default.get("output"))
    ):
        errors.append("model_prices.default には input/output の有限な数値が必要です")
    verified_models = model_prices.get("verified_models")
    if not (isinstance(verified_models, list) and all(_is_text(name) for name in verified_models)):
        errors.append("model_prices.verified_models は空でない文字列のリストが必要です")


def _validate_columns(cfg: dict, errors: list[str]) -> None:
    # 入力処理が参照するカラムエイリアスが columns セクションに定義されているか。
    # 任意列は入力CSV上では省略可能だが、正準化の設定自体は必須とする。
    columns = cfg["columns"]
    if not isinstance(columns, dict):
        errors.append("columns セクションが辞書ではありません")
        return
    for section, required in REQUIRED_COLUMNS.items():
        aliases_by_name = columns.get(section)
        if not isinstance(aliases_by_name, dict):
            errors.append(f"columns.{section} がありません")
            continue
        configured = [*required, *_OPTIONAL_COLUMNS.get(section, ())]
        for canonical in configured:
            aliases = aliases_by_name.get(canonical)
            if not isinstance(aliases, list) or not aliases:
                errors.append(
                    f"columns.{section}.{canonical} のエイリアス定義がありません"
                )


def _validate(cfg: dict) -> None:
    """料金改定などで config.yaml を編集した際のミスを実行前に検出する。"""
    errors: list[str] = []

    _validate_paths(cfg, errors)
    _validate_seats(cfg, errors)
    _validate_decision(cfg, errors)
    _validate_decision_v2(cfg, errors)
    _validate_usage_credits(cfg, errors)
    _validate_organizations(cfg, errors)
    _validate_github(cfg, errors)
    _validate_adoption(cfg, errors)
    _validate_claude_export(cfg, errors)
    _validate_otel(cfg, errors)
    _validate_cross_org(cfg, errors)
    _validate_cost_basis(cfg, errors)
    _validate_product_policy(cfg, errors)
    _validate_discussion(cfg, errors)
    _validate_model_prices(cfg, errors)
    _validate_columns(cfg, errors)

    if errors:
        raise ValueError("config.yaml の設定に問題があります:\n  - " + "\n  - ".join(errors))
