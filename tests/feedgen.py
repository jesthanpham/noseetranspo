"""Builds synthetic GTFS-realtime feeds for tests."""

from google.transit import gtfs_realtime_pb2 as rt

STATUS = {"INCOMING_AT": 0, "STOPPED_AT": 1, "IN_TRANSIT_TO": 2}


def vehicle_feed(pings: list[dict], header_ts: int = 1_764_806_400) -> bytes:
    """Each ping: vehicle_id, trip_id, route_id, start_date, stop_id, seq, status, ts (ts may be None)."""
    feed = rt.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = header_ts
    for i, p in enumerate(pings):
        e = feed.entity.add()
        e.id = str(i)
        v = e.vehicle
        v.vehicle.id = p["vehicle_id"]
        if p.get("trip_id"):
            v.trip.trip_id = p["trip_id"]
            v.trip.route_id = p.get("route_id", "")
            if p.get("start_date"):
                v.trip.start_date = p["start_date"]
            if p.get("start_time"):
                v.trip.start_time = p["start_time"]
        if p.get("stop_id"):
            v.stop_id = p["stop_id"]
        if p.get("seq") is not None:
            v.current_stop_sequence = p["seq"]
        v.current_status = STATUS[p.get("status", "IN_TRANSIT_TO")]
        v.position.latitude = p.get("lat", 45.42)
        v.position.longitude = p.get("lon", -75.69)
        if p.get("ts") is not None:
            v.timestamp = p["ts"]
    return feed.SerializeToString()


def trip_update_feed(trips: list[dict], header_ts: int = 1_764_806_400) -> bytes:
    """Each trip: trip_id, route_id, start_date, relationship ('SCHEDULED' or 'CANCELED'), ts."""
    feed = rt.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = header_ts
    for i, t in enumerate(trips):
        e = feed.entity.add()
        e.id = str(i)
        tu = e.trip_update
        tu.trip.trip_id = t["trip_id"]
        tu.trip.route_id = t.get("route_id", "")
        if t.get("start_date"):
            tu.trip.start_date = t["start_date"]
        if t.get("start_time"):
            tu.trip.start_time = t["start_time"]
        tu.trip.schedule_relationship = rt.TripDescriptor.ScheduleRelationship.Value(
            t.get("relationship", "SCHEDULED")
        )
        if t.get("ts") is not None:
            tu.timestamp = t["ts"]
    return feed.SerializeToString()
