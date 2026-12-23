"""Infer when each trip reached each stop, from minute-by-minute GPS positions.

OC Transpo's vehicle feed has a position and a trip but no stop information, so arrivals are
measured from where the bus was (rule written up in the README's "How we measure"):
1. Each ping is projected onto the trip's route shape, giving distance along the route. Pings more
   than MAX_OFF_SHAPE_M from the shape are dropped, and so are pings that go backwards (GPS jitter).
   Each ping must be near the previous one along the route, so a route that doubles back over the
   same street is not confused with its other leg.
2. A stop's arrival time is linear interpolation between the last ping before the stop and the
   first ping at or after it (within AT_STOP_M counts as at it). Both pings must exist and be at
   most MAX_GAP_S apart; otherwise that stop gets no arrival (we can't tell when the bus went by).
Two buses can report the same trip (a replacement, or one still signed on to it), so each vehicle is
followed on its own and positions from different buses are never joined up. A stop passed by both
gets one arrival per bus; the daily job keeps the earliest.
The service date comes from the trip's start_date, so trips running past midnight count toward the
day they started. Without a start_date, it is the Ottawa local date of the trip's first ping.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from itertools import pairwise
from typing import Literal

from transit.config import TZ
from transit.geometry import TripGeometry
from transit.parse import VehiclePing

MAX_GAP_S = 180  # three one-minute polls: beyond this the bus may have stopped or the feed dropped out
MAX_OFF_SHAPE_M = 100.0  # a ping farther than this from the route is a detour or bad GPS
MAX_BACKWARD_M = 60.0  # how far behind the previous ping a point may fall and still be considered
MAX_SPEED_MPS = 30.0  # 108 km/h: how far ahead of the previous ping a point may fall
FORWARD_SLACK_M = 200.0
LEG_TIE_M = 25.0  # among legs this close to the best fit, prefer the earliest one still ahead of the bus
SAME_LEG_M = 75.0  # tied points closer together than this along the route are on one leg, not two
AT_STOP_M = 2.0  # the feed reports a stopped bus at its stop, give or take coordinate rounding


@dataclass(frozen=True)
class Arrival:
    service_date: date
    trip_id: str
    route_id: str
    stop_id: str
    stop_sequence: int
    arrived_at: int
    method: Literal["interpolated"]


def _service_date(start_date: str | None, first_ts: int) -> date:
    if start_date:
        return datetime.strptime(start_date, "%Y%m%d").date()
    return datetime.fromtimestamp(first_ts, TZ).date()


def _fit(shape, p: VehiclePing, anchor: tuple[int, float] | None):
    """Where the ping sits on the shape, judged against an earlier track point (None: anywhere)."""
    if anchor is None:
        found = shape.candidates(p.lat, p.lon, 0.0, shape.length_m)
    else:
        anchor_ts, anchor_d = anchor
        hi = anchor_d + MAX_SPEED_MPS * (p.ts - anchor_ts) + FORWARD_SLACK_M
        found = shape.candidates(p.lat, p.lon, anchor_d - MAX_BACKWARD_M, hi)
    best = min(found, key=lambda c: c.off_m, default=None)
    if best:
        # Legs that fit about equally well (a loop's start and end, a road used both ways):
        # take the earliest, so the bus is never placed further along than it has gone. Then take
        # the closest point on that leg: its other segments nearby would place the bus too far back.
        tied = sorted((c for c in found if c.off_m <= best.off_m + LEG_TIE_M), key=lambda c: c.along_m)
        end = next(
            (i for i, (a, b) in enumerate(pairwise(tied), 1) if b.along_m - a.along_m > SAME_LEG_M), None
        )
        best = min(tied[:end], key=lambda c: c.off_m)
    if best is None or best.off_m > MAX_OFF_SHAPE_M:
        return None
    return best


def _track(pings: list[VehiclePing], geom: TripGeometry) -> list[tuple[int, float]]:
    """(timestamp, metres along the shape) for each usable ping, in time order, never decreasing."""
    shape, track = geom.shape, []
    for p in pings:
        best = _fit(shape, p, track[-1] if track else None)
        if best is not None and track and best.along_m < track[-1][1]:
            continue  # backwards jitter
        if best is None and len(track) >= 2:
            # Not reachable from the last point. If it fits the point before that, and is well behind
            # the last one, the last was a lone jump ahead: drop it and keep this ping.
            earlier = _fit(shape, p, track[-2])
            if earlier is not None and earlier.along_m < track[-1][1] - MAX_BACKWARD_M:
                track.pop()
                track.append((p.ts, earlier.along_m))
            continue
        if best is not None:
            track.append((p.ts, best.along_m))
    return track


def _by_vehicle(pings: list[VehiclePing]) -> list[list[VehiclePing]]:
    """One trip's pings split by vehicle. Pings without a vehicle_id belong to the trip's only known
    bus; if it has several, there is no telling which, so they are followed as one more vehicle."""
    vehicles: dict[str, list[VehiclePing]] = defaultdict(list)
    for p in pings:
        vehicles[p.vehicle_id or ""].append(p)
    if len(vehicles) == 2 and "" in vehicles:
        return [pings]
    return list(vehicles.values())


def _trip_arrivals(pings: list[VehiclePing], geom: TripGeometry) -> list[Arrival]:
    """pings: every ping of one trip, in time order."""
    service_date = _service_date(pings[0].start_date, pings[0].ts)
    route_id = next((p.route_id for p in pings if p.route_id), "")
    arrivals = []
    for vehicle_pings in _by_vehicle(pings):
        track = _track(vehicle_pings, geom)
        for seq, stop_id, stop_d in geom.stops:
            after = next((i for i, (_, d) in enumerate(track) if d >= stop_d - AT_STOP_M), None)
            if after is None or after == 0:
                continue  # stop is before the first ping or after the last
            (t0, d0), (t1, d1) = track[after - 1], track[after]
            if t1 - t0 > MAX_GAP_S:
                continue
            arrived = round(t0 + min((stop_d - d0) / (d1 - d0), 1.0) * (t1 - t0))
            arrivals.append(
                Arrival(service_date, pings[0].trip_id, route_id, stop_id, seq, arrived, "interpolated")
            )
    return arrivals


def infer_arrivals(pings: Iterable[VehiclePing], geometries: Mapping[str, TripGeometry]) -> list[Arrival]:
    """geometries maps trip_id to that trip's shape and stop distances. Trips without one (not in
    the static schedule, or no shape) get no arrivals. A trip run by several vehicles can have several
    arrivals at a stop, one per vehicle."""
    unique = {(p.vehicle_id, p.ts, p.trip_id): p for p in pings}
    trips: dict[tuple[str, str | None], list[VehiclePing]] = defaultdict(list)
    for p in unique.values():
        if p.trip_id in geometries:
            trips[(p.trip_id, p.start_date)].append(p)
    arrivals = []
    for (trip_id, _), trip_pings in trips.items():
        trip_pings.sort(key=lambda p: p.ts)
        arrivals.extend(_trip_arrivals(trip_pings, geometries[trip_id]))
    return arrivals
