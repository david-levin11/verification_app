"""Preflight date coverage from Parquet metadata and sparse experimental timestamps."""
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import re
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import streamlit as st
from config import (get_element_config, get_percentile_columns, is_probabilistic,
                    EXPERIMENTAL_MODELS, OBS_SOURCES, forecast_archive_location,
                    get_obs_filter_time_column, observation_archive_element)
from experimental_labels import extrema_element_label
from forecast_archive import refs_archive_root
from forecast_targets import NBM_MODELS, forecast_target_column
from page_controls import set_page_value
from refs_members import REFS_MEMBERS, model_label


@dataclass
class Coverage:
    model: str
    element: str
    spans: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    unknown: bool = False
    first_init: object = None
    last_init: object = None

    @property
    def label(self):
        return ('Observations' if self.model=='obs' else model_label(self.model))+' '+get_element_config(self.element)['label']


def naive(value):
    return pd.to_datetime(value, utc=True).tz_convert(None)


@lru_cache(maxsize=4096)
def footer(path, size, modified_ns):
    with pq.ParquetFile(path) as parquet:
        names=parquet.schema_arrow.names
        result={}
        for col in ['valid_time','init_time','ensemble_init_time','date','end_time','window_end','window_start']:
            if col not in names:continue
            low=[];high=[];complete=True
            for index in range(parquet.metadata.num_row_groups):
                stats=parquet.metadata.row_group(index).column(names.index(col)).statistics
                if stats is None or not stats.has_min_max:complete=False;break
                low.append(naive(stats.min));high.append(naive(stats.max))
            if complete and low:result[col]=(min(low),max(high))
        return names,result,parquet.metadata.num_rows


@lru_cache(maxsize=256)
def experimental_days(path, size, modified_ns, time_column):
    """Read just the target timestamp column so gaps inside a month stay visible."""
    with pq.ParquetFile(path) as parquet:
        days = set()
        for batch in parquet.iter_batches(columns=[time_column]):
            days.update(pc.unique(pc.cast(batch.column(0), pa.date32())).to_pylist())
    return tuple(sorted(pd.Timestamp(day) for day in days if day is not None))


def contiguous_spans(days):
    spans = []
    for day in sorted(days):
        if spans and day <= spans[-1][1] + pd.Timedelta(days=1):
            spans[-1] = spans[-1][0], day
        else:
            spans.append((day, day))
    return spans


def coverage(root, model, element, refs_root=None):
    result=Coverage(model,element)
    obs=model in OBS_SOURCES;cfg=get_element_config(element)
    archive_element = observation_archive_element(model, element) if obs else element
    member = REFS_MEMBERS.get(model)
    archive_model, archive_element = (model, archive_element) if obs else forecast_archive_location(model, element)
    source_model = member.source if member else archive_model
    sources=['wind'] if model=='refs' and element=='gust' else [element,'wind'] if element=='gust' else [archive_element]
    by_month={}
    sparse_days=set()
    for source in sources:
        folder=refs_archive_root(root,refs_root)/source if model=='refs' else Path(root)/source_model/source
        for path in sorted(folder.glob('*.parquet')):
            match=re.fullmatch(r'(\d{4}_\d{2})(?:_'+re.escape(source_model)+'_'+re.escape(source)+r')?_archive\.parquet',path.name)
            if not match:continue
            month=match[1]
            if month in by_month:continue
            try:
                stat=path.stat();names,stats,rows=footer(str(path),stat.st_size,stat.st_mtime_ns)
                if not rows:continue
                expected=(cfg['obs_value_candidates'] if obs else
                          list(get_percentile_columns(element).values()) if is_probabilistic(model,element) else cfg['model_value_candidates'])
                if model=='refs':expected=expected+['p5','p50','p95']
                if member and member.source == 'rrfsens' and 'member_id' not in names:
                    result.issues.append(f'{path.name} is missing RRFS member IDs.')
                    continue
                if member and element == 'precip6hr':
                    expected = [*expected, 'precip_accum']
                if not any(col in names for col in expected):
                    fields=[c for c in ['maxt','mint','minrh','rh','wind_speed_kt','precip6hr','precip24hr'] if c in names]
                    result.issues.append(f'{path.name} does not contain {cfg["label"].lower()} values'+
                                         (f' (contains {", ".join(fields)})' if fields else '')+'.')
                    continue
                timecol = get_obs_filter_time_column(element, model) if obs else forecast_target_column(model, element)
                if timecol not in names:
                    result.issues.append(f'{path.name} is missing its verification dates.');continue
                if timecol in stats:
                    low,high=stats[timecol]
                    if not obs and element=='maxt' and model in NBM_MODELS:
                        low=low-pd.Timedelta(days=1) if low.hour==6 else low
                        high=high-pd.Timedelta(days=1) if high.hour==6 else high
                else:
                    period=pd.Period(month.replace('_','-'),freq='M')
                    low,high=period.start_time,period.end_time
                    if model == 'urma' and element == 'maxt':
                        low -= pd.Timedelta(days=1)
                    result.unknown=True
                if model in EXPERIMENTAL_MODELS:
                    if 'init_time' not in names or 'initialization_offset_hours' not in names:
                        result.issues.append(f'{path.name} needs the experimental NDFD initialization repair.')
                        continue
                    days = experimental_days(str(path), stat.st_size, stat.st_mtime_ns, timecol)
                    if not days:
                        continue
                    sparse_days.update(days)
                by_month[month]=(low.normalize(),high.normalize())
                init=stats.get('ensemble_init_time' if model=='refs' else 'init_time')
                if init:
                    # The latest source month supplies a sensible first run for Storm Zoom.
                    lag = pd.Timedelta(hours=member.lag_hours if member else 0)
                    result.first_init=init[0] + lag
                    result.last_init=init[1] + lag
                    if member:
                        result.last_init = result.last_init.floor('6h')
            except Exception:
                result.issues.append(f'{path.name} could not be checked. Ask the archive administrator to check this file.')
                # Unreadable files cannot establish usable date coverage.
    result.spans = contiguous_spans(sparse_days) if model in EXPERIMENTAL_MODELS else sorted(by_month.values())
    if model in EXPERIMENTAL_MODELS:
        result.unknown = False
    return result


def forecast_element_choices(root, models, elements, refs_root=None):
    """Keep supported fields selectable so users can inspect archive diagnostics."""
    by_element = {
        element: [coverage(root, model, element, refs_root) for model in models]
        for element in elements
    }
    labels = {}
    for element, sources in by_element.items():
        missing = list(dict.fromkeys(model_label(source.model) for source in sources if not source.spans))
        label = get_element_config(element)['label'] if element == 'temp2m' else element
        label = extrema_element_label(label, element, models)
        labels[element] = f'{label} (no archive found for {", ".join(missing)})' if missing else label
    return by_element, labels


def latest_dates(sources):
    common=None
    present=[source for source in sources if source.spans]
    for source in present:
        intervals=source.spans
        if common is None:common=list(intervals)
        else:common=[(max(a,c),min(b,d)) for a,b in common for c,d in intervals if max(a,c)<=min(b,d)]
    if not common:
        if not present:return fallback_dates()
        common=list(present[0].spans)
    end=max(b for a,b in common)
    month_start=end.replace(day=1)
    start=min(max(a,month_start) for a,b in common if b>=month_start)
    return start.date(),end.date()


def fallback_dates():
    end=pd.Timestamp.now(tz='UTC').tz_localize(None).normalize().replace(day=1)-pd.Timedelta(days=1)
    return end.replace(day=1).date(),end.date()


def seed_dates(page, keys, defaults, signature):
    """Refresh untouched defaults when sources change; retain user-selected dates."""
    state_key=f'_archive_date_defaults_{page}'
    previous=st.session_state.get(state_key,{})
    saved=st.session_state.get(f'_page_settings_{page}',{})
    for key,value in zip(keys,defaults):
        current=st.session_state.get(key,saved.get(key))
        if current is not None and previous.get('signature')!=signature and current==previous.get(key):
            set_page_value(page,key,value)
    st.session_state[state_key]={'signature':signature,**dict(zip(keys,defaults))}


def missing_ranges(source,start,end):
    cursor=pd.Timestamp(start).normalize();finish=pd.Timestamp(end).normalize();missing=[]
    for low,high in source.spans:
        if high<cursor:continue
        if low>finish:break
        if low>cursor:missing.append((cursor,min(finish,low-pd.Timedelta(days=1))))
        cursor=max(cursor,high+pd.Timedelta(days=1))
        if cursor>finish:break
    if cursor<=finish:missing.append((cursor,finish))
    return missing


def preflight(sources,start,end,container=None):
    ui=container or st
    if start is None or end is None:
        ui.error('Choose both a start date and an end date.');return False
    if start>end:
        ui.error('Start date must be on or before end date.');return False
    allowed=True
    for source in sources:
        overlap=any(low<=pd.Timestamp(end) and high>=pd.Timestamp(start) for low,high in source.spans)
        if not source.spans:
            ui.warning(f'No usable {source.label} archive was found. Choose another model or element, or ask the archive administrator to add the data.')
            allowed=False
        elif not overlap:
            low=min(a for a,b in source.spans).date();high=max(b for a,b in source.spans).date()
            ui.warning(f'No {source.label} data for your selected dates. Available dates: {low:%b %d, %Y}–{high:%b %d, %Y}. Choose dates inside that range.')
            allowed=False
        else:
            missing=missing_ranges(source,start,end)
            if missing:
                ranges='; '.join(f'{a:%b %d, %Y}–{b:%b %d, %Y}' for a,b in missing[:4])
                ui.warning(f'{source.label}: part of your date range has no archive coverage ({ranges}'+
                           ('; additional gaps' if len(missing)>4 else '')+'). Results will use only available data.')
        if source.spans:
            ui.caption(f'{source.label}: '+f'{min(a for a,b in source.spans):%b %d, %Y}–{max(b for a,b in source.spans):%b %d, %Y} UTC.')
        if source.issues:ui.warning(source.label+': '+' '.join(source.issues[:3]))
        if source.model in REFS_MEMBERS:
            ui.caption('Date coverage is for the source files. The selected member and lag are checked when data load.')
        if source.unknown:ui.caption('Some exact dates are unavailable in the archive metadata; the month is shown as an estimate.')
    if allowed:
        common=[(pd.Timestamp(start),pd.Timestamp(end))]
        for source in sources:
            common=[(max(a,c),min(b,d)) for a,b in common for c,d in source.spans if max(a,c)<=min(b,d)]
        if not common:
            ui.warning('The selected forecasts and observations have no overlapping archive dates. Choose a different date range or model combination.')
            allowed=False
    ui.caption('Archive date coverage does not guarantee every station, forecast hour, run, or observation is available. Matching checks those when you run verification.')
    return allowed
