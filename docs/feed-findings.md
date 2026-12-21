# What the real OC Transpo feeds contain (checked 2026-12-17)

Checked with a real key, around 1 a.m. Eastern (76 vehicles in service).

## Works as assumed
- Key header `Ocp-Apim-Subscription-Key`. Both feeds return protobuf by default, in under a second.
- Vehicle positions: 6 KB, trip updates: 30 KB. Both under 70 seconds old. No rate-limit headers.
- Every vehicle has trip_id, route_id, start_date, start_time, GPS position and timestamp.
- Trip updates have stop_sequence and stop_id on every stop, arrival times on most, and CANCELED trips.
- The static GTFS zip (37 MB) needs no key. It has shapes.txt, and stop_times has shape_dist_traveled.
- No frequencies.txt: the O-Train runs on fixed times.

## Broke the first design
- Vehicle positions have no stop_id, no current_stop_sequence and no current_status. The first version of `arrivals.py` inferred arrivals only from those, so it would have found none and every trip would have looked like a ghost bus. The collector was unaffected: it stores raw feeds, so arrivals can be recomputed later.
- O-Train route_ids are `1-373`, `2-354`, `4-354` (plus `-1-1` variants), not `1`, `2`, `4`, so
  `otrain_route_ids` matches nothing. Bus routes also have two ids each (for example `10` and `10-376-1`).
  Matching on `route_short_name`, or on `route_type = 0` for rail, avoids this.

## Options for measuring arrivals
- GPS along the route shape (recommended): project each ping onto the trip's shape, then
  interpolate when the vehicle passed each stop's `shape_dist_traveled`. Measured, not predicted.
- Last trip-update prediction before a stop drops out of the feed: simpler, but it is OC Transpo's
  own estimate, not a measurement.

## Resolved on 2026-12-17
- Arrivals are interpolated from GPS along the trip's shape (`method = interpolated`). A stop gets an
  arrival only when pings bracket it and are at most 180 s apart (`MAX_GAP_S`).
- Units of `shape_dist_traveled`: `stop_times.txt` is in metres, but it is not on the same scale as
  distances measured along `shapes.txt` (which has no `shape_dist_traveled`). On bus trip 694100 the last
  stop reads 24,998 m against 25,658 m measured along the shape, and the gap grows steadily (2-3%). On
  O-Train trip 108903003 every stop reads 0. So we ignore it and project each stop's lat/lon onto the shape.
- Ghost bus: a scheduled trip with no pings at all (daily job saves `trips_seen`) and no cancellation.
- O-Train routes are found with `route_type = 0` (6 route_ids), and routes are grouped by `route_short_name`.
- Recheck the 80% schedule-match threshold on the first real days of data. It was chosen before any
  real arrivals existed. Interpolated arrivals at timepoints may match the schedule at a different rate
  than the old stop-based ones, so look at `schedule_match_rate` for the first days and adjust if needed.
- Not yet checked on real vehicle pings: how far the GPS sits from the shape, and how often a trip has
  gaps over 180 s.

## Found on 2026-12-20: the vehicle feed has no trains
- Across the first three days (Dec 17 to 19), 2,325 O-Train trips were scheduled and none had a single
  vehicle position, while over 98% of bus trips did. The vehicle feed carries buses only.
- Ghost counts included those trains: 629 of the 680 ghosts on Dec 19 were O-Train trips, which put the
  published share at 12.7%. Buses alone were 51 of 4,715 (1.1%).
- `ghost_trips_daily` now counts bus trips only (`route_type` other than 0). The O-Train marts are left
  in place and stay empty until the feed carries trains.
