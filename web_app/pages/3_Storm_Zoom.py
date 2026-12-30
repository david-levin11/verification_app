from aprfc_mask import MASK_SOURCES, mask_caption, mask_summary, mask_control, STATION_MASK_SOURCE
from aprfc_observations import aprfc_match_caption, aprfc_qc_summary, observation_source_label
from chart_downloads import figure_png, render_chart
from data_downloads import DataDownloads
downloads = DataDownloads('storm')
"""Single-run spatial snapshots, uncertainty diagnostics, and station plumes."""
from archive_paths import configured_paths
from archive_availability import coverage, forecast_element_choices, latest_dates, seed_dates, preflight
from datetime import time
from time_controls import hour_select, archive_time_label
from pathlib import Path
import numpy as np
import pandas as pd
import streamlit as st
from feedback_form import show_feedback
from page_help import render_page_help
from config import (MODELS, PERCENTILES, get_available_elements, get_available_obs_sources,
                    get_element_config, is_probabilistic)
from data_loader import fetch_data
from plots import plot_storm_timeseries
from page_controls import PageControls
from forecast_lead_controls import shared_lead_controls
from station_metadata import normalize_station_metadata, network_elevation_controls, station_context_table
from station_selection import parse_station_ids, selected_station_ids
from station_crosswalk import (apply_station_crosswalk, canonical_station_ids,
                               canonical_station_metadata, resolve_station_crosswalk)
from storm_analysis import build_storm_cases, available_intervals, interval_summary, evolution_summary, STORM_ELEMENTS
from temperature_storm import plot_temperature_periods, temperature_snapshot_label
from accumulation_storm import plot_accumulation_periods
from station_distribution import plot_station_distribution
from storm_initialization import initialization_controls
from storm_trends import render_valid_time_storm
from refs_members import MEMBER_TIMING_CAPTION, REFS_MEMBERS, model_label, model_option_label
from comparison_loader import load_comparison_data
from forecast_archive import refs_root_control, probability_description
from probability_outcomes import probability_outcomes, highlight_outcomes, HIGHLIGHTS, POSITIVE_EVENT, ZERO_EVENT, UNKNOWN
from probability import forecast_probability_details
from comparison import model_view
from storm_comparison import (compare_storm_runs, storm_comparison_summary, forecast_label,
                              plot_comparison_evolution, plot_comparison_station)
from color_scales import render_colorbar, scale_controls, clipping_caption
from storm_visuals import (snapshot_map_data, render_storm_map, plot_evolution,
                           map_colorbar, map_description)

ui = PageControls('storm')
# Keep one page scrollbar. In particular, never constrain the tab panel to the
# remaining viewport height: its map/figures can be taller than a laptop screen.
# Use stable test IDs rather than Streamlit's generated CSS class names.
st.markdown('''<style>
section[data-testid="stMain"], main[data-testid="stMain"],
section.main { overflow-y: auto !important; }
[data-testid="stMainBlockContainer"],
[data-testid="stTabs"],
[data-testid="stTabs"] > div,
[data-testid="stTabs"] [role="tabpanel"] {
    height: auto !important;
    max-height: none !important;
    overflow: visible !important;
}
</style>''', unsafe_allow_html=True)
st.title('Storm Specific Zoom')
render_page_help('storm')
st.caption('All displayed times are UTC.')
mode = ui.radio('Storm view', ['By initialization time', 'By valid time'], horizontal=True, key='view')
by_valid_time = mode == 'By valid time'
archive_root = configured_paths()['archive_root']
model = ui.sidebar.selectbox('Model', MODELS, format_func=model_option_label)
available_elements = [e for e in get_available_elements(model) if e in STORM_ELEMENTS]
primary_refs_root = refs_root_control(ui.sidebar, archive_root, model == 'refs')
forecast_coverage, element_labels = forecast_element_choices(archive_root, [model], available_elements, primary_refs_root)
element = ui.sidebar.selectbox('Element', available_elements, format_func=element_labels.__getitem__)
cfg = get_element_config(element).copy()
daily = element in ['maxt','mint']
if daily:cfg['units']='°F'
probabilistic = is_probabilistic(model, element)
compare_enabled = not by_valid_time and ui.sidebar.checkbox('Compare another model',key='storm_compare_enabled')
percentile = (ui.sidebar.selectbox('Verification Percentile', PERCENTILES,
              index=PERCENTILES.index('50' if compare_enabled or by_valid_time else cfg['default_percentile']), key=f'storm_percentile_{element}')
              if probabilistic else None)
model_b=None;percentile_b=None;offset_hours=0.;reference_hours=1.
if compare_enabled:
    models_b=[m for m in MODELS if element in get_available_elements(m) and not m == model == 'urma']
    default_b='ndfd' if model!='ndfd' and 'ndfd' in models_b else 'nbmqmd' if 'nbmqmd' in models_b else models_b[0]
    model_b=ui.sidebar.selectbox('Comparison model (B)',models_b,index=models_b.index(default_b),key='storm_model_b', format_func=model_option_label)
    if is_probabilistic(model_b,element):
        percentile_b=ui.sidebar.selectbox('B verification percentile',PERCENTILES,
            index=PERCENTILES.index('50'),key=f'storm_percentile_b_{element}')
    if model_b == 'urma':
        st.sidebar.caption('URMA is matched at each shared forecast target.')
    else:
        offset_hours=ui.sidebar.number_input('B initialization offset (hours)',value=0.,step=1.,key='storm_offset_hours')
        reference_hours=ui.sidebar.number_input('Reference-time tolerance (hours)',min_value=0.,value=1.,step=.25,key='storm_reference_hours')
        st.sidebar.caption('B initialization = A initialization + offset. A negative offset uses an earlier B run. One nearest available B run is selected within tolerance. Scores use shared targets and the same matched observation.')
obs = ui.sidebar.selectbox('Verification Source', get_available_obs_sources(element, model, model_b), format_func=observation_source_label)
obs = mask_control(ui.sidebar, obs, element)
lead_selection = shared_lead_controls(ui.sidebar, 'storm', analysis_only=model == 'urma' and not compare_enabled)
if model == 'urma' and compare_enabled:
    ui.sidebar.caption('Forecast range applies to comparison Model B; URMA analyses remain at zero lead.')
refs_root=refs_root_control(ui.sidebar,archive_root,'refs' in [model,model_b])
if model in REFS_MEMBERS or model_b in REFS_MEMBERS:
    st.caption(MEMBER_TIMING_CAPTION)
threshold = ui.sidebar.number_input(f'Event threshold ({cfg["units"]})', value=float(cfg['default_threshold']),
                                    key=f'storm_threshold_{element}')
operators = ['>=','>','<=','<']
operator = ui.sidebar.selectbox('Event direction', operators,
    index=operators.index(cfg.get('threshold_operator','>=')), key=f'storm_operator_{element}')
if daily:
    minutes=0
    st.sidebar.caption('Daily temperature observations match the forecast date. Reporting-time tolerance does not apply; the observed measurement windows appear in the results.')
elif obs == 'aprfc':
    minutes = 0
    st.sidebar.caption(aprfc_match_caption(element))
elif obs == 'urma':
    minutes = 0
    st.sidebar.caption('URMA matches the exact valid time at each site.')
else:
    minutes = ui.sidebar.number_input('Observation tolerance (minutes)',0,180,60,step=5,key='storm_obs_minutes')
    if cfg.get('window_statistic')=='minimum':
        st.sidebar.caption('MinRH verifies full 18Z–06Z UTC windows with adequate observed coverage. Shortened NDFD periods are excluded.')
    elif cfg.get('accum_hours'):
        st.sidebar.caption('Accumulation durations must agree. Tolerance applies to the window endpoint.')

@st.cache_data
def read_metadata(path):
    p = Path(path)
    if not p.is_file():
        return pd.DataFrame()
    return normalize_station_metadata(pd.read_parquet(p) if p.suffix.lower()=='.parquet' else pd.read_csv(p))

metadata_path = configured_paths()['metadata_path']
try:
    metadata = read_metadata(metadata_path)
except Exception as exc:
    downloads.add_json({'details':str(exc)},name='Station metadata error')
    st.warning('Station metadata could not be opened. Choose stations from Verification Overview or enter station IDs directly.')
    metadata = pd.DataFrame()

sources = [*forecast_coverage[element], coverage(archive_root, obs, element, refs_root)]
if model_b:
    sources.append(coverage(archive_root, model_b, element, refs_root))
default_start,default_end=latest_dates(sources)
default_init=sources[0].last_init or pd.Timestamp(default_start)
seed_dates('storm',['storm_Plot Start Date','storm_Plot End Date','storm_init_date'],
           [default_start,default_end,pd.Timestamp(default_init).date()],(model,model_b,obs,element,archive_root,refs_root))
init_text = None
left, right = ui.columns(2)
if by_valid_time:
    window = ui.radio('Verification period', ['Single valid time', 'Valid-time window'],
                      horizontal=True, key='valid_period')
    first_date = left.date_input('Valid date (UTC)', default_end, key='valid_start')
    last_date = (right.date_input('End valid date (UTC)', first_date, key='valid_end')
                 if window == 'Valid-time window' else first_date)
    if daily:
        start, end = first_date, last_date
    else:
        first_hour = hour_select(left, 'Valid time (UTC)', time(12), key='valid_start_time')
        last_hour = (hour_select(right, 'End valid time (UTC)', time(23), key='valid_end_time')
                     if window == 'Valid-time window' else first_hour)
        start, end = pd.Timestamp.combine(first_date, first_hour), pd.Timestamp.combine(last_date, last_hour)
    can_run = preflight(sources, first_date, last_date)
    if start > end and first_date == last_date:
        st.error('End valid time must be at or after the start time.')
else:
    init_text = initialization_controls(ui, model, element, default_init).strftime('%Y-%m-%d %H:%M:%S')
    start = left.date_input('Plot Start Date', default_start)
    end = right.date_input('Plot End Date', default_end)
    can_run = preflight(sources, start, end)
can_run = can_run and lead_selection.valid
scope = ui.radio('Stations to load', ['Filtered metadata stations', 'Verification Overview selections',
                                      'Choose specific sites'],
                 key='storm_station_scope', horizontal=True)
filtered = metadata.copy()
if scope=='Filtered metadata stations':
    if metadata.empty:
        st.warning('Use Verification Overview selections or choose specific sites by station ID.')
    else:
        with st.expander('Station filters',expanded=True):
            cols=ui.columns(2)
            for widget, field, label in zip(cols,['wfo_best','station_context'],['WFO','Station context']):
                if field in filtered:
                    options=['All']+sorted(filtered[field].dropna().astype(str).unique().tolist())
                    chosen=widget.selectbox(label,options,key=f'storm_filter_{field}')
                    if chosen!='All':filtered=filtered[filtered[field].astype(str).eq(chosen)]
            filtered=network_elevation_controls(filtered,ui,'storm')
            downloads.add(station_context_table(filtered),hide_index=True,use_container_width=True, name='Matching stations')
if scope=='Verification Overview selections':
    stations=selected_station_ids()
    if not stations:st.info('Select stations on the Verification Overview map; they will appear here automatically.')
elif scope == 'Choose specific sites':
    chosen = []
    if 'station_id' in metadata:
        site_ids = sorted(metadata.station_id.dropna().unique())
        name_column = next((column for column in ('name', 'station_name') if column in metadata), None)
        names = (metadata.drop_duplicates('station_id').set_index('station_id')[name_column]
                 .fillna('').to_dict() if name_column else {})
        chosen = ui.multiselect('Sites', site_ids, key='specific_sites',
                                format_func=lambda site: f'{site} · {names[site]}' if names.get(site) else site)
    entered = ui.text_input('Station IDs (comma-separated)', key='specific_station_ids',
                            placeholder='PAJN, PAGS')
    stations = list(dict.fromkeys([*chosen, *parse_station_ids(entered)]))
    if not stations:
        st.info('Choose at least one site or enter a station ID.')
else:
    stations=filtered.station_id.dropna().unique().tolist() if 'station_id' in filtered else []
candidate_crosswalk = resolve_station_crosswalk(stations, metadata)
st.caption(f'{len(canonical_station_ids(stations, candidate_crosswalk)):,} stations requested. Maps require metadata coordinates; station plots and scores do not.')
context=dict(model=model,element=element,obs=obs,percentile=percentile,threshold=threshold,
    operator=operator,minutes=minutes,init=init_text,start=start,end=end,stations=stations,
    lead_range=lead_selection.bounds,include_lower_lead=lead_selection.include_lower,
    archive_root=archive_root,refs_root=refs_root,metadata_path=metadata_path,compare_enabled=compare_enabled,
    model_b=model_b,percentile_b=percentile_b,offset_hours=offset_hours,reference_hours=reference_hours)

show_feedback("Storm Specific Zoom", context)
if by_valid_time:
    render_valid_time_storm(context, metadata, can_run, ui, downloads)
    downloads.stop()

if st.button('Generate Storm Timeseries',type='primary',disabled=not (can_run and stations)):
    try:
        if start>end:raise ValueError('Plot start date must not be after end date.')
        if not stations:raise ValueError('Choose at least one station.')
        init=pd.to_datetime(init_text,utc=True,errors='raise').tz_convert(None)
        if pd.isna(init):raise ValueError('Enter a valid model initialization time.')
        with st.spinner(f'Loading one {model_label(model)} run for {len(stations):,} station(s)...'):
            modeldf,obdf,message=fetch_data('Storm Specific Zoom',model,obs,start,end,stations,[],init,
                {},percentile,element=element,archive_root=archive_root,obs_time_tolerance=f'{minutes}min',
                refs_root=refs_root,include_station_aliases=True,
                forecast_lead_range=lead_selection.bounds if model != 'urma' else None,
                include_lower_lead=lead_selection.include_lower)
            if modeldf.empty:raise ValueError(message or 'No model forecasts found for this run and event period.')
            shared=pd.DataFrame();comparison_diagnostics={};comparison_warnings=[]
            b_frame = None
            if compare_enabled:
                try:
                    lookback=max(0.,(pd.Timestamp(start)-init).total_seconds()/3600)+abs(offset_hours)+reference_hours+48
                    _,b_frame,_,comparison_warnings=load_comparison_data(archive_root,model,model_b,obs,element,
                        start,end,stations,lookback_hours=lookback,obs_time_tolerance=f'{minutes}min',
                        refs_root=refs_root,include_station_aliases=True)
                except ValueError as exc:
                    comparison_warnings.append(f'Comparison could not load: {exc}')
            archive_frames = [metadata, modeldf, obdf]
            if b_frame is not None:
                archive_frames.append(b_frame)
            crosswalk = resolve_station_crosswalk(stations, *archive_frames)
            modeldf = apply_station_crosswalk(modeldf, crosswalk, 'source_station_id')
            obdf = apply_station_crosswalk(obdf, crosswalk, 'obs_station_id')
            cases=build_storm_cases(modeldf,obdf,model,obs,element,init,percentile,
                f'{minutes}min',threshold,operator)
            if cases.empty:raise ValueError('No valid forecasts matched the requested initialization.')
            if b_frame is not None:
                try:
                    b_frame = apply_station_crosswalk(b_frame, crosswalk, 'source_station_id')
                    shared,comparison_diagnostics=compare_storm_runs(modeldf,b_frame,obdf,model,model_b,element,init,
                        percentile,percentile_b,offset_hours,f'{reference_hours}h',obs,f'{minutes}min',
                        lead_range=lead_selection.bounds,include_lower_lead=lead_selection.include_lower)
                    if 'refs' in [model,model_b] and not shared.empty:
                        for side,name in [('a',model),('b',model_b)]:
                            if is_probabilistic(name,element):
                                info=forecast_probability_details(model_view(shared,side),element,threshold,operator)
                                shared[f'{side}_forecast_probability']=info.forecast_prob
                                shared[f'{side}_probability_source']=info.probability_source
                    # Retain the actual observation windows already resolved for A.
                    edges=[c for c in ['obs_window_start','obs_window_end'] if c in cases and c not in shared]
                    if not shared.empty and edges:
                        shared=shared.merge(cases[['station_id','target_time']+edges],on=['station_id','target_time'],
                                            how='left',validate='one_to_one')
                except ValueError as exc:
                    comparison_warnings.append(f'Comparison could not load: {exc}')
            generation=st.session_state.get('_storm_generation',0)+1
            st.session_state['_storm_generation']=generation
            st.session_state['storm_result']=dict(context=context.copy(),cases=cases,
                obdf=obdf,metadata=canonical_station_metadata(metadata, crosswalk),crosswalk=crosswalk,
                warnings=[message] if message else [],
                generation=generation,init=init)
            st.session_state['storm_result'].update(shared=shared,comparison_diagnostics=comparison_diagnostics,
                                                    comparison_warnings=comparison_warnings)
    except Exception as exc:
        downloads.issue(f'Storm analysis could not run: {exc}', fatal=True)

result=st.session_state.get('storm_result')
if result is None:
    st.info('Choose a run, event period, and station set, then generate the storm analysis.')
    downloads.stop()
saved=result['context']
if saved!=context:
    st.info('Controls have changed. Generate again to refresh the results; the displays below still use the saved request.')
cases=result['cases'];cfg=get_element_config(saved['element']).copy()
daily=saved['element'] in ['maxt','mint']
accumulation=cfg.get('accum_hours') is not None
if daily:cfg['units']='°F'
spread_units='percentage points' if saved['element'] in ['rh','minrh'] else cfg['units']
probabilistic=is_probabilistic(saved['model'],saved['element'])
for message in result['warnings']:
    if (summary := mask_summary(message)):
        st.caption(summary)
    if (qc_summary := aprfc_qc_summary(message)):
        st.caption(qc_summary)
    downloads.issue(message)
comparing=saved.get('compare_enabled',False)
shared=result.get('shared',pd.DataFrame())
if comparing:
    label_a='A: '+forecast_label(saved['model'],saved['element'],saved['percentile'])
    label_b='B: '+forecast_label(saved['model_b'],saved['element'],saved['percentile_b'])
    st.subheader(f'{label_a} versus {label_b}')
    diagnostics=result.get('comparison_diagnostics',{})
    selected_b=diagnostics.get('selected_b_init')
    if saved['model_b'] == 'urma':
        st.caption('URMA analyses are matched at each forecast target.')
    else:
        st.caption(f'A reference {result["init"]} UTC. B initialized {selected_b if selected_b is not None else "unavailable"} UTC. '
                   f'Requested B offset {saved["offset_hours"]:+g} h, tolerance ±{saved["reference_hours"]:g} h.')
    for message in result.get('comparison_warnings',[]):downloads.issue(message)
    cols=st.columns(3)
    cols[0].metric('Shared matched cases',len(shared))
    cols[1].metric('A forecasts without B match',diagnostics.get('a_unmatched',len(cases)))
    cols[2].metric('Matched forecasts without obs',diagnostics.get('missing_observations',0))
    if shared.empty:
        st.warning('No shared verification cases for this comparison. Check B run availability, offset/tolerance, shared forecast targets, and observation windows. The primary-model displays remain available.')
        downloads.add_json(diagnostics,name='Storm comparison diagnostics')
    else:
        st.caption('Comparison scores and overlays use only shared matched cases; primary-model maps and uncertainty diagnostics below retain their original station coverage.')
        downloads.add(pd.DataFrame([dict(model=label_a,n=len(shared),bias=shared.a_error.mean(),mae=shared.a_error.abs().mean()),
                                  dict(model=label_b,n=len(shared),bias=shared.b_error.mean(),mae=shared.b_error.abs().mean())]),
                     hide_index=True,use_container_width=True, name='Storm comparison scores')
        downloads.file('Download shared storm cases (CSV)',shared.to_csv(index=False),
            file_name=f'storm_comparison_{saved["model"]}_{saved["model_b"]}_{saved["element"]}.csv',mime='text/csv')
if daily:
    matching_label = 'matched by window start date'
elif saved['obs'] in MASK_SOURCES:
    matching_label = (f'OBS tolerance ±{saved["minutes"]} min, APRFC QC '
                      + ('station filter' if saved['obs'] == STATION_MASK_SOURCE else 'window mask'))
    st.caption(mask_caption(saved['obs']))
elif saved['obs'] == 'aprfc':
    matching_label = f"matched to eligible APRFC QC gauges on exact {cfg['accum_hours']}-hour UTC windows"
elif saved['obs'] == 'urma':
    matching_label = 'matched to exact URMA valid times'
else:
    matching_label = f'observation tolerance ±{saved["minutes"]} min'
reference_label = 'analysis at' if saved['model'] == 'urma' else 'initialized'
st.caption(f"{model_label(saved['model'])} {cfg['label']} · {reference_label} {result['init']} UTC. "
           f"Event {saved['operator']} {saved['threshold']:g} {cfg['units']}, {matching_label}.")
left,right=ui.columns(2)
valid_times=[pd.Timestamp(t) for t in cases.target_time.drop_duplicates().sort_values()]
valid=left.selectbox('Snapshot forecast date' if daily else 'Snapshot valid time',valid_times,key=f'storm_valid_{result["generation"]}',
    format_func=(lambda t: temperature_snapshot_label(t,cases,saved['element'])) if daily else
    (lambda t: f'{archive_time_label(t)} (+{(pd.Timestamp(t)-result["init"]).total_seconds()/3600:g} h)'))
snapshot=cases[cases.target_time.eq(valid)].copy()
station_options=sorted(cases.station_id.unique().tolist())
if st.session_state.get('storm_detail_station') not in station_options:
    st.session_state.pop('storm_detail_station',None)

spatial,evolution,detail=st.tabs(['Spatial snapshot','Storm evolution','Station detail'])
with spatial:
    st.write(f'{len(snapshot):,} forecast stations; {snapshot.obs_value.notna().sum():,} matched observations; '
             f'{snapshot.obs_value.isna().sum():,} without a matched observation '+
             ('for this forecast date.' if daily else 'at this projection.'))
    map_options={'Forecast':'model_value','Observation':'obs_value','Signed error':'error','Absolute error':'absolute_error'}
    if probabilistic:
        map_options={'Observed percentile':'observed_percentile','Median forecast error':'median_error',
            'Threshold probability':'forecast_probability',**map_options}
        for lo,hi in available_intervals(cases):map_options[f'Spread p{lo}–p{hi}']=f'width_{lo}_{hi}'
    if 'angular_error' in cases and saved['element']=='wind':
        map_options['Direction angular error']='angular_error'
    if comparing:
        map_options={'Model absolute-error difference':'absolute_error_difference',**map_options}
    map_label=ui.selectbox('Map display',list(map_options),key=f'storm_map_display_{saved["element"]}_{probabilistic}')
    metric=map_options[map_label]
    if metric=='absolute_error_difference':
        st.write(f'Absolute-error difference answers the question: “Which forecast was closer to the observation at each shared station?” Values are |{label_a} − observation| minus |{label_b} − observation|. Negative values favor A; positive values favor B; zero is a tie.')
    else:
        st.write(map_description(metric,map_label,cfg,saved['percentile'],saved['threshold'],saved['operator']))
    map_snapshot=snapshot.copy()
    if metric=='absolute_error_difference':
        comparison_snapshot=shared[shared.target_time.eq(valid)] if not shared.empty else pd.DataFrame()
        if comparison_snapshot.empty:
            map_snapshot=map_snapshot.iloc[0:0].assign(absolute_error_difference=pd.Series(dtype=float))
        else:
            map_snapshot=map_snapshot.merge(comparison_snapshot[['station_id','target_time','absolute_error_difference']],
                on=['station_id','target_time'],how='inner',validate='one_to_one')
        st.caption(f'{len(map_snapshot):,} shared matched stations at this snapshot.')
    # Keep the map at a stable position when display-specific controls appear.
    with st.container():
        if metric=='angular_error':
            minimum=ui.number_input('Minimum observed speed for direction (kt)',min_value=0.,value=5.,step=1.,key='storm_direction_minimum')
            map_snapshot.loc[map_snapshot.obs_value.lt(minimum),'angular_error']=np.nan
            st.caption('Direction errors use archived directions and exclude calm/nonpositive forecast or observed speeds.')
        highlighted=[]
        if metric=='forecast_probability':
            map_snapshot=probability_outcomes(map_snapshot)
            highlighted=ui.multiselect('Observed outcomes to highlight',HIGHLIGHTS,default=HIGHLIGHTS,
                key='storm_probability_highlights')
            only_highlighted=ui.checkbox('Show only highlighted outcomes',key='storm_probability_only_highlighted')
            counts=map_snapshot.probability_outcome.value_counts()
            st.caption(f'Observed events with non-zero probability: {counts.get(POSITIVE_EVENT,0):,}; '
                       f'with zero probability: {counts.get(ZERO_EVENT,0):,}; '
                       f'without a matched observation: {counts.get(UNKNOWN,0):,}.')
            if only_highlighted:
                map_snapshot=map_snapshot[map_snapshot.probability_outcome.isin(highlighted)].copy()
                if not highlighted:st.info('Choose at least one observed outcome to show stations.')
            st.caption('Zero means exactly zero in the probability estimate; small non-zero probabilities remain non-zero. '
                       'These outcomes describe this snapshot; reliability requires many cases.')
    map_data,view,limits=snapshot_map_data(map_snapshot,result['metadata'],metric,element=saved['element'])
    if map_data.empty:
        st.info('No stations meet the selected map display and outcome filters with valid coordinates and values. Other graphics and downloads remain available.')
    else:
        limits = scale_controls(ui, map_data[metric], saved['element'], metric)
        map_data,view,_ = snapshot_map_data(map_snapshot,result['metadata'],metric,limits,element=saved['element'])
        if metric=='forecast_probability':map_data=highlight_outcomes(map_data,highlighted)
        with st.container():
            clipping_caption(map_data[metric], limits)
        unit = ('percentile' if metric=='observed_percentile' else 'probability (0–1)' if metric=='forecast_probability'
                else 'degrees' if metric=='angular_error' else spread_units
                if metric in ['error','absolute_error','median_error','absolute_error_difference'] or metric.startswith('width_') else cfg['units'])
        st.caption(f'{len(map_data)} stations plotted. Click a station to populate Station detail.')
        legend = figure_png(map_colorbar(metric, limits, map_label, unit, map_data[metric], element=saved['element']))
        render_storm_map(map_data, metric, view, result['generation'], colorbar_png=legend)
        render_colorbar(legend, 'storm snapshot color scale')
        if metric=='forecast_probability':
            st.caption('Green outline with +: event observed with non-zero probability. Red outline with !: event observed with zero probability. '
                       'Gray: other outcomes; the tooltip identifies missing observations. Gold marks the selected station. '
                       'Fill color always shows forecast probability. The tooltip includes the probability source.')
            st.caption(probability_description(saved['model']=='refs'))
    if probabilistic:
        st.subheader('Forecast spread and observed coverage')
        st.write('Mean interval width answers the question: “How wide was the forecast uncertainty across these stations?” '
                 'Observed coverage answers the question: “How often did the observations fall inside each forecast interval?”')
        summary=interval_summary(snapshot)
        downloads.add(summary,hide_index=True,use_container_width=True, name='Snapshot interval summary')
        st.caption(f'Widths are in {spread_units}. Every interval uses the same matched stations with valid bounds for all displayed intervals. '
                   'Coverage includes interval endpoints. This storm snapshot is descriptive, not a long-term calibration assessment.')
        st.caption('Observed percentiles are interpolated between archived quantiles. Ties show an archived percentile range; '
                   'tail observations are labeled below/above the available quantiles. Tied-range midpoints are used only for map color. '
                   'p5–p95 is not a minimum–maximum range.')
        invalid=int((~snapshot.distribution_valid).sum())
        if invalid:st.warning(f'{invalid} forecasts have insufficient or crossing quantiles; their percentile/spread diagnostics are excluded.')
    downloads.add(snapshot,hide_index=True,use_container_width=True, name='Snapshot cases')
    downloads.file('Download snapshot cases (CSV)',snapshot.to_csv(index=False),
        file_name=f'storm_{saved["model"]}_{saved["element"]}_{pd.Timestamp(valid):%Y%m%d%H}.csv',mime='text/csv')
with evolution:
    across='from one forecast date to the next' if daily else 'across forecast projections'
    st.write(f'Storm evolution answers the question: “How did forecast uncertainty and observed coverage change {across}?”'
             if probabilistic else f'Storm evolution answers the question: “How did forecast errors change {across}?”')
    balanced=ui.checkbox('Use stations matched on every forecast date' if daily else 'Use stations matched at every projection',key='storm_balanced')
    if comparing and not shared.empty:
        st.write('Model comparison answers the question: “How did the two forecasts’ bias and MAE change on the same observed cases?”')
        comparison_summary=storm_comparison_summary(shared,valid_times,balanced)
        fig=plot_comparison_evolution(comparison_summary,label_a,label_b,cfg['units'])
        render_chart(fig, 'storm model comparison evolution')
        downloads.add(comparison_summary,hide_index=True,use_container_width=True, name='Comparison evolution')
    summary=evolution_summary(cases,balanced)
    period='forecast date' if daily else 'projection'
    st.caption(f'Each {period} uses its available stations unless the fixed-station option is enabled. Counts are shown explicitly; '
               f'interval widths and coverage use the same eligible stations within each {period}.')
    fig=plot_evolution(summary,available_intervals(cases),spread_units,date_based=daily)
    render_chart(fig, 'storm evolution')
    downloads.add(summary,hide_index=True,use_container_width=True, name='Storm evolution')
with detail:
    if daily:
        st.write(f'The temperature comparison answers the question: “How did forecast and observed {cfg["label"].lower()} compare for each forecast date?”')
    elif saved['element']=='minrh':
        st.write('The minimum-RH comparison answers the question: “How did the forecast and observed minimum RH compare over the same full 18Z–06Z UTC window?”')
    elif accumulation:
        st.write(f'The accumulation comparison answers the question: “How did forecast and observed {cfg["label"].lower()} totals compare over their measurement windows?”')
    else:
        st.write('The station distribution answers the question: “How did the forecast and its uncertainty compare with what happened at this station?”'
                 if probabilistic else 'The station plot answers the question: “How did the forecast compare with what happened at this station?”')
    first_station = saved['stations'][0]
    first_station = result.get('crosswalk', {}).get(first_station, first_station)
    station=ui.selectbox('Station detail',station_options,
        index=station_options.index(first_station) if first_station in station_options else 0,
        key='storm_detail_station')
    report_plume=saved['element'] in ['wind','gust','temp2m'] and (
        probabilistic or (comparing and is_probabilistic(saved.get('model_b'),saved['element'])))
    plume_options=dict(style='box' if daily else 'plume')
    if report_plume:
        plume_options.update(observations=result['obdf'],plot_start=saved['start'],plot_end=saved['end'])
    if comparing and not shared.empty:
        fig=plot_comparison_station(shared,station,saved['model'],saved['model_b'],saved['element'],
            saved['percentile'],saved['percentile_b'],saved['threshold'],saved['operator'],**plume_options)
        st.caption('Comparison overlay uses shared matched periods. Blue = A; orange = B; red points = the shared observations. '+
                   ('Boxes span p25–p75, whiskers p5–p95, and median lines p50. ' if daily else
                    'Darker shading spans p25–p75, lighter shading p5–p95, and the central line is p50. ')+
                   'Symbols mark the fixed percentile used for scoring, or the deterministic forecast. Connecting archived forecast points is for display only; verification uses available matched cases.')
        if fig is None:st.info('This station has no shared matched periods. Select another station; its primary-model cases remain in the table below.')
    elif probabilistic:
        fig=plot_station_distribution(cases,station,saved['model'],saved['element'],
                                      saved['threshold'],saved['operator'],**plume_options)
    elif daily:
        fig=plot_temperature_periods(cases,station,saved['model'],saved['element'],saved['percentile'],
                                     saved['threshold'],saved['operator'])
    elif accumulation:
        fig=plot_accumulation_periods(cases,station,saved['model'],saved['element'],saved['percentile'],
                                     saved['threshold'],saved['operator'])
    else:
        plot_observations=result['obdf']
        if plot_observations.empty:
            st.info('No observations were loaded. The plume shows forecast information only.')
            plot_observations=pd.DataFrame({'stid':pd.Series(dtype=str),
                'valid_time':pd.Series(dtype='datetime64[ns]'),cfg['obs_value_candidates'][0]:pd.Series(dtype=float)})
        fig=plot_storm_timeseries(model_df=cases,obs_df=plot_observations,target_station=station,
            target_init_time=result['init'],plot_start=saved['start'],plot_end=saved['end'],
            model=saved['model'],element=saved['element'],percentile=saved['percentile'],
            intervals=[('5','95'),('10','90'),('25','75')] if probabilistic else None)
    if fig is not None:
        if saved['element'] in ['rh','minrh']:fig.axes[0].set_ylim(0,100)
        if saved['element'] == 'temp2m' and not probabilistic and not (comparing and not shared.empty):
            fig.axes[0].axhline(saved['threshold'], linestyle=':', color='#666666',
                               label=f"Event threshold: {saved['operator']} {saved['threshold']:g} °F")
            fig.axes[0].legend(loc='best')
        render_chart(fig, f'storm station plot {station}')
    if report_plume:
        st.caption('The station plume answers the question: “How did the forecast distribution compare with all observed reports during the requested period?” Small red points show every available report at its actual UTC timestamp; larger red points identify observations used for verification. Darker shading spans p25–p75, lighter shading p5–p95, and the central line is p50. Reports between forecast projections provide visual context; matching, scores, and ensemble completeness rules are unchanged.')
    if probabilistic and not (comparing and not shared.empty):
        st.caption('Each box spans p25–p75; whiskers end at p5 and p95; the line inside is p50. Red points are matched observations.' if daily else
                   'Darker shading spans p25–p75; lighter shading spans p5–p95; the central line is p50. Red points are matched observations. Lines connect archived forecast points for display; verification uses the original cases.')
    point=saved['percentile']
    st.caption((f'Point error uses p{point}; the median-error map always uses p50. ' if probabilistic else '')+
               ('Temperatures are compared by the configured forecast date. The window strip, when available, shows actual observed measurement periods; no forecast window is inferred from an archive timestamp.'
                if daily else 'Each horizontal segment shows a minimum RH over its 18Z–06Z UTC window, not instantaneous RH. Sparse observations and shortened NDFD periods are excluded.'
                if saved['element']=='minrh' else 'Markers show six-hour totals at forecast valid times and matched observation report times, not a running cumulative total. Overlapping periods are not independent verification cases.'
                if saved['element']=='precip6hr' else 'Each horizontal segment represents a separate accumulation total over its window; it is not a running cumulative total. Overlapping windows are not independent verification cases.'
                if accumulation else 'Observation points show the matched report at each forecast valid time; actual timestamps and offsets appear in the case table.' if probabilistic or (comparing and not shared.empty) else 'The plot shows actual report timestamps; the case table records which report was matched to each forecast.'))
    downloads.add(cases[cases.station_id.eq(station)],hide_index=True,use_container_width=True, name='Station cases')
    if comparing and not shared.empty:
        downloads.add(shared[shared.station_id.eq(station)],hide_index=True,use_container_width=True, name='Station comparison cases')





downloads.render()
