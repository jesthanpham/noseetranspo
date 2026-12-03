"""Infer when each trip reached each stop, from minute-by-minute vehicle positions.

Rule (written up in the README's "How we measure"):
- "stopped": the earliest ping where the vehicle reported STOPPED_AT that stop.
- "passed": the bus never reported STOPPED_AT there, but it was heading to that stop and a later
  ping shows a higher stop sequence; the arrival time is that later ping's time. This can run up
  to one polling interval late.
- A stop the bus never reported as its current stop gets no arrival, since we can't tell when it
  went by.
The service date comes from the trip's start_date, so trips running past midnight count toward
the day they started. Without a start_date, it's the Ottawa local date of the trip's first ping.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from transit.config import TZ
from transit.parse import VehiclePing


@dataclass(frozen=True)
class Arrival:
    service_date: date
    trip_id: str
    route_id: str
    stop_id: str
    stop_sequence: int
    arrived_at: int
    method: Literal["stopped", "passed"]


def _service_date(start_date: str | None, first_ts: int) -> date:
    if start_date:
        return datetime.strptime(start_date, "%Y%m%d").date()
    return datetime.fromtimestamp(first_ts, TZ).date()


def _trip_arrivals(pings: list[VehiclePing]) -> list[Arrival]:
    service_date = _service_date(pings[0].start_date, pings[0].ts)
    route_id = next((p.route_id for p in pings if p.route_id), "")
    stop_ids: dict[int, str] = {}
    stopped: dict[int, int] = {}
    for p in pings:
        if p.stop_sequence is None or p.stop_id is None:
            continue
        stop_ids.setdefault(p.stop_sequence, p.stop_id)
        if p.status == "STOPPED_AT":
            stopped.setdefault(p.stop_sequence, p.ts)

    arrivals = []
    for seq, stop_id in sorted(stop_ids.items()):
        if seq in stopped:
            arrivals.append(
                Arrival(service_date, pings[0].trip_id, route_id, stop_id, seq, stopped[seq], "stopped")
            )
            continue
        passed = next((p.ts for p in pings if p.stop_sequence is not None and p.stop_sequence > seq), None)
        if passed is not None:
            arrivals.append(Arrival(service_date, pings[0].trip_id, route_id, stop_id, seq, passed, "passed"))
    return arrivals


def infer_arrivals(pings: Iterable[VehiclePing]) -> list[Arrival]:
    unique = {(p.vehicle_id, p.ts, p.trip_id): p for p in pings}
    trips: dict[tuple[str, str | None], list[VehiclePing]] = defaultdict(list)
    for p in unique.values():
        trips[(p.trip_id, p.start_date)].append(p)
    arrivals = []
    for trip_pings in trips.values():
        trip_pings.sort(key=lambda p: p.ts)
        arrivals.extend(_trip_arrivals(trip_pings))
    return arrivals
