"""Dropout bookkeeping for one pump.

The pumps' WiFi modules fall off the network from time to time (the pump
keeps running its stored program; only control is lost). This tracker
turns the coordinator's poll outcomes into glanceable diagnostics: when
the pump was last reachable, how many times it has dropped out, and a
short log of recent outages with durations — enough to tell "the MCP-120
drops every night at 2am" from "they all blip when the AP reboots".

Pure logic, no Home Assistant imports, so it is unit-testable; the
coordinator feeds it poll outcomes and the diagnostic sensors read it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

# Enough to cover a week for a pump that drops several times a day, which is
# what the uptime figures are worked out from. Kept well under the recorder's
# 16 KB limit on a state's attributes (an event is ~110 bytes as JSON).
MAX_EVENTS = 50

DAY_S = 24 * 60 * 60
WEEK_S = 7 * DAY_S


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass
class DropoutTracker:
    last_contact: datetime | None = None
    offline_since: datetime | None = None
    count: int = 0
    # Round-trip time of the last successful poll. A pump whose latency
    # climbs for minutes before it goes is being interfered with or is at
    # the edge of range; one that sits flat and then vanishes lost its AP,
    # its DHCP lease or its power. The count alone can't tell those apart.
    last_latency_ms: int | None = None
    # Why the current (or most recent) outage is failing, as worked out by
    # the coordinator:
    #   "off_network" - it didn't answer a discovery broadcast either, so
    #                   it isn't on the LAN at all
    #   "no_response" - it answers discovery but won't hold a TCP session
    #                   (the firmware-hang signature)
    #   "unknown"     - discovery itself failed, so we can't tell
    failure_kind: str | None = None
    # Completed outages, oldest first: {"start": iso, "end": iso, "duration_s": int}
    events: list[dict[str, Any]] = field(default_factory=list)
    # When this pump's outcomes first started being recorded. Uptime over
    # "the last 7 days" is only honest for the part of those 7 days that
    # was actually watched - without this, a pump added an hour ago would
    # report a spotless week.
    watching_since: datetime | None = None
    _seeded: bool = False

    def record_success(self, now: datetime, latency_ms: int | None = None) -> None:
        if self.watching_since is None:
            self.watching_since = now
        if self.offline_since is not None:
            self.events.append(
                {
                    "start": _iso(self.offline_since),
                    "end": _iso(now),
                    "duration_s": int((now - self.offline_since).total_seconds()),
                    # Kept per episode, so a week of outages shows whether
                    # they were all the same failure or a mix.
                    "kind": self.failure_kind,
                }
            )
            del self.events[:-MAX_EVENTS]
            self.offline_since = None
        self.failure_kind = None
        self.last_contact = now
        if latency_ms is not None:
            self.last_latency_ms = latency_ms

    def record_failure(self, now: datetime, kind: str = "unknown") -> None:
        if self.watching_since is None:
            self.watching_since = now
        if self.offline_since is None:
            self.offline_since = now
            self.count += 1
        # Always the latest reading: an outage can start as "won't answer
        # TCP" and become "gone from the network" as the pump gives up.
        self.failure_kind = kind

    # -- reliability over a rolling window ---------------------------------
    #
    # Worked out from the outage log rather than counted separately, so it
    # survives a restart for free (the log is what the Dropouts sensor
    # restores). Time Home Assistant itself was not running is not known
    # either way and is counted as up, unless an outage spans it.

    def _spans(self, now: datetime) -> list[tuple[datetime, datetime]]:
        spans = []
        for event in self.events:
            start, end = _parse(event.get("start")), _parse(event.get("end"))
            if start is not None and end is not None:
                spans.append((start, end))
        if self.offline_since is not None:
            spans.append((self.offline_since, now))
        return spans

    def coverage_start(self, now: datetime, window_s: int) -> datetime:
        """Where the part of the window we can actually speak for begins."""
        start = now - timedelta(seconds=window_s)
        if self.watching_since is not None and self.watching_since > start:
            start = self.watching_since
        if len(self.events) >= MAX_EVENTS:
            # The log is full, so anything older than its first entry has
            # been dropped - don't claim uptime for a stretch whose outages
            # are no longer on record.
            oldest = _parse(self.events[0].get("start"))
            if oldest is not None and oldest > start:
                start = oldest
        return start

    def downtime_in_window(self, now: datetime, window_s: int) -> int:
        """Seconds spent unreachable within the covered part of the window."""
        start = self.coverage_start(now, window_s)
        total = 0.0
        for lo, hi in self._spans(now):
            lo, hi = max(lo, start), min(hi, now)
            if hi > lo:
                total += (hi - lo).total_seconds()
        return int(total)

    def uptime_pct(self, now: datetime, window_s: int) -> float | None:
        """Share of the covered window the pump was reachable, or None
        before anything has been observed."""
        if self.watching_since is None:
            return None
        covered = (now - self.coverage_start(now, window_s)).total_seconds()
        if covered <= 0:
            return None
        down = min(self.downtime_in_window(now, window_s), covered)
        return round(100.0 * (covered - down) / covered, 2)

    def outages_in_window(self, now: datetime, window_s: int) -> int:
        start = self.coverage_start(now, window_s)
        return sum(1 for _lo, hi in self._spans(now) if hi > start)

    def longest_outage_s(self, now: datetime, window_s: int) -> int:
        start = self.coverage_start(now, window_s)
        return int(
            max(
                ((min(hi, now) - max(lo, start)).total_seconds()
                 for lo, hi in self._spans(now) if hi > start),
                default=0,
            )
        )

    def as_attributes(self) -> dict[str, Any]:
        return {
            "last_contact": _iso(self.last_contact),
            "offline_since": _iso(self.offline_since),
            "last_failure": self.failure_kind,
            "latency_ms": self.last_latency_ms,
            "watching_since": _iso(self.watching_since),
            "recent": list(self.events),
        }

    def seed(
        self,
        count: int,
        events: list[dict[str, Any]],
        last_contact: datetime | None,
        offline_since: datetime | None,
        watching_since: datetime | None = None,
    ) -> None:
        """Merge persisted state in after a Home Assistant restart.

        This cannot assume a blank tracker. The coordinator's first
        refresh runs in async_setup_entry, *before* the platforms are
        forwarded, so the tracker has already recorded one poll outcome
        by the time the Dropouts sensor restores its state. Refusing to
        apply the restore in that case silently reset the count to zero
        on every restart - which destroyed exactly the long-run history
        the sensor exists to collect.

        Runs once; later calls are ignored so a reload can't double-count.
        """
        if self._seeded:
            return
        self._seeded = True

        # The watch began before the restart, not at it.
        if watching_since is not None and (
            self.watching_since is None or watching_since < self.watching_since
        ):
            self.watching_since = watching_since

        # Restored episodes are older than anything observed since boot.
        self.events = (list(events) + self.events)[-MAX_EVENTS:]

        if offline_since is not None and self.offline_since is not None:
            # The same outage is still running across the restart: the
            # restored count already includes it, and the real start is
            # the one from before the restart, so the duration spans it.
            self.count = count
            self.offline_since = offline_since
        elif offline_since is not None and self.last_contact is not None:
            # It was down before the restart and answered on the first
            # poll after it - so the outage ended somewhere in between.
            # Close it off rather than losing the episode entirely.
            self.count = count
            self.events.append(
                {
                    "start": _iso(offline_since),
                    "end": _iso(self.last_contact),
                    "duration_s": int((self.last_contact - offline_since).total_seconds()),
                }
            )
            del self.events[:-MAX_EVENTS]
        elif offline_since is not None:
            # It was down before the restart and no poll has resolved yet
            # (restore beat the first refresh): adopt the open episode so
            # the eventual recovery still spans the restart.
            self.count = count
            self.offline_since = offline_since
        else:
            # It was reachable before the restart. Anything counted since
            # boot is a genuinely new episode on top of the old total.
            self.count += count

        # Keep whichever contact is more recent: the restored one when the
        # pump hasn't answered since boot, the live one when it has.
        if last_contact is not None and (self.last_contact is None or last_contact > self.last_contact):
            self.last_contact = last_contact
