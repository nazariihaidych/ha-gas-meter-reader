"""Keep the Energy dashboard right when a saved reading is corrected or rejected.

The reading sensor is total_increasing, so Home Assistant's statistics add up
its changes. When a wrong value W was the sensor's state from t1 until the
next value replaced it at t2, the statistics counted (W - right) too much
from t1, and took it back at t2. Over the whole period the total is right,
but the dashboard shows a false bar at t1 and a negative one at t2.

The fix subtracts (W - right) from the statistics' running sum between t1 and
t2, with the recorder's own adjustment (what Developer tools → Statistics →
adjust sum does). It must wait until the hour containing t2 has been compiled:
statistics compiled later start from the adjusted sum and would count the
correction twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

# A sum adjustment applies to statistics rows starting at or after its time,
# so both ends are moved back to the start of their 5-minute period.
PERIOD = timedelta(minutes=5)
# Long-term statistics of an hour are compiled shortly after it ends.
COMPILED_AFTER = timedelta(hours=1, minutes=10)
# Home Assistant treats a drop of more than 10% as a meter reset; the simple
# fix is wrong then, so those are left for a person.
RESET_RATIO = 0.9
# Fixes that never find their end (the wrong value stays) are dropped after this.
GIVE_UP_AFTER = timedelta(days=3)


@dataclass(slots=True)
class FixPlan:
    """Add `adjust` to the running sum from `start`, take it back from `end`."""

    start: datetime
    end: datetime
    adjust: float

    @property
    def due(self) -> datetime:
        """When the statistics of the end are compiled and the fix can be applied."""
        return self.end.replace(minute=0, second=0, microsecond=0) + COMPILED_AFTER


Outcome = FixPlan | Literal["wait", "not_found", "not_needed", "reset"]


def _floor(t: datetime) -> datetime:
    return t.replace(minute=t.minute - t.minute % 5, second=0, microsecond=0)


def plan_fix(
    changes: list[tuple[datetime, float | None]],
    wrong: float,
    right: float,
    since: datetime,
) -> Outcome:
    """Plan the statistics fix from the sensor's state history.

    changes: the sensor's states in time order, None where not a number.
    since: when the wrong value was saved; it became the state at or after it.
    """
    numeric: list[tuple[datetime, float]] = []
    for when, value in changes:
        if value is None:
            continue  # unknown or unavailable: the statistics skip these too
        if numeric and abs(numeric[-1][1] - value) < 1e-9:
            continue
        numeric.append((when, value))
    margin = timedelta(minutes=5)
    start = next(
        (
            i
            for i, (when, value) in enumerate(numeric)
            if abs(value - wrong) < 1e-9 and when >= since - margin
        ),
        None,
    )
    if start is None:
        return "not_found"  # never shown, e.g. an older reading than the sensor's
    if start + 1 >= len(numeric):
        return "wait"  # still the sensor's state
    t1, _ = numeric[start]
    t2, after = numeric[start + 1]
    before = numeric[start - 1][1] if start else None
    if (before is not None and wrong < RESET_RATIO * before) or after < RESET_RATIO * wrong:
        return "reset"
    plan = FixPlan(_floor(t1), _floor(t2), right - wrong)
    if plan.start == plan.end or abs(plan.adjust) < 1e-9:
        return "not_needed"
    return plan
