"""Fail-closed reference loading for APRFC's screened six-hour gauge archive."""
import numpy as np
import pandas as pd

APRFC_SOURCE = "aprfc"
APRFC_ELEMENT = "precip6hr"
APRFC_LABEL = "APRFC — QC gauge precipitation"
APRFC_MATCH_CAPTION = (
    "APRFC uses eligible QC-screened amounts in inches, matching exact six-hour "
    "UTC windows (00/06/12/18Z endpoints). Missing or excluded reports are not treated as zero."
)
APRFC_REQUIRED_FIELDS = {
    "verification_eligible", "verification_precip_total", "precip_units",
    "start_time", "end_time",
}
APRFC_PROVENANCE_COLUMNS = [
    "verification_source", "verification_eligible", "verification_precip_total",
    "verification_qc_reason", "aprfc_reported_precip_total", "precip_units",
    "precip_consistency_status", "source_file_date",
]


def observation_source_label(source):
    return APRFC_LABEL if source == APRFC_SOURCE else source


def aprfc_qc_summary(message):
    """Expose only the QC report count, not machine-specific archive paths."""
    return next((line for line in (message or "").splitlines()
                 if line.startswith("APRFC QC: ")), None)


def aprfc_schema_issue(columns):
    missing = sorted(APRFC_REQUIRED_FIELDS - set(columns))
    if not {"station_id", "stid"}.intersection(columns):
        missing.append("station_id or stid")
    if missing:
        return ("APRFC archive lacks required QC fields: " + ", ".join(missing)
                + ". Rearchive using the QC-screening APRFC archiver; raw reports cannot be used.")
    return None


def prepare_aprfc_observations(frame, element):
    """Use only explicitly eligible QC values and complete nominal UTC windows.

    Normalize precip_total for existing plotting paths without changing the
    stored archive; retain its original value separately for diagnostics.
    """
    if element != APRFC_ELEMENT:
        raise ValueError("APRFC verification currently supports only precip6hr.")
    issue = aprfc_schema_issue(frame.columns)
    if issue:
        raise ValueError(issue)
    frame = frame.copy()
    if "station_id" not in frame:
        frame["station_id"] = frame["stid"]
    elif "stid" in frame:
        frame["station_id"] = frame["station_id"].fillna(frame["stid"])
    station = frame["station_id"].astype("string").str.strip()
    eligible = frame["verification_eligible"].map(
        lambda value: isinstance(value, (bool, np.bool_)) and bool(value))
    amount = pd.to_numeric(frame["verification_precip_total"], errors="coerce")
    valid_amount = amount.notna() & np.isfinite(amount) & amount.ge(0)
    valid_units = frame["precip_units"].astype("string").str.strip().str.lower().eq("in").fillna(False)
    for column in ("start_time", "end_time"):
        frame[column] = pd.to_datetime(frame[column], utc=True, errors="coerce").dt.tz_convert(None).astype("datetime64[ns]")
    valid_window = ((frame["end_time"] - frame["start_time"]).eq(pd.Timedelta(hours=6))
                    & frame["end_time"].eq(frame["end_time"].dt.floor("6h")))
    valid_station = station.notna() & station.ne("").fillna(False)
    keep = eligible & valid_amount & valid_units & valid_window & valid_station
    count = int(keep.sum())
    note = None
    if count != len(frame):
        note = (f"APRFC QC: retained {count:,} of {len(frame):,} reports; "
                f"excluded {len(frame)-count:,} with missing/ineligible QC, invalid screened amounts, "
                "units, station IDs, or six-hour UTC windows.")
    if "aprfc_reported_precip_total" not in frame and "precip_total" in frame:
        frame["aprfc_reported_precip_total"] = frame["precip_total"]
    frame["station_id"] = station
    frame["verification_precip_total"] = amount
    frame["precip_total"] = amount
    frame["valid_time"] = frame["end_time"]
    frame["verification_source"] = APRFC_SOURCE
    return frame.loc[keep].copy(), note


def load_aprfc_observations(connection, files, stations, start, end, element):
    """Query selected station/end-time bounds, then apply the common QC gate."""
    if element != APRFC_ELEMENT:
        raise ValueError("APRFC verification currently supports only precip6hr.")
    schema = connection.execute(
        "SELECT * FROM read_parquet(?, union_by_name=true) LIMIT 0", [files]).df()
    issue = aprfc_schema_issue(schema.columns)
    if issue:
        raise ValueError(issue)
    station = ('COALESCE(station_id, stid)' if {"station_id", "stid"}.issubset(schema.columns)
               else 'station_id' if 'station_id' in schema else 'stid')
    frame = connection.execute(
        f"SELECT * FROM read_parquet(?, union_by_name=true) "
        f"WHERE {station} IN (SELECT unnest(?)) AND end_time BETWEEN ? AND ?",
        [files, list(stations), pd.Timestamp(start).to_pydatetime(),
         pd.Timestamp(end).to_pydatetime(warn=False)]).df()
    return prepare_aprfc_observations(frame, element)
