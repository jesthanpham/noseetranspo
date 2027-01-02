"""Runs the real dbt models offline: renders each file's Jinja, translates the BigQuery SQL to DuckDB
with sqlglot and executes it on small fixtures. This checks the models' logic.

It cannot catch errors only BigQuery raises: type and coercion rules, name resolution (a HAVING that
reads an alias), correlated subqueries it refuses to run, permissions and bytes-billed limits. Both
errors fixed after the first real dbt run were of that kind. It also doesn't run the incremental merge
(models are built in full, or with `incremental` just the rows a merge would write), post_hooks, the
generic tests in the .yml files, or pipeline_cost, which reads BigQuery's own job history. A function
DuckDB treats differently could also mislead.

The packages below are not project dependencies. Without them these tests skip, unless
DBT_SQL_TESTS=required (set in CI), which turns a missing package into an error.
"""

import importlib
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pytest

from transit.config import TZ
from transit.daily import SCHEMAS


def _need(package: str):
    if os.environ.get("DBT_SQL_TESTS") == "required":
        return importlib.import_module(package)
    return pytest.importorskip(package)


duckdb, jinja2, sqlglot, yaml = (_need(p) for p in ("duckdb", "jinja2", "sqlglot", "yaml"))
exp = sqlglot.exp
NINE_AM = time(9)  # after the daily job, which loads yesterday once 6 a.m. has passed

DBT = Path(__file__).parents[2] / "dbt"
MODELS = {p.stem: p for p in sorted(DBT.glob("models/**/*.sql"))}
DATA_TESTS = {p.stem: p for p in sorted(DBT.glob("tests/*.sql"))}
VARS = yaml.safe_load((DBT / "dbt_project.yml").read_text())["vars"]

STRING, DATE = pa.string(), pa.date32()
STATIC_COLUMNS = {
    "static_versions": {"feed_version": STRING, "fetched_date": DATE},
    # GTFS files are loaded with every column as a string.
    "static_routes": dict.fromkeys(["feed_version", "route_id", "route_short_name", "route_type"], STRING),
    "static_trips": dict.fromkeys(
        ["feed_version", "trip_id", "route_id", "service_id", "block_id", "direction_id", "trip_headsign"],
        STRING,
    )
    | {"fetched_date": DATE},
    "static_stops": dict.fromkeys(["feed_version", "stop_id", "stop_name", "stop_lat", "stop_lon"], STRING),
    "static_stop_times": dict.fromkeys(
        ["feed_version", "trip_id", "stop_id", "stop_sequence", "arrival_time", "timepoint"], STRING
    )
    | {"fetched_date": DATE},
    "static_calendar": dict.fromkeys(
        ["feed_version", "service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]
        + ["sunday", "start_date", "end_date"],
        STRING,
    ),
    "static_calendar_dates": dict.fromkeys(["feed_version", "service_id", "date", "exception_type"], STRING),
}
RAW_SCHEMAS = SCHEMAS | {name: pa.schema(list(cols.items())) for name, cols in STATIC_COLUMNS.items()}


def translate(sql: str, today: date, clock: time = NINE_AM) -> str:
    """BigQuery SQL to DuckDB. Anything sqlglot reports as unsupported raises, with the exceptions below."""

    def rewrite(node):
        if isinstance(node, exp.CurrentDate):  # a fixed clock, so fixtures don't age
            return exp.cast(exp.Literal.string(today.isoformat()), "date")
        if isinstance(node, exp.CurrentDatetime):
            return exp.cast(exp.Literal.string(datetime.combine(today, clock).isoformat(" ")), "timestamp")
        # sqlglot has no DuckDB version of safe.parse_date. try_strptime also gives null for a bad date.
        if isinstance(node, exp.SafeFunc) and isinstance(node.this, exp.StrToDate):
            parse = node.this
            return exp.cast(
                exp.func("try_strptime", parse.this, parse.args["format"], dialect="duckdb"), "date"
            )
        # DuckDB has no LIMIT inside ARRAY_AGG. For array_agg(x order by y limit 1)[offset(0)] the limit
        # only saves memory: element 0 of the full ordered array is the same value. Drop it for exactly
        # that shape; any other limit still raises.
        if isinstance(node, exp.Bracket) and isinstance(node.this, exp.ArrayAgg):
            limit = node.this.this
            if (
                isinstance(limit, exp.Limit)
                and limit.expression.sql() == "1"
                and [e.sql() for e in node.expressions] == ["0"]
            ):
                limit.replace(limit.this)
        return node

    tree = sqlglot.parse_one(sql, read="bigquery").transform(rewrite)
    return tree.sql("duckdb", unsupported_level=sqlglot.ErrorLevel.RAISE)


def ottawa(day: date, hhmm: str) -> datetime:
    return datetime.combine(day, time.fromisoformat(hhmm), TZ)


class Warehouse:
    """Fixture rows for the raw tables, and the dbt models built from them on request."""

    def __init__(self, today: date):
        self.today = today
        self.clock = NINE_AM  # Ottawa time of the dbt run
        self.raw = {name: [] for name in RAW_SCHEMAS}
        self._con = None
        # Render the models as an incremental run does. Only the rows such a run would write are built:
        # they aren't merged into an older table.
        self.incremental = False
        self.vars = {}  # as passed to dbt with --vars

    # --- fixtures ---

    def add_schedule(
        self,
        version,
        *,
        services,
        trips,
        exceptions=(),
        fetched=None,
        rail=(),
        blocks=None,
        directions=None,
        headsigns=None,
        stop_names=None,
        stops=None,
    ):
        """services: {id: ("MTWTFSS" as 1/0, first day, last day)}; exceptions: (id, day, type);
        trips: {id: (service id, [arrival time per stop])}. Stops are s1, s2, ... on route 10.
        Trips named in `rail` run on O-Train line 1 instead (route_type 0). blocks: {trip: block id}.
        directions: {trip: direction id}, headsigns: {trip: headsign}, stop_names: {stop id: name}, all empty
        unless given. stops: {trip: [stop number of each time]}, for a trip that skips some.
        The stops lie on a line heading north, 1 km apart."""
        fetched = fetched or datetime.strptime(version[:8], "%Y%m%d").date()
        v = {"feed_version": version}
        self.raw["static_versions"].append(v | {"fetched_date": fetched})
        self.raw["static_routes"].append(
            v | {"route_id": "10-1", "route_short_name": "10", "route_type": "3"}
        )
        if rail:
            self.raw["static_routes"].append(
                v | {"route_id": "1-373", "route_short_name": "1", "route_type": "0"}
            )
        for n in range(
            1,
            1 + max((max((stops or {}).get(t, [len(x[1])]), default=0) for t, x in trips.items()), default=0),
        ):
            self.raw["static_stops"].append(
                v
                | {"stop_id": f"s{n}", "stop_lat": str(45.3 + n * 0.009), "stop_lon": "-75.7"}
                | {"stop_name": (stop_names or {}).get(f"s{n}")}
            )
        weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        for service, (days, start, end) in services.items():
            self.raw["static_calendar"].append(
                v
                | {"service_id": service, "start_date": f"{start:%Y%m%d}", "end_date": f"{end:%Y%m%d}"}
                | dict(zip(weekdays, days, strict=True))
            )
        for service, day, kind in exceptions:
            self.raw["static_calendar_dates"].append(
                v | {"service_id": service, "date": f"{day:%Y%m%d}", "exception_type": str(kind)}
            )
        for trip, (service, times) in trips.items():
            route = "1-373" if trip in rail else "10-1"
            self.raw["static_trips"].append(
                v
                | {"trip_id": trip, "route_id": route, "service_id": service, "fetched_date": fetched}
                | {"block_id": (blocks or {}).get(trip)}
                | {"direction_id": (directions or {}).get(trip), "trip_headsign": (headsigns or {}).get(trip)}
            )
            numbers = (stops or {}).get(trip) or range(1, len(times) + 1)
            for n, arrival in zip(numbers, times, strict=True):
                self.raw["static_stop_times"].append(
                    v
                    | {"trip_id": trip, "stop_id": f"s{n}", "stop_sequence": str(n)}
                    | {"arrival_time": arrival, "timepoint": "1", "fetched_date": fetched}
                )

    def collect(
        self,
        day,
        *,
        missed=(),
        stale=(),
        empty=(),
        updates_missed=(),
        updates_empty=(),
        night=None,
        buses=None,
    ):
        """One poll of each feed a minute over the Ottawa day. missed, stale and empty are
        (first "HH:MM", minutes) stretches with no vehicle poll, a feed stuck on an old snapshot, or a
        feed with no vehicles. updates_missed and updates_empty are the same for trip updates.
        night: also load the polls up to 06:00 the next day, as the daily job does. A list of
        (first "HH:MM", minutes) stretches after midnight with no poll of either feed.
        buses: how many vehicles a normal poll has. Without it, or anything above that needs a count,
        the day is as it was loaded before polls had one: no counts and no night."""
        if buses is None and (empty or updates_empty or night is not None):
            buses = 50
        self._poll("vehicle_positions", day, day, "24:00", missed, stale, empty, buses)
        self._poll("trip_updates", day, day, "24:00", updates_missed, (), updates_empty, buses)
        if night is not None:
            for feed in ("vehicle_positions", "trip_updates"):
                self._poll(feed, day, day + timedelta(days=1), "06:00", night, (), (), buses)

    def _poll(self, feed, service_date, day, until, missed, stale, empty, records):
        start = ottawa(day, "00:00").timestamp()
        end = ottawa(day + timedelta(days=1), "00:00") if until == "24:00" else ottawa(day, until)

        def within(ts, stretches):
            return any(0 <= ts - ottawa(day, at).timestamp() < 60 * n for at, n in stretches)

        for ts in range(int(start), int(end.timestamp()), 60):
            if not within(ts, missed):
                feed_ts = ts - (3600 if within(ts, stale) else 5)
                self.raw["polls"].append(
                    {"service_date": service_date, "feed": feed}
                    | {"polled_at": datetime.fromtimestamp(ts, TZ)}
                    | {"feed_ts": datetime.fromtimestamp(feed_ts, TZ)}
                    | {"records": 0 if within(ts, empty) else records}
                )

    def see(self, day, trip, arrivals=None):
        """A trip with GPS pings, and its arrivals as {stop number: datetime}."""
        self.raw["trips_seen"].append({"service_date": day, "trip_id": trip, "route_id": "10-1", "pings": 9})
        for n, at in (arrivals or {}).items():
            self.raw["arrivals"].append(
                {"service_date": day, "trip_id": trip, "route_id": "10-1", "stop_id": f"s{n}"}
                | {"stop_sequence": n, "arrived_at": at, "method": "interpolated"}
            )

    def drive(self, day, bus, label, start, minutes, stops):
        """One ping a minute from a bus going steadily between two stops, signed on as trip `label`."""
        first, last = stops
        for m in range(minutes + 1):
            at = first + (last - first) * m / minutes
            self.raw["positions"].append(
                {"service_date": day, "vehicle_id": bus, "trip_id": label}
                | {"lat": 45.3 + at * 0.009, "lon": -75.7, "ts": ottawa(day, start) + timedelta(minutes=m)}
            )

    def status(self, day, trip, *, canceled):
        self.raw["trip_statuses"].append(
            {"service_date": day, "trip_id": trip, "route_id": "10-1", "ever_canceled": canceled}
        )

    # --- dbt ---

    def rows(self, model: str) -> list[dict]:
        self._ref(model)
        return self._query(f"select * from analytics.{model}")

    def by_day(self, model: str) -> dict[date, dict]:
        rows = self.rows(model)
        days = {r["service_date"]: r for r in rows}
        assert len(days) == len(rows), f"{model} has more than one row per day"
        return days

    def failures(self, data_test: str) -> list[dict]:
        """The rows a test in dbt/tests returns. dbt fails (or warns) when there are any."""
        return self._query(translate(self.render(DATA_TESTS[data_test]), self.today, self.clock))

    def render(self, path: Path) -> str:
        """The BigQuery SQL of a model or test. Builds every model it refers to."""
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.globals.update(
            ref=self._ref,
            source=lambda schema, table: f"{schema}.{table}",
            var=lambda name, default=None: (VARS | self.vars).get(name, default),
            config=lambda **_: "",
            is_incremental=lambda: self.incremental,
            run_query=self._run_query,
            execute=True,
            adapter=self,
        )
        macros = env.from_string((DBT / "macros/helpers.sql").read_text()).module
        env.globals.update({k: v for k, v in vars(macros).items() if not k.startswith("_")})
        return env.from_string(path.read_text()).render()

    def _run_query(self, sql: str):
        """dbt's run_query: a table whose columns are read with columns[n].values()."""
        rows = self._query(translate(sql, self.today, self.clock))
        columns = zip(*(r.values() for r in rows), strict=True)
        return SimpleNamespace(columns=[SimpleNamespace(values=lambda c=c: c) for c in columns])

    def get_columns_in_relation(self, relation: str) -> list[dict]:
        return [{"name": r["column_name"]} for r in self._query(f"describe {relation}")]

    def _ref(self, model: str) -> str:
        name = f"analytics.{model}"
        if not self._query(
            f"from information_schema.tables where table_schema = 'analytics' and table_name = '{model}'"
        ):
            sql = translate(self.render(MODELS[model]), self.today, self.clock)
            self.con.execute(f"create table {name} as {sql}")
        return name

    @property
    def con(self):
        """Opened on first use: fixture rows added after that are not seen."""
        if self._con is None:
            self._con = duckdb.connect()
            self._con.execute("set timezone = 'UTC'; create schema raw; create schema analytics")
            for name, schema in RAW_SCHEMAS.items():
                self._con.register("fixture", pa.Table.from_pylist(self.raw[name], schema=schema))
                self._con.execute(f"create table raw.{name} as from fixture")
        return self._con

    def _query(self, sql: str) -> list[dict]:
        cur = self.con.execute(sql)
        names = [c[0] for c in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]
