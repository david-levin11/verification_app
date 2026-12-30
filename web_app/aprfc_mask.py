"""Optional station/window or station-level eligibility masks for precipitation OBS."""
import pandas as pd

from aprfc_observations import (
    APRFC_ELEMENTS, load_aprfc_observations, load_aprfc_24hr_observations,
    prepare_aprfc_observations, prefer_native_aprfc_daily,
)
from archive_files import resolve_archive_paths
from station_crosswalk import station_ids_in, station_crosswalk, prefer_canonical_station

MASK_SOURCE = "obs_aprfc_mask"
STATION_MASK_SOURCE = "obs_aprfc_station_mask"
MASK_SOURCES = {MASK_SOURCE, STATION_MASK_SOURCE}
MASK_LABEL = "OBS with APRFC QC coverage"
STATION_MASK_LABEL = "OBS with APRFC QC station filter"
MASK_CAPTION = (
    "Use regular OBS precipitation amounts only where eligible APRFC QC data exist "
    "for the same station and nominal accumulation window. OBS reporting-time "
    "tolerance still applies; APRFC amounts are not substituted or required to agree."
)
MASK_COLUMNS = [
    "verification_source", "aprfc_mask_eligible", "aprfc_mask_station_id",
    "aprfc_mask_window_start", "aprfc_mask_window_end", "aprfc_mask_precip_total",
    "aprfc_mask_method", "aprfc_mask_qc_reason", "aprfc_mask_component_count",
]
STATION_MASK_CAPTION = (
    "Use regular OBS precipitation amounts from stations with at least one eligible APRFC "
    "QC window ending within the selected verification period. All regular OBS reports at "
    "those stations can be paired using the normal observation tolerance, even if APRFC "
    "coverage is missing or ineligible for a particular report. This is station selection, "
    "not individual-report QC. For 24-hour precipitation, qualifying APRFC windows must "
    "be eligible native daily totals or complete four-by-six-hour totals."
)
STATION_MASK_COLUMNS = [
    "verification_source", "aprfc_station_filter_eligible", "aprfc_station_qc_window_count",
    "aprfc_station_qc_first_end", "aprfc_station_qc_last_end",
    "aprfc_station_filter_start", "aprfc_station_filter_end",
]
MASK_MODE_LABELS = {MASK_SOURCE: "Same station and accumulation window",
                    STATION_MASK_SOURCE: "Stations with any eligible QC in period"}


def mask_caption(source):
    return STATION_MASK_CAPTION if source == STATION_MASK_SOURCE else MASK_CAPTION


def mask_columns(source):
    return STATION_MASK_COLUMNS if source == STATION_MASK_SOURCE else MASK_COLUMNS


def mask_control(ui, source, element):
    """Keep OBS selected; use a distinct internal source for masked requests."""
    if source == "obs" and element in APRFC_ELEMENTS:
        if ui.checkbox("Require APRFC QC coverage", key="aprfc_mask",
                       help="Filter regular OBS using either exact APRFC windows or station eligibility over the selected period."):
            mode = ui.selectbox("APRFC QC filter mode", list(MASK_MODE_LABELS),
                                format_func=MASK_MODE_LABELS.__getitem__, key="aprfc_mask_mode")
            ui.caption(mask_caption(mode))
            return mode
    return source


def observation_archive_source(source):
    return "obs" if source in MASK_SOURCES else source


def mask_summary(message):
    return next((line for line in (message or "").splitlines()
                 if line.startswith(("APRFC mask: ", "APRFC station filter: "))), None)


def _timestamps(series):
    return pd.to_datetime(series, utc=True, errors="coerce").dt.tz_convert(None).astype("datetime64[ns]")


def _station_ids(frame):
    if "station_id" in frame:
        ids = frame["station_id"]
        if "stid" in frame:
            ids = ids.fillna(frame["stid"])
    else:
        ids = frame["stid"]
    return ids.astype("string").str.strip()


def _report_count_note(total, aligned, retained):
    return (f"APRFC mask: retained {retained:,} of {total:,} loaded OBS reports; "
            f"excluded {total-aligned:,} with invalid or ambiguous accumulation windows/station IDs "
            f"and {aligned-retained:,} without eligible APRFC data for the station/window. "
            "These are report counts before forecast pairing.")


def apply_aprfc_mask(observations, reference, element, tolerance):
    """Keep original OBS values; align each report to one unambiguous QC window.

    Both edges must be within tolerance of the nominal UTC window, and the
    actual OBS duration must agree. At a three-hour midpoint the nominal
    six-hour endpoint is ambiguous, so the report cannot establish a mask.
    """
    if element not in APRFC_ELEMENTS:
        raise ValueError("APRFC masking supports only precip6hr and precip24hr.")
    tolerance = pd.Timedelta(tolerance)
    if tolerance < pd.Timedelta(0):
        raise ValueError("Observation time tolerance must be non-negative.")
    if observations.empty:
        return observations.copy(), _report_count_note(0, 0, 0)
    hours = 6 if element == "precip6hr" else 24
    duration = pd.Timedelta(hours=hours)
    start_col = next((c for c in ("start_time", "window_start") if c in observations), None)
    end_col = next((c for c in ("end_time", "window_end") if c in observations), None)
    if not start_col or not end_col or not {"station_id", "stid"}.intersection(observations):
        raise ValueError("APRFC masking requires OBS station IDs and accumulation start/end timestamps.")
    frame = observations.copy()
    ids = _station_ids(frame)
    start, end = _timestamps(frame[start_col]), _timestamps(frame[end_col])
    nominal = end.dt.round("6h")
    offset = (end - nominal).abs()
    good = (ids.notna() & ids.ne("").fillna(False) & (end-start).eq(duration)
            & offset.le(tolerance) & offset.lt(pd.Timedelta(hours=3))
            & (start-(nominal-duration)).abs().le(tolerance))
    frame["station_id"] = ids
    frame["valid_time"] = end  # preserve the actual OBS report time for pairing/plots
    frame["aprfc_mask_window_end"] = nominal
    frame = frame.loc[good].copy()
    aligned = len(frame)
    total = len(observations)
    if frame.empty or reference.empty:
        return frame.iloc[:0].copy(), _report_count_note(total, aligned, 0)

    ref, _ = prepare_aprfc_observations(reference, element)
    if ref.empty:
        return frame.iloc[:0].copy(), _report_count_note(total, aligned, 0)
    # Use the same explicit NDBC alias convention as the app, without
    # combining different station IDs into the four 6-hour components.
    aliases = station_crosswalk(station_ids_in(frame) | station_ids_in(ref))
    ref["aprfc_mask_station_id"] = _station_ids(ref)
    ref["station_id"] = ref["aprfc_mask_station_id"].map(aliases).fillna(ref["aprfc_mask_station_id"])
    ref = prefer_native_aprfc_daily(prefer_canonical_station(ref, "aprfc_mask_station_id"))
    ref = ref.drop_duplicates(["station_id", "end_time"], keep="last")
    frame["_mask_station"] = frame["station_id"].map(aliases).fillna(frame["station_id"])
    ref = ref.rename(columns={
        "station_id": "_mask_station", "start_time": "aprfc_mask_window_start",
        "end_time": "aprfc_mask_window_end", "verification_precip_total": "aprfc_mask_precip_total",
        "verification_qc_reason": "aprfc_mask_qc_reason", "aprfc_24hr_method": "aprfc_mask_method",
        "aprfc_6hr_component_count": "aprfc_mask_component_count",
    })
    ref["aprfc_mask_eligible"] = True
    if element == "precip6hr":
        ref["aprfc_mask_method"] = "native_6hr"
    columns = ["_mask_station", *[c for c in MASK_COLUMNS if c in ref and c != "verification_source"]]
    result = frame.merge(ref[columns], on=["_mask_station", "aprfc_mask_window_end"],
                         how="inner", validate="many_to_one").drop(columns="_mask_station")
    result["verification_source"] = "obs"
    return result, _report_count_note(total, aligned, len(result))


def apply_aprfc_station_mask(observations, reference, element, start, end):
    """Select stations by eligible QC endpoints in the requested UTC period.

    Do not round, mask, or replace individual OBS reports. Counts represent
    distinct eligible endpoints of the selected element at each physical station,
    not the number of OBS reports matched to APRFC. Normal pairing still checks
    OBS amounts, durations and timing.
    """
    if element not in APRFC_ELEMENTS:
        raise ValueError("APRFC masking supports only precip6hr and precip24hr.")
    start, end = (pd.to_datetime(value, utc=True).tz_convert(None) for value in (start, end))
    if pd.isna(start) or pd.isna(end) or start > end:
        raise ValueError("Invalid APRFC station filter period.")
    frame = observations.copy()
    total = len(frame)
    if frame.empty:
        return frame, _station_count_note(0, 0, 0, 0)
    if not {"station_id", "stid"}.intersection(frame):
        raise ValueError("APRFC station filtering requires OBS station IDs.")
    ids = _station_ids(frame)
    ref = pd.DataFrame()
    if not reference.empty:
        ref, _ = prepare_aprfc_observations(reference, element)
        ref = ref.loc[ref.end_time.between(start, end)].copy()
    # Group known aliases without combining components of different gauge IDs
    # into a 24-hour total. Count each physical station/endpoint only once.
    aliases = station_crosswalk(set(ids.dropna()) | station_ids_in(ref))
    frame["_mask_station"] = ids.map(aliases).fillna(ids)
    n_stations = frame.loc[ids.ne("").fillna(False), "_mask_station"].nunique()
    if ref.empty:
        return frame.iloc[:0].drop(columns="_mask_station"), _station_count_note(n_stations, 0, total, 0)
    ref_ids = _station_ids(ref)
    ref["_mask_station"] = ref_ids.map(aliases).fillna(ref_ids)
    info = ref.groupby("_mask_station")["end_time"].agg(
        aprfc_station_qc_window_count="nunique", aprfc_station_qc_first_end="min",
        aprfc_station_qc_last_end="max").reset_index()
    result = frame.merge(info, on="_mask_station", how="inner", validate="many_to_one")
    retained_stations = result["_mask_station"].nunique()
    result = result.drop(columns="_mask_station")
    result["verification_source"] = "obs"
    result["aprfc_station_filter_eligible"] = True
    result["aprfc_station_filter_start"] = start
    result["aprfc_station_filter_end"] = end
    return result, _station_count_note(n_stations, retained_stations, total, len(result))


def _station_count_note(stations, retained_stations, total, retained):
    return (f"APRFC station filter: retained {retained_stations:,} of {stations:,} stations with loaded OBS "
            f"and {retained:,} of {total:,} loaded OBS reports; excluded {total-retained:,} reports "
            "from stations without an eligible APRFC window in the selected period. "
            "Counts are before forecast pairing; retained reports are not individually APRFC-QC verified.")


def load_and_mask_observations(connection, root, observations, stations, start, end, element, tolerance,
                               source=MASK_SOURCE):
    """Load screened APRFC data in the *forecast* target range, never padded."""
    if element not in APRFC_ELEMENTS:
        raise ValueError("APRFC masking supports only precip6hr and precip24hr.")
    notes = []
    if observations.empty:
        reference = pd.DataFrame()
    elif element == "precip24hr":
        reference, note = load_aprfc_24hr_observations(connection, root, stations, start, end)
        if note:
            notes.append(note)
    else:
        files, missing, warnings = resolve_archive_paths(root, "aprfc", element, start, end, observation=True)
        notes.extend(warnings)
        if missing:
            notes.append(f"APRFC precip6hr: {len(missing):,} monthly archive file(s) unavailable.")
        if files:
            try:
                reference, note = load_aprfc_observations(connection, files, stations, start, end, element)
                if note:
                    notes.append(note)
            except ValueError as exc:
                # Older, unscreened files cannot establish mask eligibility.
                reference = pd.DataFrame()
                notes.append(str(exc))
        else:
            reference = pd.DataFrame()
    if source == STATION_MASK_SOURCE:
        filtered, summary = apply_aprfc_station_mask(observations, reference, element, start, end)
    elif source == MASK_SOURCE:
        filtered, summary = apply_aprfc_mask(observations, reference, element, tolerance)
    else:
        raise ValueError("Unknown APRFC mask mode.")
    return filtered, "\n".join([summary, *notes])


def match_masked_observations(model, obs, tolerance, hours):
    """Pair only forecasts of the exact eligible nominal window.

    Among eligible OBS reports for that window, use the nearest actual report,
    retaining the ordinary tie preference for the earlier time. No forecast
    may use QC permission for a neighboring or nonstandard window.
    """
    required = {"aprfc_mask_eligible", "aprfc_mask_window_start", "aprfc_mask_window_end"}
    if not required.issubset(obs):
        raise ValueError("Masked OBS pairing requires eligible APRFC station/window metadata.")
    obs = obs.copy()
    for col in ("aprfc_mask_window_start", "aprfc_mask_window_end"):
        obs[col] = _timestamps(obs[col])
    end = obs["aprfc_mask_window_end"]
    start = obs["aprfc_mask_window_start"]
    offset = (obs["obs_window_end"] - end).abs()
    good = (obs["aprfc_mask_eligible"].eq(True).fillna(False)
            & end.eq(end.dt.floor("6h"))
            & (end-start).eq(pd.Timedelta(hours=hours))
            & offset.le(tolerance) & offset.lt(pd.Timedelta(hours=3))
            & (obs["obs_window_start"]-start).abs().le(tolerance))
    obs = obs.loc[good].copy()
    obs["_mask_offset"] = offset.loc[good]
    # The caller has already ordered exact station aliases canonical-last.
    obs = obs.drop_duplicates(["station_id", "valid_time"], keep="last")
    obs = obs.sort_values(["_mask_offset", "valid_time"], kind="stable")
    obs = obs.drop_duplicates(["station_id", "aprfc_mask_window_end"], keep="first")
    obs = obs.drop(columns=["valid_time", "_mask_offset"])
    result = model.merge(obs, left_on=["station_id", "valid_time"],
                         right_on=["station_id", "aprfc_mask_window_end"],
                         how="inner", suffixes=("_model", "_obs"))
    return result.loc[result["model_window_start"].eq(result["aprfc_mask_window_start"])].copy()
