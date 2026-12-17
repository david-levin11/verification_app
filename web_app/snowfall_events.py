"""Curated snowfall observations, archived accumulation windows, and run scores."""
import logging
from pathlib import Path
import re

import duckdb
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from archive_files import forecast_archive_lookback, resolve_archive_paths
from config import MODELS, PERCENTILES, get_available_elements, get_element_config, get_percentile_columns, is_probabilistic
from forecast_archive import register_forecast_archive
from refs_members import REFS_MEMBERS, model_label
from station_crosswalk import canonical_station_metadata, station_crosswalk
from storm_analysis import observed_percentile

DURATIONS = (24, 48, 72)
ALL_SNOW = 'Assumes all precipitation falls as snow'
RUN = ['product', 'init_time', 'forecast_start', 'forecast_end']
QUANTILES = {level: f'p{level}_in' for level in PERCENTILES}
INTERVAL_SUM = 'Sum of interval percentiles'
MEMBER_TOTALS = 'Percentiles of complete REFS member totals'


def has_percentiles(model, element):
    return model == 'refs' or is_probabilistic(model, element)


def read_event(stream, filename):
    reports = pd.read_csv(stream, encoding='utf-8-sig', dtype=str, keep_default_na=False)
    reports.columns = reports.columns.str.strip()
    if not {'Lat', 'Lon', 'snowfall'}.issubset(reports):
        raise ValueError('The CSV needs Lat, Lon, and snowfall columns (snowfall in inches).')
    if reports.empty:
        raise ValueError('The CSV contains no reports.')
    reports.insert(0, 'csv_row', np.arange(2, len(reports) + 2))
    reports['observed_in'] = pd.to_numeric(reports.snowfall, errors='coerce')
    reports['latitude'] = pd.to_numeric(reports.Lat, errors='coerce')
    reports['longitude'] = pd.to_numeric(reports.Lon, errors='coerce')
    if 'station_id' not in reports:
        reports['station_id'] = ''
    reports['station_id'] = reports.station_id.str.strip().str.upper()
    name = pd.Series('', index=reports.index)
    for field in ('site_name', 'stationname', 'station_id'):
        if field in reports:
            name = name.mask(name.eq(''), reports[field].str.strip())
    reports['report_name'] = name.mask(name.eq(''), 'CSV row ' + reports.csv_row.astype(str))
    coordinates = reports.latitude.between(-90, 90) & reports.longitude.between(-180, 180)
    amounts = np.isfinite(reports.observed_in) & reports.observed_in.ge(0)
    reports['issue'] = np.select([~coordinates, ~amounts],
                                 ['Invalid coordinates', 'Missing or invalid snowfall'], default='')
    duplicate = reports.duplicated(['latitude', 'longitude', 'observed_in']) & reports.issue.eq('')
    reports.loc[duplicate, 'issue'] = 'Repeated coordinates and snowfall amount'

    fields = ('event_start_utc', 'event_end_utc')
    dates = None
    if any(field in reports and reports[field].str.strip().ne('').any() for field in fields):
        parsed = []
        for field in fields:
            values = pd.to_datetime(reports.get(field, pd.Series('', index=reports.index)),
                                    utc=True, errors='coerce', format='mixed').dropna().unique()
            if len(values) != 1:
                raise ValueError(f'The CSV must provide one consistent {field}.')
            parsed.append(pd.Timestamp(values[0]).tz_convert(None))
        dates = tuple(parsed)
    match = re.search(r'_Valid_(\d{12})_(\d{12})(?:\s*\(\d+\))?\.csv$', filename, re.I)
    if match:
        named = tuple(pd.to_datetime(value, format='%Y%m%d%H%M') for value in match.groups())
        if dates and named != dates:
            raise ValueError('The event dates in the CSV differ from the dates in its filename.')
        dates = named
    if dates and dates[0] >= dates[1]:
        raise ValueError('The event end must follow the event start.')
    return reports, dates


def event_products(root, refs_root):
    """Advertise fields with parquet on disk, including snowfall-specific archives."""
    products = {}
    for model in MODELS:
        known = set(get_available_elements(model))
        if model in {'rrfs', 'refs'}:
            known.add('snow6hr')
        for field, durations in [('snow', (6, *DURATIONS)), ('precip', (6, 24))]:
            folder = Path(refs_root) if model == 'refs' else Path(root) / model
            elements = [f'{field}{hours}hr' for hours in durations]
            found = tuple(e for e in elements if e in known and any((folder / e).glob('*_archive.parquet')))
            if found:
                name = model_label(model) + (' QPF' if field == 'precip' else ' snowfall')
                products[name] = (model, found)
    return products


def read_intervals(root, refs_root, model, element, first, last):
    hours = get_element_config(element)['accum_hours']
    interval = pd.Timedelta(hours=hours)
    lo = first
    lookback = forecast_archive_lookback(root, model, element, lo, last, refs_root)
    files, _, _ = resolve_archive_paths(root, model, element, lo - pd.Timedelta(hours=lookback),
                                        last, refs_root=refs_root)
    if not files:
        return pd.DataFrame()
    with duckdb.connect() as con:
        con.execute("SET TimeZone = 'UTC'")
        register_forecast_archive(con, files, model, element)
        columns = set(con.table('forecast_archive').columns)
        init_time = 'init_time' if 'init_time' in columns else None
        if model == 'ndfd' and 'forecast_hour' in columns:
            # Operational NDFD interval files store the valid time and lead.
            lead = 'TRY_CAST(forecast_hour AS DOUBLE)'
            inferred = (f"CASE WHEN isfinite({lead}) AND {lead} >= 0 "
                        f"THEN valid_time - {lead} * INTERVAL '1 hour' END")
            init_time = f'COALESCE({init_time}, {inferred})' if init_time else inferred
        if 'valid_time' not in columns or init_time is None:
            raise ValueError(f'{model} {element} lacks initialization or valid times.')
        station = 'station_id' if 'station_id' in columns else 'stid'
        if station not in columns:
            raise ValueError(f'{model} {element} lacks station IDs.')
        if has_percentiles(model, element):
            values = {QUANTILES[p]: f'"{col}"' for p, col in get_percentile_columns(element).items()
                      if col in columns}
        else:
            candidates = get_element_config(element)['model_value_candidates']
            source_model = REFS_MEMBERS[model].source if model in REFS_MEMBERS else model
            if source_model in {'hrrr', 'rrfs', 'rrfsens'} and element == 'snow6hr':
                candidates = ['verification_snow_6h']
            if model == 'ndfd' and element == 'snow6hr':
                candidates = [*candidates, 'snow_6h']
            candidates = [f'"{col}"' for col in candidates if col in columns]
            values = {'amount': f'COALESCE({", ".join([*candidates, "NULL"])})'} if candidates else {}
        if not values:
            raise ValueError(f'{model} {element} lacks its archived snowfall or QPF value.')
        select_values = ', '.join(f'{value} AS {name}' for name, value in values.items())
        window_start = 'window_start' if 'window_start' in columns else 'NULL'
        window_end = 'window_end' if 'window_end' in columns else 'NULL'
        rows = con.execute(f'''
            SELECT trim(upper(CAST("{station}" AS VARCHAR))) AS station_id,
                   {init_time} AS init_time, valid_time, {select_values},
                   {window_start} AS window_start, {window_end} AS window_end
            FROM forecast_archive WHERE valid_time BETWEEN ? AND ?
            ORDER BY init_time, valid_time, station_id
        ''', [lo, last]).df()
    if rows.empty:
        return rows
    for col in ('init_time', 'valid_time', 'window_start', 'window_end'):
        rows[col] = pd.to_datetime(rows[col], utc=True, errors='coerce').dt.tz_localize(None)
    keys = ['station_id', 'init_time', 'valid_time']
    rows = rows.dropna(subset=keys).drop_duplicates(keys, keep='last')
    for name in values:
        amount = pd.to_numeric(rows[name], errors='coerce').astype(float)
        rows[name] = amount.where(np.isfinite(amount) & amount.ge(0))
    inferred_start = rows.valid_time - interval
    start_ok = rows.window_start.isna() | rows.window_start.eq(inferred_start)
    end_ok = rows.window_end.isna() | rows.window_end.eq(rows.valid_time)
    usable = (rows.valid_time.ge(first) & inferred_start.ge(rows.init_time) & start_ok & end_ok
              & rows[list(values)].notna().any(axis=1))
    return rows.loc[usable, keys + list(values)]


def accumulate(rows, duration, interval, endpoint, tolerance):
    """Require all exact constituent periods from one run and one location."""
    if rows.empty or duration % interval:
        return pd.DataFrame()
    end = rows.loc[rows.valid_time.sub(endpoint).abs().le(tolerance)].copy()
    keys = ['station_id', 'init_time', 'valid_time']
    values = [col for col in rows if col not in keys]
    for shift in range(interval, duration, interval):
        earlier = rows.assign(valid_time=rows.valid_time + pd.Timedelta(hours=shift))
        end = end.merge(earlier, on=keys, how='inner', validate='one_to_one', suffixes=('', '_earlier'))
        for col in values:
            end[col] += end.pop(f'{col}_earlier')
    end = end.loc[end[values].notna().any(axis=1)].rename(columns={'valid_time': 'forecast_end'})
    end['forecast_start'] = end.forecast_end - pd.Timedelta(hours=duration)
    return end


def refs_member_totals(root, refs_root, element, endpoint, duration, tolerance):
    """Calculate event quantiles from the same complete member cohort at every subperiod."""
    first = endpoint - pd.Timedelta(hours=duration) - tolerance
    last = endpoint + tolerance
    totals = []
    for key in REFS_MEMBERS:
        try:
            rows = read_intervals(root, refs_root, key, element, first, last)
        except (ValueError, OSError, duckdb.Error):
            logging.getLogger(__name__).exception('Could not read %s %s for REFS event verification', key, element)
            continue
        member = accumulate(rows, duration, 6, endpoint, tolerance)
        if not member.empty:
            totals.append(member)
    if not totals:
        return pd.DataFrame()
    members = pd.concat(totals, ignore_index=True)
    lead = (members.forecast_end - members.init_time).dt.total_seconds() / 3600
    expected = sum(lead.le(member.max_source_lead - member.lag_hours).astype(int) for member in REFS_MEMBERS.values())
    keys = ['station_id', 'init_time', 'forecast_start', 'forecast_end']
    actual = members.groupby(keys).amount.transform('size')
    complete = members.loc[actual.eq(expected) & expected.gt(1)]
    if complete.empty:
        return pd.DataFrame()
    grouped = complete.groupby(keys).amount
    quantiles = grouped.quantile([int(p)/100 for p in PERCENTILES]).unstack()
    quantiles.columns = list(QUANTILES.values())
    return quantiles.assign(member_count=grouped.size()).reset_index()


def load_event_forecasts(root, refs_root, products, endpoint, duration, tolerance, ratio, percentile='50'):
    forecasts, notes = [], []
    for product, (model, elements) in products.items():
        windows = []
        quantile = any(has_percentiles(model, e) for e in elements)
        derived = elements[0].startswith('precip')
        field = 'precip' if derived else 'snow'
        native_element = f'{field}{duration}hr'
        produces_native = native_element in get_available_elements(model) or native_element in elements
        native_only = quantile and (produces_native or (model in {'nbm', 'nbm_exp'} and not derived))
        value_column = QUANTILES[percentile] if quantile else 'amount'
        for element in sorted(elements, key=lambda e: get_element_config(e)['accum_hours'], reverse=True):
            hours = get_element_config(element)['accum_hours']
            if duration % hours or (native_only and hours != duration):
                continue
            try:
                rows = read_intervals(root, refs_root, model, element,
                                      endpoint - pd.Timedelta(hours=duration) - tolerance, endpoint + tolerance)
            except (ValueError, OSError, duckdb.Error):
                logging.getLogger(__name__).exception('Could not read %s %s archive', model, element)
                notes.append(f'{product}: could not read the {element} archive.')
                continue
            totals = accumulate(rows, duration, hours, endpoint, tolerance)
            if not totals.empty:
                method = ('Archived accumulation' if hours == duration else
                          INTERVAL_SUM if quantile else 'Sum of archived intervals')
                windows.append(totals.assign(component_hours=hours, source_element=element, amount_method=method))
        if model == 'refs' and 6 < duration <= 60 and duration % 6 == 0:
            member_totals = refs_member_totals(root, refs_root, elements[0], endpoint, duration, tolerance)
            if not member_totals.empty:
                windows.insert(0, member_totals.assign(component_hours=6, source_element=elements[0],
                                                       amount_method=MEMBER_TOTALS))
        windows = [window.dropna(subset=[value_column]) for window in windows if value_column in window]
        windows = [window for window in windows if not window.empty]
        if not windows:
            selection = f' p{percentile}' if quantile else ''
            kind = 'native' if native_only else 'complete'
            notes.append(f'{product}{selection}: no {kind} {duration}-hour forecasts inside the selected tolerance.')
            continue
        totals = pd.concat(windows, ignore_index=True)
        # Prefer native or longer constituents if they provide the same run/window/location.
        keys = ['station_id', 'init_time', 'forecast_end']
        totals = totals.sort_values('component_hours', ascending=False, kind='stable').drop_duplicates(keys)
        offset = totals.forecast_end - endpoint
        totals['distance_in_time'] = offset.abs()
        totals['offset_minutes'] = offset.dt.total_seconds() / 60
        # Use one endpoint for every station in a run. On equal offsets, prefer the earlier endpoint.
        endpoints = totals.sort_values(['distance_in_time', 'forecast_end']).drop_duplicates('init_time')
        totals = totals.merge(endpoints[['init_time', 'forecast_end']], on=['init_time', 'forecast_end'])
        totals['forecast_in'] = totals[value_column] * (ratio if derived else 1)
        totals['qpf_in'] = totals[value_column] if derived else np.nan
        if derived and quantile:
            for col in QUANTILES.values():
                if col in totals:
                    totals[col] *= ratio
        totals['forecast_percentile'] = percentile if quantile else None
        totals['snow_ratio'] = ratio if derived else np.nan
        totals['assumption'] = ALL_SNOW if derived else ''
        totals['lead_hours'] = (endpoint - totals.init_time).dt.total_seconds() / 3600
        totals['actual_lead_hours'] = (totals.forecast_end - totals.init_time).dt.total_seconds() / 3600
        model_name, field = product.rsplit(' ', 1)
        label = f'{model_name} p{percentile} {field}' if quantile else product
        totals['product_source'] = product
        totals['product'] = f'{label} × {ratio:g}:1' if derived else label
        forecasts.append(totals.drop(columns=['amount', 'distance_in_time'], errors='ignore'))
    return (pd.concat(forecasts, ignore_index=True) if forecasts else pd.DataFrame()), notes


def describe_spread(cases):
    """Keep rank and position separate when only interval-percentile sums are available."""
    quantiles = cases.reindex(columns=list(QUANTILES.values()))
    positions = []
    for values, observed, method in zip(quantiles.to_numpy(dtype=float), cases.observed_in, cases.amount_method):
        rank, low, high, label = observed_percentile(values, PERCENTILES, observed)
        if method == INTERVAL_SUM and np.isfinite(rank):
            levels = np.array(PERCENTILES)[np.isfinite(values)]
            lower, upper = values[np.isfinite(values)][[0, -1]]
            relative = 'Below' if observed < lower else 'Above' if observed > upper else 'Within'
            label = f'{relative} summed p{levels[0]}–p{levels[-1]} amounts'
            rank = low = high = np.nan
        positions.append((rank, low, high, label))
    diagnostics = pd.DataFrame(positions, index=cases.index,
                               columns=['observed_percentile', 'rank_low', 'rank_high', 'spread_position'])
    return pd.concat([cases, diagnostics], axis=1)


def _xyz(latitude, longitude):
    lat, lon = np.radians(latitude), np.radians(longitude)
    return np.column_stack([np.cos(lat)*np.cos(lon), np.cos(lat)*np.sin(lon), np.sin(lat)])


def match_event_reports(reports, forecasts, metadata, radius_km, *, selected_products=None):
    """Assign one station per report from the locations usable by every selected product."""
    lat = next((c for c in ('latitude', 'lat', 'Lat') if c in metadata), None)
    lon = next((c for c in ('longitude', 'lon', 'Lon') if c in metadata), None)
    if lat is None or lon is None or 'station_id' not in metadata:
        raise ValueError('Station metadata must contain station_id and station coordinates.')
    meta = metadata[['station_id', lat, lon]].rename(columns={lat: 'forecast_latitude', lon: 'forecast_longitude'})
    meta['station_id'] = meta.station_id.astype('string').str.strip().str.upper()
    for col in ('forecast_latitude', 'forecast_longitude'):
        meta[col] = pd.to_numeric(meta[col], errors='coerce')
    meta = meta.loc[meta.forecast_latitude.between(-90, 90) & meta.forecast_longitude.between(-180, 180)]
    crosswalk = station_crosswalk(set(meta.station_id.dropna()) | set(forecasts.station_id)
                                 | set(reports.station_id))
    meta = canonical_station_metadata(meta, crosswalk).drop_duplicates('station_id')
    forecasts = forecasts.assign(archive_station_id=forecasts.station_id,
                                 station_id=forecasts.station_id.replace(crosswalk))
    forecasts = forecasts.assign(canonical=forecasts.station_id.eq(forecasts.archive_station_id))
    forecasts = forecasts.sort_values('canonical', ascending=False, kind='stable').drop_duplicates(RUN + ['station_id'])
    required = set(forecasts.product_source if selected_products is None else selected_products)
    product_counts = (forecasts.loc[forecasts.product_source.isin(required)]
                      .groupby('station_id').product_source.nunique())
    common_stations = product_counts.index[product_counts.eq(len(required))]
    meta = meta.loc[meta.station_id.isin(common_stations)].sort_values('station_id').reset_index(drop=True)
    match = reports.copy()
    match['forecast_station'] = None
    match['match_distance_km'] = np.nan
    match['match_method'] = ('No shared archived point' if meta.empty
                             else 'No shared archived point within radius') if len(required) > 1 else 'Unmatched'
    if meta.empty or match.empty:
        return match, pd.DataFrame()
    report_xyz = _xyz(match.latitude, match.longitude)
    station_xyz = _xyz(meta.forecast_latitude, meta.forecast_longitude)
    _, indexes = cKDTree(station_xyz).query(report_xyz)
    meta_index = pd.Series(meta.index, index=meta.station_id)
    ids = match.station_id.replace(crosswalk)
    # A legacy stationname occasionally holds the actual station ID.
    is_lsr = (match['ObType'].str.strip().str.upper().eq('LSR') if 'ObType' in match
              else pd.Series(False, index=match.index))
    ids = ids.mask(ids.eq(''), match.report_name.str.upper().replace(crosswalk)).mask(is_lsr)
    exact = ids.map(meta_index)
    indexes = exact.fillna(pd.Series(indexes, index=match.index)).to_numpy(dtype=int)
    distance = np.linalg.norm(report_xyz - station_xyz[indexes], axis=1)
    match['match_distance_km'] = 6371.0 * 2 * np.arcsin(np.clip(distance / 2, 0, 1))
    close = match.match_distance_km.le(radius_km)
    match.loc[close, 'forecast_station'] = meta.station_id.to_numpy()[indexes[close]]
    match.loc[close, 'match_method'] = np.where(exact[close].notna(), 'Station ID', 'Nearest archived point')
    match['reports_at_point'] = match.groupby('forecast_station').forecast_station.transform('size')
    match = match.merge(meta.rename(columns={'station_id': 'forecast_station'}), on='forecast_station', how='left')
    pairs = match.merge(forecasts.rename(columns={'station_id': 'forecast_station'}),
                        on='forecast_station', how='inner')
    pairs['error_in'] = pairs.forecast_in - pairs.observed_in
    return match, pairs


def score_event_pairs(pairs, shared):
    if pairs.empty:
        return pairs, pd.DataFrame()
    available = pairs.groupby(RUN, dropna=False).csv_row.nunique().rename('available_reports')
    if shared:
        counts = pairs.groupby('csv_row').size()
        pairs = pairs.loc[pairs.csv_row.isin(counts.index[counts.eq(len(available))])]
    if pairs.empty:
        return pairs, pd.DataFrame()
    summary = pairs.assign(abs_error=pairs.error_in.abs(), squared=pairs.error_in.pow(2)).groupby(RUN).agg(
        bias_in=('error_in', 'mean'), mae_in=('abs_error', 'mean'), rmse_in=('squared', 'mean'),
        reports=('csv_row', 'size'), target_lead_hours=('lead_hours', 'first'),
        actual_lead_hours=('actual_lead_hours', 'first'), offset_minutes=('offset_minutes', 'first'),
        assumption=('assumption', 'first'))
    summary['rmse_in'] = np.sqrt(summary.rmse_in)
    return pairs, summary.join(available).reset_index()
