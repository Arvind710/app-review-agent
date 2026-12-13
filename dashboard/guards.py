"""Guards and thresholds for metrics (design §7)."""
from dataclasses import dataclass
from typing import Generic, TypeVar, Optional
from enum import Enum
import math

T = TypeVar("T")

class GuardState(Enum):
    OK = "OK"
    LOW_SIGNAL = "LOW_SIGNAL"
    TOO_SMALL = "TOO_SMALL"
    TOO_EARLY = "TOO_EARLY"
    UNRATED = "UNRATED"
    NOT_RECORDED = "NOT_RECORDED"

@dataclass
class Guarded(Generic[T]):
    state: GuardState
    value: Optional[T] = None
    why: str = ""

    def __bool__(self):
        return self.state == GuardState.OK

# Configurable minimums (design §7.1)
MIN_N = {
    "trend_obs": 2,       # min 2 weeks to compute trend
    "theme_size": 5,      # minimum theme size to report
    "version": 20,        # minimum reviews in a version to judge it
    "ratio": 5,           # minimum denominator for ratio/changes
    "pct_denom": 10,      # minimum denominator for percentages
    "low_signal": 30      # minimum admitted reviews per week
}

TREND_CLAMP = (0.25, 4.0)

def clamp(val: float) -> float:
    if math.isnan(val) or math.isinf(val):
        return val
    return max(TREND_CLAMP[0], min(val, TREND_CLAMP[1]))

def check_low_signal(pipeline_flag: bool, weekly_admitted: int) -> Guarded[bool]:
    """Two-signal low_signal resolver."""
    if pipeline_flag:
        return Guarded(GuardState.LOW_SIGNAL, True, "pipeline flag set")
    if weekly_admitted < MIN_N["low_signal"]:
        return Guarded(GuardState.LOW_SIGNAL, True, f"weekly N={weekly_admitted} < {MIN_N['low_signal']}")
    return Guarded(GuardState.OK, False)

def guard_ratio(num: float, den: float) -> Guarded[float]:
    """Guard for ratios requiring minimum denominator."""
    if den < MIN_N["ratio"]:
        return Guarded(GuardState.TOO_SMALL, why=f"denominator {den} < {MIN_N['ratio']}")
    if den == 0:
        return Guarded(GuardState.TOO_SMALL, why="denominator is 0")
    return Guarded(GuardState.OK, num / den)

def guard_pct(num: float, den: float) -> Guarded[float]:
    """Guard for percentages requiring minimum denominator."""
    if den < MIN_N["pct_denom"]:
        return Guarded(GuardState.TOO_SMALL, why=f"denominator {den} < {MIN_N['pct_denom']}")
    if den == 0:
        return Guarded(GuardState.TOO_SMALL, why="denominator is 0")
    return Guarded(GuardState.OK, num / den)

def guard_version(count_baseline: int, count_new: int) -> Guarded[bool]:
    """Guard for version release comparisons."""
    if count_baseline < MIN_N["version"] or count_new < MIN_N["version"]:
        return Guarded(GuardState.TOO_EARLY, why=f"needs N>={MIN_N['version']} both sides")
    return Guarded(GuardState.OK, True)

def check_theme_size(size: int) -> Guarded[int]:
    """Guard for minimum theme size."""
    if size < MIN_N["theme_size"]:
        return Guarded(GuardState.TOO_SMALL, why=f"size {size} < {MIN_N['theme_size']}")
    return Guarded(GuardState.OK, size)
