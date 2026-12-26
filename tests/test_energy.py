"""Planning the Energy statistics fix after a saved reading changed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.gas_meter_reader.energy import FixPlan, plan_fix

T0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_latest_reading_corrected() -> None:
    # 100 -> wrong 105.0 at 9:12 -> corrected to 103.0 at 11:47.
    changes = [(at(-60), 100.0), (at(12), 105.0), (at(167), 103.0)]
    plan = plan_fix(changes, 105.0, 103.0, since=at(12))
    assert plan == FixPlan(at(10), at(165), -2.0)
    assert plan.due == datetime(2026, 12, 20, 12, 10, tzinfo=UTC)  # 11:00 hour compiled


def test_window_ended_by_a_later_reading() -> None:
    changes = [(at(0), 100.0), (at(30), 109.0), (at(90), 110.0), (at(200), 112.0)]
    plan = plan_fix(changes, 109.0, 104.0, since=at(29))
    assert plan == FixPlan(at(30), at(90), -5.0)


def test_unavailable_and_repeated_states_are_skipped() -> None:
    changes = [(at(0), 100.0), (at(5), None), (at(6), 100.0), (at(20), 101.5), (at(21), None), (at(22), 101.5), (at(70), 101.0)]
    plan = plan_fix(changes, 101.5, 101.0, since=at(20))
    assert plan == FixPlan(at(20), at(70), -0.5)


def test_still_current_waits() -> None:
    assert plan_fix([(at(0), 100.0), (at(20), 105.0)], 105.0, 103.0, at(20)) == "wait"


def test_never_shown_is_not_found() -> None:
    # An older reading than the sensor's: the wrong value never became its state.
    assert plan_fix([(at(0), 100.0), (at(20), 110.0)], 105.0, 103.0, at(10)) == "not_found"
    # The same value long before the reading was saved does not count.
    assert plan_fix([(at(-300), 105.0), (at(0), 110.0)], 105.0, 103.0, at(10)) == "not_found"


def test_drop_over_ten_percent_is_left_to_a_person() -> None:
    changes = [(at(0), 100.0), (at(10), 1000.0), (at(60), 101.0)]
    assert plan_fix(changes, 1000.0, 101.0, at(10)) == "reset"


def test_corrected_within_five_minutes_needs_nothing() -> None:
    changes = [(at(0), 100.0), (at(11), 105.0), (at(13), 103.0)]
    assert plan_fix(changes, 105.0, 103.0, at(11)) == "not_needed"
