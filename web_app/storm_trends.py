"""Verification across forecasts issued for the same event at different leads."""

from aprfc_mask import MASK_SOURCES, mask_caption, mask_columns, mask_summary
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator
import pandas as pd
import streamlit as st

from chart_downloads import render_chart
from time_controls import archive_time_label
from color_scales import scale_units
from comparison import METRIC_LABELS, POINT_METRICS, PROB_METRICS
from config import get_element_config, get_percentile_columns, get_pairing_method, is_probabilistic
from data_loader import fetch_data
from forecast_archive import probability_description
from metrics import compute_summary_metrics
from probability import probability_scores, probability_cases
from aprfc_observations import aprfc_match_caption, APRFC_PROVENANCE_COLUMNS, aprfc_qc_summary
from refs_members import REFS_MEMBER_COLUMNS
from scorecard import valid_time_pairs
from station_crosswalk import apply_station_crosswalk, resolve_station_crosswalk
from storm_comparison import forecast_label


def lead_scores(pairs, element, threshold, operator, probabilistic):
    rows = []
    for lead, group in pairs.groupby('forecast_hour', sort=False):
        row = dict.fromkeys(POINT_METRICS, float('nan'))
        row.update(forecast_hour=lead, stations=group.station_id.nunique(), n=0)
        row.update(compute_summary_metrics(group, threshold, threshold_operator=operator))
        if probabilistic:
            row.update(probability_scores(group, element, threshold, operator))
        rows.append(row)
    return pd.DataFrame(rows).sort_values('forecast_hour', ascending=False)


def plot_lead_scores(table, metric, title, units):
    fig, (ax, counts) = plt.subplots(
        2, 1, figsize=(9, 4.8), sharex=True, height_ratios=[3, 1], layout='constrained'
    )
    hours = table.forecast_hour
    ax.plot(hours, table[metric], 'o-', color='#22667b')
    if metric in {'bias', 'frequency_bias'}:
        ax.axhline(1 if metric == 'frequency_bias' else 0, color='#737b84', linewidth=1)
    ax.set(title=title, ylabel=METRIC_LABELS[metric] + (f' ({units})' if units != 'unitless' else ''))
    probability_metric = metric in PROB_METRICS
    counts.plot(hours, table['n_prob' if probability_metric else 'n'], 'o-', color='#687c8c')
    counts.set(xlabel='Forecast lead (hours)', ylabel='Pairs', ylim=(0, None))
    counts.yaxis.set_major_locator(MaxNLocator(nbins=3, integer=True))
    for axis in (ax, counts):
        axis.grid(alpha=.25)
    counts.invert_xaxis()
    return fig


def plot_station_trend(cases, element, label, station, target, daily):
    cases = cases.sort_values('forecast_hour', ascending=False)
    fig, ax = plt.subplots(figsize=(9, 3.4), layout='constrained')
    hours = cases.forecast_hour
    quantiles = get_percentile_columns(element)
    low, high = quantiles['10'], quantiles['90']
    if {low, high}.issubset(cases) and cases[[low, high]].notna().all(axis=1).any():
        ax.fill_between(hours, cases[low], cases[high],
                        where=cases[low].le(cases[high]), alpha=.15, color='#22667b', label='p10–p90')
    ax.plot(hours, cases.model_value, 'o-', color='#22667b', label=label)
    ax.plot(hours, cases.obs_value, 's--', color='#995321', label='Matched observation')
    valid = target.strftime('%Y-%m-%d' if daily else '%Y-%m-%d %H:%M UTC')
    ax.set(title=f'{station} · {valid}', xlabel='Forecast lead (hours)',
           ylabel=f'{get_element_config(element)["label"]} ({get_element_config(element)["units"]})')
    ax.grid(alpha=.25)
    ax.legend()
    ax.invert_xaxis()
    return fig


def render_valid_time_storm(context, metadata, can_run, ui, downloads):
    st.caption('Choose a valid time or window to verify every available run at its archived lead.')
    if st.button('Generate forecast lead trends', type='primary',
                 disabled=not (can_run and context['stations'] and context['start'] <= context['end'])):
        with st.spinner('Loading archived forecasts valid during this event…'):
            model, obs, element = (context[key] for key in ('model', 'obs', 'element'))
            tolerance = f'{context["minutes"]}min'
            try:
                forecasts, observations, message = fetch_data(
                    'Storm Valid Time', model, obs, context['start'], context['end'],
                    context['stations'], [], None, {}, context['percentile'], element=element,
                    archive_root=context['archive_root'], refs_root=context['refs_root'],
                    obs_time_tolerance=tolerance, include_station_aliases=True,
                    forecast_lead_range=context.get('lead_range'), include_lower_lead=context.get('include_lower_lead', True),
                )
                pairs = pd.DataFrame()
                if not forecasts.empty and not observations.empty:
                    crosswalk = resolve_station_crosswalk(context['stations'], metadata, forecasts, observations)
                    pairs = valid_time_pairs(
                        apply_station_crosswalk(forecasts, crosswalk, 'source_station_id'),
                        apply_station_crosswalk(observations, crosswalk, 'obs_station_id'),
                        model, obs, element, context['percentile'], tolerance
                    )
            except ValueError as exc:
                pairs, message = pd.DataFrame(), str(exc)
            st.session_state.storm_lead_result = (context, pairs, message)

    result = st.session_state.get('storm_lead_result')
    if result is None:
        return
    saved, pairs, message = result
    if saved != context:
        st.info('These trends use the last completed request. Generate them again to apply your changes.')
    if message:
        downloads.add_json({'details': message}, name='Forecast lead archive diagnostics')
    if saved['obs'] in MASK_SOURCES:
        st.caption(mask_caption(saved['obs']))
        if (summary := mask_summary(message)):
            st.caption(summary)
    elif saved['obs'] == 'aprfc':
        st.caption(aprfc_match_caption(saved['element']))
        if (qc_summary := aprfc_qc_summary(message)):
            st.caption(qc_summary)
    if pairs.empty:
        st.warning('No archived forecast leads paired with observations for this selection.')
        return

    element, model, percentile = (saved[key] for key in ('element', 'model', 'percentile'))
    threshold, operator = saved['threshold'], saved['operator']
    probabilistic = is_probabilistic(model, element)
    daily = get_pairing_method(element) == 'date'
    label = forecast_label(model, element, percentile)
    metric = ui.selectbox('Trend statistic', POINT_METRICS + (PROB_METRICS if probabilistic else []),
                          index=POINT_METRICS.index('mae'),
                          format_func=METRIC_LABELS.__getitem__, key='lead_metric')
    table = lead_scores(pairs, element, threshold, operator, probabilistic)
    units = scale_units(element, metric)
    cfg = get_element_config(element)
    date_format = '%Y-%m-%d' if daily else '%Y-%m-%d %H:%M'
    interval = f'{saved["start"]:{date_format}} to {saved["end"]:{date_format}} UTC'
    event = f'Event {operator} {threshold:g} {cfg["units"]}'
    st.caption(f'{label} · {cfg["label"]} · {interval}. {event}. '
               'Pair counts can differ by lead as archive and observation coverage change.')
    if metric in PROB_METRICS:
        st.caption(probability_description(model == 'refs'))
    if table[metric].notna().any():
        subject = model.upper() if metric in PROB_METRICS else label
        render_chart(plot_lead_scores(table, metric, f'{subject} · {METRIC_LABELS[metric]} by lead', units),
                     'Verification by forecast lead')
    else:
        st.info('This statistic is undefined at every available lead for the selected event.')
    downloads.add(table.assign(element=element, model=model, operator=operator,
                               threshold=threshold), name='Forecast lead trend scores')
    downloads.add(pairs.filter(items=['station_id', 'source_station_id', 'target_time', 'valid_time',
                  'init_time', 'forecast_hour', 'model_value', 'obs_value', 'obs_valid_time',
                  'obs_time_offset_minutes', 'obs_station_id', 'obs_window_start', 'obs_window_end',
                  *APRFC_PROVENANCE_COLUMNS, *mask_columns(saved['obs']), *REFS_MEMBER_COLUMNS]), name='Forecast lead matched cases')

    st.subheader('Station forecast trend')
    left, right = ui.columns(2)
    station = left.selectbox('Trend station', sorted(pairs.station_id.unique()), key='trend_station')
    station_cases = pairs.loc[pairs.station_id.eq(station)]
    targets = sorted(station_cases.target_time.unique())
    target = right.selectbox('Trend valid date' if daily else 'Trend valid time', targets,
                             format_func=(lambda time: pd.Timestamp(time).strftime('%Y-%m-%d')) if daily
                             else archive_time_label, key='trend_target')
    selected = station_cases.loc[station_cases.target_time.eq(target)]
    if selected.model_value.notna().any():
        render_chart(plot_station_trend(selected, element, label, station, pd.Timestamp(target), daily),
                     'Station forecast trend')
    else:
        st.info('The selected point percentile is unavailable for this station and valid time.')
    if probabilistic:
        probabilities = probability_cases(selected, element, threshold, operator)
        if not probabilities.empty:
            station_probs = selected.loc[probabilities.index, ['forecast_hour']].join(probabilities)
            station_probs = station_probs.sort_values('forecast_hour', ascending=False)
            fig, ax = plt.subplots(figsize=(9, 3.4), layout='constrained')
            ax.plot(station_probs.forecast_hour, 100 * station_probs.forecast_prob,
                    'o-', color='#22667b', label='Forecast probability')
            ax.plot(station_probs.forecast_hour, 100 * station_probs.observed_event,
                    's--', color='#995321', label='Observed event (0 or 100%)')
            ax.set(title=f'{station} · {model.upper()} · {event}', xlabel='Forecast lead (hours)',
                   ylabel='Probability (%)', ylim=(-4, 104))
            ax.grid(alpha=.25)
            ax.legend()
            ax.invert_xaxis()
            render_chart(fig, 'Station event probability trend')
            downloads.add(station_probs.assign(station=station, target_time=target),
                          name='Station event probability trend')
