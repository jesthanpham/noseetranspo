"""Read what arrival inference needs from a static GTFS zip: each trip's route shape and where
its stops fall along it.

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
from datetime import date

from transit.geometry import Shape, TripGeometry, project_stops


def _rows(z: zipfile.ZipFile, name: str) -> Iterator[dict[str, str]]:
    with z.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))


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
