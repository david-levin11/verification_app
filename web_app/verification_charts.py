"""Lead-time, valid-hour, and precipitation threshold charts for verification results."""

import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator
import numpy as np
import pandas as pd
import streamlit as st

from chart_downloads import format_count_axis, render_chart
from comparison import METRIC_LABELS, POINT_METRICS, PROB_METRICS, grouped_scores, summary_for
from config import get_element_config
from precipitation_skill import threshold_skill
from page_help import ETS_HELP, FSS_HELP, render_skill_examples


def score_groups(cases, source, coordinate, element, threshold, operator, metric,
                 comparison=False, probability_a=False, probability_b=False):
    if source not in cases:
        return pd.DataFrame()
    if coordinate == 'valid_hour_utc':
        values = pd.to_datetime(cases[source], errors='coerce', utc=True, format='mixed').dt.hour
        valid = values.notna()
    else:
        values = pd.to_numeric(cases[source], errors='coerce')
        valid = np.isfinite(values) & values.ge(0)
    if not valid.any():
        return pd.DataFrame()
    columns = cases.columns if comparison else ['model_value', 'obs_value']
    groups = cases.loc[valid, columns].assign(**{coordinate: values.loc[valid].astype(float)})
    if comparison:
        probability_metric = metric in PROB_METRICS
        scores = grouped_scores(groups, coordinate, element, threshold, operator,
                                probability_a and probability_metric, probability_b and probability_metric)
        return scores.loc[scores.metric.eq(metric), [
            coordinate, 'n', 'observed_events', *(['n_prob'] if probability_metric else []), 'a', 'b'
        ]].assign(metric=metric)
    records = []
    for value, part in groups.groupby(coordinate, sort=True):
        summary = summary_for(part, threshold, operator)
        records.append({
            coordinate: value, 'n': summary.get('n', 0),
            'observed_events': summary.get('hits', 0) + summary.get('misses', 0),
            'model_value': summary.get(metric, np.nan), 'metric': metric,
        })
    return pd.DataFrame(records)


def plot_time_scores(table, coordinate, xlabel, title, metric, metric_label, labels):
    fig, (ax, counts) = plt.subplots(2, 1, sharex=True, height_ratios=[3, 1],
                                     figsize=(9, 4.2), layout='constrained')
    count_column = 'n_prob' if metric in PROB_METRICS else 'n'
    if coordinate == 'valid_hour_utc':
        table = table.set_index(coordinate).reindex(range(24)).rename_axis(coordinate).reset_index()
        counts.set_xticks(range(24), [f'{hour:02d}' for hour in range(24)])
        counts.set_xlim(-0.5, 23.5)
        counts.bar(table[coordinate], table[count_column].fillna(0), color='#687c8c', width=.65)
    else:
        counts.xaxis.set_major_locator(MaxNLocator(nbins=12, integer=True))
        counts.plot(table[coordinate], table[count_column], 'o-', color='#687c8c', markersize=3)
    for (column, label), style in zip(labels.items(), ('o-', 'x--')):
        ax.plot(table[coordinate], table[column], style, markersize=4, label=label)
    if metric == 'bias':
        ax.axhline(0, color='0.5', linewidth=1)
    elif metric == 'frequency_bias':
        ax.axhline(1, color='0.5', linewidth=1)
    ax.set(ylabel=metric_label, title=title)
    ax.grid(alpha=0.25)
    ax.legend()
    count_label = 'Probability pairs' if count_column == 'n_prob' else 'Pairs'
    format_count_axis(counts, count_label)
    counts.set_xlabel(xlabel)
    return fig


def render_time_scores(cases, element, threshold, operator, labels, ui, downloads,
                       *, metric=None, probability_a=False, probability_b=False, lead_side="a"):
    st.subheader('Scores by forecast lead and UTC valid hour')
    comparison = len(labels) == 2
    if metric is None:
        metric = ui.selectbox('Verification statistic', POINT_METRICS,
                              format_func=METRIC_LABELS.__getitem__, key='time_score_metric')
    if comparison:
        st.caption(f'Both models use the same matched cases in each group. Groups use Model {lead_side.upper()}’s '
                   'forecast lead and valid hour. The count panel shows matched pairs per group, or pairs with '
                   'valid probabilities for both models when a probability score is selected.')
    else:
        st.caption('Scores pool all matched cases within each exact forecast lead or UTC '
                   'forecast valid hour. Pair counts appear below the score and in the download.')
    settings = get_element_config(element)
    metric_label = METRIC_LABELS[metric]
    units = settings['units']
    if metric in {'bias', 'mae', 'rmse'}:
        metric_label += f' ({units})'
    if metric in {'pod', 'far', 'csi', 'ets', 'frequency_bias', 'brier_score', 'reliability_error'}:
        st.caption(f'Event threshold is {operator} {threshold:g} {units}.')
    if metric == 'ets':
        st.markdown(ETS_HELP)
    prefix = f'{lead_side}_' if comparison else ''
    axes = (
        (prefix + 'forecast_hour', 'forecast_lead_hours', 'Forecast lead (hours)', 'Scores by forecast lead'),
        (prefix + 'valid_time', 'valid_hour_utc', 'Forecast valid hour (UTC)', 'Scores by UTC valid hour'),
    )
    for source, coordinate, xlabel, title in axes:
        table = score_groups(cases, source, coordinate, element, threshold, operator, metric,
                             comparison, probability_a, probability_b)
        if table.empty:
            st.info(f'{title} are unavailable for these cases.')
            continue
        downloads.add(table.rename(columns=labels), name=title)
        if table[list(labels)].isna().all().all():
            st.info(f'{title} are undefined for the selected statistic.')
            continue
        render_chart(plot_time_scores(table, coordinate, xlabel, title, metric, metric_label, labels), title)


@st.cache_data(max_entries=8, show_spinner=False)
def _cached_threshold_skill(cases, forecast_columns, snapshot_columns, metadata, thresholds,
                            operator, radius_km):
    return threshold_skill(cases, forecast_columns, snapshot_columns, metadata, thresholds,
                           operator, radius_km)


def render_precipitation_skill(cases, element, operator, labels, metadata, ui, downloads):
    st.subheader('Precipitation skill by threshold')
    if cases.empty:
        st.info('Precipitation skill needs matched forecast and observation pairs.')
        return
    radius = ui.number_input('FSS neighborhood radius (km)', min_value=1, max_value=1000,
                             value=100, step=10, key='precip_fss_radius')
    comparison = len(labels) == 2
    snapshot_columns = (('a_init_time', 'b_init_time', 'target_time') if comparison
                        else ('init_time', 'valid_time'))
    settings = get_element_config(element)
    thresholds = settings['thresholds']
    case_columns = ['station_id', *snapshot_columns, 'obs_value', *labels]
    table = _cached_threshold_skill(cases.filter(items=case_columns), tuple(labels), snapshot_columns,
                                    metadata.filter(items=['station_id', 'latitude', 'longitude']),
                                    thresholds, operator, radius)
    st.caption(f'Event thresholds use {operator} in {settings["units"]}. ETS scores each matched '
               'station pair. FSS compares the fractions of stations meeting the threshold around '
               f'each station within {radius:g} km for the same forecast run and valid time. '
               'Each neighborhood must contain at least two matched stations, including its center.')
    if not table.neighborhoods.any():
        st.info('FSS needs at least two matched stations with coordinates within the selected radius '
                'for the same forecast run and valid time.')
    elif table.fss.isna().all():
        st.info('FSS is undefined because no forecast or observed events occurred in eligible neighborhoods.')
    if table[['ets', 'fss']].isna().any().any():
        st.caption('Gaps indicate thresholds where the score is undefined.')
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharex=True, layout='constrained')
    positions = range(len(thresholds))
    for ax, (column, name, minimum, sample) in zip(axes, [
        ('ets', 'Equitable threat score (ETS)', -1 / 3, f'{table.pairs.iloc[0]:,} matched pairs'),
        ('fss', 'Fractions skill score (FSS)', 0, f'{table.neighborhoods.iloc[0]:,} eligible neighborhoods'),
    ]):
        for (forecast, label), style in zip(labels.items(), ('o-', 'x--')):
            ax.plot(positions, table.loc[table.forecast.eq(forecast), column], style,
                    markersize=4, label=label)
        ax.set_xticks(positions, [f'{value:g}' for value in thresholds])
        ax.set(xlabel=f'Precipitation threshold ({settings["units"]})',
               ylabel='Skill score', title=f'{name}\n{sample}', ylim=(minimum - 0.04, 1.04))
        ax.grid(alpha=0.25)
        ax.legend()
    render_chart(fig, 'Precipitation skill by threshold')
    st.markdown(ETS_HELP)
    st.markdown(FSS_HELP)
    with st.expander('How ETS and FSS work', expanded=False):
        render_skill_examples(st, include_fss=True)
    downloads.add(table.assign(forecast=table.forecast.map(labels)), name='Precipitation skill by threshold')
