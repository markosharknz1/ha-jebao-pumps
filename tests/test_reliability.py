"""Uptime over a rolling window, worked out from the outage log.

The Dropouts count says how many times a pump fell off the network. It
cannot say whether six drops were six seconds or six hours, and since it
only ever goes up, two pumps cannot be compared by it. A percentage can.

The part worth testing is honesty about what was actually observed: a pump
that has only been watched for an hour must not report a spotless week.
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from custom_components.jebao_local.dropouts import (  # noqa: E402
    DAY_S,
    MAX_EVENTS,
    WEEK_S,
    DropoutTracker,
)

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def at(**delta) -> datetime:
    return T0 + timedelta(**delta)


def watched(days: float) -> DropoutTracker:
    """A tracker that has been watching, without incident, for `days`."""
    tracker = DropoutTracker()
    tracker.record_success(at(days=-days))
    return tracker


def test_nothing_observed_yet_reports_nothing_rather_than_100_percent():
    assert DropoutTracker().uptime_pct(T0, DAY_S) is None


def test_a_pump_that_never_dropped_is_100_percent():
    tracker = watched(10)
    assert tracker.uptime_pct(T0, DAY_S) == 100.0
    assert tracker.uptime_pct(T0, WEEK_S) == 100.0
    assert tracker.outages_in_window(T0, WEEK_S) == 0


def test_one_outage_takes_its_share_of_the_day():
    tracker = watched(10)
    tracker.record_failure(at(hours=-6))
    tracker.record_success(at(hours=-3))  # down for 3 of the last 24 hours
    assert tracker.uptime_pct(T0, DAY_S) == 87.5
    assert tracker.downtime_in_window(T0, DAY_S) == 3 * 3600
    assert tracker.outages_in_window(T0, DAY_S) == 1
    assert tracker.longest_outage_s(T0, DAY_S) == 3 * 3600


def test_an_outage_still_running_counts_up_to_now():
    tracker = watched(10)
    tracker.record_failure(at(hours=-12))
    assert tracker.uptime_pct(T0, DAY_S) == 50.0
    assert tracker.outages_in_window(T0, DAY_S) == 1
    # ...and keeps falling as the outage goes on.
    assert tracker.uptime_pct(at(hours=6), DAY_S) == 25.0


def test_only_the_part_of_an_outage_inside_the_window_counts():
    tracker = watched(10)
    tracker.record_failure(at(hours=-30))
    tracker.record_success(at(hours=-18))  # 12h long, 6h of it inside the last 24h
    assert tracker.downtime_in_window(T0, DAY_S) == 6 * 3600
    assert tracker.uptime_pct(T0, DAY_S) == 75.0
    assert tracker.downtime_in_window(T0, WEEK_S) == 12 * 3600


def test_an_outage_older_than_the_window_does_not_count():
    tracker = watched(10)
    tracker.record_failure(at(days=-3))
    tracker.record_success(at(days=-3, hours=2))
    assert tracker.uptime_pct(T0, DAY_S) == 100.0
    assert tracker.outages_in_window(T0, DAY_S) == 0
    assert tracker.outages_in_window(T0, WEEK_S) == 1


def test_a_pump_watched_for_an_hour_does_not_claim_a_spotless_week():
    """Half an hour down out of the one hour on record is 50%, not the
    99.7% it would be if the unwatched rest of the week counted as up."""
    tracker = watched(days=1 / 24)
    tracker.record_failure(at(minutes=-30))
    assert tracker.uptime_pct(T0, WEEK_S) == 50.0
    assert tracker.coverage_start(T0, WEEK_S) == at(hours=-1)


def test_a_full_log_does_not_claim_uptime_for_what_it_has_forgotten():
    """Once the log is full its oldest outages are gone, so the stretch
    before the first one still on record cannot be vouched for."""
    tracker = watched(10)
    for n in range(MAX_EVENTS + 5):
        start = at(days=-6, minutes=n * 20)
        tracker.record_failure(start)
        tracker.record_success(start + timedelta(minutes=1))
    assert len(tracker.events) == MAX_EVENTS
    oldest = datetime.fromisoformat(tracker.events[0]["start"])
    assert tracker.coverage_start(T0, WEEK_S) == oldest
    assert tracker.outages_in_window(T0, WEEK_S) == MAX_EVENTS


def test_the_watch_start_survives_a_restart():
    before = watched(5)
    before.record_failure(at(hours=-6))
    before.record_success(at(hours=-3))
    saved = before.as_attributes()

    after = DropoutTracker()
    after.record_success(at(minutes=-1))  # the first poll lands before the restore
    after.seed(
        before.count, saved["recent"],
        datetime.fromisoformat(saved["last_contact"]), None,
        datetime.fromisoformat(saved["watching_since"]),
    )
    assert after.watching_since == at(days=-5), "the watch began before the restart"
    assert after.uptime_pct(T0, DAY_S) == 87.5


def test_a_restore_from_before_the_watch_start_was_recorded_still_works():
    """State saved by an older version has no watching_since."""
    tracker = DropoutTracker()
    tracker.record_success(at(minutes=-10))
    tracker.seed(3, [], at(hours=-1), None)
    assert tracker.watching_since == at(minutes=-10)
    assert tracker.uptime_pct(T0, DAY_S) == 100.0


def test_a_damaged_log_entry_is_skipped_not_fatal():
    tracker = watched(10)
    tracker.events.append({"start": "not a time", "end": None, "duration_s": 5})
    assert tracker.uptime_pct(T0, DAY_S) == 100.0
