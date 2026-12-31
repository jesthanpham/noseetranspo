"""BigQuery loads. Daily tables are loaded one date partition at a time (WRITE_TRUNCATE), so
re-running a day replaces it cleanly. Static schedule versions are appended once each."""

import io
import zipfile
import zlib
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
from google.api_core.exceptions import NotFound
from google.cloud import bigquery

from transit.static import check_calendar

STATIC_FILES = ("routes", "trips", "stops", "stop_times", "calendar", "calendar_dates")
# The big ones are partitioned by fetched_date, so that a query can skip the versions it doesn't need.
PARTITIONED_FILES = ("stop_times", "trips")


def load_partition(
    client, table_id: str, path: Path, service_date: date, expire_after_days: int | None = None
) -> None:
    expiration_ms = expire_after_days * 24 * 3600 * 1000 if expire_after_days else None
    config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        time_partitioning=bigquery.TimePartitioning(field="service_date", expiration_ms=expiration_ms),
        # A column added to a table that already has data. Other days read as null until reloaded.
        schema_update_options=[bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION],
    )
    with open(path, "rb") as f:
        client.load_table_from_file(f, f"{table_id}${service_date:%Y%m%d}", job_config=config).result()


def loaded_versions(client, dataset: str) -> set[str]:
    try:
        rows = client.query(f"select distinct feed_version from `{dataset}.static_versions`").result()
    except NotFound:
        return set()
    return {r["feed_version"] for r in rows}


def _partitioned_by_fetch_date(client, table_id: str) -> bool:
    """A table that doesn't exist yet will be. One from before the migration (docs/schedule-partitions.md)
    isn't, and must not get the column: it would be null for every older version, so dbt would skip them."""
    try:
        partitioning = client.get_table(table_id).time_partitioning
    except NotFound:
        return True
    return partitioning is not None and partitioning.field == "fetched_date"


def _append_parquet(client, table_id: str, table: pa.Table, partition_field: str | None = None) -> None:
    buf = io.BytesIO()
    pq.write_table(table, buf)
    buf.seek(0)
    config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
        time_partitioning=partition_field and bigquery.TimePartitioning(field=partition_field),
        schema_update_options=[bigquery.SchemaUpdateOption.ALLOW_FIELD_ADDITION],
    )
    client.load_table_from_file(buf, table_id, job_config=config).result()


def _read_gtfs_csv(raw: bytes) -> pa.Table:
    """Every column as a string: GTFS times like 25:10:00 must not be parsed as clock times."""
    header = raw.split(b"\n", 1)[0].decode("utf-8-sig").strip()
    names = [n.strip() for n in header.split(",")]
    return pacsv.read_csv(
        io.BytesIO(raw),
        read_options=pacsv.ReadOptions(encoding="utf-8"),
        convert_options=pacsv.ConvertOptions(column_types=dict.fromkeys(names, pa.string())),
    ).rename_columns(names)


class BadStaticVersion(Exception):
    """The zip is unusable (corrupt, truncated, undecodable, or a malformed calendar date). Nothing has been
    written to BigQuery."""


def _static_tables(zip_bytes: bytes, version: str) -> list[tuple[str, pa.Table]]:
    """Read every GTFS file we load before anything is written, so a bad zip can't leave a partial load."""
    try:
        check_calendar(zip_bytes)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
            present = set(z.namelist())
            tables = []
            for name in STATIC_FILES:
                if f"{name}.txt" in present:
                    table = _read_gtfs_csv(z.read(f"{name}.txt"))
                    column = pa.array([version] * table.num_rows, pa.string())
                    tables.append((name, table.append_column("feed_version", column)))
        return tables
    except (
        zipfile.BadZipFile,
        zlib.error,
        ValueError,
        EOFError,
        pa.ArrowException,
    ) as e:  # ValueError: bad CSV text or calendar date
        raise BadStaticVersion(f"{version}: {type(e).__name__}: {e}") from e


def load_static_version(client, dataset: str, zip_bytes: bytes, version: str) -> bool:
    """Append each GTFS file to raw.static_<name> with a feed_version column. Returns False if the
    version was already loaded. Raises BadStaticVersion, having written nothing, if the zip is unreadable."""
    if version in loaded_versions(client, dataset):
        return False
    tables = _static_tables(zip_bytes, version)
    fetched = date(int(version[:4]), int(version[4:6]), int(version[6:8]))
    partitioned = {
        name for name in PARTITIONED_FILES if _partitioned_by_fetch_date(client, f"{dataset}.static_{name}")
    }
    # A load that failed halfway left some files appended: remove them so a retry can't duplicate rows.
    for name in STATIC_FILES:
        sql = f"delete from `{dataset}.static_{name}` where feed_version = '{version}'"
        if name in partitioned:  # read this version's partition, not all of them
            sql += f" and (fetched_date = '{fetched}' or fetched_date is null)"
        try:
            client.query(sql).result()
        except NotFound:
            pass
    for name, table in tables:
        if name in partitioned:
            dates = pa.array([fetched] * table.num_rows, pa.date32())
            table = table.append_column("fetched_date", dates)
        field = "fetched_date" if name in partitioned else None
        _append_parquet(client, f"{dataset}.static_{name}", table, field)
    _append_parquet(
        client,
        f"{dataset}.static_versions",
        pa.table({"feed_version": [version], "fetched_date": pa.array([fetched], pa.date32())}),
    )
    return True
