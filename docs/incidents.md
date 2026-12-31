# Incident log

Outages are in the first table and mistakes in the published numbers are in the second. Times are Ottawa time. "Unknown" means it was not recorded.

## Outages

| Started (Ottawa) | Ended | Minutes lost | What broke | Fix |
|---|---|---|---|---|
| 2026-12-21 12:36 | 2026-12-21 13:26 | 50 | OC Transpo's API answered nearly every request with an empty HTTP 400. | The outage ended. Nothing recorded as done to end it. [#15](https://github.com/jesthanpham/noseetranspo/pull/15) changed how missed buses are counted around gaps like this. |

This does not explain all of the missed minutes. For Dec 17 to 22 the site reported 1.7% missed, which is 145 of 8,640 minutes. The outage above covers about 50. When and why the rest were missed is unknown. Dec 17 and Dec 21 are the two days marked incomplete.

## Data problems

| Found | Fixed | What was wrong | Effect on published numbers | Fix |
|---|---|---|---|---|
| 2026-12-20 | 2026-12-21 00:39 | O-Train trips were counted as missed because the vehicle feed has no trains. | The site said 680 of 5,344 trips never showed up on Dec 19 (12.7%). For buses alone it was 51 of 4,715 (1.1%). | Count buses only. [#6](https://github.com/jesthanpham/noseetranspo/pull/6) |
| 2026-12-22 | 2026-12-22 03:00 | On days with collector gaps the missed-bus share was held back, but the raw count was not. | The home page could show a count, and work out a share, for a gap day. | Hold back the counts too. [#14](https://github.com/jesthanpham/noseetranspo/pull/14) |
| 2026-12-22 | 2026-12-22 19:22 | One 50-minute API outage on Dec 21 blanked the whole missed-bus section. The raw count also included trips the gap hid. | No missed-bus number for Dec 21. Its 89 raw ghosts became 36 ghosts and 53 unknown. | Judge gaps trip by trip, and publish a day if gaps hid at most 10% of trips. [#15](https://github.com/jesthanpham/noseetranspo/pull/15) |
| 2026-12-22 | 2026-12-22 23:22 | Buses waiting at a stop were often timed when they left, and no trip got a time at its last stop. | On time went from 61.3% to 60.9% for Dec 19 and from 64.4% to 63.2% for Dec 21. Dec 17 to 21 were rerun. | Take the closest point on the route line. Time last stops but leave them out of the scores. [#16](https://github.com/jesthanpham/noseetranspo/pull/16) |
| 2026-12-23 | 2026-12-23 00:08 | A run just after midnight counted Dec 22 as an outage before it had been loaded. | The site said the script missed 18.3% of its minutes. All of Dec 22 had been collected. | Do not list yesterday until 6 a.m. [#17](https://github.com/jesthanpham/noseetranspo/pull/17) |
| 2026-12-24 | 2026-12-24 | Cancelled trips that a bus ran after all were still counted as cancelled, and trips a bus drove under another trip's label were counted as never seen. | For Dec 22 the site said 62 cancelled and 25 never seen. It was 10 and 22. All days before were too high too ([table](feed-findings.md)). | Count a cancelled trip only if no bus covered half its stops, and look for buses on the wrong label. [#20](https://github.com/jesthanpham/noseetranspo/pull/20) |
| 2026-12-24 | 2026-12-24 | A cancelled trip that ran during a collector gap was still counted as cancelled. Found by running simulated days with known answers through the pipeline. | None found. Cancelled went from 43 to 42 on Dec 21, a partial day the totals leave out. No other day changed. | Judge a cancelled trip on the part we watched, and count it as unknown if that is under 20 minutes. |
| 2026-12-27 | 2026-12-27 18:41 | OC Transpo renumbered its trips in a new schedule on Dec 24, and 17 buses kept sending the old ids. Their trips were counted as never seen. | For Dec 24 the site counted 148 trips with no trace. It was 13. The Dec 19 to 26 total said 408 of 38,815 trips didn't run (about 1 in 95). It was 273 (about 1 in 140). No other day from Dec 20 to 26 changed ([table](feed-findings.md)). | Use the feed's route and start time to swap old ids for today's when a day is loaded. [#29](https://github.com/jesthanpham/noseetranspo/pull/29) |
| 2026-12-31 | with this change | Three outages could turn trips into false ghosts: a vehicle feed with no buses in it, a gap in the feed that carries cancellation notices, and an outage after midnight, which was only noticed a day later. | Dec 20 goes from 49 ghosts to 47, and 2 trips we can't tell. Dec 18 goes from 5 missed minutes to 7. No other day from Dec 17 to 30 changes ([table](feed-findings.md)). | Count the buses in each poll, track gaps in trip updates, and load polls up to 6 a.m. the next day. |
