"""Consistent controls, with independent durable settings on each page."""
import pandas as pd
import streamlit as st
from page_controls import PageControls, set_page_value
from archive_paths import configured_paths
from wind_verification import COMPASS_SECTORS
from archive_availability import coverage, forecast_element_choices, latest_dates, seed_dates, preflight
from forecast_archive import refs_root_control
from refs_members import MEMBER_TIMING_CAPTION, REFS_MEMBERS
from experimental_labels import forecast_model_option_label
from config import (MODELS, NDFD_EXP, EXPERIMENTAL_NATIVE_ELEMENTS, experimental_temperature, PERCENTILES, FORECAST_PROJECTION_GROUPS,
    get_available_elements, get_available_obs_sources, get_available_category_sets,
    get_element_config, get_projection_lead_bounds,
    is_probabilistic)


def pending_overview_selection():
    """Return the four Overview inputs when they differ from the last handoff."""
    saved = st.session_state.get('_page_settings_map', {})
    keys = ('ui_model', 'ui_element', 'ui_start_date', 'ui_end_date')
    if all(f'map_{key}' in saved for key in keys):
        selection = {key: saved[f'map_{key}'] for key in keys}
        if selection != st.session_state.get('_overview_selection_applied'):
            return selection
    return None


def shared_sidebar_controls(show_category_set=False, page_key='map'):
    overview = pending_overview_selection() if page_key == 'aggregate' else None
    if overview is not None:
        for key in ('ui_model', 'ui_element'):
            set_page_value(page_key, f'{page_key}_{key}', overview[key])

    ui = PageControls(page_key).sidebar
    archive_root = configured_paths()['archive_root']
    model = ui.selectbox('Model', MODELS, key='ui_model', format_func=lambda value: forecast_model_option_label(value, native_fields=True))
    refs_root=refs_root_control(ui,archive_root,model=='refs')
    if model in REFS_MEMBERS:
        st.sidebar.caption(MEMBER_TIMING_CAPTION)
    elements = get_available_elements(model)
    if not elements:
        st.sidebar.error(f'No elements configured for {model}'); st.stop()
    forecast_coverage, element_labels = forecast_element_choices(archive_root, [model], elements, refs_root)
    element = ui.selectbox('Element', elements, key='ui_element', format_func=element_labels.__getitem__)
    element_cfg = get_element_config(element)
    obs = ui.selectbox('Verification Source', get_available_obs_sources(element, model), key='ui_obs')
    model_is_probabilistic = is_probabilistic(model, element)
    percentile = None
    if model_is_probabilistic:
        percentile = ui.selectbox('Verification Percentile', PERCENTILES,
            index=PERCENTILES.index(element_cfg['default_percentile']), key='ui_percentile')
    else:
        st.sidebar.caption('Deterministic model/element: percentile verification disabled.')
    st.sidebar.markdown('### Forecast Projection')
    if model == NDFD_EXP:
        st.sidebar.caption('Experimental runs arrive intermittently. Only archived targets are verified.')
        if experimental_temperature(model, element):
            st.sidebar.caption('Temperature dates refer to the start of the archived 12-hour window. Both bounds must match.')
        if element in EXPERIMENTAL_NATIVE_ELEMENTS:
            st.sidebar.caption('Dates refer to the native window endpoint. Both archived bounds must match.')
        use_all = ui.checkbox('Use all forecast hours', value=True, key='ui_all_ndfd_exp')
    else:
        use_all = model == 'urma' or ui.checkbox('Use all forecast hours', key='ui_use_all_forecast_hours')
    projections = [p for p in FORECAST_PROJECTION_GROUPS if p != 'All']
    forecast_projection_start = forecast_projection_end = None
    forecast_hours = None
    forecast_lead_range = None
    if use_all or not projections:
        forecast_projection = 'All'
        st.sidebar.caption('URMA analyses have zero forecast lead.' if model == 'urma'
                           else 'Use every archived forecast projection; no cadence or lead whitelist is applied.')
    else:
        forecast_projection_start = ui.selectbox('Start projection', projections, key='ui_forecast_projection_start')
        forecast_projection_end = ui.selectbox('End projection', projections,
            index=min(2, len(projections)-1), key='ui_forecast_projection_end')
        forecast_lead_range = get_projection_lead_bounds(forecast_projection_start, forecast_projection_end)
        forecast_projection = f'{forecast_projection_start} through {forecast_projection_end}'
        low,high=forecast_lead_range
        st.sidebar.caption(f'Use all available leads {">" if low else "≥"}{low} through {high} h. Missing projections are skipped.')
    sources = [*forecast_coverage[element], coverage(archive_root, obs, element, refs_root)]
    default_start,default_end=latest_dates(sources)
    seed_dates(page_key,[f'{page_key}_ui_start_date',f'{page_key}_ui_end_date'],
               [default_start,default_end],(model,element,obs,archive_root,refs_root))
    if overview is not None:
        # Apply dates after refreshing archive defaults so the handoff wins.
        for key in ('ui_start_date', 'ui_end_date'):
            set_page_value(page_key, f'{page_key}_{key}', overview[key])
        st.session_state['_overview_selection_applied'] = overview
    d1, d2 = ui.columns(2)
    start_date = d1.date_input('Start Date', default_start, key='ui_start_date')
    end_date = d2.date_input('End Date', default_end, key='ui_end_date')
    can_run=preflight(sources,start_date,end_date,st.sidebar)
    thresholds = element_cfg['thresholds']
    threshold = ui.selectbox(f"Threshold ({element_cfg['units']})", thresholds,
        index=thresholds.index(element_cfg['default_threshold']), key=f'ui_threshold_{element}')
    operators = ['>=', '>', '<=', '<']
    threshold_operator = ui.selectbox('Event definition', operators,
        index=operators.index(element_cfg.get('threshold_operator', '>=')), key=f'ui_threshold_operator_{element}',
        help='Applied consistently to forecast values, observations, and probabilities.')
    tolerance = 0 if obs == 'urma' else ui.number_input('Observation time tolerance (minutes)', min_value=0, max_value=180,
        value=60, step=5, key='ui_obs_tolerance_minutes',
        help='Nearest report to the forecast valid time or accumulation endpoint; 0 requires exact matching.')
    obs_time_tolerance = f'{tolerance}min'
    if obs == 'urma':
        st.sidebar.caption('Hourly URMA references match exact valid times.')
    st.sidebar.caption('Daily temperatures use their configured date; accumulation durations must agree.')
    minimum_observed_speed = None
    observed_sectors = ()
    verify_direction = False
    if element in ('wind', 'gust'):
        st.sidebar.markdown('### Wind Event Filters')
        observed_sectors = tuple(ui.multiselect(
            'Observed wind direction sectors', COMPASS_SECTORS, key=f'ui_sectors_{element}',
            help='Eight 45° compass sectors. Leave empty for all directions. Calm or missing directions are excluded when filtering.'
        ))
        quantity = 'gust' if element == 'gust' else 'wind speed'
        if ui.checkbox(f'Set a minimum observed {quantity}', key=f'ui_filter_{element}'):
            minimum_observed_speed = ui.number_input(f'Minimum observed {quantity} (kt)',
                min_value=0., value=5., step=1., key=f'ui_minimum_{element}')
            st.sidebar.caption('Scores use only cases at or above the observed minimum.')
        verify_direction = ui.checkbox('Verify wind direction by compass sector', key=f'ui_verify_direction_{element}')
        if element == 'gust':
            st.sidebar.caption('Direction uses wind direction from the paired forecast and gust report, where archived.')
    category_set = None
    if show_category_set:
        categories = get_available_category_sets(element)
        if categories:
            category_set = ui.selectbox('Category Set', categories, key=f'ui_category_set_{element}')
    return dict(can_run=can_run,archive_root=archive_root,refs_root=refs_root, model=model, element=element, obs=obs,
        element_cfg=element_cfg, model_is_probabilistic=model_is_probabilistic, percentile=percentile,
        forecast_projection=forecast_projection, forecast_projection_start=forecast_projection_start,
        forecast_projection_end=forecast_projection_end, forecast_hours=forecast_hours, forecast_lead_range=forecast_lead_range,
        start_date=start_date, end_date=end_date, threshold=threshold,
        threshold_operator=threshold_operator, obs_time_tolerance=obs_time_tolerance, category_set=category_set,
        minimum_observed_speed=minimum_observed_speed, observed_sectors=observed_sectors,
        verify_direction=verify_direction)

