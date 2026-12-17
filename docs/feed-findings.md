# What the real OC Transpo feeds contain (checked 2026-12-17)

Checked with a real key, around 1 a.m. Eastern (76 vehicles in service).

## Works as assumed
- Key header `Ocp-Apim-Subscription-Key`. Both feeds return protobuf by default, in under a second.
- Vehicle positions: 6 KB, trip updates: 30 KB. Both under 70 seconds old. No rate-limit headers.
- Every vehicle has trip_id, route_id, start_date, start_time, GPS position and timestamp.
- Trip updates have stop_sequence and stop_id on every stop, arrival times on most, and CANCELED trips.
- The static GTFS zip (37 MB) needs no key. It has shapes.txt, and stop_times has shape_dist_traveled.
- No frequencies.txt: the O-Train runs on fixed times.

## Breaks the current design
- **Vehicle positions have no stop_id, no current_stop_sequence and no current_status.** `arrivals.py`
  infers arrivals only from those, so it would find none and every trip would look like a ghost bus.
  The collector is unaffected: it stores raw feeds, so arrivals can be recomputed later.
- **O-Train route_ids are `1-373`, `2-354`, `4-354`** (plus `-1-1` variants), not `1`, `2`, `4`, so
  `otrain_route_ids` matches nothing. Bus routes also have two ids each (for example `10` and `10-376-1`).
  Matching on `route_short_name`, or on `route_type = 0` for rail, avoids this.

## Fix options for arrivals
- **GPS along the route shape (recommended):** project each ping onto the trip's shape, then
  interpolate when the vehicle passed each stop's `shape_dist_traveled`. Measured, not predicted.
- **Last trip-update prediction before a stop drops out of the feed:** simpler, but it is OC Transpo's
  own estimate, not a measurement.
