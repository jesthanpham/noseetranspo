"""Turn raw GTFS-realtime protobuf bytes into plain records."""

from dataclasses import dataclass
from datetime import datetime
from functools import cache

from google.transit import gtfs_realtime_pb2 as rt


@dataclass(frozen=True)
class VehiclePing:
    vehicle_id: str
    trip_id: str
    route_id: str
    start_date: str | None
    stop_id: str | None
    stop_sequence: int | None
    status: str
    lat: float
    lon: float
    ts: int
    start_time: str | None = None  # the trip's scheduled start, "HH:MM:SS"


@dataclass(frozen=True)
class TripStatus:
    trip_id: str
    route_id: str
    start_date: str | None
    schedule_relationship: str
    ts: int
    start_time: str | None = None


def _feed(blob: bytes) -> rt.FeedMessage:
    feed = rt.FeedMessage()
    feed.ParseFromString(blob)
    return feed


@cache  # a day has over a million records and only a few distinct dates
def _start_date(raw: str) -> str | None:
    """The trip's YYYYMMDD start date. A malformed one is treated as missing."""
    try:
        # strptime alone also accepts unpadded dates such as 2026123.
        return raw if f"{datetime.strptime(raw, '%Y%m%d'):%Y%m%d}" == raw else None
    except ValueError:
        return None


def header_timestamp(blob: bytes) -> int | None:
    """When the feed itself says it was generated. A stale feed keeps returning an old time."""
    return _feed(blob).header.timestamp or None


def parse_vehicle_positions(blob: bytes) -> list[VehiclePing]:
    feed = _feed(blob)
    header_ts = feed.header.timestamp
    pings = []
    for e in feed.entity:
        if not e.HasField("vehicle"):
            continue
        v = e.vehicle
        if not v.HasField("trip") or not v.trip.trip_id:
            continue
        ts = v.timestamp or header_ts
        if not ts:
            continue
        pings.append(
            VehiclePing(
                vehicle_id=v.vehicle.id,
                trip_id=v.trip.trip_id,
                route_id=v.trip.route_id,
                start_date=_start_date(v.trip.start_date),
                stop_id=v.stop_id or None,
                stop_sequence=v.current_stop_sequence if v.HasField("current_stop_sequence") else None,
                status=rt.VehiclePosition.VehicleStopStatus.Name(v.current_status),
                lat=v.position.latitude,
                lon=v.position.longitude,
                ts=ts,
                start_time=v.trip.start_time or None,
            )
        )
    return pings


def parse_trip_updates(blob: bytes) -> list[TripStatus]:
    feed = _feed(blob)
    header_ts = feed.header.timestamp
    return [
        TripStatus(
            trip_id=e.trip_update.trip.trip_id,
            route_id=e.trip_update.trip.route_id,
            start_date=_start_date(e.trip_update.trip.start_date),
            schedule_relationship=rt.TripDescriptor.ScheduleRelationship.Name(
                e.trip_update.trip.schedule_relationship
            ),
            ts=e.trip_update.timestamp or header_ts,
            start_time=e.trip_update.trip.start_time or None,
        )
        for e in feed.entity
        if e.HasField("trip_update") and e.trip_update.trip.trip_id
    ]
