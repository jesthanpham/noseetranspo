"""Read what the daily job needs from a static GTFS zip: each trip's route shape and where its stops
fall along it, and which trip an id from the previous schedule meant.

Stop distances are computed here by projecting each stop's lat/lon onto the shape. We do not use
stop_times.txt's shape_dist_traveled: in OC Transpo's feed it is in metres but measured differently
from our own shape distances (it drifts 2-3% by the end of a route, and is 0 for every O-Train stop),
and our ping distances must be on the same scale as the stop distances.
Only the requested trips are kept in memory; the big files are streamed.
"""

import csv
import io
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date

from transit.geometry import Shape, TripGeometry, project_stops
from transit.parse import valid_date


def _rows(z: zipfile.ZipFile, name: str) -> Iterator[dict[str, str]]:
    with z.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))


def check_calendar(zip_bytes: bytes) -> None:
    """Raise ValueError if a date in the calendar files isn't YYYYMMDD. One bad date would stop every dbt
    build. The loader (bq.py) and the daily job both call this, so a version that is kept out of BigQuery is
    never used to work out arrivals."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        files = z.namelist()
        for name, columns in (
            ("calendar.txt", ("start_date", "end_date")),
            ("calendar_dates.txt", ("date",)),
        ):
            if name not in files:
                continue
            try:
                for n, row in enumerate(_rows(z, name), start=2):
                    for column in columns:
                        if not valid_date(row.get(column) or ""):
                            raise ValueError(f"{name} line {n}: {column} is {row.get(column)!r}")
            except csv.Error as e:
                raise ValueError(f"{name}: {e}") from e


def covers(zip_bytes: bytes, service_date: date) -> bool:
    """Whether the schedule's calendar includes the day: inside a calendar.txt range, or added by
    calendar_dates.txt. The same rule as dbt's int_static_version."""
    day = f"{service_date:%Y%m%d}"
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        files = z.namelist()  # GTFS needs only one of the two
        return (
            "calendar.txt" in files
            and any(r["start_date"] <= day <= r["end_date"] for r in _rows(z, "calendar.txt"))
        ) or (
            "calendar_dates.txt" in files
            and any(r["date"] == day and r["exception_type"] == "1" for r in _rows(z, "calendar_dates.txt"))
        )


@dataclass(frozen=True)
class ScheduledTrip:
    """What makes a trip the same trip under another id."""

    route: str  # the number riders see: one route can have several route_ids
    block: str  # the chain of trips one bus is planned to do
    stops: tuple[tuple[str, str, str], ...]  # (stop_id, arrival, departure) in order

    @property
    def start_time(self) -> str:
        return self.stops[0][2] or self.stops[0][1]


# How the live feed names a trip: (trip_id, route_id, start_time).
Label = tuple[str, str, str | None]


def _active_services(z: zipfile.ZipFile, service_date: date) -> set[str]:
    """The services that run on the day. The same rule as dbt's int_scheduled_trips."""
    files, day, weekday = z.namelist(), f"{service_date:%Y%m%d}", f"{service_date:%A}".lower()
    active = set()
    if "calendar.txt" in files:
        active = {
            r["service_id"]
            for r in _rows(z, "calendar.txt")
            if r["start_date"] <= day <= r["end_date"] and r[weekday] == "1"
        }
    if "calendar_dates.txt" in files:
        changes = [r for r in _rows(z, "calendar_dates.txt") if r["date"] == day]
        active |= {r["service_id"] for r in changes if r["exception_type"] == "1"}
        active -= {r["service_id"] for r in changes if r["exception_type"] == "2"}
    return active


def _hms(gtfs_time: str | None) -> str:
    return gtfs_time.strip().zfill(8) if gtfs_time else ""  # "8:05:00" is allowed


def scheduled_trips(
    zip_bytes: bytes, service_date: date, trip_ids: Iterable[str] | None = None
) -> dict[str, ScheduledTrip]:
    """The trips that run on the day, by trip_id. trip_ids: only look for these."""
    wanted = None if trip_ids is None else set(trip_ids)
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        active = _active_services(z, service_date)
        trips = {
            r["trip_id"]: r
            for r in _rows(z, "trips.txt")
            if r["service_id"] in active and (wanted is None or r["trip_id"] in wanted)
        }
        if not trips:
            return {}
        names = {}
        if "routes.txt" in z.namelist():
            names = {r["route_id"]: r.get("route_short_name") for r in _rows(z, "routes.txt")}
        stops: dict[str, list[tuple[int, str, str, str]]] = defaultdict(list)
        for r in _rows(z, "stop_times.txt"):
            if r["trip_id"] in trips:
                stops[r["trip_id"]].append(
                    (
                        int(r["stop_sequence"]),
                        r["stop_id"],
                        _hms(r.get("arrival_time")),
                        _hms(r.get("departure_time")),
                    )
                )
    return {
        trip_id: ScheduledTrip(
            names.get(trips[trip_id]["route_id"]) or trips[trip_id]["route_id"],
            trips[trip_id].get("block_id") or "",
            tuple(s[1:] for s in sorted(rows)),
        )
        for trip_id, rows in stops.items()
    }


def reissued_trips(
    labels: Iterable[Label], previous: dict[str, ScheduledTrip], today: dict[str, ScheduledTrip]
) -> dict[Label, str]:
    """Today's trip_id for each label that uses an id from the previous schedule.

    OC Transpo renumbers trips when it publishes a schedule, and a bus that was already signed on keeps
    sending the old ids. Old ids also get reused for other trips, so the id alone can't tell what the
    bus was driving: the feed's route and start time must fit the old trip, and not today's trip of
    that id. Then today's trip is the one with the same route, block, stops and times. A trip that was
    dropped from the new schedule gets a name of its own if its id was reused, so that it isn't taken
    for the trip that has the id now. An id still on the same route and block is the same trip, moved."""

    def fits(trip: ScheduledTrip | None, route: str, start: str) -> bool:
        return trip is not None and (trip.route, trip.start_time) == (route, start)

    same = defaultdict(list)
    for trip_id, trip in today.items():
        same[trip].append(trip_id)
    renamed = {}
    for label in labels:
        trip_id, route, start = label[0], label[1], _hms(label[2])
        if not fits(previous.get(trip_id), route, start) or fits(today.get(trip_id), route, start):
            continue
        matches = same.get(previous[trip_id], [])
        if len(matches) == 1:
            renamed[label] = matches[0]
        elif trip_id in today and (today[trip_id].route, today[trip_id].block) != (
            route,
            previous[trip_id].block,
        ):
            renamed[label] = f"{trip_id} (previous schedule)"
    return renamed


def load_trip_geometries(zip_bytes: bytes, trip_ids: Iterable[str]) -> dict[str, TripGeometry]:
    """Geometry for each requested trip that has a shape and stop times. Others are left out."""
    wanted = set(trip_ids)
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        shape_of = {
            r["trip_id"]: r["shape_id"]
            for r in _rows(z, "trips.txt")
            if r["trip_id"] in wanted and r.get("shape_id")
        }
        stop_times: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for r in _rows(z, "stop_times.txt"):
            if r["trip_id"] in shape_of:
                stop_times[r["trip_id"]].append((int(r["stop_sequence"]), r["stop_id"]))
        shape_ids = set(shape_of.values())
        raw_shapes: dict[str, list[tuple[int, float, float]]] = defaultdict(list)
        for r in _rows(z, "shapes.txt"):
            if r["shape_id"] in shape_ids:
                raw_shapes[r["shape_id"]].append(
                    (int(r["shape_pt_sequence"]), float(r["shape_pt_lat"]), float(r["shape_pt_lon"]))
                )
        needed_stops = {sid for st in stop_times.values() for _, sid in st}
        stop_xy = {
            r["stop_id"]: (float(r["stop_lat"]), float(r["stop_lon"]))
            for r in _rows(z, "stops.txt")
            if r["stop_id"] in needed_stops
        }

    shapes = {
        sid: Shape.from_latlon([(lat, lon) for _, lat, lon in sorted(pts)])
        for sid, pts in raw_shapes.items()
        if len(pts) >= 2
    }
    projected: dict[tuple[str, tuple[str, ...]], list[float]] = {}  # trips with the same pattern share work
    out = {}
    for trip_id, shape_id in shape_of.items():
        stops = sorted(s for s in stop_times.get(trip_id, []) if s[1] in stop_xy)
        if shape_id not in shapes or not stops:
            continue
        pattern = (shape_id, tuple(sid for _, sid in stops))
        if pattern not in projected:
            projected[pattern] = project_stops(shapes[shape_id], [(sid, *stop_xy[sid]) for _, sid in stops])
        out[trip_id] = TripGeometry(
            shapes[shape_id], [(seq, sid, d) for (seq, sid), d in zip(stops, projected[pattern])]
        )
    return out
