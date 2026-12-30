"""Fail-closed reference loading for APRFC screened gauge precipitation."""
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

APRFC_SOURCE = "aprfc"
APRFC_ELEMENTS = {"precip6hr", "precip24hr"}
NATIVE_24HR = "native_12z"
ROLLING_24HR = "sum_4x6hr"
COMPONENT_COLUMNS = [f"aprfc_6hr_component_{i}" for i in range(1, 5)]
APRFC_LABEL = "APRFC — QC gauge precipitation"
APRFC_MATCH_CAPTION_6HR = (
    "APRFC uses eligible QC-screened amounts in inches, matching exact six-hour "
    "UTC windows (00/06/12/18Z endpoints). Missing or excluded reports are not treated as zero."
)
APRFC_MATCH_CAPTION_24HR = (
    "APRFC matches exact 24-hour UTC windows. Eligible native 12Z–12Z totals take "
    "priority; otherwise four consecutive eligible six-hour reports are required "
    "(00/06/12/18Z endpoints). Missing or excluded intervals are never filled."
)
APRFC_REQUIRED_FIELDS = {
    "verification_eligible", "verification_precip_total", "precip_units",
    "start_time", "end_time",
}
APRFC_PROVENANCE_COLUMNS = [
    "verification_source", "verification_eligible", "verification_precip_total",
    "verification_qc_reason", "aprfc_reported_precip_total", "precip_units",
    "precip_consistency_status", "source_file_date",
    "aprfc_24hr_method", "aprfc_6hr_component_count", *COMPONENT_COLUMNS,
]


def aprfc_match_caption(element):
    return APRFC_MATCH_CAPTION_24HR if element == "precip24hr" else APRFC_MATCH_CAPTION_6HR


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
    if element not in APRFC_ELEMENTS:
        raise ValueError("APRFC verification supports only precip6hr and precip24hr.")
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
    hours = 24 if element == "precip24hr" else 6
    valid_window = ((frame["end_time"] - frame["start_time"]).eq(pd.Timedelta(hours=hours))
                    & frame["end_time"].eq(frame["end_time"].dt.floor("6h")))
    if hours == 24:
        # Archived 24-hour reports are native 12Z totals. Constructed totals
        # carry all four component amounts, allowing a second QC check in pairing.
        if "aprfc_24hr_method" not in frame:
            frame["aprfc_24hr_method"] = NATIVE_24HR
        method = frame["aprfc_24hr_method"]
        native = method.eq(NATIVE_24HR).fillna(False) & frame["end_time"].dt.hour.eq(12)
        rolling = pd.Series(False, index=frame.index)
        if {"aprfc_6hr_component_count", *COMPONENT_COLUMNS}.issubset(frame.columns):
            components = frame[COMPONENT_COLUMNS].apply(pd.to_numeric, errors="coerce")
            complete = (components.notna() & np.isfinite(components) & components.ge(0)).all(axis=1)
            total = components.sum(axis=1, min_count=4)
            agrees = np.isclose(total.to_numpy(dtype=float, na_value=np.nan),
                                amount.to_numpy(dtype=float, na_value=np.nan), rtol=1e-10, atol=1e-10)
            rolling = (method.eq(ROLLING_24HR).fillna(False)
                       & frame["aprfc_6hr_component_count"].eq(4).fillna(False)
                       & complete & agrees)
        valid_window &= native | rolling
    valid_station = station.notna() & station.ne("").fillna(False)
    keep = eligible & valid_amount & valid_units & valid_window & valid_station
    count = int(keep.sum())
    note = None
    if count != len(frame):
        note = (f"APRFC QC: retained {count:,} of {len(frame):,} reports; "
                f"excluded {len(frame)-count:,} with missing/ineligible QC, invalid screened amounts, "
                f"units, station IDs, or {hours}-hour UTC windows.")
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
    if element not in APRFC_ELEMENTS:
        raise ValueError("APRFC verification supports only precip6hr and precip24hr.")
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
    if element == "precip24hr":
        # Only this app constructs rolling totals; the daily source is native.
        frame["aprfc_24hr_method"] = NATIVE_24HR
    return prepare_aprfc_observations(frame, element)


def prefer_native_aprfc_daily(frame):
    """Order native reports last, after any canonical-station tie ordering."""
    if "aprfc_24hr_method" not in frame:
        return frame
    return frame.sort_values("aprfc_24hr_method",
                             key=lambda method: method.eq(NATIVE_24HR).fillna(False),
                             kind="stable")


def _unique_eligible_reports(frame):
    """Collapse equal duplicates; conflicting eligible amounts cannot form a window."""
    if frame.empty:
        return frame, 0
    keys = ["station_id", "end_time"]
    consistent = frame.groupby(keys)["verification_precip_total"].transform("nunique").eq(1)
    conflicts = frame.loc[~consistent, keys].drop_duplicates().shape[0]
    return frame.loc[consistent].drop_duplicates(keys, keep="last"), conflicts


def _utc_naive(value):
    return pd.to_datetime(value, utc=True).tz_convert(None)


def build_aprfc_24hr_observations(native, six_hour, start, end):
    """Combine native daily values with four distinct, contiguous screened periods.

    Work on original APRFC station IDs before applying the app's crosswalk.
    Preserve the four screened component amounts (oldest first) and never
    add a partial sum, a duplicate interval, or a different station's amount.
    """
    start, end = _utc_naive(start), _utc_naive(end)
    native, _ = prepare_aprfc_observations(native.assign(aprfc_24hr_method=NATIVE_24HR),
                                           "precip24hr") if not native.empty else (native, None)
    six_hour, _ = prepare_aprfc_observations(six_hour, "precip6hr") if not six_hour.empty else (six_hour, None)
    native, native_conflicts = _unique_eligible_reports(native)
    six_hour, six_conflicts = _unique_eligible_reports(six_hour)
    if not native.empty:
        native = native.loc[native.end_time.between(start, end)].copy()

    keys = ["station_id", "end_time"]
    rolling = pd.DataFrame()
    candidate_count = 0
    if not six_hour.empty:
        source = six_hour[keys + ["verification_precip_total"]]
        # Each join aligns one of the four interval endpoints to the target
        # E: E-18h, E-12h, E-6h, E. One row per exact station/time is required.
        aligned = []
        for column, lag in zip(COMPONENT_COLUMNS, (18, 12, 6, 0)):
            shifted = source.rename(columns={"verification_precip_total": column}).copy()
            shifted["end_time"] += pd.Timedelta(hours=lag)
            aligned.append(shifted.loc[shifted.end_time.between(start, end)])
        candidates = pd.concat([frame[keys] for frame in aligned], ignore_index=True).drop_duplicates()
        candidate_count = len(candidates)
        if not native.empty:
            candidate_count = len(candidates.merge(native[keys], on=keys, how="left", indicator=True)
                                  .loc[lambda frame: frame["_merge"].eq("left_only")])
        rolling = aligned[0]
        for component in aligned[1:]:
            rolling = rolling.merge(component, on=keys, how="inner", validate="one_to_one")
        if not rolling.empty:
            rolling["verification_precip_total"] = rolling[COMPONENT_COLUMNS].sum(axis=1, min_count=4)
            rolling["start_time"] = rolling["end_time"] - pd.Timedelta(hours=24)
            rolling["stid"] = rolling["station_id"]
            rolling["verification_eligible"] = True
            rolling["verification_qc_reason"] = "four_eligible_six_hour_reports"
            rolling["precip_units"] = "in"
            rolling["aprfc_24hr_method"] = ROLLING_24HR
            rolling["aprfc_6hr_component_count"] = 4
            # There is no published/raw daily amount or single source file.
            rolling["aprfc_reported_precip_total"] = np.nan
            rolling, _ = prepare_aprfc_observations(rolling, "precip24hr")
            if not native.empty:
                rolling = rolling.merge(native[keys], on=keys, how="left", indicator=True)
                rolling = rolling.loc[rolling["_merge"].eq("left_only")].drop(columns="_merge")

    result = pd.concat([frame for frame in (native, rolling) if not frame.empty], ignore_index=True) if (
        not native.empty or not rolling.empty) else pd.DataFrame()
    incomplete = max(0, candidate_count - len(rolling))
    summary = (f"APRFC QC: 24-hour references: {len(native):,} eligible native 12Z totals; "
               f"{len(rolling):,} totals built from four eligible six-hour reports; "
               f"{incomplete:,} candidate windows lacked a complete eligible total.")
    if native_conflicts or six_conflicts:
        summary += (f" Excluded conflicting duplicate reports at {native_conflicts:,} daily and "
                    f"{six_conflicts:,} six-hour station/endpoints.")
    return result, summary


def load_aprfc_24hr_observations(connection, root, stations, start, end):
    """Resolve both products, including the preceding month's necessary components."""
    from archive_files import resolve_archive_paths

    start, end = _utc_naive(start), _utc_naive(end)
    notes = []
    frames = {}
    for element, lower in (("precip24hr", start), ("precip6hr", start - pd.Timedelta(hours=18))):
        files, missing, warnings = resolve_archive_paths(root, APRFC_SOURCE, element, lower, end,
                                                         observation=True)
        notes.extend(warnings)
        if missing:
            notes.append(f"APRFC {element}: {len(missing):,} requested monthly archive file(s) unavailable.")
        usable = []
        for path in files:
            try:
                issue = aprfc_schema_issue(pq.read_schema(path).names)
            except Exception:
                issue = "Unreadable Parquet schema."
            if issue:
                notes.append(f"APRFC {element}: {Path(path).name}: {issue}")
            else:
                usable.append(path)
        if not usable:
            frames[element] = pd.DataFrame()
            continue
        frames[element], note = load_aprfc_observations(connection, usable, stations, lower, end, element)
        if note:
            # Keep the combined 24-hour reference count first in the UI.
            notes.append(f"{element}: {note}")
    result, summary = build_aprfc_24hr_observations(frames["precip24hr"], frames["precip6hr"], start, end)
    return result, "\n".join([summary, *notes])
