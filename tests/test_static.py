import io
import zipfile

from tests.test_arrivals import at
from transit.static import load_trip_geometries


def zip_of(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def rows(points):
    return "".join(f"{lat},{lon}\n" for lat, lon in points)


def gtfs():
    shape = "".join(
        f"s1,{lat},{lon},{seq}\n"
        for seq, (lat, lon) in zip((20, 10, 30), (at(1000), at(0), at(2000)))  # file order is not shape order
    )
    other = "s2,45.0,-75.0,1\ns2,45.1,-75.0,2\n"
    stops = "".join(
        f"{sid},{lat},{lon}\n" for sid, (lat, lon) in (("a", at(0)), ("b", at(500)), ("c", at(1500)))
    )
    return zip_of(
        {
            "trips.txt": "route_id,service_id,trip_id,shape_id\n95,wk,t1,s1\n95,wk,t2,s1\n95,wk,t9,s2\n95,wk,t3,\n",
            "shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence,shape_dist_traveled\n"
            + shape
            + other,
            "stops.txt": "stop_id,stop_lat,stop_lon\n" + stops,
            # shape_dist_traveled is deliberately wrong: we must not use it
            "stop_times.txt": "trip_id,stop_id,stop_sequence,shape_dist_traveled\n"
            "t1,c,3,0\nt1,a,1,0\nt1,b,2,0\nt2,a,1,0\nt2,c,2,0\nt9,a,1,0\nt3,a,1,0\n",
        }
    )


def test_loads_only_the_requested_trips_with_stops_projected_onto_the_shape():
    got = load_trip_geometries(gtfs(), {"t1", "t2", "t3", "missing"})
    assert set(got) == {"t1", "t2"}  # t3 has no shape, "missing" is not in the schedule
    assert round(got["t1"].shape.length_m) == 2000
    assert [(s, i, round(d)) for s, i, d in got["t1"].stops] == [(1, "a", 0), (2, "b", 500), (3, "c", 1500)]
    assert [(s, i, round(d)) for s, i, d in got["t2"].stops] == [(1, "a", 0), (2, "c", 1500)]


def test_trips_sharing_a_pattern_share_the_projection():
    got = load_trip_geometries(gtfs(), {"t1", "t2"})
    assert got["t1"].shape is got["t2"].shape
