from chart_downloads import figure_png, render_chart
from station_map import comparison_station_map
from data_downloads import DataDownloads
downloads = DataDownloads('compare')
from archive_paths import configured_paths
"""Compare two forecasts on common targets and a single shared observation."""
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import streamlit as st
from feedback_form import show_feedback
from config import (MODELS, EXPERIMENTAL_MODELS, NDFD_EXP, NDFD_EXP_NATIVE, DAILY_EXTREMA, PERCENTILES, CATEGORY_CONFIG, get_available_elements,
                    comparison_observation_sources, get_element_config, get_pairing_method, is_probabilistic)
from comparison_loader import load_comparison_data
from reference_guide import render_reference_guide
from forecast_archive import refs_root_control, probability_description
from refs_members import MEMBER_TIMING_CAPTION, REFS_MEMBERS, REFS_MEMBER_COLUMNS, model_label, model_option_label
from probability import forecast_probability_details
from wind_verification import (filter_observed_speed, filter_observed_sector,
                               direction_cases, direction_scores)
from wind_comparison_panel import render_direction_comparison
from comparison import (comparison_cases, comparison_scores, grouped_scores,
                        paired_mae_interval, METRIC_LABELS, model_view)
from color_scales import render_colorbar, scale_controls, scale_units, clipping_caption, colorbar
from comparison_plots import (plot_group_scores, plot_probability_comparison,
                              station_difference_map)

from archive_files import forecast_archive_lookback
from archive_availability import coverage, forecast_element_choices, latest_dates, seed_dates, preflight
from page_controls import PageControls
from station_selection import station_ids_input, parse_station_ids, sync_map_selection
from station_metadata import read_station_metadata, network_elevation_controls, station_context_table
from precipitation_skill import PRECIPITATION_ELEMENTS
from verification_charts import render_precipitation_skill, render_time_scores
from station_crosswalk import (canonical_station_ids, canonical_station_metadata,
                               resolve_station_crosswalk)

ui = PageControls('compare')
sync_map_selection('compare', 'compare_stations')

st.title('Model Comparison')
st.caption('Both selections are scored against the same reference on matched targets.')
models = [*MODELS, NDFD_EXP_NATIVE]


EXPERIMENTAL_MODEL_LABELS = {
    NDFD_EXP: 'NDFD_EXP (12 h extrema from hourly grids)',
    NDFD_EXP_NATIVE: 'NDFD_EXP (native extrema from export)',
}
DERIVED_EXTREMA = {
    'maxt': '12 h maximum of hourly temperature',
    'mint': '12 h minimum of hourly temperature',
    'minrh': '12 h minimum of hourly RH',
}


def comparison_model_option_label(model):
    return EXPERIMENTAL_MODEL_LABELS.get(model, model_option_label(model))


def comparison_model_name(model, element):
    if element in DAILY_EXTREMA:
        return EXPERIMENTAL_MODEL_LABELS.get(model, model_label(model))
    return model_label(model)


def comparison_element_labels(labels, models):
    result = labels.copy()
    for element in DAILY_EXTREMA.intersection(labels):
        methods = []
        if NDFD_EXP in models:
            methods.append(DERIVED_EXTREMA[element])
        if NDFD_EXP_NATIVE in models:
            methods.append('native extremum from export')
        result[element] = ' · '.join([labels[element], *methods])
    return result

archive_root=configured_paths()['archive_root']
a_col,b_col=ui.columns(2)
model_a=a_col.selectbox('Model A (reference)',models,index=models.index('ndfd'),key='compare_model_a', format_func=comparison_model_option_label)
models_b = [m for m in models if not m == model_a == 'urma']
model_b=b_col.selectbox('Model B',models_b,index=models_b.index('nbm'),key='compare_model_b', format_func=comparison_model_option_label)
refs_root=refs_root_control(ui.sidebar,archive_root,'refs' in [model_a,model_b])
common = [e for e in get_available_elements(model_a) if e in get_available_elements(model_b)
          and (e in DAILY_EXTREMA or comparison_observation_sources(e, model_a, model_b))]
if not common:
    show_feedback("Model Comparison", dict(model_a=model_a, model_b=model_b))
    st.warning('These models have no configured elements in common.');downloads.stop()
forecast_coverage, element_labels = forecast_element_choices(archive_root, [model_a, model_b], common, refs_root)
element_labels = comparison_element_labels(element_labels, (model_a, model_b))
element = ui.sidebar.selectbox('Shared element', common, key='compare_element', format_func=element_labels.__getitem__)
cfg = get_element_config(element)
standard_sources = comparison_observation_sources(element, model_a, model_b)
align_by_date = False
if element in DAILY_EXTREMA:
    modes = ['Standard archive matching', 'Align by verification date'] if standard_sources else [
        'Align by verification date'
    ]
    mode = ui.sidebar.selectbox('Period matching', modes, key=f'compare_period_mode_{element}')
    align_by_date = mode == 'Align by verification date'
    if align_by_date:
        st.sidebar.warning('Both forecasts use the same observation for each UTC verification date. '
                           'The forecast and observed periods may differ. Timing tolerance does not apply.')
obs = ui.sidebar.selectbox('Verification Source',
    comparison_observation_sources(element, model_a, model_b, align_by_date=align_by_date),
    key=f'compare_obs_{element}')
prob_a,prob_b=is_probabilistic(model_a,element),is_probabilistic(model_b,element)
percentile_a=(a_col.selectbox('Model A point percentile',PERCENTILES,index=PERCENTILES.index('50'),key=f'compare_pct_a_{element}') if prob_a else None)
percentile_b=(b_col.selectbox('Model B point percentile',PERCENTILES,index=PERCENTILES.index('50'),key=f'compare_pct_b_{element}') if prob_b else None)
label_a=f'A: {comparison_model_name(model_a, element)}' + (f' p{percentile_a}' if prob_a else '')
label_b=f'B: {comparison_model_name(model_b, element)}' + (f' p{percentile_b}' if prob_b else '')
if model_a==model_b and percentile_a==percentile_b:
    st.info('The models and point forecasts are identical; an offset can still compare different runs.')

sources = [*forecast_coverage[element], coverage(archive_root, obs, element, refs_root)]
default_start,default_end=latest_dates(sources)
seed_dates('compare',['compare_start','compare_end'],[default_start,default_end],
           (model_a,model_b,obs,element,archive_root,refs_root))
d1,d2=ui.sidebar.columns(2)
start=d1.date_input('Start Date',default_start,key='compare_start')
end=d2.date_input('End Date',default_end,key='compare_end')
can_run=preflight(sources,start,end,st.sidebar)
all_experimental_leads = model_a in EXPERIMENTAL_MODELS and ui.sidebar.checkbox(
    'Use all experimental Model A leads', value=True, key='compare_all_ndfd_exp'
)
lead_side = 'B' if model_a == 'urma' else 'A'
l1,l2=ui.sidebar.columns(2)
lead_min=l1.number_input(f'{lead_side} minimum lead (h)',0,240,0,step=3,key='compare_lead_min')
lead_max = (float('inf') if all_experimental_leads else
            l2.number_input(f'{lead_side} maximum lead (h)', 0, 240, 168, step=3, key='compare_lead_max'))
threshold=ui.sidebar.selectbox(f'Event threshold ({cfg["units"]})',cfg['thresholds'],
    index=cfg['thresholds'].index(cfg['default_threshold']),key=f'compare_threshold_{element}')
operators=['>=','>','<=','<']
operator=ui.sidebar.selectbox('Event definition',operators,
    index=operators.index(cfg.get('threshold_operator','>=')),key=f'compare_operator_{element}')
obs_minutes = 0
if not align_by_date and obs != 'urma':
    obs_minutes=ui.sidebar.number_input('Observation time tolerance (minutes)',0,180,60,step=5,key='compare_obs_tolerance')
    ui.sidebar.caption('Accumulation durations must agree; the tolerance applies to window endpoints. Daily temperatures use their configured anchor date.')

st.subheader('Forecast reference matching')
if model_a in REFS_MEMBERS or model_b in REFS_MEMBERS:
    st.caption(MEMBER_TIMING_CAPTION + ' Use zero offset to compare members from the same REFS cycle.')
if 'urma' in (model_a, model_b):
    offset = ref_tolerance = 0.
    st.caption(f'URMA is matched by station and target. Lead limits use Model {lead_side}.')
else:
    use_offset=ui.checkbox('Offset Model B reference time relative to Model A',key='compare_use_offset')
    offset=ui.number_input('Model B offset (hours; negative = earlier)',-72.0,72.0,-6.0,step=1.0,key='compare_offset') if use_offset else 0.
    ref_tolerance=ui.number_input('Reference-time tolerance (hours)',0.0,6.0,1.0,step=.5,key='compare_ref_tolerance')
    st.caption(f'For each A forecast, select B at A reference {offset:+g} hours, within ±{ref_tolerance:g} hours. Valid targets must match. Actual offsets and both leads appear in the paired data.')
    if EXPERIMENTAL_MODELS.intersection((model_a, model_b)):
        st.caption('NDFD_EXP runs are intermittent. Reference matching uses their archived initialization times.')
    else:
        render_reference_guide(ui,model_a,model_b,element,offset,ref_tolerance)

read_metadata = st.cache_data(read_station_metadata)

metadata_path=configured_paths()['metadata_path']
try:
    metadata=read_metadata(metadata_path)
except Exception as exc:
    downloads.add_json({'details':str(exc)},name='Station metadata error')
    st.warning('Station metadata could not be opened. Enter station IDs directly or ask the administrator to check the metadata file.');metadata=pd.DataFrame()
filtered_meta=metadata.copy()
if not metadata.empty:
    with st.expander('Station filters'):
        columns=ui.columns(3)
        for widget_col,field,label in zip(columns,['wfo_best','station_context','public_zone_id'],['WFO','Station context','Public zone']):
            if field in filtered_meta:
                options=['All']+sorted(filtered_meta[field].dropna().astype(str).unique().tolist())
                chosen=widget_col.selectbox(label,options,key=f'compare_filter_{field}')
                if chosen!='All':filtered_meta=filtered_meta[filtered_meta[field].astype(str).eq(chosen)]
        filtered_meta=network_elevation_controls(filtered_meta, ui, 'compare')
        use_filtered=ui.checkbox('Use all stations matching these filters',key='compare_filtered_stations')
        downloads.add(station_context_table(filtered_meta),hide_index=True,use_container_width=True, name='Matching stations')
else:
    use_filtered=False
station_text=station_ids_input('compare', 'compare_stations', 'Station IDs (comma-separated)')
stations=(filtered_meta.station_id.dropna().unique().tolist() if use_filtered and 'station_id' in filtered_meta else
          parse_station_ids(station_text))
selected_crosswalk = resolve_station_crosswalk(stations, metadata)
st.caption(f'{len(canonical_station_ids(stations, selected_crosswalk))} stations selected. '
           'Matching NDBC-prefixed and unprefixed IDs count as one site.')
use_dir=ui.checkbox('Filter by observed wind direction',key='compare_use_direction') if cfg.get('supports_direction_filter') else False
if use_dir:
    c1,c2=ui.columns(2)
    dir_min=c1.number_input('Minimum observed direction',0,360,315,key='compare_dir_min')
    dir_max=c2.number_input('Maximum observed direction',0,360,45,key='compare_dir_max')
else:
    dir_min=dir_max=None
speed_minimum = None
verify_direction = False
direction_min_speed = 5.
direction_error_threshold = 45
if element in ['wind', 'gust']:
    st.subheader('Wind verification options' if element == 'wind' else 'Gust verification options')
    filter_speed = ui.checkbox('Set a minimum observed speed for wind-speed verification' if element == 'wind' else 'Set a minimum observed gust', key='compare_filter_speed' if element == 'wind' else 'compare_filter_gust')
    if filter_speed:
        speed_minimum = ui.number_input('Minimum observed speed for speed scores (kt)' if element == 'wind' else 'Minimum observed gust (kt)',
            min_value=0., value=5., step=1., key='compare_speed_minimum' if element == 'wind' else 'compare_gust_minimum')
        st.caption('Applied to all speed/gust scores and plots, including probabilities. False alarms during lighter observed values are excluded; unfiltered scores remain useful.')
    verify_direction = ui.checkbox('Verify wind direction', key='compare_verify_direction') if element == 'wind' else False
    if verify_direction:
        w1, w2 = ui.columns(2)
        direction_min_speed = w1.number_input('Minimum observed speed for direction (kt)',
            min_value=0., value=5., step=1., key='compare_direction_min_speed')
        direction_error_threshold = w2.number_input('Direction error threshold (degrees)',
            min_value=0, max_value=180, value=45, step=5, key='compare_direction_threshold')
        st.caption('Compare mean/median angular error and the percentage exceeding your threshold. Direction requires archived forecast directions from both models; wind-speed percentiles alone are insufficient.')

context=dict(model_a=model_a,model_b=model_b,element=element,obs=obs,align_by_date=align_by_date,percentile_a=percentile_a,
    percentile_b=percentile_b,start=start,end=end,lead_min=lead_min,lead_max=lead_max,
    threshold=threshold,operator=operator,obs_minutes=obs_minutes,offset=offset,
    ref_tolerance=ref_tolerance,stations=stations,
    archive_root=archive_root,refs_root=refs_root,use_dir=use_dir,dir_min=dir_min,dir_max=dir_max,
    speed_minimum=speed_minimum,verify_direction=verify_direction,
    direction_min_speed=direction_min_speed,direction_error_threshold=direction_error_threshold)

show_feedback("Model Comparison", context)

if st.button('Run Model Comparison',type='primary',key='compare_run',disabled=not can_run):
    try:
        if lead_min>lead_max:raise ValueError('Minimum lead must not exceed maximum lead')
        if not stations:raise ValueError('Select at least one station')
        # B may be older and daily target labels may differ from endpoints.
        horizon = (forecast_archive_lookback(archive_root, model_a, element, start, end, refs_root)
                   if all_experimental_leads else lead_max)
        horizon += abs(offset) + ref_tolerance + 48
        with st.spinner('Loading forecasts and matching common verification cases...'):
            a,b,o,warnings=load_comparison_data(archive_root,model_a,model_b,obs,element,start,end,stations,
                horizon,f'{obs_minutes}min',refs_root=refs_root,include_station_aliases=True, align_by_date=align_by_date)
            crosswalk = resolve_station_crosswalk(stations, metadata, a, b, o)
            pairs,diagnostics=comparison_cases(a,b,o,model_a,model_b,element,percentile_a,percentile_b,
                obs_source=obs,obs_time_tolerance=f'{obs_minutes}min',offset_hours=offset,
                reference_tolerance=f'{ref_tolerance}h',lead_min=lead_min,lead_max=lead_max,
                matching='reference',crosswalk=crosswalk,align_by_date=align_by_date)
            if use_dir:
                pairs = filter_observed_sector(pairs, dir_min, dir_max)
            base_cases = pairs.reset_index(drop=True)
            diagnostics['cases_after_direction_filter'] = len(base_cases)
            direction_result = None
            if verify_direction:
                direction_data, direction_diagnostics = direction_cases(base_cases, direction_min_speed)
                direction_result = dict(cases=direction_data, diagnostics=direction_diagnostics,
                    scores=direction_scores(direction_data, direction_error_threshold))
            pairs = filter_observed_speed(base_cases, speed_minimum).reset_index(drop=True)
            if 'refs' in [model_a,model_b] and not pairs.empty:
                for side,prob in [('a',prob_a),('b',prob_b)]:
                    if prob:
                        info=forecast_probability_details(model_view(pairs,side),element,threshold,operator)
                        pairs[f'{side}_forecast_probability']=info.forecast_prob
                        pairs[f'{side}_probability_source']=info.probability_source
            diagnostics['cases_before_speed_filter'] = len(base_cases)
            diagnostics['cases_after_speed_filter'] = len(pairs)
            diagnostics['cases_excluded_by_speed_minimum'] = len(base_cases) - len(pairs)
            scores,sa,sb=comparison_scores(pairs,element,threshold,operator,prob_a,prob_b)
            result_metadata = canonical_station_metadata(metadata, crosswalk)
            st.session_state['comparison_result']=dict(cases=pairs,scores=scores,summary_a=sa,summary_b=sb,
                diagnostics=diagnostics,warnings=warnings,context=context.copy(),metadata=result_metadata,crosswalk=crosswalk,
                direction_result=direction_result)
    except Exception as exc:
        downloads.issue(f'Comparison could not run: {exc}', fatal=True)

if 'comparison_result' not in st.session_state:
    st.info('Choose two models and run a comparison.');downloads.stop()
result=st.session_state['comparison_result'];saved=result['context'];pairs=result['cases']
if saved!=context:
    st.info('These results use the previous settings. Run Model Comparison to refresh.')
element=saved['element'];cfg=get_element_config(element)
model_a,model_b=saved['model_a'],saved['model_b']
prob_a,prob_b=is_probabilistic(model_a,element),is_probabilistic(model_b,element)
label_a='A: '+comparison_model_name(model_a, element)+(f' p{saved["percentile_a"]}' if prob_a else '')
label_b='B: '+comparison_model_name(model_b, element)+(f' p{saved["percentile_b"]}' if prob_b else '')
for message in result['warnings']:downloads.issue(message)
diag=result['diagnostics']
if crosswalk := result.get('crosswalk'):
    downloads.add(
        pd.DataFrame(crosswalk.items(), columns=['alias_station_id', 'verification_station_id']),
        hide_index=True, name='Station crosswalk'
    )
st.subheader(f'{label_a} versus {label_b}: {cfg["label"]}')
analysis_comparison = 'urma' in (model_a, model_b)
lead_side = 'B' if model_a == 'urma' else 'A'
if analysis_comparison:
    st.caption(f'URMA is matched by station and target. Lead limits use Model {lead_side}.')
else:
    st.caption(f'B offset {saved["offset"]:+g} h, reference tolerance ±{saved["ref_tolerance"]:g} h.')
if saved.get('align_by_date'):
    st.caption(f'Aligned by UTC verification date using {saved["obs"]}. Forecast and observation windows may differ.')
elif get_pairing_method(element) == 'date':
    st.caption('Daily references match the window start date.')
elif saved['obs'] == 'urma':
    st.caption('URMA references match exact valid times.')
else:
    st.caption(f'Observation tolerance {saved["obs_minutes"]} min.')
c1,c2,c3,c4=ui.columns(4)
c1.metric('Shared cases',f'{len(pairs):,}')
if analysis_comparison:
    c2.metric(f'{lead_side} forecasts without URMA match', f'{diag.get("forecast_unmatched", 0):,}')
else:
    c2.metric('A forecasts without B match',f'{diag.get("a_unmatched",0):,}')
c3.metric('Matched forecasts without reference',f'{diag.get("missing_observations",0):,}')
c4.metric('Observed events',f'{result["summary_a"].get("hits",0)+result["summary_a"].get("misses",0):,}')
if saved.get('speed_minimum') is not None:
    st.caption(f"{cfg['label']} scores use observed value ≥ {saved['speed_minimum']:g} kt: {diag['cases_excluded_by_speed_minimum']:,} of {diag['cases_before_speed_filter']:,} cases excluded. The same retained cases are used for both models and all speed/probability plots.")
render_direction_comparison(result, ui, label_a, label_b, downloads)
if pairs.empty:
    if diag.get('cases_before_speed_filter', 0) and saved.get('speed_minimum') is not None:
        st.warning('No cases remain for wind-speed scores at this minimum observed speed. Lower the speed-score minimum to include more cases.' if element == 'wind' else 'No cases remain at this minimum observed gust. Lower the gust minimum to include more cases.')
        downloads.add_json(diag); downloads.stop()
    st.warning('No shared verification cases. Check reference offsets/tolerance, lead ranges, archive coverage, and observation windows.')
    downloads.add_json(diag);downloads.stop()
if saved.get('verify_direction'):
    st.subheader('Wind-speed comparison')
st.caption(f'Event: {element} {saved["operator"]} {saved["threshold"]} {cfg["units"]}. Lead filtering and grouping use Model {lead_side}. Results pool the shared cases. "Better" indicates the smaller error or higher score, not statistical significance.')
metrics=result['scores'].copy()
metrics['better']=metrics.better.replace({'A':label_a,'B':label_b})
downloads.add(metrics[['label','a','b','difference','better']].rename(
    columns={'label':'Metric','a':label_a,'b':label_b,'difference':'A − B','better':'Better'}),hide_index=True,use_container_width=True, name='Model scorecard')
if ui.checkbox('Estimate confidence for the MAE difference',key='compare_bootstrap'):
    interval=paired_mae_interval(pairs)
    if interval is None:
        st.info('At least five target days are needed for a day-block confidence interval.')
    else:
        st.write(f'95% paired day-block bootstrap interval for MAE(A) − MAE(B): {interval[0]:.3f} to {interval[1]:.3f} {cfg["units"]}.')
        st.caption('All stations and runs within each target day are resampled together; dependence across days can still affect this estimate.')

plot_metrics=metrics.metric.tolist()
metric=ui.selectbox('Metric for charts and station differences',plot_metrics,index=plot_metrics.index('mae'),
                    format_func=lambda m:METRIC_LABELS[m],key=f'compare_display_metric_{element}_{prob_a}_{prob_b}')
tab_names = ['Lead & valid hour', 'Station differences', 'Conditions', 'Probabilities']
if element in PRECIPITATION_ELEMENTS:
    tab_names.append('Precipitation skill')
lead_tab, map_tab, condition_tab, prob_tab, *extra_tabs = st.tabs(tab_names)
with lead_tab:
    render_time_scores(pairs, element, saved['threshold'], saved['operator'],
                       {'a': label_a, 'b': label_b}, ui, downloads, metric=metric,
                       probability_a=prob_a, probability_b=prob_b, lead_side=lead_side.lower())
    st.subheader('Scores by forecast day')
    table=grouped_scores(pairs,'lead_day',element,saved['threshold'],saved['operator'],prob_a,prob_b)
    fig=plot_group_scores(table,'lead_day',metric,label_a,label_b,f'Model {lead_side} forecast day')
    render_chart(fig, 'model comparison lead scores')
    downloads.add(table[table.metric.eq(metric)][['lead_day','n','observed_events','n_prob','a','b','difference']],hide_index=True, name='Lead scores')
    st.caption(f'Days use Model {lead_side} leads. Day 1 covers 0–24 h, Day 2 covers leads above 24 through 48 h.')
with map_tab:
    station_table=grouped_scores(pairs,'station_id',element,saved['threshold'],saved['operator'],prob_a,prob_b)
    minimum=ui.number_input('Minimum shared cases per station',1,10000,10,key='compare_min_cases')
    deck,map_data=station_difference_map(station_table,result['metadata'],metric,label_a,label_b,minimum)
    if deck is None:st.info('A station map needs matching metadata with latitude/longitude and enough shared cases.')
    else:
        limits=scale_controls(ui,map_data.advantage,element,metric,difference=True)
        deck,map_data=station_difference_map(station_table,result['metadata'],metric,label_a,label_b,minimum,limits)
        st.caption(f'Blue: {label_a} better. Orange: {label_b} better. White: similar. Bias compares distance from zero; frequency bias compares distance from one.')
        st.caption('Circle size reflects shared case counts. Marker sizes stay readable as you zoom.')
        legend = figure_png(colorbar(limits, f'Advantage for A ({scale_units(element, metric, True)})',
                                    ['#b35806', '#f5f5f5', '#2166ac'], map_data.advantage))
        comparison_station_map(map_data, deck.initial_view_state, metric,
                               label_a, label_b, 'model-comparison-stations', colorbar_png=legend)
        render_colorbar(legend, 'model comparison color scale')
        clipping_caption(map_data.advantage,limits)
    display_table=station_table[station_table.metric.eq(metric)]
    context=station_context_table(result['metadata'])
    if 'station_id' in context:
        display_table=display_table.merge(context.drop_duplicates('station_id'),on='station_id',how='left')
    downloads.add(display_table,hide_index=True,use_container_width=True, name='Station differences')
with condition_tab:
    conditions = ['Observed category', 'Month']
    if element == 'temp2m':
        conditions.insert(0, 'Valid hour (UTC)')
    condition = ui.radio('Break down by', conditions, horizontal=True, key='compare_condition')
    work=pairs.copy()
    if condition == 'Valid hour (UTC)':
        work['condition'] = work.target_time.dt.strftime('%HZ')
        st.caption('Cases are grouped by forecast valid hour, using the same matched cases for both models.')
    elif condition=='Month':
        work['condition']=work.target_time.dt.strftime('%Y-%m')
    else:
        sets=cfg.get('category_sets',[])
        if sets:
            category=ui.selectbox('Category set',sets,key=f'compare_category_{element}')
            specification=CATEGORY_CONFIG[category]
            work['condition']=pd.cut(work.obs_value,bins=specification['bins'],
                labels=list(specification['labels'].values()))
        else:
            work['condition']=np.where(work.obs_value>=saved['threshold'],'At/above threshold','Below threshold')
    table=grouped_scores(work.dropna(subset=['condition']),'condition',element,saved['threshold'],saved['operator'],prob_a,prob_b)
    if condition=='Observed category' and metric in ['pod','far','csi','ets','frequency_bias']:
        st.info(f"Categories group cases by the observed value; the event remains {cfg['label']} "
                f"{saved['operator']} {saved['threshold']:g} {cfg['units']}. These scores measure "
                "that event within each category, rather than whether the forecast chose the same category. "
                "POD = hits / observed events. A category with cases but zero observed events has undefined POD (N/A).")
    fig=plot_group_scores(table,'condition',metric,label_a,label_b,condition)
    render_chart(fig, 'model comparison condition scores')
    downloads.add(table[table.metric.eq(metric)],hide_index=True,use_container_width=True, name='Condition scores')
    if metric=='pod':
        st.caption('n counts all shared cases in the group; observed_events counts observations meeting the selected event threshold. More non-event cases do not make POD defined.')
    st.caption('Condition scores are descriptive. Overall threshold scores include all common cases, including non-events and false alarms.')
with prob_tab:
    if prob_a or prob_b:
        if not(prob_a and prob_b):
            st.info('Only one model provides a probability distribution. The point forecasts are compared above; probability diagnostics below describe that model alone.')
        ptable=[]
        for label,summary,prob in [('A: '+comparison_model_name(model_a, element),result['summary_a'],prob_a),('B: '+comparison_model_name(model_b, element),result['summary_b'],prob_b)]:
            if prob:ptable.append({'Model':label,'Probability cases':summary.get('n_prob',0),
                'Brier score':summary.get('brier_score',np.nan),'Reliability error':summary.get('reliability_error',np.nan)})
        downloads.add(pd.DataFrame(ptable),hide_index=True, name='Probability scores')
        fig=plot_probability_comparison(pairs,element,saved['threshold'],saved['operator'],'A: '+comparison_model_name(model_a, element),'B: '+comparison_model_name(model_b, element),prob_a,prob_b)
        render_chart(fig, 'model comparison reliability plot')
        st.caption('Both probabilistic models use the intersection of valid probability cases. '+probability_description('refs' in [model_a,model_b])+' Reliability error uses 10% probability bins.')
    else:st.info('Neither selected model/element provides archived probability distributions.')
if extra_tabs:
    with extra_tabs[0]:
        render_precipitation_skill(pairs, element, saved['operator'],
                                   {'a_model_value': label_a, 'b_model_value': label_b},
                                   result['metadata'], ui, downloads)
with st.container():
    downloads.add_json(diag)
    columns=['station_id','a_source_station_id','b_source_station_id','obs_station_id','target_time','a_valid_time','b_valid_time','a_init_time','b_init_time','a_forecast_hour','b_forecast_hour',
        'actual_offset_hours','reference_error_hours','a_model_value','b_model_value','obs_value',
        'a_forecast_direction','b_forecast_direction','observed_direction',
        'obs_valid_time','obs_time_offset_minutes','obs_window_start','obs_window_end',
        'obs_source','period_alignment','a_window_start','a_window_end','b_window_start','b_window_end']
    columns += [side+'_'+name for side in ['a','b'] for name in ['n_available','n_expected','complete','statistics_config','forecast_probability','probability_source',*REFS_MEMBER_COLUMNS]]
    downloads.add(pairs[[c for c in columns if c in pairs]].head(1000),hide_index=True,use_container_width=True, name='Paired cases preview')
    downloads.file('Download all paired cases (CSV)',pairs.to_csv(index=False),
                       file_name='model_comparison_cases.csv',mime='text/csv',key='compare_download')
    downloads.file('Download scorecard (CSV)',result['scores'].to_csv(index=False),
                       file_name='model_comparison_scores.csv',mime='text/csv',key='compare_scores_download')
    if 'obs_time_offset_minutes' in pairs:
        offsets=pairs.obs_time_offset_minutes.abs()
        downloads.add_json({'median_absolute_offset_minutes':offsets.median(),'max_absolute_offset_minutes':offsets.max()},name='Observation timing')
    downloads.add_json({'a_reference_hours':sorted(pairs.a_init_time.dt.hour.unique().tolist()),
                        'b_reference_hours':sorted(pairs.b_init_time.dt.hour.unique().tolist())},name='Reference timing')



downloads.render()
