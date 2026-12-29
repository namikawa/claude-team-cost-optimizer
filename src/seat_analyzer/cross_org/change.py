"""同じ人たちの値を2つの期間で比べ、判定が変わる条件を調べる。"""

from __future__ import annotations

import enum
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction


@enum.unique
class Judgment(enum.StrEnum):
    """集まりの過半数で決める増減の判定。"""

    INCREASED = "increased"
    MIXED = "mixed"
    DECREASED = "decreased"


@enum.unique
class Check(enum.StrEnum):
    """判定の確かさの試し方。宣言順が出力の順。"""

    PERSON = "person"
    MONTH = "month"
    RATE = "rate"


@enum.unique
class Direction(enum.StrEnum):
    """2期間の値を比べた、1人の増減の向き。"""

    INCREASED = "increased"
    SMALL = "small"
    DECREASED = "decreased"


def _judgment(increased: int, decreased: int, people: int) -> Judgment:
    if increased * 2 > people:
        return Judgment.INCREASED
    if decreased * 2 > people:
        return Judgment.DECREASED
    return Judgment.MIXED


@dataclass(frozen=True)
class Change:
    """増・小幅・減の人数と、判定が変わった試し方、試せない試し方。

    changed_by と untestable は試し方の順で重複しない。ひと月を外すと判定が変わる
    場合だけ changed_months に該当月を昇順で持つ。片方の期間で月を外せず、もう片方で
    判定が変われば、month は両方の列に入る。判定と確かさは欄の食い違いを防ぐため導出する。
    """

    increased: int
    small: int
    decreased: int
    changed_by: tuple[Check, ...]
    changed_months: tuple[str, ...]
    untestable: tuple[Check, ...]

    def __post_init__(self) -> None:
        counts = (self.increased, self.small, self.decreased)
        if any(isinstance(count, bool) or not isinstance(count, int) for count in counts):
            raise TypeError("増・小幅・減の人数は整数が必要です")
        if any(count < 0 for count in counts):
            raise ValueError("増・小幅・減の人数は0以上が必要です")
        for checks in (self.changed_by, self.untestable):
            if any(not isinstance(check, Check) for check in checks):
                raise TypeError("確かさの試し方は Check が必要です")
            if checks != tuple(check for check in Check if check in checks):
                raise ValueError("確かさの試し方は重複なく宣言順に並べてください")
        if bool(self.changed_months) != (Check.MONTH in self.changed_by):
            raise ValueError("判定が変わった月は、月を外すと判定が変わる場合だけ必要です")
        if self.changed_months != tuple(sorted(set(self.changed_months))):
            raise ValueError("判定が変わった月は重複なく昇順に並べてください")

    @property
    def judgment(self) -> Judgment:
        """増か減が過半数を占めるか、3つの人数から判定する。"""
        people = self.increased + self.small + self.decreased
        return _judgment(self.increased, self.decreased, people)

    @property
    def certain(self) -> bool:
        """すべて試せて、どの試し方でも判定が変わらなかったか。"""
        return not self.changed_by and not self.untestable


def person_direction(
    before: float, after: float, before_months: int, after_months: int,
    *, rate: float, minimum: int,
) -> Direction:
    """1人の期間合計と正の月数から、月平均の増・小幅・減を割り算の前に決める。

    rate は比較元の月平均に対する割合、minimum は月あたりの差の下限。境目を正しく
    数えるため、割合は設定の十進表記で扱う。
    """
    first = Fraction(str(before)) if isinstance(before, float) else before
    last = Fraction(str(after)) if isinstance(after, float) else after
    difference = last * before_months - first * after_months
    boundary = max(
        first * after_months * Fraction(str(rate)), minimum * before_months * after_months,
    )
    if difference >= boundary:
        return Direction.INCREASED
    if -difference >= boundary:
        return Direction.DECREASED
    return Direction.SMALL


def person_directions(
    people: Sequence[Mapping[str, int | float]], before: Sequence[str], after: Sequence[str],
    *, rate: float, minimum: int,
) -> tuple[Direction, ...]:
    """両期間の全月の値を持つ people から、各人の月平均の増減を入力順に返す。

    両期間に1か月以上を使う。rate と minimum は割合と月あたりの差の下限。
    集計の判定と複数の指標を組み合わせる人数に同じ向きを使えるようにする。
    """
    return tuple(
        person_direction(
            sum(person[month] for month in before), sum(person[month] for month in after),
            len(before), len(after), rate=rate, minimum=minimum,
        )
        for person in people
    )


def judge_change(
    people: Sequence[Mapping[str, int | float]], early: Sequence[str], recent: Sequence[str],
    *, rate: float, check_rates: tuple[int | float, int | float], minimum: int,
) -> Change:
    """同じ2人以上について、早い時期と直近の各1か月以上の値を比べる。

    people の各行は使う全月の値を持つ。rate と minimum は元の判定の割合と下限。
    人、月、割合を1条件ずつ変えて判定し直し、判定が変わる条件を残す。
    """
    if len(people) < 2 or not early or not recent:
        raise ValueError("増減の判定には2人以上と、両期間に1か月以上が必要です")

    original_directions = person_directions(people, early, recent, rate=rate, minimum=minimum)
    original = Counter(original_directions)
    increased = original[Direction.INCREASED]
    decreased = original[Direction.DECREASED]
    judgment = _judgment(increased, decreased, len(people))
    changed_by = []
    without_person = {
        _judgment(
            increased - (direction is Direction.INCREASED),
            decreased - (direction is Direction.DECREASED),
            len(people) - 1,
        )
        for direction in original_directions
    }
    if any(trial is not judgment for trial in without_person):
        changed_by.append(Check.PERSON)

    def changes(before: Sequence[str], after: Sequence[str], ratio: float) -> bool:
        trial = Counter(person_directions(people, before, after, rate=ratio, minimum=minimum))
        current = _judgment(trial[Direction.INCREASED], trial[Direction.DECREASED], len(people))
        return current is not judgment

    changed_months = set()
    if len(early) > 1:
        changed_months.update(
            month for index, month in enumerate(early)
            if changes((*early[:index], *early[index + 1:]), recent, rate)
        )
    if len(recent) > 1:
        changed_months.update(
            month for index, month in enumerate(recent)
            if changes(early, (*recent[:index], *recent[index + 1:]), rate)
        )
    if changed_months:
        changed_by.append(Check.MONTH)
    rate_changes = tuple(changes(early, recent, ratio) for ratio in check_rates)
    if any(rate_changes):
        changed_by.append(Check.RATE)
    untestable = (Check.MONTH,) if min(len(early), len(recent)) == 1 else ()
    return Change(
        increased, original[Direction.SMALL], decreased, tuple(changed_by),
        tuple(sorted(changed_months)), untestable,
    )
