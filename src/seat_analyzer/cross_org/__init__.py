"""全組織の対象月までの月別集計と、期間・注意を作る（設計書 §28.3〜28.5・§28.11）。

読むのは入力の CSV と月ごとの材料集めが使う保存済みのキャッシュで、外部には問い合わせない。
ファイルも標準出力も書かず、注意の文も作らない。入力の誤りで止める例外の文はここで作る。
集計結果に人の名前・メール・入力のパスを入れない。分析できなかった月の理由は端末で
知らせるため、集計結果とは別に返す。
"""

from .change import (
    Change as Change,
    Check as Check,
    Direction as Direction,
    Judgment as Judgment,
    judge_change as judge_change,
    person_direction as person_direction,
    person_directions as person_directions,
)
from .periods import (
    compare_periods as compare_periods,
    usage_start as usage_start,
)
from .pipeline import build as build
from .pr_details import (
    MergedPr as MergedPr,
    repository_growth as repository_growth,
    slower_tail as slower_tail,
    summarize_prs as summarize_prs,
)
from .trend import (
    build_calendar as build_calendar,
    business_days as business_days,
    measure_trend as measure_trend,
)
from .values import (
    AnalysisFailure as AnalysisFailure,
    BusinessCalendar as BusinessCalendar,
    BusinessMonth as BusinessMonth,
    CrossOrgBuild as CrossOrgBuild,
    CrossOrgData as CrossOrgData,
    Group as Group,
    GroupLines as GroupLines,
    GroupPrs as GroupPrs,
    GroupRequests as GroupRequests,
    IncreasedPeople as IncreasedPeople,
    Issue as Issue,
    LinesPerRequest as LinesPerRequest,
    Material as Material,
    MissingMaterial as MissingMaterial,
    MonthValue as MonthValue,
    Organization as Organization,
    OrganizationMonth as OrganizationMonth,
    Period as Period,
    Periods as Periods,
    PeriodValue as PeriodValue,
    PrDetails as PrDetails,
    Reason as Reason,
    RepositoryGrowth as RepositoryGrowth,
    RequestDetails as RequestDetails,
    Rules as Rules,
    SlowerTail as SlowerTail,
    Trend as Trend,
)
