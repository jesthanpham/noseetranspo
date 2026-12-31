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

## Found on 2026-12-22: telling a missing bus from a data gap
- On Dec 21 OC Transpo's API answered nearly every request with an empty HTTP 400 from 12:36 to 13:26.
  The raw ghost count was 89, against 51 to 67 on the four days before.
- To see how much of a trip has to be watched before "never seen" means something, 50-minute holes were
  cut into Dec 18 to 20 at six times of day (07:36, 09:36, 12:36, 15:36, 17:36, 20:36). For trips that
  really ran and overlapped a hole, this is how many would have looked like ghosts:

  | Scheduled minutes still watched | Trips | False ghosts |
  | --- | --- | --- |
  | 0 | 1,295 | 712 (55%) |
  | 1-4 | 626 | 86 (14%) |
  | 5-9 | 805 | 23 (2.9%) |
  | 10-14 | 829 | 9 (1.1%) |
  | 15-19 | 767 | 3 (0.4%) |
  | 20 or more | 3,782 | 5 (0.1%) |

- So `ghost_trips_daily` needs 20 watched minutes, for trips a gap touches. On Dec 21 that splits the 89
  into 36 ghosts and 53 unknown.
- The ghost count on a gap day is slightly low: a few of the unknown trips really were no-shows.

## Found on 2026-12-22: waiting buses were timed when they left
- The feed reports a stopped bus at its stop's exact position. Even so, a bus waiting at a stop often
  got its arrival when it pulled out, and no trip ever got an arrival at its last stop (0 of 30,306 on
  Dec 17 to 21).
- The rule for roads a route uses twice (take the earliest leg within 25 m) was also choosing between
  neighbouring segments of one leg. Route lines have a point every few metres, so positions landed a
  little too far back and a parked bus never quite reached its stop. The rule now only picks the leg,
  then takes the closest point on it. A bus within 2 m of a stop counts as at it, to allow for rounding.
- Old and new code on the same raw positions, for stops where the feed put a bus exactly at the stop:

  | | Dec 19 (Sat) | Dec 21 (Mon) |
  | --- | --- | --- |
  | Arrivals over 30 s after the bus was first seen there, before | 687 of 2,260 | 1,081 of 3,162 |
  | The same, after the fix | 101 of 3,630 | 144 of 5,119 |
  | On time, all scored stops, before | 61.3% | 64.4% |
  | On time, all scored stops, after | 60.9% | 63.2% |

- Last stops now get a time on about 41% of trips. They are left out of the scores. On the rest, the feed
  loses the bus first, and those trips run later: a median of 1.8 min late at the timepoint before,
  against 0.6 min for trips with a timed last stop (Dec 21).

## Found on 2026-12-24: buses that ran under the wrong trip
- Some trips with no positions were driven anyway. The feed had the bus still signed on to its previous
  trip, or under a made-up negative trip id that isn't in the schedule.
- To find them, `int_trips_mislabelled` takes the buses that worked the unseen trip's block that day and
  the positions their own label can't explain, and asks whether one passed within 350 m of 80% of the
  trip's stops, in the right direction, around the scheduled time.
- Dec 17 to 23: 73 trips found. Shifting the scheduled times on purpose by 90 minutes later, 90 minutes
  earlier and 3 hours later found 8, 7 and 1, so few of the 73 are luck.
- `ever_canceled` was also misleading. 493 of the 613 trips cancelled on Dec 17 to 22 had positions: the
  notice was withdrawn, usually because a bus was found. A cancelled trip now counts as run if a bus was
  timed at half of its stops or more. Having positions isn't enough: 35 of the 490 cancelled trips with
  20 or more positions (Dec 17 to 23) were timed at under half of their stops.

  | Day | Ghosts before | Ghosts now | Cancelled before | Cancelled now |
  | --- | --- | --- | --- | --- |
  | Dec 17 | 67 | 54 | 119 | 27 |
  | Dec 18 | 54 | 39 | 153 | 44 |
  | Dec 19 | 51 | 47 | 98 | 23 |
  | Dec 20 | 53 | 49 | 61 | 25 |
  | Dec 21 | 36 | 25 | 120 | 43 |
  | Dec 22 | 25 | 22 | 62 | 10 |

- Still open: a no-show and a bus whose tracker was off all shift look the same. More than half of the
  unseen trips are on blocks where no bus was seen all day.
- The trip updates feed names the bus assigned to a trip (`vehicle.id`). We don't store it. It could
  settle some of the rest.

## Found on 2026-12-27: buses on the old trip ids after a schedule change
- OC Transpo published a new schedule on Dec 24 and renumbered the trips. 17 buses kept sending the old
  ids for some or all of that day. We only knew the new ids, so 148 trips looked like ghosts.
- 99 of the 148 were seen under an old id that isn't in the new schedule.
- Another 36 were harder to spot, because old numbers get reused. The Dec 20 and Dec 24 files share 35,569
  trip ids, and only 5,761 of those are the same trip. A bus on an old id could be credited to whatever trip
  has that number now. That hid one real ghost too (trip 22853110).
- The feed also sends each trip's route and start time, so the id, route and start time together say which
  trip a bus means. When they fit the previous schedule and not today's, the daily job now swaps the id for
  today's trip with the same route, block, stops and times (`reissued_trips` in `static.py`). If no trip
  matches, the id stays as it is, unless it now belongs to another trip. Then it is stored as
  `<id> (previous schedule)`, so it can't count for that trip. It happens before anything else is worked out, so lateness and cancellations are fixed too.
- Checked by running Dec 20 to 26 from the raw files with the old and new code. The old code gave the
  published numbers on all 7 days. Only Dec 24 changed. Dec 17 to 19 have no older schedule stored, so
  nothing can change there, and a mix-up on those days couldn't be found.

  | Day | Ghosts before | Ghosts now | Cancelled before | Cancelled now | Timepoint arrivals before | Now |
  | --- | --- | --- | --- | --- | --- | --- |
  | Dec 20 | 49 | 49 | 25 | 25 | 16,069 | 16,069 |
  | Dec 21 | 25 | 25 | 42 | 42 | 26,690 | 26,690 |
  | Dec 22 | 22 | 22 | 10 | 10 | 28,201 | 28,201 |
  | Dec 23 | 16 | 16 | 9 | 9 | 28,313 | 28,313 |
  | Dec 24 | 148 | 13 | 8 | 8 | 27,675 | 28,215 |
  | Dec 25 | 21 | 21 | 10 | 10 | 16,352 | 16,352 |
  | Dec 26 | 15 | 15 | 5 | 5 | 19,075 | 19,075 |

- Dec 24 went from 64.8% on time and 1.72 min late to 64.8% and 1.72: the added arrivals look like the rest.
  One impossible time (over 6 hours early) is gone.
- One more was found once the ids were right: bus 2531 drove trip 3189110 under an old id whose trip had one stop
  more, and `int_trips_mislabelled` now catches it. So 136 came off, the hidden one went on, and 13 are left.
- The 13 are in 7 blocks. Two (route 8, block 111-02) probably ran, on a bus stuck on an earlier label.
  Five are on blocks where no bus was seen all day. The rest can't be settled from positions alone.
- Limits: only the schedule just before the day's one is checked. If an old id was reused for a trip on the
  same route at the same start time, it is taken as today's trip. The reverse is not handled: a few buses
  finishing Dec 23 after midnight already sent ids from the new file. No count changed because of it.

## Found on 2026-12-31: empty feeds, and how long cancellation notices stay up

Checked on every saved file from Dec 17 to 30, 2026.

- On Dec 18 at 00:53 and 00:54 both feeds answered on time with nothing in them, while 48 to 50 trips were
  due. They came back a minute later. Those two polls counted as good, so an empty feed for longer would have
  turned every trip it hid into a ghost.
- All the other 20,109 vehicle polls with 5 or more trips due had at least as many buses as trips due, in rush
  hour and at 4 a.m. (counting the buses in each file, not the times of their positions). So `int_polls` calls
  a poll no good when it has under a quarter of the buses due. That flags the 2 empty polls on Dec 18 and
  nothing on the other 13 days. Dec 18 goes from 5 missed minutes to 7 and is still a full day.
- Nothing between a quarter and all of the buses has been seen, so there is no evidence for a stricter rule.
  A snowstorm could really take half of them off the road, and calling that a gap would hide the ghosts.
- Trip updates fail more often than vehicle positions: 48 minutes in a row on Dec 20, and 79 that day in all,
  on a day with no vehicle gap.
- Notices for the 98 cancelled trips no bus ran, on the 11 days without a long outage: half went up at
  least 30 minutes before the trip, and two in three stayed until 10 minutes or more after it should have ended,
  usually 13. About 1 in 5 were only up for 10 minutes or less.
- To see when an outage could hide a whole notice, outages were cut into those days at every 5 minutes. "Watched"
  is the part of the time from 30 minutes before the trip to 13 after it that was left. Trips the outage
  didn't touch are left out:

  | Outage | Notice hidden, under 30 minutes watched | Notice hidden, 30 or more |
  | --- | --- | --- |
  | 10 min | none get that low | 15 of 1,769 (0.8%) |
  | 20 min | 7 of 12 | 33 of 1,953 (1.7%) |
  | 48 min | 66 of 297 (22%) | 102 of 2,256 (4.5%) |
  | 120 min | 734 of 1,831 (40%) | 181 of 2,094 (8.6%) |

- So an unseen trip without a notice is "can't tell" under 30 watched minutes. That changes 2 trips, both
  route 162 on Dec 20 (07:20 and 08:00): 49 ghosts become 47. A few very short notices can still be missed.
- No bus ran those trips either way, and only the reason is unknown. They leave the total, as other unknown
  trips do, so a long trip updates outage makes the published total slightly low. At most 1.8% of a day's
  trips had no bus, so trip update gaps alone can't reach the 10% that holds a day's counts back.
