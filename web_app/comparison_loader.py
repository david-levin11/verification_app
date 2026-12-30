"""Read two forecast archives and one observation archive for comparison."""
from aprfc_mask import MASK_SOURCES, load_and_mask_observations, observation_archive_source
from aprfc_observations import APRFC_ELEMENTS
from aprfc_observations import load_aprfc_24hr_observations, load_aprfc_observations
from datetime import date, datetime
import duckdb
import pandas as pd
from minrh import prepare_minrh
from forecast_targets import forecast_target_sql
from archive_files import resolve_archive_paths, gust_observation_coverage, reference_archive_end
from station_crosswalk import archive_station_ids
from forecast_archive import register_forecast_archive, archive_diagnostics
from config import (get_model_pair_date_column, get_obs_filter_time_column,
                    get_obs_time_column, get_pairing_method)


def date_bounds(start, end):
    start, finish = pd.Timestamp(start), pd.Timestamp(end)
    if isinstance(end, date) and not isinstance(end, datetime):
        finish += pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
    if start > finish:
        raise ValueError('Start date must not be after end date')
    return start, finish


def archive_paths(root, model, element, start, end):
    model = observation_archive_source(model)
    files, missing, _ = resolve_archive_paths(root, model, element, start, end,
                                              observation=model in ['obs', 'urma', 'aprfc'])
    return files, missing


def load_comparison_data(root, model_a, model_b, obs, element, start, end,
                         stations, lookback_hours=240, obs_time_tolerance='1h', refs_root=None,
                         *, include_station_aliases=False):
    """Dates select forecast targets; look back for initialization-month files.

    Load observations once. Older source months are necessary when a target in
    the first days of a month is forecast by a run from the previous month.
    """
    if obs in MASK_SOURCES and element not in APRFC_ELEMENTS:
        raise ValueError('APRFC masking supports only precip6hr and precip24hr.')
    if not stations:
        raise ValueError('Select at least one station')
    if include_station_aliases:
        stations = archive_station_ids(stations)
    start, end = date_bounds(start, end)
    tolerance = pd.Timedelta(obs_time_tolerance)
    if tolerance < pd.Timedelta(0):
        raise ValueError('Observation time tolerance must be non-negative')
    warnings = []
    def query(model, observation=False):
        if observation and model == 'aprfc' and element == 'precip24hr':
            with duckdb.connect() as connection:
                connection.execute("SET TimeZone = 'UTC'")
                frame, note = load_aprfc_24hr_observations(connection, root, stations, start, end)
                warnings.append(note)
                return frame
        if observation:
            padding = tolerance if model not in {'urma', 'aprfc'} and get_pairing_method(element) == 'time' else pd.Timedelta(0)
            lo, hi = start - padding, end + padding
            read_start = lo
        else:
            lo, hi = start, end
            read_start = start - pd.Timedelta(hours=lookback_hours)
        read_end = (reference_archive_end(model, element, hi) if observation else
                    hi + (pd.Timedelta(days=1) if element == 'maxt' else pd.Timedelta(0)))
        files, missing, source_warnings = resolve_archive_paths(
            root, observation_archive_source(model) if observation else model, element, read_start, read_end, observation=observation,refs_root=refs_root)
        warnings.extend(source_warnings)
        if not files:
            raise ValueError(f'No usable {model.upper()} {element} archive files were found under {root}. ' + ' '.join(source_warnings))
        if missing:
            warnings.append(f'{model.upper()}: {len(missing)} requested monthly file(s) unavailable; using {len(files)} file(s).')
        with duckdb.connect() as connection:
            # Both aware archive timestamps and naive selection bounds mean UTC.
            connection.execute("SET TimeZone = 'UTC'")
            if observation and model == 'aprfc':
                frame, note = load_aprfc_observations(connection, files, stations, lo, hi, element)
                if note:
                    warnings.append(note)
                return frame
            if not observation:
                register_forecast_archive(connection,files,model,element)
                source='forecast_archive';params=[]
            else:
                source='read_parquet(?, union_by_name=true)';params=[files]
            schema = connection.execute(f'SELECT * FROM {source} LIMIT 0',params).df()
            station_column = 'station_id' if 'station_id' in schema else 'stid'
            time_column = (get_obs_filter_time_column(element) if observation else
                           get_model_pair_date_column(element) if get_pairing_method(element) == 'date' else 'valid_time')
            if station_column not in schema or time_column not in schema:
                raise ValueError(f'{model.upper()} archive lacks station ID or {time_column}')
            time_expression = f'"{time_column}"' if observation else forecast_target_sql(model, element)
            # Identifiers come from fixed config/schema; values and paths are bound parameters.
            statement = (f'SELECT * FROM {source} '
                         f'WHERE "{station_column}" IN (SELECT unnest(?)) '
                         f'AND ({time_expression}) BETWEEN ? AND ?')
            frame = connection.execute(statement, params+[stations, lo.to_pydatetime(), hi.to_pydatetime(warn=False)]).df()
            if observation and model in MASK_SOURCES:
                frame, note = load_and_mask_observations(connection, root, frame, stations, start, end,
                                                         element, tolerance, source=model)
                warnings.append(note)
        if element=='minrh':
            frame,notes=prepare_minrh(frame,None if observation else model)
            warnings.extend(notes)
        if not observation:warnings.extend(archive_diagnostics(frame,model))
        if observation:
            if frame.empty and model in MASK_SOURCES:
                return frame
            time_column = get_obs_time_column(element)
            if time_column not in frame:
                raise ValueError(f'{model.upper()} archive lacks {time_column}')
            frame['valid_time'] = frame[time_column]
            if element == 'gust':
                coverage = gust_observation_coverage(frame)
                if coverage:
                    warnings.append(coverage)
        return frame
    return query(model_a), query(model_b), query(obs, True), warnings

