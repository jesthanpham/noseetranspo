"""Distances along a route shape, in metres.

Lat/lon are flattened onto a plane around the shape's first point (equirectangular projection).
Over one Ottawa route the error is a few metres, far below GPS noise, and it keeps projection to
simple arithmetic. The same flattening measures both the shape's length and where points fall on
it, so the numbers agree with each other.
"""

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from itertools import pairwise

EARTH_RADIUS_M = 6371008.8
M_PER_DEG = EARTH_RADIUS_M * math.pi / 180


@dataclass(frozen=True)
class Candidate:
    along_m: float
    off_m: float  # perpendicular distance from the shape


@dataclass(frozen=True)
class Shape:
    lat0: float
    lon0: float
    xy: list[tuple[float, float]]
    cum: list[float]  # cumulative distance at each point, metres

    @classmethod
    def from_latlon(cls, points: list[tuple[float, float]]) -> "Shape":
        lat0, lon0 = points[0]
        k = math.cos(math.radians(lat0))
        xy = [((lon - lon0) * M_PER_DEG * k, (lat - lat0) * M_PER_DEG) for lat, lon in points]
        cum = [0.0]
        for (x0, y0), (x1, y1) in pairwise(xy):
            cum.append(cum[-1] + math.hypot(x1 - x0, y1 - y0))
        return cls(lat0, lon0, xy, cum)

    @property
    def length_m(self) -> float:
        return self.cum[-1]

    def _plane(self, lat: float, lon: float) -> tuple[float, float]:
        k = math.cos(math.radians(self.lat0))
        return (lon - self.lon0) * M_PER_DEG * k, (lat - self.lat0) * M_PER_DEG

    def candidates(self, lat: float, lon: float, lo_m: float, hi_m: float) -> list[Candidate]:
        """The point's projection onto every segment that overlaps [lo_m, hi_m] of the shape, with
        the along-shape distance clipped into that range. A shape that loops back on itself gives
        several candidates; the caller decides which leg is the right one."""
        px, py = self._plane(lat, lon)
        first = max(bisect_right(self.cum, lo_m) - 1, 0)
        last = min(bisect_left(self.cum, hi_m), len(self.xy) - 1)
        found = []
        for i in range(first, last):
            (x0, y0), (x1, y1) = self.xy[i], self.xy[i + 1]
            dx, dy = x1 - x0, y1 - y0
            seg2 = dx * dx + dy * dy
            t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / seg2))
            along = self.cum[i] + t * math.sqrt(seg2)
            if lo_m <= along <= hi_m:
                found.append(Candidate(along, math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))))
        return found


@dataclass(frozen=True)
class TripGeometry:
    shape: Shape
    stops: list[tuple[int, str, float]] = field(default_factory=list)  # (sequence, stop_id, metres along)


def project_stops(shape: Shape, stops: list[tuple[str, float, float]]) -> list[float]:
    """Distance along the shape of each stop, given in trip order as (stop_id, lat, lon).

    Each stop takes the nearest point at or after the previous stop, so a route that passes the
    same street twice puts the stop on the leg it is actually served on."""
    out, prev = [], 0.0
    for _stop_id, lat, lon in stops:
        found = shape.candidates(lat, lon, prev - 1.0, shape.length_m)
        best = min(found, key=lambda c: c.off_m) if found else None
        prev = max(prev, best.along_m) if best else prev
        out.append(prev)
    return out
