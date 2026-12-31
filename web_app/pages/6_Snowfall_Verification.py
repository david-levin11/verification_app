"""Verify curated event snowfall against archived point forecasts."""
from datetime import datetime, time
from hashlib import sha256
from io import BytesIO
import json
import logging
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st

from archive_paths import configured_paths
from chart_downloads import figure_png, format_count_axis, render_chart
from color_scales import color_mapping, render_colorbar, scale_controls, clipping_caption
from page_controls import PageControls
from forecast_lead_controls import shared_lead_controls, lead_mask
from time_controls import hour_select, archive_time_label
from comparison_plots import station_map_view
from config import PERCENTILES
from data_downloads import DataDownloads
from feedback_form import show_feedback
from page_help import render_page_help
from snowfall_events import (ALL_SNOW, DURATIONS, INTERVAL_SUM, QUANTILES, RUN, describe_spread,
                             event_products, has_percentiles, load_event_forecasts, match_event_reports,
                             read_event, score_event_pairs)
from station_map import _station_map
from station_metadata import read_station_metadata
from storm_visuals import map_colorbar, map_colormap


def run_label(row):
    return (f"{row['product']} | Init {archive_time_label(row.init_time, '%b %d')} | "
            f"F{row.actual_lead_hours:g} | Ends {archive_time_label(row.forecast_end, '%b %d')}")


def event_map(reports, cases, duration, product=None):
    map_cases = (cases[['csv_row', 'forecast_in', 'error_in']] if not cases.empty
                 else pd.DataFrame(columns=['csv_row', 'forecast_in', 'error_in']))
    data = reports.merge(map_cases, on='csv_row', how='left')
    errors = data.error_in.dropna()
    # Use the same standard scale as other snowfall maps (2 in per 6 h),
    # including events whose duration is not a native archive element.
    bound = 2 * duration / 6
    limits = (-bound, bound)
    if not errors.empty:
        limits = scale_controls(PageControls(f'snowfall_{duration}'), errors,
                                'snow6hr', 'error', standard=limits)
        clipping_caption(errors, limits)
    cmap, norm = color_mapping(limits, map_colormap('error'))
    data['fill_color'] = [list((np.array(cmap(norm(x))) * 255).astype(int))
                          if pd.notna(x) else [130, 140, 150, 220] for x in data.error_in]
    data['station_id'] = data.csv_row.astype(str)
    data['point_radius'] = 7
    data['tooltip_lines'] = [
        [row.report_name, f'Observed: {row.observed_in:g} in',
         *([f'Forecast: {row.forecast_in:g} in', f'Error: {row.error_in:+.2f} in',
            f'{row.forecast_station} · {row.match_distance_km:.2f} km']
           if pd.notna(row.forecast_in) else ['No forecast for this run'])]
        for row in data.itertuples()
    ]
    view = station_map_view(data)
    data['longitude'] = data.map_longitude
    colorbar_label = 'Forecast minus observed'
    if product:
        colorbar_label += f' · {product} · {ALL_SNOW.lower()}'
    png = figure_png(map_colorbar('error', limits, colorbar_label, 'in', errors)) if not errors.empty else None
    _station_map(records=json.loads(data[['station_id', 'latitude', 'longitude', 'fill_color',
        'point_radius', 'tooltip_lines']].to_json(orient='records')), metric='Snowfall error',
        selected_ids=[], initial_view=dict(latitude=float(view.latitude), longitude=float(view.longitude),
                                           zoom=float(view.zoom), pitch=0, bearing=0),
        selectable=False, colorbar_png=png, screenshot_name='snowfall-event-map',
        key='snowfall_event_map', default=None)
    if png:
        render_colorbar(png, 'snowfall error colorbar')



def render_site_spread(pairs, products, event_start, event_end, duration, downloads):
    st.subheader('Forecast spread by lead time')
    st.caption('Select a report to see all available forecasts at its matched location.')
    reports_by_row = pairs.drop_duplicates('csv_row').set_index('csv_row').report_name
    report = st.selectbox('Snowfall report', sorted(reports_by_row.index),
                          format_func=lambda row: f'{reports_by_row[row]} (row {row})')
    history = pairs.loc[pairs.csv_row.eq(report)].sort_values('actual_lead_hours')
    history = describe_spread(history)
    history.loc[history.forecast_percentile.isna(), 'spread_position'] = pd.NA
    history = history.assign(observed_start_utc=event_start, observed_end_utc=event_end,
                             forecast_duration_hours=duration)

    fig, axes = plt.subplots(len(products), figsize=(10, 2.7*len(products) + 0.8),
                             sharex=True, sharey=True, squeeze=False, layout='constrained')
    palette = plt.get_cmap('viridis')(np.linspace(0.12, 0.88, len(QUANTILES)))
    observed = history.observed_in.iloc[0]
    for product, ax in zip(products, axes.flat, strict=True):
        part = history.loc[history.product_source.eq(product)]
        ax.axhline(observed, color='black', linestyle='--', label=f'Observed ({observed:g} in)')
        title = product
        if part.empty:
            ax.text(0.5, 0.5, 'No matched forecasts', ha='center', va='center', transform=ax.transAxes)
        elif part.forecast_percentile.notna().any():
            proxy = part.amount_method.eq(INTERVAL_SUM)
            for (level, col), color in zip(QUANTILES.items(), palette, strict=True):
                if col not in part or part[col].isna().all():
                    continue
                ax.plot(part.actual_lead_hours, part[col].where(~proxy), 'o-', color=color, label=f'p{level}')
                if proxy.any():
                    ax.scatter(part.actual_lead_hours[proxy], part.loc[proxy, col], marker='x', color=color)
            if proxy.any():
                title += ' · × marks sums of interval percentiles'
        else:
            ax.plot(part.actual_lead_hours, part.forecast_in, 'o-', color='#0072B2', label='Forecast')
        if not part.empty and part.assumption.iloc[0]:
            title += f'\nQPF × {part.snow_ratio.iloc[0]:g}:1 · {ALL_SNOW}'
        ax.set_title(title, loc='left', fontsize=10)
        ax.set_ylabel('Snowfall (in)')
        ax.grid(alpha=0.25)
        ax.legend(ncol=4, fontsize=8)
    axes[-1, 0].set_xlabel('Forecast projection at accumulation end (hours)')
    fig.suptitle(f'{reports_by_row[report]} · {history.forecast_station.iloc[0]} · {duration} h forecasts',
                 fontsize=12)
    render_chart(fig, 'snowfall-spread-by-lead')
    downloads.add(history, 'Snowfall spread by lead')

st.title('Snowfall Event Verification')
render_page_help('snowfall')
lead_selection = shared_lead_controls(PageControls('snowfall').sidebar, 'snowfall')
st.sidebar.caption('For snowfall, the range applies to the complete accumulation’s actual ending lead, not its component forecasts.')
show_feedback('Snowfall Event Verification')
st.caption('Verify QC-reviewed snowfall totals in inches. All event and forecast times are UTC.')
paths = configured_paths()
archive = Path(paths['snowfall_events_root'])
archive_files = {p.relative_to(archive).as_posix(): p for p in sorted(archive.rglob('*.csv')) if p.is_file()}
options = ['Upload a CSV', 'Choose from archive'] if archive_files else ['Upload a CSV']
source = st.radio('Snowfall observations', options, index=len(options)-1, horizontal=True)
if source == 'Choose from archive':
    filename = st.selectbox('Event file', list(archive_files), index=len(archive_files)-1)
    try:
        payload = archive_files[filename].read_bytes()
    except OSError:
        logging.getLogger(__name__).exception('Could not open the snowfall event CSV')
        st.error('Could not open the event CSV.')
        st.stop()
else:
    uploaded = st.file_uploader('QC-reviewed snowfall CSV', type=['csv'])
    if uploaded is None:
        st.stop()
    filename, payload = uploaded.name, uploaded.getvalue()

digest = sha256(payload).hexdigest()[:16]
event_key = f'{digest}_{filename}'
try:
    reports, dates = read_event(BytesIO(payload), Path(filename).name)
except (ValueError, UnicodeError, pd.errors.ParserError) as exc:
    st.error(str(exc))
    st.stop()

first, last = dates or (None, None)
# Preserve known non-hourly observation windows exactly rather than silently
# changing the period represented by the snowfall reports.
off_hour = dates and any(stamp != stamp.floor('h') for stamp in dates)
use_exact = False
if off_hour:
    st.caption(f'CSV observation window: {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} UTC.')
    use_exact = st.checkbox('Use exact CSV event window', value=True, key=f'exact_window_{event_key}',
                            help='Uncheck to choose a different window using whole UTC hours.')
if use_exact:
    event_start, event_end = first, last
else:
    # Round outward only for the defaults of a manually selected window.
    first_hour = first.floor('h') if first is not None else None
    last_hour = last.ceil('h') if last is not None else None
    start_col, end_col = st.columns(2)
    start_day = start_col.date_input('Observed event start date (UTC)', first_hour.date() if first_hour is not None else None,
                                     key=f'start_day_{event_key}')
    start_time = hour_select(start_col, 'Start time (UTC)', first_hour.time() if first_hour is not None else time(),
                             key=f'start_hour_{event_key}')
    end_day = end_col.date_input('Observed event end date (UTC)', last_hour.date() if last_hour is not None else None,
                                 key=f'end_day_{event_key}')
    end_time = hour_select(end_col, 'End time (UTC)', last_hour.time() if last_hour is not None else time(),
                           key=f'end_hour_{event_key}')
    event_start = pd.Timestamp(datetime.combine(start_day, start_time)) if start_day is not None else None
    event_end = pd.Timestamp(datetime.combine(end_day, end_time)) if end_day is not None else None
    if off_hour:
        st.caption('The manually selected window may differ from the CSV observation period.')

valid = reports.loc[reports.issue.eq('')]
st.write(f'{len(valid):,} usable reports out of {len(reports):,} · '
         f'{valid.observed_in.eq(0).sum():,} reports of zero snowfall')
with st.expander('Preview reports'):
    preview = ['csv_row', 'report_name', 'latitude', 'longitude', 'observed_in', 'issue']
    context = ['ObType', 'datetime', 'station_id', 'network_name', 'site_type']
    st.dataframe(reports[preview + [c for c in context if c in reports]], hide_index=True)
    excluded = st.multiselect('Exclude reports by CSV row', valid.csv_row.tolist(),
                              format_func=lambda row: f'{row} — {reports.loc[reports.csv_row.eq(row), "report_name"].iat[0]}',
                              key=f'exclusions_{event_key}')
valid = valid.loc[~valid.csv_row.isin(excluded)]

if event_start is None or event_end is None:
    st.info('Enter the UTC event window for this CSV.')
    st.stop()
if event_end <= event_start:
    st.error('The event end must be after the start.')
    st.stop()
event_hours = (event_end - event_start).total_seconds() / 3600
durations = list(DURATIONS)
if event_hours % 6 == 0:
    durations = sorted(set([*durations, int(event_hours)]))
default_duration = min(durations, key=lambda hours: (abs(hours-event_hours), hours))
duration = st.selectbox('Forecast accumulation (hours)', durations, index=durations.index(default_duration),
                        key=f'duration_{event_key}_{event_hours:g}')
if event_hours != duration:
    st.info(f'Observed totals cover {event_hours:g} hours. The selected forecast accumulation covers {duration} hours.')
left, right = st.columns(2)
tolerance = left.number_input('Valid-time tolerance (minutes)', min_value=0, max_value=360, value=0,
                              help='Allow the closest complete forecast window to end within this many minutes of the event end.')
radius = right.number_input('Maximum report match distance (km)', min_value=0.1, value=5.0, step=1.0)
products = event_products(paths['archive_root'], paths['refs_root'])
if not products:
    st.warning('No archived snowfall or QPF fields were found.')
    st.stop()
defaults = [name for name in products if name in ('NDFD snowfall', 'NBM snowfall')]
chosen = st.multiselect('Forecast products', list(products), default=defaults or [next(iter(products))])
derived = any(products[name][1][0].startswith('precip') for name in chosen)
ratio = st.number_input('Snow-to-liquid ratio (snow per 1 inch liquid)', min_value=0.1, value=10.0,
                        step=1.0) if derived else 10.0
if derived:
    st.caption(f'QPF × {ratio:g}:1 · {ALL_SNOW}.')
quantile_products = any(any(has_percentiles(model, element) for element in elements)
                        for model, elements in (products[name] for name in chosen))
percentile = '50'
if quantile_products:
    percentile = st.selectbox('Forecast percentile for scores', PERCENTILES, index=PERCENTILES.index('50'),
                              format_func=lambda level: f'p{level}')
    st.caption('The selected percentile drives the scores and error map. Run detail shows the available spread.')
    if any(products[name][0] in {'nbm', 'nbm_exp'} and products[name][1][0].startswith('snow')
           for name in chosen):
        st.caption('NBM snowfall uses only native percentiles for the selected duration.')
if valid.empty:
    st.warning('Select at least one usable snowfall report.')
    st.stop()

params = (event_key, event_start, event_end, duration, tolerance, radius, tuple(chosen), ratio, percentile, tuple(excluded), lead_selection.bounds, lead_selection.include_lower)
if st.button('Run snowfall verification', type='primary', disabled=not chosen or not lead_selection.valid):
    with st.spinner('Reading forecast windows and matching reports…'):
        forecasts, notes = load_event_forecasts(paths['archive_root'], paths['refs_root'],
                                                {name: products[name] for name in chosen}, event_end,
                                                duration, pd.Timedelta(minutes=tolerance), ratio, percentile)
        if not forecasts.empty and lead_selection.bounds is not None:
            complete_products = set(forecasts.product_source)
            forecasts = forecasts.loc[lead_mask(forecasts.actual_lead_hours, lead_selection.bounds,
                                                lead_selection.include_lower)].copy()
            excluded_products = complete_products - set(forecasts.product_source)
            for product in sorted(excluded_products):
                notes.append(f'{product}: no complete snowfall forecasts fall within the selected forecast projection range.')
        matched, pairs = pd.DataFrame(), pd.DataFrame()
        if not forecasts.empty:
            try:
                metadata = read_station_metadata(paths['metadata_path'])
                matched, pairs = match_event_reports(valid, forecasts, metadata, radius, selected_products=chosen)
            except (ValueError, OSError):
                logging.getLogger(__name__).exception('Could not load snowfall station metadata or match reports')
                notes.append('Could not match reports. Check the configured station metadata and its coordinates.')
        st.session_state['snowfall_event_results'] = (params, matched, pairs, notes)
result = st.session_state.get('snowfall_event_results')
if not result or result[0] != params:
    st.stop()

_, matched, pairs, notes = result
downloads = DataDownloads('snowfall_event')
downloads.add(reports, 'Imported snowfall reports')
for note in notes:
    st.warning(note)
if not matched.empty:
    downloads.add(matched, 'Report matches')
    n_matched = matched.forecast_station.notna().sum()
    location = 'a forecast point shared by all selected products' if len(chosen) > 1 else 'an archived forecast point'
    st.write(f'{n_matched:,} of {len(matched):,} selected reports matched {location} within {radius:g} km.')
    collisions = matched.reports_at_point.gt(1).sum() if 'reports_at_point' in matched else 0
    if collisions:
        st.caption(f'{collisions:,} reports share an archived location. Review Report matches or exclude rows in the preview.')
if pairs.empty:
    if len(chosen) > 1:
        st.warning('No reports matched a forecast point within the radius with data from every selected product.')
    else:
        st.warning('No forecast and observation pairs were found for these settings.')
    event_map(matched if not matched.empty else valid, pairs, duration)
    downloads.stop()

st.subheader('Forecast trends')
st.caption('Each report uses the same forecast location for every selected product. '
           'Trends include runs with at least one matched report.')
sample = st.radio('Reports used for scores', ['Shared across all runs', 'All available per run'], horizontal=True)
scored, scores = score_event_pairs(pairs, shared=sample == 'Shared across all runs')
if scores.empty:
    st.warning('No reports are shared across every run. Select all available per run to see individual results.')
    downloads.add(pairs, 'Available snowfall pairs')
    render_site_spread(pairs, chosen, event_start, event_end, duration, downloads)
    downloads.stop()

for data in (scored, scores):
    data['observed_start_utc'] = event_start
    data['observed_end_utc'] = event_end
    data['forecast_duration_hours'] = duration
    data['sample'] = sample
metric_labels = {'bias_in': 'Bias', 'mae_in': 'MAE', 'rmse_in': 'RMSE'}
metric = st.selectbox('Trend statistic', list(metric_labels), index=1, format_func=metric_labels.__getitem__)
fig, (ax, counts) = plt.subplots(2, 1, sharex=True, height_ratios=[3, 1],
                                 figsize=(10, 5), layout='constrained')
for product, run in scores.groupby('product', sort=False):
    run = run.sort_values('actual_lead_hours')
    line, = ax.plot(run.actual_lead_hours, run[metric], marker='o', label=product)
    counts.plot(run.actual_lead_hours, run.reports, 'o-', color=line.get_color(), markersize=3)
if metric == 'bias_in':
    ax.axhline(0, color='0.4', linewidth=1)
ax.set_ylabel(f'{metric_labels[metric]} (in)')
ax.grid(alpha=0.25)
ax.legend()
format_count_axis(counts, 'Reports')
counts.set_xlabel('Forecast projection at accumulation end (hours)')
figure_note = f'{event_start:%Y-%m-%d %H:%M} to {event_end:%Y-%m-%d %H:%M} UTC · {duration} h forecasts'
if derived:
    figure_note += '\n' + ALL_SNOW + ' for QPF-derived snowfall'
ax.set_title(figure_note, fontsize=10)
render_chart(fig, 'snowfall-forecast-trends')

st.dataframe(scores.drop(columns=['target_lead_hours']), hide_index=True)
st.subheader('Run detail')
selection = st.selectbox('Forecast run', list(scores.index), format_func=lambda idx: run_label(scores.loc[idx]))
run = scores.loc[selection]
selected = scored.loc[scored[RUN].eq(run[RUN]).all(axis=1)]
st.caption(f'Forecast window {run.forecast_start:%b %d %H:%M}Z to {run.forecast_end:%b %d %H:%M}Z · '
           f'End offset {run.offset_minutes:+g} min · {run.reports:,} scored reports. '
           'Gray markers have no scored pair for this run.')
if run.assumption:
    st.caption(run.assumption + '.')
event_map(matched, selected, duration, run["product"] if run.assumption else None)
details = ['csv_row', 'report_name', 'forecast_station', 'match_distance_km',
           'observed_in', 'forecast_in', 'error_in', 'source_element', 'amount_method']
if selected.forecast_percentile.notna().any():
    selected = describe_spread(selected)
    spread_columns = [col for col in QUANTILES.values() if col in selected and selected[col].notna().any()]
    details = [*details, *spread_columns, 'spread_position']
    if 'member_count' in selected and selected.member_count.notna().any():
        details.append('member_count')
    if selected.amount_method.eq(INTERVAL_SUM).any():
        st.caption('Summed interval percentiles describe reference amounts. Event percentile ranks are unavailable for these rows.')
st.dataframe(selected[details], hide_index=True)

render_site_spread(pairs, chosen, event_start, event_end, duration, downloads)
downloads.add(scores, 'Snowfall run scores')
downloads.add(scored, 'Scored snowfall pairs')
downloads.add(selected, 'Selected snowfall run')
downloads.render()
