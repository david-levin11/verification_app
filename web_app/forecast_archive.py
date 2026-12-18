"""Read-only adapters for deterministic RRFS and derived REFS archives."""
from pathlib import Path
from archive_paths import configured_paths
import pandas as pd
import pyarrow.parquet as pq
from config import EXPERIMENTAL_MODELS, get_percentile_columns
from refs_members import REFS_MEMBERS

REFS_VARIABLES = {'wind':'wind_speed_kt', 'gust':'wind_gust_kt', 'rh':'rh', 'precip6hr':'precip_6h',
                  'temp2m':'temp_2m_f', 'snow6hr':'snow_6h'}
ENSEMBLE_COLUMNS = ['_forecast_model','ensemble_init_time','ensemble_forecast_hour',
    'value_column','n_expected','n_available','complete','ensemble_eligible',
    'statistics_config','probability_operator','require_complete','quantile_method',
    'weighting','mean','spread']


def refs_archive_root(root, refs_root=None):
    return Path(refs_root).expanduser() if refs_root else Path(root).expanduser().parent/'derived'/'refs'


def refs_root_control(ui, root, enabled):
    if not enabled:return None
    return configured_paths()['refs_root']


def register_forecast_archive(connection, files, model, element):
    """Normalize before applying date/lead filters, preserving cumulative endpoints."""
    member = REFS_MEMBERS.get(model)
    source_model = member.source if member else model
    interval_model = (element in {'precip6hr', 'snow6hr'}
                      and source_model in {'rrfs', 'rrfsens', 'hrrr'})
    if source_model == 'rrfsens' and not member:
        raise ValueError('Choose one REFS perturbation before reading the RRFS ensemble archive.')
    connection.from_parquet(files, union_by_name=True,filename=interval_model).create_view('raw_forecast_archive', replace=True)
    columns=connection.table('raw_forecast_archive').columns
    archive = 'raw_forecast_archive'
    if member and member.source == 'rrfsens':
        if 'member_id' not in columns:
            raise ValueError('RRFS perturbation archive lacks member_id')
        # Member IDs come from the fixed REFS recipe. Filter before deriving accumulations.
        archive = 'selected_forecast_archive'
        connection.sql(f"SELECT * FROM raw_forecast_archive WHERE member_id = '{member.member_id}'"
                       ).create_view(archive, replace=True)
    source = f'SELECT * FROM {archive}'
    if model == 'urma' and element in {'maxt', 'mint'} and 'coverage_ok' in columns:
        source += ' WHERE coverage_ok IS TRUE'
    if model in EXPERIMENTAL_MODELS:
        required = {'init_time', 'forecast_hour', 'initialization_offset_hours'}
        if element == 'precip6hr':
            required.update({'window_start', 'window_end'})
        if missing := required.difference(columns):
            raise ValueError(f"Experimental NDFD lacks {', '.join(sorted(missing))}. Check the importer and initialization repair.")
        invalid = connection.sql('''SELECT 1 FROM raw_forecast_archive
                                    WHERE initialization_offset_hours IS DISTINCT FROM 72 LIMIT 1''').fetchone()
        if invalid:
            raise ValueError('Experimental NDFD contains rows that need the 72-hour initialization repair.')
        if element == 'precip6hr':
            source += " WHERE window_end = valid_time AND window_end - window_start = INTERVAL '6 hours'"
    elif model=='refs':
        required=['ensemble_init_time','ensemble_forecast_hour','value_column','n_expected','n_available','complete']
        missing=[c for c in required if c not in columns]
        if missing:raise ValueError(f'REFS archive lacks {", ".join(missing)}')
        variable=REFS_VARIABLES[element]
        eligible='(COALESCE(complete, false) AND n_expected > 0 AND n_available = n_expected)'
        excluded=[c for c in ['init_time','forecast_hour'] if c in columns]
        star='*'+(' EXCLUDE ('+', '.join(excluded)+')' if excluded else '')
        extra=[f'ensemble_init_time AS init_time', 'ensemble_forecast_hour AS forecast_hour',
               "'refs' AS _forecast_model", f'{eligible} AS ensemble_eligible']
        # Mask every statistic on incomplete rows, retaining counts for diagnostics.
        statistics=[c for c in columns if c in ['mean','spread'] or c.startswith('prob_')]
        if statistics:
            star+=' REPLACE ('+', '.join(f'CASE WHEN {eligible} THEN "{c}" ELSE NULL END AS "{c}"' for c in statistics)+')'
        for level, canonical in get_percentile_columns(element).items():
            value=f'"p{level}"' if f'p{level}' in columns else 'NULL'
            extra.append(f'CASE WHEN {eligible} THEN {value} ELSE NULL END AS "{canonical}"')
        source=f"SELECT {star}, {', '.join(extra)} FROM raw_forecast_archive WHERE value_column = '{variable}'"
    elif interval_model:
        # Inspect per-file schemas: a union's NULL column cannot tell an old file
        # from a genuinely missing interval in a newer file.
        stem = 'snow' if element == 'snow6hr' else 'precip'
        total = f'{stem}_accum'
        output_column = f'verification_{stem}_6h'
        choices=[]
        cumulative=False
        for path in files:
            schema=pq.read_schema(path).names
            interval=next((c for c in [f'{stem}_6h', f'{stem}_accum_6hr', element] if c in schema),None)
            if interval is None and total not in schema:
                raise ValueError(f'{model.upper()} lacks a six-hour {stem} field or cumulative endpoints in {path}')
            cumulative |= interval is None
            literal="'"+str(path).replace("'","''")+"'"
            value=f'current."{interval}"' if interval else f"""CASE
                WHEN current.valid_time-current.init_time = INTERVAL '6 hours' THEN current.{total}
                WHEN current.valid_time-current.init_time > INTERVAL '6 hours'
                     AND previous.{total} IS NOT NULL AND current.{total} IS NOT NULL
                THEN greatest(current.{total}-previous.{total},0)
                ELSE NULL END"""
            choices.append(f'WHEN current.filename = {literal} THEN {value}')
        value='CASE '+ ' '.join(choices)+' ELSE NULL END'
        if cumulative:
            # Keep the last occurrence before joining exact 6 h endpoints.
            source=f"""WITH numbered AS (SELECT *, row_number() OVER () AS _archive_order FROM {archive}),
                totals AS (SELECT * EXCLUDE (_archive_order) FROM numbered QUALIFY
                    row_number() OVER (PARTITION BY station_id,init_time,valid_time ORDER BY _archive_order DESC)=1)
                SELECT current.*, {value} AS {output_column}
                FROM totals current LEFT JOIN totals previous
                ON current.station_id=previous.station_id AND current.init_time=previous.init_time
                AND previous.valid_time=current.valid_time-INTERVAL '6 hours' """
        else:
            source=f'SELECT current.*, {value} AS {output_column} FROM {archive} current'
    if member:
        if not {'init_time', 'valid_time'}.issubset(columns):
            raise ValueError('REFS member archive lacks source init_time or valid_time')
        lead = 'forecast_hour' if 'forecast_hour' in columns else 'epoch(valid_time - init_time) / 3600.0'
        lag = member.lag_hours
        cycle = f"(init_time + INTERVAL '{lag} hours')"
        minimum = lag + (6 if element == 'precip6hr' else 0)
        excludes = ['init_time'] + (['forecast_hour'] if 'forecast_hour' in columns else [])
        source = f"""WITH member_source AS ({source})
            SELECT * EXCLUDE ({', '.join(excludes)}),
                   init_time AS source_init_time, ({lead}) AS source_forecast_hour,
                   {cycle} AS init_time, ({lead}) - {lag} AS forecast_hour,
                   '{member.key}' AS refs_member_id, {lag} AS member_lag_hours
            FROM member_source
            WHERE ({lead}) BETWEEN {minimum} AND {member.max_source_lead}
              AND ({lead}) - {lag} <= 60 AND (({lead}) - {lag}) % 3 = 0
              AND ({lead}) = epoch(valid_time - init_time) / 3600.0
              AND date_trunc('hour', {cycle}) = {cycle}
              AND extract(hour FROM {cycle}) % 6 = 0
        """
    connection.sql(source).create_view('forecast_archive',replace=True)


def archive_diagnostics(frame, model):
    if model!='refs' or frame.empty:return []
    excluded=int((~frame.ensemble_eligible.fillna(False)).sum())
    messages=[f'REFS: {excluded:,} of {len(frame):,} loaded rows excluded for incomplete/invalid ensembles. '
              'Completeness uses each row’s n_available/n_expected; scheduled member departures are allowed.']
    recipes=frame.statistics_config.dropna().unique() if 'statistics_config' in frame else []
    if len(recipes)>1:messages.append('REFS: multiple statistics recipes in the selected period; retain recipe/member counts when interpreting scores.')
    return messages


def probability_description(include_refs=True):
    if not include_refs:
        return ('Probabilities use shared quantile interpolation, tied-value handling and tail assumptions. '
                'All-equal quantiles are approximated as a point mass.')
    return ('REFS uses archived member probabilities when the threshold and strict operator match; '
            'other events use quantile interpolation with tied-value and tail assumptions. '
            'Missing configured member probabilities remain missing. REFS completeness is relative to each lead’s expected members.')
