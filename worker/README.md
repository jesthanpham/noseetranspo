# Votes, comments and user count API

A plain Cloudflare Worker (`src/index.js`) plus a D1 (SQLite) database. It answers `/api/*` and the `/r/*` share links; everything else is served straight from `site/`. Config is the repo's root `wrangler.jsonc`.

Run it locally (from the repo root):

    cp .dev.vars.example .dev.vars                         # once; local secrets, git-ignored
    npx --yes wrangler@4 d1 migrations apply DB --local    # creates or updates the local tables
    npx --yes wrangler@4 dev --local --port 8788
    (cd worker && node --test)                             # unit tests: guards, filters, and the API on an in-memory database

Then open http://localhost:8788/. The page needs `site/data/*.json`, which the daily export writes (`uv run python -m transit.export --out site`).

Endpoints (JSON, same origin only, bodies up to 2 KB):

- `GET /api/votes[?voter=ID]` totals per route, plus `mine` when a voter is given
- `PUT /api/votes/:route` with `{voter, vote}`; vote is 1, -1 or 0 (remove)
- `GET /api/comments?route=&limit=&before=` newest first, `{comments, more, now}`; each comment has `likes` and `liked` (by this connection)
- `GET /api/comments?voter=ID` only that browser's own comments
- `GET /api/comments?sort=top[&route=&limit=]` the most liked comments, up to 10. Without a route, only ones with a like; with a route, unliked ones follow, newest first
- `POST /api/comments` with `{route, body, voter}`
- `PUT /api/comments/:id/like` with `{like: true|false, voter}`; one like per comment per browser, 60 changes an hour; answers `{id, likes, liked}`
- `POST /api/comments/:id/report` no body; answers `{id, reported, hidden}`
- `DELETE /api/comments/:id` with `Authorization: Bearer <ADMIN_TOKEN>` hides a comment
- `DELETE /api/comments/:id` with `{voter}` and no token removes that browser's own comment for good
- `GET /api/comments?...&me=ID` marks which comments that browser has liked
- `POST /api/visit` with `{voter}` counts that browser for today (Ottawa date); answers 204 with no body
- `GET /api/stats` with `Authorization: Bearer <ADMIN_TOKEN>`; answers `{today, last7, last30, all_time, days, users}`, where `days` is `[{day, visitors}]` for the last 30 days that had visits, newest first, and `users` is `{total, visited, voted, commented, only_visited, voted_or_commented, connections}`

Errors look like `{"error": {"code", "message"}}`, with a message the page can show.

Guards (`src/guards.js`, `src/links.js`, `src/profanity-check.js`, `src/confusables.js`, word list in `src/profanity.js`):

- Writes (POST, PUT, DELETE) need `Sec-Fetch-Site: same-origin`, or an `Origin` equal to the site's own. Browsers send this by themselves; curl has to add an `Origin` header naming the site.
- Route must be in `data/routes.json`. Voter ID must be 16 to 64 letters, digits, `_` or `-`.
- Comments are cleaned (NFKC, no control or zero-width characters, spaces collapsed), then 2 to 200 characters.
- No links or contact details. The check runs on a folded copy: look-alike letters and dots, `%2E`, `(dot)`, spaced dots, any `@`, punycode, any two-letter ending written tight (`evil.me`), mail providers, social-handle phrasing ("my insta is", "dm me"), and phone numbers in digits or spelled out in English or French. Cost: a missing space after a full stop ("late.It was") is refused.
- No profanity or slurs (English and French, whole words; the words in `CONTAINS` are caught anywhere). Look-alike letters (Cyrillic, Greek, Armenian, enclosed and flag letters), character swaps, `v` for `u`, spaced-out letters and one split-off letter are folded first.
- A "person" is a browser (its random vote ID). Votes, comments and likes are not limited by internet connection, because a residence or campus can put hundreds of riders behind one address. Reports still count by connection.
- Comments: 20 per day per browser with no shorter cooldown, at most 5 up on one route at a time (delete one to post another), 200 per hour for the whole site. Same text on the same route within a day is refused. The count and the insert are one SQL statement, so parallel requests cannot slip past.
- Votes: 60 changes per hour per person, 100 per hour per route. The checks and the write run as one D1 batch.
- Reports: one per person per comment, 10 per hour. Three different people hide a comment (`hidden = 2`; an admin delete is `hidden = 1`).
- A "connection" is an HMAC-SHA256 of the IP keyed by `HASH_SALT`, cut to 24 hex characters. IPv6 is grouped by /64. The voter ID is stored the same way. No IP or raw voter ID is stored, and hashes are never returned.
- Visits: one row per browser per day, so reloading does not count twice. One connection can add at most 200 new rows a day; past that the answer is still 204 but nothing is stored.
- With no `CF-Connecting-IP` header, writes that need the connection (votes, comments, likes, reports, visits) answer 503, unless `LOCAL_DEV=1` is set and the host is localhost.

No filter catches everything. Known to get through: a domain with a long uncommon ending (`evil.community`), a handle with no trigger phrase, phone digits broken up by words, swear words split into several pieces or misspelled in a new way, and scripts not in the look-alike table. Reports and the admin delete are the backstop.

## Link previews

`/r/7` is the share link for route 7: the home page with that route's title and description in the `<head>` (`src/preview.js`), so chat apps and social sites preview it. It is marked `noindex`, and the canonical link stays on the home page.
The home page itself never runs the Worker, so it stays up if the Worker's daily request limit is used up (share links would not).
The numbers come from `data/routes.json` and are worked out the same way as `build()` in `site/index.html`, so change both together.
An unknown route redirects to `/`. If the page or data cannot be read, it redirects to `/?route=7`.

## Visitor count

    curl -H "Authorization: Bearer $ADMIN_TOKEN" https://noseetranspo.benzpham.com/api/stats

On the page, open `/#admin` and press Show users.

`today`, `last7`, `last30`, `all_time` and `days` count browsers that visited. `users` is the running total:

- `total` is every browser that visited, voted or commented, each counted once. It never goes down: removing a vote or deleting a comment keeps the user.
- `visited`, `voted`, `commented` count browsers that did that at least once. One browser can be in all three, so they add up to more than `total`.
- `only_visited` visited and never voted or commented. `voted_or_commented` did either, counted once.
- `connections` is the number of different connections (hashed IPs) those browsers first showed up on. It is only a rough cross-check, usually on the low side, since a campus shares one address. It can also run high, since one person can use several networks.
- Liking or reporting a comment does not count by itself.

It counts browsers, not people: one person on a phone and a laptop counts twice, and clearing site data counts them again (so would changing `HASH_SALT`). Visits only come from browsers that run the page's JavaScript. Anyone could inflate the numbers by scripting new IDs: visits are capped per connection per day, but votes and comments are only held back by their own limits.

Voters and commenters from before this shipped are included (`migrations/0005_users.sql` copies them over). Visitors only count from the day it ships.

The tables come from `migrations/0004_visits.sql` and `migrations/0005_users.sql`. The daily deploy does not apply migrations, so run `npx wrangler@4 d1 migrations apply DB --remote` **before** this code is deployed. Until then visits and stats fail, and so do votes and new comments, because they write to `users` too.

Delete a comment:

    curl -X DELETE -H "Origin: https://noseetranspo.benzpham.com" -H "Authorization: Bearer $ADMIN_TOKEN" https://noseetranspo.benzpham.com/api/comments/12

On the page, open `/#admin` to get a Delete link on each comment. The token is asked for once and kept in memory only, so a reload forgets it.

One-time setup in Cloudflare (needs the account owner):

    npx wrangler@4 d1 create noseetranspo                  # put the printed database_id in wrangler.jsonc
    npx wrangler@4 d1 migrations apply DB --remote
    npx wrangler@4 secret put ADMIN_TOKEN                  # a long random string
    npx wrangler@4 secret put HASH_SALT                    # another one; do not change it later: browsers lose their votes and likes and can no longer delete their own comments, and rate limits reset

Do not set `LOCAL_DEV` in Cloudflare. The API token the daily workflow deploys with must be allowed to use D1.

Not done yet:

- A scheduled (cron) cleanup: delete `votes`, `voters` and `reports` rows older than 90 days. `rate_events` already prunes itself after two days on every vote.
- A way for the admin to list and restore comments hidden by reports (`hidden = 2`); today three people can hide any comment and nothing brings it back.
