"""Rank available models for one field and forecast lead range."""

from aprfc_mask import MASK_SOURCES, mask_caption, mask_columns, mask_summary, mask_control, STATION_MASK_SOURCE
from aprfc_observations import APRFC_PROVENANCE_COLUMNS, aprfc_match_caption, aprfc_qc_summary, observation_source_label
from pathlib import Path

import pandas as pd
import streamlit as st

from archive_availability import coverage, latest_dates, preflight, seed_dates
from archive_paths import configured_paths
from chart_downloads import render_chart
from config import (MODELS, PERCENTILES, get_available_elements, get_available_obs_sources,
                    get_element_config, get_pairing_method, is_probabilistic)
from data_downloads import DataDownloads
from feedback_form import show_feedback
from forecast_archive import probability_description, refs_root_control
from page_controls import PageControls
from refs_members import MEMBER_CYCLE_CAPTION, REFS_MEMBERS, model_label
from scorecard import SCORECARD_METRICS, build_scorecards, load_scorecard_cases, plot_scorecard
from station_metadata import normalize_station_metadata, network_elevation_controls
from station_selection import parse_station_ids, selected_station_ids


ui = PageControls('scorecard')
downloads = DataDownloads('scorecard')
st.title('Verification Scorecard')
st.caption('Compare models for one element, verification period, and forecast lead range.')

paths = configured_paths()
model_fields = {model: get_available_elements(model) for model in MODELS if model != 'urma'}
fields = list(dict.fromkeys(field for available in model_fields.values() for field in available))
element = ui.sidebar.selectbox('Element', fields, format_func=lambda field: get_element_config(field)['label'])
cfg = get_element_config(element)
obs = ui.sidebar.selectbox('Verification source', get_available_obs_sources(element), format_func=observation_source_label)
obs = mask_control(ui.sidebar, obs, element)
include_members = ui.sidebar.checkbox('Include individual REFS members')
supported = [model for model, available in model_fields.items()
             if element in available and (include_members or model not in REFS_MEMBERS)]
refs_root = refs_root_control(ui.sidebar, paths['archive_root'], 'refs' in supported)
forecasts = {model: coverage(paths['archive_root'], model, element, refs_root) for model in supported}
observations = coverage(paths['archive_root'], obs, element, refs_root)
default_start, default_end = latest_dates([
    observations, *(source for source in forecasts.values() if source.spans)
])
seed_dates('scorecard', ['scorecard_start', 'scorecard_end'], [default_start, default_end],
           (element, obs, paths['archive_root'], refs_root))
left, right = ui.columns(2)
start = left.date_input('Verification start date (UTC)', default_start, key='start')
end = right.date_input('Verification end date (UTC)', default_end, key='end')
valid_dates = preflight([observations], start, end)
available = [model for model, source in forecasts.items()
             if any(low.date() <= end and start <= high.date() for low, high in source.spans)]
models = ui.multiselect('Models with archive coverage in this period', available,
                       default=[model for model in available if model not in REFS_MEMBERS],
                       format_func=model_label, key=f'models_{element}')
if any(model in REFS_MEMBERS for model in models):
    st.caption(MEMBER_CYCLE_CAPTION + ' The scorecard CSV includes the original source lead range.')
if not available:
    st.info('No model archive overlaps the selected period for this element.')
if ui.sidebar.checkbox('Use all archived forecast leads', value=True):
    lead_range = None
else:
    low = ui.sidebar.number_input('Minimum forecast lead (hours)', min_value=0, value=0)
    high = ui.sidebar.number_input('Maximum forecast lead (hours)', min_value=0, value=72)
    lead_range = (low, high)
    if low > high:
        st.error('Maximum forecast lead must be at least the minimum.')

threshold = ui.sidebar.number_input(f'Event threshold ({cfg["units"]})',
                                    value=float(cfg['default_threshold']), key=f'threshold_{element}')
operators = ['>=', '>', '<=', '<']
operator = ui.sidebar.selectbox('Event direction', operators,
                                index=operators.index(cfg.get('threshold_operator', '>=')),
                                key=f'operator_{element}')
minutes = (0 if obs in {'urma', 'aprfc'} or get_pairing_method(element) == 'date' else
           ui.sidebar.number_input('Observation tolerance (minutes)', 0, 180, 60, step=5))
if obs == 'aprfc':
    st.sidebar.caption(aprfc_match_caption(element))
percentile = '50'
if any(is_probabilistic(model, element) for model in models):
    percentile = ui.sidebar.selectbox('Point forecast percentile', PERCENTILES, index=PERCENTILES.index('50'))
    st.sidebar.caption('The percentile supplies a single forecast value for the point scorecard. '
                       'The probability scorecard uses event probabilities.')
sample_mode = ui.radio('Verification sample', ['Shared cases', 'Each model’s available cases'],
                       horizontal=True)
if sample_mode == 'Shared cases' and sum(model in REFS_MEMBERS for model in models) > 1:
    st.caption('Selected REFS members also share the same REFS cycles on the point scorecard.')
scope = ui.radio('Stations', ['Filtered metadata stations', 'Verification Overview selections', 'Enter station IDs'],
                 horizontal=True)
metadata = pd.DataFrame()
path = Path(paths['metadata_path'])
if path.is_file():
    try:
        metadata = normalize_station_metadata(
            pd.read_parquet(path) if path.suffix.lower() == '.parquet' else pd.read_csv(path))
    except (OSError, ValueError) as exc:
        downloads.add_json({'details': str(exc)}, name='Station metadata error')
if scope == 'Filtered metadata stations':
    filtered = metadata
    with st.expander('Station filters'):
        if 'wfo_best' in filtered:
            options = ['All'] + sorted(filtered.wfo_best.dropna().unique())
            wfo = ui.selectbox('WFO', options)
            if wfo != 'All':
                filtered = filtered[filtered.wfo_best.eq(wfo)]
        filtered = network_elevation_controls(filtered, ui, 'scorecard')
    stations = filtered.station_id.dropna().unique().tolist() if 'station_id' in filtered else []
    if not stations:
        st.info('Choose Verification Overview selections or enter station IDs to run without station metadata.')
elif scope == 'Verification Overview selections':
    stations = selected_station_ids()
else:
    stations = parse_station_ids(ui.text_input('Station IDs (comma-separated)', 'PAJN'))

st.caption(f'{len(stations):,} station IDs requested.')
context = dict(models=models, obs=obs, element=element, start=start, end=end, stations=stations,
               lead_range=lead_range, percentile=percentile, tolerance=f'{minutes}min',
               archive_root=paths['archive_root'], refs_root=refs_root)
show_feedback('Verification Scorecard', context)
if st.button('Build scorecard', type='primary', disabled=not (
        valid_dates and models and stations and (lead_range is None or low <= high))):
    with st.spinner('Pairing forecasts and observations across the selected models…'):
        frames, messages = load_scorecard_cases(**context, metadata=metadata)
        st.session_state.scorecard_run = (context, frames, messages)

run = st.session_state.get('scorecard_run')
if run is None:
    downloads.stop()
saved, frames, messages = run
if context != saved:
    st.info('These results use the last completed request. Build the scorecard again to apply your changes.')
if messages:
    downloads.add_json(messages, name='Model archive diagnostics')
if saved['obs'] == 'aprfc':
    st.caption(aprfc_match_caption(saved['element']))
    if messages:
        for name, message in messages.items():
            if (qc_summary := aprfc_qc_summary(message)):
                st.caption(f'{model_label(name)}: {qc_summary}')
if saved['obs'] in MASK_SOURCES:
    st.caption(mask_caption(saved['obs']))
    for name, message in messages.items():
        if (summary := mask_summary(message)):
            st.caption(f'{model_label(name)}: {summary}')
if not frames:
    st.warning('No selected model produced matched forecast and observation cases for this request.')
    downloads.stop()
missing = [model_label(model) for model in saved['models'] if model not in frames]
if missing:
    st.info(f'No matched cases for {", ".join(missing)}. See Model archive diagnostics in Downloads.')
if saved['element'] != element:
    st.info('Select the completed run’s element or build a new scorecard to apply an event threshold.')
    downloads.stop()
if saved['obs'] in MASK_SOURCES:
    columns = ['station_id','init_time','valid_time','forecast_hour','model_value','obs_value',
               'obs_valid_time','obs_station_id','obs_window_start','obs_window_end',*mask_columns(saved['obs'])]
    downloads.add(pd.concat([frame.loc[:, frame.columns.intersection(columns)].assign(model=name)
                             for name,frame in frames.items()], ignore_index=True),
                  name='APRFC-masked OBS available matched cases')
if saved['obs'] == 'aprfc' and element == 'precip24hr':
    # These are available matched cases before the user chooses shared or
    # model-specific score samples, so retain that distinction in the CSV name.
    columns = ['station_id', 'init_time', 'valid_time', 'forecast_hour', 'model_value',
               'obs_value', 'obs_station_id', 'obs_window_start', 'obs_window_end', *APRFC_PROVENANCE_COLUMNS]
    downloads.add(pd.concat([frame.loc[:, frame.columns.intersection(columns)].assign(model=name)
                             for name, frame in frames.items()], ignore_index=True),
                  name='APRFC 24-hour available matched cases')
shared = sample_mode == 'Shared cases'
point, probability = build_scorecards(frames, element, threshold, operator, saved['percentile'], shared)
low_high = 'All archived leads' if saved['lead_range'] is None else f'{saved["lead_range"][0]}–{saved["lead_range"][1]} h leads'
subtitle = (f'{cfg["label"]}  ·  {saved["start"]:%Y-%m-%d} to {saved["end"]:%Y-%m-%d} UTC  ·  {low_high}\n'
            f'Event {operator} {threshold:g} {cfg["units"]}  ·  {sample_mode}')
if saved['obs'] in MASK_SOURCES:
    subtitle += ('  ·  OBS with APRFC QC station filter' if saved['obs'] == STATION_MASK_SOURCE
                 else '  ·  OBS with APRFC QC window mask')
elif saved['obs'] == 'aprfc':
    subtitle += '  ·  APRFC QC gauges'
if point.n.any():
    render_chart(plot_scorecard(point, SCORECARD_METRICS, 'Point forecast scorecard', 'n',
                                subtitle), 'Point forecast scorecard')
elif any(frame.model_value.notna().any() for frame in frames.values()):
    st.warning('There are no station, valid-time, and observation cases shared by every model. '
               'Select a smaller set of models or use each model’s available cases.')
else:
    st.info('No matched point forecasts are available for the selected percentile.')
st.caption('Each row shows the forecast–observation pair count and actual lead range. Shared cases use the '
           'same stations, valid times, and matched reports. Each model contributes all its selected '
           'leads at those targets, so counts and lead coverage can differ. Bias is best near 0 and '
           'frequency bias near 1. Frequency bias is forecast events divided by observed events.')
downloads.add(point.assign(sample=sample_mode, threshold=threshold, operator=operator,
                           start=saved['start'], end=saved['end'], element=element, observation_source=saved['obs']), name='Point forecast scorecard')
if not probability.empty:
    if probability.n_prob.any():
        render_chart(plot_scorecard(probability, ['brier_score', 'reliability_error', 'probability_bias_pp'],
                                    'Event probability scorecard', 'n_prob',
                                    subtitle), 'Event probability scorecard')
        st.caption('Probability scores use their own matched sample from models with usable probabilities. '
                   'Reliability error measures calibration in 10% probability bins. '
                   + probability_description('refs' in frames))
    else:
        st.info('No usable probability cases for this sample and event definition.')
    downloads.add(probability.assign(sample=sample_mode, threshold=threshold, operator=operator,
                                     start=saved['start'], end=saved['end'], element=element, observation_source=saved['obs']),
                  name='Event probability scorecard')
downloads.render()
